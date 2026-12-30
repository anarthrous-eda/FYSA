"""Phase 1 return-path checks: where a signal's return current has no clean
path under it.

For every routed segment of the scanned signals:

* **Reference copper** is the ground and supply copper (pours and planes,
  from the board's real copper, :mod:`fysa.viewer.copper`) on the copper
  layers either side of the trace's layer. This replaces the "adjacent
  layers are solid planes" assumption of the impedance calculation where
  the board says otherwise.
* **Void** - a stretch of trace with no reference copper on either
  neighbouring layer (a gap in the pour, a slot, the board edge). Gaps
  shorter than :attr:`ReturnSettings.min_void_mm`, and anti-pad clearances
  near the trace's own vias, are not reported.
* **Split crossing** - the reference net under the trace changes from one
  net to another along it (crossing from a GND pour onto a supply pour),
  with no gap between them or one narrower than ``min_void_mm``.
* **Layer change** - at a via where the trace changes layer and its
  reference changes: when both references are the same net, a stitching
  via of that net linking the two reference layers is needed within
  :attr:`ReturnSettings.stitch_via_mm`; when they are different nets, a
  capacitor between the two nets within
  :attr:`ReturnSettings.stitch_cap_mm`.

**Plane gaps for the line model** (:func:`plane_gaps`): the same copper
read per reference layer along a whole routed run, giving each crossing of
a slot, void or split what :mod:`fysa.sim.planegap` needs: the opening's
shape from the copper polygons (closed, or open to beyond
:data:`GAP_WINDOW_MM`), how far it runs either side of the trace, the nets
either side, whether a solid plane lies beyond it, and the capacitors across
it. A void issue's text then carries the modelled value.

What it leaves out: how big a problem a layer change is (that needs the
return current's spread and the signal's edge rate - Phase 2), reference
planes further than one layer away, and coupling through the shared return.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.board import NET_SIGNAL, Board
from fysa.coupling import Seg
from fysa.sim import planegap, slotline
from fysa.sim.slotline import Side
from fysa.viewer.copper import BoardCopper
from fysa.viewer.fypa_copies.via_kinds import via_layer_span

VOID = "void"
SPLIT = "split crossing"
LAYER_CHANGE = "layer change"


@dataclass
class ReturnSettings:
    min_void_mm: float = 0.3
    via_clearance_mm: float = 0.6
    #: TI SPRAAR7 2.4 (200 mil), as Board check's S2.
    stitch_via_mm: float = 5.08
    stitch_cap_mm: float = 5.0


@dataclass
class ReturnIssue:
    kind: str
    net: str
    xnet: str
    layer_id: int
    x: float
    y: float
    length_mm: float
    detail: str
    path: list[tuple[float, float]] = field(default_factory=list)
    #: Layer changes: the reference ``(net, layer)`` the return leaves and
    #: the one it moves to (for the cavity model of the supply path).
    refs: tuple[tuple[str, int], tuple[str, int]] | None = None
    #: Voids and splits: the crossing's geometry (:class:`PlaneGap`), when
    #: it lies inside one straight segment.
    gap: PlaneGap | None = None


class RefCopper:
    """Ground / supply copper per layer, for point and line queries."""

    def __init__(self, board: Board, copper: BoardCopper | Mapping) -> None:
        self.by_layer: dict[int, list[tuple[str, BaseGeometry]]] = {}
        # *copper* may also be the bare shapes the board keeps (attach_copper).
        shapes = copper if isinstance(copper, Mapping) else copper.shapes
        for (lid, net), g in shapes.items():
            if net and board.net_role(net) != NET_SIGNAL:
                self.by_layer.setdefault(lid, []).append((net, g))
        for items in self.by_layer.values():
            shapely.prepare([g for _, g in items])
        self.trees = {lid: STRtree([g for _, g in items]) for lid, items in self.by_layer.items()}
        self.union = {lid: shapely.union_all([g for _, g in items])
                      for lid, items in self.by_layer.items()}

    def nets_along(self, lid: int, line: BaseGeometry) -> list[tuple[str, BaseGeometry]]:
        tree = self.trees.get(lid)
        if tree is None:
            return []
        items = self.by_layer[lid]
        out = []
        for i in tree.query(line):
            net, g = items[int(i)]
            # Most traces lie wholly over a plane, and that is quick to tell.
            part = line if shapely.covers(g, line) else line.intersection(g)
            if not part.is_empty and part.length > 0:
                out.append((net, part))
        return out

    def net_at(self, lid: int, x: float, y: float) -> str | None:
        tree = self.trees.get(lid)
        if tree is None:
            return None
        hits = tree.query(shapely.Point(x, y), predicate="intersects")
        return self.by_layer[lid][int(hits[0])][0] if len(hits) else None


def _neighbours(board: Board, lid: int) -> list[int]:
    cu = board.stackup.copper
    i = board.stackup.layer(lid).index
    return [cu[j].layer_id for j in (i - 1, i + 1) if 0 <= j < len(cu)]


def _intervals(line: BaseGeometry, part: BaseGeometry) -> list[tuple[float, float]]:
    """Positions along *line* covered by *part* (pieces of it)."""
    out = []
    for g in shapely.get_parts(part):
        if g.length <= 0:
            continue
        coords = shapely.get_coordinates(g)
        ts = [line.project(shapely.Point(c)) for c in coords]
        out.append((min(ts), max(ts)))
    return out


def _merge(iv: list[tuple[float, float]]) -> list[tuple[float, float]]:
    iv = sorted(iv)
    out: list[tuple[float, float]] = []
    for a, b in iv:
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def check_segments(board: Board, copper: BoardCopper | Mapping, segs: list[Seg],
                   settings: ReturnSettings | None = None,
                   ref: RefCopper | None = None) -> list[ReturnIssue]:
    s = settings or ReturnSettings()
    ref = ref or RefCopper(board, copper)
    vias_by_net: dict[str, list[tuple[float, float]]] = {}
    for v in board.extract.vias:
        vias_by_net.setdefault(board.net_name(v.net_index), []).append((v.center.x, v.center.y))
    issues: list[ReturnIssue] = []
    for seg in segs:
        if not board.stackup.has_layer(seg.layer_id):
            continue
        line = shapely.LineString([(seg.ax, seg.ay), (seg.bx, seg.by)])
        L = line.length
        if L <= 0:
            continue
        # Reference copper along the trace, per neighbouring layer and net.
        per_layer: dict[int, dict[str, list[tuple[float, float]]]] = {}
        for nb in _neighbours(board, seg.layer_id):
            for net, part in ref.nets_along(nb, line):
                per_layer.setdefault(nb, {}).setdefault(net, []).extend(_intervals(line, part))
        covered = _merge([iv for nets in per_layer.values() for ivs in nets.values()
                          for iv in ivs])
        # Voids: uncovered stretches.
        gaps = []
        prev = 0.0
        for a, b in covered:
            if a > prev:
                gaps.append((prev, a))
            prev = max(prev, b)
        if prev < L:
            gaps.append((prev, L))
        own_vias = vias_by_net.get(seg.net, [])
        for a, b in gaps:
            if b - a < s.min_void_mm:
                continue
            pa, pb = line.interpolate(a), line.interpolate(b)
            # A gap that ends at one of the trace's own vias is its anti-pad.
            near_via = any(min(math.hypot(p.x - vx, p.y - vy) for p in (pa, pb))
                           < s.via_clearance_mm for vx, vy in own_vias)
            if near_via and b - a < 3 * s.via_clearance_mm:
                continue
            mid = line.interpolate((a + b) / 2)
            issues.append(ReturnIssue(
                VOID, seg.net, seg.xnet, seg.layer_id, mid.x, mid.y, b - a,
                f"{b - a:.2f} mm with no reference copper on the layers either side",
                [(pa.x, pa.y), (pb.x, pb.y)]))
        # Split crossings: on one reference layer, the net under the trace
        # changes from one to another. Judged per layer: a stripline with a
        # continuous plane on its other side is not crossing a split there.
        lname = {c.layer_id: c.name for c in board.stackup.copper}
        for nb, nets in per_layer.items():
            spans = sorted((iv[0], iv[1], net) for net, ivs in nets.items()
                           for iv in _merge(ivs))
            for (_a0, a1, na), (b0, _b1, nb_net) in zip(spans, spans[1:], strict=False):
                # Pours that touch, or with a clearance too narrow to be
                # reported as a void.
                if na == nb_net or b0 >= a1 + max(s.min_void_mm, 0.05) or a1 >= L - 1e-6:
                    continue
                pt = line.interpolate(a1)
                others = [(o, n) for o, ns in per_layer.items() if o != nb
                          for n, ivs in ns.items()
                          if any(a - 0.05 <= a1 <= b + 0.05 for a, b in _merge(ivs))]
                held = (f"; {lname.get(others[0][0], others[0][0])} ({others[0][1]}) stays "
                        "continuous on the other side" if others else
                        "; nothing on the other side")
                issues.append(ReturnIssue(
                    SPLIT, seg.net, seg.xnet, seg.layer_id, pt.x, pt.y, 0.0,
                    f"reference on {lname.get(nb, nb)} changes from {na} to {nb_net}{held}",
                    [(pt.x, pt.y)]))
    issues += _layer_changes(board, segs, ref, s)
    issues = _dedupe(issues)
    _describe_gaps(board, ref, segs, issues, s)
    return issues


def _describe_gaps(board: Board, ref: RefCopper, segs: list[Seg],
                   issues: list[ReturnIssue], s: ReturnSettings) -> None:
    """Add to each void and split issue what the line model makes of it
    (:func:`plane_gaps`, :mod:`fysa.sim.planegap`): "modelled as 1.24 nH in
    series, +12.5 ps", or why it is not modelled."""
    from fysa.solver2d.board_xsec import trace_impedance
    todo = [i for i in issues if i.kind in (VOID, SPLIT)]
    if not todo:
        return
    by_key: dict[tuple[str, int], list[Seg]] = {}
    for g in segs:
        by_key.setdefault((g.net, g.layer_id), []).append(g)
    found: dict[int, list[tuple[PlaneGap, float]]] = {}
    for i in todo:
        best = None
        for g in by_key.get((i.net, i.layer_id), ()):
            if id(g) not in found:
                found[id(g)] = [(gap, g.width_mm) for gap in plane_gaps(
                    board, ref, [(g.ax, g.ay), (g.bx, g.by)], g.layer_id, g.net, s)]
            for gap, w in found[id(g)]:
                d = math.hypot(gap.x - i.x, gap.y - i.y)
                if d <= max(gap.gap_mm, 0.1) and (best is None or d < best[0]):
                    best = (d, gap, w)
        if best is None:
            continue
        _d, gap, w = best
        i.gap = gap
        try:
            z0 = trace_impedance(board.stackup, i.layer_id, round(w, 4)).z0
        except Exception:  # noqa: BLE001 - the text only loses the delay
            z0 = 0.0
        i.detail += "; " + gap_model(gap, w).describe(z0)


