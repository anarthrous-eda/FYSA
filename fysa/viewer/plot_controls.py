"""Qt controls and paint-only overlays for the graph workbench."""
from __future__ import annotations

from html import escape

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import DASH_PATTERNS, Grid, Trace, quantity


def swatch(colour: str, style: str = "-", width: float | None = None, alpha: float = 1) -> QIcon:
    pix = QPixmap(40, 24)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as p:
        p.setOpacity(alpha)
        pen = QPen(QColor(colour), width or 2.0)
        if style in DASH_PATTERNS:
            # Fit at least one gap into a 20-pixel legend sample at any width.
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            pen.setDashPattern([length / pen.widthF() for length in DASH_PATTERNS[style]])
        else:
            pen.setStyle({"--": Qt.PenStyle.DashLine, ":": Qt.PenStyle.DotLine,
                          "-.": Qt.PenStyle.DashDotLine}.get(style, Qt.PenStyle.SolidLine))
        p.setPen(pen)
        p.drawLine(0, 6, 20, 6)
    return QIcon(pix)


def ramp_icon(colours, width: int = 60, height: int = 10) -> QIcon:
    """A strip of a Matplotlib colour map, low to high."""
    image = QImage(width, 1, QImage.Format.Format_RGB32)
    for x in range(width):
        r, g, b, _a = colours(x / (width - 1))
        image.setPixelColor(x, 0, QColor.fromRgbF(r, g, b))
    return QIcon(QPixmap.fromImage(image.scaled(width, height)))


def tool_icon(name: str, colour: str) -> QIcon:
    paths = {
        "split": [(2, 3, 16, 6), (2, 11, 16, 6)],
        "panel": [(2, 3, 16, 14), (12, 3, 0, 14)],
        "fit": [(2, 2, 16, 16), (6, 7, 8, 6)],
        "plus": [(3, 10, 14, 0), (10, 3, 0, 14)],
        "minus": [(3, 10, 14, 0)],
        "measure": [(3, 3, 0, 14), (17, 3, 0, 14), (3, 10, 14, 0)],
    }
    pix = QPixmap(40, 40)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(colour), 1.5))
        if name == "box_zoom":
            p.setPen(QPen(QColor(colour), 1.25, Qt.PenStyle.DashLine))
            p.drawLine(2, 2, 14, 2)
            p.drawLine(2, 2, 2, 14)
            p.drawLine(14, 2, 14, 5)
            p.drawLine(2, 14, 5, 14)
            p.setPen(QPen(QColor(colour), 1.8))
            p.drawEllipse(QRectF(7, 7, 9, 9))
            p.drawLine(15, 15, 19, 19)
        else:
            for x, y, w, h in paths[name]:
                if w and h:
                    p.drawRoundedRect(QRectF(x, y, w, h), 1, 1)
                else:
                    p.drawLine(x, y, x + w, y + h)
    return QIcon(pix)


class ElidedLabel(QLabel):
    """A long net name or measurement must not set the minimum plot width."""

    SEPARATOR = "   ·   "

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""
        self._parts = []
        self.hug = False         # take no more width than the text, so a button can follow it

    def display(self, text: str) -> None:
        self._parts = []
        self._full = text
        if self.hug:
            self.setMaximumWidth(self.fontMetrics().horizontalAdvance(text) + 2)
        short = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width())
        self.setText(short)
        self.setToolTip(plain(text if short != text else ""))

    def measurements(self, parts: list[tuple[str, str]]) -> None:
        """Keep each reading in its trace colour without laying out rich text on hover."""
        self.display(self.SEPARATOR.join(label for label, _ in parts))
        self._parts = parts
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._parts:
            super().paintEvent(event)
            return
        text = self.text()
        fm = self.fontMetrics()
        left, y = 0, (self.height() - fm.height()) // 2 + fm.ascent()
        with QPainter(self) as p:
            for label, colour in self._parts:
                for n, ink in ((len(label), QColor(colour)),
                               (len(self.SEPARATOR), self.palette().windowText().color())):
                    if not text:
                        return
                    p.setPen(ink)
                    p.drawText(left, y, text[:n])
                    left += fm.horizontalAdvance(text[:n])
                    text = text[n:]

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._parts:
            self.measurements(self._parts)
        else:
            self.display(self._full)


