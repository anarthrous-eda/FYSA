"""What a driver sends: its own frequency, and a clock or random data.

The board has one *Clock frequency* and one *Activity* in the simulation
settings. A driving pin can have its own in the project
(``models.stimuli["U3.7"]``, :class:`DriverStimulus`):

* ``rate_hz``: a clock's frequency, or the bit rate of data. Left out: the
  settings' clock frequency (data: one bit per cycle of it).
* ``pattern``: ``clock`` (toggles all the time), ``data`` (random bits), or
  left out: what the settings say, at this driver's frequency.

:class:`Activity` is the result of the two, and gives the simulations the
source's spectrum. Two kinds of spectrum are asked for:

* the **wave**: the periodic waveform whose response is the noise waveform.
  A clock's own cycle (also for a burst), or for data one PRBS7 pattern;
* the **band**: what the activity puts below a victim's band edge. A clock's
  or a burst's harmonics are lines. Random data has a continuous spectrum
  there, (A^2 / 4 R) sinc^2(f / R) for bits of A volts at R bits per second:
  it is given as evenly spaced lines of the same power with fixed,
  scrambled phases.

Drivers at different frequencies have no common period, so their responses
can't be added sample by sample. In time every alignment of them comes up,
so the worst case is the sum of their extremes (:func:`worst_peak`), and
:func:`overlay` draws them lined up that way.
"""
from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from fysa.sim import waveform as wf
from fysa.sim.eye import prbs

if TYPE_CHECKING:
    from fysa.sim.settings import SimSettings

CLOCK, DATA, BURST = "clock", "data", "burst"
PATTERNS = ("", CLOCK, DATA)
MIN_RATE_HZ = 1.0
#: Lines that stand for the continuous spectrum of random data in a band.
_BAND_LINES = 256
_PRBS_BITS = 127


@dataclass(frozen=True)
class DriverStimulus:
    #: Clock frequency (Hz) or bit rate (b/s); 0: the settings' clock frequency.
    rate_hz: float = 0.0
    pattern: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> DriverStimulus | None:
        """The stimulus, or ``None`` if *d* sets nothing usable."""
        if not isinstance(d, dict):
            return None
        try:
            rate = float(d.get("rate_hz") or 0.0)
        except (TypeError, ValueError):
            return None
        pattern = str(d.get("pattern") or "")
        if pattern not in PATTERNS or not math.isfinite(rate) or (rate and rate < MIN_RATE_HZ):
            return None
        return cls(rate, pattern) if rate or pattern else None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in (("rate_hz", self.rate_hz), ("pattern", self.pattern)) if v}


