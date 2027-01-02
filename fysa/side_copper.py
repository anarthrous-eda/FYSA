"""Routed trace divided by the ground or supply copper beside it.

Copper poured close to a trace on its own layer lowers its impedance. The
simulations read it from the board (:func:`fysa.sim.netgraph.side_copper`)
and solve the trace with it. Here the same readings are given per segment and
per net, for the trace panel, the Impedance tab, the board's colours, Board
check and the reports, with the mean of a trace's impedances over its length.

It needs the board's copper (:meth:`fysa.board.Board.attach_copper`), and is
turned off with the simulations' own setting, *Ground copper beside traces*.
Differential pairs are solved without it everywhere.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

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