def _layer_changes(board: Board, segs: list[Seg], ref: RefCopper,
                   s: ReturnSettings) -> list[ReturnIssue]:
    """Signal vias where the trace changes layer and its return path must
    jump between reference planes."""
    out: list[ReturnIssue] = []
    cu = [c.layer_id for c in board.stackup.copper]
    by_net: dict[str, list[Seg]] = {}
    for g in segs:
        by_net.setdefault(g.net, []).append(g)
    ref_vias = [(board.net_name(v.net_index), v.center.x, v.center.y,
                 set(via_layer_span(v.layer_start, v.layer_end, cu)))
                for v in board.extract.vias
                if board.net_role(board.net_name(v.net_index)) != NET_SIGNAL]
    caps = []
    for c in board.components:
        if c.prefix == "C" and c.fitted and len(c.nets) == 2:
            caps.append((c.designator, frozenset(c.nets),
                         [(p.center.x, p.center.y) for p in c.pins]))
    for v in board.extract.vias:
        net = board.net_name(v.net_index)
        if net not in by_net:
            continue
        vx, vy = v.center.x, v.center.y
        # Layers whose trace ends at this via, and every reference (net,
        # layer) just off it on either side of that layer.
        refs: dict[int, set[tuple[str, int]]] = {}
        for g in by_net[net]:
            for (ex, ey), (ox, oy) in (((g.ax, g.ay), (g.bx, g.by)),
                                       ((g.bx, g.by), (g.ax, g.ay))):
                if math.hypot(ex - vx, ey - vy) > max(v.diameter_mm, g.width_mm):
                    continue
                d = math.hypot(ox - ex, oy - ey) or 1.0
                step = min(d, s.via_clearance_mm + 0.2)
                px, py = ex + (ox - ex) / d * step, ey + (oy - ey) / d * step
                found = refs.setdefault(g.layer_id, set())
                for nb in _neighbours(board, g.layer_id):
                    n = ref.net_at(nb, px, py)
                    if n is not None:
                        found.add((n, nb))
        sides = [(lid, r) for lid, r in sorted(refs.items()) if r]
        if len(sides) < 2:
            continue
        (la, ra), (lb, rb) = sides[0], sides[-1]
        if ra & rb:
            continue                      # a reference layer is shared: no jump
        lname = {c.layer_id: c.name for c in board.stackup.copper}
        common = {n for n, _ in ra} & {n for n, _ in rb}
        if common:
            # Same reference net either side: a stitching path of that net
            # (any via chain within reach) joining one reference layer to the
            # other.
            ok = any(_connected(la_ref, lb_ref,
                                [span for n2, x, y, span in ref_vias if n2 == n
                                 and math.hypot(x - vx, y - vy) <= s.stitch_via_mm], cu)
                     for n in common for n1, la_ref in ra if n1 == n
                     for n3, lb_ref in rb if n3 == n)
            if not ok:
                n = sorted(common)[0]
                out.append(ReturnIssue(
                    LAYER_CHANGE, net, by_net[net][0].xnet, la, vx, vy, 0.0,
                    f"{lname.get(la, la)} → {lname.get(lb, lb)}: the {n} return changes "
                    f"plane with no {n} stitching via within {s.stitch_via_mm:g} mm",
                    [(vx, vy)], refs=(sorted(ra)[0], sorted(rb)[0])))
        else:
            na_set, nb_set = {n for n, _ in ra}, {n for n, _ in rb}
            ok = any(len(nets) == 2 and nets & na_set and nets & nb_set
                     and min(math.hypot(x - vx, y - vy) for x, y in pts) <= s.stitch_cap_mm
                     for _d, nets, pts in caps)
            if not ok:
                a_n, b_n = "/".join(sorted(na_set)), "/".join(sorted(nb_set))
                out.append(ReturnIssue(
                    LAYER_CHANGE, net, by_net[net][0].xnet, la, vx, vy, 0.0,
                    f"{lname.get(la, la)} → {lname.get(lb, lb)}: return moves from {a_n} to "
                    f"{b_n} with no capacitor between them within {s.stitch_cap_mm:g} mm",
                    [(vx, vy)], refs=(sorted(ra)[0], sorted(rb)[0])))
    return out


