"""Schematic layout and routing on the drawing users get from Open in SI Lab."""
import gc
import weakref
from itertools import combinations, pairwise

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication

from fysa.board import load_board
from fysa.cli_sim import _attach_copper
from fysa.prelayout.from_board import topology_from_net, topology_from_pair, topology_from_selection
from fysa.prelayout.templates import multidrop
from fysa.prelayout.topology import Topology, auto_layout
from fysa.project_file import load_beside
from fysa.viewer.prelayout import schematic
from fysa.viewer.prelayout.schematic import SchematicScene, render_png

from .conftest import REPO


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _points(wire):
    path = wire.path()
    return [(path.elementAt(i).x, path.elementAt(i).y) for i in range(path.elementCount())]


def _check_routes(scene, *, crossings=False):
    """Check actual Qt geometry independently of the routing algorithm."""
    for wire in scene.wires:
        points = _points(wire)
        if not crossings:
            assert not wire.crossings
        for pt, ref in ((points[0], wire.a), (points[-1], wire.b)):
            bid, pin = ref.split(".", 1)
            assert pt == scene.blocks[bid].pin_scene_pos(pin).toTuple()
        for (x, y), (u, v) in pairwise(points):
            assert (x == u) != (y == v)
            stroke = QRectF(x, y, u - x, v - y).normalized().adjusted(-2, -2, 2, 2)
            for name, item in scene.blocks.items():
                if name not in (wire.a.split(".")[0], wire.b.split(".")[0]):
                    assert not item.sceneBoundingRect().intersects(stroke), (name, wire.a, wire.b)
    for one, two in combinations(scene.wires, 2):
        if {one.a, one.b} & {two.a, two.b}:
            continue
        for a, b in pairwise(_points(one)):
            for c, d in pairwise(_points(two)):
                for i in (0, 1):
                    if a[i] == b[i] == c[i] == d[i]:
                        s, e = sorted((a[1 - i], b[1 - i]))
                        f, g = sorted((c[1 - i], d[1 - i]))
                        assert e < f or g < s, (a, b, c, d)


@pytest.fixture(scope="module")
def demo():
    design = REPO / "ExampleDesigns" / "Demo_Board" / "Demo_Board.kicad_pcb"
    project = load_beside(design)
    board = load_board(design)
    board.set_stackup_overrides(project.stackup_overrides)
    _attach_copper(board)
    return board, project


def test_spi_cs_and_opposite_direction_aggressor(app, tmp_path, demo):
    topo = topology_from_selection(*demo, ["SPI_CS"], aggressors=3, pads=False)
    assert sum(b.type == "coupled" for b in topo.blocks) >= 2
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene)
    # The MISO receiver and driver face left while CS travels to the right.
    assert scene.blocks["U1_3"].pin_scene_pos("in").x() > scene.blocks["U1_3"].pos().x()
    assert scene.blocks["U2_5"].pin_scene_pos("out").x() < scene.blocks["U2_5"].pos().x()
    for w in scene.wires:
        expected = "SPI_MISO" if any(ref.endswith(("a1", "b1")) for ref in (w.a, w.b)) else "SPI_CS"
        assert expected in w.toolTip()
    assert "SPI_MISO" in scene.blocks["U2_5"].toolTip()
    # The first via starts at a, the returning barrel at b. Both symbols
    # retain the measured geometry and their electrical pin identities.
    down, up = sorted((i for i in scene.blocks.values() if i.block.type == "via"),
                      key=lambda i: i.pos().x())
    assert down.pin_scene_pos("a").x() < down.pin_scene_pos("b").x()
    assert up.pin_scene_pos("b").x() < up.pin_scene_pos("a").x()
    assert all(i.block.origin["geometry"]["antipad_source"] == "measured" for i in (down, up))
    original = scene.positions()
    connections = topo.wires.copy()
    topo.block("U2_5").pos = (800, -400)
    topo = Topology.load(topo.save(tmp_path / "moved.whatif"))
    assert topo.block("U2_5").pos == (800, -400)
    auto_layout(topo)
    scene.sync(topo)
    assert scene.positions() == original
    assert topo.wires == connections
    _check_routes(scene)


