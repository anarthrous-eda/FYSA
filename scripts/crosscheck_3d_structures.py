"""The test structures of the 3D cross-check, shared by the openEMS runs
(``crosscheck_3d_openems.py``) and FYSA's side (``crosscheck_3d.py``).

Plain data only (no FYSA and no openEMS imports), so either interpreter can
read it. Lengths in mm.

The board is a four-layer stack with the two inner layers as ground planes:

    L1  signal   (microstrip over L2)
        prepreg  0.2 mm
    L2  ground plane
        core     1.0 mm
    L3  ground plane
        prepreg  0.2 mm
    L4  signal   (microstrip over L3)

Everything is lossless (perfect conductors, Df = 0) and the copper is a
sheet of no thickness in the 3D model, so that what is compared is the
discontinuity and not the loss or the strip-thickness correction. FYSA's
board gets 2 um copper for the same reason (it cannot draw a zero-thickness
board layer).
"""
from __future__ import annotations

from dataclasses import dataclass

DK = 4.2
PREPREG_MM = 0.2
CORE_MM = 1.0
#: z of the four copper layers, bottom (L4) to top (L1).
Z_L4, Z_L3, Z_L2, Z_L1 = 0.0, PREPREG_MM, PREPREG_MM + CORE_MM, 2 * PREPREG_MM + CORE_MM
TRACE_W_MM = 0.4
#: Signal via: finished barrel (drill) diameter, pad and antipad diameters.
DRILL_MM = 0.3
PAD_MM = 0.6
ANTIPAD_MM = 1.0
#: Ground stitching vias beside the signal via, at (0, +-GROUND_VIA_Y_MM).
GROUND_VIA_Y_MM = 1.0
#: Half length of the model along the trace; the ports' reference planes
#: are REF_MM either side of the discontinuity at x = 0.
HALF_LENGTH_MM = 12.0
REF_MM = 6.0
#: Thickness FYSA's board gives the copper (see the module docstring).
FYSA_COPPER_MM = 0.002

F_MAX_HZ = 30e9
F_COMPARE_MAX_HZ = 20e9


@dataclass(frozen=True)
class Structure:
    name: str
    title: str
    #: "line": L1 trace straight through. "via_through": L1 to L4 through
    #: the via. "via_stub": L1 trace passing over a via that goes on to L4
    #: with nothing attached there (the whole barrel is an open stub).
    kind: str
    #: Ground stitching vias beside the signal via.
    ground_vias: bool = True
    #: Slot in the L2 plane under the trace: (width along the trace, length
    #: across it); a length of 0 means the plane is split right across.
    slot_mm: tuple[float, float] | None = None
    half_width_mm: float = 5.0
    #: The signal via's pad on L4 (the open end of the stub in "via_stub").
    end_pad: bool = True


STRUCTURES: dict[str, Structure] = {s.name: s for s in (
    Structure("line", "Microstrip on L1 over a solid L2 plane", "line"),
    Structure("via_through", "L1 to L4 through a via, two ground vias beside it",
              "via_through"),
    Structure("via_through_noreturn", "L1 to L4 through a via, no ground via",
              "via_through", ground_vias=False),
    Structure("via_stub", "L1 trace over a through via with nothing on L4 (1.4 mm stub)",
              "via_stub"),
    Structure("via_stub_nopad", "The same stub with no pad at its open end on L4", "via_stub",
              end_pad=False),
    Structure("slot", "Microstrip crossing a 1 mm x 8 mm slot in the L2 plane",
              "line", slot_mm=(1.0, 8.0), half_width_mm=7.0),
    Structure("split", "Microstrip crossing a 1 mm split right across the L2 plane",
              "line", slot_mm=(1.0, 0.0), half_width_mm=7.0),
)}

#: Mesh levels of the openEMS runs: the cell size in the prepreg and around
#: the via (mm). The prepreg is 0.2 mm, so these are 3, 4, 6 and 8 cells.
MESH_LEVELS_MM: dict[str, float] = {"coarse": 0.2 / 3, "medium": 0.05, "fine": 0.2 / 6,
                                    "finest": 0.025}
