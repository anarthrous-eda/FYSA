"""The logo drawn as vectors: the eye mark and the wordmark (the FYSA
family logo chosen on 4 Dec 2026: eye "1b", wordmark "D").

The shapes are ``assets/logo/fysa_eye.svg`` and ``fysa_wordmark.svg``,
transcribed into QPainter calls. Qt's SVG renderer drops the clip path the
eye uses, which is why the logo used to be shipped as rendered PNGs whose
white background was then removed - and that removal also ate into the
pale buffer triangles and left white where the art encloses background.
Drawn here, every edge is the vector's own anti-aliasing over a truly
transparent background, at any size and screen scale.

* :func:`paint_eye` - two crossing signal traces (black outline, then the
  plasma ramp clipped short so the outline caps the ends), the slit pupil,
  and the driver (purple) and receiver (yellow) markers, their outer edges
  in line with the ends of the traces.
* :func:`paint_wordmark` - "FYSA": F, S and A as strokes and FYPA's Y, with
  small driver / receiver triangles on top of the F and A feet (as FYPA's
  source and sink). The letters take a colour (black on light, the theme's
  text colour on dark); the triangles keep theirs, always outlined in black.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

DRIVER = "#8f0da4"
RECEIVER = "#f0f921"
#: The wordmark's driver: a little lighter than the eye's, to show on black.
WORD_DRIVER = "#a321b8"
RAMP = ((0.0, "#8f0da4"), (0.4, "#e16462"), (0.75, "#fca636"), (1.0, "#f0f921"))

#: The drawn extent of each mark in its SVG's coordinates (with a little room).
EYE_BOUNDS = QRectF(16, 106, 418, 238)
#: Where the eye's traces cross (x; the other crossing is at 450 - this).
EYE_CROSS_X = 875 / 8
WORDMARK_BOUNDS = QRectF(-4, -4, 890, 238)


def _trace(a: float, b: float) -> QPainterPath:
    """One lid of the eye: a cubic from (20, a) through (225, b) to (430, a)."""
    p = QPainterPath(QPointF(20, a))
    p.cubicTo(QPointF(90, a), QPointF(120, b), QPointF(225, b))
    p.cubicTo(QPointF(330, b), QPointF(360, a), QPointF(430, a))
    return p


def _triangle(x: float, y0: float, y1: float, tip: float) -> QPainterPath:
    p = QPainterPath(QPointF(x, y0))
    p.lineTo(QPointF(x, y1))
    p.lineTo(QPointF(tip, (y0 + y1) / 2))
    p.closeSubpath()
    return p


def _pen(colour, width: float, join=Qt.PenJoinStyle.MiterJoin) -> QPen:
    pen = QPen(colour if isinstance(colour, (QBrush, QColor)) else QColor(colour), width)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(join)
    return pen


def paint_eye(p: QPainter) -> None:
    """The eye in its SVG's coordinates (450 x 450)."""
    traces = (_trace(132, 318), _trace(318, 132))
    # The white of the eye: only the lens between the two crossings (the
    # traces cross at t = 0.5 of each half, x = 875 / 8 and 450 - that), so
    # the lobes outside them stay transparent. The outlines cover its edge.
    lens = QPainterPath(traces[0])
    lens.connectPath(traces[1].toReversed())
    lens.closeSubpath()
    p.save()
    p.setClipRect(QRectF(EYE_CROSS_X, 0, 450 - 2 * EYE_CROSS_X, 450))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawPath(lens)
    p.restore()
    p.setBrush(Qt.BrushStyle.NoBrush)
    # Black 44 wide under colour 30: 7 units of outline each side (thinned
    # from 10 on 5 Dec 2026, toward FYPA's outline weight).
    p.setPen(_pen("#000000", 44))
    for t in traces:
        p.drawPath(t)
    grad = QLinearGradient(QPointF(20, 0), QPointF(430, 0))
    for at, c in RAMP:
        grad.setColorAt(at, QColor(c))
    p.save()
    p.setClipRect(QRectF(27, 0, 396, 450))
    p.setPen(_pen(QBrush(grad), 30))
    for t in traces:
        p.drawPath(t)
    p.restore()
    pupil = QPainterPath(QPointF(225, 162))
    pupil.quadTo(QPointF(264, 225), QPointF(225, 288))
    pupil.quadTo(QPointF(186, 225), QPointF(225, 162))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#000000"))
    p.drawPath(pupil)
    round_join = Qt.PenJoinStyle.RoundJoin
    # Each marker's outline (5 wide) ends where the traces do (x 20 and 430).
    for path, fill in ((_triangle(22.5, 205, 245, 56.5), DRIVER),
                       (_triangle(393.5, 205, 245, 427.5), RECEIVER)):
        p.setBrush(QColor(fill))
        p.setPen(_pen("#000000", 5, round_join))
        p.drawPath(path)


