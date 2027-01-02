"""The Board tab's right-hand panel: the list of signals, and what is selected."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.test_pin_selection import click
from tests.test_trace_props import _click, loaded, qapp, window  # noqa: F401

from fysa.trace_props import net_segments
from fysa.project_file import TAG_VICTIM

CTRL = Qt.KeyboardModifier.ControlModifier
SPI = ["SPI_CS", "SPI_MISO", "SPI_MOSI"]


@pytest.fixture()
def w(window, qapp):  # noqa: F811
    window._set_trace_panel(True)
    window.net_filter.clear()
    window.clear_selection()
    qapp.processEvents()
    yield window
    window.net_filter.clear()
    window.clear_selection()


def row(w, name: str):
    lst = w.signal_list
    return next(lst.item(i) for i in range(lst.count())
                if lst.item(i).data(Qt.ItemDataRole.UserRole) == name)


def pick(w, name: str, mods=Qt.KeyboardModifier.NoModifier, button=Qt.MouseButton.LeftButton):
    at = w.signal_list.visualItemRect(row(w, name)).center()
    QTest.mouseClick(w.signal_list.viewport(), button, mods, at)


def listing(w) -> bool:
    p = w.trace_panel
    assert w.signal_list.isVisible() != p.foot.isVisible() == p.nav.isVisible()
    return w.signal_list.isVisible()


def test_with_nothing_selected_it_lists_the_signals(w):
    p = w.trace_panel
    assert listing(w) and "Signals" in p.title.text()
    assert not any(x.isVisible() for x in (p.whatif_btn, w.btn_aggr, w.btn_drv, p.sub))
    assert w._sidebar_widget.isAncestorOf(w.show_tags_box)
    assert not w._sidebar_widget.isAncestorOf(w.signal_list)


def test_a_click_in_the_list_turns_to_the_signal_and_back(w):
    p = w.trace_panel
    pick(w, "SPI_MOSI")
    assert w.selected == "SPI_MOSI" and not listing(w)
    assert p.wait() and p.props.net == "SPI_MOSI"
    shown = [p.whatif_btn, w.btn_aggr, p.imp_btn]
    assert all(b.isVisible() for b in shown) and not w.btn_drv.isVisible()
    ys = [b.mapTo(p, b.rect().topLeft()).y() for b in shown]
    assert ys == sorted(ys)
    p.back_btn.click()
    assert listing(w) and w.selection_names() == []
    pick(w, "SPI_MOSI")                                   # the same one again
    assert not listing(w)
    w._on_escape()
    assert listing(w)


def test_ctrl_click_keeps_the_list_to_pick_several(w):
    p = w.trace_panel
    for name in SPI:
        pick(w, name, CTRL)
        assert listing(w) and p.whatif_btn.isVisible() and w.btn_aggr.isVisible()
    assert w.selection_names() == SPI and "3 signals selected" in w.sel_label.text()
    assert not p.runner.busy                              # no figures for a list
    before = [w.tags.of(n) for n in SPI]
    w.btn_vict.click()
    try:
        assert [w.tags.of(n) for n in SPI] == [TAG_VICTIM] * 3
        assert listing(w) and len(w.signal_list.selectedItems()) == 3
    finally:
        for n, tag in zip(SPI, before, strict=True):
            w.retag([n], tag)
    pick(w, "SPI_MISO", CTRL)
    pick(w, "SPI_CS", CTRL)
    assert w.selection_names() == ["SPI_MOSI"] and listing(w)
    pick(w, "SPI_MOSI", CTRL)                             # the last one taken out
    assert w.selection_names() == [] and not p.whatif_btn.isVisible()


def test_a_right_click_stays_on_the_list(w):
    pick(w, "SPI_MOSI", button=Qt.MouseButton.RightButton)
    assert w.selected == "SPI_MOSI" and listing(w)


def test_several_picked_on_the_board_and_back_to_the_list(w):
    p = w.trace_panel
    w.select_many(SPI)
    assert not listing(w) and p.names_area.isVisible() and w.btn_aggr.isVisible()
    assert not p.prev_btn.isVisible()
    p.back_btn.click()
    assert listing(w) and w.selection_names() == SPI
    assert len(w.signal_list.selectedItems()) == 3
    pick(w, "AIN", CTRL)
    assert set(w.selection_names()) == {*SPI, "AIN"}
    _click(w, net_segments(w.board, "SPI_MOSI")[0])       # a click on the board leaves it
    assert not listing(w) and w.selection_names() == ["SPI_MOSI"]


def test_the_arrows_step_through_the_filtered_list(w):
    p = w.trace_panel
    w.net_filter.setText("spi")
    pick(w, "SPI_MISO")
    assert p.at_label.text() == "2 of 4"
    p.next_btn.click()
    assert w.selected == "SPI_MOSI" and not listing(w)
    p.next_btn.click()
    assert w.selected == "SPI_SCK" and not p.next_btn.isEnabled()
    w.select("AIN")                                       # filtered out
    assert not p.next_btn.isVisible() and p.at_label.text() == ""


def test_a_supply_has_its_name_and_no_tags(w):
    p = w.trace_panel
    w.select(None, "GND")
    assert not listing(w) and "GND" in p.title.text() and "power or ground" in p.sub.text()
    assert not w.btn_aggr.isVisible() and not p.whatif_btn.isVisible()


def test_a_pad_brings_driver_and_receiver(w):
    click(w, "U1", "1")
    assert w.selected_pin is not None and w.btn_drv.isVisible() and "U1.1" in w.pin_label.text()
    w.clear_selection()
    assert listing(w) and not w.btn_drv.isVisible()


def test_a_segment_picked_from_the_list_page(w):
    pick(w, "SPI_MOSI", CTRL)
    _click(w, net_segments(w.board, "SPI_MOSI")[0], shift=True)
    assert not listing(w) and len(w.trace_panel.segments) == 1
