"""IPC-2581 import (fysa.importers.ipc2581).

Three kinds of test, and what each one is evidence of:

* **hand-written files** under ``tests/data/ipc2581`` and small documents
  built in the tests. They are NOT the output of any CAD tool. They follow
  the IPC-2581 consortium's XSD schemas (each data file validates against
  the schema its header names; ``test_the_data_files_follow_the_schema``
  repeats that when the schemas are to hand) and they check that what the
  file says is what FYSA reads;
* a **hand-written twin** of ``ExampleDesigns/Validation_FR4_Microstrip``,
  laid out the way KiCad's exporter source writes a board, compared with
  FYSA's reading of the KiCad board itself. Not KiCad output either;
* one **real file**: the consortium's revision C "testcase 3", written by
  Allegro 17.4 (``testcase3-RevC-full.xml``, in KiCad's source tree under
  ``qa/data/pcbnew/plugins/2581``). It is not shipped (3 MB, no licence
  statement of its own); the tests that need it are skipped unless
  ``IPC2581_TESTDATA`` names the folder it is in, or it is in an
  ``ipc2581-testdata`` folder beside FYSA
  (``scripts/fetch_ipc2581_testdata.py`` downloads it there).
"""
from __future__ import annotations

import math
import os
import shutil
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import pytest

from fysa.board import load_board
from fysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
)
from fysa.importers.design_source import IPC2581, TOOL_NAMES, is_design_path, kind_of_path
from fysa.importers.ipc2581 import is_ipc2581_path
from fysa.importers.ipc2581.extract import (
    STACKUP_DEFAULT_NOTE,
    Ipc2581ImportError,
    extract_ipc2581_project,
)

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "tests" / "data" / "ipc2581"
REV_B = DATA / "handwritten_4layer_revB.xml"
TWIN = DATA / "fr4_microstrip_revC.xml"
KICAD_TWIN = REPO / "ExampleDesigns" / "Validation_FR4_Microstrip" / "FR4_Microstrip.kicad_pcb"
REAL_NAME = "testcase3-RevC-full.xml"
NS = "{http://webstds.ipc.org/2581}"


def _real() -> Path:
    env = os.environ.get("IPC2581_TESTDATA")
    root = Path(env) if env else REPO.parent / "ipc2581-testdata"
    if not (root / REAL_NAME).is_file():
        pytest.skip(f"the public IPC-2581 test file {REAL_NAME} is not downloaded "
                    "(scripts/fetch_ipc2581_testdata.py)")
    return root / REAL_NAME


def _doc(body: str, *, revision: str = "C", units: str = "MILLIMETER",
         layers: str = "", content: str = "", header: str = "", stackup: str = "") -> str:
    """A minimal IPC-2581 document around a ``Step`` body. Two copper
    layers, TOP and BOTTOM, unless *layers* is given."""
    layers = layers or (
        '<Layer name="TOP" layerFunction="CONDUCTOR" side="TOP" polarity="POSITIVE"/>'
        '<Layer name="BOTTOM" layerFunction="CONDUCTOR" side="BOTTOM" polarity="POSITIVE"/>')
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<IPC-2581 revision="{revision}" xmlns="http://webstds.ipc.org/2581">'
            f'<Content roleRef="Owner">{content}</Content>'
            f'<Ecad name="Design"><CadHeader units="{units}">{header}</CadHeader>'
            f'<CadData>{layers}{stackup}<Step name="s">{body}</Step></CadData></Ecad>'
            f'</IPC-2581>')


def _write(tmp_path: Path, text: str, name: str = "board.xml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _lengths(x) -> dict[tuple[str, int], float]:
    """Track and arc centre-line length per (net, layer id), from the
    importer's own records."""
    out: dict[tuple[str, int], float] = defaultdict(float)
    for t in x.tracks:
        out[x.net_name(t.net_index), t.layer_id] += math.hypot(t.b.x - t.a.x, t.b.y - t.a.y)
    for a in x.arcs:
        sweep = (a.end_angle_deg - a.start_angle_deg) % 360.0 or 360.0
        out[x.net_name(a.net_index), a.layer_id] += a.radius_mm * math.radians(sweep)
    return dict(out)


# --- telling an IPC-2581 file from other XML --------------------------------------------

def test_an_ipc2581_file_is_told_by_its_root_element(tmp_path):
    board = _write(tmp_path, _doc(""))
    other = _write(tmp_path, '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>',
                   "drawing.xml")
    cvg = _write(tmp_path, _doc(""), "board.cvg")
    wrong_suffix = _write(tmp_path, _doc(""), "board.txt")
    assert is_ipc2581_path(board) and is_ipc2581_path(cvg)
    assert not is_ipc2581_path(other)
    assert not is_ipc2581_path(wrong_suffix)
    assert not is_ipc2581_path(tmp_path / "missing.xml")
    assert not is_ipc2581_path(None)
    assert kind_of_path(board) == IPC2581 and TOOL_NAMES[IPC2581] == "IPC-2581"
    assert is_design_path(board) and not is_design_path(other)


def test_a_utf16_file_is_recognised(tmp_path):
    path = tmp_path / "wide.xml"
    path.write_bytes(_doc("").replace("UTF-8", "UTF-16").encode("utf-16"))
    assert is_ipc2581_path(path)
    assert len(extract_ipc2581_project(path).stackup) == 2


# --- hostile and damaged files ------------------------------------------------------------

@pytest.fixture
def soon():
    start = time.monotonic()
    yield
    assert time.monotonic() - start < 10.0


def test_entity_expansion_is_refused(tmp_path, soon):
    # The "billion laughs" file: each entity is ten of the one before.
    levels = "".join(f'<!ENTITY l{i} "{("&l" + str(i - 1) + ";") * 10}">' for i in range(1, 10))
    bomb = (f'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY l0 "lol">{levels}]>'
            f'<IPC-2581 revision="C"><Content roleRef="&l9;"/></IPC-2581>')
    path = _write(tmp_path, bomb)
    with pytest.raises(Ipc2581ImportError, match="DOCTYPE"):
        extract_ipc2581_project(path)


def test_an_external_entity_is_never_fetched(tmp_path, soon):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET")
    text = (f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY ext SYSTEM "{secret.as_uri()}">]>'
            + _doc('<LogicalNet name="&ext;"/>').split("?>", 1)[1])
    with pytest.raises(Ipc2581ImportError, match="DOCTYPE"):
        extract_ipc2581_project(_write(tmp_path, text))


