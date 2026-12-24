# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/example_open.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""Open one of the example designs that ship with FYSA (:mod:`fysa.examples`)."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from fysa.viewer.plain_text import plain


def open_example(window: Any, path: Path) -> None:
    """Open the example at *path* in *window* (the launcher or a board
    window): the user's own copy of it in a packaged FYSA."""
    from fysa.examples import working_copy
    try:
        path = working_copy(path)
    except OSError as e:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(window, "Examples",
                            plain(f"Couldn't make a copy of the example to open:\n\n{e}"))
        return
    window.open_design(path)
