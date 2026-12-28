"""DDR memory interface timing: net roles, interface recognition, flight
times and skews against constructed lengths, fly-by and tree routing,
margins against hand-worked numbers, the strobe's position, the command
line and its JSON, the Checklist and the report."""
from __future__ import annotations

import json

import pytest

from fysa import ddr_data
from fysa import readiness as rd
from fysa.cli import main
from fysa.ddr_roles import DdrSetup, InterfaceSetup, parse_net_name, recognise, role_from_text
from fysa.project_file import ProjectFile
from fysa.sim.ddr import (
    FLYBY,
    P2P,
    READ,
    TREE,
    WRITE,
    composite_window,
    net_flights,
    package_delay,
    read_pin_delays,
    result_doc,
    run_ddr,
    strobe_positions,
)
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance
from fysa.xnets import build_extended_nets

from .ddr_board import ACA, LANE0, LANE1, STUB_MM, WIDTH_MM, ddr_design, write_kicad
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

UI = 625e-12            # DDR3-1600
TCK = 1250e-12


# --- net names -------------------------------------------------------------------------

@pytest.mark.parametrize("name, role", [
    # Xilinx MIG
    ("ddr3_dq[5]", "dq:0"), ("ddr3_dqs_p[1]", "dqs_p:1"), ("ddr3_dqs_n[1]", "dqs_n:1"),
    ("ddr3_addr[13]", "addr"), ("ddr3_ba[2]", "addr"), ("ddr3_ras_n", "cmd"),
    ("ddr3_ck_p[0]", "ck_p"), ("ddr3_ck_n[0]", "ck_n"), ("ddr3_cke[0]", "ctrl"),
    ("ddr3_cs_n[0]", "ctrl"), ("ddr3_dm[1]", "dm:1"), ("ddr3_odt[0]", "ctrl"),
    ("ddr3_reset_n", "other"), ("ddr4_act_n", "cmd"), ("ddr4_bg[0]", "addr"),
    ("ddr4_ck_t[0]", "ck_p"), ("ddr4_ck_c[0]", "ck_n"), ("ddr4_dqs_t[3]", "dqs_p:3"),
    ("ddr4_dqs_c[3]", "dqs_n:3"), ("ddr4_dm_dbi_n[2]", "dm:2"), ("ddr4_adr[16]", "addr"),
    # NXP i.MX
    ("DRAM_D12", "dq:1"), ("DRAM_SDQS0", "dqs_p:0"), ("DRAM_SDQS0_B", "dqs_n:0"),
    ("DRAM_DQM1", "dm:1"), ("DRAM_SDBA0", "addr"), ("DRAM_SDWE", "cmd"),
    ("DRAM_SDCKE0", "ctrl"), ("DRAM_SDCLK_0", "ck_p"), ("DRAM_SDCLK_0_B", "ck_n"),
    ("DRAM_SDODT0", "ctrl"),
    # TI
    ("DDR_D0", "dq:0"), ("DDR_DQSn0", "dqs_n:0"), ("DDR_DQM0", "dm:0"), ("DDR_CKn", "ck_n"),
    ("DDR_CSn0", "ctrl"), ("DDR_RASn", "cmd"), ("DDR_RESETn", "other"),
    # Intel
    ("mem_dq[3]", "dq:0"), ("mem_dqs_n[0]", "dqs_n:0"), ("mem_a[12]", "addr"),
    ("mem_ck_n[0]", "ck_n"), ("mem_we_n", "cmd"),
    # The memory's own ball names, ST's, KiCad's overbar and sheet paths
    ("DQ15", "dq:1"), ("LDQS", "dqs_p:0"), ("UDQS#", "dqs_n:1"), ("DDR_DQS0P", "dqs_p:0"),
    ("DDR_DQS0N", "dqs_n:0"), ("/DDR/DDR3_DQ9", "dq:1"), ("~{DDR_RAS}", "cmd"),
    ("DDR4_A14_WE_N", "addr"), ("DDR4_DQSL_C", "dqs_n:0"), ("FPGA_DDR3_DQ17", "dq:2"),
])
def test_ddr_names_are_recognised(name, role):
    got = parse_net_name(name)
    assert got is not None and got.text == role and got.strong


@pytest.mark.parametrize("name", [
    "SPI_MOSI", "USB_DP", "USB_DN", "ADC_IN3", "+3V3", "GND", "I2C_SDA", "UART_TX", "LED_A",
    "ETH_TXD0", "JTAG_TCK", "HDMI_D0_P", "SD_D0", "DQSEL", "CLKOUT", "ADDR_VALID", "VREF_DQ",
    "LCD_D0", "NetR1_2", "CAN_H", "DQS_EN", "MDIO", "CKE_LED", "ODT_SEL"])
def test_other_names_are_not(name):
    assert parse_net_name(name) is None


@pytest.mark.parametrize("name, role", [
    ("SPI_CLK", "ck_p"), ("SD_CLK", "ck_p"), ("PCIE_CLK_P", "ck_p"), ("A0", "addr"),
    ("WE", "cmd"), ("CK#", "ck_n"), ("A10/AP", "addr"), ("RAS#", "cmd"), ("CS#", "ctrl"),
    ("M_A10_AP", "addr")])
def test_bare_names_are_only_weak_evidence(name, role):
    got = parse_net_name(name)
    assert got is not None and got.text == role and not got.strong


def test_roles_as_typed():
    r = role_from_text("DQ:1")
    assert r is not None and (r.role, r.lane) == ("dq", 1)
    assert role_from_text("dqs_p").lane == 0 and role_from_text("ck_p").lane is None
    assert role_from_text("none").role == "none"
    assert role_from_text("ck_p:1") is None and role_from_text("clock") is None


# --- the interface ---------------------------------------------------------------------

