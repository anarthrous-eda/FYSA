"""Native Draft / Probe / Compare workflows with the actual SI Lab solver."""
from __future__ import annotations

import os
from threading import Event

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.run import Cancelled, Case, CaseResult, Probe
from fysa.prelayout.templates import blank, cmos, lvds, multidrop, split
from fysa.prelayout.topology import Sweep, Topology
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


def test_grouped_tabs_keep_run_top_right_and_canvas_modes_local(win, app):
    assert win.wait_idle()
    strip, run = win._tab_strip, win.run_btn
    assert strip.group_caption("views") == ("SI LAB", "accent")
    assert strip.group_caption("app") == ("APP", "neutral")
    assert [win.tabs.tabText(i) for i in strip.tab_order()] == [
        "Schematic", "Messages", "Settings", "Help"]
    origin = run.mapTo(win, QPoint())
    assert win.width() - origin.x() - run.width() < 24
    for i in (1, 2, 3, 0):
        tab = strip.tab_button(i)
        assert not tab.icon().isNull()
        QTest.mouseClick(tab, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert win.tabs.currentIndex() == i and tab.isChecked()
        assert win.view.modes.isVisible() == win.workspace.isVisible() == (i == 0)
        assert run.isVisible() and run.mapTo(win, QPoint()) == origin
        assert abs(run.mapTo(win, run.rect().center()).y() - tab.mapTo(win, tab.rect().center()).y()) < 5
    win.view.modes.blocks.click()
    assert win.palette_pane.isVisible() and win.view.modes.buttons["Probe"].isChecked()


def test_one_button_runs_stops_and_recovers(win, monkeypatch):
    assert win.wait_idle()
    original, button = win.result, win.run_btn
    release = Event()

    def cancellable(topo, *, progress, cancel):
        release.wait(5)
        assert cancel()
        raise Cancelled()

    with monkeypatch.context() as patch:
        patch.setattr("fysa.viewer.prelayout.window.simulate", cancellable)
        try:
            button.click()
            assert button.text() == "Stop" and button.isEnabled()
            button.click()
            assert not button.isEnabled()
        finally:
            release.set()
        assert win.wait_idle() and win.result is original and win.state_label.text() == "Stopped"
    assert button.text() == "Run" and button.isEnabled()
    button.click()
    assert win.wait_idle() and win.result is not original
    assert button.text() == "Run" and button.isEnabled()


def test_manual_linearised_run_keeps_solver_and_stops_queued_edits(win, monkeypatch):
    assert win.wait_idle()
    monkeypatch.setattr(settings_tab, "_save", lambda *_: None)
    old, generation = win.result, win._gen
    win.auto_run.click()
    assert win.engine() == "live" and "Manual" in win.engine_combo.currentText()
    assert not win.settings_tab.autorun.isChecked() and not win.settings_tab.delay.isEnabled()
    assert win.result is old and win.undo.isClean()
    win.corner_combo.setCurrentIndex(win.corner_combo.findData("min"))
    win._on_param("T1", "length_mm", 44)
    assert win.wait_idle() and win._gen == generation and win.result is None
    win.run_btn.click()
    assert win.wait_idle() and win._gen == generation + 1
    assert win.result.engine == "live" and win.result.cases[0].case.corner == "min"
    result = win.result
    win.settings_tab.autorun.click()
    assert win.auto_run.isChecked() and win.result is result
    win._on_param("T1", "length_mm", 55)
    assert win._live_timer.isActive()
    win.auto_run.click()
    assert win.wait_idle() and win._gen == generation + 1
    win.engine_combo.setCurrentIndex(win.engine_combo.findData("accurate"))
    assert not win.auto_run.isEnabled() and not win.auto_run.isChecked()
    win.engine_combo.setCurrentIndex(win.engine_combo.findData("live"))
    assert win.auto_run.isEnabled() and not win.auto_run.isChecked()
    win.settings_tab.autorun.click()
    assert win.wait_idle() and win._gen == generation + 2


def test_manual_run_includes_the_active_receiver_edit(win, monkeypatch):
    assert win.wait_idle()
    monkeypatch.setattr(settings_tab, "_save", lambda *_: None)
    win.auto_run.click()
    win._open_inspector("U2")
    for method, expected in (("F5", 2.8), ("Run", 3.1)):
        field = win.inspector._edits["vin_max_v"]
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, str(expected))
        if method == "F5":
            QTest.keyClick(field, Qt.Key.Key_F5)
        else:
            QTest.mouseClick(win.run_btn, Qt.MouseButton.LeftButton)
        assert win.wait_idle() and win.result is not None
        assert win.receiver_panel.latest["U2"].vin_max_v == expected


