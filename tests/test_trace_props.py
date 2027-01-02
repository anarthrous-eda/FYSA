"""The properties of a clicked trace: fysa.trace_props and its panel."""
from __future__ import annotations

import math
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import shapely

from fysa.board import load_board
from fysa.project_file import load_beside
from fysa.sim.loss import Hammerstad, dc_resistance, line_loss
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance
from fysa.trace_props import (
    loss_db_per_mm,
    net_segments,
    segment,
    segment_at,
    segment_shape,
    segments_between,
    trace_props,
)
from fysa.viewer.copper import build_copper

EXAMPLES = Path(__file__).resolve().parents[1] / "ExampleDesigns"
DEMO = EXAMPLES / "Demo_Board" / "Demo_Board.kicad_pcb"
STEP = EXAMPLES / "Validation_FR4_Microstrip" / "FR4_Microstrip.kicad_pcb"


def _load(path):
    b = load_board(path, use_cache=False)
    b.attach_copper(build_copper(b).shapes)
    return b, load_beside(path)


@pytest.fixture(scope="module")
def demo():
    return _load(DEMO)


@pytest.fixture(scope="module")
def step():
    return _load(STEP)


def _middle(board, ref):
    pts = segment(board, ref).points()
    a, b = pts[(len(pts) - 1) // 2], pts[(len(pts) - 1) // 2 + 1]
    return (a.x + b.x) / 2, (a.y + b.y) / 2


def test_uniform_trace_totals(demo):
    board, project = demo
    p = trace_props(board, project, "SPI_MOSI")
    z = p.sections[0].z
    assert len(p.sections) == 1 and p.length_mm == pytest.approx(30.0)
    assert p.series_mm == pytest.approx(p.length_mm) and not p.branched
    assert p.c_pf == pytest.approx(z.c_pf_per_mm * 30.0)
    assert p.l_nh == pytest.approx(z.l_nh_per_mm * 30.0)
    # The textbook relations between them: Z0 = sqrt(L/C), T = sqrt(LC).
    assert math.sqrt(p.l_nh * 1e-9 / (p.c_pf * 1e-12)) == pytest.approx(z.z0, rel=1e-3)
    assert math.sqrt(p.l_nh * 1e-9 * p.c_pf * 1e-12) * 1e12 == pytest.approx(p.delay_ps, rel=1e-3)
    # rho * l / A, copper at 20 degrees C.
    rho = 1.724e-8
    assert p.r_ohm == pytest.approx(
        rho * 30e-3 / (z.width_mm * z.thickness_mm * 1e-6), rel=0.01)
    assert p.pair is None and p.on_path == []


def test_loss_is_the_line_loss_models(demo):
    board, project = demo
    p = trace_props(board, project, "SPI_MOSI")
    z = p.sections[0].z
    s = SimSettings.from_dict(project.sim_settings)
    from fysa.sim.netcircuit import _layer_loss_params
    t, h, df = _layer_loss_params(board.stackup, z.layer_id)
    ll = line_loss(1e9, z.l_nh_per_mm * 1e-6, z.c_pf_per_mm * 1e-9, width_m=z.width_mm * 1e-3,
                   thickness_m=t, df=df, dk=z.eps_eff, h_m=h,
                   roughness=Hammerstad(s.roughness_um * 1e-6) if s.roughness_um else None)
    want = float(ll.attenuation_db_per_m()) * 30e-3
    assert p.loss_db[1e9] == pytest.approx(want, rel=0.05)
    assert p.loss_db[5e9] > p.loss_db[1e9]


def test_loss_per_mm_adds_up_to_the_total(demo, step, pair):
    from fysa.viewer.trace_panel import as_text, pair_as_text, pair_section_group, section_group
    for (board, project), net in ((demo, "SPI_MOSI"), (demo, "STEPPED"), (step, "L90_STEP")):
        p = trace_props(board, project, net)
        assert not p.branched
        for f, total in p.loss_db.items():
            assert sum(s.loss_db_per_mm[f] * s.length_mm for s in p.sections) == pytest.approx(total)
    p = trace_props(*demo, "STEPPED")
    # A pad's own figures are there too.
    pad = p.base.pads.sections[0]
    want = loss_db_per_mm(demo[0], pad.z, SimSettings.from_dict(demo[1].sim_settings))
    assert list(pad.loss_db_per_mm.values()) == pytest.approx(want.tolist()) and want[0] > 0
    for q, l_nh, group, text in (
            (p.main, p.main.z.l_nh_per_mm, section_group(p, p.main), as_text(p)),
            (pair.main, pair.main.l_nh_per_mm, pair_section_group(pair.main), pair_as_text(pair))):
        rows = {a: b for a, b, _v in group.rows}
        value, unit = rows["Loop inductance"].split()
        assert unit == "nH/mm" and float(value) == pytest.approx(l_nh, rel=0.01)
        for ghz in (1, 5):
            value, unit = rows[f"Loss at {ghz} GHz"].split()
            assert unit == "dB/mm"
            assert float(value) == pytest.approx(q.loss_db_per_mm[ghz * 1e9], rel=0.01)
        head, first = text.split("\n")[3:5]
        assert head.endswith("\tdB/mm at 1 GHz\tdB/mm at 5 GHz")
        assert head.count("\t") == first.count("\t")
    # The pair's total is of its trace inside the pads too, so a little more.
    mm = sum(s.length_mm for s in pair.sections)
    for f, total in pair.loss_db.items():
        part = sum(s.loss_db_per_mm[f] * s.length_mm for s in pair.sections)
        assert part < total and part / mm == pytest.approx(total / pair.legs[0].length_mm, rel=0.03)


def test_width_changes_are_summed_by_section(step):
    board, project = step
    p = trace_props(board, project, "L90_STEP")
    assert [round(s.width_mm, 2) for s in p.sections] == [0.88, 2.94]
    assert [s.length_mm for s in p.sections] == pytest.approx([20.0, 50.0])
    assert p.l_nh == pytest.approx(sum(s.z.l_nh_per_mm * s.length_mm for s in p.sections))
    assert p.r_ohm == pytest.approx(sum(
        dc_resistance(s.width_mm * 1e-3, s.z.thickness_mm * 1e-3) * s.length_mm * 1e-3
        for s in p.sections))
    a, b, r = p.largest_step
    assert {round(a), round(b)} == {48, 85}
    assert r == pytest.approx(abs(b - a) / (a + b))
    assert [s.length_mm for s in p.base.path.sections] == pytest.approx([25.0, 20.0, 25.0])


def test_picked_segment_is_alone_and_on_the_path(step):
    board, project = step
    narrow = next(r for r in net_segments(board, "L90_STEP")
                  if segment(board, r).width_mm < 1)
    p = trace_props(board, project, "L90_STEP", [narrow])
    z = trace_impedance(board.stackup, narrow.layer_id, 0.88)
    assert p.length_mm == pytest.approx(20.0)
    assert p.c_pf == pytest.approx(20.0 * z.c_pf_per_mm)
    assert p.on_path == [pytest.approx((25.0, 45.0), abs=0.01)]


def test_segments_add_up_to_the_whole(demo):
    board, project = demo
    refs = net_segments(board, "SPI_CS")
    whole = trace_props(board, project, "SPI_CS")
    parts = [trace_props(board, project, "SPI_CS", [r], whole.base) for r in refs]
    for name in ("length_mm", "c_pf", "l_nh", "delay_ps", "r_ohm"):
        assert sum(getattr(q, name) for q in parts) == pytest.approx(getattr(whole, name))
    assert whole.base.vias.count == 2 and whole.base.vias.l_nh > 0


def test_a_branch_is_in_the_capacitance_only(demo):
    board, project = demo
    p = trace_props(board, project, "AMP_OUT")
    z = p.sections[0].z
    assert p.branched and p.series_mm < p.length_mm
    assert p.c_pf == pytest.approx(z.c_pf_per_mm * p.length_mm)
    assert p.l_nh == pytest.approx(z.l_nh_per_mm * p.series_mm)


def test_reference_copper_is_measured(demo):
    board, project = demo
    full = trace_props(board, project, "SPI_MOSI").refs
    assert [(r.ref, r.nets) for r in full] == [("In1.Cu", ("GND",))]
    assert full[0].share == pytest.approx(1.0)
    # The antipads of its two vias take some of this one's.
    cut = trace_props(board, project, "SPI_CS").refs
    assert all(0.8 < r.share < 0.99 for r in cut)
    for r in (*full, *cut):
        assert sum(r.net_mm) + r.bare_mm == pytest.approx(r.length_mm)
        assert r.own_mm == pytest.approx(r.bare_mm)


def test_reference_copper_tip():
    from fysa.trace_props import RefCover
    from fysa.viewer.trace_panel import reference_tip, reference_tips
    r = RefCover("L5", "L6", ("+1V8", "A<b>", "+3V3"), 0.8, 10.0, (5.0, 2.0, 1.0), 2.0, 2.0)
    tip = reference_tip(r)
    # Every net, also those the row has no room for.
    assert "+1V8: 5.00 mm" in tip and "A&lt;b&gt;: 2.00 mm" in tip and "+3V3: 1.00 mm" in tip
    assert "There is no other gap" in tip
    assert "0.50 mm is in the clearance" in reference_tip(replace(r, own_mm=0.5))
    assert "other gaps" in reference_tip(replace(r, own_mm=0.0))
    assert "No copper there" not in reference_tip(replace(r, bare_mm=0.0, own_mm=0.0))
    assert reference_tips([replace(r, share=None)]) == {}


def test_a_gap_that_is_not_the_nets_own_via(demo):
    import shapely

    from fysa.trace_props import _in_own_clearances
    board, _project = demo
    v = next(v for v in board.extract.vias if board.net_name(v.net_index) == "SPI_CS")
    x, y = v.center.x, v.center.y
    a, b = (c.layer_id for c in board.stackup.copper[:2])
    far = shapely.LineString([(x + 5, y), (x + 6, y)])
    near = shapely.LineString([(x, y), (x + 0.3, y)])
    both = shapely.union_all([near, far])
    assert _in_own_clearances(board, both, {"SPI_CS"}, a, b) == pytest.approx(0.3)
    assert _in_own_clearances(board, both, {"OTHER"}, a, b) == 0.0


def test_differential_pair(demo):
    board, project = demo
    first = trace_props(board, project, "LINK_P", pair=False)
    assert first.pair is None and first.within is None and first.base.partner == "LINK_N"
    p = trace_props(board, project, "LINK_P", base=first.base)
    assert p.pair.partner == "LINK_N" and p.within == pytest.approx(0.96, abs=0.01)
    assert p.pair.zdiff[0] <= p.pair.zdiff_mean <= p.pair.zdiff[1] < 2 * p.sections[0].z.z0
    q = trace_props(board, project, "LINK_N")
    assert p.pair.length_diff_mm == pytest.approx(-q.pair.length_diff_mm)
    assert p.pair.length_diff_mm == pytest.approx(p.length_mm - q.length_mm)


@pytest.fixture(scope="module")
def pair(demo):
    from fysa.pair_props import pair_view
    board, project = demo
    return pair_view(board, project, "LINK_P")


def test_a_pairs_figures_are_differential(demo, pair):
    board, project = demo
    legs = [trace_props(board, project, n, pair=False) for n in ("LINK_P", "LINK_N")]
    assert pair.nets == ("LINK_P", "LINK_N") and pair.target.diff and pair.target.z_ohm == 100.0
    s = pair.main
    assert s.parallel and s.gap_mm == pytest.approx((0.17, 0.17)) and s.share > 0.9
    for q in pair.sections:
        # sqrt(L / C) is Zdiff and sqrt(L C) the delay, between the legs too.
        assert math.sqrt(q.l_nh_per_mm / q.c_pf_per_mm * 1e3) == pytest.approx(q.zdiff, rel=0.01)
        assert math.sqrt(q.l_nh_per_mm * q.c_pf_per_mm * 1e3) == pytest.approx(
            q.delay_ps_per_mm, rel=0.01)
        assert q.zdiff < 2 * q.alone.z0
    assert sum(q.share for q in pair.sections) == pytest.approx(1.0)
    # Coupling takes from the loop's inductance and adds to the capacitance.
    assert 0.8 < pair.l_nh / sum(p.l_nh for p in legs) < 0.9
    assert 1.05 < pair.c_pf / (sum(p.c_pf for p in legs) / 4) < 1.15
    assert pair.r_ohm == pytest.approx(sum(p.r_ohm for p in legs), rel=1e-3)
    assert pair.delay_ps == pytest.approx(sum(p.delay_ps for p in legs) / 2, rel=0.07)
    assert 0.8 < pair.loss_db[5e9] / legs[0].loss_db[5e9] < 1.2
    # Skew as the single view gives it.
    one = trace_props(board, project, "LINK_P").pair
    assert pair.length_diff_mm == pytest.approx(one.length_diff_mm)
    assert pair.delay_diff_ps == pytest.approx(one.delay_diff_ps)
    assert pair.coupled_mm == pytest.approx(one.coupled_mm)


def test_a_pair_agrees_with_the_boards_impedance_colours(demo, pair):
    from fysa.impedance import impedance_rows, pair_coupling
    from fysa.impedance_sections import trace_stretches
    board, _project = demo
    nets = {"LINK_P", "LINK_N"}
    drawn = trace_stretches(board, impedance_rows(board, nets), pair_coupling(board, nets))
    z = [s.zdiff for s in drawn]
    assert pair.z_range == pytest.approx((min(z), max(z))) and max(z) == pytest.approx(112.7, abs=0.5)
    lo, hi = pair.target.window
    total = sum(s.length_mm for s in drawn)
    red = sum(s.length_mm for s in drawn if not lo <= s.zdiff <= hi)
    assert pair.within == pytest.approx(1 - red / total, abs=1e-4)
    assert pair.off_mm == pytest.approx(red / 2, abs=1e-3) and pair.status == "PASS"
    assert pair.worst_pct == pytest.approx(12.7, abs=0.5)
    # The graph covers the path from end to end, once, with its pads.
    p = pair.profile
    assert p[0][0] == 0.0 and p[-1][1] == pytest.approx(pair.legs[0].path.length_mm)
    assert all(a[1] == pytest.approx(b[0], abs=1e-3) for a, b in zip(p, p[1:], strict=False))
    assert p[0][2] == pytest.approx(2 * pair.legs[0].pads.z[0])


def test_a_pairs_graph_slopes_where_the_legs_spread_and_steps_at_a_pad(pair):
    p = pair.profile
    # From the corner where they start to close in to where they run side by side.
    near = [q for q in p if 0.99 < q[0] and q[1] < 1.47]
    assert len(near) > 3 and near[0][2] > 111.0 and near[-1][3] < 100.0
    assert all(a[3] == b[2] and a[2] > a[3] for a, b in zip(near, near[1:], strict=False))
    # What the slope meets at either end differs by the two solvers' few tenths only.
    level = [q for q in p if q not in near]
    assert abs(near[0][2] - level[1][3]) < 1.5 and abs(near[-1][3] - level[2][2]) < 1.0
    # A pad is a step: level, then a jump.
    assert p[0][2] == p[0][3] and p[1][2] - p[0][3] > 35.0
    # The far end is the same slope walked the other way.
    far = [q for q in p if 57.1 < q[0] and q[1] < 57.59]
    assert [z for q in far for z in q[2:]] == pytest.approx(
        [z for q in reversed(near) for z in (q[3], q[2])], abs=0.05)


def test_a_pairs_graph_counts_each_spread_once(pair):
    from fysa.viewer.trace_panel import _pair_route
    path, window = pair.legs[0].path, pair.target.window
    route = [s for s in _pair_route(path, pair.profile, window) if s.kind != "pad"]
    assert [round(s.z, 1) for s in route if not window[0] <= s.z <= window[1]] == [112.7, 112.7]
    assert len(route) == 3 and route[0].start_mm == pytest.approx(0.7)
    assert all(a.end_mm == pytest.approx(b.start_mm) for a, b in zip(route, route[1:],
                                                                      strict=False))
    assert len([s for s in _pair_route(path, pair.profile, None) if s.kind != "pad"]) == 1


def test_a_pair_is_the_same_from_either_leg(demo, pair):
    from fysa.pair_props import pair_to_view, pair_view
    board, project = demo
    other = pair_view(board, project, "LINK_N")
    assert other.sections == pair.sections and other.nets == pair.nets
    assert (other.c_pf, other.length_diff_mm) == (pair.c_pf, pair.length_diff_mm)
    assert pair_to_view(board, "SPI_CS") is None and pair_view(board, project, "SPI_CS") is None
    assert pair_view(board, project, "LINK_P", stopped=lambda: True) is None


def _pair_board():
    """A pair that changes layer, one leg with a branch; one with a leg
    unrouted; one whose legs are on different layers."""
    from .design_builder import DesignBuilder
    from .test_coupling import four_layer_stackup
    d = DesignBuilder(stackup=four_layer_stackup())
    pins = {"1": "A_P", "2": "A_N", "3": "B_P", "4": "B_N", "5": "C_P", "6": "C_N"}
    d.part("U1", "PHY", pins, at=(0, 0))
    d.part("U2", "PHY", pins, at=(40, 0))
    ys = {"A_P": 5.0, "A_N": 5.3}
    for n, y in ys.items():
        d.track(n, (0, y), (20, y), width=0.15)
        d.track(n, (20, y), (40, y), width=0.15)
    d.track("A_P", (10, 5), (10, 1), width=0.15)
    d.track("B_P", (0, 12), (40, 12), width=0.15)
    d.track("C_P", (0, 20), (40, 20), width=0.15)
    d.track("C_N", (0, 20), (40, 20), width=0.15, layer=32)
    return d.board()


def test_pairs_with_a_branch_an_unrouted_leg_and_legs_on_two_layers():
    from fysa.pair_props import pair_to_view, pair_view
    from fysa.project_file import ProjectFile
    board = _pair_board()
    assert pair_to_view(board, "B_P") is None               # nothing to show together
    a = pair_view(board, ProjectFile(), "A_P")
    assert a.target is None and a.within is None
    assert a.main.gap_mm == pytest.approx((0.15, 0.15)) and a.main.zdiff < 2 * a.main.alone.z0
    # The branch is in the capacitance, not in what runs from end to end.
    assert a.length_diff_mm == pytest.approx(0.0, abs=0.02)
    assert a.r_ohm == pytest.approx(2 * a.legs[1].r_ohm, rel=1e-3)
    assert a.c_pf > 1.02 * a.legs[1].length_mm * a.main.c_pf_per_mm
    c = pair_view(board, ProjectFile(), "C_N")
    assert all(s.gap_mm is None and not s.parallel for s in c.sections)
    assert c.main.zdiff == pytest.approx(2 * c.main.alone.z0)
    assert any("different layers" in n for n in c.notes)


def test_segment_under_the_cursor_and_runs(demo):
    board, _project = demo
    refs = net_segments(board, "LINK_P")
    for r in refs:
        assert segment_at(board, r.layer_id, "LINK_P", *_middle(board, r)) == r
    assert segment_at(board, refs[0].layer_id, "LINK_P", -500.0, 0.0) is None
    run = segments_between(board, refs[1], refs[4])
    assert run[0] == refs[1] and run[-1] == refs[4] and set(run) == set(refs[1:5])
    # Through two vias.
    cs = net_segments(board, "SPI_CS")
    top = [r for r in cs if r.layer_id == cs[0].layer_id]
    assert len(segments_between(board, top[0], top[-1])) == len(cs)


def test_stopped_and_unrouted(demo):
    board, project = demo
    assert trace_props(board, project, "SPI_CS", stopped=lambda: True) is None
    assert trace_props(board, project, "no such net") is None


def test_the_main_section_is_the_longest_and_the_pads_are_sections_too(demo):
    board, project = demo
    p = trace_props(board, project, "STEPPED")
    assert p.main.width_mm == 0.19 and p.main.length_mm == pytest.approx(24.0)
    pads = p.base.pads.sections
    assert [(s.pad, s.width_mm) for s in pads] == [("J4.1", 0.6), ("J5.1", 0.6)]
    assert [s.length_mm for s in pads] == pytest.approx([0.7, 0.7])
    assert pads[0].z.z0 == pytest.approx(p.base.pads.z[0])
    # A pad the trace runs right through is one section.
    ain = trace_props(board, project, "AIN").base.pads.sections
    assert [s.pad for s in ain] == ["R1.2", "C1.2", "U2.1"]
    assert ain[1].length_mm == pytest.approx(0.9)


def _taper(teardrop: bool = False):
    """A 0.2 mm trace that widens to 0.6 mm in ten tracks, and a teardrop
    drawn as copper where it starts."""
    from .design_builder import DesignBuilder
    from .test_coupling import four_layer_stackup
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(32, 0))
    d.track("SIG", (0, 0), (20, 0), width=0.2)
    for i in range(10):
        d.track("SIG", (20 + 0.2 * i, 0), (20.2 + 0.2 * i, 0), width=0.22 + 0.04 * i)
    d.track("SIG", (22, 0), (32, 0), width=0.6)
    if teardrop:
        d.pour("SIG", 0, -0.3, 1.5, 0.3, 1)
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def test_a_taper_is_added_up_track_by_track_and_a_teardrop_is_not():
    from fysa.project_file import ProjectFile
    board = _taper()
    p = trace_props(board, ProjectFile(), "SIG")
    assert len(p.sections) == 12 and p.main.width_mm == 0.2
    c = [trace_impedance(board.stackup, 1, round(w, 4)).c_pf_per_mm
         for w in (0.2, *(0.22 + 0.04 * i for i in range(10)), 0.6)]
    assert p.c_pf == pytest.approx(20 * c[0] + 0.2 * sum(c[1:-1]) + 10 * c[-1])
    assert c[0] < p.c_pf / p.length_mm < c[-1]
    q = trace_props(_taper(teardrop=True), ProjectFile(), "SIG")
    assert (q.c_pf, q.l_nh, q.length_mm) == pytest.approx((p.c_pf, p.l_nh, p.length_mm))


