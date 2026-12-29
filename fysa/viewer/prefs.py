"""Persisted viewer preferences (QSettings), as FYPA keeps them
(:mod:`fypa.viewer.prefs`), under FYSA's own application name so the two
products' settings stay apart.

Only the preferences the FYSA viewer uses are here: theme, table export,
recent designs, and the aggressor / victim colours.
"""
from __future__ import annotations

import logging

_THEME_QS_ORG = "CopperTree"
_THEME_QS_APP = "FYSA"
#: The application name before the rename to FYSA (the tool was TYSA).
_LEGACY_QS_APP = "TYSA"
_THEME_QS_KEY = "ui/theme"
_COLOUR_SCHEME_QS_KEY = "ui/colour_scheme"
THEME_MODES = ("dark", "light")
COLOUR_SCHEMES = ("original", "blue")

_TABLE_EXPORT_PLAIN_QS_KEY = "ui/table_export_plain_numbers"
_TABLE_EXPORT_EXCEL_QS_KEY = "ui/table_export_excel_text"
_SHOW_SCALE_BAR_QS_KEY = "ui/show_scale_bar"
_RECENT_QS_KEY = "files/recent_designs"
_ALLOWED_SHARES_QS_KEY = "files/allowed_shares"
RECENT_MAX = 10

log = logging.getLogger(__name__)


def _settings():
    """FYSA's settings store. Built with the *default format* rather than the
    ``QSettings(org, app)`` shortcut, which always uses the native store
    (the registry on Windows) - so a test that points the default format at
    a temporary INI file really keeps its settings out of the user's."""
    from PySide6.QtCore import QSettings
    return QSettings(QSettings.defaultFormat(), QSettings.Scope.UserScope,
                     _THEME_QS_ORG, _THEME_QS_APP)


def migrate_legacy_settings() -> bool:
    """Copy the preferences saved under the old name (TYSA) to FYSA's, once:
    only when FYSA has none yet. Returns True when anything was copied."""
    try:
        from PySide6.QtCore import QSettings
        new = _settings()
        if new.allKeys():
            return False
        old = QSettings(QSettings.defaultFormat(), QSettings.Scope.UserScope,
                        _THEME_QS_ORG, _LEGACY_QS_APP)
        keys = old.allKeys()
        for key in keys:
            new.setValue(key, old.value(key))
        new.sync()
        return bool(keys)
    except Exception:  # noqa: BLE001 - never stop the app over old settings
        log.debug("Could not copy the TYSA settings", exc_info=True)
        return False


