"""Write FR4_Microstrip.kicad_pcb: the measured lines as tracks, one net each.

  python make_board.py [output.kicad_pcb]

Widths, lengths and dielectric height are from the SMA-PCB-mTRL-kit CAD files.
Launches, connectors and the coplanar ground beside them are left out: the
calibration removes them from the measurement. Dk and loss tangent are the
closed-form fit to the measured 50 ohm line (reference.json).
"""
import sys
import uuid
from pathlib import Path

W50, W90, H, CU, DK, DF = 2.941, 0.880, 1.55, 0.035, 4.849, 0.0213
# (net, [(length mm, width mm), ...]) from left to right
LINES = [("L50_0MM", [(50.0, W50)]), ("L50_2MM5", [(52.5, W50)]), ("L50_10MM", [(60.0, W50)]),
         ("L50_15MM", [(65.0, W50)]), ("L50_50MM", [(100.0, W50)]),
         ("L90_STEP", [(25.0, W50), (20.0, W90), (25.0, W50)])]
X0, Y0, PITCH, MARGIN = 100.0, 100.0, 25.0, 15.0
BW, BH = 100.0 + 2 * MARGIN, PITCH * len(LINES)


def uid(s):
    return uuid.uuid5(uuid.NAMESPACE_URL, "fr4-microstrip/" + s)


def main(out):
    o = ['(kicad_pcb (version 20240108) (generator "fysa_validation")', "  (general (thickness 1.62))",
         '  (paper "A4")',
         '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
         "  (setup (stackup",
         f'    (layer "F.Cu" (type "copper") (thickness {CU}))',
         f'    (layer "dielectric 1" (type "core") (thickness {H}) (material "FR4") (epsilon_r {DK}) (loss_tangent {DF}))',
         f'    (layer "B.Cu" (type "copper") (thickness {CU}))))',
         '  (net 0 "")', '  (net 1 "GND")']
    o += [f'  (net {i} "{n}")' for i, (n, _) in enumerate(LINES, 2)]
    for i, (n, secs) in enumerate(LINES, 2):
        x, y = X0 + MARGIN, Y0 + PITCH * (i - 1.5)
        for k, (ln, w) in enumerate(secs):
            o.append(f'  (segment (start {x:g} {y:g}) (end {x + ln:g} {y:g}) (width {w}) (layer "F.Cu") '
                     f'(net {i}) (uuid "{uid(f"{n}{k}")}"))')
            x += ln
    c = [(X0, Y0), (X0 + BW, Y0), (X0 + BW, Y0 + BH), (X0, Y0 + BH)]
    for k in range(4):
        a, b = c[k], c[(k + 1) % 4]
        o.append(f'  (gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) '
                 f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{uid(f"e{k}")}"))')
    e = 0.5
    p = [(X0 + e, Y0 + e), (X0 + BW - e, Y0 + e), (X0 + BW - e, Y0 + BH - e), (X0 + e, Y0 + BH - e)]
    pts = " ".join(f"(xy {x:g} {y:g})" for x, y in p)
    o.append(f'  (zone (net 1) (net_name "GND") (layer "B.Cu") (uuid "{uid("gnd")}") (hatch edge 0.5) '
             f'(connect_pads yes (clearance 0.5)) (min_thickness 0.25) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5)) '
             f'(polygon (pts {pts})) (filled_polygon (layer "B.Cu") (pts {pts})))')
    o.append(")")
    Path(out).write_text("\n".join(o) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "FR4_Microstrip.kicad_pcb")
