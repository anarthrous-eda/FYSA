"""Channels with a receive DFE, the statistical (BER) eye, the jitter budget
and the reference-equaliser verdict (docs/validation.md, "Statistical eye,
jitter and DFE")."""
from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from fysa import cli_json
from fysa import profiles as prof
from fysa.project_file import ProjectFile
from fysa.sim.channel import run_channels, simulate_channel
from fysa.sim.settings import SimSettings
from fysa.sim.stateye import BerContour, ber_contour

from .test_sim_channel import pair_board

NETS = ["LNK_P", "LNK_N"]
#: 200 mm of FR-4-like pair at 10 Gb/s: enough loss for equalisation to matter.
FAST = {"data_rate_bps": 10e9, "tx_rise_s": 30e-12}


@pytest.fixture(scope="module")
def board():
    return pair_board(length=200.0).board()


@pytest.fixture(scope="module")
def plain(board):
    r = simulate_channel(board, ProjectFile(), NETS, settings=SimSettings(**FAST))
    assert r is not None
    return r


def test_channel_has_a_statistical_eye_between_peak_distortion_and_the_prbs_eye(plain):
    """Random data at 1e-12 with no jitter or noise: no better than the few
    hundred PRBS bits show, no worse than the worst case."""
    se = plain.stat_eye
    assert se is not None and se.target_ber == 1e-12
    dv = se.v[1] - se.v[0]
    assert plain.pda.height_v - 3 * dv <= se.height_v <= plain.eye.height_v + 3 * dv
    assert 0.3 < se.width_ui <= 1.0
    assert plain.dfe is None and plain.equaliser == ""
    j = plain.jitter
    assert j is not None and j.eye_closure_ui == pytest.approx(1 - se.width_ui)
    # No random jitter was put in: no Gaussian tail to fit, the closure is all DJ.
    assert not j.fitted and j.rj_rms_ui == 0.0 and j.tj_ui == j.dj_pp_ui == j.eye_closure_ui


def test_ber_contour_is_the_hand_over(plain):
    c = ber_contour(plain)
    assert isinstance(c, BerContour) and c is plain.stat_eye.contour
    assert c.t_ui[0] == -0.5 and c.t_ui[-1] == 0.5
    assert c.height_v == plain.stat_eye.height_v and c.width_ui == plain.stat_eye.width_ui
    # A pair's eye is of Vp - Vn: symmetric about 0 V and inside +/- the swing.
    ok = np.isfinite(c.upper_v)
    assert np.allclose(c.upper_v[ok], -c.lower_v[ok], atol=1e-6)
    assert np.nanmax(c.upper_v) < plain.swing_v
    loose = ber_contour(plain, 1e-6)
    assert loose.ber == 1e-6 and loose.height_v >= c.height_v
    assert ber_contour(replace(plain, stat_eye=None)) is None


def test_statistical_eye_can_be_turned_off(board, plain):
    r = simulate_channel(board, ProjectFile(), NETS, settings=SimSettings(stat_eye=False, **FAST))
    assert r.stat_eye is None and r.jitter is None
    # ... and it changes nothing else.
    assert r.eye.height_v == plain.eye.height_v and r.pda.height_v == plain.pda.height_v
    assert r.verdict == plain.verdict and np.array_equal(r.eye_wave, plain.eye_wave)


def test_dfe_opens_the_eye_in_both_views(board, plain):
    r = simulate_channel(board, ProjectFile(), NETS, settings=SimSettings(dfe_taps=2, **FAST))
    d = r.dfe
    assert d is not None and d.positions == (1, 2) and not any(d.limited)
    assert d.taps[0] > 0.05 * d.main                 # a lossy line's first post-cursor
    assert "2-tap DFE" in r.equaliser
    # Bit by bit (the PRBS eye), worst case, and statistical: all taller.
    assert r.eye.height_v > plain.eye.height_v * 1.1
    assert r.pda.height_v > plain.pda.height_v * 1.1
    assert r.stat_eye.height_v > plain.stat_eye.height_v * 1.1
    dv = r.stat_eye.v[1] - r.stat_eye.v[0]
    assert r.pda.height_v - 3 * dv <= r.stat_eye.height_v <= r.eye.height_v + 3 * dv
    assert not any("wrong decisions" in n for n in r.notes)
    # A tap limit leaves part of the cursor, and says so.
    lim = simulate_channel(board, ProjectFile(), NETS,
                           settings=SimSettings(dfe_taps=2, dfe_tap_limit=0.05, **FAST))
    assert lim.dfe.limited[0] and abs(lim.dfe.taps[0]) == pytest.approx(0.05 * lim.dfe.main)
    assert plain.pda.height_v < lim.pda.height_v < r.pda.height_v
    assert any("at its limit" in n for n in lim.notes)


