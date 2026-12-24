"""The board window's side of What-if, headless: the Scenarios tab (renamed
from What-If), Signals > Send to What-if, and the What-if window's PDF
export."""
from __future__ import annotations

import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from .conftest import SANDBOX  # noqa: E402


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    from fysa.surface_format import install_default_surface_format
    install_default_surface_format()
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def board_window(tmp_path, qapp):
    from fysa.viewer.window import FysaWindow
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    w = FysaWindow()
    w.show()
    w.open_design(tmp_path / SANDBOX.name)
    assert w.wait_loaded(300000)
    yield w
    w.close()


def test_scenarios_tab_and_send_to_whatif(board_window, tmp_path):
    w = board_window
    labels = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    assert "Scenarios" in labels and "What-If" not in labels
    w.select("P1V_TRACE", "P1V_TRACE")
    win = w.send_to_whatif(ask=False)
    assert win is not None
    try:
        assert win.topo.name.startswith("P1V_TRACE")
        assert any(b.type == "tline" and b.p("definition") == "rlgc" for b in win.topo.blocks)
        assert win.isWindowModified()                   # unsaved until saved
        assert win.wait_idle(60000) and win.result is not None
        pdf = win.export_pdf(tmp_path / "net.pdf")
        assert pdf is not None and pdf.read_bytes().startswith(b"%PDF")
        names = [win.block_palette.item(i).text() for i in range(win.block_palette.count())]
        assert "Coupled lines" in names
    finally:
        win.setWindowModified(False)
        win.undo.setClean()
        win.close()


def test_send_needs_a_selection(board_window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a))
    board_window.clear_selection()
    assert board_window.send_to_whatif(ask=False) is None
    assert shown
