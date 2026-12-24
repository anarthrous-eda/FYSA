"""Opening a file that names one on another computer asks first."""
from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox

from fysa import safe_paths
from fysa.viewer import prefs, share_prompt

SHARE = "//elsewhere/models"


@pytest.fixture(autouse=True)
def _nothing_allowed(monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(safe_paths, "_allowed", set())
    saved: list[str] = []
    monkeypatch.setattr(share_prompt, "load_allowed_shares", lambda: list(saved))
    monkeypatch.setattr(share_prompt, "save_allowed_share", saved.append)
    return saved


def _answer(monkeypatch, button):
    asked: list[str] = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda _p, _t, text, *a: asked.append(text) or button)
    return asked


def _whatif(tmp_path):
    from fysa.prelayout.templates import make
    p = tmp_path / "link.whatif"
    make("lvds").save(p)
    doc = json.loads(p.read_text(encoding="utf-8"))
    driver = next(b for b in doc["blocks"] if b["type"] == "driver")
    driver["params"].update(source="ibis", ibis_file=SHARE + "/buf.ibs")
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def test_a_project_file_naming_a_server_asks_once(monkeypatch, tmp_path, _nothing_allowed):
    from fysa.project_file import project_path_for
    from fysa.viewer.window import FysaWindow
    design = tmp_path / "board.kicad_pcb"
    project_path_for(design).write_text(json.dumps(
        {"schema_version": 1, "models": {"pdn_files": [{"touchstone": SHARE + "/a.s2p"}]}}),
        encoding="utf-8")
    w = FysaWindow()
    try:
        asked = _answer(monkeypatch, QMessageBox.StandardButton.No)
        assert not w._shares_allowed(design)
        assert len(asked) == 1 and SHARE in asked[0] and _nothing_allowed == []
        asked = _answer(monkeypatch, QMessageBox.StandardButton.Yes)
        assert w._shares_allowed(design)
        assert w._shares_allowed(design) and len(asked) == 1
        assert _nothing_allowed == [SHARE]
    finally:
        w.close()


def test_a_whatif_file_naming_a_server_asks(monkeypatch, tmp_path):
    from fysa.viewer.prelayout.window import PrelayoutWindow
    path = _whatif(tmp_path)
    w = PrelayoutWindow()
    try:
        asked = _answer(monkeypatch, QMessageBox.StandardButton.No)
        assert not w.open_file(path)
        assert SHARE in asked[0]
    finally:
        w.setWindowModified(False)
        w.close()


def test_the_answer_is_kept(monkeypatch):
    monkeypatch.undo()
    prefs.save_allowed_share(SHARE)
    prefs.save_allowed_share(SHARE)
    assert prefs.load_allowed_shares().count(SHARE) == 1
