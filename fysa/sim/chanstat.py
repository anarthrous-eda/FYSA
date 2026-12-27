"""A channel's receive equaliser and BER eye, from its pulse response.

This is the glue between a channel run (:mod:`fysa.sim.channel`) and the
models: the receive DFE (:mod:`fysa.sim.dfe`), the statistical eye
(:mod:`fysa.sim.stateye`) and the jitter budget (:mod:`fysa.sim.jitter`).

The order is the signal's: transmit FFE, the channel, the receive CTLE,
then the DFE. The FFE and CTLE are in the pulse response the channel run
hands over; the DFE is set on that pulse (each tap cancels its post-cursor
at the sampling instant) and applied to the bit-by-bit waveform with its
own decisions, and to the pulse for the statistical eye and for peak
distortion.

**Reference equaliser.** A profile may carry the receive equaliser its
standard defines for judging a channel (:class:`fysa.profiles.RxEq`): a
CTLE with a set of DC gains and a DFE. The channel is then run with each
CTLE setting, the DFE set on each, and the setting with the tallest
peak-distortion eye is kept. Choosing by the peak-distortion eye is FYSA's
own rule, not a standard's (standards pick by eye area or by their own
figure of merit); it needs no jitter or noise numbers.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from fysa.sim import eye as eyemod
from fysa.sim.dfe import DfeResult, DfeSpec, adapt_dfe, dfe_waveform, sampling_index
from fysa.sim.jitter import JitterBudget, JitterSpec
from fysa.sim.settings import SimSettings
from fysa.sim.stateye import StatEye, statistical_eye

#: The channel's waveforms are the pulse times plus or minus this.
LEVEL = 0.5


@dataclass
class ChannelStats:
    """What :func:`analyse` adds to a channel: the pulse and waveform after
    the DFE, the DFE, the statistical eye and the jitter budget. ``equaliser``
    says in words what the receiver did; ``reference`` is true when it was
    the profile's reference equaliser; ``ctle_dc_gain_db`` is the reference
    CTLE setting that was kept. ``dfe_errors`` counts the bit-by-bit DFE's
    wrong decisions after start-up."""
    pulse: np.ndarray = field(repr=False)
    wave: np.ndarray = field(repr=False)
    dfe: DfeResult | None = None
    stat_eye: StatEye | None = None
    jitter: JitterBudget | None = None
    equaliser: str = ""
    reference: bool = False
    ctle_dc_gain_db: float | None = None
    dfe_errors: int = 0
    notes: list[str] = field(default_factory=list)


def jitter_spec(s: SimSettings) -> JitterSpec:
    return JitterSpec(rj_rms_ui=max(s.rj_rms_ui, 0.0), dj_pp_ui=max(s.dj_pp_ui, 0.0),
                      sj_pp_ui=max(s.sj_pp_ui, 0.0))


def settings_dfe(s: SimSettings) -> DfeSpec:
    return DfeSpec(n_taps=max(int(s.dfe_taps), 0), tap_limit=s.dfe_tap_limit or None,
                   n_floating=max(int(s.dfe_floating_taps), 0),
                   floating_span_ui=max(int(s.dfe_floating_span_ui), 1), level=LEVEL)


def reference_dfe(rx) -> DfeSpec:
    """The DFE of a profile's reference equaliser (:class:`fysa.profiles.RxEq`)."""
    return DfeSpec(n_taps=rx.dfe_taps, tap_limit=list(rx.dfe_tap_limit) or None,
                   tap_limit_v=list(rx.dfe_tap_limit_v) or None, level=LEVEL)


def reference_ctle(rx, f: np.ndarray, dc_gain_db: float) -> np.ndarray:
    """The reference CTLE at one DC gain: one zero and two poles
    (:func:`fysa.sim.eye.ctle_response`). With no zero given it sits at the
    DC gain times the first pole, which makes the gain 1 well above it
    (``H = wp2 (s + A wp1) / ((s + wp1)(s + wp2))``)."""
    fz = rx.ctle_f_zero_hz or 10.0 ** (dc_gain_db / 20.0) * rx.ctle_f_pole1_hz
    return eyemod.ctle_response(f, dc_gain_db, fz, rx.ctle_f_pole1_hz, rx.ctle_f_pole2_hz)