def _load_bool(key: str, default: bool) -> bool:
    try:
        val = _settings().value(key, default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        return bool(int(val))
    except Exception as e:  # noqa: BLE001 - a bad setting must not stop the app
        log.debug("Could not read preference %s (%s); using default.", key, e)
    return default


def _save(key: str, value) -> None:
    try:
        _settings().setValue(key, value)
    except Exception as e:  # noqa: BLE001
        log.debug("Could not persist preference %s (%s); ignoring.", key, e)


def _load_choice(key: str, choices: tuple[str, ...]) -> str:
    try:
        value = _settings().value(key, choices[0])
        if value in choices:
            return value
    except Exception as e:  # noqa: BLE001
        log.debug("Could not read preference %s (%s), using default.", key, e)
    return choices[0]


def load_theme_mode() -> str:
    return _load_choice(_THEME_QS_KEY, THEME_MODES)


def save_theme_mode(mode: str) -> None:
    _save(_THEME_QS_KEY, mode)


def load_colour_scheme() -> str:
    return _load_choice(_COLOUR_SCHEME_QS_KEY, COLOUR_SCHEMES)


def save_colour_scheme(scheme: str) -> None:
    _save(_COLOUR_SCHEME_QS_KEY, scheme)


_FIELD_COLOURS_QS_KEY = "ui/field_colours"
#: As fysa.plot_style.FIELD_MAPS, the default first.
FIELD_COLOURS = ("purple_yellow", "dark_yellow", "blue_orange")


def load_field_colours() -> str:
    """The calculator's field plot colours."""
    return _load_choice(_FIELD_COLOURS_QS_KEY, FIELD_COLOURS)


def save_field_colours(name: str) -> None:
    _save(_FIELD_COLOURS_QS_KEY, name)


def load_allowed_shares() -> list[str]:
    """The servers' shares the user let designs name files on."""
    try:
        got = _settings().value(_ALLOWED_SHARES_QS_KEY, "")
        return [s for s in str(got or "").split("\n") if s]
    except Exception as e:  # noqa: BLE001 - asked again
        log.debug("Could not read the allowed shares (%s).", e)
        return []


def save_allowed_share(share: str) -> None:
    _save(_ALLOWED_SHARES_QS_KEY, "\n".join(sorted({*load_allowed_shares(), share})))


_FIND_ZOOM_QS_KEY = "ui/find_zoom_to"


def load_find_zoom() -> bool:
    """Whether Find (fysa.viewer.find_bar) zooms to the part it finds.
    Default: yes."""
    return _load_bool(_FIND_ZOOM_QS_KEY, True)


def save_find_zoom(enabled: bool) -> None:
    _save(_FIND_ZOOM_QS_KEY, bool(enabled))


def load_table_export_plain_numbers() -> bool:
    """Whether table exports write plain numbers (default: as shown)."""
    return _load_bool(_TABLE_EXPORT_PLAIN_QS_KEY, False)


def save_table_export_plain_numbers(enabled: bool) -> None:
    _save(_TABLE_EXPORT_PLAIN_QS_KEY, bool(enabled))


def load_table_export_excel_text() -> bool:
    """Whether table exports protect text from Excel (default: yes)."""
    return _load_bool(_TABLE_EXPORT_EXCEL_QS_KEY, True)


def save_table_export_excel_text(enabled: bool) -> None:
    _save(_TABLE_EXPORT_EXCEL_QS_KEY, bool(enabled))


# --- recent designs ------------------------------------------------------------
#
# As FYPA keeps its recent-projects list (fypa/viewer/prefs.py): a JSON list of
# entries, newest first, each ``{"kind": "design", "path": ...}``, and
# listeners so every Recent panel follows a change made anywhere. FYSA opens
# designs only (Altium projects / boards and KiCad boards); the chip shows
# which. The older plain list of paths is read and converted.

_RECENT_PROJECTS_QS_KEY = "projects/recent"
_RECENT_PANEL_EXPANDED_QS_KEY = "ui/launcher_recent_panel_expanded"
_RECENT_LISTENERS: list = []


def add_recent_projects_listener(callback) -> None:
    if callback not in _RECENT_LISTENERS:
        _RECENT_LISTENERS.append(callback)


def remove_recent_projects_listener(callback) -> None:
    try:
        _RECENT_LISTENERS.remove(callback)
    except ValueError:
        pass


def _notify_recent_listeners() -> None:
    for cb in list(_RECENT_LISTENERS):
        try:
            cb()
        except RuntimeError:          # the listening widget is gone
            remove_recent_projects_listener(cb)
        except Exception as e:  # noqa: BLE001
            log.debug("Recent-projects listener failed (%s); ignoring.", e)


def _key(path: str) -> str:
    return path.replace("\\", "/").lower()


def load_recent_projects() -> list[dict]:
    """The recent designs, newest first."""
    import json
    try:
        qs = _settings()
        raw = qs.value(_RECENT_PROJECTS_QS_KEY, None)
        if raw is None:
            old = qs.value(_RECENT_QS_KEY, [])      # the earlier plain list
            if isinstance(old, str):
                old = [old]
            return [{"kind": "design", "path": str(v)} for v in (old or []) if v][:RECENT_MAX]
        data = json.loads(raw) if isinstance(raw, str) else []
    except Exception as e:  # noqa: BLE001
        log.debug("Could not read recent designs (%s); using an empty list.", e)
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            out.append({"kind": "design", "path": item["path"]})
    return out[:RECENT_MAX]


def _save_recent_projects(entries: list[dict]) -> None:
    import json
    _save(_RECENT_PROJECTS_QS_KEY, json.dumps(entries[:RECENT_MAX]))
    _notify_recent_listeners()


def load_recent_designs() -> list[str]:
    """The recent designs' paths, newest first."""
    return [e["path"] for e in load_recent_projects()]


def add_recent_design(path: str) -> list[str]:
    """Put *path* at the top of the recent list; returns the new list."""
    entries = [e for e in load_recent_projects() if _key(e["path"]) != _key(path)]
    entries.insert(0, {"kind": "design", "path": path})
    _save_recent_projects(entries)
    return [e["path"] for e in entries[:RECENT_MAX]]


def remove_recent_project_entry(entry: dict) -> None:
    remove_recent_project_entries([entry])


def remove_recent_project_entries(entries) -> None:
    """Drop several entries in one write (one listener refresh)."""
    gone = {_key(e.get("path", "")) for e in entries}
    _save_recent_projects([e for e in load_recent_projects()
                           if _key(e["path"]) not in gone])


def clear_recent_projects() -> None:
    _save_recent_projects([])


def recent_entry_exists(entry: dict) -> bool:
    from pathlib import Path
    return Path(entry.get("path", "")).exists()


def recent_project_label(entry: dict) -> str:
    """``Board.PrjPcb - folder`` (FYPA's form)."""
    from pathlib import Path
    p = Path(entry["path"])
    parent = p.parent.name
    return f"{p.name} - {parent}" if parent else p.name


def recent_project_tooltip(entry: dict) -> str:
    return entry.get("path", "")


def load_recent_panel_expanded() -> bool:
    """Whether the launcher's Recent side panel was left expanded."""
    return _load_bool(_RECENT_PANEL_EXPANDED_QS_KEY, False)


def save_recent_panel_expanded(expanded: bool) -> None:
    _save(_RECENT_PANEL_EXPANDED_QS_KEY, bool(expanded))


# --- aggressor / victim colours ---------------------------------------------
#
# Provisional defaults, not yet settled: purple and yellow belong to
# driver and receiver markers and red is kept for violations, so aggressors
# are orange and victims sky blue - a pair that stays apart under red-green
# colour blindness. The net lists also mark the tag in text, not colour only.
DEFAULT_AGGRESSOR_COLOUR = "#ff8c1a"
DEFAULT_VICTIM_COLOUR = "#4da6ff"
_COLOUR_QS_KEYS = {"aggressor": "colours/aggressor", "victim": "colours/victim"}
_COLOUR_DEFAULTS = {"aggressor": DEFAULT_AGGRESSOR_COLOUR, "victim": DEFAULT_VICTIM_COLOUR}


def load_tag_colour(tag: str) -> str:
    try:
        val = _settings().value(_COLOUR_QS_KEYS[tag], _COLOUR_DEFAULTS[tag])
        if isinstance(val, str) and val.startswith("#"):
            return val
    except Exception:  # noqa: BLE001
        pass
    return _COLOUR_DEFAULTS[tag]


def save_tag_colour(tag: str, colour: str) -> None:
    _save(_COLOUR_QS_KEYS[tag], colour)


def load_section_folded(key: str) -> bool:
    """Whether the Board sidebar's section *key* is folded away. Default: open."""
    return _load_bool(f"ui/section_folded_{key}", False)


def save_section_folded(key: str, folded: bool) -> None:
    _save(f"ui/section_folded_{key}", bool(folded))


def view_option(name: str, default: bool = False) -> bool:
    """A remembered on / off choice of the board view: ``ortho``, ``captions``."""
    return _load_bool("viewer/" + name, default)


def save_view_option(name: str, on: bool) -> None:
    _save("viewer/" + name, bool(on))


def view_choice(name: str) -> str:
    """A remembered choice of the board view, "" for none: ``mask``."""
    return str(_settings().value("viewer/" + name, "") or "")


def save_view_choice(name: str, value: str) -> None:
    _save("viewer/" + name, value)


def load_show_scale_bar() -> bool:
    """Whether the 2D board view shows its scale bar. Default: yes."""
    return _load_bool(_SHOW_SCALE_BAR_QS_KEY, True)


def save_show_scale_bar(enabled: bool) -> None:
    _save(_SHOW_SCALE_BAR_QS_KEY, bool(enabled))


# --- updates ---------------------------------------------------------------------
#
# Updates of an installed Windows copy (fysa.updates). They belong to this
# computer's copy, so Export Settings leaves them out.

_UPDATE_CHANNEL_QS_KEY = "updates/channel"
_UPDATE_AUTO_CHECK_QS_KEY = "updates/check_automatically"
_UPDATE_OFFERED_QS_KEY = "updates/offered_version"
_UPDATE_OFFERED_AT_QS_KEY = "updates/offered_at"
_UPDATE_SKIPPED_QS_KEY = "updates/skipped_version"


def load_update_channel() -> str:
    """The update channel's key; Stable unless another valid one was saved."""
    from fysa.updates import CHANNELS
    return _load_choice(_UPDATE_CHANNEL_QS_KEY, tuple(CHANNELS))


def save_update_channel(key: str) -> None:
    _save(_UPDATE_CHANNEL_QS_KEY, key)


def load_update_auto_check() -> bool:
    """Whether an installed FYSA looks for updates by itself. Default: yes."""
    return _load_bool(_UPDATE_AUTO_CHECK_QS_KEY, True)


def save_update_auto_check(enabled: bool) -> None:
    _save(_UPDATE_AUTO_CHECK_QS_KEY, bool(enabled))


def load_offered_update() -> tuple[str, float]:
    """The version last offered, and when (seconds since 1970); 0 for never."""
    try:
        settings = _settings()
        return (str(settings.value(_UPDATE_OFFERED_QS_KEY, "") or ""),
                float(str(settings.value(_UPDATE_OFFERED_AT_QS_KEY, 0))))
    except Exception as e:  # noqa: BLE001 - a bad setting must not stop the app
        log.debug("Could not read the last update offer (%s); taken as never.", e)
        return "", 0.0


def save_offered_update(version: str, when: float) -> None:
    _save(_UPDATE_OFFERED_QS_KEY, version)
    _save(_UPDATE_OFFERED_AT_QS_KEY, float(when))


def load_skipped_update() -> str:
    try:
        return str(_settings().value(_UPDATE_SKIPPED_QS_KEY, "") or "")
    except Exception as e:  # noqa: BLE001
        log.debug("Could not read the skipped update (%s); none skipped.", e)
        return ""


def save_skipped_update(version: str) -> None:
    _save(_UPDATE_SKIPPED_QS_KEY, version)
