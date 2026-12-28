"""Physical dimensions carried by the board's electrical line models.

The initial line definition stays RLGC. Choosing stackup in the inspector
re-solves the editable copy. Vias use the board's barrel model. The snapshot is
self-contained so this also works after closing the board or saving a .whatif.
"""
from __future__ import annotations

import math
from functools import lru_cache

from fysa.prelayout.topology import Block
from fysa.sim.netcircuit import _layer_loss_params
from fysa.sim.netgraph import BarrelPiece, BundlePiece, CoupledPiece, LinePiece
from fysa.solver2d.board_xsec import build_trace_section
from fysa.solver2d.fem import CrossSection, Slab, Strip, conformal_mask
from fysa.stackup import Stackup


@lru_cache(maxsize=16)
def _profiles(st: Stackup) -> dict[str, dict]:
    """Capture each routable layer's dielectric stack once per board."""
    layers = {}
    for c in st.copper:
        gaps = [gap for gap in (c.below, c.above) if gap is not None]
        if not gaps or any(gap.thickness_mm <= 0 for gap in gaps):
            continue
        ts = build_trace_section(st, c.layer_id, (0.15,))
        _, _, df = _layer_loss_params(st, c.layer_id)
        have_df = any(p.df is not None for gap in gaps for p in gap.plies)
        height = sum(gap.thickness_mm for gap in gaps)
        er = height / sum(gap.thickness_mm / gap.dk for gap in gaps)
        layer = str(c.layer_id)
        params = {
            "board_layer": layer, "structure": ts.kind,
            "height_mm": round(ts.height_mm, 9),
            "height2_mm": round(gaps[-1].thickness_mm, 9),
            "thickness_um": round(1000 * c.thickness_mm, 6),
            "er": round(er, 9), "df": round(df, 9),
            "mask_um": round(1000 * c.mask.thickness_mm, 6) if c.mask else 0.0,
            "mask_er": (c.mask.dk or 3.5) if c.mask else 3.5,
        }
        layers[layer] = {
            "name": c.name, "refs": list(ts.refs), "plane": c.is_plane, "params": params,
            "mask_df": 0.0 if c.mask is None else df if c.mask.df is None else c.mask.df,
            "slabs": [[round(s.y0, 9), round(s.y1, 9), s.er, s.tand if have_df else df]
                      for s in ts.section.slabs],
        }
    return layers


def attach_geometry(b: Block, board, piece, settings) -> None:
    """Seed inactive geometry fields without changing any extracted numbers."""
    geo: dict = {}
    b.origin["geometry"] = geo
    if isinstance(piece, BarrelPiece):
        geo.update(kind="via", stub=piece.stub, antipad_source=piece.antipad_source)
        if piece.drill_mm <= 0 or piece.antipad_mm <= piece.drill_mm:
            geo["warning"] = "Via diameter or clearance unavailable. Using extracted impedance."
        return
    geo["kind"] = "trace"
    if isinstance(piece, LinePiece):
        layer, width = piece.layer_id, piece.width_mm
    elif isinstance(piece, (CoupledPiece, BundlePiece)):
        layers, widths = piece.layers, piece.widths_mm
        if len(set(layers)) != 1:
            geo["warning"] = ("Coupling spans different layers. Keep the extracted RLGC "
                              "matrices for this section. Stackup models side-by-side traces.")
            return
        layer, width = layers[0], widths[0]
        n = len(widths)
        gaps = (piece.spacing_mm,) if isinstance(piece, CoupledPiece) else piece.spacings_mm
        order = tuple(range(n)) if isinstance(piece, CoupledPiece) else piece.order
        if (len(gaps) != n - 1 or sorted(order) != list(range(n))
                or any(g <= 0 for g in gaps)):
            geo["warning"] = "Spacing is unavailable. Keep the extracted RLGC matrices."
            return
        geo["order"] = list(order)
        b.params["spacing_mm"] = round(gaps[0], 9)
        for i, w in enumerate(widths[1:], 2):
            b.params[f"width{i}_mm"] = w
        for i, g in enumerate(gaps[1:], 2):
            b.params[f"spacing{i}_mm"] = round(g, 9)
        b.params["per_line"] = (any(not math.isclose(w, width) for w in widths)
                                or any(not math.isclose(g, gaps[0]) for g in gaps))
    else:
        raise TypeError(f"Unknown routed section {type(piece).__name__}")
    layers_by_id = _profiles(board.stackup)
    if str(layer) not in layers_by_id:
        geo["warning"] = "No cross-section available. Keep the extracted RLGC values."
        return
    geo["layers"] = layers_by_id
    b.params.update(layers_by_id[str(layer)]["params"], width_mm=width,
                    roughness_um=settings.roughness_um)


