# Adapted from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/features.py at commit
# b2ab0a4: what its realistic board needs. AGPL-3.0-or-later; see NOTICE.
"""What the realistic board (:mod:`fysa.viewer.realistic`) shows on each face:
the solder mask's openings, the pads' footprints, the silkscreen and
designators in their printed shapes, and the drilled holes.

No Qt widgets here, so it can be built on a thread of its own. The layer
views' features are :mod:`fysa.viewer.features`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import shapely
from shapely.geometry.base import BaseGeometry

from fysa.board import Board
from fysa.viewer import features as layer_features
from fysa.viewer.features import (
    BOTTOM,
    BOTTOM_OVERLAY_LAYER_ID,
    TOP,
    TOP_OVERLAY_LAYER_ID,
    FeatureMesh,
    _circle,
    _pad_sides,
    pad_polygon,
    silk_lines,
    text_row,
)

#: A row that is shown (the layer views' "everywhere").
ON = "all"
TOP_SOLDER_LAYER_ID = 37
BOTTOM_SOLDER_LAYER_ID = 38

#: (key, label, has Top / Bottom sides) - the realistic board's rows.
ROWS: list[tuple[str, str, bool]] = [
    ("soldermask", "Solder mask", True),
    ("copper", "Copper", True),
    ("pads", "Pads", True),
    ("silkscreen", "Overlay", True),
    ("designators", "Designators", True),
    ("vias", "Vias", False),
    ("pths", "Plated TH", False),
    ("npth", "Non Plated TH", False),
]
DEFAULT_COLOURS = {**layer_features.DEFAULT_COLOURS, "soldermask": (0.50, 0.00, 0.50),
                   "copper": (0xC2 / 255, 0x7A / 255, 0x45 / 255)}


@dataclass(frozen=True)
class FeatureStyle:
    """How one row (or one side of a split row, or one via kind) is drawn."""
    vis: str | None
    rgb: tuple[float, float, float]
    alpha: float = 1.0
    solid: bool = True


@dataclass
class Artwork:
    #: ``(key, side)`` -> mesh, for silkscreen and designators.
    meshes: dict[tuple[str, str], FeatureMesh] = field(default_factory=dict)
    #: The solder mask's openings on each side, one geometry each.
    mask_openings: dict[str, BaseGeometry] = field(default_factory=dict)
    pad_shapes: dict[str, list[BaseGeometry]] = field(default_factory=dict)
    #: (face, row, via kind or "", tented) keeps the drill controls independent.
    drills: dict[tuple[str, str, str, bool], FeatureMesh] = field(default_factory=dict)
    via_kind_counts: dict[str, int] = field(default_factory=dict)


def _mesh_from(key: str, side: str, geoms: list[BaseGeometry]) -> FeatureMesh:
    return layer_features._mesh_from(key, side, geoms, ["" for _ in geoms])


def board_shape(board: Board) -> BaseGeometry | None:
    """The board's face: its outline less its cutouts."""
    from fysa.geometry.altium_geometry import _region_polygon, _shape_based_region_polygon
    x = board.extract
    if len(x.board_outline) < 3:
        return None
    face = shapely.Polygon([(p.x, p.y) for p in x.board_outline]).buffer(0)
    holes = [g for g in (
        *(_region_polygon(r) for r in x.regions if r.is_board_cutout),
        *(_shape_based_region_polygon(r) for r in x.shape_based_regions if r.is_board_cutout),
    ) if not g.is_empty]
    if holes:
        face = face.difference(shapely.union_all(holes))
    return None if face.is_empty else face


