"""openEMS (3D FDTD) runs of extra slot geometries, for the plane-gap model.

The cross-check's own structures (``crosscheck_3d_structures.py``) have one
slot, 1 mm x 8 mm. So that FYSA's plane-gap model
(:mod:`fysa.sim.planegap`) is checked on more than the one case, this adds
slots of other sizes on the same board and solves them with the same
script (``crosscheck_3d_openems.py``: same mesh rules, ports and
normalisation), storing the results beside the others in
``tests/data/crosscheck/openems``:

    python scripts/plane_gap_openems.py slot_1x4 slot_0p5x12 --mesh medium

Run it with a Python that has openEMS and CSXCAD (third-party GPL / LGPL
programs, not part of FYSA and not FYSA dependencies).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crosscheck_3d_structures as geo  # noqa: E402

#: The extra slots: name -> (width along the trace, length across it, half
#: width of the model), mm. Each is crossed at right angles at its middle,
#: with the solid L3 plane 1.0 mm below, like the cross-check's slot.
EXTRA_SLOTS: dict[str, tuple[float, float, float]] = {
    "slot_1x4": (1.0, 4.0, 7.0),
    "slot_0p5x12": (0.5, 12.0, 9.0),
}


def register() -> None:
    """Add the extra slots to the cross-check's table of structures."""
    for name, (w, ln, half) in EXTRA_SLOTS.items():
        geo.STRUCTURES[name] = geo.Structure(
            name, f"Microstrip crossing a {w:g} mm x {ln:g} mm slot in the L2 plane", "line",
            slot_mm=(w, ln), half_width_mm=half)


def main() -> None:
    register()
    import crosscheck_3d_openems as oe
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("structures", nargs="+", choices=sorted(EXTRA_SLOTS))
    ap.add_argument("--mesh", default="medium", choices=sorted(geo.MESH_LEVELS_MM))
    ap.add_argument("--threads", type=int, default=2)
    args = ap.parse_args()
    for name in args.structures:
        info = oe.run(name, args.mesh, args.threads, None)
        print(json.dumps({k: info[k] for k in ("structure", "mesh_level", "cells", "wall_s",
                                               "cpu_s", "simulated_time_ns")}))


if __name__ == "__main__":
    main()
