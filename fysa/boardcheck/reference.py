"""Signal reference: is there unbroken copper under the trace (S1 to S10)."""
from __future__ import annotations

import math
from collections import defaultdict

import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.boardcheck import parts as pk
from fysa.boardcheck.context import (
    HOLE_MM2,
    NET_POWER,
    NET_SIGNAL,
    XY,
    Context,
    polygons,
    together,
)
from fysa.boardcheck.model import WARN, CheckResult, Finding
from fysa.return_path import LAYER_CHANGE, SPLIT, VOID, ReturnIssue, ReturnSettings, check_segments

#: Findings this close together are one (mm).
_REPEAT_MM = 2.5
#: Narrow clearances between pours are closed up to here (mm).
_CLOSE_MM = 0.15
_NO_FAST = "The board has no high-speed pair or critical net with trace."


def _fast(c: Context, out: CheckResult) -> list[str]:
    nets = c.fast_nets
    if nets:
        out.looked_at = f"{len(nets)} nets"
    else:
        out.missing.append(_NO_FAST)
    return nets


def _issues(c: Context) -> list[ReturnIssue]:
    """The return-path issues of the fast nets, found once for S1 and S2."""
    got = c.__dict__.get("_return_issues")
    if got is None:
        segs = [s for n in c.fast_nets for s in c.segs[n]]
        got = c.__dict__["_return_issues"] = check_segments(
            c.board, c.copper, segs, ReturnSettings(
                min_void_mm=max(c.limit("S1", "gap"), 1e-3), stitch_via_mm=c.limit("S2", "via"),
                stitch_cap_mm=c.limit("S2", "cap")), c.ref)
    return got


def _joined(voids: list[ReturnIssue]) -> list[list[ReturnIssue]]:
    """Voids of one trace that go on from one straight piece to the next."""
    ends: dict[tuple, int] = {}
    parent = list(range(len(voids)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i
    for i, v in enumerate(voids):
        for x, y in (v.path[0], v.path[-1]):
            key = (v.net, v.layer_id, round(x, 3), round(y, 3))
            if key in ends:
                parent[find(i)] = find(ends[key])
            ends[key] = i
    sets: dict[int, list[ReturnIssue]] = defaultdict(list)
    for i, v in enumerate(voids):
        sets[find(i)].append(v)
    return list(sets.values())


def s1(c: Context, out: CheckResult) -> None:
    if not _fast(c, out):
        return
    found = []
    cover = {n: c.cover(n) for n in {i.net for i in _issues(c)}}
    for vs in _joined([i for i in _issues(c) if i.kind == VOID]):
        on, total = cover[vs[0].net]
        if total <= 0 or on / total < 0.1:
            continue                                    # nothing to cross: S5 has it
        length = sum(v.length_mm for v in vs)
        top = max(vs, key=lambda v: v.length_mm)
        said = next((v.detail.split("; ", 1)[1] for v in vs if "modelled as" in v.detail
                     and "; " in v.detail), "")
        found.append(c.finding(
            "S1", None, [top.net], (top.x, top.y), f"{length:.2f} mm gap",
            f"none over {c.limit('S1', 'gap'):g} mm",
            "No reference copper on the layers beside the trace here."
            + (f" The gap is {said}." if said else ""), layers=[top.layer_id],
            lines=[v.path for v in vs], badness=length))
    for i in _issues(c):
        if i.kind == SPLIT:
            held = "stays continuous" in i.detail
            found.append(c.finding(
                "S1", None, [i.net], (i.x, i.y), "split between two supplies", "none",
                i.detail[0].upper() + i.detail[1:] + ".", layers=[i.layer_id],
                badness=0.1, status=WARN if held else None))
    out.findings = together(found, _REPEAT_MM)


def s2(c: Context, out: CheckResult) -> None:
    if not _fast(c, out):
        return
    found = []
    for i in _issues(c):
        if i.kind != LAYER_CHANGE:
            continue
        key = "cap" if "no capacitor" in i.detail else "via"
        found.append(c.finding(
            "S2", key, [i.net], (i.x, i.y),
            "no capacitor near" if key == "cap" else "no ground via near",
            f"{'capacitor' if key == 'cap' else 'ground via'} within {c.limit('S2', key):g} mm",
            i.detail[0].upper() + i.detail[1:] + ".", badness=1.0))
    out.findings = together(found, _REPEAT_MM)


# --- edges and holes ------------------------------------------------------------------------

class _Solid:
    """A layer's reference copper with its small holes filled, those holes,
    and the copper further than a distance from its edges."""

    def __init__(self, shape: BaseGeometry) -> None:
        self.holes: list[shapely.Polygon] = []
        solid = []
        for p in polygons(shape):
            keep = []
            for ring in p.interiors:
                h = shapely.Polygon(ring)
                if h.area > HOLE_MM2:
                    keep.append(ring)
                else:
                    self.holes.append(h)
            solid.append(shapely.Polygon(p.exterior, keep))
        self.shape = shapely.simplify(shapely.union_all(solid), 0.02).buffer(
            _CLOSE_MM, quad_segs=2)
        self.tree = STRtree(self.holes)
        self._inside: dict[float, BaseGeometry] = {}

    def inside(self, d: float) -> BaseGeometry:
        d = round(d, 2)
        if d not in self._inside:
            g = self.shape.buffer(-(d + _CLOSE_MM), quad_segs=2)
            shapely.prepare(g)
            self._inside[d] = g
        return self._inside[d]


def _solid(c: Context, lid: int) -> _Solid | None:
    cache = c.__dict__.setdefault("_solids", {})
    if lid not in cache:
        cache[lid] = _Solid(c.ref.union[lid]) if lid in c.ref.union else None
    return cache[lid]


def _lines(g: BaseGeometry) -> list[tuple[XY, ...]]:
    return [tuple((float(x), float(y)) for x, y in p.coords) for p in shapely.get_parts(g)
            if p.geom_type == "LineString" and p.length > 1e-6]


def s3(c: Context, out: CheckResult) -> None:
    if not _fast(c, out):
        return
    found = []
    for net in c.fast_nets:
        key = "pair" if net in c.pair_of else "height"
        lim = c.limit("S3", key)
        for lid, segs in c.segs_by_layer(net).items():
            refs = [s for nb in c.beside(lid) if (s := _solid(c, nb)) is not None]
            if not refs:
                continue
            on = c.covered_net(net, lid)
            by: dict[float, list] = defaultdict(list)
            for s in segs:
                by[round(lim if key == "pair" else lim * c.seg_height(s), 2)].append(s)
            for d, mine in by.items():
                line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in mine])
                # Fine where any layer beside it reaches far enough out.
                bad = line.intersection(on.buffer(1e-3)) if not on.is_empty else on
                for r in refs:
                    if bad.is_empty:
                        break
                    bad = bad.difference(r.inside(d))
                if bad.is_empty:
                    continue
                merged = shapely.line_merge(bad) if bad.geom_type == "MultiLineString" else bad
                for run in _lines(merged):
                    g = shapely.LineString(run)
                    # A trace that crosses the edge is that close to it for
                    # d at least: only one that runs along it counts.
                    if g.length <= 2 * d:
                        continue
                    gap = min((r.shape.boundary.distance(g) - _CLOSE_MM for r in refs),
                              default=0.0)
                    mid = g.interpolate(0.5, normalized=True)
                    found.append(c.finding(
                        "S3", key, [net], (mid.x, mid.y),
                        f"{max(gap, 0.0):.2f} mm for {g.length:.1f} mm", f"at least {d:.2f} mm",
                        "" if key == "pair" else
                        f"{lim:g} × the {d / lim:.2f} mm to the reference." if lim else "",
                        layers=[lid], lines=[run], badness=1 - max(gap, 0.0) / max(d, 1e-6)))
    out.findings = together(found, _REPEAT_MM)


