"""A net's routed copper as a graph of line sections, for simulation.

Each routed run (:class:`fysa.traces.Trace`) becomes a chain of line
sections between **nodes**. Nodes are where something attaches: the run's
ends, a T-junction, a pad, a via, a change of width, and the ends of every
stretch coupled to another net. Runs that meet at a point share its node;
a run end inside a pad joins that pin; a run end on a via joins the via's
barrel at that layer.

**Vias** are modelled as their barrel: a short coaxial line from layer to
layer through the stackup, from the via's top layer to its bottom layer.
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
it used (``antipad_source``). This is a reduced model, not a 3D solution:
pads, the barrel's fringing at each plane and coupling to neighbouring
signal vias are not in it.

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

Where a pin has no routed copper reaching it (a pour connection, or an
unrouted net), it is joined to the net's nearest node with an ideal short
and a note says so.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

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

ANTIPAD_MEASURED = "measured"
ANTIPAD_RETURN_VIA = "return via"
ANTIPAD_ASSUMED = "assumed"

# Same fields as trace_props.SegRef, without bringing the trace properties
# module (which itself uses netgraph) into the simulator.
SegmentKey = tuple[str, int, int, int]
Span = tuple[str, int, float, float, float, float, float]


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
    """N lines side by side: the aggressors, then the victim (last).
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
    layers: tuple[int, int] = (0, 0)
    x: float = 0.0
    y: float = 0.0
    antipad_source: str = ""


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
            if d <= reach and (best is None or d < best):
                best = d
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
    inside the antipad (see the module docstring). Board mode and What-if's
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
    if unplaned:
        g.notes.append(f"No plane beside {', '.join(unplaned[:6])}"
                       + (f" and {len(unplaned) - 6} more" if len(unplaned) > 6 else "")
                       + ": taken at the trace's width, not as pads.")


