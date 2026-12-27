"""Eye masks: the shape test, margins, jitter allowance, outer limits, and
when a built-in mask applies."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.sim import eye_mask as em
from fysa.sim.eye import eye_diagram, prbs

SPU = 32


def wave(edge_ui: float = 0.2, swing: float = 0.4, bits=None, mid: float = 0.0,
         spu: int = SPU) -> np.ndarray:
    """An NRZ pattern of straight edges, plus and minus *swing* about *mid*."""
    b = prbs(7, 254) if bits is None else np.asarray(bits)
    t = np.arange(len(b) * spu) / spu
    k = np.arange(len(b))
    level = np.where(b != 0, 1.0, -1.0)
    x = np.stack([k - edge_ui / 2, k + edge_ui / 2], axis=1).ravel()[1:]
    y = np.stack([np.concatenate([level[:1], level[:-1]]), level], axis=1).ravel()[1:]
    return mid + swing * np.interp(t, x, y)


def eye(**kw):
    return eye_diagram(wave(**kw), kw.get("spu", SPU))


def custom(x1=0.15, x2=0.35, inner=0.15, outer=None):
    return em.Mask(em.CUSTOM, "Typed-in mask", x1, x2, inner, outer)


def judge(ed, mask, **kw):
    return em.judge(ed, mask, **({"diff": True, "rate_bps": 480e6} | kw))


@pytest.mark.parametrize("x1, x2, shape, corners", [
    (0.3, 0.3, "rectangle", 4), (0.3, 0.5, "diamond", 4), (0.15, 0.35, "hexagon", 6)])
def test_shapes(x1, x2, shape, corners):
    m = custom(x1, x2)
    assert m.shape == shape and not m.problem()
    r = judge(eye(), m)
    assert len(r.polygon()) >= corners
    assert r.polygon()[:, 0].min() == pytest.approx(1.0 - (0.5 - x1))
    assert r.polygon()[:, 1].max() == pytest.approx(0.15)


def test_margin_of_a_flat_eye_is_the_height_ratio():
    """Levels of 0.4 V and a 0.15 V shape well clear of the edges: it grows
    until its top reaches the levels, or its corner an edge."""
    r = judge(eye(edge_ui=0.05), custom(0.4, 0.45))
    assert r.status == em.PASS
    assert r.margin_pct == pytest.approx((0.4 / 0.15 - 1) * 100, abs=2)
    assert r.margin_v == pytest.approx(0.25, abs=0.005)


def test_margin_against_an_edge_by_hand():
    """A rectangle 0.6 UI wide against edges 0.4 UI long."""
    r = judge(eye(edge_ui=0.4), custom(0.2, 0.2, 0.15))
    # About the crossing the edge is v = 2 u (0.8 V in 0.4 UI). A corner grown
    # by g sits at u = 0.5 - 0.3 g, v = 0.15 g: 0.15 g = 1 - 0.6 g.
    assert r.margin_pct == pytest.approx((1 / 0.75 - 1) * 100, abs=1.5)
    assert r.at_ui == pytest.approx(0.5 - 0.3 / 0.75, abs=0.01) or \
        r.at_ui == pytest.approx(0.5 + 0.3 / 0.75, abs=0.01)
    # Sideways from the corner (0.2 UI, 0.15 V) the edge is at 0.075 UI; straight
    # up from it the edge has just reached 0.4 V (its corner drawn a little round).
    assert r.margin_ui == pytest.approx(0.125, abs=0.01)
    assert r.margin_v == pytest.approx(0.25, abs=0.015)


def test_a_bit_that_enters_fails_and_says_where():
    r = judge(eye(edge_ui=0.9, swing=0.16), custom())
    assert r.status == em.FAIL and r.margin_pct < 0 < r.n_hits <= r.n_bits
    assert r.margin_v < 0 and r.margin_ui < 0
    assert r.verdict().startswith("Enters the typed-in mask at 0.")
    assert "not a compliance result" in r.verdict()


def test_a_line_that_clips_a_corner_between_samples_counts():
    u = np.array([-1.0, -0.4, 0.4, 1.0])
    # From above the shape's left to its right, passing through its top edge only
    # between the two samples.
    v = np.array([[0.5, 0.2, 0.0, 0.0]])
    g, at, _v = em._segment_min(u, v, 0.35, 0.35, 0.15)
    ends = em._gauge(u, v, 0.35, 0.35, 0.15).min()
    assert ends > 1.0 > g[0] and -0.4 < at[0] < 0.4


def test_segment_minimum_matches_a_dense_search():
    rng = np.random.default_rng(3)
    u = np.linspace(-1, 1, 9)
    v = rng.uniform(-0.6, 0.6, (40, 9))
    for a, b, h in ((0.35, 0.15, 0.15), (0.2, 0.0, 0.05), (0.3, 0.3, 0.2)):
        g, _u, _v = em._segment_min(u, v, a, b, h)
        fine = np.linspace(-1, 1, 40001)
        dense = np.array([em._gauge(fine, np.interp(fine, u, row), a, b, h).min() for row in v])
        assert np.all(g <= dense + 1e-12) and np.allclose(g, dense, atol=2e-3)
        up, side = em._distances(u, v, a, b, h)
        inside = np.abs(fine) <= a
        half = h * np.minimum(1, (a - np.abs(fine)) / (a - b)) if a > b else np.full(len(fine), h)
        rows = np.stack([np.interp(fine, u, row) for row in v])
        assert up == pytest.approx(float((np.abs(rows) - half)[:, inside].min()), abs=1e-3)
        low = np.abs(rows) <= h
        width = a - (a - b) * np.abs(rows) / h
        assert side == pytest.approx(float((np.abs(fine) - width)[low].min()), abs=1e-3)


def test_every_bit_is_tested_not_only_those_drawn():
    bits = np.tile([0, 1, 1, 0], 200)
    w = wave(edge_ui=0.1, bits=bits)
    w[700 * SPU + 10:700 * SPU + 22] = 0.0          # one bad bit, late
    ed = eye_diagram(w, SPU, max_traces=5)
    r = judge(ed, custom())
    assert r.status == em.FAIL and r.n_hits == 1 and r.n_bits == len(ed.folds)


def test_jitter_allowance_widens_the_mask():
    ed = eye(edge_ui=0.4)
    plain, wide = judge(ed, custom()), judge(ed, custom(), jitter_ui=0.1)
    assert wide.margin_pct < plain.margin_pct
    assert np.ptp(wide.polygon()[:, 0]) == pytest.approx(np.ptp(plain.polygon()[:, 0]) + 0.1)
    assert wide.margin_ui == pytest.approx(plain.margin_ui - 0.05, abs=1e-6)
    assert "widened by 0.1 UI" in wide.details()
    # So much that nothing of the bit is left.
    assert judge(ed, custom(), jitter_ui=0.8).status == em.FAIL


def test_best_position_is_an_option_and_is_reported():
    w = wave(edge_ui=0.1)
    # Every bit's last part sags, so the clear space is early in the bit.
    phase = (np.arange(len(w)) % SPU) / SPU
    w = np.where((phase > 0.7) & (phase < 0.95), w * 0.2, w)
    ed = eye_diagram(w, SPU)
    fixed, moved = judge(ed, custom(0.2, 0.2)), judge(ed, custom(0.2, 0.2), shift=True)
    assert fixed.shift_ui == 0 and moved.shift_ui < 0
    assert moved.margin_pct > fixed.margin_pct
    assert "best position" in moved.details() and "best position" not in fixed.details()
    assert moved.polygon()[:, 0].mean() == pytest.approx(1 + moved.shift_ui)


def test_outer_limits():
    r = judge(eye(), custom(outer=0.35))
    assert r.margin_pct > 0 and r.status == em.FAIL
    assert r.outer_margin_v == pytest.approx(-0.05, abs=0.003)
    assert r.verdict().startswith("Goes past the ±350 mV outer limit of the typed-in mask")
    assert judge(eye(), custom(outer=0.5)).outer_margin_v == pytest.approx(0.1, abs=0.003)


def test_the_transmit_outer_limit_knows_which_bits_changed():
    """0.5 V is allowed in a bit after a transition (0.525) and not in one
    that repeats the last (0.475)."""
    tx = em.builtin_masks()["usb2_hs_tx"]
    kw = {"point": "tx_connector"}
    toggling = wave(edge_ui=0.1, swing=0.5, bits=np.tile([0, 1], 100))
    r = judge(eye_diagram(toggling, SPU), tx, **kw)
    assert r.status == em.PASS and r.outer_limit_v == 0.525
    r = judge(eye(edge_ui=0.1, swing=0.5), tx, **kw)
    assert r.status == em.FAIL and r.outer_limit_v == 0.475 and r.n_hits < r.n_bits


def test_a_single_line_is_judged_about_its_middle():
    ed = eye(mid=0.9)
    r = judge(ed, custom(), diff=False)
    assert r.centre_v == pytest.approx(0.9, abs=0.01) and r.status == em.PASS
    assert judge(ed, custom(), diff=False, centre_v=0.6).status == em.FAIL
    # A shape outside the eye altogether is not one that every bit clears.
    away = judge(ed, custom(), diff=False, centre_v=0.3)
    assert away.status == em.NOT_JUDGED and "one side" in away.verdict()


def test_a_built_in_mask_off_its_test_point_or_rate_is_not_judged():
    rx = em.builtin_masks()["usb2_hs_rx"]
    ed = eye()
    assert judge(ed, rx, point="rx_connector").status == em.PASS
    for kw, word in [({"point": "rx_pins"}, "connector at the receiving end"),
                     ({"point": "rx_connector", "rate_bps": 5e9}, "0.48 Gb/s"),
                     ({"point": "rx_connector", "diff": False}, "single line"),
                     ({"point": "rx_connector", "model_units": True}, "IBIS-AMI")]:
        r = judge(ed, rx, **kw)
        assert r.status == em.NOT_JUDGED and word in r.verdict()
        assert math.isnan(r.margin_pct) and len(r.polygon()) == 6     # still drawn


def test_masks_for_another_kind_of_eye_are_not_judged_on_bits():
    for mid in ("usb3_gen1_rx", "usb3_gen2_rx", "hdmi20_sink", "lpddr4_3200_dq"):
        m = em.builtin_masks()[mid]
        r = judge(eye(), m, diff=m.diff, rate_bps=sum(m.rate_bps) / 2, point=m.point)
        assert r.status == em.NOT_JUDGED and "judged only" in r.verdict()


def test_every_built_in_mask_is_usable_and_says_where_it_is_from():
    for m in em.builtin_masks().values():
        assert not m.problem(), m.id
        assert m.document and m.note and m.point in em.POINTS and m.rate_bps
        assert m.grade in ("standard", "quoted")
        assert ("Not read in the standard itself" in m.source()) == (m.grade == "quoted")


def test_bad_shapes_are_refused():
    for m in (custom(0.4, 0.3), custom(0.5, 0.5), custom(inner=0), custom(outer=0.1),
              custom(x1=math.nan)):
        assert m.problem()
        assert judge(eye(), m).status == em.NOT_JUDGED


def test_choice_round_trips_and_survives_nonsense():
    c = em.MaskChoice("custom", 0.2, 0.3, 0.1, 0.5, "0.6", 0.05, True, "tx_connector")
    assert em.MaskChoice.from_dict(c.to_dict()) == c
    assert em.MaskChoice.from_dict(None) == em.MaskChoice()
    bad = em.MaskChoice.from_dict({"eye_mask": "gone", "mask_x1_ui": "x", "mask_point": 3,
                                   "mask_centre_v": "abc", "mask_jitter_ui": -1})
    assert bad.mask() is None and bad.mask_x1_ui == 0.15 and bad.mask_jitter_ui == 0
    assert bad.mask_centre_v == "" and bad.mask_point == "rx_pins"
    auto = em.MaskChoice(em.AUTO)
    assert auto.mask("usb2").id == "usb2_hs_rx" and auto.mask("sgmii") is None


def test_periodic_eye_has_each_bit_once():
    w = wave(bits=prbs(7))
    ed = eye_diagram(w, SPU, skip_ui=0, periodic=True)
    assert ed.n_traces_total == len(ed.folds) == 127
    k = SPU + 1                                    # the middle of each fold
    assert np.count_nonzero(ed.folds[:, k] > 0) == int(prbs(7).sum())


# --- the statistical eye's boundary ----------------------------------------------------

def _contour(half_v=0.1, half_ui=0.4, n=201):
    """A diamond opening: *half_v* tall in the middle, *half_ui* wide each side."""
    from fysa.sim.stateye import BerContour
    t = np.linspace(-0.5, 0.5, n)
    up = np.where(np.abs(t) < half_ui, half_v * (1 - np.abs(t) / half_ui), np.nan)
    return BerContour(1e-12, t, up, -up, 2 * half_v, 2 * half_ui, 0.0, -half_ui, half_ui)


def _held(c, mid="usb3_gen1_rx", **kw):
    m = em.builtin_masks()[mid]
    args = {"diff": True, "rate_bps": sum(m.rate_bps) / 2, "point": "rx_connector",
            "equaliser": "CTLE 6 dB", "jitter_known": True} | kw
    return em.judge_contour(c, m, **args)


def test_contour_margin_by_hand():
    """USB 3 Gen 1 is a diamond of 50 mV by 0.17 UI. Inside a diamond of 100 mV by
    0.34 UI it can double; one of 100 mV by 0.204 UI is met at its sides, at 1.2."""
    r = _held(_contour(0.1, 0.34))
    assert r.status == em.PASS and r.margin_pct == pytest.approx(100, abs=0.5)
    assert r.ber == 1e-12 and "bit error ratio of 1e-12" in r.verdict()
    assert "CTLE 6 dB" in r.details() and r.outline is not None
    r = _held(_contour(0.1, 0.204))
    assert r.margin_pct == pytest.approx(20, abs=0.5) and r.margin_ui == pytest.approx(0.034, abs=1e-3)
    r = _held(_contour(0.04, 0.4))
    assert r.status == em.FAIL and r.margin_pct == pytest.approx(-20, abs=0.5)
    assert "bits" not in r.verdict()


def test_jitter_stands_in_on_a_contour():
    # 0.068 UI of jitter makes the shape 0.204 UI each side: exactly the opening.
    r = _held(_contour(0.1, 0.204), jitter_ui=0.068)
    assert r.margin_pct == pytest.approx(0, abs=0.5)


def test_contour_needs_an_equaliser_and_jitter():
    r = _held(_contour(), equaliser="")
    assert r.status == em.NOT_JUDGED and "receive equaliser" in r.why
    r = _held(_contour(0.1, 0.34), jitter_known=False)
    assert r.status == em.NOT_JUDGED and "clears by 100 %" in r.why
    # Without jitter the eye is wider than the real one, so a failure stands.
    assert _held(_contour(0.04, 0.4), jitter_known=False).status == em.FAIL
    assert _held(_contour(), rate_bps=8e9).status == em.NOT_JUDGED
    assert _held(_contour(), point="rx_pins").status == em.NOT_JUDGED


def test_a_closed_contour_fails():
    from fysa.sim.stateye import BerContour
    t = np.linspace(-0.5, 0.5, 11)
    nan = np.full(11, np.nan)
    r = _held(BerContour(1e-12, t, nan, nan, 0.0, 0.0, 0.0, 0.0, 0.0))
    assert r.status == em.FAIL and r.margin_pct == -100 and r.verdict() and r.details()


def test_a_strobe_off_the_middle_costs_margin():
    ed = eye()
    m = custom(0.3, 0.3)
    mid, late = judge(ed, m, at_ui=0.0), judge(ed, m, at_ui=0.15)
    assert late.margin_pct < mid.margin_pct and late.shift_ui == 0.15
    assert judge(ed, m, at_ui=0.0, grow_v=0.05).margin_pct < mid.margin_pct


def test_outer_limit_is_not_judged_behind_an_equaliser():
    r = _held(_contour(0.1, 0.34), eye=eye(swing=0.9))
    assert r.status == em.PASS and math.isnan(r.outer_margin_v)
    assert "outer limit is not judged" in r.details() and r.outer_levels()
