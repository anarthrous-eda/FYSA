# Follows FYPA (github.com/anarthrous-eda/FYPA) fypa/viewer/board_scene.py at commit
# 3f5fcfc, rewritten for FYSA's board window. AGPL-3.0-or-later; see NOTICE.
"""The realistic board and the parts' 3D bodies: built away from the GUI
thread the first time each is wanted, then handed to the canvas's lit pass.

Neither changes any result: both are pictures of the board.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QThreadPool, Signal, Slot

from fysa.board import Board
from fysa.viewer.component_models import Cancelled, component_meshes
from fysa.viewer.copper import BoardCopper
from fysa.viewer.features import BOTTOM, TOP, pad_box
from fysa.viewer.lit_surface import SurfaceDraw, merge_ranges
from fysa.viewer.prefs import view_choice
from fysa.viewer.realistic import RealisticBoard, RealisticLook, _tris, look_from_dict
from fysa.viewer.realistic_features import Artwork, board_shape, build_artwork

log = logging.getLogger(__name__)

_REAL, _BODIES = "realistic", "bodies"
#: A build that ends sooner than this shows no progress card at all.
_CARD_DELAY_MS = {_REAL: 400, _BODIES: 600}
#: Fewest seconds between progress updates sent to the window.
_PROGRESS_INTERVAL_S = 0.1
#: A body's colour where its model gives none: a real model's, an outline's.
_BODY_RGBA = (0.19, 0.21, 0.24, 1.0)
_OUTLINE_RGBA = (0.34, 0.36, 0.4, 1.0)


def saved_look() -> RealisticLook:
    """Settings > Appearance: the realistic board's materials."""
    return look_from_dict({k: view_choice(k) for k in ("mask", "finish", "silk")})


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def bodies_progress_text(stage: str, done: int, total: int) -> str:
    if stage == "convert":
        return f"Converting new 3D models: {done} / {total}"
    if stage == "place":
        return f"Placing 3D bodies: {done} / {total}"
    return "Loading 3D bodies…"


def bodies_done_text(models: dict) -> str:
    approx = sum(1 for _side, _mesh, a in models.values() if a)
    text = f"Loaded {_plural(len(models), '3D body', '3D bodies')}"
    if approx:
        text += f" ({approx} approximate: no model found)"
    return text + "."


def build_realistic(board: Board, copper: BoardCopper) -> tuple[RealisticBoard, Artwork]:
    face = board_shape(board)
    layers = [c.layer_id for c in board.stackup.copper]
    if face is None or not layers:
        raise ValueError("the design has no board outline or no layer stack")
    outer = {TOP: layers[0]}
    if len(layers) > 1:
        outer[BOTTOM] = layers[-1]
    art = build_artwork(board)
    tris = {side: copper.layers[lid].vertices for side, lid in outer.items()
            if lid in copper.layers}
    return RealisticBoard(_tris(face), face, copper.shapes, art, outer, tris), art


def part_boxes(board: Board) -> list[dict]:
    """Each part's pads' bounding box, for the parts with no body of their own."""
    x = board.extract
    points: dict[int, list[tuple[float, float]]] = {}
    for p in x.pads:
        if p.component_index >= 0:
            points.setdefault(p.component_index, []).extend(pad_box(p))
    out = []
    for i, c in enumerate(x.pcb_components):
        if i in points:
            xy = np.array(points[i])
            out.append({"designator": c.designator, "side": c.layer_name,
                        "bbox": (*xy.min(axis=0), *xy.max(axis=0))})
    return out


@dataclass
class BodyBatch:
    """The bodies on one side in one material, as one buffer: a board has
    thousands of parts, and a draw for each takes far longer than drawing them."""
    side: str
    approx: bool
    names: list[str]
    verts: np.ndarray
    first: np.ndarray
    count: np.ndarray

    @property
    def key(self) -> tuple[str, str, bool]:
        return ("bodies", self.side, self.approx)

    def ranges(self, visible: Callable[[str], bool]) -> tuple[np.ndarray, np.ndarray]:
        """The vertices of the bodies shown, as :class:`SurfaceDraw` takes them."""
        on = np.array([visible(n) for n in self.names], bool)
        return merge_ranges(self.first[on], self.count[on])


