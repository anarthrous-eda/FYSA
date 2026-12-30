"""Rail impedance from FYPA's PDN export, for the supply path.

FYPA's ``export-z`` command (and its Impedance tab's Touchstone export)
writes one rail's impedance matrix between its probes as ``<rail>.sNp``
(Z parameters, ports named ``! Port[n] = <probe>``) and, beside it,
``<rail>.ports.json``: for every port the part it sits on (``designator``),
its pins and the rail. FYSA reads both, so the ports map to parts with no
setup.

The project's ``models.pdn`` keeps a list of files, one per rail::

    {"files": [{"touchstone": "pdn/+1V8.s4p", "ports": {"U5": "U5.12"}}]}

``ports`` is optional: it overrides what the port map says, mapping a
Touchstone port name to ``PART``, ``PART.PIN`` or ``rail:NAME``. The older
single-file form ``{"touchstone": ..., "ports": {...}}`` is read as a list of
one.

For a supply line from rail A to a victim part, the impedance is the
transfer impedance between two ports of A's file:

* the **driver end**: a port on one of the switching drivers' parts, else a
  port mapped to ``rail:A``;
* the **victim end**: a port on the victim part when it is on A, or, when
  the victim is fed from A through a regulator or filter, a port on that
  part; else a port mapped to ``rail:A``.

When only one end has a port, its self impedance is used for both (the
rail's impedance at that point; an approximation that is said so). When
neither has, or no file covers the rail, the estimate is used instead and
the line says why.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from fysa.sim.touchstone import Network, read_touchstone

log = logging.getLogger(__name__)


def pdn_entries(pdn: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The configured files, old single-file form included."""
    pdn = pdn or {}
    out = [dict(e) for e in pdn.get("files") or [] if isinstance(e, dict)
           and e.get("touchstone")]
    if pdn.get("touchstone"):
        out.insert(0, {"touchstone": pdn["touchstone"], "ports": dict(pdn.get("ports") or {})})
    return out


def ports_json_path(touchstone: str | Path) -> Path:
    """Where FYPA writes the port map for *touchstone*."""
    return Path(touchstone).with_suffix(".ports.json")


def read_port_map(touchstone: str | Path) -> dict[str, Any] | None:
    """FYPA's ``.ports.json`` beside *touchstone*, or ``None``."""
    path = ports_json_path(touchstone)
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("PDN port map %s not read: %s", path, e)
        return None
    return doc if isinstance(doc, dict) else None


@dataclass
class PdnPort:
    name: str
    target: str                  # PART, PART.PIN or rail:NAME
    origin: str                  # "FYPA" or "override"
    reference_plane: str = ""
    model: str = ""
    included_elements: dict[str, float] = field(default_factory=dict)  # SI units

    @property
    def reference(self) -> str:
        return {"plane": "PCB plane", "pad": "IC pad", "die": "IC die"}.get(
            self.reference_plane, "Unspecified")

    @property
    def elements(self) -> str:
        """Only what is embedded in the file, never unused probe settings."""
        entries = [f"{label} {self.included_elements[key] * scale:.6g} {unit}"
                   for key, (label, scale, unit) in _ELEMENTS.items()
                   if key in self.included_elements]
        return ", ".join(entries) or ("None" if self.reference_plane else "Unknown")

    @property
    def description(self) -> str:
        kind = {"joint": "joint", "board_only": "board only",
                "legacy": "legacy self impedance"}.get(self.model, "")
        if not kind:
            return "Reference and package loading unspecified"
        return f"{self.reference} ({kind}), included: {self.elements}"


_ELEMENTS = {
    "via_l_h": ("Via L", 1e9, "nH"),
    "package_r_ohm": ("Package R", 1e3, "mOhm"),
    "package_l_h": ("Package L", 1e9, "nH"),
    "package_c_f": ("Die C", 1e9, "nF"),
}


@dataclass
class PdnMap:
    rail: str = ""
    level: str = ""
    ports: list[PdnPort] = field(default_factory=list)
    warning: str = ""


