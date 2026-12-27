"""Standard ODB++ symbols as shapes.

A standard symbol is drawn from its name (``r120``, ``rect20x60xr5``); the
names and their parameters are Appendix A, "Standard ODB++ Symbols", of the
ODB++ Design Format Specification, Release 8.1 Update 4. Each shape here is
built from that table and its figures.

What is drawn exactly, and what is not:

* exact: ``r``, ``s``, ``rect`` (plain, rounded ``xr``, chamfered ``xc``,
  all corners or the listed ones), ``oval``, ``di``, ``oct``, ``donut_r``,
  ``donut_s``, ``donut_sr``, ``donut_rc``, ``donut_o``, ``hex_l``,
  ``hex_s``, ``bfr``, ``bfs``, ``tri``, ``oval_h``, ``el``, ``hole``;
* thermals (``thr``, ``ths``, ``s_ths``, ``s_tho``, ``s_thr``, ``sr_ths``,
  ``rc_ths``, ``rc_tho``, ``o_ths``, ``oblong_ths``): the ring less a
  straight bar of the gap's width for each spoke. The rounded ends of
  ``thr`` and ``s_thr``, and a thermal's rounded corners (``xr``), are drawn
  square;
* the rounded corners of a rounded donut (``donut_s...xr``,
  ``donut_rc...xr``) are drawn square;
* the solder stencil symbols (``hplate``, ``rhplate``, ``fhplate``,
  ``radhplate``, ``dshape``, ``cross``, ``dogbone``, ``dpack``) are drawn as
  the rectangle of their first two parameters (``known`` is False);
* ``moire`` and ``null`` draw nothing.

Sizes are in mm. A circle is drawn with :data:`CIRCLE_QUAD_SEGS` segments a
quarter.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

# FYSA pad shape codes (fysa.geometry.altium_geometry).
SHAPE_CIRCLE = 1
SHAPE_RECT = 2
SHAPE_OCTAGON = 3
SHAPE_ROUNDRECT = 4

#: Segments per quarter circle: the chord is within 1 - cos(pi / 64) = 0.12 %
#: of the radius of the circle. FYSA's own choice.
CIRCLE_QUAD_SEGS = 16

# Longest first, so that "rect" is tried before "r" and "s_ths" before "s".
_PREFIXES: tuple[str, ...] = tuple(sorted((
    "r", "s", "rect", "oval", "di", "oct", "donut_r", "donut_s", "donut_sr", "donut_rc",
    "donut_o", "hex_l", "hex_s", "bfr", "bfs", "tri", "oval_h", "thr", "ths", "s_ths",
    "s_tho", "s_thr", "sr_ths", "rc_ths", "rc_tho", "o_ths", "oblong_ths", "el", "moire",
    "hole", "null", "hplate", "rhplate", "fhplate", "radhplate", "dshape", "cross",
    "dogbone", "dpack"), key=len, reverse=True))
_THERMALS = frozenset({"thr", "ths", "s_ths", "s_tho", "s_thr", "sr_ths", "rc_ths", "rc_tho",
                       "o_ths", "oblong_ths"})
_STENCIL = frozenset({"hplate", "rhplate", "fhplate", "radhplate", "dshape", "cross",
                      "dogbone", "dpack"})


@dataclass(frozen=True, slots=True)
class Symbol:
    """A standard symbol with its sizes in mm.

    ``pad`` is ``(shape code, width, height, corner %)`` when one of FYSA's
    pad shapes draws the symbol exactly, else None; :meth:`geometry` is the
    copper in either case. ``known`` is False for a symbol drawn as its
    bounding rectangle only."""
    name: str
    kind: str
    width_mm: float
    height_mm: float
    pad: tuple[int, float, float, int] | None
    known: bool
    params: tuple[float, ...]
    flags: tuple[str, ...]
    #: Size still to add all round (a resized symbol that is not one of the
    #: plain shapes, whose sizes already hold it).
    grow_mm: float = 0.0

    @property
    def is_thermal(self) -> bool:
        return self.kind in _THERMALS

    @property
    def line_width_mm(self) -> float | None:
        """The width of a line or arc drawn with the symbol ("Lines and Arcs
        Drawn with Symbols": a round or a square symbol)."""
        return self.width_mm if self.kind in ("r", "s") else None

    def geometry(self):
        """The symbol's copper about the origin, not rotated; None when it
        draws nothing."""
        g = _geometry(self)
        if g is not None and self.grow_mm:
            g = g.buffer(self.grow_mm / 2.0, quad_segs=CIRCLE_QUAD_SEGS)
        return g


def _split(rest: str) -> tuple[list[float], list[str]] | None:
    """The numbers of a symbol name's parameters and its letter-led ones
    (``r5``, ``c8``, ``s``), in order."""
    numbers: list[float] = []
    flags: list[str] = []
    for token in rest.split("x"):
        if not token:
            return None
        try:
            v = float(token)
        except ValueError:
            flags.append(token)
            continue
        if not math.isfinite(v) or v < 0:
            return None
        numbers.append(v)
    return numbers, flags


@lru_cache(maxsize=4096)
def standard_symbol(name: str, unit_mm: float, resize_mm: float = 0.0) -> Symbol | None:
    """The standard symbol called *name*, its sizes in units of *unit_mm*
    (a mil or a micron) and grown by *resize_mm*; None when the name is not
    a standard symbol's (a user-defined symbol)."""
    low = name.strip().lower()
    for prefix in _PREFIXES:
        if not low.startswith(prefix):
            continue
        rest = low[len(prefix):]
        if not rest or not (rest[0].isdigit() or rest[0] == "."):
            continue
        parsed = _split(rest)
        if parsed is None:
            continue
        numbers, flags = parsed
        sym = _build(low, prefix, [v * unit_mm for v in numbers], numbers, flags, resize_mm)
        if sym is not None:
            return sym
    return None


def _build(name, kind, p, raw, flags, grow) -> Symbol | None:
    def sym(w, h, pad=None, known=True, params=None, grown=False):
        return Symbol(name, kind, w, h, pad if grown or not grow else None, known,
                      tuple(p if params is None else params), tuple(flags),
                      0.0 if grown else grow)

    n = len(p)
    if kind in ("r", "hole") and n >= 1 and (kind == "hole" or (n == 1 and not flags)):
        d = max(p[0] + grow, 0.0)
        return sym(d, d, (SHAPE_CIRCLE, d, d, 0), params=[d], grown=True)
    if kind == "s" and n == 1 and not flags:
        d = max(p[0] + grow, 0.0)
        return sym(d, d, (SHAPE_RECT, d, d, 0), params=[d], grown=True)
    if kind == "rect" and n >= 2:
        w, h = max(p[0] + grow, 0.0), max(p[1] + grow, 0.0)
        corner = next((f for f in flags if f[0] in "rc" and _is_number(f[1:])), None)
        if corner is None:
            return sym(w, h, (SHAPE_RECT, w, h, 0), params=[w, h], grown=True) if not flags else None
        unit = p[0] / raw[0] if raw[0] else 0.0
        rad = min(float(corner[1:]) * unit, w / 2.0, h / 2.0)
        corners = "1234" if n < 3 else str(int(raw[2]))
        all_four = set(corners) >= set("1234")
        pad = None
        if corner[0] == "r" and all_four and min(w, h) > 0:
            pad = (SHAPE_ROUNDRECT, w, h,
                   int(round(max(0.0, min(100.0, 100.0 * rad / (min(w, h) / 2.0))))))
        return Symbol(name, kind, w, h, pad, True, (w, h, rad), (corner[0], corners))
    if kind == "oval" and n == 2 and not flags:
        w, h = max(p[0] + grow, 0.0), max(p[1] + grow, 0.0)
        return sym(w, h, (SHAPE_CIRCLE, w, h, 0), params=[w, h], grown=True)
    if kind in _STENCIL and n >= 2:
        return sym(p[0] + grow, p[1] + grow, (SHAPE_RECT, p[0] + grow, p[1] + grow, 0),
                   known=False, grown=True)
    if kind in ("moire", "null"):
        return sym(0.0, 0.0, None)
    if kind in ("di", "el", "tri", "oval_h") and n == 2:
        return sym(p[0], p[1])
    if kind in ("oct", "hex_l", "hex_s") and n == 3:
        if kind == "oct" and abs(p[0] - p[1]) < 1e-9 and p[0] > 0 and \
                abs(p[2] - p[0] * (1.0 - 1.0 / math.sqrt(2.0))) < 0.005 * p[0]:
            # A regular octagon: FYSA's own octagon pad.
            return sym(p[0], p[1], (SHAPE_OCTAGON, p[0], p[1], 0))
        return sym(p[0], p[1])
    if kind in ("bfr", "bfs") and n == 1:
        return sym(p[0], p[0])
    if kind in ("donut_r", "donut_s", "donut_sr") and n >= 2:
        return sym(p[0], p[0])
    if kind in ("donut_rc", "donut_o") and n >= 3:
        return sym(p[0], p[1])
    if kind in ("thr", "ths", "s_ths", "s_tho", "s_thr", "sr_ths") and n >= 5:
        return sym(p[0], p[0], params=[p[0], p[1], raw[2], raw[3], p[4]])
    if kind in ("rc_ths", "rc_tho", "o_ths", "oblong_ths") and n >= 6:
        return sym(p[0], p[1], params=[p[0], p[1], raw[2], raw[3], p[4], p[5]])
    return None


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _corner_rect(w: float, h: float, rad: float, style: str, corners: str):
    """A rectangle with the listed corners rounded (``r``) or chamfered
    (``c``). Corners are numbered 1 to 4 counter-clockwise from the top
    right ("Rounded/Chamfered Rectangles")."""
    from shapely.geometry import Polygon

    pts: list[tuple[float, float]] = []
    # Counter-clockwise from the bottom right: (corner number, sx, sy, first angle).
    for number, sx, sy, a0 in (("4", 1, -1, -90.0), ("1", 1, 1, 0.0),
                               ("2", -1, 1, 90.0), ("3", -1, -1, 180.0)):
        cx, cy = sx * w / 2.0, sy * h / 2.0
        if number not in corners or rad <= 0:
            pts.append((cx, cy))
            continue
        ox, oy = cx - sx * rad, cy - sy * rad
        steps = CIRCLE_QUAD_SEGS if style == "r" else 1
        for k in range(steps + 1):
            a = math.radians(a0 + 90.0 * k / steps)
            pts.append((ox + rad * math.cos(a), oy + rad * math.sin(a)))
    return Polygon(pts)


def _circle(d: float):
    from shapely.geometry import Point

    return Point(0.0, 0.0).buffer(d / 2.0, quad_segs=CIRCLE_QUAD_SEGS)


def _stadium(w: float, h: float):
    from shapely.geometry import box

    r = min(w, h) / 2.0
    return box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r).buffer(
        r, quad_segs=CIRCLE_QUAD_SEGS)


