"""Receive decision-feedback equaliser (DFE) on a pulse response.

A DFE subtracts from the signal, during each unit interval (UI), what the
symbols already decided are still adding to it: ``d_k`` times the symbol
``k`` UI back, for each of its taps. A tap equal to the pulse response's
post-cursor ``p(t_s + k T)`` (``t_s`` the sampling instant, ``T`` the UI)
cancels that cursor at the sampling instant exactly. The feedback is held
for a whole UI, so with every decision right the equalised signal is the
superposition of an **equalised pulse** ::

    p_dfe(t) = p(t) - sum_k d_k box((t - t_s - k T) / T)

with ``box`` 1 from half a UI before to half a UI after. That is how the
statistical eye (:mod:`fysa.sim.stateye`) and peak-distortion analysis see
the DFE; :func:`dfe_waveform` applies it bit by bit with its own decisions.

Sources: the structure and "the DFE cancels the post-cursors, so its
coefficients are set equal to them" are in Sanders, Resso and D'Ambrosia,
"Channel compliance testing utilizing novel statistical eye methodology",
DesignCon 2004 (read while this was written). A DFE whose coefficients
have a limited range (``b_max``) is how the channel operating margin of
IEEE 802.3 Annex 93A applies its reference DFE, per A. Ran, "Suggested
changes to COM", IEEE P802.3bj, May 2013 (slides 2 and 8, read); the annex
itself was not opened, and no number is taken from either. Giving the limit
as a share of the main cursor, and placing floating taps on the largest
remaining ``|p(t_s + k T)|`` within a span, are FYSA's own choices of form.

What this leaves out: taps are set from the pulse response, not adapted
on data (no LMS, no adaptation noise); the feedback is ideal (instant, a
full UI long, no settling); the sampling instant is fixed by peak
distortion, not by a clock-recovery loop; the equalised pulse and the
statistical eye assume every decision right, so **error propagation** (a
wrong decision feeding back the wrong sign and causing more errors) is in
neither. :func:`dfe_waveform` with its own decisions does propagate errors,
but an eye of a few thousand bits will rarely show one.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class DfeSpec:
    """What the DFE may do. ``n_taps`` fixed taps sit on post-cursors 1 to
    ``n_taps``; ``n_floating`` more go to the largest post-cursors left, up
    to ``floating_span_ui`` UI after the main cursor. ``tap_limit`` is the
    largest magnitude of a tap as a share of the main cursor: one number for
    all, or one per fixed tap in order (floating taps take the last);
    ``None`` or 0 is no limit. ``tap_limit_v`` is the same limit as the
    largest voltage a tap may feed back, for standards that give it so; a tap
    ``d`` feeds back ``d * level``, with ``level`` the magnitude of a symbol's
    level (the waveform is the pulse times plus or minus it: 0.5 for the
    channel's eyes, whose pulse is the response to one full-swing bit)."""
    n_taps: int = 0
    tap_limit: float | Sequence[float] | None = None
    n_floating: int = 0
    floating_span_ui: int = 32
    tap_limit_v: float | Sequence[float] | None = None
    level: float = 0.5

    @property
    def active(self) -> bool:
        return self.n_taps > 0 or self.n_floating > 0

    def limit(self, i: int, main: float) -> float:
        """Largest magnitude of tap number *i* (0-based, fixed taps first)
        in the pulse's units, ``inf`` when unlimited."""
        out = np.inf
        for lim, scale in ((self.tap_limit, abs(main)),
                           (self.tap_limit_v, 1.0 / self.level if self.level > 0 else 0.0)):
            if lim is None:
                continue
            seq = [float(x) for x in lim] if isinstance(lim, (Sequence, np.ndarray)) \
                else [float(lim)]
            if not seq:
                continue
            v = seq[min(i, len(seq) - 1)]
            if v > 0:
                out = min(out, v * scale)
        return out


@dataclass(frozen=True)
class DfeResult:
    """A DFE set on a pulse. ``positions`` are the taps' cursors (UI after
    the main cursor), ``taps`` their values in the pulse's units (the
    feedback is a tap times the decided symbol's level), ``limited`` which
    of them hit their limit and so leave part of their cursor, ``residual``
    what each leaves at the sampling instant, ``sample_index`` the main
    cursor's sample in the pulse and ``main`` its value. ``pulse`` is the
    equalised pulse (module text)."""
    positions: tuple[int, ...]
    taps: np.ndarray
    limited: tuple[bool, ...]
    residual: np.ndarray
    sample_index: int
    main: float
    samples_per_ui: int
    pulse: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))

    def to_dict(self) -> dict:
        return {"positions_ui": list(self.positions), "taps": [float(x) for x in self.taps],
                "taps_of_main": [float(x / self.main) if self.main else 0.0 for x in self.taps],
                "limited": list(self.limited), "main_cursor": self.main}


