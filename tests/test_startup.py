# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_startup.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) tests/test_startup.py at commit
# 1a288a7, with names, steps and commands changed for FYSA.
# AGPL-3.0-or-later; see NOTICE.
"""The splash panel shown while FYSA loads (:mod:`fysa.splash`,
:mod:`fysa.startup`)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from fysa import splash, startup  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

# Runs FYSA.py itself in a process of its own (this one has everything imported
# and a QApplication already) and reports what the panel showed. Settings go to
# an INI file.
_RUN = """
import json, runpy, sys
from PySide6 import QtCore
real, ini = QtCore.QSettings, sys.argv[1]
class Settings(real):
    def __init__(self, *a):
        super().__init__(ini, real.Format.IniFormat)
QtCore.QSettings = Settings
from fysa import splash
heavy = ("numpy", "scipy", "fysa.cli", "fysa.viewer.window")
seen = {"steps": []}
step = splash.step
def stepped(text, done):
    step(text, done)
    if not seen["steps"]:
        seen["at_show"] = [m for m in heavy if m in sys.modules]
        seen["visible"] = splash._window.isVisible()
    seen["steps"].append([text, done, splash.is_open()])
splash.step = stepped
def opened():
    from PySide6.QtWidgets import QApplication
    seen["open"] = splash.is_open()
    seen["windows"] = [type(w).__name__ for w in QApplication.topLevelWidgets()
                       if w.isVisible()]
    QApplication.closeAllWindows()
close = splash.close
def closed():
    close()
    QtCore.QTimer.singleShot(200, opened)
splash.close = closed
sys.argv = ["FYSA.py"]
try:
    runpy.run_path("FYSA.py", run_name="__main__")
except SystemExit as exc:
    seen["exit"] = exc.code
print(json.dumps(seen))
"""


def test_panel_is_up_before_the_program_loads_and_gone_after(tmp_path):
    out = subprocess.run(
        [sys.executable, "-c", _RUN, str(tmp_path / "s.ini")],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "LOCALAPPDATA": str(tmp_path)})
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.splitlines()[-1])
    assert seen["at_show"] == []
    assert seen["visible"]
    texts, done, is_open = zip(*seen["steps"], strict=True)
    assert texts == ("Starting FYSA", *(s[0] for s in startup._STEPS),
                     "Opening the launcher")
    assert list(done) == sorted(done)
    assert all(is_open)
    # The launcher took over: the panel went, and FYSA stayed open.
    assert not seen["open"]
    assert seen["windows"] == ["LauncherWindow"]
    assert seen["exit"] == 0


@pytest.mark.parametrize(("args", "opens"), [
    ([], True),
    (["gui"], True),
    (["gui", "board.kicad_pcb"], True),
    (["-v", "gui", "board.kicad_pcb"], True),
    (["gui", "--help"], False),
    (["--version"], False),
    (["run", "gui"], False),
    (["-v"], False),
])
def test_only_commands_with_a_window_show_the_panel(args, opens):
    assert startup.opens_a_window(args) is opens


def test_no_panel_does_nothing():
    splash.step("Loading", 0.5)
    splash.close()
    assert not splash.is_open()


def test_the_logo_files_are_there():
    from PySide6.QtSvg import QSvgRenderer
    for name in ("copperhead_gem.svg", "copperhead_wordmark.svg"):
        assert QSvgRenderer(str(splash._ASSETS / name)).isValid(), name
    assert (splash._ASSETS / "fysa_wordmark.svg").is_file()


def test_packaged_build_keeps_the_font_list(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("MPLCONFIGDIR", "temporary")
    startup.keep_matplotlib_cache()
    assert os.environ["MPLCONFIGDIR"] == "temporary"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    startup.keep_matplotlib_cache()
    assert Path(os.environ["MPLCONFIGDIR"]) == tmp_path / "FYSA" / "matplotlib"

