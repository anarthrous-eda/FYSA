"""USB, LVDS and MIPI links: what the names say, the checks and the page."""
from __future__ import annotations

import os

import pytest

from fysa.pair_links import (
    LinkSetup,
    LinksSetup,
    Role,
    pair_name,
    parse_lvds,
    parse_mipi,
    parse_usb,
    role_from_text,
)
from fysa.project_file import ProjectFile
from fysa.sim.pair_link import highest_text, run_pair_links
from fysa.xnets import build_extended_nets

from .pair_board import LVDS, MIPI, USB2, USB3, pair_design

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _run(page: str, pairs, setup: dict | None = None, **how):
    board = pair_design(pairs, **how).board()
    res = run_pair_links(page, board, ProjectFile(interfaces={page: setup or {}}),
                         build_extended_nets(board))
    assert len(res.links) == 1, res.skipped
    return res.links[0]


def _checks(r, name: str, step: int = 1) -> list[str]:
    return [c.status for c in r.steps[step - 1].checks if c.name == name]


@pytest.mark.parametrize("p, n, name", [
    ("USB_D_P", "USB_D_N", "USB_D"), ("USB_DP", "USB_DM", "USB_D"),
    ("/IO/LVDS_P0", "/IO/LVDS_N0", "LVDS_0"), ("CSI_D0+_J", "CSI_D0-_J", "CSI_D0_J")])
def test_the_name_two_legs_share(p, n, name):
    assert pair_name(p, n) == name


@pytest.mark.parametrize("name, got", [
    ("USB_D", ("USB", "usb2", Role("d"))), ("USB3-0-D", ("USB3-0", "usb2", Role("d"))),
    ("USB3-0-TX", ("USB3-0", "usb3", Role("tx"))), ("USB_SSRX", ("USB", "usb3", Role("rx"))),
    ("TYPEC_SSTX_J_C2B", ("TYPEC", "usb3", Role("tx"))),
    ("USB_TX2", ("USB", "usb3", Role("tx", 2))), ("HUB_USB", ("HUB_USB", "usb2", Role("d"))),
    ("CLOCK_USB", None), ("PCIE_TX0", None), ("ETH_RX", None)])
def test_usb_names(name, got):
    assert parse_usb(name) == got


def test_lvds_names():
    assert parse_lvds("LVDS_CLK_J") == ("LVDS", "lvds", Role("clk"))
    assert parse_lvds("UD0_LVDS3") == ("UD0_LVDS", "lvds", Role("d", 3))
    assert parse_lvds("DM1_L.LVDSCLK") == ("DM1_L.LVDS", "lvds", Role("clk"))
    assert parse_lvds("PANEL_D1") is None
    assert parse_lvds("PANEL_D1", "lvds") == ("PANEL", "lvds", Role("d", 1))


def test_mipi_names():
    assert parse_mipi("CSI0_D1") == ("CSI0", "mipi", Role("d", 1))
    assert parse_mipi("DPHY1_C") == ("DPHY1", "mipi", Role("clk"))
    assert parse_mipi("TRACK_CAM0_D_PLD") == ("TRACK_CAM0", "mipi", Role("d", 0))
    assert parse_mipi("MIPI_CSI_CLK") == ("MIPI_CSI", "mipi", Role("clk"))
    assert parse_mipi("HS_LINK_EQ_MIPI") is None and parse_mipi("CAMERA_D0") is None


def test_role_text():
    assert role_from_text(" D:3 ") == Role("d", 3) and role_from_text("clk") == Role("clk")
    assert not any(role_from_text(t) for t in ("", "d:x", "clk:1", "lane"))


def test_setup_drops_what_it_cannot_use():
    d = {"links": {"A": {"share": 0.5, "want": 2, "board": "port", "skew_s": 1e-10},
                   "B": {"share": 7, "want": 9, "board": "x", "rate_bps": True}, "C": 3},
         "pairs": {"P": {"role": "d:1"}, "Q": {"role": "what"}, "R": 1}}
    s = LinksSetup.from_dict(d)
    assert s.links["A"] == LinkSetup(share=0.5, want=2, board="port", skew_s=1e-10)
    assert s.links["B"] == LinkSetup() and list(s.pairs) == ["P"]
    assert LinksSetup.from_dict(s.to_dict()).to_dict() == s.to_dict()
    assert LinksSetup.from_dict([1]).to_dict() == {}


def test_setup_is_kept_by_page():
    p = ProjectFile()
    assert LinksSetup({"A": LinkSetup(want=1)}).store(p, "usb")
    assert not LinksSetup({"A": LinkSetup(want=1)}).store(p, "usb")
    assert p.interfaces == {"usb": {"links": {"A": {"want": 1}}}}
    assert LinksSetup().store(p, "usb") and p.interfaces == {}


