"""The results on screen and on the command line: summary tiles, verdict
columns, board colour modes, the Checklist tab, the path cursor, the
launcher's examples, and JSON output with exit codes."""
from __future__ import annotations

import json
import math
import os
import shutil

import numpy as np
import pytest
import shapely

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.cli import main  # noqa: E402
from fysa.impedance_sections import TraceStretch  # noqa: E402
from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM, ProjectFile  # noqa: E402
from fysa.targets import Target  # noqa: E402
from fysa.viewer import board_colours as bc  # noqa: E402
from fysa.viewer import board_key as bk  # noqa: E402

from .conftest import SANDBOX  # noqa: E402


# --- colour buckets (no Qt) -----------------------------------------------------------

FIFTY = Target(50.0, False, 10.0, "typed in")


def _stretch(net, z0, x=0.0, zdiff=None):
    line = shapely.LineString([(x, 0.0), (x + 2.0, 0.0)])
    return TraceStretch(net, 1, 0.2, line, line.length, line.buffer(0.1), z0, zdiff)


def test_impedance_buckets_and_legend():
    stretches = [_stretch(n, z) for n, z in
                 (("A", 40.0), ("B", 46.5), ("C", 50.5), ("D", 54.0), ("E", 65.0), ("F", 50.0))]
    groups, legend, title, tris = bc.impedance_groups(
        stretches, dict.fromkeys("ABCDE", FIFTY))
    assert groups == [({"F"}, bc.GREY), (set("ABCDE"), bc.NO_RESULT[0])]
    assert {c for c, _t in tris} == {c for _hi, c, _l in bc.IMPEDANCE_BUCKETS}
    assert len(legend) == 6 and all("(1 net, 2.0 mm)" in label for _c, label in legend)
    assert "target" in title
    # The worst buckets are drawn last, so they land on top.
    assert tris[-1][0] == bc.IMPEDANCE_BUCKETS[-1][1]


def test_a_net_has_the_colour_of_each_of_its_stretches():
    _low, _lowish, green, _highish, high = (c for _hi, c, _l in bc.IMPEDANCE_BUCKETS)
    # On average the net is on target; its neck is not.
    _g, legend, _t, tris = bc.impedance_groups(
        [_stretch("A", 50.0), _stretch("A", 50.0, 2.0), _stretch("A", 60.0, 4.0)],
        {"A": FIFTY})
    where = {c: (t[1][:, 0].min(), t[1][:, 0].max()) for c, t in tris}
    assert where[green] == pytest.approx((-0.1, 4.1)) and where[high] == pytest.approx((3.9, 6.1))
    assert [label.split("(")[-1] for _c, label in legend] == [
        "0)", "0)", "1 net, 4.0 mm)", "0)", "1 net, 2.0 mm)", "0)"]
    # A differential target compares Zdiff, or twice Z0 with no pair.
    diff = Target(100.0, True, 10.0, "typed in")
    assert _stretch("A", 57.5, zdiff=99.0).deviation_pct(diff) == pytest.approx(-1.0)
    assert _stretch("A", 57.5).deviation_pct(diff) == pytest.approx(15.0)


def test_crosstalk_buckets_follow_the_limit():
    groups, legend, _ = bc.crosstalk_groups({"V1": 0.5, "V2": 4.0, "V3": 9.0},
                                            {"V1": ("V1", "V1B")}, limit_pct=5.0)
    by = {n: c for nets, c in groups for n in nets}
    assert by["V1"] == by["V1B"] != by["V2"] != by["V3"]
    assert "over 5 %" in legend[-1][1]


def test_verdict_groups_and_worst_status():
    assert bc.worst_status(None, "PASS") == "PASS"
    assert bc.worst_status("WARN", "PASS") == "WARN" and bc.worst_status("WARN", "FAIL") == "FAIL"
    groups, legend, _ = bc.verdict_groups({"A": "PASS", "B": "FAIL", "C": "FAIL"})
    assert [len(n) for n, _c in groups] == [1, 2]
    assert [label for _c, label in legend] == ["pass (1)", "warning (0)", "fail (2)"]


# --- the window -----------------------------------------------------------------------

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


