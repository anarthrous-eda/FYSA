# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_safe_paths.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) tests/test_safe_paths.py on its
# fix/security-audit branch (from commit a0b699c). AGPL-3.0-or-later; see NOTICE.
"""Paths that come from a design or project file."""
import json

import pytest

from fysa import safe_paths
from fysa.cli import main
from fysa.project_file import ProjectFile, other_shares, project_path_for
from fysa.safe_paths import (
    OtherComputerError,
    allow_share,
    base_name,
    file_name,
    is_inside,
    network_share,
    on_other_share,
    without_folders,
)


@pytest.mark.parametrize("path, share", [
    (r"\\srv\boards\a.SchDoc", "//srv/boards"),
    ("//SRV/Boards/a", "//srv/boards"),
    (r"\/srv\boards\a", "//srv/boards"),
    (r"\\?\UNC\srv\boards\a", "//srv/boards"),
    (r"\\srv@80\x\a", "//srv@80/x"),
    ("  \\\\srv\\x\\a", "//srv/x"),
])
def test_network_share_is_found_however_it_is_written(path, share):
    assert network_share(path) == share


@pytest.mark.parametrize("path", [
    "", None, "a.SchDoc", r"..\shared\a.SchDoc", r"D:\boards\a", "/home/a", r"\a"])
def test_local_paths_have_no_share(path):
    assert network_share(path) is None


def test_device_paths_count_as_another_computer():
    for path in (r"\\?\C:\a", r"\\.\pipe\a", r"\??\UNC\srv\x\a"):
        assert on_other_share(path, r"C:\boards\b.PrjPcb"), path


def test_a_design_on_a_server_may_use_its_own_share():
    assert not on_other_share(r"\\srv\boards\lib\a", r"\\SRV\boards\b\b.PrjPcb")
    assert on_other_share(r"\\other\boards\a", r"\\srv\boards\b\b.PrjPcb")


@pytest.fixture
def no_shares(monkeypatch):
    monkeypatch.setattr(safe_paths, "_allowed", set())


@pytest.mark.parametrize("doc", [
    {"design_path": r"\\srv\boards\a.PrjPcb"},
    {"models": {"parts": {"U1": {"ibis": "//srv/boards/a.ibs"}}}},
])
def test_project_file_that_names_another_computer_is_refused(tmp_path, no_shares, doc):
    path = tmp_path / "a.fysa"
    ProjectFile().save(path)
    full = json.loads(path.read_text(encoding="utf-8")) | doc
    path.write_text(json.dumps(full), encoding="utf-8")
    assert other_shares(path) == ["//srv/boards"]
    with pytest.raises(OtherComputerError) as e:
        ProjectFile.load(path)
    assert e.value.share == "//srv/boards"
    ProjectFile.load(path, allow_shares=True)
    allow_share("//SRV/boards")             # the user said yes
    assert other_shares(path) == []
    ProjectFile.load(path)


def test_the_command_line_names_the_share_to_allow(tmp_path, no_shares, capsys):
    design = tmp_path / "a.kicad_pcb"
    design.write_text("(kicad_pcb)")
    path = project_path_for(design)
    ProjectFile().save(path)
    doc = json.loads(path.read_text(encoding="utf-8")) | {"models": {"pdn": {"touchstone": "//srv/boards/a.s2p"}}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert main(["summary", str(design)]) == 2
    assert "--allow-share //srv/boards" in capsys.readouterr().err


def test_is_inside_follows_dots(tmp_path):
    assert is_inside(tmp_path / "a" / "b", tmp_path)
    assert not is_inside(tmp_path / "a" / ".." / ".." / "b", tmp_path)
    assert not is_inside(tmp_path, None)


@pytest.mark.parametrize("text", ["../x", r"..\x", r"\\srv\x", "a/b", "C:x", "CON", "nul.txt"])
def test_file_name_is_one_plain_name(text):
    name = file_name(text)
    assert not set(name) & set('/\\:') and name.upper() not in ("CON", "NUL.TXT")
    assert not name.startswith(".")


@pytest.mark.parametrize("text, short", [
    (r"Couldn't read C:\Users\Ann Lee\my boards\x y.PcbDoc (bad)",
     "Couldn't read x y.PcbDoc (bad)"),
    ("/home/a b/c.kicad_pcb: failed", "c.kicad_pcb: failed"),
    (r"\\srv\share\a\b.pkl", "b.pkl"),
    ("No log at /x/y (z) and /q/r/s.txt", "No log at y (z) and s.txt"),
    ("3/4 of a mm, 1.2 V/ns, see https://a/b/c", None),
])
def test_without_folders(text, short):
    assert without_folders(text) == (text if short is None else short)


def test_base_name_reads_either_system():
    assert base_name(r"C:\a\b.PrjPcb") == base_name("/a/b.PrjPcb") == "b.PrjPcb"
    assert base_name(None) == ""
