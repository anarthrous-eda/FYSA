"""The viewer: the What-if tab, scenarios and the report, headless."""
# ruff: noqa: F811  (the imported fixtures are also argument names)
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.project_file import ProjectFile  # noqa: E402

from .test_viewer import qapp, window  # noqa: E402, F401  (fixtures)


def test_whatif_tab(window, tmp_path):
    tab = window.whatif_tab
    s = tab.new_scenario("Thin prepreg")
    t = tab.stack
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "Dielectric 2")
    t.item(row, 2).setText("0.05")
    tab.add_width_change("Top Layer", 1.0, 0.8)
    assert s.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05}}
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.what_ifs[0]["name"] == "Thin prepreg"
    tab.run()
    assert tab.wait(300)
    res = tab.results[s.id]
    row = next(r for r in res.rows if r.net == "P1V_TRACE")
    assert row.new_width_mm == 0.8
    assert row.z0 < row.base_z0         # thinner prepreg wins over the narrower trace
    assert tab.table.rowCount() == len(res.rows)
    assert tab.status_of(s) == "Solved" and tab.overview.rowCount() == 2
    # Its loss per mm, beside the impedances and summed up in the overview.
    assert tab.loss_results.table.rowCount() == len(res.rows)
    assert tab.overview.item(0, 3).text() == "—"
    assert tab.overview.item(1, 3).text() == f"{res.largest_loss.loss_delta_pct(5e9):+.1f} %"


def test_scenario_replaces_every_dielectric(window, tmp_path):
    """One material on every dielectric, thicknesses and soldermask left as
    they are; the base design's values come back the same way."""
    from fysa.materials import LIBRARY

    from .conftest import menu_entries
    tab = window.whatif_tab
    s = tab.new_scenario("Better laminate")
    m = next(m for m in LIBRARY if m.name.startswith("Very low loss"))
    names = {p.name for p in window.board.stackup.plies if p.kind == "dielectric"}
    s.stackup_overrides["Dielectric 2"] = {"thickness_mm": 0.05, "dk": 9.0}
    menu = menu_entries(tab.material_btn.menu())
    menu[m.name].trigger()
    assert set(s.stackup_overrides) == names and len(names) == 3
    assert all((o["dk"], o["df"]) == (m.dk, m.df) for o in s.stackup_overrides.values())
    assert s.stackup_overrides["Dielectric 2"]["thickness_mm"] == 0.05
    assert _stack_item(tab.stack, "Dielectric 1", 3).text() == f"{m.dk:g}"
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa").what_ifs[0]["stackup_overrides"]
    assert saved == s.stackup_overrides
    menu["Base design's values"].trigger()
    assert s.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05}}


def test_scenario_change_is_greyed_out_without_scenarios(window):
    from fysa.viewer import board_colours as bc
    from fysa.viewer.canvas_controls import NO_SCENARIOS_TIP
    tab, combo = window.whatif_tab, window.colour_combo
    idx = combo.findData(bc.MODE_SCENARIO)

    def menu_entry():
        window.canvas_controls._fill_mode_menu()
        return window.canvas_controls.mode.menu().actions()[idx]

    def offered(on):
        entry = menu_entry()
        assert entry.isEnabled() is on
        assert (entry.toolTip() == NO_SCENARIOS_TIP) is not on

    offered(False)
    for step in (+1, -1):                        # M and Shift+M step over it
        seen = []
        for _ in range(combo.count() - 1):
            window._step_colour_mode(step)
            seen.append(window.colour_mode())
        assert set(seen) == {key for key, _label in bc.MODES} - {bc.MODE_SCENARIO}
        assert window.colour_mode() == bc.MODE_TAGS

    # One that has not been run is enough, and the board says to run it.
    first, second = tab.new_scenario("First"), tab.new_scenario("Second")
    offered(True)
    menu_entry().trigger()
    assert window.colour_mode() == bc.MODE_SCENARIO
    assert "run a scenario" in window._result_colours()[1][0][1]

    # The mode stays until the last scenario goes.
    tab.delete(first)
    offered(True)
    assert window.colour_mode() == bc.MODE_SCENARIO
    tab.delete(second)
    offered(False)
    assert window.colour_mode() == bc.MODE_TAGS and window.canvas.legend == []

    # A project's saved scenarios count as soon as it is opened.
    tab.set_board(window.board, [{"name": "Saved"}])
    offered(True)
    window.set_colour_mode(bc.MODE_SCENARIO)
    tab.set_board(window.board, [])
    offered(False)
    assert window.colour_mode() == bc.MODE_TAGS


