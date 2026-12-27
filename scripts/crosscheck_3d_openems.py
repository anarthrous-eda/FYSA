"""Solve the 3D cross-check structures with openEMS and store Touchstone files.

Run this with a Python that has openEMS and CSXCAD installed (they are
third-party GPL / LGPL programs, NOT part of FYSA and not FYSA
dependencies; FYSA's own environment does not have them):

    python scripts/crosscheck_3d_openems.py line via_through --mesh medium
    python scripts/crosscheck_3d_openems.py all --mesh medium --threads 2

For each structure it writes, into ``tests/data/crosscheck/openems``:

* ``<name>_<mesh>.s2p``   the 2-port S-parameters, normalised to the feed
  line's own impedance as openEMS extracts it, reference planes
  ``REF_MM`` either side of the discontinuity;
* ``<name>_<mesh>.json``  mesh size, time step, run time and the line
  impedance and effective Dk openEMS finds at the port.

The structures are symmetric (port 1 and port 2 see the same thing), so one
run driven from port 1 gives the whole matrix: S22 = S11 and S12 = S21.

openEMS: T. Liebig et al., https://github.com/thliebig/openEMS-Project
"""
from __future__ import annotations

import argparse
import json
import os
import re
import resource
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crosscheck_3d_structures as geo  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests" / "data" / "crosscheck" / "openems"
C0 = 299792458.0
COARSE_MM = 0.25               # largest cell along the trace (lambda / 20 at 30 GHz in Dk 4.2)
FINE_HALF_MM = 1.5             # the fine region around the discontinuity
AIR_MM = 2.5                   # air above and below the board
N_CIRCLE = 48


def circle(x: float, y: float, r: float) -> np.ndarray:
    a = np.linspace(0.0, 2.0 * np.pi, N_CIRCLE, endpoint=False)
    return np.array([x + r * np.cos(a), y + r * np.sin(a)])


