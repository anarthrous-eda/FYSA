"""Connectors, ESD parts and crystals (E1 to E7)."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import shapely

from fysa.board import NET_POWER, NET_SIGNAL, Component
from fysa.boardcheck import parts as pk
from fysa.boardcheck.context import CRITICAL, PAIR, XY, Context
from fysa.boardcheck.model import CheckResult
from fysa.boardcheck.route import PART, TRACE, VIA, Edge
from fysa.boardcheck.routing import bends


def _pads(c: Context, part: Component, x: str) -> list:
    nets = set(c.by_xnet[x].nets)
    return [(p, g) for p, n, g in c.pads_of.get(part.designator, ()) if n in nets]


def e1(c: Context, out: CheckResult) -> None:
    far = c.limit("E1", "far")
    by: dict[tuple[str, str], list[tuple[float, str, XY]]] = defaultdict(list)
    n = 0
    for x, jacks in sorted(c.groups.connectors.items()):
        if c.groups.of.get(x, ("",))[0] not in (PAIR, CRITICAL):
            continue
        nets = set(c.by_xnet[x].nets)
        chips = [p for p in c.parts_of(pk.CHIP) if nets & p.nets]
        if not chips:
            continue
        n += 1
        for j in jacks:
            mine = _pads(c, c.board.component(j), x)
            best = min(((g.distance(h), u.designator, (p.center.x, p.center.y))
                        for u in chips for p, g in _pads(c, u, x) for _q, h in mine),
                       default=None)
            if best is not None:
                by[(best[1], j)].append((best[0], x, best[2]))
    if not n:
        out.missing.append("No high-speed pair or critical net joins a chip to a connector.")
        return
    out.looked_at = f"{n} nets"
    for (chip, jack), found in by.items():
        d, _x, at = min(found)
        if d > far:
            out.findings.append(c.finding(
                "E1", "far", [f[1] for f in found], at, f"{d:.1f} mm from {jack}",
                f"at most {far:g} mm", parts=[chip, jack], badness=d / max(far, 1e-9)))


@dataclass
class _Way:
    xnet: str
    esd: str
    jack: str
    length: float
    way: list[tuple[str, Edge]]
    dist: dict[str, float]


def _ways(c: Context, out: CheckResult) -> list[_Way]:
    """From a connector's pins to the ESD part, on every net that has both."""
    got = c.__dict__.get("_esd_ways")
    if got is None:
        got = []
        guards = {p.designator for p in c.parts_of(pk.ESD)}
        for x, jacks in c.groups.connectors.items():
            nets = set(c.by_xnet[x].nets)
            if not any(nets & p.nets for p in c.parts_of(pk.ESD)):
                continue
            r = c.route(x)
            starts = {n: d for (d, _p), n in r.pins.items() if d in jacks}
            dist, came = r.reach(starts)
            ends = [(dist[n], d, n) for (d, _p), n in r.pins.items() if d in guards and n in dist]
            if not ends:
                continue
            length, esd, node = min(ends)
            way = r.way(came, node)
            first = way[0][0] if way else node
            got.append(_Way(x, esd, starts.get(first, jacks[0]), length, way, dist))
        c.__dict__["_esd_ways"] = got
    if got:
        out.looked_at = f"{len(got)} nets"
    else:
        out.missing.append("No net joins a connector to a part known to be an ESD part.")
    return got


def e3(c: Context, out: CheckResult) -> None:
    for w in _ways(c, out):
        r = c.route(w.xnet)
        skip = (pk.ESD, pk.CONNECTOR, pk.TEST_POINT)
        passed = {e.part for _n, e in w.way if e.kind == PART}
        early = {d: w.dist[n] for (d, _p), n in r.pins.items()
                 if c.kinds.get(d) not in skip and d in c.kinds and n in w.dist
                 and (w.dist[n] < w.length - 0.5 or d in passed)}
        if early:
            first = min(early, key=lambda d: early[d])
            node = next(n for (d, _p), n in r.pins.items() if d == first and n in w.dist)
            at = r.xy.get(node, (0.0, 0.0))
            out.findings.append(c.finding(
                "E3", None, [w.xnet], at, f"{first} comes first", f"{w.esd} first",
                f"From {w.jack}: {first} after {early[first]:.1f} mm, {w.esd} after "
                f"{w.length:.1f} mm.", parts=[first, w.esd, w.jack], badness=len(early)))


def e4(c: Context, out: CheckResult) -> None:
    for w in _ways(c, out):
        vias = [e.path[0] for _n, e in w.way if e.kind == VIA]
        vias = list(dict.fromkeys(vias))
        if vias:
            n = len(vias)
            out.findings.append(c.finding(
                "E4", None, [w.xnet], vias[0], f"{n} via{'s' if n > 1 else ''} before {w.esd}",
                "none", f"Between {w.jack} and {w.esd}.", parts=[w.esd, w.jack], spots=vias,
                badness=n))


def e6(c: Context, out: CheckResult) -> None:
    most = c.limit("E6", "turn")
    for w in _ways(c, out):
        runs: list[tuple[XY, ...]] = []
        layers: list[int] = []
        for n, e in w.way:                              # a path for each unbroken stretch
            if e.kind != TRACE or len(e.path) < 2:
                continue
            pts = e.points(n)
            if runs and layers[-1] == e.layer_id and math.dist(runs[-1][-1], pts[0]) < 0.02:
                runs[-1] = (*runs[-1], *pts[1:])
            else:
                runs.append(tuple(pts))
                layers.append(e.layer_id)
        pads = shapely.union_all([g for n in c.by_xnet[w.xnet].nets
                                  for _p, g, _d in c.pads_on_net.get(n, ())])
        bad = [(t, at) for t, at in bends(runs)
               if t > most + 1.0 and not pads.intersects(shapely.Point(at))]
        if bad:
            t, at = max(bad)
            out.findings.append(c.finding(
                "E6", "turn", [w.xnet], at, f"{t:.0f}° turn", f"at most {most:g}°",
                f"Between {w.jack} and {w.esd}.", parts=[w.esd, w.jack], layers=layers,
                spots=[b[1] for b in bad], badness=t))


def e7(c: Context, out: CheckResult) -> None:
    most = c.limit("E7", "trace")
    n = 0
    for y in c.parts_of(pk.CRYSTAL):
        if any(c.role(n) == NET_POWER for n in y.nets):
            continue                                    # an oscillator, not a crystal
        worst = None
        for net in sorted(y.nets):
            if c.role(net) != NET_SIGNAL or net not in c.xnet_of:
                continue
            x = c.xnet_of[net]
            r = c.route(x)
            dist, came = r.reach([k for (d, _p), k in r.pins.items() if d == y.designator])
            ends = [(dist[k], d, k) for (d, _p), k in r.pins.items()
                    if c.kinds.get(d) == pk.CHIP and k in dist]
            if not ends:
                continue
            d, chip, node = min(ends)
            if worst is None or d > worst[0]:
                worst = (d, chip, net, [e.path for _n, e in r.way(came, node) if e.kind == TRACE])
        if worst is None:
            continue
        n += 1
        d, chip, net, lines = worst
        if d > most:
            p = y.pins[0].center
            out.findings.append(c.finding(
                "E7", "trace", [net], (p.x, p.y), f"{d:.1f} mm to {chip}", f"at most {most:g} mm",
                parts=[y.designator, chip], lines=lines, badness=d))
    if n:
        out.looked_at = f"{n} crystals"
    else:
        out.missing.append("No crystal is routed to a chip.")


CHECKS = {"E1": e1, "E3": e3, "E4": e4, "E6": e6, "E7": e7}
