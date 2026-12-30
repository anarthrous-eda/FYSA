"""Compact QPainter scope with a cursor shared by the transient displays."""
from __future__ import annotations

import csv
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMessageBox, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from fysa.atomic_write import replacing
from fysa.spreadsheet import excel_text
from fysa.viewer import prefs
from fysa.viewer.plain_text import plain

_COLOURS = ("#62dbff", "#ffb45d", "#8be199", "#c0a7ff", "#ff8299", "#f8e293",
            "#56e2c3", "#99b8ff", "#f797dc", "#b4d884")
_FG = "#d2dfed"
_BG = "#101a27"
_GRID = "#28394b"
_MUTED = "#91a9c0"
_CENTRE = Qt.AlignmentFlag.AlignCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _ticks(lo: float, hi: float, count: int) -> np.ndarray:
    step = (hi - lo) / max(1, count)
    base = 10. ** math.floor(math.log10(step))
    step = next(n * base for n in (1, 2, 2.5, 5, 10, 20) if n * base >= step)
    return np.arange(math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9) + 1) * step


def _curve(x: np.ndarray, y: np.ndarray, width: int) -> QPolygonF:
    """Keep the peaks of long records, even on the first unzoomed view."""
    if x.size > width * 4:
        # Min and max of each pixel column, in their original time order.
        bounds = np.r_[0, 1 + np.flatnonzero(np.diff(np.floor(x))), len(x)]
        indices = []
        for start, end in zip(bounds[:-1], bounds[1:], strict=True):
            part = y[start:end]
            indices.extend(sorted((start + part.argmin(), start + part.argmax())))
        x, y = x[indices], y[indices]
    return QPolygonF([QPointF(a, b) for a, b in zip(x, y, strict=True)])


