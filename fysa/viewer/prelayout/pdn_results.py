"""The shared-PDN result for one SI Lab sweep point.

Matrix samples live on the model's own grid. Source attribution is a spectrum of
the recorded run and has a different grid. Always display the actual sample.
"""
from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSizePolicy, QSlider, QSplitter, QTableView, QVBoxLayout,
    QWidget,
)

from fysa.atomic_write import write_text
from fysa.spreadsheet import excel_text
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas

if TYPE_CHECKING:
    from fysa.prelayout.multiport import PdnResult
    from fysa.prelayout.run import CaseResult


def _phase(z: complex) -> str:
    return f"{np.angle(z, deg=True):+.2f}°" if z else "—"


def _phasor(z: complex, unit: str) -> str:
    return f"{abs(z):.5g} {unit} at {_phase(z)}"


def _port(p: PdnResult, i: int) -> str:
    return f"{p.ports[i]} · {p.rails[i]}"


def _description(p: PdnResult, i: int) -> str:
    label = f"{_port(p, i)} · {p.names[i]} ({p.references[i]})"
    return ("Quiet · " if p.quiet[i] else "") + label


_ROOT = QModelIndex()


class _Values(QAbstractTableModel):
    """A clickable heatmap. Format only visible cells, even on large boards."""

    def __init__(self, parent):
        super().__init__(parent)
        self.columns: list[str] = []
        self.rows: list[str] = []
        self.tooltips: list[str] = []
        self.values = np.empty((0, 0))
        self.peak = 0.
        self.heatmap = False

    def replace(self, columns, rows, values, tooltips, *, heatmap=False):
        self.beginResetModel()
        self.columns = columns
        self.rows = rows
        self.tooltips = tooltips
        self.values = values
        self.heatmap = heatmap
        self.peak = float(np.max(np.abs(values))) if heatmap else 0.
        self.endResetModel()

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        row = orientation == Qt.Orientation.Vertical
        if role == Qt.ItemDataRole.DisplayRole:
            return (self.rows if row else self.columns)[section]
        if role == Qt.ItemDataRole.ToolTipRole and (self.heatmap or row):
            return plain(self.tooltips[section])

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        v = self.values[index.row(), index.column()]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{abs(v):.4g}" if self.heatmap else str(v)
        if self.heatmap:
            if role == Qt.ItemDataRole.ToolTipRole:
                return plain(f"{self.tooltips[index.column()]} → {self.tooltips[index.row()]}\n"
                             f"{_phasor(v, 'mΩ')}  ({v.real:.6g} {v.imag:+.6g}j mΩ)")
            # A square-root scale separates weak transfers from zero.
            shade = (abs(v) / self.peak) ** .5 if self.peak else 0.
            if role == Qt.ItemDataRole.BackgroundRole:
                return QColor.fromRgbF(.94 - .89*shade, .97 - .71*shade, 1. - .53*shade)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor("#ffffff" if shade >= .63 else "#071b2b")


def _csv(p: PdnResult, time: np.ndarray, view: str, rx: int) -> str:
    """One model and sweep point. All ports and samples in physical SI units."""
    buf = io.StringIO()
    out = csv.writer(buf)
    labels = [excel_text(_port(p, i)) for i in range(len(p.ports))]
    if view == "matrix":
        out.writerow(["frequency_Hz", "observe", "source", "Z_real_ohm", "Z_imag_ohm",
                      "magnitude_ohm", "phase_deg"])
        for f, z in zip(p.freqs_hz, p.z, strict=True):
            for i, row in enumerate(z):
                for j, value in enumerate(row):
                    out.writerow([f, labels[i], labels[j], value.real, value.imag,
                                  abs(value), np.angle(value, deg=True) if value else ""])
    elif view == "contributions":
        out.writerow(["frequency_Hz", "observe", "source", "drop_real_V", "drop_imag_V",
                      "magnitude_V", "phase_deg"])
        hz, spectrum = p.spectrum(rx)
        for f, column in zip(hz, spectrum.T, strict=True):
            for source, v in zip([*labels, "Total"], [*column, column.sum()], strict=True):
                out.writerow([f, labels[rx], source, v.real, v.imag,
                              abs(v), np.angle(v, deg=True) if v else ""])
    else:
        voltage = view == "voltage"
        suffix = "VDD-VSS_V" if voltage else "load_current_A"
        out.writerow(["time_s", *(excel_text(f"{_port(p, i)} {suffix}")
                                   for i in range(len(p.ports)))])
        values = p.supply_v if voltage else p.currents_a
        out.writerows((t, *column) for t, column in zip(time, values.T, strict=True))
    return buf.getvalue()


