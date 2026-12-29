"""Sample coordinates used for drawing, cursor measurements and data export."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

DASH_PATTERNS = {"short": (2.0, 1.5), "long": (8.0, 2.5)}


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(eq=False)
class Trace:
    """Ascending x, with optional section ends. Gaps must survive picking."""
    name: str
    x: np.ndarray
    y: np.ndarray
    colour: int = 0
    style: str = "-"
    ends: np.ndarray | None = None
    alpha: float = 1.0
    emphasis: bool = False
    custom_colour: str | None = None
    width: float | None = None
    # Physical input limits only apply to the traces measured at that pin.
    voltage_limits: tuple[tuple[str, float], ...] = ()

    def ink(self, colours: Sequence[str]) -> str:
        return self.custom_colour or colours[self.colour % len(colours)]

    @property
    def line_style(self) -> str | tuple[int, tuple[float, float]]:
        return (0, DASH_PATTERNS[self.style]) if self.style in DASH_PATTERNS else self.style

    @property
    def default_width(self) -> float:
        return 2.0 if self.emphasis else 1.45

    @property
    def line_width(self) -> float:
        return self.width or self.default_width

    def sample(self, x: float) -> float:
        if not len(self.x) or x < self.x[0]:
            return np.nan
        if self.ends is not None:
            i = np.searchsorted(self.x, x, side="right") - 1
            if x < self.ends[i] or x == self.ends[-1]:
                return float(self.y[i])
            return np.nan
        if x > self.x[-1]:
            return np.nan
        i = np.searchsorted(self.x, x)
        if i and x - self.x[i - 1] <= self.x[i] - x:
            i -= 1
        return float(self.y[i])

    def distance_px(self, x: float, y: float, sx: float, sy: float, radius: float) -> float:
        """Distance to a continuous waveform on linear axes, within a pick radius.

        Work in display pixels so steep edges are as easy to hit as plateaus,
        and search only segments inside the pointer's horizontal neighbourhood.
        """
        dx = radius / sx
        if self.ends is not None or not len(self.x) or x + dx < self.x[0] or x - dx > self.x[-1]:
            return math.inf
        lo = max(0, int(self.x.searchsorted(x - dx)) - 1)
        hi = int(self.x.searchsorted(x + dx, side="right")) + 1
        ys = self.y[lo:hi]
        if not len(ys) or ys.min() > y + radius / sy or ys.max() < y - radius / sy:
            return math.inf
        # Nearest point on each segment, including endpoints. Skip NaN gaps.
        px, py = (self.x[lo:hi] - x) * sx, (ys - y) * sy
        vx, vy = np.diff(px), np.diff(py)
        denom = vx * vx + vy * vy
        dot = -(px[:-1] * vx + py[:-1] * vy)
        t = np.divide(dot, denom, out=np.zeros_like(dot), where=denom > 0).clip(0, 1)
        distances = np.hypot(px[:-1] + vx * t, py[:-1] + vy * t)
        return float(np.min(distances, where=np.isfinite(distances), initial=math.inf))

    def extreme(self, maximum: bool, bounds: tuple[float, float] | None = None) -> Point | None:
        """Search the samples, including partially visible constant sections."""
        if not self.x.size:
            return None
        first, last = 0, len(self.x)
        if bounds is not None:
            lo, hi = sorted(bounds)
            first = np.searchsorted(self.ends if self.ends is not None else self.x, lo,
                                    side="right" if self.ends is not None else "left")
            last = np.searchsorted(self.x, hi, side="right")
        ys = self.y[first:last]
        valid = np.isfinite(ys)
        if not valid.any():
            return None
        k = (np.argmax(np.where(valid, ys, -np.inf)) if maximum
             else np.argmin(np.where(valid, ys, np.inf)))
        i = first + k
        x = self.x[i]
        if self.ends is not None:
            end = self.ends[i]
            if bounds is not None:
                x, end = max(x, min(bounds)), min(end, max(bounds))
            x = (x + end) / 2
        return Point(float(x), float(self.y[i]))

    def coordinates(self):
        if self.ends is None:
            return self.x, self.y
        gaps = np.full_like(self.x, np.nan, dtype=float)
        return (np.column_stack((self.x, self.ends, gaps)).ravel(),
                np.column_stack((self.y, self.y, gaps)).ravel())


@dataclass(eq=False)
class Grid:
    """A measured quantity on a rectilinear grid, in physical units."""
    name: str
    x: np.ndarray
    y: np.ndarray
    values: np.ndarray
    unit: str

    def sample(self, point: Point) -> float:
        # Beyond the outermost bin, panning exposes empty space, not a
        # continuation of the nearest measured field or density.
        for axis, pos in ((self.x, point.x), (self.y, point.y)):
            if not axis.size or (axis.size > 1 and (
                    pos < axis[0] - (axis[1] - axis[0]) / 2 or
                    pos > axis[-1] + (axis[-1] - axis[-2]) / 2)):
                return np.nan
        i = np.abs(self.x - point.x).argmin()
        j = np.abs(self.y - point.y).argmin()
        return float(self.values[j, i])

    @staticmethod
    def _span(a: np.ndarray, limits) -> slice:
        if limits is None:
            return slice(None)
        return slice(int(np.searchsorted(a, min(limits))),
                     int(np.searchsorted(a, max(limits), side="right")))

    def crop(self, x0: float, x1: float, y0: float, y1: float) -> Grid:
        """The samples inside a window."""
        xs, ys = self._span(self.x, (x0, x1)), self._span(self.y, (y0, y1))
        return Grid(self.name, self.x[xs], self.y[ys], self.values[ys, xs], self.unit)

    def extreme(self, maximum: bool, bounds=None, vertical=None) -> Point | None:
        xs, ys = self._span(self.x, bounds), self._span(self.y, vertical)
        v = self.values[ys, xs]
        valid = np.isfinite(v)
        if not valid.any():
            return None
        k = (np.argmax(np.where(valid, v, -np.inf)) if maximum
             else np.argmin(np.where(valid, v, np.inf)))
        j, i = np.unravel_index(k, v.shape)
        return Point(float(self.x[xs][i]), float(self.y[ys][j]))


def number(value: float, digits: int = 5) -> str:
    if not np.isfinite(value):
        return "—"
    if value == 0:
        return "0"
    return f"{value:.{digits}g}".replace("-", "−")


VOLTAGE_SCALES = {"V": 1, "mV": 1e3, "µV": 1e6, "nV": 1e9}


def quantity(value: float, unit: str, *, digits: int = 5, voltage_unit: str = "V") -> str:
    """Format a cursor reading without changing the values used for deltas or export."""
    if not np.isfinite(value):
        return "—"
    if unit == "V" and voltage_unit != "V":
        if voltage_unit == "auto":
            # Choose the prefix after rounding so 999.99 mV displays as 1 V at four figures.
            magnitude = abs(float(f"{value:.{digits}g}"))
            voltage_unit = next((u for u, scale in VOLTAGE_SCALES.items()
                                 if magnitude * scale >= 1), "nV" if magnitude else "V")
        unit = voltage_unit
        value *= VOLTAGE_SCALES[unit]
    return f"{number(value, digits)} {unit}".strip()
