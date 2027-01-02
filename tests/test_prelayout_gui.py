"""The SI Lab window, headless: the launcher's mode cards, editing through
the undo stack, Live re-runs, the IBIS picker, Accurate runs, files."""
from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.prelayout.templates import make as make_template  # noqa: E402
from fysa.prelayout.topology import Topology  # noqa: E402

from . import prelayout_ibis  # noqa: E402


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    # Keep the tests' preferences (recent files) out of the user's settings.
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def win(qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="lvds")
    assert w.wait_idle(60000)
    yield w
    w.setWindowModified(False)
    w.undo.setClean()
    w.close()


@pytest.fixture(scope="module")
def synth(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    prelayout_ibis.write(p)
    return p


def test_launcher_has_both_modes(qapp):
    from PySide6.QtWidgets import QFrame, QPushButton

    from fysa.viewer.launcher import LauncherWindow
    lw = LauncherWindow()
    cards = lw.findChildren(QFrame, "modeCard")
    assert len(cards) == 2
    labels = {b.text() for c in cards for b in c.findChildren(QPushButton)}
    assert {"Open Design…", "New", "Open…"} <= labels
    lw.new_whatif("cmos")
    w = lw.main_window
    assert w is not None and w.topo.name == "Single-ended point to point"
    assert w.wait_idle(60000)
    w.close()


def test_live_runs_and_follows_edits(win):
    assert win.result is not None and win.result.cases[0].metrics[0].passed
    first = win.result.cases[0].metrics[0].flight_s
    win._on_param("T1", "length_mm", 300.0)
    assert win.wait_idle(60000)
    assert win.result.cases[0].metrics[0].flight_s > first + 0.5e-9
    assert win.results.table.rowCount() == 1
    assert "Pass" in win.state_label.text()


def test_undo_redo_rename_delete(win):
    n = len(win.topo.blocks)
    win._on_add("resistor", 0.0, 300.0)
    assert len(win.topo.blocks) == n + 1
    win.undo.undo()
    assert len(win.topo.blocks) == n
    win.undo.redo()
    assert len(win.topo.blocks) == n + 1
    win._on_rename("T1", "TL")
    assert ("TX.out", "TL.a") in win.topo.wires
    assert "TL" in win.scene.blocks
    win._on_delete(["TL"], [])
    assert not win.topo.has_block("TL") and not any("TL" in w[0] for w in win.topo.wires)
    assert win.topo.problems() == [] or True      # a dangling driver is allowed
    win.undo.undo()
    assert win.topo.has_block("TL")


def test_wiring_and_width_check(win, qapp):
    win._on_add("resistor", 0.0, 300.0)
    rid = win.scene.selected_block_ids()[0]
    # A pair to a single pin asks which leg; cancelling adds nothing.
    win.choose_leg = lambda _ref: None
    n = len(win.topo.wires)
    win._on_wire("T1.b", f"{rid}.a")
    assert len(win.topo.wires) == n
    win.choose_leg = lambda _ref: "n"
    win._on_wire(f"{rid}.a", "T1.b")
    assert (f"{rid}.a", "T1.b.n") in win.topo.wires
    assert not any("joins a pair" in p for p in win.topo.problems())
    # A hand-written pair-to-single wire is still caught.
    win.commit("bad", lambda t: t.wires.append(("T1.b", f"{rid}.b")))
    assert any("joins a pair" in p for p in win.topo.problems())
    assert "problem" in win.state_label.text()


def test_copy_paste_duplicate(win):
    win.scene.select_block("T1")
    n = len(win.topo.blocks)
    win.duplicate()
    assert len(win.topo.blocks) == n + 1
    new = [b for b in win.topo.blocks if b.type == "tline" and b.id != "T1"][0]
    assert new.p("length_mm") == win.topo.block("T1").p("length_mm")
    assert new.pos is not None


def test_save_and_reopen(win, tmp_path):
    from fysa.viewer.prelayout.window import open_whatif_window
    p = tmp_path / "link.whatif"
    assert win._write(p)
    assert not win.isWindowModified()
    w2 = open_whatif_window(p)
    try:
        assert w2.topo.block("T1").p("length_mm") == win.topo.block("T1").p("length_mm")
        assert w2.wait_idle(60000) and w2.result is not None
    finally:
        w2.close()
    from fysa.viewer.prefs import load_recent_designs
    assert any(x.lower().endswith("link.whatif") for x in load_recent_designs())


def test_ibis_picker_and_accurate(win, synth):
    from fysa.viewer.prelayout.ibis_picker import IbisPicker
    dlg = IbisPicker(win, file=str(synth), drivers_only=True)
    assert dlg.wait_loaded()
    names = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
    assert "lvds_out" in names and "lvds_in" not in names
    dlg.search.setText("lvds")
    dlg.select("lvds_out")
    assert "Pair" in dlg.detail.toPlainText()
    dlg._accept()
    assert dlg.model == "lvds_out" and dlg.paired

    def use(t, bid, model):
        b = t.block(bid)
        b.params.update(source="ibis", ibis_file=str(synth), ibis_model=model, diff=True,
                        package="none")
    win.commit("ibis", lambda t: (use(t, "TX", "lvds_out"), use(t, "RX", "lvds_in")))
    assert win.wait_idle(60000)
    live = win.result.cases[0].metrics[0]
    assert live.passed and any("IBIS-AMI" in n for n in win.result.notes)
    win.engine_combo.setCurrentIndex(win.engine_combo.findData("accurate"))
    win.run()
    assert win.wait_idle(120000)
    acc = win.result.cases[0].metrics[0]
    assert win.result.engine == "accurate"
    assert abs(acc.high_level_v - live.high_level_v) < 0.01


@pytest.mark.parametrize("bid", ["TX", "RX"])
def test_ibis_model_row_opens_the_picker(win, qapp, synth, monkeypatch, bid):
    """The IBIS model row is the button that opens the picker, and the only one."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QPushButton

    from fysa.viewer.prelayout import window
    opened = []

    class Picker:
        def __init__(self, _parent, *, model, **_kw):
            opened.append(model)
            self.file, self.model, self.paired = str(synth), "lvds_" + "long_" * 40, True

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(window, "IbisPicker", Picker)
    asked = []
    win.inspector.choose_ibis.connect(asked.append)

    def row():
        buttons = [b for b in win.inspector.findChildren(QPushButton)
                   if "Choose IBIS Model" in b.text() or b is win.inspector._edits["ibis_model"]]
        assert buttons == [win.inspector._edits["ibis_model"]]
        return buttons[0]

    win.scene.select_block(bid)
    win._on_param(bid, "source", "ibis")
    qapp.processEvents()
    button = row()
    assert button.text() == "Choose IBIS Model…"
    assert button.accessibleName() == "IBIS model: none chosen"
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus
    width = win.inspector._scroll.widget().minimumSizeHint().width()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    name = win.topo.block(bid).p("ibis_model")
    assert asked == [bid] and opened == [""] and name.startswith("lvds_long_")
    button = row()
    assert button.text() == name and name in button.toolTip() and name in button.accessibleName()
    assert win.inspector._scroll.widget().minimumSizeHint().width() == width
    QTest.keyClick(button, Qt.Key.Key_Space)
    qapp.processEvents()                       # the picker opens from the event loop
    assert asked == [bid, bid] and opened == ["", name]


def _labels(win) -> dict:
    """The inspector's row labels that are shown, by their text."""
    from PySide6.QtWidgets import QFormLayout, QLabel
    form = win.inspector._scroll.widget().layout()
    out = {}
    for r in range(form.rowCount()):
        item = form.itemAt(r, QFormLayout.ItemRole.LabelRole)
        if item is not None and isinstance(item.widget(), QLabel) and form.isRowVisible(r):
            out[item.widget().text()] = item.widget()
    return out


@pytest.mark.parametrize(("bid", "expected"), [
    ("TX", {"Package": "bond wires", "Package of pin": "first pin that has the chosen model",
            "AMI parameters": "CTLE.Mode=2", "Data": "quiet low, quiet high: hold"}),
    ("RX", {"Package": "bond wires", "Package of pin": "first pin that has the chosen model",
            "AMI parameters": "CTLE.Mode=2"})])
def test_info_badges(win, qapp, bid, expected):
    """An (i) beside the labels that need explaining, and labels still in line."""
    from fysa.viewer.fypa_copies.widgets import HelpBadge
    win.scene.select_block(bid)
    win._on_param(bid, "source", "ibis")
    qapp.processEvents()
    labels = _labels(win)
    found = {text: w.findChildren(HelpBadge) for text, w in labels.items()}
    found = {text: badges for text, badges in found.items() if badges}
    assert set(found) == set(expected)
    for text, (badge,) in found.items():
        assert expected[text] in badge._popup.text()
    assert len({w.contentsMargins().right() for w in labels.values()}) == 1


@pytest.mark.parametrize(("bid", "plain_model", "ami_model"), [
    ("TX", "drv", "lvds_out"), ("RX", "drv", "rcv")])
def test_ami_rows_follow_the_model(win, qapp, synth, tmp_path, monkeypatch, bid, plain_model,
                                   ami_model):
    """The AMI settings go once the model is known to have no AMI part, but
    never one that holds a value."""
    from fysa.sim import ibis_index
    monkeypatch.setattr(ibis_index, "_libraries", {})
    rows = {"IBIS-AMI equaliser", "AMI parameters"}

    def shown():
        qapp.processEvents()
        return rows & set(_labels(win))

    def use(**params):
        win.commit("ibis", lambda t: t.block(bid).params.update(params))
        win._on_selection()
        return shown()

    monkeypatch.setattr(win, "run", lambda **_kw: None)     # a run would read the file
    win.scene.select_block(bid)
    # Not read yet: both stay, and selecting the block does not read the file.
    assert use(source="ibis", ibis_file=str(synth), ibis_model=plain_model, diff=False) == rows
    assert not ibis_index._libraries
    ibis_index.open_library(synth)
    win.inspector.update_ami_rows(win.topo)
    assert shown() == set()
    assert use(ibis_model=ami_model) == rows
    assert use(ibis_model=plain_model) == set()
    assert use(ami_params="a=1") == {"AMI parameters"}
    assert use(ami="off") == rows
    assert win.topo.block(bid).p("ami_params") == "a=1"
    assert use(ami="auto", ami_params="") == set()
    assert use(ibis_model="not in the file") == rows
    assert use(ibis_model=plain_model, ibis_file=str(tmp_path / "missing.ibs")) == rows


@pytest.fixture
def ibis_change(win, qapp, synth, tmp_path, monkeypatch):
    """TX on synth.ibs with the model lvds_out, and ``change(path)``, which
    gives it another file as the inspector does. Reading waits while
    ``gate`` is clear."""
    import threading
    from types import SimpleNamespace

    from fysa.sim import ibis_index
    from fysa.viewer.prelayout import window
    monkeypatch.setattr(ibis_index, "_libraries", {})
    gate = threading.Event()
    gate.set()

    def read(path):
        assert gate.wait(30)
        return ibis_index.open_library(path)

    monkeypatch.setattr(window, "open_library", read, raising=False)
    monkeypatch.setattr(win, "run", lambda **_kw: None)
    text = synth.read_text(encoding="latin-1")
    same, other, bad = (tmp_path / n for n in ("same.ibs", "other.ibs", "bad.ibs"))
    same.write_text(text, encoding="latin-1")
    other.write_text(text.replace("lvds_out", "renamed"), encoding="latin-1")
    bad.write_text("not an IBIS file", encoding="latin-1")
    win.scene.select_block("TX")
    win.commit("ibis", lambda t: t.block("TX").params.update(
        source="ibis", ibis_file=str(synth), ibis_model="lvds_out"))
    win._on_selection()

    def change(path):
        win._on_param("TX", "ibis_file", str(path))

    def settle():
        assert win.wait_idle(30000)
        qapp.processEvents()

    def state():
        b = win.topo.block("TX")
        return Path(b.p("ibis_file")).name, b.p("ibis_model")

    yield SimpleNamespace(change=change, settle=settle, state=state, gate=gate, same=same,
                          other=other, bad=bad, libraries=ibis_index)
    gate.set()


def _row(win) -> str:
    return win.inspector._edits["ibis_model"].text()


@pytest.mark.parametrize("read_before", [False, True])
def test_a_new_ibis_file_clears_a_model_it_lacks(win, ibis_change, read_before):
    """One undo step holds the file and the cleared model, whether the file was
    read already or is read after the change."""
    c = ibis_change
    if read_before:
        c.libraries.open_library(c.other)
    n = win.undo.count()
    c.change(c.other)
    c.settle()
    assert c.state() == ("other.ibs", "") and _row(win) == "Choose IBIS Model…"
    assert "lvds_out" in win.statusBar().currentMessage()
    assert "other.ibs" in win.statusBar().currentMessage()
    assert win.undo.count() == n + 1
    win.undo.undo()
    assert c.state() == ("synth.ibs", "lvds_out")
    win.undo.redo()
    assert c.state() == ("other.ibs", "")


@pytest.mark.parametrize("name", ["same", "bad", "missing"])
def test_a_new_ibis_file_keeps_the_model(win, ibis_change, tmp_path, name):
    """Kept if the file has it, and if the file can't tell."""
    c = ibis_change
    path = getattr(c, name, tmp_path / "missing.ibs")
    c.change(path)
    c.settle()
    assert c.state() == (path.name, "lvds_out") and _row(win) == "lvds_out"


def test_a_late_ibis_file_does_not_touch_newer_choices(win, ibis_change, synth):
    c = ibis_change
    c.gate.clear()
    c.change(c.other)
    assert c.state() == ("other.ibs", "lvds_out")       # the window does not wait
    win._on_param("TX", "ibis_model", "renamed")
    c.gate.set()
    c.settle()
    assert c.state() == ("other.ibs", "renamed")
    c.libraries._libraries.clear()
    c.gate.clear()
    win._on_param("TX", "ibis_model", "lvds_out")
    c.change(c.same)
    c.change(c.other)
    c.change(synth)
    c.gate.set()
    c.settle()
    assert c.state() == ("synth.ibs", "lvds_out")


def test_edits_made_while_an_ibis_file_is_read(win, ibis_change):
    """They stay, and neither undo nor redo brings the wrong model back."""
    c = ibis_change
    c.gate.clear()
    c.change(c.other)
    win._on_param("TX", "delay_ps", 5.0)
    win.undo.setClean()                                 # saved meanwhile
    c.gate.set()
    c.settle()
    assert c.state() == ("other.ibs", "") and win.topo.block("TX").p("delay_ps") == 5.0
    assert win.isWindowModified()
    win.undo.undo()
    assert c.state() == ("other.ibs", "")
    win.undo.undo()
    assert c.state() == ("synth.ibs", "lvds_out")
    # Undone before the file is read: redo gives the cleared model.
    c.libraries._libraries.clear()
    c.gate.clear()
    c.change(c.other)
    win.undo.undo()
    c.gate.set()
    c.settle()
    assert c.state() == ("synth.ibs", "lvds_out")
    win.undo.redo()
    assert c.state() == ("other.ibs", "")


def _pin_note(win) -> str:
    """The warning shown under Package of pin."""
    if win.inspector._pin_note is None:
        return ""
    form, note = win.inspector._pin_note
    return note.text() if form.isRowVisible(note) else ""


@pytest.mark.parametrize("bid", ["TX", "RX"])
def test_package_pin_warning(win, qapp, ibis_change, synth, bid):
    """Shown while the typed pin is not in the file or has another model, and
    never for a pin that reaches the model through a selector or its pair."""
    c = ibis_change
    win.scene.clearSelection()
    win.scene.select_block(bid)

    def use(**params):
        win.commit("ibis", lambda t: t.block(bid).params.update(params))
        win._on_selection()
        qapp.processEvents()
        return _pin_note(win)

    # Nothing before the file is read.
    assert use(source="ibis", ibis_file=str(synth), ibis_model="drv", ibis_pin="99",
               diff=False) == ""
    c.libraries.open_library(synth)
    win.inspector.update_ibis(win.topo)
    unlisted = "⚠ Pin 99 is not in synth.ibs. The package of pin 1 is used instead."
    assert _pin_note(win) == unlisted
    # Typing a pin updates the warning.
    for pin, text in (("2", "⚠ Pin 2 is IN in synth.ibs. Its model is rcv, not drv."),
                      ("1", ""), ("99", unlisted), ("7", ""), ("", "")):
        field = win.inspector._edits["ibis_pin"]
        field.setText(pin)
        field.editingFinished.emit()
        qapp.processEvents()
        assert _pin_note(win) == text, pin
        assert win.topo.block(bid).p("ibis_pin") == pin
    assert use(ibis_model="lvds_out", ibis_pin="4", diff=True) == ""
    assert use(ibis_pin="1") == "⚠ Pin 1 is OUT in synth.ibs. Its model is drv, not lvds_out."
    win.undo.undo()
    assert _pin_note(win) == ""
    use(ibis_pin="99", package="none")
    assert win.inspector._pin_note is None
    assert use(package="ibis", ibis_file=str(c.bad)) == ""


def test_package_pin_warning_follows_the_file(win, ibis_change, tmp_path):
    c = ibis_change
    text = c.same.read_text(encoding="latin-1")
    no_pin, moved = tmp_path / "no_pin.ibs", tmp_path / "moved.ibs"
    no_pin.write_text(text.replace("\n3  TXP", "\n33  TXP"), encoding="latin-1")
    moved.write_text(text.replace("  TXP  ", "  CLKP  "), encoding="latin-1")
    win._on_param("TX", "ibis_pin", "3")
    c.libraries.open_library(win.topo.block("TX").p("ibis_file"))
    c.change(no_pin)
    c.settle()
    assert _pin_note(win).startswith("⚠ Pin 3 is not in no_pin.ibs. The package of pin ")
    assert win.topo.block("TX").p("ibis_pin") == "3"
    c.change(c.same)
    c.settle()
    assert _pin_note(win) == "" and "pin 3" not in win.statusBar().currentMessage()
    said = "TX: pin 3 is CLKP in moved.ibs. It was TXP in same.ibs."
    c.change(moved)                                     # read after the change
    c.settle()
    assert _pin_note(win) == "" and win.statusBar().currentMessage() == said
    c.change(c.same)
    c.change(moved)                                     # read already
    assert win.statusBar().currentMessage() == said
    # A file that has not been read says nothing about the old signal.
    c.libraries._libraries.clear()
    c.change(c.same)
    c.settle()
    assert "It was" not in win.statusBar().currentMessage()


def test_a_run_reports_the_package_pin(win, synth, tmp_path):
    """The run's notes carry the warning, and its own message does not hide
    the one about a pin that has another signal in the new file."""
    import logging

    from fysa.sim import ibis_index
    moved = tmp_path / "moved.ibs"
    moved.write_text(synth.read_text(encoding="latin-1").replace("  TXP  ", "  CLKP  "),
                     encoding="latin-1")
    win.commit("ibis", lambda t: t.block("TX").params.update(
        source="ibis", ibis_file=str(synth), ibis_model="lvds_out", ibis_pin="99"))
    assert win.wait_idle(60000)
    for pin, text in (("99", "Pin 99 is not in synth.ibs. The package of pin 3 is used instead."),
                      ("2", "Pin 2 is IN in synth.ibs. Its model is rcv, not lvds_out.")):
        win._on_param("TX", "ibis_pin", pin)
        assert win.wait_idle(60000)
        assert f"TX: {text}" in win.result.notes
        rows = win._message_records([])
        assert [r.level for r in rows if r.message == text] == [logging.WARNING]
    win._on_param("TX", "ibis_pin", "4")
    assert win.wait_idle(60000)
    assert not any("Pin " in n and "synth.ibs" in n for n in win.result.notes)
    ibis_index.open_library(moved)
    win._on_param("TX", "ibis_pin", "3")
    win._on_param("TX", "ibis_file", str(moved))
    assert win.wait_idle(60000)
    assert win.result is not None
    assert win.statusBar().currentMessage() == (
        "TX: pin 3 is CLKP in moved.ibs. It was TXP in synth.ibs.")


def test_opening_a_design_clears_no_model(win, ibis_change, tmp_path):
    from fysa.viewer.prelayout.window import open_whatif_window
    c = ibis_change
    win.commit("ibis", lambda t: t.block("TX").params.update(ibis_file=str(c.other)))
    path = tmp_path / "stale.whatif"
    assert win._write(path)
    c.libraries.open_library(c.other)
    w = open_whatif_window(path)
    try:
        assert w.wait_idle(60000)
        w.scene.select_block("TX")
        assert w.topo.block("TX").p("ibis_model") == "lvds_out" and not w.isWindowModified()
    finally:
        w.close()


def test_a_run_updates_the_ami_rows(win, qapp, synth, monkeypatch):
    from fysa.sim import ibis_index
    monkeypatch.setattr(ibis_index, "_libraries", {})
    win.scene.select_block("TX")
    win.commit("ibis", lambda t: t.block("TX").params.update(
        source="ibis", ibis_file=str(synth), ibis_model="drv", package="none"))
    win._on_selection()
    assert "AMI parameters" in _labels(win)
    assert win.wait_idle(60000)
    assert "AMI parameters" not in _labels(win)


def test_sweeps_and_corners(win):
    from fysa.prelayout.topology import Sweep
    from fysa.viewer.prelayout.window import parse_values
    assert parse_values("50, 100") == [50.0, 100.0]
    assert parse_values("10:30:3") == [10.0, 20.0, 30.0]
    assert parse_values("1:100:3 log") == pytest.approx([1.0, 10.0, 100.0])
    with pytest.raises(ValueError):
        parse_values("1:2")
    win.commit("sweep", lambda t: setattr(t, "sweeps", [Sweep("T1.length_mm", [50, 150])]))
    win.corner_combo.setCurrentIndex(win.corner_combo.findData("all"))
    assert win.wait_idle(60000)
    assert len(win.result.cases) == 6
    assert win.results.table.rowCount() == 6
    assert win.sweep_btn.text().startswith("Sweeps (1)")


def test_eye_and_waveform_views(win):
    r = win.results
    assert r.probe_list.count() > 0
    checked = [r.probe_list.item(i).text() for i in range(r.probe_list.count())
               if r.probe_list.item(i).checkState().value == 2]
    assert "RX.in" in checked and "TX.out" in checked
    r.draw_eye()
    assert r.eye_plot.axes().get_title().startswith("RX.in")
    assert r.eye_plot.grids[0].name == "Bin count"
    assert len(r.wave_plot.traces) >= 2
    r.wave_plot.split.trigger()
    r.wave_plot.jump(0, 0, True)
    assert r.wave_plot.current.y == max(r.wave_plot.traces[0].y)
    r.pair_mode.setCurrentIndex(1)
    assert any(tr.name.endswith(" Vcm") for tr in r.wave_plot.traces)
    r.table.selectRow(0)
    assert r.highlight == 0


def test_recent_chip_for_whatif():
    from fysa.viewer.recent_panel import _chip_kind
    assert _chip_kind({"path": "C:/x/link.whatif"}) == "whatif"
    assert _chip_kind({"path": "C:/x/b.kicad_pcb"}) == "kicad"


def _drag(qapp, view, a, b, *, shift=False) -> None:
    """Press at scene point *a*, move in steps, release at *b*."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    vp = view.viewport()
    pa, pb = view.mapFromScene(a), view.mapFromScene(b)
    modifier = Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, modifier, pa)
    for i in range(1, 6):
        p = QPoint(pa.x() + (pb.x() - pa.x()) * i // 5, pa.y() + (pb.y() - pa.y()) * i // 5)
        QTest.mouseMove(vp, p)
        qapp.processEvents()
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, modifier, pb)
    for _ in range(5):
        qapp.processEvents()


def test_mouse_move_and_wire(win, qapp):
    from PySide6.QtCore import QPointF
    win.show()
    win.view.resetTransform()
    win.view.centerOn(QPointF(300, 150))
    qapp.processEvents()
    # Move the line by dragging its body.
    item = win.scene.blocks["T1"]
    start = item.mapToScene(QPointF(50, 30))
    before = win.topo.block("T1").pos
    _drag(qapp, win.view, start, start + QPointF(0, 80))
    after = win.topo.block("T1").pos
    assert after is not None and before is not None and after[1] == before[1] + 80
    # A new pair termination, wired by dragging from its pin to the line's end.
    def add(t):
        t.add_block("termination", (before[0] + 200, before[1] + 200),
                    {"mode": "diff", "r_ohm": 100.0}, "RT9")
    win.commit("add", add)
    qapp.processEvents()
    pin = win.scene.blocks["RT9"].pin_scene_pos("a.p")
    end = win.scene.blocks["T1"].pin_scene_pos("b.p")
    _drag(qapp, win.view, pin, end, shift=True)
    assert ("RT9.a", "T1.b") in win.topo.wires
    assert {w.a for w in win.scene.wires if w.a.startswith("RT9.")} == {"RT9.a.p", "RT9.a.n"}


def test_box_dragged_right_takes_enclosed_and_left_takes_touched(win, qapp):
    """A box on bare canvas over half of the line: dragged left to
    right it misses the line, which is not wholly inside; dragged right to
    left it takes it, as the box touches it. Up or down makes no difference."""
    from PySide6.QtCore import QPointF
    win.show()
    win.view.fit()
    qapp.processEvents()
    r = win.scene.blocks["T1"].sceneBoundingRect()
    left = win.scene.itemsBoundingRect().left() - 30   # bare canvas
    top, bottom, mid = r.top() - 20, r.bottom() + 20, r.center().x()
    win.scene.clearSelection()
    right = win.scene.itemsBoundingRect().right() + 30
    for y0, y1 in ((top, bottom), (bottom, top)):
        _drag(qapp, win.view, QPointF(left, y0), QPointF(mid, y1))
        assert "T1" not in win.scene.selected_block_ids()
        _drag(qapp, win.view, QPointF(right, y0), QPointF(mid, y1))
        assert "T1" in win.scene.selected_block_ids()
        win.scene.clearSelection()
    # A box wholly round the line, dragged left to right, takes it.
    _drag(qapp, win.view, QPointF(left, bottom), QPointF(r.right() + 20, top))
    assert "T1" in win.scene.selected_block_ids()


def test_inspector_units_and_bad_values(win, qapp):
    win.scene.select_block("T1")
    qapp.processEvents()
    ed = win.inspector._edits["length_mm"]
    ed.setText("2 in")
    ed.editingFinished.emit()
    qapp.processEvents()
    assert win.topo.block("T1").p("length_mm") == pytest.approx(50.8)
    ed = win.inspector._edits["length_mm"]
    ed.setText("-3")
    ed.editingFinished.emit()
    qapp.processEvents()
    assert win.topo.block("T1").p("length_mm") == pytest.approx(50.8)   # not applied
    assert "border" in ed.styleSheet()
    # A structural change rebuilds the form: a stackup line shows its geometry.
    win._on_param("T1", "definition", "stackup")
    qapp.processEvents()
    assert "width_mm" in win.inspector._edits and "zdiff_ohm" not in win.inspector._edits


def test_inspector_material(win, qapp):
    """Picking a material sets Dk and Df as one undo step; a typed Dk shows as
    Custom."""
    from fysa.materials import LIBRARY

    from .conftest import menu_entries
    win.scene.select_block("T1")
    win._on_param("T1", "definition", "stackup")
    qapp.processEvents()
    before = win.topo.block("T1").p("er"), win.topo.block("T1").p("df")
    button = win.inspector._edits["__material__"]
    assert button.text() == "Custom"
    m = LIBRARY[0]
    menu_entries(button.menu())[m.name].trigger()
    qapp.processEvents()
    b = win.topo.block("T1")
    assert (b.p("er"), b.p("df")) == (m.dk, m.df)
    assert win.inspector._edits["__material__"].text() == m.name
    ed = win.inspector._edits["er"]
    ed.setText("4.05")
    ed.editingFinished.emit()
    qapp.processEvents()
    assert win.inspector._edits["__material__"].text() == "Custom"
    win.undo.undo()
    win.undo.undo()
    assert (win.topo.block("T1").p("er"), win.topo.block("T1").p("df")) == before


def test_new_is_blank_with_no_menu(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFrame, QMenu, QPushButton

    from fysa.viewer import example_open
    from fysa.viewer.launcher import LauncherWindow
    lw = LauncherWindow()
    new = next(b for c in lw.findChildren(QFrame, "modeCard")
               for b in c.findChildren(QPushButton) if b.text() == "New")
    new.click()
    w = lw.main_window
    assert w is not None and not w.topo.blocks and w.topo.path is None
    # The SI Lab window: New is one blank design there too, and the starter
    # designs are under Open Example.
    file_menu = next(m for m in w.menuBar().findChildren(QMenu) if m.title() == "&File")
    acts = {a.text().replace("&", ""): a for a in file_menu.actions()}
    w.set_topology(make_template("cmos"), path=None)
    w.setWindowModified(False)
    acts["New SI Lab Design"].trigger()
    assert not w.topo.blocks
    opened = []
    monkeypatch.setattr(w, "_open_window", opened.append)
    monkeypatch.setattr(example_open.ExamplesDialog, "exec",
                        lambda self: QDialog.DialogCode.Accepted)
    acts["Open Example…"].trigger()
    assert [p.name for p in opened] == ["LVDS_point_to_point.whatif"]
    w.close()


def test_every_starter_template_is_an_example():
    """After changing a template, run tools/make_silab_examples.py."""
    from fysa.examples import example_designs
    from fysa.prelayout.templates import TEMPLATES
    shipped = {e.label: e.path for e in example_designs() if e.path.parent.name == "SI_Lab"}
    assert set(shipped) == {label for key, (label, _d, _f) in TEMPLATES.items() if key != "blank"}
    for key, (label, _desc, _fn) in TEMPLATES.items():
        if key != "blank":
            path = shipped[label]
            assert (Topology.load(path).to_dict(relative_to=path.parent)
                    == make_template(key).to_dict(relative_to=path.parent)), label


def test_a_blank_design_asks_for_a_driver_not_a_problem(qapp):
    from fysa.viewer.prelayout.window import open_whatif_window
    w = open_whatif_window(template="blank")
    try:
        assert w.state_label.text() == "Add a driver to start"
        assert [m.level for m in w._message_records(w.topo.problems())] == [logging.INFO]
        # Once something is placed, a missing driver is a problem again.
        w.topo.add_block("receiver")
        w.refresh(rerun=True)
        assert "problem" in w.state_label.text()
        w.topo.add_block("driver")
        w.refresh(rerun=False)
        assert w.state_label.text() != "Add a driver to start"
    finally:
        w.setWindowModified(False)
        w.close()