class CursorButton(QToolButton):
    """Select the cursor with a click. Both the arrow and right-click open its menu."""

    def __init__(self, letter: str, activate, populate):
        super().__init__()
        self.setCheckable(True)
        self.setText(letter)
        self.clicked.connect(activate)
        menu = QMenu(self)
        menu.aboutToShow.connect(lambda: populate(menu))
        self.setMenu(menu)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: menu.popup(self.mapToGlobal(pos)))


class Inspector(QScrollArea):
    """Measurements and direct jumps remain available when the key is crowded."""

    extrema = Signal(int, int, bool, bool)
    toggled = Signal(int, bool)
    landmark = Signal(float)
    style_requested = Signal(int)

    def __init__(self, *, styles: bool = False) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedWidth(220)
        panel = QWidget()
        panel.setObjectName("measurements")
        self.setWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(5)

        def heading(text):
            w = QLabel(text)
            w.setObjectName("heading")
            layout.addWidget(w)
            return w

        heading("Cursor measurements")
        self.signal_box = QComboBox()
        self.signal_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.signal_box.setAccessibleName("Trace for maximum and minimum")
        self.signal_box.currentTextChanged.connect(lambda text: self.signal_box.setToolTip(plain(text)))
        layout.addWidget(self.signal_box)
        self.style_button = None
        if styles:
            self.style_button = QToolButton()
            self.style_button.setText("Trace style…")
            self.style_button.setToolTip("Change the selected trace colour, pattern or width")
            self.style_button.clicked.connect(
                lambda: self.style_requested.emit(self.signal_box.currentData()))
            layout.addWidget(self.style_button)
        self.readings = QLabel()
        self.readings.setTextFormat(Qt.TextFormat.RichText)
        self.readings.setWordWrap(True)
        self.readings.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.readings)
        heading("Jump to")
        self.extent = QComboBox()
        self.extent.addItems(["Visible range", "Entire plot"])
        self.extent.setAccessibleName("Search range")
        layout.addWidget(self.extent)
        self.rows = []
        for k, name in enumerate("AB"):
            row = QWidget()
            cells = QHBoxLayout(row)
            cells.setContentsMargins(0, 0, 0, 0)
            cells.setSpacing(3)
            cells.addWidget(QLabel(name))
            for maximum in (True, False):
                button = QToolButton()
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                button.setText("Maximum" if maximum else "Minimum")
                button.setAccessibleName(f"Move cursor {name} to {button.text().lower()}")
                button.clicked.connect(lambda _checked=False, i=k, high=maximum:
                                       self.extrema.emit(i, self.signal_box.currentIndex(),
                                                         high, self.extent.currentIndex() == 1))
                cells.addWidget(button, 1)
            layout.addWidget(row)
            self.rows.append(row)
        self.landmarks = QComboBox()
        self.landmarks.setAccessibleName("Jump to feature")
        self.landmarks.activated.connect(self._jump_to)
        layout.addWidget(self.landmarks)
        self.metrics = QLabel()
        self.metrics.setWordWrap(True)
        self.metrics.setTextFormat(Qt.TextFormat.PlainText)
        self.metrics.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.metrics)
        self.trace_heading = heading("Traces")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a trace")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.listing = QListWidget()
        self.listing.setMinimumHeight(86)
        self.listing.itemChanged.connect(self._changed)
        self.listing.itemActivated.connect(self._measure)
        layout.addWidget(self.listing, 1)
        layout.addStretch()
        self.hide()

    def _changed(self, item) -> None:
        self.toggled.emit(self.listing.row(item), item.checkState() == Qt.CheckState.Checked)

    def _measure(self, item) -> None:
        index = self.signal_box.findData(self.listing.row(item))
        if index >= 0:
            self.signal_box.setCurrentIndex(index)
            self.signal_box.activated.emit(index)

    def _jump_to(self, index: int) -> None:
        if index > 0:
            self.landmark.emit(self.landmarks.itemData(index))
            self.landmarks.setCurrentIndex(0)

    def _filter(self, text: str) -> None:
        for i in range(self.listing.count()):
            item = self.listing.item(i)
            item.setHidden(text.casefold() not in item.text().casefold())

    def configure(self, traces, hidden, grids, landmarks, metrics, palette) -> None:
        self.listing.blockSignals(True)
        self.listing.clear()
        selected = self.signal_box.currentText()
        self.signal_box.clear()
        for i, tr in enumerate(traces):
            icon = swatch(tr.ink(palette.colours), tr.style, tr.width)
            item = QListWidgetItem(icon, tr.name)
            item.setCheckState(Qt.CheckState.Unchecked if i in hidden else Qt.CheckState.Checked)
            item.setToolTip(plain(f"{tr.name}\nDouble-click a visible trace to measure it."))
            self.listing.addItem(item)
            if i not in hidden:
                self.signal_box.addItem(icon, tr.name, i)
        self.signal_box.addItems([g.name for g in grids])
        self.signal_box.setCurrentText(selected)
        self.listing.blockSignals(False)
        if self.style_button is not None:
            self.style_button.setVisible(bool(traces))
        self.listing.setVisible(len(traces) > 1)
        self.trace_heading.setVisible(len(traces) > 1)
        self.search.setVisible(len(traces) > 5)
        self._filter(self.search.text())
        self.landmarks.clear()
        self.landmarks.addItem("Go to feature…")
        for name, x in landmarks:
            self.landmarks.addItem(name, x)
        self.landmarks.setVisible(bool(landmarks))
        self.metrics.setText("\n".join(metrics))
        self.metrics.setVisible(bool(metrics))

    def update_values(self, points, series: list[Trace | Grid], x_unit, y_unit, palette,
                      format_value=quantity) -> None:
        self.rows[1].setVisible(len(points) == 2)
        index = self.signal_box.currentIndex()
        if not 0 <= index < len(series):
            self.readings.clear()
            return
        tr = series[index]
        xs = [pt.x for pt in points]
        ys = [pt.y for pt in points]
        if isinstance(tr, Grid):
            values = [tr.sample(pt) for pt in points]
            unit, colour = tr.unit, palette.text
        else:
            values = [tr.sample(x) for x in xs]
            unit = y_unit
            colour = tr.ink(palette.colours)
        if len(points) == 2:
            for column in (xs, ys, values):
                column.append(column[1] - column[0])
        rows = []
        for i, name in enumerate(("A", "B", "Δ")[:len(xs)]):
            coord = escape(format_value(xs[i], x_unit))
            if isinstance(tr, Grid):
                coord += "<br>" + escape(format_value(ys[i], y_unit))
            val = escape(format_value(values[i], unit))
            rows.append(f'<tr><td>{name}</td><td align="right">{coord}</td>'
                        f'<td align="right" style="color:{colour}">{val}</td></tr>')
        self.readings.setText('<table width="100%" cellspacing="2">' + "".join(rows) + "</table>")


