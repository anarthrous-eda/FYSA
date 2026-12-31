# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_packaged_paths.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) tests/test_packaged_paths.py at
# commit 3b5aaeb, with names
# and cache folder changed for FYSA.
# AGPL-3.0-or-later; see NOTICE.
"""A packaged FYSA writes nothing into its own program folder.

An installer replaces that whole folder on every update, so the cache, the log
and an opened example must live in the user's own FYSA folder.
"""
import glob
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fysa import examples
from fysa.app_dirs import user_data_dir

REPO_ROOT = Path(__file__).resolve().parents[1]

_PRINT_PATHS = """
import sys
if sys.argv[1] == "frozen":
    sys.frozen = True
from fysa.board import writable_cache_root
print(writable_cache_root())
"""


def _paths(mode: str, local: Path) -> list[str]:
    env = {**os.environ, "LOCALAPPDATA": str(local)}
    out = subprocess.run(
        [sys.executable, "-c", _PRINT_PATHS, mode], cwd=REPO_ROOT, check=True,
        capture_output=True, text=True, env=env)
    return out.stdout.splitlines()[-1:]


def test_packaged_build_keeps_its_caches_in_the_user_folder(tmp_path):
    assert _paths("frozen", tmp_path) == [
        str(tmp_path / "FYSA" / "cache")]


def test_source_checkout_keeps_its_cache_in_the_checkout(tmp_path):
    assert _paths("source", tmp_path) == [str(REPO_ROOT / ".cache")]


def test_user_folder_without_localappdata(monkeypatch, tmp_path):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert user_data_dir() == tmp_path / ".cache" / "FYSA"


@pytest.fixture
def shipped(monkeypatch, tmp_path):
    """A packaged FYSA with one example; returns its main file."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    main = tmp_path / "program" / "ExampleDesigns" / "Board" / "Board.PrjPcb"
    main.parent.mkdir(parents=True)
    main.write_text("project 1", encoding="utf-8")
    (main.parent / "Board.PcbDoc").write_text("board 1", encoding="utf-8")
    return main


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_source_checkout_opens_the_example_in_place(tmp_path):
    main = tmp_path / "Board.PrjPcb"
    assert examples.working_copy(main, tmp_path / "copies") == main
    assert not (tmp_path / "copies").exists()


def test_packaged_build_opens_a_copy(shipped, tmp_path):
    copy = examples.working_copy(shipped, tmp_path / "copies")
    assert copy == tmp_path / "copies" / "Board" / "Board.PrjPcb"
    assert _text(copy) == "project 1"
    assert _text(copy.with_name("Board.PcbDoc")) == "board 1"
    assert examples.working_copy(shipped, tmp_path / "copies") == copy


def test_untouched_copy_follows_a_new_version(shipped, tmp_path):
    copy = examples.working_copy(shipped, tmp_path / "copies")
    shipped.write_text("project 2", encoding="utf-8")
    shipped.with_name("Board.PcbDoc").unlink()
    assert examples.working_copy(shipped, tmp_path / "copies") == copy
    assert _text(copy) == "project 2"
    assert not copy.with_name("Board.PcbDoc").exists()


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_a_changed_copy_is_never_touched(shipped, tmp_path, change):
    copy = examples.working_copy(shipped, tmp_path / "copies")
    board = copy.with_name("Board.PcbDoc")
    if change == "edit":
        board.write_text("my board", encoding="utf-8")
    elif change == "add":
        copy.with_name("Board.fysa").write_text("my setup", encoding="utf-8")
    else:
        board.unlink()
    before = {p.name: p.read_bytes() for p in copy.parent.iterdir()}
    shipped.write_text("project 2", encoding="utf-8")
    assert examples.working_copy(shipped, tmp_path / "copies") == copy
    assert {p.name: p.read_bytes() for p in copy.parent.iterdir()} == before


def test_a_folder_fysa_did_not_make_is_left_alone(shipped, tmp_path):
    mine = tmp_path / "copies" / "Board" / "notes.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="is missing"):
        examples.working_copy(shipped, tmp_path / "copies")
    assert [p.name for p in mine.parent.iterdir()] == ["notes.txt"]


def test_every_shipped_example_opens_from_its_copy(monkeypatch, tmp_path):
    """The projects name their design by a relative path, so a whole folder is
    copied, and two examples in one folder share one copy."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    shipped = [e.path for e in examples.example_designs()]
    assert shipped
    for path in shipped:
        copy = examples.working_copy(path, tmp_path)
        folder = examples._folder(path)
        assert folder.parent.name == "ExampleDesigns"
        assert copy == tmp_path / folder.name / path.relative_to(folder)
        assert examples._hashes(tmp_path / folder.name) == examples._hashes(folder)


def test_the_build_ships_every_example():
    """FYSA.spec's own file list, without running PyInstaller."""
    spec = (REPO_ROOT / "packaging" / "FYSA.spec").read_text(encoding="utf-8")
    start = spec.index("_assets = [")
    ns = {"os": os, "glob": glob, "_REPO_ROOT": str(REPO_ROOT)}
    exec(spec[start:spec.index("# cascadio ships", start)], ns)
    shipped = {Path(dest) / Path(src).name for src, dest in ns["_assets"]}
    for e in examples.example_designs():
        assert e.path.relative_to(REPO_ROOT) in shipped
        setup = e.path.with_suffix(".example.fysa")
        if setup.is_file():
            assert setup.relative_to(REPO_ROOT) in shipped
    for case in (REPO_ROOT / "ExampleDesigns").glob("Validation_*"):
        for name in ("README.md", "LICENSE"):
            if (case / name).is_file():
                assert (case / name).relative_to(REPO_ROOT) in shipped



def test_updates_are_off_in_a_source_checkout():
    """Neither needs the velopack package, which only Windows installs."""
    from fysa import updates
    updates.run_startup_hook()
    with pytest.raises(updates.UpdatesUnavailable):
        updates.check("stable")


def test_startup_hook_without_velopack(monkeypatch):
    from fysa import updates
    monkeypatch.setattr(updates, "is_packaged_windows", lambda: True)
    monkeypatch.setitem(sys.modules, "velopack", None)
    updates.run_startup_hook()
