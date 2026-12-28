"""Compare FYSA's via and line models with the stored openEMS (3D FDTD) results.

    uv run python scripts/crosscheck_3d.py            # tables of docs/validation-crosscheck.md
    uv run python scripts/crosscheck_3d.py --runs     # the run table of docs/3d-solver-trial.md

It builds the structures of ``scripts/crosscheck_3d_structures.py`` as FYSA
boards (the same way the tests build synthetic boards), exports their
S-parameters with FYSA's own models (``fysa.sim.channel.export_sparams``,
losses off), and sets them beside the Touchstone files openEMS wrote into
``tests/data/crosscheck/openems`` (``scripts/crosscheck_3d_openems.py``,
which needs openEMS; this script does not).

Both sets are normalised to the feed line's own impedance (each tool's own
value of it), with the reference planes ``REF_MM`` either side of the
discontinuity, so a perfect line reads S11 = 0 in both and what is left is
the discontinuity.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import crosscheck_3d_structures as geo  # noqa: E402

from fysa.importers.altium.extract import (  # noqa: E402
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    Pt2D,
    RawRegion,
    RawStackPly,
    RawStackupLayer,
)
from fysa.sim.channel import export_sparams  # noqa: E402
from fysa.sim.netgraph import ViaOptions, build_graph  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.sim.touchstone import read_touchstone  # noqa: E402
from fysa.solver2d.board_xsec import trace_impedance  # noqa: E402

OUT = ROOT / "tests" / "data" / "crosscheck" / "openems"
C0 = 299792458.0
L1, L2, L3, L4 = 1, 2, 3, 32


def _stackup() -> tuple[tuple[RawStackupLayer, ...], tuple[RawStackPly, ...]]:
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


def _ring(x: float, y: float, r: float, n: int = 64) -> tuple[Pt2D, ...]:
    return tuple(Pt2D(x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n))
                 for k in range(n))


def fysa_board(s: geo.Structure):
    """Structure *s* as a FYSA board: traces from the reference planes to
    the discontinuity, the via, the ground vias and the two planes with
    their antipads or the slot; a split leaves two halves of L2."""
    from fysa.viewer.copper import build_copper
    from tests.design_builder import DesignBuilder
    rows, plies = _stackup()
    d = DesignBuilder(stackup=rows, plies=plies)
    ref, w = geo.REF_MM, geo.TRACE_W_MM
    far_layer = L4 if s.kind == "via_through" else L1
    d.part("J1", "PORT", {"1": "SIG"}, at=(-ref, 0.0))
    d.part("J2", "PORT", {"1": "SIG"}, at=(ref, 0.0))
    d.pads[-1] = replace(d.pads[-1], layer_id=far_layer)
    d.track("SIG", (-ref, 0.0), (0.0, 0.0), width=w, layer=L1)
    d.track("SIG", (0.0, 0.0), (ref, 0.0), width=w, layer=far_layer)
    via = s.kind in ("via_through", "via_stub")
    if via:
        d.via("SIG", 0.0, 0.0, start=L1, end=L4, diameter=geo.PAD_MM, hole=geo.DRILL_MM)
        if not s.end_pad:
            d.vias[-1] = replace(d.vias[-1], unconnected_layer_ids=(L4,))
        if s.ground_vias:
            for y in (-geo.GROUND_VIA_Y_MM, geo.GROUND_VIA_Y_MM):
                d.via("GND", 0.0, y, start=L1, end=L4, diameter=geo.PAD_MM, hole=geo.DRILL_MM)
    hw, hl = s.half_width_mm, geo.HALF_LENGTH_MM
    box = (Pt2D(-hl, -hw), Pt2D(hl, -hw), Pt2D(hl, hw), Pt2D(-hl, hw))
    gnd = d.net("GND")
    for lid in (L2, L3):
        holes: tuple[tuple[Pt2D, ...], ...] = ()
        if via:
            holes = (_ring(0.0, 0.0, geo.ANTIPAD_MM / 2),)
        elif s.slot_mm and lid == L2 and s.slot_mm[1] <= 0:
            for x0, x1 in ((-hl, -s.slot_mm[0] / 2), (s.slot_mm[0] / 2, hl)):
                half = (Pt2D(x0, -hw), Pt2D(x1, -hw), Pt2D(x1, hw), Pt2D(x0, hw))
                d.regions.append(RawRegion(
                    outline=half, holes=(), layer_id=lid, net_index=gnd, kind=0,
                    is_polygon_outline=False, is_keepout=False, is_board_cutout=False))
            continue
        elif s.slot_mm and lid == L2:
            sw, sl = s.slot_mm[0] / 2, s.slot_mm[1] / 2
            holes = ((Pt2D(-sw, -sl), Pt2D(sw, -sl), Pt2D(sw, sl), Pt2D(-sw, sl)),)
        d.regions.append(RawRegion(outline=box, holes=holes, layer_id=lid, net_index=gnd, kind=0,
                                   is_polygon_outline=False, is_keepout=False,
                                   is_board_cutout=False))
    board = d.board()
    board.attach_copper(build_copper(board).shapes)
    return board


def fysa_line():
    """FYSA's field-solved L1 trace of the structures (TraceImpedance)."""
    board = fysa_board(geo.STRUCTURES["line"])
    return trace_impedance(board.stackup, L1, geo.TRACE_W_MM)


