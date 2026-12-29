"""Board features (the Board Features control): pads, components,
silkscreen, designators, vias, plated and non-plated holes, board outline.

No Qt here. Rows follow FYPA's Board Features control
(:data:`FEATURE_ROWS`, from fypa/viewer/overlays.py ``_OVERLAY_LAYERS``):
Components, Pads, Overlay (silkscreen) and Designators split into Top and
Bottom; Vias (with a sub-row per via kind), Plated TH, Non Plated TH and the
board outline are through features.

Each feature is a :class:`FeatureMesh` - triangles for the solid style,
outline segments for the wire style - built item by item, so the canvas can
draw only the items on given nets (the "selected signals only" eye). Texts
(designators, silkscreen strings) are kept as records and drawn as text.

Geometry follows FYPA's loader (``_build_overlay_records``): a component's
outline is the bounding box of its pads; silkscreen is the tracks and arcs on
the overlay layers (Altium 33 / 34); designators are the designator texts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

from fysa.board import Board
from fysa.importers.altium.extract import NO_NET, RawPad, RawText
from fysa.viewer.fypa_copies.via_kinds import classify_via, via_layer_span

TOP = "top"
BOTTOM = "bottom"
BOTH = "both"

#: (key, label, has Top / Bottom sides) - FYPA's Board Features rows.
FEATURE_ROWS: list[tuple[str, str, bool]] = [
    ("components", "Components", True),
    ("pads", "Pads", True),
    ("silkscreen", "Overlay", True),
    ("designators", "Designators", True),
    ("vias", "Vias", False),
    ("pths", "Plated TH", False),
    ("npth", "Non Plated TH", False),
    ("board_outline", "Board outline", False),
]
#: Rows with no per-net association: no "selected signals only" eye.
NO_NET_ROWS = frozenset({"board_outline", "silkscreen", "npth"})
#: Rows with no wire / solid choice (FYPA: outline ribbon, via markers).
NO_FILL_ROWS = frozenset({"board_outline", "vias", "pths"})

# FYPA's default colours (fypa/viewer/overlays.py), RGB 0..1.
DEFAULT_COLOURS: dict[str, tuple[float, float, float]] = {
    "silkscreen": (1.00, 1.00, 0.00),
    "pads": (1.00, 0.82, 0.29),
    "components": (0.00, 0.50, 0.00),
    "designators": (1.00, 1.00, 1.00),
    "vias": (1.00, 0x8C / 255, 0.00),
    "pths": (0xB8 / 255, 0xB8 / 255, 0xB8 / 255),
    "npth": (0.00, 0x91 / 255, 0x90 / 255),
    "board_outline": (0.50, 0.00, 0.00),
}
DEFAULT_BOTTOM_COLOURS: dict[str, tuple[float, float, float]] = {
    "silkscreen": (0.50, 0.50, 0.00),
    "components": (0.0, 0x57 / 255, 0.0),
    "pads": (0xB0 / 255, 0x89 / 255, 0x16 / 255),
    "designators": (0xC0 / 255, 0xC0 / 255, 0xC0 / 255),
}
#: Rows that start in wire style (FYPA: components read as outlines).
WIRE_BY_DEFAULT = frozenset({"components"})
#: Rows shown when a design opens (FYPA starts vias / PTHs on).
DEFAULT_VISIBLE = {"vias": "all", "pths": "all", "board_outline": "all"}

TOP_OVERLAY_LAYER_ID = 33
BOTTOM_OVERLAY_LAYER_ID = 34
MULTI_LAYER_ID = 74
_SILK_MIN_WIDTH_MM = 0.05
_CIRCLE_SEGS = 24


@dataclass
class FeatureMesh:
    """One feature on one side (or one via kind). Item *i* owns triangles
    ``tri_first[i] .. + tri_count[i]`` (vertex indices into ``tris``) and
    outline segments ``edge_first[i] .. + edge_count[i]``."""
    key: str
    side: str
    kind: str = ""
    tris: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), np.float32))
    edges: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), np.float32))
    tri_first: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int32))
    tri_count: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int32))
    edge_first: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int32))
    edge_count: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int32))
    nets: list[str] = field(default_factory=list)
    #: Layer ids at which a through feature is drawn in 3D (vias: their ends).
    z_layers: tuple[int, ...] = ()
    #: Vias only, per item: the centre and the hole's diameter (mm).
    centres: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    holes: np.ndarray = field(default_factory=lambda: np.zeros(0))

    @property
    def n_items(self) -> int:
        return len(self.nets)

    def items_on(self, nets: frozenset[str]) -> np.ndarray:
        return np.array([i for i, n in enumerate(self.nets) if n in nets], dtype=np.int64)


@dataclass
class TextRecord:
    key: str               # "designators" | "silkscreen"
    side: str
    text: str
    x: float
    y: float
    height_mm: float
    rotation_deg: float
    mirrored: bool
    nets: tuple[str, ...] = ()


@dataclass
class BoardFeatures:
    meshes: dict[tuple[str, str, str], FeatureMesh]
    texts: list[TextRecord]
    via_kind_counts: dict[str, int]


def _mesh_from(key: str, side: str, geoms: list[BaseGeometry], nets: list[str],
               kind: str = "", z_layers: tuple[int, ...] = ()) -> FeatureMesh:
    tri_parts, edge_parts = [], []
    tf, tc, ef, ec = [], [], [], []
    nt = ne = 0
    for g in geoms:
        t = _tris(g)
        e = _edges(g)
        tf.append(nt)
        tc.append(len(t))
        ef.append(ne)
        ec.append(len(e))
        nt += len(t)
        ne += len(e)
        tri_parts.append(t)
        edge_parts.append(e)
    return FeatureMesh(
        key=key, side=side, kind=kind,
        tris=(np.concatenate(tri_parts).astype(np.float32) if nt else
              np.zeros((0, 2), np.float32)),
        edges=(np.concatenate(edge_parts).astype(np.float32) if ne else
               np.zeros((0, 2), np.float32)),
        tri_first=np.array(tf, np.int32), tri_count=np.array(tc, np.int32),
        edge_first=np.array(ef, np.int32), edge_count=np.array(ec, np.int32),
        nets=list(nets), z_layers=z_layers)


def _tris(g: BaseGeometry) -> np.ndarray:
    if g.is_empty:
        return np.zeros((0, 2))
    t = shapely.get_parts(shapely.constrained_delaunay_triangles(g))
    if len(t) == 0:
        return np.zeros((0, 2))
    return shapely.get_coordinates(shapely.get_exterior_ring(t)).reshape(-1, 4, 2)[:, :3, :] \
        .reshape(-1, 2)


def _edges(g: BaseGeometry) -> np.ndarray:
    from fysa.viewer.copper import outline_segments
    return outline_segments(g)


def pad_polygon(p: RawPad) -> BaseGeometry:
    """A pad's outline: round (circle or obround), rectangle (with its corner
    radius), or octagon; rotated to the pad's angle. A custom pad's is its
    own: the size it is stored with is only its anchor's."""
    if p.custom_outlines:
        from fysa.geometry.altium_geometry import _pad_polygon
        own = _pad_polygon(p)
        if own is not None and not own.is_empty:
            return own
    w, h = max(p.width_mm, 1e-4), max(p.height_mm, 1e-4)
    cx, cy = p.center.x, p.center.y
    if p.shape == 1:                          # round / obround
        if abs(w - h) < 1e-6:
            g = shapely.Point(0, 0).buffer(w / 2, quad_segs=6)
        else:
            r = min(w, h) / 2
            dx, dy = (w / 2 - r, 0.0) if w > h else (0.0, h / 2 - r)
            g = shapely.LineString([(-dx, -dy), (dx, dy)]).buffer(r, quad_segs=6)
    elif p.shape == 3:                        # octagonal
        c = min(w, h) / 4
        g = shapely.Polygon([(-w / 2 + c, -h / 2), (w / 2 - c, -h / 2), (w / 2, -h / 2 + c),
                             (w / 2, h / 2 - c), (w / 2 - c, h / 2), (-w / 2 + c, h / 2),
                             (-w / 2, h / 2 - c), (-w / 2, -h / 2 + c)])
    else:
        r = min(w, h) / 2 * max(0, min(100, p.corner_radius_pct)) / 100.0
        g = shapely.box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r)
        g = g.buffer(r, quad_segs=4) if r > 0 else shapely.box(-w / 2, -h / 2, w / 2, h / 2)
    if p.rotation_deg:
        a = math.radians(p.rotation_deg)
        ca, sa = math.cos(a), math.sin(a)
        g = shapely.affinity.affine_transform(g, [ca, -sa, sa, ca, 0, 0])
    return shapely.affinity.translate(g, cx, cy)


