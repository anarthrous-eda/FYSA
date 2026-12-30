"""The Signal Integrity tab on a net with several receivers: an eye at each,
both edges, and which receiver the table and the graphs are about."""
from __future__ import annotations

import os

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.sim.si import judge_masks, run_si, simulate_net
from fysa.sim.si_accurate import simulate_net_accurate
from fysa.xnets import build_extended_nets

from . import prelayout_ibis
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

#: Fast enough for the two receivers' eyes to differ.
FAST = SimSettings(clock_hz=400e6, v_io=1.8, driver_r_ohm=20.0, rise_s=0.3e-9)


def two_receivers(order=("U2", "U3")):
    """SCLK from U1 to U2 half way along and U3 at the end; PLAIN has one."""
    b = DesignBuilder(stackup=four_layer_stackup())
    at = {"U2": 40, "U3": 150}
    b.part("U1", "TX", {"1": "SCLK"}, at=(0, 0))
    for u in order:
        b.part(u, "RX", {"2": "SCLK"}, at=(at[u], 0))
    b.track("SCLK", (0, 0), (40, 0), width=0.15)
    b.track("SCLK", (40, 0), (150, 0), width=0.15)
    b.part("U5", "TX", {"1": "PLAIN"}, at=(0, 40))
    b.part("U6", "RX", {"2": "PLAIN"}, at=(60, 40))
    b.track("PLAIN", (0, 40), (60, 40), width=0.15)
    return b.board()


def _run(board, **kwargs):
    kwargs.setdefault("settings", FAST)
    return simulate_net(board, ProjectFile(), build_extended_nets(board), "SCLK",
                        driver=("U1", "1"), **kwargs)


def test_an_eye_at_every_receiver_and_the_smallest_is_the_nets():
    a = _run(two_receivers())
    b = _run(two_receivers(("U3", "U2")))
    assert set(a.eyes) == {"U2.2", "U3.2"} and list(b.eyes) == ["U3.2", "U2.2"]
    heights = {k: e.metrics.height_v for k, e in a.eyes.items()}
    assert abs(heights["U2.2"] - heights["U3.2"]) > 0.01
    # The order of the parts does not choose the eye.
    assert a.eye_pin == b.eye_pin == min(heights, key=heights.get)
    assert a.eye.height_v == pytest.approx(b.eye.height_v) == min(heights.values())
    assert a.eye_wave is a.eyes[a.eye_pin].wave


def test_an_eye_that_cannot_be_measured_is_the_worst():
    r = _run(two_receivers())
    other = next(k for k in r.eyes if k != r.eye_pin)
    r.eyes[other].metrics = None
    assert r.eye_pin == other and r.eye is None and r.eye_wave.size


def test_the_mask_margin_is_the_least_of_the_receivers():
    r = _run(two_receivers())
    judge_masks([r], SimSettings.from_dict(vars(FAST) | {
        "eye_mask": "custom", "mask_x1_ui": 0.2, "mask_x2_ui": 0.3, "mask_inner_v": 0.2}))
    margins = {k: e.mask.margin_pct for k, e in r.eyes.items()}
    assert len(margins) == 2
    assert r.mask_pin == min(margins, key=margins.get)
    assert r.mask.margin_pct == min(margins.values())


