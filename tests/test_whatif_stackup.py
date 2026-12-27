"""Selected-run stackup values in the What-if inspector."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from fysa.prelayout.templates import cmos, lvds
from fysa.prelayout.topology import Sweep
from fysa.viewer.prelayout import settings_tab
from fysa.viewer.prelayout.window import PrelayoutWindow


@pytest.fixture
def win(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_tab, "live_autorun", lambda: False)
    w = PrelayoutWindow()
    w.show()
    yield w
    w.undo.setClean()
    w.setWindowModified(False)
    w.close()
    app.processEvents()


def test_single_ended_stackup_follows_run_and_updates_during_edits(win):
    topo = cmos()
    topo.block("T1").params["definition"] = "stackup"
    topo.sweeps = [Sweep("T1.width_mm", [0.15, 0.23]), Sweep("T1.length_mm", [120, 65])]
    win.set_topology(topo, path=None)
    win.run()
    assert win.wait_idle()
    win.scene.select_block("T1")
    panel = win.stackup_readout
    assert win.inspector_pane.currentWidget() is win.inspector and panel.isVisible()
    win.inspector_pane.setCurrentWidget(win.pin_panel)
    assert panel.isVisible()
    assert "Single-ended" in panel.title.text()
    assert panel.impedance.text().startswith("Z0")
    assert float(panel.impedance.text().split()[1]) == pytest.approx(53.76, abs=0.1)
    first = panel.impedance.text()
    win.workspace.case.setCurrentIndex(3)
    case = win.result.cases[3]
    section = case.line_sections["T1"]
    assert panel.impedance.text() != first
    assert panel.impedance.text() == f"Z0  {section.z0():.2f} Ω"
    fields = {label.text(): value.text() for label, value in panel.fields}
    assert fields["C′"] == f"{section.C[0, 0] * 1e9:.4g} pF/mm"
    assert fields["L′"] == f"{section.L[0, 0] * 1e6:.4g} nH/mm"
    assert fields["Length"] == "65 mm"
    assert fields["Total"] == f"{case.line_delays_s['T1'] * 1e12:.4g} ps"
    assert fields["Delay"] == f"{case.line_delays_s['T1'] * 1e12 / 65:.4g} ps/mm"

    win.inspector_pane.setCurrentWidget(win.receiver_panel)
    assert panel.isHidden()
    win.inspector_pane.setCurrentWidget(win.inspector)
    assert panel.isVisible()
    editor = win.inspector._edits["er"]
    editor.setFocus()
    before = panel.impedance.text()
    win._on_param("T1", "er", 3.5)
    assert "F5" in panel.impedance.text() and all(v.isHidden() for _, v in panel.fields)
    win.run()
    assert win.wait_idle() and panel.impedance.text() != before
    assert panel.impedance.text().startswith("Z0")
    win.scene.clearSelection()
    assert panel.isHidden()


def test_differential_stackup_uses_modal_impedances_only_for_pairs(win):
    topo = lvds()
    topo.block("T1").params.update(definition="stackup", structure="stripline")
    win.set_topology(topo, path=None)
    win.run()
    assert win.wait_idle()
    win.scene.select_block("T1")
    panel = win.stackup_readout
    section = win.result.cases[0].line_sections["T1"]
    assert panel.impedance.text() == f"Zdiff  {section.zdiff():.2f} Ω"
    assert [label.text() for label, _ in panel.fields[:2]] == ["Zeven", "Zodd"]
    win._on_param("T1", "definition", "simple")
    assert panel.isHidden()
