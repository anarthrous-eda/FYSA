"""The circuit engine and waveforms against analytic results."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.sim import waveform as wf
from fysa.sim.circuit import Circuit, coupled_lc, mtl_admittance


def test_rc_lowpass_transfer():
    c = Circuit()
    c.add_vsource("vs", "in", z=1e-6)
    c.add_r("in", "out", 1e3)
    c.add_c("out", "0", 1e-9)
    f = np.array([1e3, 159_154.94, 1e7])
    h = c.solve(f).transfer("out", "vs")
    expect = 1.0 / (1.0 + 2j * np.pi * f * 1e3 * 1e-9)
    assert np.allclose(h, expect, rtol=1e-6)


def test_matched_line_is_pure_delay():
    c = Circuit()
    c.add_vsource("vs", "a", z=50.0)
    c.add_tline("a", "b", 50.0, 1e-9)
    c.add_r("b", "0", 50.0)
    f = np.linspace(1e6, 5e9, 50)
    h = c.solve(f).transfer("b", "vs")
    assert np.allclose(h, 0.5 * np.exp(-2j * np.pi * f * 1e-9), atol=1e-9)


def test_open_line_reflection_doubles_step():
    # 25 ohm source into 50 ohm line, open end: first step 2/3, settles at 1.
    c = Circuit()
    c.add_vsource("vs", "a", z=25.0)
    c.add_tline("a", "b", 50.0, 1e-9)
    stim = wf.pulse(200e-9, 50e-12, 400e-9)
    t, v = wf.response(stim, lambda f: c.solve(f).transfer("b", "vs"), 40e9)
    at = lambda s: v[np.searchsorted(t, s)]  # noqa: E731
    assert at(1.5e-9) == pytest.approx(4 / 3, abs=0.02)   # 2/3 incident, doubled at open
    assert at(150e-9) == pytest.approx(1.0, abs=0.01)


def test_mtl_single_line_matches_closed_form():
    L, C = np.array([[300e-9]]), np.array([[120e-12]])
    f = np.array([1e8, 1e9])
    y = mtl_admittance(f, L, C, 0.1)
    z0 = np.sqrt(300e-9 / 120e-12)
    gl = 1j * 2 * np.pi * f * np.sqrt(300e-9 * 120e-12) * 0.1
    assert np.allclose(y[:, 0, 0], 1 / (z0 * np.tanh(gl)))
    assert np.allclose(y[:, 0, 1], -1 / (z0 * np.sinh(gl)))


def test_weak_coupling_next_saturates_at_kb():
    """Backward crosstalk of a long, matched, weakly coupled pair saturates
    at Kb = (kL + kC)/4 of the incident step (homogeneous dielectric, so no
    forward crosstalk)."""
    k = 0.1
    L, C = coupled_lc([50.0, 50.0], [4.0, 4.0], k, k)
    c = Circuit()
    c.add_vsource("vs", "a0", z=50.0)
    c.add_mtl(["a0", "v0"], ["a1", "v1"], L, C, 0.3)       # ~2 ns long
    c.add_r("a1", "0", 50.0)
    c.add_r("v0", "0", 50.0)
    c.add_r("v1", "0", 50.0)
    stim = wf.pulse(40e-9, 100e-12, 100e-9)
    sol = lambda node: (lambda f: c.solve(f).transfer(node, "vs"))  # noqa: E731
    t, vn = wf.response(stim, sol("v0"), 30e9)
    _, vf = wf.response(stim, sol("v1"), 30e9)
    plateau = vn[(t > 2.0e-9) & (t < 3.5e-9)]
    incident = 0.5
    assert np.median(plateau) == pytest.approx(incident * (2 * k) / 4, rel=0.05)
    assert np.max(np.abs(vf)) < 0.01 * incident


def test_port_impedance_of_series_rc():
    c = Circuit()
    c.add_r("a", "m", 10.0)
    c.add_c("m", "0", 1e-6)
    f = np.array([1e3, 1e6])
    z = c.port_impedance(f, [("a", "0")])[:, 0, 0]
    assert np.allclose(z, 10.0 + 1 / (2j * np.pi * f * 1e-6), rtol=1e-6)


def test_pwl_coefficients_of_square_wave():
    # Fast-edged 50 % square wave 0..1: c0 = 0.5, |c1| = 1/pi, even harmonics ~ 0.
    sq = wf.clock(1e6, 1e-12)
    c = sq.harmonics(5)
    assert c[0].real == pytest.approx(0.5, abs=1e-6)
    assert abs(c[1]) == pytest.approx(1 / np.pi, rel=1e-4)
    assert abs(c[2]) < 1e-6
    assert abs(c[3]) == pytest.approx(1 / (3 * np.pi), rel=1e-4)


def test_synthesis_reproduces_pwl():
    stim = wf.burst(50e6, 1e-9, 4, 400e-9)
    t, x = wf.synthesize(stim.harmonics(4000), stim.period, 8192)
    ref = stim.sample(t)
    assert np.max(np.abs(x - ref)) < 0.02
    assert stim.mean == pytest.approx(4 * 10e-9 / 400e-9, rel=1e-3)


def test_dense_transfer_interpolates_smooth_response():
    def h(f):
        return 1.0 / (1 + 1j * f / 1e6) * np.exp(-2j * np.pi * f * 2e-9)
    f = np.arange(0, 20000) * 1e5
    approx = wf.dense_transfer(h, f, max_direct=2000, delay_s=2e-9)
    assert np.max(np.abs(approx - h(f))) < 2e-3
