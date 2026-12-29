"""Compare What-if mode's waveforms with ngspice on the same circuits.

    uv run python scripts/crosscheck_ngspice.py --lib "C:/Program Files/KiCad/10.0/bin/ngspice.dll"
    uv run python scripts/crosscheck_ngspice.py --lib ... --out DIR    # and one CSV per case
    uv run python scripts/crosscheck_ngspice.py --lib ... --only multidrop,multidrop_200ps_1g,multidrop_50ps_4g
    uv run python scripts/crosscheck_ngspice.py --lib ... --step-divisor 3    # is ngspice's step small enough?

ngspice (https://ngspice.sourceforge.io, a separate open-source circuit
simulator) is not part of FYSA. This script loads the shared library that
KiCad installs. ngspice solves in the time domain; the Live engine solves in
the frequency domain, so the two share neither method nor code.

Each case states its circuit twice: as a What-if topology and as a netlist
written by hand from the same component values. FYSA's 10-90 % edge is a
linear ramp 1 / 0.8 times as long, starting at the bit boundary. Live gives
the periodic steady state, so ngspice runs the pattern twice and the second
period is compared. Accurate runs the pattern once from the DC state.
"""
from __future__ import annotations

import argparse
import copy
import ctypes as C
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fysa.prelayout.run import simulate  # noqa: E402
from fysa.prelayout.stimulus import make_pattern  # noqa: E402
from fysa.prelayout.topology import Topology  # noqa: E402
from tests import prelayout_ibis  # noqa: E402

C0 = 299_792_458.0
STEP = {"kind": "step", "window_ns": 40}
PRBS = {"kind": "prbs", "bit_rate_mbps": 1000, "prbs_order": 7, "n_bits": 127}
#: Edge (ps) and bit rate (Mb/s) of the two-receiver net's faster cases.
FAST_EDGES = ((200, 1000), (100, 1000), (50, 1000), (50, 4000))


class Ngspice:
    """The few calls of ngspice's shared-library interface needed here
    (ngspice manual, chapter 19)."""

    class _Complex(C.Structure):
        _fields_ = [("re", C.c_double), ("im", C.c_double)]

    class _Vec(C.Structure):
        pass

    def __init__(self, lib: str):
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(Path(lib).parent))
        self.log: list[str] = []
        self.dll = C.CDLL(lib)
        self._Vec._fields_ = [("name", C.c_char_p), ("type", C.c_int), ("flags", C.c_short),
                              ("real", C.POINTER(C.c_double)), ("comp", C.POINTER(self._Complex)),
                              ("length", C.c_int)]
        self.dll.ngGet_Vec_Info.restype = C.POINTER(self._Vec)
        self.dll.ngGet_Vec_Info.argtypes = [C.c_char_p]
        send = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
        leave = C.CFUNCTYPE(C.c_int, C.c_int, C.c_bool, C.c_bool, C.c_int, C.c_void_p)
        self._keep = (send(self._print), leave(lambda *_: 0))
        self.dll.ngSpice_Init(self._keep[0], None, self._keep[1], None, None, None, None)

    def _print(self, text, _id, _user):
        self.log.append(text.decode(errors="replace"))
        return 0

    def tran(self, lines: list[str], node: str, stop: float, step: float):
        deck = ["fysa cross-check", *lines, ".options reltol=1e-5 abstol=1e-10 vntol=1e-7 method=trap",
                f".tran {step:.6g} {stop:.6g} 0 {step:.6g}", ".end"]
        self.log.clear()
        arr = (C.c_char_p * (len(deck) + 1))(*[d.encode() for d in deck], None)
        if self.dll.ngSpice_Circ(arr) or self.dll.ngSpice_Command(b"run"):
            raise RuntimeError("\n".join(self.log))

        def vec(name: str) -> np.ndarray:
            p = self.dll.ngGet_Vec_Info(name.encode())
            if not p or not p.contents.length:
                raise RuntimeError(f"no {name}: " + "\n".join(self.log))
            return np.ctypeslib.as_array(p.contents.real, (p.contents.length,)).copy()
        out = vec("time"), vec(node)
        self.dll.ngSpice_Command(b"destroy all")
        self.dll.ngSpice_Command(b"remcirc")
        return out