def fysa_sparams(s: geo.Structure, f: np.ndarray):
    """``(S11, S21, via record or None)`` of structure *s* from FYSA's
    models, losses off, normalised to FYSA's own impedance of the trace.

    Three settings are off so that this stays the comparison the document
    describes. *Model surface pads*: J1 and J2 only mark the reference
    planes, and the openEMS structures have no pad there. *Microstrip dispersion*: the figures
    are what the via or opening adds to the trace, normalised to the trace's
    low-frequency impedance. *Unused via pads are present*: the 3D vias have
    pads on the outer layers only."""
    board = fysa_board(s)
    z_line = trace_impedance(board.stackup, L1, geo.TRACE_W_MM).z0
    net = export_sparams(board, ["SIG"], [("J1", "1"), ("J2", "1")], None, freqs=f,
                         z_ref=z_line, settings=SimSettings(losses=False, pads=False, dispersion=False,
                                              via_unused_pads=False))
    vias = build_graph(board, ["SIG"], via_options=ViaOptions(unused_pads=False)).vias
    return net.s[:, 0, 0], net.s[:, 1, 0], (vias[0] if vias else None)


def load_openems(name: str, level: str):
    """``(f, S11, S21, run record)`` of a stored openEMS result, or None."""
    p = OUT / f"{name}_{level}.s2p"
    if not p.exists():
        return None
    net = read_touchstone(p)
    info = json.loads((OUT / f"{name}_{level}.json").read_text())
    return net.freqs_hz, net.s[:, 0, 0], net.s[:, 1, 0], info


def unwrap_deg(s: np.ndarray) -> np.ndarray:
    return np.degrees(np.unwrap(np.angle(s)))


def excess_delay_ps(f: np.ndarray, s21: np.ndarray, s21_line: np.ndarray,
                    f_lo: float = 0.5e9, f_hi: float = 5e9) -> float:
    """Delay the structure adds over the plain line of the same length: the
    slope of the phase difference of the two S21 between *f_lo* and *f_hi*."""
    m = (f >= f_lo) & (f <= f_hi)
    dphi = np.unwrap(np.angle(s21[m])) - np.unwrap(np.angle(s21_line[m]))
    slope = np.polyfit(f[m], dphi, 1)[0]
    return float(-slope / (2 * math.pi) * 1e12)


def shunt_c_ff(f: np.ndarray, s11: np.ndarray, z_line: float, f_hi: float = 3e9) -> float:
    """The shunt capacitance that gives this reflection at low frequency:
    a small shunt C on a matched line reads S11 = -j w C Z0 / 2 (Pozar,
    Microwave Engineering, table 4.1, shunt admittance), so C is the slope of
    -Im(S11) against w, times 2 / Z0. Negative means the discontinuity is
    inductive (a series L reads S11 = +j w L / (2 Z0))."""
    m = f <= f_hi
    slope = np.polyfit(2 * math.pi * f[m], -s11[m].imag, 1)[0]
    return float(2.0 * slope / z_line * 1e15)


def series_l_nh(f: np.ndarray, s11: np.ndarray, z_line: float, f_hi: float = 3e9) -> float:
    """The series inductance that gives this reflection at low frequency: a
    small series L on a matched line reads S11 = +j w L / (2 Z0) (Pozar,
    Microwave Engineering, table 4.1, series impedance)."""
    m = f <= f_hi
    slope = np.polyfit(2 * math.pi * f[m], s11[m].imag, 1)[0]
    return float(2.0 * slope * z_line * 1e9)