@pytest.fixture
def window(tmp_path, qapp):
    from fysa.viewer.window import FysaWindow
    for f in SANDBOX.parent.iterdir():
        if f.is_file() and f.suffix != ".fysa":
            shutil.copy(f, tmp_path / f.name)
    w = FysaWindow()
    w.show()
    w.open_design(tmp_path / SANDBOX.name)
    assert w.wait_loaded(300000)
    assert w.board is not None, w.canvas.message
    yield w
    w.close()


def pump(qapp, n: int = 20) -> None:
    import time
    for _ in range(n):
        qapp.processEvents()
        time.sleep(0.01)


def test_checklist_tab_lists_and_follows_the_setup(window, qapp, tmp_path):
    tab = window.checklist
    ids = [g.id for g in tab.gaps]
    assert "no-aggressors" in ids and "no-targets" in ids
    n = tab.open_count()
    assert n >= 3 and window.tabs.tabText(window._tab_checklist) == f"Checklist ({n})"
    assert tab.table.rowCount() == len(tab.gaps)
    assert any(t.startswith("not ready") for t in tab.kpi.texts())
    assert "No aggressors chosen" in tab.detail.text() or tab.detail.text()
    # Tagging an aggressor closes that item (the list rebuilds itself).
    window.select("P1V_TRACE")
    window.tag_selected(TAG_AGGRESSOR)
    window._checklist_timer.stop()
    tab.refresh()
    assert "no-aggressors" not in [g.id for g in tab.gaps]
    # Its driver is now on the default model: a new, lesser item.
    assert "aggressor-drivers" in [g.id for g in tab.gaps]
    before = tab.open_count()
    # Dismissing is saved in the project and stops the item counting.
    tab.set_dismissed("no-victims", True)
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").dismissed_gaps == ["no-victims"]
    assert tab.open_count() == before - 1
    assert "no-victims" not in [tab.table.item(r, 0).data(0x0101)
                                for r in range(tab.table.rowCount())]
    tab.show_dismissed.setChecked(True)
    assert tab.table.rowCount() == len(tab.gaps)
    tab.set_dismissed("no-victims", False)
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").dismissed_gaps == []


def test_checklist_opens_the_tab_that_fixes_an_item(window):
    window.checklist.goTo.emit("Stackup")
    assert window.tabs.currentIndex() == window._tab_stackup
    window.checklist.goTo.emit("Impedance")
    assert window.tabs.currentWidget() is window.imp_tab


def test_impedance_tab_judges_rows_and_counts_them(window, tmp_path):
    from fysa.viewer.impedance_tab import COL_ACCURACY, COL_DEV, COL_STATUS, COL_TARGET
    tab = window.imp_tab
    tab.compute()
    assert tab.wait(300)
    assert tab.kpi.texts()[:2] == ["4 routed nets", "0 nets with a target"]
    assert all(tab.table.item(r, COL_TARGET).text() == "-" for r in range(tab.table.rowCount()))
    assert "field solver" in tab.table.item(0, COL_ACCURACY).text()
    row = next(r for r in tab.rows if r.net == "P1V_ARC")
    tab.target_edit.setText(f"{row.z0:.1f}")        # a fallback target: no new solve
    assert ProjectFile.load(tmp_path / "Sandbox.fysa").targets["fallback_ohm"] == \
        pytest.approx(row.z0, abs=0.06)
    assert tab.kpi.texts()[1] == "4 nets with a target"
    assert "1 nets on target" in tab.kpi.texts() and "3 nets off target" in tab.kpi.texts()
    status = {tab.table.item(r, 0).text(): tab.table.item(r, COL_STATUS).text()
              for r in range(tab.table.rowCount())}
    assert status["P1V_ARC"].endswith("pass") and status["P1V_TRACE"].endswith("fail")
    dev = {tab.table.item(r, 0).text(): tab.table.item(r, COL_DEV).data(0x0100)
           for r in range(tab.table.rowCount())}
    assert abs(dev["P1V_ARC"]) < 0.5 and dev["P1V_TRACE"] < -10
    nets = tab.net_status()
    assert nets["P1V_ARC"].status == "PASS" and nets["P1V_TRACE"].status == "FAIL"
    tab.target_edit.setText("")
    assert "fallback_ohm" not in ProjectFile.load(tmp_path / "Sandbox.fysa").targets
    assert tab.kpi.texts()[1] == "0 nets with a target"