def pwl(bits: np.ndarray, ui: float, ramp: float, lo: float, hi: float, reps: int,
        late: float = 0.0) -> str:
    """The source as a PWL list: a linear ramp starting *late* after each bit
    boundary where the bit changes."""
    level = {0: lo, 1: hi}
    seq = np.tile(bits, reps)
    prev = int(bits[-1])
    pts = [(0.0, level[prev])]
    for i, b in enumerate(int(b) for b in seq):
        if b != prev:
            t0 = i * ui + late
            if t0 > 0:
                pts.append((t0, level[prev]))
            pts.append((t0 + ramp, level[b]))
            prev = b
    return "PWL(" + " ".join(f"{t:.9e} {v:.9g}" for t, v in pts) + ")"


def delay(mm: float, eps: float = 3.6) -> float:
    return mm * 1e-3 * eps ** 0.5 / C0


def coupled_cpl(l: float, lm: float, c: float, cm: float, mm: float) -> list[str]:
    """Two equal coupled lines a1, a2 -> b1, b2 as ngspice's own CPL element
    (values per metre; *cm* is the mutual of the Maxwell capacitance matrix)."""
    return ["P1 a1 a2 0 b1 b2 0 cpl1",
            f".model cpl1 CPL R=1e-3 0 1e-3 L={l:.6e} {lm:.6e} {l:.6e} "
            f"G=0 0 0 C={c:.6e} {-cm:.6e} {c:.6e} length={mm * 1e-3:g}"]


def coupled_modes(l: float, lm: float, c: float, cm: float, mm: float) -> list[str]:
    """The same pair as its even and odd modes, each an exact T element:
    v1 = ve + vo, v2 = ve - vo, ie = (i1 + i2) / 2, io = (i1 - i2) / 2."""
    ze, zo = ((l + lm) / (c - cm)) ** 0.5, ((l - lm) / (c + cm)) ** 0.5
    te, to = (((l + lm) * (c - cm)) ** 0.5 * mm * 1e-3, ((l - lm) * (c + cm)) ** 0.5 * mm * 1e-3)
    net = [f"TE ae 0 be 0 Z0={ze:.9g} TD={te:.9e}", f"TO ao 0 bo 0 Z0={zo:.9g} TD={to:.9e}"]
    for e in "ab":
        net += [f"V{e}1 {e}1 {e}1m 0", f"E{e}1 {e}1m {e}1k {e}e 0 1", f"E{e}2 {e}1k 0 {e}o 0 1",
                f"V{e}2 {e}2 {e}2m 0", f"E{e}3 {e}2m {e}2k {e}e 0 1", f"E{e}4 {e}2k 0 0 {e}o 1",
                f"F{e}1 0 {e}e V{e}1 0.5", f"F{e}2 0 {e}e V{e}2 0.5",
                f"F{e}3 0 {e}o V{e}1 0.5", f"F{e}4 {e}o 0 V{e}2 0.5"]
    return net


def topo(blocks: list[dict], wires: list[list[str]], stim: dict) -> Topology:
    return Topology.from_dict({"name": "x", "settings": {"stimulus": stim}, "blocks": blocks,
                               "wires": wires})


def block(bid: str, kind: str, **params) -> dict:
    return {"id": bid, "type": kind, "params": params}