def test_an_external_dtd_is_refused(tmp_path, soon):
    text = ('<?xml version="1.0"?><!DOCTYPE IPC-2581 SYSTEM "http://127.0.0.1:9/x.dtd">'
            + _doc("").split("?>", 1)[1])
    with pytest.raises(Ipc2581ImportError, match="DOCTYPE"):
        extract_ipc2581_project(_write(tmp_path, text))


def test_damaged_files_give_an_error_that_names_the_file(tmp_path, soon):
    cut = _write(tmp_path, _doc("")[:-20], "cut.xml")
    with pytest.raises(Ipc2581ImportError, match="cut.xml is not well-formed"):
        extract_ipc2581_project(cut)
    deep = _write(tmp_path, '<IPC-2581 revision="C">' + "<a>" * 5000 + "</a>" * 5000
                  + "</IPC-2581>", "deep.xml")
    with pytest.raises(Ipc2581ImportError, match="deep"):
        extract_ipc2581_project(deep)
    bom_only = _write(tmp_path, '<IPC-2581 revision="C"><Content roleRef="x"/></IPC-2581>',
                      "bom.xml")
    with pytest.raises(Ipc2581ImportError, match="no board data"):
        extract_ipc2581_project(bom_only)
    no_units = _write(tmp_path, _doc("", units="FURLONG"), "units.xml")
    with pytest.raises(Ipc2581ImportError, match="unit"):
        extract_ipc2581_project(no_units)
    with pytest.raises(FileNotFoundError):
        extract_ipc2581_project(tmp_path / "missing.xml")


def test_more_than_32_copper_layers_are_refused(tmp_path):
    layers = "".join(f'<Layer name="L{i}" layerFunction="CONDUCTOR" side="INTERNAL" '
                     f'polarity="POSITIVE"/>' for i in range(33))
    with pytest.raises(Ipc2581ImportError, match="33 copper layers"):
        extract_ipc2581_project(_write(tmp_path, _doc("", layers=layers)))


