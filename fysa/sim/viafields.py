"""A via from the fields round it: what its current and its charge see.

The coaxial via (:mod:`fysa.sim.netgraph`) has one impedance from end to end
and takes its return current to be at the antipad's edge. Between two planes
it is not: the current returns through the nearest vias that join the two
planes, and spreads between them as a round wave. This model follows it.

Model
-----
**Between two planes** the barrel is a line in the round. Its series
impedance is that of the plane pair, seen from the barrel::

    Z_ij = (omega mu0 h / 4) H0(2)(k d_ij),    k = omega sqrt(mu0 eps)

for planes ``h`` apart, with ``d_ij`` the distance between vias i and j and
``d_ii`` the barrel's radius. The vias that join the two planes have no
voltage across them, and are taken out of the matrix: ``Z = Z_ss - Z_sg
Z_gg^-1 Z_gs``. This is the parallel-plate impedance of the "physics-based"
via models (R. Rimolo-Donadio, X. Gu, Y. H. Kwark et al., "Physics-Based Via
and Trace Models for Efficient Link Simulation on Multilayer Structures Up
to 40 GHz", IEEE Trans. Microwave Theory Tech. vol. 57 no. 8, pp. 2072-2083,
Aug. 2009), for planes with no edge. The paper's text could not be opened
from here; the formula is the field of a line current between two plates, and
``tests/test_via_fields.py`` checks it against its own low-frequency limit,
the inductance of a wire and its return wires. Signal vias between the same
two planes are coupled by the same matrix.

**Outside the planes**, from the outermost plane to the trace, the barrel is
the inductance of a short post, M. E. Goldfarb and R. A. Pucel, "Modeling
Via Hole Grounds in Microstrip", IEEE Microwave and Guided Wave Letters vol.
1 no. 6, pp. 135-137, June 1991 (as printed in the Qucs technical papers,
eq. 11.232)::

    L = mu0 / (2 pi) (h ln((h + s) / r) + 1.5 (r - s)),   s = sqrt(r^2 + h^2)

**Its capacitance** is a field solution of the whole via: the barrel, its
pads and every plane with its measured hole
(:mod:`fysa.solver2d.axisym`). The charge on each stretch of the barrel goes
to that stretch, and the charge on a pad to the pad's layer.

A trace that reaches the via is a line right up to its centre, and the part
of it over the plane's hole has the capacitance of a trace over a plane,
which is not there. What it counts over the mean of the pad's and the hole's
radius (:data:`TRACE_OVER`, chosen on the 3D runs of
``scripts/validate_via_fields.py``) is taken off the pad's.

What is not in it: the planes' edges and the parts between planes of
different nets (such a pair is joined by nothing here), loss in the via,
the capacitance between two barrels, and anything that is not round.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from fysa.solver2d.axisym import Box, axisym_charges_pf

MU0 = 4e-7 * math.pi
EPS0 = 8.8541878128e-12
#: The frequency at which a via is quoted as one impedance and one delay.
QUOTE_HZ = 1e9
#: Vias that join two planes: this many of the nearest ones, this near (mm).
RETURNS_MAX = 8
RETURN_REACH_MM = 30.0
#: A trace is taken not to reach the plane over the pad's radius plus this
#: share of the ring between the pad and the edge of the plane's hole.
TRACE_OVER = 0.5
#: Signal vias further apart than this are not coupled (mm).
COUPLED_MM = 5.0
#: Lengths are rounded to this before solving, to share solves (mm).
ROUND_MM = 0.02


@dataclass(frozen=True, slots=True)
class Cavity:
    """The space between two planes at a via, and the vias that join them."""
    layers: tuple[int, int]
    height_mm: float
    dk: float
    x: float
    y: float
    radius_mm: float
    returns: tuple[tuple[float, float, float], ...] = ()     # (x, y, radius)


@dataclass(frozen=True, slots=True)
class Part:
    """One element of a barrel, in order along it: a capacitance to ground
    (``l_h`` 0, no cavity) or a short line. In a cavity the line has the
    ``share`` of its height from ``lo`` to ``hi`` (0..1), and ``l_h`` is its
    inductance at :data:`QUOTE_HZ`."""
    l_h: float
    c_f: float
    cavity: Cavity | None = None
    lo: float = 0.0
    hi: float = 1.0

    @property
    def lump(self) -> bool:
        return self.l_h <= 0.0


def post_inductance_h(height_mm: float, radius_mm: float) -> float:
    """Goldfarb and Pucel (see the module docstring)."""
    h, r = height_mm * 1e-3, radius_mm * 1e-3
    s = math.hypot(r, h)
    return MU0 / (2 * math.pi) * (h * math.log((h + s) / r) + 1.5 * (r - s))


def cavity_impedance(f: np.ndarray, cavities: Sequence[Cavity]) -> np.ndarray:
    """``(F, N, N)`` impedance (ohm) of N signal vias through the full height
    of one plane pair, with the vias that join the planes shorted."""
    from scipy.special import hankel2
    c0 = cavities[0]
    sig = [(c.x, c.y, c.radius_mm) for c in cavities]
    ret = list(dict.fromkeys(r for c in cavities for r in c.returns))
    pts = np.array([*sig, *ret], float)
    d = np.hypot(pts[:, None, 0] - pts[None, :, 0], pts[:, None, 1] - pts[None, :, 1])
    d[np.diag_indices(len(pts))] = pts[:, 2]
    w = 2 * np.pi * np.maximum(np.asarray(f, float), 1.0)
    k = w * math.sqrt(MU0 * EPS0 * c0.dk)
    z = (w * MU0 * c0.height_mm * 1e-3 / 4)[:, None, None] * hankel2(
        0, k[:, None, None] * d[None] * 1e-3)
    n = len(sig)
    if ret:
        z = z[:, :n, :n] - z[:, :n, n:] @ np.linalg.solve(z[:, n:, n:], z[:, n:, :n])
    return z


def cavity_inductance_h(cavity: Cavity, partner: Cavity | None = None) -> float:
    """The cavity's inductance at :data:`QUOTE_HZ` (H); with *partner*, of one
    leg of a pair driven oppositely."""
    f = np.array([QUOTE_HZ])
    if partner is None:
        z = cavity_impedance(f, [cavity])[0, 0, 0]
    else:
        m = cavity_impedance(f, [cavity, partner])[0]
        z = m[0, 0] - m[0, 1]
    return float(z.imag) / (2 * math.pi * QUOTE_HZ)


@dataclass(frozen=True, slots=True)
class ViaShape:
    """A via to solve. Heights (mm) go down from the top layer's middle."""
    drill_mm: float
    pad_mm: float
    top_mm: float                                    # the barrel's two ends
    bottom_mm: float
    face_top_mm: float                               # the dielectric's two faces
    face_bottom_mm: float
    pads: tuple[tuple[float, float], ...]            # (height, thickness)
    planes: tuple[tuple[float, float, float], ...]   # (height, thickness, hole radius)
    dk: float

    def rounded(self) -> ViaShape:
        def q(x: float) -> float:
            return round(x, 3)
        return ViaShape(q(self.drill_mm), q(self.pad_mm), q(self.top_mm), q(self.bottom_mm),
                        q(self.face_top_mm), q(self.face_bottom_mm),
                        tuple((q(a), q(max(b, 0.005))) for a, b in self.pads),
                        tuple((q(a), q(max(b, 0.005)), round(round(c / ROUND_MM) * ROUND_MM, 6))
                              for a, b, c in self.planes), round(self.dk, 2))


