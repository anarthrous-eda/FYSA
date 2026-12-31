"""Parity and sampling checks for the native three-dimensional Yee update."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from fysa.sim import transient_fdtd
from fysa.sim.transient_fdtd import (
    _cell_centres, _make_step, _post_scale, _surface_weights, simulate_fields, surface_current,
)
from fysa.solver2d.closed_form import microstrip_z0
from fysa.solver3d.transient import FieldMovie
from fysa.transient import Transition


def test_flat_stencils_match_six_independent_curls_and_never_wrap(monkeypatch):
    # Blocks much shorter than the mesh, so their joins are checked too.
    monkeypatch.setattr(transient_fdtd, "_BLOCK", 500)
    shape = (11, 13, 17)
    rng = np.random.default_rng(18)
    damp = rng.uniform(.85, 1, shape).astype("f")
    damp[:, :, (0, -1)] = damp[:, (0, -1), :] = damp[(0, -1), :, :] = 0
    # Include test PEC edges in the interior, and a coefficient for each sample.
    decays = [damp * (rng.random(shape) > .1) for _ in range(3)]
    chs, ces = rng.uniform(.05, .3, (2, 3, *shape)).astype("f")
    e, h = rng.uniform(-1., 1., (2, 3, *shape)).astype("f") * damp
    ref_e, ref_h = e.copy(), h.copy()
    ex, ey, ez = ref_e
    hx, hy, hz = ref_h
    advance = _make_step(e, h, chs, ces, damp, decays)
    for _ in range(4):
        advance()
        # Direct forward differences of E and backward differences of H,
        # excluding the outer stencil boundary instead of using flat views.
        hx[:-1, :-1] += chs[0][:-1, :-1] * ((ey[1:, :-1] - ey[:-1, :-1])
                                            - (ez[:-1, 1:] - ez[:-1, :-1]))
        hy[:-1, :, :-1] += chs[1][:-1, :, :-1] * ((ez[:-1, :, 1:] - ez[:-1, :, :-1])
                                                  - (ex[1:, :, :-1] - ex[:-1, :, :-1]))
        hz[:, :-1, :-1] += chs[2][:, :-1, :-1] * ((ex[:, 1:, :-1] - ex[:, :-1, :-1])
                                                  - (ey[:, :-1, 1:] - ey[:, :-1, :-1]))
        ref_h *= damp
        ex[1:, 1:] += ces[0][1:, 1:] * ((hz[1:, 1:] - hz[1:, :-1])
                                        - (hy[1:, 1:] - hy[:-1, 1:]))
        ey[1:, :, 1:] += ces[1][1:, :, 1:] * ((hx[1:, :, 1:] - hx[:-1, :, 1:])
                                              - (hz[1:, :, 1:] - hz[1:, :, :-1]))
        ez[:, 1:, 1:] += ces[2][:, 1:, 1:] * ((hy[:, 1:, 1:] - hy[:, 1:, :-1])
                                              - (hx[:, 1:, 1:] - hx[:, :-1, 1:]))
        for field, decay in zip(ref_e, decays, strict=True):
            field *= decay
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


@pytest.mark.parametrize("index, normal", [(1, -1), (2, 1), (4, -1), (5, 1)])
def test_pec_face_current_from_one_side_of_a_graded_grid(index, normal):
    lines = np.array([0., .12, .2, .35, .7, 1.2, 1.28, 1.4])
    z = (lines[1:] + lines[:-1]) / 2
    face = lines[index if normal > 0 else index + 1]
    x, y = np.arange(2), np.arange(1)
    mask = np.array([[True, False]])
    h = np.full((1, len(z), 1, 2, 3), 1e4)
    # H = a + b*d² with a known surface limit. Leave a large normal component
    # and unrelated fields on the far side of the copper.
    for i in (index, index + normal):
        h[0, i, ..., :2] = [3 + 8 * (z[i] - face)**2, 4 - (z[i] - face)**2]
    movie = FieldMovie(np.array([0.]), x, y, z, np.zeros_like(h), h, {},
                       surface_weights=_surface_weights(lines, 2, 5))
    current = surface_current(movie, 0, index, normal, mask)
    np.testing.assert_allclose(current, [[[-4 * normal, 3 * normal, 0], [0, 0, 0]]])
    # Node-interpolated movies have no cell geometry. Use the nearest exterior H.
    raw = surface_current(replace(movie, surface_weights={}), 0, index, normal, mask)
    np.testing.assert_allclose(raw[0, 0], np.cross([0, 0, normal], h[0, index, 0, 0]))


def test_surface_current_convergence_and_single_cell_fallback():
    # Even quartic H near a PEC. Halving both distances should reduce the
    # reconstruction error by 16. The adjacent centre alone would give 4.
    errors = []
    for step in (.1, .05):
        lines = np.array([0., .2, 1.2, 1.2 + step, 1.2 + 2 * step])
        weights = _surface_weights(lines, 1, 2)
        assert set(weights) == {(2, 1)}  # Never reach through either plane.
        z = (lines[1:] + lines[:-1]) / 2
        h = np.zeros((1, len(z), 1, 1, 3))
        h[0, :, 0, 0, 0] = 1 + (z - 1.2)**2 + (z - 1.2)**4
        point = np.array([0.])
        movie = FieldMovie(point, point, point, z, np.zeros_like(h), h, {},
                           surface_weights=weights)
        k = surface_current(movie, 0, 2, 1, np.ones((1, 1), bool))
        errors.append(abs(k[0, 0, 1] - 1))
    assert errors[0] / errors[1] == pytest.approx(16)


def test_probe_currents_and_voltages_share_the_half_step():
    t = Transition(width_mm=7.2, height_mm=4.8, x_mm=3.6, y_mm=2.4,
                   stitches=((3.6, 3.6),), caps=((4.8, 2.4, 1e-12, .05, 1e-10),))
    ts = np.arange(151) * 1e-12
    source = np.exp(-((ts - 42e-12) / 13e-12)**2)
    m = simulate_fields(t, ts, source, frames=71, resistance=40., load=70.)
    assert m.history is not None and len(m.history.times_s) > len(m.times_s)
    assert len(m.surface_weights) == 4
    idx = np.searchsorted(m.history.times_s, m.times_s)
    np.testing.assert_allclose(m.history.amps["Via"][idx], m.currents["Via"])
    np.testing.assert_allclose(m.history.volts["Port 1"][idx], m.probes["Port 1"])
    np.testing.assert_allclose(m.history.amps["Port 1"] * 40 + m.history.volts["Port 1"],
                               np.interp(m.history.times_s, ts, source), atol=1e-7)
    assert 0 < m.times_s[0] < 1e-12
    assert ts[-1] - m.times_s[-1] == pytest.approx(m.times_s[0], abs=1e-22)
    # Cell centres of a mesh that covers the board and is finer at the feeds.
    for centres, size in ((m.x_mm, 7.2), (m.y_mm, 4.8), (m.z_mm, t.length_mm)):
        assert 0 < centres[0] < .25 and size - .25 < centres[-1] < size
    assert np.diff(m.y_mm).min() < .5 * np.diff(m.y_mm).max()
    assert set(m.currents) == {"Port 1", "Port 2", "Cap 1", "Via", "Stitch 1"}
    for trace in m.currents.values():
        assert np.max(np.abs(trace)) > 1e-7
        assert trace.shape == m.times_s.shape
    np.testing.assert_allclose(m.currents["Port 1"] * 40 + m.probes["Port 1"],
                               np.interp(m.times_s, ts, source), atol=1e-7)
    np.testing.assert_allclose(m.currents["Port 2"] * 70, m.probes["Port 2"], atol=1e-7)


def _edge(t: Transition):
    """A 2 V edge from 50 Ω, with the impedance the feed shows it before the via."""
    ts = np.arange(121) * 2e-12
    m = simulate_fields(t, ts, np.interp(ts, [0, 30e-12, 60e-12, 1], [0, 0, 2, 2]),
                        probes_mm=[(t.x_mm + 2, t.y_mm)], frames=3)
    assert m.history is not None
    early = (m.history.times_s > 68e-12) & (m.history.times_s < 80e-12)
    volts, amps = m.history.volts, m.history.amps
    return float((volts["Port 1"][early] / amps["Port 1"][early]).mean()), volts


_COUPON = Transition(width_mm=12, height_mm=6, x_mm=7, y_mm=3)


def test_feed_impedance_follows_the_trace_width():
    """These widths once fell on the same mesh lines and gave identical results."""
    widths = (.38, .5, .59)
    found = [_edge(replace(_COUPON, trace_mm=w))[0] for w in widths]
    wanted = [microstrip_z0(w, _COUPON.top_mm, _COUPON.dk) for w in widths]
    np.testing.assert_allclose(found, wanted, rtol=.02)
    # The steps between them, more closely than the values.
    np.testing.assert_allclose(np.divide(found[1:], found[:-1]),
                               np.divide(wanted[1:], wanted[:-1]), rtol=.01)


def test_wider_return_vias_leave_less_voltage_between_the_planes():
    peaks = []
    for drill in (.2, .25, .3, .4):
        volts = _edge(replace(_COUPON.ring(4, 1.2), drill_mm=drill))[1]
        peaks.append(np.abs(volts["Planes 1"]).max())
    assert all(b < .97 * a for a, b in zip(peaks, peaks[1:], strict=False)), peaks


@pytest.mark.parametrize("step", (.1, .2, .4))
@pytest.mark.parametrize("radius", (.05, .1, .15, .3))
def test_post_on_the_mesh_has_its_own_radius(step, radius):
    """Between concentric cylinders the capacitance is 2 pi / ln(b / a). Solve the
    scaled mesh out to a far larger outer one than the scale itself was found with."""
    from scipy.sparse import lil_array
    from scipy.sparse.linalg import spsolve

    x = np.arange(-30, 31) * step
    columns, k = _post_scale(x, x, 0., 0., radius)
    outer = 28 * step
    n = len(x)
    post = np.zeros((n, n), bool)
    for i, j in columns:
        post[j, i] = True
    fixed = post | (np.hypot(*np.meshgrid(x, x)) >= outer)
    lap, rhs, links = lil_array((n * n, n * n)), np.zeros(n * n), []
    for j in range(n):
        for i in range(n):
            a = j * n + i
            if fixed[j, i]:
                lap[a, a], rhs[a] = 1, post[j, i]
                continue
            for q, p in ((j, i - 1), (j, i + 1), (j - 1, i), (j + 1, i)):
                g = k if post[q, p] else 1.
                lap[a, a] += g
                lap[a, q * n + p] -= g
                if post[q, p]:
                    links.append((a, g))
    v = spsolve(lap.tocsr(), rhs)
    found = sum(g * (1 - v[a]) for a, g in links)
    assert found == pytest.approx(2 * np.pi / np.log(outer / radius), rel=.02)
