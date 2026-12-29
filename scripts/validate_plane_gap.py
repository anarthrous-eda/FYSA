"""FYSA's plane-gap model against stored openEMS (3D FDTD) results.

    uv run python scripts/validate_plane_gap.py            # the stored figures
    uv run python scripts/validate_plane_gap.py --solve    # the pairs again (openEMS)

For each slot or split solved with openEMS (the cross-check's ``slot`` and
``split``, and the extra slots of ``plane_gap_openems.py``) this builds the
same board in FYSA, with the plane as copper with the opening cut out, and
compares what FYSA's line model then gives with *Model plane gaps* on:

* S21 at 1, 2, 3, 5 and 10 GHz, both normalised to each tool's own trace
  impedance, reference planes 6 mm either side of the opening;
* the series inductance at low frequency. A short opening is a series L
  less a little shunt C (the trace's lost capacitance over it), and the two
  have opposite signs in S11 and the same sign in S21, so the inductance
  itself is the mean of the L read from S11 (``S11 = +jwL / 2Z0``) and
  the L read from the phase of S21 (``S21 = 1 - jwL / 2Z0``; D. M. Pozar,
  Microwave Engineering, table 4.1), each taken up to 2 GHz;
* the delay added over the plain line: the slope of the phase of S21 over
  the plain line's between 0.5 and 5 GHz (as ``crosscheck_3d.py``).

Two traces 1.2 mm apart over one opening are held to FYSA's own 3D solver at
Fine (``tests/data/crosscheck/pair_gaps``), as the 4 ports at the crossing.

The figures printed are the ones docs/validation.md quotes, and
``tests/test_plane_gap.py`` holds FYSA to them.
"""
from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import crosscheck_3d_structures as geo  # noqa: E402
import plane_gap_openems as extra  # noqa: E402

from fysa.importers.altium.extract import (  # noqa: E402
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    Pt2D,
    RawRegion,
    RawStackPly,
    RawStackupLayer,
)
from fysa.sim.channel import export_sparams  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.sim.touchstone import Network, read_touchstone, write_touchstone  # noqa: E402
from fysa.solver2d.board_xsec import trace_impedance  # noqa: E402

extra.register()
OUT = ROOT / "tests" / "data" / "crosscheck" / "openems"
L1, L2, L3, L4 = 1, 2, 3, 32
MESHES = ("coarse", "medium", "fine")
F_GHZ = (1.0, 2.0, 3.0, 5.0, 10.0)
CASES = ("slot", "slot_1x4", "slot_0p5x12", "split")


def stackup() -> tuple[tuple[RawStackupLayer, ...], tuple[RawStackPly, ...]]:
    """The cross-check's four-layer board (as ``crosscheck_3d.py`` builds it)."""
    t = geo.FYSA_COPPER_MM

    def row(lid, name, nxt, gap):
        return RawStackupLayer(layer_id=lid, name=name, copper_thickness_mm=t,
                               dielectric_thickness_mm=gap, next_layer_id=nxt, is_plane=False,
                               plane_net_name=None, mech_enabled=True, dielectric_dk=geo.DK,
                               dielectric_df=0.0)
    rows = (row(L1, "L1", L2, geo.PREPREG_MM), row(L2, "L2", L3, geo.CORE_MM),
            row(L3, "L3", L4, geo.PREPREG_MM), row(L4, "L4", 0, 0.0))
    cu, di = STACK_PLY_COPPER, STACK_PLY_DIELECTRIC
    plies = (RawStackPly("L1", cu, t, layer_id=L1),
             RawStackPly("Prepreg 1", di, geo.PREPREG_MM, geo.DK, 0.0),
             RawStackPly("L2", cu, t, layer_id=L2),
             RawStackPly("Core", di, geo.CORE_MM, geo.DK, 0.0),
             RawStackPly("L3", cu, t, layer_id=L3),
             RawStackPly("Prepreg 2", di, geo.PREPREG_MM, geo.DK, 0.0),
             RawStackPly("L4", cu, t, layer_id=L4))
    return rows, plies


