"""The results dock: waveforms, eyes, the metrics table and messages.

* **Waveforms** - every run overlaid. *Follow selection* focuses the chart
  on the selected probes without changing the manual list. Comparison pairs
  the current traces with dashed baseline traces at the same sweep point and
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

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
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
from fysa.prelayout.run import CaseResult, Probe, RunResult
from fysa.viewer import prefs
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace, quantity
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.prelayout.signals import SignalTree

_STYLES = ("-", "--", ":", "-.")


def matching_case(baseline: RunResult | None, current: CaseResult) -> CaseResult | None:
    """Match the full, unrounded sweep settings and corner, never a row number."""
    if baseline is None or current.error:
        return None
    return next((cr for cr in baseline.cases if cr.case == current.case and not cr.error), None)


def _waves(probe: Probe, legs: bool) -> dict[str, np.ndarray]:
    if probe.diff and legs and probe.vp is not None and probe.vn is not None:
        return {" P": probe.vp, " N": probe.vn, " Vcm": 0.5 * (probe.vp + probe.vn)}
    return {" (Vdiff)" if probe.diff else "": probe.v}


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
        self._trace_probes: list[tuple[str, int]] = []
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
        self.tabs.addTab(self._build_table(), "Table")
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
        self.search.setPlaceholderText("Find component or pin")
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
        self.thr_box.toggled.connect(lambda _o: self.redraw())
        v.addWidget(self.thr_box)
        split.addWidget(self.browser)
        self.wave_plot = PlotCanvas(whatif=True)
        self.wave_plot.trace_hovered.connect(self._trace_hover)
        self.wave_plot.traces_changed.connect(self._sync_colours)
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

    def _trace_hover(self, index: int) -> None:
        label = self._trace_probes[index][0] if 0 <= index < len(self._trace_probes) else ""
        self._active_tree().highlight(label)
        self.probe_hovered.emit(label)

    def _browser_hover(self, label: str) -> None:
        self.set_hovered_probe(label)
        self.probe_hovered.emit(label)

    def set_hovered_probe(self, label: str) -> None:
        """Emphasise all plotted traces belonging to a physical pin."""
        labels = {label}
        bid, _, pin = label.partition(".")
        if pin in ("in", "out") and label not in self.probe_colours:
            # An IBIS buffer may only have a die or AMI trace on screen.
            internal = {f"{bid}.die", f"{bid}.ami"}.intersection(self.probe_colours)
            if internal:
                labels = internal
                label = min(internal)
        self.wave_plot.set_hovered_traces(
            [i for i, (probe, _) in enumerate(self._trace_probes) if probe in labels])
        self._active_tree().highlight(label)

    def _sync_colours(self) -> None:
        """Pick a visible trace for each pin, preferring the selected case."""
        colours = {}
        plot = self.wave_plot
        for i, (label, ci) in enumerate(self._trace_probes):
            if i >= len(plot.traces) or i in plot.hidden:
                continue
            if label not in colours or (ci == self.highlight and colours[label][0] != ci):
                colours[label] = (ci, plot.trace_colour(i))
        self.probe_colours = {k: v[1] for k, v in colours.items()}
        self.unpin_all.setEnabled(bool(self.pinned))
        self._active_tree().decorate(self.probe_colours, self.pinned)
        self.probe_colours_changed.emit(self.probe_colours)

    def _build_eye(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        row.addWidget(QLabel("Receiver"))
        self.eye_rx = QComboBox()
        self.eye_rx.currentIndexChanged.connect(lambda _i: self.draw_eye())
        row.addWidget(self.eye_rx)
        row.addWidget(QLabel("Run"))
        self.eye_case = QComboBox()
        self.eye_case.currentIndexChanged.connect(lambda _i: self.draw_eye())
        row.addWidget(self.eye_case, 1)
        v.addLayout(row)
        self.eye_plot = PlotCanvas(whatif=True)
        v.addWidget(self.eye_plot, 1)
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
            self.pinned.clear()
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
        self._trace_probes.clear()
        self._sync_browser()
        self.wave_plot.clear(message)
        self.eye_plot.clear(message)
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
        for cr in res.cases:
            for k in cr.probes:
                if k not in labels:
                    labels.append(k)
        labels.sort(key=lambda s: (s.split(".")[0], s))
        self.pinned.intersection_update(labels)
        selected = {lab for lab in labels if prev.get(lab) == Qt.CheckState.Checked}
        selected.update(lab for lab in default_probes if lab not in prev)
        self.probe_list.populate(labels, selected, self.pinned)
        self._populate_focus()
        # Eye selectors.
        self.eye_rx.blockSignals(True)
        self.eye_case.blockSignals(True)
        cur_rx = self.eye_rx.currentText()
        self.eye_rx.clear()
        self.eye_rx.addItems(list(thresholds))
        if cur_rx in thresholds:
            self.eye_rx.setCurrentText(cur_rx)
        self._focus_eye()
        self.eye_case.clear()
        self.eye_case.addItems([cr.case.label for cr in res.cases])
        self.eye_rx.blockSignals(False)
        self.eye_case.blockSignals(False)
        self._fill_table()
        self.redraw()
        self.draw_eye()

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
            for probe in self.focus:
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
                                     set(self.focus), self.pinned)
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

    def redraw(self) -> None:
        res = self.result
        if res is None:
            return
        probes = self._checked()
        legs = self.pair_mode.currentIndex() == 1
        traces = []
        trace_probes: list[tuple[str, int]] = []
        comparing = self.baseline is not None
        unmatched = 0
        for ci, cr in enumerate(res.cases):
            if cr.error or not len(cr.t):
                continue
            alpha = 0.25 if self.highlight is not None and ci != self.highlight else 1.0
            t = cr.t * 1e9
            ref = matching_case(self.baseline, cr)
            ref_t = ref.t * 1e9 if ref is not None else None
            for pi, label in enumerate(probes):
                pr = cr.probes.get(label)
                if pr is None:
                    continue
                tag = f"{label} · {cr.case.label}" if len(res.cases) > 1 else label
                current = _waves(pr, legs)
                prior = ref.probes.get(label) if ref is not None else None
                original = _waves(prior, legs) if prior is not None else {}
                for leg, (suffix, wave) in enumerate(current.items()):
                    name = tag + suffix
                    # Distinct colours for probes even when sweeping or plotting the pair legs.
                    colour = (ci * len(probes) + pi) * (3 if legs else 1) + leg
                    if comparing:
                        if ref_t is not None and len(ref_t) and suffix in original:
                            trace_probes.append((label, ci))
                            traces.append(Trace("A · " + name, ref_t, original[suffix],
                                                colour, "--", alpha=alpha * 0.68))
                        else:
                            unmatched += 1
                        name = "B · " + name
                        style = "-"
                    else:
                        style = _STYLES[(pi + leg) % len(_STYLES)]
                    trace_probes.append((label, ci))
                    traces.append(Trace(name, t, wave, colour, style, alpha=alpha,
                                        emphasis=self.highlight == ci))
        self._trace_probes = trace_probes
        if not traces:
            self.wave_plot.clear("No waveform for this selection" if probes else
                                 "Tick probes on the left to plot them")
            return
        levels = set()
        if self.thr_box.isChecked():
            for label in probes:
                thr = self.thresholds.get(label)
                if thr is not None and not (thr[2] and legs):
                    levels.update(y for y in thr[:2] if np.isfinite(y))
        title = f"{res.name} · {len(res.cases)} run" + ("s" if len(res.cases) != 1 else "")
        if comparing:
            title = "A dashed · B solid"
            if unmatched:
                title += f" · {unmatched} without A"
        self.wave_plot.set_traces(title, traces,
                                  y_label="Voltage", unit="V", levels=sorted(levels))

    def draw_eye(self) -> None:
        res = self.result
        self.eye_plot.clear()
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
        from fysa.sim.eye import eye_diagram
        try:
            skip = 0 if res.engine == "live" else min(16, len(pr.v) // cr.spu // 4)
            ed = eye_diagram(pr.v, cr.spu, skip_ui=skip, ui_span=2, max_traces=400)
        except ValueError as e:
            self.eye_plot.clear(str(e))
            return
        thresholds = self.thresholds.get(rx)
        m = next((m for m in cr.metrics if m.probe == rx), None)
        metrics = []
        if m is not None:
            metrics = [f"Height {quantity(m.eye_height_v, 'V')}",
                       f"Width {quantity(m.eye_width_ui, 'UI')}"]
        self.eye_plot.set_eye(f"{rx} · {cr.case.label}", ed, differential=pr.diff,
                               thresholds=thresholds[:2] if thresholds else (), metrics=metrics)

    # --- results table ---------------------------------------------------------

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
                          for _ in range(1 if cr.error else len(cr.metrics))]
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
            self.eye_case.setCurrentIndex(ci)
            cr = self.result.cases[ci]
            if not cr.error:
                metric = cr.metrics[row - self._row_case.index(ci)]
                self.eye_rx.setCurrentText(metric.probe)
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
