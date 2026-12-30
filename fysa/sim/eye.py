"""Eye diagrams and channel analysis from a sampled pulse or step response.

The channel is taken to be linear and time-invariant, so everything here
works from one sampled response:

* the pulse response is the step response minus itself delayed by one unit
  interval (UI);
* an NRZ waveform is the superposition ``v(t) = sum_k a_k p(t - k T)`` with
  ``a_k`` the symbol level (``v_low`` or ``v_high``), computed as one FFT
  convolution of an upsampled symbol train with the pulse;
* the eye is the waveform folded modulo the UI, binned into a 2-D histogram;
* peak-distortion analysis (PDA) takes the cursors ``p(t0 + k T)`` of the
  pulse and gives the worst-case eye ``(v_high - v_low)(p0 - sum |p_k|)``,
  ``k != 0`` (Casper et al., "An accurate and efficient analysis method for
  multi-Gb/s chip-to-chip signaling schemes", VLSI Circuits 2002);
* a TX feed-forward equaliser (FFE) is a UI-spaced FIR on the pulse or
  waveform, and a CTLE is the usual one-zero / two-pole transfer applied in
  the frequency domain.

PRBS patterns come from Fibonacci LFSRs with the ITU-T O.150 / IEEE 802.3
polynomials ``x^7+x^6+1``, ``x^9+x^5+1``, ``x^11+x^9+1``, ``x^15+x^14+1``,
``x^23+x^18+1`` and ``x^31+x^28+1``.

Limits: NRZ only (no PAM4). The eyes made here have no noise or random
jitter and are not extrapolated to a BER; :mod:`fysa.sim.stateye` does that
from the same pulse response, and :mod:`fysa.sim.dfe` adds a receive DFE.
Eye height and width are measured on the simulated data, so
a short pattern may miss the worst case that PDA bounds. Samples are
uniform with an integer number of samples per UI.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

# Feedback tap (besides the top bit) of each supported PRBS order.
PRBS_TAPS: dict[int, int] = {7: 6, 9: 5, 11: 9, 15: 14, 23: 18, 31: 28}
PRBS_DEFAULT_CAP = 1 << 16


@dataclass(frozen=True)
class EyeData:
    """A folded eye: its density on a grid, and the folds to draw it from.

    ``counts`` has shape ``(len(v_edges) - 1, len(t_edges) - 1)``: column *j*
    is the stretch of every trace between ``t_edges[j]`` and
    ``t_edges[j + 1]``, counted in every voltage bin it passes through, so an
    edge is a continuous line however few samples it has. ``traces`` holds
    the first folded traces (one per row, sampled at ``t_ui``) for overlays
    and ``folds`` every one of them, with a sample more at each end, which
    :func:`view_density` draws at the resolution of the screen or page. ``centre_ui`` is the middle of the eye
    on the time axis, midway between its crossings.
    """
    t_ui: np.ndarray
    v_edges: np.ndarray
    counts: np.ndarray
    traces: np.ndarray
    n_traces_total: int
    t_edges: np.ndarray
    folds: np.ndarray
    centre_ui: float

    @property
    def extent(self) -> tuple[float, float, float, float]:
        return (float(self.t_edges[0]), float(self.t_edges[-1]),
                float(self.v_edges[0]), float(self.v_edges[-1]))


#: Density columns per UI in :func:`eye_diagram` (at least one per sample).
EYE_COLS_PER_UI = 300


def _resample(traces: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """*traces* (rows, sampled evenly) at the sample positions *pos*
    (0 .. n - 1), by a Catmull-Rom spline: smooth, and through every sample,
    so a few samples a UI don't draw as a polygon."""
    n = traces.shape[1]
    i1 = np.clip(np.floor(pos).astype(int), 0, n - 2)
    t = (pos - i1)[None, :]
    p0 = traces[:, np.maximum(i1 - 1, 0)]
    p1 = traces[:, i1]
    p2 = traces[:, i1 + 1]
    p3 = traces[:, np.minimum(i1 + 2, n - 1)]
    return 0.5 * (2.0 * p1 + (p2 - p0) * t + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t * t
                  + (3.0 * (p1 - p2) + p3 - p0) * t * t * t)


