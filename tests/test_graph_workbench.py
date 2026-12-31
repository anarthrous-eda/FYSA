"""Graph controls exercised through their Qt actions with off-screen canvases."""
from __future__ import annotations

import csv
import io
import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent, QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from fysa.viewer.plot_data import Grid, Point, Trace
from fysa.viewer.plotting import PlotCanvas


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def graph(qapp):
    g = PlotCanvas()
    g.resize(840, 430)
    g.show()
    qapp.processEvents()
    yield g
    g.close()
    g.deleteLater()
    qapp.processEvents()


def rows(g):
    data = io.StringIO()
    g.write_csv(data)
    return list(csv.reader(io.StringIO(data.getvalue())))


def menu_action(menu, name):
    return next(a for a in menu.actions() if a.text().startswith(name))


def waves(g):
    x = np.arange(6.0)
    g.set_traces("A bus", [Trace("Source", x, np.array([0, -7, 2, 3, 5, 9])),
                            Trace("Load", x, np.array([10, 3, -4, -6, 1, 2]), 1, "--")],
                 y_label="Amplitude", unit="V")


def test_live_theme_keeps_split_cursors_and_zoom(graph, qapp):
    from fysa.viewer.fypa_copies.theme import (
        _T, apply_app_theme, current_colour_scheme, current_theme_mode,
    )
    from fysa.viewer.live_theme import retheme

    g = graph
    waves(g)
    g.split.trigger()
    g.panel.click()
    g.jump(0, 0, True)
    g.jump(1, 1, False)
    g._zoom(0.5)
    bounds = g.axes().get_xlim()
    mode, scheme = current_theme_mode(), current_colour_scheme()
    try:
        for brightness, palette in (("light", "blue"), ("light", "original"), ("dark", "blue")):
            apply_app_theme(qapp, brightness, scheme=palette)
            retheme(g)
            qapp.processEvents()
            assert _T()["bg_selection"] in g.styleSheet()
            assert g.axes(1).get_xlim() == pytest.approx(bounds)
            assert g.axes(1).lines[0].get_color() == g.colours.colours[1]
            assert g.inspector.isVisible() and g.pin.isChecked()
            assert g.cursors == [Point(5, 9), Point(3, -6)]
    finally:
        apply_app_theme(qapp, mode, scheme=scheme)
        retheme(g)


def test_graph_export_respects_text_setting_and_keeps_numbers(graph, monkeypatch):
    from fysa.viewer import prefs

    graph.set_traces("Supply", [Trace("+3V3", np.arange(2), np.array([-1, 1]))],
                     y_label="Amplitude", unit="V")
    monkeypatch.setattr(prefs, "load_table_export_excel_text", lambda: True)
    assert rows(graph)[1] == ['="+3V3"', "0", "", "-1"]
    monkeypatch.setattr(prefs, "load_table_export_excel_text", lambda: False)
    assert rows(graph)[1] == ["+3V3", "0", "", "-1"]


def test_finite_extrema_and_section_gaps():
    t = Trace("measured", np.arange(6.0), np.array([np.nan, -np.inf, -7, 4, 4, np.inf]))
    assert t.extreme(True) == Point(3, 4)
    assert t.extreme(False, (4, 2)) == Point(2, -7)
    assert t.extreme(True, (0, 1)) is None
    assert t.extreme(False, (6, 9)) is None
    s = Trace("sections", np.array([0, 8]), np.array([46, 57]), ends=np.array([6, 15]))
    assert s.extreme(True) == Point(11.5, 57)
    assert s.extreme(False, (4, 9)) == Point(5, 46)
    assert s.extreme(False, (6.1, 7.9)) is None
    assert np.isnan(s.sample(7)) and s.sample(8) == 57
    assert np.isnan(s.coordinates()[1][2])


def test_sections_that_touch_are_joined_and_can_slope(graph):
    # A pad, a slope down to a level stretch, a via's height, a level stretch.
    x, ends = np.array([0.0, 1, 3, 7]), np.array([1.0, 3, 6, 9])
    s = Trace("Zdiff", x, np.array([70.0, 112, 98, 98]), ends=ends,
              y_ends=np.array([70.0, 100, 98, 98]))
    px, py = s.coordinates()
    assert px[:6].tolist() == [0, 1, 1, 1, 3, 3]            # upright at 1, not a gap
    assert py[:6].tolist() == [70, 70, 70, 112, 100, 100]
    assert np.flatnonzero(np.isnan(py)).tolist() == [8, 11]
    assert s.sample(0.5) == 70 and s.sample(1) == 112 and s.sample(2) == pytest.approx(106)
    assert s.sample(4) == 98 and np.isnan(s.sample(6.5))
    assert s.extreme(True) == Point(1, 112) and s.extreme(False) == Point(0.5, 70)
    assert s.extreme(True, (2, 5)) == Point(2, 106)
    assert s.extreme(False, (2, 5)) == Point(4, 98)
    assert s.extreme(True, (6.2, 6.8)) is None
    graph.set_traces("Pair", [s], y_label="Zdiff", unit="Ω", x_unit="mm")
    assert rows(graph)[0][-1] == "End Zdiff (Ω)" and rows(graph)[2][1:] == ["1.0", "3.0", "112.0",
                                                                            "100.0"]