def test_input_limits_match_visible_receiver_and_update_verdict(win):
    topo = cmos()
    topo.block("R1").params["r_ohm"] = 15
    topo.block("U2").params.update(vin_max_v=3.6, vin_min_v=-0.3, vin_allow_ps=250)
    win.set_topology(topo, path=None)
    assert win.wait_idle()
    win.scene.select_block("U2")
    plot = win.results.wave_plot

    def limits(i=0):
        lines = [line for line in plot.axes(i).lines if "VIN" in line.get_label()]
        assert all(line.is_dashed() and line.get_color() in ("#ff666c", "#bc2031")
                   for line in lines)
        return sorted(line.get_ydata()[0] for line in lines)

    assert limits() == [-0.3, 3.6] and plot.levels == [0.8, 2.0]
    assert win.result.cases[0].metrics[0].worst_margin_v > 0
    assert "VIN FAIL" in win.inspector.summary.text() and "VIN FAIL" in win.receiver_panel.limits.text()
    assert win.scene.blocks["U2"].badge == ("FAIL · VIN", False)
    assert "VIN FAIL" in win.messages.messages_text()
    win.results.thr_box.click()
    assert limits() == [-0.3, 3.6] and not plot.levels
    win.results.set_focus(["U2.in", "U1.out"])
    plot.solo_trace(1)
    assert limits() == []
    plot.solo_trace(1)
    plot.split.trigger()
    assert limits(0) == [-0.3, 3.6] and not limits(1)
    win._on_param("U2", "vin_allow_ps", 1500)
    assert win.wait_idle() and win.scene.blocks["U2"].badge[1]
    assert "VIN Pass" in win.receiver_panel.limits.text()
    win._on_param("U2", "vin_max_v", None)
    win._on_param("U2", "vin_min_v", None)
    assert win.wait_idle() and not limits() and win.receiver_panel.limits.isHidden()

    topo = lvds()
    topo.block("RX").params["vin_max_v"] = 1.25
    win.set_topology(topo, path=None)
    assert win.wait_idle()
    win.scene.select_block("RX")
    assert not limits()  # A physical pin limit cannot be applied to Vdiff.
    win.results.pair_mode.setCurrentIndex(1)
    assert limits(0) == limits(1) == [1.25] and not limits(2)  # P and N, not Vcm.


def test_live_compare_from_canvas_and_back(win):
    bar = win.workspace
    assert win.mode == "Draft" and win.results.isHidden()
    assert not win.view.modes.buttons["Compare"].isEnabled()
    assert win.wait_idle() and win.mode == "Probe"
    assert not win.results.isHidden()
    original = win.result
    win.view.modes.buttons["Compare"].click()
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
    win.inspector_pane.setCurrentWidget(panel)
    item = panel.rows.topLevelItem(0)
    assert item and item.text(0) == "U2" and item.text(1) == "FAIL"
    QTest.mouseClick(panel.rows.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.rows.visualItemRect(item).center())
    assert panel.active == "U2" and win.scene.selected_block_ids() == ["U2"]
    assert float(panel.cells[1, 1].text()) == pytest.approx(281.1)
    assert float(panel.cells[1, 3].text()) == pytest.approx(-317.1)
    assert [t.style for t in win.results.wave_plot.traces] == ["-", "-"]
    win.undo.undo()
    assert win.wait_idle() and win.baseline is original
    assert win.scene.blocks["U2"].badge[1] is True
    assert float(panel.cells[1, 3].text()) == 0.0
    panel.pin.click()
    assert win.baseline is win.result and win.baseline is not original
    win.view.modes.buttons["Draft"].click()
    assert win.results.isHidden() and win.scene.blocks["U2"].badge is None
    win.view.modes.buttons["Compare"].click()
    assert win.baseline is win.result
    win.receiver_panel.clear.click()
    assert win.baseline is None and win.results.baseline is None and win.mode == "Probe"