def test_numbers_that_are_not_numbers_read_as_zero(tmp_path):
    body = ('<LayerFeature layerRef="TOP"><Set net="N"><Features>'
            '<Line startX="nan" startY="0" endX="1e400" endY="oops">'
            '<LineDesc lineEnd="ROUND" lineWidth="0.2"/></Line>'
            '<Line startX="0" startY="0" endX="3" endY="4">'
            '<LineDesc lineEnd="ROUND" lineWidth="0.2"/></Line>'
            '</Features></Set></LayerFeature>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body)))
    assert [(t.a.x, t.a.y, t.b.x, t.b.y) for t in x.tracks] == [(0.0, 0.0, 3.0, 4.0)]


# --- the hand-written revision B board -----------------------------------------------------

@pytest.fixture(scope="module")
def rev_b():
    return extract_ipc2581_project(REV_B)


def test_the_stackup_is_read_ply_by_ply(rev_b):
    plies = [(p.name, p.kind, round(p.thickness_mm, 6), p.dk, p.df, p.layer_id)
             for p in rev_b.stack_plies]
    assert plies == [
        ("MASK_TOP", STACK_PLY_SOLDERMASK, 0.02, 3.3, None, 0),
        ("TOP", STACK_PLY_COPPER, 0.035, None, None, 1),
        ("PREPREG_1", STACK_PLY_DIELECTRIC, 0.1, 4.2, 0.015, 0),
        ("GND_PLANE", STACK_PLY_COPPER, 0.0175, None, None, 2),
        ("CORE", STACK_PLY_DIELECTRIC, 1.2, 4.5, 0.02, 0),
        ("SIG3", STACK_PLY_COPPER, 0.0175, None, None, 3),
        ("PREPREG_2", STACK_PLY_DIELECTRIC, 0.1, None, None, 0),
        ("BOTTOM", STACK_PLY_COPPER, 0.035, None, None, 32),
        ("MASK_BOTTOM", STACK_PLY_SOLDERMASK, 0.02, None, None, 0),
    ]
    rows = [(s.layer_id, s.name, s.next_layer_id, round(s.dielectric_thickness_mm, 6),
             s.dielectric_dk) for s in rev_b.stackup]
    assert rows == [(1, "TOP", 2, 0.1, 4.2), (2, "GND_PLANE", 3, 1.2, 4.5),
                    (3, "SIG3", 32, 0.1, None), (32, "BOTTOM", 0, 0.0, None)]
    assert rev_b.enabled_copper_layer_ids() == [1, 2, 3, 32]
    assert not any(n.startswith(STACKUP_DEFAULT_NOTE) for n in rev_b.load_notes)


def test_nets_come_from_logical_nets_physical_nets_and_features(rev_b):
    assert [n.name for n in rev_b.nets] == ["GND", "VCC", "SIG_A", "SIG_B", "TEST_ONLY"]


def test_lines_arcs_and_polylines_become_tracks_and_arcs(rev_b):
    lengths = _lengths(rev_b)
    # 10 mm line, a quarter turn of radius 2 mm, 5 mm line, a quarter turn of radius 2 mm.
    assert lengths["SIG_A", 1] == pytest.approx(10.0 + math.pi + 5.0 + math.pi, abs=1e-9)
    assert lengths["SIG_A", 32] == pytest.approx(8.0)
    assert lengths["SIG_B", 1] == pytest.approx(5.0)
    assert lengths["SIG_B", 3] == pytest.approx(15.0)
    assert {t.width_mm for t in rev_b.tracks if rev_b.net_name(t.net_index) == "SIG_A"} == {0.2}
    # Nothing from the silkscreen layer (a 0.15 mm line from 1,1 to 9,1).
    assert not [t for t in rev_b.tracks if t.a.y == pytest.approx(1.0)]
    ccw, cw = sorted(rev_b.arcs, key=lambda a: a.center.y)
    # The counter-clockwise Arc: from (15, 5) round the centre (15, 7) to (17, 7).
    assert (ccw.center.x, ccw.center.y, ccw.radius_mm) == pytest.approx((15.0, 7.0, 2.0))
    assert (ccw.start_angle_deg % 360, ccw.end_angle_deg % 360) == pytest.approx((270.0, 0.0))
    # The clockwise PolyStepCurve: from (17, 12) round (19, 12) to (19, 14), which FYSA
    # holds as the counter-clockwise sweep from 90 to 180 degrees.
    assert (cw.center.x, cw.center.y, cw.radius_mm) == pytest.approx((19.0, 12.0, 2.0))
    assert (cw.start_angle_deg % 360, cw.end_angle_deg % 360) == pytest.approx((90.0, 180.0))


def test_vias_carry_their_layer_span(rev_b):
    by_xy = {(round(v.center.x, 3), round(v.center.y, 3)): v for v in rev_b.vias}
    assert len(by_xy) == len(rev_b.vias) == 3
    through = by_xy[19.0, 14.0]
    assert (through.layer_start, through.layer_end) == (1, 32)
    assert (through.diameter_mm, through.hole_diameter_mm) == pytest.approx((0.6, 0.3))
    assert rev_b.net_name(through.net_index) == "SIG_A"
    assert through.unconnected_layer_ids == (2,)        # no pad on the plane layer
    blind = by_xy[30.0, 20.0]
    assert (blind.layer_start, blind.layer_end, blind.unconnected_layer_ids) == (1, 2, ())
    assert rev_b.net_name(blind.net_index) == "GND"


def test_a_backdrilled_via_ends_at_the_layer_it_must_not_cut(rev_b):
    via = next(v for v in rev_b.vias if (v.center.x, v.center.y) == pytest.approx((10.0, 20.0)))
    # Drilled top to bottom, back-drilled from BOTTOM, must not cut SIG3 (layer id 3).
    assert (via.layer_start, via.layer_end) == (1, 3)
    assert via.unconnected_layer_ids == (2,)
    assert any("1 back-drilled" in n for n in rev_b.load_notes)


def test_pads_keep_shape_turn_pin_and_part(rev_b):
    parts = [c.designator for c in rev_b.pcb_components]
    pads = {(parts[p.component_index], p.designator): p for p in rev_b.pads}
    assert len(pads) == len(rev_b.pads) == 8
    p1 = pads["U1", "1"]                  # RectRound 1.0 x 0.6, radius 0.15, turned 90
    assert (p1.shape, p1.width_mm, p1.height_mm, p1.corner_radius_pct) == (4, 1.0, 0.6, 50)
    assert (p1.rotation_deg, p1.layer_id, p1.is_smt, p1.hole_mm) == (90.0, 1, True, 0.0)
    assert rev_b.net_name(p1.net_index) == "SIG_A"
    p2 = pads["U1", "2"]                  # Oval 1.2 x 0.6
    assert (p2.shape, p2.width_mm, p2.height_mm) == (1, 1.2, 0.6)
    p4 = pads["U1", "4"]                  # a dictionary shape with its own 30 degree Xform
    assert (p4.shape, p4.width_mm, p4.height_mm, p4.rotation_deg) == (2, 1.0, 0.4, 30.0)
    c1 = pads["C1", "1"]
    assert (c1.layer_id, c1.is_smt) == (32, True)
    # A through-hole pin: square on top, round on the three layers below.
    j1 = pads["J1", "1"]
    assert (j1.layer_id, j1.is_through_hole, j1.hole_mm) == (74, True, 0.9)
    assert (j1.shape, j1.width_mm, j1.height_mm) == (2, 1.6, 1.6)
    assert j1.layer_variations == ((2, 1, 1.6, 1.6, 0), (3, 1, 1.6, 1.6, 0),
                                   (32, 1, 1.6, 1.6, 0))
    j2 = pads["J1", "2"]
    assert (j2.layer_id, j2.shape, j2.layer_variations) == (74, 1, ())


def test_a_pad_fysa_cannot_draw_keeps_its_outline_as_copper(rev_b):
    parts = [c.designator for c in rev_b.pcb_components]
    pad = next(p for p in rev_b.pads if (parts[p.component_index], p.designator) == ("U1", "3"))
    assert rev_b.net_name(pad.net_index) == "VCC"
    assert max(pad.width_mm, pad.height_mm) < 0.3        # the small stand-in record
    outline = next(r for r in rev_b.shape_based_regions
                   if r.layer_id == 1 and rev_b.net_name(r.net_index) == "VCC")
    pts = [(round(v.pos.x, 6), round(v.pos.y, 6)) for v in outline.outline]
    assert pts == [(4.5, 8.7), (5.5, 8.7), (5.5, 9.0), (5.0, 9.0), (5.0, 9.3), (4.5, 9.3)]


def test_a_plane_keeps_its_cutouts(rev_b):
    from shapely.geometry import Polygon

    plane = next(r for r in rev_b.shape_based_regions if r.layer_id == 2)
    assert rev_b.net_name(plane.net_index) == "GND"
    assert [(v.pos.x, v.pos.y) for v in plane.outline] == [(1, 1), (39, 1), (39, 29), (1, 29)]
    assert len(plane.holes) == 3
    round_hole, square, big = (Polygon([(p.x, p.y) for p in h]) for h in plane.holes)
    # A circle of radius 0.6 mm drawn as two arcs; the chords lose under 1 % of it.
    assert round_hole.area == pytest.approx(math.pi * 0.36, rel=0.01)
    assert (round_hole.centroid.x, round_hole.centroid.y) == pytest.approx((19.0, 14.0))
    assert square.area == pytest.approx(1.44) and big.area == pytest.approx(5.76)


def test_parts_have_side_value_and_fitted(rev_b):
    parts = {c.designator: c for c in rev_b.pcb_components}
    assert list(parts) == ["U1", "J1", "C1", "C2"]
    assert (parts["U1"].layer_name, parts["U1"].rotation_deg) == ("TOP", 90.0)
    assert (parts["U1"].center.x, parts["U1"].center.y) == (5.0, 7.0)
    assert parts["U1"].footprint == "SOT3" and parts["U1"].parameters["VALUE"] == "3V3 LDO"
    assert parts["C1"].layer_name == "BOTTOM"
    assert parts["C1"].parameters == {"VALUE": "100n", "PartNumber": "CAP-100N-0603"}
    assert rev_b.not_fitted_designators == ("C2",)


def test_unplated_holes_slots_and_the_outline(rev_b):
    from shapely.geometry import Polygon

    holes = sorted(rev_b.npth_holes, key=lambda h: (h.diameter_mm, h.center.y))
    assert (holes[-1].center.x, holes[-1].center.y, holes[-1].diameter_mm) == (37.0, 3.0, 3.0)
    slot = holes[:-1]                     # a 1 mm wide slot from y = 19.5 to y = 24.5
    assert {round(h.diameter_mm, 6) for h in slot} == {1.0}
    assert {round(h.center.x, 6) for h in slot} == {34.5}
    assert (slot[0].center.y, slot[-1].center.y) == pytest.approx((20.0, 24.0))
    assert max(b.center.y - a.center.y for a, b in zip(slot, slot[1:], strict=False)) <= 0.5
    # 40 x 30 mm with one corner rounded at 2 mm radius.
    outline = Polygon([(p.x, p.y) for p in rev_b.board_outline])
    assert outline.area == pytest.approx(1200.0 - (4.0 - math.pi), abs=0.01)
    assert outline.bounds == (0.0, 0.0, 40.0, 30.0)
    cutout, = (r for r in rev_b.regions if r.is_board_cutout)
    assert [(p.x, p.y) for p in cutout.outline] == [(24, 12), (28, 12), (28, 14), (24, 14)]


def test_the_board_model_and_the_checklist(tmp_path):
    from fysa.project_file import ProjectFile
    from fysa.readiness import find_gaps

    path = tmp_path / REV_B.name
    shutil.copy(REV_B, path)
    board = load_board(path, use_cache=False)
    assert board.kind == IPC2581
    assert board.stackup.total_thickness_mm == pytest.approx(1.545)
    assert [c.name for c in board.stackup.copper] == ["TOP", "GND_PLANE", "SIG3", "BOTTOM"]
    top = board.stackup.layer(1)
    assert top.mask is not None and top.mask.dk == 3.3
    u1 = board.component("U1")
    assert u1.value_text == "3V3 LDO" and [p.designator for p in u1.pins] == ["1", "2", "3", "4"]
    assert {p.designator: p.net for p in board.component("J1").pins} == {"1": "VCC", "2": "GND"}
    assert not board.component("C2").fitted and board.component("C1").fitted
    assert board.net_role("GND") == "ground"
    runs = {key: sum(t.length_mm for t in v) for key, v in board.traces.items()}
    assert runs["SIG_A", 1] == pytest.approx(15.0 + 2.0 * math.pi)
    gaps = {g.id: g for g in find_gaps(board, ProjectFile())}
    assert gaps["stackup-dk"].items == ("PREPREG_2", "MASK_BOTTOM")
    assert set(gaps["stackup-df"].items) == {"MASK_TOP", "PREPREG_2", "MASK_BOTTOM"}
    assert "stackup-thickness" not in gaps


# --- files that leave things out ---------------------------------------------------------

def _without(text: str, start: str, end: str) -> str:
    """*text* with every span from *start* to *end* (inclusive) removed."""
    while start in text:
        i = text.index(start)
        text = text[:i] + text[text.index(end, i) + len(end):]
    return text


def test_a_file_with_no_stackup_gets_the_default_and_the_checklist_asks(tmp_path):
    from fysa.project_file import ProjectFile
    from fysa.readiness import HIGH, find_gaps

    text = _without(REV_B.read_text(encoding="utf-8"), "<Stackup ", "</Stackup>")
    board = load_board(_write(tmp_path, text), use_cache=False)
    x = board.extract
    assert any(n.startswith(STACKUP_DEFAULT_NOTE) and "no Stackup section" in n
               for n in x.load_notes)
    # Copper layers in file order, 1 oz each, the rest of 1.6 mm shared between the gaps.
    assert [(s.name, s.copper_thickness_mm) for s in x.stackup] == [
        ("TOP", 0.035), ("GND_PLANE", 0.035), ("SIG3", 0.035), ("BOTTOM", 0.035)]
    assert board.stackup.total_thickness_mm == pytest.approx(1.6)
    gap = next(g for g in find_gaps(board, ProjectFile()) if g.id == "stackup-thickness")
    assert gap.priority == HIGH and len(gap.items) == 3
    board.set_stackup_overrides({n: {"thickness_mm": 0.2} for n in gap.items})
    assert "stackup-thickness" not in {g.id for g in find_gaps(board, ProjectFile())}
    # The copper is read all the same.
    assert len(x.vias) == 3 and len(x.pads) == 8


def test_a_file_with_no_drill_layer_takes_its_holes_from_the_padstacks(tmp_path):
    text = REV_B.read_text(encoding="utf-8")
    for name in ("DRILL_1_4", "DRILL_1_2", "SLOT_1_4"):
        text = _without(text, f'<LayerFeature layerRef="{name}">', "</LayerFeature>")
    x = extract_ipc2581_project(_write(tmp_path, text))
    assert any("no drill layer" in n for n in x.load_notes)
    spans = {(round(v.center.x), round(v.center.y)): (v.layer_start, v.layer_end,
                                                      v.hole_diameter_mm) for v in x.vias}
    # Each via spans the layers its pads are on; no back-drill is known without the hole.
    assert spans == {(19, 14): (1, 32, 0.3), (10, 20): (1, 3, 0.3), (30, 20): (1, 2, 0.3)}
    assert sorted((p.layer_id, p.hole_mm) for p in x.pads if p.is_through_hole) == [
        (74, 0.9), (74, 0.9)]
    assert x.npth_holes == ()


def test_revision_a_and_unknown_revisions_are_said_to_be_untested(tmp_path):
    a = extract_ipc2581_project(_write(tmp_path, _doc("", revision="A")))
    assert any("revision A files were never tested" in n for n in a.load_notes)
    z = extract_ipc2581_project(_write(tmp_path, _doc("", revision="Z"), "z.xml"))
    assert any("revision Z" in n for n in z.load_notes)
    c = extract_ipc2581_project(_write(tmp_path, _doc("", revision="C"), "c.xml"))
    assert not any("revision" in n for n in c.load_notes)


def test_inch_files_are_converted(tmp_path):
    body = ('<LayerFeature layerRef="TOP"><Set net="N"><Features><Location x="0" y="0"/>'
            '<Line startX="0" startY="0" endX="1" endY="0">'
            '<LineDesc lineEnd="ROUND" lineWidth="0.005"/></Line></Features></Set>'
            '<Set net="N"><Pad><Location x="1" y="0"/><Circle diameter="0.05"/></Pad></Set>'
            '</LayerFeature>')
    stackup = ('<Stackup name="s" overallThickness="0.062" tolPlus="0" tolMinus="0" '
               'whereMeasured="METAL"><StackupGroup name="g" thickness="0.062" tolPlus="0" '
               'tolMinus="0">'
               '<StackupLayer layerOrGroupRef="TOP" thickness="0.0014" tolPlus="0" '
               'tolMinus="0"/>'
               '<StackupLayer layerOrGroupRef="D" thickness="0.0592" tolPlus="0" tolMinus="0"/>'
               '<StackupLayer layerOrGroupRef="BOTTOM" thickness="0.0014" tolPlus="0" '
               'tolMinus="0"/></StackupGroup></Stackup>')
    layers = ('<Layer name="TOP" layerFunction="CONDUCTOR" side="TOP" polarity="POSITIVE"/>'
              '<Layer name="D" layerFunction="DIELCORE" side="INTERNAL" polarity="POSITIVE"/>'
              '<Layer name="BOTTOM" layerFunction="CONDUCTOR" side="BOTTOM" '
              'polarity="POSITIVE"/>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body, units="INCH", layers=layers,
                                                      stackup=stackup)))
    track, = x.tracks
    assert (track.b.x, track.width_mm) == pytest.approx((25.4, 0.127))
    pad, = x.pads
    assert (pad.center.x, pad.width_mm) == pytest.approx((25.4, 1.27))
    assert [round(p.thickness_mm, 5) for p in x.stack_plies] == [0.03556, 1.50368, 0.03556]