EXTRA = {"DDR3_DQ3": 2.0, "DDR3_DQS0_N": 0.5, "DDR3_A1": 1.5, "DDR3_CK_P": 0.4}


@pytest.fixture(scope="module")
def flyby():
    board = ddr_design(EXTRA).board()
    return board, build_extended_nets(board)


@pytest.fixture(scope="module")
def static(flyby):
    board, x = flyby
    return run_ddr(board, ProjectFile(), x, simulate=False)


@pytest.fixture(scope="module")
def simulated(flyby):
    board, x = flyby
    return run_ddr(board, ProjectFile(), x)


def delay_per_mm(board) -> float:
    return trace_impedance(board.stackup, 1, WIDTH_MM).delay_ps_per_mm * 1e-12


def test_interface_is_recognised(flyby):
    board, x = flyby
    (i,) = recognise(board, ProjectFile(), x)
    assert i.controller == "U1" and i.memories == ["U2", "U3"] and i.standard == "ddr3"
    assert [(ln.index, ln.memory) for ln in i.lanes] == [(0, "U2"), (1, "U3")]
    assert i.lanes[0].dq == LANE0[:8] and i.lanes[0].dm == ["DDR3_DM0"]
    assert (i.lanes[1].dqs_p, i.lanes[1].dqs_n) == ("DDR3_DQS1_P", "DDR3_DQS1_N")
    assert i.lanes[1].dq == LANE1[:8]
    assert (i.ck_p, i.ck_n) == ("DDR3_CK_P", "DDR3_CK_N")
    assert sorted(i.aca) == sorted(ACA) and i.other == ["DDR3_RESET_N"]
    assert i.aca["DDR3_A0"] == "addr" and i.aca["DDR3_WE_N"] == "cmd" \
        and i.aca["DDR3_ODT"] == "ctrl"
    # The SPI bus to the flash is no part of it, and what was guessed is said.
    assert not any(n.startswith("SPI") for n in i.nets)
    assert any("controller" in a for a in i.assumptions)
    assert any("DDR3 read from the net names" in a for a in i.assumptions)


def test_bare_ball_names_need_the_parts_to_count():
    plain = {n: n.removeprefix("DDR3_").replace("_N", "#").replace("_P", "")
             for n in [*LANE0, *LANE1, "DDR3_CK_P", "DDR3_CK_N", *ACA, "DDR3_RESET_N"]}
    board = ddr_design(rename=plain).board()
    (i,) = recognise(board, ProjectFile(), build_extended_nets(board))
    assert i.controller == "U1" and i.memories == ["U2", "U3"]
    assert (i.ck_p, i.ck_n) == ("CK", "CK#") and "A0" in i.aca and "RAS#" in i.aca
    assert i.lanes[0].dqs_n == "DQS0#" and i.standard == ""
    assert any("bare name" in a for a in i.assumptions)
    # SPI_CLK is a clock by name too, but it joins no memory.
    assert "SPI_CLK" not in i.nets


def test_a_board_without_strobes_has_no_interface():
    from .test_sim_si import bus_board
    board = bus_board().board()
    assert recognise(board, ProjectFile(), build_extended_nets(board)) == []
    assert not [g for g in rd.find_gaps(board, ProjectFile()) if g.id.startswith("ddr")]


def test_the_project_corrects_the_grouping(flyby):
    board, x = flyby
    setup = DdrSetup(
        interfaces={"U1": InterfaceSetup(memories=["U2"], standard="ddr4", speed="2400",
                                         confirmed=True)},
        roles={"DDR3_DQ7": "dq:3", "DDR3_DM0": "none", "SPI_CS": "ctrl"})
    assert DdrSetup.from_dict(setup.to_dict()) == setup
    (i,) = recognise(board, ProjectFile(ddr=setup.to_dict()), x)
    assert i.memories == ["U2"] and i.standard == "ddr4" and i.speed == "2400"
    assert [ln.index for ln in i.lanes] == [0, 3]          # lane 1 goes to U3: left out
    assert i.lanes[1].dq == ["DDR3_DQ7"] and "DDR3_DQ7" not in i.lanes[0].dq
    assert i.lanes[0].dm == [] and i.assumptions == []
    assert "SPI_CS" not in i.aca                           # it reaches no memory
    assert any("DDR3_DQ8" in t for t in i.left_out)


def test_project_file_keeps_the_ddr_section(tmp_path):
    p = ProjectFile(ddr={"interfaces": {"U1": {"standard": "ddr3", "speed": "1333"}},
                         "pin_delays": {"U1.4": 2.5e-11}})
    p.save(tmp_path / "x.fysa")
    assert ProjectFile.load(tmp_path / "x.fysa").ddr == p.ddr


# --- flight times and skews ------------------------------------------------------------

