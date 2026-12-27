"""ODB++ job -> :class:`~fysa.importers.altium.extract.ExtractedProject`.

ODB++ is already y-up with x to the right, as FYSA is, so nothing is
mirrored; its rotations are clockwise and FYSA's counter-clockwise. This
module follows the shape of :mod:`fysa.importers.allegro.extract`. Section
names below are those of the ODB++ Design Format Specification, Release 8.1
Update 4 (Siemens, August 2024).

What maps where:

* **copper layers**: the matrix rows of context BOARD and type SIGNAL,
  POWER_GROUND or MIXED, top to bottom -> layer ids ``1`` (top), ``2..31``
  (inner), ``32`` (bottom). More than 32 are refused;
* **lines / arcs** drawn with a round or square symbol -> :class:`RawTrack`
  / :class:`RawArc` (a square symbol's square ends are drawn round). A line
  drawn with any other symbol becomes the copper its symbol sweeps, exact
  for a convex symbol;
* **surfaces** -> one :class:`RawShapeBasedRegion` for each island, with its
  holes; curved edges become points;
* **drill layers** -> holes with the layer's span from the matrix
  (``START_NAME`` / ``END_NAME``), told apart as via, plated or unplated by
  the ``.drill`` attribute, else the layer's tools file, else the kind of
  subnet in ``eda/data``. A via -> :class:`RawVia`, its pad the copper pad
  at its place; a plated hole -> a through-hole :class:`RawPad` on layer 74
  with a per-layer entry where the pad differs; an unplated hole ->
  :class:`RawHole`; a slot -> stamps along its length;
* **back-drill layers** (``ADD_TYPE=BACKDRILL``) shorten the span of the
  plated hole or via at the same place (see :meth:`_Reader._apply_backdrills`);
* **pads** with no hole -> surface :class:`RawPad` on their copper layer. A
  symbol FYSA's pad shapes cannot draw keeps its exact outline;
* **negative features** on a positive layer are cut out of the surfaces
  drawn before them on that layer. Lines, arcs and pads drawn before them
  are left whole (a load note counts the layers this happened on);
* **negative layers** (matrix ``POLARITY=NEGATIVE``): the features are
  clearances. The copper is built here: the board outline less the
  features. Each piece takes the net of the plated holes that stand in it;
* **nets**: the NET records of ``eda/data`` and their FID links to the
  features. Features of ``$NONE$`` nets, and features nothing links to,
  have no net;
* **parts**: the CMP records of the component layers, with their PRP
  properties as parameters; the pins from the TOP records, bound to pads by
  the FID links of the toeprint subnets, else by position;
* **stack-up**: :mod:`fysa.importers.odbpp.stack`;
* **board outline** and cut-outs: the step's ``profile``.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

from fysa.importers.altium.extract import (
    NO_NET,
    NO_POLYGON,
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
    RawTrack,
    RawVia,
)
from fysa.importers.odbpp import parse as op
from fysa.importers.odbpp.job import OdbJob, OdbppError
from fysa.importers.odbpp.stack import COPPER_TYPES, MatrixLayer, read_stack
from fysa.importers.odbpp.symbols import SHAPE_RECT, standard_symbol
from fysa.limits import MAX_ARC_STEPS, MAX_SLOT_STAMPS

log = logging.getLogger(__name__)

LAYER_ID_TOP: int = 1
LAYER_ID_BOTTOM: int = 32
MULTI_LAYER_PAD_LAYER_ID: int = 74
#: FYSA's layer ids hold 32 copper layers (1 top, 2 to 31 inner, 32 bottom);
#: the limit is FYSA's, not the format's.
MAX_COPPER_LAYERS: int = 32

#: Chord error when arcs and circles are turned into points (mm). FYSA's own
#: choice, not from the specification.
ARC_ERROR_MM: float = 0.005
#: Two features closer than this are at the same place (mm): a pad and its
#: hole. FYSA's own tolerance; the specification's finest step is 1/400 um
#: ("Units of Measurement").
SAME_PLACE_MM: float = 0.001
#: How deep a user-defined symbol may use other user-defined symbols (FYSA's
#: own cap; it also ends a symbol that uses itself).
MAX_SYMBOL_DEPTH: int = 8

HOLE_VIA, HOLE_PLATED, HOLE_NPTH = "via", "plated", "npth"
# The options of the .drill attribute in their order (Appendix B, ".drill":
# "plated; non_plated; via"); a feature stores the option's number.
_DRILL_OPTIONS = (HOLE_PLATED, HOLE_NPTH, HOLE_VIA)
_TOOL_TYPES = {"PLATED": HOLE_PLATED, "NON_PLATED": HOLE_NPTH, "VIA": HOLE_VIA}


def layer_id_of(index: int, count: int) -> int:
    """FYSA layer id of copper layer *index* (0 = top) of *count*."""
    if index <= 0:
        return LAYER_ID_TOP
    if index >= count - 1:
        return LAYER_ID_BOTTOM
    return index + 1


def arc_points(x0: float, y0: float, x1: float, y1: float, xc: float, yc: float,
               clockwise: bool, tol: float = ARC_ERROR_MM) -> list[tuple[float, float]]:
    """Points along an arc after its start, ending on its end point. An arc
    whose start and end are the same point is a full circle ("A - Arc
    Records")."""
    r = math.hypot(x0 - xc, y0 - yc)
    if r <= 0.0:
        return [(x1, y1)]
    a0 = math.atan2(y0 - yc, x0 - xc)
    a1 = math.atan2(y1 - yc, x1 - xc)
    if abs(x0 - x1) < 1e-9 and abs(y0 - y1) < 1e-9:
        sweep = -2 * math.pi if clockwise else 2 * math.pi
    else:
        sweep = a1 - a0
        if clockwise and sweep > 0:
            sweep -= 2 * math.pi
        elif not clockwise and sweep < 0:
            sweep += 2 * math.pi
    step = 2 * math.acos(max(-1.0, 1.0 - min(tol, r) / r)) if r > tol else math.pi / 2
    n = max(1, min(MAX_ARC_STEPS, int(math.ceil(abs(sweep) / max(step, 1e-6)))))
    pts = [(xc + r * math.cos(a0 + sweep * k / n), yc + r * math.sin(a0 + sweep * k / n))
           for k in range(1, n)]
    pts.append((x1, y1))
    return pts


def contour_points(edges, tol: float = ARC_ERROR_MM) -> list[tuple[float, float]]:
    """A surface polygon's edges as points (closing point left off)."""
    if not edges:
        return []
    pts = [(edges[0][0], edges[0][1])]
    for e in edges[1:]:
        if len(e) == 2:
            pts.append(e)
        else:
            x0, y0 = pts[-1]
            pts.extend(arc_points(x0, y0, e[0], e[1], e[2], e[3], e[4], tol))
    if len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) < 1e-9 and abs(pts[0][1] - pts[-1][1]) < 1e-9:
        pts.pop()
    return pts


