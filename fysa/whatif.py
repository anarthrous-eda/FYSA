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
another scenario. Each trace's loss per mm is compared with it, from the
simulations' own loss model (:func:`fysa.trace_props.unit_loss`). :func:`compare_scenario` can also run the coupling scan,
the noise simulation and the signal-integrity check on the changed board
(:func:`scenario_board`) and compare those. They are the same analyses the
other tabs run: a scenario only hands them another stackup and other widths.
A width change keeps every trace's centre-line, so gaps close by half of
each trace's change; the copper read for the supply and return-path parts of
the noise budget stays as drawn.

Qt-free; scenarios are stored in the project file as plain dicts.
"""
from __future__ import annotations

import uuid
import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from fysa.board import Board
from fysa.impedance import ImpedanceRow, impedance_rows
from fysa.side_copper import mean_impedance, side_copper_on
from fysa.solver2d.batch import run_all
from fysa.solver2d.board_xsec import trace_impedance
from fysa.sim.settings import SimSettings
from fysa.stackup import Stackup, build_stackup

if TYPE_CHECKING:
    from fysa.project_file import ProjectFile

STACKUP_KEYS = ("thickness_mm", "dk", "df")
_KEY_LABEL = {"thickness_mm": "thickness", "dk": "Dk", "df": "Df"}

#: The analyses a scenario can compare besides the impedances.
COUPLING = "coupling"
NOISE = "noise"
SI = "si"
ANALYSES = (COUPLING, NOISE, SI)
ANALYSIS_LABEL = {COUPLING: "Coupling", NOISE: "Noise", SI: "Signal integrity"}
#: What each compares, and its unit.
ANALYSIS_METRIC = {COUPLING: ("Worst crosstalk estimate", "%"),
                   NOISE: ("Total peak at the receiver", "µV"),
                   SI: ("Worst overshoot", "%")}


class Cancelled(BaseException):
    """The user stopped the run. Not an ``Exception``, so an analysis that
    carries on past a net it can't simulate doesn't carry on past this."""


@dataclass(frozen=True)
class Change:
    """One change of a scenario, for the list that can take each back."""
    text: str
    ply: str | None = None
    key: str | None = None
    width: WidthChange | None = None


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

    def changes(self, stackup: Stackup | None = None) -> list[Change]:
        """Each change on its own, with the value it replaces when
        *stackup* (the base design's) is given."""
        base = {p.name: p for p in stackup.plies} if stackup is not None else {}
        out = []
        for ply, ov in sorted(self.stackup_overrides.items()):
            for k, v in sorted(ov.items()):
                old = getattr(base.get(ply), k, None)
                was = "" if old is None else f"{old:.4g} → "
                unit = " mm" if k == "thickness_mm" else ""
                out.append(Change(f"{ply}: {_KEY_LABEL[k]} {was}{v:g}{unit}", ply=ply, key=k))
        out += [Change(f"{w.layer}: {w.from_mm:g} mm traces → {w.to_mm:g} mm", width=w)
                for w in self.width_changes]
        return out

    def undo(self, change: Change) -> None:
        """Take one of :meth:`changes` back to the base design's value."""
        if change.width is not None:
            self.width_changes = [w for w in self.width_changes if w != change.width]
        elif change.ply is not None and change.key is not None:
            ov = self.stackup_overrides.get(change.ply, {})
            ov.pop(change.key, None)
            if not ov:
                self.stackup_overrides.pop(change.ply, None)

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


def merged_overrides(board: Board, scenario: WhatIf) -> dict[str, dict[str, float]]:
    """The project's stackup overrides with the scenario's on top."""
    merged: dict[str, dict[str, float]] = {k: dict(v) for k, v in board.stackup_overrides.items()}
    for ply, ov in scenario.stackup_overrides.items():
        merged.setdefault(ply, {}).update(ov)
    return merged


def scenario_stackup(board: Board, scenario: WhatIf) -> Stackup:
    """The board's stackup with the project's overrides, then the
    scenario's, applied (a scenario value wins)."""
    return build_stackup(board.extract, merged_overrides(board, scenario))


def scenario_board(board: Board, scenario: WhatIf | None = None) -> Board:
    """A board of its own with the scenario's stackup and trace widths, for
    any analysis to run on; *board* is not touched. With no scenario, the
    board as it is now: later stackup edits don't reach the copy."""
    s = scenario or WhatIf("base")
    b = replace(board, stackup_overrides=merged_overrides(board, s))
    # What the scenario can't change is worked out once, on the real board.
    for name in ("net_names", "nets", "power_nets", "not_fitted", "components"):
        b.__dict__[name] = getattr(board, name)
    if board.copper_shapes is not None:
        b.attach_copper(board.copper_shapes)
    names = {c.layer_id: c.name for c in board.stackup.copper}
    traces = board.traces
    if s.width_changes:
        traces = {(net, lid): [replace(t, segments=tuple(
            replace(g, width_mm=s.new_width(names.get(lid, ""), round(g.width_mm, 4)))
            for g in t.segments)) for t in runs] for (net, lid), runs in traces.items()}
    b.__dict__["traces"] = traces
    return b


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
    #: Matched-line loss (dB/mm) by frequency (Hz).
    base_loss: Mapping[float, float] = field(default_factory=dict, hash=False)
    loss: Mapping[float, float] = field(default_factory=dict, hash=False)

    @property
    def delta_pct(self) -> float:
        return (self.z0 - self.base_z0) / self.base_z0 * 100.0

    def loss_delta_pct(self, hz: float) -> float:
        """How far the loss per mm at *hz* moves (%)."""
        return (self.loss[hz] - self.base_loss[hz]) / self.base_loss[hz] * 100.0


@dataclass(frozen=True, slots=True)
class MetricRow:
    """One net (or aggressor and victim) of an analysis, base against
    scenario. A value is None when that side has none (no coupling found, or
    the net could not be simulated)."""
    name: str
    base: float | None
    value: float | None
    base_flag: bool = False
    flag: bool = False
    note: str = ""

    @property
    def change(self) -> float | None:
        return None if self.base is None or self.value is None else self.value - self.base


@dataclass(frozen=True)
class WhatIfResult:
    scenario: WhatIf
    rows: tuple[CompareRow, ...]
    #: Analysis (:data:`ANALYSES`) -> its rows, largest change first.
    metrics: Mapping[str, tuple[MetricRow, ...]] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    #: What the base design was when this ran (:func:`base_fingerprint`).
    fingerprint: str = ""

    def is_stale(self, board: Board, project: ProjectFile) -> bool:
        """The base design has changed in something this result rests on."""
        return self.fingerprint != base_fingerprint(board, project, self.metrics)

    @property
    def largest(self) -> CompareRow | None:
        return max(self.rows, key=lambda r: abs(r.delta_pct)) if self.rows else None

    @property
    def loss_hz(self) -> float | None:
        """The frequency a scenario's loss is summed up at: the highest."""
        return max(self.rows[0].loss, default=None) if self.rows else None

    @property
    def largest_loss(self) -> CompareRow | None:
        """The trace whose loss per mm moves the most at :attr:`loss_hz`."""
        hz = self.loss_hz
        return None if hz is None else max(self.rows, key=lambda r: abs(r.loss_delta_pct(hz)))

    def net_changes(self) -> dict[str, float]:
        """Net -> its impedance change (%), weighted by routed length."""
        total: dict[str, float] = {}
        acc: dict[str, float] = {}
        for r in self.rows:
            total[r.net] = total.get(r.net, 0.0) + r.length_mm
            acc[r.net] = acc.get(r.net, 0.0) + r.length_mm * r.delta_pct
        return {n: acc[n] / t for n, t in total.items() if t > 0}

    def summary(self) -> str:
        if not self.rows:
            return "No routed signals to compare."
        d = [r.delta_pct for r in self.rows]
        worst = max(self.rows, key=lambda r: abs(r.delta_pct))
        text = (f"{len(self.rows)} traces: Z0 changes {min(d):+.1f} % to {max(d):+.1f} % "
                f"(largest: {worst.net} on {worst.layer}, {worst.base_z0:.1f} → "
                f"{worst.z0:.1f} Ω)")
        if (hz := self.loss_hz) is not None:
            q = [r.loss_delta_pct(hz) for r in self.rows]
            text += (f". Loss per mm at {hz / 1e9:g} GHz changes {min(q):+.1f} % to "
                     f"{max(q):+.1f} %")
        return text


def run_whatif(board: Board, scenario: WhatIf,
               base_rows: list[ImpedanceRow] | None = None,
               progress: Callable[[int, int], None] | None = None,
               settings: SimSettings | None = None) -> WhatIfResult:
    """Solve the scenario and compare it with the base, row by row. The
    losses take the copper roughness and dispersion of *settings*."""
    from fysa.trace_props import unit_loss
    settings = settings or SimSettings()
    after = scenario_board(board, scenario)
    base = (base_rows if base_rows is not None
            else impedance_rows(board, sides=settings.side_copper))
    st = scenario_stackup(board, scenario)
    # A pour keeps its clearance: ground copper beside a trace stays as far
    # from its edge when the trace gets wider.
    beside = {r: [(ln, sides) for ln, sides, _z in r.parts] or [(r.length_mm, None)] for r in base}
    combos = list(dict.fromkeys((r.layer_id, scenario.new_width(r.layer, r.width_mm), q)
                                for r in base for _ln, q in beside[r]))
    solved = dict(zip(combos, run_all([lambda k=k: trace_impedance(st, *k) for k in combos],
                                      progress), strict=True))
    loss = {k: unit_loss(after, z, settings) for k, z in solved.items()}
    base_loss = {k: unit_loss(board, trace_impedance(board.stackup, *k), settings)
                 for k in dict.fromkeys((r.layer_id, r.width_mm, q)
                                        for r in base for _ln, q in beside[r])}

    def mean_loss(of: dict, r: ImpedanceRow, w: float) -> dict[float, float]:
        parts = [(ln, of[(r.layer_id, w, q)]) for ln, q in beside[r]]
        total = sum(ln for ln, _v in parts)
        return {f: sum(ln * v[f] for ln, v in parts) / total for f in parts[0][1]}
    rows = []
    for r in base:
        nw = scenario.new_width(r.layer, r.width_mm)
        z = mean_impedance([(ln, solved[(r.layer_id, nw, q)]) for ln, q in beside[r]])
        rows.append(CompareRow(net=r.net, layer=r.layer, layer_id=r.layer_id,
                               width_mm=r.width_mm, new_width_mm=nw, length_mm=r.length_mm,
                               base_z0=r.z0, z0=z.z0, base_delay_ps=r.delay_ps,
                               delay_ps=z.delay_ps_per_mm * r.length_mm,
                               base_loss=mean_loss(base_loss, r, r.width_mm),
                               loss=mean_loss(loss, r, nw)))
    return WhatIfResult(scenario=scenario, rows=tuple(rows))


# --- against the base design, with the other analyses -----------------------------

def base_fingerprint(board: Board, project: ProjectFile, analyses: Sequence[str] | Mapping = ()
                     ) -> str:
    """A key for what a comparison rests on in the base design. Impedances
    depend on the stackup (and the board), and losses on two of the
    simulation settings; the other analyses on the tags, models and all the
    simulation settings too."""
    s = SimSettings.from_dict(project.sim_settings)
    doc: dict[str, Any] = {"board": [str(board.path), id(board.extract)],
                           "stackup": board.stackup_overrides,
                           "loss": [s.roughness_um, s.dispersion],
                           "beside": [s.side_copper, bool(board.copper_shapes)]}
    if any(a in analyses for a in ANALYSES):
        doc.update(net_tags=project.net_tags, signal_rules=project.signal_rules,
                   pin_roles=sorted((p.designator, p.pin, p.role) for p in project.pin_roles),
                   xnet_rules=project.xnet_rules, sim_settings=project.sim_settings,
                   models=project.models,
                   scan=project.viewer_settings.get("coupling_scan"))
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class BaseResults:
    """The base design's side of the comparison, kept between scenarios."""
    rows: list[ImpedanceRow]
    #: Analysis -> name -> (value, flagged).
    metrics: dict[str, dict[str, tuple[float, bool]]] = field(default_factory=dict)
    #: The same-layer coupled stretches, to see which gaps a scenario closes.
    stretches: list[Any] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    fingerprint: str = ""


def _run_analyses(board: Board, project: ProjectFile, analyses: Sequence[str], copper,
                  say: Callable[[str], None], *, use_cache: bool
                  ) -> tuple[dict[str, dict[str, tuple[float, bool]]], list[Any], list[str]]:
    """The chosen analyses on *board*, as their own tabs run them: values and
    flags by name, the coupled stretches, and what was skipped."""
    from fysa.board import project_cache_dir
    from fysa.coupling import choose_signals, run_scan
    from fysa.xnets import XnetRules, build_extended_nets
    r = project.xnet_rules
    xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                 r.get("min_series_farad", 10e-9)))
    out: dict[str, dict[str, tuple[float, bool]]] = {}
    stretches: list[Any] = []
    notes: list[str] = []
    scan = None
    if NOISE in analyses:
        from fysa.scan import run_phase1
        from fysa.sim.crosstalk import run_noise
        from fysa.sim.supply import run_supply
        p1 = run_phase1(board, project, copper=copper, progress=say, use_cache=use_cache)
        scan = p1.coupling
        noise = run_noise(board, project, xnets, scan, progress=say)
        supply = run_supply(board, project, xnets, scan, noise, returns=p1.returns,
                            copper=copper, progress=say)
        totals = {b.victim: b.peak_v for b in supply.budgets}
        limit = noise.settings.noise_limit_v
        out[NOISE] = {}
        for v in noise.victims:
            peak = totals.get(v.victim, v.peak_rx_v)
            out[NOISE][v.victim] = (peak * 1e6, v.flagged or peak > limit)
        notes += [f"Noise skipped {x}" for x in noise.skipped]
    elif COUPLING in analyses:
        scan = run_scan(board, project, xnets=xnets, progress=say,
                        cache_dir=project_cache_dir(board.path) if use_cache else None)
    if scan is not None:
        from fysa.coupling import SAME
        stretches = [x for p in scan.pairs for x in p.stretches if x.kind == SAME]
        if COUPLING in analyses:
            limit_pct = _xtalk_limit(project)
            out[COUPLING] = {f"{p.aggressor} → {p.victim}":
                             (100.0 * p.score, 100.0 * p.score > limit_pct)
                             for p in scan.pairs}
    if SI in analyses:
        from fysa.sim.si import run_si
        names, *_ = choose_signals(board, project, xnets)
        si = run_si(board, project, xnets, names, eyes=0, progress=say)
        out[SI] = {n.net: (100.0 * n.worst_overshoot, n.flagged) for n in si.nets}
        notes += [f"Signal integrity skipped {x}" for x in si.skipped]
    return out, stretches, notes