def test_skews_are_the_length_differences_times_the_solved_delay(flyby, static):
    board, _x = flyby
    d = delay_per_mm(board)
    (r,) = static.interfaces
    lane0, lane1 = r.lanes
    # Every lane net is 30 mm; its flight is that times the delay (the pads'
    # own copper, 0.3 mm at each end, is a little slower).
    assert lane1.t_dqs_s == pytest.approx(30.0 * d, rel=0.01)
    # Lane 0: DQS_N is 0.5 mm long, so the strobe (the mean of its legs) is
    # 0.25 mm late; DQ3 is 2 mm long.
    assert lane0.dqs_pair_skew_s == pytest.approx(-0.5 * d, rel=1e-3)
    assert lane0.dq_minus_dqs_s["DDR3_DQ0"] == pytest.approx(-0.25 * d, rel=1e-3)
    assert lane0.dq_minus_dqs_s["DDR3_DQ3"] == pytest.approx(1.75 * d, rel=1e-3)
    assert lane0.dq_spread_s == pytest.approx(2.0 * d, rel=1e-3)
    assert lane0.dq_minus_dqs_s["DDR3_DM0"] == pytest.approx(-0.25 * d, rel=1e-3)
    assert lane1.dq_spread_s == pytest.approx(0.0, abs=1e-15)
    # Clock: CK_P is 0.4 mm long beyond U2, so the clock is 0.2 mm late at U3
    # and its pair is 0.4 mm apart there; at U2 the legs are equal.
    c2, c3 = r.clock
    assert (c2.memory, c3.memory) == ("U2", "U3")
    assert c2.ck_pair_skew_s == pytest.approx(0.0, abs=1e-15)
    assert c3.ck_pair_skew_s == pytest.approx(0.4 * d, rel=1e-3)
    assert c3.ck_minus_net_s["DDR3_A0"] == pytest.approx(0.2 * d, rel=1e-3)
    assert c3.ck_minus_net_s["DDR3_A1"] == pytest.approx(-1.3 * d, rel=1e-3)
    assert c3.spread_s == pytest.approx(1.5 * d, rel=1e-3)
    assert c2.spread_s == pytest.approx(0.0, abs=1e-15)
    # Strobe to clock: the clock runs 30.8 mm to U2 and 60.2 mm to U3, the
    # strobes 30.25 and 30 mm.
    assert lane0.ck_minus_dqs_s == pytest.approx((30.8 - 30.25) * d, rel=0.05)
    assert lane1.ck_minus_dqs_s == pytest.approx((60.2 - 30.0) * d, rel=0.01)


def test_skew_as_a_share_of_the_unit_interval(static):
    doc = result_doc(static)["interfaces"][0]
    lane = doc["lanes"][0]
    assert doc["ui_ps"] == pytest.approx(625.0) and doc["tck_ps"] == pytest.approx(1250.0)
    assert lane["dq_spread_ui"] == pytest.approx(lane["dq_spread_ps"] / 625.0, rel=1e-4)
    f = next(f for f in doc["flights"] if f["net"] == "DDR3_DQ0")
    assert f["total_ui"] == pytest.approx(f["total_ps"] / 625.0, rel=1e-4)


def test_fly_by_order_and_stubs(flyby, static):
    board, _x = flyby
    (r,) = static.interfaces
    assert r.topology == FLYBY and r.order == ["U2", "U3"]
    assert r.net_topology["DDR3_A0"].kind == FLYBY
    assert r.net_topology["DDR3_DQ0"].kind == P2P
    c2, c3 = r.clock
    assert c2.ck_stub_mm == pytest.approx(STUB_MM, abs=0.01) and c3.ck_stub_mm == 0.0
    assert c2.ck_stub_s == pytest.approx(STUB_MM * delay_per_mm(board), rel=0.05)
    assert c2.t_ck_s < c3.t_ck_s


def test_a_tee_is_a_tree_not_fly_by():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "SOC", {"1": "DDR_A0", "2": "DDR_A1"}, at=(0, 0))
    b.part("U2", "MT41K", {"1": "DDR_A0", "2": "DDR_A1"}, at=(-10, 30))
    b.part("U3", "MT41K", {"1": "DDR_A0", "2": "DDR_A1"}, at=(10, 30))
    # A0: a trunk and two equal 10 mm branches. A1: past U2 on its way to U3.
    b.track("DDR_A0", (0, 0), (0, 30)).track("DDR_A0", (0, 30), (-10, 30))
    b.track("DDR_A0", (0, 30), (10, 30))
    b.track("DDR_A1", (1, 0), (1, 20)).track("DDR_A1", (1, 20), (-9, 20))
    b.track("DDR_A1", (-9, 20), (-9, 30)).track("DDR_A1", (-9, 30), (11, 30))
    board = b.board()
    x = build_extended_nets(board)
    s, m, setup = SimSettings(), ModelSet(), DdrSetup()
    fl, top = net_flights(board, x.of("DDR_A0"), "addr", "U1", ["U2", "U3"], s, m, setup)
    assert top.kind == TREE
    assert fl[0].board_s == pytest.approx(fl[1].board_s, rel=1e-6)
    assert max(f.stub_mm for f in fl) == pytest.approx(10.0, abs=0.01)
    fl, top = net_flights(board, x.of("DDR_A1"), "addr", "U1", ["U2", "U3"], s, m, setup)
    assert top.kind == FLYBY and top.order == ["U2", "U3"]
    assert fl[0].stub_mm == pytest.approx(0.0, abs=0.01)
    assert fl[1].length_mm - fl[0].length_mm == pytest.approx(20.0, abs=0.01)


def test_flight_runs_through_a_series_resistor():
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "SOC", {"1": "DDR_CK_P_R"}, at=(0, 0))
    b.part("R1", "22R", {"1": "DDR_CK_P_R", "2": "DDR_CK_P"}, at=(0, 5))
    b.part("U2", "MT41K", {"1": "DDR_CK_P"}, at=(1, 25))
    b.track("DDR_CK_P_R", (0, 0), (0, 5), width=WIDTH_MM)
    b.track("DDR_CK_P", (1, 5), (1, 25), width=WIDTH_MM)
    board = b.board()
    x = build_extended_nets(board)
    net = x.of("DDR_CK_P")
    assert set(net.nets) == {"DDR_CK_P", "DDR_CK_P_R"}
    (f,), top = net_flights(board, net, "ck_p", "U1", ["U2"], SimSettings(), ModelSet(),
                            DdrSetup())
    assert top.kind == P2P and f.length_mm == pytest.approx(25.0, abs=0.01)
    assert f.board_s == pytest.approx(25.0 * delay_per_mm(board), rel=0.02)