def surface_polygons(feature, tol: float = ARC_ERROR_MM) -> list:
    """A surface as shapely polygons: one for each island, with the holes
    that lie in it ("Surfaces": islands and holes come in the order of what
    holds what, so a hole belongs to the last island that holds it)."""
    from shapely.geometry import Point, Polygon

    islands: list[list] = []                 # [outline, holes, outline as a polygon]
    for island, edges in feature.contours or ():
        pts = contour_points(edges, tol)
        if len(pts) < 3:
            continue
        if island or not islands:
            islands.append([pts, [], None])
            continue
        home = islands[-1]
        if len(islands) > 1:
            probe = Point(pts[0])
            for cand in reversed(islands):
                if cand[2] is None:
                    cand[2] = Polygon(cand[0]).buffer(0)
                if cand[2].covers(probe):
                    home = cand
                    break
        home[1].append(pts)
    out = []
    for outline, holes, _poly in islands:
        poly = Polygon(outline, holes)
        if not poly.is_valid:
            poly = poly.buffer(0)
        for g in getattr(poly, "geoms", [poly]):
            if isinstance(g, Polygon) and not g.is_empty:
                out.append(g)
    return out


@dataclass(slots=True)
class _Shape:
    """A symbol ready to draw: a FYSA pad shape where one fits, and the
    copper about the origin."""
    name: str
    pad: tuple[int, float, float, int] | None
    width_mm: float
    height_mm: float
    line_width_mm: float | None
    geometry: object                     # shapely geometry about the origin, or None
    thermal: bool = False


@dataclass(slots=True)
class _Hole:
    x: float
    y: float
    diameter_mm: float
    kind: str | None
    top: int                             # copper indices of the span
    bottom: int
    net: int = -1                        # net number in eda/data, -1 when unknown
    toeprint: tuple[str, int, int] | None = None
    end: tuple[float, float] | None = None       # a slot's other end
    pads: dict = field(default_factory=dict)     # copper index -> (shape, feature, net, toeprint)
    touch: set = field(default_factory=set)      # copper indices where it stands in a part's pad
    off: set = field(default_factory=set)        # copper indices the barrel does not join


def _pt(p) -> Pt2D:
    return Pt2D(float(p[0]), float(p[1]))


def _ring(points) -> tuple[RawRegionVertex, ...]:
    return tuple(RawRegionVertex(pos=_pt(p)) for p in points)


def _region(poly, layer_id: int, net: int) -> RawShapeBasedRegion:
    return RawShapeBasedRegion(
        outline=_ring(poly.exterior.coords[:-1]),
        holes=tuple(tuple(_pt(p) for p in r.coords[:-1]) for r in poly.interiors),
        layer_id=layer_id, net_index=net, kind=0, is_polygon_outline=False,
        is_keepout=False, is_board_cutout=False, polygon_index=NO_POLYGON)


def _polygons(geom) -> list:
    from shapely.geometry import Polygon

    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    return [g for g in getattr(geom, "geoms", ()) for g in _polygons(g)]


def _placed(geom, f):
    """A symbol's copper at a pad's place: rotated clockwise, then mirrored
    in x ("Rotation and Mirroring"), then moved to the pad's centre."""
    from shapely import affinity

    if f.rotation_cw:
        geom = affinity.rotate(geom, -f.rotation_cw, origin=(0, 0))
    if f.mirror:
        geom = affinity.scale(geom, xfact=-1.0, yfact=1.0, origin=(0, 0))
    return affinity.translate(geom, f.x1, f.y1)


def _pad_rotation(f) -> float:
    """A pad's rotation counter-clockwise, for FYSA's pad shapes. They are
    all the same mirrored in x, so a mirrored pad only turns the other way."""
    return (f.rotation_cw if f.mirror else -f.rotation_cw) % 360.0


