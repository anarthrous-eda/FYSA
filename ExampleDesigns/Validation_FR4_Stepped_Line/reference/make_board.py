"""Write FR4_Stepped.kicad_pcb and FR4_GCPW.kicad_pcb: the measured lines as
tracks, one net each, with a one-pad part at every end to export between.

  python make_board.py [output folder]

Widths, lengths, copper and dielectric height are the ones the scikit-rf
examples state for the boards (see ../README.md). Connectors and the 50 mm of
3 mm line each side of the stepped sections are left out: the de-embedding in
make_reference.py removes them from the measurement. Dk and loss tangent are
FYSA's own fit to the measured 3 mm line of each board (fit.json, written by
`compare.py --fit`), never to the stepped line or the coplanar line.

The coplanar line's ground copper is drawn beside it, 0.5 mm away, as on the
hardware. FYSA does not model copper beside a trace, so it solves this line as
a microstrip; that error is what the comparison shows.
"""
import json
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
CU = 0.05                      # 50 um copper, both boards
X0, Y0, MARGIN, PITCH = 100.0, 100.0, 15.0, 30.0
PAD = 0.1                      # port pad length along the line, mm

# board -> (dielectric height mm, fit key, [(net, [(length mm, width mm), ...], coplanar gap mm or None)])
BOARDS = {
    "FR4_Stepped": (1.5, "stepped_2018", [
        ("L3_100MM", [(100.0, 3.0)], None),
        ("STEP_8MM_1MM", [(20.0, 8.0), (20.0, 1.0)], None)]),
    "FR4_GCPW": (1.55, "gcpw_2017", [
        ("L3_100MM", [(100.0, 3.0)], None),
        ("GCPW_100MM", [(100.0, 1.7)], 0.5)]),
}


def uid(*parts):
    return uuid.uuid5(uuid.NAMESPACE_URL, "fr4-stepped/" + "/".join(str(p) for p in parts))


def port(name, ref, net_no, net, x, y, width):
    font = "(effects (font (size 1 1) (thickness 0.15)))"
    return "\n".join([
        f'  (footprint "validation:PORT" (layer "F.Cu") (uuid "{uid(name, ref)}") (at {x:g} {y:g})',
        f'    (property "Reference" "{ref}" (at 0 -6 0) (layer "F.SilkS") (uuid "{uid(name, ref, "r")}") {font})',
        f'    (property "Value" "PORT" (at 0 6 0) (layer "F.Fab") (uuid "{uid(name, ref, "v")}") {font})',
        "    (attr smd)",
        f'    (pad "1" smd rect (at 0 0) (size {PAD} {width:g}) (layers "F.Cu") '
        f'(net {net_no} "{net}") (uuid "{uid(name, ref, "p")}"))',
        "  )"])


def zone(name, tag, layer, pts):
    p = " ".join(f"(xy {x:g} {y:g})" for x, y in pts)
    return (f'  (zone (net 1) (net_name "GND") (layer "{layer}") (uuid "{uid(name, tag)}") (hatch edge 0.5) '
            f"(connect_pads yes (clearance 0.2)) (min_thickness 0.25) "
            f"(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5)) "
            f'(polygon (pts {p})) (filled_polygon (layer "{layer}") (pts {p})))')


def board_text(name, fit):
    h, key, lines = BOARDS[name]
    dk, df = fit[key]["dk"], fit[key]["df"]
    width = max(sum(ln for ln, _ in secs) for _, secs, _ in lines) + 2 * MARGIN
    height = PITCH * len(lines)
    o = ['(kicad_pcb (version 20240108) (generator "fysa_validation")',
         f"  (general (thickness {h + 2 * CU:g}))", '  (paper "A4")',
         '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
         "  (setup (stackup",
         f'    (layer "F.Cu" (type "copper") (thickness {CU}))',
         f'    (layer "dielectric 1" (type "core") (thickness {h}) (material "FR4") '
         f"(epsilon_r {dk}) (loss_tangent {df}))",
         f'    (layer "B.Cu" (type "copper") (thickness {CU}))))',
         '  (net 0 "")', '  (net 1 "GND")']
    o += [f'  (net {i} "{n}")' for i, (n, _, _) in enumerate(lines, 2)]
    parts = []
    for i, (net, secs, gap) in enumerate(lines, 2):
        x, y = X0 + MARGIN, Y0 + PITCH * (i - 1.5)
        x_start = x
        parts.append(port(name, f"P{2 * i - 3}", i, net, x, y, secs[0][1]))
        for k, (ln, w) in enumerate(secs):
            o.append(f'  (segment (start {x:g} {y:g}) (end {x + ln:g} {y:g}) (width {w}) (layer "F.Cu") '
                     f'(net {i}) (uuid "{uid(name, net, k)}"))')
            x += ln
        parts.append(port(name, f"P{2 * i - 2}", i, net, x, y, secs[-1][1]))
        if gap is not None:
            w = secs[0][1]
            for tag, sign in (("above", -1.0), ("below", 1.0)):
                y_in, y_out = y + sign * (w / 2 + gap), y + sign * (PITCH / 2 - 1.0)
                o.append(zone(name, f"{net}-{tag}", "F.Cu",
                              [(x_start, y_in), (x, y_in), (x, y_out), (x_start, y_out)]))
    o += parts
    c = [(X0, Y0), (X0 + width, Y0), (X0 + width, Y0 + height), (X0, Y0 + height)]
    for k in range(4):
        a, b = c[k], c[(k + 1) % 4]
        o.append(f'  (gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) '
                 f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{uid(name, "e", k)}"))')
    e = 0.5
    o.append(zone(name, "gnd", "B.Cu", [(X0 + e, Y0 + e), (X0 + width - e, Y0 + e),
                                        (X0 + width - e, Y0 + height - e), (X0 + e, Y0 + height - e)]))
    o.append(")")
    return "\n".join(o) + "\n"


def main(out, fit=None):
    fit = fit or json.loads((HERE / "fit.json").read_text())
    for name in BOARDS:
        (Path(out) / f"{name}.kicad_pcb").write_text(board_text(name, fit), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HERE.parent)
