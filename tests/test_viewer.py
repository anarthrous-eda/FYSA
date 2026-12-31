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


def test_field_colours_are_chosen_and_remembered(field_canvas):
    from PySide6.QtWidgets import QComboBox

    from fysa.plot_style import FIELD_MAP_NAMES, FIELD_MAPS
    from fysa.viewer import prefs
    from fysa.viewer.logo import RAMP

    def box():
        return next(b for b in field_canvas.key.findChildren(QComboBox)
                    if b is field_canvas.key.widgetForAction(field_canvas.key.actionAt(b.pos())))
    assert tuple(FIELD_MAPS) == tuple(FIELD_MAP_NAMES) == prefs.FIELD_COLOURS
    assert prefs.load_field_colours() == "purple_yellow"
    # The default is the logo's own colours.
    assert np.allclose(FIELD_MAPS["purple_yellow"]([0.0, 1.0]),
                       [[int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)] + [1]
                        for _at, c in (RAMP[0], RAMP[-1])])
    plot = field_canvas.show_field(1110, 378, 1, 0.1, 0.2)
    try:
        assert plot._field_image.get_cmap().name == "purple_yellow"
        limits, view = plot._field_image.get_clim(), _limits(plot.axes())
        box().setCurrentIndex(box().findData("blue_orange"))
        assert plot._field_image.get_cmap().name == "blue_orange"
        assert plot._field_image.get_clim() == limits and _limits(plot.axes()) == view
        plot = field_canvas.show_field(1110, 378, 1, 0.1)       # the next solve keeps it
        assert plot._field_image.get_cmap().name == "blue_orange"
        assert box().currentData() == "blue_orange"
    finally:
        prefs.save_field_colours("purple_yellow")


def test_calculator_result_shows_a_layer_name_as_text():
    from fysa.viewer.impedance_tab import _result_table
    text = _result_table([[("Reference", "<img src='x'>")]])
    assert "<img" not in text and "&lt;img" in text


def _slot_filled(plot) -> tuple[float, float]:
    """The share of its slot's width and height the plot covers."""
    ax = plot.axes()
    slot, drawn = ax.get_position(original=True), ax.get_position()
    return drawn.width / slot.width, drawn.height / slot.height


def _limits(ax) -> tuple:
    return (*ax.get_xlim(), *ax.get_ylim())


@pytest.fixture
def field_canvas(qapp, sandbox):
    from fysa.solver2d.board_xsec import trace_field
    from fysa.viewer.plotting import PlotCanvas
    plot = PlotCanvas()

    def show(w, h, *args):
        plot.resize(w, h)
        plot.show()
        plot.set_field("Field", *trace_field(sandbox.stackup, *args))
        qapp.processEvents()
        plot.canvas.draw()
        return plot

    def resize(w, h):
        plot.resize(w, h)
        qapp.processEvents()
        plot.canvas.draw()

    plot.show_field, plot.resize_to = show, resize
    yield plot
    plot.close()


@pytest.mark.parametrize("args", [(1, 0.1), (1, 0.1, 0.2), (39, 0.1), (39, 0.1, 0.2)])
def test_field_plot_fills_a_wide_panel(field_canvas, args):
    plot = field_canvas.show_field(1110, 378, *args)
    ax = plot.axes()
    assert _slot_filled(plot) == pytest.approx((1, 1), abs=0.02)
    assert ax.get_aspect() == 1 and sum(ax.get_xlim()) == pytest.approx(0, abs=1e-9)
    plot.resize_to(1300, 378)
    assert _slot_filled(plot) == pytest.approx((1, 1), abs=0.02)


def test_field_plot_fills_a_tall_panel(field_canvas):
    plot = field_canvas.show_field(700, 800, 1, 0.1, 0.2)       # microstrip: more air
    assert _slot_filled(plot) == pytest.approx((1, 1), abs=0.02)
    plot = field_canvas.show_field(700, 800, 39, 0.1)           # stripline: planes, so centred
    slot, drawn = (plot.axes().get_position(original=o) for o in (True, False))
    assert drawn.height < 0.9 * slot.height
    assert drawn.y0 + drawn.y1 == pytest.approx(slot.y0 + slot.y1)


