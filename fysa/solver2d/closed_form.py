"""Closed-form line impedances, to validate the field solver against.

* :func:`stripline_z0`, :func:`coupled_stripline_z0` - Cohn's conformal-
  mapping results for a zero-thickness strip (or broadside-aligned pair of
  strips, edge-coupled) centred between two infinite ground planes in a
  homogeneous dielectric. **Exact** for that geometry.
  S. B. Cohn, "Characteristic impedance of the shielded-strip transmission
  line", IRE Trans. MTT, 1954; "Shielded coupled-strip transmission line",
  IRE Trans. MTT, 1955.
* :func:`microstrip_z0` - Hammerstad & Jensen's microstrip formulas for a
  zero-thickness strip over an infinite ground plane, quoted as better than
  0.01 % (air impedance, w/h <= 1000) and 0.2 % (effective permittivity,
  0.01 <= w/h <= 100, Dk <= 128) against exact numerical results.
  E. Hammerstad, O. Jensen, "Accurate models for microstrip computer-aided
  design", IEEE MTT-S Digest, 1980.

All lengths in any consistent unit; impedances in ohms.
"""
from __future__ import annotations

import math

from scipy.special import ellipk

ETA0 = 376.730313668          # free-space wave impedance, ohms


def _k_ratio(k: float) -> float:
    """K(k) / K(k') with k' = sqrt(1 - k^2) (scipy's ellipk takes m = k^2)."""
    return float(ellipk(k * k) / ellipk(1.0 - k * k))


def stripline_z0(w: float, b: float, er: float) -> float:
    """Zero-thickness strip of width *w* centred between planes *b* apart."""
    k = 1.0 / math.cosh(math.pi * w / (2.0 * b))
    return ETA0 / (4.0 * math.sqrt(er)) * _k_ratio(k)


def coupled_stripline_z0(w: float, s: float, b: float, er: float) -> tuple[float, float]:
    """Even- and odd-mode impedance of two zero-thickness strips of width *w*,
    edge gap *s*, centred between planes *b* apart."""
    a = math.tanh(math.pi * w / (2.0 * b))
    c = math.pi * (w + s) / (2.0 * b)
    ke = a * math.tanh(c)
    ko = a / math.tanh(c)
    z = ETA0 / (4.0 * math.sqrt(er))
    return z / _k_ratio(ke), z / _k_ratio(ko)


def microstrip_eps_eff(w: float, h: float, er: float) -> float:
    u = w / h
    a = (1.0 + math.log((u ** 4 + (u / 52.0) ** 2) / (u ** 4 + 0.432)) / 49.0
         + math.log(1.0 + (u / 18.1) ** 3) / 18.7)
    b = 0.564 * ((er - 0.9) / (er + 3.0)) ** 0.053
    return (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 + 10.0 / u) ** (-a * b)


def microstrip_z0_air(w: float, h: float) -> float:
    u = w / h
    f = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return ETA0 / (2.0 * math.pi) * math.log(f / u + math.sqrt(1.0 + (2.0 / u) ** 2))


def microstrip_z0(w: float, h: float, er: float) -> float:
    """Zero-thickness strip of width *w* at height *h* over a ground plane,
    substrate Dk *er*, air above."""
    return microstrip_z0_air(w, h) / math.sqrt(microstrip_eps_eff(w, h, er))


def microstrip_z0_thick(w: float, h: float, t: float, er: float) -> float:
    """Hammerstad & Jensen with their strip-thickness correction (a strip
    *t* thick, bare, air above)."""
    u = w / h
    tn = t / h
    if tn <= 0.0:
        return microstrip_z0(w, h, er)
    coth2 = 1.0 / math.tanh(math.sqrt(6.517 * u)) ** 2
    du1 = tn / math.pi * math.log(1.0 + 4.0 * math.e / (tn * coth2))
    dur = 0.5 * (1.0 + 1.0 / math.cosh(math.sqrt(max(er - 1.0, 0.0)))) * du1
    u1, ur = u + du1, u + dur
    z_u1 = microstrip_z0_air(u1, 1.0)
    z_ur = microstrip_z0_air(ur, 1.0)
    eeff = microstrip_eps_eff(ur, 1.0, er) * (z_u1 / z_ur) ** 2
    return z_ur / math.sqrt(eeff)


def microstrip_z0_wheeler(w: float, h: float, t: float, er: float) -> float:
    """Wheeler's 1977 microstrip formula with his strip-thickness correction
    (the form in IPC-2141A and in Wadell's handbook), an independent
    published check on a thick strip. Quoted to about 2 %.
    H. A. Wheeler, "Transmission-line properties of a strip on a dielectric
    sheet on a plane", IEEE Trans. MTT, 1977."""
    we = w
    if t > 0.0:
        dw = t / math.pi * math.log(4.0 * math.e / math.sqrt(
            (t / h) ** 2 + ((1.0 / math.pi) / (w / t + 1.1)) ** 2))
        we = w + dw * (1.0 + 1.0 / er) / 2.0
    a = (14.0 + 8.0 / er) / 11.0 * (4.0 * h / we)
    return ETA0 / (2.0 * math.pi * math.sqrt(2.0 * (er + 1.0))) * math.log(
        1.0 + (4.0 * h / we) * (a + math.sqrt(a * a + (1.0 + 1.0 / er) / 2.0 * math.pi ** 2)))


def stripline_z0_thick(w: float, b: float, t: float, er: float) -> float:
    """Wheeler's 1978 formula for a strip *t* thick centred between planes
    *b* apart (the form in Pozar's textbook), quoted to 0.5 % for
    w / (b - t) < 10.
    H. A. Wheeler, "Transmission-line properties of a strip line between
    parallel planes", IEEE Trans. MTT, 1978."""
    x = t / b
    we = w
    if t > 0.0:
        m = 2.0 / (1.0 + 2.0 / 3.0 * x / (1.0 - x))
        we = w + t / math.pi * (1.0 - 0.5 * math.log(
            (x / (2.0 - x)) ** 2 + (0.0796 * x / (w / b + 1.1 * x)) ** m))
    a = 8.0 / math.pi * (b - t) / we
    return 30.0 / math.sqrt(er) * math.log(
        1.0 + 4.0 / math.pi * (b - t) / we * (a + math.sqrt(a * a + 6.27)))
