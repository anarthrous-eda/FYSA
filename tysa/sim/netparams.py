"""Network-parameter conversions (S, Z, Y), renormalisation, mixed-mode,
interpolation and sanity checks.

Every function works on whole sweeps at once: a network is an array of
shape ``(F, N, N)`` (complex), one ``N x N`` matrix per frequency, and the
linear algebra is broadcast over the leading axis.

S parameters use the power-wave (pseudo-wave) definition that Touchstone
uses, with real per-port reference impedances ``z0``::

    S = F (Z - G) (Z + G)^-1 F^-1,   G = diag(z0),  F = diag(1 / (2 sqrt(z0)))

For real ``z0`` that is the familiar ``sqrt(G)^-1 (Z - G)(Z + G)^-1 sqrt(G)``.
``z0`` may be a scalar (every port the same) or a length-N vector.

Conversions to S go through ``(I + G Y)`` rather than ``Z`` where that keeps
them well defined: a series element has no Z matrix but has a Y matrix, a
shunt element the other way round.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _z0_vector(z0: float | np.ndarray, n: int) -> np.ndarray:
    """``z0`` as a length-``n`` real vector (a scalar is repeated)."""
    z = np.asarray(z0, dtype=float)
    if z.ndim == 0:
        return np.full(n, float(z))
    if z.shape != (n,):
        raise ValueError(f"z0 must be a scalar or have length {n}, got shape {z.shape}")
    return z


def _as_sweep(m: np.ndarray) -> np.ndarray:
    """Check *m* is a sweep of square matrices, shape ``(F, N, N)``."""
    a = np.asarray(m, dtype=complex)
    if a.ndim != 3 or a.shape[1] != a.shape[2]:
        raise ValueError(f"expected shape (F, N, N), got {a.shape}")
    return a


def _right_divide(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """``a @ inv(b)`` per frequency, solved rather than inverted."""
    return np.linalg.solve(b.swapaxes(-1, -2), a.swapaxes(-1, -2)).swapaxes(-1, -2)


def _scale(m: np.ndarray, left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """``diag(left) @ m @ diag(right)`` for every frequency."""
    return left[:, None] * m * right[None, :]


def s_to_z(s: np.ndarray, z0: float | np.ndarray) -> np.ndarray:
    """Z from S: ``Z = (I - S')^-1 (I + S') G`` with ``S' = F^-1 S F``."""
    s = _as_sweep(s)
    n = s.shape[1]
    z = _z0_vector(z0, n)
    f = 1.0 / (2.0 * np.sqrt(z))
    sp = _scale(s, 1.0 / f, f)
    eye = np.eye(n)
    return np.linalg.solve(eye - sp, (eye + sp) * z[None, :])


def z_to_s(z: np.ndarray, z0: float | np.ndarray) -> np.ndarray:
    """S from Z: ``S = F (Z - G)(Z + G)^-1 F^-1``."""
    zm = _as_sweep(z)
    n = zm.shape[1]
    zv = _z0_vector(z0, n)
    g = np.diag(zv)
    f = 1.0 / (2.0 * np.sqrt(zv))
    return _scale(_right_divide(zm - g, zm + g), f, 1.0 / f)


def s_to_y(s: np.ndarray, z0: float | np.ndarray) -> np.ndarray:
    """Y from S: ``Y = G^-1 (I + S')^-1 (I - S')``."""
    s = _as_sweep(s)
    n = s.shape[1]
    z = _z0_vector(z0, n)
    f = 1.0 / (2.0 * np.sqrt(z))
    sp = _scale(s, 1.0 / f, f)
    eye = np.eye(n)
    return np.linalg.solve(eye + sp, eye - sp) / z[None, :, None]


def y_to_s(y: np.ndarray, z0: float | np.ndarray) -> np.ndarray:
    """S from Y: ``S = F (I - G Y)(I + G Y)^-1 F^-1``."""
    ym = _as_sweep(y)
    n = ym.shape[1]
    zv = _z0_vector(z0, n)
    f = 1.0 / (2.0 * np.sqrt(zv))
    gy = zv[None, :, None] * ym
    eye = np.eye(n)
    return _scale(_right_divide(eye - gy, eye + gy), f, 1.0 / f)


def z_to_y(z: np.ndarray) -> np.ndarray:
    """Y = Z^-1 per frequency."""
    return np.linalg.inv(_as_sweep(z))


def y_to_z(y: np.ndarray) -> np.ndarray:
    """Z = Y^-1 per frequency."""
    return np.linalg.inv(_as_sweep(y))