def test_package_delays_from_a_pin_table(flyby, static, tmp_path):
    board, x = flyby
    f = tmp_path / "u1.csv"
    f.write_text("# pin, min, max\nPin,Delay (ps)\n1, 20\n4, 30, 50\n", encoding="utf-8")
    delays = read_pin_delays(f, "U1")
    assert delays == pytest.approx({"U1.1": 20e-12, "U1.4": 40e-12})
    ns = tmp_path / "u2.csv"
    ns.write_text("pin delay_ns\n3 0.012\n", encoding="utf-8")
    assert read_pin_delays(ns, "U2") == pytest.approx({"U2.3": 12e-12})
    assert package_delay(ModelSet(), DdrSetup(pin_delays=delays), "U1", "4") == (
        pytest.approx(40e-12), "pin delay table")
    assert package_delay(ModelSet(), DdrSetup(), "U1", "4") == (None, "")
    # U1 pin 1 is DDR3_DQ0, pin 4 is DDR3_DQ3: both get later against the strobe.
    res = run_ddr(board, ProjectFile(ddr={"pin_delays": delays}), x, simulate=False)
    before, after = static.interfaces[0].lanes[0], res.interfaces[0].lanes[0]
    for net, add in (("DDR3_DQ0", 20e-12), ("DDR3_DQ3", 40e-12), ("DDR3_DQ1", 0.0)):
        assert after.dq_minus_dqs_s[net] - before.dq_minus_dqs_s[net] == pytest.approx(
            add, abs=1e-15)
    assert after.flights["DDR3_DQ0"].pkg_ctrl_s == pytest.approx(20e-12)


def test_package_delay_from_an_ibis_pin(tmp_path):
    from .prelayout_ibis import text
    path = tmp_path / "part.ibs"
    # Pin 1 with its own 2 nH and 0.5 pF: sqrt(L C) = 31.6 ps. Pin 2 has only
    # the [Package] default, which is the same for every pin: no delay from it.
    path.write_text(text().replace("1  OUT  drv", "1  OUT  drv  0.1  2nH  0.5pF"),
                    encoding="latin-1")
    ms = ModelSet(parts={"U1": {"ibis": str(path)}})
    got, src = package_delay(ms, DdrSetup(), "U1", "1")
    assert got == pytest.approx((2e-9 * 0.5e-12) ** 0.5) and src == "IBIS pin L, C"
    assert got == pytest.approx(31.6e-12, rel=1e-2)
    assert package_delay(ms, DdrSetup(), "U1", "2") == (None, "")
    # The pin delay table comes first.
    assert package_delay(ms, DdrSetup(pin_delays={"U1.1": 5e-12}), "U1", "1")[0] == 5e-12


# --- parameters and margins ------------------------------------------------------------

def test_every_number_in_the_data_file_names_its_source():
    for std in ddr_data.standards().values():
        assert std.basis.startswith("Checked 27 Dec 2026"), std.id
        assert std.tier in (ddr_data.TIER_DATASHEET, ddr_data.TIER_USER)
    for rule in ddr_data.layout_rules().values():
        assert rule.basis.startswith("Read 27 Dec 2026"), rule.id
    assert "FYSA's own" in ddr_data.guides()["basis"]
    ddr3 = ddr_data.standards()["ddr3"]
    assert ddr3.tier == ddr_data.TIER_DATASHEET and not ddr3.required_inputs
    assert set(ddr3.speed_bins) == {"800", "1066", "1333", "1600"}
    for sid in ("ddr4", "lpddr4", "ddr5"):
        std = ddr_data.standards()[sid]
        assert std.tier == ddr_data.TIER_USER and "TdIVW_ui" in std.required_inputs
        assert all(set(b) <= {"data_rate_bps", "tck_ps"} for b in std.speed_bins.values())


def test_ddr3_parameters_referred_to_the_vref_crossing(static):
    t = static.interfaces[0].timing
    assert (t.standard, t.speed) == ("ddr3", "1600") and t.assumed and not t.missing
    assert t.ui_s == pytest.approx(UI) and t.tck_s == pytest.approx(TCK)
    # DDR3-1600: tDS(base) AC150 10 ps, tDH(base) DC100 45 ps, tIS(base) AC175
    # 45 ps, tIH(base) DC100 120 ps, at 1 V/ns: 150, 100, 175 and 100 ps more.
    assert t.get("tDS_vref") == pytest.approx(160e-12)
    assert t.get("tDH_vref") == pytest.approx(145e-12)
    assert t.get("tIS_vref") == pytest.approx(220e-12)
    assert t.get("tIH_vref") == pytest.approx(220e-12)
    assert t.get("tDQSQ") == pytest.approx(100e-12)
    assert t.get("tQH") == pytest.approx(0.38 * TCK)
    assert t.get("tDQSS") == pytest.approx(0.27 * TCK)
    assert all(x.tier == ddr_data.TIER_DATASHEET for x in t.terms.values())


def test_composite_window_by_hand():
    # Two bits 600 ps wide; the strobe is 20 ps late on the first and 30 ps
    # early on the second; setup 160 ps, hold 145 ps.
    lo, hi, per_bit = composite_window([(20e-12, 600e-12), (-30e-12, 600e-12)],
                                       160e-12, 145e-12)
    # Bit 1 is valid for a strobe move of -20-300+160 = -160 to -20+300-145 = 135 ps,
    # bit 2 for +30-300+160 = -110 to +30+300-145 = 185 ps: both from -110 to 135.
    assert lo == pytest.approx(-110e-12) and hi == pytest.approx(135e-12)
    assert per_bit == pytest.approx((600 - 160 - 145) / 2 * 1e-12)
    assert composite_window([], 1.0, 1.0) == (0.0, 0.0, 0.0)


