"""The transient snapshot is optional metadata on a normal board export."""
from dataclasses import replace
from pathlib import Path

import pytest

from fysa.board import load_board
from fysa.examples import example_designs
from fysa.prelayout.from_board import topology_from_selection
from fysa.prelayout.topology import Topology
from fysa.project_file import design_of, example_setup_for
from fysa.transient import attach_transitions, demo_topology, from_block
from fysa.viewer.copper import build_copper

from .test_returns import layer_change_board


def _export(board):
    copper = build_copper(board)
    board.attach_copper(copper.shapes)
    return topology_from_selection(board, None, ["SCLK"]), copper


def test_preserve_active_layer_span_local_width_and_reference_orientation():
    b = layer_change_board(lower="GND")
    b.via("GND", 32., 10., start=3, end=2)
    b.via("GND", 33., 10., start=1, end=2)
    b.via("Quiet", 35., 12., start=32, end=1)
    b.via("Quiet", 36., 12., start=32, end=3)
    board = b.board()
    topo, _ = _export(board)
    via = topo.block("VIA")
    # Typical serialized unit conversion noise in the via's position.
    via.origin["via"][0] += 1e-5
    attach_transitions(topo, board)
    snapshot = Topology.from_dict(topo.to_dict())
    assert snapshot.block("VIA").origin["transition_pair"] == [2, 3, 40., 25.]
    tr = from_block(snapshot.block("VIA"))
    assert (tr.ref_a, tr.ref_b) == ("GND", "GND")
    assert (tr.top_mm, tr.gap_mm, tr.bottom_mm) == pytest.approx((.1, .1, 1.2))
    assert tr.stitches == ((32., 10.),)
    assert tr.victims == (("Quiet", 35., 12.),)
    assert (tr.x_mm, tr.y_mm, tr.pad_mm, tr.drill_mm, tr.trace_mm) == (30., 10., .6, .3, .15)
    assert not tr.caps


def test_distinct_references_only_fitted_decoupling_capacitors_and_reverse_route():
    b = layer_change_board(lower="3V3", cap_at=(35., 11.))
    b.via("GND", 31., 10.)
    b.part("C11", "1uF", {"1": "GND", "2": "3V3"}, at=(37., 10.))
    b.not_fitted.append("C11")
    board = b.board()
    topo, cu = _export(board)
    via = topo.block("VIA")
    via.origin["layers"].reverse()
    attach_transitions(topo, board, cu.shapes)
    tr = from_block(via)
    assert via.origin["transition_pair"] == [3, 2, 40., 25.]
    assert (tr.ref_a, tr.ref_b) == ("3V3", "GND")
    assert (tr.top_mm, tr.bottom_mm) == pytest.approx((1.2, .1))
    assert not tr.stitches and len(tr.caps) == 1
    assert tr.caps[0][2] == pytest.approx(100e-9)


def test_no_plane_or_broken_copper_keeps_existing_schematic():
    b = layer_change_board()
    b.regions.clear()
    board = b.board()
    topo, cu = _export(board)
    initial = topo.to_dict()
    for copper in (cu, object()):
        attach_transitions(topo, board, copper)
        assert topo.to_dict() == initial
        with pytest.raises(ValueError, match="No distinct pair"):
            from_block(topo.block("VIA"))


def test_bad_barrel_cannot_break_other_exports():
    board = layer_change_board().board()
    topo, copper = _export(board)
    via = topo.block("VIA")
    broken = replace(via, id="BAD", origin={**via.origin, "layers": [0]})
    topo.blocks.insert(0, broken)
    attach_transitions(topo, board, copper)
    assert "transition" not in broken.origin
    assert from_block(via).ref_a == "GND"


@pytest.mark.parametrize("name, count", [("Via_Transition", 0), ("Via_Transition_One_Return", 1)])
def test_four_layer_kicad_coupon_matches_si_lab_example(name, count):
    path = Path(__file__).resolve().parents[1] / "ExampleDesigns" / name
    pcb, circuit = path / f"{name}.kicad_pcb", path / f"{name}.whatif"
    offered = {e.path: e.label for e in example_designs()}
    expected = demo_topology(with_return=bool(count))
    assert offered[pcb] == expected.name
    assert offered[circuit] == expected.name + " (circuit)"
    assert design_of(example_setup_for(pcb)) == pcb
    assert circuit.read_text(encoding="utf-8").strip() == expected.to_json().strip()
    via = from_block(Topology.load(circuit).block("V1"))
    assert len(via.stitches) == count

    board = load_board(pcb, use_cache=False)
    assert len(board.extract.vias) == count + 1  # One signal via in both designs.
    copper = build_copper(board)
    board.attach_copper(copper.shapes)
    topo = topology_from_selection(board, None, ["VIA_TEST"])
    attach_transitions(topo, board, copper)
    row = from_block(topo.block("VIA"))
    assert row.antipad_mm == pytest.approx(1., abs=.01)
    assert row.width_mm == pytest.approx(30., rel=.002)
    assert (row.x_mm, row.y_mm) == pytest.approx((15., 7.5), rel=.002)
    assert row.gap_mm == pytest.approx(1.)
    assert row.ref_a == row.ref_b == "GND"
    assert len(row.stitches) == count
    if count:
        assert via.stitches[0] == (15., 8.7)
        # Board extraction scales the rectangle to the area of actual reference copper.
        x, y = row.stitches[0]
        assert (x - row.x_mm, y - row.y_mm) == pytest.approx((0., 1.2), abs=.002)
