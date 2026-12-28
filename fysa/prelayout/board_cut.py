"""Extract one two-ended route from the board simulation graph.

The caller adds explicit source/load blocks after trimming. Never silently
connect disjoint pieces or choose a branch for a segment selection.
"""
from __future__ import annotations

import heapq
import math
from collections import Counter, defaultdict

from fysa.sim.netcircuit import _pin_for_net
from fysa.sim.netgraph import BarrelPiece, GapPiece, LinePiece, NetGraph, SegmentKey
from fysa.xnets import ExtendedNet, two_terminal_elements

Pin = tuple[str, str]
Edge = LinePiece | BarrelPiece | GapPiece | str  # str is a series-part label


def _keep_pad_caps(g: NetGraph) -> None:
    """Only the via pads on the barrel sections that are left."""
    nodes = {node for p in g.barrels for node in (p.a, p.b)}
    g.pad_caps = [p for p in g.pad_caps if p.node in nodes]


def isolate_segments(g: NetGraph, selected: frozenset[SegmentKey], first: SegmentKey
                     ) -> tuple[str, str]:
    """Retain only picked copper, the barrel sections that join it and the
    plane gaps it crosses."""
    g.lines = [p for p in g.lines if not selected.isdisjoint(p.segments)]
    on_copper = {node for p in g.lines for node in (p.a, p.b)}
    g.gaps = [p for p in g.gaps if p.a in on_copper and p.b in on_copper]
    # Trim dangling via sections repeatedly. A blind or through via can
    # have several intermediate taps between two picked layers.
    g.barrels = [p for p in g.barrels if not p.stub]
    while True:
        degree = Counter(node for p in [*g.lines, *g.gaps, *g.barrels]
                         for node in (p.a, p.b))
        keep = [p for p in g.barrels if degree[p.a] > 1 and degree[p.b] > 1]
        if len(keep) == len(g.barrels):
            break
        g.barrels = keep
    _keep_pad_caps(g)
    ends = [node for node, n in degree.items() if n == 1]
    if len(ends) != 2 or max(degree.values()) > 2:
        raise ValueError("Pick a single connected path with two ends. "
                         "Use the whole signal to retain branches.")
    # Orient the synthetic source towards the end nearest the first
    # pick. Walk the path to catch separate loops as well as extra ends.
    adj: dict[str, list[LinePiece | BarrelPiece | GapPiece]] = defaultdict(list)
    for edge in [*g.lines, *g.gaps, *g.barrels]:
        adj[edge.a].append(edge)
        adj[edge.b].append(edge)
    node = ends[0]
    distance, midpoint = 0.0, 0.0
    previous = None
    visited = set()
    while node not in visited:
        visited.add(node)
        edge = next((e for e in adj[node] if e is not previous), None)
        if edge is None:
            break
        if isinstance(edge, LinePiece) and first in edge.segments:
            midpoint = distance + edge.length_mm / 2
        distance += 0.0 if isinstance(edge, GapPiece) else edge.length_mm
        previous, node = edge, edge.b if edge.a == node else edge.a
    if len(visited) != len(degree) or node != ends[1]:
        raise ValueError("The selected segments do not form one connected path.")
    if midpoint > distance / 2:
        ends.reverse()
    return ends[0], ends[1]


def pin_path(board, g: NetGraph, signal: ExtendedNet, source: Pin, load: Pin
             ) -> tuple[str, str, set[str]]:
    """Shortest copper distance, including vias and zero-length series links."""
    if source not in g.pins or load not in g.pins:
        raise ValueError("Both pins must belong to the selected signal.")
    start, end = g.pins[source], g.pins[load]
    adj: dict[str, list[tuple[str, float, Edge]]] = defaultdict(list)

    def link(a: str, b: str, distance: float, edge: Edge) -> None:
        adj[a].append((b, distance, edge))
        adj[b].append((a, distance, edge))

    for piece in [*g.lines, *g.barrels]:
        link(piece.a, piece.b, piece.length_mm, piece)
    for gap in g.gaps:                      # in series with the run, no length of its own
        link(gap.a, gap.b, 0.0, gap)
    series = {part.designator for part in signal.links}
    for comp in board.components:
        if not comp.fitted or not (comp.nets & set(signal.nets)):
            continue
        for label, na, nb in two_terminal_elements(comp)[0]:
            if label not in series:
                continue
            a = g.pins.get((comp.designator, _pin_for_net(comp, na, label, 0)))
            b = g.pins.get((comp.designator, _pin_for_net(comp, nb, label, 1)))
            if a is not None and b is not None:
                link(a, b, 0.0, label)
    dist = {start: 0.0}
    prev: dict[str, tuple[str, Edge]] = {}
    queue = [(0.0, start)]
    while queue:
        d, node = heapq.heappop(queue)
        if node == end:
            break
        if d > dist[node]:
            continue
        for v, weight, edge in adj[node]:
            if d + weight < dist.get(v, math.inf):
                dist[v] = d + weight
                prev[v] = node, edge
                heapq.heappush(queue, (dist[v], v))
    if end not in prev:
        raise ValueError("No distinct routed path connects those two pins.")
    route: list[Edge] = []
    node = end
    while node != start:
        node, edge = prev[node]
        route.append(edge)
    g.lines = [p for p in reversed(route) if isinstance(p, LinePiece)]
    g.barrels = [p for p in reversed(route) if isinstance(p, BarrelPiece)]
    g.gaps = [p for p in reversed(route) if isinstance(p, GapPiece)]
    _keep_pad_caps(g)
    return start, end, {p for p in route if isinstance(p, str)}