def gap_board(slot_mm: tuple[float, float] | None, *, half_width_mm: float = 7.0,
              backing: bool = True, offset_mm: float = 0.0, split_nets: bool = False,
              caps: tuple[tuple[str, float], ...] = ()):
    """The L1 trace over the L2 plane with a slot ``(width along the trace,
    length across it)`` cut in it (length 0: split right across; ``None``:
    solid), centred *offset_mm* off the trace. *backing*: the solid L3
    plane below. *split_nets*: the two halves of a split plane are two
    nets, GND and VCC; *caps* are then capacitors ``(value, distance along
    the split from the trace)`` between them."""
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    ref, hl, hw = geo.REF_MM, geo.HALF_LENGTH_MM, half_width_mm
    d.part("J1", "PORT", {"1": "SIG"}, at=(-ref, 0.0))
    d.part("J2", "PORT", {"1": "SIG"}, at=(ref, 0.0))
    d.track("SIG", (-ref, 0.0), (ref, 0.0), width=geo.TRACE_W_MM, layer=L1)
    gnd = d.net("GND")

    def region(lid, x0, x1, net, holes=()):
        box = (Pt2D(x0, -hw), Pt2D(x1, -hw), Pt2D(x1, hw), Pt2D(x0, hw))
        d.regions.append(RawRegion(outline=box, holes=holes, layer_id=lid, net_index=net,
                                   kind=0, is_polygon_outline=False, is_keepout=False,
                                   is_board_cutout=False))
    if slot_mm is None:
        region(L2, -hl, hl, gnd)
    elif slot_mm[1] <= 0:
        region(L2, -hl, -slot_mm[0] / 2, gnd)
        region(L2, slot_mm[0] / 2, hl, d.net("VCC") if split_nets else gnd)
    else:
        sw, sl = slot_mm[0] / 2, slot_mm[1] / 2
        hole = (Pt2D(-sw, offset_mm - sl), Pt2D(sw, offset_mm - sl),
                Pt2D(sw, offset_mm + sl), Pt2D(-sw, offset_mm + sl))
        region(L2, -hl, hl, gnd, (hole,))
    if backing:
        region(L3, -hl, hl, gnd)
    if split_nets:
        d.power_ports = ["GND", "VCC"]
        for k, (value, y) in enumerate(caps):
            d.part(f"C{k + 1}", value, {"1": "GND", "2": "VCC"}, at=(-0.5, y))
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def board_of(name: str):
    s = geo.STRUCTURES[name]
    return gap_board(s.slot_mm, half_width_mm=s.half_width_mm)


def fysa_sparams(board, f: np.ndarray, *, gaps: bool = True):
    """``(S11, S21, trace Z0)`` from FYSA, losses and dispersion off,
    normalised to its own impedance of the trace."""
    z = trace_impedance(board.stackup, L1, geo.TRACE_W_MM).z0
    net = export_sparams(board, ["SIG"], [("J1", "1"), ("J2", "1")], None, freqs=f, z_ref=z,
                         settings=SimSettings(losses=False, pads=False, plane_gaps=gaps,
                                              dispersion=False))
    return net.s[:, 0, 0], net.s[:, 1, 0], z


def load(name: str, level: str):
    """``(f, S11, S21, trace Z0 at low frequency)`` of a stored openEMS run,
    or None."""
    p = OUT / f"{name}_{level}.s2p"
    if not p.exists():
        return None
    net = read_touchstone(p)
    info = json.loads((OUT / f"{name}_{level}.json").read_text())
    return net.freqs_hz, net.s[:, 0, 0], net.s[:, 1, 0], float(info["line_z_ohm"][1])


def series_l_nh(f: np.ndarray, s11: np.ndarray, s21: np.ndarray, line21: np.ndarray,
                z0: float, f_hi: float = 2e9) -> tuple[float, float, float]:
    """``(L, L from S11, L from S21)`` in nH (see the module docstring)."""
    m = f <= f_hi
    w = 2 * math.pi * f[m]
    from_s11 = 2.0 * z0 * np.polyfit(w, (s11[m] / line21[m]).imag, 1)[0] * 1e9
    from_s21 = -2.0 * z0 * np.polyfit(w, (s21[m] / line21[m]).imag, 1)[0] * 1e9
    return (from_s11 + from_s21) / 2.0, float(from_s11), float(from_s21)