@lru_cache(maxsize=4096)
def via_charges(v: ViaShape) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    """``(heights, pF at each)`` of the charge along the barrel, and the pF of
    each pad."""
    a, rp = v.drill_mm / 2, v.pad_mm / 2
    zs = sorted(p[0] for p in v.planes)
    gap = max([b - c for c, b in zip(zs, zs[1:], strict=False)]
              + [zs[0] - v.top_mm, v.bottom_mm - zs[-1], 0.2])
    r_max = max([rp, *(p[2] for p in v.planes)]) + max(1.5, min(3.0 * gap, 5.0))
    margin = rp + 1.5
    lo = min(v.face_top_mm, v.top_mm, *(p[0] - p[1] / 2 for p in v.planes)) - margin
    hi = max(v.face_bottom_mm, v.bottom_mm, *(p[0] + p[1] / 2 for p in v.planes)) + margin
    barrel: Box = (0.0, a, v.top_mm, v.bottom_mm)
    pads: list[Box] = [(0.0, rp, z - t / 2, z + t / 2) for z, t in v.pads if rp > a]
    ground: list[Box] = [(max(c, a + 0.02), r_max, z - t / 2, z + t / 2) for z, t, c in v.planes]
    # A pad and a plane's edge on one layer must not touch.
    for i, (_r0, _r1, g0, g1) in enumerate(ground):
        if any(p[2] < g1 and p[3] > g0 for p in pads):
            ground[i] = (max(ground[i][0], rp + 0.02), r_max, g0, g1)
    xy, q = axisym_charges_pf([barrel, *pads], ground, r_max=r_max, z_lo=lo, z_hi=hi,
                              slabs=[(v.face_top_mm, v.face_bottom_mm, v.dk)], tol=5e-3)
    left = np.ones(len(q), bool)
    out = []
    for z, t in v.pads:
        on = left & (xy[:, 1] >= z - t / 2 - 1e-6) & (xy[:, 1] <= z + t / 2 + 1e-6)
        out.append(float(q[on].sum()))
        left &= ~on
    return xy[left, 1], q[left], tuple(out)


