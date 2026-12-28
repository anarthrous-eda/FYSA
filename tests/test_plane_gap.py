"""The plane-gap model (fysa/sim/planegap.py): a trace crossing a slot, a
void or a split in its reference plane.

Three kinds of check: the solver against closed forms (Bethe's circular
hole, the image series, the radial line's low-frequency limit,
and the two solutions against each other); the
geometry read from copper polygons; and the whole chain against stored
openEMS (3D FDTD) results, with the bounds docs/validation.md quotes. The
openEMS files are written by scripts/crosscheck_3d_openems.py and
scripts/plane_gap_openems.py; openEMS is not needed here.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.return_path import SPLIT, VOID, check_segments, plane_gaps, ref_copper_of
from fysa.sim import planegap as pg
from fysa.sim import slotline as sl
from fysa.sim.netgraph import build_graph
from fysa.sim.settings import SimSettings
from scripts import validate_plane_gap as v

MU0 = 4e-7 * math.pi


# --- the solver against closed forms -----------------------------------------------

def _disc(a: float, cell: float) -> np.ndarray:
    n = int(a / cell) + 1
    xs = (np.arange(-n, n) + 0.5) * cell
    gx, gy = np.meshgrid(xs, xs, indexing="ij")
    keep = gx ** 2 + gy ** 2 <= a * a
    return np.column_stack([gx[keep], gy[keep]])


def test_circular_hole_matches_bethe():
    """A small round hole in a uniform field has the magnetic polarisability
    4 a^3 / 3 (Bethe 1944), so under a line current far above it (field
    I / (pi d) on the closed plane) it adds L = mu0 (4 a^3 / 3) / (pi d)^2."""
    a, d = 0.5, 6.0
    ref = MU0 * 1e-3 * (4 * a ** 3 / 3) / (math.pi * d) ** 2
    coarse = pg.aperture_inductance(_disc(a, 0.1), 0.1, width_mm=0.01, d_mm=d)
    fine = pg.aperture_inductance(_disc(a, 0.025), 0.025, width_mm=0.01, d_mm=d)
    assert coarse == pytest.approx(ref, rel=0.05)
    assert fine == pytest.approx(ref, rel=0.015)
    assert coarse < fine < ref            # it converges from below


def test_plate_image_series_and_mode_form_agree():
    for h in (0.1, 1.0):
        lo = pg._plate_images(np.array([0.4999999 * h]), h)[0]
        hi = pg._plate_images(np.array([0.5000001 * h]), h)[0]
        assert abs(lo - hi) < 1e-4 / h
    # No images' effect at the source itself.
    assert pg._plate_images(np.array([0.0]), 1.0)[0] == pytest.approx(0.0, abs=1e-12)


def test_plane_beyond_lowers_inductance_and_a_far_one_does_nothing():
    free = pg.slot_inductance(8.0, 1.0, 0.4, 0.2)
    backed = pg.slot_inductance(8.0, 1.0, 0.4, 0.2, None, 1.0)
    far = pg.slot_inductance(8.0, 1.0, 0.4, 0.2, None, 200.0)
    assert backed < free
    assert far == pytest.approx(free, rel=0.02)


def test_longer_and_wider_slots_have_more_inductance():
    base = pg.slot_inductance(8.0, 1.0, 0.4, 0.2, None, 1.0)
    assert pg.slot_inductance(16.0, 1.0, 0.4, 0.2, None, 1.0) > base
    assert pg.slot_inductance(8.0, 0.5, 0.4, 0.2, None, 1.0) < base
    # A trace further from the plane spreads its return current wider and
    # sees less of the slot's middle.
    assert pg.slot_inductance(8.0, 1.0, 0.4, 1.0, None, 1.0) < base


def test_slot_inductance_converges_with_the_patches():
    def at(cell: float) -> float:
        nx, ny = round(1.0 / cell), round(8.0 / cell)
        gx, gy = np.meshgrid((np.arange(nx) + 0.5) * cell - 0.5,
                             (np.arange(ny) + 0.5) * cell - 4.0, indexing="ij")
        return pg.aperture_inductance(np.column_stack([gx.ravel(), gy.ravel()]), cell,
                                      width_mm=0.4, d_mm=0.2, below_mm=1.0)
    coarse, mid, fine = at(0.25), at(0.125), at(0.0625)
    assert coarse < mid < fine
    assert fine - mid < mid - coarse
    assert mid == pytest.approx(fine, rel=0.015)


def test_return_current_potential():
    y = np.array([-50.0, 0.0, 50.0])
    # Microstrip: all the return current is on the plane (potential +-1/2).
    assert pg.psi_sc(y, 0.2, 0.4) == pytest.approx([-0.5, 0.0, 0.5], abs=3e-3)
    # Stripline a quarter of the way up: three quarters of it.
    assert pg.psi_sc(y, 0.25, 0.1, 1.0) == pytest.approx([-0.375, 0.0, 0.375], abs=1e-6)
    # Planes far apart: the microstrip form.
    yy = np.linspace(-2, 2, 9)
    assert pg.psi_sc(yy, 0.2, 0.4, 400.0) == pytest.approx(pg.psi_sc(yy, 0.2, 0.4), abs=1e-3)


UP = sl.Side(0.2, 4.2, plane=False)
CORE = sl.Side(1.0, 4.2)
TRACE = sl.Port(0.0, 0.4, 0.2)


@pytest.mark.parametrize(("gap", "length", "beyond", "tol"), [
    (1.0, 8.0, 1.0, 0.02), (1.0, 4.0, 1.0, 0.02), (0.5, 12.0, 1.0, 0.02), (1.0, 8.0, None, 0.02),
    (1.0, 30.0, 1.0, 0.02), (2.0, 6.0, 1.0, 0.06)])
def test_slot_line_meets_the_static_solution(gap, length, beyond, tol):
    """Two independent solutions of the same slot: the slot line at low
    frequency, and the aperture's magnetic charge on patches."""
    far = CORE if beyond else sl.Side(0.0, 1.0, plane=False)
    o = sl.Opening(gap, (length / 2, length / 2), (UP, far))
    f = 1e8
    l_h = sl.impedance(o, (TRACE,), np.array([f]))[0, 0, 0].imag / (2 * math.pi * f)
    assert l_h == pytest.approx(pg.slot_inductance(length, gap, 0.4, 0.2, None, beyond), rel=tol)


