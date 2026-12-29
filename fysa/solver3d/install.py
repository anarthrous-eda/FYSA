"""Finding openEMS, and downloading it on request.

FYSA does not contain openEMS (GPL-3.0-or-later): it runs whichever copy it
finds as a separate program, in this order:

1. the program named by the ``FYSA_OPENEMS`` environment variable,
2. one the user chose,
3. the one FYSA downloaded,
4. ``openEMS`` on the search path.

The download is the openEMS project's own Windows package, from its GitHub
release page. The release, the size and the SHA-256 are fixed here, and a
file that differs is refused.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fysa.app_dirs import user_data_dir
from fysa.solver3d.openems import Cancelled, SolverError, program_env, spawn_kwargs

log = logging.getLogger(__name__)

ENV = "FYSA_OPENEMS"
HOME_PAGE = "https://www.openems.de"


@dataclass(frozen=True)
class Package:
    version: str
    url: str
    size: int
    sha256: str
    exe: str                      # inside the archive


PACKAGE = Package(
    "0.37.0",
    "https://github.com/thliebig/openEMS-Project/releases/download/v0.37.0/"
    "openEMS_x64_v0.37.0_msvc.zip",
    65_207_912, "e4f14fd6e9be7d0c1fd9c244768c21c1c2b62b8aa81f08253ebf6e06040cda5a",
    "openEMS/openEMS.exe")
#: The unpacked files may not be larger than this (the package has 156 MB).
MAX_UNPACKED = 600_000_000
#: How long a program may take to say what it is (s).
ANSWER_S = 60.0


def install_dir(p: Package = PACKAGE) -> Path:
    return user_data_dir() / "openEMS" / f"v{p.version}"


def can_download() -> bool:
    """The package is for 64-bit Windows."""
    return sys.platform == "win32" and sys.maxsize > 2 ** 32


# --- what is remembered (the chosen program, the speed seen) ---------------------------

def _config_path() -> Path:
    return user_data_dir() / "solver3d.json"


def _config() -> dict:
    try:
        d = json.loads(_config_path().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(**values) -> None:
    d = {**_config(), **values}
    try:
        path = _config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: v for k, v in d.items() if v is not None}, indent=1),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        log.warning("Could not save the 3D solver settings: %s", e)


def choose(exe: Path | None) -> None:
    """Use this program from now on (None: back to the automatic choice)."""
    _remember(exe=str(exe) if exe else None)


def seen_speed() -> float | None:
    """Million cells a second of each run of the last solve on this computer."""
    v = _config().get("mcells_per_s")
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def remember_speed(mcells_per_s: float) -> None:
    if mcells_per_s > 0:
        _remember(mcells_per_s=round(mcells_per_s, 2))


# --- finding ---------------------------------------------------------------------------

def find_solver() -> Path | None:
    chosen = _config().get("exe")
    for c in (os.environ.get(ENV), chosen, install_dir() / PACKAGE.exe):
        if c and Path(c).is_file():
            return Path(c)
    found = shutil.which("openEMS")
    return Path(found) if found else None


def solver_version(exe: Path) -> str:
    """The version openEMS prints when it starts; :class:`SolverError` when
    the program does not run or is something else."""
    try:
        r = subprocess.run([str(exe)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=ANSWER_S,
                           env=program_env(exe), cwd=exe.parent, text=True,
                           encoding="utf-8", errors="replace",
                           check=False, **spawn_kwargs())
    except (OSError, subprocess.SubprocessError) as e:
        raise SolverError(f"{exe} does not run: {e}") from e
    k = re.search(r"openEMS.*?version\s+v?([\w.\-+]+)", r.stdout or "")
    if k is None:
        raise SolverError(f"{exe} does not answer as openEMS does (exit code {r.returncode}).")
    return k[1]


# --- downloading -----------------------------------------------------------------------

def _fetch(p: Package, to: Path, progress, cancel: threading.Event) -> None:
    digest, got = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(p.url, timeout=30) as src, to.open("wb") as out:  # noqa: S310
            while chunk := src.read(1 << 18):
                if cancel.is_set():
                    raise Cancelled("The download was stopped.")
                got += len(chunk)
                if got > p.size:
                    break
                digest.update(chunk)
                out.write(chunk)
                if progress:
                    progress(0.9 * got / p.size,
                             f"Downloading: {got / 1e6:.0f} of {p.size / 1e6:.0f} MB")
    except OSError as e:
        raise SolverError(f"openEMS could not be downloaded: {e}") from e
    if got != p.size or digest.hexdigest() != p.sha256:
        raise SolverError("The downloaded file is not the openEMS package FYSA expects (its "
                          "size or checksum differs), so it was deleted.")


def _unpack(archive: Path, to: Path, cancel: threading.Event) -> None:
    root = to.resolve()
    try:
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise SolverError("The openEMS package is larger than it should be.")
            for i in infos:
                if not (root / i.filename).resolve().is_relative_to(root):
                    raise SolverError("The openEMS package holds a file outside its folder.")
            for i in infos:
                if cancel.is_set():
                    raise Cancelled("The download was stopped.")
                z.extract(i, root)
    except (OSError, zipfile.BadZipFile) as e:
        raise SolverError(f"The openEMS package could not be unpacked: {e}") from e


def download(progress: Callable[[float, str], None] | None = None,
             cancel: threading.Event | None = None, *, package: Package = PACKAGE,
             folder: Path | None = None) -> Path:
    """Fetch, check and unpack *package*; returns its program. Nothing is
    left behind when it fails or is stopped."""
    stop = cancel or threading.Event()
    dest = folder or install_dir(package)
    exe = dest / package.exe
    if exe.is_file():
        return exe
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="download_", dir=dest.parent))
    except OSError as e:
        raise SolverError(f"{dest.parent} cannot be written: {e}") from e
    try:
        _fetch(package, tmp / "package.zip", progress, stop)
        if progress:
            progress(0.92, "Unpacking")
        _unpack(tmp / "package.zip", tmp / "files", stop)
        if not (tmp / "files" / package.exe).is_file():
            raise SolverError(f"The openEMS package has no {package.exe}.")
        if dest.exists():                    # an earlier copy without its program
            shutil.rmtree(dest)
        try:
            os.replace(tmp / "files", dest)
        except OSError as e:
            raise SolverError(f"openEMS could not be put in {dest}: {e}") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if progress:
        progress(1.0, "openEMS is installed")
    return exe
