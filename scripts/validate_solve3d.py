"""The figures of docs/solver-3d.md: FYSA's 3D solves, and its fast models,
against the stored fine-mesh openEMS runs of tests/data/crosscheck/openems.

    uv run python scripts/validate_solve3d.py [quick|normal|fine ...]

Needs openEMS (FYSA_OPENEMS). About a minute for the default, normal.
The stored runs were made by another path (scripts/crosscheck_3d_openems.py:
its own geometry and mesh), but by the same solver: agreement checks FYSA's
model, mesh and port handling, not openEMS itself.
"""
from __future__ import annotations

import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fysa.sim.channel import export_sparams  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.solver2d.board_xsec import trace_impedance  # noqa: E402
from fysa.solver3d.install import find_solver  # noqa: E402
from fysa.solver3d.solve import solve_at  # noqa: E402
from fysa.solver3d.store import Store, find_targets, model_for  # noqa: E402
from scripts import crosscheck_3d as cc  # noqa: E402
from scripts.crosscheck_3d_structures import STRUCTURES  # noqa: E402

NAMES = ("via_through", "via_through_noreturn", "via_stub", "slot")


def main(levels: list[str]) -> int:
    exe = find_solver()
    if exe is None:
        print("openEMS was not found: set FYSA_OPENEMS.", file=sys.stderr)
        return 1
    s = SimSettings(via_unused_pads=False, losses=False, pads=False)
    print("| Structure | Model | S11 | S21 | Cells | Time (s) |\n|---|---|---|---|---|---|")
    for name in NAMES:
        ref = cc.load_openems(name, "fine")
        if ref is None:
            continue
        f, o11, o21, _info = ref
        k = f <= 20e9
        b = cc.fysa_board(STRUCTURES[name])
        z = trace_impedance(b.stackup, 1, 0.4).z0

        def row(model, settings, cells="", wall="", b=b, z=z, f=f, k=k, o11=o11, o21=o21,
                name=name):
            n = export_sparams(b, ["SIG"], [("J1", "1"), ("J2", "1")], None, freqs=f, z_ref=z,
                               settings=settings).s
            e = [float(np.sqrt(np.mean(np.abs(n[k, i, 0] - o[k]) ** 2)))
                 for i, o in ((0, o11), (1, o21))]
            print(f"| {name} | {model} | {e[0]:.3f} | {e[1]:.3f} | {cells} | {wall} |", flush=True)
        with tempfile.TemporaryDirectory() as tmp:
            st = b.__dict__["_store3d"] = Store(Path(tmp))
            row("fast", replace(s, use_3d=False))
            t = find_targets(b, ["SIG"], s, losses=False)[0]
            for level in levels:
                r = solve_at(model_for(b, t, s), exe, level)
                st.save(t, r)
                row(f"3D, {level}", s, f"{r.cells:,}", f"{r.wall_s:.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["normal"]))
