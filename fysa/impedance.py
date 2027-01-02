"""Impedance of every routed trace on the board.

Groups each net's routing by (layer, width), solves each distinct
(layer, width) once with the 2D field solver
(:func:`fysa.solver2d.board_xsec.trace_impedance`), and reports the
impedance against the routed length at that width. The reference planes are
the adjacent copper layers (see :mod:`fysa.solver2d.board_xsec`). Ground or
supply copper poured beside a trace on its own layer
(:mod:`fysa.side_copper`) is solved with it: the impedance is then the mean
over the length, and a single-ended target is judged on each part of it.
Differential targets are judged without that copper.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shapely import LineString, STRtree

from fysa.board import NET_SIGNAL, Board
from fysa.side_copper import lengths_by_sides, mean_impedance, side_pieces
from fysa.solver2d.batch import run_all
from fysa.solver2d.board_xsec import Sides, TraceImpedance, trace_impedance
from fysa.targets import Target

if TYPE_CHECKING:
    from fysa.coupling import Stretch
    from fysa.sim.channel import PairSection

#: Widths closer than this are the same width (mm).
WIDTH_ROUND = 4


@dataclass(frozen=True, slots=True)
class ImpedanceRow:
    net: str
    layer_id: int
    layer: str
    width_mm: float
    length_mm: float
    kind: str
    refs: tuple[str, ...]
    z0: float
    eps_eff: float
    delay_ps_per_mm: float
    #: Typical deviation of ``z0`` and what it rests on (fysa.accuracy).
    accuracy_pct: float = 0.5
    accuracy_level: str = "field solver"
    #: Without the copper beside it on its own layer; None: as ``z0``.
    z0_alone: float | None = None
    #: The length by the ground copper beside it: ``(mm, copper, Z0)``.
    parts: tuple[tuple[float, Sides | None, float], ...] = ()

    @property
    def alone(self) -> float:
        return self.z0 if self.z0_alone is None else self.z0_alone

    @property
    def beside_mm(self) -> float:
        """The length with ground or supply copper close beside it."""
        return sum(ln for ln, sides, _z in self.parts if sides is not None)

    @property
    def z_range(self) -> tuple[float, float]:
        z = [z for _ln, _sides, z in self.parts] or [self.z0]
        return min(z), max(z)

    @property
    def references(self) -> str:
        """The reference planes, and the trace's own layer where it counts."""
        return " / ".join((*self.refs, *(["same layer"] if self.beside_mm > 0 else [])))

    @property
    def delay_ps(self) -> float:
        return self.delay_ps_per_mm * self.length_mm

    @property
    def accuracy(self) -> str:
        return f"{self.accuracy_level} ±{self.accuracy_pct:g} %"


def routed_widths(board: Board, nets: Iterable[str] | None = None
                  ) -> dict[tuple[str, int, float], float]:
    """Routed length per (net, layer id, width)."""
    wanted = set(nets) if nets is not None else None
    out: dict[tuple[str, int, float], float] = defaultdict(float)
    for (net, lid), runs in board.traces.items():
        if wanted is not None and net not in wanted:
            continue
        if wanted is None and board.net_role(net) != NET_SIGNAL:
            continue
        for t in runs:
            for s in t.segments:
                out[(net, lid, round(s.width_mm, WIDTH_ROUND))] += s.length_mm
    # A zero-length track (a copper dot) carries no line.
    return {k: v for k, v in out.items() if v > 1e-3}


def impedance_rows(board: Board, nets: Iterable[str] | None = None,
                   progress: Callable[[int, int], None] | None = None, *,
                   sides: bool = True) -> list[ImpedanceRow]:
    """One row per (net, layer, width) of routed signal copper (or of
    *nets*), with the impedance of that cross-section. Ground copper beside a
    trace is counted with *sides*, where the board's copper is attached.
    ``progress(done, total)`` is called after each distinct solve."""
    lengths = routed_widths(board, nets)
    st = board.stackup
    beside = {(net, *key): got for net in {n for n, _lid, _w in lengths}
              for key, got in lengths_by_sides(side_pieces(board, net, sides)).items()}
    combos = list(dict.fromkeys(
        (lid, w, q) for net, lid, w in sorted(lengths)
        for q in (None, *beside.get((net, lid, w), ()))))
    solved: dict[tuple[int, float, Sides | None], TraceImpedance] = dict(zip(
        combos, run_all([lambda k=k: trace_impedance(st, *k) for k in combos], progress),
        strict=True))
    names = {c.layer_id: c.name for c in st.copper}
    rows = []
    for (net, lid, w), length in sorted(lengths.items()):
        alone = solved[(lid, w, None)]
        parts = [(ln, q, solved[(lid, w, q)])
                 for q, ln in beside.get((net, lid, w), {None: length}).items()]
        z = mean_impedance([(ln, one) for ln, _q, one in parts])
        rows.append(ImpedanceRow(net=net, layer_id=lid, layer=names.get(lid, str(lid)),
                                 width_mm=w, length_mm=length, kind=z.kind, refs=z.refs,
                                 z0=z.z0, eps_eff=z.eps_eff,
                                 delay_ps_per_mm=z.delay_ps_per_mm,
                                 accuracy_pct=z.accuracy_pct,
                                 accuracy_level=z.accuracy_level, z0_alone=alone.z0,
                                 parts=tuple((ln, q, one.z0) for ln, q, one in parts)))
    return rows


