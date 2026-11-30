"""2D field solver against closed-form answers (numbers: docs/validation.md)."""
from __future__ import annotations

import pytest

from tysa.solver2d import closed_form as cf
from tysa.solver2d.board_xsec import (
    MICROSTRIP,
    STRIPLINE,
    build_trace_section,
    pair_impedance,
    trace_impedance,
)
from tysa.solver2d.fem import CrossSection, Slab, Strip, solve_capacitance
from tysa.solver2d.lines import solve_lines


def stripline(w, b, er, tand=0.0):
    return CrossSection((Strip("s", -w / 2, w / 2, b / 2, b / 2),), (Slab(0, b, er, tand),),
                        b, 8 * b + w, ground_top=True)


def microstrip(w, h, er, t=0.0):
    top = 60 * max(h, w / 4)
    return CrossSection((Strip("s", -w / 2, w / 2, h, h + t),), (Slab(0, h, er),), top, top + w)


# --- closed forms themselves ---------------------------------------------------

def test_closed_forms_known_values():
    # Hammerstad-Jensen, w = h in air: about 126.4 ohm (textbook value).
    assert cf.microstrip_z0_air(1.0, 1.0) == pytest.approx(126.4, abs=0.1)
    # Cohn: widely separated coupled strips become two lone striplines.
    ze, zo = cf.coupled_stripline_z0(0.5, 20.0, 1.0, 4.0)
    single = cf.stripline_z0(0.5, 1.0, 4.0)
    assert ze == pytest.approx(single, rel=1e-6) and zo == pytest.approx(single, rel=1e-6)
    # Impedance scales as 1 / sqrt(Dk) in a homogeneous dielectric.
    assert cf.stripline_z0(0.5, 1.0, 4.0) == pytest.approx(cf.stripline_z0(0.5, 1.0, 1.0) / 2)


# --- the solver ---------------------------------------------------------------

@pytest.mark.parametrize("wb", [0.2, 1.0])
def test_stripline_matches_cohn(wb):
    p = solve_lines(stripline(wb, 1.0, 4.0))
    assert p.z0() == pytest.approx(cf.stripline_z0(wb, 1.0, 4.0), rel=3e-3)
    assert p.eps_eff() == pytest.approx(4.0, rel=1e-6)       # homogeneous


@pytest.mark.parametrize("w,s", [(0.4, 0.1), (0.2, 0.6)])
def test_coupled_stripline_matches_cohn(w, s):
    xs = CrossSection((Strip("a", -s / 2 - w, -s / 2, 0.5, 0.5),
                       Strip("b", s / 2, s / 2 + w, 0.5, 0.5)),
                      (Slab(0, 1.0, 3.5),), 1.0, 8 + 2 * w + s, ground_top=True)
    p = solve_lines(xs)
    ze, zo = cf.coupled_stripline_z0(w, s, 1.0, 3.5)
    assert p.even_odd() == pytest.approx((ze, zo), rel=3e-3)
    # In a homogeneous dielectric inductive and capacitive coupling are equal,
    # so forward crosstalk vanishes.
    kl, kc = p.coupling()
    assert kl == pytest.approx(kc, rel=5e-3)
    assert abs(p.fext_per_m()) < 1e-3 * kl / 1.5e8


@pytest.mark.parametrize("u,er", [(0.5, 4.3), (2.0, 1.0), (5.0, 10.0)])
def test_microstrip_matches_hammerstad_jensen(u, er):
    p = solve_lines(microstrip(u, 1.0, er))
    assert p.z0() == pytest.approx(cf.microstrip_z0(u, 1.0, er), rel=4e-3)
    assert p.eps_eff() == pytest.approx(cf.microstrip_eps_eff(u, 1.0, er), rel=3e-3)


def test_thick_microstrip_in_air_matches_hj():
    p = solve_lines(microstrip(1.0, 1.0, 1.0, t=0.2))
    assert p.z0() == pytest.approx(cf.microstrip_z0_thick(1.0, 1.0, 0.2, 1.0 + 1e-9), rel=2e-3)