def test_the_total_with_pads_and_vias(demo):
    from fysa.viewer.trace_panel import as_text, property_groups
    board, project = demo
    p = trace_props(board, project, "SPI_CS")
    groups = {g.title: g for g in property_groups(p)}
    c = p.c_pf + p.base.pads.c_pf + p.base.vias.c_pf
    assert groups["Total with its pads and vias"].rows == [
        ("Capacitance", f"{c:.3f} pF", ""),
        ("Delay", f"{p.base.path.delay_s * 1e12:.1f} ps", "")]
    assert "2 layers" in groups["Total of the trace"].note
    # The copied text has every section.
    assert "\nPad U1.4\tF.Cu\t0.6\t0.700" in as_text(p) and "\nTrace\tB.Cu\t0.2\t12.000" in as_text(p)
    part = trace_props(board, project, "SPI_CS", net_segments(board, "SPI_CS")[:1], p.base)
    titles = [g.title for g in property_groups(part)]
    assert "Total of 1 segment" in titles and not any("pads" in t.lower() for t in titles)


# --- the panel --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def loaded(tmp_path_factory, qapp):
    from fysa.viewer.window import FysaWindow
    folder = tmp_path_factory.mktemp("demo") / "d"
    shutil.copytree(DEMO.parent, folder)
    w = FysaWindow()
    w.resize(1400, 900)
    w.show()
    w.open_design(folder / DEMO.name)
    assert w.wait_loaded(300000)
    for _ in range(10):
        qapp.processEvents()
    yield w
    w.close()


