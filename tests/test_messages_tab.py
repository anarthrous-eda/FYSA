"""The Messages tab (FYPA's layout): log records as a sortable, filterable
table, live from the log buffer or from a fixed list."""
from __future__ import annotations

import logging
import os
import time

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


def _settle(qapp, ms: int = 400) -> None:
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp.processEvents()


def _wait_for(qapp, cond, ms: int = 5000) -> None:
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end and not cond():
        qapp.processEvents()


def test_live_records_levels_and_clear(qapp):
    from tysa import log_buffer
    from tysa.viewer.messages_tab import MessagesTab
    log_buffer.install()
    tab = MessagesTab(live=True)
    log = logging.getLogger("tysa.test_messages")
    log.setLevel(logging.DEBUG)
    log.warning("a warning for the table")
    log.error("an error\nwith a second line")
    _settle(qapp)
    text = tab.messages_text()
    assert "WARNING tysa.test_messages: a warning for the table" in text
    assert "ERROR tysa.test_messages: an error | with a second line" in text
    # The Level cell is a glyph, the level name in its tooltip.
    t = tab.table
    glyphs = {t.item(r, 1).toolTip(): t.item(r, 1).text() for r in range(t.rowCount())}
    assert glyphs["ERROR"] == "❌" and glyphs["WARNING"] == "⚠"
    # Level checkboxes rebuild the table.
    tab.level_boxes[logging.WARNING].setChecked(False)
    assert "a warning for the table" not in tab.messages_text()
    assert "an error" in tab.messages_text()
    tab.level_boxes[logging.WARNING].setChecked(True)
    assert "shown out of" in tab.summary.text()
    tab.clear()
    assert tab.table.rowCount() == 0 and log_buffer.count() == 0


def test_fixed_records_and_column_filter(qapp):
    from tysa.viewer.messages_tab import MessagesTab, record
    tab = MessagesTab(live=False)
    tab.set_records([record(logging.ERROR, "Topology", "U9: no pin"),
                     record(logging.INFO, "Run", "1 run(s)"),
                     record(logging.WARNING, "U2", "clamps would conduct")])
    assert tab.table.rowCount() == 3 and tab.visible_rows() == 3
    assert tab.col_filter is not None and not tab.col_filter.is_active()
    tab.level_boxes[logging.INFO].setChecked(False)
    assert tab.table.rowCount() == 2
    # Exporting every row ignores the level boxes for its duration.
    with tab._all_levels():
        assert tab.table.rowCount() == 3
    assert tab.table.rowCount() == 2


def test_board_window_messages_tab(qapp):
    from tysa.viewer.messages_tab import MessagesTab
    from tysa.viewer.window import TysaWindow
    w = TysaWindow()
    try:
        assert isinstance(w.messages, MessagesTab) and w.messages.live
        labels = [w.tabs.tabText(i) for i in range(w.tabs.count())]
        assert "Messages" in labels
        logging.getLogger("tysa.viewer.window").info("hello from the board window")
        _wait_for(qapp, lambda: "hello from the board window" in w.messages.messages_text())
        assert "hello from the board window" in w.messages.messages_text()
    finally:
        w.close()


def test_whatif_messages_are_problems_and_notes(qapp):
    from tysa.viewer.prelayout.window import _note_level, _split_source, open_whatif_window
    assert _split_source("U2: clamps would conduct", "Run") == ("U2", "clamps would conduct")
    assert _split_source("Live: the clamps of U2 would conduct", "Run")[0] == "Live"
    assert _note_level("U2: IBIS-AMI not run: x") == logging.WARNING
    assert _note_level("U2: on-die termination 100 ohm across the pair") == logging.INFO
    w = open_whatif_window(template="lvds")
    try:
        assert w.wait_idle(60000)
        w._on_param("T1", "zcomm_ohm", 10.0)            # below Zdiff / 4: a problem
        text = w.results.messages.messages_text()
        assert "ERROR T1: common-mode impedance must exceed Zdiff / 4" in text
    finally:
        w.setWindowModified(False)
        w.undo.setClean()
        w.close()
