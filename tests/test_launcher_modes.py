"""The launcher's mode cards, closing the last window quits (no launcher),
File > Exit, and the SI Lab symbols in FYSA's colours."""
from __future__ import annotations

import os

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


@pytest.fixture
def returning(qapp):
    """The launcher module, with any launcher a test leaves behind closed."""
    from fysa.viewer import launcher
    yield launcher
    for w in qapp.topLevelWidgets():
        if isinstance(w, launcher.LauncherWindow):
            w.close()
    launcher._launchers.clear()


def test_mode_cards_have_art_and_act(qapp, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFrame, QLabel

    from fysa.viewer.assets import svg_pixmap
    from fysa.viewer.launcher import LauncherWindow
    for name in ("modes/mark_board.svg", "modes/hero_board.svg", "modes/mark_whatif.svg",
                 "modes/hero_whatif.svg"):
        assert svg_pixmap(name, 100) is not None, name
    lw = LauncherWindow()
    cards = lw.findChildren(QFrame, "modeCard")
    assert len(cards) == 2
    heroes = {lab.objectName(): lab for lab in lw.findChildren(QLabel)
              if lab.objectName().startswith("hero")}
    assert set(heroes) == {"heroBoard", "heroSILab"}
    assert all(h.pixmap() is not None and not h.pixmap().isNull() for h in heroes.values())
    picked = []
    monkeypatch.setattr(lw, "pick_design", lambda clean=False: picked.append(clean))
    # The hero image does the card's first action (Open Design...). The
    # lambdas were bound at build time, so rebuild the tab to see the patch.
    lw.tabs.removeTab(0)
    lw.tabs.insertTab(0, lw._build_home_tab(), "Home")
    hero = next(lab for lab in lw.tabs.widget(0).findChildren(QLabel)
                if lab.objectName() == "heroBoard")
    QTest.mouseClick(hero, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert picked == [False]
    lw.close()


def test_mode_cards_show_full_aligned_heroes(qapp, returning):
    """Wrapping the longer Board description must not squeeze either image."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    lw = returning.LauncherWindow()
    lw.show()
    board = lw.findChild(QLabel, "heroBoard")
    lab = lw.findChild(QLabel, "heroSILab")
    for height in (lw.minimumHeight(), lw.minimumHeight() + 300):
        lw.resize(lw.width(), height)
        qapp.processEvents()
        for hero in (board, lab):
            assert hero.isVisible()
            image = hero.pixmap().deviceIndependentSize().toSize()
            assert hero.contentsRect().width() >= image.width()
            assert hero.contentsRect().height() >= image.height()
        assert board.height() == lab.height()
        assert board.mapTo(lw, QPoint()).y() == lab.mapTo(lw, QPoint()).y()


def _visible_launchers(qapp, launcher):
    return [w for w in qapp.topLevelWidgets()
            if isinstance(w, launcher.LauncherWindow) and w.isVisible()]


def test_closing_the_last_window_quits_without_a_launcher(returning, qapp):
    """The window's X closes FYSA completely, as in FYPA: no launcher comes
    back (File > Exit does the same)."""
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    w.setWindowModified(False)
    w.undo.setClean()
    assert w.close()
    assert not w.isVisible() and not _visible_launchers(qapp, returning)


def test_close_and_exit_end_the_file_menu(returning, qapp):
    """Close Project, a separator, then Exit, as in FYPA and FYTA; the
    SI Lab window has Close SI Lab."""
    from PySide6.QtWidgets import QMenu

    from fysa.viewer.prelayout.window import open_whatif_window
    from fysa.viewer.window import FysaWindow
    whatif = open_whatif_window(template="lvds")
    assert whatif.wait_idle(60000)
    whatif.setWindowModified(False)
    whatif.undo.setClean()
    board = FysaWindow()
    for w, close in ((board, "Close Project"), (whatif, "Close SI Lab")):
        menu = next(m for m in w.menuBar().findChildren(QMenu) if m.title() == "&File")
        ends = [None if a.isSeparator() else a.text().replace("&", "")
                for a in menu.actions()[-4:]]
        assert ends == [None, close, None, "Exit"]
        assert w.close()


def test_file_close_on_the_last_window_returns_to_the_launcher(returning, qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    w.setWindowModified(False)
    w.undo.setClean()
    assert returning.close_to_launcher(w)
    assert not w.isVisible() and len(_visible_launchers(qapp, returning)) == 1


def test_file_close_on_one_of_two_windows_does_not(returning, qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    a = open_whatif_window(template="lvds")
    b = open_whatif_window(template="cmos")
    for w in (a, b):
        assert w.wait_idle(60000)
        w.setWindowModified(False)
        w.undo.setClean()
    assert returning.close_to_launcher(a)
    assert not _visible_launchers(qapp, returning)
    assert returning.close_to_launcher(b)
    assert len(_visible_launchers(qapp, returning)) == 1


def test_exit_closes_everything_without_a_launcher(returning, qapp, monkeypatch):
    from fysa.viewer.prelayout.window import open_whatif_window
    quits = []
    monkeypatch.setattr(qapp, "quit", lambda: quits.append(True))
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    w.setWindowModified(False)
    w.undo.setClean()
    assert returning.quit_app()
    assert not w.isVisible() and quits == [True]
    assert not _visible_launchers(qapp, returning)


def test_exit_stops_when_a_window_keeps_its_changes(returning, qapp, monkeypatch):
    from fysa.viewer.prelayout.window import PrelayoutWindow, open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    monkeypatch.setattr(PrelayoutWindow, "_confirm_discard", lambda self: False)
    assert not returning.quit_app()
    assert w.isVisible()
    monkeypatch.setattr(PrelayoutWindow, "_confirm_discard", lambda self: True)
    w.close()


def test_whatif_buffers_in_fysa_colours(qapp):
    from PySide6.QtGui import QImage, QPainter

    from fysa.prelayout.topology import Block
    from fysa.viewer.canvas import DRIVER_COLOUR, RECEIVER_COLOUR
    from fysa.viewer.prelayout import schematic
    assert (schematic.DRIVER_COLOUR, schematic.RECEIVER_COLOUR) == (DRIVER_COLOUR,
                                                                    RECEIVER_COLOUR)
    for btype, colour in (("driver", DRIVER_COLOUR), ("receiver", RECEIVER_COLOUR)):
        img = QImage(80, 80, QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        schematic.paint_symbol(p, btype, Block("U1", btype), 1, schematic._colours())
        p.end()
        # The triangle's left edge (x = 0) is drawn in the brand colour.
        px = img.pixelColor(0, 30)
        assert px.name().lower() == colour.lower(), btype
