"""The files of an ODB++ job, from a folder or from an archive.

A job comes from someone else, so nothing here trusts it:

* an archive is never unpacked to disk. The files FYSA reads are read into
  memory, by name, and nothing is written; a member named ``../../x`` or
  ``/etc/x``, a link or a device is skipped. So there is no path for an
  archive to write outside a folder;
* in a folder, links are not followed;
* sizes are capped (:data:`MAX_FILE_BYTES`, :data:`MAX_JOB_BYTES`,
  :data:`MAX_MEMBERS`), also for what a compressed file unpacks to.

The caps are FYSA's own choice, not from the ODB++ specification, which sets
no size limit. For scale: the larger of the two real jobs this reader was
run on holds 1190 files and 57 MB unpacked (docs/odbpp-import.md).

Names are matched without case: the specification asks for lower-case entity
names (section "Legal Entity Names"), tools write the matrix in upper case
and the folders in lower case, and Windows folders do not tell them apart.

A file may be stored compressed, as ``<name>.Z`` (specification, "Large File
Compression": "standard UNIX compression format"), which is the LZW coding
of compress(1). :func:`unix_uncompress` decodes it.
"""
from __future__ import annotations

import os
import re
import tarfile
import zipfile
from pathlib import Path

from fysa.limits import MB, TooLargeError

#: One file of a job, as stored and unpacked.
MAX_FILE_BYTES = 512 * MB
#: All the files FYSA reads from one job together, and an archive's members
#: together (read or not: a .tgz is unpacked in memory to get past them).
MAX_JOB_BYTES = 4096 * MB
#: Files and folders in one job.
MAX_MEMBERS = 500_000

# The files FYSA reads, as lower-case paths below the job's folder.
_WANTED = re.compile(
    r"(?:matrix/(?:matrix|stackup\.xml)"
    r"|misc/(?:info|attrlist)"
    r"|steps/[^/]+/(?:stephdr|profile|attrlist|eda/data)"
    r"|steps/[^/]+/layers/[^/]+/(?:features|attrlist|components|tools)"
    r"|symbols/[^/]+/features)(?:\.z)?")


class OdbppError(ValueError):
    """The ODB++ job cannot be read."""


