"""An opening in a reference plane as a slot line: its impedance at any
frequency, for all the traces and capacitors that cross it.

A slot of width g in a plane guides a wave along itself, resonates where it
is about half a wavelength long, and radiates into what lies on each side
(off the board, or between two planes). All of that is in one equation along
the slot. Let V(y) be the voltage across it. On each side the plane is a
wall, so the slot is a magnetic current V (and its image) in a uniform
space, and the magnetic field it makes along itself has the transform (from
Maxwell's equations for a magnetic line source, the dual of the
thin-wire equation; R. F. Harrington, *Time-Harmonic Electromagnetic
Fields*, 1961, chapter 3)::

    Y(ky) = sum over the sides of (ky^2 - k^2) G(ky) / (j w mu0)

    half space:            G = K0(a s) / pi
    plane a distance H on: G = exp(-a s) / (2 s H)
                               + sum_m exp(-a s_m) / (s_m H)
    s = sqrt(ky^2 - k^2),  s_m = sqrt(ky^2 - k^2 + (m pi / H)^2)

with a = g / 4, the radius of the round conductor that acts like a flat strip
g wide (the same equivalence as for a strip dipole). That holds where V
changes slowly along the slot. Elsewhere the voltage's spread over the width,
``1 / (pi sqrt(g^2/4 - x^2))``, counts, and K0(a s) becomes the mean of
``I0 K0(s (g/2) sin t)`` over the angle t; the difference is added to both
kinds of side. The m = 0 term is the wave that spreads between the planes. A trace drives the slot with the
magnetic field its current makes on the closed plane,
``h(y) = d / (pi (d^2 + y^2))`` per ampere, whose transform is
``exp(-|ky| d)``; what it feels back is the slot's voltage weighed by the
same h (reciprocity), so the impedances between traces i and j are

    split right across:  Z_ij = (1 / 2 pi) integral h_i h_j e^(j ky (yi - yj)) / Y dky
    closed ends:         Z = h^T A^-1 h,  V in sines that are 0 at both ends

(Galerkin). A **capacitor across the opening** is a further port, a current
fed in over its own width, closed with the capacitor's impedance.

**The dielectrics.** Between two planes the space is uniform. A trace side
with air beyond has a sheet of dielectric d thick on the slot: it is given
the uniform Dk that holds the same static energy at each ky, from the
admittance ``er (1 + er t) / (er + t)``, t = tanh(K d), that the surface of
such a sheet has at spatial frequency K (Laplace's equation), weighed with
the field of a narrow slot, J0(kx g / 2)^2.

Checked against openEMS in ``scripts/validate_plane_gap.py``. Left out: the
wave guided by the dielectric sheet itself, the ends of real planes (a split
goes on for ever here), and the change across the slot's width, so that a
slot should be narrow against a wavelength (1 mm: to beyond 20 GHz).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.special import i0e, j0, k0, k0e, kv

MU0 = 4e-7 * math.pi
C0 = 299_792_458.0

#: Sines the matrix is solved for; higher ones act on their own.
MODES = 40
MODES_ALONE = 600
#: Beyond this many wave numbers the fields are static.
STATIC = 12.0
F_LOW = 1e7


@dataclass(frozen=True, slots=True)
class Side:
    """What is on one side of the plane: *height_mm* of dielectric, and then
    a *plane* or air."""
    height_mm: float
    dk: float
    tan_d: float = 0.0
    plane: bool = True


@dataclass(frozen=True, slots=True)
class Port:
    """A trace (its height *d_mm* over the plane, and the spacing *above_mm*
    of its two planes on a stripline), or with ``d_mm`` 0 a capacitor's pad,
    centred *y_mm* along the opening."""
    y_mm: float
    width_mm: float
    d_mm: float = 0.0
    above_mm: float | None = None


@dataclass(frozen=True, slots=True)
class Opening:
    """An opening *gap_mm* wide that reaches *ends_mm* each way from y = 0;
    None: right across the plane."""
    gap_mm: float
    ends_mm: tuple[float, float] | None
    sides: tuple[Side, Side]


@lru_cache(maxsize=256)
def _sheet_dk(gap: float, d: float, er: float) -> tuple[np.ndarray, np.ndarray]:
    """``(ky, Dk)`` of a sheet *d* thick with air beyond it (1/mm)."""
    ky = np.geomspace(1e-3, 1e2, 40)
    kx = np.concatenate([[0.0], np.geomspace(1e-4, 200.0 / gap, 1500)])
    big = np.hypot(kx[None, :], ky[:, None])
    t = np.tanh(big * d)
    w = j0(kx * gap / 2.0) ** 2 / big
    dx = np.diff(kx)

    def area(v: np.ndarray) -> np.ndarray:
        return ((v[:, 1:] + v[:, :-1]) / 2.0 * dx).sum(axis=1)
    return ky, area(w * er * (1.0 + er * t) / (er + t)) / area(w)


def _dk_at(s: Side, gap: float, ky: np.ndarray) -> np.ndarray:
    if s.plane or s.dk <= 1.0 or s.height_mm <= 0:
        dk = np.full(ky.shape, s.dk if s.plane else 1.0)
    else:
        x, y = _sheet_dk(round(gap, 4), round(s.height_mm, 4), round(s.dk, 4))
        dk = np.interp(np.log(np.maximum(ky.real, 1e-6)), np.log(x), y)
    return dk * (1.0 - 1j * s.tan_d)


@lru_cache(maxsize=1)
def _spread_table() -> tuple[np.ndarray, np.ndarray]:
    """``(ln x, mean I0 K0(2 x sin t) - K0(x))`` for x = a s."""
    x = np.geomspace(1e-3, 1e4, 500)
    t = (np.arange(4000) + 0.5) * math.pi / 8000.0
    u = 2.0 * x[:, None] * np.sin(t)
    return np.log(x), (i0e(u) * k0e(u)).mean(axis=1) - k0(x)


def _g(root: np.ndarray, a: float, s: Side) -> np.ndarray:
    """G of one side at sqrt(ky^2 - k^2) = *root*."""
    lx, extra = _spread_table()
    more = np.interp(np.log(np.abs(a * root)), lx, extra, left=0.0) / math.pi
    return more + _g_round(root, a, s)


def _g_round(root: np.ndarray, a: float, s: Side) -> np.ndarray:
    if not s.plane:
        return (k0(a * root) if np.isrealobj(root) else kv(0, a * root)) / math.pi
    h = s.height_mm
    out = np.exp(-a * root) / (2.0 * root * h)
    m = np.arange(1, int(6.0 * h / (math.pi * a)) + 2)[:, None]
    rm = np.sqrt(root[None, :] ** 2 + (m * math.pi / h) ** 2)
    return out + (np.exp(-a * rm) / rm).sum(axis=0) / h


def _admittance(ky: np.ndarray, w: float, o: Opening, static: bool) -> np.ndarray:
    """Y(ky) in S, lengths in mm."""
    out = np.zeros(ky.shape, complex)
    a = o.gap_mm / 4.0
    for s in o.sides:
        k2 = (w / C0 * 1e-3) ** 2 * _dk_at(s, o.gap_mm, ky)
        d2 = ky ** 2 - k2
        out += d2 * _g(ky.real if static else np.sqrt(d2 + 0j), a, s)
    return out / (1j * w * MU0 * 1e-3)


def _path(k: float, k_max: float, step: float, bend: float) -> tuple[np.ndarray, np.ndarray, int]:
    """Points and weights from 0 to *k_max*, passing above the poles and
    branch points at up to *k*, and how many of them are on that bent part."""
    top = min(STATIC * k, k_max)
    n = int(np.clip(top / step, 200, 1200))
    u = np.linspace(0.0, 1.0, n + 1) ** 1.5 * top
    z = u + 1j * min(0.3 * k, bend) * np.sin(math.pi * np.minimum(u / top, 1.0)) ** 0.5 \
        * (u < top)
    z[0] = 0.0
    rest = [top]
    while rest[-1] < k_max:
        rest.append(rest[-1] + min(0.04 * rest[-1], step))
    z = np.concatenate([z, rest[1:]])
    mid = (z[1:] + z[:-1]) / 2.0
    return mid, np.diff(z), n


def drive_ky(p: Port, ky: np.ndarray) -> np.ndarray:
    """The transform of a port's h(y) about its own centre."""
    out = np.sinc(ky * p.width_mm / (2.0 * math.pi))
    if p.d_mm > 0:
        if p.above_mm is None:
            return out * np.exp(-ky * p.d_mm)
        h, d = p.above_mm, p.d_mm
        return out * np.exp(-ky * d) * (1.0 - np.exp(-2.0 * ky * (h - d))) / (
            1.0 - np.exp(-2.0 * ky * h) + 1e-300)
    return out


