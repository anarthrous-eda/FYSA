"""The electrical properties of a differential pair, both legs together.

What the board view's Trace panel (:mod:`fysa.viewer.trace_panel`) shows for
"View differential pair", without Qt. :mod:`fysa.trace_props` has the figures
of one leg on its own.

* **Differential** figures are for opposite signals on the two legs, between
  one leg and the other. Per unit length, with L and C the odd-mode values of
  one leg beside the other: Zdiff = 2 sqrt(L / C), inductance 2 L,
  capacitance C / 2, delay sqrt(L C).
* **Zdiff** is taken stretch by stretch from
  :func:`fysa.impedance_sections.leg_pieces`, which the board view's
  impedance colours use too, and is judged on trace outside the pads, as they
  are. So the panel and the colours agree. The Impedance tab judges a pair on
  its average per layer, and its path plot takes twice Z0 wherever the legs
  aren't parallel.
* **Totals** add up both legs with the trace at its own width inside the pads,
  as the totals of one trace do. Series quantities follow each leg's path from
  end to end; capacitance is of all the trace. Delay and loss are the mean of
  the two legs, resistance is that of the loop out and back.
* **Vias and pads** are taken as uncoupled: twice one leg's impedance.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import shapely

from fysa.board import Board
from fysa.impedance import FAIL, PASS, UNCHECKED, PairCoupling
from fysa.impedance_sections import LegPiece, _pad_areas, leg_pieces
from fysa.sim import loss as lossmod
from fysa.sim.settings import SimSettings
from fysa.sim.tdr import PAD, VIA, PathProfile
from fysa.solver2d.batch import SolveStep, steps
from fysa.solver2d.board_xsec import TraceImpedance, pair_impedance, pair_loss, trace_impedance
from fysa.solver2d.coupling_xsec import CouplingCurves
from fysa.targets import Target, net_targets
from fysa.trace_props import (
    _ON_PATH_MM,
    LONG_SHARE,
    LOSS_HZ,
    PAIR_STEPS,
    WITHIN_OK,
    NetBase,
    PadTotals,
    RefCover,
    ViaTotals,
    _trace_mm,
    add_pair,
    net_base,
    net_segments,
    pair_of,
    reference_cover,
    solve_widths,
)

log = logging.getLogger(__name__)

_C0_MM_PER_PS = 0.299792458
_MIN_MM = 1e-3


@dataclass(frozen=True)
class PairStretch:
    """The routing of both legs at one layer, width and gap; or all of it at
    one layer and width where the legs aren't parallel."""
    layer_id: int
    layer: str
    width_mm: float
    #: Smallest and largest gap between the legs (None: apart, or on
    #: different layers).
    gap_mm: tuple[float, float] | None
    parallel: bool
    #: Of one leg: the mean of the two, outside the pads.
    length_mm: float
    #: Share of the pair's length.
    share: float
    #: Length-weighted mean, and the lowest and highest.
    zdiff: float
    z_range: tuple[float, float]
    c_pf_per_mm: float
    l_nh_per_mm: float
    delay_ps_per_mm: float
    #: One leg on its own.
    alone: TraceImpedance
    #: Differential, at each of :data:`fysa.trace_props.LOSS_HZ` (dB/mm).
    loss_db_per_mm: dict[float, float] = field(default_factory=dict, hash=False)
    #: Where it is along the positive leg's path, pads left out (mm from its
    #: start), in the pieces of :attr:`PairView.profile`.
    on_path: tuple[tuple[float, float], ...] = ()

    @property
    def key(self) -> tuple:
        return (self.layer_id, self.width_mm, self.parallel,
                self.gap_mm if self.parallel else self.gap_mm is None)

    @property
    def eps_eff(self) -> float:
        return (self.delay_ps_per_mm * _C0_MM_PER_PS) ** 2


@dataclass(frozen=True)
class Leg:
    net: str
    path: PathProfile | None
    vias: ViaTotals | None
    pads: PadTotals | None
    #: End to end, vias left out.
    length_mm: float
    #: End to end on its own, pads and vias included.
    delay_ps: float
    r_ohm: float
    z0: tuple[float, float]


