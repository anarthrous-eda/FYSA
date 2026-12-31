"""Readouts for the selected physical pins, independent of receiver verdicts."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QLabel, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from fysa.prelayout.metrics import crossings, rise_time
from fysa.prelayout.run import CaseResult
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain


@dataclass(frozen=True)
class PinReading:
    maximum: float
    minimum: float
    rise: float
    overshoot: float
    midpoint: float


def measure_pin(case: CaseResult, ref: str) -> PinReading:
    """Use measured receiver levels where available. Estimate other pins'
    plateaus by the median on either side of their robust mid level.
    """
    v = case.probes[ref].v
    mx, mn = float(np.max(v)), float(np.min(v))
    measured = next((m for m in case.metrics if m.probe == ref), None)
    if measured is not None:
        return PinReading(mx, mn, measured.rise_s, measured.overshoot_v,
                          (measured.low_level_v + measured.high_level_v) * 0.5)
    low, high = np.percentile(v, (5, 95))
    if not high - low > 1e-9:
        return PinReading(mx, mn, math.nan, math.nan, math.nan)
    mid = (low + high) * 0.5
    lo, hi = float(np.median(v[v < mid])), float(np.median(v[v >= mid]))
    return PinReading(mx, mn, rise_time(case.t, v, lo, hi), max(0.0, mx - hi), (lo + hi) * 0.5)


def crossing_delay(case: CaseResult, bid: str, pins: dict[str, PinReading],
                   suffix: str = "") -> float:
    """Median delay between rising midpoints near the model's one-way delay.

    Use matching ends of a pair, a single leg (.p or .n), or a coupled conductor.
    Discard ambiguous matches (ringback) and edges outside the recorded interval.
    """
    start, end = f"{bid}.a{suffix}", f"{bid}.b{suffix}"
    if start not in pins or end not in pins or bid not in case.line_delays_s:
        return math.nan
    mid_a, mid_b = pins[start].midpoint, pins[end].midpoint
    if not math.isfinite(mid_a + mid_b) or case.ui_s <= 0:
        return math.nan
    a = crossings(case.t, case.probes[start].v, mid_a)[0]
    b = crossings(case.t, case.probes[end].v, mid_b)[0]
    expected = a + case.line_delays_s[bid]
    radius = 0.45 * case.ui_s
    left = np.searchsorted(b, np.maximum(a, expected - radius))
    right = np.searchsorted(b, expected + radius)
    valid = right == left + 1
    if not np.any(valid):
        return math.nan
    return float(np.median(b[left[valid]] - a[valid]))


def _fmt(value: float, unit: str) -> str:
    if not math.isfinite(value):
        return "—"
    return f"{value:.4g} {unit}"


class RunLabel(QLabel):
    """Name the run behind a panel's values. Hidden unless there is a choice of runs."""

    def __init__(self) -> None:
        super().__init__()
        self.setWordWrap(True)
        self.setToolTip("These values are from this run only. Choose another run from the "
                        "list beside Inspector, or click its row in Table.")
        themed_style(self, lambda t: f"color: {t['accent']}; font-weight: 600;")
        self.hide()

    def show_run(self, index: int, labels: list[str]) -> None:
        several = len(labels) > 1 and 0 <= index < len(labels)
        self.setText(plain(f"Run {index + 1} of {len(labels)}: {labels[index]}")
                     if several else "")
        self.setVisible(several)


