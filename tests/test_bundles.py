"""Coupling between aggressors: where several aggressors run beside a victim
together, they are one bundle of coupled lines."""
from __future__ import annotations

import numpy as np
import pytest

from tysa.coupling import run_scan, stretches_between
from tysa.sim.circuit import coupled_lc_n
from tysa.sim.crosstalk import run_noise
from tysa.sim.settings import SimSettings
from tysa.xnets import build_extended_nets

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup, tagged

LENGTH = 30.0
W = 0.15


def sandwich(gap: float = 0.15, one_side: bool = False) -> DesignBuilder:
    """The victim AIN between two clock lines (or with both on one side),
    each driven by its own buffer and received at the far end."""
    b = DesignBuilder(stackup=four_layer_stackup())
    pitch = gap + W
    ys = {"SCLKA": -pitch, "AIN": 0.0, "SCLKB": pitch} if not one_side else \
        {"SCLKA": pitch, "AIN": 0.0, "SCLKB": 2 * pitch}
    b.part("U1", "BUF", {"1": "SCLKA"}, at=(-6, ys["SCLKA"]))
    b.part("U5", "BUF", {"1": "SCLKB"}, at=(-6, ys["SCLKB"]))
    b.part("U2", "DEV", {"1": "SCLKA"}, at=(LENGTH + 6, ys["SCLKA"]))
    b.part("U6", "DEV", {"1": "SCLKB"}, at=(LENGTH + 6, ys["SCLKB"]))
    b.part("U3", "OPAMP", {"1": "AIN", "2": "FB"}, at=(-6, 0))
    b.part("R2", "3k", {"1": "AIN", "2": "FB"}, at=(-6, 3))
    b.part("U4", "ADC", {"1": "AIN"}, at=(LENGTH + 6, 0))
    for net, y in ys.items():
        b.track(net, (-6, y), (0, y), width=W)
        b.track(net, (0, y), (LENGTH, y), width=W)
        b.track(net, (LENGTH, y), (LENGTH + 6, y), width=W)
    return b


def _noise(b: DesignBuilder, aggs, couple: bool):
    board = b.board()
    project = tagged(list(aggs), ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    s = SimSettings(couple_aggressors=couple)
    (v,) = run_noise(board, project, x, scan, settings=s).victims
    return v


def test_physical_set_and_scaling():
    k = np.array([[1, 0.3, 0.3], [0.3, 1, 0.3], [0.3, 0.3, 1]])
    L, C, scale = coupled_lc_n([50, 50, 50], [3.5, 3.5, 3.5], k, k)
    assert scale == 1.0 and np.allclose(L, L.T) and np.all(np.linalg.eigvalsh(C) > 0)
    bad = np.array([[1, 0.95, 0.95], [0.95, 1, -0.95], [0.95, -0.95, 1]])
    _L, _C, scale = coupled_lc_n([50, 50, 50], [3.5, 3.5, 3.5], bad, bad)
    assert 0 < scale < 1.0           # scaled down to a positive-definite set


def test_aggressor_stretches_are_found():
    board = sandwich(one_side=True).board()
    x = build_extended_nets(board)
    st = stretches_between(board, x, ["SCLKA", "SCLKB"])
    assert st and all({s.aggressor, s.victim} == {"SCLKA", "SCLKB"} for s in st)
    assert sum(s.length_mm for s in st) > 0.8 * LENGTH


def test_two_aggressors_either_side_add_up():
    """Symmetric aggressors either side: by symmetry they add equally, the
    total is their sum (edges aligned), and it is twice one alone (the two
    aggressors are 0.45 mm apart, so their own coupling is weak). Without
    the bundle only the stronger of two overlapping stretches is kept, so
    the second aggressor is lost."""
    one = _noise(sandwich(), ["SCLKA"], couple=True)
    both = _noise(sandwich(), ["SCLKA", "SCLKB"], couple=True)
    old = _noise(sandwich(), ["SCLKA", "SCLKB"], couple=False)
    rows = {a.aggressor: a.peak_rx_v for a in both.aggressors}
    assert rows["SCLKA"] == pytest.approx(rows["SCLKB"], rel=0.02)
    assert both.peak_rx_v == pytest.approx(rows["SCLKA"] + rows["SCLKB"], rel=0.02)
    assert both.peak_rx_v == pytest.approx(2 * one.peak_rx_v, rel=0.03)
    assert old.peak_rx_v == pytest.approx(one.peak_rx_v, rel=0.02)
    assert any("coupled bundles" in n for n in both.notes)


def test_a_nearer_aggressor_shields_a_farther_one():
    """Both on one side: the far one couples through the near one, so the
    bundle differs from adding the two pairs independently."""
    both = _noise(sandwich(one_side=True), ["SCLKA", "SCLKB"], couple=True)
    near = _noise(sandwich(one_side=True), ["SCLKA"], couple=True)
    assert both.peak_rx_v > near.peak_rx_v
    rows = {a.aggressor: a.peak_rx_v for a in both.aggressors}
    assert rows["SCLKB"] < rows["SCLKA"]
