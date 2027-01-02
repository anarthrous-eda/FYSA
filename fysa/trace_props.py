"""The electrical properties of a trace, or of some of its segments.

What the board view's Trace panel (:mod:`fysa.viewer.trace_panel`) shows for
the net clicked, without Qt:

* **Per unit length**: each cross-section (layer and width) with its Z0, C,
  L and delay from the 2D field solver, and the length routed at it. One of
  them stands for the trace: the one most of it is routed at
  (:attr:`TraceProps.main`). The stretches inside surface pads are sections
  too, kept with the pads.
* **Totals** of the routed copper. Capacitance is a shunt quantity, so it is
  summed over all of the net's copper. Inductance, delay, resistance and loss
  are series quantities, so on a net that branches they are summed along the
  path between its two ends only. The two agree on a net with no branch.
  Inductance is that of the loop the trace makes with its planes.
* **Vias** apart from the totals, as the coaxial barrels of
  :mod:`fysa.sim.netgraph`: a reduced model, good to about 25 %.
* **Pads** apart from the totals too: what their copper adds, as
  :mod:`fysa.sim.netgraph` models it.
* **The path** from one end to the other, section by section
  (:func:`fysa.sim.tdr.path_sections`): the transmitter to the receiver
  where the net has both, else out to the furthest pin
  (:func:`fysa.sim.tdr.path_pins`, which the Impedance tab uses too).
* **Copper beside the trace**: ground or supply copper poured close to it on
  its own layer is solved with it (:mod:`fysa.side_copper`), unless the
  simulations' setting for it is off. A section's figures are then the mean
  over its length. A pair's are without it.
* **Reference copper**: the solver takes the neighbouring copper layers as
  solid planes. Here the board's real copper is laid under the trace, and the
  share of it with ground or supply copper on each of those layers is given,
  so the assumption can be judged.

Segments are the design's own tracks and arcs, named by :class:`SegRef`.
"""
from __future__ import annotations

import contextlib
import heapq
import logging
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np
import shapely

from fysa.board import NET_SIGNAL, Board
from fysa.impedance import FAIL, PASS, UNCHECKED, WIDTH_ROUND, WITHIN_OK
from fysa.side_copper import SidePiece, lengths_by_sides, mean_impedance, side_pieces
from fysa.sim.loss import NP_TO_DB, dc_resistance
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.sim.tdr import PAD, VIA, PathProfile, PathSection, path_pins, path_sections, reach
from fysa.solver2d.batch import Count, SolveStep, run_all, steps
from fysa.solver2d.board_xsec import Sides, TraceImpedance, trace_impedance
from fysa.targets import Target, net_targets
from fysa.traces import Segment

if TYPE_CHECKING:
    from fysa.importers.netclasses import DiffPair

log = logging.getLogger(__name__)

#: Frequencies the loss is given at (Hz).
LOSS_HZ = (1e9, 5e9)
#: Less reference copper than this under a trace puts its impedance in doubt.
REF_OK = 0.90
#: A line whose one-way delay is above this share of the edge is long.
LONG_SHARE = 1.0 / 6.0
_MIN_MM = 1e-3
#: The clearance round a via or pad is looked for this far out from its edge (mm).
_CLEARANCE_MM = 0.5
_ON_PATH_MM = 0.02
#: Trace off the path longer than this is a branch.
_BRANCH_MM = 0.05
#: What a pair's figures take, in the order it is worked out.
PAIR_STEPS = ("each leg on its own", "how the legs couple", "the pair at each gap")


@dataclass(frozen=True, slots=True)
class SegRef:
    """One track or arc: ``board.traces[(net, layer_id)][run].segments[index]``."""
    net: str
    layer_id: int
    run: int
    index: int


def segment(board: Board, ref: SegRef) -> Segment:
    return board.traces[(ref.net, ref.layer_id)][ref.run].segments[ref.index]


def net_segments(board: Board, net: str) -> list[SegRef]:
    """Every segment of *net* (zero-length dots left out)."""
    return [SegRef(net, lid, i, j)
            for (name, lid), runs in board.traces.items() if name == net
            for i, t in enumerate(runs) for j, s in enumerate(t.segments)
            if s.length_mm > _MIN_MM]


def _line(s: Segment) -> shapely.LineString:
    return shapely.LineString([(p.x, p.y) for p in s.points()])


