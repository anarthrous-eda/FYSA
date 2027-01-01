"""The curves of a few IBIS models side by side, in the model list's window.

The switching edge comes first: the speed grades of one output usually share
their I-V curve and differ only in the edge. The I-V curve tells strengths
and voltages apart. For a receiver it is the clamps' curve instead.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fysa.plot_style import DARK, LIGHT, Palette, style_axes
from fysa.prelayout import ibis_curves as curves
from fysa.sim.ibis import Model
from fysa.viewer.fypa_copies.theme import _T, current_theme_mode
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_controls import swatch

#: Models that can be ticked at once; the selected one is drawn as well.
MOST = 4
#: The selected model's colour while it isn't ticked.
SELECTED = MOST


def palette() -> Palette:
    return DARK if current_theme_mode() == "dark" else LIGHT


def colour(slot: int) -> str:
    return palette().colours[slot]


@dataclass(frozen=True, eq=False)
class Shown:
    """One model in the preview; *slot* picks its colour."""
    name: str
    model: Model
    slot: int
    ticked: bool


class CurveGraph(FigureCanvasQTAgg):
    """Lines on one pair of axes, with a cursor that follows the mouse."""

    moved = Signal(object)           # the cursor's x, or None when it leaves

    def __init__(self) -> None:
        self.fig = Figure(layout="constrained")
        super().__init__(self.fig)
        self.setMinimumSize(300, 170)
        self._cursor = None
        self.mpl_connect("motion_notify_event", self._move)
        self.mpl_connect("axes_leave_event", lambda _e: self._place(None))
        self.mpl_connect("figure_leave_event", lambda _e: self._place(None))

    def start(self, title: str, x: str, y: str):
        """Clear the graph. Returns its axes."""
        self.fig.clear()
        self._cursor = None
        p = palette()
        ax = self.fig.add_subplot()
        ax.set_xlabel(x)
        ax.set_ylabel(y)
        ax.set_title(title, loc="left", color=p.text, fontsize=10)
        style_axes(ax, p)
        return ax

    def message(self, text: str) -> None:
        self.fig.clear()
        self._cursor = None
        p = palette()
        self.fig.set_facecolor(p.paper)
        self.fig.text(0.5, 0.5, text, ha="center", va="center", color=p.label, fontsize=9.5)
        self.draw_idle()

    def _move(self, ev) -> None:
        self._place(ev.xdata if ev.inaxes else None)

    def _place(self, x: float | None) -> None:
        if not self.fig.axes or (x is None and self._cursor is None):
            return
        if self._cursor is None:
            ax = self.fig.axes[0]
            self._cursor = ax.axvline(x, color=palette().label, linewidth=0.8)
        elif x is None:
            self._cursor.remove()
            self._cursor = None
        else:
            self._cursor.set_xdata([x, x])
        self.draw_idle()
        self.moved.emit(x)


class IbisPreview(QWidget):
    """Graphs of the models given to :meth:`show_models`, and a table of them."""

    removed = Signal(str)            # a ticked model's ✕

    COLS = ("Comparing", "Output R", "Rise", "Fall", "C_comp", "At cursor", "")

    def __init__(self, *, receiver: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._receiver = receiver
        self._shown: list[Shown] = []
        self._edges: list[curves.Edge | None] = []
        self._pins: list[list[curves.PinCurve]] = []
        self.tabs = QTabWidget()
        self.edge_graph, self.edge_note = CurveGraph(), QLabel()
        self.iv_graph, self.iv_note = CurveGraph(), QLabel()
        for graph, note, title in ((self.edge_graph, self.edge_note, "Switching edge"),
                                   (self.iv_graph, self.iv_note, "I-V curve")):
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(0)
            box.addWidget(graph, 1)
            note.setWordWrap(True)
            note.setContentsMargins(6, 3, 6, 3)
            box.addWidget(note)
            self.tabs.addTab(page, title)
        self.direction = QComboBox()
        self.direction.addItems(["Rising", "Falling"])
        self.direction.setAccessibleName("Edge shown")
        self.direction.currentIndexChanged.connect(self._draw_edges)
        self.tabs.setCornerWidget(self.direction)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(list(self.COLS))
        for c, tip in ((1, "Output resistance, the mean of the pull-up's and the pull-down's"),
                       (2, "10-90 % rise time from the file's [Ramp]"),
                       (3, "10-90 % fall time from the file's [Ramp]"),
                       (5, "The value under the mouse on the graph")):
            head = self.table.horizontalHeaderItem(c)
            if head is not None:
                head.setToolTip(plain(tip))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setIconSize(QSize(18, 12))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        for label in (self.hint, self.edge_note, self.iv_note):
            label.setStyleSheet(f"color: {_T()['fg_dim']};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(self.table)
        lay.addWidget(self.hint)
        self.edge_graph.moved.connect(self._read_edge)
        self.iv_graph.moved.connect(self._read_iv)
        if receiver:
            self.tabs.setCurrentIndex(1)
        self.show_models([])

    def show_models(self, shown: list[Shown]) -> None:
        self._shown = list(shown)
        self._fill()
        self._draw_edges()
        self._draw_iv()
        ticked = sum(s.ticked for s in shown)
        self.hint.setText(plain(f"Tick up to {MOST} models to compare them." if ticked < MOST
                                else f"{MOST} models are ticked, the most that can be compared."))

    def _tab_changed(self, index: int) -> None:
        self.direction.setVisible(index == 0)
        self._clear_cursor()

    # --- the table ----------------------------------------------------------------

    def _fill(self) -> None:
        t = self.table
        t.setRowCount(0)             # drops the old rows' buttons
        t.setRowCount(len(self._shown))

        def val(x: float | None, scale: float, spec: str, unit: str) -> str:
            return "-" if x is None else f"{x * scale:{spec}} {unit}"
        for r, s in enumerate(self._shown):
            n = curves.numbers(s.model)
            name = QTableWidgetItem(QIcon(swatch(colour(s.slot))), s.name)
            name.setToolTip(plain(s.name))
            t.setItem(r, 0, name)
            for c, text in enumerate((val(n.r_out, 1, ".1f", "Ω"), val(n.t_rise, 1e9, ".2f", "ns"),
                                      val(n.t_fall, 1e9, ".2f", "ns"),
                                      val(n.c_comp, 1e12, ".2f", "pF"), ""), start=1):
                t.setItem(r, c, QTableWidgetItem(text))
            if s.ticked:
                b = QToolButton()
                b.setText("✕")
                b.setAutoRaise(True)
                b.setToolTip("Stop comparing this model")
                b.setAccessibleName(f"Stop comparing {s.name}")
                b.clicked.connect(lambda _on=False, n=s.name: self.removed.emit(n))
                t.setCellWidget(r, 6, b)
        for c in range(1, 5):
            t.resizeColumnToContents(c)
        t.setColumnWidth(5, t.fontMetrics().horizontalAdvance("-000 / -000 mA") + 14)
        t.setColumnWidth(6, 30)
        t.setFixedHeight(t.horizontalHeader().sizeHint().height() + 2 * t.frameWidth()
                         + sum(t.rowHeight(r) for r in range(t.rowCount())))
        t.setVisible(bool(self._shown))

    def _clear_cursor(self) -> None:
        for r in range(self.table.rowCount()):
            self._at_cursor(r, "")

    def _at_cursor(self, row: int, text: str) -> None:
        item = self.table.item(row, 5)
        if item is not None:
            item.setText(text)

    def _read_edge(self, x: float | None) -> None:
        for r, e in enumerate(self._edges):
            self._at_cursor(r, "" if x is None or e is None else
                            f"{np.interp(x * 1e-9, e.t, e.v):.2f} V")

    def _read_iv(self, x: float | None) -> None:
        for r, pins in enumerate(self._pins):
            at = [] if x is None else [
                # Leakage reads as 0, not as 3.5e-06.
                f"{round(float(np.interp(x, c.v, c.i)) * 1e3, 2) + 0.0:.3g}"
                for c in pins if c.v[0] <= x <= c.v[-1]]
            self._at_cursor(r, " / ".join(at) + " mA" if at else "")

    # --- the graphs ---------------------------------------------------------------

    def _draw_edges(self, _index: int = 0) -> None:
        rising = self.direction.currentIndex() == 0
        self._clear_cursor()
        self._edges = [curves.edge(s.model, rising) for s in self._shown]
        drawn = [(s, e) for s, e in zip(self._shown, self._edges, strict=True) if e is not None]
        ramps = any(e.ramp for _, e in drawn)
        self.edge_note.setText("A dashed line is a straight edge from [Ramp]: that model has "
                               "no V-t table for it." if ramps else "")
        self.edge_note.setVisible(ramps)
        if not drawn:
            self.edge_graph.message("No switching edge in this model." if self._shown else
                                    "Select a model to see its curves.")
            return
        loads = {e.load for _, e in drawn}
        what = "Rising" if rising else "Falling"
        ax = self.edge_graph.start(
            f"{what} edge, driving {loads.pop()}" if len(loads) == 1 else
            f"{what} edge, each driving its file's own test load", "Time (ns)", "Output (V)")
        end = max(e.settled for _, e in drawn) * 1e9 * 1.1 or 1.0
        for s, e in drawn:
            # Held at its last value to the end of the axis.
            ax.plot([*(e.t * 1e9), max(end, e.t[-1] * 1e9)], [*e.v, e.v[-1]],
                    color=colour(s.slot), linewidth=2.0, linestyle="--" if e.ramp else "-")
        ax.set_xlim(0.0, end)
        self.edge_graph.draw_idle()

    def _draw_iv(self) -> None:
        self._clear_cursor()
        # Clamps where nothing here drives: a receiver's pin, or only inputs.
        pins = [[] if self._receiver else curves.output_curves(s.model) for s in self._shown]
        clamps = not any(pins)
        if clamps:
            pins = [curves.clamp_curves(s.model) for s in self._shown]
        self._pins = pins
        if not any(pins):
            self.iv_note.hide()
            self.iv_graph.message("No I-V curve in this model." if self._shown else
                                  "Select a model to see its curves.")
            return
        ax = self.iv_graph.start("Clamp current against pin voltage" if clamps else
                                 "Output current against pin voltage",
                                 "Pin voltage (V)", "Current into pin (mA)")
        p = palette()
        ax.axhline(0.0, color=p.label, linewidth=0.8)
        alike = [g for g in curves.groups(pins) if len(g) > 1]
        for g in curves.groups(pins):
            for k, row in enumerate(g):
                for c in pins[row]:
                    # The same curve several times: each narrower than the one below.
                    ax.plot(c.v, c.i * 1e3, color=colour(self._shown[row].slot),
                            linewidth=2.0 + 2.5 * (len(g) - 1 - k))
        if not clamps:
            ax.margins(y=0.16)
            for kind, text, x, y, ha, va in (
                    ("low", "Driving low (pull-down)", 0.99, 0.97, "right", "top"),
                    ("high", "Driving high (pull-up)", 0.01, 0.03, "left", "bottom")):
                if any(c.kind == kind for cs in pins for c in cs):
                    ax.text(x, y, text, transform=ax.transAxes, ha=ha, va=va, color=p.label,
                            fontsize=8.5)
        every = len(alike) == 1 and len(alike[0]) == len(pins)
        part = f"within {curves.SAME * 100:g} %"
        self.iv_note.setText(
            f"These models have the same I-V curve ({part})."
            + ("" if clamps else " Compare their switching edges.") if every else
            f"Lines drawn inside each other are the same curve ({part}).")
        self.iv_note.setVisible(bool(alike))
        self.iv_graph.draw_idle()
