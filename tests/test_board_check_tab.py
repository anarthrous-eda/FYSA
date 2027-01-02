"""The Board check tab, on the demo board."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QInputDialog  # noqa: E402

from fysa.boardcheck import CheckSetup  # noqa: E402
from .test_example_board import demo  # noqa: E402, F401
from .test_results_views import qapp  # noqa: E402, F401


@pytest.fixture
def tab(demo):  # noqa: F811
    t = demo.check_tab
    demo.project.board_check = {}
    demo.tabs.setCurrentWidget(t)
    t.run()
    assert t.wait(300)
    return t


def settle(tab):
    """Let a change made in the tree take effect."""
    from PySide6.QtWidgets import QApplication
    for _ in range(3):
        QApplication.processEvents()
        assert tab.wait(120)


def row_of(tab, rule_id, key=""):
    for i in range(tab.tree.topLevelItemCount()):
        g = tab.tree.topLevelItem(i)
        for j in range(g.childCount()):
            it = g.child(j)
            for x in (it, *(it.child(k) for k in range(it.childCount()))):
                if x.data(0, Qt.ItemDataRole.UserRole) == (rule_id, key):
                    return x
    raise KeyError(rule_id)


def pick(tab, rule_id):
    key = next(k for k, f in tab._by_key.items() if f.rule_id == rule_id)
    tab.findings.select_keys([key])
    return tab._by_key[key]


def test_a_run_fills_every_page(tab, demo):  # noqa: F811
    r = tab.result
    assert len(r.checks) == 48 and tab.findings.table.rowCount() == len(r.open) > 0
    assert tab.nets.table.rowCount() == len(r.net_groups) > 0
    assert tab.parts.table.rowCount() == len(r.part_kinds) > 0
    assert row_of(tab, "X2").text(1).endswith("fail")
    assert "not checked" in row_of(tab, "E7").text(1) and "crystal" in row_of(tab, "E7").text(5)
    assert demo._results_state[demo._tab_check] == ""
    assert len(demo.canvas.violations) == sum(len(f.spots) for f in r.open)


def test_a_finding_is_shown_on_the_board(tab, demo):  # noqa: F811
    f = pick(tab, "X2")
    assert demo.canvas.focus_violation == (f.x, f.y)
    assert len(demo.canvas.overlay_lines) and set(demo.selection_names()) == set(f.nets)
    assert "What to do" in tab.detail.text() and f.source in tab.detail.text()
    assert not tab.tab_btn.isHidden()
    tab.tab_btn.click()
    assert demo.tabs.currentWidget() is demo.coupling_tab


def test_accepting_and_taking_back(tab, demo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("short run", True))
    before = len(tab.result.open)
    f = pick(tab, "X2")
    tab.accept_btn.click()
    assert f.accepted == "short run" and len(tab.result.open) == before - 1
    assert row_of(tab, "X2").text(1).endswith("pass")
    assert CheckSetup.of(demo.project).accepted[f.key].note == "short run"
    tab.run()
    assert tab.wait(300) and len(tab.result.open) == before - 1
    tab.show_accepted.setChecked(True)
    pick(tab, "X2")
    assert tab.accept_btn.text() == "Take back" and "short run" in tab.detail.text()
    tab.accept_btn.click()
    assert len(tab.result.open) == before and not CheckSetup.of(demo.project).accepted
    tab.show_accepted.setChecked(False)


def test_a_limit_runs_only_its_own_check_again(tab, demo):  # noqa: F811
    others = {c.rule.id: c for c in tab.result.checks}
    row_of(tab, "X2", "height").setText(3, "0,5")
    settle(tab)
    now = {c.rule.id: c for c in tab.result.checks}
    assert now["X2"].status == "PASS" and now["X2"] is not others["X2"]
    assert all(now[k] is others[k] for k in now if k != "X2")
    assert row_of(tab, "X2", "height").text(5) == "Yours"
    row_of(tab, "X2", "height").setText(3, "nonsense")
    settle(tab)
    assert row_of(tab, "X2", "height").text(3) == "0.5"
    tab.reset_btn.click()
    settle(tab)
    assert tab._check("X2").status == "FAIL" and not demo.project.board_check


def test_a_check_and_a_group_can_be_switched_off(tab, demo):  # noqa: F811
    row_of(tab, "X2").setCheckState(0, Qt.CheckState.Unchecked)
    settle(tab)
    assert tab._check("X2") is None and "switched off" in row_of(tab, "X2").text(1)
    row_of(tab, "X2").setCheckState(0, Qt.CheckState.Checked)
    settle(tab)
    assert tab._check("X2").status == "FAIL"
    tab.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Unchecked)
    settle(tab)
    assert not any(c.rule.id.startswith("S") for c in tab.result.checks)
    assert len(CheckSetup.of(demo.project).off) == 9


def test_sorting_a_net_by_hand_asks_for_another_run(tab, demo):  # noqa: F811
    tab.nets.select_keys(["SPI_SCK"])
    tab.net_kind.setCurrentText("other")
    tab._sort_nets()
    assert CheckSetup.of(demo.project).nets == {"SPI_SCK": "other"}
    assert demo._results_state[demo._tab_check] == "stale" and tab.stale
    tab.run()
    assert tab.wait(300) and tab.result.net_groups["SPI_SCK"][0] == "other" and not tab.stale
    tab.net_kind.setCurrentText("as FYSA sorts it")
    tab.nets.select_keys(["SPI_SCK"])
    tab._sort_nets()
    assert not demo.project.board_check


def test_the_report_takes_the_tabs_result(tab, demo):  # noqa: F811
    from fysa.report import ReportSettings, build_report
    r = build_report(demo.board, demo.project, ReportSettings(include_coupling=False),
                     board_check=tab.result)
    sec = {s.id: s for s in r.sim_sections}
    assert len(sec["board_check"].rows) == len(tab.result.findings)
    assert len(sec["board_check_list"].rows) == 48
    assert any("Board check X2" in f.title and f.severity == "FAIL" for f in r.findings)


# --- limit profiles ----------------------------------------------------------------

@pytest.fixture
def profiles(tab, monkeypatch, tmp_path):
    """The tab with none of the user's profiles, and its questions answered:
    ``say`` maps the kind of question to its answer."""
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from fysa.boardcheck import profiles as pf
    monkeypatch.setattr(pf, "store_path", lambda: tmp_path / "mine.json")
    say = {"name": "", "question": QMessageBox.StandardButton.Yes, "asked": [], "warned": []}
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: (say["name"], True))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **_k: say["asked"].append(a[2]) or say["question"])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: say["warned"].append(a[2]))
    for which in ("getSaveFileName", "getOpenFileName"):
        monkeypatch.setattr(QFileDialog, which,
                            lambda *_a, **_k: (str(tmp_path / "file.json"), ""))
    tab._fill_profiles()
    return say


def choose(tab, name):
    i = tab.profile.findData(name)
    tab.profile.setCurrentIndex(i)
    tab.profile.activated.emit(i)
    settle(tab)


def test_profiles_are_saved_and_picked(tab, demo, profiles):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox

    from fysa.boardcheck import profiles as pf
    assert tab.profile.currentText() == pf.OWN and not tab.export_btn.isEnabled()
    row_of(tab, "X2", "height").setText(3, "0.5")
    settle(tab)
    assert tab.profile.currentText() == "Not saved as a profile"
    profiles["name"] = "Lenient"
    tab.save_as_btn.click()
    assert pf.load() == {"Lenient": {"X2.height": 0.5}}
    assert tab.profile.currentText() == "Lenient" and not tab.save_btn.isEnabled()
    choose(tab, "")
    assert not demo.project.board_check and tab._check("X2").status == "FAIL"
    others = {c.rule.id: c for c in tab.result.checks}
    row_of(tab, "X1").setCheckState(0, Qt.CheckState.Unchecked)
    settle(tab)
    choose(tab, "Lenient")
    now = {c.rule.id: c for c in tab.result.checks}
    assert now["X2"].status == "PASS" and CheckSetup.of(demo.project).off == {"X1"}
    assert all(now[k] is others[k] for k in now if k != "X2")       # only X2 was run again
    assert not profiles["asked"]

    row_of(tab, "X2", "height").setText(3, "0.6")
    settle(tab)
    assert tab.profile.currentText() == "Lenient (changed)"
    profiles["question"] = QMessageBox.StandardButton.Cancel
    choose(tab, "")
    assert tab.profile.currentText() == "Lenient (changed)" and len(profiles["asked"]) == 1
    profiles["question"] = QMessageBox.StandardButton.Discard
    choose(tab, "Lenient")
    assert CheckSetup.of(demo.project).limits == {"X2.height": 0.5}
    row_of(tab, "X2", "height").setText(3, "0.7")
    settle(tab)
    profiles["question"] = QMessageBox.StandardButton.Save
    choose(tab, "")
    assert pf.load() == {"Lenient": {"X2.height": 0.7}} and tab.profile.currentText() == pf.OWN


def test_a_profile_is_renamed_and_deleted(tab, demo, profiles):  # noqa: F811
    from fysa.boardcheck import profiles as pf
    pf.save({"A": {"X2.height": 0.5}, "B": {}})
    tab._fill_profiles()
    choose(tab, "A")
    profiles["name"] = "b"
    tab.rename_btn.click()
    assert set(pf.load()) == {"A", "B"} and "named B" in profiles["warned"][0]
    profiles["name"] = "a"
    tab.rename_btn.click()
    assert set(pf.load()) == {"a", "B"} and tab.profile.currentText() == "a"
    tab.delete_btn.click()
    assert set(pf.load()) == {"B"}
    assert CheckSetup.of(demo.project).to_dict() == {"limits": {"X2.height": 0.5}}
    demo.project.board_check["profile"] = "Theirs"
    tab._fill_profiles()
    assert tab.profile.currentText() == "Theirs (not in your profiles)"
    demo.project.board_check = {}


def test_profiles_are_exported_and_imported(tab, demo, profiles, monkeypatch,  # noqa: F811
                                            tmp_path):
    from PySide6.QtWidgets import QDialog

    from fysa.boardcheck import profiles as pf
    from fysa.viewer.check_profiles_dialog import ExportProfilesDialog, ImportProfilesDialog
    shown = []

    def accept(dlg):
        shown.append(dlg)
        if isinstance(dlg, ImportProfilesDialog):
            for row in range(dlg.incoming.rowCount()):
                dlg.incoming.item(row, 0).setCheckState(Qt.CheckState.Checked)
        return QDialog.DialogCode.Accepted
    for cls in (ExportProfilesDialog, ImportProfilesDialog):
        monkeypatch.setattr(cls, "exec", accept)
    pf.save({"A": {"X2.height": 0.5}})
    tab._fill_profiles()
    tab.export_btn.click()                          # only one: nothing to choose
    assert not shown and set(pf.read(tmp_path / "file.json").profiles) == {"A"}
    pf.save({"A": {"X2.height": 0.5}, "B": {}})
    tab.export_btn.click()
    assert len(shown) == 1 and set(pf.read(tmp_path / "file.json").profiles) == {"A", "B"}

    pf.save({"A": {"X2.height": 3.5}, "C": {}})
    tab._fill_profiles()
    choose(tab, "A")
    assert tab._check("X2").status == "FAIL"
    tab.import_btn.click()                          # the board goes along with its profile
    settle(tab)
    assert pf.load() == {"A": {"X2.height": 0.5}, "B": {}, "C": {}}
    assert tab.profile.currentText() == "A" and tab._check("X2").status == "PASS"

    row_of(tab, "X2", "height").setText(3, "0.6")
    settle(tab)
    tab.import_btn.click()                          # but keeps limits changed on it
    settle(tab)
    assert CheckSetup.of(demo.project).limits == {"X2.height": 0.6}
    (tmp_path / "file.json").write_text("{}", encoding="utf-8")
    tab.import_btn.click()
    assert "not a board check profile file" in profiles["warned"][0]