def s4(c: Context, out: CheckResult) -> None:
    if not _fast(c, out):
        return
    found = []
    times, shortest = c.limit("S4", "width"), c.limit("S4", "run")
    for net in c.fast_nets:
        own = [shapely.Point(v.center.x, v.center.y) for v, _s in c.vias.get(net, ())]
        own += [shapely.Point(p.center.x, p.center.y) for p, _g, _d in c.pads_on_net.get(net, ())]
        partner = c.pair_of.get(net)
        if partner is not None:                         # the other leg's vias belong here too
            own += [shapely.Point(v.center.x, v.center.y) for n in partner.nets
                    for v, _s in c.vias.get(n, ())]
        mine = STRtree(own)
        for lid, segs in c.segs_by_layer(net).items():
            refs = [s for nb in c.beside(lid) if (s := _solid(c, nb)) is not None]
            by: dict[float, list] = defaultdict(list)
            for s in segs:
                by[s.width_mm].append(s)
            for w, group in by.items():
                line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in group])
                bad: BaseGeometry = line
                box = shapely.box(*line.bounds).buffer(1.0).bounds
                near: list[shapely.Polygon] = []
                for r in refs:
                    hits = [r.holes[i] for i in r.tree.query(
                        line, predicate="dwithin", distance=(times + 0.5) * w)]
                    hits = [h for h in hits if not len(mine.query(h, predicate="intersects"))]
                    good = shapely.make_valid(shapely.clip_by_rect(r.shape, *box))
                    if hits:
                        good = good.difference(shapely.union_all(
                            [h.buffer((times + 0.5) * w, quad_segs=3) for h in hits]))
                    bad = bad.difference(good)
                    near += hits
                # Where there is no copper at all, the trace crosses it: S1's.
                on = c.covered_net(net, lid)
                bad = bad.intersection(on.buffer(1e-3)) if not on.is_empty else on
                if bad.is_empty or not near:
                    continue
                merged = shapely.line_merge(bad) if bad.geom_type == "MultiLineString" else bad
                for run in _lines(merged):
                    g = shapely.LineString(run)
                    if g.length < shortest:
                        continue
                    gap = min(h.distance(g) for h in near) - w / 2
                    if gap >= times * w:
                        continue
                    mid = g.interpolate(0.5, normalized=True)
                    found.append(c.finding(
                        "S4", "width", [net], (mid.x, mid.y),
                        f"{max(gap, 0.0):.2f} mm for {g.length:.1f} mm",
                        f"at least {times * w:.2f} mm", f"{times:g} × the {w:.3f} mm trace width.",
                        layers=[lid], lines=[run], badness=g.length))
    out.findings = together(found, _REPEAT_MM)