def _connected(ra: int, rb: int, spans: list[set[int]], cu: list[int]) -> bool:
    """Whether vias with these layer spans join layers *ra* and *rb*. Vias
    of one net that share a layer are joined through that layer's copper,
    so a stack of micro and buried vias counts (HDI boards often have no
    through via at all)."""
    reach = {ra}
    grew = True
    while grew:
        grew = False
        for span in spans:
            if span & reach and not span <= reach:
                reach |= span
                grew = True
    return rb in reach


def _dedupe(issues: list[ReturnIssue]) -> list[ReturnIssue]:
    seen = set()
    out = []
    for i in issues:
        key = (i.kind, i.net, i.layer_id, round(i.x, 2), round(i.y, 2))
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out


# --- plane gaps for the line model ----------------------------------------------------

#: An opening that reaches this far from the crossing is taken as open (a
#: split): the half side of the square searched round the crossing (mm).
GAP_WINDOW_MM = 25.0
#: Width given to a split whose two pours touch with no gap drawn (mm).
NOMINAL_SPLIT_MM = 0.1
#: A plane beyond the opening counts when it covers this share of the
#: opening near the crossing; below ``1 -`` this it is taken as absent.
BEYOND_COVER = 0.9
#: The stretch of opening either side of the crossing looked at for that (mm).
BEYOND_REACH_MM = 5.0
#: Capacitors across a split further than this along it are left out (mm),
#: and at most this many are kept.
CAP_REACH_MM = 20.0
MAX_CAPS = 4