class _Reader:
    def __init__(self, job: OdbJob) -> None:
        self.job = job
        self.notes: list[str] = []
        self._user_symbols: dict[str, object] = {}
        self._unknown_symbols: dict[str, None] = {}
        self._rough_symbols: dict[str, None] = {}
        self._features: dict[str, op.Features | None] = {}

    # --- the matrix -------------------------------------------------------------------

    def _read_matrix(self) -> None:
        text = self.job.text("matrix/matrix")
        if text is None:
            raise OdbppError(f"{self.job.name} is not an ODB++ job: it has no matrix/matrix.")
        _fields, arrays = op.parse_structured(text)
        steps: list[tuple[int, str]] = []
        layers: list[MatrixLayer] = []
        for name, v in arrays:
            if name == "step" and v.get("name"):
                steps.append((_to_int(v.get("col"), len(steps) + 1), v["name"].lower()))
            elif name == "layer" and v.get("name"):
                layers.append(MatrixLayer(
                    row=_to_int(v.get("row"), len(layers) + 1), name=v["name"].lower(),
                    label=v["name"], context=v.get("context", "").upper(),
                    type=v.get("type", "").upper(),
                    positive=v.get("polarity", "").upper() != "NEGATIVE",
                    add_type=v.get("add_type", "").upper(), start=v.get("start_name", "").lower(),
                    end=v.get("end_name", "").lower(),
                    dielectric_type=v.get("dielectric_type", "").upper()))
        layers.sort(key=lambda la: la.row)
        self.layers = layers
        self.steps = [n for _c, n in sorted(steps)]

    def _pick_step(self) -> str:
        """The step read: the only one; else the one called ``pcb``; else
        the first that repeats no other step (a single board, not a panel)."""
        on_disk = self.job.children("steps")
        steps = [s for s in self.steps if s in on_disk] or on_disk
        if not steps:
            raise OdbppError(f"{self.job.name} has no step to read (no steps/<name> folder).")
        if len(steps) == 1:
            return steps[0]
        pick = None
        if "pcb" in steps:
            pick = "pcb"
        else:
            for s in steps:
                hdr = self.job.text(f"steps/{s}/stephdr") or ""
                if not any(n == "step-repeat" for n, _v in op.parse_structured(hdr)[1]):
                    pick = s
                    break
        pick = pick or steps[0]
        self.notes.append(f"ODB++: the job has {len(steps)} steps ({', '.join(steps)}); "
                          f"FYSA reads {pick}.")
        return pick

    # --- symbols ----------------------------------------------------------------------

    def _layer_features(self, rel: str) -> op.Features | None:
        if rel not in self._features:
            text = self.job.text(rel)
            self._features[rel] = op.parse_features(text, self.default_mm) if text else None
        return self._features[rel]

    def _user_symbol(self, name: str, depth: int):
        """The copper of a user-defined symbol about its origin ("symbols
        (User-Defined Symbols)"), or None."""
        key = name.lower()
        if key in self._user_symbols:
            return self._user_symbols[key]
        self._user_symbols[key] = None            # also stops a symbol that uses itself
        feats = self._layer_features(f"symbols/{key}/features")
        if feats is None or depth > MAX_SYMBOL_DEPTH:
            return None
        geom = self._features_geometry(feats, depth + 1)
        self._user_symbols[key] = geom
        return geom

    def _features_geometry(self, feats: op.Features, depth: int = 0):
        """The copper a features file draws, its negative features cut out
        of what is drawn before them."""
        from shapely.ops import unary_union

        done = None
        batch: list = []
        for f in feats.features:
            g = self._feature_geometry(feats, f, depth)
            if g is None or g.is_empty:
                continue
            if f.positive:
                batch.append(g)
                continue
            if batch:
                done = unary_union(batch if done is None else [done, *batch])
                batch = []
            if done is not None:
                done = done.difference(g)
        if batch:
            done = unary_union(batch if done is None else [done, *batch])
        return done

    def _feature_geometry(self, feats: op.Features, f, depth: int = 0):
        """One feature's copper as a shapely geometry, or None."""
        from shapely.geometry import LineString, Point
        from shapely.ops import unary_union

        if f.kind == op.SURFACE:
            polys = surface_polygons(f)
            return unary_union(polys) if polys else None
        if f.kind not in (op.PAD, op.LINE, op.ARC):
            return None
        shape = self._shape(feats, f, depth)
        if shape is None:
            return None
        if f.kind == op.PAD:
            return _placed(shape.geometry, f) if shape.geometry is not None else None
        if f.kind == op.LINE:
            return self._line_geometry(shape, f)
        w = shape.line_width_mm or min(shape.width_mm, shape.height_mm)
        if w <= 0:
            return None
        pts = [(f.x1, f.y1), *arc_points(f.x1, f.y1, f.x2, f.y2, f.xc, f.yc, f.clockwise)]
        if len(pts) < 2:
            return Point(pts[0]).buffer(w / 2)
        return LineString(pts).buffer(w / 2)

    @staticmethod
    def _line_geometry(shape: _Shape, f):
        from shapely import affinity
        from shapely.geometry import LineString, Point

        if shape.line_width_mm is not None and shape.pad is not None and shape.pad[0] != SHAPE_RECT:
            if shape.line_width_mm <= 0:
                return None
            if f.x1 == f.x2 and f.y1 == f.y2:
                return Point(f.x1, f.y1).buffer(shape.line_width_mm / 2)
            return LineString([(f.x1, f.y1), (f.x2, f.y2)]).buffer(shape.line_width_mm / 2)
        if shape.geometry is None:
            return None
        # The symbol dragged from one end to the other: exact for a convex symbol.
        return affinity.translate(shape.geometry, f.x1, f.y1).union(
            affinity.translate(shape.geometry, f.x2, f.y2)).convex_hull

    def _shape(self, feats: op.Features, f, depth: int = 0) -> _Shape | None:
        entry = feats.symbols.get(f.symbol)
        if entry is None:
            return None
        name, unit = entry
        if self.job.has(f"symbols/{name}/features"):
            geom = self._user_symbol(name, depth)
            if geom is None or geom.is_empty:
                return None
            x0, y0, x1, y1 = geom.bounds
            return _Shape(name, None, x1 - x0, y1 - y0, None, geom)
        sym = standard_symbol(name, unit, f.resize_mm)
        if sym is None:
            self._unknown_symbols.setdefault(name)
            return None
        if not sym.known:
            self._rough_symbols.setdefault(name)
        return _Shape(name, sym.pad, sym.width_mm, sym.height_mm, sym.line_width_mm,
                      sym.geometry(), sym.is_thermal)

    # --- nets and parts ---------------------------------------------------------------

    def _read_nets(self, step: str) -> None:
        text = self.job.text(f"steps/{step}/eda/data")
        self.eda = op.parse_eda_data(text) if text else op.EdaData()
        if text is None:
            self.notes.append("ODB++: the job has no eda/data file, so no copper has a net.")
        self.net_of: list[int] = []
        nets: list[RawNet] = []
        for name in self.eda.nets:
            if name == "$NONE$" or not name:
                self.net_of.append(NO_NET)
            else:
                self.net_of.append(len(nets))
                nets.append(RawNet(name))
        self.nets = nets

    def _net(self, number: int) -> int:
        return self.net_of[number] if 0 <= number < len(self.net_of) else NO_NET

    def _read_parts(self, step: str, board_rows: list[MatrixLayer], first_copper: int) -> None:
        self.parts: dict[str, list[op.OdbComponent]] = {"T": [], "B": []}
        for i, row in enumerate(board_rows):
            if row.type != "COMPONENT":
                continue
            text = self.job.text(f"steps/{step}/layers/{row.name}/components")
            if not text:
                continue
            side = "B" if ("bot" in row.name or (i > first_copper and "top" not in row.name)) \
                else "T"
            self.parts[side].extend(op.parse_components(text, self.default_mm))
        self.part_base = {"T": 0, "B": len(self.parts["T"])}

    def _toeprint(self, key: tuple[str, int, int] | None) -> tuple[int, str, int]:
        """``(component index, pin name, net)`` of a toeprint, ``(-1, "",
        NO_NET)`` when the job has no such part or pin."""
        if key is None:
            return -1, "", NO_NET
        side, comp, toe = key
        parts = self.parts.get(side, ())
        if not 0 <= comp < len(parts) or not 0 <= toe < len(parts[comp].toeprints):
            return -1, "", NO_NET
        t = parts[comp].toeprints[toe]
        return self.part_base[side] + comp, t.name, self._net(t.net)

    # --- holes ------------------------------------------------------------------------

    @staticmethod
    def _key(x: float, y: float) -> tuple[int, int]:
        return int(round(x / SAME_PLACE_MM)), int(round(y / SAME_PLACE_MM))

    def _hole_at(self, x: float, y: float, layer: int) -> _Hole | None:
        kx, ky = self._key(x, y)
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                for h in self.holes_at.get((kx + dx, ky + dy), ()):
                    if h.top <= layer <= h.bottom:
                        return h
        return None

    def _span(self, row: MatrixLayer, board_rows: list[MatrixLayer]) -> tuple[int, int]:
        """The copper layers a drill layer runs between ("Fields in the
        LAYER Array": empty names are the first and last board layers)."""
        n = len(self.copper)
        names = [r.name for r in board_rows]
        cu_pos = [names.index(c.name) for c in self.copper]

        def at_or_after(name: str, default: int) -> int:
            if name not in names:
                return default
            p = names.index(name)
            return next((k for k, q in enumerate(cu_pos) if q >= p), n - 1)

        def at_or_before(name: str, default: int) -> int:
            if name not in names:
                return default
            p = names.index(name)
            return next((k for k in range(n - 1, -1, -1) if cu_pos[k] <= p), 0)

        a, b = at_or_after(row.start, 0), at_or_before(row.end, n - 1)
        if a > b:
            a, b = at_or_after(row.end, 0), at_or_before(row.start, n - 1)
        return (a, b) if a <= b else (0, n - 1)

    def _read_holes(self, step: str, board_rows: list[MatrixLayer]) -> None:
        self.holes: list[_Hole] = []
        self.holes_at: dict[tuple[int, int], list[_Hole]] = {}
        self.backdrills: list[tuple[float, float, int, int, int | None]] = []
        names = [c.name for c in self.copper]
        for row in board_rows:
            if row.type != "DRILL":
                continue
            base = f"steps/{step}/layers/{row.name}"
            feats = self._layer_features(f"{base}/features")
            if feats is None:
                continue
            top, bottom = self._span(row, board_rows)
            if row.add_type == "BACKDRILL":
                attrs = op.parse_structured(self.job.text(f"{base}/attrlist") or "")[0]
                stop = attrs.get(".backdrill_penetrate_stop_layer", "").lower()
                stop_index = names.index(stop) if stop in names else None
                for f in feats.features:
                    if f.kind == op.PAD:
                        self.backdrills.append((f.x1, f.y1, top, bottom, stop_index))
                continue
            tools = op.parse_tools(self.job.text(f"{base}/tools") or "")
            drill_attr = feats.attr_index(".drill")
            for number, f in enumerate(feats.features):
                if f.kind not in (op.PAD, op.LINE):
                    continue
                shape = self._shape(feats, f)
                if shape is None or shape.width_mm <= 0:
                    continue
                kind = None
                value = op.raw_attribute(f.attrs, drill_attr)
                if value is not None and value.isdigit() and int(value) < len(_DRILL_OPTIONS):
                    kind = _DRILL_OPTIONS[int(value)]
                if kind is None:
                    kind = _TOOL_TYPES.get(tools.get(f.dcode, ""))
                key = (row.name, number)
                if kind is None:
                    sub = self.eda.feature_sub.get(key)
                    kind = {op.SUB_VIA: HOLE_VIA, op.SUB_TOEPRINT: HOLE_PLATED}.get(sub or "")
                hole = _Hole(f.x1, f.y1, min(shape.width_mm, shape.height_mm), kind, top, bottom,
                             net=self.eda.feature_net.get(key, -1),
                             toeprint=self.eda.feature_toeprint.get(key))
                if f.kind == op.LINE and (f.x1 != f.x2 or f.y1 != f.y2):
                    hole.end = (f.x2, f.y2)
                self.holes.append(hole)
                self.holes_at.setdefault(self._key(hole.x, hole.y), []).append(hole)

    def _apply_backdrills(self) -> None:
        """Shorten the plated hole under each back-drill hit.

        A back-drill layer's span in the matrix names the copper layers the
        drill passes ("Layer Subtypes to Support Backdrill"): the plating is
        gone from them, so the barrel no longer reaches them. The layer the
        drill must stop short of is the layer attribute
        ``.backdrill_penetrate_stop_layer``; the barrel then starts there.
        Without that attribute the specification does not say whether the
        span's inner end is itself drilled, so FYSA keeps the barrel to the
        span's inner end (at worst one layer of stub too many, never a
        connection lost). That choice is FYSA's own."""
        n = len(self.copper)
        hits = 0
        for x, y, a, b, stop in self.backdrills:
            hole = next((h for h in (self._hole_at(x, y, k) for k in range(a, b + 1))
                         if h is not None and h.kind != HOLE_NPTH), None)
            if hole is None:
                continue
            if a <= hole.top and b < hole.bottom:            # drilled from the top side
                new_top = stop if stop is not None and stop > hole.top else b
                if hole.top < new_top <= hole.bottom:
                    hole.top = new_top
                    hits += 1
            elif b >= hole.bottom and a > hole.top:          # from the bottom side
                new_bottom = stop if stop is not None and stop < hole.bottom else a
                if hole.top <= new_bottom < hole.bottom:
                    hole.bottom = new_bottom
                    hits += 1
        if hits:
            self.notes.append(f"ODB++: {hits} plated holes are back-drilled; their barrels "
                              f"are shortened ({n} copper layers).")

    # --- copper -----------------------------------------------------------------------

    def _read_copper(self, step: str) -> None:
        n = len(self.copper)
        self.tracks: list[RawTrack] = []
        self.arcs: list[RawArc] = []
        self.regions: list[list] = [[] for _ in range(n)]     # (polygon, net) by layer
        self.smd: list[dict] = []                              # surface pads, as RawPad fields
        self.smd_at: dict[tuple[int, int, int], int] = {}
        self.negative_layers: list[tuple[int, op.Features]] = []
        cut_layers: list[str] = []
        skipped_text: list[str] = []
        for li, row in enumerate(self.copper):
            feats = self._layer_features(f"steps/{step}/layers/{row.name}/features")
            if feats is None:
                self.notes.append(f"ODB++: the layer {row.label} has no features file.")
                continue
            if not row.positive:
                self.negative_layers.append((li, feats))
                continue
            lid = self.lid[li]
            regions = self.regions[li]
            cuts: list = []
            texts = 0
            for number, f in enumerate(feats.features):
                kind = f.kind
                if kind in (op.TEXT, op.BARCODE):
                    texts += 1
                    continue
                if not f.positive:
                    g = self._feature_geometry(feats, f)
                    if g is not None and not g.is_empty:
                        cuts.append(g)
                    continue
                if cuts:
                    self._cut(regions, cuts)
                    cuts = []
                    if row.label not in cut_layers:
                        cut_layers.append(row.label)
                net = self._net(self.eda.feature_net.get((row.name, number), -1))
                if kind == op.SURFACE:
                    regions.extend((p, net) for p in surface_polygons(f))
                    continue
                shape = self._shape(feats, f)
                if shape is None:
                    continue
                if kind == op.PAD:
                    self._copper_pad(li, row, number, f, shape, net)
                elif kind == op.LINE:
                    w = shape.line_width_mm
                    if w is None:
                        regions.extend((p, net) for p in _polygons(self._line_geometry(shape, f)))
                    elif w > 0:
                        self.tracks.append(RawTrack(
                            a=Pt2D(f.x1, f.y1), b=Pt2D(f.x2, f.y2), width_mm=w, layer_id=lid,
                            net_index=net, polygon_index=NO_POLYGON, is_polygon_outline=False,
                            component_index=-1, is_keepout=False))
                elif kind == op.ARC:
                    w = shape.line_width_mm or min(shape.width_mm, shape.height_mm)
                    r = math.hypot(f.x1 - f.xc, f.y1 - f.yc)
                    if w <= 0 or r <= 0:
                        continue
                    a_start = math.degrees(math.atan2(f.y1 - f.yc, f.x1 - f.xc))
                    a_end = math.degrees(math.atan2(f.y2 - f.yc, f.x2 - f.xc))
                    if abs(f.x1 - f.x2) < 1e-9 and abs(f.y1 - f.y2) < 1e-9:
                        a0, a1 = 0.0, 360.0
                    elif f.clockwise:
                        a0, a1 = a_end, a_start
                    else:
                        a0, a1 = a_start, a_end
                    self.arcs.append(RawArc(
                        center=Pt2D(f.xc, f.yc), radius_mm=r, start_angle_deg=a0,
                        end_angle_deg=a1, width_mm=w, layer_id=lid, net_index=net,
                        is_keepout=False))
            if cuts:
                self._cut(regions, cuts)
                if row.label not in cut_layers:
                    cut_layers.append(row.label)
            if texts:
                skipped_text.append(f"{row.label} ({texts})")
        if cut_layers:
            self.notes.append(
                "ODB++: negative features on " + ", ".join(cut_layers) + " are cut out of "
                "the surfaces drawn before them; lines, arcs and pads drawn before them are "
                "left whole.")
        if skipped_text:
            self.notes.append("ODB++: text and barcodes on copper are not read: "
                              + ", ".join(skipped_text) + ".")

    @staticmethod
    def _cut(regions: list, cuts: list) -> None:
        """Cut *cuts* out of every region: all of them were drawn before."""
        from shapely.ops import unary_union
        from shapely.prepared import prep

        if not regions:
            return
        cut = unary_union(cuts)
        fast = prep(cut)
        kept: list = []
        for poly, net in regions:
            if not fast.intersects(poly):
                kept.append((poly, net))
                continue
            kept.extend((p, net) for p in _polygons(poly.difference(cut)))
        regions[:] = kept

    def _copper_pad(self, li: int, row: MatrixLayer, number: int, f, shape: _Shape,
                    net: int) -> None:
        if shape.width_mm <= 0 or shape.height_mm <= 0 or shape.geometry is None:
            return
        toe = self.eda.feature_toeprint.get((row.name, number))
        hole = self._hole_at(f.x1, f.y1, li)
        if hole is not None and hole.kind != HOLE_NPTH and not (
                hole.kind == HOLE_VIA and toe is not None):
            hole.pads.setdefault(li, (shape, f, net, toe))
            return
        if hole is not None and hole.kind == HOLE_VIA:
            hole.touch.add(li)                  # a via in a part's pad
        comp, pin, toe_net = self._toeprint(toe)
        fields = self._pad_fields(shape, f, self.lid[li])
        fields.update(hole_mm=0.0, layer_id=self.lid[li],
                      net_index=net if net != NO_NET else toe_net, designator=pin,
                      component_index=comp, is_through_hole=False, is_smt=True)
        kx, ky = self._key(f.x1, f.y1)
        self.smd_at.setdefault((li, kx, ky), len(self.smd))
        self.smd.append(fields)

    def _pad_fields(self, shape: _Shape, f, layer_id: int) -> dict:
        """The shape fields of a :class:`RawPad` for *shape* placed by *f*.
        A shape FYSA's pads cannot draw gets its outline (one piece), or a
        small pad with its pieces as copper (several: ``extra``)."""
        fields: dict = {"center": Pt2D(f.x1, f.y1), "rotation_deg": 0.0, "corner_radius_pct": 0}
        if shape.pad is not None:
            code, w, h, pct = shape.pad
            fields.update(shape=code, width_mm=w, height_mm=h, corner_radius_pct=pct,
                          rotation_deg=_pad_rotation(f))
            return fields
        pieces = _polygons(_placed(shape.geometry, f))
        x0, y0, x1, y1 = _placed(shape.geometry, f).bounds
        if len(pieces) == 1:
            p = pieces[0]
            fields.update(shape=SHAPE_RECT, width_mm=x1 - x0, height_mm=y1 - y0,
                          custom_outlines=((layer_id, tuple(_pt(q) for q in p.exterior.coords[:-1]),
                                            tuple(tuple(_pt(q) for q in r.coords[:-1])
                                                  for r in p.interiors)),))
            return fields
        side = max(min(x1 - x0, y1 - y0) / 4.0, 1e-3)
        fields.update(shape=SHAPE_RECT, width_mm=side, height_mm=side, extra=pieces)
        return fields

    def _build_negative_layers(self, outline_poly) -> None:
        """Copper of the negative layers: the outline less the features."""
        from shapely.geometry import Point
        from shapely.prepared import prep

        for li, feats in self.negative_layers:
            row = self.copper[li]
            if outline_poly is None:
                self.notes.append(f"ODB++: {row.label} is a negative layer and the job has no "
                                  "board outline to cut it from; the layer has no copper.")
                continue
            clear = self._features_geometry(feats)
            copper = outline_poly if clear is None else outline_poly.difference(clear)
            pieces = _polygons(copper)
            fast = [prep(p) for p in pieces]
            votes: list[dict[int, int]] = [{} for _ in pieces]
            for h in self.holes:
                if h.kind == HOLE_NPTH or not h.top <= li <= h.bottom:
                    continue
                pt = Point(h.x, h.y)
                at = next((k for k, p in enumerate(fast) if p.contains(pt)), None)
                if at is None:
                    h.off.add(li)                   # in a clearance: not joined here
                    continue
                net = self._hole_net(h)
                if net != NO_NET:
                    votes[at][net] = votes[at].get(net, 0) + 1
            for p, v in zip(pieces, votes, strict=True):
                net = max(v, key=lambda k: v[k]) if v else NO_NET
                self.regions[li].append((p, net))
            self.notes.append(f"ODB++: {row.label} is a negative layer; its copper is the "
                              f"board outline less its features ({len(pieces)} pieces).")

    def _hole_net(self, h: _Hole) -> int:
        net = self._net(h.net)
        if net == NO_NET:
            for _shape, _f, pad_net, toe in h.pads.values():
                net = pad_net if pad_net != NO_NET else self._toeprint(toe)[2]
                if net != NO_NET:
                    break
        if net == NO_NET:
            net = self._toeprint(h.toeprint)[2]
        return net

    # --- output -----------------------------------------------------------------------

    def _joined_without_pad(self, h: _Hole, li: int, net: int) -> bool:
        """True when the hole stands in copper of its own net on a layer
        where it has no pad (a pour that takes the barrel directly)."""
        from shapely.geometry import Point

        if net == NO_NET:
            return False
        pt = Point(h.x, h.y)
        for p, n in self.regions[li]:
            if n != net:
                continue
            x0, y0, x1, y1 = p.bounds
            if x0 <= h.x <= x1 and y0 <= h.y <= y1 and p.contains(pt):
                return True
        return False

    def _slot_centres(self, h: _Hole) -> list[Pt2D]:
        if h.end is None:
            return [Pt2D(h.x, h.y)]
        length = math.hypot(h.end[0] - h.x, h.end[1] - h.y)
        count = max(2, min(MAX_SLOT_STAMPS, int(math.ceil(length / max(h.diameter_mm / 2, 1e-3))) + 1))
        return [Pt2D(h.x + (h.end[0] - h.x) * k / (count - 1),
                     h.y + (h.end[1] - h.y) * k / (count - 1)) for k in range(count)]

    def _emit_holes(self) -> tuple[list[RawVia], list[RawPad], list[RawHole],
                                   list[RawShapeBasedRegion]]:
        vias: list[RawVia] = []
        pads: list[RawPad] = []
        npth: list[RawHole] = []
        extra: list[RawShapeBasedRegion] = []
        negative = {li for li, _f in self.negative_layers}
        n = len(self.copper)
        for h in self.holes:
            kind = h.kind
            if kind is None:
                if not h.pads:
                    kind = HOLE_NPTH
                elif h.toeprint is not None or any(t is not None for *_x, t in h.pads.values()):
                    kind = HOLE_PLATED
                else:
                    kind = HOLE_VIA
            if kind == HOLE_NPTH:
                npth.extend(RawHole(center=c, diameter_mm=h.diameter_mm)
                            for c in self._slot_centres(h))
                continue
            net = self._hole_net(h)
            # Layers of the span the barrel does not join: a negative layer's
            # clearance, or a layer with neither a pad nor copper of its net.
            off = set(h.off)
            if h.pads or h.touch:
                for li in range(h.top, h.bottom + 1):
                    if li in h.pads or li in h.touch or li in negative:
                        continue
                    if not self._joined_without_pad(h, li, net):
                        off.add(li)
            top_id, bottom_id = self.lid[h.top], self.lid[h.bottom]
            if kind == HOLE_VIA or not h.pads:
                if h.pads:
                    shape = h.pads[min(h.pads)][0]
                    diameter = max(min(shape.width_mm, shape.height_mm), h.diameter_mm)
                else:
                    diameter = h.diameter_mm
                for c in self._slot_centres(h):
                    vias.append(RawVia(
                        center=c, diameter_mm=diameter if h.end is None else h.diameter_mm,
                        hole_diameter_mm=h.diameter_mm, layer_start=top_id, layer_end=bottom_id,
                        net_index=net,
                        unconnected_layer_ids=tuple(self.lid[i] for i in sorted(off))))
                continue
            first = min(h.pads)
            shape, f, _pad_net, toe = h.pads[first]
            comp, pin, _toe_net = self._toeprint(toe if toe is not None else next(
                (t for *_x, t in h.pads.values() if t is not None), h.toeprint))
            fields = self._pad_fields(shape, f, self.lid[first])
            base = (fields["shape"], round(fields["width_mm"], 6), round(fields["height_mm"], 6),
                    fields["corner_radius_pct"])
            variations: list[tuple[int, int, float, float, int]] = []
            outlines = list(fields.get("custom_outlines", ()))
            for piece in fields.pop("extra", ()):
                extra.append(_region(piece, self.lid[first], net))
            for li in range(h.top, h.bottom + 1):
                if li == first:
                    continue
                if li in off:
                    variations.append((self.lid[li], fields["shape"], 0.0, 0.0, 0))
                    continue
                if li not in h.pads:
                    continue
                s2, f2, _n2, _t2 = h.pads[li]
                other = self._pad_fields(s2, f2, self.lid[li])
                for piece in other.pop("extra", ()):
                    extra.append(_region(piece, self.lid[li], net))
                outlines.extend(other.get("custom_outlines", ()))
                key = (other["shape"], round(other["width_mm"], 6), round(other["height_mm"], 6),
                       other["corner_radius_pct"])
                if key != base or other.get("custom_outlines"):
                    variations.append((self.lid[li], other["shape"], other["width_mm"],
                                       other["height_mm"], other["corner_radius_pct"]))
            through = h.top == 0 and h.bottom == n - 1
            slot = h.end is not None
            length = math.hypot(h.end[0] - h.x, h.end[1] - h.y) if slot else 0.0
            angle = math.degrees(math.atan2(h.end[1] - h.y, h.end[0] - h.x)) if slot else 0.0
            if slot:
                # A slot is drawn from end to end; its pad sits at its middle.
                fields["center"] = Pt2D((h.x + h.end[0]) / 2, (h.y + h.end[1]) / 2)
            fields["custom_outlines"] = tuple(outlines)
            pads.append(RawPad(
                hole_mm=h.diameter_mm, layer_id=MULTI_LAYER_PAD_LAYER_ID, net_index=net,
                designator=pin, component_index=comp, is_through_hole=True, is_smt=False,
                is_plated=True, hole_shape=2 if slot else 0,
                slot_length_mm=length + h.diameter_mm if slot else 0.0,
                slot_rotation_deg=(angle - fields["rotation_deg"]) % 360.0 if slot else 0.0,
                layer_variations=tuple(variations), **fields))
            if slot or not through:
                # The barrel of a slot bridges the layers along its length (as
                # the Allegro path stamps it); a pin that does not go through
                # the whole board keeps its span as a barrel.
                for c in self._slot_centres(h):
                    vias.append(RawVia(
                        center=c, diameter_mm=h.diameter_mm, hole_diameter_mm=h.diameter_mm,
                        layer_start=top_id, layer_end=bottom_id, net_index=net,
                        unconnected_layer_ids=tuple(self.lid[i] for i in sorted(off))))
        return vias, pads, npth, extra

    def _bind_parts_by_place(self) -> None:
        """Give a pin's pad its part and pin name by position, where the
        job's eda/data links no feature to the toeprint."""
        n = len(self.copper)
        for side, parts in self.parts.items():
            li = 0 if side == "T" else n - 1
            for ci, part in enumerate(parts):
                for ti, t in enumerate(part.toeprints):
                    linked = self.eda.toeprints.get((side, ci, ti))
                    if linked is not None and linked[1]:
                        continue
                    kx, ky = self._key(t.x, t.y)
                    hit = next((self.smd_at[(li, kx + dx, ky + dy)]
                                for dx in (0, -1, 1) for dy in (0, -1, 1)
                                if (li, kx + dx, ky + dy) in self.smd_at), None)
                    if hit is not None:
                        pad = self.smd[hit]
                        if pad["component_index"] < 0:
                            pad["component_index"] = self.part_base[side] + ci
                            pad["designator"] = t.name
                            if pad["net_index"] == NO_NET:
                                pad["net_index"] = self._net(t.net)
                        continue
                    hole = self._hole_at(t.x, t.y, li)
                    if hole is not None and hole.toeprint is None:
                        hole.toeprint = (side, ci, ti)
                        if hole.kind is None:
                            hole.kind = HOLE_PLATED

    def _outline(self, step: str):
        """``(outline points, cut-out regions, shapely polygon or None)``
        from the step's profile ("<step_name>/profile")."""
        feats = self._layer_features(f"steps/{step}/profile")
        surface = next((f for f in (feats.features if feats else ()) if f.kind == op.SURFACE), None)
        polys = surface_polygons(surface, 0.01) if surface is not None else []
        if not polys:
            self.notes.append("ODB++: the step has no profile, so the board has no outline.")
            return (), (), None
        poly = max(polys, key=lambda p: p.area)
        outline = tuple(_pt(p) for p in poly.exterior.coords[:-1])
        cutouts = tuple(
            RawRegion(outline=tuple(_pt(p) for p in r.coords[:-1]), holes=(), layer_id=0,
                      net_index=NO_NET, kind=0, is_polygon_outline=False, is_keepout=False,
                      is_board_cutout=True)
            for r in poly.interiors)
        return outline, cutouts, poly

    def project(self) -> ExtractedProject:
        job = self.job
        self._read_matrix()
        info = _key_values(job.text("misc/info") or "")
        self.default_mm = op.units_scale(info.get("units"), op.INCH_MM)
        major = info.get("odb_version_major", "")
        version = ".".join(v for v in (major, info.get("odb_version_minor", "")) if v)
        if major not in ("7", "8"):
            self.notes.append(
                "ODB++: the job says it is format version "
                f"{version or 'unknown'}; FYSA was written from version 8.1 and checked "
                "on 8.1 jobs only.")
        step = self._pick_step()
        board_rows = [la for la in self.layers if la.context == "BOARD"]
        self.copper = [la for la in board_rows if la.type in COPPER_TYPES]
        n = len(self.copper)
        if n == 0:
            raise OdbppError(f"{job.name} has no copper layer in its matrix "
                             "(no BOARD layer of type SIGNAL, POWER_GROUND or MIXED).")
        if n > MAX_COPPER_LAYERS:
            raise OdbppError(f"{job.name} has {n} copper layers; FYSA models up to "
                             f"{MAX_COPPER_LAYERS}.")
        self.lid = [layer_id_of(i, n) for i in range(n)]
        ids = {la.name: self.lid[i] for i, la in enumerate(self.copper)}
        stackup, plies, stack_notes = read_stack(job, step, board_rows, ids, self.default_mm)
        self.notes[:0] = stack_notes

        self._read_nets(step)
        self._read_parts(step, board_rows, board_rows.index(self.copper[0]))
        self._read_holes(step, board_rows)
        self._apply_backdrills()
        self._read_copper(step)
        self._bind_parts_by_place()
        outline, cutouts, outline_poly = self._outline(step)
        self._build_negative_layers(outline_poly)
        vias, th_pads, npth, extra = self._emit_holes()

        regions: list[RawShapeBasedRegion] = []
        for li, items in enumerate(self.regions):
            regions.extend(_region(p, self.lid[li], net) for p, net in items)
        regions.extend(extra)
        pads: list[RawPad] = []
        for fields in self.smd:
            for piece in fields.pop("extra", ()):
                regions.append(_region(piece, fields["layer_id"], fields["net_index"]))
            pads.append(RawPad(**fields))
        pads.extend(th_pads)

        components: list[RawPcbComponent] = []
        not_fitted: list[str] = []
        for side in ("T", "B"):
            for c in self.parts[side]:
                params = dict(c.properties)
                if c.part and c.part.strip("?"):
                    params.setdefault("PartNumber", c.part)
                package = (self.eda.packages[c.package]
                           if 0 <= c.package < len(self.eda.packages) else "")
                components.append(RawPcbComponent(
                    designator=c.refdes, center=Pt2D(c.x, c.y),
                    rotation_deg=(-c.rotation_cw) % 360.0,
                    layer_name="BOTTOM" if side == "B" else "TOP", footprint=package,
                    source_designator=c.refdes, parameters=params))
                if ".no_pop" in c.attributes:
                    not_fitted.append(c.refdes)

        if self._unknown_symbols:
            names = list(self._unknown_symbols)
            self.notes.append(
                f"ODB++: {len(names)} symbols are neither standard symbols FYSA draws nor in "
                "the job's symbols folder; features drawn with them are left out: "
                + ", ".join(names[:8]) + (" ..." if len(names) > 8 else "") + ".")
        if self._rough_symbols:
            names = list(self._rough_symbols)
            self.notes.append(
                f"ODB++: {len(names)} solder stencil symbols are drawn as plain rectangles: "
                + ", ".join(names[:8]) + (" ..." if len(names) > 8 else "") + ".")

        log.info("ODB++ extract (%s, step %s): %d tracks, %d arcs, %d vias, %d regions, "
                 "%d pads, %d parts, %d nets, %d copper layers", job.name, step,
                 len(self.tracks), len(self.arcs), len(vias), len(regions), len(pads),
                 len(components), len(self.nets), n)
        return ExtractedProject(
            prjpcb_path=job.path,
            pcbdoc_path=job.path,
            tracks=tuple(self.tracks),
            arcs=tuple(self.arcs),
            vias=tuple(vias),
            pads=tuple(pads),
            regions=cutouts,
            shape_based_regions=tuple(regions),
            fills=(),
            pcb_components=tuple(components),
            nets=tuple(self.nets),
            stackup=stackup,
            sch_components=(),
            compiled_netlist=None,
            board_origin_mm=Pt2D(0.0, 0.0),
            board_outline=outline,
            texts=(),
            npth_holes=tuple(npth),
            load_notes=tuple(self.notes),
            not_fitted_designators=tuple(not_fitted),
            stack_plies=plies,
        )


def _to_int(text: str | None, default: int) -> int:
    try:
        return int(text or "")
    except ValueError:
        return default


def _key_values(text: str) -> dict[str, str]:
    return op.parse_structured(text)[0]


def extract_odbpp_project(path: str | Path) -> ExtractedProject:
    """Read an ODB++ job (its folder, its ``matrix`` file, or an archive of
    it) into an :class:`ExtractedProject`."""
    return _Reader(OdbJob.open(path)).project()
