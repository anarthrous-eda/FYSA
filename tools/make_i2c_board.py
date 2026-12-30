"""Write the I2C board (ExampleDesigns/I2C_Board): a small KiCad board with one
I2C bus, for the Interfaces tab and its tutorial on the website.

The board is made up. It has not been built or measured. It passes at 100 kHz
and fails at 400 kHz until its pull-ups are changed. U1 to U3 are parts whose
datasheet figures FYSA has; U4 is one it does not know, and J1 takes the bus
off the board.

Run from the repository root: ``uv run python tools/make_i2c_board.py``.
"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

OUT = Path(__file__).resolve().parents[1] / "ExampleDesigns" / "I2C_Board"

HEAD = """(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (title_block (title "FYSA I2C board") (comment 1 "Made up for a tutorial; not built or measured"))
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" power)
    (2 "In2.Cu" power)
    (31 "B.Cu" signal)
    (35 "F.Paste" user)
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (44 "Edge.Cuts" user)
    (49 "F.Fab" user)
  )
  (setup (stackup
    (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01) (material "Solder mask") (epsilon_r 3.5) (loss_tangent 0.02))
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "prepreg") (thickness 0.12) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.015))
    (layer "In1.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 2" (type "core") (thickness 1.2) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.015))
    (layer "In2.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 3" (type "prepreg") (thickness 0.12) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.015))
    (layer "B.Cu" (type "copper") (thickness 0.035))
    (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01) (material "Solder mask") (epsilon_r 3.5) (loss_tangent 0.02))
  ) (pad_to_mask_clearance 0))