@pytest.fixture
def window(loaded):
    loaded.tabs.setCurrentWidget(loaded.board_page)
    loaded.clear_selection()
    yield loaded
    assert loaded.trace_panel.wait()


def _click(w, ref, shift=False, ctrl=False):
    w.canvas.click_shift, w.canvas.click_ctrl = shift, ctrl
    try:
        w._on_canvas_click(*_middle(w.board, ref))
    finally:
        w.canvas.click_shift = w.canvas.click_ctrl = False


def test_click_opens_the_panel_and_keeps_the_board_still(window):
    w, c = window, window.canvas
    w._set_trace_panel(False)
    ref = net_segments(w.board, "SPI_MOSI")[0]
    before = c.world_to_screen(*_middle(w.board, ref))
    width = c.width()
    _click(w, ref)
    assert w.trace_panel.isVisible() and c.width() < width
    assert c.world_to_screen(*_middle(w.board, ref)) == pytest.approx(before, abs=0.01)
    assert w.trace_panel.wait()
    assert w.selected == "SPI_MOSI" and w.trace_panel.net == "SPI_MOSI"
    text = w.trace_panel.body.text()
    assert "3.549 pF" in text and "8.907 nH" in text
    assert "Loop&nbsp;inductance" in text
    # One width, and a pad at each end.
    assert not w.trace_panel.plot.isHidden() and "Largest" not in w.trace_panel.imp_body.text()
    assert "In&nbsp;its&nbsp;pads" in w.trace_panel.imp_body.text()
    assert "Pads, not in the total above" in text
    # Each reference copper figure has a symbol with its tip.
    from PySide6.QtWidgets import QToolTip
    assert "href='tip:0'" in text and "! " not in text
    w.trace_panel._on_mark("tip:0")
    assert "GND: " in QToolTip.text()
    w.trace_panel._on_mark("")
    w.trace_panel._on_copy()
    from PySide6.QtWidgets import QApplication
    assert "Capacitance\t3.549 pF" in QApplication.clipboard().text()


