"""The receive DFE on known pulses (docs/validation.md, "Statistical eye,
jitter and DFE")."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.sim.dfe import DfeSpec, adapt_dfe, dfe_pulse, dfe_waveform, sampling_index
from fysa.sim.eye import ffe, peak_distortion, prbs, pulse_from_step, waveform_from_pulse
from fysa.sim.stateye import statistical_eye

from .test_stateye import cursor_pulse, rc_pulse

SPU = 32
CURSORS = {-1: 0.05, 0: 1.0, 1: 0.3, 2: -0.2, 3: 0.1, 4: 0.04}
MAIN = 3 * SPU + (SPU - 1) // 2    # the middle of cursor_pulse's main UI


def at_cursors(p: np.ndarray, index: int = MAIN) -> dict[int, float]:
    return {k: float(p[index + k * SPU]) for k in CURSORS}


def test_dfe_cancels_exactly_the_cursors_it_has_taps_for() -> None:
    p = cursor_pulse(CURSORS)
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=2))
    assert d.sample_index == MAIN and d.main == 1.0
    assert d.positions == (1, 2)
    assert list(d.taps) == [0.3, -0.2]
    assert d.limited == (False, False)
    assert list(d.residual) == [0.0, 0.0]
    assert at_cursors(d.pulse) == {-1: 0.05, 0: 1.0, 1: 0.0, 2: 0.0, 3: 0.1, 4: 0.04}
    # Peak distortion sees exactly the cancelled cursors go: the eye is the
    # main cursor less the remaining |cursors|.
    before = peak_distortion(p, SPU, v_high=0.5, v_low=-0.5).height_v
    after = peak_distortion(d.pulse, SPU, v_high=0.5, v_low=-0.5).height_v
    assert before == pytest.approx(1 - 0.05 - 0.3 - 0.2 - 0.1 - 0.04)
    assert after == pytest.approx(1 - 0.05 - 0.1 - 0.04)
    # So does the statistical eye, which with a DFE takes its decisions as right.
    eye = statistical_eye(d.pulse, SPU, sample_index=d.sample_index)
    assert eye.height_v == pytest.approx(after, abs=2 * (eye.v[1] - eye.v[0]))


def test_no_taps_changes_nothing() -> None:
    p = cursor_pulse(CURSORS)
    d = adapt_dfe(p, SPU, DfeSpec())
    assert d.positions == () and np.array_equal(d.pulse, p)
    assert not DfeSpec().active and DfeSpec(n_floating=1).active


def test_tap_limits() -> None:
    p = cursor_pulse(CURSORS)
    # One limit for every tap, as a share of the main cursor.
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=3, tap_limit=0.25))
    assert list(d.taps) == [0.25, -0.2, 0.1]
    assert d.limited == (True, False, False)
    assert d.residual == pytest.approx([0.05, 0.0, 0.0])
    assert at_cursors(d.pulse)[1] == pytest.approx(0.05)
    # One limit per tap; the last one holds for the taps after it.
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=3, tap_limit=[0.5, 0.15]))
    assert list(d.taps) == [0.3, -0.15, 0.1]
    assert d.limited == (False, True, False)
    # A limit in volts of feedback: a tap d feeds back d * level.
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=2, tap_limit_v=0.1, level=0.5))
    assert list(d.taps) == [0.2, -0.2] and d.limited == (True, False)
    assert d.to_dict()["taps_of_main"] == [0.2, -0.2]


def test_floating_taps_go_to_the_largest_cursors_left() -> None:
    cursors = {0: 1.0, 1: 0.3, 2: 0.02, 3: 0.01, 7: -0.15, 9: 0.08}
    p = cursor_pulse(cursors, n_ui=20)
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=1, n_floating=2), sample_index=MAIN)
    assert d.positions == (1, 7, 9)
    assert list(d.taps) == [0.3, -0.15, 0.08]
    # A span that stops short of cursor 9 takes the next largest within it.
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=1, n_floating=2, floating_span_ui=8), sample_index=MAIN)
    assert d.positions == (1, 2, 7)


def test_feedback_is_held_for_the_unit_interval_around_the_sample() -> None:
    p = np.linspace(0.0, 1.0, 6 * SPU)
    out = dfe_pulse(p, SPU, [1], [0.5], 2 * SPU)
    changed = np.nonzero(out != p)[0]
    assert changed[0] == 3 * SPU - SPU // 2 and len(changed) == SPU
    assert np.allclose((p - out)[changed], 0.5)


def test_sampling_index_is_the_middle_of_a_flat_top_and_the_peak_of_a_lossy_pulse() -> None:
    assert sampling_index(cursor_pulse({0: 1.0}), SPU) == 3 * SPU + (SPU - 1) // 2
    p = rc_pulse(0.6)
    assert sampling_index(p, SPU) == peak_distortion(p, SPU).best_phase
    with pytest.raises(ValueError):
        sampling_index(np.zeros(0), SPU)


def test_bit_by_bit_with_right_decisions_is_the_equalised_pulse() -> None:
    """Feeding back the true bits is exactly the superposition of the
    equalised pulse; the DFE's own decisions are the same when it makes no
    error."""
    p = rc_pulse(0.9)
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=3))
    bits = prbs(9)
    wave = waveform_from_pulse(p, bits, SPU, v_high=0.5, v_low=-0.5)
    ideal, dec = dfe_waveform(wave, d, v_high=0.5, v_low=-0.5, bits=bits)
    want = waveform_from_pulse(d.pulse, bits, SPU, v_high=0.5, v_low=-0.5)
    start = d.sample_index + 3 * SPU          # the boxes of the first symbols are whole
    assert np.allclose(ideal[start:], want[start:], atol=1e-9)
    own, dec = dfe_waveform(wave, d, v_high=0.5, v_low=-0.5)
    n = len(dec)
    assert n == len(bits) - d.sample_index // SPU
    assert np.array_equal(dec[8:], bits[8:n])
    # (The last part-UI has no sample to decide on and is left as it was.)
    assert np.allclose(own[start + 8 * SPU:-SPU], want[start + 8 * SPU:-SPU], atol=1e-9)
    # The DFE opened the eye: the samples are further from the threshold.
    k = np.arange(8, n)
    assert np.abs(own[k * SPU + d.sample_index]).min() \
        > np.abs(wave[k * SPU + d.sample_index]).min() + 0.05


def test_a_wrong_decision_is_fed_back() -> None:
    """Main cursor 1, post-cursor 0.9: without the DFE's help the eye is
    nearly shut. One sample pushed over the threshold gives one wrong
    decision, whose feedback (the wrong sign of 0.9) makes more."""
    p = cursor_pulse({0: 1.0, 1: 0.9})
    d = adapt_dfe(p, SPU, DfeSpec(n_taps=1))
    assert list(d.taps) == [0.9]
    bits = prbs(7, n_bits=400)
    wave = waveform_from_pulse(p, bits, SPU, v_high=0.5, v_low=-0.5)
    _w, clean = dfe_waveform(wave, d, v_high=0.5, v_low=-0.5)
    n = len(clean)
    assert np.array_equal(clean[2:], bits[2:n])
    hit = wave.copy()
    # A bit followed by three that each differ from the one before.
    k = next(i for i in range(100, 300) if bits[i] != bits[i + 1] != bits[i + 2] != bits[i + 3])
    hit[k * SPU + d.sample_index] += -2.0 if bits[k] else 2.0
    _w, dec = dfe_waveform(hit, d, v_high=0.5, v_low=-0.5)
    wrong = np.nonzero(dec[2:] != bits[2:n])[0] + 2
    assert list(wrong[:4]) == [k, k + 1, k + 2, k + 3] and wrong.max() < k + 40
    # An ideal DFE (true bits fed back) has only the one error it was given.
    _w, ideal = dfe_waveform(hit, d, v_high=0.5, v_low=-0.5, bits=bits)
    assert list(np.nonzero(ideal != bits[:len(ideal)])[0]) == [k]


def test_dfe_after_ffe_takes_what_the_ffe_left() -> None:
    """The DFE is set on the pulse it is given, so after a transmit FFE its
    taps are the post-cursors of the pre-equalised pulse, and smaller."""
    n = np.arange(40 * SPU)
    p = pulse_from_step(1.0 - np.exp(-n / (1.2 * SPU)), SPU)
    alone = adapt_dfe(p, SPU, DfeSpec(n_taps=2))
    pre = ffe(p, [0.75, -0.25], SPU)
    after = adapt_dfe(pre, SPU, DfeSpec(n_taps=2))
    assert abs(after.taps[0] / after.main) < abs(alone.taps[0] / alone.main)
    assert after.taps[0] == pytest.approx(pre[after.sample_index + SPU])
    both = peak_distortion(after.pulse, SPU, v_high=0.5, v_low=-0.5).height_v
    only_ffe = peak_distortion(pre, SPU, v_high=0.5, v_low=-0.5).height_v
    assert both > only_ffe
