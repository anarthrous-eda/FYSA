"""A driver's own frequency and pattern, the IBIS model chosen for a pin, and
Simulation > Drivers and receivers: three clocks at different speeds on one
board, two with IBIS models and one described by hand."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.coupling import run_scan
from fysa.prelayout.from_board import topology_from_net
from fysa.project_file import PIN_DRIVER, ProjectFile
from fysa.sim import waveform as wf
from fysa.sim.crosstalk import run_noise
from fysa.sim.driver_setup import DriverSetup
from fysa.sim.models import DRIVER, ModelSet
from fysa.sim.settings import SimSettings
from fysa.sim.si import run_si, simulate_net
from fysa.sim.si_accurate import simulate_net_accurate
from fysa.sim.stimulus import Activity, DriverStimulus, Lines, overlay, worst_peak
from fysa.sim.supply import run_supply, supply_current_coeffs
from fysa.xnets import build_extended_nets

from . import prelayout_ibis
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup, tagged
from .test_viewer import qapp  # noqa: F401  (a fixture)

S = SimSettings()


def own(rate_hz: float = 0.0, pattern: str = "", s: SimSettings = S) -> Activity:
    return Activity.of(DriverStimulus(rate_hz, pattern), s)


# --- the spectra -------------------------------------------------------------------

def test_round_trip_and_unusable_values():
    st = DriverStimulus(25e6, "clock")
    assert DriverStimulus.from_dict(st.to_dict()) == st
    assert DriverStimulus.from_dict({"pattern": "data"}) == DriverStimulus(0.0, "data")
    for bad in ({}, None, [], {"rate_hz": "x"}, {"rate_hz": -1.0}, {"rate_hz": math.inf},
                {"pattern": "saw"}):
        assert DriverStimulus.from_dict(bad) is None
    ms = ModelSet(stimuli={"U1.1": st.to_dict()}, pin_ibis={"U1.1": "FAST"})
    assert ModelSet.from_dict(ms.to_dict()) == ms
    assert set(ModelSet().to_dict()) == set()


def test_nothing_set_follows_the_settings():
    act = Activity.of(None, S)
    assert (act.kind, act.hz, act.own) == ("burst", S.clock_hz, False)
    n = act.wave_count(5e9)
    assert np.array_equal(act.wave(n, 1e-9, 1e-9),
                          wf.clock(S.clock_hz, 1e-9, fall_s=1e-9).harmonics(n))
    f = act.band_freqs(1e6)
    assert np.array_equal(act.band(f, 1e-9, 1e-9), wf.burst(
        S.clock_hz, 1e-9, S.burst_cycles, S.frame_s, fall_s=1e-9).harmonics(len(f) - 1))


def test_the_general_edges_are_the_clocks():
    """The formula used for data and slow edges, against the exact clock."""
    from fysa.sim.stimulus import _charges, _ramps
    act = own(50e6, "clock")
    a = act.wave(200, 1e-9, 1e-9)
    b = _ramps(np.array([0.0]), np.array([10e-9]), 1e-9, 1e-9, 20e-9, 200)
    assert b == pytest.approx(a, abs=1e-12)
    i = supply_current_coeffs(wf.clock(50e6, 1e-9), 10e-12, 20)
    j = _charges(np.array([0.0]), 1e-9, 10e-12, 20e-9, 20)
    assert np.abs(j) == pytest.approx(np.abs(i), abs=0.04 * abs(i[0]))   # i is sampled
    # Edges longer than half a cycle: they overlap and never get to 1 V.
    slow = own(500e6, "clock")
    assert slow.too_slow(2e-9, 2e-9) and not slow.too_slow(0.5e-9, 0.5e-9)
    _t, v = wf.synthesize(slow.wave(200, 1.5e-9, 1.5e-9), slow.wave_period, 1024)
    assert np.ptp(v) == pytest.approx(1 / 3, abs=0.01)   # the ramps overlap for 0.5 of 1 ns


def test_random_data():
    act = own(100e6, "data")
    n = act.wave_count(5e9)
    t, v = wf.synthesize(act.wave(n, 1e-9, 2e-9), act.wave_period)
    assert (v.min(), v.max()) == pytest.approx((0.0, 1.0), abs=0.06)
    mid = np.interp((np.arange(127) + 0.9) * 10e-9, t, v)
    from fysa.sim.eye import prbs
    assert np.array_equal(mid > 0.5, prbs(7, 127) > 0)
    # Its power below 10 MHz against a long random pattern's.
    f = act.band_freqs(10e6)
    rng = np.random.default_rng(1)
    bits = rng.integers(0, 2, 1 << 16)
    spec = np.fft.rfft(np.repeat(bits, 4)) / (4 * len(bits))
    fl = np.arange(len(spec)) / (len(bits) * 10e-9)
    real = wf.band_rms(fl, spec, 1.0, 10e6)
    assert wf.band_rms(f, act.band(f, 1e-10, 1e-10), 1.0, 10e6) == pytest.approx(real, rel=0.04)
    # The supply current: the charge of each rising edge.
    prev = np.roll(bits, 1)
    train = np.zeros(4 * len(bits))
    train[::4] = (bits == 1) & (prev == 0)
    ispec = np.fft.rfft(train) / (len(bits) * 10e-9) * 10e-12
    real = wf.band_rms(fl, ispec, 1.0, 10e6)
    got = wf.band_rms(f, act.band_current(f, 1e-10, 1.0, 10e-12), 1.0, 10e6)
    assert got == pytest.approx(real, rel=0.04)


def test_different_periods_add_by_their_extremes():
    t1, t2 = np.arange(1000) * 1e-9 / 1000, np.arange(1000) * 7e-9 / 1000
    a, b = np.sin(2e9 * np.pi * t1), 0.5 * np.sin(2e9 / 7 * np.pi * t2)
    assert worst_peak([a, b]) == pytest.approx(1.5, abs=1e-4)
    t, v = overlay([(t1, a), (t2, b)])
    assert t[-1] < 7e-9 and np.max(np.abs(v)) == pytest.approx(1.5, abs=1e-4)
    assert overlay([(t1, a)])[1] is a


def test_many_lines_are_read_off_a_grid():
    few = Lines({"a": np.arange(100) * 1e6})
    assert few.grid is few.f
    f = np.arange(100_001) * 1e5
    many = Lines({"a": f, "b": np.array([0.0, 3e6])})
    assert len(many.grid) < 9000

    def rc(x):
        return np.exp(-2j * np.pi * x * 2e-9) / (1 + 2j * np.pi * x * 1e-7)
    assert many.of("a", rc(many.grid)) == pytest.approx(rc(f), abs=1e-3)
    assert many.of("b", rc(many.grid)) == pytest.approx(rc(np.array([0.0, 3e6])), abs=1e-3)


# --- three clocks --------------------------------------------------------------------

def three_clocks() -> DesignBuilder:
    """CLK_A and CLK_B from parts with IBIS models, CLK_C from one without,
    all beside the quiet line AIN."""
    b = DesignBuilder(stackup=four_layer_stackup())
    for k, net in enumerate(("CLK_A", "CLK_B", "CLK_C")):
        y = 10.0 * k
        b.part(f"U{k + 1}", "OSC", {"1": net, "9": "VCC"}, at=(0, y))
        b.part(f"U{k + 11}", "LOAD", {"2": net}, at=(40, y))
        b.track(net, (0, y), (40, y), width=0.15)
        x = 2.0 + 13 * k
        b.track("AIN", (x, y + 0.3), (x + 12, y + 0.3), width=0.15)
        if k < 2:
            b.track("AIN", (x + 12, y + 0.3), (x + 13, y + 10.3), width=0.15)
    b.part("U21", "AMP", {"1": "AIN"}, at=(2, 0.3))
    b.part("U22", "ADC", {"1": "AIN", "9": "VCC"}, at=(40, 20.3))
    return b


@pytest.fixture(scope="module")
def ibs(tmp_path_factory):
    p = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    prelayout_ibis.write(p)
    return p


def _drv(r_on: float) -> str:
    """The [Model] section of the synthetic driver, with transistors of *r_on*."""
    was = prelayout_ibis.R_ON
    prelayout_ibis.R_ON = r_on
    prelayout_ibis.waveform.cache_clear()
    try:
        text = prelayout_ibis.text()
    finally:
        prelayout_ibis.R_ON = was
        prelayout_ibis.waveform.cache_clear()
    return text[text.index("[Model]  drv\n"):text.index("[Model]  rcv\n")]


@pytest.fixture(scope="module")
def ibs2(ibs):
    """The driver offered at two strengths, 40 and 90 ohm, on pin 1."""
    text = ibs.read_text(encoding="latin-1")
    text = text.replace("1  OUT  drv\n", "1  OUT  pick\n").replace(
        "[Model Selector]  drv_sel", "[Model Selector]  pick\nSTRONG  Full drive\n"
        "WEAK  Low drive\n|\n[Model Selector]  drv_sel")
    more = _drv(40.0).replace("drv\n", "STRONG\n", 1) + _drv(90.0).replace("drv\n", "WEAK\n", 1)
    p = ibs.with_name("two.ibs")
    p.write_text(text.replace("[End]\n", more + "[End]\n"), encoding="latin-1")
    return p


@pytest.fixture(scope="module")
def design():
    board = three_clocks().board()
    project = tagged(["CLK_A", "CLK_B", "CLK_C"], ["AIN"])
    for u in ("U1", "U2", "U3"):
        project.set_pin_role(u, "1", PIN_DRIVER)
    return board, project, build_extended_nets(board)


def clocks(ibs, ibs2, pattern: str = "clock") -> ModelSet:
    return ModelSet(
        parts={"U1": {"ibis": str(ibs), "component": "SYNTH"},
               "U2": {"ibis": str(ibs2), "component": "SYNTH"}},
        drivers={"U3.1": DriverSetup(v_high_v=1.8, r_out_ohm=30.0, rise_ps=700.0,
                                     fall_ps=900.0).to_dict()},
        stimuli={"U1.1": {"rate_hz": 100e6, "pattern": pattern},
                 "U2.1": {"rate_hz": 25e6, "pattern": pattern},
                 "U3.1": {"rate_hz": 32.768e6, "pattern": pattern}},
        pin_ibis={"U2.1": "WEAK"})


def test_the_chosen_ibis_model(ibs2):
    ms = ModelSet(parts={"U2": {"ibis": str(ibs2), "component": "SYNTH"}})
    assert [n for n, _t in ms.ibis_choices("U2", "1")] == ["STRONG", "WEAK"]
    first = ms.pin_model("U2", "1", DRIVER, S)
    ms.pin_ibis["U2.1"] = "WEAK"
    second = ms.pin_model("U2", "1", DRIVER, S)
    assert "STRONG" in first.source and "WEAK" in second.source
    assert second.r_ohm > 1.5 * first.r_ohm
    ms.pin_ibis["U2.1"] = "GONE"                 # not in the file any more
    assert ms.pin_model("U2", "1", DRIVER, S) == first


def test_three_clocks_in_si(design, ibs, ibs2):
    board, project, x = design
    ms = clocks(ibs, ibs2)
    res = run_si(board, project, x, ["CLK_A", "CLK_B", "CLK_C"], settings=S, models=ms)
    nets = {r.net: r for r in res.nets}
    for name, hz in (("CLK_A", 100e6), ("CLK_B", 25e6), ("CLK_C", 32.768e6)):
        r = nets[name]
        assert r.activity.hz == hz and "clock" in r.activity.eye_text
        # The eye is the clock: high for half a cycle, then low for the other half.
        n = r.eye_spu
        cycle = r.eye_wave[20 * n:22 * n]
        assert r.eye.height_v > 0.5 * np.ptp(cycle)
        assert np.median(cycle[n // 2:n]) != pytest.approx(np.median(cycle[n + n // 2:]), abs=0.5)
    assert nets["CLK_C"].eye.level_one == pytest.approx(1.8, abs=0.1)
    assert "WEAK" in nets["CLK_B"].driver_model


def test_si_data_at_its_own_rate_is_the_settings_at_that_rate(design):
    board, project, x = design
    ms = ModelSet(stimuli={"U3.1": {"rate_hz": 80e6, "pattern": "data"}})
    a = simulate_net(board, project, x, "CLK_C", settings=S, models=ms)
    b = simulate_net(board, project, x, "CLK_C", settings=SimSettings(clock_hz=80e6))
    assert np.array_equal(a.eye_wave, b.eye_wave) and a.eye == b.eye


def test_accurate_runs_the_clock_with_the_chosen_model(design, ibs, ibs2):
    board, project, x = design
    ms = clocks(ibs, ibs2)
    lin = simulate_net(board, project, x, "CLK_B", settings=S, models=ms)
    acc = simulate_net_accurate(board, project, x, lin, settings=S, models=ms)
    n = acc.eye_spu
    w = acc.eye_wave[40 * n:]
    bits = [np.median(w[k * n + n // 2:(k + 1) * n]) for k in range(6)]
    assert all((p - q) * (q - r) < 0 for p, q, r in zip(bits, bits[1:], bits[2:], strict=False))
    assert acc.eye.height_v == pytest.approx(lin.eye.height_v, rel=0.15)


def noise(design, ms, s=S, supply=False):
    board, project, x = design
    scan = run_scan(board, project, xnets=x)
    res = run_noise(board, project, x, scan, settings=s, models=ms)
    assert not res.skipped
    if supply:
        return res, run_supply(board, project, x, scan, res, settings=s, models=ms)
    return res


def test_three_clocks_in_noise(design, ibs, ibs2):
    ms = clocks(ibs, ibs2)
    res, sup = noise(design, ms, supply=True)
    (v,) = res.victims
    assert len(v.aggressors) == 3 and "CLK_B 25 MHz clock" in res.own_stimuli()
    # Each is what it is when it runs alone; together their extremes add.
    solo = {}
    for a in v.aggressors:
        one = ModelSet.from_dict(ms.to_dict())
        one.stimuli = {k: d for k, d in ms.stimuli.items() if k == a.driver}
        solo[a.aggressor] = next(r for r in noise(design, one).victims[0].aggressors
                                 if r.aggressor == a.aggressor)
        assert a.peak_rx_v == pytest.approx(solo[a.aggressor].peak_rx_v, rel=0.01)
        assert a.inband_rms_v == pytest.approx(solo[a.aggressor].inband_rms_v, rel=0.01)
    peaks = [a.peak_rx_v for a in v.aggressors]
    assert max(peaks) < v.peak_rx_v <= sum(peaks) * (1 + 1e-9)
    assert np.max(np.abs(v.v_rx)) == pytest.approx(v.peak_rx_v, rel=1e-3)
    assert len(v.t) == len(v.v_rx) == len(v.v_victim)
    assert np.all(np.diff(v.spec_f) > 0) and len(v.spec_f) == len(v.spec_v)
    for hz in (100e6, 25e6, 32.768e6):
        assert np.min(np.abs(v.spec_f - hz)) < 1.0
    assert any("different frequencies" in n for n in v.notes)
    (b,) = sup.budgets
    assert any(ln.path == "supply" and ln.peak_v > 0 for ln in b.lines)


def test_the_settings_own_clock_set_on_every_driver_changes_nothing(design):
    s = SimSettings(pattern="clock", clock_hz=50e6)
    ms = ModelSet(stimuli={f"U{k}.1": {"rate_hz": 50e6, "pattern": "clock"} for k in (1, 2, 3)})
    (a, sa), (b, sb) = noise(design, ModelSet(), s, True), noise(design, ms, s, True)
    va, vb = a.victims[0], b.victims[0]
    assert np.array_equal(va.v_rx, vb.v_rx) and np.array_equal(va.spec_v, vb.spec_v)
    assert (va.peak_rx_v, va.inband_rms_v, va.rectified_v) == (
        vb.peak_rx_v, vb.inband_rms_v, vb.rectified_v)
    assert [ln.peak_v for ln in sa.budgets[0].lines] == [ln.peak_v for ln in sb.budgets[0].lines]
    assert not a.own_stimuli() and b.own_stimuli()


def test_data_and_a_slow_clock_in_noise(design):
    """Data at 200 Mb/s and a 32.768 kHz clock have too many lines to solve
    one by one; an edge couples as much as a clock's does."""
    base = {a.aggressor: a.peak_rx_v for a in noise(design, ModelSet()).victims[0].aggressors}
    ms = ModelSet(stimuli={"U1.1": {"rate_hz": 200e6, "pattern": "data"},
                           "U2.1": {"rate_hz": 32768.0, "pattern": "clock"}})
    res, sup = noise(design, ms, supply=True)
    got = {a.aggressor: a for a in res.victims[0].aggressors}
    assert got["CLK_B"].peak_rx_v == pytest.approx(base["CLK_B"], rel=0.05)
    assert 0.8 * base["CLK_A"] < got["CLK_A"].peak_rx_v < 2.5 * base["CLK_A"]
    assert got["CLK_A"].inband_rms_v > 0 and math.isfinite(res.victims[0].rectified_v)
    assert sup.budgets[0].peak_v > 0


