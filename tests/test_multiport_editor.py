"""Shared supply model, editor, port mapping, clipboard and bundled SI Lab lessons."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.prelayout.pdn_examples import pdn_examples  # noqa: E402
from fysa.prelayout.report import block_summary  # noqa: E402
from fysa.prelayout.topology import Topology, auto_layout  # noqa: E402
from fysa.viewer.prelayout.pdn_editor import create_rails, port_choices  # noqa: E402
from tests.test_pdn import port_model_export  # noqa: E402


@pytest.fixture
def model(tmp_path):
    topo = Topology()
    topo.settings["engine"] = "accurate"
    topo.add_block("driver", (0, 0), block_id="TX")
    topo.add_block("pdn", (0, 220), {"pdn_file": str(port_model_export(tmp_path)),
                                    "voltage_v": 3.3}, "PDN1")
    return topo


def test_mapping_uses_port_numbers_and_survives_save(model, tmp_path):
    assert model.block("PDN1").pins() == []
    choices, note = port_choices(model, model.block("PDN1"))
    assert not note and [pt.index for pt in choices] == [1, 2]
    assert "U1" in choices[0].label and "IC die" in choices[0].label
    assert "U5" in choices[1].label and "PCB plane" in choices[1].label
    assert create_rails(model, "PDN1") == ["VR_U1", "VR_U5"]
    assert create_rails(model, "PDN1") == []
    model.block("TX").params["rail"] = "VR_U1"
    model.rename_block("VR_U1", "FPGA")
    model.rename_block("PDN1", "VCC")
    auto_layout(model)
    assert not model.problems()
    model.save(tmp_path / "shared.whatif")
    topo = Topology.load(tmp_path / "shared.whatif")
    assert not topo.problems()
    assert topo.block("TX").p("rail") == "FPGA"
    assert topo.block("FPGA").p("pdn_group") == "VCC"
    assert topo.block("FPGA").p("voltage_v") == 0
    assert "VCC port 1" in block_summary(topo.block("FPGA"))
    assert "3.3 V" in block_summary(topo.block("VCC"))
    assert topo.block("VR_U5").p("pdn_port") == 2
    assert topo.block("VR_U5").p("pdn_file") == ""


@pytest.mark.parametrize("term", ["50", "open", "short"])
def test_create_skips_explicit_terminations(model, term):
    source = model.block("PDN1")
    source.params["terminations"] = f"1={term}"
    assert create_rails(model, "PDN1") == ["VR_U5"]
    source.params["terminations"] = "2=1"
    ports, message = port_choices(model, source)
    assert not ports and "already assigned" in message
    with pytest.raises(ValueError, match="already assigned"):
        create_rails(model, "PDN1")


def test_invalid_assignments_keep_model_editable(model):
    source = model.block("PDN1")
    create_rails(model, source.id)
    source.params["voltage_v"] = 0
    assert any("positive" in e for e in model.problems())
    rail = model.block("VR_U5")
    rail.params["pdn_port"] = 1
    assert any("already feeds" in e for e in model.problems())
    rail.params["pdn_file"] = source.p("pdn_file")
    assert any("independent PDN" in e for e in model.problems())
    model.remove_block(source.id)
    assert any("no Multiport PDN" in e for e in model.problems())


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(model, qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(topology=model)
    qapp.processEvents()
    yield w
    w.setWindowModified(False)
    w.undo.setClean()
    w.close()


def test_inspector_create_copy_and_undo(window, qapp):
    from fysa.viewer.prelayout.schematic import PALETTE, symbol_pixmap
    w = window
    assert PALETTE["pdn"] == "Multiport PDN"
    assert not symbol_pixmap("pdn").isNull()
    w.scene.select_block("PDN1")
    w.inspector._edits["__create_rails__"].click()
    qapp.processEvents()
    assert len(w.topo.blocks) == 4
    w.undo.undo()
    assert len(w.topo.blocks) == 2
    w.undo.redo()
    assert len(w.topo.blocks) == 4
    from PySide6.QtWidgets import QPushButton
    w.scene.select_block("PDN1")
    mapped = next(b for b in w.inspector.findChildren(QPushButton) if b.text() == "VR_U5")
    mapped.click()
    qapp.processEvents()
    assert w.inspector.block_id == "VR_U5"
    assert "pdn_file" not in w.inspector._edits
    combo = w.inspector._edits["pdn_port"]
    assert "PCB plane" in combo.currentText()
    assert combo.currentData() == 2 and not combo.model().item(0).isEnabled()
    w._on_param("TX", "source", "ibis")
    w.scene.select_block("TX")
    tx = w.inspector._edits["rail"]
    tx.setCurrentIndex(tx.findData("VR_U1"))
    qapp.processEvents()
    assert w.topo.block("TX").p("rail") == "VR_U1"
    for item in w.scene.blocks.values():
        item.setSelected(True)
    w.duplicate()
    assert len(w.topo.blocks) == 8
    new = w.topo.blocks[4:]
    driver, pdn, rail1, rail2 = new
    assert pdn.id != "PDN1"
    assert rail1.p("pdn_group") == rail2.p("pdn_group") == pdn.id
    assert driver.p("rail") == rail1.id


def test_migrate_standalone_rail_in_one_undo_step(window, monkeypatch, qapp):
    from PySide6.QtWidgets import QMessageBox
    w = window
    path = w.topo.block("PDN1").p("pdn_file")
    w._on_add("rail", 40, 420)
    w._on_param("VR1", "pdn_file", path)
    w._on_param("VR1", "l_vdd_nh", 2.5)
    w.scene.select_block("VR1")
    for answer in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
        monkeypatch.setattr(QMessageBox, "question", lambda *a, answer=answer: answer)
        group = w.inspector._edits["pdn_group"]
        group.setCurrentIndex(group.findData("PDN1"))
        qapp.processEvents()
        rail = w.topo.block("VR1")
        if answer == QMessageBox.StandardButton.No:
            assert rail.p("pdn_group") == "" and rail.p("pdn_file") == path
    assert rail.p("pdn_group") == "PDN1" and rail.p("pdn_file") == ""
    assert rail.p("l_vdd_nh") == 2.5
    w.undo.undo()
    assert w.topo.block("VR1").p("pdn_file") == path
    assert w.topo.block("VR1").p("pdn_group") == ""


def test_tutorial_menu_and_schematics(window, qapp, monkeypatch):
    from PySide6.QtWidgets import QMenu, QTextBrowser
    from fysa.viewer.prelayout.schematic import render_png
    w = window
    menu = next(m for m in w.findChildren(QMenu) if m.title() == "Multiport PDN examples")
    monkeypatch.setattr(w, "_confirm_discard", lambda: True)
    examples = pdn_examples()
    assert len(examples) == 2
    for action, example in zip(menu.actions()[:2], examples, strict=True):
        assert action.text() == example.label
        action.trigger()
        qapp.processEvents()
        assert w.topo.path == example.path.resolve() and not w.topo.problems()
        assert render_png(w.topo, w.summaries, scale=.5).startswith(b"\x89PNG")
    menu.actions()[-1].trigger()
    qapp.processEvents()
    guide = next(browser for browser in w.findChildren(QTextBrowser)
                 if browser.window().windowTitle() == "Multiport PDN tutorials")
    assert "PDN" in guide.toPlainText()
    guide.window().close()


def test_click_pdn_and_rail_links_to_coupled_results(window):
    w = window
    assert w.open_file(pdn_examples()[0].path)
    w.run()
    assert w.wait_idle(60000)
    assert w.mode == "Probe" and not w.result.cases[0].error
    w._body_pressed("PDN1")
    panel = w.results.pdn_panel
    assert w.results.tabs.currentWidget() is panel
    assert panel.group.currentText() == "PDN1"
    w._body_pressed("VR3")
    assert panel.observe.currentData() == 3
