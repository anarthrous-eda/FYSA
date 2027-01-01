"""The schematic: blocks as symbols, wires between their pins.

The scene is a view of the window's :class:`~fysa.prelayout.topology.Topology`
and is rebuilt from it after every change (:meth:`SchematicScene.sync`), so
the topology stays the one source of truth and undo is a snapshot of it.

* Blocks move on a 20-unit grid (drag them); a wire starts by pressing on a
  pin and ends on another pin. A pin takes any number of wires - three or
  more pins on a node is a multi-drop junction, drawn with a dot.
* Each conductor is a separate wire, even for a saved whole-pair connection.
  Drag one leg to wire it, or Shift-drag between matching pins to wire both.
* A box dragged on bare canvas selects: dragged upward, the blocks and
  wires wholly inside it; dragged downward, every one it touches.
* Delete removes the selection; the wheel zooms about the cursor, the middle
  button (or Space + drag) pans.

The window is told about edits through :class:`SchematicScene` signals and
applies them to the topology itself.
"""
from __future__ import annotations

import math
import weakref
from collections import deque
from itertools import pairwise

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QHBoxLayout,
    QMenu,
    QSpinBox,
    QToolButton,
    QStyleOptionGraphicsItem,
    QWidget,
)

from fysa.prelayout.layout import mirrored_blocks
from fysa.prelayout.topology import (
    BLOCK_LABELS, GRID, Block, Topology, mate_wire, physical_pins, port_ref,
)
from fysa.viewer import prefs
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.prelayout.routing import Point, Rect, Router, Segment, intersection
from fysa.viewer.viewer_icons import icon

BLOCK_MIME = "application/x-fysa-block"
# One entry per block type. A pair is the same block with Differential ticked.
PALETTE = {kind: BLOCK_LABELS[kind] for kind in
           ("driver", "receiver", "tline", "via", "coupled", "termination", "resistor",
            "capacitor", "inductor", "nport", "pdn", "rail", "ground")}
#: Blocks that can go into both wires of a pair at once: a line or via dropped
#: with Shift held (as Shift-drag wires both legs), and coupled lines always.
BOTH_LEGS = {"tline": "diff_tline", "via": "diff_via"}
PAIR_INSERTS = (*BOTH_LEGS.values(), "coupled")
SINGLE_INSERTS = ("resistor", "inductor", "capacitor", "tline", "via")
#: FYSA's transmitter / receiver colours (the board canvas's pin markers,
#: :data:`fysa.viewer.canvas.DRIVER_COLOUR` / ``RECEIVER_COLOUR``).
DRIVER_COLOUR = "#8f0da4"
RECEIVER_COLOUR = "#f0f921"
PIN_R = 4.0
_DISPLAY = "prelayout/canvas/"
_LAYERS = {
    "nets": ("Board net names", True),
    "values": ("Component values", True),
    "delays": ("Propagation delay", True),
    "badges": ("Receiver margins", True),
    "grid": ("Grid", True),
    "junctions": ("Junction dots", True),
    "directions": ("Signal direction", False),
}


def snap(v: float) -> float:
    return round(v / GRID) * GRID


# --- symbol geometry ----------------------------------------------------------------------