def _selector(name: str, layout: QHBoxLayout) -> QComboBox:
    label = QLabel(name)
    combo = QComboBox()
    combo.setAccessibleName(name)
    label.setBuddy(combo)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(5)
    layout.addWidget(label)
    layout.addWidget(combo, 1)
    return combo


class PdnPanel(QWidget):
    """Inspect a model without rerunning the circuit or modifying its connections."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._case: CaseResult | None = None
        self._pdn: PdnResult | None = None
        self._spectrum = np.empty((0, 0), complex)
        self._drops = np.empty((0, 0))
        self._hz = np.empty(0)
        self._samples: dict[str, float] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(3)
        self.controls = QWidget()
        bar = QHBoxLayout(self.controls)
        bar.setContentsMargins(0, 0, 0, 0)
        self.group = _selector("Model", bar)
        self.view = _selector("View", bar)
        self.view.setMinimumContentsLength(14)
        self.view.addItem("Transfer matrix", "matrix")
        self.view.addItem("Contributions", "contributions")
        self.view.addItem("Supply voltage", "voltage")
        self.view.addItem("Port current", "current")
        self.observe = _selector("Observe", bar)
        self.source = _selector("Source", bar)
        self.export = QPushButton("Export CSV…")
        self.export.clicked.connect(self._export)
        bar.addWidget(self.export)
        layout.addWidget(self.controls)

        line = QHBoxLayout()
        self.frequency = QWidget()
        frequency = QHBoxLayout(self.frequency)
        frequency.setContentsMargins(0, 0, 0, 0)
        self.mhz = QLineEdit()
        self.mhz.setAccessibleName("Frequency in MHz")
        self.mhz.setMaximumWidth(104)
        self.mhz.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.mhz.setToolTip("Enter a frequency in MHz to select the nearest available sample.")
        self.mhz.editingFinished.connect(self._enter_frequency)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("Frequency sample")
        self.slider.setTracking(False)
        self.slider.valueChanged.connect(self._refresh)
        frequency.addWidget(self.mhz)
        frequency.addWidget(QLabel("MHz"))
        frequency.addWidget(self.slider, 1)
        line.addWidget(self.frequency, 2)
        self.readout = QLabel()
        self.readout.setTextFormat(Qt.TextFormat.PlainText)
        self.readout.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line.addWidget(self.readout, 4)
        layout.addLayout(line)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        left = QWidget()
        col = QVBoxLayout(left)
        col.setContentsMargins(0, 0, 2, 0)
        col.setSpacing(2)
        self.table = QTableView()
        self.table.setAccessibleName("PDN port values")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setMaximumWidth(160)
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.horizontalHeader().setDefaultSectionSize(82)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.model = _Values(self.table)
        self.table.setModel(self.model)
        self.table.selectionModel().currentChanged.connect(self._pick)
        col.addWidget(self.table, 1)
        self.caption = QLabel()
        self.caption.setWordWrap(True)
        col.addWidget(self.caption)
        split.addWidget(left)
        self.plot = PlotCanvas(whatif=True)
        self.plot.traces_changed.connect(self._sweep_axis)
        split.addWidget(self.plot)
        split.setStretchFactor(1, 1)
        split.setSizes([380, 610])
        layout.addWidget(split, 1)
        self.group.currentIndexChanged.connect(self._select_model)
        self.view.currentIndexChanged.connect(self._select_view)
        self.observe.currentIndexChanged.connect(self._select_view)
        self.source.currentIndexChanged.connect(self._refresh)

    def _sweep_axis(self):
        # A PDN can span more than ten decades. Keep DC on a linear axis.
        if self.view.currentData() != "matrix" or len(self._hz) < 2:
            return
        lo, hi = self._hz[0] / 1e6, self._hz[-1] / 1e6
        if 0 < lo and hi >= 100 * lo:
            ax = self.plot.axes()
            left, right = ax.get_xlim()
            ax.set_xscale("log")
            ax.set_xlim(lo if left <= 0 else left, right)
            self.plot.canvas.draw_idle()

    def set_case(self, case: CaseResult | None):
        if self._case is case:
            return
        self._case = case
        previous = self.group.currentText()
        with QSignalBlocker(self.group):
            self.group.clear()
            if case is not None and not case.error:
                self.group.addItems(list(case.pdns))
                self.group.setCurrentText(previous)
        self._select_model()

    def select_rail(self, rail: str):
        if self._case is not None:
            for key, data in self._case.pdns.items():
                if rail in data.rails:
                    self.group.setCurrentText(key)
                    self.observe.setCurrentIndex(data.rails.index(rail))
                    break

    def _select_model(self):
        p = self._case.pdns.get(self.group.currentText()) if self._case else None
        self._pdn = p
        self.controls.setEnabled(p is not None)
        if p is None:
            self._hz = np.empty(0)
            self._spectrum = np.empty((0, 0), complex)
            self._drops = np.empty((0, 0))
            self.observe.clear()
            self.source.clear()
            self.frequency.hide()
            self.model.replace([], [], np.empty((0, 0)), [])
            self.readout.clear()
            self.readout.setToolTip("")
            self.caption.clear()
            self.plot.clear(self._case.error if self._case and self._case.error
                            else "No coupled PDN results for this run.")
            return
        source = next((i for i, quiet in enumerate(p.quiet) if not quiet), 0)
        alternative = 1 if source == 0 and len(p.ports) > 1 else 0
        receiver = next((i for i, quiet in enumerate(p.quiet) if quiet and i != source),
                        alternative)
        for combo, initial in ((self.observe, receiver), (self.source, source)):
            with QSignalBlocker(combo):
                old = combo.currentData()
                combo.clear()
                for i, port in enumerate(p.ports):
                    combo.addItem(_description(p, i), port)
                combo.setCurrentIndex(p.ports.index(old) if old in p.ports else initial)
        self._select_view()

    def _select_view(self):
        p = self._pdn
        if p is None:
            return
        view = self.view.currentData()
        rx = self.observe.currentIndex()
        self.source.setEnabled(view in ("matrix", "contributions"))
        self.frequency.setVisible(self.source.isEnabled())
        if view == "contributions":
            self._hz, self._spectrum = p.spectrum(rx)
            self._drops = p.contributions(rx)
            # Start at the strongest AC component seen at this victim.
            strength = np.max(np.abs(self._spectrum), axis=0)
            k = 1 + int(np.argmax(strength[1:])) if len(strength) > 1 else 0
        elif view == "matrix":
            self._hz = p.freqs_hz
            k = int(np.argmax(abs(p.z[:, rx, self.source.currentIndex()])))
        else:
            self._hz = np.empty(0)
            k = 0
        if self._hz.size:
            if view in self._samples:
                k = int(np.argmin(np.abs(self._hz - self._samples[view])))
            with QSignalBlocker(self.slider):
                self.slider.setRange(0, len(self._hz) - 1)
                self.slider.setValue(k)
        self._refresh()

    def _enter_frequency(self):
        if not self._hz.size:
            return
        try:
            hz = float(self.mhz.text()) * 1e6
            if np.isfinite(hz) and hz >= 0:
                self.slider.setValue(int(np.argmin(np.abs(self._hz - hz))))
        except ValueError:
            pass
        self.mhz.setText(f"{self._hz[self.slider.value()] / 1e6:.9g}")

    def _refresh(self):
        p = self._pdn
        if p is None or self._case is None:
            return
        view = self.view.currentData()
        tx, rx = self.source.currentIndex(), self.observe.currentIndex()
        labels = [_port(p, i) for i in range(len(p.ports))]
        tips = [_description(p, i) for i in range(len(p.ports))]
        for combo in (self.source, self.observe, self.view):
            combo.setToolTip(plain(combo.currentText()))
        self.export.setToolTip(plain({
            "matrix": "Save all complex transfer impedances on the model grid.",
            "contributions": "Save each source and the phasor sum across the recorded spectrum.",
            "voltage": "Save all local VDD minus VSS waveforms.",
            "current": "Save all port current waveforms.",
        }[view]))
        k = self.slider.value()
        if self._hz.size:
            self._samples[view] = self._hz[k]
            self.mhz.setText(f"{self._hz[k] / 1e6:.9g}")
            self.mhz.setCursorPosition(0)
        time_ns = self._case.t * 1e9
        if view == "matrix":
            values = p.z[k] * 1e3
            self.model.replace(labels, labels, values, tips, heatmap=True)
            self.caption.setText(f"|Z| in mΩ · Darker cells approach {self.model.peak:.4g} mΩ. "
                                 "Rows observe voltage. Columns inject current.")
            self.readout.setText(f"Z[{p.ports[rx]}, {p.ports[tx]}]  "
                                 f"{_phasor(values[rx, tx], 'mΩ')}   ·   {labels[tx]} → {labels[rx]}")
            trace = Trace(f"{labels[tx]} → {labels[rx]}", p.freqs_hz / 1e6,
                          np.abs(p.z[:, rx, tx]) * 1e3, emphasis=True)
            if len(p.freqs_hz) == 1:
                self.plot.clear("Single sample. See the matrix for magnitude and phase.")
            else:
                self.plot.set_traces("Self impedance" if tx == rx else "Transfer impedance",
                                     [trace], x_label="Frequency", x_unit="MHz",
                                     y_label="|Z|", unit="mΩ",
                                     vertical=[(p.freqs_hz[k] / 1e6, "Selected")])
            cell = (rx, tx)
        elif view == "contributions":
            a = self._spectrum[:, k] * 1e3
            total = a.sum()
            sums = np.append(a, total)
            rows = np.array([[f"{abs(z):.5g}", _phase(z), f"{z.real:.5g}", f"{z.imag:.5g}"]
                             for z in sums])
            self.model.replace(["Peak mV", "Phase", "Real mV", "Imag mV"], labels + ["Total"],
                               rows, tips + ["Complex sum of all sources"])
            self.caption.setText("Spectrum assumes a repeating record. Sources add with phase. "
                                 "PDN drop excludes extra path R, L and return drop.")
            extrapolated = not p.freqs_hz[0] <= self._hz[k] <= p.freqs_hz[-1]
            bound = "   ·   Model edge held" if extrapolated else ""
            self.readout.setText(f"Source {_phasor(a[tx], 'mV')}   ·   "
                                 f"Total {_phasor(total, 'mV')}{bound}")
            traces = [Trace(f"Total at {labels[rx]}", time_ns, self._drops.sum(axis=0) * 1e3),
                      Trace(f"From {labels[tx]}", time_ns, self._drops[tx] * 1e3, 1, "long",
                            emphasis=True)]
            self.plot.set_traces(f"PDN drop at {labels[rx]}", traces, y_label="Drop", unit="mV")
            cell = (tx, 0)
        else:
            voltage = view == "voltage"
            values = p.supply_v if voltage else p.currents_a
            if voltage:
                lo = np.min(values, axis=1)
                hi = np.max(values, axis=1)
                columns = ["Droop mV", "Rise mV", "P–P mV"]
                table = np.column_stack((np.maximum(0., p.nominal_v - lo),
                                         np.maximum(0., hi - p.nominal_v), hi - lo)) * 1e3
                self.caption.setText(f"Local VDD − VSS relative to {p.nominal_v:g} V. "
                                     "Quiet ports have no switching IBIS driver.")
                self.readout.setText(f"{tips[rx]}   ·   {lo[rx]:.6g} to {hi[rx]:.6g} V")
            else:
                columns = ["Mean mA", "RMS mA", "Peak |mA|"]
                table = np.column_stack((values.mean(axis=1), np.sqrt((values**2).mean(axis=1)),
                                         np.max(np.abs(values), axis=1))) * 1e3
                self.caption.setText("Positive current flows into the load. "
                                     "Quiet ports can still draw current through local components.")
                self.readout.setText(f"{tips[rx]}   ·   Peak |I| {table[rx, 2]:.5g} mA")
            self.model.replace(columns, [s + (" (quiet)" if p.quiet[i] else "")
                                         for i, s in enumerate(labels)],
                               np.char.mod("%.5g", table), tips)
            traces = [Trace(name, time_ns, values[i], i, emphasis=i == rx,
                            alpha=1. if i == rx else .55) for i, name in enumerate(labels)]
            self.plot.set_traces(self.view.currentText(), traces,
                                 y_label="VDD − VSS" if voltage else "Load current",
                                 unit="V" if voltage else "A")
            cell = (rx, 0)
        self.readout.setToolTip(plain(self.readout.text()))
        with QSignalBlocker(self.table.selectionModel()):
            self.table.setCurrentIndex(self.model.index(*cell))

    def _pick(self, index, _old):
        if not index.isValid() or self._pdn is None:
            return
        view = self.view.currentData()
        if view == "matrix":
            with QSignalBlocker(self.source), QSignalBlocker(self.observe):
                self.observe.setCurrentIndex(index.row())
                self.source.setCurrentIndex(index.column())
            self._refresh()
        elif view == "contributions":
            if index.row() < self.source.count():
                self.source.setCurrentIndex(index.row())
        else:
            self.observe.setCurrentIndex(index.row())

    def _export(self):
        p, case = self._pdn, self._case
        if p is None or case is None:
            return
        view, rx = self.view.currentData(), self.observe.currentIndex()
        path, _ = QFileDialog.getSaveFileName(self, "Export PDN results", f"pdn-{view}.csv",
                                              "CSV (*.csv)")
        if path:
            try:
                write_text(path, _csv(p, case.t, view, rx))
            except OSError as e:
                QMessageBox.warning(self, "Export PDN results", plain(e))
