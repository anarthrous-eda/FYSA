"""The schematic: blocks as symbols, wires between their pins.

The scene is a view of the window's :class:`~fysa.prelayout.topology.Topology`
and is rebuilt from it after every change (:meth:`SchematicScene.sync`), so
the topology stays the one source of truth and undo is a snapshot of it.

* Blocks move on a 20-unit grid (drag them); a wire starts by pressing on a
  pin and ends on another pin. A pin takes any number of wires - three or
  more pins on a node is a multi-drop junction, drawn with a dot.
* Wires are routed for you (out of one pin, across, into the other);
  a differential pair is one thick wire. A wire joining a pair to a
  single-ended pin is drawn in the error colour.
* A box dragged on bare canvas selects: dragged upward, the blocks and
  wires wholly inside it; dragged downward, every one it touches.
* Delete removes the selection; the wheel zooms about the cursor, the middle
  button (or Space + drag) pans.

The window is told about edits through :class:`SchematicScene` signals and
applies them to the topology itself.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QMenu,
    QStyleOptionGraphicsItem,
    QWidget,
)

from fysa.prelayout.topology import BLOCK_LABELS, GRID, Block, Topology
from fysa.viewer.fypa_copies.theme import _T

BLOCK_MIME = "application/x-fysa-block"
#: FYSA's transmitter / receiver colours (the board canvas's pin markers,
#: :data:`fysa.viewer.canvas.DRIVER_COLOUR` / ``RECEIVER_COLOUR``).
DRIVER_COLOUR = "#8f0da4"
RECEIVER_COLOUR = "#f0f921"
PIN_R = 4.0


def snap(v: float) -> float:
    return round(v / GRID) * GRID


# --- symbol geometry ----------------------------------------------------------------------

def body_rect(block_type: str, n_ports: int = 2) -> QRectF:
    """The symbol's body in block-local coordinates (the block's position is
    the body's top-left)."""
    if block_type in ("driver", "receiver"):
        return QRectF(0, 0, 60, 60)
    if block_type == "tline":
        return QRectF(0, 10, 100, 40)
    if block_type == "coupled":
        n = max(2, n_ports // 2)
        return QRectF(0, 0, 100, 30 * n)
    if block_type in ("resistor", "capacitor", "inductor"):
        return QRectF(0, 10, 60, 40)
    if block_type == "termination":
        return QRectF(0, 0, 60, 80)
    if block_type == "nport":
        rows = max(1, math.ceil(n_ports / 2))
        return QRectF(0, 0, 80, 40 * rows)
    return QRectF(0, 20, 40, 30)          # ground


def pin_points(block_type: str, pins: list[tuple[str, int]]) -> dict[str, tuple[QPointF, QPointF]]:
    """Each pin's ``(connection point, point where it meets the body)``."""
    if block_type == "driver":
        return {"out": (QPointF(80, 30), QPointF(60, 30))}
    if block_type == "receiver":
        return {"in": (QPointF(-20, 30), QPointF(0, 30))}
    if block_type == "tline":
        return {"a": (QPointF(-20, 30), QPointF(0, 30)), "b": (QPointF(120, 30), QPointF(100, 30))}
    if block_type == "coupled":
        out = {}
        for name, _w in pins:
            i = int(name[1:]) - 1
            y = 15 + 30 * i
            if name.startswith("a"):
                out[name] = (QPointF(-20, y), QPointF(0, y))
            else:
                out[name] = (QPointF(120, y), QPointF(100, y))
        return out
    if block_type in ("resistor", "capacitor", "inductor"):
        return {"a": (QPointF(-20, 30), QPointF(0, 30)), "b": (QPointF(80, 30), QPointF(60, 30))}
    if block_type == "termination":
        return {"a": (QPointF(-20, 20), QPointF(0, 20))}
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
    return {"g": (QPointF(20, 0), QPointF(20, 20))}


def _colours() -> dict[str, QColor]:
    t = _T()
    return {"fg": QColor(t["fg"]), "dim": QColor(t["fg_dim"]), "accent": QColor(t["accent"]),
            "bg": QColor(t["bg"]), "err": QColor(t["err"]), "warn": QColor(t["warn"]),
            "sel": QColor(t.get("focus_gold", t["accent"])), "fill": QColor(t["bg_alt"]),
            "code": QColor(t["code"])}


def paint_symbol(p: QPainter, block_type: str, block: Block | None, n_ports: int,
                 col: dict[str, QColor], *, selected: bool = False) -> None:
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
        # FYSA's colours, as the board's pin markers: purple transmits,
        # yellow receives. Selection is a dashed frame, so the yellow and the
        # selection colour never read as one another.
        brand = QColor(DRIVER_COLOUR if block_type == "driver" else RECEIVER_COLOUR)
        tri = QPolygonF([r.topLeft(), QPointF(r.right(), r.center().y()), r.bottomLeft()])
        fill = QColor(brand)
        fill.setAlpha(40)
        p.setBrush(QBrush(fill))
        p.setPen(QPen(brand, 2.6 if selected else 2.2))
        p.drawPolygon(tri)
        if selected:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(col["sel"], 1.2, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r.adjusted(-6, -6, 6, 6), 4, 4)
        p.setPen(QPen(col["fg"], 1.6))
        if diff:
            # A bubble on the inverting output / a second input mark.
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawText(QRectF(r.left() + 4, r.top() + 14, 24, 14), Qt.AlignmentFlag.AlignLeft,
                       "+")
            p.drawText(QRectF(r.left() + 4, r.bottom() - 28, 24, 14), Qt.AlignmentFlag.AlignLeft,
                       "-")
        f = QFont(p.font())
        f.setPointSizeF(7)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["code"] if ibis else col["dim"]))
        p.drawText(QRectF(r.left() + 6, r.center().y() - 7, 36, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "IBIS" if ibis else ("TX" if block_type == "driver" else "RX"))
        if block is not None and block.type == "driver" and not block.p("enabled"):
            p.setPen(QPen(col["warn"], 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r.adjusted(-3, -3, 3, 3))
    elif block_type == "tline":
        # The classic coax symbol: a tube with elliptical ends.
        path = QPainterPath()
        path.moveTo(r.left() + 8, r.top())
        path.lineTo(r.right() - 8, r.top())
        path.arcTo(QRectF(r.right() - 16, r.top(), 16, r.height()), 90, -180)
        path.lineTo(r.left() + 8, r.bottom())
        path.arcTo(QRectF(r.left(), r.top(), 16, r.height()), 270, -180)
        p.drawPath(path)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(r.right() - 16, r.top(), 16, r.height()))
        if diff:
            p.setPen(QPen(pen.color(), 1.0))
            p.drawLine(QPointF(r.left() + 10, r.center().y() - 6),
                       QPointF(r.right() - 12, r.center().y() - 6))
            p.drawLine(QPointF(r.left() + 10, r.center().y() + 6),
                       QPointF(r.right() - 12, r.center().y() + 6))
        defn = block.p("definition") if block is not None else "simple"
        if defn != "simple":
            f = QFont(p.font())
            f.setPointSizeF(6.5)
            p.setFont(f)
            p.setPen(QPen(col["code"]))
            p.drawText(QRectF(r.left() + 14, r.top() + 2, r.width() - 30, 12),
                       Qt.AlignmentFlag.AlignCenter,
                       {"stackup": "X-SECTION", "rlgc": "RLGC", "touchstone": "S-PARAM"}[defn])
    elif block_type == "coupled":
        n = max(2, n_ports // 2)
        for i in range(n):
            y0 = 4 + 30 * i
            tube = QRectF(r.left(), y0, r.width(), 22)
            path = QPainterPath()
            path.moveTo(tube.left() + 6, tube.top())
            path.lineTo(tube.right() - 6, tube.top())
            path.arcTo(QRectF(tube.right() - 12, tube.top(), 12, tube.height()), 90, -180)
            path.lineTo(tube.left() + 6, tube.bottom())
            path.arcTo(QRectF(tube.left(), tube.top(), 12, tube.height()), 270, -180)
            p.setPen(pen)
            p.setBrush(QBrush(col["fill"]))
            p.drawPath(path)
            if i < n - 1:
                p.setPen(QPen(col["warn"], 1.0, Qt.PenStyle.DotLine))
                for x in range(16, 90, 12):
                    p.drawLine(QPointF(r.left() + x, y0 + 23), QPointF(r.left() + x + 6, y0 + 29))
    elif block_type == "resistor":
        y = r.center().y()
        pts = [QPointF(r.left(), y)]
        for i in range(6):
            pts.append(QPointF(r.left() + 8 + i * 8, y + (-7 if i % 2 == 0 else 7)))
        pts.append(QPointF(r.right(), y))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(pts))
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
        x = r.left() + 30
        p.drawLine(QPointF(r.left(), 20), QPointF(x, 20))
        # A vertical resistor down from the pin's line.
        pts = [QPointF(x, 20)]
        for i in range(6):
            pts.append(QPointF(x + (-7 if i % 2 == 0 else 7), 26 + i * 6))
        pts.append(QPointF(x, 62))
        p.drawPolyline(QPolygonF(pts))
        if mode in ("ground", "rc", "thevenin", "split"):
            _ground(p, QPointF(x, 62))
        else:
            p.drawLine(QPointF(x, 62), QPointF(x, 70))
            p.drawLine(QPointF(x - 9, 70), QPointF(x + 9, 70))
        f = QFont(p.font())
        f.setPointSizeF(6.5)
        p.setFont(f)
        p.setPen(QPen(col["dim"]))
        p.drawText(QRectF(r.left(), r.bottom() - 6, r.width(), 12), Qt.AlignmentFlag.AlignCenter,
                   {"ground": "to GND", "vtt": "to Vtt", "thevenin": "Thevenin", "rc": "RC",
                    "diff": "across pair", "split": "split + C"}.get(mode, mode))
    elif block_type == "nport":
        p.drawRect(r)
        f = QFont(p.font())
        f.setPointSizeF(7)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["code"]))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"S{n_ports}P")
    else:   # ground
        p.drawLine(QPointF(20, 0), QPointF(20, 26))
        _ground(p, QPointF(20, 26))


