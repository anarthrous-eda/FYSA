"""What-If scenarios: change the stackup or trace widths, re-solve the
impedances, and compare to the base.

A scenario is a named set of changes on top of the base design (as FYPA's
:mod:`fypa.whatif`):

* **stackup changes** - a ply's thickness, Dk or Df, applied on top of the
  project's own stackup overrides;
* **width changes** - every trace of one width on one layer re-drawn at
  another width.

Running a scenario solves every routed signal's cross-section with the
changes applied and compares each against the base solve, never against
another scenario. Later phases add what-ifs that need simulation (spacing,
guard traces, series R, edge rate).

Qt-free; scenarios are stored in the project file as plain dicts.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tysa.board import Board
from tysa.impedance import ImpedanceRow, impedance_rows
from tysa.solver2d.board_xsec import trace_impedance
from tysa.stackup import Stackup, build_stackup

STACKUP_KEYS = ("thickness_mm", "dk", "df")


@dataclass
class WidthChange:
    layer: str            # layer name, as the stackup names it
    from_mm: float
    to_mm: float

    def to_dict(self) -> dict[str, Any]:
        return {"layer": self.layer, "from_mm": self.from_mm, "to_mm": self.to_mm}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> WidthChange | None:
        try:
            w = cls(str(d["layer"]), float(d["from_mm"]), float(d["to_mm"]))
        except (KeyError, TypeError, ValueError):
            return None
        return w if w.from_mm > 0 and w.to_mm > 0 else None


@dataclass
class WhatIf:
    name: str
    stackup_overrides: dict[str, dict[str, float]] = field(default_factory=dict)
    width_changes: list[WidthChange] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def is_empty(self) -> bool:
        return not self.stackup_overrides and not self.width_changes

    def describe(self) -> str:
        parts = []
        for ply, ov in sorted(self.stackup_overrides.items()):
            vals = ", ".join(f"{k.replace('_mm', '')} {v:g}" for k, v in sorted(ov.items()))
            parts.append(f"{ply}: {vals}")
        for w in self.width_changes:
            parts.append(f"{w.layer}: {w.from_mm:g} mm traces at {w.to_mm:g} mm")
        return "; ".join(parts) or "no changes"

    def new_width(self, layer: str, width_mm: float) -> float:
        for w in self.width_changes:
            if w.layer == layer and abs(w.from_mm - width_mm) < 1e-6:
                return w.to_mm
        return width_mm

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name,
                "stackup_overrides": {k: dict(v) for k, v in self.stackup_overrides.items()},
                "width_changes": [w.to_dict() for w in self.width_changes]}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> WhatIf:
        ovs: dict[str, dict[str, float]] = {}
        for ply, entry in (d.get("stackup_overrides") or {}).items():
            if not isinstance(entry, dict):
                continue
            clean = {}
            for k in STACKUP_KEYS:
                try:
                    v = float(entry[k])
                except (KeyError, TypeError, ValueError):
                    continue
                if v >= 0:
                    clean[k] = v
            if clean:
                ovs[str(ply)] = clean
        widths = [w for w in (WidthChange.from_dict(x) for x in d.get("width_changes") or ()
                              if isinstance(x, dict)) if w is not None]
        return cls(name=str(d.get("name") or "Scenario"), stackup_overrides=ovs,
                   width_changes=widths, id=str(d.get("id") or uuid.uuid4().hex[:12]))


def scenario_stackup(board: Board, scenario: WhatIf) -> Stackup:
    """The board's stackup with the project's overrides, then the
    scenario's, applied (a scenario value wins)."""
    merged: dict[str, dict[str, float]] = {k: dict(v) for k, v in board.stackup_overrides.items()}
    for ply, ov in scenario.stackup_overrides.items():
        merged.setdefault(ply, {}).update(ov)
    return build_stackup(board.extract, merged)


@dataclass(frozen=True, slots=True)
class CompareRow:
    net: str
    layer: str
    layer_id: int
    width_mm: float
    new_width_mm: float
    length_mm: float
    base_z0: float
    z0: float
    base_delay_ps: float
    delay_ps: float

    @property
    def delta_pct(self) -> float:
        return (self.z0 - self.base_z0) / self.base_z0 * 100.0


@dataclass(frozen=True)
class WhatIfResult:
    scenario: WhatIf
    rows: tuple[CompareRow, ...]

    def summary(self) -> str:
        if not self.rows:
            return "No routed signals to compare."
        d = [r.delta_pct for r in self.rows]
        worst = max(self.rows, key=lambda r: abs(r.delta_pct))
        return (f"{len(self.rows)} traces: Z0 changes {min(d):+.1f} % to {max(d):+.1f} % "
                f"(largest: {worst.net} on {worst.layer}, {worst.base_z0:.1f} → "
                f"{worst.z0:.1f} Ω)")


def run_whatif(board: Board, scenario: WhatIf,
               base_rows: list[ImpedanceRow] | None = None,
               progress: Callable[[int, int], None] | None = None) -> WhatIfResult:
    """Solve the scenario and compare it with the base, row by row."""
    base = base_rows if base_rows is not None else impedance_rows(board)
    st = scenario_stackup(board, scenario)
    combos = sorted({(r.layer_id, scenario.new_width(r.layer, r.width_mm)) for r in base})
    solved = {}
    for i, (lid, w) in enumerate(combos):
        solved[(lid, w)] = trace_impedance(st, lid, w)
        if progress is not None:
            progress(i + 1, len(combos))
    rows = []
    for r in base:
        nw = scenario.new_width(r.layer, r.width_mm)
        z = solved[(r.layer_id, nw)]
        rows.append(CompareRow(net=r.net, layer=r.layer, layer_id=r.layer_id,
                               width_mm=r.width_mm, new_width_mm=nw, length_mm=r.length_mm,
                               base_z0=r.z0, z0=z.z0, base_delay_ps=r.delay_ps,
                               delay_ps=z.delay_ps_per_mm * r.length_mm))
    return WhatIfResult(scenario=scenario, rows=tuple(rows))
