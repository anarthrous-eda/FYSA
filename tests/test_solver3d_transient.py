"""Field recordings use openEMS's Cartesian VTK and voltage probe outputs."""
from __future__ import annotations

import base64
import struct
import threading
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point

from fysa.solver3d import transient as tr
from fysa.solver3d._vtr import read_vtr
from fysa.solver3d.install import find_solver
from fysa.solver3d.model import LinePort, LumpedPort
from fysa.solver3d.openems import Cancelled, SolverError, model_xml
from fysa.solver3d.store import find_targets, model_for
from fysa.transient import Transition
from tests.solver3d_boards import PLAIN, board


def _dump(path: Path, scale=1., fmt="ascii"):
    """A small VTR with nonuniform x and a known vector at each point."""
    vectors = np.arange(36, dtype=np.float32).reshape(2, 2, 3, 3) * scale
    compressed = fmt in ("compressed", "base64")
    root = ET.Element("VTKFile", type="RectilinearGrid", byte_order="LittleEndian")
    if compressed:
        root.set("compressor", "vtkZLibDataCompressor")
    piece = ET.SubElement(ET.SubElement(root, "RectilinearGrid"), "Piece", Extent="0 2 0 1 0 1")
    appended = b""

    def add(parent, values, n):
        nonlocal appended
        field = ET.SubElement(parent, "DataArray", type="Float32", NumberOfComponents=str(n))
        a = np.array(values, dtype="<f4").ravel()
        if fmt == "ascii":
            field.set("format", "ascii")
            field.text = " ".join(map(str, a))
            return
        raw = a.tobytes()
        if compressed:
            parts = [zlib.compress(raw[i:i + 32]) for i in range(0, len(raw), 32)]
            header = np.array([len(parts), 32, len(raw) % 32, *map(len, parts)], "<u4")
            encoded = base64.b64encode(header.tobytes()) + base64.b64encode(b"".join(parts))
        else:
            raw = struct.pack("<I", len(raw)) + raw
            encoded = raw if fmt == "raw" else base64.b64encode(raw)
        if fmt in ("raw", "base64"):
            field.attrib.update(format="appended", offset=str(len(appended)))
            appended += encoded
        else:
            field.set("format", "binary")
            field.text = encoded.decode("ascii")

    add(ET.SubElement(piece, "PointData"), vectors, 3)
    coords = ET.SubElement(piece, "Coordinates")
    for axis in ([0, .010, .030], [0, .015], [0, .0014]):
        add(coords, axis, 1)
    if appended:
        ET.SubElement(root, "AppendedData", encoding=fmt).text = "_REPLACE"
    path.write_bytes(ET.tostring(root).replace(b"_REPLACE", b"_" + appended))
    return vectors


@pytest.mark.parametrize("fmt", ["ascii", "binary", "compressed", "base64", "raw"])
def test_read_openems_vector_grid(tmp_path, fmt):
    path = tmp_path / "Et_00001.vtr"
    expected = _dump(path, fmt=fmt)
    x, y, z, data = read_vtr(path)
    np.testing.assert_allclose(x, [0., .010, .030])
    np.testing.assert_allclose(y, [0., .015])
    np.testing.assert_allclose(z, [0., .0014])
    np.testing.assert_array_equal(data, expected)


def test_incomplete_frame_is_an_error(tmp_path):
    path = tmp_path / "Et_00001.vtr"
    _dump(path, fmt="raw")
    path.write_bytes(path.read_bytes()[:-40])
    with pytest.raises(SolverError, match=path.name):
        read_vtr(path)


def test_fixture_geometry_and_finite_boundaries():
    t = Transition(stitches=((15., 6.5), (15., 8.5)))
    m = tr.build_fixture(t)
    assert m.box == (0., 0., 30., 15.)
    assert len(m.barrels) == 3 and m.barrels[0].signal
    assert not m.sheets[1].shape.covers(Point(15., 7.5))
    assert all(s.shape.covers(Point(15., 6.5)) for s in m.sheets[1:3])
    finite, g = tr._prepare(m, True, "quick", 15e9)
    for p in finite.ports:
        assert isinstance(p, LumpedPort)
        assert 0 < p.x < 30 and p.r_ohm == 50
        assert any(s.shape.covers(Point(p.x, p.y)) for s in finite.sheets if s.z == p.z)
    assert g.x[0] < -1 and g.x[-1] > 31
    assert all(isinstance(p, LinePort) for p in m.ports)
    plain, g0 = tr._prepare(m, False, "quick", 15e9)
    assert plain.sheets[1].shape.covers(Point(g0.x[0], 5.))
    assert "DumpBox" not in model_xml(plain, g0, 0)
    assert "MaxTime" not in model_xml(plain, g0, 0)
    assert tr._probe_points(m, [(15., 7.5), (2., 3.)]) == [(2., 3., 1.2, .2)]


