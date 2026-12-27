"""A 3D result as an element of the circuit engine.

The engine asks for an admittance matrix at any frequency; the solve gives
S-parameters on a grid from about 0.1 GHz to ``f_max``. Outside the grid:

* **Towards DC** the solve is weakest (its record is short), but the answer
  is known: at DC the ports of one net are shorted together and different
  nets do not touch, so for a net with n ports ``S0 = (2 / n) J - 1`` (J all
  ones). Below ``F_JOIN`` the data is replaced by ``S0 + j A f + B f^2 + j C
  f^3``, fitted to the band above it: the real part of an S-parameter is even
  in f and the imaginary part odd, because the time response is real.
* **Above f_max** each term keeps its magnitude and goes on turning at its
  last delay. This is a guess, not a result, and only there so that a fast
  edge's last harmonics do not see a hole.

Everything is held passive: where the largest singular value of S passes 1
(numerical noise of a nearly lossless structure) the matrix is scaled back.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

F_JOIN = 1.0e9
F_FIT = (0.5e9, 4.0e9)
#: Keeps the admittance of an ideal short finite: about a quarter milliohm.
_EPS = 1e-5


def dc_s(nets: Sequence[str]) -> np.ndarray:
    n = len(nets)
    same = np.array([[a == b for b in nets] for a in nets], float)
    return 2.0 * same / same.sum(axis=1, keepdims=True) - np.eye(n)


def s_function(freqs: np.ndarray, s: np.ndarray, nets: Sequence[str]
               ) -> Callable[[np.ndarray], np.ndarray]:
    """S at any frequency (F, N, N), from the solve's grid."""
    f = np.asarray(freqs, float)
    s0 = dc_s(nets)
    n = len(nets)
    band = (f >= F_FIT[0]) & (f <= min(F_FIT[1], f[-1]))
    x = f[band] / 1e9
    d = (s[band] - s0).reshape(len(x), -1)
    even = np.linalg.lstsq(x[:, None] ** 2, d.real, rcond=None)[0]
    odd = np.linalg.lstsq(np.stack([x, x ** 3], axis=1), d.imag, rcond=None)[0]

    def low(q: np.ndarray) -> np.ndarray:
        x = q[:, None] / 1e9
        out = x ** 2 @ even + 1j * (np.concatenate([x, x ** 3], axis=1) @ odd)
        return s0 + out.reshape(len(q), n, n)

    top = max(len(f) // 12, 4)
    phase = np.unwrap(np.angle(s[-top:]), axis=0)
    slope = np.polyfit(f[-top:] - f[-1], phase.reshape(top, -1), 1)[0].reshape(n, n)
    slope = np.minimum(slope, 0.0)               # a delay, never an advance
    flat = s.reshape(len(f), -1)

    def at(q: np.ndarray) -> np.ndarray:
        q = np.asarray(q, float)
        out = np.empty((len(q), n * n), complex)
        for k in range(n * n):
            out[:, k] = np.interp(q, f, flat[:, k].real) + 1j * np.interp(q, f, flat[:, k].imag)
        res = out.reshape(len(q), n, n)
        # Hand over from the fit to the data over an octave.
        lo = q < 2 * F_JOIN
        if lo.any():
            w = np.clip(q[lo] / F_JOIN - 1.0, 0.0, 1.0)[:, None, None]
            res[lo] = (1 - w) * low(q[lo]) + w * res[lo]
        hi = q > f[-1]
        if hi.any():
            res[hi] = s[-1] * np.exp(1j * slope * (q[hi] - f[-1])[:, None, None])
        big = np.linalg.norm(res, 2, axis=(1, 2))
        return res / np.maximum(big, 1.0)[:, None, None]
    return at


def y_function(freqs: np.ndarray, s: np.ndarray, nets: Sequence[str], z_ref: float = 50.0,
               keep: Sequence[int] | None = None) -> Callable[[np.ndarray], np.ndarray]:
    """The admittance matrix at any frequency; with *keep*, of those ports
    alone, the others ended in *z_ref* (a net the circuit does not hold)."""
    fn = s_function(freqs, s, nets)
    idx = list(range(len(nets))) if keep is None else list(keep)
    eye = np.eye(len(idx))

    def y(f: np.ndarray) -> np.ndarray:
        m = fn(f)[:, idx][:, :, idx] * (1.0 - _EPS)
        return np.linalg.solve(eye + m, eye - m) / z_ref
    return y