@dataclass(frozen=True)
class Activity:
    """What a driver does, with the settings filled in."""
    kind: str                       # CLOCK, BURST or DATA
    hz: float                       # clock frequency, or bit rate of DATA
    cycles: int = 0                 # BURST
    frame_s: float = 0.0
    #: The driver's own stimulus, not the settings'.
    own: bool = False
    #: Set to a clock on the driver: its eye is that clock, not random bits.
    clock_eye: bool = False

    @classmethod
    def of(cls, stim: DriverStimulus | None, s: SimSettings) -> Activity:
        st = stim or DriverStimulus()
        kind = st.pattern or (BURST if s.pattern == BURST else CLOCK)
        burst = (int(s.burst_cycles), s.frame_s) if kind == BURST else (0, 0.0)
        return cls(kind, st.rate_hz or s.clock_hz, *burst, own=stim is not None,
                   clock_eye=st.pattern == CLOCK)

    def describe(self) -> str:
        if self.kind == DATA:
            return f"{self.hz / 1e6:g} Mb/s random data"
        return f"{self.hz / 1e6:g} MHz " + ("clock" if self.kind == CLOCK else
                                            f"clock in bursts of {self.cycles}")

    # --- the eye ------------------------------------------------------------------

    @property
    def ui_s(self) -> float:
        """A bit of the eye: half a clock cycle for a clock, else a whole
        cycle (one bit per clock) or data bit."""
        return (0.5 if self.clock_eye else 1.0) / self.hz

    def eye_bits(self, n: int) -> np.ndarray:
        if self.clock_eye:
            return (1 - np.arange(n) % 2).astype(np.int8)
        return prbs(7, n)

    @property
    def eye_text(self) -> str:
        if not self.own:
            return "at the clock rate"
        if self.clock_eye or self.kind == DATA:
            return f"· {self.describe()}"
        return f"at its {self.hz / 1e6:g} MHz clock rate"

    # --- the wave -------------------------------------------------------------------

    @property
    def wave_key(self) -> tuple[bool, float]:
        """Drivers with the same one switch in step."""
        return self.kind == DATA, self.hz

    @property
    def wave_period(self) -> float:
        return (_PRBS_BITS if self.kind == DATA else 1.0) / self.hz

    def wave_count(self, fmax: float) -> int:
        """Harmonics of the wave up to *fmax*."""
        return max(1, int(fmax * _PRBS_BITS / self.hz if self.kind == DATA else fmax / self.hz))

    def wave_freqs(self, fmax: float) -> np.ndarray:
        return np.arange(self.wave_count(fmax) + 1) / self.wave_period

    def wave(self, n: int, rise: float, fall: float, v: float = 1.0) -> np.ndarray:
        """Coefficients c_0 .. c_n of the wave, between 0 and *v*."""
        if self.kind != DATA and self._fits(rise, fall):
            return wf.clock(self.hz, rise, fall_s=fall, v_high=v).harmonics(n)
        return v * _ramps(*self._edges(), rise, fall, self.wave_period, n)

    def wave_current(self, n: int, rise: float, v: float, c_load: float) -> np.ndarray:
        """The same of the supply current: *c_load* charged by each rising edge."""
        if self.kind != DATA and self._fits(rise, rise):
            from fysa.sim.supply import supply_current_coeffs
            return supply_current_coeffs(wf.clock(self.hz, rise, v_high=v), c_load, n)
        return _charges(self._edges()[0], rise, c_load * v, self.wave_period, n)

    def _edges(self) -> tuple[np.ndarray, np.ndarray]:
        """When the wave's rising and falling edges start."""
        if self.kind != DATA:
            return np.array([0.0]), np.array([0.5 / self.hz])
        b = prbs(7, _PRBS_BITS)
        before = np.roll(b, 1)
        t = np.arange(_PRBS_BITS) / self.hz
        return t[(b == 1) & (before == 0)], t[(b == 0) & (before == 1)]

    def _fits(self, rise: float, fall: float) -> bool:
        """Whether a clock's edges end before the next ones start."""
        half = 0.5 / self.hz
        return (rise + fall) / 2 < half and (self.kind == CLOCK or max(rise, fall) < half)

    def too_slow(self, rise: float, fall: float) -> bool:
        """Whether the edges take so long that the levels are never reached."""
        half = (1.0 if self.kind == DATA else 0.5) / self.hz
        return max(rise, fall) > half

    # --- the band ---------------------------------------------------------------------

    @property
    def share(self) -> float:
        """The share of the time it is switching."""
        return min(self.cycles / self.hz / self.frame_s, 1.0) if self.kind == BURST else 1.0

    def band_period(self, band: float) -> float:
        if self.kind == DATA:
            return _BAND_LINES / band
        if self.kind == BURST and self.cycles * (1.0 / self.hz) < self.frame_s:
            return self.frame_s
        return 1.0 / self.hz

    def band_freqs(self, band: float) -> np.ndarray:
        period = self.band_period(band)
        n = _BAND_LINES if self.kind == DATA else max(1, int(band * period))
        return np.arange(n + 1) / period

    def band(self, f: np.ndarray, rise: float, fall: float, v: float = 1.0) -> np.ndarray:
        """Coefficients at *f* (of :meth:`band_freqs`), between 0 and *v*."""
        if self.kind == DATA:
            power = np.sinc(f / self.hz) * np.sinc(f * (rise + fall) / 2)
            return 0.5 * v * np.sqrt(f[1] / self.hz) * power * _phases(len(f))
        n = len(f) - 1
        if self._fits(rise, fall):
            return self._pwl(rise, fall, v).harmonics(n)
        return v * _ramps(*self._burst_edges(), rise, fall, 1.0 / f[1], n)

    def band_current(self, f: np.ndarray, rise: float, v: float, c_load: float) -> np.ndarray:
        """The same of the supply current. Of random bits one boundary in
        four has a rising edge, and never two in a row."""
        if self.kind == DATA:
            s = 3 / 16 - np.cos(2 * np.pi * f / self.hz) / 8
            return c_load * v * np.sqrt(self.hz * f[1] * s) * np.sinc(f * rise) * _phases(len(f))
        n = len(f) - 1
        if self._fits(rise, rise):
            from fysa.sim.supply import supply_current_coeffs
            return supply_current_coeffs(self._pwl(rise, rise, v), c_load, n)
        return _charges(self._burst_edges()[0], rise, c_load * v, 1.0 / f[1], n)

    def _pwl(self, rise: float, fall: float, v: float) -> wf.Pwl:
        if self.kind == BURST:
            return wf.burst(self.hz, rise, self.cycles, self.frame_s, fall_s=fall, v_high=v)
        return wf.clock(self.hz, rise, fall_s=fall, v_high=v)

    def _burst_edges(self) -> tuple[np.ndarray, np.ndarray]:
        cycles = self.cycles if self.kind == BURST and self.share < 1.0 else 1
        up = np.arange(cycles) / self.hz
        return up, up + 0.5 / self.hz