def _ground(p: QPainter, at: QPointF) -> None:
    for i, half in enumerate((12, 8, 4)):
        y = at.y() + i * 5
        p.drawLine(QPointF(at.x() - half, y), QPointF(at.x() + half, y))


def symbol_pixmap(block_type: str, size: int = 40) -> QPixmap:
    """A palette icon of a block type."""
    from fysa.prelayout.topology import Block as _B
    col = _colours()
    demo = [("a1", 1), ("a2", 1), ("b1", 1), ("b2", 1)] if block_type == "coupled"         else [("p1", 1), ("p2", 1)]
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
    blk = _B("x", block_type)
    paint_symbol(p, block_type, blk, len(demo), col)
    p.setPen(QPen(col["fg"], 1.6))
    for pt, base in pins.values():
        p.drawLine(pt, base)
    p.end()
    return pm


# --- items ------------------------------------------------------------------------------

class BlockItem(QGraphicsObject):
    """One block: its symbol, pins, name and a one-line summary."""

    def __init__(self, scene: SchematicScene, block: Block, pins: list[tuple[str, int]],
                 summary: str = "") -> None:
        super().__init__()
        self._scene = scene
        self.block = block
        self.pins = pins
        self.summary = summary
        self.pin_geo = pin_points(block.type, pins)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        pos = block.pos or (0.0, 0.0)
        self.setPos(pos[0], pos[1])
        self.setZValue(1)
        self._hover_pin: str | None = None

    def n_ports(self) -> int:
        return len(self.pins)

    def pin_width(self, name: str) -> int:
        return dict(self.pins).get(name, 1)

    def pin_scene_pos(self, name: str) -> QPointF:
        pt = self.pin_geo[name][0]
        return self.mapToScene(pt)

    def boundingRect(self) -> QRectF:
        r = body_rect(self.block.type, self.n_ports())
        for pt, _ in self.pin_geo.values():
            r = r.united(QRectF(pt.x() - 6, pt.y() - 6, 12, 12))
        return r.adjusted(-6, -30, 40, 28)

    def pin_at(self, local: QPointF) -> str | None:
        for name, (pt, _base) in self.pin_geo.items():
            if (pt - local).manhattanLength() <= 9:
                return name
        return None

    def paint(self, p: QPainter, option: QStyleOptionGraphicsItem,
              widget: QWidget | None = None) -> None:
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = self.isSelected()
        paint_symbol(p, self.block.type, self.block, self.n_ports(), col, selected=selected)
        for name, (pt, base) in self.pin_geo.items():
            w = self.pin_width(name)
            p.setPen(QPen(col["fg"], 4.0 if w == 2 else 1.6))
            p.drawLine(base, pt)
            hot = name == self._hover_pin
            p.setPen(QPen(col["accent"], 1.4))
            p.setBrush(QBrush(col["accent"] if hot else col["bg"]))
            rad = PIN_R + (1.5 if hot else 0.0)
            p.drawEllipse(pt, rad, rad)
            if self.block.type in ("nport", "coupled"):
                f = QFont(p.font())
                f.setPointSizeF(6.5)
                p.setFont(f)
                p.setPen(QPen(col["dim"]))
                left = pt.x() < base.x()
                p.drawText(QRectF(base.x() + (3 if left else -27), base.y() - 14, 24, 12),
                           (Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight),
                           name[1:])
        r = body_rect(self.block.type, self.n_ports())
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col["sel"] if selected else col["fg"]))
        p.drawText(QRectF(r.left() - 10, r.top() - 24, r.width() + 40, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, self.block.id)
        if self.summary:
            f.setBold(False)
            f.setPointSizeF(7)
            p.setFont(f)
            p.setPen(QPen(col["dim"]))
            p.drawText(QRectF(r.left() - 10, r.bottom() + 4, max(r.width() + 60, 150), 24),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
                       | Qt.TextFlag.TextWordWrap, self.summary)

    # --- interaction ---------------------------------------------------------------

    def itemChange(self, change, value):  # noqa: N802 - Qt override
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange:
            v = value if isinstance(value, QPointF) else QPointF(value)
            return QPointF(snap(v.x()), snap(v.y()))
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self._scene.reroute(self.block.id)
        return super().itemChange(change, value)

    def hoverMoveEvent(self, event) -> None:  # noqa: N802
        pin = self.pin_at(event.pos())
        if pin != self._hover_pin:
            self._hover_pin = pin
            self.setCursor(Qt.CursorShape.CrossCursor if pin else Qt.CursorShape.SizeAllCursor)
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self._hover_pin = None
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
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        start = getattr(self, "_press_pos", None)
        if start is not None and start != self.pos():
            self._scene.blocks_moved.emit()
        self._press_pos = None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._scene.block_activated.emit(self.block.id)
        super().mouseDoubleClickEvent(event)


class WireItem(QGraphicsPathItem):
    """A wire between two pins, routed orthogonally."""

    def __init__(self, a: str, b: str, width: int, ok: bool) -> None:
        super().__init__()
        self.a, self.b = a, b
        self.width_ = width
        self.ok = ok
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def route(self, pa: QPointF, pb: QPointF, out_a: float = 1.0, out_b: float = -1.0,
              taken: dict[float, list[tuple[float, float]]] | None = None) -> None:
        """Route from *pa* to *pb*; *taken* holds the vertical runs already
        placed (x -> y spans), and this one moves aside rather than overlap
        one of them (which would look like a junction)."""
        path = QPainterPath(pa)
        xa = pa.x() + 10 * out_a
        xb = pb.x() + 10 * out_b
        if (out_a > 0 and xb >= xa) or (out_a < 0 and xb <= xa):
            xm = snap((xa + xb) / 2)
            if taken is not None:
                y0, y1 = sorted((pa.y(), pb.y()))
                lo, hi = sorted((xa, xb))
                for step in (0, 10, -10, 20, -20, 30, -30, 40, -40):
                    x = xm + step
                    if not lo <= x <= hi:
                        continue
                    if all(e1 < y0 or e0 > y1 for e0, e1 in taken.get(x, ())):
                        xm = x
                        break
                taken.setdefault(xm, []).append((y0, y1))
            path.lineTo(xm, pa.y())
            path.lineTo(xm, pb.y())
        else:
            ym = snap((pa.y() + pb.y()) / 2) if abs(pa.y() - pb.y()) > 40 else \
                max(pa.y(), pb.y()) + 60
            path.lineTo(xa, pa.y())
            path.lineTo(xa, ym)
            path.lineTo(xb, ym)
            path.lineTo(xb, pb.y())
        path.lineTo(pb)
        self.setPath(path)

    def shape(self) -> QPainterPath:
        from PySide6.QtGui import QPainterPathStroker
        st = QPainterPathStroker()
        st.setWidth(10)
        return st.createStroke(self.path())

    def paint(self, p: QPainter, option, widget=None) -> None:
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = col["err"] if not self.ok else (col["sel"] if self.isSelected() else col["accent"])
        if self.width_ == 2:
            p.setPen(QPen(c, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
                          Qt.PenJoinStyle.MiterJoin))
            p.drawPath(self.path())
            p.setPen(QPen(col["bg"], 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
                          Qt.PenJoinStyle.MiterJoin))
            p.drawPath(self.path())
        else:
            p.setPen(QPen(c, 1.8, Qt.PenStyle.SolidLine if self.ok else Qt.PenStyle.DashLine))
            p.drawPath(self.path())
        # A wire on one leg of a pair: say which, at the pair's end.
        for ref, at in ((self.a, 0.0), (self.b, 1.0)):
            leg = ref.rpartition(".")[2]
            if ref.count(".") >= 2 and leg in ("p", "n"):
                pt = self.path().pointAtPercent(0.04 if at == 0.0 else 0.96)
                f = QFont(p.font())
                f.setPointSizeF(7)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QPen(col["code"]))
                p.drawText(QRectF(pt.x() - 6, pt.y() - 15, 12, 12), Qt.AlignmentFlag.AlignCenter,
                           leg.upper())


