"""Parity and sampling checks for the native three-dimensional Yee update."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.sim.plane import MU0
from fysa.sim.transient_fdtd import _cell_centres, _make_step, simulate_fields
from fysa.transient import Transition


def test_flat_stencils_match_six_independent_curls_and_never_wrap():
    shape = (11, 13, 17)
    rng = np.random.default_rng(18)
    damp = rng.uniform(.85, 1, shape).astype("f")
    damp[:, :, (0, -1)] = damp[:, (0, -1), :] = damp[(0, -1), :, :] = 0
    # Include test PEC edges in the interior, and two dielectric coefficients.
    ax, ay, az = (damp * (rng.random(shape) > .1) for _ in range(3))
    ce, cz = rng.uniform(.005, .02, (2, *shape)).astype("f")
    e, h = rng.uniform(-1., 1., (2, 3, *shape)).astype("f") * damp
    ref_e, ref_h = e.copy(), h.copy()
    ex, ey, ez = ref_e
    hx, hy, hz = ref_h
    dx, dy, dz = .243, .276, .15
    dt = 2.8e-13
    ch = dt / MU0
    sx, sy, sz = 1e3 / dx, 1e3 / dy, 1e3 / dz
    advance = _make_step(e, h, ce, cz, damp, ax, ay, az, dt, dx, dy, dz)
    for _ in range(4):
        advance()
        # Direct forward differences of E and backward differences of H,
        # excluding the outer stencil boundary instead of using flat views.
        hx[:-1, :-1] += (ey[1:, :-1] - ey[:-1, :-1]) * (ch*sz) - (
            ez[:-1, 1:] - ez[:-1, :-1]) * (ch*sy)
        hy[:-1, :, :-1] += (ez[:-1, :, 1:] - ez[:-1, :, :-1]) * (ch*sx) - (
            ex[1:, :, :-1] - ex[:-1, :, :-1]) * (ch*sz)
        hz[:, :-1, :-1] += (ex[:, 1:, :-1] - ex[:, :-1, :-1]) * (ch*sy) - (
            ey[:, :-1, 1:] - ey[:, :-1, :-1]) * (ch*sx)
        ref_h *= damp
        ex[1:, 1:] += ce[1:, 1:] * ((hz[1:, 1:] - hz[1:, :-1]) * sy -
                                     (hy[1:, 1:] - hy[:-1, 1:]) * sz)
        ey[1:, :, 1:] += ce[1:, :, 1:] * ((hx[1:, :, 1:] - hx[:-1, :, 1:]) * sz -
                                            (hz[1:, :, 1:] - hz[1:, :, :-1]) * sx)
        ez[:, 1:, 1:] += cz[:, 1:, 1:] * ((hy[:, 1:, 1:] - hy[:, 1:, :-1]) * sx -
                                            (hx[:, 1:, 1:] - hx[:, :-1, 1:]) * sy)
        ex *= ax
        ey *= ay
        ez *= az
        np.testing.assert_array_equal(e, ref_e)
        np.testing.assert_array_equal(h, ref_h)


def test_collocate_six_linear_fields_at_the_same_point():
    z, y, x = np.indices((5, 6, 7))
    base = 100 * z + 10 * y + x
    e = np.stack((base + .5, base + 5., base + 50.))
    h = np.stack((base + 55., base + 50.5, base + 5.5))
    ec = np.empty((4, 5, 6, 3))
    hc = np.empty_like(ec)
    _cell_centres(e, h, ec, hc)
    for a in (*np.moveaxis(ec, -1, 0), *np.moveaxis(hc, -1, 0)):
        np.testing.assert_array_equal(a, base[:-1, :-1, :-1] + 55.5)


def test_probe_currents_and_voltages_share_the_half_step():
    t = Transition(width_mm=7.2, height_mm=4.8, x_mm=3.6, y_mm=2.4,
                   stitches=((3.6, 3.6),), caps=((4.8, 2.4, 1e-12, .05, 1e-10),))
    ts = np.arange(151) * 1e-12
    source = np.exp(-((ts - 42e-12) / 13e-12)**2)
    m = simulate_fields(t, ts, source, frames=71, resistance=40., load=70.)
    assert m.history is not None and len(m.history.times_s) > len(m.times_s)
    idx = np.searchsorted(m.history.times_s, m.times_s)
    np.testing.assert_allclose(m.history.amps["Via"][idx], m.currents["Via"])
    np.testing.assert_allclose(m.history.volts["Port 1"][idx], m.probes["Port 1"])
    np.testing.assert_allclose(m.history.amps["Port 1"] * 40 + m.history.volts["Port 1"],
                               np.interp(m.history.times_s, ts, source), atol=1e-7)
    assert 0 < m.times_s[0] < 1e-12
    assert ts[-1] - m.times_s[-1] == pytest.approx(m.times_s[0], abs=1e-22)
    assert m.x_mm[0] == pytest.approx(.15)
    assert m.z_mm[0] == pytest.approx(.1)
    assert set(m.currents) == {"Port 1", "Port 2", "Cap 1", "Via", "Stitch 1"}
    for trace in m.currents.values():
        assert np.max(np.abs(trace)) > 1e-7
        assert trace.shape == m.times_s.shape
    np.testing.assert_allclose(m.currents["Port 1"] * 40 + m.probes["Port 1"],
                               np.interp(m.times_s, ts, source), atol=1e-7)
    np.testing.assert_allclose(m.currents["Port 2"] * 70, m.probes["Port 2"], atol=1e-7)
