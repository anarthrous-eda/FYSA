"""Compare a built-in via movie with the matching openEMS pulse and coupon."""

from __future__ import annotations

import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from fysa.sim.transient_fdtd import surface_current
from fysa.solver3d import transient as ems
from fysa.solver3d.install import find_solver, solver_version
from fysa.solver3d.openems import SolverError, run_openems
from fysa.transient_run import FDTD, Experiment, video_experiment


@dataclass(frozen=True)
class Samples:
    """Peak magnitudes per volt of launch at the same physical locations."""

    plane_mv: float
    jsurf: float
    e_field: float
    # Only meaningful for a full recording of the original 2 V drive.
    raw_global: float | None = None
    raw_near: float | None = None
    raw_edge: float | None = None


def _problem(job: Experiment, quality: str):
    """Keep the coupon mesh, terminals, dielectric loss and plane probe.

    The normal openEMS GUI run uses a Gaussian. Type 10 takes an analytical
    waveform in seconds. Use the same linear 10-90% ramps as sample_stimulus.
    openEMS's excitation amplitude is arbitrary so compare per volt of launch.
    """
    t, s = job.t, job.source
    if (
        s.kind != "pulse"
        or s.low_v != 0
        or s.high_v <= 0
        or s.delay_s != 0
        or min(s.rise_s, s.fall_s) <= 0
        or s.width_s < s.rise_s / 0.8
        or s.source_ohm != 50
        or job.load != 50
    ):
        raise ValueError("Expected a positive trapezoid starting at zero and 50 ohm ports.")
    rise, fall = s.rise_s / 0.8, s.fall_s / 0.8
    pulse = f"max(0,min(1,min(t/{rise:.12g},({s.width_s + fall:.12g}-t)/{fall:.12g})))"
    band = 1 / min(s.rise_s, s.fall_s)
    model, grid = ems._prepare(ems.build_fixture(t), True, quality, band)
    probes = ems._probe_points(model, [job.probes["P1"]])
    if not probes:
        raise ValueError("P1 must be between the two reference planes.")
    root = ET.fromstring(ems._field_xml(model, grid, 0, job.duration_s, band, 121, True, probes))
    fdtd = root.find("FDTD")
    props = root.find("./ContinuousStructure/Properties")
    assert fdtd is not None and props is not None
    fdtd.set("f_max", f"{band:.12g}")
    excitation = fdtd.find("Excitation")
    assert excitation is not None
    excitation.attrib = {"Type": "10", "f0": f"{band:.12g}", "Function": pulse}
    # Match FYSA's PEC sheets but keep the 5 GHz dielectric loss.
    for sheet in props.findall("ConductingSheet"):
        sheet.tag = "Metal"
        del sheet.attrib["Conductivity"], sheet.attrib["Thickness"]
    # Keep a full-resolution strip covering the two field probes. The rest
    # of the mesh still participates in every time step.
    for dump in props.findall("DumpBox"):
        dump.set("SubSampling", "1,1,1")
        start = dump.find("./Primitives/Box/P1")
        stop = dump.find("./Primitives/Box/P2")
        assert start is not None and stop is not None
        start.attrib.update(X=str(0.4 * t.x_mm), Y="0.4", Z=str(t.bottom_mm + 0.35 * t.gap_mm))
        stop.attrib.update(X=str(t.x_mm + 0.15), Y=str(t.y_mm + 0.15), Z=str(t.length_mm))
    return model, probes, ET.tostring(root, encoding="unicode")


def reference_movie(
    job: Experiment, exe: Path, quality: str, *, stop: Event | None = None,
    progress: Callable[[str], None] | None = None,
) -> ems.FieldMovie:
    def report(message):
        if stop is not None and stop.is_set():
            raise InterruptedError("Stopped")
        if progress:
            progress(message)

    report("Preparing the matching openEMS model…")
    model, probes, xml = _problem(job, quality)
    with tempfile.TemporaryDirectory(prefix="fysa_validation_") as tmp:
        folder = Path(tmp)
        report(f"Checking the {quality} mesh in openEMS…")
        run_openems(exe, folder, xml, field_run=True, threads=4, cancel=stop)
        return ems._read_movie(model, folder, 0, 121, job.duration_s, probes, report, [])


