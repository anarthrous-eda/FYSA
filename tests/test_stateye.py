"""The statistical eye against closed forms, peak distortion and a long
bit-by-bit run (docs/validation.md, "Statistical eye, jitter and DFE")."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fysa.sim.eye import peak_distortion, prbs, pulse_from_step, waveform_from_pulse
from fysa.sim.jitter import (
    JitterSpec,
    dual_dirac_eye_closure,
    q_of_ber,
    tail_of_q,
    total_jitter,
)
from fysa.sim.stateye import isi_density, statistical_eye

SPU = 32


def flat_pulse(spu: int = SPU, amp: float = 1.0, n_ui: int = 8) -> np.ndarray:
    """An ISI-free channel: the pulse is one flat UI."""
    p = np.zeros(n_ui * spu)
    p[2 * spu:3 * spu] = amp
    return p


def cursor_pulse(cursors: dict[int, float], spu: int = SPU, n_ui: int = 12,
                 main_ui: int = 3) -> np.ndarray:
    """A pulse that is flat over each UI, with the given value in the UI
    *k* after the main one (``cursors[0]`` is the main cursor)."""
    p = np.zeros(n_ui * spu)
    for k, c in cursors.items():
        p[(main_ui + k) * spu:(main_ui + k + 1) * spu] = c
    return p


def rc_pulse(tau_ui: float, spu: int = SPU, n_ui: int = 40) -> np.ndarray:
    n = np.arange(n_ui * spu)
    return pulse_from_step(1.0 - np.exp(-n / (tau_ui * spu)), spu)


# --- closed forms ------------------------------------------------------------------

@pytest.mark.parametrize("sigma", [0.07, 0.08, 0.1, 0.15])
def test_isi_free_channel_in_gaussian_noise(sigma: float) -> None:
    """Levels +/- A in noise sigma: BER = Qf(A / sigma) = 1/2 erfc(A / (sigma
    sqrt 2)) at the mid threshold, and 1/2 Qf((A - v) / sigma) + 1/2 Qf((A +
    v) / sigma) at a threshold v."""
    amp = 0.5                                   # level 0.5 times a pulse of 1
    eye = statistical_eye(flat_pulse(), SPU, noise_rms_v=sigma)
    v, ber = eye.bathtub_voltage()
    mid = len(v) // 2
    assert v[mid] == 0.0
    assert ber[mid] == pytest.approx(float(tail_of_q(amp / sigma)), rel=0.01)
    inside = np.abs(v) < 0.45
    want = 0.5 * tail_of_q((amp - v) / sigma) + 0.5 * tail_of_q((amp + v) / sigma)
    assert np.allclose(ber[inside], want[inside], rtol=0.02)


def test_eye_height_at_ber_in_gaussian_noise() -> None:
    """The contour sits where 1/2 Qf((A - v) / sigma) = BER: v = A -
    sigma Q(2 BER), so the height is 2 (A - sigma Q(2 BER))."""
    sigma = 0.03
    for ber in (1e-6, 1e-12, 1e-15):
        eye = statistical_eye(flat_pulse(), SPU, noise_rms_v=sigma, target_ber=ber)
        assert eye.height_v == pytest.approx(2 * (0.5 - sigma * q_of_ber(2 * ber)), abs=2e-3)
    # Too much noise for the BER: closed.
    shut = statistical_eye(flat_pulse(), SPU, noise_rms_v=0.1)
    assert shut.height_v == 0.0 and shut.width_ui == 0.0 and not shut.contour.is_open


def test_two_tap_channel_has_the_known_discrete_density() -> None:
    """Main cursor 1, one post-cursor 0.25, levels +/- 0.5: a one is 0.5 (1
    + 0.25) or 0.5 (1 - 0.25), half the time each."""
    p = cursor_pulse({0: 1.0, 1: 0.25})
    v, m = isi_density(p, SPU, 3 * SPU + SPU // 2)
    dv = v[1] - v[0]
    assert m.sum() == pytest.approx(1.0, abs=1e-12)
    for centre in (0.375, 0.625):
        assert m[np.abs(v - centre) <= dv].sum() == pytest.approx(0.5, abs=1e-12)
    assert float((v * m).sum()) == pytest.approx(0.5, abs=1e-12)
    # So with the threshold at 0.4 a one is wrong half the time and a zero
    # never: BER 1/4; at 0.7 every one is wrong: BER 1/2.
    eye = statistical_eye(p, SPU)
    tv, ber = eye.bathtub_voltage()
    assert ber[np.argmin(np.abs(tv - 0.5))] == pytest.approx(0.25, abs=1e-6)
    assert ber[np.argmin(np.abs(tv - 0.7))] == pytest.approx(0.5, abs=1e-6)
    assert ber[np.argmin(np.abs(tv - 0.2))] == 0.0


def test_three_cursors_give_four_equal_masses() -> None:
    p = cursor_pulse({-1: 0.1, 0: 1.0, 1: 0.25})
    v, m = isi_density(p, SPU, 3 * SPU + SPU // 2)
    dv = v[1] - v[0]
    for centre in (0.5 * (1 + a * 0.25 + b * 0.1) for a in (-1, 1) for b in (-1, 1)):
        assert m[np.abs(v - centre) <= 2 * dv].sum() == pytest.approx(0.25, abs=1e-12)
    # Variance of the sum of independent +/- terms: level^2 (0.25^2 + 0.1^2).
    var = float((v * v * m).sum()) - 0.25
    assert var == pytest.approx(0.25 * (0.25 ** 2 + 0.1 ** 2), rel=0.01)


def test_low_ber_contour_is_the_peak_distortion_eye() -> None:
    """Twelve cursors: the worst pattern has probability 2^-11, so any BER
    under 2^-13 leaves only the peak-distortion eye; a BER above the worst
    patterns' leaves a taller one."""
    rng = np.random.default_rng(7)
    cursors = {k: float(c) for k, c in zip(range(-3, 9), rng.uniform(-0.06, 0.06, 12),
                                           strict=True)}
    cursors[0] = 1.0
    p = cursor_pulse(cursors, n_ui=16, main_ui=4)
    pda = peak_distortion(p, SPU, v_high=0.5, v_low=-0.5)
    eye = statistical_eye(p, SPU, target_ber=1e-9)
    dv = eye.v[1] - eye.v[0]
    assert eye.height_v == pytest.approx(pda.height_v, abs=2 * dv)
    assert eye.contour_at(1e-15).height_v == pytest.approx(pda.height_v, abs=2 * dv)
    assert eye.contour_at(0.05).height_v > pda.height_v + 0.02


