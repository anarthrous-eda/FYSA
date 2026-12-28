"""Per-unit-length loss of PCB transmission lines, vectorised over frequency.

Every function takes ``f`` as a scalar or numpy array of hertz; ``f = 0`` is
allowed and gives the DC values.

Conductor loss
--------------
* Skin depth ``delta = 1 / sqrt(pi f mu0 sigma)`` and surface resistance
  ``Rs = sqrt(pi f mu0 / sigma)`` of a good conductor (Ramo, Whinnery and
  Van Duzer 1994).
* Trace: DC resistance ``Rdc = 1 / (sigma w t)``.
* Skin-effect resistance of trace and planes together, by Wheeler's
  incremental inductance rule (H. A. Wheeler, "Formulas for the skin effect",
  Proc. IRE, 1942): ``Rac = K Rs / mu0 * dL/dn``, with ``dL/dn`` the rate at
  which the line's external inductance grows as every copper surface recedes
  by ``n``, and ``K`` the roughness factor. That counts the current gathering
  at the trace's edges and on the faces nearest the planes. The inductance is
  that of the published thick-strip formulas in
  :mod:`fysa.solver2d.closed_form` with air for the dielectric (Hammerstad and
  Jensen for a microstrip; Wheeler 1978 for a stripline, the two sides of an
  off-centre one taken as half of each centred line). Against the same rule
  applied to FYSA's field solver it is within 3 % for microstrip and centred
  stripline, and 7 % for a stripline five times nearer one plane.
* With no plane given the current is spread evenly round the trace,
  ``Rs / (2 (w + t))``: low, as neither crowding nor the planes are counted.
* DC to AC transition: ``R = sqrt(Rdc^2 + Rac^2)``, with ``Rac`` the sum of
  trace and plane terms. This root-sum-square blend is the usual engineering
  fit (e.g. Bogatin 2018); it is exact in both limits and within about 30 %
  around ``delta ~ t / 2``, where no closed form is exact.
* Internal inductance: a good conductor's surface impedance is
  ``(1 + j) Rs``, so above the transition ``omega L_int = Rac``. Below it the
  internal inductance tends to a DC constant, taken as the round-wire value
  ``mu0 / (8 pi)``; the two are combined as ``1 / L_int = omega / Rac +
  8 pi / mu0``. This keeps ``R + j omega L`` close to causal without a full
  field solution; it is an approximation of a few percent of L at most.

Roughness (multipliers on ``Rac``)
----------------------------------
* :class:`Hammerstad`: ``1 + (2 / pi) atan(1.4 (Rq / delta)^2)``
  (Hammerstad and Jensen 1980). Saturates at 2, which understates loss of
  rough foils above a few GHz.
* :class:`Huray`: the "snowball" model, ``A_matte / A_flat + (N 4 pi a^2 /
  A_flat) / (1 + delta / a + delta^2 / (2 a^2))`` for spheres of radius
  ``a``, ``N / A_flat`` per unit flat area (Huray et al. 2010; the cannonball
  parameterisation of Simonovich 2015).
* :class:`Groisse`: ``1 + exp(-(delta / (2 Rq))^1.6)`` (Groisse et al. 1996).
  Like Hammerstad it saturates at 2.

Typical surface roughness (Rq, rms): standard electrodeposited (ED) foil
about 1-2 um on the drum-side-treated face; reverse-treated (RTF) about
0.5-1 um; very-low-profile (VLP / HVLP) about 0.2-0.5 um. Typical Huray
values: sphere radius 0.3-0.6 um with ``N 4 pi a^2 / A_flat`` of about 0.5
(HVLP) to 2 (standard ED).

Dielectric loss
---------------
* Constant loss tangent: ``G = omega C tan(delta)``. Not causal over a wide
  band but adequate near the frequency where Dk / Df were measured.
* Djordjevic-Sarkar wideband Debye model (Djordjevic et al. 2001)::

      eps(omega) = eps_inf + d_eps / ln(w2 / w1) * ln((w2 + j omega) / (w1 + j omega))

  with ``w1, w2 = 2 pi f_low, 2 pi f_high``; ``d_eps`` and ``eps_inf`` are
  chosen so ``eps'`` and ``tan(delta)`` match Dk and Df at ``f_ref`` exactly.
  It is causal (Kramers-Kronig consistent), ``eps'`` falls slowly with
  frequency and ``tan(delta)`` is almost flat between ``f_low`` and ``f_high``.
  Returned as ``eps' - j eps''`` (``eps'' >= 0``, engineering ``e^{j omega t}``
  convention).

Attenuation comes from the exact propagation constant ``gamma = sqrt((R +
j omega L)(G + j omega C))``; ``alpha_dB = 20 log10(e) Re(gamma)``. Insertion
loss assumes matched terminations (no mismatch ripple).

What is left out: proximity effect between neighbouring traces (a tightly
coupled pair loses a little more), the frequency dependence of the external
inductance, and anisotropic or inhomogeneous dielectrics (a microstrip's
effective Dk is the caller's job through ``C``).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike

from fysa.solver2d.closed_form import ETA0, microstrip_z0_thick, stripline_z0_thick

MU0 = 4e-7 * math.pi * 1.00000000055
#: Conductivity of annealed copper (S/m).
SIGMA_COPPER = 5.8e7
#: 20 log10(e): nepers to decibels.
NP_TO_DB = 20.0 / math.log(10.0)


def _f(f: ArrayLike) -> np.ndarray:
    return np.asarray(f, dtype=float)


def skin_depth(f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray:
    """Skin depth (m); infinite at DC."""
    f = _f(f)
    with np.errstate(divide="ignore"):
        return 1.0 / np.sqrt(math.pi * f * MU0 * sigma)


def surface_resistance(f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray:
    """Surface resistance ``Rs = sqrt(pi f mu0 / sigma)`` (ohm per square)."""
    return np.sqrt(math.pi * _f(f) * MU0 / sigma)


class Roughness(Protocol):
    def factor(self, f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray: ...


@dataclass(frozen=True, slots=True)
class Hammerstad:
    """Hammerstad-Jensen roughness; ``rms_m`` is the rms roughness Rq (m)."""
    rms_m: float

    def factor(self, f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray:
        d = skin_depth(f, sigma)
        return 1.0 + (2.0 / math.pi) * np.arctan(1.4 * (self.rms_m / d) ** 2)


@dataclass(frozen=True, slots=True)
class Huray:
    """Huray snowball roughness: spheres of radius ``sphere_radius_m``,
    ``n_per_area_m2`` of them per unit flat area, on a matte surface whose
    area is ``matte_ratio`` times the flat area."""
    sphere_radius_m: float
    n_per_area_m2: float
    matte_ratio: float = 1.0

    def factor(self, f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray:
        a = self.sphere_radius_m
        d = skin_depth(f, sigma)
        coverage = self.n_per_area_m2 * 4.0 * math.pi * a * a
        with np.errstate(invalid="ignore"):
            term = coverage / (1.0 + d / a + d * d / (2.0 * a * a))
        return self.matte_ratio + np.nan_to_num(term, nan=0.0)


@dataclass(frozen=True, slots=True)
class Groisse:
    """Groisse roughness; ``rms_m`` is the rms roughness Rq (m)."""
    rms_m: float

    def factor(self, f: ArrayLike, sigma: float = SIGMA_COPPER) -> np.ndarray:
        d = skin_depth(f, sigma)
        return 1.0 + np.exp(-((d / (2.0 * self.rms_m)) ** 1.6))


def dc_resistance(width_m: float, thickness_m: float, sigma: float = SIGMA_COPPER) -> float:
    """DC resistance of a rectangular trace (ohm/m)."""
    return 1.0 / (sigma * width_m * thickness_m)


@lru_cache(maxsize=4096)
def _wheeler_per_m(w: float, t: float, h: float, h2: float | None) -> float:
    """``Rac / Rs`` (1/m) of a smooth line by the incremental inductance rule
    (see the module docstring): ``(dL/dn) / mu0`` with ``L = mu0 Z / eta0`` of
    the air-filled line."""
    def z_air(n: float) -> float:
        # Every copper surface receded by n.
        wn, tn, hn = w - 2.0 * n, t - 2.0 * n, h + 2.0 * n
        if h2 is None:
            return microstrip_z0_thick(wn, hn, tn, 1.0)
        za = stripline_z0_thick(wn, 2.0 * hn + tn, tn, 1.0)
        zb = stripline_z0_thick(wn, 2.0 * (h2 + 2.0 * n) + tn, tn, 1.0)
        return 2.0 * za * zb / (za + zb)
    n = 1e-3 * min(w, t, h)
    return (z_air(n) - z_air(-n)) / (2.0 * n * ETA0)


def ac_resistance(
    f: ArrayLike,
    width_m: float,
    thickness_m: float,
    *,
    sigma: float = SIGMA_COPPER,
    roughness: Roughness | None = None,
    h_m: float | None = None,
    h2_m: float | None = None,
    per_rs: float | None = None,
) -> np.ndarray:
    """Skin-effect resistance (ohm/m), roughness included; no DC blend.
    ``h_m`` is the height to the plane of a microstrip, or with ``h2_m`` the
    distances to the two planes of a stripline; the planes' loss is counted.
    ``per_rs`` (1/m) is the smooth copper's ratio to the surface resistance
    where the field solver has it (:attr:`fysa.solver2d.lines.LineParams.rac_per_rs`),
    and then stands in for the closed form."""
    f = _f(f)
    rs = surface_resistance(f, sigma)
    k = roughness.factor(f, sigma) if roughness is not None else 1.0
    if per_rs is not None:
        return k * rs * per_rs
    if h_m is None:
        return k * rs / (2.0 * (width_m + thickness_m))
    return k * rs * _wheeler_per_m(width_m, thickness_m, h_m, h2_m)


def conductor_resistance(
    f: ArrayLike,
    width_m: float,
    thickness_m: float,
    *,
    sigma: float = SIGMA_COPPER,
    roughness: Roughness | None = None,
    h_m: float | None = None,
    h2_m: float | None = None,
) -> np.ndarray:
    """Conductor resistance R(f) (ohm/m): ``sqrt(Rdc^2 + Rac^2)``."""
    rdc = dc_resistance(width_m, thickness_m, sigma)
    rac = ac_resistance(
        f, width_m, thickness_m, sigma=sigma, roughness=roughness, h_m=h_m, h2_m=h2_m
    )
    return np.sqrt(rdc * rdc + rac * rac)


def internal_inductance(f: ArrayLike, rac: ArrayLike) -> np.ndarray:
    """Internal inductance (H/m) from the skin-effect resistance: ``Rac /
    omega`` at high frequency, ``mu0 / (8 pi)`` at DC."""
    w = 2.0 * math.pi * _f(f)
    rac = np.asarray(rac, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv_ac = np.where(rac > 0.0, w / np.where(rac > 0.0, rac, 1.0), 0.0)
    return 1.0 / (inv_ac + 8.0 * math.pi / MU0)


def djordjevic_sarkar(
    f: ArrayLike,
    dk_ref: float,
    df_ref: float,
    f_ref: float = 1e9,
    f_low: float = 1e3,
    f_high: float = 1e12,
) -> np.ndarray:
    """Complex relative permittivity ``eps' - j eps''`` of the
    Djordjevic-Sarkar model fitted to Dk and Df at ``f_ref``."""
    w1, w2, wr = (2.0 * math.pi * x for x in (f_low, f_high, f_ref))
    span = math.log(w2 / w1)
    shape_r = np.log((w2 + 1j * wr) / (w1 + 1j * wr))
    d_eps = dk_ref * df_ref * span / (-shape_r.imag)
    eps_inf = dk_ref - d_eps / span * shape_r.real
    w = 2.0 * math.pi * _f(f)
    return eps_inf + d_eps / span * np.log((w2 + 1j * w) / (w1 + 1j * w))


def series_impedance(f: ArrayLike, widths_m: Sequence[float], thickness_m: float,
                     per_rs: np.ndarray, roughness: Roughness | None = None) -> np.ndarray:
    """``(F, N, N)`` series impedance beyond j omega L(external) of *N* lines
    (ohm/m) from the field solver's matrix *per_rs* (1/m): the resistance of
    each blended with its DC value, the internal inductance that goes with it,
    and the terms between lines (proximity effect, the shared plane) scaled as
    the lines' own."""
    f = _f(f)
    per_rs = np.asarray(per_rs, float)
    w = 2.0 * math.pi * f
    share = np.zeros((len(f), len(widths_m)), complex)       # of each line's own Rac
    rac1 = ac_resistance(f, widths_m[0], thickness_m, roughness=roughness, per_rs=1.0)
    own = np.zeros_like(share)
    for i, wm in enumerate(widths_m):
        rac = rac1 * per_rs[i, i]
        rdc = dc_resistance(wm, thickness_m)
        own[:, i] = np.sqrt(rdc * rdc + rac * rac) + 1j * w * internal_inductance(f, rac)
        rac_of = rac / np.sqrt(rdc * rdc + rac * rac)
        share[:, i] = rac_of * (1 + 1j)
    out = np.zeros((len(f), len(widths_m), len(widths_m)), complex)
    for i in range(len(widths_m)):
        out[:, i, i] = own[:, i]
        for j in range(i):
            z = rac1 * per_rs[i, j] * np.sqrt(share[:, i] * share[:, j])
            out[:, i, j] = out[:, j, i] = z
    return out


