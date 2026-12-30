"""Differential pairs (P1 to P6)."""
from __future__ import annotations

import math
import statistics

import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.board import Component
from fysa.boardcheck.context import XY, Context, HsPair
from fysa.boardcheck.model import CheckResult
from fysa.boardcheck.route import TRACE
from fysa.coupling import _overlap

_NO_PAIR = "The board has no high-speed pair."
_FAST = ("usb3", "sata", "pcie", "hdmi", "tmds")
#: Legs count as side by side up to this times their usual spacing, and this
#: much between a trace and its via or pad (mm).
_APART = 3.0


def _pairs(c: Context, out: CheckResult) -> list[HsPair]:
    if c.pairs:
        out.looked_at = f"{len(c.pairs)} pairs"
    else:
        out.missing.append(_NO_PAIR)
    return c.pairs


def p1(c: Context, out: CheckResult) -> None:
    unknown = []
    for p in _pairs(c, out):
        if p.page:
            out.elsewhere.setdefault(p.page, "")
            continue
        key = "usb2" if p.interface == "usb2" else \
            "fast" if p.interface.startswith(_FAST) else "other"
        lim = c.setup.limit("P1", key)
        if lim is None:
            unknown.append(p.name)
            continue
        ways = [c.route(x).longest() for x in (p.p, p.n)]
        if not (ways[0][1] and ways[1][1]):
            continue
        a, b = ways[0][0], ways[1][0]
        if abs(a - b) <= lim:
            continue
        short, way = (p.p, ways[0][1]) if a < b else (p.n, ways[1][1])
        big = max((e for _n, e in way if e.path), key=lambda e: e.length_mm)
        mid = big.path[len(big.path) // 2]
        out.findings.append(c.finding(
            "P1", key, [p.p, p.n], mid, f"{abs(a - b):.2f} mm", f"at most {lim:g} mm",
            f"{p.p} is {a:.2f} mm and {p.n} is {b:.2f} mm, vias included. {short} is the shorter.",
            layers=[big.layer_id], lines=[e.path for _n, e in way if e.kind == TRACE],
            badness=abs(a - b) / max(lim, 1e-9)))
    paged = sum(1 for p in c.pairs if p.page)
    rest = len(c.pairs) - paged - len(unknown)
    out.looked_at = f"{rest} pairs" if rest else ""
    if paged:
        (out.notes if rest else out.missing).append(
            f"{paged} pairs are judged on their Interfaces page.")
    if unknown:
        (out.notes if rest else out.missing).append(
            f"{len(unknown)} pairs are not checked, as no limit is known for them: "
            f"{', '.join(unknown[:5])}{' …' if len(unknown) > 5 else ''}. Type a limit for other "
            "pairs to check them.")


def _side_by_side(c: Context, a_net: str, b_net: str) -> list[tuple]:
    """``(length, centre distance, layer, a0, a1, b0, b1)`` where two legs run
    parallel."""
    out = []
    other = c.segs_by_layer(b_net)
    for lid, segs in c.segs_by_layer(a_net).items():
        mates = other.get(lid)
        if not mates:
            continue
        tree = STRtree([shapely.LineString([(s.ax, s.ay), (s.bx, s.by)]) for s in mates])
        for s in segs:
            line = shapely.LineString([(s.ax, s.ay), (s.bx, s.by)])
            for k in tree.query(line, predicate="dwithin", distance=10 * s.width_mm):
                got = _overlap(s, mates[k], math.cos(math.radians(10)))
                if got is not None:
                    out.append((got[0], got[1], lid, *got[2:]))
    return out


def _spacing(runs: list[tuple]) -> float | None:
    """The centre distance most of the pair has."""
    total = sum(r[0] for r in runs)
    done = 0.0
    for r in sorted(runs, key=lambda r: r[1]):
        done += r[0]
        if done >= total / 2:
            return r[1]
    return None


def p3(c: Context, out: CheckResult) -> None:
    near, shortest = c.limit("P3", "pin"), c.limit("P3", "run")
    for p in _pairs(c, out):
        lines, layers, length = [], [], 0.0
        for a_net, b_net in p.legs:
            usual = _spacing(_side_by_side(c, a_net, b_net))
            if usual is None:
                continue
            pads = [g for n in (a_net, b_net) for _p, g, _d in c.pads_on_net.get(n, ())]
            free = shapely.union_all([g.buffer(near) for g in pads]) if pads else None
            other = c.segs_by_layer(b_net)
            for lid, segs in c.segs_by_layer(a_net).items():
                line: BaseGeometry = shapely.MultiLineString(
                    [[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
                if other.get(lid):
                    mate = shapely.MultiLineString(
                        [[(s.ax, s.ay), (s.bx, s.by)] for s in other[lid]])
                    line = line.difference(mate.buffer(_APART * usual))
                if free is not None:
                    line = line.difference(free)
                if line.is_empty:
                    continue
                merged = shapely.line_merge(line) if line.geom_type == "MultiLineString" else line
                for g in shapely.get_parts(merged):
                    if g.geom_type == "LineString" and g.length >= shortest:
                        lines.append(tuple(g.coords))
                        layers.append(lid)
                        length += g.length
        if lines:
            g = shapely.LineString(max(lines, key=lambda x: shapely.LineString(x).length))
            mid = g.interpolate(0.5, normalized=True)
            out.findings.append(c.finding(
                "P3", "pin", [p.legs[0][0], p.legs[0][1]], (mid.x, mid.y),
                f"{length:.1f} mm apart", f"none beyond {near:g} mm from a pin",
                f"Apart means over {_APART:g} times the pair's usual spacing.", layers=layers,
                lines=lines, badness=length))


def p4(c: Context, out: CheckResult) -> None:
    for p in _pairs(c, out):
        vias = [[v for v in c.route(x).vias if len(v["layers"]) >= 2] for x in (p.p, p.n)]
        a, b = len(vias[0]), len(vias[1])
        if a == b:
            continue
        more = vias[0] if a > b else vias[1]
        fewer = vias[1] if a > b else vias[0]
        lone = max(more, key=lambda v: min((math.dist((v["x"], v["y"]), (u["x"], u["y"]))
                                            for u in fewer), default=1e9))
        out.findings.append(c.finding(
            "P4", None, [p.p, p.n], (lone["x"], lone["y"]), f"{a} and {b} vias",
            "the same number", f"{p.p} has {a} and {p.n} has {b}.", badness=abs(a - b)))


def _centre(part: Component) -> XY:
    return (statistics.fmean(q.center.x for q in part.pins),
            statistics.fmean(q.center.y for q in part.pins))


def p5(c: Context, out: CheckResult) -> None:
    lim = c.limit("P5", "offset")
    n = 0
    for p in _pairs(c, out):
        a_links, b_links = c.by_xnet[p.p].links, c.by_xnet[p.n].links
        left = {k.designator for k in b_links}
        for k in a_links:
            try:
                a = c.board.component(k.designator)
            except KeyError:                            # one element of an array: in line
                continue
            mates = [c.board.component(m.designator) for m in b_links
                     if m.kind == k.kind and m.designator in left and ":" not in m.designator]
            if len(a.pins) != 2 or not mates:
                continue
            at = _centre(a)
            b = min(mates, key=lambda m: math.dist(at, _centre(m)))
            left.discard(b.designator)
            if len(b.pins) != 2:
                continue
            n += 1
            q0, q1 = a.pins[0].center, a.pins[1].center
            d = math.hypot(q1.x - q0.x, q1.y - q0.y)
            if d <= 0:
                continue
            bx, by = _centre(b)
            off = abs((bx - at[0]) * (q1.x - q0.x) + (by - at[1]) * (q1.y - q0.y)) / d
            if off > lim + 0.01:
                out.findings.append(c.finding(
                    "P5", "offset", [p.p, p.n], at, f"{off:.2f} mm out of line",
                    f"at most {lim:g} mm", parts=[a.designator, b.designator],
                    spots=[(bx, by)], badness=off))
    if c.pairs and not n:
        out.missing.append("No high-speed pair has a series part in each leg.")


def p6(c: Context, out: CheckResult) -> None:
    for p in _pairs(c, out):
        found: dict[str, tuple[XY, int]] = {}
        for a_net, b_net in p.legs:
            runs = _side_by_side(c, a_net, b_net)
            usual = _spacing(runs)
            if usual is None:
                continue
            half = max(c.width(a_net), c.width(b_net)) / 2
            for _length, dist, lid, a0, a1, b0, b1 in runs:
                if dist > _APART * usual or dist <= 2 * half:
                    continue
                strip = shapely.MultiPoint([a0, a1, b0, b1]).convex_hull
                legs = shapely.MultiLineString([[a0, a1], [b0, b1]]).buffer(half + 0.01)
                between = strip.difference(legs)
                if between.is_empty:
                    continue
                tree, nets, _geoms = c._shape_tree(lid)
                for k in tree.query(between, predicate="intersects"):
                    net = nets[k]
                    if net in p.nets:
                        continue
                    what = _thing(c, net, lid, between)
                    if what is not None:
                        found.setdefault(f"{what[0]} of {net or 'no net'}", (what[1], lid))
        if found:
            first = next(iter(found.values()))
            out.findings.append(c.finding(
                "P6", None, [p.legs[0][0], p.legs[0][1]], first[0], ", ".join(list(found)[:3]),
                "none", layers=[v[1] for v in found.values()], spots=[v[0] for v in found.values()],
                badness=len(found)))


def _thing(c: Context, net: str, lid: int, zone: BaseGeometry) -> tuple[str, XY] | None:
    """The via, pad or trace of *net* in *zone*; None: only poured copper."""
    for v, span in c.vias.get(net, ()):
        at = (v.center.x, v.center.y)
        if lid in span and zone.distance(shapely.Point(at)) <= v.diameter_mm / 2:
            return "a via", at
    for q, g, _d in c.pads_on_net.get(net, ()):
        if c.pad_on(q, lid) and g.intersects(zone):
            return "a pad", (q.center.x, q.center.y)
    for s in c.segs_by_layer(net).get(lid, ()):
        if shapely.LineString([(s.ax, s.ay), (s.bx, s.by)]).distance(zone) < s.width_mm / 2:
            return "a trace", ((s.ax + s.bx) / 2, (s.ay + s.by) / 2)
    return None


CHECKS = {"P1": p1, "P3": p3, "P4": p4, "P5": p5, "P6": p6}