def test_context_menu_and_inspector_jump_different_cursors(graph, qapp):
    g = graph
    waves(g)
    g.dual.trigger()
    g.panel.click()
    qapp.processEvents()
    a, b = g.buttons
    a.click()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5),
                              a.mapToGlobal(QPoint(5, 5)))
    qapp.sendEvent(a, event)
    menu = a.menu()
    assert menu.isVisible()
    source = menu_action(menu, "Source").menu()
    source.aboutToShow.emit()
    high = menu_action(source, "Maximum")
    assert "9 V" in high.text()
    high.trigger()
    menu.close()
    assert g.current == Point(5, 9)
    assert g.pin.isChecked() and a.isChecked()
    g.inspector.signal_box.setCurrentIndex(1)
    g.inspector.signal_box.activated.emit(1)
    buttons = g.inspector.rows[1].findChildren(QToolButton)
    next(t for t in buttons if t.text() == "Minimum").click()
    assert g.cursors == [Point(5, 9), Point(3, -6)]
    assert b.isChecked() and "−2 ns" in g.readout.text()
    assert "A max  Source  9 V" in a.toolTip()
    assert "B min  Load  −6 V" in b.toolTip()
    assert "Source" in g.readout.toolTip() or "Source" in g.readout.text()
    assert "−8 V" in g.inspector.readings.text()
    assert g.pin.isChecked()
    b.click()
    assert not g.pin.isChecked()
    g._key(SimpleNamespace(key="right"))
    assert g.cursors[0] == Point(5, 9) and g.cursors[1].x == 4
    assert "B min" not in b.toolTip() and "A max" in a.toolTip()
    g._key(SimpleNamespace(key="escape"))
    assert not g.pin.isChecked()


def test_zoom_scope_and_split_history(graph, qapp):
    g = graph
    waves(g)
    g.tools.actions()[3].trigger()  # zoom in at the centre
    lo, hi = g.axes().get_xlim()
    assert 0 < lo < 2 < 3 < hi < 5
    g.split.trigger()
    qapp.processEvents()
    assert len(g.figure.axes) == 2
    assert g.axes(1).get_xlim() == pytest.approx((lo, hi))
    assert g.axes().get_ylim() == g.axes(1).get_ylim()
    g.jump(0, 0, True)
    assert g.current == Point(3, 3)
    menu = g.buttons[0].menu()
    menu.aboutToShow.emit()
    all_samples = menu_action(menu, "Entire plot").menu()
    all_samples.aboutToShow.emit()
    source = menu_action(all_samples, "Source").menu()
    source.aboutToShow.emit()
    menu_action(source, "Maximum").trigger()
    assert g.current == Point(5, 9)
    assert g.axes(1).get_xlim()[1] >= 5
    g.split.trigger()
    assert len(g.figure.axes) == 1 and g.current == Point(5, 9)
    g.key.actions()[0].trigger()
    assert g.visible == g.traces[1:]
    assert g.inspector.signal_box.currentText() == "Load"
    g.key.actions()[1].trigger()
    assert len(g.visible) == 1
    assert {row[0] for row in rows(g)[1:]} == {"Load"}
    g.clear("Waiting")
    assert g.footer.isHidden() and not g.pin.isChecked()
    assert not g.series and not g.axes().lines


def test_chart_focus_keeps_cursor_shortcuts_local(graph, qapp):
    g = graph
    waves(g)
    g.dual.trigger()
    shortcut = QShortcut(QKeySequence("A"), g)
    tagged = []
    shortcut.activated.connect(lambda: tagged.append(True))
    g.canvas.setFocus()
    qapp.processEvents()
    QTest.keyClick(g.canvas, Qt.Key.Key_A)
    assert g.active == 0 and not tagged
    QTest.keyClick(g.canvas, Qt.Key.Key_B)
    assert g.active == 1
    g.jump(1, 1, True)
    QTest.keyClick(g.canvas, Qt.Key.Key_Right)
    assert g.current.x == 1
    QTest.keyClick(g.canvas, Qt.Key.Key_Escape)
    assert not g.pin.isChecked()


