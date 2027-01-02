"""A net's routed copper as a graph of line sections, for simulation.

Each routed run (:class:`fysa.traces.Trace`) becomes a chain of line
sections between **nodes**. Nodes are where something attaches: the run's
ends, a T-junction, a pad, a via, a change of width, and the ends of every
stretch coupled to another net. Runs that meet at a point share its node;
a run end inside a pad joins that pin; a run end on a via joins the via's
barrel at that layer.

**Vias** are modelled as their barrel, from the via's top layer to its
bottom layer. With the board's copper attached and a plane round the via
each stretch of it is made from the fields round it
(:mod:`fysa.sim.viafields`; ``ViaOptions.fields``). Otherwise it is a short
coaxial line.
The layers the net actually uses split it into sections; whatever runs on
past the last used layer is an open **stub** (:mod:`fysa.sim.si` reports
its quarter-wave resonance). Through-hole pins are taken as one node.

The barrel's impedance is that of a coaxial line, 60 / sqrt(Dk) ln(D / d),
with d the drilled hole and D the **antipad**. With the board's copper
attached (:meth:`fysa.board.Board.attach_copper`) D is measured: on every
copper layer the barrel passes, twice the distance from the via's centre to
the nearest ground or supply copper within :data:`ANTIPAD_SEARCH_MM`; the
layers that have such copper are combined as the mean of ln D (capacitances
in parallel along the barrel). Where no layer has copper that close, the
return current's nearest path is the closest via of a ground or supply net,
and D is twice the distance to it (to :data:`RETURN_VIA_MAX_MM`). With
neither, or with no copper attached, D is the via's pad plus
:data:`ANTIPAD_EXTRA_MM` each side, as an estimate. Each via records which
it used (``antipad_source``). The coaxial line has no fringing at each
plane and no coupling to neighbouring signal vias.

**Via pads** (:class:`ViaOptions`, off by default, for the coaxial line; the
fields have them already): each pad of the via is
a capacitance to ground at its layer's node of the barrel
(:class:`PadCap`), solved from the pad, the barrel and the planes round it
(:mod:`fysa.sim.viapad`). A pad exists on every layer of the via's span
that the importer does not mark as cleared (``unconnected_layer_ids``) and
that is not drilled away; with ``unused_pads`` off, only on the layers the
net uses and at the via's two ends. It needs the board's copper: with none
attached, or no reference copper near the via, a pad adds nothing.

**Back-drilling** shortens the barrel from its top or bottom end. A via
whose file records it (``backdrill_top_layer`` / ``backdrill_bottom_layer``,
the last layer the drill cuts) ends at that layer, with no pad there: the
drill stops somewhere between that layer and the next, so this is the
longest stub it can leave. Nets named in ``ViaOptions.backdrill_nets`` are
drilled from both ends to ``backdrill_stub_mm`` past the last layer the net
uses. A drill that would cut a layer the net uses is ignored, with a note.

**Pads** (with ``pads=True``): a surface pad is wider than the trace that
runs into it, so its impedance is lower. The stretch of the run inside the
pad takes the pad's width across the run, and the copper the run does not
cover (past a run that ends at the pad's centre) is an open **pad stub** of
that width there. Together they have the pad's area, so its capacitance is
that of a line as wide as the pad; the fringing at the pad's two ends is not
in it. A custom pad is taken as a rectangle of its outline's area. A stretch
coupled to another net keeps its own width, and the pad's extra area there goes into the stub. A pad with a cut-out in the plane next
to it (less than :data:`PAD_PLANE_MIN` covered, with the copper attached) is
left at the trace's width, with a note. Through-hole and via pads, the part
and its solder are not modelled.

**Plane gaps** (with ``gaps=True`` and the copper attached): where a run
crosses a slot, a void or a split in a reference plane
(:func:`fysa.return_path.plane_gaps`), the run is cut at the middle of the
crossing and the gap's series element (:mod:`fysa.sim.planegap`) joins the
two halves (:class:`GapPiece`), inside a coupled stretch as well; one that is
not modelled is only noted.

**Ground copper beside a trace** (with ``sides=True`` and the copper
attached): every few tenths of a millimetre the distance from each edge of a
run to the nearest ground or supply copper on its own layer is read, up to
``SIDE_REACH`` heights over the plane, and the run is cut where it changes.
Such a piece has its ``sides_mm``. Coupled stretches and pads don't.

**Coupled stretches** (:class:`fysa.coupling.Stretch`) are spliced in: the
victim's and the aggressor's runs are split at the stretch ends, and the
two pieces between become one coupled pair of lines. Stretches that
overlap one already spliced on either run are skipped (the stronger is
kept) and counted.

With ``bundle=True`` several aggressors may share a stretch of the
victim's run: the victim's run is the reference, every aggressor's stretch
is mapped onto it, and each slice where two or more aggressors run beside
the victim becomes one **bundle** of N coupled lines
(:class:`BundlePiece`), with the aggressor-to-aggressor coupling from
``agg_stretches`` where those aggressors run beside each other there (0
where they do not). Aggressor-to-aggressor stretches away from the victim's
stretches become coupled pairs of their own.

With ``mutual`` there is no victim: all the stretches count alike, and
lines that run side by side, directly or through one in between, are one
bundle wherever they do (:mod:`fysa.sim.linegroups`). SI Lab opens several
signals this way, so what it couples does not depend on which is first.

Where a pin has no routed copper reaching it (a pour connection, or an
unrouted net), it is joined to the net's nearest node with an ideal short
and a note says so.
"""
from __future__ import annotations

import fnmatch
import logging
import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np

from fysa.sim.linegroups import MAX_LINES, Beside, LineGroup, line_groups
from fysa.sim.planegap import GapModel
from fysa.sim.viafields import (
    COUPLED_MM,
    Cavity,
    Part,
    ViaShape,
    cavity_inductance_h,
    post_inductance_h,
    via_charges,
)

if TYPE_CHECKING:
    from fysa.return_path import PlaneGap
    from fysa.solver2d.board_xsec import Sides

log = logging.getLogger(__name__)

#: Points closer than this are one node (mm).
JOIN_MM = 0.01
#: Pieces shorter than this are shorts (mm).
MIN_PIECE_MM = 1e-3
#: Layer id of Altium's Multi-Layer (through-hole pads).
MULTI_LAYER = 74
#: Clearance assumed all round a via's pad for its antipad (mm), for its impedance.
ANTIPAD_EXTRA_MM = 0.3
#: Copper of another net further than this from a via's centre is not its
#: antipad edge (mm).
ANTIPAD_SEARCH_MM = 2.0
#: A return via further than this is not taken as the barrel's return (mm).
RETURN_VIA_MAX_MM = 5.0

#: A pad with less ground or supply copper than this beside it is not modelled.
PAD_PLANE_MIN = 0.5
#: Less of a pad's area than this left over is not worth a stub.
PAD_REST_MIN = 0.05

#: Ground copper beside a trace is looked for this many heights over the plane
#: away; there it changes a microstrip's impedance by about 1 %.
SIDE_REACH = 2.5
#: The distances found are put on steps of this ratio (about 1 % of impedance
#: at most), so that a board needs few field solves.
SIDE_STEP = 1.2

ANTIPAD_MEASURED = "measured"
ANTIPAD_RETURN_VIA = "return via"
ANTIPAD_ASSUMED = "assumed"

# Same fields as trace_props.SegRef, without bringing the trace properties
# module (which itself uses netgraph) into the simulator.
SegmentKey = tuple[str, int, int, int]
Span = tuple[str, int, float, float, float, float, float]

#: Where a via's back-drill came from.
BACKDRILL_FILE = "file"
BACKDRILL_SETTING = "setting"
C0 = 299_792_458.0


@dataclass(frozen=True, slots=True)
class ViaOptions:
    """How vias are modelled (see the module docstring)."""
    measure: bool = True
    fields: bool = True
    pads: bool = False
    unused_pads: bool = True
    backdrill_nets: tuple[str, ...] = ()
    backdrill_stub_mm: float = 0.25

    @classmethod
    def from_settings(cls, s) -> ViaOptions:
        """From :class:`fysa.sim.settings.SimSettings`."""
        names = tuple(x.strip() for x in s.backdrill_nets.replace(";", ",").split(",")
                      if x.strip())
        return cls(measure=s.via_measured, fields=s.via_fields, pads=s.via_pads,
                   unused_pads=s.via_unused_pads,
                   backdrill_nets=names, backdrill_stub_mm=max(s.backdrill_stub_mm, 0.0))

    def backdrilled(self, net: str) -> bool:
        return any(fnmatch.fnmatchcase(net.upper(), pat.upper()) for pat in self.backdrill_nets)


@dataclass
class _Run:
    net: str
    layer_id: int
    pts: np.ndarray           # (K, 2) polyline
    cum: np.ndarray           # (K,) arc length at each point (mm)
    widths: np.ndarray        # (K-1,) width of each polyline segment
    splits: set[float] = field(default_factory=set)
    coupled: list[tuple[float, float]] = field(default_factory=list)
    #: Stretches inside a pad: from, to, the pad's width across the run, name.
    pads: list[tuple[float, float, float, str]] = field(default_factory=list)
    #: Plane-gap crossings: arc position -> (geometry, model).
    gaps: dict[float, tuple[PlaneGap, GapModel]] = field(default_factory=dict)
    #: Stretches with ground copper beside them: from, to, distance on each side.
    sides: list[tuple[float, float, Sides]] = field(default_factory=list)

    run_index: int = 0
    boundaries: tuple[float, ...] = ()

    def source_segments(self, sa: float, sb: float) -> tuple[SegmentKey, ...]:
        """The tracks or arcs that have copper inside this interval."""
        if not self.boundaries:
            return ()
        lo, hi = sorted((sa, sb))
        start = bisect_right(self.boundaries, lo + 1e-8) - 1
        stop = bisect_left(self.boundaries, hi - 1e-8)
        return tuple((self.net, self.layer_id, self.run_index, i)
                     for i in range(max(start, 0), min(stop, len(self.boundaries) - 1))
                     if self.boundaries[i + 1] > self.boundaries[i])

    def spans(self, sa: float, sb: float) -> tuple[Span, ...]:
        if not self.boundaries:
            return ()
        path = self.slice(sa, sb)
        width = self.width_at((sa + sb) / 2)
        return tuple((self.net, self.layer_id, *a, *b, width)
                     for a, b in zip(path, path[1:], strict=False))

    @property
    def length(self) -> float:
        return float(self.cum[-1])

    def point_at(self, s: float) -> tuple[float, float]:
        s = min(max(s, 0.0), self.length)
        i = int(np.searchsorted(self.cum, s, side="right") - 1)
        i = min(max(i, 0), len(self.pts) - 2)
        seg = self.cum[i + 1] - self.cum[i]
        t = 0.0 if seg <= 0 else (s - self.cum[i]) / seg
        p = self.pts[i] + t * (self.pts[i + 1] - self.pts[i])
        return float(p[0]), float(p[1])

    def width_at(self, s: float) -> float:
        i = int(np.searchsorted(self.cum, s, side="right") - 1)
        return float(self.widths[min(max(i, 0), len(self.widths) - 1)])

    def slice(self, sa: float, sb: float) -> tuple[tuple[float, float], ...]:
        """The polyline from arc position *sa* to *sb* (its corners kept)."""
        lo, hi = min(sa, sb), max(sa, sb)
        inner = [(float(self.pts[i][0]), float(self.pts[i][1]))
                 for i in range(len(self.cum)) if lo + 1e-9 < self.cum[i] < hi - 1e-9]
        out = (self.point_at(lo), *inner, self.point_at(hi))
        return out if sa <= sb else tuple(reversed(out))

    def project(self, x: float, y: float) -> tuple[float, float]:
        """``(arc position, distance)`` of the closest point on the run."""
        a = self.pts[:-1]
        b = self.pts[1:]
        ab = b - a
        L2 = np.einsum("ij,ij->i", ab, ab)
        p = np.array([x, y])
        t = np.where(L2 > 0, np.einsum("ij,ij->i", p - a, ab) / np.where(L2 > 0, L2, 1), 0.0)
        t = np.clip(t, 0.0, 1.0)
        q = a + ab * t[:, None]
        d = np.hypot(q[:, 0] - x, q[:, 1] - y)
        i = int(np.argmin(d))
        return float(self.cum[i] + t[i] * math.sqrt(L2[i])), float(d[i])


