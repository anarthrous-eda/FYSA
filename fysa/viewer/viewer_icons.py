# Adapted from FYPA (github.com/anarthrous-eda/FYPA) fypa/viewer/viewer_icons.py at commit
# 3f5fcfc: the icons FYSA uses, and FYSA's own for its tabs. AGPL-3.0-or-later; see NOTICE.
"""Line icons for the tabs, the sidebar and the board's floating controls."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from fysa.viewer.fypa_copies import theme

#: Outlines on a 24-unit grid.
PATHS = {
    "focus_fan": "M21 2.8v18.4M17 5 3 12l14 7M3 12h14M2.5 12h1",
    "focus_parallel": "M21 2.8v18.4M3 5h14M3 12h14M3 19h14",
    "tag": "M3 4h10l9 9-9 9-10-10zM8 8a1 1 0 1 0 .01 0",
    "board": "M3 4h18v16H3z M7 8h5v5H7z M16 8h1m-1 4h1M7 16h10",
    "check": "M4 5h16v16H4z M8 3h8v4H8z M8 13l3 3 5-6",
    "board_check": "M10 20H3V4h15v6M7 8h7M7 12h3M15.5 12a4 4 0 1 0 .01 0M18.5 19l3 3",
    "chip": "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
    "chip_hidden": (
        "M2 2l20 20M10 5h9v9M5 5v14h14M9 2v1m6-1v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-1 6h1"
    ),
    "stack": "m2 8 10-5 10 5-10 5z M2 12l10 5 10-5 M2 16l10 5 10-5",
    "cube": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5M12 12v10",
    "more": "M5 12h.1M12 12h.1M19 12h.1",
    "square": "M4 4h16v16H4z",
    "compare": "M3 4h7v16H3z M14 4h7v16h-7z",
    "chat": "M3 4h18v13H10l-6 4v-4H3z M7 9h10m-10 4h6",
    "tune": "M3 7h3m6 0h9M9 4a3 3 0 1 0 .01 0M3 17h9m6 0h3m-6-3a3 3 0 1 0 .01 0",
    "help": "M12 2a10 10 0 1 0 .01 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3v.2",
    "fit": "M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6M8 9h8v6H8z",
    "delta": "M2 20 12 3l10 17z",
    "tick": "M4 12l5 5L20 6",
    "down": "M5 8.5 12 15.5 19 8.5",
    "right": "M8.5 5 15.5 12 8.5 19",
    "up": "M5 15.5 12 8.5 19 15.5",
    "layers": "M2 9h14v12H2z M5 6h14v12 M8 3h14v12",
    "real": (
        "M10 4H4a2 2 0 0 0-2 2v12q0 2 2 2h14q2 0 2-2v-4 M6 9h.1 M6 15h1 M11 15h1 M17 2l1."
        "7 3.3L22 7l-3.3 1.7L17 12l-1.7-3.3L12 7l3.3-1.7z"
    ),
    "eye": "M2 12Q12 -2 22 12Q12 26 2 12ZM9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
    "rails": "M2 6h15m-11 0 9 12h2M17 4h4v4h-4zM17 16h4v4h-4z",
    "pins": "M4 5h16v14H4zM8 9h.1m4 0h.1m4 0h.1M8 15h.1m4 0h.1m4 0h.1",
    # FYSA's own.
    "pointer": "M5 3v15l4-4 3 7 3-1-3-7h6z",
    "imp": "M3 5h11L3 17h11M19 14a2 3 0 1 0 .01 0",
    "signal": "M2 4h20v13H2zM8 21h8M6 13h3V8h6v5h3",
    "coupling": "M8.5 5.5a6.5 6.5 0 1 0 .01 0M15.5 5.5a6.5 6.5 0 1 0 .01 0",
    "noise": "M2 12h3l2-6 3 12 3-9 2 6 2-3h5",
    "eye_diagram": "M2 5h3l5 14h4l5-14h3M2 19h3l5-14h4l5 14h3",
    "channel": "M2 4h7l8 8h5M2 11h4l8 8h8",
    "i2c": "M2 8h20M2 16h20M7 8V3M17 16v5M7 16v5M17 8V3",
    "junction": (
        "M4.5 9.5a2.5 2.5 0 1 0 .01 0M19.5 2.5a2.5 2.5 0 1 0 .01 0"
        "M19.5 16.5a2.5 2.5 0 1 0 .01 0M7 12h5M17 5h-5v14h5"
    ),
    "home": "M3 11l9-8 9 8M5 9.5V21h14V9.5M8 17h2v-5h4v5h2",
    "origin": "M12 2v20M2 12h20M5 12a7 7 0 1 0 14 0a7 7 0 1 0-14 0",
}

TAB_ICONS = {
    "Board": "board",
    "Checklist": "check",
    "Nets": "rails",
    "Stackup": "stack",
    "Simulation": "signal",
    "Scenarios": "compare",
    "Board check": "board_check",
    "Impedance": "imp",
    "Coupling": "coupling",
    "Noise": "noise",
    "Signal Integrity": "eye_diagram",
    "Interfaces": "i2c",
    "Messages": "chat",
    "Settings": "tune",
    "Help": "help",
    # The SI Lab window's and the start window's.
    "Schematic": "junction",
    "Home": "home",
}

_PIXELS = 72
_BOLD = ("up", "down", "right", "more")


def _render(svg: str, size: int, ratio: float) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pix.setDevicePixelRatio(ratio)
    return pix


@lru_cache(maxsize=128)
def icon(name: str, colour: str) -> QIcon:
    width = 2.6 if name in _BOLD else 1.8
    return QIcon(_render(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path fill="none" stroke="{colour}" stroke-width="{width}" stroke-linecap="round" '
        f'stroke-linejoin="round" d="{PATHS[name]}"/></svg>', _PIXELS, 2))


@lru_cache(maxsize=64)
def swatch(colour: str) -> QPixmap:
    """A copper layer's swatch: a slanted sheet with a visible edge."""
    return _render(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
        f'<path fill="{colour}" d="M0 11L5 4H16L11 11Z"/>'
        f'<path fill="{colour}" fill-opacity=".6" d="M0 12H11L16 5V7L11 14H0Z"/></svg>', 42, 3)


@lru_cache(maxsize=64)
def dotted(name: str, colour: str, dot: str) -> QIcon:
    """An icon with a small dot in its top right corner. The lines stop short
    of the dot, so it stays clear at a tab's size."""
    pix = icon(name, colour).pixmap(_PIXELS, _PIXELS).copy()
    pix.setDevicePixelRatio(1)
    unit = pix.width() / 24
    centre = QPointF(20.4 * unit, 3.6 * unit)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.setBrush(Qt.GlobalColor.black)
    painter.drawEllipse(centre, 5.2 * unit, 5.2 * unit)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.setBrush(QColor(dot))
    painter.drawEllipse(centre, 3.4 * unit, 3.4 * unit)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def tab_icon(text: str, pending: bool = False) -> QIcon:
    """The icon of the tab whose title begins the caption (``Checklist (4)``),
    with a dot while its analysis has not been run."""
    title = text.partition(" (")[0]
    name = TAB_ICONS.get(title)
    if name is None:
        return QIcon()
    t = theme.current_theme()
    return dotted(name, t["accent"], t["warn"]) if pending else icon(name, t["accent"])