def cases(ibis: Path) -> list[dict]:
    drv = {"v_high_v": 3.3, "r_out_ohm": 15, "rise_ps": 500, "fall_ps": 500}
    p2p = [block("U1", "driver", **drv), block("T1", "tline", z0_ohm=50, length_mm=150),
           block("U2", "receiver", c_in_pf=3)]
    p2p_w = [["U1.out", "T1.a"], ["T1.b", "U2.in"]]
    p2p_n = ["RS s a 15", f"T1 a 0 b 0 Z0=50 TD={delay(150):.9e}", "CL b 0 3p"]
    out = [
        {"key": "reflection", "title": "Unterminated line, one pulse", "probe": "U2.in", "node": "b",
             "t": topo(p2p, p2p_w, STEP), "net": p2p_n, "ramp": 625e-12, "hi": 3.3},
        {"key": "prbs", "title": "Unterminated line, PRBS7 at 1 Gb/s", "probe": "U2.in", "node": "b",
             "t": topo(p2p, p2p_w, PRBS), "net": p2p_n, "ramp": 625e-12, "hi": 3.3},
    ]
    out.append({
        "key": "multidrop", "title": "Two receivers, series resistor and stub", "probe": "U3.in", "node": "e",
        "t": topo([block("U1", "driver", **{**drv, "r_out_ohm": 20}), block("R1", "resistor", r_ohm=22),
                block("T1", "tline", z0_ohm=50, length_mm=60), block("T2", "tline", z0_ohm=60, length_mm=25),
                block("T3", "tline", z0_ohm=50, length_mm=80), block("U2", "receiver", c_in_pf=4),
                block("U3", "receiver", c_in_pf=2)],
               [["U1.out", "R1.a"], ["R1.b", "T1.a"], ["T1.b", "T2.a"], ["T1.b", "T3.a"],
                ["T2.b", "U2.in"], ["T3.b", "U3.in"]], PRBS),
        "net": ["RS s p 20", "R1 p a 22", f"T1 a 0 b 0 Z0=50 TD={delay(60):.9e}",
             f"T2 b 0 d 0 Z0=60 TD={delay(25):.9e}", f"T3 b 0 e 0 Z0=50 TD={delay(80):.9e}",
             "C2 d 0 4p", "C3 e 0 2p"], "ramp": 625e-12, "hi": 3.3})
    multidrop = out[-1]
    for edge_ps, rate in FAST_EDGES:
        fast = copy.deepcopy(multidrop)
        fast["key"] = f"multidrop_{edge_ps}ps_{rate // 1000}g"
        fast["title"] = f"Two receivers, {edge_ps} ps edges at {rate // 1000} Gb/s"
        fast["t"].block("U1").params.update(rise_ps=edge_ps, fall_ps=edge_ps)
        fast["t"].settings["stimulus"] = {**PRBS, "bit_rate_mbps": rate}
        fast["ramp"] = edge_ps * 1e-12 / 0.8
        out.append(fast)
    l, lm, c, cm = 0.33e-6, 0.06e-6, 0.13e-9, 0.012e-9
    xt = topo([block("U1", "driver", **{**drv, "r_out_ohm": 50}),
               block("U4", "driver", **{**drv, "r_out_ohm": 50, "data": "quiet low"}),
               block("X", "coupled", definition="rlgc", length_mm=100, l_matrix="0.33 0.06; 0.06 0.33",
                     c_matrix="0.13 -0.012; -0.012 0.13", r_ohm_per_mm=1e-6, rs_ohm_per_mm=0.0),
               block("U2", "receiver", c_in_pf=0.001, r_in_ohm=50),
               block("U3", "receiver", c_in_pf=0.001, r_in_ohm=50)],
              [["U1.out", "X.a1"], ["U4.out", "X.a2"], ["X.b1", "U2.in"], ["X.b2", "U3.in"]], STEP)
    ends = ["RS s a1 50", "RV a2 0 50", "R2 b1 0 50", "R3 b2 0 50"]
    xn = ends + coupled_modes(l, lm, c, cm, 100)
    xc = ends + coupled_cpl(l, lm, c, cm, 100)
    out.append({"key": "next", "title": "Crosstalk at the near end of the quiet line", "probe": "U4.out",
                    "node": "a2", "t": xt, "net": xn, "ramp": 625e-12, "hi": 3.3})
    out.append({"key": "fext", "title": "Crosstalk at the far end of the quiet line", "probe": "U3.in",
                    "node": "b2", "t": xt, "net": xn, "ramp": 625e-12, "hi": 3.3})
    out.append({"key": "fext_cpl", "title": "The same, with ngspice's approximate CPL line", "probe": "U3.in",
                    "engines": ("live",), "node": "b2", "t": xt, "net": xc, "ramp": 625e-12, "hi": 3.3})
    out.append({
        "key": "lossy", "title": "300 mm line with 6 ohm of series resistance", "probe": "U2.in", "node": "b",
        "t": topo([block("U1", "driver", **drv),
                block("T1", "tline", definition="rlgc", length_mm=300, l_nh_per_mm=0.33, c_pf_per_mm=0.13,
                      r_ohm_per_mm=0.02, rs_ohm_per_mm=0.0, tand=0.0),
                block("U2", "receiver", c_in_pf=3)], p2p_w, PRBS),
        "net": ["RS s a 15", "O1 a 0 b 0 rlc", ".model rlc LTRA R=20 L=0.33u G=0 C=0.13n LEN=0.3 "
             "COMPACTREL=1e-4 COMPACTABS=1e-14", "CL b 0 3p"], "ramp": 625e-12, "hi": 3.3})
    clamp = "BCL b 0 I = min(0, V(b)+0.3)/5 + max(0, V(b)-2.1)/5"
    rcv = block("U2", "receiver", source="ibis", ibis_file=str(ibis), ibis_model="rcv", package="none")
    out.append({
        "key": "clamp", "title": "IBIS receiver whose clamps conduct", "probe": "U2.in", "node": "b",
        "engines": ("accurate",), "t": topo([block("U1", "driver", v_high_v=1.8, r_out_ohm=10, rise_ps=200,
                                             fall_ps=200),
                                       block("T1", "tline", z0_ohm=50, length_mm=100), rcv], p2p_w, STEP),
        "net": ["RS s a 10", f"T1 a 0 b 0 Z0=50 TD={delay(100):.9e}", clamp, "CL b 0 2p"],
        "ramp": 250e-12, "hi": 1.8})
    out.append({
        "key": "ibis", "title": "IBIS driver into an IBIS receiver", "probe": "U2.in", "node": "b",
        "engines": ("live", "accurate"),
        "t": topo([block("U1", "driver", source="ibis", ibis_file=str(ibis), ibis_model="drv", package="none"),
                block("T1", "tline", z0_ohm=70, length_mm=100), rcv], p2p_w, STEP),
        "net": ["RS s a 40", "CS a 0 1p", "BCD a 0 I = min(0, V(a)+0.3)/5 + max(0, V(a)-2.1)/5",
             f"T1 a 0 b 0 Z0=70 TD={delay(100):.9e}", clamp, "CL b 0 2p"],
        "ramp": prelayout_ibis.T_EDGE, "late": prelayout_ibis.T_DELAY, "hi": 1.8})
    return out


