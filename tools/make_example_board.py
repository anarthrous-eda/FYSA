"""Write the demo board (ExampleDesigns/Demo_Board): a small KiCad board that
gives every analysis something to work on, and the setup it opens with.

The board is made up. It has not been built or measured, so it shows what FYSA
reports, not how accurate it is; the FR4 microstrip example is the one with
measurements.

* Four layers, 80 x 50 mm: signals / GND / +3V3 / signals.
* U1, a microcontroller, drives an SPI bus into U2, a converter. SPI_SCK has a
  series resistor; SPI_MOSI has none, so the two show the difference it makes.
  SPI_CS changes layer and back, which gives a return-path finding.
* U3, an amplifier, feeds the converter's input through a filter (R1, C1). That
  trace, AIN, runs close beside SPI_SCK: the victim.
* LINK_P / LINK_N is an LVDS pair from U1 to the connector J2.
* STEPPED runs on its own from J4 to J5 on the top layer and changes width three
  times, ending as wide as it started: 50, 70, 60 and 50 ohm.
* U4 makes +3V3 from +5V, with decoupling capacitors, for the supply path.

The net classes in the .kicad_pro carry the target impedances. The setup is
Demo_Board.example.fysa, which FYSA starts from when the board has no .fysa of
its own yet (fysa/project_file.py). The part bodies are plain STEP boxes.

Run from the repository root: ``uv run python tools/make_example_board.py``.
"""
from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from shapely.geometry import Point, box
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from fysa.project_file import EXAMPLE_SETUP_SUFFIX, PinRole, ProjectFile  # noqa: E402

NAME = "Demo_Board"
OUT = REPO / "ExampleDesigns" / NAME
X0, Y0 = 100.0, 100.0                  # the board's top left corner on the sheet
BW, BH = 80.0, 50.0
CU, PREPREG, CORE, MASK = 0.035, 0.12, 1.2, 0.01
W50 = 0.2                              # 50 ohm over the 0.12 mm prepreg
# STEPPED's widths, for about 50, 70, 60 and 50 ohm, and the length of each. Longer than
# the TDR's 35 ps edge blurs, so each shows as a level of its own.
STEPS, STEP_MM = (0.19, 0.08, 0.125, 0.19), 12.0
W_PAIR, GAP_PAIR = 0.15, 0.17          # 100 ohm differential
W_POWER = 0.5
VIA, DRILL, ANTIPAD = 0.6, 0.3, 0.25
VICTIM_GAP = 0.2                       # AIN beside SPI_SCK
NETS = ("GND", "+5V", "+3V3", "SPI_SCK_R", "SPI_SCK", "SPI_MOSI", "SPI_MISO", "SPI_CS",
        "SENSE", "AMP_OUT", "AIN", "LINK_P", "LINK_N", "STEPPED")
NET_NO = {n: i for i, n in enumerate(NETS, 1)}
CLASSES = {"SPI_50Z": ["SPI_*"], "LVDS_100Z_DIFF": ["LINK_*"], "ANALOG": ["SENSE", "AMP_OUT", "AIN"]}


def uid(*parts) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "fysa-demo-board/" + "/".join(map(str, parts))))


