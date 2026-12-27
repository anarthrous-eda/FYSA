"""Statistical eye: bit error ratio (BER) from a channel's pulse response.

A PRBS eye shows the few thousand bits that were simulated. The statistical
eye gives the probability of every voltage at every sampling phase for
*random* data, so the eye can be read at a BER of 1e-12 that no simulation
of bits reaches.

Method (the "StatEye" method)
-----------------------------
The channel is linear and time-invariant and the symbols are independent
and equally likely, so the signal at a sampling phase ``phi`` is ::

    v(phi) = sum_k a_k c_k(phi),      c_k(phi) = p(phi + k T),  a_k = +/- level

with ``p`` the pulse response and ``T`` the unit interval (UI). Given the
symbol being decided (``a_0``), every other cursor ``c_k`` adds ``+level
c_k`` or ``-level c_k`` with probability 1/2 each, independently, so the
probability density of the inter-symbol interference is the **convolution
of the cursors' two-point densities**. Crosstalk from an aggressor running
at the same rate adds that aggressor's cursors (all of them, its main one
too) in the same way; an aggressor with no fixed phase to the victim adds
the average of its density over a UI. Gaussian noise convolves the density
with a Gaussian. The probability that a one is read below a threshold, and
a zero above it, is the BER at that phase and threshold. Jitter between the
data and the sampling clock averages the BER over the phases the sampler
visits, weighted by the jitter's density (:mod:`fysa.sim.jitter`).

From the BER over phase and threshold come the eye's contour at a BER, its
height and width there, and the two bathtub curves.

Sources
-------
* A. Sanders, M. Resso, J. D'Ambrosia, "Channel compliance testing
  utilizing novel statistical eye methodology", DesignCon 2004 (read while
  this was written): the cursors, the conditional densities built by
  convolution, crosstalk as further cursor sets, the average over a
  sampling-jitter distribution, contours of equal probability, and the
  bathtub as the probability at the zero crossing.
* B. Casper, M. Haycock, R. Mooney, "An accurate and efficient analysis
  method for multi-Gb/s chip-to-chip signaling schemes", Symposium on VLSI
  Circuits 2002: peak distortion (the worst case this method must approach
  as the BER goes to zero, :func:`fysa.sim.eye.peak_distortion`) and the
  statistical treatment of the cursors. Not opened (IEEE paywall); cited for
  the method, no number is taken from it.
* IBIS (I/O Buffer Information Specification) version 7, section 10
  (algorithmic modelling interface), "statistical" simulation. The
  specification was not opened while this was written. MathWorks'
  "Understanding IBIS-AMI simulations" and "Model jitter and noise" pages
  (read) describe its flow: the statistical eye "is constructed based
  solely on the impulse response of the channel and the principle of
  superposition", and jitter and receiver noise are added in
  post-processing. Cited as the industry's statement of the same flow; no
  number is taken from it.

What it leaves out
------------------
* The channel is linear and time-invariant: one pulse response stands for
  every bit. A driver whose rising and falling edges differ is given the
  mean of the two.
* Symbols are independent and equally likely (no coding, no scrambler
  statistics, no pattern-dependent effects of the transmitter).
* No clock recovery: the sampling phase is where the eye at the target BER
  is widest, not where a real loop would settle, and jitter is not tracked.
* Jitter is applied as jitter of the sampling instant, independent of the
  data. That is exact for receiver-clock jitter and an approximation for
  transmitter jitter, whose effect on the edges of a band-limited channel
  it reproduces only to first order.
* RJ, DJ, SJ and noise are numbers the user gives. Nothing is taken from an
  IBIS-AMI model.
* With a DFE, every earlier decision is taken to be right (no error
  propagation).
* NRZ only. PAM4 is not done.
* Densities are kept on a grid (1024 voltage bins by default). A cursor
  moves the density by whole bins, the rounding carried from one cursor to
  the next, so the worst case is right to a bin; other bit patterns are
  placed within half a bin a cursor (a fraction of a percent of the swing).
  The Gaussian terms are cut off at 10 sigma, so a BER below about 1e-22
  means nothing.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from fysa.sim.jitter import (
    GAUSS_SPAN,
    JitterBudget,
    JitterSpec,
    fit_dual_dirac,
    sampling_weights,
    tail_of_q,
)

#: Smallest number the logarithmic interpolation of a BER works with.
_TINY = 1e-300


@dataclass(frozen=True)
class BerContour:
    """The inside of the eye at one BER: for each sampling time the voltages
    between which a decision threshold gives that BER or better.

    ``t_ui`` are sampling times in unit intervals from the eye's centre,
    evenly spaced from -0.5 to +0.5 with 0 in the middle. ``upper_v`` and
    ``lower_v`` are the eye's upper and lower boundary there, in volts of
    the received signal (for a pair, of Vp - Vn); both are ``nan`` at times
    where the eye is closed at this BER. ``height_v`` is the tallest
    ``upper_v - lower_v`` (at ``t_height_ui``; the same notion as the PRBS
    eye's height at its best sampling phase) and ``centre_height_v`` the
    one at the centre. ``width_ui`` is the stretch of time, around the
    centre, where a threshold of ``threshold_v`` gives the BER or better;
    ``left_ui`` and ``right_ui`` are its two ends. A closed eye has heights
    and width 0 and ``is_open`` false.

    A mask fits when, at each of its points ``(t, v)``, ``lower_v(t) <= v <=
    upper_v(t)`` (interpolate ``t_ui``); a ``nan`` there means it does not.
    """
    ber: float
    t_ui: np.ndarray
    upper_v: np.ndarray
    lower_v: np.ndarray
    height_v: float
    width_ui: float
    threshold_v: float
    left_ui: float
    right_ui: float
    centre_height_v: float = 0.0
    t_height_ui: float = 0.0

    @property
    def is_open(self) -> bool:
        return self.height_v > 0 and self.width_ui > 0

    def to_dict(self) -> dict:
        def arr(a: np.ndarray) -> list:
            return [None if not np.isfinite(x) else float(x) for x in a]
        return {"ber": self.ber, "height_v": self.height_v, "width_ui": self.width_ui,
                "threshold_v": self.threshold_v, "left_ui": self.left_ui,
                "right_ui": self.right_ui, "centre_height_v": self.centre_height_v,
                "t_height_ui": self.t_height_ui, "t_ui": [float(x) for x in self.t_ui],
                "upper_v": arr(self.upper_v), "lower_v": arr(self.lower_v)}


@dataclass(frozen=True)
class StatEye:
    """BER over sampling time and decision threshold.

    ``ber[i, j]`` is the BER when symbols are sampled at ``t_ui[i]`` (unit
    intervals from the eye's centre, about -1 to +1) and sliced at ``v[j]``
    (volts). ``contour`` is the eye at ``target_ber``; :meth:`contour_at`
    gives it at any other BER on the same time axis. ``sample_index`` is the
    sample of the pulse response nearest the eye's centre and
    ``sample_indices`` the sample each row of ``ber`` was worked out at.
    """
    t_ui: np.ndarray
    v: np.ndarray
    ber: np.ndarray = field(repr=False)
    target_ber: float
    threshold_v: float
    samples_per_ui: int
    sample_index: int
    level: float
    noise_rms_v: float
    jitter: JitterSpec
    contour: BerContour
    #: Pulse cursors that were convolved in, and aggressors.
    n_cursors: int = 0
    n_aggressors: int = 0
    sample_indices: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0, int))

    @property
    def height_v(self) -> float:
        return self.contour.height_v

    @property
    def width_ui(self) -> float:
        return self.contour.width_ui

    def _threshold_bin(self) -> int:
        return int(np.argmin(np.abs(self.v - self.threshold_v)))

    def contour_at(self, ber: float) -> BerContour:
        """The eye's contour at *ber*, on the same time axis as ``contour``
        (so contours at different BERs nest)."""
        return _contour(self.t_ui, self.v, self.ber, ber, self._threshold_bin(),
                        self.threshold_v)

    def bathtub_time(self) -> tuple[np.ndarray, np.ndarray]:
        """BER against sampling time at the threshold: ``(t_ui, ber)``."""
        return self.t_ui, self.ber[:, self._threshold_bin()].astype(float)

    def bathtub_voltage(self) -> tuple[np.ndarray, np.ndarray]:
        """BER against decision threshold at the eye's centre: ``(v, ber)``."""
        i = int(np.searchsorted(self.t_ui, 0.0))
        i = min(max(i, 1), len(self.t_ui) - 1)
        f = (0.0 - self.t_ui[i - 1]) / (self.t_ui[i] - self.t_ui[i - 1])
        f = min(max(f, 0.0), 1.0)
        return self.v, ((1 - f) * self.ber[i - 1] + f * self.ber[i]).astype(float)

    def jitter_budget(self) -> JitterBudget:
        """RJ, DJ and TJ at the target BER from the timing bathtub
        (:func:`fysa.sim.jitter.fit_dual_dirac`)."""
        t, b = self.bathtub_time()
        c = self.contour
        inside = np.abs(t - 0.5 * (c.left_ui + c.right_ui)) <= 0.5 + 1e-9
        return fit_dual_dirac(t[inside], b[inside], self.target_ber,
                              eye_closure_ui=1.0 - c.width_ui, inputs=self.jitter)

    def to_dict(self, *, max_points: int = 257) -> dict:
        """Plain numbers for JSON: the contour, the two bathtubs (the time
        one over the UI around the centre, the voltage one thinned to at
        most *max_points*) and the jitter budget."""
        t, bt = self.bathtub_time()
        keep = np.abs(t) <= 0.5 + 1e-9
        v, bv = self.bathtub_voltage()
        step = max(1, math.ceil(len(v) / max_points))
        return {"target_ber": self.target_ber, "eye_height_v": self.height_v,
                "eye_width_ui": self.width_ui, "noise_rms_v": self.noise_rms_v,
                "contour": self.contour.to_dict(),
                "bathtub_time": {"t_ui": [float(x) for x in t[keep]],
                                 "ber": [float(x) for x in bt[keep]]},
                "bathtub_voltage": {"v": [float(x) for x in v[::step]],
                                    "ber": [float(x) for x in bv[::step]]},
                "jitter": self.jitter_budget().to_dict()}


# --- densities on a grid --------------------------------------------------------

def _shifted(pdf: np.ndarray, shift_bins: np.ndarray) -> np.ndarray:
    """Each row of *pdf* moved up by its own (fractional) number of bins,
    the mass shared between the two bins it lands between. Nothing may fall
    off the grid (the caller sizes it)."""
    n = pdf.shape[1]
    i = np.floor(shift_bins).astype(int)
    f = (shift_bins - i)[:, None]
    padded = np.concatenate([pdf, np.zeros((pdf.shape[0], 1))], axis=1)
    a = np.arange(n)[None, :] - i[:, None]
    b = a - 1
    a = np.where((a < 0) | (a >= n), n, a)
    b = np.where((b < 0) | (b >= n), n, b)
    return ((1.0 - f) * np.take_along_axis(padded, a, axis=1)
            + f * np.take_along_axis(padded, b, axis=1))


def _moved(pdf: np.ndarray, bins: np.ndarray) -> np.ndarray:
    """Each row of *pdf* moved up by its own whole number of bins."""
    n = pdf.shape[1]
    padded = np.concatenate([pdf, np.zeros((pdf.shape[0], 1))], axis=1)
    a = np.arange(n)[None, :] - bins[:, None]
    return np.take_along_axis(padded, np.where((a < 0) | (a >= n), n, a), axis=1)


def _add_cursors(pdf: np.ndarray, half_steps: np.ndarray) -> np.ndarray:
    """*pdf* (rows are phases) convolved with each cursor's two-point
    density: column *k* of *half_steps* is that cursor's ``level * c_k`` in
    bins, per row.

    A cursor moves the density by a whole number of bins up and down; what
    the rounding leaves over is carried to the next cursor, so the sum over
    the cursors (the worst case, peak distortion) is right to half a bin and
    no probability is spread past it. Any other pattern of signs is off by
    the sum of the leftovers with those signs, at most half a bin a cursor.
    """
    carry = np.zeros(pdf.shape[0])
    for k in range(half_steps.shape[1]):
        want = np.abs(half_steps[:, k]) + carry
        whole = np.rint(want).astype(int)
        carry = want - whole
        if not whole.any():
            continue
        pdf = 0.5 * _moved(pdf, whole) + 0.5 * _moved(pdf, -whole)
    return pdf


def _convolve_rows(pdf: np.ndarray, offsets: np.ndarray, masses: np.ndarray) -> np.ndarray:
    """Each row of *pdf* convolved with the masses at whole-bin *offsets*
    (a sum of shifted copies: nothing is subtracted, so the far tails keep
    their precision, which an FFT would lose)."""
    n = pdf.shape[1]
    out = np.zeros_like(pdf)
    for m, w in zip(offsets, masses, strict=True):
        m = int(m)
        if w == 0.0 or abs(m) >= n:
            continue
        if m >= 0:
            out[:, m:] += w * pdf[:, : n - m]
        else:
            out[:, : n + m] += w * pdf[:, -m:]
    return out


def _noise_cdf_kernel(sigma_bins: float) -> tuple[np.ndarray, np.ndarray]:
    """Masses that turn a density at bin centres into the density whose
    running sum is the distribution function *at* the bin centres, in
    Gaussian noise of *sigma_bins*: the Gaussian's probability in each
    interval ``(m - 1, m]``. With no noise that is 1/2 in each of the two
    intervals beside zero, which counts half of a mass sitting exactly on
    the threshold."""
    if sigma_bins <= 0:
        return np.array([0, 1]), np.array([0.5, 0.5])
    big = int(math.ceil(GAUSS_SPAN * sigma_bins)) + 1
    tail = tail_of_q(np.arange(big + 1) / sigma_bins)      # P(X > m), m = 0 .. big
    upper = tail[:-1] - tail[1:]                           # intervals (m - 1, m], m = 1 .. big
    offsets = np.arange(-big + 1, big + 1)
    return offsets, np.concatenate([upper[::-1], upper])


def _cursor_matrix(p: np.ndarray, spu: int, rows: np.ndarray) -> tuple[np.ndarray, int]:
    """``c[r, k]`` = the pulse at ``rows[r] + (k - k0) * spu`` (0 outside
    it), for every *k* that reaches the pulse; returns it with ``k0``."""
    k_lo = -int(math.ceil(rows.max() / spu))
    k_hi = int(math.ceil((len(p) - 1 - rows.min()) / spu))
    ks = np.arange(k_lo, k_hi + 1)
    idx = rows[:, None] + ks[None, :] * spu
    ok = (idx >= 0) & (idx < len(p))
    c = np.where(ok, p[np.clip(idx, 0, len(p) - 1)], 0.0)
    return c, -k_lo


def isi_density(pulse: np.ndarray, samples_per_ui: int, sample_index: int, *,
                level: float = 0.5, n_v_bins: int = 1024
                ) -> tuple[np.ndarray, np.ndarray]:
    """The density of a one sampled at *sample_index* of the pulse: ``(v,
    masses)``, the probability in each bin centred on ``v``. It is the main
    cursor ``level * p(sample_index)`` with every other cursor ``p(sample_index
    + k T)`` added or subtracted with equal probability (module text). The
    density of a zero is its mirror image."""
    p = np.asarray(pulse, dtype=float)
    rows = np.array([int(sample_index)])
    c, k0 = _cursor_matrix(p, samples_per_ui, rows)
    v, dv = _grid(level * np.abs(c).sum(axis=1).max(), n_v_bins)
    return v, _one_density(c, k0, level, len(v), dv)[0]


def _grid(reach: float, n_v_bins: int) -> tuple[np.ndarray, float]:
    """Bin centres symmetric about 0 (0 is one of them) out to a little
    more than *reach*."""
    half = max(8, n_v_bins // 2)
    dv = max(reach, 1e-30) * 1.02 / (half - 1)
    return (np.arange(2 * half + 1) - half) * dv, dv


def _one_density(c: np.ndarray, k0: int, level: float, n: int, dv: float) -> np.ndarray:
    """Density of a one per row of the cursor matrix *c*."""
    pdf = np.zeros((c.shape[0], n))
    pdf[:, n // 2] = 1.0
    pdf = _shifted(pdf, level * c[:, k0] / dv)
    others = np.delete(c, k0, axis=1)
    return _add_cursors(pdf, level * others / dv)


def _crossing(good: float, bad: float, target: float, empty: float = 1.0) -> float:
    """How far from a point at or under *target* towards its neighbour over
    it the BER reaches *target*, taking log BER to run straight between.
    Where the point's BER is exactly 0 (no noise or jitter: nothing to
    interpolate) the answer is *empty*: 1 along the voltage axis, where the
    neighbour's bin is where the probability sits, and 1/2 along the time
    axis, where the edge is somewhere between the two phases."""
    if float(good) <= 0.0:
        return empty
    lg, lb, lt = (math.log10(max(float(x), _TINY)) for x in (good, bad, target))
    return min(max((lt - lg) / (lb - lg), 0.0), 1.0) if lb > lg else 1.0


def _opening(b: np.ndarray, target: float) -> tuple[float, float] | None:
    """The stretch of rows (fractional indices) around the lowest BER where
    *b* is at or under *target*; ``None`` when it never is."""
    low = float(b.min())
    if not low <= target:
        return None
    best = np.nonzero(b <= max(low, 0.0) * (1 + 1e-9) + _TINY)[0]
    r0 = int(best[np.argmin(np.abs(best - len(b) // 2))])
    a = c = r0
    while a > 0 and b[a - 1] <= target:
        a -= 1
    while c < len(b) - 1 and b[c + 1] <= target:
        c += 1
    left = a - _crossing(b[a], b[a - 1], target, 0.5) if a > 0 else float(a)
    right = c + _crossing(b[c], b[c + 1], target, 0.5) if c < len(b) - 1 else float(c)
    return left, right


def _row_bounds(ber: np.ndarray, v: np.ndarray, target: float, j_thr: int
                ) -> tuple[np.ndarray, np.ndarray]:
    """Per row: the voltages above and below the threshold where the BER
    passes *target* (``nan`` where it is over it at the threshold)."""
    n_rows, n = ber.shape
    dv = v[1] - v[0]
    upper = np.full(n_rows, np.nan)
    lower = np.full(n_rows, np.nan)
    bad = ber > target
    for r in np.nonzero(~bad[:, j_thr])[0]:
        up = bad[r, j_thr:]
        j = j_thr + int(np.argmax(up)) if up.any() else n
        upper[r] = v[-1] if j >= n else v[j - 1] + dv * _crossing(ber[r, j - 1], ber[r, j], target)
        dn = bad[r, j_thr::-1]
        j = j_thr - int(np.argmax(dn)) if dn.any() else -1
        lower[r] = v[0] if j < 0 else v[j + 1] - dv * _crossing(ber[r, j + 1], ber[r, j], target)
    return upper, lower


def _interp_nan(x: np.ndarray, xp: np.ndarray, fp: np.ndarray) -> np.ndarray:
    """``np.interp`` that is ``nan`` wherever a neighbour is."""
    ok = np.isfinite(fp)
    y = np.interp(x, xp, np.where(ok, fp, 0.0))
    solid = np.interp(x, xp, ok.astype(float))
    return np.where(solid > 1.0 - 1e-12, y, np.nan)


def _contour(t_ui: np.ndarray, v: np.ndarray, ber: np.ndarray, target: float, j_thr: int,
             threshold_v: float) -> BerContour:
    step = float(t_ui[1] - t_ui[0])
    n_half = max(2, int(round(0.5 / step)))
    t_out = np.linspace(-0.5, 0.5, 2 * n_half + 1)
    span = _opening(ber[:, j_thr].astype(float), target)
    upper, lower = _row_bounds(ber, v, target, j_thr)
    up = _interp_nan(t_out, t_ui, upper)
    lo = _interp_nan(t_out, t_ui, lower)
    if span is None:
        return BerContour(target, t_out, up, lo, 0.0, 0.0, threshold_v, 0.0, 0.0)
    left = float(np.interp(span[0], np.arange(len(t_ui)), t_ui))
    right = float(np.interp(span[1], np.arange(len(t_ui)), t_ui))
    if right - left > 1.0:           # the grid's half-step at each end, at most
        mid = 0.5 * (left + right)
        left, right = mid - 0.5, mid + 0.5
    # The tallest opening is read on the phases that were computed: between
    # them a sharp-peaked pulse's best phase would be interpolated away.
    h = np.where(np.isfinite(upper - lower) & (np.abs(t_ui) <= 0.5), upper - lower, 0.0)
    k = int(np.argmax(h))
    mid = up[n_half] - lo[n_half]
    return BerContour(target, t_out, up, lo, float(h[k]), max(right - left, 0.0), threshold_v,
                      left, right, centre_height_v=float(mid) if np.isfinite(mid) else 0.0,
                      t_height_ui=float(t_ui[k]))


def aggressor_density(pulse: np.ndarray, samples_per_ui: int, v: np.ndarray, *,
                      level: float = 0.5, stride: int = 1) -> np.ndarray:
    """What an aggressor with no fixed phase to the victim adds, as masses
    on the grid *v*: the density of ``sum_k a_k x(phi + k T)`` (every symbol
    random, *x* the aggressor's pulse response at the victim's receiver)
    averaged over the phases ``phi`` of one UI."""
    x = np.asarray(pulse, dtype=float)
    rows = np.arange(0, samples_per_ui, stride)
    c, _k0 = _cursor_matrix(x, samples_per_ui, rows)
    dv = v[1] - v[0]
    pdf = np.zeros((len(rows), len(v)))
    pdf[:, len(v) // 2] = 1.0
    return _add_cursors(pdf, level * c / dv).mean(axis=0)


def statistical_eye(pulse: np.ndarray, samples_per_ui: int, *, level: float = 0.5,
                    target_ber: float = 1e-12, noise_rms_v: float = 0.0,
                    jitter: JitterSpec | None = None,
                    aggressors: Sequence[np.ndarray] = (),
                    aggressors_synchronous: bool = True,
                    sample_index: int | None = None, threshold_v: float = 0.0,
                    n_v_bins: int = 1024, max_phases_per_ui: int = 96) -> StatEye:
    """The statistical eye of *pulse* (the response to one symbol, sampled
    *samples_per_ui* times a UI) for symbols of ``+level`` and ``-level``.

    *aggressors* are crosstalk pulse responses at the same receiver, on the
    same samples as *pulse*: with *aggressors_synchronous* their cursors
    join the victim's at the phase they are given; without it each is
    averaged over its phase. *noise_rms_v* is Gaussian voltage noise at the
    sampler and *jitter* the jitter between data and sampling clock.
    *sample_index* is the sample of the pulse to centre the search on
    (:func:`fysa.sim.dfe.sampling_index` by default); a DFE is applied by
    passing its equalised pulse and its ``sample_index``.

    The eye's centre (``t_ui`` = 0) is the middle of the stretch of phases
    where a threshold of *threshold_v* meets *target_ber*, or the phase of
    lowest BER when none does.
    """
    from fysa.sim.dfe import sampling_index
    p = np.asarray(pulse, dtype=float)
    spu = int(samples_per_ui)
    if not p.size or spu < 2:
        raise ValueError("need a pulse response and at least two samples per UI")
    if not 0.0 < target_ber < 0.5:
        raise ValueError("target_ber must be between 0 and 0.5")
    spec = jitter or JitterSpec()
    s0 = sampling_index(p, spu) if sample_index is None else int(sample_index)
    stride = max(1, math.ceil(spu / max_phases_per_ui))
    m = int(math.ceil(spu / stride))                  # one UI either side
    rows = s0 + np.arange(-m, m + 1) * stride
    c, k0 = _cursor_matrix(p, spu, rows)
    reach = level * np.abs(c).sum(axis=1).max()
    agg = [np.asarray(a, dtype=float) for a in aggressors]
    agg_c = [_cursor_matrix(a, spu, rows)[0] for a in agg]
    if aggressors_synchronous:
        reach += sum(level * np.abs(x).sum(axis=1).max() for x in agg_c)
    else:
        for a in agg:
            reach += level * max(np.abs(a[ph::spu]).sum() for ph in range(spu))
    reach += GAUSS_SPAN * noise_rms_v
    v, dv = _grid(reach, n_v_bins)
    n = len(v)
    pdf = _one_density(c, k0, level, n, dv)
    n_cursors = int((np.abs(c).max(axis=0) > 0).sum())
    for a, ac in zip(agg, agg_c, strict=True):
        if aggressors_synchronous:
            pdf = _add_cursors(pdf, level * ac / dv)
        else:
            d = aggressor_density(a, spu, v, level=level, stride=stride)
            keep = np.nonzero(d)[0]
            pdf = _convolve_rows(pdf, keep - n // 2, d[keep])
    offsets, masses = _noise_cdf_kernel(noise_rms_v / dv)
    one_low = np.cumsum(_convolve_rows(pdf, offsets, masses), axis=1)   # P(one < v)
    ber = 0.5 * (one_low + one_low[:, ::-1])       # a zero is the mirror image
    if spec.any:
        shifts, w = sampling_weights(spec, stride / spu)
        mixed = np.zeros_like(ber)
        n_rows = len(rows)
        for d, wd in zip(shifts, w, strict=True):
            if wd == 0.0:
                continue
            src = np.arange(n_rows) - int(d)
            ok = (src >= 0) & (src < n_rows)
            mixed[ok] += wd * ber[src[ok]]
            mixed[~ok] += wd * 0.5                 # outside: another symbol
        ber = mixed
    j_thr = int(np.argmin(np.abs(v - threshold_v)))
    span = _opening(ber[:, j_thr], target_ber)
    centre = 0.5 * (span[0] + span[1]) if span else float(np.argmin(ber[:, j_thr]))
    t_ui = (np.arange(len(rows)) - centre) * stride / spu
    contour = _contour(t_ui, v, ber, target_ber, j_thr, threshold_v)
    return StatEye(t_ui=t_ui, v=v, ber=ber.astype(np.float32), target_ber=target_ber,
                   threshold_v=float(v[j_thr]), samples_per_ui=spu,
                   sample_index=int(round(rows[0] + centre * stride)), level=level,
                   noise_rms_v=noise_rms_v, jitter=spec, contour=contour,
                   n_cursors=n_cursors, n_aggressors=len(agg), sample_indices=rows)


def ber_contour(channel_result, ber: float | None = None) -> BerContour | None:
    """The equalised eye's contour of a channel result
    (:class:`fysa.sim.channel.ChannelResult`) at *ber*, or at the BER it was
    run for when *ber* is ``None``. ``None`` when the channel has no
    statistical eye (the setting is off, or it could not be computed).

    This is the hand-over for judging a mask: ``t_ui`` (sampling time in UI
    from the eye's centre), ``upper_v`` and ``lower_v`` (the boundary in
    volts, ``nan`` where closed), ``height_v`` and ``width_ui``. Transmit
    FFE, receive CTLE and DFE are already in it.
    """
    stat = getattr(channel_result, "stat_eye", None)
    if stat is None:
        return None
    return stat.contour if ber is None or ber == stat.target_ber else stat.contour_at(ber)
