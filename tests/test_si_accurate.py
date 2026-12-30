"""The Signal Integrity tab's Accurate run: a routed net with its full IBIS tables."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.sim.si import simulate_net
from fysa.sim.si_accurate import run_accurate_nets, simulate_net_accurate
from fysa.xnets import build_extended_nets

from . import prelayout_ibis
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

SETTINGS = SimSettings(clock_hz=50e6, v_io=1.8, losses=False)


@pytest.fixture(scope="module")
def routed(tmp_path_factory):
    """A 150 mm line from the synthetic IBIS driver to its receiver, one
    with a 50 ohm pull-up to 1.8 V at the far end, one with no models, and a
    thin (high impedance) one that rings into the receiver's clamps."""
    ibs = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    prelayout_ibis.write(ibs)
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "TX", {"1": "DATA"}, at=(0, 0))
    b.part("U2", "RX", {"2": "DATA"}, at=(150, 0))
    b.track("DATA", (0, 0), (150, 0), width=0.15)
    b.part("U3", "TX", {"1": "PULLED"}, at=(0, 20))
    b.part("U4", "RX", {"2": "PULLED"}, at=(150, 20))
    b.part("R1", "50", {"1": "PULLED", "2": "+1V8"}, at=(150, 20))
    b.track("PULLED", (0, 20), (150, 20), width=0.15)
    b.part("U5", "TX", {"1": "PLAIN"}, at=(0, 40))
    b.part("U6", "RX", {"2": "PLAIN"}, at=(150, 40))
    b.track("PLAIN", (0, 40), (150, 40), width=0.15)
    b.part("U7", "TX", {"1": "THIN"}, at=(0, 60))
    b.part("U8", "RX", {"2": "THIN"}, at=(150, 60))
    b.track("THIN", (0, 60), (150, 60), width=0.06)
    board = b.board()
    part = {"ibis": str(ibs), "component": "SYNTH"}
    return board, build_extended_nets(board), {u: dict(part) for u in ("U1", "U2", "U3", "U4", "U7", "U8")}


def _both(routed, net, driver, *, parts=None, pins=None, corner="typ", settings=SETTINGS):
    board, x, all_parts = routed
    m = ModelSet(parts=all_parts if parts is None else parts, pins=pins or {})
    lin = simulate_net(board, ProjectFile(), x, net, settings=settings, models=m, driver=driver)
    return lin, simulate_net_accurate(board, ProjectFile(), x, lin, settings=settings, models=m,
                                      corner=corner)


def test_agrees_with_what_if(routed):
    """The same net through Open in SI Lab and its Accurate engine, where
    the clamps (from 2.1 V) hold the peak below the linear one."""
    from fysa.prelayout.from_board import topology_from_net
    from fysa.prelayout.run import simulate
    board, x, parts = routed
    unclamped = SimSettings(clock_hz=50e6, v_io=1.8, losses=False, rx_clamps=False)
    lin, acc = _both(routed, "THIN", ("U7", "1"), settings=unclamped)
    topo = topology_from_net(board, ProjectFile(), "THIN", settings=SETTINGS,
                             models=ModelSet(parts=parts))
    topo.settings["stimulus"]["window_ns"] = 200.0
    (case,) = simulate(topo, engine="accurate", corner="typ").cases
    assert case.error is None, case.error
    wave = next(p.v for k, p in case.probes.items() if k.startswith("U8") and k.endswith(".in"))
    ours = acc.waves["U8.2"]
    assert 2.1 < float(ours.max()) < float(lin.waves["U8.2"].max()) - 0.03
    assert float(ours.max()) == pytest.approx(float(wave.max()), abs=0.01)
    assert float(ours[-1]) == pytest.approx(1.8, abs=0.01)
    assert acc.worst_overshoot > 0.02


def test_full_tables_agree_with_the_linear_run_where_nothing_clamps(routed):
    """The synthetic driver is 40 ohm throughout, so with an ideal receiver
    and a loaded, unclamped line both runs are the same circuit."""
    parts = {"U1": routed[2]["U1"]}
    s = SimSettings(clock_hz=50e6, v_io=1.8, losses=False, rx_clamps=False)
    lin, acc = _both(routed, "DATA", ("U1", "1"), parts=parts, settings=s)
    (a,), (b,) = lin.receivers, acc.receivers
    assert b.overshoot == pytest.approx(a.overshoot, abs=0.04)
    assert b.flight_s == pytest.approx(a.flight_s, abs=0.1e-9)
    # Drawn together: both waveforms pass half swing at the same time.
    n = len(lin.t) // 2
    t_lin = np.interp(0.9, lin.waves["U2.2"][:200], lin.t[:200])
    i = int(np.argmax(acc.waves["U2.2"] >= 0.9))
    assert acc.t[i] == pytest.approx(t_lin, abs=0.15e-9) and n > 200
    assert acc.eye is not None and acc.eye.height_v == pytest.approx(lin.eye.height_v, abs=0.15)
    assert any("kept linear" in x for x in acc.notes)


