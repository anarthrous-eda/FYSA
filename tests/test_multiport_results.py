"""SI Lab shared PDN views and coupled vs ideal receiver eyes."""
from __future__ import annotations

import csv
import os
from dataclasses import replace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog

from fysa.prelayout.multiport import PdnResult
from fysa.prelayout.pdn_examples import pdn_examples
from fysa.prelayout.run import Case, CaseResult, RunResult, simulate
from fysa.prelayout.supply import RailMetrics
from fysa.prelayout.topology import Topology
from fysa.viewer.prelayout.pdn_results import _csv
from fysa.viewer.prelayout.results import ResultsPanel


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def panel(qapp):
    widget = ResultsPanel()
    yield widget
    widget.close()
    widget.deleteLater()
    qapp.processEvents()


def _synthetic():
    # Non-consecutive physical port numbers and deliberately asymmetric
    # transfers make a swapped current/voltage axis easy to detect.
    t = np.arange(16) * 1e-9
    f = np.array([1e6, 125e6, 500e6])
    current = np.cos(2 * np.pi * 125e6 * t)
    z = np.broadcast_to(np.array([[.1, .01j], [.02, .04]], complex), (len(f), 2, 2))
    p = PdnResult("Power", 1., ["A", "B"], [2, 4], ["U1", "U2"], ["plane", "pad"],
                  [False, True], f, z, np.array([1.-.01*current, 1.-.03*current]),
                  np.array([current, -.5*current]), dt_s=1e-9)
    cr = CaseResult(Case("typ"), t=t, pdns={"Power": p},
                    rails=[RailMetrics("A", 1., 0.), RailMetrics("B", 1., 0.)])
    return RunResult("Board", "accurate", "step", [cr])


def test_table_follows_physical_ports_and_frequency(panel):
    res = _synthetic()
    panel.set_result(res, {}, [])
    pdn = panel.pdn_panel
    assert panel.tabs.indexOf(pdn) == 3
    assert pdn.observe.currentData() == 4 and pdn.source.currentData() == 2
    assert "Quiet" in pdn.observe.currentText()
    assert "Z[4, 2]" in pdn.readout.text()
    assert pdn.model.index(1, 0).data() == "20"
    assert pdn.model.index(1, 0).data(Qt.ItemDataRole.BackgroundRole).isValid()
    pdn.table.setCurrentIndex(pdn.model.index(0, 1))
    assert pdn.observe.currentData() == 2 and pdn.source.currentData() == 4
    assert "Z[2, 4]" in pdn.readout.text() and "+90.00" in pdn.readout.text()
    pdn.mhz.setText("121")
    pdn.mhz.editingFinished.emit()
    assert pdn.slider.value() == 1 and float(pdn.mhz.text()) == 125
    np.testing.assert_allclose(pdn.plot.traces[0].y, 10.)
    # Rail rows come after receiver rows, and can exist with no receiver.
    panel.table.selectRow(1)
    assert pdn.observe.currentData() == 4


def test_contribution_sum_retains_phase_and_port_identity(panel):
    res = _synthetic()
    panel.set_result(res, {}, [])
    pdn = panel.pdn_panel
    pdn.view.setCurrentText("Contributions")
    assert float(pdn.mhz.text()) == 125
    # Two contributions are each 20 mV, but have opposite signs.
    assert float(pdn.model.index(0, 0).data()) == pytest.approx(20.)
    assert float(pdn.model.index(1, 0).data()) == pytest.approx(20.)
    assert float(pdn.model.index(2, 0).data()) < 1e-10
    np.testing.assert_allclose(pdn.plot.traces[0].y, 0., atol=1e-10)
    pdn.table.setCurrentIndex(pdn.model.index(1, 0))
    assert pdn.source.currentData() == 4
    assert pdn.plot.traces[1].y[0] == pytest.approx(-20.)
    p = res.cases[0].pdns["Power"]
    rows = list(csv.DictReader(_csv(p, res.cases[0].t, "contributions", 1).splitlines()))
    sample = [row for row in rows if float(row["frequency_Hz"]) == pytest.approx(125e6)]
    assert [row["source"] for row in sample] == ["2 · A", "4 · B", "Total"]
    assert float(sample[1]["drop_real_V"]) == pytest.approx(-.020)
    assert float(sample[2]["magnitude_V"]) < 1e-12


