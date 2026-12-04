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
  with no gap between them.
* **Layer change** - at a via where the trace changes layer and its
  reference changes: when both references are the same net, a stitching
  via of that net linking the two reference layers is needed within
  :attr:`ReturnSettings.stitch_via_mm`; when they are different nets, a
  capacitor between the two nets within
  :attr:`ReturnSettings.stitch_cap_mm`.

What it leaves out: how big a problem each one is (that needs the return
current's spread and the signal's edge rate - Phase 2), reference planes
further than one layer away, and coupling through the shared return.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.board import NET_SIGNAL, Board
from fysa.coupling import Seg
from fysa.viewer.copper import BoardCopper
from fysa.viewer.fypa_copies.via_kinds import via_layer_span

VOID = "void"
SPLIT = "split crossing"
LAYER_CHANGE = "layer change"


@dataclass
class ReturnSettings:
    min_void_mm: float = 0.3
    via_clearance_mm: float = 0.6
    stitch_via_mm: float = 2.0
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


class RefCopper:
    """Ground / supply copper per layer, for point and line queries."""

    def __init__(self, board: Board, copper: BoardCopper) -> None:
        self.by_layer: dict[int, list[tuple[str, BaseGeometry]]] = {}
        for (lid, net), g in copper.shapes.items():
            if net and board.net_role(net) != NET_SIGNAL:
                self.by_layer.setdefault(lid, []).append((net, g))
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
            part = line.intersection(g)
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


def check_segments(board: Board, copper: BoardCopper, segs: list[Seg],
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
                if na == nb_net or b0 > a1 + 0.05 or a1 >= L - 1e-6:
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
    return _dedupe(issues)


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