def test_dfe_comes_after_ffe_and_ctle(board):
    """With the FFE and CTLE already taking most of the first post-cursor,
    the DFE's tap is what they left: smaller than alone. It takes that
    cursor off without touching the main one, so the worst-case eye grows."""
    def run(**kw):
        return simulate_channel(board, ProjectFile(), NETS, settings=SimSettings(**FAST, **kw))
    alone = run(dfe_taps=1)
    pre = run(ffe_taps="1, -0.15", ctle_db=4)
    all3 = run(ffe_taps="1, -0.15", ctle_db=4, dfe_taps=1)
    assert abs(all3.dfe.taps[0] / all3.dfe.main) < abs(alone.dfe.taps[0] / alone.dfe.main)
    # (By at most the tap: the best sampling phase moves with the DFE.)
    gain = all3.pda.height_v - pre.pda.height_v
    assert 0 < gain <= abs(all3.dfe.taps[0]) + 1e-9
    assert all3.stat_eye.height_v > pre.stat_eye.height_v
    assert "CTLE 4 dB" in all3.equaliser and "1-tap DFE" in all3.equaliser


def test_jitter_and_noise_settings_reach_the_statistical_eye(board, plain):
    s = SimSettings(rj_rms_ui=0.01, dj_pp_ui=0.1, rx_noise_v=3e-3, target_ber=1e-15, **FAST)
    r = simulate_channel(board, ProjectFile(), NETS, settings=s)
    se = r.stat_eye
    assert se.target_ber == 1e-15 and se.noise_rms_v == 3e-3
    assert se.width_ui < plain.stat_eye.width_ui - 0.1
    assert se.height_v < plain.stat_eye.height_v - 2 * 7 * 3e-3
    j = r.jitter
    assert j.fitted and j.inputs.rj_rms_ui == 0.01 and j.inputs.dj_pp_ui == 0.1
    # The channel's own data-dependent jitter adds to what was put in.
    assert j.rj_rms_ui >= 0.01 * 0.95 and j.dj_pp_ui > 0.1
    assert j.tj_ui == pytest.approx(j.dj_pp_ui + 2 * j.q_ber * j.rj_rms_ui)
    # The PRBS eye has no jitter or noise: unchanged.
    assert r.eye.height_v == plain.eye.height_v


def test_json_has_the_ber_eye(board):
    res = run_channels(board, ProjectFile(), settings=SimSettings(dfe_taps=1, **FAST))
    doc = json.loads(cli_json.dumps(cli_json.channel_doc(board, res)))
    c = doc["channels"][0]
    eye = c["ber_eye"]
    assert eye["target_ber"] == 1e-12
    assert eye["eye_height_v"] == res.channels[0].stat_eye.height_v
    cont = eye["contour"]
    assert len(cont["t_ui"]) == len(cont["upper_v"]) == len(cont["lower_v"])
    assert cont["t_ui"][0] == -0.5 and cont["ber"] == 1e-12
    assert {"height_v", "width_ui", "centre_height_v", "threshold_v"} <= set(cont)
    assert {"t_ui", "ber"} == set(eye["bathtub_time"]) and {"v", "ber"} == set(
        eye["bathtub_voltage"])
    assert eye["jitter"]["tj_ui"] == res.channels[0].jitter.tj_ui
    assert c["dfe"]["positions_ui"] == [1] and "1-tap DFE" in c["equaliser"]
    assert doc["settings"]["dfe_taps"] == 1 and doc["settings"]["target_ber"] == 1e-12
    assert any("ber_eye" in a for a in doc["assumptions"])


# --- verdicts ---------------------------------------------------------------------------

def _usb(rx: prof.RxEq | None) -> prof.Profile:
    return replace(prof.get("usb3_gen1"), rx_eq=rx)