def batch_bodies(models: dict) -> list[BodyBatch]:
    """``{name: (side, vertices, approximate)}`` in as few buffers as there
    are sides and materials."""
    groups: dict[tuple[str, bool], list[str]] = {}
    for name, (side, _mesh, approx) in models.items():
        groups.setdefault((side, bool(approx)), []).append(name)
    out = []
    for (side, approx), names in groups.items():
        meshes = [models[n][1] for n in names]
        count = np.array([len(m) for m in meshes], np.int32)
        first = np.concatenate([[0], np.cumsum(count)[:-1]]).astype(np.int32)
        out.append(BodyBatch(side, approx, names, np.concatenate(meshes), first, count))
    return out


class BoardScene(QObject):
    _ready = Signal(object, str, object, str)          # (design, key, result, error)
    _progress = Signal(object, str, int, int)          # (design, stage, done, total)

    def __init__(self, win) -> None:
        super().__init__(win)
        self.w = win
        self.canvas = win.canvas
        self.data: dict[str, object] = {}
        self._batches: list[BodyBatch] = []
        self.pending: set[str] = set()
        self._token = object()                         # a new one for each design
        self._quitting = False
        self._look: RealisticLook | None = None
        self._drawn_side: tuple[str, bool] | None = None
        self._ready.connect(self._on_ready)
        self._progress.connect(self._on_progress)
        self.canvas.viewChanged.connect(self._on_view)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_quit)

    # --- what is wanted ------------------------------------------------------------

    def realistic_available(self) -> bool:
        """With the tags and the plain board (Copper). The other modes show
        results on the layers' copper, which the realistic board would hide."""
        from fysa.viewer.board_colours import MODE_COPPER, MODE_TAGS
        return self.w.colour_mode() in (MODE_TAGS, MODE_COPPER)

    def realistic_wanted(self) -> bool:
        return self.w.realistic_act.isChecked() and self.realistic_available()

    def realistic_shown(self) -> bool:
        return self.realistic_wanted() and self.data.get(_REAL) is not None

    def bodies_wanted(self) -> bool:
        return self.w.bodies_act.isChecked() and self.canvas.mode == "3d"

    def bodies(self) -> dict:
        found = self.data.get(_BODIES)
        return found if isinstance(found, dict) else {}

    # --- building ------------------------------------------------------------------

    def reset(self) -> None:
        """Another design: let go of the last one's geometry."""
        self._token = object()
        self.data.clear()
        self._batches = []
        self.pending.clear()
        for key in (_REAL, _BODIES):
            self.w.statusBar().end_progress(key)
        self.canvas.lit.retain(())
        self.w.models_panel.populate({})
        self.w.realistic_panel.set_features(None)

    def _on_quit(self) -> None:
        # A load running on stops at its next progress report, so closing
        # does not wait for every model.
        self._quitting = True

    def _build(self, key: str) -> None:
        if key in self.pending or key in self.data:
            return
        board, copper = self.w.board, self.w.copper
        if board is None or copper is None:
            return
        self.pending.add(key)
        self.w.statusBar().progress(
            key, "Building the realistic board…" if key == _REAL
            else bodies_progress_text("", 0, 0), delay_ms=_CARD_DELAY_MS[key])
        token, last = self._token, [0.0]

        def report(stage: str, done: int, total: int) -> None:
            if self._quitting or self._token is not token:
                raise Cancelled
            now = time.monotonic()
            if done in (0, total) or now - last[0] >= _PROGRESS_INTERVAL_S:
                last[0] = now
                self._progress.emit(token, stage, done, total)

        def work() -> None:
            result, error = None, ""
            try:
                if key == _REAL:
                    result = build_realistic(board, copper)
                else:
                    result = component_meshes({"components": part_boxes(board)}, board.extract,
                                              report)
            except Cancelled:
                return
            except Exception as e:  # noqa: BLE001 - a picture: say so and carry on
                log.exception("Building the %s failed", key)
                error = str(e) or type(e).__name__
            try:
                self._ready.emit(token, key, result, error)
            except RuntimeError:
                pass                                   # the window closed meanwhile

        QThreadPool.globalInstance().start(work)

    @Slot(object, str, int, int)
    def _on_progress(self, token, stage: str, done: int, total: int) -> None:
        if token is self._token and _BODIES in self.pending:
            self.w.statusBar().progress(_BODIES, bodies_progress_text(stage, done, total),
                                        done, total, delay_ms=_CARD_DELAY_MS[_BODIES])

    @Slot(object, str, object, str)
    def _on_ready(self, token, key: str, result, error: str) -> None:
        if token is not self._token:
            return                                     # the last design's
        self.pending.discard(key)
        bar = self.w.statusBar()
        if key == _REAL:
            self.data[key] = result[0] if result else None
            if result:
                self.w.realistic_panel.set_features(result[1])
            bar.end_progress(key, f"Can't draw the realistic board: {error}" if error else "",
                             15000, always=bool(error))
        else:
            self.data[key] = result
            self._batches = batch_bodies(result or {})
            self.w.models_panel.populate(result or {})
            bar.end_progress(key, f"Can't load the 3D bodies: {error}" if error
                             else bodies_done_text(result), 15000 if error else 6000,
                             always=bool(error))
        self.update()

    def wait(self, timeout_s: float = 60.0) -> bool:
        """Block (processing events) until nothing is being built. For tests."""
        end = time.monotonic() + timeout_s
        while self.pending and time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        return not self.pending

    # --- drawing -------------------------------------------------------------------

    def _on_view(self) -> None:
        # In 2D the realistic board is one face: draw the one now looked at.
        if (self.canvas.mode, self.canvas.from_bottom) != self._drawn_side:
            self.update()

    def update(self) -> None:
        """Build what is newly wanted, and give the canvas what there is."""
        w, canvas = self.w, self.canvas
        self._drawn_side = (canvas.mode, canvas.from_bottom)
        three_d = canvas.mode == "3d"
        if w.board is not None:
            if self.realistic_wanted():
                self._build(_REAL)
            if self.bodies_wanted():
                self._build(_BODIES)
        look = saved_look()
        if look != self._look:
            self._look = look
            w.realistic_panel.set_look(look)
        real = self.data.get(_REAL) if self.realistic_wanted() else None
        w.set_layer_heights(real is not None)
        keys: list = []
        draws: list[SurfaceDraw] = []
        if isinstance(real, RealisticBoard):
            depth = w.board_depth_mm()
            sides = ([(TOP, 0.0), (BOTTOM, -depth)] if three_d
                     else [(BOTTOM if canvas.from_bottom else TOP, 0.0)])
            keys = real.push(canvas.lit, self._token, depth if three_d else None)
            draws = real.draws(look, sides, three_d=three_d, styles=w.realistic_panel.styles())
        canvas.surface_draws = draws
        canvas.body_draws = {TOP: [], BOTTOM: []}
        if self.bodies_wanted():
            z = dict(zip((BOTTOM, TOP), canvas._stack_z(), strict=True))
            own = w.model_colours_box.isChecked()
            for batch in self._batches:
                keys.append(batch.key)
                if not canvas.lit.has_geometry(batch.key, self._token):
                    canvas.lit.set_geometry(batch.key, batch.verts, self._token)
                ranges = batch.ranges(w.models_panel.visible)
                if len(ranges[0]):
                    canvas.body_draws[batch.side].append(SurfaceDraw(
                        batch.key, _OUTLINE_RGBA if batch.approx else _BODY_RGBA,
                        z=z[batch.side], base=True, own_colours=own, ranges=ranges))
        else:
            # Kept on the graphics card: 3D will want them again.
            keys += [batch.key for batch in self._batches]
        canvas.lit.retain(set(keys))
        w.sync_scene_panels(real is not None)
        canvas.update()
