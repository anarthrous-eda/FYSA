#!/usr/bin/env python3
"""FYSA launcher shim.

The implementation lives in the :mod:`fysa` package; see ``fysa/cli.py``.
This shim stays at the repository root so ``python FYSA.py <subcommand> ...``
and a PyInstaller build have one fixed entry point, as FYPA.py does.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _sync_venv_if_stale() -> None:
    """Bring the project's .venv up to date when a pull changed its dependencies.

    ``uv run`` syncs before every run, but launching ``.venv\\Scripts\\python.exe
    FYSA.py`` directly (as VS Code's Run button does) skips that, so a pull that
    adds a dependency would fail with ModuleNotFoundError. A stamp file in the
    venv records the last sync; when pyproject.toml or uv.lock is newer, run
    ``uv sync --inexact`` (--inexact keeps opt-in extras and groups installed).
    Does nothing in a frozen build, outside the project's own .venv, or without uv.
    """
    if getattr(sys, "frozen", False):
        return
    root = Path(__file__).resolve().parent
    venv = root / ".venv"
    try:
        if not os.path.samefile(sys.prefix, venv):
            return
    except OSError:
        return
    uv = shutil.which("uv")
    if uv is None:
        return
    stamp = venv / ".fysa-synced"
    sources = [root / "pyproject.toml", root / "uv.lock"]
    try:
        stamp_time = stamp.stat().st_mtime
    except OSError:
        stamp_time = 0.0
    if not any(p.exists() and p.stat().st_mtime > stamp_time for p in sources):
        return
    print("FYSA: dependencies changed, running 'uv sync'...", file=sys.stderr)
    if subprocess.run([uv, "sync", "--inexact"], cwd=root).returncode == 0:
        stamp.touch()
    else:
        print("FYSA: 'uv sync' failed; run it by hand to see why.", file=sys.stderr)


if __name__ == "__main__":
    # The current folder can be that of a design. Worker processes must not
    # import modules from it, nor Windows look there for uv. A FYSA started
    # from this one gets the settings too, so name this folder.
    os.environ["PYTHONSAFEPATH"] = "1"
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here not in sys.path:
        sys.path.insert(0, _here)

    _sync_venv_if_stale()

    from fysa.startup import keep_matplotlib_cache, load_behind_splash, opens_a_window

    # Before freeze_support(), so worker processes get it too.
    keep_matplotlib_cache()

    # Required on Windows when frozen with PyInstaller: worker processes
    # started with 'spawn' would otherwise re-enter main(). No-op in a dev
    # checkout and on POSIX.
    import multiprocessing

    multiprocessing.freeze_support()

    # An installed build is also started by its installer, to finish an
    # install, update or uninstall. Answer that before loading the program.
    # After freeze_support(), so worker processes never get here.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        from fysa.updates import run_startup_hook

        run_startup_hook()

    if opens_a_window(sys.argv[1:]):
        load_behind_splash()

    from fysa.cli import main

    sys.exit(main())
