# The overview table, the list of changes and the naming, delete and stop
# behaviour follow FYPA's fypa/viewer/scenarios_tab.py (github.com/anarthrous-eda/FYPA,
# commit 3f5fcfc) and FYTA's fyta/viewer/scenarios_tab.py (github.com/anarthrous-eda/FYTA,
# commit b2ab0a4); the content is FYSA's. AGPL-3.0-or-later; see NOTICE.
"""The Scenarios tab: scenarios that change the stackup or trace widths,
compared against the base design's impedances and, when asked for, its
coupling, noise and signal integrity (:mod:`fysa.whatif`).

One table lists the base design and every scenario with its headline
numbers; below it are the selected one's changes, each with its own reset,
and the net-by-net comparison. Scenarios live in the project file
(:attr:`ProjectFile.what_ifs`); every edit is saved through the
``on_change`` callback. A run solves copies in a worker thread, and its
numbers are marked out of date once the base design changes.
"""
from __future__ import annotations

import copy
import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QSignalBlocker, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.board import Board
from fysa.importers.altium.extract import STACK_PLY_COPPER, STACK_PLY_DIELECTRIC
from fysa.materials import Material
from fysa.project_file import ProjectFile
from fysa.trace_props import LOSS_HZ
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.header_badge import add_dk_df_badges
from fysa.viewer.item_colours import recolour, set_flagged
from fysa.viewer.material_menu import add_library
from fysa.viewer.plain_text import plain
from fysa.viewer.sim_tabs import _Table
from fysa.whatif import (
    ANALYSES,
    ANALYSIS_LABEL,
    ANALYSIS_METRIC,
    COUPLING,
    NOISE,
    SI,
    BaseResults,
    Cancelled,
    Change,
    WhatIf,
    WhatIfResult,
    WidthChange,
    compare_scenario,
    merged_overrides,
    scenario_board,
    solve_base,
)

log = logging.getLogger(__name__)

BASE_NAME = "Base design"
RESULT_COLUMNS = ["Net", "Layer", "Width (mm)", "New width (mm)", "Base Z0 (Ω)",
                  "Scenario Z0 (Ω)", "ΔZ0 (%)", "Base delay (ps)", "Scenario delay (ps)"]
RESULT_NUMERIC = (2, 3, 4, 5, 6, 7, 8)
METRIC_NAME = {COUPLING: "Aggressor → victim", NOISE: "Victim", SI: "Net"}
LOSS_COLUMNS = ["Net", "Layer", "New width (mm)", *(
    f"{what} {hz / 1e9:g} GHz{unit}" for hz in LOSS_HZ
    for what, unit in (("Base", ""), ("Scenario", ""), ("Change", " (%)")))]
OVERVIEW_COLUMNS = ["Design", "Changes from base", "Largest ΔZ0",
                    f"Largest Δloss at {max(LOSS_HZ) / 1e9:g} GHz", "Worst crosstalk (%)",
                    "Worst noise (µV)", "Worst overshoot (%)", "Status"]
#: Overview column of each analysis's worst value.
WORST_COLUMN = {COUPLING: 4, NOISE: 5, SI: 6}
STATUS_COLUMN = 7

NOT_RUN = "Not run"
RUNNING = "Running…"
SOLVED = "Solved"
OUT_OF_DATE = "Out of date"
FAILED = "Failed"
_STATUS_TONE = {SOLVED: "ok", FAILED: "err", OUT_OF_DATE: "warn_fg"}