def test_shift_click_picks_segments(window):
    w, panel = window, window.trace_panel
    refs = net_segments(w.board, "LINK_P")
    _click(w, refs[1], shift=True)
    assert w.selected == "LINK_P" and panel.segments == [refs[1]]
    assert set(w.canvas.segment_tris) == {refs[1].layer_id}
    _click(w, refs[4], shift=True, ctrl=True)
    assert set(panel.segments) == set(refs[1:5])
    _click(w, refs[2], shift=True)
    assert refs[2] not in panel.segments and len(panel.segments) == 3
    w._on_escape()                                # the segments first
    assert panel.segments == [] and not w.canvas.segment_tris and w.selected == "LINK_P"
    w._on_escape()
    assert w.selected is None and panel.net is None


def _drag(widget, x, dx):
    """Press at *x* on *widget*, move by *dx* in steps, release."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    start = widget.mapToGlobal(QPoint(x, 300))

    def send(kind, at, button, buttons):
        QApplication.sendEvent(widget, QMouseEvent(
            kind, QPointF(widget.mapFromGlobal(at)), QPointF(at), button, buttons,
            Qt.KeyboardModifier.NoModifier))
        for _ in range(3):
            QApplication.processEvents()

    send(QEvent.Type.MouseButtonPress, start, left, left)
    for i in range(1, 6):
        send(QEvent.Type.MouseMove, start + QPoint(dx * i // 5, 0), none, left)
    send(QEvent.Type.MouseButtonRelease, start + QPoint(dx, 0), left, none)


def test_the_panel_is_resized_by_its_edge_and_its_handle(window, qapp):
    from PySide6.QtCore import QPoint, Qt
    w, panel, handle = window, window.trace_panel, window._trace_toggle_btn
    size = w.size()

    def settle():
        for _ in range(10):
            qapp.processEvents()

    w.resize(w.minimumSizeHint().width() + 500, 900)
    w._set_trace_panel(True)
    w._on_trace_panel_resized(w._TRACE_DEFAULT_W)
    settle()
    try:
        grip = panel.childAt(QPoint(3, 300))
        assert grip is not None and grip.cursor().shape() == Qt.CursorShape.SizeHorCursor
        for grab, x in ((panel, 2), (handle, 7)):
            before, board = panel.width(), w.canvas.width()
            _drag(grab, x, -60)
            assert (panel.width(), w.canvas.width()) == (before + 60, board - 60)
        assert panel.isVisible()                          # a drag does not fold it

        _drag(panel, 2, -5000)                            # until the board is at its smallest
        widest = panel.width()
        assert w.canvas.width() == w.canvas.minimumWidth() and widest > 700
        w.resize(w.width() - 200, 900)                    # it does not hold the window open
        settle()
        assert panel.width() == widest - 200
        w.resize(w.width() + 200, 900)
        settle()
        assert panel.width() == widest
        w._toggle_trace_panel()
        w._toggle_trace_panel()
        settle()
        assert panel.width() == widest

        _drag(handle, 7, 5000)
        assert panel.width() == w._TRACE_MIN_W
    finally:
        w._on_trace_panel_resized(w._TRACE_DEFAULT_W)
        w.resize(size)
        settle()


def test_ctrl_click_still_selects_several_signals(window):
    w = window
    _click(w, net_segments(w.board, "SPI_MOSI")[0])
    _click(w, net_segments(w.board, "SPI_MISO")[0], ctrl=True)
    assert set(w.selected_many) == {"SPI_MOSI", "SPI_MISO"}
    assert w.trace_panel.net is None and "2 signals" in w.trace_panel.sub.text()


def _ends(board, net):
    pts = [p for r in net_segments(board, net) for p in segment(board, r).points()]
    return min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts)


def test_a_dragged_box_selects_traces_and_lists_them(window, qapp):
    """Through the mouse: what the box takes, each way, and the panel's list
    with its SI Lab button."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    w, c, panel = window, window.canvas, window.trace_panel
    c.fit()
    nets = ("SPI_MOSI", "SPI_MISO")
    b = np.array([_ends(w.board, n) for n in nets])
    x0, y0, x1, y1 = *b[:, :2].min(axis=0), *b[:, 2:].max(axis=0)

    def drag(ax, ay, bx, by, mods=Qt.KeyboardModifier.NoModifier):
        # Panel in or out moves the board, so find the points afresh.
        a, z = (QPointF(*c.world_to_screen(x, y)).toPoint() for x, y in ((ax, ay), (bx, by)))
        QTest.mousePress(c, Qt.MouseButton.LeftButton, mods, a)
        for p in ((a + z) / 2, z):
            QTest.mouseMove(c, p)
        assert c.box_dragging
        QTest.mouseRelease(c, Qt.MouseButton.LeftButton, mods, z)
        qapp.processEvents()

    mid = (x0 + x1) / 2
    drag(mid + 3, y1 + 0.4, mid - 3, y0 - 0.4)                 # right to left: touched
    assert set(nets) <= set(w.selection_names())
    assert panel.isVisible() and "Multiple traces selected" in panel.title.text()
    assert all(n in panel.signals_body.text() for n in w.selection_names())
    assert not panel.whatif_btn.isHidden() and not panel.signals_body.isHidden()

    drag(mid - 3, y1 + 0.4, mid + 3, y0 - 0.4)                 # left to right: none is inside
    assert w.selection_names() == [] and panel.whatif_btn.isHidden()
    drag(x0 - 1, y1 + 0.4, x1 + 1, y0 - 0.4)
    assert set(nets) <= set(w.selection_names())

    w.select("SPI_CS")                                         # Ctrl takes out what was in
    drag(mid + 3, y1 + 0.4, mid - 3, y0 - 0.4, Qt.KeyboardModifier.ShiftModifier)
    assert {"SPI_CS", *nets} <= set(w.selection_names())
    drag(mid + 3, y1 + 0.4, mid - 3, y0 - 0.4, Qt.KeyboardModifier.ControlModifier)
    assert not set(nets) & set(w.selection_names())
    w.select("SPI_MOSI")
    assert panel.signals_body.isHidden() and "SPI_MOSI" in panel.title.text()