def test_field_plot_resize_keeps_the_users_zoom(field_canvas, monkeypatch):
    from fysa.solver2d import fem
    from fysa.viewer import field_plot
    plot = field_canvas.show_field(1110, 378, 1, 0.1, 0.2)

    def never(*_a, **_k):
        raise AssertionError("a resize must neither solve nor draw the field again")
    monkeypatch.setattr(fem, "solve_field", never)
    monkeypatch.setattr(field_plot, "draw_field", never)
    ax = plot.axes()
    wide = _limits(ax)
    plot._zoom(0.5)
    zoomed = _limits(ax)
    plot.resize_to(800, 378)
    assert _limits(ax) == zoomed != wide
    plot.nav.home()                             # Fit: the whole view, at the new size
    plot.canvas.draw()
    narrower = _limits(ax)
    assert narrower[1] < wide[1] and _slot_filled(plot) == pytest.approx((1, 1), abs=0.02)
    plot.nav.back()
    plot.canvas.draw()
    assert _limits(ax) == zoomed
    plot.resize_to(1110, 378)
    plot.nav.home()
    plot.canvas.draw()
    assert _limits(ax) == pytest.approx(wide, abs=0.02)


def test_field_plot_measures_and_exports_the_whole_view(field_canvas, tmp_path):
    import csv
    import io
    plot = field_canvas.show_field(1110, 378, 1, 0.1, 0.2)
    ax = plot.axes()
    x0, x1, y0, y1 = _limits(ax)
    assert np.isfinite(plot.grids[0].sample(type(plot.current)(0.98 * x1, 0.5 * y1)))
    plot._zoom(0.5)
    for maximum in (True, False):
        plot.jump(1, 0, maximum, whole=True)    # Entire plot: a point the fitted plot shows
        plot.canvas.draw()
        assert x0 <= plot.current.x <= x1 and y0 <= plot.current.y <= y1
        assert np.isfinite(plot.grids[0].sample(plot.current))
    out = io.StringIO()
    plot.write_csv(out)
    rows = list(csv.reader(io.StringIO(out.getvalue())))
    xs = [float(r[0]) for r in rows[1:]]
    step = plot.grids[0].x[1] - plot.grids[0].x[0]
    assert x0 <= min(xs) < x0 + step and x1 - step < max(xs) <= x1
    assert max(float(r[1]) for r in rows[1:]) <= y1
    before = _limits(ax)
    plot.figure.savefig(tmp_path / "field.png", bbox_inches="tight")
    assert (tmp_path / "field.png").stat().st_size
    assert _limits(ax) == pytest.approx(before)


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


def test_whatif_tab(window, tmp_path):
    tab = window.whatif_tab
    s = tab.new_scenario("Thin prepreg")
    t = tab.stack
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "Dielectric 2")
    t.item(row, 2).setText("0.05")
    tab.add_width_change("Top Layer", 1.0, 0.8)
    assert s.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05}}
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.what_ifs[0]["name"] == "Thin prepreg"
    tab.run()
    assert tab.wait(300)
    res = tab.results[s.id]
    row = next(r for r in res.rows if r.net == "P1V_TRACE")
    assert row.new_width_mm == 0.8
    assert row.z0 < row.base_z0         # thinner prepreg wins over the narrower trace
    assert tab.table.rowCount() == len(res.rows)
    assert tab.status_of(s) == "Solved" and tab.overview.rowCount() == 2
    # Its loss per mm, beside the impedances and summed up in the overview.
    assert tab.loss_results.table.rowCount() == len(res.rows)
    assert tab.overview.item(0, 3).text() == "—"
    assert tab.overview.item(1, 3).text() == f"{res.largest_loss.loss_delta_pct(5e9):+.1f} %"


def test_scenario_replaces_every_dielectric(window, tmp_path):
    """One material on every dielectric, thicknesses and soldermask left as
    they are; the base design's values come back the same way."""
    from fysa.materials import LIBRARY

    from .conftest import menu_entries
    tab = window.whatif_tab
    s = tab.new_scenario("Better laminate")
    m = next(m for m in LIBRARY if m.name.startswith("Very low loss"))
    names = {p.name for p in window.board.stackup.plies if p.kind == "dielectric"}
    s.stackup_overrides["Dielectric 2"] = {"thickness_mm": 0.05, "dk": 9.0}
    menu = menu_entries(tab.material_btn.menu())
    menu[m.name].trigger()
    assert set(s.stackup_overrides) == names and len(names) == 3
    assert all((o["dk"], o["df"]) == (m.dk, m.df) for o in s.stackup_overrides.values())
    assert s.stackup_overrides["Dielectric 2"]["thickness_mm"] == 0.05
    assert _stack_item(tab.stack, "Dielectric 1", 3).text() == f"{m.dk:g}"
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa").what_ifs[0]["stackup_overrides"]
    assert saved == s.stackup_overrides
    menu["Base design's values"].trigger()
    assert s.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05}}