def added_delay_ps(f: np.ndarray, s21: np.ndarray, line21: np.ndarray,
                   f_lo: float = 0.5e9, f_hi: float = 5e9) -> float:
    m = (f >= f_lo) & (f <= f_hi)
    dphi = np.unwrap(np.angle(s21[m])) - np.unwrap(np.angle(line21[m]))
    return float(-np.polyfit(f[m], dphi, 1)[0] / (2 * math.pi) * 1e12)


def db(x: complex) -> float:
    return float(20 * np.log10(abs(x)))


def compare(name: str, level: str = "fine") -> dict | None:
    """FYSA and openEMS figures for one stored structure (the finest mesh
    stored, from *level* down)."""
    stored = line = None
    for lv in (level, "medium", "coarse"):
        stored, line = load(name, lv), load("line", lv)
        if stored is not None and line is not None:
            level = lv
            break
    if stored is None or line is None:
        return None
    f, o11, o21, z_oe = stored
    board = board_of(name)
    y11, y21, z_fy = fysa_sparams(board, f)
    _l11, l21, _z = fysa_sparams(gap_board(None), f)
    out: dict = {"name": name, "level": level, "rows": []}
    for fg in F_GHZ:
        i = int(np.argmin(np.abs(f - fg * 1e9)))
        out["rows"].append({"f_ghz": fg, "openems_s21_db": db(o21[i]), "fysa_s21_db": db(y21[i]),
                            "openems_s11_db": db(o11[i]), "fysa_s11_db": db(y11[i])})
    out["openems_l_nh"] = series_l_nh(f, o11, o21, line[2], z_oe)
    out["fysa_l_nh"] = series_l_nh(f, y11, y21, l21, z_fy)
    out["openems_delay_ps"] = added_delay_ps(f, o21, line[2])
    out["fysa_delay_ps"] = added_delay_ps(f, y21, l21)
    from fysa.sim.netgraph import build_graph
    g = build_graph(board, ["SIG"], gaps=True)
    model = g.gaps[0].model if g.gaps else None
    out["model"] = model
    # Where the lumped inductance is meant to hold: a third of the slot's
    # half-wave frequency.
    f3 = model.f_half_hz / 3.0 if model is not None else 0.0
    if f3 > 0:
        i = int(np.argmin(np.abs(f - f3)))
        out["third"] = {"f_ghz": float(f[i]) / 1e9, "openems_s21_db": db(o21[i]),
                        "fysa_s21_db": db(y21[i])}
    out["geometry"] = g.gaps[0].geometry if g.gaps else None
    out["z_fysa"] = z_fy
    return out


def mesh_spread(name: str) -> dict[str, list[float]]:
    """The openEMS figures of *name* at each stored mesh."""
    out: dict[str, list[float]] = {"l_nh": [], "delay_ps": [], "s21_5": [], "s21_10": []}
    for lv in MESHES:
        st, line = load(name, lv), load("line", lv)
        if st is None or line is None:
            continue
        f, o11, o21, z = st
        out["l_nh"].append(series_l_nh(f, o11, o21, line[2], z)[0])
        out["delay_ps"].append(added_delay_ps(f, o21, line[2]))
        out["s21_5"].append(db(o21[int(np.argmin(np.abs(f - 5e9)))]))
        out["s21_10"].append(db(o21[int(np.argmin(np.abs(f - 10e9)))]))
    return out


def openems_notes(name: str, r: dict) -> list[str]:
    """What the stored 3D result itself says about the opening: the power
    that reaches neither port, the series impedance at 1 GHz (from S21 and
    from S11, each over the plain line's S21: ``S21 = 2 / (2 + z)``,
    ``S11 = z / (2 + z)``), the capacitance the trace loses (half the
    difference of the two inductance readings, over Z0 squared) and where
    S21 is lowest."""
    f, o11, o21, z0 = load(name, r["level"])
    _f, _l11, l21, _z = load("line", r["level"])
    out = []
    lost = 1.0 - np.abs(o11) ** 2 - np.abs(o21) ** 2
    out.append("openEMS, power reaching neither port: " + ", ".join(
        f"{100 * lost[int(np.argmin(np.abs(f - g * 1e9)))]:.0f} % at {g:g} GHz"
        for g in (1.0, 5.0, 10.0)) + ".")
    i = int(np.argmin(np.abs(f - 1e9)))
    zt = 2.0 * (l21[i] / o21[i] - 1.0) * z0
    rr = o11[i] / l21[i]
    zr = 2.0 * rr / (1.0 - rr) * z0
    out.append(f"openEMS, series impedance at 1 GHz: {zt.real:.1f} + j{zt.imag:.1f} ohm from "
               f"S21, {zr.real:.1f} + j{zr.imag:.1f} ohm from S11.")
    lo = r["openems_l_nh"]
    out.append(f"openEMS, capacitance lost over the opening: "
               f"{(lo[1] - lo[2]) * 1e-9 / (2 * z0 * z0) * 1e12:.3f} pF.")
    m = f <= 20e9
    k = int(np.argmin(np.abs(o21[m])))
    out.append(f"openEMS, S21 is lowest ({db(o21[m][k]):.2f} dB) at {f[m][k] / 1e9:.1f} GHz.")
    out.append(f"FYSA: trace {r['z_fysa']:.1f} ohm.")
    return out


