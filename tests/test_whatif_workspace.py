"""Native Draft / Probe / Compare workflows with the actual What-if solver."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.templates import cmos, lvds, multidrop
from fysa.prelayout.topology import Sweep
from fysa.viewer.prelayout import settings_tab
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
    assert win.results.focus == ["S2.a", "U3.in"]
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