def body_rect(block_type: str, n_ports: int = 1) -> QRectF:
    """Bounds in block-local coordinates, counting each physical pin.

    Keep paired symbols centred on the existing single-ended axis at y=30
    so changing a block to differential does not shift its whole channel.
    """
    if block_type in ("driver", "receiver"):
        if n_ports == 2:
            return QRectF(0, -10, 60, 80)
        return QRectF(0, 0, 60, 60)
    if block_type == "tline" and n_ports < 4:
        return QRectF(0, 10, 100, 40)
    if block_type in ("tline", "coupled"):
        n = max(2, n_ports // 2)
        return QRectF(0, -4, 100, 28 + 2 * GRID * (n - 1))
    if block_type == "via" and n_ports == 4:
        return QRectF(0, -4, 60, 68)
    if block_type in ("resistor", "capacitor", "inductor", "via"):
        return QRectF(0, 10, 60, 40)
    if block_type == "termination":
        return QRectF(0, 0, 60, 80)
    if block_type == "nport":
        rows = max(1, math.ceil(n_ports / 2))
        return QRectF(0, 0, 80, 40 * rows)
    if block_type == "pdn":
        return QRectF(0, 0, 100, 80)
    if block_type == "rail":
        return QRectF(0, 0, 60, 80)
    return QRectF(0, 20, 40, 30)          # ground


_PAIR_Y = (30 - GRID, 30 + GRID)


def pin_points(block_type: str, pins: list[tuple[str, int]]) -> dict[str, tuple[QPointF, QPointF]]:
    """Each physical pin's (connection point, point where it meets the body)."""
    if block_type in ("driver", "receiver", "tline", "via", "coupled", "termination"):
        out = {}
        for name, _w in pins:
            pin, _, leg = name.partition(".")
            if block_type == "coupled":
                y = _PAIR_Y[0] + 2 * GRID * (int(pin[1:]) - 1)
            elif leg:
                y = _PAIR_Y[0] if leg == "p" else _PAIR_Y[1]
            else:
                y = 20 if block_type == "termination" else 30
            if pin == "out":
                # On a pair the leads start halfway along the triangle's slopes.
                out[name] = (QPointF(80, y), QPointF(30 if leg else 60, y))
            elif pin.startswith("b"):
                x = 60 if block_type == "via" else 100
                out[name] = (QPointF(x + 20, y), QPointF(x, y))
            else:
                out[name] = (QPointF(-20, y), QPointF(0, y))
        return out
    if block_type in ("resistor", "capacitor", "inductor"):
        return {"a": (QPointF(-20, 30), QPointF(0, 30)), "b": (QPointF(80, 30), QPointF(60, 30))}
    if block_type == "nport":
        n = len(pins)
        half = math.ceil(n / 2)
        out = {}
        for i, (name, _w) in enumerate(pins):
            if i < half:
                out[name] = (QPointF(-20, 20 + 40 * i), QPointF(0, 20 + 40 * i))
            else:
                j = i - half
                out[name] = (QPointF(100, 20 + 40 * j), QPointF(80, 20 + 40 * j))
        return out
    if block_type == "pdn":
        return {}
    if block_type == "rail":
        return {"vdd": (QPointF(80, 20), QPointF(60, 20)),
                "vss": (QPointF(80, 60), QPointF(60, 60))}
    return {"g": (QPointF(20, 0), QPointF(20, 20))}


def _colours() -> dict[str, QColor]:
    t = _T()
    return {"fg": QColor(t["fg"]), "dim": QColor(t["fg_muted"]), "accent": QColor(t["accent"]),
            "bg": QColor(t["bg"]), "err": QColor(t["err"]), "warn": QColor(t["warn"]),
            "ok": QColor(t["ok"]),
            "sel": QColor(t.get("focus_gold", t["accent"])), "fill": QColor(t["bg_alt"]),
            "code": QColor(t["code"])}


def _polarity(p: QPainter, x: float) -> None:
    """Always show the signs, even when pin names are hidden."""
    for y in _PAIR_Y:
        p.drawLine(QPointF(x - 4, y), QPointF(x + 4, y))
    p.drawLine(QPointF(x, _PAIR_Y[0] - 4), QPointF(x, _PAIR_Y[0] + 4))


def _tube(p: QPainter, r: QRectF, pen: QPen, fill: QColor, radius: float | None = None) -> None:
    """A transmission line, with an elliptical end."""
    if radius is None:
        radius = 8 if r.height() > 30 else 5
    end = QRectF(r.right() - 2 * radius, r.top(), 2 * radius, r.height())
    path = QPainterPath()
    path.moveTo(r.left() + radius, r.top())
    path.lineTo(r.right() - radius, r.top())
    path.arcTo(end, 90, -180)
    path.lineTo(r.left() + radius, r.bottom())
    path.arcTo(QRectF(r.left(), r.top(), 2 * radius, r.height()), 270, -180)
    p.setPen(pen)
    p.setBrush(fill)
    p.drawPath(path)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(end)


def _pair_tube(p: QPainter, r: QRectF, pen: QPen, fill: QColor) -> None:
    """A coupled pair: one tube, its two conductors showing in the open end."""
    radius = 12.0
    _tube(p, r, pen, fill, radius)
    x = r.right() - radius
    for y in _PAIR_Y:
        # The tube's end curves away from the pins: carry each lead up to it on
        # the left, and to its own conductor on the right.
        bulge = radius * math.sqrt(1 - ((y - r.center().y()) / (r.height() / 2)) ** 2)
        p.drawLine(QPointF(r.left(), y), QPointF(r.left() + radius - bulge, y))
        p.drawLine(QPointF(x, y), QPointF(r.right(), y))
    p.setBrush(pen.color())
    for y in _PAIR_Y:
        p.drawEllipse(QPointF(x, y), 3.5, 5.5)
    p.setBrush(Qt.BrushStyle.NoBrush)
    _polarity(p, r.left() + 14)


def paint_symbol(p: QPainter, block_type: str, block: Block | None, n_ports: int,
                 col: dict[str, QColor], *, selected: bool = False, mirrored: bool = False) -> None:
    """Draw a block's body (no pins or labels) in block-local coordinates."""
    pen = QPen(col["sel"] if selected else col["fg"], 2.0 if selected else 1.6)
    pen.setCosmetic(False)
    p.setPen(pen)
    p.setBrush(QBrush(col["fill"]))
    r = body_rect(block_type, n_ports)
    diff = block.is_diff if block is not None else False
    ibis = block is not None and block.type in ("driver", "receiver") \
        and block.p("source") == "ibis"
    if block_type in ("driver", "receiver"):
        # Match the board's TX/RX colours with a single stroke on each triangle.
        brand = QColor(DRIVER_COLOUR if block_type == "driver" else RECEIVER_COLOUR)
        back, tip = (r.right(), r.left()) if mirrored else (r.left(), r.right())
        tri = QPolygonF([QPointF(back, r.top()), QPointF(tip, r.center().y()),
                        QPointF(back, r.bottom())])
        fill = QColor(brand)
        fill.setAlpha(40)
        p.setBrush(QBrush(fill))
        outline = QPen(brand, 2.6 if selected else 2.2)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(outline)
        p.drawPolygon(tri)
        p.setPen(QPen(col["fg"], 1.6))
        if diff:
            _polarity(p, back - 11 if mirrored else back + 11)
        f = QFont(p.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["code"] if ibis else col["dim"]))
        align = Qt.AlignmentFlag.AlignRight if mirrored else Qt.AlignmentFlag.AlignLeft
        p.drawText(QRectF(r.left() + 6, r.center().y() - 7, r.width() - 12, 14),
                   align | Qt.AlignmentFlag.AlignVCenter,
                   "IBIS" if ibis else ("TX" if block_type == "driver" else "RX"))
        if block is not None and block.type == "driver" and not block.p("enabled"):
            p.setPen(QPen(col["warn"], 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r.adjusted(-3, -3, 3, 3))
    elif block_type == "tline":
        if diff:
            _pair_tube(p, r, pen, col["fill"])
        else:
            _tube(p, r, pen, col["fill"])
        defn = block.p("definition") if block is not None else "simple"
        if defn != "simple":
            f = QFont(p.font())
            f.setPointSizeF(6.5)
            p.setFont(f)
            p.setPen(QPen(col["code"]))
            p.drawText(QRectF(r.left() + 14, r.center().y() - 6, r.width() - 30, 12),
                       Qt.AlignmentFlag.AlignCenter,
                       {"stackup": "X-SECTION", "rlgc": "RLGC", "touchstone": "S-PARAM"}[defn])
    elif block_type == "coupled":
        n = max(2, n_ports // 2)
        for i in range(n):
            y = _PAIR_Y[0] + 2 * GRID * i
            _tube(p, QRectF(r.left(), y - 13, r.width(), 26), pen, col["fill"])
            if i < n - 1:
                p.setPen(QPen(col["warn"], 1.2, Qt.PenStyle.DotLine))
                for x in range(16, 90, 12):
                    p.drawLine(QPointF(x, y + 16), QPointF(x + 6, y + 24))
    elif block_type == "via":
        # Port a stays on the upper layer. Mirror the pads along with the
        # pins when this barrel returns the signal from b to a.
        p.save()
        if mirrored:
            p.translate(r.width(), 0)
            p.scale(-1, 1)
        # Each conductor has its own pad, barrel and exit pad. The two
        # paths in a pair share dimensions but no electrical connection.
        half = 12 if diff else 18
        for y in _PAIR_Y if diff else (30,):
            top, bottom = y - half, y + half
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(0, y), QPointF(6, y), QPointF(6, top),
                                      QPointF(44, top)]))
            p.drawPolyline(QPolygonF([QPointF(60, y), QPointF(54, y), QPointF(54, bottom),
                                      QPointF(16, bottom)]))
            p.setBrush(QBrush(col["fill"]))
            p.drawRect(QRectF(24, top, 12, bottom - top))
            p.setPen(QPen(col["dim"], 2.0))
            for plane in (y - 6, y + 6):
                if not diff:
                    p.drawLine(QPointF(10, plane), QPointF(15, plane))
                p.drawLine(QPointF(45, plane), QPointF(50, plane))
        if diff:
            p.setPen(pen)
            _polarity(p, 15)
        p.restore()
    elif block_type == "resistor":
        y = r.center().y()
        p.setBrush(Qt.BrushStyle.NoBrush)
        _resistor(p, QPointF(r.left(), y), QPointF(r.right(), y))
    elif block_type == "capacitor":
        y = r.center().y()
        cx = r.center().x()
        p.drawLine(QPointF(r.left(), y), QPointF(cx - 4, y))
        p.drawLine(QPointF(cx + 4, y), QPointF(r.right(), y))
        p.drawLine(QPointF(cx - 4, y - 14), QPointF(cx - 4, y + 14))
        p.drawLine(QPointF(cx + 4, y - 14), QPointF(cx + 4, y + 14))
    elif block_type == "inductor":
        y = r.center().y()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(r.left(), y), QPointF(r.left() + 6, y))
        for i in range(4):
            p.drawArc(QRectF(r.left() + 6 + i * 12, y - 6, 12, 12), 0, 180 * 16)
        p.drawLine(QPointF(r.right() - 6, y), QPointF(r.right(), y))
    elif block_type == "termination":
        p.setBrush(Qt.BrushStyle.NoBrush)
        mode = block.p("mode") if block is not None else "ground"
        if diff:
            x = 20 if mode == "split" else 30
            for y in _PAIR_Y:
                p.drawLine(QPointF(0, y), QPointF(x, y))
            if mode == "split":
                # Two half-resistors, with the centre tap AC-grounded.
                _resistor(p, QPointF(x, _PAIR_Y[0]), QPointF(x, 30))
                _resistor(p, QPointF(x, 30), QPointF(x, _PAIR_Y[1]))
                p.drawLine(QPointF(x, 30), QPointF(47, 30))
                p.setBrush(pen.color())
                p.drawEllipse(QPointF(x, 30), 2.3, 2.3)
                p.drawLine(QPointF(47, 30), QPointF(47, 38))
                for y in (38, 43):
                    p.drawLine(QPointF(38, y), QPointF(56, y))
                p.drawLine(QPointF(47, 43), QPointF(47, 53))
                _ground(p, QPointF(47, 53))
            else:
                _resistor(p, QPointF(x, _PAIR_Y[0]), QPointF(x, _PAIR_Y[1]))
        else:
            x = r.left() + 30
            p.drawLine(QPointF(r.left(), 20), QPointF(x, 20))
            _resistor(p, QPointF(x, 20), QPointF(x, 62))
            if mode in ("ground", "rc", "thevenin"):
                _ground(p, QPointF(x, 62))
            else:
                p.drawLine(QPointF(x, 62), QPointF(x, 70))
                p.drawLine(QPointF(x - 9, 70), QPointF(x + 9, 70))
        f = QFont(p.font())
        f.setPointSizeF(6.5)
        p.setFont(f)
        p.setPen(QPen(col["dim"]))
        p.drawText(QRectF(r.left(), r.bottom() - 6, r.width(), 12), Qt.AlignmentFlag.AlignCenter,
                   {"ground": "GND", "vtt": "VTT", "thevenin": "Thevenin", "rc": "RC",
                    "diff": "across pair", "split": "split + C"}.get(mode, mode))
    elif block_type == "nport":
        p.drawRect(r)
        f = QFont(p.font())
        f.setPointSizeF(7)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["code"]))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"S{n_ports}P")
    elif block_type == "pdn":
        p.drawRoundedRect(r, 6, 6)
        p.setPen(QPen(col["code"], 2.4))
        p.drawLine(QPointF(20, 20), QPointF(80, 20))
        for x in (20, 50, 80):
            p.drawLine(QPointF(x, 20), QPointF(x, 32))
            p.drawEllipse(QPointF(x, 36), 4, 4)
        f = QFont(p.font())
        f.setPixelSize(16)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 45, 100, 28), Qt.AlignmentFlag.AlignCenter, "PDN")
    elif block_type == "rail":
        # A supply: a box with its power and ground nodes named at their pins.
        p.drawRect(r)
        f = QFont(p.font())
        f.setPointSizeF(7)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["code"]))
        p.drawText(QRectF(r.left(), r.top() + 10, r.width() - 5, 20),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "VDD")
        p.drawText(QRectF(r.left(), r.top() + 50, r.width() - 5, 20),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "VSS")
    else:   # ground
        p.drawLine(QPointF(20, 0), QPointF(20, 26))
        _ground(p, QPointF(20, 26))


def _resistor(p: QPainter, a: QPointF, b: QPointF) -> None:
    """A zigzag centred between *a* and *b*, with a straight lead at each end.

    The end strokes are half as long as the others, so every slope is equal.
    """
    length = math.hypot(b.x() - a.x(), b.y() - a.y())
    ux, uy = (b.x() - a.x()) / length, (b.y() - a.y()) / length
    # The halves of a split termination are too short for the full zigzag.
    bends = 6 if length >= 36 else 4
    zigzag = length * 0.7
    lead, step = (length - zigzag) / 2, zigzag / bends
    half = step * 1.15

    def at(along: float, across: float) -> QPointF:
        return QPointF(a.x() + ux * along - uy * across, a.y() + uy * along + ux * across)

    p.drawLine(a, at(lead, 0))
    p.drawLine(at(length - lead, 0), b)
    pts = [at(lead, 0)]
    pts += [at(lead + (i + 0.5) * step, half if i % 2 else -half) for i in range(bends)]
    pts.append(at(length - lead, 0))
    p.save()
    pen = p.pen()
    pen.setWidthF(pen.widthF() * 1.25)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPolyline(QPolygonF(pts))
    p.restore()


def _ground(p: QPainter, at: QPointF) -> None:
    for i, half in enumerate((12, 8, 4)):
        y = at.y() + i * 5
        p.drawLine(QPointF(at.x() - half, y), QPointF(at.x() + half, y))


