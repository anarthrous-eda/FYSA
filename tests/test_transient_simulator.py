"""Shared entry points, demo files, physics and synchronised transient playback."""

from __future__ import annotations

import shutil
from dataclasses import replace
from threading import Event

import numpy as np
import pytest

from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import Stimulus
from fysa.sim.transient_fdtd import simulate_fields
from fysa.transient import Transition, demo_topology
from fysa.transient_run import COMPARE, FDTD, PLANES, Experiment, run_experiment
from .conftest import REPO

DEMO = REPO / "ExampleDesigns" / "Via_Transition"


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    from fysa.surface_format import install_default_surface_format

    if QApplication.instance() is None:
        install_default_surface_format()
    return QApplication.instance() or QApplication([])


def test_fdtd_pulse_is_causal_and_stitching_changes_cavity():
    t = Transition(width_mm=10.2, height_mm=6.0, x_mm=5.1, y_mm=3.0)
    ts = np.arange(301) * 1e-12
    source = np.zeros_like(ts)
    source[20:100] = 1 - np.cos(2 * np.pi * np.arange(80) / 80)
    options = {"probes_mm": [(7.5, 3.0)], "frames": 101}
    bare, stitched = [simulate_fields(t.ring(n, 1.2), ts, source, **options) for n in (0, 4)]
    for m in (bare, stitched):
        assert np.isfinite(m.e).all() and np.isfinite(m.h).all()
        assert m.e.shape == m.h.shape == (101, len(m.z_mm), len(m.y_mm), len(m.x_mm), 3)
        assert not m.e[m.times_s < 18e-12].any()
        assert np.abs(m.h).max() > 0.1
        assert 0.1 < m.probes["Port 2"].max() < 1.5
        assert (m.probes["Port 2"].argmax() - m.probes["Port 1"].argmax()) * 3 > 30
    assert abs(stitched.probes["Planes 1"]).max() < abs(bare.probes["Planes 1"]).max()


def test_fdtd_guards():
    ts = np.linspace(0, 1e-9, 501)
    impulse = np.sin(np.linspace(0, np.pi, 501))
    t = Transition()
    with pytest.raises(InterruptedError):
        simulate_fields(t, ts, impulse, cancel=lambda: True)
    with pytest.raises(ValueError, match="mesh"):
        simulate_fields(replace(t, width_mm=1000), ts, impulse)
    with pytest.raises(ValueError, match="same"):
        simulate_fields(replace(t.ring(1, 1), ref_b="3V3"), ts, impulse)
    with pytest.raises(ValueError, match="outside"):
        simulate_fields(t, ts, impulse, probes_mm=[(-1.0, 1.0)])


def test_demo_file_matches_live_demo_and_sweeps():
    source = Stimulus(
        kind="pulse", high_v=2.0, delay_s=50e-12, width_s=100e-12, rise_s=40e-12, fall_s=40e-12
    )
    topo = Topology.load(DEMO / "Via_Transition.whatif")
    assert (DEMO / "Via_Transition.whatif").read_text(encoding="utf-8").strip() == (
        demo_topology().to_json().strip()
    )
    job = Experiment(topo, Transition(), "V1", source, {"P1": (21.0, 7.5)}, engine=COMPARE)
    run = run_experiment(job, Event(), progress=lambda _: None)
    assert len(run.metrics) == len(run.cases) >= 6
    assert run.cases[-1].peak_v <= run.cases[1].peak_v
    assert all(s.shape == run.freq.shape for s in run.sweep.values())
    assert np.max(abs(run.volts["P1"])) > 0.01
    assert np.max(abs(run.amps["Via through"])) > 0.005
    assert np.argmax(run.volts["RX.in"]) > np.argmax(run.volts["TX.out"])
    assert run.cavity.voltage_v.shape[0] == len(run.cavity.frame_time_s)


def test_coupled_via_feedback_in_experiment():
    from .test_transient_coupling import two_vias

    source = Stimulus(kind="pulse", delay_s=50e-12, width_s=150e-12, rise_s=40e-12, fall_s=40e-12)
    job = Experiment(
        two_vias(reverse=True),
        Transition(),
        "V1",
        source,
        {"P1": (21.0, 7.5)},
        coupled=True,
        dt_s=4e-12,
    )
    result = run_experiment(job, Event(), progress=lambda _: None)
    assert np.max(np.abs(result.volts["RX2.in"])) > 1e-3
    assert any("Loaded coupling" in note for note in result.notes)
    assert any("Additional same-pair via currents: V2" in note for note in result.notes)


