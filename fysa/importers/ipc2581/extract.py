"""IPC-2581 XML -> :class:`~fysa.importers.altium.extract.ExtractedProject`.

IPC-2581 coordinates are y-up with counter-clockwise angles, FYSA's own
frame, so nothing is mirrored here. Lengths are in the unit the file's
``CadHeader`` (and each dictionary) names and are converted to millimetres.
This module follows the shape of :mod:`fysa.importers.allegro.extract`.

Sources for the element and attribute names used here: the IPC-2581
consortium's XSD schemas for revisions B1 and C, a revision C file written by
Allegro 17.4 (the consortium's "testcase 3"), and the source of KiCad's
IPC-2581 exporter (``pcbnew/pcb_io/ipc2581``), read for the structure it
writes. The standard's text was not available, so where the schema does not
settle a meaning the choice made here is marked "assumed".

What maps where:

* **copper layers**: ``Layer`` elements whose ``layerFunction`` is
  ``CONDUCTOR``, ``SIGNAL``, ``PLANE`` or ``MIXED``, in ``Stackup`` order when
  the file has one, else in file order -> layer ids ``1`` (top), ``2..31``
  (inner), ``32`` (bottom). More than 32 copper layers are refused;
* **stack-up**: each ``StackupLayer`` thickness, with Dk and Df from the
  ``Spec`` it names (``Dielectric`` ``DIELECTRIC_CONSTANT`` /
  ``LOSS_TANGENT``). A file with no usable ``Stackup`` gets FYSA's default
  stack-up and a note;
* ``Line`` / ``Arc`` / ``Polyline`` on a copper layer -> :class:`RawTrack` /
  :class:`RawArc`;
* ``Contour`` (a ``Polygon`` with ``Cutout`` holes) and filled shapes ->
  :class:`RawShapeBasedRegion`, arcs turned into points;
* ``Pad`` + ``Hole``: a drilled ``Hole`` with the pads at its place is a
  :class:`RawVia` (plating ``VIA``, or a set marked ``padUsage="VIA"``) with
  the drill layer's ``Span`` as its layer span, or a through-hole
  :class:`RawPad`; a pad with no hole is a surface pad; an unplated hole is a
  :class:`RawHole`. Back-drill ``Spec`` entries shorten a via's span;
* ``LogicalNet`` / ``PhyNet`` names and each ``Set``'s ``net`` -> nets;
* ``Component`` -> :class:`RawPcbComponent`, with the ``Bom`` item's
  characteristics and the component's own attributes as parameters; pins
  come from each pad's ``PinRef``;
* ``Profile`` -> the board outline and its cut-outs.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fysa.importers.altium.extract import (
    NO_NET,
    NO_POLYGON,
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
    ExtractedProject,
    Pt2D,
    RawArc,
    RawHole,
    RawNet,
    RawPad,
    RawPcbComponent,
    RawRegion,
    RawRegionVertex,
    RawShapeBasedRegion,
    RawStackPly,
    RawStackupLayer,
    RawTrack,
    RawVia,
)
from fysa.importers.ipc2581.reader import Node, XmlRefused, read_xml
from fysa.limits import MAX_ARC_STEPS, MAX_SLOT_STAMPS

log = logging.getLogger(__name__)

LAYER_ID_TOP: int = 1
LAYER_ID_BOTTOM: int = 32
MULTI_LAYER_PAD_LAYER_ID: int = 74
MAX_COPPER_LAYERS: int = 32

# FYSA pad shape codes (fysa.geometry.altium_geometry).
_SHAPE_CIRCLE = 1
_SHAPE_RECT = 2
_SHAPE_OCTAGON = 3
_SHAPE_ROUNDRECT = 4

#: Chord error when arcs and circles are turned into points (mm), as the
#: Allegro importer uses.
ARC_ERROR_MM: float = 0.005

# FYSA's default stack-up (as the Allegro importer's): 1 oz copper, 1.6 mm board.
DEFAULT_COPPER_MM: float = 0.035
DEFAULT_BOARD_THICKNESS_MM: float = 1.6

#: How the load note about a defaulted stack-up starts; readiness looks for it.
STACKUP_DEFAULT_NOTE = "IPC-2581: FYSA's default stack-up is used"

#: millimetres per file unit (the schema's ``unitsType``).
_UNIT_MM = {"MILLIMETER": 1.0, "MICRON": 0.001, "INCH": 25.4}

#: ``layerFunction`` values read as copper, as dielectric and as solder mask
#: (the schema's ``layerFunctionType``). ``DIELCOVERLAY`` outside the outer
#: copper is a flex board's cover layer and is read as its solder mask.
_COPPER_FUNCTIONS = frozenset({"CONDUCTOR", "SIGNAL", "PLANE", "MIXED"})
_DIELECTRIC_FUNCTIONS = frozenset({"DIELBASE", "DIELCORE", "DIELPREG", "DIELADHV",
                                   "DIELBONDPLY", "DIELCOVERLAY"})
_DRILL_FUNCTIONS = frozenset({"DRILL", "ROUT"})

REVISIONS_KNOWN = frozenset({"A", "B", "B1", "C"})


class Ipc2581ImportError(ValueError):
    """The file cannot be imported: it is not IPC-2581, it has no board
    data, or it has more copper layers than FYSA models."""


def layer_id_of(index: int, count: int) -> int:
    """FYSA layer id of copper layer *index* (0 = top) of *count*."""
    if index <= 0:
        return LAYER_ID_TOP
    if index >= count - 1:
        return LAYER_ID_BOTTOM
    return index + 1


# --- numbers and attributes -----------------------------------------------------

def _f(node: Node | None, name: str, default: float = 0.0) -> float:
    """Attribute *name* as a finite number, else *default*."""
    if node is None:
        return default
    try:
        v = float(node.a[name])
    except (KeyError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _true(node: Node, name: str, default: bool = False) -> bool:
    v = node.a.get(name)
    return default if v is None else v.strip().lower() in ("true", "1")


def _unit_mm(node: Node | None, default: float) -> float:
    if node is None:
        return default
    return _UNIT_MM.get(node.get("units").strip().upper(), default)


# --- geometry -----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Place:
    """Where a shape or feature goes (an ``Xform`` and a ``Location``):
    turned counter-clockwise by ``rot_deg``, then mirrored (x negated), then
    moved.

    The schema names the attributes but not their order. The order here is
    the one that puts the pads of the mirrored, rotated part in the public
    Allegro test file (U11, bottom side, 82.601 degrees) square to their
    rows; mirroring first does not. Those pads are rectangles, which look
    the same mirrored in x or in y, so which axis the mirror negates is
    assumed."""
    dx: float = 0.0
    dy: float = 0.0
    rot_deg: float = 0.0
    mirror: bool = False

    def pt(self, x: float, y: float) -> tuple[float, float]:
        if self.rot_deg:
            a = math.radians(self.rot_deg)
            c, s = math.cos(a), math.sin(a)
            x, y = x * c - y * s, x * s + y * c
        if self.mirror:
            x = -x
        return x + self.dx, y + self.dy

    def of(self, shape: _Shape) -> _Place:
        """This placement with the shape's own turn and mirror applied
        first (a dictionary shape can carry an ``Xform`` of its own)."""
        if not shape.rot_deg and not shape.mirror:
            return self
        return _Place(self.dx, self.dy,
                      shape.rot_deg + (-self.rot_deg if shape.mirror else self.rot_deg),
                      self.mirror != shape.mirror)

    @property
    def axis_deg(self) -> float:
        """The turn of a shape that looks the same mirrored (FYSA's pad
        shapes): a mirror turns its angle the other way."""
        return -self.rot_deg if self.mirror else self.rot_deg


def _placements(parent: Node, unit: float) -> list[_Place]:
    """The placements an element's ``Xform`` and ``Location`` children give:
    one for each ``Location`` (revision B lets a ``Features`` repeat its
    feature at several), and one at the origin when it has none. An
    ``Xform`` offset is added to the location (assumed)."""
    xf = parent.child("Xform")
    rot = _f(xf, "rotation")
    mirror = xf is not None and _true(xf, "mirror")
    locs = list(parent.children("Location")) or [None]
    return [_Place((_f(loc, "x") + _f(xf, "xOffset")) * unit,
                   (_f(loc, "y") + _f(xf, "yOffset")) * unit, rot, mirror) for loc in locs]


def _placement(parent: Node, unit: float) -> _Place:
    return _placements(parent, unit)[0]


# A path is a list of steps in millimetres: ("M", x, y) to start,
# ("L", x, y) for a straight step, ("A", x, y, cx, cy, clockwise) for an arc.
_Step = tuple


def _poly_steps(node: Node, unit: float) -> list[_Step]:
    """The path of a ``Polygon`` / ``Polyline`` / ``Cutout`` element."""
    out: list[_Step] = []
    for k in node.kids:
        if k.tag == "PolyBegin":
            out.append(("M", _f(k, "x") * unit, _f(k, "y") * unit))
        elif k.tag == "PolyStepSegment":
            out.append(("L", _f(k, "x") * unit, _f(k, "y") * unit))
        elif k.tag == "PolyStepCurve":
            out.append(("A", _f(k, "x") * unit, _f(k, "y") * unit, _f(k, "centerX") * unit,
                        _f(k, "centerY") * unit, _true(k, "clockwise")))
    return out if out and out[0][0] == "M" else []


def _placed(steps: list[_Step], pl: _Place) -> list[_Step]:
    out: list[_Step] = []
    for s in steps:
        x, y = pl.pt(s[1], s[2])
        if s[0] == "A":
            cx, cy = pl.pt(s[3], s[4])
            out.append(("A", x, y, cx, cy, s[5] != pl.mirror))
        else:
            out.append((s[0], x, y))
    return out


def _arc_sweep(x0, y0, x1, y1, cx, cy, clockwise) -> tuple[float, float, float]:
    """``(radius, start angle, signed sweep)`` in radians of an arc; a start
    and end at the same point is a full circle."""
    r = math.hypot(x0 - cx, y0 - cy)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if math.hypot(x1 - x0, y1 - y0) < 1e-9:
        sweep = 2.0 * math.pi
    else:
        sweep = (a0 - a1) if clockwise else (a1 - a0)
        sweep %= 2.0 * math.pi
    return r, a0, -sweep if clockwise else sweep


def _arc_points(x0, y0, x1, y1, cx, cy, clockwise) -> list[tuple[float, float]]:
    """Points along an arc after its start, ending exactly on its end."""
    r, a0, sweep = _arc_sweep(x0, y0, x1, y1, cx, cy, clockwise)
    if r <= ARC_ERROR_MM:
        return [(x1, y1)]
    step = 2.0 * math.acos(max(-1.0, 1.0 - ARC_ERROR_MM / r))
    n = max(2, min(MAX_ARC_STEPS, int(math.ceil(abs(sweep) / step))))
    pts = [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
           for k in range(1, n)]
    pts.append((x1, y1))
    return pts


def _points(steps: list[_Step]) -> list[tuple[float, float]]:
    """A path as points, arcs turned into chords; a closing point that
    repeats the first is dropped."""
    pts: list[tuple[float, float]] = []
    for s in steps:
        if s[0] == "A" and pts:
            pts.extend(_arc_points(pts[-1][0], pts[-1][1], s[1], s[2], s[3], s[4], s[5]))
        else:
            pts.append((s[1], s[2]))
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9:
        pts.pop()
    return pts


def _circle_steps(d: float) -> list[_Step]:
    r = d / 2.0
    return [("M", r, 0.0), ("A", -r, 0.0, 0.0, 0.0, False), ("A", r, 0.0, 0.0, 0.0, False)]


def _corner_rect_steps(w: float, h: float, cut: float, round_: bool,
                       corners: Sequence[bool]) -> list[_Step]:
    """A rectangle whose corners (upper right, upper left, lower left, lower
    right) are rounded or chamfered by *cut* where the flag is set."""
    hw, hh = w / 2.0, h / 2.0
    cut = max(0.0, min(cut, hw, hh))
    ur, ul, ll, lr = (cut if c else 0.0 for c in corners)
    out: list[_Step] = [("M", hw, -hh + lr)]

    def corner(c: float, x: float, y: float, cx: float, cy: float) -> None:
        if c > 0.0 and round_:
            out.append(("A", x, y, cx, cy, False))
        elif c > 0.0:
            out.append(("L", x, y))

    out.append(("L", hw, hh - ur))
    corner(ur, hw - ur, hh, hw - ur, hh - ur)
    out.append(("L", -hw + ul, hh))
    corner(ul, -hw, hh - ul, -hw + ul, hh - ul)
    out.append(("L", -hw, -hh + ll))
    corner(ll, -hw + ll, -hh, -hw + ll, -hh + ll)
    out.append(("L", hw - lr, -hh))
    corner(lr, hw, -hh + lr, hw - lr, -hh + lr)
    return out


def _regular_steps(sides: int, across_flats: float) -> list[_Step]:
    """A regular polygon with a flat side at the bottom."""
    r = across_flats / 2.0 / math.cos(math.pi / sides)
    a0 = -math.pi / 2.0 + math.pi / sides
    pts = [(r * math.cos(a0 + 2.0 * math.pi * k / sides),
            r * math.sin(a0 + 2.0 * math.pi * k / sides)) for k in range(sides)]
    return [("M", *pts[0])] + [("L", *p) for p in pts[1:]]


@dataclass(frozen=True, slots=True)
class _Shape:
    """A primitive in millimetres about its own origin. ``kind`` is
    ``circle``, ``rect``, ``roundrect``, ``oval``, ``octagon`` or ``poly``;
    ``steps`` is always its outline and ``holes`` its cut-outs. ``line_mm``
    is set for a hollow shape drawn as a line of that width. ``rot_deg`` and
    ``mirror`` are the shape's own ``Xform`` (revision B allows one inside a
    primitive, and Allegro writes them in revision C files too)."""
    kind: str
    w: float
    h: float
    corner: float
    steps: tuple[_Step, ...]
    holes: tuple[tuple[_Step, ...], ...] = ()
    line_mm: float | None = None
    rot_deg: float = 0.0
    mirror: bool = False


def _bounds(steps) -> tuple[float, float]:
    pts = _points(list(steps))
    if not pts:
        return 0.0, 0.0
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return max(xs) - min(xs), max(ys) - min(ys)


def _poly_shape(steps: list[_Step], holes=(), line_mm: float | None = None) -> _Shape | None:
    if len(_points(steps)) < 3:
        return None
    w, h = _bounds(steps)
    return _Shape("poly", w, h, 0.0, tuple(steps), tuple(tuple(x) for x in holes), line_mm)


# --- the dictionaries ---------------------------------------------------------------

@dataclass
class _Dicts:
    """The ``Content`` dictionaries: shapes by id, line widths, fills."""
    standard: dict[str, tuple[Node, float]] = field(default_factory=dict)
    user: dict[str, tuple[Node, float]] = field(default_factory=dict)
    line_mm: dict[str, float] = field(default_factory=dict)
    hollow_fill: set[str] = field(default_factory=set)
    notes: set[str] = field(default_factory=set)
    _shapes: dict[str, _Shape | None] = field(default_factory=dict)

    @classmethod
    def read(cls, content: Node | None, unit: float) -> _Dicts:
        d = cls()
        if content is None:
            return d
        for dn in content.children("DictionaryStandard"):
            u = _unit_mm(dn, unit)
            for e in dn.children("EntryStandard"):
                if e.kids:
                    d.standard[e.get("id")] = (e.kids[0], u)
        for dn in content.children("DictionaryUser"):
            u = _unit_mm(dn, unit)
            for e in dn.children("EntryUser"):
                if e.kids:
                    d.user[e.get("id")] = (e.kids[0], u)
        for dn in content.children("DictionaryLineDesc"):
            u = _unit_mm(dn, unit)
            for e in dn.children("EntryLineDesc"):
                d.line_mm[e.get("id")] = _f(e.child("LineDesc"), "lineWidth") * u
        for dn in content.children("DictionaryFillDesc"):
            for e in dn.children("EntryFillDesc"):
                if _is_hollow(e.child("FillDesc")):
                    d.hollow_fill.add(e.get("id"))
        return d

    def width(self, node: Node, unit: float) -> float | None:
        """The line width an element's ``LineDesc`` / ``LineDescRef`` gives,
        in mm; ``None`` when it has neither."""
        ld = node.child("LineDesc")
        if ld is not None:
            return _f(ld, "lineWidth") * unit
        ref = node.child("LineDescRef")
        if ref is not None:
            return self.line_mm.get(ref.get("id"))
        return None

    def hollow(self, node: Node) -> bool:
        """True when the element is drawn as an outline, not filled."""
        if _is_hollow(node.child("FillDesc")):
            return True
        ref = node.child("FillDescRef")
        return ref is not None and ref.get("id") in self.hollow_fill

    def shape_ref(self, ref: Node) -> _Shape | None:
        """The shape a ``StandardPrimitiveRef`` names."""
        key = ref.get("id")
        if key not in self._shapes:
            entry = self.standard.get(key)
            self._shapes[key] = self.shape(entry[0], entry[1]) if entry else None
            if entry is None:
                self.notes.add(f"shape {key!r} is not in the file's dictionary")
        return self._shapes[key]

    def shape(self, node: Node, unit: float) -> _Shape | None:
        """A primitive element as a :class:`_Shape`; ``None`` for one FYSA
        does not draw."""
        t = node.tag
        w, h = _f(node, "width") * unit, _f(node, "height") * unit
        # A hollow shape is its outline drawn with the line width it gives
        # (no copper at all when it gives none).
        line = (self.width(node, unit) or 0.0) if self.hollow(node) else None
        made: _Shape | None = None
        if t == "Circle":
            d = _f(node, "diameter") * unit
            made = _Shape("circle", d, d, 0.0, tuple(_circle_steps(d)))
        elif t == "RectCenter":
            made = _Shape("rect", w, h, 0.0,
                          tuple(_corner_rect_steps(w, h, 0.0, False, (False,) * 4)))
        elif t in ("RectRound", "RectCham"):
            names = ("upperRight", "upperLeft", "lowerLeft", "lowerRight")
            given = [n for n in names if n in node.a]
            flags = tuple(_true(node, n) for n in names) if given else (True,) * 4
            cut = _f(node, "radius" if t == "RectRound" else "chamfer") * unit
            steps = _corner_rect_steps(w, h, cut, t == "RectRound", flags)
            if t == "RectRound" and all(flags):
                made = _Shape("roundrect", w, h, min(cut, w / 2.0, h / 2.0), tuple(steps))
            elif cut <= 0.0 or not any(flags):
                made = _Shape("rect", w, h, 0.0, tuple(steps))
            else:
                made = _Shape("poly", w, h, 0.0, tuple(steps))
        elif t == "Oval":
            r = min(w, h) / 2.0
            made = _Shape("oval", w, h, r, tuple(_corner_rect_steps(w, h, r, True, (True,) * 4)))
        elif t == "Octagon":
            # Assumed: "length" is the distance across the flats.
            d = _f(node, "length") * unit
            made = _Shape("octagon", d, d, 0.0, tuple(_regular_steps(8, d)))
        elif t == "Hexagon":
            # Assumed: "length" is the distance across the flats.
            d = _f(node, "length") * unit
            made = _poly_shape(_regular_steps(6, d))
        elif t == "Diamond":
            made = _poly_shape([("M", w / 2, 0.0), ("L", 0.0, h / 2), ("L", -w / 2, 0.0),
                                ("L", 0.0, -h / 2)])
        elif t == "Ellipse":
            n = 72
            pts = [(w / 2 * math.cos(2 * math.pi * k / n), h / 2 * math.sin(2 * math.pi * k / n))
                   for k in range(n)]
            made = _poly_shape([("M", *pts[0])] + [("L", *p) for p in pts[1:]])
        elif t == "Triangle":
            # Assumed: an isosceles triangle centred on its bounding box.
            b = _f(node, "base") * unit
            made = _poly_shape([("M", -b / 2, -h / 2), ("L", b / 2, -h / 2), ("L", 0.0, h / 2)])
        elif t == "RectCorner":
            x0, y0 = _f(node, "lowerLeftX") * unit, _f(node, "lowerLeftY") * unit
            x1, y1 = _f(node, "upperRightX") * unit, _f(node, "upperRightY") * unit
            made = _poly_shape([("M", x0, y0), ("L", x1, y0), ("L", x1, y1), ("L", x0, y1)])
        elif t in ("Donut", "Thermal"):
            # Read as a round ring. A thermal's spoke gaps and the square,
            # hexagon and octagon ring shapes are not drawn.
            outer, inner = _f(node, "outerDiameter") * unit, _f(node, "innerDiameter") * unit
            self.notes.add(f"{t} shapes are read as round rings")
            made = _poly_shape(_circle_steps(outer),
                               [_circle_steps(inner)] if 0.0 < inner < outer else [])
        elif t == "Contour":
            poly = node.child("Polygon")
            if poly is not None:
                made = _poly_shape(_poly_steps(poly, unit),
                                   [_poly_steps(c, unit) for c in node.children("Cutout")])
                if made is not None and self.hollow(poly):
                    line = self.width(poly, unit) or 0.0
        elif t == "Polygon":
            made = _poly_shape(_poly_steps(node, unit))
        else:
            self.notes.add(f"{t} shapes are not read")
        if made is None or (made.w <= 0.0 and made.h <= 0.0):
            return None
        xf = node.child("Xform")
        if line is not None or xf is not None:
            made = _Shape(made.kind, made.w, made.h, made.corner, made.steps, made.holes, line,
                          _f(xf, "rotation"), xf is not None and _true(xf, "mirror"))
        return made


def _is_hollow(fill: Node | None) -> bool:
    return fill is not None and fill.get("fillProperty").upper() in ("HOLLOW", "VOID")


def _pad_record_shape(shape: _Shape) -> tuple[int, float, float, int, bool]:
    """``(fysa shape, width, height, corner %, exact)`` for a pad shape.

    ``exact`` is False when FYSA's pad shapes can't draw the outline: the
    record is then a small rectangle inside it, and the caller adds the
    outline as copper (as the Allegro and KiCad importers do)."""
    k, w, h = shape.kind, shape.w, shape.h
    if k in ("circle", "oval"):
        return _SHAPE_CIRCLE, w, h, 0, True
    if k == "rect":
        return _SHAPE_RECT, w, h, 0, True
    if k == "octagon":
        return _SHAPE_OCTAGON, w, h, 0, True
    if k == "roundrect":
        half = min(w, h) / 2.0
        pct = int(round(max(0.0, min(100.0, 100.0 * shape.corner / half)))) if half > 0 else 0
        return _SHAPE_ROUNDRECT, w, h, pct, True
    s = max(min(w, h) / 4.0, 1e-3)
    return _SHAPE_RECT, s, s, 0, False


# --- the records gathered from the layer features ---------------------------------------

@dataclass(slots=True)
class _PadRec:
    layer: int                 # copper index, 0 = top
    x: float
    y: float
    shape: _Shape
    place: _Place
    net: int
    padstack: str
    component: str
    pin: str
    is_via: bool
    used: bool = False


@dataclass(slots=True)
class _HoleRec:
    x: float
    y: float
    diameter: float
    plating: str               # PLATED, NONPLATED, VIA, VIA_CAPPED
    first: int                 # copper index of the span's top layer
    last: int
    net: int
    padstack: str
    specs: tuple[str, ...] = ()
    slot_length: float = 0.0   # > 0 for a slot: its long axis, ``diameter`` its width
    slot_angle_deg: float = 0.0


def _key(x: float, y: float) -> tuple[float, float]:
    return round(x, 3) + 0.0, round(y, 3) + 0.0


class _Reader:
    """Walks one ``Step`` and gathers FYSA's records."""

    def __init__(self, root: Node, path: Path) -> None:
        self.path = path
        self.notes: list[str] = []
        self.counts: dict[str, int] = {}
        ecad = root.child("Ecad")
        cad = ecad.child("CadData") if ecad is not None else None
        if ecad is None or cad is None:
            raise Ipc2581ImportError(
                f"{path.name} has no board data (no Ecad / CadData section). An IPC-2581 "
                "file written for a bill of materials only cannot be opened as a board.")
        self.header = ecad.child("CadHeader")
        self.unit = _unit_mm(self.header, 0.0)
        if self.unit <= 0.0:
            raise Ipc2581ImportError(
                f"{path.name} does not say which unit it uses (CadHeader units).")
        self.cad = cad
        self.dicts = _Dicts.read(root.child("Content"), self.unit)
        self.specs = {s.get("name"): s for s in (self.header.children("Spec")
                                                 if self.header is not None else ())}
        self.layers = {la.get("name"): la for la in cad.children("Layer")}
        steps = list(cad.children("Step"))
        if not steps:
            raise Ipc2581ImportError(f"{path.name} has no Step (no board) in its CadData.")
        self.step = self._pick_step(root, steps)
        if len(steps) > 1:
            self.notes.append(
                f"IPC-2581: the file holds {len(steps)} steps; FYSA reads "
                f"{self.step.get('name')!r} (a panel's other boards are not read).")

        self.stack_plies, self.copper_names, stack_note = self._stackup()
        n = len(self.copper_names)
        if n == 0:
            raise Ipc2581ImportError(f"{path.name} has no copper layers.")
        if n > MAX_COPPER_LAYERS:
            raise Ipc2581ImportError(
                f"{path.name} has {n} copper layers; FYSA models up to {MAX_COPPER_LAYERS}.")
        self.index = {name: i for i, name in enumerate(self.copper_names)}
        self.lid = [layer_id_of(i, n) for i in range(n)]
        if stack_note:
            self.notes.append(stack_note)

        self.net_index: dict[str, int] = {}
        self.tracks: list[RawTrack] = []
        self.arcs: list[RawArc] = []
        self.regions: list[RawShapeBasedRegion] = []
        self.pads: list[_PadRec] = []
        self.holes: list[_HoleRec] = []

    # ---- which step ------------------------------------------------------------

    @staticmethod
    def _pick_step(root: Node, steps: list[Node]) -> Node:
        """The step the file's ``Content`` names first, else the first."""
        content = root.child("Content")
        by_name = {s.get("name"): s for s in steps}
        for ref in (content.children("StepRef") if content is not None else ()):
            if ref.get("name") in by_name:
                return by_name[ref.get("name")]
        return steps[0]

    def _count(self, what: str) -> None:
        self.counts[what] = self.counts.get(what, 0) + 1

    # ---- stack-up ---------------------------------------------------------------

    def _is_copper(self, name: str) -> bool:
        la = self.layers.get(name)
        return la is not None and la.get("layerFunction").upper() in _COPPER_FUNCTIONS

    def _stack_rows(self) -> list[Node]:
        """The ``StackupLayer`` rows top to bottom, groups flattened."""
        stackup = self.cad.child("Stackup")
        if stackup is None:
            return []
        groups = {g.get("name"): g for g in stackup.children("StackupGroup")}
        nested = {r.get("layerOrGroupRef") for g in groups.values()
                  for r in g.children("StackupLayer")} & set(groups)

        def rows_of(group: Node, seen: frozenset[str]) -> list[Node]:
            rows = list(group.children("StackupLayer"))
            if rows and all("sequence" in r.a for r in rows):
                rows.sort(key=lambda r: _f(r, "sequence"))
            out: list[Node] = []
            for r in rows:
                ref = r.get("layerOrGroupRef")
                if ref in groups and ref not in self.layers and ref not in seen:
                    out.extend(rows_of(groups[ref], seen | {ref}))
                else:
                    out.append(r)
            return out

        out: list[Node] = []
        for name, g in groups.items():
            if name not in nested:
                out.extend(rows_of(g, frozenset({name})))
        return out

    def _dk_df(self, row: Node, layer: Node | None) -> tuple[float | None, float | None]:
        """Dk and Df from the ``Spec`` entries a stack-up row (or its layer)
        names. A Dk of 1 or less and a Df of 0 are read as "not stated"
        (FYSA's choice: KiCad's exporter treats a solder mask's values that
        way, and no laminate has either), so the checklist asks for them."""
        dk = df = None
        refs = [r.get("id") for r in row.children("SpecRef")]
        refs += [r.get("id") for r in (layer.children("SpecRef") if layer is not None else ())]
        for ref in refs:
            spec = self.specs.get(ref)
            for d in (spec.walk("Dielectric") if spec is not None else ()):
                v = _f(d.child("Property"), "value", -1.0)
                kind = d.get("type").upper()
                if kind == "DIELECTRIC_CONSTANT" and dk is None and v > 1.0:
                    dk = v
                elif kind == "LOSS_TANGENT" and df is None and v > 0.0:
                    df = v
        return dk, df

    def _stackup(self) -> tuple[tuple[RawStackPly, ...], list[str], str]:
        """``(plies, copper layer names top to bottom, note)``. The plies
        are empty, and the note says why, when the file's stack-up cannot
        be used and the default one stands in."""
        file_copper = [n for n in self.layers if self._is_copper(n)]
        rows = self._stack_rows()
        plies: list[RawStackPly] = []
        order: list[str] = []
        names: set[str] = set()
        why = "" if rows else "the file has no Stackup section"
        for row in rows:
            name = row.get("layerOrGroupRef")
            la = self.layers.get(name)
            fn = la.get("layerFunction").upper() if la is not None else ""
            mm = _f(row, "thickness") * self.unit
            if fn in _COPPER_FUNCTIONS:
                if name in order:
                    continue
                order.append(name)
                names.add(name)
                if mm <= 0.0:
                    why = why or f"copper layer {name} has no thickness"
                plies.append(RawStackPly(name=name, kind=STACK_PLY_COPPER, thickness_mm=mm))
            elif fn in _DIELECTRIC_FUNCTIONS or fn == "SOLDERMASK":
                if mm <= 0.0:
                    continue
                unique = name
                k = 2
                while unique in names:
                    unique, k = f"{name} ({k})", k + 1
                names.add(unique)
                dk, df = self._dk_df(row, la)
                plies.append(RawStackPly(name=unique, kind=STACK_PLY_DIELECTRIC if
                                         fn != "SOLDERMASK" else STACK_PLY_SOLDERMASK,
                                         thickness_mm=mm, dk=dk, df=df))
        if not why and set(order) != set(file_copper):
            why = "its Stackup does not list every copper layer"
        cu = [i for i, p in enumerate(plies) if p.kind == STACK_PLY_COPPER]
        if not why:
            for a, b in zip(cu, cu[1:], strict=False):
                if sum(p.thickness_mm for p in plies[a + 1:b]) <= 0.0:
                    why = (f"no dielectric thickness between {plies[a].name} and "
                           f"{plies[b].name}")
                    break
        if why:
            order = order if set(order) == set(file_copper) else file_copper
            return (), order, (
                f"{STACKUP_DEFAULT_NOTE} (1 oz copper, 1.6 mm board): {why}. Check it on "
                "the Stackup tab.")
        # A cover layer outside the outer copper is the board's solder mask.
        for i, p in enumerate(plies):
            la = self.layers.get(p.name)
            outside = i < cu[0] or i > cu[-1]
            if outside and la is not None and la.get("layerFunction").upper() == "DIELCOVERLAY":
                plies[i] = RawStackPly(name=p.name, kind=STACK_PLY_SOLDERMASK,
                                       thickness_mm=p.thickness_mm, dk=p.dk, df=p.df)
        n = len(order)
        ids = {name: layer_id_of(i, n) for i, name in enumerate(order)}
        plies = [RawStackPly(name=p.name, kind=p.kind, thickness_mm=p.thickness_mm,
                             layer_id=ids[p.name]) if p.kind == STACK_PLY_COPPER else p
                 for p in plies]
        return tuple(plies), order, ""

    # ---- nets ---------------------------------------------------------------------

    def net(self, name: str | None) -> int:
        name = (name or "").strip()
        if not name:
            return NO_NET
        if name not in self.net_index:
            self.net_index[name] = len(self.net_index)
        return self.net_index[name]

    # ---- copper features ----------------------------------------------------------

    def _track(self, x0, y0, x1, y1, width, layer_id, net) -> None:
        if math.hypot(x1 - x0, y1 - y0) < 1e-9:
            return
        self.tracks.append(RawTrack(
            a=Pt2D(x0, y0), b=Pt2D(x1, y1), width_mm=width, layer_id=layer_id,
            net_index=net, polygon_index=NO_POLYGON, is_polygon_outline=False,
            component_index=-1, is_keepout=False))

    def _line_records(self, steps: list[_Step], width: float | None, layer_id: int,
                      net: int, close: bool = False) -> None:
        """A path drawn with a round pen of *width* as tracks and arcs."""
        if not steps:
            return
        if not width or width <= 0.0:
            self._count("lines with no width")
            return
        if close and (steps[-1][1], steps[-1][2]) != (steps[0][1], steps[0][2]):
            steps = [*steps, ("L", steps[0][1], steps[0][2])]
        x0, y0 = steps[0][1], steps[0][2]
        for s in steps[1:]:
            x1, y1 = s[1], s[2]
            if s[0] == "A":
                r, a0, sweep = _arc_sweep(x0, y0, x1, y1, s[3], s[4], s[5])
                if r > 1e-9:
                    start, end = (a0, a0 + sweep) if sweep >= 0 else (a0 + sweep, a0)
                    self.arcs.append(RawArc(
                        center=Pt2D(s[3], s[4]), radius_mm=r,
                        start_angle_deg=math.degrees(start), end_angle_deg=math.degrees(end),
                        width_mm=width, layer_id=layer_id, net_index=net, is_keepout=False))
            else:
                self._track(x0, y0, x1, y1, width, layer_id, net)
            x0, y0 = x1, y1

    def _region(self, steps, holes, layer_id: int, net: int) -> None:
        pts = _points(list(steps))
        if len(pts) < 3:
            return
        rings = [_points(list(h)) for h in holes]
        self.regions.append(RawShapeBasedRegion(
            outline=tuple(RawRegionVertex(pos=Pt2D(*p)) for p in pts),
            holes=tuple(tuple(Pt2D(*p) for p in r) for r in rings if len(r) >= 3),
            layer_id=layer_id, net_index=net, kind=0, is_polygon_outline=False,
            is_keepout=False, is_board_cutout=False))

    def _shape_copper(self, shape: _Shape, pl: _Place, layer_id: int, net: int) -> None:
        pl = pl.of(shape)
        steps = _placed(list(shape.steps), pl)
        if shape.line_mm is not None:
            self._line_records(steps, shape.line_mm, layer_id, net, close=True)
        else:
            self._region(steps, [_placed(list(h), pl) for h in shape.holes], layer_id, net)

    def _feature(self, node: Node, unit: float, pl: _Place, layer_id: int, net: int,
                 depth: int = 0) -> None:
        """One feature of a copper layer as copper."""
        t = node.tag
        if t == "Line":
            steps = [("M", _f(node, "startX") * unit, _f(node, "startY") * unit),
                     ("L", _f(node, "endX") * unit, _f(node, "endY") * unit)]
            self._line_records(_placed(steps, pl), self.dicts.width(node, unit), layer_id, net)
        elif t == "Arc":
            steps = [("M", _f(node, "startX") * unit, _f(node, "startY") * unit),
                     ("A", _f(node, "endX") * unit, _f(node, "endY") * unit,
                      _f(node, "centerX") * unit, _f(node, "centerY") * unit,
                      _true(node, "clockwise"))]
            self._line_records(_placed(steps, pl), self.dicts.width(node, unit), layer_id, net)
        elif t == "Polyline":
            self._line_records(_placed(_poly_steps(node, unit), pl),
                               self.dicts.width(node, unit), layer_id, net)
        elif t == "UserSpecial":
            if depth < 8:
                for k in node.kids:
                    self._feature(k, unit, pl, layer_id, net, depth + 1)
        elif t == "UserPrimitiveRef":
            entry = self.dicts.user.get(node.get("id"))
            if entry is not None and depth < 8:
                self._feature(entry[0], entry[1], pl, layer_id, net, depth + 1)
        elif t == "StandardPrimitiveRef":
            shape = self.dicts.shape_ref(node)
            if shape is not None:
                self._shape_copper(shape, pl, layer_id, net)
        elif t in ("Xform", "Location", "LineDesc", "LineDescRef", "FillDesc", "FillDescRef",
                   "ColorRef", "Color", "NonstandardAttribute"):
            return
        else:
            shape = self.dicts.shape(node, unit)
            if shape is not None:
                self._shape_copper(shape, pl, layer_id, net)

    def _pad_shape(self, pad: Node) -> _Shape | None:
        for k in pad.kids:
            if k.tag == "StandardPrimitiveRef":
                return self.dicts.shape_ref(k)
            if k.tag == "UserPrimitiveRef":
                entry = self.dicts.user.get(k.get("id"))
                return self._user_shape(entry[0], entry[1]) if entry else None
            if k.tag not in ("Xform", "Location", "PinRef"):
                return self.dicts.shape(k, self.unit)
        return None

    def _user_shape(self, special: Node, unit: float) -> _Shape | None:
        """A user shape used as a pad: its first filled outline."""
        for k in special.kids:
            if k.tag in ("Contour", "Polygon"):
                return self.dicts.shape(k, unit)
        return None

    def _copper_set(self, node: Node, layer: int, net: int, component: str, is_via: bool,
                    depth: int = 0) -> None:
        """One ``Set`` of a copper layer (KiCad nests a net's via set inside
        its track set, so sets are walked to any depth)."""
        if "net" in node.a:
            net = self.net(node.get("net"))
        component = node.get("componentRef", component)
        is_via = is_via or node.get("padUsage").upper() == "VIA"
        if node.get("polarity").upper() == "NEGATIVE":
            self._count("negative feature sets (clearances drawn as shapes), not read")
            return
        layer_id = self.lid[layer]
        for k in node.kids:
            if k.tag == "Set" and depth < 8:
                self._copper_set(k, layer, net, component, is_via, depth + 1)
            elif k.tag == "Features":
                for pl in _placements(k, self.unit):
                    for f in k.kids:
                        self._feature(f, self.unit, pl, layer_id, net)
            elif k.tag == "Pad":
                shape = self._pad_shape(k)
                if shape is None:
                    self._count("pads with a shape FYSA does not read")
                    continue
                pl = _placement(k, self.unit).of(shape)
                ref = k.child("PinRef")
                self.pads.append(_PadRec(
                    layer=layer, x=pl.dx, y=pl.dy, shape=shape, place=pl, net=net,
                    padstack=k.get("padstackDefRef"),
                    component=(ref.get("componentRef", component) if ref is not None
                               else ""),
                    pin=ref.get("pin") if ref is not None else "", is_via=is_via))

    # ---- drill layers -------------------------------------------------------------

    def _span(self, layer: Node) -> tuple[int, int]:
        """Copper indices of a drill layer's ``Span``; the whole board when
        it has none or names a layer that is not copper."""
        last = len(self.copper_names) - 1
        span = layer.child("Span")
        if span is None:
            return 0, last
        a = self.index.get(span.get("fromLayer"))
        b = self.index.get(span.get("toLayer"))
        if a is None or b is None:
            return 0, last
        return min(a, b), max(a, b)

    def _drill_set(self, node: Node, span: tuple[int, int], net: int, padstack: str,
                   depth: int = 0) -> None:
        if "net" in node.a:
            net = self.net(node.get("net"))
        padstack = node.get("geometry", padstack)
        for k in node.kids:
            if k.tag == "Set" and depth < 8:
                self._drill_set(k, span, net, padstack, depth + 1)
            elif k.tag == "Hole":
                d = _f(k, "diameter") * self.unit
                if d <= 0.0:
                    continue
                self.holes.append(_HoleRec(
                    x=_f(k, "x") * self.unit, y=_f(k, "y") * self.unit, diameter=d,
                    plating=k.get("platingStatus").upper(), first=span[0], last=span[1],
                    net=net, padstack=padstack,
                    specs=tuple(r.get("id") for r in k.children("SpecRef"))))
            elif k.tag == "SlotCavity":
                self._slot(k, span, net, padstack)

    def _slot(self, node: Node, span: tuple[int, int], net: int, padstack: str) -> None:
        """A routed slot, measured from its outline: the smallest rectangle
        around it gives the slot's length, width and direction."""
        from shapely.geometry import Polygon

        shape: _Shape | None = None
        for k in node.kids:
            if k.tag == "Outline":                    # revision B: the slot's outline
                poly = k.child("Polygon")
                shape = self.dicts.shape(poly, self.unit) if poly is not None else None
            elif k.tag == "StandardPrimitiveRef":
                shape = self.dicts.shape_ref(k)
            elif k.tag not in ("Xform", "Location", "Z_AxisDim", "Fill"):
                shape = self.dicts.shape(k, self.unit)
            if shape is not None:
                break
        if shape is None:
            self._count("slots with an outline FYSA does not read")
            return
        pts = _points(_placed(list(shape.steps), _placement(node, self.unit).of(shape)))
        if len(pts) < 3:
            return
        box = Polygon(pts).minimum_rotated_rectangle
        if box.is_empty or box.geom_type != "Polygon":
            return
        c = list(box.exterior.coords)
        e1 = math.hypot(c[1][0] - c[0][0], c[1][1] - c[0][1])
        e2 = math.hypot(c[2][0] - c[1][0], c[2][1] - c[1][1])
        long_edge = (c[0], c[1]) if e1 >= e2 else (c[1], c[2])
        angle = math.degrees(math.atan2(long_edge[1][1] - long_edge[0][1],
                                        long_edge[1][0] - long_edge[0][0]))
        self.holes.append(_HoleRec(
            x=box.centroid.x, y=box.centroid.y, diameter=min(e1, e2),
            plating=node.get("platingStatus").upper(), first=span[0], last=span[1],
            net=net, padstack=padstack, slot_length=max(e1, e2), slot_angle_deg=angle))

    # ---- the walk -------------------------------------------------------------------

    def read_layers(self) -> None:
        for lf in self.step.children("LayerFeature"):
            name = lf.get("layerRef")
            la = self.layers.get(name)
            fn = la.get("layerFunction").upper() if la is not None else ""
            if name in self.index:
                if la is not None and la.get("polarity").upper() == "NEGATIVE":
                    self.notes.append(
                        f"IPC-2581: layer {name} is drawn negative (its shapes are "
                        "clearances); FYSA does not read negative layers, so it has no "
                        "copper here.")
                    continue
                for s in lf.children("Set"):
                    self._copper_set(s, self.index[name], NO_NET, "", False)
            elif fn in _DRILL_FUNCTIONS and la is not None:
                span = self._span(la)
                for s in lf.children("Set"):
                    self._drill_set(s, span, NO_NET, "")