def test_inspector_keeps_chosen_tab_while_selection_changes(win, app):
    win.set_topology(lvds(), path=None)
    assert win.wait_idle()
    tabs = win.inspector_pane
    bar = tabs.tabBar()
    view = win.view
    left = Qt.MouseButton.LeftButton

    def centre(bid):
        item = win.scene.blocks[bid]
        return view.mapFromScene(item.mapToScene(item._body.center()))

    for page in (win.inspector, win.pin_panel, win.receiver_panel):
        QTest.mouseClick(bar, left, pos=bar.tabRect(tabs.indexOf(page)).center())
        for bid, refs in (("TX", ["TX.out"]), ("T1", ["T1.a", "T1.b"]), ("RX", ["RX.in"])):
            QTest.mouseClick(view.viewport(), left, pos=centre(bid))
            app.processEvents()
            assert tabs.currentWidget() is page
            assert win.inspector.block_id == bid
            assert win.pin_panel.refs == refs
        assert win.receiver_panel.active == "RX"
        pin = view.mapFromScene(win.scene.blocks["T1"].pin_scene_pos("a.p"))
        QTest.mouseClick(view.viewport(), left, pos=pin)
        assert tabs.currentWidget() is page and win.pin_panel.refs == ["T1.a.p"]
        assert [tr.name for tr in win.results.wave_plot.traces] == ["T1.a.p"]
        win.scene.wires[0].setSelected(True)
        assert tabs.currentWidget() is page
        win.scene.clearSelection()
        assert tabs.currentWidget() is page

    win.set_mode("Compare")
    assert tabs.currentWidget() is win.receiver_panel
    QTest.mouseDClick(view.viewport(), left, pos=centre("T1"))
    QTest.mouseRelease(view.viewport(), left, pos=centre("T1"))
    assert tabs.currentWidget() is win.inspector and win.inspector.block_id == "T1"


def test_lvds_checkbox_clears_differential_results_even_when_wiring_blocks_run(win, app):
    win.set_topology(lvds(), path=None)
    assert win.wait_idle()
    win._open_inspector("T1")
    assert "Zdiff 100" in win.scene.blocks["T1"].summary
    assert "Zdiff 100" in win.inspector.summary.text()
    original = win.result
    generation = win._running_gen

    def make_single(bid):
        win._open_inspector(bid)
        win.inspector._edits["diff"].click()
        app.processEvents()
        assert not win.topo.block(bid).is_diff

    make_single("T1")
    assert win.result is None and len(win.topo.problems()) == 2
    assert not win.results.wave_plot.traces
    assert win.scene.blocks["T1"].summary.startswith("Z0 50")
    assert "Configured" in win.inspector.summary.text()
    assert "Z0 50" in win.inspector.summary.text() and "Zdiff" not in win.inspector.summary.text()
    win._on_done(original, generation)
    assert win.result is None and "Zdiff" not in win.scene.blocks["T1"].summary
    make_single("TX")
    win._open_inspector("T1")
    assert len(win.topo.problems()) == 1
    assert "T1.b - RX.in" in win.receiver_panel.note.text()
    assert "Z0 50" in win.inspector.summary.text()
    # Match the screenshot, with RX still differential and a parameter focused.
    field = win.inspector._edits["z0_ohm"]
    field.setFocus()
    win._on_param("T1", "z0_ohm", 60)
    assert win.inspector._edits["z0_ohm"] is field
    assert "Z0 60" in win.inspector.summary.text()
    make_single("RX")
    assert win.wait_idle() and not win.topo.problems()
    win._open_inspector("T1")
    assert "Z0 60" in win.scene.blocks["T1"].summary
    assert "Computed" in win.inspector.summary.text() and "Z0 60" in win.inspector.summary.text()


def test_manual_draft_and_non_electrical_edits(win):
    assert win.wait_idle()
    win.view.modes.buttons["Draft"].click()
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


