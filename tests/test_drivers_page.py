"""Simulation > Drivers and receivers: the one place a driver is set up. The
driver models and what is kept of the others, the way there from the Board tab
and back, one driver per signal, and older projects' stored values left alone."""
from __future__ import annotations

import copy

import pytest

from fysa.project_file import PIN_DRIVER, PIN_RECEIVER, PinRole, ProjectFile
from fysa.sim.driver_setup import DriverSetup
from fysa.sim.models import DRIVER, NO_IBIS, ModelSet
from fysa.sim.settings import SimSettings

from . import prelayout_ibis
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup
from .test_sim_channel import pair_board
from .test_viewer import qapp  # noqa: F401  (a fixture)

S = SimSettings()


def line_board():
    """DATA from U1 to U2 and the connector J1; AUX from U1 to U2; a rail."""
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "TX", {"1": "DATA", "3": "AUX", "8": "+3V3", "9": "GND"}, at=(0, 0))
    b.part("U2", "RX", {"2": "DATA", "3": "AUX", "8": "+3V3", "9": "GND"}, at=(100, 0))
    b.part("J1", "CONN", {"1": "DATA"}, at=(50, 0))
    b.track("DATA", (0, 0), (100, 0), width=0.15)
    b.track("AUX", (0, 5), (100, 5), width=0.15)
    return b.board()


@pytest.fixture
def ibs(tmp_path):
    p = tmp_path / "synth.ibs"
    prelayout_ibis.write(p)
    return str(p)


@pytest.fixture
def show(qapp, tmp_path):  # noqa: F811
    from fysa.viewer.copper import build_copper
    from fysa.viewer.window import FysaWindow
    made = []

    def make(board, project=None):
        w = FysaWindow()
        made.append(w)
        w.show()
        w.show_loaded(tmp_path / "x.PrjPcb", board, project or ProjectFile(), build_copper(board))
        qapp.processEvents()
        return w
    yield make
    for w in made:
        w.close()


def click(w, part: str, pin: str) -> None:
    p = next(q for q in w.board.component(part).pins if q.designator == pin)
    w._on_canvas_click(p.center.x, p.center.y)
    assert (w.selected_pin.designator, w.selected_pin.pin) == (part, pin)


def open_page(w, qapp, signal: str):  # noqa: F811
    page = w.sim_setup.drivers
    w.tabs.setCurrentWidget(w.sim_setup)
    w.sim_setup.pages.setCurrentWidget(page)
    qapp.processEvents()
    page.show_signal(signal)
    return page


def on_page(w) -> bool:
    return (w.tabs.currentWidget() is w.sim_setup
            and w.sim_setup.pages.currentWidget() is w.sim_setup.drivers)


def listed(page) -> list[str]:
    return [page.panel.model.itemText(i) for i in range(page.panel.model.count())]


# --- from the Board tab and back ------------------------------------------------------

def test_marking_opens_the_page_and_nothing_else_does(show, qapp):  # noqa: F811
    w = show(line_board())
    w.tabs.setCurrentWidget(w.board_page)
    assert not hasattr(w, "driver_panel")
    click(w, "U2", "2")
    assert w.tabs.currentWidget() is w.board_page        # a plain click stays
    for b in (w.btn_aggr, w.btn_vict, w.btn_untag, w.btn_pin_clear):
        b.click()
        assert w.tabs.currentWidget() is w.board_page
    page = w.sim_setup.drivers
    page.filter.setText("AUX")                           # would hide the signal
    w.btn_drv.click()
    qapp.processEvents()
    assert on_page(w) and page.signal == "DATA" and page.panel.pin == ("U2", "2")
    assert page.driver.currentText() == "U2.2"
    # And back, with the pin selected.
    w.clear_selection()
    page.driver_show.click()
    assert w.tabs.currentWidget() is w.board_page and w.selected == "DATA"
    assert (w.selected_pin.designator, w.selected_pin.pin) == ("U2", "2")
    # A receiver: its row.
    click(w, "J1", "1")
    w.btn_rcv.click()
    qapp.processEvents()
    assert on_page(w) and page._rx_pin() == ("J1", "1")
    assert page.rx.item(page.rx.currentRow(), 0).text() == "J1.1 (marked)"
    page.rx_show.click()
    assert w.tabs.currentWidget() is w.board_page and w.selected_pin.designator == "J1"


