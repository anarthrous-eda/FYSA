"""2D field solver against closed-form answers (numbers: docs/validation.md)."""
from __future__ import annotations

import pytest

from fysa.solver2d import closed_form as cf
from fysa.solver2d.board_xsec import (
    MICROSTRIP,
    STRIPLINE,
    build_trace_section,
    pair_impedance,
    trace_impedance,
)
from fysa.solver2d.fem import CrossSection, Slab, Strip, solve_capacitance
from fysa.solver2d.lines import solve_lines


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
    from fysa.importers.altium.extract import STACK_PLY_COPPER
    from fysa.stackup import CopperLayer, Ply, Stackup
    ply = Ply("Top", STACK_PLY_COPPER, 0.035, None, None, False, 1, 0.0)
    st = Stackup(plies=(ply,), copper=(CopperLayer(1, "Top", 0, 0.035, 0.0, False, None,
                                                   None, None, None),), notes=())
    with pytest.raises(ValueError, match="single-layer"):
        build_trace_section(st, 1, (0.2,))


# --- the field (calculator's field view) -------------------------------------------

def _coupled_microstrip():
    h, w, s, t = 0.2, 0.16, 0.16, 0.035
    top = 60 * h
    return CrossSection((Strip("a", -s / 2 - w, -s / 2, h, h + t),
                         Strip("b", s / 2, s / 2 + w, h, h + t)),
                        (Slab(0, h, 4.3),), top, top + 2 * w + s)


