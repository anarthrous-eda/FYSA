"""The results dock: waveforms, eyes, the metrics table and messages.

* **Waveforms** - every run overlaid. *Follow selection* focuses the chart
  on the selected probes without changing the manual list. Comparison pairs
  the current traces with muted baseline traces at the same sweep point and
  corner, using each run's own time base. A pair is drawn as ``Vp - Vn``, or
  as its two legs and common mode.
* **Eye** - one receiver in one run, as a density, with its thresholds (a
  data pattern only: PRBS, pattern or clock).
* **Table** - one row per run and receiver: pass / fail, margins, eye,
  levels, overshoot, flight and rise time. Clicking a row picks that run
  out on the plots.
Problems, run notes and errors are on the window's Messages tab.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fysa.atomic_write import write_text
from fysa.prelayout.run import Case, CaseResult, Probe, RunResult
from fysa.prelayout.topology import port_ref
from fysa.viewer import prefs
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.mask_bar import MaskBar
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_controls import swatch
from fysa.viewer.plot_data import Trace, quantity
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.prelayout.pdn_results import PdnPanel
from fysa.viewer.prelayout.signals import SignalTree
from fysa.viewer.prelayout.trace_style import TraceStyle, TraceStyleDialog
from fysa.viewer.snug_combo import GROUP_GAP, SnugCombo


@dataclass(frozen=True)
class _TraceKey:
    """A stable identity across redraws, including overlapping A/B and sweep traces."""
    probe: str
    run: tuple[Case, int]  # exact sweep point and occurrence, even for repeated values
    suffix: str
    baseline: bool = False


def _wave_colour(slot: int, palette: Sequence[str]) -> str:
    """Keep the standard colours, then spread additional traces around the hue wheel."""
    if slot < len(palette):
        return palette[slot]
    extra = slot - len(palette)
    # Golden-angle steps separate adjacent traces. Alternate lightness so
    # similar hues stay distinguishable on the current plot background.
    hue = (0.92 + extra * 0.61803398875) % 1
    lightness = 0.62 if QColor(palette[0]).lightnessF() > 0.5 else 0.34
    return QColor.fromHslF(hue, 0.76, lightness + 0.1 * (extra % 2)).name()


class _Waveform(Trace):
    def ink(self, colours: Sequence[str]) -> str:
        return self.custom_colour or _wave_colour(self.colour, colours)


def _pin_limits(case: CaseResult | None) -> dict[str, tuple[tuple[str, float], ...]]:
    """External pin limits are separate from the logic thresholds measured at the die."""
    if case is None:
        return {}
    return {
        f"{m.block}.in": tuple((f"{m.block} VIN {side}", value)
                               for side, value in (("min", m.vin_min_v), ("max", m.vin_max_v))
                               if value is not None)
        for m in case.metrics if m.vin_min_v is not None or m.vin_max_v is not None
    }


def matching_case(baseline: RunResult | None, current: CaseResult) -> CaseResult | None:
    """Match the full, unrounded sweep settings and corner, never a row number."""
    if baseline is None or current.error:
        return None
    return next((cr for cr in baseline.cases if not cr.error and (
        cr.case == current.case or (baseline.original_board and not cr.case.values
                                    and cr.case.corner == current.case.corner))), None)


def _waves(probe: Probe, legs: bool) -> dict[str, np.ndarray]:
    if probe.diff and legs and probe.vp is not None and probe.vn is not None:
        return {" P": probe.vp, " N": probe.vn, " Vcm": 0.5 * (probe.vp + probe.vn)}
    return {" (Vdiff)" if probe.diff else "": probe.v}


class _TickMenu(QMenu):
    """Stays open while its items are ticked. Clicking elsewhere or Esc closes it."""

    @staticmethod
    def _tick(action) -> bool:
        if action is None or not action.isEnabled() or not action.isCheckable():
            return False
        action.trigger()
        return True

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if not self._tick(self.actionAt(event.position().toPoint())):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        keys = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if event.key() not in keys or not self._tick(self.activeAction()):
            super().keyPressEvent(event)


class ResultsPanel(QWidget):
    case_picked = Signal(int)
    probe_hovered = Signal(str)
    probe_colours_changed = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.result: RunResult | None = None
        self.baseline: RunResult | None = None
        self.focus: list[str] = []
        self.pinned: set[str] = set()
        self.probe_colours: dict[str, str] = {}
        # One entry per plotted trace. Preserve the physical probe identity
        # through comparisons, sweep labels and P/N/common mode expansion.
        self._runs: list[tuple[Case, int]] = []
        self._hidden_runs: set[tuple[Case, int]] = set()
        self._trace_keys: list[_TraceKey] = []
        self._colour_slots: dict[_TraceKey, int] = {}
        self._styles: dict[_TraceKey, TraceStyle] = {}
        self._saved_checks: dict[str, Qt.CheckState] = {}
        self.highlight: int | None = None
        self.follow: list[str] = []
        self.thresholds: dict[str, tuple[float, float, bool]] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        lay.addWidget(self.tabs)
        self.tabs.addTab(self._build_waves(), "Waveforms")
        self.tabs.addTab(self._build_eye(), "Eye")
        self.table_page = self._build_table()
        self.tabs.addTab(self.table_page, "Table")
        self.pdn_panel = PdnPanel(self)
        self.pdn_panel.hide()
        self.eye_case.currentIndexChanged.connect(self._pdn_case)
        self.tabs.currentChanged.connect(lambda index: self.wave_tools.setVisible(index == 0))

    # --- construction ------------------------------------------------------------

    def _build_waves(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 2, 2, 2)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.browser = QWidget()
        v = QVBoxLayout(self.browser)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search probes")
        self.search.setPlaceholderText("Find component, pin or net")
        self.search.setClearButtonEnabled(True)
        themed_style(self.search, lambda t: f"QLineEdit {{ placeholder-text-color: {t['fg_muted']}; }}")
        v.addWidget(self.search)
        self.probe_list = SignalTree("Manual probes")
        self.focus_list = SignalTree("Selected probes")
        self.probe_stack = QStackedWidget()
        for tree in (self.probe_list, self.focus_list):
            self.probe_stack.addWidget(tree)
            self.search.textChanged.connect(tree.set_search)
            tree.probe_hovered.connect(self._browser_hover)
            tree.style_requested.connect(self._style_signal)
            tree.pin_toggled.connect(self._toggle_pin)
            tree.visibility_changed.connect(self._probe_changed)
        v.addWidget(self.probe_stack, 1)
        self.pair_mode = QComboBox()
        self.pair_mode.addItems(["Differential voltage", "P, N and common mode"])
        self.pair_mode.setToolTip("Show differential pairs as Vp − Vn or as individual legs")
        self.pair_mode.currentIndexChanged.connect(lambda _i: self.redraw())
        v.addWidget(self.pair_mode)
        self.thr_box = QCheckBox("Receiver thresholds")
        self.thr_box.setChecked(True)
        self.thr_box.setToolTip("Show logic thresholds in orange. Red dashed VIN limits stay "
                                "visible on the corresponding input voltages.")
        self.thr_box.toggled.connect(lambda _o: self.redraw())
        v.addWidget(self.thr_box)
        split.addWidget(self.browser)
        self.wave_plot = PlotCanvas(whatif=True)
        self.wave_plot.trace_hovered.connect(self._trace_hover)
        self.wave_plot.trace_style_requested.connect(self._edit_trace)
        self.wave_plot.traces_changed.connect(self._sync_colours)
        self.runs_button = QToolButton()
        self.runs_button.setToolTip("Choose which runs to plot")
        self.runs_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.runs_button.setMenu(_TickMenu(self.runs_button))
        self.runs_button.setStyleSheet(
            "QToolButton { padding-right: 17px; }"
            "QToolButton::menu-indicator { subcontrol-position: right center; right: 4px; }")
        self.runs_button.hide()
        self.wave_plot.follow_title(self.runs_button)
        # Let the tick show at once and draw several quick ticks together.
        self._runs_timer = QTimer(self)
        self._runs_timer.setSingleShot(True)
        self._runs_timer.setInterval(120)
        self._runs_timer.timeout.connect(lambda: self.redraw(keep=True))
        split.addWidget(self.wave_plot)
        split.setStretchFactor(1, 1)
        split.setSizes([222, 900])
        h.addWidget(split)

        # Keep the reopen button outside the splitter so a collapsed browser
        # needs no special gesture to bring it back.
        self.wave_tools = QWidget()
        row = QHBoxLayout(self.wave_tools)
        row.setContentsMargins(0, 0, 4, 0)
        self.follow_box = QCheckBox("Follow selection")
        self.follow_box.setChecked(True)
        self.follow_box.setToolTip("Show selected and pinned probes. Clear the selection or "
                                   "untick to restore the manual probe list.")
        self.follow_box.toggled.connect(self._update_focus)
        row.addWidget(self.follow_box)
        self.signals_button = QToolButton()
        self.signals_button.setText("Signals")
        self.signals_button.setToolTip("Show or hide the signal browser")
        self.signals_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.signals_button.setCheckable(True)
        menu = QMenu(self.signals_button)
        self.auto_hide = menu.addAction("Collapse after selecting a probe")
        self.auto_hide.setCheckable(True)
        self.auto_hide.setChecked(prefs.view_option("whatif_signals_auto"))
        self.auto_hide.toggled.connect(self._auto_changed)
        self.unpin_all = menu.addAction("Unpin all signals")
        self.unpin_all.setEnabled(False)
        self.unpin_all.triggered.connect(self._unpin_all)
        self.signals_button.setMenu(menu)
        self.signals_button.toggled.connect(self.browser.setVisible)
        self._browser_open = prefs.view_option("whatif_signals_open", True)
        self.signals_button.clicked.connect(self._remember_browser)
        self._sync_browser()
        row.addWidget(self.signals_button)
        self.tabs.setCornerWidget(self.wave_tools)
        return w

    def _auto_changed(self, enabled: bool) -> None:
        prefs.save_view_option("whatif_signals_auto", enabled)
        self._sync_browser()

    def _remember_browser(self, opened: bool) -> None:
        self._browser_open = opened
        prefs.save_view_option("whatif_signals_open", opened)

    def _sync_browser(self) -> None:
        hide = self.auto_hide.isChecked() and self.follow_box.isChecked() and bool(self.focus)
        show = not hide and self._browser_open
        self.signals_button.setChecked(show)
        self.browser.setVisible(show)

    def _toggle_pin(self, label: str) -> None:
        if label in self.pinned:
            self.pinned.remove(label)
        else:
            self.pinned.add(label)
        self._sync_pins()

    def _probe_changed(self, label: str) -> None:
        self.pinned.discard(label)
        self._sync_pins()

    def _unpin_all(self) -> None:
        self.pinned.clear()
        self._sync_pins()

    def _sync_pins(self) -> None:
        for tree in (self.probe_list, self.focus_list):
            tree.set_pins(self.pinned)
        self.redraw()

    def _fill_runs(self) -> None:
        """List the sweep's runs, all ticked but those already hidden."""
        cases = self.result.cases if self.result is not None else []
        self._hidden_runs.intersection_update(self._runs)
        drawable = {run for run, cr in zip(self._runs, cases, strict=True)
                    if not cr.error and len(cr.t)}
        if drawable <= self._hidden_runs:
            self._hidden_runs.clear()
        menu = self.runs_button.menu()
        menu.clear()
        self._all_runs = menu.addAction("All runs")
        self._all_runs.setCheckable(True)
        self._all_runs.triggered.connect(self._tick_all_runs)
        menu.addSeparator()
        self._run_actions = {}
        for run in self._runs:
            case, count = run
            name = case.label + (f" (#{count})" if count > 1 else "")
            action = menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            if run in drawable:
                self._run_actions[run] = action
                action.triggered.connect(lambda on, run=run: self._tick_run(run, on))
            else:
                action.setText(action.text() + " (no waveform)")
                action.setEnabled(False)
        self._sync_runs()
        self.runs_button.setVisible(len(self._runs) > 1)

    def _sync_runs(self) -> None:
        for run, action in self._run_actions.items():
            action.setChecked(run not in self._hidden_runs)
        self._all_runs.setChecked(not self._hidden_runs)
        total = len(self._runs)
        shown = total - len(self._hidden_runs)
        self.runs_button.setText(f"{total} runs" if shown == total else f"{shown} of {total} runs")

    def _tick_run(self, run: tuple[Case, int], on: bool) -> None:
        if on:
            self._hidden_runs.discard(run)
        else:
            self._hidden_runs.add(run)
        self._sync_runs()
        self._runs_timer.start()

    def _tick_all_runs(self, on: bool) -> None:
        self._hidden_runs = set() if on else set(self._run_actions)
        self._sync_runs()
        self._runs_timer.start()

    def _reveal_run(self, index: int) -> None:
        """A run picked in the table or run selector has to be on the plot."""
        if self._runs[index] in self._hidden_runs:
            self._hidden_runs.remove(self._runs[index])
            self._sync_runs()

    def _trace_hover(self, index: int) -> None:
        label = self._trace_keys[index].probe if 0 <= index < len(self._trace_keys) else ""
        self._active_tree().highlight(label)
        self.probe_hovered.emit(label)

    def _browser_hover(self, label: str) -> None:
        self.set_hovered_probe(label)
        self.probe_hovered.emit(label)

    def _trace_group(self, label: str) -> set[str]:
        """An expanded pair owns the P and N traces as well as common mode."""
        if self.pair_mode.currentIndex() == 1:
            return {label, f"{label}.p", f"{label}.n"}
        return {label}

    def set_hovered_probe(self, label: str) -> None:
        """Highlight the legend entries belonging to a physical pin."""
        if label not in self.probe_colours:
            label = port_ref(label)
        labels = self._trace_group(label)
        bid, _, pin = label.partition(".")
        if pin in ("in", "out") and label not in self.probe_colours:
            # An IBIS buffer may only have a die or AMI trace on screen.
            internal = {f"{bid}.die", f"{bid}.ami"}.intersection(self.probe_colours)
            if internal:
                labels = internal
                label = min(internal)
        self.wave_plot.set_hovered_traces(
            [i for i, key in enumerate(self._trace_keys) if key.probe in labels])
        self._active_tree().highlight(label)

    def _style_signal(self, label: str) -> None:
        """Let overlapping waveforms be picked by name, even beyond the short legend."""
        labels = self._trace_group(label)
        keys = [key for key in self._trace_keys if key.probe in labels]
        if not keys:
            return
        if len(keys) == 1:
            self._edit_trace(self._trace_keys.index(keys[0]))
            return
        plot = self.wave_plot
        menu = QMenu(self)
        choices = {}
        for i, key in enumerate(self._trace_keys):
            if key.probe in labels:
                tr = plot.traces[i]
                icon = swatch(plot.trace_colour(i), tr.style, tr.width)
                choices[menu.addAction(icon, tr.name.replace("&", "&&"))] = key
        choice = choices.get(menu.exec(QCursor.pos()))
        menu.deleteLater()
        if choice in self._trace_keys:
            self._edit_trace(self._trace_keys.index(choice))

    def _edit_trace(self, index: int) -> None:
        if not 0 <= index < len(self._trace_keys):
            return
        key = self._trace_keys[index]
        plot = self.wave_plot
        tr = plot.traces[index]
        palette = plot.colours.colours
        dialog = TraceStyleDialog(tr.name, self._styles.get(key, TraceStyle()),
                                  _wave_colour(tr.colour, palette), tuple(palette), self,
                                  default_width=tr.default_width)
        try:
            if not dialog.exec():
                return
            style = dialog.value()
        finally:
            dialog.deleteLater()
        if style == TraceStyle():
            self._styles.pop(key, None)
        else:
            self._styles[key] = style
        # A Live run can complete while the dialog is open, changing trace order.
        if key in self._trace_keys:
            index = self._trace_keys.index(key)
            self._apply_style(plot.traces[index], style)
            plot.restyle_trace(index)

    @staticmethod
    def _apply_style(trace: Trace, style: TraceStyle) -> None:
        trace.custom_colour = style.colour
        trace.style = style.pattern
        trace.width = style.width

    def _sync_colours(self) -> None:
        """Prefer the selected case and current result over the A reference."""
        plot = self.wave_plot
        active = self._runs[self.highlight] if self.highlight is not None else None
        colours = {}
        for i, key in enumerate(self._trace_keys):
            if i >= len(plot.traces) or i in plot.hidden:
                continue
            priority = (key.run == active, not key.baseline)
            if key.probe not in colours or priority > colours[key.probe][0]:
                colours[key.probe] = (priority, i)
        self.probe_colours = {k: plot.trace_colour(i) for k, (_, i) in colours.items()}
        icons = {k: swatch(self.probe_colours[k], plot.traces[i].style, plot.traces[i].width)
                 for k, (_, i) in colours.items()}
        self.unpin_all.setEnabled(bool(self.pinned))
        self._active_tree().decorate(icons, self.pinned)
        self.probe_colours_changed.emit(self.probe_colours)

    def _build_eye(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        row.addWidget(QLabel("Receiver"))
        self.eye_rx = SnugCombo()
        self.eye_rx.currentIndexChanged.connect(lambda _i: self.draw_eye())
        row.addWidget(self.eye_rx)
        row.addSpacing(GROUP_GAP)
        row.addWidget(QLabel("Run"))
        self.eye_case = SnugCombo()
        self.eye_case.currentIndexChanged.connect(lambda _i: self.draw_eye())
        row.addWidget(self.eye_case)
        self.compare_ideal = QCheckBox("Compare ideal")
        self.compare_ideal.setToolTip(
            "Show the same receiver with ideal driver supplies. The mask applies to the "
            "coupled eye only. Each plot centres its eye independently.")
        self.compare_ideal.toggled.connect(self.draw_eye)
        self.compare_ideal.hide()
        row.addWidget(self.compare_ideal)
        row.addSpacing(GROUP_GAP)
        self.mask_bar = MaskBar(auto=False, inline=True)
        row.addWidget(self.mask_bar, 1)
        v.addLayout(row)
        v.addWidget(self.mask_bar.verdict)
        self.eye_change = QLabel()
        self.eye_change.setWordWrap(True)
        self.eye_change.hide()
        v.addWidget(self.eye_change)
        self.eye_plot = PlotCanvas(whatif=True)
        self.ideal_eye_plot = PlotCanvas(whatif=True)
        self.ideal_eye_plot.hide()
        charts = QHBoxLayout()
        charts.addWidget(self.eye_plot, 1)
        charts.addWidget(self.ideal_eye_plot, 1)
        v.addLayout(charts, 1)
        return w

    def _build_table(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 2)
        self.table = QTableWidget(0, 0)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_table_pick)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.summary = QLabel("")
        row.addWidget(self.summary, 1)
        exp = QPushButton("Export CSV…")
        exp.clicked.connect(self._export_csv)
        row.addWidget(exp)
        v.addLayout(row)
        return w

    # --- data ---------------------------------------------------------------------

    def clear(self, message: str = "", *, keep_checks: bool = False) -> None:
        """Discard stale data. Optionally carry manual ticks through an edit and rerun."""
        if not keep_checks:
            self._saved_checks.clear()
            self._styles.clear()
            self._colour_slots.clear()
            self.pinned.clear()
            self._hidden_runs.clear()
            self.search.clear()
        elif self.probe_list.count():
            self._saved_checks = self.probe_list.manual_checks()
        self.result = None
        self.baseline = None
        self.highlight = None
        self.focus = []
        self.follow = []
        self.thresholds = {}
        self.probe_list.clear()
        self.focus_list.clear()
        self.probe_stack.setCurrentWidget(self.probe_list)
        with QSignalBlocker(self.eye_rx), QSignalBlocker(self.eye_case):
            self.eye_rx.clear()
            self.eye_case.clear()
        self._trace_keys.clear()
        self._runs.clear()
        self._runs_timer.stop()
        self.runs_button.menu().close()
        self.runs_button.hide()
        self._sync_browser()
        self.wave_plot.clear(message)
        self.eye_plot.clear(message)
        self.ideal_eye_plot.clear(message)
        self.ideal_eye_plot.hide()
        self.eye_change.hide()
        self.compare_ideal.hide()
        self._pdn_case(-1)
        self.mask_bar.show_result(None)
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
        self._row_case = []
        self.summary.setText(plain(message))

    def set_result(self, res: RunResult, thresholds: dict[str, tuple[float, float, bool]],
                   default_probes: list[str]) -> None:
        """Show *res*. *thresholds*: receiver probe -> (high, low, pair);
        *default_probes*: ticked when the probe list is new."""
        prev = self.probe_list.manual_checks() or self._saved_checks
        self._saved_checks = {}
        self.result = res
        self.thresholds = thresholds
        self.highlight = None
        labels: list[str] = []
        self._runs.clear()
        counts: Counter[Case] = Counter()
        for cr in res.cases:
            counts[cr.case] += 1
            self._runs.append((cr.case, counts[cr.case]))
            for k in cr.probes:
                if k not in labels:
                    labels.append(k)
        self._fill_runs()
        # Each pair is followed by its physical pins in schematic order, P then N.
        labels.sort(key=lambda s: (s.partition(".")[0], port_ref(s), s.endswith(".n"), s))
        # Allocate before filtering. Default traces keep their familiar palette,
        # and previously unseen pins get the same colour in any selection order.
        defaults = set(default_probes)
        for label in sorted(labels, key=lambda name: name not in defaults):
            for run, cr in zip(self._runs, res.cases, strict=True):
                if probe := cr.probes.get(label):
                    suffix = " (Vdiff)" if probe.diff else ""
                    self._colour_slot(_TraceKey(label, run, suffix))
        self.pinned.intersection_update(labels)
        selected = {lab for lab in labels if prev.get(lab) == Qt.CheckState.Checked}
        selected.update(lab for lab in default_probes if lab not in prev)
        self.probe_list.populate(labels, selected, self.pinned, res.net_of)
        self._populate_focus()
        # Eye selectors.
        self.eye_rx.blockSignals(True)
        self.eye_case.blockSignals(True)
        cur_rx = self.eye_rx.currentText()
        self.eye_rx.clear()
        self.eye_rx.addItems(list(thresholds))
        for i, rx in enumerate(thresholds):
            self.eye_rx.setItemData(i, plain(self._named(rx)), Qt.ItemDataRole.ToolTipRole)
        if cur_rx in thresholds:
            self.eye_rx.setCurrentText(cur_rx)
        self._focus_eye()
        self.eye_case.clear()
        self.eye_case.addItems([cr.case.label for cr in res.cases])
        self.eye_rx.blockSignals(False)
        self.eye_case.blockSignals(False)
        self._pdn_case(self.eye_case.currentIndex())
        self._fill_table()
        self.redraw()
        self.draw_eye()

    def _pdn_case(self, index: int) -> None:
        cases = self.result.cases if self.result is not None else []
        available = any(cr.pdns and not cr.error for cr in cases)
        tab = self.tabs.indexOf(self.pdn_panel)
        if available and tab < 0:
            self.tabs.addTab(self.pdn_panel, "PDN")
        elif not available and tab >= 0:
            self.tabs.removeTab(tab)
        self.pdn_panel.set_case(cases[index] if available and 0 <= index < len(cases) else None)

    def set_follow(self, probes: list[str]) -> None:
        """Add selected probes to manual traces, unless a focus overrides them."""
        self.follow = probes
        if self.follow_box.isChecked() and not self.focus:
            self.redraw()

    def set_focus(self, probes: list[str]) -> None:
        """Isolate a block or wire in Probe or Compare. [] restores manual traces."""
        probes = list(dict.fromkeys(probes))
        if self.focus != probes:
            self.focus = probes
            self._update_focus()

    def _focus_eye(self) -> None:
        if self.follow_box.isChecked():
            for label in self.focus:
                probe = port_ref(label)
                if probe in self.thresholds:
                    self.eye_rx.setCurrentText(probe)
                    break

    def _populate_focus(self) -> None:
        focused = self.follow_box.isChecked() and bool(self.focus)
        self.probe_stack.setCurrentWidget(self.focus_list if focused else self.probe_list)
        if focused:
            extra = self.pinned.difference(self.focus)
            names = dict.fromkeys([*self.focus, *sorted(extra), *self.probe_list.leaves])
            self.focus_list.populate([lab for lab in names if lab in self.probe_list.leaves],
                                     set(self.focus), self.pinned,
                                     self.result.net_of if self.result is not None else None)
        else:
            self.focus_list.clear()
        self._sync_browser()

    def _active_tree(self) -> SignalTree:
        if self.probe_stack.currentWidget() is self.focus_list:
            return self.focus_list
        return self.probe_list

    def _update_focus(self) -> None:
        self._populate_focus()
        self._focus_eye()
        self.redraw()

    def set_baseline(self, baseline: RunResult | None) -> None:
        if self.baseline is not baseline:
            self.baseline = baseline
            self.redraw()

    def _checked(self) -> list[str]:
        out = self._active_tree().checked()
        if self.follow_box.isChecked() and not self.focus:
            out += [p for p in self.follow if p not in out]
        return out

    # --- plots --------------------------------------------------------------------

    def _named(self, label: str) -> str:
        """A probe with the board net it is on."""
        net = self.result.net_of(label) if self.result is not None else ""
        return f"{label} · {net}" if net else label

    def _colour_slot(self, key: _TraceKey) -> int:
        return self._colour_slots.setdefault(key, len(self._colour_slots))

    def redraw(self, *, keep: bool = False) -> None:
        """Plot the ticked probes of the ticked runs. *keep*: with the same zoom, cursors
        and hidden traces."""
        res = self.result
        if res is None:
            return
        self._runs_timer.stop()
        plot = self.wave_plot
        was_hidden = {self._trace_keys[i] for i in plot.hidden if i < len(self._trace_keys)}
        keep = keep and bool(plot.traces)
        # Mute the other runs only while the highlighted one is there to stand out.
        highlight = self.highlight
        if highlight is not None and self._runs[highlight] in self._hidden_runs:
            highlight = None
        probes = self._checked()
        legs = self.pair_mode.currentIndex() == 1
        traces: list[Trace] = []
        keys: list[_TraceKey] = []
        comparing = self.baseline is not None
        unmatched = 0
        for ci, cr in enumerate(res.cases):
            if cr.error or not len(cr.t) or self._runs[ci] in self._hidden_runs:
                continue
            alpha = 0.25 if highlight is not None and ci != highlight else 1.0
            t = cr.t * 1e9
            ref = matching_case(self.baseline, cr)
            ref_t = ref.t * 1e9 if ref is not None else None
            run = self._runs[ci]
            limits, ref_limits = _pin_limits(cr), _pin_limits(ref)
            for label in probes:
                pr = cr.probes.get(label)
                if pr is None:
                    continue
                tag = self._named(label)
                if len(res.cases) > 1:
                    tag += f" · {cr.case.label}"
                if run[1] > 1:
                    tag += f" (#{run[1]})"
                current = _waves(pr, legs)
                prior = ref.probes.get(label) if ref is not None else None
                pin = port_ref(label)
                a_limits, b_limits = ref_limits.get(pin, ()), limits.get(pin, ())
                if prior is not None and a_limits != b_limits:
                    common = set(a_limits) & set(b_limits)
                    a_limits = tuple((s if (s, v) in common else f"A · {s}", v) for s, v in a_limits)
                    b_limits = tuple((s if (s, v) in common else f"B · {s}", v) for s, v in b_limits)
                original = _waves(prior, legs) if prior is not None else {}
                for suffix, wave in current.items():
                    name = tag + suffix
                    key = _TraceKey(label, run, suffix)
                    # A leg expanded from a pair and the same pin probed directly
                    # share a colour, style and hover target. Draw it only once.
                    if suffix in (" P", " N"):
                        leg = f"{label}.{suffix[-1].lower()}"
                        if leg in probes:
                            continue
                        if leg in cr.probes:
                            key = _TraceKey(leg, run, "")
                    colour = self._colour_slot(key)
                    pin_voltage = suffix in ("", " P", " N")
                    if comparing:
                        if ref_t is not None and len(ref_t) and suffix in original:
                            keys.append(_TraceKey(key.probe, run, key.suffix, baseline=True))
                            traces.append(_Waveform(
                                "A · " + name, ref_t, original[suffix], colour, alpha=alpha * 0.55,
                                voltage_limits=a_limits if pin_voltage else ()))
                        else:
                            unmatched += 1
                        name = "B · " + name
                    keys.append(key)
                    traces.append(_Waveform(
                        name, t, wave, colour, alpha=alpha, emphasis=highlight == ci,
                        voltage_limits=b_limits if pin_voltage else ()))
        self._trace_keys = keys
        for key, trace in zip(keys, traces, strict=True):
            if key in self._styles:
                self._apply_style(trace, self._styles[key])
        if not traces:
            self.wave_plot.clear(
                "Tick a run in the runs list above to plot it"
                if self._run_actions and self._hidden_runs.issuperset(self._run_actions) else
                "No waveform for this selection" if probes else
                "Tick probes on the left to plot them")
            return
        levels = set()
        if self.thr_box.isChecked():
            for label in probes:
                thr = self.thresholds.get(label)
                if thr is not None and not (thr[2] and legs):
                    levels.update(y for y in thr[:2] if np.isfinite(y))
        title = res.name if len(res.cases) > 1 else f"{res.name} · 1 run"
        if comparing:
            title = "A muted · B current"
            if unmatched:
                title += f" · {unmatched} without A"
        if keep:
            plot.swap_traces(title, traces, {i for i, key in enumerate(keys) if key in was_hidden})
            return
        self.wave_plot.set_traces(title, traces,
                                  y_label="Voltage", unit="V", levels=sorted(levels))

    def draw_eye(self) -> None:
        res = self.result
        self.eye_plot.clear()
        self.ideal_eye_plot.hide()
        self.eye_change.hide()
        self.compare_ideal.hide()
        self.mask_bar.show_result(None)
        if res is None:
            return
        if res.kind == "step":
            self.eye_plot.clear("An eye needs a data pattern: set the stimulus to PRBS, "
                                "pattern or clock")
            return
        rx = self.eye_rx.currentText()
        ci = self.eye_case.currentIndex()
        if not rx or not 0 <= ci < len(res.cases):
            return
        cr = res.cases[ci]
        pr = cr.probes.get(rx)
        if pr is None or cr.error or cr.spu < 2:
            self.eye_plot.clear(cr.error or "no waveform for this receiver")
            return
        from fysa.prelayout.run import eye_of
        try:
            ed = eye_of(res, cr, rx, max_traces=400)
        except ValueError as e:
            self.eye_plot.clear(str(e))
            return
        assert ed is not None
        thresholds = self.thresholds.get(rx)
        m = next((m for m in cr.metrics if m.probe == rx), None)
        metrics = []
        if m is not None:
            metrics = [f"Height {quantity(m.eye_height_v, 'V')}",
                       f"Width {quantity(m.eye_width_ui, 'UI')}"]
        mask = m.mask if m is not None else None
        if mask is not None:
            metrics.append(f"Mask {mask.margin_text}")
        self.mask_bar.show_result(mask)
        available = rx in cr.ideal_probes
        self.compare_ideal.setVisible(available)
        compare = available and self.compare_ideal.isChecked()
        title = f"{self._named(rx)} · " + ("Coupled" if compare else cr.case.label)
        self.eye_plot.set_eye(title, ed, differential=pr.diff,
                              thresholds=thresholds[:2] if thresholds else (), metrics=metrics,
                              mask=mask)
        if compare:
            self.ideal_eye_plot.show()
            try:
                ideal = eye_of(res, replace(cr, probes=cr.ideal_probes), rx, max_traces=400)
            except ValueError as e:
                self.ideal_eye_plot.clear(str(e))
                return
            assert ideal is not None
            reference = cr.ideal_metrics.get(rx)
            stats = []
            if reference is not None:
                stats = [f"Height {quantity(reference.eye_height_v, 'V')}",
                         f"Width {quantity(reference.eye_width_ui, 'UI')}"]
            if m is not None and reference is not None and np.isfinite([
                m.eye_height_v, m.eye_width_ui, reference.eye_height_v, reference.eye_width_ui
            ]).all():
                self.eye_change.setText(
                    f"Coupled {1e3 * m.eye_height_v:.4g} mV, {m.eye_width_ui:.4g} UI   ·   "
                    f"Ideal {1e3 * reference.eye_height_v:.4g} mV, {reference.eye_width_ui:.4g} UI"
                    f"   ·   Change {1e3 * (m.eye_height_v-reference.eye_height_v):+.3g} mV, "
                    f"{m.eye_width_ui-reference.eye_width_ui:+.3g} UI")
                self.eye_change.show()
            self.ideal_eye_plot.set_eye(f"{self._named(rx)} · Ideal supplies", ideal,
                                        differential=pr.diff, metrics=stats,
                                        thresholds=thresholds[:2] if thresholds else ())
            # Make a loss of amplitude visible despite each eye's automatic limits.
            charts = (self.eye_plot, self.ideal_eye_plot)
            limits = [plot.axes().get_ylim() for plot in charts]
            for plot in charts:
                plot.axes().set_ylim(min(lo for lo, hi in limits), max(hi for lo, hi in limits))
                plot.canvas.draw_idle()

    def masks_changed(self) -> None:
        """The eyes were held to another mask."""
        if self.result is not None:
            self._fill_table()
            self.draw_eye()

    # --- results table ---------------------------------------------------------

    def show_table(self) -> None:
        """Open the Table tab with its first failure in view."""
        self.tabs.setCurrentWidget(self.table_page)
        for r in range(self.table.rowCount()):
            for c in range(self.table.columnCount()):
                item = self.table.item(r, c)
                if item is not None and item.text() == "FAIL":
                    self.table.scrollToItem(item)
                    return

    def _fill_table(self) -> None:
        res = self.result
        if res is None:
            return
        rows = res.rows()
        keys = list(dict.fromkeys(k for r in rows for k in r))
        t = self.table
        t.blockSignals(True)
        t.clear()
        t.setColumnCount(len(keys))
        t.setHorizontalHeaderLabels(keys)
        t.setRowCount(len(rows))
        th = _T()
        # The same display label can represent different rounded sweep values.
        self._row_case = [ci for ci, cr in enumerate(res.cases)
                          for _ in range(1 if cr.error else len(cr.metrics) + len(cr.rails))]
        for r, row in enumerate(rows):
            for c, k in enumerate(keys):
                it = QTableWidgetItem(str(row.get(k, "")))
                if k == "Result":
                    v = row.get(k)
                    if v == "pass":
                        it.setBackground(QColor(th["pass_bg"]))
                        it.setForeground(QColor(th["pass_fg"]))
                    elif v in ("FAIL", "error"):
                        it.setBackground(QColor(th["warn_bg"]))
                        it.setForeground(QColor(th["warn_fg"]))
                t.setItem(r, c, it)
        t.resizeColumnsToContents()
        t.blockSignals(False)
        n_fail = sum(1 for r in rows if r.get("Result") in ("FAIL", "error"))
        n_pass = sum(1 for r in rows if r.get("Result") == "pass")
        self.summary.setText(plain(f"{len(res.cases)} run(s), {res.engine}, {res.elapsed_s:.2f} s - "
                             f"{n_pass} pass, {n_fail} fail"))

    def set_case(self, index: int | None) -> None:
        """Reflect the workspace's selected case without emitting another pick."""
        if index is not None and not 0 <= index < self.eye_case.count():
            index = None
        if index is not None:
            self.eye_case.setCurrentIndex(index)
        if self.highlight != index:
            if index is not None and self.highlight is not None:   # not just a new result
                self._reveal_run(index)
            self.highlight = index
            with QSignalBlocker(self.table):
                self.table.clearSelection()
            self.redraw()

    def _on_table_pick(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows and self.result is not None:
            row = rows[0].row()
            ci = self._row_case[row]
            self.highlight = ci
            self._reveal_run(ci)
            self.eye_case.setCurrentIndex(ci)
            cr = self.result.cases[ci]
            if not cr.error:
                local = row - self._row_case.index(ci)
                if local < len(cr.metrics):
                    self.eye_rx.setCurrentText(cr.metrics[local].probe)
                else:
                    self.pdn_panel.select_rail(cr.rails[local - len(cr.metrics)].block)
            self.case_picked.emit(ci)
            self.redraw()
        else:
            self.set_case(None)

    def _export_csv(self) -> None:
        if self.result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export results", f"{self.result.name}.csv",
                                              "CSV (*.csv)")
        if path:
            write_text(path, self.result.to_csv())