def test_a_dictionary_can_use_another_unit_than_the_board(tmp_path):
    content = ('<DictionaryStandard units="INCH"><EntryStandard id="P">'
               '<RectCenter width="0.1" height="0.05"/></EntryStandard></DictionaryStandard>'
               '<DictionaryLineDesc units="MICRON"><EntryLineDesc id="W">'
               '<LineDesc lineEnd="ROUND" lineWidth="250"/></EntryLineDesc>'
               '</DictionaryLineDesc>')
    body = ('<LayerFeature layerRef="TOP"><Set net="N"><Features>'
            '<Line startX="0" startY="0" endX="2" endY="0"><LineDescRef id="W"/></Line>'
            '</Features></Set>'
            '<Set net="N"><Pad><Location x="2" y="0"/><StandardPrimitiveRef id="P"/></Pad>'
            '</Set></LayerFeature>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body, content=content)))
    assert x.tracks[0].width_mm == pytest.approx(0.25)
    assert (x.pads[0].width_mm, x.pads[0].height_mm) == pytest.approx((2.54, 1.27))


def test_kicad_style_nested_sets_and_filled_shapes(tmp_path):
    # KiCad's exporter puts a net's vias in a Set inside the net's own Set, and a
    # copper circle or rectangle as a shape at a Location.
    body = ('<LayerFeature layerRef="TOP"><Set net="A"><Features><UserSpecial>'
            '<Line startX="0" startY="0" endX="5" endY="0">'
            '<LineDesc lineEnd="ROUND" lineWidth="0.2"/></Line></UserSpecial></Features>'
            '<Set net="A" padUsage="VIA"><Pad padstackDefRef="V"><Location x="5" y="0"/>'
            '<Circle diameter="0.8"/></Pad></Set></Set>'
            '<Set net="B"><Features><Location x="10" y="10"/>'
            '<RectCenter width="4" height="2"/></Features></Set>'
            '<Set><Features><Location x="20" y="10"/><Circle diameter="2">'
            '<LineDesc lineEnd="ROUND" lineWidth="0.1"/><FillDesc fillProperty="HOLLOW"/>'
            '</Circle></Features></Set></LayerFeature>'
            '<LayerFeature layerRef="BOTTOM"><Set net="A" padUsage="VIA">'
            '<Pad padstackDefRef="V"><Location x="5" y="0"/><Circle diameter="0.8"/></Pad>'
            '</Set></LayerFeature>'
            '<LayerFeature layerRef="DRILL"><Set net="A" geometry="V">'
            '<Hole name="H1" diameter="0.4" platingStatus="VIA" plusTol="0" minusTol="0" '
            'x="5" y="0"/></Set></LayerFeature>')
    layers = ('<Layer name="TOP" layerFunction="CONDUCTOR" side="TOP" polarity="POSITIVE"/>'
              '<Layer name="BOTTOM" layerFunction="CONDUCTOR" side="BOTTOM" '
              'polarity="POSITIVE"/>'
              '<Layer name="DRILL" layerFunction="DRILL" side="ALL" polarity="POSITIVE">'
              '<Span fromLayer="TOP" toLayer="BOTTOM"/></Layer>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body, layers=layers)))
    via, = x.vias
    assert (via.center.x, via.diameter_mm, via.hole_diameter_mm) == (5.0, 0.8, 0.4)
    assert x.net_name(via.net_index) == "A" and x.pads == ()
    rect, = x.shape_based_regions
    assert x.net_name(rect.net_index) == "B"
    assert sorted((v.pos.x, v.pos.y) for v in rect.outline) == [(8, 9), (8, 11), (12, 9),
                                                               (12, 11)]
    # The hollow circle is a 0.1 mm line round a 1 mm radius, not a filled disc.
    ring = [a for a in x.arcs if a.net_index == -1]
    assert sum(a.radius_mm * math.radians((a.end_angle_deg - a.start_angle_deg) % 360 or 360)
               for a in ring) == pytest.approx(2.0 * math.pi)
    assert {a.width_mm for a in ring} == {0.1}


def test_negative_layers_are_not_read_and_say_so(tmp_path):
    layers = ('<Layer name="TOP" layerFunction="CONDUCTOR" side="TOP" polarity="POSITIVE"/>'
              '<Layer name="PWR" layerFunction="PLANE" side="BOTTOM" polarity="NEGATIVE"/>')
    body = ('<LayerFeature layerRef="PWR"><Set><Features><Location x="1" y="1"/>'
            '<Circle diameter="1"/></Features></Set></LayerFeature>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body, layers=layers)))
    assert x.shape_based_regions == ()
    assert any("PWR is drawn negative" in n for n in x.load_notes)
    # A negative set on a positive layer, and a shape marked as a void, are no copper.
    body = ('<LayerFeature layerRef="TOP"><Set polarity="NEGATIVE"><Features>'
            '<Location x="1" y="1"/><Circle diameter="1"/></Features></Set>'
            '<Set><Features><Location x="5" y="5"/><Circle diameter="1">'
            '<FillDesc fillProperty="VOID"/></Circle></Features></Set></LayerFeature>')
    x = extract_ipc2581_project(_write(tmp_path, _doc(body), "sets.xml"))
    assert x.shape_based_regions == () and x.arcs == () and x.tracks == ()
    assert any("1 negative feature sets" in n for n in x.load_notes)


def test_a_mirrored_turned_pad_is_turned_the_other_way(tmp_path):
    # As the Allegro test file writes a bottom-side part: rotation and mirror on the Pad.
    body = ('<LayerFeature layerRef="BOTTOM"><Set net="N"><Pad>'
            '<Xform rotation="30" mirror="true"/><Location x="1" y="2"/>'
            '<RectCenter width="2" height="1"/></Pad></Set></LayerFeature>')
    pad, = extract_ipc2581_project(_write(tmp_path, _doc(body))).pads
    assert (pad.rotation_deg, pad.width_mm, pad.height_mm, pad.layer_id) == (-30.0, 2.0, 1.0, 32)


# --- the hand-written twin of a KiCad board ---------------------------------------------------

def test_the_twin_reads_like_the_kicad_board(tmp_path):
    """FYSA's reading of ``fr4_microstrip_revC.xml`` against its reading of
    the KiCad board the file was written by hand to match."""
    for f in (TWIN, KICAD_TWIN):
        shutil.copy(f, tmp_path / f.name)
    ipc = load_board(tmp_path / TWIN.name, use_cache=False)
    kicad = load_board(tmp_path / KICAD_TWIN.name, use_cache=False)
    assert ipc.kind == IPC2581 and kicad.kind == "kicad"
    assert sorted(ipc.nets) == sorted(kicad.nets) and len(ipc.nets) == 7
    assert [(p.kind, p.thickness_mm, p.dk, p.df) for p in ipc.stackup.plies] == \
           [(p.kind, p.thickness_mm, p.dk, p.df) for p in kicad.stackup.plies]
    assert [c.layer_id for c in ipc.stackup.copper] == [c.layer_id for c in kicad.stackup.copper]

    def runs(board):
        return {key: sorted((round(t.length_mm, 9), t.widths_mm) for t in v)
                for key, v in board.traces.items()}

    assert runs(ipc) == runs(kicad) and len(runs(ipc)) == 6
    assert sum(t.length_mm for v in ipc.traces.values() for t in v) == pytest.approx(397.5)

    def ends(board):
        return sorted((round(t.a.x, 6), round(t.a.y, 6), round(t.b.x, 6), round(t.b.y, 6),
                       t.width_mm, t.layer_id) for t in board.extract.tracks)

    assert ends(ipc) == ends(kicad)

    def pour(board):
        from shapely.geometry import Polygon
        x = board.extract
        shapes = [Polygon([(v.pos.x, v.pos.y) for v in r.outline])
                  for r in x.shape_based_regions if x.net_name(r.net_index) == "GND"]
        shapes += [Polygon([(p.x, p.y) for p in r.outline]) for r in x.regions
                   if x.net_name(r.net_index) == "GND" and not r.is_board_cutout]
        return sorted((round(s.area, 6), tuple(round(v, 6) for v in s.bounds)) for s in shapes)

    assert pour(ipc) == pour(kicad) == [(129.0 * 149.0, (100.5, -249.5, 229.5, -100.5))]

    def outline(board):
        from shapely.geometry import Polygon
        return Polygon([(p.x, p.y) for p in board.extract.board_outline]).bounds

    assert outline(ipc) == outline(kicad)


def test_the_twin_gives_the_same_impedance_as_the_kicad_board(tmp_path):
    from fysa.impedance import impedance_rows

    for f in (TWIN, KICAD_TWIN):
        shutil.copy(f, tmp_path / f.name)
    rows = []
    for name in (TWIN.name, KICAD_TWIN.name):
        board = load_board(tmp_path / name, use_cache=False)
        rows.append(sorted((r.net, r.layer_id, round(r.width_mm, 6), round(r.z0, 6), r.kind, r.refs)
                           for r in impedance_rows(board)))
    assert rows[0] == rows[1] and len(rows[0]) >= 6


# --- the schema ------------------------------------------------------------------------------

def test_the_data_files_follow_the_schema():
    """Each hand-written data file validates against the consortium's XSD
    for its revision. Needs lxml and the schemas (``IPC-2581B1.xsd``,
    ``IPC-2581C.xsd``; KiCad's source tree has them under
    ``qa/data/pcbnew/ipc2581``) beside the real test file or in
    ``IPC2581_XSD_DIR``; skipped otherwise."""
    etree = pytest.importorskip("lxml.etree")
    folder = os.environ.get("IPC2581_XSD_DIR") or os.environ.get("IPC2581_TESTDATA") \
        or str(REPO.parent / "ipc2581-testdata")
    if not (Path(folder) / "IPC-2581C.xsd").is_file():
        pytest.skip("the IPC-2581 schemas are not downloaded "
                    "(scripts/fetch_ipc2581_testdata.py)")
    for data, xsd in ((REV_B, "IPC-2581B1.xsd"), (TWIN, "IPC-2581C.xsd")):
        schema = etree.XMLSchema(etree.parse(str(Path(folder) / xsd)))
        schema.assertValid(etree.parse(str(data)))


def test_the_real_file_breaks_the_final_schema_and_is_read_all_the_same():
    """Allegro 17.4's revision C file is not valid against the final
    revision C schema in four ways: an Xform inside a dictionary shape (a
    revision B habit), PhyNet names used more than once, a Stackup with no
    stackupStatus, and a part that is not in the bill of materials."""
    etree = pytest.importorskip("lxml.etree")
    real = _real()
    if not (real.parent / "IPC-2581C.xsd").is_file():
        pytest.skip("the IPC-2581 schemas are not downloaded "
                    "(scripts/fetch_ipc2581_testdata.py)")
    schema = etree.XMLSchema(etree.parse(str(real.parent / "IPC-2581C.xsd")))
    assert not schema.validate(etree.parse(str(real)))
    kinds = {next((k for k in ("Xform", "PhyNet", "stackupStatus", "RefDesKeyRef")
                   if k in e.message), e.message) for e in schema.error_log}
    assert kinds == {"Xform", "PhyNet", "stackupStatus", "RefDesKeyRef"}
    assert len(extract_ipc2581_project(real).tracks) == 2390


# --- the real file: the consortium's revision C test case 3, from Allegro 17.4 -------------------

@pytest.fixture(scope="module")
def real():
    return extract_ipc2581_project(_real())


def _file_lengths(path: Path) -> dict[tuple[str, str], float]:
    """Per (net, layer name): the length of every Polyline, Line and Arc
    with a line width in a net's sets on a copper layer, added up straight from the XML by
    ElementTree, with nothing of FYSA's importer in it."""
    root = ET.parse(path).getroot()
    scale = {"INCH": 25.4, "MILLIMETER": 1.0, "MICRON": 0.001}[
        root.find(f"{NS}Ecad/{NS}CadHeader").get("units")]
    widths = {e.get("id"): float(e.find(f"{NS}LineDesc").get("lineWidth"))
              for e in root.iter(f"{NS}EntryLineDesc")}
    copper = {la.get("name") for la in root.iter(f"{NS}Layer")
              if la.get("layerFunction") in ("CONDUCTOR", "SIGNAL", "PLANE", "MIXED")}

    def arc(x0, y0, x1, y1, cx, cy, clockwise):
        r = math.hypot(x0 - cx, y0 - cy)
        a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
        sweep = ((a0 - a1) if clockwise else (a1 - a0)) % (2 * math.pi)
        return r * (sweep or 2 * math.pi)

    out: dict[tuple[str, str], float] = defaultdict(float)
    for lf in root.iter(f"{NS}LayerFeature"):
        if lf.get("layerRef") not in copper:
            continue
        for s in lf.iter(f"{NS}Set"):
            net = s.get("net")
            if not net:
                continue
            for ln in list(s.iter(f"{NS}Line")) + list(s.iter(f"{NS}Arc")):
                ref = ln.find(f"{NS}LineDescRef")
                if ref is None or widths.get(ref.get("id"), 0.0) <= 0.0:
                    continue
                x0, y0, x1, y1 = (float(ln.get(k)) for k in ("startX", "startY", "endX", "endY"))
                out[net, lf.get("layerRef")] += scale * (
                    math.hypot(x1 - x0, y1 - y0) if ln.tag == f"{NS}Line" else arc(
                        x0, y0, x1, y1, float(ln.get("centerX")), float(ln.get("centerY")),
                        ln.get("clockwise") == "true"))
            for pl in s.iter(f"{NS}Polyline"):
                ref = pl.find(f"{NS}LineDescRef")
                if ref is None or widths.get(ref.get("id"), 0.0) <= 0.0:
                    continue
                x = y = 0.0
                for k in pl:
                    tag = k.tag[len(NS):]
                    if tag == "PolyBegin":
                        x, y = float(k.get("x")), float(k.get("y"))
                    elif tag == "PolyStepSegment":
                        nx, ny = float(k.get("x")), float(k.get("y"))
                        out[net, lf.get("layerRef")] += math.hypot(nx - x, ny - y) * scale
                        x, y = nx, ny
                    elif tag == "PolyStepCurve":
                        nx, ny = float(k.get("x")), float(k.get("y"))
                        out[net, lf.get("layerRef")] += scale * arc(
                            x, y, nx, ny, float(k.get("centerX")), float(k.get("centerY")),
                            k.get("clockwise") == "true")
                        x, y = nx, ny
    return dict(out)


def test_real_file_counts(real):
    x = real
    root = ET.parse(_real()).getroot()
    holes = [h.get("platingStatus") for h in root.iter(f"{NS}Hole")]
    assert (holes.count("VIA"), holes.count("PLATED"), holes.count("NONPLATED")) == (108, 63, 3)
    assert len(x.vias) == 108 and len(x.npth_holes) == 3
    assert sum(1 for p in x.pads if p.is_through_hole) == 63
    assert sum(1 for p in x.pads if p.is_smt) == 432
    # Every Pad of the file is accounted for: six layers of each drilled stack, one of each
    # surface pad.
    assert sum(1 for _ in root.iter(f"{NS}Pad") if _.get("padstackDefRef")) == \
        (108 + 63 + 3) * 6 + 432
    assert {(v.layer_start, v.layer_end, round(v.diameter_mm, 4), round(v.hole_diameter_mm, 4))
            for v in x.vias} == {(1, 32, 1.016, 0.6096)}
    assert len(x.nets) == len({n.get("name") for n in root.iter(f"{NS}LogicalNet")}) == 261
    assert len(x.pcb_components) == sum(1 for _ in root.iter(f"{NS}Component")) == 42
    contours = sum(1 for lf in root.iter(f"{NS}LayerFeature")
                   if lf.get("layerRef") in ("TOP", "GND", "IS1", "IS2", "VCC", "BOTTOM")
                   for _ in lf.iter(f"{NS}Contour"))
    assert len(x.shape_based_regions) == contours == 294
    assert (len(x.tracks), len(x.arcs)) == (2390, 18)
    assert len(x.board_outline) > 50 and sum(1 for r in x.regions if r.is_board_cutout) == 11


def test_real_file_stackup(real):
    plies = [(p.name, p.kind, round(p.thickness_mm, 4), p.dk, p.df) for p in real.stack_plies]
    copper = ["TOP", "GND", "IS1", "IS2", "VCC", "BOTTOM"]
    assert [p[0] for p in plies if p[1] == STACK_PLY_COPPER] == copper
    assert all(p[2] == 0.0254 for p in plies if p[1] == STACK_PLY_COPPER)        # 0.001 inch
    assert [p[1:] for p in plies if p[1] == STACK_PLY_DIELECTRIC] == \
        [(STACK_PLY_DIELECTRIC, 0.2032, 4.5, 0.035)] * 5                        # 0.008 inch
    assert not any(n.startswith(STACKUP_DEFAULT_NOTE) for n in real.load_notes)


def test_real_file_trace_length_per_net_matches_the_xml(real):
    theirs = _file_lengths(_real())
    ids = {s.name: s.layer_id for s in real.stackup}
    ours = {key: v for key, v in _lengths(real).items() if key[0]}
    assert {(net, ids[layer]) for net, layer in theirs} == set(ours)
    assert len(ours) == 146
    assert sum(theirs.values()) == pytest.approx(3836.496, abs=1e-3)
    for (net, layer), mm in theirs.items():
        assert ours[net, ids[layer]] == pytest.approx(mm, abs=1e-6), (net, layer)


def test_real_file_pads_are_square_to_their_rows(real):
    """The transform order, checked on real data: the pads of a part placed
    at 35.096 degrees on top (U10) and of one at 82.601 degrees, mirrored, on
    the bottom (U11) lie with their long side across the row they are in."""
    for des in ("U10", "U11"):
        index = next(i for i, c in enumerate(real.pcb_components) if c.designator == des)
        pads = sorted((p for p in real.pads if p.component_index == index),
                      key=lambda p: int(p.designator))
        assert len(pads) == 28
        checked = 0
        for before, pad, after in zip(pads, pads[1:], pads[2:], strict=False):
            dx, dy = after.center.x - before.center.x, after.center.y - before.center.y
            if abs(math.hypot(dx, dy) - 2.54) > 0.05:
                continue                                    # a corner of the package
            row = math.degrees(math.atan2(dy, dx))
            long_axis = pad.rotation_deg + (0.0 if pad.width_mm > pad.height_mm else 90.0)
            off = (long_axis - row - 90.0) % 180.0
            assert min(off, 180.0 - off) < 0.5, (des, pad.designator)   # 3-decimal inches
            checked += 1
        assert checked >= 16


def _netlist(path: Path) -> dict[tuple[str, str], str]:
    """(part, pin) -> net, from the file's LogicalNet section alone."""
    root = ET.parse(path).getroot()
    return {(ref.get("componentRef"), ref.get("pin")): net.get("name")
            for net in root.iter(f"{NS}LogicalNet") for ref in net.iter(f"{NS}PinRef")}


def _pin_nets(board) -> dict[tuple[str, str], str]:
    return {(c.designator, p.designator): p.net for c in board.components for p in c.pins}


def test_every_pin_is_on_the_net_the_logical_netlist_gives_it(tmp_path):
    # The pads' nets come from the copper layers' Set elements; the LogicalNet
    # section says the same thing a second way, and FYSA does not read pins from it.
    path = tmp_path / REV_B.name
    shutil.copy(REV_B, path)
    assert _pin_nets(load_board(path, use_cache=False)) == _netlist(REV_B)
    assert len(_netlist(REV_B)) == 8


def test_real_file_every_pin_is_on_the_net_the_logical_netlist_gives_it(tmp_path):
    path = tmp_path / REAL_NAME
    shutil.copy(_real(), path)
    pins = _pin_nets(load_board(path, use_cache=False))
    assert pins == _netlist(path) and len(pins) == 487


def test_real_file_parts_and_values(tmp_path):
    path = tmp_path / REAL_NAME
    shutil.copy(_real(), path)
    board = load_board(path, use_cache=False)
    assert board.component("C7").value_text == "5P"
    assert board.component("U11").side == "BOTTOM" and board.component("U10").side == "TOP"
    assert len(board.component("U11").pins) == 28
    assert len(board.component("J1").pins) == 10
    assert sum(len(v) for v in board.traces.values()) > 200


# --- the window ---------------------------------------------------------------------------------

def test_the_open_dialogs_offer_ipc2581_files():
    pytest.importorskip("PySide6")
    from fysa.viewer import launcher, window

    for text in (window.DESIGN_FILTER, launcher.DESIGN_FILTER):
        assert "IPC-2581 file (*.xml *.cvg)" in text
        assert "*.xml" in text.split(";;")[0]


def test_the_window_opens_an_ipc2581_file(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow

    path = tmp_path / REV_B.name
    shutil.copy(REV_B, path)
    win = FysaWindow()
    try:
        win.open_design(path)
        assert win.wait_loaded(300000)
        app.processEvents()
        assert win.board is not None, win.canvas.message
        assert win.board.kind == IPC2581 and len(win.board.nets) == 5
    finally:
        win.close()
