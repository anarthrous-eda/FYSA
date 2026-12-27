"""Write SI_Test_Board.kicad_pcb from Antmicro's Signal Integrity Test Board.

  git clone https://github.com/antmicro/signal-integrity-test-board
  python make_board.py path/to/signal-integrity-test-board [output.kicad_pcb]

The board is Antmicro's (Apache-2.0, see ../LICENSE), commit COMMIT below.
Two changes are made, and nothing else is touched:

1. The drawings inside footprints (outlines, logos, 3D model links) are
   dropped. They are 6.5 MB of the 6.8 MB file and carry no copper.
2. R3 and R4, the 0 ohm links from the ends of the two stubs to ground, are
   marked "do not populate" the way KiCad 8 writes it (`dnp` in the
   footprint's `attr`). The design marks them with a field named "DNP"
   instead, which FYSA does not read, and the measurements show open stubs
   (no reflection at low frequency). compare.py also reports what FYSA gives
   with the links left fitted.
"""
import sys
from pathlib import Path

COMMIT = "de0b5922c372481bb146cbd1d0a9f3b7e97c124a"
DROP = ("fp_line", "fp_poly", "fp_arc", "fp_circle", "fp_rect", "fp_curve", "model")
NOT_FITTED = ("R3", "R4")


def children(text: str, start: int) -> list[tuple[int, int]]:
    """Spans of the nodes directly inside the node that opens at *start*."""
    out, depth, quoted, i, begin = [], 0, False, start, -1
    while i < len(text):
        ch = text[i]
        if quoted:
            if ch == "\\":
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            depth += 1
            if depth == 2:
                begin = i
        elif ch == ")":
            if depth == 2:
                out.append((begin, i + 1))
            depth -= 1
            if depth == 0:
                break
        i += 1
    return out


def head(node: str) -> str:
    return node[1:].split(None, 1)[0].rstrip(")")


def slim_footprint(fp: str) -> str:
    kids = [fp[a:b] for a, b in children(fp, 0)]
    first = fp[:fp.index(kids[0])] if kids else fp
    ref = next((k.split('"')[1] for k in kids if k.startswith("(fp_text reference")), "")
    keep = []
    for k in kids:
        if head(k) in DROP:
            continue
        if head(k) == "attr" and ref in NOT_FITTED and " dnp" not in k:
            k = k[:-1] + " dnp)"
        keep.append(k)
    return first.rstrip() + "\n    " + "\n    ".join(keep) + "\n  )"


def main(source: Path, out: Path) -> None:
    text = source.read_text(encoding="utf-8")
    parts = ["(kicad_pcb"]
    for a, b in children(text, text.index("(")):
        node = text[a:b]
        parts.append("  " + (slim_footprint(node) if head(node) == "footprint" else node))
    out.write_text("\n".join(parts) + "\n)\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    main(Path(sys.argv[1]) / "si-simulation-test-board.kicad_pcb",
         Path(sys.argv[2]) if len(sys.argv) > 2 else here.parent / "SI_Test_Board.kicad_pcb")