def test_a_pin_on_no_signal_stays_on_the_board(show):
    w = show(line_board())
    w.tabs.setCurrentWidget(w.board_page)
    click(w, "U1", "8")
    w.btn_drv.click()
    assert w.tabs.currentWidget() is w.board_page
    assert w.project.pin_role("U1", "8") == PIN_DRIVER


def test_one_driver_per_signal_and_results_go_stale(show):
    w = show(line_board())
    w._results_state = {w._tab_noise: ""}
    click(w, "U1", "1")
    w.set_selected_pin_role(PIN_DRIVER)
    assert w._results_state[w._tab_noise] == "stale"
    click(w, "U1", "3")
    w.set_selected_pin_role(PIN_DRIVER)                  # another signal's
    click(w, "U2", "2")
    w.set_selected_pin_role(PIN_DRIVER)
    assert [w.project.pin_role(*q) for q in (("U1", "1"), ("U1", "3"), ("U2", "2"))] == [
        None, PIN_DRIVER, PIN_DRIVER]
    w._results_state = {w._tab_noise: ""}
    w.set_selected_pin_role(PIN_DRIVER)                  # as it was
    assert w._results_state[w._tab_noise] == ""
    w.set_selected_pin_role(None)
    assert w._results_state[w._tab_noise] == "stale"


def test_a_receiver_mark_on_the_assumed_driver_says_so(show, qapp):  # noqa: F811
    w = show(line_board())
    page = open_page(w, qapp, "DATA")
    click(w, *page.panel.pin)
    w.btn_rcv.click()
    assert not page.driver_note.isHidden() and "marked as a receiver" in page.driver_note.text()


# --- the driver model -----------------------------------------------------------------

def test_driver_models_and_their_fields(show, qapp, ibs):  # noqa: F811
    w = show(line_board(), ProjectFile(pin_roles=[PinRole("U1", "1", PIN_DRIVER)]))
    page = open_page(w, qapp, "DATA")
    p = page.panel

    def shown() -> tuple[bool, ...]:
        form = p.pin_form
        return (not p.file_body.isHidden(), not p.body.isHidden(),
                *(form.isRowVisible(p.pin_edits[k]) for k in ("r", "c", "rise_s")))
    assert listed(page) == ["Default", "IBIS file", "My own values"]
    assert p.mode() == "default" and shown() == (False, False, True, True, True)
    assert p.pin_edits["r"].placeholderText() == "40 (from the settings)"
    # An IBIS file is asked for; without one nothing changes.
    p._browse = lambda part: None
    p.model.setCurrentIndex(1)
    qapp.processEvents()
    assert p.mode() == "default" and p.model.currentText() == "Default"
    assert not w.project.models
    p._browse = lambda part: (ibs, "SYNTH")
    p.model.setCurrentIndex(1)
    qapp.processEvents()
    assert w.project.models == {"parts": {"U1": {"ibis": ibs, "component": "SYNTH"}}}
    assert p.mode() == "ibis" and shown() == (True, False, False, False, True)
    # Default for this pin alone: the part keeps its file.
    p.set_mode("default")
    assert w.project.models["pin_ibis"] == {"U1.1": NO_IBIS}
    assert "ibis" in w.project.models["parts"]["U1"]
    ms = ModelSet.from_dict(w.project.models)
    assert ms.pin_model("U1", "1", DRIVER, S).source == "default driver"
    # Own values, typed, are kept when another model is chosen.
    p.set_mode("own")
    assert shown() == (False, True, False, True, False)
    p.edits["v_high_v"].setText("1.8")
    p._on_edit()
    kept = w.project.models["drivers"]["U1.1"]
    p.set_mode("ibis")
    assert "drivers" not in w.project.models and "pin_ibis" not in w.project.models
    assert w.project.models["unused"] == {"U1.1": {"setup": kept}}
    w.project.save(w.design.parent / "a.fysa")
    w.project.models = ProjectFile.load(w.design.parent / "a.fysa").models
    p.set_mode("own")
    assert w.project.models["drivers"]["U1.1"] == kept and "unused" not in w.project.models
    # The other pages' edits keep what is switched off too.
    p.set_mode("default")
    w.sim_setup.part_edit.setText("U9")
    w.sim_setup._add_part()
    assert w.project.models["unused"]["U1.1"]["setup"] == kept
    assert w.project.models["pin_ibis"] == {"U1.1": NO_IBIS}


