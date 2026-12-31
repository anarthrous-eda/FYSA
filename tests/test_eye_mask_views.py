"""Eye masks where they are used: SI Lab's Eye tab, table, report and command
line, and the board's channels, SI nets, tabs and settings."""
from __future__ import annotations

import json
import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.cli import main  # noqa: E402
from fysa.prelayout.run import judge_masks, simulate  # noqa: E402
from fysa.prelayout.templates import make  # noqa: E402
from fysa.prelayout.topology import Topology  # noqa: E402
from fysa.project_file import ProjectFile  # noqa: E402
from fysa.sim.channel import judge_mask, run_channels  # noqa: E402
from fysa.sim.eye_mask import MaskChoice  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402

from .conftest import SANDBOX  # noqa: E402
from .test_targets_checks import pair_board, with_classes  # noqa: E402

SMALL = {"eye_mask": "custom", "mask_x1_ui": 0.3, "mask_x2_ui": 0.4, "mask_inner_v": 0.05}
HUGE = SMALL | {"mask_inner_v": 2.0}


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from fysa.surface_format import install_default_surface_format
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    install_default_surface_format()
    yield QApplication.instance() or QApplication([])


# --- SI Lab ----------------------------------------------------------------------------

def test_a_run_holds_every_receiver_to_the_mask():
    topo = make("lvds")
    assert simulate(topo).masks() == []
    topo.settings["eye_mask"] = SMALL
    res = simulate(topo)
    row = res.rows()[0]
    m = res.cases[0].metrics[0]
    assert row["Result"] == "pass" and row["Eye mask"] == f"{m.mask.margin_pct:+.0f} %"
    assert m.mask.n_bits == 127                      # each bit of the pattern, once
    assert "Clears the typed-in mask" in row["Notes"]
    topo.settings["eye_mask"] = HUGE
    judge_masks(res, topo)                           # no new run
    assert res.rows()[0]["Result"] == "FAIL" and res.cases[0].passed is False


def test_an_accurate_run_too():
    topo = make("lvds")
    topo.settings["eye_mask"] = SMALL
    live, acc = (simulate(topo, engine=e).cases[0].metrics[0].mask for e in ("live", "accurate"))
    assert acc.judged and acc.margin_pct == pytest.approx(live.margin_pct, abs=15)


def test_the_mask_is_saved_with_the_topology(tmp_path):
    topo = make("lvds")
    topo.settings["eye_mask"] = MaskChoice.from_dict(SMALL).to_dict()
    again = Topology.load(topo.save(tmp_path / "x.whatif"))
    assert MaskChoice.from_dict(again.setting("eye_mask")) == MaskChoice.from_dict(SMALL)
    for bad in (None, 3, "usb", {"eye_mask": "no such mask"}):
        again.settings["eye_mask"] = bad
        assert simulate(again).masks() == []


