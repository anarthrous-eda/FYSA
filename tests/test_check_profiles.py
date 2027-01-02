"""Board check limit profiles: the files, and the two windows."""
from __future__ import annotations

import json

import pytest

from fysa.boardcheck import CheckSetup
from fysa.boardcheck import profiles as pf

TIGHT = {"X2.height": 4.0, "S1.gap": 0.1}
LOOSE = {"X2.height": 2.0}


def test_a_profile_file_goes_round(tmp_path):
    f = pf.write(tmp_path / "ours", {"Tight": TIGHT, "FYSA's": {}})
    assert f.name == "ours.json"
    got = pf.read(f)
    assert got.profiles == {"Tight": TIGHT, "FYSA's": {}} and not got.notes


def test_the_users_profiles_are_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "store_path", lambda: tmp_path / "new" / "p.json")
    assert pf.load() == {}
    pf.save({"Tight": TIGHT})
    assert pf.load() == {"Tight": TIGHT}
    pf.store_path().write_text("{", encoding="utf-8")
    with pytest.raises(pf.ProfileError):        # not taken for an empty list and saved over
        pf.load()


def test_names():
    assert pf.clean_name("  Tight \n one ") == "Tight one"
    for bad in ("", "  ", "x" * 81, "a\x00b", "fysa's own limits"):
        with pytest.raises(pf.ProfileError):
            pf.clean_name(bad)
    have = {"Tight": TIGHT}
    assert pf.find(have, "TIGHT") == "Tight"
    pf.put(have, "tight", LOOSE)
    assert have == {"tight": LOOSE}


@pytest.mark.parametrize("text", [
    "nonsense", "[]", "{}", '{"format": "fysa-settings", "settings": {}}',
    '{"format": "fysa-board-check-profiles", "version": 1, "profiles": []}',
    '{"format": "fysa-board-check-profiles", "version": 2, "profiles": {}}'])
def test_another_file_is_refused(tmp_path, text):
    f = tmp_path / "x.json"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(pf.ProfileError):
        pf.read(f)


def test_what_cannot_be_used_is_reported(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"format": pf.FORMAT, "version": 1, "profiles": {
        "Tight": {"X2.height": 4, "Z9.none": 1, "S1.gap": -1}, "tight": {}, "": {}, "List": []}}),
        encoding="utf-8")
    got = pf.read(f)
    assert got.profiles == {"Tight": {"X2.height": 4.0}} and len(got.notes) == 4
    assert "Z9.none" in got.notes[0] and "S1.gap" in got.notes[0]


def test_the_project_keeps_the_profiles_name():
    s = CheckSetup(limits=dict(TIGHT), profile="Tight")
    assert CheckSetup.from_dict(s.to_dict()) == s
    assert CheckSetup.from_dict({"profile": 3}).profile == ""


# --- the windows -------------------------------------------------------------------

def _tick(table, name, on=True):
    from PySide6.QtCore import Qt
    table.item(table.names.index(name), 0).setCheckState(
        Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)


def _ok(dlg):
    from PySide6.QtWidgets import QDialogButtonBox
    return dlg.buttons.button(QDialogButtonBox.StandardButton.Ok)


@pytest.fixture
def app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_export_lists_every_profile(app):
    from fysa.viewer.check_profiles_dialog import ExportProfilesDialog
    d = ExportProfilesDialog({"Tight": TIGHT, "Loose": LOOSE})
    assert d.chosen() == ["Loose", "Tight"]
    _tick(d.table, "Loose", False)
    assert d.chosen() == ["Tight"] and _ok(d).text() == "Export 1 profile…"
    _tick(d.table, "Tight", False)
    assert not _ok(d).isEnabled()


def test_import_warns_before_it_overwrites(app, tmp_path):
    from fysa.viewer.check_profiles_dialog import ImportProfilesDialog
    d = ImportProfilesDialog(pf.ProfileFile(tmp_path / "x.json", profiles={
        "tight": LOOSE, "New": {}}), {"Tight": TIGHT, "Mine": {}})
    assert d.chosen() == ["New"] and not d.warning.text()       # a clash starts unticked
    assert d.current.names == ["Mine", "Tight"]
    _tick(d.incoming, "tight")
    assert d.overwritten() == ["Tight"] and "overwrites 1 profile of yours: Tight" in \
        d.warning.text()
    assert d.current.item(1, 2).text() == "Overwritten" and d.current.item(0, 2).text() == "Kept"
    assert _ok(d).text() == "Import 2 profiles, overwriting 1"
    _tick(d.incoming, "tight", False)
    assert not d.warning.text() and d.current.item(1, 2).text() == "Kept"
