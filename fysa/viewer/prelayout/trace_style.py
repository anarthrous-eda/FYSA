"""Edit the appearance of a What-if waveform without changing the simulation."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout,
    QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget,
)

from fysa.plot_style import DARK, LIGHT
from fysa.viewer.fypa_copies.theme import _T, current_theme_mode
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import DASH_PATTERNS


@dataclass(frozen=True)
class TraceStyle:
    """None keeps the plot's automatic colour or line weight."""

    colour: str | None = None
    pattern: str = "-"
    width: float | None = None


# Dash lengths are multiples of the pen width, as in the waveform plot.
_PATTERNS = {
    "-": ("Solid", ()),
    "short": ("Short dashes", DASH_PATTERNS["short"]),
    "--": ("Dashed", (3.7, 1.6)),
    "long": ("Long dashes", DASH_PATTERNS["long"]),
    ":": ("Dotted", (1.0, 1.65)),
    "-.": ("Dash-dot", (6.4, 1.6, 1.0, 1.6)),
}


def _pen(colour: str, width: float, pattern: str) -> QPen:
    pen = QPen(QColor(colour), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
               Qt.PenJoinStyle.RoundJoin)
    if dashes := _PATTERNS[pattern][1]:
        pen.setDashPattern(dashes)
    return pen


def _pattern_icon(pattern: str) -> QIcon:
    pix = QPixmap(108, 32)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as p:
        p.setPen(_pen(_T()["fg"], 2, pattern))
        p.drawLine(0, 8, 54, 8)
    return QIcon(pix)


