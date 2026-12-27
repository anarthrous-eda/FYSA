"""Download the public IPC-2581 files FYSA's importer tests can use.

They are not shipped with FYSA: the test board is 3 MB and none of the three
carries a licence statement of its own. All come from KiCad's source tree
(github.com/KiCad/kicad-source-mirror, GPL-3.0-or-later), pinned to one
commit so the tests' numbers stay the ones in docs/validation.md:

* ``testcase3-RevC-full.xml`` - the IPC-2581 consortium's revision C
  "testcase 3", written by Allegro 17.4 (``qa/data/pcbnew/plugins/2581``);
* ``IPC-2581B1.xsd`` and ``IPC-2581C.xsd`` - the consortium's schemas for
  revisions B1 and C (``qa/data/pcbnew/ipc2581``).

Usage::

    uv run python scripts/fetch_ipc2581_testdata.py [folder]

The folder defaults to ``ipc2581-testdata`` beside the FYSA checkout, where
``tests/test_import_ipc2581.py`` looks (or set ``IPC2581_TESTDATA``).
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "5f4d909e7c806e6ac59ff3f18035d208f33b8d0c"
BASE = f"https://raw.githubusercontent.com/KiCad/kicad-source-mirror/{COMMIT}/"
#: path in KiCad's tree -> first 16 hex digits of the file's SHA-256.
FILES = {
    "qa/data/pcbnew/plugins/2581/testcase3-RevC-full.xml": "f568e4dcfe1aca18",
    "qa/data/pcbnew/ipc2581/IPC-2581B1.xsd": "8c88219f0bfeb409",
    "qa/data/pcbnew/ipc2581/IPC-2581C.xsd": "17dd88489762b733",
}


def main(argv: list[str]) -> int:
    repo = Path(__file__).resolve().parent.parent
    folder = Path(argv[1]) if len(argv) > 1 else repo.parent / "ipc2581-testdata"
    folder.mkdir(parents=True, exist_ok=True)
    for rel, digest in FILES.items():
        target = folder / Path(rel).name
        if not target.is_file():
            print(f"downloading {target.name}")
            with urllib.request.urlopen(BASE + rel, timeout=120) as response:  # noqa: S310
                target.write_bytes(response.read())
        found = hashlib.sha256(target.read_bytes()).hexdigest()[:16]
        if found != digest:
            print(f"{target} is not the pinned file (sha256 {found}..., expected {digest}...)")
            return 1
    print(f"IPC-2581 test files are in {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
