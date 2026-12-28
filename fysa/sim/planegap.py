"""A trace crossing a gap in its reference plane: the series impedance the
gap puts into the line.

The line model (:mod:`fysa.sim.netgraph`) solves every trace over solid
planes. Where the plane under a trace has a slot, a void or a split, the
return current cannot follow the trace; it goes round the opening, or
across to another plane. Seen from the line that is an impedance **in
series** at the crossing. The opening is a slot line that the trace drives
(:mod:`fysa.sim.slotline`), which covers its inductance, its resonance, what
it radiates, a split right across the plane, capacitors across it, and
several traces over one opening. A closed opening may have any shape, so its
inductance at low frequency is solved from its true outline, and the slot
line of the same length and area is scaled to it:

**The inductance of a closed opening (slot, void, cut-out).** At low
frequency the opening is a magnetostatic aperture problem. With the opening
closed, the trace's current I sets up a tangential magnetic field on the
plane; in the plane of the opening that field is ``H = -grad(psi_sc)``
with, for a line current a height d above the plane (image theory; the
plane current density is the well-known ``I d / (pi (d^2 + y^2))``, e.g.
Johnson and Graham, High-Speed Digital Design, 1993, eq. 5.1),
``psi_sc(y) = (I / pi) atan(y / d)``, y measured across the trace. Opening
the plane lets flux through, of density ``b`` over the opening. That flux
is a magnetic surface charge on a perfectly conducting wall for the region
each side, so the scalar potential it makes there is a static integral with
the kernel ``1 / (2 pi R)`` (a half space) or its image series (between two
planes). Tangential H is continuous across the opening, which gives the
integral equation solved here::

    integral b(r') [G_above(r, r') + G_below(r, r')] dS' = mu0 (c - psi_sc(r))

with the constant ``c`` fixed by ``integral b dS = 0`` (Faraday's law round
the opening, inside the conductor: its total flux cannot change). The added
inductance is the flux linked per ampere,
``L = -(1 / I^2) integral b psi_sc dS``. It is solved by the method of
moments with uniform square patches and point matching, exactly as the
charged plate in R. F. Harrington, Field Computation by Moment Methods,
1968, section 2-2 (the same kernel); the formulation of an aperture as a
surface source radiating into each side with the opening closed is
R. F. Harrington and J. R. Mautz, "A generalized network formulation for
aperture problems", IEEE Trans. Antennas Propag. 24 (6), 1976, 870-873, and
the static small-opening limit goes back to H. A. Bethe, "Theory of
diffraction by small holes", Phys. Rev. 66, 1944, 163-182. Nothing in it is
fitted. Dielectrics do not enter (the problem is magnetic).

The side of the plane away from the trace is a half space, or, with another
plane a distance h beyond, the space between two planes; the trace's side
is a half space (microstrip) or the space between the trace's two reference
planes (stripline, with the stripline form of ``psi_sc``).

**A split** has no ends here: the wave it guides runs off both ways for
ever, and between its plane and a plane beyond it power leaves for good.

**Stitching capacitors** across a split are ports on the same slot line, a
pad's width (:data:`CAP_WIDTH_MM`) wide, closed with C, ESR and ESL.

**Several traces over one opening** act on each other through it
(:func:`joint_impedance`): a pair in differential mode drives the slot one
way with one trace and the other way with the other, and sees much less of it.

**The capacitance the trace loses.** Its field falls into the opening
instead of ending on the plane. A long slit of width g in a plane, with the
field E0 on one side only, has the voltage ``e1 E0 / (e1 + e2) sqrt(g^2/4 -
x^2)`` in it (Laplace's equation, e1 and e2 the permittivities on the two
sides), so by reciprocity a trace of C' per length, whose field on the plane
is ``E0 = C' h(y) / e1`` per volt, loses ::

    dC = pi g^2 C'^2 / (8 (e1 + e2)) (1 / pi) integral h(ky)^2 q(ky g / 2) dky

where q = 1 would be a field that is even along the slit. The trace's is not
(it spreads over about its height d), and a field that changes along the slit
has less voltage in it: keeping the same shape across, Galerkin's method gives
``q(u) = 1/2 / integral (J1(t) / t)^2 sqrt(t^2 + u^2) dt`` from 0 on.
It is taken off half on each side of the crossing.

What it leaves out:

* The trace's own copper as a conductor in the aperture problem. The trace is taken as straight over the opening and its current as
  uniform across its width.
* The ends of the real planes: a split's wave does not come back from the
  board's edge, and a small island of copper has no capacitance of its own.
* Coupling between traces on opposite sides of the plane through one opening,
  the bends of an L-shaped slot, and loss in the planes. An opening longer
  along the trace than across it is an inductance only.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np
from scipy.special import j1, k0

from fysa.sim import slotline

MU0 = 4e-7 * math.pi
EPS0 = 8.8541878128e-12
C0 = 299_792_458.0

CLOSED = "slot"
OPEN = "split"
#: Patches the opening is cut into (about), and the most allowed.
TARGET_CELLS = 900
MAX_CELLS = 1600
#: Fewest patches across the opening under the trace, and the most needed.
MIN_ACROSS = 3
MAX_ACROSS = 10
#: Gauss points across the trace's width.
_GAUSS = np.polynomial.legendre.leggauss(12)


def psi_sc(y_mm: np.ndarray, d_mm: float, width_mm: float,
           planes_mm: float | None = None) -> np.ndarray:
    """Scalar magnetic potential on the (closed) plane per ampere in the
    trace, at *y_mm* across the trace: a strip *width_mm* wide carrying
    uniform current *d_mm* above the plane. With *planes_mm* the trace lies
    between two planes that far apart (stripline), where a line current's
    field on the plane is ``(I / 2H) sin(pi d / H) / (cosh(pi y / H) -
    cos(pi d / H))`` (the image series of a line current between two
    conducting planes, summed), whose integral is the form below."""
    y = np.asarray(y_mm, float)
    out = np.zeros_like(y)
    for t, wt in zip(*_GAUSS, strict=True):
        u = y - t * width_mm / 2.0
        if planes_mm is None:
            out += wt / 2.0 * np.arctan(u / d_mm) / math.pi
        else:
            out += wt / 2.0 * np.arctan(np.tanh(math.pi * u / (2.0 * planes_mm))
                                        / math.tan(math.pi * d_mm / (2.0 * planes_mm))) / math.pi
    return out


def _rect_inv_r(dx: np.ndarray, dy: np.ndarray, a: float) -> np.ndarray:
    """Integral of 1 / R over a square patch of side *a* whose centre is
    ``(dx, dy)`` from the field point (closed form; at the patch's own
    centre it is ``4 a asinh(1)``, Harrington's self term)."""
    def corner(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        x = np.where(np.abs(x) < 1e-12, 1e-12, x)
        y = np.where(np.abs(y) < 1e-12, 1e-12, y)
        return x * np.arcsinh(y / np.abs(x)) + y * np.arcsinh(x / np.abs(y))
    h = a / 2.0
    out = corner(dx + h, dy + h)
    out -= corner(dx - h, dy + h)
    out -= corner(dx + h, dy - h)
    out += corner(dx - h, dy - h)
    return out


def _plate_images(rho: np.ndarray, h: float) -> np.ndarray:
    """The images of a point source on one of two conducting planes *h*
    apart, less the source itself and less a constant::

        sum over n != 0 of [1 / sqrt(rho^2 + (2 n h)^2) - 1 / (2 |n| h)]

    (the constant drops out because the opening's total flux is zero). Near
    the source the series is summed; further out its mode form is used,
    ``(1 / h) [-ln(rho / 4h) - gamma + 2 sum_m K0(m pi rho / h)] - 1 / rho``
    (the Poisson sum of the same series; the two agree to 1e-5 / h where
    they meet, checked in the tests)."""
    rho = np.asarray(rho, float)
    out = np.empty_like(rho)
    far = rho > 0.5 * h
    if far.any():
        r = rho[far]
        m = np.arange(1, 40)[:, None]
        out[far] = ((-np.log(r / (4.0 * h)) - np.euler_gamma
                     + 2.0 * np.sum(k0(m * math.pi * r[None, :] / h), axis=0)) / h - 1.0 / r)
    if (~far).any():
        r = rho[~far]
        n = np.arange(1, 400)[:, None]
        out[~far] = 2.0 * np.sum(1.0 / np.sqrt(r[None, :] ** 2 + (2.0 * n * h) ** 2)
                                 - 1.0 / (2.0 * n * h), axis=0)
    return out


def aperture_inductance(cells_mm: np.ndarray, cell_mm: float, *, width_mm: float,
                        d_mm: float, above_mm: float | None = None,
                        below_mm: float | None = None) -> float:
    """Series inductance (H) of an opening in the plane under a trace.

    *cells_mm* are the centres ``(x along the trace, y across it from its
    centre line)`` of the square patches of side *cell_mm* that make up the
    opening. The trace is *width_mm* wide, *d_mm* above the plane.
    *above_mm*: the spacing of the trace's two reference planes (stripline;
    ``None`` for microstrip). *below_mm*: the distance to a solid plane
    beyond the opening (``None``: nothing there)."""
    xy = np.asarray(cells_mm, float).reshape(-1, 2)
    n = len(xy)
    if n < 2:
        return 0.0
    dx = xy[:, 0][:, None] - xy[:, 0][None, :]
    dy = xy[:, 1][:, None] - xy[:, 1][None, :]
    k = _rect_inv_r(dx, dy, cell_mm) * 2.0          # a half space each side
    rho = np.hypot(dx, dy)
    del dx, dy
    grid = np.linspace(0.0, float(rho.max()) + 1e-9, 2000)
    for h in (above_mm, below_mm):
        if h is not None:
            k += cell_mm * cell_mm * np.interp(rho, grid, _plate_images(grid, h))
    del rho
    k /= 2.0 * math.pi
    psi = psi_sc(xy[:, 1], d_mm, width_mm, above_mm)
    a = np.empty((n + 1, n + 1))
    a[:n, :n] = k
    a[:n, n] = a[n, :n] = 1.0
    a[n, n] = 0.0
    b = np.linalg.solve(a, np.concatenate([psi, [0.0]]))[:n]
    # Lengths are in mm: mu0 [H/m] * 1e-3.
    return MU0 * 1e-3 * float(b @ psi) * cell_mm * cell_mm


@lru_cache(maxsize=256)
def slot_inductance(length_mm: float, gap_mm: float, width_mm: float, d_mm: float,
                    above_mm: float | None = None, below_mm: float | None = None) -> float:
    """:func:`aperture_inductance` of a rectangular slot *length_mm* long
    and *gap_mm* wide, crossed at right angles at its middle (H)."""
    want = max(int(round(gap_mm / math.sqrt(length_mm * gap_mm / TARGET_CELLS))), MIN_ACROSS)
    # Square patches: of the counts across near the one wanted, the one
    # whose patches fit the length best; fewer across where a very long slot
    # would need too many patches.
    best = None
    for nx in range(want + 3, 0, -1):
        cell = gap_mm / nx
        ny = max(int(round(length_mm / cell)), 2)
        if nx * ny > MAX_CELLS:
            continue
        miss = abs(ny * cell - length_mm)
        if best is None or (nx >= want and miss < best[0] - 1e-9):
            best = (miss, nx, ny, cell)
        if nx < want:
            break
    if best is None:
        return 0.0
    _miss, nx, ny, cell = best
    xs = (np.arange(nx) + 0.5) * cell - gap_mm / 2.0
    ys = (np.arange(ny) + 0.5) * cell - ny * cell / 2.0
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    return aperture_inductance(np.column_stack([gx.ravel(), gy.ravel()]), cell,
                               width_mm=width_mm, d_mm=d_mm, above_mm=above_mm,
                               below_mm=below_mm)


def slot_half_wave_hz(length_mm: float, dk: float) -> float:
    """Frequency at which a slot *length_mm* long, closed at both ends, is
    half a wavelength: its first resonance (the slot as the complement of a
    half-wave dipole: H. G. Booker, "Slot aerials and their relation to
    complementary wire aerials", J. IEE 93 part IIIA, 1946, 620-626), in a
    dielectric of *dk* either side."""
    return C0 / (2.0 * length_mm * 1e-3 * math.sqrt(max(dk, 1.0)))


#: Width of a stitching capacitor's pad, over which it feeds the split (mm).
CAP_WIDTH_MM = 0.5
#: Shorter openings than this (mm) are inductances at any frequency here.
LUMPED_MM = 1.0


@lru_cache(maxsize=1)
def _slit_factor() -> tuple[np.ndarray, np.ndarray]:
    """``(u, q(u))`` of the module docstring."""
    u = np.concatenate([[0.0], np.geomspace(0.02, 200.0, 80)])
    t = np.concatenate([[1e-6], np.geomspace(1e-4, 400.0, 12000)])
    v = (j1(t) / t) ** 2 * np.sqrt(t * t + u[:, None] ** 2)
    area = ((v[:, 1:] + v[:, :-1]) / 2.0 * np.diff(t)).sum(axis=1)
    return u, area[0] / area


@dataclass(frozen=True)
class StitchCap:
    """A capacitor across a split, *distance_mm* from the trace, *at_mm* along
    the split (negative: to the other side)."""
    name: str
    distance_mm: float
    c_f: float
    at_mm: float = 0.0


@dataclass
class GapModel:
    """What one crossing puts in series with the line."""
    kind: str                           # CLOSED or OPEN
    #: Inductance at low frequency (closed openings; 0 otherwise).
    l_h: float = 0.0
    #: The opening as a slot line, and the trace over it; None: ``l_h`` only.
    opening: slotline.Opening | None = None
    port: slotline.Port | None = None
    #: Distance of a plane beyond the opening (mm), or None.
    beyond_mm: float | None = None
    #: Split: the capacitors across it, and what each has in series.
    caps: tuple[StitchCap, ...] = ()
    esr_ohm: float = 0.0
    esl_h: float = 0.0
    #: Closed: where the opening is half a wavelength long (Hz); 0 unknown.
    f_half_hz: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def modelled(self) -> bool:
        return self.l_h > 0 or self.opening is not None

    def impedance(self, f_hz: np.ndarray) -> np.ndarray:
        """Series impedance (ohm) at *f_hz*."""
        return joint_impedance([self], [0.0], [1.0], f_hz)[:, 0, 0]

    def lost_c(self, c_per_m: float) -> float:
        """Capacitance (F) lost by a trace of *c_per_m* (F/m)."""
        o, p = self.opening, self.port
        if o is None or p is None:
            return 0.0
        ky = np.linspace(0.0, 12.0 / p.d_mm, 1201)
        h2 = slotline.drive_ky(p, ky) ** 2 * np.interp(ky * o.gap_mm / 2.0, *_slit_factor())
        c = c_per_m * 1e-3                               # per mm, as eps0 below
        area = float(np.sum((h2[1:] + h2[:-1]) / 2.0)) * ky[1] / math.pi
        lost = (math.pi * o.gap_mm ** 2 * c * c * area
                / (8.0 * EPS0 * 1e-3 * (o.sides[0].dk + o.sides[1].dk)))
        return min(lost, c * o.gap_mm)

    @property
    def scale(self) -> float:
        """The true opening's inductance over that of its slot line."""
        if self.kind == OPEN or self.opening is None or self.port is None:
            return 1.0
        f = 2.0 * slotline.F_LOW
        x = slotline.impedance(self.opening, (self.port,), np.array([f]))[0, 0, 0].imag
        return self.l_h * 2.0 * math.pi * f / x

    def describe(self, z0: float = 0.0) -> str:
        """The modelled value in words, for the issue list ("1.24 nH in
        series, +12.5 ps")."""
        if not self.modelled:
            return "not modelled: " + (self.notes[0] if self.notes else "no return path found")
        if self.kind == CLOSED:
            text = f"modelled as {self.l_h * 1e9:.2f} nH in series"
            if z0 > 0:
                # A small series L on a matched line: S21 = 1 - jwL / 2Z0, a
                # delay of L / 2Z0 (D. M. Pozar, Microwave Engineering,
                # table 4.1, the series impedance's ABCD matrix).
                text += f", +{self.l_h / (2.0 * z0) * 1e12:.1f} ps"
            if self.opening is not None and self.f_half_hz > 0:
                text += (f" at low frequency, and a resonant slot near "
                         f"{self.f_half_hz / 1e9:.1f} GHz")
            return text
        z = complex(self.impedance(np.array([1e9]))[0])
        via = []
        if self.beyond_mm is not None:
            via.append(f"the plane {self.beyond_mm:.2f} mm beyond")
        if self.caps:
            via.append(", ".join(c.name for c in self.caps[:3]))
        way = (f"through {' and '.join(via)}" if via else
               "as an endless slot line, with no plane beyond and no capacitor across it")
        return (f"modelled {way}: {z.real:.1f} "
                f"{'+' if z.imag >= 0 else '-'} j{abs(z.imag):.1f} Ω in series at 1 GHz")


def joint_impedance(models: list[GapModel], at_mm: list[float], signs: list[float],
                    f_hz: np.ndarray) -> np.ndarray:
    """``(F, N, N)``: the series impedances (ohm) of N traces over one
    opening, that of ``models[0]``. *at_mm* is each trace's place along it from
    the first, and *signs* -1 for one that runs the other way."""
    f = np.maximum(np.atleast_1d(np.asarray(f_hz, float)), 1.0)
    w = 2.0 * math.pi * f
    first, n = models[0], len(models)
    if first.opening is None or any(m.port is None for m in models):
        return 1j * w[:, None, None] * np.diag([m.l_h for m in models])
    ports = tuple(replace(m.port, y_mm=round(y, 3))
                  for m, y in zip(models, at_mm, strict=True) if m.port is not None)
    ports += tuple(slotline.Port(round(c.at_mm, 3), CAP_WIDTH_MM) for c in first.caps)
    z = slotline.impedance(first.opening, ports, f)
    if first.caps:
        own = np.stack([first.esr_ohm + 1j * w * first.esl_h + 1.0 / (1j * w * c.c_f)
                        for c in first.caps], axis=1)
        zc = z[:, n:, n:] + own[:, :, None] * np.eye(len(first.caps))
        z = z[:, :n, :n] - z[:, :n, n:] @ np.linalg.solve(zc, z[:, n:, :n])
    q = np.array([s * math.sqrt(m.scale) for m, s in zip(models, signs, strict=True)])
    return z * q[:, None] * q[None, :]
