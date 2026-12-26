"""Write the textbook validation designs: Textbook_Lines.kicad_pcb and WhatIf/*.whatif.

  python make_designs.py [output folder]

The dimensions and part values are the worked cases listed in ../README.md
(with the section of the book beside each). Run it from a source checkout: it
uses FYSA's own What-if model to write the .whatif files.
"""
import json
import math
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parents[1]))

from fysa.prelayout.topology import Sweep, Topology, auto_layout  # noqa: E402

MIL = 0.0254
INCH = 25.4
BOOK = "Bogatin, Signal and Power Integrity - Simplified, 3rd ed."

# --- the board --------------------------------------------------------------------

DK, DF, CU = 4.0, 0.02, 0.7 * MIL
H_TOP = 5.0 * MIL        # F.Cu to In1: the 10 mil line is twice as wide as this
H_BOT = 2.71 * MIL       # B.Cu to In4: makes a 5 mil line 50 ohm
B_STRIP = 12.62 * MIL    # In1 to In3: makes a centred 5 mil line on In2 50 ohm
H_STRIP = (B_STRIP - CU) / 2
H_FILL = 20.0 * MIL      # In3 to In4: planes only
LENGTH = 4.0 * INCH
COPPER = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
DIELECTRIC = [H_TOP, H_STRIP, H_STRIP, H_FILL, H_BOT]
PLANES = ("In1.Cu", "In3.Cu", "In4.Cu")
NUMBER = {"F.Cu": 0, "In1.Cu": 1, "In2.Cu": 2, "In3.Cu": 3, "In4.Cu": 4, "B.Cu": 31}


def lines():
    """``(net, layer, width, y offset)``: lines on their own, two lines s = w, 2w and 3w
    apart (A is tagged aggressor and B victim), and a differential pair at s = w."""
    out = [("MS_W2H", "F.Cu", 10 * MIL, 0.0)]
    y = 0.0
    for layer, name in (("B.Cu", "MS"), ("In2.Cu", "SL")):
        y += 8.0
        out.append((f"{name}_ALONE", layer, 5 * MIL, y))
        for k in (1, 2, 3):
            y += 8.0
            out.append((f"{name}_S{k}W_A", layer, 5 * MIL, y))
            out.append((f"{name}_S{k}W_B", layer, 5 * MIL, y + 5 * MIL * (k + 1)))
        y += 8.0
        out.append((f"{name}_PAIR_P", layer, 5 * MIL, y))
        out.append((f"{name}_PAIR_N", layer, 5 * MIL, y + 10 * MIL))
    return out


def uid(s):
    return uuid.uuid5(uuid.NAMESPACE_URL, "textbook-lines/" + s)


def board():
    rows = lines()
    x0, y0, margin = 100.0, 60.0, 8.0
    bw, bh = LENGTH + 2 * margin, rows[-1][3] + 2 * margin
    o = ['(kicad_pcb (version 20240108) (generator "fysa_validation")',
         f"  (general (thickness {sum(DIELECTRIC) + 6 * CU:.4f}))", '  (paper "A4")', "  (layers"]
    o += [f'    ({NUMBER[c]} "{c}" {"power" if c in PLANES else "signal"})' for c in COPPER]
    o += ['    (44 "Edge.Cuts" user))', "  (setup (stackup"]
    for i, c in enumerate(COPPER):
        o.append(f'    (layer "{c}" (type "copper") (thickness {CU:.5f}))')
        if i < len(DIELECTRIC):
            o.append(f'    (layer "dielectric {i + 1}" (type "{"prepreg" if i % 2 else "core"}") '
                     f'(thickness {DIELECTRIC[i]:.5f}) (material "FR4") (epsilon_r {DK:g}) '
                     f"(loss_tangent {DF:g}))")
    o[-1] += "))"
    o += ['  (net 0 "")', '  (net 1 "GND")']
    o += [f'  (net {i} "{n}")' for i, (n, *_rest) in enumerate(rows, 2)]
    for i, (n, layer, w, dy) in enumerate(rows, 2):
        x, y = x0 + margin, y0 + margin + dy
        o.append(f'  (segment (start {x:g} {y:.4f}) (end {x + LENGTH:g} {y:.4f}) (width {w:g}) '
                 f'(layer "{layer}") (net {i}) (uuid "{uid(n)}"))')
    c = [(x0, y0), (x0 + bw, y0), (x0 + bw, y0 + bh), (x0, y0 + bh)]
    for k in range(4):
        a, b = c[k], c[(k + 1) % 4]
        o.append(f"  (gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) (stroke (width 0.1) "
                 f'(type solid)) (layer "Edge.Cuts") (uuid "{uid(f"edge{k}")}"))')
    e = 0.5
    pts = " ".join(f"(xy {x:g} {y:g})" for x, y in (
        (x0 + e, y0 + e), (x0 + bw - e, y0 + e), (x0 + bw - e, y0 + bh - e), (x0 + e, y0 + bh - e)))
    for p in PLANES:
        o.append(f'  (zone (net 1) (net_name "GND") (layer "{p}") (uuid "{uid(p)}") (hatch edge 0.5) '
                 "(connect_pads yes (clearance 0.5)) (min_thickness 0.25) (fill yes (thermal_gap 0.5) "
                 f"(thermal_bridge_width 0.5)) (polygon (pts {pts})) "
                 f'(filled_polygon (layer "{p}") (pts {pts})))')
    return "\n".join([*o, ")"]) + "\n"


