"""Orthogonal schematic routing in scene units, independent of Qt painting."""
from __future__ import annotations

from heapq import heappop, heappush
from itertools import pairwise

Point = tuple[float, float]
Rect = tuple[float, float, float, float]
Segment = tuple[Point, Point]


def _tidy(points: list[Point]) -> list[Point]:
    """Remove duplicate points and redundant bends in a rectilinear path."""
    result = []
    for p in points:
        if result and p == result[-1]:
            continue
        if len(result) > 1 and any(result[-2][i] == result[-1][i] == p[i] for i in (0, 1)):
            result.pop()
        result.append(p)
    return result


def intersection(s: Segment, t: Segment) -> Point | None:
    """Where two perpendicular segments meet, including a T or corner."""
    (x, y), (xx, yy) = s
    (u, v), (uu, vv) = t
    if (x == xx) == (u == uu):
        return None
    if x == xx:
        return intersection(t, s)
    if min(x, xx) <= u <= max(x, xx) and min(v, vv) <= y <= max(v, vv):
        return u, y
    return None


class Router:
    """Reserve both horizontal and vertical tracks, routing short wires first.

    Each endpoint has a straight lead to the edge of its symbol's keep-out.
    Try the ordinary direct/dogleg route first. For obstructions search a
    sparse grid along the edges of the symbols and beside occupied tracks.
    """

    def __init__(self, boxes: list[Rect]):
        self.boxes = boxes
        self.tracks: list[Segment] = []

    def _cost(self, a: Point, b: Point) -> int | None:
        x, y = a
        u, v = b
        left, right = sorted((x, u))
        top, bottom = sorted((y, v))
        if any(left < r and right > l and top < d and bottom > t
               for l, t, r, d in self.boxes):
            return None
        cost = 0
        for track in self.tracks:
            (sx, sy), (ex, ey) = track
            if x == u == sx == ex and bottom > min(sy, ey) and top < max(sy, ey):
                return None
            if y == v == sy == ey and right > min(sx, ex) and left < max(sx, ex):
                return None
            pt = intersection((a, b), track)
            if pt is not None:
                # A bend touching another bend looks like a connection.
                cost += 1500 if pt in track else 260
        return cost

    def route(self, a: Point, start: Point, end: Point, b: Point, *,
              offset: float = 0.0) -> list[Point]:
        mid = (start[0] + end[0]) / 2
        if offset and start[1] != end[1]:
            # Upper conductors turn later when descending, earlier when
            # ascending. Reversing the stored wire must give the same bend.
            descending = (end[0] - start[0]) * (end[1] - start[1]) > 0
            lo, hi = sorted((start[0], end[0]))
            mid = min(hi, max(lo, mid + (offset if descending else -offset)))
        simple = _tidy([start, (mid, start[1]), (mid, end[1]), end])
        if any(self._cost(p, q) != 0 for p, q in pairwise(simple)):
            simple = self._search(start, end) or simple
        result = _tidy([a, *simple, b])
        self.tracks.extend(pairwise(result))
        return result

    def _search(self, start: Point, end: Point) -> list[Point]:
        """A* on orthogonal tracks. Keep direction in the state for bend cost."""
        xs = {start[0], end[0]}
        ys = {start[1], end[1]}
        for l, t, r, d in self.boxes:
            xs.update((l, r))
            ys.update((t, d))
        for (x, y), (u, _) in self.tracks:
            if x == u:
                xs.update((x - 12, x + 12))
            else:
                ys.update((y - 12, y + 12))
        xs.update((min(xs) - 16, max(xs) + 16))
        ys.update((min(ys) - 16, max(ys) + 16))
        xx, yy = sorted(xs), sorted(ys)
        first = (xx.index(start[0]), yy.index(start[1]), 0)
        queue = [(0.0, 0.0, first)]
        distances = {first: 0.0}
        previous = {}
        while queue:
            _, cost, state = heappop(queue)
            if cost > distances[state]:
                continue
            i, j, vertical = state
            p = xx[i], yy[j]
            if p == end:
                path = [p]
                while state in previous:
                    state = previous[state]
                    path.append((xx[state[0]], yy[state[1]]))
                return path[::-1]
            for m, n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if not (0 <= m < len(xx) and 0 <= n < len(yy)):
                    continue
                q = xx[m], yy[n]
                key = (m, n, int(i == m))
                bend = 30 if vertical != key[2] else 0
                distance = cost + abs(p[0] - q[0]) + abs(p[1] - q[1]) + bend
                if distance >= distances.get(key, float("inf")):
                    continue
                penalty = self._cost(p, q)
                if penalty is None:
                    continue
                distance += penalty
                if distance < distances.get(key, float("inf")):
                    distances[key] = distance
                    previous[key] = state
                    remaining = abs(q[0] - end[0]) + abs(q[1] - end[1])
                    heappush(queue, (distance + remaining, distance, key))
        # A manually placed block may cover a pin completely. Keep the
        # electrical connection visible even if there is no free passage.
        return []
