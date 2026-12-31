# working_copy() and _hashes() are copied from FYTA (github.com/anarthrous-eda/FYTA)
# fyta/examples.py at commit b2ab0a4, where they came from FYPA fypa/examples.py at
# commit 3b5aaeb. AGPL-3.0-or-later; see NOTICE.
"""The example designs that ship with FYSA.

``ExampleDesigns/`` holds a small Altium board and its KiCad twin (FYPA's
sandboxes), boards with published measurements to validate against (each README
has the comparison), a board and SI Lab designs of worked cases from a textbook,
starter SI Lab designs (``tools/make_silab_examples.py`` writes them),
a made-up demo board that comes with its setup and a made-up board with an I2C
bus (``tools/make_example_board.py`` and ``tools/make_i2c_board.py`` write them). Each has tags (:data:`TAGS`) that say
what it is for. They sit beside the ``fysa`` package: at the
repository root in a working copy, and in the application folder of a packaged
build (``packaging/FYSA.spec`` copies them). The launcher's cards and the board
window's File menu open them (:mod:`fysa.viewer.example_open`), so FYSA can be tried
without a design of one's own.

A packaged FYSA opens a copy of the example (:func:`working_copy`), because an
update replaces the program folder and anything saved in it.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import NamedTuple

from fysa.app_dirs import user_data_dir

#: tag -> ``(its name, what it says about an example)``
TAGS: dict[str, tuple[str, str]] = {
    "demo": ("Demo", "Shows what FYSA does"),
    "tutorial": ("Tutorial", "Used by the tutorials on the website"),
    "guide": ("User guide", "Used by the user guide on the website"),
    "validation": ("Validation", "Has published measurements to compare FYSA with"),
    "verification": ("Verification", "Has known answers, from theory or another solver, to "
                     "check FYSA against"),
}


class Example(NamedTuple):
    label: str
    path: Path
    #: What it is, in a line
    desc: str
    #: Keys of :data:`TAGS`
    tags: tuple[str, ...]

    @property
    def is_whatif(self) -> bool:
        return self.path.suffix == ".whatif"


_TEXTBOOK = "Validation_Textbook/WhatIf/"

#: ``(label, path under ExampleDesigns, what it is, tags)``
_EXAMPLES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("LVDS point to point", "SI_Lab/LVDS_point_to_point.whatif",
     "A differential driver, a 100 ohm pair and a terminated receiver, with its eye",
     ("demo",)),
    ("LVDS with breakouts", "SI_Lab/LVDS_with_breakouts.whatif",
     "The same link with separate P and N lines at each end of the pair", ("demo",)),
    ("Single-ended point to point", "SI_Lab/Single_ended_point_to_point.whatif",
     "A CMOS driver, a series resistor, a 50 ohm line and a receiver", ("demo",)),
    ("Multi-drop bus", "SI_Lab/Multi_drop_bus.whatif",
     "One driver and three receivers on stubs, terminated at the far end", ("demo",)),
    ("Crosstalk", "SI_Lab/Crosstalk.whatif",
     "A switching line beside a quiet one on coupled microstrip", ("demo",)),
    ("Demo board", "Demo_Board/Demo_Board.kicad_pcb",
     "A small KiCad board set up so that every analysis has a result: press Run",
     ("demo", "tutorial", "guide")),
    ("I2C bus", "I2C_Board/I2C_Board.kicad_pcb",
     "One I2C bus that passes at 100 kHz and needs other pull-ups for 400 kHz",
     ("demo", "tutorial")),
    ("Via transition without a return via", "Via_Transition/Via_Transition.kicad_pcb",
     "Select VIA_TEST and open Simulate > Transient Simulator to see plane noise.",
     ("demo", "tutorial")),
    ("Via transition with one return via",
     "Via_Transition_One_Return/Via_Transition_One_Return.kicad_pcb",
     "One buried via joins the GND planes 1.2 mm from the VIA_TEST signal via.",
     ("demo", "tutorial")),
    ("Via transition with four return vias",
     "Via_Transition_Four_Returns/Via_Transition_Four_Returns.kicad_pcb",
     "Four buried vias join the GND planes in a 1.2 mm radius ring around VIA_TEST.",
     ("demo", "tutorial")),
    ("Via transition without a return via (circuit)", "Via_Transition/Via_Transition.whatif",
     "Select V1 in this 50 Ω link to inspect two isolated GND planes.",
     ("demo", "tutorial")),
    ("Via transition with one return via (circuit)",
     "Via_Transition_One_Return/Via_Transition_One_Return.whatif",
     "The same 50 Ω link with one GND via 1.2 mm from V1.",
     ("demo", "tutorial")),
    ("Via transition with four return vias (circuit)",
     "Via_Transition_Four_Returns/Via_Transition_Four_Returns.whatif",
     "The same 50 Ω link with four GND vias at a radius of 1.2 mm from V1.",
     ("demo", "tutorial")),
    ("PDN 1 · Quiet victim", "Multiport_PDN/01_Quiet_Victim.whatif",
     "Watch a switching output disturb another port on a shared 1.8 V rail",
     ("demo", "tutorial")),
    ("PDN 2 · Simultaneous switching", "Multiport_PDN/02_Simultaneous_Switching.whatif",
     "Compare simultaneous and staggered switching, then inspect the receiver eye",
     ("demo", "tutorial")),
    ("Sandbox (Altium)", "Sandbox/Sandbox.PrjPcb",
     "A four-layer Altium board of test traces, pours and vias", ("demo",)),
    ("Sandbox (KiCad)", "KiCad_Sandbox/KiCad_Sandbox.kicad_pcb",
     "The same kind of test board as a KiCad project", ("demo",)),
    ("FR4 microstrip lines", "Validation_FR4_Microstrip/FR4_Microstrip.kicad_pcb",
     "50 and 90 ohm lines on bare FR4, measured 0.1 - 14 GHz (Hatab 2023)", ("validation",)),
    ("FR4 stepped line", "Validation_FR4_Stepped_Line/FR4_Stepped.kicad_pcb",
     "A wide then a narrow microstrip, measured 0.01 - 5 GHz (scikit-rf)", ("validation",)),
    ("FR4 coplanar line", "Validation_FR4_Stepped_Line/FR4_GCPW.kicad_pcb",
     "A line with ground copper beside it, measured 0.01 - 5 GHz (scikit-rf)",
     ("validation",)),
    ("Stubs on thin microstrip", "Validation_Thin_Microstrip_Stubs/SI_Test_Board.kicad_pcb",
     "Antmicro's signal integrity test board, measured 0.2 - 6 GHz", ("validation",)),
    ("Textbook lines", "Validation_Textbook/Textbook_Lines.kicad_pcb",
     "Microstrip and stripline crosstalk cases worked in a textbook", ("verification",)),
    ("Ringing on an open line", _TEXTBOOK + "01_Ringing_Open_Line.whatif",
     "A strong driver into an open line: each reflection's voltage is known",
     ("verification",)),
    ("Capacitive receiver", _TEXTBOOK + "02_Capacitive_Receiver.whatif",
     "How 2, 5 and 10 pF at the receiver slow the edge", ("verification",)),
    ("Capacitor in the middle of a line", _TEXTBOOK + "03_Mid_Line_Capacitor.whatif",
     "How much 2, 5 and 10 pF part way along a line delay the edge", ("verification",)),
    ("Loaded line", _TEXTBOOK + "04_Loaded_Line.whatif",
     "3 pF every inch: a lower impedance and a longer delay", ("verification",)),
    ("Bus noise, one aggressor", _TEXTBOOK + "05_Bus_Noise_1_Aggressor.whatif",
     "Crosstalk on the quiet line of a five-line bus", ("verification",)),
    ("Bus noise, four aggressors", _TEXTBOOK + "06_Bus_Noise_4_Aggressors.whatif",
     "The same bus with every other line switching", ("verification",)),
)


def _roots() -> list[Path]:
    roots = [Path(__file__).resolve().parents[1]]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(sys.executable).resolve().parent)
    return roots


def example_designs() -> list[Example]:
    """Each example that is present."""
    out = []
    for label, rel, desc, tags in _EXAMPLES:
        for root in _roots():
            p = root / "ExampleDesigns" / rel
            if p.is_file():
                out.append(Example(label, p, desc, tags))
                break
    return out


def _folder(path: Path) -> Path:
    """The example's own folder: the one directly under ``ExampleDesigns``."""
    return next((p for p in path.parents if p.parent.name == "ExampleDesigns"), path.parent)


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
    source = _folder(path)
    folder = (root or user_data_dir() / "ExampleDesigns") / source.name
    target = folder / path.relative_to(source)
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
