"""The ``usb``, ``lvds``, ``mipi``, ``spi`` and ``sd`` commands, and the report."""
from __future__ import annotations

import json

import pytest

from fysa.cli import main

from . import clocked_board, pair_board


def test_usb_command(tmp_path, capsys):
    board = pair_board.write_kicad(tmp_path, pair_board.USB3, connector=True)
    assert main(["usb", str(board), "--link", "USB:want=2,extra_pf=0.2,share_pct=40",
                 "--save"]) == 0
    out = capsys.readouterr().out
    assert "Highest speed: Gen" in out and "at Gen 2" in out
    saved = json.loads(board.with_suffix(".fysa").read_text(encoding="utf-8"))["interfaces"]
    assert saved == {"usb": {"links": {"USB": {
        "want": 2, "share": pytest.approx(0.4), "extra_f": pytest.approx(0.2e-12)}}}}
    assert main(["usb", str(board), "--only", "USB", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["links"][0]["judged_at"] == "Gen 2" and doc["links"][0]["kind"] == "usb3"


def test_spi_command(tmp_path, capsys):
    board = clocked_board.write_kicad(tmp_path)
    how = ["spi", str(board), "--part", "U2:su_ns=2,h_ns=3,tv_ns=6", "--part", "U1:su_ns=3,tv_ns=4"]
    assert main([*how, "--only", "SPI", "--save"]) == 0
    out = capsys.readouterr().out
    assert "Highest speed: 33 MHz" in out and "Read setup" in out and "there and back" in out
    saved = json.loads(board.with_suffix(".fysa").read_text(encoding="utf-8"))["interfaces"]["spi"]
    assert saved["parts"]["U2"]["tv_s"] == pytest.approx(6e-9)
    assert main(["spi", str(board), "--bus", "SPI:clock_mhz=80", "--fail-exit"]) == 1
    capsys.readouterr()
    assert main(["spi", str(board), "--bus", "SPI:clock_mhz=80,late=yes", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["buses"][0]["judged_at"] == "80 MHz" and doc["buses"][0]["verdict"] == "PASS"


def test_nets_given_by_hand(tmp_path, capsys):
    pairs = {"X": ("AP", "AN")}
    (tmp_path / "a").mkdir()
    board = pair_board.write_kicad(tmp_path / "a", pairs)
    assert main(["lvds", str(board)]) == 0
    assert "No LVDS link found" in capsys.readouterr().out
    assert main(["lvds", str(board), "--pair", "AP,AN=d:0"]) == 0
    assert "Link " in capsys.readouterr().out
    (tmp_path / "b").mkdir()
    bus = clocked_board.write_kicad(tmp_path / "b", ("CK", "DO"))
    assert main(["spi", str(bus), "--net", "CK=clk@ADC", "--net", "DO=miso@ADC"]) == 0
    assert "Bus ADC: SPI, U1 to U2" in capsys.readouterr().out


@pytest.mark.parametrize("args", [
    ["usb", "--link", "USB:want=9"], ["usb", "--link", "USB:speed=1"], ["usb", "--link", "want=1"],
    ["usb", "--role", "USB_D_P=dq:0"], ["usb", "--only", "nothing"],
    ["spi", "--part", "U9:su_ns=1"], ["spi", "--part", "U2:su_ns=lots"],
    ["spi", "--bus", "SPI:want=2"], ["sd", "--bus", "SD:clock_mhz=5"],
    ["spi", "--net", "nowhere=clk"]])
def test_options_it_cannot_use(tmp_path, args):
    board = clocked_board.write_kicad(tmp_path)
    with pytest.raises(SystemExit) as e:
        main([args[0], str(board), *args[1:]])
    assert str(e.value).startswith("FYSA:")


def test_report(tmp_path, capsys):
    board = clocked_board.write_kicad(tmp_path, clocked_board.SD, socket=True, pullup="47k")
    assert main(["report", str(board), "--sd", "--usb", "--json"]) == 0
    text = capsys.readouterr().out
    assert "SD/eMMC: each speed" in text and "SD/eMMC: lines" in text and "USB: pairs" not in text
    (tmp_path / "usb").mkdir()
    pairs = pair_board.write_kicad(tmp_path / "usb", pair_board.USB2, connector=True)
    assert main(["report", str(pairs), "--usb", "--channels", "--json"]) == 0
    text = capsys.readouterr().out
    assert "USB: pairs" in text and "USB: checks" in text


def test_report_dialog_keeps_the_pages():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from fysa.report import ReportSettings
    from fysa.report.model import PAGES
    from fysa.viewer.report_dialog import ReportDialog
    app = QApplication.instance() or QApplication([])
    d = ReportDialog(ReportSettings(include_sd=True))
    d.pages["usb"].setChecked(True)
    d._accept()
    app.processEvents()
    assert [k for k in PAGES if getattr(d.settings, f"include_{k}")] == ["usb", "sd"]
