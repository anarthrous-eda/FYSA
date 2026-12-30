"""The simulation result tabs: Noise (Phases 2 and 3) and Signal Integrity (Phase 4), and
what they share with the Interfaces tab's pages.

Each tab runs its analysis in the background (:mod:`fysa.viewer.sim_worker`)
with the project's simulation settings and models (set on the Simulation
tab), lists the results worst first in tables with FYPA's column filters
and CSV export, and plots the selected row. A strip of summary tiles
(:mod:`fysa.viewer.kpi`) above each table counts what passed and what was
flagged.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.sim.eye_mask import MaskChoice
from fysa.sim.fmt import eng
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.fypa_copies.table_filter import TableColumnFilter
from fysa.viewer.item_colours import recolour, set_flagged
from fysa.viewer.kpi import KpiStrip, bad_tone, good_tone
from fysa.viewer.mask_bar import MaskBar
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_worker import BackgroundRun

log = logging.getLogger(__name__)


def _num(v: float) -> str:
    """Three significant figures, never in exponent form: 67200 µV reads as
    67,200, not 6.72e+04."""
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.3g}"


def _item(text: str, value: float | None = None, flag: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if value is not None:
        it.setData(Qt.ItemDataRole.UserRole, float(value))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if flag:
        set_flagged(it, True)
    return it


class _Table:
    """A sortable read-only table with FYPA's column filter and CSV export."""

    def __init__(self, columns: list[str], numeric: tuple[int, ...], name: str, tab) -> None:
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(True)
        self.filter = TableColumnFilter(self.table, numeric_cols=numeric)
        self.filter.changed.connect(self.apply_filter)
        self.export = TableCsvExport(self.table, name=name, numeric_cols=numeric,
                                     file_stem=tab.file_stem, start_dir=tab.start_dir,
                                     notify=tab.notify)

    def bar(self, title: str) -> QHBoxLayout:
        hb = QHBoxLayout()
        lab = QLabel(f"<b>{title}</b>")
        hb.addWidget(lab)
        hb.addStretch(1)
        hb.addWidget(self.filter.make_clear_button())
        hb.addWidget(self.export.make_button())
        return hb

    def apply_filter(self) -> None:
        for r in range(self.table.rowCount()):
            self.table.setRowHidden(r, not self.filter.accepts(r))

    def fill(self, rows: list[list[QTableWidgetItem]], keys: list[str]) -> None:
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for i, (cells, key) in enumerate(zip(rows, keys, strict=True)):
            cells[0].setData(Qt.ItemDataRole.UserRole + 1, key)
            for j, c in enumerate(cells):
                t.setItem(i, j, c)
        # Keep the analysis's order (worst first) until a header is clicked.
        t.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        t.setSortingEnabled(True)
        t.resizeColumnsToContents()
        self.apply_filter()

    def selected_keys(self) -> list[str]:
        """The keys of the selected rows that the filter shows."""
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        items = [self.table.item(r, 0) for r in rows if not self.table.isRowHidden(r)]
        return [it.data(Qt.ItemDataRole.UserRole + 1) for it in items if it is not None]

    def selected_key(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        it = self.table.item(rows[0].row(), 0)
        return None if it is None else it.data(Qt.ItemDataRole.UserRole + 1)

    def select_keys(self, keys: list[str]) -> None:
        flags = (QItemSelectionModel.SelectionFlag.Select
                 | QItemSelectionModel.SelectionFlag.Rows)
        self.table.clearSelection()
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole + 1) in keys:
                self.table.selectionModel().select(self.table.model().index(r, 0), flags)


