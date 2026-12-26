# working_copy() and _hashes() are copied from FYTA (github.com/anarthrous-eda/FYTA)
# fyta/examples.py at commit b2ab0a4, where they came from FYPA fypa/examples.py at
# commit 3b5aaeb. AGPL-3.0-or-later; see NOTICE.
"""The example designs that ship with FYSA.

``ExampleDesigns/`` holds a small Altium board and its KiCad twin (FYPA's
sandboxes), a board with published measurements to validate against (its README
has the measured values), a board of worked cases from a textbook (with What-if
designs beside it), and a made-up demo board that comes with its setup
(``tools/make_example_board.py`` writes it). They sit beside the ``fysa`` package: at the
repository root in a working copy, and in the application folder of a packaged
build (``packaging/FYSA.spec`` copies the demo board and the sandboxes). The launcher's Board card
and the board window's File menu open them, so FYSA can be tried without a
design of one's own.

A packaged FYSA opens a copy of the example (:func:`working_copy`), because an
update replaces the program folder and anything saved in it.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

from fysa.app_dirs import user_data_dir

#: ``(label, path under ExampleDesigns, what it is)``
_EXAMPLES = (
    ("Demo board", "Demo_Board/Demo_Board.kicad_pcb",
     "A small KiCad board set up so that every analysis has a result: press Run"),
    ("Sandbox (Altium)", "Sandbox/Sandbox.PrjPcb",
     "A four-layer Altium board of test traces, pours and vias"),
    ("Sandbox (KiCad)", "KiCad_Sandbox/KiCad_Sandbox.kicad_pcb",
     "The same kind of test board as a KiCad project"),
    ("Validation: FR4 microstrip lines", "Validation_FR4_Microstrip/FR4_Microstrip.kicad_pcb",
     "50 and 90 ohm lines on bare FR4, measured 0.1 - 14 GHz (Hatab 2023)"),
    ("Validation: textbook lines", "Validation_Textbook/Textbook_Lines.kicad_pcb",
     "Microstrip and stripline crosstalk cases worked in a textbook"),
)


def _roots() -> list[Path]:
    roots = [Path(__file__).resolve().parents[1]]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(sys.executable).resolve().parent)
    return roots


def example_designs() -> list[tuple[str, Path, str]]:
    """``(label, path, description)`` of each example that is present."""
    out = []
    for label, rel, desc in _EXAMPLES:
        for root in _roots():
            p = root / "ExampleDesigns" / rel
            if p.is_file():
                out.append((label, p, desc))
                break
    return out


#: Beside each copied example: the SHA-256 of every file as it was copied.
_COPIED = ".fysa-example.json"


def _hashes(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file() and p.name != _COPIED}


def working_copy(path: Path, root: Path | None = None) -> Path:
    """The file to open for the example at *path*.

    In a source checkout that is *path* itself. A packaged build copies the
    example's whole folder (the files in it refer to one another by relative
    name) to ``ExampleDesigns`` in the user's own FYSA folder, or *root*, and
    opens it there. A copy that differs in any way from what was put there (a
    file edited, added or removed) is the user's work and is left exactly as
    it is; an untouched one is brought up to date with the example this
    version ships.
    """
    if not getattr(sys, "frozen", False):
        return path
    source = path.parent
    folder = (root or user_data_dir() / "ExampleDesigns") / source.name
    target = folder / path.name
    shipped = _hashes(source)
    if folder.exists():
        try:
            copied = json.loads((folder / _COPIED).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            copied = None
        present = _hashes(folder)
        if present and (present != copied or present == shipped):
            if not target.is_file():
                raise FileNotFoundError(
                    f"{target} is missing. Restore it, or delete the folder "
                    f"{folder} to get a fresh copy of the example.")
            return target
        # Untouched, but from another version: drop the files we copied.
        for rel in present:
            (folder / rel).unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for rel in shipped:
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, folder / rel)
    # Last, so a copy cut short is never taken for an untouched one.
    (folder / _COPIED).write_text(json.dumps(shipped, indent=1), encoding="utf-8")
    return target