def test_panels_name_the_sweep_run_they_show(win):
    assert win.wait_idle()
    labels = (win.pin_panel.run_label, win.receiver_panel.run_label)
    assert all(label.isHidden() for label in labels)
    win.commit("sweep", lambda t: t.sweeps.append(Sweep("S2.length_mm", [8, 300])))
    assert win.wait_idle()
    win.scene.select_block("U2")
    shown = []
    for i, length in enumerate((8, 300)):
        win.workspace.case.setCurrentIndex(i)
        assert all(not label.isHidden() and label.text()
                   == f"Run {i + 1} of 2: Typical, S2.length_mm={length}" for label in labels)
        assert win.workspace.case.toolTip().endswith(f"Typical, S2.length_mm={length}")
        # The named run is the one the values come from.
        reading = measure_pin(win.result.cases[i], "U2.in")
        shown.append(win.pin_panel.table.item(0, 1).text())
        assert shown[-1] == f"{reading.maximum:.4g} V"
    assert shown[0] != shown[1]
    win.result.cases[1].error = "failed"
    win._update_workspace()
    assert "failed" in win.pin_panel.title.text() and not labels[0].isHidden()
    win.commit("sweep", lambda t: t.sweeps.clear())
    assert win.wait_idle()
    assert all(label.isHidden() for label in labels)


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
    assert win.mode == "Draft" and not win.view.modes.buttons["Compare"].isEnabled()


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


def test_ticking_differential_on_palette_blocks_wires_individual_pins(win, app):
    win.set_topology(blank(), path=None)
    items = {win.block_palette.item(i).data(Qt.ItemDataRole.UserRole): win.block_palette.item(i)
             for i in range(win.block_palette.count())}
    assert not any("ifferential" in item.text() for item in items.values())
    for name in ("driver", "tline", "receiver", "via"):
        assert "tick Differential" in items[name].toolTip()
        win._add_from_palette(items[name])
        bid, = win.scene.selected_block_ids()
        win.inspector._edits["diff"].click()
        app.processEvents()
        # Exactly what the old "Differential ..." palette entries made.
        assert win.topo.block(bid).params == {"diff": True} and win.topo.block(bid).is_diff
        assert not items[name].icon().isNull()
    for leg in ("p", "n"):
        win._on_wire(f"U1.out.{leg}", f"T1.a.{leg}")
        win._on_wire(f"T1.b.{leg}", f"U2.in.{leg}")
    assert len(win.scene.wires) == 4
    win._on_param("T1", "diff", False)
    assert len(win.topo.problems()) == 2
    assert all(not w.ok and not w.path().isEmpty() for w in win.scene.wires)
    win.undo.undo()
    assert len(win.scene.wires) == 4 and not win.topo.problems()


def test_changing_a_split_pair_to_single_does_not_erase_independent_wires(win):
    win.set_topology(split(), path=None)
    before = win.topo.wires.copy()
    win._on_param("TX", "diff", False)
    assert win.topo.wires == before and len(win.topo.problems()) == 2
    assert sum(not w.ok and not w.path().isEmpty() for w in win.scene.wires) == 2
    win._on_param("TX", "diff", True)
    assert win.topo.wires == before and not win.topo.problems()


def test_delete_reconnect_and_insert_one_leg_of_saved_pair(win, tmp_path):
    win.set_topology(lvds(), path=None)
    before = win.topo.to_dict()
    p, n = ("TX.out.p", "T1.a.p"), ("TX.out.n", "T1.a.n")
    win._on_wire(*n)
    assert win.undo.count() == 0
    win.scene.wires[0].setSelected(True)
    win._delete_selection()
    assert n in win.topo.wires and p not in win.topo.physical_wires()
    win._on_wire("TX.out", "T1.a")
    assert len(win.scene.wires) == 4 and not win.scene._dots
    win.undo.undo()
    win.undo.undo()
    assert win.topo.to_dict() == before
    win._on_insert("tline", *n, 100, 20)
    line, = win.scene.selected_block_ids()
    assert win.topo.block(line).pos[1] > 0
    wires = win.topo.wires
    assert p in wires and ("T1.b", "RX.in") in wires
    assert (n[0], line + ".a") in wires and (line + ".b", n[1]) in wires
    assert not win.topo.problems() and win.wait_idle()
    loaded = Topology.load(win.topo.save(tmp_path / "one-leg.whatif"))
    assert loaded.wires == wires and len(loaded.physical_wires()) == 5
    win._on_insert("resistor", n[0], line + ".a", 80, 40)
    part, = win.scene.selected_block_ids()
    assert win.topo.block(part).pos[1] == win.topo.block(line).pos[1]
    assert p in win.topo.wires and (n[0], part + ".a") in win.topo.wires
    win.undo.undo()
    win.undo.undo()
    assert win.topo.to_dict() == before