def symbol_pixmap(block_type: str, size: int = 40, *, diff: bool = False) -> QPixmap:
    """A palette icon of a block type."""
    col = _colours()
    blk = Block("x", block_type, {"diff": True} if diff else {})
    demo = physical_pins(blk.pins())
    r = body_rect(block_type, len(demo))
    pins = pin_points(block_type, demo)
    xs = [r.left(), r.right()] + [pt.x() for pt, _ in pins.values()]
    ys = [r.top(), r.bottom()] + [pt.y() for pt, _ in pins.values()]
    box = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = (size - 4) / max(box.width(), box.height())
    p.translate(2 + (size - 4 - box.width() * s) / 2 - box.left() * s,
                2 + (size - 4 - box.height() * s) / 2 - box.top() * s)
    p.scale(s, s)
    paint_symbol(p, block_type, blk, len(demo), col)
    p.setPen(QPen(col["fg"], 1.6))
    for pt, base in pins.values():
        p.drawLine(pt, base)
    p.end()
    return pm


# --- items ------------------------------------------------------------------------------

class BlockItem(QGraphicsObject):
    """One block with its labels, pins and optional receiver result."""

    def __init__(self, scene: SchematicScene, block: Block, pins: list[tuple[str, int]],
                 summary: str = "", *, mirrored: bool = False) -> None:
        super().__init__()
        # Weak, as the scene holds its blocks: a cycle would leave a scene that
        # is done with to Python's garbage collector, which runs on whichever
        # thread happens to set it off. Deleted on a solver's thread, the scene
        # leaves its Qt timer running and that crashes the program.
        self._scene_ref = weakref.ref(scene)
        self.block = block
        self.pins = physical_pins(pins)
        self._summary = summary
        self.pin_geo = pin_points(block.type, self.pins)
        self.badge: tuple[str, bool | None] | None = None
        self.swept_length_mm: float | None = None
        self._body = body_rect(block.type, len(self.pins))
        self._mirrored = mirrored
        if mirrored:
            for point, base in self.pin_geo.values():
                point.setX(self._body.width() - point.x())
                base.setX(self._body.width() - base.x())
        self._name_boxes: dict[str, QRectF] = {}
        self._pin_bounds = QRectF()
        for name, (pt, _) in self.pin_geo.items():
            # Include the label and hover halo in repaint bounds without
            # obscuring wires where the name is hidden.
            top = pt.y() - (11 if name.endswith(".n") else 43)
            self._pin_bounds = self._pin_bounds.united(QRectF(pt.x() - 19, top, 38, 54))
        cx = self._body.center().x()
        self._title = QRectF(cx - 74, self._body.top() - 34, 148, 25)
        if block.type == "ground":
            self._title = QRectF(cx - 36, self._body.bottom(), 72, 25)
        # A driver or receiver names the board signal it is on.
        self._net = self._title.translated(0, -20) if (
            block.type in ("driver", "receiver") and block.board_nets()) else QRectF()
        values_y = max(self._body.bottom() + 7, 86 if block.is_diff else 0)
        self._values = QRectF(cx - 74, values_y, 148, 44)
        self._status = QRectF(cx - 68, values_y + 23, 136, 23)
        self._hover_pin: str | None = None
        self._shape = self._make_shape()
        self._update_tip()
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        pos = block.pos or (0.0, 0.0)
        self.setPos(pos[0], pos[1])
        self.setZValue(1)

    @property
    def _scene(self) -> SchematicScene:
        scene = self._scene_ref()
        assert scene is not None                       # Qt deletes a scene's items with it
        return scene

    def n_ports(self) -> int:
        return len(self.pins)

    def pin_scene_pos(self, name: str) -> QPointF:
        if name in self.pin_geo:
            return self.mapToScene(self.pin_geo[name][0])
        # Anchor whole-pair insertions and mismatched wires at the midpoint.
        p, n = self.pin_geo[name + ".p"][0], self.pin_geo[name + ".n"][0]
        return self.mapToScene((p + n) * 0.5)

    def channels(self) -> list[tuple[str, str]]:
        """Through paths for direction arrows and branch highlighting."""
        if self.block.type not in (*SINGLE_INSERTS, "coupled"):
            return []
        return [(name, "b" + name[1:]) for name in self.pin_geo if name.startswith("a")]

    def routing_box(self) -> Rect:
        """Include optional labels so toggling annotations never moves wires."""
        box = self._body.united(self._pin_bounds)
        if self.block.type != "ground":
            box = box.united(self._title).united(self._net)
            box = box.united(self._values).united(self._status)
        else:
            # Narrow, for other wires to pass beside it.
            box.setTop(-5)
            box.setBottom(self._title.bottom())
        box = box.translated(self.pos()).adjusted(-5, -5, 5, 5)
        return box.left(), box.top(), box.right(), box.bottom()

    def label_boxes(self) -> list[QRectF]:
        """What a net name on a wire must not cover, in the scene."""
        boxes = [self._body, self._title, self._net, self._status]
        if self._summary:
            boxes.append(self._values)
        for name, (pt, _) in self.pin_geo.items():
            if self.block.type != "coupled":          # those have their pin names inside
                top = pt.y() + (0 if name.endswith(".n") else -31)
                boxes.append(QRectF(pt.x() - 19, top, 38, 31))
        return [b.translated(self.pos()) for b in boxes if not b.isNull()]

    def port(self, pin: str) -> tuple[Point, Point]:
        """Pin and the end of its straight lead outside the routing box."""
        pt = self.pin_scene_pos(pin)
        tip, base = self.pin_geo[pin if pin in self.pin_geo else pin + ".p"]
        left, top, right, _ = self.routing_box()
        if tip.x() == base.x():
            return pt.toTuple(), (pt.x(), top)
        return pt.toTuple(), (left if tip.x() < base.x() else right, pt.y())

    def boundingRect(self) -> QRectF:
        return self._shape.boundingRect().united(self._pin_bounds).adjusted(-1, -1, 1, 1)

    def shape(self) -> QPainterPath:
        # Names scale with zoom. Include only the painted boxes so wires
        # remain clickable where a label is hidden.
        shape = QPainterPath(self._shape)
        for name, rect in self._name_boxes.items():
            if self.show_pin_name(name):
                shape.addRect(rect)
        return shape

    def _make_shape(self) -> QPainterPath:
        # Label space extends beyond the body. Keep the surrounding wires
        # clickable even when they pass inside the overall bounds.
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRect(self._body.adjusted(-7, -7, 7, 7))
        for pt, _ in self.pin_geo.values():
            path.addRect(QRectF(pt.x() - 9, pt.y() - 9, 18, 18))
        path.addRect(self._title)
        if not self._net.isNull() and self._scene.layers["nets"]:
            path.addRect(self._net)
        if self.display_summary():
            path.addRect(self._values)
        if self.badge and self._scene.layers["badges"]:
            path.addRect(self._status)
        return path

    def refresh_layers(self) -> None:
        self.prepareGeometryChange()
        self._shape = self._make_shape()
        self.update()

    def display_summary(self) -> str:
        """The computed delay is the last field of a simulated line summary.
        Edge times on driver symbols remain component values.
        """
        layers = self._scene.layers
        summary = self.summary
        if self.block.type in ("tline", "coupled", "via") and summary.endswith(" ps"):
            values, sep, delay = summary.rpartition(", ")
            if sep:
                if not layers["values"]:
                    return delay if layers["delays"] else ""
                if not layers["delays"]:
                    return values
        return summary if layers["values"] else ""

    def _update_tip(self) -> None:
        lines = [self.block.id, self.summary]
        if self.block.origin.get("selected"):
            lines.append("Includes a trace segment picked on the board")
        if self.badge:
            lines.append(self.badge[0])
        if self._hover_pin:
            lines = [f"{self.block.id}.{self._hover_pin}", "Click to probe · Shift-click to add",
                     "Drag to another pin to wire"]
            if self.block.is_diff:
                lines.append("Shift-drag to a matching pin to connect both legs")
        nets = self.block.board_nets(self._hover_pin or "")
        if nets:
            lines.insert(1, "Original board · " + " / ".join(nets))
        self.setToolTip(plain("\n".join(filter(None, lines))))

    @property
    def summary(self) -> str:
        return self._summary

    @summary.setter
    def summary(self, text: str) -> None:
        resized = text != self._summary
        if resized:
            self.prepareGeometryChange()
        self._summary = text
        if resized:
            self._shape = self._make_shape()
        self._update_tip()
        self.update()

    def set_badge(self, value: tuple[str, bool | None] | None) -> None:
        if value != self.badge:
            self.prepareGeometryChange()
            self.badge = value
            self._shape = self._make_shape()
            self._update_tip()
            self.update()

    def pin_at(self, local: QPointF) -> str | None:
        for name, (pt, _base) in self.pin_geo.items():
            if (pt - local).manhattanLength() <= 9:
                return name
        for name, rect in self._name_boxes.items():
            if rect.contains(local) and self.show_pin_name(name):
                return name
        return None

    def paint(self, p: QPainter, option: QStyleOptionGraphicsItem,
              widget: QWidget | None = None) -> None:
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = self.isSelected()
        if selected:
            tint = QColor(col["sel"])
            tint.setAlpha(24)
            p.setBrush(tint)
            p.setPen(QPen(col["sel"], 1.3, Qt.PenStyle.DashLine))
            p.drawRoundedRect(self._body.adjusted(-6, -6, 6, 6), 6, 6)
        # Paint the body over the lead so the TX tip retains its rounded outline.
        p.setPen(QPen(col["fg"], 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        for pt, base in self.pin_geo.values():
            p.drawLine(base, pt)
        paint_symbol(p, self.block.type, self.block, self.n_ports(), col,
                     selected=selected, mirrored=self._mirrored)
        if self.block.origin.get("selected"):
            p.setPen(QPen(col["warn"], 2.5))
            edge = self._body.adjusted(-4, -4, 4, 4)
            for x, dx in ((edge.left(), 10), (edge.right(), -10)):
                for y, dy in ((edge.top(), 8), (edge.bottom(), -8)):
                    p.drawPolyline(QPolygonF([QPointF(x + dx, y), QPointF(x, y),
                                              QPointF(x, y + dy)]))
        self._name_boxes.clear()
        for name, (pt, base) in self.pin_geo.items():
            self._paint_pin(p, name, pt, base, col)
        self._paint_labels(p, selected, col)

    def show_pin_name(self, name: str) -> bool:
        mode = self._scene.pin_names
        ref = f"{self.block.id}.{name}"
        port = port_ref(ref)
        return (mode == "all" or (mode == "selected" and self.isSelected())
                or (mode == "selected" and ref in self._scene.probed_pins)
                or self._hover_pin == name
                or self._scene.highlighted_probe in (ref, port))

    def _paint_pin(self, p: QPainter, name: str, pt: QPointF, base: QPointF,
                   col: dict[str, QColor]) -> None:
        ref = f"{self.block.id}.{name}"
        port = port_ref(ref)
        hot = name == self._hover_pin or self._scene.highlighted_probe in (ref, port)
        mapped = self._scene.probe_colours.get(ref) or self._scene.probe_colours.get(port)
        ink = QColor(mapped) if mapped else col["accent"]
        if hot or ref in self._scene.probed_pins:
            p.setPen(QPen(ink if hot else col["sel"], 2.1 if hot else 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 9, 9)
        is_dot = self._scene.layers["junctions"] and (self.block.id, name) in self._scene._dots
        p.setPen(QPen(ink, 2 if mapped else 1.4))
        p.setBrush(ink if hot or is_dot else col["bg"])
        radius = PIN_R + (1.5 if hot else 0.5 if is_dot else 0.0)
        p.drawEllipse(pt, radius, radius)
        if not self.show_pin_name(name):
            return
        # Centre each name above its marker. Selected pins get a colour key
        # large enough to read at typical bus-fit scales. Multi-row ports use
        # the space in their own channel to avoid the preceding row of pins.
        keyed = bool(mapped or hot or self.isSelected() or ref in self._scene.probed_pins)
        font = QFont(p.font())
        zoom = max(0.1, abs(p.transform().m11()))
        inside = self.block.type == "coupled"
        maximum = 16 if inside else 24 if keyed else 19
        label = name
        if self.block.is_diff:
            pin, _, leg = name.partition(".")
            label = f"{pin}.{leg.upper()}" if self.block.type in ("tline", "via") else leg.upper()
            maximum = 16
        if self.block.type == "nport":
            maximum = min(maximum, 17)  # clear the pin in the row above
        font.setPixelSize(min(maximum, max(14, round((13 if keyed else 11) / zoom))))
        font.setBold(True)
        while QFontMetricsF(font).horizontalAdvance(label) > 25 and font.pixelSize() > 10:
            font.setPixelSize(font.pixelSize() - 1)
        p.setFont(font)
        width = QFontMetricsF(font).horizontalAdvance(label)
        box = QRectF(0, 0, max(20, width + 8), font.pixelSize() + 6)
        if inside:
            offset = box.width() * 0.5 + 9
            box.moveCenter(QPointF(base.x() + math.copysign(offset, base.x() - pt.x()), pt.y()))
        elif self.block.type == "ground":
            box.moveCenter(pt + QPointF(7 + box.width() * 0.5, 3))       # its wire comes from above
        elif name.endswith(".n"):
            box.moveCenter(pt + QPointF(0, 11 + box.height() * 0.5))
        else:
            box.moveCenter(pt - QPointF(0, 11 + box.height() * 0.5))
        self._name_boxes[name] = box
        if keyed:
            fill = ink if mapped or hot else col["sel"]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(box, 5, 5)
            brightness = 0.299 * fill.red() + 0.587 * fill.green() + 0.114 * fill.blue()
            p.setPen(QColor("#111820" if brightness > 145 else "#ffffff"))
        else:
            p.setPen(col["dim"])
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def _paint_labels(self, p: QPainter, selected: bool, col: dict[str, QColor]) -> None:
        # Pixel sizes are in scene units. Compensate for a zoomed-out
        # overview up to the space available between adjacent branches.
        zoom = max(0.1, abs(p.transform().m11()))
        size = min(18, max(13, round(10 / zoom)))
        f = QFont(p.font())
        f.setPixelSize(max(16, size))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["sel"] if selected else col["fg"]))
        title = QFontMetricsF(f).elidedText(self.block.id, Qt.TextElideMode.ElideMiddle,
                                           self._title.width())
        p.drawText(self._title, Qt.AlignmentFlag.AlignCenter, title)
        if not self._net.isNull() and self._scene.layers["nets"]:
            p.setPen(QPen(col["accent"]))
            p.drawText(self._net, Qt.AlignmentFlag.AlignCenter, QFontMetricsF(f).elidedText(
                " / ".join(self.block.board_nets()), Qt.TextElideMode.ElideMiddle,
                self._net.width()))
        f.setPixelSize(size)
        # Computed summaries include delay in place of length. Keep length
        # visible when exploring how changes affect the simulation.
        if (self._scene.layers["values"] and self.block.type == "tline"
                and self.block.p("definition") == "simple"
                and " mm" not in self.summary):
            mm = self.swept_length_mm
            length = f"{mm if mm is not None else self.block.p('length_mm'):g} mm"
            f.setPixelSize(min(size, 13 if self.block.is_diff or len(length) > 7 else 16))
            p.setFont(f)
            p.drawText(self._body.adjusted(4, 0, -10, 0), Qt.AlignmentFlag.AlignCenter,
                       length)
        if self.display_summary():
            f.setPixelSize(size)
            f.setBold(False)
            p.setFont(f)
            p.setPen(QPen(col["dim"]))
            p.drawText(self._values, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       self._summary_label(QFontMetricsF(f)))
        if self.badge and self._scene.layers["badges"]:
            text, passed = self.badge
            ink = col["dim" if passed is None else "ok" if passed else "err"]
            f.setBold(True)
            f.setPixelSize(min(size, 17))
            while f.pixelSize() > 10 and QFontMetricsF(f).horizontalAdvance(text) > 126:
                f.setPixelSize(f.pixelSize() - 1)
            p.setFont(f)
            p.setPen(QPen(ink, 1.1))
            p.setBrush(col["fill"])
            p.drawRoundedRect(self._status, 6, 6)
            p.drawText(self._status, Qt.AlignmentFlag.AlignCenter, text)

    def _summary_label(self, metrics: QFontMetricsF) -> str:
        """Wrap at field boundaries so a value never loses its units.
        The full computed summary remains available in the tooltip."""
        text = self.display_summary()
        if self.block.type in ("via", "coupled") or (self.block.type == "tline"
                                                     and self.block.p("definition") != "touchstone"):
            text = text.replace(" ohm", " Ω")
        width = self._values.width()
        if metrics.horizontalAdvance(text) <= width:
            return text
        if not self.badge or not self._scene.layers["badges"]:
            parts = text.split(", ")
            for i in range(len(parts) - 1, 0, -1):
                first, last = ", ".join(parts[:i]), ", ".join(parts[i:])
                if metrics.horizontalAdvance(first) <= width:
                    if metrics.horizontalAdvance(last) > width and len(parts) > i + 1:
                        last = "… " + parts[-1]
                    return first + "\n" + metrics.elidedText(last, Qt.TextElideMode.ElideMiddle, width)
        return metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, width)

    # --- interaction ---------------------------------------------------------------

    def itemChange(self, change, value):  # noqa: N802 - Qt override
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange:
            v = value if isinstance(value, QPointF) else QPointF(value)
            return QPointF(snap(v.x()), snap(v.y()))
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged
                and self.scene() is not None):
            self._scene.reroute()
        return super().itemChange(change, value)

    def hoverMoveEvent(self, event) -> None:  # noqa: N802
        pin = self.pin_at(event.pos())
        if pin != self._hover_pin:
            self._hover_pin = pin
            self._update_tip()
            self._scene.pin_hovered.emit(f"{self.block.id}.{pin}" if pin else "")
            self.setCursor(Qt.CursorShape.CrossCursor if pin else Qt.CursorShape.SizeAllCursor)
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_pin:
            self._hover_pin = None
            self._update_tip()
            self._scene.pin_hovered.emit("")
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        pin = self.pin_at(event.pos())
        if pin is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = None
            self._scene.start_wire(self, pin)
            event.accept()
            return
        self._press_pos = QPointF(self.pos())
        if event.button() == Qt.MouseButton.LeftButton:
            self._scene.block_pressed.emit(self.block.id)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        start = getattr(self, "_press_pos", None)
        if start is None:
            # The pin press bypassed QGraphicsItem. Its default release would
            # select the body and discard the previous Shift-click probes.
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if start != self.pos():
            self._scene.blocks_moved.emit()
        self._press_pos = None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._scene.block_activated.emit(self.block.id)
        super().mouseDoubleClickEvent(event)