def segment_shape(s: Segment) -> shapely.Polygon:
    """The segment's copper, round ends included."""
    return _line(s).buffer(s.width_mm / 2)


def segment_at(board: Board, layer_id: int, net: str, x: float, y: float) -> SegRef | None:
    """The segment of *net* on *layer_id* under ``(x, y)``: of several that
    overlap there, the one whose centre-line is nearest."""
    pt = shapely.Point(x, y)
    best: tuple[float, SegRef] | None = None
    for ref in net_segments(board, net):
        if ref.layer_id != layer_id:
            continue
        s = segment(board, ref)
        d = _line(s).distance(pt)
        if d <= s.width_mm / 2 + 1e-6 and (best is None or d < best[0]):
            best = (d, ref)
    return best[1] if best is not None else None


def segments_between(board: Board, a: SegRef, b: SegRef) -> list[SegRef]:
    """The segments of the net joining *a* to *b*, both included: the
    shortest way through its trace and vias. ``[b]`` when the trace alone
    doesn't join them."""
    refs = net_segments(board, a.net)
    if a not in refs or b not in refs or a == b:
        return [b]
    lines = [_line(segment(board, r)) for r in refs]
    ends = [shapely.MultiPoint([ln.coords[0], ln.coords[-1]]) for ln in lines]
    half = [segment(board, r).width_mm / 2 for r in refs]
    tree = shapely.STRtree(lines)

    def touches(i: int) -> Iterable[int]:
        near = tree.query(lines[i], predicate="dwithin", distance=half[i] + max(half))
        for j in near.tolist():
            if j == i:
                continue
            reach = max(half[i], half[j]) + 1e-6
            if refs[i].layer_id != refs[j].layer_id:
                gap = ends[i].distance(ends[j])         # through a via
            else:
                gap = min(ends[i].distance(lines[j]), ends[j].distance(lines[i]))
            if gap <= reach:
                yield j

    start, goal = refs.index(a), refs.index(b)
    dist, came = {start: 0.0}, {start: start}
    q = [(0.0, start)]
    while q:
        d, i = heapq.heappop(q)
        if i == goal:
            out = [goal]
            while out[-1] != start:
                out.append(came[out[-1]])
            return [refs[k] for k in reversed(out)]
        if d > dist[i]:
            continue
        for j in touches(i):
            nd = d + lines[j].length
            if nd < dist.get(j, math.inf):
                dist[j], came[j] = nd, i
                heapq.heappush(q, (nd, j))
    return [b]


# --- results --------------------------------------------------------------------------

@dataclass(frozen=True)
class Section:
    """The routing at one layer and width, or inside one pad."""
    layer_id: int
    layer: str
    width_mm: float
    length_mm: float
    z: TraceImpedance
    #: The pad it is in ("R1.2"), ``width_mm`` then being the pad's across
    #: the trace.
    pad: str = ""
    #: Matched-line loss at each of :data:`LOSS_HZ` (dB/mm).
    loss_db_per_mm: dict[float, float] = field(default_factory=dict, hash=False)
    #: The length by the ground copper beside it, ``(mm, impedance)``, when
    #: any was counted; ``z`` is then their mean.
    parts: tuple[tuple[float, TraceImpedance], ...] = ()
    #: Without the copper beside it (None: as ``z``).
    alone: TraceImpedance | None = None

    @property
    def z_alone(self) -> TraceImpedance:
        return self.z if self.alone is None else self.alone

    @property
    def z_parts(self) -> tuple[tuple[float, TraceImpedance], ...]:
        return self.parts or ((self.length_mm, self.z),)

    @property
    def z_range(self) -> tuple[float, float]:
        z = [q.z0 for _ln, q in self.z_parts]
        return min(z), max(z)

    @property
    def key(self) -> tuple[str, int, float]:
        return self.pad, self.layer_id, self.width_mm


@dataclass(frozen=True)
class RefCover:
    """How much of the trace on *layer* has ground or supply copper on the
    neighbouring layer *ref* (``share`` 0..1; None: the copper isn't known)."""
    layer: str
    ref: str
    nets: tuple[str, ...]
    share: float | None
    #: The trace's length on *layer*, and the part over each of *nets*.
    length_mm: float = 0.0
    net_mm: tuple[float, ...] = ()
    #: What has no such copper, and the part of that in the clearances round
    #: the net's own vias and through-hole pads.
    bare_mm: float = 0.0
    own_mm: float = 0.0


