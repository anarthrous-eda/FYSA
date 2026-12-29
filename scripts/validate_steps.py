"""FYSA's width-step and open-end formulas against its own 3D solves
(docs/validation.md): a microstrip 0.2 mm over its plane, Dk 4.2, lossless.

    uv run python scripts/validate_steps.py            # the stored figures
    uv run python scripts/validate_steps.py --solve    # solve again (openEMS)

The figures are the capacitance and inductance at the step or end itself,
the medians from 1 to 8 GHz. The solver draws an end up to about a cell too
long, which matters for the open ends only: those are solved on two meshes
and carried on to cells of no size.
"""
from __future__ import annotations

import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fysa.sim.discontinuity import open_end_m, step_cl  # noqa: E402
from fysa.solver2d.board_xsec import trace_impedance  # noqa: E402
from scripts import crosscheck_3d as cc  # noqa: E402

STORED = Path(__file__).resolve().parent.parent / "tests" / "data" / "crosscheck" / "steps_3d.json"
STEPS = ((0.4, 0.2), (0.8, 0.4), (0.8, 0.2), (1.6, 0.4), (1.2, 0.15))
ENDS = (0.4, 1.6)
H_M, DK = 0.2e-3, 4.2


def solve(wide: float, narrow: float, cells: float) -> tuple[float, float, float]:
    """``(C fF, L pH, cell mm)``; an open end with *narrow* 0."""
    from fysa.solver3d.extract import _build, _Exit
    from fysa.solver3d.install import find_solver
    from fysa.solver3d.mesh import MeshSettings, build_grid
    from fysa.solver3d.model import LinePort
    from fysa.solver3d.solve import solve as run
    exe = find_solver()
    if exe is None:
        raise SystemExit("openEMS was not found: set FYSA_OPENEMS.")
    b = cc.fysa_board(cc.geo.STRUCTURES["line"])
    exits = [_Exit("SIG", 0, 1, 0.0, 0.0, math.pi, wide)]
    if narrow:
        exits.append(_Exit("SIG", 0, 1, 0.0, 0.0, 0.0, narrow))
    m = _build(b, "step", [], exits, {"SIG"}, f_max_hz=20e9, losses=False, centre=(0.0, 0.0),
               reach_mm=1.5)
    p = m.ports[0]
    assert isinstance(p, LinePort)
    m = replace(m, edges=((p.axis, 0.0, p.sign),), focus=((0.0, 0.0, wide / 2 + 0.15),))
    mesh = MeshSettings(cells=cells)
    r = run(m, exe, mesh=mesh, cpus=4)
    k = (r.freqs_hz > 1e9) & (r.freqs_hz < 8e9)
    w, s, z0 = 2 * np.pi * r.freqs_hz[k], r.s[k], float(np.ravel(r.z_ref)[0])
    one = np.eye(s.shape[1])
    z = z0 * np.linalg.solve(one - s, one + s)
    c = np.median((1 / z[:, -1, 0]).imag / w) * 1e15
    l = np.median((-1 / np.linalg.inv(z)[:, 1, 0]).imag / w) * 1e12 if narrow else 0.0
    return float(c), float(l), build_grid(m, mesh).fine_mm


def solve_all() -> None:
    jobs = [(a, b, 6.0) for a, b in STEPS] + [(a, 0.0, n) for a in ENDS for n in (5.0, 9.0)]
    with ThreadPoolExecutor(2) as ex:
        got = dict(zip(jobs, ex.map(lambda j: solve(*j), jobs), strict=True))
    out: dict = {"steps": [], "ends": []}
    for a, b in STEPS:
        c, l, _h = got[(a, b, 6.0)]
        out["steps"].append({"wide_mm": a, "narrow_mm": b, "c_ff": round(c, 2), "l_ph": round(l, 2)})
    for a in ENDS:
        (c1, _, h1), (c2, _, h2) = got[(a, 0.0, 5.0)], got[(a, 0.0, 9.0)]
        out["ends"].append({"width_mm": a, "c_ff": round(c2 - (c1 - c2) / (h1 - h2) * h2, 2),
                            "c_ff_meshes": [round(c1, 2), round(c2, 2)]})
    STORED.write_text(json.dumps(out, indent=2) + "\n")


def fysa(wide: float, narrow: float) -> tuple[float, float]:
    """``(C fF, L pH)`` from the formulas."""
    st = cc.fysa_board(cc.geo.STRUCTURES["line"]).stackup
    t = trace_impedance(st, 1, wide)
    c = open_end_m(wide * 1e-3, H_M, DK, t.eps_eff) * t.c_pf_per_mm * 1e-9
    l = 0.0
    if narrow:
        c, l = step_cl(wide * 1e-3, narrow * 1e-3, H_M, DK, c)
    return c * 1e15, l * 1e12


def main() -> int:
    if "--solve" in sys.argv:
        solve_all()
    ref = json.loads(STORED.read_text())
    print("| Widths (mm) | C, 3D (fF) | C, FYSA | L, 3D (pH) | L, FYSA |\n|---|---|---|---|---|")
    for q in ref["steps"]:
        c, l = fysa(q["wide_mm"], q["narrow_mm"])
        print(f"| {q['wide_mm']} to {q['narrow_mm']} | {q['c_ff']:.1f} | {c:.1f} | "
              f"{q['l_ph']:.1f} | {l:.1f} |")
    for q in ref["ends"]:
        print(f"| {q['width_mm']}, open end | {q['c_ff']:.1f} | {fysa(q['width_mm'], 0)[0]:.1f} "
              "| | |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