def test_scenario_change_is_greyed_out_without_scenarios(window):
    from fysa.viewer import board_colours as bc
    from fysa.viewer.canvas_controls import NO_SCENARIOS_TIP
    tab, combo = window.whatif_tab, window.colour_combo
    idx = combo.findData(bc.MODE_SCENARIO)

    def menu_entry():
        window.canvas_controls._fill_mode_menu()
        return window.canvas_controls.mode.menu().actions()[idx]

    def offered(on):
        entry = menu_entry()
        assert entry.isEnabled() is on
        assert (entry.toolTip() == NO_SCENARIOS_TIP) is not on

    offered(False)
    for step in (+1, -1):                        # M and Shift+M step over it
        seen = []
        for _ in range(combo.count() - 1):
            window._step_colour_mode(step)
            seen.append(window.colour_mode())
        assert set(seen) == {key for key, _label in bc.MODES} - {bc.MODE_SCENARIO}
        assert window.colour_mode() == bc.MODE_TAGS

    # One that has not been run is enough, and the board says to run it.
    first, second = tab.new_scenario("First"), tab.new_scenario("Second")
    offered(True)
    menu_entry().trigger()
    assert window.colour_mode() == bc.MODE_SCENARIO
    assert "run a scenario" in window._result_colours()[1][0][1]

    # The mode stays until the last scenario goes.
    tab.delete(first)
    offered(True)
    assert window.colour_mode() == bc.MODE_SCENARIO
    tab.delete(second)
    offered(False)
    assert window.colour_mode() == bc.MODE_TAGS and window.canvas.legend == []

    # A project's saved scenarios count as soon as it is opened.
    tab.set_board(window.board, [{"name": "Saved"}])
    offered(True)
    window.set_colour_mode(bc.MODE_SCENARIO)
    tab.set_board(window.board, [])
    offered(False)
    assert window.colour_mode() == bc.MODE_TAGS


def _stack_item(table, name, col):
    return table.item(next(r for r in range(table.rowCount())
                           if table.item(r, 0).text() == name), col)


def test_scenario_results_follow_the_base_design(window, monkeypatch):
    from fysa.viewer import board_colours as bc
    from PySide6.QtWidgets import QApplication, QMessageBox
    tab = window.whatif_tab
    s = tab.new_scenario("Narrow")
    tab.add_width_change("Top Layer", 1.0, 0.8)
    tab.run()
    assert tab.wait(300)
    old = tab.results[s.id]
    tab.board_btn.click()                                  # Show on Board
    assert window.colour_mode() == bc.MODE_SCENARIO
    groups, _legend, title = window._result_colours()
    assert title == "Narrow: impedance change"
    assert any("P1V_TRACE" in nets for nets, _c in groups)

    # A stackup edit: the old numbers are marked, and kept out of a report.
    window._apply_stackup({"Dielectric 2": {"thickness_mm": 0.05}})
    QApplication.processEvents()
    assert tab.status_of(s) == "Out of date"
    assert tab.overview.item(1, tab.overview.columnCount() - 1).text() == "Out of date"
    assert s.id not in tab.current_results()
    assert "out of date" in window._result_colours()[2]
    tab.run()
    assert tab.wait(300)
    assert tab.results[s.id].rows[0].base_z0 != old.rows[0].base_z0
    assert s.id in tab.current_results()

    # Its stackup becomes the design's own; its widths can't.
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a: QMessageBox.StandardButton.Yes)
    tab.base_btn.click()
    assert "trace widths" in said[0]
    tab.undo_change(tab._changes[0])
    assert s.is_empty and tab.status_of(s) == "Not run"
    _stack_item(tab.stack, "Dielectric 2", 3).setText("3")
    QApplication.processEvents()
    tab.base_btn.click()
    QApplication.processEvents()
    assert window.project.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05, "dk": 3.0}}
    ply = next(p for p in window.board.stackup.plies if p.name == "Dielectric 2")
    assert ply.dk == 3.0

    tab.delete_btn.click()
    assert tab.scenarios == [] and tab.current() is None