def _skip(stack: list[Node], tag: str, attrs: dict[str, str]) -> bool:
    """Subtrees never read, dropped while parsing: package drawings, net
    test points, and the features of every layer that is neither copper nor
    drilled (drawings, silkscreen, paste, mask)."""
    if tag in ("Package", "PhyNet", "LogisticHeader", "Avl", "DictionaryColor"):
        return True
    if tag == "LayerFeature" and len(stack) >= 2:
        cad = stack[-2]
        for la in cad.kids:
            if la.tag == "Layer" and la.a.get("name") == attrs.get("layerRef"):
                fn = la.a.get("layerFunction", "").upper()
                return fn not in _COPPER_FUNCTIONS and fn not in _DRILL_FUNCTIONS
        return True
    return False


def read_revision(root: Node) -> str:
    return root.get("revision").strip().upper()


def extract_ipc2581_project(xml_path: str | Path) -> ExtractedProject:
    """Read an IPC-2581 file into an :class:`ExtractedProject`."""
    path = Path(xml_path)
    if not path.is_file():
        raise FileNotFoundError(f"IPC-2581 file not found: {path}")
    try:
        root = read_xml(path, _skip)
    except XmlRefused as e:
        raise Ipc2581ImportError(str(e)) from e
    if root.tag != "IPC-2581":
        raise Ipc2581ImportError(f"{path.name} is not an IPC-2581 file (its root element "
                                 f"is {root.tag!r}).")
    return _project(root, path)


