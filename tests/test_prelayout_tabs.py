"""The What-if window's tabs: Schematic, Messages, Settings (What-if's own)
and Help."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def win(qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    yield w
    w.setWindowModified(False)
    w.undo.setClean()
    w.close()


def test_tabs_and_help(win):
    labels = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    assert labels == ["Schematic", "Messages", "Settings", "Help"]
    win.show_help()                                       # F1
    assert win.tabs.currentIndex() == win._tab_help
    titles = [t for t, _ in win.help_tab.sections]
    assert titles[0] == "Getting started" and "Blocks" in titles and "Running" in titles
    win.edit_stimulus()                                   # the toolbar's Stimulus button
    assert win.tabs.currentIndex() == win._tab_settings
    st = win.settings_tab                                 # open on its page
    assert st.stack.currentWidget().isAncestorOf(st.kind)


def test_settings_tab_shows_and_changes_the_topology(win):
    st = win.settings_tab
    assert st.engine.currentData() == "live" and st.per_edge.value() == 12
    assert st.kind.currentText() == "prbs" and st.rate.text() == "800"
    # Only What-if settings, a page each: no board-mode groups.
    from fysa.viewer.page_list import STATUS_ROLE

    def status(key: str) -> str:
        return st.pages.item(st.page_keys().index(key)).data(STATUS_ROLE)

    assert [st.pages.item(i).text() for i in range(st.pages.count())] == [
        "Appearance", "Waveform readout", "Simulation", "Stimulus", "Editing", "IBIS models"]
    for key, widgets in (("appearance", [st.theme, st.scheme]),
                         ("readout", [st.readout_digits, st.voltage_unit]),
                         ("simulation", [st.engine, st.corner, st.max_runs, st.per_edge,
                                         st.max_samples, st.ami]),
                         ("stimulus", [st.kind, st.rate, st.order, st.nbits, st.clock,
                                       st.pattern, st.window_ns]),
                         ("editing", [st.autorun, st.delay])):
        page = st.stack.widget(st.page_keys().index(key))
        assert all(page.isAncestorOf(w) for w in widgets)
    assert status("simulation") == "live, typ" and status("stimulus") == "prbs, 800 Mb/s"
    st.per_edge.setValue(20)
    st.per_edge.editingFinished.emit()
    assert win.topo.setting("samples_per_edge") == 20
    st.rate.setText("1600")
    st.rate.editingFinished.emit()
    assert win.topo.stimulus()["bit_rate_mbps"] == 1600.0
    assert win.wait_idle(60000)
    assert win.result.cases[0].ui_s == pytest.approx(1 / 1.6e9)
    win.undo.undo()
    assert win.topo.stimulus()["bit_rate_mbps"] == 800.0
    assert st.rate.text() == "800"                        # the tab follows undo
    st.rate.setText("fast")
    st.rate.editingFinished.emit()
    assert win.topo.stimulus()["bit_rate_mbps"] == 800.0  # not applied
    assert "border" in st.rate.styleSheet()
    assert status("stimulus") == "check values"           # seen from any page
    st.rate.setText("800")
    st.rate.editingFinished.emit()
    assert status("stimulus") == "prbs, 800 Mb/s"


def test_toolbar_and_settings_agree(win):
    win.engine_combo.setCurrentIndex(win.engine_combo.findData("accurate"))
    assert win.settings_tab.engine.currentData() == "accurate"
    win.settings_tab.corner.setCurrentIndex(win.settings_tab.corner.findData("all"))
    assert win.topo.setting("corner") == "all"
    assert win.corner_combo.currentData() == "all"


def test_ami_off_in_settings(qapp, tmp_path):
    from fysa.prelayout.netlist import build
    from fysa.prelayout.topology import Topology

    from . import prelayout_ibis
    f = tmp_path / "synth.ibs"
    prelayout_ibis.write(f)
    t = Topology.from_dict({
        "settings": {"ami_enabled": False},
        "blocks": [{"id": "U1", "type": "driver", "params": {"diff": True}},
                   {"id": "U2", "type": "receiver", "params": {
                       "diff": True, "source": "ibis", "ibis_file": str(f),
                       "ibis_model": "lvds_in", "package": "none"}}],
        "wires": [["U1.out", "U2.in"]]})
    net = build(t)
    assert net.receivers[0].ami_lib is None
    assert any("off in Settings" in n for n in net.notes)


def test_live_autorun_can_be_turned_off(win):
    st = win.settings_tab
    st.autorun.setChecked(False)
    try:
        before = win._gen
        win._on_param("T1", "length_mm", 222.0)
        assert win.wait_idle(5000)
        assert win._gen == before                         # no automatic run
        win.run()
        assert win.wait_idle(60000) and win._gen == before + 1
    finally:
        st.autorun.setChecked(True)


def test_messages_tab_holds_problems_and_the_log(win):
    import logging
    win._on_param("T1", "zcomm_ohm", 10.0)
    logging.getLogger("fysa.test").warning("a log line")
    from .test_messages_tab import _wait_for
    from PySide6.QtWidgets import QApplication
    _wait_for(QApplication.instance(), lambda: "a log line" in win.messages.messages_text())
    text = win.messages.messages_text()
    assert "ERROR T1: common-mode impedance" in text and "a log line" in text