# --- scene ------------------------------------------------------------------------------

class SchematicScene(QGraphicsScene):
    """See the module docstring. Signals carry what changed; the window
    applies it to the topology and calls :meth:`sync`."""

    wire_requested = Signal(str, str)              # pin ref, pin ref
    blocks_moved = Signal()
    delete_requested = Signal(list, list)          # block ids, wires (pairs)
    block_activated = Signal(str)
    add_requested = Signal(str, float, float)      # type, scene x, y
    context_requested = Signal(str, object)        # block id, global QPoint

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.blocks: dict[str, BlockItem] = {}
        self.wires: list[WireItem] = []
        self.topo: Topology | None = None
        self._drag_from: tuple[BlockItem, str] | None = None
        self._rubber: QGraphicsPathItem | None = None
        self.setSceneRect(QRectF(-2000, -2000, 6000, 4000))

    def sync(self, topo: Topology, summaries: dict[str, str] | None = None) -> None:
        """Rebuild every item from *topo*, keeping the selection."""
        selected = self.selected_block_ids()
        sel_wires = {(w.a, w.b) for w in self.selected_wires()}
        self.blocks.clear()
        self.wires.clear()
        self.clear()
        self._rubber = None
        self.topo = topo
        summaries = summaries or {}
        for b in topo.blocks:
            item = BlockItem(self, b, topo.pins_of(b), summaries.get(b.id, ""))
            self.addItem(item)
            self.blocks[b.id] = item
            if b.id in selected:
                item.setSelected(True)
        for a, c in topo.wires:
            w = WireItem(a, c, *self._wire_kind(a, c))
            self.addItem(w)
            self.wires.append(w)
            if (a, c) in sel_wires:
                w.setSelected(True)
        self.reroute()
        self.update()

    def _resolve(self, ref: str) -> tuple[BlockItem, str, int] | None:
        """A pin reference -> (item, pin name, width); a leg (``.p``/``.n``)
        is its pair's pin at width 1."""
        head, _, rest = ref.partition(".")
        item = self.blocks.get(head)
        if item is None:
            return None
        if rest in item.pin_geo:
            return item, rest, item.pin_width(rest)
        base, _, leg = rest.rpartition(".")
        if leg in ("p", "n") and base in item.pin_geo:
            return item, base, 1
        return None

    def _wire_kind(self, a: str, c: str) -> tuple[int, bool]:
        ra, rc = self._resolve(a), self._resolve(c)
        if ra is None or rc is None:
            return 1, False
        return max(ra[2], rc[2]), ra[2] == rc[2]

    def reroute(self, block_id: str | None = None) -> None:
        dots: dict[tuple[str, str], int] = {}
        taken: dict[float, list[tuple[float, float]]] = {}
        for w in self.wires:
            ra, rc = self._resolve(w.a), self._resolve(w.b)
            if ra is None or rc is None:
                continue
            if block_id is not None and block_id not in (ra[0].block.id, rc[0].block.id):
                continue
            pa = ra[0].pin_scene_pos(ra[1])
            pc = rc[0].pin_scene_pos(rc[1])
            w.route(pa, pc, _out_dir(ra[0], ra[1]), _out_dir(rc[0], rc[1]), taken)
        for w in self.wires:
            for ref in (w.a, w.b):
                r = self._resolve(ref)
                if r is not None:
                    key = (r[0].block.id, r[1])
                    dots[key] = dots.get(key, 0) + 1
        self._dots = {k for k, n in dots.items() if n >= 2}
        self.update()

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        p = painter
        col = _colours()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(col["accent"]))
        for bid, pin in getattr(self, "_dots", set()):
            item = self.blocks.get(bid)
            if item is not None:
                p.drawEllipse(item.pin_scene_pos(pin), 4.5, 4.5)

    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        p = painter
        rect = QRectF(rect)
        t = _T()
        p.fillRect(rect, QColor(t["bg"]))
        p.setPen(QPen(QColor(t["gridline"]), 0))
        step = GRID * 2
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
        self._drag_from = (item, pin)
        self._rubber = QGraphicsPathItem()
        pen = QPen(_colours()["sel"], 1.5, Qt.PenStyle.DashLine)
        self._rubber.setPen(pen)
        self._rubber.setZValue(5)
        self.addItem(self._rubber)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._drag_from is not None and self._rubber is not None:
            item, pin = self._drag_from
            a = item.pin_scene_pos(pin)
            b = event.scenePos()
            path = QPainterPath(a)
            path.lineTo(b.x(), a.y())
            path.lineTo(b)
            self._rubber.setPath(path)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._drag_from is not None:
            item, pin = self._drag_from
            self._drag_from = None
            if self._rubber is not None:
                self.removeItem(self._rubber)
                self._rubber = None
            target = self.pin_near(event.scenePos())
            # Let the scene release its mouse grab before the topology changes.
            super().mouseReleaseEvent(event)
            if target is not None and target != (item.block.id, pin):
                self.wire_requested.emit(f"{item.block.id}.{pin}", f"{target[0]}.{target[1]}")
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
        for t in ("driver", "receiver", "tline", "coupled", "termination", "resistor",
                  "capacitor", "inductor", "nport", "ground"):
            a = menu.addAction(f"Add {BLOCK_LABELS[t].lower()}")
            a.setData(t)
        chosen = menu.exec(event.screenPos())
        if chosen is not None:
            self.add_requested.emit(str(chosen.data()), snap(sp.x()), snap(sp.y()))

    # --- palette drops ------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(BLOCK_MIME):
            t = bytes(event.mimeData().data(BLOCK_MIME).data()).decode()
            sp = event.scenePos()
            self.add_requested.emit(t, snap(sp.x() - 30), snap(sp.y() - 30))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


