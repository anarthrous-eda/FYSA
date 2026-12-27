"""Native What-if rectangle zoom gestures and Matplotlib navigation state."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas


LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture
def plot():
    app = QApplication.instance() or QApplication([])
    graph = PlotCanvas(whatif=True)
    graph.resize(900, 400)
    graph.show()
    x = np.arange(11, dtype=float)
    graph.set_traces("T1", [Trace("T1.a", x, x), Trace("T1.b", x, 10 - x, 1)],
                     y_label="Voltage", unit="V")
    graph.canvas.setFocus()
    app.processEvents()
    graph.canvas.draw()
    yield graph
    graph.close()
    graph.deleteLater()
    app.processEvents()


def drag(plot, *, ctrl=False):
    """Return the exact time and voltage interval between the two pixels."""
    canvas = plot.canvas
    a, b = QPoint(470, 145), QPoint(205, 65)
    points = np.array([canvas.mouseEventCoords(p) for p in (a, b)], dtype=int)
    corners = plot.axes().transData.inverted().transform(points)
    QTest.mousePress(canvas, LEFT, CTRL if ctrl else Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(canvas, b)
    # The modifier need not be held until release.
    QTest.mouseRelease(canvas, LEFT, pos=b)
    return np.sort(corners, axis=0).T


def test_ctrl_drag_zooms_both_axes_once_and_preserves_pinned_cursors(plot):
    plot.dual.trigger()
    plot.jump(0, 0, True)
    plot.jump(1, 1, False)
    cursors = list(plot.cursors)
    axis = plot.axes()
    original = axis.get_xlim(), axis.get_ylim()
    selected = drag(plot, ctrl=True)
    np.testing.assert_allclose([axis.get_xlim(), axis.get_ylim()], selected)
    assert not plot.nav.mode and not plot.box_zoom.isChecked()
    assert plot.cursors == cursors and plot.pin.isChecked()
    plot.nav.back()
    np.testing.assert_allclose([axis.get_xlim(), axis.get_ylim()], original)
    plot.nav.forward()
    np.testing.assert_allclose([axis.get_xlim(), axis.get_ylim()], selected)
    fit = next(action for icon, action in plot._icons if icon == "fit")
    QTest.mouseClick(plot.tools.widgetForAction(fit), LEFT)
    np.testing.assert_allclose([axis.get_xlim(), axis.get_ylim()], original)
    QTest.mouseClick(plot.canvas, LEFT, pos=QPoint(300, 100))
    assert plot.cursors != cursors


def test_icon_buttons_do_not_reserve_empty_text_space(plot):
    for _, action in plot._icons:
        button = plot.tools.widgetForAction(action)
        QTest.mouseMove(button, button.rect().center())
        assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
        assert button.accessibleName() and not button.icon().isNull()


def test_toolbar_and_keyboard_share_box_zoom_mode(plot):
    button = plot.tools.widgetForAction(plot.box_zoom)
    assert button.isVisible() and not button.icon().isNull()
    assert "Ctrl+drag" in button.toolTip() and "Z" in button.toolTip()
    QTest.mouseClick(button, LEFT)
    assert button.isChecked() and plot.canvas.hasFocus()
    selected = drag(plot)
    np.testing.assert_allclose([plot.axes().get_xlim(), plot.axes().get_ylim()], selected)
    assert button.isChecked() and not plot.pin.isChecked()
    QTest.keyClick(plot.canvas, Qt.Key.Key_Z)
    assert not button.isChecked() and not plot.nav.mode
    QTest.keyClick(plot.canvas, Qt.Key.Key_Z)
    assert button.isChecked() and plot.nav.mode
    QTest.keyClick(plot.canvas, Qt.Key.Key_Escape)
    assert not button.isChecked() and not plot.nav.mode


def test_cancel_during_drag_or_live_refresh_preserves_view(plot):
    canvas = plot.canvas
    original = plot.axes().get_xlim(), plot.axes().get_ylim()
    plot.jump(0, 0, True)
    cursor = plot.current
    for cancel in ("escape", "refresh"):
        QTest.mousePress(canvas, LEFT, CTRL, QPoint(235, 67))
        QTest.mouseMove(canvas, QPoint(525, 164))
        assert plot.box_zoom.isChecked()
        if cancel == "escape":
            QTest.keyClick(canvas, Qt.Key.Key_Escape, CTRL)
            assert plot.pin.isChecked() and plot.current == cursor
        else:
            plot.set_traces("Live", plot.traces, y_label="Voltage", unit="V")
        QTest.mouseRelease(canvas, LEFT, pos=QPoint(525, 164))
        assert not plot.nav.mode and not plot.box_zoom.isChecked()
        np.testing.assert_allclose([plot.axes().get_xlim(), plot.axes().get_ylim()], original)


def test_board_keeps_existing_navigation(plot):
    board = PlotCanvas()
    try:
        assert board.box_zoom is None
        assert all(icon != "box_zoom" for icon, _ in board._icons)
        assert any(a.text() == "Zoom" for a in board.more.menu().actions())
    finally:
        board.deleteLater()