class _Worker(QObject):
    """Runs one scenario, or only the base design (*scenario* None), on
    copies of the board and the project taken when it started."""

    progress = Signal(str)
    done = Signal(object, object)            # WhatIfResult or None, BaseResults
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, board: Board, project: ProjectFile, copper, scenario: WhatIf | None,
                 analyses: tuple[str, ...], base: BaseResults | None) -> None:
        super().__init__()
        self.board = scenario_board(board)
        self.project = copy.deepcopy(project)
        self.scenario = copy.deepcopy(scenario)
        self.copper, self.analyses, self.base = copper, analyses, base
        self.cancel = False

    def _say(self, msg: str) -> None:
        if self.cancel:
            raise Cancelled
        self.progress.emit(msg)

    def run(self) -> None:
        res = None
        try:
            if self.scenario is None:
                base = solve_base(self.board, self.project, self.analyses, copper=self.copper,
                                  base=self.base, progress=self._say)
            else:
                res, base = compare_scenario(self.board, self.project, self.scenario,
                                             self.analyses, copper=self.copper, base=self.base,
                                             progress=self._say)
        except Cancelled:
            self.stopped.emit()
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Scenario failed")
            self.failed.emit(f"{type(e).__name__}: {e}")
        else:
            self.done.emit(res, base)


