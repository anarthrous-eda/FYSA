"""Driver setups: a board driver described as an SI Lab ideal driver, its use
in Channels, Noise and Open in SI Lab, and the Board tab's section for it."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.coupling import run_scan
from fysa.prelayout.from_board import topology_from_net, topology_from_pair
from fysa.prelayout.run import simulate
from fysa.project_file import PIN_DRIVER, ProjectFile
from fysa.sim import waveform as wf
from fysa.sim.channel import simulate_channel
from fysa.sim.crosstalk import run_noise
from fysa.sim.driver_setup import DriverSetup
from fysa.sim.models import DRIVER, RECEIVER, ModelSet
from fysa.sim.settings import SimSettings
from fysa.xnets import build_extended_nets

from .test_coupling import tagged
from .test_sim_channel import pair_board
from .test_sim_noise import noisy_board
from .test_viewer import qapp  # noqa: F401  (a fixture)

PAIR = ["LNK_P", "LNK_N"]
S = SimSettings(data_rate_bps=655e6, tx_rise_s=260e-12, tx_swing_v=0.35)


@pytest.fixture(scope="module")
def board():
    return pair_board().board()


def lvds(**kw) -> DriverSetup:
    return DriverSetup(**{"diff": True, "vod_v": 0.7, "vcm_v": 1.25, "r_out_ohm": 50.0,
                          "rise_ps": 260.0, "fall_ps": 260.0, "n_pin": "U1.2", **kw})


def models(setup: DriverSetup, key: str = "U1.1") -> ModelSet:
    return ModelSet(drivers={key: setup.to_dict()})


def test_legs_and_round_trip():
    s = lvds(skew_ps=20.0, fall_ps=300.0)
    assert DriverSetup.from_dict(s.to_dict()) == s
    p, n = s.leg(), s.leg(True)
    assert (p.v_low, p.v_high) == pytest.approx((0.9, 1.6)) and p.swing == pytest.approx(0.7)
    assert (p.polarity, n.polarity) == (1, -1)
    assert (p.delay_s, n.delay_s) == pytest.approx((0.0, 20e-12))
    early = lvds(skew_ps=-20.0)
    assert (early.leg().delay_s, early.leg(True).delay_s) == pytest.approx((20e-12, 0.0))
    single = DriverSetup(v_low_v=0.4, v_high_v=2.4)
    assert "vod_v" not in single.to_dict() and single.leg().swing == pytest.approx(2.0)


@pytest.mark.parametrize("bad", [
    {"diff": False, "v_low_v": 3.3, "v_high_v": 0.0}, {"diff": True, "vod_v": 0.7},
    {"rise_ps": 0.0}, {"r_out_ohm": 0.0}, {"v_high_v": "x"}, {"v_high_v": float("nan")}, [], None])
def test_unusable_setups_are_ignored(bad):
    assert DriverSetup.from_dict(bad) is None
    assert ModelSet(drivers={"U1.1": bad}).pin_model("U1", "1", DRIVER, S).drive is None


def test_a_setup_comes_first_and_only_where_the_pin_drives():
    ms = ModelSet(pins={"U1.2": {"r": 10.0, "c": 3e-12, "rise_s": 5e-9}},
                  drivers={"U1.1": lvds(fall_ps=400.0).to_dict()})
    m = ms.pin_model("U1", "2", DRIVER, S)
    assert m.r_ohm == 50.0 and m.c_f == 3e-12 and m.rise_s == pytest.approx(260e-12)
    assert m.v_swing == pytest.approx(0.7) and m.drive.polarity == -1
    assert m.drive.fall_s == pytest.approx(400e-12)
    assert ms.pin_model("U1", "2", RECEIVER, S).drive is None


def test_project_file_keeps_setups(tmp_path):
    p = ProjectFile(models=models(lvds()).to_dict())
    p.save(tmp_path / "a.fysa")
    back = ModelSet.from_dict(ProjectFile.load(tmp_path / "a.fysa").models)
    assert back.driver_setup("U1", "2") == ("U1.1", lvds(), True)
    # A project without any is written as before.
    assert "drivers" not in ModelSet().to_dict()


def test_burst_with_its_own_falling_edge():
    b = wf.burst(50e6, 1e-9, 3, 1e-6, fall_s=2e-9)
    assert b.sample(np.array([10e-9, 11e-9, 12e-9])) == pytest.approx([1.0, 0.5, 0.0])


# --- channels ---------------------------------------------------------------------

def test_the_same_values_as_the_settings_give_the_same_channel(board):
    a = simulate_channel(board, ProjectFile(), PAIR, settings=S)
    b = simulate_channel(board, ProjectFile(), PAIR, settings=S, models=models(lvds()))
    assert b.eye_wave == pytest.approx(a.eye_wave, abs=1e-9)
    assert b.swing_v == pytest.approx(a.swing_v) and b.driver_setup and not a.driver_setup
    assert [c.status for c in a.checks] == [c.status for c in b.checks]


@pytest.mark.parametrize("change", [
    {}, {"vod_v": 1.0, "r_out_ohm": 30.0}, {"rise_ps": 200.0, "fall_ps": 500.0},
    {"skew_ps": 150.0}, {"rise_ps": 500.0, "fall_ps": 200.0, "skew_ps": -100.0}])
def test_a_pair_agrees_with_what_if(board, change):
    ms = models(lvds(**change))
    r = simulate_channel(board, ProjectFile(), PAIR, settings=S, models=ms)
    topo = topology_from_pair(board, ProjectFile(), *PAIR, settings=S, models=ms)
    rx = next(m for m in simulate(topo).cases[0].metrics if m.probe.startswith("U2"))
    assert rx.eye_height_v == pytest.approx(r.eye.height_v, rel=0.05)
    # Unequal edges move the pair's middle while it switches.
    assert rx.vcm_v == pytest.approx(1.25, abs=0.03)


@pytest.mark.parametrize("change", [
    {}, {"rise_ps": 150.0, "fall_ps": 900.0}, {"rise_ps": 900.0, "fall_ps": 150.0}])
def test_a_single_ended_channel_agrees_with_what_if(board, change):
    su = DriverSetup(**{"v_low_v": 0.2, "v_high_v": 2.0, "r_out_ohm": 35.0, "rise_ps": 300.0,
                        "fall_ps": 300.0, **change})
    ms = models(su)
    r = simulate_channel(board, ProjectFile(), ["LNK_P"], settings=S, models=ms)
    assert r.swing_v == pytest.approx(1.8)
    topo = topology_from_net(board, ProjectFile(), "LNK_P", settings=S, models=ms)
    rcv = next(b for b in topo.blocks if b.type == "receiver")
    assert (rcv.p("vinl_v"), rcv.p("vinh_v")) == pytest.approx((0.74, 1.46))
    # The channel's receiver is a 50 ohm load, judged about the middle of what arrives.
    rcv.params.update(r_in_ohm=50.0, c_in_pf=0.0, vinl_v=0.55, vinh_v=0.75)
    topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=655.0)
    rx = next(m for m in simulate(topo).cases[0].metrics if m.probe.startswith("U2"))
    assert rx.eye_height_v == pytest.approx(r.eye.height_v, rel=0.06)
    assert rx.eye_width_ui == pytest.approx(r.eye.width_ui, abs=0.06)


def test_slow_settings_edges_agree_with_what_if(board):
    """An edge over 44 % of a bit, with no setup: the falling edge still
    starts one bit after the rising one."""
    s = SimSettings(data_rate_bps=655e6, tx_rise_s=900e-12, tx_swing_v=0.35)
    r = simulate_channel(board, ProjectFile(), PAIR, settings=s)
    topo = topology_from_pair(board, ProjectFile(), *PAIR, settings=s)
    rx = next(m for m in simulate(topo).cases[0].metrics if m.probe.startswith("U2"))
    assert rx.eye_height_v == pytest.approx(r.eye.height_v, rel=0.05)


def test_a_setup_beats_the_profile_but_keeps_its_rate(board):
    from fysa import profiles
    p = next(q for q in map(profiles.get, profiles.all_ids()) if q.diff and q.has_channel) \
        if hasattr(profiles, "all_ids") else profiles.Profile(
            "x", "X", True, 90.0, data_rate_bps=480e6, tx_rise_s=500e-12, tx_swing_v=0.4)
    r = simulate_channel(board, ProjectFile(), PAIR, settings=S, models=models(lvds()), profile=p)
    assert r.data_rate == p.data_rate_bps
    assert r.swing_v == pytest.approx(0.7 * p.z_ohm / (p.z_ohm + 100.0), rel=1e-6)


def test_the_setup_picks_the_transmitter(board):
    r = simulate_channel(board, ProjectFile(), PAIR, settings=S,
                         models=models(lvds(n_pin="U2.2"), "U2.1"))
    assert r.tx == "U2.1, U2.2" and r.rx == "U1.1, U1.2"


# --- noise --------------------------------------------------------------------------

def noise(models_: ModelSet):
    b = noisy_board().board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(b)
    (v,) = run_noise(b, project, x, run_scan(b, project, xnets=x),
                     settings=SimSettings(rise_s=1e-9), models=models_).victims
    return v


def test_noise_uses_the_setup():
    base = noise(ModelSet())
    drv = base.aggressors[0].driver
    same = DriverSetup(v_high_v=3.3, r_out_ohm=40.0, rise_ps=1000.0, fall_ps=1000.0)
    a = noise(models(same, drv))
    assert a.v_rx == pytest.approx(base.v_rx, abs=1e-9)
    assert a.inband_rms_v == pytest.approx(base.inband_rms_v)
    # The levels' difference counts, not the levels.
    half = DriverSetup(v_low_v=1.0, v_high_v=2.65, r_out_ohm=40.0, rise_ps=1000.0,
                       fall_ps=1000.0)
    assert noise(models(half, drv)).peak_rx_v == pytest.approx(base.peak_rx_v / 2, rel=1e-6)
    # A quick falling edge couples as a quick edge does.
    fall = DriverSetup(v_high_v=3.3, r_out_ohm=40.0, rise_ps=1000.0, fall_ps=250.0)
    assert noise(models(fall, drv)).peak_rx_v > 1.2 * base.peak_rx_v


def test_a_pairs_legs_couple_against_each_other():
    """Two aggressor legs beside a victim: as one differential driver they
    cancel in part; as two single-ended drivers they add."""
    from .design_builder import DesignBuilder
    from .test_coupling import four_layer_stackup
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(0, 0))
    b.part("U2", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(60, 0))
    b.part("U3", "AMP", {"1": "AIN"}, at=(0, 5))
    b.part("U4", "ADC", {"1": "AIN"}, at=(60, 5))
    for net, y in (("LNK_P", 0.0), ("LNK_N", 0.3), ("AIN", 0.6)):
        b.track(net, (0, y), (60, y), width=0.15)
    bd = b.board()
    project = tagged(["LNK_P", "LNK_N"], ["AIN"])
    x = build_extended_nets(bd)
    scan = run_scan(bd, project, xnets=x)

    def run(drivers):
        (v,) = run_noise(bd, project, x, scan, settings=SimSettings(),
                         models=ModelSet(drivers=drivers)).victims
        return v
    leg = DriverSetup(v_low_v=0.9, v_high_v=1.6, r_out_ohm=50.0, rise_ps=260.0, fall_ps=260.0)
    single = run({"U1.1": leg.to_dict(), "U1.2": leg.to_dict()})
    pair = run({"U1.1": lvds().to_dict()})
    if len(pair.aggressors) == 2:
        assert pair.peak_rx_v < 0.95 * single.peak_rx_v
        assert pair.inband_rms_v < single.inband_rms_v
    else:
        pytest.fail(f"expected both legs as aggressors: {pair.aggressors}")


# --- the Board tab --------------------------------------------------------------------

def test_driver_section(qapp,  # noqa: F811
                        tmp_path, board):
    from fysa.viewer.copper import build_copper
    from fysa.viewer.model import PinHit
    from fysa.viewer.window import FysaWindow
    w = FysaWindow()
    w.show()
    w.show_loaded(tmp_path / "pair.PrjPcb", board, ProjectFile(), build_copper(board))
    d = w.driver_panel
    assert not d.use.isEnabled() and d.body.isHidden()

    def click(part: str, pin: str) -> None:
        comp = next(c for c in board.components if c.designator == part)
        p = next(q for q in comp.pins if q.designator == pin)
        w.selected_pin = PinHit(**{f: v for f, v in {
            "designator": part, "pin": pin, "net": p.net, "x": p.center.x,
            "y": p.center.y}.items() if f in PinHit.__dataclass_fields__})
        w.select(p.net, p.net)
    # The N leg's pad opens the pair's setup, from what it was simulated with.
    click("U1", "2")
    d.use.setChecked(True)
    assert w.project.models["drivers"] == {"U1.1": DriverSetup(
        diff=True, vod_v=1.6, vcm_v=1.2, r_out_ohm=50.0, rise_ps=50.0, fall_ps=50.0,
        n_pin="U1.2").to_dict()}
    assert w.project.pin_role("U1", "1") == w.project.pin_role("U1", "2") == PIN_DRIVER
    assert d.head.text() == "U1.1 / U1.2 (P / N)"
    assert not d.edits["vcm_v"].isHidden() and d.edits["v_low_v"].isHidden()
    d.edits["vcm_v"].setText("0.9")
    d._on_edit()
    assert w.project.models["drivers"]["U1.1"]["vcm_v"] == 0.9
    # A value that can't be used is not saved, and says so.
    d.edits["rise_ps"].setText("fast")
    d._on_edit()
    assert "Rise time" in d.problem.text() and not d.problem.isHidden()
    assert w.project.models["drivers"]["U1.1"]["rise_ps"] == 50.0
    # The other pages keep it.
    w.sim_setup.part_edit.setText("U1")
    w.sim_setup._add_part()
    assert "U1.1" in w.project.models["drivers"]
    # Single-ended: this pin alone, at the levels its leg had.
    click("U1", "2")
    d.diff.setChecked(False)
    assert w.project.models["drivers"] == {"U1.2": DriverSetup(
        v_low_v=0.1, v_high_v=1.7, r_out_ohm=50.0, rise_ps=50.0, fall_ps=50.0).to_dict()}
    d.diff.setChecked(True)
    assert list(w.project.models["drivers"]) == ["U1.1"]
    # The signal picked in a list shows its driver; setting up the other end moves it.
    w.selected_pin = None
    w.select("LNK_P")
    assert d.use.isChecked() and d.pin == ("U1", "1")
    click("U2", "1")
    assert not d.use.isChecked()
    d.use.setChecked(True)
    assert w.project.pin_role("U1", "1") is None
    assert w.project.pin_role("U2", "1") == PIN_DRIVER
    d.use.setChecked(False)
    assert "U2.1" not in w.project.models["drivers"]
    w.close()


# --- SI -------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bus():
    from .test_sim_si import bus_board
    b = bus_board().board()
    return b, build_extended_nets(b)


def si(bus, setup, *, key="U1.1", **settings):
    from fysa.sim.si import simulate_net
    b, x = bus
    return simulate_net(b, ProjectFile(), x, "SCLK", settings=SimSettings(clock_hz=10e6, **settings),
                        models=models(setup, key) if setup else ModelSet())


def sclk(**kw) -> DriverSetup:
    return DriverSetup(**{"v_high_v": 3.3, "r_out_ohm": 40.0, "rise_ps": 1000.0,
                          "fall_ps": 1000.0, **kw})


def test_si_with_the_settings_values_is_unchanged(bus):
    a, b = si(bus, None), si(bus, sclk())
    assert b.driver == a.driver == "U1.1"
    assert b.waves["U2.1"] == pytest.approx(a.waves["U2.1"], abs=1e-9)
    assert b.receivers[0].overshoot == pytest.approx(a.receivers[0].overshoot)
    assert b.eye_wave == pytest.approx(a.eye_wave, abs=1e-9)


def test_si_counts_the_worse_edge(bus):
    """A quick falling edge rings as a quick rising one does."""
    quiet = si(bus, sclk(rise_ps=8000.0, fall_ps=8000.0), rx_clamps=False)
    fall = si(bus, sclk(rise_ps=8000.0, fall_ps=500.0, r_out_ohm=15.0), rx_clamps=False)
    rise = si(bus, sclk(rise_ps=500.0, fall_ps=8000.0, r_out_ohm=15.0), rx_clamps=False)
    assert fall.receivers[0].overshoot == pytest.approx(rise.receivers[0].overshoot, rel=0.02)
    assert fall.receivers[0].overshoot > quiet.receivers[0].overshoot + 0.1
    # The clamp estimate acts on the falling edge as on the rising one.
    held = si(bus, sclk(rise_ps=8000.0, fall_ps=500.0, r_out_ohm=15.0))
    assert held.receivers[0].overshoot < fall.receivers[0].overshoot
    assert held.receivers[0].overshoot_unclamped == pytest.approx(fall.receivers[0].overshoot)


def test_si_levels(bus):
    """The waveforms and the eye sit at the setup's levels; what is measured
    as a share of the swing does not move with them."""
    low = si(bus, sclk(v_high_v=1.0), rx_clamps=False)
    up = si(bus, sclk(v_low_v=1.0, v_high_v=2.0), rx_clamps=False)
    assert up.waves["U2.1"] == pytest.approx(low.waves["U2.1"] + 1.0, abs=1e-6)
    assert up.receivers[0].overshoot == pytest.approx(low.receivers[0].overshoot, abs=1e-6)
    assert (up.eye.level_zero, up.eye.level_one) == pytest.approx((1.0, 2.0), abs=0.05)


def test_si_eye_with_unequal_edges_agrees_with_what_if(bus):
    """At 100 Mb/s with a slow falling edge, against the time-domain engine."""
    from fysa.sim.si import simulate_net
    b, x = bus
    ms = models(sclk(v_low_v=0.3, v_high_v=2.1, rise_ps=1000.0, fall_ps=6000.0))
    s = SimSettings(clock_hz=100e6, rx_clamps=False)
    r = simulate_net(b, ProjectFile(), x, "SCLK", settings=s, models=ms)
    topo = topology_from_net(b, ProjectFile(), "SCLK", settings=s, models=ms)
    topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=100.0)
    rx = next(m for m in simulate(topo).cases[0].metrics if m.probe.startswith("U2"))
    assert rx.eye_height_v == pytest.approx(r.eye.height_v, rel=0.06)
    assert rx.eye_width_ui == pytest.approx(r.eye.width_ui, abs=0.06)


def test_a_pairs_n_leg_in_si(bus):
    """Run by itself, the N leg is the P leg's mirror: the same result."""
    p = si(bus, lvds(n_pin="U1.9", fall_ps=600.0))
    n = si(bus, lvds(n_pin="U1.1", fall_ps=600.0, skew_ps=50.0), key="U1.9")
    assert n.driver == "U1.1" and any("one leg" in t for t in n.notes)
    assert n.waves["U2.1"] == pytest.approx(p.waves["U2.1"], abs=1e-9)


