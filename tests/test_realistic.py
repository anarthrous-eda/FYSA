"""The realistic board: its geometry, its rows, and when it is drawn."""
from __future__ import annotations

import json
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


def _styles(look, **rows):
    out = {}
    for key, _label, sides in rf.ROWS:
        for side in ("top", "bottom") if sides else ("",):
            out[key, side] = rf.FeatureStyle(rf.ON, look.feature_colour(key, (0, 0, 0)))
    for key, style in rows.items():
        out[key, "top"] = style
    return out


def test_copper_colour_with_the_mask_hidden(built):
    real, _art = built
    look = RealisticLook()
    hidden = rf.FeatureStyle(None, (0.0, 0.0, 0.0))
    gold = look.feature_colour("pads", (0, 0, 0))

    def draws(**rows):
        got = real.draws(look, [("top", 0.0)], three_d=False,
                         styles=_styles(look, soldermask=hidden, **rows))
        return {d.key[1]: d for d in got}

    bare = draws()
    assert bare["trace:top"].rgba[:3] == pytest.approx(look.feature_colour("copper", (0, 0, 0)))
    assert bare["cu:top"].rgba[:3] == pytest.approx(gold)
    # In the pads' colour it is lit as the pads are, or the two would differ.
    same = draws(copper=rf.FeatureStyle(rf.ON, gold))
    trace, pad = same["trace:top"], same["cu:top"]
    assert trace.rgba == pytest.approx(pad.rgba)
    assert (trace.metal, trace.gloss, trace.spec) == (pad.metal, pad.gloss, pad.spec)
    # Hidden copper leaves the pads.
    gone = draws(copper=hidden)
    assert "trace:top" not in gone and "bevel:top" not in gone
    assert "cu:top" in gone and "pads:top" in gone


def test_copper_row_choices(window):
    panel = window.realistic_panel
    look = panel._look
    bare = look.feature_colour("copper", (0, 0, 0))
    pads = look.feature_colour("pads", (0, 0, 0))
    try:
        assert panel.styles()["copper", "top"].rgb == bare
        button = panel._colour_button("copper", "both")
        acts = {a.text(): a for a in button.menu_of_choices().actions()}
        assert [t for t, a in acts.items() if a.isChecked()] == ["Bare copper"]
        acts["Match pads"].trigger()
        assert {panel.styles()["copper", s].rgb for s in ("top", "bottom")} == {pads}
        # It follows the pads, whatever their colour, and is saved with the project.
        panel._on_colour("pads", "both", (0.1, 0.2, 0.3))
        assert panel.styles()["copper", "top"].rgb == (0.1, 0.2, 0.3)
        saved = json.loads(json.dumps(panel.state()))
        panel.reset_state()
        assert panel.styles()["copper", "top"].rgb == bare
        panel.set_state(saved)
        assert panel.styles()["copper", "top"].rgb == (0.1, 0.2, 0.3)
        # Each side has its own choice once split.
        panel._on_split("copper", True)
        panel._set_copper("bottom", "bare")
        assert panel.styles()["copper", "top"].rgb == (0.1, 0.2, 0.3)
        assert panel.styles()["copper", "bottom"].rgb == bare
        # A colour picked by hand ends the match.
        panel._on_colour("copper", "top", (0.9, 0.0, 0.0))
        assert panel.styles()["copper", "top"].rgb == (0.9, 0.0, 0.0)
        assert panel._copper_choice("top") == "own"
    finally:
        panel.reset_state()
        panel.rebuild()
        panel.changed.emit()


def test_hidden_layers_leave_the_realistic_board(window):
    canvas, panel, layers = window.canvas, window.realistic_panel, window.layers_panel
    order = [c.layer_id for c in window.board.stackup.copper]
    assert len(order) > 2

    def show(ids):
        for lid in order:
            layers.eyes[lid].setVisibleState(lid in ids, emit=False)
        layers.changed.emit()
        return {d.key[1] for d in canvas.surface_draws}

    window.realistic_act.setChecked(True)
    try:
        assert window.scene.wait()
        assert "trace:top" in show(order)
        # Under the mask: the mask alone, its openings down to the laminate.
        names = show(order[1:])
        assert not names & {"trace:top", "bevel:top", "cu:top", "exposed:top", "pads:top"}
        assert {"board", "open:top"} <= names
        assert window._pick_layers() == []
        # With the mask hidden too: the next layer shown.
        panel.st["soldermask"]["both"]["vis"] = None
        panel.changed.emit()
        names = {d.key[1] for d in canvas.surface_draws}
        assert f"trace:{order[1]}" in names and "cu:top" not in names
        assert window._pick_layers() == [order[1]]
        # In 3D its face is at its own depth, and one layer alone has two faces.
        window.view3d_act.setChecked(True)
        assert canvas.near_z() == pytest.approx(canvas.layer_z[order[1]])
        show([order[1]])
        zs = sorted(d.z for d in canvas.surface_draws if d.key[1] == "board")
        assert len(zs) == 2 and zs[0] < zs[1] == pytest.approx(canvas.layer_z[order[1]])
        # Nothing shown: the bare board, whole.
        names = show([])
        assert not any(n.startswith(("trace", "bevel", "cu")) for n in names)
        thick = window.board.stackup.total_thickness_mm
        assert sorted(d.z for d in canvas.surface_draws if d.key[1] == "board") == \
            pytest.approx([-thick, 0.0])
    finally:
        window.view3d_act.setChecked(False)
        panel.reset_state()
        show(order)
        window.realistic_act.setChecked(False)
    assert not canvas.faces and canvas.near_layer() == order[0]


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
