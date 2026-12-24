# The panel's look and its click-to-hide rows are adapted from FYPA
# (github.com/anarthrous-eda/FYPA) fypa/gl_mesh_viewer.py's legend chip at commit 3f5fcfc.
# AGPL-3.0-or-later; see NOTICE.
"""The key at the top right of the board view: what each marker and tag colour
on the board means.

Only what is on the board now has a row. A click on a row hides or shows what
it names, and a hidden one is struck through, as in FYPA and FYTA. What a
result's colours mean is the canvas's own legend, at the bottom left.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF

DRIVER = "driver"
RECEIVER = "receiver"
AGGRESSOR = "aggressor"
VICTIM = "victim"
COUPLED = "coupled"
RETURN_PATH = "return"

_MARGIN = 8.0
_PAD_X = 6.0
_PAD_Y = 3.0
_SWATCH_W = 16.0
_GAP = 6.0


@dataclass(frozen=True)
class KeyRow:
    key: str
    label: str
    shape: str          # "triangle" | "line" | "ring"
    colour: str


def _font() -> QFont:
    return QFont("Segoe UI", 9)


def _row_height() -> float:
    return QFontMetricsF(_font()).height() + 5.0


def key_size(rows: list[KeyRow]) -> tuple[float, float]:
    """Width and height of the key's panel, px; zero with no rows."""
    if not rows:
        return 0.0, 0.0
    fm = QFontMetricsF(_font())
    label = max(fm.horizontalAdvance(r.label) for r in rows)
    return (_SWATCH_W + _GAP + label + 2 * _PAD_X, _row_height() * len(rows) + 2 * _PAD_Y)


def key_rects(rows: list[KeyRow], view_width: float, top: float = _MARGIN
              ) -> list[tuple[QRectF, KeyRow]]:
    """Where each row is drawn, in widget px."""
    w, _h = key_size(rows)
    x, row_h = view_width - w - _MARGIN, _row_height()
    return [(QRectF(x, top + _PAD_Y + i * row_h, w, row_h), r) for i, r in enumerate(rows)]


def _paint_swatch(p: QPainter, box: QRectF, row: KeyRow) -> None:
    c, colour = box.center(), QColor(row.colour)
    if row.shape == "triangle":
        # As the marker on the board: pointing right, edged in black.
        p.setPen(QPen(QColor("#000000"), 1.0))
        p.setBrush(colour)
        p.drawPolygon(QPolygonF([QPointF(c.x() - 6, c.y() - 6), QPointF(c.x() - 6, c.y() + 6),
                                 QPointF(c.x() + 6, c.y())]))
        return
    p.setBrush(Qt.BrushStyle.NoBrush)
    if row.shape == "ring":
        p.setPen(QPen(colour, 2.0))
        p.drawEllipse(c, 5.0, 5.0)
        return
    p.setPen(QPen(colour, 3.0))
    p.drawLine(QPointF(box.left(), c.y()), QPointF(box.right(), c.y()))


def paint_key(p: QPainter, rows: list[KeyRow], hidden: set[str], view_width: float,
              top: float = _MARGIN) -> None:
    rects = key_rects(rows, view_width, top)
    if not rects:
        return
    w, h = key_size(rows)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QColor("#666"))
    p.setBrush(QColor(34, 34, 34, 240))
    p.drawRect(QRectF(rects[0][0].left(), top, w, h))
    p.setFont(_font())
    for box, row in rects:
        _paint_swatch(p, QRectF(box.left() + _PAD_X, box.top(), _SWATCH_W, box.height()), row)
        p.setPen(QColor("#e6e6e6"))
        p.drawText(box.adjusted(_PAD_X + _SWATCH_W + _GAP, 0, 0, 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row.label)
        if row.key in hidden:
            pen = QPen(QColor("#e6e6e6"), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(box.left() + 4, box.bottom() - 2),
                       QPointF(box.right() - 4, box.top() + 2))
