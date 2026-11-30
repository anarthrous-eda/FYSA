from __future__ import annotations

from pathlib import Path

import pytest

from tysa.board import Board, load_board

REPO = Path(__file__).resolve().parent.parent
SANDBOX = REPO / "ExampleDesigns" / "Sandbox" / "Sandbox.PrjPcb"
KICAD_SANDBOX = REPO / "ExampleDesigns" / "KiCad_Sandbox" / "KiCad_Sandbox.kicad_pcb"


@pytest.fixture(scope="session")
def sandbox() -> Board:
    return load_board(SANDBOX, use_cache=False)


@pytest.fixture(scope="session")
def kicad_sandbox() -> Board:
    return load_board(KICAD_SANDBOX, use_cache=False)
