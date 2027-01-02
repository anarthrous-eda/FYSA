"""The Impedance tab: every routed signal's impedance against its target,
its impedance along the path with a TDR, and a calculator.

The table lists each (signal net, layer, width) with Z0, effective Dk and
delay from the 2D field solver, the net's **target** (from its net class:
:mod:`fysa.targets`), the deviation from it, a status and the solver's
typical accuracy for that kind of section. Solving runs in a worker thread
(each distinct layer and width once, then cached). Tiles above the table
count the nets on and off target.

Picking a row draws **Along the path**: the impedance of each section from
the net's transmitter to its receiver (between two ends of the copper on a net
with no routed pin), with the TDR over it (:mod:`fysa.sim.tdr`). Moving the cursor over the plot marks that position
on the board (:attr:`ImpedanceTab.probe`).

The calculator solves one trace, or a pair, on any layer of the stackup, and
draws its field (:mod:`fysa.viewer.field_plot`): the solver's own potential on
its converged mesh, in odd or even mode for a pair, solved in the background.
Picking a row fills it in with that net's layer and width, and the routed gap
when the net is one leg of a pair.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from html import escape

from PySide6.QtCore import QItemSelectionModel, QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.board import Board
from fysa.impedance import (
    FAIL,
    PASS,
    UNCHECKED,
    ImpedanceRow,
    NetCheck,
    RowCheck,
    evaluate,
    impedance_rows,
    net_checks,
    pair_coupling,
    routed_pair_gap,
    zdiff_by_layer,
)
from fysa.impedance_sections import TraceStretch, trace_stretches
from fysa.side_copper import side_copper_on
from fysa.solver2d.board_xsec import pair_impedance, trace_impedance
from fysa.targets import Target
from fysa.viewer.board_colours import Groups, Legend, Tris, impedance_groups
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.fypa_copies.table_filter import TableColumnFilter
from fysa.viewer.item_colours import recolour, set_flagged, status_item
from fysa.viewer.kpi import KpiStrip, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.sort_item import SortItem

log = logging.getLogger(__name__)

COLUMNS = ["Net", "Layer", "Width (mm)", "Length (mm)", "Z0 (Ω)", "Eff. Dk",
           "Delay (ps)", "Kind", "Reference planes", "Target (Ω)", "Compared (Ω)",
           "Deviation (%)", "Status", "Accuracy", "Same layer (%)"]
#: The calculator's width before a net is picked (mm).
CALC_WIDTH = "0.1"
NUMERIC = (2, 3, 4, 5, 6, 10, 11, 14)
COL_TARGET, COL_COMPARED, COL_DEV, COL_STATUS, COL_ACCURACY, COL_BESIDE = 9, 10, 11, 12, 13, 14


class _Worker(QObject):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, board: Board, project) -> None:
        super().__init__()
        self.board = board
        self.project = project

    def run(self) -> None:
        try:
            rows = impedance_rows(self.board, progress=self.progress.emit,
                                  sides=side_copper_on(self.project))
            pairs = []
            try:
                from fysa.targets import net_targets
                targets = net_targets(self.board, self.project)
                diff = {r.net for r in rows if r.net in targets and targets[r.net].diff}
                if diff:
                    pairs = pair_coupling(self.board, diff)
            except Exception:  # noqa: BLE001 - the table still lists Z0
                log.exception("Pair impedances failed")
            stretches = []
            try:
                stretches = trace_stretches(self.board, rows, pairs)
            except Exception:  # noqa: BLE001 - only the board's colours need them
                log.exception("Dividing the traces failed")
            self.done.emit((rows, zdiff_by_layer(pairs), stretches))
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Impedance solve failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


def _num(text: str, value: float) -> QTableWidgetItem:
    it = SortItem(text)
    it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


def _txt(text: str) -> QTableWidgetItem:
    it = SortItem(text)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


def _beside_text(r: ImpedanceRow) -> str:
    """What ground copper beside a row's trace does to its Z0."""
    if r.beside_mm <= 0:
        return ""
    lo, hi = (f"{z:.1f}" for z in r.z_range)
    return (f"{100 * r.beside_mm / r.length_mm:.0f} % of this length has ground or supply copper "
            f"close beside it on its own layer. Without that copper it is {r.alone:.1f} Ω."
            + (f" Z0 is the mean: it runs from {lo} to {hi} Ω along the trace." if lo != hi else ""))


def _path_job(*, board, project, nets, progress):
    from fysa.sim.tdr import net_path_profile
    progress(f"Path of {' / '.join(nets)}…")
    return net_path_profile(board, project, nets)