def variants() -> list[str]:
    """FYSA's own figures for cases with no 3D result to hold them to."""
    from fysa.sim.netgraph import build_graph

    def model(**kw):
        return build_graph(gap_board(**kw), ["SIG"], gaps=True).gaps[0].model
    one_ghz = np.array([1e9])
    cap = model(slot_mm=(0.2, 0.0), split_nets=True, backing=False, caps=(("100n", 3.0),))
    z_cap = complex(cap.impedance(one_ghz)[0])
    bare = model(slot_mm=(1.0, 0.0), backing=False)
    z_bare = complex(bare.impedance(one_ghz)[0])
    both = model(slot_mm=(0.2, 0.0), split_nets=True, caps=(("100n", 3.0),))
    z_both = complex(both.impedance(one_ghz)[0])
    return [
        "## FYSA only (no 3D result)",
        "",
        f"- 1 mm x 8 mm slot, no plane beyond: {model(slot_mm=(1.0, 8.0), backing=False).l_h * 1e9:.2f} nH",
        f"- 1 mm x 8 mm slot crossed 2 mm off its middle: "
        f"{model(slot_mm=(1.0, 8.0), offset_mm=2.0).l_h * 1e9:.2f} nH",
        f"- 0.2 mm split between two nets, no plane beyond, 100 nF 3 mm along it: "
        f"{z_cap.real:.2f} + j{z_cap.imag:.1f} ohm at 1 GHz "
        f"({z_cap.imag / (2 * math.pi) :.2f} nH, of which 0.60 nH is the capacitor's ESL)",
        f"- the same with the plane 1 mm beyond: {z_both.real:.2f} + j{z_both.imag:.1f} ohm "
        "at 1 GHz",
        f"- 1 mm split with nothing beyond and no capacitor: {z_bare.real:.0f} + "
        f"j{z_bare.imag:.0f} ohm at 1 GHz",
        ""]


PAIRS = ROOT / "tests" / "data" / "crosscheck" / "pair_gaps"
#: name: slot (width, length; 0: a split), its offset from the pair's middle.
PAIR_CASES = {"pair_slot": ((1.0, 8.0), 0.0), "pair_slot_off": ((1.0, 8.0), 2.0),
              "pair_split": ((1.0, 0.0), 0.0)}
PAIR_W, PAIR_PITCH = 0.2, 1.2