def dielectric_admittance(f: ArrayLike, g_per_omega: np.ndarray, f_ref: float = 1e9
                          ) -> np.ndarray:
    """``(F, N, N)`` shunt admittance beyond j omega C of lines whose field
    solution at *f_ref* has *g_per_omega* (S/m per rad/s): the loss of each
    dielectric counted by its share of the field, and the fall of C with
    frequency that a Djordjevic-Sarkar material must have with it (both are
    proportional to the loss tangent)."""
    f = _f(f)
    eps = djordjevic_sarkar(f, 1.0, 1.0, f_ref)
    k = 2.0 * math.pi * f * (-eps.imag + 1j * (eps.real - 1.0))
    return k[:, None, None] * np.asarray(g_per_omega, float)[None]


def dielectric_conductance(f: ArrayLike, c_per_m: ArrayLike, df: float) -> np.ndarray:
    """``G = omega C tan(delta)`` (S/m) for a constant loss tangent."""
    return 2.0 * math.pi * _f(f) * np.asarray(c_per_m, dtype=float) * df


def dielectric_conductance_ds(
    f: ArrayLike,
    c_per_m_at_ref: float,
    dk_ref: float,
    df_ref: float,
    f_ref: float = 1e9,
    f_low: float = 1e3,
    f_high: float = 1e12,
) -> tuple[np.ndarray, np.ndarray]:
    """``(G, C)`` (S/m, F/m) of a homogeneous dielectric following the
    Djordjevic-Sarkar model; ``c_per_m_at_ref`` is C at Dk ``dk_ref``."""
    eps = djordjevic_sarkar(f, dk_ref, df_ref, f_ref, f_low, f_high)
    scale = c_per_m_at_ref / dk_ref
    c = scale * eps.real
    g = 2.0 * math.pi * _f(f) * scale * (-eps.imag)
    return g, c