@dataclass
class PlaneGap:
    """One crossing of an opening in a reference plane by a routed run."""
    net: str
    layer_id: int                       # the trace's layer
    ref_layer: int                      # the layer with the opening
    s0: float                           # arc positions of the opening's edges
    s1: float                           # along the run (mm)
    x: float
    y: float
    #: The opening's extent along the trace (mm).
    gap_mm: float
    #: Open to beyond the search window (a split), or closed (a slot, a void).
    is_open: bool
    #: Reference net before and after the opening.
    nets: tuple[str | None, str | None]
    #: How far the opening runs to each side of the trace (mm; inf when open).
    sides_mm: tuple[float, float] = (math.inf, math.inf)
    #: Trace's height above the plane with the opening, and the spacing of
    #: its two reference planes on a stripline (else None).
    d_mm: float = 0.0
    above_mm: float | None = None
    #: Dk of the dielectric between the trace and the plane.
    dk: float = 4.2
    #: A solid plane beyond the opening: distance, Dk and loss tangent of
    #: the dielectric between, or None.
    beyond: tuple[float, float, float] | None = None
    #: What lies on the trace's side of the plane, and beyond it.
    sides: tuple[Side, Side] | None = None
    #: The trace's direction over the opening, and the opening's outline.
    along: tuple[float, float] = (1.0, 0.0)
    aperture: BaseGeometry | None = field(default=None, repr=False, compare=False)
    #: Capacitors between the two nets, nearest first.
    caps: tuple[planegap.StitchCap, ...] = ()
    #: Closed openings: patch centres in the trace's frame, and their size.
    cells: np.ndarray | None = None
    cell_mm: float = 0.0
    #: Why it cannot be modelled (empty when it can).
    why_not: str = ""

    @property
    def length_mm(self) -> float:
        """The opening's length across the trace (inf when open)."""
        return self.sides_mm[0] + self.sides_mm[1]


