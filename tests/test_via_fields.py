"""The via from the fields round it (fysa.sim.viafields)."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from fysa.sim import viafields as vf
from fysa.sim.netgraph import ViaOptions, build_graph
from fysa.sim.settings import SimSettings
from scripts import crosscheck_3d as cc
from scripts import validate_via_fields as v

geo = cc.geo
MU0 = 4e-7 * math.pi


def cavity(x=0.0, y=0.0, returns=(), h=1.0, r=0.15) -> vf.Cavity:
    return vf.Cavity((2, 3), h, 4.2, x, y, r, tuple(returns))


def test_one_return_via_is_a_little_less_than_a_pair_of_wires():
    """A barrel and one return via of its radius have at most the inductance
    of a two-wire line, mu0 h / pi ln(d / r). It is less by the share of the
    current that returns through the planes themselves, which shrinks only as
    the logarithm of the frequency."""
    wires = MU0 * 1e-3 / math.pi * math.log(2.0 / 0.15)
    share = [vf.cavity_impedance(np.array([f]), [cavity(returns=[(0.0, 2.0, 0.15)])])[
        0, 0, 0].imag / (2 * math.pi * f) / wires for f in (1e9, 1e7, 1e3)]
    assert 0.75 < share[0] < share[1] < share[2] < 1.0 and share[2] > 0.92


def test_a_ring_of_return_vias_is_a_coaxial_line():
    n, d, r = 24, 2.0, 0.1
    ring = [(d * math.cos(a), d * math.sin(a), r) for a in 2 * np.pi * np.arange(n) / n]
    z = vf.cavity_impedance(np.array([1e7]), [cavity(returns=ring)])[0, 0, 0]
    # The ring's own share: that of a cage of n wires, ln(d / (n r)) / n.
    want = MU0 * 1e-3 / (2 * math.pi) * (math.log(d / 0.15) + math.log(d / (n * r)) / n)
    assert z.imag / (2 * math.pi * 1e7) == pytest.approx(want, rel=2e-3)


def test_a_pair_is_its_own_return():
    """Driven oppositely, two barrels need no return via."""
    l_h = vf.cavity_inductance_h(cavity(), cavity(x=1.0))
    assert l_h == pytest.approx(MU0 * 1e-3 / (2 * math.pi) * math.log(1.0 / 0.15), rel=5e-3)
    assert vf.cavity_inductance_h(cavity()) > 2 * l_h


def test_the_charge_adds_up_to_the_vias_capacitance():
    from fysa.solver2d.axisym import axisym_capacitance_pf
    shape = vf.ViaShape(0.3, 0.6, 0.0, 1.4, 0.0, 1.4, ((-0.01, 0.02), (1.41, 0.02)),
                        ((0.2, 0.02, 0.5), (1.2, 0.02, 0.5)), 4.2)
    z, q, pads = vf.via_charges(shape)
    whole = axisym_capacitance_pf(
        [(0, 0.15, 0, 1.4), (0, 0.3, -0.02, 0), (0, 0.3, 1.4, 1.42)],
        [(0.5, 4, 0.19, 0.21), (0.5, 4, 1.19, 1.21)], r_max=4, z_lo=-2, z_hi=3.4,
        slabs=[(0, 1.4, 4.2)])
    assert q.sum() + sum(pads) == pytest.approx(whole, rel=0.01)
    assert pads[0] == pytest.approx(pads[1], rel=0.02) and len(z) == len(q)


#: RMS error of S11 and S21 to 20 GHz (of a pair: differential) against the
#: 3D solve, at most. docs/validation.md has the figures.
WORST = {("small", "via_through"): (0.03, 0.03), ("thick core", "via_through"): (0.03, 0.05),
         ("base", "via_through"): (0.06, 0.03), ("far returns", "via_through"): (0.05, 0.06),
         ("thin core", "via_through"): (0.05, 0.05), ("wide antipad", "via_through"): (0.11, 0.09)}


@pytest.mark.parametrize(("name", "kind"), v.cases())
def test_against_the_3d_solve(name, kind):
    s11, s21 = v.errors(name, kind)
    most = WORST.get((name, kind), (0.16, 0.14))
    assert s11 < most[0] and s21 < most[1], (s11, s21)
    if name in v.SHAPES and (name, kind) != ("thin core", "via_stub"):
        assert s11 < v.errors(name, kind, replace(v.SETTINGS, via_fields=False))[0]


def test_without_a_return_via_power_goes_into_the_planes():
    """As in the 3D run of the same via (0.20 to 0.30 of it at 10 GHz)."""
    s11, s21, _via = cc.fysa_sparams(cc.geo.STRUCTURES["via_through_noreturn"], np.array([10e9]))
    assert 0.2 < 1 - abs(s11[0]) ** 2 - abs(s21[0]) ** 2 < 0.35


def test_a_via_that_joins_only_one_plane_is_no_return():
    b = cc.fysa_board(geo.STRUCTURES["via_through"])
    near = build_graph(b, ["SIG"]).vias[0]["z0"]
    b.extract = replace(b.extract, vias=tuple(
        w if b.net_name(w.net_index) == "SIG" else replace(w, layer_end=2) for w in b.extract.vias))
    b.__dict__.pop("_plane_joins", None)
    assert build_graph(b, ["SIG"]).vias[0]["z0"] > 1.2 * near


def test_the_setting_goes_back_to_the_coaxial_line():
    b = cc.fysa_board(geo.STRUCTURES["via_stub"])
    on = build_graph(b, ["SIG"])
    off = build_graph(b, ["SIG"], via_options=ViaOptions.from_settings(
        SimSettings(via_fields=False)))
    assert on.vias[0]["fields"] and all(p.parts for p in on.barrels)
    assert not off.vias[0]["fields"] and not any(p.parts for p in off.barrels)
    # Its first resonance is that of the 3D run (20.8 GHz) within a tenth.
    clean = build_graph(b, ["SIG"], via_options=ViaOptions(unused_pads=False)).vias[0]
    assert clean["stub_res_hz"] / 1e9 == pytest.approx(20.8, rel=0.1)
    assert off.vias[0]["stub_res_hz"] / 1e9 == pytest.approx(26.0, abs=0.3)
