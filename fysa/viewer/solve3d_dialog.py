"""Simulate > Solve in 3D: pick a via, plane crossing or footprint of the
selected signal, see what will be solved, run it in the background and
compare the result with the fast model.

The window is modeless and everything slow (cutting the model out of the
board, the solve, the download) runs in a worker thread, so the rest of FYSA
stays usable meanwhile.
"""
from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.sim.settings import SimSettings
from fysa.solver3d import install
from fysa.solver3d.compare import Comparison3D, compare_with_fast, write_result
from fysa.solver3d.extract import ModelError
from fysa.solver3d.model import LinePort, Model3D
from fysa.solver3d.openems import Cancelled
from fysa.solver3d.solve import Result3D, estimate_s, solve_at
from fysa.solver3d.store import FOOTPRINT, Store, Target, candidates, model_for, state_of
from fysa.viewer.fypa_copies.theme import current_theme
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_worker import BackgroundRun

log = logging.getLogger(__name__)

QUALITY_NAMES = (("Normal", "normal"), ("Quick", "quick"), ("Fine", "fine"))
LICENCE_TEXT = (
    "FYSA uses openEMS, a separate open-source program, for 3D solves. It is not part of FYSA "
    "and has its own licence (GPL-3.0-or-later).\n\n"
    "Download version {v} from the openEMS project's GitHub page now? It is {mb:.0f} MB, and "
    "goes in\n{folder}")


def duration(s: float) -> str:
    return f"about {max(5, round(s / 5) * 5):.0f} s" if s < 90 else f"about {s / 60:.1f} min"


# --- the preview -------------------------------------------------------------------

