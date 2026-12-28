"""Back-drilled via stubs: the resonance formula, the stub in the net graph,
the signal-integrity check, the circuit and the What-if export, and reading
a KiCad 10 via's back-drill."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.board import load_board
from fysa.importers.altium.extract import extract_project
from fysa.importers.kicad.extract import via_backdrill
from fysa.importers.kicad.sexpr import parse
from fysa.project_file import ProjectFile
from fysa.sim.netgraph import (
    BACKDRILL_FILE,
    BACKDRILL_SETTING,
    ViaOptions,
    build_graph,
    stub_resonance_hz,
)
from fysa.sim.settings import SimSettings
from fysa.sim.si import via_stubs

from .test_viewer import qapp  # noqa: F401  (a fixture)
from .via_boards import COPPER_MM, via_board

C0 = 299_792_458.0
DK = 4.3
# Six layers, 0.2 mm between each: 1, 2, 3, 4, 5, 32. The signal goes in on
# the top and out on layer 3; the barrel below layer 3 is the stub.
GAPS = [0.2, 0.2, 0.2, 0.2, 0.2]
PITCH = 0.2 + COPPER_MM                    # mid-plane to mid-plane


def quarter_wave_hz(stub_mm: float) -> float:
    return C0 / (4 * stub_mm * 1e-3 * math.sqrt(DK))


# --- the resonance of a stub ----------------------------------------------------------------

def test_an_open_stub_resonates_at_a_quarter_wave():
    delay = 1.0e-3 * math.sqrt(DK) / C0                      # 1 mm of barrel
    assert stub_resonance_hz([(delay, 50.0, 0.0)]) == pytest.approx(quarter_wave_hz(1.0))
    # Cut anywhere into two sections it is the same stub.
    assert stub_resonance_hz([(0.3 * delay, 50.0, 0.0), (0.7 * delay, 50.0, 0.0)]) == \
        pytest.approx(quarter_wave_hz(1.0), rel=1e-9)
    assert stub_resonance_hz([]) is None


def test_a_capacitance_on_the_open_end_lowers_the_resonance():
    # cot(2 pi f delay) = 2 pi f C Z0 (a line of admittance Y0 loaded by a
    # capacitor has zero input impedance where Y0 = w C tan(w delay)).
    delay, z0, c_pf = 8e-12, 40.0, 0.1
    f = stub_resonance_hz([(delay, z0, c_pf)])
    assert f is not None and f < 1 / (4 * delay)
    w = 2 * math.pi * f
    assert 1 / math.tan(w * delay) == pytest.approx(w * c_pf * 1e-12 * z0, rel=1e-6)
    # A very small capacitance is a little extra length: C Z0 of delay.
    f = stub_resonance_hz([(delay, z0, 1e-4)])
    assert f == pytest.approx(1 / (4 * (delay + 1e-16 * z0)), rel=1e-6)


# --- in the net graph ----------------------------------------------------------------------

def test_the_stub_is_the_barrel_past_the_last_used_layer():
    v = build_graph(via_board(GAPS, {}, exit_layer=3), ["SIG"]).vias[0]
    assert v["stub_mm"] == pytest.approx(3 * PITCH) and v["backdrill"] == ("", "")
    assert v["stub_res_hz"] == pytest.approx(quarter_wave_hz(3 * PITCH))
    assert v["stub_res_hz"] / 1e9 == pytest.approx(51.3, abs=0.1)


@pytest.mark.parametrize("must_cut, left", [(32, 3), (5, 2), (4, 1)])
def test_a_back_drill_in_the_file_ends_the_barrel_at_its_must_cut_layer(must_cut, left):
    # Drilled from the bottom through *must_cut*: the barrel is gone from
    # there down, so the stub is what is left between layer 3 and that layer
    # (the longest it can be: the drill stops before the next layer up).
    board = via_board(GAPS, {}, exit_layer=3, backdrill_bottom_layer=must_cut)
    g = build_graph(board, ["SIG"])
    v = g.vias[0]
    assert v["stub_mm"] == pytest.approx(left * PITCH)
    assert v["stub_full_mm"] == pytest.approx(3 * PITCH)
    assert v["backdrill"] == ("", BACKDRILL_FILE if must_cut != 32 else "")
    # f = c / (4 L sqrt(Dk)): a third of the stub, three times the frequency.
    assert v["stub_res_hz"] == pytest.approx(quarter_wave_hz(left * PITCH))
    stub = [p for p in g.barrels if p.stub]
    assert sum(p.length_mm for p in stub) == pytest.approx(left * PITCH)
    assert not g.notes


def test_a_back_drill_from_the_top():
    board = via_board(GAPS, {}, entry_layer=4, exit_layer=32, backdrill_top_layer=2)
    v = build_graph(board, ["SIG"]).vias[0]
    assert v["stub_full_mm"] == pytest.approx(3 * PITCH)
    assert v["stub_mm"] == pytest.approx(2 * PITCH) and v["backdrill"] == (BACKDRILL_FILE, "")


@pytest.mark.parametrize("must_cut", [3, 2])
def test_a_back_drill_through_a_used_layer_is_ignored_with_a_note(must_cut):
    board = via_board(GAPS, {}, exit_layer=3, backdrill_bottom_layer=must_cut)
    g = build_graph(board, ["SIG"])
    assert g.vias[0]["stub_mm"] == pytest.approx(3 * PITCH)
    assert g.vias[0]["backdrill"] == ("", "")
    assert any("back-drill is ignored" in n for n in g.notes)


def test_the_setting_drills_named_nets_to_the_stub_left():
    board = via_board(GAPS, {}, exit_layer=3)
    for names in (("SIG",), ("S*",), ("sig",), ("OTHER", "*")):
        v = build_graph(board, ["SIG"], via_options=ViaOptions(
            backdrill_nets=names, backdrill_stub_mm=0.25)).vias[0]
        assert v["stub_mm"] == pytest.approx(0.25) and v["backdrill"] == ("", BACKDRILL_SETTING)
        assert v["stub_res_hz"] == pytest.approx(quarter_wave_hz(0.25))
    for names in ((), ("OTHER",), ("SIG_N",)):
        v = build_graph(board, ["SIG"], via_options=ViaOptions(backdrill_nets=names)).vias[0]
        assert v["stub_mm"] == pytest.approx(3 * PITCH)
    # A stub already shorter than what the drill leaves is not touched, and
    # a stub of zero is the barrel ending on the used layer.
    v = build_graph(board, ["SIG"], via_options=ViaOptions(
        backdrill_nets=("SIG",), backdrill_stub_mm=1.0)).vias[0]
    assert v["stub_mm"] == pytest.approx(3 * PITCH) and v["backdrill"] == ("", "")
    g = build_graph(board, ["SIG"], via_options=ViaOptions(
        backdrill_nets=("SIG",), backdrill_stub_mm=0.0))
    assert g.vias[0]["stub_mm"] == pytest.approx(0.0) and not [p for p in g.barrels if p.stub]


def test_settings_carry_the_back_drill_and_the_project_file_keeps_it(tmp_path):
    s = SimSettings.from_dict({"backdrill_nets": "DDR_*, CLK ; SIG", "backdrill_stub_mm": 0.2})
    vo = ViaOptions.from_settings(s)
    assert vo.backdrill_nets == ("DDR_*", "CLK", "SIG") and vo.backdrill_stub_mm == 0.2
    assert vo.backdrilled("ddr_dq3") and vo.backdrilled("SIG") and not vo.backdrilled("RST")
    assert ViaOptions.from_settings(SimSettings()) == ViaOptions()
    proj = ProjectFile()
    proj.sim_settings = s.changed()
    path = tmp_path / "x.fysa"
    proj.save(path)
    back = SimSettings.from_dict(ProjectFile.load(path).sim_settings)
    assert back.backdrill_nets == s.backdrill_nets and back.backdrill_stub_mm == 0.2


def test_the_cli_sets_and_saves_the_via_settings():
    from fysa.cli_sim import _settings
    proj = ProjectFile()
    s = _settings(proj, ["via_pads=on", "via_unused_pads=off", "backdrill_nets=DDR_*,CLK",
                         "backdrill_stub_mm=0.2"], True)
    assert s.via_pads and not s.via_unused_pads
    assert ViaOptions.from_settings(s) == ViaOptions(
        pads=True, unused_pads=False, backdrill_nets=("DDR_*", "CLK"), backdrill_stub_mm=0.2)
    assert proj.sim_settings == {"via_pads": True, "via_unused_pads": False,
                                 "backdrill_nets": "DDR_*,CLK", "backdrill_stub_mm": 0.2}


def test_the_setup_tab_edits_the_via_settings(qapp, tmp_path):  # noqa: F811
    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    board = via_board(GAPS, {2: 0.9, 5: 0.9}, exit_layer=3, copper=False)
    w = FysaWindow()
    w.show()
    w.show_loaded(tmp_path / "synthetic.PrjPcb", board, ProjectFile(), build_copper(board))
    form = w.sim_setup.setting_widgets
    assert not form["via_pads"].isChecked() and form["via_unused_pads"].isChecked()
    assert form["backdrill_nets"].text() == "" and form["backdrill_stub_mm"].text() == "0.25"
    form["via_pads"].setChecked(True)
    form["backdrill_nets"].setText("SIG")
    form["backdrill_stub_mm"].setText("0.3")
    w.sim_setup._on_settings_changed()
    assert w.project.sim_settings == {"via_pads": True, "backdrill_nets": "SIG",
                                      "backdrill_stub_mm": 0.3}
    assert w.sim_setup.settings().backdrill_stub_mm == 0.3
    w.close()


# --- where the stub goes ------------------------------------------------------------------

def test_the_stub_check_follows_the_back_drill():
    board = via_board(GAPS, {}, exit_layer=3)
    rise = 35e-12                    # knee 10 GHz: flagged below 60 GHz with a margin of 6
    full = via_stubs(build_graph(board, ["SIG"]), SimSettings(via_stub_factor=6.0), rise)
    assert len(full) == 1 and full[0].flagged and full[0].backdrill == ""
    assert full[0].f_res_hz == pytest.approx(quarter_wave_hz(3 * PITCH))
    s = SimSettings(via_stub_factor=6.0, backdrill_nets="SIG", backdrill_stub_mm=0.25)
    cut = via_stubs(build_graph(board, ["SIG"], via_options=ViaOptions.from_settings(s)), s,
                    rise)
    assert len(cut) == 1 and not cut[0].flagged and cut[0].backdrill == BACKDRILL_SETTING
    assert cut[0].stub_mm == pytest.approx(0.25)
    assert cut[0].full_stub_mm == pytest.approx(3 * PITCH)
    assert cut[0].f_res_hz == pytest.approx(quarter_wave_hz(0.25))


def _notch_hz(board, settings: SimSettings, lo: float, hi: float) -> float:
    from fysa.sim.channel import export_sparams
    f = np.linspace(lo, hi, 2001)
    n = export_sparams(board, ["SIG"], [("U1", "1"), ("U2", "1")], None, freqs=f,
                       settings=settings)
    return float(f[np.argmin(np.abs(n.s[:, 1, 0]))])


def test_the_notch_in_the_s_parameters_moves_with_the_back_drill():
    # The stub shorts the line at its quarter-wave frequency: a notch in
    # S21 of the exported interconnect, at c / (4 L sqrt(Dk)).
    full_hz = quarter_wave_hz(3 * PITCH)
    board = via_board(GAPS, {}, exit_layer=3)
    assert _notch_hz(board, SimSettings(losses=False), 0.8 * full_hz, 1.2 * full_hz) == \
        pytest.approx(full_hz, rel=0.002)
    drilled = via_board(GAPS, {}, exit_layer=3, backdrill_bottom_layer=5)
    cut_hz = quarter_wave_hz(2 * PITCH)
    assert _notch_hz(drilled, SimSettings(losses=False), 0.8 * cut_hz, 1.2 * cut_hz) == \
        pytest.approx(cut_hz, rel=0.002)
    s = SimSettings(losses=False, backdrill_nets="SIG", backdrill_stub_mm=0.5)
    set_hz = quarter_wave_hz(0.5)
    assert _notch_hz(board, s, 0.8 * set_hz, 1.2 * set_hz) == pytest.approx(set_hz, rel=0.002)


def test_the_what_if_topology_gets_the_shortened_stub():
    from fysa.prelayout.from_board import net_topology
    board = via_board(GAPS, {}, exit_layer=3)
    proj = ProjectFile()
    proj.set_pin_role("U1", "1", "driver")
    proj.set_pin_role("U2", "1", "receiver")

    def stub_mm(topo) -> float:
        # A stub is a length on its via block; one that is a line of its own
        # (a via used on one layer only) is a VIA_STUB line.
        return sum(float(b.p("length_mm")) for b in topo.blocks
                   if b.id.startswith("VIA_STUB")) + sum(
            float(b.p("stub_a_mm")) + float(b.p("stub_b_mm"))
            for b in topo.blocks if b.type == "via")

    assert stub_mm(net_topology(board, proj, "SIG")[0]) == pytest.approx(3 * PITCH)
    proj.sim_settings = {"backdrill_nets": "SIG", "backdrill_stub_mm": 0.25}
    assert stub_mm(net_topology(board, proj, "SIG")[0]) == pytest.approx(0.25)


def test_the_path_profile_leaves_the_stub_out_either_way():
    from fysa.sim.tdr import net_path_profile
    board = via_board(GAPS, {}, exit_layer=3)
    proj = ProjectFile()
    a = net_path_profile(board, proj, ["SIG"], with_tdr=False)
    proj.sim_settings = {"backdrill_nets": "SIG"}
    b = net_path_profile(board, proj, ["SIG"], with_tdr=False)
    assert a is not None and b is not None
    via = [s.length_mm for s in a.sections if s.kind == "via"]
    assert sum(via) == pytest.approx(2 * PITCH)
    assert [s.length_mm for s in b.sections if s.kind == "via"] == pytest.approx(via)


def test_pads_on_a_stub_lower_its_resonance_and_drilled_pads_are_gone():
    planes = {2: 0.9, 5: 0.9}
    board = via_board(GAPS, planes, exit_layer=3)
    # Only the end pad on the stub (unused inner pads off): one section
    # with the bottom pad's capacitance on its open end.
    g = build_graph(board, ["SIG"], via_options=ViaOptions(fields=False, pads=True, unused_pads=False))
    v = g.vias[0]
    pads = dict(v["pads"])
    assert sorted(pads) == [1, 3, 32]
    z0 = max(v["z0"], 10.0)
    delay = 3 * PITCH * 1e-3 * math.sqrt(DK) / C0
    assert v["stub_res_hz"] == pytest.approx(stub_resonance_hz([(delay, z0, pads[32])]))
    w = 2 * math.pi * v["stub_res_hz"]
    assert 1 / math.tan(w * delay) == pytest.approx(w * pads[32] * 1e-12 * z0, rel=1e-6)
    assert v["stub_res_hz"] < quarter_wave_hz(3 * PITCH)
    # Drilled through layer 5: the pads on 5 and 32 are gone with the barrel.
    cut = build_graph(via_board(GAPS, planes, exit_layer=3, backdrill_bottom_layer=5),
                      ["SIG"], via_options=ViaOptions(fields=False, pads=True))
    assert [p.layer_id for p in cut.pad_caps] == [1, 2, 3, 4]
    assert cut.vias[0]["stub_mm"] == pytest.approx(2 * PITCH)


# --- reading a KiCad 10 board ---------------------------------------------------------------

def _via(text: str):
    return parse(f"(via (at 1 1) (size 0.6) (drill 0.3) (layers \"F.Cu\" \"B.Cu\") {text})")


def test_kicad_via_backdrill_tokens():
    assert via_backdrill(_via("")) == (None, None)
    # From the back through In2.Cu (layer id 3).
    assert via_backdrill(_via('(backdrill (size 0.5) (layers "B.Cu" "In2.Cu"))')) == (None, 3)
    # Both sides: the second drill is the tertiary one.
    both = _via('(backdrill (size 0.5) (layers "B.Cu" "In3.Cu")) '
                '(tertiary_drill (size 0.5) (layers "F.Cu" "In1.Cu"))')
    assert via_backdrill(both) == (2, 4)
    # No size or no must-cut layer: KiCad takes it as no back-drill.
    assert via_backdrill(_via('(backdrill (size 0) (layers "B.Cu" "In2.Cu"))')) == (None, None)
    assert via_backdrill(_via('(backdrill (size 0.5) (layers "B.Cu"))')) == (None, None)


KICAD_BACKDRILL_BOARD = """(kicad_pcb (version 20251101) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (8 "In3.Cu" signal)
    (10 "In4.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (setup
    (stackup
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.2) (epsilon_r 4.3))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 0.2) (epsilon_r 4.3))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.2) (epsilon_r 4.3))
      (layer "In3.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 4" (type "core") (thickness 0.2) (epsilon_r 4.3))
      (layer "In4.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 5" (type "prepreg") (thickness 0.2) (epsilon_r 4.3))
      (layer "B.Cu" (type "copper") (thickness 0.035))))
  (net 0 "")
  (net 1 "SIG")
  (net 2 "PLAIN")
  (gr_line (start 0 -5) (end 30 -5) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 30 -5) (end 30 15) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 30 15) (end 0 15) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 0 15) (end 0 -5) (layer "Edge.Cuts") (width 0.1))
  (segment (start 1 0) (end 15 0) (width 0.15) (layer "F.Cu") (net 1))
  (segment (start 15 0) (end 29 0) (width 0.15) (layer "In2.Cu") (net 1))
  (via (at 15 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu")
    (backdrill (size 0.5) (layers "B.Cu" "In4.Cu")) (net 1))
  (segment (start 1 10) (end 15 10) (width 0.15) (layer "F.Cu") (net 2))
  (segment (start 15 10) (end 29 10) (width 0.15) (layer "In2.Cu") (net 2))
  (via (at 15 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))
)
"""


def test_a_kicad_10_board_with_a_back_drilled_via(tmp_path):
    path = tmp_path / "backdrill.kicad_pcb"
    path.write_text(KICAD_BACKDRILL_BOARD, encoding="utf-8")
    vias = {round(v.center.y): v for v in extract_project(path).vias}
    drilled = next(v for v in vias.values() if v.backdrill_bottom_layer is not None)
    plain = next(v for v in vias.values() if v.backdrill_bottom_layer is None)
    assert (drilled.backdrill_top_layer, drilled.backdrill_bottom_layer) == (None, 5)
    assert (plain.backdrill_top_layer, plain.backdrill_bottom_layer) == (None, None)
    board = load_board(path)
    sig = build_graph(board, ["SIG"]).vias[0]
    other = build_graph(board, ["PLAIN"]).vias[0]
    # In2.Cu (id 3) is the last used layer; the plain via's stub runs to
    # B.Cu, the drilled one's to In4.Cu.
    assert other["stub_mm"] == pytest.approx(3 * PITCH) and other["backdrill"] == ("", "")
    assert sig["stub_mm"] == pytest.approx(2 * PITCH)
    assert sig["backdrill"] == ("", BACKDRILL_FILE)
    assert sig["stub_res_hz"] == pytest.approx(quarter_wave_hz(2 * PITCH))
    assert other["stub_res_hz"] == pytest.approx(quarter_wave_hz(3 * PITCH))
