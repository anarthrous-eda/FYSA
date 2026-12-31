"""The viewer: model helpers (no Qt) and the window, headless.

The window tests run with Qt's offscreen platform; OpenGL may be missing
there, in which case the canvas reports it and everything else still works.
They open a temporary copy of the Sandbox so no project file is written
beside the shipped design.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.project_file import PIN_DRIVER, TAG_AGGRESSOR, TAG_VICTIM, ProjectFile  # noqa: E402
from fysa.tags import resolve_tags  # noqa: E402
from fysa.viewer import model  # noqa: E402
from fysa.viewer.copper import build_copper  # noqa: E402
from fysa.xnets import build_extended_nets  # noqa: E402

from .conftest import SANDBOX  # noqa: E402


@pytest.fixture(scope="module")
def sandbox_copper(sandbox):
    return build_copper(sandbox)


def test_layer_colours_follow_fypa():
    assert model.layer_colour(0, 4) == "#ff0000"
    assert model.layer_colour(3, 4) == "#0000ff"
    assert model.layer_colour(1, 4) == "#bc8e00"


def test_copper_meshes(sandbox, sandbox_copper):
    c = sandbox_copper
    assert set(c.layers) == {1, 39, 40, 32}
    top = c.layers[1]
    assert len(top.vertices) % 3 == 0
    assert int(top.counts.sum()) == len(top.vertices)
    f, n = top.ranges({"P1V_TRACE"})
    v = top.vertices[f[0]:f[0] + n[0]]
    # The 1 mm x 30 mm trace (round caps) lies inside its own shape bounds.
    x0, y0, x1, y1 = c.shapes[(1, "P1V_TRACE")].bounds
    assert v[:, 0].min() >= x0 - 1e-4 and v[:, 0].max() <= x1 + 1e-4
    assert c.net_at(1, (x0 + x1) / 2, (y0 + y1) / 2) == "P1V_TRACE"
    assert c.fill[39] > 0.9            # a plane layer is a full sheet
    assert c.fill[1] < 0.4


def test_net_rows_and_pins(sandbox, sandbox_copper):
    res = build_extended_nets(sandbox)
    tags = resolve_tags({"P1V_TRACE": TAG_VICTIM}, res)
    rows = {r.xnet: r for r in model.net_rows(sandbox, res, tags, [])}
    row = rows["P1V_TRACE"]
    assert row.tag == TAG_VICTIM and row.length_mm == pytest.approx(30.0)
    assert row.layers == "Top Layer"
    j12 = sandbox.component("J12")
    pin1 = next(p for p in j12.pins if p.designator == "1")
    hit = model.pin_at(sandbox, 1, pin1.center.x, pin1.center.y)
    assert hit is not None and (hit.designator, hit.pin, hit.net) == ("J12", "1", "P1V_TRACE")
    proj = ProjectFile()
    proj.set_pin_role("J12", "1", PIN_DRIVER)
    assert model.pin_markers(sandbox, proj) == [(pin1.center.x, pin1.center.y, PIN_DRIVER)]
    b = model.xnet_bounds(sandbox_copper, res.of("P1V_TRACE"))
    assert b is not None and b[0] < pin1.center.x < b[2]


@pytest.fixture
def window(tmp_path, qapp):
    from fysa.viewer.window import FysaWindow
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    w = FysaWindow()
    w.show()
    w.open_design(tmp_path / SANDBOX.name)
    assert w.wait_loaded(300000)
    assert w.board is not None, w.canvas.message
    yield w
    w.close()


@pytest.fixture(scope="session")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from fysa.surface_format import install_default_surface_format
    # Keep the tests' preferences (recent designs, theme) out of the user's
    # real settings.
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    install_default_surface_format()
    app = QApplication.instance() or QApplication([])
    yield app


def test_window_opens_and_lists(window):
    assert window.windowTitle() == f"FYSA -- {SANDBOX.stem}"   # FYPA's "FYPA -- <name>"
    assert len(window.layers_panel.eyes) == 4
    assert window.signal_list.count() == len(window.xnets.xnets)
    assert window.nets_table.rowCount() == len(window.xnets.xnets)
    assert window.stackup_tab.table.rowCount() == len(window.board.stackup.plies)
    # Plane layers, and the Bottom Layer (mostly pour on this board), are
    # drawn faint; the Top Layer is not.
    assert window.canvas.faint_layers == {39, 40, 32}


def test_click_tag_and_save(window, tmp_path):
    x0, y0, x1, y1 = window.copper.shapes[(1, "P1V_TRACE")].bounds
    window._on_canvas_click((x0 + x1) / 2, (y0 + y1) / 2)
    assert window.selected == "P1V_TRACE"
    assert not window.canvas.highlights and not window.canvas.dim_others
    assert window.canvas.selected_nets == {"P1V_TRACE"}
    window.tag_selected(TAG_AGGRESSOR)
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.net_tags == {"P1V_TRACE": TAG_AGGRESSOR}
    tags = window.canvas.highlights.copy()
    assert any("P1V_TRACE" in nets for nets, _ in tags)
    window.clear_selection()
    assert window.selected is None and not window.canvas.selected_nets
    assert window.canvas.highlights == tags


def test_pin_role_marker(window, tmp_path):
    pin = next(p for p in window.board.component("J12").pins if p.designator == "1")
    window.tabs.setCurrentWidget(window.board_page)
    window._on_canvas_click(pin.center.x, pin.center.y)
    assert window.selected_pin is not None
    assert window.tabs.currentWidget() is window.board_page
    assert (window.selected_pin.designator, window.selected_pin.pin) == ("J12", "1")
    window.set_selected_pin_role(PIN_DRIVER)
    assert [(m.role) for m in window.canvas.markers] == [PIN_DRIVER]
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").pin_role("J12", "1") == PIN_DRIVER


def test_find_matches_and_part_numbers():
    from fysa.viewer.find_bar import find_matches, part_number_of
    parts = [("R10", "RC0402-10K"), ("R1", "RC0402-1K"), ("CR1", ""), ("U1", "LM317"),
             ("U2", "R1-REG"), ("R2", "RC0402-1K")]
    assert find_matches("r1", parts) == ["R1", "R10", "U2", "CR1"]
    assert find_matches("RC0402-1K", parts) == ["R1", "R2"]
    assert find_matches("u*", parts) == ["U1", "U2"]
    assert find_matches("r?", parts) == ["R1", "R2"]
    assert find_matches("u2, R1*", parts) == ["R1", "R10", "U2"]
    assert find_matches("", parts) == find_matches("[", parts) == []
    assert part_number_of({"mpn": "ABC-1"}) == "ABC-1"
    assert part_number_of({"Manufacturer Part Number": "*", "Part Number": "X9"}) == "X9"
    assert part_number_of({"Comment": "10k"}) == ""


def test_find_part_selects_its_signals_and_rings_it(window, monkeypatch):
    """Ctrl+F on the Board tab: typing selects nothing; Enter selects the
    part's signals (power and ground left out) and rings it, zooming when
    Zoom to is on (2D only); Esc closes the bar, then clears."""
    from fysa.viewer.prefs import load_find_zoom
    w = window
    bar, cv = w.find_bar, w.canvas
    w.tabs.setCurrentIndex(w._tab_checklist)
    assert not w.find_act.isEnabled()                # the Board tab's
    w.tabs.setCurrentWidget(w.board_page)
    assert w.find_act.isEnabled()
    fits: list = []
    real_fit = cv.fit
    monkeypatch.setattr(cv, "fit", lambda b=None: (fits.append(b), real_fit(b))[1])
    w.find_act.trigger()
    assert bar.isVisible() and bar.zoom_box.isChecked() and bar.zoom_box.isEnabled()
    bar.edit.setText("j12")
    assert bar.count.text() == "1 match" and w.selected is None and not fits
    assert bar.step()
    assert w.selected == "P1V_TRACE" and w.selected_many == [] and cv.find_point is not None
    pins = w.board.component("J12").pins
    assert min(p.center.x for p in pins) <= cv.find_point[0] <= max(p.center.x for p in pins)
    assert len(fits) == 1 and bar.count.text() == "J12   1 of 1"
    # By part number: every connector shares one; Enter steps through them.
    bar.edit.setText("1729128")
    assert len(bar.matches()) == len(w.find_candidates())
    second = bar.matches()[1]
    assert bar.step() and bar.step() and bar.current == second
    # A part with no signal pin is only marked: nothing stays selected.
    bar.zoom_box.setChecked(False)
    assert not load_find_zoom()
    bar.edit.setText("J26")
    assert bar.step() and w.selected is None and cv.find_point is not None
    assert len(fits) == 3
    bar.zoom_box.setChecked(True)
    # Greyed in 3D, where a hit selects without framing.
    w.view3d_act.setChecked(True)
    assert not bar.zoom_box.isEnabled()
    bar.edit.setText("J1")
    n = len(fits)
    assert bar.step() and w.selected == "P1V_1W100L" and len(fits) == n
    w.view3d_act.setChecked(False)
    # Nothing found.
    bar.edit.setText("zz")
    assert bar.count.text() == "No matches" and not bar.step()
    assert not w.find_part("ZZ9")
    # Esc closes the bar and keeps the selection; again clears it and the ring.
    w._on_escape()
    assert not bar.isVisible() and w.selected == "P1V_1W100L"
    w._on_escape()
    assert w.selected is None and cv.find_point is None
    # A click on the board takes the ring away too.
    w.find_part("J12", zoom=False)
    assert cv.find_point is not None
    w._on_canvas_click(-1e6, -1e6)
    assert cv.find_point is None


def test_stackup_edit_saved(window, tmp_path):
    t = window.stackup_tab.table
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "Dielectric 1")
    t.item(row, window.stackup_tab.C_DK).setText("4.25")
    assert window.board.stackup.copper[1].below.dk == pytest.approx(4.25)
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.stackup_overrides == {"Dielectric 1": {"dk": 4.25}}
    window.stackup_tab.reset_all()
    assert window.board.stackup.copper[1].below.dk == pytest.approx(4.8)


def test_rules_apply(window):
    window.max_r_edit.setText("10k")
    window.min_c_edit.setText("")
    window._on_apply_rules()
    assert window.project.xnet_rules == {"max_series_ohm": 10e3, "min_series_farad": None}


def test_nets_table_filter(window):
    window.select("P1V_TRACE")
    window.tag_selected(TAG_VICTIM)
    window.nets_tag_combo.setCurrentIndex(3)        # victims
    shown = [window.nets_table.item(r, 0).text() for r in range(window.nets_table.rowCount())
             if not window.nets_table.isRowHidden(r)]
    assert shown == ["P1V_TRACE"]


def test_impedance_tab_says_which_end_a_path_without_pins_starts_from(window):
    from .design_builder import DesignBuilder
    from .test_coupling import four_layer_stackup

    from fysa.sim.tdr import net_path_profile
    d = DesignBuilder(stackup=four_layer_stackup())
    d.track("SIG", (0, 0), (40, 0))
    tab = window.imp_tab
    tab._show_profile(net_path_profile(d.board(), None, ["SIG"]))
    text = tab.path_note.text()
    assert "starts from the left end" in text[:100] and text.count("no routed pin") == 1


def test_impedance_tab(window):
    tab = window.imp_tab
    tab.compute()
    assert tab.wait(300)
    nets = {r.net for r in tab.rows}
    assert "P1V_TRACE" in nets
    assert tab.table.rowCount() == len(tab.rows)
    tab.target_edit.setText("50")          # marks rows off target; must not fail
    tab.calc_layer.setCurrentIndex(0)
    tab.calc_width.setText("0.1")
    tab.calc_gap.setText("0.1")
    tab.calculate()
    assert "Zdiff" in tab.calc_out.text() and "microstrip" in tab.calc_out.text()
    assert tab.calc_out.text().count("<tr>") == 12          # a row for each property
    # The field view: drawn in the background, odd mode first, then even.
    assert tab.calc_mode.isEnabled()
    assert tab.wait_field()
    ax = tab.field_plot.axes()
    assert "odd mode" in ax.get_title() and ax.images
    assert len(tab.field_plot.figure.axes) == 2            # the plot and its colour bar
    field = tab.field_plot
    assert [grid.name for grid in field.grids] == ["|E|", "Potential"]
    field.jump(0, 0, True)
    assert field.grids[0].sample(field.current) == np.nanmax(field.grids[0].values)
    lock = next(a for a in field.key.actions() if a.text() == "Lock scale")
    lock.trigger()
    limits = ax.images[0].get_clim()
    tab.calc_mode.setCurrentIndex(1)
    assert tab.wait_field()
    assert "even mode" in tab.field_plot.axes().get_title()
    assert tab.field_plot.axes().images[0].get_clim() == limits
    assert not field.pin.isChecked()
    next(a for a in field.key.actions() if a.text() == "Lock scale").trigger()
    tab.calc_gap.setText("")
    tab.calculate()
    assert not tab.calc_mode.isEnabled()
    assert tab.calc_out.text().count("<tr>") == 6 and "Zdiff" not in tab.calc_out.text()
    assert tab.wait_field()
    assert "1 V" in tab.field_plot.axes().get_title()
    tab.calc_width.setText("-1")
    tab.calculate()
    assert "positive" in tab.calc_out.text()


def test_hover_text(window):
    x0, y0, x1, y1 = window.copper.shapes[(1, "P1V_TRACE")].bounds
    text = window.hover_text((x0 + x1) / 2, (y0 + y1) / 2)
    assert text is not None
    assert "P1V_TRACE" in text and "Layer Top Layer" in text and "Trace 1 mm" in text
    window.imp_tab.compute()
    assert window.imp_tab.wait(300)
    assert "Z0" in window.hover_text((x0 + x1) / 2, (y0 + y1) / 2)
    assert window.hover_text(-1000.0, -1000.0) is None


def test_launcher_opens_design(qapp, tmp_path):
    from fysa.viewer.launcher import LauncherWindow
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    lw = LauncherWindow()
    lw.show()
    assert lw.tabs.count() == 2
    lw.open_design(tmp_path / SANDBOX.name)
    win = lw.main_window
    assert win is not None and win.wait_loaded(300000)
    assert win.board is not None
    assert not lw.isVisible()
    lw2 = LauncherWindow()               # the design is now in the recent list
    paths = [Path(e["path"]).name for e in lw2._recent_panel.entries()]
    assert paths and paths[0] == SANDBOX.name
    assert win.windowTitle() == f"FYSA -- {SANDBOX.stem}"   # FYPA's title form
    win.close()
    lw2.close()


def test_3d_view_and_picking(window):
    c = window.canvas
    c.resize(800, 600)
    window.view3d_act.setChecked(True)
    assert c.mode == "3d"
    # Layers sit at their stackup depths: top highest, bottom lowest.
    assert c.layer_z[1] > c.layer_z[39] > c.layer_z[40] > c.layer_z[32]
    c.reset_3d_view()
    c.cam_pitch, c.cam_yaw = 40.0, 25.0
    x0, y0, x1, y1 = window.copper.shapes[(1, "P1V_TRACE")].bounds
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    sx, sy = c.world_to_screen(mx, my)
    assert c.screen_to_world(sx, sy) == pytest.approx((mx, my), abs=1e-6)
    window._on_canvas_click(*c.screen_to_world(sx, sy))
    assert window.selected == "P1V_TRACE"
    window.view3d_act.setChecked(False)
    assert c.mode == "2d"


def test_spacemouse_adapter(window):
    from fysa.viewer.fypa_copies.navlib_camera import camera_matrix_3d
    c = window.canvas
    c.resize(800, 600)
    # 2D: a sideways push pans; FYPA's sign convention (x moves the view left).
    cx = c.cx
    c.apply_spacemouse_motion(0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1)
    assert c.cx < cx
    # 3D: NavLib's camera matrix round-trips through the canvas camera.
    window.view3d_act.setChecked(True)
    c.cam_target = np.array([10.0, 20.0, -0.3])
    m = camera_matrix_3d((10.0, 20.0, -0.3), 30.0, 50.0, 120.0)
    c.apply_navlib_3d_pose(None, m)
    assert (c.cam_yaw, c.cam_pitch, c.cam_dist) == pytest.approx((30.0, 50.0, 120.0), abs=1e-6)
    assert np.allclose(c.navlib_camera_matrix(), m, atol=1e-9)
    yaw = c.cam_yaw
    c.apply_spacemouse_motion(0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.1)    # orbit
    assert c.cam_yaw != yaw
    lo, hi = c.navlib_model_extents()
    assert lo[2] < hi[2]                    # the stack has height in 3D
    window.view3d_act.setChecked(False)