class _PathOwner(QObject):
    """Receives the path run's signals for the tab (the tab's own
    ``_on_...`` slots belong to the impedance solve)."""

    def __init__(self, tab) -> None:
        super().__init__(tab)
        self.tab = tab

    def _on_progress(self, _msg: str) -> None:
        pass

    def _on_done(self, res) -> None:
        self.tab._show_profile(res)

    def _on_failed(self, msg: str) -> None:
        self.tab.profile = None
        self.tab.path_plot.clear("No path results.")
        self.tab.path_note.setText(plain(f"Path failed: {msg}"))

    def _on_finished(self) -> None:
        self.tab._path_finished()


def _field_job(*, stackup, layer_id, width, gap, mode, progress):
    from fysa.solver2d.board_xsec import trace_field
    progress("Solving the field…")
    return trace_field(stackup, layer_id, width, gap, mode)


class _FieldOwner(QObject):
    """Receives the calculator's field run's signals for the tab."""

    def __init__(self, tab) -> None:
        super().__init__(tab)
        self.tab = tab

    def _on_progress(self, _msg: str) -> None:
        pass

    def _on_done(self, res) -> None:
        self.tab._show_field(*res)

    def _on_failed(self, msg: str) -> None:
        self.tab.field_plot.clear(f"Field solve failed: {msg}")

    def _on_finished(self) -> None:
        self.tab._field_finished()


class ClassTargetsDialog(QDialog):
    """Target impedance and interface profile per net class."""

    def __init__(self, board, project, parent=None) -> None:
        super().__init__(parent)
        from fysa import profiles as prof
        from fysa.importers.netclasses import design_classes
        from fysa.targets import class_targets
        self.setWindowTitle("Class targets")
        self.resize(820, 460)
        self.project = project
        lay = QVBoxLayout(self)
        info = QLabel(
            "A net class's target impedance comes from the row here, else from its name "
            "(50Z, 90Z_Diff, DIFF100), else from an interface keyword in its name (an "
            "assumption). Type a target, or pick a profile to take the interface's "
            "impedance and, on the All pairs page, its rate and guide limits. Blank the "
            "target and set the profile to (from the name) to go back to the name.")
        info.setWordWrap(True)
        lay.addWidget(info)
        dc = design_classes(board)
        current = class_targets(board, project)
        user = {str(k).lower(): v for k, v in
                ((project.targets or {}).get("classes") or {}).items()}
        self.table = QTableWidget(len(dc.net_classes), 6)
        self.table.setHorizontalHeaderLabels(
            ["Class", "Nets", "Target (Ω)", "Differential", "Tolerance (%)", "Profile"])
        self.table.verticalHeader().setVisible(False)
        self._profiles = [("", "(from the name)")] + [
            (p.id, p.label) for p in prof.all_profiles().values()]
        self.rows: list[tuple[str, QLineEdit, QCheckBox, QLineEdit, QComboBox]] = []
        for i, (cls, members) in enumerate(sorted(dc.net_classes.items())):
            self.table.setItem(i, 0, _txt(cls))
            self.table.setItem(i, 1, _num(str(len(members)), len(members)))
            t = current.get(cls)
            u = user.get(cls.lower()) or {}
            z = QLineEdit("" if u.get("z_ohm") is None else f"{float(u['z_ohm']):g}")
            z.setPlaceholderText("-" if t is None else f"{t.z_ohm:g} ({t.source})")
            d = QCheckBox()
            d.setChecked(bool(u["diff"]) if u.get("diff") is not None
                         else (t.diff if t is not None else False))
            tol = QLineEdit("" if u.get("tol_pct") is None else f"{float(u['tol_pct']):g}")
            tol.setPlaceholderText("10" if t is None else f"{t.tol_pct:g}")
            combo = QComboBox()
            for k, (pid, label) in enumerate(self._profiles):
                combo.addItem(label, pid)
                p = prof.get(pid)
                if p is not None and (p.note or p.basis):
                    combo.setItemData(k, f"{p.describe()}. {p.note} {p.basis}".strip(),
                                      Qt.ItemDataRole.ToolTipRole)
            combo.setCurrentIndex(max(combo.findData(u.get("profile") or ""), 0))
            if t is not None and t.profile and not u.get("profile"):
                combo.setItemText(0, f"(from the name: {t.profile})")
            self.table.setCellWidget(i, 2, z)
            self.table.setCellWidget(i, 3, d)
            self.table.setCellWidget(i, 4, tol)
            self.table.setCellWidget(i, 5, combo)
            self.rows.append((cls, z, d, tol, combo))
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(2, 170)
        lay.addWidget(self.table, 1)
        if not dc.net_classes:
            lay.addWidget(QLabel("This design has no net classes. Add them in the design, or "
                                 "use the fallback target on the Impedance tab."))
        note = QLabel("Profile limits are guide values for a first look, not a standard's "
                      "compliance limits. Hover a profile to see which of its numbers were "
                      "checked against published sources (fysa/data/profiles.json; your own "
                      "in ~/.fysa/profiles.json).")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def apply(self) -> None:
        """Write the rows into the project's targets."""
        classes: dict[str, dict] = {}
        for cls, z, d, tol, combo in self.rows:
            entry: dict = {}
            try:
                if z.text().strip():
                    entry["z_ohm"] = float(z.text())
                if tol.text().strip():
                    entry["tol_pct"] = float(tol.text())
            except ValueError:
                continue
            pid = combo.currentData()
            if pid:
                entry["profile"] = pid
            if entry:
                entry["diff"] = d.isChecked()
                classes[cls] = entry
        self.project.targets = {**(self.project.targets or {}), "classes": classes}


