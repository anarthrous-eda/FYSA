"""Surface pads in the interconnect model (fysa.sim.netgraph)."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim.netcircuit import build_net_circuit
from fysa.sim.netgraph import build_graph
from fysa.sim.settings import SimSettings
from fysa.sim.tdr import net_path_profile
from fysa.solver2d.board_xsec import trace_impedance
from fysa.trace_props import trace_props
from fysa.viewer.copper import build_copper

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup


def line_board(w: float = 1.0, h: float = 0.6, *, rotation: float = 0.0, middle: bool = False,
               end: tuple[float, float] = (40, 0), **pad) -> DesignBuilder:
    """A 0.15 mm trace from U1 to U2, whose pads are *w* x *h*; with
    *middle*, over a pad of R1 half way too."""
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=end)
    if middle:
        d.part("R1", "10k", {"1": "SIG"}, at=(end[0] / 2, end[1] / 2))
    d.pads = [replace(p, width_mm=w, height_mm=h, rotation_deg=rotation, **pad) for p in d.pads]
    d.track("SIG", (0, 0), end, width=0.15)
    return d


def pad_area(g, name: str) -> float:
    return sum(p.width_mm * p.length_mm for p in [*g.lines, *g.pad_stubs] if p.pad == name)


def test_a_pad_is_a_wide_stretch_and_an_open_end():
    g = build_graph(line_board().board(), ["SIG"], pads=True)
    run = [p for p in g.lines if p.pad == "U1.1"]
    stub = [p for p in g.pad_stubs if p.pad == "U1.1"]
    assert [(p.width_mm, p.trace_width_mm) for p in run] == [(0.6, 0.15)]
    assert run[0].length_mm == pytest.approx(0.5) and stub[0].length_mm == pytest.approx(0.5)
    assert stub[0].a == g.pins[("U1", "1")]
    assert g.routed_length_mm("SIG") == pytest.approx(40.0)


@pytest.mark.parametrize("rotation", [0.0, 90.0, 30.0])
@pytest.mark.parametrize("end", [(40, 0), (0, 40), (30, 30)])
def test_the_pads_area_is_kept_whichever_way_the_trace_leaves(rotation, end):
    g = build_graph(line_board(rotation=rotation, end=end, middle=True).board(), ["SIG"],
                    pads=True)
    for name in ("U1.1", "U2.1", "R1.1"):
        assert pad_area(g, name) == pytest.approx(0.6, rel=0.06), name


def test_pads_left_at_45_degrees_come_out_equal():
    widths = set()
    for x, y in ((30, 30), (30, -30), (-30, 30), (30.0001, 30), (30, 30.0001)):
        g = build_graph(line_board(end=(x, y)).board(), ["SIG"], pads=True)
        widths |= {p.width_mm for p in g.lines if p.pad}
        widths |= {p.width_mm for p in g.pad_stubs}
    assert max(widths) - min(widths) < 0.2 and len(widths) <= 2


def test_a_round_pad_has_its_own_area():
    g = build_graph(line_board(0.8, 0.8, shape=1).board(), ["SIG"], pads=True)
    assert pad_area(g, "U1.1") == pytest.approx(np.pi * 0.4 ** 2, rel=0.03)


def test_a_pad_narrower_than_the_trace_changes_nothing():
    d = line_board(0.1, 0.1)
    g = build_graph(d.board(), ["SIG"], pads=True)
    assert not any(p.pad for p in g.lines) and not g.pad_stubs


def test_through_hole_pads_are_left_out():
    g = build_graph(line_board(is_through_hole=True, hole_mm=0.3).board(), ["SIG"], pads=True)
    assert not g.pads and not any(p.pad for p in g.lines)


def test_capacitance_of_the_net_is_the_traces_plus_the_pads():
    board = line_board().board()

    def farads(**kw) -> float:
        s = SimSettings(losses=False, steps=False, **kw)
        nc = build_net_circuit(board, ["SIG"], settings=s, depth=0, include_pins=False)
        f = np.array([1e6])
        z = nc.circuit.port_impedance(f, [(nc.pin_nodes[("U1", "1")], "0")])[0, 0, 0]
        return float((1 / z).imag / (2 * np.pi * f[0]))
    narrow = trace_impedance(board.stackup, 1, 0.15).c_pf_per_mm
    wide = trace_impedance(board.stackup, 1, 0.6).c_pf_per_mm
    assert farads(pads=False) * 1e12 == pytest.approx(40 * narrow, rel=1e-3)
    assert farads() * 1e12 == pytest.approx(39 * narrow + 2 * wide, rel=1e-3)
    extra = trace_props(board, ProjectFile(), "SIG").base.pads
    assert extra.count == 2 and extra.c_pf == pytest.approx(2 * wide - narrow, rel=1e-6)


def test_tdr_dip_is_that_of_the_pads_capacitance():
    """A short pad half way is a shunt capacitor: an edge of 0 to 100 % time
    T reflects C Z0 / 2T of itself."""
    board = line_board(0.6, 0.6, middle=True, end=(80, 0)).board()
    p = net_path_profile(board, ProjectFile(), ["SIG"], rise_s=60e-12,
                         settings=SimSettings(losses=False))
    a, b = (trace_impedance(board.stackup, 1, w) for w in (0.15, 0.6))
    # Less the capacitance a line of Z0 would have with the pad's inductance.
    c = 0.6e-12 * (b.c_pf_per_mm - b.l_nh_per_mm * 1e3 / a.z0 ** 2)
    near = (p.tdr_d > 30) & (p.tdr_d < 50)
    dip = float(p.tdr_z[near].min())
    rho = (a.z0 - dip) / (a.z0 + dip)
    assert rho == pytest.approx(c * a.z0 / (2 * 60e-12 / 0.8), rel=0.15)
    assert p.pad_range == pytest.approx((b.z0, b.z0)) and p.z_range == pytest.approx((a.z0,) * 2)


def test_a_cut_out_under_a_pad_leaves_it_at_the_traces_width():
    d = line_board()
    d.pour("GND", 2, -5, 45, 5, 2)              # nothing under U1
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    g = build_graph(board, ["SIG"], pads=True)
    assert g.pads == ["U2.1"] and {p.pad for p in g.lines} == {"", "U2.1"}
    assert any("U1.1" in n and "No plane" in n for n in g.notes)


def test_pads_can_be_turned_off():
    board = line_board().board()
    p = net_path_profile(board, ProjectFile(), ["SIG"], with_tdr=False,
                         settings=SimSettings(pads=False))
    assert [s.kind for s in p.sections] == ["trace"] and p.pad_range is None
    off = trace_props(board, ProjectFile(sim_settings={"pads": False}), "SIG")
    on = trace_props(board, ProjectFile(), "SIG")
    assert off.base.pads is None and on.base.pads is not None
    # The trace's own figures don't depend on it.
    assert (on.length_mm, on.c_pf, on.l_nh) == pytest.approx((off.length_mm, off.c_pf, off.l_nh))
