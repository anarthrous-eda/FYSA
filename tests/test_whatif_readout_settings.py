"""What-if cursor display preferences are local to this computer."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from fysa.prelayout.templates import lvds
from fysa.viewer import prefs
from fysa.viewer.plot_data import Trace, quantity
from fysa.viewer.prelayout import settings_tab
from fysa.viewer.prelayout.window import PrelayoutWindow


@pytest.fixture
def store(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "readout.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(prefs, "_settings", lambda: settings)
    yield settings
    app.processEvents()


def test_readout_preferences_persist_without_changing_simulation(store):
    tab = settings_tab.WhatIfSettingsTab()
    tab.load(lvds())
    before = tab.values()
    assert tab.readout_digits.value() == 4 and tab.voltage_unit.currentData() == "auto"
    assert (tab.readout_digits.minimum(), tab.readout_digits.maximum()) == (2, 8)
    assert [tab.voltage_unit.itemData(i) for i in range(tab.voltage_unit.count())] == [
        "auto", "V", "mV", "µV", "nV"]
    changed = QSignalSpy(tab.readout_changed)
    simulation = QSignalSpy(tab.settings_changed)
    editing = QSignalSpy(tab.editing_changed)
    tab.readout_digits.setValue(6)
    tab.voltage_unit.setCurrentIndex(tab.voltage_unit.findData("µV"))
    assert changed.count() == 2
    assert changed.at(0) == [6, "auto"] and changed.at(1) == [6, "µV"]
    assert simulation.count() == editing.count() == 0 and tab.values() == before
    tab.close()
    reopened = settings_tab.WhatIfSettingsTab()
    assert reopened.readout_digits.value() == 6 and reopened.voltage_unit.currentData() == "µV"
    reopened.close()


@pytest.mark.parametrize("invalid", ["bad", 99])
def test_invalid_readout_preferences_fall_back_to_defaults(store, invalid):
    store.setValue(settings_tab._DIGITS_KEY, invalid)
    store.setValue(settings_tab._UNIT_KEY, "invalid")
    tab = settings_tab.WhatIfSettingsTab()
    assert tab.readout_digits.value() == 4 and tab.voltage_unit.currentData() == "auto"
    tab.close()


def test_voltage_prefixes_and_significant_figures():
    for value, text in ((0.030726, "30.73 mV"), (-0.015117, "−15.12 mV"),
                        (3.1567e-6, "3.157 µV"), (0.99999, "1 V"),
                        (-0.0, "0 V"), (np.nan, "—")):
        assert quantity(value, "V", digits=4, voltage_unit="auto") == text
    assert quantity(0.030726, "V", digits=5, voltage_unit="µV") == "30726 µV"
    assert quantity(351.126, "ns", digits=4, voltage_unit="mV") == "351.1 ns"
    assert quantity(0.030726, "V") == "0.030726 V"  # Standard board plots.


def test_settings_reformat_pinned_readings_without_a_new_run(store):
    win = PrelayoutWindow()
    try:
        win.set_topology(lvds(), path=None)
        win.show()
        assert win.wait_idle() and win.result is not None
        original = win.result
        plot = win.results.wave_plot
        # Both samples display as 30.73 mV. Their full-precision delta is 400 nV.
        trace = Trace("RX.in", np.array([0., 1.]), np.array([0.0307256, 0.030726]))
        plot.set_traces("RX", [trace], y_label="Voltage", unit="V")
        plot.jump(0, 0, False)
        plot.jump(1, 0, True)
        before = plot.cursors.copy()
        assert "30.73 mV  Δ 400 nV" in plot.readout._full
        win.tabs.setCurrentWidget(win.settings_tab)
        win.settings_tab.readout_digits.setValue(6)
        assert "30.726 mV" in plot.readout._full
        units = win.settings_tab.voltage_unit
        units.setCurrentIndex(units.findData("µV"))
        assert "30726 µV  Δ 0.4 µV" in plot.readout._full
        assert win.wait_idle() and win.result is original
        assert plot.pin.isChecked() and plot.cursors == before
    finally:
        win.close()
