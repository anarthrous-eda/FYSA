"""The impedance of each stretch of trace, and where it lies on the board.

:func:`fysa.impedance.net_checks` judges a net as a whole, by its average.
A narrow neck, or a pair whose legs spread at a connector, disappears in
that average. Here every net is divided where its impedance changes, for the
board view to colour (:mod:`fysa.viewer.board_colours`):

* **A single trace** divides by layer and width, as the Impedance tab's rows,
  and where ground copper beside it starts, ends or moves.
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
from fysa.side_copper import side_pieces
from fysa.solver2d.board_xsec import Sides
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
    #: Without ground copper beside it; None: as ``z0``.
    z0_alone: float | None = None

    def deviation_pct(self, target: Target | None) -> float | None:
        """From *target*, in %, compared as :func:`fysa.impedance.evaluate`
        does; None with no target."""
        if target is None:
            return None
        z = self.z0
        if target.diff:
            alone = self.z0 if self.z0_alone is None else self.z0_alone
            z = self.zdiff if self.zdiff is not None else 2.0 * alone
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


@dataclass(frozen=True)
class LegPiece:
    """A straight piece of one leg of a pair, with one impedance."""
    layer_id: int
    width_mm: float
    a: tuple[float, float]
    b: tuple[float, float]
    zdiff: float
    #: Smallest and largest distance to the other leg, edge to edge; None
    #: where it is out of reach or on another layer (Zdiff is then twice Z0).
    gap_mm: tuple[float, float] | None
    #: Beside the other leg, not at an angle to it.
    parallel: bool
    k_l: float
    k_c: float
    #: Zdiff at *a* and at *b*, where the distance to the other leg changes
    #: along the piece; None where it is the same all along.
    z_ends: tuple[float, float] | None = None

    @property
    def length_mm(self) -> float:
        return math.dist(self.a, self.b)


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


def _mean_of(run: list[tuple[float, float, float, float]], reach: float
             ) -> tuple[float, tuple[float, float] | None, bool, float, float]:
    """Steps ``(Zdiff, gap, kL, kC)`` as one piece's figures."""
    n = len(run)
    z, gap, kl, kc = zip(*run, strict=True)
    return (sum(z) / n, (min(gap), max(gap)) if max(gap) <= reach else None, False,
            sum(kl) / n, sum(kc) / n)


def _leg_pieces(leg: list[_Chord], other: list[_Chord], coupled: list[tuple],
                z0: Mapping[tuple[int, float], float], curves: CouplingCurves
                ) -> list[LegPiece]:
    """*leg* in pieces of one impedance. *coupled*: its coupled stretches as
    ``(gap, layer, start, end, Zdiff, kL, kC)``."""
    trees: dict[int, tuple[shapely.STRtree, list[_Chord]]] = {}
    for lid in {c.layer_id for c in other}:
        on = [c for c in other if c.layer_id == lid]
        trees[lid] = shapely.STRtree([shapely.LineString([c.a, c.b]) for c in on]), on
    out = []

    def add(c: _Chord, x: float, y: float, z: float, gap: tuple[float, float] | None,
            parallel: bool = False, kl: float = 0.0, kc: float = 0.0,
            z_ends: tuple[float, float] | None = None) -> None:
        out.append(LegPiece(c.layer_id, c.width_mm, c.at(x), c.at(y), z, gap, parallel, kl, kc,
                            z_ends))

    for c in leg:
        free = [(0.0, c.length_mm)]
        # The nearest first: a leg can run beside two stretches of the other.
        for gap, lid, p, q, z, kl, kc in sorted(coupled, key=lambda x: x[0]):
            if lid != c.layer_id or (s0 := c.place(p)) is None or (s1 := c.place(q)) is None:
                continue
            lo, hi = min(s0, s1), max(s0, s1)
            rest = []
            for x, y in free:
                a, b = max(x, lo), min(y, hi)
                if b - a <= 1e-6:
                    rest.append((x, y))
                    continue
                add(c, a, b, z, (gap, gap), True, kl, kc)
                rest += [(u, v) for u, v in ((x, a), (b, y)) if v - u > 1e-6]
            free = rest
        apart = 2.0 * z0[(c.layer_id, c.width_mm)]
        for x, y in free:
            if c.layer_id not in trees:
                add(c, x, y, apart, None)
                continue
            tree, on = trees[c.layer_id]
            cuts = np.linspace(x, y, max(math.ceil((y - x) / STEP_MM), 1) + 1)
            # In the middle of each step for the step's figures, then at the
            # cuts for how the impedance runs from one to the next.
            pts = shapely.points([c.at(s) for s in (*((cuts[:-1] + cuts[1:]) / 2), *cuts)])
            near, dist = tree.query_nearest(pts, return_distance=True, all_matches=False)
            reach = curves.max_gap(c.layer_id)
            at: list[tuple[float, float, float, float]] = []         # z, gap, kL, kC
            for j, d in zip(near[1].tolist(), dist.tolist(), strict=True):
                gap = max(d - (c.width_mm + on[j].width_mm) / 2, 1e-3)
                z, kl, kc = apart, 0.0, 0.0
                if gap <= reach:
                    kl, kc = curves.same_layer(c.layer_id, c.width_mm).at(gap)
                    z = apart * math.sqrt(max(1.0 - kl, 1e-6) / (1.0 + kc))
                at.append((z, gap, kl, kc))
            n = len(cuts) - 1
            steps, z_cut = at[:n], [p[0] for p in at[n:]]
            first = 0
            for i in range(1, n + 1):
                if i == n or abs(steps[i][0] - steps[first][0]) > SAME_Z * steps[first][0]:
                    add(c, float(cuts[first]), float(cuts[i]), *_mean_of(steps[first:i], reach),
                        z_ends=(z_cut[first], z_cut[i]))
                    first = i
    return out