def test_margins_without_simulation_by_hand(flyby, static):
    board, _x = flyby
    d = delay_per_mm(board)
    (r,) = static.interfaces
    # Lane 1 has no skew and the eyes are taken as fully open (625 ps):
    # write setup 312.5 - 160, hold 312.5 - 145; read setup 312.5 - tDQSQ 100,
    # hold 312.5 - (625 - tQH 475).
    w, rd_ = r.lane_quality(1, WRITE).margin, r.lane_quality(1, READ).margin
    assert w.setup_s == pytest.approx(152.5e-12) and w.hold_s == pytest.approx(167.5e-12)
    assert w.centred_s == pytest.approx(160e-12) == pytest.approx(w.per_bit_s)
    assert rd_.setup_s == pytest.approx(212.5e-12) and rd_.hold_s == pytest.approx(162.5e-12)
    assert not w.complete and not rd_.complete
    # Lane 0: the strobe is 0.25 mm late on seven bits (more setup, less hold)
    # and 1.75 mm early on DQ3. Setup is set by DQ3, hold by the others, and
    # centring the strobe cannot give back the 2 mm between them.
    w0 = r.lane_quality(0, WRITE).margin
    assert w0.setup_s == pytest.approx(152.5e-12 - 1.75 * d, rel=1e-3)
    assert w0.hold_s == pytest.approx(167.5e-12 - 0.25 * d, rel=1e-3)
    assert w0.centred_s == pytest.approx(160e-12 - 1.0 * d, rel=1e-3)
    assert w0.per_bit_s == pytest.approx(160e-12)
    # Address at U3: the clock is 0.2 mm late on most nets, 1.3 mm early on A1.
    m = r.clock[1].margin
    assert m.setup_s == pytest.approx(TCK / 2 - 220e-12 - 1.3 * d, rel=1e-3)
    assert m.hold_s == pytest.approx(TCK / 2 - 220e-12 - 0.2 * d, rel=1e-3)
    assert r.verdict == "PASS"


def test_controller_timing_comes_off_the_margin(flyby):
    board, x = flyby
    p = ProjectFile(ddr={"interfaces": {"U1": {"speed": "1600", "params": {
        "ctrl_tx_skew_ps": 50, "ctrl_rx_setup_ps": 80, "ctrl_rx_hold_ps": 60}}}})
    (r,) = run_ddr(board, p, x, simulate=False).interfaces
    w, rd_ = r.lane_quality(1, WRITE).margin, r.lane_quality(1, READ).margin
    assert w.complete and rd_.complete and not r.timing.assumed
    assert w.setup_s == pytest.approx(102.5e-12) and w.hold_s == pytest.approx(117.5e-12)
    assert rd_.setup_s == pytest.approx(132.5e-12) and rd_.hold_s == pytest.approx(102.5e-12)
    assert [t.name for t in w.terms] == ["tDS_vref", "tDH_vref", "ctrl_tx_skew"]


def test_strobe_to_clock_needs_levelling_when_outside_tdqss():
    # 30 mm more clock beyond U2: the clock is still about 5 ps behind the
    # strobe at U2 but 60 mm of trace, about 343 ps, behind it at U3: past
    # DDR3-1600's 0.27 tCK = 337.5 ps.
    extra = dict.fromkeys(("DDR3_CK_P", "DDR3_CK_N"), 30.0)
    board = ddr_design(extra).board()
    x = build_extended_nets(board)

    def tdqss(training):
        p = ProjectFile(ddr={"interfaces": {"U1": {"training": training}}})
        (r,) = run_ddr(board, p, x, simulate=False).interfaces
        return {c.name: c for c in r.checks if "tDQSS" in c.name}, r
    checks, r = tdqss({})
    assert r.lanes[1].ck_minus_dqs_s > 0.27 * TCK > r.lanes[0].ck_minus_dqs_s
    at_u2 = checks["lane 0 DQS to CK at U2 (tDQSS)"]
    at_u3 = checks["lane 1 DQS to CK at U3 (tDQSS)"]
    assert at_u2.status == "PASS" and at_u3.status == "WARN" and "levelling" in at_u3.value
    assert at_u3.tier == ddr_data.TIER_DATASHEET and r.verdict == "WARN"
    checks, r = tdqss({"write_levelling": False})
    assert checks["lane 1 DQS to CK at U3 (tDQSS)"].status == "FAIL" and r.verdict == "FAIL"


def test_too_much_skew_fails_even_with_the_strobe_centred():
    # 60 mm more on one bit: about 340 ps, more than centring can split.
    board = ddr_design({"DDR3_DQ3": 60.0}).board()
    x = build_extended_nets(board)
    (r,) = run_ddr(board, ProjectFile(), x, simulate=False).interfaces
    m = r.lane_quality(0, WRITE).margin
    assert m.setup_s < 0 < m.hold_s and m.centred_s < 0 < m.per_bit_s
    check = next(c for c in r.checks if c.name == "lane 0 write window")
    assert check.status == "FAIL" and r.verdict == "FAIL"
    # A controller that deskews each bit takes the spread out.
    p = ProjectFile(ddr={"interfaces": {"U1": {"training": {"per_bit_deskew": True}}}})
    (r,) = run_ddr(board, p, x, simulate=False).interfaces
    assert next(c for c in r.checks if c.name == "lane 0 write window").status == "WARN"