def test_path_plot_and_cursor_mark_the_board(window, qapp):
    tab = window.imp_tab
    tab.compute()
    assert tab.wait(300)
    row = next(r for r in range(tab.table.rowCount())
               if tab.table.item(r, 0).text() == "P1V_TRACE")
    tab.table.selectRow(row)
    assert tab.wait_path(120)
    pump(qapp)
    p = tab.profile
    assert p is not None and p.nets == ("P1V_TRACE",) and p.sections
    assert p.length_mm == pytest.approx(30.0, abs=0.5)
    assert "TDR" in tab.path_note.text() and window.selected == "P1V_TRACE"
    tab.probe_at(p.length_mm / 2)
    x0, y0, x1, y1 = window.copper.shapes[(1, "P1V_TRACE")].bounds
    px, py = window.canvas.probe_point
    assert x0 <= px <= x1 and y0 <= py <= y1
    tab._on_plot_leave()
    assert window.canvas.probe_point is None
    tab.path_plot.jump(0, 0, True)
    point = p.point_at(tab.path_plot.current.x)
    assert window.canvas.probe_point == pytest.approx(point[:2])
    tab.path_plot._leave(None)
    assert window.canvas.probe_point is not None
    tab.path_plot.pin.click()
    assert window.canvas.probe_point is None


def test_board_colour_modes(window):
    assert window.colour_mode() == bc.MODE_TAGS and window.canvas.legend == []
    window.set_colour_mode(bc.MODE_IMPEDANCE)
    # Nothing computed yet: no colours, and the legend says what to run.
    assert "Compute impedances" in window.canvas.legend[0][1]
    window.imp_tab.target_edit.setText("50")
    window.imp_tab.compute()
    assert window.imp_tab.wait(300)
    assert window.canvas.legend_title == "Impedance against target"
    low = bc.IMPEDANCE_BUCKETS[0][1]
    painted = dict(window.canvas.result_tris)[low][1]     # all far below 50 ohm
    for net in ("P1V_TRACE", "P1V_ARC"):
        x0, y0, x1, y1 = window.copper.shapes[(1, net)].bounds
        assert ((painted >= (x0, y0)) & (painted <= (x1, y1))).all(axis=1).any()
    assert window.canvas.dim_others
    # The rest is one grey: a red layer would read as a failure.
    assert window.canvas.base_colour == bc.NO_RESULT[0]
    assert window.canvas.legend[-1] == bc.PAD_OR_NO_RESULT
    # Selection outlines leave the result colours intact.
    colours = window.canvas.highlights.copy()
    window.select("P1V_TRACE")
    assert window.canvas.highlights == colours
    assert window.canvas.selected_nets == {"P1V_TRACE"}
    window.set_colour_mode(bc.MODE_VERDICT)
    assert window.canvas.result_tris == []
    fails = {n for nets, c in window.canvas.highlights
             if c == bc.STATUS_COLOUR["FAIL"] for n in nets}
    assert {"P1V_TRACE", "P1V_ARC"} <= fails
    assert window.net_verdicts()["P1V_ARC"] == "FAIL"
    window.set_colour_mode(bc.MODE_CROSSTALK)
    assert "Run coupling scan" in window.canvas.legend[0][1]
    window.set_colour_mode(bc.MODE_TAGS)
    assert window.canvas.legend == [] and window.canvas.legend_title == ""
    assert window.canvas.base_colour is None