class ModelPreview(QWidget):
    """The solved box from above, one copper layer at a time, with the
    barrels and numbered ports."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(260, 220)
        self.model: Model3D | None = None
        self.message = "Pick a structure in the list."
        self.layer = 0
        self._paths: list[QPainterPath] = []

    def show_model(self, m: Model3D | None, message: str = "") -> None:
        self.model, self.message = m, message
        self._paths = []
        if m is not None:
            for sh in m.sheets:
                path = QPainterPath()
                path.setFillRule(Qt.FillRule.OddEvenFill)
                for q in getattr(sh.shape, "geoms", [sh.shape]):
                    if q.geom_type != "Polygon" or q.is_empty:
                        continue
                    for ring in (q.exterior, *q.interiors):
                        pts = list(ring.coords)
                        path.moveTo(*pts[0][:2])
                        for p in pts[1:]:
                            path.lineTo(*p[:2])
                        path.closeSubpath()
                self._paths.append(path)
        self.update()

    def set_layer(self, i: int) -> None:
        self.layer = max(i, 0)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        t = current_theme()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(t["bg"]))
        m = self.model
        if m is None:
            p.setPen(QColor(t["fg"]))
            p.drawText(self.rect().adjusted(12, 12, -12, -12),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x0, y0, x1, y1 = m.box
        k = min((self.width() - 50) / (x1 - x0), (self.height() - 50) / (y1 - y0))
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(k, -k)
        p.translate(-(x0 + x1) / 2, -(y0 + y1) / 2)
        box = QRectF(x0, y0, x1 - x0, y1 - y0)
        i = min(self.layer, len(self._paths) - 1)
        p.save()
        p.setClipRect(box)
        p.fillPath(self._paths[i], QColor("#c98a3a"))
        p.setPen(Qt.PenStyle.NoPen)
        for port in m.ports:                    # the traces, run straight out as they are solved
            if isinstance(port, LinePort) and port.layer_id == m.sheets[i].layer_id:
                far = (box.right(), box.bottom()) if port.sign > 0 else (box.left(), box.top())
                a, w = (port.x, port.y), port.width
                lo, hi = sorted((a[port.axis], far[port.axis]))
                r = QRectF(lo, a[1] - w / 2, hi - lo, w) if port.axis == 0 else \
                    QRectF(a[0] - w / 2, lo, w, hi - lo)
                p.fillRect(r, QColor("#c98a3a"))
        for b in m.barrels:
            p.setBrush(QColor("#4aa3ff") if b.signal else QColor(t["fg"]))
            p.drawEllipse(QPointF(b.x, b.y), b.radius, b.radius)
        p.restore()
        pen = QPen(QColor(t["fg"]))
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(box)
        to_px = p.transform()
        p.resetTransform()
        for n, port in enumerate(m.ports, 1):
            x, y = port.x, port.y
            if isinstance(port, LinePort):
                a = [x, y]
                a[port.axis] += port.sign * m.ref_mm
                x, y = a
            c = to_px.map(QPointF(x, y))
            here = port.layer_id == m.sheets[i].layer_id
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.setBrush(QColor("#d6336c") if here else QColor("#777777"))
            p.drawEllipse(c, 9, 9)
            p.drawText(QRectF(c.x() - 9, c.y() - 9, 18, 18), Qt.AlignmentFlag.AlignCenter, str(n))


# --- work done off the window's thread ------------------------------------------------

@dataclass
class _Row:
    target: Target
    state: str
    old: Target
    key: str


def _list_job(*, board, nets, settings, progress) -> list[_Row]:
    progress("Looking for vias, plane crossings and footprints…")
    return [_Row(t, *state_of(board, t, settings)) for t in candidates(board, nets, settings)]


@dataclass
class _Shown:
    target: Target
    model: Model3D | None
    error: str
    result: Result3D | None
    comparison: Comparison3D | None


def _show_job(*, board, row: _Row, target: Target, settings, progress) -> _Shown:
    progress("Cutting the model out of the board…")
    model, error, result, comp = None, "", None, None
    try:
        model = model_for(board, target, settings)
    except ModelError as e:
        error = str(e)
    if row.key and (result := Store.of(board).load(row.key)) is not None and row.state == "solved":
        comp = compare_with_fast(board, row.old, result, settings)
    return _Shown(target, model, error, result, comp)


def _solve_job(*, board, target, settings, exe, quality, check, tell, cancel, progress) -> Target:
    progress("Meshing…")
    r = solve_at(model_for(board, target, settings), exe, quality, check=check, progress=tell,
                 cancel=cancel)
    install.remember_speed(r.speed_mcells)
    Store.of(board).save(target, r)
    return target


def _download_job(*, tell, cancel, progress) -> str:
    progress("Downloading openEMS…")
    exe = install.download(tell, cancel)
    return install.solver_version(exe)


class _Port(QWidget):
    """The receiver a :class:`BackgroundRun` reports to, for one kind of
    work of the dialog (which has several)."""

    def __init__(self, dialog, done, failed, finished) -> None:
        super().__init__(dialog)
        self.hide()
        self.dialog = dialog
        self.done, self.failed, self.finished = done, failed, finished
        self.runner = BackgroundRun(self)

    def _on_progress(self, text: str) -> None:
        self.dialog.status.setText(plain(text))

    def _on_done(self, res) -> None:
        self.done(res)

    def _on_failed(self, text: str) -> None:
        self.failed(text)

    def _on_finished(self) -> None:
        self.finished()


class Solve3DDialog(QDialog):
    #: A new or removed result: simulations made before it are out of date.
    resultsChanged = Signal()  # noqa: N815
    _told = Signal(float, str)

    def __init__(self, window) -> None:
        super().__init__(window)
        self.main = window
        self.setWindowTitle("Solve in 3D")
        self.setModal(False)
        self.resize(1080, 760)
        self.nets: list[str] = []
        self.rows: list[_Row] = []
        self.shown: _Shown | None = None
        self.cancel = threading.Event()
        self._again = False                     # the list must be read once more
        self._reselect: Target | None = None
        self._board = None
        self.look = _Port(self, self._on_looked, self._on_look_failed, self._on_look_finished)
        self.work = _Port(self, self._on_worked, self._on_work_failed, self._on_work_finished)
        self._told.connect(self._on_told)

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.solver_label = QLabel()
        self.solver_label.setWordWrap(True)
        top.addWidget(self.solver_label, 1)
        self.download_btn = QPushButton("Download openEMS…")
        self.download_btn.clicked.connect(self._on_download)
        self.choose_btn = QPushButton("Choose Program…")
        self.choose_btn.setToolTip("Use an openEMS that is already on this computer")
        self.choose_btn.clicked.connect(self._on_choose)
        top.addWidget(self.download_btn)
        top.addWidget(self.choose_btn)
        lay.addLayout(top)

        split = QSplitter(Qt.Orientation.Vertical)
        upper = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        hb = QHBoxLayout()
        self.nets_label = QLabel()
        self.nets_label.setWordWrap(True)
        self.use_btn = QPushButton("Use Selected Signal")
        self.use_btn.setToolTip("List the vias, plane crossings and footprints of the signal "
                                "selected in the main window")
        self.use_btn.clicked.connect(self.use_selection)
        hb.addWidget(self.nets_label, 1)
        hb.addWidget(self.use_btn)
        ll.addLayout(hb)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Structure", "3D result"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_pick)
        ll.addWidget(self.table)
        upper.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        hb = QHBoxLayout()
        self.layer = QComboBox()
        self.layer.currentIndexChanged.connect(lambda i: self.preview.set_layer(i))
        hb.addWidget(QLabel("Layer:"))
        hb.addWidget(self.layer, 1)
        rl.addLayout(hb)
        self.preview = ModelPreview()
        rl.addWidget(self.preview, 1)
        self.ports_label = QLabel()
        self.ports_label.setWordWrap(True)
        rl.addWidget(self.ports_label)
        upper.addWidget(right)
        split.addWidget(upper)

        lower = QWidget()
        lo = QVBoxLayout(lower)
        lo.setContentsMargins(0, 0, 0, 0)
        hb = QHBoxLayout()
        self.quality = QComboBox()
        for name, key in QUALITY_NAMES:
            self.quality.addItem(name, key)
        self.quality.setToolTip("How fine the mesh is: a finer one is more accurate and takes several times longer")
        self.fmax = QDoubleSpinBox()
        self.fmax.setRange(5.0, 60.0)
        self.fmax.setDecimals(0)
        self.fmax.setValue(30.0)
        self.fmax.setSuffix(" GHz")
        self.fmax.setToolTip("A higher frequency needs a finer mesh and takes longer")
        self.losses = QCheckBox("Losses")
        self.losses.setChecked(True)
        self.check = QCheckBox("Check with a coarser mesh")
        self.check.setToolTip("Solve on a coarser mesh too, and say how much the result changed")
        self.estimate = QLabel()
        self.solve_btn = QPushButton("Solve")
        self.solve_btn.clicked.connect(self.solve)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        for w in (QLabel("Mesh:"), self.quality, QLabel("Up to:"), self.fmax, self.losses,
                  self.check):
            hb.addWidget(w)
        hb.addWidget(self.estimate, 1)
        hb.addWidget(self.solve_btn)
        hb.addWidget(self.stop_btn)
        lo.addLayout(hb)
        self.quality.currentIndexChanged.connect(self._estimate)
        self.check.toggled.connect(self._estimate)
        self.fmax.editingFinished.connect(self._on_pick)
        self.losses.toggled.connect(self._on_pick)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        lo.addWidget(self.bar)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lo.addWidget(self.status)
        hb = QHBoxLayout()
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        self.export_btn = QPushButton("Export Touchstone…")
        self.export_btn.clicked.connect(self._on_export)
        self.remove_btn = QPushButton("Remove Result")
        self.remove_btn.setToolTip("Delete this 3D result; simulations go back to the fast model")
        self.remove_btn.clicked.connect(self._on_remove)
        hb.addWidget(self.verdict, 1)
        hb.addWidget(self.export_btn)
        hb.addWidget(self.remove_btn)
        lo.addLayout(hb)
        self.plots = QTabWidget()
        self.s_plot, self.tdr_plot = PlotCanvas(), PlotCanvas()
        self.plots.addTab(self.s_plot, "S-parameters")
        self.plots.addTab(self.tdr_plot, "TDR")
        lo.addWidget(self.plots, 1)
        split.addWidget(lower)
        split.setSizes([330, 400])
        lay.addWidget(split, 1)
        self._show_solver()
        self._clear_result()
        self._buttons()

    # --- state ------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.work.runner.busy

    def settings(self) -> SimSettings:
        p = self.main.project
        return SimSettings.from_dict(p.sim_settings if p else None)

    def _row(self) -> _Row | None:
        i = self.table.currentRow()
        return self.rows[i] if self.table.selectedItems() and 0 <= i < len(self.rows) else None

    def _target(self, row: _Row) -> Target:
        return replace(row.target, f_max_hz=self.fmax.value() * 1e9,
                       losses=self.losses.isChecked())

    def _show_solver(self) -> None:
        exe = install.find_solver()
        self.solver_label.setText(plain(
            f"Solver: {exe}" if exe else "The 3D solver, openEMS, is not installed. "
            + (f"It is a separate download of {install.PACKAGE.size / 1e6:.0f} MB."
               if install.can_download() else "Install it and choose its program here.")))
        self.download_btn.setVisible(exe is None and install.can_download())

    def _buttons(self) -> None:
        ok = self.shown is not None and self.shown.model is not None and self._row() is not None
        self.solve_btn.setEnabled(ok and not self.busy and not self.look.runner.busy
                                  and install.find_solver() is not None)
        self.stop_btn.setEnabled(self.busy)
        self.download_btn.setEnabled(not self.busy)
        self.choose_btn.setEnabled(not self.busy)
        kept = self.shown is not None and self.shown.result is not None
        self.export_btn.setEnabled(kept)
        self.remove_btn.setEnabled(kept and not self.busy)

    def _clear_result(self) -> None:
        self.verdict.setText("")
        self.s_plot.clear("No 3D result yet.")
        self.tdr_plot.clear("No 3D result yet.")

    # --- the list ---------------------------------------------------------------------

    def use_selection(self) -> None:
        w = self.main
        nets: list[str] = []
        for name in w.selection_names():
            x = w._xnet(name)
            nets += [n for n in (x.nets if x is not None else (name,)) if n not in nets]
        if w.board is not None and nets:
            from fysa.importers.netclasses import design_classes
            for p in design_classes(w.board).diff_pairs:
                for a, b in ((p.positive, p.negative), (p.negative, p.positive)):
                    if a in nets and b and b not in nets:
                        nets.append(b)
        self.set_nets(nets)

    def set_nets(self, nets: list[str]) -> None:
        self.nets = nets
        self._board = self.main.board
        self.nets_label.setText(plain(", ".join(nets)) if nets else
                                "Select a signal in the main window first.")
        self.rows, self.shown = [], None
        self.table.setRowCount(0)
        self.preview.show_model(None, "Pick a structure in the list.")
        self.layer.clear()
        self.ports_label.setText("")
        self.estimate.setText("")
        self._clear_result()
        self.refresh()

    def refresh(self) -> None:
        if not self.nets or self._board is None:
            self._buttons()
            return
        if not self.look.runner.start(_list_job, board=self._board, nets=list(self.nets),
                                      settings=self.settings()):
            self._again = True
        self._buttons()

    def _fill(self, rows: list[_Row]) -> None:
        keep = self._reselect or (r.target if (r := self._row()) else None)
        self._reselect = None
        self.rows = rows
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(r.target.label))
            self.table.setItem(i, 1, QTableWidgetItem(r.state.capitalize() or "Not solved"))
        self.table.blockSignals(False)
        self.status.setText("" if rows else "This signal has no via, plane crossing or "
                                            "footprint to solve.")
        at = next((i for i, r in enumerate(rows) if keep is not None
                   and (r.target.kind, r.target.places) == (keep.kind, keep.places)), 0)
        if rows:
            self.table.clearSelection()
            self.table.selectRow(at)

    def _on_pick(self) -> None:
        row = self._row()
        if row is None:
            return
        if not self.look.runner.start(_show_job, board=self._board, row=row,
                                      target=self._target(row), settings=self.settings()):
            self._again = True
        self._buttons()

    def _on_looked(self, res) -> None:
        if self._board is not self.main.board:
            return                              # the design changed meanwhile
        if isinstance(res, list):
            self._pending_rows = res
            return
        self.shown = res
        self._pending_rows = None
        m = res.model
        self.preview.show_model(m, res.error)
        self.layer.blockSignals(True)
        self.layer.clear()
        if m is not None:
            self.layer.addItems([s.name for s in m.sheets])
            first = next((i for i, s in enumerate(m.sheets)
                          if s.layer_id == m.ports[0].layer_id), 0)
            self.layer.setCurrentIndex(first)
            self.preview.set_layer(first)
        self.layer.blockSignals(False)
        self.ports_label.setText(plain("Ports: " + ", ".join(
            f"{i} {p.net} {p.name}" for i, p in enumerate(m.ports, 1)) if m else ""))
        self.status.setText(plain("\n".join(m.notes)) if m else "")
        self._estimate()
        self._show_result(res)

    _pending_rows: list[_Row] | None = None

    def _on_look_failed(self, text: str) -> None:
        self.shown = None
        self.preview.show_model(None, text)
        self.status.setText(plain(text))

    def _on_look_finished(self) -> None:
        rows, self._pending_rows = self._pending_rows, None
        if self._again:
            self._again = False
            self.refresh()
        elif rows is not None:
            self._fill(rows)
        self._buttons()

    def _estimate(self) -> None:
        m = self.shown.model if self.shown else None
        if m is None:
            self.estimate.setText("")
            return
        s = estimate_s(m, self.quality.currentData(), check=self.check.isChecked(),
                       speed_mcells=install.seen_speed())
        self.estimate.setText(f"{len(m.ports)} ports, {duration(s)}")

    # --- the result -------------------------------------------------------------------

    def _show_result(self, res: _Shown) -> None:
        r, c = res.result, res.comparison
        if r is None:
            self._clear_result()
            return
        if c is None:
            self._clear_result()
            self.verdict.setText("The board or the settings changed since this was solved. "
                                 "Simulations no longer use it; solve it again.")
            return
        text = [c.verdict]
        if res.target.kind == FOOTPRINT:
            text.append("Footprint results are for viewing and export; simulations do not use "
                        "them yet.")
        if r.mesh_change is not None:
            text.append(f"Change from a coarser mesh: {r.mesh_change:.3f}.")
        text += r.notes
        self.verdict.setText(plain(" ".join(text)))
        f = c.freqs_hz / 1e9
        traces = []
        n = r.s.shape[1]
        shown = [(i, 0) for i in range(n)]
        for k, (i, j) in enumerate(shown):
            for s, name, style in ((c.s3d, "3D", "-"), (c.fast, "fast", "--")):
                db = 20 * np.log10(np.maximum(np.abs(s[:, i, j]), 1e-4))
                traces.append(Trace(f"S{i + 1}{j + 1} {name}", f, db, k, style))
        self.s_plot.set_traces(f"{r.title}: 3D and fast model", traces, y_label="Magnitude",
                               unit="dB", x_label="Frequency", x_unit="GHz")
        self.tdr_plot.set_traces(
            f"{r.title}: step response at port 1",
            [Trace(name, t * 1e9, z, i, "-" if i == 0 else "--")
             for i, (name, (t, z)) in enumerate(c.tdr.items())],
            y_label="Impedance", unit="Ω")

    def _on_export(self) -> None:
        r = self.shown.result if self.shown else None
        if r is None:
            return
        n = len(r.port_names)
        stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in r.title)
        start = str(self.main.design.parent / f"{stem}.s{n}p") if self.main.design else ""
        path, _ = QFileDialog.getSaveFileName(self, "Export Touchstone", start,
                                              f"Touchstone (*.s{n}p)")
        if not path:
            return
        try:
            write_result(Path(path), r)
        except OSError as e:
            QMessageBox.warning(self, "Export Touchstone", plain(str(e)))
            return
        self.status.setText(plain(f"Wrote {path}"))

    def _on_remove(self) -> None:
        row = self._row()
        if row is None or not row.key:
            return
        Store.of(self._board).remove(row.key)
        self.resultsChanged.emit()
        self.refresh()

    # --- solving and downloading ------------------------------------------------------

    def _begin(self, fn, **kwargs) -> None:
        self.cancel = threading.Event()
        self.bar.setValue(0)
        self.bar.show()
        self.work.runner.start(fn, tell=self._told.emit, cancel=self.cancel, **kwargs)
        self._buttons()

    def solve(self) -> None:
        row, exe = self._row(), install.find_solver()
        if row is None or exe is None or self.busy or self.shown is None:
            return
        self._begin(_solve_job, board=self._board, target=self.shown.target,
                    settings=self.settings(), exe=exe, quality=self.quality.currentData(),
                    check=self.check.isChecked())

    def stop(self) -> None:
        self.cancel.set()
        self.status.setText("Stopping…")

    def _on_told(self, x: float, text: str) -> None:
        self.bar.setValue(round(1000 * x) if math.isfinite(x) else 0)
        if not self.cancel.is_set():
            self.status.setText(plain(text))

    def _on_worked(self, res) -> None:
        if isinstance(res, str):
            self.status.setText(plain(f"openEMS {res} is installed."))
            return
        if self._board is self.main.board:
            self._reselect = res
            self.resultsChanged.emit()
            self.refresh()

    def _on_work_failed(self, text: str) -> None:
        self.status.setText("Stopped." if text.startswith(Cancelled.__name__) else
                            plain(text.partition(": ")[2] or text))

    def _on_work_finished(self) -> None:
        self.bar.hide()
        self._show_solver()
        self._buttons()

    def _on_download(self) -> None:
        text = LICENCE_TEXT.format(v=install.PACKAGE.version, mb=install.PACKAGE.size / 1e6,
                                   folder=install.install_dir())
        if QMessageBox.question(self, "Download openEMS", plain(text)) \
                == QMessageBox.StandardButton.Yes:
            self._begin(_download_job)

    def _on_choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose the openEMS program", "",
                                              "openEMS (openEMS.exe openEMS);;All files (*)")
        if not path:
            return
        try:
            v = install.solver_version(Path(path))
        except RuntimeError as e:
            QMessageBox.warning(self, "Choose Program", plain(str(e)))
            return
        install.choose(Path(path))
        self.status.setText(plain(f"openEMS {v} will be used."))
        self._show_solver()
        self._buttons()

    # --- the main window --------------------------------------------------------------

    def board_changed(self) -> None:
        """Another design, or the same one read again."""
        self.cancel.set()
        self.set_nets([])

    def apply_theme(self) -> None:
        self.preview.update()

    def shutdown(self) -> None:
        self.cancel.set()
        for p in (self.look, self.work):
            p.runner.wait(20.0)