def _count_lines(fine: np.ndarray, v0: float, dv: float, n_v: int) -> np.ndarray:
    """Traces through each bin: the stretch of a row of *fine* between two of
    its columns adds one to every voltage bin from its start to its end.
    Bins are *dv* high from *v0*; what lies outside the *n_v* bins is left out."""
    n_cols = fine.shape[1] - 1
    vi = np.floor(np.clip((fine - v0) / dv, -1.0, n_v)).astype(int)
    lo = np.clip(np.minimum(vi[:, :-1], vi[:, 1:]), 0, n_v)
    hi = np.clip(np.maximum(vi[:, :-1], vi[:, 1:]) + 1, 0, n_v)
    col = np.arange(n_cols)
    # Difference array down each column: +1 at the stretch's first bin, -1
    # past its last, then a running sum fills the bins in between.
    size = (n_v + 1) * n_cols
    diff = (np.bincount((lo * n_cols + col).ravel(), minlength=size)
            - np.bincount((hi * n_cols + col).ravel(), minlength=size))
    return np.cumsum(diff.reshape(n_v + 1, n_cols), axis=0)[:n_v]


def _line_density(traces: np.ndarray, v_edges: np.ndarray, n_cols: int,
                  span: tuple[float, float] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Rasterise *traces* (rows, sampled evenly) as lines on *n_cols* columns
    over *span*, in samples (all of them by default). Returns ``(counts,
    positions)``, the columns' edges in samples."""
    pos = np.linspace(*(span or (0.0, traces.shape[1] - 1.0)), n_cols + 1)
    n_v = len(v_edges) - 1
    dv = (v_edges[-1] - v_edges[0]) / n_v
    # A spline rings past an instant edge; keep that in the outermost bins.
    fine = np.clip(_resample(traces, pos), v_edges[0], v_edges[-1] - 1e-6 * dv)
    counts = _count_lines(fine, v_edges[0], dv, n_v)
    return counts.astype(float), pos


#: Trace points drawn at a time in :func:`view_density`, which bounds its memory.
_VIEW_CHUNK = 4_000_000


def view_density(eye: EyeData, t_view: tuple[float, float], v_view: tuple[float, float],
                 n_cols: int, n_rows: int) -> np.ndarray:
    """How many of the eye's folds pass through each cell of an ``n_rows`` x
    ``n_cols`` grid over any part of it, row 0 at ``v_view[0]``. Drawn from the
    folds themselves, not from ``counts``, so it is as fine as the grid asked
    for however far the view is zoomed in."""
    t = np.linspace(*t_view, n_cols + 1)
    step = float(eye.t_ui[1] - eye.t_ui[0])
    t0 = float(eye.t_ui[0]) - step
    # Columns with any of the eye in them; the rest stay empty.
    inside = np.nonzero((t[1:] > eye.t_edges[0]) & (t[:-1] < eye.t_edges[-1]))[0]
    out = np.zeros((n_rows, n_cols), dtype=np.int64)
    if not len(inside):
        return out
    first, last = int(inside[0]), int(inside[-1]) + 1
    pos = np.clip((t[first:last + 1] - t0) / step, 0.0, eye.folds.shape[1] - 1.0)
    dv = (v_view[1] - v_view[0]) / n_rows
    rows = max(1, _VIEW_CHUNK // len(pos))
    for k in range(0, len(eye.folds), rows):
        out[:, first:last] += _count_lines(_resample(eye.folds[k:k + rows], pos),
                                           v_view[0], dv, n_rows)
    return out


@dataclass(frozen=True)
class EyeMetrics:
    """Measured eye. ``height_v`` <= 0 means a closed eye (only possible when
    the bits are known); ``width_ui`` is ``1 - crossing_jitter_ui_pp``."""
    height_v: float
    width_ui: float
    centre_phase_ui: float
    level_one: float
    level_zero: float
    crossing_jitter_ui_pp: float


@dataclass(frozen=True)
class PdaResult:
    """Peak-distortion worst case. ``best_phase`` is the pulse sample index of
    the main cursor; ``height_v`` = ``worst_one - worst_zero``."""
    worst_one: float
    worst_zero: float
    height_v: float
    best_phase: int


# --- patterns and waveforms -------------------------------------------------

def prbs(order: int, n_bits: int | None = None, seed: int = 1) -> np.ndarray:
    """PRBS of 0 / 1 (int8) from a Fibonacci LFSR. Default length is one
    period ``2^order - 1``, capped at 2^16 unless *n_bits* is given."""
    if order not in PRBS_TAPS:
        raise ValueError(f"unsupported PRBS order {order}; use {sorted(PRBS_TAPS)}")
    mask = (1 << order) - 1
    state = seed & mask
    if state == 0:
        raise ValueError("seed must be non-zero in the low `order` bits")
    if n_bits is None:
        n_bits = min(mask, PRBS_DEFAULT_CAP)
    tap = PRBS_TAPS[order]
    out = np.empty(n_bits, dtype=np.int8)
    for i in range(n_bits):
        bit = ((state >> (order - 1)) ^ (state >> (tap - 1))) & 1
        state = ((state << 1) | bit) & mask
        out[i] = bit
    return out


def pulse_from_step(step: np.ndarray, samples_per_ui: int) -> np.ndarray:
    """Pulse response: the step minus the step delayed by one UI."""
    s = np.asarray(step, dtype=float)
    p = s.copy()
    p[samples_per_ui:] -= s[:-samples_per_ui] if samples_per_ui < len(s) else 0.0
    return p


def _fft_convolve(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    n = len(a) + len(b) - 1
    n_fft = 1 << max(1, (n - 1).bit_length())
    return np.fft.irfft(np.fft.rfft(a, n_fft) * np.fft.rfft(b, n_fft), n_fft)[:n]


def waveform_from_pulse(pulse: np.ndarray, bits: Sequence[int] | np.ndarray,
                        samples_per_ui: int, v_high: float = 1.0,
                        v_low: float = 0.0) -> np.ndarray:
    """NRZ waveform by superposition of the pulse response (bit 0 -> v_low,
    1 -> v_high). Symbols before the first bit are 0 V; the result has
    ``len(bits) * samples_per_ui`` samples."""
    b = np.asarray(bits)
    n = len(b) * samples_per_ui
    train = np.zeros(n)
    train[::samples_per_ui] = np.where(b != 0, v_high, v_low)
    p = np.asarray(pulse, dtype=float)
    return _fft_convolve(train, p)[:n]


def add_falling_edges(wave: np.ndarray, bump: np.ndarray, bits: Sequence[int] | np.ndarray,
                      samples_per_ui: int) -> np.ndarray:
    """*wave* (made with one shape of edge for both directions) with its
    falling edges reshaped: *bump* is the response to a falling edge less the
    response to the falling edge *wave* was made with, both starting where a
    bit does. Added at each 1 to 0."""
    b = np.asarray(bits) != 0
    falls = np.zeros(len(wave))
    falls[np.nonzero(b[:-1] & ~b[1:])[0] * samples_per_ui + samples_per_ui] = 1.0
    return wave + _fft_convolve(falls, np.asarray(bump, dtype=float))[: len(wave)]


# --- eye folding and measurement --------------------------------------------

def _threshold_phase(wave: np.ndarray, spu: int, start: int,
                     thr: float) -> tuple[int, float, float, float]:
    """Best phase by threshold classification: (phase, height, one, zero)."""
    best = (0, -np.inf, float("nan"), float("nan"))
    for d in range(spu):
        s = wave[start + d::spu]
        hi, lo = s[s > thr], s[s <= thr]
        if len(hi) == 0 or len(lo) == 0:
            continue
        h = float(hi.min() - lo.max())
        if h > best[1]:
            best = (d, h, float(hi.mean()), float(lo.mean()))
    return best


def delay_search_ui(pulse: np.ndarray, samples_per_ui: int, *, margin_ui: int = 4,
                    minimum: int = 8) -> int:
    """How many UI of channel delay :func:`eye_metrics` should search when
    it aligns the known bits: past the pulse response's peak (the channel's
    flight time) by *margin_ui*, and never fewer than *minimum*. A fixed
    search misses the alignment on a long channel at a high rate (110 mm is
    about 9 UI at 12 Gb/s) and reads an open eye as closed."""
    p = np.abs(np.asarray(pulse, dtype=float))
    if not p.size:
        return minimum
    return max(minimum, int(np.argmax(p)) // samples_per_ui + margin_ui)


def _bits_phase(wave: np.ndarray, spu: int, bits: np.ndarray, skip_ui: int,
                max_delay_ui: int) -> tuple[int, float, float, float]:
    """Best sample delay with known bits: (delay, height, one, zero)."""
    best = (0, -np.inf, float("nan"), float("nan"))
    n = len(bits)
    for d in range(max_delay_ui * spu):
        k = np.arange(skip_ui, n)
        k = k[k * spu + d < len(wave)]
        if len(k) == 0:
            break
        s = wave[k * spu + d]
        ones = bits[k] != 0
        if ones.all() or not ones.any():
            continue
        h = float(s[ones].min() - s[~ones].max())
        if h > best[1]:
            best = (d, h, float(s[ones].mean()), float(s[~ones].mean()))
    return best


def _crossing_centre(wave: np.ndarray, spu: int, start: int, thr: float) -> float | None:
    """Phase (samples, 0 .. spu) midway between the crossings of *thr*: half
    a UI from their circular mean. ``None`` when there is no crossing, or
    when they are spread so evenly that they have no mean."""
    seg = wave[start:] - thr
    sgn = np.signbit(seg)
    i = np.nonzero(sgn[1:] != sgn[:-1])[0]
    if not len(i):
        return None
    t = i + seg[i] / (seg[i] - seg[i + 1])
    mean = np.exp(2j * np.pi * t / spu).mean()
    if abs(mean) < 0.1:
        return None
    return float((np.angle(mean) / (2 * np.pi) + 0.5) % 1.0 * spu)


def eye_diagram(wave: np.ndarray, samples_per_ui: int, *, skip_ui: int = 16,
                ui_span: int = 2, n_v_bins: int = 320, max_traces: int = 200,
                centre: bool = True, periodic: bool = False) -> EyeData:
    """Fold *wave* into ``ui_span``-UI traces (one per UI) and draw their
    density as lines (:func:`_line_density`), ``EYE_COLS_PER_UI`` columns a
    UI, aligned with the traces' own sample times.

    With *centre* the middle of the eye, midway between its crossings, is put
    at ``ui_span / 2`` UI. (The phase with the tallest opening is no guide to
    it: along a flat top that can be anywhere, right beside an edge included.)
    Traces keep their own samples, so ``t_ui`` carries the part of a sample
    left over; the density covers 0 to *ui_span* UI exactly.
    The fold starts at least 4 UI after the signal first arrives, so the
    quiet lead-in of a long channel (its flight time) is not drawn as a flat
    trace through the eye. *periodic*: the wave is whole periods of a repeating
    one, so it is carried on past its end and every bit of it is folded once.
    """
    w = np.asarray(wave, dtype=float)
    spu = samples_per_ui
    n_period = len(w) // spu
    if periodic and n_period:
        # The skip, the shift to the middle and the span itself, all before
        # and after one more period.
        w = np.tile(w, 2 + (max(skip_ui, 4) + ui_span + 4) // n_period)
    n_t = ui_span * spu + 1          # both ends: the span is a full ui_span UI
    dev = np.abs(w - w[0])
    if dev.size and dev.max() > 0:
        arrive = int(np.argmax(dev > 0.05 * dev.max()))
        skip_ui = max(skip_ui, arrive // spu + 4)
    start = skip_ui * spu
    offset = 0.0                     # samples from the fold's start to 0 UI
    if centre:
        thr = float(w[start:].mean())
        d, _h, one, zero = _threshold_phase(w, spu, start, thr)
        mid = _crossing_centre(w, spu, start,
                               0.5 * (one + zero) if np.isfinite(one + zero) else thr)
        if mid is not None:
            d = round(mid)
            offset = d - mid
        start += d - (n_t - 1) // 2
    while start < 1:                 # a sample more at each end
        start += spu
    n_tr = (len(w) - start - n_t - 1) // spu + 1
    if n_tr < 1:
        raise ValueError("waveform too short for the requested skip and span")
    if periodic:
        n_tr = min(n_tr, n_period)
    idx = start + np.arange(n_tr)[:, None] * spu + np.arange(-1, n_t + 1)[None, :]
    folds = w[idx]
    traces = folds[:, 1:-1]
    vmin, vmax = float(traces.min()), float(traces.max())
    margin = 0.05 * (vmax - vmin) if vmax > vmin else 0.5
    v_edges = np.linspace(vmin - margin, vmax + margin, n_v_bins + 1)
    n_cols = max(n_t - 1, EYE_COLS_PER_UI * ui_span)
    first = 1.0 - offset             # 0 UI, in samples of a fold
    counts, pos = _line_density(folds, v_edges, n_cols, (first, first + ui_span * spu))
    return EyeData(t_ui=(np.arange(n_t) + offset) / spu, v_edges=v_edges, counts=counts,
                   traces=traces[:max_traces].copy(), n_traces_total=n_tr,
                   t_edges=(pos - first) / spu, folds=folds, centre_ui=ui_span / 2)


def eye_metrics(wave: np.ndarray, samples_per_ui: int, *, threshold: float | None = None,
                bits: Sequence[int] | np.ndarray | None = None, skip_ui: int = 16,
                max_delay_ui: int = 8) -> EyeMetrics:
    """Inner-eye height at the best sampling phase and crossing-based width.

    Without *bits* the samples are classified against the threshold (default:
    mean of the waveform), so the height is never negative and a closed eye
    reads near zero. With no *threshold* given, crossings are then taken at
    the mid-level ``(level_one + level_zero) / 2``. With *bits* the true symbols are used, the channel delay
    is searched up to *max_delay_ui*, and a closed eye gives a negative height.
    """
    w = np.asarray(wave, dtype=float)
    spu = samples_per_ui
    start = skip_ui * spu
    thr = float(w[start:].mean()) if threshold is None else float(threshold)
    if bits is None:
        d, h, one, zero = _threshold_phase(w, spu, start, thr)
    else:
        d, h, one, zero = _bits_phase(w, spu, np.asarray(bits), skip_ui, max_delay_ui)
    centre = (d % spu) / spu
    if threshold is None and np.isfinite(one) and np.isfinite(zero):
        thr = 0.5 * (one + zero)  # mid-level, so rising and falling edges agree

    seg = w[start:] - thr
    sgn = np.signbit(seg)
    i = np.nonzero(sgn[1:] != sgn[:-1])[0]
    if len(i) == 0 or not np.isfinite(h):
        jitter = float("nan")
    else:
        frac = seg[i] / (seg[i] - seg[i + 1])
        t = (start + i + frac) / spu
        dphi = np.mod(t - (centre + 0.5) + 0.5, 1.0) - 0.5
        jitter = float(dphi.max() - dphi.min())
    return EyeMetrics(height_v=float(h), width_ui=1.0 - jitter, centre_phase_ui=centre,
                      level_one=one, level_zero=zero, crossing_jitter_ui_pp=jitter)


def clock_metrics(wave: np.ndarray, samples_per_ui: int, *, skip_ui: int = 16) -> EyeMetrics:
    """The same of a clock whose half cycles are the UI, measured half way
    between its crossings. (The best phase, as data is measured at, would be
    the top of the ringing, which every cycle has at the same moment.) The
    crossings are of the waveform's mean; unequal halves narrow the width."""
    w = np.asarray(wave, dtype=float)[skip_ui * samples_per_ui:]
    thr = float(w.mean())
    centre = _crossing_centre(w, samples_per_ui, 0, thr)
    if centre is None:
        raise ValueError("the clock does not switch")
    s = w[int(round(centre)) % samples_per_ui::samples_per_ui]
    hi, lo = s[s > thr], s[s <= thr]
    if not len(hi) or not len(lo):
        raise ValueError("the clock does not switch")
    seg = w - thr
    i = np.nonzero(np.signbit(seg[1:]) != np.signbit(seg[:-1]))[0]
    t = (i + seg[i] / (seg[i] - seg[i + 1]) - centre) / samples_per_ui
    dphi = np.mod(t, 1.0) - 0.5
    jitter = float(dphi.max() - dphi.min())
    return EyeMetrics(height_v=float(hi.min() - lo.max()), width_ui=1.0 - jitter,
                      centre_phase_ui=centre / samples_per_ui, level_one=float(hi.mean()),
                      level_zero=float(lo.mean()), crossing_jitter_ui_pp=jitter)


def peak_distortion(pulse: np.ndarray, samples_per_ui: int, *, v_high: float = 1.0,
                    v_low: float = 0.0) -> PdaResult:
    """Worst-case eye from the pulse cursors (peak-distortion analysis).

    For every phase the main cursor is the largest; the worst one is the
    main cursor with every ISI cursor against it, likewise the worst zero.
    """
    p = np.asarray(pulse, dtype=float)
    spu = samples_per_ui
    mid, half = 0.5 * (v_high + v_low), 0.5 * (v_high - v_low)
    best: PdaResult | None = None
    for phase in range(min(spu, len(p))):
        c = p[phase::spu]
        k0 = int(np.argmax(c))
        main = c[k0]
        isi = float(np.abs(c).sum() - abs(main))
        dc = float(c.sum())
        one = mid * dc + half * (main - isi)
        zero = mid * dc - half * (main - isi)
        res = PdaResult(worst_one=one, worst_zero=zero, height_v=one - zero,
                        best_phase=phase + k0 * spu)
        if best is None or res.height_v > best.height_v:
            best = res
    if best is None:
        raise ValueError("empty pulse response")
    return best


# --- equalisation -----------------------------------------------------------

def ffe(pulse_or_wave: np.ndarray, taps: Sequence[float], samples_per_ui: int, *,
        main: int | None = None, normalise: bool = True) -> np.ndarray:
    """TX FFE: ``y[n] = sum_i c_i x[n + (main - i) T]``, a UI-spaced FIR.

    The main cursor keeps its timing (default *main*: largest |tap|); output
    before sample 0 from pre-cursor taps is dropped, and the post-cursor tail
    is kept, so the result is ``(len(taps) - 1 - main)`` UI longer. With
    *normalise* the taps are scaled so ``sum |c_i| = 1`` (peak-power limit).
    """
    x = np.asarray(pulse_or_wave, dtype=float)
    c = np.asarray(taps, dtype=float)
    if normalise:
        c = c / np.abs(c).sum()
    m = int(np.argmax(np.abs(c))) if main is None else main
    spu = samples_per_ui
    n_out = len(x) + (len(c) - 1 - m) * spu
    y = np.zeros(n_out)
    for i, ci in enumerate(c):
        shift = (i - m) * spu  # positive -> delayed copy
        if shift >= 0:
            n = min(len(x), n_out - shift)
            y[shift:shift + n] += ci * x[:n]
        else:
            y[:len(x) + shift] += ci * x[-shift:]
    return y


def ctle_response(f: np.ndarray, dc_gain_db: float, f_zero: float, f_pole1: float,
                  f_pole2: float) -> np.ndarray:
    """One-zero / two-pole CTLE,
    ``H = 10^(dc/20) (1 + s/wz) / ((1 + s/wp1)(1 + s/wp2))``.

    Normalised so ``H(0) = 10^(dc/20)``; the peaking above DC is roughly
    ``wp1 / wz`` when the zero sits well below the poles.
    """
    s = 2j * np.pi * np.asarray(f, dtype=float)
    a = 10.0 ** (dc_gain_db / 20.0)
    return a * (1 + s / (2 * np.pi * f_zero)) / (
        (1 + s / (2 * np.pi * f_pole1)) * (1 + s / (2 * np.pi * f_pole2)))


def apply_frequency_response(step_or_pulse: np.ndarray, dt: float,
                             h_of_f: Callable[[np.ndarray], np.ndarray], *,
                             pad_factor: int = 4) -> np.ndarray:
    """Filter a sampled response by ``h_of_f(f)`` (f in Hz) through the rFFT.

    The derivative is filtered and integrated back, so a step that has
    settled ends near zero and the zero padding (``pad_factor`` x length)
    leaves no wrap-around, provided the filter's impulse response dies out
    within the padding. Same length as the input.
    """
    x = np.asarray(step_or_pulse, dtype=float)
    d = np.diff(x, prepend=0.0)
    n_fft = 1 << max(1, (pad_factor * len(x) - 1).bit_length())
    f = np.fft.rfftfreq(n_fft, dt)
    h = np.asarray(h_of_f(f), dtype=complex)
    y = np.fft.irfft(np.fft.rfft(d, n_fft) * h, n_fft)[:len(x)]
    return np.cumsum(y)
