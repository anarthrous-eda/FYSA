"""Crosstalk and spacing (X1 to X9)."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable

import shapely

from fysa.board import NET_POWER, NET_SIGNAL
from fysa.boardcheck import parts as pk
from fysa.boardcheck.context import CRITICAL, PAIR, Context, Neighbour
from fysa.boardcheck.model import CheckResult
from fysa.coupling import Seg, _overlap

_SWITCH = re.compile(r"(?:^|[_\-./\\\d])(?:SW\d*|LX\d*|PHASE\d*|SWNODE|VSW)(?:[_\-./\\]|$)",
                     re.IGNORECASE)
_NO_CRITICAL = "The board has no critical net with trace."


def _group(c: Context, x: str) -> str:
    return c.groups.of.get(x, ("", ""))[0]


def _limited(c: Context, near: dict[tuple[str, str], Neighbour], run: float) -> list[Neighbour]:
    return [n for n in near.values() if n.run >= run]


def _worst(n: Neighbour) -> tuple[float, tuple[float, float], int]:
    gap, _length, seg, a0, a1, _v0, _v1 = n.tightest
    return gap, ((a0[0] + a1[0]) / 2, (a0[1] + a1[1]) / 2), seg.layer_id


def _marks(ns: list[Neighbour]) -> list:
    return [x for n in ns for s in n.stretches for x in ((s[3], s[4]), (s[5], s[6]))]


def _by_height(c: Context, rule_id: str) -> Callable[[Seg], float]:
    times = c.limit(rule_id, "height")
    return lambda s: times * c.seg_height(s)


def _spacing(c: Context, rule_id: str, names: str, ns: list[Neighbour], detail: str):
    """One finding from the neighbours *ns*, the tightest one measured."""
    top = min(ns, key=lambda n: n.tightest[0])
    gap, at, lid = _worst(top)
    want = _by_height(c, rule_id)(top.tightest[2])
    return c.finding(
        rule_id, "height", [x for n in ns for x in (n.a, n.b)], at,
        f"{gap:.2f} mm for {top.run:.1f} mm", f"at least {want:.2f} mm",
        f"{names} {c.limit(rule_id, 'height'):g} × the "
        f"{want / max(c.limit(rule_id, 'height'), 1e-9):.2f} mm to the reference. {detail}".strip(),
        layers=[lid], lines=_marks(ns), badness=1 - gap / max(want, 1e-9),
        spots=[_worst(n)[1] for n in ns])


def x1(c: Context, out: CheckResult) -> None:
    critical = [n for n in c.critical_nets if n in c.segs
                and c.xnet_of[n] not in c.groups.connectors]
    if not critical or not c.groups.connectors:
        out.missing.append(_NO_CRITICAL if not critical
                           else "No signal reaches a connector.")
        return
    out.looked_at = f"{len(critical)} critical nets"
    near = c.neighbours(critical, _by_height(c, "X1"),
                        lambda _a, b: b in c.groups.connectors and _group(c, b) != CRITICAL)
    by: dict[str, list[Neighbour]] = defaultdict(list)
    for n in _limited(c, near, c.limit("X1", "run")):
        by[n.a].append(n)
    for a, ns in by.items():
        jacks = sorted({j for n in ns for j in c.groups.connectors[n.b]})
        out.findings.append(_spacing(c, "X1", f"{a} runs beside nets of {', '.join(jacks)}.", ns,
                                     ""))


def x2(c: Context, out: CheckResult) -> None:
    mine = [n for n in [*c.critical_nets, *c.sensitive_nets] if n in c.segs]
    if not mine:
        out.missing.append("The board has no critical or sensitive net with trace.")
        return
    out.looked_at = f"{len(mine)} nets"

    def want(a: str, b: str) -> bool:
        if _group(c, b) == PAIR:
            return False                                # X3's
        if _group(c, a) == CRITICAL and _group(c, b) != CRITICAL \
                and a not in c.groups.connectors and b in c.groups.connectors:
            return False                                # X1's
        return True
    near = c.neighbours(mine, _by_height(c, "X2"), want)
    by: dict[tuple, dict[frozenset, Neighbour]] = defaultdict(dict)
    parts: dict[str, tuple[str, ...]] = {}
    for n in _limited(c, near, c.limit("X2", "run")):
        for x in (n.a, n.b):
            parts.setdefault(x, c.joined_parts(x))
        key = tuple(sorted((parts[n.a], parts[n.b])))
        by[key].setdefault(frozenset((n.a, n.b)), n)
    for (pa, pb), found in by.items():
        ns = list(found.values())
        where = " and ".join(dict.fromkeys(
            "between " + " and ".join(p[:3]) for p in (pa, pb) if p))
        out.findings.append(_spacing(
            c, "X2", f"{len(ns)} neighbouring trace{'s' if len(ns) > 1 else ''}"
            + (f", {where}." if where else "."), ns, ""))


def x3(c: Context, out: CheckResult) -> None:
    if not c.pairs:
        out.missing.append("The board has no high-speed pair.")
        return
    out.looked_at = f"{len(c.pairs)} pairs"
    run = c.limit("X3", "run")
    seen: set[frozenset[str]] = set()
    lim = {k: c.limit("X3", k) for k in ("pair", "other", "clock")}
    for p in c.pairs:
        width = max((c.width(n) for n in p.nets), default=0.0)

        def key_of(x: str) -> str:
            return "pair" if _group(c, x) == PAIR else "clock" if x in c.groups.clocks else "other"
        far = {"pair": lim["pair"] * width, "other": lim["other"], "clock": lim["clock"]}
        mates = {x: q.name for q in c.pairs for x in (q.p, q.n)}
        near = c.neighbours(p.nets, lambda _s, far=far: max(far.values()),
                            lambda _a, b, p=p: b not in (p.p, p.n))
        by: dict[str, dict[str, Neighbour]] = defaultdict(dict)
        for n in near.values():
            k = key_of(n.b)
            n.stretches = [s for s in n.stretches if s[0] < far[k]]
            n.run = sum(s[1] for s in n.stretches)
            if n.stretches and n.run >= run:
                old = by[k].get(n.b)
                if old is None or n.tightest[0] < old.tightest[0]:
                    by[k][n.b] = n                      # the leg nearer to it
        for k, every in by.items():
            # Two pairs beside each other are one finding, not one for each.
            found = {b: n for b, n in every.items()
                     if k != "pair" or frozenset((p.name, mates[b])) not in seen}
            seen |= {frozenset((p.name, mates[b])) for b in found if k == "pair"}
            if not found:
                continue
            ns = list(found.values())
            top = min(ns, key=lambda n: n.tightest[0])
            gap, at, lid = _worst(top)
            what = {"pair": "another pair", "clock": "a clock", "other": "another trace"}[k]
            out.findings.append(c.finding(
                "X3", k, [p.legs[0][0], p.legs[0][1], *(n.b for n in ns)], at,
                f"{gap:.2f} mm for {top.run:.1f} mm", f"at least {far[k]:.2f} mm",
                f"{p.name} has {what} beside it: {', '.join(sorted(found)[:6])}.",
                layers=[lid], lines=_marks(ns), badness=1 - gap / max(far[k], 1e-9),
                spots=[_worst(n)[1] for n in ns]))


def x4(c: Context, out: CheckResult) -> None:
    mine = [n for n in [*c.fast_nets, *c.sensitive_nets] if n in c.segs]
    if len(c.order) < 2 or not mine:
        out.missing.append("The board has one copper layer." if len(c.order) < 2 else
                           "The board has no pair, critical or sensitive net with trace.")
        return
    out.looked_at = f"{len(mine)} nets"
    longest = c.limit("X4", "overlap")
    near = c.neighbours(mine, lambda s: s.width_mm, lambda _a, _b: True, step=1)
    seen: set[frozenset] = set()
    for n in sorted(_limited(c, near, longest), key=lambda n: -n.run):
        if frozenset((n.a, n.b)) in seen:
            continue
        seen.add(frozenset((n.a, n.b)))
        s = max(n.stretches, key=lambda s: s[1])
        at = ((s[3][0] + s[4][0]) / 2, (s[3][1] + s[4][1]) / 2)
        out.findings.append(c.finding(
            "X4", "overlap", [n.a, n.b], at, f"{n.run:.1f} mm over each other",
            f"at most {longest:g} mm", layers=[s[2].layer_id], lines=_marks([n]), badness=n.run))


def x5(c: Context, out: CheckResult) -> None:
    if not c.critical_nets and not c.pair_nets and not c.project.net_tags:
        out.missing.append("No aggressor is tagged or suggested by its name.")
        return
    scan = c.coupling
    if not scan.aggressors:
        out.missing.append("No aggressor is tagged or suggested by its name.")
        return
    out.looked_at = f"{len(scan.victims)} victims of {len(scan.aggressors)} aggressors"
    lim = c.limit("X5", "swing")
    partner = {p.p: p.n for p in c.pairs} | {p.n: p.p for p in c.pairs}
    by: dict[str, list] = defaultdict(list)
    for p in scan.pairs:
        if 100 * p.score > lim and partner.get(p.aggressor) != p.victim:
            by[p.victim].append(p)
    for v, ps in by.items():
        top = max(ps, key=lambda p: p.score)
        s = max(top.stretches, key=lambda s: s.next + s.fext)
        out.findings.append(c.finding(
            "X5", "swing", [v, *(p.aggressor for p in ps)],
            ((s.v0[0] + s.v1[0]) / 2, (s.v0[1] + s.v1[1]) / 2),
            f"{100 * top.score:.1f} % from {top.aggressor}", f"at most {lim:g} %",
            f"With a {scan.settings.rise_time_ns:g} ns edge and matched ends.",
            layers=[s.vic_layer], lines=[(t.v0, t.v1) for p in ps for t in p.stretches],
            badness=top.score))


def switch_nets(c: Context) -> dict[str, list[str]]:
    """Converters' switch nets -> the inductors on them."""
    out: dict[str, list[str]] = {}
    active: dict[str, bool] = {}
    for p in c.fitted:
        if c.kinds[p.designator] == pk.CHIP or p.prefix == "Q":
            for n in p.nets:
                active[n] = True
    for coil in c.parts_of(pk.INDUCTOR):
        nets = sorted(coil.nets)
        if len(nets) != 2:
            continue
        for a, b in (nets, nets[::-1]):
            if c.role(a) == NET_SIGNAL and c.role(b) == NET_POWER and active.get(a):
                out.setdefault(a, []).append(coil.designator)
    for n in c.board.nets:
        if c.role(n) == NET_SIGNAL and _SWITCH.search(n) and active.get(n):
            out.setdefault(n, [])
    return out


