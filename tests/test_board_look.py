"""The board window's look, as FYPA and FYTA have it: tab icons, the folding
sidebar, layer swatches and the floating controls."""
from __future__ import annotations

import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from .conftest import SANDBOX  # noqa: E402


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    folder = tmp_path_factory.mktemp("look") / "Sandbox"
    shutil.copytree(SANDBOX.parent, folder)
    win = FysaWindow()
    win.open_design(folder / SANDBOX.name)
    assert win.wait_loaded()
    app.processEvents()
    return win


def test_every_tab_has_its_icon(window):
    from fysa.viewer.viewer_icons import PATHS, TAB_ICONS
    for i in range(window.tabs.count()):
        title = window.tabs.tabText(i).split(" (")[0]
        assert TAB_ICONS[title] in PATHS, title
        assert not window._tab_strip.tab_button(i).icon().isNull(), title


def test_sections_fold_and_are_remembered(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from fysa.viewer import prefs
    section = window.layers_section
    assert section.is_expanded() and not window.layers_panel.isHidden()
    QTest.keyClick(section, Qt.Key.Key_Space)
    assert window.layers_panel.isHidden() and prefs.load_section_folded("layers")
    QTest.mouseClick(section, Qt.MouseButton.LeftButton)
    assert not window.layers_panel.isHidden() and not prefs.load_section_folded("layers")


def test_layer_colour_is_drawn_and_saved(window, monkeypatch):
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog
    panel = window.layers_panel
    lid = panel.layers[0][0]
    monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *_a: QColor("#123456")))
    panel.swatches[lid].click()
    assert window.canvas.layer_colours[lid] == "#123456"
    assert panel.state()["colours"] == {str(lid): "#123456"}
    # A colour a hand-edited project gives wrongly is left out.
    panel.set_state({"colours": {str(lid): "not a colour"}})
    assert panel.colours[lid] == "#123456"
    panel.set_state({"colours": {str(lid): panel._default_colour(lid)}})
    assert panel.state()["colours"] == {}