def effective_impedance(delay_ps: float, series_l_nh: float, z_line: float) -> float:
    """The impedance of the uniform line section that has this delay and
    this net low-frequency reactance when put in a line of *z_line*.

    A short section of impedance Z and delay T has series inductance Z T
    and shunt capacitance T / Z. In a line of impedance Z0 the capacitance
    cancels Z0^2 T / Z of that inductance, so the net series inductance is
    L = T (Z - Z0^2 / Z), and Z is the positive root of
    Z^2 - (L / T) Z - Z0^2 = 0. (Lumped view of a short line section; our
    own algebra, used only to put one number on the via.)"""
    x = series_l_nh * 1e-9 / (delay_ps * 1e-12)
    return 0.5 * (x + math.sqrt(x * x + 4.0 * z_line * z_line))


def null_frequency(f: np.ndarray, s21: np.ndarray) -> tuple[float, float]:
    """``(frequency Hz, |S21| dB)`` of the deepest point of S21, refined
    with a parabola through its neighbours."""
    db = 20 * np.log10(np.abs(s21))
    i = int(np.argmin(db))
    if 0 < i < len(f) - 1:
        a, b, c = db[i - 1], db[i], db[i + 1]
        den = a - 2 * b + c
        off = 0.5 * (a - c) / den if den else 0.0
        return float(f[i] + off * (f[i + 1] - f[i])), float(b - 0.25 * (a - c) * off)
    return float(f[i]), float(db[i])


def compare(name: str, level: str = "fine") -> dict | None:
    """FYSA against the stored openEMS run of *name* at the comparison
    frequencies, and the derived via figures."""
    ref = load_openems(name, level)
    if ref is None:
        return None
    f, o11, o21, info = ref
    y11, y21, via = fysa_sparams(geo.STRUCTURES[name], f)
    line = load_openems("line", level)
    _yl11, yl21, _ = fysa_sparams(geo.STRUCTURES["line"], f)
    rows = []
    # Phase of S21 over each tool's own plain line of the same trace length:
    # what the discontinuity adds, with the line's own delay taken out.
    o_ex = unwrap_deg(o21) - unwrap_deg(line[2]) if line is not None else None
    y_ex = unwrap_deg(y21) - unwrap_deg(yl21)
    for fq in (1e9, 5e9, 10e9, 15e9, 20e9):
        i = int(np.argmin(np.abs(f - fq)))
        rows.append({
            "f_ghz": f[i] / 1e9,
            "openems_s11_db": 20 * math.log10(abs(o11[i])),
            "fysa_s11_db": 20 * math.log10(max(abs(y11[i]), 1e-9)),
            "openems_s21_db": 20 * math.log10(abs(o21[i])),
            "fysa_s21_db": 20 * math.log10(abs(y21[i])),
            "openems_excess_deg": float(o_ex[i]) if o_ex is not None else float("nan"),
            "fysa_excess_deg": float(y_ex[i]),
            "openems_power_lost": float(1.0 - abs(o11[i]) ** 2 - abs(o21[i]) ** 2)})
    out: dict = {"name": name, "level": level, "info": info, "rows": rows, "via": via}
    z_fysa = fysa_line().z0
    z_oe = float(np.interp(2e9, info["f_hz"], info["line_z_ohm"]))
    # The reflection moved to the discontinuity itself: each tool's S11
    # divided by its own plain line's S21 (the same 2 x REF_MM of trace).
    out["fysa_shunt_c_ff"] = shunt_c_ff(f, y11 / yl21, z_fysa)
    out["fysa_series_l_nh"] = series_l_nh(f, y11 / yl21, z_fysa)
    if line is not None:
        out["openems_shunt_c_ff"] = shunt_c_ff(f, o11 / line[2], z_oe)
        out["openems_series_l_nh"] = series_l_nh(f, o11 / line[2], z_oe)
    if line is not None:
        out["openems_excess_delay_ps"] = excess_delay_ps(f, o21, line[2])
        out["fysa_excess_delay_ps"] = excess_delay_ps(f, y21, yl21)
    for tool, z in (("openems", z_oe), ("fysa", z_fysa)):
        if geo.STRUCTURES[name].kind == "via_through" and f"{tool}_series_l_nh" in out:
            out[f"{tool}_z_eff"] = effective_impedance(
                out[f"{tool}_excess_delay_ps"], out[f"{tool}_series_l_nh"], z)
    out["openems_null"] = null_frequency(f, o21)
    out["fysa_null"] = null_frequency(f, y21)
    m = f <= geo.F_COMPARE_MAX_HZ
    out["max_s21_db_diff_to_20ghz"] = float(np.max(np.abs(
        20 * np.log10(np.abs(y21[m])) - 20 * np.log10(np.abs(o21[m])))))
    out["max_s21_vector_diff_to_20ghz"] = float(np.max(np.abs(y21[m] - o21[m])))
    return out


