"""Project file, stackup overrides, aggressor / victim tags."""
from __future__ import annotations

import json

import pytest

from tysa.cli import main
from tysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    RawStackPly,
)
from tysa.project_file import (
    PIN_DRIVER,
    TAG_AGGRESSOR,
    TAG_VICTIM,
    ProjectFile,
    load_beside,
    project_path_for,
    save_beside,
)
from tysa.stackup import build_stackup
from tysa.tags import aggressor_reason, resolve_tags, suggest_aggressors, tag_xnet
from tysa.xnets import build_extended_nets

from .design_builder import DesignBuilder


def test_project_round_trip(tmp_path):
    design = tmp_path / "board" / "x.PrjPcb"
    design.parent.mkdir()
    design.write_text("", encoding="utf-8")
    p = ProjectFile(design_path=str(design), variant="", xnet_rules={"max_series_ohm": 470.0})
    p.set_net_tag("SCLK", TAG_AGGRESSOR)
    p.set_net_tag("AIN", TAG_VICTIM)
    p.set_pin_role("U1", "12", PIN_DRIVER)
    p.stackup_overrides["Dielectric 1"] = {"dk": 4.0, "thickness_mm": 0.2}
    where = save_beside(p, design)
    assert where == project_path_for(design) == design.with_name("x.tysa")
    doc = json.loads(where.read_text(encoding="utf-8"))
    assert doc["design_path"] == "x.PrjPcb"          # relative to the file
    q = load_beside(design)
    assert q.design_path == str(design.resolve())
    assert q.variant == "" and q.net_tags == {"AIN": TAG_VICTIM, "SCLK": TAG_AGGRESSOR}
    assert q.pin_role("U1", "12") == PIN_DRIVER
    assert q.stackup_overrides == {"Dielectric 1": {"dk": 4.0, "thickness_mm": 0.2}}
    assert q.xnet_rules == {"max_series_ohm": 470.0}


def test_project_load_tolerates_bad_entries(tmp_path):
    f = tmp_path / "x.tysa"
    f.write_text(json.dumps({
        "schema_version": 1,
        "net_tags": {"A": "aggressor", "B": "nonsense"},
        "pin_roles": [{"designator": "U1", "pin": "1", "role": "bogus"}, "junk"],
        "stackup_overrides": {"P": {"dk": -1, "df": "x"}, "Q": {"dk": "4.2"}},
    }), encoding="utf-8")
    p = ProjectFile.load(f)
    assert p.net_tags == {"A": "aggressor"}
    assert p.pin_roles == []
    assert p.stackup_overrides == {"Q": {"dk": 4.2}}


def test_newer_schema_is_refused(tmp_path):
    f = tmp_path / "x.tysa"
    f.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(ValueError, match="newer version"):
        ProjectFile.load(f)


def test_new_project_when_none_saved(tmp_path):
    p = load_beside(tmp_path / "b.kicad_pcb")
    assert p.source_kind == "kicad" and p.net_tags == {}


def test_stackup_overrides_apply():
    b = DesignBuilder()
    b.plies = (RawStackPly("Top", STACK_PLY_COPPER, 0.035, layer_id=1),
               RawStackPly("core", STACK_PLY_DIELECTRIC, 1.5),          # no Dk
               RawStackPly("Bottom", STACK_PLY_COPPER, 0.035, layer_id=32))
    st = build_stackup(b.project(), {"core": {"dk": 3.9, "thickness_mm": 1.0},
                                     "Top": {"dk": 9.0, "thickness_mm": 0.07},
                                     "gone": {"dk": 4.0}})
    core = st.plies[1]
    assert core.dk == 3.9 and not core.dk_assumed and core.thickness_mm == 1.0
    assert set(core.overridden) == {"dk", "thickness_mm"}
    top = st.copper[0]
    assert top.thickness_mm == 0.07 and st.plies[0].dk is None   # no Dk on copper
    assert st.copper[1].z_top_mm == pytest.approx(0.07 + 1.0)
    assert any("gone" in n for n in st.notes)


def test_board_stackup_overrides_rebuild(sandbox):
    from dataclasses import replace
    board = replace(sandbox)        # a fresh Board sharing the extract
    before = board.stackup.copper[0].below
    assert before is not None
    board.set_stackup_overrides({"Dielectric 2": {"dk": 3.0}})
    after = board.stackup.copper[0].below
    assert after is not None and after.dk == pytest.approx(3.0)


@pytest.mark.parametrize("name", [
    "SCLKZ9", "MOSI_B2", "MISO4", "CS7", "CS5_FLASH", "QSPI_DQ2", "SPI1_SCK",
    "nCS_ADC", "ADC_SDO", "FPGA_CLK", "MCLK",
])
def test_aggressor_names(name):
    assert aggressor_reason(name)


@pytest.mark.parametrize("name", [
    "CSENSE", "VSENSE2", "SDA", "SCL", "AIN_P", "SS", "SYNC", "COMP_K1", "OUT2_TRIM",
])
def test_not_aggressor_names(name):
    assert aggressor_reason(name) is None


def _spi_board():
    b = DesignBuilder()
    b.part("U1", "MCU", {"1": "SCLK_MCU", "2": "AIN"})
    b.part("U2", "ADC", {"1": "SCLK", "2": "AIN_RAW"})
    b.part("R1", "33R", {"1": "SCLK_MCU", "2": "SCLK"})
    b.part("R2", "100R", {"1": "AIN_RAW", "2": "AIN"})
    return b.board()


def test_suggest_and_tag_extended_nets():
    board = _spi_board()
    res = build_extended_nets(board)
    sugg = suggest_aggressors(board, res)
    assert [(s.xnet, s.reason) for s in sugg] == [("SCLK", "clock")]
    tags: dict[str, str] = {"SCLK_MCU": TAG_AGGRESSOR}       # tagged on the far side
    r = resolve_tags(tags, res)
    assert r.of("SCLK") == TAG_AGGRESSOR
    assert suggest_aggressors(board, res, r.by_xnet) == []
    tag_xnet(tags, res, "AIN", TAG_VICTIM)
    assert resolve_tags(tags, res).victims == ["AIN"]
    tag_xnet(tags, res, "SCLK", None)
    assert tags == {"AIN": TAG_VICTIM}


def test_conflicting_and_stale_tags():
    res = build_extended_nets(_spi_board())
    r = resolve_tags({"SCLK": TAG_AGGRESSOR, "SCLK_MCU": TAG_VICTIM, "OLD": TAG_VICTIM}, res)
    assert r.of("SCLK") is None and r.conflicts == ("SCLK",)
    assert r.unknown_nets == ("OLD",)


def test_cli_tags_set_and_saved(tmp_path, capsys):
    import shutil

    from .conftest import KICAD_SANDBOX
    board = tmp_path / KICAD_SANDBOX.name
    shutil.copy(KICAD_SANDBOX, board)
    # The KiCad sandbox has only +5V and GND; tag a net that isn't signal.
    with pytest.raises(SystemExit, match="not a signal net"):
        main(["tags", str(board), "--set", "+5V", "victim"])
    assert main(["tags", str(board), "--suggest"]) == 0
    assert "Aggressors (0)" in capsys.readouterr().out
    assert not (tmp_path / "KiCad_Sandbox.tysa").exists()