def _stack_item(table, name, col):
    return table.item(next(r for r in range(table.rowCount())
                           if table.item(r, 0).text() == name), col)


def test_scenario_results_follow_the_base_design(window, monkeypatch):
    from fysa.viewer import board_colours as bc
    from PySide6.QtWidgets import QApplication, QMessageBox
    tab = window.whatif_tab
    s = tab.new_scenario("Narrow")
    tab.add_width_change("Top Layer", 1.0, 0.8)
    tab.run()
    assert tab.wait(300)
    old = tab.results[s.id]
    tab.board_btn.click()                                  # Show on Board
    assert window.colour_mode() == bc.MODE_SCENARIO
    groups, _legend, title = window._result_colours()
    assert title == "Narrow: impedance change"
    assert any("P1V_TRACE" in nets for nets, _c in groups)

    # A stackup edit: the old numbers are marked, and kept out of a report.
    window._apply_stackup({"Dielectric 2": {"thickness_mm": 0.05}})
    QApplication.processEvents()
    assert tab.status_of(s) == "Out of date"
    assert tab.overview.item(1, tab.overview.columnCount() - 1).text() == "Out of date"
    assert s.id not in tab.current_results()
    assert "out of date" in window._result_colours()[2]
    tab.run()
    assert tab.wait(300)
    assert tab.results[s.id].rows[0].base_z0 != old.rows[0].base_z0
    assert s.id in tab.current_results()

    # Its stackup becomes the design's own; its widths can't.
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a: QMessageBox.StandardButton.Yes)
    tab.base_btn.click()
    assert "trace widths" in said[0]
    tab.undo_change(tab._changes[0])
    assert s.is_empty and tab.status_of(s) == "Not run"
    _stack_item(tab.stack, "Dielectric 2", 3).setText("3")
    QApplication.processEvents()
    tab.base_btn.click()
    QApplication.processEvents()
    assert window.project.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05, "dk": 3.0}}
    ply = next(p for p in window.board.stackup.plies if p.name == "Dielectric 2")
    assert ply.dk == 3.0

    tab.delete_btn.click()
    assert tab.scenarios == [] and tab.current() is None


def test_a_scenario_can_be_stopped(window):
    tab = window.whatif_tab
    s = tab.new_scenario("Slow")
    tab.analysis_boxes["noise"].click()
    assert window.project.viewer_settings["scenario_analyses"] == ["noise"]
    tab.run()
    assert not tab.stop_btn.isHidden()
    tab.stop_btn.click()
    assert tab.wait(120)
    assert s.id not in tab.results and tab.status_of(s) == "Not run"
    assert not tab.run_btn.isHidden() and tab.run_btn.isEnabled()


def test_a_report_does_not_reuse_results_from_before_a_change(window):
    window.coupling_tab.run()
    assert window.coupling_tab.wait(300)
    assert window.current_result(window.coupling_tab) is not None
    window._apply_stackup({"Dielectric 2": {"dk": 3.0}})
    assert window.current_result(window.coupling_tab) is None


def test_report_from_window(window, tmp_path):
    from fysa.report import ReportSettings
    out = tmp_path / "r.html"
    thread = generate_report_for_test(window, out, ReportSettings(z0_target=30.0))
    assert thread is not None
    import time
    end = time.monotonic() + 300
    from PySide6.QtWidgets import QApplication
    while window.last_report is None and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert window.last_report == out
    html = out.read_text(encoding="utf-8")
    assert "Trace impedance" in html and "P1V_TRACE" in html
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").report_settings["z0_target"] == 30.0


def generate_report_for_test(window, out, settings):
    from fysa.viewer.report_dialog import generate_report
    return generate_report(window, str(out), settings, open_after=False)