def add_barrels(c, barrels: Iterable, label: str = " via") -> None:
    """Put the barrels *barrels* (:class:`fysa.sim.netgraph.BarrelPiece`) into
    circuit *c*: a coaxial line each, or its parts where it has them."""
    from fysa.sim.netgraph import C0
    shared: dict[tuple, list[tuple[str, str, str, Part, Cavity]]] = {}
    for p in barrels:
        if not p.parts:
            c.add_tline(p.a, p.b, p.z0, p.length_mm * 1e-3 * math.sqrt(p.dk) / C0,
                        label=p.net + label)
            continue
        lines = [i for i, q in enumerate(p.parts) if not q.lump]
        at = p.a
        for i, q in enumerate(p.parts):
            if q.lump:
                c.add_c(at, "0", q.c_f)
                continue
            to = p.b if i == lines[-1] else f"{p.a}~{p.b}~{i}"
            cavity = q.cavity
            if cavity is None:
                c.add_tline(at, to, math.sqrt(q.l_h / q.c_f), math.sqrt(q.l_h * q.c_f),
                            label=p.net + label)
            else:
                # Both ends in the order of the layers, for the coupling's sign.
                a, b = (at, to) if q.lo < q.hi else (to, at)
                key = (cavity.layers, round(min(q.lo, q.hi), 4), round(max(q.lo, q.hi), 4))
                shared.setdefault(key, []).append((a, b, p.net, q, cavity))
            at = to
    for items in shared.values():
        while items:
            first, group = items[0], []
            for it in items:
                k, m = first[4], it[4]
                if math.hypot(k.x - m.x, k.y - m.y) <= COUPLED_MM:
                    group.append(it)
            items[:] = [it for it in items if it not in group]
            _add_group(c, group, label)


def _add_group(c, group: Sequence[tuple[str, str, str, Part, Cavity]], label: str) -> None:
    cavities = [g[4] for g in group]
    share = abs(group[0][3].hi - group[0][3].lo)
    length = share * cavities[0].height_mm * 1e-3
    n = len(group)
    inductance = np.diag([g[3].l_h / length for g in group])

    def rest(f: np.ndarray) -> np.ndarray:
        """What the cavity has over the fixed inductance, per metre."""
        f = np.asarray(f, float)
        w = 2 * np.pi * np.maximum(f, 1.0)
        return (cavity_impedance(f, cavities) * share / length
                - 1j * w[:, None, None] * inductance)
    c.add_mtl([g[0] for g in group], [g[1] for g in group], inductance,
              np.diag([g[3].c_f / length for g in group]), length,
              r_per_m=rest, label="/".join(g[2] for g in group[:n]) + label)
