"""The launcher's mode cards, returning to the launcher when the last window
closes, File > Exit, and the What-if symbols in TYSA's colours."""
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
    """The app as tysa.viewer.app.main sets it up: closing the last window
    returns to the launcher."""
    from tysa.viewer import launcher
    qapp.setProperty(launcher.RETURN_PROPERTY, True)
    yield launcher
    qapp.setProperty(launcher.RETURN_PROPERTY, False)
    qapp.setProperty(launcher._QUITTING, False)
    for lw in launcher._launchers:
        lw.close()
    launcher._launchers.clear()


def test_mode_cards_have_art_and_act(qapp, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFrame, QLabel

    from tysa.viewer.assets import svg_pixmap
    from tysa.viewer.launcher import LauncherWindow
    for name in ("modes/mark_board.svg", "modes/hero_board.svg", "modes/mark_whatif.svg",
                 "modes/hero_whatif.svg"):
        assert svg_pixmap(name, 100) is not None, name
    lw = LauncherWindow()
    cards = lw.findChildren(QFrame, "modeCard")
    assert len(cards) == 2
    heroes = {lab.objectName(): lab for lab in lw.findChildren(QLabel)
              if lab.objectName().startswith("hero")}
    assert set(heroes) == {"heroBoard", "heroWhatif"}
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


def test_closing_the_last_window_returns_to_the_launcher(returning, qapp):
    from tysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    w.setWindowModified(False)
    w.undo.setClean()
    assert not returning._launchers
    w.close()
    assert len(returning._launchers) == 1 and returning._launchers[0].isVisible()


def test_closing_one_of_two_windows_does_not(returning, qapp):
    from tysa.viewer.prelayout.window import open_whatif_window
    a = open_whatif_window(template="lvds")
    b = open_whatif_window(template="cmos")
    for w in (a, b):
        assert w.wait_idle(60000)
        w.setWindowModified(False)
        w.undo.setClean()
    a.close()
    assert not returning._launchers
    b.close()
    assert len(returning._launchers) == 1


def test_exit_closes_everything_without_a_launcher(returning, qapp, monkeypatch):
    from tysa.viewer.prelayout.window import open_whatif_window
    quits = []
    monkeypatch.setattr(qapp, "quit", lambda: quits.append(True))
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    w.setWindowModified(False)
    w.undo.setClean()
    assert returning.quit_app()
    assert not w.isVisible() and quits == [True] and not returning._launchers


def test_exit_stops_when_a_window_keeps_its_changes(returning, qapp, monkeypatch):
    from tysa.viewer.prelayout.window import PrelayoutWindow, open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    monkeypatch.setattr(PrelayoutWindow, "_confirm_discard", lambda self: False)
    assert not returning.quit_app()
    assert w.isVisible()
    monkeypatch.setattr(PrelayoutWindow, "_confirm_discard", lambda self: True)
    w.close()


def test_whatif_buffers_in_tysa_colours(qapp):
    from PySide6.QtGui import QImage, QPainter

    from tysa.prelayout.topology import Block
    from tysa.viewer.canvas import DRIVER_COLOUR, RECEIVER_COLOUR
    from tysa.viewer.prelayout import schematic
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
