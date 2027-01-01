"""Which stretches of several signals run side by side, with no victim to measure from.

:func:`fysa.sim.netgraph.build_graph` normally slices along the victim's
runs, and keeps what the aggressors couple to each other only as an extra.
Signals opened together (a bus and the line beside it) have no such
reference. Here every coupled stretch counts alike:

* each run is cut at its junctions and at the ends of its stretches, and
  every cut is carried across to the runs beside it;
* the pieces between the cuts that lie beside each other, directly or
  through a line in between, are one group;
* a group holds at most :data:`MAX_LINES` lines (an SI Lab coupled block's
  limit). The strongest coupling is kept together, the rest is counted.
"""
from __future__ import annotations

from bisect import bisect_left, insort
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

#: The lines one coupled section can have.
MAX_LINES = 8
#: A cut carried across lands on one already this near (mm): tracks that are
#: not quite parallel would otherwise be cut again and again.
SNAP_MM = 0.02


@dataclass(frozen=True, slots=True)
class Beside:
    """A coupled stretch: *a* at ``a0``..``a1`` beside *b* at ``b0``..``b1``
    (arc positions, ``a0`` opposite ``b0``). *a* and *b* number the runs."""
    a: int
    a0: float
    a1: float
    b: int
    b0: float
    b1: float
    k_l: float
    k_c: float
    spacing_mm: float = 0.0

    def across(self, run: int, x: float) -> float:
        """The position opposite *x* of *run* on the other run."""
        p0, p1, q0, q1 = ((self.a0, self.a1, self.b0, self.b1) if run == self.a
                          else (self.b0, self.b1, self.a0, self.a1))
        return q0 + (x - p0) / (p1 - p0) * (q1 - q0)

    def extent(self, run: int) -> tuple[float, float]:
        ends = (self.a0, self.a1) if run == self.a else (self.b0, self.b1)
        return min(ends), max(ends)

    def other(self, run: int) -> int:
        return self.b if run == self.a else self.a


@dataclass(frozen=True, slots=True)
class LineGroup:
    """Lines side by side: ``(run, from, to)`` each, all in one direction,
    and their coupling coefficients (diagonal 1)."""
    lines: tuple[tuple[int, float, float], ...]
    k_l: np.ndarray
    k_c: np.ndarray
    #: The gap of two lines; of more, 0.
    spacing_mm: float = 0.0

    @property
    def length_mm(self) -> float:
        return sum(abs(b - a) for _r, a, b in self.lines) / len(self.lines)


def _near(cuts: list[float], x: float) -> bool:
    i = bisect_left(cuts, x)
    return any(abs(c - x) <= SNAP_MM for c in cuts[max(i - 1, 0):i + 1])


def _cuts(beside: Sequence[Beside], fixed: dict[int, Sequence[float]],
          by_run: dict[int, list[Beside]]) -> dict[int, list[float]]:
    """Every run's cuts: its own, its stretches' ends, and its neighbours'."""
    cuts = {r: sorted(set(fixed.get(r, ()))) for r in by_run}
    seeds = [(r, x) for r, own in cuts.items() for x in own]
    for e in beside:
        for r, x in ((e.a, e.a0), (e.a, e.a1), (e.b, e.b0), (e.b, e.b1)):
            if not _near(cuts[r], x):
                insort(cuts[r], x)
                seeds.append((r, x))
    for seed in seeds:
        # Each stretch carries a cut once, so tracks at a slight angle to one
        # another can't pass it round for ever.
        queue, used = deque([seed]), set()
        while queue:
            r, x = queue.popleft()
            for e in by_run[r]:
                lo, hi = e.extent(r)
                if id(e) in used or not lo + SNAP_MM < x < hi - SNAP_MM:
                    continue
                used.add(id(e))
                o, y = e.other(r), e.across(r, x)
                if not _near(cuts[o], y):
                    insort(cuts[o], y)
                    queue.append((o, y))
    return cuts