# --- against targets ---------------------------------------------------------------

PASS = "PASS"
FAIL = "FAIL"
UNCHECKED = "UNCHECKED"
#: Share of the length that has to be on target.
WITHIN_OK = 0.95


@dataclass(frozen=True, slots=True)
class RowCheck:
    """One impedance row against its net's target."""
    target: Target | None
    #: The impedance compared: Z0, or Zdiff for a differential target.
    z: float
    is_diff: bool
    #: False for a differential target where this layer has no coupled
    #: stretch (Zdiff is then twice Z0: the legs run apart).
    coupled: bool
    dev_pct: float | None
    status: str
    #: The share of the row's length inside the tolerance. It is not all or
    #: nothing where copper beside the trace comes and goes.
    within: float = 0.0


@dataclass(frozen=True)
class PairCoupling:
    """A declared pair's coupled stretches, each with its impedance."""
    positive: str
    negative: str
    #: The scan's stretches (``a0``/``a1`` on the positive leg, ``v0``/``v1``
    #: on the negative) with their cross-sections.
    stretches: tuple[tuple[Stretch, PairSection], ...]


def pair_coupling(board: Board, nets: Iterable[str],
                  progress: Callable[[int, int], None] | None = None) -> list[PairCoupling]:
    """The coupled stretches of every declared pair with a leg in *nets*,
    from the field solver at each stretch's measured gap."""
    from fysa.importers.netclasses import design_classes
    from fysa.sim.channel import pair_sections, pair_stretches
    wanted = set(nets)
    pairs = [p for p in design_classes(board).diff_pairs
             if (p.positive in wanted or p.negative in wanted)
             and p.positive in board.nets and p.negative in board.nets]
    out = []
    for i, p in enumerate(pairs):
        try:
            found = tuple((s, sec) for s in pair_stretches(board, p.positive, p.negative)
                          for sec in pair_sections(board, [s]))
        except Exception:  # noqa: BLE001 - one bad pair must not stop the table
            found = ()
        out.append(PairCoupling(p.positive, p.negative, found))
        if progress is not None:
            progress(i + 1, len(pairs))
    return out


@dataclass(frozen=True, slots=True)
class PairGap:
    """The edge-to-edge gap a pair is routed at on one layer."""
    #: The gap over the most length, and the smallest and largest found (mm).
    gap_mm: float
    min_mm: float
    max_mm: float


def routed_pair_gap(board: Board, net: str, partner: str, layer_id: int,
                    width_mm: float) -> PairGap | None:
    """The gap between *net*'s trace *width_mm* wide on *layer_id* and its
    *partner* beside it, or None where they are not coupled there. Measured
    from the copper alone, as the coupling scan does (parallel pieces within
    its reach), with no field solve."""
    from fysa.coupling import _ARC_STEP_DEG, ScanSettings, Seg, _overlap
    from fysa.solver2d.coupling_xsec import CouplingCurves

    def segs(name: str) -> list[Seg]:
        out = []
        for t in board.traces.get((name, layer_id), ()):
            for s in t.segments:
                pts = s.points(step_deg=_ARC_STEP_DEG)
                out += [Seg(name, name, layer_id, a.x, a.y, b.x, b.y, s.width_mm)
                        for a, b in zip(pts, pts[1:], strict=False)]
        return out

    settings = ScanSettings()
    cos_tol = math.cos(math.radians(settings.angle_deg))
    legs = [s for s in segs(net) if abs(s.width_mm - width_mm) < 10.0 ** -WIDTH_ROUND]
    others = segs(partner)
    if not legs or not others:
        return None
    reach = CouplingCurves(board.stackup).max_gap(layer_id)
    tree = STRtree([LineString([(s.ax, s.ay), (s.bx, s.by)]) for s in others])
    # By gap to the nearest micrometre: [length, length x gap].
    found: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for a in legs:
        near = LineString([(a.ax, a.ay), (a.bx, a.by)]).buffer(reach + a.width_mm)
        for j in tree.query(near):
            v = others[int(j)]
            ov = _overlap(a, v, cos_tol)
            if ov is None or ov[0] < settings.min_length_mm:
                continue
            gap = ov[1] - (a.width_mm + v.width_mm) / 2
            if 0 < gap <= reach:
                e = found[round(gap * 1000)]
                e[0] += ov[0]
                e[1] += ov[0] * gap
    if not found:
        return None
    gaps = {k: total / length for k, (length, total) in found.items()}
    main = max(found, key=lambda k: (round(found[k][0], 3), -k))
    return PairGap(gaps[main], min(gaps.values()), max(gaps.values()))