def n(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


@dataclass
class Part:
    ref: str
    value: str
    x: float
    y: float
    body: tuple[float, float, float]
    #: (number, net, x, y, width, height), from the part's centre
    pads: list[tuple[str, str, float, float, float, float]]
    description: str = ""


@dataclass
class Board:
    parts: list[Part] = field(default_factory=list)
    tracks: list[str] = field(default_factory=list)
    vias: list[tuple[float, float, str]] = field(default_factory=list)

    def track(self, net: str, points, width: float = W50, layer: str = "F.Cu") -> None:
        for a, b in zip(points, points[1:], strict=False):
            self.tracks.append(
                f"  (segment (start {n(X0 + a[0])} {n(Y0 + a[1])}) (end {n(X0 + b[0])} "
                f'{n(Y0 + b[1])}) (width {n(width)}) (layer "{layer}") (net {NET_NO[net]}) '
                f'(uuid "{uid("track", len(self.tracks))}"))')

    def via(self, net: str, x: float, y: float) -> None:
        self.vias.append((x, y, net))

    def to_plane(self, net: str, x: float, y: float, dx: float, dy: float) -> None:
        """A pad's short track and via to its plane."""
        self.track(net, [(x, y), (x + dx, y + dy)], 0.3)
        self.via(net, x + dx, y + dy)


def chip(ref: str, value: str, x: float, y: float, a: str, b: str, *, upright: bool) -> Part:
    """An 0603 resistor or capacitor."""
    d = 0.75
    pads = [("1", a, 0.0, -d, 0.9, 0.8), ("2", b, 0.0, d, 0.9, 0.8)] if upright else \
        [("1", a, -d, 0.0, 0.8, 0.9), ("2", b, d, 0.0, 0.8, 0.9)]
    return Part(ref, value, x, y, (0.8, 1.6, 0.5) if upright else (1.6, 0.8, 0.5), pads)


def design() -> Board:
    b = Board()
    side = (1.4, 0.6)
    b.parts += [
        Part("J1", "5 V in", 4.0, 25.0, (4.0, 8.0, 5.0),
             [("1", "+5V", 0, -2, 1.6, 1.6), ("2", "GND", 0, 2, 1.6, 1.6)]),
        Part("U4", "AP2112K-3.3", 12.0, 24.0, (2.4, 3.4, 1.1),
             [("1", "+5V", -1.8, -1, 1.2, 0.7), ("2", "GND", -1.8, 1, 1.2, 0.7),
              ("5", "+3V3", 1.8, 0, 1.2, 0.7)], "3.3 V regulator"),
        Part("U1", "Microcontroller", 26.0, 25.0, (8.6, 8.6, 1.2),
             [("1", "SPI_SCK_R", 5, -4, *side), ("2", "SPI_MOSI", 5, -2, *side),
              ("3", "SPI_MISO", 5, 0, *side), ("4", "SPI_CS", 5, 2, *side),
              ("5", "+3V3", -5, -3, *side), ("6", "GND", -5, -1, *side),
              ("7", "+3V3", -5, 1, *side), ("8", "GND", -5, 3, *side),
              ("9", "LINK_P", -0.4, 5, 0.35, 1.4), ("10", "LINK_N", 0.4, 5, 0.35, 1.4)]),
        Part("U2", "Converter", 66.0, 22.0, (8.6, 12.6, 1.2),
             [("1", "AIN", -5, -5, *side), ("2", "GND", -5, -3, *side),
              ("3", "SPI_SCK", -5, -1, *side), ("4", "SPI_MOSI", -5, 1, *side),
              ("5", "SPI_MISO", -5, 3, *side), ("6", "SPI_CS", -5, 5, *side),
              ("7", "+3V3", 5, -2, *side), ("8", "GND", 5, 2, *side)]),
        Part("U3", "Amplifier", 32.0, 9.0, (3.0, 3.6, 1.0),
             [("1", "SENSE", -2.3, -1, 1.2, 0.5), ("2", "GND", -2.3, 1, 1.2, 0.5),
              ("3", "AMP_OUT", 2.3, 1, 1.2, 0.5), ("4", "AMP_OUT", 2.3, 0, 1.2, 0.5),
              ("5", "+3V3", 2.3, -1, 1.2, 0.5)]),
        Part("J3", "Sensor", 20.0, 9.0, (3.0, 7.0, 4.0),
             [("1", "SENSE", 0, -1, 1.4, 1.2), ("2", "GND", 0, 1.5, 1.4, 1.2)]),
        Part("J2", "LVDS link", 76.0, 40.0, (3.0, 7.0, 4.0),
             [("1", "LINK_N", -1, -0.4, 1.4, 0.35), ("2", "LINK_P", -1, 0.4, 1.4, 0.35),
              ("3", "GND", -1, 2.4, 1.4, 0.8), ("4", "GND", -1, -2.4, 1.4, 0.8)]),
        Part("J4", "Test pad", 10.0, 45.5, (2.0, 2.0, 1.0), [("1", "STEPPED", 0, 0, 1.4, 0.6)]),
        Part("J5", "Test pad", 10.0 + len(STEPS) * STEP_MM, 45.5, (2.0, 2.0, 1.0),
             [("1", "STEPPED", 0, 0, 1.4, 0.6)]),
        chip("R2", "33", 34.0, 21.0, "SPI_SCK_R", "SPI_SCK", upright=False),
        chip("R1", "1k", 38.0, 12.0, "AMP_OUT", "AIN", upright=True),
        chip("C1", "1nF", 58.0, 16.25, "GND", "AIN", upright=True),
        chip("C2", "100nF", 17.5, 22.75, "+3V3", "GND", upright=True),
        chip("C3", "100nF", 73.5, 22.0, "+3V3", "GND", upright=True),
        chip("C4", "100nF", 37.5, 6.5, "+3V3", "GND", upright=True),
        chip("C5", "10uF", 8.0, 29.0, "+5V", "GND", upright=True),
        chip("C6", "10uF", 14.5, 29.0, "+3V3", "GND", upright=True)]

    # Power: +5V on the top side, +3V3 and GND through vias to their planes.
    b.track("+5V", [(4, 23), (10.2, 23)], W_POWER)
    b.track("+5V", [(8, 23), (8, 28.25)], W_POWER)
    for net, x, y, dx, dy in (
            ("GND", 4, 27, 2, 0), ("GND", 10.2, 25, 0, 1.2), ("+3V3", 13.8, 24, 1.2, 0),
            ("+3V3", 21, 22, 0, -1.2), ("GND", 21, 24, -1.4, 0), ("+3V3", 21, 26, -1.4, 0),
            ("GND", 21, 28, 0, 1.2), ("GND", 61, 19, 1.5, 0), ("+3V3", 71, 20, 0, -1.2),
            ("GND", 71, 24, 0, 1.2), ("GND", 29.7, 10, 0, 1.2), ("+3V3", 34.3, 8, 0, -1.2),
            ("GND", 20, 10.5, 0, 1.6), ("GND", 75, 42.4, 0, 1.2), ("GND", 75, 37.6, 0, -1.2),
            ("GND", 58, 15.5, 0, -1.2), ("+3V3", 17.5, 22, 0, -1.2), ("GND", 17.5, 23.5, 0, 1.2),
            ("+3V3", 73.5, 21.25, 0, -1.2), ("GND", 73.5, 22.75, 0, 1.2),
            ("+3V3", 37.5, 5.75, 0, -1.2), ("GND", 37.5, 7.25, 0, 1.2),
            ("GND", 8, 29.75, 0, 1.2), ("+3V3", 14.5, 28.25, 0, -1.2),
            ("GND", 14.5, 29.75, 0, 1.2)):
        b.to_plane(net, x, y, dx, dy)

    # The SPI bus.
    b.track("SPI_SCK_R", [(31, 21), (33.25, 21)])
    b.track("SPI_SCK", [(34.75, 21), (61, 21)])
    b.track("SPI_MOSI", [(31, 23), (61, 23)])
    b.track("SPI_MISO", [(31, 25), (61, 25)])
    b.track("SPI_CS", [(31, 27), (40, 27)])
    b.via("SPI_CS", 40, 27)
    b.track("SPI_CS", [(40, 27), (52, 27)], layer="B.Cu")
    b.via("SPI_CS", 52, 27)
    b.track("SPI_CS", [(52, 27), (61, 27)])

    # The sensor's signal: amplifier, filter, then beside SPI_SCK.
    y = 21 - W50 - VICTIM_GAP
    b.track("SENSE", [(20, 8), (29.7, 8)])
    b.track("AMP_OUT", [(34.3, 9), (34.3, 10), (36.75, 10), (38, 11.25)])
    b.track("AIN", [(38, 12.75), (38, y - 1), (39, y), (55, y), (56, y - 1), (56, 18),
                    (57, 17), (61, 17)])

    # The pair: down from U1, one bend, along to J2.
    h = (W_PAIR + GAP_PAIR) / 2
    x = 26.0
    b.track("LINK_P", [(25.6, 30), (25.6, 31), (x - h, 31.4), (x - h, 39), (x + 1 - h * 0.17, 40 + h),
                       (73.4, 40 + h), (73.8, 40.4), (75, 40.4)], W_PAIR)
    b.track("LINK_N", [(26.4, 30), (26.4, 31), (x + h, 31.4), (x + h, 39 - h * 0.83), (x + 1 + h, 40 - h),
                       (73.4, 40 - h), (73.8, 39.6), (75, 39.6)], W_PAIR)

    # Straight and on one layer: only the width changes.
    for i, w in enumerate(STEPS):
        b.track("STEPPED", [(10 + i * STEP_MM, 45.5), (10 + (i + 1) * STEP_MM, 45.5)], w)
    return b


# --- the plane's copper ---------------------------------------------------------------

def one_ring(poly) -> list[tuple[float, float]]:
    """*poly* as a single outline, each hole joined to the outside by a slit of
    no width: how KiCad stores a filled zone."""
    ring = list(poly.exterior.coords)[:-1]
    for hole in sorted(poly.interiors, key=lambda r: min(p[0] for p in r.coords)):
        pts = list(hole.coords)[:-1]
        k = min(range(len(pts)), key=lambda i: pts[i])
        pts = pts[k:] + pts[:k]
        hx, hy = pts[0]
        best = None
        for i, a in enumerate(ring):
            c = ring[(i + 1) % len(ring)]
            if a[1] == c[1] or not min(a[1], c[1]) <= hy <= max(a[1], c[1]):
                continue
            x = a[0] + (hy - a[1]) * (c[0] - a[0]) / (c[1] - a[1])
            if x < hx and (best is None or x > best[1]):
                best = (i, x)
        assert best is not None
        i, x = best
        ring[i + 1:i + 1] = [(x, hy), *pts, pts[0], (x, hy)]
    return ring


def zone(net: str, layer: str, vias) -> str:
    e = 0.5
    plane = box(e, e, BW - e, BH - e).difference(unary_union(
        [Point(x, y).buffer(VIA / 2 + ANTIPAD, 8) for x, y, vn in vias if vn != net]))
    assert plane.geom_type == "Polygon"
    pts = " ".join(f"(xy {n(X0 + x)} {n(Y0 + y)})" for x, y in one_ring(plane))
    corners = " ".join(f"(xy {n(X0 + x)} {n(Y0 + y)})"
                       for x, y in ((e, e), (BW - e, e), (BW - e, BH - e), (e, BH - e)))
    return (f'  (zone (net {NET_NO[net]}) (net_name "{net}") (layer "{layer}") '
            f'(uuid "{uid("zone", net)}") (hatch edge 0.5) (connect_pads yes (clearance '
            f"{ANTIPAD})) (min_thickness 0.2) (fill yes (thermal_gap 0.5) "
            f"(thermal_bridge_width 0.5)) (polygon (pts {corners})) "
            f'(filled_polygon (layer "{layer}") (pts {pts})))')


# --- files ----------------------------------------------------------------------------

def footprint(p: Part) -> str:
    font = "(effects (font (size 1 1) (thickness 0.15)))"
    w, h, _ = p.body
    top = max([h / 2, *(-y + ph / 2 for _n, _t, _x, y, _w, ph in p.pads)]) + 0.9
    out = [f'  (footprint "{NAME}:{p.ref}" (layer "F.Cu") (uuid "{uid(p.ref)}") '
           f"(at {n(X0 + p.x)} {n(Y0 + p.y)})",
           f'    (property "Reference" "{p.ref}" (at 0 {n(-top)} 0) (layer "F.SilkS") '
           f'(uuid "{uid(p.ref, "ref")}") {font})',
           f'    (property "Value" "{p.value}" (at 0 {n(top)} 0) (layer "F.Fab") '
           f'(uuid "{uid(p.ref, "value")}") {font})']
    if p.description:
        out.append(f'    (property "Description" "{p.description}" (at 0 0 0) (layer "F.Fab") '
                   f'(hide yes) (uuid "{uid(p.ref, "desc")}") {font})')
    out.append("    (attr smd)")
    out.append(f'    (fp_rect (start {n(-w / 2)} {n(-h / 2)}) (end {n(w / 2)} {n(h / 2)}) '
               f'(stroke (width 0.1) (type solid)) (fill none) (layer "F.Fab") '
               f'(uuid "{uid(p.ref, "body")}"))')
    if len(p.pads) > 2:
        out.append(f"    (fp_line (start {n(-w / 2)} {n(-h / 2)}) (end {n(w / 2)} {n(-h / 2)}) "
                   f'(stroke (width 0.15) (type solid)) (layer "F.SilkS") '
                   f'(uuid "{uid(p.ref, "silk")}"))')
    for num, net, x, y, pw, ph in p.pads:
        out.append(f'    (pad "{num}" smd rect (at {n(x)} {n(y)}) (size {n(pw)} {n(ph)}) '
                   f'(layers "F.Cu" "F.Paste" "F.Mask") (net {NET_NO[net]} "{net}") '
                   f'(uuid "{uid(p.ref, "pad", num)}"))')
    out.append(f'    (model "${{KIPRJMOD}}/3dmodels/{model_name(p)}" (offset (xyz 0 0 0)) '
               "(scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))")
    return "\n".join([*out, "  )"])


def model_name(p: Part) -> str:
    kind = {"R": "resistor", "C": "capacitor", "J": "connector", "U": "ic"}[p.ref[0]]
    return f"{kind}_" + "x".join(n(v) for v in p.body) + "mm.step"


COLOURS = {"R": (0.10, 0.10, 0.12), "C": (0.72, 0.56, 0.38), "J": (0.85, 0.85, 0.80),
           "U": (0.16, 0.16, 0.17)}


def step_box(w: float, d: float, h: float, rgb: tuple[float, float, float]) -> str:
    """A box standing on z = 0, as an AP214 STEP file with one colour."""
    lines: list[str] = []

    def add(text: str) -> int:
        lines.append(f"#{len(lines) + 1}={text};")
        return len(lines)

    def point(p) -> int:
        return add(f"CARTESIAN_POINT('',({','.join(f'{v:.6f}' for v in p)}))")

    def direction(v) -> int:
        return add(f"DIRECTION('',({','.join(f'{c:.6f}' for c in v)}))")

    def axis(p, z, x) -> int:
        return add(f"AXIS2_PLACEMENT_3D('',#{point(p)},#{direction(z)},#{direction(x)})")

    app = add("APPLICATION_CONTEXT('automotive design')")
    add("APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',"
        f"2000,#{app})")
    pc = add(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
    dc = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
    prod = add(f"PRODUCT('body','body','',(#{pc}))")
    form = add(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
    pdef = add(f"PRODUCT_DEFINITION('design','',#{form},#{dc})")
    shape = add(f"PRODUCT_DEFINITION_SHAPE('','',#{pdef})")
    mm = add("( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    rad = add("( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
    sr = add("( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )")
    unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),#{mm},"
              "'distance_accuracy_value','confusion accuracy')")
    ctx = add("( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
              f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc})) "
              f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{mm},#{rad},#{sr})) "
              "REPRESENTATION_CONTEXT('Context #1','3D Context with UNIT and UNCERTAINTY') )")
    corners = [(sx * w / 2, sy * d / 2, z) for z in (0.0, h)
               for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    vertex = [add(f"VERTEX_POINT('',#{point(c)})") for c in corners]
    edges: dict[tuple[int, int], int] = {}

    def edge(i: int, j: int) -> int:
        a, b = min(i, j), max(i, j)
        if (a, b) not in edges:
            v = [q - p for p, q in zip(corners[a], corners[b], strict=True)]
            size = sum(c * c for c in v) ** 0.5
            vec = add(f"VECTOR('',#{direction([c / size for c in v])},1.)")
            line = add(f"LINE('',#{point(corners[a])},#{vec})")
            edges[a, b] = add(f"EDGE_CURVE('',#{vertex[a]},#{vertex[b]},#{line},.T.)")
        return add(f"ORIENTED_EDGE('',*,*,#{edges[a, b]},{'.T.' if i < j else '.F.'})")

    faces = []
    # Each face's corners run anticlockwise seen from outside.
    for loop, normal, ref in (
            ((0, 3, 2, 1), (0, 0, -1), (1, 0, 0)), ((4, 5, 6, 7), (0, 0, 1), (1, 0, 0)),
            ((0, 1, 5, 4), (0, -1, 0), (1, 0, 0)), ((1, 2, 6, 5), (1, 0, 0), (0, 1, 0)),
            ((2, 3, 7, 6), (0, 1, 0), (1, 0, 0)), ((3, 0, 4, 7), (-1, 0, 0), (0, 1, 0))):
        ring = [edge(a, b) for a, b in zip(loop, loop[1:] + loop[:1], strict=True)]
        wire = add(f"EDGE_LOOP('',({','.join(f'#{r}' for r in ring)}))")
        bound = add(f"FACE_OUTER_BOUND('',#{wire},.T.)")
        plane = add(f"PLANE('',#{axis(corners[loop[0]], normal, ref)})")
        faces.append(add(f"ADVANCED_FACE('',(#{bound}),#{plane},.T.)"))
    shell = add(f"CLOSED_SHELL('',({','.join(f'#{f}' for f in faces)}))")
    solid = add(f"MANIFOLD_SOLID_BREP('body',#{shell})")
    rep = add(f"ADVANCED_BREP_SHAPE_REPRESENTATION('body',(#{solid},"
              f"#{axis((0, 0, 0), (0, 0, 1), (1, 0, 0))}),#{ctx})")
    add(f"SHAPE_DEFINITION_REPRESENTATION(#{shape},#{rep})")
    col = add(f"COLOUR_RGB('',{rgb[0]:.3f},{rgb[1]:.3f},{rgb[2]:.3f})")
    fill = add(f"FILL_AREA_STYLE('',(#{add(f'FILL_AREA_STYLE_COLOUR({chr(39) * 2},#{col})')}))")
    side = add(f"SURFACE_SIDE_STYLE('',(#{add(f'SURFACE_STYLE_FILL_AREA(#{fill})')}))")
    style = add(f"PRESENTATION_STYLE_ASSIGNMENT((#{add(f'SURFACE_STYLE_USAGE(.BOTH.,#{side})')}))")
    item = add(f"STYLED_ITEM('',(#{style}),#{solid})")
    add(f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#{item}),#{ctx})")
    return "\n".join([
        "ISO-10303-21;", "HEADER;", "FILE_DESCRIPTION(('Part body (a box), FYSA demo board'),'2;1');",
        "FILE_NAME('body.step','2026-12-24T00:00:00',(''),(''),"
        "'tools/make_example_board.py','FYSA','');",
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));", "ENDSEC;", "DATA;",
        *lines, "ENDSEC;", "END-ISO-10303-21;", ""])