def ref_copper_of(board: Board) -> RefCopper | None:
    """The board's attached copper (:meth:`Board.attach_copper`) as
    reference copper, built once per board; ``None`` with none attached."""
    shapes = getattr(board, "copper_shapes", None)
    if not shapes:
        return None
    held = board.__dict__.get("_ref_copper")
    if held is None or held[0] is not shapes:
        held = board.__dict__["_ref_copper"] = (shapes, RefCopper(board, shapes))
    return held[1]


def _layer_spans(ref: RefCopper, lid: int, line: BaseGeometry
                 ) -> list[tuple[float, float, str]]:
    """``(from, to, net)`` of the reference copper on *lid* along *line*."""
    nets: dict[str, list[tuple[float, float]]] = {}
    for net, part in ref.nets_along(lid, line):
        nets.setdefault(net, []).extend(_intervals(line, part))
    return sorted((a, b, net) for net, ivs in nets.items() for a, b in _merge(ivs))


def _gap_dielectric(st, la: int, lb: int) -> tuple[float, float, float]:
    """``(distance mm, Dk, loss tangent)`` of what lies between two copper
    layers (as :func:`fysa.sim.plane.pair_between`)."""
    upper, lower = sorted((st.layer(la), st.layer(lb)), key=lambda c: c.index)
    plies = [p for c in st.copper if upper.index <= c.index < lower.index and c.below
             for p in c.below.plies]
    h = sum(p.thickness_mm for p in plies) or st.dielectric_between(la, lb)
    dk = (h / sum(p.thickness_mm / (p.dk or 1.0) for p in plies)) if plies else 4.2
    dfs = [p.df for p in plies if p.df is not None]
    return h, dk, (float(np.mean(dfs)) if dfs else 0.02)


def _cells(aperture: BaseGeometry, x: float, y: float, ux: float, uy: float,
           gap_mm: float) -> tuple[np.ndarray, float]:
    """Square patches covering *aperture*, in the frame of a trace through
    ``(x, y)`` along ``(ux, uy)``: centres ``(along, across)`` and side.
    Sized for about :data:`planegap.TARGET_CELLS`, with at least
    :data:`planegap.MIN_ACROSS` (and no need for more than
    :data:`planegap.MAX_ACROSS`) across the opening where the trace crosses
    it."""
    from shapely import affinity
    local = affinity.affine_transform(aperture, [ux, uy, -uy, ux,
                                                 -(ux * x + uy * y), uy * x - ux * y])
    x0, y0, x1, y1 = local.bounds
    cell = max(math.sqrt(local.area / planegap.TARGET_CELLS), gap_mm / planegap.MAX_ACROSS)
    cell = min(cell, gap_mm / planegap.MIN_ACROSS)
    cell = max(cell, math.sqrt(local.area / planegap.MAX_CELLS))
    # Whole patches across the opening under the trace.
    cell = gap_mm / max(round(gap_mm / cell), 1)
    first = math.floor((x0 + gap_mm / 2) / cell + 1e-9)
    xs = -gap_mm / 2 + (np.arange(first, first + int(math.ceil((x1 - x0) / cell)) + 2)
                        + 0.5) * cell
    ny = max(int(round((y1 - y0) / cell)), 1)
    ys = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    keep = shapely.contains_xy(local, gx.ravel(), gy.ravel())
    return np.column_stack([gx.ravel()[keep], gy.ravel()[keep]]), cell


