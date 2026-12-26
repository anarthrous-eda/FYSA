"""What-if probe identities, graph links, browser visibility and pinning."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.run import Case, CaseResult, Probe, RunResult
from fysa.viewer import prefs
from fysa.viewer.prelayout.results import ResultsPanel


def run() -> RunResult:
    t = np.linspace(0, 4e-9, 20)
    y = np.sin(t * 1e9)
    result = RunResult("Channel", "live", "step")
    for corner in ("typ", "min"):
        probes = {"T3.a": Probe("T3.a", y),
                  "T3.b": Probe("T3.b", y / 2),
                  "RX.in": Probe("RX.in", y, True, y / 2, -y / 2)}
        result.cases.append(CaseResult(Case(corner), t, probes))
    return result


@pytest.fixture
def panel(monkeypatch):
    options = {}
    monkeypatch.setattr(prefs, "view_option", lambda key, default=False: options.get(key, default))
    monkeypatch.setattr(prefs, "save_view_option", options.__setitem__)
    app = QApplication.instance() or QApplication([])
    p = ResultsPanel()
    p.resize(1080, 350)
    p.show()
    p.set_result(run(), {}, ["RX.in"])
    p.set_focus(["T3.a", "T3.b"])
    app.processEvents()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def test_probe_identity_and_visible_colours(panel):
    chart = panel.wave_plot
    assert panel.probe_colours["T3.a"] != panel.probe_colours["T3.b"]
    assert panel.probe_colours["T3.a"] == chart.trace_colour(0)
    assert panel.probe_colours["T3.b"] == chart.trace_colour(1)
    colours = []
    panel.probe_colours_changed.connect(colours.append)
    panel.set_case(1)
    assert colours[-1] == {"T3.a": chart.trace_colour(2), "T3.b": chart.trace_colour(3)}
    chart.solo_trace(0)
    assert colours[-1] == {"T3.a": chart.trace_colour(0)}
    chart.solo_trace(0)
    assert len(colours[-1]) == 2
    panel.clear()
    assert colours[-1] == {}


def test_bidirectional_links_follow_comparison_legs_and_cases(panel):
    chart = panel.wave_plot
    panel.set_baseline(run())
    panel.set_focus(["RX.in", "T3.a"])
    panel.pair_mode.setCurrentIndex(1)
    # A and B each have three traces per receiver leg group plus one line pin.
    assert len(chart.traces) == 16
    seen = []
    panel.probe_hovered.connect(seen.append)
    for i in (1, 6, 12, 15, -1):
        chart.trace_hovered.emit(i)
    assert seen == ["RX.in", "T3.a", "RX.in", "T3.a", ""]
    panel.set_hovered_probe("T3.a")
    assert chart._highlighted == {6, 7, 14, 15}
    panel.set_hovered_probe("")
    assert chart._highlighted == set()


def test_browser_groups_search_and_pin_across_edits(panel):
    tree = panel.focus_list
    item = tree.leaves["T3.b"]
    assert item.parent().text() == "T3"
    assert not item.icon().isNull()
    panel.search.setText("t3.B")
    assert tree.isRowHidden(0, item.parent().index())
    assert not tree.isRowHidden(1, item.parent().index())
    panel.search.clear()
    pin = item.index().siblingAtColumn(1)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualRect(pin).center())
    assert panel.pinned == {"T3.b"}
    panel.set_focus(["RX.in"])
    assert panel._checked() == ["RX.in", "T3.b"]
    panel.clear(keep_checks=True)
    panel.set_result(run(), {}, ["RX.in"])
    panel.set_focus(["T3.a"])
    assert panel._checked() == ["T3.a", "T3.b"]
    panel.focus_list.leaves["T3.b"].setCheckState(Qt.CheckState.Unchecked)
    assert not panel.pinned
    assert panel.probe_list.checked() == ["RX.in"]
    assert panel._checked() == ["T3.a"]
    tree.setCurrentIndex(tree.leaves["T3.a"].index())
    QTest.keyClick(tree, Qt.Key.Key_P)
    assert panel.pinned == {"T3.a"}
    panel.clear()
    assert not panel.pinned


def test_browser_can_be_reopened_after_auto_collapse(panel):
    panel.auto_hide.setChecked(True)
    assert panel.browser.isHidden()
    assert panel.signals_button.isVisible()
    panel.signals_button.click()
    assert panel.browser.isVisible()
    panel.set_focus(["RX.in"])
    assert panel.browser.isHidden()
    panel.set_focus([])
    assert panel.browser.isVisible()
    panel.signals_button.click()
    panel.set_focus(["T3.b"])
    panel.set_focus([])
    assert panel.browser.isHidden()
    panel.tabs.setCurrentIndex(1)
    assert not panel.signals_button.isVisible()
    panel.tabs.setCurrentIndex(0)
    assert panel.signals_button.isVisible()
