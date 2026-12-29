"""The realistic board: its geometry, its rows, and when it is drawn."""
from __future__ import annotations

import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from fysa.viewer import realistic_features as rf  # noqa: E402
from fysa.viewer.copper import build_copper  # noqa: E402
from fysa.viewer.realistic import RealisticLook, look_from_dict  # noqa: E402

from .conftest import SANDBOX  # noqa: E402


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    folder = tmp_path_factory.mktemp("real") / "Sandbox"
    shutil.copytree(SANDBOX.parent, folder)
    win = FysaWindow()
    win.open_design(folder / SANDBOX.name)
    assert win.wait_loaded()
    app.processEvents()
    return win


@pytest.fixture(scope="module")
def built(sandbox):
    from fysa.viewer.board_scene import build_realistic
    return build_realistic(sandbox, build_copper(sandbox))


def test_geometry_of_a_face(sandbox, built):
    real, art = built
    x = sandbox.extract
    face = rf.board_shape(sandbox)
    outline = [(p.x, p.y) for p in x.board_outline]
    assert face.bounds == pytest.approx((min(p[0] for p in outline), min(p[1] for p in outline),
                                         max(p[0] for p in outline), max(p[1] for p in outline)))
    for name in ("board", "trace:top", "bevel:top", "cu:top", "desig:top", "trace:bottom"):
        assert real.has(name), name
    # Every opening the mask leaves over a pad is at least the pad.
    openings = art.mask_openings["top"]
    pads = art.pad_shapes["top"]
    assert pads and all(openings.buffer(1e-3).covers(p) for p in pads)
    walls = real.wall_verts(1.6)
    assert walls[:, 2].min() == pytest.approx(-1.6) and walls[:, 2].max() == 0.0


def test_draws_of_each_face(built):
    real, _art = built
    look = RealisticLook("blue", "hasl", "black")
    flat = real.draws(look, [("top", 0.0)], three_d=False)
    assert flat[0].key == ("rl", "board") and not any(d.base for d in flat)
    solid = real.draws(look, [("top", 0.0), ("bottom", -1.6)], three_d=True)
    assert sum(d.base for d in solid) == 3                   # two faces and the walls
    assert {d.z for d in solid if d.key == ("rl", "board")} == {0.0, -1.6}


def test_look_drops_what_it_does_not_know():
    assert look_from_dict({"mask": "tartan", "finish": "hasl"}) == RealisticLook(finish="hasl")
    assert look_from_dict(None) == RealisticLook()


def test_realistic_view_and_its_rows(window):
    canvas, scene = window.canvas, window.scene
    layered = dict(canvas.layer_z)
    window.realistic_act.setChecked(True)
    try:
        assert scene.wait() and scene.realistic_shown() and canvas.surface_draws
        assert window.features_panel.isHidden() and not window.realistic_panel.isHidden()
        # True depths: the outer layers on the faces of a board of real thickness.
        thick = window.board.stackup.total_thickness_mm
        assert canvas._stack_z() == pytest.approx((-thick, 0.0))
        near = canvas.layer_order[-1]
        assert window._pick_layers() == [near]
        # A row's eye hides it from the picture.
        assert any(d.key == ("rl", "desig:top") for d in canvas.surface_draws)
        window.realistic_panel.st["designators"]["both"]["vis"] = None
        window.realistic_panel.changed.emit()
        assert not any(d.key == ("rl", "desig:top") for d in canvas.surface_draws)
        window._remember_view_settings()
        saved = window.project.viewer_settings["realistic_features"]
        assert saved["rows"]["designators"]["both"]["vis"] is None
        window.realistic_panel.reset_state()
        # The other face, from below.
        window.flip_board()
        assert any(d.key == ("rl", "trace:bottom") for d in canvas.surface_draws)
        window.flip_board()
        # A result is drawn on the layers, and the switch steps aside.
        style = window.canvas_controls.buttons["style"]
        window.set_colour_mode("impedance")
        assert not canvas.surface_draws and canvas.layer_z == layered
        assert style.isHidden()
        # Copper opens in the layers' colours, and remembers its own choice.
        window.set_colour_mode("copper")
        assert not canvas.surface_draws and canvas.layer_z == layered
        assert not style.isHidden() and not window.realistic_act.isChecked()
        style.click()
        assert canvas.surface_draws and scene.realistic_shown()
        window.realistic_act.setChecked(False)
        window.set_colour_mode("tags")
        assert canvas.surface_draws and window.realistic_act.isChecked()
        window.realistic_act.setChecked(False)
        window.set_colour_mode("copper")
        window.realistic_act.setChecked(True)
        window.set_colour_mode("tags")
        assert not canvas.surface_draws and not window.realistic_act.isChecked()
        window.set_colour_mode("copper")
        assert canvas.surface_draws and window.realistic_act.isChecked()
        window.realistic_act.setChecked(False)
        window.set_colour_mode("tags")
        window.realistic_act.setChecked(True)
        assert canvas.surface_draws
    finally:
        window.set_colour_mode("tags")
        window.realistic_act.setChecked(False)
    assert not canvas.surface_draws and canvas.layer_z == layered
    assert not window.features_panel.isHidden()


def test_materials_are_picked_in_settings(window):
    from fysa.viewer.board_scene import saved_look
    combo = window.look_combos["mask"]
    combo.setCurrentIndex(combo.findData("blue"))
    assert saved_look().mask == "blue"
    assert window.realistic_panel._swatch("soldermask", "top") == \
        RealisticLook("blue").feature_colour("soldermask", (0, 0, 0))
    combo.setCurrentIndex(combo.findData("green"))


def test_part_bodies_show_in_3d_only(window):
    canvas, scene = window.canvas, window.scene
    assert not scene.bodies_wanted() and window.models_section.isHidden()
    window.view3d_act.setChecked(True)
    try:
        assert scene.wait() and scene.bodies()
        def drawn():
            return sum(int(d.ranges[1].sum()) for d in canvas.body_draws["top"])

        shown, size = drawn(), len(scene.bodies()["J1"][1])
        assert shown >= size > 0 and not window.models_section.isHidden()
        # One draw for each material, however many parts there are.
        assert len(canvas.body_draws["top"]) <= 2 < len(scene.bodies())
        z_top = canvas._stack_z()[1]
        assert {d.z for d in canvas.body_draws["top"]} == {z_top}
        from PySide6.QtCore import Qt
        window.models_panel.items["J1"].setCheckState(0, Qt.CheckState.Unchecked)
        assert drawn() == shown - size
        window.bodies_act.setChecked(False)
        assert not canvas.body_draws["top"] and window.models_section.isHidden()
    finally:
        window.bodies_act.setChecked(True)
        window.view3d_act.setChecked(False)
    assert not canvas.body_draws["top"]
