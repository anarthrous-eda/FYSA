"""FYSA was called TYSA: the old project files still work."""
from __future__ import annotations

from fysa import project_file as pf


def test_tysa_project_file_beside_design_is_loaded(tmp_path):
    design = tmp_path / "board.kicad_pcb"
    design.write_text("")
    pf.ProjectFile(design_path=str(design)).save(tmp_path / "board.tysa")
    got = pf.load_beside(design)
    assert got.design_path == str(design.resolve())
    # The next save writes the new name.
    pf.save_beside(got, design)
    assert (tmp_path / "board.fysa").is_file()
