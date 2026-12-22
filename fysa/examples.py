"""The example designs that ship with FYSA.

``ExampleDesigns/`` holds a small Altium board and its KiCad twin (FYPA's
sandboxes), and a board with published measurements to validate against (its
README has the measured values). They sit beside the ``fysa`` package: at the
repository root in a working copy, and in the application folder of a packaged
build (``packaging/FYSA.spec`` copies the sandboxes). The launcher's Board card
and the board window's File menu open them, so FYSA can be tried without a
design of one's own.
"""
from __future__ import annotations

import sys
from pathlib import Path

#: ``(label, path under ExampleDesigns, what it is)``
_EXAMPLES = (
    ("Sandbox (Altium)", "Sandbox/Sandbox.PrjPcb",
     "A four-layer Altium board of test traces, pours and vias"),
    ("Sandbox (KiCad)", "KiCad_Sandbox/KiCad_Sandbox.kicad_pcb",
     "The same kind of test board as a KiCad project"),
    ("Validation: FR4 microstrip lines", "Validation_FR4_Microstrip/FR4_Microstrip.kicad_pcb",
     "50 and 90 ohm lines on bare FR4, measured 0.1 - 14 GHz (Hatab 2023)"),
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