class _SimTab(QWidget):
    """Run button, status line and background run, shared by the tabs."""

    computed = Signal()
    #: Another eye mask (a fysa.sim.eye_mask.MaskChoice), for the project.
    maskChanged = Signal(object)

    def __init__(self, window, notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], run_label: str, parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self.notify = notify
        self.file_stem = file_stem
        self.start_dir = start_dir
        self.runner = BackgroundRun(self)
        self.result = None
        self.stale = False
        lay = QVBoxLayout(self)
        self.top = QHBoxLayout()
        self.run_btn = QPushButton(run_label)
        self.run_btn.clicked.connect(self.run)
        self.top.addWidget(self.run_btn)
        self.status = QLabel("Not run yet.")
        self.status.setWordWrap(True)
        self.top.addWidget(self.status, 1)
        lay.addLayout(self.top)
        self.kpi = KpiStrip()
        lay.addWidget(self.kpi)
        self.body = QVBoxLayout()
        lay.addLayout(self.body, 1)

    def settings(self) -> SimSettings:
        p = self.main.project
        return SimSettings.from_dict(p.sim_settings if p else None)

    def _eye_pane(self, plot: PlotCanvas) -> QWidget:
        """An eye's *plot* with the eye mask's controls above it."""
        pane = QWidget()
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(0, 0, 0, 0)
        self.mask_bar = MaskBar()
        self.mask_bar.changed.connect(self.maskChanged)
        lay.addWidget(self.mask_bar)
        lay.addWidget(plot, 1)
        return pane

    def _with_mask(self, s: SimSettings) -> SimSettings:
        """A run's settings with the project's mask as it is now."""
        return replace(s, **vars(MaskChoice.from_dict(vars(self.settings()))))

    def refresh_mask(self) -> None:
        """Hold the eyes of the last run to the project's mask as it is now."""

    def models(self) -> ModelSet:
        p = self.main.project
        return ModelSet.from_dict(p.models if p else None)

    def ready(self) -> bool:
        return self.main.board is not None and self.main.project is not None \
            and not self.runner.busy

    def wait(self, timeout_s: float = 900.0) -> bool:
        return self.runner.wait(timeout_s)

    def clear(self) -> None:
        self.result = None
        self.status.setText("Not run yet.")
        self.kpi.clear()
        for plot in self.findChildren(PlotCanvas):
            plot.clear()
        bar = getattr(self, "mask_bar", None)
        if bar is not None:
            bar.show_result(None)

    def set_stale(self, stale: bool) -> None:
        """Grey the verdicts: they are from before a setup change."""
        self.stale = stale
        self.kpi.set_dimmed(stale)
        for table in self.findChildren(QTableWidget):
            recolour(table, dimmed=stale)

    def apply_theme(self) -> None:
        self.set_stale(self.stale)
        bar = getattr(self, "mask_bar", None)
        if bar is not None:
            bar.apply_theme()
        self._restyle_detail()

    def _restyle_detail(self) -> None:
        """Redo what a tab writes in the theme's colours besides its tables."""

    def statuses(self) -> dict[str, str]:
        """Net -> PASS / WARN / FAIL from this tab's last run (for colouring
        the board); empty before a run."""
        return {}

    def _on_progress(self, msg: str) -> None:
        self.status.setText(plain(msg))

    def _on_failed(self, msg: str) -> None:
        self.status.setText(plain(f"Failed: {msg}"))

    def _on_finished(self) -> None:
        self.run_btn.setEnabled(True)

    def _start(self, fn, **kwargs) -> None:
        self.run_btn.setEnabled(False)
        self.runner.start(fn, **kwargs)

    def run(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def _on_done(self, res) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


# --- Noise (Phases 2 and 3) -----------------------------------------------------------

def _noise_job(*, board, project, copper, xnets, settings, models, whatif, victim,
               base, progress):
    from fysa.scan import run_phase1
    from fysa.sim.crosstalk import run_noise, simulate_victim
    from fysa.sim.supply import run_supply
    if victim is not None and base is not None:
        p1 = base[0]
        pairs = [p for p in p1.coupling.pairs if p.victim == victim]
        progress(f"What-if on {victim}…")
        return ("whatif", simulate_victim(board, project, xnets, victim, pairs,
                                          settings=settings, models=models, whatif=whatif))
    p1 = run_phase1(board, project, copper=copper, progress=progress)
    noise = run_noise(board, project, xnets, p1.coupling, settings=settings, models=models,
                      progress=progress)
    sup = run_supply(board, project, xnets, p1.coupling, noise, settings=settings,
                     models=models, returns=p1.returns, copper=copper, progress=progress)
    return ("all", (p1, noise, sup))


NOISE_COLUMNS = ["Victim", "Source", "Receiver", "Band (kHz)", "Crosstalk peak (µV)",
                 "Supply peak (µV)", "Total peak (µV)", "In-band (µV rms)",
                 "Rectified (µV)", "Worst aggressor"]
NOISE_NUMERIC = (3, 4, 5, 6, 7, 8)
BUDGET_COLUMNS = ["Path", "From", "Peak at receiver (µV)", "In-band (µV rms)", "Detail"]


class NoiseTab(_SimTab):
    #: (aggressor, victim) to show on the board.
    pairPicked = Signal(str, str)

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Simulate noise", parent)
        self.top.addWidget(QLabel("What-if on the selected victim:"))
        self.w_spacing = QLineEdit()
        self.w_spacing.setPlaceholderText("gap ×")
        self.w_spacing.setMaximumWidth(60)
        self.w_spacing.setToolTip("Scale every coupled gap by this factor")
        self.w_guard = QCheckBox("guard")
        self.w_guard.setToolTip("A grounded guard trace in every same-layer gap")
        self.w_series = QLineEdit()
        self.w_series.setPlaceholderText("series Ω")
        self.w_series.setMaximumWidth(70)
        self.w_series.setToolTip("A series resistor at every aggressor driver")
        self.w_edge = QLineEdit()
        self.w_edge.setPlaceholderText("edge ns")
        self.w_edge.setMaximumWidth(60)
        self.w_edge.setToolTip("Aggressor edge time")
        self.w_btn = QPushButton("Run what-if")
        self.w_btn.clicked.connect(self.run_whatif)
        for x in (self.w_spacing, self.w_guard, self.w_series, self.w_edge, self.w_btn):
            self.top.addWidget(x)
        split = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.victims = _Table(NOISE_COLUMNS, NOISE_NUMERIC, "Noise", self)
        tl.addLayout(self.victims.bar("Victims, worst first"))
        tl.addWidget(self.victims.table)
        self.victims.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(top)
        self.views = QTabWidget()
        self.wave_plot = PlotCanvas()
        self.spec_plot = PlotCanvas()
        self.budget = _Table(BUDGET_COLUMNS, (2, 3), "Noise budget", self)
        bw = QWidget()
        bl = QVBoxLayout(bw)
        bl.addLayout(self.budget.bar("Noise budget at the receiver"))
        bl.addWidget(self.budget.table)
        self.budget_note = QLabel("")
        self.budget_note.setWordWrap(True)
        bl.addWidget(self.budget_note)
        self.pins = QTableWidget(0, 2)
        self.pins.setHorizontalHeaderLabels(["Pin", "Model"])
        self.pins.verticalHeader().setVisible(False)
        self.whatif_plot = PlotCanvas()
        self.views.addTab(self.wave_plot, "Waveform")
        self.views.addTab(self.spec_plot, "Spectrum")
        self.views.addTab(bw, "Budget")
        self.views.addTab(self.pins, "Terminations")
        self.views.addTab(self.whatif_plot, "What-if")
        split.addWidget(self.views)
        split.setSizes([300, 400])
        self.body.addWidget(split)
        self.whatif_result = None

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._start(_noise_job, board=w.board, project=w.project, copper=w.copper,
                    xnets=w.xnets, settings=self.settings(), models=self.models(),
                    whatif=None, victim=None, base=None)

    def _whatif(self):
        from fysa.sim.crosstalk import NoiseWhatIf

        def num(e: QLineEdit) -> float | None:
            try:
                return float(e.text())
            except ValueError:
                return None
        sp, sr, ed = num(self.w_spacing), num(self.w_series), num(self.w_edge)
        label = ", ".join(x for x in (
            f"gap ×{sp:g}" if sp else "", "guard" if self.w_guard.isChecked() else "",
            f"{sr:g} Ω series" if sr else "", f"{ed:g} ns edges" if ed else "") if x)
        return NoiseWhatIf(label or "base", spacing_scale=sp or 1.0,
                           guard=self.w_guard.isChecked(), series_r_ohm=sr or 0.0,
                           rise_s=ed * 1e-9 if ed else None)

    def run_whatif(self) -> None:
        key = self.victims.selected_key()
        w = self.main
        if key is None or self.result is None or not self.ready():
            self.notify("Run the noise simulation and pick a victim first.")
            return
        self._start(_noise_job, board=w.board, project=w.project, copper=w.copper,
                    xnets=w.xnets, settings=self.settings(), models=self.models(),
                    whatif=self._whatif(), victim=key, base=self.result)

    def _on_done(self, res) -> None:
        kind, data = res
        if kind == "whatif":
            self.whatif_result = data
            self._plot_whatif()
            self.views.setCurrentWidget(self.whatif_plot)
            self.status.setText(plain(f"What-if ({data.whatif}) on {data.victim}: peak at the "
                                f"receiver {eng(data.peak_rx_v, 'V')}, on the victim "
                                f"{eng(data.peak_victim_v, 'V')}."))
            return
        self.result = data
        self.whatif_result = None
        self.whatif_plot.clear("Run a what-if to compare receiver waveforms.")
        p1, noise, sup = data
        if not noise.victims:
            self.wave_plot.clear("No victims in this run.")
            self.spec_plot.clear("No victims in this run.")
        # The noise run made a fresh Phase 1 scan: the Coupling tab shows it too.
        self.main.coupling_tab._on_done(p1)
        budgets = {b.victim: b for b in sup.budgets}
        rows, keys = [], []
        for v in noise.victims:
            b = budgets.get(v.victim)
            paths = b.by_path() if b else {}
            total = b.peak_v if b else v.peak_rx_v
            inband = b.inband_rms_v if b else v.inband_rms_v
            worst = v.aggressors[0].aggressor if v.aggressors else ""
            rows.append([
                _item(v.victim, flag=v.flagged), _item(v.source_pin or "-"),
                _item(v.receiver_pin or "-"), _item(_num(v.band_hz / 1e3), v.band_hz / 1e3),
                _item(_num(v.peak_rx_v * 1e6), v.peak_rx_v * 1e6),
                _item(_num(paths.get("supply", 0.0) * 1e6), paths.get("supply", 0.0) * 1e6),
                _item(_num(total * 1e6), total * 1e6),
                _item(_num(inband * 1e6), inband * 1e6),
                _item(_num(v.rectified_v * 1e6), v.rectified_v * 1e6), _item(worst)])
            keys.append(v.victim)
        self.victims.fill(rows, keys)
        self.victims.table.sortItems(6, Qt.SortOrder.DescendingOrder)
        self.victims.table.selectRow(0)
        s = noise.settings
        self.status.setText(
            plain(f"{len(noise.victims)} victims (aggressors {p1.coupling.aggressors_from}, victims "
            f"{p1.coupling.victims_from}); {s.clock_hz / 1e6:g} MHz, {s.rise_s * 1e9:g} ns "
            f"edges, {s.pattern} activity"
            + (f", except {own}. " if (own := noise.own_stimuli()) else ". ")
            + (f"{len(noise.skipped)} skipped. " if noise.skipped else "")
            + " ".join(sup.notes)))
        if self.victims.table.rowCount():
            self.victims.table.selectRow(0)
        over = [v for v in noise.victims
                if (budgets[v.victim].peak_v if v.victim in budgets else v.peak_rx_v)
                > s.noise_limit_v or v.flagged]
        worst = max(((budgets[v.victim].peak_v if v.victim in budgets else v.peak_rx_v)
                     for v in noise.victims), default=0.0)
        self.kpi.set_tiles([
            (str(len(noise.victims)), "victims simulated", ""),
            (str(len(noise.victims) - len(over)), "within the noise limit",
             good_tone(len(noise.victims) - len(over))),
            (str(len(over)), f"over {eng(s.noise_limit_v, 'V')} peak",
             bad_tone(len(over), len(noise.victims))),
            (eng(worst, "V"), "worst total peak", "warn" if over else "")])
        self.computed.emit()

    def statuses(self) -> dict[str, str]:
        if self.result is None:
            return {}
        _p1, noise, sup = self.result
        budgets = {b.victim: b for b in sup.budgets}
        lim = noise.settings.noise_limit_v
        out = {}
        for v in noise.victims:
            total = budgets[v.victim].peak_v if v.victim in budgets else v.peak_rx_v
            out[v.victim] = "WARN" if total > lim or v.flagged else "PASS"
        return out

    def _find(self, victim: str):
        if self.result is None:
            return None, None
        _p1, noise, sup = self.result
        v = next((x for x in noise.victims if x.victim == victim), None)
        b = next((x for x in sup.budgets if x.victim == victim), None)
        return v, b

    def _on_pick(self) -> None:
        key = self.victims.selected_key()
        if key is None:
            return
        v, b = self._find(key)
        if v is None:
            return
        if v.aggressors:
            self.pairPicked.emit(v.aggressors[0].aggressor, v.victim)
        ns = v.t * 1e9
        self.wave_plot.set_traces(
            f"{v.victim} · Aligned edges", [
                Trace("Worst victim pin", ns, v.v_victim * 1e3),
                Trace(f"Receiver {v.receiver_pin or ''}", ns, v.v_rx * 1e3, 1)],
            y_label="Crosstalk", unit="mV", split=True, separate_scales=True,
            metrics=[f"Victim peak {eng(v.peak_victim_v, 'V')}",
                     f"Receiver peak {eng(v.peak_rx_v, 'V')}"])
        self.spec_plot.set_traces(
            f"{v.victim} · " + ("Spectral lines" if any(
                a.stimulus for a in v.aggressors) else "Clock harmonics"), [
                Trace(f"Receiver {v.receiver_pin or ''}", v.spec_f[1:] / 1e6,
                      2 * v.spec_v[1:] * 1e6, 1)],
            x_label="Frequency", x_unit="MHz", y_label="Amplitude", unit="µV",
            spectrum=True, metrics=["Log amplitude · DC excluded"])
        rows, keys = [], []
        if b is not None:
            for i, ln in enumerate(b.lines):
                detail = ln.detail + (" (estimate)" if ln.estimate else "") + (
                    " (warning; not in the total)" if not ln.in_total else "")
                rows.append([_item(ln.path), _item(ln.source),
                             _item(_num(ln.peak_v * 1e6), ln.peak_v * 1e6),
                             _item(_num(ln.inband_rms_v * 1e6), ln.inband_rms_v * 1e6),
                             _item(detail)])
                keys.append(str(i))
            self.budget_note.setText(
                plain(f"Total at the receiver: {eng(b.peak_v, 'V')} peak (paths added, edges "
                f"aligned), {eng(b.inband_rms_v, 'V')} rms in band (to "
                f"{eng(v.band_hz, 'Hz')}, {v.band_from}). Rectified-offset estimate "
                f"{eng(v.rectified_v, 'V')}. " + " ".join(b.notes + v.notes[:3])))
        self.budget.fill(rows, keys)
        self.pins.setRowCount(len(v.pins))
        for i, (pin, desc) in enumerate(v.pins):
            self.pins.setItem(i, 0, _item(pin))
            self.pins.setItem(i, 1, _item(desc))
        self.pins.resizeColumnsToContents()

    def _plot_whatif(self) -> None:
        r = self.whatif_result
        if r is None:
            return
        base, _b = self._find(r.victim)
        traces = []
        if base is not None and base.t.size:
            traces.append(Trace("Base", base.t * 1e9, base.v_rx * 1e3, 1))
        if r.t.size:
            traces.append(Trace(r.whatif or "What-if", r.t * 1e9, r.v_rx * 1e3, 0, "--"))
        self.whatif_plot.set_traces(f"{r.victim} · Receiver {r.receiver_pin or ''}", traces,
                                    y_label="Crosstalk", unit="mV")


# --- Signal Integrity (Phase 4) -------------------------------------------------------------

def _si_job(*, board, project, xnets, settings, models, names, progress):
    from fysa.sim.si import run_si
    return run_si(board, project, xnets, names, settings=settings, models=models,
                  progress=progress)


def _accurate_job(*, board, project, xnets, settings, models, base, nets, corner, progress):
    from fysa.sim.si_accurate import run_accurate_nets
    return base, run_accurate_nets(board, project, xnets, nets, settings=settings,
                                   models=models, corner=corner, progress=progress)


SI_COLUMNS = ["Net", "Driver", "Receiver", "Z0 (Ω)", "Length (mm)", "Delay (ps)", "Overshoot (%)",
              "Monotonic", "Accurate overshoot (%)", "Accurate monotonic", "Series R (Ω)",
              "Overshoot with R (%)", "Eye height (V)", "Accurate eye height (V)",
              "Eye mask margin (%)"]
SI_NUMERIC = (3, 4, 5, 6, 8, 10, 11, 12, 13, 14)
BUS_COLUMNS = ["Bus", "Nets", "Skew (ps)", "Round-trip margin (ns)", "Detail"]
STUB_COLUMNS = ["Net", "X (mm)", "Y (mm)", "Stub (mm)", "Resonance (GHz)", "Back-drilled"]


class SITab(_SimTab):
    netPicked = Signal(str)

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Check signal integrity",
                         parent)
        self.top.addWidget(QLabel("Nets:"))
        self.patterns = QLineEdit()
        self.patterns.setPlaceholderText("blank: the aggressors; or patterns, e.g. SCLK*, CS?")
        self.patterns.setMinimumWidth(260)
        self.top.addWidget(self.patterns)
        split = QSplitter(Qt.Orientation.Vertical)
        self.nets = _Table(SI_COLUMNS, SI_NUMERIC, "SI nets", self)
        self.buses = _Table(BUS_COLUMNS, (2, 3), "SI buses", self)
        self.stubs = _Table(STUB_COLUMNS, (1, 2, 3, 4), "Via stubs", self)
        tables = QTabWidget()
        for tbl, title in ((self.nets, "Nets, worst first"), (self.buses, "Bus timing"),
                           (self.stubs, "Via stubs")):
            w = QWidget()
            wl = QVBoxLayout(w)
            wl.addLayout(tbl.bar(title))
            wl.addWidget(tbl.table)
            tables.addTab(w, title.split(",")[0])
            if tbl is self.nets:
                wl.addLayout(self._accurate_bar())
        self.nets.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.nets.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(tables)
        plots = QSplitter(Qt.Orientation.Horizontal)
        self.wave_plot = PlotCanvas()
        self.eye_plot = PlotCanvas()
        plots.addWidget(self.wave_plot)
        plots.addWidget(self._eye_pane(self.eye_plot))
        graphs = QWidget()
        gl = QVBoxLayout(graphs)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.addLayout(self._graph_bar())
        gl.addWidget(plots, 1)
        split.addWidget(graphs)
        split.setSizes([300, 400])
        self.body.addWidget(split)
        self._drawn_net: str | None = None

    def _graph_bar(self) -> QHBoxLayout:
        """What the two graphs show of the net selected."""
        hb = QHBoxLayout()
        self.receiver = QComboBox()
        self.receiver.setAccessibleName("Receiver")
        self.receiver.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.receiver.setMinimumWidth(170)
        self.receiver.setEnabled(False)
        self.receiver.setToolTip(plain(
            "The receiver both graphs show. With All, the waveforms are every receiver's and "
            "the eye is at the one with the smallest eye height."))
        self.receiver.currentIndexChanged.connect(self._draw)
        self.edge = QComboBox()
        self.edge.setAccessibleName("Edge")
        for name, key in (("Rising", "rising"), ("Falling", "falling"), ("Both", "both")):
            self.edge.addItem(name, key)
        self.edge.setToolTip("The edge on the waveform graph. An eye always has both.")
        self.edge.currentIndexChanged.connect(self._draw)
        for label, box in (("Receiver:", self.receiver), ("Edge:", self.edge)):
            hb.addWidget(QLabel(label))
            hb.addWidget(box)
        hb.addStretch(1)
        return hb

    def _accurate_bar(self) -> QHBoxLayout:
        from fysa.sim.si_accurate import CORNER_NAMES
        hb = QHBoxLayout()
        self.accurate_btn = QPushButton("Run Accurate")
        self.accurate_btn.setToolTip(
            "Run these nets again with their full IBIS tables, as SI Lab's Accurate engine "
            "does. The linear result stays beside it; the Accurate one decides the verdict.")
        self.accurate_btn.clicked.connect(self.run_accurate)
        self.accurate_btn.setEnabled(False)
        self.accurate_nets = QComboBox()
        self.accurate_nets.addItem("Selected nets", "selected")
        self.accurate_nets.addItem("Flagged nets", "flagged")
        self.accurate_corner = QComboBox()
        for key, name in CORNER_NAMES.items():
            self.accurate_corner.addItem(name.capitalize(), key)
        hb.addWidget(QLabel("Full IBIS tables:"))
        hb.addWidget(self.accurate_nets)
        hb.addWidget(QLabel("IBIS corner:"))
        hb.addWidget(self.accurate_corner)
        hb.addWidget(self.accurate_btn)
        hb.addStretch(1)
        return hb

    def _refresh_accurate(self) -> None:
        self.accurate_btn.setEnabled(not self.runner.busy and not self.stale
                                     and self.result is not None and bool(self.result.nets))

    def _start(self, fn, **kwargs) -> None:
        super()._start(fn, **kwargs)
        self._refresh_accurate()

    def _on_finished(self) -> None:
        super()._on_finished()
        self._refresh_accurate()

    def clear(self) -> None:
        super().clear()
        self._drawn_net = None
        self.receiver.blockSignals(True)
        self.receiver.clear()
        self.receiver.setEnabled(False)
        self.receiver.blockSignals(False)
        self._refresh_accurate()

    def set_stale(self, stale: bool) -> None:
        super().set_stale(stale)
        self._refresh_accurate()

    def run_accurate(self) -> None:
        """The chosen nets of the last run, again with their full IBIS tables."""
        w = self.main
        if not self.ready() or w.xnets is None or self.result is None or self.stale:
            w.statusBar().warn("Accurate didn't run: run Check signal integrity first.")
            return
        if self.accurate_nets.currentData() == "flagged":
            nets = [r for r in self.result.nets if r.flagged]
            none = "Accurate didn't run: no net is flagged."
        else:
            keys = self.nets.selected_keys()
            nets = [r for r in self.result.nets if r.net in keys]
            none = "Accurate didn't run: select one or more nets in the table first."
        if not nets:
            w.statusBar().warn(none)
            return
        self._start(_accurate_job, board=w.board, project=w.project, xnets=w.xnets,
                    settings=self.settings(), models=self.models(), base=self.result,
                    nets=nets, corner=self.accurate_corner.currentData())

    def _on_accurate(self, base, run) -> None:
        from fysa.sim.si import judge_masks
        if base is not self.result or self.stale:
            if self.result is not None:
                self.status.setText(self._summary(self.result))
            self.main.statusBar().warn("Accurate results dropped: the setup changed during "
                                       "the run. Run it again.")
            return
        ran = [r for r in self.result.nets if r.net in run.nets]
        for r in ran:
            r.accurate = run.nets[r.net]
        judge_masks(ran, self.result.settings)
        keys = self.nets.selected_keys()
        self._show_result()
        self.nets.select_keys(keys)
        if ran:
            self.notify(f"Accurate finished on {len(ran)} net{'' if len(ran) == 1 else 's'}.")
        if run.skipped:
            self.main.statusBar().warn(_not_run_text(run.skipped))
        self.computed.emit()

    def run(self) -> None:
        w = self.main
        if not self.ready() or w.xnets is None:
            return
        from fysa.coupling import choose_signals
        from fysa.signals import match_nets
        pats = [p.strip() for p in self.patterns.text().split(",") if p.strip()]
        if pats:
            names = list(dict.fromkeys(w.xnets.of(n).name
                                       for n in match_nets(w.board.nets, pats)))
        else:
            names, *_ = choose_signals(w.board, w.project, w.xnets)
        self._start(_si_job, board=w.board, project=w.project, xnets=w.xnets,
                    settings=self.settings(), models=self.models(), names=names)

    def _on_done(self, res) -> None:
        if isinstance(res, tuple):
            self._on_accurate(*res)
            return
        self.result = res
        if res.settings != self._with_mask(res.settings):       # changed while it ran
            self.refresh_mask()
        else:
            self._show_result()
        if self.nets.table.rowCount():
            self.nets.table.selectRow(0)
        self.computed.emit()

    def refresh_mask(self) -> None:
        res = self.result
        if res is None:
            return
        from fysa.sim.si import judge_masks
        res.settings = self._with_mask(res.settings)
        judge_masks(res.nets, res.settings)
        keys = self.nets.selected_keys()
        self._show_result()
        self.nets.select_keys(keys)

    def _show_result(self) -> None:
        """The tables, status line and tiles of the result held."""
        res = self.result
        if res is None:
            return
        rows, keys = [], []
        if not res.nets:
            self.wave_plot.clear("No nets in this run.")
            self.eye_plot.clear("No nets in this run.")
        for r in res.nets:
            mono = all(q.monotonic for q in r.receivers)
            acc_over, acc_mono, acc_eye = _accurate_items(r.accurate)
            rows.append([
                _item(r.net, flag=r.needs_attention),
                _tipped(_item(r.driver), "Inferred from the board. Set it on Simulation > "
                        "Drivers and receivers if it is wrong." if r.driver_inferred else ""),
                _tipped(_item(_receivers_text(r)), "\n".join(q.pin for q in r.receivers)),
                _item(f"{r.z0:.1f}", r.z0),
                _item(f"{r.length_mm:.1f}", r.length_mm),
                _item(f"{r.delay_s * 1e12:.0f}", r.delay_s * 1e12),
                _item(f"{r.worst_overshoot * 100:.1f}", r.worst_overshoot * 100),
                _item("yes" if mono else "NO", flag=not mono),
                acc_over, acc_mono,
                _item(f"{r.suggested_r:g}" if r.suggested_r else "-", r.suggested_r or 0.0),
                _item("-" if r.overshoot_terminated is None
                      else f"{r.overshoot_terminated * 100:.1f}",
                      (r.overshoot_terminated or 0.0) * 100),
                _tipped(_item("-" if r.eye is None else f"{r.eye.height_v:.3g}",
                              r.eye.height_v if r.eye else 0.0), _at(r)),
                acc_eye, _mask_item(r if r.accurate is None else r.accurate)])
            keys.append(r.net)
        self.nets.fill(rows, keys)
        rows, keys = [], []
        for b in res.buses:
            m = b.round_trip_margin_s
            rows.append([_item(b.name, flag=b.flagged), _item(", ".join(b.nets)),
                         _item(f"{b.skew_s * 1e12:.0f}", b.skew_s * 1e12),
                         _item("-" if m is None else f"{m * 1e9:.2f}", 0.0 if m is None
                               else m * 1e9),
                         _item(b.detail)])
            keys.append(b.name)
        self.buses.fill(rows, keys)
        rows, keys = [], []
        for i, v in enumerate(res.stubs):
            rows.append([_item(v.net, flag=v.flagged), _item(f"{v.x:.2f}", v.x),
                         _item(f"{v.y:.2f}", v.y), _item(f"{v.stub_mm:.2f}", v.stub_mm),
                         _item(f"{v.f_res_hz / 1e9:.1f}", v.f_res_hz / 1e9),
                         _item(v.backdrill)])
            keys.append(str(i))
        self.stubs.fill(rows, keys)
        flagged = sum(r.needs_attention for r in res.nets)
        self.status.setText(self._summary(res))
        bus_flag = sum(b.flagged for b in res.buses)
        stub_flag = sum(v.flagged for v in res.stubs)
        self.kpi.set_tiles([
            (str(len(res.nets)), "nets checked", ""),
            (str(len(res.nets) - flagged), "clean edges", good_tone(len(res.nets) - flagged)),
            (str(flagged), "overshoot or non-monotonic", bad_tone(flagged, len(res.nets))),
            (f"{bus_flag} / {len(res.buses)}", "buses over the skew or timing limit",
             bad_tone(bus_flag, len(res.buses))),
            (f"{stub_flag} / {len(res.stubs)}", "via stubs resonating in band",
             bad_tone(stub_flag, len(res.stubs)))])

    @staticmethod
    def _summary(res) -> str:
        flagged = sum(r.needs_attention for r in res.nets)
        return plain(f"{len(res.nets)} nets ({flagged} flagged), {len(res.buses)} buses, "
                     f"{len(res.stubs)} via stubs ({sum(v.flagged for v in res.stubs)} flagged)."
                     + (f" {len(res.skipped)} skipped." if res.skipped else ""))

    def statuses(self) -> dict[str, str]:
        if self.result is None:
            return {}
        return {r.net: ("WARN" if r.needs_attention else "PASS") for r in self.result.nets}

    def _picked(self):
        """The net whose graphs are on show: the first row selected."""
        key = self.nets.selected_key()
        if key is None or self.result is None:
            return None
        return next((x for x in self.result.nets if x.net == key), None)

    def _on_pick(self) -> None:
        r = self._picked()
        if r is None:
            return
        self.netPicked.emit(r.nets[0])
        self._list_receivers(r)
        self._draw()

    def _list_receivers(self, r) -> None:
        """The Receiver list for net *r*; the pin chosen stays while the net does."""
        box = self.receiver
        keep = box.currentData() if self._drawn_net == r.net else None
        self._drawn_net = r.net
        eyes = _shown_eyes(r)
        pins = [q.pin for q in r.receivers]
        box.blockSignals(True)
        box.clear()
        if len(pins) > 1:
            box.addItem(f"All {len(pins)} receivers", None)
        for pin in pins:
            smallest = len(pins) > 1 and eyes is not None and pin == eyes.eye_pin
            box.addItem(pin + (" (smallest eye)" if smallest else ""), pin)
        box.setCurrentIndex(max(0, box.findData(keep) if keep is not None else 0))
        box.setEnabled(len(pins) > 1)
        box.blockSignals(False)

    def _draw(self) -> None:
        """Both graphs, for the net, receiver and edge chosen."""
        r = self._picked()
        if r is None or self.result is None:
            return
        from fysa.sim.si_accurate import CORNER_NAMES
        chosen = self.receiver.currentData()
        edge = self.edge.currentData()
        acc = r.accurate
        corner = "" if acc is None else f"Accurate, {CORNER_NAMES[acc.corner]}"
        half = len(r.t) // 2
        down = int(np.searchsorted(r.t, r.fall_start_s))
        parts = {"rising": (r.t[:half], slice(0, half)),
                 "falling": (r.t[down:] - r.fall_start_s, slice(down, None))}
        waves = []
        for name in ("rising", "falling") if edge == "both" else (edge,):
            t, part = parts[name]
            # Together, the falling edges are dotted.
            line, with_r = (":", "-.") if edge == "both" and name == "falling" else ("-", "--")
            tail = {"rising": " ↑", "falling": " ↓"}[name] if edge == "both" else ""
            for i, (pin, v) in enumerate(r.waves.items()):
                if chosen not in (None, pin):
                    continue
                waves.append(Trace(f"{pin} (receiver){tail}", t * 1e9, v[part], i, line))
                if pin in r.waves_terminated:
                    waves.append(Trace(f"{pin} · {r.suggested_r:g} Ω series{tail}", t * 1e9,
                                       r.waves_terminated[pin][part], i, with_r))
            if acc is not None:
                held = acc.waves if name == "rising" else acc.waves_falling
                for i, (pin, v) in enumerate(held.items(), start=len(r.waves)):
                    if chosen in (None, pin):
                        waves.append(Trace(f"{pin} · {corner}{tail}", acc.t * 1e9, v, i, line))
        where = _receivers_text(r) if chosen is None else chosen
        edges = {"rising": "Rising edge", "falling": "Falling edge",
                 "both": "Both edges"}[edge]
        self.wave_plot.set_traces(
            f"{r.net} · {edges} · Driver {r.driver}{' (inferred)' if r.driver_inferred else ''} "
            f"→ Receiver {where}", waves, y_label="Receiver", unit="V",
            metrics=self._wave_metrics(r, chosen, self.result.settings.rx_clamps))
        eyes = _shown_eyes(r)
        if eyes is None:
            self.mask_bar.show_result(None)
            self.eye_plot.clear("Eyes are drawn for the 20 nets with the most overshoot.")
            return
        pin = chosen or eyes.eye_pin
        e = eyes.eyes.get(pin)
        if e is None:
            self.mask_bar.show_result(None)
            self.eye_plot.clear(f"No eye at receiver {pin}.")
            return
        rate = r.activity.eye_text if r.activity is not None else "at the clock rate"
        smallest = " (smallest of " + str(len(eyes.eyes)) + ")" \
            if len(eyes.eyes) > 1 and pin == eyes.eye_pin else ""
        _draw_eye(self.eye_plot, self.mask_bar, e.wave, e.spu,
                  f"{r.net} · Eye at receiver {pin}{smallest} · {rate}"
                  + (f" · {corner}" if eyes is acc else ""), e.metrics, e.mask)

    @staticmethod
    def _wave_metrics(r, pin: str | None, clamps: bool) -> list[str]:
        """The Inspector's figures: receiver *pin*'s, or the worst of them all."""
        def over(run) -> float:
            return run.worst_overshoot if pin is None else next(
                (q.overshoot for q in run.receivers if q.pin == pin), 0.0)
        several = pin is None and len(r.receivers) > 1
        out = [("Worst overshoot" if several else "Overshoot") + f" {over(r) * 100:.2f}%"
               + ("" if r.accurate is None
                  else f" linear, {over(r.accurate) * 100:.2f}% Accurate")]
        flights = [q.flight_s for q in r.receivers if pin in (None, q.pin)]
        if flights:
            out.append(("Longest flight time" if several else "Flight time")
                       + f" {eng(max(flights), 's')}")
        if r.overshoot_terminated is not None:
            out.append(("Terminated" if len(r.receivers) == 1 else "Worst terminated")
                       + f" {r.overshoot_terminated * 100:.3g}%")
        if clamps:
            out.append("Receiver clamp estimate enabled")
        return out