def _default_stackup(names: list[str], lid: list[int]) -> tuple[RawStackupLayer, ...]:
    n = len(names)
    gaps = max(1, n - 1)
    diel = max(0.0, DEFAULT_BOARD_THICKNESS_MM - DEFAULT_COPPER_MM * n) / gaps
    return tuple(RawStackupLayer(
        layer_id=lid[i], name=name, copper_thickness_mm=DEFAULT_COPPER_MM,
        dielectric_thickness_mm=diel if i + 1 < n else 0.0,
        next_layer_id=lid[i + 1] if i + 1 < n else 0, is_plane=False, plane_net_name=None,
        mech_enabled=True) for i, name in enumerate(names))


def _stackup_rows(plies: tuple[RawStackPly, ...]) -> tuple[RawStackupLayer, ...]:
    """FYPA's per-copper-layer rows from the plies: the gap below each
    copper layer, its Dk and Df weighted by thickness."""
    cu = [i for i, p in enumerate(plies) if p.kind == STACK_PLY_COPPER]
    rows = []
    for n, i in enumerate(cu):
        below = plies[i + 1:cu[n + 1]] if n + 1 < len(cu) else ()
        h = sum(p.thickness_mm for p in below)

        def mean(attr: str, below=below, h=h) -> float | None:
            vals = [(getattr(p, attr), p.thickness_mm) for p in below]
            if h <= 0.0 or any(v is None for v, _ in vals):
                return None
            return sum(v * t for v, t in vals) / h

        rows.append(RawStackupLayer(
            layer_id=plies[i].layer_id, name=plies[i].name,
            copper_thickness_mm=plies[i].thickness_mm, dielectric_thickness_mm=h,
            next_layer_id=plies[cu[n + 1]].layer_id if n + 1 < len(cu) else 0,
            is_plane=False, plane_net_name=None, mech_enabled=True,
            dielectric_dk=mean("dk"), dielectric_df=mean("df")))
    return tuple(rows)


