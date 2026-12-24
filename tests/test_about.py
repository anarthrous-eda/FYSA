# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_about.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""Help > About FYSA: the main window and the launcher show the same box, and
it names the altium_monkey release FYSA reads Altium designs with. Both Help
menus open the website and its documentation."""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu

from fysa import __version__
from fysa.viewer import about


def _pinned_altium_monkey() -> str:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    (dep,) = [d for d in deps if d.startswith("altium-monkey")]
    name, _, pinned = dep.partition("==")
    assert pinned, "altium-monkey must be pinned to one release (==)"
    return pinned.strip()


def test_installed_altium_monkey_is_the_pinned_release():
    assert about.altium_monkey_version() == _pinned_altium_monkey()


def test_about_text_names_fysa_and_altium_monkey_versions():
    text = about.about_text()
    assert __version__ in text
    assert f"altium_monkey {_pinned_altium_monkey()}" in text


def _help_menu(window) -> QMenu:
    (menu,) = [m for m in window.menuBar().findChildren(QMenu) if m.title() == "&Help"]
    return menu


def test_launcher_help_menu_has_website_and_about(monkeypatch):
    QApplication.instance() or QApplication([])
    from fysa.viewer import launcher
    shown = []
    monkeypatch.setattr(about, "show_about", lambda parent: shown.append(parent))
    lw = launcher.LauncherWindow()
    acts = [a for a in _help_menu(lw).actions() if not a.isSeparator()]
    assert [a.text() for a in acts] == [
        "FYSA &website", "Check for &Updates…", "&About FYSA"]
    acts[2].trigger()
    assert shown == [lw]
    lw.close()


def test_window_about_shows_shared_box(monkeypatch):
    QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    shown = []
    monkeypatch.setattr(about, "show_about", lambda parent: shown.append(parent))
    w = FysaWindow()
    (act,) = [a for a in _help_menu(w).actions() if a.text() == "&About FYSA"]
    assert isinstance(act, QAction)
    act.trigger()
    assert shown == [w]
    w.close()


SITE = "https://anarthrous-eda.github.io/fysa/"


@pytest.mark.parametrize("which", ["launcher", "window"])
def test_help_menu_opens_the_website(monkeypatch, which):
    QApplication.instance() or QApplication([])
    opened: list[str] = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toString()) or True)
    if which == "launcher":
        from fysa.viewer.launcher import LauncherWindow as Window
    else:
        from fysa.viewer.window import FysaWindow as Window
    w = Window()
    acts = {a.text().replace("&", ""): a for a in _help_menu(w).actions()}
    acts["FYSA website"].trigger()
    assert opened == [SITE]
    w.close()


def test_about_links_to_the_website():
    assert f"href='{SITE}'" in about.about_text()


def test_a_browser_that_will_not_open_shows_the_address(monkeypatch):
    shown: list[str] = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl", lambda url: False)
    monkeypatch.setattr(about.QMessageBox, "warning",
                        lambda parent, title, text: shown.append(text))
    about.open_web_page(None, SITE)
    assert SITE in shown[0]