def _xtalk_limit(project: ProjectFile) -> float:
    from fysa.report.model import ReportSettings
    return ReportSettings.from_dict(project.report_settings).xtalk_limit_pct


def solve_base(board: Board, project: ProjectFile, analyses: Sequence[str] = (), *,
               copper=None, base: BaseResults | None = None,
               progress: Callable[[str], None] | None = None) -> BaseResults:
    """The base design's results for the *analyses*. *base*, when it is of
    the same design, supplies what was run before."""
    say = progress or (lambda _m: None)
    want = base_fingerprint(board, project, ANALYSES)
    if base is not None and base.fingerprint != want:
        base = None
    if base is None:
        base = BaseResults(impedance_rows(board, progress=lambda i, n: say(
            f"Base design: impedance {i} of {n}"), sides=side_copper_on(project)), fingerprint=want)
    missing = [a for a in ANALYSES if a in analyses and a not in base.metrics]
    if missing:
        got, stretches, notes = _run_analyses(
            board, project, missing, copper, lambda m: say(f"Base design: {m}"), use_cache=True)
        base.metrics.update(got)
        base.stretches = stretches or base.stretches
        base.notes += notes
    return base


def closed_gaps(board: Board, scenario: WhatIf, stretches: Sequence[Any]) -> set[str]:
    """The aggressor and victim pairs whose gap the wider traces would close.
    The coupling scan can't value them (the traces touch), so they are named
    instead of quietly leaving the comparison."""
    names = {c.layer_id: c.name for c in board.stackup.copper}
    out = set()
    for x in stretches:
        layer = names.get(x.agg_layer, "")
        grown = sum(scenario.new_width(layer, round(w, 4)) - w
                    for w in (x.agg_width_mm, x.vic_width_mm)) / 2
        if grown > 0 and x.spacing_mm - grown <= 1e-9:
            out.add(f"{x.aggressor} → {x.victim}")
    return out