def test_usb2_to_a_connector_is_held_to_the_eye_mask():
    r = _run("usb", USB2, connector=True, extra_mm={"USB_D_N": 3.0})
    assert r.link.connector == "J1" and r.link.name == "USB"
    p = r.pairs[0]
    assert p.length_mm == pytest.approx(41.5, abs=0.1)
    assert p.skew_s == pytest.approx(3e-3 / 3e8 * 1.9, rel=0.2)
    eye = r.steps[0].eyes["D+/D-"]
    assert eye.mask is not None and eye.mask.judged and _checks(r, "Eye") == ["PASS"]
    # Away from a connector the mask does not apply: the guide's height and width do.
    assert "Eye height" in {c.name for c in _run("usb", USB2).steps[0].checks}


def test_protection_part():
    r = _run("usb", USB2, connector=True, esd=True)
    assert r.link.pairs[0].extras == ["D1"] and r.link.ends == ("U1", "J1")
    assert _checks(r, "ESD protection") == ["INFO"] and r.pairs[0].unknown == ["D1"]
    small = _run("usb", USB2, {"links": {"USB": {"extra_f": 1e-12}}}, connector=True, esd=True)
    big = _run("usb", USB2, {"links": {"USB": {"extra_f": 10e-12}}}, connector=True, esd=True)
    assert _checks(small, "ESD protection") == ["PASS"]
    assert _checks(big, "ESD protection") == ["WARN"]
    hz = 240e6
    assert big.pairs[0].at(big.pairs[0].rl_db, hz) < small.pairs[0].at(small.pairs[0].rl_db, hz) - 6


def test_a_choke_joins_the_two_halves():
    plain, choked = _run("usb", USB2), _run("usb", USB2, choke=True)
    assert len(choked.link.pairs[0].hops) == 2 and choked.link.pairs[0].others == ["L1"]
    assert choked.link.ends == plain.link.ends
    # 1 mm of the way is inside the choke.
    assert choked.pairs[0].length_mm == pytest.approx(plain.pairs[0].length_mm - 1, abs=0.1)
    assert choked.pairs[0].delay_s == pytest.approx(plain.pairs[0].delay_s * 39 / 40, rel=0.02)
    assert any("filter" in n for n in choked.notes)


def test_usb3_loss_and_coupling():
    port = _run("usb", USB3, connector=True, cap="100nF")
    assert [g.allowed_db for g in port.steps] == [6.5, 8.5]
    assert _checks(port, "AC coupling") == ["PASS"]
    whole = _run("usb", USB3, cap="100nF")
    assert [g.allowed_db for g in whole.steps] == [20.0, 23.0]
    assert _checks(whole, "AC coupling") == ["FAIL"]            # none on the way back
    both = _run("usb", USB3, cap="100nF", capped=("TX", "RX"))
    assert _checks(both, "AC coupling") == ["PASS"]
    assert _checks(_run("usb", USB3, connector=True), "AC coupling") == ["WARN"]
    assert "WARN" in _checks(_run("usb", USB3, connector=True, cap="1uF"), "AC coupling")
    share = _run("usb", USB3, {"links": {"USB": {"share": 0.01}}}, connector=True, cap="100nF")
    assert share.verdict == "FAIL" and highest_text(share) == "none: Gen 1 fails"


def test_usb3_skew_stops_gen_2():
    """1.2 mm of outer-layer trace is about 7 ps: over 5 ps and under 10."""
    r = _run("usb", USB3, connector=True, cap="100nF", extra_mm={"USB_SSRX_N": 1.2})
    assert r.highest.step.number == 1 and "Skew in the pair of Lane 0 RX" in r.next_limit
    assert r.pair_verdict(r.link.pairs[0]) != "FAIL"


def test_lvds_termination():
    good = _run("lvds", LVDS, term="100R")
    assert _checks(good, "Termination") == ["PASS"] * 3
    assert _checks(good, "Termination distance") == ["PASS"] * 3
    a, b = good.pairs[0].term_mm["R1"]
    assert (a, b) == (pytest.approx(39, abs=0.2), pytest.approx(1, abs=0.2))
    # The resistor is the matched load the loss is read into, not a second one.
    bare = _run("lvds", LVDS)
    assert good.pairs[0].il_db[-50] == pytest.approx(bare.pairs[0].il_db[-50], abs=0.05)
    assert _checks(bare, "Termination") == ["WARN"] * 3
    assert _checks(_run("lvds", LVDS, {"links": {"LVDS": {"termination": "inside"}}}),
                   "Termination") == ["PASS"] * 3
    assert _checks(_run("lvds", LVDS, {"links": {"LVDS": {"termination": "board"}}}),
                   "Termination") == ["FAIL"] * 3
    assert _checks(_run("lvds", LVDS, connector=True), "Termination") == ["INFO"] * 3
    assert _checks(_run("lvds", LVDS, term="220R"), "Termination") == ["FAIL"] * 3
    assert _checks(_run("lvds", LVDS, term="100R", term_at_mm=11.0),
                   "Termination distance") == ["WARN"] * 3
    assert _checks(_run("lvds", LVDS, term="100R", term_at_mm=15.0),
                   "Termination distance") == ["FAIL"] * 3