class TraceGestures(QObject):
    """One filter per legend. Rebuilding its buttons cancels pending clicks."""

    hovered = Signal(int)
    solo = Signal(int)
    style_requested = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.pending: QToolButton | None = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._activate)

    def watch(self, button: QToolButton, index: int) -> None:
        button.setProperty("traceIndex", index)
        button.installEventFilter(self)

    def cancel(self) -> None:
        self.timer.stop()
        self.pending = None

    def _activate(self) -> None:
        button, self.pending = self.pending, None
        if button is not None:
            button.click()

    def eventFilter(self, button, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self.hovered.emit(button.property("traceIndex"))
        elif kind == QEvent.Type.Leave:
            self.hovered.emit(-1)
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.RightButton:
            self.cancel()
            self.style_requested.emit(button.property("traceIndex"))
            return True
        elif kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            self.cancel()
            button.setDown(False)
            self.solo.emit(button.property("traceIndex"))
            return True
        elif (kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton
              and button.isDown() and button.rect().contains(event.position().toPoint())):
            # Toggling immediately would replace the button before a double click.
            button.setDown(False)
            self.pending = button
            self.timer.start(QApplication.doubleClickInterval())
            return True
        return False


class GraphCanvas(FigureCanvasQTAgg):
    """Draw the cursor over QtAgg's cached pixels, including on HiDPI displays."""

    def __init__(self, fig, overlay):
        super().__init__(fig)
        self.overlay = overlay
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def event(self, event) -> bool:
        # A is also the board window's Tag Aggressor shortcut.
        if (event.type() == QEvent.Type.ShortcutOverride
                and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and event.key() in (Qt.Key.Key_A, Qt.Key.Key_B, Qt.Key.Key_Escape)):
            event.accept()
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if getattr(self, "renderer", None) is not None:
            with QPainter(self) as p:
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                self.overlay(p)


class RouteStrip(QWidget):
    """Width and layer along the same distance axis as the impedance traces."""

    picked = Signal(float)

    def __init__(self, plot):
        super().__init__()
        self.plot = plot
        self.setFixedHeight(30)
        self.setToolTip("Trace width in mm. Rings mark vias. Click to pin the path position.")
        self.hide()

    def _pixel(self, x: float) -> float:
        return self.plot.axes().transData.transform((x, 0))[0] / self.plot.canvas.device_pixel_ratio

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            ax = self.plot.axes()
            px = event.position().x() * self.plot.canvas.device_pixel_ratio
            if ax.bbox.xmin <= px <= ax.bbox.xmax:
                self.picked.emit(ax.transData.inverted().transform((px, 0))[0])

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.plot.route or not self.plot.figure.axes:
            return
        palette = self.plot.colours
        lo, hi = sorted(map(self._pixel, self.plot.axes().get_xlim()))
        with QPainter(self) as p:
            p.setPen(QColor(palette.label))
            p.drawText(QRectF(0, 0, lo - 4, 30), Qt.AlignmentFlag.AlignCenter, "mm")
            p.setClipRect(QRectF(lo, 0, hi - lo, 30))
            for s in self.plot.route:
                if s.kind == "via":
                    continue
                a, b = sorted((self._pixel(s.start_mm), self._pixel(s.end_mm)))
                a, b = max(a, lo), min(b, hi)
                if b <= a:
                    continue
                ink = QColor(palette.colours[1 if s.layer == self.plot.first_layer else 2])
                ink.setAlpha(68)
                h = max(8, min(19, 72 * s.width_mm))
                p.fillRect(QRectF(a, 15 - h / 2, b - a, h), ink)
                text = f"{s.layer} · {s.width_mm:g}"
                if p.fontMetrics().horizontalAdvance(text) > b - a - 8:
                    text = f"{s.width_mm:g}"
                if p.fontMetrics().horizontalAdvance(text) < b - a - 4:
                    p.setPen(QColor(palette.text))
                    p.drawText(QRectF(a, 0, b - a, 30), Qt.AlignmentFlag.AlignCenter, text)
                if s.start_mm <= self.plot.current.x < s.end_mm:
                    p.fillRect(QRectF(a, 26, b - a, 2), QColor(palette.colours[1]))
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for s in self.plot.route:
                if s.kind == "via":
                    p.setPen(QPen(QColor(palette.colours[1]), 1.5))
                    p.setBrush(QColor(palette.paper))
                    p.drawEllipse(QPointF(self._pixel(s.start_mm), 15), 4, 4)
            for i, pt in enumerate(self.plot.cursors):
                p.setPen(QColor(self.plot.cursor_colour(i)))
                p.drawLine(QPointF(self._pixel(pt.x), 0), QPointF(self._pixel(pt.x), 6))