def test_power_into_the_plane_pair_at_low_frequency():
    """w mu h: twice (the two sides of the cut) the w mu h / 2 that an open
    edge of an endless pair takes, itself twice a radial line's w mu h / 4."""
    o = sl.Opening(1.0, None, (UP, CORE))
    f = np.array([1e8, 1e9])
    z = sl.impedance(o, (TRACE,), f)[:, 0, 0]
    assert z.real == pytest.approx(2 * math.pi * f * MU0 * 1e-3, rel=0.1)
    thin = sl.impedance(sl.Opening(1.0, None, (UP, sl.Side(0.1, 4.2))), (TRACE,), f)[:, 0, 0]
    assert abs(thin[1]) < abs(z[1]) / 3


def test_a_long_slot_with_loss_acts_as_a_split():
    lossy = (sl.Side(0.2, 4.2, 0.1, plane=False), sl.Side(1.0, 4.2, 0.1))
    f = np.array([1e10, 1.5e10])
    a = sl.impedance(sl.Opening(1.0, (30.0, 30.0), lossy), (TRACE,), f)
    b = sl.impedance(sl.Opening(1.0, None, lossy), (TRACE,), f)
    assert a == pytest.approx(b, rel=0.05)


def test_slot_line_is_passive_and_reciprocal():
    ports = (TRACE, sl.Port(1.0, 0.2, 0.2), sl.Port(-2.5, 0.5))
    f = np.linspace(0.2e9, 40e9, 60)
    for ends in (None, (4.0, 6.0)):
        z = sl.impedance(sl.Opening(1.0, ends, (UP, CORE)), ports, f)
        assert np.allclose(z, z.transpose(0, 2, 1))
        assert np.linalg.eigvalsh(z.real).min() > -1e-3 * np.abs(z).max()