def build(s: geo.Structure, d: float):
    """The CSXCAD model and FDTD set-up of structure *s* at cell size *d* (mm)."""
    from CSXCAD import ContinuousStructure  # ty: ignore[unresolved-import]
    from openEMS import openEMS  # ty: ignore[unresolved-import]

    # Stop when the energy left is 50 dB down; a slot in a lossless plane
    # rings for a long time, so those runs stop at 40 dB down.
    fdtd = openEMS(NrTS=400000, EndCriteria=1e-4 if s.slot_mm else 1e-5)
    fdtd.SetGaussExcite(geo.F_MAX_HZ / 2, geo.F_MAX_HZ / 2)
    fdtd.SetBoundaryCond(["PML_8"] * 6)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    half_l, half_w, w = geo.HALF_LENGTH_MM, s.half_width_mm, geo.TRACE_W_MM
    slot = s.slot_mm
    fine_x = max(FINE_HALF_MM, (slot[0] / 2 + 0.5) if slot else 0.0)
    fine_y = FINE_HALF_MM

    # --- mesh. Edges of copper sheets get a line a third of a cell inside
    # the copper and two thirds outside (the usual FDTD rule for the field
    # singularity at a sheet's edge; openEMS tutorials do the same).
    def lines(fine_half: float, special: list[float]) -> np.ndarray:
        """A uniform grid of *d* out to *fine_half*, with the *special* lines
        added and any grid line nearer than d / 2 to one of them dropped (so
        no sliver cell cuts the time step)."""
        n = int(round(fine_half / d))
        grid = np.arange(-n, n + 1) * d
        sp = np.array(special, float)
        if len(sp):
            grid = grid[np.min(np.abs(grid[:, None] - sp[None, :]), axis=1) >= d / 2]
        return np.concatenate([grid, sp])

    def edge(pos: float, copper_side: int) -> list[float]:
        """The two lines at a sheet edge at *pos* whose copper lies towards
        *copper_side* (+1 or -1)."""
        return [pos + copper_side * d / 3, pos - copper_side * 2 * d / 3]

    xs: list[float] = []
    if slot:
        xs = edge(-slot[0] / 2, -1) + edge(slot[0] / 2, +1)
    mesh.AddLine("x", lines(fine_x, xs))
    mesh.SmoothMeshLines("x", d, 1.3)
    # A line at each reference plane: the port measures at the nearest one.
    mesh.AddLine("x", [-half_l, -geo.REF_MM, geo.REF_MM, half_l])
    mesh.SmoothMeshLines("x", COARSE_MM, 1.3)

    ys = edge(-w / 2, +1) + edge(w / 2, -1)
    mesh.AddLine("y", lines(fine_y, ys))
    mesh.SmoothMeshLines("y", d, 1.3)
    if slot and slot[1] > 0:
        mesh.AddLine("y", edge(-slot[1] / 2, -1) + edge(slot[1] / 2, +1))
    mesh.AddLine("y", [-half_w, half_w])
    mesh.SmoothMeshLines("y", COARSE_MM, 1.3)

    n_pre = int(round(geo.PREPREG_MM / d))
    mesh.AddLine("z", np.linspace(geo.Z_L4, geo.Z_L3, n_pre + 1))
    mesh.AddLine("z", np.linspace(geo.Z_L2, geo.Z_L1, n_pre + 1))
    mesh.SmoothMeshLines("z", 2 * d, 1.3)
    mesh.AddLine("z", [geo.Z_L4 - AIR_MM, geo.Z_L1 + AIR_MM])
    mesh.SmoothMeshLines("z", COARSE_MM, 1.3)

    x0, x1 = mesh.GetLine("x", 0), mesh.GetLine("x", -1)
    y0, y1 = mesh.GetLine("y", 0), mesh.GetLine("y", -1)

    # --- materials
    fr4 = csx.AddMaterial("fr4", epsilon=geo.DK)
    fr4.AddBox([x0, y0, geo.Z_L4], [x1, y1, geo.Z_L1], priority=0)
    pec = csx.AddMetal("copper")
    hole = csx.AddMaterial("antipad", epsilon=geo.DK)     # cuts openings in the planes

    via = s.kind in ("via_through", "via_stub")
    pec.AddBox([x0, y0, geo.Z_L2], [x1, y1, geo.Z_L2], priority=10)
    if via:
        pec.AddBox([x0, y0, geo.Z_L3], [x1, y1, geo.Z_L3], priority=10)
        for z in (geo.Z_L2, geo.Z_L3):
            hole.AddPolygon(circle(0, 0, geo.ANTIPAD_MM / 2), "z", z, priority=20)
        pec.AddCylinder([0, 0, geo.Z_L4], [0, 0, geo.Z_L1], geo.DRILL_MM / 2, priority=30)
        for z in (geo.Z_L4, geo.Z_L1) if s.end_pad else (geo.Z_L1,):
            pec.AddPolygon(circle(0, 0, geo.PAD_MM / 2), "z", z, priority=30)
        if s.ground_vias:
            # Through vias like the signal's, with their pads on L1 and L4.
            for y in (-geo.GROUND_VIA_Y_MM, geo.GROUND_VIA_Y_MM):
                pec.AddCylinder([0, y, geo.Z_L4], [0, y, geo.Z_L1], geo.DRILL_MM / 2,
                                priority=30)
                for z in (geo.Z_L4, geo.Z_L1):
                    pec.AddPolygon(circle(0, y, geo.PAD_MM / 2), "z", z, priority=30)
    if slot:
        ey = slot[1] / 2 if slot[1] > 0 else max(abs(y0), abs(y1)) + 1.0
        hole.AddBox([-slot[0] / 2, -ey, geo.Z_L2], [slot[0] / 2, ey, geo.Z_L2], priority=20)
        # The solid L3 plane is still below the slot, as on the real board.
        pec.AddBox([x0, y0, geo.Z_L3], [x1, y1, geo.Z_L3], priority=10)

    # --- ports: each draws its own trace from the model's end to x = 0.
    feed, meas = 10 * COARSE_MM, half_l - geo.REF_MM
    ports = [fdtd.AddMSLPort(1, pec, [-half_l, -w / 2, geo.Z_L1], [0, w / 2, geo.Z_L2], "x", "z",
                             excite=-1, FeedShift=feed, MeasPlaneShift=meas, priority=30)]
    if s.kind == "via_through":
        ports.append(fdtd.AddMSLPort(2, pec, [half_l, -w / 2, geo.Z_L4], [0, w / 2, geo.Z_L3],
                                     "x", "z", MeasPlaneShift=meas, priority=30))
    else:
        ports.append(fdtd.AddMSLPort(2, pec, [half_l, -w / 2, geo.Z_L1], [0, w / 2, geo.Z_L2],
                                     "x", "z", MeasPlaneShift=meas, priority=30))
    return fdtd, csx, ports


def write_s2p(path: Path, f: np.ndarray, s11: np.ndarray, s21: np.ndarray, comments: list[str]):
    lines = [f"! {c}" for c in comments]
    lines.append("# Hz S RI R 1")
    for fi, a, b in zip(f, s11, s21, strict=True):
        lines.append(f"{fi:.6e} {a.real:.9e} {a.imag:.9e} {b.real:.9e} {b.imag:.9e} "
                     f"{b.real:.9e} {b.imag:.9e} {a.real:.9e} {a.imag:.9e}")
    path.write_text("\n".join(lines) + "\n")


def engine_figures(log: str) -> dict:
    """The time step, step count and speed openEMS prints while it runs."""
    out: dict = {}
    m = re.search(r"FDTD timestep is: ([0-9.eE+-]+) s", log)
    if m:
        out["timestep_fs"] = round(float(m.group(1)) * 1e15, 2)
    m = re.search(r"Time for (\d+) iterations with ([0-9.eE+]+) cells : ([0-9.]+) sec", log)
    if m:
        out["timesteps"] = int(m.group(1))
        out["cells_with_boundaries"] = int(float(m.group(2)))
        out["engine_s"] = round(float(m.group(3)), 1)
    m = re.search(r"Speed: ([0-9.]+) MCells/s", log)
    if m:
        out["speed_mcells_per_s"] = float(m.group(1))
    return out


