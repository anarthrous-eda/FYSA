"""I2C buses: finding them, the circuit against closed forms, margins,
pull-up range, and the command, report and tab that show them."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from fysa.board import load_board
from fysa.i2c_bus import I2cSetup, bus_devices, library, line_of_name, recognise
from fysa.project_file import ProjectFile
from fysa.sim import i2c
from fysa.sim.i2c import (
    MODES,
    BusDevice,
    PullUp,
    RcLine,
    Sink,
    edge,
    levels,
    run_i2c,
    suggest,
)
from fysa.sim.models import ModelSet
from fysa.xnets import build_extended_nets
from tests.design_builder import DesignBuilder

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

STD, FAST, PLUS = MODES
LN = math.log(0.7 / 0.3)                 # 0.8473, UM10204 equation 1


def one_node(r: float, c: float, leak: float = 0.0, vdd: float = 3.3) -> RcLine:
    return RcLine(np.array([c]), (), np.array([leak]), (PullUp("R1", 0, r, vdd),))


def design(pullup: str | None = "4.7k", *, series: str | None = None, cross: bool = False,
           u2: str = "INA238AIDGSR") -> DesignBuilder:
    """A controller and a sensor on one bus over a ground plane."""
    d = DesignBuilder(power_ports=["+3V3", "GND"])
    d.pour("GND", -10, -10, 90, 40, layer=32)
    d.part("U1", "MCU", {"1": "I2C1_SCL", "2": "I2C1_SDA", "3": "GND"})
    a, b = ("SENS_SDA", "SENS_SCL") if cross else ("SENS_SCL", "SENS_SDA")
    if series is not None:
        d.part("R3", series, {"1": "I2C1_SCL", "2": a})
        d.part("R4", series, {"1": "I2C1_SDA", "2": b})
        d.part("U2", u2, {"1": a, "2": b, "3": "GND"})
    else:
        d.part("U2", u2, {"1": "I2C1_SCL", "2": "I2C1_SDA", "3": "GND"})
    if pullup is not None:
        d.part("R1", pullup, {"1": "I2C1_SCL", "2": "+3V3"})
        d.part("R2", pullup, {"1": "I2C1_SDA", "2": "+3V3"})
    d.track("I2C1_SCL", (0, 0), (80, 0), 0.2)
    d.track("I2C1_SDA", (0, 5), (80, 5), 0.2)
    return d


def run(d: DesignBuilder, i2c_doc: dict | None = None):
    board = d.board()
    project = ProjectFile(i2c=i2c_doc or {})
    return run_i2c(board, project, build_extended_nets(board))


# --- names ---------------------------------------------------------------------------

@pytest.mark.parametrize(("net", "line"), [
    ("I2C1_SCL", "scl"), ("I2C1_SDA", "sda"), ("SCL3", "scl"), ("/MCU/SDA", "sda"),
    ("I2CSCL", "scl"), ("PMBUS_CLK", "scl"), ("PMBUS_DATA", "sda"), ("SMBCLK", "scl"),
    ("SMBDAT", "sda"), ("AD_SCL_RADC1", "scl"),
    ("SPI_CLK", None), ("DATA0", None), ("SCLK", None), ("USDATA", None), ("GND", None),
])
def test_net_names(net, line):
    found = line_of_name(net)
    assert (found[0] if found else None) == line


def test_a_bus_is_found_through_series_parts():
    board = design(series="100").board()
    (bus,) = recognise(board, I2cSetup(), build_extended_nets(board))
    assert bus.name == "I2C1"
    assert set(bus.scl.nets) == {"I2C1_SCL", "SENS_SCL"}
    assert not bus.faults


def test_clock_joined_to_data_is_a_fault():
    (b,) = run(design(series="0", cross=True)).buses
    assert b.verdict == "FAIL"
    assert any("SENS_SDA is joined to I2C1_SCL" in f for f in b.bus.faults)


def test_a_bus_named_by_hand():
    d = DesignBuilder(power_ports=["+3V3"])
    d.part("U1", "MCU", {"1": "NETA", "2": "NETB"})
    d.part("U2", "X", {"1": "NETA", "2": "NETB"})
    assert not run(d).buses
    (b,) = run(d, {"named": {"MINE": ["NETA", "NETB"]}}).buses
    assert b.name == "MINE"


# --- device figures --------------------------------------------------------------------

def _devices(setup: I2cSetup, **kw) -> dict[str, BusDevice]:
    board = design(**kw).board()
    (bus,) = recognise(board, setup, build_extended_nets(board))
    return {d.designator: d
            for d in bus_devices(board, bus.scl, "scl", 3.3, setup, ModelSet())}


def test_figures_come_from_the_user_then_the_datasheet_then_the_limit():
    d = _devices(I2cSetup())
    assert (d["U2"].leak.value, d["U2"].leak.basis) == (pytest.approx(1e-6), "datasheet")
    assert (d["U2"].c.value, d["U2"].c.basis) == (pytest.approx(10e-12), "assumed")
    assert (d["U1"].leak.value, d["U1"].leak.basis) == (pytest.approx(10e-6), "assumed")
    d = _devices(I2cSetup(devices={"U2": {"leak_a": 3e-6, "c_f": 4e-12}}))
    assert (d["U2"].leak.value, d["U2"].c.value) == (3e-6, 4e-12)
    assert d["U2"].leak.basis == d["U2"].c.basis == "user"


def test_every_library_part_names_its_source():
    for p in library():
        assert p.get("source") or p["role"] == "switch", p["name"]
        if "vol_v" in p and "iol_ma" not in p:
            assert "fmplus_ma" in p


# --- the circuit against closed forms ---------------------------------------------------

def test_rise_time_is_0_8473_rc():
    ln = one_node(4700, 100e-12)
    s = Sink("U1", 0, 0.0, 0.4 / 3e-3, 3e-3)
    e = edge(ln, [s], [("U1", 0)], 3.3, True)
    assert e.seconds == pytest.approx(LN * 4700 * 100e-12, rel=1e-4)
    r = 1 / (1 / 4700 + 3e-3 / 0.4)                    # both resistors pull on the fall
    end = 3.3 * r / 4700
    want = r * 100e-12 * math.log((0.7 * 3.3 - end) / (0.3 * 3.3 - end))
    assert edge(ln, [s], [("U1", 0)], 3.3, False).seconds == pytest.approx(want, rel=1e-4)


def test_leakage_lowers_high_and_slows_the_rise():
    ln = one_node(10e3, 100e-12, leak=30e-6)
    s = Sink("U1", 0, 0.0, 0.4 / 3e-3, 3e-3)
    lv = levels(ln, [s], [("U1", 0)])
    assert lv.high_v == pytest.approx(3.3 - 0.3)
    want = 10e3 * 100e-12 * math.log((3.0 - 0.99) / (3.0 - 2.31))
    assert edge(ln, [s], [("U1", 0)], 3.3, True).seconds == pytest.approx(want, rel=1e-4)


def test_two_nodes_agree_with_small_time_steps():
    ln = RcLine(np.array([50e-12, 80e-12]), ((0, 1, 330.0),), np.array([0.0, 10e-6]),
                (PullUp("R1", 0, 2200, 3.3),))
    s = Sink("U2", 1, 0.0, 100.0, 4e-3)
    v0 = ln.settled(s)
    v, _tau = ln.response(v0)
    g, b = ln.matrices()
    dt, x = 0.02e-9, v0.copy()
    for _ in range(5000):
        x = x + dt * (b - g @ x) / ln.c
    assert v(np.array([100e-9]))[0] == pytest.approx(x, rel=1e-3)


def test_a_line_leaked_away_never_rises():
    ln = one_node(1e6, 100e-12, leak=10e-6)
    s = Sink("U1", 0, 0.0, 133.0, 3e-3)
    assert edge(ln, [s], [("U1", 0)], 3.3, True).seconds == math.inf


# --- a whole bus ------------------------------------------------------------------------

def test_bus_margins_and_pullup_range():
    (b,) = run(design()).buses
    assert b.vdd == pytest.approx(3.3)
    r = b.lines["scl"]
    assert r.length_mm == pytest.approx(80, rel=0.02)
    assert 2e-12 < r.c_copper_f < 12e-12
    assert r.cb_f == pytest.approx(r.c_copper_f + 20e-12)
    assert r.r_ohm == pytest.approx(4700)
    std, fast, plus = b.modes
    assert std.verdict == "PASS"
    assert fast.rise["scl"].seconds == pytest.approx(LN * 4700 * r.cb_f, rel=0.05)
    # Leakage only makes the largest pull-up smaller than equation 1's.
    eq1 = PLUS.tr_max / (LN * r.cb_f)
    assert 0.85 * eq1 < plus.pullup["scl"].r_max < eq1
    # Equation 2: (VDD - VOL) / IOL, less the leakage the device also sinks.
    assert fast.pullup["scl"].r_min == pytest.approx((3.3 - 0.4) / 3e-3, rel=0.01)
    assert plus.pullup["scl"].action == ("keep" if 4700 <= plus.pullup["scl"].r_max
                                         else "change")


def test_a_weak_pullup_fails_fast_mode_and_the_suggestion_passes():
    d = {"buses": {"I2C1": {"pullup_ohm": 10e3, "extra_f": 60e-12}}}
    (b,) = run(design(), d).buses
    fast = b.modes[1]
    assert fast.verdict == "FAIL"
    assert b.fmax_hz == pytest.approx(100e3)
    e = max(x.seconds for x in fast.rise.values()) + max(x.seconds for x in fast.fall.values())
    assert b.fmax_period_hz == pytest.approx(min(400e3, 1 / (1.9e-6 + e)))
    assert "outside the standard" in i2c.fmax_text(b)
    p = fast.pullup["scl"]
    assert p.action == "change" and p.suggested is not None
    d["buses"]["I2C1"]["pullup_ohm"] = p.suggested
    (b,) = run(design(), d).buses
    assert b.modes[1].verdict in ("PASS", "WARN")
    assert b.modes[1].bus_ok


def test_too_much_capacitance_has_no_pullup():
    (b,) = run(design(), {"buses": {"I2C1": {"extra_f": 900e-12}}}).buses
    assert b.modes[0].verdict == "FAIL"                 # over 400 pF
    p = b.modes[2].pullup["scl"]
    assert not p.possible and p.action == "none"


def test_no_pullup_is_not_judged_but_gets_a_range():
    (b,) = run(design(pullup=None)).buses
    assert b.verdict == "UNCHECKED" and b.fmax_hz is None
    p = b.modes[1].pullup["scl"]
    assert p.now is None and p.suggested is not None and p.r_min < p.suggested < p.r_max
    assert any("No pull-up" in n for n in b.notes)


def test_a_value_with_its_tolerance_is_read():
    (b,) = run(design(pullup="2.2K 1%")).buses
    assert b.lines["scl"].r_ohm == pytest.approx(2200)


def test_a_buffers_fixed_low_level_is_a_warning():
    d = design()
    d.part("U3", "PCA9517ADP", {"6": "I2C1_SDA", "7": "I2C1_SCL"})
    (b,) = run(d).buses
    low = next(c for c in b.modes[0].checks if c.name == "LOW level" and c.line == "SCL")
    assert low.value == pytest.approx(0.6, abs=0.01)
    assert low.status == "WARN" and "by design" in low.detail


def test_the_clock_period_adds_up_to_the_limit():
    """tLOW + tHIGH + tr + tf at their limits is exactly one period."""
    for m in MODES:
        assert m.t_low + m.t_high + m.tr_max + m.tf_max == pytest.approx(1 / m.f_hz)


def test_suggested_values():
    assert suggest(1000, 5000, 4700) == ("keep", None)
    assert suggest(1000, 5000, 10e3) == ("change", 4300)
    assert suggest(1000, 5000, 100) == ("change", 1100)
    assert suggest(5000, 1000, 100) == ("none", None)


def test_waveforms_keep_the_shortest_low_and_high():
    (b,) = run(design()).buses
    for m in b.modes[:2]:
        w = i2c.waveforms(b, m)
        assert w.t_low >= m.mode.t_low * 0.995
        assert w.t_high >= m.mode.t_high * 0.995
        assert w.scl.max() <= 3.3 + 1e-9 and w.scl.min() >= 0


def test_via_factor_against_the_field_solution():
    """VIA_PADS stands in for the field solution of each via."""
    from dataclasses import replace

    from fysa.sim.netgraph import ViaOptions, build_graph
    from fysa.sim.settings import SimSettings
    d = design()
    d.via("I2C1_SCL", 40, 0)
    d.track("I2C1_SCL", (40, 0), (40, -8), 0.2, layer=32)
    opts = ViaOptions.from_settings(SimSettings())
    board = d.board()

    def total(o) -> float:
        g = build_graph(board, ["I2C1_SCL"], (), via_options=o, gaps=False)
        return sum(q.barrel_delay_s / q.z0 for q in g.barrels)
    full, coax = total(opts), total(replace(opts, fields=False))
    assert abs(i2c.VIA_PADS * coax - full) < 0.5e-12


# --- the project, command, report and tab ------------------------------------------------

def test_project_round_trip(tmp_path):
    setup = I2cSetup(named={"A": ("X", "Y")})
    setup.set_value("buses", "I2C1", "pullup_ohm", 2200)
    setup.set_value("devices", "U2", "leak_a", 1e-6)
    p = ProjectFile(i2c=setup.to_dict())
    assert I2cSetup.of(p) == setup
    assert "i2c" in p.to_dict(tmp_path) and "i2c" not in ProjectFile().to_dict(tmp_path)
    setup.set_value("devices", "U2", "leak_a", None)
    assert "devices" not in setup.to_dict()


def test_command(capsys):
    import argparse

    from fysa import cli_i2c
    ap = argparse.ArgumentParser()
    cli_i2c.add_parser(lambda _name, _help: ap)
    board = design().board()
    project = ProjectFile()
    args = ap.parse_args(["--pullup", "I2C1=10k", "--extra-pf", "I2C1=60", "--device",
                          "U2:leak_ua=2,c_pf=5", "--save"])
    text, save, failed = cli_i2c.cmd_i2c(board, project, args)
    assert save and not failed
    assert "Bus I2C1" in text and "400 kHz (Fast-mode): FAIL" in text
    assert project.i2c["devices"]["U2"] == {"leak_a": pytest.approx(2e-6),
                                            "c_f": pytest.approx(5e-12)}
    out, _save, _failed = cli_i2c.cmd_i2c(board, project, ap.parse_args(["--json"]))
    doc = json.loads(out)
    assert doc["buses"][0]["lines"]["scl"]["pullup_ohm"] == pytest.approx(10e3)
    assert len(doc["buses"][0]["modes"]) == 3
    with pytest.raises(SystemExit):
        cli_i2c.cmd_i2c(board, project, ap.parse_args(["--device", "U9:leak_ua=1"]))


def test_report_sections():
    from fysa.report.i2c_section import i2c_sections
    secs, findings = i2c_sections(run(design(series="0", cross=True)))
    assert [s.id for s in secs] == ["i2c_speeds", "i2c_devices", "i2c_checks"]
    for s in secs:
        assert len(s.rows) == len(s.statuses) > 0
        assert all(len(r) == len(s.columns) for r in s.rows)
    assert "joined" in findings[0].detail


class _Main:
    def __init__(self, board, project):
        self.board, self.project = board, project
        self.xnets = build_extended_nets(board)


def test_tab_runs_and_takes_edits():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.i2c_tab import I2cTab
    said: list[str] = []
    tab = I2cTab(_Main(design().board(), ProjectFile()), said.append, lambda: "x", lambda: "")

    def finish() -> None:
        assert tab.wait(60)
        app.processEvents()
    tab.run()
    finish()
    assert tab.buses.table.rowCount() == 3
    assert tab.statuses() == {"I2C1_SCL": "PASS", "I2C1_SDA": "PASS"}
    assert tab.checks.table.rowCount() > 10
    e = tab.inputs["pullup_ohm"]
    e.setText("20k")
    e.setModified(True)
    tab._on_bus_input()
    finish()
    assert tab.main.project.i2c == {"buses": {"I2C1": {"pullup_ohm": 20000.0}}}
    assert tab.buses.table.item(0, 7).text() == "20 kΩ"
    row = next(r for r in range(tab.devices.table.rowCount())
               if tab.devices.table.item(r, 0).text() == "U1")
    tab.devices.table.item(row, 4).setText("0.5")
    finish()
    assert tab.main.project.i2c["devices"]["U1"]["leak_a"] == pytest.approx(0.5e-6)
    e.setText("abc")
    e.setModified(True)
    tab._on_bus_input()
    assert said and e.text() == "20000"


def test_tab_keeps_what_is_typed_during_a_run():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.i2c_tab import I2cTab
    tab = I2cTab(_Main(design().board(), ProjectFile()), print, lambda: "x", lambda: "")
    tab.show()

    def finish() -> None:
        assert tab.wait(60)
        app.processEvents()

    def cell(col: int):
        t = tab.devices.table
        return next(t.item(r, col) for r in range(t.rowCount()) if t.item(r, 0).text() == "U1")
    tab.run()
    finish()
    tab.views.setCurrentIndex(2)

    # Two figures of a device and one of the bus, with no wait between them.
    cell(4).setText("0.5")
    assert tab.runner.busy
    cell(6).setText("7")
    e = tab.inputs["pullup_ohm"]
    e.setText("20k")
    e.setModified(True)
    tab._on_bus_input()
    finish()
    assert tab.main.project.i2c["devices"]["U1"] == pytest.approx({"leak_a": 0.5e-6, "c_f": 7e-12})
    assert (cell(4).text(), cell(6).text(), e.text()) == ("0.5", "7", "20000")
    assert tab.buses.table.item(0, 7).text() == "20 kΩ"

    # A run that ends during typing leaves the editor and the input alone.
    tab.run()
    extra = tab.inputs["extra_f"]
    extra.setText("3")
    extra.setModified(True)
    old = tab.result
    tab.devices.table.editItem(cell(6))
    editor = tab.devices.table.viewport().findChild(QLineEdit)
    editor.setText("8")
    finish()
    assert tab.result is old and editor.text() == "8" and extra.text() == "3"
    QTest.keyClick(editor, Qt.Key.Key_Return)
    app.processEvents()             # Qt takes the text on the next event
    finish()
    assert cell(6).text() == "8" and tab.result is not old

    # Escape gives the typing up: the result that waited is shown.
    tab.run()
    old = tab.result
    tab.devices.table.editItem(cell(6))
    editor = tab.devices.table.viewport().findChild(QLineEdit)
    finish()
    assert tab.result is old
    QTest.keyClick(editor, Qt.Key.Key_Escape)
    app.processEvents()
    assert tab.result is not old and cell(6).text() == "8"
    tab.close()


def test_example_board_is_what_its_tool_writes_and_fails_at_400_khz():
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("make_i2c_board", root / "tools/make_i2c_board.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for name, text in tool.board_files().items():
        assert (tool.OUT / name).read_text(encoding="utf-8") == text, name
    board = load_board(tool.OUT / "I2C_Board.kicad_pcb")
    (bus,) = run_i2c(board, ProjectFile(), build_extended_nets(board)).buses
    assert [m.verdict for m in bus.modes] == ["PASS", "FAIL", "FAIL"]
    assert [d.designator for d in bus.lines["scl"].devices] == ["U1", "U2", "U3", "U4", "J1"]


def test_interfaces_tab_shows_what_the_board_has():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.interfaces_tab import InterfacesTab
    main = _Main(design().board(), ProjectFile())
    tab = InterfacesTab(main, print, lambda: "x", lambda: "")
    tab.refresh_found()
    names = [tab.views.tabText(i) for i in range(tab.views.count()) if tab.views.isTabVisible(i)]
    assert names == ["I2C (1)"] and tab.state() is None

    def run() -> None:
        tab.run()
        page = tab.pages["I2C"]
        assert tab.busy and not tab.run_btn.isEnabled()
        assert page.wait(60)
        while tab.busy:
            app.processEvents()
    run()
    assert tab.run_btn.isEnabled() and tab.state() == ""
    assert tab.statuses() == {"I2C1_SCL": "PASS", "I2C1_SDA": "PASS"}
    tab.mark_stale()
    assert tab.state() == "stale" and tab.pages["I2C"].stale
    run()
    assert tab.state() == ""

    # Another board with none of them: nothing to run, and that is a result.
    main.board = DesignBuilder().board()
    main.xnets = build_extended_nets(main.board)
    tab.clear()
    assert not any(tab.views.isTabVisible(i) for i in range(tab.views.count()))
    assert tab.state() is None and "found by net name" in tab.status.text()
    tab.run()
    assert tab.state() == "" and tab.statuses() == {}
    tab.show_all.setChecked(True)
    assert all(tab.views.isTabVisible(i) for i in range(tab.views.count()))
