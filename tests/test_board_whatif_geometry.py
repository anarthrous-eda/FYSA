"""Editable sections carried from a board to What-if."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.prelayout.board_geometry import attach_geometry, cross_section
from fysa.prelayout.from_board import topology_from_net, topology_from_pair
from fysa.prelayout.lines import coupled_line, line_model, via_line
from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Block, Sweep, Topology
from fysa.project_file import ProjectFile
from fysa.sim.netgraph import CoupledPiece, barrel_z0
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance

from .test_bundles import sandwich
from .test_sim_channel import pair_board
from .test_sim_si import bus_board


def test_line_baseline_layer_change_and_width_sweep(tmp_path):
    board = bus_board().board()
    topo = topology_from_net(board, ProjectFile(), "SCLK")
    path = topo.save(tmp_path / "clock.whatif")
    t = Topology.load(path)
    line = next(b for b in t.blocks if b.type == "tline" and not b.origin.get("pad"))
    assert line.p("definition") == "rlgc"
    assert line.p("width_mm") == 0.15 and line.p("height_mm") == 0.1
    baseline = line_model(line, t.resolve)
    line.params["definition"] = "stackup"
    assert line_model(line, t.resolve).impedance == pytest.approx(
        trace_impedance(board.stackup, 1, 0.15).z0, rel=1e-5)
    layer = line.origin["geometry"]["layers"]["3"]
    line.params.update(layer["params"])
    assert line.p("structure") == "stripline" and line.p("height_mm") == 1.2
    assert line_model(line, t.resolve).impedance == pytest.approx(
        trace_impedance(board.stackup, 3, 0.15).z0, rel=1e-4)
    t.sweeps = [Sweep(f"{line.id}.width_mm", [0.15, 0.28])]
    a, b = simulate(t).cases
    assert not a.error and not b.error
    assert a.line_sections[line.id].z0() > b.line_sections[line.id].z0()
    line.params["definition"] = "rlgc"
    restored = line_model(line, t.resolve)
    assert np.array_equal(restored.L, baseline.L) and np.array_equal(restored.C, baseline.C)


def test_via_drill_clearance_and_open_stub():
    t = topology_from_net(bus_board().board(), ProjectFile(), "VSIG")
    vias = [b for b in t.blocks if b.origin.get("via")]
    assert len(vias) == 2 and all(b.type == "via" for b in vias)
    v = vias[0]
    assert v.p("definition") == "geometry"
    assert v.origin["layer_names"] == ["Top", "L2"]
    assert v.origin["geometry"]["antipad_source"]
    assert v.p("stub_a_mm") == 0 and v.p("stub_b_mm") > 0
    original = via_line(v)
    assert "stub resonance" in original.summary
    v.params.update(drill_mm=0.2, antipad_mm=1.2, length_mm=0.09, er=3.8)
    model = via_line(v)
    assert model.impedance == pytest.approx(barrel_z0(0.2, 1.2, 3.8))
    assert model.delay_s < original.delay_s
    t.sweeps = [Sweep(f"{v.id}.stub_b_mm", [0, v.p("stub_b_mm")])]
    bare, stubbed = simulate(t).cases
    assert not bare.error and not stubbed.error
    assert "stub resonance" not in bare.lines[v.id] and "stub resonance" in stubbed.lines[v.id]
    v.params["antipad_mm"] = 0.1
    assert any("antipad" in p for p in t.problems())


def test_coupled_segment_spacing_and_asymmetric_width():
    topo = topology_from_pair(pair_board(gap=0.18).board(), ProjectFile(), "LNK_P", "LNK_N")
    t = Topology.from_dict(topo.to_dict())
    b = max((b for b in t.blocks if b.type == "coupled"), key=lambda b: b.p("length_mm"))
    assert b.p("definition") == "rlgc" and b.p("spacing_mm") == pytest.approx(0.18)
    b.params["definition"] = "stackup"
    before = coupled_line(b)
    b.params["spacing_mm"] = 0.35
    after = coupled_line(b)
    assert abs(after.C[0, 1]) < abs(before.C[0, 1])
    b.params.update(per_line=True, width2_mm=0.25)
    asym = coupled_line(b)
    assert asym.C[1, 1] > asym.C[0, 0]
    r = asym.r_fn(np.array([1e9]))
    assert r[0, 0, 0].real > r[0, 1, 1].real
    b.params["spacing_mm"] = 0.0
    assert any("Spacing" in p for p in t.problems())


def test_bundle_places_victim_between_aggressors():
    t = topology_from_net(sandwich().board(), ProjectFile(), "AIN", aggressors=2)
    b = next(b for b in t.blocks if b.type == "coupled")
    assert b.origin["geometry"]["order"][1] == 2
    b.params.update(definition="stackup", per_line=True, spacing2_mm=0.25)
    xs = cross_section(b)
    ordered = sorted(xs.strips, key=lambda s: s.x0)
    assert ordered[1].name == "t2"
    assert ordered[2].x0 - ordered[1].x1 == pytest.approx(0.25)
    assert not simulate(t).cases[0].error


def test_mixed_layer_coupling_keeps_electrical_definition():
    b = Block("X", "coupled", {"definition": "rlgc"})
    p = CoupledPiece(("a", "b"), ("c", "d"), ("CLK", "DATA"), (1, 2),
                     (0.15, 0.15), 4.0, 0.07, 0.02)
    attach_geometry(b, bus_board().board(), p, SimSettings())
    assert "different layers" in b.origin["geometry"]["warning"]
    assert b.params == {"definition": "rlgc"}


def test_inspector_geometry_switch_and_layer_are_undoable(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.prelayout import settings_tab
    from fysa.viewer.prelayout.window import PrelayoutWindow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_tab, "live_autorun", lambda: False)
    win = PrelayoutWindow()
    win.show()
    try:
        t = topology_from_net(bus_board().board(), ProjectFile(), "SCLK")
        line = next(b for b in t.blocks if b.type == "tline" and not b.origin.get("pad"))
        win.set_topology(t, path=None)
        win.scene.select_block(line.id)
        win.inspector._edits["__geometry__"].click()
        app.processEvents()
        assert win.topo.block(line.id).p("definition") == "stackup"
        combo = win.inspector._edits["board_layer"]
        combo.setCurrentIndex(combo.findData("3"))
        app.processEvents()
        assert win.topo.block(line.id).p("height_mm") == 1.2
        assert win.topo.block(line.id).p("structure") == "stripline"
        win.undo.undo()
        assert win.topo.block(line.id).p("height_mm") == 0.1
        assert win.topo.block(line.id).p("structure") == "microstrip"
        win.undo.undo()
        assert win.topo.block(line.id).p("definition") == "rlgc"
    finally:
        win.undo.setClean()
        win.setWindowModified(False)
        win.close()
        app.processEvents()