def test_own_r_is_shown_for_what_it_is(show, qapp, ibs):  # noqa: F811
    """An R comes before the part's IBIS file, so the page doesn't say IBIS."""
    models = {"parts": {"U1": {"ibis": ibs, "component": "SYNTH"}}, "pins": {"U1.1": {"r": 18.0}}}
    w = show(line_board(), ProjectFile(pin_roles=[PinRole("U1", "1", PIN_DRIVER)],
                                       models=copy.deepcopy(models)))
    page = open_page(w, qapp, "DATA")
    p = page.panel
    assert p.model.currentText() == "Default, with own R or C"
    assert p.pin_edits["r"].text() == "18" and "18 Ω (own R or C)" in p.used.text()
    p.set_mode("ibis")
    assert p.mode() == "ibis" and "pins" not in w.project.models
    assert w.project.models["unused"] == {"U1.1": {"r": 18.0}}
    p.set_mode("own_rc")
    assert w.project.models == models
    # Typing, clearing, and what can't be used.
    p.pin_edits["c"].setText("3")
    p._on_pin_edit()
    p.pin_edits["rise_s"].setText("0.4")
    p._on_pin_edit()
    got = w.project.models["pins"]["U1.1"]
    assert got == {"r": 18.0, "c": pytest.approx(3e-12), "rise_s": pytest.approx(0.4e-9)}
    p.pin_edits["r"].setText("-1")
    p._on_pin_edit()
    assert "Not saved" in p.problem.text() and w.project.models["pins"]["U1.1"]["r"] == 18.0
    for k in ("r", "c", "rise_s"):
        p.pin_edits[k].setText("")
    p._on_pin_edit()
    assert "pins" not in w.project.models and p.mode() == "ibis"


def test_a_pair(show, qapp):  # noqa: F811
    w = show(pair_board().board())
    click(w, "U1", "2")                                  # the N leg
    w.btn_drv.click()
    qapp.processEvents()
    d = w.sim_setup.drivers.panel
    d.set_mode("own")
    assert w.project.models["drivers"] == {"U1.1": DriverSetup(
        diff=True, vod_v=1.6, vcm_v=1.2, r_out_ohm=50.0, rise_ps=50.0, fall_ps=50.0,
        n_pin="U1.2").to_dict()}
    assert w.project.pin_role("U1", "1") == w.project.pin_role("U1", "2") == PIN_DRIVER
    assert d.head.text() == "U1.1 / U1.2 (P / N)"
    assert not d.edits["vcm_v"].isHidden() and d.edits["v_low_v"].isHidden()
    d.edits["vcm_v"].setText("0.9")
    d._on_edit()
    assert w.project.models["drivers"]["U1.1"]["vcm_v"] == 0.9
    # A value that can't be used is not saved, and says so.
    d.edits["rise_ps"].setText("fast")
    d._on_edit()
    assert "Rise time" in d.problem.text() and not d.problem.isHidden()
    assert w.project.models["drivers"]["U1.1"]["rise_ps"] == 50.0
    # Another model covers both legs, and either leg brings the values back.
    kept = copy.deepcopy(w.project.models["drivers"])
    d.set_mode("default")
    assert "drivers" not in w.project.models
    d.pin_edits["r"].setText("30")
    d._on_pin_edit()
    assert w.project.models["pins"] == {"U1.1": {"r": 30.0}, "U1.2": {"r": 30.0}}
    d.set_mode("own")
    assert w.project.models["drivers"] == kept and "unused" not in w.project.models
    # Single-ended: this pin alone, at the levels its leg had.
    d.diff.setChecked(False)
    assert w.project.models["drivers"] == {"U1.2": DriverSetup(
        v_low_v=0.1, v_high_v=1.7, r_out_ohm=50.0, rise_ps=50.0, fall_ps=50.0).to_dict()}
    d.diff.setChecked(True)
    assert list(w.project.models["drivers"]) == ["U1.1"]


