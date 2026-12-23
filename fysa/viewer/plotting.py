"""Plots in the result tabs: matplotlib on Qt, themed like FYPA's.

FYPA's impedance views (``fypa/viewer/tabs/impedance_views.py``) draw with
``FigureCanvasQTAgg`` under a ``NavigationToolbar2QT`` and style each axes
from the theme (background, spines, ticks, labels); :func:`style_axes`
does the same here.
"""
from __future__ import annotations

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtWidgets import QVBoxLayout, QWidget

from fysa.viewer.fypa_copies.theme import _T

#: Line colours that read on both themes (the tag colours stay for tags).
SERIES = ("#4da6ff", "#ff8c1a", "#5ec27a", "#c77dff", "#ffd23f", "#ff5c8a", "#2ec4b6")


def style_axes(ax, fig) -> None:
    t = _T()
    fig.set_facecolor(t["bg"])
    ax.set_facecolor(t["bg"])
    for spine in ax.spines.values():
        spine.set_color(t["border"])
    ax.tick_params(colors=t["fg"], which="both")
    ax.xaxis.label.set_color(t["fg"])
    ax.yaxis.label.set_color(t["fg"])
    ax.title.set_color(t.get("fg_strong", t["fg"]))
    ax.grid(True, color=t["border"], linewidth=0.5, alpha=0.6)
    leg = ax.get_legend()
    if leg is not None:
        leg.get_frame().set_facecolor(t["bg"])
        leg.get_frame().set_edgecolor(t["border"])
        for txt in leg.get_texts():
            txt.set_color(t["fg"])


class PlotCanvas(QWidget):
    """A figure with FYPA's toolbar; :meth:`axes` gives fresh, styled axes."""

    def __init__(self, parent=None, rows: int = 1, cols: int = 1) -> None:
        super().__init__(parent)
        self.figure = Figure(figsize=(6, 4), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.rows, self.cols = rows, cols
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, 1)
        self.clear()

    def clear(self, message: str = "") -> None:
        self.figure.clear()
        self._axes = [self.figure.add_subplot(self.rows, self.cols, i + 1)
                      for i in range(self.rows * self.cols)]
        for ax in self._axes:
            style_axes(ax, self.figure)
        if message:
            ax = self._axes[0]
            ax.text(0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes,
                    color=_T()["fg_dim"])
        self.canvas.draw_idle()

    def apply_theme(self) -> None:
        # The toolbar tints its icons once, for the theme it is made in.
        old = self.toolbar
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        lay = self.layout()
        if lay is not None:
            lay.replaceWidget(old, self.toolbar)
        old.setParent(None)
        old.deleteLater()
        self.draw()

    def axes(self, i: int = 0):
        return self._axes[i]

    def draw(self) -> None:
        for ax in self._axes:
            style_axes(ax, self.figure)
        self.canvas.draw_idle()