def test_the_falling_edge_mirrors_a_symmetric_drivers_rising_one():
    r = _run(two_receivers(), settings=SimSettings(clock_hz=10e6, driver_r_ohm=20.0,
                                                   rx_clamps=False))
    n = len(r.t) // 2
    t = r.t[:n // 2]
    for v in r.waves.values():
        up = np.interp(t, r.t, v)
        down = np.interp(t + r.fall_start_s, r.t, v)
        settled = float(v[n - 1])
        assert np.abs(up + down - settled).max() < 0.01 * settled


def test_the_driver_says_whether_it_was_inferred():
    board = two_receivers()
    x = build_extended_nets(board)
    project = ProjectFile()
    r = simulate_net(board, project, x, "PLAIN", settings=FAST)
    assert r.driver_inferred
    project.set_pin_role(*r.driver_pin, "driver")
    again = simulate_net(board, project, x, "PLAIN", settings=FAST)
    assert again.driver == r.driver and not again.driver_inferred


def test_run_si_keeps_every_receivers_eye():
    board = two_receivers()
    res = run_si(board, ProjectFile(), build_extended_nets(board), ["SCLK", "PLAIN"],
                 settings=FAST)
    assert {r.net: len(r.eyes) for r in res.nets} == {"SCLK": 2, "PLAIN": 1}


@pytest.fixture(scope="module")
def ibis(tmp_path_factory):
    path = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    prelayout_ibis.write(path)
    return {u: {"ibis": str(path), "component": "SYNTH"} for u in ("U1", "U2", "U3")}


def test_accurate_has_every_eye_and_both_edges(ibis):
    board = two_receivers()
    s = SimSettings(clock_hz=50e6, v_io=1.8, losses=False)
    m = ModelSet(parts=ibis)
    lin = _run(board, settings=s, models=m)
    acc = simulate_net_accurate(board, ProjectFile(), build_extended_nets(board), lin,
                                settings=s, models=m)
    assert set(acc.eyes) == set(acc.waves) == set(acc.waves_falling) == {"U2.2", "U3.2"}
    assert acc.eye.height_v == min(e.metrics.height_v for e in acc.eyes.values())
    for pin, down in acc.waves_falling.items():
        up = acc.waves[pin]
        assert len(up) == len(down) == len(acc.t)
        assert up[0] < 0.1 < 1.7 < up[-1] and down[-1] < 0.1 < 1.7 < down[0]


@pytest.fixture
def window(ibis, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    app = QApplication.instance() or QApplication([])
    board = two_receivers()
    w = FysaWindow()
    w.resize(1640, 1050)
    w.show()
    project = ProjectFile()
    project.models = {"parts": ibis}
    project.sim_settings = {"clock_hz": 50e6, "v_io": 1.8}
    w.show_loaded(tmp_path / "synthetic.PrjPcb", board, project, build_copper(board))
    w.tabs.setCurrentWidget(w.si_tab)
    w.si_tab.patterns.setText("SCLK, PLAIN")
    w.si_tab.run()
    assert w.si_tab.wait(120), w.si_tab.status.text()
    app.processEvents()
    yield w
    w.close()


def _shot(w, name):
    folder = os.environ.get("FYSA_SHOTS")
    if folder:
        from PySide6.QtWidgets import QApplication
        for _ in range(20):
            QApplication.processEvents()
        w.grab().save(os.path.join(folder, name + ".png"))


def _names(tab):
    return [tr.name for tr in tab.wave_plot.traces]


def test_the_tab_names_and_picks_receivers_and_edges(window):
    from fysa.viewer.sim_tabs import SI_COLUMNS
    tab = window.si_tab
    col = SI_COLUMNS.index("Receiver")
    cells = {tab.nets.table.item(i, 0).text(): tab.nets.table.item(i, col)
             for i in range(tab.nets.table.rowCount())}
    assert cells["SCLK"].text() == "U2.2 +1" and "U3.2" in cells["SCLK"].toolTip()
    assert cells["PLAIN"].text() == "U6.2"
    tab.nets.select_keys(["PLAIN"])
    assert not tab.receiver.isEnabled() and tab.receiver.currentData() == "U6.2"
    assert tab.wave_plot.title.text() == \
        "PLAIN · Rising edge · Driver U5.1 (inferred) → Receiver U6.2"
    assert "Eye at receiver U6.2 ·" in tab.eye_plot.title.text()

    tab.nets.select_keys(["SCLK"])
    net = next(r for r in tab.result.nets if r.net == "SCLK")
    assert tab.receiver.isEnabled() and tab.receiver.currentText() == "All 2 receivers"
    assert _names(tab) == ["U2.2 (receiver)", "U3.2 (receiver)"]
    assert f"Eye at receiver {net.eye_pin} (smallest of 2)" in tab.eye_plot.title.text()
    _shot(window, "all")

    picked = []
    tab.netPicked.connect(picked.append)
    other = next(k for k in net.eyes if k != net.eye_pin)
    tab.receiver.setCurrentIndex(tab.receiver.findData(other))
    assert _names(tab) == [f"{other} (receiver)"]
    assert tab.wave_plot.title.text().endswith(f"→ Receiver {other}")
    assert f"Eye at receiver {other} ·" in tab.eye_plot.title.text()

    tab.edge.setCurrentIndex(tab.edge.findData("falling"))
    y = tab.wave_plot.traces[0].y
    assert y[0] > 1.7 and abs(y[-1]) < 0.1 and "Falling edge" in tab.wave_plot.title.text()
    tab.edge.setCurrentIndex(tab.edge.findData("both"))
    assert _names(tab) == [f"{other} (receiver) ↑", f"{other} (receiver) ↓"]
    _shot(window, "both")
    assert not picked                    # the board's selection is left alone
    tab.refresh_mask()                   # the same net again keeps the receiver
    assert tab.receiver.currentData() == other
    tab.nets.select_keys(["PLAIN"])
    tab.nets.select_keys(["SCLK"])       # another net starts from all of them
    assert tab.receiver.currentData() is None
    tab.clear()
    assert not tab.receiver.count() and not tab.receiver.isEnabled()


def test_accurate_says_what_it_did_not_run(window):
    from fysa.viewer.fypa_copies.toast import _Toast
    tab = window.si_tab
    summary = tab.status.text()

    def cards():
        return [c.label.text() for c in window.statusBar()._extra
                if isinstance(c, _Toast) and c.warning]

    tab.nets.select_keys(["PLAIN"])
    for _ in range(2):                   # the same warning is one card
        tab.run_accurate()
        assert tab.wait(120)
    assert tab.status.text() == summary and len(cards()) == 1
    assert cards()[0].startswith("Accurate didn't run on PLAIN: no pin has an IBIS model")
    _shot(window, "toast")
    tab.nets.select_keys(["SCLK", "PLAIN"])
    tab.run_accurate()
    assert tab.wait(120)
    assert tab.status.text() == summary and "SCLK" not in cards()[0]
    assert window.statusBar().currentMessage() == "Accurate finished on 1 net."
    tab.nets.select_keys(["SCLK"])
    tab.edge.setCurrentIndex(tab.edge.findData("both"))
    assert sum("Accurate, typical" in n for n in _names(tab)) == 4
    _shot(window, "accurate")
    tab.nets.table.clearSelection()
    tab.run_accurate()
    assert "select one or more nets" in cards()[-1]


def test_the_key_row_fits_its_text(window):
    """The y and g of "Density · log" were cut off by a fixed row height."""
    from PySide6.QtWidgets import QToolButton
    tab = window.si_tab
    for plot in (tab.wave_plot, tab.eye_plot):
        buttons = [b for b in plot.key.findChildren(QToolButton) if b.text() and b.isVisible()]
        assert buttons
        for b in buttons:
            assert b.height() >= b.sizeHint().height(), b.text()
