"""Regenerate the field-solver validation table in docs/validation.md.

    uv run python scripts/validate_solver2d.py

Prints a Markdown table of TYSA's 2D field solver against closed-form
answers. Paste it into docs/validation.md when the solver changes.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tysa.solver2d import closed_form as cf  # noqa: E402
from tysa.solver2d.fem import CrossSection, Slab, Strip  # noqa: E402
from tysa.solver2d.lines import LineParams, solve_lines  # noqa: E402


def stripline(w, b, er):
    return CrossSection((Strip("s", -w / 2, w / 2, b / 2, b / 2),), (Slab(0, b, er),),
                        b, 8 * b + w, ground_top=True)


def coupled(w, s, b, er):
    return CrossSection((Strip("a", -s / 2 - w, -s / 2, b / 2, b / 2),
                         Strip("b", s / 2, s / 2 + w, b / 2, b / 2)),
                        (Slab(0, b, er),), b, 8 * b + 2 * w + s, ground_top=True)


def microstrip(w, h, er, t=0.0):
    top = 60 * max(h, w / 4)
    return CrossSection((Strip("s", -w / 2, w / 2, h, h + t),), (Slab(0, h, er),),
                        top, top + w)


CASES = []
for wb in (0.2, 0.5, 1.0, 2.0):
    CASES.append((f"Stripline w/b={wb}, Dk 4", "Cohn (exact)", stripline(wb, 1.0, 4.0),
                  lambda p: p.z0(), cf.stripline_z0(wb, 1.0, 4.0), "Z0"))
for w, s in ((0.4, 0.1), (0.4, 0.3), (0.2, 0.6)):
    ze, zo = cf.coupled_stripline_z0(w, s, 1.0, 3.5)
    CASES.append((f"Coupled stripline w={w} s={s} b=1, Dk 3.5", "Cohn (exact)",
                  coupled(w, s, 1.0, 3.5), lambda p: p.even_odd()[0], ze, "Z even"))
    CASES.append((f"Coupled stripline w={w} s={s} b=1, Dk 3.5", "Cohn (exact)",
                  coupled(w, s, 1.0, 3.5), lambda p: p.even_odd()[1], zo, "Z odd"))
for u in (0.5, 1.0, 2.0, 5.0):
    for er in (1.0, 4.3, 10.0):
        CASES.append((f"Microstrip w/h={u}, Dk {er}", "Hammerstad-Jensen",
                      microstrip(u, 1.0, er), lambda p: p.z0(), cf.microstrip_z0(u, 1.0, er),
                      "Z0"))
        if er > 1:
            CASES.append((f"Microstrip w/h={u}, Dk {er}", "Hammerstad-Jensen",
                          microstrip(u, 1.0, er), lambda p: p.eps_eff(),
                          cf.microstrip_eps_eff(u, 1.0, er), "eps_eff"))
for u, tn in ((1.0, 0.05), (1.0, 0.2)):
    CASES.append((f"Microstrip w/h={u}, t/h={tn}, air", "H-J with thickness",
                  microstrip(u, 1.0, 1.0, tn), lambda p: p.z0(),
                  cf.microstrip_z0_thick(u, 1.0, tn, 1.0 + 1e-9), "Z0"))
for u, tn in ((1.0, 0.05), (2.0, 0.1), (1.0, 0.2)):
    CASES.append((f"Microstrip w/h={u}, t/h={tn}, Dk 4.3", "H-J with thickness",
                  microstrip(u, 1.0, 4.3, tn), lambda p: p.z0(),
                  cf.microstrip_z0_thick(u, 1.0, tn, 4.3), "Z0"))


def thick_stripline(w, b, t, er):
    return CrossSection((Strip("s", -w / 2, w / 2, b / 2 - t / 2, b / 2 + t / 2),),
                        (Slab(0, b, er),), b, 8 * b + w, ground_top=True)


# Thick strips against Wheeler's published formulas: an independent check on
# strip thickness (stripline quoted to 0.5 %, microstrip to about 2 %).
for wb, tb in ((0.2, 0.05), (0.5, 0.05), (0.5, 0.1), (1.0, 0.1), (0.3, 0.2)):
    CASES.append((f"Stripline w/b={wb}, t/b={tb}, Dk 4", "Wheeler 1978",
                  thick_stripline(wb, 1.0, tb, 4.0), lambda p: p.z0(),
                  cf.stripline_z0_thick(wb, 1.0, tb, 4.0), "Z0"))
for u, tn, er in ((1.0, 0.05, 4.3), (2.0, 0.1, 4.3), (1.0, 0.2, 4.3), (0.5, 0.2, 4.3),
                  (2.0, 0.3, 4.3)):
    CASES.append((f"Microstrip w/h={u}, t/h={tn}, Dk {er}", "Wheeler 1977",
                  microstrip(u, 1.0, er, tn), lambda p: p.z0(),
                  cf.microstrip_z0_wheeler(u, 1.0, tn, er), "Z0"))


def main() -> None:
    cache: dict[int, LineParams] = {}
    print("| Case | Reference | Quantity | Reference value | TYSA | Error | Nodes | Time |")
    print("|---|---|---|---|---|---|---|---|")
    for name, ref, xs, get, want, what in CASES:
        key = id(xs)
        t0 = time.time()
        p = cache.get(key)
        if p is None:
            p = solve_lines(xs)
            cache[key] = p
        dt = time.time() - t0
        got = get(p)
        err = (got - want) / want * 100
        print(f"| {name} | {ref} | {what} | {want:.3f} | {got:.3f} | {err:+.2f} % "
              f"| {p.n_nodes} | {dt:.2f} s |")


if __name__ == "__main__":
    main()