# --- Channels, timing and What-if -------------------------------------------------------

def test_channel_takes_the_drivers_data_rate():
    from fysa.sim.channel import simulate_channel

    from .test_sim_channel import pair_board
    board = pair_board().board()
    pair = ["LNK_P", "LNK_N"]
    st = {"rate_hz": 655e6, "pattern": "data"}
    a = simulate_channel(board, ProjectFile(), pair, settings=S,
                         models=ModelSet(stimuli={"U1.1": st, "U1.2": st}))
    b = simulate_channel(board, ProjectFile(), pair, settings=SimSettings(data_rate_bps=655e6))
    assert a.data_rate == 655e6 and np.array_equal(a.eye_wave, b.eye_wave)
    st = {"rate_hz": 100e6, "pattern": "clock"}
    c = simulate_channel(board, ProjectFile(), pair, settings=S,
                         models=ModelSet(stimuli={"U1.1": st, "U1.2": st}))
    assert c.data_rate == S.data_rate_bps and any("100 MHz clock" in n for n in c.notes)


def test_round_trip_timing_uses_the_clocks_own_frequency():
    from .test_sim_si import bus_board
    b = bus_board().board()
    x = build_extended_nets(b)

    def margin(models, **kw):
        (bus,) = run_si(b, ProjectFile(), x, ["SCLK", "MISO"], settings=SimSettings(**kw),
                        models=models, eyes=0).buses
        return bus.round_trip_margin_s
    ms = ModelSet(stimuli={"U1.1": {"rate_hz": 20e6}})
    assert margin(ms) == pytest.approx(margin(ModelSet(), clock_hz=20e6))
    assert margin(ms) - margin(ModelSet()) == pytest.approx(15e-9)