@pytest.mark.parametrize("kind", ["diff_tline", "diff_via", "coupled"])
def test_insert_both_conductors_as_one_edit(win, kind):
    t = lvds()
    # Also handle manually wired legs in opposite order.
    t.wires[:1] = [("TX.out.p", "T1.a.p"), ("T1.a.n", "TX.out.n")]
    win.set_topology(t, path=None)
    before = win.topo.to_dict()
    win._on_insert(kind, "T1.a.n", "TX.out.n", 100, 0)
    bid, = win.scene.selected_block_ids()
    assert win.undo.count() == 1
    assert len(win.scene.wires) == 6 and not win.topo.problems()
    assert all(w.ok and not w.path().isEmpty() for w in win.scene.wires)
    for leg, i in (("p", 1), ("n", 2)):
        suffix = str(i) if kind == "coupled" else f".{leg}"
        assert (f"TX.out.{leg}", f"{bid}.a{suffix}") in win.topo.physical_wires()
        assert (f"{bid}.b{suffix}", f"T1.a.{leg}") in win.topo.physical_wires()
    assert win.wait_idle() and not win.result.cases[0].error
    win.undo.undo()
    assert win.topo.to_dict() == before


@pytest.mark.parametrize("option", ["--silab", "--whatif"])
def test_template_launcher(option):
    """--whatif is the option's name from before What-if became SI Lab."""
    from fysa.cli import build_parser
    args = build_parser().parse_args(["gui", option, "multidrop"])
    assert args.whatif == "multidrop" and args.design is None
    with pytest.raises(SystemExit):
        build_parser().parse_args(["gui", "other.whatif", option, "multidrop"])


@pytest.mark.parametrize("command", ["silab", "whatif"])
def test_command_keeps_its_earlier_name(command, tmp_path):
    from fysa.cli import main
    f = tmp_path / "link.whatif"
    assert main([command, "new", str(f), "--template", "cmos"]) == 0
    assert main([command, "check", str(f)]) == 0


def test_t3_pin_names_match_graph_and_measurements(win, app):
    assert win.wait_idle()
    scene = win.scene
    app.processEvents()
    win.inspector_pane.setCurrentWidget(win.pin_panel)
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
    assert win.receiver_panel.active == "U2"
    assert edit.param.currentData() == "c_in_pf"
    win.scene.select_block("U1")
    assert edit.param.currentData() == "v_high_v"
    win._tab_strip.tab_button(win._tab_settings).click()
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


def test_failure_message_links_to_the_table(win, app):
    assert win.wait_idle()
    receivers = [b.id for b in win.topo.blocks if b.type == "receiver"]
    win.commit("fail", lambda t: t.block(receivers[-1]).params.update(vinh_v=9.0))
    assert win.wait_idle()
    label = win.state_label
    assert "FAIL" in label.text()
    win.set_mode("Draft")
    win.tabs.setCurrentIndex(win._tab_settings)
    app.processEvents()
    assert not win.results_pane.isVisible()
    # The link is the last word: click just inside the text's right edge.
    x = label.contentsRect().left() + label.sizeHint().width() - 16 - 8
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=QPoint(x, label.height() // 2))
    app.processEvents()
    assert win.tabs.currentIndex() == win._tab_schematic
    assert win.mode == "Probe" and win.results.table.isVisible()
    table = win.results.table
    fail = next(table.item(r, c) for r in range(table.rowCount())
                for c in range(table.columnCount()) if table.item(r, c).text() == "FAIL")
    assert table.viewport().rect().intersects(table.visualItemRect(fail))
    # From Compare the click only changes the results tab.
    win.set_mode("Compare")
    label.linkActivated.emit("table")
    assert win.mode == "Compare" and table.isVisible()
