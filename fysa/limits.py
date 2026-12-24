# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/limits.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Copied from FYPA (github.com/anarthrous-eda/FYPA) fypa/limits.py on its
# fix/security-audit branch (from commit a0b699c). Changes: names; only the limits FYSA
# uses.
# AGPL-3.0-or-later; see NOTICE.
"""Size limits for files that FYSA reads.

A design, model or datasheet can come from anyone. Each limit is far above
what a real board needs, and is there so that a damaged or hostile file gives
an error message and not an endless wait or a full memory.
"""
from __future__ import annotations

import os
from pathlib import Path

MB = 1024 * 1024

MAX_MODEL_BYTES = 256 * MB          # one component's STEP file, unpacked
MAX_MODELS_BYTES = 2048 * MB        # all of a board's together

# One arc as straight lines. A full turn of a 500 m radius needs this many at
# FYSA's normal tolerance, so no arc on a real board is drawn any coarser.
MAX_ARC_STEPS = 10_000
MAX_SLOT_STAMPS = 500               # circles that stand in for one drill slot
MAX_NET_NUMBER = 500_000            # KiCad numbers a board's nets from 1


class TooLargeError(ValueError):
    """A file, or something it asks for, is above a limit."""


def check_size(path: str | os.PathLike, limit: int) -> None:
    size = os.stat(path).st_size
    if size > limit:
        raise TooLargeError(
            f"{Path(path).name} is {size / MB:.0f} MB; the most FYSA reads "
            f"for this kind of file is {limit / MB:.0f} MB")


def key_values(text: str, key: str) -> list[str]:
    """Every value of ``key=value`` lines in *text* (an Altium project file),
    in order. Compares the key without case."""
    want = key.lower()
    out = []
    for line in text.splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip().lower() == want and value.strip():
            out.append(value.strip())
    return out
