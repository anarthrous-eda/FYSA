"""FYSA project files (``.fysa``): what the user set up on a design.

A small JSON document saved beside the design (``<design>.fysa``), in the
style of FYPA's ``.fypa`` (:mod:`fypa.project_file`): a schema version,
additive fields that older files simply lack, paths stored relative to the
file, and an atomic save. It holds:

* the design it belongs to and the assembly variant to load,
* **net tags**: which signals are aggressors and which are victims, keyed by
  a net name (the tag covers the whole extended net that net is in),
* **pin roles**: which pins drive a signal and which receive it,
* **stackup overrides** made in the stackup editor, keyed by ply name,
* the extended-net rules, the viewer's settings, What-If scenarios and
  report settings,
* target impedances and interface profiles per net class, and the Checklist
  items the user dismissed.

When the design's folder can't be written, :func:`save_beside` falls back to
the design's per-user cache folder, as FYPA's setup sidecar does.

A project file can also be saved anywhere else (File > Save Project As…): a
version of the setup, which names its design (:func:`is_setup_file`,
:func:`design_of`, :func:`save_copy`, from FYTA's fyta/project_file.py at
commit b2ab0a4).

No Qt and no design-parser imports, so the CLI and tests use it freely.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fysa.atomic_write import write_text
from fysa.safe_paths import OtherComputerError, network_share, on_other_share, refuse_other_share

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
PROJECT_FILE_SUFFIX = ".fysa"
#: The suffix from before the rename to FYSA (the tool was TYSA). A ``.tysa``
#: beside a design is still read when there is no ``.fysa``; the next save
#: writes the ``.fysa``.
LEGACY_PROJECT_FILE_SUFFIX = ".tysa"
#: A shipped example's setup, beside its design.
EXAMPLE_SETUP_SUFFIX = ".example.fysa"
#: File name of the per-user copy inside the design's cache folder.
FALLBACK_NAME = "project.fysa"

TAG_AGGRESSOR = "aggressor"
TAG_VICTIM = "victim"
NET_TAGS = (TAG_AGGRESSOR, TAG_VICTIM)

PIN_DRIVER = "driver"
PIN_RECEIVER = "receiver"
PIN_ROLES = (PIN_DRIVER, PIN_RECEIVER)

#: Stackup override keys a ply may carry.
STACKUP_OVERRIDE_KEYS = ("thickness_mm", "dk", "df")


@dataclass(frozen=True)
class PinRole:
    designator: str
    pin: str
    role: str

    def to_dict(self) -> dict[str, str]:
        return {"designator": self.designator, "pin": self.pin, "role": self.role}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PinRole | None:
        try:
            role = str(d["role"])
            if role not in PIN_ROLES:
                return None
            return cls(str(d["designator"]), str(d["pin"]), role)
        except (KeyError, TypeError):
            return None


@dataclass
class ProjectFile:
    """In-memory model of a ``.fysa`` document. Paths are absolute in
    memory; :meth:`save` writes them relative to the file."""

    design_path: str | None = None
    source_kind: str = "altium"
    # None follows the variant Altium has selected; "" is the base design.
    variant: str | None = None
    net_tags: dict[str, str] = field(default_factory=dict)
    pin_roles: list[PinRole] = field(default_factory=list)
    stackup_overrides: dict[str, dict[str, float]] = field(default_factory=dict)
    xnet_rules: dict[str, float | None] = field(default_factory=dict)
    viewer_settings: dict[str, Any] = field(default_factory=dict)
    # What-If scenarios (fysa.whatif.WhatIf.to_dict), plain dicts so loading a
    # project needs no solver. Additive: older files have none.
    what_ifs: list[dict[str, Any]] = field(default_factory=list)
    # Report settings (target impedance, tolerance, author ...); additive.
    report_settings: dict[str, Any] = field(default_factory=dict)
    # Signals chosen by rule (fysa.signals.SignalRules.to_dict): aggressor /
    # victim net classes and name patterns; additive.
    signal_rules: dict[str, Any] = field(default_factory=dict)
    # Simulation settings (fysa.sim.settings.SimSettings.to_dict); additive.
    sim_settings: dict[str, Any] = field(default_factory=dict)
    # Part and pin models for simulation (fysa.sim.models.ModelSet.to_dict):
    # pin R/C, driver setups, IBIS assignments, PSRR, the PDN Touchstone; additive.
    models: dict[str, Any] = field(default_factory=dict)
    # Target impedances and interface profiles per net class (fysa.targets):
    # {"classes": {name: {"z_ohm", "diff", "tol_pct", "profile"}}}; additive.
    targets: dict[str, Any] = field(default_factory=dict)
    # Checklist items the user dismissed (fysa.readiness gap ids); additive.
    dismissed_gaps: list[str] = field(default_factory=list)
    # Memory interfaces (fysa.ddr_roles.DdrSetup.to_dict): controller, memories,
    # standard and speed, net roles, device timing, pin delays; additive.
    ddr: dict[str, Any] = field(default_factory=dict)
    # I2C buses (fysa.i2c_bus.I2cSetup.to_dict): buses named by hand, supplies,
    # pull-ups and device figures typed in; additive.
    i2c: dict[str, Any] = field(default_factory=dict)
    # PCI Express links (fysa.pcie_links.PcieSetup.to_dict): what the board is to
    # each, its share of the loss, the generation wanted, corrected pairs.
    pcie: dict[str, Any] = field(default_factory=dict)
    # Board check (fysa.boardcheck.setup.CheckSetup.to_dict): limits, checks switched
    # off, nets and parts sorted by hand, accepted findings.
    board_check: dict[str, Any] = field(default_factory=dict)
    # The Interfaces tab's other pages, by page (usb, lvds, mipi, spi, sd): what
    # fysa.pair_links.LinksSetup and fysa.clocked_bus.BusesSetup hold; additive.
    interfaces: dict[str, Any] = field(default_factory=dict)

    # --- tags ----------------------------------------------------------------

    def set_net_tag(self, net: str, tag: str | None) -> None:
        """Tag *net* (``None`` clears it)."""
        if tag is None:
            self.net_tags.pop(net, None)
        elif tag in NET_TAGS:
            self.net_tags[net] = tag
        else:
            raise ValueError(f"unknown net tag {tag!r}")

    def set_pin_role(self, designator: str, pin: str, role: str | None) -> None:
        """Mark a pin as driver / receiver (``None`` clears it)."""
        self.pin_roles = [p for p in self.pin_roles
                          if not (p.designator == designator and p.pin == pin)]
        if role is not None:
            if role not in PIN_ROLES:
                raise ValueError(f"unknown pin role {role!r}")
            self.pin_roles.append(PinRole(designator, pin, role))

    def pin_role(self, designator: str, pin: str) -> str | None:
        for p in self.pin_roles:
            if p.designator == designator and p.pin == pin:
                return p.role
        return None

    # --- serialisation ---------------------------------------------------------

    def to_dict(self, base: Path) -> dict[str, Any]:
        doc = {
            "schema_version": SCHEMA_VERSION,
            "design_path": _rel(self.design_path, base),
            "source_kind": self.source_kind,
            "variant": self.variant,
            "net_tags": dict(sorted(self.net_tags.items())),
            "pin_roles": [p.to_dict() for p in sorted(
                self.pin_roles, key=lambda p: (p.designator, p.pin))],
            "stackup_overrides": {k: dict(v) for k, v in self.stackup_overrides.items()},
            "xnet_rules": dict(self.xnet_rules),
            "viewer_settings": dict(self.viewer_settings),
            "what_ifs": [dict(w) for w in self.what_ifs],
            "report_settings": dict(self.report_settings),
            "signal_rules": dict(self.signal_rules),
            "sim_settings": dict(self.sim_settings),
            "models": _models_rel(self.models, base),
            "targets": dict(self.targets),
            "dismissed_gaps": sorted(self.dismissed_gaps),
        }
        if self.ddr:                      # written only when a memory interface is set up
            doc["ddr"] = dict(self.ddr)
        if self.i2c:                      # written only when something was typed in
            doc["i2c"] = dict(self.i2c)
        if self.pcie:
            doc["pcie"] = dict(self.pcie)
        if self.board_check:
            doc["board_check"] = dict(self.board_check)
        if self.interfaces:
            doc["interfaces"] = dict(self.interfaces)
        return doc

    def save(self, path: str | Path) -> None:
        path = Path(path)
        write_text(path, json.dumps(self.to_dict(path.parent), indent=2))

    @classmethod
    def load(cls, path: str | Path, *, allow_shares: bool = False) -> ProjectFile:
        """Read the file. Raises :class:`~fysa.safe_paths.OtherComputerError`
        when it names files on another computer that the user has not allowed
        (:func:`fysa.safe_paths.allow_share`), unless *allow_shares*."""
        path = Path(path)
        doc = json.loads(path.read_text(encoding="utf-8"))
        ver = int(doc.get("schema_version", 0))
        if ver > SCHEMA_VERSION:
            raise ValueError(
                f"{path.name} was written by a newer version of FYSA (schema "
                f"{ver}; this build understands {SCHEMA_VERSION}). Please update FYSA.")
        if not allow_shares:
            for linked in _linked_paths(doc):
                refuse_other_share(linked, path)
        tags = {str(k): str(v) for k, v in (doc.get("net_tags") or {}).items()
                if str(v) in NET_TAGS}
        pins = [p for p in (PinRole.from_dict(d) for d in doc.get("pin_roles") or ()
                            if isinstance(d, dict)) if p is not None]
        variant = doc.get("variant")
        return cls(
            design_path=_abs(doc.get("design_path"), path.parent),
            source_kind=str(doc.get("source_kind", "altium")),
            variant=None if variant is None else str(variant),
            net_tags=tags,
            pin_roles=pins,
            stackup_overrides=_load_stackup_overrides(doc.get("stackup_overrides")),
            xnet_rules=_load_rules(doc.get("xnet_rules")),
            viewer_settings=dict(doc.get("viewer_settings") or {}),
            what_ifs=[dict(w) for w in doc.get("what_ifs") or () if isinstance(w, dict)],
            report_settings=dict(doc.get("report_settings") or {}),
            signal_rules=dict(doc.get("signal_rules") or {}),
            sim_settings=dict(doc.get("sim_settings") or {}),
            models=_models_abs(dict(doc.get("models") or {}), path.parent),
            targets=dict(doc.get("targets") or {}) if isinstance(doc.get("targets"), dict)
            else {},
            dismissed_gaps=[str(g) for g in doc.get("dismissed_gaps") or ()
                            if isinstance(g, str)],
            ddr=dict(doc.get("ddr") or {}) if isinstance(doc.get("ddr"), dict) else {},
            i2c=dict(doc.get("i2c") or {}) if isinstance(doc.get("i2c"), dict) else {},
            pcie=dict(doc.get("pcie") or {}) if isinstance(doc.get("pcie"), dict) else {},
            board_check=(dict(doc["board_check"]) if isinstance(doc.get("board_check"), dict)
                         else {}),
            interfaces=dict(doc.get("interfaces") or {})
            if isinstance(doc.get("interfaces"), dict) else {},
        )


def _linked_paths(doc: Any) -> list[str]:
    """Every file path stored in a ``.fysa`` document, as written."""
    if not isinstance(doc, dict):
        return []
    paths: list[Any] = [doc.get("design_path")]
    # Model files (IBIS, Touchstone), and whatever a scenario or the report
    # settings name under the same keys.
    left: list[Any] = [doc.get("models"), doc.get("what_ifs"), doc.get("report_settings")]
    while left:
        v = left.pop()
        if isinstance(v, dict):
            paths += [v.get(k) for k in ("ibis", "touchstone", "file", "folder")]
            left += v.values()
        elif isinstance(v, list):
            left += v
    return [p for p in paths if isinstance(p, str) and p]


def other_shares(path: str | Path) -> list[str]:
    """The shares on other computers (``//server/share``) that the project
    file at *path* names and the user has not allowed."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted({network_share(p) or "" for p in _linked_paths(doc)
                   if on_other_share(p, path)})