@dataclass(frozen=True, slots=True)
class LinePiece:
    a: str
    b: str
    net: str
    layer_id: int
    width_mm: float
    length_mm: float
    #: The piece's polyline from node ``a`` to node ``b`` (for drawing a
    #: position along it; empty when not recorded).
    path: tuple[tuple[float, float], ...] = ()
    #: Inside this pad ("R1.2"): ``width_mm`` is then the pad's.
    pad: str = ""
    #: The trace's own width there (0: ``width_mm``).
    drawn_width_mm: float = 0.0
    segments: tuple[SegmentKey, ...] = ()
    spans: tuple[Span, ...] = ()
    #: Distance to ground copper on each side of the trace; None: none near.
    sides_mm: Sides | None = None

    @property
    def trace_width_mm(self) -> float:
        return self.drawn_width_mm or self.width_mm


@dataclass(frozen=True, slots=True)
class CoupledPiece:
    """Two lines side by side: conductor 0 is the aggressor, 1 the victim."""
    near: tuple[str, str]
    far: tuple[str, str]
    nets: tuple[str, str]
    layers: tuple[int, int]
    widths_mm: tuple[float, float]
    length_mm: float
    k_l: float
    k_c: float
    segments: tuple[SegmentKey, ...] = ()
    spacing_mm: float = 0.0
    spans: tuple[Span, ...] = ()


@dataclass(frozen=True, slots=True)
class BundlePiece:
    """N lines side by side: the aggressors, then the victim (last). With
    ``mutual`` (:func:`build_graph`) they are in order across the board.
    ``k_l`` / ``k_c`` are N x N coupling coefficients (diagonal 1)."""
    near: tuple[str, ...]
    far: tuple[str, ...]
    nets: tuple[str, ...]
    layers: tuple[int, ...]
    widths_mm: tuple[float, ...]
    length_mm: float
    k_l: tuple[tuple[float, ...], ...]
    k_c: tuple[tuple[float, ...], ...]
    segments: tuple[SegmentKey, ...] = ()
    order: tuple[int, ...] = ()
    spacings_mm: tuple[float, ...] = ()
    spans: tuple[Span, ...] = ()


@dataclass(frozen=True, slots=True)
class BarrelPiece:
    a: str
    b: str
    net: str
    length_mm: float
    z0: float
    dk: float
    stub: bool                 # ends open (past the last used layer)
    via: int = -1              # which via of the graph it is part of
    drill_mm: float = 0.0
    antipad_mm: float = 0.0
    #: The share of the via's pad capacitance counted with this piece (pF),
    #: for its apparent impedance and delay. The circuit does not use it:
    #: there the pads are lumped at their nodes (:attr:`NetGraph.pad_caps`).
    pad_c_pf: float = 0.0
    #: The copper layers of the two ends (of a drilled-away end: the nearest).
    layers: tuple[int, int] = (0, 0)
    x: float = 0.0
    y: float = 0.0
    antipad_source: str = ""
    #: The piece from the fields round it (:mod:`fysa.sim.viafields`), from
    #: ``a`` to ``b``; ``z0`` and ``dk`` are then of the line with the same
    #: total inductance and capacitance. Empty: a coaxial line.
    parts: tuple[Part, ...] = ()

    @property
    def barrel_delay_s(self) -> float:
        return self.length_mm * 1e-3 * math.sqrt(self.dk) / C0

    @property
    def _load(self) -> float:
        """sqrt(1 + pad capacitance / the barrel's own)."""
        own_pf = self.barrel_delay_s / self.z0 * 1e12
        return math.sqrt(1.0 + self.pad_c_pf / own_pf) if own_pf > 0 else 1.0

    @property
    def z_apparent(self) -> float:
        """The piece as one short line carrying its pads: sqrt(L / (C + C
        pads)). Equal to ``z0`` with no pads."""
        return self.z0 / self._load

    @property
    def delay_s(self) -> float:
        """sqrt(L (C + C pads)): the barrel's delay with its pads' added."""
        return self.barrel_delay_s * self._load


@dataclass(frozen=True, slots=True)
class PadCap:
    """A via pad's capacitance to ground at node ``node``."""
    node: str
    net: str
    layer_id: int
    c_pf: float
    via: int


@dataclass(frozen=True, slots=True)
class GapPiece:
    """A crossing of an opening in the reference plane: a series element
    between the two halves of the run (no length of its own)."""
    a: str
    b: str
    net: str
    layer_id: int
    x: float
    y: float
    #: The trace's width at the crossing.
    width_mm: float
    geometry: PlaneGap
    model: GapModel


@dataclass
class NetGraph:
    lines: list[LinePiece] = field(default_factory=list)
    coupled: list[CoupledPiece] = field(default_factory=list)
    bundles: list[BundlePiece] = field(default_factory=list)
    barrels: list[BarrelPiece] = field(default_factory=list)
    #: Pad copper no trace runs over: open lines, not part of any path.
    pad_stubs: list[LinePiece] = field(default_factory=list)
    #: The modelled pads, by name.
    pads: list[str] = field(default_factory=list)
    pad_caps: list[PadCap] = field(default_factory=list)
    #: Modelled crossings of openings in the reference planes.
    gaps: list[GapPiece] = field(default_factory=list)
    pins: dict[tuple[str, str], str] = field(default_factory=dict)
    pin_nets: dict[tuple[str, str], str] = field(default_factory=dict)
    node_xy: dict[str, tuple[float, float, int]] = field(default_factory=dict)
    vias: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped_stretches: int = 0
    nets: tuple[str, ...] = ()

    def routed_length_mm(self, net: str) -> float:
        return sum(p.length_mm for p in self.lines if p.net == net) + sum(
            p.length_mm for p in self.coupled for i in (0, 1) if p.nets[i] == net) + sum(
            p.length_mm for p in self.bundles for n in p.nets if n == net)


class _UF:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, a: str) -> str:
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Keep pin names as the representative: they read better.
            if "." in rb and "|" not in rb:
                ra, rb = rb, ra
            self.parent[rb] = ra


def _run_from_trace(tr, run_index: int = 0, track_origin: bool = False) -> _Run | None:
    pts: list[tuple[float, float]] = []
    widths: list[float] = []
    bounds = [0]
    for seg in tr.segments:
        sp = seg.points()
        if not pts:
            pts.append((sp[0].x, sp[0].y))
        for p in sp[1:]:
            pts.append((p.x, p.y))
            widths.append(seg.width_mm)
        if track_origin:
            bounds.append(len(widths))
    if len(pts) < 2:
        return None
    arr = np.array(pts, float)
    d = np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1]))
    cum = np.concatenate([[0.0], np.cumsum(d)])
    if cum[-1] <= 0:
        return None
    return _Run(tr.net, tr.layer_id, arr, cum, np.array(widths, float), run_index=run_index,
                boundaries=tuple(float(cum[i]) for i in bounds) if track_origin else ())


def _pad_lookup(board) -> dict[tuple[str, str], object]:
    ex = board.extract
    out: dict[tuple[str, str], object] = {}
    for pad in ex.pads:
        if pad.component_index < 0:
            continue
        des = ex.pcb_components[pad.component_index].designator
        out.setdefault((des, pad.designator), pad)
    return out


def _inside_pad(pad, x: float, y: float, margin: float) -> bool:
    if pad is None:
        return False
    if pad.custom_outlines:
        import shapely

        from fysa.geometry.altium_geometry import _pad_polygon
        shape = _pad_polygon(pad)
        if shape is not None:
            return shape.distance(shapely.Point(x, y)) <= margin
    dx, dy = x - pad.center.x, y - pad.center.y
    r = math.radians(-getattr(pad, "rotation_deg", 0.0))
    lx = dx * math.cos(r) - dy * math.sin(r)
    ly = dx * math.sin(r) + dy * math.cos(r)
    return (abs(lx) <= pad.width_mm / 2 + margin) and (abs(ly) <= pad.height_mm / 2 + margin)


def _node(net: str, layer: int, x: float, y: float) -> str:
    return f"{net}|{layer}|{x:.4f},{y:.4f}"


def _layer_matches(pin_layer: int, layer: int) -> bool:
    return pin_layer == layer or pin_layer == MULTI_LAYER


class _CopperIndex:
    """Per-layer spatial index of the board's copper shapes, for a via's
    clearance to other nets."""

    def __init__(self, shapes) -> None:
        self._shapes = shapes
        self._trees: dict[int, tuple[object, list[str], list[object]]] = {}

    def _layer(self, lid: int):
        if lid not in self._trees:
            from shapely import STRtree
            names = [n for (layer, n) in self._shapes if layer == lid]
            geoms = [self._shapes[(lid, n)] for n in names]
            self._trees[lid] = (STRtree(geoms) if geoms else None, names, geoms)
        return self._trees[lid]

    def clearance(self, lid: int, x: float, y: float, refs: set[str],
                  reach: float) -> float | None:
        """Distance from ``(x, y)`` to the nearest copper of one of the
        nets *refs* on layer *lid*, within *reach*; ``None`` with none."""
        found = self.nearest(lid, x, y, refs, reach)
        return None if found is None else found[0]

    def nearest(self, lid: int, x: float, y: float, refs: set[str],
                reach: float) -> tuple[float, str] | None:
        """:meth:`clearance` and the net it is to."""
        import shapely
        tree, names, geoms = self._layer(lid)
        if tree is None:
            return None
        pt = shapely.Point(x, y)
        best = None
        for i in tree.query(pt.buffer(reach)):
            if names[int(i)] not in refs:
                continue
            d = float(geoms[int(i)].distance(pt))
            if d <= reach and (best is None or d < best[0]):
                best = d, names[int(i)]
        return best


    def cover(self, lid: int, shape, refs: set[str]) -> float:
        """Share (0..1) of *shape* with copper of the nets *refs* on *lid*."""
        import shapely
        tree, names, geoms = self._layer(lid)
        if tree is None:
            return 0.0
        parts = [geoms[int(i)].intersection(shape) for i in tree.query(shape)
                 if names[int(i)] in refs]
        return float(shapely.union_all(parts).area / shape.area) if parts else 0.0


