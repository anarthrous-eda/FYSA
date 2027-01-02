"""The board canvas: copper per layer in OpenGL, in 2D or 3D, with net
highlights and pin markers.

Interactions follow FYPA's canvas (:mod:`fypa.gl_mesh_viewer`):

* **2D:** right drag pans; a left click (no drag) picks; left drag sweeps a
  selection box (:attr:`BoardCanvas.boxSelected`): dragged left to right it
  takes what is wholly inside, right to left all it touches; the wheel zooms
  1.2x per click about the cursor; middle drag zooms about the press
  point (drag up = in). The view is a fixed mm-per-pixel scale, Y up. Seen
  from below, the board is turned over left to right.
* **3D** (:mod:`fysa.viewer.orbit_camera`): right drag pans, Shift +
  right drag rotates (pitch clamped to +-90 degrees), the wheel and middle
  drag zoom; all of them hold the board point under the cursor. The default
  camera looks straight down. A click picks on the active layer's plane (the
  cursor ray is intersected with it).

Drawing: the canvas renders off screen and shows the frame as an image
(:mod:`fysa.viewer.offscreen_gl`), with an OpenGL 3.3 core context with 4x MSAA (as FYPA requests it), one
shader with an MVP matrix for both modes. Each layer's copper is one vertex
buffer (:class:`fysa.viewer.copper.LayerMesh`) drawn at the layer's height
(:attr:`BoardCanvas.layer_z`; 3D only). In 2D the visible layers are drawn
far side first with the active layer last, then the highlighted nets on top.
In 3D each layer is drawn back to front with its own highlights, and the
board features on the far side go before the layers, so transparency reads
correctly from either side. A via is drawn on the shown layers it reaches, so
the layers in front of a buried one cover it (:mod:`fysa.viewer.via_spans`).
Driver / receiver markers are
right-pointing solid triangles of a fixed size on screen: purple for a
driver, yellow for a receiver, named in the key at the top right
(:mod:`fysa.viewer.board_key`).
"""
from __future__ import annotations

import ctypes
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QTransform,
)

from fysa.viewer.backdrop import Backdrop, link_program
from fysa.viewer import board_key as bk
from fysa.viewer import via_spans
from fysa.viewer.copper import BoardCopper
from fysa.viewer.features import FeatureMesh
from fysa.viewer.fypa_copies.theme import current_theme
from fysa.viewer.lit_surface import LitSurfacePass, SurfaceDraw
from fysa.viewer.navlib_adapter import NavlibMixin
from fysa.viewer.offscreen_gl import OffscreenGLWidget
from fysa.viewer.orbit_camera import (
    CAM_DEFAULT_PITCH_DEG,
    CAM_DEFAULT_YAW_DEG,
    CAM_FOV_DEG,
    CLICK_SLOP_PX,
    MIDDLE_ZOOM_PIXELS_PER_DOUBLING,
    ROTATE_PIXELS_PER_DEG,
    WHEEL_ZOOM_STEP,
    OrbitCamera,
)
from fysa.viewer.scale_bar import pick_length

log = logging.getLogger(__name__)

DRIVER_COLOUR = "#8f0da4"     # FYSA purple: transmitter / driver
RECEIVER_COLOUR = "#f0f921"   # FYSA yellow: receiver
VIOLATION_RGBA = (0.95, 0.12, 0.12, 1.0)
SEGMENT_RGBA = (1.0, 0.25, 0.72, 1.0)
MARKER_PX = 18.0
#: The view cube's buttons in the bottom-right corner, which the scale bar
#: keeps clear of, px.
_CORNER_PX = 40.0
#: Half the width of the board origin's cross, px.
_ORIGIN_ARM_PX = 12.0
#: Sine of the tilt below which 3D counts as seen from the side.
_EDGE_ON = 0.02

_VERT = """
#version 330 core
layout(location = 0) in vec2 pos;
uniform mat4 mvp;
uniform float z;
void main() { gl_Position = mvp * vec4(pos, z, 1.0); }
"""
_FRAG = """
#version 330 core
uniform vec4 color;
out vec4 frag;
void main() { frag = color; }
"""


def _rgba(colour: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    c = QColor(colour)
    return (c.redF(), c.greenF(), c.blueF(), alpha)


# --- matrices (row-major numpy; uploaded with transpose) ---------------------------

def perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) / 2)
    m = np.zeros((4, 4))
    m[0, 0] = f / aspect
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2 * far * near / (near - far)
    m[3, 2] = -1.0
    return m


def orthographic(half_w: float, half_h: float, near: float, far: float) -> np.ndarray:
    m = np.eye(4)
    m[0, 0], m[1, 1] = 1.0 / half_w, 1.0 / half_h
    m[2, 2] = -2.0 / (far - near)
    m[2, 3] = -(far + near) / (far - near)
    return m


def look_at(eye: np.ndarray, target: np.ndarray, up: np.ndarray) -> np.ndarray:
    f = target - eye
    f = f / np.linalg.norm(f)
    s = np.cross(f, up)
    s = s / np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


@dataclass
class Marker:
    x: float
    y: float
    role: str          # "driver" | "receiver"


@dataclass
class FeatureDraw:
    """One Board Features draw: a feature mesh (by key) in a colour, solid or
    wire, all items or only ``items``."""
    key: tuple[str, str, str]
    rgba: tuple[float, float, float, float]
    solid: bool = True
    items: np.ndarray | None = None


@dataclass
class TextDraw:
    text: str
    x: float
    y: float
    height_mm: float
    rotation_deg: float
    mirrored: bool
    rgba: tuple[float, float, float, float]


@dataclass
class _GpuLayer:
    vao: int
    vbo: int
    n: int


