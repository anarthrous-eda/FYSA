"""The board canvas: copper per layer in OpenGL, in 2D or 3D, with net
highlights and pin markers.

Interactions follow FYPA's canvas (:mod:`fypa.gl_mesh_viewer`):

* **2D:** left or right drag pans; a left click (no drag) picks; the wheel
  zooms 1.2x per click about the cursor; middle drag zooms about the press
  point (drag up = in). The view is a fixed mm-per-pixel scale, Y up.
* **3D:** right drag (or left drag) pans the camera target; Shift + right
  drag rotates (yaw and pitch, pitch clamped to +-89 degrees); the wheel and
  middle drag dolly. The default camera looks straight down. A click picks
  on the active layer's plane (the cursor ray is intersected with it).

Drawing: an OpenGL 3.3 core context with 4x MSAA (as FYPA requests it), one
shader with an MVP matrix for both modes. Each layer's copper is one vertex
buffer (:class:`fysa.viewer.copper.LayerMesh`) drawn at the layer's height
(:attr:`BoardCanvas.layer_z`; 3D only). In 2D the visible layers are drawn
bottom to top with the active layer last, then the highlighted nets on top.
In 3D each layer is drawn back to front with its own highlights, so
transparency reads correctly from any side. Driver / receiver markers are
right-pointing triangles of a fixed size on screen: purple filled for a
driver, yellow hollow for a receiver, so the two differ by more than colour.
"""
from __future__ import annotations

import ctypes
import logging
import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from fysa.viewer.copper import BoardCopper
from fysa.viewer.navlib_adapter import NavlibMixin

log = logging.getLogger(__name__)

DRIVER_COLOUR = "#8f0da4"     # FYSA purple: transmitter / driver
RECEIVER_COLOUR = "#f0f921"   # FYSA yellow: receiver
MARKER_PX = 18.0
_CLICK_SLOP_PX = 4.0
_MIDDLE_ZOOM_PIXELS_PER_DOUBLING = 150.0   # as FYPA
_ROTATE_PIXELS_PER_DEG = 4.0
CAM_DEFAULT_YAW_DEG = 0.0                  # as FYPA: looking straight down
CAM_DEFAULT_PITCH_DEG = 89.0
CAM_FOV_DEG = 35.0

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


def install_default_surface_format() -> None:
    """Request an OpenGL 3.3 core context with 4x MSAA before the first
    QOpenGLWidget is made (as FYPA's ``_install_default_surface_format``)."""
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setStencilBufferSize(0)
    fmt.setSamples(4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)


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


