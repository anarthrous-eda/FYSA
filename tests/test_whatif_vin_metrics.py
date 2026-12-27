"""Input ratings refer to external pin voltages, independently of logic margins."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.prelayout.metrics import ReceiverMetrics, check_input_limits
from fysa.prelayout.run import simulate
from fysa.prelayout.templates import cmos, lvds

from . import prelayout_ibis


def _check(samples, *, low=None, high=None, allowed_ps=0, periodic=False):
    pins = tuple(np.atleast_2d(np.asarray(samples, dtype=float)))
    t = np.arange(len(pins[0])) * 1e-12
    m = ReceiverMetrics("RX", len(pins) == 2, high_margin_v=0.1, low_margin_v=0.2)
    check_input_limits(m, t, pins, minimum=low, maximum=high, allow_s=allowed_ps * 1e-12,
                       periodic=periodic)
    return m


def test_each_excursion_is_timed_separately_and_equality_is_allowed():
    # Crossings at 0.5, 1.5, 2.5, 3.5 ps and then at 4.5 and 5.5 ps.
    samples = [0, 2, 0, 2, 0, -2, 0]
    m = _check(samples, low=-1, high=1, allowed_ps=1)
    assert m.passed and not m.vin_failed
    assert m.below_min_s * 1e12 == pytest.approx(1)
    assert m.above_max_s * 1e12 == pytest.approx(1)
    assert "within allowance" in m.notes[0]
    strict = _check(samples, low=-1, high=1, allowed_ps=0.99)
    assert strict.vin_failed and not strict.passed
    assert strict.worst_margin_v == 0.1
    assert _check(samples, low=-2, high=2).notes == []
    assert _check([0, 2, 1, 2, 0], high=1, allowed_ps=1.5).passed


def test_live_period_boundary_and_accurate_window_are_different():
    samples = [3, 0, 0, 3]
    live = _check(samples, high=1, allowed_ps=1, periodic=True)
    accurate = _check(samples, high=1, allowed_ps=1)
    assert live.above_max_s * 1e12 == pytest.approx(7 / 3)
    assert accurate.above_max_s * 1e12 == pytest.approx(2 / 3)
    assert not live.passed and accurate.passed
    assert math.isinf(_check([2, 2], high=1, periodic=True).above_max_s)
    assert _check([2, 2], high=1, allowed_ps=1).passed


def test_pair_legs_are_independent_and_signed():
    # Adjacent violations on different legs cannot be combined.
    m = _check([[0, 2, 0, -3, 0], [0, 0, 3, 0, 0]], low=-1, high=1, allowed_ps=1.5)
    assert m.passed
    assert m.below_min_s * 1e12 == pytest.approx(4 / 3)
    assert m.above_max_s * 1e12 == pytest.approx(4 / 3)
    assert "P below" in m.notes[0] and "N above" in m.notes[0]
    assert _check([-1, 0, 1], low=0).vin_failed
    assert _check([-1, 0, 1], high=0).vin_failed
    with pytest.raises(ValueError, match="non-finite"):
        _check([0, math.nan, 0], high=1)


def test_quiet_pin_can_violate_limit_across_every_period():
    topo = cmos()
    topo.block("U1").params["data"] = "quiet high"
    topo.block("U2").params.update(vin_max_v=3.0, vin_allow_ps=1e6)
    result = simulate(topo, engine="live")
    m = result.cases[0].metrics[0]
    assert m.quiet and m.vin_failed and not m.passed
    assert result.rows()[0]["Longest above max ps"] == "continuous"


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_input_limits_feed_each_corner_verdict_and_csv(engine):
    topo = cmos()
    nominal = simulate(topo, engine=engine)
    assert nominal.cases[0].passed and "VIN" not in nominal.to_csv()
    topo.block("U2").params["vin_max_v"] = 3.0
    result = simulate(topo, corner="all", engine=engine)
    assert len(result.cases) == 3
    for cr in result.cases:
        assert cr.error is None and cr.passed is False
        m = cr.metrics[0]
        assert m.vin_failed and m.worst_margin_v > 0
        assert m.above_max_s > 1e-9 and m.below_min_s == 0
        assert any(cr.case.label in n and "VIN FAIL" in n for n in result.notes)
    row = result.rows()[0]
    assert row["Result"] == "FAIL" and row["VIN max V"] == "3"
    assert "VIN min V" not in row
    assert float(row["Longest above max ps"]) > 1000
    assert "VIN FAIL" in result.to_csv()
    topo.block("U2").params["vin_allow_ps"] = 20000.0
    assert simulate(topo, engine=engine).cases[0].passed


def test_lvds_checks_absolute_pin_voltage_even_with_small_vdiff():
    topo = lvds()
    topo.block("RX").params.update(vin_max_v=1.25, vin_min_v=0.9)
    cr = simulate(topo).cases[0]
    m = cr.metrics[0]
    assert m.v_max < 0.5 and m.worst_margin_v > 0
    assert m.above_max_s > 0 and m.below_min_s == 0 and m.vin_failed


def test_ibis_limit_measured_on_package_pin_instead_of_die(tmp_path):
    path = tmp_path / "synth.ibs"
    prelayout_ibis.write(path)
    topo = cmos()
    topo.block("U1").params.update(v_high_v=1.8, rise_ps=125.0, fall_ps=125.0)
    topo.block("U2").params.update(source="ibis", ibis_file=str(path), ibis_model="rcv",
                                   vin_max_v=1.801)
    cr = simulate(topo, engine="live").cases[0]
    m = cr.metrics[0]
    assert m.probe == "U2.die"
    assert np.max(cr.probes[m.probe].v) < 1.801 < np.max(cr.probes["U2.in"].v)
    assert m.vin_failed and m.above_max_s > 0