def test_a_scenario_can_be_stopped(window):
    tab = window.whatif_tab
    s = tab.new_scenario("Slow")
    tab.analysis_boxes["noise"].click()
    assert window.project.viewer_settings["scenario_analyses"] == ["noise"]
    tab.run()
    assert not tab.stop_btn.isHidden()
    tab.stop_btn.click()
    assert tab.wait(120)
    assert s.id not in tab.results and tab.status_of(s) == "Not run"
    assert not tab.run_btn.isHidden() and tab.run_btn.isEnabled()


def test_a_report_does_not_reuse_results_from_before_a_change(window):
    window.coupling_tab.run()
    assert window.coupling_tab.wait(300)
    assert window.current_result(window.coupling_tab) is not None
    window._apply_stackup({"Dielectric 2": {"dk": 3.0}})
    assert window.current_result(window.coupling_tab) is None


def test_report_from_window(window, tmp_path):
    from fysa.report import ReportSettings
    out = tmp_path / "r.html"
    thread = generate_report_for_test(window, out, ReportSettings(z0_target=30.0))
    assert thread is not None
    import time
    end = time.monotonic() + 300
    from PySide6.QtWidgets import QApplication
    while window.last_report is None and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert window.last_report == out
    html = out.read_text(encoding="utf-8")
    assert "Trace impedance" in html and "P1V_TRACE" in html
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").report_settings["z0_target"] == 30.0


def generate_report_for_test(window, out, settings):
    from fysa.viewer.report_dialog import generate_report
    return generate_report(window, str(out), settings, open_after=False)


def test_layers_panel(window, tmp_path):
    lp = window.layers_panel
    lp._isolate(39)                                   # Shift+click L2
    assert window.canvas.visible_layers == {39}
    lp._isolate(39)                                   # again: invert
    assert window.canvas.visible_layers == {1, 40, 32}
    lp._on_all_eye(True)
    assert window.canvas.visible_layers == {1, 39, 40, 32}
    lp._on_all_transp(4)
    assert all(0 < a < 1 for a in window.canvas.layer_opacity.values())
    lp._on_all_fill(False)
    assert not any(window.canvas.layer_solid.values())
    lp._on_item_clicked(lp.items[40])
    assert window.canvas.active_layer == 40
    window._save_project()
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.viewer_settings["physical_layers"]["active"] == 40


def test_features_panel(window):
    from fysa.viewer.features import BOTTOM, TOP
    fp = window.features_panel
    keys = {d.key[0] for d in window.canvas.feature_draws}
    assert {"vias", "pths", "board_outline"} <= keys      # FYPA's defaults
    assert "pads" not in keys
    fp.st["pads"]["both"]["vis"] = "all"
    fp.changed.emit()
    pads = [d for d in window.canvas.feature_draws if d.key[0] == "pads"]
    assert {d.key[1] for d in pads} == {TOP, BOTTOM}
    # Split: the two sides get their own state.
    fp._on_split("pads", True)
    fp.st["pads"][BOTTOM]["vis"] = None
    fp.changed.emit()
    assert {d.key[1] for d in window.canvas.feature_draws if d.key[0] == "pads"} == {TOP}
    # The signals eye draws only the selected signal's pads.
    fp.st["pads"][TOP]["vis"] = "signals"
    window.select("P1V_TRACE")
    (d,) = [d for d in window.canvas.feature_draws if d.key[0] == "pads"]
    mesh = window.features.meshes[d.key]
    assert d.items is not None and {mesh.nets[i] for i in d.items} == {"P1V_TRACE"}
    fp.st["designators"]["both"]["vis"] = "all"
    fp.changed.emit()
    assert len(window.canvas.text_draws) == 26


def test_coupling_tab_on_sandbox(window):
    tab = window.coupling_tab
    window.select("P1V_ARC")
    window.tag_selected(TAG_AGGRESSOR)
    tab.rise.setText("0.5")
    tab.run()
    assert tab.wait(600)
    res = tab.result
    assert res is not None and res.coupling.aggressors == ["P1V_ARC"]
    assert res.coupling.settings.rise_time_ns == 0.5
    assert tab.pairs.rowCount() == len(res.coupling.pairs)
    if res.coupling.pairs:
        tab.pairs.selectRow(0)
        assert window.coupling_pair is not None
        assert len(window.canvas.overlay_lines) > 0


