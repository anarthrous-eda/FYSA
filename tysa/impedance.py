"""Impedance of every routed trace on the board.

Groups each net's routing by (layer, width), solves each distinct
(layer, width) once with the 2D field solver
(:func:`tysa.solver2d.board_xsec.trace_impedance`), and reports the
impedance against the routed length at that width. The reference planes are
the adjacent copper layers (see :mod:`tysa.solver2d.board_xsec`).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from tysa.board import NET_SIGNAL, Board
from tysa.solver2d.board_xsec import TraceImpedance, trace_impedance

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

    @property
    def delay_ps(self) -> float:
        return self.delay_ps_per_mm * self.length_mm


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
                                 delay_ps_per_mm=z.delay_ps_per_mm))
    return rows