def _copper_index(board) -> _CopperIndex | None:
    shapes = getattr(board, "copper_shapes", None)
    if not shapes:
        return None
    idx = board.__dict__.get("_copper_index")
    if idx is None:
        idx = board.__dict__["_copper_index"] = _CopperIndex(shapes)
    return idx


def _return_vias(board, nets: set[str]) -> np.ndarray:
    """Centres of the vias on ground and supply nets, ``(n, 2)``."""
    pts = []
    for v in board.extract.vias:
        if v.net_index < 0:
            continue
        name = board.net_name(v.net_index)
        if name not in nets and board.net_role(name) in ("ground", "power"):
            pts.append((v.center.x, v.center.y))
    return np.asarray(pts, float).reshape(-1, 2)


def _reference_nets(board, nets: set[str]) -> set[str]:
    """Ground and supply nets (a via's return references), cached."""
    refs = board.__dict__.get("_reference_nets")
    if refs is None:
        refs = board.__dict__["_reference_nets"] = {
            n for n in board.nets if board.net_role(n) in ("ground", "power")}
    return refs - nets


def barrel_z0(drill_mm: float, antipad_mm: float, dk: float) -> float:
    """A via barrel's impedance (ohm): a coaxial line of the drilled hole
    inside the antipad (see the module docstring). Board mode and SI Lab's
    via block both use it."""
    z0 = 60.0 / math.sqrt(dk) * math.log(
        max(antipad_mm, drill_mm + 0.05) / max(drill_mm, 0.05))
    return max(z0, 10.0)


def via_antipad(board, v, net: str, span: Sequence[int], index: _CopperIndex | None,
                returns: np.ndarray | None) -> tuple[float, str, float | None]:
    """``(antipad diameter mm, source, distance to the nearest return via
    mm or None)`` of via *v* (see the module docstring)."""
    near = None
    if returns is not None and len(returns):
        d = np.hypot(returns[:, 0] - v.center.x, returns[:, 1] - v.center.y)
        near = float(d.min())
    assumed = v.diameter_mm + 2.0 * ANTIPAD_EXTRA_MM
    if index is None:
        return assumed, ANTIPAD_ASSUMED, near
    floor = v.hole_diameter_mm / 2 + 0.02
    refs = _reference_nets(board, {net})
    logs = []
    for lid in span:
        c = index.clearance(lid, v.center.x, v.center.y, refs, ANTIPAD_SEARCH_MM)
        if c is not None and c > floor:
            logs.append(math.log(2.0 * c))
    if logs:
        return math.exp(sum(logs) / len(logs)), ANTIPAD_MEASURED, near
    if near is not None and floor < near <= RETURN_VIA_MAX_MM:
        return 2.0 * near, ANTIPAD_RETURN_VIA, near
    return assumed, ANTIPAD_ASSUMED, near


def _pad_size(pad) -> tuple[float, float]:
    """A surface pad's sides, a round-ended one's shortened across to keep
    its area."""
    w, h = pad.width_mm, pad.height_mm
    share = 1.0 if pad.shape == 1 else min(max(pad.corner_radius_pct, 0), 100) / 100.0
    lost = (1.0 - math.pi / 4.0) * (share * min(w, h)) ** 2
    k = math.sqrt(max(1.0 - lost / (w * h), 0.1))
    return w * k, h * k


def _custom_as_rectangle(pad):
    """A custom pad as the rectangle its outline fits in, shrunk to the
    outline's area: the size it is stored with is only its anchor's. Any
    other pad as it is."""
    if not pad.custom_outlines:
        return pad
    from dataclasses import replace

    from fysa.geometry.altium_geometry import _pad_polygon
    from fysa.importers.altium.extract import Pt2D
    shape = _pad_polygon(pad)
    if shape is None:
        return pad
    box = shape.minimum_rotated_rectangle
    if box.geom_type != "Polygon" or box.area <= 0:
        return pad
    a, b, c = box.exterior.coords[:3]
    k = math.sqrt(shape.area / box.area)
    return replace(pad, center=Pt2D(box.centroid.x, box.centroid.y),
                   width_mm=math.dist(a, b) * k, height_mm=math.dist(b, c) * k,
                   rotation_deg=math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])),
                   shape=2, corner_radius_pct=0, custom_outlines=())


