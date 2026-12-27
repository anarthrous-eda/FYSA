"""Receiver input ratings are optional, independent of logic thresholds and of the model."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from fysa.prelayout.templates import cmos, lvds
from fysa.prelayout.topology import Sweep, Topology, coerce, spec
from fysa.viewer.prelayout.inspector import Inspector


def test_receiver_limits_are_optional_and_round_trip(tmp_path):
    original = cmos()
    t = Topology.from_dict(original.to_dict())
    rx = t.block("U2")
    assert rx.p("vin_min_v") is None and rx.p("vin_max_v") is None
    assert rx.p("vin_allow_ps") == 0 and t.to_dict() == original.to_dict()
    rx.params.update(vin_max_v="3600 mV", vin_min_v="-0.2 V", vin_allow_ps="0.4 ns")
    t = Topology.load(t.save(tmp_path / "ratings.whatif"))
    rx = t.block("U2")
    assert rx.p("vin_max_v") == pytest.approx(3.6)
    assert rx.p("vin_min_v") == -0.2
    assert rx.p("vin_allow_ps") == pytest.approx(400)
    assert (rx.p("vinh_v"), rx.p("vinl_v")) == (2.0, 0.8)
    rx.params.update(vin_max_v=None, vin_min_v=0)
    back = Topology.load(t.save())
    assert back.block("U2").p("vin_max_v") is None
    assert back.block("U2").p("vin_min_v") == 0
    assert not back.problems()


def test_invalid_receiver_ratings_and_sweeps():
    t = lvds()
    rx = t.block("RX")
    rx.params.update(vin_min_v=0.2, vin_max_v=0.2)
    assert "VIN min must be below VIN max" in t.problems()[0]
    rx.params["vin_max_v"] = 0.1
    assert "VIN min must be below VIN max" in t.problems()[0]
    rx.params["vin_min_v"] = None
    assert not t.problems()
    for key, value in (("vin_min_v", float("nan")), ("vin_max_v", float("inf")),
                       ("vin_min_v", "300 ps"), ("vin_allow_ps", "1 V"), ("vin_allow_ps", -1)):
        with pytest.raises(ValueError):
            coerce(spec("receiver", key), value)
    t.sweeps.append(Sweep("RX.vin_min_v", [-0.5, -0.3]))
    assert "apply to every run" in t.problems()[0]


@pytest.mark.parametrize("source", ["ideal", "ibis"])
def test_receiver_property_fields_can_be_typed_and_cleared(source):
    app = QApplication.instance() or QApplication([])
    t = lvds()
    rx = t.block("RX")
    rx.params["source"] = source
    panel = Inspector()
    panel.param_changed.connect(lambda bid, key, value: t.block(bid).params.update({key: value}))
    panel.show_block(t, "RX")
    panel.show()

    def edit(key: str) -> QLineEdit:
        field = panel._edits[key]
        assert isinstance(field, QLineEdit)
        return field

    try:
        maximum = edit("vin_max_v")
        minimum = edit("vin_min_v")
        duration = edit("vin_allow_ps")
        assert maximum.text() == minimum.text() == ""
        assert maximum.placeholderText() == minimum.placeholderText() == "Off"

        def enter(field, text):
            field.setFocus()
            field.selectAll()
            QTest.keyClick(field, Qt.Key.Key_Backspace)
            QTest.keyClicks(field, text)
            QTest.keyClick(field, Qt.Key.Key_Return)
            app.processEvents()

        enter(minimum, "-120 mV")
        enter(maximum, "2.6 V")
        enter(duration, "0.125 ns")
        assert rx.p("vin_min_v") == pytest.approx(-0.12)
        assert rx.p("vin_max_v") == 2.6 and rx.p("vin_allow_ps") == pytest.approx(125)
        enter(maximum, "invalid")
        assert rx.p("vin_max_v") == 2.6 and "border" in maximum.styleSheet()
        enter(maximum, "")
        enter(minimum, "0")
        enter(duration, "")
        assert rx.p("vin_max_v") is None and rx.p("vin_min_v") == 0
        assert rx.p("vin_allow_ps") == 0 and duration.text() == "0"
        panel.show_block(t, "RX")
        assert edit("vin_max_v").text() == ""
        assert edit("vin_min_v").text() == "0"
    finally:
        panel.close()
        panel.deleteLater()
        app.processEvents()
