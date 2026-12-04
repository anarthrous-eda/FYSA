"""Phase 4: reflections, termination advice, bus timing, via stubs and eyes,
on a synthetic SPI-style bus and a net that changes layer through vias."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim.settings import SimSettings
from fysa.sim.si import e24, group_buses, run_si, simulate_net, step_metrics
from fysa.xnets import build_extended_nets

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup


def bus_board(length: float = 150.0) -> DesignBuilder:
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "MCU", {"1": "SCLK", "2": "MOSI", "3": "MISO"}, at=(0, 0))
    b.part("U2", "DEVICE", {"1": "SCLK", "2": "MOSI", "3": "MISO"}, at=(length, 0))
    for k, net in enumerate(("SCLK", "MOSI", "MISO")):
        y = 5 + 2 * k
        b.track(net, (k, 0), (k, y), width=0.15)
        b.track(net, (k, y), (length + k, y), width=0.15)
        b.track(net, (length + k, y), (length + k, 0), width=0.15)
    # A net through two vias on L2, leaving stubs down to the bottom layer.
    b.part("U3", "DRV", {"1": "VSIG"}, at=(0, -20))
    b.part("U4", "RCV", {"1": "VSIG"}, at=(30, -20))
    b.track("VSIG", (0, -20), (10, -20), width=0.15)
    b.via("VSIG", 10, -20)
    b.track("VSIG", (10, -20), (30, -20), width=0.15, layer=2)
    b.via("VSIG", 30, -20)
    return b


@pytest.fixture(scope="module")
def bus():
    board = bus_board().board()
    return board, build_extended_nets(board)


def test_e24():
    assert e24(33.0) == pytest.approx(33.0)
    assert e24(22.4) == pytest.approx(22.0) and e24(23.5) == pytest.approx(24.0)
    assert e24(0.0) == 0.0


def test_step_metrics_of_a_clean_and_a_ringing_edge():
    t = np.linspace(0, 100e-9, 4001)
    clean = np.clip(t / 1e-9, 0, 1)
    over, under, _settle, _flight, mono = step_metrics(t, clean, 0.5e-9, 50e-9)
    assert over == pytest.approx(0.0, abs=1e-3) and mono
    ring = clean * (1 + 0.6 * np.exp(-t / 5e-9) * np.cos(2 * np.pi * t / 4e-9))
    over, _under, settle, _f, mono = step_metrics(t, ring, 0.5e-9, 50e-9)
    assert over > 0.1 and settle > 5e-9 and not mono


def test_long_unterminated_line_overshoots_and_series_r_fixes_it(bus):
    board, x = bus
    s = SimSettings(clock_hz=10e6, driver_r_ohm=15.0)
    r = simulate_net(board, ProjectFile(), x, "SCLK", settings=s, driver=("U1", "1"))
    assert r is not None
    assert r.length_mm == pytest.approx(150 + 5 + 5, rel=0.02)
    assert r.delay_s == pytest.approx(r.length_mm * 1e-3 * np.sqrt(3.2) / 3e8, rel=0.3)
    assert r.worst_overshoot > 0.15 and r.flagged
    assert r.suggested_r is not None and r.suggested_r > 0
    assert r.overshoot_terminated is not None and r.overshoot_terminated < 0.5 * r.worst_overshoot
    assert r.eye is not None and r.eye.height_v > 0


def test_bus_timing_and_stubs(bus):
    board, x = bus
    s = SimSettings(clock_hz=50e6, max_skew_s=10e-12)
    groups = group_buses(board, x, ["SCLK", "MOSI", "MISO"])
    assert list(groups.values()) == [["MISO", "MOSI", "SCLK"]]
    res = run_si(board, ProjectFile(), x, ["SCLK", "MOSI", "MISO", "VSIG"], settings=s, eyes=1)
    (b,) = res.buses
    assert b.clock == "SCLK" and b.round_trip_margin_s is not None
    # 2 mm more per net: ~12 ps of skew, over the 10 ps limit.
    assert b.skew_s > 5e-12 and b.flagged
    stubs = [v for v in res.stubs if v.net == "VSIG"]
    assert len(stubs) == 2 and all(v.stub_mm > 1.0 for v in stubs)
    assert all(1e9 < v.f_res_hz < 1e11 for v in stubs)


def test_receiver_clamp_estimate(bus):
    """A 15 ohm driver into an open line rings well past the rails: with the
    clamp estimate the overshoot is held to a diode drop above the swing,
    and the linear figure is kept beside it."""
    board, x = bus
    lin = simulate_net(board, ProjectFile(), x, "SCLK", driver=("U1", "1"),
                       settings=SimSettings(clock_hz=10e6, driver_r_ohm=15.0, rx_clamps=False))
    cl = simulate_net(board, ProjectFile(), x, "SCLK", driver=("U1", "1"),
                      settings=SimSettings(clock_hz=10e6, driver_r_ohm=15.0))
    assert lin is not None and cl is not None
    assert lin.worst_overshoot > 0.7 / 3.3 + 0.02
    rx = max(cl.receivers, key=lambda r: r.overshoot)
    assert rx.overshoot <= 0.7 / 3.3 + 0.01
    assert rx.overshoot_unclamped == pytest.approx(lin.worst_overshoot, rel=1e-6)
    assert any("clamp estimate" in n for n in cl.notes)
    assert all(r.overshoot_unclamped is None for r in lin.receivers)


def test_clamp_levels_prefer_the_ibis_knees():
    from fysa.sim.models import PinModel
    from fysa.sim.si import clamp_levels
    s = SimSettings(clamp_vf_v=0.6)
    assert clamp_levels(None, 3.3, s) == pytest.approx((-0.6, 3.9))
    m = PinModel("receiver", None, 2e-12, "IBIS", clamp_lo_v=-0.45, clamp_hi_v=3.75)
    assert clamp_levels(m, 3.3, s) == pytest.approx((-0.45, 3.75))