def line_check() -> list[dict]:
    """openEMS's own line (impedance and effective Dk at its port) against
    FYSA's 2D solve of the same trace, per mesh level."""
    ti = fysa_line()
    rows = []
    for level in geo.MESH_LEVELS_MM:
        ref = load_openems("line", level)
        if ref is None:
            continue
        f, s11, s21, info = ref
        fh = np.array(info["f_hz"])
        i2, i20 = int(np.argmin(np.abs(fh - 2.4e9))), int(np.argmin(np.abs(fh - 20.8e9)))
        delay = -np.polyfit(f[f <= 5e9], np.unwrap(np.angle(s21[f <= 5e9])), 1)[0] / (2 * math.pi)
        rows.append({
            "level": level, "cell_um": info["cell_mm"] * 1e3, "cells": info["cells"],
            "wall_s": info["wall_s"], "cpu_s": info["cpu_s"],
            "z_2ghz": info["line_z_ohm"][i2], "z_20ghz": info["line_z_ohm"][i20],
            "eps_2ghz": info["line_eps_eff"][i2], "eps_20ghz": info["line_eps_eff"][i20],
            "delay_ps_per_mm": delay * 1e12 / (2 * geo.REF_MM),
            "max_s11_db": float(20 * np.log10(np.max(np.abs(s11[f <= geo.F_COMPARE_MAX_HZ])))),
            "fysa_z": ti.z0, "fysa_eps": ti.eps_eff, "fysa_delay_ps_per_mm": ti.delay_ps_per_mm})
    return rows


def line_closed_form() -> tuple[float, float]:
    """``(Z0, effective Dk)`` of the trace as a zero-thickness strip by
    Hammerstad and Jensen's formulas (fysa.solver2d.closed_form)."""
    from fysa.solver2d import closed_form as cf
    return (cf.microstrip_z0(geo.TRACE_W_MM, geo.PREPREG_MM, geo.DK),
            cf.microstrip_eps_eff(geo.TRACE_W_MM, geo.PREPREG_MM, geo.DK))


