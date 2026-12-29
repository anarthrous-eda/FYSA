"""Targets from net classes, interface profiles and verdicts, accuracy,
the impedance checks, the path profile and TDR, the measured via antipad and
the Checklist, on synthetic boards."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fysa import profiles as prof
from fysa import readiness as rd
from fysa.accuracy import ESTIMATE, FIELD_SOLVER, impedance_accuracy
from fysa.impedance import FAIL, PASS, UNCHECKED, evaluate, impedance_rows, net_checks, pair_zdiff
from fysa.importers.netclasses import DesignClasses, pairs_by_name
from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM, PinRole, ProjectFile
from fysa.sim.channel import run_channels, simulate_channel
from fysa.sim.netgraph import (
    ANTIPAD_ASSUMED,
    ANTIPAD_MEASURED,
    ANTIPAD_RETURN_VIA,
    ViaOptions,
    build_graph,
)
from fysa.sim.settings import SimSettings
from fysa.sim.tdr import net_path_profile
from fysa.solver2d import closed_form as cf
from fysa.solver2d.board_xsec import trace_impedance
from fysa.targets import (
    SRC_NAME,
    SRC_PROFILE,
    SRC_PROJECT,
    class_targets,
    net_targets,
    parse_class_name,
    set_class_target,
)
from fysa.viewer.copper import build_copper

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup
from .test_sim_channel import pair_board


def with_classes(monkeypatch, board, classes: dict[str, tuple[str, ...]]) -> None:
    """Give *board* net classes (a synthetic board has no file to read
    them from)."""
    dc = DesignClasses(classes, tuple(pairs_by_name(board.nets)))
    monkeypatch.setattr("fysa.importers.netclasses.design_classes", lambda _b: dc)


# --- class names and profiles -----------------------------------------------------

@pytest.mark.parametrize("name, want", [
    ("50Z", (50.0, None)), ("90Z_Diff", (90.0, True)), ("Z50", (50.0, None)),
    ("DIFF100", (100.0, True)), ("100_OHM_DIFF", (100.0, True)), ("HS_50_OHM", (50.0, None)),
    ("ZDIFF_85", (85.0, True)), ("USB3_SS", None), ("DDR4_1600", None), ("50MHZ", None),
    ("P3V3", None), ("100BASE", None), ("CLK_25", None), ("999Z", None)])
def test_impedance_in_a_class_name(name, want):
    assert parse_class_name(name) == want


@pytest.mark.parametrize("name, want", [
    ("USB3_SS", "usb3_gen1"), ("USB", "usb2"), ("PCIE_GEN3", "pcie3"), ("PCIe", "pcie1"),
    ("LVDS_ADC", "lvds"), ("MIPI_CSI", "mipi_dphy"), ("BUSBAR", None), ("SS", None),
    ("ADDRESS", None)])
def test_profile_from_a_class_name(name, want):
    p = prof.profile_for_name(name)
    assert (p.id if p else None) == want


def test_every_profile_is_marked_a_guide():
    doc = json.loads(prof._BUILTIN.read_text(encoding="utf-8"))
    assert "GUIDE" in doc["about"] and "not" in doc["about"]
    for p in prof.all_profiles().values():
        assert 20 <= p.z_ohm <= 150 and 0 < p.tol_pct <= 20
        assert p.basis, p.id                 # each says what it was checked against
        if p.has_channel:
            assert p.tx_rise_s and p.tx_swing_v and p.data_rate_bps > 1e6


def test_profile_values_checked_against_published_sources():
    """The figures a source confirmed (docs/validation.md has the table)."""
    g = prof.get
    assert (g("usb3_gen1").max_il_db, g("usb3_gen2").max_il_db) == (6.5, 8.5)   # USB-IF
    assert [g(f"pcie{n}").max_il_db for n in (3, 4, 5)] == [22, 28, 36]
    assert g("pcie1").z_ohm == 100 and g("pcie1").max_il_db == 13.2
    assert g("hdmi20").tx_rise_s == 42.5e-12 and g("hdmi20").tol_pct == 15
    assert g("hdmi20").max_skew_s == pytest.approx(0.15 / g("hdmi20").data_rate_bps)
    lvds = g("lvds")
    assert lvds.data_rate_bps == 655e6 and lvds.tx_rise_s == 260e-12
    assert lvds.tx_rise_s <= 0.3 / lvds.data_rate_bps            # at most 0.3 UI
    assert g("rgmii").tx_rise_s == 750e-12 and g("usb2").tx_rise_s == 500e-12
    assert g("mipi_dphy").tx_swing_v == 0.2 and g("mipi_dphy").tx_rise_s >= 100e-12


def test_class_targets_in_order_of_source(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"90Z_Diff": ("LNK_P", "LNK_N"), "LVDS_X": ("LNK_P",),
                                      "MISC": ()})
    proj = ProjectFile()
    ct = class_targets(board, proj)
    assert ct["90Z_Diff"].z_ohm == 90 and ct["90Z_Diff"].diff
    assert ct["90Z_Diff"].source == SRC_NAME
    assert ct["LVDS_X"].source == SRC_PROFILE and ct["LVDS_X"].profile == "lvds"
    assert "MISC" not in ct
    # The first class with a target wins for the net.
    assert net_targets(board, proj)["LNK_P"].z_ohm == 90
    set_class_target(proj, "90Z_Diff", z_ohm=100.0, tol_pct=5.0, profile="sgmii")
    t = class_targets(board, proj)["90Z_Diff"]
    assert (t.z_ohm, t.tol_pct, t.source, t.profile) == (100.0, 5.0, SRC_PROJECT, "sgmii")
    set_class_target(proj, "90Z_Diff", clear=True)
    assert class_targets(board, proj)["90Z_Diff"].source == SRC_NAME


def test_a_bare_number_is_differential_when_the_class_is_all_pairs(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"100Z": ("LNK_P", "LNK_N")})
    assert class_targets(board, ProjectFile())["100Z"].diff


def test_fallback_target_covers_nets_with_no_class(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {})
    proj = ProjectFile()
    assert net_targets(board, proj) == {}
    proj.targets = {"fallback_ohm": 50.0}
    t = net_targets(board, proj)["LNK_P"]
    assert t.z_ohm == 50 and not t.diff


def test_targets_and_dismissals_round_trip(tmp_path):
    proj = ProjectFile(targets={"classes": {"A": {"z_ohm": 50.0}}, "fallback_ohm": 60.0},
                       dismissed_gaps=["stackup-df"])
    proj.save(tmp_path / "x.fysa")
    back = ProjectFile.load(tmp_path / "x.fysa")
    assert back.targets == proj.targets and back.dismissed_gaps == ["stackup-df"]


# --- accuracy and the published thick-strip formulas ---------------------------------

def test_accuracy_levels():
    assert impedance_accuracy("stripline", 0.035, 0.1).pct == 0.5
    thick = impedance_accuracy("microstrip", 0.035, 0.1)
    assert thick.level == FIELD_SOLVER and thick.pct == 1.0
    assert impedance_accuracy("microstrip", 0.001, 0.2).pct == 0.5
    assumed = impedance_accuracy("microstrip", 0.035, 0.1, dk_assumed=True)
    assert assumed.level == ESTIMATE and assumed.pct > thick.pct


def test_wheeler_formulas_reduce_to_the_exact_thin_strip_results():
    for wb in (0.2, 0.5, 1.0):
        assert cf.stripline_z0_thick(wb, 1.0, 0.0, 4.0) == pytest.approx(
            cf.stripline_z0(wb, 1.0, 4.0), rel=0.003)
    for u in (0.5, 1.0, 2.0):
        assert cf.microstrip_z0_wheeler(u, 1.0, 0.0, 4.3) == pytest.approx(
            cf.microstrip_z0(u, 1.0, 4.3), rel=0.003)


def test_solver_matches_wheeler_on_thick_strips():
    from fysa.solver2d.fem import CrossSection, Slab, Strip
    from fysa.solver2d.lines import solve_lines
    w, b, t, er = 0.5, 1.0, 0.1, 4.0
    xs = CrossSection((Strip("s", -w / 2, w / 2, b / 2 - t / 2, b / 2 + t / 2),),
                      (Slab(0, b, er),), b, 8 * b + w, ground_top=True)
    assert solve_lines(xs).z0() == pytest.approx(cf.stripline_z0_thick(w, b, t, er), rel=0.005)
    w, h, t, er = 1.0, 1.0, 0.2, 4.3
    top = 60 * max(h, w / 4)
    xs = CrossSection((Strip("s", -w / 2, w / 2, h, h + t),), (Slab(0, h, er),), top, top + w)
    z = solve_lines(xs).z0()
    assert z == pytest.approx(cf.microstrip_z0_wheeler(w, h, t, er), rel=0.01)
    # Hammerstad and Jensen's thickness correction is the one further off.
    assert abs(z - cf.microstrip_z0_thick(w, h, t, er)) > abs(
        z - cf.microstrip_z0_wheeler(w, h, t, er))


def test_trace_impedance_carries_its_accuracy():
    board = pair_board().board()
    z = trace_impedance(board.stackup, 1, 0.15)
    assert z.accuracy_level == FIELD_SOLVER and z.accuracy_pct == 1.0     # thick microstrip
    assert z.thickness_mm == pytest.approx(0.035) and z.height_mm == pytest.approx(0.1)


# --- impedance against targets ---------------------------------------------------

def test_rows_judged_against_single_ended_and_differential_targets(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"95Z_DIFF": ("LNK_P", "LNK_N")})
    rows = impedance_rows(board)
    targets = net_targets(board, ProjectFile())
    zd = pair_zdiff(board, {"LNK_P", "LNK_N"})
    assert zd[("LNK_P", 1)] == pytest.approx(zd[("LNK_N", 1)])
    assert 85 < zd[("LNK_P", 1)] < 105
    checks = evaluate(rows, targets, zd)
    assert all(c.is_diff and c.coupled and c.status == PASS for c in checks)
    nets = net_checks(rows, checks)
    assert nets["LNK_P"].status == PASS and nets["LNK_P"].within == pytest.approx(1.0)
    # The same rows with no class: a single-ended fallback, then no target.
    monkeypatch.setattr("fysa.importers.netclasses.design_classes",
                        lambda _b: DesignClasses({}, ()))
    se = evaluate(rows, net_targets(board, ProjectFile(targets={"fallback_ohm": 30.0})), {})
    assert all(not c.is_diff and c.status == FAIL for c in se)
    none = evaluate(rows, net_targets(board, ProjectFile()), {})
    assert all(c.status == UNCHECKED and c.dev_pct is None for c in none)
    assert net_checks(rows, none)["LNK_P"].status == UNCHECKED


def test_a_differential_target_with_no_coupled_stretch_compares_twice_z0(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"100Z_DIFF": ("LNK_P", "LNK_N")})
    rows = impedance_rows(board)
    checks = evaluate(rows, net_targets(board, ProjectFile()), {})
    assert all(not c.coupled and c.z == pytest.approx(2 * r.z0)
               for r, c in zip(rows, checks, strict=True))


def test_a_short_neck_does_not_fail_a_net(monkeypatch):
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    b.part("U2", "IC", {"1": "SIG"}, at=(100, 0))
    b.track("SIG", (0, 0), (2, 0), width=0.6)           # 2 % of the length, far off
    b.track("SIG", (2, 0), (100, 0), width=0.15)
    board = b.board()
    with_classes(monkeypatch, board, {})
    z = trace_impedance(board.stackup, 1, 0.15).z0
    rows = impedance_rows(board)
    checks = evaluate(rows, net_targets(board, ProjectFile(targets={"fallback_ohm": z})), {})
    assert sorted(c.status for c in checks) == [FAIL, PASS]
    assert net_checks(rows, checks)["SIG"].status == PASS


# --- channels: profiles, verdicts and mode conversion ----------------------------------

def test_channel_reports_mode_conversion_and_a_verdict():
    board = pair_board().board()
    r = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"],
                         settings=SimSettings(data_rate_bps=1e9))
    assert r is not None and r.scd21.shape == r.sdd21.shape
    assert r.mode_conv_db_nyquist is not None and r.mode_conv_db_nyquist < -15
    assert r.verdict == "PASS" and not r.flagged and not r.profile
    assert {c.name for c in r.checks} >= {"Zdiff", "skew", "eye"}
    single = simulate_channel(board, ProjectFile(), ["LNK_P"],
                              settings=SimSettings(data_rate_bps=1e9))
    assert single is not None and single.mode_conv_db_nyquist is None and not single.scd21.size


def test_skew_raises_mode_conversion():
    def board(extra: float):
        b = DesignBuilder(stackup=four_layer_stackup())
        b.part("U1", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(0, 0))
        b.part("U2", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(60, 0))
        b.track("LNK_P", (0, 0), (0, 3), width=0.15)
        b.track("LNK_P", (0, 3), (60, 3), width=0.15)
        b.track("LNK_P", (60, 3), (60, 0), width=0.15)
        b.track("LNK_N", (1, 0), (1, 3.3 + extra), width=0.15)
        b.track("LNK_N", (1, 3.3 + extra), (61, 3.3 + extra), width=0.15)
        b.track("LNK_N", (61, 3.3 + extra), (61, 0), width=0.15)
        return b.board()
    s = SimSettings(data_rate_bps=5e9, tx_rise_s=40e-12)
    even = simulate_channel(board(0.0), ProjectFile(), ["LNK_P", "LNK_N"], settings=s)
    skewed = simulate_channel(board(4.0), ProjectFile(), ["LNK_P", "LNK_N"], settings=s)
    assert even is not None and skewed is not None
    assert skewed.skew_s > even.skew_s + 20e-12
    assert skewed.mode_conv_db_nyquist > even.mode_conv_db_nyquist + 6


def test_a_profile_sets_the_rate_and_judges_the_channel(monkeypatch):
    board = pair_board(length=80.0).board()
    with_classes(monkeypatch, board, {"LVDS_LINK": ("LNK_P", "LNK_N")})
    res = run_channels(board, ProjectFile(), settings=SimSettings(data_rate_bps=123e6))
    c = res.channels[0]
    lvds = prof.get("lvds")
    assert c.profile == "lvds" and c.data_rate == lvds.data_rate_bps
    assert c.swing_v == lvds.tx_swing_v and c.z_target == 100
    assert c.verdict in ("PASS", "WARN") and c.verdict_notes
    assert any("guide" in n for n in c.verdict_notes)
    # A USB 3 profile on the same 80 mm of FR-4-like line: too much loss
    # for one board's share, and the eye is not judged (the receiver equalises).
    with_classes(monkeypatch, board, {"USB3_SS": ("LNK_P", "LNK_N")})
    u = run_channels(board, ProjectFile()).channels[0]
    assert u.profile == "usb3_gen1" and u.data_rate == 5e9
    names = {k.name: k for k in u.checks}
    assert names["eye (unequalised)"].status == "INFO"
    assert "loss" in names and "return loss" in names


def test_judge_marks_margins_and_failures():
    p = prof.get("lvds")
    base = {"profile": p, "z_range": (98.0, 102.0), "z_target": 100.0, "z_tol_pct": 10.0,
            "il_db": 1.0, "rl_db": 20.0, "skew_s": 5e-12, "max_skew_s": 100e-12,
            "eye_height_v": 0.3, "eye_width_ui": 0.9, "swing_v": 0.35, "is_pair": True}
    assert prof.judge(**base).status == "PASS"
    assert prof.judge(**{**base, "il_db": p.max_il_db * 0.95}).status == "WARN"     # marginal
    assert prof.judge(**{**base, "il_db": p.max_il_db * 1.2}).status == "FAIL"
    assert prof.judge(**{**base, "z_range": (70.0, 102.0)}).status == "WARN"
    assert prof.judge(**{**base, "eye_height_v": None}).status == "FAIL"
    v = prof.judge(**{**base, "skew_s": 1e-9})
    assert v.status == "FAIL" and "skew" in v.reasons()
    # With no profile only a closed eye fails.
    plain = {**base, "profile": None}
    assert prof.judge(**{**plain, "skew_s": 1e-9}).status == "WARN"
    assert prof.judge(**{**plain, "eye_height_v": 0.01}).status == "FAIL"


# --- path profile and TDR -------------------------------------------------------------

def step_board() -> DesignBuilder:
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(80, 0))
    d.track("SIG", (0, 0), (50, 0), width=0.15)
    d.track("SIG", (50, 0), (80, 0), width=0.4)
    return d


def test_path_profile_and_tdr_of_a_width_step():
    board = step_board().board()
    p = net_path_profile(board, ProjectFile(), ["SIG"])
    assert p is not None and (p.tx, p.rx) == ("U1.1", "U2.1") and not p.is_pair
    assert [s.kind for s in p.sections] == ["pad", "trace", "trace", "pad"]
    assert [round(s.length_mm) for s in p.sections[1:3]] == [50, 30]
    z_narrow = trace_impedance(board.stackup, 1, 0.15).z0
    z_wide = trace_impedance(board.stackup, 1, 0.4).z0
    assert [s.z for s in p.sections[1:3]] == pytest.approx([z_narrow, z_wide])
    assert p.z_range == pytest.approx((z_wide, z_narrow))
    assert p.length_mm == pytest.approx(80.0)

    def tdr_at(d: float) -> float:
        return float(p.tdr_z[np.searchsorted(p.tdr_d, d)])
    # The TDR reads each section's impedance, a little high from series loss.
    assert tdr_at(25.0) == pytest.approx(z_narrow, rel=0.03)
    assert tdr_at(65.0) == pytest.approx(z_wide, rel=0.08)
    assert tdr_at(25.0) > tdr_at(65.0) + 15
    # Distance maps back onto the board.
    assert p.point_at(25.0) == pytest.approx((25.0, 0.0, 1))
    assert p.point_at(70.0) == pytest.approx((70.0, 0.0, 1))
    assert p.point_at(500.0) is None
    lo, hi = p.tdr_range
    assert lo == pytest.approx(z_wide, rel=0.08) and hi == pytest.approx(z_narrow, rel=0.03)


def test_tdr_without_losses_reads_the_field_solved_impedance():
    board = step_board().board()
    p = net_path_profile(board, ProjectFile(), ["SIG"], settings=SimSettings(losses=False))
    z = trace_impedance(board.stackup, 1, 0.15).z0
    assert float(p.tdr_z[np.searchsorted(p.tdr_d, 25.0)]) == pytest.approx(z, rel=0.005)


def test_path_of_a_net_that_ends_at_a_series_part():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "A", "2": "A"}, at=(0, 0))
    d.part("R1", "33R", {"1": "A", "2": "B"}, at=(20, 0))
    d.part("R2", "33R", {"1": "B", "2": "C"}, at=(50, 0))
    d.part("U2", "IC", {"1": "C"}, at=(80, 0))
    d.track("A", (0, 0), (20, 0), width=0.15)
    d.track("B", (21, 0), (50, 0), width=0.15)
    d.track("C", (51, 0), (80, 0), width=0.15)
    board = d.board()
    receiver = ProjectFile(pin_roles=[PinRole("U2", "1", "receiver")])

    def ends(net, project):
        p = net_path_profile(board, project, [net])
        assert p.sections and p.tdr_z.size
        return p.tx, p.rx
    # Out to the resistor, not to the driver's own second pin.
    assert ends("A", ProjectFile())[1] == "R1.1"
    assert set(ends("B", ProjectFile())) == {"R1.2", "R2.1"}      # no active part at all
    assert ends("C", ProjectFile()) == ("U2.1", "R2.2")
    assert ends("C", receiver) == ("R2.2", "U2.1")                # the signal arrives at U2


def test_path_says_when_the_trace_stops_short_of_the_receiver():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("R1", "10k", {"1": "SIG", "2": "GND"}, at=(20, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(80, 0))
    d.track("SIG", (0, 0), (20, 0), width=0.15)
    d.track("SIG", (60, 0), (80, 0), width=0.15)
    p = net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False)
    assert (p.tx, p.rx) == ("U1.1", "R1.1") and p.length_mm == pytest.approx(20.0)
    assert any("U2.1" in n for n in p.notes)


def bare_step(flip: bool = False) -> DesignBuilder:
    """The width step of :func:`step_board`, with no parts."""
    d = DesignBuilder(stackup=four_layer_stackup())
    tracks = [((0, 0), (50, 0), 0.15), ((50, 0), (80, 0), 0.4)]
    for a, b, w in ([(b, a, w) for a, b, w in reversed(tracks)] if flip else tracks):
        d.track("SIG", a, b, width=w)
    return d


@pytest.mark.parametrize("flip", [False, True])
def test_path_of_a_net_without_pins_starts_at_the_left_end(flip):
    p = net_path_profile(bare_step(flip).board(), ProjectFile(), ["SIG"])
    assert (p.tx, p.rx) == ("left end", "right end")
    assert "no routed pin" in p.notes[0] and "(0.00, 0.00)" in p.notes[0]
    assert "branches" not in p.notes[0] and "loop" not in p.notes[0]
    assert [round(s.length_mm) for s in p.sections] == [50, 30]
    assert p.point_at(10.0) == pytest.approx((10.0, 0.0, 1))
    pinned = net_path_profile(step_board().board(), ProjectFile(), ["SIG"],
                              settings=SimSettings(pads=False))
    bare = net_path_profile(bare_step(flip).board(), ProjectFile(), ["SIG"],
                            settings=SimSettings(pads=False))
    assert [s.z for s in bare.sections] == pytest.approx([s.z for s in pinned.sections])
    assert bare.tdr_z == pytest.approx(pinned.tdr_z, rel=1e-6)


def test_path_of_an_upright_net_without_pins_starts_at_the_top():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.track("SIG", (0, 0), (5, 40))
    p = net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False)
    assert (p.tx, p.rx) == ("top end", "bottom end")
    assert p.point_at(0.0)[:2] == pytest.approx((5.0, 40.0))


def test_path_of_a_branched_net_without_pins_takes_the_longest_run():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.track("SIG", (0, 0), (30, 0))
    d.track("SIG", (30, 0), (80, 0))
    d.track("SIG", (30, 0), (30, 10))
    d.track("SIG", (0, 50), (20, 50))                    # copper on its own
    p = net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False)
    assert p.length_mm == pytest.approx(80.0) and p.tx == "left end"
    assert "3 open ends" in p.notes[0] and "separate pieces" in p.notes[0]


def loop(d: DesignBuilder, w: float) -> DesignBuilder:
    d.track("SIG", (0, 0), (30, 0), width=0.2)
    d.track("SIG", (30, 0), (30, 10), width=w)
    d.track("SIG", (30, 10), (0, 10), width=w)
    return d.track("SIG", (0, 10), (0, 0), width=w)


def test_path_of_a_closed_loop_without_pins():
    p = net_path_profile(loop(DesignBuilder(stackup=four_layer_stackup()), 0.4).board(),
                         ProjectFile(), ["SIG"])
    assert (p.tx, p.rx) == ("left side", "right side") and "closed loop" in p.notes[0]
    assert p.length_mm == pytest.approx(30.0) and p.tdr_z.size
    # A loop on a tail starts or stops at the tail's end.
    d = loop(DesignBuilder(stackup=four_layer_stackup()), 0.4).track("SIG", (0, 0), (-20, 0))
    p = net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False)
    assert p.tx == "left end" and p.point_at(0.0)[:2] == pytest.approx((-20.0, 0.0))
    # One width all round: nothing to break it at.
    d = loop(DesignBuilder(stackup=four_layer_stackup()), 0.2)
    assert net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False) is None


@pytest.mark.parametrize("flip", [False, True])
def test_path_of_a_pair_without_pins_starts_both_legs_together(flip):
    d = DesignBuilder(stackup=four_layer_stackup())
    d.track("LNK_P", (0, 0), (60, 0), width=0.15)
    ends = [(0.5, 0.3), (59.5, 0.3)]
    d.track("LNK_N", *(ends[::-1] if flip else ends), width=0.15)
    p = net_path_profile(d.board(), ProjectFile(), ["LNK_P", "LNK_N"])
    assert p.is_pair and (p.tx, p.rx) == ("left end", "right end")
    assert p.notes[0].startswith("This pair has no routed pin")
    longest = max(p.sections, key=lambda s: s.length_mm)
    assert longest.kind == "coupled"
    assert float(p.tdr_z[np.searchsorted(p.tdr_d, 30.0)]) == pytest.approx(longest.z, rel=0.04)


def test_the_trace_panel_starts_a_net_without_pins_at_the_same_end():
    from fysa.trace_props import net_path
    path, *_ = net_path(bare_step().board(), ProjectFile(), "SIG")
    assert (path.tx, path.rx) == ("left end", "right end")


def test_pair_profile_is_differential():
    board = pair_board().board()
    p = net_path_profile(board, ProjectFile(), ["LNK_P", "LNK_N"])
    assert p is not None and p.is_pair and p.z_ref == 100.0
    coupled = [s for s in p.sections if s.kind == "coupled"]
    assert coupled and all(80 < s.z < 120 for s in p.sections)
    longest = max(coupled, key=lambda s: s.length_mm)
    mid = longest.start_mm + longest.length_mm / 2
    assert float(p.tdr_z[np.searchsorted(p.tdr_d, mid)]) == pytest.approx(longest.z, rel=0.04)


def test_path_follows_corners_and_vias():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(20, 10))
    d.track("SIG", (0, 0), (10, 0), width=0.15)
    d.track("SIG", (10, 0), (10, 10), width=0.15)       # a corner, same width: one piece
    d.via("SIG", 10, 10)
    d.track("SIG", (10, 10), (20, 10), width=0.15, layer=32)
    d.pads[-1] = d.pads[-1].__class__(**{**{k: getattr(d.pads[-1], k) for k in
                                           d.pads[-1].__dataclass_fields__}, "layer_id": 32})
    p = net_path_profile(d.board(), ProjectFile(), ["SIG"], with_tdr=False,
                         settings=SimSettings(pads=False))
    assert p is not None and [s.kind for s in p.sections] == ["trace", "via", "trace"]
    # 15 mm along the first trace is 5 mm up the second leg of the corner.
    assert p.point_at(15.0)[:2] == pytest.approx((10.0, 5.0))


# --- vias: the antipad from the copper ----------------------------------------------------

def via_board(pours: bool, return_via: float | None):
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(30, 0))
    d.track("SIG", (0, 0), (15, 0), width=0.15, layer=1)
    d.via("SIG", 15, 0, start=1, end=32)
    d.track("SIG", (15, 0), (30, 0), width=0.15, layer=32)
    if pours:
        for lid in (2, 3):                      # a 1 mm slot in the planes at the via
            d.pour("GND", -5, -5, 14.5, 5, lid)
            d.pour("GND", 15.5, -5, 35, 5, lid)
    if return_via is not None:
        d.via("GND", 15 + return_via, 0, start=1, end=32)
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def test_via_antipad_is_measured_from_the_planes():
    board = via_board(pours=True, return_via=None)
    v = build_graph(board, ["SIG"], via_options=ViaOptions(fields=False)).vias[0]
    assert v["antipad_source"] == ANTIPAD_MEASURED
    assert v["antipad_mm"] == pytest.approx(1.0, rel=0.02)
    assert v["z0"] == pytest.approx(60 / np.sqrt(v["dk"]) * np.log(1.0 / 0.3), rel=0.02)
    off = build_graph(board, ["SIG"], measure_vias=False).vias[0]
    # Guessed: the 0.6 mm pad and 0.3 mm all round it.
    assert off["antipad_source"] == ANTIPAD_ASSUMED and off["antipad_mm"] == pytest.approx(1.2)
    assert v["z0"] < off["z0"]


def test_via_falls_back_to_the_return_via_then_to_the_assumed_antipad():
    near = build_graph(via_board(pours=False, return_via=3.0), ["SIG"]).vias[0]
    assert near["antipad_source"] == ANTIPAD_RETURN_VIA
    assert near["antipad_mm"] == pytest.approx(6.0) and near["return_via_mm"] == pytest.approx(3.0)
    alone = build_graph(via_board(pours=False, return_via=None), ["SIG"]).vias[0]
    assert alone["antipad_source"] == ANTIPAD_ASSUMED and alone["return_via_mm"] is None
    # With no copper attached the model is the old one.
    d = via_board(pours=True, return_via=None)
    d.__dict__.pop("copper_shapes")
    d.__dict__.pop("_copper_index", None)
    assert build_graph(d, ["SIG"]).vias[0]["antipad_source"] == ANTIPAD_ASSUMED


def test_the_setting_turns_measured_antipads_off():
    from fysa.sim.netcircuit import build_net_circuit
    board = via_board(pours=True, return_via=None)
    on = build_net_circuit(board, ["SIG"], settings=SimSettings())
    off = build_net_circuit(board, ["SIG"], settings=SimSettings(via_measured=False))
    assert on.graph.vias[0]["antipad_source"] == ANTIPAD_MEASURED
    assert off.graph.vias[0]["antipad_source"] == ANTIPAD_ASSUMED


# --- the checklist ----------------------------------------------------------------------

def test_gaps_on_an_untouched_board(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {})
    gaps = rd.find_gaps(board, ProjectFile())
    ids = {g.id for g in gaps}
    assert {"no-aggressors", "no-victims", "no-targets", "stackup-df"} <= ids
    ready = rd.readiness(gaps)
    assert not any(ok for ok, _n in ready.values())
    assert gaps[0].priority == rd.HIGH and gaps[-1].priority == rd.LOW
    assert "open" in rd.summary_text(gaps)
    doc = rd.gaps_to_dict(gaps)
    assert doc["ready"]["impedance"] == {"ready": False, "open": ready["impedance"][1]}


def test_gaps_close_as_the_setup_is_filled_in(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"100Z_DIFF": ("LNK_P", "LNK_N")})
    proj = ProjectFile()
    proj.set_net_tag("LNK_P", TAG_AGGRESSOR)
    ids = {g.id for g in rd.find_gaps(board, proj)}
    assert "no-aggressors" not in ids and "no-targets" not in ids
    assert "aggressor-drivers" in ids and "classes-without-profile" in ids
    proj.set_pin_role("U1", "1", "driver")
    set_class_target(proj, "100Z_DIFF", profile="lvds")
    ids = {g.id for g in rd.find_gaps(board, proj)}
    assert "aggressor-drivers" not in ids and "classes-without-profile" not in ids
    assert rd.readiness(rd.find_gaps(board, proj))["channels"][0]


def test_a_keyword_target_is_listed_as_an_assumption(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"USB3_SS": ("LNK_P", "LNK_N")})
    g = next(g for g in rd.find_gaps(board, ProjectFile()) if g.id == "targets-from-keywords")
    assert g.priority == rd.MEDIUM and "USB3_SS" in g.items[0]
    proj = ProjectFile()
    set_class_target(proj, "USB3_SS", profile="usb3_gen1")         # confirmed
    assert "targets-from-keywords" not in {g.id for g in rd.find_gaps(board, proj)}


def test_dismissed_gaps_stop_counting(monkeypatch):
    board = pair_board().board()
    with_classes(monkeypatch, board, {"100Z_DIFF": ("LNK_P", "LNK_N")})
    proj = ProjectFile()
    proj.set_net_tag("LNK_P", TAG_AGGRESSOR)
    proj.set_net_tag("LNK_N", TAG_VICTIM)
    before = rd.readiness(rd.find_gaps(board, proj))["noise"]
    assert not before[0]
    proj.dismissed_gaps = ["aggressor-drivers", "victim-pins"]
    gaps = rd.find_gaps(board, proj)
    assert [g.id for g in gaps if g.dismissed] == ["aggressor-drivers", "victim-pins"]
    assert gaps[-1].dismissed                       # dismissed items sort last
    assert rd.readiness(gaps)["noise"][0]
