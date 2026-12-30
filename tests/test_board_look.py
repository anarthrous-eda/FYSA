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


def test_a_tab_that_has_not_run_has_a_dot_on_its_own_icon(window):
    from fysa.viewer import viewer_icons
    images = {}
    for title in ("Board check", "Impedance", "Coupling", "Noise", "Signal Integrity", "Interfaces"):
        plain, dot = (viewer_icons.tab_icon(title, p).pixmap(28, 28).toImage()
                      for p in (False, True))
        assert plain != dot, title
        images[title] = dot
    assert all(images[a] != images[b] for a in images for b in images if a < b)
    strip = window._tab_strip
    i = window.tabs.indexOf(window.imp_tab)
    for pending in (True, False):
        strip.set_tab_pending(i, pending)
        assert strip.tab_button(i).icon().pixmap(28, 28).toImage() == \
            viewer_icons.tab_icon("Impedance", pending).pixmap(28, 28).toImage()


def test_the_side_panel_stays_together_as_the_window_grows(window):
    """With Signals folded, spare height goes below the sections."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    sections = [(window.layers_section, window.layers_panel),
                (window.features_section, window.features_panel),
                (window.selection_section, window.btn_aggr)]
    side = window._sidebar_widget

    def places():
        app.processEvents()
        return [w.mapTo(side, w.rect().topLeft()).y() for pair in sections for w in pair]

    size = window.size()
    window.signals_section.set_expanded(False)
    window.show()
    try:
        window.resize(1200, 900)
        before = places()
        window.resize(1200, 1700)
        assert places() == before
        window.signals_section.set_expanded(True)
        assert places() == before
        assert window.signal_list.height() > 600        # the open list takes the height
    finally:
        # While still shown: a hidden window does not lay its canvas out again.
        window.signals_section.set_expanded(True)
        window.resize(size)
        app.processEvents()
        canvas_size = window.canvas.size()
        window.hide()
    assert canvas_size.height() < 1000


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


def test_board_colours_are_picked_over_the_board(window):
    controls = window.canvas_controls
    # That list is the only one: the side panel has none.
    assert not window._sidebar_widget.isAncestorOf(window.colour_combo)
    assert window.colour_combo.isHidden()
    controls._fill_mode_menu()
    actions = controls.mode.menu().actions()
    assert [a.text() for a in actions] == [
        window.colour_combo.itemText(i) for i in range(window.colour_combo.count())]
    actions[1].trigger()
    assert window.colour_combo.currentIndex() == 1
    assert controls.mode.text() == window.colour_combo.itemText(1)
    tip = " ".join(controls.mode.toolTip().split())
    assert all(label in tip for label in ("Impedance deviation", "Crosstalk", "Verdict", "Copper"))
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
