"""Pin/trace interactions specific to the SI Lab waveform workbench."""
from __future__ import annotations

import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def plot(app):
    graph = PlotCanvas(whatif=True)
    graph.resize(890, 390)
    graph.show()
    x = np.arange(6, dtype=float)
    graph.set_traces("T3", [Trace("T3.a", x, x), Trace("T3.b", x, 5 - x, 1, "--")],
                     y_label="Voltage", unit="V", levels=(0.8, 2.0))
    app.processEvents()
    graph.canvas.draw()
    yield graph
    graph.close()
    graph.deleteLater()
    app.processEvents()


def test_hover_on_an_edge_while_measurement_is_pinned(plot, app):
    hits = []
    plot.trace_hovered.connect(hits.append)
    plot.jump(0, 0, True)
    before = plot.current
    original = np.asarray(plot.canvas.buffer_rgba()).copy()
    # Move over interpolated line segments rather than exact samples.
    for y in (1.25, 3.75, 2.0):
        sx, sy = plot.axes().transData.transform((1.25, y)) / plot.canvas.device_pixel_ratio
        QTest.mouseMove(plot.canvas, QPoint(round(sx), plot.canvas.height() - round(sy)))
        app.processEvents()
        np.testing.assert_array_equal(plot.canvas.buffer_rgba(), original)
    assert hits[-3:] == [0, 1, -1]
    assert plot.current == before and plot.pin.isChecked()
    assert plot.trace_colour(1) == plot.colours.colours[1]


def test_external_hover_only_highlights_legend_and_keeps_custom_width(plot, app):
    plot.traces[1].width = 0.75
    plot.restyle_trace(1)
    plot.jump(0, 0, True)
    plot.jump(1, 1, False)
    plot._zoom(0.5)
    app.processEvents()
    axis = plot.axes()
    cursors, bounds = plot.cursors, axis.get_xlim()
    lines = [(line, line.get_linewidth(), line.get_alpha()) for line in axis.lines]
    original = np.asarray(plot.canvas.buffer_rgba()).copy()
    hits = []
    plot.trace_hovered.connect(hits.append)
    buttons = [plot.key.widgetForAction(action) for action in plot.key.actions()[:2]]
    for indices in ([0, 1], [1], []):
        plot.set_hovered_traces(indices)
        app.processEvents()
        assert [i for i, b in enumerate(buttons) if b.property("traceHovered")] == indices
        np.testing.assert_array_equal(plot.canvas.buffer_rgba(), original)
    assert plot._trace_lines[1].get_linewidth() == 0.75
    assert plot.axes() is axis and plot.cursors == cursors and axis.get_xlim() == bounds
    assert lines == [(line, line.get_linewidth(), line.get_alpha()) for line in axis.lines]
    assert not hits