def _out_dir(item: BlockItem, pin: str) -> float:
    """+1 when a pin leaves its body to the right, -1 to the left (0 for a
    ground pin, which leaves upward)."""
    pt, base = item.pin_geo[pin]
    if abs(pt.x() - base.x()) < 1e-6:
        return 1.0 if pt.y() < base.y() else -1.0
    return 1.0 if pt.x() > base.x() else -1.0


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
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setAcceptDrops(True)
        self._pan: QPointF | None = None
        self._space = False
        # Where a left press landed, so a rubber band can tell which way it
        # is being dragged (see :meth:`_band_mode`).
        self._band_from: QPointF | None = None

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
        if 0.15 < s < 6:
            self.scale(f, f)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton or (
                self._space and event.button() == Qt.MouseButton.LeftButton):
            self._pan = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._band_from = event.position()
            self.setRubberBandSelectionMode(self._band_mode(event.position()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pan is not None:
            d = event.position() - self._pan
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
            self.unsetCursor()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._band_from = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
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

    def fit(self) -> None:
        sc = self.scene()
        rect = sc.itemsBoundingRect() if sc is not None and sc.items() else QRectF(0, 0, 400, 200)
        self.fitInView(rect.adjusted(-60, -60, 60, 60), Qt.AspectRatioMode.KeepAspectRatio)
        if self.transform().m11() > 1.6:
            self.resetTransform()
            self.scale(1.6, 1.6)
            self.centerOn(rect.center())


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
