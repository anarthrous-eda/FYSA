from __future__ import annotations

import os

# As tysa/__init__.py: one BLAS thread (set before anything imports numpy).
for _var in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from tysa.board import Board, load_board  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SANDBOX = REPO / "ExampleDesigns" / "Sandbox" / "Sandbox.PrjPcb"
KICAD_SANDBOX = REPO / "ExampleDesigns" / "KiCad_Sandbox" / "KiCad_Sandbox.kicad_pcb"


@pytest.fixture(scope="session")
def sandbox() -> Board:
    return load_board(SANDBOX, use_cache=False)


@pytest.fixture(scope="session")
def kicad_sandbox() -> Board:
    return load_board(KICAD_SANDBOX, use_cache=False)