def setup():
    names = [n for n, *_rest in lines()]
    tags = {n: "aggressor" if n.endswith("_A") else "victim" for n in names if n[-2:] in ("_A", "_B")}
    return json.dumps({"schema_version": 1, "design_path": "Textbook_Lines.kicad_pcb",
                       "source_kind": "kicad", "net_tags": tags,
                       "targets": {"fallback_ohm": 50.0}}, indent=2) + "\n"


# --- the What-if designs ------------------------------------------------------------

EPS = 4.0


def mm_of(delay_ns):
    """Length of a line of this delay at an effective Dk of EPS."""
    return round(delay_ns * 299.792458 / math.sqrt(EPS), 4)


def new(name, notes, window_ns):
    t = Topology(name=name, notes=f"{notes}\nSource: {BOOK}")
    t.settings["stimulus"].update(kind="step", window_ns=window_ns)
    return t


def driver(t, bid, v, r, rise_ps, **more):
    t.add_block("driver", params={"v_low_v": 0.0, "v_high_v": v, "r_out_ohm": r,
                                  "rise_ps": rise_ps, "fall_ps": rise_ps, **more}, block_id=bid)


def receiver(t, bid, v, c_pf=0.0, r=0.0):
    t.add_block("receiver", params={"c_in_pf": c_pf, "r_in_ohm": r, "vinh_v": 0.7 * v,
                                    "vinl_v": 0.3 * v}, block_id=bid)


def tline(t, bid, delay_ns, z0=50.0):
    t.add_block("tline", params={"z0_ohm": z0, "eps_eff": EPS, "length_mm": mm_of(delay_ns)},
                block_id=bid)


def ringing():
    t = new("Ringing on an open line",
            "1 V, 10 ohm driver into an open 50 ohm, 1 ns line. The far end steps to 1.667, "
            "0.556, 1.296, 0.803 V at 1, 3, 5, 7 ns. Section 8.5.", 40.0)
    driver(t, "U1", 1.0, 10.0, 50.0)
    tline(t, "T1", 1.0)
    receiver(t, "U2", 1.0)
    t.connect("U1.out", "T1.a")
    t.connect("T1.b", "U2.in")
    return t


def far_end_capacitor():
    t = new("Capacitive receiver",
            "A matched driver and line into a capacitor: the 10-90 % rise time is 2.2 x 50 ohm "
            "x C, so 0.22 ns at 2 pF and 1.1 ns at 10 pF. Section 8.13.", 20.0)
    driver(t, "U1", 1.0, 50.0, 10.0)
    tline(t, "T1", 1.0)
    receiver(t, "U2", 1.0, c_pf=10.0)
    t.connect("U1.out", "T1.a")
    t.connect("T1.b", "U2.in")
    t.sweeps = [Sweep("U2.c_in_pf", [2.0, 5.0, 10.0])]
    return t


def mid_line_capacitor():
    t = new("Capacitor in the middle of a line",
            "A capacitor half way along a matched 50 ohm line. The step's 50 % point is late by "
            "ln 2 x 25 ohm x C: 35, 87, 173 ps at 2, 5, 10 pF. The book's estimate is 50, 125, "
            "250 ps. Section 8.15.", 20.0)
    driver(t, "U1", 2.0, 50.0, 50.0)
    tline(t, "T1", 1.0)
    t.add_block("capacitor", params={"c_pf": 2.0, "esr_ohm": 0.0, "esl_nh": 0.0}, block_id="C1")
    t.add_block("ground", block_id="GND1")
    tline(t, "T2", 1.0)
    receiver(t, "U2", 1.0, r=50.0)
    t.connect("U1.out", "T1.a")
    t.connect("T1.b", "T2.a")
    t.connect("T1.b", "C1.a")
    t.connect("C1.b", "GND1.g")
    t.connect("T2.b", "U2.in")
    t.sweeps = [Sweep("C1.c_pf", [0.001, 2.0, 5.0, 10.0])]
    return t


