"""Via pad capacitance: the axisymmetric solver against closed forms, the pad
model against a solve of the whole via, and the pads in the net graph, the
circuit, the path profile and the What-if export."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim import viapad
from fysa.sim.netgraph import ViaOptions, build_graph
from fysa.sim.settings import SimSettings
from fysa.sim.viapad import (
    PadGeometry,
    coax_pf_per_mm,
    johnson_graham_via_pf,
    pad_capacitance_pf,
)
from fysa.solver2d.axisym import axisym_capacitance_pf

from .via_boards import COPPER_MM, via_board

EPS0_PF_MM = 8.8541878128e-3
C0 = 299_792_458.0

# The reference via of docs/validation.md: a 1.67 mm four-layer board (0.2 mm
# to each plane, Dk 4.3), 0.3 mm drill, 0.6 mm pads, 0.9 mm holes in the two
# planes.
GAPS = [0.2, 1.13, 0.2]
PLANES = {2: 0.9, 3: 0.9}
DK, DRILL, PAD, HOLE = 4.3, 0.3, 0.6, 0.9


# --- the axisymmetric solver against closed forms ------------------------------------

def test_axisymmetric_coax_matches_the_closed_form():
    # 2 pi eps L / ln(b / a): the field is purely radial.
    a, b, length = 0.15, 0.45, 1.0
    c = axisym_capacitance_pf([(0, a, 0, length)], [(b, b + 0.1, 0, length)], r_max=b + 0.1,
                              z_lo=0, z_hi=length, slabs=[(0, length, 4.0)])
    assert c == pytest.approx(2 * math.pi * EPS0_PF_MM * 4.0 * length / math.log(b / a),
                              rel=1e-3)


def test_axisymmetric_coax_with_two_dielectrics_in_parallel():
    a, b = 0.2, 0.8
    c = axisym_capacitance_pf([(0, a, 0, 1.0)], [(b, b + 0.1, 0, 1.0)], r_max=b + 0.1,
                              z_lo=0, z_hi=1.0, slabs=[(0, 0.4, 2.0), (0.4, 1.0, 6.0)])
    exact = 2 * math.pi * EPS0_PF_MM * (2.0 * 0.4 + 6.0 * 0.6) / math.log(b / a)
    assert c == pytest.approx(exact, rel=1e-3)


def test_axisymmetric_parallel_plates_disc_and_ring():
    # eps A / d with a uniform field: a disc (A = pi R^2) and a ring, which
    # only comes out right with the radius weighting.
    d, er = 0.1, 4.0
    disc = axisym_capacitance_pf([(0, 5.0, d, d + 0.05)], [(0, 5.0, -0.05, 0)], r_max=5.0,
                                 z_lo=-0.05, z_hi=d + 0.05, slabs=[(0, d, er)])
    assert disc == pytest.approx(EPS0_PF_MM * er * math.pi * 25.0 / d, rel=1e-6)
    # A ring between r = 2 and r = 5 only (the box starts at r = 0 but the
    # plates do not): fringing at the inner edge adds a little.
    ring = axisym_capacitance_pf([(2.0, 5.0, d, d + 0.05)], [(2.0, 5.0, -0.05, 0)], r_max=5.0,
                                 z_lo=-0.05, z_hi=d + 0.05, slabs=[(-0.05, d + 0.05, er)])
    plates = EPS0_PF_MM * er * math.pi * (25.0 - 4.0) / d
    assert plates < ring < plates * 1.02


def test_axisymmetric_isolated_disc():
    # A thin disc of radius a alone in space: C = 8 eps0 a (W. R. Smythe,
    # Static and Dynamic Electricity, 3rd ed. 1968, sect. 5.03; the section
    # number is from memory). Here it sits
    # in a grounded can 60 radii away, which adds about C / (4 pi eps0 * 60 a)
    # = 1 %, and is 1 % of its radius thick, which adds a little more.
    a, far = 1.0, 60.0
    c = axisym_capacitance_pf(
        [(0, a, -0.005, 0.005)],
        [(far, far + 1, -far, far), (0, far, far, far + 1), (0, far, -far - 1, -far)],
        r_max=far + 1, z_lo=-far - 1, z_hi=far + 1)
    assert c == pytest.approx(8 * EPS0_PF_MM * a, rel=0.03)
    assert c > 8 * EPS0_PF_MM * a


# --- the pad model ------------------------------------------------------------------------

def _pad(**kw) -> PadGeometry:
    base = {"drill_mm": DRILL, "pad_mm": PAD, "thickness_mm": COPPER_MM, "dk": DK,
            "barrel_up": False, "barrel_down": True}
    return PadGeometry(**{**base, **kw})


def test_a_pad_with_nothing_to_face_or_no_wider_than_the_hole_adds_nothing():
    assert pad_capacitance_pf(_pad()) == 0.0
    assert pad_capacitance_pf(_pad(pad_mm=DRILL, plane_below=(0.2, HOLE))) == 0.0


def test_a_wide_pad_close_over_a_solid_plane_is_a_parallel_plate():
    # A blind via's end pad whose face is 0.05 mm over an unbroken plane:
    # eps * area of the annulus round the barrel / gap, plus the fringe at
    # its edge. (Plane distances are from the pad's mid-plane.)
    rp, a, gap = 1.0, 0.15, 0.05
    c = pad_capacitance_pf(_pad(pad_mm=2 * rp, barrel_up=True, barrel_down=False,
                                plane_below=(gap + COPPER_MM / 2, 0.0)))
    plates = EPS0_PF_MM * DK * math.pi * (rp * rp - a * a) / gap
    assert plates < c < plates * 1.10


def test_pad_capacitance_falls_with_distance_and_with_the_hole():
    near = pad_capacitance_pf(_pad(plane_below=(0.1, HOLE)))
    far = pad_capacitance_pf(_pad(plane_below=(0.3, HOLE)))
    wide = pad_capacitance_pf(_pad(plane_below=(0.1, 1.5)))
    assert near > far > 0 and near > wide > 0


def test_the_open_cut_and_the_mesh_tolerance_do_not_move_the_answer():
    g = _pad(plane_below=(0.2, HOLE), face_above_mm=-COPPER_MM / 2, face_below_mm=1.6)
    ref = pad_capacitance_pf(g)
    assert pad_capacitance_pf(g, open_margin_mm=3.0) == pytest.approx(ref, rel=0.01)
    assert pad_capacitance_pf(g, tol=5e-4) == pytest.approx(ref, rel=0.01)


def test_awkward_pads_still_solve():
    # A plane almost touching the pad with a hole of the pad's size and
    # copper on the pad's own layer (this one crashed the mesher while hole
    # points were passed to it), and a pad between a solid plane and a holed
    # one with nothing of the barrel either side.
    a = PadGeometry(0.1, 0.3, 0.07, 4.3, True, True, plane_above=(0.03, 0.3),
                    plane_below=(1.5, 0.3), coplanar_mm=0.6, face_below_mm=0.3)
    b = PadGeometry(0.3, 0.5, 0.012, 3.0, False, False, plane_above=(0.1, 0.7),
                    plane_below=(0.05, 0.0), coplanar_mm=0.501, face_above_mm=0.3,
                    face_below_mm=0.3)
    for g in (a, b):
        assert 0.0 < pad_capacitance_pf(g) < 1.0


def _whole_via_pf(pads: list[float]) -> float:
    """The static capacitance of the whole reference via to its two planes,
    with pads at the mid-heights *pads* (mm from the top copper's top)."""
    t, a = COPPER_MM, DRILL / 2
    mids = [t / 2, t + GAPS[0] + t / 2, 2 * t + GAPS[0] + GAPS[1] + t / 2,
            3 * t + sum(GAPS) + t / 2]
    sig = [(0.0, a, 0.0, mids[-1] + t / 2), *[(0.0, PAD / 2, z - t / 2, z + t / 2) for z in pads]]
    gnd = [(HOLE / 2, 3.0, z - t / 2, z + t / 2) for z in mids[1:3]]
    return axisym_capacitance_pf(sig, gnd, r_max=3.0, z_lo=-1.5, z_hi=mids[-1] + 1.5,
                                 slabs=[(t, mids[-1] - t / 2, DK)])


@pytest.fixture(scope="module")
def reference_via():
    """The reference via through FYSA, pads on: ``{layer: pF}`` and the via."""
    g = build_graph(via_board(GAPS, PLANES), ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    return dict(g.vias[0]["pads"]), g.vias[0]


def test_each_pad_alone_matches_a_solve_of_the_whole_via(reference_via):
    # The pad model solves each pad with its nearest planes only. Against
    # the whole via (barrel, both planes, air above and below) with that one
    # pad added, it is within 8 %.
    pads, _v = reference_via
    t = COPPER_MM
    bare = _whole_via_pf([])
    top = _whole_via_pf([t / 2]) - bare
    inner = _whole_via_pf([t + GAPS[0] + t / 2]) - bare
    assert pads[1] == pytest.approx(0.0253, abs=0.001) and pads[2] == pytest.approx(0.0448,
                                                                                    abs=0.001)
    assert pads[1] == pytest.approx(top, rel=0.05)
    assert pads[2] == pytest.approx(inner, rel=0.08)
    assert pads[32] == pytest.approx(pads[1], rel=0.01)
    assert pads[3] == pytest.approx(pads[2], rel=0.01)


def test_the_whole_via_against_the_coaxial_barrel_with_and_without_pads(reference_via):
    # What docs/validation.md says about the totals. Solved whole: 0.284 pF
    # bare, 0.414 pF with its four pads. FYSA's coaxial barrel alone is
    # 0.356 pF: 25 % over the bare barrel (its outer wall stands in for two
    # planes only) and 14 % under the via with pads. With the pads added it
    # is 0.496 pF, 20 % over. The pads together are 8 % over the solved
    # difference (each is solved without its neighbours).
    pads, v = reference_via
    t = COPPER_MM
    mids = [t / 2, t + GAPS[0] + t / 2, 2 * t + GAPS[0] + GAPS[1] + t / 2,
            3 * t + sum(GAPS) + t / 2]
    bare, whole = _whole_via_pf([]), _whole_via_pf(mids)
    coax = coax_pf_per_mm(DK, v["antipad_mm"], DRILL) * (mids[-1] - mids[0])
    assert bare == pytest.approx(0.284, abs=0.003) and whole == pytest.approx(0.414, abs=0.004)
    assert coax == pytest.approx(0.356, abs=0.002)
    assert sum(pads.values()) == pytest.approx(0.140, abs=0.002)
    assert sum(pads.values()) / (whole - bare) == pytest.approx(1.08, abs=0.03)
    assert coax / bare == pytest.approx(1.25, abs=0.02)
    assert coax / whole == pytest.approx(0.86, abs=0.02)
    assert (coax + sum(pads.values())) / whole == pytest.approx(1.20, abs=0.03)


def test_textbook_order_of_magnitude(reference_via):
    # A through via is a few tenths of a picofarad and about 10 ps (the
    # internal review's figure from E. Bogatin, Signal and Power Integrity -
    # Simplified, 3rd ed., ch. 8, is about 0.4 pF and 9 ps; the book was not
    # opened to check its geometry, so this is an order-of-magnitude check on
    # the reference via above, nothing more).
    _pads, v = reference_via
    length_mm = 3 * COPPER_MM + sum(GAPS)
    barrel = coax_pf_per_mm(DK, v["antipad_mm"], DRILL) * length_mm
    total = barrel + v["pad_c_pf"]
    assert 0.2 < barrel < 0.8 and 0.2 < total < 0.8
    assert total == pytest.approx(0.50, abs=0.01)
    delay_ps = length_mm * 1e-3 * math.sqrt(DK) / C0 * 1e12
    assert delay_ps == pytest.approx(11.3, abs=0.1)
    # Johnson and Graham's formula for the same via, for scale: 0.80 pF.
    assert johnson_graham_via_pf(DK, length_mm + COPPER_MM, PAD, HOLE) == pytest.approx(
        0.80, abs=0.01)


def test_johnson_graham_constant_is_the_coaxial_one():
    # 1.41 pF per inch is 2 pi eps0 over one inch; the formula is the coax
    # of the pad in the clearance hole with ln(D2 / D1) taken as (D2 - D1) / D1.
    assert 2 * math.pi * EPS0_PF_MM * 25.4 == pytest.approx(1.41, abs=0.005)
    jg = johnson_graham_via_pf(4.0, 25.4, 1.0, 1.05)
    assert jg == pytest.approx(coax_pf_per_mm(4.0, 1.05, 1.0) * 25.4, rel=0.03)


# --- in the net graph --------------------------------------------------------------------

def test_pads_are_off_by_default_and_the_barrel_is_unchanged(reference_via):
    assert SimSettings().via_pads is False and ViaOptions().pads is False
    off = build_graph(via_board(GAPS, PLANES), ["SIG"], via_options=ViaOptions(fields=False))
    assert off.pad_caps == [] and off.vias[0]["pad_c_pf"] == 0
    assert off.vias[0]["z0_pads"] == pytest.approx(off.vias[0]["z0"])
    assert all(p.pad_c_pf == 0 and p.z_apparent == p.z0 for p in off.barrels)
    _pads, on = reference_via
    assert on["z0"] == pytest.approx(off.vias[0]["z0"])            # the barrel itself
    assert on["z0"] == pytest.approx(60 / math.sqrt(DK) * math.log(HOLE / DRILL), rel=1e-3)


def test_pads_sit_on_their_layers_of_the_barrel(reference_via):
    pads, v = reference_via
    g = build_graph(via_board(GAPS, PLANES), ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    assert [p.layer_id for p in g.pad_caps] == [1, 2, 3, 32]
    assert all(g.node_xy[p.node][2] == p.layer_id for p in g.pad_caps)
    # The barrel is split at each pad, and every pad's capacitance is counted
    # once in the pieces' shares.
    assert len(g.barrels) == 3 and not any(p.stub for p in g.barrels)
    assert sum(p.pad_c_pf for p in g.barrels) == pytest.approx(sum(pads.values()))
    # The via as one short line with its pads: sqrt(L / (C + C pads)).
    length_m = (3 * COPPER_MM + sum(GAPS)) * 1e-3
    delay = length_m * math.sqrt(DK) / C0
    c_barrel = delay / v["z0"]
    assert v["z0_pads"] == pytest.approx(
        v["z0"] / math.sqrt(1 + v["pad_c_pf"] * 1e-12 / c_barrel), rel=1e-6)
    assert v["z0_pads"] == pytest.approx(26.9, abs=0.2) and v["z0"] == pytest.approx(31.8,
                                                                                    abs=0.1)


def test_unused_pads_can_be_left_out_and_cleared_layers_have_none():
    kept = build_graph(via_board(GAPS, PLANES), ["SIG"],
                       via_options=ViaOptions(fields=False, pads=True, unused_pads=False))
    assert [p.layer_id for p in kept.pad_caps] == [1, 32]
    # A via whose importer says layer 2 has no pad (KiCad's remove unused
    # layers, an Allegro plane it does not join).
    cleared = build_graph(via_board(GAPS, PLANES, unconnected_layer_ids=(2,)), ["SIG"],
                          via_options=ViaOptions(fields=False, pads=True))
    assert [p.layer_id for p in cleared.pad_caps] == [1, 3, 32]


def test_no_copper_or_no_planes_means_no_pad_capacitance():
    bare = build_graph(via_board(GAPS, PLANES, copper=False), ["SIG"],
                       via_options=ViaOptions(fields=False, pads=True))
    assert bare.pad_caps == []
    none = build_graph(via_board(GAPS, {}), ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    assert none.pad_caps == []


# --- in the circuit, the path and the What-if export --------------------------------------

def _delay_ps(board, settings: SimSettings) -> np.ndarray:
    from fysa.sim.channel import export_sparams
    f = np.array([20e6, 50e6])
    n = export_sparams(board, ["SIG"], [("U1", "1"), ("U2", "1")], None, freqs=f,
                       settings=settings)
    return -np.unwrap(np.angle(n.s[:, 1, 0])) / (2 * np.pi * f) * 1e12


def test_pads_add_their_capacitance_to_the_circuit(reference_via):
    # Well below its first resonance a lossless path between two resistors
    # R delays by (L / R + C R) / 2, so capacitance dC adds dC * R / 2:
    # 0.140 pF * 25 ohm = 3.5 ps here, in the S-parameters FYSA exports.
    _pads, v = reference_via
    board = via_board(GAPS, PLANES)
    off = _delay_ps(board, SimSettings(losses=False, via_fields=False))
    on = _delay_ps(board, SimSettings(losses=False, via_fields=False, via_pads=True))
    assert (on - off) == pytest.approx(v["pad_c_pf"] * 25.0, rel=0.01)
    assert (on - off)[0] == pytest.approx(3.5, abs=0.05)


def test_pads_lower_the_vias_impedance_and_add_delay_in_the_path_profile(reference_via):
    from fysa.sim.tdr import net_path_profile
    _pads, v = reference_via
    board = via_board(GAPS, PLANES)

    def via_section(on: bool):
        proj = ProjectFile()
        proj.sim_settings = {"via_fields": False, "via_pads": on}
        prof = net_path_profile(board, proj, ["SIG"], with_tdr=False)
        assert prof is not None
        secs = [s for s in prof.sections if s.kind == "via"]
        return (sum(s.delay_s for s in secs),
                sum(s.z * s.delay_s for s in secs) / sum(s.delay_s for s in secs))

    d_off, z_off = via_section(False)
    d_on, z_on = via_section(True)
    assert z_off == pytest.approx(v["z0"])
    length_m = (3 * COPPER_MM + sum(GAPS)) * 1e-3
    assert d_off == pytest.approx(length_m * math.sqrt(DK) / C0)
    # Each piece is sqrt(1 + C pads / C barrel) slower and as much lower.
    assert d_on > d_off and z_on < z_off
    assert d_on * 1e12 == pytest.approx(13.3, abs=0.1) and d_off * 1e12 == pytest.approx(
        11.3, abs=0.1)
    # To first order the added delay is C pads * Z0 / 2.
    assert (d_on - d_off) == pytest.approx(v["pad_c_pf"] * 1e-12 * v["z0"] / 2, rel=0.15)


def test_pads_are_capacitors_in_the_what_if_topology(reference_via):
    from fysa.prelayout.from_board import net_topology
    pads, _v = reference_via
    board = via_board(GAPS, PLANES)
    proj = ProjectFile()
    proj.set_pin_role("U1", "1", "driver")
    proj.set_pin_role("U2", "1", "receiver")
    proj.sim_settings = {"via_fields": False}
    off, _ = net_topology(board, proj, "SIG")
    assert not [b for b in off.blocks if b.id.startswith("C_VIA_PAD")]
    proj.sim_settings = {"via_fields": False, "via_pads": True}
    on, _ = net_topology(board, proj, "SIG")
    caps = [b for b in on.blocks if b.id.startswith("C_VIA_PAD")]
    assert sorted(float(b.p("c_pf")) for b in caps) == pytest.approx(
        sorted(pads.values()), abs=1e-4)
    assert len([b for b in on.blocks if b.id.startswith("VIA")]) == 3


def test_a_stub_with_a_pad_on_it_stays_a_line_in_the_what_if_topology():
    """A stub is a length on its via block, which has nowhere to hang a pad:
    with pads on, a stub that carries one is a line of its own, with the pad's
    capacitor on its open end."""
    from fysa.prelayout.from_board import net_topology
    board = via_board(GAPS, PLANES, exit_layer=3)
    proj = ProjectFile()
    proj.set_pin_role("U1", "1", "driver")
    proj.set_pin_role("U2", "1", "receiver")
    proj.sim_settings = {"via_fields": False}
    off, _ = net_topology(board, proj, "SIG")
    assert not [b for b in off.blocks if b.id.startswith("VIA_STUB")]
    assert sum(float(b.p("stub_a_mm")) + float(b.p("stub_b_mm"))
               for b in off.blocks if b.type == "via") > 0
    proj.sim_settings = {"via_fields": False, "via_pads": True}
    on, _ = net_topology(board, proj, "SIG")
    stubs = [b for b in on.blocks if b.id.startswith("VIA_STUB")]
    assert len(stubs) == 1
    assert all(float(b.p("stub_a_mm")) == 0 and float(b.p("stub_b_mm")) == 0
               for b in on.blocks if b.type == "via")
    ends = {x for w in on.wires for x in w}
    assert {f"{stubs[0].id}.a", f"{stubs[0].id}.b"} <= ends
    caps = {b.id for b in on.blocks if b.id.startswith("C_VIA_PAD")}
    assert any(f"{stubs[0].id}.b" in w and any(x.split(".")[0] in caps for x in w)
               for w in on.wires)


def test_like_pads_share_one_solve():
    viapad._solve.cache_clear()
    build_graph(via_board(GAPS, PLANES), ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    first = viapad._solve.cache_info()
    build_graph(via_board(GAPS, PLANES), ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    again = viapad._solve.cache_info()
    assert again.misses == first.misses and again.hits > first.hits