def pad_box(p: RawPad) -> list[tuple[float, float]]:
    """Two opposite corners of a square round a pad at any angle, or of a
    custom pad's own bounds: the points a part's outline is drawn from."""
    if p.custom_outlines:
        x0, y0, x1, y1 = pad_polygon(p).bounds
        return [(x0, y0), (x1, y1)]
    half = 0.5 * math.hypot(p.width_mm, p.height_mm)
    return [(p.center.x - half, p.center.y - half), (p.center.x + half, p.center.y + half)]


def _circle(x: float, y: float, d: float) -> BaseGeometry:
    return shapely.Point(x, y).buffer(max(d, 1e-4) / 2, quad_segs=_CIRCLE_SEGS // 4)


def _pad_sides(p: RawPad, top_id: int, bottom_id: int) -> list[str]:
    if p.layer_id == MULTI_LAYER_ID or p.is_through_hole:
        return [TOP, BOTTOM]
    if p.layer_id == top_id:
        return [TOP]
    if p.layer_id == bottom_id:
        return [BOTTOM]
    return []


def silk_lines(x) -> dict[str, list[BaseGeometry]]:
    """The tracks and arcs on each silkscreen layer, at a width that shows."""
    silk: dict[str, list] = {TOP: [], BOTTOM: []}
    for t in x.tracks:
        if t.layer_id in (TOP_OVERLAY_LAYER_ID, BOTTOM_OVERLAY_LAYER_ID):
            side = TOP if t.layer_id == TOP_OVERLAY_LAYER_ID else BOTTOM
            silk[side].append(shapely.LineString([(t.a.x, t.a.y), (t.b.x, t.b.y)])
                              .buffer(max(t.width_mm, _SILK_MIN_WIDTH_MM) / 2, quad_segs=2))
    for a in x.arcs:
        if a.layer_id in (TOP_OVERLAY_LAYER_ID, BOTTOM_OVERLAY_LAYER_ID):
            side = TOP if a.layer_id == TOP_OVERLAY_LAYER_ID else BOTTOM
            sweep = (a.end_angle_deg - a.start_angle_deg) % 360.0 or 360.0
            n = max(4, int(sweep / 10))
            pts = [(a.center.x + a.radius_mm * math.cos(math.radians(a.start_angle_deg
                                                                     + sweep * i / n)),
                    a.center.y + a.radius_mm * math.sin(math.radians(a.start_angle_deg
                                                                     + sweep * i / n)))
                   for i in range(n + 1)]
            silk[side].append(shapely.LineString(pts)
                              .buffer(max(a.width_mm, _SILK_MIN_WIDTH_MM) / 2, quad_segs=2))
    return silk


def text_row(t: RawText) -> tuple[str, str] | None:
    """The row and side *t* is printed in, None for a text that is not on the
    silkscreen (a comment, or a special string Altium fills in later)."""
    if not t.text:
        return None
    if t.is_designator:
        below = (t.layer_id == BOTTOM_OVERLAY_LAYER_ID
                 or (t.layer_id != TOP_OVERLAY_LAYER_ID and t.is_mirrored))
        return "designators", BOTTOM if below else TOP
    if (t.layer_id in (TOP_OVERLAY_LAYER_ID, BOTTOM_OVERLAY_LAYER_ID)
            and not t.is_comment and not t.text.startswith(".")):
        return "silkscreen", TOP if t.layer_id == TOP_OVERLAY_LAYER_ID else BOTTOM
    return None


def build_features(board: Board) -> BoardFeatures:
    import shapely.affinity  # noqa: F401 - pad_polygon uses it

    x = board.extract
    cu = [c.layer_id for c in board.stackup.copper]
    top_id, bottom_id = (cu[0], cu[-1]) if cu else (1, 32)
    comps = x.pcb_components

    def net(ni: int) -> str:
        return board.net_name(ni) if ni != NO_NET else ""

    meshes: dict[tuple[str, str, str], FeatureMesh] = {}

    # Pads, per side.
    pads: dict[str, tuple[list, list]] = {TOP: ([], []), BOTTOM: ([], [])}
    comp_pts: dict[int, list[tuple[float, float]]] = {}
    comp_nets: dict[int, set[str]] = {}
    for p in x.pads:
        poly = pad_polygon(p)
        for side in _pad_sides(p, top_id, bottom_id):
            pads[side][0].append(poly)
            pads[side][1].append(net(p.net_index))
        if p.component_index >= 0:
            comp_pts.setdefault(p.component_index, []).extend(pad_box(p))
            comp_nets.setdefault(p.component_index, set()).add(net(p.net_index))
    for side, (g, n) in pads.items():
        meshes[("pads", side, "")] = _mesh_from("pads", side, g, n)

    # Components: pad bounding boxes (as FYPA), one item per net they touch
    # is not needed - the item's net is the first of its nets for filtering,
    # so a component shows when any of its nets is selected (see items_on).
    comp_geoms: dict[str, tuple[list, list]] = {TOP: ([], []), BOTTOM: ([], [])}
    comp_item_nets: dict[str, list[frozenset[str]]] = {TOP: [], BOTTOM: []}
    for ci, c in enumerate(comps):
        pts = comp_pts.get(ci)
        if not pts:
            continue
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        side = BOTTOM if str(c.layer_name).upper().startswith("B") else TOP
        comp_geoms[side][0].append(shapely.box(min(xs), min(ys), max(xs), max(ys)))
        comp_geoms[side][1].append(c.designator)
        comp_item_nets[side].append(frozenset(comp_nets.get(ci, set())))
    for side, (g, _des) in comp_geoms.items():
        m = _mesh_from("components", side, g, ["" for _ in g])
        m.nets = [_join(n) for n in comp_item_nets[side]]
        meshes[("components", side, "")] = m

    # Silkscreen: overlay-layer tracks and arcs.
    silk = silk_lines(x)
    for side, g in silk.items():
        meshes[("silkscreen", side, "")] = _mesh_from("silkscreen", side, g, ["" for _ in g])

    # Vias, by kind and span: in 3D each is drawn at both ends of its span
    # (a buried via between L5 and L8 sits on L5 and L8, not on the outside).
    by_span: dict[tuple[str, int, int], tuple[list, list, list]] = {}
    counts: dict[str, int] = {}
    for v in x.vias:
        span = via_layer_span(v.layer_start, v.layer_end, cu) or [top_id, bottom_id]
        kind = classify_via(v.layer_start, v.layer_end, span, cu, v.hole_diameter_mm)
        counts[kind] = counts.get(kind, 0) + 1
        bucket = by_span.setdefault((kind, span[0], span[-1]), ([], [], []))
        g = _circle(v.center.x, v.center.y, v.diameter_mm)
        if v.hole_diameter_mm > 0:
            g = g.difference(_circle(v.center.x, v.center.y, v.hole_diameter_mm))
        bucket[0].append(g)
        bucket[1].append(net(v.net_index))
        bucket[2].append((v.center.x, v.center.y, v.hole_diameter_mm or v.diameter_mm))
    for (kind, lo, hi), (g, n, at) in by_span.items():
        m = meshes[("vias", BOTH, f"{kind}|{lo}|{hi}")] = _mesh_from(
            "vias", BOTH, g, n, kind=kind, z_layers=(lo, hi))
        places = np.asarray(at, dtype=float)
        m.centres, m.holes = places[:, :2], places[:, 2]

    # Plated through holes (pad drills) and non-plated holes.
    pth_g, pth_n, npth_g = [], [], []
    for p in x.pads:
        if p.hole_mm <= 0:
            continue
        hole = _circle(p.center.x, p.center.y, p.hole_mm)
        if p.is_plated:
            pth_g.append(hole)
            pth_n.append(net(p.net_index))
        else:
            npth_g.append(hole)
    for h in x.npth_holes:
        npth_g.append(_circle(h.center.x, h.center.y, h.diameter_mm))
    meshes[("pths", BOTH, "")] = _mesh_from("pths", BOTH, pth_g, pth_n,
                                            z_layers=(top_id, bottom_id))
    meshes[("npth", BOTH, "")] = _mesh_from("npth", BOTH, npth_g, ["" for _ in npth_g],
                                            z_layers=(top_id, bottom_id))

    # Board outline, as a ring.
    if x.board_outline:
        ring = shapely.LinearRing([(q.x, q.y) for q in x.board_outline])
        outline = ring.buffer(0.05, quad_segs=1)
        meshes[("board_outline", BOTH, "")] = _mesh_from(
            "board_outline", BOTH, [outline], [""], z_layers=(top_id, bottom_id))

    # Texts.
    texts: list[TextRecord] = []
    for t in x.texts:
        row = text_row(t)
        if row is None:
            continue
        key, side = row
        nets = (tuple(sorted(comp_nets.get(t.component_index, set())))
                if key == "designators" else ())
        texts.append(TextRecord(key, side, t.text, t.center.x, t.center.y,
                                t.height_mm, t.rotation_deg, t.is_mirrored, nets))
    return BoardFeatures(meshes=meshes, texts=texts, via_kind_counts=counts)


def _join(nets: frozenset[str]) -> str:
    """A component item's "net" for filtering: all its nets, joined, so
    :func:`component_items_on` can test membership."""
    return "\x1f".join(sorted(nets))


def items_on(mesh: FeatureMesh, nets: frozenset[str]) -> np.ndarray:
    """Indices of the mesh's items on any of *nets* (a component counts when
    any of its pins is on one)."""
    if mesh.key == "components":
        return np.array([i for i, joined in enumerate(mesh.nets)
                         if any(n in nets for n in joined.split("\x1f") if n)], dtype=np.int64)
    return mesh.items_on(nets)


# --- cache (as the copper cache; building a large board's features takes ~4 s) --

FEATURES_CACHE_NAME = "features.pkl"


def load_or_build_features(board: Board, cache_dir, read_cache: bool = True) -> BoardFeatures:
    import hashlib
    import logging
    import pickle

    from fysa.atomic_write import replacing
    from pathlib import Path

    from fysa.viewer.copper import _copper_fingerprint

    log = logging.getLogger(__name__)
    fp = _copper_fingerprint(board) if cache_dir is not None else None
    if fp is not None:
        try:
            code = hashlib.sha1(Path(__file__).read_bytes()).hexdigest()
        except OSError:          # frozen build: the release version stands in
            from fysa import __version__
            code = __version__
        fp = dict(fp, features=code)
    path = Path(cache_dir) / FEATURES_CACHE_NAME if cache_dir is not None else None
    if read_cache and fp is not None and path is not None and path.is_file():
        try:
            with open(path, "rb") as f:
                if pickle.load(f) == fp:
                    got = pickle.load(f)
                    if isinstance(got, BoardFeatures):
                        return got
        except Exception as e:  # noqa: BLE001 - a bad cache is rebuilt
            log.warning("Features cache at %s couldn't be read (%s); rebuilding.", path, e)
    feats = build_features(board)
    if fp is not None and path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with replacing(path) as f:
                pickle.dump(fp, f, protocol=pickle.HIGHEST_PROTOCOL)
                pickle.dump(feats, f, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as e:  # noqa: BLE001
            log.warning("Couldn't write the features cache (%s); ignoring.", e)
    return feats