def test_ddr4_has_no_built_in_device_timing(flyby):
    board, x = flyby
    p = ProjectFile(ddr={"interfaces": {"U1": {"standard": "ddr4", "speed": "2400"}}})
    (r,) = run_ddr(board, p, x, simulate=False).interfaces
    assert r.timing.ui_s == pytest.approx(1 / 2400e6) and "TdIVW_ui" in r.timing.missing
    assert all(q.margin is None for q in r.quality) and r.clock[0].margin is None
    assert r.lanes[0].dq_minus_dqs_s            # skews are still there
    gaps = {g.id: g for g in rd.find_gaps(board, p, x)}
    assert gaps["ddr-device-timing"].priority == rd.HIGH
    assert not rd.readiness(gaps.values())["ddr"][0]
    # Typed in: a 0.2 UI wide, 130 mV high mask centred on the strobe.
    p.ddr["interfaces"]["U1"]["params"] = {
        "TdIVW_ui": 0.2, "VdIVW_v": 0.13, "tDQSQ_ui": 0.17, "tQH_ui": 0.74,
        "tDQSS_tck": 0.27, "tIS_vref_ps": 150, "tIH_vref_ps": 150}
    (r,) = run_ddr(board, p, x, simulate=False).interfaces
    ui = 1 / 2400e6
    w = r.lane_quality(1, WRITE).margin
    assert w.setup_s == pytest.approx(ui / 2 - 0.1 * ui) == pytest.approx(w.hold_s)
    assert all(t.tier == ddr_data.TIER_USER for t in w.terms)
    assert "ddr-device-timing" not in {g.id for g in rd.find_gaps(board, p, x)}
    # The vendors' DDR4 rules are listed beside the skews, for information.
    assert any("Intel" in c.name and c.status == "INFO" for c in r.rule_checks)
    p.ddr["interfaces"]["U1"]["rule_set"] = "intel_agilex7m_ddr4_discrete"
    (r,) = run_ddr(board, p, x, simulate=False).interfaces
    picked = [c for c in r.checks if "Intel" in c.name]
    # 2 mm on DQ3 is about 11 ps: outside Intel's +/-3.5 ps.
    assert any(c.status == "WARN" and "lane 0 DQ - DQS" in c.name for c in picked)
    assert all(c.tier == ddr_data.TIER_VENDOR_RULE for c in picked)


# --- eyes and the strobe's position ----------------------------------------------------

def test_eyes_and_strobe_position(flyby, simulated):
    board, _x = flyby
    d = delay_per_mm(board)
    (r,) = simulated.interfaces
    assert len(r.quality) == 4
    for q in r.quality:
        assert len(q.bits) == 8 and q.strobe is not None and q.strobe.source == "simulated"
        assert q.strobe.at == ("U1" if q.direction == READ else q.strobe.memory)
        for e in q.bits:
            assert 0.8 < e.eye_width_ui <= 1.0 and 0.5 * e.swing_v < e.eye_height_v
            assert e.swing_v == pytest.approx(1.5) and e.aggressors >= 1
            assert 0.0 < e.xtalk_v < 0.1 and e.width_net_ui < e.eye_width_ui
    for direction in (WRITE, READ):
        sp = r.strobe_position(0, direction)
        # DQ3 is 2 mm longer than its neighbours, so its eye is that much
        # later and the strobe that much earlier against it (11.4 ps; the
        # simulated eyes, unterminated here, put it within 3 ps of that).
        assert sp.offsets_s["DDR3_DQ3"] - sp.offsets_s["DDR3_DQ0"] == pytest.approx(
            -2.0 * d, abs=3e-12)
        assert sp.spread_s == pytest.approx(2.0 * d, abs=3e-12)
        assert sp.after_centring_s("DDR3_DQ3") == pytest.approx(-sp.spread_s / 2)
        assert sp.offset_ui("DDR3_DQ0") == pytest.approx(sp.offsets_s["DDR3_DQ0"] / UI)
        # The simulated position stays near the one from the flight times.
        static = -r.lanes[0].dq_minus_dqs_s["DDR3_DQ0"]
        assert sp.offsets_s["DDR3_DQ0"] == pytest.approx(static, abs=25e-12)
        doc = sp.to_dict()
        assert doc["direction"] == direction and doc["lane"] == 0
        assert doc["offset_ps"]["DDR3_DQ3"] == pytest.approx(
            sp.offsets_s["DDR3_DQ3"] * 1e12, abs=1e-3)
        assert doc["spread_ps"] == pytest.approx(sp.spread_s * 1e12, abs=1e-3)
    assert len(simulated.strobe_positions()) == 4
    # The margin is smaller than with every eye fully open.
    assert r.lane_quality(1, WRITE).margin.centred_s < 160e-12


def test_a_matched_lane_puts_the_strobe_in_the_middle_of_the_eye():
    """The known answer: equal nets, a driver and a termination equal to the
    line's impedance, so nothing reflects. The eye is half the swing high
    (less the line's loss), a full unit interval wide, and the strobe sits at
    its centre."""
    board = ddr_design().board()
    x = build_extended_nets(board)
    z0 = trace_impedance(board.stackup, 1, WIDTH_MM).z0
    p = ProjectFile(ddr={"interfaces": {"U1": {"odt_ohm": {"memory": z0, "controller": z0}}}})
    s = SimSettings(driver_r_ohm=z0, receiver_c_f=0.0)
    (r,) = run_ddr(board, p, x, settings=s, crosstalk=False).interfaces
    for direction in (WRITE, READ):
        q = r.lane_quality(1, direction)
        assert abs(q.strobe.mid_s) < 0.3e-12 and q.strobe.spread_s < 0.01e-12
        for e in q.bits:
            assert e.eye_width_ui > 0.995
            assert e.eye_height_v == pytest.approx(0.75, rel=0.03)
            assert e.xtalk_v == 0.0 and e.aggressors == 0
    # With the lane's other nets beside it the strobe stays within 1 ps.
    (r,) = run_ddr(board, p, x, settings=s).interfaces
    assert abs(r.lane_quality(1, WRITE).strobe.mid_s) < 1e-12


def test_strobe_positions_call(flyby):
    board, x = flyby
    got = strobe_positions(board, ProjectFile(), x, simulate=False)
    assert [(s.lane, s.direction) for s in got] == [(0, WRITE), (0, READ), (1, WRITE),
                                                    (1, READ)]
    assert all(s.source == "flight times" and len(s.offsets_s) == 8 for s in got)