def x7(c: Context, out: CheckResult) -> None:
    sensitive = [n for n in c.sensitive_nets if n in c.segs]
    switching = switch_nets(c)
    if not sensitive or not switching:
        out.missing.append("No net is tagged as a victim." if not sensitive else
                           "No converter's switch net was found.")
        return
    out.looked_at = f"{len(sensitive)} sensitive nets, {len(switching)} switch nets"
    far = c.limit("X7", "gap")
    for net in sensitive:
        best = None
        for lid, segs in c.segs_by_layer(net).items():
            line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
            half = max(s.width_mm for s in segs) / 2
            for sw, coils in switching.items():
                things = [(sw, c.copper.shapes.get((lid, sw)))]
                things += [(d, c.body(d)) for d in coils
                           if c.side(c.board.component(d)) == lid]
                for name, g in things:
                    if g is None or sw in c.by_xnet[c.xnet_of[net]].nets:
                        continue
                    d = max(line.distance(g) - half, 0.0)
                    if d < far and (best is None or d < best[0]):
                        at = shapely.shortest_line(line, g).coords[0]
                        best = (d, name, sw, lid, at)
        if best is not None:
            d, name, sw, lid, at = best
            out.findings.append(c.finding(
                "X7", "gap", [net, sw], at, f"{d:.2f} mm from {name}", f"at least {far:g} mm",
                layers=[lid], badness=1 - d / max(far, 1e-9)))