def _num(x: float, fmt: str) -> str:
    """*x* formatted, without a minus sign on a rounded zero."""
    text = format(x, fmt)
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def report() -> str:
    out: list[str] = []
    rows = line_check()
    if rows:
        ti = fysa_line()
        zc, ec = line_closed_form()
        out += ["### openEMS's plain line against FYSA's 2D solve", "",
                f"FYSA 2D ({geo.FYSA_COPPER_MM * 1e3:g} um copper): Z0 {ti.z0:.2f} ohm, effective "
                f"Dk {ti.eps_eff:.3f}, {ti.delay_ps_per_mm:.3f} ps/mm. Hammerstad-Jensen, "
                f"zero thickness: Z0 {zc:.2f} ohm, effective Dk {ec:.3f}, "
                f"{math.sqrt(ec) / C0 * 1e9:.3f} ps/mm.", "",
                "| Mesh | Cell (um) | Cells | Wall (s) | Z0 2.4 GHz | Z0 20.8 GHz | eff. Dk 2.4 GHz "
                "| eff. Dk 20.8 GHz | Delay (ps/mm, to 5 GHz) | Z0 vs FYSA | Delay vs FYSA "
                "| worst S11 to 20 GHz (dB) |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            out.append(
                f"| {r['level']} | {r['cell_um']:.0f} | {r['cells']} | {r['wall_s']:.0f} | "
                f"{r['z_2ghz']:.2f} | {r['z_20ghz']:.2f} | {r['eps_2ghz']:.3f} | "
                f"{r['eps_20ghz']:.3f} | {r['delay_ps_per_mm']:.3f} | "
                f"{100 * (r['z_2ghz'] / r['fysa_z'] - 1):+.1f} % | "
                f"{100 * (r['delay_ps_per_mm'] / r['fysa_delay_ps_per_mm'] - 1):+.1f} % | "
                f"{r['max_s11_db']:.0f} |")
        out.append("")
    for name in geo.STRUCTURES:
        if name == "line":
            continue
        levels = [lv for lv in geo.MESH_LEVELS_MM if load_openems(name, lv) is not None]
        if not levels:
            continue
        s = geo.STRUCTURES[name]
        out += [f"### {name}: {s.title}", ""]
        best = compare(name, levels[-1])
        assert best is not None
        if best["via"]:
            v = best["via"]
            out += [f"FYSA's via: antipad {v['antipad_mm']:.2f} mm ({v['antipad_source']}), "
                    f"barrel Z0 {v['z0']:.1f} ohm, Dk {v['dk']:.2f}, stub {v['stub_mm']:.2f} mm.",
                    ""]
        out += [f"openEMS mesh level: {levels[-1]}.", "",
                "| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) "
                "| S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) "
                "| power not reaching either port, openEMS |",
                "|---|---|---|---|---|---|---|---|"]
        for r in best["rows"]:
            out.append(
                f"| {r['f_ghz']:.1f} | {r['openems_s11_db']:.1f} | "
                f"{'none' if r['fysa_s11_db'] < -150 else format(r['fysa_s11_db'], '.1f')} | "
                f"{r['openems_s21_db']:.2f} | {_num(r['fysa_s21_db'], '.2f')} | "
                f"{r['openems_excess_deg']:.1f} | {_num(r['fysa_excess_deg'], '.1f')} | "
                f"{100 * r['openems_power_lost']:.1f} % |")
        # The derived figures that mean something for this kind of structure.
        cols: list[tuple[str, str, str]] = [("Added delay (ps)", "excess_delay_ps", ".2f")]
        if s.kind == "via_through":
            cols += [("Net series L at low f (nH)", "series_l_nh", ".2f"),
                     ("Effective Z (ohm)", "z_eff", ".1f")]
        elif s.kind == "via_stub":
            cols += [("Shunt C at low f (fF)", "shunt_c_ff", ".0f"),
                     ("S21 null (GHz)", "null_ghz", ".1f")]
        else:
            cols += [("Series L at low f (nH)", "series_l_nh", ".2f")]
        out += ["", "| | Cells | " + " | ".join(c[0] for c in cols)
                + " | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |",
                "|---|---|" + "---|" * (len(cols) + 2)]

        def cells(c: dict, tool: str, cols=cols) -> str:
            vals = {**c, f"{tool}_null_ghz": c[f"{tool}_null"][0] / 1e9}
            return " | ".join(_num(vals.get(f"{tool}_{key}", float("nan")), fmt)
                              for _label, key, fmt in cols)

        for lv in levels:
            c = compare(name, lv)
            assert c is not None
            out.append(f"| openEMS {lv} | {c['info']['cells']} | {cells(c, 'openems')} | "
                       f"{_num(c['rows'][2]['openems_s21_db'], '.2f')} | "
                       f"{_num(c['rows'][4]['openems_s21_db'], '.2f')} |")
        out.append(f"| FYSA | - | {cells(best, 'fysa')} | "
                   f"{_num(best['rows'][2]['fysa_s21_db'], '.2f')} | "
                   f"{_num(best['rows'][4]['fysa_s21_db'], '.2f')} |")
        out.append("")
    return "\n".join(out)


def runs_table() -> str:
    """Every stored openEMS run: mesh, steps and time (docs/3d-solver-trial.md)."""
    out = ["| Structure | Mesh | Cell (um) | Mesh lines x, y, z | Cells | Time step (fs) "
           "| Steps | Simulated (ns) | Speed (Mcells/s) | Wall (s) | CPU (s) |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name in geo.STRUCTURES:
        for level in geo.MESH_LEVELS_MM:
            ref = load_openems(name, level)
            if ref is None:
                continue
            i = ref[3]
            out.append(
                f"| {name} | {level} | {i['cell_mm'] * 1e3:.0f} | "
                f"{' x '.join(str(n) for n in i['mesh_lines'])} | {i['cells']} | "
                f"{i.get('timestep_fs', float('nan')):.1f} | {i.get('timesteps', '-')} | "
                f"{i['simulated_time_ns']:.2f} | {i.get('speed_mcells_per_s', float('nan')):.0f} | "
                f"{i['wall_s']:.0f} | {i['cpu_s']:.0f} |")
    return "\n".join(out)


if __name__ == "__main__":
    print(runs_table() if "--runs" in sys.argv[1:] else report())