def test_a_box_takes_only_traces(demo):
    """Not vias, pads, planes or pours, and not power or ground."""
    from fysa.viewer.model import signals_in_box
    from fysa.xnets import build_extended_nets
    board, _project = demo
    xnets = build_extended_nets(board)
    layers = [c.layer_id for c in board.stackup.copper]
    every = signals_in_box(board, xnets, layers, (-1e4, -1e4, 1e4, 1e4), True)
    assert every == signals_in_box(board, xnets, layers, (-1e4, -1e4, 1e4, 1e4), False)
    routed = {n for n, _lid in board.traces if board.net_role(n) == "signal"}
    assert every and {n for x in xnets.xnets if x.name in every for n in x.nets} >= routed
    assert all(any(n in routed for n in x.nets) for x in xnets.xnets if x.name in every)
    # A tiny box on a signal's own pads or vias, beside its traces.
    tried = 0
    for (lid, net), copper in board.copper_shapes.items():
        if net not in routed:
            continue
        rest = copper.difference(shapely.union_all([
            segment_shape(segment(board, r)).buffer(0.05) for n in routed
            for r in net_segments(board, n)]))
        if rest.area > 0.01:
            at = max(shapely.get_parts(rest), key=lambda g: g.area).representative_point()
            box = (at.x - .001, at.y - .001, at.x + .001, at.y + .001)
            assert signals_in_box(board, xnets, layers, box, True) == [], (lid, net)
            tried += 1
    assert tried


