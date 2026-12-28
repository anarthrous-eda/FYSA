"""FYSA's fast via against 3D solves of vias of several shapes (docs/validation.md).

    uv run python scripts/validate_via_fields.py            # the stored runs
    uv run python scripts/validate_via_fields.py --solve    # solve them again

``--solve`` needs openEMS (FYSA_OPENEMS) and takes a few minutes: each shape
is solved by FYSA's own 3D solver at Fine, lossless, and kept in
``tests/data/crosscheck/via_shapes``. Every shape is the board of
``crosscheck_3d_structures.py`` with some dimensions changed. The pairs have
two of its vias 1 mm apart on their own traces.
"""
from __future__ import annotations

import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fysa.sim.channel import export_sparams  # noqa: E402
from fysa.sim.netparams import single_to_mixed  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.sim.touchstone import read_touchstone, write_touchstone  # noqa: E402
from fysa.solver2d.board_xsec import trace_impedance  # noqa: E402
from scripts import crosscheck_3d as cc  # noqa: E402

geo = cc.geo                       # the module the boards are drawn from

FOLDER = Path(__file__).resolve().parent.parent / "tests" / "data" / "crosscheck" / "via_shapes"
F_HZ = np.linspace(0.2e9, 30e9, 150)
TO_HZ = 20e9
#: What differs from the board of the cross-check (mm).
SHAPES: dict[str, dict[str, float]] = {
    "base": {},
    "small": {"DRILL_MM": 0.2, "PAD_MM": 0.45, "ANTIPAD_MM": 0.7},
    "wide antipad": {"ANTIPAD_MM": 1.5},
    "far returns": {"GROUND_VIA_Y_MM": 2.0},
    "thin core": {"CORE_MM": 0.4},
    "thick core": {"DRILL_MM": 0.25, "PAD_MM": 0.5, "ANTIPAD_MM": 0.8, "CORE_MM": 1.6},
}
KINDS = ("via_through", "via_stub")
#: Pairs: ground vias beside the two (at +-2 mm), or none.
PAIRS = {"pair": True, "pair, no return": False}
SETTINGS = SimSettings(losses=False, pads=False, via_unused_pads=False, use_3d=False,
                       dispersion=True)


def cases() -> list[tuple[str, str]]:
    return [(n, k) for n in SHAPES for k in KINDS] + [(n, "via_through") for n in PAIRS]


def path_of(name: str, kind: str, ports: int) -> Path:
    return FOLDER / f"{name.replace(', ', '_').replace(' ', '_')}_{kind}.s{ports}p"


def pair_board(returns: bool):
    """Two through vias 1 mm apart, P at y = 0.5 and N at y = -0.5."""
    from fysa.importers.altium.extract import Pt2D, RawRegion
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = cc._stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    for net, y in (("SIG_P", 0.5), ("SIG_N", -0.5)):
        for ref, x, layer in (("J1", -geo.REF_MM, 1), ("J2", geo.REF_MM, 32)):
            d.part(f"{ref}{net[-1]}", "PORT", {"1": net}, at=(x, y))
            d.pads[-1] = replace(d.pads[-1], layer_id=layer)
            d.track(net, (x, y), (0.0, y), width=geo.TRACE_W_MM, layer=layer)
        d.via(net, 0.0, y, diameter=geo.PAD_MM, hole=geo.DRILL_MM)
    if returns:
        for y in (-2.0, 2.0):
            d.via("GND", 0.0, y, diameter=geo.PAD_MM, hole=geo.DRILL_MM)
    hw, hl, r = 6.0, geo.HALF_LENGTH_MM, geo.ANTIPAD_MM / 2 - 0.02
    box = (Pt2D(-hl, -hw), Pt2D(hl, -hw), Pt2D(hl, hw), Pt2D(-hl, hw))
    for lid in (2, 3):
        d.regions.append(RawRegion(
            outline=box, holes=(cc._ring(0, 0.5, r), cc._ring(0, -0.5, r)), layer_id=lid,
            net_index=d.net("GND"), kind=0, is_polygon_outline=False, is_keepout=False,
            is_board_cutout=False))
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def case(name: str, kind: str):
    """``(board, nets, ports, port impedance)``."""
    old = {k: getattr(geo, k) for k in SHAPES.get(name, {})}
    try:
        for k, x in SHAPES.get(name, {}).items():
            setattr(geo, k, x)
        if name in PAIRS:
            b = pair_board(PAIRS[name])
            nets, ports = ["SIG_P", "SIG_N"], ["J1P", "J1N", "J2P", "J2N"]
        else:
            b, nets, ports = cc.fysa_board(geo.STRUCTURES[kind]), ["SIG"], ["J1", "J2"]
    finally:
        for k, x in old.items():
            setattr(geo, k, x)
    return b, nets, [(p, "1") for p in ports], trace_impedance(b.stackup, 1, geo.TRACE_W_MM).z0