def compare_scenario(board: Board, project: ProjectFile, scenario: WhatIf,
                     analyses: Sequence[str] = (), *, copper=None,
                     base: BaseResults | None = None,
                     progress: Callable[[str], None] | None = None
                     ) -> tuple[WhatIfResult, BaseResults]:
    """Run the scenario's impedances and the chosen *analyses*, and compare
    each with the base design. Returns the base's results too, to hand to
    the next scenario. *progress* may raise :class:`Cancelled` to stop."""
    say = progress or (lambda _m: None)
    base = solve_base(board, project, analyses, copper=copper, base=base, progress=say)
    res = run_whatif(board, scenario, base_rows=base.rows, progress=lambda i, n: say(
        f"{scenario.name}: impedance {i} of {n}"),
        settings=SimSettings.from_dict(project.sim_settings))
    metrics: dict[str, tuple[MetricRow, ...]] = {}
    notes: list[str] = []
    picked = [a for a in ANALYSES if a in analyses]
    if picked:
        # The coupling curves' cache holds one stackup, the base design's.
        got, _stretches, skipped = _run_analyses(
            scenario_board(board, scenario), project, picked, copper,
            lambda m: say(f"{scenario.name}: {m}"), use_cache=not scenario.stackup_overrides)
        notes += [n for n in skipped if n not in base.notes]
        touching = closed_gaps(board, scenario, base.stretches)
        if touching:
            notes.append(f"{len(touching)} coupled pairs would touch at the new widths, "
                         f"such as {min(touching)}: they need more room, and their "
                         "crosstalk can't be estimated.")
        for a in picked:
            before, after = base.metrics[a], got[a]
            rows = []
            for name in dict.fromkeys([*before, *after]):
                b, v = before.get(name), after.get(name)
                shut = a == COUPLING and name in touching
                rows.append(MetricRow(
                    name, None if b is None else b[0], None if v is None or shut else v[0],
                    b is not None and b[1], shut or (v is not None and v[1]),
                    "the traces would touch" if shut else ""))
            rows.sort(key=lambda r: (not r.note, r.change is not None, -abs(r.change or 0.0)))
            metrics[a] = tuple(rows)
    return replace(res, metrics=metrics, notes=tuple(notes),
                   fingerprint=base_fingerprint(board, project, picked)), base