#: A reference equaliser for these tests only. The numbers are made up to
#: exercise the mechanism; they are no standard's.
TEST_RX = prof.RxEq(ctle_dc_gain_db=(0.0, -3.0, -6.0), ctle_f_pole1_hz=2.5e9,
                    ctle_f_pole2_hz=10e9, dfe_taps=1, dfe_tap_limit_v=(0.05,),
                    target_ber=1e-12, min_eye_height_v=0.05, min_eye_width_ui=0.3,
                    basis="test values, not a standard's")


def test_no_built_in_profile_claims_a_reference_equaliser():
    """None could be traced to a source (docs/validation.md), so every
    equalised profile stays listed and not judged."""
    assert all(p.rx_eq is None for p in prof.all_profiles().values())
    assert any(p.equalised for p in prof.all_profiles().values())


def test_equalised_profile_without_reference_equaliser_is_listed_not_judged(board):
    r = simulate_channel(board, ProjectFile(), NETS, profile=_usb(None))
    names = {k.name: k for k in r.checks}
    assert names["eye (unequalised)"].status == "INFO"
    assert names["eye at BER 1e-12"].status == "INFO"
    assert names["eye at BER 1e-12"].limit == "not judged"
    assert any("is without it and is not judged" in n for n in r.verdict_notes)
    # With the user's own equaliser the eye is still only listed.
    r = simulate_channel(board, ProjectFile(), NETS, profile=_usb(None),
                         settings=SimSettings(dfe_taps=1))
    names = {k.name: k for k in r.checks}
    assert names["eye (equalised as set)"].status == "INFO"
    assert names["eye at BER 1e-12"].status == "INFO"
    assert any("not the standard's" in n for n in r.verdict_notes)


def test_reference_equaliser_is_applied_and_judged(board):
    r = simulate_channel(board, ProjectFile(), NETS, profile=_usb(TEST_RX),
                         settings=SimSettings(dfe_taps=5, ctle_db=9))   # both replaced
    assert r.dfe is not None and r.dfe.positions == (1,)
    assert "reference CTLE at" in r.equaliser and "best of 3 settings" in r.equaliser
    # The tap is held to 50 mV of feedback (a tap d feeds back d / 2).
    assert abs(r.dfe.taps[0]) * 0.5 <= 0.05 + 1e-12
    names = {k.name: k for k in r.checks}
    h, w = names["eye height at BER 1e-12"], names["eye width at BER 1e-12"]
    assert h.limit == "≥ 50 mV" and w.limit == "≥ 0.3 UI"
    assert h.value == f"{r.stat_eye.height_v * 1e3:.1f} mV"
    assert h.status == ("PASS" if r.stat_eye.height_v >= 0.055 else
                        "WARN" if r.stat_eye.height_v >= 0.05 else "FAIL")
    assert "eye (unequalised)" not in names
    assert any("reference equaliser" in n and "no error propagation" in n
               for n in r.verdict_notes)
    # A limit the channel cannot meet fails it on the eye.
    hard = replace(TEST_RX, min_eye_height_v=5.0)
    f = simulate_channel(board, ProjectFile(), NETS, profile=_usb(hard))
    assert f.verdict == "FAIL" and "eye height at BER 1e-12" in f.reasons


def test_reference_ctle_setting_is_the_one_with_the_best_worst_case(board):
    """Each setting on its own, against the one the search kept."""
    heights = {}
    for g in TEST_RX.ctle_dc_gain_db:
        one = replace(TEST_RX, ctle_dc_gain_db=(g,))
        heights[g] = simulate_channel(board, ProjectFile(), NETS, profile=_usb(one)).pda.height_v
    r = simulate_channel(board, ProjectFile(), NETS, profile=_usb(TEST_RX))
    best = max(heights, key=heights.get)
    assert r.pda.height_v == pytest.approx(heights[best])
    assert f"reference CTLE at {best:g} dB" in r.equaliser