def _port_details(p: PdnPort, row: dict, doc: dict) -> None:
    """Read the model separately from the electrical target a user may override."""
    if doc.get("model_version", 1) == 2:
        ref = row.get("reference_plane", doc.get("reference_plane"))
        model = doc.get("model")
        keys = row.get("included_elements")
        if ref not in ("plane", "pad", "die") or model not in ("joint", "board_only") \
                or not isinstance(keys, list) or any(k not in _ELEMENTS for k in keys):
            raise ValueError("invalid port description")
        if doc.get("reference_plane") not in ("selected", ref):
            raise ValueError("inconsistent reference plane")
        if model == "board_only" and (ref == "die" or any(k != "via_l_h" for k in keys)):
            raise ValueError("inconsistent board-only model")
        p.reference_plane, p.model = ref, model
    else:
        # Before v2 the package was applied to the diagonal only.
        keys = [k for k in _ELEMENTS if k.startswith("package_") and row.get(k)]
        if keys:
            p.model = "legacy"
    for key in keys:
        v = float(row[key])
        if not math.isfinite(v) or v < 0:
            raise ValueError("invalid component value")
        if v > 0:
            p.included_elements[key] = v


def pdn_map(path: str | Path, network: Network, overrides: dict | None = None) -> PdnMap:
    """Read the port metadata once for Board, SI Lab and the models editor.

    An unrelated or malformed sidecar must not silently assign the wrong
    components to a network. The Touchstone and explicit mappings still work.
    """
    doc = read_port_map(path)
    overrides = overrides or {}
    names = network.ports
    header = next((s for s in network.comments if s.startswith("FYPA model v2:")), "")

    def from_override(name: str) -> PdnPort:
        target = str(overrides.get(name) or "").strip()
        return PdnPort(name, target, "override" if target else "")

    def fallback(warning: str = "") -> PdnMap:
        return PdnMap(ports=[from_override(n) for n in names], warning=warning)

    if doc is None:
        if ports_json_path(path).is_file():
            return fallback("Cannot read .ports.json. Verify port mapping and package loading.")
        if header:
            return fallback("Missing FYPA .ports.json. Verify port mapping and package loading.")
        return fallback()
    try:
        rows = doc.get("ports", [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("invalid ports")
        if doc.get("model_version", 1) not in (1, 2):
            raise ValueError("unknown model version")
        v2 = doc.get("model_version") == 2
        if header:
            model = doc.get("model")
            ref = doc.get("reference_plane")
            if not v2 or header != f"FYPA model v2: {model}, reference: {ref}":
                raise ValueError("model does not match the Touchstone file")
        by_number = {r.get("port"): r for r in rows}
        by_name = {r.get("name"): r for r in rows}
        if v2 and (len(rows) != len(names) or len(by_number) != len(names)):
            raise ValueError("wrong port count")
        out = PdnMap(str(doc.get("rail") or ""), str(doc.get("level") or ""))
        for i, name in enumerate(names, 1):
            p = from_override(name)
            row = by_number.get(i) if v2 else by_name.get(p.name, {})
            if v2 and (not row or str(row.get("name") or "").strip() != p.name):
                raise ValueError("port names do not match")
            if row:
                if not p.target and row.get("designator"):
                    p.target, p.origin = str(row["designator"]), "FYPA"
                _port_details(p, row, doc)
            out.ports.append(p)
        if len(names) > 1 and not v2 and any(
                "package_c_f" in p.included_elements for p in out.ports):
            out.warning = ("Legacy FYPA file: die capacitance affects self impedance only. "
                           "Transfer terms use board loading. Re-export a joint model in FYPA.")
        return out
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        return fallback(f"Cannot use .ports.json ({e}). Verify port mapping and package loading.")


@dataclass
class PdnFile:
    path: str
    rail: str                    # "" when the port map is missing
    level: str
    freqs_hz: np.ndarray
    z: np.ndarray                # (F, N, N) ohms
    ports: list[PdnPort]
    warning: str = ""

    def _find(self, want: str) -> int | None:
        w = want.upper()
        for i, p in enumerate(self.ports):
            if p.target.upper() == w:
                return i
        return None

    def port_for_part(self, part: str) -> int | None:
        """A port on *part* (``PART``), or on one of its pins (``PART.PIN``)."""
        i = self._find(part)
        if i is not None:
            return i
        pre = part.upper() + "."
        for k, p in enumerate(self.ports):
            if p.target.upper().startswith(pre):
                return k
        return None

    def port_for_pin(self, part: str, pin: str) -> int | None:
        i = self._find(f"{part}.{pin}")
        return i if i is not None else self.port_for_part(part)

    def port_for_rail(self, rail: str) -> int | None:
        return self._find(f"rail:{rail}")

    def covers(self, rail: str) -> bool:
        return (bool(self.rail) and self.rail.upper() == rail.upper()) \
            or self.port_for_rail(rail) is not None

    @property
    def f_max_hz(self) -> float:
        return float(self.freqs_hz[-1]) if self.freqs_hz.size else 0.0


@dataclass
class PdnLookup:
    files: list[PdnFile] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def file_for(self, rail: str) -> PdnFile | None:
        for f in self.files:
            if f.covers(rail):
                return f
        return None

    def transfer(self, rail: str, drivers: Iterable[str], victim: tuple[str, str] | None,
                 via_part: str | None, f: np.ndarray
                 ) -> tuple[np.ndarray | None, str]:
        """``(|Z|, where it came from)`` from *rail*'s driver parts to the
        victim end (``via_part`` when the victim is fed through a regulator
        or filter on *rail*, else the victim's own ``(part, pin)``).
        ``(None, why)`` when FYPA's file can't be used."""
        pf = self.file_for(rail)
        if pf is None:
            return None, f"no FYPA PDN file for {rail}"
        name = Path(pf.path).name
        a = next((i for d in drivers if (i := pf.port_for_part(d)) is not None), None)
        a_txt = pf.ports[a].target if a is not None else ""
        if a is None:
            a = pf.port_for_rail(rail)
            a_txt = f"rail:{rail}" if a is not None else ""
        if via_part:
            b = pf.port_for_part(via_part)
        elif victim:
            b = pf.port_for_pin(*victim)
        else:
            b = None
        b_txt = pf.ports[b].target if b is not None else ""
        if b is None:
            b = pf.port_for_rail(rail)
            b_txt = f"rail:{rail}" if b is not None else ""
        if a is None and b is None:
            want = via_part or (victim[0] if victim else "the victim")
            return None, (f"{name} has no port on the drivers or on {want} "
                          "(add FYPA probes there, or map ports in Models)")
        note = ""
        if a is None or b is None:
            k = b if a is None else a
            assert k is not None
            missing = "drivers" if a is None else (via_part or (victim[0] if victim else "victim"))
            note = f"; no port on the {missing}, so the self impedance at " \
                   f"{pf.ports[k].target} is used"
            a = b = k
            a_txt = b_txt = pf.ports[k].target
        from fysa.sim.netparams import interpolate
        # Z[i,j] is the voltage at i from current at j. Interpolate just
        # this path, including its phase, before taking the magnitude.
        z = interpolate(pf.freqs_hz, pf.z[:, b, a], np.asarray(f, float))
        for i in dict.fromkeys((a, b)):
            p = pf.ports[i]
            if p.model:
                note += f"; port {i + 1} {p.name}: {p.description}"
        if pf.warning:
            note += f"; {pf.warning}"
        if np.max(f) > pf.f_max_hz > 0:
            note += f"; held above {pf.f_max_hz / 1e9:g} GHz"
        lvl = f" {pf.level}" if pf.level else ""
        return np.abs(z), f"FYPA{lvl} PDN {name}, {a_txt} → {b_txt}{note}"


def load_pdn(pdn: dict[str, Any] | None) -> PdnLookup:
    """Read every configured PDN file with its port map."""
    out = PdnLookup()
    for entry in pdn_entries(pdn):
        path = str(entry["touchstone"])
        try:
            net = read_touchstone(path)
        except Exception as e:  # noqa: BLE001 - reported, the estimate is used
            out.problems.append(f"PDN file {Path(path).name} not read: {e}")
            continue
        info = pdn_map(path, net, entry.get("ports"))
        if info.warning:
            out.problems.append(f"PDN file {Path(path).name}: {info.warning}")
        unmapped = [p.name for p in info.ports if not p.target]
        if unmapped:
            out.problems.append(
                f"PDN file {Path(path).name}: port(s) {', '.join(unmapped)} map to no part"
                + ("" if ports_json_path(path).is_file() else " (no FYPA .ports.json beside it)"))
        out.files.append(PdnFile(path, info.rail, info.level, np.asarray(net.freqs_hz, float),
                                 net.z(), info.ports, info.warning))
    return out
