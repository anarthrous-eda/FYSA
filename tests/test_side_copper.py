"""Ground copper beside a trace, counted in its impedance (fysa.side_copper)."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from fysa.board import load_board
from fysa.impedance import FAIL, PASS, evaluate, impedance_rows, net_checks
from fysa.impedance_sections import trace_stretches
from fysa.project_file import ProjectFile
from fysa.side_copper import mean_impedance, side_pieces
from fysa.solver2d.board_xsec import trace_impedance
from fysa.targets import Target
from fysa.trace_props import net_segments, trace_props
from fysa.viewer.copper import build_copper

GCPW = (Path(__file__).resolve().parents[1] / "ExampleDesigns" / "Validation_FR4_Stepped_Line"
        / "FR4_GCPW.kicad_pcb")
OFF = ProjectFile(sim_settings={"side_copper": False})


@pytest.fixture(scope="module")
def line():
    """A coplanar line and its net: ground 0.5 mm away on both sides."""
    board = load_board(GCPW, use_cache=False)
    board.attach_copper(build_copper(board).shapes)
    return board, next(n for n, _layer in board.traces if "GND" not in n.upper())


def test_the_panel_counts_it(line):
    board, net = line
    p = trace_props(board, ProjectFile(), net)
    s, b = p.main, p.beside[0]
    assert p.sides_counted and s.parts
    # 51.4 ohm measured; 67 as a plain microstrip.
    assert min(s.z_range) == pytest.approx(52.9, abs=0.6)
    assert s.z_alone.z0 == pytest.approx(67.0, abs=0.5)
    assert min(s.z_range) <= s.z.z0 <= max(s.z_range) < s.z_alone.z0 + 0.01
    assert b.share > 0.9 and b.nearest_mm == pytest.approx(0.5, rel=0.1)
    assert any("GND" in n.upper() for n in b.nets)
    assert sum(ln for ln, _z in s.parts) == pytest.approx(s.length_mm)
    # The segments on their own add up to the whole.
    parts = [trace_props(board, ProjectFile(), net, [r], p.base) for r in net_segments(board, net)]
    assert sum(q.c_pf for q in parts) == pytest.approx(p.c_pf)


def test_the_setting_turns_it_off(line):
    board, net = line
    p = trace_props(board, OFF, net)
    assert not p.sides_counted and not p.beside and not p.main.parts
    assert p.main.z.z0 == p.main.z_alone.z0
    assert all(q.sides is None for q in side_pieces(board, net, False))


def test_the_panel_says_so(line):
    from fysa.viewer.trace_panel import TracePanel, beside_tip, property_groups, section_group
    board, net = line
    p, off = trace_props(board, ProjectFile(), net), trace_props(board, OFF, net)
    ref = next(g for g in property_groups(p) if g.title == "Reference copper along it")
    assert any("same layer" in label for label, _value, _v in ref.rows)
    assert "Without same layer" in [r[0] for r in section_group(p, p.main).rows]
    assert f"{p.beside[0].z0_alone:.1f} Ω without it" in beside_tip(p.beside[0])
    assert "own layer." in TracePanel._remarks(p)
    assert "off on the Simulation tab" in TracePanel._remarks(off)


def test_the_table_and_the_colours_agree(line):
    board, net = line
    r = max(impedance_rows(board, [net]), key=lambda r: r.length_mm)
    p = trace_props(board, ProjectFile(), net)
    assert r.z0 == pytest.approx(p.main.z.z0) and r.alone == pytest.approx(p.main.z_alone.z0)
    assert r.references.endswith("same layer") and r.beside_mm > 0.9 * r.length_mm
    off = max(impedance_rows(board, [net], sides=False), key=lambda r: r.length_mm)
    assert off.z0 == off.alone == r.alone and "same layer" not in off.references
    found = trace_stretches(board, [r])
    assert min(s.z0 for s in found) == pytest.approx(r.z_range[0])
    assert all(s.z0_alone == r.alone for s in found)


def test_a_target_is_checked_on_each_part(line):
    board, net = line
    r = max(impedance_rows(board, [net]), key=lambda r: r.length_mm)
    half = replace(r, z0=57.0, z0_alone=67.0, length_mm=10.0,
                   parts=((5.0, (0.5, 0.5), 50.0), (5.0, None, 64.0)))
    fifty = {net: Target(50.0, False, 10.0, "typed in")}
    c = evaluate([half], fifty)[0]
    assert c.within == pytest.approx(0.5) and c.status == FAIL
    assert net_checks([half], [c])[net].within == pytest.approx(0.5)
    assert evaluate([replace(half, parts=((10.0, (0.5, 0.5), 50.0),))], fifty)[0].status == PASS
    # A differential target leaves that copper out.
    diff = evaluate([half], {net: Target(134.0, True, 1.0, "typed in")})[0]
    assert diff.z == pytest.approx(134.0) and diff.status == PASS and not diff.coupled


def test_a_wider_trace_keeps_its_clearance(line):
    from fysa.whatif import WhatIf, run_whatif
    board, net = line
    res = run_whatif(board, WhatIf("same"), base_rows=impedance_rows(board, [net]))
    for r in res.rows:
        assert r.z0 == pytest.approx(r.base_z0) and r.loss == pytest.approx(r.base_loss)


def test_mean_impedance(line):
    board, _net = line
    lid = board.stackup.copper[0].layer_id
    a, b = trace_impedance(board.stackup, lid, 1.7), trace_impedance(board.stackup, lid, 1.7, (0.5, 0.5))
    m = mean_impedance([(1.0, a), (3.0, b)])
    assert mean_impedance([(2.0, a)]) is a
    assert m.c_pf_per_mm == pytest.approx((a.c_pf_per_mm + 3 * b.c_pf_per_mm) / 4)
    assert b.z0 < m.z0 < a.z0 and b.eps_eff < m.eps_eff < a.eps_eff
    assert mean_impedance([(1.0, b), (1.0, b)]).z0 == pytest.approx(b.z0, rel=1e-3)
    assert mean_impedance([(1.0, b), (1.0, b)]).eps_eff == pytest.approx(b.eps_eff, rel=1e-3)
