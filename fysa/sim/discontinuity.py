"""Where a microstrip changes width, and where it ends open.

A 2D line model joins two widths at a point and stops an open line at its
last bit of copper. The field does not: at a step some of it reaches round
the wide trace's corners (a little capacitance) and the current squeezes in
(a little inductance), and at an open end it reaches past the copper, so the
line acts a little longer.

* **Step**: K. C. Gupta, R. Garg, I. Bahl and P. Bhartia, *Microstrip Lines
  and Slotlines*, 2nd ed., Artech House 1996, for widths W1 > W2 (m) at a
  height h (m) over a dielectric er::

      C = sqrt(W1 W2) ((10.1 log er + 2.33) W1/W2 - 12.6 log er - 3.17)  pF
      L = h (40.5 (W1/W2 - 1) - 75 log(W1/W2) + 0.2 (W1/W2 - 1)^2)       nH

  quoted as within 10 % for er <= 10 and 1.5 <= W1/W2 <= 3.5 (C) and within
  5 % for W1/W2 <= 5 and W2 = h (L).
* **Open end**: M. Kirschning, R. H. Jansen and N. H. L. Koster, "Accurate
  model for open end effect of microstrip lines", Electronics Letters 17(3),
  1981, pp. 123-125: the length the line acts longer by, within 2.5 % for
  0.01 <= W/h <= 100 and 1 <= er <= 50.

Both are as printed in the Qucs technical papers (sections "Microstrip
impedance step", eqs. 11.202 and 11.206, and "Microstrip open", eqs. 11.185
to 11.190); neither original was opened here. ``docs/validation.md`` has
them beside FYSA's own 3D solves.

Outside the step's ranges: below W1/W2 = 1.5 C goes linearly to 0 at equal
widths, above 5 L keeps the value it has at 5, and C is never more than the
open end of the wide line has over the part of its edge that is exposed.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fysa.sim.netgraph import LinePiece

C_RATIO_MIN, L_RATIO_MAX = 1.5, 5.0
#: Widths closer than this share are one width: a trace's own arcs and the
#: rounding of pads are no steps.
SAME_WIDTH = 0.03


def open_end_m(width_m: float, height_m: float, dk: float, eps_eff: float) -> float:
    """How much longer (m) an open microstrip acts."""
    u = min(max(width_m / height_m, 0.01), 100.0)
    e = eps_eff ** 0.81
    q1 = 0.434907 * (e + 0.26) / (e - 0.189) * (u ** 0.8544 + 0.236) / (u ** 0.8544 + 0.87)
    q2 = 1.0 + u ** 0.371 / (2.358 * dk + 1.0)
    q3 = 1.0 + 0.5274 / eps_eff ** 0.9236 * math.atan(0.084 * u ** (1.9413 / q2))
    q4 = 1.0 + 0.0377 * (6.0 - 5.0 * math.exp(0.036 * (1.0 - dk))) * math.atan(
        0.067 * u ** 1.456)
    q5 = 1.0 - 0.218 * math.exp(-7.5 * u)
    return height_m * q1 * q3 * q5 / q4


def step_cl(wide_m: float, narrow_m: float, height_m: float, dk: float,
            open_c_f: float) -> tuple[float, float]:
    """``(C farad, L henry)`` of a step; *open_c_f* is the capacitance the
    wide line's open end would have."""
    r = wide_m / narrow_m
    if r <= 1.0:
        return 0.0, 0.0
    lg = math.log10(dk)

    def c_at(ratio: float) -> float:
        return (10.1 * lg + 2.33) * ratio - 12.6 * lg - 3.17
    per_m = c_at(r) if r >= C_RATIO_MIN else c_at(C_RATIO_MIN) * (r - 1) / (C_RATIO_MIN - 1)
    c_f = max(math.sqrt(wide_m * narrow_m) * per_m * 1e-12, 0.0)
    k = min(r, L_RATIO_MAX)
    l_h = height_m * (40.5 * (k - 1) - 75 * math.log10(k) + 0.2 * (k - 1) ** 2) * 1e-9
    return min(c_f, open_c_f * (1.0 - 1.0 / r)), max(l_h, 0.0)


@dataclass(frozen=True, slots=True)
class Section:
    """What the formulas need of one microstrip."""
    height_m: float
    dk: float
    eps_eff: float
    c_f_per_m: float


@dataclass(slots=True)
class Extras:
    """What to add to a net's circuit: ``(node, farad)``, ``(node, node,
    henry)``, and the node a line starts or ends on instead, by the line's
    ``id`` and its end (the far side of a step's inductance)."""
    caps: list[tuple[str, float]] = field(default_factory=list)
    coils: list[tuple[str, str, float]] = field(default_factory=list)
    moved: dict[tuple[int, str], str] = field(default_factory=dict)

    def ends(self, p) -> tuple[str, str]:
        """The nodes line *p* runs between."""
        return self.moved.get((id(p), "a"), p.a), self.moved.get((id(p), "b"), p.b)


def extras_of(g, section: Callable[[int, float], Section | None],
              joined: Iterable[str] = ()) -> Extras:
    """The steps and open ends of net graph *g*, which stays as it is.
    *section* is None for a layer that is not a microstrip. Only two uncoupled
    lines meeting count as a step, and an end is open where nothing else is
    on its node (*joined* are nodes something else is put on)."""
    at: dict[str, list[tuple[LinePiece, str]]] = defaultdict(list)
    busy: dict[str, int] = defaultdict(int)
    for group in (g.lines, g.pad_stubs):
        for p in group:
            for end in ("a", "b"):
                at[getattr(p, end)].append((p, end))
    for p in [*g.gaps, *g.barrels]:
        busy[p.a] += 1
        busy[p.b] += 1
    for p in [*g.coupled, *g.bundles]:
        for n in (*p.near, *p.far):
            busy[n] += 1
    for v in g.vias:
        for n in v["nodes"].values():
            busy[n] += 1
    pins = {*g.pins.values(), *joined}
    out = Extras()

    def open_c(s: Section, width_mm: float) -> float:
        return open_end_m(width_mm * 1e-3, s.height_m, s.dk, s.eps_eff) * s.c_f_per_m

    for node, ends in at.items():
        if busy[node] or "|3d" in node:       # a 3D result has its own ends
            continue
        pieces = [p for p, _end in ends]
        if any(p.sides_mm is not None for p in pieces):
            continue                           # ground beside it: another field
        if len(ends) == 1 and node not in pins:
            p = pieces[0]
            s = section(p.layer_id, p.width_mm)
            if s is not None:
                out.caps.append((node, open_c(s, p.width_mm)))
        elif len(ends) == 2 and pieces[0].layer_id == pieces[1].layer_id:
            wide = 0 if pieces[0].width_mm >= pieces[1].width_mm else 1
            w1, w2 = pieces[wide].width_mm, pieces[1 - wide].width_mm
            s = section(pieces[0].layer_id, w1)
            if s is None or w1 < w2 * (1 + SAME_WIDTH):
                continue
            c_f, l_h = step_cl(w1 * 1e-3, w2 * 1e-3, s.height_m, s.dk, open_c(s, w1))
            if c_f > 0:
                out.caps.append((node, c_f))
            if l_h > 0:
                p, end = ends[1 - wide]
                out.moved[(id(p), end)] = f"{node}|step"
                out.coils.append((node, f"{node}|step", l_h))
    return out