def _shown_eyes(r):
    """The run whose eyes are drawn for net *r*: Accurate where there is one."""
    if r.accurate is not None and r.accurate.eyes:
        return r.accurate
    return r if r.eyes else None


def _receivers_text(r) -> str:
    """A net's receivers in brief: the first, and how many more."""
    pins = [q.pin for q in r.receivers]
    if not pins:
        return "-"
    return pins[0] + (f" +{len(pins) - 1}" if len(pins) > 1 else "")


def _tipped(item: QTableWidgetItem, tip: str) -> QTableWidgetItem:
    if tip:
        item.setToolTip(plain(tip))
    return item


def _at(run) -> str:
    """Which receiver an eye height in the table is from."""
    if run is None or run.eye_pin is None:
        return ""
    n = len(run.eyes)
    return f"At receiver {run.eye_pin}" + (f", the smallest of {n}" if n > 1 else "")


def _not_run_text(skipped: list[str]) -> str:
    """Why Accurate left nets out, for a warning card: a line per reason."""
    why: dict[str, list[str]] = {}
    for entry in skipped:
        net, _, reason = entry.partition(": ")
        why.setdefault(reason, []).append(net)
    lines = []
    for reason, nets in list(why.items())[:3]:
        names = ", ".join(nets[:3]) + (f" and {len(nets) - 3} more" if len(nets) > 3 else "")
        lines.append(f"Accurate didn't run on {names}: {reason}.")
    if len(why) > 3:
        left = sum(len(v) for v in list(why.values())[3:])
        lines.append(f"{left} more net{'' if left == 1 else 's'} not run.")
    return "\n".join(lines)