class _Preview(QWidget):
    """A sample pulse on the same background as the waveform plot."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(66)
        self.pen = QPen()

    def paintEvent(self, event) -> None:  # noqa: N802
        paper = DARK if current_theme_mode() == "dark" else LIGHT
        w, h = self.width(), self.height()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor(paper.paper))
            p.setPen(QColor(_T()["border"]))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 5, 5)
            p.setPen(QPen(QColor(paper.grid), 0.6))
            for i in range(1, 8):
                p.drawLine(QPointF(w * i / 8, 2), QPointF(w * i / 8, h - 2))
            for y in (h / 3, 2 * h / 3):
                p.drawLine(QPointF(2, y), QPointF(w - 2, y))
            path = QPainterPath(QPointF(12, h - 15))
            path.lineTo(w * 0.20, h - 15)
            path.cubicTo(w * 0.28, h - 15, w * 0.24, 15, w * 0.32, 15)
            path.lineTo(w * 0.68, 15)
            path.cubicTo(w * 0.76, 15, w * 0.72, h - 15, w * 0.80, h - 15)
            path.lineTo(w - 12, h - 15)
            p.strokePath(path, self.pen)


class TraceStyleDialog(QDialog):
    """Preview changes locally. The caller takes value() only after acceptance."""

    def __init__(self, label: str, style: TraceStyle, default_colour: str, palette: tuple[str, ...],
                 parent: QWidget | None = None, *, default_width: float = 1.45) -> None:
        super().__init__(parent)
        self.setWindowTitle("Trace style")
        self.setModal(True)
        self._default_colour = default_colour
        self._default_width = default_width
        self._colour: str | None = None
        t = _T()
        self.setStyleSheet(
            f"QToolButton {{ background: {t['bg_alt']}; border: 1px solid {t['border']};"
            f"border-radius: 4px; color: {t['fg']}; padding: 3px 6px; }}"
            f"QToolButton:hover {{ background: {t['bg_hover_strong']}; }}"
            f"QToolButton:checked {{ background: {t['bg_selection']}; border-color: {t['accent']};"
            f"color: {t['fg_strong']}; }}"
            f"QPushButton {{ padding: 5px 14px; border-radius: 4px; background: {t['bg_hover']};"
            f"border: 1px solid {t['border']}; color: {t['fg']}; }}"
            f"QPushButton:default {{ background: {t['accent_btn']}; color: white; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        title = QLabel()
        title.setStyleSheet("font-weight: 600;")
        title.setText(plain(title.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, 370)))
        title.setToolTip(plain(label))
        layout.addWidget(title)
        self.preview = _Preview()
        layout.addWidget(self.preview)

        colour_header = QHBoxLayout()
        colour_header.addWidget(QLabel("Colour"))
        self.code = QLabel()
        self.code.setStyleSheet(f"color: {t['fg_muted']};")
        colour_header.addWidget(self.code, 1, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(colour_header)
        colours = QHBoxLayout()
        colours.setSpacing(5)
        layout.addLayout(colours)

        def button(name: str, tip: str) -> QToolButton:
            b = QToolButton()
            b.setText(name)
            b.setAccessibleName(name or tip)
            b.setToolTip(plain(tip))
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            return b

        self.auto_colour = button("Auto", "Follow the plot palette")
        self.auto_colour.setAccessibleName("Automatic trace colour")
        self.auto_colour.clicked.connect(lambda: self._set_colour(None))
        colours.addWidget(self.auto_colour)
        self.swatches = {}
        for colour in palette:
            swatch = button("", colour)
            tile = QPixmap(18, 18)
            tile.fill(QColor(colour))
            swatch.setIcon(QIcon(tile))
            swatch.setIconSize(tile.size())
            swatch.setFixedWidth(28)
            swatch.setStyleSheet("QToolButton { padding: 0; }")
            swatch.clicked.connect(lambda checked, c=colour: self._set_colour(c))
            self.swatches[colour] = swatch
            colours.addWidget(swatch)
        colours.addStretch()
        self.custom = button("Custom…", "Choose a colour or enter its hex code")
        self.custom.clicked.connect(self._choose_colour)
        colours.addWidget(self.custom)

        grid = QGridLayout()
        grid.setContentsMargins(0, 4, 0, 6)
        grid.addWidget(QLabel("Line style"), 0, 0)
        self.pattern = QComboBox()
        self.pattern.setAccessibleName("Line style")
        self.pattern.setIconSize(QSize(54, 16))
        for key, (name, _) in _PATTERNS.items():
            self.pattern.addItem(_pattern_icon(key), name, key)
        self.pattern.currentIndexChanged.connect(self._update_preview)
        grid.addWidget(self.pattern, 1, 0)
        grid.setColumnStretch(0, 1)
        grid.setColumnMinimumWidth(1, 4)
        grid.addWidget(QLabel("Width"), 0, 2, 1, 2)
        self.thickness = QDoubleSpinBox()
        self.thickness.setAccessibleName("Line width in points")
        self.thickness.setRange(0.5, 5.0)
        self.thickness.setSingleStep(0.25)
        self.thickness.setSuffix(" pt")
        self.thickness.setMinimumWidth(88)
        self.thickness.setMinimumHeight(28)
        self.thickness.valueChanged.connect(self._width_edited)
        grid.addWidget(self.thickness, 1, 2)
        self.auto_width = button("Auto", "Follow the plot's line width")
        self.auto_width.setAccessibleName("Automatic line width")
        self.auto_width.clicked.connect(self._set_auto_width)
        grid.addWidget(self.auto_width, 1, 3)
        layout.addLayout(grid)

        action = QDialogButtonBox.StandardButton
        self.buttons = QDialogButtonBox(action.Reset | action.Ok | action.Cancel)
        self.buttons.button(action.Reset).setAutoDefault(False)
        self.buttons.button(action.Cancel).setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(action.Reset).clicked.connect(lambda: self._load(TraceStyle()))
        self.buttons.button(action.Ok).setDefault(True)
        layout.addWidget(self.buttons)
        self._load(style)
        self.auto_colour.setFocus()

    def _load(self, style: TraceStyle) -> None:
        self.pattern.setCurrentIndex(self.pattern.findData(style.pattern))
        with QSignalBlocker(self.thickness):
            self.thickness.setValue(style.width or self._default_width)
        self.auto_width.setChecked(style.width is None)
        self._set_colour(style.colour)

    def _set_colour(self, colour: str | None) -> None:
        self._colour = colour
        self.code.setText(plain((colour or self._default_colour).upper()))
        self.auto_colour.setChecked(colour is None)
        for key, swatch in self.swatches.items():
            swatch.setChecked(key == colour)
        self.custom.setChecked(colour is not None and colour not in self.swatches)
        self._update_preview()

    def _choose_colour(self) -> None:
        choice = QColorDialog.getColor(QColor(self._colour or self._default_colour),
                                       self, "Trace colour")
        self._set_colour(choice.name() if choice.isValid() else self._colour)

    def _width_edited(self) -> None:
        self.auto_width.setChecked(False)
        self._update_preview()

    def _set_auto_width(self, automatic: bool) -> None:
        if automatic:
            with QSignalBlocker(self.thickness):
                self.thickness.setValue(self._default_width)
        self._update_preview()

    def _update_preview(self) -> None:
        self.preview.pen = _pen(self._colour or self._default_colour,
                                self.thickness.value() * self.logicalDpiX() / 72,
                                self.pattern.currentData())
        self.preview.update()

    def value(self) -> TraceStyle:
        return TraceStyle(self._colour, self.pattern.currentData(),
                          None if self.auto_width.isChecked() else self.thickness.value())
