"""Aggressors and victims by net class, single net and pair: how tags and
rules combine, and Simulation > Signals."""
from pathlib import Path

import pytest

from fysa.board import load_board
from fysa.coupling import choose_signals
from fysa.importers.netclasses import match_nets
from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM, ProjectFile
from fysa.signals import SignalRules, resolve_signals
from fysa.xnets import XnetRules, build_extended_nets

from .test_viewer import qapp  # noqa: F401

DEMO = Path(__file__).parents[1] / "ExampleDesigns" / "Demo_Board" / "Demo_Board.kicad_pcb"
SPI = SignalRules(aggressor_classes=("SPI_50Z",))


@pytest.fixture(scope="module")
def demo():
    board = load_board(DEMO, use_cache=False)
    return board, build_extended_nets(board, XnetRules())


def test_a_signals_own_tag_comes_before_its_class(demo):
    board, xnets = demo
    p = ProjectFile(net_tags={"SPI_MISO": TAG_VICTIM}, signal_rules=SPI.to_dict())
    aggs, agg_from, vics, vic_from = choose_signals(board, p, xnets)
    assert "SPI_MISO" not in aggs and "SPI_MOSI" in aggs and agg_from == "rules"
    assert vics == ["SPI_MISO"] and vic_from == "tags"


def test_a_rule_does_not_settle_a_signal_tagged_both_ways(demo):
    board, xnets = demo
    r = resolve_signals(board, xnets, {"SPI_SCK": TAG_VICTIM, "SPI_SCK_R": TAG_AGGRESSOR}, SPI)
    assert r.conflicts and xnets.of("SPI_SCK").name not in r.by_xnet


def test_an_invalid_expression_matches_nothing():
    assert match_nets(["A", "B"], ["re:(", "B"]) == ["B"]


@pytest.fixture
def win(qapp, tmp_path, demo):  # noqa: F811
    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    board, _ = demo
    w = FysaWindow()
    w.show_loaded(tmp_path / "demo.kicad_pcb", board, ProjectFile(), build_copper(board))
    yield w
    w.close()


def _tick(picker, mode, text, on=True):
    from PySide6.QtCore import Qt
    picker.mode.setCurrentIndex(picker.mode.findData(mode))
    it = next(picker.list.item(i) for i in range(picker.list.count())
              if picker.list.item(i).text().split("  ")[0] == text)
    it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)


def _ticked(picker, mode):
    from PySide6.QtCore import Qt
    picker.mode.setCurrentIndex(picker.mode.findData(mode))
    items = [picker.list.item(i) for i in range(picker.list.count())]
    return [it.text() for it in items if it.checkState() == Qt.CheckState.Checked]


def _tag_in_table(win, tag, *names):
    from PySide6.QtCore import QItemSelectionModel
    t = win.nets_table
    t.clearSelection()
    for i in range(t.rowCount()):
        if t.item(i, 0).text() in names:
            t.selectionModel().select(t.model().index(i, 0),
                                      QItemSelectionModel.SelectionFlag.Select
                                      | QItemSelectionModel.SelectionFlag.Rows)
    win.nets_tag_btns[tag].click()


def test_picking_by_class_net_and_pair(win):
    agg, vic = win.sim_setup.agg_picker, win.sim_setup.vic_picker
    _tick(agg, "class", "SPI_50Z")
    assert win.project.signal_rules["aggressor_classes"] == ["SPI_50Z"]
    # Marked on the Board tab and in the table too.
    assert win.tags.of("SPI_MISO") == TAG_AGGRESSOR
    assert any("SPI_MISO" in nets for nets, _ in win.canvas.highlights)
    rows = {win.nets_table.item(i, 0).text(): win.nets_table.item(i, 1).text()
            for i in range(win.nets_table.rowCount())}
    assert rows["SPI_MISO"] == "Aggressor (rule)"
    # One net of the class on the other side, and a pair.
    _tag_in_table(win, TAG_VICTIM, "SPI_MISO")
    _tick(vic, "pair", "LINK")
    assert win.project.net_tags == {"SPI_MISO": TAG_VICTIM, "LINK_P": TAG_VICTIM,
                                    "LINK_N": TAG_VICTIM}
    assert _ticked(agg, "class") == ["SPI_50Z  –  3 of 4 signals"]
    assert _ticked(vic, "pair") == ["LINK"]
    _tag_in_table(win, None, "SPI_MISO", "LINK_P", "LINK_N")
    assert not win.project.net_tags and not _ticked(vic, "pair")
    _tick(agg, "class", "SPI_50Z", on=False)
    assert not win.project.signal_rules["aggressor_classes"] and not win.tags.by_xnet


def test_a_pattern_says_how_many_signals_it_picks(win):
    agg = win.sim_setup.agg_picker
    assert agg.pattern_use.isHidden()
    agg.patterns.setText("SPI_*, NOPE*")
    win.sim_setup._on_rules_changed()
    assert agg.pattern_use.text() == "SPI_*: 4 signals\nNOPE*: 0 signals"
    assert not agg.pattern_use.isHidden()


def test_the_page_follows_the_board_buttons(win):
    vic = win.sim_setup.vic_picker
    win.select_many(["LINK_P", "LINK_N"])
    assert win.nets_selected.text().startswith("2 signals selected")
    win.tag_selected(TAG_VICTIM)
    assert _ticked(vic, "pair") == ["LINK"]
    vic.filter.setText("spi")
    assert all(vic.list.item(i).isHidden() for i in range(vic.list.count()))


def test_the_table_does_not_tag_rows_a_filter_hides(win):
    assert not any(b.isEnabled() for b in win.nets_tag_btns.values())
    win.nets_text.setText("spi")
    win.nets_table.selectAll()
    assert win.nets_selected.text().startswith("4 signals selected")
    win.nets_tag_btns[TAG_AGGRESSOR].click()
    assert set(win.project.net_tags.values()) == {TAG_AGGRESSOR}
    assert all(n.startswith("SPI") for n in win.tags.by_xnet)
    # Selected first, then hidden.
    win.select("AIN")
    assert not any(b.isEnabled() for b in win.nets_tag_btns.values())