def test_odt_terminates_and_closer_traces_couple_more():
    def worst(pitch, odt):
        board = ddr_design(pitch_mm=pitch).board()
        p = ProjectFile(ddr={"interfaces": {"U1": {"odt_ohm": odt}}})
        (r,) = run_ddr(board, p, build_extended_nets(board)).interfaces
        q = r.lane_quality(0, WRITE)
        return q, max(e.xtalk_v for e in q.bits)
    wide, x_wide = worst(1.0, {})
    close, x_close = worst(0.35, {})
    assert x_close > 3 * x_wide > 0
    assert x_wide == pytest.approx(13e-3, rel=0.15) and x_close == pytest.approx(0.227, rel=0.15)
    term, _ = worst(1.0, {"memory": 50.0})
    assert any("No ODT" in n for n in wide.notes) and not any("No ODT" in n for n in term.notes)
    # Into 50 ohm at the end of a 50 ohm line the default 40 ohm driver gives
    # 50 / 90 of the swing, and the strobe sits nearer the middle of the eye.
    e = term.bits[0]
    assert e.eye_height_v == pytest.approx(1.5 * 50 / 90, rel=0.12)
    # Unterminated, the strobe (a clock pattern, whose reflections repeat every
    # bit) sits about 11 ps late on a lane of equal lengths; terminated, 2 ps.
    assert wide.strobe.mid_s == pytest.approx(10.8e-12, abs=1.5e-12)
    assert term.strobe.mid_s == pytest.approx(2.3e-12, abs=1.5e-12)


# --- command line, Checklist, report ---------------------------------------------------