def test_waveforms_and_file_export(panel, tmp_path, monkeypatch):
    res = _synthetic()
    panel.set_result(res, {}, [])
    pdn = panel.pdn_panel
    cr = res.cases[0]
    p = cr.pdns["Power"]
    path = tmp_path / "results.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), "csv"))
    pdn.export.click()
    entries = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    assert len(entries) == len(p.freqs_hz) * 4
    assert entries[1]["observe"] == "2 · A" and entries[1]["source"] == "4 · B"
    assert float(entries[1]["Z_imag_ohm"]) == pytest.approx(.01)
    for label, values in (("Supply voltage", p.supply_v), ("Port current", p.currents_a)):
        pdn.view.setCurrentText(label)
        assert pdn.frequency.isHidden()
        assert len(pdn.plot.traces) == 2
        np.testing.assert_allclose(pdn.plot.traces[1].y, values[1])
        pdn.export.click()
        np.testing.assert_allclose(np.loadtxt(path, skiprows=1, delimiter=","),
                                   np.column_stack((cr.t, values.T)))


def test_model_selection_sweep_errors_and_clear(panel):
    result = _synthetic()
    first = result.cases[0]
    p = first.pdns["Power"]
    first.pdns["Other"] = replace(p, group="Other", rails=["X", "Y"])
    result.cases.append(CaseResult(Case("max"), error="Disconnected test lead"))
    panel.set_result(result, {}, [])
    pdn = panel.pdn_panel
    pdn.group.setCurrentText("Other")
    assert "X" in pdn.source.currentText()
    panel.set_case(1)
    assert not pdn.export.isEnabled() and pdn.model.rowCount() == 0
    panel.set_case(0)
    assert pdn.export.isEnabled()
    panel.clear()
    assert panel.tabs.indexOf(pdn) < 0 and not pdn.plot.traces
    panel.set_result(RunResult("Old setup", "live", "step", [CaseResult(Case("typ"))]), {}, [])
    assert panel.tabs.indexOf(pdn) < 0


@pytest.mark.parametrize("number", [0, 1])
def test_packaged_examples_and_ideal_eye_comparison(panel, number):
    topo = Topology.load(pdn_examples()[number].path)
    result = simulate(topo, engine="accurate")
    case = result.cases[0]
    assert not case.error
    thr = {m.probe: (m.vinh, m.vinl, m.diff) for m in case.metrics}
    panel.set_result(result, thr, list(thr))
    pdn = panel.pdn_panel
    panel.tabs.setCurrentWidget(pdn)
    pdn.observe.setCurrentIndex(2)
    pdn.source.setCurrentIndex(0)
    pdn.mhz.setText("100")
    pdn.mhz.editingFinished.emit()
    assert float(pdn.model.index(2, 0).data()) == pytest.approx(376.29, rel=.001)
    for i in range(pdn.view.count()):
        pdn.view.setCurrentIndex(i)
        assert pdn.plot.traces and np.isfinite(pdn.plot.traces[0].y).all()
    if number == 1:
        panel.tabs.setCurrentIndex(1)
        panel.compare_ideal.setChecked(True)
        assert not panel.ideal_eye_plot.isHidden()
        assert "Change" in panel.eye_change.text()
        assert panel.eye_plot.grids and panel.ideal_eye_plot.grids
        assert panel.eye_plot.axes().get_ylim() == panel.ideal_eye_plot.axes().get_ylim()
        panel.set_case(1)
        np.testing.assert_allclose(pdn.plot.traces[0].y,
                                   result.cases[1].pdns["PDN1"].currents_a[0])
        panel.compare_ideal.setChecked(False)
        assert panel.ideal_eye_plot.isHidden()
    panel.clear()
    assert panel.compare_ideal.isHidden() and panel.ideal_eye_plot.isHidden()
