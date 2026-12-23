"""The Scenarios tab: scenarios that change the stackup or trace widths,
compared against the base design's impedances.

Scenarios live in the project file (:attr:`ProjectFile.what_ifs`); every
edit is saved through the ``on_change`` callback. Running one solves in a
worker thread and fills the comparison table.
"""
from __future__ import annotations

import html
import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.board import Board
from fysa.importers.altium.extract import STACK_PLY_COPPER
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.fypa_copies.table_filter import TableColumnFilter
from fysa.viewer.plain_text import plain
from fysa.whatif import WhatIf, WhatIfResult, WidthChange, run_whatif

log = logging.getLogger(__name__)

RESULT_COLUMNS = ["Net", "Layer", "Width (mm)", "New width (mm)", "Base Z0 (Ω)",
                  "Scenario Z0 (Ω)", "ΔZ0 (%)", "Base delay (ps)", "Scenario delay (ps)"]
RESULT_NUMERIC = (2, 3, 4, 5, 6, 7, 8)


class _Worker(QObject):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, board: Board, scenario: WhatIf) -> None:
        super().__init__()
        self.board, self.scenario = board, scenario

    def run(self) -> None:
        try:
            self.done.emit(run_whatif(self.board, self.scenario, progress=self.progress.emit))
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Scenario failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


