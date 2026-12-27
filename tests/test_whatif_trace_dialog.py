"""The What-if line editor previews changes independently of the plot."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QColorDialog, QDialog, QDialogButtonBox

from fysa.plot_style import DARK
from fysa.viewer.prelayout.trace_style import TraceStyle, TraceStyleDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app):
    editor = TraceStyleDialog("T3.b", TraceStyle(), DARK.colours[1], DARK.colours)
    editor.show()
    app.processEvents()
    yield editor
    editor.close()
    editor.deleteLater()
    app.processEvents()


def test_patterns_and_palette_preview_before_acceptance(dialog):
    assert dialog.isModal() and dialog.value() == TraceStyle()
    assert dialog.preview.pen.color().name() == DARK.colours[1]
    images = []
    for key in ("-", "--", "short", "long", ":", "-."):
        dialog.pattern.setCurrentIndex(dialog.pattern.findData(key))
        assert dialog.value().pattern == key
        image = dialog.preview.grab().toImage()
        assert all(image != old for old in images)
        images.append(image)
    dialog.swatches[DARK.colours[2]].click()
    dialog.thickness.setValue(2.75)
    assert dialog.preview.pen.color().name() == DARK.colours[2]
    assert dialog.preview.pen.widthF() == pytest.approx(2.75 * dialog.logicalDpiX() / 72)
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value() == TraceStyle(DARK.colours[2], "-.", 2.75)


def test_custom_colour_and_cancel(dialog, monkeypatch):
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#21ea18"))
    dialog.custom.click()
    assert dialog.value() == TraceStyle(colour="#21ea18")
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor())
    dialog.custom.click()
    assert dialog.custom.isChecked() and dialog.value() == TraceStyle(colour="#21ea18")
    dialog.auto_colour.click()
    assert dialog.value().colour is None
    dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_reset_restores_automatic_settings_and_preserves_original(app):
    original = TraceStyle("#ff0088", "short", 1.5)
    editor = TraceStyleDialog("RX.in", original, DARK.colours[0], DARK.colours, default_width=2.0)
    try:
        assert editor.value() == original
        editor.auto_width.click()
        assert editor.value() == TraceStyle("#ff0088", "short")
        assert editor.thickness.value() == 2.0
        editor.buttons.button(QDialogButtonBox.StandardButton.Reset).click()
        assert editor.value() == TraceStyle()
        assert editor.preview.pen.color().name() == DARK.colours[0]
        assert original == TraceStyle("#ff0088", "short", 1.5)
    finally:
        editor.close()
        editor.deleteLater()