def test_a_supply_is_shown_by_segment(window):
    w = window
    net = next(n for n in w.board.nets
               if w.board.net_role(n) != "signal" and net_segments(w.board, n))
    ref = net_segments(w.board, net)[0]
    x, y = _middle(w.board, ref)
    if w.copper.net_at(w._pick_layers()[0], x, y) != net:
        pytest.skip("hidden under another layer")
    _click(w, ref)
    assert len(w.trace_panel.segments) == 1 and w.trace_panel.net == net


def test_profile_shows_with_a_layer_change_and_links_to_impedance(window):
    w, panel = window, window.trace_panel
    _click(w, net_segments(w.board, "SPI_CS")[0])
    assert panel.wait()
    assert not panel.plot.isHidden()
    panel._on_probe(5.0)
    assert w.canvas.probe_point is not None
    panel._on_probe_left()
    assert w.canvas.probe_point is None
    panel._on_open_impedance()
    assert w.tabs.currentWidget() is w.imp_tab
    assert w.imp_tab.wait_path() and w.imp_tab.profile.nets == ("SPI_CS",)


def test_impedance_button_picks_the_net_in_the_table(window):
    w, panel, tab = window, window.trace_panel, window.imp_tab

    def picked():
        return {tab.table.item(i.row(), 0).text()
                for i in tab.table.selectionModel().selectedRows()}

    _click(w, net_segments(w.board, "AIN")[0])
    assert panel.wait() and w.selected == "AIN"
    tab.filter_edit.setText("SPI")                # hides the row asked for
    panel._on_open_impedance()
    assert tab.wait() and tab.wait_path()
    assert picked() == {"AIN"} and tab.filter_edit.text() == ""
    # AIN ends at a series resistor: the path is the panel's own.
    p, q = tab.profile, panel.props.base.path
    assert (p.tx, p.rx) == (q.tx, q.rx) == ("R1.2", "U2.1")
    assert p.length_mm == pytest.approx(q.length_mm) and p.length_mm > 30
    assert any(n.startswith("C1 joins the net to GND") for n in p.notes)

    # With the table there already, and a net that has several rows.
    w.tabs.setCurrentWidget(w.board_page)
    _click(w, net_segments(w.board, "STEPPED")[0])
    assert panel.wait()
    panel._on_open_impedance()
    assert picked() == {"STEPPED"} and tab.wait_path()
    assert len(tab.table.selectionModel().selectedRows()) == 3
    assert w.selected == "STEPPED"


def test_stepped_trace_shows_its_widths(window):
    w, panel, tab = window, window.trace_panel, window.imp_tab
    _click(w, net_segments(w.board, "STEPPED")[0])
    assert panel.wait() and not panel.plot.isHidden()
    p = panel.props
    kinds = [s.kind for s in p.base.path.sections]
    assert kinds == ["pad", *["trace"] * 4, "pad"]
    assert [s.z for s in p.base.path.sections[1:-1]] == pytest.approx([51.4, 73.4, 62.2, 51.4], abs=0.5)
    assert len({s.layer_id for s in p.base.path.sections}) == 1 and p.base.vias is None
    panel._on_open_impedance()
    assert tab.wait() and tab.wait_path()
    q = tab.profile
    assert (q.tx, q.rx) == ("J4.1", "J5.1")
    # The TDR settles on each level, a little high from series loss.
    for s in q.sections[1:-1]:
        at = float(q.tdr_z[np.searchsorted(q.tdr_d, (s.start_mm + s.end_mm) / 2)])
        assert at == pytest.approx(s.z, rel=0.05)


def test_a_trace_that_is_the_same_all_the_way_has_its_graph(window):
    w, panel = window, window.trace_panel
    board, project = _load(STEP)
    panel._draw_profile(trace_props(board, project, "L50_0MM"))
    assert not panel.plot.isHidden()
    line = panel.plot.traces[0]
    assert (line.x[0], line.ends[-1]) == pytest.approx((0.0, 50.0))
    assert np.ptp(line.y) == 0.0 and line.y[0] == pytest.approx(47.6, abs=0.1)
    panel._draw_profile(None)
    assert panel.plot.isHidden()
    # So has a pair whose legs keep their distance.
    _click(w, net_segments(w.board, "LINK_P")[0])
    panel.pair_btn.click()
    assert panel.wait() and panel.pair is not None
    a, b, *_rest = panel.pair.profile[0]
    panel._draw_pair_profile(replace(panel.pair, profile=[(a, b, *_rest)]))
    assert not panel.plot.isHidden() and len(panel.plot.traces[0].x) == 1
    panel.pair_btn.click()