def test_legend_double_click_undoes_the_first_click_then_solos_or_restores(plot, app):
    x = np.arange(10, dtype=float)
    plot.set_traces("Set", [Trace(str(i), x, x * i, i) for i in range(3)],
                    y_label="Voltage", unit="V")
    plot.key.actions()[0].trigger()
    app.processEvents()
    hits, doubles, visible = [], [], []
    plot.trace_hovered.connect(hits.append)
    plot.trace_double_clicked.connect(doubles.append)
    plot.traces_changed.connect(lambda: visible.append(plot.visible))
    button = plot.key.widgetForAction(plot.key.actions()[2])
    for _ in range(2):
        # The legend keeps its buttons, or the second press would miss.
        assert button is plot.key.widgetForAction(plot.key.actions()[2])
        app.sendEvent(button, QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
        assert hits[-1] == 2
        app.sendEvent(button, QEvent(QEvent.Type.Leave))
        assert hits[-1] == -1
        # On a real double click, Qt delivers a single click first.
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        QTest.mouseDClick(button, Qt.MouseButton.LeftButton)
        app.processEvents()
    assert doubles == [2, 2]
    # The first click hides the trace. The last visible one cannot be hidden.
    assert visible == [[plot.traces[1]], plot.traces[2:], plot.traces[1:]]
    assert plot.hidden == {0}


def test_legend_clicks_act_at_once(plot, app):
    x = np.arange(10, dtype=float)
    plot.set_traces("Set", [Trace(str(i), x, x * i, i) for i in range(6)],
                    y_label="Voltage", unit="V", split=True)
    buttons = [plot.key.widgetForAction(a) for a in plot.key.actions()[:5]]
    for i in (1, 3):
        QTest.mouseClick(buttons[i], Qt.MouseButton.LeftButton)
    assert plot.hidden == {1, 3}
    assert [b.isChecked() for b in buttons] == [True, False, True, False, True]
    assert [b.font().strikeOut() for b in buttons] == [False, True, False, True, False]
    QTest.mouseClick(buttons[1], Qt.MouseButton.LeftButton)
    assert plot.hidden == {3} and buttons[1].isChecked()


def test_toggling_reuses_the_split_graphs_and_matches_a_fresh_plot(app):
    x = np.linspace(0, 160, 400)
    waves = [Trace(f"run {i}", x, (1 + (i == 4) * 900) * np.sin(x / (i + 3)), i)
             for i in range(6)]

    def shown(hidden, first):
        g = PlotCanvas(whatif=True)
        g.resize(890, 620)
        g.show()
        g.set_traces("Sweep", waves, y_label="Voltage", unit="V", levels=(0.8,), split=True)
        app.processEvents()
        g.canvas.draw()
        for i in first:
            g._toggle(i, False)
            g.canvas.draw()
        axes = list(g._axes)
        for i in first - hidden:
            g._toggle(i, True)
            g.canvas.draw()
        for i in hidden - first:
            g._toggle(i, False)
            g.canvas.draw()
        app.processEvents()
        g.canvas.draw()
        assert len(g._axes) == 4
        looks = [(ax.get_position().bounds, ax.get_xlim(), ax.get_ylim(), ax.get_title(loc="left"),
                  [t.get_text() for t in ax.get_yticklabels()], len(ax.lines)) for ax in g._axes]
        kept = all(a is b for a, b in zip(axes, g._axes, strict=True))
        g.close()
        g.deleteLater()
        return looks, kept

    def same(a, b):
        for (box, *rest), (other, *others) in zip(a, b, strict=True):
            assert box == pytest.approx(other, abs=1e-3)      # under a pixel
            assert rest == others

    # Hiding run 0 brings the large run 4 into view, which needs wider margins.
    direct, _ = shown({0}, set())
    returned, kept = shown({0}, {1})
    assert kept
    same(direct, returned)
    plain_view, _ = shown(set(), set())
    returned, kept = shown(set(), {0})
    assert kept
    same(plain_view, returned)
    assert plain_view[0][0][0] < direct[0][0][0]              # the margin did change


def test_changing_probes_during_click_does_not_toggle_a_new_trace(plot, app):
    button = plot.key.widgetForAction(plot.key.actions()[1])
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    plot.set_traces("T2", [Trace("T2.b", np.arange(4), np.arange(4), 0)],
                    y_label="Voltage", unit="V")
    assert not plot.hidden and plot.visible == plot.traces


def test_hover_keeps_original_index_across_hidden_traces_and_split_pages(plot):
    x = np.arange(5, dtype=float)
    plot.set_traces("Sweep", [Trace(str(i), x, x * i, i) for i in range(7)],
                    y_label="Voltage", unit="V", split=True)
    plot._toggle(0, False)
    plot._next_page()
    plot.canvas.draw()
    hits = []
    plot.trace_hovered.connect(hits.append)
    plot._move(SimpleNamespace(inaxes=plot.axes(1), xdata=2.0, ydata=12.0))
    assert hits == [6]
    plot.clear("Waiting")
    assert hits == [6, -1]
    assert not plot._trace_lines and not plot._highlighted


def test_hit_testing_skips_missing_segments_and_accepts_vertical_edges():
    tr = Trace("step", np.array([0., 1., 1., 2., 3.]), np.array([0., 0., 2., np.nan, 2.]))
    assert tr.distance_px(1.04, 1, 100, 100, 6) == pytest.approx(4)
    assert tr.distance_px(2.2, 2.0, 100, 100, 6) > 6
    assert tr.distance_px(-2.0, 0, 100, 100, 6) > 6


def test_whatif_labels_are_local_to_the_workspace(plot):
    board = PlotCanvas()
    try:
        assert (plot.panel.text(), plot.dual.text()) == ("Plot settings", "Cursors")
        assert (board.panel.text(), board.dual.text()) == ("Inspector", "A/B")
    finally:
        board.deleteLater()
