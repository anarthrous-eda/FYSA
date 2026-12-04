from __future__ import annotations

import numpy as np
import pytest

from fysa.sim.eye import (
    apply_frequency_response,
    ctle_response,
    eye_diagram,
    eye_metrics,
    ffe,
    peak_distortion,
    prbs,
    pulse_from_step,
    waveform_from_pulse,
)

SPU = 32


def rc_pulse(tau_ui: float, n_ui: int = 40) -> np.ndarray:
    n = np.arange(n_ui * SPU)
    step = 1.0 - np.exp(-n / (tau_ui * SPU))
    return pulse_from_step(step, SPU)


def test_prbs7_period_and_balance() -> None:
    p = prbs(7)
    assert len(p) == 127 and p.dtype == np.int8
    assert int(p.sum()) == 64
    long = prbs(7, n_bits=254)
    assert np.array_equal(long[:127], long[127:])
    # Maximal length: no shift below 127 reproduces the sequence.
    for s in range(1, 127):
        assert not np.array_equal(long[s:s + 127], long[:127])


@pytest.mark.parametrize("order", [9, 11, 15])
def test_prbs_balance_other_orders(order: int) -> None:
    p = prbs(order)
    assert len(p) == 2**order - 1
    assert int(p.sum()) == 2 ** (order - 1)


def test_prbs_big_order_capped() -> None:
    assert len(prbs(31)) == 1 << 16
    assert len(prbs(23, n_bits=1000)) == 1000


def test_waveform_matches_brute_force() -> None:
    rng = np.random.default_rng(3)
    pulse = rng.normal(size=5 * SPU)
    bits = np.array([1, 0, 0, 1, 1, 0, 1])
    wave = waveform_from_pulse(pulse, bits, SPU, v_high=0.8, v_low=-0.3)
    ref = np.zeros(len(bits) * SPU + len(pulse))
    for k, b in enumerate(bits):
        ref[k * SPU:k * SPU + len(pulse)] += (0.8 if b else -0.3) * pulse
    np.testing.assert_allclose(wave, ref[:len(wave)], atol=1e-12)


def test_ideal_channel_eye() -> None:
    bits = prbs(7)
    wave = waveform_from_pulse(np.ones(SPU), bits, SPU, v_high=1.0, v_low=-0.2)
    m = eye_metrics(wave, SPU)
    assert m.height_v == pytest.approx(1.2, abs=1e-9)
    assert m.width_ui == pytest.approx(1.0, abs=1e-6)
    assert m.level_one == pytest.approx(1.0) and m.level_zero == pytest.approx(-0.2)
    mb = eye_metrics(wave, SPU, bits=bits)
    assert mb.height_v == pytest.approx(1.2, abs=1e-9)
    eye = eye_diagram(wave, SPU)
    assert eye.counts.shape == (len(eye.v_edges) - 1, 2 * SPU)
    assert eye.counts.sum() == eye.n_traces_total * 2 * SPU
    assert eye.traces.shape[1] == 2 * SPU


def test_rc_channel_pda_bounds_simulation() -> None:
    pulse = rc_pulse(0.7)
    bits = prbs(7, n_bits=127 * 3)
    wave = waveform_from_pulse(pulse, bits, SPU)
    sim = eye_metrics(wave, SPU, bits=bits)
    pda = peak_distortion(pulse, SPU, v_high=1.0, v_low=0.0)
    assert 0.0 < sim.height_v < 1.0
    assert pda.height_v <= sim.height_v + 1e-9
    assert pda.height_v > 0.0
    assert pda.worst_one - pda.worst_zero == pytest.approx(pda.height_v)


def test_ffe_opens_closed_eye() -> None:
    tau = 2.0
    pulse = rc_pulse(tau)
    bits = prbs(7, n_bits=127 * 3)
    closed = eye_metrics(waveform_from_pulse(pulse, bits, SPU), SPU, bits=bits)
    assert closed.height_v < 0.0
    k = np.exp(-1.0 / tau)
    eq = ffe(pulse, [1.0, -k], SPU, main=0)
    opened = eye_metrics(waveform_from_pulse(eq, bits, SPU), SPU, bits=bits)
    assert opened.height_v > 0.1
    assert peak_distortion(eq, SPU).height_v > 0.1


def test_ffe_alignment_and_normalisation() -> None:
    x = np.zeros(4 * SPU)
    x[SPU] = 1.0
    y = ffe(x, [-0.1, 0.8, -0.1], SPU)
    assert len(y) == len(x) + SPU
    assert y[SPU] == pytest.approx(0.8)
    assert y[0] == pytest.approx(-0.1) and y[2 * SPU] == pytest.approx(-0.1)


def test_ctle_dc_and_peaking() -> None:
    fz, fp1, fp2, dc = 1e9, 5e9, 10e9, -6.0
    assert ctle_response(np.array([0.0]), dc, fz, fp1, fp2)[0] == pytest.approx(
        10 ** (dc / 20))
    f = np.logspace(7, 12, 2001)
    mag = np.abs(ctle_response(f, dc, fz, fp1, fp2))
    f_pk = f[np.argmax(mag)]
    assert fz < f_pk < fp2
    assert mag.max() > 10 ** (dc / 20)


def test_apply_frequency_response() -> None:
    dt = 1e-12
    n = np.arange(2000)
    step = (n >= 10).astype(float)
    same = apply_frequency_response(step, dt, lambda f: np.ones_like(f, dtype=complex))
    np.testing.assert_allclose(same, step, atol=1e-12)
    out = apply_frequency_response(step, dt, lambda f: ctle_response(f, -6.0, 1e9, 5e9, 10e9))
    assert out[-1] == pytest.approx(10 ** (-6 / 20), rel=5e-3)
    # Small pre-response from the CTLE's 1/f tail truncated at Nyquist.
    assert abs(out[0]) < 5e-3