def test_copper_mode_is_the_plain_board(window):
    canvas = window.canvas
    assert bc.MODES[-1] == (bc.MODE_COPPER, "Copper")
    for name, tag in (("P1V_TRACE", TAG_AGGRESSOR), ("P1V_ARC", TAG_VICTIM)):
        window.select(name)
        window.tag_selected(tag)
    canvas.overlay_lines = np.array([[0, 0], [5, 0]], np.float32)
    window.show_violations([(1.0, 1.0)])
    pin = window.board.extract.pads[0]
    part = window.board.extract.pcb_components[pin.component_index].designator
    window.project.set_pin_role(part, pin.designator, "driver")

    def shown():
        return {r.key for r in canvas.key_rows()}, [len(v) > 0 for v in canvas._overlay_tris()]

    window._refresh_canvas()
    markers = canvas.markers
    assert [m.role for m in markers] == ["driver"]
    tagged = {bk.AGGRESSOR, bk.VICTIM, bk.COUPLED, bk.RETURN_PATH}
    assert tagged <= shown()[0] and shown()[1] == [True, True]
    assert canvas.highlights and canvas.dim_others

    window.set_colour_mode(bc.MODE_COPPER)
    # Each layer in its own colour at full strength, with no legend.
    assert canvas.highlights == [] and not canvas.dim_others and canvas.base_colour is None
    assert canvas.legend == [] and canvas.legend_title == ""
    # Only the transparency buttons fade a layer, planes and inactive ones too.
    assert canvas.faint_layers and canvas.active_layer is not None
    assert {canvas.layer_alpha(lid) for lid in canvas.layer_order} == {1.0}
    lid = canvas.layer_order[0]
    window.layers_panel.transp[lid].setStep(4)
    assert canvas.layer_alpha(lid) == 0.5
    assert {canvas.layer_alpha(x) for x in canvas.layer_order if x != lid} == {1.0}
    window.layers_panel.transp[lid].setStep(0)
    assert not tagged & shown()[0] and shown()[1] == [False, False]
    # What is not a result stays: the pins' roles and the selection.
    assert canvas.markers == markers and canvas.selected_nets == {"P1V_ARC"}
    # A coupled pair picked meanwhile does not paint its nets either.
    window.coupling_pair = ("P1V_TRACE", "P1V_ARC")
    window._refresh_canvas()
    assert canvas.highlights == [] and canvas.tag_rows == []

    window.set_colour_mode(bc.MODE_TAGS)
    assert tagged <= shown()[0] and shown()[1] == [True, True] and canvas.highlights
    assert max(canvas.layer_alpha(lid) for lid in canvas.layer_order) < 1.0


def test_crosstalk_mode_and_coupling_tiles(window):
    for name, tag in (("P1V_TRACE", TAG_AGGRESSOR), ("P1V_ARC", TAG_VICTIM)):
        window.select(name)
        window.tag_selected(tag)
    window.coupling_tab.run()
    assert window.coupling_tab.wait(600)
    tiles = window.coupling_tab.kpi.texts()
    assert tiles[0].endswith("coupled pairs")
    window.set_colour_mode(bc.MODE_CROSSTALK)
    assert window.canvas.legend_title.startswith("Worst crosstalk")
    if window.coupling_tab.victim_scores():
        assert len(window.canvas.legend) == 5
    else:                               # these two test traces do not run together
        assert window.canvas.legend == [(bc.GREY, "The scan found no coupled pairs")]


def test_channel_tab_shows_a_verdict_and_selects_the_net(window):
    from fysa.viewer.pairs_tab import CHANNEL_COLUMNS
    tab = window.channel_tab
    tab.singles.setText("P1V_TRACE")
    tab.run()
    assert tab.wait(600), tab.status.text()
    t = tab.chans.table
    assert t.rowCount() == 1 and t.columnCount() == len(CHANNEL_COLUMNS)
    verdict = t.item(0, CHANNEL_COLUMNS.index("Verdict")).text()
    assert verdict.split()[-1] in ("pass", "warning", "fail")
    assert t.item(0, CHANNEL_COLUMNS.index("Mode conv. (dB)")).text() == "-"    # single-ended
    assert tab.kpi.texts()[0] == "1 channels"
    assert "P1V_TRACE" in tab.detail.text() and "no interface profile" in tab.detail.text()
    assert window.selected == "P1V_TRACE"                  # picked row -> board
    assert tab.statuses() == {"P1V_TRACE": tab.result.channels[0].verdict}


def test_kpi_strip_and_status_cells(qapp):
    from fysa.viewer.kpi import KpiStrip, status_colour, status_item
    k = KpiStrip()
    assert not k.isVisibleTo(k) or not k.tiles
    k.set_tiles([("3", "pass", "pass"), ("1", "fail", "fail")])
    assert k.texts() == ["3 pass", "1 fail"]
    k.clear()
    assert k.tiles == []
    f, p = status_item("FAIL"), status_item("PASS")
    assert f.text().endswith("fail") and f.foreground().color().name() == status_colour("FAIL")
    assert f.data(0x0100) < p.data(0x0100)                # fails sort first