def test_rx_eq_is_read_from_a_profile_file(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"profiles": {
        "mine": {"label": "Mine", "diff": True, "z_ohm": 100, "data_rate_bps": 8e9,
                 "equalised": True,
                 "rx_eq": {"ctle_dc_gain_db": [-6, -7, -8], "ctle_f_pole1_hz": 2e9,
                           "ctle_f_pole2_hz": 8e9, "dfe_taps": 1, "dfe_tap_limit_v": 0.03,
                           "target_ber": 1e-12, "min_eye_height_v": 0.025,
                           "min_eye_width_ui": 0.3, "basis": "my own part's datasheet"}},
        "half": {"label": "Half", "diff": True, "z_ohm": 100,
                 "rx_eq": {"ctle_dc_gain_db": [-6]}},
        "none": {"label": "None", "diff": True, "z_ohm": 100, "rx_eq": {}}}}),
        encoding="utf-8")
    got = prof._read(path)
    rx = got["mine"].rx_eq
    assert rx.ctle_dc_gain_db == (-6.0, -7.0, -8.0) and rx.has_ctle and rx.judged
    assert rx.dfe_taps == 1 and rx.dfe_tap_limit_v == (0.03,)
    assert rx.min_eye_height_v == 0.025 and rx.basis == "my own part's datasheet"
    assert rx.describe() == "CTLE -8 to -6 dB and 1-tap DFE"
    assert got["half"].rx_eq is None             # gains without poles: unusable
    assert got["none"].rx_eq is None


def test_judge_with_and_without_the_reference_eye():
    p = _usb(TEST_RX)
    base = {"profile": p, "z_range": (88.0, 92.0), "z_target": 90.0, "z_tol_pct": 10.0,
            "il_db": 1.0, "rl_db": 20.0, "skew_s": 1e-12, "max_skew_s": 100e-12,
            "eye_height_v": 0.3, "eye_width_ui": 0.9, "swing_v": 1.0, "is_pair": True}
    ber = {"ber": 1e-12, "equaliser": "reference CTLE at -3 dB DC gain",
           "reference_equaliser": True}
    assert prof.judge(**base, ber_eye_height_v=0.2, ber_eye_width_ui=0.6, **ber).status == "PASS"
    assert prof.judge(**base, ber_eye_height_v=0.052, ber_eye_width_ui=0.6,
                      **ber).status == "WARN"
    assert prof.judge(**base, ber_eye_height_v=0.2, ber_eye_width_ui=0.2, **ber).status == "FAIL"
    # The same eye made with the user's own equaliser is not judged.
    v = prof.judge(**base, ber_eye_height_v=0.0, ber_eye_width_ui=0.0, ber=1e-12,
                   equaliser="2-tap DFE")
    assert v.status == "PASS" and {c.status for c in v.checks if "eye" in c.name} == {"INFO"}
    # No statistical eye at all: as before.
    v = prof.judge(**base)
    assert [c.name for c in v.checks if "eye" in c.name] == ["eye (unequalised)"]


def test_usb3_mask_is_judged_on_the_ber_eye(board):
    from fysa.sim.channel import MASK_CHECK, judge_mask
    base = SimSettings(eye_mask="usb3_gen2_rx", mask_point="rx_connector", **FAST)
    r = simulate_channel(board, ProjectFile(), NETS, settings=base)
    assert not r.mask.judged and "receive equaliser" in r.mask.why
    eq = replace(base, dfe_taps=2, rj_rms_ui=0.01)
    r = simulate_channel(board, ProjectFile(), NETS, settings=eq)
    assert r.mask.judged and r.mask.ber == 1e-12 and "2-tap DFE" in r.mask.basis
    # The shape clears exactly when it fits inside the contour.
    c = ber_contour(r)
    a, b = r.mask.mask.half_widths()
    t = np.linspace(-a, a, 401)
    top = r.mask.mask.inner_v * np.minimum(1, (a - np.abs(t)) / (a - b))
    with np.errstate(invalid="ignore"):
        inside = bool(np.all(np.interp(t, c.t_ui, c.upper_v) >= top - 1e-9))
    assert (r.mask.margin_pct >= 0) == inside
    assert [k.status for k in r.checks if k.name == MASK_CHECK] == [r.mask.status]
    # Heavy jitter closes it, and a new choice is judged without a new run.
    bad = simulate_channel(board, ProjectFile(), NETS, settings=replace(eq, rj_rms_ui=0.05))
    assert bad.mask.status == "FAIL" and bad.verdict == "FAIL"
    judge_mask(bad, replace(eq, eye_mask="off"))
    assert bad.mask is None and bad.verdict != "FAIL"
