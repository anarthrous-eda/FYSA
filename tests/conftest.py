# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/conftest.py at commit b2ab0a4,
# with FYSA's own designs. AGPL-3.0-or-later; see NOTICE.
from __future__ import annotations

import gc
import os
import sys

# As fysa/__init__.py: one BLAS thread (set before anything imports numpy).
for _var in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
# No test opens a window on the screen, whichever file runs first.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from fysa.board import Board, load_board  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SANDBOX = REPO / "ExampleDesigns" / "Sandbox" / "Sandbox.PrjPcb"
KICAD_SANDBOX = REPO / "ExampleDesigns" / "KiCad_Sandbox" / "KiCad_Sandbox.kicad_pcb"


@pytest.fixture(scope="session", autouse=True)
def _keep_out_of_the_users_settings(tmp_path_factory):
    """The tests' preferences (recent designs, theme, allowed servers) go in a
    temporary file, not in the settings of whoever runs them."""
    try:
        from PySide6.QtCore import QSettings
    except ImportError:
        return
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("user_settings")))


@pytest.fixture(scope="session", autouse=True)
def _keep_out_of_the_users_profiles(tmp_path_factory):
    """Board check profiles too are the tests' own."""
    from fysa.boardcheck import profiles
    path = tmp_path_factory.mktemp("profiles") / "board_check_profiles.json"
    with pytest.MonkeyPatch.context() as m:
        m.setattr(profiles, "store_path", lambda: path)
        yield


@pytest.fixture(scope="session", autouse=True)
def _delete_qt_windows_at_end():
    """Delete every window the tests left behind while Qt is still running.

    Closing a window only hides it, so a run ends with every window and
    dialog the tests made still alive (over a thousand widgets). Left to the
    interpreter's shutdown they are destroyed in no set order, around the
    QApplication's own teardown, and now and then that crashes the process
    after the last test has passed: pytest reports success, the exit code is
    not 0. Deleted here (deleteLater, not close: no Unsaved Changes box can
    open once the tests' dialog patches are gone) the shutdown has nothing
    of Qt's left to destroy."""
    yield
    _delete_windows()


@pytest.fixture(scope="module", autouse=True)
def _delete_qt_windows_of_the_file():
    """Delete the windows a test file leaves behind once its fixtures are done
    with them. Every board view filters the whole application's events and a
    theme change restyles every widget, so each window left alive slows all
    the tests after it. The input limit notice stays: it is one label that
    fysa.viewer.input_limits makes once and shows again."""
    yield
    limits = sys.modules.get("fysa.viewer.input_limits")
    _delete_windows([getattr(limits, "_notice", None)])


@pytest.fixture(autouse=True)
def _delete_qt_windows_of_the_test():
    """The same after each test, for the windows opened during it. Those of
    the file's shared fixtures are there before this one starts, so they stay."""
    before = _windows()
    yield
    limits = sys.modules.get("fysa.viewer.input_limits")
    keep = [*before, getattr(limits, "_notice", None)]
    if any(w not in keep for w in _windows()):
        _delete_windows(keep)


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item):
    """Carry out the deleteLater() calls of the test and its fixtures. They
    wait for an event loop to return to, and most tests never run one."""
    if "PySide6.QtWidgets" in sys.modules:
        _delete_now()


def _delete_now() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _windows() -> list:
    """The windows there are now."""
    if "PySide6.QtWidgets" not in sys.modules:
        return []
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return []
    # Qt also lists owned popups as top-level widgets. Let their owners
    # destroy them, since deleting a tool button's menu first can crash Qt.
    return [w for w in QApplication.topLevelWidgets() if w.parentWidget() is None]


def _delete_windows(keep=()) -> None:
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for w in _windows():
        if w not in keep:
            w.deleteLater()
    _delete_now()
    app.processEvents()
    gc.collect()


@pytest.fixture(scope="session")
def sandbox() -> Board:
    return load_board(SANDBOX, use_cache=False)


@pytest.fixture(scope="session")
def kicad_sandbox() -> Board:
    return load_board(KICAD_SANDBOX, use_cache=False)


def menu_entries(menu) -> dict:
    """Every action of a menu and its submenus, by its text before the tab.
    Never call QAction.menu() here: the submenu's Python side is
    lost with the action it came from."""
    from PySide6.QtWidgets import QMenu
    return {act.text().split("\t")[0]: act for m in (menu, *menu.findChildren(QMenu))
            for act in m.actions()}