def test_class_targets_dialog_writes_the_project(qapp, monkeypatch):
    from fysa.importers.netclasses import DesignClasses, DiffPair
    from fysa.viewer.impedance_tab import ClassTargetsDialog

    from .test_sim_channel import pair_board
    board = pair_board().board()
    dc = DesignClasses({"LVDS_LINK": ("LNK_P", "LNK_N"), "MISC": ()},
                       (DiffPair("LNK", "LNK_P", "LNK_N"),))
    monkeypatch.setattr("fysa.importers.netclasses.design_classes", lambda _b: dc)
    proj = ProjectFile()
    dlg = ClassTargetsDialog(board, proj)
    assert [r[0] for r in dlg.rows] == ["LVDS_LINK", "MISC"]
    cls, z, d, tol, combo = dlg.rows[0]
    assert "interface keyword" in z.placeholderText() and d.isChecked()
    z.setText("95")
    tol.setText("8")
    combo.setCurrentIndex(combo.findData("lvds"))
    dlg.apply()
    assert proj.targets["classes"] == {
        "LVDS_LINK": {"z_ohm": 95.0, "tol_pct": 8.0, "profile": "lvds", "diff": True}}


def test_launcher_offers_the_examples(qapp, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    from fysa.viewer import example_open
    from fysa.viewer.launcher import LauncherWindow
    lw = LauncherWindow()
    lw.show()
    asked = []
    monkeypatch.setattr(example_open, "choose_example",
                        lambda w, whatif=False: asked.append((w, whatif)))
    for name in ("moreBoard", "moreSILab"):
        btn = next(b for b in lw.tabs.widget(0).findChildren(QPushButton)
                   if b.objectName() == name)
        assert "example" in btn.text().lower()
        btn.click()
    assert asked == [(lw, False), (lw, True)]
    lw.close()


def test_every_example_is_there_and_tagged():
    from fysa.examples import _EXAMPLES, TAGS, example_designs
    examples = example_designs()
    assert len(examples) == len(_EXAMPLES)
    assert len({e.label for e in examples}) == len(examples)
    for e in examples:
        assert e.tags and set(e.tags) <= set(TAGS)
    # Every board and SI Lab design in a validation folder is offered.
    root = SANDBOX.parents[1]
    offered = {e.path for e in examples}
    for pattern in ("Validation_*/*.kicad_pcb", "Validation_*/WhatIf/*.whatif"):
        found = set(root.glob(pattern))
        assert found and found <= offered


@pytest.mark.parametrize("whatif", [False, True])
def test_examples_dialog_opens_the_chosen_one(qapp, monkeypatch, whatif):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QLabel, QWidget

    from fysa.examples import TAGS, example_designs
    from fysa.viewer import example_open
    dlg = example_open.ExamplesDialog(whatif=whatif)
    examples = {str(e.path): e for e in example_designs()}
    pages = [dlg.tabs.widget(i) for i in range(dlg.tabs.count())]
    assert len(pages) == 2
    # Boards on the first tab and SI Lab designs on the second, whichever opens.
    for i, page in enumerate(pages):
        rows = [page.item(k) for k in range(page.count())]
        paths = [r.data(Qt.ItemDataRole.UserRole) for r in rows]
        assert paths == [p for p, e in examples.items() if e.is_whatif == bool(i)]
        assert dlg.tabs.tabText(i) == f"{('Boards', 'SI Lab designs')[i]} ({len(rows)})"
        for row, path in zip(rows, paths, strict=True):
            shown = {x.text() for x in page.itemWidget(row).findChildren(QLabel)}
            assert {TAGS[tag][0] for tag in examples[path].tags} <= shown
    # Open takes the choice on the tab that shows; each tab keeps its own.
    pages[whatif].setCurrentRow(1)
    dlg.tabs.setCurrentIndex(not whatif)
    other = dlg.chosen()
    assert other is not None and (other.suffix == ".whatif") != whatif
    dlg.tabs.setCurrentIndex(whatif)
    assert str(dlg.chosen()) == pages[whatif].item(1).data(Qt.ItemDataRole.UserRole)
    # So does a double-click.
    pages[whatif].itemDoubleClicked.emit(pages[whatif].item(1))
    assert dlg.result() == QDialog.DialogCode.Accepted
    pages[whatif].setCurrentRow(0)
    # The first example is ready to open, of the kind asked for.
    first = dlg.chosen()
    assert first is not None and (first.suffix == ".whatif") == whatif
    assert dlg.open_button.isEnabled()

    class Window(QWidget):
        opened: list = []

        def open_design(self, path):
            self.opened.append(path)
    w = Window()
    monkeypatch.setattr(example_open.ExamplesDialog, "exec",
                        lambda self: QDialog.DialogCode.Accepted)
    example_open.choose_example(w, whatif=whatif)
    assert w.opened == [first]
    monkeypatch.setattr(example_open.ExamplesDialog, "exec",
                        lambda self: QDialog.DialogCode.Rejected)
    example_open.choose_example(w)
    assert w.opened == [first]


@pytest.mark.parametrize("laid_out_first", [False, True])
def test_examples_dialog_rows_fit_beside_the_scroll_bar(qapp, laid_out_first):
    from PySide6.QtCore import Qt

    from fysa.viewer.example_open import ExamplesDialog
    dlg = ExamplesDialog()
    page = dlg.tabs.currentWidget()
    dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    if laid_out_first:
        # Laid out at the list's default size, wider than the dialog gives it.
        page.visualItemRect(page.item(1))
    dlg.show()
    try:
        # As it opens, then wider, narrower, and tall enough for no scroll bar.
        for size in (None, (800, 560), (600, 560), (640, 1400), (640, 400)):
            if size is not None:
                dlg.resize(*size)
            qapp.processEvents()
            shown = page.viewport().width()
            widths = {page.itemWidget(page.item(i)).width()
                      for i in range(page.count())}
            assert widths == {shown}, size
    finally:
        dlg.close()


# --- command line: JSON and exit codes ---------------------------------------------------

@pytest.fixture
def design(tmp_path):
    for f in SANDBOX.parent.iterdir():
        if f.is_file() and f.suffix != ".fysa":
            shutil.copy(f, tmp_path / f.name)
    return tmp_path / SANDBOX.name


def test_gaps_command(design, capsys):
    assert main(["gaps", str(design)]) == 0
    out = capsys.readouterr().out
    assert "No aggressors chosen" in out and "not ready" in out and "Fix on the" in out
    assert main(["gaps", str(design), "--fail-exit"]) == 1
    capsys.readouterr()
    assert main(["gaps", str(design), "--json", "--for", "impedance"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "gaps" and doc["verdict"] == "WARN"
    assert all("impedance" in g["affects"] for g in doc["gaps"])
    assert doc["ready"]["impedance"]["ready"] is False


def test_impedance_json_and_exit_code(design, capsys):
    assert main(["impedance", str(design), "--json", "--fail-exit"]) == 0   # nothing judged
    doc = json.loads(capsys.readouterr().out)
    assert doc["verdict"] == "UNCHECKED" and doc["summary"]["with_target"] == 0
    row = doc["rows"][0]
    assert row["accuracy_level"] == "field solver" and row["status"] == "UNCHECKED"
    # A fallback target in the project: rows are judged and the exit code says so.
    proj = ProjectFile(targets={"fallback_ohm": 50.0})
    proj.save(design.with_suffix(".fysa"))
    assert main(["impedance", str(design), "--json", "--fail-exit"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["verdict"] == "FAIL" and doc["summary"]["failing"] == 4
    assert all(r["target_ohm"] == 50.0 and r["deviation_pct"] < 0 for r in doc["rows"])
    assert main(["impedance", str(design)]) == 0          # without --fail-exit: 0
    assert "4 nets with a target, 4 outside it" in capsys.readouterr().out


def test_channel_and_si_json(design, capsys):
    assert main(["channel", str(design), "--net", "P1V_TRACE", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    ch = doc["channels"][0]
    assert doc["command"] == "channel" and ch["channel"] == "P1V_TRACE"
    assert ch["status"] in ("PASS", "WARN", "FAIL") and ch["checks"]
    assert ch["mode_conversion_db_nyquist"] is None and "assumptions" in doc
    assert doc["summary"]["channels"] == 1
    assert main(["si", str(design), "--net", "P1V_TRACE", "--json", "--fail-exit"]) in (0, 1)
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "si" and [n["net"] for n in doc["nets"]] == ["P1V_TRACE"]
    assert set(doc["summary"]) >= {"nets", "nets_flagged", "via_stubs"}


def test_coupling_and_noise_json(design, capsys):
    proj = ProjectFile()
    proj.set_net_tag("P1V_TRACE", TAG_AGGRESSOR)
    proj.set_net_tag("P1V_ARC", TAG_VICTIM)
    proj.save(design.with_suffix(".fysa"))
    code = main(["coupling", str(design), "--json", "--fail-exit"])
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "coupling" and "pairs" in doc and "return_path_issues" in doc
    assert code == (1 if doc["verdict"] != "PASS" else 0)
    assert main(["noise", str(design), "--json", "--no-supply"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "noise" and doc["verdict"] in ("PASS", "WARN")
    assert doc["summary"]["victims"] == len(doc["victims"])
    assert not any(isinstance(v, float) and math.isnan(v)
                   for r in doc["victims"] for v in r.values())


def test_text_output_still_lists_verdicts(design, capsys):
    assert main(["channel", str(design), "--net", "P1V_TRACE"]) == 0
    out = capsys.readouterr().out
    assert "Verdict" in out and "Scd21" in out


def test_path_command(design, capsys):
    assert main(["path", str(design), "--net", "P1V_TRACE"]) == 0
    out = capsys.readouterr().out
    assert "P1V_TRACE" in out and "TDR (35 ps edge" in out and "trace" in out
    assert main(["path", str(design), "--net", "P1V_TRACE", "--json", "--rise", "50"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["rise_s"] == pytest.approx(50e-12) and doc["length_mm"] == pytest.approx(30, abs=0.5)
    assert len(doc["tdr"]["time_s"]) == len(doc["tdr"]["impedance_ohm"]) > 10
    with pytest.raises(SystemExit):
        main(["path", str(design), "--net", "NOT_A_NET"])


def test_report_uses_class_and_fallback_targets(design):
    from fysa.board import load_board
    from fysa.report import ReportSettings, build_report
    board = load_board(design, use_cache=False)
    r = build_report(board, ProjectFile(targets={"fallback_ohm": 50.0}), ReportSettings())
    assert r.judged == len(r.impedance) and r.verdict()[0] == "FAIL"
    assert all(c.target == "50 Ω ± 10 %" and c.dev_pct is not None for c in r.impedance)
    assert "Impedance tab" in r.target_note
    assert any("checklist item" in f.title for f in r.findings) and r.gaps
    plain = build_report(board, ProjectFile(), ReportSettings())
    assert plain.verdict()[0] == "UNCHECKED" and plain.judged == 0


def test_picking_a_net_fills_in_the_calculator(qapp, tmp_path):
    from pathlib import Path

    from fysa.board import load_board
    from fysa.project_file import load_beside
    from fysa.viewer.impedance_tab import ImpedanceTab
    demo = Path(__file__).resolve().parents[1] / "ExampleDesigns" / "Demo_Board" \
        / "Demo_Board.kicad_pcb"
    board = load_board(demo, use_cache=False)
    tab = ImpedanceTab(lambda _m: None, lambda: "demo", lambda: str(tmp_path))
    tab.set_board(board, load_beside(demo))
    tab.compute()
    assert tab.wait(300)

    def pick(net: str, layer: str) -> None:
        t = tab.table
        t.selectRow(next(r for r in range(t.rowCount())
                         if (t.item(r, 0).text(), t.item(r, 1).text()) == (net, layer)))

    def inputs() -> tuple[str, str, str]:
        return tab.calc_layer.currentText(), tab.calc_width.text(), tab.calc_gap.text()

    pick("LINK_N", "F.Cu")
    assert inputs() == ("F.Cu", "0.15", "0.17") and tab.calc_mode.isEnabled()
    assert "LINK_P / LINK_N" in tab.calc_from.text()
    tab.calculate()
    assert "Zdiff" in tab.calc_out.text()
    pick("SPI_CS", "B.Cu")                       # the old net's result goes too
    assert inputs() == ("B.Cu", "0.2", "") and not tab.calc_mode.isEnabled()
    assert tab.calc_out.text() == "" and tab.calc_from.text() == "From SPI_CS."
    tab.set_board(board)                         # a stackup edit keeps the inputs
    assert inputs() == ("B.Cu", "0.2", "")
    tab.calc_width.textEdited.emit("0.3")        # typed over: no longer the net's
    assert tab.calc_from.text() == ""
    tab.set_board(load_board(demo, use_cache=False))
    assert inputs() == ("F.Cu", "0.1", "")
    tab.open_path("LINK_P")                      # a link from elsewhere
    assert tab.wait(300)
    assert inputs() == ("F.Cu", "0.15", "0.17")
    assert tab.wait_field() and tab.wait_path()
    tab.close()