# --- where it lives ------------------------------------------------------------

def project_path_for(design: str | Path) -> Path:
    """``<design stem>.fysa`` beside the design file."""
    d = Path(design)
    return d.with_name(d.stem + PROJECT_FILE_SUFFIX)


def legacy_project_path_for(design: str | Path) -> Path:
    """``<design stem>.tysa``: where the project file was saved before the
    tool was renamed from TYSA to FYSA."""
    d = Path(design)
    return d.with_name(d.stem + LEGACY_PROJECT_FILE_SUFFIX)


def example_setup_for(design: str | Path) -> Path:
    """``<design stem>.example.fysa``: the setup a shipped example starts
    with. Only read: the user's changes go to the design's own ``.fysa``."""
    d = Path(design)
    return d.with_name(d.stem + EXAMPLE_SETUP_SUFFIX)


def fallback_path_for(design: str | Path) -> Path:
    """The per-user copy, in the design's cache folder."""
    from fysa.board import project_cache_dir
    return project_cache_dir(Path(design)) / FALLBACK_NAME


def is_setup_file(path: str | Path) -> bool:
    """True for a ``.fysa`` (or ``.tysa``) holding a design's setup, saved
    beside it or anywhere else (File > Save Project As…): the design is the
    file its ``design_path`` names. Reads the file."""
    p = Path(path)
    if p.suffix.lower() not in (PROJECT_FILE_SUFFIX, LEGACY_PROJECT_FILE_SUFFIX):
        return False
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and "schema_version" in doc


