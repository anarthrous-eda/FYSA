"""A small synthetic DDR3 board for the DDR timing tests: a controller (U1),
two memories (U2, U3) and a flash (U4) that is not part of the interface.

It is made up to give known numbers, not to look like a real layout. Every
net is one straight trace, so its length is exactly what is asked for:

* byte lane 0 (DQ0-7, DM0, DQS0 pair) runs 30 mm from U1 to U2, byte lane 1
  (DQ8-15, DM1, DQS1 pair) 30 mm to U3;
* the clock pair and the address, command and control nets run fly-by:
  30 mm to U2, which hangs on a short stub, and 30 mm more to U3;
* ``extra_mm`` lengthens chosen nets (at the memory end), which is the skew
  the tests look for.

:func:`ddr_design` gives the board in memory (a :class:`DesignBuilder`);
:func:`write_kicad` writes the same board as a KiCad file, with a
``.kicad_pro`` that puts the nets in net classes.
"""
from __future__ import annotations

import json
from pathlib import Path

from fysa.importers.altium.extract import Pt2D, RawPad, RawPcbComponent

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

WIDTH_MM = 0.15
LANE_MM = 30.0
TRUNK_MM = 30.0                 # controller to U2's branch, and on to U3
STUB_MM = 0.8
LANE0 = [f"DDR3_DQ{i}" for i in range(8)] + ["DDR3_DM0", "DDR3_DQS0_P", "DDR3_DQS0_N"]
LANE1 = [f"DDR3_DQ{i}" for i in range(8, 16)] + ["DDR3_DM1", "DDR3_DQS1_P", "DDR3_DQS1_N"]
CLOCK = ["DDR3_CK_P", "DDR3_CK_N"]
ACA = ["DDR3_A0", "DDR3_A1", "DDR3_A2", "DDR3_BA0", "DDR3_RAS_N", "DDR3_CAS_N", "DDR3_WE_N",
       "DDR3_CS_N", "DDR3_CKE", "DDR3_ODT"]
OTHER = ["DDR3_RESET_N"]
FLYBY = [*CLOCK, *ACA, *OTHER]
SPI = ["SPI_CLK", "SPI_MOSI", "SPI_CS"]


def layout(extra_mm: dict[str, float] | None = None, pitch_mm: float = 1.0
           ) -> tuple[dict[str, list[tuple[str, str, float, float]]],
                      list[tuple[str, tuple[float, float], tuple[float, float]]]]:
    """``(parts, tracks)``: ``parts[designator]`` is a list of ``(pin, net,
    x, y)`` pads; each track is ``(net, start, end)``."""
    extra = extra_mm or {}
    parts: dict[str, list[tuple[str, str, float, float]]] = {"U1": [], "U2": [], "U3": [],
                                                           "U4": []}
    tracks: list[tuple[str, tuple[float, float], tuple[float, float]]] = []

    def pad(des: str, net: str, x: float, y: float) -> None:
        parts[des].append((str(len(parts[des]) + 1), net, x, y))
    x = 0.0
    for nets, mem in ((LANE0, "U2"), (LANE1, "U3")):
        for net in nets:
            end = LANE_MM + extra.get(net, 0.0)
            pad("U1", net, x, 0.0)
            pad(mem, net, x, end)
            tracks.append((net, (x, 0.0), (x, end)))
            x += pitch_mm
        x += 3.0
    for net in FLYBY:
        far = 2 * TRUNK_MM + extra.get(net, 0.0)
        pad("U1", net, x, 0.0)
        pad("U2", net, x + STUB_MM, TRUNK_MM)
        pad("U3", net, x, far)
        tracks.append((net, (x, 0.0), (x, TRUNK_MM)))
        tracks.append((net, (x, TRUNK_MM), (x, far)))
        tracks.append((net, (x, TRUNK_MM), (x + STUB_MM, TRUNK_MM)))
        x += 2.0
    x += 3.0
    for net in SPI:
        pad("U1", net, x, 0.0)
        pad("U4", net, x, 12.0)
        tracks.append((net, (x, 0.0), (x, 12.0)))
        x += 1.0
    return parts, tracks


VALUES = {"U1": "SOC", "U2": "MT41K256M16", "U3": "MT41K256M16", "U4": "W25Q64"}


def ddr_design(extra_mm: dict[str, float] | None = None, pitch_mm: float = 1.0,
               rename: dict[str, str] | None = None) -> DesignBuilder:
    """The board in memory. *rename* gives nets other names (to try other
    naming styles on the same copper)."""
    parts, tracks = layout(extra_mm, pitch_mm)
    return build(parts, tracks, VALUES, rename=rename)