def test_capacitance_matrix_physics():
    xs = CrossSection((Strip("a", -0.6, -0.1, 0.4, 0.43), Strip("b", 0.1, 0.6, 0.4, 0.43)),
                      (Slab(0, 0.3, 4.6), Slab(0.3, 1.0, 3.9)), 1.0, 9.0, ground_top=True)
    c = solve_capacitance(xs)
    C = c.C
    assert C[0, 1] == pytest.approx(C[1, 0], rel=1e-9)        # reciprocity
    assert C[0, 0] > 0 and C[0, 1] < 0
    assert C[0, 0] == pytest.approx(C[1, 1], rel=1e-3)         # mirror symmetry
    assert C[0, 0] + C[0, 1] > 0                               # diagonally dominant


def test_dielectric_loss():
    lossy = solve_capacitance(stripline(0.5, 1.0, 4.0, tand=0.02))
    clean = solve_capacitance(stripline(0.5, 1.0, 4.0))
    # Homogeneous: G / omega = C * tan(delta), C unchanged to first order.
    assert lossy.G_per_omega[0, 0] == pytest.approx(0.02 * clean.C[0, 0], rel=1e-3)
    assert lossy.C[0, 0] == pytest.approx(clean.C[0, 0], rel=1e-3)


def test_delay_in_homogeneous_line():
    p = solve_lines(stripline(0.5, 1.0, 4.0))
    # sqrt(L C) = sqrt(Dk) / c
    assert p.delay_ps_per_mm() == pytest.approx(2.0 / 299792458 * 1e9, rel=1e-3)


# --- board cross-sections -------------------------------------------------------

def test_sandbox_sections(sandbox):
    st = sandbox.stackup
    top = build_trace_section(st, 1, (0.2,))
    assert top.kind == MICROSTRIP and top.refs == ("L2",)
    # The trace sits on the 2.8 mil prepreg; mask over it.
    assert top.height_mm == pytest.approx(2.8 * 0.0254)
    slabs = sorted(top.section.slabs, key=lambda s: s.y0)
    assert slabs[0].er == pytest.approx(4.1) and slabs[-1].er == pytest.approx(3.5)
    inner = build_trace_section(st, 39, (0.2,))
    assert inner.kind == STRIPLINE and inner.refs == ("Top Layer", "L3")
    assert inner.section.ground_top
    assert inner.section.top == pytest.approx((2.8 + 12.6) * 0.0254 + 0.035, rel=1e-3)


def test_sandbox_impedances(sandbox):
    st = sandbox.stackup
    top = trace_impedance(st, 1, 0.1)
    bot = trace_impedance(st, 32, 0.1)
    # The Sandbox stack is symmetric: top and bottom microstrip agree.
    assert top.z0 == pytest.approx(bot.z0, rel=2e-3)
    # A plausible microstrip: between pure-air and pure-substrate values.
    assert 1.0 < top.eps_eff < 4.1
    assert trace_impedance(st, 1, 0.3).z0 < top.z0              # wider is lower
    near = pair_impedance(st, 1, 0.1, 0.1)
    far = pair_impedance(st, 1, 0.1, 0.4)
    assert near.next_coefficient > far.next_coefficient > 0
    assert near.zdiff < 2 * top.z0


def test_section_needs_a_reference():
    from tysa.importers.altium.extract import STACK_PLY_COPPER
    from tysa.stackup import CopperLayer, Ply, Stackup
    ply = Ply("Top", STACK_PLY_COPPER, 0.035, None, None, False, 1, 0.0)
    st = Stackup(plies=(ply,), copper=(CopperLayer(1, "Top", 0, 0.035, 0.0, False, None,
                                                   None, None, None),), notes=())
    with pytest.raises(ValueError, match="single-layer"):
        build_trace_section(st, 1, (0.2,))
