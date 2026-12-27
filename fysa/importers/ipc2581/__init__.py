"""IPC-2581 (IPC-DPMX) board import: one XML file holding the whole board.

The file is read by :mod:`fysa.importers.ipc2581.reader` (the standard
library's expat parser, with document type declarations refused) and adapted
in :mod:`fysa.importers.ipc2581.extract` into the
:class:`~fysa.importers.altium.extract.ExtractedProject` the Altium, KiCad
and Allegro importers produce, so the analyses and the viewer work unchanged.

Many tools write ``.xml``, so a path is an IPC-2581 file only when its first
bytes hold the ``IPC-2581`` root element (:func:`is_ipc2581_path`).

What FYSA knows of the format comes from the consortium's public XSD schemas
(revisions B1 and C), one public revision C test file written by Allegro, and
the source of KiCad's exporter; see ``docs/validation.md``. The standard
itself (IPC-2581, a paid document) was not read.
"""
from __future__ import annotations

from pathlib import Path

#: ``.xml`` is what KiCad and Allegro write. ``.cvg`` is accepted as well
#: because the content, not the name, decides.
IPC2581_SUFFIXES: frozenset[str] = frozenset({".xml", ".cvg"})

#: How far into the file the root element is looked for: past the XML
#: declaration and a comment or two.
_HEAD_BYTES = 4096


def is_ipc2581_path(path: str | Path | None) -> bool:
    """True when *path* is a ``.xml`` / ``.cvg`` whose first bytes hold the
    ``<IPC-2581`` root element. An unreadable or missing file is not one."""
    if path is None or Path(path).suffix.lower() not in IPC2581_SUFFIXES:
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(_HEAD_BYTES)
    except OSError:
        return False
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):          # UTF-16 with a byte order mark
        head = head.decode("utf-16", errors="ignore").encode("utf-8")
    return b"<IPC-2581" in head or b":IPC-2581" in head