def test_cli_json_and_exit_codes(tmp_path, capsys):
    board = write_kicad(tmp_path, {"DDR3_DQ3": 2.0})
    assert main(["ddr", str(board), "--roles"]) == 0
    out = capsys.readouterr().out
    assert "Interface U1 - U2, U3: DDR3" in out and "lane 1 > U3" in out
    assert main(["ddr", str(board), "--json", "--fail-exit"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "ddr" and doc["simulated"] is True and "about" in doc
    (i,) = doc["interfaces"]
    assert {"name", "controller", "memories", "standard", "speed", "data_rate_bps", "ui_ps",
            "tck_ps", "topology", "parameters", "missing_inputs", "assumed", "lanes", "clock",
            "flights", "checks", "vendor_rules", "verdict", "notes", "assumptions",
            "training"} <= set(i)
    assert i["verdict"] == "PASS" and i["topology"] == {
        "kind": "fly-by", "order": ["U2", "U3"], "nets": i["topology"]["nets"]}
    lane = i["lanes"][0]
    assert {"lane", "memory", "flight_ps", "dq_minus_dqs_ps", "dq_spread_ps", "dq_spread_ui",
            "dqs_pair_skew_ps", "ck_minus_dqs_ps", "ck_minus_dqs_tck", "write",
            "read"} <= set(lane)
    for direction in ("write", "read"):
        side = lane[direction]
        assert {"eyes", "strobe", "margin", "notes"} <= set(side)
        strobe = side["strobe"]
        assert {"lane", "memory", "direction", "at", "source", "ui_ps", "offset_ps",
                "offset_ui", "mid_ps", "min_ps", "max_ps", "spread_ps", "after_centring_ps",
                "convention"} <= set(strobe)
        assert set(strobe["offset_ps"]) == {f"DDR3_DQ{k}" for k in range(8)}
        eye = side["eyes"][0]
        assert {"net", "driver", "receiver", "eye_height_v", "eye_width_ui", "crosstalk_v",
                "strobe_offset_ps"} <= set(eye)
        margin = side["margin"]
        assert {"setup_as_routed", "hold_as_routed", "each_side_strobe_centred",
                "each_side_per_bit_deskew", "terms", "complete"} <= set(margin)
        assert margin["terms"][0]["tier"] == "datasheet"
    assert all({"name", "value", "limit", "status", "tier"} <= set(c) for c in i["checks"])
    assert i["clock"][0]["ck_stub_mm"] == pytest.approx(STUB_MM, abs=0.01)
    # A window that only the strobe's training can meet is flagged.
    assert main(["ddr", str(board), "--no-sim", "--fail-exit", "--speed", "1600", "--param",
                 "ctrl_tx_skew_ps=150", "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["interfaces"][0]["verdict"] == "WARN" and doc["simulated"] is False
    with pytest.raises(SystemExit):
        main(["ddr", str(board), "--role", "NOPE=dq:0"])


def test_cli_saves_the_setup_and_the_checklist_follows(tmp_path, capsys):
    board = write_kicad(tmp_path)
    assert main(["gaps", str(board), "--for", "ddr", "--json"]) == 0
    ids = {g["id"] for g in json.loads(capsys.readouterr().out)["gaps"]}
    assert {"ddr-roles", "ddr-speed", "ddr-controller-timing", "ddr-odt", "ddr-drivers",
            "ddr-package"} <= ids and "ddr-standard" not in ids
    delays = tmp_path / "u1.csv"
    delays.write_text("1, 12\n2, 14\n", encoding="utf-8")
    assert main(["ddr", str(board), "--no-sim", "--controller", "U1", "--speed", "1333",
                 "--odt", "memory=60", "--odt", "controller=60", "--confirm", "--training",
                 "write_levelling=yes", "--param", "ctrl_tx_skew_ps=40", "--role",
                 "DDR3_RESET_N=none", "--pin-delays", f"U1={delays}", "--save"]) == 0
    out = capsys.readouterr().out
    assert "DDR3 SDRAM-1333" in out and "Saved" in out and "Assumed" not in out
    saved = json.loads(board.with_suffix(".fysa").read_text(encoding="utf-8"))["ddr"]
    assert saved["interfaces"]["U1"] == {
        "speed": "1333", "params": {"ctrl_tx_skew_ps": 40.0},
        "odt_ohm": {"memory": 60.0, "controller": 60.0},
        "training": {"write_levelling": True}, "confirmed": True}
    assert saved["roles"] == {"DDR3_RESET_N": "none"}
    assert saved["pin_delays"] == pytest.approx({"U1.1": 12e-12, "U1.2": 14e-12})
    assert main(["gaps", str(board), "--for", "ddr", "--json"]) == 0
    ids = {g["id"] for g in json.loads(capsys.readouterr().out)["gaps"]}
    assert ids == {"ddr-drivers", "ddr-package"}


def test_net_classes_set_the_lane(tmp_path):
    from fysa.board import load_board
    board = load_board(write_kicad(tmp_path))
    # In the board's classes DDR3_DQ8 to 15 are DDR3_BYTE1; put DQ7 there too.
    pro = board.path.with_suffix(".kicad_pro")
    doc = json.loads(pro.read_text(encoding="utf-8"))
    doc["net_settings"]["netclass_patterns"] = [
        p for p in doc["net_settings"]["netclass_patterns"] if p["pattern"] != "DDR3_DQ[0-7]"]
    doc["net_settings"]["netclass_patterns"].append(
        {"netclass": "DDR3_BYTE1", "pattern": "DDR3_DQ7"})
    pro.write_text(json.dumps(doc), encoding="utf-8")
    board = load_board(board.path)
    (i,) = recognise(board, ProjectFile(), build_extended_nets(board))
    assert "DDR3_DQ7" in i.lanes[1].dq and "DDR3_DQ7" not in i.lanes[0].dq


def test_report_has_the_ddr_sections(flyby):
    from fysa.report import ReportSettings, build_report
    board, _x = flyby
    report = build_report(board, ProjectFile(), ReportSettings(include_ddr=True))
    by_id = {s.id: s for s in report.sim_sections}
    assert {"ddr_lanes", "ddr_clock", "ddr_checks"} <= set(by_id)
    assert len(by_id["ddr_lanes"].rows) == 4 and len(by_id["ddr_clock"].rows) == 2
    assert "Guidance, not compliance" in by_id["ddr_lanes"].note
    assert all(len(r) == len(by_id["ddr_checks"].columns) for r in by_id["ddr_checks"].rows)
    assert "ddr_lanes" not in {s.id for s in build_report(
        board, ProjectFile(), ReportSettings()).sim_sections}


# --- the memory's data mask about the strobe -------------------------------------------

def _masked(flyby, standard="lpddr4", training=None, **params):
    board, x = flyby
    p = ProjectFile()
    setup = DdrSetup()
    setup.interfaces["U1"] = InterfaceSetup(standard=standard, params=params,
                                            odt_ohm={"memory": 50.0}, training=training or {})
    p.ddr = setup.to_dict()
    r = run_ddr(board, p, x, settings=SimSettings(rise_s=80e-12), crosstalk=False).interfaces[0]
    return r, r.lane_quality(0, WRITE)


def test_lpddr4_mask_is_judged_about_the_strobe(flyby):
    r, q = _masked(flyby, data_rate_bps=3200e6, ctrl_tx_skew_ps=10)
    ui = r.timing.ui_s
    by = {e.net: e.mask for e in q.bits}
    assert all(m.mask.id == "lpddr4_3200_dq" and m.judged for m in by.values())
    for n, m in by.items():
        assert m.shift_ui == pytest.approx(q.strobe.after_centring_s(n) / ui)
        assert m.jitter_ui == pytest.approx(2 * 10e-12 / ui)
    # DQ3 is 2 mm longer than its lane: the furthest from the strobe, the least margin.
    assert min(by, key=lambda n: by[n].margin_pct) == "DDR3_DQ3"
    assert any(c.name == "lane 0 write data mask" for c in r.checks)
    assert all(e.mask is None for e in r.lane_quality(0, READ).bits)
    # As routed and per bit, where the controller is set so.
    _r, routed = _masked(flyby, data_rate_bps=3200e6, ctrl_tx_skew_ps=10,
                         training={"write_centring": False})
    assert routed.bits[3].mask.shift_ui == pytest.approx(
        routed.strobe.offsets_s[routed.bits[3].net] / ui)
    _r, bit = _masked(flyby, data_rate_bps=3200e6, ctrl_tx_skew_ps=10,
                      training={"per_bit_deskew": True})
    assert all(e.mask.shift_ui == 0 for e in bit.bits)


def test_mask_without_the_controllers_skew_is_not_a_pass(flyby):
    r, q = _masked(flyby, data_rate_bps=3200e6)
    assert not any(e.mask.status in ("PASS", "WARN") for e in q.bits)
    assert "ctrl_tx_skew_ps" in q.bits[0].mask.why
    (c,) = [c for c in r.checks if c.name == "lane 0 write data mask"]
    assert c.status == "INFO"


def test_ddr4_mask_is_the_typed_in_one(flyby):
    _r, q = _masked(flyby, "ddr4", ctrl_tx_skew_ps=5)
    assert all(e.mask is None for e in q.bits)
    _r, q = _masked(flyby, "ddr4", ctrl_tx_skew_ps=5, TdIVW_ui=0.2, VdIVW_v=0.13)
    m = q.bits[0].mask
    assert m.judged and m.mask.half_widths()[0] == pytest.approx(0.1)
    assert m.mask.inner_v == pytest.approx(0.065)
    # A mask as wide as the bit cannot fit.
    _r, q = _masked(flyby, "ddr4", ctrl_tx_skew_ps=5, TdIVW_ui=0.98, VdIVW_v=0.13)
    assert q.bits[0].mask.status == "FAIL"
