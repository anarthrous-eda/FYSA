# The 3D camera and board turn follow FYTA (github.com/anarthrous-eda/FYTA)
# fyta/viewer/fypa_copies/gl_mesh_viewer.py at commit b2ab0a4, itself from FYPA,
# rewritten for FYSA's own canvas. AGPL-3.0-or-later; see NOTICE.
"""The board canvas's 3D camera: movement about the board point under the
cursor, the standard views, and looking at the board from below.

:class:`OrbitCamera` is mixed into :class:`fysa.viewer.canvas.BoardCanvas`,
which holds the camera (``cam_target``, ``cam_yaw``, ``cam_pitch``,
``cam_dist``) and the 2D view (``cx``, ``cy``, ``mpp``).

The side the board is seen from is the sign of the pitch, in 2D as well: the
2D view from below is the board turned over left to right, as Altium and
KiCad show the underside.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

CAM_DEFAULT_YAW_DEG = 0.0                  # as FYPA: looking straight down
CAM_DEFAULT_PITCH_DEG = 89.0
CAM_FOV_DEG = 35.0
#: The closest a zoom takes the camera to the board point it zooms towards, mm.
CAM_MIN_CLEARANCE_MM = 2.0
#: How the mouse moves a 3D view, for every 3D view in FYSA.
CLICK_SLOP_PX = 4.0
MIDDLE_ZOOM_PIXELS_PER_DOUBLING = 150.0   # as FYPA
ROTATE_PIXELS_PER_DEG = 4.0
WHEEL_ZOOM_STEP = 1.2
_FIT_PADDING = 1.1
_TURN_MS = 350
_HOME_MS = 500

#: (yaw, pitch) in degrees of each named view.
STANDARD_VIEWS: dict[str, tuple[float, float]] = {
    "top": (0.0, 90.0),
    "bottom": (180.0, -90.0),
    "front": (0.0, 0.0),
    "back": (180.0, 0.0),
    "left": (-90.0, 0.0),
    "right": (90.0, 0.0),
}


def camera_basis(yaw_deg: float, pitch_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The camera's right, up and back (towards the camera) unit vectors.
    Up is defined at every pitch, straight above and below included."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    right = np.array([math.cos(y), math.sin(y), 0.0])
    up = np.array([-math.sin(p) * math.sin(y), math.sin(p) * math.cos(y), math.cos(p)])
    return right, up, np.cross(right, up)


class OrbitCamera:
    """Mixed into :class:`~fysa.viewer.canvas.BoardCanvas`."""

    # Provided by the canvas.
    mode: str
    cam_target: np.ndarray
    cam_yaw: float
    cam_pitch: float
    cam_dist: float
    layer_z: dict[int, float]
    layer_order: list[int]
    faces: dict[str, tuple[int | None, float]]
    #: How 3D is drawn: see :meth:`set_projection`.
    _projection = "perspective"
    _anim: dict | None = None
    _anim_timer = None
    _anim_clock = None

    # At run time the mixin must not shadow QWidget's own methods.
    if TYPE_CHECKING:
        def width(self) -> int: ...
        def height(self) -> int: ...
        def isVisible(self) -> bool: ...
        def view_changed(self) -> None: ...
        def _bounds(self) -> tuple[float, float, float, float] | None: ...
        def _mm_per_px(self) -> float: ...

    # --- the side the board is seen from ------------------------------------------

    @property
    def from_bottom(self) -> bool:
        return self.cam_pitch < 0.0

    @property
    def _x_direction(self) -> int:
        """Which way board x runs across the 2D view: -1 seen from below."""
        return -1 if self.from_bottom else 1

    def flip_board(self) -> None:
        """Look from the other side, keeping the framing and the tilt."""
        self.stop_animation()
        if self.cam_pitch == 0.0:
            # Seen edge on there is no other side to turn to: go below.
            self.cam_yaw, self.cam_pitch = STANDARD_VIEWS["bottom"]
        else:
            self.cam_yaw += 180.0 * self._x_direction
            self.cam_pitch = -self.cam_pitch
        if self.mode == "3d":
            # Mirror the target in the middle of the stack, so the camera is
            # as far from the face it now looks at.
            z0, z1 = self._stack_z()
            x, y, z = self.cam_target
            self.cam_target = np.array([x, y, z0 + z1 - z])
        self.view_changed()

    def _stack_z(self) -> tuple[float, float]:
        """The lowest and highest layer in 3D."""
        zs = [self.layer_z.get(lid, 0.0) for lid in self.layer_order] or [0.0]
        return min(zs), max(zs)

    def near_z(self) -> float:
        """The height of the outer layer nearest the camera: where markers
        and overlays are drawn in 3D. The realistic board's own face, which
        hidden layers can lower."""
        if self.faces:
            return self.faces["bottom" if self.from_bottom else "top"][1]
        z0, z1 = self._stack_z()
        return z0 if self.from_bottom else z1

    # --- rays and picking ---------------------------------------------------------

    def _cam_basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return camera_basis(self.cam_yaw, self.cam_pitch)

    def camera_position(self) -> np.ndarray:
        return self.cam_target + self.cam_dist * self._cam_basis()[2]

    def pick_point_3d(self, px: float, py: float) -> np.ndarray:
        """The board point under a widget pixel: where the cursor's ray enters
        the box of the board's outline and layer stack. Off the board, the
        point at the camera target's depth."""
        right, up, back = self._cam_basis()
        w, h = max(self.width(), 1), max(self.height(), 1)
        tan = math.tan(math.radians(CAM_FOV_DEG) / 2)
        # Scaled so that eye + t * d is at depth t.
        across = ((2.0 * px / w - 1.0) * tan * w / h * right
                  + (1.0 - 2.0 * py / h) * tan * up)
        d, eye = -back + across, self.camera_position()
        ortho = self.is_orthographic
        if ortho:
            # Every ray runs along the view: the pixel moves where it starts.
            d, eye = -back, eye + self.cam_dist * across
        b = self._bounds()
        if b is not None:
            z0, z1 = self._stack_z()
            lo, hi = np.array([b[0], b[1], z0]), np.array([b[2], b[3], z1])
            near, far = -math.inf, math.inf
            for i in range(3):
                if abs(d[i]) < 1e-12:
                    if not lo[i] <= eye[i] <= hi[i]:
                        near = math.inf
                    continue
                t0, t1 = sorted(((lo[i] - eye[i]) / d[i], (hi[i] - eye[i]) / d[i]))
                near, far = max(near, t0), min(far, t1)
            # An orthographic view also shows what is behind its own position.
            if (ortho or near > 0.0) and near <= far and math.isfinite(near):
                return eye + near * d
        return eye + self.cam_dist * d

    # --- movement about a point ------------------------------------------------------

    def rebase_target_to(self, point: np.ndarray) -> None:
        """Move the target along the view axis to *point*'s depth, which does
        not change the picture. Pan and zoom work at the target's depth, so
        each gesture starts by putting it at the point under the cursor."""
        back = self._cam_basis()[2]
        if self.is_orthographic:
            # The distance sets the scale here, so it stays.
            self.cam_target = self.cam_target + float((point - self.cam_target) @ back) * back
            return
        eye = self.camera_position()
        depth = float((eye - point) @ back)
        if depth <= 1e-6:
            return
        self.cam_target = eye - depth * back
        self.cam_dist = depth

    def zoom_3d_about(self, pivot: np.ndarray, target: np.ndarray, dist: float,
                      factor: float) -> None:
        """Zoom by *factor* (below 1 is in) from the pose (*target*, *dist*),
        keeping *pivot* where it is on screen. The target must already be at
        the pivot's depth."""
        new = dist * factor
        if factor < 1.0 and not self.is_orthographic:
            # Stop short of the board, and never move back out while zooming in.
            new = max(new, min(dist, CAM_MIN_CLEARANCE_MM))
        new = max(min(new, 1e7), 1e-3)
        self.cam_target = pivot + (target - pivot) * new / max(dist, 1e-12)
        self.cam_dist = new

    def orbit_about(self, pivot: np.ndarray, target: np.ndarray, yaw0: float, pitch0: float,
                    yaw: float, pitch: float) -> None:
        """Turn the camera from (*yaw0*, *pitch0*) to (*yaw*, *pitch*) about
        *pivot*, which stays where it is on screen."""
        old = np.array(camera_basis(yaw0, pitch0))
        new = np.array(camera_basis(yaw, pitch))
        self.cam_target = pivot + (old @ (target - pivot)) @ new
        self.cam_yaw, self.cam_pitch = yaw, pitch

    # --- projection --------------------------------------------------------------------

    PROJECTIONS = ("perspective", "orthographic")

    @property
    def is_orthographic(self) -> bool:
        return self._projection == "orthographic"

    def projection(self) -> str:
        return self._projection

    def set_projection(self, projection: str) -> None:
        """Draw 3D in perspective, or orthographic, where sizes do not shrink
        with distance and a side view reads as a true elevation. The board
        keeps its size at the camera's target. 2D does not change."""
        if projection not in self.PROJECTIONS:
            raise ValueError(f"unknown projection: {projection!r}")
        if projection != self._projection:
            self._projection = projection
            self.view_changed()

    # --- standard views ---------------------------------------------------------------

    def view_angles(self) -> tuple[float, float]:
        return self.cam_yaw, self.cam_pitch

    def _framed_pose(self, yaw: float, pitch: float) -> tuple[np.ndarray, float] | None:
        """The target and distance that show the whole board from (*yaw*,
        *pitch*), or None with no board open."""
        b = self._bounds()
        if b is None:
            return None
        z0, z1 = self._stack_z()
        lo, hi = np.array([b[0], b[1], z0]), np.array([b[2], b[3], z1])
        half = (hi - lo) / 2
        right, up, back = (float(np.abs(v) @ half) for v in camera_basis(yaw, pitch))
        tan = math.tan(math.radians(CAM_FOV_DEG) / 2)
        aspect = max(self.width(), 1) / max(self.height(), 1)
        dist = max(right * _FIT_PADDING / (tan * aspect), up * _FIT_PADDING / tan, 1.0)
        # In perspective the near face is closer than the target, so stand off
        # by its depth.
        return (lo + hi) / 2, dist if self.is_orthographic else dist + back

    def set_view_angles(self, yaw: float, pitch: float, *, animate: bool = True,
                        duration_ms: int = _TURN_MS) -> None:
        """Look from (*yaw*, *pitch*) and frame the board. 3D only. The turn
        is animated on a visible canvas, so it is clear which way it went."""
        if self.mode != "3d":
            return
        self.stop_animation()
        pitch = max(-90.0, min(90.0, float(pitch)))
        pose = self._framed_pose(yaw, pitch)
        target, dist = pose if pose is not None else (self.cam_target, self.cam_dist)
        if not animate or pose is None or not self.isVisible():
            self.cam_yaw, self.cam_pitch = float(yaw), pitch
            self.cam_target, self.cam_dist = target, dist
            self.view_changed()
            return
        from PySide6.QtCore import QElapsedTimer, QObject, QTimer
        # The short way round.
        turn = (yaw - self.cam_yaw + 180.0) % 360.0 - 180.0
        self._anim = {"yaw": (self.cam_yaw, self.cam_yaw + turn),
                      "pitch": (self.cam_pitch, pitch),
                      "target": (self.cam_target.copy(), target),
                      "dist": (self.cam_dist, dist), "ms": duration_ms}
        if self._anim_timer is None:
            assert isinstance(self, QObject)
            self._anim_timer = QTimer(self)
            self._anim_timer.setInterval(16)
            self._anim_timer.timeout.connect(self._tick_animation)
        self._anim_clock = QElapsedTimer()
        self._anim_clock.start()
        self._anim_timer.start()

    def set_standard_view(self, name: str, *, animate: bool = True) -> None:
        self.set_view_angles(*STANDARD_VIEWS[name], animate=animate)

    def reset_3d_view(self) -> None:
        """The default view: the whole board, from straight above."""
        self.set_view_angles(CAM_DEFAULT_YAW_DEG, CAM_DEFAULT_PITCH_DEG, duration_ms=_HOME_MS)

    def stop_animation(self) -> None:
        if self._anim_timer is not None:
            self._anim_timer.stop()
        self._anim = None

    def _tick_animation(self) -> None:
        anim, clock = self._anim, self._anim_clock
        if anim is None or clock is None:
            self.stop_animation()
            return
        t = min(1.0, clock.elapsed() / anim["ms"])
        k = t * t * (3.0 - 2.0 * t)              # ease in and out
        self.cam_yaw, self.cam_pitch, self.cam_target, self.cam_dist = (
            a + (b - a) * k for a, b in (anim["yaw"], anim["pitch"], anim["target"],
                                         anim["dist"]))
        if t >= 1.0:
            self.stop_animation()
        self.view_changed()