def test_port_terminals_are_written_on_the_mesh_lines():
    """openEMS ignores a flat excitation that is not exactly on a line."""
    m, g = tr._prepare(tr.build_fixture(Transition(
        width_mm=18., height_mm=9., x_mm=9., y_mm=4.5)), True, "quick", 28.5e9)
    root = ET.fromstring(model_xml(m, g, 0))
    lines = root.find(".//XLines").text.split(",")
    for name in ("r0", "r1", "drive", "u0", "u1"):
        for corner in root.findall(f".//*[@Name='{name}']/Primitives/Box/*"):
            assert corner.get("X") in lines


def test_cross_net_fixture_capacitor_and_pulse_recording():
    m = tr.build_fixture(Transition(ref_b="3V3", caps=((16., 8., 1e-9, .02, .5e-9),)))
    m, g = tr._prepare(m, True, "normal", 15e9)
    root = ET.fromstring(tr._field_xml(m, g, 1, 5e-10, 15e9, 120, True, []))
    assert root.find("FDTD").get("endCriteria") == "0"
    assert float(root.find("FDTD").get("MaxTime")) == 5e-10
    assert root.find("FDTD/Excitation").get("f0") == "0"
    dumps = root.findall(".//DumpBox")
    assert [p.get("DumpType") for p in dumps] == ["0", "1"]
    assert all(p.get("FileType") == "0" and p.get("DumpMode") == "1" for p in dumps)
    assert root.find(".//Material[@Name='dielectric0']/Primitives/Box/P2").get("X") == "30"
    cap = root.find(".//LumpedElement[@Name='Cap0']")
    assert cap.get("LEtype") == "1"
    assert [float(cap.get(k)) for k in ("R", "L", "C")] == [.02, .5e-9, 1e-9]
    assert root.find(".//Excitation[@Name='drive']") is not None


@pytest.mark.parametrize("finite", [True, False])
def test_capture_on_fixture_and_board_cutout(tmp_path, monkeypatch, finite):
    if finite:
        m = tr.build_fixture(Transition())
    else:
        b = board("via_through", tmp_path)
        m = model_for(b, find_targets(b, ["SIG"], PLAIN)[0], PLAIN)
    locations = []

    def run(exe, folder, xml, **kwargs):
        locations.append(folder)
        assert kwargs["field_run"]
        root = ET.fromstring(xml)
        assert len(root.findall(".//DumpBox")) == 2
        assert len(root.findall(".//LumpedElement")) == (2 if finite else 0)
        t = np.linspace(0, .5e-9, 5)
        for node in root.findall(".//ProbeBox"):
            name = node.get("Name")
            if name.startswith(("u", "plane")):
                np.savetxt(folder / name, np.column_stack([t, np.array([0, 1, 2, 1, 0])]))
        for i in range(5):
            _dump(folder / f"Et_{i:06d}.vtr", scale=i, fmt="base64")
            _dump(folder / f"Ht_{i:06d}.vtr", scale=i / 2, fmt="binary")
        kwargs["progress"](1.)

    monkeypatch.setattr(tr, "run_openems", run)
    seen = []
    movie = tr.capture(m, Path("openEMS"), finite=finite, frames=3, progress=seen.append)
    assert movie.e.shape == (3, 2, 2, 3, 3) and movie.h.shape == movie.e.shape
    assert movie.h.dtype == np.float32
    np.testing.assert_allclose(movie.x_mm, [0, 10, 30])
    np.testing.assert_allclose(movie.times_s, [0, .25e-9, .5e-9])
    np.testing.assert_allclose(movie.probes["Port 1"], [0, 1, 0])
    np.testing.assert_allclose(movie.probes["Planes 2"], [0, 1, 0])
    np.testing.assert_allclose(movie.e[2, 1, 1, 2], [66., 68., 70.])
    np.testing.assert_allclose(movie.h[2, 1, 1, 2], [33., 34., 35.])
    assert seen and not locations[0].exists()


def test_cancel_before_start_and_while_stepping(monkeypatch):
    m = tr.build_fixture(Transition())
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        tr.capture(m, Path("openEMS"), cancel=stop)
    stop.clear()

    def tell(text):
        if text.startswith("Solving"):
            raise InterruptedError

    def run(exe, folder, xml, **kwargs):
        kwargs["progress"](.1)
        assert stop.is_set()
        raise Cancelled("Stopped")

    monkeypatch.setattr(tr, "run_openems", run)
    with pytest.raises(InterruptedError):
        tr.capture(m, Path("openEMS"), progress=tell, cancel=stop)


@pytest.mark.skipif(find_solver() is None, reason="openEMS is not installed")
def test_real_openems_records_a_finite_transition():
    m = tr.build_fixture(Transition(width_mm=10., height_mm=6., x_mm=5., y_mm=3.))
    movie = tr.capture(m, find_solver(), duration_ps=250, rise_ps=30, finite=True, frames=32)
    assert len(movie.times_s) > 10
    assert np.isfinite(movie.e).all() and np.max(abs(movie.e)) > 0
    assert np.isfinite(movie.h).all() and np.max(abs(movie.h)) > 0
    assert np.max(abs(movie.probes["Port 2"])) > 0
    assert np.argmax(abs(movie.probes["Port 1"])) < np.argmax(abs(movie.probes["Port 2"]))