def _cursor(p: np.ndarray, index: int) -> float:
    return float(p[index]) if 0 <= index < len(p) else 0.0


def dfe_taps(pulse: np.ndarray, samples_per_ui: int, spec: DfeSpec, sample_index: int
             ) -> tuple[tuple[int, ...], np.ndarray, tuple[bool, ...]]:
    """Tap positions, values and whether each hit its limit, for a main
    cursor at *sample_index*: each tap is its post-cursor, held to its
    limit."""
    p = np.asarray(pulse, dtype=float)
    spu = samples_per_ui
    main = _cursor(p, sample_index)
    positions = list(range(1, spec.n_taps + 1))
    if spec.n_floating > 0:
        last = max(spec.floating_span_ui, spec.n_taps)
        rest = sorted(range(spec.n_taps + 1, last + 1),
                      key=lambda k: -abs(_cursor(p, sample_index + k * spu)))
        positions += sorted(rest[: spec.n_floating])
    taps, limited = [], []
    for i, k in enumerate(positions):
        c = _cursor(p, sample_index + k * spu)
        lim = spec.limit(i, main)
        limited.append(abs(c) > lim)
        taps.append(float(np.clip(c, -lim, lim)))
    return tuple(positions), np.asarray(taps, dtype=float), tuple(limited)


def dfe_pulse(pulse: np.ndarray, samples_per_ui: int, positions: Sequence[int],
              taps: Sequence[float] | np.ndarray, sample_index: int) -> np.ndarray:
    """The equalised pulse: each tap taken off for the UI centred on its
    cursor (module text). The box runs from ``samples_per_ui // 2`` samples
    before the cursor for ``samples_per_ui`` samples."""
    out = np.asarray(pulse, dtype=float).copy()
    spu = samples_per_ui
    for k, d in zip(positions, taps, strict=True):
        a = sample_index + k * spu - spu // 2
        out[max(a, 0): max(a + spu, 0)] -= d
    return out


def _isi_free_height(p: np.ndarray, spu: int, index: int) -> float:
    """Main cursor less every other cursor's magnitude at *index*."""
    c = p[index % spu::spu]
    return float(2.0 * p[index] - np.abs(c).sum()) if p[index] > 0 else -np.inf