def zdiff_by_layer(pairs: Iterable[PairCoupling]) -> dict[tuple[str, int], float]:
    """Length-weighted differential impedance per (net, layer) of the pairs'
    coupled stretches."""
    out: dict[tuple[str, int], float] = {}
    for p in pairs:
        by_layer: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for _s, sec in p.stretches:
            by_layer[sec.layer_id].append((sec.length_mm, sec.zdiff))
        for lid, items in by_layer.items():
            total = sum(ln for ln, _ in items)
            if total > 0:
                z = sum(ln * zd for ln, zd in items) / total
                out[(p.positive, lid)] = out[(p.negative, lid)] = z
    return out


def pair_zdiff(board: Board, nets: Iterable[str],
               progress: Callable[[int, int], None] | None = None
               ) -> dict[tuple[str, int], float]:
    """:func:`zdiff_by_layer` of every declared pair with a leg in *nets*."""
    return zdiff_by_layer(pair_coupling(board, nets, progress))


def evaluate(rows: list[ImpedanceRow], targets: Mapping[str, Target],
             zdiff: Mapping[tuple[str, int], float] | None = None) -> list[RowCheck]:
    """Each row against its net's target (``UNCHECKED`` with none)."""
    zdiff = zdiff or {}
    out = []
    for r in rows:
        t = targets.get(r.net)
        if t is None:
            out.append(RowCheck(None, r.z0, False, True, None, UNCHECKED))
            continue
        if t.diff:
            zd = zdiff.get((r.net, r.layer_id))
            z, coupled = (zd, True) if zd is not None else (2.0 * r.alone, False)
        else:
            z, coupled = r.z0, True
        def on(x: float, t: Target = t) -> bool:
            return abs((x - t.z_ohm) / t.z_ohm * 100.0) <= t.tol_pct
        dev = (z - t.z_ohm) / t.z_ohm * 100.0
        parts = [(ln, zp) for ln, _sides, zp in r.parts] if not t.diff and r.parts else [(1.0, z)]
        within = sum(ln for ln, zp in parts if on(zp)) / sum(ln for ln, _zp in parts)
        out.append(RowCheck(t, z, t.diff, coupled, dev, PASS if within >= WITHIN_OK else FAIL,
                            within))
    return out


@dataclass(frozen=True, slots=True)
class NetCheck:
    """A net's routing against its target, over all its rows."""
    net: str
    length_mm: float
    #: Length-weighted mean deviation, and the share of length in tolerance.
    dev_pct: float | None
    within: float
    status: str


def net_checks(rows: list[ImpedanceRow], checks: list[RowCheck]) -> dict[str, NetCheck]:
    """Per net: the length-weighted deviation from its target and the share
    of its length inside the tolerance. A net fails when more than 5 % of
    its routed length is outside (short necks at pads and vias are let
    through)."""
    acc: dict[str, list[tuple[float, RowCheck]]] = defaultdict(list)
    for r, c in zip(rows, checks, strict=True):
        acc[r.net].append((r.length_mm, c))
    out: dict[str, NetCheck] = {}
    for net, items in acc.items():
        total = sum(ln for ln, _ in items)
        judged = [(ln, c) for ln, c in items if c.dev_pct is not None]
        if not judged or total <= 0:
            out[net] = NetCheck(net, total, None, 0.0, UNCHECKED)
            continue
        dev = sum(ln * (c.dev_pct or 0.0) for ln, c in judged) / sum(ln for ln, _ in judged)
        within = sum(ln * c.within for ln, c in judged) / total
        out[net] = NetCheck(net, total, dev, within, PASS if within >= WITHIN_OK else FAIL)
    return out