def _inside_rect(r: _Run, pad, w: float, h: float
                 ) -> list[tuple[float, float, float, float]]:
    """The stretches of *r* inside *pad* taken as *w* x *h*: from, to, and
    how far each goes along the pad's own two axes (mm)."""
    a = math.radians(-pad.rotation_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    pts = (r.pts - (pad.center.x, pad.center.y)) @ rot.T
    half = np.array([w / 2, h / 2])
    out: list[list] = []
    for i, (p, q) in enumerate(zip(pts, pts[1:], strict=False)):
        d = q - p
        t0, t1 = 0.0, 1.0
        for k in (0, 1):
            if abs(d[k]) < 1e-12:
                if abs(p[k]) > half[k]:
                    t1 = -1.0
                continue
            u, v = sorted(((-half[k] - p[k]) / d[k], (half[k] - p[k]) / d[k]))
            t0, t1 = max(t0, u), min(t1, v)
        seg = float(r.cum[i + 1] - r.cum[i])
        if (t1 - t0) * seg <= 1e-9:
            continue
        s0, s1 = float(r.cum[i] + t0 * seg), float(r.cum[i] + t1 * seg)
        step = d * (t1 - t0)
        if out and s0 - out[-1][1] < 1e-6:
            out[-1][1] = s1
            out[-1][2] = out[-1][2] + step
        else:
            out.append([s0, s1, step])
    return [(s0, s1, abs(float(v[0])), abs(float(v[1]))) for s0, s1, v in out]


def _along_w(dx: float, dy: float, w: float, h: float) -> bool:
    """Whether a stretch runs along the pad's *w* side. At 45 degrees it is
    taken along the longer one, so that equal pads come out equal."""
    return w >= h if abs(dx - dy) <= 0.01 * max(dx, dy) else dx > dy


def _clear_of(lo: float, hi: float, taken: Iterable[tuple]) -> list[tuple[float, float]]:
    """``lo`` to ``hi`` less the stretches *taken*."""
    out = [(lo, hi)]
    for t in taken:
        out = [(a, b) for x, y in out for a, b in ((x, min(y, t[0])), (max(x, t[1]), y))
               if b - a > MIN_PIECE_MM]
    return out


def _add_pads(board, g: NetGraph, by_net_layer, node_at) -> None:
    """Give the runs their pads' widths, and *g* the pad stubs (see the
    module docstring)."""
    ex, st = board.extract, board.stackup
    index = _copper_index(board)
    order = [c.layer_id for c in st.copper]
    unplaned = []
    for i, pad in enumerate(ex.pads):
        pad = _custom_as_rectangle(pad)
        if pad.net_index < 0 or pad.is_through_hole or pad.hole_mm > 0 \
                or min(pad.width_mm, pad.height_mm) <= 0:
            continue
        net = board.net_name(pad.net_index)
        runs = by_net_layer.get((net, pad.layer_id), ())
        if not runs:
            continue
        w, h = _pad_size(pad)
        inside = [(r, *x) for r in runs for x in _inside_rect(r, pad, w, h)]
        if not inside:
            continue
        name = pad.designator
        if pad.component_index >= 0:
            name = f"{ex.pcb_components[pad.component_index].designator}.{name}"
        if index is not None:
            import shapely
            from shapely import affinity
            rect = affinity.rotate(shapely.box(
                pad.center.x - w / 2, pad.center.y - h / 2, pad.center.x + w / 2,
                pad.center.y + h / 2), pad.rotation_deg, origin="center")
            k = order.index(pad.layer_id)
            refs = _reference_nets(board, {net})
            if max((index.cover(order[j], rect, refs) for j in (k - 1, k + 1)
                    if 0 <= j < len(order)), default=0.0) < PAD_PLANE_MIN:
                unplaned.append(name)
                continue
        # The pad's width across each stretch; a slanting one covers less.
        across = [(h if _along_w(dx, dy, w, h) else w) * max(dx, dy) / (hi - lo)
                  for _r, lo, hi, dx, dy in inside]
        area = w * h
        over = sum(a * (x[2] - x[1]) for a, x in zip(across, inside, strict=True)) / area
        used = 0.0
        for a, (r, lo, hi, _dx, _dy) in zip(across, inside, strict=True):
            a = round(a / max(over, 1.0), 2)      # few distinct widths to solve
            free = _clear_of(lo, hi, [*r.coupled, *r.pads])
            for x0, x1 in free:
                own = r.width_at((x0 + x1) / 2)
                used += max(a, own) * (x1 - x0)
                if a > own + 1e-4:
                    r.pads.append((x0, x1, a, name))
                    r.splits.update((x0, x1))
            rest = (hi - lo) - sum(b - c for c, b in free)
            used += rest * r.width_at((lo + hi) / 2)
        g.pads.append(name)
        # What no run covers hangs off the point nearest the pad's centre.
        r, lo, hi, dx, dy = max(inside, key=lambda x: x[2] - x[1])
        wide = round(h if _along_w(dx, dy, w, h) else w, 2)
        rest = (area - used) / max(wide, 0.01)
        if wide > r.width_at((lo + hi) / 2) and area - used > PAD_REST_MIN * area \
                and rest > MIN_PIECE_MM:
            s = min(max(r.project(pad.center.x, pad.center.y)[0], lo), hi)
            r.splits.add(s)
            g.pad_stubs.append(LinePiece(node_at(r, s), f"{net}|pad{i}|open", net,
                                         pad.layer_id, wide, rest, (), name))
    if index is None and g.pads:
        g.notes.append("The copper shapes are not loaded: every surface pad is taken as over a "
                       "plane, which reads far too low in impedance where the plane is cut away "
                       "under a pad.")
    if unplaned:
        g.notes.append(f"No plane beside {', '.join(unplaned[:6])}"
                       + (f" and {len(unplaned) - 6} more" if len(unplaned) > 6 else "")
                       + ": taken at the trace's width, not as pads.")


def side_reach_mm(board, layer_id: int) -> float:
    """How far from a trace's edge :func:`side_copper` looks on a layer."""
    c = board.stackup.layer(layer_id)
    return SIDE_REACH * min((q.thickness_mm for q in (c.above, c.below) if q is not None),
                            default=0.0)


def side_copper(board, layer_id: int, pts: np.ndarray, cum: np.ndarray, widths: np.ndarray,
                refs: set[str]) -> list[tuple[float, float, Sides]]:
    """``(from, to, (distance, distance))`` along a trace's polyline where
    copper of the nets *refs* lies beside it on its own layer (see the module
    docstring); the smaller distance first, inf where a side has none."""
    import shapely
    index = _copper_index(board)
    if index is None:
        return []
    tree, names, geoms = index._layer(layer_id)
    if tree is None:
        return []
    reach, total = side_reach_mm(board, layer_id), float(cum[-1])
    if reach <= 0:
        return []
    line = shapely.LineString(pts)
    zone = line.buffer(float(widths.max()) / 2 + reach, cap_style="flat")
    near = [geoms[int(i)] for i in tree.query(zone) if names[int(i)] in refs]
    if not near:
        return []
    copper = shapely.union_all([q.intersection(zone) for q in near])
    if copper.is_empty:
        return []
    n = max(1, math.ceil(total / min(max(float(widths.min()), 0.1), 0.5)))
    at = (np.arange(n) + 0.5) * total / n
    seg = np.clip(np.searchsorted(cum, at, side="right") - 1, 0, len(widths) - 1)
    d = pts[seg + 1] - pts[seg]
    ln = np.hypot(d[:, 0], d[:, 1])
    u = d / np.where(ln > 0, ln, 1.0)[:, None]
    p = pts[seg] + u * (at - cum[seg])[:, None]
    found = np.zeros((n, 2), int)                      # step of the distance; 0: none
    for k, sign in enumerate((1.0, -1.0)):
        normal = sign * np.column_stack([-u[:, 1], u[:, 0]])
        edge = p + normal * (widths[seg] / 2)[:, None]
        rays = shapely.linestrings(np.stack([edge, edge + normal * reach], axis=1))
        gap = shapely.distance(shapely.points(edge), shapely.intersection(rays, copper))
        ok = np.isfinite(gap) & (gap > 1e-3)
        steps = np.zeros(n, int)
        steps[ok] = np.round(np.log(gap[ok] / reach) / math.log(SIDE_STEP)).astype(int) - 1
        if n >= 5:                                     # a thermal spoke or a via's pad
            padded = np.pad(steps, 2, mode="edge")
            steps = np.sort(np.lib.stride_tricks.sliding_window_view(padded, 5), axis=1)[:, 2]
        found[:, k] = steps
    found.sort(axis=1)                                 # the nearer side first

    def mm(step: int) -> float:
        return round(reach * SIDE_STEP ** (step + 1), 4) if step else math.inf
    moves = np.flatnonzero(np.any(np.diff(found, axis=0) != 0, axis=1)) + 1
    cuts = [0, *(int(i) for i in moves), n]
    return [(a * total / n, b * total / n, (mm(int(found[a, 0])), mm(int(found[a, 1]))))
            for a, b in zip(cuts, cuts[1:], strict=False) if found[a].any()]


def _add_sides(board, runs: list[_Run], refs: set[str]) -> None:
    """Cut each run where the ground copper beside it starts, ends or moves."""
    for r in runs:
        try:
            r.sides = side_copper(board, r.layer_id, r.pts, r.cum, r.widths, refs - {r.net})
        except Exception:  # noqa: BLE001 - odd copper must not stop a simulation
            log.exception("copper beside %s failed", r.net)
            continue
        for a, b, _gaps in r.sides:
            r.splits.update((a, b))


def _add_gaps(board, g: NetGraph, runs: list[_Run], cap_esr_ohm: float,
              cap_esl_h: float) -> None:
    """Find each run's plane-gap crossings and cut the run there (see the
    module docstring)."""
    from fysa.return_path import gap_model, plane_gaps, ref_copper_of
    ref = ref_copper_of(board)
    if ref is None:
        return
    names = {c.layer_id: c.name for c in board.stackup.copper}
    for r in runs:
        try:
            found = plane_gaps(board, ref, r.pts, r.layer_id, r.net)
        except Exception as e:  # noqa: BLE001 - odd copper must not stop a simulation
            log.exception("plane gaps of %s failed", r.net)
            g.notes.append(f"{r.net}: its reference planes could not be read for gaps "
                           f"({type(e).__name__}); solved over solid planes.")
            continue
        for gap in found:
            s = (gap.s0 + gap.s1) / 2
            try:
                m = gap_model(gap, r.width_at(s), cap_esr_ohm=cap_esr_ohm,
                              cap_esl_h=cap_esl_h)
            except Exception as e:  # noqa: BLE001
                log.exception("plane gap model of %s failed", r.net)
                g.notes.append(f"{r.net} at ({gap.x:.2f}, {gap.y:.2f}): the plane gap could "
                               f"not be solved ({type(e).__name__}); left out.")
                continue
            where = (f"{r.net} at ({gap.x:.2f}, {gap.y:.2f}) crosses a "
                     f"{gap.gap_mm:.2f} mm {'split' if gap.is_open else 'opening'} in "
                     f"{names.get(gap.ref_layer, gap.ref_layer)}")
            if not m.modelled:
                g.notes.append(f"{where}: {m.describe()}.")
                continue
            r.splits.add(s)
            r.gaps[s] = (gap, m)


def _across(runs: Sequence[_Run], group: LineGroup) -> list[tuple[float, int]]:
    """Each line's offset (mm) across the first one's direction, sorted."""
    r0, a, b = group.lines[0]
    mid = np.array(runs[r0].point_at((a + b) / 2))
    along = np.subtract(runs[r0].point_at(b), runs[r0].point_at(a))
    normal = np.array([-along[1], along[0]]) / max(math.hypot(*along), 1e-12)
    return sorted((float(np.subtract(runs[r].point_at((x + y) / 2), mid) @ normal), i)
                  for i, (r, x, y) in enumerate(group.lines))


def _add_groups(g: NetGraph, runs: Sequence[_Run], groups: Sequence[LineGroup],
                signal: dict[str, str], end_at) -> None:
    """The groups' coupled pairs and bundles. Lines are numbered across the
    board, the same way round along the whole bus as in its widest section.
    *signal*: each net's signal, in the order they were chosen."""
    across = [_across(runs, grp) for grp in groups]

    def order(k: int) -> list[str]:
        return [signal[runs[groups[k].lines[i][0]].net] for _o, i in across[k]]

    def turned(names: Sequence[str], rank: dict[str, int]) -> bool:
        """Whether *names* run the other way round from their ranks."""
        known = [rank[x] for x in names if x in rank]
        return sum(np.sign(y - x) for n, x in enumerate(known) for y in known[n + 1:]) < 0

    rank = {name: i for i, name in enumerate(dict.fromkeys(signal.values()))}
    if groups:
        widest = order(max(range(len(groups)), key=lambda k: (len(groups[k].lines),
                                                              groups[k].length_mm)))
        if turned(widest, rank):
            widest.reverse()
        rank = {name: i for i, name in enumerate(dict.fromkeys(widest))}
    for k, grp in enumerate(groups):
        offsets = across[k][::-1] if turned(order(k), rank) else across[k]
        index = [i for _o, i in offsets]
        lines = [(runs[r], a, b) for r, a, b in (grp.lines[i] for i in index)]
        for r, a, b in lines:
            r.splits.update((a, b))
            r.coupled.append((min(a, b), max(a, b)))
        widths = tuple(r.width_at((a + b) / 2) for r, a, b in lines)
        near = tuple(end_at(r, a, b) for r, a, b in lines)
        far = tuple(end_at(r, b, a) for r, a, b in lines)
        line_nets = tuple(r.net for r, _a, _b in lines)
        layers = tuple(r.layer_id for r, _a, _b in lines)
        segments = tuple(x for r, a, b in lines for x in r.source_segments(a, b))
        spans = tuple(x for r, a, b in lines for x in r.spans(a, b))
        if len(lines) == 2:
            g.coupled.append(CoupledPiece(
                near=(near[0], near[1]), far=(far[0], far[1]),
                nets=(line_nets[0], line_nets[1]), layers=(layers[0], layers[1]),
                widths_mm=(widths[0], widths[1]), length_mm=grp.length_mm,
                k_l=float(grp.k_l[0, 1]), k_c=float(grp.k_c[0, 1]),
                segments=segments, spacing_mm=grp.spacing_mm, spans=spans))
            continue
        flat = len(set(layers)) == 1
        g.bundles.append(BundlePiece(
            near=near, far=far, nets=line_nets, layers=layers, widths_mm=widths,
            length_mm=grp.length_mm, segments=segments, spans=spans,
            order=tuple(range(len(lines))) if flat else (),
            spacings_mm=tuple(abs(q[0] - p[0]) - (v + w) / 2 for p, q, v, w in zip(
                offsets, offsets[1:], widths, widths[1:], strict=False)) if flat else (),
            k_l=tuple(tuple(float(x) for x in row) for row in grp.k_l[np.ix_(index, index)]),
            k_c=tuple(tuple(float(x) for x in row) for row in grp.k_c[np.ix_(index, index)])))


def build_graph(board, nets: Iterable[str], stretches: Sequence = (), *,
                via_dk: float | None = None, agg_stretches: Sequence = (),
                bundle: bool = False, measure_vias: bool = True,
                pads: bool = False, via_options: ViaOptions | None = None,
                gaps: bool = False, cap_esr_ohm: float = 15e-3,
                cap_esl_h: float = 0.6e-9, track_origin: bool = False,
                split_segments: frozenset[SegmentKey] = frozenset(),
                split_all: bool = False, isolated: bool = False,
                join_unrouted: bool = True, sides: bool = False,
                mutual: dict[str, str] | None = None) -> NetGraph:
    """The graph of *nets* (their routed copper, pins and vias), with
    *stretches* (aggressor-victim coupled stretches between these nets)
    spliced in; with *bundle*, aggressors sharing the victim's stretch form
    multi-line sections, coupled to each other by *agg_stretches*. With
    *mutual* (each net's signal), both lists are coupling among equals, with
    no victim. With
    *measure_vias* (and the board's copper attached) each via's antipad is
    read from the copper; otherwise it is assumed. With *pads* the surface
    pads the trace runs into have their own width. *via_options* sets the
    whole via model (pads, back-drilling) and then stands in for
    *measure_vias*. With *gaps* (and the copper attached) crossings of
    openings in the reference planes get their series element; *cap_esr_ohm*
    and *cap_esl_h* are those of a capacitor across a split. SI Lab can
    retain the original tracks/arcs, splitting at the boundaries of selected
    ones before the coupled sections are spliced into the graph. For isolated
    copper, omit pins and unselected runs. Pin paths disable ideal shortcuts
    to unreached pins."""
    vo = via_options or ViaOptions(measure=measure_vias)
    measure_vias = vo.measure
    nets = list(dict.fromkeys(nets))
    g = NetGraph(nets=tuple(nets))
    uf = _UF()
    st = board.stackup
    copper_ids = {c.layer_id for c in st.copper}
    runs: list[_Run] = []
    selected_runs = {k[:3] for k in split_segments}
    for net in nets:
        for lid in sorted(copper_ids):
            for ri, tr in enumerate(board.traces.get((net, lid), ())):
                if isolated and (net, lid, ri) not in selected_runs:
                    continue
                r = _run_from_trace(tr, ri, track_origin or split_all or bool(split_segments))
                if r is not None:
                    if split_all:
                        r.splits.update(r.boundaries)
                    elif split_segments:
                        for i in range(len(r.boundaries) - 1):
                            if (net, lid, ri, i) in split_segments:
                                r.splits.update(r.boundaries[i:i + 2])
                    runs.append(r)
    by_net_layer: dict[tuple[str, int], list[_Run]] = defaultdict(list)
    for r in runs:
        by_net_layer[(r.net, r.layer_id)].append(r)

    # --- coupled stretches -----------------------------------------------------
    def locate(net: str, layer: int, p0, p1) -> tuple[_Run, float, float] | None:
        best = None
        for r in by_net_layer.get((net, layer), ()):
            s0, d0 = r.project(*p0)
            s1, d1 = r.project(*p1)
            if d0 < 0.02 and d1 < 0.02 and (best is None or d0 + d1 < best[3]):
                best = (r, s0, s1, d0 + d1)
        return None if best is None else best[:3]

    def overlaps(r: _Run, a: float, b: float) -> bool:
        lo, hi = min(a, b), max(a, b)
        return any(lo < y - 1e-4 and hi > x + 1e-4 for x, y in r.coupled)

    pending: list[tuple] = []
    beside: list[Beside] = []
    if mutual:
        number = {id(r): i for i, r in enumerate(runs)}
        for s in (*stretches, *agg_stretches):
            if s.agg_net not in nets or s.vic_net not in nets:
                continue
            aa = locate(s.agg_net, s.agg_layer, s.a0, s.a1)
            va = locate(s.vic_net, s.vic_layer, s.v0, s.v1)
            if aa is None or va is None:
                g.skipped_stretches += 1
                continue
            for r, x0, x1 in (aa, va):
                r.coupled.append((min(x0, x1), max(x0, x1)))
            beside.append(Beside(number[id(aa[0])], *aa[1:], number[id(va[0])], *va[1:],
                                 s.k_l, s.k_c, s.spacing_mm))
        stretches = agg_stretches = ()
    for s in sorted(stretches, key=lambda s: -(s.k_l + s.k_c) * s.length_mm):
        if s.agg_net not in nets or s.vic_net not in nets:
            continue
        va = locate(s.vic_net, s.vic_layer, s.v0, s.v1)
        aa = locate(s.agg_net, s.agg_layer, s.a0, s.a1)
        if va is None or aa is None:
            g.skipped_stretches += 1
            continue
        vr, v0, v1 = va
        ar, a0, a1 = aa
        # In a bundle several aggressors may share the victim's stretch, but
        # not one aggressor run twice over the same stretch.
        lo, hi = min(v0, v1), max(v0, v1)
        same_agg_here = any(
            e[1] is vr and e[4] is ar and lo < max(e[2], e[3]) - 1e-4
            and hi > min(e[2], e[3]) + 1e-4 for e in pending)
        vic_taken = overlaps(vr, v0, v1) and (not bundle or same_agg_here)
        if abs(v1 - v0) < MIN_PIECE_MM or vic_taken or overlaps(ar, a0, a1) or (vr is ar):
            g.skipped_stretches += 1
            continue
        vr.coupled.append((min(v0, v1), max(v0, v1)))
        ar.coupled.append((min(a0, a1), max(a0, a1)))
        vr.splits.update((v0, v1))
        ar.splits.update((a0, a1))
        pending.append((s, vr, v0, v1, ar, a0, a1))
    # Aggressor-to-aggressor stretches: a lookup for the bundles, and a
    # coupled pair of their own where they are clear of the victim's.
    agg_k: dict[tuple[int, int], list[tuple[float, float, float, float]]] = defaultdict(list)
    for s in sorted(agg_stretches, key=lambda s: -(s.k_l + s.k_c) * s.length_mm):
        if s.agg_net not in nets or s.vic_net not in nets:
            continue
        p1 = locate(s.agg_net, s.agg_layer, s.a0, s.a1)
        p2 = locate(s.vic_net, s.vic_layer, s.v0, s.v1)
        if p1 is None or p2 is None or p1[0] is p2[0]:
            continue
        r1, s10, s11 = p1
        r2, s20, s21 = p2
        for ra, rb, x0, x1 in ((r1, r2, s10, s11), (r2, r1, s20, s21)):
            agg_k[(id(ra), id(rb))].append((min(x0, x1), max(x0, x1), s.k_l, s.k_c))
        if not bundle or abs(s21 - s20) < MIN_PIECE_MM or overlaps(r1, s10, s11) \
                or overlaps(r2, s20, s21):
            continue
        r1.coupled.append((min(s10, s11), max(s10, s11)))
        r2.coupled.append((min(s20, s21), max(s20, s21)))
        r1.splits.update((s10, s11))
        r2.splits.update((s20, s21))
        pending.append((s, r2, s20, s21, r1, s10, s11))
    if g.skipped_stretches:
        g.notes.append(f"{g.skipped_stretches} coupled stretch(es) overlapped a stronger one "
                       "or could not be placed on the routing, and were left out.")

    # --- junctions: run ends, T-junctions, pads, vias ---------------------------------
    pad_of = {} if isolated else _pad_lookup(board)
    comp_pins = []
    for c in (() if isolated else board.components):
        if not c.fitted:
            continue
        for p in c.pins:
            if p.net in nets:
                comp_pins.append((c.designator, p))
    vias = [v for v in board.extract.vias
            if v.net_index >= 0 and board.net_name(v.net_index) in nets]

    end_label: dict[tuple[int, int], str] = {}
    for ri, r in enumerate(runs):
        for e, s in ((0, 0.0), (1, r.length)):
            x, y = r.point_at(s)
            lab = _node(r.net, r.layer_id, x, y)
            end_label[(ri, e)] = lab
            g.node_xy[lab] = (x, y, r.layer_id)
    # Ends that meet.
    for (net, lid) in list(by_net_layer):
        idx = [i for i, r in enumerate(runs) if r.net == net and r.layer_id == lid]
        ends = [(i, e, *runs[i].point_at(0.0 if e == 0 else runs[i].length))
                for i in idx for e in (0, 1)]
        for k in range(len(ends)):
            for m in range(k + 1, len(ends)):
                if math.hypot(ends[k][2] - ends[m][2], ends[k][3] - ends[m][3]) <= JOIN_MM:
                    uf.union(end_label[ends[k][:2]], end_label[ends[m][:2]])
        # T-junctions: an end landing on another run's interior.
        for i, e, x, y in ends:
            for j in idx:
                if j == i:
                    continue
                s, d = runs[j].project(x, y)
                if d <= runs[j].width_at(s) / 2 + 1e-3 and 1e-3 < s < runs[j].length - 1e-3:
                    runs[j].splits.add(s)
                    lab = _node(runs[j].net, lid, *runs[j].point_at(s))
                    g.node_xy[lab] = (*runs[j].point_at(s), lid)
                    uf.union(lab, end_label[(i, e)])
    # Pins.
    for des, p in comp_pins:
        pin_lab = f"{des}.{p.designator}"
        g.pins[(des, p.designator)] = pin_lab
        g.pin_nets[(des, p.designator)] = p.net
        g.node_xy[pin_lab] = (p.center.x, p.center.y, p.layer_id)
        uf.find(pin_lab)
        pad = pad_of.get((des, p.designator))
        joined = False
        for ri, r in enumerate(runs):
            if r.net != p.net or not _layer_matches(p.layer_id, r.layer_id):
                continue
            for e, s in ((0, 0.0), (1, r.length)):
                x, y = r.point_at(s)
                if _inside_pad(pad, x, y, r.width_at(s) / 2) or math.hypot(
                        x - p.center.x, y - p.center.y) <= JOIN_MM:
                    uf.union(pin_lab, end_label[(ri, e)])
                    joined = True
            if not joined:
                s, d = r.project(p.center.x, p.center.y)
                if d <= r.width_at(s) / 2 + 1e-3:
                    r.splits.add(s)
                    lab = _node(r.net, r.layer_id, *r.point_at(s))
                    g.node_xy[lab] = (*r.point_at(s), r.layer_id)
                    uf.union(pin_lab, lab)
                    joined = True
    # Vias.
    dk_default = via_dk or _mean_dk(st)
    z_of = {c.layer_id: c.z_top_mm + c.thickness_mm / 2 for c in st.copper}
    cu_index = _copper_index(board) if measure_vias and vias else None
    ret_vias = _return_vias(board, set(nets)) if measure_vias and vias else None
    for vi, v in enumerate(vias):
        net = board.net_name(v.net_index)
        span = sorted((lid for lid in z_of if _between(lid, v, z_of)), key=lambda k: z_of[k])
        used: dict[int, str] = {}
        arrive: dict[int, list[float]] = defaultdict(list)   # widths of the traces there
        for ri, r in enumerate(runs):
            if r.net != net or r.layer_id not in span:
                continue
            reach = v.diameter_mm / 2
            for e, s in ((0, 0.0), (1, r.length)):
                x, y = r.point_at(s)
                if math.hypot(x - v.center.x, y - v.center.y) <= reach + r.width_at(s) / 2:
                    lab = used.setdefault(r.layer_id, f"{net}|via{vi}|{r.layer_id}")
                    uf.union(lab, end_label[(ri, e)])
                    arrive[r.layer_id].append(r.width_at(s))
            if r.layer_id not in used:
                s, d = r.project(v.center.x, v.center.y)
                if d <= reach and 1e-3 < s < r.length - 1e-3:
                    r.splits.add(s)
                    lab = used.setdefault(r.layer_id, f"{net}|via{vi}|{r.layer_id}")
                    seg_lab = _node(r.net, r.layer_id, *r.point_at(s))
                    g.node_xy[seg_lab] = (*r.point_at(s), r.layer_id)
                    uf.union(lab, seg_lab)
                    arrive[r.layer_id] += [r.width_at(s)] * 2
        for des, p in comp_pins:
            if p.net == net and p.layer_id in span and math.hypot(
                    p.center.x - v.center.x, p.center.y - v.center.y) <= v.diameter_mm / 2:
                lab = used.setdefault(p.layer_id, f"{net}|via{vi}|{p.layer_id}")
                uf.union(lab, g.pins[(des, p.designator)])
        if not used or not span:
            continue
        used_ids = [lid for lid in span if lid in used]
        antipad, ap_source, ret_mm = via_antipad(board, v, net, span, cu_index, ret_vias)
        z0 = barrel_z0(v.hole_diameter_mm, antipad, dk_default)
        # The barrel's ends: its span, less what back-drilling removes.
        z_first, z_last = z_of[used_ids[0]], z_of[used_ids[-1]]
        ends = [z_of[span[0]], z_of[span[-1]]]
        full_stub = max(z_first - ends[0], ends[1] - z_last)
        cut = ["", ""]
        for side, lid, sign in ((0, getattr(v, "backdrill_top_layer", None), 1.0),
                                (1, getattr(v, "backdrill_bottom_layer", None), -1.0)):
            if lid is None or lid not in span:
                continue
            edge = z_first if side == 0 else z_last
            if sign * (edge - z_of[lid]) <= 1e-9:
                g.notes.append(f"{net}: the via at ({v.center.x:.2f}, {v.center.y:.2f}) is "
                               "back-drilled through a layer the net uses there; that "
                               "back-drill is ignored.")
            elif sign * (z_of[lid] - ends[side]) > 1e-9:
                ends[side], cut[side] = z_of[lid], BACKDRILL_FILE
        if vo.backdrilled(net):
            if z_first - ends[0] > vo.backdrill_stub_mm + 1e-9:
                ends[0], cut[0] = z_first - vo.backdrill_stub_mm, BACKDRILL_SETTING
            if ends[1] - z_last > vo.backdrill_stub_mm + 1e-9:
                ends[1], cut[1] = z_last + vo.backdrill_stub_mm, BACKDRILL_SETTING
        # Pads: on the layers the barrel still reaches, where the design has one.
        pad_pf: dict[int, float] = {}
        by_fields = vo.fields and cu_index is not None
        if vo.pads and not by_fields and cu_index is not None:
            pad_pf = _via_pad_caps(board, v, net, span, used, ends, cut, z_of, dk_default,
                                   cu_index, vo.unused_pads)
        # Barrel from end to end; the used layers and the pads split it.
        stops: list[tuple[float, str, int]] = []
        for side in (0, 1):
            if cut[side] and abs(ends[side] - (z_first, z_last)[side]) > 1e-9:
                near = min(span, key=lambda k, z=ends[side]: abs(z_of[k] - z))
                stops.append((ends[side], f"{net}|via{vi}|cut{side}", near))
        for lid in span:
            z = z_of[lid]
            if z < ends[0] - 1e-9 or z > ends[1] + 1e-9:
                continue
            if lid not in used and any(cut[side] and abs(z - ends[side]) <= 1e-9
                                       for side in (0, 1)):
                continue                                   # drilled away
            if lid in used or lid in pad_pf or lid in (span[0], span[-1]):
                stops.append((z, used.get(lid, f"{net}|via{vi}|{lid}"), lid))
        stops.sort(key=lambda t: t[0])
        for _z, lab, lid in stops:
            g.node_xy[lab] = (v.center.x, v.center.y, lid)
        parts = None
        if by_fields and len(stops) > 1:
            from fysa.solver2d.board_xsec import trace_impedance
            over = {lid: (len(arrive[lid]), sum(
                trace_impedance(st, lid, round(w, 4)).c_pf_per_mm for w in arrive[lid])
                / max(len(arrive[lid]), 1)) for lid in used}
            has = [lid for lid in span if _has_pad(v, lid, span, used, ends, cut, z_of[lid],
                                                   vo.unused_pads)]
            try:
                parts = _via_parts(board, v, net, vias, cu_index, dk_default, z_of, ends, has,
                                   over, stops)
            except Exception:  # noqa: BLE001 - such a via stays a coaxial line
                log.exception("Via field solve failed at (%.2f, %.2f)", v.center.x, v.center.y)
        # (from, to, length, stub) of each piece, and its share of the pads.
        pieces: list[tuple[str, str, float, bool]] = [
            (la, lb, zb - za, zb <= z_first + 1e-9 or za >= z_last - 1e-9)
            for (za, la, _a), (zb, lb, _b) in zip(stops, stops[1:], strict=False)]
        ends_on = [(a[2], b[2]) for a, b in zip(stops, stops[1:], strict=False)]
        share = [0.0] * len(pieces)
        for z, lab, lid in stops:
            c_pf = pad_pf.get(lid, 0.0) if abs(z - z_of[lid]) <= 1e-9 else 0.0
            if c_pf <= 0:
                continue
            g.pad_caps.append(PadCap(lab, net, lid, c_pf, vi))
            # Its share goes to the pieces that carry the signal past it,
            # else (on a stub) to the stub's.
            touch = [i for i, p in enumerate(pieces) if lab in (p[0], p[1])]
            carry = [i for i in touch if not pieces[i][3]] or touch
            for i in carry:
                share[i] += c_pf / len(carry)
        for i, ((la, lb, ln, stub), c_pf, lids) in enumerate(
                zip(pieces, share, ends_on, strict=True)):
            piece = BarrelPiece(la, lb, net, ln, z0, dk_default, stub, vi, v.hole_diameter_mm,
                                antipad, c_pf, lids, v.center.x, v.center.y, ap_source)
            if parts is not None and ln > 0:
                l_h, c_f = sum(q.l_h for q in parts[i]), sum(q.c_f for q in parts[i])
                piece = replace(piece, z0=math.sqrt(l_h / c_f), parts=tuple(parts[i]),
                                dk=l_h * c_f * (C0 / (ln * 1e-3)) ** 2)
            g.barrels.append(piece)
        # Each stub's first resonance, with the pads on it.
        f_res = None
        for side, outward in enumerate(([t for t in reversed(stops) if t[0] <= z_first + 1e-9],
                                        [t for t in stops if t[0] >= z_last - 1e-9])):
            secs = [(abs(b[0] - a[0]) * 1e-3 * math.sqrt(dk_default) / C0, z0,
                     (pad_pf.get(b[2], 0.0) if abs(b[0] - z_of[b[2]]) <= 1e-9 else 0.0))
                    for a, b in zip(outward, outward[1:], strict=False)]
            if parts is not None:
                k = next(i for i, x in enumerate(stops) if outward and x is outward[0])
                chain = ([q for p in reversed(parts[:k]) for q in reversed(p)] if side == 0
                         else [q for p in parts[k:] for q in p])
                secs = []
                for q in chain:
                    if not q.lump:
                        secs.append((math.sqrt(q.l_h * q.c_f), math.sqrt(q.l_h / q.c_f), 0.0))
                    elif secs:
                        secs[-1] = (*secs[-1][:2], secs[-1][2] + q.c_f * 1e12)
            f = stub_resonance_hz(secs)
            if f is not None and (f_res is None or f < f_res):
                f_res = f
        through = [p for p in g.barrels[-len(pieces):] if not p.stub] if pieces else []
        l_h = sum(p.z0 * p.barrel_delay_s for p in through)
        c_f = sum(p.barrel_delay_s / p.z0 + p.pad_c_pf * 1e-12 for p in through)
        if parts is not None:
            z0 = math.sqrt(l_h / c_f) if c_f > 0 and l_h > 0 else (
                g.barrels[-1].z0 if pieces else z0)
        g.vias.append({"index": vi, "net": net, "x": v.center.x, "y": v.center.y,
                       "layers": used_ids, "span": (span[0], span[-1]),
                       "stub_mm": max(z_first - ends[0], ends[1] - z_last), "z0": z0,
                       "dk": dk_default,
                       "drill_mm": v.hole_diameter_mm, "antipad_mm": antipad,
                       "antipad_source": ap_source, "return_via_mm": ret_mm,
                       "stub_full_mm": full_stub, "backdrill": (cut[0], cut[1]),
                       "stub_res_hz": f_res, "fields": parts is not None,
                       # For the 3D solve (fysa.solver3d): the raw via, the node of
                       # each used layer and the layers the barrel still reaches.
                       "raw": v, "nodes": dict(used), "unused_pads": vo.unused_pads,
                       "kept_layers": tuple(lid for lid in span if ends[0] - 1e-9 <= z_of[lid]
                                            <= ends[1] + 1e-9),
                       "pads": sorted(pad_pf.items()), "pad_c_pf": sum(pad_pf.values()),
                       "z0_pads": math.sqrt(l_h / c_f) if c_f > 0 and l_h > 0 else z0})

    # --- pieces ---------------------------------------------------------------------
    def node_at(r: _Run, s: float) -> str:
        if s <= 1e-6:
            return _node(r.net, r.layer_id, *r.point_at(0.0))
        if s >= r.length - 1e-6:
            return _node(r.net, r.layer_id, *r.point_at(r.length))
        x, y = r.point_at(s)
        lab = _node(r.net, r.layer_id, x, y)
        g.node_xy.setdefault(lab, (x, y, r.layer_id))
        return lab

    if pads:
        _add_pads(board, g, by_net_layer, node_at)
    if gaps:
        _add_gaps(board, g, runs, cap_esr_ohm, cap_esl_h)
    if sides and _copper_index(board) is not None:
        _add_sides(board, runs, _reference_nets(board, set(nets)))

    def gap_at(r: _Run, s: float) -> float | None:
        return next((x for x in r.gaps if abs(x - s) <= 2 * MIN_PIECE_MM), None)

    def end_at(r: _Run, s: float, other: float) -> str:
        """The node at *s* of the piece from *s* to *other*: past a plane gap
        there, its far side."""
        x = gap_at(r, s)
        if x is None:
            return node_at(r, s)
        return node_at(r, x) + ("|gap" if other > s else "")

    for r in runs:
        for s, (gap, model) in sorted(r.gaps.items()):
            na = node_at(r, s)
            g.node_xy.setdefault(na + "|gap", (*r.point_at(s), r.layer_id))
            g.gaps.append(GapPiece(na, na + "|gap", r.net, r.layer_id, *r.point_at(s),
                                   r.width_at(s), gap, model))

    # Coupled sections, sliced along each victim run where any member run is
    # split or a stretch starts or ends: one aggressor beside the victim is a
    # coupled pair, several are a bundle.
    by_vrun: dict[int, list[tuple]] = defaultdict(list)
    for e in pending:
        by_vrun[id(e[1])].append(e)

    def to_a(e, x: float) -> float:
        _s, _vr, v0, v1, _ar, a0, a1 = e
        return a0 + (x - v0) / (v1 - v0) * (a1 - a0)

    def k_between(ea, eb, x: float) -> tuple[float, float]:
        """Coupling of two aggressors where the victim is at *x*."""
        xa = to_a(ea, x)
        for lo, hi, kl, kc in agg_k.get((id(ea[4]), id(eb[4])), ()):
            if lo - 1e-6 <= xa <= hi + 1e-6:
                return kl, kc
        return 0.0, 0.0

    if mutual:
        groups, left_out = line_groups(beside, {
            i: [0.0, *(x for x in r.splits if 0 < x < r.length), r.length]
            for i, r in enumerate(runs)})
        # What is not in a group after all is a line of its own.
        for r in runs:
            r.coupled.clear()
        _add_groups(g, runs, groups, mutual, end_at)
        lost: dict[str, float] = defaultdict(float)
        for (i, j), mm in left_out.items():
            lost[" / ".join(sorted((runs[i].net, runs[j].net)))] += mm
        most = list(lost.items())          # the strongest first
        if most:
            g.notes.append(f"More than {MAX_LINES} lines run together. The strongest coupling is "
                           "kept, and this is left out: " + ", ".join(
                               f"{k} ({mm:.3g} mm)" for k, mm in most[:6])
                           + (f" and {len(most) - 6} more pairs" if len(most) > 6 else "") + ".")
    for group in by_vrun.values():
        vr = group[0][1]
        vcuts: set[float] = set()
        for e in group:
            _s, _vr, v0, v1, ar, a0, a1 = e
            lo, hi = min(v0, v1), max(v0, v1)
            vcuts.update((lo, hi))
            vcuts.update(x for x in vr.splits if lo < x < hi)
            for x in ar.splits:
                u = (x - a0) / (a1 - a0)
                if 1e-6 < u < 1 - 1e-6:
                    vcuts.add(v0 + u * (v1 - v0))
        # Cuts that all but coincide (a slot both traces cross) are one.
        cl: list[float] = []
        for x in sorted(vcuts):
            if not cl or x - cl[-1] >= MIN_PIECE_MM:
                cl.append(x)
            elif x == max(vcuts) and len(cl) > 1:
                cl[-1] = x
        for xa, xb in zip(cl, cl[1:], strict=False):
            if xb - xa < MIN_PIECE_MM:
                continue
            mid = (xa + xb) / 2
            members = [e for e in group if min(e[2], e[3]) - 1e-9 <= mid <= max(e[2], e[3]) + 1e-9]
            if not members:
                continue
            vr.splits.update((xa, xb))
            for e in members:
                e[4].splits.update((to_a(e, xa), to_a(e, xb)))
            length = xb - xa
            if len(members) == 1:
                e = members[0]
                st_, _vr, _v0, _v1, ar, _a0, _a1 = e
                sa_a, sa_b = to_a(e, xa), to_a(e, xb)
                g.coupled.append(CoupledPiece(
                    near=(end_at(ar, sa_a, sa_b), end_at(vr, xa, xb)),
                    far=(end_at(ar, sa_b, sa_a), end_at(vr, xb, xa)),
                    nets=(ar.net, vr.net), layers=(ar.layer_id, vr.layer_id),
                    widths_mm=(ar.width_at((sa_a + sa_b) / 2), vr.width_at(mid)),
                    length_mm=length, k_l=st_.k_l, k_c=st_.k_c,
                    segments=ar.source_segments(sa_a, sa_b) + vr.source_segments(xa, xb),
                    spacing_mm=st_.spacing_mm,
                    spans=ar.spans(sa_a, sa_b) + vr.spans(xa, xb)))
                continue
            n = len(members) + 1
            kl = np.eye(n)
            kc = np.eye(n)
            for i, e in enumerate(members):
                kl[i, -1] = kl[-1, i] = e[0].k_l
                kc[i, -1] = kc[-1, i] = e[0].k_c
                for j in range(i + 1, len(members)):
                    kl[i, j], kc[i, j] = k_between(e, members[j], mid)
                    kl[j, i], kc[j, i] = kl[i, j], kc[i, j]
            near = [end_at(e[4], to_a(e, xa), to_a(e, xb)) for e in members] + [
                end_at(vr, xa, xb)]
            far = [end_at(e[4], to_a(e, xb), to_a(e, xa)) for e in members] + [
                end_at(vr, xb, xa)]
            widths = tuple([e[4].width_at(to_a(e, mid)) for e in members] + [vr.width_at(mid)])
            order: tuple[int, ...] = ()
            spacings: tuple[float, ...] = ()
            if vr.boundaries and all(e[4].layer_id == vr.layer_id for e in members):
                # Sort by signed offset across the reference conductor, keeping
                # the electrical conductor order used by the matrices unchanged.
                direction = np.subtract(vr.point_at(xb), vr.point_at(xa))
                norm = math.hypot(*direction)
                if norm > 0:
                    normal = np.array([-direction[1], direction[0]]) / norm
                    offsets = [float(np.subtract(e[4].point_at(to_a(e, mid)),
                                                 vr.point_at(mid)) @ normal)
                               for e in members] + [0.0]
                    order = tuple(sorted(range(n), key=offsets.__getitem__))
                    spacings = tuple(offsets[j] - offsets[i] - (widths[i] + widths[j]) / 2
                                     for i, j in zip(order[:-1], order[1:], strict=True))
            g.bundles.append(BundlePiece(
                near=tuple(near), far=tuple(far),
                nets=tuple([e[4].net for e in members] + [vr.net]),
                layers=tuple([e[4].layer_id for e in members] + [vr.layer_id]),
                widths_mm=widths, order=order, spacings_mm=spacings,
                segments=tuple(ref for e in members for ref in
                               e[4].source_segments(to_a(e, xa), to_a(e, xb)))
                         + vr.source_segments(xa, xb),
                spans=tuple(span for e in members for span in
                            e[4].spans(to_a(e, xa), to_a(e, xb))) + vr.spans(xa, xb),
                length_mm=length,
                k_l=tuple(tuple(float(x) for x in row) for row in kl),
                k_c=tuple(tuple(float(x) for x in row) for row in kc)))

    for r in runs:
        # Width changes split too.
        for i in range(1, len(r.widths)):
            if abs(r.widths[i] - r.widths[i - 1]) > 1e-4:
                r.splits.add(float(r.cum[i]))
        cuts = sorted({0.0, r.length, *(x for x in r.splits if 0 < x < r.length)})
        for sa, sb in zip(cuts, cuts[1:], strict=False):
            mid = (sa + sb) / 2
            if any(lo - 1e-6 <= mid <= hi + 1e-6 for lo, hi in r.coupled):
                continue
            na, nb = end_at(r, sa, sb), end_at(r, sb, sa)
            if sb - sa < MIN_PIECE_MM:
                uf.union(na, nb)
                continue
            own = r.width_at(mid)
            _lo, _hi, width, pad = next((p for p in r.pads if p[0] <= mid <= p[1]),
                                        (0.0, 0.0, own, ""))
            g.lines.append(LinePiece(na, nb, r.net, r.layer_id, width, sb - sa,
                                     r.slice(sa, sb), pad, own, r.source_segments(sa, sb),
                                     r.spans(sa, sb),
                                     None if pad else next(
                                         (q[2] for q in r.sides if q[0] <= mid <= q[1]), None)))

    # --- unreached pins: join to the nearest node -------------------------------------
    for key, pin_lab in (g.pins.items() if join_unrouted else ()):
        root = uf.find(pin_lab)
        attached = any(uf.find(x) == root for x in g.node_xy if x != pin_lab and "|" in x)
        if attached:
            continue
        net = g.pin_nets[key]
        if any(r.net == net for r in runs):
            g.notes.append(f"{pin_lab} ({net}): no routed track reaches it; joined to the "
                           "nearest point of the net.")
        px, py, _ = g.node_xy[pin_lab]
        cands = [(math.hypot(x - px, y - py), lab) for lab, (x, y, _l) in g.node_xy.items()
                 if "|" in lab and lab.startswith(net + "|")]
        if cands:
            uf.union(pin_lab, min(cands)[1])
        else:
            others = [lab for k, lab in g.pins.items() if g.pin_nets[k] == net and lab != pin_lab]
            if others:
                uf.union(pin_lab, others[0])

    # --- canonical names ------------------------------------------------------------
    def c(lab: str) -> str:
        return uf.find(lab)
    g.lines = [replace(p, a=c(p.a), b=c(p.b)) for p in g.lines if c(p.a) != c(p.b)]
    g.pad_stubs = [replace(p, a=c(p.a)) for p in g.pad_stubs]
    g.gaps = [replace(p, a=c(p.a), b=c(p.b)) for p in g.gaps if c(p.a) != c(p.b)]
    g.coupled = [replace(p, near=(c(p.near[0]), c(p.near[1])),
                         far=(c(p.far[0]), c(p.far[1])))
                 for p in g.coupled]
    g.bundles = [replace(p, near=tuple(c(x) for x in p.near), far=tuple(c(x) for x in p.far))
                 for p in g.bundles]
    g.barrels = [replace(p, a=c(p.a), b=c(p.b)) for p in g.barrels if c(p.a) != c(p.b)]
    g.pad_caps = [replace(p, node=c(p.node)) for p in g.pad_caps]
    for rec in g.vias:
        rec["nodes"] = {lid: c(lab) for lid, lab in rec["nodes"].items()}
    g.pins = {k: c(v) for k, v in g.pins.items()}
    xy: dict[str, tuple[float, float, int]] = {}
    for lab, v in g.node_xy.items():
        xy.setdefault(c(lab), v)
    g.node_xy = xy
    return g


def stub_resonance_hz(sections: Sequence[tuple[float, float, float]]) -> float | None:
    """The first series resonance (Hz) of an open stub: where its input
    impedance is zero and it shorts the line it hangs from. *sections* run
    from the junction outwards, each ``(delay s, Z0 ohm, capacitance pF at
    its far end)``; ``None`` with no length.

    One section with no capacitance is the quarter-wave stub, f = 1 / (4
    delay) = c / (4 L sqrt(Dk)). A capacitance C on the open end lowers it
    to the first root of ``cot(2 pi f delay) = 2 pi f C Z0`` (the input
    admittance of a line, e.g. D. M. Pozar, *Microwave Engineering*, 4th
    ed., Wiley 2012, the transmission line impedance equation, eq. 2.44 -
    the number is from memory - with a capacitor as the load). The general
    case is that formula applied section by section, from the open end in:
    the susceptance is kept as a ratio N / D, and the resonance is the
    first zero of D at the junction."""
    secs = [x for x in sections if x[0] > 0]
    if not secs:
        return None

    def denom(f: float) -> float:
        w = 2.0 * math.pi * f
        n, d = 0.0, 1.0
        for delay, z0, c_pf in reversed(secs):
            n += w * c_pf * 1e-12 * d                     # the pad on the far end
            y0, th = 1.0 / z0, w * delay
            n, d = y0 * (n * math.cos(th) + y0 * d * math.sin(th)), \
                y0 * d * math.cos(th) - n * math.sin(th)
        return d

    f_hi = 1.0 / (4.0 * sum(x[0] for x in secs))          # no capacitance: the upper bound
    if denom(f_hi) > 0:                                   # only rounding can do this
        return f_hi
    from scipy.optimize import brentq
    lo, steps = 0.0, 400
    for i in range(1, steps + 1):
        f = f_hi * i / steps
        if denom(f) <= 0:
            return float(brentq(denom, lo, f))
        lo = f
    return f_hi


def _via_pad_caps(board, v, net: str, span: Sequence[int], used: dict[int, str],
                  ends: Sequence[float], cut: Sequence[str], z_of: dict[int, float],
                  dk: float, index: _CopperIndex, unused_pads: bool) -> dict[int, float]:
    """``{layer id: pF}`` of the pads of via *v* (see the module docstring
    and :mod:`fysa.sim.viapad`)."""
    from fysa.sim.viapad import PLANE_REACH_MM, PadGeometry, pad_capacitance_pf
    st = board.stackup
    order = sorted(z_of, key=lambda k: z_of[k])
    thick = {c.layer_id: c.thickness_mm for c in st.copper}
    refs = _reference_nets(board, {net})
    x, y = v.center.x, v.center.y
    a = v.hole_diameter_mm / 2
    clear = {lid: index.clearance(lid, x, y, refs, ANTIPAD_SEARCH_MM) for lid in order}
    face_top = z_of[order[0]] + thick[order[0]] / 2      # the dielectric's two faces
    face_bot = z_of[order[-1]] - thick[order[-1]] / 2
    gone = set(getattr(v, "unconnected_layer_ids", ()) or ())

    def plane(lid: int, step: int) -> tuple[float, float] | None:
        i = order.index(lid) + step
        while 0 <= i < len(order):
            other = order[i]
            dz = abs(z_of[other] - z_of[lid])
            if dz > PLANE_REACH_MM:
                return None
            c = clear[other]
            through = ends[0] - 1e-9 <= z_of[other] <= ends[1] + 1e-9
            # Reference copper touching the barrel where it passes is not a plane.
            if c is not None and not (through and c <= a + 0.02):
                return max(dz - thick[other] / 2, 0.0), 2.0 * c
            i += step
        return None

    out: dict[int, float] = {}
    for lid in span:
        z = z_of[lid]
        if z < ends[0] - 1e-9 or z > ends[1] + 1e-9:
            continue
        if lid not in used:
            if any(cut[side] and abs(z - ends[side]) <= 1e-9 for side in (0, 1)):
                continue                                   # drilled away
            if lid in gone or (not unused_pads and lid not in (span[0], span[-1])):
                continue
        c_own = clear[lid]
        geom = PadGeometry(
            drill_mm=v.hole_diameter_mm, pad_mm=v.diameter_mm, thickness_mm=thick[lid], dk=dk,
            barrel_up=z > ends[0] + 1e-9, barrel_down=z < ends[1] - 1e-9,
            plane_above=plane(lid, -1), plane_below=plane(lid, 1),
            coplanar_mm=2.0 * c_own if c_own is not None and c_own > v.diameter_mm / 2 else None,
            face_above_mm=z - face_top, face_below_mm=face_bot - z)
        try:
            c_pf = pad_capacitance_pf(geom)
        except Exception:  # noqa: BLE001 - a pad that cannot be solved adds nothing
            log.exception("Via pad solve failed for %s", geom)
            continue
        if c_pf > 0:
            out[lid] = c_pf
    return out


#: Copper round a via is a plane where it fills this much of a ring as wide as
#: its hole (and at least RING_MM).
PLANE_RING_SHARE = 0.5
RING_MM = 0.5


def _joining(board) -> list[tuple[str, float, float, float, float, float]]:
    """``(net, x, y, radius, from, to)`` of every ground and supply via and
    through-hole pad: what can join two planes. Cached."""
    out = board.__dict__.get("_plane_joins")
    if out is None:
        refs = _reference_nets(board, set())
        z_of = {c.layer_id: c.z_top_mm for c in board.stackup.copper}
        out = []
        for v in board.extract.vias:
            net = board.net_name(v.net_index) if v.net_index >= 0 else ""
            a, b = z_of.get(v.layer_start), z_of.get(v.layer_end)
            if net in refs and a is not None and b is not None and v.hole_diameter_mm > 0:
                out.append((net, v.center.x, v.center.y, v.hole_diameter_mm / 2,
                            min(a, b), max(a, b)))
        for p in board.extract.pads:
            net = board.net_name(p.net_index) if p.net_index >= 0 else ""
            if net in refs and p.hole_mm > 0:
                out.append((net, p.center.x, p.center.y, p.hole_mm / 2, -math.inf, math.inf))
        board.__dict__["_plane_joins"] = out
    return out


def _via_planes(v, net: str, board, index: _CopperIndex, order: Sequence[int],
                z_of: dict[int, float], ends: Sequence[float]
                ) -> list[tuple[int, float, str]]:
    """``(layer, hole radius, net)`` of the planes round via *v*, from the top."""
    import shapely
    refs = _reference_nets(board, {net})
    pt = shapely.Point(v.center.x, v.center.y)
    out = []
    for lid in order:
        found = index.nearest(lid, v.center.x, v.center.y, refs, ANTIPAD_SEARCH_MM)
        if found is None:
            continue
        hole, name = found
        # Copper that touches the barrel where it passes is no plane.
        if ends[0] - 1e-9 <= z_of[lid] <= ends[1] + 1e-9 \
                and hole <= v.hole_diameter_mm / 2 + 0.02:
            continue
        ring = pt.buffer(max(2.0 * hole, hole + RING_MM))
        if hole > 0:
            ring = ring.difference(pt.buffer(hole))
        if index.cover(lid, ring, refs) >= PLANE_RING_SHARE:
            out.append((lid, hole, name))
    return out


def _has_pad(v, lid: int, span: Sequence[int], used: Iterable[int], ends: Sequence[float],
             cut: Sequence[str], z: float, unused_pads: bool) -> bool:
    """Whether via *v* has a pad on layer *lid* once drilled and built."""
    if z < ends[0] - 1e-9 or z > ends[1] + 1e-9:
        return False
    if lid in used:
        return True
    if any(cut[side] and abs(z - ends[side]) <= 1e-9 for side in (0, 1)):
        return False                                       # drilled away
    return not (lid in set(getattr(v, "unconnected_layer_ids", ()) or ())
                or (not unused_pads and lid not in (span[0], span[-1])))


def _partner(board, net: str) -> str | None:
    """The other net of *net*'s differential pair."""
    from fysa.importers.netclasses import design_classes, pairs_by_name
    pairs = board.__dict__.get("_pair_partners")
    if pairs is None:
        try:
            found = list(design_classes(board).diff_pairs)
        except Exception:  # noqa: BLE001 - a design file that cannot be read has no list
            found = pairs_by_name(board.nets)
        pairs = {}
        for p in found:
            pairs[p.positive], pairs[p.negative] = p.negative, p.positive
        board.__dict__["_pair_partners"] = pairs
    return pairs.get(net)


def _via_parts(board, v, net: str, others: Sequence, index: _CopperIndex, dk: float,
               z_of: dict[int, float], ends: Sequence[float], pads: Sequence[int],
               over_pf: dict[int, tuple[int, float]], stops: Sequence[tuple[float, str, int]]
               ) -> list[list[Part]] | None:
    """The parts of each stretch between *stops* (:mod:`fysa.sim.viafields`);
    ``None`` with no plane round the via. *over_pf* has, for each layer a
    trace reaches the via on, how many do and their capacitance (pF/mm)."""
    from fysa.sim.viafields import RETURN_REACH_MM, RETURNS_MAX, TRACE_OVER
    order = sorted(z_of, key=lambda k: z_of[k])
    thick = {c.layer_id: c.thickness_mm for c in board.stackup.copper}
    planes = _via_planes(v, net, board, index, order, z_of, ends)
    if not planes or v.hole_diameter_mm <= 0:
        return None
    x, y, a, rp = v.center.x, v.center.y, v.hole_diameter_mm / 2, v.diameter_mm / 2
    z, q, on_pad = via_charges(ViaShape(
        v.hole_diameter_mm, v.diameter_mm, ends[0], ends[1],
        z_of[order[0]] + thick[order[0]] / 2, z_of[order[-1]] - thick[order[-1]] / 2,
        tuple((z_of[lid], thick[lid]) for lid in pads),
        tuple((z_of[lid], thick[lid], hole) for lid, hole, _n in planes), dk).rounded())
    lump = dict(zip(pads, on_pad, strict=True))
    short: dict[int, float] = {}                           # taken off the barrel instead
    for lid, (n, c_mm) in over_pf.items():
        hole = min(planes, key=lambda p: abs(z_of[p[0]] - z_of[lid]))[1]
        less = c_mm * n * (rp + TRACE_OVER * max(hole - rp, 0.0))
        take = min(less, lump.get(lid, 0.0))
        lump[lid] = lump.get(lid, 0.0) - take
        short[lid] = less - take
    level = [z_of[p[0]] for p in planes]

    def cavity(i: int, at: tuple[float, float, float]) -> Cavity:
        (la, _ha, na), (lb, _hb, nb) = planes[i], planes[i + 1]
        near = sorted((math.hypot(jx - x, jy - y), jx, jy, r)
                      for jn, jx, jy, r, lo, hi in _joining(board)
                      if jn == na == nb and lo <= z_top[la] + 1e-6 and hi >= z_top[lb] - 1e-6)
        ret = tuple((jx, jy, r) for d, jx, jy, r in near[:RETURNS_MAX]
                    if a + r < d <= RETURN_REACH_MM)
        return Cavity((la, lb), max(level[i + 1] - level[i] - (thick[la] + thick[lb]) / 2, 0.01),
                      dk, *at, ret)
    z_top = {c.layer_id: c.z_top_mm for c in board.stackup.copper}
    mates = [(o.center.x, o.center.y, o.hole_diameter_mm / 2) for o in others
             if o is not v and board.net_name(o.net_index) == _partner(board, net)
             and 0 < math.hypot(o.center.x - x, o.center.y - y) <= COUPLED_MM]
    mate = min(mates, key=lambda m: math.hypot(m[0] - x, m[1] - y), default=None)
    known: dict[int, tuple[Cavity, float]] = {}

    def series(za: float, zb: float) -> tuple[float, Cavity | None, float, float]:
        """Inductance, cavity and share of its height of ``za`` to ``zb``,
        which no plane comes between."""
        mid = (za + zb) / 2
        i = bisect_right(level, mid) - 1
        if 0 <= i < len(level) - 1:
            if i not in known:
                cav = cavity(i, (x, y, a))
                known[i] = cav, cavity_inductance_h(cav, cavity(i, mate) if mate else None)
            cav, l_h = known[i]
            h = level[i + 1] - level[i]
            lo, hi = (za - level[i]) / h, (zb - level[i]) / h
            return l_h * (hi - lo), cav, lo, hi
        far = level[0] - ends[0] if i < 0 else ends[1] - level[-1]
        return post_inductance_h(far, a) * (zb - za) / far, None, 0.0, 1.0

    breaks = sorted({*(s[0] for s in stops), *(p for p in level if ends[0] < p < ends[1]),
                     *(z_of[lid] for lid in pads)})
    charge = {}
    for k, (za, zb) in enumerate(zip(breaks, breaks[1:], strict=False)):
        on = ((z >= za) | (k == 0)) & ((z < zb) | (k == len(breaks) - 2))
        charge[(za, zb)] = float(q[on].sum())
    for lid, less in short.items():                        # from the stretches next to it
        beside = [k for k in charge if min(abs(k[0] - z_of[lid]), abs(k[1] - z_of[lid])) < 1e-9]
        for k in beside:
            charge[k] -= min(less / len(beside), 0.8 * charge[k])
    out: list[list[Part]] = []
    ends_of = [(s[0], t[0]) for s, t in zip(stops, stops[1:], strict=False)]
    # A stop's pad goes to the stretches that carry the signal past it.
    first = min((z_of[lid] for lid in over_pf), default=ends[0])
    last = max((z_of[lid] for lid in over_pf), default=ends[1])
    carries = [zb > first + 1e-9 and za < last - 1e-9 for za, zb in ends_of]
    for i, (z0, z1) in enumerate(ends_of):
        parts: list[Part] = []

        def pad_at(level_mm: float, i: int = i, parts: list[Part] = parts) -> None:
            c_pf = sum(c for lid, c in lump.items() if abs(z_of[lid] - level_mm) <= 1e-9)
            touch = [k for k, e in enumerate(ends_of) if e[0] - 1e-9 <= level_mm <= e[1] + 1e-9]
            touch = [k for k in touch if carries[k]] or touch
            if c_pf > 0 and i in touch:
                parts.append(Part(0.0, c_pf * 1e-12 / len(touch)))
        pad_at(z0)
        for za, zb in zip(breaks, breaks[1:], strict=False):
            if za < z0 - 1e-9 or zb > z1 + 1e-9 or zb - za < 1e-9:
                continue
            l_h, cav, lo, hi = series(za, zb)
            parts.append(Part(l_h, max(charge[(za, zb)], 1e-6) * 1e-12, cav, lo, hi))
            pad_at(zb)
        out.append(parts)
    return out


def _between(lid: int, v, z_of: dict[int, float]) -> bool:
    za, zb = z_of.get(v.layer_start), z_of.get(v.layer_end)
    if za is None or zb is None:
        return lid in (v.layer_start, v.layer_end)
    lo, hi = min(za, zb), max(za, zb)
    return lo - 1e-6 <= z_of[lid] <= hi + 1e-6


def _mean_dk(st) -> float:
    vals = [(c.below.thickness_mm, c.below.dk) for c in st.copper if c.below is not None]
    h = sum(t for t, _ in vals)
    return sum(t * d for t, d in vals) / h if h > 0 else 4.0
