"""A trace crossing a gap in its reference plane: the series impedance the
gap puts into the line.

The line model (:mod:`fysa.sim.netgraph`) solves every trace over solid
planes. Where the plane under a trace has a slot, a void or a split, the
return current cannot follow the trace; it goes round the opening, or
across to another plane. Seen from the line that is an impedance **in
series** at the crossing. Two models, by the kind of opening:

**A closed opening (slot, void, cut-out): a series inductance.** At low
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

**A split with another plane beyond it: the plane pair.** Where the plane
is cut right across, no current gets round. With a continuous plane on the
next layer the return current goes from the edge of the cut plane into the
space between the two planes, and back out on the far side of the cut. Each
is a current fed into a pair of parallel planes at an open edge, which
radiates a radial wave: ``E = A H0(2)(k r)``, ``H = (A / (j eta)) H1(2)(k r)``
(S. Ramo, J. R. Whinnery and T. Van Duzer, Fields and Waves in
Communication Electronics, 3rd ed., 1994, section 9.3, radial transmission
lines), so a source of radius r0 on endless planes sees
``Z = (j eta h / (2 pi r0)) H0(2)(k r0) / H1(2)(k r0)``, twice that at an
open edge (the edge as a magnetic wall, the cavity model's assumption,
T. Okoshi, Planar Circuits for Microwaves and Lightwaves, 1985), and twice
again for the two sides of the cut. Its real part is ``w mu h`` at low
frequency: power that leaves between the planes. The radius r0 is the
geometric mean distance of the return current's spread on the plane from
itself (the spread above, for a trace of the given width).

**Stitching capacitors** across a split are parallel branches: each is the
capacitor (C, ESR, ESL) in series with the inductance of the stretch of gap
between the trace and the capacitor, taken as one side of a closed slot
(twice the inductance of a slot twice that long, crossed at its middle).

What it leaves out:

* Everything not quasi-static about a slot. A slot resonates where it is
  half a wavelength long and radiates (into the board between planes, and
  off it); the series inductance is right well below that
  (:func:`slot_half_wave_hz`) and too small a hindrance near it. Radiation
  from a slot is not modelled at all.
* The capacitance the trace loses over the opening (a small rise in
  impedance over the gap's own width), and the trace's own copper as a
  conductor in the aperture problem. The trace is taken as straight over the
  opening and its current as uniform across its width.
* A split's plane pair is endless: the resonances of the real, finite planes
  either side (and the capacitance of a small island at low frequency) are
  not in it, nor the wave that travels along the gap itself (a slot line),
  nor coupling across a narrow gap. A split with no plane beyond and no
  capacitor across it has no modelled return at all and is only flagged.
* Other traces crossing the same opening (they couple through it), and loss
  in the planes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from scipy.special import hankel2, k0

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


def return_spread_mm(d_mm: float, width_mm: float) -> float:
    """Geometric mean distance from itself of the return current under a
    microstrip: the density ``d / (pi (d^2 + y^2))`` of a line current
    (see the module docstring) spread over the trace's width. The log mean
    of ``|y - y'|`` over two such densities is that of ``|u + X|`` with u
    the difference of two points on the width and X Lorentzian of half-width
    2d, which is ``ln sqrt(u^2 + 4 d^2)`` (the GMD as used for inductance:
    F. W. Grover, Inductance Calculations, 1946, chapter 3)."""
    if width_mm <= 0:
        return 2.0 * d_mm
    u = np.linspace(0.0, width_mm, 801)
    tri = 2.0 * (width_mm - u) / width_mm ** 2           # density of |u|
    f = tri * 0.5 * np.log(u * u + 4.0 * d_mm * d_mm)
    return float(math.exp(float(np.sum((f[1:] + f[:-1]) / 2.0) * (u[1] - u[0]))))


def plane_pair_edge_z(f_hz: np.ndarray, h_mm: float, dk: float, tan_d: float,
                      r0_mm: float) -> np.ndarray:
    """Impedance (ohm) a current fed in at the open edge of an endless pair
    of planes *h_mm* apart sees, from a source of radius *r0_mm* (see the
    module docstring; twice the radial line's ``V / I`` at r0)."""
    f = np.maximum(np.asarray(f_hz, float), 1.0)
    eps = EPS0 * dk * (1.0 - 1j * tan_d)
    k = 2.0 * math.pi * f * np.sqrt(MU0 * eps)
    eta = np.sqrt(MU0 / eps)
    x = k * r0_mm * 1e-3
    return 1j * eta * h_mm / (math.pi * r0_mm) * hankel2(0, x) / hankel2(1, x)


def slot_half_wave_hz(length_mm: float, dk: float) -> float:
    """Frequency at which a slot *length_mm* long, closed at both ends, is
    half a wavelength: its first resonance (the slot as the complement of a
    half-wave dipole: H. G. Booker, "Slot aerials and their relation to
    complementary wire aerials", J. IEE 93 part IIIA, 1946, 620-626), in a
    dielectric of *dk* either side. The lumped inductance holds well below
    it."""
    return C0 / (2.0 * length_mm * 1e-3 * math.sqrt(max(dk, 1.0)))


@dataclass(frozen=True)
class StitchCap:
    """A capacitor across a split, *distance_mm* along the gap from the trace."""
    name: str
    distance_mm: float
    c_f: float


@dataclass
class GapModel:
    """What one crossing puts in series with the line."""
    kind: str                           # CLOSED or OPEN
    #: Series inductance (closed openings; 0 otherwise).
    l_h: float = 0.0
    #: Split: the plane pair beyond it (spacing mm, Dk, loss tangent,
    #: source radius mm), or ``None``.
    pair: tuple[float, float, float, float] | None = None
    #: Split: capacitor branches ``(name, C, ESR, ESL + gap inductance)``.
    caps: tuple[tuple[str, float, float, float], ...] = ()
    #: Closed: where the opening is half a wavelength long (Hz); 0 unknown.
    f_half_hz: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def modelled(self) -> bool:
        return self.l_h > 0 or self.pair is not None or bool(self.caps)

    def impedance(self, f_hz: np.ndarray) -> np.ndarray:
        """Series impedance (ohm) at *f_hz*."""
        f = np.maximum(np.asarray(f_hz, float), 1.0)
        w = 2.0 * math.pi * f
        if self.kind == CLOSED:
            return 1j * w * self.l_h
        y = np.zeros(f.shape, complex)
        if self.pair is not None:
            h, dk, tan_d, r0 = self.pair
            y += 1.0 / (2.0 * plane_pair_edge_z(f, h, dk, tan_d, r0))
        for _name, c, esr, l in self.caps:
            y += 1.0 / (esr + 1j * w * l + 1.0 / (1j * w * c))
        return 1.0 / y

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
            if self.f_half_hz > 0:
                text += f" (holds well below {self.f_half_hz / 1e9:.1f} GHz)"
            return text
        z = complex(self.impedance(np.array([1e9]))[0])
        via = []
        if self.pair is not None:
            via.append(f"the plane {self.pair[0]:.2f} mm beyond")
        if self.caps:
            via.append(", ".join(c[0] for c in self.caps[:3]))
        return (f"modelled through {' and '.join(via)}: {z.real:.1f} "
                f"{'+' if z.imag >= 0 else '-'} j{abs(z.imag):.1f} Ω in series at 1 GHz")


def split_cap_branch(cap: StitchCap, gap_mm: float, width_mm: float, d_mm: float,
                     below_mm: float | None, esr_ohm: float, esl_h: float
                     ) -> tuple[str, float, float, float]:
    """A stitching capacitor as a branch across the split: its C, ESR, and
    its ESL plus the inductance of the gap between the trace and it (one
    side of a slot: twice a slot twice as long, crossed at its middle)."""
    reach = max(cap.distance_mm, gap_mm)
    l_side = 2.0 * slot_inductance(round(2.0 * reach, 3), round(gap_mm, 3), round(width_mm, 4),
                                   round(d_mm, 4), None, below_mm)
    return cap.name, cap.c_f, esr_ohm, esl_h + l_side
