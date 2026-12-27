"""What a receiver's waveform is judged on.

For every receiver (single-ended: the pad voltage; a pair: ``Vp - Vn``):

* **levels** - the settled high and low (at the eye centre for a data
  pattern, at the end of each plateau for a step), the extremes, overshoot
  above the high level and undershoot below the low one;
* **margins** - for a data pattern, the inner eye at its best sampling
  phase against the receiver's thresholds: high margin ``min(ones) - Vinh``,
  low margin ``Vinl - max(zeros)`` (a pair: ``+/- Vth``); for a step, the
  same over each plateau (so ringback into the threshold region shows);
* **eye** - inner height at the threshold and width (crossing jitter);
* **timing** - flight time from the driver pin's reference crossing (a
  pair's zero crossing; a single line's 25 % point, the middle of the
  incident wave on a matched line) to the receiver's crossing of its mid
  threshold (median over the edges), and
  the 20-80 % rise time of the first rising edge at the receiver.

A receiver fails when a margin is negative or a pin exceeds a configured
input limit for longer than allowed. Pin limits are relative to ground,
including on a pair where each leg is checked independently.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from fysa.sim.eye import eye_metrics
from fysa.sim.eye_mask import FAIL as MASK_FAIL
from fysa.sim.eye_mask import MaskResult


@dataclass
class ReceiverMetrics:
    block: str
    diff: bool
    high_level_v: float = float("nan")
    low_level_v: float = float("nan")
    v_max: float = float("nan")
    v_min: float = float("nan")
    overshoot_v: float = float("nan")
    undershoot_v: float = float("nan")
    high_margin_v: float = float("nan")
    low_margin_v: float = float("nan")
    eye_height_v: float = float("nan")
    eye_width_ui: float = float("nan")
    flight_s: float = float("nan")
    rise_s: float = float("nan")
    vcm_v: float = float("nan")
    vinh: float = float("nan")
    vinl: float = float("nan")
    #: the probe measured (an IBIS receiver's die pad, else its pin)
    probe: str = ""
    noise_pp_v: float = float("nan")
    #: the eye against the topology's eye mask (:func:`fysa.prelayout.run.judge_masks`)
    mask: MaskResult | None = None
    #: the signal is an IBIS-AMI model's output, in its own units
    model_units: bool = False
    #: the line never crossed the threshold (judged as a quiet victim)
    quiet: bool = False
    notes: list[str] = field(default_factory=list)
    vin_min_v: float | None = None
    vin_max_v: float | None = None
    vin_allow_s: float = 0.0
    #: Longest continuous excursion on any one pin. Infinity means a
    #: repeating waveform never returns inside the limit.
    below_min_s: float = 0.0
    above_max_s: float = 0.0

    @property
    def vin_failed(self) -> bool:
        duration = max(self.below_min_s, self.above_max_s)
        return duration > self.vin_allow_s and not math.isclose(duration, self.vin_allow_s)

    @property
    def passed(self) -> bool | None:
        mask = self.mask
        judged = mask is not None and mask.judged
        if self.vin_failed or (mask is not None and mask.status == MASK_FAIL):
            return False
        m = [x for x in (self.high_margin_v, self.low_margin_v) if np.isfinite(x)]
        if not m:
            return True if judged else None
        return min(m) >= 0.0

    @property
    def worst_margin_v(self) -> float:
        m = [x for x in (self.high_margin_v, self.low_margin_v) if np.isfinite(x)]
        return min(m) if m else float("nan")


def crossings(t: np.ndarray, v: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    """Times of upward and downward crossings of *level* (interpolated)."""
    s = v - level
    sgn = s >= 0
    i = np.nonzero(sgn[1:] != sgn[:-1])[0]
    if not len(i):
        return np.array([]), np.array([])
    frac = s[i] / (s[i] - s[i + 1])
    tc = t[i] + frac * (t[i + 1] - t[i])
    up = sgn[i + 1]
    return tc[up], tc[~up]


def _longest_excursion(t: np.ndarray, margin: np.ndarray, periodic: bool) -> float:
    """Longest interval strictly below zero, interpolating both crossings."""
    if not np.isfinite(margin).all():
        raise ValueError("Cannot check VIN limits with non-finite pin voltages.")
    outside = margin < 0
    if not outside.any():
        return 0.0
    if periodic:
        if outside.all():
            return math.inf
        # Live returns one uniformly sampled period without the repeated endpoint.
        period = len(t) * (t[1] - t[0])
        t = np.append(t, t[0] + period)
        margin = np.append(margin, margin[0])
    ends, starts = crossings(t, margin, 0.0)
    if periodic:
        if outside[0]:
            # The last excursion continues through the start of the next cycle.
            ends = np.append(ends[1:], ends[0] + period)
    else:
        if outside[0]:
            starts = np.insert(starts, 0, t[0])
        if outside[-1]:
            ends = np.append(ends, t[-1])
    return float(np.max(ends - starts))


def check_input_limits(m: ReceiverMetrics, t: np.ndarray, pins: tuple[np.ndarray, ...], *,
                       minimum: float | None, maximum: float | None, allow_s: float,
                       periodic: bool) -> str:
    """Check external pin voltages over the whole run, including startup and quiet lines."""
    m.vin_min_v, m.vin_max_v, m.vin_allow_s = minimum, maximum, allow_s
    events = []
    for label, limit in (("min", minimum), ("max", maximum)):
        if limit is None:
            continue
        widths = [_longest_excursion(t, v - limit if label == "min" else limit - v, periodic)
                  for v in pins]
        duration = max(widths)
        if label == "min":
            m.below_min_s = duration
        else:
            m.above_max_s = duration
        if duration > 0:
            leg = ("P ", "N ")[widths.index(duration)] if m.diff else ""
            direction = "below" if label == "min" else "above"
            span = "continuously" if math.isinf(duration) else f"for {duration * 1e12:.5g} ps"
            events.append(f"{leg}{direction} VIN {label} ({limit:g} V) {span}")
    if not events:
        return ""
    status = "FAIL" if m.vin_failed else "within allowance"
    note = f"VIN {status}: " + ", ".join(events) + f" (allowed {allow_s * 1e12:.5g} ps)"
    m.notes.append(note)
    return note


@dataclass(frozen=True)
class Launch:
    """The driver a flight time is measured from: its waveform, the levels
    its rising and falling edges are timed at, and the bits it sends."""
    v: np.ndarray
    rise_level: float
    fall_level: float
    bits: np.ndarray               # as driven (an inverted driver's are inverted)
    delay_s: float = 0.0
    periodic: bool = True          # the waveforms are one period of a repeating pattern


#: Below this correlation with the driver's bits a receiver is not following it.
_MIN_CORRELATION = 0.3


def flight_times(t: np.ndarray, drv: Launch, rx: np.ndarray, rx_level: float,
                 ui: float) -> list[float]:
    """Each edge the driver sends, from the driver's crossing to the
    receiver's crossing of the same edge. The line may hold several bits, so
    the edge is found by the lag at which the receiver best follows the
    driver's bits; empty if it does not follow them."""
    n = len(t)
    dt = float(t[1] - t[0])
    period = n * dt
    k = np.floor((t - drv.delay_s) / ui + 1e-6).astype(int)
    sent = drv.bits[k % len(drv.bits) if drv.periodic else
                    np.where(k < 0, len(drv.bits) - 1, np.minimum(k, len(drv.bits) - 1))]
    a, b = sent - np.mean(sent), rx - np.mean(rx)
    norm = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    if norm <= 0.0:
        return []
    corr = np.fft.irfft(np.conj(np.fft.rfft(a)) * np.fft.rfft(b), n) / norm
    best = float(np.max(corr))
    if best < _MIN_CORRELATION:
        return []
    # A repeating pattern (a clock) matches at several lags: take the first.
    lag = float(np.argmax(corr >= best - 1e-3 * abs(best))) * dt
    du, dd = crossings(t, drv.v, drv.rise_level)[0], crossings(t, drv.v, drv.fall_level)[1]
    ru, rd = crossings(t, rx, rx_level)

    def first(times: np.ndarray, start: float, width: float) -> float | None:
        """The first of *times* within *width* after *start*, as a time after *start*."""
        d = times - start
        if drv.periodic:
            d = np.mod(d, period)
        d = d[(d >= 0.0) & (d < width)]
        return float(np.min(d)) if len(d) else None
    out = []
    for i, bit in enumerate(drv.bits):
        if bit == drv.bits[i - 1]:
            continue
        sent_at = i * ui + drv.delay_s - dt
        x = first(du if bit else dd, sent_at, ui)
        y = first(ru if bit else rd, sent_at + lag - 0.5 * ui, ui)
        if x is not None and y is not None:
            f = lag - 0.5 * ui + y - x
            if f >= 0.0:
                out.append(f)
    return out


