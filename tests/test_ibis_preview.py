"""Comparing IBIS models before one is chosen: their curves, and the model
list's Compare column and preview."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt

from fysa.prelayout import ibis_curves as curves
from fysa.sim.ibis import parse_ibis
from fysa.sim.ibis_index import open_library
from fysa.viewer.prelayout.ibis_picker import IbisPicker
from fysa.viewer.prelayout.ibis_preview import MOST, SELECTED

from . import prelayout_ibis
from .prelayout_ibis import R_ON, VCC
from .test_prelayout_gui import qapp, synth  # noqa: F401

CHECKED, UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked
RAMP_ONLY = """[IBIS Ver] 4.2
[File Name] r.ibs
[Component] C
[Manufacturer] M
[Package]
R_pkg 0 NA NA
L_pkg 0 NA NA
C_pkg 0 NA NA
[Pin] signal_name model_name R_pin L_pin C_pin
1 A {name}
[Model] {name}
Model_type {kind}
C_comp 1p NA NA
[Voltage Range] 3.0 NA NA
[Pulldown]
-3 -0.1 NA NA
0 0 NA NA
6 0.2 NA NA
{pullup}[Ramp]
dV/dt_r 1.2/0.6n NA NA
dV/dt_f 1.2/1.2n NA NA
[End]
"""
PULLUP = "[Pullup]\n-3 0.1 NA NA\n0 0 NA NA\n6 -0.2 NA NA\n"


@pytest.fixture(scope="module")
def drv(synth):  # noqa: F811
    return open_library(synth).model("drv")


@pytest.fixture
def picker(qapp, synth):  # noqa: F811
    made = []

    def make(**kw):
        d = IbisPicker(file=str(synth), **kw)
        made.append(d)
        assert d.wait_loaded()
        return d
    yield make
    for d in made:
        d.close()


def tick(d, name, state=CHECKED):
    d.table.item(d._row(name), d.COMPARE).setCheckState(state)


def names(d):
    return [s.name for s in d.preview._shown]


# --- the curves -----------------------------------------------------------------------

def test_the_edge_is_the_one_the_output_drives(drv):
    """Rising into 0 V and falling into VCC, whatever the tables' order."""
    for rising, load, v_fix in ((True, "50 Ω to 0 V", 0.0), (False, "50 Ω to VCC", VCC)):
        e = curves.edge(drv, rising)
        t, v = prelayout_ibis.waveform(rising, 50.0, v_fix)
        assert e.load == load and not e.ramp
        assert np.allclose(e.v, v, atol=1e-5) and np.allclose(e.t, t)
        assert 0.5e-9 < e.settled < 1e-9          # a 0.5 ns edge after 0.2 ns


@pytest.mark.parametrize(("kind", "pullup", "rise", "fall"), [
    ("I/O", PULLUP, (0.0, 2.0, "50 Ω to 0 V"), (3.0, 1.0, "50 Ω to VCC")),
    ("Open_drain", "", (1.0, 3.0, "50 Ω to VCC"), (3.0, 1.0, "50 Ω to VCC")),
])
def test_an_edge_from_the_ramp(kind, pullup, rise, fall):
    m = parse_ibis(RAMP_ONLY.format(name="m", kind=kind, pullup=pullup)).models["m"]
    for rising, (start, end, load), t in ((True, rise, 1e-9), (False, fall, 2e-9)):
        e = curves.edge(m, rising)
        assert e.ramp and e.load == load
        assert np.allclose(e.v, (start, end)) and np.allclose(e.t, (0.0, t))


def test_output_and_clamp_curves_against_the_pin(drv):
    low, high = curves.output_curves(drv)
    assert (low.kind, high.kind) == ("low", "high")
    for c, rail in ((low, 0.0), (high, VCC)):     # both are resistors to their rail
        assert np.allclose((c.v[0], c.v[-1]), (0.0, VCC))
        assert np.allclose(c.i, (c.v - rail) / R_ON, atol=1e-5)
    clamp, = curves.clamp_curves(drv)
    at = np.interp((-0.8, 0.9, VCC + 0.8), clamp.v, clamp.i)
    assert np.allclose(at, (-0.1, 0.0, 0.1), atol=5e-3)


def test_numbers_and_an_input(synth, drv):  # noqa: F811
    n = curves.numbers(drv)
    assert n.r_out == pytest.approx(R_ON, rel=0.01) and n.c_comp == pytest.approx(1e-12)
    assert n.t_rise == pytest.approx(0.4e-9)      # 0.3 ns for 20-80 %
    rx = open_library(synth).model("lvds_in")
    assert curves.numbers(rx).r_out is None
    assert curves.output_curves(rx) == [] and curves.edge(rx, True) is None