def _net_font() -> QFont:
    font = QFont()
    font.setPixelSize(14)
    return font


class WireItem(QGraphicsPathItem):
    """A wire between two pins, routed orthogonally."""

    def __init__(self, a: str, b: str, ok: bool) -> None:
        super().__init__()
        self.a, self.b = a, b
        self.ok = ok
        self.emphasised = False
        self.crossings: set[Point] = set()
        self.direction = 0
        #: The board net both ends came from, and where its name is drawn.
        self.net = ""
        self.label: tuple[str, QRectF] | None = None
        self.setToolTip(plain(f"{a} — {b}"))
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @staticmethod
    def route_path(points: list[Point]) -> QPainterPath:
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(*point)
        return path

    def shape(self) -> QPainterPath:
        from PySide6.QtGui import QPainterPathStroker
        st = QPainterPathStroker()
        st.setWidth(10)
        return st.createStroke(self.path())

    def boundingRect(self) -> QRectF:  # noqa: N802
        box = super().boundingRect()
        return box.united(self.label[1]) if self.label else box

    def paint(self, p: QPainter, option, widget=None) -> None:
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.isSelected() or self.emphasised
        c = col["err"] if not self.ok else col["sel"] if active else col["accent"]
        # Break the lower stroke at an unavoidable crossing. A connection
        # between branches of the same pin is explicitly dotted instead.
        if self.crossings:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col["bg"])
            for point in self.crossings:
                p.drawEllipse(QPointF(*point), 5.5, 5.5)
            # Or the path is filled and hides the wires inside its bends.
            p.setBrush(Qt.BrushStyle.NoBrush)
        if self.isSelected():
            halo = QColor(c)
            halo.setAlpha(68)
            p.setPen(QPen(halo, 10))
            p.drawPath(self.path())
        p.setPen(QPen(c, 3.2 if active else 1.8,
                      Qt.PenStyle.SolidLine if self.ok else Qt.PenStyle.DashLine))
        p.drawPath(self.path())
        if self.label:
            text, box = self.label
            p.setFont(_net_font())
            p.setPen(QPen(c if active else col["fg"]))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        if self.direction:
            # Use a straight span only, away from the label/connection points.
            path = self.path()
            pts = [QPointF(path.elementAt(i).x, path.elementAt(i).y)
                   for i in range(path.elementCount())]
            if len(pts) > 1:
                a, b = max(zip(pts, pts[1:], strict=False),
                           key=lambda pair: (pair[1] - pair[0]).manhattanLength())
                span = (b - a).manhattanLength()
                if span >= 32:
                    centre = (a + b) * 0.5
                    step = (b - a) * (self.direction / span)
                    perp = QPointF(-step.y(), step.x())
                    p.setBrush(c)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawPolygon(QPolygonF([centre + step * 6, centre - step * 5 + perp * 5,
                                            centre - step * 5 - perp * 5]))