class _Scope(QWidget):
    def __init__(self, owner: TransientPlot):
        super().__init__(owner)
        self.plot = owner
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Drag to measure. Scroll to zoom. Double-click to reset.")
        self.paths: dict[str, QPolygonF] = {}
        self.low, self.high = -1., 1.

    def area(self) -> QRectF:
        return QRectF(54, 10, max(1, self.width() - 75), max(1, self.height() - 36))

    def invalidate(self) -> None:
        self.paths.clear()
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.invalidate()

    def _screen(self, x):
        lo, hi = self.plot.view
        return self.area().left() + (x - lo) / (hi - lo) * self.area().width()

    def _sample(self, x: float) -> float:
        area = self.area()
        frac = min(1., max(0., (x - area.left()) / area.width()))
        lo, hi = self.plot.view
        return self.plot.from_axis(lo + frac * (hi - lo))

    def _move(self, x: float) -> None:
        if len(self.plot.time_s):
            value = self._sample(x)
            self.plot.set_cursor(value)
            self.plot.cursorMoved.emit(value)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._move(event.position().x())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._move(event.position().x())

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.plot.reset_zoom()

    def wheelEvent(self, event) -> None:  # noqa: N802
        self.plot.zoom(1.35 ** (event.angleDelta().y() / 120), self._sample(event.position().x()))
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        p = self.plot
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and len(p.time_s):
            right = event.key() == Qt.Key.Key_Right
            j = int(np.searchsorted(p.time_s, p.cursor_s, "right" if right else "left"))
            p.set_cursor(float(p.time_s[min(j, len(p.time_s) - 1) if right else max(0, j - 1)]))
            p.cursorMoved.emit(p.cursor_s)
        else:
            super().keyPressEvent(event)

    def _y(self, value):
        r = self.area()
        return r.bottom() - (value - self.low) / (self.high - self.low) * r.height()

    def _prepare(self) -> None:
        p = self.plot
        i, j = np.searchsorted(p.axis, p.view)
        section = slice(max(0, i - 1), j + 1)
        traces = {k: p.data[k][section] for k, check in p.checks.items() if check.isChecked()}
        if not traces:
            return
        low = min(float(np.min(y)) for y in traces.values())
        high = max(float(np.max(y)) for y in traces.values())
        pad = (high - low) * .08 or abs(high) * .1 or 1.
        self.low, self.high = low - pad, high + pad
        x = self._screen(p.axis[section])
        self.paths = {k: _curve(x, self._y(y), self.width()) for k, y in traces.items()}

    def paintEvent(self, event) -> None:  # noqa: N802
        p = self.plot
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(_BG))
            painter.setPen(QColor(_MUTED))
            if not self.paths:
                self._prepare()
            if not self.paths:
                painter.drawText(self.rect(), _CENTRE, "Select a probe" if p.data else "No data")
                return
            r = self.area()
            lo, hi = p.view
            x_ticks = _ticks(lo, hi, int(r.width() / 66))
            y_ticks = _ticks(self.low, self.high, int(r.height() / 27))
            for tick in x_ticks:
                x = self._screen(tick)
                painter.setPen(QColor(_GRID))
                painter.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                painter.setPen(QColor(_MUTED))
                text = p.x_label(p.from_axis(tick), 4)
                width = self.fontMetrics().horizontalAdvance(text) + 4
                left = min(x - width / 2, self.width() - width)
                painter.drawText(QRectF(left, r.bottom() + 3, width, 19), _CENTRE, text)
            for tick in y_ticks:
                y = self._y(tick)
                painter.setPen(QColor("#455c72" if tick == 0 else _GRID))
                painter.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                painter.setPen(QColor(_MUTED))
                painter.drawText(QRectF(1, y - 10, 47, 20), _RIGHT, f"{tick:.3g}")
            painter.setClipRect(r.adjusted(-1, -1, 1, 1))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for k, path in self.paths.items():
                painter.setPen(QPen(QColor(p.colours[k]), 1.6))
                painter.drawPolyline(path)
            x = self._screen(p.to_axis(p.cursor_s))
            painter.setPen(QPen(QColor(_FG), 1., Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            painter.setPen(QPen(QColor(_BG), 1.2))
            for k in self.paths:
                painter.setBrush(QColor(p.colours[k]))
                painter.drawEllipse(QPointF(x, self._y(p.value(k))), 3.6, 3.6)


class TransientPlot(QWidget):
    """SI inputs and cursor (seconds, or Hz in the impedance view).
    The chart switches units as a group. Current is displayed in mA."""
    cursorMoved = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("transientPlot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(350, 145)
        self.setStyleSheet(f"""
            QWidget#transientPlot, QWidget#legend {{ background: {_BG}; color: {_FG}; }}
            QWidget#transientPlot QLabel {{ color: {_FG}; background: transparent; }}
            QWidget#transientPlot QCheckBox {{ background: transparent; spacing: 5px; }}
            QWidget#transientPlot QComboBox, QWidget#transientPlot QToolButton {{
                background: #1c2b3e; color: {_FG}; padding: 2px 6px;
                border: 1px solid #344962; border-radius: 4px; min-height: 18px; }}
            QWidget#transientPlot QToolButton:hover {{ background: #2d455e; }}
            QWidget#transientPlot QToolButton:disabled {{ color: #68849e; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 3)
        layout.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(5)
        layout.addLayout(row)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Displayed quantity")
        self.mode.currentIndexChanged.connect(self._select)
        row.addWidget(self.mode)
        self.position = QLabel()
        row.addWidget(self.position, 1)

        def button(text, tip, callback):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(plain(tip))
            b.setAccessibleName(tip)
            b.clicked.connect(callback)
            row.addWidget(b)
            return b

        button("−", "Zoom out", lambda: self.zoom(.5))
        button("+", "Zoom in at cursor", lambda: self.zoom(2.))
        button("Reset", "Show the full record", self.reset_zoom)
        self.csv_button = button("CSV", "Export all probes to CSV", self._export)
        body = QHBoxLayout()
        body.setSpacing(2)
        layout.addLayout(body, 1)
        self.canvas = _Scope(self)
        body.addWidget(self.canvas, 1)
        self.legend = QScrollArea()
        self.legend.setFrameShape(QFrame.Shape.NoFrame)
        self.legend.setWidgetResizable(True)
        self.legend.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.addWidget(self.legend)
        self.set_curves(np.array([]), {}, {})

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.legend.setFixedWidth(min(300, max(158, self.width() // 3)))
        self._fit_names()

    def _fit_names(self) -> None:
        space = self.legend.width() - 112
        for k, cb in self.checks.items():
            text = cb.fontMetrics().elidedText(k, Qt.TextElideMode.ElideMiddle, space)
            cb.setText(text.replace("&", "&&"))

    def set_curves(self, time_s: np.ndarray, voltages: dict[str, np.ndarray],
                   currents: dict[str, np.ndarray], *, frequency=False) -> None:
        t = np.asarray(time_s, dtype=float)
        if t.ndim != 1 or not np.isfinite(t).all() or np.any(np.diff(t) <= 0):
            raise ValueError("The plot axis must be finite and increasing.")
        if any(np.shape(v) != t.shape or not np.isfinite(v).all()
               for series in (voltages, currents) for v in series.values()):
            raise ValueError("Each probe needs one finite value per sample.")
        self.time_s = t
        self.frequency = frequency
        self.log = frequency and len(t) > 1 and t[0] > 0 and t[-1] >= 100 * t[0]
        self.axis = np.log10(t) if self.log else t
        self.cursor_s = float(t[0]) if len(t) else 0.
        self._series = {}
        if len(t) > 1:
            if voltages:
                self._series["Impedance (Ω)" if frequency else "Voltage (V)"] = voltages
            if currents:
                self._series["Current (mA)"] = currents
        self._enabled = {}
        for mode, probes in self._series.items():
            # Comparison sweeps end with the optimised case. Show it together
            # with the starting probes instead of only showing the baseline.
            names = list(probes)
            visible = names[:3] + names[-1:] if frequency else names[:4]
            self._enabled[mode] = set(visible)
        self.mode.blockSignals(True)
        self.mode.clear()
        self.mode.addItems(list(self._series) or ["Voltage (V)"])
        self.mode.blockSignals(False)
        self.csv_button.setEnabled(bool(self._series))
        self._select()
        self.reset_zoom()

    def _select(self) -> None:
        mode = self.mode.currentText()
        series = self._series.get(mode, {})
        self.data = {k: np.asarray(v) * 1000. if mode == "Current (mA)" else np.asarray(v)
                     for k, v in series.items()}
        self.colours = {k: _COLOURS[i % len(_COLOURS)] for i, k in enumerate(series)}
        self.checks: dict[str, QCheckBox] = {}
        self.readouts: dict[str, QLabel] = {}
        widget = QWidget()
        widget.setObjectName("legend")
        grid = QGridLayout(widget)
        grid.setContentsMargins(4, 3, 3, 4)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(0, 1)
        for i, key in enumerate(series):
            cb = QCheckBox()
            cb.setToolTip(plain(key))
            cb.setAccessibleName(key)
            cb.setChecked(key in self._enabled[mode])
            cb.setStyleSheet(f"color: {self.colours[key]};")
            cb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            cb.toggled.connect(self._changed)
            self.checks[key] = cb
            grid.addWidget(cb, i, 0)
            value = QLabel()
            value.setAlignment(_RIGHT)
            value.setFixedWidth(68)
            self.readouts[key] = value
            grid.addWidget(value, i, 1)
        grid.setRowStretch(len(series), 1)
        self.legend.setWidget(widget)
        self._fit_names()
        self._changed()

    def _changed(self) -> None:
        self._enabled[self.mode.currentText()] = {k for k, b in self.checks.items() if b.isChecked()}
        self.set_cursor(self.cursor_s)
        self.canvas.invalidate()

    def x_label(self, x: float, digits: int) -> str:
        if self.frequency:
            units = ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1., "Hz"))
        else:
            units = ((1., "s"), (1e-3, "ms"), (1e-6, "µs"), (1e-9, "ns"), (1e-12, "ps"))
        mag = abs(x) if self.log else max(abs(self.time_s[0]), abs(self.time_s[-1]))
        factor, suffix = next(((s, u) for s, u in units if mag >= s), units[-1])
        return f"{x / factor:.{digits}g} {suffix}"

    def value(self, name: str) -> float:
        j = min(len(self.time_s) - 1, max(1, int(np.searchsorted(self.time_s, self.cursor_s))))
        section = slice(j - 1, j + 1)
        return float(np.interp(self.cursor_s, self.time_s[section], self.data[name][section]))

    def set_cursor(self, t_s: float) -> None:
        if len(self.time_s):
            self.cursor_s = max(float(self.time_s[0]), min(float(t_s), float(self.time_s[-1])))
            self.position.setText(self.x_label(self.cursor_s, 6))
            for key, label in self.readouts.items():
                label.setText(f"{self.value(key):.4g}" if self.checks[key].isChecked() else "—")
        else:
            self.position.clear()
        self.canvas.update()

    def to_axis(self, x: float) -> float:
        return math.log10(x) if self.log else x

    def from_axis(self, x: float) -> float:
        return 10. ** x if self.log else x

    def reset_zoom(self) -> None:
        self.view = (float(self.axis[0]), float(self.axis[-1])) if len(self.axis) > 1 else (0., 1.)
        self.canvas.invalidate()

    def zoom(self, factor: float, at: float | None = None) -> None:
        if len(self.axis) < 2:
            return
        a, b = self.view
        x = self.to_axis(self.cursor_s if at is None else at)
        if x < a or x > b:
            x = (a + b) / 2
        full = float(self.axis[-1] - self.axis[0])
        w = min(full, max(full / 10000, (b - a) / factor))
        lo = max(self.axis[0], min(self.axis[-1] - w, x - (x - a) * (w / (b - a))))
        self.view = (float(lo), float(lo + w))
        self.canvas.invalidate()

    def write_csv(self, stream) -> None:
        """Export full-resolution records, including unchecked probes, in SI units."""
        out = csv.writer(stream)
        header = ["Frequency (Hz)" if self.frequency else "Time (s)"]
        columns = [self.time_s]
        label = excel_text if prefs.load_table_export_excel_text() else str
        for mode, traces in self._series.items():
            unit = "A" if mode == "Current (mA)" else "Ω" if self.frequency else "V"
            header.extend(label(f"{k} ({unit})") for k in traces)
            columns.extend(traces.values())
        out.writerow(header)
        out.writerows(zip(*columns, strict=True))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export probes", "probes.csv", "CSV (*.csv)")
        if path:
            try:
                with replacing(path, "w", encoding="utf-8-sig", newline="") as stream:
                    self.write_csv(stream)
            except OSError as exc:
                QMessageBox.warning(self, "Export probes", plain(exc))