def test_capacitance_lost_over_the_opening():
    """Read from openEMS as half the difference of its two inductances."""
    for name in v.CASES:
        r = v.compare(name)
        _f, _a, _b, z0 = v.load(name, r["level"])
        lo = r["openems_l_nh"]
        theirs = (lo[1] - lo[2]) * 1e-9 / (2 * z0 * z0)
        c = v.trace_impedance(v.gap_board(None).stackup, v.L1, 0.4).c_pf_per_mm * 1e-9
        assert r["model"].lost_c(c) == pytest.approx(theirs, abs=0.008e-12), name


def test_half_wave_frequency():
    assert pg.slot_half_wave_hz(8.0, 4.2) == pytest.approx(9.14e9, rel=0.01)


# --- geometry from the copper ---------------------------------------------------------

def _gaps(board):
    run = board.traces[("SIG", v.L1)][0]
    pts = [(p.x, p.y) if hasattr(p, "x") else tuple(p) for p in _run_points(run)]
    return plane_gaps(board, ref_copper_of(board), pts, v.L1, "SIG")


def _run_points(tr):
    from fysa.sim.netgraph import _run_from_trace
    return _run_from_trace(tr).pts


def test_slot_geometry_from_polygons():
    (g,) = _gaps(v.gap_board((1.0, 8.0)))
    assert not g.is_open and g.ref_layer == v.L2
    assert (g.x, g.y) == pytest.approx((0.0, 0.0), abs=1e-6)
    assert g.gap_mm == pytest.approx(1.0)
    assert g.sides_mm == pytest.approx((4.0, 4.0), abs=0.06)
    assert g.nets == ("GND", "GND")
    assert g.d_mm == pytest.approx(0.2) and g.above_mm is None
    assert g.beyond == pytest.approx((1.0, 4.2, 0.0))
    # The patches cover the slot's area.
    assert len(g.cells) * g.cell_mm ** 2 == pytest.approx(8.0, rel=0.02)


def test_offset_slot_and_missing_plane_beyond():
    (g,) = _gaps(v.gap_board((1.0, 8.0), offset_mm=2.0, backing=False))
    assert g.sides_mm == pytest.approx((2.0, 6.0), abs=0.06)
    assert g.beyond is None
    centred = build_graph(v.gap_board((1.0, 8.0)), ["SIG"], gaps=True).gaps[0].model.l_h
    off = build_graph(v.gap_board((1.0, 8.0), offset_mm=2.0), ["SIG"],
                      gaps=True).gaps[0].model.l_h
    unbacked = build_graph(v.gap_board((1.0, 8.0), backing=False), ["SIG"],
                           gaps=True).gaps[0].model.l_h
    assert off < centred < unbacked


def test_split_geometry():
    (g,) = _gaps(v.gap_board((1.0, 0.0)))
    assert g.is_open and g.cells is None and g.sides_mm == (math.inf, math.inf)
    assert g.beyond == pytest.approx((1.0, 4.2, 0.0))
    (g,) = _gaps(v.gap_board((1.0, 0.0), backing=False))
    assert g.is_open and g.beyond is None and not g.why_not


def test_split_between_nets_finds_its_capacitors():
    board = v.gap_board((0.2, 0.0), split_nets=True, backing=False,
                        caps=(("100n", -6.0), ("100n", 3.0)))
    (g,) = _gaps(board)
    assert g.nets == ("GND", "VCC") and not g.why_not
    assert [(c.name, round(c.distance_mm, 2)) for c in g.caps] == [("C2", 3.0), ("C1", 6.0)]
    assert [c.at_mm for c in g.caps] == pytest.approx([3.0, -6.0])
    m = build_graph(board, ["SIG"], gaps=True).gaps[0].model
    z = m.impedance(np.array([1e9]))[0]
    # Each branch: 0.6 nH ESL plus its stretch of gap; the nearer dominates.
    assert 0.6e-9 < z.imag / (2 * math.pi * 1e9) < 2.0e-9
    one = build_graph(v.gap_board((0.2, 0.0), split_nets=True, backing=False,
                                  caps=(("100n", 3.0),)), ["SIG"], gaps=True).gaps[0].model
    assert abs(z) < abs(one.impedance(np.array([1e9]))[0])
    # With the plane beyond as well, less again.
    both = build_graph(v.gap_board((0.2, 0.0), split_nets=True, caps=(("100n", 3.0),)),
                       ["SIG"], gaps=True).gaps[0].model
    assert both.beyond_mm == pytest.approx(1.0) and len(both.caps) == 1
    assert abs(both.impedance(np.array([1e9]))[0]) < abs(one.impedance(np.array([1e9]))[0])


