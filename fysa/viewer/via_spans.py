"""Which layers a via is drawn on, and its layer span written in its hole
("Show via span", as FYPA's).

A blind or buried via is seen only where it is: on the layers it reaches.
The layer views draw one just over the nearest shown layer of its span, so
the layers in front cover it as they cover their own copper, and not at all
when every layer it reaches is hidden.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter

if TYPE_CHECKING:
    from fysa.viewer.features import FeatureMesh

#: Height of the text over the hole's diameter, and the smallest and largest
#: it is written, px (FYPA's).
_TEXT_OF_HOLE = 0.55
_MIN_TEXT_PX, _MAX_TEXT_PX = 5.0, 48.0


def span_layers(mesh: FeatureMesh, layer_order: list[int]) -> list[int]:
    """The layers the vias of *mesh* reach, in *layer_order*'s order."""
    ends = [layer_order.index(lid) for lid in mesh.z_layers if lid in layer_order]
    return layer_order[min(ends):max(ends) + 1] if len(ends) == 2 else []


def shown_layers(mesh: FeatureMesh, layer_order: list[int], drawn: list[int]) -> list[int]:
    """The layers of *drawn* (back to front) that the vias of *mesh* reach."""
    span = set(span_layers(mesh, layer_order))
    return [lid for lid in drawn if lid in span]


def span_text(mesh: FeatureMesh, layer_order: list[int]) -> str:
    """``"1:2"``: the first and last copper layer, counted from the top.
    *layer_order* runs bottom to top."""
    ranks = sorted(len(layer_order) - layer_order.index(lid) for lid in mesh.z_layers)
    return f"{ranks[0]}:{ranks[-1]}"


def _shown_vias(canvas) -> list[tuple[FeatureMesh, np.ndarray | None, int]]:
    """``(mesh, items or None for all, layer drawn on)`` of the vias in view,
    the nearest layer first."""
    features, order = canvas._features, canvas.layer_order
    if features is None:
        return []
    out = []
    if canvas.surface_draws:
        near = canvas.near_layer()
        styles = canvas.realistic_styles() if canvas.realistic_styles is not None else {}
        for (key, _side, _span), mesh in features.meshes.items():
            style = styles.get(("vias", mesh.kind))
            span = span_layers(mesh, order) if key == "vias" else []
            # A via that ends on the layer in view came from the ones cut away.
            if (near in span and near != span[-1 if canvas.from_bottom else 0]
                    and (style is None or (style.vis is not None and style.alpha > 0))):
                out.append((mesh, None, near))
        return out
    drawn = canvas._draw_order()
    for d in canvas.feature_draws:
        mesh = features.meshes.get(d.key)
        if d.key[0] == "vias" and mesh is not None and d.rgba[3] > 0:
            hits = shown_layers(mesh, order, drawn)
            if hits:
                out.append((mesh, d.items, hits[-1]))
    return sorted(out, key=lambda v: -drawn.index(v[2]))


def span_labels(canvas) -> list[tuple[str, float, float, float, float, bool]]:
    """``(text, x px, y px, text height px, hole diameter px, in front)`` of
    the labels to write: those in view and large enough to read. Of vias
    stacked at one place, the one nearest the view. *In front*: the via
    reaches the nearest layer shown, so nothing covers its hole."""
    if not canvas.show_via_spans or canvas.message or not canvas.has_board():
        return []
    from fysa.viewer.orbit_camera import CAM_FOV_DEG
    mvp = canvas.mvp()
    w, h = canvas.width(), canvas.height()
    three_d = canvas.mode == "3d"
    perspective = three_d and not canvas.is_orthographic
    out: dict[tuple[float, float], tuple[str, float, float, float, float, bool]] = {}
    front = canvas.near_layer() if canvas.surface_draws else (canvas._draw_order() or [None])[-1]
    for mesh, items, lid in _shown_vias(canvas):
        at = mesh.centres if items is None else mesh.centres[items]
        holes = mesh.holes if items is None else mesh.holes[items]
        if not len(at):
            continue
        z = 0.0
        if three_d:
            z = canvas.near_z() if canvas.surface_draws else canvas.layer_z.get(lid, 0.0)
        clip = np.column_stack([at, np.full(len(at), z), np.ones(len(at))]) @ mvp.T
        depth = clip[:, 3]
        ahead = depth > 1e-9
        safe = np.where(ahead, depth, 1.0)
        x = (clip[:, 0] / safe + 1) / 2 * w
        y = (1 - clip[:, 1] / safe) / 2 * h
        # Pixels in a millimetre: at the via's own distance, in perspective.
        scale = (h / (2 * math.tan(math.radians(CAM_FOV_DEG) / 2)) / safe if perspective
                 else np.full(len(at), 1.0 / canvas._mm_per_px()))
        hole = holes * scale
        size = _TEXT_OF_HOLE * hole
        seen = (ahead & (size >= _MIN_TEXT_PX)
                & (x > -hole) & (x < w + hole) & (y > -hole) & (y < h + hole))
        text = span_text(mesh, canvas.layer_order)
        for i in np.flatnonzero(seen).tolist():
            place = (round(float(at[i, 0]), 3), round(float(at[i, 1]), 3))
            out.setdefault(place, (text, float(x[i]), float(y[i]),
                                   min(float(size[i]), _MAX_TEXT_PX), float(hole[i]),
                                   lid == front))
    return list(out.values())


def paint_span_labels(canvas) -> None:
    """Write the spans over the frame, white: on a dark disc filling the hole,
    or for a via under other layers with a shadow alone, as a disc there would
    look like a hole in the copper on top of it."""
    labels = span_labels(canvas)
    if not labels:
        return
    fitted: dict[tuple[str, int, int], tuple[QFont, float, float]] = {}

    def fit(text: str, size: float, hole: float) -> tuple[QFont, float, float]:
        """``(font, text width, capital height)`` of *text* in a *hole* px wide."""
        key = (text, round(size), round(hole))
        if key not in fitted:
            font = QFont()
            font.setPixelSize(max(1, key[1]))
            width = QFontMetricsF(font).horizontalAdvance(text)
            if width > 0.92 * hole:                    # "10:12" is wider than its hole
                font.setPixelSize(max(4, int(size * 0.92 * hole / width)))
            fm = QFontMetricsF(font)
            fitted[key] = font, fm.horizontalAdvance(text), fm.capHeight()
        return fitted[key]

    # One size after another: changing the font costs more than the text.
    labels.sort(key=lambda label: (label[0], round(label[3]), round(label[4])))
    last = None
    with QPainter(canvas.paint_device()) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        dark = QColor(22, 24, 28)
        p.setBrush(dark)
        for text, x, y, size, hole, in_front in labels:
            font, width, cap = fit(text, size, hole)
            if font is not last:
                p.setFont(font)
                last = font
            at = QPointF(x - width / 2, y + cap / 2)
            if in_front:
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x, y), hole / 2, hole / 2)
            else:
                p.setPen(dark)
                p.drawText(at + QPointF(1, 1), text)
            p.setPen(QColor("#ffffff"))
            p.drawText(at, text)