def test_board_action_uses_real_route(app, tmp_path):
    from fysa.viewer.window import FysaWindow

    w = FysaWindow()
    path = tmp_path / "Via_Transition.kicad_pcb"
    shutil.copy(DEMO / path.name, path)
    shutil.copy(DEMO / "Via_Transition.example.fysa", tmp_path)
    w.open_design(path)
    assert w.wait_loaded(60000)
    w.selected = "VIA_TEST"
    d = w.open_transient()
    try:
        assert d.runner.wait(30)
        assert d.topo and d.engine.currentText() == PLANES, d.status.text()
        assert d.setup.base.ref_a == d.setup.base.ref_b == "GND"
        assert d.setup.base.gap_mm == pytest.approx(1.0)
        assert d.setup.ref_a.isReadOnly()
        assert d.topo.block("U2_1").p("r_in_ohm") == 50
        d.run_button.click()
        assert d.runner.wait(30)
        assert d.output is not None, d.status.text()
        assert d.output.cavity is not None
        assert d.via.currentData() + ".a" in d.output.amps
        assert d.board is w.board
        d.engine.setCurrentText(FDTD)
        d.setup.duration.setValue(0.45)
        d.setup.replay.setChecked(True)
        d.run_button.click()
        assert d.runner.wait(45)
        assert d.output is not None, d.status.text()
        assert any("One-way" in note for note in d.output.notes)
        assert d.output.movie is not None and d.timer.isActive()
        assert len(d.output.time) > len(d.output.movie.times_s)
        assert np.max(np.abs(d.output.volts["Planes 1"])) > 1e-3
    finally:
        d.reject()
        w.close()


def test_whatif_action_edit_undo_and_playback(app):
    from fysa.viewer.prelayout.window import PrelayoutWindow

    w = PrelayoutWindow()
    w.set_topology(demo_topology(), path=None)
    d = w.open_transient()
    try:
        assert d.subject.currentData() == "circuit"
        d.engine.setCurrentText(COMPARE)
        d.run_button.click()
        assert d.runner.wait(30)
        assert d.output is not None, d.status.text()
        assert d.table.rowCount() >= 6
        d.tabs.setCurrentIndex(1)
        d._frequency(3e9)
        assert d.mode_view.transfer.max() > 0 and d.sweep.cursor_s == 3e9
        assert not d.mode_view.grab().isNull()
        d._take_case(4, 0)
        assert d.runner.wait(30)
        assert d.output is not None, d.status.text()
        assert len(d.ran.t.stitches) == 4
        assert not w.topo.block("V1").origin["transition"]["stitches"]
        d.apply.click()
        assert len(w.topo.block("V1").origin["transition"]["stitches"]) == 4
        d._add_probe(21.0, 9.0)
        assert len(d.setup.probe_points()) == 2
        d.engine.setCurrentText(FDTD)
        d.setup.duration.setValue(0.23)
        d.setup.dim["width_mm"].setValue(10.2)
        d.setup.dim["height_mm"].setValue(6.0)
        d.setup.dim["x_mm"].setValue(5.1)
        d.setup.dim["y_mm"].setValue(3.0)
        d.setup.mode.setCurrentIndex(d.setup.mode.findData(0))
        d.setup.probes.setPlainText("7.5, 3")
        d.run_button.click()
        assert d.runner.wait(45)
        assert d.output is not None, d.status.text()
        assert "Via" in d.output.amps
        d._seek(130e-12)
        assert d.view.frame == d.scale.value() and d.view.frame > 0
        assert d.plot.cursor_s == d.output.movie.times_s[d.view.frame]
        for i in range(d.channel.count()):
            d.channel.setCurrentIndex(i)
            assert not d.view.grab().isNull()
        d._toggle()
        assert d.timer.isActive()
        d._step(1)
        assert not d.timer.isActive()
        d.channel.setCurrentIndex(0)
        d.pin.click()
        d.setup.mode.setCurrentIndex(d.setup.mode.findData(4))
        d.run_button.click()
        assert d.runner.wait(45)
        assert not d.reference.isHidden(), d.status.text()
        assert not d.reference.t.stitches and len(d.view.t.stitches) == 4
        d._seek(170e-12)
        assert d.reference.frame == d.view.frame
        assert d.reference.locked is d.view.locked
        assert not d.reference.grab().isNull()
        assert {k for k, b in d.plot.checks.items() if b.isChecked()} == {
            "A · Planes 1",
            "B · Planes 1",
        }
        d.pin.click()
        assert d.reference.isHidden() and "Planes 1" in d.plot.data
        d.setup.rise.setValue(55)
        assert d.output is None and not d.timeline.isEnabled()
    finally:
        d.reject()
        w.undo.setIndex(0)
        w.undo.setClean()
        w.close()