def plane_gaps(board: Board, ref: RefCopper, pts, layer_id: int, net: str,
               settings: ReturnSettings | None = None) -> list[PlaneGap]:
    """The openings in the reference planes that the routed run *pts* (a
    polyline on *layer_id*, of *net*) crosses, with their geometry.

    An opening counts when it lies inside the run (not at its ends), is not
    the antipad of one of the net's own vias, and is at least
    ``min_void_mm`` along the trace or has different nets either side."""
    s = settings or ReturnSettings()
    st = board.stackup
    if not st.has_layer(layer_id):
        return []
    line = shapely.LineString([(float(p[0]), float(p[1])) for p in pts])
    total = line.length
    if total <= 0:
        return []
    own_vias = [(v.center.x, v.center.y) for v in board.extract.vias
                if board.net_name(v.net_index) == net]
    order = [c.layer_id for c in st.copper]
    here = order.index(layer_id)
    neighbours = _neighbours(board, layer_id)
    spans = {nb: _layer_spans(ref, nb, line) for nb in neighbours}
    out: list[PlaneGap] = []
    for nb in neighbours:
        sp = spans[nb]
        if not sp:
            continue                    # not a reference for this run at all
        merged = _merge([(a, b) for a, b, _n in sp])
        found: list[tuple[float, float]] = [
            (a1, b0) for (_a0, a1), (b0, _b1) in zip(merged, merged[1:], strict=False)]
        # Pours of different nets that touch: a split of no drawn width.
        for (_a0, a1, na), (b0, _b1, nb_net) in zip(sp, sp[1:], strict=False):
            if na != nb_net and abs(b0 - a1) <= 0.05 and not any(
                    a - 1e-6 <= a1 <= b + 1e-6 for a, b in found):
                found.append((min(a1, b0), max(a1, b0)))
        for a, b in sorted(found):
            if a <= 1e-6 or b >= total - 1e-6:
                continue
            before = next((n for x0, x1, n in sp if x1 <= a + 0.06 and x1 >= a - 0.06), None)
            after = next((n for x0, x1, n in sp if abs(x0 - b) <= 0.06), None)
            if b - a < s.min_void_mm and before == after:
                continue
            pa, pb = line.interpolate(a), line.interpolate(b)
            near_via = any(min(math.hypot(p.x - vx, p.y - vy) for p in (pa, pb))
                           < s.via_clearance_mm for vx, vy in own_vias)
            if near_via and b - a < 3 * s.via_clearance_mm:
                continue
            mid = line.interpolate((a + b) / 2)
            ln = math.hypot(pb.x - pa.x, pb.y - pa.y)
            if ln > 1e-9:
                ux, uy = (pb.x - pa.x) / ln, (pb.y - pa.y) / ln
            else:
                q0, q1 = line.interpolate(max(a - 0.5, 0.0)), line.interpolate(min(b + 0.5, total))
                ln = math.hypot(q1.x - q0.x, q1.y - q0.y) or 1.0
                ux, uy = (q1.x - q0.x) / ln, (q1.y - q0.y) / ln
            gap = PlaneGap(net, layer_id, nb, a, b, mid.x, mid.y, max(b - a, NOMINAL_SPLIT_MM),
                           True, (before, after), d_mm=st.dielectric_between(layer_id, nb),
                           dk=_gap_dielectric(st, layer_id, nb)[1], along=(ux, uy))
            out.append(gap)
            # A stripline's other plane must be whole over the opening (a
            # neighbouring layer with no reference copper along the run is
            # not a plane at all).
            other = [o for o in neighbours if o != nb and spans[o]]
            if other:
                if not any(x0 - 1e-6 <= a and b <= x1 + 1e-6
                           for x0, x1 in _merge([(x0, x1) for x0, x1, _n in spans[other[0]]])):
                    gap.why_not = "the plane on the trace's other side is open here too"
                    continue
                gap.above_mm = st.dielectric_between(nb, other[0])
            # The opening itself, from the copper.
            aperture = None
            if b - a > 1e-6:
                box = shapely.box(mid.x - GAP_WINDOW_MM, mid.y - GAP_WINDOW_MM,
                                  mid.x + GAP_WINDOW_MM, mid.y + GAP_WINDOW_MM)
                free = box.difference(shapely.clip_by_rect(ref.union[nb], *box.bounds))
                aperture = next((g for g in shapely.get_parts(free)
                                 if g.geom_type == "Polygon" and g.buffer(1e-6).contains(mid)),
                                None)
                if aperture is not None and aperture.distance(box.exterior) > 1e-6:
                    gap.is_open = False
                gap.aperture = aperture
            # A solid plane on the next layer beyond.
            k = order.index(nb) + (order.index(nb) - here)
            if 0 <= k < len(order) and order[k] in ref.union:
                probe = mid.buffer(BEYOND_REACH_MM)
                if aperture is not None:
                    probe = probe.intersection(aperture)
                else:
                    probe = mid.buffer(1.0)
                cover = (probe.intersection(ref.union[order[k]]).area / probe.area
                         if probe.area > 0 else 0.0)
                if cover >= BEYOND_COVER:
                    gap.beyond = _gap_dielectric(st, nb, order[k])
                elif cover > 1.0 - BEYOND_COVER:
                    gap.why_not = "the plane beyond the opening only partly covers it"
                    continue
            if other:
                near = Side(*_gap_dielectric(st, nb, other[0]))
            else:
                near = Side(*_gap_dielectric(st, layer_id, nb), plane=False)
            step = 1 if k > order.index(nb) else -1
            if gap.beyond is not None:
                far = Side(*gap.beyond)
            elif 0 <= k < len(order):             # dielectric to the board's face, then air
                far = Side(*_gap_dielectric(st, nb, order[-1] if step > 0 else order[0]),
                           plane=False)
            else:
                far = Side(0.0, 1.0, plane=False)
            gap.sides = (near, far)
            if not gap.is_open and aperture is not None:
                gap.cells, gap.cell_mm = _cells(aperture, mid.x, mid.y, ux, uy, gap.gap_mm)
                across = gap.cells[:, 1] if len(gap.cells) else np.zeros(1)
                gap.sides_mm = (float(max(-across.min(), 0.0)) + gap.cell_mm / 2,
                                float(max(across.max(), 0.0)) + gap.cell_mm / 2)
                continue
            na, nb_net = gap.nets
            if na and nb_net and na != nb_net:
                from fysa.xnets import part_value
                caps = []
                for c in board.components:
                    if not c.fitted or c.prefix != "C" or {p.net for p in c.pins} != {na, nb_net}:
                        continue
                    cx = float(np.mean([p.center.x for p in c.pins]))
                    cy = float(np.mean([p.center.y for p in c.pins]))
                    dist = math.hypot(cx - mid.x, cy - mid.y)
                    val = part_value(c)
                    if dist <= CAP_REACH_MM and val:
                        caps.append(planegap.StitchCap(
                            c.designator, dist, val, (cy - mid.y) * ux - (cx - mid.x) * uy))
                gap.caps = tuple(sorted(caps, key=lambda c: c.distance_mm)[:MAX_CAPS])
    out.sort(key=lambda g: g.s0)
    return out