@pytest.mark.parametrize("volts", [(1.0, -1.0), (1.0, 1.0)])
def test_field_energy_matches_capacitance(volts):
    # The field's energy, 1/2 eps0 sum(er |E|^2 area), is 1/2 V^T C V on the
    # same mesh: the field drawn is the one the impedance came from.
    import numpy as np

    from fysa.solver2d.fem import EPS0, solve_field
    xs = _coupled_microstrip()
    cap = solve_capacitance(xs, keep_mesh=True)
    sol = solve_field(xs, volts, mesh=cap.mesh)
    ex, ey = sol.e_field()
    p = sol.xy[sol.tris]
    area = 0.5 * np.abs((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                        - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
    energy = 0.5 * EPS0 * np.sum(sol.er * (ex ** 2 + ey ** 2) * area)
    v = np.array(volts)
    assert energy == pytest.approx(0.5 * v @ cap.C @ v, rel=1e-6)


def test_field_boundaries_and_symmetry():
    import matplotlib.tri as mtri
    import numpy as np

    from fysa.solver2d.fem import solve_field
    xs = _coupled_microstrip()
    sol = solve_field(xs, (1.0, -1.0))
    x, y = sol.xy[:, 0], sol.xy[:, 1]
    a, b = xs.strips
    on_a = (x >= a.x0 - 1e-9) & (x <= a.x1 + 1e-9) & (y >= a.y0 - 1e-9) & (y <= a.y1 + 1e-9)
    on_b = (x >= b.x0 - 1e-9) & (x <= b.x1 + 1e-9) & (y >= b.y0 - 1e-9) & (y <= b.y1 + 1e-9)
    assert np.allclose(sol.phi[on_a], 1.0) and np.allclose(sol.phi[on_b], -1.0)
    assert np.allclose(sol.phi[np.abs(y) < 1e-9], 0.0)
    # Maximum principle: no potential beyond the conductors' own.
    assert sol.phi.max() <= 1.0 + 1e-9 and sol.phi.min() >= -1.0 - 1e-9
    # Odd mode: phi(-x, y) = -phi(x, y), to the mesh's accuracy.
    f = mtri.LinearTriInterpolator(mtri.Triangulation(x, y, sol.tris), sol.phi)
    px = np.array([0.05, 0.3, 0.5, 0.2])
    py = np.array([0.1, 0.25, 0.6, 0.05])
    assert np.allclose(f(px, py), -f(-px, py), atol=0.01)
    # The recovered nodal field is finite everywhere and the same size.
    nex, ney = sol.node_field()
    assert np.all(np.isfinite(nex)) and nex.shape == sol.phi.shape


def test_trace_field_modes(sandbox):
    from fysa.solver2d.board_xsec import EVEN, ODD, trace_field
    st = sandbox.stackup
    ts, sol = trace_field(st, 1, 0.1)
    assert sol.volts == (1.0,) and ts.kind == MICROSTRIP
    ts_o, odd = trace_field(st, 1, 0.1, 0.1, ODD)
    ts_e, even = trace_field(st, 1, 0.1, 0.1, EVEN)
    assert odd.volts == (1.0, -1.0) and even.volts == (1.0, 1.0)
    assert odd.xy is even.xy                    # one mesh serves both drives
    with pytest.raises(ValueError, match="mode"):
        trace_field(st, 1, 0.1, 0.1, "common")


def test_field_plot_draws(sandbox):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure

    from fysa.solver2d.board_xsec import trace_field
    from fysa.viewer.field_plot import draw_field, view_window
    for lid in (1, 39):                         # microstrip, stripline
        ts, sol = trace_field(sandbox.stackup, lid, 0.1, 0.1)
        x0, x1, y0, y1 = view_window(ts)
        assert x0 < ts.section.strips[0].x0 and x1 > ts.section.strips[1].x1 and y0 == 0
        fig = Figure()
        ax = fig.add_subplot()
        img = draw_field(ax, ts, sol, "t")
        assert img.get_array().count() > 0
        assert len(ax.collections) >= 2         # contours and field lines
        fig.canvas.draw()


def test_fit_window_takes_the_panels_shape():
    from fysa.viewer.field_plot import fit_window
    view, region = (-1.0, 1.0, 0.0, 1.0), (-4.0, 4.0, 0.0, 3.0)
    assert fit_window(view, region, 2.0) == view
    assert fit_window(view, region, 6.0) == (-3.0, 3.0, 0.0, 1.0)      # wider, still centred
    assert fit_window(view, region, 20.0) == (-4.0, 4.0, 0.0, 1.0)     # as far as is drawn
    assert fit_window(view, region, 1.0) == (-1.0, 1.0, 0.0, 2.0)      # higher, from the plane
    assert fit_window(view, region, 0.1) == (-1.0, 1.0, 0.0, 3.0)
    assert fit_window(view, (*region[:3], 1.0), 0.5) == view           # a stripline's planes


def test_field_is_drawn_inside_the_solved_area(sandbox):
    import numpy as np
    from matplotlib.figure import Figure

    from fysa.solver2d.board_xsec import trace_field
    from fysa.viewer.field_plot import FieldLayers, draw_field, drawn_region, view_window
    for lid, gap in ((1, None), (1, 0.1), (39, None), (39, 0.1)):
        ts, sol = trace_field(sandbox.stackup, lid, 0.1, gap)
        xs, view, region = ts.section, view_window(ts), drawn_region(ts)
        assert -xs.half_width <= region[0] <= view[0] and view[1] <= region[1] <= xs.half_width
        assert region[2] == view[2] == 0 and view[3] <= region[3] <= xs.top
        layers = FieldLayers()
        draw_field(Figure().add_subplot(), ts, sol, layers=layers)
        for grid in layers.grids:
            # Every sample has a field, except inside the copper.
            assert grid.x[0] >= region[0] - 1e-9 and grid.x[-1] <= region[1] + 1e-9
            assert grid.y[-1] <= region[3] + 1e-9
            assert np.isfinite(grid.values[:, [0, -1]]).all()
            assert np.isfinite(grid.values[[0, -1]]).all()


def test_width_for_impedance(sandbox):
    from fysa.solver2d.board_xsec import trace_impedance, width_for_impedance
    st = sandbox.stackup
    for lid in (1, 39):                                 # microstrip, stripline
        for z in (40.0, 60.0):
            w = width_for_impedance(st, lid, z)
            assert w is not None
            assert trace_impedance(st, lid, w).z0 == pytest.approx(z, abs=0.1)
    assert width_for_impedance(st, 1, 400.0) is None
    assert width_for_impedance(st, 1, 0.5) is None


def test_mirror_striplines_share_a_width(sandbox):
    """Upside down the section is the same, but the solver's mesh is not quite."""
    from fysa.solver2d.board_xsec import width_for_impedance
    from fysa.stackup import build_stackup
    one_dk = {p.name: {"dk": 4.2} for p in sandbox.stackup.plies if p.kind == "dielectric"}
    st = build_stackup(sandbox.extract, one_dk)
    assert width_for_impedance(st, 39, 50.0) == width_for_impedance(st, 40, 50.0)


def test_mask_follows_the_copper_and_the_plot_shows_its_steps():
    from fysa.solver2d.board_xsec import build_trace_section
    from fysa.viewer.field_plot import interfaces
    from scripts.crosscheck_2d import CASES, case_stackup
    st, lid = case_stackup(CASES["ms_mask"])           # 20 um over 35 um copper on 0.1 mm
    lines = interfaces(build_trace_section(st, lid, (0.15,)).section)
    level = {round(y[0], 4) for _x, y in lines if y[0] == y[1]}
    assert {0.1, 0.12, 0.155} <= level                 # laminate, mask on it, mask over the trace
    steps = {round(abs(x[0]), 4) for x, y in lines if y[0] != y[1] and y[1] > 0.12}
    assert min(steps) == 0.095 and len(steps) == 2     # 20 um outside the trace, and the end


def test_ground_beside_a_trace_lowers_its_impedance():
    from fysa.solver2d.board_xsec import trace_impedance
    from scripts.crosscheck_2d import CASES, case_stackup
    st, lid = case_stackup(CASES["ms_thin"])           # 0.16 mm over its plane
    alone = trace_impedance(st, lid, 0.3)
    z = [trace_impedance(st, lid, 0.3, (g, g)).z0 for g in (0.16, 0.32, 0.64)]
    assert z[0] < z[1] < z[2] < alone.z0
    assert z[0] / alone.z0 == pytest.approx(0.943, abs=0.01) and z[2] / alone.z0 > 0.995
    one = trace_impedance(st, lid, 0.3, (0.16, float("inf")))
    assert z[0] < one.z0 < alone.z0
    assert trace_impedance(st, lid, 0.3, (float("inf"), 0.16)).z0 == one.z0