def test_the_coupling_table_keeps_a_useful_order(window):
    from fysa.coupling import BROADSIDE, SAME, PairResult, ScanResult, ScanSettings, Stretch
    from fysa.scan import Phase1Result

    def pair(a, nxt):
        s = Stretch(a, "V", a, "V", SAME, 1, 1, 1.0, 0.1, 0.1, 0.1, nxt, 0.0,
                    (0, 0), (1, 0), (0, 0.2), (1, 0.2))
        return PairResult(a, "V", [s])
    sc = ScanResult([pair("A", 0.01), pair("B", 0.05), pair("C", 0.02)], ["A", "B", "C"],
                    ["V"], "tags", "tags", ScanSettings())
    window.coupling_tab._on_done(Phase1Result(sc, [], ["A"]))
    t = window.coupling_tab.pairs
    assert [t.item(r, 0).text() for r in range(3)] == ["B", "C", "A"]     # worst first
    assert BROADSIDE   # imported for completeness of the scan kinds


def test_recent_list_prefs_and_panel(qapp, tmp_path):
    """FYPA's recent list: newest first, de-duplicated, a Type chip per row,
    the panel refreshing when the list changes."""
    from fysa.viewer import prefs
    from fysa.viewer.launcher import LauncherWindow
    prefs.clear_recent_projects()
    a, b = tmp_path / "a.PrjPcb", tmp_path / "b.kicad_pcb"
    a.write_text("")
    b.write_text("")
    prefs.add_recent_design(str(a))
    prefs.add_recent_design(str(b))
    prefs.add_recent_design(str(a))
    assert prefs.load_recent_designs() == [str(a), str(b)]
    lw = LauncherWindow()
    panel = lw._recent_panel
    assert [e["path"] for e in panel.entries()] == [str(a), str(b)]
    from PySide6.QtWidgets import QLabel
    chips = [panel._table.cellWidget(r, 0).findChild(QLabel) for r in range(2)]
    assert [c.text() for c in chips] == ["Altium", "KiCad"]
    prefs.remove_recent_project_entry({"path": str(b)})
    assert [e["path"] for e in panel.entries()] == [str(a)]     # listener refresh
    prefs.clear_recent_projects()
    assert panel.entries() == []
    lw.close()


def test_launcher_tab_bar_is_neutral(qapp):
    """Only setup tabs get the blue bar (FYPA's scheme); the launcher's is neutral."""
    from fysa.viewer.fypa_copies.theme import _T
    from fysa.viewer.launcher import LauncherWindow
    lw = LauncherWindow()
    assert _T()["tab_bar_neutral"] in lw.tabs.styleSheet()
    assert _T()["accent"] not in lw.tabs.styleSheet()
    lw.close()


def test_sidebar_collapses(window):
    """The Board sidebar collapses and expands like FYPA's (B / the toggle)."""
    window.show()
    assert window.sidebar.isVisible()
    window._toggle_sidebar()
    assert not window.sidebar.isVisible()
    window._toggle_sidebar()
    assert window.sidebar.isVisible()


