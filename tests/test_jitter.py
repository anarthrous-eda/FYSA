"""The Q scale, the dual-Dirac model and jitter densities against closed
forms and direct numerical integration (docs/validation.md, "Statistical
eye, jitter and DFE")."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import integrate, optimize, stats

from fysa.sim.jitter import (
    JitterSpec,
    dual_dirac_ber,
    dual_dirac_eye_closure,
    fit_dual_dirac,
    jitter_density,
    q_of_ber,
    sampling_weights,
    tail_of_q,
    total_jitter,
)


def test_q_scale_is_the_gaussian_tail() -> None:
    """Q_BER against scipy's normal distribution (an independent route),
    and the well-known multipliers."""
    for ber in (1e-3, 1e-6, 1e-9, 1e-12, 1e-15):
        assert q_of_ber(ber) == pytest.approx(stats.norm.isf(ber), rel=1e-9)
        assert tail_of_q(q_of_ber(ber)) == pytest.approx(ber, rel=1e-9)
    assert q_of_ber(1e-12) == pytest.approx(7.0345, abs=5e-5)
    assert 2 * q_of_ber(1e-12) == pytest.approx(14.069, abs=5e-4)
    assert q_of_ber(1e-15) == pytest.approx(7.9413, abs=5e-5)


def test_total_jitter_formula() -> None:
    assert total_jitter(0.01, 0.2, 1e-12) == pytest.approx(0.2 + 14.069 * 0.01, abs=1e-5)
    assert total_jitter(0.0, 0.3) == 0.3
    assert JitterSpec(0.01, 0.1, 0.05).tj_ui(1e-12) == pytest.approx(0.15 + 0.14069, abs=1e-5)


def test_dual_dirac_derivation_against_numerical_integration() -> None:
    """The model's BER(x) is the transition density times the mass of the
    two-Gaussian edge density beyond x; solving it for a BER gives the
    literal closure, which the conventional TJ bounds from above."""
    rj, dj, rho = 0.015, 0.2, 0.5

    def pdf(t: float) -> float:
        return 0.5 * (stats.norm.pdf(t, -dj / 2, rj) + stats.norm.pdf(t, dj / 2, rj))
    for x in (0.12, 0.15, 0.18):
        num = rho * integrate.quad(pdf, x, x + 12 * rj, epsabs=0, epsrel=1e-10)[0]
        assert dual_dirac_ber(x, rj, dj, rho) == pytest.approx(num, rel=1e-6)
    for ber in (1e-6, 1e-12):
        x = optimize.brentq(lambda x, ber=ber: np.log(dual_dirac_ber(x, rj, dj, rho) / ber),
                            0.1, 0.5, xtol=1e-14)
        literal = dual_dirac_eye_closure(rj, dj, ber, rho)
        assert 2 * x == pytest.approx(literal, abs=1e-9)
        tj = total_jitter(rj, dj, ber)
        assert tj > literal
        assert tj - literal == pytest.approx(2 * rj * (q_of_ber(ber) - q_of_ber(4 * ber)),
                                             rel=1e-9)
    # At 1e-12 the convention overstates the RJ term by 2.9 %.
    assert q_of_ber(1e-12) / q_of_ber(4e-12) - 1 == pytest.approx(0.0287, abs=0.0005)


@pytest.mark.parametrize("spec", [JitterSpec(0.02, 0.0, 0.0), JitterSpec(0.0, 0.1, 0.0),
                                  JitterSpec(0.0, 0.0, 0.2), JitterSpec(0.01, 0.07, 0.13)])
def test_jitter_density_has_the_right_moments(spec: JitterSpec) -> None:
    """Variance: rj^2 (Gaussian) + (dj/2)^2 (two Diracs) + sj^2 / 8 (sine)."""
    step = 0.001
    t, m = jitter_density(spec, step)
    assert m.min() >= 0 and m.sum() == pytest.approx(1.0, abs=1e-12)
    assert float((t * m).sum()) == pytest.approx(0.0, abs=1e-12)
    var = spec.rj_rms_ui ** 2 + (spec.dj_pp_ui / 2) ** 2 + spec.sj_pp_ui ** 2 / 8
    # Binning adds step^2 / 12 to a continuous density's variance.
    assert float((t * t * m).sum()) == pytest.approx(var, rel=2e-3, abs=step ** 2 / 6)
    if spec.rj_rms_ui == 0:
        assert np.abs(t[m > 0]).max() <= spec.bounded_pp_ui / 2 + step


def test_sampling_weights() -> None:
    shifts, w = sampling_weights(JitterSpec(), 1 / 64)
    assert list(shifts) == [0] and list(w) == [1.0]
    # Jitter far smaller than the phase step still averages to itself.
    shifts, w = sampling_weights(JitterSpec(rj_rms_ui=1e-4), 1 / 16)
    assert w.sum() == pytest.approx(1.0, abs=1e-12)
    assert w[shifts == 0][0] > 0.99
    # A straight line is averaged to itself (the weights have no net shift).
    shifts, w = sampling_weights(JitterSpec(0.02, 0.1, 0.05), 1 / 64)
    assert w.sum() == pytest.approx(1.0, abs=1e-12)
    assert float((shifts * w).sum()) == pytest.approx(0.0, abs=1e-12)


def test_fit_recovers_a_dual_dirac_bathtub() -> None:
    """A bathtub made from the model's own formula gives back its RJ and DJ."""
    rj, dj = 0.012, 0.25
    t = np.linspace(-0.5, 0.5, 257)
    ber = dual_dirac_ber(t + 0.5, rj, dj) + dual_dirac_ber(0.5 - t, rj, dj)
    width = 1.0 - dual_dirac_eye_closure(rj, dj, 1e-12)
    b = fit_dual_dirac(t, ber, 1e-12, eye_closure_ui=1.0 - width)
    assert b.fitted
    assert b.rj_rms_ui == pytest.approx(rj, rel=0.01)
    assert b.dj_pp_ui == pytest.approx(dj, abs=0.002)
    assert b.tj_ui == pytest.approx(total_jitter(rj, dj, 1e-12), abs=0.003)
    # No Gaussian tail: nothing to fit, DJ is the closure.
    flat = np.where(np.abs(t) < 0.3, 0.0, 0.25)
    b = fit_dual_dirac(t, flat, 1e-12, eye_closure_ui=0.4)
    assert not b.fitted and b.rj_rms_ui == 0.0 and b.dj_pp_ui == 0.4 and b.tj_ui == 0.4
