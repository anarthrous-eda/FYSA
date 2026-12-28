"""One 3D solve from model to result."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fysa.solver3d.mesh import Grid, MeshSettings, build_grid
from fysa.solver3d.model import LinePort, Model3D
from fysa.solver3d.openems import RunStats, SolverError, model_xml, run_openems
from fysa.solver3d.ports import Z_REF, assemble

F_POINTS = 240
#: The runs stop when the energy left in the box is this far down.
END_DB = 40.0
#: Cells across the thinnest dielectric next to a port, per quality level.
QUALITY = {"quick": 3.0, "normal": 3.5, "fine": 5.0}
#: The mesh check's coarser mesh, as a share of the chosen one's cells.
CHECK_SHARE = 0.75
#: For the time estimate: how long the fields ring (s of simulated time; 220
#: to 370 ps in docs/solver-3d.md's structures), and the speed of a run until
#: this computer has done one.
RING_S = 350e-12
SPEED_MCELLS = 60.0


@dataclass
class Result3D:
    freqs_hz: np.ndarray
    s: np.ndarray                              # (F, N, N) at 50 ohm, at the ports' points
    port_names: tuple[str, ...]
    port_nets: tuple[str, ...]
    port_layers: tuple[int, ...]
    title: str = ""
    key: str = ""
    cells: int = 0
    fine_mm: float = 0.0
    wall_s: float = 0.0
    line_z0: tuple[float, ...] = ()            # each line port's, mid-band
    reciprocity: float = 0.0
    #: Largest |S| change against a coarser mesh; None: not checked.
    mesh_change: float | None = None
    notes: list[str] = field(default_factory=list)
    #: Direction each line port's trace really leaves in (rad, board frame).
    port_angles: tuple[float, ...] = ()
    steps: int = 0
    speed_mcells: float = 0.0
    z_ref: float = Z_REF
    quality: str = ""


def cpu_count() -> int:
    return max(1, os.cpu_count() or 1)


def plan_runs(n_ports: int, cpus: int) -> tuple[int, int]:
    """``(runs at once, threads each)``. A run gains little beyond a few
    threads (its speed is set by memory bandwidth), so the ports' runs share
    the machine side by side."""
    at_once = max(1, min(n_ports, cpus // 2 or 1))
    return at_once, max(1, cpus // at_once)


def solve(m: Model3D, exe: Path, *, mesh: MeshSettings | None = None,
          progress: Callable[[float, str], None] | None = None,
          cancel: threading.Event | None = None, keep: Path | None = None,
          cpus: int | None = None, end_db: float = END_DB,
          shift_mm: float = 0.0) -> Result3D:
    """Solve *m*: one run per port, side by side."""
    mesh = mesh or MeshSettings()
    g = build_grid(m, mesh)
    if g.cells > mesh.max_cells:
        raise SolverError(f"The model needs {g.cells / 1e6:.1f} million cells, over the limit of "
                          f"{mesh.max_cells / 1e6:.0f} million. Solve a smaller area.")
    n = len(m.ports)
    if n == 0:
        raise SolverError("The model has no ports.")
    at_once, threads = plan_runs(n, cpus or cpu_count())
    done = [0.0] * n
    lock = threading.Lock()
    stepping = threading.Event()

    def tell(k: int, x: float) -> None:
        with lock:
            done[k] = max(done[k], x)          # never backwards
            total = sum(done) / n
        if progress is not None:
            # openEMS says nothing while it sets up (seconds on a dense board).
            what = "" if stepping.is_set() else "Setting up: "
            progress(total, f"{what}{g.cells / 1e6:.2f} million cells, {n} runs")

    stop = cancel or threading.Event()
    expected = 2.0 + _work(m, mesh) / (SPEED_MCELLS * 1e6)
    root = Path(keep) if keep else Path(tempfile.mkdtemp(prefix="fysa3d_"))
    try:
        folders = [root / f"run{k}" for k in range(n)]

        def one(k: int) -> RunStats:
            return run_openems(exe, folders[k], model_xml(m, g, k, end_db=end_db),
                               threads=threads, end_db=end_db, cancel=stop,
                               progress=lambda x: tell(k, x), expected_s=expected,
                               stepping=stepping)
        with ThreadPoolExecutor(at_once) as pool:
            stats = list(pool.map(one, range(n)))
        f = np.linspace(m.f_max_hz / F_POINTS, m.f_max_hz, F_POINTS)
        r = assemble(m, g, folders, f, shift_mm)
    finally:
        if keep is None:
            shutil.rmtree(root, ignore_errors=True)
    notes = list(m.notes)
    if not all(s.converged for s in stats):
        notes.append("The solve reached its step limit before the energy had died away.")
    mid = len(f) // 4
    return Result3D(f, r.s, tuple(p.name for p in m.ports), tuple(p.net for p in m.ports),
                    tuple(p.layer_id for p in m.ports), m.title, m.key(), g.cells, g.fine_mm,
                    max(s.wall_s for s in stats),
                    tuple(float(r.lines[k].z0[mid]) if isinstance(p, LinePort) else 0.0
                          for k, p in enumerate(m.ports)), r.reciprocity, None, notes,
                    port_angles=tuple(getattr(p, "leaves", 0.0) for p in m.ports),
                    steps=max(s.steps for s in stats),
                    speed_mcells=min(s.speed_mcells for s in stats))


def solve_at(m: Model3D, exe: Path, quality: str = "normal", *, check: bool = False,
             progress: Callable[[float, str], None] | None = None,
             cancel: threading.Event | None = None, cpus: int | None = None) -> Result3D:
    """Solve *m* at a quality level. With *check* it is solved on a coarser
    mesh first, and ``mesh_change`` says how far the two are apart (the
    largest RMS difference of any S-parameter)."""
    mesh = MeshSettings(cells=QUALITY[quality])
    first = None
    share = 0.0
    if check:
        coarse = MeshSettings(cells=CHECK_SHARE * QUALITY[quality])
        a, b = _work(m, coarse), _work(m, mesh)
        share = a / (a + b)
        first = solve(m, exe, mesh=coarse, cancel=cancel, cpus=cpus,
                      progress=None if progress is None else
                      lambda x, s: progress(share * x, f"Coarse mesh: {s}"))
    r = solve(m, exe, mesh=mesh, cancel=cancel, cpus=cpus,
              progress=None if progress is None else
              lambda x, s: progress(share + (1 - share) * x, s))
    r.quality = quality
    if first is not None:
        d = np.sqrt(np.mean(np.abs(r.s - first.s) ** 2, axis=0))
        r.mesh_change = float(d.max())
        r.wall_s += first.wall_s
    return r


def _work(m: Model3D, mesh: MeshSettings) -> float:
    """Cell updates of one run."""
    g = build_grid(m, mesh)
    return g.cells * RING_S / g.time_step_s


def estimate_s(m: Model3D, quality: str = "normal", *, check: bool = False,
               speed_mcells: float | None = None, cpus: int | None = None) -> float:
    """Roughly how long :func:`solve_at` will take."""
    at_once, _threads = plan_runs(len(m.ports), cpus or cpu_count())
    rounds = -(-len(m.ports) // at_once)
    speed = (speed_mcells or SPEED_MCELLS) * 1e6
    cells = [QUALITY[quality]] + ([CHECK_SHARE * QUALITY[quality]] if check else [])
    return sum(rounds * (2.0 + _work(m, MeshSettings(cells=c)) / speed) for c in cells)


def grid_of(m: Model3D, mesh: MeshSettings | None = None) -> Grid:
    return build_grid(m, mesh or MeshSettings())