def test_simulation_tabs(qapp, tmp_path):
    """The Simulation setup tab and the Noise, SI and Channels result tabs on
    a synthetic board with a clock beside an amplifier output."""
    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board
    board = _with_supply_pins(supplied_board()).board()
    w = FysaWindow()
    w.show()
    project = tagged(["SCLK"], ["AIN"])
    w.show_loaded(tmp_path / "synthetic.PrjPcb", board, project, build_copper(board))
    # Setup: a victim pattern through the Signals page, a setting through the form.
    w.sim_setup.vic_patterns.setText("AIN*")
    w.sim_setup._on_rules_changed()
    assert w.project.signal_rules["victim_patterns"] == ["AIN*"]
    assert "victim signal" in w.sim_setup.rules_count.text()
    clock = w.sim_setup.setting_widgets["clock_hz"]
    clock.setText("25")
    w.sim_setup._on_settings_changed()
    assert w.project.sim_settings == {"clock_hz": 25e6}
    rough = w.sim_setup.setting_widgets["roughness_um"]
    assert rough.text() == "1"
    rough.setText("1.5")
    w.sim_setup._on_settings_changed()
    assert w.project.sim_settings == {"clock_hz": 25e6, "roughness_um": 1.5}
    assert rough.text() == "1.5"
    # A part's edge rate (ns in the table, seconds in the project).
    w.sim_setup.part_edit.setText("U1")
    w.sim_setup._add_part()
    w.sim_setup.parts.item(0, 6).setText("2")
    assert w.project.models["parts"]["U1"]["rise_s"] == pytest.approx(2e-9)
    w.sim_setup.parts.item(0, 6).setText("")
    assert "rise_s" not in w.project.models["parts"]["U1"]
    # A PDN export from FYPA: its port map fills the ports table.
    from .test_pdn import port_model_export
    ts = port_model_export(tmp_path)
    w.sim_setup.add_pdn_files([str(ts)])
    files = w.sim_setup.pdn_files
    assert files.rowCount() == 1 and files.item(0, 1).text() == "3V3"
    ports = w.sim_setup.pdn_ports
    assert [ports.item(i, 1).text() for i in range(ports.rowCount())] == ["U1", "U5"]
    assert [ports.item(i, 3).text() for i in range(ports.rowCount())] == ["IC die", "PCB plane"]
    assert "Die C 200 nF" in ports.item(0, 4).text()
    assert "Joint" in w.sim_setup.pdn_status.text()
    assert w.project.models["pdn"]["files"][0]["touchstone"] == str(ts)
    ports.item(0, 2).setText("rail:3V3")
    assert w.project.models["pdn"]["files"][0]["ports"] == {"U1_probe": "rail:3V3"}
    ports.item(0, 2).setText("")
    # Noise.
    w.noise_tab.run()
    assert w.noise_tab.wait(600), w.noise_tab.status.text()
    t = w.noise_tab.victims.table
    assert t.rowCount() == 1 and t.item(0, 0).text() == "AIN"
    assert w.noise_tab.budget.table.rowCount() >= 2      # crosstalk and supply
    assert w.noise_tab.wave_plot.split.isChecked()
    assert len(w.noise_tab.wave_plot.figure.axes) == 2
    spectrum = w.noise_tab.spec_plot
    spectrum.jump(0, 0, True)
    victim = w.noise_tab.result[1].victims[0]
    assert spectrum.current.y == pytest.approx(2e6 * max(victim.spec_v[1:]))
    assert spectrum.current.x > 0
    assert w.coupling_pair is not None
    assert w._results_state.get(w._tab_noise) == ""
    w.noise_tab.w_spacing.setText("3")
    w.noise_tab.run_whatif()
    assert w.noise_tab.wait(600)
    assert w.noise_tab.whatif_result is not None
    assert len(w.noise_tab.whatif_plot.traces) == 2
    assert w.noise_tab.whatif_result.peak_rx_v < w.noise_tab.result[1].victims[0].peak_rx_v
    # SI on the aggressor.
    w.si_tab.run()
    assert w.si_tab.wait(600), w.si_tab.status.text()
    assert w.si_tab.nets.table.rowCount() == 1
    assert w.si_tab.wave_plot.traces and w.si_tab.eye_plot.grids
    # Channels: no pairs, one single-ended net.
    w.channel_tab.singles.setText("SCLK")
    w.channel_tab.run()
    assert w.channel_tab.wait(600), w.channel_tab.status.text()
    assert w.channel_tab.chans.table.rowCount() == 1
    assert w.channel_tab.eye_plot.grids
    sp = w.channel_tab.sp_plot
    assert [tr.name for tr in sp.traces] == ["S21", "S11"]
    sp.jump(0, 1, False)
    assert sp.current.y == min(sp.traces[1].y)
    # A setup change marks the results out of date.
    w.sim_setup._reset_settings()
    assert w._results_state.get(w._tab_noise) == "stale"
    w.close()