# --- older projects -------------------------------------------------------------------

def old_project(ibs: str) -> ProjectFile:
    """What the Models page and Driver setup of earlier versions could store."""
    setup = DriverSetup(v_high_v=1.8, r_out_ohm=33.333333, rise_ps=700.0, fall_ps=900.0)
    return ProjectFile(
        pin_roles=[PinRole("U1", "1", PIN_DRIVER), PinRole("U2", "2", PIN_DRIVER),
                   PinRole("J1", "1", PIN_RECEIVER)],
        models={"parts": {"U1": {"ibis": ibs, "component": "SYNTH", "rise_s": 0.123456789e-9},
                          "U2": {"psrr_db": 40.123456789, "regulator": True}},
                "pins": {"U1.1": {"r": 18.123456789, "role": "driver"},
                         "U1.3": {"c": 2e-12, "rise_s": 0.4e-9},
                         "U2.3": {"r": 50.0, "c": 0.0, "role": "source"},
                         "J1.1": {"role": "receiver"}, "U1.8": {"r": 5.0}, "U77.1": {"c": 1e-12}},
                "drivers": {"U1.3": setup.to_dict()},
                "stimuli": {"U1.1": {"rate_hz": 25e6, "pattern": "clock"}},
                "pin_ibis": {"U1.1": "OUT_FAST"}})


def test_an_older_project_is_not_changed(show, qapp, ibs):  # noqa: F811
    from fysa.xnets import build_extended_nets
    board, project = line_board(), old_project(ibs)
    models, roles = copy.deepcopy(project.models), list(project.pin_roles)
    w = show(board, project)
    for i in range(w.sim_setup.pages.count()):
        w.tabs.setCurrentWidget(w.sim_setup)
        w.sim_setup.pages.setCurrentIndex(i)
        qapp.processEvents()
    page = open_page(w, qapp, "DATA")
    assert page.panel.model.currentText() == "Default, with own R or C"
    page.show_signal("AUX")
    assert page.panel.model.currentText() == "My own values"
    assert page.panel.pin_edits["c"].text() == "2"       # it counts with own values too
    # Leaving every box as it is saves nothing.
    page.panel._on_pin_edit()
    page.panel._on_edit()
    page._on_rx_value()
    page.show_pin("DATA", ("J1", "1"))
    w.tabs.setCurrentWidget(w.board_page)
    click(w, "U1", "1")
    assert w.project.models == models and w.project.pin_roles == roles
    # An edit elsewhere changes that value only.
    w.sim_setup.parts.item(1, 3).setText("41")
    models["parts"]["U2"]["psrr_db"] = 41.0
    assert w.project.models == models
    # The values no signal's page can show.
    t = w.sim_setup.other_pins
    assert not w.sim_setup.other_pins_box.isHidden()
    assert [t.item(r, 0).text() for r in range(t.rowCount())] == ["U1.8", "U77.1"]
    t.selectRow(1)
    w.sim_setup._remove_other_pins()
    del models["pins"]["U77.1"]
    assert w.project.models == models
    # They are not simulated: the rail's pin makes no difference.
    from fysa.sim.si import simulate_net
    x = build_extended_nets(board)
    a = simulate_net(board, project, x, "DATA", settings=S)
    del project.models["pins"]["U1.8"]
    b = simulate_net(board, project, x, "DATA", settings=S)
    assert a.receivers == b.receivers


