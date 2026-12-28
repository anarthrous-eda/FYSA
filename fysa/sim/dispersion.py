"""Microstrip dispersion: how a microstrip's effective Dk and impedance rise
with frequency.

A microstrip's field is partly in the board and partly in air. As frequency
rises more of it is drawn into the board, so the line gets slower. The 2D
field solver is quasi-static and gives the low-frequency values only; this
module gives the ratio to put on them.

* Effective Dk: M. Kirschning and R. H. Jansen, "Accurate model for effective
  dielectric constant of microstrip with validity up to millimetre-wave
  frequencies", Electronics Letters 18(6), 1982, pp. 272-273. Quoted as
  better than 0.6 % for 0.1 <= w/h <= 100, 1 <= Dk <= 20, h/lambda0 <= 0.13.
* Impedance (power-current definition): R. H. Jansen and M. Kirschning,
  "Arguments and an accurate model for the power-current formulation of
  microstrip characteristic impedance", AEU 37, 1983, pp. 108-112, for
  0.1 <= w/h <= 10, 1 <= Dk <= 18, h/lambda0 <= 0.1.

The papers themselves are not free to read. The coefficients and ranges are
from the Qucs technical papers (section "Single microstrip line") and were
compared term by term with the source of Qucs and of scikit-rf, which agree.

**What goes into a line.** ``L`` is multiplied by ``z sqrt(e)`` and ``C`` by
``sqrt(e) / z``, with ``e`` and ``z`` the ratios of effective Dk and of
impedance to their static values. The static values stay the field solver's.

**Not counted twice.** The wideband dielectric (:mod:`fysa.sim.loss`) makes
the *material's* Dk fall with frequency. That is a different effect, and it
scales a line's static effective Dk and the board's Dk alike, so the ratio
``e`` here multiplies it. (The formula's own weak dependence on Dk is taken at
the 1 GHz value.)

**Outside the published range** ``w/h`` and Dk are held at the limit. Past the
frequency limit the impedance ratio is held, because its formula grows
without bound there; the effective Dk formula is left to run on, as it climbs
smoothly to the board's own Dk, which is the physical limit.

**Where it is an approximation.** The formulas are for one bare trace on one
dielectric. A soldermask enters through the static effective Dk only, several
plies through their combined Dk. Coupled traces and ground copper beside the
trace are not covered: see :mod:`fysa.sim.netcircuit`.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

C0 = 299_792_458.0
#: Published ranges: w/h, Dk and h / free-space wavelength.
EPS_W_H, EPS_DK, EPS_H_LAMBDA = (0.1, 100.0), (1.0, 20.0), 0.13
Z_W_H, Z_DK, Z_H_LAMBDA = (0.1, 10.0), (1.0, 18.0), 0.1
#: Frequency times height (GHz mm) per unit of h / lambda0.
_FN_PER_H_LAMBDA = C0 * 1e-6


def eps_eff_at(fn: ArrayLike, u: float, dk: float, eps_eff: float) -> np.ndarray:
    """Effective Dk at normalised frequency *fn* (GHz mm) of a microstrip of
    ``w/h`` *u* whose static effective Dk is *eps_eff*."""
    fn = np.asarray(fn, float)
    p1 = (0.27488 + (0.6315 + 0.525 / (1.0 + 0.0157 * fn) ** 20) * u
          - 0.065683 * np.exp(-8.7513 * u))
    p2 = 0.33622 * (1.0 - np.exp(-0.03442 * dk))
    p3 = 0.0363 * np.exp(-4.6 * u) * (1.0 - np.exp(-(fn / 38.7) ** 4.97))
    p4 = 1.0 + 2.751 * (1.0 - np.exp(-(dk / 15.916) ** 8))
    p = p1 * p2 * ((0.1844 + p3 * p4) * fn) ** 1.5763
    return dk - (dk - eps_eff) / (1.0 + p)


def impedance_ratio(fn: ArrayLike, u: float, dk: float, eps_eff: float,
                    eps_eff_f: ArrayLike) -> np.ndarray:
    """``Z(f) / Z(0)`` with *eps_eff_f* the effective Dk at *fn*. R1, R2 and
    R6 are capped at 20, as the paper advises (they are only used in
    ``exp(-R)``)."""
    fn, ef = np.asarray(fn, float), np.asarray(eps_eff_f, float)
    r1 = min(0.03891 * dk ** 1.4, 20.0)
    r2 = min(0.267 * u ** 7, 20.0)
    r3 = 4.766 * np.exp(-3.228 * u ** 0.641)
    r4 = 0.016 + (0.0514 * dk) ** 4.524
    r5 = (fn / 28.843) ** 12
    r6 = min(22.20 * u ** 1.92, 20.0)
    r7 = 1.206 - 0.3144 * np.exp(-r1) * (1.0 - np.exp(-r2))
    r8 = 1.0 + 1.275 * (1.0 - np.exp(-0.004625 * r3 * dk ** 1.674 * (fn / 18.365) ** 2.745))
    r9 = (5.086 * r4 * r5 / (0.3838 + 0.386 * r4) * np.exp(-r6) / (1.0 + 1.2992 * r5)
          * (dk - 1.0) ** 6 / (1.0 + 10.0 * (dk - 1.0) ** 6))
    r10 = 0.00044 * dk ** 2.136 + 0.0184
    r11 = (fn / 19.47) ** 6 / (1.0 + 0.0962 * (fn / 19.47) ** 6)
    r12 = 1.0 / (1.0 + 0.00245 * u * u)
    r13 = 0.9408 * ef ** r8 - 0.9603
    r14 = (0.9408 - r9) * eps_eff ** r8 - 0.9603
    r15 = 0.707 * r10 * (fn / 12.3) ** 1.097
    r16 = 1.0 + 0.0503 * dk * dk * r11 * (1.0 - np.exp(-(u / 15.0) ** 6))
    r17 = r7 * (1.0 - 1.1241 * r12 / r16 * np.exp(-0.026 * fn ** 1.15656 - r15))
    return (r13 / r14) ** r17


@dataclass(frozen=True, slots=True)
class Microstrip:
    """One microstrip: width and height above its plane (m), the Dk of the
    dielectric between them, and its static effective Dk."""
    width_m: float
    height_m: float
    dk: float
    eps_eff: float

    @property
    def u(self) -> float:
        return self.width_m / self.height_m

    @property
    def applies(self) -> bool:
        """False where there is nothing to rise towards: an air line, or a
        mask so thick or dense that the static value is already at the
        board's Dk."""
        return self.height_m > 0 and 1.0 < self.eps_eff < self.dk

    def ratios(self, f: ArrayLike) -> tuple[np.ndarray, np.ndarray]:
        """``(L ratio, C ratio)`` over frequency (Hz); both 1 at DC."""
        f = np.maximum(np.asarray(f, float), 0.0)
        if not self.applies:
            return np.ones(f.shape), np.ones(f.shape)
        fn = f * self.height_m * 1e-6                      # Hz m -> GHz mm
        dk = min(self.dk, EPS_DK[1])
        ee = min(self.eps_eff, dk)
        e = eps_eff_at(fn, float(np.clip(self.u, *EPS_W_H)), dk, ee) / ee
        fz = np.minimum(fn, Z_H_LAMBDA * _FN_PER_H_LAMBDA)
        uz, dkz = float(np.clip(self.u, *Z_W_H)), min(self.dk, Z_DK[1])
        ez = min(self.eps_eff, dkz)
        z = impedance_ratio(fz, uz, dkz, ez, eps_eff_at(fz, uz, dkz, ez))
        root = np.sqrt(e)
        return z * root, root / z

    def eps_ratio(self, f: ArrayLike) -> np.ndarray:
        """Effective Dk over its static value."""
        l, c = self.ratios(f)
        return l * c

    def f_limit_hz(self) -> float:
        """The top of the range the effective Dk formula was published for."""
        return EPS_H_LAMBDA * C0 / self.height_m

    def outside(self, f_hz: float = 0.0) -> str:
        """What puts the cross-section, or a signal reaching *f_hz* on it,
        outside the published range; '' where nothing does."""
        if not EPS_W_H[0] <= self.u <= EPS_W_H[1]:
            return f"width / height is {self.u:.2g}, outside {EPS_W_H[0]:g} to {EPS_W_H[1]:g}"
        if self.dk > EPS_DK[1]:
            return f"Dk is {self.dk:.3g}, above {EPS_DK[1]:g}"
        if f_hz > self.f_limit_hz():
            return f"it ends at {self.f_limit_hz() / 1e9:.3g} GHz for this height"
        return ""


#: A rise in effective Dk below this at a signal's highest frequency is not
#: worth a note.
DISPERSION_NOTE = 0.01


def add_dispersion(m: Microstrip, l_per_m: float, c_per_m: float, r_fn, g_fn):
    """The ``(r_fn, g_fn)`` of a line (what :meth:`fysa.sim.circuit.Circuit.add_mtl`
    takes beyond jwL and jwC; None for lossless) with *m*'s dispersion put on
    its external L and its whole shunt admittance, so the loss tangent stays.
    The functions given may return (F,) or (F, 1, 1)."""
    if not m.applies:
        return r_fn, g_fn

    def like(k: np.ndarray, base) -> np.ndarray:
        return k[:, None, None] if np.ndim(base) == 3 else k

    def r(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(np.asarray(f, float), 1.0)
        base = r_fn(f) if r_fn is not None else 0.0
        return base + like(2j * np.pi * fr * l_per_m * (m.ratios(fr)[0] - 1.0), base)

    def g(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(np.asarray(f, float), 1.0)
        k = m.ratios(fr)[1]
        base = g_fn(f) if g_fn is not None else 0.0
        return base * like(k, base) + like(2j * np.pi * fr * c_per_m * (k - 1.0), base)
    return r, g