def test_settings_pages(window):
    """The Settings tab and the Simulation tab's Settings are pages behind a
    list, as in FYTA and FYPA, and each row says how its page is set."""
    from fysa.sim.settings import settings_fields
    from fysa.viewer.page_list import STATUS_ROLE
    w = window

    def status(tab, key: str) -> str:
        return tab.pages.item(tab.page_keys().index(key)).data(STATUS_ROLE)

    def page(tab, key: str):
        return tab.stack.widget(tab.page_keys().index(key))

    tab = w.settings_tab
    assert tab.page_keys() == ["appearance", "xnets", "variant", "share", "updates"]
    for key, widgets in (("appearance", [w.theme_combo, w.scheme_combo, w.captions_box,
                                         *w.look_combos.values(), *w.colour_btns.values()]),
                         ("xnets", [w.max_r_edit, w.min_c_edit]),
                         ("variant", [w.variant_combo]),
                         ("updates", [w.update_channel_combo])):
        assert all(page(tab, key).isAncestorOf(x) for x in widgets)
    assert status(tab, "appearance") in ("dark", "light")
    assert status(tab, "xnets") == "defaults"
    assert status(tab, "variant") == "design default"
    was = (w.max_r_edit.text(), w.min_c_edit.text())
    w.max_r_edit.setText("10k")
    w._on_apply_rules()
    assert status(tab, "xnets") == "edited"
    w.max_r_edit.setText(was[0])
    w._on_apply_rules()
    assert status(tab, "xnets") == "defaults"

    # A page per group of simulation settings, with every setting on its group's.
    sim = w.sim_setup
    tab = sim.setting_pages
    for name, meta, _default in settings_fields():
        assert page(tab, meta["group"]).isAncestorOf(sim.setting_widgets[name])
    # The pages whose values a pin or part can replace say so, and link there.
    from PySide6.QtWidgets import QLabel

    from fysa.viewer.sim_setup_tab import SETTINGS_NOTES
    for key, text in SETTINGS_NOTES.items():
        note = next(x for x in page(tab, key).findChildren(QLabel) if x.text() == text)
        for title in ("Drivers and receivers", "Parts and power"):
            assert f"<a href='{title}'>" in text
            note.linkActivated.emit(title)
            assert sim.pages.tabText(sim.pages.currentIndex()) == title
    tab.show_page("Losses")
    assert tab.stack.currentWidget() is page(tab, "Losses")
    assert status(tab, "Losses") == status(tab, "Timing") == "defaults"
    sim.setting_widgets["roughness_um"].setText("1.5")
    sim.setting_widgets["losses"].setChecked(False)
    assert w.project.sim_settings == {"losses": False, "roughness_um": 1.5}
    assert status(tab, "Losses") == "2 changed" and status(tab, "Timing") == "defaults"
    sim._reset_settings()
    assert w.project.sim_settings == {} and status(tab, "Losses") == "defaults"