# --- what the copper is ------------------------------------------------------------------------

def s5(c: Context, out: CheckResult) -> None:
    least = c.limit("S5", "cover")
    for net in _fast(c, out):
        on, total = c.cover(net)
        if total <= 0 or 100 * on / total >= least or total - on < c.limit("S5", "run"):
            continue
        gaps: list[tuple[XY, ...]] = []
        layers = []
        for lid, segs in c.segs_by_layer(net).items():
            line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
            part = c.covered_net(net, lid)
            rest = line if part.is_empty else line.difference(part.buffer(1e-3))
            if rest.length > 0.05:
                gaps += _lines(rest)
                layers.append(lid)
        if not gaps:
            continue
        top = shapely.LineString(max(gaps, key=lambda g: shapely.LineString(g).length))
        mid = top.interpolate(0.5, normalized=True)
        out.findings.append(c.finding(
            "S5", "cover", [net], (mid.x, mid.y), f"{100 * on / total:.0f} % covered",
            f"at least {least:g} %", f"{total - on:.1f} mm of {total:.1f} mm has no ground or "
            "supply copper on the layers beside it.", layers=layers, lines=gaps,
            badness=total - on))


def s6(c: Context, out: CheckResult) -> None:
    if not c.pairs:
        out.missing.append("The board has no high-speed pair.")
        return
    out.looked_at = f"{len(c.pairs)} pairs"
    shortest = c.limit("S6", "run")
    for p in c.pairs:
        lines: list[tuple[XY, ...]] = []
        layers, supplies, length = [], [], 0.0
        for net in p.nets:
            for lid, segs in c.segs_by_layer(net).items():
                line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
                ground = c.covered(lid, line, ground=True)
                rest = c.covered_net(net, lid)
                if not ground.is_empty:
                    rest = rest.difference(ground.buffer(1e-3))
                if rest.length < shortest:
                    continue
                length += rest.length
                lines += _lines(rest)
                layers.append(lid)
                for nb in c.beside(lid):
                    supplies += [n for n, part in c.ref.nets_along(nb, rest)
                                 if c.role(n) == NET_POWER and part.length > 0.1]
        if not lines:
            continue
        top = shapely.LineString(max(lines, key=lambda g: shapely.LineString(g).length))
        mid = top.interpolate(0.5, normalized=True)
        out.findings.append(c.finding(
            "S6", None, p.nets, (mid.x, mid.y), f"{length:.1f} mm over a supply", "none",
            f"Reference: {', '.join(dict.fromkeys(supplies)) or 'a supply'}, with no ground on "
            "the other side.", layers=layers, lines=lines, badness=length))


def s8(c: Context, out: CheckResult) -> None:
    chips = [x for x in c.parts_of(pk.CHIP) if len(x.pins) >= 4]
    out.looked_at = f"{len(chips)} chips"
    if not chips:
        out.missing.append("The board has no chip.")
    share = c.limit("S8", "share") / 100
    for x in chips:
        body = c.body(x.designator)
        if body is None or body.area <= 0:
            continue
        top = c.side(x)
        layers = c.order[1:] if top == c.order[0] else c.order[-2::-1]
        for lid in layers:
            parts = []
            for net, g in c.ref.by_layer.get(lid, ()):
                if not g.intersects(body):
                    continue
                solid = shapely.union_all([shapely.Polygon(p.exterior) for p in polygons(
                    shapely.make_valid(shapely.clip_by_rect(g, *body.bounds)))])
                parts += [(q.area, net, q) for q in polygons(solid.intersection(body))]
            if sum(a for a, _n, _q in parts) < 0.5 * body.area:
                continue                                # not a plane: look further down
            big = [p for p in parts if p[0] >= share * body.area]
            if len(big) >= 2:
                a, b = sorted(big, key=lambda p: -p[0])[:2]
                q = shapely.shortest_line(a[2], b[2])
                mid = q.interpolate(0.5, normalized=True)
                nets = [n for _a, n, _q in big]
                out.findings.append(c.finding(
                    "S8", None, nets, (mid.x, mid.y), f"{len(big)} areas under it", "one",
                    f"{x.designator} sits over {' and '.join(dict.fromkeys(nets))} on "
                    f"{c.layer_name[lid]}.", parts=[x.designator], layers=[lid],
                    badness=len(big)))
            break


