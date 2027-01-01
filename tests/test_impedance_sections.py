"""The impedance of each stretch of trace: fysa.impedance_sections."""
from __future__ import annotations

from pathlib import Path

import pytest
import shapely

from fysa.board import load_board
from fysa.impedance import impedance_rows, pair_coupling, routed_pair_gap, zdiff_by_layer
from fysa.impedance_sections import SAME_Z, trace_stretches
from fysa.project_file import ProjectFile, load_beside
from fysa.targets import net_targets

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

DEMO = (Path(__file__).resolve().parents[1] / "ExampleDesigns" / "Demo_Board"
        / "Demo_Board.kicad_pcb")


@pytest.fixture(scope="module")
def link():
    """The demo board's pair: the board, its stretches and its target."""
    board = load_board(DEMO, use_cache=False)
    nets = {"LINK_P", "LINK_N"}
    pairs = pair_coupling(board, nets)
    return (board, trace_stretches(board, impedance_rows(board, nets), pairs),
            net_targets(board, load_beside(DEMO))["LINK_P"], zdiff_by_layer(pairs))


def test_a_pair_is_off_target_only_where_its_legs_spread(link):
    _board, stretches, target, mean = link
    assert mean[("LINK_P", 1)] == pytest.approx(99.4, abs=0.5)      # on target as a whole
    for net in ("LINK_P", "LINK_N"):
        mine = [s for s in stretches if s.net == net]
        off = [s for s in mine if abs(s.deviation_pct(target)) > 5.0]
        on = [s for s in mine if s not in off]
        # Within 1.5 mm of the pins at either end, nowhere along the bend.
        ends = (shapely.Point(126.0, -130.0), shapely.Point(175.0, -140.0))
        assert all(min(s.line.distance(e) for e in ends) < 1.7 for s in off)
        assert max(s.zdiff for s in off) == pytest.approx(112.7, abs=0.5)
        assert sum(s.length_mm for s in on) > 55.0
        assert 0.3 < sum(s.length_mm for s in off) < 2.0
        # Each end goes through amber on its way to red.
        assert any(5.0 < s.deviation_pct(target) <= 10.0 for s in off)


def test_the_outside_of_a_bend_keeps_the_pairs_impedance(link):
    _board, stretches, _target, _mean = link
    bend = shapely.box(125.0, -140.6, 127.6, -138.5)
    z = [s.zdiff for s in stretches if s.line.within(bend)]
    assert len(z) > 2 and 98.0 < min(z) <= max(z) < 104.0


def test_trace_inside_a_pad_is_left_out(link):
    board, stretches, _target, _mean = link
    from fysa.geometry.altium_geometry import _pad_polygon
    pads = shapely.union_all([_pad_polygon(p) for p in board.extract.pads if p.net_index >= 0
                              and board.net_name(p.net_index) in ("LINK_P", "LINK_N")])
    assert all(s.shape.intersection(pads).area < 1e-6 for s in stretches)
    routed = sum(t.length_mm for (net, _l), runs in board.traces.items()
                 if net == "LINK_P" for t in runs)
    mine = shapely.union_all([s.line for s in stretches if s.net == "LINK_P"])
    whole = sum(s.length_mm for s in stretches if s.net == "LINK_P")
    assert whole == pytest.approx(mine.length, abs=0.01)            # nothing counted twice
    assert routed - 2.5 < whole < routed


def test_a_single_trace_is_divided_by_width():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "BUF", {"1": "SIG"}, at=(0, 0))
    b.part("U2", "BUF", {"1": "SIG"}, at=(40, 0))
    b.track("SIG", (0, 0), (30, 0), width=0.2)
    b.track("SIG", (30, 0), (40, 0), width=0.1)
    board = b.board()
    found = trace_stretches(board, impedance_rows(board))
    assert [s.width_mm for s in sorted(found, key=lambda s: s.width_mm)] == [0.1, 0.2]
    narrow, wide = sorted(found, key=lambda s: s.width_mm)
    assert narrow.z0 > wide.z0 and narrow.zdiff is None
    assert narrow.line.bounds[0] == pytest.approx(30.0)
    target = net_targets(board, ProjectFile(targets={"fallback_ohm": wide.z0}))["SIG"]
    assert wide.deviation_pct(target) == pytest.approx(0.0, abs=0.1)
    assert narrow.deviation_pct(target) > 10.0


def test_a_leg_with_no_partner_beside_it_has_twice_z0():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(0, 0))
    b.track("LNK_P", (0, 5), (20, 5), width=0.15)
    b.track("LNK_N", (0, 5.3), (10, 5.3), width=0.15)
    b.track("LNK_N", (10, 5.3), (10, 25), width=0.15)
    board = b.board()
    from fysa.impedance import PairCoupling
    from fysa.sim.channel import pair_sections, pair_stretches
    found = pair_stretches(board, "LNK_P", "LNK_N")
    pair = PairCoupling("LNK_P", "LNK_N",
                        tuple((s, c) for s in found for c in pair_sections(board, [s])))
    p = [s for s in trace_stretches(board, impedance_rows(board), [pair]) if s.net == "LNK_P"]
    far = min(p, key=lambda s: s.line.distance(shapely.Point(20, 5)))
    near = min(p, key=lambda s: s.line.distance(shapely.Point(5, 5)))
    assert far.zdiff == pytest.approx(2 * far.z0, rel=SAME_Z)
    assert near.zdiff < 0.95 * far.zdiff


def test_the_gap_of_a_pair_is_the_one_over_the_most_length():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(0, 0))
    b.track("LNK_P", (0, 5), (30, 5), width=0.15)
    b.track("LNK_P", (30, 5), (35, 5), width=0.1)           # a neck, on its own
    b.track("LNK_N", (0, 5.3), (20, 5.3), width=0.15)       # 0.15 mm edge to edge
    b.track("LNK_N", (20, 5.35), (28, 5.35), width=0.15)    # 0.2 mm
    board = b.board()
    top, bottom = (board.stackup.copper[i].layer_id for i in (0, -1))
    for net, partner in (("LNK_P", "LNK_N"), ("LNK_N", "LNK_P")):
        gap = routed_pair_gap(board, net, partner, top, 0.15)
        assert gap is not None
        assert (gap.gap_mm, gap.min_mm, gap.max_mm) == pytest.approx((0.15, 0.15, 0.2))
    assert routed_pair_gap(board, "LNK_P", "LNK_N", top, 0.1) is None
    assert routed_pair_gap(board, "LNK_P", "LNK_N", bottom, 0.15) is None
