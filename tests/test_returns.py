"""Return-path noise through the cavity between reference planes: an
aggressor that changes layer where its return has to cross from one plane to
the other."""
from __future__ import annotations

import pytest

from fysa.return_path import LAYER_CHANGE, ReturnSettings
from fysa.scan import run_phase1
from fysa.sim.crosstalk import run_noise
from fysa.sim.settings import SimSettings
from fysa.sim.supply import run_supply
from fysa.viewer.copper import build_copper
from fysa.xnets import build_extended_nets

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup, tagged


def layer_change_board(cap_at: tuple[float, float] | None = None,
                       victim_y: float = 20.0, lower: str = "3V3",
                       stitch_at: tuple[float, float] | None = None) -> DesignBuilder:
    """GND on L2 and 3V3 on L3, 0.1 mm apart, over a 80 x 50 mm board. The
    clock runs on Top (over GND) to a via at (30, 10) and on along Bottom
    (over 3V3): its return has to cross between the planes there. The victim
    AIN runs along Top from its amplifier at x = 10 to its converter at
    x = 70 (the via is off its middle: at the middle both ends would see the
    same cavity voltage and the difference would cancel)."""
    b = DesignBuilder(stackup=four_layer_stackup())
    b.pour("GND", 0, 0, 80, 50, layer=2)
    b.pour(lower, 0, 0, 80, 50, layer=3)
    b.part("U1", "MCU", {"1": "SCLK"}, at=(5, 10))
    b.part("U2", "DEV", {"1": "SCLK"}, at=(75, 10))
    b.track("SCLK", (5, 10), (30, 10), width=0.15, layer=1)
    b.via("SCLK", 30, 10)
    b.track("SCLK", (30, 10), (75, 10), width=0.15, layer=32)
    b.part("U3", "OPAMP", {"1": "AIN", "2": "FB"}, at=(10, victim_y))
    b.part("R2", "3k", {"1": "AIN", "2": "FB"}, at=(10, victim_y + 3))
    b.part("R1", "100R", {"1": "AIN", "2": "AIN_F"}, at=(66, victim_y))
    b.part("C1", "10nF", {"1": "AIN_F", "2": "GND"}, at=(68, victim_y + 3))
    b.part("U4", "ADC", {"1": "AIN_F"}, at=(70, victim_y))
    b.track("AIN", (10, victim_y), (66, victim_y), width=0.15, layer=1)
    b.track("AIN_F", (67, victim_y), (70, victim_y), width=0.15, layer=1)
    if cap_at is not None:
        b.part("C9", "100nF", {"1": "GND", "2": lower}, at=cap_at)
    if stitch_at is not None:
        b.via("GND", *stitch_at, start=2, end=3)
    return b


def _return_lines(b: DesignBuilder, settings: SimSettings | None = None):
    board = b.board()
    copper = build_copper(board)
    project = tagged(["SCLK"], ["AIN"])
    p1 = run_phase1(board, project, copper=copper, use_cache=False)
    x = build_extended_nets(board)
    s = settings or SimSettings()
    noise = run_noise(board, project, x, p1.coupling, settings=s)
    sup = run_supply(board, project, x, p1.coupling, noise, settings=s, returns=p1.returns,
                     copper=copper)
    (bud,) = sup.budgets
    return p1.returns, [ln for ln in bud.lines if ln.path == "return path"], bud


def test_the_layer_change_is_found_with_its_planes():
    issues, lines, _bud = _return_lines(layer_change_board())
    lc = [i for i in issues if i.kind == LAYER_CHANGE]
    assert lc and lc[0].refs is not None
    assert {lc[0].refs[0][0], lc[0].refs[1][0]} == {"GND", "3V3"}
    (line,) = lines
    assert "cavity model" in line.detail and "no capacitor" in line.detail
    assert line.peak_v > 0 and not line.in_total


def test_a_nearby_capacitor_is_credited():
    """A capacitor within 5 mm clears the issue (the return-path check). One
    8 mm away leaves it flagged; the model credits it, but with 0.6 nH of
    mounted inductance it is no better than the plane at the edge's
    frequencies, so it barely helps."""
    issues, _l, _b = _return_lines(layer_change_board(cap_at=(31.0, 11.0)))
    assert not [i for i in issues if i.kind == LAYER_CHANGE]
    _i, open_lines, _b = _return_lines(layer_change_board())
    _i, cap_lines, _b = _return_lines(layer_change_board(cap_at=(37.0, 14.0)))
    (bare,) = open_lines
    (capped,) = cap_lines
    assert "C9" in capped.detail
    assert 0 < capped.peak_v <= bare.peak_v


def test_a_stitching_via_between_ground_planes_returns_the_current():
    """Both references GND. Below the board's first resonance a stitching
    via is a near short, so the closer it is to the signal via the less of
    the return crosses the cavity; at resonance a via a few mm away still
    leaves a small loop that excites it (the cavity's Q is about 25)."""
    import numpy as np

    from fysa.sim.returns import build_issue_cavity

    from .test_coupling import tagged

    def diff_at(stitch):
        b = layer_change_board(lower="GND", stitch_at=stitch).board()
        cu = build_copper(b)
        p1 = run_phase1(b, tagged(["SCLK"], ["AIN"]), copper=cu, use_cache=False,
                        return_settings=ReturnSettings(stitch_via_mm=2.0))
        (iss,) = [i for i in p1.returns if i.kind == LAYER_CHANGE]
        cav = build_issue_cavity(b, cu, iss, {"AIN|src": (10.0, 20.0), "AIN|rx": (70.0, 20.0)},
                                 f_max=5e9, port_r_mm=0.25, cap_esr=0.015, cap_esl=0.6e-9)
        assert cav is not None
        return np.abs(cav.transfer("AIN|src", "AIN|rx", np.array([5e7, 2e8])))

    bare = diff_at(None)
    near = diff_at((33.0, 10.0))           # 3 mm, past the 2 mm asked for above
    far = diff_at((30.0, 40.0))            # 30 mm: out of the model's reach
    assert np.all(near < 0.35 * bare)
    assert np.allclose(far, bare)


def test_counting_in_the_totals_is_a_setting():
    _i, lines, bud = _return_lines(layer_change_board(),
                                   SimSettings(return_in_total=True))
    (line,) = lines
    assert line.in_total
    assert bud.peak_v == pytest.approx(sum(b.peak_v for b in bud.lines))


def test_a_victim_out_of_reach_is_not_affected(monkeypatch):
    import fysa.sim.returns as rt
    monkeypatch.setattr(rt, "VICTIM_REACH_MM", 20.0)
    _i, lines, _b = _return_lines(layer_change_board(victim_y=45.0))
    # Over 35 mm from the via at its nearest end: beyond the cavity reach, and
    # far from the detour estimate's reach too.
    assert not [ln for ln in lines if "cavity model" in ln.detail]


def test_the_cavity_model_can_be_turned_off():
    _i, lines, _b = _return_lines(layer_change_board(), SimSettings(return_cavity=False))
    assert not [ln for ln in lines if "cavity model" in ln.detail]