def _stroke(x: float, *segments) -> QPainterPath:
    """A letter's centre line from ``("M", x, y)``, ``("L", x, y)`` and
    ``("Q", cx, cy, x, y)`` segments, shifted right by *x*."""
    path = QPainterPath()
    for seg in segments:
        k, *v = seg
        pts = [QPointF(x + v[i], v[i + 1]) for i in range(0, len(v), 2)]
        if k == "M":
            path.moveTo(pts[0])
        elif k == "L":
            path.lineTo(pts[0])
        else:
            path.quadTo(pts[0], pts[1])
    return path


#: Where each letter starts (FYPA's letter spacing).
_F_X, _Y_X, _S_X, _A_X = 0, 192, 478, 692


def paint_wordmark(p: QPainter, letters: QColor | str = "#000000",
                   markers: bool = True) -> None:
    """The wordmark in its SVG's coordinates (viewBox -20 -14 922 270);
    without *markers*, the letters alone (no driver / receiver triangles)."""
    ink = QColor(letters)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(_pen(ink, 46))
    f = _stroke(_F_X, ("M", 23, 230), ("L", 23, 23), ("L", 190, 23),
                ("M", 23, 120), ("L", 160, 120))
    s = _stroke(_S_X, ("M", 180, 23), ("L", 53, 23), ("Q", 23, 23, 23, 53), ("L", 23, 85),
                ("Q", 23, 115, 53, 115), ("L", 127, 115), ("Q", 157, 115, 157, 145),
                ("L", 157, 177), ("Q", 157, 207, 127, 207), ("L", 0, 207))
    a = _stroke(_A_X, ("M", 23, 230), ("L", 23, 53), ("Q", 23, 23, 53, 23), ("L", 137, 23),
                ("Q", 167, 23, 167, 53), ("L", 167, 230), ("M", 23, 140), ("L", 167, 140))
    for path in (f, s, a):
        p.drawPath(path)
    y = QPainterPath(QPointF(_Y_X, 0))
    for x, yy in ((66, 0), (130, 97), (194, 0), (260, 0), (156, 152), (156, 230),
                  (104, 230), (104, 152)):
        y.lineTo(QPointF(_Y_X + x, yy))
    y.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink)
    p.drawPath(y)
    if not markers:
        return
    round_join = Qt.PenJoinStyle.RoundJoin
    foot = _A_X + 144
    for path, fill in ((_triangle(7, 191, 227, 40), WORD_DRIVER),
                       (_triangle(foot + 7, 191, 227, foot + 40), RECEIVER)):
        p.setBrush(QColor(fill))
        p.setPen(_pen("#000000", 3, round_join))
        p.drawPath(path)


def _render(bounds: QRectF, height: int, paint, dpr: float) -> QImage:
    """*paint* (in its SVG's coordinates) over *bounds*, *height* px high."""
    width = max(1, round(height * bounds.width() / bounds.height()))
    img = QImage(QSize(round(width * dpr), round(height * dpr)),
                 QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale = height * dpr / bounds.height()
    p.scale(scale, scale)
    p.translate(-bounds.left(), -bounds.top())
    paint(p)
    p.end()
    img.setDevicePixelRatio(dpr)
    return img


def _dpr() -> float:
    app = QGuiApplication.instance()
    return app.devicePixelRatio() if isinstance(app, QGuiApplication) else 1.0


def eye_image(height: int, dpr: float = 1.0) -> QImage:
    return _render(EYE_BOUNDS, height, paint_eye, dpr)


def wordmark_image(height: int, letters: QColor | str = "#000000", dpr: float = 1.0) -> QImage:
    return _render(WORDMARK_BOUNDS, height, lambda p: paint_wordmark(p, letters), dpr)


def eye_pixmap(height: int) -> QPixmap:
    """The eye, *height* px high, sharp on high-DPI screens."""
    return QPixmap.fromImage(eye_image(height, _dpr()))


def wordmark_pixmap(height: int, letters: QColor | str = "#000000",
                    outline: QColor | str | None = None, outline_px: float = 1.5) -> QPixmap:
    """The wordmark, *height* px high, its letters in *letters*; with
    *outline*, an *outline_px* edge of that colour round every letter (as
    FYTA's wordmark on a dark theme). The edge gets its own margin round the
    pixmap, so the letters stay *height* px high."""
    dpr = _dpr()
    img = wordmark_image(height, letters, dpr)
    if not outline:
        return QPixmap.fromImage(img)
    # The letters' shape in the outline colour, stamped round a circle of
    # outline_px: an even edge everywhere, the strokes' square ends too.
    shape = _render(WORDMARK_BOUNDS, height,
                    lambda p: paint_wordmark(p, outline, markers=False), dpr)
    pad = math.ceil(outline_px)
    out = QImage(img.width() + round(2 * pad * dpr), img.height() + round(2 * pad * dpr),
                 QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    shape.setDevicePixelRatio(1.0)
    img.setDevicePixelRatio(1.0)
    rad, o = outline_px * dpr, pad * dpr
    for k in range(16):
        a = 2.0 * math.pi * k / 16
        p.drawImage(QPointF(o + rad * math.cos(a), o + rad * math.sin(a)), shape)
    p.drawImage(QPointF(o, o), img)
    p.end()
    out.setDevicePixelRatio(dpr)
    return QPixmap.fromImage(out)