def test_the_per_unit_length_figures_say_what_they_are_of(window):
    w, panel = window, window.trace_panel
    box = panel.section_box
    _click(w, net_segments(w.board, "STEPPED")[0])
    assert panel.wait() and not box.isHidden() and box.currentIndex() == 0
    assert [box.itemText(i) for i in range(box.count())] == [
        "0.19 mm on F.Cu, 50 % of the trace", "0.08 mm on F.Cu, 25 % of the trace",
        "0.125 mm on F.Cu, 25 % of the trace", "Pad J4.1: 0.6 mm on F.Cu",
        "Pad J5.1: 0.6 mm on F.Cu"]
    assert "51.4 Ω" in panel.section_body.text()
    total = panel.body.text()
    box.setCurrentIndex(1)
    box.activated.emit(1)
    assert "73.4 Ω" in panel.section_body.text() and panel.body.text() == total
    panel.refresh()                               # the choice is kept on the same net
    assert panel.wait() and box.currentIndex() == 1
    box.setCurrentIndex(3)
    box.activated.emit(3)
    assert "inside the pad" in panel.section_body.text()
    # One segment: one section, so nothing to pick. The title says which.
    _click(w, net_segments(w.board, "STEPPED")[0], shift=True)
    assert panel.wait() and box.isHidden() and "0.19 mm on F.Cu" in panel.section_title.text()
    _click(w, net_segments(w.board, "SPI_MOSI")[0])
    assert panel.wait() and box.currentIndex() == 0


def _pick(panel, index):
    panel.section_box.setCurrentIndex(index)
    panel.section_box.activated.emit(index)


def test_the_graph_marks_the_section_picked(window):
    w, panel = window, window.trace_panel
    plot = panel.plot
    _click(w, net_segments(w.board, "STEPPED")[0])
    assert panel.wait()
    path = panel.props.base.path.sections
    at = [(s.start_mm, s.end_mm) for s in path]
    # The widest trace is at both ends of the path, clear of the pads.
    assert np.array(plot.highlight) == pytest.approx(np.array([at[1], at[4]]))
    plot.axes().set_xlim(5.0, 20.0)
    for index, want in ((1, at[2]), (2, at[3]), (3, at[0]), (4, at[5])):
        _pick(panel, index)
        assert plot.highlight == [pytest.approx(want)]
        assert len(plot._highlight_patches) == 1 and plot._highlight_patches[0] in plot.axes().patches
    assert plot.axes().get_xlim() == (5.0, 20.0)        # the zoom stays
    panel.refresh()
    assert panel.wait() and plot.highlight == [pytest.approx(at[5])]
    # One section, so nothing to tell apart.
    _click(w, net_segments(w.board, "STEPPED")[0], shift=True)
    assert panel.wait() and plot.highlight == [] and not plot._highlight_patches


def test_a_section_of_the_picked_segments_is_marked_where_they_are(demo):
    from fysa.viewer.trace_panel import section_spans
    board, project = demo
    net = "STEPPED"
    wide = max(net_segments(board, net), key=lambda r: segment(board, r).width_mm)
    p = trace_props(board, project, net, [wide])
    (a, b), = section_spans(p, p.sections[0])
    (c, d), = p.on_path
    assert c - 1e-6 <= a < b <= d + 1e-6


def test_a_section_on_a_branch_is_not_marked(demo):
    from fysa.viewer.trace_panel import section_spans
    board, project = demo
    p = trace_props(board, project, "SPI_MOSI")
    s = p.sections[0]
    assert section_spans(p, s)
    assert section_spans(p, replace(s, width_mm=s.width_mm * 2)) == []


def test_the_graph_marks_the_section_of_a_pair(window):
    w, panel = window, window.trace_panel
    _click(w, net_segments(w.board, "LINK_P")[1])
    panel.pair_btn.click()
    assert panel.wait() and panel.pair is not None
    marked = []
    for i, s in enumerate(panel.pair.sections):
        _pick(panel, i)
        marked += panel.plot.highlight
        # As long as the legs' mean, and at the Zdiff its figures give.
        assert sum(b - a for a, b in panel.plot.highlight) == pytest.approx(s.length_mm, abs=0.6)
        line = panel.plot.traces[0]
        if s.parallel:
            for a, b in panel.plot.highlight:
                assert line.sample((a + b) / 2) == pytest.approx(s.zdiff, abs=0.5)
    # Together all of the trace outside the pads, none of it twice.
    marked.sort()
    assert all(b <= c + 1e-6 for (_a, b), (c, _d) in zip(marked, marked[1:], strict=False))
    outside = sum(s.length_mm for s in panel.pair.legs[0].path.sections if s.kind == "trace")
    assert sum(b - a for a, b in marked) == pytest.approx(outside, abs=0.05)
    panel.pair_btn.click()


def test_a_pair_is_shown_together_and_back(window):
    from PySide6.QtWidgets import QApplication
    w, panel = window, window.trace_panel
    btn = panel.pair_btn
    p, n = (net_segments(w.board, x) for x in ("LINK_P", "LINK_N"))
    _click(w, net_segments(w.board, "SPI_MOSI")[0])
    assert btn.isHidden()                                   # not in a pair
    _click(w, p[1])
    assert not btn.isHidden() and btn.text() == "View differential pair"
    assert panel.wait() and w.canvas.selected_nets == {"LINK_P"}
    btn.click()
    assert btn.text() == "View single" and panel.wait()
    assert "LINK_P / LINK_N" in panel.title.text()
    assert w.canvas.selected_nets == {"LINK_P", "LINK_N"} and w.selected == "LINK_P"
    text = panel.imp_body.text()
    assert "98.9 Ω" in text and "98.9 to 112.7 Ω" in text and "+12.7 %" in text
    assert "100 Ω diff ± 10 %" in text and "98 % of its length" in text
    assert "Length&nbsp;skew" in panel.body.text() and "+0.546 mm" in panel.body.text()
    box = panel.section_box
    assert [box.itemText(i) for i in range(box.count())] == [
        "0.15 mm on F.Cu, gap 0.17 mm, 94 % of the pair",
        "0.15 mm on F.Cu, gap 0.19 mm, 2 % of the pair",
        "0.15 mm on F.Cu, legs not parallel, gap 0.171 to 0.515 mm, 2 % of the pair",
        "0.15 mm on F.Cu, gap 0.65 mm, 1 % of the pair"]
    box.setCurrentIndex(3)
    box.activated.emit(3)
    assert "112.7 Ω" in panel.section_body.text() and box.currentIndex() == 3
    # The graph is of Zdiff against the pair's own target.
    assert not panel.plot.isHidden() and panel.plot.traces[0].name == "Zdiff"
    assert panel.plot.band[:2] == pytest.approx((90.0, 110.0))
    outside = panel.plot._outside()
    assert outside and all(s.z > 110.0 for s in outside)
    panel._on_probe(5.0)
    assert w.canvas.probe_point is not None
    panel._on_copy()
    assert "Zdiff, all of it\t98.9 to 112.7 Ω" in QApplication.clipboard().text()
    # The other leg is the same pair; the figures are there at once.
    _click(w, n[1])
    assert w.selected == "LINK_N" and panel.showing_pair and not panel.runner.busy
    assert w.canvas.selected_nets == {"LINK_P", "LINK_N"} and box.currentIndex() == 3
    btn.click()
    assert btn.text() == "View differential pair" and w.canvas.selected_nets == {"LINK_N"}
    assert panel.wait() and "<b>LINK_N</b>" in panel.title.text()
    assert "57.5 Ω" in panel.imp_body.text() and panel.plot.traces[0].name == "Z₀"