def test_sck_coupled_bundle_series_resistors_and_shunt(app, demo):
    topo = topology_from_net(*demo, "SPI_SCK", aggressors=3)
    assert any(b.type == "coupled" and b.p("n_lines") == 3 for b in topo.blocks)
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene)
    pos = scene.positions()
    assert pos["U1_1"][1] == pos["R2"][1] == pos["U2_3"][1]
    assert pos["C1"][1] != pos["R1"][1] == pos["U2_1"][1]


@pytest.mark.parametrize("net", ["SPI_SCK", "SPI_CS"])
def test_open_pad_stubs_do_not_reverse_or_obscure_through_paths(app, demo, net):
    topo = topology_from_selection(*demo, [net], aggressors=3, pads=True)
    stubs = {b.id for b in topo.blocks if b.origin.get("pad") and b.origin.get("stub")}
    assert stubs
    connections = topo.wires.copy()
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene)
    # An open pad sometimes appears in the middle of a chain of wires
    # sharing a node. Routing can never change which pin it is attached to.
    if net == "SPI_SCK":
        assert any(sum(f"{k}.a" in w for w in connections) == 2 for k in stubs)
    auto_layout(topo)
    scene.sync(topo)
    assert topo.wires == connections
    _check_routes(scene)


def test_differential_legs_do_not_look_like_a_junction(app, demo):
    topo = topology_from_pair(*demo, "LINK_P", "LINK_N")
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene)
    ends = {}
    for wire in scene.wires:
        assert not wire.crossings
        for pin, pt in ((wire.a, _points(wire)[0]), (wire.b, _points(wire)[-1])):
            if pin.endswith((".p", ".n")):
                ends[pin] = pt
    assert len(ends) == len(set(ends.values())) == 4
    assert not scene._dots and not scene._junctions


@pytest.mark.parametrize("dy", [-200, 200])
def test_pair_elbows_keep_their_pin_order_in_both_directions(app, dy):
    topo = Topology()
    topo.add_block("driver", (0, 0), {"diff": True}, "TX")
    topo.add_block("via", (400, dy), {"diff": True}, "V")
    topo.add_block("receiver", (800, 0), {"diff": True}, "RX")
    topo.connect("TX.out", "V.a")
    topo.connect("RX.in", "V.b")
    scene = SchematicScene()
    scene.sync(topo)
    assert len(scene.wires) == 4
    _check_routes(scene)
    original = {wire.a: _points(wire) for wire in scene.wires}
    topo.wires = [(b, a) for a, b in topo.physical_wires()]
    scene.sync(topo)
    _check_routes(scene)
    assert {wire.b: _points(wire)[::-1] for wire in scene.wires} == original


def test_manual_move_onto_unrelated_wire_and_back(app):
    topo = Topology()
    topo.add_block("driver", (0, 0), block_id="TX")
    topo.add_block("receiver", (800, 0), block_id="RX")
    obstacle = topo.add_block("tline", (400, 200), block_id="T")
    obstacle.origin["selected"] = True
    topo.connect("TX.out", "RX.in")
    scene = SchematicScene()
    scene.sync(topo)
    item = scene.blocks["T"]
    assert "picked on the board" in item.toolTip()
    assert len(_points(scene.wires[0])) == 2
    item.setPos(400, 0)
    _check_routes(scene)
    assert len(_points(scene.wires[0])) >= 6
    item.setPos(400, 200)
    assert len(_points(scene.wires[0])) == 2


def test_protect_horizontal_and_vertical_tracks(app):
    topo = Topology()
    for n, (x, y) in enumerate(((0, 0), (240, 0), (0, 200), (0, 400))):
        topo.add_block("driver", (x, y), block_id=f"TX{n}")
        topo.add_block("receiver", (1200 - x, 0 if not y else y + 400), block_id=f"RX{n}")
        topo.connect(f"TX{n}.out", f"RX{n}.in")
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene, crossings=True)
    assert len(_points(scene.wires[0])) > 2


def test_bus_keeps_dotted_connections_and_no_crossings(app):
    scene = SchematicScene()
    scene.sync(multidrop())
    _check_routes(scene)
    assert len(scene._junctions) == 3


