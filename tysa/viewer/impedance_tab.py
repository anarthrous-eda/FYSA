"""The Impedance tab: every routed signal's impedance, and a calculator.

The table lists each (signal net, layer, width) with Z0, effective Dk and
delay from the 2D field solver; solving runs in a worker thread (each
distinct layer and width once, then cached). The calculator solves one
trace, or a pair, on any layer of the stackup.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tysa.board import Board
from tysa.impedance import ImpedanceRow, impedance_rows
from tysa.solver2d.board_xsec import pair_impedance, trace_impedance
from tysa.viewer.fypa_copies.table_export import TableCsvExport
from tysa.viewer.fypa_copies.table_filter import TableColumnFilter

log = logging.getLogger(__name__)

COLUMNS = ["Net", "Layer", "Width (mm)", "Length (mm)", "Z0 (Ω)", "Eff. Dk",
           "Delay (ps)", "Kind", "Reference planes"]
NUMERIC = (2, 3, 4, 5, 6)


class _Worker(QObject):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, board: Board) -> None:
        super().__init__()
        self.board = board

    def run(self) -> None:
        try:
            rows = impedance_rows(self.board, progress=self.progress.emit)
            self.done.emit(rows)
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Impedance solve failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


def _num(text: str, value: float) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


def _txt(text: str) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


class ImpedanceTab(QWidget):
    """Owned by the main window; ``set_board`` on every load."""

    #: A net picked in the table (to select it on the board).
    netPicked = Signal(str)
    #: The impedances were computed for the current setup.
    computed = Signal()

    def __init__(self, notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.board: Board | None = None
        self.rows: list[ImpedanceRow] = []
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        lay = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.compute_btn = QPushButton("Compute impedances")
        self.compute_btn.setToolTip("Solve every routed signal's cross-section with the 2D "
                                    "field solver (each layer and width once)")
        self.compute_btn.clicked.connect(self.compute)
        bar.addWidget(self.compute_btn)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setMaximumWidth(220)
        bar.addWidget(self.progress)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by net name…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)
        bar.addWidget(self.filter_edit, 1)
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("Target Z0, e.g. 50")
        self.target_edit.setMaximumWidth(140)
        self.target_edit.setToolTip("Mark rows more than 10 % off this impedance")
        self.target_edit.textChanged.connect(self._mark_target)
        bar.addWidget(self.target_edit)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self._on_pick)
        self.col_filter = TableColumnFilter(self.table, numeric_cols=NUMERIC)
        self.col_filter.changed.connect(self._apply_filter)
        bar.addWidget(self.col_filter.make_clear_button())
        self.export = TableCsvExport(self.table, name="Impedance", numeric_cols=NUMERIC,
                                     file_stem=file_stem, start_dir=start_dir, notify=notify)
        bar.addWidget(self.export.make_button())
        lay.addLayout(bar)
        self.note = QLabel("Reference planes are the adjacent copper layers, taken as solid. "
                           "Conductor loss is not modelled.")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        lay.addWidget(self.table, 1)

        g = QGroupBox("Cross-section calculator")
        f = QFormLayout(g)
        self.calc_layer = QComboBox()
        self.calc_width = QLineEdit("0.1")
        self.calc_gap = QLineEdit("")
        self.calc_gap.setPlaceholderText("blank: single trace")
        btn = QPushButton("Solve")
        btn.clicked.connect(self.calculate)
        self.calc_out = QLabel("")
        self.calc_out.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f.addRow("Layer", self.calc_layer)
        f.addRow("Width (mm)", self.calc_width)
        f.addRow("Pair gap (mm)", self.calc_gap)
        f.addRow("", btn)
        f.addRow("Result", self.calc_out)
        lay.addWidget(g)

    # --- data ------------------------------------------------------------------

    def set_board(self, board: Board) -> None:
        self.board = board
        self.rows = []
        self.table.setRowCount(0)
        self.calc_layer.clear()
        for c in board.stackup.copper:
            self.calc_layer.addItem(c.name, c.layer_id)
        self.calc_out.setText("")

    def compute(self) -> None:
        if self.board is None or self._thread is not None:
            return
        self.compute_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        thread = QThread(self)
        worker = _Worker(self.board)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_finished)
        self._thread, self._worker = thread, worker
        thread.start()

    def wait(self, timeout_s: float = 600.0) -> bool:
        """Block (processing events) until a compute finishes. For tests."""
        import time

        from PySide6.QtWidgets import QApplication
        end = time.monotonic() + timeout_s
        while self._thread is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return self._thread is None

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"Solving {done} / {total}")

    def _on_failed(self, msg: str) -> None:
        self.note.setText(f"Impedance solve failed: {msg}")

    def _on_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = self._worker = None
        self.compute_btn.setEnabled(True)
        self.progress.setVisible(False)

    def _on_done(self, rows: list[ImpedanceRow]) -> None:
        self.rows = rows
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            t.setItem(i, 0, _txt(r.net))
            t.setItem(i, 1, _txt(r.layer))
            t.setItem(i, 2, _num(f"{r.width_mm:.4g}", r.width_mm))
            t.setItem(i, 3, _num(f"{r.length_mm:.2f}", r.length_mm))
            t.setItem(i, 4, _num(f"{r.z0:.1f}", r.z0))
            t.setItem(i, 5, _num(f"{r.eps_eff:.3f}", r.eps_eff))
            t.setItem(i, 6, _num(f"{r.delay_ps:.1f}", r.delay_ps))
            t.setItem(i, 7, _txt(r.kind))
            t.setItem(i, 8, _txt(" / ".join(r.refs)))
        t.setSortingEnabled(True)
        t.resizeColumnsToContents()
        self._mark_target()
        self._apply_filter()
        self.computed.emit()
        log.info("Impedance: %d rows from %d distinct cross-sections", len(rows),
                 len({(r.layer_id, r.width_mm) for r in rows}))

    def _apply_filter(self) -> None:
        text = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            it = self.table.item(row, 0)
            show = it is not None and (not text or text in it.text().lower())
            self.table.setRowHidden(row, not (show and self.col_filter.accepts(row)))

    def _mark_target(self) -> None:
        from PySide6.QtGui import QBrush, QColor

        from tysa.viewer.fypa_copies.theme import _T
        try:
            target = float(self.target_edit.text())
        except ValueError:
            target = None
        for row in range(self.table.rowCount()):
            it = self.table.item(row, 4)
            if it is None:
                continue
            z = it.data(Qt.ItemDataRole.UserRole)
            off = target is not None and z is not None and abs(z - target) > 0.1 * target
            it.setBackground(QBrush(QColor(_T()["warn_bg"])) if off else QBrush())
            it.setForeground(QBrush(QColor(_T()["warn_fg"])) if off else QBrush())

    def _on_pick(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            it = self.table.item(rows[0].row(), 0)
            if it is not None:
                self.netPicked.emit(it.text())

    # --- calculator ---------------------------------------------------------------

    def calculate(self) -> None:
        if self.board is None:
            return
        lid = self.calc_layer.currentData()
        try:
            w = float(self.calc_width.text())
            gap = float(self.calc_gap.text()) if self.calc_gap.text().strip() else None
        except ValueError:
            self.calc_out.setText("Width and gap must be numbers (mm).")
            return
        if w <= 0 or (gap is not None and gap <= 0):
            self.calc_out.setText("Width and gap must be positive.")
            return
        z = trace_impedance(self.board.stackup, lid, w)
        text = (f"{z.kind}, reference {' / '.join(z.refs)}: Z0 {z.z0:.2f} Ω, "
                f"eff. Dk {z.eps_eff:.3f}, {z.delay_ps_per_mm:.3f} ps/mm")
        if gap is not None:
            q = pair_impedance(self.board.stackup, lid, w, gap)
            text += (f"\nPair: Zdiff {q.zdiff:.2f} Ω, Zodd {q.z_odd:.2f} Ω, "
                     f"Zeven {q.z_even:.2f} Ω, kL {q.k_l:.4f}, kC {q.k_c:.4f}, "
                     f"NEXT coefficient {q.next_coefficient:.4f}")
        self.calc_out.setText(text)
