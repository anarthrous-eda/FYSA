"""SpaceMouse support for FYSA's board canvas.

FYPA's SpaceMouse code (copied as
:mod:`fysa.viewer.fypa_copies.spacemouse_nav` and ``navlib_camera``) drives
its GL viewer through a small interface: the camera fields under FYPA's
names and the ``navlib_*`` / ``apply_*`` methods. :class:`NavlibMixin` gives
:class:`fysa.viewer.canvas.BoardCanvas` that same interface, mapped onto the
canvas's own camera (``cx`` / ``cy`` / ``mpp`` in 2D, ``cam_*`` in 3D; the
yaw / pitch convention is FYPA's), so the copied code runs unchanged.

Windows and macOS need 3DxWare and the optional ``pynavlib`` package
(``uv sync --extra spacemouse``); Linux uses ``spacenavd``. Without either,
the controller logs that the SpaceMouse is unavailable and does nothing.

Implementations follow FYPA's ``GLMeshViewer`` methods of the same names.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

_SPACEMOUSE_PAN_SPEED_2D = 800.0
_SPACEMOUSE_ZOOM_SPEED = 1.8
_SPACEMOUSE_ORBIT_SPEED = 120.0
_SPACEMOUSE_DEADZONE = 0.05


class NavlibMixin:
    """Mixed into :class:`~fysa.viewer.canvas.BoardCanvas`."""

    # Provided by the canvas.
    cx: float
    cy: float
    mpp: float
    mode: str
    cam_target: np.ndarray
    cam_yaw: float
    cam_pitch: float
    cam_dist: float
    layer_z: dict[int, float]
    layer_order: list[int]
    from_bottom: bool
    _x_direction: int
    _legend_right_inset = 0
    _last_hover_pixel: tuple[float, float] = (0.0, 0.0)

    # --- FYPA field names -----------------------------------------------------------

    def view_mode(self) -> str:
        return self.mode

    @property
    def _view_center_x(self) -> float:
        return self.cx

    @property
    def _view_center_y(self) -> float:
        return self.cy

    @property
    def _mm_per_pixel(self) -> float:
        return self.mpp

    @property
    def _cam_target(self) -> tuple[float, float, float]:
        t = self.cam_target
        return float(t[0]), float(t[1]), float(t[2])

    @property
    def _cam_yaw_deg(self) -> float:
        return self.cam_yaw

    @property
    def _cam_pitch_deg(self) -> float:
        return self.cam_pitch

    @property
    def _cam_distance(self) -> float:
        return self.cam_dist

    @property
    def _cam_fov_deg(self) -> float:
        from fysa.viewer.canvas import CAM_FOV_DEG
        return CAM_FOV_DEG

    # --- helpers the canvas provides (declared for type checkers only: at run
    # time the mixin must not shadow QWidget's own methods) ----------------------

    if TYPE_CHECKING:
        def width(self) -> int: ...
        def height(self) -> int: ...
        def view_changed(self) -> None: ...
        def stop_animation(self) -> None: ...
        def mvp(self) -> np.ndarray: ...
        def screen_to_world(self, px: float, py: float) -> tuple[float, float]: ...
        def _bounds(self) -> tuple[float, float, float, float] | None: ...

    def _z_range(self) -> tuple[float, float]:
        zs = [self.layer_z.get(lid, 0.0) for lid in self.layer_order] or [0.0]
        return min(zs), max(zs)

    def set_view_center_scale(self, cx: float, cy: float, mpp: float) -> None:
        self.cx, self.cy, self.mpp = cx, cy, max(min(mpp, 1e6), 1e-9)
        self.view_changed()

    def screen_to_world_at_z(self, px: float, py: float, z: float) -> tuple[float, float]:
        if self.mode == "2d":
            return self.screen_to_world(px, py)
        w, h = max(self.width(), 1), max(self.height(), 1)
        nx, ny = 2.0 * px / w - 1.0, 1.0 - 2.0 * py / h
        inv = np.linalg.inv(self.mvp())
        a = inv @ np.array([nx, ny, -1.0, 1.0])
        b = inv @ np.array([nx, ny, 1.0, 1.0])
        a, b = a[:3] / a[3], b[:3] / b[3]
        dz = b[2] - a[2]
        t = (z - a[2]) / dz if abs(dz) > 1e-12 else 0.0
        hit = a + t * (b - a)
        return float(hit[0]), float(hit[1])

    @staticmethod
    def _dolly_cam_distance(dist: float, factor: float) -> float:
        return max(min(dist * factor, 1e7), 1e-3)

    # --- NavLib interface ---------------------------------------------------------------

    def navlib_camera_matrix(self) -> list[list[float]]:
        from fysa.viewer.fypa_copies.navlib_camera import camera_matrix_2d, camera_matrix_3d
        if self.mode == "3d":
            return camera_matrix_3d(self._cam_target, self.cam_yaw, self.cam_pitch,
                                    self.cam_dist)
        return camera_matrix_2d(self.cx, self.cy, self.mpp, max(1, self.width()),
                                max(1, self.height()), bottom=self.from_bottom)

    def navlib_pivot_world(self) -> tuple[float, float, float]:
        if self.mode == "3d":
            return self._cam_target
        return self.cx, self.cy, 0.0

    def apply_navlib_pivot(self, x: float, y: float, z: float) -> None:
        """3D pan is applied through :meth:`apply_navlib_3d_pose` (as FYPA)."""
        return

    def apply_navlib_3d_pose(self, pivot, matrix) -> None:
        if self.mode != "3d":
            return
        self.stop_animation()
        from fysa.viewer.fypa_copies.navlib_camera import parse_camera_matrix_3d
        if pivot is not None:
            self.cam_target = np.array([float(pivot[0]), float(pivot[1]), float(pivot[2])])
        if matrix is not None:
            yaw, pitch, dist = parse_camera_matrix_3d(matrix, self._cam_target)
            self.cam_yaw = max(-180.0, min(180.0, yaw))
            self.cam_pitch = max(-89.0, min(89.0, pitch))
            self.cam_dist = max(min(dist, 1e7), 0.01)
        self.view_changed()

    def navlib_model_extents(self) -> tuple[tuple[float, float, float],
                                            tuple[float, float, float]]:
        b = self._bounds() or (-10.0, -10.0, 10.0, 10.0)
        z0, z1 = self._z_range() if self.mode == "3d" else (0.0, 0.0)
        return (b[0], b[1], z0), (b[2], b[3], z1)

    def navlib_scene_center_radius(self) -> tuple[tuple[float, float, float], float]:
        pmin, pmax = self.navlib_model_extents()
        c = tuple((a + b) * 0.5 for a, b in zip(pmin, pmax, strict=True))
        r = max(math.dist(c, pmax), 1.0)
        return (c[0], c[1], c[2]), r

    def apply_navlib_camera_matrix(self, matrix) -> None:
        if self.mode == "3d":
            self.apply_navlib_3d_pose(None, matrix)
            return
        from fysa.viewer.fypa_copies.navlib_camera import (
            adjust_ortho_navlib_camera,
            parse_camera_center_2d,
        )
        centre, radius = self.navlib_scene_center_radius()
        cx, cy = parse_camera_center_2d(adjust_ortho_navlib_camera(matrix, centre, radius))
        self.cx, self.cy = cx, cy
        self.view_changed()

    def navlib_view_extents(self):
        from fysa.viewer.fypa_copies.navlib_camera import view_extents_2d, view_extents_3d
        if self.mode == "3d":
            return view_extents_3d(self._cam_target, self.cam_dist, self._cam_fov_deg,
                                   max(1, self.width()), max(1, self.height()))
        return view_extents_2d(self.cx, self.cy, self.mpp, max(1, self.width()),
                               max(1, self.height()))

    def apply_navlib_view_extents(self, pmin, pmax) -> None:
        if self.mode == "3d":
            return
        from fysa.viewer.fypa_copies.navlib_camera import zoom_mpp_from_view_extents_2d
        mpp = zoom_mpp_from_view_extents_2d(pmin, pmax, max(1, self.width()),
                                            max(1, self.height()))
        self.set_view_center_scale(self.cx, self.cy, mpp)

    def navlib_pointer_world(self) -> tuple[float, float, float]:
        hx, hy = self._last_hover_pixel
        if self.mode == "3d":
            z = float(self.cam_target[2])
            wx, wy = self.screen_to_world_at_z(hx, hy, z)
            return wx, wy, z
        wx, wy = self.screen_to_world(hx, hy)
        return wx, wy, 0.0

    def apply_spacemouse_motion(self, tx: float, ty: float, tz: float,
                                rx: float, ry: float, rz: float, dt: float) -> None:
        """A 6-DOF sample (Linux spnav backend), as FYPA applies it."""
        def dead(v: float) -> float:
            return 0.0 if abs(v) < _SPACEMOUSE_DEADZONE else v
        tx, ty, tz, rx, ry, rz = (dead(v) for v in (tx, ty, tz, rx, ry, rz))
        if not any((tx, ty, tz, rx, ry, rz)):
            return
        self.stop_animation()
        dt = max(dt, 1e-3)
        if self.mode == "2d":
            scale = _SPACEMOUSE_PAN_SPEED_2D * self.mpp * dt
            self.cx -= tx * scale * self._x_direction
            self.cy += ty * scale
            if tz:
                factor = math.exp(-tz * _SPACEMOUSE_ZOOM_SPEED * dt)
                hx, hy = self._last_hover_pixel
                wx, wy = self.screen_to_world(hx, hy)
                mpp = max(min(self.mpp * factor, 1e6), 1e-9)
                self.set_view_center_scale(wx - (hx - self.width() * 0.5) * mpp
                                           * self._x_direction,
                                           wy + (hy - self.height() * 0.5) * mpp, mpp)
                return
            self.view_changed()
            return
        k = 2.0 * self.cam_dist * math.tan(math.radians(self._cam_fov_deg) / 2) \
            / max(1, self.height())
        pan = k * _SPACEMOUSE_PAN_SPEED_2D * 0.15 * dt
        y, p = math.radians(self.cam_yaw), math.radians(self.cam_pitch)
        right = np.array([math.cos(y), math.sin(y), 0.0])
        up = np.array([-math.sin(p) * math.sin(y), math.sin(p) * math.cos(y), math.cos(p)])
        self.cam_target = self.cam_target + tx * pan * right - ty * pan * up
        if tz:
            self.cam_dist = self._dolly_cam_distance(
                self.cam_dist, math.exp(-tz * _SPACEMOUSE_ZOOM_SPEED * dt))
        if rx or ry:
            self.cam_yaw -= rx * _SPACEMOUSE_ORBIT_SPEED * dt
            self.cam_pitch = max(-89.0, min(89.0,
                                            self.cam_pitch + ry * _SPACEMOUSE_ORBIT_SPEED * dt))
        self.view_changed()