def test_a_stored_role_is_shown_and_can_be_removed(show, qapp):  # noqa: F811
    w = show(line_board(), ProjectFile(
        pin_roles=[PinRole("U1", "1", PIN_DRIVER)],
        models={"pins": {"U1.1": {"r": 20.0, "role": "receiver"},
                         "U2.2": {"r": 50.0, "role": "source"}}}))
    page = open_page(w, qapp, "DATA")
    assert "role receiver" in page.driver_note.text() and not page.driver_role.isHidden()
    page.rx.selectRow(page._rx.index(("U2", "2")))
    assert "role source" in page.rx_note.text() and not page.rx_role.isHidden()
    page.rx.selectRow(page._rx.index(("J1", "1")))
    assert page.rx_note.isHidden()
    page.driver_role.click()
    assert w.project.models["pins"] == {"U1.1": {"r": 20.0}, "U2.2": {"r": 50.0, "role": "source"}}
    assert page.driver_note.isHidden()


def test_a_receivers_values(show, qapp, ibs):  # noqa: F811
    w = show(line_board(), ProjectFile(
        pin_roles=[PinRole("U1", "1", PIN_DRIVER)],
        models={"parts": {"U2": {"ibis": ibs, "component": "SYNTH"}},
                "pin_ibis": {"U2.2": NO_IBIS}, "pins": {"J1.1": {"rise_s": 1e-9}}}))
    page = open_page(w, qapp, "DATA")
    r = page._rx.index(("U2", "2"))
    assert page.rx.item(r, 6).text().endswith("(default receiver)")
    assert not page.rx.isColumnHidden(5)
    page.show_signal("AUX")
    assert page.rx.isColumnHidden(5)


def test_si_lab_keeps_the_pin_off_the_file(ibs):
    from fysa.prelayout.from_board import topology_from_net
    parts = {"U1": {"ibis": ibs, "component": "SYNTH"}}
    project = ProjectFile(pin_roles=[PinRole("U1", "1", PIN_DRIVER)])

    def source(ms: ModelSet) -> str:
        topo = topology_from_net(line_board(), project, "DATA", settings=S, models=ms)
        return next(b for b in topo.blocks if b.type == "driver").p("source")
    assert source(ModelSet(parts=parts)) == "ibis"
    assert source(ModelSet(parts=parts, pin_ibis={"U1.1": NO_IBIS})) == "ideal"


# --- a pin the IBIS file doesn't list --------------------------------------------------

@pytest.fixture
def balls(ibs):
    """The same file with its pins named by ball: none is U1's 1 or U2's 2."""
    with open(ibs, encoding="latin-1") as f:
        text = f.read()
    text = text.replace("\n1  OUT  drv\n", "\nA1  OUT  drv\n").replace(
        "\n2  IN  rcv\n", "\nA2  IN  rcv\n")
    with open(ibs, "w", encoding="latin-1") as f:
        f.write(text)
    return ibs


def pick(monkeypatch, name: str | None) -> list[dict]:
    """Have the model list answer with *name*; what it was opened with."""
    from fysa.viewer.prelayout import ibis_picker
    asked = []

    class Picker:
        def __init__(self, _parent, **kw) -> None:
            asked.append(kw)
            self.model = name

        def exec(self) -> bool:
            return name is not None
    monkeypatch.setattr(ibis_picker, "IbisPicker", Picker)
    return asked


