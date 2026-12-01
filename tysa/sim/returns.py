"""Return-path noise from an aggressor's layer change, through the cavity
between the two reference planes.

When an aggressor changes layer at a via, its return current has to move
from the reference plane under the first layer to the one under the second.
Where no stitching via (same reference net) or capacitor (different nets)
is close by, it crosses through the cavity between the two planes and
excites it. The voltage that appears between the planes spreads across the
board; a victim whose two ends sit at different cavity voltages has that
difference in series with its signal, at its source end.

The cavity is the overlap of the two reference pours (:func:`tysa.sim.plane.
pair_between`), modelled as in :mod:`tysa.sim.plane`: the via is the
injection port, the nearest stitching vias (shorts) or capacitors (ESR, ESL,
C) are shunts, and each nearby victim's source and receiver are observation
ports. One network is solved per issue, for every victim near it.

What it leaves out: the cavity is one rectangle (voids and splits are not in
it: those issues keep the detour estimate); only the nearest return elements
are ports; the aggressor's return current is its signal current, the swing
over 50 ohm, on every edge.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from tysa.sim.plane import PlanePair, cavity_z, pair_between

#: Return elements (stitching vias or capacitors) kept per issue, nearest first.
MAX_SHUNTS = 16
#: Return elements farther than this from the via are left out (mm).
SHUNT_REACH_MM = 20.0
#: A victim with neither end this close to the via is left out (mm). The
#: voltage is between its two ends, so both are ports when either is in reach.
VICTIM_REACH_MM = 50.0
#: Frequency points of each issue's network.
GRID_POINTS = 64
#: A stitching via as a shunt: a short of this resistance (ohm).
VIA_SHORT_OHM = 1e-4


#: Plane pairs already found, per copper object (keyed by its id).
_PAIRS: dict[int, tuple[object, dict[tuple, PlanePair | None]]] = {}


@dataclass
class IssueCavity:
    pair: PlanePair
    shunts: str                         # what returns the current ("3 vias", "C12")
    freqs_hz: np.ndarray
    z_net: np.ndarray                   # (F, N, N)
    index: dict[str, int] = field(default_factory=dict)

    def transfer(self, a: str, b: str, f: np.ndarray) -> np.ndarray | None:
        """``V(a) - V(b)`` per ampere injected at the via, at *f* (complex)."""
        if a not in self.index or b not in self.index:
            return None
        za = self.z_net[:, self.index[a], 0] - self.z_net[:, self.index[b], 0]
        lf = np.log(self.freqs_hz)
        fq = np.log(np.clip(np.asarray(f, float), self.freqs_hz[0], self.freqs_hz[-1]))
        return np.interp(fq, lf, za.real) + 1j * np.interp(fq, lf, za.imag)


def build_issue_cavity(board, copper, issue, points: dict[str, tuple[float, float]], *,
                       f_max: float, port_r_mm: float, cap_esr: float, cap_esl: float
                       ) -> IssueCavity | None:
    """The network of one layer-change issue, observed at *points* (name ->
    board position) within reach; ``None`` without a cavity."""
    if issue.refs is None:
        return None
    # Many issues share a pair of reference pours: intersect each pair once.
    held = _PAIRS.get(id(copper))
    if held is None or held[0] is not copper:     # a new (or recycled-id) copper
        if len(_PAIRS) >= 4:
            _PAIRS.pop(next(iter(_PAIRS)))
        held = _PAIRS[id(copper)] = (copper, {})
    cache = held[1]
    key = tuple(sorted(issue.refs))
    if key not in cache:
        cache[key] = pair_between(board, copper, *issue.refs)
    pp = cache[key]
    if pp is None:
        return None
    (na, la), (nb, lb) = issue.refs
    vx, vy = issue.x, issue.y
    shunts: list[tuple[float, str, float, float, tuple | None]] = []   # (d, name, x, y, cap)
    st = board.stackup
    order = [c.layer_id for c in st.copper]
    lo, hi = sorted((order.index(la), order.index(lb)))
    if na == nb:
        from tysa.viewer.fypa_copies.via_kinds import via_layer_span
        for k, v in enumerate(board.extract.vias):
            if v.net_index < 0 or board.net_name(v.net_index) != na:
                continue
            span = via_layer_span(v.layer_start, v.layer_end, order)
            if order[lo] not in span or order[hi] not in span:
                continue
            d = math.hypot(v.center.x - vx, v.center.y - vy)
            if 0.05 < d <= SHUNT_REACH_MM:
                shunts.append((d, f"via{k}", v.center.x, v.center.y, None))
    else:
        from tysa.xnets import part_value
        for c in board.components:
            if not c.fitted or c.prefix != "C" or {p.net for p in c.pins} != {na, nb}:
                continue
            x = float(np.mean([p.center.x for p in c.pins]))
            y = float(np.mean([p.center.y for p in c.pins]))
            d = math.hypot(x - vx, y - vy)
            val = part_value(c)
            if d <= SHUNT_REACH_MM and val:
                shunts.append((d, c.designator, x, y, (val,)))
    shunts.sort(key=lambda t: t[0])
    shunts = shunts[:MAX_SHUNTS]
    near = {k.split("|")[0] for k, xy in points.items()
            if math.hypot(xy[0] - vx, xy[1] - vy) <= VICTIM_REACH_MM}
    obs = {k: xy for k, xy in points.items() if k.split("|")[0] in near}
    if not obs:
        return None
    names = ["(via)"] + [t[1] for t in shunts] + list(obs)
    xy = [(vx, vy)] + [(t[2], t[3]) for t in shunts] + list(obs.values())
    pts = np.array([pp.to_rect(x, y)[:2] for x, y in xy])
    f = np.geomspace(1e4, max(f_max, 1e7), GRID_POINTS)
    z = cavity_z(pp, pts, f, port_r_mm * 1e-3)
    w = 2 * np.pi * f
    y = np.zeros((f.size, len(names)), complex)
    for k, t in enumerate(shunts, start=1):
        if t[4] is None:
            y[:, k] = 1.0 / VIA_SHORT_OHM
        else:
            y[:, k] = 1.0 / (cap_esr + 1j * w * cap_esl + 1.0 / (1j * w * t[4][0]))
    z_net = np.linalg.solve(np.eye(len(names))[None] + z * y[:, None, :], z)
    what = (f"{len(shunts)} stitching via(s) within {SHUNT_REACH_MM:g} mm" if na == nb
            else (", ".join(t[1] for t in shunts[:3]) + ("…" if len(shunts) > 3 else "")
                  if shunts else "no capacitor"))
    if not shunts:
        what = "no stitching via or capacitor" if na == nb else "no capacitor"
    return IssueCavity(pp, what, f, z_net, {n: i for i, n in enumerate(names)})
