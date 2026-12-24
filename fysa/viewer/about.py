# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/about.py at commit b2ab0a4,
# with names changed for FYSA and FYSA's own text. AGPL-3.0-or-later; see NOTICE.
"""Help > About FYSA and the links to the website, shared by the main window
and the launcher."""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from PySide6.QtCore import QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QMenu, QMessageBox, QWidget

from fysa import __version__
from fysa.viewer.plain_text import plain

#: FYSA's page on the website, and the source code.
WEBSITE_URL = "https://anarthrous-eda.github.io/fysa/"
GITHUB_URL = "https://github.com/anarthrous-eda/FYSA"


def open_web_page(parent: QWidget | None, url: str) -> None:
    """Open *url* in the default browser; show the address if that fails."""
    if not QDesktopServices.openUrl(QUrl(url)):
        QMessageBox.warning(
            parent, "Open web page",
            plain(f"Couldn't open the web browser.\n\nThe address is:\n{url}"))


def add_website_actions(menu: QMenu, window: QWidget) -> None:
    """Add "FYSA website" to a Help menu, and a separator below it."""
    act = QAction("FYSA &website", window)
    act.setToolTip(plain(f"Open {WEBSITE_URL} in your web browser"))
    act.triggered.connect(lambda _checked=False: open_web_page(window, WEBSITE_URL))
    menu.addAction(act)
    menu.addSeparator()


def altium_monkey_version() -> str:
    """The altium_monkey release FYSA reads Altium designs with.

    Read from the package metadata, which the packaged build copies
    (packaging/FYSA.spec), because importing altium_monkey to ask it takes
    seconds.
    """
    try:
        return version("altium-monkey")
    except PackageNotFoundError:
        return "unknown"


def about_text() -> str:
    return (
        f"<b>FYSA</b> {__version__} - FEM Y-parameter Signal Analyser<br>"
        "Signal-integrity analysis for Altium, KiCad and Allegro PCB designs.<br><br>"
        f"Altium designs are read with altium_monkey {altium_monkey_version()}.<br><br>"
        f"<a href='{WEBSITE_URL}'>{WEBSITE_URL}</a><br>"
        f"<a href='{GITHUB_URL}'>{GITHUB_URL}</a><br><br>"
        "Free software under the GNU AGPL v3 or later. Contains code from FYPA and "
        "FYTA; see NOTICE.")


def show_about(parent: QWidget | None) -> None:
    QMessageBox.about(parent, "About FYSA", about_text())
