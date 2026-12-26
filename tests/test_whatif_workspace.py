"""Native Draft / Probe / Compare workflows with the actual What-if solver."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.run import Case, CaseResult, Probe
from fysa.prelayout.templates import cmos, lvds, multidrop
from fysa.prelayout.topology import Sweep
from fysa.viewer.prelayout import settings_tab
from fysa.viewer.prelayout.measurements import crossing_delay, measure_pin
from fysa.viewer.prelayout.window import PrelayoutWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, monkeypatch):
    monkeypatch.setattr(settings_tab, "live_autorun", lambda: True)
    monkeypatch.setattr(settings_tab, "live_delay_ms", lambda: 50)
    w = PrelayoutWindow()
    w.set_topology(multidrop(), path=None)
    w.show()
    yield w
    w.undo.setClean()
    w.setWindowModified(False)
    w.close()


def test_live_compare_from_canvas_and_back(win):
    bar = win.workspace
    assert win.mode == "Draft" and win.results.isHidden()
    assert not bar.buttons["Compare"].isEnabled()
    assert win.wait_idle() and win.mode == "Probe"
    assert not win.results.isHidden()
    original = win.result
    bar.buttons["Compare"].click()
    assert original is win.baseline and win.mode == "Compare"
    win.scene.select_block("S2")
    assert bar.edit.param.currentData() == "length_mm"
    assert win.receiver_panel.active == "U3"
    assert win.results.focus == ["S2.a", "S2.b"]  # always match physical pin names
    bar.edit.value.setText("0.3 m")
    QTest.keyClick(bar.edit.value, Qt.Key.Key_Return)
    assert win.topo.block("S2").p("length_mm") == pytest.approx(300)
    assert win.result is None and win.scene.blocks["U2"].badge is None
    assert not win.results.wave_plot.traces
    assert win.wait_idle() and win.baseline is original
    assert win.scene.blocks["U2"].badge == ("FAIL -36 mV", False)
    assert "S2" in win.receiver_panel.note.text()
    panel = win.receiver_panel
    item = panel.rows.topLevelItem(0)
    assert item and item.text(0) == "U2" and item.text(1) == "FAIL"
    QTest.mouseClick(panel.rows.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.rows.visualItemRect(item).center())
    assert panel.active == "U2" and win.scene.selected_block_ids() == ["U2"]
    assert float(panel.cells[1, 1].text()) == pytest.approx(281.1)
    assert float(panel.cells[1, 3].text()) == pytest.approx(-317.1)
    assert [t.style for t in win.results.wave_plot.traces] == ["--", "-"]
    win.undo.undo()
    assert win.wait_idle() and win.baseline is original
    assert win.scene.blocks["U2"].badge[1] is True
    assert float(panel.cells[1, 3].text()) == 0.0
    panel.pin.click()
    assert win.baseline is win.result and win.baseline is not original
    bar.buttons["Draft"].click()
    assert win.results.isHidden() and win.scene.blocks["U2"].badge is None
    bar.buttons["Compare"].click()
    assert win.baseline is win.result
    win.receiver_panel.clear.click()
    assert win.baseline is None and win.results.baseline is None and win.mode == "Probe"


def test_manual_draft_and_non_electrical_edits(win):
    assert win.wait_idle()
    win.workspace.buttons["Draft"].click()
    win.scene.select_block("S2")
    win.workspace.edit.length.setValue(80)
    assert win.wait_idle() and win.mode == "Draft"
    assert win.undo.count() == 1 and win.topo.block("S2").p("length_mm") == 80
    win.run()
    assert win.wait_idle() and win.mode == "Probe"
    win.scene.clearSelection()
    wire = next(w for w in win.scene.wires if w.b == "U3.in")
    wire.setSelected(True)
    assert win.results.focus == ["U3.in"]
    original = win.result
    win._relayout()
    assert win.result is original and win.scene.blocks["U3"].badge
    win.set_topology(lvds(), path=None)
    assert win.results.baseline is None and win.results.focus == []
    assert win.receiver_panel.active == ""
    assert win.wait_idle() and win.mode == "Probe"


def test_sweeps_and_mismatched_runs(win):
    win.commit("sweep", lambda t: t.sweeps.append(Sweep("S2.length_mm", [8, 300])))
    assert win.wait_idle()
    win.set_mode("Compare")
    win.scene.select_block("S2")
    assert win.workspace.edit.param.findData("length_mm") == -1
    win.workspace.case.setCurrentIndex(1)
    assert win.results.highlight == 1 and win.results.eye_case.currentIndex() == 1
    assert win.scene.blocks["S2"].swept_length_mm == 300
    assert win.topo.block("S2").p("length_mm") == 8
    assert win.scene.blocks["U2"].badge[1] is False
    win.results.table.selectRow(0)
    assert win.workspace.case.currentIndex() == 0
    assert win.scene.blocks["U2"].badge[1] is True
    win.commit("sweep", lambda t: t.sweeps.clear())
    assert win.wait_idle()
    assert "No matching A" in win.receiver_panel.note.text()
    assert all(tr.name.startswith("B ") for tr in win.results.wave_plot.traces)
    win.set_topology(cmos(), path=None)
    assert win.baseline is None and win.wait_idle()


def test_stale_worker_result_cannot_repopulate_edited_design(win, monkeypatch):
    assert win.wait_idle()
    win.pin_baseline()
    old = win.result
    generation = win._running_gen
    monkeypatch.setattr(settings_tab, "live_autorun", lambda: False)
    win._on_param("S2", "length_mm", 300)
    win._on_done(old, generation)
    assert win.result is None and win.baseline is old
    assert not win.receiver_panel.pin.isEnabled()
    assert not win.results.table.rowCount()
    assert not win.scene.blocks["U2"].badge
    win.set_topology(lvds(), path=None)
    win._on_done(old, generation)
    assert win.result is None and win.baseline is None
    assert win.mode == "Draft" and not win.workspace.buttons["Compare"].isEnabled()


def test_insert_is_one_edit_and_leaves_other_taps_intact(win):
    assert win.wait_idle()
    t = win.topo
    before = t.to_dict()
    win._on_insert("resistor", "S2.b", "U3.in", 600, 160)
    rid, = win.scene.selected_block_ids()
    assert ("S2.b", "U3.in") not in t.wires
    assert ("S2.b", rid + ".a") in t.wires and (rid + ".b", "U3.in") in t.wires
    assert ("T2.b", "T3.a") in t.wires and t.problems() == []
    assert win.undo.count() == 1
    mid = win.scene.blocks[rid].sceneBoundingRect()
    assert not any(mid.intersects(v.sceneBoundingRect())
                   for bid, v in win.scene.blocks.items() if bid != rid)
    win.undo.undo()
    assert win.topo.to_dict() == before
    win.set_topology(lvds(), path=None)
    win._on_insert("capacitor", "TX.out", "T1.a", 100, 0)
    assert win.undo.count() == 0 and len(win.topo.blocks) == 3


def test_template_launcher():
    from fysa.cli import build_parser
    args = build_parser().parse_args(["gui", "--whatif", "multidrop"])
    assert args.whatif == "multidrop" and args.design is None
    with pytest.raises(SystemExit):
        build_parser().parse_args(["gui", "other.whatif", "--whatif", "multidrop"])


def test_t3_pin_names_match_graph_and_measurements(win, app):
    assert win.wait_idle()
    scene = win.scene
    app.processEvents()
    inspector_pos = win.workspace.inspector.pos()
    scene.select_block("T3")
    app.processEvents()
    assert win.workspace.inspector.pos() == inspector_pos
    panel = win.pin_panel
    plot = win.results.wave_plot
    plot.canvas.draw()
    assert win.inspector_pane.currentWidget() is panel
    assert panel.refs == win.results.focus == ["T3.a", "T3.b"]
    case = win.result.cases[0]
    for col, ref in enumerate(panel.refs, 1):
        header = panel.table.horizontalHeaderItem(col)
        assert header.text() == ref
        colour = scene.probe_colours[ref]
        assert header.foreground().color().name() == colour.lower() == plot.trace_colour(col - 1).lower()
        assert panel.table.item(0, col).text() == f"{case.probes[ref].v.max():.4g} V"
    assert case.line_delays_s["T3"] * 1e12 == pytest.approx(253.2, abs=0.1)
    assert "253.2 ps" in win.workspace.edit.delay.text() and "253.2 ps" in panel.delay.text()
    vp = win.view.viewport()
    a, b = [win.view.mapFromScene(scene.blocks["T3"].pin_scene_pos(pin)) for pin in ("a", "b")]
    QTest.mouseMove(vp, a)
    assert plot._highlighted == {0}
    QTest.mouseMove(vp, QPoint(15, 15))
    assert not plot._highlighted
    label = plot.key.widgetForAction(plot.key.actions()[1])
    QTest.mouseMove(label, label.rect().center())
    assert scene.highlighted_probe == "T3.b"
    app.sendEvent(label, QEvent(QEvent.Type.Leave))
    assert not scene.highlighted_probe

    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=a)
    assert win.results.focus == ["T3.a"] and scene.probed_pins == {"T3.a"}
    assert not scene.selectedItems()
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, b)
    assert panel.refs == ["T3.a", "T3.b"]
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, a)
    assert panel.refs == ["T3.b"] and win.results.focus == ["T3.b"]
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=QPoint(15, 15))
    assert not panel.refs and not win.results.focus and not scene.probed_pins
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=a)
    assert scene._rubber is not None
    QTest.keyClick(win.view, Qt.Key.Key_Escape)
    assert scene._rubber is None
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=b)
    win.view.pan_button.click()
    QTest.keyClick(win.view, Qt.Key.Key_Escape)
    assert win.view.isInteractive() and not win.results.focus
    assert win.undo.count() == 0


def test_contextual_controls_and_navigation(win, app):
    assert win.wait_idle()
    win.scene.select_block("T3")
    edit = win.workspace.edit
    assert [f.param.key for f in edit.fields if f.param] == ["length_mm", "z0_ohm", "eps_eff"]
    field = edit.fields[1]
    p = field.rect().center()
    end = p + QPoint(18, 0)
    QTest.mousePress(field, Qt.MouseButton.LeftButton, pos=p)
    QTest.mouseMove(field, end)
    assert win.undo.count() == 0
    QTest.mouseRelease(field, Qt.MouseButton.LeftButton, pos=end)
    assert win.undo.count() == 1 and win.topo.block("T3").p("z0_ohm") == 53
    assert win.wait_idle()
    field.setFocus()
    app.processEvents()
    event = QWheelEvent(p, field.mapToGlobal(p), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.ShiftModifier, Qt.ScrollPhase.ScrollUpdate, False)
    app.sendEvent(field, event)
    assert win.topo.block("T3").p("z0_ohm") == pytest.approx(53.1)
    assert win.wait_idle()
    field.selectAll()
    QTest.keyClicks(field, "75")
    QTest.keyClick(field, Qt.Key.Key_Escape)
    assert field.text() == "53.1"
    win.undo.undo()
    assert win.topo.block("T3").p("z0_ohm") == 53
    assert win.wait_idle()
    win.scene.select_block("U2")
    assert win.inspector_pane.currentWidget() is win.receiver_panel
    assert edit.param.currentData() == "c_in_pf"
    win.scene.select_block("U1")
    assert edit.param.currentData() == "v_high_v"
    win.workspace.pages[2].click()
    assert win.tabs.currentIndex() == win._tab_settings and not edit.isVisible()
    QTest.keyClick(win, Qt.Key.Key_1, Qt.KeyboardModifier.ControlModifier)
    assert win.tabs.currentIndex() == win._tab_schematic and edit.isVisible()


def test_pin_rise_and_crossing_delay():
    samples = np.arange(400)
    va = np.clip((samples - 100) / 10, 0, 1)
    vb = np.clip((samples - 130) / 10, 0, 1)
    case = CaseResult(Case("typ"), t=samples * 1e-12, ui_s=150e-12, line_delays_s={"T": 29e-12},
                      probes={"T.a": Probe("T.a", va), "T.b": Probe("T.b", vb)})
    pins = {ref: measure_pin(case, ref) for ref in case.probes}
    assert pins["T.a"].rise * 1e12 == pytest.approx(6)
    assert pins["T.a"].overshoot == 0
    assert crossing_delay(case, "T", pins) * 1e12 == pytest.approx(30)
    vb[142:148] = 0  # ringback makes the capture ambiguous
    assert np.isnan(crossing_delay(case, "T", pins))
    vb[:] = 0
    pins["T.b"] = measure_pin(case, "T.b")
    assert np.isnan(pins["T.b"].rise) and np.isnan(crossing_delay(case, "T", pins))