def test_solid_plane_has_no_gap():
    board = v.gap_board(None)
    assert _gaps(board) == []
    assert build_graph(board, ["SIG"], gaps=True).gaps == []


# --- in the circuit ---------------------------------------------------------------------

F = np.array([1e9, 3e9, 5e9])


def test_setting_off_is_the_solid_plane():
    board = v.gap_board((1.0, 8.0))
    _s11, s21, _z = v.fysa_sparams(board, F, gaps=False)
    assert np.abs(s21) == pytest.approx(1.0, abs=1e-6)
    _s11, s21, z = v.fysa_sparams(board, F, gaps=True)
    m = build_graph(board, ["SIG"], gaps=True).gaps[0].model
    # A series impedance, but for the little capacitance taken off beside it.
    assert np.abs(s21) == pytest.approx(np.abs(1 / (1 + m.impedance(F) / (2 * z))), rel=0.02)
    assert SimSettings().plane_gaps is True


def test_split_with_nothing_beyond_is_a_slot_line():
    g = build_graph(v.gap_board((1.0, 0.0), backing=False), ["SIG"], gaps=True)
    (p,) = g.gaps
    z = p.model.impedance(np.array([1e9]))[0]
    # Far worse than with a plane beyond, and it says so.
    assert z.real > 30 and "endless slot line" in p.model.describe()


def test_a_pair_over_a_slot_couples_through_it():
    """Inside a coupled stretch too, whichever way each trace is drawn."""
    from fysa.coupling import run_scan
    from tests.test_coupling import tagged

    def s_of(ends, slot=(1.0, 8.0)):
        board = v.pair_board(slot, pitch_mm=0.5, ends=ends)
        found = run_scan(board, tagged(["P"], ["N"])).pairs
        assert found and found[0].stretches
        return v.export_sparams(
            board, ["P", "N"], [("J1", "1"), ("J3", "1"), ("J2", "1"), ("J4", "1")],
            None, freqs=F, stretches=found[0].stretches,
            settings=SimSettings(losses=False, pads=False)).s
    same = s_of((1, 1))
    for ends in ((1, -1), (-1, 1), (-1, -1)):
        assert s_of(ends) == pytest.approx(same, abs=2e-3)
    solid = s_of((1, 1), None)

    def through(s, odd):
        t, x = s[-1, 1, 0], s[-1, 3, 0]
        return abs(t - x if odd else t + x)
    assert through(solid, True) - through(same, True) < 0.02
    assert through(solid, False) - through(same, False) > 0.1


@pytest.mark.parametrize("name", list(v.PAIR_CASES))
def test_pair_over_an_opening_against_3d(name):
    rows, rms = v.pair_figures(name)
    assert rms < 0.025
    for r in rows:
        assert r["differential S21"][1] == pytest.approx(r["differential S21"][0], abs=0.1)
        assert r["common S21"][1] == pytest.approx(r["common S21"][0], abs=0.4)
        assert r["crosstalk"][1] == pytest.approx(r["crosstalk"][0], abs=1.0)


def test_graph_without_gaps_is_unchanged():
    board = v.gap_board((1.0, 8.0))
    plain = build_graph(board, ["SIG"])
    assert plain.gaps == [] and len(plain.lines) == 1
    with_gap = build_graph(board, ["SIG"], gaps=True)
    assert len(with_gap.gaps) == 1 and len(with_gap.lines) == 2
    assert sum(p.length_mm for p in with_gap.lines) == pytest.approx(plain.lines[0].length_mm)


