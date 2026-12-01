"""Extended nets through series parts."""
from __future__ import annotations

import pytest

from tysa.board import NET_GROUND, NET_POWER
from tysa.xnets import XnetRules, build_extended_nets

from .design_builder import DesignBuilder


def _mcu_adc() -> DesignBuilder:
    """An MCU driving an ADC's SPI clock through a 33 ohm source resistor."""
    b = DesignBuilder()
    b.part("U1", "MCU", {"1": "SCLK_MCU", "2": "+3V3", "3": "GND"})
    b.part("U2", "ADC", {"1": "SCLK", "2": "+3V3", "3": "GND"})
    b.part("R1", "33R", {"1": "SCLK_MCU", "2": "SCLK"})
    return b


def test_series_resistor_joins_nets():
    res = build_extended_nets(_mcu_adc().board())
    x = res.of("SCLK")
    assert x.nets == ("SCLK", "SCLK_MCU") and x.is_extended
    (link,) = x.links
    assert (link.designator, link.value) == ("R1", pytest.approx(33.0))
    assert res.of("SCLK_MCU") is x
    # Power and ground nets are never part of an extended net.
    with pytest.raises(KeyError):
        res.of("GND")


def test_rc_filter_records_shunt_cap():
    b = DesignBuilder()
    b.part("U1", "OPAMP", {"1": "AIN_RAW", "2": "+5V", "3": "AGND"})
    b.part("U2", "ADC", {"1": "AIN"})
    b.part("R5", "100R", {"1": "AIN_RAW", "2": "AIN"})
    b.part("C5", "1nF", {"1": "AIN", "2": "AGND"})
    b.part("R6", "10k", {"1": "+5V", "2": "AIN_RAW"})     # pull-up
    x = build_extended_nets(b.board()).of("AIN")
    assert x.nets == ("AIN", "AIN_RAW")
    shunts = {s.designator: s for s in x.shunts}
    assert shunts["C5"].net == "AIN" and shunts["C5"].to_role == NET_GROUND
    assert shunts["C5"].value == pytest.approx(1e-9)
    assert shunts["R6"].to_net == "+5V" and shunts["R6"].to_role == NET_POWER


def test_ac_coupling_cap_but_not_small_cap():
    b = DesignBuilder()
    b.part("U1", "PHY", {"1": "TX_P_PHY"})
    b.part("U2", "CONN_IC", {"1": "TX_P"})
    b.part("C1", "100nF", {"1": "TX_P_PHY", "2": "TX_P"})
    b.part("U3", "A", {"1": "IN_A"})
    b.part("U4", "B", {"1": "IN_B"})
    b.part("C2", "10pF", {"1": "IN_A", "2": "IN_B"})
    res = build_extended_nets(b.board())
    assert res.of("TX_P").nets == ("TX_P", "TX_P_PHY")
    assert not res.of("IN_A").is_extended
    (rej,) = res.rejected
    assert rej.designator == "C2" and "AC-coupling limit" in rej.reason


def test_chain_of_two_and_zero_ohm_link():
    b = DesignBuilder()
    b.part("U1", "DRV", {"1": "N1"})
    b.part("U2", "RCV", {"1": "N3"})
    b.part("R1", "0R", {"1": "N1", "2": "N2"})
    b.part("FB1", "BLM18PG600", {"1": "N2", "2": "N3"})   # value unreadable
    x = build_extended_nets(b.board()).of("N2")
    assert x.nets == ("N1", "N2", "N3")
    links = {lk.designator: lk for lk in x.links}
    assert links["R1"].value == 0.0
    assert links["FB1"].value is None and links["FB1"].kind == "FB"


def test_ferrite_between_supplies_joins_nothing():
    b = DesignBuilder()
    b.part("FB1", "600R@100MHz", {"1": "+3V3", "2": "+3V3A"})
    b.part("U1", "X", {"1": "SIG"})
    res = build_extended_nets(b.board())
    assert [x.nets for x in res.xnets] == [("SIG",)]
    assert not res.rejected