def x8(c: Context, out: CheckResult) -> None:
    things = [p for k in (pk.CRYSTAL, pk.INDUCTOR, pk.TRANSFORMER) for p in c.parts_of(k)]
    if not things or not c.fast_nets:
        out.missing.append("The board has no crystal, inductor or transformer." if not things
                           else "The board has no high-speed pair or critical net with trace.")
        return
    out.looked_at = f"{len(things)} parts"
    for p in things:
        body = c.body(p.designator)
        if body is None:
            continue
        inner = body.buffer(-0.1)
        own = {c.xnet_of.get(n, n) for n in p.nets}
        i0 = c.order.index(c.side(p))
        nets, lines, layers = [], [], []
        for lid in c.order:
            if lid not in c._seg_trees:
                continue
            tree, segs = c._seg_trees[lid]
            j = c.order.index(lid)
            between = [c.order[k] for k in range(min(i0, j), max(i0, j) + 1) if k != j]
            for k in tree.query(inner, predicate="intersects"):
                s = segs[k]
                if s.xnet in own or _group(c, s.xnet) not in (PAIR, CRITICAL):
                    continue
                part = shapely.LineString([(s.ax, s.ay), (s.bx, s.by)]).intersection(inner)
                mid = part.interpolate(0.5, normalized=True) if part.length > 0 else None
                if mid is None or any(c.has_ref(b, mid.x, mid.y) for b in between):
                    continue
                nets.append(s.net)
                layers.append(lid)
                lines.append(tuple(part.coords))
        if nets:
            length = sum(shapely.LineString(x).length for x in lines)
            at = shapely.LineString(lines[0]).interpolate(0.5, normalized=True)
            out.findings.append(c.finding(
                "X8", None, nets, (at.x, at.y), f"{length:.1f} mm under {p.designator}", "none",
                f"{p.designator} is taken as a{'n' if c.kinds[p.designator] == pk.INDUCTOR else ''}"
                f" {c.kinds[p.designator]}.", parts=[p.designator], layers=layers, lines=lines,
                badness=length))


