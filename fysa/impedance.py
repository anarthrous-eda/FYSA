"""Impedance of every routed trace on the board.

Groups each net's routing by (layer, width), solves each distinct
(layer, width) once with the 2D field solver
(:func:`fysa.solver2d.board_xsec.trace_impedance`), and reports the
impedance against the routed length at that width. The reference planes are
the adjacent copper layers (see :mod:`fysa.solver2d.board_xsec`).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fysa.board import NET_SIGNAL, Board
from fysa.targets import Target
from fysa.solver2d.board_xsec import TraceImpedance, trace_impedance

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
                   progress: Callable[[int, int], None] | None = None) -> list[ImpedanceRow]:
    """One row per (net, layer, width) of routed signal copper (or of
    *nets*), with the impedance of that cross-section. ``progress(done,
    total)`` is called after each distinct solve."""
    lengths = routed_widths(board, nets)
    st = board.stackup
    combos = sorted({(lid, w) for (_, lid, w) in lengths})
    solved: dict[tuple[int, float], TraceImpedance] = {}
    for i, (lid, w) in enumerate(combos):
        solved[(lid, w)] = trace_impedance(st, lid, w)
        if progress is not None:
            progress(i + 1, len(combos))
    names = {c.layer_id: c.name for c in st.copper}
    rows = []
    for (net, lid, w), length in sorted(lengths.items()):
        z = solved[(lid, w)]
        rows.append(ImpedanceRow(net=net, layer_id=lid, layer=names.get(lid, str(lid)),
                                 width_mm=w, length_mm=length, kind=z.kind, refs=z.refs,
                                 z0=z.z0, eps_eff=z.eps_eff,
                                 delay_ps_per_mm=z.delay_ps_per_mm,
                                 accuracy_pct=z.accuracy_pct,
                                 accuracy_level=z.accuracy_level))
    return rows


# --- against targets ---------------------------------------------------------------

PASS = "PASS"
FAIL = "FAIL"
UNCHECKED = "UNCHECKED"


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
            z, coupled = (zd, True) if zd is not None else (2.0 * r.z0, False)
        else:
            z, coupled = r.z0, True
        dev = (z - t.z_ohm) / t.z_ohm * 100.0
        out.append(RowCheck(t, z, t.diff, coupled, dev,
                            PASS if abs(dev) <= t.tol_pct else FAIL))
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
        within = sum(ln for ln, c in judged if c.status == PASS) / total
        out[net] = NetCheck(net, total, dev, within, PASS if within >= 0.95 else FAIL)
    return out