def test_lvds_skew_to_the_clock():
    """30 mm is about 180 ps: over a tenth of a 655 Mb/s bit."""
    longer = {"LVDS_D1_P": 30.0, "LVDS_D1_N": 30.0}
    r = _run("lvds", LVDS, extra_mm=longer, term="100R", term_at_mm=1.0)
    assert _checks(r, "Skew to the clock") == ["PASS", "WARN"]
    own = _run("lvds", LVDS, {"links": {"LVDS": {"skew_s": 1e-10}}}, extra_mm=longer)
    assert _checks(own, "Skew to the clock") == ["PASS", "FAIL"]
    slow = _run("lvds", LVDS, {"links": {"LVDS": {"rate_bps": 100e6}}}, extra_mm=longer)
    assert slow.steps[0].step.label == "100 Mb/s"
    assert _checks(slow, "Skew to the clock") == ["PASS", "PASS"]


def test_mipi_speed_follows_the_skew_to_the_clock():
    """6 mm is about 36 ps: in 0.075 UI at 1.5 Gb/s and not at 2.5."""
    assert _run("mipi", MIPI).highest.step.label == "4.5 Gb/s"
    r = _run("mipi", MIPI, extra_mm={"CSI0_D1_P": 6.0, "CSI0_D1_N": 6.0})
    assert r.highest.step.label == "1.5 Gb/s"
    assert "Skew to the clock of Data 1" in r.next_limit
    none = _run("mipi", {k: v for k, v in MIPI.items() if k != "CLK"})
    assert _checks(none, "Skew to the clock") == ["INFO"]


def test_other_pairs_are_left_alone():
    board = pair_design({"TX": ("PCIE_TX0_P", "PCIE_TX0_N"), "E": ("ETH_TX_P", "ETH_TX_N")}).board()
    x = build_extended_nets(board)
    for page in ("usb", "lvds", "mipi"):
        assert not run_pair_links(page, board, None, x).links
    by_hand = ProjectFile(interfaces={"lvds": {"pairs": {
        "ETH_TX_P": {"n": "ETH_TX_N", "role": "d:0"}}}})
    res = run_pair_links("lvds", board, by_hand, x)
    assert [r.link.pairs[0].nets for r in res.links] == [("ETH_TX_P", "ETH_TX_N")]


class _Main:
    def __init__(self, board):
        self.board, self.project = board, ProjectFile()
        self.xnets = build_extended_nets(board)


def test_page():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.pair_link_tab import LvdsTab
    app = QApplication.instance() or QApplication([])
    said: list[str] = []
    window = _Main(pair_design(LVDS, extra_mm={"LVDS_D1_P": 30.0, "LVDS_D1_N": 30.0}).board())
    page = LvdsTab(window, said.append, lambda: "x", lambda: "")
    page.clear()

    def go(start) -> None:
        start()
        assert page.wait(60)
        app.processEvents()
        assert page.wait(60)
        app.processEvents()

    def column(table, c: int) -> list[str]:
        return [table.table.item(r, c).text() for r in range(table.table.rowCount())]

    def type_in(key: str, text: str) -> None:
        page.numbers[key][0].setText(text)
        page.numbers[key][0].editingFinished.emit()
    assert page.count_on(window.board, window.project, window.xnets) == 1
    go(page.run)
    assert column(page.pairs, 0) == ["Clock", "Data 0", "Data 1"]
    assert column(page.links, 5) == ["655 Mb/s, with warnings"]
    assert float(column(page.pairs, 7)[2]) == pytest.approx(180, rel=0.2)
    go(lambda: type_in("skew_s", "100"))
    assert window.project.interfaces["lvds"]["links"]["LVDS"] == {"skew_s": pytest.approx(1e-10)}
    assert page.statuses()["LVDS_D1_P"] == "FAIL"
    go(lambda: type_in("rate_bps", "200"))
    assert page.step.currentText() == "200 Mb/s"
    type_in("extra_f", "-3")
    assert said and page.numbers["extra_f"][0].text() == ""
    go(lambda: page.pairs.table.item(2, 1).setText("none"))
    assert column(page.pairs, 0) == ["Clock", "Data 0"]
    assert page.statuses()["LVDS_D0_P"] == "WARN"               # no termination said
    page.clear()
    assert page.links.table.rowCount() == 0