def test_path_profile_and_tdr_show_the_slot():
    from fysa.sim.tdr import GAP, net_path_profile
    board = v.gap_board((1.0, 8.0))
    on = net_path_profile(board, None, ["SIG"], settings=SimSettings(losses=False, pads=False))
    off = net_path_profile(board, None, ["SIG"],
                           settings=SimSettings(losses=False, pads=False, plane_gaps=False))
    assert on is not None and off is not None
    # The crossing is not a section, the path's length is unchanged, and
    # the notes name it with its value.
    assert all(s.kind != GAP for s in on.sections)
    assert on.length_mm == pytest.approx(off.length_mm) == pytest.approx(12.0)
    assert any("1.23 nH in series" in n for n in on.notes)
    # An inductive bump in the TDR where there was none.
    z0 = on.sections[0].z
    assert off.tdr_range[1] < z0 + 0.5
    assert on.tdr_range[1] > z0 + 5.0


def test_issue_text_carries_the_modelled_value():
    from fysa.coupling import Seg
    for slot, kind, text in (((1.0, 8.0), VOID, "modelled as 1.23 nH in series, +12.5 ps"),
                             ((1.0, 0.0), VOID, "modelled through the plane 1.00 mm beyond")):
        board = v.gap_board(slot)
        seg = Seg("SIG", "SIG", v.L1, -6.0, 0.0, 6.0, 0.0, 0.4)
        issues = check_segments(board, board.copper_shapes, [seg])
        (i,) = [i for i in issues if i.kind == kind]
        assert text in i.detail and i.gap is not None


def test_narrow_clearance_between_nets_is_a_split_crossing():
    """A 0.2 mm clearance between two pours is narrower than a void, and
    was reported as nothing."""
    from fysa.coupling import Seg
    board = v.gap_board((0.2, 0.0), split_nets=True)
    seg = Seg("SIG", "SIG", v.L1, -6.0, 0.0, 6.0, 0.0, 0.4)
    issues = check_segments(board, board.copper_shapes, [seg])
    (i,) = [i for i in issues if i.kind == SPLIT]
    assert "GND to VCC" in i.detail and "modelled through the plane" in i.detail


def test_what_if_gets_an_inductor():
    from fysa.prelayout.from_board import _build_pieces, _Builder
    from fysa.sim.models import ModelSet
    board = v.gap_board((1.0, 8.0))
    g = build_graph(board, ["SIG"], gaps=True)
    bld = _Builder(board, None, SimSettings(), ModelSet())
    _build_pieces(bld, g)
    (ind,) = [b for b in bld.topo.blocks if b.type == "inductor"]
    assert ind.p("l_nh") == pytest.approx(g.gaps[0].model.l_h * 1e9, abs=1e-3)
    assert ind.p("r_ohm") == 0.0
    assert sum(b.type == "tline" for b in bld.topo.blocks) == 2
    assert any("1.23 nH" in n for n in bld.notes)


def _stripline_board(split: bool):
    """A trace on L2 between L1 (with a slot, or split right across) and a
    solid L3."""
    from fysa.importers.altium.extract import Pt2D, RawRegion
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = v.stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    d.track("SIG", (-6.0, 0.0), (6.0, 0.0), width=0.2, layer=v.L2)
    gnd = d.net("GND")

    def region(lid, x0, x1, holes=()):
        box = (Pt2D(x0, -7.0), Pt2D(x1, -7.0), Pt2D(x1, 7.0), Pt2D(x0, 7.0))
        d.regions.append(RawRegion(outline=box, holes=holes, layer_id=lid, net_index=gnd,
                                   kind=0, is_polygon_outline=False, is_keepout=False,
                                   is_board_cutout=False))
    if split:
        region(v.L1, -12.0, -0.5)
        region(v.L1, 0.5, 12.0)
    else:
        region(v.L1, -12.0, 12.0, ((Pt2D(-0.5, -4.0), Pt2D(0.5, -4.0), Pt2D(0.5, 4.0),
                                    Pt2D(-0.5, 4.0)),))
    region(v.L3, -12.0, 12.0)
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def test_stripline_slot_and_split():
    """A trace between two planes: a slot in one of them has less effect
    than under a microstrip the same height above it (part of the return
    current is on the other plane)."""
    micro = pg.slot_inductance(8.0, 1.0, 0.2, 0.2)
    strip = pg.slot_inductance(8.0, 1.0, 0.2, 0.2, 0.6)
    assert 0 < strip < micro
    from fysa.return_path import gap_model
    board = _stripline_board(split=False)
    (g,) = plane_gaps(board, ref_copper_of(board), [(-6.0, 0.0), (6.0, 0.0)], v.L2, "SIG")
    assert g.ref_layer == v.L1 and not g.is_open and g.beyond is None
    assert g.d_mm == pytest.approx(0.2)
    assert g.above_mm == pytest.approx(0.2 + 1.0 + v.geo.FYSA_COPPER_MM)
    assert 0 < gap_model(g, 0.2).l_h < pg.slot_inductance(8.0, 1.0, 0.2, 0.2)
    board = _stripline_board(split=True)
    (g,) = plane_gaps(board, ref_copper_of(board), [(-6.0, 0.0), (6.0, 0.0)], v.L2, "SIG")
    m = gap_model(g, 0.2)
    assert g.is_open and m.modelled
    # The whole plane on the other side carries the return: far less than
    # the same split under a microstrip.
    (p,) = build_graph(v.gap_board((1.0, 0.0), backing=False), ["SIG"], gaps=True).gaps
    assert abs(m.impedance(np.array([1e9]))[0]) < 0.7 * abs(p.model.impedance(np.array([1e9]))[0])


