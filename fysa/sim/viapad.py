"""The capacitance a via's pad adds to its barrel.

For FYSA's coaxial via (:mod:`fysa.sim.netgraph`), which is what it uses with
*Vias from their fields* off; :mod:`fysa.sim.viafields` has the pads in it. A
pad is a disc on the barrel, wider than the drilled hole, that faces the
reference planes above and below it and the edge of any plane on its own
layer. Its capacitance to them is a lumped load on the barrel at that
layer.

Model
-----
No closed form covers the usual case, a pad smaller than the hole in the
plane next to it, where all of the capacitance is fringing field. (The
formula of H. W. Johnson and M. Graham, *High-Speed Digital Design*,
Prentice Hall 1993, eq. 7.6, ``C = 1.41 eps_r T D1 / (D2 - D1)`` pF with
lengths in inches, is the capacitance of a coaxial line whose inner
conductor is the pad, over the whole board thickness T, with ln(D2 / D1)
replaced by its first term; its author calls it good to "within an order
of magnitude", H. Johnson, "Via Capacitance", High-Speed Digital Design
Online Newsletter vol. 5 issue 9, 2002. It is kept here only as
:func:`johnson_graham_via_pf`, for comparison.)

So the pad's capacitance is **solved**: Laplace's equation on the pad's
own axisymmetric geometry (:mod:`fysa.solver2d.axisym`), as the
quasi-static solvers do that the physics-based via models are checked
against (Y. Zhang, J. Fan, G. Selli, M. Cocchini and F. de Paulis,
"Analytical Evaluation of Via-Plate Capacitance for Multilayer Printed
Circuit Boards and Packages", IEEE Trans. Microwave Theory Tech. vol. 56
no. 9, pp. 2118-2128, Sept. 2008, compare theirs with two such solvers).
The geometry is

* the barrel, a cylinder of the drilled diameter, going on from the pad in
  the directions the via does;
* the pad, a disc of the pad's diameter and its layer's copper thickness;
* the nearest reference plane above and below (a ground or supply layer
  with copper within reach of the via), each a sheet with a round hole of
  the clearance measured from the board's copper (a hole smaller than the
  drill is a sheet right across: the barrel ends before it);
* copper of a reference net on the pad's own layer, a sheet from its
  measured clearance outwards;
* the board's dielectric (one Dk, the via's) from face to face, air beyond.

It is solved twice, with the pad and without it, and the pad's capacitance
is the **difference**: what the pad adds to the bare barrel in that place.
The barrel's own capacitance stays with the coaxial model.

What this does and does not prove: the solve is an exact answer (to the
mesh tolerance, 0.2 %) for a round pad, round holes and unbroken planes. It
is not a 3D solution of the via: the trace leaving the pad, a plane's
thermal spokes, slots and neighbouring vias are not in it, and it is
static (no frequency dependence).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from fysa.solver2d.axisym import Box, axisym_capacitance_pf

#: A plane further from the pad than this is not solved with it (mm).
PLANE_REACH_MM = 2.0
#: Where no plane closes the model on a side, it is cut this far from the
#: pad (mm, added to the pad's radius): far enough that moving the cut
#: changes the result by less than 1 % (tests/test_via_pads.py).
OPEN_MARGIN_MM = 1.5
#: Sheets and pads thinner than this are solved at this thickness (mm).
MIN_COPPER_MM = 0.005
#: Geometry is rounded to this before solving, so that like pads share one
#: solve (mm).
ROUND_MM = 0.005


@dataclass(frozen=True, slots=True)
class PadGeometry:
    """One pad and what it faces. Distances are from the pad's mid-plane
    (mm); a plane is ``(distance, hole diameter)``, ``None`` with none in
    reach; a hole diameter of 0 is a plane with no hole."""
    drill_mm: float
    pad_mm: float
    thickness_mm: float
    dk: float
    barrel_up: bool                              # the barrel goes on above the pad
    barrel_down: bool
    plane_above: tuple[float, float] | None = None
    plane_below: tuple[float, float] | None = None
    coplanar_mm: float | None = None             # hole in copper on the pad's layer
    face_above_mm: float | None = None           # board surface (air beyond)
    face_below_mm: float | None = None

    def rounded(self) -> PadGeometry:
        def q(x):
            return None if x is None else round(round(x / ROUND_MM) * ROUND_MM, 6)

        def qp(p):
            return None if p is None else (q(p[0]), q(p[1]))
        return PadGeometry(q(self.drill_mm), q(self.pad_mm),
                           q(max(self.thickness_mm, MIN_COPPER_MM)), round(self.dk, 2),
                           self.barrel_up, self.barrel_down, qp(self.plane_above),
                           qp(self.plane_below), q(self.coplanar_mm), q(self.face_above_mm),
                           q(self.face_below_mm))


def pad_capacitance_pf(geom: PadGeometry, *, open_margin_mm: float = OPEN_MARGIN_MM,
                       tol: float = 2e-3) -> float:
    """What the pad adds to its barrel's capacitance (pF, never negative)."""
    g = geom.rounded()
    if g.pad_mm <= g.drill_mm + 1e-9:
        return 0.0
    if g.plane_above is None and g.plane_below is None and g.coplanar_mm is None:
        return 0.0
    return _solve(g, round(open_margin_mm, 4), tol)