def test_what_if_takes_the_stimulus(design, ibs, ibs2):
    board, project, x = design
    ms = clocks(ibs, ibs2)
    topo = topology_from_net(board, project, "CLK_B", settings=S, models=ms)
    assert topo.stimulus()["kind"] == "clock" and topo.stimulus()["clock_mhz"] == 25.0
    drv = next(b for b in topo.blocks if b.type == "driver")
    assert drv.p("ibis_model") == "WEAK"
    ms.stimuli["U2.1"] = {"rate_hz": 40e6, "pattern": "data"}
    st = topology_from_net(board, project, "CLK_B", settings=S, models=ms).stimulus()
    assert st["kind"] == "prbs" and st["bit_rate_mbps"] == 40.0
    assert topology_from_net(board, project, "CLK_B", settings=S,
                             models=ModelSet()).stimulus()["kind"] == "step"


# --- the page -----------------------------------------------------------------------------

def test_drivers_page(qapp, tmp_path, design, ibs, ibs2):  # noqa: F811
    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    board, _p, _x = design
    w = FysaWindow()
    w.show()
    w.show_loaded(tmp_path / "clocks.PrjPcb", board,
                  tagged(["CLK_A", "CLK_B", "CLK_C"], ["AIN"]), build_copper(board))
    w.tabs.setCurrentWidget(w.sim_setup)
    page = w.sim_setup.drivers
    w.sim_setup.pages.setCurrentWidget(page)
    qapp.processEvents()

    def row(name: str) -> list[str]:
        r = next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).text() == name)
        return [page.table.item(r, c).text() for c in range(page.table.columnCount())]
    assert "assumed" in row("CLK_A")[1] and row("CLK_A")[3] == "50 MHz (settings)"

    def rate(name: str, mhz: str, pattern: str = "clock") -> None:
        page.show_signal(name)
        page.driver.setCurrentIndex(1)
        qapp.processEvents()
        page.panel.pattern.setCurrentIndex(page.panel.pattern.findData(pattern))
        page.panel.rate.setText(mhz)
        page.panel._on_sends()
        qapp.processEvents()
    # Two clocks with IBIS models and speeds of their own.
    page.show_signal("CLK_A")
    page.set_ibis("U1", str(ibs), "SYNTH")
    page.set_ibis("U2", str(ibs2), "SYNTH")
    rate("CLK_A", "100")
    rate("CLK_B", "25")
    assert page.panel.ibis.count() == 2
    page.panel.ibis.setCurrentIndex(1)
    # The third by hand.
    rate("CLK_C", "32.768")
    page.panel.use.setChecked(True)
    for key, text in (("v_high_v", "1.8"), ("rise_ps", "700"), ("fall_ps", "900"),
                      ("r_out_ohm", "30")):
        page.panel.edits[key].setText(text)
        page.panel._on_edit()
    qapp.processEvents()
    want = clocks(ibs, ibs2)
    got = ModelSet.from_dict(w.project.models)
    assert got.stimuli == want.stimuli and got.pin_ibis == want.pin_ibis
    assert got.parts == want.parts and got.drivers == want.drivers
    assert row("CLK_B")[1] == "U2.1" and "WEAK" in row("CLK_B")[2]
    assert row("CLK_C")[3:5] == ["32.768 MHz", "Clock"]
    # What can't be used is not saved, and too slow an edge is pointed out.
    rate("CLK_C", "fast")
    assert "Not saved" in page.panel.problem.text()
    rate("CLK_C", "2000")
    assert "too slow" in page.panel.problem.text()
    rate("CLK_C", "32.768")
    # A receiver's load, and the other pages keep everything.
    page.rx.item(0, 4).setText("8")
    qapp.processEvents()
    assert w.project.models["pins"]["U13.2"]["c"] == pytest.approx(8e-12)
    w.sim_setup.part_edit.setText("U22")
    w.sim_setup._add_part()
    after = ModelSet.from_dict(w.project.models)
    assert after.stimuli == want.stimuli and "U13.2" in after.pins and "U1" in after.parts
    # It survives the project file.
    w.project.save(tmp_path / "a.fysa")
    back = ModelSet.from_dict(ProjectFile.load(tmp_path / "a.fysa").models)
    assert back.stimuli == want.stimuli and back.pin_ibis == want.pin_ibis
    # Back to the settings.
    rate("CLK_C", "", "")
    assert "U3.1" not in w.project.models["stimuli"]
    page.only_set.setChecked(True)
    shown = [page.table.item(r, 0).text() for r in range(page.table.rowCount())
             if not page.table.isRowHidden(r)]
    assert shown == ["CLK_A", "CLK_B", "CLK_C"]
    page.driver.setCurrentIndex(0)
    qapp.processEvents()
    assert w.project.pin_role("U3", "1") is None
    # The Board tab shows the same settings.
    w.select("CLK_A")
    assert w.driver_panel.pin == ("U1", "1") and w.driver_panel.rate.text() == "100"
    w.close()