def _flat_plies(stackup) -> tuple[RawStackPly, ...]:
    out: list[RawStackPly] = []
    for i, s in enumerate(stackup):
        out.append(RawStackPly(name=s.name, kind=STACK_PLY_COPPER,
                               thickness_mm=s.copper_thickness_mm, layer_id=s.layer_id))
        if i + 1 < len(stackup):
            out.append(RawStackPly(name=f"Dielectric {i + 1}", kind=STACK_PLY_DIELECTRIC,
                                   thickness_mm=s.dielectric_thickness_mm))
    return tuple(out)


def _slot_centres(h: _HoleRec) -> list[Pt2D]:
    """Centres of overlapping bore-sized circles along a slot's long axis
    (as the Allegro and KiCad importers stamp a slot)."""
    half = max(0.0, (h.slot_length - h.diameter) / 2.0)
    a = math.radians(h.slot_angle_deg)
    ux, uy = math.cos(a), math.sin(a)
    step = max(h.diameter / 2.0, 1e-3)
    count = max(2, min(MAX_SLOT_STAMPS, int(math.ceil(2.0 * half / step)) + 1))
    return [Pt2D(h.x + ux * half * (2.0 * k / (count - 1) - 1.0),
                 h.y + uy * half * (2.0 * k / (count - 1) - 1.0)) for k in range(count)]


