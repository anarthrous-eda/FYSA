"""Board selections survive conversion into an editable electrical topology."""
from __future__ import annotations

import pytest

from fysa.prelayout.from_board import topology_from_net, topology_from_pair, topology_from_selection
from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Topology
from fysa.project_file import ProjectFile
from fysa.trace_props import SegRef, net_segments

from .design_builder import DesignBuilder
from .test_bundles import sandwich
from .test_coupling import four_layer_stackup


def routed():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "BUF", {"1": "CLK"}, at=(0, 0))
    b.part("U2", "ADC", {"1": "CLK"}, at=(50, 0))
    for a, end in [(0, 10), (10, 15), (15, 30), (30, 50)]:
        b.track("CLK", (a, 0), (end, 0))
    return b


def test_focus_preserves_channel_and_picked_boundaries():
    board = routed().board()
    refs = net_segments(board, "CLK")
    original = topology_from_net(board, ProjectFile(), "CLK")
    assert len([b for b in original.blocks if b.type == "tline"]) == 1
    topo = topology_from_selection(board, ProjectFile(), ["CLK"], segments=refs[1:3])
    assert not topo.problems()
    result = Topology.from_dict(topo.to_dict())
    lines = [b for b in result.blocks if b.type == "tline"]
    assert sorted(b.p("length_mm") for b in lines) == [5, 10, 15, 20]
    picked = [b for b in lines if b.origin["selected"]]
    assert sorted(b.origin["segments"][0] for b in picked) == [
        ["CLK", 1, 0, 1], ["CLK", 1, 0, 2]]
    assert all(b.origin["spans"] for b in lines)
    assert {b.origin["part"] for b in result.blocks if b.type != "tline"} == {"U1", "U2"}
    assert "inferred driver" in result.notes
    assert not simulate(result).cases[0].error
    split = topology_from_selection(board, None, ["CLK"], split_all=True)
    assert len([b for b in split.blocks if b.type == "tline"]) == len(refs)


def test_isolated_segments_with_cut_impedances_and_rejected_disjoint_run():
    board = routed().board()
    refs = net_segments(board, "CLK")
    topo = topology_from_selection(board, None, ["CLK"], scope="segments", segments=refs[1:3],
                                   source_ohm=27, load_ohm=75)
    assert topo.block("CUT_SOURCE").p("r_out_ohm") == 27
    assert topo.block("CUT_LOAD").p("r_in_ohm") == 75
    assert sum(b.p("length_mm") for b in topo.blocks if b.type == "tline") == 20
    assert not topo.problems()
    assert not simulate(topo).cases[0].error
    with pytest.raises(ValueError, match="connected"):
        topology_from_selection(board, None, ["CLK"], scope="segments",
                                segments=[refs[0], refs[-1]])
    with pytest.raises(ValueError, match="outside"):
        topology_from_selection(board, None, ["CLK"], segments=[SegRef("OLD", 1, 0, 1)])


def test_isolated_rail_keeps_arc_and_connecting_via():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.arc("GND", (0, 0), 10, 0, 90)
    b.via("GND", 0, 10)
    b.track("GND", (0, 10), (20, 10), layer=32)
    board = b.board()
    topo = topology_from_selection(board, None, ["GND"], scope="segments",
                                   segments=net_segments(board, "GND"))
    assert topo.block("VIA").type == "via"
    assert topo.block("VIA").origin["via"] == [0, 10]
    assert topo.block("VIA").p("drill_mm") == 0.3
    assert max(len(b.origin.get("spans", [])) for b in topo.blocks) >= 9
    assert "rail" in topo.notes and not topo.problems()


def test_spi_cs_preserves_measured_antipads_in_saved_schematic():
    from fysa.board import load_board
    from fysa.prelayout.lines import via_line
    from fysa.viewer.copper import build_copper

    from .test_trace_props import DEMO
    board = load_board(DEMO, use_cache=False)
    estimated = topology_from_net(board, ProjectFile(), "SPI_CS").block("VIA")
    assert estimated.origin["geometry"]["antipad_source"] == "assumed"
    assert via_line(estimated).impedance == pytest.approx(39.804, abs=0.01)
    board.attach_copper(build_copper(board).shapes)
    exported = topology_from_net(board, ProjectFile(), "SPI_CS")
    topo = Topology.from_dict(exported.to_dict())
    vias = [b for b in topo.blocks if "via" in b.origin]
    assert len(vias) == 2
    for b in vias:
        assert b.type == "via" and b.p("definition") == "impedance"
        assert b.origin["geometry"]["antipad_source"] == "measured"
        assert b.p("antipad_mm") == pytest.approx(1.094, abs=0.001)
        # No ground via within 13 mm of either: far more inductance than the
        # coaxial line's 37 ohm has.
        assert via_line(b).impedance == pytest.approx(68.0, abs=2.0)
    old = topology_from_net(board, ProjectFile(sim_settings={"via_fields": False}), "SPI_CS")
    for b in (b for b in old.blocks if "via" in b.origin):
        assert b.p("definition") == "geometry"
        assert via_line(b).impedance == pytest.approx(37.147, abs=0.01)


