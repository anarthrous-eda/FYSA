"""Checks for the optional openEMS cross-check, without an installed solver."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import replace

import numpy as np
import pytest

from fysa.solver3d.openems import SolverError
from fysa.solver3d.transient import FieldMovie, ProbeHistory
from fysa.solver3d.transient_validation import Samples, _problem, differences, matches_preset, sample_fields
from fysa.transient_run import video_experiment


@pytest.mark.parametrize("count", [0, 1, 4])
def test_reference_matches_the_preset_and_uses_a_trapezoid(count):
    job = video_experiment(return_count=count)
    model, probes, xml = _problem(job, "normal")
    assert len(model.barrels) == count + 1
    assert [(b.x, b.y) for b in model.barrels[1:]] == list(job.t.stitches)
    assert probes == [(9.8, 2.0, 1.1, 0.1)]
    root = ET.fromstring(xml)
    fdtd = root.find("FDTD")
    assert fdtd is not None
    assert float(fdtd.attrib["MaxTime"]) == pytest.approx(600e-12, abs=1e-18)
    pulse = root.find("FDTD/Excitation")
    assert pulse is not None
    assert pulse.get("Type") == "10"
    # 32 ps 10-90%, 40 ps end to end, 80 ps between the ramp starts.
    assert pulse.get("Function") == "max(0,min(1,min(t/4e-11,(1.2e-10-t)/4e-11)))"
    assert [float(p.attrib["R"]) for p in root.findall(".//LumpedElement")] == [50, 50]
    assert not root.findall(".//ConductingSheet")
    assert len(root.findall(".//Metal")) == 5
    dielectric = root.find(".//Material[@Name='dielectric0']/Property")
    assert dielectric is not None and float(dielectric.attrib["Kappa"]) > 0
    assert [d.get("SubSampling") for d in root.findall(".//DumpBox")] == ["1,1,1"] * 2
    z = np.fromstring(root.findtext(".//ZLines") or "", sep=",")
    # Distinct mesh lines after serialisation, including the outer layer
    # at 0.1 + 1 + 0.1 mm and H nodes between the trace and upper plane.
    assert np.all(np.diff(z) > 0)
    assert np.any((z > 1.1) & (z < 1.2))


def test_unsupported_source_cannot_fall_back_to_gaussian():
    job = video_experiment()
    job.source = replace(job.source, kind="step")
    with pytest.raises(ValueError, match="trapezoid"):
        _problem(job, "fine")


@pytest.mark.parametrize("count", [0, 1, 4])
def test_validation_requires_the_same_drive_geometry_and_probes(count):
    job = video_experiment(return_count=count)
    assert matches_preset(job) and matches_preset(replace(job, fine=True))
    assert not matches_preset(replace(job, t=replace(job.t, height_mm=6)))
    assert not matches_preset(replace(job, probes={"P1": (10., 2.)}))
    assert not matches_preset(replace(job, replay=True))
    assert not matches_preset(replace(job, source=replace(job.source, delay_s=1e-12)))
    assert not matches_preset(replace(job, t=job.t.ring(1, 1.2)))


def test_samples_use_own_launch_and_exclude_sheet_and_antipad():
    job = video_experiment()
    times = np.array([0.0, 1e-12])
    volts = {"Port 1": np.array([0.0, -2.0]), "Planes 1": np.array([0.1, -0.08])}
    x = np.array([3.0, 4.0, 6.3, 7.0, 7.7])
    y = np.array([0.5, 1.0, 1.5, 2.0, 2.5])
    z = np.array([0.4, 0.8, 1.1, 1.15])
    e = np.zeros((2, 4, 5, 5, 3))
    h = np.zeros_like(e)
    h[:, 2] = 2000.0  # H exactly on the sheet is not the exterior value.
    h[1, 3] = (3.0, 4.0, 99.0)
    h[1, 3, 3, 3] = 1000.0  # No plane at the centre of the antipad.
    e[0, 0, ..., 2] = 4.0
    e[0, 1, ..., 2] = 8.0
    movie = FieldMovie(times, x, y, z, e, h, volts, history=ProbeHistory(times, volts, {}))
    measured = sample_fields(job, movie, full_board=True)
    assert measured.plane_mv == 50.0
    assert measured.jsurf == 2.5
    assert measured.e_field == pytest.approx(3.0)
    assert measured.raw_global == measured.raw_near == 5.0
    assert measured.raw_edge == 8.0
    assert sample_fields(job, movie) == Samples(50.0, 2.5, measured.e_field)
    with pytest.raises(SolverError, match="no H sample"):
        sample_fields(job, replace(movie, z_mm=np.array([0.4, 0.8, 1.1, 1.2])))


def test_compare_to_openems_with_a_nonzeroreference_movie():
    np.testing.assert_allclose(differences(Samples(90, 8, 9), Samples(100, 10, 6)), [10, 20, 50])
    with pytest.raises(SolverError, match="nonzero"):
        differences(Samples(90, 8, 9), Samples(0, 10, 6))
