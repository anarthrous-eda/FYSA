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
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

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


@dataclass
class PdnFile:
    path: str
    rail: str                    # "" when the port map is missing
    level: str
    freqs_hz: np.ndarray
    z: np.ndarray                # (F, N, N) ohms
    ports: list[PdnPort]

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
        z = interpolate(pf.freqs_hz, pf.z, np.asarray(f, float))[:, a, b]
        if np.max(f) > pf.f_max_hz > 0:
            note += f"; held above {pf.f_max_hz / 1e9:g} GHz"
        lvl = f" {pf.level}" if pf.level else ""
        return np.abs(z), f"FYPA{lvl} PDN {name}, {a_txt} → {b_txt}{note}"


def load_pdn(pdn: dict[str, Any] | None) -> PdnLookup:
    """Read every configured PDN file with its port map."""
    from fysa.sim.touchstone import read_touchstone

    out = PdnLookup()
    for entry in pdn_entries(pdn):
        path = str(entry["touchstone"])
        try:
            net = read_touchstone(path)
        except Exception as e:  # noqa: BLE001 - reported, the estimate is used
            out.problems.append(f"PDN file {Path(path).name} not read: {e}")
            continue
        doc = read_port_map(path) or {}
        by_name: dict[str, str] = {}
        for p in doc.get("ports") or []:
            if isinstance(p, dict) and p.get("name") and p.get("designator"):
                by_name[str(p["name"])] = str(p["designator"])
        overrides = {str(k): str(v).strip() for k, v in (entry.get("ports") or {}).items()
                     if str(v).strip()}
        ports = []
        for n in net.ports:
            if n in overrides:
                ports.append(PdnPort(n, overrides[n], "override"))
            elif n in by_name:
                ports.append(PdnPort(n, by_name[n], "FYPA"))
            else:
                ports.append(PdnPort(n, "", ""))
        unmapped = [p.name for p in ports if not p.target]
        if unmapped:
            out.problems.append(
                f"PDN file {Path(path).name}: port(s) {', '.join(unmapped)} map to no part"
                + ("" if doc else " (no FYPA .ports.json beside it)"))
        out.files.append(PdnFile(path, str(doc.get("rail") or ""), str(doc.get("level") or ""),
                                 np.asarray(net.freqs_hz, float), net.z(), ports))
    return out