def s9(c: Context, out: CheckResult) -> None:
    longest = c.limit("S9", "slot")
    points = [shapely.Point(v.center.x, v.center.y) for vs in c.vias.values() for v, _s in vs]
    points += [shapely.Point(p.center.x, p.center.y) for p, _n, _g, _d in c.pads
               if p.is_through_hole]
    tree = STRtree(points)
    n = 0
    for lid in c.order:
        r = _solid(c, lid)
        for h in (r.holes if r is not None else ()):
            if max(h.bounds[2] - h.bounds[0], h.bounds[3] - h.bounds[1]) < longest * 0.7:
                continue
            box = shapely.get_coordinates(shapely.minimum_rotated_rectangle(h))
            size = sorted(math.dist(box[i], box[i + 1]) for i in range(2)) if len(box) > 3 else [0]
            if size[-1] <= longest or len(tree.query(h, predicate="contains")) < 2:
                continue
            n += 1
            nets, lines, layers = [], [], []
            for nb in c.beside(lid):
                if nb not in c._seg_trees:
                    continue
                segs_tree, segs = c._seg_trees[nb]
                for k in segs_tree.query(h, predicate="intersects"):
                    s = segs[k]
                    if c.role(s.net) != NET_SIGNAL:
                        continue
                    part = shapely.LineString([(s.ax, s.ay), (s.bx, s.by)]).intersection(h)
                    ends = [v for v, _s in c.vias.get(s.net, ()) if h.contains(
                        shapely.Point(v.center.x, v.center.y))]
                    pins = [p for p, _g, _d in c.pads_on_net.get(s.net, ()) if h.contains(
                        shapely.Point(p.center.x, p.center.y))]
                    if part.length < c.limit("S1", "gap") or ends or pins:
                        continue
                    mid = part.interpolate(0.5, normalized=True)
                    if any(c.has_ref(k, mid.x, mid.y) for k in c.beside(nb) if k != lid):
                        continue                        # the layer on its other side is whole
                    nets.append(s.net)
                    lines += _lines(part)
                    layers.append(nb)
            if nets:
                mid = h.representative_point()
                out.findings.append(c.finding(
                    "S9", "slot", nets, (mid.x, mid.y), f"{size[-1]:.1f} mm slot",
                    f"at most {longest:g} mm where a signal crosses",
                    f"In the copper of {c.layer_name[lid]}.", layers=layers, lines=lines,
                    badness=size[-1]))
    out.looked_at = f"{n} slots over {longest:g} mm"


def s10(c: Context, out: CheckResult) -> None:
    reach = c.limit("S10", "via")
    n = 0
    for p in c.pairs:
        found: list[Finding] = []
        for a_net, b_net in p.legs:
            for va, sa in c.vias.get(a_net, ()):
                near = [(math.dist((va.center.x, va.center.y), (vb.center.x, vb.center.y)), vb)
                        for vb, sb in c.vias.get(b_net, ()) if sb == sa]
                d, vb = min(near, key=lambda t: t[0], default=(math.inf, None))
                if vb is None or not 0 < d <= 4 * va.diameter_mm:
                    continue
                n += 1
                ux, uy = (vb.center.x - va.center.x) / d, (vb.center.y - va.center.y) / d
                mx, my = (va.center.x + vb.center.x) / 2, (va.center.y + vb.center.y) / 2
                along = [(x - mx) * ux + (y - my) * uy for x, y, span in c.ground_vias
                         if math.hypot(x - mx, y - my) <= reach and len(span & set(sa)) >= 2]
                if not along or any(abs(t) <= d / 2 for t in along) \
                        or (min(along) < 0 < max(along)):
                    continue                            # none at all is S2's
                leg = b_net if along[0] > 0 else a_net
                found.append(c.finding(
                    "S10", None, [a_net, b_net], (mx, my), f"only beside {leg}",
                    "the same on both sides", f"{len(along)} ground vias within {reach:g} mm.",
                    badness=1.0))
        out.findings += together(found, _REPEAT_MM)
    if n:
        out.looked_at = f"{n} layer changes"
    else:
        out.missing.append("No high-speed pair changes layer side by side.")


CHECKS = {"S1": s1, "S2": s2, "S3": s3, "S4": s4, "S5": s5, "S6": s6, "S8": s8, "S9": s9,
          "S10": s10}