def test_large_sweep_search_and_jump_to_later_lane(graph, qapp):
    g = graph
    x = np.arange(5.0)
    g.set_traces("Sweep", [Trace(f"Run {i}", x, x * i, i) for i in range(20)],
                 y_label="Voltage", unit="V")
    g.split.trigger()
    g.panel.click()
    g.inspector.search.setText("Run 18")
    assert g.inspector.listing.item(0).isHidden()
    assert not g.inspector.listing.item(18).isHidden()
    g.inspector.listing.itemActivated.emit(g.inspector.listing.item(18))
    assert g.inspector.signal_box.currentText() == "Run 18"
    assert g.axes(2).lines[0].get_label() == "Run 18"
    menu_action(g.key, "Next group").trigger()
    assert g.inspector.signal_box.currentText() == "Run 0"
    g.inspector.listing.item(18).setCheckState(Qt.CheckState.Unchecked)
    assert 18 in g.hidden
    g.jump(1, 18, True)
    qapp.processEvents()
    assert g.cursors[1] == Point(4, 76)
    assert g.axes(2).lines[0].get_label() == "Run 19"
    assert g.inspector.signal_box.currentText() == "Run 19"
    assert g.area.verticalScrollBar().value() > 0
    assert not g.grab().isNull()


def test_more_traces_button_shows_only_while_the_panel_is_closed(graph):
    g = graph
    x = np.arange(5.0)
    g.set_traces("Sweep", [Trace(f"Run {i}", x, x * i, i) for i in range(6)],
                 y_label="Voltage", unit="V")
    more = menu_action(g.key, "1 more")
    assert more.isVisible()
    more.trigger()
    assert g.panel.isChecked() and g.inspector.isVisible()
    assert not more.isVisible()
    g.inspector.listing.item(5).setCheckState(Qt.CheckState.Unchecked)     # rebuilds the key
    assert not menu_action(g.key, "1 more").isVisible()
    g.panel.click()
    assert menu_action(g.key, "1 more").isVisible()


def test_spectrum_jumps_and_exports_below_log_floor(graph):
    g = graph
    t = Trace("RX", np.arange(1.0, 5.0), np.array([1e-13, 100.0, 0.0, 2.0]))
    g.set_traces("Harmonics", [t], x_label="Frequency", x_unit="MHz",
                 y_label="Amplitude", unit="µV", spectrum=True)
    assert g.axes().get_yscale() == "log"
    menu = g.buttons[0].menu()
    menu.aboutToShow.emit()
    menu_action(menu, "Minimum").trigger()
    assert g.current == Point(3, 0)
    assert menu_action(g.key, "Full range").isChecked()
    assert [float(row[-1]) for row in rows(g)[1:]] == list(t.y)


def test_grid_jumps_respect_mask_and_both_axes(graph):
    g = graph
    v = np.array([[np.nan, 42, 10], [12, 3, 0]])
    grid = Grid("Field", np.array([1, 2, 3]), np.array([4, 5]), v, "V/mm")
    assert grid.extreme(True) == Point(2, 4)
    assert np.isnan(grid.sample(Point(6, 4)))
    assert grid.extreme(False, (1, 2), (4.2, 5)) == Point(2, 5)
    assert grid.extreme(True, (0, 1), (3, 4)) is None
    eye = SimpleNamespace(t_edges=np.arange(4), v_edges=np.arange(3), n_traces_total=50,
                          extent=(0, 3, 0, 2), counts=np.nan_to_num(v).astype(int),
                          t_ui=np.arange(4.0), folds=np.ones((50, 6)), centre_ui=1.5)
    g.set_eye("Clock", eye, thresholds=(0.3, 1.7))
    g.jump(0, 0, True)
    assert g.current == Point(1.5, 0.5)
    assert "42" in g.readout.text()
    assert rows(g)[2] == ["1.5", "0.5", "42"]
    assert not g.split.isVisible()
    menu_action(g.key, "VIL").trigger()
    assert not any(line.get_visible() for line in g.layers["VIL / VIH"])


def test_save_graph_has_title_and_trace_names_without_mutating_plot(graph, monkeypatch):
    g = graph
    waves(g)
    target = io.BytesIO()

    def save():
        g.figure.savefig(target, format="svg")

    monkeypatch.setattr(g.nav, "save_figure", save)
    menu_action(g.more.menu(), "Save graph").trigger()
    svg = target.getvalue()
    assert all(word in svg for word in [b"A bus", b"Source", b"Load"])
    assert not g.figure.legends and not g.figure.texts


def test_report_keys_and_command_line_figure_for_large_sweeps(tmp_path):
    from fysa.prelayout.cli import plot_result
    from fysa.prelayout.report import waveform_figures

    x = np.arange(5.0)
    from fysa.prelayout.metrics import ReceiverMetrics
    receiver = ReceiverMetrics("RX", False, probe="RX.in", vinh=2, vinl=0.8)
    cases = [SimpleNamespace(t=x * 1e-9, error="", case=SimpleNamespace(label=f"Run {i}"),
                             metrics=[receiver],
                             probes={"RX.in": SimpleNamespace(v=x * i / 16, diff=False)})
             for i in range(20)]
    result = SimpleNamespace(name="Sweep", cases=cases)
    figures = waveform_figures(result)
    assert len(figures) == 2
    assert all(label == "RX.in" and png.startswith(b"\x89PNG") for label, png in figures)
    path = tmp_path / "overlay.svg"
    plot_result(result, path)
    assert b"Run 19" in path.read_bytes()
