"""SPI and SD/eMMC buses: what the names say, the timing and the page."""
from __future__ import annotations

import os

import pytest

from fysa.clocked_bus import (
    BusesSetup,
    BusSetup,
    Signal,
    parse_sd,
    parse_spi,
    signal_from_text,
)
from fysa.project_file import ProjectFile
from fysa.sim.clocked_bus import highest_text, run_buses
from fysa.sim.settings import SimSettings
from fysa.xnets import build_extended_nets

from .clocked_board import EMMC, QSPI, SD, SPI, clocked_design

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

#: A flash memory and its host, s and Hz.
FLASH = {"su_s": 2e-9, "h_s": 3e-9, "tv_s": 6e-9, "fmax_hz": 104e6}
MCU = {"su_s": 3e-9, "tv_s": 4e-9}


def _run(page: str = "spi", nets=SPI, setup: dict | None = None, settings=None, **how):
    board = clocked_design(nets, **how).board()
    res = run_buses(page, board, ProjectFile(interfaces={page: setup or {}}),
                    build_extended_nets(board), settings=settings)
    assert len(res.links) == 1, res.skipped
    return res.links[0]


def _checks(r, name: str, mode: str | None = None) -> dict[str, str]:
    m = next(m for m in r.modes if m.mode.label == mode) if mode else r.shown
    return {c.where: c.status for c in m.checks if c.name == name}


@pytest.mark.parametrize("name, got", [
    ("SPI_CLK", ("SPI_\0", Signal("clk"))), ("/TOP/MOSI_DAC", ("\0_DAC", Signal("mosi"))),
    ("MISOX9", ("\0X9", Signal("miso"))), ("QSPI_IO3", ("QSPI_\0", Signal("io", 3))),
    ("X1_SPI2.SCLK_DAC", ("X1_SPI2.\0_DAC", Signal("clk"))),
    ("I2S_SCLK", None), ("GPIO_IO3", None), ("LINK_MISO+", None), ("DDR_CK", None)])
def test_spi_names(name, got):
    assert parse_spi(name) == got


@pytest.mark.parametrize("name, sig", [
    ("SD_CLK", Signal("clk")), ("/IO/SDIO1_D3", Signal("dat", 3)),
    ("EMMC_DATA<7>_R", Signal("dat", 7)), ("SDMMC2.CMD", Signal("cmd")),
    ("EMMC_RCLK", Signal("ds")), ("SD_DAT0", Signal("dat", 0))])
def test_sd_names(name, sig):
    got = parse_sd(name)
    assert got is not None and got[1] == sig


@pytest.mark.parametrize("name", ["SDA", "SD_POWER", "MOD_SD1_RXD_P", "USDT_CLK", "SD_AUX1_REFCLK"])
def test_names_that_are_not_sd(name):
    assert parse_sd(name) is None


def test_role_text():
    assert signal_from_text(" IO:3 ") == Signal("io", 3)
    assert signal_from_text("dat") == Signal("dat", 0) and signal_from_text("none")
    assert not any(signal_from_text(t) for t in ("", "io:9", "clk:1", "data"))


def test_setup_drops_what_it_cannot_use():
    d = {"buses": {"A": {"host": "U1", "clock_hz": 50e6, "late": True}, "B": {"clock_hz": -1},
                   "C": 4},
         "parts": {"U2": {"su_s": 1e-9, "tv_s": "x", "fmax_hz": 5}, "U3": {"su_s": True}},
         "nets": {"N": {"role": "mosi", "bus": "X"}, "M": {"role": "lane"}}}
    s = BusesSetup.from_dict(d)
    assert s.buses["A"] == BusSetup("U1", 50e6, 0, True) and s.buses["B"] == BusSetup()
    assert s.parts == {"U2": {"su_s": 1e-9}} and list(s.nets) == ["N"]
    assert BusesSetup.from_dict(s.to_dict()).to_dict() == s.to_dict()


def test_a_bus_and_its_flight_times():
    r = _run()
    assert r.bus.name == "SPI" and (r.bus.host, r.bus.devices) == ("U1", ["U2"])
    assert [k.signal.name for k in r.bus.lines] == ["Clock", "MISO", "MOSI"]
    by = {(f.line.signal.name, f.driver): f.to for f in r.flights}
    assert set(by) == {("Clock", "U1"), ("MISO", "U2"), ("MOSI", "U1")}
    # 60 mm on an outer layer is about 0.35 ns, and the 5 pF input adds to it.
    assert 0.3e-9 < by["Clock", "U1"]["U2"] < 1.0e-9
    assert by["MOSI", "U1"]["U2"] == pytest.approx(by["Clock", "U1"]["U2"], abs=2e-12)
    assert r.verdict in ("UNCHECKED", "WARN") and _checks(r, "Read setup") == {"MISO": "UNCHECKED"}