# --- scene ------------------------------------------------------------------------------

class SchematicScene(QGraphicsScene):
    """See the module docstring. Signals carry what changed; the window
    applies it to the topology and calls :meth:`sync`."""

    pin_hovered = Signal(str)                     # physical probe ref, or "" on leave
    pin_clicked = Signal(str, bool)               # physical probe ref, Shift held
    block_pressed = Signal(str)
    wire_requested = Signal(str, str)              # pin ref, pin ref
    blocks_moved = Signal()
    delete_requested = Signal(list, list)          # block ids, wires (pairs)
    block_activated = Signal(str)
    add_requested = Signal(str, float, float)      # type, scene x, y
    insert_requested = Signal(str, str, str, float, float)  # type, pins, scene x, y
    context_requested = Signal(str, object)        # block id, global QPoint

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.blocks: dict[str, BlockItem] = {}
        self.wires: list[WireItem] = []
        self.topo: Topology | None = None
        self.pin_names = "all"
        self.layers = {key: default for key, (_, default) in _LAYERS.items()}
        self.probe_colours: dict[str, str] = {}
        self.probed_pins: set[str] = set()
        self.highlighted_probe = ""
        self._pin_moved = False
        self._dots: set[tuple[str, str]] = set()
        self._junctions: set[Point] = set()
        self._router = Router([])
        self._drag_from: tuple[BlockItem, str] | None = None
        self._pair_drag = False
        self._target: tuple[str, str] | None = None
        self._insert: tuple[WireItem, str, QPointF] | None = None
        self._rubber: QGraphicsPathItem | None = None
        self.selectionChanged.connect(self._highlight_selection)
        self.setSceneRect(QRectF(-2000, -2000, 6000, 4000))

    def sync(self, topo: Topology, summaries: dict[str, str] | None = None) -> None:
        """Rebuild every item from *topo*, keeping the selection."""
        selected = self.selected_block_ids()
        sel_wires = {(w.a, w.b) for w in self.selected_wires()}
        self.blocks.clear()
        self.wires.clear()
        self.clear()
        self._drag_from = None
        self._target = None
        self._insert = None
        self._rubber = None
        self.topo = topo
        summaries = summaries or {}
        mirrored = mirrored_blocks(topo)
        for b in topo.blocks:
            item = BlockItem(self, b, topo.pins_of(b), summaries.get(b.id, ""),
                             mirrored=b.id in mirrored)
            self.addItem(item)
            self.blocks[b.id] = item
            if b.id in selected:
                item.setSelected(True)

        def pin_nets(ref: str) -> tuple[str, ...]:
            name, _, pin = ref.partition(".")
            item = self.blocks.get(name)
            return item.block.board_nets(pin) if item else ()

        for a, c in topo.physical_wires():
            w = WireItem(a, c, self._is_pin(a) and self._is_pin(c))
            nets = pin_nets(a)
            if nets and nets == pin_nets(c):
                # An edited connection may no longer join the same source net.
                w.setToolTip(plain(f"{a} — {c}\nOriginal board · {' / '.join(nets)}"))
                w.net = nets[0] if len(nets) == 1 else ""
            self.addItem(w)
            self.wires.append(w)
            if (a, c) in sel_wires:
                w.setSelected(True)
        self.reroute()
        if self.layers["directions"]:
            self._directions()
        # Large imported buses can extend past the default panning area.
        bounds = self.itemsBoundingRect().adjusted(-200, -200, 200, 200)
        self.setSceneRect(self.sceneRect().united(bounds))
        self._highlight_selection()
        self.update()

    def set_probe_colours(self, colours: dict[str, str]) -> None:
        if colours != self.probe_colours:
            self.probe_colours = dict(colours)
            self.update()

    def pin_probe_selection(self, probes: list[str]) -> None:
        """An explicit probe is separate from Qt selection and cannot be deleted."""
        selected = set(probes)
        if selected != self.probed_pins:
            self.probed_pins = selected
            self.update()

    def highlight_probe(self, probe: str) -> None:
        if probe != self.highlighted_probe:
            old = self.highlighted_probe
            self.highlighted_probe = probe
            for name in (old, probe):
                block = self.blocks.get(name.partition(".")[0])
                if block is not None:
                    block.update()

    def set_layer(self, key: str, enabled: bool) -> None:
        self.layers[key] = enabled
        if key == "nets":
            self._label_nets()
        if key == "directions":
            self._directions()
        elif key in ("values", "delays", "badges"):
            for item in self.blocks.values():
                item.refresh_layers()
        self.update()

    def _directions(self) -> None:
        """Nominal travel away from the driver, independent of wire order.

        Follow the two terminals of passive components and each separate
        channel of a coupled line. Never assume an ordering of S-ports,
        or a unique source for a multiply driven component.
        """
        for wire in self.wires:
            wire.direction = 0
        if not self.layers["directions"]:
            return
        adj: dict[str, set[str]] = {}
        sources = set()

        def join(a: str, b: str) -> None:
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)

        for bid, item in self.blocks.items():
            block = item.block
            if block.type == "driver" and block.p("enabled"):
                sources.update(f"{bid}.{name}" for name in item.pin_geo)
            for near, far in item.channels():
                join(f"{bid}.{near}", f"{bid}.{far}")
        for wire in self.wires:
            if wire.ok:
                join(wire.a, wire.b)

        depths: dict[str, int] = {}
        while sources:
            root = sources.pop()
            depth = {root: 0}
            queue = deque([root])
            while queue:
                parent = queue.popleft()
                for child in adj.get(parent, ()):
                    if child not in depth:
                        depth[child] = depth[parent] + 1
                        queue.append(child)
            others = sources.intersection(depth)
            if others:
                sources.difference_update(others)
            else:
                depths.update(depth)
        for wire in self.wires:
            if wire.ok and wire.a in depths and wire.b in depths:
                wire.direction = depths[wire.b] - depths[wire.a]

    def set_badges(self, badges: dict[str, tuple[str, bool | None]]) -> None:
        """Replace receiver annotations without changing selection or topology.

        Values are (display text, pass/fail or unknown) for the active run.
        A sync or an empty mapping removes them.
        """
        for bid, item in self.blocks.items():
            if item.block.type == "receiver":
                item.set_badge(badges.get(bid))

    def _is_pin(self, ref: str) -> bool:
        bid, _, name = ref.partition(".")
        item = self.blocks.get(bid)
        return item is not None and name in item.pin_geo

    def _port(self, ref: str) -> tuple[Point, Point] | None:
        bid, _, pin = ref.partition(".")
        item = self.blocks.get(bid)
        if item is None:
            return None
        if pin not in item.pin_geo:
            # Keep a stale wire selectable after a change of pin type.
            pin = port_ref(pin)
            if pin not in item.pin_geo and pin + ".p" not in item.pin_geo:
                return None
        return item.port(pin)

    def _offset(self, a: str, b: str) -> float:
        """Nest the elbows of the two legs of a pair or the channels of a bundle."""
        if mate_wire(a, b):
            return 10.0 if a.endswith(".p") else -10.0
        offsets = []
        for ref in (a, b):
            bid, _, pin = ref.partition(".")
            item = self.blocks[bid]
            if item.block.type == "coupled" and pin in item.pin_geo:
                offsets.append(10.0 * ((item.n_ports() // 2 + 1) / 2 - int(pin[1:])))
        return sum(offsets) / len(offsets) if offsets else 0.0

    def _preview(self, a: str, b: str, router: Router) -> QPainterPath:
        first, last = self._port(a), self._port(b)
        if first is None or last is None:
            return QPainterPath()
        points = router.route(first[0], first[1], last[1], last[0], offset=self._offset(a, b))
        return WireItem.route_path(points)

    def reroute(self) -> None:
        """Reconsider every route on a move, including wires under the moved block."""
        self._router = Router([block.routing_box() for block in self.blocks.values()])
        self._junctions.clear()
        refs = {}
        for w in self.wires:
            for ref in (w.a, w.b):
                if ref not in refs and (port := self._port(ref)) is not None:
                    refs[ref] = port
        counts: dict[str, int] = {}

        def priority(wire: WireItem) -> tuple[bool, float]:
            # Lay down straight trunks before adding the branches at their taps.
            a, b = refs[wire.a][0], refs[wire.b][0]
            return a[1] != b[1], abs(a[0] - b[0]) + abs(a[1] - b[1])

        routed: list[tuple[WireItem, Segment]] = []
        valid = [w for w in self.wires if w.a in refs and w.b in refs]
        for order, wire in enumerate(sorted(valid, key=priority)):
            a, start = refs[wire.a]
            b, end = refs[wire.b]
            points = self._router.route(a, start, end, b, offset=self._offset(wire.a, wire.b))
            wire.setPath(WireItem.route_path(points))
            wire.setZValue(order / (1 + len(valid)))
            wire.crossings.clear()
            for ref in (wire.a, wire.b):
                counts[ref] = counts.get(ref, 0) + 1
            for segment in pairwise(points):
                for other, track in routed:
                    point = intersection(segment, track)
                    if point is None or point in (a, b):
                        continue
                    if wire.a in (other.a, other.b) or wire.b in (other.a, other.b):
                        self._junctions.add(point)
                    else:
                        wire.crossings.add(point)
            routed.extend((wire, segment) for segment in pairwise(points))
        self._dots = {(r.partition(".")[0], r.partition(".")[2])
                      for r, n in counts.items() if n >= 2}
        self._label_nets()
        self.update()

    def _label_nets(self) -> None:
        """Write the board's net names along the wires: on every wire of a
        coupled section, where several run together, and otherwise once for a
        net no driver or receiver names. A name that would cover something is
        left to the tooltip."""
        for w in self.wires:
            if w.label:
                w.prepareGeometryChange()
                w.label = None
        if not self.layers["nets"] or not any(w.net for w in self.wires):
            return
        cell = 200.0
        taken: dict[tuple[int, int], list[tuple[QRectF, WireItem | None]]] = {}

        def cells(r: QRectF) -> list[tuple[int, int]]:
            return [(i, j) for i in range(math.floor(r.left() / cell),
                                          math.floor(r.right() / cell) + 1)
                    for j in range(math.floor(r.top() / cell), math.floor(r.bottom() / cell) + 1)]

        def take(r: QRectF, owner: WireItem | None) -> None:
            for key in cells(r):
                taken.setdefault(key, []).append((r, owner))

        ends = {n for b in self.blocks.values() if b.block.type in ("driver", "receiver")
                for n in b.block.board_nets()}
        spans: dict[int, list[Segment]] = {}
        for item in self.blocks.values():
            for box in item.label_boxes():
                take(box, None)
        for w in self.wires:
            path = w.path()
            points = [(path.elementAt(i).x, path.elementAt(i).y)
                      for i in range(path.elementCount())]
            spans[id(w)] = list(pairwise(points))
            for (x, y), (u, v) in pairwise(points):
                take(QRectF(min(x, u) - 2, min(y, v) - 2, abs(u - x) + 4, abs(v - y) + 4), w)

        metrics = QFontMetricsF(_net_font())

        def place(w: WireItem) -> bool:
            flat = sorted((s for s in spans[id(w)] if s[0][1] == s[1][1]),
                          key=lambda s: -abs(s[1][0] - s[0][0]))
            for (x, y), (u, _v) in flat:
                lo, hi = min(x, u) + 6, max(x, u) - 6
                want = metrics.horizontalAdvance(w.net) + 2
                width = min(want, hi - lo)
                if width < min(want, 64):
                    break
                free = hi - lo - width
                for share in (0.5, 0.25, 0.75, 0.0, 1.0):
                    box = QRectF(lo + share * free, y - 20, width, 17)
                    if all(not box.intersects(r) for key in cells(box)
                           for r, owner in taken.get(key, ()) if owner is not w):
                        w.prepareGeometryChange()
                        w.label = (metrics.elidedText(w.net, Qt.TextElideMode.ElideMiddle, width),
                                   box)
                        take(box, None)
                        return True
            return False

        rest = []
        for w in self.wires:
            kinds = {self.blocks[r.partition(".")[0]].block.type
                     for r in (w.a, w.b) if r.partition(".")[0] in self.blocks}
            if not w.net or kinds & {"driver", "receiver"}:
                continue
            if "coupled" not in kinds or not place(w):
                rest.append(w)
        named = ends | {w.net for w in self.wires if w.label}
        for w in rest:
            if w.net not in named and place(w):
                named.add(w.net)

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        p = painter
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.layers["junctions"] and self._junctions:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col["accent"])
            for point in self._junctions:
                p.drawEllipse(QPointF(*point), 3.6, 3.6)
        if self._drag_from is not None:
            self._draw_targets(p, col, *self._drag_from)
        if self._insert is not None:
            wire, kind, at = self._insert
            p.setPen(QPen(col["ok"], 3.5))
            p.drawPath(wire.path())
            paired = kind in PAIR_INSERTS
            if paired:
                mate = self.pair_mate(wire.a, wire.b)
                if mate:
                    p.drawPath(mate.path())
            p.setPen(QPen(col["ok"], 1.6, Qt.PenStyle.DashLine))
            p.setBrush(col["bg"])
            box = body_rect(kind.removeprefix("diff_"), 4 if paired else 1).translated(at)
            p.drawRoundedRect(box, 6, 6)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, "Insert P + N" if paired else "Insert")

    def _draw_targets(self, p: QPainter, col: dict[str, QColor], source: BlockItem, pin: str) -> None:
        ink = col["ok"]
        for bid, item in self.blocks.items():
            for name in item.pin_geo:
                if item is source and name == pin:
                    continue
                at = item.pin_scene_pos(name)
                hot = self._target == (bid, name)
                p.setPen(QPen(ink, 2.4 if hot else 1.3))
                p.setBrush(Qt.BrushStyle.NoBrush)
                r = 10 if hot else 8
                p.drawEllipse(at, r, r)
                if hot:
                    label = f"{bid}.{name[:-2]} (P + N)" if self._pair_drag else f"{bid}.{name}"
                    f = QFont(p.font())
                    f.setPixelSize(13)
                    p.setFont(f)
                    box = QRectF(0, 0, QFontMetricsF(f).horizontalAdvance(label) + 18, 24)
                    box.moveCenter(at + QPointF(0, -29))
                    p.setPen(QPen(ink, 1.2))
                    p.setBrush(col["bg"])
                    p.drawRoundedRect(box, 5, 5)
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        p = painter
        rect = QRectF(rect)
        t = _T()
        p.fillRect(rect, QColor(t["bg"]))
        if not self.layers["grid"]:
            return
        p.setPen(QPen(QColor(t["gridline"]), 0))
        # Show the actual snap pitch when there is room for it, then thin
        # the grid as we zoom out instead of generating invisible points.
        step = GRID
        while step * abs(p.transform().m11()) < 13 and step < 16 * GRID:
            step *= 2
        x0 = math.floor(rect.left() / step) * step
        y0 = math.floor(rect.top() / step) * step
        pts = []
        y = y0
        while y < rect.bottom():
            x = x0
            while x < rect.right():
                pts.append(QPointF(x, y))
                x += step
            y += step
        if len(pts) < 40000:
            p.drawPoints(pts)

    # --- selection ---------------------------------------------------------------

    def clear_for_probe(self) -> None:
        """Clear the selection without sending an intermediate focus to the graph."""
        if self.selectedItems():
            with QSignalBlocker(self):
                self.clearSelection()
            self._highlight_selection()

    def _highlight_selection(self) -> None:
        """Follow a selected branch through lines up to its first junction.

        Never select extra items. Deleting a receiver must leave its stub
        intact, even though both sides of that stub are emphasised.
        """
        incident: dict[str, list[WireItem]] = {}
        through: dict[str, str] = {}
        pending = self.selected_wires()
        selected = set(self.selected_block_ids())
        for bid, item in self.blocks.items():
            if item.block.type in ("tline", "coupled", "via"):
                for a, b in item.channels():
                    through[f"{bid}.{a}"] = f"{bid}.{b}"
                    through[f"{bid}.{b}"] = f"{bid}.{a}"
        for wire in self.wires:
            for ref in (wire.a, wire.b):
                incident.setdefault(ref, []).append(wire)
                if ref.partition(".")[0] in selected:
                    pending.append(wire)
        active: set[WireItem] = set()
        while pending:
            wire = pending.pop()
            if wire in active:
                continue
            active.add(wire)
            for ref in (wire.a, wire.b):
                other = through.get(ref)
                if other and len(incident[ref]) == len(incident.get(other, ())) == 1:
                    pending.extend(incident[other])
        for wire in self.wires:
            if wire.emphasised != (wire in active):
                wire.emphasised = wire in active
                wire.update()

    def selected_block_ids(self) -> list[str]:
        return [i.block.id for i in self.selectedItems() if isinstance(i, BlockItem)]

    def selected_wires(self) -> list[WireItem]:
        return [i for i in self.selectedItems() if isinstance(i, WireItem)]

    def select_block(self, block_id: str | None) -> None:
        self.clearSelection()
        if block_id and block_id in self.blocks:
            self.blocks[block_id].setSelected(True)

    def positions(self) -> dict[str, tuple[float, float]]:
        return {bid: (item.pos().x(), item.pos().y()) for bid, item in self.blocks.items()}

    # --- wiring ------------------------------------------------------------------

    def start_wire(self, item: BlockItem, pin: str) -> None:
        self._cancel_wire()
        self._drag_from = (item, pin)
        self._pair_drag = False
        self._pin_moved = False
        self._rubber = QGraphicsPathItem()
        pen = QPen(_colours()["sel"], 1.5, Qt.PenStyle.DashLine)
        self._rubber.setPen(pen)
        self._rubber.setZValue(5)
        self.addItem(self._rubber)
        self.update()

    def _cancel_wire(self) -> None:
        self._drag_from = None
        self._target = None
        if self._rubber is not None:
            self.removeItem(self._rubber)
            self._rubber = None
            self.update()

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self.items(event.scenePos()):
            self.block_pressed.emit("")
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._drag_from is not None and self._rubber is not None:
            item, pin = self._drag_from
            delta = event.screenPos() - event.buttonDownScreenPos(Qt.MouseButton.LeftButton)
            if delta.manhattanLength() >= QApplication.startDragDistance():
                self._pin_moved = True
            a = item.pin_scene_pos(pin)
            b = event.scenePos()
            self._target = self.pin_near(b)
            if self._target == (item.block.id, pin):
                self._target = None
            col = _colours()
            if self._target is not None:
                bid, name = self._target
                self._pair_drag = _both_legs(pin, name, event.modifiers())
                src, dst = f"{item.block.id}.{pin}", f"{bid}.{name}"
                # A preview must not reserve lanes for subsequent moves.
                preview = Router(self._router.boxes)
                preview.tracks = self._router.tracks.copy()
                if self._pair_drag:
                    path = self._preview(src[:-2] + ".p", dst[:-2] + ".p", preview)
                    path.addPath(self._preview(src[:-2] + ".n", dst[:-2] + ".n", preview))
                else:
                    path = self._preview(src, dst, preview)
                ink = col["ok"]
            else:
                path = QPainterPath(a)
                path.lineTo(b.x(), a.y())
                path.lineTo(b)
                ink = col["sel"]
            self._rubber.setPen(QPen(ink, 2, Qt.PenStyle.DashLine))
            self._rubber.setPath(path)
            self.update()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._drag_from is not None:
            item, pin = self._drag_from
            self._cancel_wire()
            target = self.pin_near(event.scenePos())
            # Let the scene release its mouse grab before the topology changes.
            super().mouseReleaseEvent(event)
            if not self._pin_moved and item.pin_at(item.mapFromScene(event.scenePos())) == pin:
                additive = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.pin_clicked.emit(f"{item.block.id}.{pin}", additive)
            elif target is not None and target != (item.block.id, pin):
                bid, name = target
                if _both_legs(pin, name, event.modifiers()):
                    pin, name = pin[:-2], name[:-2]
                self.wire_requested.emit(f"{item.block.id}.{pin}", f"{bid}.{name}")
            return
        super().mouseReleaseEvent(event)

    def pin_near(self, pos: QPointF) -> tuple[str, str] | None:
        best = None
        best_d = 12.0
        for bid, item in self.blocks.items():
            for name in item.pin_geo:
                d = (item.pin_scene_pos(name) - pos).manhattanLength()
                if d < best_d:
                    best, best_d = (bid, name), d
        return best

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._drag_from is not None:
            self._cancel_wire()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            ids = self.selected_block_ids()
            wires = [(w.a, w.b) for w in self.selected_wires()]
            if ids or wires:
                self.delete_requested.emit(ids, wires)
                event.accept()
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        item = self.itemAt(event.scenePos(), self.views()[0].transform() if self.views()
                           else QTransform())
        if isinstance(item, BlockItem):
            if not item.isSelected():
                self.clearSelection()
                item.setSelected(True)
            self.context_requested.emit(item.block.id, event.screenPos())
            return
        if isinstance(item, WireItem):
            menu = QMenu()
            act = menu.addAction("Delete wire")
            if menu.exec(event.screenPos()) == act:
                self.delete_requested.emit([], [(item.a, item.b)])
            return
        menu = QMenu()
        sp = event.scenePos()
        for t, label in PALETTE.items():
            a = menu.addAction(f"Add {label.lower()}")
            a.setData(t)
        chosen = menu.exec(event.screenPos())
        if chosen is not None:
            self.add_requested.emit(str(chosen.data()), snap(sp.x()), snap(sp.y()))

    # --- palette drops ------------------------------------------------------------

    def pair_mate(self, a: str, b: str) -> WireItem | None:
        """Find the unique other conductor between the same two ports."""
        mate = mate_wire(a, b)
        if mate is None:
            return None
        matches = [w for w in self.wires if w.ok and (w.a, w.b) in (mate, mate[::-1])]
        return matches[0] if len(matches) == 1 else None

    def _insertion(self, kind: str, pos: QPointF, both: bool = False,
                   ) -> tuple[WireItem, str, QPointF] | None:
        """Single elements split one conductor. Pair elements require both.

        *both*: a line or via goes in as a pair, across P and N."""
        if both:
            kind = BOTH_LEGS.get(kind, kind)
        paired = kind in PAIR_INSERTS
        if not paired and kind not in SINGLE_INSERTS:
            return None
        hits = self.items(pos)
        if len(hits) != 1 or not isinstance(hits[0], WireItem):
            return None
        wire = hits[0]
        if not wire.ok or (paired and not self.pair_mate(wire.a, wire.b)):
            return None
        if any(w is not wire and {w.a, w.b} == {wire.a, wire.b} for w in self.wires):
            return None
        origin = pos - body_rect(kind.removeprefix("diff_")).center()
        if paired:
            origin.setY(origin.y() + (GRID if wire.a.endswith(".p") else -GRID))
        return wire, kind, QPointF(snap(origin.x()), snap(origin.y()))

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            kind = bytes(event.mimeData().data(BLOCK_MIME).data()).decode()
            self._insert = self._insertion(kind, event.scenePos(), _shift(event))
            self.update()
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._insert = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            t = bytes(event.mimeData().data(BLOCK_MIME).data()).decode()
            sp = event.scenePos()
            self._insert = None
            self.update()
            insert = self._insertion(t, sp, _shift(event))
            if insert is not None:
                wire, kind, pos = insert
                self.insert_requested.emit(kind, wire.a, wire.b, pos.x(), pos.y())
            else:
                self.add_requested.emit(t, snap(sp.x() - 30), snap(sp.y() - 30))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


def _shift(event) -> bool:
    return bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)


