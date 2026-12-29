"""The impedance of each stretch of trace, and where it lies on the board.

:func:`fysa.impedance.net_checks` judges a net as a whole, by its average.
A narrow neck, or a pair whose legs spread at a connector, disappears in
that average. Here every net is divided where its impedance changes, for the
board view to colour (:mod:`fysa.viewer.board_colours`):

* **A single trace** divides by layer and width, as the Impedance tab's rows.
* **A differential pair** divides also by the distance between its legs. A
  stretch where they run side by side has the differential impedance the
  field solver gives at its gap (:func:`fysa.impedance.pair_coupling`).
  Where they don't run parallel (they spread towards a part, or one goes
  round the outside of a bend) the distance to the other leg is measured
  every :data:`STEP_MM`, and gives the impedance through the coupling curves
  of :mod:`fysa.solver2d.coupling_xsec`: near the coupled value at a bend,
  rising to twice Z0 as the legs part. The path plot on the Impedance tab
  takes twice Z0 for all of such a stretch.

Trace inside a pad is left out: the copper there is the pad's, which has no
target. No stretch is too short to count.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

from fysa.board import Board
from fysa.coupling import _ARC_STEP_DEG
from fysa.impedance import WIDTH_ROUND, ImpedanceRow, PairCoupling
from fysa.solver2d.coupling_xsec import CouplingCurves
from fysa.targets import Target

#: How finely the distance between two legs that aren't parallel is measured.
STEP_MM = 0.05
#: Neighbouring steps whose impedances differ by less than this are one stretch.
SAME_Z = 0.01
_MIN_MM = 1e-3
_ON_LINE_MM = 2e-3


@dataclass(frozen=True)
class TraceStretch:
    """Trace of one net with one impedance (not always in one piece)."""
    net: str
    layer_id: int
    width_mm: float
    #: The centre-line outside the pads, and its length.
    line: BaseGeometry
    length_mm: float
    #: The copper to colour.
    shape: BaseGeometry
    z0: float
    #: With the pair's other leg where it is; None for a net with no pair.
    zdiff: float | None = None

    def deviation_pct(self, target: Target | None) -> float | None:
        """From *target*, in %, compared as :func:`fysa.impedance.evaluate`
        does; None with no target."""
        if target is None:
            return None
        z = self.z0
        if target.diff:
            z = self.zdiff if self.zdiff is not None else 2.0 * self.z0
        return (z - target.z_ohm) / target.z_ohm * 100.0


@dataclass(frozen=True)
class _Chord:
    """A straight piece of a trace."""
    layer_id: int
    width_mm: float
    a: tuple[float, float]
    b: tuple[float, float]

    @property
    def length_mm(self) -> float:
        return math.dist(self.a, self.b)

    def at(self, s: float) -> tuple[float, float]:
        u = s / self.length_mm
        return (self.a[0] + u * (self.b[0] - self.a[0]), self.a[1] + u * (self.b[1] - self.a[1]))

    def place(self, p: tuple[float, float]) -> float | None:
        """How far along it *p* lies, or None when it isn't on it."""
        ln = self.length_mm
        ux, uy = (self.b[0] - self.a[0]) / ln, (self.b[1] - self.a[1]) / ln
        dx, dy = p[0] - self.a[0], p[1] - self.a[1]
        s = dx * ux + dy * uy
        if abs(dy * ux - dx * uy) > _ON_LINE_MM or not -_ON_LINE_MM <= s <= ln + _ON_LINE_MM:
            return None
        return min(max(s, 0.0), ln)


def _chords(board: Board, net: str) -> list[_Chord]:
    """The net's trace as straight pieces, cut as the coupling scan cuts it."""
    out = []
    for (name, lid), runs in board.traces.items():
        if name != net:
            continue
        for t in runs:
            for s in t.segments:
                pts = [(p.x, p.y) for p in s.points(step_deg=_ARC_STEP_DEG)]
                out += [_Chord(lid, round(s.width_mm, WIDTH_ROUND), a, b)
                        for a, b in zip(pts, pts[1:], strict=False) if math.dist(a, b) > 1e-6]
    return out


def _pad_areas(board: Board, nets: set[str]) -> dict[tuple[str, int], BaseGeometry]:
    """The pads of each net on each copper layer."""
    from fysa.geometry.altium_geometry import _pad_on_layer, _pad_polygon
    found: dict[tuple[str, int], list[BaseGeometry]] = defaultdict(list)
    for pad in board.extract.pads:
        if pad.net_index < 0 or board.net_name(pad.net_index) not in nets:
            continue
        for c in board.stackup.copper:
            if _pad_on_layer(pad, c.layer_id):
                shape = _pad_polygon(pad, c.layer_id)
                if shape is not None and not shape.is_empty:
                    found[(board.net_name(pad.net_index), c.layer_id)].append(shape)
    return {k: shapely.union_all(v) for k, v in found.items()}


