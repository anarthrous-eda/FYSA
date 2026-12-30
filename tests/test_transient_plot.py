"""Offscreen exercise of the transient probe selector and shared cursor."""
from __future__ import annotations

import csv
import io

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.viewer.transient_plot import TransientPlot


@pytest.fixture
def plot():
    app = QApplication.instance() or QApplication([])
    p = TransientPlot()
    p.resize(480, 165)
    p.show()
    app.processEvents()
    yield p
    p.close()


def test_cursor_drag_and_zoom_use_seconds_without_feedback(plot):
    t = np.linspace(0, 1e-9, 1001)
    plot.set_curves(t, {"Source": t * 1e9, "Load": t * 2e9}, {"Port": t * 1e6})
    seen = []
    plot.cursorMoved.connect(seen.append)
    plot.set_cursor(.375e-9)
    assert plot.readouts["Source"].text() == "0.375"
    assert seen == []
    QTest.mouseClick(plot.canvas, Qt.MouseButton.LeftButton,
                     pos=plot.canvas.area().center().toPoint())
    assert seen[-1] == pytest.approx(5e-10, abs=4e-12)
    plot.zoom(2)
    assert plot.view[1] - plot.view[0] == pytest.approx(5e-10)
    plot.reset_zoom()
    assert plot.view == (0., 1e-9)
    plot.checks["Source"].setChecked(False)
    plot.grab()
    assert list(plot.canvas.paths) == ["Load"]
    plot.mode.setCurrentIndex(1)
    plot.set_cursor(5e-10)
    assert float(plot.readouts["Port"].text()) == pytest.approx(.5)
    plot.grab()
    assert list(plot.canvas.paths) == ["Port"]
    plot.mode.setCurrentIndex(0)
    assert not plot.checks["Source"].isChecked()
    stream = io.StringIO()
    plot.write_csv(stream)
    rows = list(csv.reader(io.StringIO(stream.getvalue())))
    assert len(rows) == len(t) + 1 and "Port (A)" in rows[0][-1]
    np.testing.assert_allclose(list(map(float, rows[-1])), [1e-9, 1., 2., .001])


def test_frequency_cursor_and_peak_preserving_decimation(plot):
    freq = np.geomspace(1e3, 1e9, 16001)
    z = np.zeros_like(freq)
    z[13] = 8.
    plot.set_curves(freq, dict.fromkeys(("Magnitude", "A", "B", "C", "Optimised"), z),
                    {}, frequency=True)
    plot.resize(800, 255)
    plot.grab()
    assert plot.canvas.paths["Magnitude"].boundingRect().height() > 50
    assert plot.checks["Optimised"].isChecked() and not plot.checks["C"].isChecked()
    calls = []
    plot.cursorMoved.connect(calls.append)
    QTest.mouseClick(plot.canvas, Qt.MouseButton.LeftButton,
                     pos=plot.canvas.area().center().toPoint())
    assert calls[-1] == pytest.approx(1e6, rel=.04)
    assert "MHz" in plot.position.text() or "kHz" in plot.position.text()
    plot.set_curves(np.array([]), {}, {})
    assert not plot.csv_button.isEnabled()
    assert not plot.canvas.paths
    plot.grab()
