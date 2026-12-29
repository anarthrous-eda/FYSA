"""Export and import FYSA's settings as a file, so they can be shared with
another computer or another user.

Only the settings worth sharing are written, from the list below
(:data:`SETTINGS`): theme, colour scheme, the aggressor / victim colours, table export, and
how What-if's Live engine re-runs. Recent designs, recent IBIS files and
other personal state stay out. Each setting has a stable name in the file
(``colours.aggressor``), not the name it is stored under, so the store can
change without breaking an old file.

The file is JSON::

    {"format": "fysa-settings", "version": 1, "app": "FYSA 0.1.0",
     "exported": "2026-12-05T10:00:00", "settings": {"colours": {"aggressor": ...}}}

Importing is two steps: :func:`read_settings_file` checks the file and
compares it with the current settings (nothing changes yet), then
:func:`apply_changes` saves the ones the user chose. Unknown names are
skipped and reported; a bad value is reported and never saved.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fysa import __version__
from fysa.atomic_write import write_text
from fysa.viewer import prefs
from fysa.viewer.prelayout import settings_tab as whatif_prefs
from fysa.viewer.realistic import FINISHES, MASK_COLOURS, SILK_COLOURS

FORMAT = "fysa-settings"
VERSION = 1
SUFFIX = ".json"
DEFAULT_NAME = "FYSA settings.json"
FILE_FILTER = "FYSA settings (*.json);;All files (*)"
#: A settings file is a few kB; anything this big is not one.
MAX_BYTES = 1_000_000

log = logging.getLogger(__name__)


class SettingsFileError(ValueError):
    """The file cannot be read as FYSA settings (the message says why)."""


# --- value checks ------------------------------------------------------------------

def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    raise ValueError("expected true or false")


def _choice(*allowed: str) -> Callable[[Any], str]:
    def check(v: Any) -> str:
        if isinstance(v, str) and v in allowed:
            return v
        raise ValueError("expected one of " + ", ".join(allowed))
    return check


_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


def _colour(v: Any) -> str:
    # As the colour dialog saves them (QColor.name()): #rrggbb, lower case.
    if isinstance(v, str) and _HEX_COLOUR.fullmatch(v.strip()):
        return v.strip().lower()
    raise ValueError("expected a colour as #rrggbb")


def _int_range(lo: int, hi: int) -> Callable[[Any], int]:
    def check(v: Any) -> int:
        # bool is an int in Python; true is not a number of milliseconds.
        if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
            return v
        raise ValueError(f"expected a whole number from {lo} to {hi}")
    return check


def _on_off(v: bool) -> str:
    return "On" if v else "Off"


# --- what is shared ----------------------------------------------------------------

@dataclass(frozen=True)
class Setting:
    """One shareable setting: where it lives in the file, how it is shown in
    the import preview, and how it is read, checked and saved."""
    group: str
    name: str
    label: str
    read: Callable[[], Any]
    write: Callable[[Any], None]
    check: Callable[[Any], Any]
    show: Callable[[Any], str] = str

    @property
    def path(self) -> str:
        return f"{self.group}.{self.name}"


def _colour_setting(tag: str, label: str) -> Setting:
    return Setting("colours", tag, f"Colours: {label}",
                   lambda: prefs.load_tag_colour(tag).lower(),
                   lambda v: prefs.save_tag_colour(tag, v), _colour)


def _view_setting(name: str, label: str, default: bool = False) -> Setting:
    return Setting("view", name, f"View: {label}",
                   lambda: prefs.view_option(name, default),
                   lambda v: prefs.save_view_option(name, v), _bool, _on_off)


def _look_setting(name: str, label: str, choices: list[tuple[str, str, str]]) -> Setting:
    """One of the realistic board's materials."""
    names = {key: text for key, text, _colour in choices}
    return Setting("view", name, f"View: {label}",
                   lambda: prefs.view_choice(name) or choices[0][0],
                   lambda v: prefs.save_view_choice(name, v), _choice(*names), names.__getitem__)


SETTINGS: tuple[Setting, ...] = (
    Setting("appearance", "theme", "Theme", prefs.load_theme_mode, prefs.save_theme_mode,
            _choice(*prefs.THEME_MODES), str.capitalize),
    Setting("appearance", "colour_scheme", "Colour scheme",
            prefs.load_colour_scheme, prefs.save_colour_scheme,
            _choice(*prefs.COLOUR_SCHEMES), str.capitalize),
    _colour_setting("aggressor", "aggressor"),
    _colour_setting("victim", "victim"),
    Setting("view", "show_scale_bar", "View: scale bar",
            prefs.load_show_scale_bar, prefs.save_show_scale_bar, _bool, _on_off),
    _view_setting("board_origin", "board origin"),
    _view_setting("via_spans", "via layer spans"),
    _view_setting("captions", "toolbar captions"),
    _view_setting("ortho", "orthographic 3D"),
    _view_setting("realistic", "realistic board"),
    _view_setting("realistic_copper", "realistic board in Copper"),
    _view_setting("bodies", "part bodies in 3D", True),
    _view_setting("model_colours", "3D models in their own colours", True),
    *(_look_setting(*args) for args in (("mask", "solder mask", MASK_COLOURS),
                                        ("finish", "copper finish", FINISHES),
                                        ("silk", "silkscreen", SILK_COLOURS))),
    Setting("table_export", "plain_numbers", "Table export: plain numbers",
            prefs.load_table_export_plain_numbers, prefs.save_table_export_plain_numbers,
            _bool, _on_off),
    Setting("table_export", "excel_text", "Table export: keep text as text in Excel",
            prefs.load_table_export_excel_text, prefs.save_table_export_excel_text,
            _bool, _on_off),
    Setting("whatif", "live_autorun", "What-if: Live re-runs after each edit",
            whatif_prefs.live_autorun,
            lambda v: whatif_prefs._save(whatif_prefs._LIVE_KEY, v), _bool, _on_off),
    Setting("whatif", "live_delay_ms", "What-if: re-run after",
            whatif_prefs.live_delay_ms,
            lambda v: whatif_prefs._save(whatif_prefs._DELAY_KEY, v),
            _int_range(50, 5000), lambda v: f"{v} ms"),
)


