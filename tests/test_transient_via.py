"""The editable finite via as a circuit block, including the four-layer coupon."""
from dataclasses import replace

import numpy as np
import pytest

from fysa.prelayout.transient import Stimulus, simulate_transient
from fysa.sim.transient_cavity import solve_cavity
from fysa.sim.transient_via import cavity_for, s_parameters, series_current, via_admittance
from fysa.transient import Transition, demo_topology


@pytest.mark.parametrize("n", [0, 1, 2, 4])
def test_via_sweep_reciprocal_passive_dc_and_independent_of_batch(n):
    t = Transition().ring(n, 1)
    f = np.r_[0., 1., np.geomspace(10., 2e10, 700)]
    y = via_admittance(t, f)
    assert y.shape == (len(f), 2, 2)
    assert np.isfinite(y).all()
    np.testing.assert_allclose(y[:, 0, 1], y[:, 1, 0])
    np.testing.assert_allclose(via_admittance(t, f[::7]), y[::7], atol=1e-9)
    s = s_parameters(t, f)
    assert np.max(np.linalg.svd(s, compute_uv=False)) < 1.000001
    assert abs(s[0, 1, 0]) == pytest.approx(float(bool(n)), abs=2e-5)
    assert s[1, 1, 0] == pytest.approx(s[0, 1, 0], abs=1e-6)


def test_capacitor_ac_couples_different_planes_and_cannot_short_them():
    t = replace(Transition(), ref_b="3V3", caps=((18., 7.5, 100e-9, .015, .6e-9),))
    s = s_parameters(t, np.array([0., 1.e6]))
    assert s[0, 1, 0] == 0
    assert abs(s[1, 1, 0]) > 0.95
    with pytest.raises(ValueError, match="same reference"):
        via_admittance(replace(t, stitches=((16., 7.5),)), np.array([1.e9]))


def test_demo_on_same_circuit_with_and_without_local_stitching():
    topo = demo_topology()

    def run(t):
        stim = Stimulus(kind="pulse", delay_s=.3e-9, rise_s=40e-12, fall_s=40e-12,
                        width_s=.2e-9, high_v=2.)
        data = simulate_transient(topo, stim, duration_s=2e-9, dt_s=2e-12,
                                  via_admittance={"V1": lambda f: via_admittance(t, f)})
        v, i = data.voltages, data.currents
        current = series_current(t, data.t, v["V1.a"], v["V1.b"], i["V1.a"], i["V1.b"])
        result = solve_cavity(cavity_for(t), data.t, current, {"remote": (25., 7.5)})
        return v["RX.in"].max(), np.max(np.abs(result.probes_v["remote"]))

    bare, stitched = run(Transition()), run(Transition().ring(4, 1))
    assert 0.8 < bare[0] < 1.2 and 0.8 < stitched[0] < 1.2
    assert .001 < stitched[1] < bare[1] / 3


def test_short_window_no_periodic_echo_before_via_arrival():
    stim = Stimulus(kind="pulse", delay_s=.1e-9, rise_s=25e-12, fall_s=25e-12,
                    width_s=.1e-9, high_v=2.)
    data = simulate_transient(demo_topology(), stim, duration_s=.4e-9, dt_s=1e-12,
                              via_admittance={"V1": lambda f: via_admittance(Transition(), f)})
    assert np.max(np.abs(data.voltages["V1.a"][:160])) < .001
    assert .85 < np.max(data.voltages["RX.in"]) < 1.1
