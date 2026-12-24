"""File > Save Project As… / Save a Copy…, opening a .fysa, and Open Recent in
every window: a version keeps its own setup and opens its design."""
from __future__ import annotations

import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

from fysa.project_file import (
    TAG_AGGRESSOR,
    ProjectFile,
    design_of,
    is_default_project_path,
    is_setup_file,
    project_path_for,
    save_copy,
)
from tests.test_board_look import SANDBOX


@pytest.fixture(scope="module", autouse=True)
def qapp(tmp_path_factory):
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    return QApplication.instance() or QApplication([])


def _design(folder):
    folder.mkdir()
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, folder / f.name)
    return folder / SANDBOX.name


def _opened(path):
    from fysa.viewer.window import FysaWindow
    w = FysaWindow()
    w.show()
    w.open_design(path)
    assert w.wait_loaded(300000) and w.board is not None
    return w


def test_a_setup_file_names_its_design_from_anywhere(tmp_path):
    design = tmp_path / "a" / "board.kicad_pcb"
    design.parent.mkdir()
    design.write_text("(kicad_pcb)")
    (tmp_path / "b").mkdir()
    out = save_copy(ProjectFile(design_path=str(design)), tmp_path / "b" / "fast")
    assert out == tmp_path / "b" / "fast.fysa"
    assert is_setup_file(out) and design_of(out) == design
    assert not is_setup_file(design)
    assert not is_default_project_path(design, out)
    assert is_default_project_path(design, project_path_for(design))
    other = tmp_path / "other.fysa"
    other.write_text("not a project")
    assert not is_setup_file(other)


def test_versions_keep_their_own_setup(tmp_path):
    from fysa.viewer.prefs import load_recent_designs
    design = _design(tmp_path / "design")
    beside = project_path_for(design)
    w = _opened(design)
    assert w.project_path is None and w._project_file() == beside
    w.select("P1V_TRACE")
    w.tag_selected(TAG_AGGRESSOR)

    # Save a Copy: written, but the window stays on the design's own file.
    copy = w.save_project_as(tmp_path / "snap.fysa", keep_working=True)
    assert copy is not None and w.project_path is None
    assert ProjectFile.load(copy).net_tags

    # Save As: the window goes on in the version; edits land there only,
    # after a reload too.
    version = w.save_project_as(tmp_path / "fast.fysa")
    assert w.project_path == version and version.name in w.windowTitle()
    w.select("P1V_TRACE")
    w.tag_selected(None)
    assert not ProjectFile.load(version).net_tags
    assert ProjectFile.load(beside).net_tags
    w._reload(clean=False)
    assert w.wait_loaded(300000) and w.project_path == version
    w.close()

    # The .fysa opens its design with its own setup.
    w = _opened(copy)
    assert w.design == design and w.project_path == copy
    assert w.project is not None and w.project.net_tags
    assert load_recent_designs()[0] == str(copy)
    # Back to the file beside the design.
    assert w.save_project_as(beside) == beside
    assert w.project_path is None and beside.name not in w.windowTitle()
    w.close()


def test_a_view_change_is_saved_before_the_next_project_opens(tmp_path):
    design = _design(tmp_path / "design")
    w = _opened(design)
    assert w.project is not None
    w.project.viewer_settings["marker"] = 1
    w._view_save_timer.start()
    other = save_copy(ProjectFile(design_path=str(design)), tmp_path / "other.fysa")
    w.open_design(other)
    assert w.wait_loaded(300000)
    assert ProjectFile.load(project_path_for(design)).viewer_settings["marker"] == 1
    assert "marker" not in ProjectFile.load(other).viewer_settings
    w.close()


def test_a_project_whose_design_moved_asks_for_it(tmp_path, monkeypatch):
    design = _design(tmp_path / "design")
    setup = save_copy(ProjectFile(design_path=str(tmp_path / "gone" / design.name)),
                      tmp_path / "sent.fysa")
    monkeypatch.setattr(QMessageBox, "exec", lambda _b: QMessageBox.StandardButton.Open)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(design), ""))
    w = _opened(setup)
    assert w.design == design and design_of(setup) == design
    w.close()


def test_open_recent_is_in_every_file_menu(tmp_path):
    from fysa.viewer.launcher import LauncherWindow
    from fysa.viewer.prelayout.window import PrelayoutWindow
    from fysa.viewer.window import FysaWindow
    for cls in (LauncherWindow, PrelayoutWindow, FysaWindow):
        w = cls()
        bar = w.menuBar()              # kept: Qt drops the menus with the bar's wrapper
        texts = [a.text() for m in bar.findChildren(QMenu) for a in m.actions()]
        assert "Open &Recent…" in texts, cls
        w.close()


def test_open_recent_from_a_whatif_opens_a_window(tmp_path, monkeypatch):
    from fysa.viewer.prefs import add_recent_design
    from fysa.viewer.prelayout.window import PrelayoutWindow
    from fysa.viewer.recent_panel import RecentDialog
    design = _design(tmp_path / "design")
    add_recent_design(str(design))
    opened = []
    w = PrelayoutWindow()
    dlg = RecentDialog(w, opener=lambda path, clean: opened.append((path, clean)))
    dlg.panel._open_row(0, clean=False)
    QApplication.processEvents()
    assert opened == [(design, False)]
    w.close()
