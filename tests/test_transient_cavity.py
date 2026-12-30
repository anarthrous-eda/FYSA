"""Transient return path, independent physical limits and map/port consistency."""
from dataclasses import replace

import numpy as np
import pytest

from fysa.sim.plane import C0, EPS0
from fysa.sim.transient_cavity import (
    Capacitor,
    Cavity,
    compare_stitches,
    driving_impedance,
    resonance_map,
    solve_cavity,
)


def _pulse():
    t = np.linspace(0, 3e-9, 1501)
    return t, 0.02 * np.exp(-((t - 0.8e-9) / 0.15e-9)**2)


def test_uniform_charge_and_first_lateral_resonance():
    c = Cavity(60., 30., 1., 4., (5., 15.), tan_d=0.)
    expected_c = EPS0 * c.dk * 0.060 * 0.030 / 0.001
    f0 = C0 / (2 * .060 * np.sqrt(c.dk))
    f = np.r_[1., np.linspace(.95*f0, 1.05*f0, 501)]
    z = driving_impedance(c, f)
    assert abs(z[0]) == pytest.approx(1 / (2 * np.pi * expected_c), rel=1e-5)
    assert f[1 + np.argmax(abs(z[1:]))] == pytest.approx(f0, rel=.005)
    # A finite pulse charges the floating plane capacitance. Its spatial
    # average removes nonuniform modes, including post-pulse ringing.
    t, current = _pulse()
    out = solve_cavity(c, t, current, {}, grid=(41, 21))
    assert "No DC return" in out.notes[-1]
    mean_y = np.trapezoid(out.voltage_v[-1], out.x_mm, axis=1) / c.width_mm
    mean = np.trapezoid(mean_y, out.y_mm) / c.height_mm
    assert mean == pytest.approx(np.trapezoid(current, t) / expected_c, rel=.01)