def _ro(text: str, value: float | None = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if value is not None:
        it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


def _num(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.3g}"


class WhatIfTab(QWidget):
    #: A scenario was run for the current setup.
    computed = Signal()
    #: What the board shows for the selected scenario may have changed.
    resultsChanged = Signal()
    #: Show the selected scenario's impedance changes on the board.
    showOnBoard = Signal()
    #: Stackup overrides to make the base design's own.
    makeBase = Signal(dict)

    def __init__(self, window, on_change: Callable[[list[dict]], None],
                 notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self.notify, self.file_stem, self.start_dir = notify, file_stem, start_dir
        self.board: Board | None = None
        self.scenarios: list[WhatIf] = []
        self.results: dict[str, WhatIfResult] = {}
        self.errors: dict[str, str] = {}
        self.base: BaseResults | None = None
        self._selected: WhatIf | None = None
        self._changes: list[Change] = []
        self._on_change = on_change
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self._filling = False

        outer = QVBoxLayout(self)
        actions = QHBoxLayout()
        actions.addWidget(QLabel("Compare impedance and"))
        self.analysis_boxes: dict[str, QCheckBox] = {}
        for key in ANALYSES:
            box = QCheckBox(ANALYSIS_LABEL[key])
            box.toggled.connect(self._on_analyses)
            actions.addWidget(box)
            self.analysis_boxes[key] = box
        self.analysis_boxes[COUPLING].setToolTip("The coupling scan's estimate for every "
                                                 "aggressor and victim")
        self.analysis_boxes[NOISE].setToolTip("The noise simulation's total for every victim; "
                                              "the slowest of the three")
        self.analysis_boxes[SI].setToolTip("The overshoot of every aggressor's edges")
        actions.addStretch(1)
        self.new_btn = self._button(actions, "New scenario…", self.ask_create)
        self.copy_btn = self._button(actions, "Duplicate…", self._ask_duplicate)
        self.rename_btn = self._button(actions, "Rename…", self._rename)
        self.delete_btn = self._button(actions, "Delete", self._confirm_delete)
        outer.addLayout(actions)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        outer.addWidget(split, 1)
        t = self.overview = QTableWidget(0, len(OVERVIEW_COLUMNS))
        t.setHorizontalHeaderLabels(OVERVIEW_COLUMNS)
        t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        t.setWordWrap(False)
        t.setAlternatingRowColors(True)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(34)
        header = t.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        t.setColumnWidth(0, 175)
        t.currentCellChanged.connect(self._on_pick)
        split.addWidget(t)

        detail = QWidget()
        body = QVBoxLayout(detail)
        body.setContentsMargins(0, 6, 0, 0)
        bar = QHBoxLayout()
        self.desc = QLabel(BASE_NAME)
        self.desc.setTextFormat(Qt.TextFormat.PlainText)
        font = self.desc.font()
        font.setBold(True)
        self.desc.setFont(font)
        bar.addWidget(self.desc)
        self.run_btn = self._button(bar, "Run Scenario", self.run)
        self.stop_btn = self._button(bar, "Stop", self.stop)
        self.stop_btn.setVisible(False)
        self.board_btn = self._button(bar, "Show on Board", self.showOnBoard.emit)
        self.board_btn.setToolTip("Colour each net by how far this scenario moves its impedance")
        self.base_btn = self._button(bar, "Make this the base…", self._make_base)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(120)
        self.progress.setVisible(False)
        bar.addWidget(self.progress)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.summary, 1)
        body.addLayout(bar)

        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.setChildrenCollapsible(False)
        body.addWidget(columns, 1)
        columns.addWidget(self._build_editor())
        self.tabs = QTabWidget()
        self.imp_results = _Table(RESULT_COLUMNS, RESULT_NUMERIC, "Scenarios", self)
        self.table = self.imp_results.table
        self._add_results(self.imp_results, "Impedance")
        self.loss_results = _Table(LOSS_COLUMNS, tuple(range(2, len(LOSS_COLUMNS))),
                                   "Scenarios Loss", self)
        self._add_results(self.loss_results, "Loss", "Trace loss (dB/mm)")
        self.metric_tables: dict[str, _Table] = {}
        for key in ANALYSES:
            what, unit = ANALYSIS_METRIC[key]
            tbl = _Table([METRIC_NAME[key], f"Base ({unit})", f"Scenario ({unit})",
                          f"Change ({unit})", "Note"], (1, 2, 3),
                         f"Scenarios {ANALYSIS_LABEL[key]}", self)
            self._add_results(tbl, ANALYSIS_LABEL[key], what)
            self.metric_tables[key] = tbl
        columns.addWidget(self.tabs)
        columns.setSizes([470, 760])
        split.addWidget(detail)
        split.setSizes([190, 520])
        self._select(None)

    @staticmethod
    def _button(row: QHBoxLayout, title: str, slot: Callable[[], object]) -> QPushButton:
        b = QPushButton(title)
        b.clicked.connect(lambda: slot())
        row.addWidget(b)
        return b

    def _add_results(self, tbl: _Table, title: str, what: str = "Impedance of every trace"
                     ) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 0)
        lay.addLayout(tbl.bar(what))
        lay.addWidget(tbl.table)
        self.tabs.addTab(page, title)

    def _build_editor(self) -> QWidget:
        self.editor = QWidget()
        lay = QVBoxLayout(self.editor)
        lay.setContentsMargins(0, 0, 0, 0)
        t = self.change_table = QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["Changes from base", ""])
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(28)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.setColumnWidth(1, 38)
        lay.addWidget(t, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Stackup"))
        row.addStretch(1)
        self.material_btn = QPushButton("Replace dielectrics")
        self.material_btn.setToolTip(plain(
            "Give every dielectric layer the Dk and Df of one material. Thicknesses and "
            "soldermask stay as they are"))
        menu = QMenu(self.material_btn)
        menu.addAction("Base design's values").triggered.connect(
            lambda: self.replace_dielectrics(None))
        add_library(menu, self.replace_dielectrics)
        self.material_btn.setMenu(menu)
        row.addWidget(self.material_btn)
        self.reset_btn = self._button(row, "Reset all", self._reset_all)
        lay.addLayout(row)
        self.stack = QTableWidget(0, 5)
        self.stack.setHorizontalHeaderLabels(["Layer", "Kind", "Thickness (mm)", "Dk", "Df"])
        add_dk_df_badges(self.stack, 3, 4)
        self.stack.verticalHeader().setVisible(False)
        self.stack.itemChanged.connect(self._on_stack_edit)
        lay.addWidget(self.stack, 2)
        wrow = QHBoxLayout()
        wrow.addWidget(QLabel("Trace widths"))
        self.w_layer = QComboBox()
        self.w_from = QComboBox()
        self.w_from.setEditable(True)
        self.w_to = QComboBox()
        self.w_to.setEditable(True)
        self.w_layer.currentIndexChanged.connect(self._fill_widths)
        for wdg in (self.w_layer, self.w_from, QLabel("mm →"), self.w_to, QLabel("mm")):
            wrow.addWidget(wdg)
        for combo in (self.w_layer, self.w_from, self.w_to):
            combo.setMinimumWidth(70)
        self._button(wrow, "Add", self._add_width)
        wrow.addStretch(1)
        lay.addLayout(wrow)
        return self.editor

    # --- data ------------------------------------------------------------------

    def set_board(self, board: Board, scenarios: list[dict]) -> None:
        self.stop()
        self.board = board
        self.scenarios = [WhatIf.from_dict(d) for d in scenarios]
        self.results, self.errors, self.base = {}, {}, None
        project = self.main.project
        picked = (project.viewer_settings.get("scenario_analyses") if project else None) or ()
        for key, box in self.analysis_boxes.items():
            with QSignalBlocker(box):
                box.setChecked(key in picked)
        self.w_layer.clear()
        for c in board.stackup.copper:
            self.w_layer.addItem(c.name)
        self._select(self.scenarios[0] if self.scenarios else None)

    def current(self) -> WhatIf | None:
        """The selected scenario, or None for the base design."""
        return self._selected

    def analyses(self) -> tuple[str, ...]:
        return tuple(k for k, box in self.analysis_boxes.items() if box.isChecked())

    def _on_analyses(self) -> None:
        if self.main.project is not None:
            self.main.project.viewer_settings["scenario_analyses"] = list(self.analyses())
            self._save()
        self.refresh()

    def _save(self, edited: WhatIf | None = None, *, later: bool = False) -> None:
        """Save the scenarios. *edited*: its changes are new, so its results
        go. *later* shows that once the present event is over: a table can't
        be filled from inside its own edit."""
        if edited is not None:
            if self._running() is edited:
                self.stop()
            self.results.pop(edited.id, None)
            self.errors.pop(edited.id, None)
        self._on_change([s.to_dict() for s in self.scenarios])
        if edited is not None:
            QTimer.singleShot(0, self, self.refresh) if later else self.refresh()

    def is_stale(self, s: WhatIf | None) -> bool:
        """The base design has changed since *s* was run (None: since the
        base design itself was)."""
        res = self.results.get(s.id) if s else None
        if self.board is None or self.main.project is None:
            return False
        if s is None:
            from fysa.whatif import base_fingerprint
            return self.base is not None and self.base.fingerprint != base_fingerprint(
                self.board, self.main.project, ANALYSES)
        return res is not None and res.is_stale(self.board, self.main.project)

    def current_results(self) -> dict[str, WhatIfResult]:
        """The results that still describe the design as it is, for the report."""
        return {s.id: self.results[s.id] for s in self.scenarios
                if s.id in self.results and not self.is_stale(s)}

    def shown_result(self) -> tuple[WhatIfResult, bool] | None:
        """The selected scenario's result and whether it is out of date."""
        s = self.current()
        res = self.results.get(s.id) if s else None
        return None if res is None else (res, self.is_stale(s))

    def status_of(self, s: WhatIf | None) -> str:
        if self._worker is not None and (self._worker.scenario.id if self._worker.scenario
                                         else None) == (s.id if s else None):
            return RUNNING
        if s is not None and s.id in self.errors:
            return FAILED
        if (s.id not in self.results) if s is not None else (self.base is None):
            return NOT_RUN
        return OUT_OF_DATE if self.is_stale(s) else SOLVED

    # --- the overview ------------------------------------------------------------

    def refresh(self) -> None:
        """Everything on the tab again, and the board's colours with it."""
        self._fill_overview()
        self._fill_detail()
        self.resultsChanged.emit()

    def _worst(self, s: WhatIf | None, key: str) -> tuple[float, bool] | None:
        """An analysis's worst value for one design, and whether any is
        flagged; None when it has not run or had nothing to value."""
        if s is None:
            got = self.base.metrics.get(key) if self.base is not None else None
            values = list(got.values()) if got is not None else None
        else:
            res = self.results.get(s.id)
            rows = res.metrics.get(key) if res is not None else None
            values = None if rows is None else [(r.value, r.flag) for r in rows
                                                if r.value is not None]
        return (max(v for v, _f in values), any(f for _v, f in values)) if values else None

    def _fill_overview(self) -> None:
        t = self.overview
        stack = self.board.stackup if self.board is not None else None
        tone = _T()
        with QSignalBlocker(t):
            t.setRowCount(1 + len(self.scenarios) if self.board is not None else 0)
            for row, s in enumerate([None, *self.scenarios][:t.rowCount()]):
                status = self.status_of(s)
                res = self.results.get(s.id) if s else None
                changes = " · ".join(c.text for c in s.changes(stack)) if s else ""
                worst = res.largest if res is not None else None
                lossy, hz = (res.largest_loss, res.loss_hz) if res is not None else (None, None)
                cells = [s.name if s else BASE_NAME, changes or "—",
                         f"{worst.delta_pct:+.1f} %" if worst is not None else "—",
                         "—" if lossy is None or hz is None else
                         f"{lossy.loss_delta_pct(hz):+.1f} %"]
                tips = [cells[0], changes, "" if worst is None else
                        f"{worst.net} on {worst.layer}: {worst.base_z0:.1f} → {worst.z0:.1f} Ω",
                        "" if lossy is None or hz is None else
                        f"{lossy.net} on {lossy.layer}: {_num(lossy.base_loss[hz])} → "
                        f"{_num(lossy.loss[hz])} dB/mm"]
                flags = [False] * 4
                for key in ANALYSES:
                    got = self._worst(s, key)
                    cells.append("—" if got is None else _num(got[0]))
                    flags.append(got is not None and got[1])
                    tips.append("")
                cells.append(status)
                tips.append(self.errors.get(s.id, "") if s else "")
                for col, text in enumerate(cells):
                    it = _ro(text)
                    it.setToolTip(plain(tips[col] if col < len(tips) else ""))
                    if col == 0:
                        font = it.font()
                        font.setBold(True)
                        it.setFont(font)
                    if 2 <= col < STATUS_COLUMN:
                        it.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                            | Qt.AlignmentFlag.AlignVCenter)
                        if status == OUT_OF_DATE:
                            it.setForeground(QColor(tone["fg_dim"]))
                        elif flags[col]:
                            set_flagged(it, True)
                    if col == STATUS_COLUMN:
                        it.setForeground(QColor(tone[_STATUS_TONE.get(status, "fg_hint")]))
                    t.setItem(row, col, it)
            for key, col in WORST_COLUMN.items():
                t.setColumnHidden(col, not self.analysis_boxes[key].isChecked())
            if t.rowCount():
                t.setCurrentCell(1 + self.scenarios.index(self._selected)
                                 if self._selected in self.scenarios else 0, 0)

    def _on_pick(self, row: int, _col: int, before: int, _old_col: int) -> None:
        if row >= 0 and row != before:
            self._select(self.scenarios[row - 1] if row else None)

    def _select(self, s: WhatIf | None) -> None:
        self._selected = s
        self.refresh()

    # --- the selected one ----------------------------------------------------------

    def _fill_detail(self) -> None:
        s = self.current()
        loaded = self.board is not None
        busy = self._thread is not None
        self.desc.setText(s.name if s else BASE_NAME)
        self.new_btn.setEnabled(loaded)
        for b in (self.copy_btn, self.rename_btn, self.delete_btn):
            b.setEnabled(s is not None)
        self.run_btn.setText("Run Scenario" if s else "Run")
        self.run_btn.setEnabled(loaded and not busy)
        self.run_btn.setVisible(not busy)
        self.stop_btn.setVisible(busy)
        self.progress.setVisible(busy)
        self.base_btn.setEnabled(s is not None and not s.is_empty and not busy)
        shown = self.shown_result()
        self.board_btn.setText("Show previous run" if shown and shown[1] else "Show on Board")
        self.board_btn.setEnabled(shown is not None)
        self.editor.setEnabled(s is not None and loaded)
        self._fill_stack(s or WhatIf(BASE_NAME))
        self._fill_changes(s)
        self._show_result(s)

    def _fill_changes(self, s: WhatIf | None) -> None:
        self._changes = s.changes(self.board.stackup) if s and self.board is not None else []
        t = self.change_table
        t.setRowCount(0)             # drops the old rows' buttons
        t.setRowCount(len(self._changes))
        for row, c in enumerate(self._changes):
            it = _ro(c.text)
            it.setToolTip(plain(c.text))
            t.setItem(row, 0, it)
            b = QPushButton("↺")
            b.setAccessibleName("Restore the base value")
            b.setToolTip("Restore the base value")
            b.clicked.connect(lambda _c=False, change=c: self.undo_change(change))
            t.setCellWidget(row, 1, b)
        self.reset_btn.setEnabled(bool(self._changes))

    def undo_change(self, change: Change) -> None:
        s = self.current()
        if s is not None:
            s.undo(change)
            self._save(s)

    def _reset_all(self) -> None:
        s = self.current()
        if s is None or not self._ask("Reset all", f"Reset all changes in “{s.name}”?"):
            return
        s.stackup_overrides.clear()
        s.width_changes.clear()
        self._save(s)

    def replace_dielectrics(self, material: Material | None) -> None:
        """Give every dielectric of the scenario the Dk and Df of *material*
        (None: the base design's)."""
        s = self.current()
        if s is None or self.board is None:
            return
        for p in self.board.stackup.plies:
            if p.kind != STACK_PLY_DIELECTRIC:
                continue
            ov = s.stackup_overrides.setdefault(p.name, {})
            for key in ("dk", "df"):
                value = getattr(material, key) if material is not None else None
                # A value the base design has already is no change.
                if value is None or value == getattr(p, key):
                    ov.pop(key, None)
                else:
                    ov[key] = value
            if not ov:
                del s.stackup_overrides[p.name]
        self._save(s)

    def _ask(self, title: str, question: str) -> bool:
        return QMessageBox.question(
            self, title, plain(question),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _fill_stack(self, s: WhatIf) -> None:
        if self.board is None:
            self.stack.setRowCount(0)
            return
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
                it = QTableWidgetItem(f"{ov[key]:g}" if key in ov else
                                      "" if base is None or copper else f"{base:.4g}")
                it.setToolTip(plain("" if base is None or copper else
                                    f"Base design: {base:.4g}. Clear the cell to go back to it"))
                if copper:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if key in ov:
                    font = it.font()
                    font.setBold(True)
                    it.setFont(font)
                    it.setForeground(QColor(_T()["accent"]))
                else:
                    it.setForeground(QColor(_T()["fg_dim"]))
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
        if key is None or name_item is None or self.board is None:
            return
        ply = name_item.text()
        text = item.text().strip()
        ov = dict(s.stackup_overrides.get(ply, {}))
        if not text:
            ov.pop(key, None)
        else:
            try:
                v = float(text)
                if not v >= 0:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(self, "Scenarios", plain(f"{text!r} is not a positive number."))
                self._fill_stack(s)
                return
            old = next((getattr(p, key) for p in self.board.stackup.plies if p.name == ply), None)
            if key not in ov and old is not None and text == f"{old:.4g}":
                return                     # the cell was opened and left as it was
            ov[key] = v
        if ov:
            s.stackup_overrides[ply] = ov
        else:
            s.stackup_overrides.pop(ply, None)
        self._save(s, later=True)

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

    def add_width_change(self, layer: str, from_mm: float, to_mm: float) -> None:
        s = self.current()
        if s is None:
            return
        s.width_changes = [w for w in s.width_changes
                           if not (w.layer == layer and abs(w.from_mm - from_mm) < 1e-6)]
        s.width_changes.append(WidthChange(layer, from_mm, to_mm))
        self._save(s)

    def _add_width(self) -> None:
        try:
            f, t = float(self.w_from.currentText()), float(self.w_to.currentText())
            if not (f > 0 and t > 0):
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Scenarios", "Widths must be positive numbers (mm).")
            return
        self.add_width_change(self.w_layer.currentText(), f, t)

    # --- scenario list -----------------------------------------------------------

    def _ask_name(self, title: str, initial: str, old: WhatIf | None = None) -> str:
        """A name no other scenario has; "" when cancelled."""
        taken = {BASE_NAME.casefold(), *(s.name.casefold() for s in self.scenarios
                                         if s is not old)}
        while True:
            name, ok = QInputDialog.getText(self, title, "Name:", text=initial)
            if not ok:
                return ""
            initial = name.strip()
            if initial and initial.casefold() not in taken:
                return initial
            QMessageBox.warning(self, title, "Choose a name no other scenario has.")

    def ask_create(self) -> None:
        taken = {s.name for s in self.scenarios}
        n = next(i for i in range(1, len(taken) + 2) if f"Scenario {i}" not in taken)
        name = self._ask_name("New Scenario", f"Scenario {n}")
        if name:
            self.new_scenario(name)

    def new_scenario(self, name: str | None = None) -> WhatIf:
        s = WhatIf(name=name or f"Scenario {len(self.scenarios) + 1}")
        self._append(s)
        return s

    def _append(self, s: WhatIf) -> None:
        self.scenarios.append(s)
        self._save()
        self._select(s)

    def _ask_duplicate(self) -> None:
        s = self.current()
        name = self._ask_name("Duplicate Scenario", f"{s.name} (copy)") if s else ""
        if s is not None and name:
            self.duplicate(s, name)

    def duplicate(self, s: WhatIf, name: str) -> WhatIf:
        d = s.to_dict()
        d.pop("id")
        d["name"] = name
        new = WhatIf.from_dict(d)
        self._append(new)
        return new

    def _rename(self) -> None:
        s = self.current()
        name = self._ask_name("Rename Scenario", s.name, s) if s else ""
        if s is not None and name:
            s.name = name
            self._save()
            self.refresh()

    def _confirm_delete(self) -> None:
        s = self.current()
        if s is not None and self._ask("Delete Scenario", f"Delete “{s.name}”?"):
            self.delete(s)

    def delete(self, s: WhatIf) -> None:
        if self._running() is s:
            self.stop()
        row = self.scenarios.index(s)
        self.scenarios.remove(s)
        self.results.pop(s.id, None)
        self.errors.pop(s.id, None)
        self._save()
        self._select(self.scenarios[min(row, len(self.scenarios) - 1)]
                     if self.scenarios else None)

    def _make_base(self) -> None:
        """The scenario's stackup becomes the project's own. Trace widths
        can't: they are the layout's."""
        s = self.current()
        if s is None or self.board is None:
            return
        title = "Make This the Base"
        if s.width_changes:
            QMessageBox.information(
                self, title, plain(
                    f"“{s.name}” changes trace widths, which only the layout can make the "
                    "design's own. Change them in the layout tool and reload the design, or "
                    "duplicate the scenario and take its width changes out to make its stackup "
                    "the base."))
            return
        if self._ask(title, f"Make “{s.name}” the base design?\n\nIts stackup values are copied "
                            "to the Stackup tab, and every result so far becomes out of date."):
            self.makeBase.emit(merged_overrides(self.board, s))

    # --- running -------------------------------------------------------------------

    def _running(self) -> WhatIf | None:
        run = self._worker.scenario if self._worker is not None else None
        return next((s for s in self.scenarios if run is not None and s.id == run.id), None)

    def run(self) -> None:
        """Run the selected scenario, or the base design alone."""
        if self.board is None or self.main.project is None or self._thread is not None:
            return
        s = self.current()
        if s is not None:
            self.errors.pop(s.id, None)
        thread = QThread(self)
        worker = _Worker(self.board, self.main.project, self.main.copper, s, self.analyses(),
                         self.base)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # Bound methods of this (GUI-thread) widget, never lambdas: a lambda
        # slot has no receiver, so Qt would run it in the worker's thread and
        # touch widgets from there.
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        for sig in (worker.done, worker.failed, worker.stopped):
            sig.connect(thread.quit)
        thread.finished.connect(self._on_finished)
        self._thread, self._worker = thread, worker
        self.refresh()
        thread.start()

    def stop(self) -> None:
        """Ask the run to stop; it does at its next step."""
        if self._worker is not None:
            self._worker.cancel = True
            self.stop_btn.setEnabled(False)
            self.summary.setText("Stopping…")

    def shutdown(self) -> None:
        """The window is closing: end a run before its thread goes with it."""
        self.stop()
        if self._thread is not None:
            self._thread.wait(10000)

    def _on_progress(self, msg: str) -> None:
        if self._worker is not None and not self._worker.cancel:
            self.summary.setText(plain(msg))

    def _on_failed(self, msg: str) -> None:
        s = self._running()
        if s is not None:
            self.errors[s.id] = msg
        else:
            self.notify(f"The base design's run failed: {msg}")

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
        self.stop_btn.setEnabled(True)
        self.refresh()

    def _on_done(self, res: WhatIfResult | None, base: BaseResults) -> None:
        # Stop, an edit or another design can overtake a result on its way here.
        if self._worker is None or self._worker.cancel \
                or self.board is None or self._worker.board.extract is not self.board.extract:
            return
        self.base = base
        if res is not None and self._running() is not None:
            self.results[res.scenario.id] = res
            log.info("Scenario %s: %s", res.scenario.name, res.summary())
        self.computed.emit()

    # --- results -------------------------------------------------------------------

    def _show_result(self, s: WhatIf | None) -> None:
        res = self.results.get(s.id) if s else None
        stale = self.is_stale(s)
        if self._thread is not None:
            pass                           # the run's progress is showing
        elif s is not None and s.id in self.errors:
            self.summary.setText(plain(f"Failed: {self.errors[s.id]}"))
        elif res is None:
            self.summary.setText("" if s is None else
                                 "Change the stackup or a trace width, then run." if s.is_empty
                                 else "Not run yet.")
        else:
            self.summary.setText(plain(
                ("Out of date: the base design has changed since this ran. " if stale else "")
                + " ".join([res.summary(), *res.notes])))
        rows, keys = [], []
        for i, r in enumerate(res.rows if res else ()):
            rows.append([_ro(r.net), _ro(r.layer), _ro(f"{r.width_mm:g}", r.width_mm),
                         _ro(f"{r.new_width_mm:g}", r.new_width_mm),
                         _ro(f"{r.base_z0:.1f}", r.base_z0), _ro(f"{r.z0:.1f}", r.z0),
                         _ro(f"{r.delta_pct:+.1f}", r.delta_pct),
                         _ro(f"{r.base_delay_ps:.1f}", r.base_delay_ps),
                         _ro(f"{r.delay_ps:.1f}", r.delay_ps)])
            keys.append(str(i))
        self.imp_results.fill(rows, keys)
        self.loss_results.fill([
            [_ro(r.net), _ro(r.layer), _ro(f"{r.new_width_mm:g}", r.new_width_mm)]
            + [_ro(text, v) for hz in LOSS_HZ
               for text, v in ((_num(r.base_loss[hz]), r.base_loss[hz]),
                               (_num(r.loss[hz]), r.loss[hz]),
                               (f"{r.loss_delta_pct(hz):+.1f}", r.loss_delta_pct(hz)))]
            for r in (res.rows if res else ())], keys)
        recolour(self.loss_results.table, dimmed=stale)
        for i, key in enumerate(ANALYSES):
            tbl = self.metric_tables[key]
            rows, keys = [], []
            for m in (res.metrics.get(key, ()) if res else ()):
                cells = [_ro(m.name)]
                for v, flag, spec in ((m.base, m.base_flag, ""), (m.value, m.flag, ""),
                                      (m.change, False, "+")):
                    it = _ro("—" if v is None else
                             ("+" if spec and v > 0 else "") + _num(v), v)
                    if flag:
                        set_flagged(it, True)
                    cells.append(it)
                rows.append([*cells, _ro(m.note)])
                keys.append(m.name)
            tbl.fill(rows, keys)
            recolour(tbl.table, dimmed=stale)
            self.tabs.setTabVisible(i + 2, self.analysis_boxes[key].isChecked()
                                    or bool(res and key in res.metrics))
