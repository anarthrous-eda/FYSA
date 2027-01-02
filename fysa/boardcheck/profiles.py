"""Board check limit profiles: sets of limits saved under a name.

The user's profiles are in one file of their own (:func:`store_path`), so each
can be used on any board. A profile holds limits only: those that differ from
FYSA's own, as :attr:`fysa.boardcheck.setup.CheckSetup.limits` has them. Which
checks are switched off, and what is set per net or part, stays with the board.

A project keeps its limits itself, with the name of the profile they came from,
so changing or deleting a profile never changes a board that was checked with it.

The name is what identifies a profile. Two names that differ only in upper and
lower case are the same one.

An exported file has the same form as the user's own::

    {"format": "fysa-board-check-profiles", "version": 1, "app": "FYSA 1.8.0",
     "exported": "2027-01-02T10:00:00", "profiles": {"Tight": {"X2.height": 4.0}}}
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from fysa import __version__
from fysa.app_dirs import user_data_dir
from fysa.atomic_write import write_text
from fysa.boardcheck.setup import CheckSetup

FORMAT = "fysa-board-check-profiles"
VERSION = 1
SUFFIX = ".json"
DEFAULT_NAME = "Board check profiles.json"
FILE_FILTER = "Board check profiles (*.json);;All files (*)"
#: A few kB each; anything this big is not a profile file.
MAX_BYTES = 1_000_000
MAX_NAME = 80
#: What the list calls having no profile and no limits of one's own.
OWN = "FYSA's own limits"

#: Name -> its limits (``"X2.height"`` -> value).
Profiles = dict[str, dict[str, float]]


class ProfileError(ValueError):
    """A name or a file that can't be used (the message says why)."""


def store_path() -> Path:
    """The user's own profiles."""
    return user_data_dir() / "board_check_profiles.json"


def clean_name(text: str) -> str:
    """*text* as a profile name; raises :class:`ProfileError` if it can't be one."""
    name = " ".join(text.split())
    if not name:
        raise ProfileError("A profile needs a name.")
    if len(name) > MAX_NAME:
        raise ProfileError(f"A profile's name can have {MAX_NAME} characters at most.")
    if not name.isprintable():
        raise ProfileError("A profile's name can't have control characters.")
    if name.casefold() == OWN.casefold():
        raise ProfileError(f"{OWN!r} is taken: it is what FYSA starts with.")
    return name


def find(profiles: Iterable[str], name: str) -> str | None:
    """The one of *profiles* that has this name, as it is written there."""
    return next((p for p in profiles if p.casefold() == name.casefold()), None)


def put(profiles: Profiles, name: str, limits: dict[str, float]) -> None:
    """Add a profile, in place of the one that has its name."""
    old = find(profiles, name)
    if old is not None:
        del profiles[old]
    profiles[name] = dict(limits)


def in_order(profiles: Iterable[str]) -> list[str]:
    return sorted(profiles, key=str.casefold)


# --- files -------------------------------------------------------------------------

@dataclass
class ProfileFile:
    path: Path
    app: str = ""
    exported: str = ""
    profiles: Profiles = field(default_factory=dict)
    #: What in the file was skipped.
    notes: list[str] = field(default_factory=list)


def read(path: str | Path) -> ProfileFile:
    """Read a profile file. Raises :class:`ProfileError` when it isn't one."""
    p = Path(path)
    try:
        if p.stat().st_size > MAX_BYTES:
            raise ProfileError(f"{p.name} is too big to be a board check profile file.")
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
    except ProfileError:
        raise
    except OSError as e:
        raise ProfileError(f"Could not read {p.name}: {e.strerror or e}.") from e
    except (ValueError, RecursionError) as e:
        raise ProfileError(f"{p.name} is not a board check profile file (not valid JSON).") from e
    if not isinstance(doc, dict) or doc.get("format") != FORMAT \
            or not isinstance(doc.get("profiles"), dict):
        raise ProfileError(f"{p.name} is not a board check profile file.")
    version = doc.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise ProfileError(f"{p.name} was written by a newer version of FYSA. Update FYSA to "
                           "use it.")
    out = ProfileFile(p, app=str(doc.get("app", "")), exported=str(doc.get("exported", "")))
    for raw, given in doc["profiles"].items():
        try:
            name = clean_name(raw)
        except ProfileError as e:
            out.notes.append(f"Skipped {raw[:MAX_NAME]!r}: {e}")
            continue
        if not isinstance(given, dict):
            out.notes.append(f"Skipped {name}: it has no limits.")
        elif find(out.profiles, name) is not None:
            out.notes.append(f"Skipped {name}: the file has that name twice.")
        else:
            limits = CheckSetup.from_dict({"limits": given}).limits
            out.profiles[name] = limits
            if len(limits) < len(given):
                lost = [str(k) for k in given if k not in limits]
                out.notes.append(f"{name}: left out {len(lost)} that this FYSA can't use ("
                                 + ", ".join(lost[:5]) + (" …" if len(lost) > 5 else "") + ").")
    return out


def write(path: str | Path, profiles: Profiles) -> Path:
    """Write *profiles* to *path* (``.json`` added when it has no suffix).
    Returns the path written."""
    p = Path(path)
    if not p.suffix:
        p = p.with_suffix(SUFFIX)
    doc = {"format": FORMAT, "version": VERSION, "app": f"FYSA {__version__}",
           "exported": datetime.now().isoformat(timespec="seconds"),
           "profiles": {n: dict(sorted(profiles[n].items())) for n in in_order(profiles)}}
    write_text(p, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    return p


def load() -> Profiles:
    """The user's profiles. Raises :class:`ProfileError` when their file is
    there and can't be read, so that nothing is saved over it."""
    p = store_path()
    return read(p).profiles if p.exists() else {}


def save(profiles: Profiles) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    write(p, profiles)