def attenuation_np_per_m(
    f: ArrayLike, r: ArrayLike, l: ArrayLike, g: ArrayLike, c: ArrayLike
) -> np.ndarray:
    """``Re(gamma)`` (Np/m) from the exact propagation constant."""
    jw = 2j * math.pi * _f(f)
    gamma = np.sqrt((np.asarray(r) + jw * np.asarray(l)) * (np.asarray(g) + jw * np.asarray(c)))
    return np.abs(gamma.real)


def attenuation_db_per_m(
    f: ArrayLike, r: ArrayLike, l: ArrayLike, g: ArrayLike, c: ArrayLike
) -> np.ndarray:
    """Attenuation (dB/m) from the exact propagation constant."""
    return NP_TO_DB * attenuation_np_per_m(f, r, l, g, c)


def insertion_loss_db(
    f: ArrayLike, r: ArrayLike, l: ArrayLike, g: ArrayLike, c: ArrayLike, length_m: float
) -> np.ndarray:
    """Matched-line insertion loss (dB, positive) of ``length_m``."""
    return attenuation_db_per_m(f, r, l, g, c) * length_m


@dataclass(frozen=True)
class LineLoss:
    """RLGC of one line over frequency (SI per metre)."""
    f: np.ndarray
    r: np.ndarray
    l: np.ndarray
    g: np.ndarray
    c: np.ndarray

    def z0(self) -> np.ndarray:
        """Complex characteristic impedance (at DC: ``sqrt(R / G)``)."""
        jw = 2j * math.pi * self.f
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.sqrt((self.r + jw * self.l) / (self.g + jw * self.c))

    def attenuation_db_per_m(self) -> np.ndarray:
        return attenuation_db_per_m(self.f, self.r, self.l, self.g, self.c)

    def conductor_db_per_m(self) -> np.ndarray:
        """Low-loss split: conductor part ``R / (2 Z0)`` with ``Z0 = sqrt(L / C)``."""
        return NP_TO_DB * self.r / (2.0 * np.sqrt(self.l / self.c))

    def dielectric_db_per_m(self) -> np.ndarray:
        """Low-loss split: dielectric part ``G Z0 / 2``."""
        return NP_TO_DB * self.g * np.sqrt(self.l / self.c) / 2.0

    def insertion_loss_db(self, length_m: float) -> np.ndarray:
        return self.attenuation_db_per_m() * length_m


