"""The ``solve3d`` command: vias, plane crossings and footprints in 3D
(:mod:`fysa.solver3d`).

    python FYSA.py solve3d DESIGN --net CLK                 what can be solved, and its state
    python FYSA.py solve3d DESIGN --net CLK --solve 1       solve number 1 of that list
    python FYSA.py solve3d DESIGN --net P --net N --solve all
    python FYSA.py solve3d DESIGN --install-solver          download openEMS (Windows)

A result is kept with the design's cache and used by the simulations from
then on, until the board changes there.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fysa.project_file import ProjectFile


def add_parser(design_cmd) -> None:
    from fysa.solver3d.solve import QUALITY
    sp = design_cmd("solve3d", "Solve vias, plane crossings and footprints in 3D (openEMS)")
    sp.add_argument("--net", action="append", default=[], metavar="NET",
                    help="The net (repeat with the other leg for a differential pair)")
    sp.add_argument("--solve", action="append", default=[], metavar="N",
                    help="Solve this number of the list, or 'all' (vias and plane crossings; "
                         "repeatable). Without it the list is printed")
    sp.add_argument("--fmax", type=float, default=30.0, metavar="GHZ",
                    help="Highest frequency, GHz (default 30)")
    sp.add_argument("--quality", choices=tuple(QUALITY), default="normal",
                    help="Mesh: quick, normal (default) or fine")
    sp.add_argument("--check", action="store_true",
                    help="Solve on a coarser mesh too, and print how much the result changed")
    sp.add_argument("--no-loss", action="store_true", help="Leave out copper and dielectric loss")
    sp.add_argument("--output", type=Path, metavar="FOLDER",
                    help="Also write each result as a Touchstone file in this folder")
    sp.add_argument("--install-solver", action="store_true",
                    help="Download openEMS first when FYSA finds none (64-bit Windows)")


def _tell(x: float, text: str) -> None:
    print(f"\r{100 * x:3.0f} %  {text:<60}", end="", file=sys.stderr, flush=True)


def cmd_solve3d(board, project: ProjectFile, args) -> tuple[str, bool]:
    """``(output, failed)``."""
    from fysa.cli_sim import _attach_copper
    from fysa.sim.settings import SimSettings
    from fysa.solver3d import install
    from fysa.solver3d.compare import compare_with_fast, write_result
    from fysa.solver3d.extract import ModelError
    from fysa.solver3d.openems import SolverError
    from fysa.solver3d.solve import estimate_s, solve_at
    from fysa.solver3d.store import FOOTPRINT, Store, candidates, model_for, state_of
    if not args.net and not args.install_solver:
        return "Give the net to solve with --net.", True
    exe = install.find_solver()
    out: list[str] = []
    try:
        if exe is None and args.install_solver:
            if not install.can_download():
                return ("The download is openEMS's Windows package. Install openEMS yourself and "
                        f"name it in {install.ENV}."), True
            exe = install.download(_tell)
            print(file=sys.stderr)
        if args.install_solver and exe is not None:
            out.append(f"openEMS {install.solver_version(exe)}: {exe}")
        if not args.net:
            return "\n".join(out), False
        missing = [n for n in args.net if not any(k[0] == n for k in board.traces)]
        if missing:
            return f"No routed net {', '.join(missing)}.", True
        _attach_copper(board)
        s = SimSettings.from_dict(project.sim_settings)
        todo = candidates(board, args.net, s, f_max_hz=args.fmax * 1e9, losses=not args.no_loss)
        if not todo:
            return f"{', '.join(args.net)}: no via, plane crossing or footprint to solve.", False
        if not args.solve:
            for i, t in enumerate(todo, 1):
                state, _old, _key = state_of(board, t, s)
                try:
                    note = state or f"about {estimate_s(model_for(board, t, s), args.quality, check=args.check, speed_mcells=install.seen_speed()):.0f} s"  # noqa: E501
                except ModelError as e:
                    note = str(e)
                out.append(f"{i:>3}  {t.label:<50} {note}")
            if exe is None:
                out.append("openEMS is not installed: add --install-solver.")
            return "\n".join(out), False
        if exe is None:
            return "openEMS is not installed: add --install-solver.", True
        if "all" in args.solve:
            pick = [t for t in todo if t.kind != FOOTPRINT]
        else:
            try:
                pick = [todo[i - 1] for i in map(int, args.solve) if i > 0]
            except (ValueError, IndexError):
                return f"--solve takes a number from 1 to {len(todo)}, or all.", True
        failed = 0
        for t in pick:
            try:
                r = solve_at(model_for(board, t, s), exe, args.quality, check=args.check,
                             progress=_tell)
            except (ModelError, SolverError) as e:
                print(file=sys.stderr)
                out.append(f"{t.label}: {e}")
                failed += 1
                continue
            print(file=sys.stderr)
            install.remember_speed(r.speed_mcells)
            Store.of(board).save(t, r)
            out.append(f"{t.label}: solved in {r.wall_s:.0f} s, {r.cells / 1e6:.2f} million cells.")
            if r.mesh_change is not None:
                out.append(f"  Change from the coarser mesh: {r.mesh_change:.3f} (RMS, worst term).")
            out.append("  " + compare_with_fast(board, t, r, s).verdict)
            out += [f"  {n}" for n in r.notes]
            if args.output:
                args.output.mkdir(parents=True, exist_ok=True)
                safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in t.label)
                path = args.output / f"{safe}.s{len(r.port_names)}p"
                write_result(path, r)
                out.append(f"  Wrote {path}")
        return "\n".join(out), bool(failed)
    except SolverError as e:
        return str(e), True
