"""Synthetic boards with one signal via, for the via pad and back-drill tests."""
from __future__ import annotations

import shapely

from fysa.importers.altium.extract import Pt2D, RawStackupLayer, RawVia

from .design_builder import DesignBuilder

VIA_XY = (15.0, 0.0)
COPPER_MM = 0.035


def layer_ids(n: int) -> list[int]:
    return [1, *range(2, n), 32]


def stackup(gaps: list[float], dk: float = 4.3) -> tuple[RawStackupLayer, ...]:
    """Copper layers 1, 2, ..., 32 with *gaps* (mm) of dielectric between."""
    ids = layer_ids(len(gaps) + 1)
    return tuple(RawStackupLayer(
        layer_id=lid, name=f"L{i + 1}", copper_thickness_mm=COPPER_MM,
        dielectric_thickness_mm=gaps[i] if i < len(gaps) else 0.0,
        next_layer_id=ids[i + 1] if i < len(gaps) else 0, is_plane=False,
        plane_net_name=None, mech_enabled=True, dielectric_dk=dk) for i, lid in enumerate(ids))


def via_board(gaps: list[float], planes: dict[int, float], *, exit_layer: int = 32,
              drill: float = 0.3, pad: float = 0.6, dk: float = 4.3, copper: bool = True,
              **via_fields):
    """U1 on the top layer, a track to a through via at :data:`VIA_XY`, and
    on from it on *exit_layer* to U2. *planes* maps a layer id to the
    diameter of the round hole its GND plane has round the via (0: no
    hole). Extra *via_fields* go to the via record (back-drill layers)."""
    d = DesignBuilder(stackup=stackup(gaps, dk))
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(30, 0))
    d.pads[-1] = d.pads[-1].__class__(**{**{k: getattr(d.pads[-1], k) for k in
                                           d.pads[-1].__dataclass_fields__},
                                         "layer_id": exit_layer})
    d.track("SIG", (0, 0), VIA_XY, width=0.15, layer=1)
    d.track("SIG", VIA_XY, (30, 0), width=0.15, layer=exit_layer)
    d.vias.append(RawVia(center=Pt2D(*VIA_XY), diameter_mm=pad, hole_diameter_mm=drill,
                         layer_start=1, layer_end=32, net_index=d.net("SIG"), **via_fields))
    d.net("GND")
    board = d.board()
    if copper:
        sheet = shapely.box(-5, -5, 35, 5)
        board.attach_copper({
            (lid, "GND"): sheet.difference(shapely.Point(*VIA_XY).buffer(hole / 2, 64))
            if hole > 0 else sheet for lid, hole in planes.items()})
    return board