def pcb(b: Board) -> str:
    def ply(name: str, kind: str, t: float, dk: float | None = None, df: float = 0.0,
            material: str = "") -> str:
        extra = f' (material "{material}") (epsilon_r {dk}) (loss_tangent {df})' if dk else ""
        return f'    (layer "{name}" (type "{kind}") (thickness {t}){extra})'
    out = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
           f"  (general (thickness {n(4 * CU + 2 * PREPREG + CORE + 2 * MASK)}) "
           "(legacy_teardrops no))",
           '  (paper "A4")',
           '  (title_block (title "FYSA demo board") (comment 1 "Made up to show each analysis; '
           'not built or measured"))',
           "  (layers", '    (0 "F.Cu" signal)', '    (1 "In1.Cu" power)', '    (2 "In2.Cu" power)',
           '    (31 "B.Cu" signal)', '    (34 "B.Paste" user)', '    (35 "F.Paste" user)',
           '    (36 "B.SilkS" user "B.Silkscreen")', '    (37 "F.SilkS" user "F.Silkscreen")',
           '    (38 "B.Mask" user)', '    (39 "F.Mask" user)', '    (44 "Edge.Cuts" user)',
           '    (49 "F.Fab" user)', "  )",
           "  (setup (stackup",
           ply("F.Mask", "Top Solder Mask", MASK, 3.5, 0.02, "Solder mask"),
           ply("F.Cu", "copper", CU),
           ply("dielectric 1", "prepreg", PREPREG, 4.2, 0.015, "FR4"),
           ply("In1.Cu", "copper", CU),
           ply("dielectric 2", "core", CORE, 4.4, 0.015, "FR4"),
           ply("In2.Cu", "copper", CU),
           ply("dielectric 3", "prepreg", PREPREG, 4.2, 0.015, "FR4"),
           ply("B.Cu", "copper", CU),
           ply("B.Mask", "Bottom Solder Mask", MASK, 3.5, 0.02, "Solder mask"),
           "  ) (pad_to_mask_clearance 0))",
           '  (net 0 "")', *(f'  (net {i} "{net}")' for net, i in NET_NO.items())]
    out += [footprint(p) for p in b.parts]
    out.append(f"  (gr_rect (start {n(X0)} {n(Y0)}) (end {n(X0 + BW)} {n(Y0 + BH)}) "
               '(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
               f'(uuid "{uid("edge")}"))')
    out += b.tracks
    out += [f"  (via (at {n(X0 + x)} {n(Y0 + y)}) (size {VIA}) (drill {DRILL}) "
            f'(layers "F.Cu" "B.Cu") (net {NET_NO[net]}) (uuid "{uid("via", i)}"))'
            for i, (x, y, net) in enumerate(b.vias)]
    out += [zone("GND", "In1.Cu", b.vias), zone("+3V3", "In2.Cu", b.vias)]
    return "\n".join([*out, ")", ""])