# --- export ------------------------------------------------------------------------

def current_settings() -> dict[str, dict[str, Any]]:
    """The shareable settings as the file holds them, by group."""
    out: dict[str, dict[str, Any]] = {}
    for s in SETTINGS:
        out.setdefault(s.group, {})[s.name] = s.read()
    return out


def export_settings(path: str | Path) -> Path:
    """Write the shareable settings to *path* (``.json`` added when it has
    no suffix). Returns the path written."""
    p = Path(path)
    if not p.suffix:
        p = p.with_suffix(SUFFIX)
    doc = {"format": FORMAT, "version": VERSION, "app": f"FYSA {__version__}",
           "exported": datetime.now().isoformat(timespec="seconds"),
           "settings": current_settings()}
    write_text(p, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    return p


# --- import ------------------------------------------------------------------------

@dataclass
class Change:
    """One setting in the file, beside its current value."""
    setting: Setting
    current: Any
    incoming: Any

    @property
    def differs(self) -> bool:
        return self.current != self.incoming


@dataclass
class SettingsFile:
    """A settings file read and compared with the current settings."""
    path: Path
    app: str = ""
    exported: str = ""
    changes: list[Change] = field(default_factory=list)
    #: Things in the file that are skipped: unknown names, bad values.
    notes: list[str] = field(default_factory=list)

    @property
    def differing(self) -> list[Change]:
        return [c for c in self.changes if c.differs]


def read_settings_file(path: str | Path) -> SettingsFile:
    """Read *path* and compare it with the current settings. Saves nothing.
    Raises :class:`SettingsFileError` when it is not a FYSA settings file."""
    p = Path(path)
    try:
        if p.stat().st_size > MAX_BYTES:
            raise SettingsFileError(f"{p.name} is too big to be a settings file.")
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
    except SettingsFileError:
        raise
    except OSError as e:
        raise SettingsFileError(f"Could not read {p.name}: {e.strerror or e}.") from e
    except (ValueError, UnicodeDecodeError) as e:
        raise SettingsFileError(f"{p.name} is not a settings file (not valid JSON).") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("settings"), dict):
        raise SettingsFileError(f"{p.name} is not a FYSA settings file.")
    fmt = doc.get("format")
    if fmt != FORMAT:
        other = (f" It is a {str(fmt).split('-')[0].upper()} settings file: import it in "
                 f"that tool." if isinstance(fmt, str) and fmt.endswith("-settings") else "")
        raise SettingsFileError(f"{p.name} is not a FYSA settings file.{other}")
    out = SettingsFile(p, app=str(doc.get("app", "")), exported=str(doc.get("exported", "")))
    version = doc.get("version")
    if isinstance(version, int) and version > VERSION:
        out.notes.append(f"Written by a newer FYSA (file version {version}); settings this "
                         "FYSA doesn't know are skipped.")
    known = {s.path: s for s in SETTINGS}
    given: dict = doc["settings"]
    for group, values in given.items():
        if not isinstance(values, dict):
            out.notes.append(f"Skipped '{group}': not a group of settings.")
            continue
        for name, value in values.items():
            s = known.get(f"{group}.{name}")
            if s is None:
                out.notes.append(f"Skipped '{group}.{name}': not a FYSA setting.")
                continue
            try:
                incoming = s.check(value)
            except ValueError as e:
                out.notes.append(f"Skipped {s.label}: {e}.")
                continue
            out.changes.append(Change(s, s.read(), incoming))
    order = {s.path: i for i, s in enumerate(SETTINGS)}
    out.changes.sort(key=lambda c: order[c.setting.path])
    return out


def apply_changes(changes: list[Change]) -> list[str]:
    """Save each change's incoming value. Returns the labels of those saved.
    Table export and What-if's Live re-runs read their setting each time;
    the caller re-applies the theme and colours
    (:meth:`FysaWindow.apply_saved_prefs`)."""
    done: list[str] = []
    for c in changes:
        try:
            c.setting.write(c.incoming)
            done.append(c.setting.label)
        except Exception as e:  # noqa: BLE001 - one bad setting must not stop the rest
            log.warning("Could not save %s: %s", c.setting.label, e)
    return done
