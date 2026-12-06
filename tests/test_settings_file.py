"""Export / Import Settings (fysa.viewer.settings_file): a round trip, and the
files it refuses or reads in part. Settings live in a temporary INI store."""
from __future__ import annotations

import json

import pytest


@pytest.fixture
def store(tmp_path):
    """Point FYSA's settings at an empty INI store for one test."""
    from PySide6.QtCore import QSettings
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path / "qsettings"))


def test_round_trip(store, tmp_path):
    from fysa.viewer import prefs
    from fysa.viewer import settings_file as sf
    from fysa.viewer.prelayout import settings_tab as wp
    prefs.save_tag_colour("aggressor", "#123456")
    prefs.save_table_export_plain_numbers(True)
    wp._save(wp._DELAY_KEY, 900)
    prefs._save(prefs._THEME_QS_KEY, "light")
    prefs.add_recent_design("C:/designs/private.PrjPcb")
    prefs.save_recent_panel_expanded(True)
    f = sf.export_settings(tmp_path / "team.json")
    text = f.read_text(encoding="utf-8")
    assert "private" not in text and "expanded" not in text    # personal state stays out
    doc = json.loads(text)
    assert doc["format"] == "fysa-settings" and doc["version"] == 1
    assert doc["settings"]["colours"] == {"aggressor": "#123456",
                                          "victim": prefs.DEFAULT_VICTIM_COLOUR}
    assert doc["settings"]["whatif"] == {"live_autorun": True, "live_delay_ms": 900}

    # Back to the defaults, then import.
    prefs.save_tag_colour("aggressor", prefs.DEFAULT_AGGRESSOR_COLOUR)
    prefs.save_table_export_plain_numbers(False)
    wp._save(wp._DELAY_KEY, wp.DEFAULT_DELAY_MS)
    prefs._save(prefs._THEME_QS_KEY, "dark")
    parsed = sf.read_settings_file(f)
    assert not parsed.notes
    assert len(parsed.changes) == len(sf.SETTINGS)
    assert {c.setting.path for c in parsed.differing} == {
        "appearance.theme", "colours.aggressor", "table_export.plain_numbers",
        "whatif.live_delay_ms"}
    assert prefs.load_tag_colour("aggressor") == prefs.DEFAULT_AGGRESSOR_COLOUR  # unchanged
    done = sf.apply_changes(parsed.differing)
    assert len(done) == 4
    assert prefs.load_tag_colour("aggressor") == "#123456"
    assert prefs.load_table_export_plain_numbers() is True
    assert wp.live_delay_ms() == 900
    assert prefs._settings().value(prefs._THEME_QS_KEY) == "light"
    assert not sf.read_settings_file(f).differing               # all the same now


def test_unknown_names_and_bad_values_are_skipped(store, tmp_path):
    from fysa.viewer import settings_file as sf
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"format": "fysa-settings", "version": 7, "settings": {
        "appearance": {"theme": "purple"},
        "colours": {"aggressor": "orange", "victim": "#ABCDEF"},
        "whatif": {"live_autorun": "yes", "live_delay_ms": 10},
        "solver": {"magic": 1},
        "loose": 3}}), encoding="utf-8")
    parsed = sf.read_settings_file(f)
    assert [(c.setting.path, c.incoming) for c in parsed.changes] == [
        ("colours.victim", "#abcdef")]
    notes = "\n".join(parsed.notes)
    assert "newer FYSA" in notes
    for label in ("Theme", "Colours: aggressor", "What-if: Live re-runs after each edit",
                  "What-if: re-run after"):
        assert f"Skipped {label}:" in notes
    assert "'solver.magic'" in notes and "'loose'" in notes


@pytest.mark.parametrize("content, says", [
    ("not json", "not valid JSON"),
    ("[1, 2]", "not a FYSA settings file"),
    ('{"format": "fyta-settings", "version": 1, "settings": {}}', "FYTA settings file: "
                                                                  "import it in that tool"),
    ('{"format": "other", "settings": {}}', "not a FYSA settings file"),
])
def test_files_that_are_not_fysa_settings(store, tmp_path, content, says):
    from fysa.viewer import settings_file as sf
    f = tmp_path / "s.json"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(sf.SettingsFileError, match=says):
        sf.read_settings_file(f)
    with pytest.raises(sf.SettingsFileError, match="Could not read"):
        sf.read_settings_file(tmp_path / "missing.json")
