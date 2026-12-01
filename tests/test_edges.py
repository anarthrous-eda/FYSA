"""Per-aggressor edge rates: each driver switches with its own edges (set on
the pin, else the part, else its IBIS ramp, else the global edge rate)."""
from __future__ import annotations

import pytest

from tysa.coupling import run_scan
from tysa.sim.crosstalk import NoiseWhatIf, aggressor_rise, run_noise
from tysa.sim.models import DRIVER, ModelSet
from tysa.sim.settings import SimSettings
from tysa.xnets import build_extended_nets

from .test_coupling import tagged
from .test_sim_noise import _with_supply_pins, noisy_board, supplied_board

S = SimSettings(rise_s=1e-9)


def test_precedence_pin_then_part_then_global():
    ms = ModelSet()
    assert ms.pin_model("U1", "1", DRIVER, S).rise_s == pytest.approx(1e-9)
    ms = ModelSet(parts={"U1": {"rise_s": 3e-9}})
    assert ms.pin_model("U1", "1", DRIVER, S).rise_s == pytest.approx(3e-9)
    ms = ModelSet(parts={"U1": {"rise_s": 3e-9}}, pins={"U1.1": {"rise_s": 0.5e-9}})
    assert ms.pin_model("U1", "1", DRIVER, S).rise_s == pytest.approx(0.5e-9)
    assert ms.pin_model("U1", "2", DRIVER, S).rise_s == pytest.approx(3e-9)
    # A receiver has no edges of its own.
    assert ms.pin_model("U1", "1", "receiver", S).rise_s == 0.0


def test_whatif_edge_overrides_every_driver():
    m = ModelSet(parts={"U1": {"rise_s": 3e-9}}).pin_model("U1", "1", DRIVER, S)
    assert aggressor_rise(m, S) == pytest.approx(3e-9)
    assert aggressor_rise(m, S, NoiseWhatIf("slow", rise_s=5e-9)) == pytest.approx(5e-9)
    assert aggressor_rise(None, S) == pytest.approx(1e-9)


@pytest.fixture(scope="module")
def noisy():
    board = noisy_board().board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    return board, project, x, run_scan(board, project, xnets=x)


def _peak(noisy, models):
    board, project, x, scan = noisy
    (v,) = run_noise(board, project, x, scan, settings=S, models=models).victims
    return v


def test_a_faster_driver_couples_more(noisy):
    base = _peak(noisy, ModelSet())
    fast = _peak(noisy, ModelSet(parts={"U1": {"rise_s": 0.25e-9}}))
    slow = _peak(noisy, ModelSet(parts={"U1": {"rise_s": 4e-9}}))
    assert slow.peak_rx_v < base.peak_rx_v < fast.peak_rx_v
    assert "0.25 ns edges" in fast.aggressors[0].driver_model


def test_supply_current_follows_each_drivers_edges():
    from tysa.sim.supply import run_supply
    board = _with_supply_pins(supplied_board()).board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    noise = run_noise(board, project, x, scan, settings=S)
    base = run_supply(board, project, x, scan, noise, settings=S)
    half = run_supply(board, project, x, scan, noise, settings=S,
                      models=ModelSet(parts={"U1": {"rise_s": 0.5e-9}}))
    # C dV/dt: half the edge time, twice the peak current.
    assert half.rail_current["3V3"] == pytest.approx(2 * base.rail_current["3V3"])