def test_surface_pad_sections_preserve_selection_and_stubs_are_off_path():
    from .test_pads import line_board
    board = line_board().board()
    refs = net_segments(board, "SIG")
    project = ProjectFile(sim_settings={"pads": True})
    t = topology_from_selection(board, project, ["SIG"], segments=refs)
    pads = [b for b in t.blocks if b.origin.get("pad")]
    assert len(pads) == 4 and sum(b.origin["stub"] for b in pads) == 2
    for b in pads:
        assert b.origin["selected"] == (not b.origin["stub"])
        assert b.origin["pins"] in ([["U1", "1"]], [["U2", "1"]])
        assert b.p("width_mm") == pytest.approx(0.6)
    assert not t.problems() and not simulate(t).cases[0].error
    bare = topology_from_selection(board, project, ["SIG"], pads=False)
    assert not any(b.origin.get("pad") for b in bare.blocks)
    path = topology_from_selection(board, None, ["SIG"], scope="path", pads=True,
                                   pins=[("U1", "1"), ("U2", "1")])
    assert sum("pad" in b.origin for b in path.blocks) == 2
    assert not any(b.origin.get("stub") for b in path.blocks)
    cut = topology_from_selection(board, project, ["SIG"], segments=refs, scope="segments")
    assert not any(b.origin.get("pad") for b in cut.blocks)


def test_pin_path_crosses_series_resistor_and_omits_branch():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "BUF", {"1": "CLK"}, at=(0, 0))
    b.part("R1", "33", {"1": "CLK", "2": "CLK_OUT"}, at=(10, 0))
    b.part("U2", "LOAD", {"1": "CLK_OUT"}, at=(30, 0))
    b.part("U3", "TAP", {"1": "CLK_OUT"}, at=(20, 5))
    b.track("CLK", (0, 0), (10, 0))
    b.track("CLK_OUT", (11, 0), (30, 0))
    b.track("CLK_OUT", (20, 0), (20, 5))
    topo = topology_from_selection(b.board(), None, ["CLK"], scope="path",
                                   pins=[("U1", "1"), ("U2", "1")])
    assert not topo.has_block("U3_1")
    assert topo.block("R1").origin["pins"] == [["R1", "1"], ["R1", "2"]]
    assert sum(b.p("length_mm") for b in topo.blocks if b.type == "tline") == 29
    assert not topo.problems() and not simulate(topo).cases[0].error
    partial = topology_from_selection(b.board(), None, ["CLK"], scope="path",
                                      pins=[("R1", "2"), ("U3", "1")], source_ohm=10.0)
    assert partial.block("CUT_SOURCE").p("r_out_ohm") == 10.0
    assert partial.has_block("U3_1") and not partial.has_block("R1")
    assert not partial.problems()
    project = ProjectFile()
    project.xnet_rules["max_series_ohm"] = 10.0
    with pytest.raises(ValueError, match="Both pins"):
        topology_from_selection(b.board(), project, ["CLK"], scope="path",
                                pins=[("U1", "1"), ("U2", "1")])


@pytest.mark.parametrize(("net", "expected"), [("+1V8", 1.8), ("VCC", 2.5)])
def test_pull_up_uses_named_voltage_or_explicitly_assumes_signal_swing(net, expected):
    b = routed()
    b.part("R1", "1k", {"1": "CLK", "2": net}, at=(10, 0))
    t = topology_from_net(b.board(), ProjectFile(sim_settings={"v_io": 2.5}), "CLK")
    rail = next(b for b in t.blocks if b.type == "driver" and b.p("data") == "quiet high")
    assert rail.p("v_high_v") == pytest.approx(expected)
    assert ("Pull-up supply assumed" in t.notes) == (net == "VCC")
    assert any("R1.b" in n and f"{rail.id}.out" in n for n in t.nets())