def run_logged(fdtd, sim: Path, threads: int) -> str:
    """Run the solver with its console output also kept, and return it."""
    log = sim.parent / f"{sim.name}.engine.log"
    sys.stdout.flush()
    saved = os.dup(1)
    with open(log, "w") as fh:
        os.dup2(fh.fileno(), 1)
        try:
            fdtd.Run(str(sim), cleanup=True, numThreads=threads, verbose=1)
        finally:
            sys.stdout.flush()
            os.dup2(saved, 1)
            os.close(saved)
    text = log.read_text()
    print(text)
    return text


def run(name: str, level: str, threads: int, keep: Path | None) -> dict:
    s = geo.STRUCTURES[name]
    d = geo.MESH_LEVELS_MM[level]
    fdtd, csx, ports = build(s, d)
    mesh = csx.GetGrid()
    nxyz = [len(mesh.GetLines(a)) for a in "xyz"]
    smallest = [float(np.min(np.diff(mesh.GetLines(a)))) for a in "xyz"]
    with tempfile.TemporaryDirectory() as tmp:
        sim = Path(keep or tmp) / f"{name}_{level}"
        sim.mkdir(parents=True, exist_ok=True)
        ru0, t0 = resource.getrusage(resource.RUSAGE_SELF), time.time()
        engine = engine_figures(run_logged(fdtd, sim, threads))
        ru1, wall = resource.getrusage(resource.RUSAGE_SELF), time.time() - t0
        f = np.linspace(0.1e9, geo.F_MAX_HZ, 300)
        for p in ports:
            p.CalcPort(str(sim), f)
        t_end = float(ports[0].u_time[-1])
        steps = len(ports[0].u_time)
    s11 = ports[0].uf_ref / ports[0].uf_inc
    s21 = ports[1].uf_ref / ports[0].uf_inc
    zl = ports[0].Z_ref
    eps_eff = (np.real(ports[0].beta) * C0 / (2 * np.pi * f)) ** 2
    info = {
        "structure": name, "title": s.title, "mesh_level": level, "cell_mm": d,
        "mesh_lines": nxyz, "cells": int(np.prod([n - 1 for n in nxyz])),
        "smallest_cell_mm": smallest, "threads": threads,
        "wall_s": round(wall, 1),
        "cpu_s": round((ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime), 1),
        "simulated_time_ns": round(t_end * 1e9, 4), "probe_samples": steps, **engine,
        "reference_planes_mm": [round(float(p.start[0] + p.measplane_shift * p.direction), 6)
                                for p in ports],
        "f_hz": [float(x) for x in f[::23]],
        "line_z_ohm": [round(float(np.real(x)), 3) for x in zl[::23]],
        "line_eps_eff": [round(float(x), 4) for x in eps_eff[::23]],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    write_s2p(OUT / f"{name}_{level}.s2p", f, s11, s21, [
        f"openEMS (FDTD), structure '{name}': {s.title}",
        f"mesh level {level}: {d * 1e3:.1f} um cells at the discontinuity, "
        f"{info['cells']} cells",
        "lossless: perfect conductors of no thickness, Dk 4.2, Df 0",
        "normalised to the feed line's own impedance as extracted at the port "
        "(not to 50 ohm); reference planes "
        f"{geo.REF_MM:g} mm either side of x = 0",
        "one run from port 1; the structure is symmetric, so S22 = S11 and S12 = S21",
        "generated by scripts/crosscheck_3d_openems.py"])
    (OUT / f"{name}_{level}.json").write_text(json.dumps(info, indent=1) + "\n")
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("structures", nargs="+", help="structure names, or 'all'")
    ap.add_argument("--mesh", default="medium", choices=sorted(geo.MESH_LEVELS_MM))
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--keep", type=Path, help="keep openEMS's working files under this directory")
    ap.add_argument("--annotate", type=Path, metavar="LOG",
                    help="do not run: add the engine's figures from a saved console log of "
                         "an earlier run of the one structure named to its stored record")
    args = ap.parse_args()
    if args.annotate:
        rec = OUT / f"{args.structures[0]}_{args.mesh}.json"
        info = json.loads(rec.read_text())
        info.update(engine_figures(args.annotate.read_text()))
        rec.write_text(json.dumps(info, indent=1) + "\n")
        return
    names = list(geo.STRUCTURES) if args.structures == ["all"] else args.structures
    for name in names:
        info = run(name, args.mesh, args.threads, args.keep)
        print(json.dumps({k: info[k] for k in ("structure", "mesh_level", "cells", "wall_s",
                                               "cpu_s", "simulated_time_ns")}))


if __name__ == "__main__":
    main()
