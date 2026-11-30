"""Phase 1: coupling scan and return-path checks, on synthetic boards."""
from __future__ import annotations

import pytest

from tysa.coupling import (
    BROADSIDE,
    SAME,
    ScanSettings,
    Seg,
    _overlap,
    choose_signals,
    run_scan,
    segments_of,
)
from tysa.importers.altium.extract import RawStackupLayer
from tysa.project_file import TAG_AGGRESSOR, TAG_VICTIM, ProjectFile
from tysa.return_path import LAYER_CHANGE, SPLIT, VOID, check_segments
from tysa.scan import run_phase1
from tysa.viewer.copper import build_copper
from tysa.xnets import build_extended_nets

from .design_builder import DesignBuilder


def four_layer_stackup() -> tuple[RawStackupLayer, ...]:
    def row(lid, name, nxt, gap):
        return RawStackupLayer(layer_id=lid, name=name, copper_thickness_mm=0.035,
                               dielectric_thickness_mm=gap, next_layer_id=nxt,
                               is_plane=False, plane_net_name=None, mech_enabled=True,
                               dielectric_dk=4.2)
    return (row(1, "Top", 2, 0.1), row(2, "L2", 3, 0.1), row(3, "L3", 32, 1.2),
            row(32, "Bottom", 0, 0.0))


def tagged(aggs, vics) -> ProjectFile:
    p = ProjectFile()
    for a in aggs:
        p.set_net_tag(a, TAG_AGGRESSOR)
    for v in vics:
        p.set_net_tag(v, TAG_VICTIM)
    return p


def parallel_board(gap: float, length: float = 20.0, w: float = 0.2) -> DesignBuilder:
    b = DesignBuilder()
    b.track("SCLK", (0, 0), (length, 0), width=w)
    b.track("AIN", (0, gap + w), (length, gap + w), width=w)
    return b


# --- geometry -----------------------------------------------------------------

def test_overlap_of_parallel_and_crossing_segments():
    a = Seg("A", "A", 1, 0, 0, 10, 0, 0.2)
    v = Seg("V", "V", 1, 4, 0.5, 20, 0.5, 0.2)
    length, dist, a0, a1, _v0, _v1 = _overlap(a, v, 0.97)
    assert length == pytest.approx(6.0) and dist == pytest.approx(0.5)
    assert a0 == pytest.approx((4, 0)) and a1 == pytest.approx((10, 0))
    cross = Seg("C", "C", 1, 5, -5, 5, 5, 0.2)
    assert _overlap(a, cross, 0.97) is None
    apart = Seg("V", "V", 1, 11, 0.5, 20, 0.5, 0.2)
    assert _overlap(a, apart, 0.97) is None


# --- coupling scan --------------------------------------------------------------

def test_parallel_traces_couple():
    board = parallel_board(gap=0.2).board()
    # A fast edge (50 ps): 20 mm of line (~120 ps) saturates the NEXT.
    res = run_scan(board, tagged(["SCLK"], ["AIN"]), ScanSettings(rise_time_ns=0.05))
    (pair,) = res.pairs
    assert (pair.aggressor, pair.victim) == ("SCLK", "AIN")
    (st,) = pair.stretches
    assert st.kind == SAME and st.length_mm == pytest.approx(20.0)
    assert st.spacing_mm == pytest.approx(0.2)
    assert 0 < st.k_c < 0.5 and 0 < st.k_l < 0.5
    # Saturated: NEXT = (kL + kC) / 4.
    assert pair.next == pytest.approx((st.k_l + st.k_c) / 4)
    assert pair.fext > 0                 # microstrip: kL != kC


def test_coupling_falls_with_gap_and_vanishes_far_away():
    near = run_scan(parallel_board(gap=0.2).board(), tagged(["SCLK"], ["AIN"])).pairs[0]
    far = run_scan(parallel_board(gap=1.0).board(), tagged(["SCLK"], ["AIN"])).pairs[0]
    assert far.max_kc < near.max_kc
    assert run_scan(parallel_board(gap=60.0).board(), tagged(["SCLK"], ["AIN"])).pairs == []


def test_short_run_scales_next_with_length():
    # At 1 ns neither run saturates: NEXT and FEXT both grow with length.
    long_ = run_scan(parallel_board(gap=0.2, length=40).board(), tagged(["SCLK"], ["AIN"]))
    short = run_scan(parallel_board(gap=0.2, length=2).board(), tagged(["SCLK"], ["AIN"]))
    lp, sp = long_.pairs[0], short.pairs[0]
    assert sp.next < lp.next             # under saturation
    assert lp.fext == pytest.approx(20 * sp.fext, rel=1e-6)   # FEXT grows with length