"""
NETS = ("", "GND", "+3V3", "I2C1_SCL", "I2C1_SDA")
SCL_Y, SDA_Y = 121.0, 129.0


def board_files() -> dict[str, str]:
    """A controller, three devices, two pull-ups and a connector on one bus.
    SCL runs above the parts and SDA below. Each part has simplified pads."""
    out = [f'  (net {i} "{n}")' for i, n in enumerate(NETS)]
    ids = iter(range(10**6))
    vias = []

    def uid() -> str:
        return f'(uuid "{uuid5(NAMESPACE_URL, f"fysa-i2c-board/{next(ids)}")}")'

    def track(a, b, net: str, width: float = 0.2) -> None:
        out.append(f"  (segment (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) (width {width:g}) "
                   f'(layer "F.Cu") (net {NETS.index(net)}) {uid()})')

    def part(ref: str, value: str, x: float, y: float, size, pads, text_y: float) -> None:
        w, h = size[0] / 2, size[1] / 2
        font = "(effects (font (size 1 1) (thickness 0.15)))"
        out.append(f'  (footprint "I2C_Board:{ref}" (layer "F.Cu") {uid()} (at {x:g} {y:g})')
        out.append(f'    (property "Reference" "{ref}" (at 0 {-text_y:g} 0) (layer "F.SilkS") {uid()} {font})')
        out.append(f'    (property "Value" "{value}" (at 0 {text_y:g} 0) (layer "F.Fab") {uid()} {font})')
        out.append("    (attr smd)")
        out.append(f"    (fp_rect (start {-w:g} {-h:g}) (end {w:g} {h:g}) (stroke (width 0.1) (type solid)) "
                   f'(fill none) (layer "F.Fab") {uid()})')
        for number, px, py, net in pads:
            out.append(f'    (pad "{number}" smd rect (at {px:g} {py:g}) (size 0.9 0.9) '
                       f'(layers "F.Cu" "F.Paste" "F.Mask") (net {NETS.index(net)} "{net}") {uid()})')
        out.append("  )")
        for _number, px, py, net in pads:
            at = (x + px, y + py)
            if net in ("GND", "+3V3"):              # a via to its plane, away from the part
                step = (0.0, -1.2 if py < 0 else 1.2) if px == 0 else (-1.2 if px < 0 else 1.2, 0.0)
                to = (at[0] + step[0], at[1] + step[1])
                track(at, to, net, 0.3)
                vias.append((*to, net))
                out.append(f"  (via (at {to[0]:g} {to[1]:g}) (size 0.6) (drill 0.3) "
                           f'(layers "F.Cu" "B.Cu") (net {NETS.index(net)}) {uid()})')
            else:
                track(at, (at[0], SCL_Y if net == "I2C1_SCL" else SDA_Y), net)

    def chip(ref, value, x, scl, sda, vdd, gnd, w=4.0) -> None:
        part(ref, value, x, 125, (w, 4), [
            (scl, 0, -2.4, "I2C1_SCL"), (sda, 0, 2.4, "I2C1_SDA"),
            (vdd, w / 2 + 0.4, 0, "+3V3"), (gnd, -w / 2 - 0.4, 0, "GND")], 0.8)

    chip("U1", "STM32G473", 110, "1", "2", "3", "4", 7.0)
    chip("U2", "M24128", 150, "6", "5", "8", "4")
    chip("U3", "LM73", 190, "4", "6", "3", "2")
    chip("U4", "SENSOR", 225, "1", "2", "3", "4")
    chip("J1", "Sensor cable", 250, "1", "2", "3", "4")
    part("R1", "10k", 130, 118, (0.8, 1.6), [("1", 0, 0.8, "I2C1_SCL"), ("2", 0, -0.8, "+3V3")], 4)
    part("R2", "10k", 130, 132, (0.8, 1.6), [("1", 0, -0.8, "I2C1_SDA"), ("2", 0, 0.8, "+3V3")], 4)
    track((110, SCL_Y), (250, SCL_Y), "I2C1_SCL")
    track((110, SDA_Y), (250, SDA_Y), "I2C1_SDA")
    out.append('  (gr_rect (start 100 107) (end 260 143) (stroke (width 0.1) (type solid)) (fill none) '
               f'(layer "Edge.Cuts") {uid()})')
    left, right, top, bottom = 100.5, 259.5, 107.5, 142.5
    box = [(left, top), (right, top), (right, bottom), (left, bottom)]
    for layer, net in (("In1.Cu", "GND"), ("In2.Cu", "+3V3")):
        # Clear the other net's vias. A cut of no width joins each hole to an edge, and
        # the hole runs the other way round from the outline.
        cuts = {top: [], bottom: []}
        for vx, vy, vnet in vias:
            if vnet != net:
                cuts[top if vy <= 125 else bottom].append((vx, vy))
        fill = [box[0]]
        for edge_y, order in ((top, sorted(cuts[top])), (bottom, sorted(cuts[bottom])[::-1])):
            for vx, vy in order:
                r = 0.6 if edge_y == top else -0.6
                fill += [(vx, edge_y), (vx, vy - r), (vx - r, vy - r), (vx - r, vy + r),
                         (vx + r, vy + r), (vx + r, vy - r), (vx, vy - r), (vx, edge_y)]
            fill += box[1:3] if edge_y == top else box[3:]
        outline, filled = (" ".join(f"(xy {px:g} {py:g})" for px, py in q) for q in (box, fill))
        out.append(f'  (zone (net {NETS.index(net)}) (net_name "{net}") (layer "{layer}") {uid()} '
                   "(hatch edge 0.5) (connect_pads yes (clearance 0.2)) (min_thickness 0.2) "
                   f"(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) (polygon (pts {outline})) "
                   f'(filled_polygon (layer "{layer}") (pts {filled})))')
    return {
        "README.md": """# I2C board

A made-up board for the FYSA I2C tutorial. It was not built or measured.

A 3.3 V controller, an EEPROM, a temperature sensor and a sensor with no known
part number share one I2C bus, with 10 kohm pull-ups and a connector for a
cable. The footprints are simplified. Open `I2C_Board.kicad_pcb` in FYSA.
""",
        "I2C_Board.kicad_pcb": HEAD + "\n".join(out) + "\n)\n",
        "I2C_Board.kicad_pro": json.dumps({
            "board": {"design_settings": {"defaults": {}}},
            "meta": {"filename": "I2C_Board.kicad_pro", "version": 1},
            "net_settings": {"classes": [{
                "name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6,
                "via_drill": 0.3, "diff_pair_width": 0.15, "diff_pair_gap": 0.25}],
                "meta": {"version": 3}}}, indent=2) + "\n",
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in board_files().items():
        (OUT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