def compare(ng: Ngspice, case: dict, engine: str, step_divisor: float = 1.0) -> dict:
    """One case in one engine against ngspice, whose time step is divided by
    *step_divisor*: a result that moves with it is ngspice's error, not FYSA's."""
    res = simulate(case["t"], engine=engine)
    cr = res.cases[0]
    if cr.error or case["probe"] not in cr.probes:
        raise RuntimeError(f"{case['key']}: {cr.error or list(cr.probes)}")
    v = cr.probes[case["probe"]].v
    pat = make_pattern(case["t"].settings["stimulus"])
    reps = 2 if engine == "live" else 1
    src = pwl(pat.bits, pat.ui_s, case["ramp"], 0.0, case["hi"], reps,
              case.get("late", 0.0))
    net = [f"VS s 0 {src}"] + case["net"]
    stop = pat.period_s * reps
    t, w = ng.tran(net, case["node"], stop, min(5e-12, case["ramp"] / 50) / step_divisor)
    ref = np.interp(cr.t + (reps - 1) * pat.period_s, t, w)
    d = v - ref
    span = float(ref.max() - ref.min())
    return {"case": case, "engine": engine, "t": cr.t, "fysa": v, "ngspice": ref, "max_mv": float(abs(d).max() * 1e3),
                "rms_mv": float(np.sqrt(np.mean(d ** 2)) * 1e3), "span_v": span,
                "peak": (float(ref.max()), float(v.max())), "low": (float(ref.min()), float(v.min())),
                "elapsed": res.elapsed_s}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib", required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--only", help="case keys, separated by commas")
    ap.add_argument("--step-divisor", type=float, default=1.0,
                    help="divide ngspice's time step by this (default 1)")
    args = ap.parse_args()
    if args.step_divisor <= 0:
        ap.error("--step-divisor must be above 0")
    ng = Ngspice(args.lib)
    with tempfile.TemporaryDirectory() as tmp:
        ibis = Path(tmp) / "synth.ibs"
        prelayout_ibis.write(ibis)
        print("| Circuit | Engine | ngspice max / min (V) | FYSA max / min (V) | Largest difference "
              "(mV) | RMS (mV) | Largest, % of the ngspice swing |\n|---|---|---|---|---|---|---|")
        for case in cases(ibis):
            if args.only and case["key"] not in args.only.split(","):
                continue
            for engine in case.get("engines", ("live", "accurate")):
                r = compare(ng, case, engine, args.step_divisor)
                print(f"| {case['title']} | {engine} | {r['peak'][0]:.4f} / {r['low'][0]:.4f} | "
                      f"{r['peak'][1]:.4f} / {r['low'][1]:.4f} | {r['max_mv']:.2f} | {r['rms_mv']:.2f} | "
                      f"{100 * r['max_mv'] / 1e3 / r['span_v']:.2f} % |", flush=True)
                if args.out:
                    args.out.mkdir(parents=True, exist_ok=True)
                    np.savetxt(args.out / f"{case['key']}_{engine}.csv",
                               np.column_stack([r["t"] * 1e9, r["ngspice"], r["fysa"]]), delimiter=",",
                               header="time_ns,ngspice_V,FYSA_V", comments="", fmt="%.6g")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