# --- against openEMS -------------------------------------------------------------------

def _row(r: dict, f_ghz: float) -> dict:
    return next(x for x in r["rows"] if x["f_ghz"] == f_ghz)


@pytest.mark.parametrize("name", v.CASES)
def test_openings_against_openems(name):
    """Through a slot's resonance and for a split; the lumped inductance this
    replaced was 0.88 dB out at 5 GHz and 3.45 dB at 10 GHz for ``slot``."""
    r = v.compare(name)
    assert r is not None
    assert r["fysa_l_nh"][0] == pytest.approx(r["openems_l_nh"][0], rel=0.03)
    assert r["fysa_delay_ps"] == pytest.approx(r["openems_delay_ps"], abs=0.4)
    for f, tol in ((1.0, 0.03), (2.0, 0.05), (3.0, 0.08), (5.0, 0.12), (10.0, 0.35)):
        row = _row(r, f)
        assert row["fysa_s21_db"] == pytest.approx(row["openems_s21_db"], abs=tol), f
        assert row["fysa_s11_db"] == pytest.approx(row["openems_s11_db"], abs=1.2), f


def test_openems_meshes_agree_on_the_slot_and_split():
    for name in ("slot", "split"):
        sp = v.mesh_spread(name)
        assert len(sp["l_nh"]) == 3
        assert max(sp["l_nh"]) - min(sp["l_nh"]) < 0.01
        assert max(sp["delay_ps"]) - min(sp["delay_ps"]) < 0.06
        assert max(sp["s21_10"]) - min(sp["s21_10"]) < 0.03


@pytest.mark.parametrize("scope", ["whole", "path", "segments"])
def test_every_what_if_extraction_keeps_slots_and_via_pads(scope):
    """A cut or a pin path runs through the slot's inductor, not up to it."""
    from fysa.prelayout.from_board import topology_from_selection
    from fysa.prelayout.run import simulate
    from fysa.trace_props import net_segments
    from tests.via_boards import via_board

    def send(board, s):
        kw = {"path": {"pins": [("J1", "1"), ("J2", "1")]}, "whole": {},
              "segments": {"segments": net_segments(board, "SIG")}}[scope]
        if scope == "path" and ("J1", "1") not in build_graph(board, ["SIG"]).pins:
            kw = {"pins": [("U1", "1"), ("U2", "1")]}
        t = topology_from_selection(board, None, ["SIG"], scope=scope, settings=s, **kw)
        assert not t.problems() and not simulate(t).cases[0].error
        return [b.type for b in t.blocks]
    slot = v.gap_board((1.0, 8.0))
    kinds = send(slot, SimSettings(pads=False))
    assert kinds.count("inductor") == 1 and kinds.count("tline") == 2
    assert "inductor" not in send(slot, SimSettings(plane_gaps=False))
    via = via_board([0.2, 1.0, 0.2], {2: 1.0, 3: 1.0})
    assert send(via, SimSettings(via_fields=False, via_pads=True)).count("capacitor") == 4
    assert "capacitor" not in send(via, SimSettings())
