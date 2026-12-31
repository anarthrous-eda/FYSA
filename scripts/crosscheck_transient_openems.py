"""Check the video preset against openEMS, including the actual trapezoidal pulse.

Run from the checkout with python -m scripts.crosscheck_transient_openems.
The solver is optional. This script never downloads it or changes FYSA settings.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from threading import Event

from fysa.solver3d.install import find_solver, solver_version
from fysa.solver3d.transient_validation import Samples, differences, reference_movie, sample_fields
from fysa.transient_run import run_experiment, video_experiment


def _report(name: str, data: Samples) -> None:
    raw = ""
    if data.raw_global is not None and data.raw_near is not None and data.raw_edge is not None:
        raw = f"   {data.raw_global:8.3f} {data.raw_near:8.3f} {data.raw_edge:8.3f}"
    print(f"{name:20} {data.plane_mv:8.3f} {data.jsurf:8.3f} {data.e_field:8.3f}{raw}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--returns", nargs="+", type=int, choices=(0, 1, 4), default=[0, 1, 4])
    args = parser.parse_args()
    exe = find_solver()
    if exe is None:
        parser.error("Set FYSA_OPENEMS to the installed openEMS executable.")
    print(f"openEMS {solver_version(exe)}. Peak magnitudes per volt at the launch.", flush=True)
    print(
        "Solver / mesh           P1 mV  J (A/m)  E (V/m)    Raw L2   Raw rim  Raw edge", flush=True
    )
    for count in args.returns:
        job = video_experiment(return_count=count)
        print(f"Return vias = {count}", flush=True)
        readings: dict[str, Samples] = {}
        for fine in (False, True):
            name = "FYSA finer" if fine else "FYSA standard"
            result = run_experiment(replace(job, fine=fine), Event(), progress=lambda _: None)
            readings[name] = sample_fields(job, result.movie, full_board=True)
            _report(name, readings[name])
            del result
        for quality in ("normal", "fine"):
            name = f"openEMS {quality}"
            readings[name] = sample_fields(job, reference_movie(job, exe, quality))
            _report(name, readings[name])
        delta = differences(readings["FYSA finer"], readings["openEMS fine"])
        print("Fine difference (%) " + "".join(f" {v:8.2f}" for v in delta), flush=True)


if __name__ == "__main__":
    main()