def unix_uncompress(data: bytes, limit: int = MAX_FILE_BYTES) -> bytes:
    """Decode a compress(1) ``.Z`` file.

    The format is LZW with codes of 9 bits growing to at most 10 to 16, packed
    least significant bit first, an optional CLEAR code (256), and codes
    written in groups of eight: when the code width changes, or after a
    CLEAR, the rest of the current group is padding. Written from the
    description of the format in ncompress (compress42.c, public domain,
    github.com/vapier/ncompress) and checked in the tests against files made
    by ncompress 5.0; no code is taken from it."""
    if len(data) < 3 or data[0] != 0x1F or data[1] != 0x9D:
        raise OdbppError("not a compress (.Z) file")
    max_bits = data[2] & 0x1F
    block_mode = bool(data[2] & 0x80)
    # A file limited to 9-bit codes (compress -b 9) is refused: ncompress 5.0
    # cannot read back its own, so there is nothing to check a decoder against.
    if not 10 <= max_bits <= 16:
        raise OdbppError("damaged compress (.Z) file, or one with 9-bit codes only")
    body = data[3:]
    total_bits = len(body) * 8
    table: list[bytes] = [bytes((i,)) for i in range(256)]
    first_free = 256
    if block_mode:
        table.append(b"")           # 256 is the CLEAR code
        first_free = 257
    top = 1 << max_bits

    def last_code(bits: int) -> int:
        return top if bits == max_bits else (1 << bits) - 1

    n_bits = 9
    max_code = last_code(n_bits)
    pos = run_start = 0
    out: list[bytes] = []
    size = 0
    previous: bytes | None = None

    def aligned() -> int:
        group = n_bits * 8
        return run_start + -(-(pos - run_start) // group) * group

    while True:
        if len(table) > max_code:
            pos = run_start = aligned()
            n_bits += 1
            max_code = last_code(n_bits)
        if pos + n_bits > total_bits:
            break
        at = pos >> 3
        code = (int.from_bytes(body[at:at + 4], "little") >> (pos & 7)) & ((1 << n_bits) - 1)
        pos += n_bits
        if previous is None:
            if code > 255:
                raise OdbppError("damaged compress (.Z) file")
            entry = table[code]
        elif code == 256 and block_mode:
            pos = run_start = aligned()
            del table[first_free:]
            n_bits = 9
            max_code = last_code(n_bits)
            previous = None
            continue
        else:
            if code < len(table):
                entry = table[code]
            elif code == len(table):
                entry = previous + previous[:1]
            else:
                raise OdbppError("damaged compress (.Z) file")
            if len(table) < top:
                table.append(previous + entry[:1])
        out.append(entry)
        size += len(entry)
        if size > limit:
            raise TooLargeError(
                f"a compressed file in the ODB++ job unpacks to more than "
                f"{limit / MB:.0f} MB, the most FYSA reads for one file")
        previous = entry
    return b"".join(out)


def _safe_parts(name: str) -> list[str] | None:
    """The parts of an archive member's name, or None for a name that is not
    a plain path below the archive's top (absolute, a drive, ``..``)."""
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return parts


def _tail_in_job(parts: list[str]) -> tuple[int, str] | None:
    """Where a wanted file's path starts in *parts*: ``(index, lower-case
    path below the job)``, or None when the file is not one FYSA reads."""
    low = [p.lower() for p in parts]
    for i in range(len(low)):
        if low[i] in ("matrix", "misc", "steps", "symbols"):
            tail = "/".join(low[i:])
            if _WANTED.fullmatch(tail):
                return i, tail
    return None


def _tar_members(path: Path):
    """``(name, size, read())`` of each plain file in a tar archive."""
    with tarfile.open(path, "r:*") as tar:
        for info in tar:
            if info.isreg():
                yield info.name, info.size, (lambda i=info: tar.extractfile(i))


def _zip_members(path: Path):
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if not info.is_dir():
                yield info.filename, info.file_size, (lambda i=info: z.open(i))


def _members(path: Path):
    if str(path).lower().endswith(".zip"):
        return _zip_members(path)
    return _tar_members(path)


def archive_holds_job(path: str | Path) -> bool:
    """True when the archive has a ``matrix/matrix`` in it. Reads the names
    only; a file that is not an archive, or is damaged, is not a job."""
    seen = 0
    try:
        for name, _size, _read in _members(Path(path)):
            seen += 1
            if seen > MAX_MEMBERS:
                return False
            parts = _safe_parts(name)
            if parts and len(parts) >= 2 and [p.lower() for p in parts[-2:]] == ["matrix",
                                                                                 "matrix"]:
                return True
    except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError, ValueError):
        return False
    return False


