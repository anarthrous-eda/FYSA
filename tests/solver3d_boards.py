"""Small boards for the 3D solver's tests: the crosscheck's own structures."""
from __future__ import annotations

from fysa.sim.settings import SimSettings
from scripts import crosscheck_3d as cc
from scripts.crosscheck_3d_structures import STRUCTURES

#: The structures were made without unused pads, losses or pad shapes.
PLAIN = SimSettings(via_unused_pads=False, losses=False, pads=False)


def board(name: str, folder):
    """A structure's board, with its 3D results kept in *folder*."""
    from fysa.solver3d.store import Store
    b = cc.fysa_board(STRUCTURES[name])
    b.__dict__["_store3d"] = Store(folder)
    return b


def connector_board(through_hole: bool):
    """A signal pin and a ground pin over two ground planes, with a trace."""
    from dataclasses import replace

    from fysa.importers.altium.extract import Pt2D, RawRegion
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = cc._stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    d.part("J1", "CONN", {"1": "A", "2": "GND"}, at=(0, 0))
    size = 1.0 if through_hole else 0.5
    d.pads[:] = [replace(p, center=Pt2D(0.0, y), width_mm=size, height_mm=size,
                         hole_mm=0.6 if through_hole else 0.0, is_through_hole=through_hole,
                         is_smt=not through_hole, layer_id=74 if through_hole else 1, shape=1)
                 for p, y in zip(d.pads, (0.0, -1.905), strict=True)]
    d.track("A", (0, 0), (15, 0), width=0.4, layer=1)
    edge = tuple(Pt2D(x, y) for x, y in ((-12, -12), (12, -12), (12, 12), (-12, 12)))
    for lid in (2, 3):
        d.regions.append(RawRegion(
            outline=edge, holes=(cc._ring(0, 0, 0.8),) if through_hole else (), layer_id=lid,
            net_index=d.net("GND"), kind=0, is_polygon_outline=False, is_keepout=False,
            is_board_cutout=False))
    b = d.board()
    b.attach_copper(build_copper(b).shapes)
    return b
