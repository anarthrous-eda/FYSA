"""TYSA's built-in PDN estimate: a rail's plane pair as a cavity, checked
against closed-form answers, then on a synthetic board with a 3V3 / GND
plane pair."""
from __future__ import annotations

import math

import numpy as np
import pytest

from tysa.sim.plane import (
    C0,
    MU0,
    PlanePair,
    build_rail_plane,
    cavity_z,
    find_plane_pair,
)
from tysa.viewer.copper import build_copper

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup


def _square(side_m: float, h_m: float = 1e-4, dk: float = 4.0) -> PlanePair:
    return PlanePair("R", "L2", "L3", side_m, side_m, h_m, dk, 0.0, side_m ** 2 * 1e6,
                     1.0, (0.0, 0.0), 1.0)


@pytest.mark.parametrize("d_mm", [5.0, 20.0, 50.0])
def test_loop_inductance_matches_the_infinite_plane(d_mm):
    """Far from the edges, mu0 h / pi ln(d / r) between two ports."""
    pp = _square(1.0)
    d, r = d_mm * 1e-3, 0.25e-3
    xy = np.array([[0.5 - d / 2, 0.5], [0.5 + d / 2, 0.5]])
    z = cavity_z(pp, xy, np.array([1e6]), r)[0]
    loop = (z[0, 0] + z[1, 1] - 2 * z[0, 1]).imag / (2 * math.pi * 1e6)
    assert loop == pytest.approx(MU0 * pp.h_m / math.pi * math.log(d / r), rel=0.005)


def test_low_frequency_is_the_plane_capacitance():
    pp = _square(0.2)
    z = cavity_z(pp, np.array([[0.1, 0.1]]), np.array([1e3]), 0.25e-3)[0, 0, 0]
    assert 1 / (2 * math.pi * 1e3 * abs(z)) == pytest.approx(pp.c_f, rel=1e-3)


def test_first_resonance():
    pp = _square(0.2)
    f = np.linspace(300e6, 450e6, 301)
    z = cavity_z(pp, np.array([[0.001, 0.1]]), f, 0.25e-3)[:, 0, 0]
    f10 = C0 / (2 * 0.2 * math.sqrt(pp.dk))
    assert f[np.argmax(np.abs(z))] == pytest.approx(f10, rel=0.01)


def test_reciprocal():
    pp = _square(0.1)
    xy = np.array([[0.01, 0.02], [0.07, 0.05], [0.09, 0.01]])
    z = cavity_z(pp, xy, np.geomspace(1e5, 2e9, 30), 0.25e-3)
    assert np.allclose(z, np.transpose(z, (0, 2, 1)))


# --- on a board -------------------------------------------------------------------------

def plane_board(cap_at: tuple[float, float] | None, victim_at=(90.0, 30.0)) -> DesignBuilder:
    """A 100 x 60 mm 3V3 plane on L2 over GND on L3 (0.1 mm apart): the
    regulator U5 at the left, the switching driver U1 and a victim part U3."""
    b = DesignBuilder(stackup=four_layer_stackup())
    b.pour("3V3", 0, 0, 100, 60, layer=2)
    b.pour("GND", 0, 0, 100, 60, layer=3)
    b.part("U5", "LDO 3.3V", {"1": "5V", "2": "3V3", "3": "GND"}, at=(2, 30))
    b.part("U1", "MCU", {"1": "3V3", "2": "GND"}, at=(20, 30))
    b.part("U3", "OPAMP", {"1": "3V3", "2": "GND"}, at=victim_at)
    if cap_at is not None:
        b.part("C1", "100nF", {"1": "3V3", "2": "GND"}, at=cap_at)
    return b


def _rail_plane(b: DesignBuilder, caps=()):
    board = b.board()
    return build_rail_plane(board, "3V3", build_copper(board), caps=list(caps),
                            sources=["U5"], f_max=1e9, port_r_mm=0.25, vrm_r=2e-3,
                            vrm_l=20e-9, cap_esr=15e-3, cap_esl=0.6e-9)


def test_the_plane_pair_is_found():
    board = plane_board(None).board()
    pp = find_plane_pair(board, "3V3", build_copper(board))
    assert pp is not None and (pp.rail_layer, pp.return_layer) == ("L2", "L3")
    assert pp.a_m == pytest.approx(0.1, rel=1e-3) and pp.b_m == pytest.approx(0.06, rel=1e-3)
    assert pp.h_m == pytest.approx(1e-4)
    assert find_plane_pair(board, "5V", build_copper(board)) is None   # no plane
    # A small patch over ground (pads, a short pour) is not a plane pair.
    b = plane_board(None)
    b.pour("PATCH_RAIL", 40, 40, 48, 48, layer=2)
    small = b.board()
    assert find_plane_pair(small, "PATCH_RAIL", build_copper(small)) is None


def test_low_frequency_is_the_regulator():
    rp = _rail_plane(plane_board(None))
    assert rp is not None
    z, src = rp.transfer(["U1"], "U3", np.array([1e3]))
    assert z[0] == pytest.approx(2e-3, rel=0.05)
    assert "plane pair L2/L3" in src and "U1 → U3" in src


def test_a_nearby_capacitor_helps_more_than_a_far_one():
    f = np.array([100e6])
    near = _rail_plane(plane_board((22.0, 32.0)), caps=[("C1", 100e-9)])
    far = _rail_plane(plane_board((80.0, 55.0)), caps=[("C1", 100e-9)])
    assert near is not None and far is not None
    z_near = near.transfer(["U1"], "U1", f)[0][0]
    z_far = far.transfer(["U1"], "U1", f)[0][0]
    # The capacitor's own mounted ESL (0.38 ohm at 100 MHz) is common to
    # both; the far one adds ~60 mm of plane spreading inductance.
    assert z_near < 0.8 * z_far


def test_spreading_inductance_grows_with_distance():
    f = np.array([50e6])
    close = _rail_plane(plane_board(None, victim_at=(30.0, 30.0)))
    distant = _rail_plane(plane_board(None, victim_at=(90.0, 30.0)))
    assert close is not None and distant is not None
    # The driver's own point is the same; across the plane the victim end
    # differs only by the distance.
    z_self = close.transfer(["U1"], "U1", f)[0][0]
    assert z_self == pytest.approx(distant.transfer(["U1"], "U1", f)[0][0], rel=0.01)
    assert close.transfer(["U1"], "U3", f)[0][0] != pytest.approx(
        distant.transfer(["U1"], "U3", f)[0][0], rel=0.01)


def test_supply_path_uses_the_plane_model():
    from tysa.coupling import run_scan
    from tysa.sim.crosstalk import run_noise
    from tysa.sim.settings import SimSettings
    from tysa.sim.supply import run_supply
    from tysa.xnets import build_extended_nets

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board

    b = _with_supply_pins(supplied_board())
    b.pour("3V3", -10, -25, 50, 10, layer=2)
    b.pour("GND", -10, -25, 50, 10, layer=3)
    board = b.board()
    copper = build_copper(board)
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    noise = run_noise(board, project, x, scan)

    def line(settings):
        (bud,) = run_supply(board, project, x, scan, noise, settings=settings,
                            copper=copper).budgets
        (ln,) = [b for b in bud.lines if b.path == "supply" and b.source.startswith("3V3")]
        return ln

    plane = line(SimSettings())
    assert "plane pair L2/L3" in plane.detail and plane.estimate
    lumped = line(SimSettings(plane_model=False))
    assert "lumped (plane-pair model off)" in lumped.detail
    assert plane.peak_v > 0 and lumped.peak_v > 0