class BoardCanvas(NavlibMixin, QOpenGLWidget):
    """Copper layers, net highlights and pin markers."""

    #: World position of a left click (not a drag).
    clicked = Signal(float, float)
    #: True while :attr:`clicked` is emitted for a Ctrl+click.
    click_ctrl = False
    #: World position under the cursor.
    hovered = Signal(float, float)
    #: The view mode changed ("2d" / "3d").
    modeChanged = Signal(str)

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
        self._gl_ok = False
        self.gl_error: str | None = None
        # Drawing state set by the window.
        self.layer_order: list[int] = []          # bottom to top
        self.layer_colours: dict[int, str] = {}
        self.layer_z: dict[int, float] = {}       # 3D height of each layer, mm
        self.visible_layers: set[int] = set()
        self.active_layer: int | None = None
        self.highlights: list[tuple[frozenset[str], str]] = []   # (nets, colour)
        #: Layers drawn faint (plane layers: a full sheet would hide the rest).
        self.faint_layers: set[int] = set()
        #: Per-layer opacity from the Physical layers transparency buttons
        #: (1 = as drawn, 0 = invisible), and wire (False) / solid (True).
        self.layer_opacity: dict[int, float] = {}
        self.layer_solid: dict[int, bool] = {}
        self.feature_draws: list[FeatureDraw] = []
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
        #: Legend of the colour mode, drawn in the corner: a title and
        #: ``(colour, label)`` rows. Empty: no legend.
        self.legend_title = ""
        self.legend: list[tuple[str, str]] = []
        self.text_draws: list[TextDraw] = []
        self.dim_others = False
        self.markers: list[Marker] = []
        self.background = "#101010"
        self.message = ""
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
        self._press_view: tuple = ()
        self._dragging = False
        self._mid_press: QPointF | None = None
        self._mid_world = (0.0, 0.0)
        self._mid_mpp = 0.1
        self._mid_dist = 100.0

    # --- data ------------------------------------------------------------------

    def set_features(self, features) -> None:
        """Board features (:class:`fysa.viewer.features.BoardFeatures`)."""
        self._features = features
        self._pending_upload = True
        self.update()

    def set_copper(self, copper: BoardCopper | None, outline: list[tuple[float, float]]) -> None:
        self._copper = copper
        self._outline = (np.asarray(outline, dtype=np.float32).reshape(-1, 2)
                         if outline else np.zeros((0, 2), np.float32))
        self._pending_upload = True
        self.update()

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
        if self.mode == "3d":
            self._frame_3d_from_2d()
        self.update()

    # --- modes ---------------------------------------------------------------------

    def _z_mid(self) -> float:
        zs = [self.layer_z.get(lid, 0.0) for lid in self.layer_order]
        return (min(zs) + max(zs)) / 2 if zs else 0.0

    def _frame_3d_from_2d(self) -> None:
        """Point the 3D camera at what the 2D view shows."""
        half_h = max(self.height(), 1) * self.mpp / 2
        self.cam_target = np.array([self.cx, self.cy, self._z_mid()])
        self.cam_dist = max(half_h / math.tan(math.radians(CAM_FOV_DEG) / 2), 1e-3)

    def set_view_mode(self, mode: str) -> None:
        if mode == self.mode or mode not in ("2d", "3d"):
            return
        if mode == "3d":
            self._frame_3d_from_2d()
        else:
            # Keep the framing: the 3D target becomes the 2D centre.
            self.cx, self.cy = float(self.cam_target[0]), float(self.cam_target[1])
            half_h = self.cam_dist * math.tan(math.radians(CAM_FOV_DEG) / 2)
            self.mpp = max(2 * half_h / max(self.height(), 1), 1e-9)
        self.mode = mode
        self.modeChanged.emit(mode)
        self.update()

    def reset_3d_view(self) -> None:
        self.cam_yaw, self.cam_pitch = CAM_DEFAULT_YAW_DEG, CAM_DEFAULT_PITCH_DEG
        b = self._bounds()
        if b is not None:
            x0, y0, x1, y1 = b
            self.cam_target = np.array([(x0 + x1) / 2, (y0 + y1) / 2, self._z_mid()])
            half = max(x1 - x0, y1 - y0) / 2 * 1.1
            self.cam_dist = half / math.tan(math.radians(CAM_FOV_DEG) / 2)
        self.update()

    # --- camera / matrices -----------------------------------------------------------

    def _cam_basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        y, p = math.radians(self.cam_yaw), math.radians(self.cam_pitch)
        right = np.array([math.cos(y), math.sin(y), 0.0])
        up = np.array([-math.sin(p) * math.sin(y), math.sin(p) * math.cos(y), math.cos(p)])
        back = np.cross(right, up)
        return right, up, back

    def mvp(self) -> np.ndarray:
        w, h = max(self.width(), 1), max(self.height(), 1)
        if self.mode == "2d":
            sx, sy = 2.0 / (w * self.mpp), 2.0 / (h * self.mpp)
            m = np.zeros((4, 4))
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
        near = max(self.cam_dist * 0.01, 1e-3)
        far = self.cam_dist * 4 + span * 4
        return perspective(CAM_FOV_DEG, w / h, near, far) @ look_at(eye, self.cam_target, up)

    def _mm_per_px(self) -> float:
        if self.mode == "2d":
            return self.mpp
        return 2 * self.cam_dist * math.tan(math.radians(CAM_FOV_DEG) / 2) / max(self.height(), 1)

    # --- coordinates -------------------------------------------------------------

    def screen_to_world(self, px: float, py: float) -> tuple[float, float]:
        """World (x, y) under a screen point: on the board plane in 2D, on
        the active layer's plane in 3D."""
        if self.mode == "2d":
            return (self.cx + (px - self.width() * 0.5) * self.mpp,
                    self.cy - (py - self.height() * 0.5) * self.mpp)
        w, h = max(self.width(), 1), max(self.height(), 1)
        nx, ny = 2.0 * px / w - 1.0, 1.0 - 2.0 * py / h
        inv = np.linalg.inv(self.mvp())
        a = inv @ np.array([nx, ny, -1.0, 1.0])
        b = inv @ np.array([nx, ny, 1.0, 1.0])
        a, b = a[:3] / a[3], b[:3] / b[3]
        zp = self.layer_z.get(self.active_layer, 0.0) if self.active_layer is not None else 0.0
        dz = b[2] - a[2]
        t = (zp - a[2]) / dz if abs(dz) > 1e-12 else 0.0
        hit = a + t * (b - a)
        return float(hit[0]), float(hit[1])

    def world_to_screen(self, x: float, y: float) -> tuple[float, float]:
        if self.mode == "2d":
            return (self.width() * 0.5 + (x - self.cx) / self.mpp,
                    self.height() * 0.5 - (y - self.cy) / self.mpp)
        z = self.layer_z.get(self.active_layer, 0.0) if self.active_layer is not None else 0.0
        c = self.mvp() @ np.array([x, y, z, 1.0])
        c = c[:3] / c[3]
        return ((c[0] + 1) / 2 * self.width(), (1 - c[1]) / 2 * self.height())

    # --- GL ----------------------------------------------------------------------

    def initializeGL(self) -> None:
        try:
            from OpenGL import GL
            self._prog = self._link(GL)
            for u in ("mvp", "z", "color"):
                self._uni[u] = GL.glGetUniformLocation(self._prog, u)
            self._dyn = self._make_buffer(GL, np.zeros((0, 2), np.float32), dynamic=True)
            self._gl_ok = True
        except Exception as e:  # noqa: BLE001 - no GL: show a message, keep running
            self.gl_error = f"OpenGL 3.3 is not available ({e})"
            log.warning("Board canvas: %s", self.gl_error)

    @staticmethod
    def _link(GL) -> int:
        def compile_(src: str, kind) -> int:
            sh = GL.glCreateShader(kind)
            GL.glShaderSource(sh, src)
            GL.glCompileShader(sh)
            if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
                raise RuntimeError(GL.glGetShaderInfoLog(sh).decode(errors="replace"))
            return sh
        prog = GL.glCreateProgram()
        GL.glAttachShader(prog, compile_(_VERT, GL.GL_VERTEX_SHADER))
        GL.glAttachShader(prog, compile_(_FRAG, GL.GL_FRAGMENT_SHADER))
        GL.glLinkProgram(prog)
        if not GL.glGetProgramiv(prog, GL.GL_LINK_STATUS):
            raise RuntimeError(GL.glGetProgramInfoLog(prog).decode(errors="replace"))
        return prog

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
        if not self._gl_ok:
            return
        from OpenGL import GL
        try:
            self._paint(GL)
            GL.glBindVertexArray(0)
            GL.glUseProgram(0)
            # Text over the GL frame, painted into the same framebuffer (so a
            # grab of the canvas includes it).
            self._paint_texts()
            self._paint_legend()
            self._paint_message()
        except Exception as e:  # noqa: BLE001 - a draw error must not kill the app
            self.gl_error = f"Drawing failed ({e})"
            self._gl_ok = False
            log.exception("Board canvas draw failed")

    def layer_alpha(self, lid: int) -> float:
        """Opacity of a layer's base copper: the active layer strongest,
        plane layers faint, everything halved while nets are highlighted."""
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
            if self.active_layer in order:
                order.remove(self.active_layer)
                order.append(self.active_layer)
            return order
        # 3D: back to front along the view direction.
        _, _, back = self._cam_basis()
        return sorted(order, key=lambda lid: self.layer_z.get(lid, 0.0) * back[2])

    def _draw_layer(self, GL, lid: int, base: bool, highlights: bool) -> None:
        gpu = self._gpu.get(lid)
        copper = self._copper
        if gpu is None or gpu.n == 0 or copper is None:
            return
        GL.glUniform1f(self._uni["z"], self.layer_z.get(lid, 0.0) if self.mode == "3d"
                       else 0.0)
        GL.glBindVertexArray(gpu.vao)
        if base:
            colour = _rgba(self.layer_colours.get(lid, "#c0c0c0"), self.layer_alpha(lid))
            if self.layer_solid.get(lid, True):
                GL.glUniform4f(self._uni["color"], *colour)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, gpu.n)
            else:
                # Wire style: the copper outlines, a little stronger so the
                # thin lines read.
                edges = self._gpu_edges.get(lid)
                if edges is not None and edges.n:
                    GL.glUniform4f(self._uni["color"], colour[0], colour[1], colour[2],
                                   min(1.0, colour[3] * 1.8))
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

    def _paint(self, GL) -> None:
        if self._pending_upload:
            self._upload(GL)
        r, g, b, _ = _rgba(self.background)
        GL.glClearColor(r, g, b, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_BLEND)
        # Blend colour as usual but keep the framebuffer opaque: Qt composites
        # a QOpenGLWidget as premultiplied alpha, so destination alpha below 1
        # would let the window show through and shift every colour.
        GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA,
                               GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glUseProgram(self._prog)
        GL.glUniformMatrix4fv(self._uni["mvp"], 1, GL.GL_TRUE,
                              np.ascontiguousarray(self.mvp(), dtype=np.float32))
        order = self._draw_order()
        if self.mode == "2d":
            for lid in order:
                self._draw_layer(GL, lid, base=True, highlights=False)
            for lid in order:
                self._draw_layer(GL, lid, base=False, highlights=True)
        else:
            for lid in order:
                self._draw_layer(GL, lid, base=True, highlights=True)
        self._draw_features(GL)
        if self._outline_gpu is not None and self._features is None:
            GL.glBindVertexArray(self._outline_gpu.vao)
            GL.glUniform4f(self._uni["color"], 0.85, 0.85, 0.85, 0.9)
            zs = ([self.layer_z.get(lid, 0.0) for lid in self.layer_order]
                  if self.mode == "3d" else [0.0])
            for z in {min(zs, default=0.0), max(zs, default=0.0)}:
                GL.glUniform1f(self._uni["z"], z)
                GL.glDrawArrays(GL.GL_LINE_LOOP, 0, self._outline_gpu.n)
        self._draw_overlay(GL)
        self._draw_markers(GL)
        GL.glBindVertexArray(0)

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

    def _draw_features(self, GL) -> None:
        if self._features is None:
            return
        for d in self.feature_draws:
            bufs = self._feat_gpu.get(d.key)
            m = self._features.meshes.get(d.key)
            if bufs is None or m is None:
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
                GL.glUniform1f(self._uni["z"], z)
                for f, n in ranges:
                    GL.glDrawArrays(prim, f, n)

    def _paint_texts(self) -> None:
        """Designators and silkscreen strings, drawn as text (2D only)."""
        if self.mode != "2d" or not self.text_draws or self.message:
            return
        p = QPainter(self)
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
        pts = self.overlay_lines
        for i in range(0, len(pts) - 1, 2):
            bands += _outline_tris([tuple(pts[i]), tuple(pts[i + 1])], 4.0 * k)[:6]
        rings: list[list[float]] = []
        for x, y in self.violations:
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
        for point in (self.probe_point, self.find_point):
            if point is None:
                continue
            x, y = point
            ring = [(x + 11 * k * math.cos(t), y + 11 * k * math.sin(t)) for t in ang]
            tris += _outline_tris(ring, 3.0 * k)
            dot = [(x + 3 * k * math.cos(t), y + 3 * k * math.sin(t)) for t in ang]
            for a, b in zip(dot, dot[1:] + dot[:1], strict=True):
                tris += [[x, y], list(a), list(b)]
        return np.asarray(tris, np.float32).reshape(-1, 2)

    def _draw_overlay(self, GL) -> None:
        if self._dyn is None or (not len(self.overlay_lines) and not self.violations
                                 and self.probe_point is None and self.find_point is None):
            return
        bands, rings = self._overlay_tris()
        probe = self._probe_tris()
        top = max((self.layer_z.get(lid, 0.0) for lid in self.layer_order), default=0.0)
        GL.glUniform1f(self._uni["z"], top + 0.01 if self.mode == "3d" else 0.0)
        GL.glBindVertexArray(self._dyn.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._dyn.vbo)
        for v, rgba in ((bands, self.overlay_rgba), (rings, (0.95, 0.12, 0.12, 1.0)),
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
            # Tip on the pin, body to the left: the signal leaves to the right.
            a = (m.x - s, m.y + s * 0.5)
            b = (m.x - s, m.y - s * 0.5)
            c = (m.x, m.y)
            if m.role == "driver":
                out["driver"] += [list(a), list(b), list(c)]
            else:
                # Hollow: a thick outline.
                out["receiver"] += _outline_tris([a, b, c], s * 0.18)
            out["edge"] += _outline_tris([a, b, c], s * 0.07)
        return {k: np.asarray(v, np.float32).reshape(-1, 2) for k, v in out.items()}

    def _draw_markers(self, GL) -> None:
        if not self.markers or self._dyn is None:
            return
        tris = self._marker_triangles()
        top = max((self.layer_z.get(lid, 0.0) for lid in self.layer_order), default=0.0)
        GL.glUniform1f(self._uni["z"], top if self.mode == "3d" else 0.0)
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

    def _paint_legend(self) -> None:
        """The colour mode's legend, bottom-left: swatches with labels on a
        panel, so the colours never stand alone."""
        if not self.legend or self.message:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        f = QFont()
        f.setPointSize(9)
        p.setFont(f)
        fm = p.fontMetrics()
        row_h = fm.height() + 4
        bold = QFont(f)
        bold.setBold(True)
        w = max([fm.horizontalAdvance(label) for _c, label in self.legend]
                + [fm.horizontalAdvance(self.legend_title) + 12]) + 44
        h = row_h * (len(self.legend) + (1 if self.legend_title else 0)) + 14
        x0, y0 = 12, self.height() - h - 12
        p.setPen(QColor(120, 120, 120))
        p.setBrush(QColor(24, 24, 24, 225))
        p.drawRoundedRect(x0, y0, w, h, 5, 5)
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

    def _paint_message(self) -> None:
        if not self.message:
            return
        p = QPainter(self)
        p.setPen(QColor("#e6e6e6"))
        f = QFont()
        f.setPointSize(11)
        p.setFont(f)
        p.drawText(self.rect().adjusted(16, 16, -16, -16),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        p.end()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        # Without GL, paintGL draws nothing: say why here instead.
        text = None if self._gl_ok else (self.gl_error or self.message)
        if text:
            p = QPainter(self)
            p.setPen(QColor("#e6e6e6"))
            f = QFont()
            f.setPointSize(11)
            p.setFont(f)
            p.drawText(self.rect().adjusted(16, 16, -16, -16),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
            p.end()

    # --- mouse -------------------------------------------------------------------

    def mousePressEvent(self, ev) -> None:
        if ev.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._press = QPointF(ev.position())
            self._press_button = ev.button()
            self._press_shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._press_view = (self.cx, self.cy, self.cam_target.copy(),
                                self.cam_yaw, self.cam_pitch)
            self._dragging = False
        elif ev.button() == Qt.MouseButton.MiddleButton:
            pos = ev.position()
            self._mid_press = QPointF(pos)
            self._mid_world = self.screen_to_world(pos.x(), pos.y())
            self._mid_mpp = self.mpp
            self._mid_dist = self.cam_dist
        ev.accept()

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position()
        self._last_hover_pixel = (pos.x(), pos.y())
        self.hovered.emit(*self.screen_to_world(pos.x(), pos.y()))
        if self._press is not None:
            dx, dy = pos.x() - self._press.x(), pos.y() - self._press.y()
            if self._dragging or math.hypot(dx, dy) > _CLICK_SLOP_PX:
                self._dragging = True
                cx0, cy0, target0, yaw0, pitch0 = self._press_view
                if self.mode == "2d":
                    self.cx = cx0 - dx * self.mpp
                    self.cy = cy0 + dy * self.mpp
                elif self._press_shift:
                    self.cam_yaw = yaw0 - dx / _ROTATE_PIXELS_PER_DEG
                    self.cam_pitch = max(-89.0, min(89.0, pitch0 + dy / _ROTATE_PIXELS_PER_DEG))
                else:
                    right, up, _ = self._cam_basis()
                    k = self._mm_per_px()
                    self.cam_target = target0 - dx * k * right + dy * k * up
                self.update()
        elif self._mid_press is not None:
            dy = pos.y() - self._mid_press.y()
            factor = 2.0 ** (dy / _MIDDLE_ZOOM_PIXELS_PER_DOUBLING)
            if self.mode == "2d":
                self.mpp = max(min(self._mid_mpp * factor, 1e6), 1e-9)
                wx, wy = self._mid_world
                self.cx = wx - (self._mid_press.x() - self.width() * 0.5) * self.mpp
                self.cy = wy + (self._mid_press.y() - self.height() * 0.5) * self.mpp
            else:
                self.cam_dist = max(min(self._mid_dist * factor, 1e7), 1e-3)
            self.update()

    def mouseReleaseEvent(self, ev) -> None:
        if (self._press is not None and not self._dragging
                and ev.button() == Qt.MouseButton.LeftButton):
            pos = ev.position()
            # Read by the click's receiver: Ctrl adds to the selection.
            self.click_ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.clicked.emit(*self.screen_to_world(pos.x(), pos.y()))
            self.click_ctrl = False
        if ev.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._press = None
            self._dragging = False
        elif ev.button() == Qt.MouseButton.MiddleButton:
            self._mid_press = None
        ev.accept()

    def wheelEvent(self, ev) -> None:
        delta = ev.angleDelta().y()
        if delta == 0:
            return
        factor = pow(1.0 / 1.2, delta / 120.0)
        if self.mode == "3d":
            self.cam_dist = max(min(self.cam_dist * factor, 1e7), 1e-3)
            self.update()
            ev.accept()
            return
        pos = ev.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        self.mpp = max(min(self.mpp * factor, 1e6), 1e-9)
        self.cx = wx - (pos.x() - self.width() * 0.5) * self.mpp
        self.cy = wy + (pos.y() - self.height() * 0.5) * self.mpp
        self.update()
        ev.accept()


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