def _spokes(angle: float, count: float, gap: float, reach: float):
    """A bar of width *gap* from the centre outwards for each spoke: the
    first at *angle* (degrees, counter-clockwise from +x, as the figures of
    Appendix A draw it), the rest evenly round the circle."""
    from shapely import affinity
    from shapely.geometry import box
    from shapely.ops import unary_union

    n = max(0, min(int(round(count)), 64))
    if n == 0 or gap <= 0:
        return None
    bar = box(0.0, -gap / 2.0, reach, gap / 2.0)
    return unary_union([affinity.rotate(bar, angle + 360.0 * k / n, origin=(0, 0))
                        for k in range(n)])


def _geometry(s: Symbol):
    from shapely import affinity
    from shapely.geometry import Polygon, box

    k, p, w, h = s.kind, s.params, s.width_mm, s.height_mm
    if k in ("moire", "null") or w <= 0 or h <= 0:
        return None
    if k in ("r", "hole"):
        return _circle(w)
    if k == "s" or k in _STENCIL:
        return box(-w / 2, -h / 2, w / 2, h / 2)
    if k == "rect":
        if len(s.flags) == 2:
            return _corner_rect(w, h, p[2], s.flags[0], s.flags[1])
        return box(-w / 2, -h / 2, w / 2, h / 2)
    if k == "oval":
        return _stadium(w, h)
    if k == "di":
        return Polygon([(-w / 2, 0), (0, -h / 2), (w / 2, 0), (0, h / 2)])
    if k == "el":
        return affinity.scale(_circle(1.0), w, h, origin=(0, 0))
    if k == "tri":
        return Polygon([(-w / 2, -h / 2), (w / 2, -h / 2), (0, h / 2)])
    if k == "oval_h":                       # flat on the left, round on the right
        r = min(h / 2.0, w)
        return box(-w / 2, -h / 2, w / 2 - r, h / 2).union(
            affinity.translate(affinity.scale(_circle(2.0), r, h / 2.0, origin=(0, 0)),
                               w / 2 - r, 0.0)).intersection(box(-w / 2, -h / 2, w / 2, h / 2))
    if k == "oct":
        c = min(p[2], w / 2, h / 2)
        return Polygon([(-w / 2 + c, -h / 2), (w / 2 - c, -h / 2), (w / 2, -h / 2 + c),
                        (w / 2, h / 2 - c), (w / 2 - c, h / 2), (-w / 2 + c, h / 2),
                        (-w / 2, h / 2 - c), (-w / 2, -h / 2 + c)])
    if k == "hex_l":                        # flat top and bottom, points left and right
        c = min(p[2], w / 2)
        return Polygon([(-w / 2, 0), (-w / 2 + c, -h / 2), (w / 2 - c, -h / 2), (w / 2, 0),
                        (w / 2 - c, h / 2), (-w / 2 + c, h / 2)])
    if k == "hex_s":                        # flat left and right, points up and down
        c = min(p[2], h / 2)
        return Polygon([(0, -h / 2), (w / 2, -h / 2 + c), (w / 2, h / 2 - c), (0, h / 2),
                        (-w / 2, h / 2 - c), (-w / 2, -h / 2 + c)])
    if k == "bfr":                          # the upper left and lower right quarters
        disc = _circle(w)
        return disc.intersection(box(-w, 0, 0, w)).union(disc.intersection(box(0, -w, w, 0)))
    if k == "bfs":
        return box(-w / 2, 0, 0, w / 2).union(box(0, -w / 2, w / 2, 0))
    if k == "donut_r":
        return _circle(p[0]).difference(_circle(p[1]))
    if k == "donut_s":
        return box(-w / 2, -w / 2, w / 2, w / 2).difference(
            box(-p[1] / 2, -p[1] / 2, p[1] / 2, p[1] / 2))
    if k == "donut_sr":
        return box(-w / 2, -w / 2, w / 2, w / 2).difference(_circle(p[1]))
    if k == "donut_rc":
        lw = p[2]
        return box(-w / 2, -h / 2, w / 2, h / 2).difference(
            box(-w / 2 + lw, -h / 2 + lw, w / 2 - lw, h / 2 - lw))
    if k == "donut_o":
        lw = p[2]
        inner = _stadium(w - 2 * lw, h - 2 * lw) if min(w, h) > 2 * lw else None
        return _stadium(w, h) if inner is None else _stadium(w, h).difference(inner)
    if s.is_thermal:
        if k in ("thr", "ths"):
            ring = _circle(p[0]).difference(_circle(p[1]))
        elif k in ("s_ths", "s_tho", "s_thr"):
            ring = box(-w / 2, -w / 2, w / 2, w / 2).difference(
                box(-p[1] / 2, -p[1] / 2, p[1] / 2, p[1] / 2))
        elif k == "sr_ths":
            ring = box(-w / 2, -w / 2, w / 2, w / 2).difference(_circle(p[1]))
        elif k in ("rc_ths", "rc_tho"):
            air = p[5]
            ring = box(-w / 2, -h / 2, w / 2, h / 2).difference(
                box(-w / 2 + air, -h / 2 + air, w / 2 - air, h / 2 - air))
        else:                               # o_ths, oblong_ths
            lw = p[5]
            ring = _stadium(w, h)
            if min(w, h) > 2 * lw:
                ring = ring.difference(_stadium(w - 2 * lw, h - 2 * lw))
        bars = _spokes(p[2], p[3], p[4], reach=w + h)
        return ring if bars is None else ring.difference(bars)
    return None