def kicad_pro() -> dict:
    def cls(name: str) -> dict:
        w, gap = (W_PAIR, GAP_PAIR) if "DIFF" in name else (W50, 0.25)
        return {"name": name, "clearance": 0.15, "track_width": w, "via_diameter": VIA,
                "via_drill": DRILL, "diff_pair_width": W_PAIR, "diff_pair_gap": gap}
    return {"board": {"design_settings": {"defaults": {}}},
            "meta": {"filename": f"{NAME}.kicad_pro", "version": 1},
            "net_settings": {
                "classes": [cls(c) for c in ("Default", *CLASSES)], "meta": {"version": 3},
                "netclass_patterns": [{"netclass": c, "pattern": p}
                                      for c, pats in CLASSES.items() for p in pats]}}


def setup() -> ProjectFile:
    roles = [("U1", "1", "driver"), ("U1", "2", "driver"), ("U1", "4", "driver"),
             ("U2", "5", "driver"), ("U2", "3", "receiver"), ("U2", "4", "receiver"),
             ("U2", "6", "receiver"), ("U1", "3", "receiver"),
             ("U3", "3", "driver"), ("U2", "1", "receiver"),
             ("U1", "9", "driver"), ("U1", "10", "driver"),
             ("J2", "1", "receiver"), ("J2", "2", "receiver")]
    return ProjectFile(
        design_path=str(OUT / f"{NAME}.kicad_pcb"), source_kind="kicad",
        net_tags={"SPI_SCK": "aggressor", "SPI_MOSI": "aggressor", "SPI_MISO": "aggressor",
                  "SPI_CS": "aggressor", "AIN": "victim"},
        pin_roles=[PinRole(*r) for r in roles],
        # Strong, fast outputs: SPI_MOSI overshoots, SPI_SCK's resistor stops it.
        models={"parts": {"U1": {"rise_s": 0.4e-9}, "U2": {"rise_s": 1e-9}},
                "pins": {f"U1.{p}": {"r": 18.0, "role": "driver"} for p in ("1", "2")}})


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    b = design()
    write(OUT / f"{NAME}.kicad_pcb", pcb(b))
    write(OUT / f"{NAME}.kicad_pro", json.dumps(kicad_pro(), indent=2) + "\n")
    for p in b.parts:
        write(OUT / "3dmodels" / model_name(p), step_box(*p.body, COLOURS[p.ref[0]]))
    target = OUT / f"{NAME}{EXAMPLE_SETUP_SUFFIX}"
    write(target, json.dumps(setup().to_dict(OUT), indent=2) + "\n")


if __name__ == "__main__":
    main()
