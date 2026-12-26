"""Schematic cross-probing, viewport controls and saved display preferences."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fysa.prelayout.templates import cmos, crosstalk, multidrop
from fysa.prelayout.topology import Topology
from fysa.viewer import prefs
from fysa.viewer.prelayout.schematic import SchematicScene, SchematicView


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def canvas(app, tmp_path, monkeypatch):
    def settings():
        return QSettings(str(tmp_path / "view.ini"), QSettings.Format.IniFormat)

    monkeypatch.setattr(prefs, "_settings", settings)
    scene = SchematicScene()
    view = SchematicView(scene)
    scene.sync(multidrop())
    view.resize(1100, 430)
    view.show()
    view.fit()
    app.processEvents()
    yield scene, view
    view.close()


def test_hover_and_direct_pin_picks_preserve_symbol_selection(canvas):
    scene, view = canvas
    scene.select_block("T1")
    t3 = scene.blocks["T3"]
    view.pin_actions["off"].trigger()
    picked, hovered, bodies = [], [], []
    scene.pin_clicked.connect(lambda pin, shift: picked.append((pin, shift)))
    scene.pin_hovered.connect(hovered.append)
    scene.block_pressed.connect(bodies.append)
    vp = view.viewport()
    a = view.mapFromScene(t3.pin_scene_pos("a"))
    b = view.mapFromScene(t3.pin_scene_pos("b"))
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, b)
    assert picked == [("T3.a", False), ("T3.b", True)]
    assert scene.selected_block_ids() == ["T1"] and not bodies and not scene._rubber
    QTest.mouseMove(vp, a)
    assert hovered[-1] == "T3.a" and t3.show_pin_name("a")
    assert not t3.show_pin_name("b") and "T3.a" in t3.toolTip()
    QTest.mouseMove(vp, QPoint(10, 10))
    assert hovered[-1] == "" and not t3.show_pin_name("a")
    scene.set_probe_colours({"T3.a": "#56b4e9", "T3.b": "#ffb15b"})
    scene.highlight_probe("T3.b")
    assert t3.show_pin_name("b") and not t3.show_pin_name("a")
    scene.highlight_probe("")
    assert not t3.show_pin_name("b")
    body = view.mapFromScene(t3.mapToScene(QPointF(48, 32)))
    for _ in range(2):
        QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=body)
    assert bodies == ["T3", "T3"] and scene.selected_block_ids() == ["T3"]
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert bodies[-1] == ""


def _eight_port():
    topo = Topology()
    topo.add_block("nport", params={"n_ports": 8}, block_id="S1")
    return topo


@pytest.mark.parametrize("template, block, pin", [
    (multidrop, "T3", "a"), (crosstalk, "X1", "b2"), (_eight_port, "S1", "p8"),
])
def test_visible_pin_label_is_also_a_probe_target(canvas, app, template, block, pin):
    scene, view = canvas
    scene.sync(template())
    view.set_mode("Probe")
    view.fit()
    app.processEvents()
    picked = []
    scene.pin_clicked.connect(lambda name, shift: picked.append(name))
    item = scene.blocks[block]
    centre = item._name_boxes[pin].center()
    point = view.mapFromScene(item.mapToScene(centre))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert picked == [f"{block}.{pin}"]
    QTest.mouseMove(view.viewport(), point)
    QTest.mouseMove(view.viewport(), QPoint(14, 14))
    view.pin_actions["off"].trigger()
    app.processEvents()
    assert item.pin_at(centre) is None


def test_drag_connects_without_probing(canvas):
    scene, view = canvas
    picked, wires = [], []
    scene.pin_clicked.connect(lambda pin, shift: picked.append(pin))
    scene.wire_requested.connect(lambda a, b: wires.append((a, b)))
    vp = view.viewport()
    a = view.mapFromScene(scene.blocks["T1"].pin_scene_pos("a"))
    b = view.mapFromScene(scene.blocks["T3"].pin_scene_pos("b"))
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=b)
    assert wires == [("T1.a", "T3.b")] and not picked
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(vp, b)
    QTest.mouseMove(vp, a)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=a)
    assert len(wires) == 1 and not picked


def test_per_mode_pin_names_and_shared_layers(canvas):
    scene, view = canvas
    t3 = scene.blocks["T3"]
    assert not t3.show_pin_name("a")
    scene.pin_probe_selection(["T3.b"])
    assert t3.show_pin_name("b") and not t3.show_pin_name("a")
    scene.select_block("T3")
    assert t3.show_pin_name("a")
    scene.clearSelection()
    view.set_mode("Probe")
    assert scene.pin_names == "all" and t3.show_pin_name("a")
    view.pin_actions["off"].trigger()
    assert not t3.show_pin_name("a") and not t3.show_pin_name("b")
    view.layer_actions["grid"].trigger()
    second = SchematicView(SchematicScene())
    try:
        assert second.pin_actions["selected"].isChecked()
        second.set_mode("Probe")
        assert second.pin_actions["off"].isChecked()
        second.set_mode("Compare")
        assert second.pin_actions["all"].isChecked()
        assert not second.layer_actions["grid"].isChecked()
    finally:
        second.close()


def test_values_delays_and_badges_are_independent(canvas):
    scene, view = canvas
    assert scene.topo
    before = scene.topo.to_dict()
    line, driver = scene.blocks["T3"], scene.blocks["U1"]
    line.summary = "Z0 50 ohm, 253 ps"
    driver.summary = "3.3 V, 25 ohm, 700 ps"
    scene.set_badges({"U2": ("FAIL -36 mV", False)})
    rx = scene.blocks["U2"]
    view.layer_actions["delays"].trigger()
    assert line.display_summary() == "Z0 50 ohm"
    assert driver.display_summary().endswith("700 ps")
    view.layer_actions["values"].trigger()
    assert not line.display_summary() and not driver.display_summary()
    view.layer_actions["delays"].trigger()
    assert line.display_summary() == "253 ps" and not driver.display_summary()
    view.layer_actions["badges"].trigger()
    assert not rx.shape().contains(rx._status.center()) and rx.badge is not None
    view.layer_actions["badges"].trigger()
    assert rx.shape().contains(rx._status.center())
    assert scene.topo.to_dict() == before


def test_direction_independent_of_wire_order_and_multiple_sources(canvas):
    scene, view = canvas
    view.layer_actions["directions"].trigger()
    assert all(w.direction == 1 for w in scene.wires)
    t = cmos()
    t.wires = [(b, a) for a, b in reversed(t.wires)]
    scene.sync(t)
    assert all(w.direction == -1 for w in scene.wires)
    t.add_block("driver", block_id="TX2")
    t.connect("TX2.out", "T1.b")
    scene.sync(t)
    assert not any(w.direction for w in scene.wires)
    scene.sync(crosstalk())
    assert all(w.direction == 1 for w in scene.wires)
    view.layer_actions["directions"].trigger()
    assert not any(w.direction for w in scene.wires)


def test_navigation_stays_in_viewport_and_tracks_manual_zoom(canvas, app):
    scene, view = canvas
    vp = view.viewport()
    view.resize(740, 325)
    app.processEvents()
    assert vp.rect().contains(view.controls.geometry())
    assert view.mapFromScene(scene.itemsBoundingRect()).boundingRect().bottom() < view.controls.y()
    assert view.zoom_box.value() == round(view.transform().m11() * 100)
    view.zoom_box.setValue(125)
    assert view.transform().m11() == 1.25
    view.zoom_in.click()
    assert view.transform().m11() > 1.25
    view.zoom_out.click()
    assert view.transform().m11() == pytest.approx(1.25, abs=0.01)
    old = scene.positions()
    view.pan_button.click()
    assert not view.isInteractive()
    start = vp.rect().center()
    scene_start = view.mapToScene(start)
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(vp, start + QPoint(40, 40))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=start + QPoint(40, 40))
    assert scene.positions() == old
    assert view.mapToScene(start) != scene_start
    view.pan_button.click()
    assert view.isInteractive()
    view.fit_button.click()
    assert view.mapToScene(vp.rect()).boundingRect().contains(scene.itemsBoundingRect())