def _both_legs(pin: str, other: str, modifiers: Qt.KeyboardModifier) -> bool:
    return bool(modifiers & Qt.KeyboardModifier.ShiftModifier and mate_wire(pin, other))


class _ModeControls(QFrame):
    """Keep the palette toggle separate from the three exclusive canvas modes."""

    mode_requested = Signal(str)

    def __init__(self, viewport: QWidget) -> None:
        super().__init__(viewport)
        self.setObjectName("canvasModes")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._icons: dict[QToolButton, str] = {}

        def tool(name: str, glyph: str, tip: str) -> QToolButton:
            button = QToolButton(self)
            button.setText(name)
            button.setAccessibleName(name)
            button.setToolTip(plain(f"{name} — {tip}"))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(22, 22))
            button.setCheckable(True)
            self._icons[button] = glyph
            button.toggled.connect(self.apply_theme)
            row.addWidget(button)
            return button

        self.blocks = tool("Blocks", "chip", "Show or hide the block palette")
        row.addSpacing(8)
        group = QButtonGroup(self)
        self.buttons = {}
        for name, glyph, tip in (
            ("Draft", "junction", "Draw on the full canvas. Live results stay in the background."),
            ("Probe", "signal", "Select a wire, pin or block to inspect waveforms."),
            ("Compare", "compare", "Pin the current run as A and compare subsequent results as B."),
        ):
            button = tool(name, glyph, tip)
            group.addButton(button)
            button.clicked.connect(lambda _checked, mode=name: self.mode_requested.emit(mode))
            self.buttons[name] = button
        themed_style(self, lambda t: (
            "QFrame#canvasModes { background: transparent; border: none; }"
            f"QToolButton {{ background: {t['bg_alt']}; color: {t['fg_muted']};"
            f"border: 1px solid {t['border']}; border-radius: 7px; padding: 5px 7px; }}"
            f"QToolButton:checked {{ background: {t['bg_selection']}; color: {t['accent']};"
            f"border-color: {t['accent_btn']}; }}"
            f"QToolButton:hover {{ background: {t['bg_hover_strong']}; color: {t['fg_strong']};"
            f"border-color: {t['accent']}; }}"
            f"QToolButton:pressed {{ background: {t['bg_selection']}; }}"
            f"QToolButton:disabled {{ color: {t['fg_dim']}; }}"
        ))
        self.apply_theme()

    def apply_theme(self) -> None:
        t = _T()
        for button, glyph in self._icons.items():
            button.setIcon(icon(glyph, t["accent" if button.isChecked() else "fg_muted"]))

    def place(self, width: int) -> None:
        # Use the real label widths so display scaling cannot clip Compare.
        for button in self._icons:
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if self.sizeHint().width() + 16 > width:
            for button in self._icons:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.adjustSize()
        self.move(max(0, (width - self.width()) // 2), 8)
        self.raise_()


class SchematicView(QGraphicsView):
    """Zoom with the wheel about the cursor; pan with the middle button or
    Space + drag; Home fits. A box dragged on bare canvas selects: dragged
    upward, only what lies wholly inside it; dragged downward, everything
    it touches."""

    def __init__(self, scene: SchematicScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setAcceptDrops(True)
        self._canvas = scene
        self._pan: QPointF | None = None
        self._space = False
        self._auto_fit = False
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            # actionTriggered (unlike valueChanged) excludes scrolling caused
            # by our own calls to centerOn() and the widget changing size.
            bar.actionTriggered.connect(self._manual_view)
        # Where a left press landed, so a rubber band can tell which way it
        # is being dragged (see :meth:`_band_mode`).
        self._band_from: QPointF | None = None
        self._build_controls()
        self.set_mode("Draft")

    def _build_controls(self) -> None:
        # Child of the viewport: never exported or transformed with the drawing.
        self.modes = _ModeControls(self.viewport())
        self.controls = QFrame(self.viewport())
        self.controls.setObjectName("canvasControls")
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(2)

        def button(label: str, tip: str) -> QToolButton:
            b = QToolButton()
            b.setText(label)
            b.setToolTip(plain(tip))
            b.setAccessibleName(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(b)
            return b

        self.zoom_out = button("−", "Zoom out")
        self.zoom_out.clicked.connect(lambda: self._zoom(1 / 1.15))
        self.zoom_box = QSpinBox()
        self.zoom_box.setAccessibleName("Schematic zoom percentage")
        self.zoom_box.setToolTip("Type a scale and press Enter")
        self.zoom_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.zoom_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_box.setKeyboardTracking(False)
        self.zoom_box.setRange(1, 600)
        self.zoom_box.setSuffix("%")
        self.zoom_box.setValue(100)
        self.zoom_box.valueChanged.connect(self._zoom_to)
        row.addWidget(self.zoom_box)
        self.zoom_in = button("+", "Zoom in")
        self.zoom_in.clicked.connect(lambda: self._zoom(1.15))
        self.fit_button = button("Fit", "Fit schematic (Home)")
        self.fit_button.clicked.connect(self.fit)
        self.pan_button = button("Pan", "Pan with left drag. Press again to resume editing.")
        self.pan_button.setCheckable(True)
        self.pan_button.toggled.connect(self._set_pan)
        self.display_button = button("Display", "Pin names and schematic layers")
        self.display_menu = QMenu(self.display_button)
        self.display_button.setMenu(self.display_menu)
        self.display_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # Some Windows styles draw QMenu sections as an unlabelled line.
        self.pin_section = self.display_menu.addAction("Pin names")
        self.pin_section.setEnabled(False)
        group = QActionGroup(self.display_menu)
        self.pin_actions = {}
        for key, label in (("off", "Off (hover only)"), ("selected", "Selected"), ("all", "All")):
            action = self.display_menu.addAction(label)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _, k=key: self._set_pin_names(k))
            self.pin_actions[key] = action
        self.display_menu.addSeparator()
        self.display_menu.addAction("Show").setEnabled(False)
        self.layer_actions = {}
        for key, (label, default) in _LAYERS.items():
            action = self.display_menu.addAction(label)
            action.setCheckable(True)
            enabled = prefs._load_bool(_DISPLAY + key, default)
            action.setChecked(enabled)
            self._canvas.set_layer(key, enabled)
            action.toggled.connect(lambda value, k=key: self._toggle_layer(k, value))
            self.layer_actions[key] = action
        themed_style(self.controls, lambda t: (
            f"QFrame#canvasControls {{ background: {t['bg_alt']}; border: 1px solid {t['border']};"
            " border-radius: 7px; }"
            f"QToolButton {{ color: {t['fg']}; padding: 4px 7px; background: transparent;"
            " border: none; border-radius: 4px; min-width: 14px; }"
            f"QToolButton:hover {{ background: {t['bg_hover_strong']}; }}"
            f"QToolButton:checked {{ background: {t['bg_selection']}; color: {t['fg_strong']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
            f"QSpinBox {{ border: none; background: {t['bg_input']}; border-radius: 4px;"
            " padding: 3px; min-width: 48px; }"
        ))
        self._position_controls()

    def _position_controls(self) -> None:
        self.modes.place(self.viewport().width())
        self.controls.adjustSize()
        self.controls.move(max(0, self.viewport().width() - self.controls.width() - 10),
                           max(0, self.viewport().height() - self.controls.height() - 10))

    def set_mode(self, mode: str) -> None:
        """Pin names are chosen per workspace. Other layers are shared."""
        self._mode = mode
        self.modes.buttons[mode].setChecked(True)
        self.pin_section.setText(f"Pin names · {mode}")
        choices = ("selected", "all", "off") if mode == "Draft" else ("all", "selected", "off")
        value = prefs._load_choice(_DISPLAY + "pins/" + mode, choices)
        self.pin_actions[value].setChecked(True)
        self._canvas.pin_names = value
        self._canvas.update()

    def _set_pin_names(self, value: str) -> None:
        prefs._save(_DISPLAY + "pins/" + self._mode, value)
        self._canvas.pin_names = value
        self._canvas.update()

    def _toggle_layer(self, key: str, enabled: bool) -> None:
        prefs._save(_DISPLAY + key, enabled)
        self._canvas.set_layer(key, enabled)
        self.refit()

    def _set_pan(self, enabled: bool) -> None:
        self.setInteractive(not enabled)
        if enabled:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def _zoom(self, factor: float) -> None:
        current = self.transform().m11() * 100
        target = round(current * factor)
        if target == round(current):
            target += 1 if factor > 1 else -1
        self._zoom_to(target)

    def _zoom_to(self, percent: int) -> None:
        self._manual_view()
        centre = self.mapToScene(self.viewport().rect().center())
        scale = min(600, max(1, percent)) / 100
        self.setTransform(QTransform.fromScale(scale, scale))
        self.centerOn(centre)
        self._sync_zoom()

    def _sync_zoom(self) -> None:
        with QSignalBlocker(self.zoom_box):
            self.zoom_box.setValue(round(self.transform().m11() * 100))

    def _band_mode(self, pos: QPointF) -> Qt.ItemSelectionMode:
        """The rubber band's selection test for a drag now at *pos*: every
        item the box touches when dragged downward (the press above the
        cursor), else only the items wholly inside."""
        if self._band_from is not None and pos.y() > self._band_from.y():
            return Qt.ItemSelectionMode.IntersectsItemShape
        return Qt.ItemSelectionMode.ContainsItemShape

    def wheelEvent(self, event) -> None:  # noqa: N802
        f = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        s = self.transform().m11() * f
        # A long bus can start fitted below the normal wheel-zoom floor.
        if (s > 0.15 or f > 1) and s < 6:
            self._manual_view()
            self.scale(f, f)
            self._sync_zoom()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton or (
                (self._space or self.pan_button.isChecked()) and event.button() == Qt.MouseButton.LeftButton):
            self._pan = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._band_from = event.position()
            self.setRubberBandSelectionMode(self._band_mode(event.position()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pan is not None:
            d = event.position() - self._pan
            self._manual_view()
            self._pan = event.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - d.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - d.y()))
            return
        if self._band_from is not None:
            # Before Qt updates the band, so the selection it sets this move
            # already uses the test for the way the box is now being dragged.
            self.setRubberBandSelectionMode(self._band_mode(event.position()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._pan is not None:
            self._pan = None
            self._set_pan(self.pan_button.isChecked())
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._band_from = None
        super().mouseReleaseEvent(event)

    def event(self, event) -> bool:
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape
                and (self.pan_button.isChecked() or self._canvas._drag_from is not None)):
            # Escape cancels this gesture before the window's Stop shortcut.
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.pan_button.isChecked():
            self.pan_button.setChecked(False)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = True
        elif event.key() == Qt.Key.Key_Home:
            self.fit()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
        super().keyReleaseEvent(event)

    def _manual_view(self) -> None:
        self._auto_fit = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_controls()
        self.refit()

    def refit(self) -> None:
        """Keep a fitted drawing visible across pane and window resizes."""
        if self._auto_fit:
            self.fit()

    def fit(self) -> None:
        self._auto_fit = True
        sc = self.scene()
        rect = sc.itemsBoundingRect() if sc is not None and sc.items() else QRectF(0, 0, 400, 200)
        # Compute a stable scale independent of scrollbar visibility. Using
        # fitInView in resizeEvent can repeatedly toggle the scrollbars.
        view = self.maximumViewportSize()
        width = view.width() - self.verticalScrollBar().sizeHint().width()
        height = view.height() - self.horizontalScrollBar().sizeHint().height()
        # Centre the drawing in the clear area between the floating controls.
        header = self.modes.y() + self.modes.height() + 4
        footer = self.controls.height() + 12
        height -= header + footer
        if width <= 0 or height <= 0:
            return
        scale = min(1.6, width / (rect.width() + 54), height / (rect.height() + 54))
        self.setTransform(QTransform.fromScale(scale, scale))
        self.centerOn(rect.center() + QPointF(0, (footer - header) / (2 * scale)))
        self._sync_zoom()


def render_png(topo: Topology, summaries: dict[str, str] | None = None,
               scale: float = 2.0) -> bytes:
    """The schematic of *topo* as a PNG (for reports); needs a QApplication."""
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage
    scene = SchematicScene()
    scene.sync(topo, summaries)
    rect = scene.itemsBoundingRect().adjusted(-30, -40, 30, 30)
    w = max(1, int(rect.width() * scale))
    h = max(1, int(rect.height() * scale))
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(_T()["bg"]))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    scene.render(p, QRectF(0, 0, w, h), rect)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")  # ty: ignore[no-matching-overload] - the stubs say bytes, Qt wants str
    return bytes(buf.data().data())