def _leg_pieces(leg: list[_Chord], other: list[_Chord], coupled: list[tuple],
                z0: Mapping[tuple[int, float], float], curves: CouplingCurves
                ) -> list[tuple[_Chord, float, float, float]]:
    """*leg* as ``(chord, from, to, Zdiff)``. *coupled*: its coupled
    stretches as ``(gap, layer, start, end, Zdiff)``."""
    trees: dict[int, tuple[shapely.STRtree, list[_Chord]]] = {}
    for lid in {c.layer_id for c in other}:
        on = [c for c in other if c.layer_id == lid]
        trees[lid] = shapely.STRtree([shapely.LineString([c.a, c.b]) for c in on]), on
    out = []
    for c in leg:
        free = [(0.0, c.length_mm)]
        # The nearest first: a leg can run beside two stretches of the other.
        for _gap, lid, p, q, z in sorted(coupled, key=lambda x: x[0]):
            if lid != c.layer_id or (s0 := c.place(p)) is None or (s1 := c.place(q)) is None:
                continue
            lo, hi = min(s0, s1), max(s0, s1)
            rest = []
            for x, y in free:
                a, b = max(x, lo), min(y, hi)
                if b - a <= 1e-6:
                    rest.append((x, y))
                    continue
                out.append((c, a, b, z))
                rest += [(u, v) for u, v in ((x, a), (b, y)) if v - u > 1e-6]
            free = rest
        apart = 2.0 * z0[(c.layer_id, c.width_mm)]
        for x, y in free:
            if c.layer_id not in trees:
                out.append((c, x, y, apart))
                continue
            tree, on = trees[c.layer_id]
            cuts = np.linspace(x, y, max(math.ceil((y - x) / STEP_MM), 1) + 1)
            pts = shapely.points([c.at((a + b) / 2) for a, b in zip(cuts, cuts[1:], strict=False)])
            near, dist = tree.query_nearest(pts, return_distance=True, all_matches=False)
            start, zs = float(cuts[0]), []
            for i, (j, d) in enumerate(zip(near[1].tolist(), dist.tolist(), strict=True)):
                gap = max(d - (c.width_mm + on[j].width_mm) / 2, 1e-3)
                z = apart
                if gap <= curves.max_gap(c.layer_id):
                    kl, kc = curves.same_layer(c.layer_id, c.width_mm).at(gap)
                    z = apart * math.sqrt(max(1.0 - kl, 1e-6) / (1.0 + kc))
                if zs and abs(z - zs[0]) > SAME_Z * zs[0]:
                    out.append((c, start, float(cuts[i]), sum(zs) / len(zs)))
                    start, zs = float(cuts[i]), []
                zs.append(z)
            out.append((c, start, y, sum(zs) / len(zs)))
    return out


def trace_stretches(board: Board, rows: Iterable[ImpedanceRow],
                    pairs: Iterable[PairCoupling] = ()) -> list[TraceStretch]:
    """The trace of the nets in *rows*, divided where its impedance changes.
    *pairs* are the pairs to give a differential impedance."""
    rows = list(rows)
    z0: dict[str, dict[tuple[int, float], float]] = defaultdict(dict)
    for r in rows:
        z0[r.net][(r.layer_id, r.width_mm)] = r.z0
    pads = _pad_areas(board, set(z0))
    out: list[TraceStretch] = []

    def add(net: str, lid: int, width: float, line: BaseGeometry, zdiff: float | None) -> None:
        shape = shapely.buffer(line, width / 2)
        pad = pads.get((net, lid))
        if pad is not None and shape.intersects(pad):
            line, shape = line.difference(pad), shape.difference(pad)
        if line.length > _MIN_MM and not shape.is_empty:
            out.append(TraceStretch(net, lid, width, line, line.length, shape,
                                    z0[net][(lid, width)], zdiff))

    done: set[str] = set()
    curves = CouplingCurves(board.stackup)
    for p in pairs:
        for net, partner, i in ((p.positive, p.negative, 0), (p.negative, p.positive, 1)):
            if net not in z0 or net in done:
                continue
            done.add(net)
            coupled = [(s.spacing_mm, sec.layer_id, *((s.a0, s.a1) if i == 0 else (s.v0, s.v1)),
                        sec.zdiff) for s, sec in p.stretches]
            leg = [c for c in _chords(board, net) if (c.layer_id, c.width_mm) in z0[net]]
            for c, a, b, z in _leg_pieces(leg, _chords(board, partner), coupled, z0[net], curves):
                add(net, c.layer_id, c.width_mm, shapely.LineString([c.at(a), c.at(b)]), z)
    lines: dict[tuple[str, int, float], list] = defaultdict(list)
    for (net, lid), runs in board.traces.items():
        if net in z0 and net not in done:
            for t in runs:
                for s in t.segments:
                    if s.length_mm > _MIN_MM:
                        lines[(net, lid, round(s.width_mm, WIDTH_ROUND))].append(
                            [(q.x, q.y) for q in s.points()])
    for (net, lid, width), parts in lines.items():
        if (lid, width) in z0[net]:
            add(net, lid, width, shapely.MultiLineString(parts), None)
    return out