def design_of(path: str | Path) -> Path | None:
    """The design a setup file (:func:`is_setup_file`) belongs to, as it
    names it (None when it names none); it may no longer be there."""
    pf = ProjectFile.load(path)
    return Path(pf.design_path) if pf.design_path else None


def is_default_project_path(design: str | Path, project_path: str | Path | None) -> bool:
    """True when *project_path* is where the design's own project file is
    kept (:func:`project_path_for`, the ``.tysa`` from before the rename or
    the per-user copy), or None."""
    if project_path is None:
        return True
    key = _path_key(project_path)
    return key in {_path_key(project_path_for(design)), _path_key(legacy_project_path_for(design)),
                   _path_key(fallback_path_for(design))}


def save_copy(project: ProjectFile, target: str | Path) -> Path:
    """Write *project* to *target*, a ``.fysa`` anywhere, with its paths
    relative to *target*; the design stays where it is. Returns the path
    written."""
    target = Path(target)
    if target.suffix.lower() != PROJECT_FILE_SUFFIX:
        target = target.with_name(target.name + PROJECT_FILE_SUFFIX)
    project.save(target)
    return target


def _path_key(p: str | Path) -> str:
    return str(Path(p).resolve()).replace("\\", "/").lower()


def load_beside(design: str | Path) -> ProjectFile:
    """The design's project file: beside it, else the per-user copy, else the
    setup it ships with (an example), else a new empty one for this design."""
    for p in (project_path_for(design), legacy_project_path_for(design),
              fallback_path_for(design), example_setup_for(design)):
        if p.is_file():
            try:
                return ProjectFile.load(p)
            except OtherComputerError:
                raise       # not a file to start over from, or to save over
            except (OSError, ValueError) as e:
                log.warning("Could not read %s (%s); starting a new project.", p, e)
                break
    from fysa.importers.design_source import kind_of_path
    return ProjectFile(design_path=str(Path(design).resolve()),
                       source_kind=kind_of_path(design))