def leg_pieces(board: Board, pair: PairCoupling, net: str,
               z0: Mapping[tuple[int, float], float], curves: CouplingCurves) -> list[LegPiece]:
    """The trace of *net*, one leg of *pair*, divided where the pair's
    impedance changes, trace inside pads included. *z0*: its impedance alone,
    per layer and width; other widths are left out."""
    first = net == pair.positive
    coupled = [(s.spacing_mm, sec.layer_id, *((s.a0, s.a1) if first else (s.v0, s.v1)),
                sec.zdiff, s.k_l, s.k_c) for s, sec in pair.stretches]
    leg = [c for c in _chords(board, net) if (c.layer_id, c.width_mm) in z0]
    return _leg_pieces(leg, _chords(board, pair.negative if first else pair.positive), coupled,
                       z0, curves)


def trace_stretches(board: Board, rows: Iterable[ImpedanceRow],
                    pairs: Iterable[PairCoupling] = ()) -> list[TraceStretch]:
    """The trace of the nets in *rows*, divided where its impedance changes.
    *pairs* are the pairs to give a differential impedance."""
    rows = list(rows)
    z0: dict[str, dict[tuple[int, float], float]] = defaultdict(dict)
    by_sides: dict[tuple[str, int, float, Sides | None], float] = {}
    for r in rows:
        # A pair is solved without the copper beside it.
        z0[r.net][(r.layer_id, r.width_mm)] = r.alone
        for _ln, sides, z in r.parts:
            by_sides[(r.net, r.layer_id, r.width_mm, sides)] = z
    counted = any(sides is not None for _n, _lid, _w, sides in by_sides)
    pads = _pad_areas(board, set(z0))
    out: list[TraceStretch] = []

    def add(net: str, lid: int, width: float, line: BaseGeometry, zdiff: float | None,
            sides: Sides | None = None) -> None:
        shape = shapely.buffer(line, width / 2)
        pad = pads.get((net, lid))
        if pad is not None and shape.intersects(pad):
            line, shape = line.difference(pad), shape.difference(pad)
        if line.length > _MIN_MM and not shape.is_empty:
            alone = z0[net][(lid, width)]
            out.append(TraceStretch(net, lid, width, line, line.length, shape,
                                    by_sides.get((net, lid, width, sides), alone), zdiff, alone))

    done: set[str] = set()
    curves = CouplingCurves(board.stackup)
    for p in pairs:
        for net in (p.positive, p.negative):
            if net not in z0 or net in done:
                continue
            done.add(net)
            for q in leg_pieces(board, p, net, z0[net], curves):
                add(net, q.layer_id, q.width_mm, shapely.LineString([q.a, q.b]), q.zdiff)
    for net in [n for n in z0 if n not in done]:
        lines: dict[tuple[int, float, Sides | None], list] = defaultdict(list)
        for q in side_pieces(board, net, counted):
            lines[(q.layer_id, q.width_mm, q.sides)].append(q.path)
        for (lid, width, sides), parts in lines.items():
            if (lid, width) in z0[net]:
                add(net, lid, width, shapely.MultiLineString(parts), None, sides)
    return out