def build(parts, tracks, values: dict[str, str], *, pad_mm: float = 0.3,
          rename: dict[str, str] | None = None) -> DesignBuilder:
    """A board in memory from a :func:`layout`."""
    name = (lambda n: (rename or {}).get(n, n))
    b = DesignBuilder(stackup=four_layer_stackup())
    for des, pads in parts.items():
        ci = len(b.components)
        b.components.append(RawPcbComponent(
            designator=des, center=Pt2D(pads[0][2], pads[0][3]), rotation_deg=0.0,
            layer_name="TOP", footprint="TEST", parameters={"Value": values[des]}))
        for pin, net, x, y in pads:
            b.pads.append(RawPad(
                center=Pt2D(x, y), width_mm=pad_mm, height_mm=pad_mm, hole_mm=0.0, shape=2,
                rotation_deg=0.0, layer_id=1, net_index=b.net(name(net)), designator=pin,
                component_index=ci, is_through_hole=False, is_smt=True))
    for net, a, c in tracks:
        b.track(name(net), a, c, width=WIDTH_MM)
    return b


def _n(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


def write_kicad(folder: Path, extra_mm: dict[str, float] | None = None,
                name: str = "ddr3_flyby") -> Path:
    """Write the board as ``<name>.kicad_pcb`` (and its ``.kicad_pro``, with
    net classes DDR3_BYTE0, DDR3_BYTE1, DDR3_ADDR and DDR3_CLK) in *folder*;
    returns the board's path."""
    parts, tracks = layout(extra_mm)
    return write_board(folder, name, parts, tracks, VALUES, {
        "DDR3_BYTE0": ["DDR3_DQ[0-7]", "DDR3_DM0", "DDR3_DQS0_*"],
        "DDR3_BYTE1": ["DDR3_DQ[89]", "DDR3_DQ1[0-5]", "DDR3_DM1", "DDR3_DQS1_*"],
        "DDR3_CLK": ["DDR3_CK_*"], "DDR3_ADDR": list(ACA)})


def write_board(folder: Path, name: str, parts, tracks, values: dict[str, str],
                classes: dict[str, list[str]], pad_mm: float = 0.3) -> Path:
    """Write a :func:`layout` as a KiCad board and its project file."""
    nets = [n for pads in parts.values() for _p, n, _x, _y in pads]
    nets = ["GND", *dict.fromkeys(nets)]
    no = {n: i for i, n in enumerate(nets, 1)}
    x0, y0 = 100.0, 100.0
    cu, prepreg, core = 0.035, 0.1, 1.2

    def ply(pname: str, kind: str, t: float, dk: float | None = None) -> str:
        extra = f' (material "FR4") (epsilon_r {dk}) (loss_tangent 0.02)' if dk else ""
        return f'    (layer "{pname}" (type "{kind}") (thickness {t}){extra})'
    out = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
           f"  (general (thickness {_n(4 * cu + 2 * prepreg + core)}))",
           "  (layers", '    (0 "F.Cu" signal)', '    (1 "In1.Cu" power)',
           '    (2 "In2.Cu" power)', '    (31 "B.Cu" signal)', '    (44 "Edge.Cuts" user)',
           '    (49 "F.Fab" user)', "  )",
           "  (setup (stackup",
           ply("F.Cu", "copper", cu), ply("dielectric 1", "prepreg", prepreg, 4.2),
           ply("In1.Cu", "copper", cu), ply("dielectric 2", "core", core, 4.2),
           ply("In2.Cu", "copper", cu), ply("dielectric 3", "prepreg", prepreg, 4.2),
           ply("B.Cu", "copper", cu), "  ) (pad_to_mask_clearance 0))",
           '  (net 0 "")', *(f'  (net {i} "{n}")' for n, i in no.items())]
    for des, pads in parts.items():
        px, py = pads[0][2], pads[0][3]
        out.append(f'  (footprint "ddr:{des}" (layer "F.Cu") (at {_n(x0 + px)} {_n(y0 + py)})')
        out.append(f'    (property "Reference" "{des}" (at 0 -1 0) (layer "F.Fab"))')
        out.append(f'    (property "Value" "{values[des]}" (at 0 1 0) (layer "F.Fab"))')
        out.append("    (attr smd)")
        for pin, net, x, y in pads:
            out.append(f'    (pad "{pin}" smd rect (at {_n(x - px)} {_n(y - py)}) '
                       f'(size {pad_mm} {pad_mm}) (layers "F.Cu") (net {no[net]} "{net}"))')
        out.append("  )")
    w = max(x for pads in parts.values() for _p, _n2, x, _y in pads) + 5
    out.append(f"  (gr_rect (start {_n(x0 - 5)} {_n(y0 - 5)}) (end {_n(x0 + w)} {_n(y0 + 70)}) "
               '(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts"))')
    for net, a, c in tracks:
        out.append(f"  (segment (start {_n(x0 + a[0])} {_n(y0 + a[1])}) (end {_n(x0 + c[0])} "
                   f'{_n(y0 + c[1])}) (width {WIDTH_MM}) (layer "F.Cu") (net {no[net]}))')
    board = Path(folder) / f"{name}.kicad_pcb"
    board.write_text("\n".join([*out, ")", ""]), encoding="utf-8")
    pro = {"net_settings": {
        "classes": [{"name": "Default"}, *({"name": c} for c in classes)],
        "netclass_patterns": [{"netclass": c, "pattern": p}
                              for c, pats in classes.items() for p in pats]}}
    board.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2), encoding="utf-8")
    return board
