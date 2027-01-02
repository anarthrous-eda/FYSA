"""FYSA graph workbench shared by the board and pre-layout editors."""
from __future__ import annotations

import csv
import math
from functools import partial

import numpy as np
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.layout_engine import ConstrainedLayoutEngine
from matplotlib.lines import Line2D
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QMenu, QMessageBox, QScrollArea,
    QSizePolicy, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from fysa.atomic_write import replacing
from fysa.plot_style import DARK, FIELD_MAP_NAMES, FIELD_MAPS, LIGHT, draw_eye, draw_mask, style_axes
from fysa.spreadsheet import excel_text
from fysa.viewer import prefs
from fysa.viewer.fypa_copies.theme import _T, current_theme_mode
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_controls import (
    CursorButton, ElidedLabel, GraphCanvas, Inspector, RouteStrip, TraceGestures, ramp_icon,
    swatch, tool_icon,
)
from fysa.viewer.plot_data import Grid, Point, Trace, quantity


#: Behind the stretches of a graph that are marked: on light, and on dark.
HIGHLIGHT = ("#f2b600", "#ffd83d")


class LaneLayout(ConstrainedLayoutEngine):
    """Constrained layout that is only worked out again when it can change.

    Measuring every tick label takes about half of a redraw. Hiding or showing a
    trace usually leaves the margins alone: same size, limits and labels."""

    def __init__(self) -> None:
        super().__init__()
        self.lanes = False           # only plain line plots, never images or colour bars
        self._key: tuple | None = None
        self._boxes: list = []

    def execute(self, fig) -> None:
        if not self.lanes:
            self._key = None
            super().execute(fig)
            return
        key = (*fig.bbox.size, fig.dpi, *(
            (ax.get_xscale(), ax.get_yscale(), ax.get_xlim(), ax.get_ylim(), ax.get_xlabel(),
             ax.get_ylabel(), bool(ax.get_title(loc="left"))) for ax in fig.axes))
        if key == self._key:
            for ax, box in zip(fig.axes, self._boxes, strict=True):
                # set_position() would take the axes out of the layout for good.
                ax._set_position(box, which="original")
            return
        super().execute(fig)
        self._key = key
        self._boxes = [ax.get_position(original=True).frozen() for ax in fig.axes]