def rlgc(
    f: ArrayLike,
    l_per_m: float,
    c_per_m: float,
    *,
    width_m: float,
    thickness_m: float,
    df: float,
    dk: float,
    h_m: float | None = None,
    h2_m: float | None = None,
    sigma: float = SIGMA_COPPER,
    roughness: Roughness | None = None,
    wideband: bool = True,
    f_ref: float = 1e9,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``(R, L, G, C)`` arrays over ``f``. ``l_per_m`` / ``c_per_m`` are the
    lossless (external) values with Dk ``dk``; L gains the internal
    inductance, and with ``wideband`` C and G follow Djordjevic-Sarkar fitted
    at ``f_ref``, otherwise C is constant and Df is flat."""
    f = _f(f)
    rac = ac_resistance(
        f, width_m, thickness_m, sigma=sigma, roughness=roughness, h_m=h_m, h2_m=h2_m
    )
    rdc = dc_resistance(width_m, thickness_m, sigma)
    r = np.sqrt(rdc * rdc + rac * rac)
    l = l_per_m + internal_inductance(f, rac)
    if wideband:
        g, c = dielectric_conductance_ds(f, c_per_m, dk, df, f_ref)
    else:
        c = np.full_like(f, c_per_m)
        g = dielectric_conductance(f, c, df)
    return r, l, g, c


def line_loss(f: ArrayLike, l_per_m: float, c_per_m: float, **kwargs) -> LineLoss:
    """:func:`rlgc` bundled as a :class:`LineLoss`."""
    f = _f(f)
    r, l, g, c = rlgc(f, l_per_m, c_per_m, **kwargs)
    return LineLoss(f, r, l, g, c)