@pytest.mark.parametrize("negative", [False, True])
def test_accurate_with_a_setup_and_an_ibis_receiver(tmp_path, bus, negative):
    """The setup drives an IBIS receiver in the Accurate run, at its levels,
    in step with the linear one; also from a pair's N leg."""
    from fysa.sim.si import simulate_net
    from fysa.sim.si_accurate import simulate_net_accurate

    from . import prelayout_ibis
    ibs = tmp_path / "synth.ibs"
    prelayout_ibis.write(ibs)
    b = _ibis_line()
    x = build_extended_nets(b)
    su = lvds(rise_ps=600.0, fall_ps=900.0, n_pin="U1.1" if negative else "U1.9")
    ms = models(su, "U1.9" if negative else "U1.1")
    ms.parts["U2"] = {"ibis": str(ibs), "component": "SYNTH"}
    s = SimSettings(clock_hz=50e6, losses=False)
    lin = simulate_net(b, ProjectFile(), x, "DATA", settings=s, models=ms)
    acc = simulate_net_accurate(b, ProjectFile(), x, lin, settings=s, models=ms)
    w = acc.waves["U2.2"]
    assert (float(w[0]), float(w[-1])) == pytest.approx((0.9, 1.6), abs=0.02)
    assert acc.receivers[0].flight_s == pytest.approx(lin.receivers[0].flight_s, abs=0.1e-9)
    assert acc.receivers[0].overshoot == pytest.approx(lin.receivers[0].overshoot, abs=0.05)


def _ibis_line():
    from .design_builder import DesignBuilder
    from .test_coupling import four_layer_stackup
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "TX", {"1": "DATA"}, at=(0, 0))
    b.part("U2", "RX", {"2": "DATA"}, at=(100, 0))
    b.track("DATA", (0, 0), (100, 0), width=0.15)
    return b.board()


def test_pin_override_resistance_header(qapp):  # noqa: F811
    """The resistance column covers a driver's series output resistance as well
    as a receiver's load, so its header does not say "to ground"."""
    from fysa.viewer.window import FysaWindow
    w = FysaWindow()
    hdr = w.sim_setup.pins.horizontalHeaderItem(1)
    assert hdr is not None and hdr.text() == "Resistance (Ω)"
    tip = hdr.toolTip()
    assert "Driver: its output resistance, in series with the output" in tip
    assert "Receiver: its load resistance to ground" in tip
    w.close()