def rise_time(t: np.ndarray, v: np.ndarray, lo: float, hi: float) -> float:
    """20-80 % time of the first rising edge between *lo* and *hi*."""
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return float("nan")
    u20, _ = crossings(t, v, lo + 0.2 * (hi - lo))
    u80, _ = crossings(t, v, lo + 0.8 * (hi - lo))
    for a in u20:
        later = u80[u80 >= a]
        if len(later):
            return float(later[0] - a)
    return float("nan")


def receiver_metrics(block: str, diff: bool, t: np.ndarray, v: np.ndarray, *,
                     kind: str, spu: int, ui: float, vinh: float, vinl: float,
                     drv: Launch | None, skip_ui: int,
                     vcm: np.ndarray | None = None) -> ReceiverMetrics:
    m = ReceiverMetrics(block, diff, vinh=vinh, vinl=vinl)
    thr = 0.5 * (vinh + vinl)
    m.v_max, m.v_min = float(np.max(v)), float(np.min(v))
    if vcm is not None:
        m.vcm_v = float(np.mean(vcm))
    m.noise_pp_v = m.v_max - m.v_min
    if m.v_max < thr or m.v_min > thr:
        # A quiet line (its driver held, or switching too little to cross):
        # judge the noise on it against the threshold on its own side.
        level = float(np.median(v))
        m.quiet = True
        if m.v_max < thr:
            m.low_level_v = level
            m.low_margin_v = vinl - m.v_max
        else:
            m.high_level_v = level
            m.high_margin_v = m.v_min - vinh
        m.notes.append(f"quiet line: {m.noise_pp_v * 1e3:.1f} mV peak to peak of noise")
        return m
    if kind == "step":
        # 0110: the driver rises at 1 UI and falls at 3 UI. The high plateau
        # runs from the receiver's first rise through Vinh to the falling
        # edge's arrival (its first fall through the mid threshold after
        # 3 UI); the low plateau from its fall through Vinl round to the
        # next rise (the pattern repeats).
        n = len(v)
        m.high_level_v = float(np.median(v[(t > 2.5 * ui) & (t < 3.0 * ui)]))
        m.low_level_v = float(np.median(v[(t > 0.5 * ui) & (t < 1.0 * ui)]))
        up_h, dn_h = crossings(t, v, vinh)
        up_m, dn_m = crossings(t, v, thr)
        up_l, dn_l = crossings(t, v, vinl)
        # Edge arrivals: the first crossings of the mid threshold after the
        # driver's edges; each plateau ends where its edge last leaves it.
        t_fall = dn_m[dn_m > 3.0 * ui]
        t_fall_at = float(t_fall[0]) if len(t_fall) else float(t[-1])
        t_rise = up_m[up_m > ui]
        t_rise_at = float(t_rise[0]) if len(t_rise) else ui
        start = up_h[(up_h > ui) & (up_h < t_fall_at)]
        ends = dn_h[dn_h < t_fall_at]
        if len(start):
            end = float(ends[-1]) if len(ends) and ends[-1] > start[0] else t_fall_at
            seg = v[(t > start[0]) & (t < end)]
            m.high_margin_v = float(np.min(seg) - vinh) if len(seg) else 0.0
        else:
            m.high_margin_v = float(np.max(v[(t > ui) & (t < t_fall_at)]) - vinh)
        lo_start = dn_l[dn_l > 3.0 * ui]
        lo_ends = up_l[up_l < t_rise_at]
        if len(lo_start):
            end = float(lo_ends[-1]) if len(lo_ends) else t_rise_at
            seg = np.concatenate([v[t > lo_start[0]], v[t < end]])
            m.low_margin_v = float(vinl - np.max(seg)) if len(seg) else 0.0
        else:
            m.low_margin_v = float(vinl - np.min(v[t > 3.0 * ui])) if n else float("nan")
    else:
        start = skip_ui * spu
        if len(v) - start < 4 * spu:
            start = 0
        try:
            em = eye_metrics(v, spu, threshold=thr, skip_ui=start // spu)
            m.eye_height_v = float(em.height_v)
            m.eye_width_ui = float(em.width_ui)
            ph = int(round(em.centre_phase_ui * spu)) % spu
            samples = v[start + ph::spu]
            ones, zeros = samples[samples >= thr], samples[samples < thr]
            if len(ones) and len(zeros):
                m.high_level_v = float(np.mean(ones))
                m.low_level_v = float(np.mean(zeros))
                m.high_margin_v = float(np.min(ones) - vinh)
                m.low_margin_v = float(vinl - np.max(zeros))
            else:
                m.notes.append("the waveform never crosses the threshold")
                m.high_margin_v = float(np.max(samples) - vinh)
                m.low_margin_v = float(vinl - np.min(samples))
        except (ValueError, IndexError) as e:
            m.notes.append(f"eye not measured: {e}")
    if np.isfinite(m.high_level_v):
        m.overshoot_v = max(0.0, m.v_max - m.high_level_v)
    if np.isfinite(m.low_level_v):
        m.undershoot_v = max(0.0, m.low_level_v - m.v_min)
    if drv is not None:
        fl = flight_times(t, drv, v, thr, ui)
        if fl:
            m.flight_s = float(np.median(fl))
    m.rise_s = rise_time(t, v, m.low_level_v, m.high_level_v)
    return m