@dataclass(frozen=True)
class SideCover:
    """Ground and supply copper beside the trace on its own *layer*, as the
    impedance counts it."""
    layer: str
    length_mm: float
    #: Of it, with such copper on one side only, and on both.
    one_mm: float
    both_mm: float
    #: The nearest it comes (mm), and its nets.
    nearest_mm: float
    nets: tuple[str, ...]
    #: Mean impedance with it, and without.
    z0: float
    z0_alone: float

    @property
    def share(self) -> float:
        return (self.one_mm + self.both_mm) / self.length_mm


@dataclass(frozen=True)
class ViaTotals:
    count: int
    height_mm: float
    c_pf: float
    l_nh: float
    delay_ps: float


@dataclass(frozen=True)
class PadTotals:
    count: int
    #: What the pads add to the trace's own capacitance.
    c_pf: float
    #: Lowest and highest impedance in a pad on the path (None: none on it).
    z: tuple[float, float] | None
    #: The trace inside each pad, those on the path first, in its order.
    sections: tuple[Section, ...] = ()


@dataclass(frozen=True)
class PairProps:
    name: str
    partner: str
    coupled_mm: float
    zdiff: tuple[float, float] | None       # lowest and highest coupled stretch
    zdiff_mean: float | None
    #: This leg less its partner, end to end (None: not both routed).
    length_diff_mm: float | None
    delay_diff_ps: float | None


@dataclass
class NetBase:
    """What belongs to the whole net, kept while segments are picked on it."""
    net: str
    path: PathProfile | None
    vias: ViaTotals | None
    pair_name: str = ""
    partner: str = ""
    #: False until :func:`add_pair` has found the pair's coupled stretches.
    pair_done: bool = False
    stretches: list = field(default_factory=list)
    partner_path: PathProfile | None = None
    partner_vias: ViaTotals | None = None
    partner_pads: PadTotals | None = None
    edge_s: float = 1e-9
    notes: list[str] = field(default_factory=list)
    pads: PadTotals | None = None
    partner_notes: list[str] = field(default_factory=list)


