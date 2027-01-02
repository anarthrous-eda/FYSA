"""Trace and via routing (R1 to R12)."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import shapely
from shapely import STRtree

from fysa.board import NET_SIGNAL
from fysa.boardcheck import parts as pk
from fysa.boardcheck.context import CRITICAL, XY, Context, gathered
from fysa.boardcheck.model import CheckResult
from fysa.boardcheck.route import PART, TRACE, VIA, Edge, Route
from fysa.traces import Trace

_NO_CRITICAL = "The board has no critical single-ended net."
_NO_PAIR = "The board has no high-speed pair."
_IN = 25.4


def _critical(c: Context, out: CheckResult) -> list[str]:
    names = [x for x in c.groups.names(CRITICAL)
             if any(n in c.segs for n in c.by_xnet[x].nets)]
    if names:
        out.looked_at = f"{len(names)} critical nets"
    else:
        out.missing.append(_NO_CRITICAL)
    return names


def _pairs(c: Context, out: CheckResult):
    if c.pairs:
        out.looked_at = f"{len(c.pairs)} pairs"
    else:
        out.missing.append(_NO_PAIR)
    return c.pairs


def _mid(path) -> XY:
    p = shapely.LineString(path).interpolate(0.5, normalized=True)
    return p.x, p.y


def r1(c: Context, out: CheckResult) -> None:
    share = c.limit("R1", "edge")
    outer = {c.order[0], c.order[-1]}
    for x in _critical(c, out):
        segs = [s for n in c.by_xnet[x].nets for s in c.segs.get(n, ()) if s.layer_id in outer]
        if not segs:
            continue
        rise = c.rise_ps(x)
        delay = sum(s.length * c.delay_ps_mm(s.layer_id, s.width_mm) for s in segs)
        if delay <= share * rise:
            continue
        length = sum(s.length for s in segs)
        top = max(segs, key=lambda s: s.length)
        per = delay / length
        out.findings.append(c.finding(
            "R1", "edge", [x], ((top.ax + top.bx) / 2, (top.ay + top.by) / 2),
            f"{length:.1f} mm on the outer layers", f"at most {share * rise / per:.1f} mm",
            f"{delay:.0f} ps against a {rise:.0f} ps edge.", layers=[s.layer_id for s in segs],
            lines=[((s.ax, s.ay), (s.bx, s.by)) for s in segs], badness=delay / rise))


def r2(c: Context, out: CheckResult) -> None:
    share, ohm = c.limit("R2", "edge"), c.limit("R2", "ohm")
    names = _critical(c, out)
    ddr = [x for x in names if c.groups.pages.get(x) == "DDR"]
    if ddr:
        why = f"{len(ddr)} DDR nets are left out: their terminations are inside the chips."
        rest = len(names) - len(ddr)
        (out.notes if rest else out.missing).append(why)
        out.looked_at = f"{rest} critical nets"
    for x in names:
        if x in ddr:
            continue
        xn = c.by_xnet[x]
        if any(k.kind == "R" and k.value is not None and 0 < k.value <= ohm
               for k in (*xn.links, *xn.shunts)):
            continue
        delay, way = c.route(x).longest(c.edge_delay_ps)
        rise = c.rise_ps(x)
        if not way or delay <= share * rise:
            continue
        length = sum(e.length_mm for _n, e in way if e.kind == TRACE)
        big = max((e for _n, e in way if e.path), key=lambda e: e.length_mm)
        out.findings.append(c.finding(
            "R2", "edge", [x], _mid(big.path), f"{length:.0f} mm, {delay:.0f} ps",
            f"at most {share * rise:.0f} ps with no termination", f"The edge is {rise:.0f} ps.",
            lines=[e.path for _n, e in way if e.kind == TRACE], badness=delay / rise))
    # The nets of one bus are one finding.
    out.findings = gathered(out.findings, lambda f: c.joined_parts(f.nets[0]), "nets")


def _branches(r: Route, weight) -> list[tuple[float, str, list[tuple[str, Edge]]]]:
    """``(delay, end node, way from the main path)`` of the copper that
    leaves the longest way through the net, the longest of each branch."""
    _d, main = r.longest(weight)
    if not main:
        return []
    on = {n for prev, e in main for n in (prev, e.a, e.b)}
    dist, came = r.reach(on, weight)
    best: dict[str, tuple[float, str, list]] = {}
    for n, d in dist.items():
        if d <= 0:
            continue
        way = r.way(came, n)
        root = way[0][0] + "|" + (way[0][1].b if way[0][0] == way[0][1].a else way[0][1].a)
        if root not in best or d > best[root][0]:
            best[root] = (d, n, way)
    return list(best.values())


def r3(c: Context, out: CheckResult) -> None:
    share = c.limit("R3", "edge")
    names = list(dict.fromkeys(c.xnet_of[n] for n in c.fast_nets))
    if not names:
        out.missing.append("The board has no high-speed pair or critical net with trace.")
        return
    out.looked_at = f"{len(names)} nets"
    ddr = {x for x in names if c.groups.pages.get(x) == "DDR"}
    if ddr:
        rest = len(names) - len(ddr)
        (out.notes if rest else out.missing).append(
            f"{len(ddr)} DDR nets are left out: they branch by design.")
        out.looked_at = f"{rest} nets"
    for x in names:
        if x in ddr:
            continue
        r, rise = c.route(x), c.rise_ps(x)
        pin_at = defaultdict(list)
        for (des, pin), n in r.pins.items():
            pin_at[n].append(f"{des}.{pin}")
        for d, end, way in _branches(r, c.edge_delay_ps):
            # A part's body is no branch: what follows it is another net's way.
            if d <= share * rise or any(e.kind == PART for _n, e in way):
                continue
            length = sum(e.length_mm for _n, e in way)
            to = ", ".join(pin_at[end][:3]) or "an open end"
            paths = [e.path for _n, e in way if e.kind == TRACE]
            at = _mid(paths[0]) if paths else r.xy.get(end, (0.0, 0.0))
            out.findings.append(c.finding(
                "R3", "edge", [x], at, f"{length:.1f} mm to {to}",
                f"at most {length * share * rise / d:.1f} mm",
                f"{d:.0f} ps against a {rise:.0f} ps edge.",
                parts=[p.split(".")[0] for p in pin_at[end]],
                layers=[e.layer_id for _n, e in way if e.kind == TRACE], lines=paths,
                badness=d / rise))


def r4(c: Context, out: CheckResult) -> None:
    own = c.setup.limit("R4", "stub")
    unknown = []
    for p in _pairs(c, out):
        if own is None and not p.rate_bps:
            unknown.append(p.name)
            continue
        lim = own if own is not None else c.limit("R4", "rate") * _IN / ((p.rate_bps or 1) / 1e9)
        bad = [(v["stub_mm"], v) for x in (p.p, p.n) for v in c.route(x).vias
               if len(v["layers"]) >= 2 and v["stub_mm"] > lim]
        if not bad:
            continue
        stub, top = max(bad, key=lambda t: t[0])
        out.findings.append(c.finding(
            "R4", "stub" if own is not None else "rate", p.legs[0], (top["x"], top["y"]),
            f"{stub:.2f} mm stub", f"at most {lim:.2f} mm",
            "" if own is not None else f"At {(p.rate_bps or 0) / 1e9:g} Gb/s.",
            spots=[(v["x"], v["y"]) for _s, v in bad], badness=stub / max(lim, 1e-9)))
    if unknown:
        rest = len(c.pairs) - len(unknown)
        out.looked_at = f"{rest} pairs"
        (out.notes if rest else out.missing).append(f"The data rate of {len(unknown)} pairs is not known: "
                           f"{', '.join(unknown[:5])}{' …' if len(unknown) > 5 else ''}. Type one "
                           "limit for every pair to check them.")
    if c.pairs and c.board.kind in ("altium", "allegro"):
        out.notes.append("Back-drilling is not read from this kind of file. Name the "
                           "back-drilled nets in the simulation settings.")


def r5(c: Context, out: CheckResult) -> None:
    most = c.limit("R5", "vias")
    for x in _critical(c, out):
        r = c.route(x)
        used = {(round(v["x"], 3), round(v["y"], 3)) for v in r.vias if len(v["layers"]) >= 2}
        _d, way = r.longest()
        if way:
            on = {(round(e.path[0][0], 3), round(e.path[0][1], 3))
                  for _n, e in way if e.kind == VIA}
            used &= on
        if len(used) > most:
            spots = sorted(used)
            out.findings.append(c.finding(
                "R5", "vias", [x], spots[0], f"{len(used)} vias", f"at most {most:g}",
                "Counted on the longest way through the net.", spots=spots, badness=len(used)))


def r6(c: Context, out: CheckResult) -> None:
    near = c.limit("R6", "pin")
    for p in _pairs(c, out):
        spots, what, layers = [], [], []
        for x in (p.p, p.n):
            r = c.route(x)
            pads = STRtree([g for n in c.by_xnet[x].nets for _p, g, _d in c.pads_on_net.get(n, ())])
            for n, at in r.adj.items():
                by: dict[int, set[float]] = defaultdict(set)
                for _m, e in at:
                    if e.kind == TRACE:
                        by[e.layer_id].add(round(e.width_mm, 3))
                xy = r.xy.get(n)
                for lid, ws in by.items():
                    if xy is None or max(ws) - min(ws) <= max(0.005, 0.02 * max(ws)):
                        continue
                    if len(pads.query(shapely.Point(xy), predicate="dwithin", distance=near)):
                        continue
                    spots.append(xy)
                    layers.append(lid)
                    what.append((max(ws) - min(ws), f"{min(ws):.3f} to {max(ws):.3f} mm"))
        if spots:
            k = max(range(len(what)), key=lambda i: what[i][0])
            n = len(spots)
            out.findings.append(c.finding(
                "R6", None, p.legs[0], spots[k], what[k][1] + (f", {n} places" if n > 1 else ""),
                "one width on a layer", f"Changes within {near:g} mm of a pin are left out.",
                layers=layers, spots=spots, badness=what[k][0]))


def r7(c: Context, out: CheckResult) -> None:
    from fysa.impedance import evaluate, impedance_rows, net_checks, pair_zdiff
    from fysa.side_copper import side_copper_on
    from fysa.targets import net_targets
    targets = {n: t for n, t in net_targets(c.board, c.project).items() if n in c.segs}
    if not targets:
        out.missing.append("No net class has an impedance target. Set them on the Nets page.")
        return
    out.looked_at = f"{len(targets)} nets with a target"
    least = c.limit("R7", "within")
    rows = impedance_rows(c.board, targets, sides=side_copper_on(c.project))
    checks = evaluate(rows, targets, pair_zdiff(c.board, targets))
    whole = net_checks(rows, checks)
    done: set[str] = set()
    for net in targets:
        n = whole.get(net)
        if net in done or n is None or n.dev_pct is None or 100 * n.within >= least:
            continue
        pair = c.pair_of.get(net)
        legs = next((leg for leg in pair.legs if net in leg), (net,)) if pair else (net,)
        done |= set(legs)
        worst = min((whole[x] for x in legs if x in whole), key=lambda w: w.within)
        bad = [(r, k) for r, k in zip(rows, checks, strict=True)
               if r.net == worst.net and k.status == "FAIL"]
        if not bad:
            continue
        r, k = max(bad, key=lambda t: t[0].length_mm)
        segs = [s for s in c.segs[worst.net] for q, _k in bad
                if s.layer_id == q.layer_id and abs(s.width_mm - q.width_mm) < 1e-3]
        top = max(segs, key=lambda s: s.length) if segs else c.segs[worst.net][0]
        t = targets[worst.net]
        lo, hi = (f"{z:.1f}" for z in ((k.z, k.z) if k.is_diff else r.z_range))
        out.findings.append(c.finding(
            "R7", "within", legs, ((top.ax + top.bx) / 2, (top.ay + top.by) / 2),
            f"{100 * worst.within:.0f} % on target", f"at least {least:g} %",
            f"{r.length_mm:.1f} mm on {r.layer} is {lo if lo == hi else f'{lo} to {hi}'} Ω for a target of {t.z_ohm:g} Ω.",
            layers=[q.layer_id for q, _k in bad],
            lines=[((s.ax, s.ay), (s.bx, s.by)) for s in segs], badness=1 - worst.within))


# --- bends ---------------------------------------------------------------------------------

def turn_deg(a: XY, b: XY, d: XY) -> float:
    """How far the way a-b-d turns at b (0: straight on)."""
    ux, uy, vx, vy = b[0] - a[0], b[1] - a[1], d[0] - b[0], d[1] - b[1]
    n = math.hypot(ux, uy) * math.hypot(vx, vy)
    return math.degrees(math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / n)))) if n > 0 else 0.0


def bends(paths: list[tuple[XY, ...]]) -> list[tuple[float, XY]]:
    """The turns at the inner points of each path, tiny steps skipped."""
    out = []
    for path in paths:
        pts = [path[0]] if path else []
        for q in path[1:]:
            if math.dist(q, pts[-1]) > 0.02:
                pts.append(q)
        out += [(turn_deg(a, b, d), b) for a, b, d in zip(pts, pts[1:], pts[2:], strict=False)]
    return out


def _corner_paths(r: Route) -> list[tuple[int, tuple[XY, ...]]]:
    """Each trace piece's path, and the corner between two pieces where a
    trace goes on from one to the next."""
    out = [(e.layer_id, e.path) for e in r.edges if e.kind == TRACE and len(e.path) > 1]
    for n, at in r.adj.items():
        two = [(e, e.points(n)) for _m, e in at if e.kind == TRACE]
        if len(at) == 2 and len(two) == 2 and two[0][0].layer_id == two[1][0].layer_id \
                and min(len(two[0][1]), len(two[1][1])) > 1:
            out.append((two[0][0].layer_id, (two[0][1][1], two[0][1][0], two[1][1][1])))
    return out


def r8(c: Context, out: CheckResult) -> None:
    least = c.limit("R8", "angle")
    for p in _pairs(c, out):
        bad: list[tuple[float, XY, int]] = []
        for x in (p.p, p.n):
            own = STRtree([g for n in c.by_xnet[x].nets
                           for _p, g, _d in c.pads_on_net.get(n, ())])
            for lid, path in _corner_paths(c.route(x)):
                bad += [(180 - t, at, lid) for t, at in bends([path])
                        if 180 - t < least - 2.0
                        and not len(own.query(shapely.Point(at), predicate="intersects"))]
        if bad:
            inside, at, _lid = min(bad)
            n = len({b[1] for b in bad})
            out.findings.append(c.finding(
                "R8", "angle", p.legs[0], at, f"{inside:.0f}°" + (f", {n} places" if n > 1 else ""),
                f"at least {least:g}°", layers=[b[2] for b in bad], spots=[b[1] for b in bad],
                badness=180 - inside))


# --- leftovers --------------------------------------------------------------------------------

def _loose_ends(c: Context, net: str, lid: int, runs: list[Trace]) -> list[tuple[XY, tuple]]:
    lines, owner, widths = [], [], []
    for i, t in enumerate(runs):
        for s in t.segments:
            lines.append(shapely.LineString([(q.x, q.y) for q in s.points(step_deg=15.0)]))
            owner.append(i)
            widths.append(s.width_mm)
    tree = STRtree(lines)
    widest = max(widths)
    shape = c.copper.shapes.get((lid, net))
    out = []
    for i, t in enumerate(runs):
        if math.dist((t.start.x, t.start.y), (t.end.x, t.end.y)) < 1e-3 and len(t.segments) > 1:
            continue
        for s, first in ((t.segments[0], True), (t.segments[-1], False)):
            pts = [(q.x, q.y) for q in s.points(step_deg=15.0)]
            end, back = (pts[0], pts[1]) if first else (pts[-1], pts[-2])
            w, here = s.width_mm, shapely.Point(end)
            if any(c.pad_on(p, lid) and g.distance(here) <= w / 2
                   for p, g, _d in c.pads_on_net.get(net, ())):
                continue
            if any(lid in span and math.dist(end, (v.center.x, v.center.y))
                   <= v.diameter_mm / 2 + w / 2 for v, span in c.vias.get(net, ())):
                continue
            if any(owner[k] != i and lines[k].distance(here) <= (w + widths[k]) / 2
                   for k in tree.query(here, predicate="dwithin", distance=(w + widest) / 2)):
                continue
            d = math.dist(end, back) or 1.0
            ahead = shapely.Point(end[0] + (end[0] - back[0]) / d * (w / 2 + 0.05),
                                  end[1] + (end[1] - back[1]) / d * (w / 2 + 0.05))
            if shape is not None and shape.intersects(ahead):
                continue
            out.append((end, tuple(pts)))
    return out


def r9(c: Context, out: CheckResult) -> None:
    by: dict[str, list[tuple[XY, tuple, int]]] = defaultdict(list)
    nets = set()
    for (net, lid), runs in c.board.traces.items():
        if net and lid in c.layer_name and runs:
            nets.add(net)
            by[net] += [(*x, lid) for x in _loose_ends(c, net, lid, runs)]
    out.looked_at = f"{len(nets)} nets"
    if not nets:
        out.missing.append("The board has no trace.")
    for net, ends in by.items():
        if ends:
            n = len(ends)
            out.findings.append(c.finding(
                "R9", None, [net], ends[0][0], f"{n} loose end{'s' if n > 1 else ''}", "none",
                layers=[e[2] for e in ends], spots=[e[0] for e in ends],
                lines=[e[1] for e in ends], badness=n))


def r10(c: Context, out: CheckResult) -> None:
    joined: dict[tuple, set[int]] = defaultdict(set)
    size: dict[tuple, float] = {}
    n = 0
    for net, vs in c.vias.items():
        n += len(vs)
        by: dict[int, list[tuple]] = defaultdict(list)
        for v, span in vs:
            key = (net, round(v.center.x, 3), round(v.center.y, 3))
            size[key] = max(size.get(key, 0.0), v.diameter_mm)
            joined.setdefault(key, set())
            for lid in span:
                if lid not in v.unconnected_layer_ids:
                    by[lid].append((key, v.diameter_mm / 2))
        for lid, items in by.items():
            shape = c.copper.shapes.get((lid, net))
            if shape is None:
                continue
            shapely.prepare(shape)
            at = shapely.points([(k[1], k[2]) for k, _r in items])
            r = np.array([q for _k, q in items])
            ring = shapely.difference(shapely.buffer(at, r + 0.06), shapely.buffer(at, r + 0.02))
            hit = shapely.intersects(shape, ring)
            for (key, _r), yes in zip(items, hit.tolist(), strict=True):
                if yes:
                    joined[key].add(lid)
        for p, g, _d in c.pads_on_net.get(net, ()):
            if not p.is_through_hole:                   # a via inside a larger or smaller pad
                for v, span in vs:
                    if p.layer_id in span and abs(v.center.x - p.center.x) < 10 \
                            and g.intersects(shapely.Point(v.center.x, v.center.y)):
                        joined[(net, round(v.center.x, 3), round(v.center.y, 3))].add(p.layer_id)
    out.looked_at = f"{n} vias"
    if not n:
        out.missing.append("The board has no via.")
    by_net: dict[str, list[tuple]] = defaultdict(list)
    for key, layers in joined.items():
        if len(layers) < 2:
            by_net[key[0]].append((key[1], key[2], len(layers)))
    for net, spots in by_net.items():
        k = len(spots)
        out.findings.append(c.finding(
            "R10", None, [net], spots[0][:2], f"{k} via{'s' if k > 1 else ''}",
            "copper on two layers", spots=[s[:2] for s in spots], badness=k))


def r11(c: Context, out: CheckResult) -> None:
    least = c.limit("R11", "round")
    areas = {c.board.net_name(r.net_index) for r in
             (*c.board.extract.regions, *c.board.extract.shape_based_regions,
              *c.board.extract.fills) if r.net_index >= 0}
    names = []
    for x in c.xnets.xnets:
        nets = [n for n in x.nets if n in c.segs]
        if nets and not any(n in areas for n in nets) and all(
                c.role(n) == NET_SIGNAL for n in x.nets):
            names.append(x.name)
    out.looked_at = f"{len(names)} signal nets"
    if not names:
        out.missing.append("The board has no signal net with trace.")
    for x in names:
        loop = _loop(c.route(x), least)
        if loop is None:
            continue
        length, lines, layers, net = loop
        out.findings.append(c.finding(
            "R11", "round", [net], _mid(max(lines, key=lambda p: shapely.LineString(p).length)),
            f"{length:.1f} mm round", "none", layers=layers, lines=lines, badness=length))


def _loop(r: Route, least: float):
    """The longest ring of one net's copper with an area inside."""
    seen: dict[str, tuple[str, Edge] | None] = {}
    depth: dict[str, int] = {}
    best = None
    done: set[int] = set()
    for start in r.adj:
        if start in seen:
            continue
        seen[start], depth[start] = None, 0
        todo = [start]
        while todo:
            n = todo.pop()
            for m, e in r.adj[n]:
                if e.kind == PART or id(e) in done:
                    continue
                done.add(id(e))
                if m not in seen:
                    seen[m], depth[m] = (n, e), depth[n] + 1
                    todo.append(m)
                    continue
                a, b, left, right = n, m, [], []
                while a != b:
                    if depth[a] >= depth[b]:
                        step = seen[a]
                        if step is None:
                            break
                        left.append((a, step[1]))
                        a = step[0]
                    else:
                        step = seen[b]
                        if step is None:
                            break
                        right.append((b, step[1]))
                        b = step[0]
                round_ = [e.points(m), *(k.points(p) for p, k in left)]
                back = [k.points(p) for p, k in right]
                pts = [q for path in round_ for q in path]
                pts += [q for path in reversed(back) for q in reversed(path)]
                edges = [e, *(k for _p, k in left), *(k for _p, k in right)]
                length = sum(k.length_mm for k in edges)
                if length < least or len(pts) < 4 or shapely.make_valid(
                        shapely.Polygon(pts)).area < 0.02 * length:
                    continue
                if best is None or length > best[0]:
                    traces = [k for k in edges if k.kind == TRACE]
                    if traces:
                        best = (length, [k.path for k in traces if len(k.path) > 1],
                                [k.layer_id for k in traces], traces[0].net)
    return best


def r12(c: Context, out: CheckResult) -> None:
    probes = {p.designator for p in c.parts_of(pk.TEST_POINT)}
    for p in _pairs(c, out):
        hits = [((q.center.x, q.center.y), des, net) for net in p.nets
                for q, _g, des in c.pads_on_net.get(net, ()) if des in probes or not des]
        if hits:
            out.findings.append(c.finding(
                "R12", None, [h[2] for h in hits], hits[0][0],
                ", ".join(dict.fromkeys(h[1] or "a pad of no part" for h in hits)), "none",
                parts=[h[1] for h in hits if h[1]], spots=[h[0] for h in hits],
                badness=len(hits)))


CHECKS = {"R1": r1, "R2": r2, "R3": r3, "R4": r4, "R5": r5, "R6": r6, "R7": r7, "R8": r8,
          "R9": r9, "R10": r10, "R11": r11, "R12": r12}
