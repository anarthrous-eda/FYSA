"""Exercise the actual Board action, extraction review and saved cross-probe/compare workflow."""
from __future__ import annotations

import shutil

import pytest
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QMessageBox

from fysa.prelayout.topology import Sweep, Topology
from fysa.trace_props import net_segments, segment
from fysa.viewer.board_extraction import ExtractionDialog
from fysa.viewer.board_link import follow_board, show_on_board
from fysa.viewer.prelayout.results import matching_case
from fysa.viewer.prelayout.window import open_whatif_window
from fysa.viewer.window import FysaWindow

from .conftest import REPO
from .test_prelayout_board_gui import qapp  # noqa: F401


pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture
def demo(tmp_path, monkeypatch):
    def fail(parent, title, msg, *args, **kwargs):
        pytest.fail(f"{title} {msg}")
    monkeypatch.setattr(QMessageBox, "warning", fail)
    folder = REPO / "ExampleDesigns" / "Demo_Board"
    for item in folder.iterdir():
        if item.is_file():
            shutil.copy(item, tmp_path / item.name)
    w = FysaWindow()
    w.show()
    w.open_design(tmp_path / "Demo_Board.kicad_pcb")
    assert w.wait_loaded(300000)
    try:
        yield w
    finally:
        w.close()


def _close(win):
    win.setWindowModified(False)
    win.undo.setClean()
    win.close()


def test_review_segments_and_explicit_neighbour(demo):
    w = demo
    w.select("SPI_CS", "SPI_CS")
    assert w.create_whatif_action in w.signal_list.actions()
    assert w.create_whatif_action in w.nets_table.actions()
    assert w.create_whatif_action.shortcut().toString() == "Ctrl+Shift+W"
    seg = net_segments(w.board, "SPI_CS")[0]
    w._pick_segment(seg, "SPI_CS", 1)
    assert w.trace_panel.whatif_btn.isVisible()
    d = ExtractionDialog(w, w.selection_names(), w.trace_panel.segments)
    d.show()
    try:
        assert d.options()["scope"] == "whole" and d.options()["segments"] == [seg]
        d.search.setText("MISO")
        item = next(d.others.item(i) for i in range(d.others.count())
                    if d.others.item(i).data(Qt.ItemDataRole.UserRole) == "SPI_MISO")
        assert not item.isHidden()
        item.setCheckState(Qt.CheckState.Checked)
        assert d.options()["nets"] == ["SPI_CS", "SPI_MISO"]
        d.next.click()
        assert d.runner.wait(120)
        assert d.topology is not None, d.status.text()
        assert d.topology.board_reference is not None
        text = d.review.toPlainText()
        assert "SPI_MISO" in text and "Picked sections" in text and "Drivers" in text
        assert any(b.type == "coupled" for b in d.topology.blocks)
        d.back.click()
        d.scope.setCurrentIndex(d.scope.findData("segments"))
        assert d.options()["nets"] == ["SPI_CS"] and not d.options()["pairs"]
        d.load.setValue(75.0)
        d.next.click()
        assert d.runner.wait(120)
        assert d.topology is not None, d.status.text()
        assert d.topology.block("CUT_LOAD").p("r_in_ohm") == 75
        d.back.click()
        d.scope.setCurrentIndex(d.scope.findData("path"))
        assert len(d.options()["pins"]) == 2
        d.next.click()
        assert d.runner.wait(120)
        assert d.topology is not None, d.status.text()
        assert "Shortest routed path" in d.review.toPlainText()
    finally:
        d.close()


def test_multiple_signals_open_together(demo):
    demo.select_many(["SPI_CS", "SPI_MISO"])
    win = demo.send_to_whatif(ask=False)
    try:
        assert "SPI_CS" in win.topo.notes and "SPI_MISO" in win.topo.notes
        assert sum(b.type == "driver" for b in win.topo.blocks) == 2
        assert win.wait_idle()
    finally:
        _close(win)


def test_a_bus_found_by_name_opens_with_its_victim(demo):
    demo.select("AIN", "AIN")
    d = ExtractionDialog(demo, demo.selection_names(), [])
    d.show()
    try:
        assert not d.tick_shown.isEnabled()
        d.search.setText("no such net")
        assert not d.tick_shown.isEnabled()
        d.search.setText("SPI_")
        d.tick_shown.click()
        assert set(d.options()["nets"]) == {"AIN", "SPI_CS", "SPI_MISO", "SPI_MOSI", "SPI_SCK"}
        assert d.options()["nets"][0].startswith("SPI_")      # AIN is tagged as a victim
        d.primary.setCurrentText("AIN")
        d.primary.activated.emit(d.primary.currentIndex())
        d.search.setText("STEPPED")
        d.tick_shown.click()
        assert d.options()["nets"][0] == "AIN"
    finally:
        d.close()


def test_the_bus_is_the_main_signal_rather_than_its_victim(demo):
    demo.select_many(["AIN", "SPI_SCK", "SPI_MOSI", "SPI_MISO", "SPI_CS"])
    win = demo.send_to_whatif(ask=False)
    try:
        data = {b.origin["nets"][0]: b.p("data") for b in win.topo.blocks if b.type == "driver"}
        assert data["SPI_SCK_R"] == "main" and data["AMP_OUT"] == "quiet low"
        assert max(b.p("n_lines") for b in win.topo.blocks if b.type == "coupled") == 5
        assert win.wait_idle()
        tree = win.results.probe_list
        assert tree._groups["U2_3"].text() == "U2_3 · SPI_SCK"
        assert "U2_3.in" in tree.leaves
        tree.set_search("spi_sck")
        assert not tree.isRowHidden(tree._groups["U2_3"].row(), QModelIndex())
        assert tree.isRowHidden(tree._groups["U2_4"].row(), QModelIndex())
        assert any("· SPI_SCK" in t.name for t in win.results.wave_plot.traces)
        rows = win.receiver_panel.rows
        row = next(rows.topLevelItem(i) for i in range(rows.topLevelItemCount())
                   if rows.topLevelItem(i).text(0) == "U2_3 · SPI_SCK")
        rows.itemClicked.emit(row, 0)
        assert win.scene.selected_block_ids() == ["U2_3"]
    finally:
        _close(win)


