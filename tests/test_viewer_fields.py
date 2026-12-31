"""The viewer: field plots and the calculator's result, headless."""
# ruff: noqa: F811  (the imported fixtures are also argument names)
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from .test_viewer import qapp  # noqa: E402, F401  (a fixture)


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