def test_whatif_report_draws_and_explains_the_mask(tmp_path):
    from fysa.prelayout.report import eye_figures, write_html, write_pdf
    topo = make("lvds")
    plain = eye_figures(simulate(topo))[0][1]
    topo.settings["eye_mask"] = {"eye_mask": "usb2_hs_rx"}
    res = simulate(topo)
    assert eye_figures(res)[0][1] != plain
    text = write_html(topo, res, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<h2>Eye mask</h2>" in text and "Not judged against the USB 2.0" in text
    assert "Template 4" in text and "Not read in the standard itself" in text
    assert write_pdf(topo, res, tmp_path / "r.pdf").stat().st_size > 1000


def test_whatif_command_line(tmp_path, capsys):
    f = tmp_path / "x.whatif"
    make("lvds").save(f)
    run = ["whatif", "run", str(f)]
    small = [a for k, v in SMALL.items() if k != "eye_mask" for a in ("--mask-set", f"{k}={v}")]
    assert main([*run, "--mask", "custom", *small]) == 0
    out = capsys.readouterr().out
    assert "Eye mask" in out and "Mask: Typed-in mask" in out and "Smallest distance" in out
    assert main([*run, "--mask", "custom", *small, "--mask-set", "mask_inner_v=2"]) == 1
    for bad in (["--mask", "nope"], ["--mask-set", "x=1"], ["--mask-set", "mask_inner_v=a"],
                ["--mask-set", "mask_point=here"],
                ["--mask", "custom", "--mask-set", "mask_x1_ui=0.45"]):
        assert main([*run, *bad]) == 2, bad
    assert "eye_mask" not in json.loads(f.read_text(encoding="utf-8"))["settings"]
    assert main([*run, "--mask", "custom", *small, "--save"]) == 0
    assert json.loads(f.read_text(encoding="utf-8"))["settings"]["eye_mask"]["eye_mask"] == "custom"
    capsys.readouterr()
    assert main(["whatif", "masks"]) == 0
    out = capsys.readouterr().out
    assert "usb2_hs_rx" in out and "Drawn, not judged" in out


def test_whatif_window_picks_a_mask_without_a_new_run(qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    try:
        assert w.wait_idle(60000)
        r, res = w.results, w.result
        assert not r.eye_plot.layers["Mask"] and r.mask_bar.verdict.isHidden()
        assert r.mask_bar.combo.findData("auto") < 0
        r.mask_bar._set(MaskChoice.from_dict(SMALL))
        assert w.result is res and w.topo.settings["eye_mask"]["eye_mask"] == "custom"
        assert "Clears the typed-in mask" in r.mask_bar.verdict.text()
        shape = r.eye_plot.layers["Mask"][0]
        assert shape.get_visible()
        r.eye_plot._layer("Mask", False)             # its key button
        assert not shape.get_visible()
        r.draw_eye()
        assert not r.eye_plot.layers["Mask"][0].get_visible()      # and stays hidden
        heads = [r.table.horizontalHeaderItem(i).text() for i in range(r.table.columnCount())]
        assert "Eye mask" in heads
        w.undo.undo()
        assert r.mask_bar.choice() == MaskChoice()
    finally:
        w.setWindowModified(False)
        w.undo.setClean()
        w.close()


def test_the_eye_tabs_drop_downs_are_only_as_wide_as_their_entries(qapp):
    from PySide6.QtWidgets import QHBoxLayout, QWidget

    from fysa.viewer.mask_bar import MaskBar
    from fysa.viewer.snug_combo import SnugCombo
    pane = QWidget()
    row = QHBoxLayout(pane)
    run, bar = SnugCombo(), MaskBar(auto=False, inline=True)
    run.addItem("Typical")
    row.addWidget(run)
    row.addWidget(bar, 1)
    pane.resize(1800, 60)
    pane.show()
    qapp.processEvents()
    try:
        assert run.width() == run.sizeHint().width() < 200
        assert bar.combo.width() == bar.combo.sizeHint().width()
        assert bar.edit.x() - bar.combo.geometry().right() < 20      # its button beside it
        short = run.width()
        run.addItem("Slow, " + "R1.r=33, " * 30)     # a sweep's long run name
        qapp.processEvents()
        assert run.width() > short
        assert run.minimumSizeHint().width() < 200   # never holds the window wide
    finally:
        pane.close()


def test_mask_dialog_edits_only_a_typed_in_mask(qapp):
    from PySide6.QtWidgets import QDialogButtonBox

    from fysa.viewer.mask_bar import MaskDialog
    d = MaskDialog(MaskChoice("usb2_hs_rx"), auto=False)
    ok = d.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert not d.x1.isEnabled() and d.outer.value() == 575 and "Template 4" in d.source.text()
    d.mask_combo.setCurrentIndex(d.mask_combo.findData("custom"))
    assert d.x1.isEnabled() and d.outer.value() == 0
    d.x1.setValue(0.4)
    assert not ok.isEnabled() and d.problem.text()
    d.x1.setValue(0.1)
    d.inner.setValue(120)
    d.centre.setText("abc")
    assert not ok.isEnabled()
    d.centre.setText("0.6")
    d.jitter.setValue(0.05)
    d.point.setCurrentIndex(d.point.findData("tx_connector"))
    assert ok.isEnabled()
    assert d.value() == MaskChoice("custom", 0.1, 0.35, 0.12, 0.0, "0.6", 0.05, False, "tx_connector")
    # The typed values are kept while a built-in mask is chosen.
    assert MaskDialog(MaskChoice("off", 0.2, 0.3, 0.1), auto=True).value().mask_x1_ui == 0.2


# --- the board --------------------------------------------------------------------------

def usb_channel(monkeypatch, **settings):
    board = pair_board(length=40.0).board()
    with_classes(monkeypatch, board, {"USB2": ("LNK_P", "LNK_N")})
    c = run_channels(board, ProjectFile(), settings=SimSettings(**settings)).channels[0]
    assert c.profile == "usb2"
    return c


def test_a_usb2_channel_takes_its_mask_from_the_profile(monkeypatch):
    c = usb_channel(monkeypatch)
    check = {k.name: k for k in c.checks}["eye mask"]
    # The eye is at the receiver's pins, and the template is for the connector.
    assert check.status == "INFO" and check.value == "not judged"
    assert c.mask.mask.id == "usb2_hs_rx" and c.verdict in ("PASS", "WARN")
    judge_mask(c, SimSettings(mask_point="rx_connector"))
    assert c.mask.status == "PASS" and [k.name for k in c.checks].count("eye mask") == 1
    before = c.verdict
    judge_mask(c, SimSettings(eye_mask="custom", mask_inner_v=0.6))
    assert c.verdict == "FAIL" and c.flagged and "eye mask" in c.reasons
    judge_mask(c, SimSettings(eye_mask="off"))
    assert c.mask is None and c.verdict == before


def test_board_report_and_json_carry_the_mask(monkeypatch):
    from fysa.cli_json import channel_doc
    from fysa.report.sim_sections import channel_section
    from fysa.sim.channel import ChannelSetResult
    c = usb_channel(monkeypatch, mask_point="rx_connector")
    res = ChannelSetResult([c], SimSettings())
    sec, _ = channel_section(res)
    assert sec.rows[0][sec.columns.index("Eye mask")] == c.mask.margin_text
    assert "not a compliance result" in sec.note and len(sec.rows[0]) == len(sec.columns)
    doc = json.loads(json.dumps(channel_doc(pair_board().board(), res)["channels"][0]["eye_mask"],
                                allow_nan=False))
    assert doc["mask"] == "usb2_hs_rx" and doc["status"] == "PASS" and doc["bits"] > 400
    off, _ = channel_section(ChannelSetResult([usb_channel(monkeypatch, eye_mask="off")],
                                              SimSettings()))
    assert "Eye mask" not in off.columns


@pytest.fixture
def window(tmp_path, qapp):
    from fysa.viewer.window import FysaWindow
    for f in SANDBOX.parent.iterdir():
        if f.is_file() and f.suffix != ".fysa":
            shutil.copy(f, tmp_path / f.name)
    w = FysaWindow()
    w.open_design(tmp_path / SANDBOX.name)
    assert w.wait_loaded(300000)
    yield w
    w.close()


def test_board_tabs_share_one_mask_and_need_no_new_run(window):
    w = window
    w.si_tab.patterns.setText("P1V_TRACE")
    w.si_tab.run()
    assert w.si_tab.wait(600)
    w.channel_tab.singles.setText("P1V_TRACE")
    w.channel_tab.run()
    assert w.channel_tab.wait(600)
    si, chan = w.si_tab.result, w.channel_tab.result
    assert not w.si_tab.eye_plot.layers["Mask"]
    w.si_tab.mask_bar._set(MaskChoice.from_dict(SMALL))
    assert w.project.sim_settings["mask_inner_v"] == 0.05
    assert w.sim_setup.setting_widgets["eye_mask"].currentText() == "custom"
    assert w.channel_tab.mask_bar.choice() == MaskChoice.from_dict(SMALL)
    assert w.si_tab.result is si and w.channel_tab.result is chan
    assert not w.si_tab.stale and not w.channel_tab.stale
    for tab, table in ((w.si_tab, w.si_tab.nets), (w.channel_tab, w.channel_tab.chans)):
        assert tab.eye_plot.layers["Mask"] and "typed-in mask" in tab.mask_bar.verdict.text()
        heads = [table.table.horizontalHeaderItem(i).text() for i in range(table.table.columnCount())]
        assert table.table.item(0, heads.index("Eye mask margin (%)")).text() not in ("", "-")
    # From the Simulation tab, too; and any other setting still dates the results.
    box = w.sim_setup.setting_widgets["mask_inner_v"]
    box.setText("60")
    box.editingFinished.emit()
    assert w.si_tab.mask_bar.choice().mask_inner_v == pytest.approx(0.06)
    assert not w.si_tab.stale
    box = w.sim_setup.setting_widgets["clock_hz"]
    box.setText("40")
    box.editingFinished.emit()
    assert w.si_tab.stale
    # A mask picked on results that are out of date does not make them current.
    w.si_tab.mask_bar._set(MaskChoice())
    assert w.si_tab.stale and not w.si_tab.eye_plot.layers["Mask"]