def test_differential_pin_probes_follow_individual_board_conductors(demo):
    demo.select("LINK_P", "LINK_P")
    w = demo.send_to_whatif(ask=False)
    try:
        assert w.wait_idle()
        driver = next(b for b in w.topo.blocks if b.type == "driver" and b.is_diff)
        pair = next(b for b in w.topo.blocks if b.type == "coupled")
        assert show_on_board(w.topo, [driver.id])
        pads = demo.canvas.link_points
        assert len(pads) == 2
        w._probe_pin(f"{driver.id}.out.p", False)
        assert demo.canvas.link_points == pads[:1]
        w._probe_pin(f"{driver.id}.out.n", False)
        assert demo.canvas.link_points == pads[1:]
        w._probe_pin(f"{driver.id}.out.p", True)
        assert sorted(demo.canvas.link_points) == sorted(pads)
        assert show_on_board(w.topo, [pair.id])
        total = sum(map(len, demo.canvas.link_tris.values()))
        w._probe_pin(f"{pair.id}.a1", False)
        first = sum(map(len, demo.canvas.link_tris.values()))
        assert 0 < first < total
        w._probe_pin(f"{pair.id}.a2", False)
        assert sum(map(len, demo.canvas.link_tris.values())) == total - first
    finally:
        _close(w)


def test_picked_copper_survives_edit_and_reopen(demo, tmp_path):
    seg = net_segments(demo.board, "SPI_CS")[0]
    demo._pick_segment(seg, "SPI_CS", 1)
    w = demo.send_to_whatif(ask=False)
    file = tmp_path / "trial.whatif"
    try:
        assert w.wait_idle()
        original = next(b for b in w.topo.blocks if b.origin.get("selected"))
        bid, length = original.id, original.p("length_mm")
        assert bid in w.scene.selected_block_ids()
        assert show_on_board(w.topo, [bid])
        assert demo.canvas.link_tris and demo.trace_panel.segments == [seg]
        w.scene.clearSelection()
        s = segment(demo.board, seg)
        points = list(s.points())
        x, y = (points[0].x + points[1].x) / 2, (points[0].y + points[1].y) / 2
        follow_board(demo, seg, None, "SPI_CS", x, y)
        assert bid in w.scene.selected_block_ids()
        w._on_param(bid, "length_mm", length + 10)
        w.undo.undo()
        assert w.topo.block(bid).p("length_mm") == length
        w.undo.redo()
        assert w._write(file)
        assert w.wait_idle()
    finally:
        _close(w)
    win = open_whatif_window(file)
    try:
        assert win.topo.block(bid).p("length_mm") == length + 10
        assert win.topo.board_reference.block(bid).p("length_mm") == length
        assert win.wait_idle()
        win.compare_board()
        assert win.wait_idle()
        assert win.mode == "Compare" and win.baseline is not None
        assert win._baseline_topo.block(bid).p("length_mm") == length
        assert win.result and not win.result.cases[0].error
        assert win.baseline.cases[0].line_delays_s[bid] < win.result.cases[0].line_delays_s[bid]
        win.commit("Sweep", lambda t: t.sweeps.append(Sweep(f"{bid}.length_mm", [2, 4])))
        win.run()
        assert win.wait_idle()
        assert len(win.result.cases) == 2
        for point in win.result.cases:
            assert matching_case(win.baseline, point) is win.baseline.cases[0]
        win.corner_combo.setCurrentIndex(win.corner_combo.findData("min"))
        win.run()
        assert win.wait_idle()
        assert win.baseline.cases[0].case.corner == "min"
        assert win.topo.board_reference.setting("corner") == "typ"
        assert all(matching_case(win.baseline, cr) for cr in win.result.cases)
        assert show_on_board(win.topo, [bid])
        other = win.topo.copy()
        other.board_key = "different board"
        assert not show_on_board(other, [bid])
        win.scene.select_block(bid)
        win.duplicate()
        duplicate = win.topo.blocks[-1]
        assert set(duplicate.origin) == {"geometry"}
        assert win.wait_idle()
    finally:
        _close(win)


def test_reference_paths_and_no_nested_history(tmp_path):
    here = tmp_path / "original"
    here.mkdir()
    topo = Topology(path=here / "test.whatif")
    b = topo.add_block("driver", params={"ibis_file": "example.ibs"})
    topo.keep_board_reference("key")
    b.params["ibis_file"] = "other.ibs"
    path = topo.save(tmp_path / "trial.whatif")
    loaded = Topology.load(path)
    assert loaded.resolve(loaded.blocks[0].p("ibis_file")) == here / "other.ibs"
    ref = loaded.board_reference
    assert ref.resolve(ref.blocks[0].p("ibis_file")) == here / "example.ibs"
    assert ref.board_reference is None
    data = loaded.to_dict()
    data["board_reference"]["board_reference"] = {}
    with pytest.raises(ValueError, match="board reference"):
        Topology.from_dict(data)