def drive_y(p: Port, y: np.ndarray) -> np.ndarray:
    """h(y) of a trace (1/mm)."""
    out = np.zeros_like(y)
    for t, wt in zip(*np.polynomial.legendre.leggauss(12), strict=True):
        u = y - p.y_mm - t * p.width_mm / 2.0
        if p.above_mm is None:
            out += wt / 2.0 * p.d_mm / (math.pi * (p.d_mm ** 2 + u * u))
        else:
            q, h = math.pi * p.d_mm / p.above_mm, p.above_mm
            out += wt / 2.0 * math.sin(q) / (2.0 * h) / (
                np.cosh(np.minimum(math.pi * np.abs(u) / h, 300.0)) - math.cos(q))
    return out


def _split_z(o: Opening, ports: tuple[Port, ...], w: float, k: float) -> np.ndarray:
    far = max((abs(p.y_mm - q.y_mm) for p in ports for q in ports), default=0.0)
    k_max = max(12.0 / p.d_mm if p.d_mm > 0 else 60.0 / p.width_mm for p in ports)
    ky, dk, n = _path(k, max(k_max, 2 * STATIC * k), 0.3 / far if far > 0 else math.inf,
                      1.0 / far if far > 0 else math.inf)
    y = np.concatenate([_admittance(ky[:n], w, o, False), _admittance(ky[n:], w, o, True)])
    h = [drive_ky(p, ky) for p in ports]
    out = np.empty((len(ports), len(ports)), complex)
    for i, p in enumerate(ports):
        for j, q in enumerate(ports[:i + 1]):
            out[i, j] = out[j, i] = np.sum(
                h[i] * h[j] * np.cos(ky * (p.y_mm - q.y_mm)) / y * dk) / math.pi
    return out


