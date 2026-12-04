"""Routed traces as centre-lines with widths, per net and copper layer.

Takes the importer's tracks and arcs and keeps only routing:

- pour artwork is dropped (polygon outlines, and the strokes of a hatched
  pour, which are copper but not traces);
- keepouts, unnetted copper and copper on non-copper layers are dropped;
- copper owned by a footprint (pad shapes drawn as tracks) is dropped.

Segments that share an endpoint are chained into :class:`Trace` runs. A run
ends at a branch (three or more segments meeting), a dead end, or a pad or
via that is not on the line. A T-junction that lands mid-segment is not split,
so such a run is reported as two runs that touch.

Arcs follow FYPA's convention: angles in degrees, swept counter-clockwise
from ``start_angle_deg`` to ``end_angle_deg`` (mod 360), in the Y-up frame.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from fysa.importers.altium.extract import (
    NO_NET,
    NO_POLYGON,
    ExtractedProject,
    Pt2D,
    RawArc,
    RawTrack,
)

#: Endpoints closer than this are the same point (mm).
JOIN_TOL_MM = 1e-3


@dataclass(frozen=True, slots=True)
class Segment:
    """A straight or arc piece of centre-line, from :attr:`a` to :attr:`b`.

    For an arc, ``center``/``radius_mm`` are set and ``sweep_deg`` is the
    signed sweep from ``a`` to ``b`` (positive = counter-clockwise)."""
    a: Pt2D
    b: Pt2D
    width_mm: float
    center: Pt2D | None = None
    radius_mm: float = 0.0
    sweep_deg: float = 0.0

    @property
    def is_arc(self) -> bool:
        return self.center is not None

    @property
    def length_mm(self) -> float:
        if self.center is not None:
            return self.radius_mm * math.radians(abs(self.sweep_deg))
        return math.hypot(self.b.x - self.a.x, self.b.y - self.a.y)

    def reversed(self) -> Segment:
        return Segment(a=self.b, b=self.a, width_mm=self.width_mm,
                       center=self.center, radius_mm=self.radius_mm,
                       sweep_deg=-self.sweep_deg)

    def points(self, step_deg: float = 10.0) -> list[Pt2D]:
        """``a``, then points along an arc every ``step_deg``, then ``b``."""
        if self.center is None:
            return [self.a, self.b]
        a0 = math.atan2(self.a.y - self.center.y, self.a.x - self.center.x)
        n = max(1, math.ceil(abs(self.sweep_deg) / step_deg))
        out = [self.a]
        for i in range(1, n):
            t = a0 + math.radians(self.sweep_deg) * i / n
            out.append(Pt2D(self.center.x + self.radius_mm * math.cos(t),
                            self.center.y + self.radius_mm * math.sin(t)))
        out.append(self.b)
        return out


@dataclass(frozen=True, slots=True)
class Trace:
    """A chained run of segments on one net and layer, end to end."""
    net: str
    layer_id: int
    segments: tuple[Segment, ...]

    @property
    def length_mm(self) -> float:
        return sum(s.length_mm for s in self.segments)

    @property
    def widths_mm(self) -> tuple[float, ...]:
        """Distinct widths along the run, in order of first appearance,
        to 0.1 µm (Altium stores mils, so 1 mm reads back as 1.000001)."""
        seen: list[float] = []
        for s in self.segments:
            w = round(s.width_mm, 4)
            if w not in seen:
                seen.append(w)
        return tuple(seen)

    @property
    def start(self) -> Pt2D:
        return self.segments[0].a

    @property
    def end(self) -> Pt2D:
        return self.segments[-1].b

    @property
    def is_closed(self) -> bool:
        return _key(self.start) == _key(self.end) and len(self.segments) > 1


def _is_routing(prim: RawTrack | RawArc, copper: set[int]) -> bool:
    return (prim.net_index != NO_NET
            and not prim.is_keepout
            and not prim.is_polygon_outline
            and prim.polygon_index == NO_POLYGON
            # RawArc carries no component index (FYPA does not record one).
            and getattr(prim, "component_index", -1) < 0
            and prim.layer_id in copper
            and prim.width_mm > 0.0)


def _arc_segment(a: RawArc) -> Segment:
    sweep = (a.end_angle_deg - a.start_angle_deg) % 360.0
    if sweep == 0.0:
        sweep = 360.0
    t0, t1 = math.radians(a.start_angle_deg), math.radians(a.end_angle_deg)
    c, r = a.center, a.radius_mm
    return Segment(a=Pt2D(c.x + r * math.cos(t0), c.y + r * math.sin(t0)),
                   b=Pt2D(c.x + r * math.cos(t1), c.y + r * math.sin(t1)),
                   width_mm=a.width_mm, center=c, radius_mm=r, sweep_deg=sweep)


def _key(p: Pt2D) -> tuple[int, int]:
    return (round(p.x / JOIN_TOL_MM), round(p.y / JOIN_TOL_MM))


def chain_segments(segments: list[Segment]) -> list[list[Segment]]:
    """Group segments into runs joined end to end at degree-2 points."""
    ends: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, s in enumerate(segments):
        ends[_key(s.a)].append(i)
        ends[_key(s.b)].append(i)
    used = [False] * len(segments)

    def walk(start_key: tuple[int, int], first: int) -> list[Segment]:
        run: list[Segment] = []
        key, i = start_key, first
        while True:
            used[i] = True
            s = segments[i]
            if _key(s.a) != key:
                s = s.reversed()
            run.append(s)
            key = _key(s.b)
            nxt = [j for j in ends[key] if not used[j]]
            if len(ends[key]) != 2 or not nxt:
                return run
            i = nxt[0]

    runs: list[list[Segment]] = []
    # Start at run ends (dead ends and branch points) first...
    for key, idx in ends.items():
        if len(idx) == 2:
            continue
        for i in idx:
            if not used[i]:
                runs.append(walk(key, i))
    # ...then whatever is left is closed loops.
    for i, s in enumerate(segments):
        if not used[i]:
            runs.append(walk(_key(s.a), i))
    return runs


def extract_traces(proj: ExtractedProject,
                   copper_layer_ids: set[int] | None = None,
                   net_names: Sequence[str] | None = None,
                   ) -> dict[tuple[str, int], list[Trace]]:
    """Traces keyed by ``(net name, layer id)``, each list longest first.

    ``net_names`` gives the name per net index (default: the design's own
    names, which need not be unique)."""
    names = (list(net_names) if net_names is not None
             else [n.name for n in proj.nets])

    def name_of(i: int) -> str:
        return names[i] if 0 <= i < len(names) else ""

    copper = (set(copper_layer_ids) if copper_layer_ids is not None
              else set(proj.enabled_copper_layer_ids()))
    groups: dict[tuple[str, int], list[Segment]] = defaultdict(list)
    for t in proj.tracks:
        if _is_routing(t, copper):
            groups[(name_of(t.net_index), t.layer_id)].append(
                Segment(a=t.a, b=t.b, width_mm=t.width_mm))
    for a in proj.arcs:
        if _is_routing(a, copper) and a.radius_mm > 0.0:
            groups[(name_of(a.net_index), a.layer_id)].append(_arc_segment(a))
    out: dict[tuple[str, int], list[Trace]] = {}
    for (net, lid), segs in sorted(groups.items()):
        runs = [Trace(net=net, layer_id=lid, segments=tuple(r))
                for r in chain_segments(segs)]
        runs.sort(key=lambda tr: -tr.length_mm)
        out[(net, lid)] = runs
    return out
