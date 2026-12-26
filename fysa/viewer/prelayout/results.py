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
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.atomic_write import write_text
from fysa.prelayout.run import CaseResult, Probe, RunResult
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace, quantity
from fysa.viewer.plotting import PlotCanvas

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

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.result: RunResult | None = None
        self.baseline: RunResult | None = None
        self.focus: list[str] = []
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


    # --- construction ------------------------------------------------------------

    def _build_waves(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 2, 2, 2)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        v = QVBoxLayout(left)
        v.setContentsMargins(0, 0, 0, 0)
        self.follow_box = QCheckBox("Follow selection")
        self.follow_box.setChecked(True)
        self.follow_box.setToolTip("Isolate selected probes. Clear the selection or untick "
                                   "to restore the manual probe list.")
        self.follow_box.toggled.connect(self._update_focus)
        v.addWidget(self.follow_box)
        self.probe_list = QListWidget()
        self.probe_list.setAccessibleName("Manual probes")
        self.probe_list.itemChanged.connect(lambda _i: self.redraw())
        self.focus_list = QListWidget()
        self.focus_list.setAccessibleName("Selected probes")
        self.focus_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.focus_list.setToolTip(plain(self.follow_box.toolTip()))
        self.probe_stack = QStackedWidget()
        self.probe_stack.addWidget(self.probe_list)
        self.probe_stack.addWidget(self.focus_list)
        v.addWidget(self.probe_stack, 1)
        self.pair_mode = QComboBox()
        self.pair_mode.addItems(["Pairs as Vp - Vn", "Pairs as legs + common mode"])
        self.pair_mode.currentIndexChanged.connect(lambda _i: self.redraw())
        v.addWidget(self.pair_mode)
        self.thr_box = QCheckBox("Receiver thresholds")
        self.thr_box.setChecked(True)
        self.thr_box.toggled.connect(lambda _o: self.redraw())
        v.addWidget(self.thr_box)
        split.addWidget(left)
        self.wave_plot = PlotCanvas()
        split.addWidget(self.wave_plot)
        split.setSizes([200, 900])
        h.addWidget(split)
        return w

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
        self.eye_plot = PlotCanvas()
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

    def _manual_checks(self) -> dict[str, Qt.CheckState]:
        return {self.probe_list.item(i).text(): self.probe_list.item(i).checkState()
                for i in range(self.probe_list.count())}

    def clear(self, message: str = "", *, keep_checks: bool = False) -> None:
        """Discard stale data. Optionally carry manual ticks through an edit and rerun."""
        if not keep_checks:
            self._saved_checks.clear()
        elif self.probe_list.count():
            self._saved_checks = self._manual_checks()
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
        prev = self._manual_checks() or self._saved_checks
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
        self.probe_list.blockSignals(True)
        self.probe_list.clear()
        for lab in labels:
            it = QListWidgetItem(lab)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            state = prev.get(lab)
            if state is None:
                state = Qt.CheckState.Checked if lab in default_probes else Qt.CheckState.Unchecked
            it.setCheckState(state)
            self.probe_list.addItem(it)
        self.probe_list.blockSignals(False)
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

    def _update_focus(self) -> None:
        focused = self.follow_box.isChecked() and bool(self.focus)
        self.focus_list.clear()
        self.focus_list.addItems(self.focus)
        self.probe_stack.setCurrentWidget(self.focus_list if focused else self.probe_list)
        self._focus_eye()
        self.redraw()

    def set_baseline(self, baseline: RunResult | None) -> None:
        if self.baseline is not baseline:
            self.baseline = baseline
            self.redraw()

    def _checked(self) -> list[str]:
        if self.focus and self.follow_box.isChecked():
            return self.focus.copy()
        out = []
        for i in range(self.probe_list.count()):
            it = self.probe_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(it.text())
        if self.follow_box.isChecked():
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
        comparing = self.baseline is not None
        unmatched = 0
        for ci, cr in enumerate(res.cases):
            if cr.error:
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
                    if comparing:
                        # Colour identifies the signal, dash pattern identifies the run.
                        colour = (ci * len(probes) + pi) * (3 if legs else 1) + leg
                        if ref_t is not None and suffix in original:
                            traces.append(Trace("A · " + name, ref_t, original[suffix],
                                                colour, "--", alpha=alpha * 0.68))
                        else:
                            unmatched += 1
                        name = "B · " + name
                        style = "-"
                    else:
                        colour = ci if len(res.cases) > 1 else pi
                        style = _STYLES[(pi + leg) % len(_STYLES)]
                    traces.append(Trace(name, t, wave, colour, style, alpha=alpha,
                                        emphasis=self.highlight == ci))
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
