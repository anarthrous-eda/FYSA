"""Write the starter SI Lab examples (ExampleDesigns/SI_Lab): one ``.whatif``
file for each template in :mod:`fysa.prelayout.templates` except the blank one.

After adding or changing a template, run this from the repository root and list
any new file in ``fysa/examples.py``: ``uv run python tools/make_silab_examples.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "ExampleDesigns" / "SI_Lab"


def file_name(label: str) -> str:
    return label.replace(" ", "_").replace("-", "_") + ".whatif"


def main() -> None:
    sys.path.insert(0, str(REPO))
    from fysa.prelayout.templates import TEMPLATES, make
    OUT.mkdir(parents=True, exist_ok=True)
    for key, (label, _desc, _fn) in TEMPLATES.items():
        if key != "blank":
            print(make(key).save(OUT / file_name(label)))


if __name__ == "__main__":
    main()