@lru_cache(maxsize=64)
def _sines(o: Opening, ports: tuple[Port, ...]) -> np.ndarray:
    """``integral h sin(n pi (y - y0) / L) dy`` per mode and port."""
    lo, hi = o.ends_mm or (0.0, 0.0)
    length = lo + hi
    # Close together near each trace.
    fine = min((p.d_mm for p in ports), default=0.1) / 12.0
    y = [np.linspace(-lo, hi, 4001)]
    y += [p.y_mm + s * np.arange(120) * fine for p in ports for s in (1, -1)]
    pts = np.unique(np.clip(np.concatenate(y), -lo, hi))
    n = np.arange(1, MODES_ALONE + 1)[:, None]
    s = np.sin(n * math.pi * (pts[None, :] + lo) / length)
    return np.stack([np.sum((v[:, 1:] + v[:, :-1]) / 2.0 * np.diff(pts), axis=1)
                     for v in (s * drive_y(p, pts) for p in ports)], axis=1)


def _closed_z(o: Opening, ports: tuple[Port, ...], w: float, k: float) -> np.ndarray:
    assert o.ends_mm is not None
    length = sum(o.ends_mm)
    h = _sines(o, ports)
    kn = np.arange(1, MODES_ALONE + 1) * math.pi / length
    ky, dk, n = _path(k, max(4.0 * kn[MODES - 1], 2 * STATIC * k), math.pi / length / 9.7,
                      1.0 / length)
    y = np.concatenate([_admittance(ky[:n], w, o, False),
                        _admittance(ky[n:], w, o, True)]) * dk / math.pi
    a = np.zeros((MODES, MODES), complex)
    m = kn[:MODES, None]
    near = np.abs(m - ky).min(axis=0) < 5e-4 / length      # 0 / 0 there: step aside
    ky = np.where(near, ky + 1e-3 / length, ky)
    t = m / (m * m - ky * ky)
    for odd in (0, 1):
        # Only sines of one parity act on each other. For them
        # T_n(ky) T_m(-ky) = kn km (2 -+ 2 cos ky L) / ((kn^2 - ky^2)(km^2 - ky^2)).
        i = np.arange(odd, MODES, 2)
        c = 2.0 + (2.0 if odd == 0 else -2.0) * np.cos(ky * length)
        a[np.ix_(i, i)] = (t[i] * (c * y)) @ t[i].T
    z = h[:MODES].T @ np.linalg.solve(a, h[:MODES])
    rest = _admittance(kn[MODES:] + 0j, w, o, True) * length / 2.0
    return z + (h[MODES:].T / rest) @ h[MODES:]


def _z_at(o: Opening, ports: tuple[Port, ...], f: float) -> np.ndarray:
    w = 2.0 * math.pi * f
    k = w / C0 * 1e-3 * math.sqrt(max(s.dk for s in o.sides))
    return (_split_z if o.ends_mm is None else _closed_z)(o, ports, w, k)


@lru_cache(maxsize=256)
def _table(o: Opening, ports: tuple[Port, ...], f_top: float):
    """``Z / (j w)`` over the frequencies, as a spline in ln f."""
    dk = max(s.dk for s in o.sides)
    span = sum(o.ends_mm) if o.ends_mm else 0.0
    step = f_top / 24.0
    if span > 0:
        step = min(step, C0 / (2e-3 * span * math.sqrt(dk)) / 8.0)
    step = max(step, f_top / 90.0)
    f = np.unique(np.concatenate([np.geomspace(F_LOW, step, 9 if span > 0 else 14),
                                  np.arange(step, f_top + step, step)]))
    q = np.array([_z_at(o, ports, x) / (2j * math.pi * x) for x in f])
    return CubicSpline(np.log(f), q, axis=0), f[0], f[-1]


def impedance(o: Opening, ports: tuple[Port, ...], f_hz: np.ndarray) -> np.ndarray:
    """``(F, P, P)``: the impedance matrix (ohm) of *ports* on opening *o*.
    Below 10 MHz the inductance stays what it is there."""
    f = np.maximum(np.atleast_1d(np.asarray(f_hz, float)), 1.0)
    # Round the top up, so that the same opening is solved once for a run.
    top = next(x for x in (2e10, 4e10, 8e10) if x >= min(f.max(), 8e10))
    q, lo, hi = _table(o, ports, top)
    out = 2j * math.pi * f[:, None, None] * q(np.log(np.clip(f, lo, hi)))
    return out