def _accurate_items(acc) -> list[QTableWidgetItem]:
    """An Accurate run's cells in the nets table (dashes before one)."""
    if acc is None:
        return [_item("-", 0.0), _item("-"), _item("-", 0.0)]
    from fysa.sim.si_accurate import CORNER_NAMES
    over = acc.worst_overshoot * 100
    cells = [_item(f"{over:.1f}", over, flag=acc.flagged),
             _item("yes" if acc.monotonic else "NO", flag=not acc.monotonic),
             _item("-" if acc.eye is None else f"{acc.eye.height_v:.3g}",
                   acc.eye.height_v if acc.eye else 0.0)]
    tip = "\n".join([f"Full IBIS tables, {CORNER_NAMES[acc.corner]} corner", *acc.notes])
    for c in cells:
        c.setToolTip(plain(tip))
    if acc.eye_pin is not None:
        cells[2].setToolTip(plain(f"{_at(acc)}\n{tip}"))
    return cells


def _mask_item(run) -> QTableWidgetItem:
    """An eye's margin to its mask as a table cell. *run* is a channel's
    result, or a net's, which has an eye for each receiver."""
    mask = run.mask
    if mask is None:
        return _item("-", 0.0)
    if not mask.judged:
        it = _item("not judged", 0.0)
    else:
        it = _item(f"{mask.margin_pct:+.0f}", mask.margin_pct, flag=mask.status == "FAIL")
    pin = getattr(run, "mask_pin", None)
    at = f"At receiver {pin}" + (f", the least of {len(run.eyes)}" if len(run.eyes) > 1 else "") \
        + "\n" if pin else ""
    it.setToolTip(plain(at + mask.verdict()))
    return it


def _draw_eye(plot: PlotCanvas, bar: MaskBar, wave: np.ndarray, spu: int, title: str, measured,
              mask, differential: bool = False) -> None:
    from fysa.sim.eye import eye_diagram
    bar.show_result(mask)
    try:
        ed = eye_diagram(wave, spu, max_traces=0)
    except ValueError as exc:
        plot.clear(str(exc))
        return
    metrics = []
    if measured is not None:
        metrics = [f"Height {eng(measured.height_v, 'V')}", f"Width {measured.width_ui:.3g} UI"]
        if np.isfinite(measured.crossing_jitter_ui_pp):
            j = measured.crossing_jitter_ui_pp
            # Smaller than this is close to the simulation's own rounding.
            metrics.append("Jitter p-p < 0.001 UI" if j < 1e-3 else f"Jitter p-p {j:.3g} UI")
    if mask is not None:
        metrics.append(f"Mask {mask.margin_text}")
    plot.set_eye(title, ed, differential=differential, metrics=metrics, mask=mask)
