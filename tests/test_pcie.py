"""PCI Express links: what the names say, the checks, the command and the page."""
from __future__ import annotations

import json
import os

import pytest

from fysa.cli import main
from fysa.pcie_links import LinkSetup, PcieSetup, Role, parse_name, role_from_text
from fysa.project_file import ProjectFile
from fysa.sim.pcie import GENERATIONS, highest_text, run_pcie
from fysa.xnets import build_extended_nets

from .pcie_board import pcie_design, write_kicad

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _run(lanes: int = 1, setup: dict | None = None, **how):
    board = pcie_design(lanes, **how).board()
    res = run_pcie(board, ProjectFile(pcie=setup or {}), build_extended_nets(board))
    assert len(res.links) == 1
    return res.links[0]


def _checks(r, gen: int, name: str) -> list[str]:
    return [c.status for c in r.gens[gen - 1].checks if c.name == name]


@pytest.mark.parametrize("name, stem, role", [
    ("PCIE_TX0_P", "PCIE", Role("tx", 0)), ("PCIE_TX2_C_P", "PCIE", Role("tx", 2)),
    ("/High speed/PCIE_RX_N", "PCIE", Role("rx", 0)), ("PCIE1_TXP3", "PCIE1", Role("tx", 3)),
    ("PETp0", "PCIe", Role("tx", 0)), ("PERn11", "PCIe", Role("rx", 11)),
    ("PCIE_L2_TX_P", "PCIE", Role("tx", 2)), ("PEX_TXD1_N", "PEX", Role("tx", 1)),
    ("PCIE_LANE3_RXP", "PCIE", Role("rx", 3)), ("PCIE_REFCLK_P", "PCIe", Role("clk"))])
def test_names_of_lanes(name, stem, role):
    assert parse_name(name) == (stem, role)


@pytest.mark.parametrize("name", ["USB_TX0_P", "PCIE_nRST", "PCIE_PERST", "PCIE_PERST0", "PCIE_WAKE",
                                  "SPECIAL_TX", "PERST0", "OPERA1", "ETH_RX_N"])
def test_names_that_are_not_lanes(name):
    assert parse_name(name) is None


def test_a_net_class_can_say_it_is_pcie():
    assert parse_name("SSD_TX1_P") is None
    assert parse_name("SSD_TX1_P", says_pcie=True) == ("SSD", Role("tx", 1))


def test_role_text():
    assert role_from_text(" TX:3 ") == Role("tx", 3) and role_from_text("rx") == Role("rx", 0)
    assert role_from_text("none") == Role("none")
    assert not any(role_from_text(t) for t in ("", "tx:x", "clk:1", "lane"))


def test_setup_drops_what_it_cannot_use():
    d = {"links": {"A": {"share": 0.5, "want": 4, "board": "card"},
                   "B": {"share": 7, "want": 9, "board": "x"}, "C": 3},
         "pairs": {"P": {"role": "tx:0", "n": "N"}, "Q": {"role": "?"}}}
    s = PcieSetup.from_dict(d)
    assert s.links == {"A": LinkSetup("card", 0.5, 4), "B": LinkSetup()}
    assert s.to_dict() == {"links": {"A": d["links"]["A"]}, "pairs": {"P": d["pairs"]["P"]}}


def test_a_link_on_one_board():
    r = _run(2)
    assert (r.link.name, r.link.ends, r.link.width, r.link.board) == (
        "PCIE", ("U1", "U2"), 2, "whole")
    assert [p.pair.name for p in r.pairs] == ["Lane 0 TX", "Lane 0 RX", "Lane 1 TX", "Lane 1 RX"]
    assert r.link.clock is not None and r.link.clock.nets[0] == "PCIE_REFCLK_P"
    p = r.pairs[0]
    assert p.pair.nets == ("PCIE_TX0_P", "PCIE_TX0_N")
    assert set(p.pair.p_nets) == {"PCIE_TX0_P", "PCIE_TX0_C_P"}
    assert p.length_mm == pytest.approx(59.4, abs=0.1) and p.skew_s == pytest.approx(0, abs=1e-14)
    loss = [p.at(p.il_db, g.nyquist_hz) for g in GENERATIONS]
    assert loss == sorted(loss) and 0 < loss[0] < 1 and loss[-1] < 10
    assert [g.verdict for g in r.gens] == ["PASS"] * 5
    assert highest_text(r) == "Gen 5 (32 GT/s)" and r.next_limit == ""


def test_loss_follows_the_length():
    a, b = _run().pairs[1], _run(length_mm=120.0).pairs[1]
    for g in GENERATIONS[:3]:
        assert b.at(b.il_db, g.nyquist_hz) / a.at(a.il_db, g.nyquist_hz) == pytest.approx(
            2.0, abs=0.35)


def test_skew_limits_the_generation():
    # 1 mm of microstrip is about 5.7 ps, so 11.4 ps: over Gen 3's 10 ps.
    r = _run(extra_mm={"PCIE_TX0_N": 2.0})
    assert r.pairs[0].skew_s == pytest.approx(11.4e-12, abs=0.8e-12)
    assert _checks(r, 2, "Skew in the pair") == ["PASS", "PASS"]
    assert _checks(r, 3, "Skew in the pair") == ["FAIL", "PASS"]
    assert r.highest is not None and r.highest.gen.number == 2
    assert r.next_limit.startswith("Gen 3: Skew in the pair of Lane 0 TX")
    best = [r.lane_highest(p.pair) for p in r.pairs]
    assert best[0] == GENERATIONS[1] and best[1] == GENERATIONS[4]


