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


def test_masks_that_need_more_than_fysa_simulates_are_never_judged():
    for mid in ("usb3_gen1_rx", "usb3_gen2_rx", "hdmi20_sink", "lpddr4_3200_dq"):
        m = em.builtin_masks()[mid]
        r = judge(eye(), m, diff=m.diff, rate_bps=sum(m.rate_bps) / 2, point=m.point)
        assert r.status == em.NOT_JUDGED and "FYSA does not simulate" in r.verdict()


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