#: Openings already solved (a net's graph is built several times over).
_SOLVED: dict[tuple, float] = {}


def gap_model(gap: PlaneGap, width_mm: float, *, cap_esr_ohm: float = 15e-3,
              cap_esl_h: float = 0.6e-9) -> planegap.GapModel:
    """The series element (:class:`fysa.sim.planegap.GapModel`) of one
    crossing, for a trace *width_mm* wide."""
    if gap.why_not:
        return planegap.GapModel(planegap.OPEN if gap.is_open else planegap.CLOSED,
                                 notes=[gap.why_not])
    below = gap.beyond[0] if gap.beyond else None
    port = slotline.Port(0.0, round(width_mm, 4), round(gap.d_mm, 5), gap.above_mm)
    assert gap.sides is not None
    if not gap.is_open:
        m = planegap.GapModel(planegap.CLOSED, beyond_mm=below)
        if gap.cells is None or len(gap.cells) < 2:
            m.notes.append("the opening is too small to resolve")
            return m
        key = (gap.cells.round(4).tobytes(), round(gap.cell_mm, 5), round(width_mm, 4),
               round(gap.d_mm, 5), gap.above_mm, below)
        if key not in _SOLVED:
            if len(_SOLVED) >= 512:
                _SOLVED.clear()
            _SOLVED[key] = planegap.aperture_inductance(
                gap.cells, gap.cell_mm, width_mm=width_mm, d_mm=gap.d_mm,
                above_mm=gap.above_mm, below_mm=below)
        m.l_h = _SOLVED[key]
        # The slot's wave runs partly in each dielectric beside it (and
        # in air on an outer layer); the highest Dk of them puts the
        # resonance at its lowest.
        m.f_half_hz = planegap.slot_half_wave_hz(
            max(gap.length_mm, gap.gap_mm), max(gap.dk, gap.beyond[1] if gap.beyond else 1.0))
        wide = len(gap.cells) * gap.cell_mm ** 2 / gap.length_mm
        if m.l_h > 0 and gap.length_mm >= max(planegap.LUMPED_MM, wide):
            m.opening = slotline.Opening(round(wide, 3), (round(gap.sides_mm[0], 3),
                                                          round(gap.sides_mm[1], 3)), gap.sides)
            m.port = port
        return m
    return planegap.GapModel(
        planegap.OPEN, opening=slotline.Opening(round(gap.gap_mm, 3), None, gap.sides), port=port,
        beyond_mm=below, caps=gap.caps, esr_ohm=cap_esr_ohm, esl_h=cap_esl_h)