def test_the_pair_view_is_kept_for_the_next_pair_but_not_for_segments(window):
    w, panel = window, window.trace_panel
    p = net_segments(w.board, "LINK_P")
    _click(w, p[1])
    panel.pair_btn.click()
    assert panel.wait() and panel.showing_pair
    _click(w, net_segments(w.board, "SPI_MOSI")[0])
    assert panel.pair_btn.isHidden() and w.canvas.selected_nets == {"SPI_MOSI"}
    assert panel.wait() and "3.549 pF" in panel.body.text()
    _click(w, p[1])
    assert panel.showing_pair and panel.wait() and panel.pair is not None
    # A segment picked is shown alone; the button goes back to the pair.
    _click(w, p[1], shift=True)
    assert not panel.showing_pair and w.canvas.selected_nets == {"LINK_P"}
    assert panel.pair_btn.text() == "View differential pair" and panel.wait()
    assert "Total of 1 segment" in panel.body.text()
    panel.pair_btn.click()
    assert panel.showing_pair and panel.segments == [] and not w.canvas.segment_tris
    panel.refresh()                                         # the setup changed
    assert panel.pair is None and panel.wait() and panel.pair is not None
    # Turned back while still being worked out.
    panel.refresh()
    panel.pair_btn.click()
    assert panel.wait() and not panel.showing_pair
    assert panel.props.net == "LINK_P" and panel.props.pair is not None
    w.clear_selection()
    assert panel.pair_btn.isHidden() and not w.canvas.selected_nets


def test_folded_by_hand_it_stays_folded(window):
    w = window
    w._set_trace_panel(True)
    w._toggle_trace_panel()
    try:
        _click(w, net_segments(w.board, "SPI_MOSI")[0])
        assert not w.trace_panel.isVisible() and not w.trace_panel.runner.busy
    finally:
        w._toggle_trace_panel()
    assert w.trace_panel.wait() and w.trace_panel.props.net == "SPI_MOSI"


def test_a_stackup_change_is_followed(window):
    w, panel = window, window.trace_panel
    _click(w, net_segments(w.board, "SPI_MOSI")[0])
    assert panel.wait()
    before = panel.props.z_range[0]
    ply = next(p for p in w.board.stackup.plies if p.kind != "copper" and p.thickness_mm > 0.05)
    w._apply_stackup({ply.name: {"thickness_mm": ply.thickness_mm * 2}})
    from PySide6.QtWidgets import QApplication
    for _ in range(5):
        QApplication.processEvents()
    assert panel.wait()
    after = panel.props.z_range[0]
    w._apply_stackup({})
    assert after > before + 5


def test_names_from_the_design_are_not_markup(window):
    panel = window.trace_panel
    panel.show_net(None, note="<b>x</b> is a net")
    assert "&lt;b&gt;" in panel.sub.text()


# --- several solves at once, and their progress ----------------------------------------------

def test_solves_run_together_give_the_same_figures(demo, monkeypatch):
    from fysa.pair_props import pair_view
    from fysa.solver2d import batch, board_xsec, coupling_xsec
    board, project = demo
    said = {}
    for workers in (1, 4):
        monkeypatch.setattr(batch, "WORKERS", workers)
        board_xsec._cached.cache_clear()
        coupling_xsec._solved.clear()
        steps = []
        said[workers] = repr(pair_view(board, project, "LINK_P", progress=steps.append))
        assert [s.step for s in steps] == sorted(s.step for s in steps)
        assert {s.step for s in steps} == {1, 2, 3} and steps[-1].share == 1.0
        assert max(s.total for s in steps if s.step == 2) == len(coupling_xsec.GAP_FACTORS)
    assert said[1] == said[4]


def test_a_batch_keeps_its_order_stops_and_raises(monkeypatch):
    from fysa.solver2d import batch
    for workers in (1, 3):
        monkeypatch.setattr(batch, "WORKERS", workers)
        told = []
        assert batch.run_all([lambda i=i: i * i for i in range(6)],
                             lambda done, total, told=told: told.append((done, total))) == [
                                 0, 1, 4, 9, 16, 25]
        assert told == [(i, 6) for i in range(7)]
        assert batch.run_all([lambda: 1] * 6, stopped=lambda: True) == []
        with pytest.raises(ZeroDivisionError):
            batch.run_all([lambda: 1, lambda: 1 // 0])


def test_the_panel_shows_how_far_a_pair_has_got(window, monkeypatch):
    from fysa.solver2d import board_xsec, coupling_xsec
    from fysa.viewer import trace_panel
    w, panel = window, window.trace_panel
    board_xsec._cached.cache_clear()
    coupling_xsec._solved.clear()
    monkeypatch.setattr(panel, "_as_pair", True)
    panel._late.setInterval(0)
    seen = []

    def watch(value):
        seen.append((value, panel.busy_bar.format(), panel.busy_text.text()))
    try:
        _click(w, net_segments(w.board, "LINK_P")[1])
        assert panel.working
        panel.busy_bar.valueChanged.connect(watch)
        panel._show_busy()
        assert not panel.busy.isHidden() and panel.sub.isHidden()
        assert panel.wait()
    finally:
        panel.busy_bar.valueChanged.disconnect(watch)
        panel._late.setInterval(trace_panel.PROGRESS_AFTER_MS)
    assert seen.pop()[0] == 0                    # ready for the next
    values = [v for v, _f, _t in seen]
    assert values == sorted(values) and values[-1] == 1000
    assert any(f == "Solving 3 / 7" and "Step 2 of 3" in t for _v, f, t in seen)
    # Gone with the answer, and not back for figures already worked out.
    assert panel.pair is not None and panel.busy.isHidden() and not panel.sub.isHidden()
    panel._on_pair_btn()
    assert panel.wait() and panel.busy.isHidden() and panel.props.pair is not None