@pytest.mark.parametrize("width,height", [(40, 24), (24, 40)])
def test_map_is_same_solution_as_probes_and_ground_via_currents(width, height):
    c = Cavity(width, height, .3, 4.1, (8., 10.), stitches_mm=((8., 12.), (8., 8.)))
    t, i = _pulse()
    obs = {"victim": (16., 6.), "return": (8., 12.), "via": c.source_mm}
    out = solve_cavity(c, t, i, obs, grid=(width//2 + 1, height//2 + 1), max_frames=101)
    idx = np.searchsorted(t, out.frame_time_s)
    for name, (x, y) in obs.items():
        np.testing.assert_allclose(out.voltage_v[:, int(y/2), int(x/2)],
                                   out.probes_v[name][idx], atol=1e-11)
    np.testing.assert_allclose(out.probes_v["return"], 1e-4 * out.stitch_a[0], atol=1e-11)
    assert out.stitch_a.shape == (2, len(t))
    assert out.cap_a.shape == (0, len(t))
    assert np.max(np.abs(out.probes_v["victim"][t < 0.15e-9])) < 1e-5
    assert np.max(np.abs(out.probes_v["victim"])) > 1e-4


def test_coherent_multiple_drives_and_reuse():
    c = Cavity(60, 30, 1., 4.2, (15., 15.), stitches_mm=((30., 12.),))
    t, current = _pulse()
    probes = {"mid": (30., 15.)}
    a = solve_cavity(c, t, current, probes)
    b = solve_cavity(c, t, -current, probes)
    np.testing.assert_allclose(a.voltage_v, -b.voltage_v)
    # Mirror sources with opposite currents cancel on the centreline.
    pair = solve_cavity(c, t, current, probes, aggressors={"other": ((45., 15.), -current)})
    assert np.max(np.abs(pair.probes_v["mid"])) < 1e-10
    assert np.max(np.abs(pair.voltage_v)) > 1e-3
    np.testing.assert_allclose(pair.transfer_ohm["mid"], a.transfer_ohm["mid"], atol=1e-10)


def test_comparison_replaces_local_stitches_and_scores_same_applied_current():
    t, i = _pulse()
    c = Cavity(80., 50., .1, 4.2, (30., 10.), port_radius_mm=.25, stitches_mm=((32., 10.),))
    rows = compare_stitches(c, t, i, {"probe": (40., 10.)}, radius_mm=3.,
                            custom_mm=[(31., 10.), (29., 10.)])
    by_name = {row.name: row for row in rows}
    assert [len(by_name[k].stitches_mm)
            for k in ("Original", "Custom", "No stitches", "1 stitch", "2 stitches",
                      "4 stitches")] == [1, 2, 0, 1, 2, 4]
    assert by_name["Optimised"].peak_v <= min(by_name[k].peak_v
                                             for k in ("1 stitch", "2 stitches", "4 stitches"))
    assert all(r.peak_v > r.rms_v > 0 and r.peak_hz > 0 and r.peak_ohm > 0 for r in rows)
    # Same 200 MHz experiment as the frequency-domain plane model. Allow
    # for the causal dielectric and surface impedance used here.
    def mv(name):
        r = by_name[name]
        return 20 * abs(np.interp(2e8, r.freq_hz, r.transfer_ohm["probe"]))

    assert mv("No stitches") == pytest.approx(10.14, rel=.1)
    assert mv("4 stitches") == pytest.approx(.15, rel=.1)
    assert c.stitches_mm == ((32., 10.),)


def test_unlike_planes_do_not_receive_stitches():
    t, i = _pulse()
    c = Cavity(30., 15., .5, 4., (15., 7.5), refs=("GND", "VCC"))
    cap = Capacitor(17., 7.5, 100e-9)
    probes = {"victim": (25., 5.)}
    ramp = compare_stitches(c, t, i, probes, cap=cap)
    assert [r.name for r in ramp] == ["Original", "No capacitors", "Add capacitor"]
    assert not any(r.stitches_mm for r in ramp)
    loaded = replace(c, caps=(cap,))
    out = solve_cavity(loaded, t, i, probes)
    assert out.cap_a.shape == (1, len(t))
    assert out.stitch_a.shape == (0, len(t))
    assert np.max(np.abs(out.probes_v["victim"])) == pytest.approx(ramp[-1].peak_v)
    with pytest.raises(ValueError, match="different reference"):
        solve_cavity(replace(c, stitches_mm=((16., 8.),)), t, i, probes)
    with pytest.raises(ValueError, match="different reference"):
        compare_stitches(c, t, i, probes, custom_mm=[(16., 8.)])


def test_guardrails():
    t, i = _pulse()
    c = Cavity(20., 20., 1., 4., (10., 10.))
    with pytest.raises(InterruptedError):
        solve_cavity(c, t, i, {}, cancel=lambda: True)
    with pytest.raises(ValueError, match="outside"):
        solve_cavity(c, t, i, {"oops": (60., 2.)})
    with pytest.raises(ValueError, match="uniform"):
        solve_cavity(c, t[::-1], i, {})
    with pytest.raises(ValueError, match="finite value"):
        solve_cavity(c, t, i[:-1], {})
    with pytest.raises(ValueError, match="map resolution"):
        solve_cavity(c, t, i, {}, grid=(8000, 8000))
    with pytest.raises(ValueError, match="spacing"):
        compare_stitches(c, t, i, {}, custom_mm=[(10.1, 10.)])


def test_user_antipad_clearance_limits_every_candidate():
    t, i = _pulse()
    c = Cavity(30., 15., 1., 4., (15., 7.5))
    out = compare_stitches(c, t, i, {}, radius_mm=1., min_radius_mm=.9)
    for row in out:
        for x, y in row.stitches_mm:
            assert np.hypot(x-15, y-7.5) >= .9 - 1e-9
    with pytest.raises(ValueError, match="spacing"):
        compare_stitches(c, t, i, {}, min_radius_mm=.9, custom_mm=[(15., 8.1)])


@pytest.mark.parametrize("c", [
    Cavity(40., 24., .5, 4.2, (8., 10.)),
    Cavity(40., 24., .5, 4.2, (8., 10.), stitches_mm=((8., 12.), (8., 8.))),
    Cavity(24., 40., .5, 4.2, (8., 10.), refs=("GND", "VCC"),
           caps=(Capacitor(9., 12., 1e-7),)),
])
def test_resonance_map_matches_complex_probe_curves(c):
    t, i = _pulse()
    points = {"source": c.source_mm, "near": (8., 12.), "far": (20., 6.)}
    result = solve_cavity(c, t, i, points, f_max_hz=5e9)
    grid = (round(c.width_mm / 2) + 1, round(c.height_mm / 2) + 1)
    for k in (0, -700, -1):
        x, y, z = resonance_map(c, result.freq_hz[k], grid=grid, f_max_hz=result.freq_hz[-1])
        assert z.shape == (len(y), len(x)) and np.iscomplexobj(z)
        for name, (px, py) in points.items():
            got = z[np.searchsorted(y, py), np.searchsorted(x, px)]
            assert got == pytest.approx(result.transfer_ohm[name][k], abs=1e-9)


def test_first_spatial_mode_has_opposite_phase_at_the_ends():
    c = Cavity(60., 30., 1., 4., (5., 15.), tan_d=0.)
    f = C0 / (2 * .060 * np.sqrt(c.dk))
    x, y, z = resonance_map(c, f)
    row = z[len(y)//2]
    assert abs(row[len(x)//2]) < .01 * abs(row[0])
    assert abs(row[-1] / row[0] + 1.) < .02
    with pytest.raises(ValueError, match="positive"):
        resonance_map(c, 0.)