def _ro(text: str, value: float | None = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if value is not None:
        it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


class WhatIfTab(QWidget):
    #: A scenario was run for the current setup.
    computed = Signal()

    def __init__(self, on_change: Callable[[list[dict]], None],
                 notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.board: Board | None = None
        self.scenarios: list[WhatIf] = []
        self.results: dict[str, WhatIfResult] = {}
        self._on_change = on_change
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self._filling = False

        outer = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>Scenarios</b>"))
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._on_pick)
        ll.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, slot in (("New", self.new_scenario), ("Duplicate", self._duplicate),
                           ("Rename", self._rename), ("Delete", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        ll.addLayout(row)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.desc = QLabel("Pick or create a scenario.")
        self.desc.setWordWrap(True)
        rl.addWidget(self.desc)
        rl.addWidget(QLabel("Stackup changes (blank = the design's value):"))
        self.stack = QTableWidget(0, 5)
        self.stack.setHorizontalHeaderLabels(["Layer", "Kind", "Thickness (mm)", "Dk", "Df"])
        self.stack.verticalHeader().setVisible(False)
        self.stack.itemChanged.connect(self._on_stack_edit)
        rl.addWidget(self.stack, 2)
        wrow = QHBoxLayout()
        wrow.addWidget(QLabel("Trace width changes:"))
        self.w_layer = QComboBox()
        self.w_from = QComboBox()
        self.w_from.setEditable(True)
        self.w_to = QComboBox()
        self.w_to.setEditable(True)
        self.w_layer.currentIndexChanged.connect(self._fill_widths)
        add = QPushButton("Add")
        add.clicked.connect(self._add_width)
        for wdg in (QLabel("layer"), self.w_layer, QLabel("from"), self.w_from,
                    QLabel("to"), self.w_to, add):
            wrow.addWidget(wdg)
        rl.addLayout(wrow)
        self.widths = QListWidget()
        self.widths.setMaximumHeight(80)
        self.widths.setToolTip("Select and press Delete to remove a width change")
        rl.addWidget(self.widths)
        rem = QPushButton("Remove width change")
        rem.clicked.connect(self._remove_width)
        rl.addWidget(rem, 0, Qt.AlignmentFlag.AlignLeft)
        bar = QHBoxLayout()
        self.run_btn = QPushButton("Run Scenario")
        self.run_btn.clicked.connect(self.run)
        bar.addWidget(self.run_btn)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setMaximumWidth(220)
        bar.addWidget(self.progress)
        self.summary = QLabel("")
        bar.addWidget(self.summary, 1)
        self.table = QTableWidget(0, len(RESULT_COLUMNS))
        self.table.setHorizontalHeaderLabels(RESULT_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.col_filter = TableColumnFilter(self.table, numeric_cols=RESULT_NUMERIC)
        self.col_filter.changed.connect(self._apply_filter)
        bar.addWidget(self.col_filter.make_clear_button())
        self.export = TableCsvExport(self.table, name="Scenarios", numeric_cols=RESULT_NUMERIC,
                                     file_stem=file_stem, start_dir=start_dir, notify=notify)
        bar.addWidget(self.export.make_button())
        rl.addLayout(bar)
        rl.addWidget(self.table, 3)
        split.addWidget(right)
        split.setSizes([260, 900])
        self._set_editor_enabled(False)

    # --- data ------------------------------------------------------------------

    def set_board(self, board: Board, scenarios: list[dict]) -> None:
        self.board = board
        self.scenarios = [WhatIf.from_dict(d) for d in scenarios]
        self.results = {}
        self.w_layer.clear()
        for c in board.stackup.copper:
            self.w_layer.addItem(c.name)
        self._fill_list()
        self.table.setRowCount(0)
        self.summary.setText("")

    def current(self) -> WhatIf | None:
        row = self.list.currentRow()
        return self.scenarios[row] if 0 <= row < len(self.scenarios) else None

    def _save(self) -> None:
        self._on_change([s.to_dict() for s in self.scenarios])

    def _fill_list(self, select: int | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for s in self.scenarios:
            self.list.addItem(QListWidgetItem(s.name))
        self.list.blockSignals(False)
        if self.scenarios:
            self.list.setCurrentRow(select if select is not None else 0)
        else:
            self._on_pick(-1)

    def _set_editor_enabled(self, on: bool) -> None:
        for w in (self.stack, self.widths, self.run_btn, self.w_layer, self.w_from, self.w_to):
            w.setEnabled(on)

    def _on_pick(self, row: int) -> None:
        s = self.current()
        self._set_editor_enabled(s is not None and self.board is not None)
        if s is None or self.board is None:
            self.desc.setText("Pick or create a scenario (New).")
            self.stack.setRowCount(0)
            self.widths.clear()
            return
        self.desc.setText(f"<b>{html.escape(s.name)}</b>: {html.escape(s.describe())}")
        self._fill_stack(s)
        self._fill_width_list(s)
        res = self.results.get(s.id)
        self._show_result(res)

    def _fill_stack(self, s: WhatIf) -> None:
        assert self.board is not None
        self._filling = True
        st = self.board.stackup
        t = self.stack
        t.setRowCount(len(st.plies))
        for i, p in enumerate(st.plies):
            ov = s.stackup_overrides.get(p.name, {})
            t.setItem(i, 0, _ro(p.name))
            t.setItem(i, 1, _ro(p.kind))
            for col, key, base in ((2, "thickness_mm", p.thickness_mm), (3, "dk", p.dk),
                                   (4, "df", p.df)):
                copper = p.kind == STACK_PLY_COPPER and key != "thickness_mm"
                text = f"{ov[key]:g}" if key in ov else ""
                it = QTableWidgetItem(text)
                tip = "the design's value" + (f": {base:g}" if base is not None else "")
                it.setToolTip(plain(tip))
                if copper:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if key in ov:
                    it.setForeground(Qt.GlobalColor.yellow)
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        for col in (2, 3, 4):           # room to type a value into an empty cell
            t.setColumnWidth(col, max(t.columnWidth(col), 110))
        self._filling = False

    def _on_stack_edit(self, item: QTableWidgetItem) -> None:
        s = self.current()
        if self._filling or s is None:
            return
        key = {2: "thickness_mm", 3: "dk", 4: "df"}.get(item.column())
        name_item = self.stack.item(item.row(), 0)
        if key is None or name_item is None:
            return
        ply = name_item.text()
        text = item.text().strip()
        ov = dict(s.stackup_overrides.get(ply, {}))
        if not text:
            ov.pop(key, None)
        else:
            try:
                v = float(text)
                if v < 0:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(self, "Scenarios", plain(f"{text!r} is not a positive number."))
                self._fill_stack(s)
                return
            ov[key] = v
        if ov:
            s.stackup_overrides[ply] = ov
        else:
            s.stackup_overrides.pop(ply, None)
        self.results.pop(s.id, None)
        self._save()
        self.desc.setText(f"<b>{html.escape(s.name)}</b>: {html.escape(s.describe())}")

    def _fill_widths(self) -> None:
        self.w_from.clear()
        if self.board is None:
            return
        name = self.w_layer.currentText()
        lid = next((c.layer_id for c in self.board.stackup.copper if c.name == name), None)
        widths = sorted({round(seg.width_mm, 4) for (n, l_), runs in self.board.traces.items()
                         if l_ == lid for t in runs for seg in t.segments})
        for w in widths:
            self.w_from.addItem(f"{w:g}")

    def _fill_width_list(self, s: WhatIf) -> None:
        self.widths.clear()
        for w in s.width_changes:
            self.widths.addItem(f"{w.layer}: {w.from_mm:g} mm → {w.to_mm:g} mm")

    def add_width_change(self, layer: str, from_mm: float, to_mm: float) -> None:
        s = self.current()
        if s is None:
            return
        s.width_changes = [w for w in s.width_changes
                           if not (w.layer == layer and abs(w.from_mm - from_mm) < 1e-6)]
        s.width_changes.append(WidthChange(layer, from_mm, to_mm))
        self.results.pop(s.id, None)
        self._save()
        self._fill_width_list(s)
        self.desc.setText(f"<b>{html.escape(s.name)}</b>: {html.escape(s.describe())}")

    def _add_width(self) -> None:
        try:
            f, t = float(self.w_from.currentText()), float(self.w_to.currentText())
            if f <= 0 or t <= 0:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Scenarios", "Widths must be positive numbers (mm).")
            return
        self.add_width_change(self.w_layer.currentText(), f, t)

    def _remove_width(self) -> None:
        s = self.current()
        row = self.widths.currentRow()
        if s is None or not 0 <= row < len(s.width_changes):
            return
        del s.width_changes[row]
        self.results.pop(s.id, None)
        self._save()
        self._fill_width_list(s)

    # --- scenario list -----------------------------------------------------------

    def new_scenario(self, name: str | None = None) -> WhatIf:
        s = WhatIf(name=name or f"Scenario {len(self.scenarios) + 1}")
        self.scenarios.append(s)
        self._save()
        self._fill_list(len(self.scenarios) - 1)
        return s

    def _duplicate(self) -> None:
        s = self.current()
        if s is None:
            return
        d = s.to_dict()
        d.pop("id")
        d["name"] = s.name + " (copy)"
        self.scenarios.append(WhatIf.from_dict(d))
        self._save()
        self._fill_list(len(self.scenarios) - 1)

    def _rename(self) -> None:
        s = self.current()
        if s is None:
            return
        name, ok = QInputDialog.getText(self, "Rename Scenario", "Name:", text=s.name)
        if ok and name.strip():
            s.name = name.strip()
            self._save()
            self._fill_list(self.list.currentRow())

    def _delete(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.scenarios):
            return
        s = self.scenarios.pop(row)
        self.results.pop(s.id, None)
        self._save()
        self._fill_list(min(row, len(self.scenarios) - 1) if self.scenarios else None)

    # --- running -------------------------------------------------------------------

    def run(self) -> None:
        s = self.current()
        if s is None or self.board is None or self._thread is not None:
            return
        self.run_btn.setEnabled(False)
        self.progress.setVisible(True)
        thread = QThread(self)
        worker = _Worker(self.board, s)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # Bound methods of this (GUI-thread) widget, never lambdas: a lambda
        # slot has no receiver, so Qt would run it in the worker's thread and
        # touch widgets from there.
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_finished)
        self._thread, self._worker = thread, worker
        thread.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)

    def _on_failed(self, msg: str) -> None:
        self.summary.setText(plain(f"Scenario failed: {msg}"))

    def wait(self, timeout_s: float = 600.0) -> bool:
        import time

        from PySide6.QtWidgets import QApplication
        end = time.monotonic() + timeout_s
        while self._thread is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return self._thread is None

    def _on_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = self._worker = None
        self.run_btn.setEnabled(True)
        self.progress.setVisible(False)

    def _on_done(self, res: WhatIfResult) -> None:
        self.results[res.scenario.id] = res
        self.computed.emit()
        log.info("Scenario %s: %s", res.scenario.name, res.summary())
        if self.current() is res.scenario:
            self._show_result(res)

    def _show_result(self, res: WhatIfResult | None) -> None:
        t = self.table
        t.setSortingEnabled(False)
        if res is None:
            t.setRowCount(0)
            self.summary.setText("Not run yet.")
            t.setSortingEnabled(True)
            return
        self.summary.setText(plain(res.summary()))
        t.setRowCount(len(res.rows))
        for i, r in enumerate(res.rows):
            t.setItem(i, 0, _ro(r.net))
            t.setItem(i, 1, _ro(r.layer))
            t.setItem(i, 2, _ro(f"{r.width_mm:g}", r.width_mm))
            t.setItem(i, 3, _ro(f"{r.new_width_mm:g}", r.new_width_mm))
            t.setItem(i, 4, _ro(f"{r.base_z0:.1f}", r.base_z0))
            t.setItem(i, 5, _ro(f"{r.z0:.1f}", r.z0))
            t.setItem(i, 6, _ro(f"{r.delta_pct:+.1f}", r.delta_pct))
            t.setItem(i, 7, _ro(f"{r.base_delay_ps:.1f}", r.base_delay_ps))
            t.setItem(i, 8, _ro(f"{r.delay_ps:.1f}", r.delay_ps))
        t.setSortingEnabled(True)
        t.resizeColumnsToContents()
        self._apply_filter()

    def _apply_filter(self) -> None:
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, not self.col_filter.accepts(row))
