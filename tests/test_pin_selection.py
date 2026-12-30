"""The pin that Driver, Receiver and Clear act on belongs to the signal shown:
any way of picking another signal lets go of it."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from fysa.project_file import PIN_DRIVER

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup
from .test_drivers_page import click, show  # noqa: F401  (show: a fixture)
from .test_viewer import qapp  # noqa: F401  (a fixture)


@pytest.fixture
def window(show):  # noqa: F811
    """CLK_A and CLK joined through R1, and AUX, from U1 to U2; a rail."""
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "TX", {"1": "CLK_A", "3": "AUX", "9": "GND"}, at=(0, 0))
    b.part("R1", "33R", {"1": "CLK_A", "2": "CLK"}, at=(20, 0))
    b.part("U2", "RX", {"2": "CLK", "3": "AUX", "9": "GND"}, at=(100, 0))
    b.track("CLK_A", (0, 0), (0, -3), width=0.15)       # clear of the other pads
    b.track("CLK_A", (0, -3), (20, -3), width=0.15)
    b.track("CLK_A", (20, -3), (20, 0), width=0.15)
    b.track("CLK", (21, 0), (100, 0), width=0.15)
    b.track("AUX", (0, 5), (100, 5), width=0.15)
    w = show(b.board())
    assert w.xnets.of("CLK_A").name == w.xnets.of("CLK").name != "AUX"
    click(w, "U1", "1")
    return w


def finding(*nets: str):
    return SimpleNamespace(nets=nets, lines=(), spots=(), x=0.0, y=0.0)


def pick_in_list(w, name: str) -> None:
    from PySide6.QtCore import Qt
    rows = range(w.signal_list.count())
    w.signal_list.setCurrentRow(next(
        i for i in rows if w.signal_list.item(i).data(Qt.ItemDataRole.UserRole) == name))


def pick_in_nets(w, name: str) -> None:
    t = w.nets_table
    t.selectRow(next(r for r in range(t.rowCount()) if t.item(r, 0).text() == name))


OTHER_SIGNAL = {
    "impedance": lambda w: w.imp_tab.netPicked.emit("AUX"),
    "signal integrity": lambda w: w.si_tab.netPicked.emit("AUX"),
    "interfaces": lambda w: w.interfaces_tab.netPicked.emit("AUX"),
    "a power net": lambda w: w.imp_tab.netPicked.emit("GND"),
    "finding": lambda w: w._on_finding(finding("AUX")),
    "finding on no signal": lambda w: w._on_finding(finding("GND")),
    "finding on two": lambda w: w._on_finding(finding("AUX", "CLK")),
    "signal list": lambda w: pick_in_list(w, "AUX"),
    "nets table": lambda w: pick_in_nets(w, "AUX"),
    "find a part": lambda w: w.find_part("U2"),
    "ctrl+click it away": lambda w: w.toggle_in_selection(w.selected),
    "escape": lambda w: w._on_escape(),
}


@pytest.mark.parametrize("route", OTHER_SIGNAL)
def test_another_signal_lets_go_of_the_pin(window, route):
    w = window
    OTHER_SIGNAL[route](w)
    assert w.selected_pin is None
    assert not (w.btn_drv.isEnabled() or w.btn_rcv.isEnabled() or w.btn_pin_clear.isEnabled())
    assert "U1.1" not in w.pin_label.text()
    w.btn_drv.click()
    w.set_selected_pin_role(PIN_DRIVER)
    assert not w.project.pin_roles


@pytest.mark.parametrize("net", ["CLK_A", "CLK"])
def test_the_same_signal_keeps_the_pin(window, net):
    """Also by its net across the series resistor: the pin is still on it."""
    w = window
    w.imp_tab.netPicked.emit(net)
    assert w.selected_net == net
    assert (w.selected_pin.designator, w.selected_pin.pin) == ("U1", "1")
    assert w.btn_drv.isEnabled() and "U1.1" in w.pin_label.text()


def test_pins_on_no_signal(window):
    w = window
    click(w, "U1", "9")                                  # click() checks it is selected
    w.imp_tab.netPicked.emit("GND")
    assert w.selected_pin.pin == "9"
    w.imp_tab.netPicked.emit("AUX")
    assert w.selected_pin is None


def test_a_click_beside_the_pad_lets_go_of_the_pin(window):
    w = window
    w._on_canvas_click(10, -3)
    assert w.selected == w.xnets.of("CLK_A").name and w.selected_pin is None


def test_opening_a_design_lets_go_of_the_pin(window):
    from fysa.project_file import ProjectFile
    w = window
    w.show_loaded(w.design, w.board, ProjectFile(), w.copper)
    assert w.selected_pin is None
