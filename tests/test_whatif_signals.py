"""What-if probe identities, graph links, browser visibility and pinning."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from fysa.prelayout.run import Case, CaseResult, Probe, RunResult
from fysa.viewer import prefs
from fysa.viewer.prelayout.results import ResultsPanel
from fysa.viewer.prelayout.trace_style import TraceStyle, TraceStyleDialog


def run() -> RunResult:
    t = np.linspace(0, 4e-9, 20)
    y = np.sin(t * 1e9)
    result = RunResult("Channel", "live", "step")
    for corner in ("typ", "min"):
        probes = {"T3.a": Probe("T3.a", y),
                  "T3.b": Probe("T3.b", y / 2),
                  "RX.in": Probe("RX.in", y, True, y / 2, -y / 2)}
        result.cases.append(CaseResult(Case(corner), t, probes))
    return result


@pytest.fixture
def panel(monkeypatch):
    options = {}
    monkeypatch.setattr(prefs, "view_option", lambda key, default=False: options.get(key, default))
    monkeypatch.setattr(prefs, "save_view_option", options.__setitem__)
    app = QApplication.instance() or QApplication([])
    p = ResultsPanel()
    p.resize(1080, 350)
    p.show()
    p.set_result(run(), {}, ["RX.in"])
    p.set_focus(["T3.a", "T3.b"])
    app.processEvents()
    yield p
    p.close()
    p.deleteLater()
    app.processEvents()


def test_probe_identity_and_visible_colours(panel):
    chart = panel.wave_plot
    assert panel.probe_colours["T3.a"] != panel.probe_colours["T3.b"]
    assert panel.probe_colours["T3.a"] == chart.trace_colour(0)
    assert panel.probe_colours["T3.b"] == chart.trace_colour(1)
    colours = []
    panel.probe_colours_changed.connect(colours.append)
    panel.set_case(1)
    assert colours[-1] == {"T3.a": chart.trace_colour(2), "T3.b": chart.trace_colour(3)}
    chart.solo_trace(0)
    assert colours[-1] == {"T3.a": chart.trace_colour(0)}
    chart.solo_trace(0)
    assert len(colours[-1]) == 2
    panel.clear()
    assert colours[-1] == {}


def test_physical_pin_and_expanded_pair_share_a_trace(panel):
    from fysa.prelayout.run import simulate
    from fysa.prelayout.templates import lvds

    topo = lvds()
    topo.block("RX").params["vin_max_v"] = 1.25
    result = simulate(topo)
    panel.clear()
    panel.set_result(result, {"RX.in": (0.1, -0.1, True)}, ["RX.in"])
    plot = panel.wave_plot
    assert panel._checked() == ["RX.in"] and len(plot.traces) == 1
    assert plot.traces[0].name == "RX.in (Vdiff)" and not plot.traces[0].voltage_limits
    panel.set_hovered_probe("RX.in.n")
    assert plot._highlighted == {0}
    panel.pair_mode.setCurrentIndex(1)
    assert [t.name for t in plot.traces] == ["RX.in P", "RX.in N", "RX.in Vcm"]
    panel.set_hovered_probe("RX.in.n")
    assert plot._highlighted == {1}
    seen = []
    panel.probe_hovered.connect(seen.append)
    plot.trace_hovered.emit(0)
    plot.trace_hovered.emit(1)
    assert seen == ["RX.in.p", "RX.in.n"]
    colour = plot.trace_colour(1)
    assert panel.probe_colours["RX.in.n"] == colour
    panel.set_focus(["RX.in", "RX.in.n"])
    assert len(plot.traces) == 3
    panel.set_focus(["RX.in.n"])
    panel.pair_mode.setCurrentIndex(0)
    assert len(plot.traces) == 1 and plot.trace_colour(0) == colour and not plot.levels
    assert plot.traces[0].voltage_limits == (("RX VIN max", 1.25),)
    np.testing.assert_array_equal(plot.traces[0].y, result.cases[0].probes["RX.in"].vn)


@pytest.mark.parametrize(("first", "other"), [(".p", ".n"), ("1", "2")])
def test_delay_matches_ends_of_the_same_conductor(first, other):
    from fysa.viewer.prelayout.measurements import MeasurementsPanel

    app = QApplication.instance() or QApplication([])
    samples = np.arange(400)
    case = CaseResult(Case("typ"), t=samples * 1e-12, ui_s=150e-12, line_delays_s={"T": 30e-12})
    for ref, step in [(f"T.a{first}", 100), (f"T.b{first}", 130), (f"T.b{other}", 140)]:
        case.probes[ref] = Probe(ref, np.clip((samples - step) / 10, 0, 1))
    measurements = MeasurementsPanel()
    measurements.show_pins(case, list(case.probes), "T", False, {})
    delay = measurements.delay.text()
    assert f"a{first} → b{first}    30 ps" in delay and f"b{other}" not in delay
    measurements.show_pins(case, [f"T.a{first}", f"T.b{other}"], "T", False, {})
    assert "crossing" not in measurements.delay.text()
    measurements.deleteLater()
    app.processEvents()


def test_fixed_colours_survive_checks_focus_and_reordered_runs(panel):
    plot = panel.wave_plot

    def colours():
        return {tr.name: plot.trace_colour(i) for i, tr in enumerate(plot.traces)}

    panel.set_focus(["T3.a", "T3.b", "RX.in"])
    panel.pair_mode.setCurrentIndex(1)
    original = colours()
    assert len(set(original.values())) == 10  # More than the seven base colours.
    expected = {k: v for k, v in original.items() if not k.startswith("T3.a")}
    panel.focus_list.leaves["T3.a"].setCheckState(Qt.CheckState.Unchecked)
    assert colours() == expected
    panel.follow_box.setChecked(False)
    panel.probe_list.leaves["T3.b"].setCheckState(Qt.CheckState.Checked)
    assert colours() == expected
    panel.probe_list.leaves["RX.in"].setCheckState(Qt.CheckState.Unchecked)
    assert colours() == {k: v for k, v in expected.items() if k.startswith("T3.b")}
    panel.clear(keep_checks=True)
    updated = run()
    updated.cases.reverse()
    panel.set_result(updated, {}, ["RX.in"])
    panel.follow_box.setChecked(True)
    panel.set_focus(["RX.in", "T3.b", "T3.a"])
    assert colours() == original


def test_repeated_sweep_points_have_independent_styles(panel, monkeypatch):
    result = run()
    for cr in result.cases:
        cr.case = Case("typ", (("T3.length_mm", 8.0),))
    panel.set_result(result, {}, ["T3.b"])
    panel.set_focus(["T3.b"])
    plot = panel.wave_plot
    assert plot.trace_colour(0) != plot.trace_colour(1)

    def accept(editor):
        editor.pattern.setCurrentIndex(editor.pattern.findData("short"))
        return 1

    monkeypatch.setattr(TraceStyleDialog, "exec", accept)
    plot.trace_style_requested.emit(1)
    assert [tr.style for tr in plot.traces] == ["-", "short"]
    panel.set_case(1)
    assert [tr.style for tr in plot.traces] == ["-", "short"]
    assert panel.probe_colours["T3.b"] == plot.trace_colour(1)


def test_edit_trace_from_legend_preserves_plot_and_follows_pin(panel, monkeypatch):
    plot = panel.wave_plot
    assert all(tr.style == "-" for tr in plot.traces)
    plot.jump(0, 0, True)
    plot._zoom(0.7)
    before = plot.axes().get_xlim(), plot.current
    colour = plot.colours.colours[4]

    def accept(editor):
        editor.swatches[colour].click()
        editor.pattern.setCurrentIndex(editor.pattern.findData("long"))
        editor.thickness.setValue(2.75)
        return 1

    monkeypatch.setattr(TraceStyleDialog, "exec", accept)
    button = plot.key.widgetForAction(plot.key.actions()[1])
    QTest.mouseClick(button, Qt.MouseButton.RightButton)
    line = plot._trace_lines[1]
    assert line.get_color() == colour and line.get_linewidth() == 2.75
    assert line.is_dashed() and plot.traces[1].style == "long"
    assert panel.probe_colours["T3.b"] == colour and not plot.hidden
    assert (plot.axes().get_xlim(), plot.current) == before and plot.pin.isChecked()
    assert plot.traces[3].style == "-"  # other corner of the same pin
    panel.set_focus(["T3.b"])
    assert plot.traces[0].style == "long" and plot.trace_colour(0) == colour
    panel.clear(keep_checks=True)
    panel.set_result(run(), {}, ["T3.b"])
    panel.set_focus(["T3.b"])
    assert plot.traces[0].style == "long"
    panel.clear()
    panel.set_result(run(), {}, ["T3.b"])
    assert plot.traces[0].style == "-" and plot.traces[0].custom_colour is None


def test_style_from_waveform_settings_and_browser(panel, monkeypatch):
    panel.set_result(RunResult("Single", "live", "step", cases=run().cases[:1]), {}, ["T3.a"])
    panel.set_focus(["T3.a"])
    plot = panel.wave_plot
    plot.canvas.draw()
    calls = []

    def edit(editor):
        calls.append(editor.value())
        if len(calls) == 1:
            editor.pattern.setCurrentIndex(editor.pattern.findData("short"))
            return 1
        editor.buttons.button(QDialogButtonBox.StandardButton.Reset).click()
        return int(len(calls) == 3)  # cancel once, then accept reset

    monkeypatch.setattr(TraceStyleDialog, "exec", edit)
    tr = plot.traces[0]
    sx, sy = plot.axes().transData.transform((tr.x[5], tr.y[5])) / plot.canvas.device_pixel_ratio
    QTest.mouseClick(plot.canvas, Qt.MouseButton.RightButton,
                     pos=QPoint(round(sx), plot.canvas.height() - round(sy)))
    assert tr.style == "short" and calls == [TraceStyle()]
    plot.inspector.style_button.click()
    assert tr.style == "short" and len(calls) == 2
    tree = panel.focus_list
    tree.customContextMenuRequested.emit(tree.visualRect(tree.leaves["T3.a"].index()).center())
    assert len(calls) == 3 and tr.style == "-" and not panel._styles


def test_style_separates_reference_and_pair_legs(panel, monkeypatch):
    panel.set_focus(["RX.in"])
    panel.set_baseline(run())
    panel.pair_mode.setCurrentIndex(1)
    plot = panel.wave_plot
    assert all(t.style == "-" for t in plot.traces)
    assert plot.traces[0].alpha < plot.traces[1].alpha

    def accept(editor):
        editor.pattern.setCurrentIndex(editor.pattern.findData(":"))
        return 1

    monkeypatch.setattr(TraceStyleDialog, "exec", accept)
    plot.trace_style_requested.emit(2)
    panel.redraw()
    assert [i for i, tr in enumerate(plot.traces) if tr.style == ":"] == [2]
    assert plot.traces[2].name.startswith("A") and plot.traces[2].name.endswith(" N")


def test_bidirectional_links_follow_comparison_legs_and_cases(panel):
    chart = panel.wave_plot
    panel.set_baseline(run())
    panel.set_focus(["RX.in", "T3.a"])
    panel.pair_mode.setCurrentIndex(1)
    # A and B each have three traces per receiver leg group plus one line pin.
    assert len(chart.traces) == 16
    seen = []
    panel.probe_hovered.connect(seen.append)
    for i in (1, 6, 12, 15, -1):
        chart.trace_hovered.emit(i)
    assert seen == ["RX.in", "T3.a", "RX.in", "T3.a", ""]
    panel.set_hovered_probe("T3.a")
    assert chart._highlighted == {6, 7, 14, 15}
    panel.set_hovered_probe("")
    assert chart._highlighted == set()


def test_browser_groups_search_and_pin_across_edits(panel):
    tree = panel.focus_list
    item = tree.leaves["T3.b"]
    assert item.parent().text() == "T3"
    assert not item.icon().isNull()
    panel.search.setText("t3.B")
    assert tree.isRowHidden(0, item.parent().index())
    assert not tree.isRowHidden(1, item.parent().index())
    panel.search.clear()
    pin = item.index().siblingAtColumn(1)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualRect(pin).center())
    assert panel.pinned == {"T3.b"}
    panel.set_focus(["RX.in"])
    assert panel._checked() == ["RX.in", "T3.b"]
    panel.clear(keep_checks=True)
    panel.set_result(run(), {}, ["RX.in"])
    panel.set_focus(["T3.a"])
    assert panel._checked() == ["T3.a", "T3.b"]
    panel.focus_list.leaves["T3.b"].setCheckState(Qt.CheckState.Unchecked)
    assert not panel.pinned
    assert panel.probe_list.checked() == ["RX.in"]
    assert panel._checked() == ["T3.a"]
    tree.setCurrentIndex(tree.leaves["T3.a"].index())
    QTest.keyClick(tree, Qt.Key.Key_P)
    assert panel.pinned == {"T3.a"}
    panel.clear()
    assert not panel.pinned


def test_browser_can_be_reopened_after_auto_collapse(panel):
    panel.auto_hide.setChecked(True)
    assert panel.browser.isHidden()
    assert panel.signals_button.isVisible()
    panel.signals_button.click()
    assert panel.browser.isVisible()
    panel.set_focus(["RX.in"])
    assert panel.browser.isHidden()
    panel.set_focus([])
    assert panel.browser.isVisible()
    panel.signals_button.click()
    panel.set_focus(["T3.b"])
    panel.set_focus([])
    assert panel.browser.isHidden()
    panel.tabs.setCurrentIndex(1)
    assert not panel.signals_button.isVisible()
    panel.tabs.setCurrentIndex(0)
    assert panel.signals_button.isVisible()