def _backdrilled_span(r: _Reader, h: _HoleRec) -> tuple[int, int, bool]:
    """A hole's plated span after its back-drill ``Spec`` entries:
    ``(first, last, back-drilled)``. The drill enters at ``START_LAYER`` and
    stops before ``MUST_NOT_CUT_LAYER``, so the barrel left runs from the
    must-not-cut layer to the far end. A back-drill that names no
    must-not-cut layer has no depth FYSA can read and is left alone."""
    first, last, done = h.first, h.last, False
    for ref in h.specs:
        spec = r.specs.get(ref)
        if spec is None:
            continue
        start = keep = None
        for b in spec.children("Backdrill"):
            name = (b.child("Property") or Node("", {})).get("layerOrGroupRef")
            if b.get("type").upper() == "START_LAYER":
                start = r.index.get(name)
            elif b.get("type").upper() == "MUST_NOT_CUT_LAYER":
                keep = r.index.get(name)
        if start is None or keep is None or not first <= keep <= last:
            continue
        if start <= keep:
            first, done = max(first, keep), True
        else:
            last, done = min(last, keep), True
    return first, last, done


def _project(root: Node, path: Path) -> ExtractedProject:
    r = _Reader(root, path)
    revision = read_revision(root)
    if revision not in REVISIONS_KNOWN:
        r.notes.append(f"IPC-2581: the file says revision {revision or '(none)'}, which FYSA "
                       "does not know; it was read as revision C.")
    elif revision == "A":
        r.notes.append("IPC-2581: revision A files were never tested with FYSA (no public "
                       "sample was found); check the board against its source.")
    n = len(r.copper_names)
    lid = r.lid

    # Nets in the order the file lists them, then any a feature alone names.
    for ln in r.step.children("LogicalNet"):
        r.net(ln.get("name"))
    for group in r.step.children("PhyNetGroup"):
        for pn in group.children("PhyNet"):
            r.net(pn.get("name"))
    r.read_layers()

    # --- components -----------------------------------------------------------------
    bom: dict[str, dict[str, str]] = {}
    not_fitted: list[str] = []
    for item in root.walk("BomItem"):
        params: dict[str, str] = {}
        for t in item.walk("Textual"):
            name, value = t.get("textualCharacteristicName"), t.get("textualCharacteristicValue")
            if name and value:
                params[name] = value
        if item.get("OEMDesignNumberRef"):
            params.setdefault("PartNumber", item.get("OEMDesignNumberRef"))
        for ref in item.children("RefDes"):
            bom[ref.get("name")] = params
            if ref.get("populate").strip().lower() == "false":
                not_fitted.append(ref.get("name"))
    components: list[RawPcbComponent] = []
    comp_index: dict[str, int] = {}
    last_name = r.copper_names[-1]
    for c in r.step.children("Component"):
        ref = c.get("refDes")
        if not ref or ref in comp_index:
            continue
        pl = _placement(c, r.unit)
        params = dict(bom.get(ref, {}))
        for at in c.children("NonstandardAttribute"):
            if at.get("name") and at.get("value"):
                params[at.get("name")] = at.get("value")
        layer = r.layers.get(c.get("layerRef"))
        bottom = (c.get("layerRef") == last_name and n > 1) or (
            layer is not None and layer.get("side").upper() == "BOTTOM")
        comp_index[ref] = len(components)
        components.append(RawPcbComponent(
            designator=ref, center=Pt2D(pl.dx, pl.dy), rotation_deg=pl.rot_deg,
            layer_name="BOTTOM" if bottom else "TOP", footprint=c.get("packageRef"),
            source_designator=ref, parameters=params))

    def component_of(p: _PadRec) -> int:
        if not p.component:
            return -1
        if p.component not in comp_index:        # the file lists no such component
            comp_index[p.component] = len(components)
            components.append(RawPcbComponent(
                designator=p.component, center=Pt2D(p.x, p.y), rotation_deg=0.0,
                layer_name="BOTTOM" if p.layer == n - 1 and n > 1 else "TOP", footprint="",
                source_designator=p.component, parameters=dict(bom.get(p.component, {}))))
        return comp_index[p.component]

    # --- holes, pads and vias -----------------------------------------------------------
    by_xy: dict[tuple[float, float], list[_PadRec]] = {}
    by_stack: dict[str, list[_PadRec]] = {}
    for p in r.pads:
        by_xy.setdefault(_key(p.x, p.y), []).append(p)
        by_stack.setdefault(p.padstack, []).append(p)
    if not r.holes:
        _holes_from_padstacks(r, by_xy)

    vias: list[RawVia] = []
    pads: list[RawPad] = []
    npth: list[RawHole] = []
    backdrilled = bare = 0

    def pad_record(p: _PadRec, *, layer_id: int, hole: _HoleRec | None,
                   variations=()) -> RawPad:
        code, w, h, pct, exact = _pad_record_shape(p.shape)
        slot = hole is not None and hole.slot_length > hole.diameter + 1e-6
        return RawPad(
            center=Pt2D(p.x, p.y), width_mm=w, height_mm=h,
            hole_mm=hole.diameter if hole is not None else 0.0, shape=code,
            rotation_deg=p.place.axis_deg, layer_id=layer_id, net_index=p.net,
            designator=p.pin, component_index=component_of(p),
            is_through_hole=hole is not None, is_smt=hole is None, corner_radius_pct=pct,
            is_plated=True, hole_shape=2 if slot else 0,
            slot_length_mm=hole.slot_length if slot and hole is not None else 0.0,
            slot_rotation_deg=(hole.slot_angle_deg - p.place.axis_deg) if slot and hole
            is not None else 0.0, layer_variations=tuple(variations))

    def outline_copper(p: _PadRec) -> None:
        """A pad FYSA's pad shapes can't draw: its outline as copper."""
        r._region(_placed(list(p.shape.steps), p.place),
                  [_placed(list(h), p.place) for h in p.shape.holes], lid[p.layer], p.net)

    for h in r.holes:
        stack = [p for p in by_xy.get(_key(h.x, h.y), ())
                 if not p.used and h.first <= p.layer <= h.last]
        if not stack and h.padstack:
            # A pad drawn off its hole (a pad offset): the nearest pads of the
            # hole's own padstack that still cover the hole.
            near = [p for p in by_stack.get(h.padstack, ())
                    if not p.used and h.first <= p.layer <= h.last
                    and math.hypot(p.x - h.x, p.y - h.y) <= max(p.shape.w, p.shape.h) / 2.0]
            if near:
                d0 = min(math.hypot(p.x - h.x, p.y - h.y) for p in near)
                stack = [p for p in near if math.hypot(p.x - h.x, p.y - h.y) <= d0 + 1e-6]
        stack.sort(key=lambda p: p.layer)
        one_per_layer: dict[int, _PadRec] = {}
        for p in stack:
            one_per_layer.setdefault(p.layer, p)
        stack = list(one_per_layer.values())
        net = h.net if h.net != NO_NET else next(
            (p.net for p in stack if p.net != NO_NET), NO_NET)
        slot = h.slot_length > h.diameter + 1e-6

        if h.plating == "NONPLATED":
            npth.extend(RawHole(center=c, diameter_mm=h.diameter) for c in
                        (_slot_centres(h) if slot else [Pt2D(h.x, h.y)]))
            for p in stack:          # copper around an unplated hole stays as a pad
                if min(p.shape.w, p.shape.h) <= h.diameter + 1e-6:
                    p.used = True
            continue

        is_via = h.plating in ("VIA", "VIA_CAPPED") or (
            bool(stack) and all(p.is_via for p in stack))
        if is_via or not stack:
            first, last, cut = _backdrilled_span(r, h)
            backdrilled += cut
            bare += not stack
            present = {p.layer for p in stack}
            lead = stack[0] if stack else None
            diameter = (min(lead.shape.w, lead.shape.h) if lead is not None else h.diameter)
            centres = _slot_centres(h) if slot else [Pt2D(h.x, h.y)]
            vias.extend(RawVia(
                center=c, diameter_mm=max(diameter, h.diameter), hole_diameter_mm=h.diameter,
                layer_start=lid[first], layer_end=lid[last], net_index=net,
                unconnected_layer_ids=tuple(lid[i] for i in range(first, last + 1)
                                            if i not in present)) for c in centres)
            for p in stack:
                p.used = True
                if p.shape.kind not in ("circle", "octagon") and first <= p.layer <= last:
                    outline_copper(p)      # a via pad that is not round keeps its shape
            continue

        # A plated hole with pads and no via mark: a through-hole pad.
        lead = stack[0]
        code, w, hh, pct, _exact = _pad_record_shape(lead.shape)
        variations: list[tuple[int, int, float, float, int]] = []
        for i in range(h.first, h.last + 1):
            p = one_per_layer.get(i)
            if p is None:
                variations.append((lid[i], code, 0.0, 0.0, 0))
                continue
            c2, w2, h2, pct2, exact2 = _pad_record_shape(p.shape)
            if (c2, round(w2, 6), round(h2, 6), pct2) != (code, round(w, 6), round(hh, 6), pct):
                variations.append((lid[i], c2, w2, h2, pct2))
            if not exact2:
                outline_copper(p)
            p.used = True
        through = h.first == 0 and h.last == n - 1
        pads.append(pad_record(
            lead, layer_id=MULTI_LAYER_PAD_LAYER_ID if through else lid[lead.layer],
            hole=h, variations=variations if through else ()))
        if not through or slot:
            # A blind pad's barrel, or a slot's along its length, as vias.
            vias.extend(RawVia(center=c, diameter_mm=h.diameter, hole_diameter_mm=h.diameter,
                               layer_start=lid[h.first], layer_end=lid[h.last],
                               net_index=net)
                        for c in (_slot_centres(h) if slot else [Pt2D(h.x, h.y)]))

    for p in r.pads:
        if p.used:
            continue
        pads.append(pad_record(p, layer_id=lid[p.layer], hole=None))
        if not _pad_record_shape(p.shape)[4]:
            outline_copper(p)

    # --- outline -----------------------------------------------------------------------
    outline: tuple[Pt2D, ...] = ()
    cutouts: list[RawRegion] = []
    profile = r.step.child("Profile")
    if profile is not None:
        poly = profile.child("Polygon")
        if poly is not None:
            outline = tuple(Pt2D(*p) for p in _points(_poly_steps(poly, r.unit)))
        for c in profile.children("Cutout"):
            pts = _points(_poly_steps(c, r.unit))
            if len(pts) >= 3:
                cutouts.append(RawRegion(
                    outline=tuple(Pt2D(*p) for p in pts), holes=(), layer_id=0,
                    net_index=NO_NET, kind=0, is_polygon_outline=False, is_keepout=False,
                    is_board_cutout=True))
    if len(outline) < 3:
        outline = ()
        r.notes.append("IPC-2581: the file has no board outline (Profile).")

    # --- notes and stack-up -----------------------------------------------------------
    if backdrilled:
        r.notes.append(f"IPC-2581: {backdrilled} back-drilled holes; each via's span is "
                       "cut back to the layer its back-drill must not cut.")
    if bare:
        r.notes.append(f"IPC-2581: {bare} plated holes have no pad on any copper layer; "
                       "they are read as vias the size of their drill.")
    for what, count in sorted(r.counts.items()):
        r.notes.append(f"IPC-2581: {count} {what}.")
    for what in sorted(r.dicts.notes):
        r.notes.append(f"IPC-2581: {what}.")
    if r.stack_plies:
        plies = r.stack_plies
        stackup = _stackup_rows(plies)
    else:
        stackup = _default_stackup(r.copper_names, lid)
        plies = _flat_plies(stackup)

    nets = tuple(RawNet(name) for name in r.net_index)
    log.info("IPC-2581 extract (revision %s): %d tracks, %d arcs, %d vias, %d regions, "
             "%d pads, %d parts, %d nets, %d copper layers", revision or "?", len(r.tracks),
             len(r.arcs), len(vias), len(r.regions), len(pads), len(components), len(nets), n)
    return ExtractedProject(
        prjpcb_path=path,
        pcbdoc_path=path,
        tracks=tuple(r.tracks),
        arcs=tuple(r.arcs),
        vias=tuple(vias),
        pads=tuple(pads),
        regions=tuple(cutouts),
        shape_based_regions=tuple(r.regions),
        fills=(),
        pcb_components=tuple(components),
        nets=nets,
        stackup=stackup,
        sch_components=(),
        compiled_netlist=None,
        board_origin_mm=Pt2D(0.0, 0.0),
        board_outline=outline,
        texts=(),
        npth_holes=tuple(npth),
        load_notes=tuple(r.notes),
        not_fitted_designators=tuple(dict.fromkeys(not_fitted)),
        stack_plies=plies,
    )


