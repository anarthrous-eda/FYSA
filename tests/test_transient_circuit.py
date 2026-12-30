"""Single-shot What-if/board sweeps with physical node and current probes."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from fysa.prelayout.from_board import topology_from_selection
from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import (
    Stimulus, _board_via, read_waveform, sample_stimulus, simulate_transient,
)
from fysa.prelayout.transient_metrics import receiver_metrics
from fysa.project_file import ProjectFile

from . import prelayout_ibis
from .test_prelayout import _ibis, _link


def bare(load: float = 50, cap_pf: float = 0.) -> Topology:
    t = Topology()
    t.add_block("driver", block_id="TX", params={"r_out_ohm": 50.})
    t.add_block("receiver", block_id="RX", params={"r_in_ohm": load, "c_in_pf": cap_pf})
    t.wires = [("TX.out", "RX.in")]
    return t


def test_impedance_override_and_ideal_voltage_probes_are_independent():
    t = bare()
    r = simulate_transient(t, Stimulus(source_ohm=25., low_v=.3, high_v=1.5),
                           dt_s=2e-12, duration_s=4e-9)
    assert r.t[0] == 0. and r.t[-1] == pytest.approx(4e-9)
    assert len(r.t) == 2001
    assert t.block("TX").p("r_out_ohm") == 50.
    np.testing.assert_allclose(r.voltages["RX.in"], r.sources["TX"] * 2/3, atol=2e-6)
    np.testing.assert_allclose(r.currents["TX"], r.currents["RX"], atol=1e-9)
    assert r.currents["TX"][-1] == pytest.approx(.02, abs=1e-7)


@pytest.mark.parametrize("delay", [0., .2e-9])
def test_early_single_shot_response_of_slow_capacitor_starts_discharged(delay):
    """The record lasts only 4% of one RC time constant. A plain FFT would
    give a false pre-edge voltage close to half the final step voltage."""
    t = bare(0.)
    t.add_block("ground", block_id="G")
    t.add_block("capacitor", block_id="C", params={"c_pf": 1000, "esr_ohm": 0, "esl_nh": 0})
    t.wires.extend([("C.a", "TX.out"), ("C.b", "G.g")])
    r = simulate_transient(t, Stimulus(delay_s=delay, rise_s=0.),
                           dt_s=2e-12, duration_s=2e-9)
    expected = 1. - np.exp(-np.maximum(r.t - delay, 0.) / 50e-9)
    np.testing.assert_allclose(r.voltages["RX.in"], expected, atol=5e-5)
    np.testing.assert_allclose(r.currents["C"], r.currents["TX"], atol=1e-7)


def test_line_delay_termination_and_polarity_at_both_ends():
    t = _link({"r_out_ohm": 50}, {"c_in_pf": 0., "r_in_ohm": 50.},
              {"length_mm": 74.9481145, "eps_eff": 4, "z0_ohm": 50})
    # 500 ps one-way delay on this matched lossless line.
    r = simulate_transient(t, Stimulus(kind="pulse", width_s=.6e-9),
                           dt_s=2e-12, duration_s=4e-9)
    assert np.max(np.abs(r.voltages["U2.in"][:700])) < .002
    np.testing.assert_allclose(r.voltages["U2.in"][250:], .5 * r.sources["U1"][:-250], atol=.002)
    np.testing.assert_allclose(r.currents["T1.b"], -r.currents["U2"], atol=1e-7)
    np.testing.assert_allclose(r.currents["T1.a"], r.currents["U1"], atol=1e-7)


def test_probe_series_rl_and_stubs_and_replace_one_whole_via():
    t = bare()
    t.add_block("resistor", block_id="R", params={"r_ohm": 20.})
    t.add_block("inductor", block_id="L", params={"r_ohm": 5., "l_nh": 2.})
    t.add_block("via", block_id="VIA", params={"stub_a_mm": 0.5})
    t.wires = [("TX.out", "R.a"), ("R.b", "L.a"), ("L.b", "VIA.a"), ("VIA.b", "RX.in")]
    kwargs = {"dt_s": 4e-12, "duration_s": 3e-9}
    r = simulate_transient(t, Stimulus(), **kwargs)
    np.testing.assert_allclose(r.currents["L"], r.currents["VIA.a"], atol=1e-7)
    assert r.voltages["RX.in"][-1] == pytest.approx(.4, abs=.002)

    def impedance(f):
        return np.tile(np.array([[1, -1], [-1, 1]]) / 75., (len(f), 1, 1))

    new = simulate_transient(t, Stimulus(), **kwargs, via_admittance={"VIA": impedance})
    np.testing.assert_allclose(new.currents["R"], new.currents["VIA.a"], atol=1e-7)
    assert new.voltages["RX.in"][-1] == pytest.approx(.25, abs=.002)
    # A floating (unstitched) return may be open at DC.
    isolated = simulate_transient(t, Stimulus(), **kwargs,
                                  via_admittance={"VIA": lambda f: 0. * impedance(f)})
    assert np.allclose(isolated.voltages["RX.in"], 0.)
    with pytest.raises(ValueError, match="admittance"):
        simulate_transient(t, Stimulus(), **kwargs, via_admittance={"VIA": lambda f: f})


def test_real_board_export_carries_frequency_dependent_barrel_on_reload(tmp_path):
    from scripts import crosscheck_3d as cc
    board = cc.fysa_board(cc.geo.STRUCTURES["via_through"])
    t = topology_from_selection(board, ProjectFile(), ["SIG"], split_all=True)
    t = Topology.load(t.save(tmp_path / "link.whatif"))
    via = t.block("VIA")
    assert via.origin["via"] and via.origin["field_parts"]
    y = _board_via(via)
    assert y is not None
    freq = np.array([1e7, 1e9, 10e9])
    from fysa.sim.circuit import Circuit
    from fysa.sim.netgraph import build_graph
    from fysa.sim.netparams import y_to_s, z_to_s
    from fysa.sim.viafields import add_barrels
    s = y_to_s(y(freq), 50.)
    assert np.max(np.linalg.svd(s, compute_uv=False)) < 1.000001
    np.testing.assert_allclose(s[:, 0, 1], s[:, 1, 0], atol=1e-8)
    # Compare the reduced two-port to the unreduced board circuit.
    barrel, = build_graph(board, ["SIG"]).barrels
    circuit = Circuit()
    add_barrels(circuit, [barrel])
    z = circuit.port_impedance(freq, [(barrel.a, "0"), (barrel.b, "0")])
    np.testing.assert_allclose(s, z_to_s(z, 50.), atol=1e-7)
    result = simulate_transient(t, Stimulus(), dt_s=4e-12, duration_s=3e-9)
    assert any("field model" in text for text in result.notes)
    assert np.max(result.voltages["J2_1.in"]) > .4
    assert np.ptp(result.currents["VIA.a"]) > .001
    via.params["length_mm"] *= 1.1
    assert _board_via(via) is None


def test_ibis_transfer_uses_actual_buffers_not_arbitrary_command_volts(tmp_path):
    path = tmp_path / "synthetic.ibs"
    prelayout_ibis.write(path)
    t = _link(_ibis(path, "drv"), _ibis(path, "rcv"))
    result = simulate_transient(t, Stimulus(high_v=5.), dt_s=10e-12, duration_s=7e-9)
    assert abs(result.voltages["U1.die"][0]) < .01
    assert result.voltages["U2.die"][-1] == pytest.approx(prelayout_ibis.VCC, abs=.01)
    assert result.currents["U1"].max() > .001
    assert any("IBIS sets" in text for text in result.notes)


def test_unrelated_quiet_drivers_retained_and_can_have_their_own_waveform():
    t = bare()
    t.add_block("driver", block_id="QUIET", params={"data": "quiet high", "v_high_v": 2.})
    t.add_block("receiver", block_id="OTHER")
    t.wires.append(("QUIET.out", "OTHER.in"))
    kwargs = {"dt_s": 2e-12, "duration_s": 3e-9}
    base = simulate_transient(t, Stimulus(), **kwargs)
    assert np.all(base.sources["QUIET"] == 2.)
    custom = simulate_transient(t, Stimulus(), **kwargs, driver_stimuli={
        "QUIET": Stimulus(kind="sine", low_v=-1., high_v=1., frequency_hz=1e9)})
    assert np.min(custom.sources["QUIET"]) == pytest.approx(-1.)
    np.testing.assert_array_equal(base.sources["TX"], custom.sources["TX"])


def test_differential_and_board_native_pattern():
    t = _link({"diff": True, "vod_v": .5}, {"diff": True}, {"diff": True})
    r = simulate_transient(t, Stimulus(kind="board"), duration_s=10e-9, dt_s=10e-12)
    assert np.ptp(r.sources["U1.p"]) == pytest.approx(.5)
    np.testing.assert_allclose(r.voltages["U2.in"], r.voltages["U2.in.p"] - r.voltages["U2.in.n"])
    np.testing.assert_allclose(r.currents["U1.p"], r.currents["T1.a.p"], atol=1e-7)


def test_pwl_and_named_csv_units(tmp_path):
    p = tmp_path / "record.csv"
    p.write_text("Time [ns],CH1 (mV)\n0,0\n2,3000\n5,0\n")
    t, v = read_waveform(p)
    np.testing.assert_allclose(t, [0, 2e-9, 5e-9])
    np.testing.assert_allclose(v, [0., 3., 0.])
    p.write_text("V1 n1 0 PWL(0 0, 2n 3V\n+ 5ns 0)\n")
    s = Stimulus(kind="pwl", samples=read_waveform(p))
    np.testing.assert_allclose(sample_stimulus(s, np.arange(7)*1e-9), [0., 0., 1.5, 3., 2., 1., 0.],
                               atol=1e-10)
    p.write_text("pwl(1n 3 0 0)")
    with pytest.raises(ValueError, match="increase"):
        read_waveform(p)


def test_synthetic_sources_and_guarded_expression():
    t = np.arange(21) * 0.1e-9
    cfg = Stimulus(kind="clock", frequency_hz=1e9, rise_s=0., fall_s=0., duty=.25, delay_s=0.)
    assert np.allclose(sample_stimulus(cfg, t[:10]), [1., 1., 1., 0., 0., 0., 0., 0., 0., 0.])
    bit_times = np.arange(40)*1e-9 + .2e-9
    assert np.array_equal(sample_stimulus(replace(cfg, kind="pattern", pattern="1 001"), bit_times),
                          np.tile([1., 0., 0., 1.], 10))
    assert np.ptp(sample_stimulus(replace(cfg, kind="prbs"), bit_times)) == 1.
    cfg = replace(cfg, kind="expression", expression="where(t < 1e-9, lo, hi * cos(2*pi*f*t))")
    v = sample_stimulus(cfg, t)
    assert np.all(v[:10] == 0.) and v[10] == pytest.approx(1.)
    for expr in ("t.__class__", "t[0]", "1 / 0", "t.fill(0)", "cos(t, t)", "2**(10**6)"):
        with pytest.raises(ValueError):
            sample_stimulus(replace(cfg, expression=expr), t)


def test_cancel_and_reject_invalid_inputs():
    def stop(msg):
        raise InterruptedError(msg)
    with pytest.raises(InterruptedError):
        simulate_transient(bare(), Stimulus(), dt_s=1e-12, duration_s=1e-9, progress=stop)
    for dt in (0., -1e-12, float("nan"), 1e-22):
        with pytest.raises(ValueError):
            simulate_transient(bare(), Stimulus(), dt_s=dt, duration_s=2e-9)


@pytest.mark.parametrize(("kind", "ui"), [("step", None), ("prbs", 1e-9), ("clock", .5e-9)])
def test_measurements_follow_source_edges_and_sampled_eye(kind, ui):
    t = np.arange(5001)*5e-12
    s = Stimulus(kind=kind, frequency_hz=1e9)
    drive = sample_stimulus(s, t)
    rx = .75 * sample_stimulus(s, t-200e-12)
    out = receiver_metrics(t, drive, rx, ui_s=ui)
    assert out["Rise 10–90%"] == "100 ps"
    assert out["Delay 50%"] == "200 ps"
    assert out["Peak"] == "750 mV"
    if ui:
        assert out["Eye at mid-UI"] == "750 mV"
    else:
        assert "Eye at mid-UI" not in out
        rx[400:405] = [.75, .85, .70, .77, .75]
        out = receiver_metrics(t, drive, rx)
        assert out["Overshoot"] == "100 mV" and out["Ringing p-p"] == "150 mV"


def test_insufficient_or_invalid_capture_skips_unsupported_measurements():
    assert not receiver_metrics([], [], [])
    assert not receiver_metrics([0., 1.], [0., 1.], [float("nan"), 1.])
    assert not receiver_metrics([0., 1.], [0., 1.], [-1e308, 1e308])
    assert not receiver_metrics([0., 0.], [0., 1.], [0., 1.])
    out = receiver_metrics(np.arange(100), np.arange(100), np.zeros(100), ui_s=1e-300)
    assert out == {"Peak": "0 V", "Minimum": "0 V", "Peak-to-peak": "0 V"}