def renormalise(
    s: np.ndarray, z_old: float | np.ndarray, z_new: float | np.ndarray
) -> np.ndarray:
    """Re-reference S from port impedances *z_old* to *z_new* (both real).

    Done directly on the waves, so it also works for networks with no Z or
    Y matrix (an ideal thru, an open): with ``r = sqrt(z_old / z_new)``,
    ``a' = p a + q b`` and ``b' = q a + p b`` where ``p = (r + 1/r) / 2`` and
    ``q = (r - 1/r) / 2``, so ``S' = (q + p S)(p + q S)^-1``.
    """
    s = _as_sweep(s)
    n = s.shape[1]
    r = np.sqrt(_z0_vector(z_old, n) / _z0_vector(z_new, n))
    p = (r + 1.0 / r) / 2.0
    q = (r - 1.0 / r) / 2.0
    num = np.diag(q) + p[:, None] * s
    den = np.diag(p) + q[:, None] * s
    return _right_divide(num, den)


@dataclass(frozen=True)
class MixedMode:
    """Mixed-mode blocks, each ``(F, P, P)`` for ``P`` pairs: differential
    to differential, common to differential, differential to common, common
    to common (``S<response><stimulus>``)."""
    sdd: np.ndarray
    sdc: np.ndarray
    scd: np.ndarray
    scc: np.ndarray


def single_to_mixed(s4: np.ndarray, pairs: list[tuple[int, int]]) -> MixedMode:
    """Mixed-mode S of a ``2P``-port single-ended S matrix.

    *pairs* lists ``(pos_port, neg_port)`` (zero-based) per logical port, in
    the order the mixed-mode ports should take; every single-ended port must
    appear exactly once. Mode waves are ``(a_pos -/+ a_neg) / sqrt(2)``, so
    with ``M`` the (orthogonal) mode matrix ``Smm = M S M^T``.
    """
    s = _as_sweep(s4)
    n = s.shape[1]
    used = [port for pair in pairs for port in pair]
    if sorted(used) != list(range(n)):
        raise ValueError(f"pairs must use each of the {n} ports exactly once, got {pairs}")
    p = len(pairs)
    m = np.zeros((n, n))
    k = 1.0 / np.sqrt(2.0)
    for i, (pos, neg) in enumerate(pairs):
        m[i, pos], m[i, neg] = k, -k
        m[p + i, pos], m[p + i, neg] = k, k
    smm = m @ s @ m.T
    return MixedMode(
        sdd=smm[:, :p, :p], sdc=smm[:, :p, p:], scd=smm[:, p:, :p], scc=smm[:, p:, p:]
    )


def interpolate(
    freqs_src: np.ndarray,
    data: np.ndarray,
    freqs_dst: np.ndarray,
    *,
    delay_s: float | None = None,
) -> np.ndarray:
    """Linearly interpolate ``(F, N, N)`` complex *data* onto *freqs_dst*.

    Real and imaginary parts are interpolated separately. A long line's
    phase wraps quickly, which linear interpolation smears; given *delay_s*,
    ``e^{-j w delay}`` is divided out first (leaving a slowly varying
    residue), interpolated, then put back at the new frequencies.

    Outside the source range the end values are held: above the last point
    the last value, below the first point (including DC when the sweep
    starts above it) the first. With *delay_s* it is the delay-removed
    value that is held, so the delay itself still applies there.
    """
    fs = np.asarray(freqs_src, dtype=float)
    fd = np.asarray(freqs_dst, dtype=float)
    d = np.asarray(data, dtype=complex)
    if d.shape[0] != fs.shape[0]:
        raise ValueError(f"{fs.shape[0]} source frequencies but data has {d.shape[0]}")
    if fs.size > 1 and np.any(np.diff(fs) <= 0):
        raise ValueError("source frequencies must be strictly increasing")
    if delay_s is not None:
        d = d * _delay_phase(fs, -delay_s, d.ndim)
    if fs.size == 1:
        out = np.repeat(d, fd.size, axis=0)
    else:
        idx = np.clip(np.searchsorted(fs, fd, side="right") - 1, 0, fs.size - 2)
        t = np.clip((fd - fs[idx]) / (fs[idx + 1] - fs[idx]), 0.0, 1.0)
        t = t.reshape((-1,) + (1,) * (d.ndim - 1))
        out = d[idx] * (1.0 - t) + d[idx + 1] * t
    if delay_s is not None:
        out = out * _delay_phase(fd, delay_s, out.ndim)
    return out


def _delay_phase(freqs: np.ndarray, delay_s: float, ndim: int) -> np.ndarray:
    """``e^{-j 2 pi f delay}`` shaped to broadcast against ``(F, ...)``."""
    ph = np.exp(-2j * np.pi * freqs * delay_s)
    return ph.reshape((-1,) + (1,) * (ndim - 1))


def passivity_violation(s: np.ndarray) -> np.ndarray:
    """Per frequency, the largest singular value of S minus 1.

    A passive network never returns more power than it receives, so this is
    ``<= 0``; positive values are the size of the violation.
    """
    sv = np.linalg.svd(_as_sweep(s), compute_uv=False)
    return sv[:, 0] - 1.0


def reciprocity_error(s: np.ndarray) -> np.ndarray:
    """Per frequency, ``max |S_ij - S_ji|`` (zero for a reciprocal network
    with equal port impedances)."""
    a = _as_sweep(s)
    return np.max(np.abs(a - a.swapaxes(-1, -2)), axis=(-2, -1))