def test_broadside_on_adjacent_layers():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.track("SCLK", (0, 0), (15, 0), layer=1)
    b.track("AIN", (0, 0.05), (15, 0.05), layer=2)
    res = run_scan(b.board(), tagged(["SCLK"], ["AIN"]))
    (pair,) = res.pairs
    assert {s.kind for s in pair.stretches} == {BROADSIDE}
    assert pair.length_broadside == pytest.approx(15.0)
    assert pair.max_kc > 0.1


def test_signal_choice_falls_back():
    b = parallel_board(gap=0.2)
    b.track("OTHER", (0, 5), (20, 5))
    board = b.board()
    x = build_extended_nets(board)
    aggs, agg_from, vics, vic_from = choose_signals(board, ProjectFile(), x)
    assert (aggs, agg_from) == (["SCLK"], "suggested")
    assert set(vics) == {"AIN", "OTHER"} and vic_from == "all other signals"
    aggs, agg_from, vics, vic_from = choose_signals(board, tagged(["OTHER"], ["AIN"]), x)
    assert (aggs, vics, agg_from, vic_from) == (["OTHER"], ["AIN"], "tags", "tags")


def test_scan_settings_round_trip():
    s = ScanSettings.from_dict({"rise_time_ns": "0.5", "bogus": 1})
    assert s.rise_time_ns == 0.5 and ScanSettings.from_dict(s.to_dict()) == s


# --- return paths ----------------------------------------------------------------

def _issues(b: DesignBuilder, nets: list[str]):
    board = b.board()
    x = build_extended_nets(board)
    return check_segments(board, build_copper(board), segments_of(board, x, nets))


def test_void_under_trace():
    b = DesignBuilder()
    b.track("SCLK", (0, 0), (20, 0))
    b.pour("GND", -1, -3, 8, 3, layer=32)        # pour stops at x = 8 ...
    b.pour("GND", 12, -3, 21, 3, layer=32)       # ... and starts again at 12
    (issue,) = _issues(b, ["SCLK"])
    assert issue.kind == VOID and issue.length_mm == pytest.approx(4.0, abs=0.05)
    assert issue.x == pytest.approx(10.0, abs=0.05)


def test_split_crossing():
    b = DesignBuilder()
    b.track("SCLK", (0, 0), (20, 0))
    b.pour("GND", -1, -3, 10, 3, layer=32)
    b.pour("+3V3", 10, -3, 21, 3, layer=32)
    (issue,) = _issues(b, ["SCLK"])
    assert issue.kind == SPLIT and issue.x == pytest.approx(10.0, abs=0.05)
    assert "GND" in issue.detail and "+3V3" in issue.detail


def test_layer_change_needs_a_stitching_via():
    def board(stitch: bool) -> DesignBuilder:
        b = DesignBuilder(stackup=four_layer_stackup())
        b.track("SCLK", (0, 0), (10, 0), layer=1)     # over L2 GND
        b.track("SCLK", (10, 0), (20, 0), layer=32)   # under L3 GND
        b.via("SCLK", 10, 0)
        b.pour("GND", -1, -5, 21, 5, layer=2)
        b.pour("GND", -1, -5, 21, 5, layer=3)
        if stitch:
            b.via("GND", 10, 1.0, start=2, end=3)
        return b
    (issue,) = _issues(board(stitch=False), ["SCLK"])
    assert issue.kind == LAYER_CHANGE and "stitching via" in issue.detail
    assert _issues(board(stitch=True), ["SCLK"]) == []


def test_layer_change_between_nets_needs_a_capacitor():
    def board(cap: tuple[float, float] | None) -> DesignBuilder:
        b = DesignBuilder(stackup=four_layer_stackup())
        b.track("SCLK", (0, 0), (10, 0), layer=1)
        b.track("SCLK", (10, 0), (20, 0), layer=32)
        b.via("SCLK", 10, 0)
        b.pour("GND", -1, -5, 21, 5, layer=2)
        b.pour("+3V3", -1, -5, 21, 5, layer=3)
        if cap is not None:
            b.part("C1", "100nF", {"1": "GND", "2": "+3V3"}, at=cap)
        return b
    (issue,) = _issues(board(cap=None), ["SCLK"])
    assert issue.kind == LAYER_CHANGE and "capacitor" in issue.detail
    assert _issues(board(cap=(11.0, 2.0)), ["SCLK"]) == []     # 2.2 mm away: fine
    (far,) = _issues(board(cap=(18.0, 4.0)), ["SCLK"])        # 8.9 mm away: too far
    assert far.kind == LAYER_CHANGE


def test_run_phase1_on_synthetic_board():
    b = parallel_board(gap=0.2)
    b.pour("GND", -1, -3, 21, 3, layer=32)
    res = run_phase1(b.board(), tagged(["SCLK"], ["AIN"]), use_cache=False)
    assert len(res.coupling.pairs) == 1
    assert res.returns == []
    assert set(res.checked) == {"SCLK", "AIN"}
