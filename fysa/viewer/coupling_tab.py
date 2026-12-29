"""The Coupling tab: the Phase 1 scan.

Top: run the scan (worker thread) with a rise time; a ranked table of
aggressor -> victim pairs. Bottom: the return-path issues. Selecting a pair
shows both signals and their coupled stretches on the board; selecting an
issue marks it with a red ring (red is kept for violations) and zooms to it.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.coupling import ScanSettings
from fysa.scan import Phase1Result, run_phase1
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.fypa_copies.table_filter import TableColumnFilter
from fysa.viewer.kpi import KpiStrip, bad_tone, good_tone
from fysa.viewer.plain_text import plain

log = logging.getLogger(__name__)

PAIR_COLUMNS = ["Aggressor", "Victim", "Same layer (mm)", "Broadside (mm)",
                "Min spacing (mm)", "Max kC", "Max kL", "NEXT (%)", "FEXT (%)", "Layers"]
PAIR_NUMERIC = (2, 3, 4, 5, 6, 7, 8)
ISSUE_COLUMNS = ["Issue", "Signal", "Net", "Layer", "Length (mm)", "X (mm)", "Y (mm)",
                 "Detail"]
ISSUE_NUMERIC = (4, 5, 6)


class _Worker(QObject):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, board, project, copper, settings) -> None:
        super().__init__()
        self.args = (board, project, copper, settings)

    def run(self) -> None:
        board, project, copper, settings = self.args
        try:
            self.done.emit(run_phase1(board, project, copper=copper, settings=settings,
                                      progress=self.progress.emit))
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Coupling scan failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


def _ro(text: str, value: float | None = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if value is not None:
        it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


class CouplingTab(QWidget):
    #: (aggressor, victim) picked in the pairs table, or ("", "") for none.
    pairPicked = Signal(str, str)
    #: An issue picked: x, y (mm).
    issuePicked = Signal(float, float)
    #: The scan ran for the current setup.
    computed = Signal()

    def __init__(self, window, notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self.result: Phase1Result | None = None
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.run_btn = QPushButton("Run coupling scan")
        self.run_btn.setToolTip("Find aggressor -> victim coupling and return-path problems "
                                "(the first scan of a design solves the coupling curves; "
                                "later scans reuse them)")
        self.run_btn.clicked.connect(self.run)
        bar.addWidget(self.run_btn)
        bar.addWidget(QLabel("Rise time (ns)"))
        self.rise = QLineEdit("1")
        self.rise.setMaximumWidth(70)
        self.rise.setToolTip("Aggressor edge rate (10-90 %); sets the crosstalk estimates")
        bar.addWidget(self.rise)
        self.status = QLabel("Not run yet.")
        self.status.setWordWrap(True)
        bar.addWidget(self.status, 1)
        lay.addLayout(bar)
        note = QLabel("Crosstalk is estimated as a share of the aggressor's swing, with both ends of "
                      "every line taken as matched and every coupled stretch added. A victim that "
                      "is not matched can pick up more; the Noise tab simulates its real ends. Tag "
                      "aggressors and victims to narrow the scan; with none tagged, suggested "
                      "aggressors are scanned against every other signal.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.kpi = KpiStrip()
        lay.addWidget(self.kpi)

        split = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.pairs = QTableWidget(0, len(PAIR_COLUMNS))
        self.pairs.setHorizontalHeaderLabels(PAIR_COLUMNS)
        self.pairs.verticalHeader().setVisible(False)
        self.pairs.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.pairs.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.pairs.setSortingEnabled(True)
        self.pairs.itemSelectionChanged.connect(self._on_pair)
        self.pair_filter = TableColumnFilter(self.pairs, numeric_cols=PAIR_NUMERIC)
        self.pair_filter.changed.connect(self._apply_filters)
        hb = QHBoxLayout()
        hb.addWidget(QLabel("<b>Aggressor → victim</b>"))
        hb.addStretch(1)
        hb.addWidget(self.pair_filter.make_clear_button())
        self.pair_export = TableCsvExport(self.pairs, name="Coupling", numeric_cols=PAIR_NUMERIC,
                                          file_stem=file_stem, start_dir=start_dir, notify=notify)
        hb.addWidget(self.pair_export.make_button())
        tl.addLayout(hb)
        tl.addWidget(self.pairs)
        split.addWidget(top)

        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        self.issues = QTableWidget(0, len(ISSUE_COLUMNS))
        self.issues.setHorizontalHeaderLabels(ISSUE_COLUMNS)
        self.issues.verticalHeader().setVisible(False)
        self.issues.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.issues.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.issues.setSortingEnabled(True)
        self.issues.itemSelectionChanged.connect(self._on_issue)
        self.issue_filter = TableColumnFilter(self.issues, numeric_cols=ISSUE_NUMERIC)
        self.issue_filter.changed.connect(self._apply_filters)
        hb = QHBoxLayout()
        self.issue_label = QLabel("<b>Return paths</b>")
        hb.addWidget(self.issue_label)
        hb.addStretch(1)
        hb.addWidget(self.issue_filter.make_clear_button())
        self.issue_export = TableCsvExport(self.issues, name="Return paths",
                                           numeric_cols=ISSUE_NUMERIC, file_stem=file_stem,
                                           start_dir=start_dir, notify=notify)
        hb.addWidget(self.issue_export.make_button())
        bl.addLayout(hb)
        bl.addWidget(self.issues)
        split.addWidget(bottom)
        lay.addWidget(split, 1)

    def clear(self) -> None:
        self.result = None
        self.pairs.setRowCount(0)
        self.issues.setRowCount(0)
        self.status.setText("Not run yet.")
        self.kpi.clear()

    def set_stale(self, stale: bool) -> None:
        """Grey the verdicts: they are from before a setup change."""
        self.kpi.set_dimmed(stale)

    def limit_pct(self) -> float:
        """The crosstalk estimate above which a pair is a warning (the
        report's limit)."""
        from fysa.report.model import ReportSettings
        proj = self.main.project
        return ReportSettings.from_dict(proj.report_settings if proj else None).xtalk_limit_pct

    def victim_scores(self) -> dict[str, float]:
        """Victim signal -> its worst pair's crosstalk estimate, % of the
        aggressor's swing (for colouring the board); empty before a scan."""
        out: dict[str, float] = {}
        if self.result is not None:
            for p in self.result.coupling.pairs:
                out[p.victim] = max(out.get(p.victim, 0.0), 100 * p.score)
        return out

    # --- running ---------------------------------------------------------------------

    def settings(self) -> ScanSettings:
        proj = self.main.project
        s = ScanSettings.from_dict(proj.viewer_settings.get("coupling_scan") if proj else None)
        try:
            s.rise_time_ns = max(float(self.rise.text()), 1e-3)
        except ValueError:
            self.rise.setText(f"{s.rise_time_ns:g}")
        return s

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def run(self) -> None:
        w = self.main
        if w.board is None or w.project is None or self._thread is not None:
            return
        s = self.settings()
        w.project.viewer_settings["coupling_scan"] = s.to_dict()
        self.run_btn.setEnabled(False)
        thread = QThread(self)
        worker = _Worker(w.board, w.project, w.copper, s)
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

    def wait(self, timeout_s: float = 900.0) -> bool:
        import time

        from PySide6.QtWidgets import QApplication
        end = time.monotonic() + timeout_s
        while self._thread is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return self._thread is None

    def _on_progress(self, msg: str) -> None:
        self.status.setText(plain(msg))

    def _on_failed(self, msg: str) -> None:
        self.status.setText(plain(f"Scan failed: {msg}"))

    def _on_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = self._worker = None
        self.run_btn.setEnabled(True)

    def _on_done(self, res: Phase1Result) -> None:
        self.result = res
        sc = res.coupling
        names = {c.layer_id: c.name for c in self.main.board.stackup.copper}
        self.status.setText(
            plain(f"{len(sc.pairs)} coupled pairs: {len(sc.aggressors)} aggressors ({sc.aggressors_from}) "
            f"against {len(sc.victims)} victims ({sc.victims_from}), rise time "
            f"{sc.settings.rise_time_ns:g} ns. {len(res.returns)} return-path issues on "
            f"{len(res.checked)} signals."))
        t = self.pairs
        t.setSortingEnabled(False)
        self.issues.setSortingEnabled(False)
        t.setRowCount(len(sc.pairs))
        for i, p in enumerate(sc.pairs):
            t.setItem(i, 0, _ro(p.aggressor))
            t.setItem(i, 1, _ro(p.victim))
            t.setItem(i, 2, _ro(f"{p.length_same:.1f}", p.length_same))
            t.setItem(i, 3, _ro(f"{p.length_broadside:.1f}", p.length_broadside))
            t.setItem(i, 4, _ro(f"{p.min_spacing:.3f}", p.min_spacing))
            t.setItem(i, 5, _ro(f"{p.max_kc:.3f}", p.max_kc))
            t.setItem(i, 6, _ro(f"{p.max_kl:.3f}", p.max_kl))
            t.setItem(i, 7, _ro(f"{100 * p.next:.2f}", 100 * p.next))
            t.setItem(i, 8, _ro(f"{100 * p.fext:.2f}", 100 * p.fext))
            t.setItem(i, 9, _ro(", ".join(names.get(lid, str(lid)) for lid in sorted(p.layers))))
        t.setSortingEnabled(True)
        # Worst first: by the near-end estimate, largest at the top.
        t.sortItems(7, Qt.SortOrder.DescendingOrder)
        t.resizeColumnsToContents()
        u = self.issues
        u.setSortingEnabled(False)
        u.setRowCount(len(res.returns))
        for i, s in enumerate(res.returns):
            kind_item = _ro(s.kind)
            kind_item.setData(Qt.ItemDataRole.UserRole + 1, (s.x, s.y))
            u.setItem(i, 0, kind_item)
            u.setItem(i, 1, _ro(s.xnet))
            u.setItem(i, 2, _ro(s.net))
            u.setItem(i, 3, _ro(names.get(s.layer_id, str(s.layer_id))))
            u.setItem(i, 4, _ro(f"{s.length_mm:.2f}", s.length_mm))
            u.setItem(i, 5, _ro(f"{s.x:.2f}", s.x))
            u.setItem(i, 6, _ro(f"{s.y:.2f}", s.y))
            u.setItem(i, 7, _ro(s.detail))
        # Keep the scan's order (voids, then splits, then layer changes) until
        # the user sorts a column: clear the sort column before re-enabling
        # sorting, which would otherwise re-sort at once.
        u.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        u.setSortingEnabled(True)
        u.resizeColumnsToContents()
        self.issue_label.setText(f"<b>Return paths</b> ({len(res.returns)} on "
                                 f"{len(res.checked)} signals)")
        self.main.show_violations([(s.x, s.y) for s in res.returns])
        lim = self.limit_pct()
        over = sum(1 for p in sc.pairs if 100 * p.score > lim)
        worst = max((100 * p.score for p in sc.pairs), default=0.0)
        self.kpi.set_tiles([
            (str(len(sc.pairs)), "coupled pairs", ""),
            (str(len(sc.pairs) - over), f"at or under {lim:g} %",
             good_tone(len(sc.pairs) - over)),
            (str(over), f"over {lim:g} % crosstalk", bad_tone(over, len(sc.pairs))),
            (f"{worst:.1f} %", "worst pair (matched ends)", "warn" if over else ""),
            (str(len(res.returns)), f"return-path issues on {len(res.checked)} signals",
             bad_tone(len(res.returns), len(res.checked)))])
        self.computed.emit()
        self._apply_filters()

    def _apply_filters(self) -> None:
        for row in range(self.pairs.rowCount()):
            self.pairs.setRowHidden(row, not self.pair_filter.accepts(row))
        for row in range(self.issues.rowCount()):
            self.issues.setRowHidden(row, not self.issue_filter.accepts(row))

    def _on_pair(self) -> None:
        rows = self.pairs.selectionModel().selectedRows()
        if not rows:
            self.pairPicked.emit("", "")
            return
        r = rows[0].row()
        a, v = self.pairs.item(r, 0), self.pairs.item(r, 1)
        if a is not None and v is not None:
            self.pairPicked.emit(a.text(), v.text())

    def _on_issue(self) -> None:
        rows = self.issues.selectionModel().selectedRows()
        if not rows:
            return
        it = self.issues.item(rows[0].row(), 0)
        if it is not None:
            x, y = it.data(Qt.ItemDataRole.UserRole + 1)
            self.issuePicked.emit(float(x), float(y))