def test_the_round_trip_sets_the_clock():
    """Read data has half a clock for: the clock out, the device's 6 ns, the
    data back and the host's 3 ns."""
    figures = {"parts": {"U2": FLASH, "U1": MCU}}
    r = _run(setup=figures)
    there = next(f.to["U2"] for f in r.flights if f.line.signal.name == "Clock")
    back = next(f.to["U1"] for f in r.flights if f.line.signal.name == "MISO")
    assert r.fmax_hz == pytest.approx(0.5 / (there + back + 9e-9), rel=1e-3)
    assert r.highest.mode.label == "33 MHz" and "Read setup of MISO" in r.next_limit
    late = _run(setup=figures | {"buses": {"SPI": {"late": True}}})
    # Then the write setup is what counts: 4 ns and 2 ns of half a clock.
    assert late.fmax_hz == pytest.approx(0.5 / 6e-9, rel=0.02)
    assert late.highest.mode.label == "80 MHz"
    far = _run(setup=figures, length_mm=300.0)
    assert far.fmax_hz < r.fmax_hz * 0.9


def test_the_clock_wanted():
    r = _run(setup={"parts": {"U2": FLASH, "U1": MCU}, "buses": {"SPI": {"clock_hz": 60e6}}})
    assert r.shown.mode.label == "60 MHz" and r.verdict == "FAIL"
    assert _checks(r, "Write setup") == {"MOSI": "PASS"}
    fast = _run(setup={"parts": {"U2": {"fmax_hz": 20e6}}})
    assert fast.highest.mode.label == "20 MHz"
    assert "Clock of the part of U2" in fast.next_limit


def test_write_data_that_leads_the_clock_eats_the_hold_time():
    """4.8 ns of half a 104 MHz clock, less 4.2 ns: 200 mm is over 1 ns."""
    setup = {"parts": {"U2": {"h_s": 4.2e-9}}}
    assert _checks(_run(setup=setup), "Write hold", "104 MHz") == {"MOSI": "PASS"}
    late = _run(setup=setup, extra_mm={"SPI_CLK": 200.0})
    assert _checks(late, "Write hold", "104 MHz") == {"MOSI": "FAIL"}


def test_quad_lines_go_both_ways():
    r = _run(nets=QSPI)
    assert r.bus.name == "FLASH_SPI"
    assert len([f for f in r.flights if f.line.signal.name == "IO2"]) == 2
    assert set(_checks(r, "Read setup")) == {"IO0", "IO1", "IO2", "IO3"}


def test_ringing_and_the_resistor_that_cures_it():
    strong = SimSettings(driver_r_ohm=12.0, rise_s=0.5e-9)
    r = _run(length_mm=150.0, settings=strong)
    c = next(c for c in r.shown.checks if c.name == "Overshoot" and c.where == "Clock")
    assert c.status == "WARN" and "Ω at U1 gives" in c.value
    cured = _run(length_mm=150.0, series="39R", settings=strong)
    assert _checks(cured, "Overshoot")["Clock"] == "PASS"
    assert cured.bus.devices == ["U2"]


def test_sd_card():
    r = _run("sd", SD, socket=True, pullup="47k")
    assert r.bus.kind == "sd" and r.bus.devices == ["J1"]
    assert [m.mode.label for m in r.modes] == ["Default speed", "High speed", "DDR50", "SDR50",
                                               "SDR104"]
    assert set(_checks(r, "Pull-up").values()) == {"PASS"} and len(_checks(r, "Pull-up")) == 5
    assert set(_checks(_run("sd", SD, socket=True, pullup="1k"), "Pull-up").values()) == {"WARN"}
    assert _checks(_run("sd", SD, socket=True), "Pull-up") == {"": "INFO"}
    # DDR50 answers in 7 ns of a 10 ns half clock.
    late = next(c for c in r.modes[2].checks if c.name == "Read setup" and c.where == "DAT0")
    assert late.status == "UNCHECKED" and 0 < late.margin * 20 < 3.0