def test_feedback_part_around_amplifier_is_not_series():
    b = DesignBuilder()
    b.part("U1", "OPA", {"1": "AMP_OUT", "2": "AMP_INN", "3": "AMP_INP"})
    b.part("R1", "100R", {"1": "AMP_OUT", "2": "AMP_INN"})
    res = build_extended_nets(b.board())
    assert not res.of("AMP_OUT").is_extended
    (rej,) = res.rejected
    assert rej.reason == "feedback around U1"


def test_large_resistor_is_not_series_unless_limit_raised():
    b = DesignBuilder()
    b.part("U1", "A", {"1": "BIAS_A"})
    b.part("U2", "B", {"1": "BIAS_B"})
    b.part("R1", "47k", {"1": "BIAS_A", "2": "BIAS_B"})
    board = b.board()
    assert not build_extended_nets(board).of("BIAS_A").is_extended
    loose = build_extended_nets(board, XnetRules(max_series_ohm=None))
    assert loose.of("BIAS_A").nets == ("BIAS_A", "BIAS_B")


def test_not_fitted_part_does_not_join():
    b = _mcu_adc()
    b.not_fitted.append("R1")
    assert not build_extended_nets(b.board()).of("SCLK").is_extended


def test_three_pin_part_is_ignored():
    b = DesignBuilder()
    b.part("R1", "10k", {"1": "A", "2": "B", "3": "C"})       # e.g. a trimmer
    res = build_extended_nets(b.board())
    assert all(not x.is_extended for x in res.xnets)


def test_name_prefers_a_designer_net_name():
    b = DesignBuilder()
    b.part("U1", "A", {"1": "NetR1_1"})
    b.part("U2", "B", {"1": "MOSI_FLASH"})
    b.part("R1", "22R", {"1": "NetR1_1", "2": "MOSI_FLASH"})
    assert build_extended_nets(b.board()).of("NetR1_1").name == "MOSI_FLASH"


def test_every_signal_net_in_exactly_one_xnet(sandbox):
    res = build_extended_nets(sandbox)
    members = [n for x in res.xnets for n in x.nets]
    assert len(members) == len(set(members))
    signal = {n for n in sandbox.nets if sandbox.net_role(n) == "signal"}
    assert set(members) == signal
    # The Sandbox has no series parts: nothing is extended.
    assert not any(x.is_extended for x in res.xnets)


def test_isolated_resistor_array_is_split():
    b = DesignBuilder()
    b.part("U1", "MCU", {"1": "D0_MCU", "2": "D1_MCU", "3": "D2_MCU"})
    b.part("U2", "FPGA", {"1": "D0", "2": "D1", "3": "D2"})
    # 4 x 33R, pins 1-8, 2-7, 3-6, 4-5; element 4 unused.
    b.part("RN1", "33R", {"1": "D0_MCU", "2": "D1_MCU", "3": "D2_MCU", "4": "",
                          "5": "", "6": "D2", "7": "D1", "8": "D0"})
    res = build_extended_nets(b.board())
    assert res.of("D0").nets == ("D0", "D0_MCU")
    assert [lk.designator for lk in res.of("D1").links] == ["RN1:2-7"]
    assert res.of("D2").links[0].kind == "R"
    assert res.of("D2").links[0].value == pytest.approx(33.0)
    assert not res.rejected


def test_bussed_array_is_not_split():
    b = DesignBuilder()
    b.part("RN2", "10k", {"1": "PU_A", "2": "PU_B", "3": "PU_C", "4": "PU_D",
                          "5": "+3V3", "6": "+3V3", "7": "+3V3", "8": "+3V3"})
    res = build_extended_nets(b.board())
    assert not any(x.is_extended for x in res.xnets)
    (rej,) = res.rejected
    assert rej.designator == "RN2" and "bussed" in rej.reason


def test_trimmer_is_reported_not_split():
    b = DesignBuilder()
    b.part("R9", "10k", {"1": "TA", "2": "TW", "3": "TB"})
    (rej,) = build_extended_nets(b.board()).rejected
    assert "trimmer" in rej.reason
