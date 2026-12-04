"""Target impedances per net, from the design's net classes.

A net's target comes from, in order:

1. the project (``targets.classes.<class>``: ``z_ohm``, ``diff``, ``tol_pct``
   and / or ``profile``), set on the Impedance tab or by hand;
2. an impedance written in its class's name: ``50Z``, ``Z50``, ``50R``,
   ``50_OHM``, ``90Z_Diff``, ``DIFF100`` (20 to 150 ohm);
3. an interface keyword in the class name (``USB``, ``PCIE3``, ``LVDS`` ...),
   which gives the profile's impedance. This is an assumption and is
   labelled as one.

A target with no ``DIFF`` in the name is differential when every net of the
class is one leg of a differential pair. Nets with no class target use the
fallback typed on the Impedance tab, if any (single-ended;
``targets.fallback_ohm`` in the project).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from fysa import profiles as prof

SRC_PROJECT = "project"
SRC_NAME = "class name"
SRC_PROFILE = "interface keyword (assumption)"
SRC_FALLBACK = "Impedance tab"

Z_MIN, Z_MAX = 20.0, 150.0
DEFAULT_TOL_PCT = 10.0

_NUM = r"(\d{2,3}(?:\.\d)?)"
_PATTERNS = (
    re.compile(rf"(?<![0-9.A-Z]){_NUM}_?(?:Z0?|R|OHMS?|Ω)(?![A-Z0-9])"),   # 50Z, 100R, 50_OHM
    re.compile(rf"(?<![A-Z])Z(?:0|DIFF|D)?_?{_NUM}(?![0-9])"),              # Z50, Z0_50, ZDIFF100
    re.compile(rf"(?<![A-Z])DIFF_?{_NUM}(?![0-9])"),                        # DIFF100
    re.compile(rf"(?<![0-9.A-Z]){_NUM}_?DIFF(?![A-Z0-9])"),                 # 100_DIFF
)
_DIFF = re.compile(r"(?<![A-Z])(?:DIFF|ZDIFF|ZD|DP|PAIR)(?![A-Z])")


@dataclass(frozen=True)
class Target:
    z_ohm: float
    diff: bool
    tol_pct: float
    source: str
    cls: str = ""
    profile: str | None = None

    @property
    def window(self) -> tuple[float, float]:
        return (self.z_ohm * (1 - self.tol_pct / 100), self.z_ohm * (1 + self.tol_pct / 100))

    def describe(self) -> str:
        return (f"{self.z_ohm:g} Ω{' diff' if self.diff else ''} ± {self.tol_pct:g} % "
                f"({self.source}{': ' + self.cls if self.cls else ''})")


def parse_class_name(name: str) -> tuple[float, bool | None] | None:
    """``(ohms, differential?)`` written in a class name, or ``None``.
    The second value is ``None`` when the name does not say."""
    text = re.sub(r"[^A-Z0-9.Ω]+", "_", name.upper())
    for pat in _PATTERNS:
        m = pat.search(text)
        if m is None:
            continue
        z = float(m.group(1))
        if Z_MIN <= z <= Z_MAX:
            return z, (True if _DIFF.search(text) else None)
    return None


def _pair_nets(dc) -> set[str]:
    return {n for p in dc.diff_pairs for n in (p.positive, p.negative)}


def class_targets(board, project=None) -> dict[str, Target]:
    """A target per net class that has one."""
    from fysa.importers.netclasses import design_classes
    dc = design_classes(board)
    paired = _pair_nets(dc)
    user: dict[str, Any] = {}
    if project is not None:
        user = {str(k).lower(): v for k, v in
                ((project.targets or {}).get("classes") or {}).items() if isinstance(v, dict)}
    out: dict[str, Target] = {}
    for cls, members in dc.net_classes.items():
        all_paired = bool(members) and all(n in paired for n in members)
        u = user.get(cls.lower())
        if u is not None:
            p = prof.get(u.get("profile"))
            try:
                z = float(u["z_ohm"]) if u.get("z_ohm") is not None else (p.z_ohm if p else None)
            except (TypeError, ValueError):
                z = None
            if z is not None and z > 0:
                diff = u.get("diff")
                tol = u.get("tol_pct")
                out[cls] = Target(
                    z_ohm=z, diff=bool(diff) if diff is not None else (p.diff if p else all_paired),
                    tol_pct=float(tol) if tol is not None else (p.tol_pct if p else DEFAULT_TOL_PCT),
                    source=SRC_PROJECT, cls=cls, profile=p.id if p else None)
                continue
        p = prof.profile_for_name(cls)
        parsed = parse_class_name(cls)
        if parsed is not None:
            z, diff = parsed
            out[cls] = Target(z_ohm=z, diff=all_paired if diff is None else diff,
                              tol_pct=p.tol_pct if p else DEFAULT_TOL_PCT, source=SRC_NAME,
                              cls=cls, profile=p.id if p else None)
        elif p is not None:
            out[cls] = Target(z_ohm=p.z_ohm, diff=p.diff, tol_pct=p.tol_pct,
                              source=SRC_PROFILE, cls=cls, profile=p.id)
    return out


def fallback_target(project) -> tuple[float, float] | None:
    """``(ohms, tolerance %)`` of the project's fallback target (for nets in
    no class with one), or ``None``."""
    t = (project.targets or {}) if project is not None else {}
    try:
        z = float(t.get("fallback_ohm") or 0.0)
        tol = float(t.get("fallback_tol_pct") or DEFAULT_TOL_PCT)
    except (TypeError, ValueError):
        return None
    return (z, tol) if z > 0 else None


def net_targets(board, project=None, fallback_ohm: float | None = None,
                fallback_tol_pct: float = DEFAULT_TOL_PCT) -> dict[str, Target]:
    """A target per net: its class's (the first class with one), else the
    fallback (*fallback_ohm*, or the project's)."""
    from fysa.importers.netclasses import design_classes
    if fallback_ohm is None:
        fb = fallback_target(project)
        if fb is not None:
            fallback_ohm, fallback_tol_pct = fb
    dc = design_classes(board)
    ct = class_targets(board, project)
    out: dict[str, Target] = {}
    for cls, t in ct.items():
        for n in dc.nets_in(cls):
            out.setdefault(n, t)
    if fallback_ohm is not None and fallback_ohm > 0:
        fb = Target(fallback_ohm, False, fallback_tol_pct, SRC_FALLBACK)
        for n in board.nets:
            if board.net_role(n) == "signal":
                out.setdefault(n, fb)
    return out


def pair_profile(board, project, positive: str, negative: str):
    """``(Target | None, Profile | None)`` of a differential pair, from
    either leg's class."""
    nt = net_targets(board, project)
    t = nt.get(positive) or nt.get(negative)
    return t, (prof.get(t.profile) if t is not None else None)


def set_class_target(project, cls: str, *, z_ohm: float | None = None,
                     diff: bool | None = None, tol_pct: float | None = None,
                     profile: str | None = None, clear: bool = False) -> None:
    """Write (or with *clear*, remove) a class's target in the project."""
    classes = dict((project.targets or {}).get("classes") or {})
    if clear:
        classes.pop(cls, None)
    else:
        entry = {k: v for k, v in (("z_ohm", z_ohm), ("diff", diff), ("tol_pct", tol_pct),
                                   ("profile", profile)) if v is not None}
        if entry:
            classes[cls] = entry
    project.targets = {**(project.targets or {}), "classes": classes}
