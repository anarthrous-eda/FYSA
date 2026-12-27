"""Source waveforms and the trip between time and frequency.

FYSA simulates linear circuits in the frequency domain (:mod:`fysa.sim.circuit`).
Every stimulus here is **periodic**: a clock, a burst of clock edges
repeating every frame, a long pulse standing in for a step. A periodic
stimulus has a line spectrum at the harmonics k/T, so the circuit's
periodic steady state is exact from its transfer at those harmonics alone,
with no windowing and no aliasing of the source.

Sources are piecewise linear (PWL). The Fourier coefficients of a periodic
PWL waveform are exact: its second derivative is a train of impulses at the
breakpoints, weighted by the change of slope there, so for k != 0

    c_k = 1/T * sum_i ds_i exp(-j w_k t_i) / (j w_k)^2,   w_k = 2 pi k / T,

and c_0 is the waveform's mean.

A one-shot response (a step, an isolated edge) is the periodic response
with a period long enough for the circuit to settle between edges.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Pwl:
    """A periodic piecewise-linear waveform: breakpoints ``times`` (s,
    increasing, within [0, period)) and ``values`` (V or A); the waveform
    wraps from the last point back to the first."""
    times: np.ndarray
    values: np.ndarray
    period: float

    def harmonics(self, n: int) -> np.ndarray:
        """Coefficients c_0 .. c_n (complex), the waveform being
        c_0 + 2 Re sum_k c_k exp(j w_k t)."""
        return pwl_coefficients(self.times, self.values, self.period, np.arange(n + 1))

    def freqs(self, n: int) -> np.ndarray:
        return np.arange(n + 1) / self.period

    def sample(self, t: np.ndarray) -> np.ndarray:
        tt = np.mod(np.asarray(t, float), self.period)
        ts = np.concatenate([self.times, [self.times[0] + self.period]])
        vs = np.concatenate([self.values, [self.values[0]]])
        return np.interp(tt, ts, vs)

    @property
    def mean(self) -> float:
        return float(pwl_coefficients(self.times, self.values, self.period,
                                      np.array([0]))[0].real)


def pwl_coefficients(times: np.ndarray | Sequence[float],
                     values: np.ndarray | Sequence[float], period: float,
                     k: np.ndarray) -> np.ndarray:
    """Exact Fourier coefficients of the periodic PWL waveform at harmonics
    *k* (see the module docstring)."""
    t = np.asarray(times, float)
    v = np.asarray(values, float)
    T = float(period)
    tn = np.concatenate([t, [t[0] + T]])
    vn = np.concatenate([v, [v[0]]])
    dt = np.diff(tn)
    if np.any(dt <= 0):
        raise ValueError("PWL breakpoints must increase within one period")
    slope = np.diff(vn) / dt                     # slope of segment i (t_i .. t_i+1)
    ds = slope - np.roll(slope, 1)               # change of slope at t_i
    k = np.asarray(k)
    out = np.zeros(k.shape, complex)
    nz = k != 0
    w = 2.0 * np.pi * k[nz] / T
    out[nz] = (np.exp(-1j * np.outer(w, t)) @ ds) / (1j * w) ** 2 / T
    # Mean: trapezoids.
    out[~nz] = np.sum((vn[:-1] + vn[1:]) / 2 * dt) / T
    return out


def clock(freq_hz: float, rise_s: float, *, fall_s: float | None = None,
          v_low: float = 0.0, v_high: float = 1.0, duty: float = 0.5,
          delay_s: float = 0.0) -> Pwl:
    """A clock: the rising edge starts at *delay_s*; *duty* is measured at
    the 50 % points."""
    T = 1.0 / freq_hz
    fall_s = rise_s if fall_s is None else fall_s
    hi = duty * T
    if rise_s / 2 + fall_s / 2 >= hi or rise_s / 2 + fall_s / 2 >= T - hi:
        raise ValueError("edges too slow for this clock")
    pts = [(0.0, v_low), (rise_s, v_high), (rise_s / 2 + hi - fall_s / 2, v_high),
           (rise_s / 2 + hi + fall_s / 2, v_low)]
    return _shifted(pts, T, delay_s)


def burst(freq_hz: float, rise_s: float, n_cycles: int, frame_s: float, *,
          fall_s: float | None = None, v_low: float = 0.0, v_high: float = 1.0, delay_s: float = 0.0) -> Pwl:
    """*n_cycles* clock cycles at *freq_hz*, repeated every *frame_s* (an
    SPI transfer every frame), low in between."""
    T = 1.0 / freq_hz
    fall_s = rise_s if fall_s is None else fall_s
    if n_cycles * T >= frame_s:
        return clock(freq_hz, rise_s, fall_s=fall_s, v_low=v_low, v_high=v_high, delay_s=delay_s)
    pts: list[tuple[float, float]] = []
    for i in range(n_cycles):
        t0 = i * T
        pts += [(t0, v_low), (t0 + rise_s, v_high), (t0 + T / 2, v_high),
                (t0 + T / 2 + fall_s, v_low)]
    return _shifted(pts, frame_s, delay_s)


def pulse(width_s: float, rise_s: float, period_s: float, *, fall_s: float | None = None,
          v_low: float = 0.0,
          v_high: float = 1.0) -> Pwl:
    """One pulse per period; with a long period it stands in for a step
    (the first half) and its return."""
    fall_s = rise_s if fall_s is None else fall_s
    return Pwl(np.array([0.0, rise_s, rise_s + width_s, rise_s + width_s + fall_s]),
               np.array([v_low, v_high, v_high, v_low]), period_s)


def bit(ui: float, edge_s: float, period: float) -> Pwl:
    """A 1 V bit with the same 10-90 % edge each way, the falling one
    starting one unit interval after the rising one. An edge longer than the
    bit never reaches 1 V."""
    ramp = edge_s / 0.8
    a, b = min(ramp, ui), max(ramp, ui)
    if b - a < 1e-6 * ui:
        b = a + 1e-6 * ui
    top = a / ramp
    return Pwl(np.array([0.0, a, b, a + b]), np.array([0.0, top, top, 0.0]), period)


def edge_change(up_s: float, down_s: float, period: float) -> Pwl:
    """A 1 V falling edge of *down_s* less one of *up_s* (10-90 %), both
    starting at 0."""
    a, b = up_s / 0.8, down_s / 0.8
    peak = 1.0 - a / b if a < b else b / a - 1.0
    return Pwl(np.array([0.0, min(a, b), max(a, b)]), np.array([0.0, peak, 0.0]), period)


def _shifted(pts: list[tuple[float, float]], period: float, delay: float) -> Pwl:
    t = np.array([p[0] for p in pts]) + delay
    v = np.array([p[1] for p in pts])
    t = np.mod(t, period)
    order = np.argsort(t, kind="stable")
    t, v = t[order], v[order]
    keep = np.concatenate([[True], np.diff(t) > 1e-18])
    return Pwl(t[keep], v[keep], period)


# --- time <-> frequency -----------------------------------------------------------

def synthesize(coeffs: np.ndarray, period: float, n_samples: int | None = None
               ) -> tuple[np.ndarray, np.ndarray]:
    """One period of the waveform with coefficients c_0..c_n: ``(t, x)``.
    The result has *n_samples* points, or more when the harmonics need
    them (at least 2n + 2); callers that need an exact sampling rate cap
    the harmonics to it."""
    n = len(coeffs) - 1
    m = n_samples or max(2 * n + 2, 64)
    m = max(m, 2 * n + 2)
    spec = np.zeros(m // 2 + 1, complex)
    spec[: n + 1] = coeffs[: m // 2 + 1] * m
    x = np.fft.irfft(spec, m)
    t = np.arange(m) * period / m
    return t, x


def response(stim: Pwl, transfer: Callable[[np.ndarray], np.ndarray], f_max: float, *,
             n_samples: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Periodic steady-state response to *stim* through *transfer* (a
    function of frequency), using harmonics up to *f_max*."""
    n = max(1, int(f_max * stim.period))
    f = stim.freqs(n)
    c = stim.harmonics(n) * transfer(f)
    return synthesize(c, stim.period, n_samples)