@dataclass
class TraceProps:
    net: str
    #: The segments these are of; empty: the whole net.
    segments: tuple[SegRef, ...]
    n_segments: int
    sections: list[Section]
    length_mm: float
    c_pf: float
    #: Series quantities, over :attr:`series_mm` of trace.
    series_mm: float
    l_nh: float
    delay_ps: float
    r_ohm: float
    loss_db: dict[float, float]
    base: NetBase
    refs: list[RefCover]
    target: Target | None = None
    within: float | None = None
    pair: PairProps | None = None
    #: Where the segments lie on the path (mm from its start).
    on_path: list[tuple[float, float]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: The copper beside it, per layer that has any.
    beside: list[SideCover] = field(default_factory=list)
    #: Whether copper beside the trace was looked for.
    sides_counted: bool = False

    @property
    def main(self) -> Section:
        """The layer and width most of the trace is routed at."""
        return max(self.sections, key=lambda s: s.length_mm)

    @property
    def z_range(self) -> tuple[float, float]:
        ends = [s.z_range for s in self.sections]
        return min(a for a, _b in ends), max(b for _a, b in ends)

    @property
    def branched(self) -> bool:
        return self.length_mm - self.series_mm > _BRANCH_MM

    @property
    def status(self) -> str:
        if self.within is None:
            return UNCHECKED
        return PASS if self.within >= WITHIN_OK else FAIL

    @property
    def is_long(self) -> bool:
        path = self.base.path
        delay = path.delay_s if path is not None else self.delay_ps * 1e-12
        return delay > LONG_SHARE * self.base.edge_s

    @property
    def largest_step(self) -> tuple[float, float, float] | None:
        """``(Z before, Z after, reflected share)`` of the path's largest
        change of trace impedance."""
        if self.base.path is None:
            return None
        z = [s.z for s in self.base.path.sections if s.kind not in (VIA, PAD)]
        steps = [(a, b, abs(b - a) / (a + b)) for a, b in zip(z, z[1:], strict=False)]
        best = max(steps, key=lambda s: s[2], default=None)
        return best if best is not None and best[2] > 1e-3 else None


# --- the path ---------------------------------------------------------------------------

def _open_ends(pins: dict, adj: dict) -> tuple[str, str] | None:
    """The nodes a trace with a pin, but no second one it joins, runs
    between: from the pin out to the furthest open end."""
    if not adj or not pins:
        return None
    start = next(iter(pins.values()))
    dist = reach(adj, start)
    end = max(dist, key=lambda n: dist[n])
    return (start, end) if end != start else None


def solve_widths(board: Board, keys: Iterable[tuple[int, float, Sides | None]],
                 count: Count | None = None,
                 stopped: Callable[[], bool] = lambda: False) -> None:
    """Solve traces, each ``(layer, width, ground beside it)``, several at
    once, for :func:`trace_impedance` to have them ready. One that fails is
    left for it to report."""
    def solve(lid: int, w: float, sides: Sides | None) -> None:
        with contextlib.suppress(Exception):
            trace_impedance(board.stackup, lid, w, sides)
    run_all([lambda k=k: solve(*k) for k in dict.fromkeys(keys)], count, stopped)


def net_path(board: Board, project, net: str, models: ModelSet | None = None,
             count: Count | None = None, stopped: Callable[[], bool] = lambda: False
             ) -> tuple[PathProfile | None, ViaTotals | None, PadTotals | None, list[str]]:
    """The net's path from end to end, its vias, its pads, and notes: none of
    them once *stopped*."""
    from fysa.sim.netgraph import ViaOptions, build_graph
    from fysa.sim.tdr import _edges, copper_ends
    s = SimSettings.from_dict(project.sim_settings if project else None)
    g = build_graph(board, [net], pads=s.pads, sides=s.side_copper,
                    via_options=ViaOptions.from_settings(s))
    needed = [(p.layer_id, round(p.width_mm, 4), p.sides_mm) for p in g.lines]
    needed += [(p.layer_id, round(w, WIDTH_ROUND), None) for p in g.lines if p.pad
               for w in (p.width_mm, p.trace_width_mm)]
    needed += [(p.layer_id, round(p.width_mm, WIDTH_ROUND), None) for p in g.pad_stubs]
    solve_widths(board, needed, count, stopped)
    if stopped():
        return None, None, None, []
    adj = _edges(board, g, net)
    pins = {k: n for k, n in g.pins.items() if n in adj}
    found = path_pins(board, project, net, models or ModelSet(), pins, adj)
    ends = (pins[found[0]], pins[found[1]]) if found is not None else _open_ends(pins, adj)
    path = None
    name_of = {n: f"{d}.{p}" for (d, p), n in reversed(list(pins.items()))}
    if not pins and (bare := copper_ends(g, adj)) is not None:
        ends = (bare.start, bare.end)
        name_of = {bare.start: bare.start_name, bare.end: bare.end_name}
    if ends is not None:
        if found is not None:
            name_of |= {pins[k]: ".".join(k) for k in found}
        secs = path_sections(board, g, net, *ends)
        if secs:
            path = PathProfile(name=net, nets=(net,), is_pair=False,
                               tx=name_of.get(ends[0], "open end"),
                               rx=name_of.get(ends[1], "open end"), sections=secs, z_ref=50.0)
    vias = None
    if g.vias:
        on = [s for s in path.sections if s.kind == VIA] if path is not None else []
        c0 = 299_792_458.0
        c = sum(b.length_mm * 1e-3 * math.sqrt(b.dk) / c0 / b.z0 for b in g.barrels)
        vias = ViaTotals(count=len(g.vias), height_mm=sum(s.length_mm for s in on), c_pf=c * 1e12,
                         l_nh=sum(s.delay_s * s.z for s in on) * 1e9,
                         delay_ps=sum(s.delay_s for s in on) * 1e12)
    pads = None
    if g.pads:
        def solved(layer: int, w: float) -> TraceImpedance:
            return trace_impedance(board.stackup, layer, round(w, WIDTH_ROUND))

        def c_per_mm(layer: int, w: float) -> float:
            return solved(layer, w).c_pf_per_mm
        extra = sum((c_per_mm(p.layer_id, p.width_mm) - c_per_mm(p.layer_id, p.trace_width_mm))
                    * p.length_mm for p in g.lines if p.pad)
        extra += sum(c_per_mm(p.layer_id, p.width_mm) * p.length_mm for p in g.pad_stubs)
        inside: dict[tuple[str, int, float], float] = {}
        if path is not None:
            inside = {(p.pad, p.layer_id, round(p.width_mm, WIDTH_ROUND)): 0.0
                      for p in path.sections if p.kind == PAD and p.layer_id is not None}
        for q in g.lines:
            if q.pad:
                key = (q.pad, q.layer_id, round(q.width_mm, WIDTH_ROUND))
                inside[key] = inside.get(key, 0.0) + q.length_mm
        pads = PadTotals(
            len(g.pads), extra, path.pad_range if path is not None else None,
            tuple(Section(lid, board.stackup.layer(lid).name, w, ln, solved(lid, w), name,
                          unit_loss(board, solved(lid, w), s))
                  for (name, lid, w), ln in inside.items()))
    return path, vias, pads, list(g.notes)


def pair_of(board: Board, net: str) -> DiffPair | None:
    """The differential pair *net* is one leg of, both legs being on the board."""
    try:
        from fysa.importers.netclasses import design_classes
        return next((p for p in design_classes(board).diff_pairs if net in (p.positive, p.negative)
                     and p.positive in board.nets and p.negative in board.nets), None)
    except Exception:  # noqa: BLE001 - classes are optional
        log.exception("Differential pairs failed")
        return None


def net_base(board: Board, project, net: str, count: Count | None = None,
             stopped: Callable[[], bool] = lambda: False) -> NetBase:
    """The parts of the properties that don't depend on the segments picked.
    Not to be used once *stopped*."""
    s = SimSettings.from_dict(project.sim_settings if project else None)
    models = ModelSet.from_dict(project.models if project else None)
    if board.net_role(net) != NET_SIGNAL:
        return NetBase(net, None, None)      # no path through a supply's planes
    path, vias, pads, notes = net_path(board, project, net, models, count, stopped)
    base = NetBase(net, path, vias, edge_s=s.rise_s, notes=notes, pads=pads)
    if path is not None and "." in path.tx:
        base.edge_s = models.rise_s(*path.tx.split(".", 1)) or s.rise_s
    pair = pair_of(board, net)
    if pair is not None:
        base.pair_name = pair.name
        base.partner = pair.negative if net == pair.positive else pair.positive
    return base


def add_pair(board: Board, project, base: NetBase, legs: Count | None = None,
             coupling: Count | None = None,
             stopped: Callable[[], bool] = lambda: False) -> NetBase:
    """*base* with its differential pair's coupled stretches: slower than the
    rest, so the panel asks for it second. *legs* and *coupling* are told how
    far the first two of :data:`PAIR_STEPS` have got. Not to be used once
    *stopped*."""
    from fysa.sim.channel import pair_stretches
    from fysa.solver2d.coupling_xsec import CouplingCurves
    models = ModelSet.from_dict(project.models if project else None)
    path, vias, pads, notes = net_path(board, project, base.partner, models, legs, stopped)
    if stopped():
        return base
    curves = CouplingCurves(board.stackup, count=coupling)
    return replace(base, pair_done=True,
                   stretches=pair_stretches(board, base.net, base.partner, curves),
                   partner_path=path, partner_vias=vias, partner_pads=pads, partner_notes=notes)


# --- the pieces of the answer --------------------------------------------------------------

def loss_db_per_mm(board: Board, z: TraceImpedance, settings: SimSettings,
                   freqs: Sequence[float] = LOSS_HZ) -> np.ndarray:
    """Matched-line loss with the simulations' own loss model."""
    from fysa.sim.netcircuit import line_fns
    f = np.asarray(freqs, float)
    c, l = z.c_pf_per_mm * 1e-9, z.l_nh_per_mm * 1e-6
    r_fn, g_fn = line_fns(board.stackup, z.layer_id, z.width_mm, l, c, z.eps_eff, settings,
                          sides=z.sides_mm)
    jw = 2j * np.pi * f
    return NP_TO_DB * np.abs(np.sqrt((r_fn(f) + jw * l) * (g_fn(f) + jw * c)).real) * 1e-3


def unit_loss(board: Board, z: TraceImpedance, settings: SimSettings) -> dict[float, float]:
    """:func:`loss_db_per_mm` at each of :data:`LOSS_HZ`."""
    return dict(zip(LOSS_HZ, loss_db_per_mm(board, z, settings).tolist(), strict=True))


def reference_cover(board: Board, segs: Iterable[SegRef]) -> list[RefCover]:
    """Ground and supply copper under (and over) the segments."""
    st = board.stackup
    by_layer: dict[int, list[SegRef]] = {}
    for r in segs:
        by_layer.setdefault(r.layer_id, []).append(r)
    shapes = board.copper_shapes
    out = []
    for lid in sorted(by_layer, key=lambda k: st.layer(k).index):
        lines = shapely.union_all([_line(segment(board, r)) for r in by_layer[lid]])
        own = {r.net for r in by_layer[lid]}
        i = st.layer(lid).index
        for nb in (st.copper[j] for j in (i - 1, i + 1) if 0 <= j < len(st.copper)):
            if shapes is None:
                out.append(RefCover(st.layer(lid).name, nb.name, (), None))
                continue
            covered, nets, bare = 0.0, [], lines
            for (layer, net), geom in shapes.items():
                if not isinstance(geom, shapely.Geometry) \
                        or layer != nb.layer_id or not net or net in own \
                        or board.net_role(net) == NET_SIGNAL \
                        or not shapely.box(*geom.bounds).intersects(lines):
                    continue
                part = lines.intersection(geom).length
                if part > _MIN_MM:
                    covered += part
                    nets.append((part, net))
                    bare = bare.difference(geom)
            nets.sort(reverse=True)
            out.append(RefCover(
                st.layer(lid).name, nb.name, tuple(n for _part, n in nets),
                min(covered / lines.length, 1.0), lines.length, tuple(part for part, _n in nets),
                bare.length, _in_own_clearances(board, bare, own, lid, nb.layer_id)))
    return out


def side_cover(board: Board, net: str, pieces: Iterable[SidePiece],
               sections: Iterable[Section]) -> list[SideCover]:
    """The copper beside *pieces* of *net*, per layer that has any."""
    from fysa.sim.netgraph import side_reach_mm
    st, shapes = board.stackup, board.copper_shapes or {}
    by_layer: dict[int, list[SidePiece]] = {}
    for p in pieces:
        by_layer.setdefault(p.layer_id, []).append(p)
    out = []
    for lid in sorted(by_layer, key=lambda k: st.layer(k).index):
        near = [p for p in by_layer[lid] if p.sides is not None]
        if not near:
            continue
        both = sum(p.length_mm for p in near if p.sides is not None and math.isfinite(p.sides[1]))
        reach = side_reach_mm(board, lid)
        zone = shapely.union_all([shapely.LineString(p.path).buffer(p.width_mm / 2 + reach,
                                                                    cap_style="flat") for p in near])
        nets = []
        for (layer, name), geom in shapes.items():
            if layer == lid and name and name != net and isinstance(geom, shapely.Geometry) \
                    and board.net_role(name) != NET_SIGNAL \
                    and shapely.box(*geom.bounds).intersects(zone):
                area = zone.intersection(geom).area
                if area > 0:
                    nets.append((area, name))
        mine = [s for s in sections if s.layer_id == lid]
        out.append(SideCover(
            st.layer(lid).name, sum(p.length_mm for p in by_layer[lid]),
            sum(p.length_mm for p in near) - both, both,
            min(p.sides[0] for p in near if p.sides is not None),
            tuple(n for _a, n in sorted(nets, reverse=True)),
            mean_impedance([q for s in mine for q in s.z_parts]).z0,
            mean_impedance([(s.length_mm, s.z_alone) for s in mine]).z0))
    return out


def _in_own_clearances(board: Board, bare, own: set[str], lid: int, ref_id: int) -> float:
    """How much of *bare*, trace with no reference copper on *ref_id*, lies in
    the clearances there round the vias and through-hole pads of nets *own*."""
    if bare.length <= _MIN_MM:
        return 0.0
    st = board.stackup
    low, high = sorted((st.layer(lid).index, st.layer(ref_id).index))

    def passes(v) -> bool:
        if not (st.has_layer(v.layer_start) and st.has_layer(v.layer_end)):
            return True
        a, b = sorted((st.layer(v.layer_start).index, st.layer(v.layer_end).index))
        return a <= low and high <= b

    ex = board.extract
    at = [(v.center, v.diameter_mm / 2) for v in ex.vias
          if board.net_name(v.net_index) in own and passes(v)]
    at += [(p.center, max(p.width_mm, p.height_mm) / 2) for p in ex.pads
           if p.is_through_hole and board.net_name(p.net_index) in own]
    if not at:
        return 0.0
    zone = shapely.union_all([shapely.Point(c.x, c.y).buffer(r + _CLEARANCE_MM) for c, r in at])
    return min(bare.intersection(zone).length, bare.length)


def _on_path(board: Board, path: PathProfile, segs: Iterable[SegRef]
             ) -> list[tuple[float, float]]:
    """The stretch of *path* each segment covers; segments off it are left out."""
    lines = [(s, shapely.LineString(s.path)) for s in path.sections
             if s.kind != VIA and len(s.path) > 1]

    def place(lid: int, p) -> float | None:
        pt = shapely.Point(p.x, p.y)
        near = min(((ln.distance(pt), s.start_mm + ln.project(pt)) for s, ln in lines
                    if s.layer_id == lid), default=None)
        return near[1] if near is not None and near[0] <= _ON_PATH_MM else None

    out = []
    for r in segs:
        s = segment(board, r)
        pts = s.points()
        mid = type(s.a)((pts[0].x + pts[1].x) / 2, (pts[0].y + pts[1].y) / 2) \
            if len(pts) == 2 else pts[len(pts) // 2]
        at = [place(r.layer_id, p) for p in (s.a, mid, s.b)]
        got = [a for a in at if a is not None]
        if len(got) == 3:
            out.append((min(got), max(got)))
    return sorted(out)


def _pair_props(board: Board, base: NetBase, segs: Sequence[SegRef],
                count: Count, stopped: Callable[[], bool]) -> tuple[PairProps, list]:
    """The pair's figures (over *segs*, when given) and its coupled sections."""
    from fysa.sim.channel import pair_sections, solve_gaps
    stretches = base.stretches
    if segs:
        lines = [(r.layer_id, _line(segment(board, r))) for r in segs]

        def touches(st) -> bool:
            p0, p1, lid = ((st.a0, st.a1, st.agg_layer) if st.agg_net == base.net
                           else (st.v0, st.v1, st.vic_layer))
            mid = shapely.Point((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
            return any(lid == layer and ln.distance(mid) <= _ON_PATH_MM for layer, ln in lines)
        stretches = [s for s in stretches if touches(s)]
    solve_gaps(board, stretches, count, stopped)
    secs = []
    for s in stretches:
        if stopped():
            break
        secs += pair_sections(board, [s])
    total = sum(s.length_mm for s in secs)
    dl = dt = None
    a, b = base.path, base.partner_path
    if a is not None and b is not None and not segs:
        dl = _trace_mm(a.sections) - _trace_mm(b.sections)
        dt = (a.delay_s - b.delay_s) * 1e12
    return PairProps(
        name=base.pair_name, partner=base.partner, coupled_mm=total,
        zdiff=(min(s.zdiff for s in secs), max(s.zdiff for s in secs)) if secs else None,
        zdiff_mean=sum(s.zdiff * s.length_mm for s in secs) / total if total > 0 else None,
        length_diff_mm=dl, delay_diff_ps=dt), secs


def _trace_mm(sections: Iterable[PathSection]) -> float:
    return sum(s.length_mm for s in sections if s.kind != VIA)


def _within(target: Target | None, sections: list[Section], coupled: list) -> float | None:
    """The share of the length inside the target's window."""
    if target is None:
        return None
    items = [(ln, z.z0) for s in sections for ln, z in s.z_parts]
    if target.diff:
        # Twice Z0 where the legs run apart, as the Impedance tab judges it.
        items = ([(s.length_mm, s.zdiff) for s in coupled]
                 or [(s.length_mm, 2 * s.z_alone.z0) for s in sections])
    lo, hi = target.window
    total = sum(ln for ln, _z in items)
    return sum(ln for ln, z in items if lo <= z <= hi) / total if total > 0 else None


def trace_props(board: Board, project, net: str, segs: Sequence[SegRef] = (),
                base: NetBase | None = None, *, pair: bool = True,
                stopped: Callable[[], bool] = lambda: False,
                progress: Callable[[SolveStep], None] | None = None) -> TraceProps | None:
    """The properties of *net*, or of its segments *segs*. None when it has
    no routed trace, or once *stopped* says the answer is no longer wanted.
    *base* is an earlier answer's, for the same net. Without *pair* a
    differential pair's coupled figures are left out. *progress* is told how
    far the field solves have got."""
    st = board.stackup
    segs = tuple(segs)
    chosen = list(segs) or net_segments(board, net)
    if not chosen:
        return None
    legs, coupling, gaps = steps(progress, PAIR_STEPS)
    if not pair:
        legs, = steps(progress, ("the trace",))
    if base is None or base.net != net:
        base = net_base(board, project, net, legs, stopped)
        if stopped():
            return None
    settings = SimSettings.from_dict(project.sim_settings if project else None)

    picked = {(r.layer_id, r.run, r.index) for r in chosen}
    pieces = [p for p in side_pieces(board, net, settings.side_copper)
              if (p.layer_id, p.run, p.index) in picked]
    lengths: dict[tuple[int, float, Sides | None], float] = {}
    solve_keys = []
    for (lid, w), by_sides in lengths_by_sides(pieces).items():
        solve_keys += [(lid, w, None), *((lid, w, q) for q in by_sides)]
        lengths |= {(lid, w, q): ln for q, ln in by_sides.items()}
    solve_widths(board, solve_keys, legs, stopped)
    solved, losses = {}, {}
    for k in dict.fromkeys(solve_keys):
        if stopped():
            return None
        solved[k] = trace_impedance(st, *k)
        losses[k] = loss_db_per_mm(board, solved[k], settings)
    sections = []
    for lid, w in sorted({k[:2] for k in lengths}, key=lambda k: (st.layer(k[0]).index, k[1])):
        mine = {k: ln for k, ln in lengths.items() if k[:2] == (lid, w)}
        ln = sum(mine.values())
        parts = tuple((x, solved[k]) for k, x in mine.items())
        loss_here = sum(losses[k] * x for k, x in mine.items()) / ln
        sections.append(Section(
            lid, st.layer(lid).name, w, ln, mean_impedance(parts),
            loss_db_per_mm=dict(zip(LOSS_HZ, loss_here.tolist(), strict=True)),
            parts=parts if any(k[2] is not None for k in mine) else (),
            alone=solved[(lid, w, None)]))
    total = sum(lengths.values())

    # Series quantities: along the path, unless segments were picked or the
    # path is all there is.
    series = lengths
    if not segs and base.path is not None \
            and abs(_trace_mm(base.path.sections) - total) > _BRANCH_MM:
        series = {}
        for p in base.path.sections:
            if p.kind != VIA and p.layer_id is not None:
                key = (p.layer_id, round(p.trace_width_mm or p.width_mm, WIDTH_ROUND), p.sides_mm)
                series[key] = series.get(key, 0.0) + p.length_mm
    l_nh = delay = r_ohm = 0.0
    loss = np.zeros(len(LOSS_HZ))
    for key, ln in series.items():
        z = solved.get(key) or trace_impedance(st, *key)
        l_nh += z.l_nh_per_mm * ln
        delay += z.delay_ps_per_mm * ln
        r_ohm += dc_resistance(key[1] * 1e-3, z.thickness_mm * 1e-3) * ln * 1e-3
        loss += loss_db_per_mm(board, z, settings) * ln

    pair_props, coupled = None, []
    if base.partner and pair:
        if not base.pair_done:
            base = add_pair(board, project, base, legs, coupling, stopped)
            if stopped():
                return None
        pair_props, coupled = _pair_props(board, base, segs, gaps, stopped)
        if stopped():
            return None
    target = None
    try:
        target = net_targets(board, project).get(net)
    except Exception:  # noqa: BLE001 - classes are optional
        log.exception("Targets failed")
    notes = list(base.notes)
    if base.path is None and not segs and board.net_role(net) == NET_SIGNAL:
        notes.append("No trace joins two ends of this net, so L, delay, resistance and loss "
                     "are summed over all of its trace.")
    # A coupled pair is judged on Zdiff, which this answer doesn't have yet.
    waiting = target is not None and target.diff and base.partner and pair_props is None
    return TraceProps(
        net=net, segments=segs, n_segments=len(chosen), sections=sections, length_mm=total,
        c_pf=sum(s.z.c_pf_per_mm * s.length_mm for s in sections),
        series_mm=sum(series.values()), l_nh=l_nh, delay_ps=delay, r_ohm=r_ohm,
        loss_db=dict(zip(LOSS_HZ, loss.tolist(), strict=True)), base=base,
        refs=reference_cover(board, chosen), target=target,
        within=None if waiting else _within(target, sections, coupled), pair=pair_props,
        on_path=_on_path(board, base.path, segs) if segs and base.path is not None else [],
        notes=notes, beside=side_cover(board, net, pieces, sections),
        sides_counted=settings.side_copper and bool(board.copper_shapes))
