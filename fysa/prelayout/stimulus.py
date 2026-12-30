"""Stimulus patterns and the sampled source waveforms built from them.

Every stimulus is a bit sequence at a unit interval (UI):

* ``prbs`` - a PRBS of the given order (:func:`fysa.sim.eye.prbs`), for eyes;
* ``clock`` - alternating bits, UI = half the period;
* ``step`` - low, a rising edge, high, a falling edge, low: ``0110`` with a
  UI long enough for the circuit to settle (automatic unless set);
* ``pattern`` - bits typed in.

The Live engine treats the sequence as periodic (its steady state); the
Accurate engine runs it once from the DC state of the last bit.

:func:`edge_train` samples a waveform from the bits: each transition plays
its edge (a linear ramp for an ideal source, the IBIS switching
coefficients for a buffer) until the next transition, which starts from
where the last one got to (a ramp) or from its own start (an IBIS table,
which is how IBIS simulators truncate an edge cut short).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from fysa.sim.eye import prbs as prbs_bits


@dataclass(frozen=True)
class Pattern:
    kind: str
    bits: np.ndarray               # 0 / 1
    ui_s: float
    order: int = 7                 # PRBS order (for an uncorrelated copy)
    # A transient run can specify independent sampled bit trains per IBIS driver.
    channels: dict[str, np.ndarray] | None = None

    @property
    def period_s(self) -> float:
        return len(self.bits) * self.ui_s


def make_pattern(stim: dict, *, delay_s: float = 0.0, edge_s: float = 1e-9,
                 max_bits: int = 4096) -> Pattern:
    """The pattern of a topology's stimulus settings. *delay_s* (longest
    path) and *edge_s* (fastest edge) size an automatic step window."""
    kind = str(stim.get("kind", "prbs"))
    if kind == "clock":
        f = float(stim.get("clock_mhz", 100.0)) * 1e6
        if f <= 0:
            raise ValueError("clock frequency must be positive")
        return Pattern(kind, np.array([1, 0] * 16, dtype=np.int8), 0.5 / f)
    if kind == "step":
        win = float(stim.get("window_ns", 0.0)) * 1e-9
        # Automatic: long enough for three round trips and the edge to settle.
        ui = win / 4 if win > 0 else max(2e-9, 3.0 * delay_s + 8 * edge_s)
        return Pattern(kind, np.array([0, 1, 1, 0], dtype=np.int8), ui)
    rate = float(stim.get("bit_rate_mbps", 800.0)) * 1e6
    if rate <= 0:
        raise ValueError("bit rate must be positive")
    if kind == "pattern":
        text = "".join(ch for ch in str(stim.get("pattern", "01")) if ch in "01")
        if len(text) < 2:
            raise ValueError("a pattern needs at least two bits of 0 and 1")
        bits = np.array([int(ch) for ch in text], dtype=np.int8)
        return Pattern(kind, bits[:max_bits], 1.0 / rate)
    order = int(stim.get("prbs_order", 7))
    n = int(stim.get("n_bits", 127) or 127)
    n = max(8, min(n, max_bits))
    bits = prbs_bits(order, n).astype(np.int8)
    return Pattern("prbs", bits, 1.0 / rate, order)


_OTHER_SEEDS = (0x2D, 0x5A, 0x33, 0x4F, 0x17, 0x69, 0x0B, 0x71)


def bits_for(pattern: Pattern, data: str, variant: int = 0) -> np.ndarray:
    """The bits a driver plays: the pattern (``main``), an uncorrelated one
    of the same length (``other``: a PRBS from another seed - each
    aggressor, numbered by *variant*, its own - else the pattern rotated),
    or none (``quiet low`` / ``quiet high``)."""
    if pattern.channels is not None and data in pattern.channels:
        return pattern.channels[data]
    b = pattern.bits
    if data == "quiet low":
        return np.zeros_like(b)
    if data == "quiet high":
        return np.ones_like(b)
    if data == "other":
        if pattern.kind == "prbs":
            seed = _OTHER_SEEDS[variant % len(_OTHER_SEEDS)] + 7 * (variant // len(_OTHER_SEEDS))
            mask = (1 << pattern.order) - 1
            alt = prbs_bits(pattern.order, len(b), seed=(seed & mask) or 1).astype(np.int8)
            if not np.array_equal(alt, b):
                return alt
        return np.roll(b, max(1, (variant + 1) * len(b) // (variant + 3)))
    return b


def last_high(pattern: Pattern, data: str, polarity: int, variant: int = 0) -> bool:
    """Whether a driver ends the pattern (so starts the Accurate run) high."""
    bit = bool(bits_for(pattern, data, variant)[-1])
    return bit if polarity > 0 else not bit


def nrz(bits: np.ndarray, spu: int) -> np.ndarray:
    """An IBIS-AMI stimulus: each bit as +/-0.5 for its UI (spu samples)."""
    return np.repeat(np.asarray(bits, float) - 0.5, spu)


#: edge(rising, dt (array, s from the transition), start (channels,)) -> (channels, len(dt))
EdgeFn = Callable[[bool, np.ndarray, np.ndarray], np.ndarray]


def edge_train(bits: np.ndarray, ui: float, dt: float, n: int, edge: EdgeFn,
               state: Callable[[bool], np.ndarray], *, delay_s: float = 0.0,
               invert: bool = False, periodic: bool = True) -> np.ndarray:
    """Sample (channels, n) of the waveform the bits drive (see the module
    docstring). *periodic*: one period of the steady state (run over two
    periods, the second kept); otherwise it starts at rest in the state of
    the last bit."""
    b = np.asarray(bits, dtype=np.int8)
    if invert:
        b = 1 - b
    reps = 2 if periodic else 1
    seq = np.tile(b, reps)
    total = n * reps
    t = np.arange(total) * dt
    prev = int(b[-1])
    init = np.asarray(state(bool(prev)), dtype=float)
    out = np.repeat(init[:, None], total, axis=1)
    trans: list[tuple[float, bool]] = []
    for k, bit in enumerate(seq):
        if int(bit) != prev:
            trans.append((k * ui + delay_s, bool(bit)))
            prev = int(bit)
    for j, (tk, rising) in enumerate(trans):
        t_next = trans[j + 1][0] if j + 1 < len(trans) else math.inf
        i0 = int(math.ceil(tk / dt - 1e-9))
        i1 = total if t_next == math.inf else min(total, int(math.ceil(t_next / dt - 1e-9)))
        if i0 >= total:
            break
        if i1 <= i0:
            continue
        start = out[:, i0 - 1] if i0 > 0 else init
        out[:, i0:i1] = edge(rising, t[i0:i1] - tk, start)
    return out[:, total - n:]


def ramp_edge(v_low: float, v_high: float, rise_s: float, fall_s: float) -> EdgeFn:
    """A linear edge at the 10-90 % times given, from wherever the last edge
    left off."""
    s_r = (v_high - v_low) / max(rise_s / 0.8, 1e-15)
    s_f = (v_high - v_low) / max(fall_s / 0.8, 1e-15)

    def edge(rising: bool, dts: np.ndarray, start: np.ndarray) -> np.ndarray:
        v0 = float(start[0])
        v = np.minimum(v0 + s_r * dts, v_high) if rising else np.maximum(v0 - s_f * dts, v_low)
        return v[None, :]
    return edge


def ramp_state(v_low: float, v_high: float) -> Callable[[bool], np.ndarray]:
    return lambda high: np.array([v_high if high else v_low])


#: Samples on the fastest edge for coupled lines, where they fit. Far-end
#: crosstalk is the edge's slope, so its corners need them: against ngspice it
#: is 3.9 % off with 12 samples on the edge and 0.8 % with 48.
CROSSTALK_PER_EDGE = 48


def time_step(pattern: Pattern, edge_s: float, *, per_edge: int = 12,
              max_samples: int = 1 << 17, crosstalk: bool = False) -> tuple[float, int, list[str]]:
    """``(dt, samples per UI, notes)``: about *per_edge* samples on the
    fastest edge, a whole number per UI, the pattern within *max_samples*.
    With *crosstalk* up to CROSSTALK_PER_EDGE on the edge, as far as
    *max_samples* allows."""
    notes: list[str] = []
    if crosstalk:
        fits = max_samples // len(pattern.bits) * edge_s / pattern.ui_s
        per_edge = max(per_edge, min(CROSSTALK_PER_EDGE, int(fits)))
    target = max(edge_s / per_edge, 0.2e-12)
    spu = max(8, int(math.ceil(pattern.ui_s / target)))
    if spu * len(pattern.bits) > max_samples:
        spu_cap = max(8, max_samples // len(pattern.bits))
        if spu_cap < spu:
            notes.append(f"time step limited to {pattern.ui_s / spu_cap * 1e12:.2g} ps "
                         f"({spu_cap} per UI) by the pattern length; shorten the pattern "
                         "for finer edges")
            spu = spu_cap
    return pattern.ui_s / spu, spu, notes