def dense_transfer(solve: Callable[[np.ndarray], np.ndarray], freqs: np.ndarray, *,
                   max_direct: int = 3000, delay_s: float = 0.0) -> np.ndarray:
    """*solve* (frequency -> complex transfer) at *freqs*, interpolating
    from a reduced grid when there are more than *max_direct* points. The
    reduced grid is log-spaced at low frequency and linear above, with the
    linear step small enough for the circuit's delays; *delay_s* (a known
    bulk delay) is taken out before interpolating."""
    f = np.asarray(freqs, float)
    if len(f) <= max_direct:
        return solve(f)
    fmax = float(f.max())
    fpos = f[f > 0]
    f_lo = float(fpos.min()) if len(fpos) else 1.0
    n_lin = max_direct * 3 // 4
    lin = np.linspace(0.0, fmax, n_lin)
    step = lin[1]
    logs = np.geomspace(max(f_lo, 1.0), max(step * 4, f_lo * 1.01), max_direct - n_lin)
    grid = np.unique(np.concatenate([lin, logs]))
    h = solve(grid)
    if delay_s:
        h = h * np.exp(2j * np.pi * grid * delay_s)
    re = np.interp(f, grid, h.real)
    im = np.interp(f, grid, h.imag)
    out = re + 1j * im
    if delay_s:
        out = out * np.exp(-2j * np.pi * f * delay_s)
    return out


def band_rms(freqs: np.ndarray, coeffs: np.ndarray, f_lo: float, f_hi: float,
             *, include_dc: bool = False) -> float:
    """RMS of the periodic waveform's harmonics between *f_lo* and *f_hi*
    (c_k at k > 0 carries power 2|c_k|^2)."""
    f = np.asarray(freqs)
    sel = (f >= f_lo) & (f <= f_hi) & (f > 0)
    p = 2.0 * float(np.sum(np.abs(coeffs[sel]) ** 2))
    if include_dc and f_lo <= 0:
        p += float(np.abs(coeffs[0]) ** 2)
    return float(np.sqrt(p))
