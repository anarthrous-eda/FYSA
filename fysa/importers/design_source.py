# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/importers/design_source.py at commit b2ab0a4,
# with names changed for FYSA and its Gerber and sandbox designs left out. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) fypa/design_source.py at
# commit a2c931c: the path tests only. FYPA's solve-metadata helpers and
# wording are left out until FYSA has saved results to describe.
# AGPL-3.0-or-later; see NOTICE.
# The file checks and size limits are from FYPA's fix/security-audit branch (from
# commit a0b699c).
"""Which CAD tool a design path came from.

Code asks here rather than testing suffixes itself, so the kinds are told
apart in one place. Gerber is not read.
"""
from __future__ import annotations

from pathlib import Path

from fysa.importers.allegro import is_allegro_path
from fysa.importers.ipc2581 import is_ipc2581_path
from fysa.importers.kicad import is_kicad_path
from fysa.importers.odbpp import is_odbpp_path

ALTIUM = "altium"
KICAD = "kicad"
#: FYSA: a Cadence Allegro board (``.brd``), fysa.importers.allegro.
ALLEGRO = "allegro"
#: FYSA: an IPC-2581 (IPC-DPMX) XML file, fysa.importers.ipc2581.
IPC2581 = "ipc2581"
#: The tools' names as they are written in the report and the window.
TOOL_NAMES = {ALTIUM: "Altium", KICAD: "KiCad", ALLEGRO: "Allegro"}
TOOL_NAMES[IPC2581] = "IPC-2581"
#: FYSA: an ODB++ job (its folder or an archive of it), fysa.importers.odbpp.
ODBPP = "odbpp"
TOOL_NAMES[ODBPP] = "ODB++"

BOARD_ONLY_SUFFIX = ".pcbdoc"
ALTIUM_PROJECT_SUFFIX = ".prjpcb"


def kind_of_path(path: str | Path | None) -> str:
    """``"kicad"`` for a KiCad board / project path, ``"allegro"`` for an
    Allegro ``.brd``, else ``"altium"``. Reads the first bytes of a ``.brd``."""
    if is_kicad_path(path):
        return KICAD
    if is_allegro_path(path):
        return ALLEGRO
    if is_ipc2581_path(path):
        return IPC2581
    if is_odbpp_path(path):
        return ODBPP
    return ALTIUM


def is_board_only_path(path: str | Path | None) -> bool:
    """True when *path* names an Altium ``.PcbDoc`` used as the design itself
    (imported without its ``.PrjPcb``)."""
    if not path:
        return False
    return Path(path).suffix.lower() == BOARD_ONLY_SUFFIX


def is_design_path(path: str | Path | None) -> bool:
    """True for a file FYSA can read: an Altium ``.PrjPcb`` or ``.PcbDoc``,
    a KiCad ``.kicad_pcb`` / ``.kicad_pro``, or an Allegro ``.brd``."""
    if not path:
        return False
    return (Path(path).suffix.lower() == ALTIUM_PROJECT_SUFFIX
            or is_board_only_path(path) or is_kicad_path(path) or is_allegro_path(path)
            or is_ipc2581_path(path) or is_odbpp_path(path))


def kicad_schematic_path(board: str | Path) -> Path:
    """The root schematic read for a KiCad board: ``<board>.kicad_sch``
    beside it (KiCad names the root sheet after the project)."""
    return Path(board).with_suffix(".kicad_sch")


def design_source_files(path: str | Path) -> list[Path]:
    """The files a design is read from: an Altium project and every
    document it lists (or a lone board), or a KiCad board with its project
    and schematic sheets beside it."""
    p = Path(path)
    if is_odbpp_path(p):
        # FYSA: the archive, or the files read from the job's folder.
        from fysa.importers.odbpp.job import OdbJob, OdbppError
        try:
            return OdbJob.open(p).source_files()
        except (OdbppError, OSError, ValueError):
            return [p]
    suffix = p.suffix.lower()
    files = {p}
    if suffix == ".prjpcb":
        for ext in (".PrjPcbStructure", ".Annotation", ".PrjPcbVariants"):
            files.add(p.with_suffix(ext))
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        from fysa.limits import key_values
        from fysa.safe_paths import on_other_share
        for name in key_values(text, "DocumentPath"):
            if not on_other_share(name, p):
                files.add((p.parent / name).resolve())
    elif suffix in (".kicad_pcb", ".kicad_pro"):
        board = p.with_suffix(".kicad_pcb")
        files |= {board, p.with_suffix(".kicad_pro")}
        files |= set(p.parent.glob("*.kicad_sch"))
    return sorted(files, key=lambda q: str(q).lower())
