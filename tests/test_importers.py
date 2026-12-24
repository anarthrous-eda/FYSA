"""The copied FYPA importers, read headlessly into the board record."""
from __future__ import annotations

import pytest

from fysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
    extract_project,
)
from fysa.importers.design_source import ALTIUM, KICAD, is_design_path, kind_of_path

from .conftest import KICAD_SANDBOX, SANDBOX

# A KiCad 9 board with a full stackup: masks, a two-ply dielectric, Dk / Df.
KICAD_STACKUP_BOARD = """(kicad_pcb (version 20241229) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (setup
    (stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01) (epsilon_r 3.3))
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "core") (thickness 1.0) (material "FR4")
        (epsilon_r 4.5) (loss_tangent 0.02)
        addsublayer (thickness 0.5) (material "FR4") (epsilon_r 4.0) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01) (epsilon_r 3.3))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))))
  (net 0 "")
  (net 1 "SIG")
  (gr_line (start 0 0) (end 10 0) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 10 0) (end 10 10) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 10 10) (end 0 10) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 0 10) (end 0 0) (layer "Edge.Cuts") (width 0.1))
  (segment (start 1 2) (end 9 2) (width 0.25) (layer "F.Cu") (net 1))
)
"""


def test_design_kinds():
    assert kind_of_path(SANDBOX) == ALTIUM
    assert kind_of_path(KICAD_SANDBOX) == KICAD
    assert is_design_path("x.PcbDoc") and is_design_path("x.kicad_pro")
    assert not is_design_path("x.gbr")


def test_altium_sandbox_matches_fypa():
    # The same counts FYPA's own extractor reports for this design.
    p = extract_project(SANDBOX)
    assert (len(p.tracks), len(p.arcs), len(p.vias), len(p.pads)) == (17, 7, 5, 52)
    assert len(p.pcb_components) == 26 and len(p.nets) == 14
    assert p.enabled_copper_layer_ids() == [1, 39, 40, 32]


def test_altium_sandbox_plies():
    p = extract_project(SANDBOX)
    kinds = [(q.name, q.kind) for q in p.stack_plies]
    assert kinds == [
        ("Top Solder", STACK_PLY_SOLDERMASK), ("Top Layer", STACK_PLY_COPPER),
        ("Dielectric 2", STACK_PLY_DIELECTRIC), ("L2", STACK_PLY_COPPER),
        ("Dielectric 1", STACK_PLY_DIELECTRIC), ("L3", STACK_PLY_COPPER),
        ("Dielectric 3", STACK_PLY_DIELECTRIC), ("Bottom Layer", STACK_PLY_COPPER),
        ("Bottom Solder", STACK_PLY_SOLDERMASK),
    ]
    cu = [q.layer_id for q in p.stack_plies if q.kind == STACK_PLY_COPPER]
    assert cu == [1, 39, 40, 32]
    mask = p.stack_plies[0]
    assert mask.thickness_mm == pytest.approx(0.4 * 0.0254)
    assert mask.dk == pytest.approx(3.5)
    core = p.stack_plies[4]
    assert core.thickness_mm == pytest.approx(12.6 * 0.0254)
    assert core.dk == pytest.approx(4.8) and core.df is None


def test_kicad_sandbox_loads():
    p = extract_project(KICAD_SANDBOX)
    assert [n.name for n in p.nets] == ["", "+5V", "GND"]
    assert len(p.tracks) == 1 and len(p.pcb_components) == 2
    # This hand-written board's stackup has no masks and no Dk.
    assert [q.kind for q in p.stack_plies] == [
        STACK_PLY_COPPER, STACK_PLY_DIELECTRIC, STACK_PLY_COPPER]
    assert p.stack_plies[1].dk is None


def test_kicad_plies_with_masks_and_sublayers(tmp_path):
    board = tmp_path / "stack.kicad_pcb"
    board.write_text(KICAD_STACKUP_BOARD, encoding="utf-8")
    p = extract_project(board)
    got = [(q.kind, round(q.thickness_mm, 4), q.dk, q.layer_id) for q in p.stack_plies]
    assert got == [
        (STACK_PLY_SOLDERMASK, 0.01, 3.3, 0),
        (STACK_PLY_COPPER, 0.035, None, 1),
        (STACK_PLY_DIELECTRIC, 1.0, 4.5, 0),
        (STACK_PLY_DIELECTRIC, 0.5, 4.0, 0),
        (STACK_PLY_COPPER, 0.035, None, 32),
        (STACK_PLY_SOLDERMASK, 0.01, 3.3, 0),
    ]
    # FYPA's flattened record is unchanged: one gap, thickness-weighted Dk.
    top = p.stackup[0]
    assert top.dielectric_thickness_mm == pytest.approx(1.5)
    assert top.dielectric_dk == pytest.approx((4.5 * 1.0 + 4.0 * 0.5) / 1.5)


def test_extract_cache_round_trip(tmp_path):
    first = extract_project(SANDBOX, cache_dir=tmp_path)
    assert (tmp_path / "pcb-extract.pkl").is_file()
    assert (tmp_path / "sch-extract.pkl").is_file()
    again = extract_project(SANDBOX, cache_dir=tmp_path)
    assert again.tracks == first.tracks
    assert again.stack_plies == first.stack_plies
    assert [c.designator for c in again.sch_components] == \
        [c.designator for c in first.sch_components]


def test_no_dielectric_below_the_bottom_copper(sandbox):
    """The bottom solder mask is not a gap to another conductor."""
    rows = {r.layer_id: r for r in sandbox.extract.stackup}
    assert rows[32].dielectric_thickness_mm == 0.0 and rows[32].dielectric_dk is None
    assert rows[1].dielectric_thickness_mm > 0.0


@pytest.mark.parametrize("text", ["5 furlongs", "3 lamps"])
def test_an_unknown_unit_is_refused(text):
    from fysa.units import parse_si_value
    with pytest.raises(ValueError):
        parse_si_value(text)


def test_a_component_comment_stands_for_a_missing_parameter(sandbox):
    from dataclasses import replace

    from fysa.board import Board
    x = sandbox.extract
    des = x.pcb_components[0].designator
    text = next(t for t in x.texts if t.is_designator)
    bare = replace(x, sch_components=(), texts=(replace(
        text, text="4k7", is_designator=False, is_comment=True, component_index=0),),
        pcb_components=(replace(x.pcb_components[0], parameters={}), *x.pcb_components[1:]))
    board = Board(path=sandbox.path, kind="altium", extract=bare)
    assert board.component(des).value_text == "4k7"