def build_artwork(board: Board) -> Artwork:
    from fysa.importers.design_source import KICAD
    from fysa.viewer.text_geometry import text_shape
    x = board.extract
    cu = [c.layer_id for c in board.stackup.copper]
    top_id, bottom_id = (cu[0], cu[-1]) if cu else (1, 32)
    pads: dict[str, list[BaseGeometry]] = {TOP: [], BOTTOM: []}
    for p in x.pads:
        for side in _pad_sides(p, top_id, bottom_id):
            pads[side].append(pad_polygon(p))
    ink = {"silkscreen": silk_lines(x), "designators": {TOP: [], BOTTOM: []}}
    for side, layer_id in ((TOP, TOP_OVERLAY_LAYER_ID), (BOTTOM, BOTTOM_OVERLAY_LAYER_ID)):
        ink["silkscreen"][side] += _layer_areas(x, layer_id)
    # KiCad anchors a text at its middle, Altium at its corner.
    centred = board.kind == KICAD
    for t in x.texts:
        row = text_row(t)
        shape = text_shape(t, centred=centred) if row is not None else None
        if row is not None and shape is not None and not shape.is_empty:
            ink[row[0]][row[1]].append(shape)
    drills, counts = _holes(x, top_id, bottom_id, cu)
    return Artwork(
        meshes={(key, side): _mesh_from(key, side, geoms)
                for key, sides in ink.items() for side, geoms in sides.items()},
        mask_openings=mask_openings(board), pad_shapes=pads, drills=drills,
        via_kind_counts=counts)


def _layer_areas(x, layer_id: int) -> list[BaseGeometry]:
    """The regions, shape-based regions and fills drawn on *layer_id*
    (a silkscreen or mask layer) as shapes, and its tracks and arcs."""
    from fysa.geometry.altium_geometry import (
        _arc_polygon,
        _fill_polygon,
        _region_polygon,
        _shape_based_region_polygon,
        _track_polygon,
    )
    out: list[BaseGeometry] = []
    for r in getattr(x, "regions", ()) or ():
        if r.layer_id == layer_id and not r.is_keepout and len(r.outline) >= 3:
            out.append(_region_polygon(r))
    for r in getattr(x, "shape_based_regions", ()) or ():
        if r.layer_id == layer_id and not r.is_keepout and len(r.outline) >= 3:
            out.append(_shape_based_region_polygon(r))
    for f in getattr(x, "fills", ()) or ():
        if f.layer_id == layer_id and not f.is_keepout:
            fill = _fill_polygon(f)
            if fill is not None:
                out.append(fill)
    if layer_id in (TOP_SOLDER_LAYER_ID, BOTTOM_SOLDER_LAYER_ID):
        # The overlay's tracks and arcs are taken above (at a least width).
        for t in x.tracks:
            if t.layer_id == layer_id and not t.is_keepout and t.width_mm > 0:
                out.append(_track_polygon(t))
        for a in x.arcs:
            if a.layer_id == layer_id and not a.is_keepout and a.width_mm > 0:
                out.append(_arc_polygon(a))
    return [g for g in out if g is not None and not g.is_empty]


def _grown(g: BaseGeometry, by: float) -> BaseGeometry:
    return g.buffer(by, quad_segs=4, join_style="mitre", mitre_limit=1.5) if by else g


def mask_openings(board: Board) -> dict[str, BaseGeometry]:
    """The solder mask's openings on each side: what is drawn on the
    side's mask layer, and (unless the design's mask came from a mask file,
    :attr:`~fysa.importers.altium.extract.ExtractedProject.mask_from_layer`)
    every pad open there and every untented via reaching the side, grown by
    its mask expansion."""
    x = board.extract
    cu = [c.layer_id for c in board.stackup.copper]
    top_id, bottom_id = (cu[0], cu[-1]) if cu else (1, 32)
    exact = set(getattr(x, "mask_from_layer", ()) or ())
    out: dict[str, BaseGeometry] = {}
    for side, mask_id, sname in ((TOP, TOP_SOLDER_LAYER_ID, "top"),
                                 (BOTTOM, BOTTOM_SOLDER_LAYER_ID, "bottom")):
        geoms = _layer_areas(x, mask_id)
        if sname not in exact:
            attr = "mask_open_top" if side == TOP else "mask_open_bottom"
            for p in x.pads:
                if side in _pad_sides(p, top_id, bottom_id) and getattr(p, attr, True):
                    geoms.append(_grown(pad_polygon(p),
                                        float(getattr(p, "mask_expansion_mm", 0.0) or 0.0)))
            outer = top_id if side == TOP else bottom_id
            for v in x.vias:
                if (getattr(v, attr, False) and outer in (v.layer_start, v.layer_end)
                        and v.diameter_mm > 0):
                    exp = float(getattr(v, "mask_expansion_mm", 0.0) or 0.0)
                    geoms.append(_circle(v.center.x, v.center.y, v.diameter_mm + 2 * exp))
        geoms = [g for g in geoms if not g.is_empty]
        out[side] = (shapely.union_all(geoms) if geoms
                     else shapely.geometry.GeometryCollection())
    return out