def test_missing_capacitors_fail_a_link_on_one_board():
    r = _run(caps=False)
    assert r.highest is None and r.verdict == "FAIL"
    assert _checks(r, 1, "AC coupling") == ["FAIL", "FAIL"]


def test_capacitor_value_by_generation():
    r = _run(cap="100nF")
    assert _checks(r, 2, "AC coupling") == ["PASS"]
    assert set(_checks(r, 3, "AC coupling")) == {"WARN"}


def test_a_slot_has_one_direction_of_capacitors():
    r = _run(slot=True)
    assert (r.link.ends, r.link.board, r.link.connector) == (("U1", "J1"), "system", "J1")
    assert _checks(r, 4, "AC coupling") == ["PASS"]
    assert r.gens[3].allowed_db == 13.5
    # No split of the budget was found below Gen 3: the loss is not judged.
    assert r.gens[0].verdict == "UNCHECKED"
    none = _run(slot=True, caps=False)
    assert _checks(none, 4, "AC coupling") == ["WARN"]


def test_what_the_user_sets():
    r = _run(slot=True, setup={"links": {"PCIE": {"share": 0.05, "want": 4}}})
    assert r.gens[3].allowed_db == pytest.approx(1.4) and r.verdict == "FAIL"
    assert r.gens[0].allowed_db == pytest.approx(0.66)
    assert _run(slot=True, setup={"links": {"PCIE": {"board": "card"}}}).gens[3].allowed_db == 8.0


def test_a_pair_can_be_left_out():
    r = _run(2, setup={"pairs": {"PCIE_RX1_P": {"role": "none"}}})
    assert [p.pair.name for p in r.pairs] == ["Lane 0 TX", "Lane 0 RX", "Lane 1 TX"]
    assert r.link.width == 1 and "WARN" in _checks(r, 1, "Lanes")


def test_command_report_and_project(tmp_path, capsys):
    board = write_kicad(tmp_path, 1)
    assert main(["pcie", str(board), "--want", "PCIE=4", "--share", "PCIE=60%", "--save"]) == 0
    out = capsys.readouterr().out
    assert "Highest generation: Gen 4" in out and "60% of the channel's 28 dB" in out
    saved = json.loads(board.with_suffix(".fysa").read_text(encoding="utf-8"))["pcie"]
    assert saved == {"links": {"PCIE": {"share": 0.6, "want": 4}}}
    assert main(["pcie", str(board), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["links"][0]["highest_generation"] == 4 and doc["links"][0]["width"] == 1
    with pytest.raises(SystemExit):
        main(["pcie", str(board), "--want", "PCIE=6"])
    assert main(["report", str(board), "--pcie", "--json"]) == 0
    text = capsys.readouterr().out
    assert "PCIe links: each generation" in text and "PCIe links: lanes" in text


class _Main:
    def __init__(self, board):
        self.board, self.project = board, ProjectFile()
        self.xnets = build_extended_nets(board)


def test_page():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.pcie_tab import PcieTab
    app = QApplication.instance() or QApplication([])
    said: list[str] = []
    window = _Main(pcie_design(2, extra_mm={"PCIE_TX0_N": 2.0}).board())
    page = PcieTab(window, said.append, lambda: "x", lambda: "")
    page.clear()

    def go(start) -> None:
        start()
        assert page.wait(60)
        app.processEvents()
        assert page.wait(60)
        app.processEvents()

    def column(table, c: int) -> list[str]:
        return [table.table.item(r, c).text() for r in range(table.table.rowCount())]
    assert page.count_on(window.board, window.project, window.xnets) == 1
    go(page.run)
    assert column(page.links, 5) == ["Gen 2 (5 GT/s)"]
    assert "Skew" in column(page.links, 7)[0]
    assert column(page.lanes, 0) == ["Lane 0 TX", "Lane 0 RX", "Lane 1 TX", "Lane 1 RX"]
    assert column(page.lanes, 4)[:2] == ["Gen 2 (5 GT/s)", "Gen 5 (32 GT/s)"]
    page.gen.setCurrentIndex(2)
    assert any("fail" in t for t in column(page.checks, 4))
    go(lambda: (page.want.setCurrentIndex(3), page.want.activated.emit(3)))
    assert window.project.pcie == {"links": {"PCIE": {"want": 3}}}
    assert page.statuses()["PCIE_TX0_P"] == "FAIL" and page.statuses()["PCIE_RX0_P"] == "PASS"
    page.share.setText("150")
    page.share.editingFinished.emit()
    assert said and page.share.text() == ""
    row = column(page.lanes, 0).index("Lane 1 RX")
    go(lambda: page.lanes.table.item(row, 1).setText("none"))
    assert window.project.pcie["pairs"] == {"PCIE_RX1_P": {"role": "none"}}
    assert "Lane 1 RX" not in column(page.lanes, 0)
    page.clear()
    assert page.links.table.rowCount() == 0