def loaded_line():
    n = 10
    t = new("Loaded line",
            "3 pF every inch of a 50 ohm line. The loads act as extra line capacitance: the "
            "impedance falls to about 0.73 x 50 ohm and the delay rises to about 1.37 times the "
            "bare line's 1.69 ns. Section 8.17.", 40.0)
    driver(t, "U1", 2.0, 50.0, 1000.0)
    t.add_block("ground", block_id="GND1")
    prev = "U1.out"
    for i in range(1, n + 1):
        t.add_block("tline", params={"z0_ohm": 50.0, "eps_eff": EPS, "length_mm": INCH},
                    block_id=f"T{i}")
        t.add_block("capacitor", params={"c_pf": 3.0, "esr_ohm": 0.0, "esl_nh": 0.0},
                    block_id=f"C{i}")
        t.connect(prev, f"T{i}.a")
        t.connect(f"T{i}.b", f"C{i}.a")
        t.connect(f"C{i}.b", "GND1.g")
        prev = f"T{i}.b"
    receiver(t, "U2", 1.0, r=36.4)
    t.connect(prev, "U2.in")
    place(t, lambda bid, i: {"T": (200.0 * i, 0.0), "C": (200.0 * (i + 1), 140.0),
                             "G": (200.0 * (n // 2 + 1), 320.0),
                             "U": (0.0 if i == 1 else 200.0 * (n + 2), 0.0)}[bid[0]])
    return t


def place(t, pos):
    for b in t.blocks:
        b.pos = pos(b.id, int("".join(c for c in b.id if c.isdigit())))


def bus(aggressors, name, notes):
    """Five series-terminated 5 mil striplines 5 mil apart, 10 in long; the middle one quiet."""
    t = new(name, notes, 30.0)
    t.add_block("coupled", params={
        "n_lines": 5, "definition": "stackup", "structure": "stripline", "width_mm": 5 * MIL,
        "spacing_mm": 5 * MIL, "thickness_um": round(CU * 1000, 3),
        "height_mm": round(H_STRIP, 5), "height2_mm": round(H_STRIP, 5),
        "er": DK, "df": DF, "length_mm": 10 * INCH}, block_id="X1")
    for i in range(1, 6):
        quiet = i not in aggressors
        driver(t, f"U{i}", 3.3, 50.0, 1000.0, data="quiet low" if quiet else "main")
        receiver(t, f"RX{i}", 3.3)
        t.connect(f"U{i}.out", f"X1.a{i}")
        t.connect(f"X1.b{i}", f"RX{i}.in")
    place(t, lambda bid, i: {"X": (260.0, 180.0), "U": (0.0, 120.0 * (i - 1)),
                             "R": (520.0, 120.0 * (i - 1))}[bid[0]])
    return t


BUS = ("Five series-terminated 50 ohm striplines, 5 mil wide and 5 mil apart, 10 in long, 3.3 V, "
       "1 ns edge. Look at RX3, the quiet line's receiver. ")
WHATIF = {
    "01_Ringing_Open_Line": ringing,
    "02_Capacitive_Receiver": far_end_capacitor,
    "03_Mid_Line_Capacitor": mid_line_capacitor,
    "04_Loaded_Line": loaded_line,
    "05_Bus_Noise_1_Aggressor": lambda: bus(
        {2}, "Bus noise, one aggressor",
        BUS + "The book's simulation gives 195 mV. Section 10.14."),
    "06_Bus_Noise_4_Aggressors": lambda: bus(
        {1, 2, 4, 5}, "Bus noise, four aggressors",
        BUS + "The book's simulation gives 410 mV. Section 10.14."),
}


def main(out):
    out = Path(out)
    (out / "WhatIf").mkdir(parents=True, exist_ok=True)
    (out / "Textbook_Lines.kicad_pcb").write_text(board(), encoding="utf-8", newline="\n")
    (out / "Textbook_Lines.example.fysa").write_text(setup(), encoding="utf-8", newline="\n")
    for name, make in WHATIF.items():
        t = make()
        auto_layout(t, only_missing=True)
        (out / "WhatIf" / f"{name}.whatif").write_text(t.to_json(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HERE)