def _slabs(b: Block, h: float, t: float, h2: float, stripline: bool) -> list[Slab]:
    """Scale each side of a captured ply stack with its own plane height.

    Dk and Df show the combined board values. Changing either overrides just
    that property across the laminate, leaving mask properties independent.
    """
    er, df = float(b.p("er")), float(b.p("df"))
    layers = b.origin.get("geometry", {}).get("layers", {})
    profile = layers.get(b.p("board_layer"))
    slabs = []
    if profile and b.p("structure") == profile["params"]["structure"]:
        original = profile["params"]
        base = original["height_mm"]
        upper = base + original["thickness_um"] * 1e-3

        def map_y(y: float) -> float:
            # The mesher groups edges by exact ordinate before rounding its
            # point keys. Reuse the same floats for coincident strip, plane
            # and laminate edges to avoid overlapping mesh constraints.
            # The profile stores each dimension rounded independently to
            # 1e-9 mm. The top plane can accumulate three rounding errors.
            if abs(y - base) < 3e-9:
                return h
            if abs(y - upper) < 3e-9:
                return h + t
            if abs(y - upper - original["height2_mm"]) < 3e-9:
                return h + t + h2
            if y < base:
                return h * (y / base)
            if y > upper:
                return h + t + (y - upper) * h2 / original["height2_mm"]
            return h + t * (y - base) / (upper - base)

        for y0, y1, dk, tand in profile["slabs"]:
            if not stripline and y0 >= base - 1e-9:
                continue  # The mask is applied separately below.
            a, z = map_y(y0), map_y(y1)
            if z > a:
                slabs.append(Slab(a, z, dk if er == original["er"] else er,
                                  tand if df == original["df"] else df))
    if not slabs:
        slabs = [Slab(0.0, h + t + h2 if stripline else h, er, df)]
    return slabs


def _mask(b: Block, h: float, strips: tuple[Strip, ...]) -> list[Slab]:
    """The soldermask over an outer layer's traces, at height *h*."""
    mask = float(b.p("mask_um")) * 1e-3
    if mask <= 0:
        return []
    layers = b.origin.get("geometry", {}).get("layers", {})
    df = layers.get(b.p("board_layer"), {}).get("mask_df", float(b.p("df")))
    return conformal_mask(strips, h, mask, float(b.p("mask_er")), df)


def cross_section(b: Block) -> CrossSection:
    """A stackup line, differential pair or N-line bundle in electrical pin order."""
    n = int(b.p("n_lines")) if b.type == "coupled" else 2 if b.is_diff else 1
    if not 1 <= n <= 8:
        raise ValueError(f"{b.id}: invalid conductor count")
    separate = b.type == "coupled" and b.p("per_line")

    def dimension(name: str, i: int = 1) -> float:
        key = f"{name}{i if separate and i > 1 else ''}_mm"
        value = round(float(b.p(key)), 9)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{b.id}: {key} must be above zero")
        return value

    widths = [dimension("width", i) for i in range(1, n + 1)]
    gaps = [dimension("spacing" if b.type == "coupled" else "gap", i) for i in range(1, n)]
    h = dimension("height")
    t = round(float(b.p("thickness_um")) * 1e-3, 9)
    stripline = b.p("structure") == "stripline"
    h2 = dimension("height2") if stripline else 0.0
    if t <= 0 or b.p("er") < 1:
        raise ValueError(f"{b.id}: copper thickness must be positive and Dk at least 1")
    slabs = _slabs(b, h, t, h2, stripline)
    span = sum(widths) + sum(gaps)
    top = h + t + h2 if stripline else 60.0 * max(h + t, span / 4)
    half = (8.0 * top if stripline else top) + span
    order = b.origin.get("geometry", {}).get("order", [])
    if sorted(order) != list(range(n)):
        order = range(n)
    x = -span / 2
    strips = {}
    for i, gap in zip(order, [*gaps, 0.0], strict=True):
        strips[i] = Strip(f"t{i}", x, x + widths[i], h, h + t)
        x += widths[i] + gap
    if not stripline:
        slabs += _mask(b, h, tuple(strips.values()))
    return CrossSection(strips=tuple(strips[i] for i in range(n)), slabs=tuple(slabs),
                        top=top, half_width=half, ground_top=stripline)
