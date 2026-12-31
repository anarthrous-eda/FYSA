"""CPU-rendered section planes through sampled fields, including headless Qt."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QMenu, QWidget

from fysa.sim.transient_fdtd import surface_current
from fysa.transient import Transition
from fysa.viewer.orbit_camera import (
    CLICK_SLOP_PX,
    MIDDLE_ZOOM_PIXELS_PER_DOUBLING,
    ROTATE_PIXELS_PER_DEG,
    WHEEL_ZOOM_STEP,
    camera_basis,
)

COMBINED = "E + surface current"
DUAL = "Jsurf + E field"
FIELD_UNITS = {
    COMBINED: "V/m",
    DUAL: "A/m",  # The reference face. The edge sections have their own V/m scale.
    "Electric field": "V/m",
    "Magnetic field": "A/m",
    "E z": "V/m",
    "Surface current": "A/m",
    "Displacement current": "A/m²",
    "Power flow": "W/m²",
    "Plane voltage": "mV",
}
#: How long the arrows are. The names and meanings of the first three are FYTA's.
ARROW_LENGTHS = ("Uniform", "Proportional", "Square root", "Hidden")
_SPECTRUM = ["#3020ac", "#1442f5", "#0cc4ff", "#15e1be", "#82ee48", "#ffe23a", "#ff8326", "#f52221"]
_BANDS = (
    "#2018de", "#005dff", "#00baff", "#00ebcf", "#00ed49",
    "#8df624", "#deff00", "#ffe000", "#ff8400", "#fa1307",
)
_BAND_PALETTE = [QColor(k).rgb() for k in _BANDS]
_HOME = (-0.36, 0.62)
# Look from opposite the launch end, with L1 entering from the upper right.
_VIDEO_HOME = (math.radians(144), math.radians(16))
_MAG = ["#081b37", "#154576", "#008fbc", "#28dec4", "#ebed62", "#ff9549", "#fff3e3"]
_SIGN = ["#3ce9ee", "#1371c6", "#0a1d39", "#db4e57", "#ffe478"]


def _palette(stops):
    colors = np.array([QColor(k).getRgb() for k in stops])
    return np.array(
        [
            np.interp(np.linspace(0, len(stops) - 1, 256), np.arange(len(stops)), c)
            for c in colors.T
        ],
        "uint8",
    ).T.copy()


_TABLES = [_palette(c) for c in (_MAG, _SIGN, _SPECTRUM)]


def _hull(points):
    """The convex outline of *points*, closed."""
    pts = sorted({(q.x(), q.y()) for q in points})
    if len(pts) < 3:
        return QPolygonF([QPointF(*q) for q in pts])

    def half(run):
        out = []
        for q in run:
            while len(out) > 1 and (
                (out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                <= (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])
            ):
                out.pop()
            out.append(q)
        return out[:-1]

    ring = half(pts) + half(pts[::-1])
    return QPolygonF([QPointF(*q) for q in [*ring, ring[0]]])


def _even(u, v):
    return all(np.allclose(np.diff(a), a[1] - a[0]) for a in (u, v))


def _nearest(axis, level):
    """The sample nearest to a share *level* of the way along an axis."""
    return int(np.argmin(abs(axis - (axis[0] + (axis[-1] - axis[0]) * level))))


def _resample(u, v, data, across, up):
    """Interpolate samples on the lines *v* and *u* to evenly spaced points."""
    from scipy.interpolate import RegularGridInterpolator

    uu, vv = np.linspace(u[0], u[-1], across), np.linspace(v[0], v[-1], up)
    rows, cols = np.meshgrid(vv, uu, indexing="ij")
    return uu, vv, RegularGridInterpolator(
        (v, u), data, bounds_error=False, fill_value=None)((rows, cols))


def _band_pixels(u, v, levels, across, up):
    """Bilinear interpolation before banding. Use separable passes for playback."""
    def weights(axis, count):
        where = np.interp(np.linspace(axis[0], axis[-1], count), axis, np.arange(len(axis)))
        i = np.minimum(where.astype(int), len(axis) - 2)
        return i, (where - i).astype(np.float32)

    i, fx = weights(u, across)
    j, fy = weights(v, up)
    rows = levels[:, i] * (1 - fx) + levels[:, i + 1] * fx
    values = rows[j] * (1 - fy[:, None]) + rows[j + 1] * fy[:, None]
    return np.ascontiguousarray(np.clip(values * len(_BANDS), 0, len(_BANDS) - 1), np.uint8)


class FieldView(QWidget):
    """The 3D coupon, moved with the mouse as the 3D board is.

    Drag pans, Shift + drag orbits, the wheel and middle drag zoom, all about the
    point under the cursor. Double-click the horizontal slice to add a probe.
    The first *editable* probes can be selected, dragged and removed.
    """

    probe = Signal(float, float)
    stitch = Signal(int, float, float)
    probe_picked = Signal(int)  # -1 when empty space is clicked
    probe_moved = Signal(int, float, float)
    probe_removed = Signal(list)
    pose_changed = Signal(float, float, float, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.caption = ""
        self.t = Transition()
        self.field = "Electric field"
        self.plane = "XY + XZ"
        self.arrows = "Uniform"
        self.level = 0.5
        self.gain = 1.0
        self.jsurf_max = self.edge_max = 0.0  # Zero selects the automatic range.
        self.explode = 1.0
        self.opacity = 0.9
        self.geometry_on = True
        self.frame = 0
        self.probes = {}
        self.editable = 0
        self.selected = set()
        self._drag = None
        self._probe_drag = None
        self._press = None
        self._press_button = Qt.MouseButton.NoButton
        self._press_shift = self._dragging = False
        self.home_pose = _HOME
        self.video_style = False
        self._scale = {}
        self.locked = {}
        self.lock_scale = False
        self.transfer = None
        self._surface_mask = {}
        self.movie = self.cavity = self.model = None
        self.home()
        self._xy = QTransform()
        self._mapped = False

    def home(self):
        self.set_pose(*self.home_pose, 1.0)
        self.pose_changed.emit(self.angle, self.elevation, self.zoom, 0.0, 0.0)

    def set_video_style(self, enabled):
        self.video_style = enabled
        self.home_pose = _VIDEO_HOME if enabled else _HOME

    def set_pose(self, angle, elevation, zoom, pan_x=0.0, pan_y=0.0):
        """*pan_x* and *pan_y* move the picture right and down, in mm at the coupon."""
        self.angle, self.elevation, self.zoom = angle, elevation, zoom
        self.pan = QPointF(pan_x, pan_y)
        self.update()

    def set_data(self, t, probes, *, movie=None, cavity=None, model=None):
        self.t, self.probes = t, probes
        self.movie, self.cavity, self.model = movie, cavity, model
        self.frame = 0
        if self._drag is not None and self._drag >= len(t.stitches):
            self._drag = None
        if self._probe_drag is not None and self._probe_drag >= self.editable:
            self._probe_drag = None
        self._scale.clear()
        self._surface_mask.clear()
        self.transfer = None
        self.update()

    def select_probes(self, rows):
        self.selected = set(rows)
        self.update()

    def _axes(self):
        if self.movie is not None:
            return self.movie.x_mm, self.movie.y_mm, self.movie.z_mm
        if self.cavity is not None:
            return self.cavity.x_mm, self.cavity.y_mm, np.array([0.0, self.t.length_mm])
        return (
            np.array([0.0, self.t.width_mm]),
            np.array([0.0, self.t.height_mm]),
            np.array([0.0, self.t.length_mm]),
        )

    def _values(self, frame, sl):
        """Return signed scalar or vector norm, with in-plane vectors for arrows."""
        if self.transfer is not None:
            return self.transfer, None
        if self.cavity is not None:
            return 1000 * self.cavity.voltage_v[frame], None
        m = self.movie
        assert m is not None
        e, h = m.e[frame][sl], m.h[frame][sl]
        if self.field in ("Surface current", DUAL):
            vector = self._current(frame, sl)
        elif self.field == "E z":
            return e[..., 2], None
        elif self.field == "Displacement current":
            i, j = max(frame - 1, 0), min(frame + 1, len(m.times_s) - 1)
            dk = self.t.dk
            if self.model is not None:
                profile = np.ones_like(m.z_mm)
                for slab in self.model.slabs:
                    profile[(m.z_mm >= slab.z0) & (m.z_mm <= slab.z1)] = slab.dk
                dk = profile[:, None, None] if isinstance(sl, tuple) else profile[sl]
            vector = (m.e[j][sl] - m.e[i][sl]) * (
                8.8541878128e-12 * dk / (m.times_s[j] - m.times_s[i])
            )
        elif self.field == "Power flow":
            vector = np.cross(e, h)
        else:
            vector = h if self.field == "Magnetic field" else e
        return np.linalg.norm(vector, axis=-1), vector

    def _current(self, frame, index):
        assert self.movie is not None
        normal = -1 if self.plane in ("L2 inner", "L3 outer") else 1
        return surface_current(self.movie, frame, index, normal, self._surface_coverage())

    def _set_projection(self):
        """Work out where the coupon is on screen from the size and the pose."""
        x, y, z = self._axes()
        w, h = self.width(), self.height()
        sx, sy, sz = float(x[-1] - x[0]), float(y[-1] - y[0]), float(z[-1] - z[0])
        if min(sx, sy, sz) <= 0:
            return False
        lift = max(sz, min(sx, sy) * 0.23) * self.explode
        # Fitted in the home view, so turning the coupon does not resize it.
        c, s = (abs(f(self.home_pose[0])) for f in (math.cos, math.sin))
        tilt = self.home_pose[1]
        # Keep the legends clear of the model. Paired views use compact legends.
        self._legend_width = 148 if self.video_style and w >= 670 and h >= 275 else 0
        self._origin = QPointF((w + self._legend_width) / 2, h * 0.5)
        k = self._k = self.zoom * min(
            (w - self._legend_width - 48) / (c * sx + s * sy),
            (h - 70) / ((s * sx + c * sy) * math.sin(tilt) + lift * math.cos(tilt)),
        )
        a, b = self.angle, self.elevation
        c, s, sb = math.cos(a), math.sin(a), math.sin(b)
        self._centre = self._origin + self.pan * k
        self._ux = QPointF(c, s * sb) * k
        self._uy = QPointF(s, -c * sb) * k
        self._uz = QPointF(0, -math.cos(b) * lift / sz) * k
        self._mid = [(axis[0] + axis[-1]) / 2 for axis in (x, y, z)]
        self._half = (sx / 2, sy / 2, lift / 2)
        return True

    def _project(self, x, y, z):
        return self._centre + (
            self._ux * (x - self._mid[0])
            + self._uy * (y - self._mid[1])
            + self._uz * (z - self._mid[2])
        )

    def _faces(self):
        if self.model is None:
            return self.t.bottom_mm, self.t.bottom_mm + self.t.gap_mm
        refs = [
            min(q.refs, key=lambda z, q=q: abs(z - q.z)) if hasattr(q, "refs") else q.z_ref
            for q in self.model.ports
        ]
        return min(refs), max(refs)

    def _surface_coverage(self):
        """Only display sheet current where the reference conductor exists."""
        if self.plane not in self._surface_mask:
            assert self.movie is not None
            x, y = np.meshgrid(self.movie.x_mm, self.movie.y_mm)
            if self.model is None:
                mask = np.hypot(x - self.t.x_mm, y - self.t.y_mm) >= self.t.antipad_mm / 2
            else:
                from shapely import intersects_xy

                height = self._faces()[int(self.plane.startswith("L2"))]
                sheet = min(self.model.sheets, key=lambda s: abs(s.z - height))
                mask = intersects_xy(sheet.shape, x, y)
            self._surface_mask[self.plane] = mask
        return self._surface_mask[self.plane]

    def _texture(self, p, sl, u, v, origin, du, dv, indices):
        key = self.field, self.plane, str(sl)
        if self.transfer is not None:
            self._scale.clear()
            self._scale[key] = max(1e-15, float(np.max(self.transfer)))
        if key not in self._scale:
            if self.movie is not None:
                n = len(self.movie.times_s)
            else:
                assert self.cavity is not None
                n = len(self.cavity.frame_time_s)
            self._scale[key] = max(
                1e-15,
                max(
                    float(np.abs(self._values(i, sl)[0]).max())
                    for i in range(0, n, max(1, n // 64))
                ),
            )
        peak = self._scale[key]
        if self.lock_scale:
            lock_key = (DUAL, self.plane) if self.field == DUAL else self.field
            peak = self.locked.setdefault(lock_key, peak)
        scale = (self.jsurf_max or peak) if self.field == DUAL else peak / self.gain
        data, vectors = self._values(self.frame, sl)
        if self.field == DUAL:
            self._current_peak = float(data.max())
        signed = self.field in ("Plane voltage", "E z")
        levels = data / scale * 0.5 + 0.5 if signed else data / scale
        if not self.video_style:
            levels = np.clip(levels, 0.0, 1.0)
        if self.video_style:
            # Extend the edge samples by their half-cells. Leave actual clearance
            # around the barrel instead of showing the zero band as copper.
            t = self.t
            u = np.r_[0, u, t.width_mm]
            v = np.r_[0, v, t.height_mm]
            levels = np.pad(levels, 1, mode="edge")
            face = self._faces()[int(self.plane.startswith("L2"))]
            origin = self._project(0, 0, face)
            keep = QPainterPath()
            keep.addRect(QRectF(self.rect()))
            keep.addPolygon(self._disc(t.x_mm, t.y_mm, face, t.antipad_mm / 2))
            p.save()
            p.setClipPath(keep)
        self._draw_map(p, levels, signed, u, v, origin, du, dv)
        if self.video_style:
            p.restore()
        if vectors is not None and self.field in ("Surface current", "Power flow"):
            self._draw_arrows(p, vectors, data, scale, u, v, origin, du, dv, indices)
        return scale

    def _draw_map(self, p, levels, signed, u, v, origin, du, dv, rows=160):
        # The meshes of both 3D solvers are finer at the traces and vias.
        if self.video_style:
            pixels = _band_pixels(u, v, levels, 800, 2 * rows)
            height, width = pixels.shape
            img = QImage(pixels.data, width, height, width, QImage.Format.Format_Indexed8)
            img.setColorTable(_BAND_PALETTE)
        else:
            if not _even(u, v):
                levels = _resample(u, v, levels, 320, rows)[2]
            palette = _TABLES[2 if self.field == DUAL else int(signed)]
            rgba = palette[np.rint(levels * 255).astype("uint8")]
            height, width = levels.shape
            img = QImage(rgba.data, width, height, 4 * width, QImage.Format.Format_RGBA8888)
        tr = QTransform(du.x(), du.y(), dv.x(), dv.y(), origin.x(), origin.y())
        p.save()
        p.setOpacity(self.opacity)
        if self.video_style:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.setTransform(tr)
        p.drawImage(QRectF(0, 0, u[-1] - u[0], v[-1] - v[0]), img)
        p.restore()

    def _edge_fields(self, p, lo, hi):
        """E on the two visible edges of the gap, from the outermost cell centres."""
        x, y, z = self._axes()
        gap = slice(np.searchsorted(z, lo, side="right"), np.searchsorted(z, hi))
        assert self.movie is not None
        e = self.movie.e[:, gap]
        # Keep the range stable when orbiting, including the two hidden edges.
        key = DUAL, "edges"
        if key not in self._scale:
            walls = (e[:, :, 0], e[:, :, -1], e[:, :, :, 0], e[:, :, :, -1])
            self._edge_peaks = np.maximum.reduce(
                [np.linalg.norm(w, axis=-1).max(axis=(1, 2)) for w in walls]
            )
            self._scale[key] = max(1e-15, float(self._edge_peaks.max()))
        peak = self._scale[key]
        if self.lock_scale:
            peak = self.locked.setdefault(key, peak)
        scale = self.edge_max or peak
        i = -1 if math.sin(self.angle) > 0 else 0
        j = -1 if math.cos(self.angle) < 0 else 0
        frame = e[self.frame]
        # Extend the nearest sample over the last half-cell to each plane.
        heights = np.r_[lo, z[gap], hi]
        xx, yy = x, y
        if self.video_style:
            xx, yy = np.r_[0, x, self.t.width_mm], np.r_[0, y, self.t.height_mm]
        for data, axis, origin, along in (
            (frame[:, j], xx, self._project(xx[0], yy[j], lo), self._ux),
            (frame[:, :, i], yy, self._project(xx[i], yy[0], lo), self._uy),
        ):
            levels = np.linalg.norm(data, axis=-1) / scale
            if not self.video_style:
                levels = np.minimum(levels, 1.0)
            pad = int(self.video_style)
            levels = np.pad(levels, ((1, 1), (pad, pad)), mode="edge")
            self._draw_map(p, levels, False, axis, heights, origin, along, self._uz, rows=40)
        return scale

    def _dual_legend(self, p, current, electric):
        """Two independent ranges. Stack them in narrow pinned views."""
        if self.video_style:
            self._band_legends(p, current, electric)
            return
        w, h = self.width(), self.height()
        metrics = p.fontMetrics()
        labels = (f"Jsurf  0 – {current:.3g} A/m", f"E field  0 – {electric:.3g} V/m")
        longest = max(map(metrics.horizontalAdvance, labels))
        stack = w < 2 * (longest + 92)
        bar = max(28, min(118, (w if stack else w // 2) - longest - 40))
        for i, label in enumerate(labels):
            x = 12 if stack else 12 + i * (w // 2)
            y = h - 12 - ((1 - i) * (metrics.height() + 2) if stack else 0)
            grad = QLinearGradient(x, 0, x + bar, 0)
            for k, colour in enumerate(_SPECTRUM):
                grad.setColorAt(k / (len(_SPECTRUM) - 1), QColor(colour))
            p.fillRect(QRectF(x, y - 9, bar, 8), QBrush(grad))
            p.drawText(x + bar + 8, y, label)

    def _band_legends(self, p, current, electric):
        """Both maps use the same ten equal intervals. Peaks are per frame."""
        p.save()
        font = p.font()
        font.setPixelSize(12)
        p.setFont(font)
        p.setPen(QColor("#182945"))
        w, h = self.width(), self.height()
        for i, (quantity, unit, limit, peak) in enumerate((
            ("Jsurf", "A/m", current, self._current_peak),
            ("E field", "V/m", electric, self._edge_peaks[self.frame]),
        )):
            if self._legend_width:
                x = 12 + i * 72
                top = 72
                step = min(20, (h - top - 32) // 10)
                p.drawText(x, 46, quantity)
                p.drawText(x, 60, f"[{unit}]")
                for j, colour in enumerate(reversed(_BANDS)):
                    p.fillRect(x, top + j * step, 13, step, QColor(colour))
                for j in range(11):
                    p.drawText(x + 17, top + j * step + 4, f"{limit * (10 - j) / 10:.3g}")
                p.drawText(x, top + step * 10 + 22, f"Max {peak:.3g}")
            else:
                x, step = 12 + i * (w // 2), (w // 2 - 24) // 10
                for j, colour in enumerate(_BANDS):
                    p.fillRect(x + j * step, h - 16, step, 7, QColor(colour))
                p.drawText(x, h - 21, f"{quantity}   0 – {limit:.3g} {unit}")
        p.restore()

    def _draw_arrows(self, p, vectors, data, scale, u, v, origin, du, dv, indices):
        if self.arrows == "Hidden":
            return
        if not _even(u, v):
            # Arrows as evenly spread as on an even mesh, not crowded at the via.
            vectors = _resample(u, v, vectors, 26, 13)[2]
            u, v, data = _resample(u, v, data, 26, 13)
        p.setPen(QPen(QColor("#e7ffff"), 1.2))
        uniform = self.arrows == "Uniform"
        rows, cols = max(1, len(v) // 12), max(1, len(u) // 25)
        # The longest arrow, in spaces of the grid. By the root most are near it.
        reach = 1.25 if self.arrows == "Square root" else 2.0
        space = self._k * float(u[-1] - u[0]) * cols / (len(u) - 1)
        longest = max(14.0, min(60.0, reach * space))
        for j in range(0, len(v), rows):
            for i in range(0, len(u), cols):
                if data[j, i] < (0.08 if uniform else 0.005) * scale:
                    continue
                a = origin + du * (u[i] - u[0]) + dv * (v[j] - v[0])
                d = du * float(vectors[j, i, indices[0]]) + dv * float(vectors[j, i, indices[1]])
                if d.manhattanLength() < 1e-12:
                    continue
                if uniform:
                    d *= 12.0 / d.manhattanLength()
                else:
                    size = min(1.0, float(data[j, i]) / scale)
                    if self.arrows == "Square root":
                        size = math.sqrt(size)
                    # As long on screen as its tilt leaves it.
                    drawn = math.hypot(d.x(), d.y())
                    length = longest * size * min(1.0, drawn / (float(data[j, i]) * self._k))
                    if length < 1.5:
                        continue
                    d *= length / drawn
                tip = a + d
                p.drawLine(a, tip)
                # The head of a long arrow stays small.
                d *= min(1.0, 14.0 / math.hypot(d.x(), d.y()))
                for sign in (-1, 1):
                    p.drawLine(tip, tip - d * 0.32 + QPointF(-d.y(), d.x()) * (0.23 * sign))

    def has_arrows(self):
        """Whether the chosen field and section are drawn with arrows."""
        on_face = self.plane.startswith("L")
        return self.field == "Power flow" or (
            on_face and self.field in (COMBINED, "Surface current"))

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#ffffff" if self.video_style else "#0c1725"))
        w, h = self.width(), self.height()
        if not self._set_projection():
            p.end()
            return
        x, y, z = self._axes()
        t = self.t
        P = self._project
        movie = self.movie
        zlo, zhi = self._faces()
        x0, x1, y0, y1, z0, z1 = (
            (x[0], x[-1], y[0], y[-1], z[0], z[-1])
            if self.model is not None
            else (0.0, t.width_mm, 0.0, t.height_mm, 0.0, t.length_mm)
        )
        offset = {
            "L2 outer": (zhi, 1),
            "L2 inner": (zhi, -1),
            "L3 outer": (zlo, -1),
            "L3 inner": (zlo, 1),
        }
        iz = _nearest(z, self.level)
        if self.plane in offset:
            target, sign = offset[self.plane]
            index = (
                np.searchsorted(z, target, side="right")
                if sign > 0
                else np.searchsorted(z, target, side="left") - 1
            )
            iz = int(np.clip(index, 0, len(z) - 1))
        paired = movie is not None and self.field == COMBINED and self.plane in offset
        face_index = iz
        if paired:
            # Show E inside the cavity and directional arrows on the selected face.
            iz = int(np.argmin(abs(z - (zhi + zlo) / 2)))
        height = float(z[iz]) if movie is not None else (zhi + zlo) / 2
        dual = movie is not None and self.field == DUAL and self.plane in offset
        if dual:
            height = offset[self.plane][0]
        origin = P(x[0], y[0], height)
        ref = P(0.0, 0.0, height)
        self._xy = QTransform(
            self._ux.x(), self._ux.y(), self._uy.x(), self._uy.y(), ref.x(), ref.y()
        )
        self._mapped = self.model is None and self._xy.isInvertible()

        def outline(val, alpha):
            path = QPainterPath()
            path.addPolygon(QPolygonF([
                P(i, j, val) for i, j in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]))
            if self.model is None and val in (zlo, zhi):
                # The signal via's antipad, the only opening in the coupon's planes.
                path.addPolygon(self._disc(t.x_mm, t.y_mm, val, t.antipad_mm / 2))
            if self.video_style:
                p.setBrush(QColor(50, 65, 152, alpha))
                p.setPen(QPen(QColor(38, 49, 70, 155 if val in (zlo, zhi) else 85), 0.9))
            else:
                p.setBrush(QColor(46, 138, 189, alpha))
                p.setPen(QPen(QColor(98, 174, 218, 135), 1.0))
            p.drawPath(path)

        if self.geometry_on:
            if self.video_style:
                # The feed on the opposite side is seen through the planes.
                # Keep it behind the fields so it cannot obscure the front edge.
                far_track = (self._track(t.x_mm, t.width_mm, z0) if self.elevation >= 0
                             else self._track(0.0, t.x_mm, z1))
                p.fillPath(far_track, QColor("#d98124"))
            outline(z0, 20)
            outline(zlo, 48)
        scale = None
        # Draw the nearer surface last, also when the coupon is turned over.
        face_near = (height == zhi) == (self.elevation >= 0)
        if dual and face_near:
            edge_scale = self._edge_fields(p, zlo, zhi)
        if self.cavity is not None or (movie is not None and self.plane not in ("XZ", "YZ")):
            scale = self._texture(p, iz, x, y, origin, self._ux, self._uy, (0, 1))
        if dual and not face_near:
            edge_scale = self._edge_fields(p, zlo, zhi)
        if movie is not None and self.plane in ("XY + XZ", "XZ", "YZ"):
            along_x = self.plane != "YZ"
            axis = y if along_x else x
            if self.plane == "XY + XZ":
                pos = abs(axis - (t.y_mm if self.model is None else 0.0)).argmin()
            else:
                pos = _nearest(axis, self.level)
            sl = (slice(None), pos) if along_x else (slice(None), slice(None), pos)
            start = P(x[0], axis[pos], z[0]) if along_x else P(axis[pos], y[0], z[0])
            # Shared scale across the two perpendicular cuts.
            if scale is not None:
                self._scale[self.field, self.plane, str(sl)] = scale * self.gain
            scale = self._texture(
                p,
                sl,
                x if along_x else y,
                z,
                start,
                self._ux if along_x else self._uy,
                self._uz,
                (0 if along_x else 1, 2),
            )
        if paired:
            current = self._current(self.frame, face_index)
            magnitude = np.linalg.norm(current, axis=-1)
            key = "Return arrows", self.plane, face_index
            if key not in self._scale:
                n = len(movie.times_s)
                self._scale[key] = max(
                    1e-15,
                    max(
                        float(np.linalg.norm(self._current(i, face_index), axis=-1).max())
                        for i in range(0, n, max(1, n // 64))
                    ),
                )
            limit = self._scale[key]
            if self.lock_scale:
                limit = self.locked.setdefault(key[:2], limit)
            self._draw_arrows(
                p,
                current,
                magnitude,
                limit / self.gain,
                x,
                y,
                P(x[0], y[0], offset[self.plane][0]),
                self._ux,
                self._uy,
                (0, 1),
            )
        if self.geometry_on:
            outline(zhi, 15)
            outline(z1, 4)
            self._draw_copper(p, zlo, zhi, z0, z1)
            if self.model is None:
                p.setPen(QPen(QColor("#e99eff"), 3.0))
                for u, v, *_ in t.caps:
                    p.drawLine(P(u, v, zlo), P(u, v, zhi))
                self._draw_probes(p, height)
        p.setPen(QColor("#182945" if self.video_style else "#d8e9fa"))
        title = self.caption + (self.field if scale is not None else "Geometry")
        size = f"    {x1 - x0:.2f} × {y1 - y0:.2f} mm"
        time = ""
        if self.video_style and movie is not None:
            time = f"{movie.times_s[self.frame] * 1e12:.1f} ps"
            title = (self.caption or "Jsurf + E field    ") + self.plane
            p.drawText(w - 12 - p.fontMetrics().horizontalAdvance(time), 20, time)
        if p.fontMetrics().horizontalAdvance(title + size + time) <= w - 40:
            title += size
        p.drawText(12, 20, title)
        if dual:
            self._dual_legend(p, scale, edge_scale)
        elif scale is not None:
            signed = self.field in ("Plane voltage", "E z")
            grad = QLinearGradient(16, 0, 134, 0)
            stops = _SIGN if signed else _MAG
            for i, colour in enumerate(stops):
                grad.setColorAt(i / (len(stops) - 1), QColor(colour))
            p.fillRect(QRectF(16, h - 21, 118, 8), QBrush(grad))
            p.drawText(
                143,
                h - 12,
                f"{'±' if signed else '0 – '}{scale:.3g} {FIELD_UNITS.get(self.field, 'Ω')}",
            )
        if w > 540 and not dual and not self.video_style:
            tips = "Drag to pan   •   Shift+drag to orbit   •   Scroll to zoom"
            if self.editable and w > 860:
                tips = "Double-click to add a probe   •   " + tips
            p.setPen(QColor("#99b2ca"))
            p.drawText(w - 16 - p.fontMetrics().horizontalAdvance(tips), h - 12, tips)
        p.end()

    def _disc(self, x, y, z, radius):
        """A closed circle on a layer, as seen from here."""
        turn = np.linspace(0, 2 * math.pi, 41)
        return QPolygonF([
            self._project(x + radius * math.cos(a), y + radius * math.sin(a), z) for a in turn])

    def _track(self, x0, x1, z):
        """The feed from *x0* to *x1* and the via's pad: one flat shape with no thickness,
        as it is solved."""
        t, half = self.t, self.t.trace_mm / 2
        strip, pad = QPainterPath(), QPainterPath()
        strip.addPolygon(QPolygonF([
            self._project(x, y, z) for x, y in (
                (x0, t.y_mm - half), (x1, t.y_mm - half), (x1, t.y_mm + half),
                (x0, t.y_mm + half), (x0, t.y_mm - half))]))
        pad.addPolygon(self._disc(t.x_mm, t.y_mm, z, t.pad_mm / 2))
        strip.setFillRule(Qt.FillRule.WindingFill)
        pad.setFillRule(Qt.FillRule.WindingFill)
        return strip.united(pad)

    def _draw_copper(self, p, zlo, zhi, z0, z1):
        """The feeds, pads and vias over the field, the far ones first."""
        t, above = self.t, self.elevation >= 0
        copper, ground = QColor("#faad58"), QColor("#72f3c4")
        if self.video_style:
            copper, ground = QColor("#ff931e"), QColor("#4c76d9")

        def paint(path, colour):
            # The outline keeps copper seen edge on, or from far away, in sight.
            p.setPen(QPen(colour.darker(125), 1.2))
            p.setBrush(colour)
            p.drawPath(path)

        tracks = []
        if self.model is None:
            tracks = [self._track(t.x_mm, t.width_mm, z0), self._track(0.0, t.x_mm, z1)]
            posts = [
                (t.x_mm, t.y_mm, z0, z1, t.drill_mm / 2, True),
                *((u, v, zlo, zhi, t.drill_mm / 2, False) for u, v in t.stitches),
            ]
        else:
            posts = [(q.x, q.y, q.z0, q.z1, q.radius, q.signal) for q in self.model.barrels]
        if not above:
            tracks.reverse()
        # Into the screen, x and y count only by the turn of the view.
        side = math.cos(self.elevation)
        posts.sort(key=lambda q: side * (
            q[0] * math.sin(self.angle) - q[1] * math.cos(self.angle)))
        if tracks and not self.video_style:
            paint(tracks[0], copper.darker(112))
        for u, v, lo, hi, radius, signal in posts:
            colour = copper if signal else ground
            near, far = (hi, lo) if above else (lo, hi)
            # At least 3 px wide, to be seen and dragged on a large board.
            radius = max(radius, 1.5 / self._k)
            rims = [self._disc(u, v, z, radius) for z in (far, near)]
            barrel = QPainterPath()
            barrel.addPolygon(_hull([q for rim in rims for q in rim.toList()]))
            if self.video_style:
                # Shade the metal separately from the two scalar colour maps.
                bounds = barrel.boundingRect()
                shade = QLinearGradient(bounds.left(), 0, bounds.right(), 0)
                shade.setColorAt(0.0, colour.darker(144))
                shade.setColorAt(0.32, colour.lighter(138))
                shade.setColorAt(0.75, colour)
                shade.setColorAt(1.0, colour.darker(142))
                p.setPen(QPen(colour.darker(155), 0.7))
                p.setBrush(QBrush(shade))
                p.drawPath(barrel)
            else:
                paint(barrel, colour.darker(118))
            cap = QPainterPath()
            cap.addPolygon(rims[1])
            paint(cap, colour)
        if tracks:
            paint(tracks[1], copper)

    def _draw_probes(self, p, height):
        """Draw the probes, moving a name to another corner if it would cover one."""
        metrics = p.fontMetrics()
        spots = [self._project(u, v, height) for u, v in self.probes.values()]
        used = [QRectF(s.x() - 5, s.y() - 5, 10, 10) for s in spots]
        for i, (name, spot) in enumerate(zip(self.probes, spots, strict=True)):
            chosen = i < self.editable and i in self.selected
            text = str(name)[:16]
            wide, tall = metrics.horizontalAdvance(text), metrics.ascent()
            corners = [
                QPointF(spot.x() + dx, spot.y() + dy)
                for dy in (-5, tall + 4, -5 - tall, 2 * tall + 4)
                for dx in (6, -6 - wide)
            ]
            boxes = [QRectF(c.x(), c.y() - tall, wide, tall) for c in corners]
            best = next(
                (k for k, box in enumerate(boxes) if not any(box.intersects(o) for o in used)), 0
            )
            used.append(boxes[best])
            if self.video_style:
                p.fillRect(boxes[best].adjusted(-2, -1, 2, 2), QColor(17, 32, 51, 200))
            p.setPen(QPen(QColor("#ffe066" if chosen else "#eefdff"), 2.2 if chosen else 1.4))
            p.setBrush(QColor("#7a5c00" if chosen else "#112033"))
            size = 6.0 if chosen else 4.0
            p.drawEllipse(spot, size, size)
            p.drawText(corners[best], text)

    def _locate(self, event):
        p = self._xy.inverted()[0].map(event.position())
        return (max(0.0, min(p.x(), self.t.width_mm)), max(0.0, min(p.y(), self.t.height_mm)))

    def _probe_at(self, point):
        if not (self._mapped and self.geometry_on):
            return None
        near = [
            ((self._xy.map(QPointF(*xy)) - point).manhattanLength(), i)
            for i, xy in enumerate(list(self.probes.values())[: self.editable])
        ]
        distance, i = min(near, default=(math.inf, 0))
        return i if distance < 12 else None

    def _stitch_at(self, point):
        if self._mapped:
            for i, (x, y) in enumerate(self.t.stitches):
                top = self._project(x, y, self.t.bottom_mm + self.t.gap_mm)
                if (top - point).manhattanLength() < 12:
                    return i
        return None

    # --- the mouse moves the view as it does the 3D board (BoardCanvas) -------------

    def _pivot(self, pos):
        """Where the cursor's ray enters the box of the coupon, from its middle
        and with the drawn height. Off the coupon, the point at mid depth."""
        right, up, back = camera_basis(math.degrees(self.angle), math.degrees(self.elevation))
        offset = (pos - self._centre) / self._k
        start = offset.x() * right - offset.y() * up
        half = self._half
        near, far = -math.inf, math.inf
        for i in range(3):
            if abs(back[i]) < 1e-9:
                if abs(start[i]) > half[i]:
                    return start
                continue
            a, b = sorted(((-half[i] - start[i]) / back[i], (half[i] - start[i]) / back[i]))
            near, far = max(near, a), min(far, b)
        return start + far * back if near <= far else start

    def _orbit(self, pos):
        """Turn about the point first pressed, which stays under the cursor's start."""
        start, pivot, (yaw, pitch, pan) = self._press, self._press_pivot, self._press_pose
        delta = pos - start
        new_yaw = yaw - delta.x() / ROTATE_PIXELS_PER_DEG
        new_pitch = max(-90.0, min(90.0, pitch + delta.y() / ROTATE_PIXELS_PER_DEG))
        old, new = camera_basis(yaw, pitch), camera_basis(new_yaw, new_pitch)
        x = float(pivot @ (old[0] - new[0]))
        y = -float(pivot @ (old[1] - new[1]))
        self._move_view(math.radians(new_yaw), math.radians(new_pitch), self.zoom,
                        pan + QPointF(x, y))

    def _zoom_about(self, pos, zoom, pan, new_zoom):
        """Zoom from (*zoom*, *pan*) with the point under *pos* held still."""
        new_zoom = max(0.1, min(40.0, new_zoom))
        fit = self._k / self.zoom
        offset = pos - self._origin
        self._move_view(self.angle, self.elevation, new_zoom,
                        pan + offset / (fit * new_zoom) - offset / (fit * zoom))

    def _move_view(self, angle, elevation, zoom, pan):
        self.set_pose(angle, elevation, zoom, pan.x(), pan.y())
        self._set_projection()
        self.pose_changed.emit(angle, elevation, zoom, pan.x(), pan.y())

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self._set_projection()
        # A second probe on top of the first is never wanted.
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._mapped
            and self._probe_at(event.position()) is None
        ):
            self.probe.emit(*self._locate(event))

    def mousePressEvent(self, event):  # noqa: N802
        self._set_projection()
        pos = event.position()
        self._press, self._press_button = pos, event.button()
        self._press_pose = (
            math.degrees(self.angle), math.degrees(self.elevation), QPointF(self.pan))
        self._press_zoom = self.zoom
        self._press_pivot = self._pivot(pos)
        self._dragging = False
        self._press_shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._drag = self._probe_drag = None
        if event.button() != Qt.MouseButton.LeftButton or self._press_shift:
            return
        # Probes and return vias move only until there is a result to lose.
        movable = self.movie is None and self.cavity is None
        picked = self._probe_at(pos)
        if picked is not None:
            self.probe_picked.emit(picked)
            self._probe_drag = picked if movable else None
        elif movable:
            self._drag = self._stitch_at(pos)

    def mouseMoveEvent(self, event):  # noqa: N802
        pos = event.position()
        if self._press is not None and not event.buttons() & self._press_button:
            self._press = self._drag = self._probe_drag = None
        if self._press is None:
            over = self._probe_at(pos) is not None
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor
            )
            return
        delta = pos - self._press
        if not self._dragging and math.hypot(delta.x(), delta.y()) <= CLICK_SLOP_PX:
            return
        self._dragging = True
        if self._probe_drag is not None:
            self.probe_moved.emit(self._probe_drag, *self._locate(event))
        elif self._drag is not None:
            loc = self._xy.inverted()[0].map(pos)
            self.stitch.emit(self._drag, loc.x(), loc.y())
        elif self._press_button == Qt.MouseButton.MiddleButton:
            self._zoom_about(
                self._press, self._press_zoom, self._press_pose[2],
                self._press_zoom * 2.0 ** (-delta.y() / MIDDLE_ZOOM_PIXELS_PER_DOUBLING))
        elif self._press_shift:
            self._orbit(pos)
        else:
            self._move_view(
                self.angle, self.elevation, self.zoom, self._press_pose[2] + delta / self._k)

    def mouseReleaseEvent(self, event):  # noqa: N802
        click = self._press is not None and not self._dragging and not self._press_shift
        self._press = self._drag = self._probe_drag = None
        self._dragging = False
        if not click:
            return
        probe = self._probe_at(event.position())
        if event.button() == Qt.MouseButton.RightButton and probe is not None:
            self._probe_menu(probe, event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton and probe is None and self.selected:
            self.probe_picked.emit(-1)

    def _probe_menu(self, i, at):
        if i not in self.selected:
            self.probe_picked.emit(i)
        rows = sorted(self.selected | {i})
        menu = QMenu(self)
        remove = menu.addAction(
            f"Remove P{i + 1}" if len(rows) == 1 else f"Remove {len(rows)} probes")
        remove.triggered.connect(lambda: self.probe_removed.emit(rows))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(at)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selected:
            self.probe_removed.emit(sorted(self.selected))
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):  # noqa: N802
        delta = event.angleDelta().y()
        if delta:
            self._set_projection()
            self._zoom_about(event.position(), self.zoom, QPointF(self.pan),
                             self.zoom * WHEEL_ZOOM_STEP ** (delta / 120.0))
        event.accept()