def pair_board(slot_mm: tuple[float, float] | None, offset_mm: float = 0.0,
               pitch_mm: float = PAIR_PITCH, ends: tuple[int, int] = (1, 1)):
    """Two traces, P and N, side by side over the L2 plane with a slot (length
    0: a split; None: solid) in it, and a solid L3."""
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    for k, (net, y) in enumerate((("P", pitch_mm / 2), ("N", -pitch_mm / 2))):
        x = 6.0 * ends[k]                       # -1: drawn the other way round
        d.part(f"J{k + 1}", "PORT", {"1": net}, at=(-6.0, y))
        d.part(f"J{k + 3}", "PORT", {"1": net}, at=(6.0, y))
        d.track(net, (-x, y), (x, y), width=PAIR_W, layer=L1)
    gnd = d.net("GND")

    def region(lid, x0, x1, holes=()):
        box = (Pt2D(x0, -9.0), Pt2D(x1, -9.0), Pt2D(x1, 9.0), Pt2D(x0, 9.0))
        d.regions.append(RawRegion(outline=box, holes=holes, layer_id=lid, net_index=gnd,
                                   kind=0, is_polygon_outline=False, is_keepout=False,
                                   is_board_cutout=False))
    if slot_mm is None:
        region(L2, -12.0, 12.0)
    elif slot_mm[1] <= 0:
        region(L2, -12.0, -slot_mm[0] / 2)
        region(L2, slot_mm[0] / 2, 12.0)
    else:
        a, b = slot_mm[0] / 2, slot_mm[1] / 2
        region(L2, -12.0, 12.0, ((Pt2D(-a, offset_mm - b), Pt2D(a, offset_mm - b),
                                  Pt2D(a, offset_mm + b), Pt2D(-a, offset_mm + b)),))
    region(L3, -12.0, 12.0)
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def solve_pairs() -> None:
    """Solve the pairs at the crossing; ports P right, P left, N right, N left."""
    from concurrent.futures import ThreadPoolExecutor

    from fysa.solver3d.extract import _build, _Exit
    from fysa.solver3d.install import find_solver
    from fysa.solver3d.mesh import MeshSettings
    from fysa.solver3d.solve import solve
    exe = find_solver()
    if exe is None:
        raise SystemExit("openEMS was not found: set FYSA_OPENEMS.")

    def one(name: str) -> None:
        slot, off = PAIR_CASES[name]
        ex = [_Exit(n, i, L1, 0.0, y, a, PAIR_W)
              for i, (n, y) in enumerate((("P", PAIR_PITCH / 2), ("N", -PAIR_PITCH / 2)))
              for a in (0.0, math.pi)]
        m = _build(pair_board(slot, off), name, [], ex, {"P", "N"}, f_max_hz=20e9, losses=False,
                   centre=(0.0, 0.0), edges_near=slot[0] + 1.5, reach_mm=slot[0] / 2 + 1.5,
                   side_mm=slot[1] / 2 + off + 1.5 if slot[1] else 0.0)
        r = solve(m, exe, mesh=MeshSettings(cells=6.0), cpus=4)
        order = sorted(range(4), key=lambda i: (r.port_nets[i] != "P", abs(r.port_angles[i]) > 1))
        k = np.flatnonzero(r.freqs_hz <= 20e9)
        k = k[::max(len(k) // 80, 1)]
        write_touchstone(
            PAIRS / f"{name}.s4p",
            Network(r.freqs_hz[k], r.s[k][:, order][:, :, order], np.full(4, r.z_ref),
                    ports=["P right", "P left", "N right", "N left"]),
            comments=[f"{name}: FYSA's 3D solve (openEMS) at Fine, lossless, at the crossing"])
    PAIRS.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(one, PAIR_CASES))


def pair_fysa(name: str, f: np.ndarray) -> np.ndarray:
    """FYSA's S-parameters at the crossing, ports as :func:`solve_pairs`."""
    from fysa.return_path import add_crossings
    from fysa.sim.circuit import Circuit
    from fysa.sim.netgraph import build_graph
    board = pair_board(*PAIR_CASES[name])
    g = build_graph(board, ["P", "N"], gaps=True)
    c = Circuit()
    add_crossings(c, g.gaps, lambda lid, w: trace_impedance(
        board.stackup, lid, round(w, 4)).c_pf_per_mm * 1e-9)
    nodes = [n for net in "PN" for p in g.gaps if p.net == net for n in (p.b, p.a)]
    for n in nodes:
        c.add_r(n, "0", 50.0)
    return c.port_impedance(f, [(n, "0") for n in nodes]) / 25.0 - np.eye(4)


def pair_figures(name: str) -> tuple[list[dict], float]:
    """Rows of dB, each (3D, FYSA), and the RMS difference of all of S."""
    net = read_touchstone(PAIRS / f"{name}.s4p")
    mine = pair_fysa(name, net.freqs_hz)
    even, odd = np.array([1, 1]) / math.sqrt(2), np.array([1, -1]) / math.sqrt(2)

    def read(s: np.ndarray) -> dict:
        thru, back = s[np.ix_([0, 2], [1, 3])], s[np.ix_([1, 3], [1, 3])]
        return {"differential S21": odd @ thru @ odd, "differential S11": odd @ back @ odd,
                "common S21": even @ thru @ even, "crosstalk": thru[0, 1]}
    rows = []
    for fg in F_GHZ:
        i = int(np.argmin(np.abs(net.freqs_hz - fg * 1e9)))
        a, b = read(net.s[i]), read(mine[i])
        rows.append({"f_ghz": fg, **{k: (db(a[k]), db(b[k])) for k in a}})
    return rows, float(np.sqrt(np.mean(np.abs(net.s - mine) ** 2)))


def pair_report() -> list[str]:
    out = []
    for name, (slot, off) in PAIR_CASES.items():
        rows, rms = pair_figures(name)
        what = f"{slot[0]:g} mm split" if slot[1] <= 0 else (
            f"{slot[0]:g} mm x {slot[1]:g} mm slot" + (f", {off:g} mm off its middle" if off else ""))
        keys = [k for k in rows[0] if k != "f_ghz"]
        out += [f"## Pair, {PAIR_PITCH:g} mm between centres, over a {what} (3D / FYSA, dB)", "",
                "| f (GHz) | " + " | ".join(keys) + " |", "|---" * (len(keys) + 1) + "|"]
        out += [f"| {r['f_ghz']:.0f} | " + " | ".join(f"{r[k][0]:.2f} / {r[k][1]:.2f}" for k in keys)
                + " |" for r in rows]
        out += ["", f"RMS difference of all S-parameters to 20 GHz: {rms:.3f}.", ""]
    return out


def report() -> str:
    lines: list[str] = []
    for name in CASES:
        r = compare(name)
        if r is None:
            lines.append(f"{name}: no stored openEMS result")
            continue
        s = geo.STRUCTURES[name]
        lines.append(f"## {name}: {s.title} (openEMS {r['level']} mesh)")
        lines.append("")
        lines.append(f"FYSA's model: {r['model'].describe(r['z_fysa'])}")
        lines.append("")
        lines.append("| f (GHz) | S21 openEMS (dB) | S21 FYSA (dB) | difference (dB) | "
                     "S11 openEMS (dB) | S11 FYSA (dB) |")
        lines.append("|---|---|---|---|---|---|")
        for row in r["rows"]:
            lines.append(f"| {row['f_ghz']:.0f} | {row['openems_s21_db']:.2f} | "
                         f"{row['fysa_s21_db']:.2f} | "
                         f"{row['fysa_s21_db'] - row['openems_s21_db']:+.2f} | "
                         f"{row['openems_s11_db']:.1f} | {row['fysa_s11_db']:.1f} |")
        lines.append("")
        if "third" in r:
            t = r["third"]
            lines.append(f"At a third of the slot's half-wave frequency ({t['f_ghz']:.1f} GHz): "
                         f"S21 openEMS {t['openems_s21_db']:.2f} dB, FYSA "
                         f"{t['fysa_s21_db']:.2f} dB.")
            lines.append("")
        lo, fy = r["openems_l_nh"], r["fysa_l_nh"]
        lines.append("| | Series L (nH) | from S11 | from S21 | Added delay (ps) |")
        lines.append("|---|---|---|---|---|")
        lines.append(f"| openEMS | {lo[0]:.2f} | {lo[1]:.2f} | {lo[2]:.2f} | "
                     f"{r['openems_delay_ps']:.2f} |")
        lines.append(f"| FYSA | {fy[0]:.2f} | {fy[1]:.2f} | {fy[2]:.2f} | "
                     f"{r['fysa_delay_ps']:.2f} |")
        lines += [""] + openems_notes(name, r)
        sp = mesh_spread(name)
        if len(sp["l_nh"]) > 1:
            lines.append("")
            lines.append("openEMS across its meshes: series L "
                         + ", ".join(f"{x:.2f}" for x in sp["l_nh"]) + " nH; delay "
                         + ", ".join(f"{x:.2f}" for x in sp["delay_ps"]) + " ps; S21 at 5 GHz "
                         + ", ".join(f"{x:.2f}" for x in sp["s21_5"]) + " dB; at 10 GHz "
                         + ", ".join(f"{x:.2f}" for x in sp["s21_10"]) + " dB.")
        lines.append("")
    lines += pair_report()
    lines += variants()
    return "\n".join(lines)


if __name__ == "__main__":
    if "--solve" in sys.argv:
        solve_pairs()
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    print(report())