def line_groups(beside: Sequence[Beside], fixed: dict[int, Sequence[float]]
                ) -> tuple[list[LineGroup], dict[tuple[int, int], float]]:
    """The groups, and the length of coupling between each two runs that
    :data:`MAX_LINES` left out, strongest first. *fixed*: cuts a run must have (junctions, vias)."""
    beside = [e for e in beside
              if min(abs(e.a1 - e.a0), abs(e.b1 - e.b0)) > 2 * SNAP_MM and e.a != e.b]
    by_run: dict[int, list[Beside]] = defaultdict(list)
    for e in beside:
        by_run[e.a].append(e)
        by_run[e.b].append(e)
    cuts = _cuts(beside, fixed, by_run)
    Piece = tuple[int, int]                    # run, index of its first cut

    def ends(p: Piece) -> tuple[float, float]:
        return cuts[p[0]][p[1]], cuts[p[0]][p[1] + 1]

    # What lies opposite each piece: the strongest where stretches repeat.
    links: dict[tuple[Piece, Piece], tuple[Beside, int]] = {}
    for e in sorted(beside, key=lambda e: -(e.k_l + e.k_c)):
        lo, hi = e.extent(e.a)
        own, opp = cuts[e.a], cuts[e.b]
        for i in range(max(bisect_left(own, lo) - 1, 0), len(own) - 1):
            x0, x1 = own[i], own[i + 1]
            if x0 >= hi:
                break
            if x1 - x0 <= 2 * SNAP_MM or not lo < (x0 + x1) / 2 < hi:
                continue
            y0, y1 = e.across(e.a, x0), e.across(e.a, x1)
            j = bisect_left(opp, (y0 + y1) / 2) - 1
            if not 0 <= j < len(opp) - 1:
                continue
            shared = min(max(y0, y1), opp[j + 1]) - max(min(y0, y1), opp[j])
            if shared < 0.5 * max(abs(y1 - y0), opp[j + 1] - opp[j]):
                continue
            a, b = (e.a, i), (e.b, j)
            if (a, b) not in links and (b, a) not in links:
                links[a, b] = e, 1 if y1 > y0 else -1

    # Strongest first, up to the lines a section can have.
    home: dict[Piece, list[Piece]] = {}
    for a, b in links:
        ga, gb = home.setdefault(a, [a]), home.setdefault(b, [b])
        if ga is not gb and len(ga) + len(gb) <= MAX_LINES:
            ga += gb
            for p in gb:
                home[p] = ga

    inside: dict[int, list[tuple[Piece, Piece, Beside, int]]] = defaultdict(list)
    left_out: dict[tuple[int, int], float] = defaultdict(float)
    for (a, b), (e, way) in links.items():
        if home[a] is home[b]:
            inside[id(home[a])].append((a, b, e, way))
        else:
            x0, x1 = ends(a)
            left_out[min(a[0], b[0]), max(a[0], b[0])] += x1 - x0

    groups = []
    for members in {id(g): g for g in home.values()}.values():
        if len(members) < 2:
            continue
        index = {p: i for i, p in enumerate(members)}
        n = len(members)
        kl, kc = np.eye(n), np.eye(n)
        ways: dict[Piece, list[tuple[Piece, int]]] = defaultdict(list)
        for a, b, e, way in inside[id(members)]:
            i, j = index[a], index[b]
            kl[i, j] = kl[j, i] = e.k_l
            kc[i, j] = kc[j, i] = e.k_c
            ways[a].append((b, way))
            ways[b].append((a, way))
        facing = {members[0]: 1}
        queue = deque(members[:1])
        while queue:
            p = queue.popleft()
            for q, way in ways[p]:
                if q not in facing:
                    facing[q] = facing[p] * way
                    queue.append(q)
        lines = tuple((p[0], *(ends(p) if facing[p] > 0 else ends(p)[::-1])) for p in members)
        groups.append(LineGroup(lines, kl, kc,
                                inside[id(members)][0][2].spacing_mm if n == 2 else 0.0))
    return groups, dict(left_out)