def _pad_hole(p) -> BaseGeometry:
    if p.hole_shape == 2 and p.slot_length_mm > p.hole_mm:
        half = (p.slot_length_mm - p.hole_mm) / 2
        a = math.radians(p.rotation_deg + p.slot_rotation_deg)
        return shapely.LineString(
            [(p.center.x - half * math.cos(a), p.center.y - half * math.sin(a)),
             (p.center.x + half * math.cos(a), p.center.y + half * math.sin(a))]
        ).buffer(p.hole_mm / 2, quad_segs=6)
    return _circle(p.center.x, p.center.y, p.hole_mm)


def holes_by_span(board: Board) -> dict[tuple[str, str, tuple[int, ...]], FeatureMesh]:
    """Every drilled hole, by (row, via kind or "", the copper layers it goes
    through), for a board cut back to an inner layer."""
    from fysa.viewer.fypa_copies.via_kinds import classify_via, via_layer_span

    x = board.extract
    cu = [c.layer_id for c in board.stackup.copper]
    through = tuple(cu)
    found: dict[tuple[str, str, tuple[int, ...]], list[BaseGeometry]] = {}
    for v in x.vias:
        if v.hole_diameter_mm > 0:
            span = via_layer_span(v.layer_start, v.layer_end, cu)
            kind = classify_via(v.layer_start, v.layer_end, span, cu, v.hole_diameter_mm)
            found.setdefault(("vias", kind, tuple(span)), []).append(
                _circle(v.center.x, v.center.y, v.hole_diameter_mm))
    for p in x.pads:
        if p.hole_mm > 0:
            row = "pths" if p.is_plated else "npth"
            found.setdefault((row, "", through), []).append(_pad_hole(p))
    for h in getattr(x, "npth_holes", ()) or ():
        found.setdefault(("npth", "", through), []).append(
            _circle(h.center.x, h.center.y, h.diameter_mm))
    return {key: _mesh_from(key[0], TOP, g) for key, g in found.items()}


def _holes(x, top_id: int, bottom_id: int, layers: list[int]
           ) -> tuple[dict[tuple[str, str, str, bool], FeatureMesh], dict[str, int]]:
    """Only surface-reaching drills are visible on the manufactured board."""
    from fysa.viewer.fypa_copies.via_kinds import classify_via, via_layer_span

    found: dict[tuple[str, str, str, bool], list[BaseGeometry]] = {}
    counts: dict[str, int] = {}
    for side, outer, attr in ((TOP, top_id, "mask_open_top"),
                              (BOTTOM, bottom_id, "mask_open_bottom")):
        for v in x.vias:
            if v.hole_diameter_mm > 0 and outer in (v.layer_start, v.layer_end):
                span = via_layer_span(v.layer_start, v.layer_end, layers)
                kind = classify_via(v.layer_start, v.layer_end, span, layers, v.hole_diameter_mm)
                if side == TOP or top_id not in (v.layer_start, v.layer_end):
                    counts[kind] = counts.get(kind, 0) + 1
                key = (side, "vias", kind, not getattr(v, attr, False))
                found.setdefault(key, []).append(_circle(v.center.x, v.center.y, v.hole_diameter_mm))
        for p in x.pads:
            if p.hole_mm > 0:
                hole = _pad_hole(p)
                row = "pths" if p.is_plated else "npth"
                covered = bool(p.is_plated and not getattr(p, attr, True))
                found.setdefault((side, row, "", covered), []).append(hole)
        for h in getattr(x, "npth_holes", ()) or ():
            found.setdefault((side, "npth", "", False), []).append(
                _circle(h.center.x, h.center.y, h.diameter_mm))
    return {key: _mesh_from(key[1], key[0], g) for key, g in found.items()}, counts