def fast(name: str, kind: str, f: np.ndarray, settings: SimSettings = SETTINGS) -> np.ndarray:
    b, nets, ports, z = case(name, kind)
    return export_sparams(b, nets, ports, None, freqs=f, z_ref=z, settings=settings).s


def solve(name: str, kind: str) -> None:
    from fysa.solver3d.install import find_solver
    from fysa.solver3d.solve import solve_at
    from fysa.solver3d.store import Store, find_targets, model_for
    exe = find_solver()
    if exe is None:
        raise SystemExit("openEMS was not found: set FYSA_OPENEMS.")
    b, nets, ports, z = case(name, kind)
    s = replace(SETTINGS, use_3d=True)
    with tempfile.TemporaryDirectory() as tmp:
        st = b.__dict__["_store3d"] = Store(Path(tmp))
        t = find_targets(b, nets, s, losses=False)[0]
        r = solve_at(model_for(b, t, s), exe, "fine")
        st.save(t, r)
        n = export_sparams(b, nets, ports, None, freqs=F_HZ, z_ref=z, settings=s)
    FOLDER.mkdir(parents=True, exist_ok=True)
    write_touchstone(path_of(name, kind, len(ports)), n,
                     comments=[f"{name} {kind}: FYSA's 3D solve (openEMS) at Fine, "
                               f"{geo.REF_MM:g} mm of trace each side, lossless"])
    print(f"solved {name} {kind}", flush=True)


def stored(name: str, kind: str) -> tuple[np.ndarray, np.ndarray]:
    n = read_touchstone(path_of(name, kind, 4 if name in PAIRS else 2))
    return n.freqs_hz, n.s


def rms(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.abs(a - b) ** 2)))


def errors(name: str, kind: str, settings: SimSettings = SETTINGS) -> tuple[float, float]:
    """RMS error of S11 and S21 to 20 GHz (of a pair: differential)."""
    f, ref = stored(name, kind)
    k = f <= TO_HZ
    got = fast(name, kind, f[k], settings)
    ref = ref[k]
    if name in PAIRS:
        got, ref = (single_to_mixed(x, [(0, 1), (2, 3)]).sdd for x in (got, ref))
    return rms(got[:, 0, 0], ref[:, 0, 0]), rms(got[:, 1, 0], ref[:, 1, 0])


def main() -> int:
    if "--solve" in sys.argv:
        for c in cases():
            solve(*c)
    coax = replace(SETTINGS, via_fields=False)
    print("| Via | Coaxial line, S11 | S21 | From its fields, S11 | S21 |\n|---|---|---|---|---|")
    for name, kind in cases():
        a, b = errors(name, kind, coax), errors(name, kind)
        print(f"| {name}, {'stub' if kind == 'via_stub' else 'through'} | {a[0]:.3f} | {a[1]:.3f}"
              f" | {b[0]:.3f} | {b[1]:.3f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