def sample_fields(job: Experiment, movie: ems.FieldMovie, *, full_board: bool = False) -> Samples:
    """Compare vectors at fixed XY positions, independent of the display mesh."""
    history = movie.history
    if history is None:
        raise SolverError("The field solver returned no probe history.")
    source = history.volts["Port 1"]
    scale = source[np.argmax(abs(source))]
    if not np.isfinite(scale) or abs(scale) < 1e-20:
        raise SolverError("No pulse recorded at the driven port.")
    t = job.t
    # Just above L2 on the trace side, excluding H on the sheet itself.
    index = int(np.searchsorted(movie.z_mm, t.bottom_mm + t.gap_mm + 1e-6))
    if index == len(movie.z_mm) or movie.z_mm[index] >= t.length_mm - 1e-6:
        raise SolverError("The mesh has no H sample between L2 and the incoming trace.")
    radius = np.hypot(movie.x_mm[None, :] - t.x_mm, movie.y_mm[:, None] - t.y_mm)
    copper = radius >= t.antipad_mm / 2
    current = np.stack(
        [surface_current(movie, i, index, 1, copper) for i in range(len(movie.times_s))]
    )
    j = RegularGridInterpolator((movie.y_mm, movie.x_mm), np.moveaxis(current, 0, 2))(
        (t.y_mm, t.x_mm / 2)
    )
    # Avoid the southern return post at (7, 0.8) in the four-via case.
    e = RegularGridInterpolator((movie.z_mm, movie.y_mm, movie.x_mm), np.moveaxis(movie.e, 0, 3))(
        (t.bottom_mm + 0.5 * t.gap_mm, 0.75, 0.75 * t.x_mm)
    )
    raw_global = raw_near = raw_edge = None
    if full_board:
        sheet = np.linalg.norm(current, axis=-1)
        raw_global = float(sheet.max())
        raw_near = float(sheet[:, (radius <= 0.9) & copper].max())
        first = np.searchsorted(movie.z_mm, t.bottom_mm, side="right")
        last = np.searchsorted(movie.z_mm, t.bottom_mm + t.gap_mm)
        gap = movie.e[:, first:last]
        raw_edge = max(
            float(np.linalg.norm(face, axis=-1).max())
            for face in (gap[:, :, 0], gap[:, :, -1], gap[:, :, :, 0], gap[:, :, :, -1])
        )
    return Samples(
        float(abs(history.volts["Planes 1"]).max() * 1e3 / abs(scale)),
        float(np.linalg.norm(j, axis=-1).max() / abs(scale)),
        float(np.linalg.norm(e, axis=-1).max() / abs(scale)),
        raw_global,
        raw_near,
        raw_edge,
    )


def differences(built_in: Samples, reference: Samples) -> np.ndarray:
    """Absolute differences relative to openEMS, in percent."""
    a = np.array([built_in.plane_mv, built_in.jsurf, built_in.e_field])
    b = np.array([reference.plane_mv, reference.jsurf, reference.e_field])
    if not np.all(np.isfinite(a)) or not np.all(np.isfinite(b)) or np.any(b <= 0):
        raise SolverError("Expected a nonzero reference signal at each probe.")
    return 100 * np.abs(a - b) / b


def matches_preset(job: Experiment) -> bool:
    """Only compare the three defined coupons at the specified physical probes."""
    count = len(job.t.stitches)
    if count not in (0, 1, 4) or job.engine != FDTD or job.replay:
        return False
    target = video_experiment(return_count=count)
    if job.t != target.t or job.probes != target.probes or job.source.kind != "pulse":
        return False

    def inputs(j):
        s = j.source
        return (j.duration_s, j.dt_s, j.load, s.source_ohm, s.high_v, s.low_v,
                s.rise_s, s.fall_s, s.width_s, s.delay_s)

    return job.source.source_ohm is not None and bool(
        np.allclose(inputs(job), inputs(target), rtol=1e-9, atol=1e-18)
    )


@dataclass(frozen=True)
class Comparison:
    report: str


def check_video(job: Experiment, movie: ems.FieldMovie, stop: Event, *, progress) -> Comparison:
    """Run the independent solver and compare it to the existing FYSA recording."""
    if not matches_preset(job):
        raise ValueError("Re-select the video demo and use None, 1 via (+Y) or 4 vias.")
    exe = find_solver()
    if exe is None:
        raise SolverError("Set up openEMS in Board > Simulate > Solve in 3D first.")
    version = solver_version(exe)
    quality = "fine" if job.fine else "normal"
    built_in = sample_fields(job, movie)
    reference = sample_fields(job, reference_movie(job, exe, quality, stop=stop, progress=progress))
    delta = differences(built_in, reference)
    n = len(job.t.stitches)
    rows = [
        f"Video demo   •   {n} return via{'s' if n != 1 else ''}   •   600 ps",
        f"FYSA {'finer' if job.fine else 'standard'} vs openEMS {version} {quality}",
        "Peak magnitudes per volt at the driven port. Differences are relative to openEMS.",
    ]
    for i, (label, name, unit) in enumerate((
        ("P1 between planes", "plane_mv", "mV"),
        ("L2 outer Jsurf under the feed", "jsurf", "A/m"),
        ("E field inside the gap", "e_field", "V/m"),
    )):
        rows.append(
            f"{label}    FYSA {getattr(built_in, name):.3g} {unit}    "
            f"openEMS {getattr(reference, name):.3g} {unit}    Δ {delta[i]:.1f}%"
        )
    rows.append(
        "Jsurf is sampled at (3.5, 2) mm and E at (5.25, 0.75, 0.6) mm. "
        "The animation shows E at the perimeter. The two solvers use different meshes "
        "and sample H at different distances from the copper."
    )
    return Comparison("\n\n".join(rows))
