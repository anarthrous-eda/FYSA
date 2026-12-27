"""The structure a 3D solve works on: a box cut out of a board.

Lengths in mm, in the model's own frame: ``x`` and ``y`` along the board
(turned so that the feed lines run along an axis), ``z`` up, 0 at the lowest
copper. Copper layers are sheets of no thickness at their own height; the
dielectrics between them keep their real thickness, so the barrel is shorter
than the real one by the inner copper it passes (see ``docs/solver-3d.md``).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from shapely.geometry.base import BaseGeometry

#: Changes when the way a model is meshed, written or read back changes, so
#: that a kept result of an older FYSA is not taken for a current one.
MODEL_VERSION = 1


@dataclass(frozen=True)
class Slab:
    """A dielectric between two heights."""
    z0: float
    z1: float
    dk: float
    df: float = 0.0


@dataclass(frozen=True)
class Sheet:
    """The copper of one layer inside the box."""
    layer_id: int
    name: str
    z: float
    shape: BaseGeometry
    thickness_mm: float = 0.035


@dataclass(frozen=True)
class Barrel:
    x: float
    y: float
    radius: float
    z0: float
    z1: float
    signal: bool = False


@dataclass(frozen=True)
class LinePort:
    """A trace leaving the box: a straight feed line of the trace's width
    from ``(x, y)`` (the point the result refers to) along *axis* in the
    direction *sign*, ending in the absorbing boundary."""
    name: str
    net: str
    layer_id: int
    x: float
    y: float
    axis: int                      # 0: x, 1: y
    sign: int                      # +1 / -1
    width: float
    z: float
    refs: tuple[float, ...]        # heights of the reference planes (1 or 2)
    leaves: float = 0.0            # the real trace's direction (rad, board frame)


@dataclass(frozen=True)
class LumpedPort:
    """A port between a pad and the plane under (or over) it, 50 ohm."""
    name: str
    net: str
    layer_id: int
    x: float
    y: float
    z: float
    z_ref: float
    r_ohm: float = 50.0


Port = LinePort | LumpedPort


@dataclass(frozen=True)
class Model3D:
    title: str
    box: tuple[float, float, float, float]      # x0, y0, x1, y1 of the solved copper
    slabs: tuple[Slab, ...]
    sheets: tuple[Sheet, ...]
    barrels: tuple[Barrel, ...]
    ports: tuple[Port, ...]
    f_max_hz: float = 30e9
    #: Distance from a port's point to the plane its line is measured at.
    ref_mm: float = 2.5
    #: Plane-edge positions that deserve grid lines: (axis, position, side
    #: the copper is on).
    edges: tuple[tuple[int, float, int], ...] = ()
    #: Where the fine mesh belongs: (x, y, radius).
    focus: tuple[tuple[float, float, float], ...] = ()
    losses: bool = True
    sigma: float = 5.8e7
    #: Board frame: the model is the board moved by -origin, then turned by
    #: ``-angle_deg``.
    origin: tuple[float, float] = (0.0, 0.0)
    angle_deg: float = 0.0
    notes: tuple[str, ...] = field(default=(), compare=False)

    @property
    def z_top(self) -> float:
        return max(s.z1 for s in self.slabs)

    @property
    def z_bottom(self) -> float:
        return min(s.z0 for s in self.slabs)

    def key(self) -> str:
        """A fingerprint of everything that decides the result (rounded to
        0.1 um, so that it does not turn on floating-point noise)."""
        def r(v):
            if isinstance(v, float):
                return round(v, 4) + 0.0
            if isinstance(v, (list, tuple)):
                return [r(x) for x in v]
            return v

        def shape(g: BaseGeometry):
            polys = getattr(g, "geoms", [g])
            return sorted([r([list(q.exterior.coords)] + [list(h.coords) for h in q.interiors])
                           for q in polys if not q.is_empty], key=repr)
        doc = {
            "v": MODEL_VERSION, "box": r(self.box),
            "slabs": [r((s.z0, s.z1, s.dk, s.df)) for s in self.slabs],
            "sheets": [[s.layer_id, r(s.z), r(s.thickness_mm), shape(s.shape.normalize())]
                       for s in self.sheets],
            "barrels": sorted(r((b.x, b.y, b.radius, b.z0, b.z1)) for b in self.barrels),
            "ports": [[type(p).__name__, *(r(getattr(p, k)) for k in p.__dataclass_fields__)]
                      for p in self.ports],
            "f": self.f_max_hz, "ref": r(self.ref_mm), "loss": self.losses, "sigma": self.sigma,
        }
        return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:20]