def _pda_height(pulse: np.ndarray, spu: int, index: int) -> float:
    c = pulse[index % spu::spu]
    return float(2.0 * pulse[index] - np.abs(c).sum()) * LEVEL


def _dfe_words(d: DfeResult) -> str:
    taps = ", ".join(f"{t / d.main:+.3f}" + ("*" if lim else "")
                     for t, lim in zip(d.taps, d.limited, strict=True))
    plain = d.positions == tuple(range(1, len(d.positions) + 1))
    return (f"{len(d.taps)}-tap DFE ({taps} of the main cursor"
            + ("; * at its limit" if any(d.limited) else "")
            + ("" if plain else f"; on cursors {', '.join(map(str, d.positions))}") + ")")


def analyse(build: Callable[[np.ndarray | None], tuple[np.ndarray, np.ndarray]],
            pulse: np.ndarray, wave: np.ndarray, bits: np.ndarray, spu: int, f: np.ndarray,
            s: SimSettings, rx=None) -> ChannelStats:
    """Equalise and measure one channel.

    *pulse* and *wave* are the channel's pulse response and PRBS waveform
    with the settings' FFE and CTLE; ``build(h)`` makes the pair again with
    the CTLE response *h* (over the frequencies *f*) in place of the
    settings' CTLE. *rx* is the profile's reference equaliser, if it has
    one; it then replaces the settings' CTLE and DFE.
    """
    out = ChannelStats(pulse=pulse, wave=wave)
    words: list[str] = []
    if rx is not None:
        out.reference = True
        spec = reference_dfe(rx)
        gains: list[float | None] = list(rx.ctle_dc_gain_db) if rx.has_ctle else [None]
        best = None
        for g in gains:
            h = np.ones(len(f)) if g is None else reference_ctle(rx, f, g)
            p, w = build(h)
            d = adapt_dfe(p, spu, spec) if spec.active else None
            idx = d.sample_index if d is not None else sampling_index(p, spu)
            score = _pda_height(d.pulse if d is not None else p, spu, idx)
            if best is None or score > best[0]:
                best = (score, g, p, w, d)
        assert best is not None
        _score, g, pulse, wave, dfe = best
        out.ctle_dc_gain_db = g
        if g is not None:
            words.append(f"reference CTLE at {g:g} dB DC gain"
                         + (f" (best of {len(gains)} settings)" if len(gains) > 1 else ""))
        target_ber = rx.target_ber
    else:
        spec = settings_dfe(s)
        dfe = adapt_dfe(pulse, spu, spec) if spec.active else None
        if s.ctle_db > 0:
            words.append(f"CTLE {s.ctle_db:g} dB")
        target_ber = s.target_ber
    if dfe is not None:
        out.dfe = dfe
        words.append(_dfe_words(dfe))
        eq_wave, dec = dfe_waveform(wave, dfe, v_high=LEVEL, v_low=-LEVEL)
        skip = dfe.sample_index // spu + 16
        n = min(len(dec), len(bits))
        out.dfe_errors = int(np.count_nonzero(dec[skip:n] != (np.asarray(bits)[skip:n] != 0)))
        if out.dfe_errors:
            out.notes.append(f"The DFE made {out.dfe_errors} wrong decisions in "
                             f"{max(n - skip, 0)} bits and fed them back.")
        if any(dfe.limited):
            out.notes.append("A DFE tap is at its limit: its cursor is only partly cancelled.")
        out.pulse, out.wave = dfe.pulse, eq_wave
    else:
        out.pulse, out.wave = pulse, wave
    out.equaliser = ", ".join(words)
    if s.stat_eye or rx is not None:
        jit = jitter_spec(s)
        try:
            out.stat_eye = statistical_eye(
                out.pulse, spu, level=LEVEL, target_ber=min(max(target_ber, 1e-22), 0.4),
                noise_rms_v=max(s.rx_noise_v, 0.0), jitter=jit,
                sample_index=dfe.sample_index if dfe is not None else None)
            out.jitter = out.stat_eye.jitter_budget()
        except Exception as e:  # noqa: BLE001 - the PRBS eye stands without it
            out.notes.append(f"No statistical eye: {type(e).__name__}: {e}")
    return out