@lru_cache(maxsize=4096)
def _solve(g: PadGeometry, margin: float, tol: float) -> float:
    a, rp, t = g.drill_mm / 2, g.pad_mm / 2, g.thickness_mm
    ts = MIN_COPPER_MM                            # sheets: thin, the value does not matter
    holes = [p[1] / 2 for p in (g.plane_above, g.plane_below) if p is not None]
    if g.coplanar_mm is not None:
        holes.append(g.coplanar_mm / 2)
    dists = [p[0] for p in (g.plane_above, g.plane_below) if p is not None]
    r_max = max(rp, *holes) + max(margin, 3.0 * max([0.0, *dists]))
    ground: list[Box] = []
    z_hi = t / 2 + rp + margin
    z_lo = -z_hi
    solid_up = solid_dn = False
    if g.plane_above is not None:
        h, d = g.plane_above
        h = max(h, t / 2 + ts)
        solid_up = d / 2 <= a
        ground.append((0.0 if solid_up else d / 2, r_max, h, h + ts))
        z_hi = h + ts if solid_up else h + ts + max(d / 2, margin / 2)
    if g.plane_below is not None:
        h, d = g.plane_below
        h = max(h, t / 2 + ts)
        solid_dn = d / 2 <= a
        ground.append((0.0 if solid_dn else d / 2, r_max, -h - ts, -h))
        z_lo = -h - ts if solid_dn else -h - ts - max(d / 2, margin / 2)
    if g.coplanar_mm is not None and g.coplanar_mm / 2 > rp:
        ground.append((g.coplanar_mm / 2, r_max, -ts / 2, ts / 2))
    # The dielectric: from face to face of the board.
    # A pad on an outer layer lies on the dielectric, in air.
    d_hi, d_lo = z_hi, z_lo
    if g.face_above_mm is not None:
        d_hi = -t / 2 if g.face_above_mm < t / 2 else min(z_hi, g.face_above_mm)
    if g.face_below_mm is not None:
        d_lo = t / 2 if g.face_below_mm < t / 2 else max(z_lo, -g.face_below_mm)
    slabs = [(d_lo, d_hi, g.dk)]
    barrel: list[Box] = []
    gap = 2 * ts                                   # a barrel end stays clear of a solid plane
    if g.barrel_up:
        top = z_hi - gap if solid_up else z_hi
        top = top if g.face_above_mm is None else min(top, max(g.face_above_mm, t / 2))
        barrel.append((0.0, a, 0.0, top))
    if g.barrel_down:
        bot = z_lo + gap if solid_dn else z_lo
        bot = bot if g.face_below_mm is None else max(bot, min(-g.face_below_mm, -t / 2))
        barrel.append((0.0, a, bot, 0.0))
    # The hole is always there under the pad; with no barrel on a side the
    # pad still has its own thickness of barrel.
    stump: Box = (0.0, a, -t / 2, t / 2)
    pad: Box = (0.0, rp, -t / 2, t / 2)
    def solve(signal: list[Box]) -> float:
        return axisym_capacitance_pf(signal, ground, r_max=r_max, z_lo=z_lo, z_hi=z_hi,
                                     slabs=slabs, tol=tol)
    with_pad = solve([*barrel, pad])
    bare = solve([*barrel, stump])
    return max(with_pad - bare, 0.0)


def johnson_graham_via_pf(dk: float, board_mm: float, pad_mm: float, clearance_mm: float
                          ) -> float:
    """Johnson and Graham's whole-via estimate (1993, eq. 7.6):
    ``1.41 eps_r T D1 / (D2 - D1)`` pF with T, D1 (pad) and D2 (clearance
    hole) in inches. For comparison only; see the module docstring."""
    return 1.41 * dk * (board_mm / 25.4) * pad_mm / (clearance_mm - pad_mm)


def coax_pf_per_mm(dk: float, outer_mm: float, inner_mm: float) -> float:
    """Capacitance per length of a coaxial line, ``2 pi eps / ln(D / d)``."""
    return 2.0 * math.pi * 8.8541878128e-3 * dk / math.log(outer_mm / inner_mm)