def x9(c: Context, out: CheckResult) -> None:
    nets = c.fast_nets
    if not nets:
        out.missing.append("The board has no high-speed pair or critical net with trace.")
        return
    out.looked_at = f"{len(nets)} nets"
    times, shortest = c.limit("X9", "height"), c.limit("X9", "run")
    for net in nets:
        best = None
        run = 0.0
        lines = []
        for lid, runs in ((lid, r) for (n, lid), r in c.board.traces.items() if n == net):
            for t in runs:
                segs = [Seg(net, net, lid, p.x, p.y, q.x, q.y, s.width_mm)
                        for s in t.segments for p, q in zip(
                            s.points(15.0), s.points(15.0)[1:], strict=False)]
                segs = [s for s in segs if s.length > 0.05]
                for i, a in enumerate(segs):
                    if a.length < shortest:
                        continue
                    for b in segs[i + 2:]:
                        # A meander's next leg runs back the other way.
                        if (a.bx - a.ax) * (b.bx - b.ax) + (a.by - a.ay) * (b.by - b.ay) >= 0:
                            continue
                        got = _overlap(a, b, math.cos(math.radians(10.0)))
                        if got is None or got[0] < shortest:
                            continue
                        gap = got[1] - (a.width_mm + b.width_mm) / 2
                        want = times * c.seg_height(a)
                        if not 0 < gap < want:
                            continue
                        run += got[0]
                        lines += [(got[2], got[3]), (got[4], got[5])]
                        if best is None or gap < best[0]:
                            best = (gap, want, lid, ((got[2][0] + got[3][0]) / 2,
                                                     (got[2][1] + got[3][1]) / 2))
        if best is not None:
            gap, want, lid, at = best
            out.findings.append(c.finding(
                "X9", "height", [net], at, f"{gap:.2f} mm between its legs, {run:.1f} mm in all",
                f"at least {want:.2f} mm", layers=[lid], lines=lines,
                badness=1 - gap / max(want, 1e-9)))


CHECKS = {"X1": x1, "X2": x2, "X3": x3, "X4": x4, "X5": x5, "X7": x7, "X8": x8, "X9": x9}