def test_viewer_features(qapp, tmp_path):
    """FYPA's viewer features: toasts instead of a status bar, the readout
    strip, multi-select, the design-changed chip and the Help tab."""
    import time

    from fysa.viewer.copper import build_copper
    from fysa.viewer.design_watch import changed_design_files, design_source_files, snapshot
    from fysa.viewer.fypa_copies.toast import ToastBar
    from fysa.viewer.window import FysaWindow

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board
    board = _with_supply_pins(supplied_board()).board()
    design = tmp_path / "synthetic.kicad_pcb"
    design.write_text("(kicad_pcb)", encoding="utf-8")
    (tmp_path / "synthetic.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
    w = FysaWindow()
    w.show()
    w.show_loaded(design, board, tagged([], []), build_copper(board))
    # Toasts.
    bar = w.statusBar()
    assert isinstance(bar, ToastBar)
    bar.showMessage("hello", 0)
    assert bar.currentMessage() == "hello"
    assert w.pos_label.parent() is not None and "Hover" in w.pos_label.text()
    # Multi-select: Ctrl+click toggles; the tag buttons apply to all.
    names = [x.name for x in w.xnets.xnets][:3]
    w.select(names[0])
    w.toggle_in_selection(names[1])
    w.toggle_in_selection(names[2])
    assert w.selection_names() == names
    assert "3 signals selected" in w.sel_label.text()
    w.toggle_in_selection(names[2])
    assert w.selection_names() == names[:2]
    w.tag_selected(TAG_AGGRESSOR)
    assert all(w.tags.of(n) == TAG_AGGRESSOR for n in names[:2])
    w.nets_table.selectAll()
    assert len(w.selection_names()) == w.nets_table.rowCount()
    w.clear_selection()
    assert w.selection_names() == []
    # Design files: the KiCad board, project and schematics.
    files = {p.name for p in design_source_files(design)}
    assert {"synthetic.kicad_pcb", "synthetic.kicad_sch", "synthetic.kicad_pro"} <= files
    base = snapshot(design)
    assert changed_design_files(base, design) == []
    time.sleep(0.05)
    (tmp_path / "synthetic.kicad_sch").write_text("(kicad_sch (changed))", encoding="utf-8")
    assert changed_design_files(base, design) == ["synthetic.kicad_sch"]
    # The chip appears once a check finds the change (the window recorded the load).
    w.design_watch.check()
    end = time.monotonic() + 5
    while not w.design_watch.changed and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert w.design_watch.changed == ("synthetic.kicad_sch",)
    chip = w.design_watch.chip
    assert chip is not None and chip.isVisible() and "synthetic.kicad_sch" in chip.toolTip()
    # Help: collapsible sections, Expand all.
    from PySide6.QtCore import QUrl
    w.help_tab._on_anchor(QUrl("toggle:*"))
    text = w.help_tab.browser.toPlainText()
    assert "Ctrl+click" in text and "DESIGN CHANGED" in text and "--pdn FILE" in text
    w.help_tab._on_anchor(QUrl("toggle:-"))
    assert "Getting started" in w.help_tab.browser.toPlainText()
    assert w.help_tab.expanded == set()
    w.close()


def test_import_settings_preview_and_live_apply(window, tmp_path):
    """Import Settings: the preview lists only what differs, an unticked row is
    kept, and the window shows the imported colours at once."""
    import json

    from PySide6.QtCore import Qt

    from fysa.viewer import prefs
    from fysa.viewer import settings_file as sf
    from fysa.viewer.settings_file_dialog import ImportSettingsDialog
    w = window
    w.select("P1V_TRACE")
    w.tag_selected(TAG_AGGRESSOR)
    before = (prefs.load_tag_colour(TAG_AGGRESSOR), prefs.load_table_export_plain_numbers())
    f = sf.export_settings(tmp_path / "team")
    assert f.suffix == ".json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["settings"]["colours"]["aggressor"] = "#00aa55"
    doc["settings"]["table_export"]["plain_numbers"] = not before[1]
    f.write_text(json.dumps(doc), encoding="utf-8")
    dlg = ImportSettingsDialog(sf.read_settings_file(f), w)
    assert dlg.table.rowCount() == 2
    names = [dlg.table.item(r, dlg.C_NAME).text() for r in range(2)]
    keep = names.index("Table export: plain numbers")
    dlg.table.item(keep, dlg.C_TICK).setCheckState(Qt.CheckState.Unchecked)
    assert len(dlg.chosen()) == 1
    sf.apply_changes(dlg.chosen())
    w.apply_saved_prefs()
    try:
        assert w.colour_btns[TAG_AGGRESSOR].text() == "#00aa55"
        assert any("P1V_TRACE" in nets and colour == "#00aa55"
                   for nets, colour in w.canvas.highlights)
        assert prefs.load_table_export_plain_numbers() is before[1]   # unticked: kept
    finally:
        prefs.save_tag_colour(TAG_AGGRESSOR, before[0])
        w.apply_saved_prefs()


def test_board_turns_over_and_the_outer_layer_follows(window):
    from PySide6.QtCore import Qt
    c, order = window.canvas, window.canvas.layer_order
    bottom, top = order[0], order[-1]
    cube = window.view_cube
    assert not cube.isVisibleTo(c) and cube.flip.isVisibleTo(c)
    assert window.layers_panel.active == top
    window.turn_act.trigger()
    assert c.from_bottom and cube.flip.isChecked()
    assert c.active_layer == window.layers_panel.active == bottom
    assert window._pick_layers()[0] == bottom
    # In 3D the view cube shows, and its house goes back above the board.
    window.view3d_act.setChecked(True)
    assert cube.isVisibleTo(c) and c.from_bottom
    cube.activate("home")
    c.stop_animation()
    c.set_view_angles(0.0, 89.0, animate=False)
    assert not cube.flip.isChecked() and c.active_layer == top
    # An inner layer stays selected.
    window.layers_panel.set_active(order[1])
    window._on_active_layer(order[1])
    cube.flip.click()
    assert c.from_bottom and c.active_layer == order[1]
    assert cube.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_scale_bar_setting_is_kept(window):
    from fysa.viewer import prefs
    assert window.canvas.scale_bar_layout() is not None
    window.scale_bar_act.setChecked(False)
    assert window.canvas.scale_bar_layout() is None
    assert prefs.load_show_scale_bar() is False
    prefs.save_show_scale_bar(True)
    window.apply_saved_prefs()
    assert window.canvas.show_scale_bar


def test_messages_stack_above_the_view_cube(window):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    window.tabs.setCurrentWidget(window.board_page)
    window.view3d_act.setChecked(True)
    window.statusBar().showMessage("Saved", 5000)
    QTest.qWait(20)
    card = window._toast_bar._status
    cube = window.view_cube
    assert card.isVisible() and cube.isVisible()
    top = cube.mapTo(window, QPoint(0, 0)).y()
    assert card.y() + card.height() <= top
    window.view3d_act.setChecked(False)
    assert card.y() + card.height() > top