def gap_groups(pieces) -> list[list[int]]:
    """The crossings (:class:`fysa.sim.netgraph.GapPiece`) that share an
    opening, side by side on one layer: lists of indices, the lone ones
    included."""
    groups: list[list[int]] = []
    for i, p in enumerate(pieces):
        for grp in groups:
            if _same_opening(pieces[grp[0]], p):
                grp.append(i)
                break
        else:
            groups.append([i])
    return groups


def _same_opening(p, q) -> bool:
    a, b = p.geometry, q.geometry
    if (a.layer_id, a.ref_layer, a.is_open) != (b.layer_id, b.ref_layer, b.is_open):
        return False
    if a.aperture is None or b.aperture is None or p.model.opening is None \
            or q.model.opening is None:
        return False
    if abs(a.along[0] * b.along[0] + a.along[1] * b.along[1]) < 0.9:
        return False
    if math.hypot(a.x - b.x, a.y - b.y) < 1e-3:
        return False
    if not a.is_open:
        return bool(a.aperture.symmetric_difference(b.aperture).area < 0.01 * a.aperture.area)
    return bool(a.aperture.buffer(0.01).contains(shapely.LineString([(a.x, a.y), (b.x, b.y)])))


def group_impedance(pieces, f_hz: np.ndarray) -> np.ndarray:
    """``(F, N, N)``: series impedances of the crossings *pieces* of one
    opening (:func:`fysa.sim.planegap.joint_impedance`)."""
    g0 = pieces[0].geometry
    ux, uy = g0.along
    at = [(p.geometry.y - g0.y) * ux - (p.geometry.x - g0.x) * uy for p in pieces]
    signs = [math.copysign(1.0, p.geometry.along[0] * ux + p.geometry.along[1] * uy)
             for p in pieces]
    return planegap.joint_impedance([p.model for p in pieces], at, signs, f_hz)


def add_crossings(circuit, pieces, c_per_m: Callable[[int, float], float]) -> list[str]:
    """Put the plane-gap crossings *pieces* into *circuit*: the series
    impedance between the two halves of each run (with the others that share
    its opening), less the capacitance lost there. *c_per_m* gives a trace's
    capacitance from its layer and width. Returns notes."""
    notes: list[str] = []
    for grp in gap_groups(pieces):
        ps = [pieces[k] for k in grp]
        if len(ps) == 1:
            circuit.add_impedance(ps[0].a, ps[0].b, ps[0].model.impedance)
        else:
            def y(f: np.ndarray, ps=ps) -> np.ndarray:
                z = group_impedance(ps, f)
                # Two crossings side by side can couple completely, which has no
                # inverse: a millionth of their own impedance keeps them apart.
                own = np.einsum("fii->fi", z)
                q = np.linalg.inv(z + 1e-6 * own[:, :, None] * np.eye(len(ps)))
                return np.block([[q, -q], [-q, q]])
            circuit.add_block([p.a for p in ps] + [p.b for p in ps], y,
                              label="shared plane opening")
            notes.append(f"{', '.join(p.net for p in ps)} cross one opening near "
                         f"({ps[0].x:.2f}, {ps[0].y:.2f}) and couple through it.")
        for p in ps:
            lost = p.model.lost_c(c_per_m(p.layer_id, p.width_mm))
            if lost > 0:
                circuit.add_c(p.a, "0", -lost / 2.0)
                circuit.add_c(p.b, "0", -lost / 2.0)
    return notes
