# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/app_dirs.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) fypa/app_dirs.py at
# commit 3b5aaeb, with FYSA's folder names.
# AGPL-3.0-or-later; see NOTICE.
"""Where FYSA keeps the files it writes for itself.

A packaged FYSA must write nothing into its own program folder: an installer
such as Velopack swaps that whole folder for the new version on every update,
and Program Files is read-only anyway. Only the standard library is imported
here.
"""
from __future__ import annotations

import os
from pathlib import Path


def user_data_dir() -> Path:
    """FYSA's own per-user folder: ``%LOCALAPPDATA%\\FYSA`` on Windows,
    ``~/.cache/FYSA`` elsewhere. Its ``cache`` holds the extract, copper and
    solve caches and ``ExampleDesigns`` the user's copies of the examples. It
    is not the folder an installer puts the program in.
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "FYSA"