def test_a_pull_up_goes_to_its_supply(routed):
    """R1 (50 ohm to +1V8) against the 40 ohm driver: the low level is
    1.8 x 40 / 90 V, not 0 V."""
    _lin, acc = _both(routed, "PULLED", ("U3", "1"))
    w = acc.waves["U4.2"]
    assert float(w[0]) == pytest.approx(0.8, abs=0.03)
    assert float(w[-1]) == pytest.approx(1.8, abs=0.02)


def test_corners_and_a_pin_override(routed):
    from fysa.prelayout.from_board import net_topology
    board, x, parts = routed
    m = ModelSet(parts=parts, pins={"U2.2": {"c": 3e-12}})
    topo, blocks = net_topology(board, ProjectFile(), "DATA", settings=SETTINGS, models=m,
                                driver=("U1", "1"))
    rx = topo.block(blocks[("U2", "2")])
    assert rx.p("source") == "ideal" and rx.p("c_in_pf") == pytest.approx(3.0)
    assert topo.block(blocks[("U1", "1")]).p("source") == "ibis"
    for corner in ("min", "max"):
        assert _both(routed, "DATA", ("U1", "1"), corner=corner)[1].corner == corner


def test_a_net_without_ibis_is_listed_not_run(routed):
    board, x, _parts = routed
    m = ModelSet()
    lin = simulate_net(board, ProjectFile(), x, "PLAIN", settings=SETTINGS, models=m,
                       driver=("U5", "1"))
    run = run_accurate_nets(board, ProjectFile(), x, [lin], settings=SETTINGS, models=m)
    assert not run.nets and "no pin has an IBIS model" in run.skipped[0]


def test_the_accurate_verdict_is_reported(routed):
    from fysa.report.sim_sections import si_sections
    from fysa.sim.si import SIResult
    lin, acc = _both(routed, "DATA", ("U1", "1"))
    res = SIResult(nets=[lin], buses=[], stubs=[], settings=SETTINGS)
    before = si_sections(res)[0][0]
    assert "Accurate overshoot" not in before.columns
    lin.accurate = acc
    assert lin.needs_attention == acc.flagged
    nets = si_sections(res)[0][0]
    assert nets.columns[-1] == "Accurate overshoot" and len(nets.rows[0]) == len(nets.columns)


def test_the_si_tab_runs_it(routed, tmp_path):
    """Run Accurate on the selected net: both results in the table and on the
    plot; a setup change puts it out of reach until the check is run again."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    app = QApplication.instance() or QApplication([])
    board, _x, parts = routed
    w = FysaWindow()
    w.show()
    project = ProjectFile()
    project.models = {"parts": parts}
    project.sim_settings = {"clock_hz": 50e6, "v_io": 1.8}
    w.show_loaded(tmp_path / "synthetic.PrjPcb", board, project, build_copper(board))
    tab = w.si_tab
    assert not tab.accurate_btn.isEnabled()
    tab.patterns.setText("DATA, PLAIN")
    tab.run()
    assert tab.wait(120), tab.status.text()
    assert tab.accurate_btn.isEnabled()
    tab.nets.select_keys(["DATA", "PLAIN"])
    assert sorted(tab.nets.selected_keys()) == ["DATA", "PLAIN"]
    before = len(tab.wave_plot.traces)
    tab.run_accurate()
    assert tab.wait(120), tab.status.text()
    assert "1 net run" in tab.status.text() and "PLAIN" in tab.status.text()
    assert sorted(tab.nets.selected_keys()) == ["DATA", "PLAIN"]
    net = next(r for r in tab.result.nets if r.net == "DATA")
    assert net.accurate is not None
    tab.nets.select_keys(["DATA"])
    app.processEvents()
    assert len(tab.wave_plot.traces) >= 2 and before
    assert any("Accurate, typical" in tr.name for tr in tab.wave_plot.traces)
    assert tab.statuses()["DATA"] == ("WARN" if net.accurate.flagged else "PASS")
    shot = os.environ.get("FYSA_SHOT")
    if shot:
        w.resize(1700, 1000)
        w.tabs.setCurrentWidget(tab)
        for _ in range(20):
            app.processEvents()
        w.grab().save(shot)
    w._mark_results_stale()
    tab.set_stale(True)
    assert not tab.accurate_btn.isEnabled()
    w.close()