class PlotCanvas(QWidget):
    """The same navigation, measurements and trace selection on every plot."""

    probe = Signal(float)
    probeLeft = Signal()
    trace_hovered = Signal(int)  # index into traces, or -1 on leave
    trace_double_clicked = Signal(int)
    trace_style_requested = Signal(int)
    traces_changed = Signal()
    PAGE = 4

    def __init__(self, parent=None, *, whatif: bool = False) -> None:
        super().__init__(parent)
        self._whatif = whatif
        self._quantity = partial(quantity, digits=4, voltage_unit="auto") if whatif else partial(quantity)
        self._hover_index = -1
        self.setObjectName("workbench")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(255, 175)
        self._layout = LaneLayout()
        self.figure = Figure(figsize=(6, 4), layout=self._layout)
        self.canvas = GraphCanvas(self.figure, self._paint)
        self.nav = NavigationToolbar2QT(self.canvas, self, coordinates=False)
        self.nav.hide()
        self._quick_zoom = False
        self._zoom_press = None
        self._mode = current_theme_mode()
        self._split_choice: bool | None = None
        self._field_limits = None
        self._options: dict[str, bool] = {}
        self._axes: list = []
        self._key_traces: list[Trace] = []
        self._setup()
        self._style()
        self.clear()
        for event, slot in (("motion_notify_event", self._move), ("button_press_event", self._press),
                            ("button_release_event", self._release), ("axes_leave_event", self._leave),
                            ("figure_leave_event", self._leave), ("key_press_event", self._key)):
            self.canvas.mpl_connect(event, slot)
        self.canvas.mpl_connect("draw_event", lambda _event: self.strip.update())

    @property
    def colours(self):
        return DARK if self._mode == "dark" else LIGHT

    @property
    def cursors(self) -> list[Point]:
        return self._points if self.dual.isChecked() else self._points[:1]

    @property
    def current(self) -> Point:
        return self._points[self.active]

    @property
    def visible(self) -> list[Trace]:
        return [s for i, s in enumerate(self.traces) if i not in self.hidden]

    @property
    def series(self) -> list:
        return self.grids or self.visible

    def apply_theme(self) -> None:
        """Refresh the workbench in place when FYSA changes brightness or colour scheme."""
        previous = self._mode
        self._mode = current_theme_mode()
        self._style()
        if self._mode != previous:
            if self.traces:
                self._lines(keep=True)
            else:
                self._restyle()
                self._read()

    def axes(self, i: int = 0):
        return self._axes[i]

    def _setup(self) -> None:
        self.title = ElidedLabel()
        self.title.setObjectName("chartTitle")
        self.tools = QToolBar()
        self._more_traces: QAction | None = None
        self.key = QToolBar()
        self.key.setObjectName("traceKey")
        self._gestures = TraceGestures(self.key) if self._whatif else None
        if self._gestures:
            self._gestures.hovered.connect(self._hover)
            self._gestures.clicking.connect(self._remember_click)
            self._gestures.solo.connect(self._solo_click)
            self._gestures.style_requested.connect(self.trace_style_requested)
        for bar in (self.tools, self.key):
            bar.setIconSize(QSize(17, 17))
            bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            bar.setMinimumHeight(28)     # taller where the font needs it
        self.split = self.tools.addAction("Split traces")
        self.split.setCheckable(True)
        self.split.setToolTip("Give visible traces separate axes with a shared cursor")
        self.split.triggered.connect(self._split)
        self.dual = self.tools.addAction("Cursors" if self._whatif else "A/B")
        self.dual.setCheckable(True)
        self.dual.setToolTip("Measure the difference between two cursors")
        self.dual.triggered.connect(self._dual)
        self._icons = []
        for icon, tip, slot in (("minus", "Zoom out", partial(self._zoom, 2.0)),
                                ("plus", "Zoom in at cursor", partial(self._zoom, 0.5)),
                                ("fit", "Fit graph", self.nav.home)):
            action = self.tools.addAction("")
            action.setToolTip(plain(tip))
            action.triggered.connect(slot)
            self._icons.append((icon, action))
        self.panel = QToolButton()
        self.panel.setText("Plot settings" if self._whatif else "Inspector")
        self.panel.setAccessibleName(self.panel.text())
        self.panel.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.panel.setToolTip("Cursor measurements, peaks, feature jumps and trace selection")
        self.panel.setCheckable(True)
        self.panel.clicked.connect(self._inspect)
        self.more = QToolButton()
        self.more.setText("•••")
        self.more.setAccessibleName("Graph actions")
        self.more.setToolTip("Pan, zoom, navigation history and export")
        menu = QMenu(self.more)
        menu.addAction("Copy graph with cursors", self._copy)
        self.csv_action = menu.addAction("Export data as CSV…", self._export)
        menu.addSeparator()
        self.box_zoom = None
        for action in self.nav.actions():
            if self._whatif and action.text() == "Zoom":
                # Share the actual Matplotlib action with the menu, including
                # its checked state, rubber band and Back / Forward history.
                self.box_zoom = action
                action.setToolTip(plain("Box zoom (Z). Drag a rectangle to zoom. "
                                        "Ctrl+drag for one zoom. Esc cancels."))
                action.triggered.connect(lambda: self.canvas.setFocus())
                self.tools.addAction(action)
                self._icons.append(("box_zoom", action))
            if action.text() == "Save":
                menu.addAction("Save graph…", self._save)
            else:
                # Matplotlib's built-in icons are tinted only at construction.
                # Keep its navigation actions and history across live theme changes.
                action.setIconVisibleInMenu(False)
                menu.addAction(action)
        # TextBesideIcon reserves space for text even on an empty action.
        for icon, action in self._icons:
            button = self.tools.widgetForAction(action)
            if isinstance(button, QToolButton):
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                button.setAccessibleName("Box zoom" if icon == "box_zoom" else action.toolTip())
        self.more.setMenu(menu)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.nav.actionTriggered.connect(self._nav_mode)
        header = QHBoxLayout()
        header.setContentsMargins(8, 0, 4, 0)
        header.setSpacing(3)
        header.addWidget(self.title, 1)
        self._header = header
        header.addWidget(self.tools)
        header.addWidget(self.panel)
        header.addWidget(self.more)

        self.strip = RouteStrip(self)
        self.strip.picked.connect(self._landmark)
        self.area = QScrollArea()
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setWidget(self.canvas)
        self.inspector = Inspector(styles=self._whatif)
        self.inspector.style_requested.connect(self.trace_style_requested)
        self.inspector.extrema.connect(self.jump)
        self.inspector.toggled.connect(self._toggle)
        self.inspector.landmark.connect(self._landmark)
        self.inspector.signal_box.activated.connect(self._signal_picked)
        graphs = QVBoxLayout()
        graphs.setSpacing(0)
        graphs.addWidget(self.area, 1)
        graphs.addWidget(self.strip)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addLayout(graphs, 1)
        body.addWidget(self.inspector)
        self.footer = QWidget()
        self.footer.setObjectName("readout")
        row = QHBoxLayout(self.footer)
        row.setContentsMargins(4, 2, 5, 2)
        row.setSpacing(4)
        self.buttons = []
        for k, letter in enumerate("AB"):
            b = CursorButton(letter, partial(self._select, k), partial(self._menu, k))
            self.buttons.append(b)
            row.addWidget(b)
        self.readout = ElidedLabel()
        row.addWidget(self.readout, 1)
        self.pin = QToolButton()
        self.pin.setText("Pin")
        self.pin.setToolTip("Freeze the active cursor. Click on the plot to reposition it.")
        self.pin.setCheckable(True)
        self.pin.clicked.connect(self._pin)
        row.addWidget(self.pin)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(0)
        box.addLayout(header)
        box.addWidget(self.key)
        box.addLayout(body, 1)
        box.addWidget(self.footer)
        self.compact = False

    def _style(self) -> None:
        p, t = self.colours, _T()
        self.setStyleSheet(f"""
        QWidget#workbench, QToolBar {{ color:{p.text}; background:{p.paper}; border:0; }}
        QWidget#measurements, QWidget#readout {{ background:{t['bg']}; border:0; }}
        QWidget#readout {{ border-top:1px solid {t['border']}; }}
        QWidget#measurements {{ border-left:1px solid {t['border']}; }}
        QToolBar {{ spacing:2px; padding:0 3px; }}
        QLabel {{ background:transparent; color:{p.label}; }}
        QLabel#heading, QLabel#chartTitle {{ color:{p.text}; font-weight:600; }}
        QToolButton {{ background:transparent; color:{p.text}; border:1px solid transparent;
                       border-radius:4px; padding:3px 5px; }}
        QToolButton:checked {{ background:{t['bg_selection']}; color:{t['fg_strong']}; }}
        QToolButton:hover {{ background:{t['bg_hover_strong']}; }}
        QToolButton:focus {{ border-color:{p.colours[0]}; }}
        QToolButton:disabled {{ color:{t['fg_dim']}; }}
        QToolBar#traceKey QToolButton:checked {{ background:transparent; color:{p.text}; }}
        QToolBar#traceKey QToolButton:!checked {{ color:{p.label}; }}
        QToolBar#traceKey QToolButton:hover,
        QToolBar#traceKey QToolButton[traceHovered="true"] {{ background:{t['bg_hover_strong']}; }}
        QToolBar#traceKey QToolButton:disabled {{ color:{p.label}; }}
        QToolBar#traceKey QToolButton#option:checked {{ background:{t['bg_selection']};
                                                      color:{t['fg_strong']}; }}
        QToolBar#traceKey QToolButton#issue {{ color:{p.colours[1]}; border-color:{p.grid}; }}
        QWidget#measurements QToolButton {{ border-color:{p.grid}; padding:3px; }}
        QWidget#measurements QLabel#heading {{ color:{p.text}; margin-top:3px; }}
        QToolButton::menu-button {{ width:14px; border:none; }}
        """)
        self.more.setStyleSheet("QToolButton::menu-indicator {image:none; width:0;}")
        for button in self.buttons:
            button.setStyleSheet("QToolButton { padding-right: 17px; }")
        for name, action in self._icons:
            action.setIcon(tool_icon(name, p.label))
        self.split.setIcon(tool_icon("split", p.label))
        self.panel.setIcon(tool_icon("panel", p.label))
        self.panel.setIconSize(QSize(16, 16))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._width()

    def _width(self) -> None:
        self.compact = self.width() < 565
        self.panel.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if self.compact
                                      else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        split_button = self.tools.widgetForAction(self.split)
        if isinstance(split_button, QToolButton):
            split_button.setToolButtonStyle(self.panel.toolButtonStyle())
        self.split.setText("" if self.compact else "Split traces")
        self.split.setToolTip("Split traces into synchronised plots")
        self.inspector.setFixedWidth(max(190, min(self.width() // 3, 236)))
        self.tools.setMaximumWidth(max(78, self.width() - (115 if self.compact else 235)))
        if self._axes:
            self._read()

    def _inspect(self, opened: bool) -> None:
        self.inspector.setVisible(opened)
        if self._more_traces is not None:       # the open panel already lists them all
            self._more_traces.setVisible(not opened)
        self._width()
        self._read()

    def _nav_mode(self) -> None:
        self.more.setText("Pan" if self.nav.mode.name == "PAN" else
                          "Zoom" if not self._whatif and self.nav.mode.name == "ZOOM" else "•••")

    def _stop_nav(self) -> None:
        if self._zoom_press is not None:
            # Releasing at the start point cancels a drag and clears the
            # rubber band, including when a Live run replaces the axes.
            self.nav.release_zoom(self._zoom_press)
            self._zoom_press = None
        self._quick_zoom = False
        if self.nav.mode.name == "PAN":
            self.nav.pan()
        elif self.nav.mode.name == "ZOOM":
            self.nav.zoom()
        self._nav_mode()

    def _new_axes(self, n: int = 1, *, lanes: bool = False) -> None:
        """Start again with *n* empty axes. Those of the last line plot are
        emptied rather than replaced, which is several times faster."""
        self._stop_nav()
        if (lanes and self._layout.lanes and n == len(self._axes)
                and all(ax.get_xscale() == ax.get_yscale() == "linear" for ax in self._axes)):
            for ax in self._axes:
                for artist in (*ax.lines, *ax.patches, *ax.collections, *ax.texts):
                    artist.remove()
                ax.set_title("", loc="left")
                ax.relim()
            for ax in self._axes:
                ax.autoscale(True)
        else:
            self.figure.clear()
            axes = self.figure.subplots(n, 1, sharex=True, squeeze=False)
            self._axes = list(axes[:, 0])
        self._layout.lanes = lanes
        self.nav.update()
        self.canvas.setMinimumHeight(n * 110 + 30 if n > 1 else 124)
        self.area.verticalScrollBar().setValue(0)

    def _reset(self) -> None:
        for button in self.buttons:
            button.menu().close()
        if getattr(self, "route", None):
            self.probeLeft.emit()
        self._points = [Point(0, 0), Point(0, 0)]
        self._jumps: dict[int, tuple[Trace | Grid, bool]] = {}
        self.active = 0
        self._dragging = False
        self._present = False
        self.traces: list[Trace] = []
        self.hidden: set[int] = set()
        self._solo: tuple[int, set[int], int] | None = None
        self._before_click: tuple | None = None
        self._trace_lines: dict[int, Line2D] = {}
        self._highlighted: set[int] = set()
        self._hover(-1)
        self.grids: list[Grid] = []
        self.landmarks: list[tuple[str, float]] = []
        self.metrics: list[str] = []
        self.route: list = []
        self.first_layer = ""
        self.band = None
        self.highlight: list[tuple[float, float]] = []
        self._highlight_patches: list = []
        self.levels: list = []
        self.vertical: list = []
        self.layers: dict[str, list] = {}
        self._groups: list[list[Trace]] = []
        self._page = 0
        self._colourbar = None
        self._field_image = None
        self._fill = None
        self._image_key = ""
        self._custom_xlim = None
        self._axes_title = ""
        self._message = ""
        self._unit = self._xunit = ""
        self.pin.setChecked(False)
        self.strip.hide()

    def _clear_key(self, keep: int = 0) -> None:
        """Empty the legend, apart from its first *keep* buttons."""
        for action in self.key.actions()[keep:]:
            self.key.removeAction(action)
            action.deleteLater()
        self._more_traces = None
        if not keep:
            self._key_traces = []

    def clear(self, message: str = "") -> None:
        self._reset()
        self._new_axes()
        self._message = message
        self._clear_key()
        self.title.display("")
        self.readout.display("")
        self.footer.hide()
        self.key.hide()
        self.tools.hide()
        self.more.hide()
        self.panel.hide()
        self.inspector.hide()
        self._restyle()
        self.traces_changed.emit()

    def _begin(self, title, x_label, x_unit, y_label, unit, metrics, landmarks) -> None:
        self._reset()
        self.title.display(title)
        self._axes_title = title
        self._x_label, self._xunit = x_label, x_unit
        self._y_label, self._unit = y_label, unit
        self.metrics = list(metrics)
        self.landmarks = list(landmarks)
        self.footer.show()
        self.key.show()
        self.tools.show()
        self.more.show()
        self.panel.show()
        self.inspector.setVisible(self.panel.isChecked())
        self.split.setVisible(False)
        self._present = True

    def set_traces(self, title, traces, *, y_label, unit, x_label="Time", x_unit="ns",
                   metrics=(), landmarks=(), route=(), band=None, levels=(), vertical=(),
                   xlim=None, split=False, separate_scales=False, spectrum=False,
                   highlight=()) -> None:
        traces = [t for t in traces if len(t.x)]
        if not traces:
            self.clear("No samples for this selection.")
            return
        self._begin(title, x_label, x_unit, y_label, unit, metrics, landmarks)
        self.traces = traces
        self.route = list(route)
        self.first_layer = next((s.layer for s in self.route if s.kind != "via"), "")
        self.strip.setVisible(bool(self.route))
        self.band = band
        self.highlight = list(highlight)
        self.levels = list(levels)
        self.vertical = list(vertical)
        self._custom_xlim = xlim
        self._independent = separate_scales
        self._spectrum = spectrum
        self.split.setVisible(len(traces) > 1)
        self.split.setChecked(split if self._split_choice is None else self._split_choice)
        self._lines()

    def set_highlight(self, spans) -> None:
        """Mark the stretches *spans* of the x axis, ``(from, to)`` each, in
        place of those marked now. The zoom and the cursors stay."""
        self.highlight = list(spans)
        for patch in self._highlight_patches:
            patch.remove()
        self._draw_highlight()
        self.canvas.draw_idle()

    def _draw_highlight(self) -> None:
        colour = HIGHLIGHT[self._mode == "dark"]
        # The outline keeps a stretch narrower than a pixel in sight.
        self._highlight_patches = [
            ax.axvspan(a, b, facecolor=(colour, 0.24), edgecolor=(colour, 0.6), lw=1.0, zorder=0.6)
            for ax in self._axes for a, b in self.highlight]

    def follow_title(self, button: QWidget) -> None:
        """Put *button* straight after the title instead of leaving a gap between them."""
        self.title.hug = True
        self.title.display(self.title._full)
        self._header.setStretchFactor(self.title, 1000)      # the title gets its width first
        self._header.insertWidget(1, button)
        self._header.insertStretch(2, 1)

    def swap_traces(self, title: str, traces: list[Trace], hidden: set[int]) -> None:
        """Plot another choice of the same traces, keeping the zoom and cursors."""
        self.title.display(title)
        self._axes_title = title
        self.traces = traces
        self.hidden = hidden if len(hidden) < len(traces) else set()
        self._solo = None
        self._before_click = None
        self._jumps.clear()
        self.split.setVisible(len(traces) > 1)
        self._lines(keep=True)

    def _lines(self, keep: bool = False) -> None:
        xlim = self.axes().get_xlim() if keep else None
        shown = self.visible
        split = self.split.isChecked() and len(shown) > 1
        self._page = min(self._page, (len(shown) - 1) // self.PAGE)
        start = self._page * self.PAGE
        groups = [[s] for s in shown[start:start + self.PAGE]] if split else [shown]
        self._groups = groups
        self._hover(-1)
        self.set_hovered_traces([])
        self._trace_lines.clear()
        indices = {tr: i for i, tr in enumerate(self.traces)} if self._whatif else {}
        self._new_axes(len(groups), lanes=not self._spectrum)
        palette = self.colours
        self._draw_highlight()
        for ax, traces in zip(self._axes, groups, strict=True):
            if self.band and self._options.get("target", True):
                lo, hi, _label = self.band
                ax.axhspan(lo, hi, facecolor=palette.colours[3], alpha=0.10)
                for y in lo, hi:
                    ax.axhline(y, lw=0.85, color=palette.colours[3], alpha=0.72, ls="--")
            for y in self.levels:
                ax.axhline(y, color=palette.colours[1], lw=0.9, ls="--")
            self._draw_voltage_limits(ax, traces)
            if self._options.get("references", True):
                for x, _name in self.vertical:
                    ax.axvline(x, color=palette.colours[2], lw=1, ls=":")
            for tr in traces:
                colour = self._colour(tr)
                if self._spectrum:
                    self._harmonics(ax, tr, colour)
                else:
                    x, y = tr.coordinates()
                    line, = ax.plot(x, y, ls=tr.line_style, color=colour, label=tr.name,
                                    alpha=tr.alpha, lw=tr.line_width,
                                    zorder=4 if tr.emphasis else 3)
                    if self._whatif:
                        self._trace_lines[indices[tr]] = line
            if split:
                self._lane_title(ax, traces[0])
            ax.set_ylabel(self._unit if split else f"{self._y_label} ({self._unit})")
            ax.margins(x=0.013, y=0.10)
        if split and not self._independent:
            limits = [a.get_ylim() for a in self._axes]
            for ax in self._axes:
                ax.set_ylim(min(v[0] for v in limits), max(v[1] for v in limits))
        if self._custom_xlim is not None:
            self.axes().set_xlim(*self._custom_xlim)
        self._axes[-1].set_xlabel(f"{self._x_label} ({self._xunit})")
        if xlim is not None and not np.allclose(xlim, self.axes().get_xlim()):
            self.nav.push_current()
            self.axes().set_xlim(*xlim)
            self.nav.push_current()
        self._ready(initial=not keep)
        self.traces_changed.emit()

    def _draw_voltage_limits(self, ax, traces: list[Trace]) -> None:
        """Draw each visible receiver limit once, including in split and solo views."""
        levels: dict[float, set[str]] = {}
        for tr in traces:
            for label, value in tr.voltage_limits:
                levels.setdefault(value, set()).add(label)
        red = "#ff666c" if self._mode == "dark" else "#bc2031"
        for value, labels in levels.items():
            name = ", ".join(sorted(labels))
            ax.axhline(value, color=red, lw=1.15, ls="--", label=name)
            # Move the labels to the outside of the input range. With many
            # different receivers, leave the detail in the Receivers panel.
            if len(levels) <= 2:
                if len(labels) > 1:
                    sides = {s.rsplit(" ", 1)[-1] for s in labels}
                    name = "VIN " + "/".join(sorted(sides))
                ax.text(0.994, value, f"{name}  {value:.4g} V", transform=ax.get_yaxis_transform(),
                        color=red, ha="right", va="top" if name.endswith("min") else "bottom",
                        fontsize=8, clip_on=True, zorder=5,
                        bbox={"facecolor": self.colours.paper, "alpha": 0.9, "edgecolor": "none",
                              "pad": 0.6})

    def _harmonics(self, ax, tr, colour) -> None:
        # A zero bin needs a display floor on a logarithmic axis. Never
        # substitute the display value in the readout, searches or CSV.
        positive = tr.y[np.isfinite(tr.y) & (tr.y > 0)]
        top = float(positive.max()) if positive.size else 1.0
        floor = float(positive.min()) if positive.size else 1e-9
        if len(positive) != len(tr.y):
            floor = min(floor, 1e-9)
        self._floor = min(floor, top / 10)
        if not self._options.get("full", False):
            self._floor = max(self._floor, top * 1e-4)
        ax.set_yscale("log")
        mask = tr.y >= self._floor
        ax.vlines(tr.x[mask], self._floor, tr.y[mask], colors=colour, linewidths=1)
        ax.plot(tr.x, np.where(mask, tr.y, np.nan), ".", color=colour, ms=5, label=tr.name)
        ax.set_xlim(tr.x[0] * 0.75, tr.x[-1] + 0.25 * tr.x[0])
        ax.set_ylim(self._floor * 0.9, top * 2)

    def _lane_title(self, ax, tr: Trace) -> None:
        name = tr.name if len(tr.name) <= 40 else tr.name[:18] + "…" + tr.name[-20:]
        ax.set_title(name, loc="left", color=self._colour(tr), fontsize=8.5, pad=3)

    def _colour(self, tr: Trace) -> str:
        return tr.ink(self.colours.colours)

    def trace_colour(self, index: int) -> str:
        """Look up a trace by its original index, including hidden traces."""
        return self._colour(self.traces[index])

    def restyle_trace(self, index: int) -> None:
        """Refresh one trace in place, preserving axes, zoom history and cursor positions."""
        tr = self.traces[index]
        self._hover(-1)
        self.set_hovered_traces([])
        line = self._trace_lines.get(index)
        if line is not None:
            line.set_color(self._colour(tr))
            line.set_linewidth(tr.line_width)
            line.set_linestyle(tr.line_style)
            if self.split.isChecked() and len(self.visible) > 1:
                self._lane_title(line.axes, tr)
        self._build_key()
        self._read()
        self.canvas.draw_idle()
        self.traces_changed.emit()

    def _hit_trace(self, ev) -> int:
        if self.nav.mode or ev.inaxes not in self._axes or ev.xdata is None or ev.ydata is None:
            return -1
        ax = ev.inaxes
        sx = ax.bbox.width / abs(np.ptp(ax.get_xlim()))
        sy = ax.bbox.height / abs(np.ptp(ax.get_ylim()))
        best, distance = -1, 6.0 * self.canvas.device_pixel_ratio
        for index, line in self._trace_lines.items():
            if line.axes is ax:
                d = self.traces[index].distance_px(ev.xdata, ev.ydata, sx, sy, distance)
                if d <= distance:  # prefer the last (topmost) trace at a crossing
                    best, distance = index, d
        return best

    def _hover(self, index: int) -> None:
        if self._hover_index != index:
            self._hover_index = index
            self.set_hovered_traces([index] if index >= 0 else [])
            self.trace_hovered.emit(index)

    def set_hovered_traces(self, indices: list[int]) -> None:
        """Link pins and signals to the legend without painting over the waveforms."""
        shown = self._trace_lines.keys() & set(indices)
        changed = self._highlighted ^ shown
        if not changed:
            return
        self._highlighted = shown
        for action in self.key.actions():
            button = self.key.widgetForAction(action)
            if button is None:
                continue
            index = button.property("traceIndex")
            if index in changed:
                button.setProperty("traceHovered", index in shown)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()

    def _remember_click(self, index: int) -> None:
        self._before_click = (index, set(self.hidden), self._page, self._solo, dict(self._jumps))

    def _solo_click(self, index: int) -> None:
        """A double click's first click has already hidden or shown the trace. Undo that."""
        if self._before_click and self._before_click[0] == index:
            _, self.hidden, self._page, self._solo, self._jumps = self._before_click
        self._before_click = None
        self.solo_trace(index)

    def solo_trace(self, index: int) -> None:
        """Solo or restore without losing the previous split page or hidden traces."""
        if not 0 <= index < len(self.traces):
            return
        if self._solo and self._solo[0] == index:
            _, self.hidden, self._page = self._solo
            self._solo = None
        else:
            _, hidden, page = self._solo or (index, self.hidden, self._page)
            self._solo = (index, hidden, page)
            self.hidden = set(range(len(self.traces))) - {index}
            self._page = 0
        self._jumps = {k: hit for k, hit in self._jumps.items() if hit[0] in self.visible}
        self._lines(keep=True)
        self.trace_double_clicked.emit(index)

    def set_field(self, title, section, solution, metrics=()) -> None:
        from fysa.viewer.field_plot import FieldLayers, draw_field
        self._begin(title, "x", "mm", "Height", "mm", metrics, ())
        layers = FieldLayers()
        self._new_axes()
        ax = self.axes()
        img = draw_field(ax, section, solution, title, layers=layers,
                         colours=prefs.load_field_colours())
        self._field_image = img
        self._auto_limits = img.get_clim()
        if self._field_limits is not None:
            img.set_clim(*self._field_limits)
        self._fill = layers.fill
        ax.set_axes_locator(self._fill)
        self.grids = layers.grids
        self.layers = {"Field lines": layers.streamlines, "Equipotentials": layers.contours}
        self._colourbar = self.figure.colorbar(img, ax=ax, shrink=0.89, pad=0.02,
                                              panchor=False)    # keep the plot centred
        self._colourbar.set_label("|E| (V/mm)")
        lo, hi = img.get_clim()
        self._image_key = f"|E| · log · {lo:.3g} – {hi:.3g} V/mm"
        self._ready()

    def _colour_selector(self) -> QComboBox:
        box = QComboBox()
        box.setAccessibleName("Field colours")
        box.setToolTip("Colours of the field strength")
        box.setIconSize(QSize(60, 10))
        for name, colours in FIELD_MAPS.items():
            box.addItem(ramp_icon(colours), FIELD_MAP_NAMES[name], name)
        box.setMinimumWidth(box.sizeHint().width() + 12)     # the theme's arrow covers the end
        box.setCurrentIndex(box.findData(prefs.load_field_colours()))
        box.currentIndexChanged.connect(lambda i: self._set_field_colours(box.itemData(i)))
        return box

    def _set_field_colours(self, name: str) -> None:
        from fysa.viewer.field_plot import colour_field
        prefs.save_field_colours(name)
        if self._field_image is not None:
            colour_field(self._field_image, self.layers["Field lines"], name)
            self.canvas.draw_idle()

    def _lock_scale(self, lock: bool) -> None:
        if self._field_image is None:
            return
        self._field_limits = self._field_image.get_clim() if lock else None
        if not lock:
            lo, hi = self._auto_limits
            self._field_image.set_clim(lo, hi)
            self._image_key = f"|E| · log · {lo:.3g} – {hi:.3g} V/mm"
            self._build_key()
            self.canvas.draw_idle()

    def set_eye(self, title, eye, *, differential=False, thresholds=(), metrics=(),
                mask=None) -> None:
        self._begin(title, "Time", "UI", "Voltage", "V", metrics, ())
        self._new_axes()
        ax = self.axes()
        _, levels = draw_eye(ax, eye, thresholds)
        ax.set_xlabel("Time (UI)")
        ax.set_ylabel("Vp − Vn (V)" if differential else "Voltage (V)")
        centre = ax.axvline(eye.centre_ui, color="#ffcb70", lw=0.9, ls="--", alpha=0.86)
        self.layers = {"Centre": [centre], "VIL / VIH": levels,
                       "Mask": draw_mask(ax, mask) if mask is not None else []}
        self.grids = [Grid("Bin count", (eye.t_edges[1:] + eye.t_edges[:-1]) / 2,
                           (eye.v_edges[1:] + eye.v_edges[:-1]) / 2, eye.counts, "")]
        self._image_key = f"Density · log · {eye.n_traces_total} folds"
        self._ready()

    def _ready(self, initial=True) -> None:
        ax = self.axes()
        # A hidden centre title interferes with Matplotlib's positioning
        # of the left-aligned lane labels. Keep it only on image axes.
        if self.grids:
            ax.set_title(self._axes_title)
            ax.title.set_visible(False)
        if initial:
            self._points = [Point(float(x), float(np.mean(ax.get_ylim())))
                            for x in np.quantile(ax.get_xlim(), [0.5, 0.75])]
            self.active = int(self.dual.isChecked())
            self.inspector.search.clear()
        self._build_key()
        self._restyle()
        self._read()

    def _restyle(self) -> None:
        p = self.colours
        for ax in self._axes:
            style_axes(ax, p, image=bool(self.grids), field=self._colourbar is not None)
        if not self._present:
            self.axes().clear()
            self.axes().set_axis_off()
            self.axes().text(0.5, 0.5, self._message, ha="center", va="center", wrap=True,
                             transform=self.axes().transAxes, color=p.label)
        if self._colourbar is not None:
            cb = self._colourbar
            cb.ax.yaxis.label.set_color(p.label)
            cb.ax.tick_params(colors=p.label, labelsize=8, which="both")
            for spine in cb.ax.spines.values():
                spine.set_edgecolor(p.grid)
        self.canvas.draw_idle()

    def _add_trace_button(self, i: int, tr: Trace) -> None:
        label = tr.name if len(tr.name) <= 30 else tr.name[:14] + "…" + tr.name[-12:]
        a = self.key.addAction(label.replace("&", "&&"))
        tip = f"Show or hide {tr.name}"
        if self._gestures:
            tip += "\nDouble-click to solo or restore. Right-click to change colour or line style."
            button = self.key.widgetForAction(a)
            if isinstance(button, QToolButton):
                self._gestures.watch(button, i)
                button.setProperty("traceHovered", i in self._highlighted)
        a.setToolTip(plain(tip))
        a.setCheckable(True)
        # Not toggled: _build_key() also sets the check mark.
        a.triggered.connect(lambda show: self._toggle(i, show))

    def _build_key(self) -> None:
        # Keep the buttons while the traces are the same. The second press of a
        # double click must land on the button that took the first.
        named = self.traces[:5]
        same = (len(named) == len(self._key_traces)
                and all(a is b for a, b in zip(named, self._key_traces, strict=True)))
        self._clear_key(keep=len(named) if same else 0)
        if not same:
            for i, tr in enumerate(named):
                self._add_trace_button(i, tr)
            self._key_traces = list(named)
        for i, (a, tr) in enumerate(zip(self.key.actions(), named, strict=False)):
            shown = i not in self.hidden
            colour = self._colour(tr) if shown else self.colours.grid
            a.setIcon(swatch(colour, tr.style, tr.width, tr.alpha if self._whatif else 1))
            a.setChecked(shown)
            font = a.font()
            font.setStrikeOut(not shown)
            a.setFont(font)
        if len(self.traces) > 5:
            self._more_traces = self.key.addAction(f"{len(self.traces) - 5} more…", self._list)
            self._more_traces.setToolTip("List every trace in the side panel")
            self._more_traces.setVisible(not self.panel.isChecked())
        if self.split.isChecked() and len(self.visible) > self.PAGE:
            pages = math.ceil(len(self.visible) / self.PAGE)
            self.key.addAction(f"Next group ({self._page + 1}/{pages})", self._next_page)
        for name, artists in self.layers.items():
            if artists:
                act = self.key.addAction(name)
                self.key.widgetForAction(act).setObjectName("option")
                act.setCheckable(True)
                act.setChecked(self._options.get(name, True))
                self._layer(name, act.isChecked())
                act.toggled.connect(partial(self._layer, name))
        if self._image_key:
            if self._colourbar is not None:
                lock = self.key.addAction("Lock scale")
                self.key.widgetForAction(lock).setObjectName("option")
                lock.setCheckable(True)
                lock.setChecked(self._field_limits is not None)
                lock.setToolTip("Keep these field colour limits for subsequent calculations")
                lock.triggered.connect(self._lock_scale)
                self.key.addWidget(self._colour_selector())
            self.key.addAction(self._image_key).setEnabled(False)
            if self.metrics:
                self.key.addAction("  ·  ".join(self.metrics)).setEnabled(False)
        if self.band:
            self._key_option("target", self.band[2], 3)
            issues = self._outside()
            if issues and 0 not in self.hidden and self._options.get("target", True):
                txt = "section" if len(issues) == 1 else "sections"
                a = self.key.addAction(f"{len(issues)} {txt} outside target →", self._next_issue)
                self.key.widgetForAction(a).setObjectName("issue")
                a.setToolTip("Jump to the next trace section outside its impedance window")
        if self.traces and self._spectrum:
            a = self.key.addAction("Full range")
            self.key.widgetForAction(a).setObjectName("option")
            a.setCheckable(True)
            a.setChecked(self._options.get("full", False))
            a.toggled.connect(partial(self._option, "full"))
            self.key.addAction(f"DC excluded · floor {self._quantity(self._floor, self._unit)}").setEnabled(False)
        if self.vertical:
            self._key_option("references", "Vias" if self.route else self.vertical[0][1], 2)
        self.inspector.configure(self.traces, self.hidden, self.grids, self.landmarks,
                                 self.metrics, self.colours)
        box = self.inspector.signal_box
        if len(self._groups) > 1 and box.currentIndex() // self.PAGE != self._page:
            box.setCurrentIndex(self._page * self.PAGE)

    def _key_option(self, key, name, colour) -> None:
        a = self.key.addAction(swatch(self.colours.colours[colour], "--"), name)
        a.setCheckable(True)
        a.setChecked(self._options.get(key, True))
        a.toggled.connect(partial(self._option, key))

    def _option(self, key, enabled) -> None:
        self._options[key] = enabled
        self._lines(keep=True)

    def _layer(self, name, shown) -> None:
        self._options[name] = shown
        for artist in self.layers[name]:
            artist.set_visible(shown)
        self.canvas.draw_idle()

    def _outside(self) -> list:
        if not self.band:
            return []
        lo, hi, _label = self.band
        return [s for s in self.route if s.kind not in ("via", "pad") and np.isfinite(s.z)
                and not lo <= s.z <= hi]

    def _next_issue(self) -> None:
        issues = self._outside()
        s = next((s for s in issues if s.start_mm > self.current.x), issues[0])
        self._landmark((s.start_mm + s.end_mm) / 2)

    def _list(self) -> None:
        self.panel.setChecked(True)
        self._inspect(True)
        self.inspector.search.setFocus()

    def _toggle(self, i: int, show: bool) -> None:
        if show:
            self.hidden.discard(i)
        elif len(self.visible) > 1:
            self.hidden.add(i)
            self._jumps = {k: hit for k, hit in self._jumps.items() if hit[0] is not self.traces[i]}
        else:
            self._build_key()
            return
        self._solo = None
        self._lines(keep=True)
        # The legend button is still under the pointer, so no new enter event follows.
        for action in self.key.actions()[:len(self._key_traces)]:
            button = self.key.widgetForAction(action)
            if self._gestures and button is not None and button.underMouse():
                self._hover(button.property("traceIndex"))

    def _split(self, checked: bool) -> None:
        self._split_choice = checked
        self._page = 0
        self._lines(keep=True)

    def _next_page(self) -> None:
        self._page = (self._page + 1) % math.ceil(len(self.visible) / self.PAGE)
        self._lines(keep=True)

    def _signal_picked(self, index: int) -> None:
        if self.traces and self.split.isChecked() and self._page != index // self.PAGE:
            self._page = index // self.PAGE
            self._lines(keep=True)
        lane = self._lane(index)
        self.area.ensureVisible(0, int((lane + 0.5) * self.canvas.height() / len(self._axes)))
        self._read()
        self.canvas.update()

    def _dual(self, enabled: bool) -> None:
        self._select(1 if enabled else 0)

    def _select(self, i: int) -> None:
        self._stop_nav()
        self.active = i
        self.pin.setChecked(False)
        self._read()
        self._notify()

    def _pin(self, pinned: bool) -> None:
        self._read()
        if pinned:
            self._notify()
        else:
            self.probeLeft.emit()

    def _landmark(self, x: float) -> None:
        if not min(self.axes().get_xlim()) <= x <= max(self.axes().get_xlim()):
            self.nav.home()
        self._place(self.active, Point(x, self.current.y))

    def _place(self, cursor: int, pt: Point, jump: tuple[Trace | Grid, bool] | None = None) -> None:
        self._stop_nav()
        if jump is None:
            self._jumps.pop(cursor, None)
        else:
            self._jumps[cursor] = jump
        if cursor == 1:
            self.dual.setChecked(True)
        self.active = cursor
        self._points[cursor] = pt
        self.pin.setChecked(True)
        self._read()
        self._notify()

    def _find(self, index, maximum, whole):
        tr = self.series[index]
        ax = self.axes()
        bounds = None if whole else ax.get_xlim()
        if isinstance(tr, Grid):
            if whole and self._fill is not None:
                # The field is drawn on past the edges of the whole plot.
                window = self._fill.window
                return tr.extreme(maximum, window[:2], window[2:])
            return tr.extreme(maximum, bounds, None if whole else ax.get_ylim())
        return tr.extreme(maximum, bounds)

    def jump(self, cursor: int, index: int, maximum: bool, whole: bool = False) -> None:
        """Pin just the requested cursor at the selected trace's extremum."""
        if not 0 <= index < len(self.series):
            return
        pt = self._find(index, maximum, whole)
        if pt is None:
            self.readout.display("No finite samples in range. Try Entire plot.")
            return
        if self.traces and self._spectrum and pt.y < self._floor and not self._options.get("full"):
            self._option("full", True)
        self.inspector.signal_box.setCurrentIndex(index)
        self._signal_picked(index)
        lane = self._lane(index)
        ax = self._axes[lane]
        if (not min(ax.get_xlim()) <= pt.x <= max(ax.get_xlim())
                or not min(ax.get_ylim()) <= pt.y <= max(ax.get_ylim())):
            self.nav.home()
        self._place(cursor, pt, (self.series[index], maximum))

    def _lane(self, index):
        return index % self.PAGE if self.traces and len(self._groups) > 1 else 0

    def _menu(self, cursor: int, menu: QMenu) -> None:
        for child in menu.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly):
            child.deleteLater()
        menu.clear()
        menu.addAction(f"Cursor {'AB'[cursor]} · Visible range").setEnabled(False)
        self._targets(menu, cursor, False)
        menu.addSeparator()
        entire = QMenu("Entire plot", menu)
        menu.addMenu(entire)
        entire.aboutToShow.connect(partial(self._targets, entire, cursor, True))

    def _targets(self, menu: QMenu, cursor: int, whole: bool) -> None:
        if whole and not menu.isEmpty():
            return
        series = self.series
        for i, tr in enumerate(series):
            if len(series) == 1:
                self._extrema_actions(menu, cursor, i, whole)
            else:
                sub = QMenu(tr.name.replace("&", "&&"), menu)
                menu.addMenu(sub)
                if isinstance(tr, Trace):
                    sub.setIcon(swatch(self._colour(tr), tr.style, tr.width))
                sub.aboutToShow.connect(partial(self._extrema_actions, sub, cursor, i, whole))

    def _extrema_actions(self, menu, cursor, i, whole) -> None:
        if i >= len(self.series):
            return
        if len(self.series) > 1:
            menu.clear()
        tr = self.series[i]
        unit = tr.unit if isinstance(tr, Grid) else self._unit
        for maximum, name in ((True, "Maximum"), (False, "Minimum")):
            hit = self._find(i, maximum, whole)
            if hit is not None:
                y = tr.sample(hit) if isinstance(tr, Grid) else hit.y
                name += f"   {self._quantity(y, unit)}"
            a = menu.addAction(name)
            a.setEnabled(hit is not None)
            a.triggered.connect(lambda _checked=False, high=maximum:
                                self.jump(cursor, i, high, whole))

    def _notify(self) -> None:
        if self.route:
            self.probe.emit(self.current.x)
        self.strip.update()
        self.canvas.update()

    def _press(self, ev) -> None:
        if not self._present or ev.inaxes not in self._axes or ev.xdata is None:
            return
        if self.box_zoom is not None:
            if ev.button == 1 and not self.nav.mode and "ctrl" in ev.modifiers:
                # The toolbar has already handled this press in cursor mode.
                self.nav.zoom()
                self.nav.press_zoom(ev)
                self._quick_zoom = True
            if self.nav.mode.name == "ZOOM":
                self._zoom_press = ev
        if self.nav.mode:
            return
        if ev.button == 3:
            if self._whatif and self._trace_lines and (index := self._hit_trace(ev)) >= 0:
                self.trace_style_requested.emit(index)
                return
            self.buttons[self.active].menu().popup(self.canvas.cursor().pos())
            return
        if ev.button != 1:
            return
        self._dragging = True
        if self.dual.isChecked():
            distances = [abs(ev.inaxes.transData.transform((pt.x, pt.y))[0] - ev.x)
                         for pt in self.cursors]
            if min(distances) <= 8 * self.canvas.device_pixel_ratio:
                self.active = int(np.argmin(distances))
        self._move(ev)
        self.pin.setChecked(True)
        self._read()

    def _release(self, _ev) -> None:
        self._dragging = False
        # The toolbar commits the rectangle before this callback.
        self._zoom_press = None
        if self._quick_zoom:
            self._stop_nav()

    def _move(self, ev) -> None:
        if self._whatif and self._trace_lines:
            self._hover(self._hit_trace(ev))
        if (not self._present or self.nav.mode or ev.inaxes not in self._axes
                or ev.xdata is None or ev.ydata is None
                or (self.pin.isChecked() and not self._dragging)):
            return
        x = float(ev.xdata)
        if self.traces and not self.route:
            group = self._groups[self._axes.index(ev.inaxes)]
            selected = self.inspector.signal_box.currentIndex()
            tr = group[selected] if 0 <= selected < len(group) else group[0]
            if len(tr.x) and tr.x[0] <= x <= tr.x[-1]:
                i = int(np.searchsorted(tr.x, x))
                if i > 0 and x - tr.x[i - 1] <= tr.x[i] - x:
                    i -= 1
                x = float(tr.x[i])
        self._jumps.pop(self.active, None)
        self._points[self.active] = Point(x, float(ev.ydata))
        self._read()
        self._notify()

    def _leave(self, _ev) -> None:
        self._hover(-1)
        if not self.pin.isChecked() and self.route:
            self.probeLeft.emit()

    def _key(self, ev) -> None:
        if not self._present:
            return
        if self.box_zoom is not None:
            if ev.key in ("escape", "ctrl+escape", "z") and self.nav.mode.name == "ZOOM":
                self._stop_nav()
                return
            if ev.key == "z":
                self.box_zoom.trigger()
                return
        if ev.key == "escape":
            self._stop_nav()
            self.pin.setChecked(False)
            self._pin(False)
        if ev.key in ("a", "b") and self.dual.isChecked():
            self._select(int(ev.key == "b"))
        if ev.key not in ("left", "right", "up", "down"):
            return
        tr = self.series[max(0, self.inspector.signal_box.currentIndex())]
        vertical = bool(self.grids) and ev.key in ("up", "down")
        coords = tr.y if vertical else tr.x
        v = self.current.y if vertical else self.current.x
        i = (np.searchsorted(coords, v, side="right") if ev.key in ("up", "right")
             else np.searchsorted(coords, v) - 1)
        v = float(coords[max(0, min(i, len(coords) - 1))])
        self._place(self.active, Point(self.current.x, v) if vertical else Point(v, self.current.y))

    def _zoom(self, scale: float) -> None:
        self._stop_nav()
        if not self.nav._nav_stack():
            self.nav.push_current()
        ax = self.axes()
        x = self.current.x
        ax.set_xlim(*(x + (v - x) * scale for v in ax.get_xlim()))
        if self.grids:
            y = self.current.y
            ax.set_ylim(*(y + (v - y) * scale for v in ax.get_ylim()))
        self.nav.push_current()
        self.canvas.draw_idle()

    def cursor_colour(self, i: int) -> str:
        return self.colours.colours[2] if i == 0 and self.dual.isChecked() else self.colours.text

    def set_readout_format(self, digits: int, voltage_unit: str) -> None:
        """Refresh the existing cursors in place, including a pinned measurement."""
        self._quantity = partial(quantity, digits=digits, voltage_unit=voltage_unit)
        self._read()
        self.canvas.update()

    def _jump_reading(self, i: int) -> tuple[str, str]:
        tr, maximum = self._jumps[i]
        point = self._points[i]
        if isinstance(tr, Grid):
            val, colour = self._quantity(tr.sample(point), tr.unit), self.colours.text
        else:
            val, colour = self._quantity(point.y, self._unit), self._colour(tr)
        return f"{'AB'[i]} {'max' if maximum else 'min'}  {tr.name}  {val}", colour

    def _read(self) -> None:
        if not self._present:
            return
        pts = self.cursors
        self.buttons[1].setVisible(len(pts) == 2)
        self.pin.setText("Pinned" if self.pin.isChecked() else "Pin")
        for i, pt in enumerate(pts):
            button = self.buttons[i]
            button.setChecked(i == self.active)
            text = "AB"[i]
            if not self.compact:
                text += "   " + self._quantity(pt.x, self._xunit)
            button.setText(text)
            hint = f"Move {'AB'[i]}. Right-click for a trace's maximum or minimum."
            if i in self._jumps:
                hint = self._jump_reading(i)[0] + "\n" + hint
            button.setToolTip(plain(hint))
        p = self.colours
        values = []
        if self.compact:
            values.append((self._quantity(self.current.x, self._xunit), p.text))
        if len(pts) == 2:
            values.append(("Δ " + self._quantity(pts[1].x - pts[0].x, self._xunit), p.text))
        if self.grids:
            values.append(("y " + self._quantity(self.current.y, self._unit), p.label))
        series = self.series
        idx = self.inspector.signal_box.currentIndex()
        if len(pts) == 2 and len(self._jumps) == 2 and self._jumps[0][0] is not self._jumps[1][0]:
            # A cross-trace comparison should not make A look like a
            # measurement of the trace that B just selected, or vice versa.
            values.extend(self._jump_reading(i) for i in range(2))
            series = []
        elif len(series) > 4 and 0 <= idx < len(series):
            series = [series[idx]]
        elif idx > 0 and (self.compact or self.pin.isChecked()):
            series = [series[idx], *series[:idx], *series[idx + 1:]]
        for s in series:
            if isinstance(s, Grid):
                readings = [s.sample(pt) for pt in pts]
                unit = s.unit
            else:
                readings = [s.sample(pt.x) for pt in pts]
                unit = self._unit
            part = f"{s.name}  {self._quantity(readings[self.active], unit)}"
            if len(pts) == 2:
                part += "  Δ " + self._quantity(readings[1] - readings[0], unit)
            values.append((part, p.text if isinstance(s, Grid) else self._colour(s)))
        if self.route:
            section = next((s for s in self.route if s.start_mm <= self.current.x < s.end_mm), None)
            if section is not None:
                if section.kind == "via":
                    values.append(("Via", p.label))
                elif section.kind == "pad":
                    values.append((f"Pad {section.pad} · {section.width_mm:g} mm", p.label))
                else:
                    values.append((f"{section.layer} · {section.width_mm:g} mm", p.label))
                    if self.band and self._options.get("target", True) and 0 not in self.hidden:
                        lo, hi, _ = self.band
                        # The first trace is the sections' own; one can slope.
                        z = self.traces[0].sample(self.current.x)
                        if z > hi:
                            values.append((f"{z - hi:.2f} Ω above limit", p.colours[1]))
                        elif z < lo:
                            values.append((f"{lo - z:.2f} Ω below limit", p.colours[1]))
                        elif np.isfinite(z):
                            values.append(("Within target", p.colours[3]))
        self.readout.measurements(values)
        if self.panel.isChecked():
            self.inspector.update_values(pts, self.series, self._xunit, self._unit, p, self._quantity)

    def _paint(self, painter) -> None:
        if not self._present:
            return
        dpr = self.canvas.device_pixel_ratio
        height = self.canvas.height()

        def screen(ax, x, y):
            u, v = ax.transData.transform((x, y))
            return QPointF(u / dpr, height - v / dpr)

        for j, ax in enumerate(self._axes):
            box = ax.bbox
            rect = QRectF(box.x0 / dpr, height - box.y1 / dpr, box.width / dpr, box.height / dpr)
            painter.save()
            painter.setClipRect(rect.adjusted(-1, -1, 1, 1))
            if j == 0 and self.route and self._options.get("references", True):
                marker_x = [screen(ax, pt.x, 1).x() for pt in self.cursors]
                last = rect.left() - 44
                for x, label in self.vertical:
                    vx = screen(ax, x, 1).x()
                    if (rect.left() <= vx <= rect.right() - 44 and rect.width() > 420
                            and vx - last >= 44 and all(abs(vx - m) > 46 for m in marker_x)):
                        painter.setPen(QColor(self.colours.label))
                        painter.drawText(QPointF(vx + 4, rect.top() + 14), label)
                        last = vx
            for i, pt in enumerate(self.cursors):
                xy = screen(ax, pt.x, pt.y)
                x = xy.x()
                if not rect.left() <= x <= rect.right():
                    continue
                ink = QColor("#ecf5ff" if self.grids else self.cursor_colour(i))
                if i == 0 and self.dual.isChecked():
                    ink = QColor(self.colours.colours[2])
                pen = QPen(ink, 1.15)
                if self.active != i:
                    pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                low = False
                if self.grids:
                    low = xy.y() < rect.top() + 23
                    painter.drawLine(QPointF(rect.left(), xy.y()), QPointF(rect.right(), xy.y()))
                    painter.setBrush(QColor("#15273b"))
                    painter.drawEllipse(xy, 4.0, 4.0)
                elif j < len(self._groups):
                    painter.setBrush(QColor(self.colours.paper))
                    group = self._groups[j]
                    if len(group) > 8:
                        selected = self.inspector.signal_box.currentIndex()
                        hit = self._jumps.get(i)
                        if hit and isinstance(hit[0], Trace):
                            group = [hit[0]]
                        else:
                            group = [group[max(0, selected)]]
                    for tr in group:
                        y = tr.sample(pt.x)
                        if not np.isfinite(y):
                            continue
                        spot = screen(ax, pt.x, max(self._floor, y) if self._spectrum else y)
                        low |= spot.y() < rect.top() + 23
                        painter.setPen(QPen(QColor(self._colour(tr)), 2.0))
                        if tr.ends is None:
                            painter.drawEllipse(spot, 3.7, 3.7)
                        else:
                            painter.drawRect(QRectF(x - 3.5, spot.y() - 3.5, 7, 7))
                if j == 0:
                    tag = "AB"[i]
                    if rect.width() > 345 and not self.dual.isChecked():
                        tag += " " + self._quantity(pt.x, "")
                    w = painter.fontMetrics().horizontalAdvance(tag) + 11
                    left = min(max(x - w / 2, rect.left()), rect.right() - w)
                    # Keep a peak directly under the cursor unobscured.
                    badge = QRectF(left, rect.bottom() - 17 if low else rect.top(), w, 17)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(ink)
                    painter.drawRoundedRect(badge, 2, 2)
                    painter.setPen(QColor("#15273b" if self.grids else self.colours.paper))
                    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, tag)
            painter.restore()

    def _copy(self) -> None:
        QApplication.clipboard().setPixmap(self.grab())

    def _save(self) -> None:
        """Add the header and trace key outside the data for clean vector/raster output."""
        from matplotlib import rc_context
        labels = [self.figure.text(0.5, 1.02, self._axes_title, color=self.colours.text,
                                   ha="center", va="bottom", fontsize=10)]
        if self.traces and len(self._axes) == 1:
            labels.append(self.figure.legend(loc="upper center", bbox_to_anchor=(0.5, 0.0),
                                             frameon=False, ncols=min(len(self.visible), 3),
                                             labelcolor=self.colours.text, fontsize=8))
        try:
            with rc_context({"savefig.bbox": "tight"}):
                self.nav.save_figure()
        finally:
            for artist in labels:
                artist.remove()
            self.canvas.draw_idle()

    def _export(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(self, "Export graph data", "graph.csv",
                                                     "CSV (*.csv)")
        if path:
            try:
                with replacing(path, "w", encoding="utf-8-sig", newline="") as stream:
                    self.write_csv(stream)
            except OSError as exc:
                QMessageBox.warning(self, "Export graph data", plain(exc))

    def write_csv(self, stream) -> None:
        """Use the original coordinates even when visible traces have different grids."""
        out = csv.writer(stream)
        label = excel_text if prefs.load_table_export_excel_text() else str
        x = f"{self._x_label} ({self._xunit})"
        y = f"{self._y_label} ({self._unit})"
        if self.grids:
            grids = self.grids
            if self._fill is not None:
                grids = [g.crop(*self._fill.window) for g in grids]
            gx, gy = grids[0].x, grids[0].y
            headings = [f"{g.name} ({g.unit})" if g.unit else g.name for g in self.grids]
            out.writerow([label(x), label(y), *map(label, headings)])
            for j, yj in enumerate(gy):
                for i, xi in enumerate(gx):
                    out.writerow([xi, yj, *(g.values[j, i] for g in grids)])
        else:
            # A column more only where a section slopes.
            slopes = any(tr.y_ends is not None for tr in self.visible)
            out.writerow(["Trace", label(x), label("End " + x), label(y),
                          *([label("End " + y)] if slopes else [])])
            for tr in self.visible:
                name = label(tr.name)
                for i, xi in enumerate(tr.x):
                    out.writerow([name, xi, tr.ends[i] if tr.ends is not None else "", tr.y[i],
                                  *(["" if tr.y_ends is None else tr.y_ends[i]] if slopes else [])])
