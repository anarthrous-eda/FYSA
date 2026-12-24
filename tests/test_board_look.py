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


def test_canvas_controls_follow_the_menus(window):
    from fysa.viewer import prefs
    controls = window.canvas_controls
    button = controls.buttons
    assert button["dimension"].text() == "2D" and button["projection"].isHidden()
    button["dimension"].click()
    assert window.canvas.mode == "3d" and button["dimension"].text() == "3D"
    assert not button["projection"].isHidden()
    button["projection"].click()
    assert window.ortho_act.isChecked() and window.canvas.is_orthographic
    assert button["projection"].text() == "Orthographic" and prefs.view_option("ortho")
    window.ortho_act.setChecked(False)
    assert button["projection"].text() == "Perspective"
    window.view3d_act.setChecked(False)
    assert button["projection"].isHidden()


def test_colour_by_button_and_list_agree(window):
    controls = window.canvas_controls
    controls._fill_mode_menu()
    actions = controls.mode.menu().actions()
    assert [a.text() for a in actions] == [
        window.colour_combo.itemText(i) for i in range(window.colour_combo.count())]
    actions[1].trigger()
    assert window.colour_combo.currentIndex() == 1
    assert controls.mode.text() == window.colour_combo.itemText(1)
    window.colour_combo.setCurrentIndex(0)
    assert controls.mode.text() == window.colour_combo.itemText(0)


def test_canvas_controls_fold_into_more_when_narrow(window):
    controls, canvas = window.canvas_controls, window.canvas
    size = canvas.size()
    try:
        canvas.resize(900, 500)
        controls.place()
        assert not controls.isHidden() and controls.more.isHidden()
        assert controls.x() > controls.mode.geometry().right()
        window.view3d_act.setChecked(True)
        canvas.resize(200, 500)
        controls.place()
        assert controls.isHidden() and not controls.more.isHidden()
        controls._fill_more_menu()
        assert [a.text() for a in controls.more.menu().actions()] == [
            "3D", "Layers", "Bodies", "Perspective", "Fit"]
    finally:
        window.view3d_act.setChecked(False)
        canvas.resize(size)
        controls.place()


def test_board_origin_is_marked_and_remembered(window):
    from fysa.viewer import prefs
    canvas = window.canvas
    canvas.fit((-10.0, -10.0, 10.0, 10.0))
    assert not window.board_origin_act.isChecked() and canvas.board_origin_px() is None
    window.board_origin_act.setChecked(True)
    assert canvas.board_origin_px() == pytest.approx((canvas.width() / 2, canvas.height() / 2))
    canvas.fit((100.0, 100.0, 110.0, 110.0))
    assert canvas.board_origin_px() is None                 # off the view
    canvas.fit((-10.0, -10.0, 10.0, 10.0))
    window.board_origin_act.setChecked(False)
    assert canvas.board_origin_px() is None and not prefs.view_option("board_origin")
    window.apply_saved_prefs()
    assert not window.board_origin_act.isChecked()
    window.board_origin_act.setChecked(True)
    assert prefs.view_option("board_origin")
    window.view3d_act.setChecked(True)
    try:
        assert canvas.board_origin_px() == pytest.approx(
            (canvas.width() / 2, canvas.height() / 2), abs=20)
    finally:
        window.view3d_act.setChecked(False)
        window.board_origin_act.setChecked(False)
        canvas.fit()