def test_low_ber_contour_of_a_lossy_channel_approaches_peak_distortion() -> None:
    p = rc_pulse(0.6)
    pda = peak_distortion(p, SPU, v_high=0.5, v_low=-0.5)
    eye = statistical_eye(p, SPU, target_ber=1e-15)
    dv = eye.v[1] - eye.v[0]
    assert eye.height_v == pytest.approx(pda.height_v, abs=3 * dv)
    assert eye.sample_indices[np.argmin(np.abs(eye.t_ui - eye.contour.t_height_ui))] \
        == pda.best_phase
    # And the eye only grows as the BER is relaxed.
    # (An RC pulse's cursors fall off so fast that the patterns bunch within
    # a bin or two until the first post-cursor's sign is given up, at 1/4.)
    heights = [eye.contour_at(b).height_v for b in (1e-15, 1e-9, 1e-6, 1e-3, 1e-2, 0.3)]
    assert all(b >= a - 1e-9 for a, b in zip(heights, heights[1:], strict=False))
    assert heights[-1] > heights[0]


# --- against a long bit-by-bit run ---------------------------------------------------

def test_agrees_with_a_long_bit_by_bit_run() -> None:
    """1.2 million PRBS23 bits through an RC channel (time constant 0.8 UI)
    in Gaussian noise: the errors counted at five sampling phases against
    the BER the statistical eye gives there, 1e-2 down to 6e-5."""
    spu, sigma, n_bits = 16, 0.05, 1_200_000
    p = rc_pulse(0.8, spu, 30)
    eye = statistical_eye(p, spu, noise_rms_v=sigma)
    _t, bath = eye.bathtub_time()
    bits = prbs(23, n_bits=n_bits)
    a = np.where(bits != 0, 0.5, -0.5)
    # The samples one per UI are the superposition of the cursors: check
    # that against the waveform itself on the first bits.
    centre = int(eye.sample_indices[np.argmin(np.abs(eye.t_ui))])
    c = p[centre % spu::spu]
    k0 = centre // spu
    x0 = np.convolve(a, c)[k0:k0 + n_bits]
    wave = waveform_from_pulse(p, bits[:4000], spu, v_high=0.5, v_low=-0.5)
    assert np.allclose(wave[centre::spu][200:3900], x0[200:3900], atol=1e-9)
    rng = np.random.default_rng(1)
    checked = 0
    for off in (-4, -2, 2, 3):
        idx = centre + off
        row = int(np.nonzero(eye.sample_indices == idx)[0][0])
        c = p[idx % spu::spu]
        x = np.convolve(a, c)[idx // spu: idx // spu + n_bits] + rng.normal(0.0, sigma, n_bits)
        errors = int(np.count_nonzero((x > 0) != (bits != 0)))
        want = float(bath[row]) * n_bits
        assert want > 50                       # the run can resolve it
        assert abs(errors - want) < 4 * np.sqrt(want) + 0.05 * want, (off, errors, want)
        checked += 1
    assert checked == 4
    # And against a threshold off the middle, at the centre phase.
    v, bv = eye.bathtub_voltage()
    c = p[centre % spu::spu]
    x = x0 + rng.normal(0.0, sigma, n_bits)
    for thr in (-0.12, 0.1, 0.14):
        j = int(np.argmin(np.abs(v - thr)))
        errors = int(np.count_nonzero((x > v[j]) != (bits != 0)))
        want = float(bv[j]) * n_bits
        assert want > 50
        assert abs(errors - want) < 4 * np.sqrt(want) + 0.05 * want, (thr, errors, want)


# --- jitter ----------------------------------------------------------------------------

def test_dual_dirac_jitter_closes_the_eye_by_the_models_amount() -> None:
    """An ISI-free channel with RJ and dual-Dirac DJ: a sampler in the
    neighbouring bit is wrong half the time, so the bathtub is the model's
    BER(x) and the eye closes by DJ + 2 Q(4 BER) RJ, which TJ = DJ + 2 Q(BER)
    RJ bounds. The fit gives the RJ and DJ back."""
    spu, rj, dj = 128, 0.02, 0.2
    eye = statistical_eye(flat_pulse(spu), spu, jitter=JitterSpec(rj, dj),
                          max_phases_per_ui=spu)
    literal = dual_dirac_eye_closure(rj, dj, 1e-12)
    tj = total_jitter(rj, dj, 1e-12)
    # The sampled flat pulse is spu - 1 sample intervals wide, with a
    # sample's ramp either side.
    assert 1.0 - eye.width_ui == pytest.approx(literal, abs=1.5 / spu)
    assert 1.0 - eye.width_ui < tj + 1.5 / spu
    budget = eye.jitter_budget()
    assert budget.fitted
    assert budget.rj_rms_ui == pytest.approx(rj, rel=0.05)
    assert budget.dj_pp_ui == pytest.approx(dj, abs=1.5 / spu)
    assert budget.tj_ui == pytest.approx(tj, abs=2.0 / spu)
    assert budget.eye_closure_ui == pytest.approx(1.0 - eye.width_ui)
    assert budget.inputs == JitterSpec(rj, dj)


def test_sinusoidal_jitter_closes_the_eye_by_its_peak_to_peak() -> None:
    spu, sj = 128, 0.3
    eye = statistical_eye(flat_pulse(spu), spu, jitter=JitterSpec(sj_pp_ui=sj),
                          max_phases_per_ui=spu)
    assert 1.0 - eye.width_ui == pytest.approx(sj, abs=2.0 / spu)
    assert not eye.jitter_budget().fitted


def test_jitter_narrows_a_lossy_eye_and_noise_lowers_it() -> None:
    p = rc_pulse(0.5)
    clean = statistical_eye(p, SPU)
    jittery = statistical_eye(p, SPU, jitter=JitterSpec(0.02, 0.1))
    noisy = statistical_eye(p, SPU, noise_rms_v=0.01)
    assert jittery.width_ui < clean.width_ui - 0.1
    assert noisy.height_v < clean.height_v - 2 * 0.01 * 6
    assert noisy.width_ui <= clean.width_ui + 1e-9


# --- crosstalk -------------------------------------------------------------------------

def test_synchronous_aggressor_adds_its_cursors() -> None:
    """A flat aggressor pulse of 0.2: the signal is 0.5 +/- 0.1, so the eye
    is 2 (0.5 - 0.1) high and the density has two equal masses."""
    victim = flat_pulse()
    agg = flat_pulse(amp=0.2)
    eye = statistical_eye(victim, SPU, aggressors=[agg])
    dv = eye.v[1] - eye.v[0]
    assert eye.height_v == pytest.approx(0.8, abs=2 * dv)
    assert eye.n_aggressors == 1
    v, ber = eye.bathtub_voltage()
    assert ber[np.argmin(np.abs(v - 0.5))] == pytest.approx(0.25, abs=1e-6)
    # Two aggressors: 0.5 +/- 0.1 +/- 0.05.
    two = statistical_eye(victim, SPU, aggressors=[agg, flat_pulse(amp=0.1)])
    assert two.height_v == pytest.approx(0.7, abs=2 * dv)


def test_asynchronous_aggressor_is_averaged_over_its_phase() -> None:
    """An aggressor pulse that is 0.2 for half a UI and 0 for the rest adds
    +/- 0.1 at half of the phases and nothing at the others. With a fixed
    phase the victim sees one or the other; with no fixed phase it sees the
    mixture: masses 1/4, 1/2, 1/4 at 0.4, 0.5, 0.6."""
    victim = flat_pulse()
    agg = np.zeros(8 * SPU)
    agg[2 * SPU:2 * SPU + SPU // 2] = 0.2
    eye = statistical_eye(victim, SPU, aggressors=[agg], aggressors_synchronous=False)
    dv = eye.v[1] - eye.v[0]
    assert eye.height_v == pytest.approx(0.8, abs=2 * dv)
    v, ber = eye.bathtub_voltage()
    # Threshold between 0.4 and 0.5: a one is under it a quarter of the time.
    assert ber[np.argmin(np.abs(v - 0.45))] == pytest.approx(0.125, abs=1e-6)
    assert ber[np.argmin(np.abs(v - 0.55))] == pytest.approx(0.375, abs=1e-6)


# --- the contour as data -----------------------------------------------------------------

def test_contour_is_a_plain_structure() -> None:
    eye = statistical_eye(rc_pulse(0.5), SPU, noise_rms_v=0.005, jitter=JitterSpec(0.01, 0.05))
    c = eye.contour
    assert c.ber == 1e-12 and c.is_open
    assert c.t_ui[0] == -0.5 and c.t_ui[-1] == 0.5 and c.t_ui[len(c.t_ui) // 2] == 0.0
    assert np.allclose(np.diff(c.t_ui), c.t_ui[1] - c.t_ui[0])
    assert c.upper_v.shape == c.lower_v.shape == c.t_ui.shape
    open_ = np.isfinite(c.upper_v)
    assert open_.any() and not open_.all()            # closed towards the crossings
    assert np.array_equal(open_, np.isfinite(c.lower_v))
    assert np.all(c.upper_v[open_] > c.lower_v[open_])
    assert c.left_ui < 0 < c.right_ui
    assert c.width_ui == pytest.approx(c.right_ui - c.left_ui)
    assert (c.left_ui + c.right_ui) / 2 == pytest.approx(0.0, abs=1e-9)
    assert 0 < c.centre_height_v <= c.height_v
    # Contours nest: a lower BER lies inside a higher one.
    tight, loose = eye.contour_at(1e-15), eye.contour_at(1e-6)
    assert tight.height_v < c.height_v < loose.height_v
    assert tight.width_ui < c.width_ui < loose.width_ui
    both = np.isfinite(tight.upper_v)
    assert np.all(loose.upper_v[both] >= tight.upper_v[both])
    doc = json.loads(json.dumps(eye.to_dict()))
    assert doc["contour"]["upper_v"].count(None) == int((~open_).sum())
    assert doc["eye_height_v"] == c.height_v and doc["eye_width_ui"] == c.width_ui
    assert len(doc["bathtub_time"]["t_ui"]) == len(doc["bathtub_time"]["ber"])
    assert max(abs(t) for t in doc["bathtub_time"]["t_ui"]) <= 0.5 + 1e-9
    assert set(doc["jitter"]) >= {"rj_rms_ui", "dj_pp_ui", "tj_ui", "eye_closure_ui"}


def test_bad_arguments() -> None:
    with pytest.raises(ValueError):
        statistical_eye(np.zeros(0), SPU)
    with pytest.raises(ValueError):
        statistical_eye(flat_pulse(), SPU, target_ber=0.7)
