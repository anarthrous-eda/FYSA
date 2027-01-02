"""Routed trace divided by the ground or supply copper beside it.

Copper poured close to a trace on its own layer lowers its impedance. The
simulations read it from the board (:func:`fysa.sim.netgraph.side_copper`)
and solve the trace with it. Here the same readings are given per segment and
per net, for the trace panel, the Impedance tab, the board's colours, Board
check and the reports, with the mean of a trace's impedances over its length.

It needs the board's copper (:meth:`fysa.board.Board.attach_copper`), and is
turned off with the simulations' own setting, *Ground copper beside traces*.
:func:`clearance_curve` gives what a wider clearance to that copper would do.
Differential pairs are solved without it everywhere.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass, replace

import numpy as np

from fysa.board import Board
from fysa.solver2d.board_xsec import Sides, TraceImpedance

log = logging.getLogger(__name__)

#: Widths closer than this are the same width (mm), as in :mod:`fysa.impedance`.
_WIDTH_ROUND = 4
_MIN_MM = 1e-6
_C0_MM_PER_PS = 0.299792458


@dataclass(frozen=True, slots=True)
class SidePiece:
    """Part of one segment, ``board.traces[(net, layer_id)][run].segments[index]``,
    with the same copper beside it all along."""
    layer_id: int
    run: int
    index: int
    width_mm: float
    length_mm: float
    #: Distance to the copper on either side, the nearer first; None: none.
    sides: Sides | None
    path: tuple[tuple[float, float], ...]


def side_copper_on(project) -> bool:
    """Whether the project counts ground copper beside traces."""
    from fysa.sim.settings import SimSettings
    return SimSettings.from_dict(project.sim_settings if project else None).side_copper


def side_pieces(board: Board, net: str, sides: bool = True) -> list[SidePiece]:
    """The trace of *net* in pieces; with *sides* off, or without the board's
    copper, its whole segments with none beside them."""
    shapes = board.copper_shapes
    sides = sides and bool(shapes)
    held = board.__dict__.get("_side_pieces")
    if held is None or held[0] is not shapes or held[1] is not board.traces:
        held = board.__dict__["_side_pieces"] = (shapes, board.traces, {})
    if (net, sides) not in held[2]:
        held[2][(net, sides)] = _pieces(board, net, sides)
    return held[2][(net, sides)]


def _pieces(board: Board, net: str, sides: bool) -> list[SidePiece]:
    from fysa.sim.netgraph import _reference_nets, _run_from_trace, side_copper
    refs = _reference_nets(board, {net}) if sides else set()
    out = []
    for (name, lid), runs in board.traces.items():
        if name != net:
            continue
        for k, t in enumerate(runs):
            r = _run_from_trace(t, track_origin=True)
            if r is None:
                continue
            beside = []
            if sides:
                try:
                    beside = side_copper(board, lid, r.pts, r.cum, r.widths, refs)
                except Exception:  # noqa: BLE001 - odd copper must not stop the impedance
                    log.exception("copper beside %s failed", net)
            for i, seg in enumerate(t.segments):
                a, b = r.boundaries[i], r.boundaries[i + 1]
                if b - a <= _MIN_MM:
                    continue
                cuts = sorted({a, b, *(x for s in beside for x in s[:2] if a < x < b)})
                # An arc is a little longer than the chords it is read along.
                scale = seg.length_mm / (b - a)
                for x, y in zip(cuts, cuts[1:], strict=False):
                    if y - x <= _MIN_MM:
                        continue
                    mid = (x + y) / 2
                    here = next((s[2] for s in beside if s[0] <= mid <= s[1]), None)
                    out.append(SidePiece(lid, k, i, round(seg.width_mm, _WIDTH_ROUND),
                                         (y - x) * scale, here, tuple(r.slice(x, y))))
    return out


#: Length (mm) with the same copper beside it, by that copper.
Lengths = dict[Sides | None, float]


def lengths_by_sides(pieces: Iterable[SidePiece]) -> dict[tuple[int, float], Lengths]:
    """The length by what is beside it, per layer and width."""
    out: dict[tuple[int, float], Lengths] = defaultdict(lambda: defaultdict(float))
    for p in pieces:
        out[(p.layer_id, p.width_mm)][p.sides] += p.length_mm
    return {k: dict(v) for k, v in out.items()}


def mean_impedance(parts: Sequence[tuple[float, TraceImpedance]]) -> TraceImpedance:
    """One line for several lengths ``(mm, impedance)`` in series: their mean
    capacitance, inductance and delay per length, and the impedance those give."""
    if len(parts) == 1:
        return parts[0][1]
    total = sum(ln for ln, _z in parts)

    def mean(name: str) -> float:
        return sum(ln * getattr(z, name) for ln, z in parts) / total
    c, l, delay = (mean(n) for n in ("c_pf_per_mm", "l_nh_per_mm", "delay_ps_per_mm"))
    return replace(parts[0][1], z0=math.sqrt(1e3 * l / c), eps_eff=(delay * _C0_MM_PER_PS) ** 2,
                   delay_ps_per_mm=delay, c_pf_per_mm=c, l_nh_per_mm=l, tan_eff=mean("tan_eff"),
                   sides_mm=None)


# --- what if the copper were further away -----------------------------------------------

#: The clearances tried go up to this many heights over the plane, where the
#: copper still takes off about 0.3 %.
CURVE_REACH = 5.0


@dataclass(frozen=True)
class ClearanceCurve:
    """The mean impedance of a trace against the clearance kept to the copper
    beside it. Copper already further away than that stays where it is."""
    #: Clearance (mm), rising from the nearest the copper comes now.
    clearance_mm: tuple[float, ...]
    z0: tuple[float, ...]
    drawn: TraceImpedance
    alone: TraceImpedance
    length_mm: float
    beside_mm: float
    #: The simulations look for such copper this far from the trace (mm).
    reach_mm: float

    def z0_at(self, clearance_mm: float) -> float:
        """Read between the points solved."""
        return float(np.interp(math.log(clearance_mm), np.log(self.clearance_mm), self.z0))

    def effect_pct(self, z0: float) -> float:
        return 100 * (z0 / self.alone.z0 - 1)

    def clearance_for(self, pct: float) -> float | None:
        """The least clearance with no more than *pct* off the impedance;
        None: more than was tried."""
        want = self.alone.z0 * (1 - pct / 100)
        if self.z0[0] >= want:
            return self.clearance_mm[0]
        k = next((i for i, z in enumerate(self.z0) if z >= want), None)
        if k is None:
            return None
        x = np.log(self.clearance_mm[k - 1:k + 1])
        return float(math.exp(np.interp(want, self.z0[k - 1:k + 1], x)))


def clearance_curve(board: Board, net: str, layer_id: int, width_mm: float,
                    segments: Container[tuple[int, int, int]] | None = None, *,
                    count: Callable[[int, int], None] | None = None,
                    stopped: Callable[[], bool] = lambda: False) -> ClearanceCurve | None:
    """:class:`ClearanceCurve` of *net* at one layer and width, or of its
    *segments* ``(layer_id, run, index)`` there. None: no copper beside it, or
    *stopped*. It doesn't ask whether the project counts such copper."""
    from fysa.sim.netgraph import SIDE_STEP, side_reach_mm
    from fysa.solver2d.batch import run_all
    from fysa.solver2d.board_xsec import trace_impedance
    lengths = lengths_by_sides(
        p for p in side_pieces(board, net)
        if segments is None or (p.layer_id, p.run, p.index) in segments
    ).get((layer_id, width_mm), {})
    beside = {q: ln for q, ln in lengths.items() if q is not None}
    if not beside:
        return None
    reach = side_reach_mm(board, layer_id)
    # On the steps that the distances are on: fewer sections to solve.
    first = round(math.log(min(q[0] for q in beside) / reach) / math.log(SIDE_STEP))
    last = math.ceil(math.log(CURVE_REACH * min(
        q.thickness_mm for c in [board.stackup.layer(layer_id)] for q in (c.above, c.below)
        if q is not None) / reach) / math.log(SIDE_STEP))
    tried = [round(reach * SIDE_STEP ** k, 4) for k in range(first, max(last, first + 1) + 1)]

    def moved(q: Sides | None, c: float) -> Sides | None:
        return None if q is None else (max(q[0], c), max(q[1], c))
    keys = list(dict.fromkeys([None, *lengths, *(moved(q, c) for c in tried for q in lengths)]))
    z = run_all([lambda q=q: trace_impedance(board.stackup, layer_id, width_mm, q) for q in keys],
                count, stopped)
    if stopped():
        return None
    solved = dict(zip(keys, z, strict=True))

    def mean(c: float) -> TraceImpedance:
        return mean_impedance([(ln, solved[moved(q, c)]) for q, ln in lengths.items()])
    return ClearanceCurve(tuple(tried), tuple(mean(c).z0 for c in tried), mean(0.0), solved[None],
                          sum(lengths.values()), sum(beside.values()), reach)