class MeasurementsPanel(QScrollArea):
    """Compare pin voltages on one component or across a multi-probe selection."""

    def __init__(self) -> None:
        super().__init__()
        host = QWidget()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidget(host)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(8)
        self.title = QLabel()
        self.title.setWordWrap(True)
        themed_style(self.title, lambda t: f"font-weight: 600; color: {t['fg_strong']};")
        layout.addWidget(self.title)
        self.run_label = RunLabel()
        layout.addWidget(self.run_label)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        themed_style(self.table, lambda t: (
            f"QTableWidget {{ border: 1px solid {t['gridline']}; border-radius: 3px; }}"
            "QTableWidget::item { padding: 4px 7px; }"
            "QHeaderView::section { padding: 5px; font-weight: 600; }"
        ))
        layout.addWidget(self.table)
        self.delay = QLabel()
        themed_style(self.delay, lambda t: f"color: {t['accent']}; padding: 3px; font-weight: 600;")
        self.delay.setWordWrap(True)
        self.delay.setToolTip(
            "Model delay is the one-way line delay at this sweep point. The measured a → b "
            "value is the median time between unambiguous rising 50% crossings near that delay.")
        layout.addWidget(self.delay)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        themed_style(self.hint, lambda t: f"color: {t['fg_muted']};")
        layout.addWidget(self.hint)
        layout.addStretch()
        self._case: CaseResult | None = None
        self._cache: dict[str, PinReading] = {}
        self.refs: list[str] = []

    def recolour(self, colours: dict[str, str]) -> None:
        for column, pin in enumerate(self.refs, 1):
            item = self.table.horizontalHeaderItem(column)
            if item is not None:
                item.setForeground(QColor(colours.get(pin, self.palette().text().color().name())))

    def show_pins(self, case: CaseResult | None, refs: list[str], bid: str | None,
                  comparing: bool, colours: dict[str, str]) -> None:
        if self._case is not case:
            self._case = case
            self._cache.clear()
        self.refs = list(dict.fromkeys(refs))
        self.delay.hide()
        self.table.setVisible(bool(case and not case.error and self.refs))
        self.hint.setText("")
        if not case or case.error or not self.refs:
            self.title.setText("Run the schematic to measure a signal." if not case else
                               "This run failed. See Messages." if case.error else
                               "Select a component or pin.")
            self.table.clear()
            return
        title = f"{bid}   ·   Pin measurements" if bid else "Selected pins"
        self.title.setText(plain(title + ("   ·   B" if comparing else "")))
        for ref in self.refs:
            if ref not in self._cache:
                self._cache[ref] = measure_pin(case, ref)
        labels = ["Maximum", "Minimum", "Rise 20–80%", "Overshoot"]
        self.table.clear()
        self.table.setColumnCount(len(self.refs) + 1)
        self.table.setRowCount(len(labels))
        self.table.setHorizontalHeaderLabels(["Signal", *self.refs])
        for r, label in enumerate(labels):
            self.table.setItem(r, 0, QTableWidgetItem(label))
        for c, ref in enumerate(self.refs, 1):
            p = self._cache[ref]
            for r, value in enumerate((_fmt(p.maximum, "V"), _fmt(p.minimum, "V"),
                                       _fmt(1e12 * p.rise, "ps"), _fmt(1e3 * p.overshoot, "mV"))):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        self.recolour(colours)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(78)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch if len(self.refs) <= 2
                                    else QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.resizeRowsToContents()
        self.table.setFixedHeight(header.sizeHint().height() + self.table.verticalHeader().length()
                                  + 2 * self.table.frameWidth() + 2
                                  + (self.table.horizontalScrollBar().sizeHint().height()
                                     if len(self.refs) > 2 else 0))
        if bid and bid in case.line_delays_s:
            lines = ["Model delay    " + _fmt(case.line_delays_s[bid] * 1e12, "ps")]
            for ref in self.refs:
                if not ref.startswith(f"{bid}.a"):
                    continue
                suffix = ref.removeprefix(f"{bid}.a")
                if f"{bid}.b{suffix}" in self.refs:
                    measured = crossing_delay(case, bid, self._cache, suffix)
                    lines.append(f"50% crossing    a{suffix} → b{suffix}    "
                                 + _fmt(measured * 1e12, "ps"))
            self.delay.setText(plain("\n".join(lines)))
            self.delay.show()
        prefix = "Pairs show Vp − Vn. " if any(case.probes[r].diff for r in self.refs) else ""
        self.hint.setText(prefix + "Rise and overshoot use receiver levels when available, "
                          "otherwise estimated low and high levels.")
