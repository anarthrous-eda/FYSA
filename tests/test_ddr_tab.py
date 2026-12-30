"""The Interfaces tab's DDR page, on the synthetic DDR3 board."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from fysa.project_file import ProjectFile  # noqa: E402
from fysa.sim.ddr import DdrCheck, group_verdict  # noqa: E402
from fysa.xnets import build_extended_nets  # noqa: E402

from .ddr_board import ddr_design  # noqa: E402


class _Main:
    def __init__(self, board):
        self.board, self.project = board, ProjectFile()
        self.xnets = build_extended_nets(board)


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app):
    from fysa.viewer.ddr_tab import DdrTab
    said: list[str] = []
    tab = DdrTab(_Main(ddr_design({"DDR3_DQ3": 8.0}).board()), said.append, lambda: "x",
                 lambda: "")
    tab.clear()
    tab.simulate.setChecked(False)
    tab.said = said

    def go(start=tab.run) -> None:
        start()
        assert tab.wait(60)
        app.processEvents()
        assert tab.wait(60)
        app.processEvents()
    tab.go = go
    return tab


def _column(table, col: int) -> list[str]:
    return [table.item(r, col).text() for r in range(table.rowCount())]


def _choose(combo, data) -> None:
    combo.setCurrentIndex(combo.findData(data))
    combo.activated.emit(combo.currentIndex())


def test_rows_nets_and_setup(page):
    main = page.main
    assert page.count_on(main.board, main.project, main.xnets) == 1
    page.go()
    assert _column(page.groups.table, 1) == ["Byte lane 0", "Byte lane 1", "Clock, address",
                                             "Clock, address"]
    assert [t.split()[-1] for t in _column(page.groups.table, 3)] == [
        "warning", "pass", "pass", "pass"]
    # 8 mm of extra trace on DQ3 is what the skew shows.
    skews = dict(zip(_column(page.nets.table, 0), _column(page.nets.table, 4), strict=True))
    assert float(skews["DDR3_DQ3"]) > 40 and abs(float(skews["DDR3_DQ0"])) < 0.1
    assert "DQ to DQS skew" in page.groups.table.item(0, 11).text()
    v = page.statuses()
    assert v["DDR3_DQ3"] == "WARN" and v["DDR3_DQ8"] == v["DDR3_A0"] == "PASS"

    # What is chosen is kept in the project and judged at once.
    page.go(lambda: _choose(page.speed, "1066"))
    page.go(lambda: _choose(page.training["write_levelling"], True))
    page.odt["memory"].setText("60")
    page.odt["memory"].setModified(True)
    page.go(lambda: page._on_odt("memory"))
    page.go(page.confirmed.click)
    assert main.project.ddr["interfaces"]["U1"] == {
        "speed": "1066", "training": {"write_levelling": True}, "odt_ohm": {"memory": 60.0},
        "confirmed": True}
    assert page.result.interfaces[0].timing.speed == "1066"
    assert page.speed.currentData() == "1066" and page.confirmed.isChecked()
    assert page.odt["memory"].text() == "60"


def test_parameters_and_roles_are_typed_in(page):
    main = page.main
    page.go()
    row = _column(page.params.table, 0).index("ctrl_tx_skew_ps")
    page.go(lambda: page.params.table.item(row, 2).setText("50"))
    assert main.project.ddr["interfaces"]["U1"]["params"] == {"ctrl_tx_skew_ps": 50.0}
    row = _column(page.params.table, 0).index("ctrl_tx_skew_ps")
    assert page.params.table.item(row, 3).text() == "50 ps"
    assert page.params.table.item(row, 4).text() == "typed in"
    page.params.table.item(row, 2).setText("abc")
    assert page.said and page.params.table.item(row, 2).text() == "50"

    row = _column(page.nets.table, 0).index("DDR3_DQ3")
    page.go(lambda: page.nets.table.item(row, 1).setText("none"))
    assert main.project.ddr["roles"] == {"DDR3_DQ3": "none"}
    assert "DDR3_DQ3" not in _column(page.nets.table, 0)
    page.role_net.setText("DDR3_DQ3")
    page.role.setText("dq:0")
    page.go(page._on_role_typed)
    assert "DDR3_DQ3" in _column(page.nets.table, 0)


def test_ddr4_without_its_timing_is_not_a_pass(page):
    page.go()
    page.go(lambda: _choose(page.standard, "ddr4"))
    assert not any("pass" in t for t in _column(page.groups.table, 3))
    assert "DDR3_DQ8" not in page.statuses()
    assert group_verdict([DdrCheck("x", "", "", "PASS", "")], False) == "UNCHECKED"


def test_a_board_without_memory_offers_the_setup(app):
    from fysa.viewer.ddr_tab import DdrTab
    board = ddr_design(rename={n: f"N{i}" for i, n in enumerate(
        ("DDR3_DQS0_P", "DDR3_DQS0_N", "DDR3_DQS1_P", "DDR3_DQS1_N"))}).board()
    tab = DdrTab(_Main(board), print, lambda: "x", lambda: "")
    tab.clear()
    tab.simulate.setChecked(False)
    assert tab.count_on(board, tab.main.project, tab.main.xnets) == 0
    tab.run()
    assert tab.wait(60)
    app.processEvents()
    assert tab.groups.table.rowCount() == 0 and "Setup" in tab.status.text()
    assert tab.controller.isEnabled() and not tab.standard.isEnabled()
    _choose(tab.controller, "U1")
    assert tab.wait(60)
    app.processEvents()
    assert tab.groups.table.rowCount() == 4 and tab.standard.isEnabled()


def test_eyes_are_drawn(page):
    page.simulate.setChecked(True)
    page.go()
    assert page.eye_net.count() == 9           # the worst, and 8 data nets
    assert page.eyes["write"].figure.axes and page.eyes["read"].figure.axes
    assert float(page.groups.table.item(0, 9).text()) > 0.5