def sampling_index(pulse: np.ndarray, samples_per_ui: int, spec: DfeSpec | None = None) -> int:
    """The sample of the pulse a receiver should sample at: where the main
    cursor less all the inter-symbol interference the DFE leaves (the
    peak-distortion eye) is largest, searched over the unit interval around
    the pulse's peak. Where a stretch of phases is equally good (a flat-topped
    pulse) its middle is taken."""
    p = np.asarray(pulse, dtype=float)
    spu = samples_per_ui
    if not p.size:
        raise ValueError("empty pulse response")
    peak = int(np.argmax(p))
    lo, hi = max(peak - spu, 0), min(peak + spu, len(p) - 1)
    idx = np.arange(lo, hi + 1)
    h = np.empty(len(idx))
    for j, i in enumerate(idx):
        if spec is not None and spec.active:
            pos, taps, _lim = dfe_taps(p, spu, spec, int(i))
            # Only the sampling instants matter here, where the box is whole.
            c = p[int(i) % spu::spu].copy()
            k0 = int(i) // spu
            for k, d in zip(pos, taps, strict=True):
                if k0 + k < len(c):
                    c[k0 + k] -= d
            h[j] = 2.0 * c[k0] - np.abs(c).sum() if c[k0] > 0 else -np.inf
        else:
            h[j] = _isi_free_height(p, spu, int(i))
    best = int(np.argmax(h))
    if not np.isfinite(h[best]):
        return peak
    tol = 1e-9 * max(abs(h[best]), float(np.abs(p).max()))
    a = b = best
    while a > 0 and h[a - 1] >= h[best] - tol:
        a -= 1
    while b < len(h) - 1 and h[b + 1] >= h[best] - tol:
        b += 1
    return int(idx[(a + b) // 2])


def adapt_dfe(pulse: np.ndarray, samples_per_ui: int, spec: DfeSpec,
              sample_index: int | None = None) -> DfeResult:
    """Set the DFE of *spec* on *pulse*: pick the sampling instant
    (:func:`sampling_index`, unless given), take each tap from its
    post-cursor there, and return the taps with the equalised pulse."""
    p = np.asarray(pulse, dtype=float)
    spu = samples_per_ui
    s = sampling_index(p, spu, spec) if sample_index is None else int(sample_index)
    pos, taps, limited = dfe_taps(p, spu, spec, s)
    resid = np.asarray([_cursor(p, s + k * spu) - d for k, d in zip(pos, taps, strict=True)])
    return DfeResult(positions=pos, taps=taps, limited=limited, residual=resid, sample_index=s,
                     main=_cursor(p, s), samples_per_ui=spu,
                     pulse=dfe_pulse(p, spu, pos, taps, s))


def dfe_waveform(wave: np.ndarray, dfe: DfeResult, *, v_high: float = 1.0, v_low: float = 0.0,
                 bits: Sequence[int] | np.ndarray | None = None
                 ) -> tuple[np.ndarray, np.ndarray]:
    """A waveform through the DFE, bit by bit: ``(equalised, decisions)``.

    *wave* is ``sum_n a_n p(t - n T)`` as :func:`fysa.sim.eye.waveform_from_pulse`
    makes it (symbol *n* starts at sample ``n * samples_per_ui``), so symbol
    *n* is sampled at ``n * samples_per_ui + dfe.sample_index``. For each
    symbol in turn the feedback ``sum_k d_k a'_(n - k)`` (``a'`` the levels
    already decided, 0 V before the first symbol like the waveform itself)
    is taken off for the UI centred on that sample, and the sample is sliced
    at the mid-level to decide ``a'_n``. A wrong decision is fed back like
    any other, so errors propagate as in a real DFE. With *bits* the true
    symbols are fed back instead (an ideal, error-free DFE): the result is
    then exactly the superposition of the equalised pulse, and the decisions
    are what slicing it gives.

    Decisions are 0 / 1 (int8), one per symbol the waveform has a sample for.
    """
    x = np.asarray(wave, dtype=float)
    spu = dfe.samples_per_ui
    start = dfe.sample_index - spu // 2          # where symbol 0's feedback begins
    n_sym = max(0, (len(x) - dfe.sample_index - 1) // spu + 1) if len(x) > dfe.sample_index else 0
    mid = 0.5 * (v_high + v_low)
    taps = [float(d) for d in dfe.taps]
    pos = list(dfe.positions)
    if bits is not None:
        # Every symbol whose feedback reaches the waveform, sampled or not.
        n_fb = min(len(bits), max(0, -(-(len(x) - start) // spu)))
        levels = np.where(np.asarray(bits)[:n_fb] != 0, v_high, v_low)
        fb = np.zeros(n_fb)
        for k, d in zip(pos, taps, strict=True):
            if k < n_fb:
                fb[k:] += d * levels[: n_fb - k]
        n_sym = min(n_sym, n_fb)
        dec = (x[dfe.sample_index::spu][:n_sym] - fb[:n_sym] > mid).astype(np.int8)
    else:
        samples = [float(v) for v in x[dfe.sample_index::spu][:n_sym]]
        levels_l = [0.0] * n_sym
        dec_l = [0] * n_sym
        fb_l = [0.0] * n_sym
        for n in range(n_sym):
            f = 0.0
            for k, d in zip(pos, taps, strict=True):
                if n >= k:
                    f += d * levels_l[n - k]
            fb_l[n] = f
            one = samples[n] - f > mid
            dec_l[n] = 1 if one else 0
            levels_l[n] = v_high if one else v_low
        dec = np.asarray(dec_l, dtype=np.int8)
        fb = np.asarray(fb_l)
    out = x.copy()
    held = np.repeat(fb, spu)
    a, b = max(start, 0), min(start + len(held), len(out))
    if b > a:
        out[a:b] -= held[a - start: b - start]
    return out, dec
