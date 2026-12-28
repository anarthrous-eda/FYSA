"""Cross-probe an extraction without changing the board's edit or trace selection."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QApplication

from fysa.trace_props import SegRef, segment
from fysa.viewer.canvas import band_tris


def _distance(x, y, x0, y0, x1, y1):
    dx, dy = x1 - x0, y1 - y0
    u = ((x - x0) * dx + (y - y0) * dy) / max(dx * dx + dy * dy, 1e-16)
    t = min(1.0, max(0.0, u))
    return math.hypot(x - x0 - t * dx, y - y0 - t * dy)


def _matches(topo, ref, pin, net, x, y):
    pads, vias, traces = [], [], []
    key = [ref.net, ref.layer_id, ref.run, ref.index] if ref else None
    for b in topo.blocks:
        origin = b.origin
        if pin and [pin.designator, pin.pin] in (origin.get("pins") or []):
            pads.append(b.id)
        if origin.get("via") and net in origin.get("nets", []):
            vx, vy = origin["via"]
            if math.hypot(x - vx, y - vy) <= 0.3:
                vias.append(b.id)
        if key and key in (origin.get("segments") or []):
            spans = origin.get("spans")
            if not spans or any(
                name == net and lid == ref.layer_id
                and _distance(x, y, a, c, d, e) <= width / 2 + 1e-5
                for name, lid, a, c, d, e, width in spans
            ):
                traces.append(b.id)
    return pads or vias or traces


def follow_board(window, ref, pin, net, x, y):
    """A board click selects the corresponding symbol(s) without raising another window."""
    from fysa.viewer.prelayout.window import PrelayoutWindow
    for win in QApplication.topLevelWidgets():
        if not isinstance(win, PrelayoutWindow) or not win.isVisible():
            continue
        if not win.topo.board_key or win.topo.board_key != window.board.routing_key:
            continue
        try:
            ids = _matches(win.topo, ref, pin, net, x, y)
        except (TypeError, ValueError, KeyError, IndexError):
            continue  # invalid optional provenance in a manually edited file
        if ids:
            with QSignalBlocker(win.scene):
                win.scene.clearSelection()
                for bid in ids:
                    win.scene.blocks[bid].setSelected(True)
            win._pins.clear()
            win._on_selection()
            win.view.ensureVisible(win.scene.blocks[ids[0]])


def _highlight(window, blocks, zoom):
    board = window.board
    points = []
    strips = defaultdict(list)
    for block, port in blocks:
        origin = block.origin
        # The symbol represents the whole pair or bundle. A physical pin
        # identifies just its own leg, even when the symbol is mirrored.
        nets = block.board_nets(port) if port else ()
        if via := origin.get("via"):
            points.append(tuple(via))
        for designator, pin in origin.get("pins", ()):
            comp = board.component(designator)
            points.extend((p.center.x, p.center.y) for p in comp.pins
                          if p.designator == pin and (not nets or p.net in nets))
        if origin.get("part") and not origin.get("pins"):
            comp = board.component(origin["part"])
            points.extend((p.center.x, p.center.y) for p in comp.pins)
        if spans := origin.get("spans"):
            for net, lid, x0, y0, x1, y1, width in spans:
                if not nets or net in nets:
                    strips[lid].append(band_tris([(x0, y0), (x1, y1)], width))
        else:
            for raw in origin.get("segments", ()):
                ref = SegRef(*raw)
                if nets and ref.net not in nets:
                    continue
                s = segment(board, ref)
                strips[ref.layer_id].append(band_tris([(p.x, p.y) for p in s.points()], s.width_mm))
    tris = {lid: np.concatenate(v) for lid, v in strips.items()}
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in points):
        return False
    if not all(np.isfinite(arr).all() for arr in tris.values()):
        return False
    canvas = window.canvas
    canvas.link_points = points
    canvas.link_tris = tris
    canvas.update()
    if not tris and not points:
        return False
    if zoom:
        window._go_to_tab("Board")
        bounds = [*points]
        for arr in tris.values():
            if len(arr):
                bounds.extend([arr.min(axis=0), arr.max(axis=0)])
        if bounds:
            xs, ys = zip(*bounds, strict=True)
            pad = max(2.0, 0.18 * max(max(xs) - min(xs), max(ys) - min(ys)))
            canvas.fit((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()
    return True


def show_on_board(topo, ids, *, zoom=False) -> bool:
    """Only match an already open board with the same copper and pin ordering."""
    if not topo.board_key:
        return False
    from fysa.viewer.window import FysaWindow
    blocks = []
    for ref in ids:
        bid, _, port = ref.partition(".")
        if topo.has_block(bid):
            blocks.append((topo.block(bid), port))
    for win in QApplication.topLevelWidgets():
        if (isinstance(win, FysaWindow) and win.isVisible() and win.board is not None
                and win.board.routing_key == topo.board_key):
            try:
                return _highlight(win, blocks, zoom)
            except (KeyError, ValueError, TypeError, IndexError, OverflowError):
                return False
    return False