def test_a_finished_schematic_goes_at_once_not_when_a_solver_thread_collects_it(app, monkeypatch):
    """A scene left to the garbage collector can be deleted on a worker
    thread, which leaves its Qt timer running and crashes the program."""
    gc.collect()
    gc.disable()
    try:
        scene = SchematicScene()
        scene.sync(multidrop())
        scene.sync(multidrop())
        gone = weakref.ref(scene)
        del scene
        assert gone() is None
        drawn = []
        monkeypatch.setattr(schematic, "SchematicScene",
                            lambda: drawn.append(weakref.ref(s := SchematicScene())) or s)
        assert render_png(multidrop())                       # a report's drawing
        assert len(drawn) == 1 and drawn[0]() is None
    finally:
        gc.enable()


def test_bus_and_victim_draw_without_crossings(app, demo):
    """The lines keep the board's order, and the shunt's ground stays clear of
    the victim's wire."""
    topo = topology_from_selection(*demo, ["SPI_CS", "SPI_MISO", "SPI_MOSI", "SPI_SCK", "AIN"])
    scene = SchematicScene()
    scene.sync(topo)
    _check_routes(scene)


EIGHT = ["SPI_CS", "AIN", "LINK_N", "LINK_P", "SPI_MISO", "SPI_MOSI", "SPI_SCK", "STEPPED"]


@pytest.fixture(scope="module")
def eight(app, demo):
    topo = topology_from_selection(*demo, EIGHT, pairs=[("LINK_P", "LINK_N")])
    scene = SchematicScene()
    scene.sync(topo)
    return topo, scene


def _between_sections(topo, scene):
    return [w for w in scene.wires if all(
        topo.block(r.partition(".")[0]).type == "coupled" for r in (w.a, w.b))]


def test_shared_conductors_run_straight_between_coupled_sections(eight):
    topo, scene = eight
    _check_routes(scene)
    wires = _between_sections(topo, scene)
    assert len(wires) >= 18
    assert all(len(_points(w)) == 2 for w in wires), [(w.a, w.b) for w in wires]
    # A ground symbol tucks in beside the part it belongs to.
    boxes = [i.sceneBoundingRect() for i in scene.blocks.values() if i.block.type != "ground"]
    assert not any(a.intersects(b) for a, b in combinations(boxes, 2))


def test_board_nets_are_named_on_the_drawing(eight):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetricsF

    topo, scene = eight
    metrics = QFontMetricsF(schematic._net_font())
    no_fonts = metrics.horizontalAdvance("I") >= schematic._net_font().pixelSize()
    for w in _between_sections(topo, scene):
        assert w.label and w.net in EIGHT
        # Qt without fonts (GitHub's Windows runner) draws every letter as a wide
        # box, so the name is shortened there. With any real font it is whole.
        text, box = w.label
        assert text == metrics.elidedText(w.net, Qt.TextElideMode.ElideMiddle, box.width())
        assert text == w.net or no_fonts
        assert w.boundingRect().contains(w.label[1])
    taken = [w.label[1] for w in scene.wires if w.label]
    assert not any(a.intersects(b) for a, b in combinations(taken, 2))
    for box in taken:
        assert not any(box.intersects(r) for i in scene.blocks.values() for r in i.label_boxes())
    # An endpoint always names its net, so a plain chain needs no more.
    assert not any(w.label for w in scene.wires if w.net == "STEPPED")
    assert not scene.blocks["U1_4"]._net.isNull()
    scene.set_layer("nets", False)
    assert not any(w.label for w in scene.wires)
    scene.set_layer("nets", True)
    assert any(w.label for w in scene.wires)
    plain = SchematicScene()
    plain.sync(multidrop())
    assert not any(w.label for w in plain.wires)
    assert all(i._net.isNull() for i in plain.blocks.values())


def test_a_wire_that_crosses_others_does_not_hide_them(app):
    """The crossing's background must not fill the area inside the wire's bends."""
    from PySide6.QtGui import QImage, QPainter

    wire = schematic.WireItem("A.a", "B.b", True)
    wire.setPath(wire.route_path([(0, 10), (100, 10), (100, 90), (0, 90)]))
    wire.crossings = {(50.0, 10.0)}
    image = QImage(120, 100, QImage.Format.Format_ARGB32)
    image.fill(0xFF123456)
    painter = QPainter(image)
    wire.paint(painter, None)
    painter.end()
    assert image.pixel(50, 50) == 0xFF123456
