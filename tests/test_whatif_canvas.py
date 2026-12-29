"""Editing and simulation feedback on the native What-if schematic."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.report import block_summary
from fysa.prelayout.templates import cmos, lvds, multidrop
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.prelayout.schematic import BLOCK_MIME, SchematicScene, SchematicView, render_png


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def canvas(app):
    scene = SchematicScene()
    view = SchematicView(scene)
    view.resize(1150, 480)
    view.show()
    app.processEvents()
    yield scene, view
    view.close()


def test_badges_are_clickable_and_replaced_without_editing_the_model(canvas):
    scene, view = canvas
    topo = multidrop()
    before = topo.to_dict()
    scene.sync(topo, {b.id: block_summary(b) for b in topo.blocks})
    rx = scene.blocks["U2"]
    old_height = rx.boundingRect().height()
    scene.set_badges({"U2": ("FAIL -36 mV", False), "U3": ("No margin", None),
                      "U1": ("Not a receiver", None)})
    assert rx.badge == ("FAIL -36 mV", False)
    assert "No margin" in scene.blocks["U3"].toolTip()
    assert scene.blocks["U1"].badge is None
    assert rx.boundingRect().height() > old_height
    view.fit()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                     pos=view.mapFromScene(rx.mapToScene(rx._status.center())))
    assert scene.selected_block_ids() == ["U2"]
    scene.set_badges({"U2": ("PASS +281 mV", True)})
    assert scene.blocks["U3"].badge is None
    assert "FAIL" not in rx.toolTip() and "PASS" in rx.toolTip()
    scene.set_badges({})
    assert rx.boundingRect().height() == old_height
    assert scene.selected_block_ids() == ["U2"]
    rx.summary = ""
    assert rx.boundingRect().height() < old_height
    rx.summary = "5 pF"
    assert rx.boundingRect().height() == old_height
    assert "5 pF" in rx.toolTip()
    assert topo.to_dict() == before


def test_emphasis_follows_stub_and_stops_at_junction(canvas):
    scene, _ = canvas
    topo = multidrop()
    scene.sync(topo)
    scene.select_block("U3")
    branch = {("T2.b", "S2.a"), ("S2.b", "U3.in")}
    assert {(w.a, w.b) for w in scene.wires if w.emphasised} == branch
    assert not scene.selected_wires()
    scene.clearSelection()
    assert not any(w.emphasised for w in scene.wires)
    wire = next(w for w in scene.wires if w.b == "U3.in")
    wire.setSelected(True)
    scene.set_badges({"U3": ("PASS +281 mV", True)})
    scene.sync(topo)
    assert scene.blocks["U3"].badge is None
    assert len(scene.selected_wires()) == 1
    assert {(w.a, w.b) for w in scene.wires if w.emphasised} == branch
    assert render_png(topo).startswith(b"\x89PNG")


def test_lvds_has_separate_solid_leads_and_independent_wires(canvas):
    scene, _ = canvas
    topo = lvds()
    before = topo.to_dict()
    scene.sync(topo)
    assert topo.to_dict() == before
    assert [(w.a, w.b) for w in scene.wires] == [
        ("TX.out.p", "T1.a.p"), ("TX.out.n", "T1.a.n"),
        ("T1.b.p", "RX.in.p"), ("T1.b.n", "RX.in.n")]
    for bid, port in (("TX", "out"), ("T1", "a"), ("T1", "b"), ("RX", "in")):
        block = scene.blocks[bid]
        p, n = [block.pin_scene_pos(port + suffix) for suffix in (".p", ".n")]
        assert n - p == QPointF(0, 40)
        assert scene.pin_near(p) == (bid, port + ".p")
        assert scene.pin_near(n) == (bid, port + ".n")
        assert scene.pin_near((p + n) * 0.5) is None
    start = scene.blocks["TX"].pin_scene_pos("out.p")
    end = scene.blocks["RX"].pin_scene_pos("in.n")
    band = QRectF(start.x() - 40, start.y() - 4, end.x() - start.x() + 60, 48)
    image = QImage(band.size().toSize() * 4, QImage.Format.Format_ARGB32)
    with QPainter(image) as painter:
        scene.render(painter, QRectF(image.rect()), band)

    def pixel(point):
        return image.pixelColor(((point - band.topLeft()) * 4).toPoint()).name()

    for block in scene.blocks.values():
        for pin, base in block.pin_geo.values():
            assert pixel(block.mapToScene((pin + base) / 2)) == _T()["fg"]
    for wire in scene.wires:
        middle = wire.path().pointAtPercent(0.5)
        assert pixel(middle) == _T()["accent"]
    scene.set_layer("directions", True)
    assert all(w.direction == 1 for w in scene.wires)
    scene.wires[1].setSelected(True)
    assert [w.a for w in scene.wires if w.emphasised] == ["TX.out.n", "T1.b.n"]


def test_canvas_modes_stay_centred_and_clear_of_fitted_drawing(canvas, app):
    scene, view = canvas
    scene.sync(lvds())
    modes = view.modes
    assert modes.parentWidget() is view.viewport()
    for width, compact in ((300, True), (1100, False)):
        view.resize(width, 285)
        app.processEvents()
        view.fit()
        frame = view.viewport().rect()
        assert frame.contains(modes.geometry())
        assert abs(modes.geometry().center().x() - frame.center().x()) <= 1
        drawing = view.mapFromScene(scene.itemsBoundingRect()).boundingRect()
        assert modes.geometry().bottom() < drawing.top() < drawing.bottom() < view.controls.y()
        for button in (modes.blocks, *modes.buttons.values()):
            assert button.accessibleName() and not button.icon().isNull()
            assert (button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly) == compact


def test_wire_preview_snaps_and_escape_cancels(canvas):
    scene, view = canvas
    topo = lvds()
    topo.add_block("resistor", (400, 160), block_id="R1")
    scene.sync(topo)
    view.fit()
    requested = []
    scene.wire_requested.connect(lambda a, b: requested.append((a, b)))
    start = scene.blocks["T1"].pin_scene_pos("b.n")
    end = scene.blocks["R1"].pin_scene_pos("a")
    vp = view.viewport()
    near = view.mapFromScene(end + QPointF(4, 3))
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=view.mapFromScene(start))
    QTest.mouseMove(vp, near)
    assert scene._target == ("R1", "a")
    assert scene._rubber.path().currentPosition() == end
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert scene._rubber is None and scene._target is None
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=near)
    assert not requested

    # The chosen pin specifies the leg without a popup.
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=view.mapFromScene(start))
    QTest.mouseMove(vp, near)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=near)
    assert requested == [("T1.b.n", "R1.a")]
    assert scene._rubber is None and scene._target is None


def test_refit_on_resize_until_manual_navigation(canvas, app):
    scene, view = canvas
    scene.sync(multidrop())
    view.fit()
    start = view.transform().m11()
    view.resize(650, 350)
    app.processEvents()
    assert view.transform().m11() < start
    assert view.mapToScene(view.viewport().rect()).boundingRect().contains(scene.itemsBoundingRect())

    vp = view.viewport()
    pos = vp.rect().center()
    wheel = QWheelEvent(pos, vp.mapToGlobal(pos), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    app.sendEvent(vp, wheel)
    manual = view.transform().m11()
    view.resize(970, 380)
    app.processEvents()
    assert view.transform().m11() == manual

    view.fit()
    QTest.mousePress(vp, Qt.MouseButton.MiddleButton, pos=pos)
    QTest.mouseMove(vp, pos + QPoint(35, 45))
    QTest.mouseRelease(vp, Qt.MouseButton.MiddleButton, pos=pos + QPoint(35, 45))
    manual = view.transform().m11()
    view.resize(820, 410)
    app.processEvents()
    assert view.transform().m11() == manual

    QTest.keyClick(view, Qt.Key.Key_Home)
    assert view.transform().m11() != manual
    bar = view.horizontalScrollBar()
    bar.triggerAction(bar.SliderAction.SliderSingleStepAdd)
    manual = view.transform().m11()
    view.resize(740, 400)
    app.processEvents()
    assert view.transform().m11() == manual


SHIFT, PLAIN = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.NoModifier


@pytest.mark.parametrize(("template", "kind", "held", "insert"), [
    (cmos, "resistor", PLAIN, "resistor"), (cmos, "tline", PLAIN, "tline"),
    (cmos, "via", PLAIN, "via"), (lvds, "via", PLAIN, "via"), (lvds, "tline", PLAIN, "tline"),
    (lvds, "via", SHIFT, "diff_via"), (lvds, "tline", SHIFT, "diff_tline"),
    (lvds, "capacitor", PLAIN, "capacitor"), (lvds, "capacitor", SHIFT, "capacitor"),
    (cmos, "receiver", PLAIN, None), (lvds, "coupled", PLAIN, "coupled"),
    (lvds, "coupled", SHIFT, "coupled"), (cmos, "tline", SHIFT, None),
])
def test_palette_drop_previews_only_safe_insertions(canvas, app, template, kind, held, insert):
    scene, view = canvas
    scene.sync(template())
    view.fit()
    wire = scene.wires[0]
    pos = view.mapFromScene(wire.path().pointAtPercent(0.5))
    mime = QMimeData()
    mime.setData(BLOCK_MIME, kind.encode())
    added, split = [], []
    scene.insert_requested.connect(lambda *args: split.append(args))
    scene.add_requested.connect(lambda *args: added.append(args))
    for event in (QDragEnterEvent, QDragMoveEvent, QDropEvent):
        app.sendEvent(view.viewport(),
                      event(pos, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                            held))
        if event is QDragMoveEvent:
            assert (scene._insert is not None) == bool(insert)
    assert scene._insert is None
    if insert:
        assert split[0][:3] == (insert, wire.a, wire.b)
        assert not added
    else:
        assert added[0][0] == kind and not split


def test_insert_on_one_leg_but_do_not_split_an_ambiguous_wire(canvas):
    scene, _ = canvas
    topo = lvds()
    topo.add_block("resistor", (400, 160), block_id="R1")
    topo.connect("T1.b.p", "R1.a")
    scene.sync(topo)
    leg = scene.wires[-1]
    assert leg.ok and scene._dots == {("T1", "b.p")}
    assert scene._insertion("resistor", leg.path().pointAtPercent(0.5))[0] is leg
    assert scene._insertion("diff_tline", leg.path().pointAtPercent(0.5)) is None
    topo = cmos()
    topo.wires.append(topo.wires[0])
    scene.sync(topo)
    assert scene._insertion("inductor", scene.wires[0].path().pointAtPercent(0.5)) is None