def build_graph(board, nets: Iterable[str], stretches: Sequence = (), *,
                via_dk: float | None = None, agg_stretches: Sequence = (),
                bundle: bool = False, measure_vias: bool = True,
                pads: bool = False, track_origin: bool = False,
                split_segments: frozenset[SegmentKey] = frozenset(),
                split_all: bool = False, isolated: bool = False,
                join_unrouted: bool = True) -> NetGraph:
    """The graph of *nets* (their routed copper, pins and vias), with
    *stretches* (aggressor-victim coupled stretches between these nets)
    spliced in; with *bundle*, aggressors sharing the victim's stretch form
    multi-line sections, coupled to each other by *agg_stretches*. With
    *measure_vias* (and the board's copper attached) each via's antipad is
    read from the copper; otherwise it is assumed. What-if can retain the
    original tracks/arcs, splitting at the boundaries of selected ones
    before the coupled sections are spliced into the graph. For isolated
    copper, omit pins and unselected runs. Pin paths disable ideal shortcuts
    to unreached pins. With *pads*, the surface pads the trace runs into
    have their own width."""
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
        for ri, r in enumerate(runs):
            if r.net != net or r.layer_id not in span:
                continue
            reach = v.diameter_mm / 2
            for e, s in ((0, 0.0), (1, r.length)):
                x, y = r.point_at(s)
                if math.hypot(x - v.center.x, y - v.center.y) <= reach + r.width_at(s) / 2:
                    lab = used.setdefault(r.layer_id, f"{net}|via{vi}|{r.layer_id}")
                    uf.union(lab, end_label[(ri, e)])
            if r.layer_id not in used:
                s, d = r.project(v.center.x, v.center.y)
                if d <= reach and 1e-3 < s < r.length - 1e-3:
                    r.splits.add(s)
                    lab = used.setdefault(r.layer_id, f"{net}|via{vi}|{r.layer_id}")
                    seg_lab = _node(r.net, r.layer_id, *r.point_at(s))
                    g.node_xy[seg_lab] = (*r.point_at(s), r.layer_id)
                    uf.union(lab, seg_lab)
        for des, p in comp_pins:
            if p.net == net and p.layer_id in span and math.hypot(
                    p.center.x - v.center.x, p.center.y - v.center.y) <= v.diameter_mm / 2:
                lab = used.setdefault(p.layer_id, f"{net}|via{vi}|{p.layer_id}")
                uf.union(lab, g.pins[(des, p.designator)])
        if not used or not span:
            continue
        # Barrel from top to bottom of its span; the used layers split it.
        stops = [span[0], *[lid for lid in span if lid in used], span[-1]]
        stops = list(dict.fromkeys(stops))
        lab_of = {lid: used.get(lid, f"{net}|via{vi}|{lid}") for lid in stops}
        for lid in stops:
            g.node_xy[lab_of[lid]] = (v.center.x, v.center.y, lid)
        used_ids = [lid for lid in span if lid in used]
        antipad, ap_source, ret_mm = via_antipad(board, v, net, span, cu_index, ret_vias)
        z0 = barrel_z0(v.hole_diameter_mm, antipad, dk_default)
        for a, b in zip(stops, stops[1:], strict=False):
            ln = abs(z_of[b] - z_of[a])
            stub = (a not in used and z_of[a] < z_of[used_ids[0]]) or (
                b not in used and z_of[b] > z_of[used_ids[-1]])
            g.barrels.append(BarrelPiece(lab_of[a], lab_of[b], net, ln, z0,
                                         dk_default, stub, vi, v.hole_diameter_mm, antipad,
                                         (a, b), v.center.x, v.center.y, ap_source))
        top_stub = z_of[used_ids[0]] - z_of[span[0]]
        bot_stub = z_of[span[-1]] - z_of[used_ids[-1]]
        g.vias.append({"index": vi, "net": net, "x": v.center.x, "y": v.center.y,
                       "layers": used_ids, "span": (span[0], span[-1]),
                       "stub_mm": max(top_stub, bot_stub), "z0": z0, "dk": dk_default,
                       "drill_mm": v.hole_diameter_mm, "antipad_mm": antipad,
                       "antipad_source": ap_source, "return_via_mm": ret_mm})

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
        cl = sorted(vcuts)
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
                    near=(node_at(ar, sa_a), node_at(vr, xa)),
                    far=(node_at(ar, sa_b), node_at(vr, xb)),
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
            near = [node_at(e[4], to_a(e, xa)) for e in members] + [node_at(vr, xa)]
            far = [node_at(e[4], to_a(e, xb)) for e in members] + [node_at(vr, xb)]
            widths = tuple([e[4].width_at(to_a(e, mid)) for e in members] + [vr.width_at(mid)])
            order: tuple[int, ...] = ()
            gaps: tuple[float, ...] = ()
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
                    gaps = tuple(offsets[j] - offsets[i] - (widths[i] + widths[j]) / 2
                                 for i, j in zip(order[:-1], order[1:], strict=True))
            g.bundles.append(BundlePiece(
                near=tuple(near), far=tuple(far),
                nets=tuple([e[4].net for e in members] + [vr.net]),
                layers=tuple([e[4].layer_id for e in members] + [vr.layer_id]),
                widths_mm=widths, order=order, spacings_mm=gaps,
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
            na, nb = node_at(r, sa), node_at(r, sb)
            if sb - sa < MIN_PIECE_MM:
                uf.union(na, nb)
                continue
            own = r.width_at(mid)
            _lo, _hi, width, pad = next((p for p in r.pads if p[0] <= mid <= p[1]),
                                        (0.0, 0.0, own, ""))
            g.lines.append(LinePiece(na, nb, r.net, r.layer_id, width, sb - sa,
                                     r.slice(sa, sb), pad, own, r.source_segments(sa, sb),
                                     r.spans(sa, sb)))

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
    g.coupled = [replace(p, near=(c(p.near[0]), c(p.near[1])),
                         far=(c(p.far[0]), c(p.far[1])))
                 for p in g.coupled]
    g.bundles = [replace(p, near=tuple(c(x) for x in p.near), far=tuple(c(x) for x in p.far))
                 for p in g.bundles]
    g.barrels = [replace(p, a=c(p.a), b=c(p.b)) for p in g.barrels if c(p.a) != c(p.b)]
    g.pins = {k: c(v) for k, v in g.pins.items()}
    xy: dict[str, tuple[float, float, int]] = {}
    for lab, v in g.node_xy.items():
        xy.setdefault(c(lab), v)
    g.node_xy = xy
    return g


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
