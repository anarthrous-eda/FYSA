"""The results dock: waveforms, eyes, the metrics table and messages.

* **Waveforms** - every run overlaid, one colour per run (corner and sweep
  point), one line style per probe. Probes are every block pin and IBIS die
  pad; the receivers (and the driving pins) are ticked to start with, and
  with *Follow selection* the selected block's probes are added. A pair is
  drawn as ``Vp - Vn``, or as its two legs and common mode. The receivers'
  thresholds are dashed.
* **Eye** - one receiver in one run, as a density, with its thresholds (a
  data pattern only: PRBS, pattern or clock).
* **Table** - one row per run and receiver: pass / fail, margins, eye,
  levels, overshoot, flight and rise time. Clicking a row picks that run
  out on the plots.
* **Messages** - the board window's Messages table (FYPA's layout:
  time, level, source, message, with level and column filters) holding the
  topology's problems, the last run's notes and any errors.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, Signal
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
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tysa.prelayout.run import RunResult
from tysa.viewer.fypa_copies.theme import _T
from tysa.viewer.plotting import SERIES, PlotCanvas, style_axes

_STYLES = ("-", "--", ":", "-.")


class ResultsPanel(QWidget):
    case_picked = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.result: RunResult | None = None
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
        from tysa.viewer.messages_tab import MessagesTab
        self.messages = MessagesTab(self, live=False, name="What-if messages")
        self.tabs.addTab(self.messages, "Messages")

    # --- construction ------------------------------------------------------------

    def _build_waves(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 2, 2, 2)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        v = QVBoxLayout(left)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(QLabel("Probes"))
        self.probe_list = QListWidget()
        self.probe_list.itemChanged.connect(lambda _i: self.redraw())
        v.addWidget(self.probe_list, 1)
        self.follow_box = QCheckBox("Follow selection")
        self.follow_box.setChecked(True)
        self.follow_box.setToolTip("Also plot the selected block's pins")
        self.follow_box.toggled.connect(lambda _o: self.redraw())
        v.addWidget(self.follow_box)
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

    def clear(self, message: str = "") -> None:
        self.result = None
        self.wave_plot.clear(message)
        self.eye_plot.clear(message)
        self.table.setRowCount(0)
        self.summary.setText(message)

    def set_messages(self, records: list) -> None:
        """Replace the Messages rows (:func:`tysa.viewer.messages_tab.record`)."""
        self.messages.set_records(records)

    def set_result(self, res: RunResult, thresholds: dict[str, tuple[float, float, bool]],
                   default_probes: list[str]) -> None:
        """Show *res*. *thresholds*: receiver probe -> (high, low, pair);
        *default_probes*: ticked when the probe list is new."""
        prev = {self.probe_list.item(i).text(): self.probe_list.item(i).checkState()
                for i in range(self.probe_list.count())}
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
        self.eye_case.clear()
        self.eye_case.addItems([cr.case.label for cr in res.cases])
        self.eye_rx.blockSignals(False)
        self.eye_case.blockSignals(False)
        self._fill_table()
        self.redraw()
        self.draw_eye()

    def set_follow(self, probes: list[str]) -> None:
        self.follow = probes
        if self.follow_box.isChecked():
            self.redraw()

    def _checked(self) -> list[str]:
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
        self.wave_plot.clear()
        ax = self.wave_plot.axes()
        legs = self.pair_mode.currentIndex() == 1
        drew = False
        units_ns = True
        for ci, cr in enumerate(res.cases):
            if cr.error:
                continue
            colour = SERIES[ci % len(SERIES)]
            faded = self.highlight is not None and ci != self.highlight
            alpha = 0.25 if faded else 1.0
            lw = 0.8 if faded else (1.6 if self.highlight == ci else 1.1)
            t = cr.t * (1e9 if units_ns else 1.0)
            for pi, label in enumerate(probes):
                pr = cr.probes.get(label)
                if pr is None:
                    continue
                style = _STYLES[pi % len(_STYLES)]
                tag = f"{label} - {cr.case.label}" if len(res.cases) > 1 else label
                if pr.diff and legs and pr.vp is not None and pr.vn is not None:
                    ax.plot(t, pr.vp, style, color=colour, lw=lw, alpha=alpha, label=f"{tag} P")
                    ax.plot(t, pr.vn, style, color=colour, lw=lw * 0.8, alpha=alpha * 0.8,
                            label=f"{tag} N")
                    ax.plot(t, pr.vcm, ":", color=colour, lw=lw, alpha=alpha, label=f"{tag} Vcm")
                else:
                    ax.plot(t, pr.v, style, color=colour, lw=lw, alpha=alpha,
                            label=tag + (" (Vdiff)" if pr.diff else ""))
                drew = True
        if self.thr_box.isChecked():
            t_ = _T()
            for label in probes:
                thr = self.thresholds.get(label)
                if thr is None or (thr[2] and legs):
                    continue
                for y in thr[:2]:
                    ax.axhline(y, color=t_["warn"], lw=0.8, ls="--", alpha=0.8)
        if not drew:
            self.wave_plot.clear("Tick probes on the left to plot them")
            return
        ax.set_xlabel("Time (ns)")
        ax.set_ylabel("V")
        n_lines = len(ax.get_lines())
        if n_lines <= 16:
            ax.legend(fontsize=7, loc="best")
        style_axes(ax, self.wave_plot.figure)
        self.wave_plot.draw()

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
        from tysa.sim.eye import eye_diagram
        try:
            skip = 0 if res.engine == "live" else min(16, len(pr.v) // cr.spu // 4)
            ed = eye_diagram(pr.v, cr.spu, skip_ui=skip, ui_span=2, max_traces=400)
        except ValueError as e:
            self.eye_plot.clear(str(e))
            return
        ax = self.eye_plot.axes()
        x0, x1, y0, y1 = ed.extent
        counts = np.log1p(ed.counts.astype(float))
        ax.imshow(counts, origin="lower", aspect="auto", extent=(x0, x1, y0, y1),
                  cmap="inferno", interpolation="nearest")
        thr = self.thresholds.get(rx)
        if thr is not None:
            for y in thr[:2]:
                ax.axhline(y, color=_T()["warn"], lw=1.0, ls="--")
        ax.set_xlabel("UI")
        ax.set_ylabel("V" + (" (Vp - Vn)" if pr.diff else ""))
        ax.set_title(f"{rx} - {cr.case.label}", fontsize=9)
        style_axes(ax, self.eye_plot.figure)
        self.eye_plot.draw()

    # --- table --------------------------------------------------------------------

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
        self._row_case: list[int] = []
        labels = [cr.case.label for cr in res.cases]
        for r, row in enumerate(rows):
            self._row_case.append(labels.index(row["Case"]) if row["Case"] in labels else -1)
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
        self.summary.setText(f"{len(res.cases)} run(s), {res.engine}, {res.elapsed_s:.2f} s - "
                             f"{n_pass} pass, {n_fail} fail")

    def _on_table_pick(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.highlight = None
        else:
            ci = self._row_case[rows[0].row()] if rows[0].row() < len(self._row_case) else -1
            self.highlight = ci if ci >= 0 else None
            if self.highlight is not None:
                self.eye_case.setCurrentIndex(self.highlight)
                rx = self.table.item(rows[0].row(), 1)
                if rx is not None:
                    name = rx.text().split(" ")[0]
                    for cand in (f"{name}.die", f"{name}.in", f"{name}.out"):
                        if cand in self.thresholds:
                            self.eye_rx.setCurrentText(cand)
                            break
        self.redraw()

    def _export_csv(self) -> None:
        if self.result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export results", f"{self.result.name}.csv",
                                              "CSV (*.csv)")
        if path:
            Path(path).write_text(self.result.to_csv(), encoding="utf-8")