def save_beside(project: ProjectFile, design: str | Path) -> Path:
    """Save beside the design; on a folder that can't be written, save the
    per-user copy instead. Returns the path written."""
    target = project_path_for(design)
    try:
        project.save(target)
        return target
    except OSError as e:
        fb = fallback_path_for(design)
        log.info("Can't write %s (%s); saving the project to %s", target, e, fb)
        fb.parent.mkdir(parents=True, exist_ok=True)
        project.save(fb)
        return fb


# --- helpers -----------------------------------------------------------------

def _load_stackup_overrides(raw: Any) -> dict[str, dict[str, float]]:
    """Malformed or negative entries are dropped, so a hand-edited file still
    opens."""
    out: dict[str, dict[str, float]] = {}
    if not isinstance(raw, dict):
        return out
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        clean: dict[str, float] = {}
        for k in STACKUP_OVERRIDE_KEYS:
            try:
                v = float(entry[k])
            except (KeyError, TypeError, ValueError):
                continue
            if v >= 0.0:       # also rejects NaN
                clean[k] = v
        if clean:
            out[str(name)] = clean
    return out


def _load_rules(raw: Any) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    if not isinstance(raw, dict):
        return out
    for k in ("max_series_ohm", "min_series_farad"):
        if k in raw:
            try:
                out[k] = None if raw[k] is None else float(raw[k])
            except (TypeError, ValueError):
                continue
    return out


def _models_rel(models: dict[str, Any], base: Path) -> dict[str, Any]:
    """Model file paths (IBIS, Touchstone) written relative to the project."""
    return _map_model_paths(models, lambda p: _rel(p, base))


def _models_abs(models: dict[str, Any], base: Path) -> dict[str, Any]:
    return _map_model_paths(models, lambda p: _abs(p, base))


def _map_model_paths(models: dict[str, Any], fn) -> dict[str, Any]:
    import copy
    out = copy.deepcopy(models)
    for part in (out.get("parts") or {}).values():
        if isinstance(part, dict) and part.get("ibis"):
            part["ibis"] = fn(part["ibis"])
    pdn = out.get("pdn")
    if isinstance(pdn, dict) and pdn.get("touchstone"):
        pdn["touchstone"] = fn(pdn["touchstone"])
    for entry in (pdn or {}).get("files") or [] if isinstance(pdn, dict) else []:
        if isinstance(entry, dict) and entry.get("touchstone"):
            entry["touchstone"] = fn(entry["touchstone"])
    return out


def _rel(p: str | None, base: Path) -> str | None:
    if not p:
        return None
    ap = Path(p).resolve()
    try:
        return os.path.relpath(ap, base.resolve())
    except (ValueError, OSError):      # another drive on Windows
        return str(ap)


def _abs(p: str | None, base: Path) -> str | None:
    if not p:
        return None
    pp = Path(p)
    return str(pp if pp.is_absolute() or network_share(p) else (base / pp).resolve())
