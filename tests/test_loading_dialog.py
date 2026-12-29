"""The pop-up shown while a design loads (FYPA's and FYTA's)."""
from __future__ import annotations

import shutil
import threading
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QProgressDialog, QPushButton

from fysa.viewer import window as window_module
from tests.conftest import SANDBOX


@pytest.fixture(scope="module")
def qapp():
    from fysa.surface_format import install_default_surface_format
    install_default_surface_format()
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def design(tmp_path):
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    return tmp_path / SANDBOX.name


@pytest.fixture
def win(qapp):
    w = window_module.FysaWindow()
    w.show()
    yield w
    assert w.wait_loaded()
    w.close()


@pytest.fixture
def held(monkeypatch):
    """Loads wait at their first step until this is set."""
    gate = threading.Event()
    load = window_module.load_board

    def wait_then_load(*args, **kwargs):
        assert gate.wait(60)
        return load(*args, **kwargs)

    monkeypatch.setattr(window_module, "load_board", wait_then_load)
    yield gate
    gate.set()


def _toast_texts(win) -> list[str]:
    seen = []
    show = win.statusBar().showMessage
    win.statusBar().showMessage = lambda text, *a: (seen.append(text), show(text, *a))
    return seen


def _elapsed(dlg) -> str:
    return dlg.findChild(QLabel, "_elapsed_timer_label").text()


def test_a_design_loads_behind_the_dialog(win, design, held):
    toasts = _toast_texts(win)
    win.open_design(design)
    dlg = win._load_dialog
    assert isinstance(dlg, QProgressDialog) and dlg.isVisible() and dlg.isModal()
    assert dlg.windowTitle() == "Loading project"
    assert dlg.findChild(QPushButton).text() == "Cancel"
    assert (dlg.minimum(), dlg.maximum()) == (0, 0)
    assert _elapsed(dlg).startswith("Elapsed: ")
    # The first stage's signal arrives, late when the computer is busy.
    end = time.monotonic() + 30
    while dlg.labelText().startswith("Loading ") and time.monotonic() < end:
        win.wait_loaded(50)
    assert dlg.labelText().startswith(f"Reading {design.name}…")
    assert not win.canvas.message and not toasts
    held.set()
    assert win.wait_loaded()
    assert win._load_dialog is None
    assert win.design == design
    assert len(toasts) == 1 and toasts[0].startswith(f"Opened {design.name}")


def test_a_clean_load_says_so(win, design, held):
    win.open_design(design, clean=True)
    assert win._load_dialog.windowTitle() == "Loading project (clean)"
    assert win._load_dialog.labelText() == f"Loading {design.name} (ignoring cache)…"


@pytest.mark.parametrize("how", ["button", "title bar"])
def test_cancel_drops_the_load(win, design, held, how):
    win.open_design(design)
    dlg = win._load_dialog
    if how == "button":
        dlg.findChild(QPushButton).click()
    else:
        dlg.close()
    assert win._load_dialog is None
    assert win.canvas.message.startswith("No design open.")
    held.set()
    assert win.wait_loaded()
    assert win.design is None and win.board is None
    # The next design opens as usual.
    win.open_design(design)
    assert win.wait_loaded() and win.design == design


def test_the_window_can_close_before_a_cancelled_load_ends(qapp, design, held):
    """Deleting a running thread with its window would crash the program."""
    w = window_module.FysaWindow()
    w.show()
    w.open_design(design)
    thread = w._thread
    w._load_dialog.findChild(QPushButton).click()
    w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert thread.isRunning() and window_module._leftover_loads
    held.set()
    end = time.monotonic() + 60
    while window_module._leftover_loads and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert not window_module._leftover_loads


def test_cancelling_a_reload_keeps_the_open_design(win, design, held):
    held.set()
    win.open_design(design)
    assert win.wait_loaded()
    board = win.board
    held.clear()
    win._reload(clean=False)
    win._load_dialog.findChild(QPushButton).click()
    held.set()
    assert win.wait_loaded()
    assert win.board is board and not win.canvas.message


def test_a_failed_load_says_why_in_a_box(win, design, monkeypatch):
    def fail(*_args, **_kwargs):
        raise ValueError("not a board")

    monkeypatch.setattr(window_module, "load_board", fail)
    win.open_design(design)
    assert win.wait_loaded()
    assert win._load_dialog is None
    box = next(b for b in win.findChildren(QMessageBox) if b.isVisible())
    assert box.windowTitle() == "Loading project"
    assert design.name in box.text() and "ValueError" in box.text()
    assert win.canvas.message.startswith("No design open.")
    box.close()


def test_the_bar_counts_finished_stages(qapp):
    """The bar shows the stages done, not the one running: the last stage
    starts at 4 of 5 (FYTA's test)."""
    from fysa.viewer.fypa_copies.solve_progress import _SolveProgressUpdater

    class Worker(QObject):
        stage_changed = Signal(str)
        substage_changed = Signal(str)
        total_stages = Signal(int)

    dlg = QProgressDialog()
    wk = Worker()
    up = _SolveProgressUpdater(dlg, wk)
    wk.total_stages.emit(5)
    seen = []
    for k in range(5):
        wk.stage_changed.emit(f"stage {k}")
        seen.append(dlg.value())
    assert seen == [0, 1, 2, 3, 4] and dlg.maximum() == 5
    up.stop()
    dlg.deleteLater()
