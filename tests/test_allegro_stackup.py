"""The Allegro stack-up reader (fysa.importers.allegro.stackup).

Three tiers, as tests/test_allegro_import.py:

* records built here, byte by byte, in the layouts written up in
  docs/allegro-stackup-notes.md: no board file needed;
* KiCad's public test boards when they have been downloaded
  (``ALLEGRO_BRD_TESTDATA``); two of them come with the ASCII report Cadence's
  ``extracta`` wrote for them, which is the reference the reader is held to;
* a private board named by ``ALLEGRO_BRD_PRIVATE``; skipped when unset. Its
  test asserts nothing about the board's own values.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

allegro_brd = pytest.importorskip("allegro_brd")

from allegro_brd import model as m  # noqa: E402
from allegro_brd.version import FmtVer  # noqa: E402

from fysa.importers.allegro.extract import (  # noqa: E402
    extract_allegro_project,
    project_from_board,
    stackup_cautions,
    uses_default_stackup,
)
from fysa.importers.allegro.stackup import (  # noqa: E402
    CONDUCTOR,
    DIELECTRIC,
    PLANE,
    X21_LAYER_PAYLOAD,
    X21_LAYER_SUBTYPE,
    X36_LAYER_CODE,
    X36_LAYER_ITEM,
    AllegroStackup,
    StackupNotDecoded,
    allegro_double,
    parse_layer_item_v17,
    parse_layer_record_v16,
    read_stackup,
    thickness_text_mm,
    x36_header_size,
)
from fysa.importers.altium.extract import (  # noqa: E402
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
)
from fysa.importers.design_source import ALLEGRO  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MIL = 0.0254


# --- building records ----------------------------------------------------------------------

def _field(text: str, width: int = 20, stale: bytes = b"") -> bytes:
    """A NUL-terminated text field; *stale* fills the bytes after the NUL, as
    Allegro leaves the tail of an earlier, longer value there."""
    raw = text.encode("latin-1") + b"\0"
    assert len(raw) <= width
    return raw + (stale + b"\0" * width)[:width - len(raw)]


def v16_record(ordinal: int, kind: str, material: str, thickness: str, *, etch: int = 0xFD,
               dk: str = "4.5", df: str = "0.035", sigma: str = "0 mho/cm") -> bytes:
    """The 168-byte payload of a 0x21 / 0x0518 block."""
    copper = kind in ("CONDUCTOR", "PLANE")
    out = bytes([etch if copper else 0xFD, 0, 1 if copper else 0, 1 if kind == "PLANE" else 0])
    out += struct.pack("<I", ordinal)
    out += _field(material)
    out += _field(thickness, stale=b"000000e-005")
    out += _field("0 w/cm-degC")
    out += _field(sigma)
    out += _field(dk, stale=b"0000e+000")
    out += _field(kind, 11, stale=b"TRIC") + b"\x02" + struct.pack("<II", 0, 0)
    out += _field(df)
    out += b"\0" * 20
    assert len(out) == X21_LAYER_PAYLOAD
    return out


def _adouble(value: float) -> bytes:
    lo, hi = struct.unpack("<II", struct.pack("<d", value))
    return struct.pack("<II", hi, lo)


def v17_item(ordinal: int, kind: int, material_id: int, thickness_m: float, *,
             etch: int = 0xFF, dk: float = 4.5, df: float = 0.035, sigma: float = 0.0) -> bytes:
    """A 108-byte item of the 0x36 / 0x10 table."""
    out = bytearray(X36_LAYER_ITEM)
    struct.pack_into("<IBBHI", out, 0, 0x1000 + ordinal, etch, kind, ordinal, ordinal)
    struct.pack_into("<I", out, 0x28, material_id)
    out[0x3C:0x44] = _adouble(thickness_m)
    out[0x54:0x5C] = _adouble(dk)
    out[0x5C:0x64] = _adouble(df)
    out[0x64:0x6C] = _adouble(sigma)
    return bytes(out)


def _fake_v16(records: list[bytes], version=FmtVer.V166):
    blocks = [SimpleNamespace(type=0x21, subtype=X21_LAYER_SUBTYPE, data=r) for r in records]
    blocks.insert(1, SimpleNamespace(type=0x21, subtype=0x20C, data=b"\0" * 560))
    return SimpleNamespace(header=SimpleNamespace(version=version), blocks=blocks, strings={})


def _fake_v17(items: list[bytes], strings: dict[int, str], version=FmtVer.V172,
              capacity: int = 8):
    """A file image with one 0x36 / 0x10 table at offset 64, and its BrdFile."""
    head = bytearray(x36_header_size(version))
    head[0] = 0x36
    struct.pack_into("<H", head, 2, X36_LAYER_CODE)
    struct.pack_into("<II", head, 12 + (4 if version >= FmtVer.V172 else 0),
                     capacity, len(items))
    body = b"".join(items) + b"\0" * (X36_LAYER_ITEM * (capacity - len(items)))
    data = b"\xEE" * 64 + bytes(head) + body
    brd = SimpleNamespace(
        header=SimpleNamespace(version=version), strings=strings,
        blocks=[SimpleNamespace(type=0x36, code=0x08, offset=0),
                SimpleNamespace(type=0x36, code=X36_LAYER_CODE, offset=64)])
    return brd, data


def _four_layer_v16() -> list[bytes]:
    """TOP / GND plane / PWR plane / BOTTOM, written out of order as the real
    files are, in both of the thickness forms the format uses."""
    cu = "5.959000000000e+007"
    return [
        v16_record(4, "DIELECTRIC", "CORE-A", "1.2e-003", dk="4.2", df="0.015"),
        v16_record(0, "SURFACE", "AIR", "0 MIL", dk="1", df="0"),
        v16_record(1, "CONDUCTOR", "COPPER", "1.4 MIL", etch=0, sigma="595900 mho/cm"),
        v16_record(3, "PLANE", "COPPER", "1.778000000000e-005", etch=1, sigma=cu),
        v16_record(2, "DIELECTRIC", "PREG-B", "4 MIL", dk="3.9", df="0.02"),
        v16_record(8, "SURFACE", "AIR", "1.5748e-003", dk="1", df="0"),
        v16_record(5, "PLANE", "COPPER", "1.778000000000e-005", etch=2, sigma=cu),
        v16_record(7, "CONDUCTOR", "COPPER", "1.4 MIL", etch=3, sigma="595900 mho/cm"),
        v16_record(6, "DIELECTRIC", "PREG-B", "1.016000000000e-004", dk="3.9", df="0.02"),
    ]


# --- single records ----------------------------------------------------------------------------

def test_v16_thickness_is_metres_or_mils():
    assert thickness_text_mm("3.048e-005") == pytest.approx(1.2 * MIL)
    assert thickness_text_mm("0.0002032") == pytest.approx(8 * MIL)
    assert thickness_text_mm("1.2 MIL") == pytest.approx(1.2 * MIL)
    assert thickness_text_mm("0 MIL") == 0.0
    for text in ("0.2 MM", "35 UM", "", "thick", "nan"):
        with pytest.raises(StackupNotDecoded):
            thickness_text_mm(text)


def test_v16_record_fields():
    d = parse_layer_record_v16(
        v16_record(6, "DIELECTRIC", "MEG6_CORE_2-1078", "1.473200000000e-004",
                   dk="3.42", df="0.002"))
    assert (d.ordinal, d.kind, d.etch_index, d.material) == (6, DIELECTRIC, None,
                                                            "MEG6_CORE_2-1078")
    assert d.thickness_mm == pytest.approx(5.8 * MIL)
    assert (d.dk, d.df) == (3.42, 0.002)
    c = parse_layer_record_v16(
        v16_record(3, "PLANE", "COPPER", "0.6 MIL", etch=1, sigma="595900 mho/cm"))
    assert (c.kind, c.etch_index, c.dk, c.df) == (PLANE, 1, None, None)
    assert c.thickness_mm == pytest.approx(0.6 * MIL)
    assert c.conductivity_s_per_m == pytest.approx(5.959e7)       # mho/cm -> S/m
    c2 = parse_layer_record_v16(
        v16_record(1, "CONDUCTOR", "COPPER", "1.2 MIL", etch=0, sigma="5.959000000000e+007"))
    assert c2.kind == CONDUCTOR and c2.conductivity_s_per_m == pytest.approx(5.959e7)


def test_v16_record_that_does_not_fit_is_refused():
    with pytest.raises(StackupNotDecoded, match="unknown type"):
        parse_layer_record_v16(v16_record(1, "RESISTOR", "X", "1 MIL"))
    with pytest.raises(StackupNotDecoded, match="168"):
        parse_layer_record_v16(b"\0" * 100)
    odd = parse_layer_record_v16(v16_record(2, "DIELECTRIC", "X", "4 MIL", dk="0", df="7"))
    assert odd.dk is None and odd.df is None       # out of range: treated as not stored


def test_v17_item_fields():
    strings = {0x11EE: "COPPER", 0x11EF: "TU-768"}
    d = parse_layer_item_v17(v17_item(3, 2, 0x11EF, 2.77 * MIL / 1000, dk=4.4, df=0.019),
                             strings)
    assert (d.ordinal, d.kind, d.etch_index, d.material) == (3, DIELECTRIC, None, "TU-768")
    assert d.thickness_mm == pytest.approx(2.77 * MIL)
    assert (d.dk, d.df) == (4.4, 0.019)
    c = parse_layer_item_v17(
        v17_item(4, 3, 0x11EE, 3.302e-5, etch=1, dk=4.5, sigma=5.959e7), strings)
    assert (c.kind, c.etch_index, c.dk, c.df) == (PLANE, 1, None, None)
    assert c.thickness_mm == pytest.approx(1.3 * MIL)
    assert c.conductivity_s_per_m == 5.959e7
    assert allegro_double(_adouble(0.035), 0) == 0.035
    with pytest.raises(StackupNotDecoded, match="unknown kind"):
        parse_layer_item_v17(v17_item(1, 9, 0, 1e-4), strings)
    bad = bytearray(v17_item(1, 2, 0, 1e-4))
    struct.pack_into("<H", bad, 6, 5)
    with pytest.raises(StackupNotDecoded, match="disagree"):
        parse_layer_item_v17(bytes(bad), strings)


# --- whole stacks ------------------------------------------------------------------------------

def test_v16_stack_is_put_in_order():
    s = read_stackup(_fake_v16(_four_layer_v16()), b"", 4)
    assert s.version == "16.6" and "0x21" in s.source
    assert [la.kind for la in s.layers] == [CONDUCTOR, DIELECTRIC, PLANE, DIELECTRIC, PLANE,
                                            DIELECTRIC, CONDUCTOR]
    assert [la.etch_index for la in s.copper] == [0, 1, 2, 3]
    assert [la.thickness_mm for la in s.layers] == pytest.approx(
        [1.4 * MIL, 4 * MIL, 0.01778, 1.2, 0.01778, 4 * MIL, 1.4 * MIL])
    assert s.total_thickness_mm == pytest.approx(1.509880)
    assert s.dielectric_materials == ("PREG-B", "CORE-A")
    assert s.cautions == ()                 # 16.6, real-looking values


def test_v17_stack_with_solder_mask():
    strings = {1: "AIR", 2: "COPPER", 3: "FR-4", 4: "SOLDERMASK"}
    items = [
        v17_item(0, 0, 1, 0.0, dk=1.0, df=0.0),
        v17_item(1, 2, 4, 0.6 * MIL / 1000, dk=3.7, df=0.022),
        v17_item(2, 1, 2, 1.5 * MIL / 1000, etch=0, sigma=5.96e7),
        v17_item(3, 2, 3, 59.0 * MIL / 1000, dk=4.4, df=0.019),
        v17_item(4, 1, 2, 1.5 * MIL / 1000, etch=1, sigma=5.96e7),
        v17_item(5, 2, 4, 0.6 * MIL / 1000, dk=3.7, df=0.022),
        v17_item(6, 0, 1, 0.0, dk=1.0, df=0.0),
    ]
    for version, checked in ((FmtVer.V172, True), (FmtVer.V174, False), (FmtVer.V175, False)):
        brd, data = _fake_v17(items, strings, version)
        s = read_stackup(brd, data, 2)
        assert [la.material for la in s.layers] == ["SOLDERMASK", "COPPER", "FR-4", "COPPER",
                                                    "SOLDERMASK"]
        assert s.total_thickness_mm == pytest.approx(63.2 * MIL)
        assert bool(s.cautions) is not checked
        if not checked:
            assert version.label in s.cautions[0]


@pytest.mark.parametrize("change, reason", [
    (lambda r: r.__setitem__(1, v16_record(0, "DIELECTRIC", "MASK", "1 MIL")),
     "does not start and end"),                                         # no top surface
    (lambda r: r.pop(4), "numbered"),                                   # a layer missing
    (lambda r: r.__setitem__(2, v16_record(1, "CONDUCTOR", "COPPER", "1.4 MIL", etch=2)),
     "do not match"),                                                   # wrong copper order
    (lambda r: r.__setitem__(4, v16_record(2, "DIELECTRIC", "PREG-B", "0 MIL")),
     "no dielectric"),
    (lambda r: r.__setitem__(2, v16_record(1, "CONDUCTOR", "COPPER", "1.4", etch=0)),
     "not plausible"),                                                  # 1.4 m of copper
    (lambda r: r.__setitem__(0, v16_record(4, "DIELECTRIC", "CORE-A", "1.2 MM")),
     "unit"),
    (lambda r: r.clear(), "no cross-section"),
])
def test_a_stack_that_fails_a_check_is_refused(change, reason):
    records = _four_layer_v16()
    change(records)
    with pytest.raises(StackupNotDecoded, match=reason):
        read_stackup(_fake_v16(records), b"", 4)


def test_copper_count_must_match_the_board():
    with pytest.raises(StackupNotDecoded, match="do not match"):
        read_stackup(_fake_v16(_four_layer_v16()), b"", 6)


def test_v17_table_that_does_not_fit_is_refused():
    brd, data = _fake_v17([v17_item(0, 0, 1, 0.0)], {1: "AIR"})
    with pytest.raises(StackupNotDecoded, match="does not fit"):
        read_stackup(brd, data[:200], 2)
    brd.blocks.append(SimpleNamespace(type=0x36, code=X36_LAYER_CODE, offset=64))
    with pytest.raises(StackupNotDecoded, match="not one"):
        read_stackup(brd, data, 2)
    brd.blocks = brd.blocks[:1]
    with pytest.raises(StackupNotDecoded, match="not one"):
        read_stackup(brd, data, 2)


def test_cautions():
    # A version with no reference, the cross-section of a new board, and one
    # Dk/Df under two material names.
    new = [v16_record(0, "SURFACE", "AIR", "0 MIL"),
           v16_record(1, "CONDUCTOR", "COPPER", "1.2 MIL", etch=0),
           v16_record(2, "DIELECTRIC", "FR-4", "8 MIL"),
           v16_record(3, "CONDUCTOR", "COPPER", "1.2 MIL", etch=1),
           v16_record(4, "SURFACE", "AIR", "0 MIL")]
    s = read_stackup(_fake_v16(new, FmtVer.V165), b"", 2)
    assert len(s.cautions) == 2
    assert "16.5" in s.cautions[0] and "new" in s.cautions[1]
    same = _four_layer_v16()
    same[0] = v16_record(4, "DIELECTRIC", "CORE-A", "1.2e-003", dk="3.9", df="0.02")
    (c,) = read_stackup(_fake_v16(same), b"", 4).cautions
    assert "CORE-A, PREG-B" in c and "3.9" in c


# --- into the importer ---------------------------------------------------------------------------

def _board(names: list[str]):
    layers = tuple(m.CopperLayer(i, n, False, 0) for i, n in enumerate(names))
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    outline = m.Contour(tuple(m.Line(pts[i], pts[(i + 1) % 4]) for i in range(4)))
    return m.Board("16.6", "", "MILS", layers, (m.Net(0, "GND"),), (), (), (), (), (), (),
                   (), outline, ())


def test_extract_uses_the_file_stackup(tmp_path):
    stack = read_stackup(_fake_v16(_four_layer_v16()), b"", 4)
    x = project_from_board(_board(["TOP", "GND", "PWR", "BOTTOM"]), tmp_path / "b.brd", stack)
    assert [s.layer_id for s in x.stackup] == [1, 2, 3, 32]
    assert [s.copper_thickness_mm for s in x.stackup] == pytest.approx(
        [1.4 * MIL, 0.01778, 0.01778, 1.4 * MIL])
    assert [s.dielectric_thickness_mm for s in x.stackup] == pytest.approx(
        [4 * MIL, 1.2, 4 * MIL, 0.0])
    assert [s.dielectric_dk for s in x.stackup] == [3.9, 4.2, 3.9, None]
    assert [s.dielectric_df for s in x.stackup] == [0.02, 0.015, 0.02, None]
    assert [(p.name, p.kind) for p in x.stack_plies] == [
        ("TOP", STACK_PLY_COPPER), ("Dielectric 1", STACK_PLY_DIELECTRIC),
        ("GND", STACK_PLY_COPPER), ("Dielectric 2", STACK_PLY_DIELECTRIC),
        ("PWR", STACK_PLY_COPPER), ("Dielectric 3", STACK_PLY_DIELECTRIC),
        ("BOTTOM", STACK_PLY_COPPER)]
    assert not uses_default_stackup(x.load_notes)
    assert "PREG-B, CORE-A" in x.load_notes[0] and "1.510 mm" in x.load_notes[0]

    from fysa.stackup import build_stackup
    st = build_stackup(x)
    assert st.notes == ()
    assert st.total_thickness_mm == pytest.approx(1.509880)
    assert st.layer(2).above.dk == 3.9 and st.layer(2).below.thickness_mm == pytest.approx(1.2)
    assert not any(p.dk_assumed for p in st.plies)


def test_extract_takes_outer_dielectrics_as_solder_mask(tmp_path):
    strings = {1: "AIR", 2: "COPPER", 3: "FR-4", 4: "SOLDERMASK"}
    items = [v17_item(0, 0, 1, 0.0), v17_item(1, 2, 4, 1.5e-5, dk=3.7, df=0.022),
             v17_item(2, 1, 2, 3.5e-5, etch=0), v17_item(3, 2, 3, 7.0e-4),
             v17_item(4, 2, 3, 0.0), v17_item(5, 2, 3, 8.0e-4, dk=4.0, df=0.01),
             v17_item(6, 1, 2, 3.5e-5, etch=1), v17_item(7, 2, 4, 1.5e-5, dk=3.7, df=0.022),
             v17_item(8, 0, 1, 0.0)]
    brd, data = _fake_v17(items, strings, capacity=12)
    x = project_from_board(_board(["TOP", "BOTTOM"]), tmp_path / "b.brd",
                           read_stackup(brd, data, 2))
    assert [(p.name, p.kind, round(p.thickness_mm, 4)) for p in x.stack_plies] == [
        ("Top Solder Mask", STACK_PLY_SOLDERMASK, 0.015), ("TOP", STACK_PLY_COPPER, 0.035),
        ("Dielectric 1 (1)", STACK_PLY_DIELECTRIC, 0.7),
        ("Dielectric 1 (2)", STACK_PLY_DIELECTRIC, 0.8),      # the 0 mm ply is left out
        ("BOTTOM", STACK_PLY_COPPER, 0.035),
        ("Bottom Solder Mask", STACK_PLY_SOLDERMASK, 0.015)]
    top = x.stackup[0]
    assert top.dielectric_thickness_mm == pytest.approx(1.5)
    assert top.dielectric_dk == pytest.approx((4.5 * 0.7 + 4.0 * 0.8) / 1.5)   # by thickness
    from fysa.stackup import build_stackup
    st = build_stackup(x)
    assert st.layer(1).mask.thickness_mm == pytest.approx(0.015)
    assert st.layer(32).mask.dk == 3.7


def test_unreadable_stackup_falls_back_to_the_default(tmp_path):
    x = project_from_board(_board(["TOP", "BOTTOM"]), tmp_path / "b.brd",
                           "a layer's thickness has a unit FYSA has not seen ('2 MM')")
    assert uses_default_stackup(x.load_notes)
    assert "2 MM" in x.load_notes[0]
    assert [s.copper_thickness_mm for s in x.stackup] == [0.035, 0.035]
    assert sum(p.thickness_mm for p in x.stack_plies) == pytest.approx(1.6)


def test_checklist_follows_the_stackup_source(tmp_path):
    from fysa.board import Board
    from fysa.project_file import ProjectFile
    from fysa.readiness import MEDIUM, find_gaps

    def ids(stack):
        path = tmp_path / "b.brd"
        board = Board(path=path, kind=ALLEGRO, extract=project_from_board(
            _board(["TOP", "GND", "PWR", "BOTTOM"]), path, stack))
        return {g.id: g for g in find_gaps(board, ProjectFile())}

    read = ids(read_stackup(_fake_v16(_four_layer_v16()), b"", 4))
    assert not {"stackup-thickness", "stackup-check", "stackup-dk", "stackup-df"} & set(read)
    unchecked = ids(read_stackup(_fake_v16(_four_layer_v16(), FmtVer.V164), b"", 4))
    assert "stackup-thickness" not in unchecked
    assert unchecked["stackup-check"].priority == MEDIUM
    assert "16.4" in unchecked["stackup-check"].detail
    assert "stackup-thickness" in ids("the file has no cross-section layer records")
    assert "stackup-check" not in ids(None)


# --- public boards ----------------------------------------------------------------------------------

def _public_root() -> Path:
    env = os.environ.get("ALLEGRO_BRD_TESTDATA")
    root = Path(env) if env else REPO.parent / "allegro-brd-decoder" / "testdata" / "kicad"
    if not (root / "boards").is_dir():
        pytest.skip("public Allegro test boards not downloaded "
                    "(allegro-brd-decoder: scripts/fetch_test_boards.py)")
    return root


def _public(rel: str) -> Path:
    path = _public_root() / "boards" / rel
    if not path.is_file():
        pytest.skip(f"public Allegro test board {rel} not downloaded")
    return path


def _checker():
    spec = importlib.util.spec_from_file_location(
        "check_allegro_stackup", REPO / "scripts" / "check_allegro_stackup.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("rel, version, layers, board_mil", [
    ("CutiePi_V2_3_v166/CutiePi_V2_3.brd", "16.6", 11, 47.2),
    ("BeagleBone-AI/BeagleBone-AI.brd", "17.2", 23, 61.905906),
])
def test_public_board_matches_cadence_extract(rel, version, layers, board_mil):
    """Every layer's thickness, material, conductor flag and name, and every
    dielectric's Dk, against the report Cadence's extracta wrote. The report
    rounds a thickness to 0.001 um, hence the 1 nm allowance."""
    check = _checker()
    path = _public(rel)
    alg = path.with_name(path.name + ".alg")
    if not alg.is_file():
        pytest.skip("the board's .alg extract is not downloaded")
    stack, names = check.decode(path)
    extract_mil, rows = check.read_extract(alg)
    assert stack.version == version
    n, worst_mm, problems = check.compare(stack, names, rows)
    assert (n, problems) == (layers, [])
    assert worst_mm < 1e-6
    assert extract_mil == pytest.approx(board_mil)
    assert stack.total_thickness_mm / MIL == pytest.approx(extract_mil, abs=2e-4)


@pytest.mark.parametrize("rel, version, copper, total_mm", [
    ("led_youtube/led_youtube.brd", "17.4", 2, 1.66096),
    ("ProiectBoard/ProiectBoard.brd", "16.6", 2, 1.522476),
    ("issue25654/MIPI_Camera_Sub.brd", "16.6", 4, 1.60052),
    ("BeagleBone_Black_RevC/BeagleBone_Black_RevC.brd", "17.2", 6, 1.5748),
    ("EVK_BaseBoard/EVK_BaseBoard.brd", "17.2", 8, 1.605026),
    ("ABX00162_UNOQ/20250806_UNOQ.brd", "17.5", 8, 0.9962),
    ("VCU118_REV2-0/8851_HW-U1-VCU118_REV2-0_071417.brd", "16.6", 22, 2.822956),
])
def test_public_board_stackup_is_read(rel, version, copper, total_mm):
    """No reference for these: the totals only pin what the reader gives."""
    stack, _names = _checker().decode(_public(rel))
    assert (stack.version, len(stack.copper)) == (version, copper)
    assert stack.total_thickness_mm == pytest.approx(total_mm, abs=1e-6)


def test_public_board_through_the_importer():
    x = extract_allegro_project(_public("EVK_BaseBoard/EVK_BaseBoard.brd"))
    assert not uses_default_stackup(x.load_notes) and not stackup_cautions(x.load_notes)
    assert "TU-768" in x.load_notes[0]
    kinds = [p.kind for p in x.stack_plies]
    assert kinds[0] == kinds[-1] == STACK_PLY_SOLDERMASK
    assert kinds.count(STACK_PLY_COPPER) == 8
    assert {(p.dk, p.df) for p in x.stack_plies if p.kind == STACK_PLY_DIELECTRIC} == {
        (4.4, 0.019)}
    assert x.stack_plies[1].thickness_mm == pytest.approx(1.5 * MIL)


# --- the private board ------------------------------------------------------------------------------

@pytest.mark.private
def test_private_board_stackup_is_read(tmp_path):
    env = os.environ.get("ALLEGRO_BRD_PRIVATE")
    if not env or not Path(env).is_file():
        pytest.skip("ALLEGRO_BRD_PRIVATE is not set")
    copy = tmp_path / "board.brd"
    shutil.copyfile(env, copy)
    x = extract_allegro_project(copy)
    assert not uses_default_stackup(x.load_notes)
    copper = [p for p in x.stack_plies if p.kind == STACK_PLY_COPPER]
    assert len(copper) == len(x.stackup)
    assert all(0.002 <= p.thickness_mm <= 0.6 for p in copper)
    assert all(p.thickness_mm > 0 and p.dk is not None and p.df is not None
               for p in x.stack_plies if p.kind != STACK_PLY_COPPER)
    from fysa.stackup import build_stackup
    assert build_stackup(x).notes == ()
    assert isinstance(_checker().decode(copy)[0], AllegroStackup)