def _result_table(groups: list[list[tuple[str, str]]]) -> str:
    """The calculator's result as HTML: a row for each property, with a gap
    between groups."""
    rows = []
    for k, group in enumerate(groups):
        for i, (name, value) in enumerate(group):
            top = 6 if k and not i else 0
            rows.append(f'<tr><td style="padding:{top}px 12px 0 0">{escape(name)}</td>'
                        f'<td style="padding:{top}px 0 0 0"><b>{escape(value)}</b></td></tr>')
    return f'<table cellspacing="0" cellpadding="0">{"".join(rows)}</table>'


class ImpedanceTab(QWidget):
    """Owned by the main window; ``set_board`` on every load."""

    #: A net picked in the table (to select it on the board).
    netPicked = Signal(str)
    #: The impedances were computed for the current setup.
    computed = Signal()
    #: The targets changed (the window saves the project).
    targetsChanged = Signal()
    #: A position along the profiled path under the plot cursor: x, y (mm)
    #: and the layer id (-1 on a via); (nan, nan, -1) when the cursor leaves.
    probe = Signal(float, float, int)

    def __init__(self, notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.board: Board | None = None
        self.project = None
        self.rows: list[ImpedanceRow] = []
        self.checks: list[RowCheck] = []
        self.nets: dict[str, NetCheck] = {}
        self.zdiff: dict[tuple[str, int], float] = {}
        self.stretches: list[TraceStretch] = []
        self.targets: dict[str, Target] = {}
        self._colours: tuple[Groups, Legend, str, Tris] | None = None
        self.stale = False
        self.profile = None                       # fysa.sim.tdr.PathProfile
        self._profile_for: tuple[str, ...] = ()
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self.notify = notify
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
        self.targets_btn = QPushButton("Class targets…")
        self.targets_btn.setToolTip("Target impedance and interface profile per net class "
                                    "(read from the class names by default)")
        self.targets_btn.clicked.connect(self.edit_class_targets)
        bar.addWidget(self.targets_btn)
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("Fallback target, e.g. 50")
        self.target_edit.setMaximumWidth(170)
        self.target_edit.setToolTip("Single-ended target (± 10 %) for every net whose class "
                                    "has none; saved with the project")
        self.target_edit.textChanged.connect(self._on_fallback)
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
        self.kpi = KpiStrip()
        lay.addWidget(self.kpi)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self._set_note()

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        self.views = QTabWidget()
        split.addWidget(self.views)
        split.setSizes([420, 300])
        lay.addWidget(split, 1)

        # --- along the path -----------------------------------------------------
        from fysa.viewer.plotting import PlotCanvas
        from fysa.viewer.sim_worker import BackgroundRun
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 0, 0, 0)
        self.path_plot = PlotCanvas()
        self.path_plot.clear("Pick a row to see its net's impedance along the path.")
        self.path_plot.probe.connect(self.probe_at)
        self.path_plot.probeLeft.connect(self._on_plot_leave)
        pl.addWidget(self.path_plot, 1)
        self.path_note = QLabel("")
        self.path_note.setWordWrap(True)
        self.path_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(self.path_note)
        self.views.addTab(pw, "Along the path")
        self.path_runner = BackgroundRun(_PathOwner(self))
        self._path_pending: tuple[str, ...] | None = None
        #: The net a link from elsewhere asked for: its rows are picked once
        #: the table has them.
        self._wanted: str | None = None

        g = QGroupBox("Cross-section calculator")
        f = QFormLayout(g)
        self.calc_layer = QComboBox()
        self.calc_width = QLineEdit(CALC_WIDTH)
        self.calc_gap = QLineEdit("")
        self.calc_gap.setPlaceholderText("blank: single trace")
        self.calc_mode = QComboBox()
        from fysa.solver2d.board_xsec import EVEN, ODD
        self.calc_mode.addItem("Odd mode (+1 V / −1 V)", ODD)
        self.calc_mode.addItem("Even mode (+1 V / +1 V)", EVEN)
        self.calc_mode.setToolTip("How the pair is driven in the field view")
        self.calc_mode.currentIndexChanged.connect(self._on_mode)
        self.calc_mode.setEnabled(False)
        btn = QPushButton("Solve")
        btn.clicked.connect(self.calculate)
        self.calc_out = QLabel("")
        self.calc_out.setWordWrap(True)
        self.calc_out.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        #: Which net the values came from, until they are edited.
        self.calc_from = QLabel("")
        self.calc_from.setWordWrap(True)
        self.calc_from.setVisible(False)
        self.calc_layer.activated.connect(self._calc_edited)
        self.calc_width.textEdited.connect(self._calc_edited)
        self.calc_gap.textEdited.connect(self._calc_edited)
        f.addRow(self.calc_from)
        f.addRow("Layer", self.calc_layer)
        f.addRow("Width (mm)", self.calc_width)
        f.addRow("Pair gap (mm)", self.calc_gap)
        f.addRow("Pair drive", self.calc_mode)
        f.addRow("", btn)
        f.addRow("Result", self.calc_out)
        # A short panel scrolls to the end of the result.
        side = QScrollArea()
        side.setFrameShape(QFrame.Shape.NoFrame)
        side.setWidgetResizable(True)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.setWidget(g)
        side.setFixedWidth(320)
        self.field_plot = PlotCanvas()
        self.field_plot.setToolTip(
            "The field solver's own solution for this cross-section. Colour: field "
            "strength |E| (log scale). Thin lines: equipotentials. Lines with arrows: "
            "field lines, from + to −. Dashed: dielectric interfaces.")
        self.field_plot.clear("Solve a cross-section to see its field.")
        cw = QWidget()
        cl = QHBoxLayout(cw)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(side)
        cl.addWidget(self.field_plot, 1)
        self.views.addTab(cw, "Calculator")
        self.field_runner = BackgroundRun(_FieldOwner(self))
        self._field_args: dict | None = None
        self._field_pending: dict | None = None

    # --- data ------------------------------------------------------------------

    def _set_note(self, extra: str = "") -> None:
        self.note.setText(
            plain("Reference planes are the adjacent copper layers, taken as solid, and for a "
            "single trace also ground copper close beside it (same layer); conductor "
            "loss is not in the impedance. A net's target comes from its net class "
            "(Class targets…), else the fallback. A differential target compares Zdiff of "
            "the coupled stretches (twice Z0 where the legs run apart). Accuracy is the "
            "solver's typical deviation for that kind of section." + extra))

    def set_board(self, board: Board, project=None) -> None:
        # The same board again is a stackup edit: the calculator keeps its inputs.
        kept = self.calc_layer.currentData() if board is self.board else None
        self.board = board
        if project is not None:
            self.project = project
        self.rows, self.checks, self.nets, self.zdiff = [], [], {}, {}
        self.stretches, self.targets, self._colours = [], {}, None
        self.profile, self._profile_for, self._wanted = None, (), None
        self.table.setRowCount(0)
        self.kpi.clear()
        self.path_plot.clear("Pick a row to see its net's impedance along the path.")
        self.path_note.setText("")
        self.calc_layer.clear()
        for c in board.stackup.copper:
            self.calc_layer.addItem(c.name, c.layer_id)
        if kept is not None:
            self.calc_layer.setCurrentIndex(max(self.calc_layer.findData(kept), 0))
        else:
            self._fill_calculator(None)
        self._clear_result()
        from fysa.targets import fallback_target
        fb = fallback_target(self.project)
        self.target_edit.blockSignals(True)
        self.target_edit.setText("" if fb is None else f"{fb[0]:g}")
        self.target_edit.blockSignals(False)

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def compute(self) -> None:
        if self.board is None or self._thread is not None:
            return
        self.compute_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        thread = QThread(self)
        worker = _Worker(self.board, self.project)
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
        self._set_note(f" Impedance solve failed: {msg}")

    def _on_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = self._worker = None
        self.compute_btn.setEnabled(True)
        self.progress.setVisible(False)

    def _path_finished(self) -> None:
        pending, self._path_pending = self._path_pending, None
        if pending is not None and pending != self._profile_for:
            self._start_path(pending)

    def _on_done(self, res) -> None:
        rows, self.zdiff, self.stretches = res
        self.rows = rows
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            name = _txt(r.net)
            name.setData(Qt.ItemDataRole.UserRole + 1, i)
            t.setItem(i, 0, name)
            t.setItem(i, 1, _txt(r.layer))
            t.setItem(i, 2, _num(f"{r.width_mm:.4g}", r.width_mm))
            t.setItem(i, 3, _num(f"{r.length_mm:.2f}", r.length_mm))
            z0 = _num(f"{r.z0:.1f}", r.z0)
            z0.setToolTip(plain(_beside_text(r)))
            t.setItem(i, 4, z0)
            t.setItem(i, 5, _num(f"{r.eps_eff:.3f}", r.eps_eff))
            t.setItem(i, 6, _num(f"{r.delay_ps:.1f}", r.delay_ps))
            t.setItem(i, 7, _txt(r.kind))
            t.setItem(i, 8, _txt(r.references))
            acc = _txt(r.accuracy)
            acc.setToolTip("How far this kind of cross-section typically is from its "
                           "reference (docs/validation.md). It covers the solve, not what "
                           "the model leaves out: solid reference planes, rectangular "
                           "traces, the stackup's Dk.")
            t.setItem(i, COL_ACCURACY, acc)
            # Empty: none beside it, or not counted.
            effect = 100 * (r.z0 / r.alone - 1)
            beside = _num(f"{effect:+.1f}".replace("-", "−"), effect) if r.beside_mm > 0 else _txt("")
            beside.setToolTip(plain(_beside_text(r)))
            t.setItem(i, COL_BESIDE, beside)
        t.setSortingEnabled(True)
        self._evaluate()
        t.resizeColumnsToContents()
        self._apply_filter()
        self.computed.emit()
        if self._wanted is not None:
            self._pick_rows(self._wanted)
        log.info("Impedance: %d rows from %d distinct cross-sections", len(rows),
                 len({(r.layer_id, r.width_mm) for r in rows}))

    # --- targets -----------------------------------------------------------------

    def _evaluate(self) -> None:
        """Judge the rows against the current targets and refresh the status
        cells and the tiles (no solve)."""
        if self.board is None or not self.rows:
            return

        from fysa.targets import net_targets
        try:
            targets = net_targets(self.board, self.project)
        except Exception:  # noqa: BLE001 - classes are optional
            log.exception("Targets failed")
            targets = {}
        self.targets, self._colours = targets, None
        self.checks = evaluate(self.rows, targets, self.zdiff)
        self.nets = net_checks(self.rows, self.checks)
        t = self.table
        sorting = t.isSortingEnabled()
        t.setSortingEnabled(False)
        for row in range(t.rowCount()):
            it = t.item(row, 0)
            if it is None:
                continue
            c = self.checks[it.data(Qt.ItemDataRole.UserRole + 1)]
            if c.target is None:
                cells = [_txt("-"), _txt("-"), _txt("-")]
            else:
                tgt = _txt(f"{c.target.z_ohm:g}{' diff' if c.is_diff else ''} "
                           f"± {c.target.tol_pct:g} %")
                tgt.setToolTip(plain(c.target.describe()))
                comp = _num(f"{c.z:.1f}" + ("" if c.coupled else " (uncoupled)"), c.z)
                if not c.coupled:
                    comp.setToolTip("No coupled stretch of the pair on this layer: twice Z0.")
                cells = [tgt, comp, _num(f"{c.dev_pct:+.1f}", c.dev_pct or 0.0)]
            for col, cell in zip((COL_TARGET, COL_COMPARED, COL_DEV), cells, strict=True):
                t.setItem(row, col, cell)
            t.setItem(row, COL_STATUS, status_item(c.status))
            z = t.item(row, 4)
            if z is not None:
                set_flagged(z, c.status == FAIL)
        t.setSortingEnabled(sorting)
        judged = [n for n in self.nets.values() if n.status != UNCHECKED]
        fails = [n for n in judged if n.status == FAIL]
        total = sum(n.length_mm for n in judged)
        within = sum(n.length_mm * n.within for n in judged)
        tiles = [(str(len(self.nets)), "routed nets", ""),
                 (str(len(judged)), "nets with a target", "")]
        if judged:
            tiles.append((f"{within / total:.0%}" if total > 0 else "-",
                          "of their length in tolerance",
                          "pass" if not fails else "warn"))
            on = len(judged) - len(fails)
            tiles.append((str(on), "nets on target", good_tone(on)))
            tiles.append((str(len(fails)), "nets off target", "fail" if fails else "pass"))
        else:
            tiles.append(("0", "judged: no targets set", "warn"))
        self.kpi.set_tiles(tiles)
        if self.stale:
            recolour(self.table, dimmed=True)

    def set_stale(self, stale: bool) -> None:
        """Grey the verdicts: they are from before a setup change."""
        self.stale = stale
        self.kpi.set_dimmed(stale)
        recolour(self.table, dimmed=stale)

    def apply_theme(self) -> None:
        self.set_stale(self.stale)

    def _mark_target(self) -> None:
        """Kept for callers of the old name: re-judge the rows."""
        self._evaluate()

    def _on_fallback(self) -> None:
        if self.project is None:
            self._evaluate()
            return
        text = self.target_edit.text().strip()
        t = dict(self.project.targets or {})
        try:
            z = float(text) if text else 0.0
        except ValueError:
            return
        if z > 0:
            t["fallback_ohm"] = z
        else:
            t.pop("fallback_ohm", None)
        self.project.targets = t
        self._evaluate()
        if self.profile is not None:
            self._show_profile(self.profile)
        self.targetsChanged.emit()

    def edit_class_targets(self) -> None:
        if self.board is None or self.project is None:
            return
        dlg = ClassTargetsDialog(self.board, self.project, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        dlg.apply()
        self.targetsChanged.emit()
        if self.profile is not None:
            self._show_profile(self.profile)
        if self.rows:
            # A class that became differential needs its pair impedances.
            self.compute()

    def net_status(self) -> dict[str, NetCheck]:
        """Per net: deviation and status."""
        return dict(self.nets)

    def board_colours(self) -> tuple[Groups, Legend, str, Tris] | None:
        """The board's impedance colours, or None with nothing computed.
        Kept until the results or the targets change."""
        if self._colours is None and self.rows:
            self._colours = impedance_groups(self.stretches, self.targets)
        return self._colours

    # --- table -------------------------------------------------------------------

    def _apply_filter(self) -> None:
        text = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            it = self.table.item(row, 0)
            show = it is not None and (not text or text in it.text().lower())
            self.table.setRowHidden(row, not (show and self.col_filter.accepts(row)))

    def _on_pick(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            self._wanted = None
            it = self.table.item(rows[0].row(), 0)
            if it is not None:
                self._fill_calculator(self.rows[it.data(Qt.ItemDataRole.UserRole + 1)])
                self.netPicked.emit(it.text())
                self.show_path(it.text())

    # --- along the path -------------------------------------------------------------

    def show_path(self, net: str) -> None:
        """Profile *net* (with its partner, when it is one leg of a pair
        with a differential target) in the background."""
        if self.board is None or net not in self.board.nets:
            return
        nets = self._pair_of(net) or (net,)
        if nets == self._profile_for:
            return
        if self.path_runner.busy:
            self._path_pending = nets
            return
        self._start_path(nets)

    def _pair_of(self, net: str) -> tuple[str, str] | None:
        """The declared pair *net* is a leg of (positive, negative)."""
        if self.board is None:
            return None
        try:
            from fysa.importers.netclasses import design_classes
            pair = next((p for p in design_classes(self.board).diff_pairs
                         if net in (p.positive, p.negative)), None)
        except Exception:  # noqa: BLE001 - classes are optional
            return None
        if pair is None or pair.positive not in self.board.nets \
                or pair.negative not in self.board.nets:
            return None
        return pair.positive, pair.negative

    def open_path(self, net: str) -> None:
        """*net*'s path in front and its rows picked, for a link from
        elsewhere. The table is worked out first when it is empty."""
        self.views.setCurrentIndex(0)
        self.show_path(net)
        self._wanted = net
        if self.rows:
            self._pick_rows(net)
        else:
            self.compute()

    def _pick_rows(self, net: str) -> None:
        """Select *net*'s rows and scroll to them, clearing the filters if
        they hide them. The board's selection stays as it is."""
        self._wanted = None
        t = self.table
        rows = [r for r in range(t.rowCount())
                if (it := t.item(r, 0)) is not None and it.text() == net]
        if any(t.isRowHidden(r) for r in rows):
            self.filter_edit.clear()
            self.col_filter.clear_all()
        t.blockSignals(True)
        t.clearSelection()
        model, sel = t.model(), t.selectionModel()
        for r in rows:
            sel.select(model.index(r, 0), QItemSelectionModel.SelectionFlag.Select
                       | QItemSelectionModel.SelectionFlag.Rows)
        t.blockSignals(False)
        if rows:
            self._fill_calculator(max((r for r in self.rows if r.net == net),
                                      key=lambda r: r.length_mm))
            t.scrollTo(model.index(rows[0], 0), QTableWidget.ScrollHint.PositionAtCenter)

    def _start_path(self, nets: tuple[str, ...]) -> None:
        self._profile_for = nets
        self.profile = None
        self.path_plot.clear("Computing path…")
        self.path_note.setText(plain(f"Working out the path of {' / '.join(nets)}…"))
        self.path_runner.start(_path_job, board=self.board, project=self.project,
                               nets=list(nets))

    def wait_path(self, timeout_s: float = 120.0) -> bool:
        return self.path_runner.wait(timeout_s)

    def _show_profile(self, p) -> None:
        import numpy as np

        from fysa.viewer.plot_data import Trace

        self.profile = p
        if p is None:
            self.path_plot.clear("No path to follow. That takes a trace between two pins, or a trace "
                                 "with no pins and an end to start from.")
            self.path_note.setText("")
            return
        if not p.sections:
            self.path_plot.clear("No routed path joins the net's two ends.")
            self.path_note.setText(plain(" ".join(p.notes)))
            return
        what = "Zdiff" if p.is_pair else "Z₀"
        sections = [s for s in p.sections if s.kind != "via"]
        vias = [s for s in p.sections if s.kind == "via"]
        markers = [((s.start_mm + s.end_mm) / 2, f"Via {i}") for i, s in enumerate(vias, 1)]
        traces = []
        if sections:
            traces.append(Trace(f"Section {what}", np.array([s.start_mm for s in sections]),
                                np.array([s.z for s in sections]),
                                ends=np.array([s.end_mm for s in sections]), emphasis=True))
        if p.tdr_z.size:
            sel = (p.tdr_d >= 0) & (p.tdr_d <= p.length_mm)
            traces.append(Trace(f"TDR · {p.rise_s * 1e12:g} ps", p.tdr_d[sel], p.tdr_z[sel], 1))
        target = self._target_of(p.nets[0])
        band = None
        if target is not None and target.diff == p.is_pair:
            band = (*target.window, f"{target.z_ohm:g} Ω ± {target.tol_pct:g}%")
        self.path_plot.set_traces(
            f"{p.name}    {p.tx} → {p.rx}", traces, x_label=f"Distance from {p.tx}",
            x_unit="mm", y_label=what, unit="Ω", route=p.sections, band=band, vertical=markers,
            landmarks=[(f"{label} · {x:.3g} mm", x) for x, label in markers],
            xlim=(0.0, max(p.length_mm, 1e-3)),
            metrics=[f"{p.length_mm:.2f} mm  ·  {p.delay_s * 1e12:.0f} ps", f"{len(vias)} vias"])

        zr, tr = p.z_range, p.tdr_range
        parts = [f"{p.length_mm:.1f} mm, {p.delay_s * 1e12:.0f} ps, "
                 f"{sum(1 for s in p.sections if s.kind == 'via')} via(s)."]
        if zr is not None:
            parts.append(f"{what} of the sections {zr[0]:.1f} to {zr[1]:.1f} Ω.")
        if p.pad_range is not None:
            parts.append("In the pads {:.1f} to {:.1f} Ω.".format(*p.pad_range))
        if tr is not None:
            parts.append(f"TDR {tr[0]:.1f} to {tr[1]:.1f} Ω (series loss lifts it along the "
                         "line, as on an instrument).")
        parts.append("Move the cursor over the plot to mark that position on the board.")
        if p.start_note:
            parts.insert(0, p.start_note)
        parts += [n for n in p.notes if n != p.start_note]
        self.path_note.setText(plain(" ".join(parts)))

    def _target_of(self, net: str):
        try:
            from fysa.targets import net_targets
            return net_targets(self.board, self.project).get(net)
        except Exception:  # noqa: BLE001
            return None

    def probe_at(self, d_mm: float) -> None:
        """Mark the position *d_mm* along the profiled path."""
        p = self.profile
        if p is None:
            return
        pt = p.point_at(d_mm)
        if pt is None:
            self.probe.emit(float("nan"), float("nan"), -1)
        else:
            self.probe.emit(pt[0], pt[1], -1 if pt[2] is None else int(pt[2]))

    def _on_plot_leave(self, _ev=None) -> None:
        self.probe.emit(float("nan"), float("nan"), -1)

    # --- calculator ---------------------------------------------------------------

    def _fill_calculator(self, row: ImpedanceRow | None) -> None:
        """Set the calculator to *row*'s cross-section, as a pair where the
        net runs beside its partner; None: back to its defaults."""
        self._clear_result()
        if row is None or self.board is None:
            self.calc_width.setText(CALC_WIDTH)
            self.calc_gap.setText("")
            self.calc_mode.setEnabled(False)
            self._calc_edited()
            return
        pair, gap, partner = self._pair_of(row.net), None, ""
        if pair is not None:
            partner = pair[1] if row.net == pair[0] else pair[0]
            try:
                gap = routed_pair_gap(self.board, row.net, partner, row.layer_id, row.width_mm)
            except Exception:  # noqa: BLE001 - the trace alone still fills in
                log.exception("Measuring the gap of %s failed", " / ".join(pair))
        self.calc_layer.setCurrentIndex(self.calc_layer.findData(row.layer_id))
        self.calc_width.setText(f"{row.width_mm:.4g}")
        self.calc_gap.setText("" if gap is None else f"{gap.gap_mm:.4g}")
        self.calc_mode.setEnabled(gap is not None)
        if pair is None:
            text = f"From {row.net}."
            if row.beside_mm > 0:
                text += (" The calculator leaves out the copper beside the trace on its own "
                         "layer, which the table counts.")
        elif gap is None:
            text = (f"From {row.net}. It does not run beside {partner} at this width on "
                    f"{row.layer}, so the gap is blank.")
        else:
            text = f"From {' / '.join(pair)}."
            lo, hi = f"{gap.min_mm:.3g}", f"{gap.max_mm:.3g}"
            if lo != hi:
                text += f" The gap is the most common one; it runs from {lo} to {hi} mm."
        self.calc_from.setText(plain(text))
        self.calc_from.setVisible(True)

    def _calc_edited(self, _value: object = None) -> None:
        """The values are no longer the picked net's."""
        self.calc_from.setText("")
        self.calc_from.setVisible(False)

    def _clear_result(self) -> None:
        self.calc_out.setText("")
        self._field_args = self._field_pending = None
        self.field_plot.clear("Solve a cross-section to see its field.")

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
        rows = [[("Type", z.kind),
                 ("Reference", " / ".join(z.refs)),
                 ("Z0", f"{z.z0:.2f} Ω"),
                 ("Z0 accuracy", f"±{z.accuracy_pct:g} % ({z.accuracy_level})"),
                 ("Eff. Dk", f"{z.eps_eff:.3f}"),
                 ("Delay", f"{z.delay_ps_per_mm:.3f} ps/mm")]]
        if gap is not None:
            q = pair_impedance(self.board.stackup, lid, w, gap)
            rows.append([("Zdiff", f"{q.zdiff:.2f} Ω"),
                         ("Zodd", f"{q.z_odd:.2f} Ω"),
                         ("Zeven", f"{q.z_even:.2f} Ω"),
                         ("kL", f"{q.k_l:.4f}"),
                         ("kC", f"{q.k_c:.4f}"),
                         ("NEXT coeff.", f"{q.next_coefficient:.4f}")])
        self.calc_out.setText(_result_table(rows))
        self.calc_mode.setEnabled(gap is not None)
        self._field_args = {"stackup": self.board.stackup, "layer_id": lid, "width": w,
                            "gap": gap}
        self._start_field()

    # --- field view ----------------------------------------------------------------

    def _on_mode(self) -> None:
        if self._field_args is not None and self._field_args["gap"] is not None:
            self._start_field()

    def _start_field(self) -> None:
        if self._field_args is None:
            return
        args = {**self._field_args, "mode": self.calc_mode.currentData()}
        if self.field_runner.busy:
            self._field_pending = args
            return
        self.field_plot.clear("Solving the field…")
        self.field_runner.start(_field_job, **args)

    def wait_field(self, timeout_s: float = 120.0) -> bool:
        return self.field_runner.wait(timeout_s)

    def _field_finished(self) -> None:
        if self._field_pending is not None:
            args, self._field_pending = self._field_pending, None
            self.field_plot.clear("Solving the field…")
            self.field_runner.start(_field_job, **args)

    def _show_field(self, ts, sol) -> None:
        if self._field_pending is not None or self._field_args is None:
            return                      # a newer solve is queued, or a new board
        layer = self.board.stackup.layer(self._field_args["layer_id"]).name \
            if self.board is not None and self._field_args else ""
        strips = ts.section.strips
        w = strips[0].x1 - strips[0].x0
        what = f"{layer}, {w:g} mm {ts.kind}"
        if len(strips) == 2:
            gap = strips[1].x0 - strips[0].x1
            drive = "odd mode" if sol.volts[1] < 0 else "even mode"
            what += f" pair, {gap:g} mm gap, {drive}"
        else:
            what += ", 1 V"
        self.field_plot.set_field(f"Field · {what}", ts, sol,
                                  metrics=[f"Width {w:g} mm", f"Reference {ts.refs[-1]}"])



__all__ = ["ImpedanceTab", "ClassTargetsDialog", "COLUMNS", "NUMERIC", "PASS", "FAIL"]