@dataclass
class PairView:
    name: str
    legs: tuple[Leg, Leg]               # positive, negative
    sections: list[PairStretch]         # the longest first
    #: The pair's differential target, and the share of its length on it.
    target: Target | None
    within: float | None
    #: Length of one leg off target, and the largest deviation (%).
    off_mm: float
    worst_pct: float | None
    #: Totals of the trace.
    c_pf: float
    l_nh: float
    delay_ps: float
    r_ohm: float
    loss_db: dict[float, float]
    #: What vias and pads add: capacitance, and with them the delay.
    vias_c_pf: float
    pads_c_pf: float
    delay_all_ps: float
    #: How far the legs run beside each other, inside their pads too.
    coupled_mm: float
    #: The positive leg less the negative (None: not both routed end to end).
    length_diff_mm: float | None
    delay_diff_ps: float | None
    refs: list[RefCover]
    edge_s: float
    #: Zdiff along the positive leg's path: ``(from, to, Zdiff at from, at
    #: to)``. The figures above take a stretch where the legs spread in steps
    #: of one impedance each; here it runs on between them.
    profile: list[tuple[float, float, float, float]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def nets(self) -> tuple[str, str]:
        return self.legs[0].net, self.legs[1].net

    @property
    def main(self) -> PairStretch:
        return self.sections[0]

    @property
    def z_range(self) -> tuple[float, float]:
        return min(s.z_range[0] for s in self.sections), max(s.z_range[1] for s in self.sections)

    @property
    def status(self) -> str:
        if self.within is None:
            return UNCHECKED
        return PASS if self.within >= WITHIN_OK else FAIL

    @property
    def pad_range(self) -> tuple[float, float] | None:
        z = [2.0 * v for g in self.legs if g.pads is not None and g.pads.z is not None
             for v in g.pads.z]
        return (min(z), max(z)) if z else None

    @property
    def is_long(self) -> bool:
        return self.delay_all_ps * 1e-12 > LONG_SHARE * self.edge_s


def pair_to_view(board: Board, net: str) -> tuple[str, str] | None:
    """``(positive, negative)`` of the pair *net* is in, when both legs have
    trace."""
    p = pair_of(board, net)
    if p is None or not all(net_segments(board, n) for n in (p.positive, p.negative)):
        return None
    return p.positive, p.negative


@dataclass(frozen=True)
class _Odd:
    """One leg beside the other, driven oppositely, per mm."""
    l_nh: float
    c_pf: float
    loss_db: np.ndarray

    @property
    def delay_ps(self) -> float:
        return math.sqrt(self.l_nh * self.c_pf * 1e3)


def _odd(board: Board, q: LegPiece, alone: TraceImpedance, s: SimSettings,
         cache: dict[tuple, _Odd]) -> _Odd:
    """A piece's odd-mode L, C and loss: of the pair's own cross-section where
    the legs are parallel, else from the coupling curves."""
    from fysa.sim.netcircuit import _layer_loss_params, _loss_fns, _roughness
    key = (q.layer_id, q.width_mm, q.gap_mm if q.parallel else None, q.k_l, q.k_c)
    if key in cache:
        return cache[key]
    st, f = board.stackup, np.asarray(LOSS_HZ, float)
    rac = None
    if q.parallel and q.gap_mm is not None:
        z = pair_impedance(st, q.layer_id, q.width_mm, q.gap_mm[0])
        l_nh, c_pf = z.l_odd_nh_per_mm, z.c_odd_pf_per_mm
        m = pair_loss(st, q.layer_id, q.width_mm, q.gap_mm[0])
        rac = m.rac_per_rs
        if rac is not None:
            t_m = _layer_loss_params(st, q.layer_id)[0]
            zs = lossmod.series_impedance(f, [q.width_mm * 1e-3] * 2, t_m, rac, _roughness(s))
            ys = lossmod.dielectric_admittance(f, m.g_per_omega)
            r, g = zs[:, 0, 0] - zs[:, 0, 1], ys[:, 0, 0] - ys[:, 0, 1]
    else:
        l_nh, c_pf = alone.l_nh_per_mm * (1.0 - q.k_l), alone.c_pf_per_mm * (1.0 + q.k_c)
    if rac is None:
        r_fn, g_fn = _loss_fns(st, q.layer_id, q.width_mm, c_pf * 1e-9, alone.eps_eff, s)
        r, g = r_fn(f), g_fn(f)
    jw = 2j * np.pi * f
    gamma = np.sqrt((r + jw * l_nh * 1e-6) * (g + jw * c_pf * 1e-9))
    cache[key] = _Odd(l_nh, c_pf, lossmod.NP_TO_DB * np.abs(gamma.real) * 1e-3)
    return cache[key]


def _line(q: LegPiece) -> shapely.LineString:
    return shapely.LineString([q.a, q.b])


def _path_lines(path: PathProfile) -> list[tuple[int | None, float, float, shapely.LineString]]:
    return [(s.layer_id, s.start_mm, s.length_mm, shapely.LineString(s.path))
            for s in path.sections if s.kind != VIA and len(s.path) > 1]


def _on_path_mm(pieces: list[LegPiece], path: PathProfile | None) -> list[float]:
    """How much of each piece is on its leg's path from end to end."""
    whole = [q.length_mm for q in pieces]
    if path is None or sum(whole) - _trace_mm(path.sections) <= 0.05:
        return whole                                    # no branch
    by_layer = defaultdict(list)
    for lid, _start, _ln, line in _path_lines(path):
        by_layer[lid].append(line)
    near = {lid: shapely.union_all(v).buffer(_ON_PATH_MM) for lid, v in by_layer.items()}
    return [_line(q).intersection(near[q.layer_id]).length if q.layer_id in near else 0.0
            for q in pieces]


def _profile(pieces: list[LegPiece], path: PathProfile | None
             ) -> list[tuple[float, float, float, float]]:
    """Zdiff along *path*, its pads as twice their Z0."""
    if path is None:
        return []
    return sorted([(s.start_mm, s.end_mm, 2.0 * s.z, 2.0 * s.z)
                   for s in path.sections if s.kind == PAD] + _placed(pieces, path))


def _placed(pieces: list[LegPiece], path: PathProfile | None
            ) -> list[tuple[float, float, float, float]]:
    """Zdiff along *path* where *pieces* are on it, outside its pads."""
    if path is None:
        return []
    lines = _path_lines(path)
    pads = [s for s in path.sections if s.kind == PAD]
    out = []

    def place(lid: int, p: tuple[float, float]) -> list[float]:
        pt = shapely.Point(p)
        return [start + ln.project(pt) for layer, start, _mm, ln in lines
                if layer == lid and ln.distance(pt) <= _ON_PATH_MM]

    for q in pieces:
        # Where two sections meet, an end has a place on each: the same one,
        # but for a pair of vias between them.
        spans = [(abs(abs(b - a) - q.length_mm), min(a, b), max(a, b), a > b)
                 for a in place(q.layer_id, q.a) for b in place(q.layer_id, q.b)]
        if not spans:
            continue
        _err, lo, hi, back = min(spans)
        za, zb = q.z_ends or (q.zdiff, q.zdiff)
        if back:
            za, zb = zb, za
        free = [(lo, hi)]
        for s in pads:
            free = [(u, v) for a, b in free for u, v in ((a, min(b, s.start_mm)),
                                                         (max(a, s.end_mm), b)) if v - u > 1e-6]
        out += [(u, v, float(np.interp(u, (lo, hi), (za, zb))),
                 float(np.interp(v, (lo, hi), (za, zb)))) for u, v in free]
    return sorted(out)


def _pair_target(board: Board, project, nets: tuple[str, str]) -> tuple[Target | None, str]:
    """The pair's differential target, and a note when it has none of its own."""
    try:
        found = net_targets(board, project)
    except Exception:  # noqa: BLE001 - classes are optional
        log.exception("Targets failed")
        return None, ""
    mine = [found.get(n) for n in nets]
    diff = [t for t in mine if t is not None and t.diff]
    if diff:
        if len({t.window for t in diff}) > 1:
            return diff[0], f"The two legs have different targets; {nets[0]}'s is used."
        return diff[0], ""
    alone = next((t for t in mine if t is not None), None)
    return None, "" if alone is None else (
        f"The target set, {alone.describe()}, is for one leg on its own, so the pair is not "
        "judged against it.")


def pair_view(board: Board, project, net: str, base: NetBase | None = None, *,
              stopped: Callable[[], bool] = lambda: False,
              progress: Callable[[SolveStep], None] | None = None) -> PairView | None:
    """The properties of the pair *net* is in, the same whichever leg *net*
    is. None when it has none with both legs routed, or once *stopped* says
    the answer is no longer wanted. *base* is an earlier answer's of
    :func:`fysa.trace_props.trace_props`. *progress* is told how far the field
    solves have got."""
    from fysa.sim.channel import pair_sections, solve_gaps
    nets = pair_to_view(board, net)
    if nets is None:
        return None
    st = board.stackup
    settings = SimSettings.from_dict(project.sim_settings if project else None)
    leg_count, curve_count, gap_count = steps(progress, PAIR_STEPS)
    widths = {n: _widths(board, n) for n in nets}
    solve_widths(board, [(*k, None) for n in nets for k in widths[n]], leg_count, stopped)
    if base is None or base.net != nets[0]:
        base = net_base(board, project, nets[0], leg_count, stopped)
    if not base.pair_done:
        base = add_pair(board, project, base, leg_count, curve_count, stopped)
    if stopped():
        return None

    solve_gaps(board, base.stretches, gap_count, stopped)
    found = []
    for s in base.stretches:
        found += [(s, sec) for sec in pair_sections(board, [s])]
        if stopped():
            return None
    coupling = PairCoupling(nets[0], nets[1], tuple(found))
    names = {c.layer_id: c.name for c in st.copper}
    pads = _pad_areas(board, set(nets))
    curves = CouplingCurves(st, count=curve_count)
    odd: dict[tuple, _Odd] = {}
    pieces: list[list[LegPiece]] = []
    alone: list[dict[tuple[int, float], TraceImpedance]] = []
    groups: dict[tuple, list[tuple[float, LegPiece, _Odd]]] = defaultdict(list)
    first: dict[tuple, list[LegPiece]] = defaultdict(list)      # the positive leg's in each
    sums = []                                           # C, L, delay, delay alone, R, loss
    paths = (base.path, base.partner_path)
    for i, n in enumerate(nets):
        solved = {k: trace_impedance(st, *k) for k in widths[n]}
        if stopped():
            return None
        mine = leg_pieces(board, coupling, n, {k: z.z0 for k, z in solved.items()}, curves)
        if stopped():
            return None
        c = l_nh = delay = by_itself = r_ohm = 0.0
        loss = np.zeros(len(LOSS_HZ))
        for q, on in zip(mine, _on_path_mm(mine, paths[i]), strict=True):
            z = solved[(q.layer_id, q.width_mm)]
            o = _odd(board, q, z, settings, odd)
            if stopped():
                return None
            c += o.c_pf * q.length_mm
            l_nh += o.l_nh * on
            delay += o.delay_ps * on
            by_itself += z.delay_ps_per_mm * on
            r_ohm += lossmod.dc_resistance(q.width_mm * 1e-3, z.thickness_mm * 1e-3) * on * 1e-3
            loss = loss + o.loss_db * on
            pad = pads.get((n, q.layer_id))
            out = _line(q).difference(pad).length if pad is not None else q.length_mm
            if out > _MIN_MM:
                gap = q.gap_mm
                where = (True, round(gap[0], 3)) if q.parallel and gap else (False, gap is None)
                key = (q.layer_id, q.width_mm, *where)
                groups[key].append((out, q, o))
                if i == 0:
                    first[key].append(q)
        pieces.append(mine)
        alone.append(solved)
        sums.append((c, l_nh, delay, by_itself, r_ohm, loss))

    total = sum(ln for items in groups.values() for ln, _q, _o in items)
    if total <= 0:
        return None
    solved = alone[0] | alone[1]
    sections = []
    for key, items in groups.items():
        lid, w, parallel, _gap = key
        length = sum(ln for ln, _q, _o in items)

        def mean(value: Callable[[LegPiece, _Odd], float], items=items, length=length) -> float:
            return sum(ln * value(q, o) for ln, q, o in items) / length
        gaps = [g for _ln, q, _o in items if q.gap_mm is not None for g in q.gap_mm]
        z = [q.zdiff for _ln, q, _o in items]
        sections.append(PairStretch(
            lid, names.get(lid, str(lid)), w, (min(gaps), max(gaps)) if gaps else None, parallel,
            length / 2, length / total, mean(lambda q, _o: q.zdiff), (min(z), max(z)),
            mean(lambda _q, o: o.c_pf) / 2, mean(lambda _q, o: o.l_nh) * 2,
            mean(lambda _q, o: o.delay_ps), solved[(lid, w)],
            {f: mean(lambda _q, o, i=i: float(o.loss_db[i])) for i, f in enumerate(LOSS_HZ)},
            tuple((a, b) for a, b, _za, _zb in _placed(first[key], base.path))))
    sections.sort(key=lambda s: -s.length_mm)

    target, note = _pair_target(board, project, nets)
    within = worst = None
    off = 0.0
    if target is not None:
        lo, hi = target.window
        judged = [(ln, q.zdiff) for items in groups.values() for ln, q, _o in items]
        off = sum(ln for ln, z in judged if not lo <= z <= hi)
        within = 1.0 - off / total
        worst = max(((z - target.z_ohm) / target.z_ohm * 100.0 for _ln, z in judged), key=abs)

    legs = []
    for i, n in enumerate(nets):
        path = paths[i]
        z0 = [z.z0 for z in alone[i].values()]
        legs.append(Leg(
            n, path, (base.vias, base.partner_vias)[i], (base.pads, base.partner_pads)[i],
            _trace_mm(path.sections) if path is not None
            else sum(q.length_mm for q in pieces[i]),
            path.delay_s * 1e12 if path is not None else sums[i][3], sums[i][4],
            (min(z0), max(z0))))
    both = base.path is not None and base.partner_path is not None

    def balanced(values: list[float]) -> float:
        """Capacitance between two legs driven to +V/2 and -V/2."""
        return sum(values) / 4.0

    notes = [x if x in base.notes and x in base.partner_notes else f"{n}: {x}"
             for n, xs in zip(nets, (base.notes, base.partner_notes), strict=True) for x in xs]
    notes = list(dict.fromkeys(notes))
    if note:
        notes.append(note)
    if not both:
        notes.append("No trace joins two ends of "
                     + " or ".join(n for n, p in zip(nets, paths, strict=True) if p is None)
                     + ", so its series quantities are summed over all of its trace.")
    layers = [{q.layer_id for q in mine} for mine in pieces]
    if layers[0] != layers[1]:
        notes.append("Where the legs run on different layers they are taken as uncoupled.")
    return PairView(
        name=base.pair_name, legs=(legs[0], legs[1]), sections=sections, target=target,
        within=within, off_mm=off / 2, worst_pct=worst,
        c_pf=balanced([s[0] for s in sums]), l_nh=sums[0][1] + sums[1][1],
        delay_ps=(sums[0][2] + sums[1][2]) / 2, r_ohm=sums[0][4] + sums[1][4],
        loss_db={f: float(a + b) / 2 for f, a, b in zip(LOSS_HZ, sums[0][5], sums[1][5],
                                                        strict=True)},
        vias_c_pf=balanced([g.vias.c_pf for g in legs if g.vias is not None]),
        pads_c_pf=balanced([g.pads.c_pf for g in legs if g.pads is not None]),
        delay_all_ps=sum(s[2] + g.delay_ps - s[3] for s, g in zip(sums, legs, strict=True)) / 2,
        coupled_mm=sum(sec.length_mm for _s, sec in found),
        length_diff_mm=legs[0].length_mm - legs[1].length_mm if both else None,
        delay_diff_ps=legs[0].delay_ps - legs[1].delay_ps if both else None,
        refs=reference_cover(board, [r for n in nets for r in net_segments(board, n)]),
        edge_s=base.edge_s, profile=_profile(pieces[0], base.path), notes=notes)


def _widths(board: Board, net: str) -> set[tuple[int, float]]:
    from fysa.impedance import routed_widths
    return {(lid, w) for _n, lid, w in routed_widths(board, [net])}
