"""A signal's routing as a graph: its traces, vias and series parts, for the
checks that ask what comes first, how far it is and what hangs off the way."""
from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from fysa.xnets import ExtendedNet

TRACE = "trace"
VIA = "via"
PART = "part"


@dataclass(frozen=True)
class Edge:
    a: str
    b: str
    kind: str
    net: str
    length_mm: float
    layer_id: int = 0
    width_mm: float = 0.0
    #: From ``a`` to ``b``.
    path: tuple[tuple[float, float], ...] = ()
    part: str = ""

    def points(self, start: str) -> tuple[tuple[float, float], ...]:
        return self.path if start == self.a else tuple(reversed(self.path))


@dataclass
class Route:
    edges: list[Edge] = field(default_factory=list)
    adj: dict[str, list[tuple[str, Edge]]] = field(default_factory=dict)
    #: ``(designator, pin)`` -> node, and its net.
    pins: dict[tuple[str, str], str] = field(default_factory=dict)
    pin_nets: dict[tuple[str, str], str] = field(default_factory=dict)
    xy: dict[str, tuple[float, float]] = field(default_factory=dict)
    #: The net graph's vias (:attr:`fysa.sim.netgraph.NetGraph.vias`).
    vias: list[dict] = field(default_factory=list)

    def add(self, e: Edge) -> None:
        self.edges.append(e)
        self.adj.setdefault(e.a, []).append((e.b, e))
        self.adj.setdefault(e.b, []).append((e.a, e))

    def reach(self, starts: Iterable[str], weight: Callable[[Edge], float] | None = None,
              ok: Callable[[Edge], bool] | None = None
              ) -> tuple[dict[str, float], dict[str, tuple[str, Edge]]]:
        """``(distance, how each node was reached)`` from *starts*."""
        w = weight or (lambda e: e.length_mm)
        dist = dict.fromkeys(starts, 0.0)
        came: dict[str, tuple[str, Edge]] = {}
        q = [(0.0, s) for s in dist]
        heapq.heapify(q)
        while q:
            d, n = heapq.heappop(q)
            if d > dist[n]:
                continue
            for m, e in self.adj.get(n, ()):
                if ok is not None and not ok(e):
                    continue
                nd = d + w(e)
                if nd < dist.get(m, math.inf) - 1e-12:
                    dist[m], came[m] = nd, (n, e)
                    heapq.heappush(q, (nd, m))
        return dist, came

    @staticmethod
    def way(came: dict[str, tuple[str, Edge]], end: str) -> list[tuple[str, Edge]]:
        """The edges to *end*, first one first, each with the node it is
        entered from."""
        out = []
        while end in came:
            prev, e = came[end]
            out.append((prev, e))
            end = prev
        return out[::-1]

    def longest(self, weight: Callable[[Edge], float] | None = None
                ) -> tuple[float, list[tuple[str, Edge]]]:
        """The longest of the shortest ways between two pins of different
        parts: ``(length, its edges)``."""
        best: tuple[float, list[tuple[str, Edge]]] = (0.0, [])
        nodes = {}
        for (des, _pin), n in self.pins.items():
            if n in self.adj:
                nodes.setdefault(n, des)
        for n in list(nodes)[:40]:
            dist, came = self.reach([n], weight)
            for m in nodes:
                if m != n and dist.get(m, 0.0) > best[0]:
                    best = (dist[m], self.way(came, m))
        return best


def build_route(board, xnet: ExtendedNet, settings=None) -> Route:
    from fysa.sim.netgraph import ViaOptions, build_graph
    base = ViaOptions.from_settings(settings) if settings is not None else ViaOptions()
    g = build_graph(board, xnet.nets, via_options=replace(
        base, measure=False, fields=False, pads=False), join_unrouted=False)
    r = Route(vias=list(g.vias))
    for p in g.lines:
        r.add(Edge(p.a, p.b, TRACE, p.net, p.length_mm, p.layer_id, p.trace_width_mm, p.path))
    for b in g.barrels:
        if not b.stub:
            r.add(Edge(b.a, b.b, VIA, b.net, b.length_mm, b.layers[0], 0.0,
                       ((b.x, b.y), (b.x, b.y))))
    r.pins, r.pin_nets = dict(g.pins), dict(g.pin_nets)
    r.xy = {n: (v[0], v[1]) for n, v in g.node_xy.items()}
    for link in xnet.links:
        des = link.designator.split(":")[0]
        ends = [next((k for k, n in r.pin_nets.items() if k[0] == des and n == net), None)
                for net in (link.net_a, link.net_b)]
        if ends[0] is not None and ends[1] is not None:
            a, b = r.pins[ends[0]], r.pins[ends[1]]
            if a != b:
                r.add(Edge(a, b, PART, "", 0.0, part=des))
    return r