def test_sd_modes_follow_the_length_and_the_match():
    setup = {"parts": {"U1": {"su_s": 0.5e-9, "tv_s": 0.5e-9}}}
    near = _run("sd", SD, setup, socket=True, pullup="47k")
    far = _run("sd", SD, setup, socket=True, pullup="47k", length_mm=300.0)
    assert highest_text(near).startswith("SDR104")
    # The long way there and back: only a host that tunes its read point copes.
    assert [m.mode.label for m in far.modes if m.verdict == "FAIL"] == ["DDR50", "SDR50"]
    assert "Read setup" in far.next_limit and far.highest.mode.label == "SDR104"
    # 150 mm is about 0.9 ns: over a tenth of a 208 MHz bit, and late to write.
    odd = _run("sd", SD, setup, socket=True, pullup="47k", extra_mm={"SD_DAT2": 150.0})
    assert _checks(odd, "Read data lines apart", "SDR104") == {"DAT2": "WARN"}
    assert _checks(near, "Read data lines apart", "SDR104")
    assert "WARN" not in _checks(near, "Read data lines apart", "SDR104").values()


def test_emmc_with_a_strobe():
    r = _run("sd", EMMC, pullup="47k")
    assert r.bus.kind == "emmc" and r.modes[-1].mode.label == "HS400"
    assert _checks(r, "Read data to its strobe", "HS400")
    none = _run("sd", EMMC[:-1], pullup="47k")
    assert [m.mode.label for m in none.modes] == ["High speed SDR", "High speed DDR", "HS200"]


def test_nets_named_by_hand():
    nets = ("A", "B", "C", "D")
    board = clocked_design(nets).board()
    x = build_extended_nets(board)
    assert not run_buses("spi", board, None, x).links
    by_hand = ProjectFile(interfaces={"spi": {"nets": {
        "A": {"role": "clk", "bus": "ADC"}, "B": {"role": "miso", "bus": "ADC"}}}})
    res = run_buses("spi", board, by_hand, x)
    assert [r.bus.name for r in res.links] == ["ADC"]


class _Main:
    def __init__(self, board):
        self.board, self.project = board, ProjectFile()
        self.xnets = build_extended_nets(board)


def test_page():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.clocked_bus_tab import SdTab, SpiTab
    app = QApplication.instance() or QApplication([])
    said: list[str] = []
    window = _Main(clocked_design().board())
    page = SpiTab(window, said.append, lambda: "x", lambda: "")
    page.clear()

    def go(start, of=page) -> None:
        start()
        assert of.wait(60)
        app.processEvents()
        assert of.wait(60)
        app.processEvents()

    def column(table, c: int) -> list[str]:
        return [table.table.item(r, c).text() for r in range(table.table.rowCount())]
    assert page.count_on(window.board, window.project, window.xnets) == 1
    go(page.run)
    assert column(page.lines, 0) == ["Clock", "MISO", "MOSI"]
    assert column(page.parts, 0) == ["U1", "U2"] and column(page.parts, 3) == ["-", ""]
    go(lambda: page.parts.table.item(1, 4).setText("12"))
    assert window.project.interfaces["spi"]["parts"] == {"U2": {"tv_s": pytest.approx(12e-9)}}
    assert "33 MHz" in column(page.buses, 6)[0]
    page.parts.table.item(1, 4).setText("lots")
    assert said and column(page.parts, 4)[1] == "12"

    def clock(text: str) -> None:
        page.clock.setText(text)
        page.clock.editingFinished.emit()
    go(lambda: clock("50"))
    assert page.mode.currentText() == "50 MHz" and page.statuses()["SPI_MISO"] == "FAIL"
    assert "SPI_MOSI" not in page.statuses()
    go(lambda: page.lines.table.item(1, 1).setText("none"))
    assert column(page.lines, 0) == ["Clock", "MOSI"]
    page.clear()
    assert page.buses.table.rowCount() == 0

    card = _Main(clocked_design(SD, socket=True).board())
    sd = SdTab(card, said.append, lambda: "x", lambda: "")
    go(sd.run, sd)
    assert column(sd.parts, 2) == ["", "by the mode"]
    go(lambda: (sd.want.setCurrentIndex(1), sd.want.activated.emit(1)), sd)
    assert card.project.interfaces == {"sd": {"buses": {"SD": {"want": 1}}}}


def test_a_pull_up_with_no_value_is_left_out():
    r = _run("sd", SD, socket=True, pullup="DNF?")
    assert set(_checks(r, "Pull-up").values()) == {"WARN"}
    assert not _checks(r, "Level") and any("could not be read" in n for n in r.notes)


def test_a_line_that_is_not_joined_fails():
    board = clocked_design(open_mm=1.0).board()
    res = run_buses("spi", board, None, build_extended_nets(board))
    assert _checks(res.links[0], "Route") == {"Clock": "FAIL"}
    assert highest_text(res.links[0]) == "none: 10 MHz fails"
