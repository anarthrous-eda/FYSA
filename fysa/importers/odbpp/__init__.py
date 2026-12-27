"""ODB++ job import (``matrix/matrix`` and the files below it).

An ODB++ job (the format's "product model") is a folder tree, usually sent
as one archive. FYSA reads the unpacked folder, or a ``.tgz`` / ``.tar.gz`` /
``.tar`` / ``.zip`` of it, into the
:class:`~fysa.importers.altium.extract.ExtractedProject` the other importers
produce. An archive is read in memory and never unpacked to disk.

Written from the ODB++ Design Format Specification, Release 8.1 Update 4
(Siemens, August 2024); see ``docs/odbpp-import.md`` for what is read, what
is left out and what it was tested against.

Not affiliated with or endorsed by Siemens. ODB++ is a trademark of Siemens.
"""
from __future__ import annotations

import os
from pathlib import Path

#: Archive names an ODB++ job is sent as.
ARCHIVE_SUFFIXES: tuple[str, ...] = (".tgz", ".tar.gz", ".tar", ".zip")

# Answers of the archive test, by (path, size, modified time): the test reads
# the archive's list of files, which for a .tgz means unpacking it in memory.
_ARCHIVE_ANSWERS: dict[tuple[str, int, int], bool] = {}


# Suffixes of the other files FYSA opens. A path with one is never an ODB++
# job, and is not looked at on disk: it may be on another computer
# (fysa.safe_paths), and asking Windows about it signs in there.
_OTHER_SUFFIXES = frozenset({".prjpcb", ".pcbdoc", ".kicad_pcb", ".kicad_pro", ".kicad_sch",
                             ".brd", ".fysa", ".tysa", ".whatif", ".xml", ".cvg", ".json"})


def _may_be_job(p: Path) -> bool:
    return p.suffix.lower() not in _OTHER_SUFFIXES


def is_archive_name(path: str | os.PathLike) -> bool:
    """True when *path* is named like an archive an ODB++ job can be in."""
    return str(path).lower().endswith(ARCHIVE_SUFFIXES)


def _has_matrix(folder: Path) -> bool:
    try:
        with os.scandir(folder) as entries:
            inner = [a.path for a in entries
                     if a.name.lower() == "matrix" and a.is_dir(follow_symlinks=False)]
        for folder_path in inner:
            with os.scandir(folder_path) as entries:
                if any(b.name.lower() == "matrix" and b.is_file(follow_symlinks=False)
                       for b in entries):
                    return True
    except OSError:
        pass
    return False


def odbpp_job_path(path: str | Path) -> Path:
    """The path FYSA keeps for an ODB++ job: the job's folder, or its archive.

    A file dialog picks files, not folders, so the ``matrix`` file of an
    unpacked job (``<job>/matrix/matrix``) stands for the job. A folder that
    holds nothing but the job's folder (an archive unpacked with its top
    folder) stands for it too. Any other path is returned unchanged."""
    p = Path(path)
    if not _may_be_job(p):
        return p
    try:
        if (p.name.lower() == "matrix" and p.parent.name.lower() == "matrix" and p.is_file()):
            return p.parent.parent
        if p.is_dir() and not _has_matrix(p):
            inside = [Path(e.path) for e in os.scandir(p) if e.is_dir(follow_symlinks=False)]
            if len(inside) == 1 and _has_matrix(inside[0]):
                return inside[0]
    except OSError:
        pass
    return p


def is_odbpp_path(path: str | Path | None) -> bool:
    """True when *path* is an ODB++ job: a folder with ``matrix/matrix`` in
    it (or its ``matrix`` file), or an archive that holds one. Reads the
    folder's names, or the archive's list of files."""
    if not path or not _may_be_job(Path(path)):
        return False
    p = odbpp_job_path(path)
    try:
        if p.is_dir():
            return _has_matrix(p)
        if not is_archive_name(p) or not p.is_file():
            return False
        st = p.stat()
    except OSError:
        return False
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _ARCHIVE_ANSWERS:
        from fysa.importers.odbpp.job import archive_holds_job
        _ARCHIVE_ANSWERS[key] = archive_holds_job(p)
    return _ARCHIVE_ANSWERS[key]