def test_explicit_neighbours_and_selected_coupled_segments():
    board = sandwich().board()
    segs = net_segments(board, "AIN")
    topo = topology_from_selection(board, ProjectFile(), ["AIN", "SCLKB"], segments=[segs[1]])
    assert not topo.problems()
    selected = [b for b in topo.blocks if b.origin.get("selected")]
    assert selected and all(b.type == "coupled" for b in selected)
    assert all(set(b.origin["nets"]) == {"AIN", "SCLKB"} for b in selected)
    assert all(b.origin["picked_nets"] == ["AIN"] for b in selected)
    assert all(len(b.origin["spans"]) >= 2 for b in selected)
    together = topology_from_selection(board, None, ["AIN", "SCLKB"], segments=[segs[1]],
                                       aggressors=1)
    bundle = next(b for b in together.blocks if b.origin.get("selected"))
    assert bundle.p("n_lines") == 3
    assert sorted(bundle.origin["geometry"]["order"]) == [0, 1, 2]
    assert bundle.p("spacing_mm") == pytest.approx(0.15)
    assert not together.problems()


def test_two_unrelated_channels_keep_independent_sources_and_loads():
    b = routed()
    b.part("U3", "BUF", {"2": "DATA"}, at=(0, 20))
    b.part("U4", "ADC", {"2": "DATA"}, at=(50, 20))
    b.track("DATA", (0, 20), (50, 20))
    t = topology_from_selection(b.board(), None, ["CLK", "DATA", "CLK"])
    assert not t.problems()
    assert t.block("U1_1").p("data") == "main"
    assert t.block("U3_2").p("data") == "other"
    assert t.block("U4_2").origin["nets"] == ["DATA"]
    assert len([b for b in t.blocks if b.type == "tline"]) == 2
    assert not simulate(t).cases[0].error


@pytest.mark.parametrize("reverse_output", [False, True])
def test_differential_pair_follows_both_series_capacitors(reverse_output):
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "TX", {"1": "D_P", "2": "D_N"}, at=(0, 0))
    b.part("U2", "RX", {"1": "OUT_P", "2": "OUT_N"}, at=(50, 0))
    for i, leg in enumerate(("P", "N")):
        net, out = f"D_{leg}", f"OUT_{leg}"
        y = 3.0 + i * 0.35
        b.part(f"C{i + 1}", "100n", {"1": net, "2": out}, at=(20, y))
        b.track(net, (i, 0), (i, y)).track(net, (i, y), (20, y))
        if reverse_output:
            b.track(out, (50 + i, 0), (50 + i, y)).track(out, (50 + i, y), (21, y))
        else:
            b.track(out, (21, y), (50 + i, y)).track(out, (50 + i, y), (50 + i, 0))
    board = b.board()
    if reverse_output:
        topo = topology_from_selection(board, ProjectFile(), ["D_P", "D_N"],
                                       pairs=[("D_P", "D_N")], segments=net_segments(board, "OUT_N"))
        picked = [b for b in topo.blocks if b.origin.get("selected")]
        assert picked and all(b.origin["picked_nets"] == ["OUT_N"] for b in picked)
    else:
        topo = topology_from_pair(board, ProjectFile(), "D_P", "D_N")
    assert not topo.problems()
    assert {b.id for b in topo.blocks if b.type == "capacitor"} == {"C1", "C2"}
    assert topo.block("U1_TX").origin["pins"] == [["U1", "1"], ["U1", "2"]]
    assert topo.block("U2_RX").origin["pins"] == [["U2", "1"], ["U2", "2"]]
    assert {n for b in topo.blocks if b.type == "coupled" for n in b.origin["nets"]} == {
        "D_P", "D_N", "OUT_P", "OUT_N"}
    # Both sides of the series capacitors face forward in electrical order.
    # Each schematic pin must still identify its own original board net.
    for a, b in topo.physical_wires():
        first, _, pin_a = a.partition(".")
        second, _, pin_b = b.partition(".")
        assert pin_a.startswith(("out.", "b")) != pin_b.startswith(("out.", "b"))
        assert topo.block(first).board_nets(pin_a) == topo.block(second).board_nets(pin_b)
    assert not simulate(topo).cases[0].error