class OdbJob:
    """The files of one job, by lower-case path below the job's folder
    (``steps/pcb/layers/top/features``)."""

    def __init__(self, path: Path, name: str, files: dict[str, bytes | Path]) -> None:
        self.path = path
        self.name = name
        # path -> bytes (from an archive) or Path (in a folder)
        self._files = files
        self._read_bytes = 0

    # --- opening ---------------------------------------------------------------------

    @classmethod
    def open(cls, path: str | Path) -> OdbJob:
        from fysa.importers.odbpp import is_archive_name, odbpp_job_path
        p = odbpp_job_path(path)
        if p.is_dir():
            return cls._from_folder(p)
        if p.is_file() and is_archive_name(p):
            return cls._from_archive(p)
        raise FileNotFoundError(f"ODB++ job not found: {p}")

    @classmethod
    def _from_folder(cls, root: Path) -> OdbJob:
        files: dict[str, bytes | Path] = {}
        seen = 0
        stack = [(root, "")]
        while stack:
            folder, prefix = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for e in entries:
                seen += 1
                if seen > MAX_MEMBERS:
                    raise TooLargeError(
                        f"{root.name} holds more than {MAX_MEMBERS} files, the most FYSA "
                        "reads for an ODB++ job")
                rel = prefix + e.name.lower()
                if e.is_symlink():
                    continue            # a link can lead out of the job
                if e.is_dir(follow_symlinks=False):
                    # Only the folders the wanted files are in are walked.
                    if rel.split("/")[0] in ("matrix", "misc", "steps", "symbols"):
                        stack.append((Path(e.path), rel + "/"))
                elif _WANTED.fullmatch(rel):
                    files.setdefault(rel, Path(e.path))
        if "matrix/matrix" not in files:
            raise OdbppError(f"{root.name} is not an ODB++ job: it has no matrix/matrix file.")
        return cls(root, root.name, files)

    @classmethod
    def _from_archive(cls, path: Path) -> OdbJob:
        found: dict[tuple[str, ...], dict[str, bytes | Path]] = {}
        seen = 0
        total = 0
        kept = 0
        try:
            for name, size, opener in _members(path):
                seen += 1
                total += max(0, size)
                if seen > MAX_MEMBERS:
                    raise TooLargeError(
                        f"{path.name} holds more than {MAX_MEMBERS} files, the most FYSA "
                        "reads for an ODB++ job")
                if total > MAX_JOB_BYTES:
                    raise TooLargeError(
                        f"{path.name} unpacks to more than {MAX_JOB_BYTES / MB:.0f} MB, the "
                        "most FYSA reads for an ODB++ job")
                parts = _safe_parts(name)
                if not parts:
                    continue
                where = _tail_in_job(parts)
                if where is None:
                    continue
                if size > MAX_FILE_BYTES:
                    raise TooLargeError(
                        f"{parts[-1]} in {path.name} is {size / MB:.0f} MB; the most FYSA "
                        f"reads for one file of an ODB++ job is {MAX_FILE_BYTES / MB:.0f} MB")
                fh = opener()
                if fh is None:
                    continue
                with fh:
                    # A zip's stated size is not to be trusted: read to the cap.
                    data = fh.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    raise TooLargeError(
                        f"{parts[-1]} in {path.name} unpacks to more than "
                        f"{MAX_FILE_BYTES / MB:.0f} MB, the most FYSA reads for one file")
                kept += len(data)
                if kept > MAX_JOB_BYTES:
                    raise TooLargeError(
                        f"{path.name} unpacks to more than {MAX_JOB_BYTES / MB:.0f} MB, the "
                        "most FYSA reads for an ODB++ job")
                i, tail = where
                found.setdefault(tuple(parts[:i]), {}).setdefault(tail, data)
        except (tarfile.TarError, zipfile.BadZipFile, EOFError) as e:
            raise OdbppError(f"{path.name} cannot be read as an archive: {e}") from e
        roots = [r for r, files in found.items() if "matrix/matrix" in files]
        if not roots:
            raise OdbppError(f"{path.name} holds no ODB++ job: it has no matrix/matrix file.")
        root = min(roots, key=len)          # the outermost job
        name = root[-1] if root else re.sub(r"(\.tar)?\.[^.]+$", "", path.name, flags=re.I)
        return cls(path, name, found[root])

    # --- reading ---------------------------------------------------------------------

    def has(self, rel: str) -> bool:
        rel = rel.lower()
        return rel in self._files or rel + ".z" in self._files

    def text(self, rel: str) -> str | None:
        """The file's text, unpacked when it is stored as ``<name>.Z``; None
        when the job has no such file."""
        rel = rel.lower()
        packed = False
        src = self._files.get(rel)
        if src is None:
            src = self._files.get(rel + ".z")
            packed = True
        if src is None:
            return None
        data: bytes
        if isinstance(src, Path):
            try:
                size = src.stat().st_size
                if size > MAX_FILE_BYTES:
                    raise TooLargeError(
                        f"{src.name} is {size / MB:.0f} MB; the most FYSA reads for one "
                        f"file of an ODB++ job is {MAX_FILE_BYTES / MB:.0f} MB")
                data = src.read_bytes()
            except OSError as e:
                raise OdbppError(f"Could not read {rel} of the ODB++ job: {e}") from e
        else:
            data = src
        if packed:
            data = unix_uncompress(data)
        self._read_bytes += len(data)
        if self._read_bytes > MAX_JOB_BYTES:
            raise TooLargeError(
                f"{self.name} holds more than {MAX_JOB_BYTES / MB:.0f} MB, the most FYSA "
                "reads for an ODB++ job")
        # The format is ASCII (specification, "Format Definition"); a stray
        # byte in a name must not stop the read.
        return data.decode("utf-8", errors="replace")

    def children(self, rel: str) -> list[str]:
        """Lower-case names of the folders below *rel* that hold a wanted
        file (``children("steps")``: the steps)."""
        prefix = rel.lower().rstrip("/") + "/"
        out: dict[str, None] = {}
        for name in self._files:
            if name.startswith(prefix):
                rest = name[len(prefix):]
                if "/" in rest:
                    out.setdefault(rest.split("/")[0])
        return list(out)

    def source_files(self) -> list[Path]:
        """The files on disk the job is read from (for the reload watch)."""
        if self.path.is_file():
            return [self.path]
        return sorted(p for p in self._files.values() if isinstance(p, Path))