def _phases(n: int) -> np.ndarray:
    """Scrambled, but the same every time; no DC."""
    out = np.exp(2j * np.pi * np.random.default_rng(7).random(n))
    out[0] = 0.0
    return out


def _train(times: np.ndarray, period: float, n: int) -> np.ndarray:
    """sum_i exp(-j w_k t_i), k = 0 .. n."""
    out = np.zeros(n + 1, complex)
    w = 2 * np.pi * np.arange(n + 1) / period
    for t in times:
        out += np.exp(-1j * w * t)
    return out


def _charges(times: np.ndarray, width: float, charge: float, period: float, n: int
             ) -> np.ndarray:
    """Coefficients of a flat pulse of *charge*, *width* long, from each of *times*."""
    f = np.arange(n + 1) / period
    return (charge / period * _train(times, period, n) * np.sinc(f * width)
            * np.exp(-1j * np.pi * f * width))


def _ramps(up: np.ndarray, down: np.ndarray, rise: float, fall: float, period: float,
           n: int) -> np.ndarray:
    """Coefficients of a 0 to 1 V waveform that ramps up from each of *up* and
    down from each of *down*. Ramps that overlap add, so an edge longer than
    its pulse turns back before the level."""
    d = _charges(up, rise, 1.0, period, n) - _charges(down, fall, 1.0, period, n)
    out = np.zeros(n + 1, complex)
    k = np.arange(1, n + 1)
    out[1:] = d[1:] / (2j * np.pi * k / period)
    # Each up / down pair holds 1 V from half way up to half way down.
    high = np.sum(down) - np.sum(up)
    if len(down) and len(up) and down.min() < up.min():     # it starts high
        high += period
    out[0] = (high + len(up) * (fall - rise) / 2) / period
    return out


# --- several frequencies in one solve ---------------------------------------------------

class Lines:
    """The frequencies of several spectra, solved in one go.

    A slow clock or a data pattern with quick edges has tens of thousands of
    lines. Past *limit* a circuit is solved on :attr:`grid` (at most 5 MHz
    apart up to 40 GHz, closer at low frequency) and read off between its
    points by :meth:`of`. Up to it the grid is the lines themselves."""

    def __init__(self, parts: Mapping[Hashable, np.ndarray], limit: float = 8000) -> None:
        self.slices: dict[Hashable, slice] = {}
        at = 0
        for key, f in parts.items():
            self.slices[key] = slice(at, at + len(f))
            at += len(f)
        self.f = np.concatenate(list(parts.values()))
        self.grid = self.f
        if at > limit:
            top = float(self.f.max())
            step = max(5e6, top / limit)
            low = float(self.f[self.f > 0].min())
            fine = np.geomspace(low, max(8 * step, 2 * low), 600)
            grid = np.unique(np.concatenate([[0.0], fine, np.arange(step, top, step), [top]]))
            if len(grid) < at:
                self.grid = grid

    def of(self, key: Hashable, y: np.ndarray) -> np.ndarray:
        """*y*, known on the grid, at the lines of *key*."""
        part = self.slices[key]
        if self.grid is self.f:
            return y[part]
        f = self.f[part]
        if np.iscomplexobj(y):
            return np.interp(f, self.grid, y.real) + 1j * np.interp(f, self.grid, y.imag)
        return np.interp(f, self.grid, y)

    def freqs(self, key: Hashable) -> np.ndarray:
        return self.f[self.slices[key]]


# --- adding what has no common period -------------------------------------------------

def worst_peak(waves: Sequence[np.ndarray]) -> float:
    """The largest |sum| of periodic waveforms free to slide past each other."""
    if not waves:
        return 0.0
    return max(sum(float(np.max(w)) for w in waves), -sum(float(np.min(w)) for w in waves))


def overlay(waves: Sequence[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    """The sum of periodic waveforms ``(t, v)`` (t from 0, evenly spaced, one
    period), slid so that their extremes meet in the middle of the longest."""
    if not waves:
        return np.zeros(0), np.zeros(0)
    if len(waves) == 1:
        return waves[0]
    periods = [len(t) * float(t[1]) for t, _v in waves]
    span = max(periods)
    n = int(min(max(span / min(float(t[1]) for t, _v in waves), 2048), 32768)) // 2 * 2
    t = np.arange(n) * span / n
    up = sum(float(np.max(v)) for _t, v in waves) >= -sum(float(np.min(v)) for _t, v in waves)
    total = np.zeros(n)
    for (tw, v), period in zip(waves, periods, strict=True):
        i = int(np.argmax(v) if up else np.argmin(v))
        x = np.mod(t - t[n // 2] + float(tw[i]), period)
        x[n // 2] = float(tw[i])
        total += np.interp(x, np.append(tw, period), np.append(v, v[0]))
    return t, total