def test_which_curves_are_the_same():
    v = np.linspace(0, 1, 11)

    def one(scale, kind="low", top=1.0):
        return [curves.PinCurve(kind, v * top, v * scale)]
    found = curves.groups([one(1.0), one(2.0), one(1.005), one(1.0, "high"),
                           one(1.0, top=1.8), [], []])
    assert found == [[0, 2], [1], [3], [4], [5], [6]]


# --- the window -----------------------------------------------------------------------

def test_the_selected_model_is_previewed_and_ticked_ones_stay(picker):
    d = picker(drivers_only=True)
    assert d.table.horizontalHeader().visualIndex(d.COMPARE) == 0
    assert names(d) == [] and d.preview.table.isHidden()
    d.select("drv")
    assert names(d) == ["drv"] and d.preview._shown[0].slot == SELECTED
    tick(d, "drv")
    d.select("lvds_out")
    assert [(s.name, s.slot, s.ticked) for s in d.preview._shown] == [
        ("drv", 0, True), ("lvds_out", SELECTED, False)]
    d.search.setText("lvds_out")                  # drv is filtered out, not forgotten
    assert d._row("drv") is None and names(d) == ["drv", "lvds_out"]
    d.search.setText("")
    assert d.table.item(d._row("drv"), d.COMPARE).checkState() == CHECKED
    d._accept()
    assert d.model == "lvds_out"                  # the selected one, not the ticked


def test_a_search_never_leaves_another_model_selected(picker):
    d = picker(drivers_only=True)
    d.select("drv")
    d.search.setText("drv")
    assert d._picked() == "drv" and d._ok.isEnabled()
    d.search.setText("lvds_out")
    assert d._picked() == "" and not d._ok.isEnabled() and names(d) == []
    assert d.detail.toPlainText() == ""


def test_no_more_than_the_most_and_colours_are_kept(picker):
    d = picker()
    every = [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
    assert len(every) > MOST
    for n in every[:MOST]:
        tick(d, n)
    assert "the most" in d.preview.hint.text()
    tick(d, every[MOST])
    assert d.table.item(d._row(every[MOST]), d.COMPARE).checkState() == UNCHECKED
    assert list(d._compare) == every[:MOST]
    d.preview.removed.emit(every[1])              # the ✕ in the table
    assert d.table.item(d._row(every[1]), d.COMPARE).checkState() == UNCHECKED
    tick(d, every[MOST])                          # takes the colour that is free
    assert d._compare == {every[0]: 0, every[2]: 2, every[3]: 3, every[MOST]: 1}


def test_removing_a_model_the_search_hides(picker):
    d = picker(drivers_only=True)
    tick(d, "drv")
    d.search.setText("lvds_out")
    d.preview.removed.emit("drv")
    assert d._compare == {} and names(d) == []


def test_the_same_iv_curve_is_said_and_the_cursor_reads(picker):
    d = picker(drivers_only=True)
    p = d.preview
    tick(d, "drv")
    assert p.iv_note.isHidden()
    tick(d, "drv_cc")                             # the same transistors
    assert "same I-V curve" in p.iv_note.text() and not p.iv_note.isHidden()
    p.iv_graph._place(0.9)
    assert p.table.item(0, 5).text() == "22.5 / -22.5 mA"
    p.iv_graph._place(None)
    assert p.table.item(0, 5).text() == ""
    p.edge_graph._place(1.9)
    high = float(prelayout_ibis.waveform(True, 50.0, 0.0)[1][-1])
    assert p.table.item(0, 5).text() == f"{high:.2f} V"
    p.direction.setCurrentIndex(1)
    assert "Falling" in p.edge_graph.fig.axes[0].get_title(loc="left")


def test_a_receiver_opens_on_the_clamps(picker):
    d = picker()
    d.select("drv")
    assert d.preview.tabs.currentIndex() == 1
    assert [c.kind for c in d.preview._pins[0]] == ["clamp"]
    # An input among the drivers: no edge, and its clamps.
    d = picker(drivers_only=True)
    d.drivers.setChecked(False)
    d.select("lvds_in")
    assert d.preview._edges == [None] and not d.preview.edge_graph.fig.axes
    assert [c.kind for c in d.preview._pins[0]] == ["clamp"]


def test_a_model_that_cannot_be_read_is_left_out(picker, monkeypatch):
    d = picker(drivers_only=True)
    tick(d, "drv")

    def broken(name):
        raise ValueError(name)
    monkeypatch.setattr(d, "lib", SimpleNamespace(model=broken))
    d._show_preview()
    assert names(d) == []