class BoardCanvas(NavlibMixin, OrbitCamera, OffscreenGLWidget):
    """Copper layers, net highlights and pin markers."""

    #: World position of a left click (not a drag).
    clicked = Signal(float, float)
    contextRequested = Signal(float, float, object)
    #: A row of the key was clicked, so what it names was hidden or shown.
    keyClicked = Signal(str)
    #: True while :attr:`clicked` is emitted for a Ctrl+click.
    click_ctrl = False
    #: The same for a Shift+click, which picks segments of a trace.
    click_shift = False
    #: A left drag in 2D swept a box: its corners (x0, y0, x1, y1) in mm,
    #: whether it takes all it touches (dragged right to left on screen) or
    #: only what is wholly inside, and whether Shift (add to the selection)
    #: and Ctrl (add, or take out) were held at the press.
    boxSelected = Signal(float, float, float, float, bool, bool, bool)
    #: World position under the cursor.
    hovered = Signal(float, float)
    #: The view mode changed ("2d" / "3d").
    modeChanged = Signal(str)
    #: The view moved, turned or changed size.
    viewChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(200, 200)
        self._copper: BoardCopper | None = None
        self._outline = np.zeros((0, 2), np.float32)
        self._pending_upload = False
        self._gpu: dict[int, _GpuLayer] = {}
        self._gpu_edges: dict[int, _GpuLayer] = {}
        self._features = None                     # fysa.viewer.features.BoardFeatures
        self._feat_gpu: dict[tuple[str, str, str], tuple[_GpuLayer, _GpuLayer]] = {}
        self._outline_gpu: _GpuLayer | None = None
        self._dyn: _GpuLayer | None = None
        self._prog = 0
        self._uni: dict[str, int] = {}
        self._drawable = False                    # the shaders are ready
        self._frame_dirty = True
        self.gl_error: str | None = None
        # Drawing state set by the window.
        self.layer_order: list[int] = []          # bottom to top
        self.layer_colours: dict[int, str] = {}
        self.layer_z: dict[int, float] = {}       # 3D height of each layer, mm
        self.visible_layers: set[int] = set()
        self.active_layer: int | None = None
        self.highlights: list[tuple[frozenset[str], str]] = []   # (nets, colour)
        #: Shapes a result colours apart from their net's other copper:
        #: ``(colour, triangles in mm per layer)``, over the highlights.
        self.result_tris: list[tuple[str, dict[int, np.ndarray]]] = []
        self._result_gpu: dict[int, list[tuple[str, _GpuLayer]]] = {}
        self._result_dirty = False
        self.selected_nets: frozenset[str] = frozenset()
        self._selection_paths: dict[int, QPainterPath] = {}
        #: Layers drawn faint (plane layers: a full sheet would hide the rest).
        self.faint_layers: set[int] = set()
        #: Per-layer opacity from the Physical layers transparency buttons
        #: (1 = none set, 0 = invisible), and wire (False) / solid (True).
        self.layer_opacity: dict[int, float] = {}
        self.layer_solid: dict[int, bool] = {}
        self.feature_draws: list[FeatureDraw] = []
        #: The plain board (Colour by: Copper): no layer is dimmed to make tags
        #: and results stand out (see :meth:`layer_alpha`).
        self.plain_copper = False
        #: Whether the coupling scan's overlay below is drawn: not on the plain
        #: board (Colour by: Copper).
        self.show_scan = True
        #: Coupling-scan overlay: line segments (pairs of points) drawn as
        #: bands a few pixels wide, and violation points drawn as red rings.
        self.overlay_lines = np.zeros((0, 2), np.float32)
        self.overlay_rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 0.9)
        self.violations: list[tuple[float, float]] = []
        self.focus_violation: tuple[float, float] | None = None
        #: A position marked from a plot (the Impedance tab's path cursor):
        #: drawn as a yellow ring with a dot.
        self.probe_point: tuple[float, float] | None = None
        #: The part Find went to (fysa.viewer.find_bar): the same ring and
        #: dot, kept apart from the Impedance tab's cursor.
        self.find_point: tuple[float, float] | None = None
        #: The trace segments picked for the Trace panel, as triangles (mm)
        #: per layer.
        self.segment_tris: dict[int, np.ndarray] = {}
        self.link_points: list[tuple[float, float]] = []
        self.link_tris: dict[int, np.ndarray] = {}
        #: Legend of the colour mode, drawn in the corner: a title and
        #: ``(colour, label)`` rows. Empty: no legend.
        self.legend_title = ""
        self.legend: list[tuple[str, str]] = []
        self.text_draws: list[TextDraw] = []
        self.dim_others = False
        #: One colour for all the copper that is not highlighted, or ``None``
        #: for the layers' own colours. Set while a result colours the board:
        #: a red layer would read as a failure.
        self.base_colour: str | None = None
        self.markers: list[Marker] = []
        #: The tags' rows in the key, set by the window, which draws them.
        self.tag_rows: list[bk.KeyRow] = []
        #: Keys of what the user hid by clicking its row in the key.
        self.hidden_keys: set[str] = set()
        #: Top of the key, px: lower when the buttons need the full width.
        self.key_top = 8.0
        self._key_press = False
        self._backdrop = Backdrop()
        #: The realistic board and the parts' bodies (fysa.viewer.board_scene).
        #: With ``surface_draws`` the board is drawn realistic, not in layers.
        self.lit = LitSurfacePass()
        self.surface_draws: list[SurfaceDraw] = []
        #: The copper layer (None: no copper) and 3D height of each face of
        #: the realistic board; empty in the layer views.
        self.faces: dict[str, tuple[int | None, float]] = {}
        self.body_draws: dict[str, list[SurfaceDraw]] = {"top": [], "bottom": []}
        self.message = ""
        self.show_scale_bar = True
        self.show_board_origin = False
        #: Each via's layer span written in its hole (fysa.viewer.via_spans),
        #: and how the realistic board draws its rows, for the vias it hides.
        self.show_via_spans = False
        self.realistic_styles: Callable[[], dict] | None = None
        # 2D view: centre (mm) and scale (mm per logical pixel).
        self.cx = 0.0
        self.cy = 0.0
        self.mpp = 0.1
        # 3D camera: orbit about a target.
        self.mode = "2d"
        self.cam_target = np.zeros(3)
        self.cam_yaw = CAM_DEFAULT_YAW_DEG
        self.cam_pitch = CAM_DEFAULT_PITCH_DEG
        self.cam_dist = 100.0
        self._press: QPointF | None = None
        self._press_button = Qt.MouseButton.NoButton
        self._press_shift = False
        self._press_ctrl = False
        #: The far corner of the selection box being dragged (widget px); the
        #: near one is the press.
        self._box_to: QPointF | None = None
        self._press_view: tuple = ()
        self._dragging = False
        self._mid_press: QPointF | None = None
        self._mid_world = (0.0, 0.0)
        self._mid_mpp = 0.1
        self._mid_dist = 100.0
        #: 3D: the board point a drag began on, and the target at that moment.
        self._pivot = np.zeros(3)
        self._mid_pivot = np.zeros(3)
        self._mid_target = np.zeros(3)

    # --- redrawing ---------------------------------------------------------------

    # Events after which the kept frame may be stale.
    _STALE_FRAME = (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.PaletteChange,
                    QEvent.Type.StyleChange, QEvent.Type.ScreenChangeInternal,
                    QEvent.Type.DevicePixelRatioChange)

    def update(self, *args) -> None:
        """Ask for a new frame. A repaint without one (a tooltip or the view
        cube moved over the board) shows the kept image again."""
        self._frame_dirty = True
        super().update(*args)

    def event(self, e) -> bool:
        if e.type() in self._STALE_FRAME:
            self._frame_dirty = True
        return super().event(e)

    def resizeGL(self, w: int, h: int) -> None:
        self.viewChanged.emit()

    def view_changed(self) -> None:
        self.viewChanged.emit()
        self.update()

    # --- data ------------------------------------------------------------------

    def set_features(self, features) -> None:
        """Board features (:class:`fysa.viewer.features.BoardFeatures`)."""
        self._features = features
        self._pending_upload = True
        self.update()

    def set_copper(self, copper: BoardCopper | None, outline: list[tuple[float, float]]) -> None:
        self._copper = copper
        self.set_selected_nets(frozenset())
        self._outline = (np.asarray(outline, dtype=np.float32).reshape(-1, 2)
                         if outline else np.zeros((0, 2), np.float32))
        self._pending_upload = True
        self.update()

    def set_selected_nets(self, nets: frozenset[str]) -> None:
        """Keep the selected copper's boundaries in board mm across pans and zooms."""
        if self.selected_nets == nets:
            return
        self.selected_nets = nets
        self._selection_paths.clear()
        if nets and self._copper is not None:
            for lid in self._copper.layers:
                shapes = [self._copper.shapes.get((lid, n)) for n in nets]
                path = QPainterPath()
                # Both the outer edges and the cutouts of each island, with no
                # lines connecting separate rings or crossing the triangulation.
                for ring in shapely.get_rings(shapely.get_parts(shapes)):
                    points = shapely.get_coordinates(ring).tolist()
                    path.moveTo(*points[0])
                    for x, y in points[1:-1]:
                        path.lineTo(x, y)
                    path.closeSubpath()
                if not path.isEmpty():
                    self._selection_paths[lid] = path
        self.update()

    def set_result_tris(self, tris: list[tuple[str, dict[int, np.ndarray]]]) -> None:
        if tris is not self.result_tris and (tris or self.result_tris):
            self.result_tris = tris
            self._result_dirty = True
            self.update()

    def _upload_result(self, GL) -> None:
        for layer in self._result_gpu.values():
            for _colour, g in layer:
                self._free(GL, g)
        self._result_gpu = {}
        for colour, by_layer in self.result_tris:
            for lid, v in by_layer.items():
                self._result_gpu.setdefault(lid, []).append((colour, self._make_buffer(GL, v)))
        self._result_dirty = False

    def has_board(self) -> bool:
        return self._copper is not None

    def near_first_layers(self) -> list[int]:
        """The visible layers, the side facing the view first."""
        order = self.layer_order if self.from_bottom else reversed(self.layer_order)
        return [lid for lid in order if lid in self.visible_layers]

    def _bounds(self) -> tuple[float, float, float, float] | None:
        return self._copper.bounds if self._copper is not None else None

    def fit(self, bounds: tuple[float, float, float, float] | None = None) -> None:
        """Fit *bounds* (default: the copper's) in the view with a margin."""
        bounds = bounds or self._bounds()
        if bounds is None:
            return
        x0, y0, x1, y1 = bounds
        w, h = max(self.width(), 1), max(self.height(), 1)
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.mpp = max((x1 - x0) / w, (y1 - y0) / h, 1e-6) * 1.08
        self.stop_animation()
        if self.mode == "3d":
            self._frame_3d_from_2d()
        self.view_changed()

    def set_layer_heights(self, heights: dict[int, float]) -> None:
        """Move the layers in 3D, the camera's target keeping its place in the
        stack."""
        if heights == self.layer_z:
            return
        z0, z1 = self._stack_z()
        part = (float(self.cam_target[2]) - z0) / (z1 - z0) if z1 > z0 else 0.5
        self.layer_z = heights
        z0, z1 = self._stack_z()
        self.cam_target = np.array([self.cam_target[0], self.cam_target[1],
                                    z0 + min(max(part, 0.0), 1.0) * (z1 - z0)])
        self.update()

    # --- modes ---------------------------------------------------------------------

    def _z_mid(self) -> float:
        return sum(self._stack_z()) / 2

    def _frame_3d_from_2d(self) -> None:
        """Point the 3D camera at what the 2D view shows."""
        half_h = max(self.height(), 1) * self.mpp / 2
        self.cam_target = np.array([self.cx, self.cy, self._z_mid()])
        self.cam_dist = max(half_h / math.tan(math.radians(CAM_FOV_DEG) / 2), 1e-3)

    def set_view_mode(self, mode: str) -> None:
        if mode == self.mode or mode not in ("2d", "3d"):
            return
        self.stop_animation()
        if mode == "3d":
            self._frame_3d_from_2d()
        else:
            # Keep the framing: the 3D target becomes the 2D centre.
            self.cx, self.cy = float(self.cam_target[0]), float(self.cam_target[1])
            half_h = self.cam_dist * math.tan(math.radians(CAM_FOV_DEG) / 2)
            self.mpp = max(2 * half_h / max(self.height(), 1), 1e-9)
        self._box_to = None                      # a box is of the 2D view only
        self.mode = mode
        self.modeChanged.emit(mode)
        self.view_changed()

    # --- camera / matrices -----------------------------------------------------------

    def mvp(self) -> np.ndarray:
        w, h = max(self.width(), 1), max(self.height(), 1)
        if self.mode == "2d":
            sx, sy = 2.0 / (w * self.mpp), 2.0 / (h * self.mpp)
            m = np.zeros((4, 4))
            sx *= self._x_direction
            m[0, 0], m[0, 3] = sx, -self.cx * sx
            m[1, 1], m[1, 3] = sy, -self.cy * sy
            m[3, 3] = 1.0
            return m
        _, up, back = self._cam_basis()
        eye = self.cam_target + self.cam_dist * back
        span = 1.0
        b = self._bounds()
        if b is not None:
            span = max(b[2] - b[0], b[3] - b[1], 1.0)
        view = look_at(eye, self.cam_target, up)
        if self.is_orthographic:
            half_h = self.cam_dist * math.tan(math.radians(CAM_FOV_DEG) / 2)
            # A slab about the target that holds the whole board, however
            # close the camera is.
            reach = 2 * span
            if b is not None:
                x, y, _z = self.cam_target
                reach += math.hypot(x - (b[0] + b[2]) / 2, y - (b[1] + b[3]) / 2)
            return orthographic(half_h * w / h, half_h, self.cam_dist - reach,
                                self.cam_dist + reach) @ view
        near = max(self.cam_dist * 0.01, 1e-3)
        far = self.cam_dist * 4 + span * 4
        return perspective(CAM_FOV_DEG, w / h, near, far) @ view

    def _mm_per_px(self) -> float:
        if self.mode == "2d":
            return self.mpp
        return 2 * self.cam_dist * math.tan(math.radians(CAM_FOV_DEG) / 2) / max(self.height(), 1)

    # --- coordinates -------------------------------------------------------------

    def _pick_z(self) -> float:
        """The height a 3D view's clicks land on: the active layer's, or the
        realistic board's face."""
        if self.surface_draws:
            return self.near_z()
        return self.layer_z.get(self.active_layer, 0.0) if self.active_layer is not None else 0.0

    def screen_to_world(self, px: float, py: float) -> tuple[float, float]:
        """World (x, y) under a screen point: on the board plane in 2D, on
        the active layer's plane in 3D."""
        if self.mode == "2d":
            return (self.cx + (px - self.width() * 0.5) * self.mpp * self._x_direction,
                    self.cy - (py - self.height() * 0.5) * self.mpp)
        w, h = max(self.width(), 1), max(self.height(), 1)
        nx, ny = 2.0 * px / w - 1.0, 1.0 - 2.0 * py / h
        inv = np.linalg.inv(self.mvp())
        a = inv @ np.array([nx, ny, -1.0, 1.0])
        b = inv @ np.array([nx, ny, 1.0, 1.0])
        a, b = a[:3] / a[3], b[:3] / b[3]
        zp = self._pick_z()
        dz = b[2] - a[2]
        t = (zp - a[2]) / dz if abs(dz) > 1e-12 else 0.0
        hit = a + t * (b - a)
        return float(hit[0]), float(hit[1])

    def world_to_screen(self, x: float, y: float) -> tuple[float, float]:
        if self.mode == "2d":
            return (self.width() * 0.5 + (x - self.cx) / self.mpp * self._x_direction,
                    self.height() * 0.5 - (y - self.cy) / self.mpp)
        z = self._pick_z()
        c = self.mvp() @ np.array([x, y, z, 1.0])
        c = c[:3] / c[3]
        return ((c[0] + 1) / 2 * self.width(), (1 - c[1]) / 2 * self.height())

    # --- GL ----------------------------------------------------------------------

    def initializeGL(self) -> None:
        try:
            from OpenGL import GL
            self._prog = link_program(GL, _VERT, _FRAG)
            self._backdrop.init_gl(GL)
            self.lit.init_gl()
            for u in ("mvp", "z", "color"):
                self._uni[u] = GL.glGetUniformLocation(self._prog, u)
            self._dyn = self._make_buffer(GL, np.zeros((0, 2), np.float32), dynamic=True)
            self._drawable = True
        except Exception as e:  # noqa: BLE001 - no GL: show a message, keep running
            self.gl_error = f"OpenGL 3.3 is not available ({e})"
            log.warning("Board canvas: %s", self.gl_error)

    @staticmethod
    def _make_buffer(GL, verts: np.ndarray, dynamic: bool = False) -> _GpuLayer:
        vao = GL.glGenVertexArrays(1)
        vbo = GL.glGenBuffers(1)
        GL.glBindVertexArray(vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
        data = np.ascontiguousarray(verts, dtype=np.float32)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, max(data.nbytes, 8),
                        data if data.nbytes else None,
                        GL.GL_DYNAMIC_DRAW if dynamic else GL.GL_STATIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, GL.GL_FALSE, 8, ctypes.c_void_p(0))
        GL.glBindVertexArray(0)
        return _GpuLayer(vao=int(vao), vbo=int(vbo), n=len(data))

    @staticmethod
    def _free(GL, g: _GpuLayer) -> None:
        GL.glDeleteBuffers(1, [g.vbo])
        GL.glDeleteVertexArrays(1, [g.vao])

    def _upload(self, GL) -> None:
        for g in list(self._gpu.values()) + list(self._gpu_edges.values()):
            self._free(GL, g)
        for a, b in self._feat_gpu.values():
            self._free(GL, a)
            self._free(GL, b)
        self._gpu.clear()
        self._gpu_edges.clear()
        self._feat_gpu.clear()
        if self._features is not None:
            for key, m in self._features.meshes.items():
                self._feat_gpu[key] = (self._make_buffer(GL, m.tris),
                                       self._make_buffer(GL, m.edges))
        if self._outline_gpu is not None:
            GL.glDeleteBuffers(1, [self._outline_gpu.vbo])
            GL.glDeleteVertexArrays(1, [self._outline_gpu.vao])
            self._outline_gpu = None
        if self._copper is not None:
            for lid, mesh in self._copper.layers.items():
                self._gpu[lid] = self._make_buffer(GL, mesh.vertices)
                self._gpu_edges[lid] = self._make_buffer(GL, mesh.edges)
        if len(self._outline):
            self._outline_gpu = self._make_buffer(GL, self._outline)
        self._pending_upload = False

    def paintGL(self) -> None:
        if not self._drawable:
            return
        # Cleared first, so an update() asked for while drawing gets a frame.
        self._frame_dirty = False
        from OpenGL import GL
        try:
            # QPainter can leave these set at the end of the last frame.
            GL.glDisable(GL.GL_SCISSOR_TEST)
            GL.glDisable(GL.GL_STENCIL_TEST)
            GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
            GL.glDepthMask(GL.GL_TRUE)
            self._paint(GL)
            GL.glBindVertexArray(0)
            GL.glUseProgram(0)
            # Text over the GL frame, painted into the same framebuffer (so a
            # grab of the canvas includes it).
            self._paint_texts()
            via_spans.paint_span_labels(self)
            self._paint_board_origin()
            self._paint_scale_bar()
            self._paint_legend()
            self._paint_key()
            self._paint_box()
            self._paint_message()
        except Exception as e:  # noqa: BLE001 - a draw error must not kill the app
            self.gl_error = f"Drawing failed ({e})"
            self._drawable = False
            log.exception("Board canvas draw failed")

    def layer_alpha(self, lid: int) -> float:
        """Opacity of a layer's base copper. On the plain board (Colour by:
        Copper), the layer's own transparency setting and nothing else. Under
        tags and results the active layer is strongest, plane layers faint and
        everything halved while nets are highlighted, so those stand out."""
        if self.plain_copper:
            return self.layer_opacity.get(lid, 1.0)
        if lid in self.faint_layers:
            a = 0.12
        elif lid == self.active_layer:
            a = 0.85
        else:
            a = 0.45
        return a * (0.45 if self.dim_others else 1.0) * self.layer_opacity.get(lid, 1.0)

    def _draw_order(self) -> list[int]:
        order = [lid for lid in self.layer_order if lid in self.visible_layers]
        if self.mode == "2d":
            if self.from_bottom:
                order.reverse()
            if self.active_layer in order:
                order.remove(self.active_layer)
                order.append(self.active_layer)
            return order
        # 3D: back to front along the view direction.
        _, _, back = self._cam_basis()
        return sorted(order, key=lambda lid: self.layer_z.get(lid, 0.0) * back[2])

    def _layer_height(self, lid: int) -> float:
        """Where *lid* is drawn: its own height in 3D, or the realistic
        board's face."""
        if self.mode != "3d":
            return 0.0
        return self.near_z() if self.faces else self.layer_z.get(lid, 0.0)

    def _draw_layer(self, GL, lid: int, base: bool, highlights: bool) -> None:
        gpu = self._gpu.get(lid)
        copper = self._copper
        if gpu is None or gpu.n == 0 or copper is None:
            return
        GL.glUniform1f(self._uni["z"], self._layer_height(lid))
        GL.glBindVertexArray(gpu.vao)
        if base:
            colour = _rgba(self.base_colour or self.layer_colours.get(lid, "#c0c0c0"),
                           self.layer_alpha(lid))
            if self.layer_solid.get(lid, True):
                GL.glUniform4f(self._uni["color"], *colour)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, gpu.n)
            else:
                # Wire style: the copper outlines, a little stronger where the
                # copper is dimmed, so the thin lines read.
                boost = 1.0 if self.plain_copper else 1.8
                edges = self._gpu_edges.get(lid)
                if edges is not None and edges.n:
                    GL.glUniform4f(self._uni["color"], colour[0], colour[1], colour[2],
                                   min(1.0, colour[3] * boost))
                    GL.glBindVertexArray(edges.vao)
                    GL.glDrawArrays(GL.GL_LINES, 0, edges.n)
                    GL.glBindVertexArray(gpu.vao)
        if highlights:
            mesh = copper.layers[lid]
            for nets, colour in self.highlights:
                firsts, counts = mesh.ranges(nets)
                if len(firsts) == 0:
                    continue
                GL.glUniform4f(self._uni["color"], *_rgba(colour, 0.95))
                for f, n in zip(firsts.tolist(), counts.tolist(), strict=True):
                    GL.glDrawArrays(GL.GL_TRIANGLES, f, n)
            for colour, part in self._result_gpu.get(lid, ()):
                GL.glUniform4f(self._uni["color"], *_rgba(colour))
                GL.glBindVertexArray(part.vao)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, part.n)

    def _paint(self, GL) -> None:
        if self._pending_upload:
            self._upload(GL)
        if self._result_dirty:
            self._upload_result(GL)
        GL.glClearColor(0.0, 0.0, 0.0, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glDisable(GL.GL_DEPTH_TEST)
        self._backdrop.draw(GL, self.width(), self.height())
        self.lit.flush()
        near, far = ("bottom", "top") if self.from_bottom else ("top", "bottom")
        if self.surface_draws:
            self.lit.draw(self, self.mvp(), [*self.surface_draws, *self.body_draws[far]])
            self._begin_flat(GL)
            self._draw_realistic_highlights(GL)
        else:
            self.lit.draw(self, self.mvp(), self.body_draws[far])
            self._begin_flat(GL)
            self._paint_layers(GL)
        if self._selection_paths and not self.message:
            GL.glBindVertexArray(0)
            GL.glUseProgram(0)
            self._paint_selection()
        self.lit.draw(self, self.mvp(), self.body_draws[near])
        self._begin_flat(GL)
        self._draw_segments(GL)
        self._draw_overlay(GL)
        self._draw_markers(GL)
        GL.glBindVertexArray(0)

    def _begin_flat(self, GL) -> None:
        """Back to flat colour, drawn in order, after the lit pass."""
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_BLEND)
        # Blend colour as usual but keep the framebuffer opaque.
        GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA,
                               GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glUseProgram(self._prog)
        GL.glUniformMatrix4fv(self._uni["mvp"], 1, GL.GL_TRUE,
                              np.ascontiguousarray(self.mvp(), dtype=np.float32))

    def near_layer(self) -> int | None:
        """The outer layer facing the view, or the one the realistic board
        shows on that side (None: no copper)."""
        if self.faces:
            return self.faces["bottom" if self.from_bottom else "top"][0]
        if not self.layer_order:
            return None
        return self.layer_order[0 if self.from_bottom else -1]

    def _draw_realistic_highlights(self, GL) -> None:
        """The tags or results on the face of the realistic board in view."""
        lid = self.near_layer()
        if lid is None:
            return
        if self.mode == "3d":
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDepthFunc(GL.GL_LEQUAL)
            GL.glDepthMask(GL.GL_FALSE)
            GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glPolygonOffset(-1.0, -4.0)
        self._draw_layer(GL, lid, base=False, highlights=True)
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_DEPTH_TEST)

    def _paint_layers(self, GL) -> None:
        order = self._draw_order()
        if self.mode == "2d":
            for lid in order:
                self._draw_layer(GL, lid, base=True, highlights=False)
                self._draw_covered_vias(GL, lid, order)
            nets = frozenset().union(*(nets for nets, _colour in self.highlights))
            for lid in order:
                self._draw_layer(GL, lid, base=False, highlights=True)
                if nets:                     # brought forward with their nets
                    self._draw_covered_vias(GL, lid, order, nets)
        else:
            self._draw_features(GL, near=False)
            for lid in order:
                self._draw_layer(GL, lid, base=True, highlights=True)
                self._draw_covered_vias(GL, lid, order)
            self._draw_edge_on_layers(GL, order)
        self._draw_features(GL, near=True)
        if self._outline_gpu is not None and self._features is None:
            GL.glBindVertexArray(self._outline_gpu.vao)
            GL.glUniform4f(self._uni["color"], 0.85, 0.85, 0.85, 0.9)
            zs = ([self.layer_z.get(lid, 0.0) for lid in self.layer_order]
                  if self.mode == "3d" else [0.0])
            for z in {min(zs, default=0.0), max(zs, default=0.0)}:
                GL.glUniform1f(self._uni["z"], z)
                GL.glDrawArrays(GL.GL_LINE_LOOP, 0, self._outline_gpu.n)

    def _draw_edge_on_layers(self, GL, order: list[int]) -> None:
        """Seen from the side a layer has no thickness to draw: show each as
        the board's outline in the layer's colour, so the stack can be read."""
        if self._outline_gpu is None or abs(self._cam_basis()[2][2]) > _EDGE_ON:
            return
        GL.glBindVertexArray(self._outline_gpu.vao)
        for lid in order:
            GL.glUniform4f(self._uni["color"], *_rgba(self.layer_colours.get(lid, "#c0c0c0")))
            GL.glUniform1f(self._uni["z"], self.layer_z.get(lid, 0.0))
            GL.glDrawArrays(GL.GL_LINE_LOOP, 0, self._outline_gpu.n)

    def _feature_zs(self, key: tuple[str, str, str]) -> list[float]:
        """Heights a feature is drawn at in 3D (one per side it is on)."""
        if self.mode != "3d" or self._features is None:
            return [0.0]
        zs = [self.layer_z.get(lid, 0.0) for lid in self.layer_order] or [0.0]
        eps = (max(zs) - min(zs)) * 0.01 + 1e-3
        side = key[1]
        if side == "top":
            return [max(zs) + eps]
        if side == "bottom":
            return [min(zs) - eps]
        m = self._features.meshes.get(key)
        ends = [self.layer_z.get(lid) for lid in (m.z_layers if m is not None else ())]
        out = [z for z in ends if z is not None]
        if not out:
            return [max(zs) + eps, min(zs) - eps]
        return sorted({max(out) + eps, min(out) - eps})

    def _draw_covered_vias(self, GL, lid: int, order: list[int],
                           nets: frozenset[str] | None = None) -> None:
        """The vias whose nearest (in 3D, or farthest) shown layer is *lid*,
        drawn before the layers in front of it, which cover them. *nets*: only
        theirs. The first and last layer's are left to :meth:`_draw_features`."""
        if self._features is None or lid == order[-1] or (self.mode == "3d" and lid == order[0]):
            return
        for d in self.feature_draws:
            m = self._features.meshes.get(d.key)
            if d.key[0] != "vias" or m is None:
                continue
            hits = via_spans.shown_layers(m, self.layer_order, order)
            if hits and (lid == hits[-1] or (self.mode == "3d" and lid == hits[0])):
                items = d.items
                if nets is not None:
                    on = m.items_on(nets)
                    items = on if items is None else np.intersect1d(items, on)
                self._draw_vias(GL, d, m, lid, items)

    def _draw_vias(self, GL, d: FeatureDraw, m: FeatureMesh, lid: int,
                   items: np.ndarray | None) -> None:
        """The *items* (None: all) of the via mesh *m*, at layer *lid*."""
        bufs = self._feat_gpu.get(d.key)
        if bufs is None or bufs[0].n == 0 or (items is not None and not len(items)):
            return
        GL.glBindVertexArray(bufs[0].vao)
        GL.glUniform4f(self._uni["color"], *d.rgba)
        GL.glUniform1f(self._uni["z"], self.layer_z.get(lid, 0.0) if self.mode == "3d" else 0.0)
        if items is None:
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, bufs[0].n)
        else:
            GL.glMultiDrawArrays(GL.GL_TRIANGLES, m.tri_first[items].astype(np.int32),
                                 m.tri_count[items].astype(np.int32), len(items))

    def _draw_features(self, GL, near: bool) -> None:
        """The board features on the side facing the camera (*near*) or the
        far one. In 2D every feature is drawn in the near pass."""
        if self._features is None:
            return
        order = self._draw_order()
        # feature_draws run bottom side first.
        draws = reversed(self.feature_draws) if self.from_bottom else self.feature_draws
        middle = sum(self._stack_z()) / 2
        for d in draws:
            bufs = self._feat_gpu.get(d.key)
            m = self._features.meshes.get(d.key)
            if bufs is None or m is None:
                continue
            if d.key[0] == "vias":
                hits = via_spans.shown_layers(m, self.layer_order, order)
                if hits and (hits[-1] == order[-1] if near else hits[0] == order[0]):
                    self._draw_vias(GL, d, m, hits[-1 if near else 0], d.items)
                continue
            tri_buf, edge_buf = bufs
            buf = tri_buf if d.solid else edge_buf
            if buf.n == 0:
                continue
            prim = GL.GL_TRIANGLES if d.solid else GL.GL_LINES
            if d.items is None:
                ranges = [(0, buf.n)]
            else:
                first = m.tri_first if d.solid else m.edge_first
                count = m.tri_count if d.solid else m.edge_count
                ranges = [(int(first[i]), int(count[i])) for i in d.items if count[i]]
                if not ranges:
                    continue
            GL.glBindVertexArray(buf.vao)
            GL.glUniform4f(self._uni["color"], *d.rgba)
            for z in self._feature_zs(d.key):
                if self.mode == "3d" and near != ((z < middle) == self.from_bottom):
                    continue
                GL.glUniform1f(self._uni["z"], z)
                for f, n in ranges:
                    GL.glDrawArrays(prim, f, n)

    def _paint_selection(self) -> None:
        """FYPA's dashed yellow selection, below bodies, picked segments and markers."""
        # Project each layer's plane through the same camera as its copper.
        # Map to pixels before stroking so dashes stay the same size at any zoom.
        mvp = self.mvp()
        w, h = self.width() / 2, self.height() / 2
        viewport = QTransform(w, 0, 0, -h, w, h)
        pen = QPen(QColor("#ffff00"), 2.0, Qt.PenStyle.DashLine)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        pen.setCosmetic(True)
        with QPainter(self.paint_device()) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for lid, path in self._selection_paths.items():
                if self.surface_draws:
                    if lid != self.near_layer():
                        continue
                elif lid not in self.visible_layers or self.layer_opacity.get(lid, 1.0) <= 0:
                    continue
                z = self._layer_height(lid)
                # Restrict (x, y, z, 1) -> (clip x, y, w) to the layer's fixed z.
                plane = mvp[[0, 1, 3], :]
                plane[:, 3] += z * plane[:, 2]
                transform = QTransform(*plane[:, [0, 1, 3]].T.ravel().tolist()) * viewport
                p.drawPath(transform.map(path))

    def _paint_texts(self) -> None:
        """Designators and silkscreen strings, drawn as text (2D only)."""
        if self.mode != "2d" or not self.text_draws or self.message or self.surface_draws:
            return
        p = QPainter(self.paint_device())
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        f = QFont()
        for t in self.text_draws:
            px = t.height_mm / self.mpp
            if px < 4:
                continue
            sx, sy = self.world_to_screen(t.x, t.y)
            if not (-50 <= sx <= self.width() + 50 and -50 <= sy <= self.height() + 50):
                continue
            f.setPixelSize(max(1, int(px)))
            p.setFont(f)
            p.setPen(QColor.fromRgbF(*t.rgba))
            p.save()
            p.translate(sx, sy)
            p.scale(self._x_direction, 1)
            p.rotate(-t.rotation_deg)
            if t.mirrored:
                p.scale(-1, 1)
            p.drawText(0, 0, t.text)
            p.restore()
        p.end()

    def _overlay_tris(self) -> tuple[np.ndarray, np.ndarray]:
        """Bands along the overlay lines and rings at the violations, as
        world-space triangles sized in screen pixels."""
        k = self._mm_per_px()
        bands: list[list[float]] = []
        pts = self.overlay_lines if self.show_scan and bk.COUPLED not in self.hidden_keys else ()
        for i in range(0, len(pts) - 1, 2):
            bands += _outline_tris([tuple(pts[i]), tuple(pts[i + 1])], 4.0 * k)[:6]
        rings: list[list[float]] = []
        issues = self.show_scan and bk.RETURN_PATH not in self.hidden_keys
        for x, y in self.violations if issues else ():
            r = (14.0 if (x, y) == self.focus_violation else 9.0) * k
            circle = [(x + r * math.cos(t), y + r * math.sin(t))
                      for t in np.linspace(0, 2 * math.pi, 20, endpoint=False)]
            rings += _outline_tris(circle, 2.5 * k)
        return (np.asarray(bands, np.float32).reshape(-1, 2),
                np.asarray(rings, np.float32).reshape(-1, 2))

    def _probe_tris(self) -> np.ndarray:
        """A ring and a centre dot at the probe point and at Find's part,
        sized in pixels."""
        k = self._mm_per_px()
        ang = np.linspace(0, 2 * math.pi, 24, endpoint=False)
        tris: list = []
        for point in (self.probe_point, self.find_point, *self.link_points):
            if point is None:
                continue
            x, y = point
            ring = [(x + 11 * k * math.cos(t), y + 11 * k * math.sin(t)) for t in ang]
            tris += _outline_tris(ring, 3.0 * k)
            dot = [(x + 3 * k * math.cos(t), y + 3 * k * math.sin(t)) for t in ang]
            for a, b in zip(dot, dot[1:] + dot[:1], strict=True):
                tris += [[x, y], list(a), list(b)]
        return np.asarray(tris, np.float32).reshape(-1, 2)

    def _draw_segments(self, GL) -> None:
        """The picked segments, over the selection's own highlight."""
        if self._dyn is None or not (self.segment_tris or self.link_tris):
            return
        GL.glBindVertexArray(self._dyn.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dyn.vbo)
        for strips, colour in ((self.segment_tris, SEGMENT_RGBA),
                               (self.link_tris, (1.0, 0.7, 0.08, 1.0))):
            GL.glUniform4f(self._uni["color"], *colour)
            for lid, v in strips.items():
                GL.glUniform1f(self._uni["z"], self.layer_z.get(lid, 0.0) if self.mode == "3d"
                               else 0.0)
                GL.glBufferData(GL.GL_ARRAY_BUFFER, v.nbytes, v, GL.GL_DYNAMIC_DRAW)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(v))

    def _draw_overlay(self, GL) -> None:
        if self._dyn is None or (not len(self.overlay_lines) and not self.violations
                                 and self.probe_point is None and self.find_point is None
                                 and not self.link_points):
            return
        bands, rings = self._overlay_tris()
        probe = self._probe_tris()
        lift = 0.01 * self._x_direction
        GL.glUniform1f(self._uni["z"], self.near_z() + lift if self.mode == "3d" else 0.0)
        GL.glBindVertexArray(self._dyn.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dyn.vbo)
        for v, rgba in ((bands, self.overlay_rgba), (rings, VIOLATION_RGBA),
                        (probe, (1.0, 0.92, 0.2, 1.0))):
            if not len(v):
                continue
            GL.glBufferData(GL.GL_ARRAY_BUFFER, v.nbytes, v, GL.GL_DYNAMIC_DRAW)
            GL.glUniform4f(self._uni["color"], *rgba)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(v))

    def _marker_triangles(self) -> dict[str, np.ndarray]:
        """Right-pointing triangles at each marker, ``MARKER_PX`` tall on
        screen, as world-space vertices per role (filled) and outline."""
        s = MARKER_PX * self._mm_per_px()
        out: dict[str, list[list[float]]] = {"driver": [], "receiver": [], "edge": []}
        for m in self.markers:
            if m.role in self.hidden_keys:
                continue
            # Tip on the pin, body to the left: the signal leaves to the right.
            back = s * (self._x_direction if self.mode == "2d" else 1)
            a = (m.x - back, m.y + s * 0.5)
            b = (m.x - back, m.y - s * 0.5)
            c = (m.x, m.y)
            out[m.role] += [list(a), list(b), list(c)]
            out["edge"] += _outline_tris([a, b, c], s * 0.07)
        return {k: np.asarray(v, np.float32).reshape(-1, 2) for k, v in out.items()}

    def _draw_markers(self, GL) -> None:
        if not self.markers or self._dyn is None:
            return
        tris = self._marker_triangles()
        GL.glUniform1f(self._uni["z"], self.near_z() if self.mode == "3d" else 0.0)
        GL.glBindVertexArray(self._dyn.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dyn.vbo)
        for key, colour in (("driver", DRIVER_COLOUR), ("receiver", RECEIVER_COLOUR),
                            ("edge", "#000000")):
            v = tris[key]
            if not len(v):
                continue
            GL.glBufferData(GL.GL_ARRAY_BUFFER, v.nbytes, v, GL.GL_DYNAMIC_DRAW)
            GL.glUniform4f(self._uni["color"], *_rgba(colour))
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(v))

    def board_origin_px(self) -> tuple[float, float] | None:
        """Where the board's origin (0 mm, 0 mm) is in the view, or None when
        it is not drawn: hidden, off the view, or behind the 3D camera."""
        if not self.show_board_origin or self.message or self._bounds() is None:
            return None
        if self.mode == "2d":
            x, y = self.world_to_screen(0.0, 0.0)
        else:
            c = self.mvp() @ np.array([0.0, 0.0, self.near_z(), 1.0])
            if c[3] <= 1e-9:
                return None
            x = (c[0] / c[3] + 1) / 2 * self.width()
            y = (1 - c[1] / c[3]) / 2 * self.height()
        if not (-_ORIGIN_ARM_PX <= x <= self.width() + _ORIGIN_ARM_PX
                and -_ORIGIN_ARM_PX <= y <= self.height() + _ORIGIN_ARM_PX):
            return None
        return float(x), float(y)

    def _paint_board_origin(self) -> None:
        """A circle with a cross through it, white over a dark halo so it
        reads on copper and background alike."""
        at = self.board_origin_px()
        if at is None:
            return
        x, y = at
        p = QPainter(self.paint_device())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for colour, width in (("#000000", 3.0), ("#ffffff", 1.2)):
            p.setPen(QPen(QColor(colour), width))
            p.drawEllipse(QPointF(x, y), 7.0, 7.0)
            p.drawLine(QPointF(x - _ORIGIN_ARM_PX, y), QPointF(x + _ORIGIN_ARM_PX, y))
            p.drawLine(QPointF(x, y - _ORIGIN_ARM_PX), QPointF(x, y + _ORIGIN_ARM_PX))
        p.end()

    def scale_bar_layout(self) -> tuple[QRectF, float, str] | None:
        """``(box in widget px, bar length in px, label)`` of the scale bar,
        or None when it isn't drawn: hidden, in 3D, or with no board. Centred
        along the bottom, moved right of the legend when that is in the way."""
        if (not self.show_scale_bar or self.mode != "2d" or self.message
                or self._bounds() is None):
            return None
        picked = pick_length(self.mpp)
        if picked is None:
            return None
        length_mm, label = picked
        bar = length_mm / self.mpp
        fm = QFontMetricsF(QFont("Segoe UI", 9))
        w = max(bar, fm.horizontalAdvance(label)) + 16.0
        h = fm.height() + 18.0
        legend = self._legend_rect()
        left = 8.0 if legend is None else legend.right() + 8.0
        right = self.width() - _CORNER_PX
        if right - left < w:
            return None
        x = min(max((self.width() - w) / 2, left), right - w)
        return QRectF(x, self.height() - 8.0 - h, w, h), bar, label

    def _paint_scale_bar(self) -> None:
        layout = self.scale_bar_layout()
        if layout is None:
            return
        box, bar, label = layout
        p = QPainter(self.paint_device())
        p.setPen(QColor(102, 102, 102))
        p.setBrush(QColor(34, 34, 34, 240))
        p.drawRect(box)
        font = QFont("Segoe UI", 9)
        text_h = QFontMetricsF(font).height()
        p.setFont(font)
        p.setPen(QColor("#e6e6e6"))
        p.drawText(QRectF(box.left(), box.top() + 3, box.width(), text_h),
                   Qt.AlignmentFlag.AlignCenter, label)
        # A tick at each end, joined along the bottom.
        pen = QPen(QColor("#ffffff"), 1.0)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        x0, y0 = box.center().x() - bar / 2, box.top() + text_h + 6
        p.drawPolyline(QPolygonF([QPointF(x0, y0), QPointF(x0, y0 + 6),
                                  QPointF(x0 + bar, y0 + 6), QPointF(x0 + bar, y0)]))
        p.end()

    @staticmethod
    def _legend_fonts() -> tuple[QFont, QFont]:
        f = QFont()
        f.setPointSize(9)
        bold = QFont(f)
        bold.setBold(True)
        return f, bold

    def _legend_rect(self) -> QRectF | None:
        """The legend's panel, bottom left, or None without one."""
        if not self.legend or self.message:
            return None
        fm = QFontMetricsF(self._legend_fonts()[0])
        row_h = int(fm.height()) + 4
        w = max([fm.horizontalAdvance(label) for _c, label in self.legend]
                + [fm.horizontalAdvance(self.legend_title) + 12]) + 44
        h = row_h * (len(self.legend) + (1 if self.legend_title else 0)) + 14
        return QRectF(12, self.height() - h - 12, int(w), h)

    def _paint_legend(self) -> None:
        """The colour mode's legend, bottom-left: swatches with labels on a
        panel, so the colours never stand alone."""
        box = self._legend_rect()
        if box is None:
            return
        p = QPainter(self.paint_device())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        f, bold = self._legend_fonts()
        p.setFont(f)
        fm = p.fontMetrics()
        row_h = fm.height() + 4
        x0, y0 = int(box.left()), int(box.top())
        p.setPen(QColor(120, 120, 120))
        p.setBrush(QColor(24, 24, 24, 225))
        p.drawRoundedRect(box, 5, 5)
        y = y0 + 8
        if self.legend_title:
            p.setFont(bold)
            p.setPen(QColor("#f0f0f0"))
            p.drawText(x0 + 10, y + fm.ascent(), self.legend_title)
            p.setFont(f)
            y += row_h
        for colour, label in self.legend:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(colour))
            p.drawRoundedRect(x0 + 10, y + 3, 20, row_h - 8, 2, 2)
            p.setPen(QColor("#e6e6e6"))
            p.drawText(x0 + 38, y + fm.ascent() + 1, label)
            y += row_h
        p.end()

    def key_rows(self) -> list[bk.KeyRow]:
        """The key's rows: only what is on the board now."""
        if self.message:
            return []
        roles = {m.role for m in self.markers}
        rows = [bk.KeyRow(key, label, "triangle", colour)
                for key, label, colour in ((bk.DRIVER, "Driver", DRIVER_COLOUR),
                                           (bk.RECEIVER, "Receiver", RECEIVER_COLOUR))
                if key in roles]
        rows += self.tag_rows
        if self.show_scan and len(self.overlay_lines):
            rows.append(bk.KeyRow(bk.COUPLED, "Coupled stretch", "line",
                                  QColor.fromRgbF(*self.overlay_rgba[:3]).name()))
        if self.show_scan and self.violations:
            rows.append(bk.KeyRow(bk.RETURN_PATH, "Board check finding", "ring",
                                  QColor.fromRgbF(*VIOLATION_RGBA[:3]).name()))
        return rows

    def key_width(self) -> float:
        """Room the key takes at the right of the view, px."""
        w, _h = bk.key_size(self.key_rows())
        return w + 8.0 if w else 0.0

    def _key_row_at(self, pos: QPointF) -> str | None:
        return next((r.key for box, r in bk.key_rects(self.key_rows(), self.width(), self.key_top)
                     if box.contains(pos)), None)

    def _paint_key(self) -> None:
        rows = self.key_rows()
        if not rows:
            return
        p = QPainter(self.paint_device())
        bk.paint_key(p, rows, self.hidden_keys, self.width(), self.key_top)
        p.end()

    @property
    def box_dragging(self) -> bool:
        return self._box_to is not None

    def _paint_box(self) -> None:
        """The selection box being dragged, as FYPA's edit mode draws it."""
        if self._press is None or self._box_to is None:
            return
        p = QPainter(self.paint_device())
        p.setBrush(QColor(255, 255, 0, 28))
        pen = QPen(QColor("#ffff00"), 1.0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.drawRect(QRectF(self._press, self._box_to).normalized())
        p.end()

    def _paint_message(self) -> None:
        if not self.message:
            return
        p = QPainter(self.paint_device())
        p.setPen(QColor(current_theme()["fg"]))
        f = QFont()
        f.setPointSize(11)
        p.setFont(f)
        p.drawText(self.rect().adjusted(16, 16, -16, -16),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        p.end()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        # Without OpenGL there is no frame: say why here instead.
        if self._drawable:
            return
        p = QPainter(self)
        t = current_theme()
        p.fillRect(self.rect(), QColor(t["bg"]))
        text = (self.gl_error or self.message
                or ("" if self._gl_ok else "OpenGL 3.3 is not available"))
        if text:
            p.setPen(QColor(t["fg"]))
            f = QFont()
            f.setPointSize(11)
            p.setFont(f)
            p.drawText(self.rect().adjusted(16, 16, -16, -16),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
        p.end()

    # --- mouse -------------------------------------------------------------------

    def _grab_board(self, pos: QPointF) -> np.ndarray:
        """3D: the board point under *pos*, with the camera target moved to
        its depth (which does not change the picture)."""
        pivot = self.pick_point_3d(pos.x(), pos.y())
        self.rebase_target_to(pivot)
        return pivot

    def _zoom_2d_about(self, px: float, py: float, wx: float, wy: float, mpp: float) -> None:
        """Set the 2D scale with world ``(wx, wy)`` at pixel ``(px, py)``."""
        self.mpp = max(min(mpp, 1e6), 1e-9)
        self.cx = wx - (px - self.width() * 0.5) * self.mpp * self._x_direction
        self.cy = wy + (py - self.height() * 0.5) * self.mpp

    def mousePressEvent(self, ev) -> None:
        self.stop_animation()
        row = self._key_row_at(ev.position()) if ev.button() == Qt.MouseButton.LeftButton else None
        if row is not None:
            # Its release is not a click on the board under the key.
            self._key_press = True
            self.hidden_keys ^= {row}
            self.keyClicked.emit(row)
            self.update()
            ev.accept()
            return
        if ev.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._press = QPointF(ev.position())
            self._press_button = ev.button()
            self._box_to = None
            if self.mode == "3d" and ev.button() == Qt.MouseButton.RightButton:
                self._pivot = self._grab_board(ev.position())
            self._press_shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._press_ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self._press_view = (self.cx, self.cy, self.cam_target.copy(),
                                self.cam_yaw, self.cam_pitch)
            self._dragging = False
        elif ev.button() == Qt.MouseButton.MiddleButton:
            pos = ev.position()
            self._mid_press = QPointF(pos)
            self._mid_world = self.screen_to_world(pos.x(), pos.y())
            if self.mode == "3d":
                self._mid_pivot = self._grab_board(pos)
                self._mid_target = self.cam_target.copy()
            self._mid_mpp = self.mpp
            self._mid_dist = self.cam_dist
        ev.accept()

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position()
        self._last_hover_pixel = (pos.x(), pos.y())
        self.hovered.emit(*self.screen_to_world(pos.x(), pos.y()))
        # A release can go to another window (a dialog that opened mid-drag):
        # the drag ends when its button is no longer down.
        if self._press is not None and not ev.buttons() & self._press_button:
            self._press = None
            self._dragging = False
            if self._box_to is not None:
                self._box_to = None
                self.update()
        if self._mid_press is not None and not ev.buttons() & Qt.MouseButton.MiddleButton:
            self._mid_press = None
        if self._press is not None:
            dx, dy = pos.x() - self._press.x(), pos.y() - self._press.y()
            if self._dragging or math.hypot(dx, dy) > CLICK_SLOP_PX:
                self._dragging = True
                if self._press_button == Qt.MouseButton.LeftButton:
                    # Never moves the view: a box in 2D, nothing in 3D (as FYPA).
                    if self.mode == "2d":
                        self._box_to = QPointF(pos)
                        self.update()
                    return
                cx0, cy0, target0, yaw0, pitch0 = self._press_view
                if self.mode == "2d":
                    self.cx = cx0 - dx * self.mpp * self._x_direction
                    self.cy = cy0 + dy * self.mpp
                elif self._press_shift:
                    pitch = max(-90.0, min(90.0, pitch0 + dy / ROTATE_PIXELS_PER_DEG))
                    self.orbit_about(self._pivot, target0, yaw0, pitch0,
                                     yaw0 - dx / ROTATE_PIXELS_PER_DEG, pitch)
                else:
                    right, up, _ = self._cam_basis()
                    k = self._mm_per_px()
                    self.cam_target = target0 - dx * k * right + dy * k * up
                self.view_changed()
        elif self._mid_press is not None:
            dy = pos.y() - self._mid_press.y()
            factor = 2.0 ** (dy / MIDDLE_ZOOM_PIXELS_PER_DOUBLING)
            if self.mode == "2d":
                self._zoom_2d_about(self._mid_press.x(), self._mid_press.y(), *self._mid_world,
                                    self._mid_mpp * factor)
            else:
                self.zoom_3d_about(self._mid_pivot, self._mid_target, self._mid_dist, factor)
            self.view_changed()

    def mouseReleaseEvent(self, ev) -> None:
        if self._key_press and ev.button() == Qt.MouseButton.LeftButton:
            self._key_press = False
            ev.accept()
            return
        if (self._press is not None and not self._dragging
                and ev.button() == Qt.MouseButton.LeftButton):
            pos = ev.position()
            # Read by the click's receiver: Ctrl adds to the selection.
            self.click_ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.click_shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.clicked.emit(*self.screen_to_world(pos.x(), pos.y()))
            self.click_ctrl = self.click_shift = False
        if (self._press is not None and self._box_to is not None
                and ev.button() == Qt.MouseButton.LeftButton):
            a, b = self._press, self._box_to
            self._box_to = None
            self.update()
            # The direction is the one on screen: from below, board x runs the
            # other way.
            self.boxSelected.emit(*self.screen_to_world(a.x(), a.y()),
                                  *self.screen_to_world(b.x(), b.y()),
                                  b.x() < a.x(), self._press_shift, self._press_ctrl)
        if ev.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            context = (ev.button() == Qt.MouseButton.RightButton
                       and self._press is not None and not self._dragging)
            self._press = None
            self._dragging = False
            if context:
                pos = ev.position()
                self.contextRequested.emit(*self.screen_to_world(pos.x(), pos.y()),
                                           ev.globalPosition().toPoint())
        elif ev.button() == Qt.MouseButton.MiddleButton:
            self._mid_press = None
        ev.accept()

    def wheelEvent(self, ev) -> None:
        delta = ev.angleDelta().y()
        if delta == 0:
            return
        factor = pow(1.0 / WHEEL_ZOOM_STEP, delta / 120.0)
        self.stop_animation()
        pos = ev.position()
        if self.mode == "3d":
            pivot = self._grab_board(pos)
            self.zoom_3d_about(pivot, self.cam_target, self.cam_dist, factor)
        else:
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            self._zoom_2d_about(pos.x(), pos.y(), wx, wy, self.mpp * factor)
        self.view_changed()
        ev.accept()


def band_tris(pts: list[tuple[float, float]], width: float) -> np.ndarray:
    """Triangles filling the open polyline *pts*, *width* wide with round
    ends and joints."""
    out: list[list[float]] = []
    ang = np.linspace(0, 2 * math.pi, 20, endpoint=False)
    for i, (x, y) in enumerate(pts):
        if i + 1 < len(pts):
            out += _outline_tris([pts[i], pts[i + 1]], width)[:6]
        rim = [[x + width / 2 * math.cos(t), y + width / 2 * math.sin(t)] for t in ang]
        for a, b in zip(rim, rim[1:] + rim[:1], strict=True):
            out += [[x, y], a, b]
    return np.asarray(out, np.float32).reshape(-1, 2)


def _outline_tris(pts: list[tuple[float, float]], width: float) -> list[list[float]]:
    """Triangles drawing the closed polyline *pts* as a band *width* wide."""
    out: list[list[float]] = []
    n = len(pts)
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        ln = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / ln * width / 2, dx / ln * width / 2
        a, b = [x0 + nx, y0 + ny], [x1 + nx, y1 + ny]
        c, d = [x1 - nx, y1 - ny], [x0 - nx, y0 - ny]
        out += [a, b, c, a, c, d]
    return out