def _holes_from_padstacks(r: _Reader, by_xy: dict[tuple[float, float], list[_PadRec]]) -> None:
    """A file with no drill layer still says which padstacks are drilled
    (``PadstackHoleDef``): the hole of each pad stack is made from that, over
    the layers its pads are on."""
    defs: dict[str, Node] = {}
    for ps in r.step.children("PadStackDef"):
        hole = ps.child("PadstackHoleDef")
        if hole is not None and _f(hole, "diameter") > 0.0:
            defs[ps.get("name")] = hole
    if not defs:
        return
    made = 0
    for (x, y), group in by_xy.items():
        for name in dict.fromkeys(p.padstack for p in group):
            hole = defs.get(name)
            if hole is None:
                continue
            mine = [p for p in group if p.padstack == name]
            plating = hole.get("platingStatus").upper() or "PLATED"
            r.holes.append(_HoleRec(
                x=x, y=y, diameter=_f(hole, "diameter") * r.unit, plating=plating,
                first=min(p.layer for p in mine), last=max(p.layer for p in mine),
                net=mine[0].net, padstack=name))
            made += 1
    if made:
        r.notes.append(f"IPC-2581: the file has no drill layer; {made} holes were made "
                       "from the padstack definitions, each spanning the layers its pads "
                       "are on.")