def test_any_model_for_a_driver_the_file_does_not_list(show, qapp, balls, monkeypatch):  # noqa: F811
    parts = {"U1": {"ibis": balls, "component": "SYNTH"}}
    w = show(line_board(), ProjectFile(models={"parts": parts}))
    page = open_page(w, qapp, "DATA")
    p = page.panel
    row = p.file_form.isRowVisible
    assert p.pin == ("U1", "1") and p.mode() == "ibis"
    assert row(p.ibis_pick) and not row(p.ibis)
    assert "doesn't list pin 1" in p.problem.text() and "A1" in p.problem.text()
    assert "default driver" in p.used.text()
    pick(monkeypatch, None)
    p.ibis_pick.click()                                  # cancelled
    assert "pin_ibis" not in w.project.models
    asked = pick(monkeypatch, "drv")
    p.ibis_pick.click()
    assert asked == [{"file": balls, "model": "", "drivers_only": True, "fixed": True}]
    assert w.project.models["pin_ibis"] == {"U1.1": "drv"}
    assert w.project.pin_role("U1", "1") == PIN_DRIVER
    assert p.ibis_pick.text() == "drv" and p.problem.isHidden()
    assert "IBIS" in p.used.text() and "drv" in p.used.text()
    # Kept while another driver model is used.
    p.set_mode("default")
    p.set_mode("ibis")
    assert w.project.models["pin_ibis"] == {"U1.1": "drv"}
    # A name that isn't in the file is not shown as if it were used.
    w.project.models["pin_ibis"] = {"U1.1": "GONE"}
    p.refresh()
    assert "Choose" in p.ibis_pick.text() and "until you choose" in p.problem.text()


def test_any_model_for_a_receiver_the_file_does_not_list(show, qapp, balls, monkeypatch):  # noqa: F811
    parts = {"U2": {"ibis": balls, "component": "SYNTH"}}
    w = show(line_board(), ProjectFile(models={"parts": parts}))
    page = open_page(w, qapp, "DATA")
    assert page.panel.pin == ("U1", "1")
    r = page._rx.index(("U2", "2"))

    def choose(i: int) -> None:
        page.rx.cellWidget(r, 2).setCurrentIndex(i)
        qapp.processEvents()
    pick(monkeypatch, None)
    choose(1)
    assert page.rx.cellWidget(r, 2).currentText() == "Not used"
    # An output here must not make this pin the signal's assumed driver.
    pick(monkeypatch, "drv")
    choose(1)
    assert w.project.models["pin_ibis"] == {"U2.2": "drv"}
    assert page.panel.pin == ("U1", "1")
    assert page.rx.cellWidget(r, 2).currentText() == "drv"
    assert "IBIS" in page.rx.item(r, 6).text()
    choose(0)
    assert "pin_ibis" not in w.project.models


def test_the_chosen_model_goes_to_the_simulations_and_si_lab(balls):
    from fysa.prelayout.from_board import topology_from_net
    ms = ModelSet(parts={"U1": {"ibis": balls, "component": "SYNTH"}}, pin_ibis={"U1.1": "drv"})
    m = ms.pin_model("U1", "1", DRIVER, S)
    assert m.source.startswith("IBIS") and m.l_h == pytest.approx(1e-9)
    project = ProjectFile(pin_roles=[PinRole("U1", "1", PIN_DRIVER)])
    topo = topology_from_net(line_board(), project, "DATA", settings=S, models=ms)
    drv = next(b for b in topo.blocks if b.type == "driver")
    assert (drv.p("source"), drv.p("ibis_model")) == ("ibis", "drv")


def test_the_model_list_for_one_file(qapp, balls):  # noqa: F811
    from fysa.viewer.prelayout.ibis_picker import IbisPicker
    d = IbisPicker(file=balls, model="drv", drivers_only=True, fixed=True)
    try:
        assert d.wait_loaded() and not d.file_combo.isEnabled()
        d._accept()
        assert d.model == "drv"
    finally:
        d.close()
