"""Tests for fysa.sim.loss (synthetic line geometry only)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.sim import loss

C_LIGHT = 299_792_458.0


def test_skin_depth_copper() -> None:
    assert loss.skin_depth(1e9) == pytest.approx(2.09e-6, rel=0.01)
    assert loss.skin_depth(60.0) == pytest.approx(8.5e-3, rel=0.01)
    assert np.isinf(loss.skin_depth(0.0))


def test_dc_resistance() -> None:
    r = loss.conductor_resistance(0.0, 0.1e-3, 35e-6)
    assert float(r) == pytest.approx(4.93, rel=0.01)


def test_resistance_monotonic_and_dc_limit() -> None:
    f = np.logspace(0, 11, 200)
    for h in (None, 0.1e-3):
        r = loss.conductor_resistance(
            f, 0.127e-3, 18e-6, h_m=h, roughness=loss.Hammerstad(1e-6)
        )
        assert np.all(np.diff(r) > 0)
        rdc = loss.dc_resistance(0.127e-3, 18e-6)
        assert r[0] == pytest.approx(rdc, rel=1e-3)
    # High frequency follows sqrt(f).
    r = loss.conductor_resistance(np.array([1e10, 4e10]), 0.127e-3, 18e-6)
    assert r[1] / r[0] == pytest.approx(2.0, rel=0.01)


def test_hammerstad_limits() -> None:
    h = loss.Hammerstad(1e-6)
    assert float(h.factor(1e3)) == pytest.approx(1.0, abs=1e-6)
    assert float(h.factor(0.0)) == 1.0
    assert float(h.factor(1e13)) == pytest.approx(2.0, abs=0.01)


def test_groisse_and_huray_limits() -> None:
    g = loss.Groisse(1e-6)
    assert float(g.factor(1e3)) == pytest.approx(1.0, abs=1e-6)
    assert float(g.factor(1e13)) == pytest.approx(2.0, abs=0.01)
    a = 0.5e-6
    hu = loss.Huray(a, n_per_area_m2=0.5 / (4 * math.pi * a * a))
    assert float(hu.factor(0.0)) == 1.0
    assert float(hu.factor(1e15)) == pytest.approx(1.5, abs=0.01)
    vals = hu.factor(np.logspace(6, 12, 50))
    assert np.all(np.diff(vals) > 0)


def test_djordjevic_sarkar_fit_and_causality() -> None:
    f = np.logspace(0, 13, 300)
    eps = loss.djordjevic_sarkar(f, 4.0, 0.02, f_ref=1e9)
    er = loss.djordjevic_sarkar(1e9, 4.0, 0.02, f_ref=1e9)
    assert er.real == pytest.approx(4.0, abs=1e-6)
    assert -er.imag / er.real == pytest.approx(0.02, abs=1e-6)
    assert np.all(np.diff(eps.real) < 0)
    assert np.all(-eps.imag >= 0)
    assert loss.djordjevic_sarkar(0.0, 4.0, 0.02).imag == 0.0


def _stripline() -> tuple[float, float]:
    """L, C of a 50 ohm line in Dk 4.0."""
    z0, dk = 50.0, 4.0
    v = C_LIGHT / math.sqrt(dk)
    return z0 / v, 1.0 / (z0 * v)


def test_lossless_line_has_no_attenuation() -> None:
    l, c = _stripline()
    f = np.array([0.0, 1e6, 1e9, 1e10])
    a = loss.attenuation_db_per_m(f, 0.0, l, 0.0, c)
    assert np.all(a == 0.0)


def test_dielectric_attenuation_matches_closed_form() -> None:
    # Pozar: alpha_d = pi f sqrt(eps_r) tan(delta) / c for a TEM line.
    l, c = _stripline()
    f = np.array([1e8, 1e9, 1e10])
    g = loss.dielectric_conductance(f, c, 0.02)
    a = loss.attenuation_np_per_m(f, 0.0, l, g, c)
    expected = math.pi * f * 2.0 * 0.02 / C_LIGHT
    np.testing.assert_allclose(a, expected, rtol=1e-3)


def test_rlgc_loss_scaling_and_dc() -> None:
    l, c = _stripline()
    kw = {"width_m": 0.127e-3, "thickness_m": 18e-6, "h_m": 0.15e-3, "dk": 4.0, "df": 0.02}
    f = np.array([0.0, 1e9, 4e9])
    line = loss.line_loss(f, l, c, **kw)
    r, lf, g, cf = line.r, line.l, line.g, line.c
    assert r[0] == pytest.approx(loss.dc_resistance(0.127e-3, 18e-6))
    assert g[0] == 0.0
    assert np.all(lf > l)
    assert np.all(np.diff(lf) < 0)
    assert cf[1] == pytest.approx(c, rel=1e-9)
    cond = line.conductor_db_per_m()
    diel = line.dielectric_db_per_m()
    # Conductor ~ sqrt(f), dielectric ~ f (D-S Df is near flat).
    assert cond[2] / cond[1] == pytest.approx(2.0, rel=0.05)
    assert diel[2] / diel[1] == pytest.approx(4.0, rel=0.05)
    total = line.attenuation_db_per_m()
    np.testing.assert_allclose(total[1:], cond[1:] + diel[1:], rtol=0.02)
    assert np.all(np.isfinite(total))
    il = line.insertion_loss_db(0.1)
    np.testing.assert_allclose(il, total * 0.1)
    # Rough copper adds loss.
    rough = loss.line_loss(f, l, c, roughness=loss.Hammerstad(1.5e-6), **kw)
    assert rough.attenuation_db_per_m()[1] > total[1]


def test_rlgc_constant_df() -> None:
    l, c = _stripline()
    f = np.array([1e9, 2e9])
    r, _, g, cf = loss.rlgc(
        f, l, c, width_m=0.127e-3, thickness_m=18e-6, dk=4.0, df=0.02, wideband=False
    )
    np.testing.assert_allclose(cf, c)
    assert g[1] / g[0] == pytest.approx(2.0)
    assert np.all(r > 0)


#: (width, thickness, height, second height or None) in mm.
_LINES = [(0.127, 0.0356, 0.0688, None), (0.254, 0.0178, 0.127, None),
          (0.127, 0.0178, 0.1514, 0.1514)]


@pytest.mark.parametrize("w, t, h, h2", _LINES)
def test_skin_resistance_matches_the_field_solver(w, t, h, h2) -> None:
    """Wheeler's incremental inductance rule on FYSA's own field solver:
    every copper surface recedes by *n* and the air line's inductance grows."""
    from fysa.solver2d.fem import CrossSection, Slab, Strip
    from fysa.solver2d.lines import solve_lines

    def inductance(n: float) -> float:
        wn, tn, hn = w - 2 * n, t - 2 * n, h + 2 * n
        strip = (Strip("T", -wn / 2, wn / 2, hn, hn + tn),)
        if h2 is None:
            top = 60 * (hn + tn)
            xs = CrossSection(strip, (Slab(0.0, hn, 1.0),), top, top + wn, False)
        else:
            top = hn + tn + h2 + 2 * n
            xs = CrossSection(strip, (Slab(0.0, top, 1.0),), top, 8 * top + wn, True)
        return float(solve_lines(xs).L[0, 0])
    n = 0.05 * t
    per_m = (inductance(n) - inductance(-n)) / (2 * n * 1e-3) / loss.MU0
    want = per_m * float(loss.surface_resistance(1e9))
    got = float(loss.ac_resistance(1e9, w * 1e-3, t * 1e-3, h_m=h * 1e-3,
                                   h2_m=None if h2 is None else h2 * 1e-3))
    assert got == pytest.approx(want, rel=0.05)


def test_planes_and_edge_crowding_raise_the_resistance() -> None:
    even = loss.ac_resistance(1e9, 0.127e-3, 18e-6)
    micro = loss.ac_resistance(1e9, 0.127e-3, 18e-6, h_m=0.07e-3)
    strip = loss.ac_resistance(1e9, 0.127e-3, 18e-6, h_m=0.15e-3, h2_m=0.15e-3)
    assert micro > 1.3 * even and strip > 1.3 * even
    # The two planes of a stripline are interchangeable.
    assert loss.ac_resistance(1e9, 1e-4, 18e-6, h_m=1e-4, h2_m=3e-4) == pytest.approx(
        float(loss.ac_resistance(1e9, 1e-4, 18e-6, h_m=3e-4, h2_m=1e-4)))
