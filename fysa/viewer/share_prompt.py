"""Ask before a design's files make Windows sign in to a server.

Opening a path on another computer sends the user's account name and a
password hash to it, so a project or What-if file from someone else must not
name such a path unnoticed (:mod:`fysa.safe_paths`). FYTA's main window asks
the same way (fyta/viewer/window.py).
"""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtWidgets import QMessageBox, QWidget

from fysa.safe_paths import allow_share
from fysa.viewer.plain_text import plain
from fysa.viewer.prefs import load_allowed_shares, save_allowed_share


def apply_allowed_shares() -> None:
    """Allow the shares the user said yes to in an earlier session."""
    for share in load_allowed_shares():
        allow_share(share)


def ask_shares(parent: QWidget | None, name: str, shares: Iterable[str]) -> bool:
    """Ask once for each server's share that *name* points at. False: don't
    open the file."""
    for share in shares:
        if QMessageBox.question(
                parent, "Files on another computer",
                plain(f"{name} names files on this server:\n\n{share}\n\n"
                      "Windows signs in to it with your account when the file opens. "
                      "Open it only if you know this server.\n\n"
                      "Open it, and don't ask about this server again?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        allow_share(share)
        save_allowed_share(share)
    return True
