"""Selection, case matching and waveform comparison in the What-if results pane."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fysa.prelayout.metrics import ReceiverMetrics
from fysa.prelayout.run import Case, CaseResult, Probe, RunResult
from fysa.viewer.prelayout.results import ResultsPanel, matching_case


@pytest.fixture
def panel():
    app = QApplication.instance() or QApplication([])
    p = ResultsPanel()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def _case(length=8.0, corner="typ", *, samples=6, diff=False) -> CaseResult:
    t = np.linspace(0, 1e-9, samples)
    v = np.linspace(0, length / 8, samples)
    probes = {"TX.out": Probe("TX.out", v),
              "RX.in": Probe("RX.in", v, True, v * 0.5, -v * 0.5) if diff else Probe("RX.in", v)}
    return CaseResult(Case(corner, (("S2.length_mm", length),)), t, probes,
                      [ReceiverMetrics("RX", diff, probe="RX.in")])


def _run(*cases: CaseResult) -> RunResult:
    return RunResult("Channel", "live", "step", list(cases))


def test_focused_probe_restores_manual_selection_and_clears_stale_data(panel):
    run = _run(_case())
    panel.set_result(run, {"RX.in": (2.0, 0.8, False)}, ["TX.out"])
    panel.set_focus(["RX.in", "RX.in"])
    assert [tr.name for tr in panel.wave_plot.traces] == ["RX.in"]
    assert panel.wave_plot.levels == [0.8, 2.0]
    assert panel.probe_stack.currentWidget() is panel.focus_list
    assert panel.focus_list.item(0).text() == "RX.in"
    panel.follow_box.setChecked(False)
    assert panel.probe_stack.currentWidget() is panel.probe_list
    assert [tr.name for tr in panel.wave_plot.traces] == ["TX.out"]
    panel.probe_list.item(0).setCheckState(Qt.CheckState.Checked)
    panel.follow_box.setChecked(True)
    panel.set_focus([])
    assert [tr.name for tr in panel.wave_plot.traces] == ["RX.in", "TX.out"]
    panel.set_focus(["RX.in"])
    panel.set_baseline(run)
    panel.set_case(0)
    panel.clear(keep_checks=True)
    panel.clear(keep_checks=True)
    assert panel.result is panel.baseline is panel.highlight is None
    assert not panel.focus and not panel.wave_plot.traces
    assert panel.eye_rx.count() == panel.eye_case.count() == panel.probe_list.count() == 0
    assert panel.table.rowCount() == 0
    panel.set_result(run, {}, ["TX.out"])
    assert [tr.name for tr in panel.wave_plot.traces] == ["RX.in", "TX.out"]
    panel.clear()
    panel.set_result(run, {}, ["TX.out"])
    assert [tr.name for tr in panel.wave_plot.traces] == ["TX.out"]


def test_comparison_pairs_only_matching_cases_and_preserves_times(panel):
    a = _case(samples=4)
    b = _case()
    failed = _case(corner="min")
    failed.error = "simulation failed"
    original = _run(failed, _case(12), a)
    current = _run(b, _case(corner="max"), _case(corner="min"), _case(10))
    assert matching_case(original, b) is a
    assert all(matching_case(original, unmatched) is None for unmatched in current.cases[1:])
    panel.set_result(current, {}, ["RX.in"])
    panel.set_baseline(original)
    traces = panel.wave_plot.traces
    assert len(traces) == 5
    assert traces[0].name.startswith("A · RX.in")
    assert traces[0].style == "-" and traces[0].alpha < traces[1].alpha
    assert all(t.name.startswith("B · RX.in") and t.style == "-" for t in traces[1:])
    np.testing.assert_allclose(traces[0].x, a.t * 1e9)
    np.testing.assert_allclose(traces[1].x, b.t * 1e9)
    panel.set_baseline(None)
    assert len(panel.wave_plot.traces) == 4


def test_comparison_uses_matching_polarity_and_quantity(panel):
    panel.set_result(_run(_case(diff=True)), {"RX.in": (0.1, -0.1, True)}, ["RX.in"])
    panel.set_baseline(_run(_case()))
    assert [t.name for t in panel.wave_plot.traces] == ["B · RX.in (Vdiff)"]
    panel.set_baseline(_run(_case(diff=True)))
    panel.pair_mode.setCurrentIndex(1)
    assert not panel.wave_plot.levels
    assert [t.name for t in panel.wave_plot.traces] == [
        f"{side} · RX.in {leg}" for leg in ("P", "N", "Vcm") for side in ("A", "B")]
    assert len({t.colour for t in panel.wave_plot.traces}) == 3


def test_comparison_identifies_different_and_removed_input_limits(panel):
    a, b = _case(), _case()
    a.metrics[0].vin_max_v = 3.6
    b.metrics[0].vin_max_v = 3.8
    panel.set_result(_run(b), {}, ["RX.in"])
    panel.set_baseline(_run(a))
    traces = panel.wave_plot.traces
    assert traces[0].voltage_limits == (("A · RX VIN max", 3.6),)
    assert traces[1].voltage_limits == (("B · RX VIN max", 3.8),)
    b.metrics[0].vin_max_v = None
    panel.redraw()
    assert not panel.wave_plot.traces[1].voltage_limits
    assert panel.wave_plot.traces[0].voltage_limits[0][0].startswith("A ·")


def test_table_and_comparison_do_not_match_by_rounded_case_label(panel):
    c1, c2 = _case(8.00001), _case(8.00002)
    assert c1.case.label == c2.case.label
    assert matching_case(_run(c1), c2) is None
    panel.set_result(_run(c1, c2), {"RX.in": (2.0, 0.8, False)}, ["RX.in"])
    picked = []
    panel.case_picked.connect(picked.append)
    panel.table.selectRow(1)
    assert panel.highlight == panel.eye_case.currentIndex() == 1
    assert picked == [1]
    panel.set_case(0)
    assert panel.highlight == panel.eye_case.currentIndex() == 0
    assert picked == [1]
