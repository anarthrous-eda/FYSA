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


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    yield QApplication.instance() or QApplication([])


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


def test_a_wider_clearance_brings_the_impedance_back(line):
    from fysa.side_copper import clearance_curve
    board, net = line
    s = trace_props(board, ProjectFile(), net).main
    c = clearance_curve(board, net, s.layer_id, s.width_mm)
    assert c.drawn.z0 == pytest.approx(s.z.z0) and c.alone.z0 == pytest.approx(s.z_alone.z0)
    assert c.z0[0] == pytest.approx(c.drawn.z0)          # nearest it comes: nothing moves
    assert list(c.z0) == pytest.approx(sorted(c.z0), rel=1e-4)
    assert c.z0[-1] == pytest.approx(c.alone.z0, rel=0.005)
    assert c.effect_pct(c.z0[-1]) > -1
    at = c.clearance_for(2.0)
    assert c.clearance_mm[0] < at < c.clearance_mm[-1]
    assert c.effect_pct(c.z0_at(at)) == pytest.approx(-2.0, abs=0.01)
    assert c.clearance_for(99) == c.clearance_mm[0] and c.clearance_for(-1) is None
    # Read between two points, against a solve there.
    mm = (c.clearance_mm[2] * c.clearance_mm[3]) ** 0.5
    solved = trace_impedance(board.stackup, s.layer_id, s.width_mm, (mm, mm)).z0
    assert c.z0_at(mm) == pytest.approx(solved, rel=0.01)
    assert clearance_curve(board, net, s.layer_id, s.width_mm, set()) is None


def test_the_clearance_view(line, qapp):
    from fysa.viewer.clearance_dialog import ClearanceDialog
    board, net = line
    s = trace_props(board, ProjectFile(), net).main
    d = ClearanceDialog(board, net, s.layer_id, s.width_mm, band=(45.0, 55.0, "Target"))
    assert d.runner.wait(60)
    c = d.curve
    assert f"{c.drawn.z0:.1f} Ω" in d.said.text() and f"{c.alone.z0:.1f} Ω" in d.said.text()
    assert c.effect_pct(c.z0_at(d.spin.value())) >= -1.0
    d.spin.setValue(c.clearance_mm[0])
    assert f"{c.z0[0]:.1f} Ω" in d.answer.text() and "−" in d.answer.text()
    d.done(0)
    # Closed while it is still solving.
    d = ClearanceDialog(board, net, s.layer_id, s.width_mm, band=None)
    d.done(0)
    assert not d.runner.busy


def test_the_panel_switch_and_the_table(tmp_path, qapp):
    """The switch writes the project's setting, and everything follows it."""
    import shutil

    from PySide6.QtCore import Qt

    from fysa.viewer.impedance_tab import COL_BESIDE
    from fysa.viewer.window import FysaWindow
    folder = tmp_path / "d"
    shutil.copytree(GCPW.parent, folder)
    win = FysaWindow()
    win.show()
    try:
        win.open_design(folder / GCPW.name)
        assert win.wait_loaded(120000)
        board, panel, tab = win.board, win.trace_panel, win.imp_tab
        net = next(n for n, _layer in board.traces if "GND" not in n.upper())
        win.select(win.xnets.of(net).name, net)
        assert panel.wait()
        assert panel.sides_check.isChecked() and panel.clearance_btn.isEnabled()
        assert "Same-layer&nbsp;effect" in panel.section_body.text()
        tab.compute()
        assert tab.wait()
        tab.table.sortItems(COL_BESIDE)
        cell = tab.table.item(0, COL_BESIDE)
        assert cell.data(Qt.ItemDataRole.UserRole) < -10 and cell.text().startswith("−")
        # Sorted by the number, not by its text.
        from fysa.viewer.impedance_tab import _num
        assert _num("−10.1", -10.1) < _num("−7.3", -7.3) < _num("−0.4", -0.4)

        panel.sides_check.click()
        assert win.project.sim_settings["side_copper"] is False
        assert not win.sim_setup.settings().side_copper
        qapp.processEvents()
        assert panel.wait()
        assert not panel.sides_check.isChecked() and panel.clearance_btn.isEnabled()
        assert "Same-layer&nbsp;effect" not in panel.section_body.text()
        assert panel.props.main.z.z0 == pytest.approx(67.0, abs=0.5)

        panel.sides_check.click()
        assert "side_copper" not in win.project.sim_settings
        qapp.processEvents()
        assert panel.wait()
    finally:
        win.close()
