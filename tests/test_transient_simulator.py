"""Shared entry points, demo files, physics and synchronised transient playback."""

from __future__ import annotations

import shutil
from dataclasses import replace
from threading import Event

import numpy as np
import pytest

from PySide6.QtWidgets import QLabel

from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import Stimulus
from fysa.sim.transient_fdtd import simulate_fields
from fysa.transient import Transition, demo_topology
from fysa.transient_run import COMPARE, FDTD, PLANES, Experiment, run_experiment, video_experiment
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


@pytest.mark.parametrize("width", [1000, 1270, 1900])
def test_top_row_names_each_list(app, width):
    from PySide6.QtCore import QPoint

    from fysa.viewer.transient_dialog import TransientDialog

    d = TransientDialog()
    try:
        d.resize(width, 850)
        d.show()
        app.processEvents()
        labels = {w.text(): w for w in d.source_bar.findChildren(QLabel)}
        for name, combo in (("Circuit", d.subject), ("Via", d.via), ("Solver", d.engine)):
            label = labels[name]
            assert label.buddy() is combo
            left = label.mapTo(d, QPoint(0, 0)).x()
            text_end = left + label.fontMetrics().horizontalAdvance(name)
            gap = combo.mapTo(d, QPoint(0, 0)).x() - text_end
            assert 0 < gap < 20, f"{name} is {gap} px from its list"
    finally:
        d.reject()


@pytest.mark.parametrize("tab", [0, 1, 2])
@pytest.mark.parametrize("engine", [PLANES, FDTD])
def test_setup_rows_stay_together(app, tab, engine):
    from fysa.viewer.transient_dialog import TransientDialog

    d = TransientDialog()
    try:
        d.resize(1270, 1100)
        d.engine.setCurrentText(engine)
        d.setup.setCurrentIndex(tab)
        d.show()
        app.processEvents()
        form = (d.setup.source_form, d.setup.via_form, d.setup.probe_form)[tab]
        rows = [
            form.itemAt(i).geometry() for i in range(form.count()) if form.itemAt(i).widget()
            and form.itemAt(i).widget().isVisible()
        ]
        rows.sort(key=lambda r: r.top())
        assert len(rows) > 3
        gaps = [b.top() - a.bottom() for a, b in zip(rows, rows[1:], strict=False)]
        assert max(gaps) < 20, gaps
        for i in range(form.count()):
            w = form.itemAt(i).widget()
            if isinstance(w, QLabel) and w.isVisible() and w.wordWrap():
                assert w.height() < w.heightForWidth(w.width()) + 20, w.text()
    finally:
        d.reject()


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
        d.setup.probes.set_points([(7.5, 3.0)])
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
        # The return vias change the mesh, so the two runs are linked by time.
        shown = [v.movie.times_s[v.frame] for v in (d.reference, d.view)]
        assert shown[0] == pytest.approx(170e-12, abs=2e-12)
        assert shown[1] == pytest.approx(170e-12, abs=2e-12)
        assert d.reference.locked is d.view.locked
        assert not d.reference.grab().isNull()
        assert {k for k, b in d.plot.checks.items() if b.isChecked()} == {
            "A · Planes 1",
            "B · Planes 1",
        }
        d.channel.setCurrentText("Jsurf + E field")
        assert not d.dual_options.isHidden() and d.slice_options.isHidden()
        d.section.setCurrentText("L3 inner")
        d.jsurf_max.setValue(59)
        d.edge_max.setValue(500)
        for view in (d.view, d.reference):
            assert view.field == "Jsurf + E field" and view.plane == "L3 inner"
            assert (view.jsurf_max, view.edge_max) == (59, 500)
            assert not view.grab().isNull()
        d.channel.setCurrentText("Electric field")
        assert d.dual_options.isHidden() and not d.slice_options.isHidden()
        assert d.section.currentText() == "XY + XZ"
        d.pin.click()
        assert d.reference.isHidden() and "Planes 1" in d.plot.data
        d.setup.rise.setValue(55)
        assert d.output is None and not d.timeline.isEnabled()
    finally:
        d.reject()
        w.undo.setIndex(0)
        w.undo.setClean()
        w.close()


def test_dual_maps_sample_the_face_and_visible_gap_edges(app, monkeypatch):
    from fysa.solver3d.transient import FieldMovie
    from fysa.viewer.transient_field import DUAL, FieldView

    x, y = np.array([1., 15., 29.]), np.array([1., 7.5, 14.])
    z = np.array([.1, .3, .9, 1.3])
    e = np.zeros((2, 4, 3, 3, 3))
    h = np.zeros_like(e)
    # L2 inner. Ignore normal H and the hole in the middle of the plane.
    h[:, 2] = (3, 4, 100)
    h[:, 2, 1, 1] = (100, 100, 100)
    h[:, 3] = (0, 12, 0)
    # Very large E at the feeds and in the interior must not set the edge scale.
    e[:, [0, 3]] = 100
    e[:, :, 1, 1] = 100
    e[:, 1:3, 0, 1, 2] = 2
    e[:, 1:3, 1, 0, 2] = 3
    e[:, 1:3, -1, 1, 2] = 4
    e[:, 1:3, 1, -1, 2] = 6
    e[1, 1:3, 1, -1, 2] = 8
    movie = FieldMovie(np.array([0., 1e-12]), x, y, z, e, h, {})
    view = FieldView()
    view.field, view.plane, view.lock_scale = DUAL, "L2 inner", True
    view.set_data(Transition(), {}, movie=movie)
    maps, legends = [], []
    monkeypatch.setattr(view, "_draw_map", lambda p, levels, *a, **kw: maps.append(levels))
    monkeypatch.setattr(view, "_dual_legend", lambda p, j, e: legends.append((j, e)))
    view.grab()
    assert legends[-1] == (5., 8.)
    front, left, top = maps[-3:]
    assert np.allclose(front[:, 1], 2 / 8) and np.allclose(left[:, 1], 3 / 8)
    assert top[0, 0] == 1 and top[1, 1] == 0

    view.set_pose(view.angle + np.pi, view.elevation, view.zoom)
    view.plane = "L2 outer"
    view.grab()
    assert legends[-1] == (12., 8.)
    back, right, _ = maps[-3:]
    assert np.allclose(back[:, 1], 4 / 8) and np.allclose(right[:, 1], 6 / 8)
    view.jsurf_max, view.edge_max = 24., 16.
    view.frame = 1
    view.grab()
    assert legends[-1] == (24., 16.)
    assert maps[-1][0, 0] == .5 and np.allclose(maps[-2][:, 1], .5)
    view.jsurf_max, view.edge_max = 0., 0.
    view.grab()
    assert legends[-1] == (12., 8.)


@pytest.fixture
def dialog(app):
    from fysa.viewer.transient_dialog import TransientDialog

    d = TransientDialog()
    d.engine.setCurrentText(FDTD)
    d.resize(1270, 850)
    d.show()
    app.processEvents()
    d.view.grab()
    yield d
    d.reject()


def test_builtin_via_demos_match_the_example_circuits(dialog):
    d = dialog
    for name, count in (
        ("Demo • one return via", 1), ("Demo • four return vias", 4), ("Demo • no return via", 0)
    ):
        d.subject.setCurrentText(name)
        assert d.subject.currentText() == name
        assert d.topo.to_json() == demo_topology(return_count=count).to_json()
        assert d.setup.mode.currentData() == -1
        t = d.setup.geometry_data()[0]
        assert len(t.stitches) == count
        d.setup.mode.setCurrentIndex(d.setup.mode.findData(0))
        assert not d.setup.geometry_data()[0].stitches
        d.setup.mode.setCurrentIndex(d.setup.mode.findData(-1))
        assert d.setup.geometry_data()[0] == t


def test_video_preset_matches_the_validation_jobs_and_restores_drive(app):
    from fysa.viewer.prelayout.window import PrelayoutWindow

    w = PrelayoutWindow()
    w.set_topology(demo_topology(with_return=True), path=None)
    d = w.open_transient()
    try:
        s = d.setup
        s.delay.setValue(75)
        s.ohm.setValue(25)
        s.replay.setChecked(True)
        s.fine.setChecked(True)
        d.jsurf_max.setValue(17)
        d.subject.setCurrentText("Video demo • via transition")
        assert d.engine.currentText() == FDTD and s.currentIndex() == 1
        assert d.view.video_style and d.view.plane == "L2 outer"
        assert (d.view.jsurf_max, d.view.edge_max) == (59, 500)
        assert s.mode.currentData() == 0 and d.apply.isHidden()
        for count, mode in ((0, 0), (1, "across"), (4, 4)):
            s.mode.setCurrentIndex(s.mode.findData(mode))
            job = s.job(d.topo, d.via.currentData(), d.engine.currentText(), None)
            wanted = video_experiment(return_count=count)
            assert job.t == wanted.t and job.probes == wanted.probes
            assert job.topo.block("Top").p("length_mm") == job.t.x_mm
            assert not job.fine and not job.replay
            assert job.duration_s == pytest.approx(wanted.duration_s, abs=1e-18)
            assert job.dt_s == pytest.approx(wanted.dt_s, abs=1e-18)
            assert job.load == wanted.load
            assert job.source.kind == wanted.source.kind
            for key in ("rise_s", "fall_s", "width_s", "delay_s", "high_v", "low_v", "source_ohm"):
                assert getattr(job.source, key) == pytest.approx(getattr(wanted.source, key), abs=1e-18)
        d.subject.setCurrentIndex(0)
        assert s.delay.value() == 75 and s.ohm.value() == 25
        assert s.replay.isChecked() and s.fine.isChecked()
        assert not d.view.video_style and d.jsurf_max.value() == 17
        assert s.geometry_data()[0].stitches == ((15., 8.7),)
        assert w.topo.to_json() == demo_topology(with_return=True).to_json()
    finally:
        d.reject()
        w.close()


def test_video_band_thresholds_and_saturation():
    from fysa.viewer.transient_field import _band_pixels

    u, v = np.array([0., 1., 2.]), np.array([0., 1.])
    levels = np.array([[0., .5, 1.], [0., 1., 2.]])
    pixels = _band_pixels(u, v, levels, 11, 3)
    np.testing.assert_array_equal(pixels[0], [*range(10), 9])
    assert pixels[1, 5] == 7 and pixels[2, 5] == 9 and pixels[2, -1] == 9


def test_video_preset_keeps_both_animated_views_in_sync(dialog, monkeypatch):
    from fysa.solver3d.transient import FieldMovie
    from fysa.solver3d.transient_validation import Comparison
    from fysa.transient_run import Result
    from fysa.viewer.transient_field import DUAL

    d = dialog
    d.subject.setCurrentIndex(d.subject.findData("video"))
    for n in (0, 4):
        d.setup.mode.setCurrentIndex(d.setup.mode.findData(n))
        d.ran = d.setup.job(d.topo, "V1", FDTD, None)
        times = np.linspace(0., d.ran.duration_s, 3)
        x, y, z = np.array([.1, 7., 13.9]), np.array([.1, 2., 3.9]), np.array([.05, .6, 1.15])
        e = np.zeros((3, 3, 3, 3, 3))
        h = np.zeros_like(e)
        e[1, 1, :, :, 2] = 300 if not n else 15
        h[1, 2, :, :, 0] = 40
        probes = {"Planes 1": np.array([0., .01, 0.])}
        movie = FieldMovie(times, x, y, z, e, h, probes)
        d._on_done(Result(times, probes, {}, [], movie=movie))
        d._seek(times[1])
        if not n:
            assert not d.view.grab().isNull()
            d.pin.click()
    assert not d.reference.isHidden()
    for view, peak in ((d.reference, 300), (d.view, 15)):
        assert view.field == DUAL and view.plane == "L2 outer"
        assert view.video_style and (view.jsurf_max, view.edge_max) == (59, 500)
        assert not view.grab().isNull()
        assert view._current_peak == 40 and view._edge_peaks[view.frame] == peak
        assert view._ux.x() < 0 < view._ux.y()
    d.video_style.click()
    assert not d.view.video_style and not d.reference.video_style
    assert d.view.movie is movie and d.view.frame == 1
    assert d.validate.isVisible() and d.validate.isEnabled()
    monkeypatch.setattr("fysa.viewer.transient_dialog.check_video",
                        lambda **kwargs: Comparison("Independent check"))
    d.validate.click()
    assert d.runner.wait(10)
    assert d.tabs.currentIndex() == 3 and d.notes.toPlainText().startswith("Independent check")
    assert d.view.movie is movie and d.reference.movie is not None
    d.setup.delay.setValue(10)
    assert d.validate.isHidden()


def _mouse(view, kind, at, button="LeftButton", *, held=None, mods="NoModifier"):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    b = getattr(Qt.MouseButton, button)
    down = Qt.MouseButton.NoButton if kind == "MouseButtonRelease" or held is False else b
    event = QMouseEvent(getattr(QEvent.Type, kind), at, view.mapToGlobal(at), b, down,
                        getattr(Qt.KeyboardModifier, mods))
    QApplication.sendEvent(view, event)


def _drag(view, a, b, button="LeftButton", mods="NoModifier"):
    from PySide6.QtCore import QPointF

    _mouse(view, "MouseButtonPress", a, button, mods=mods)
    for i in (1, 2):
        _mouse(view, "MouseMove", QPointF(a + (b - a) * (i / 2)), button, mods=mods)
    _mouse(view, "MouseButtonRelease", b, button, mods=mods)


def _spot(view, i=0):
    from PySide6.QtCore import QPointF

    view.grab()
    return view._xy.map(QPointF(*list(view.probes.values())[i]))


def test_probes_are_added_selected_moved_and_removed(app, dialog):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    d, view, probes = dialog, dialog.view, dialog.setup.probes
    assert probes.points() == ((21.0, 7.5),) and not probes.remove_button.isEnabled()
    # A double-click on a probe selects it, and does not put a second on top.
    at = _spot(view)
    for kind in ("MouseButtonPress", "MouseButtonRelease", "MouseButtonDblClick",
                 "MouseButtonRelease"):
        _mouse(view, kind, at)
    assert len(probes.points()) == 1
    assert probes.rows() == [0] and view.selected == {0} and d.setup.currentIndex() == 2

    empty = view._xy.map(QPointF(6.0, 11.0))
    _mouse(view, "MouseButtonDblClick", empty)
    assert probes.points()[1] == pytest.approx((6.0, 11.0), abs=0.01)
    assert list(view.probes) == ["P1", "P2"] and probes.rows() == [1]

    target = view._xy.map(QPointF(9.0, 3.0))
    pose = view.angle, view.elevation, view.pan
    _drag(view, _spot(view, 1), target)
    assert probes.points()[1] == pytest.approx((9.0, 3.0), abs=0.05)
    assert (view.angle, view.elevation, view.pan) == pose
    assert d.setup.probe_points()["P2"] == probes.points()[1]

    # Off the probes a click clears the selection.
    _mouse(view, "MouseButtonPress", empty)
    _mouse(view, "MouseButtonRelease", empty)
    assert not probes.rows() and not view.selected

    probes.add_button.click()
    assert len(probes.points()) == 3 and len(set(probes.points())) == 3
    probes.select([0, 2])
    assert view.selected == {0, 2}
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert probes.points() == (pytest.approx((9.0, 3.0), abs=0.05),)
    assert list(view.probes) == ["P1"]
    probes.select([0])
    probes.table.setFocus()
    QTest.keyClick(probes.table, Qt.Key.Key_Delete)
    assert probes.points() == () and not d.setup.probe_points()
    probes.reset_button.click()
    assert probes.points() == ((21.0, 7.5),)


def test_probe_position_is_typed_in_the_list(app, dialog):
    from PySide6.QtWidgets import QDoubleSpinBox

    probes = dialog.setup.probes
    dialog.setup.setCurrentIndex(2)
    probes.set_points([(20.98178, 7.493492)])
    delegate, index = probes.table.itemDelegate(), probes.table.model().index(0, 0)
    editor = delegate.createEditor(probes.table, None, index)
    assert isinstance(editor, QDoubleSpinBox) and editor.maximum() == 30.0
    delegate.setEditorData(editor, index)
    delegate.setModelData(editor, probes.table.model(), index)
    assert probes.points() == ((20.98178, 7.493492),)      # unchanged, not rounded
    editor.setValue(12.5)
    delegate.setModelData(editor, probes.table.model(), index)
    assert probes.points() == ((12.5, 7.493492),)
    assert dialog.view.probes["P1"] == (12.5, 7.493492)


def test_probe_menu_removes_the_probe_under_the_cursor(app, dialog):
    from PySide6.QtWidgets import QMenu

    view = dialog.view
    at = _spot(view)
    _mouse(view, "MouseButtonPress", at, "RightButton")
    _mouse(view, "MouseButtonRelease", at, "RightButton")
    menu = view.findChild(QMenu)
    assert [a.text() for a in menu.actions()] == ["Remove P1"]
    menu.actions()[0].trigger()
    menu.hide()
    assert dialog.setup.probes.points() == ()


def test_field_view_moves_as_the_3d_board(app, dialog):
    import math

    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    view = dialog.view
    a, d = QPointF(150, 120), QPointF(40, 24)

    def pose():
        return view.angle, view.elevation, view.zoom

    # Drag pans, with either button.
    for button in ("LeftButton", "RightButton"):
        home, before = pose(), view._project(3, 4, 0.5)
        _drag(view, a, a + d, button)
        moved = view._project(3, 4, 0.5) - before
        assert pose() == home
        assert (moved.x(), moved.y()) == pytest.approx((d.x(), d.y()))
        assert dialog.reference.pan == view.pan

    # Shift + drag orbits at the board's rate, about the point under the cursor.
    view.home()
    view.grab()
    at = view._project(20, 5, view.t.length_mm)
    _drag(view, at, at + d, mods="ShiftModifier")
    assert math.degrees(view.angle) == pytest.approx(math.degrees(-0.36) - d.x() / 4)
    assert math.degrees(view.elevation) == pytest.approx(math.degrees(0.62) + d.y() / 4)
    held = view._project(20, 5, view.t.length_mm)
    assert (held.x(), held.y()) == pytest.approx((at.x(), at.y()), abs=1e-6)

    # The wheel zooms 1.2x a click about the cursor, as does the middle button.
    view.home()
    view.grab()
    at = view._xy.map(QPointF(25, 4))
    wheel = QWheelEvent(at, view.mapToGlobal(at), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view, wheel)
    assert view.zoom == pytest.approx(1.2)
    held = view._xy.map(QPointF(25, 4))
    assert (held.x(), held.y()) == pytest.approx((at.x(), at.y()))
    _drag(view, at, at - QPointF(0, 150), "MiddleButton")
    assert view.zoom == pytest.approx(2.4)
    held = view._xy.map(QPointF(25, 4))
    assert (held.x(), held.y()) == pytest.approx((at.x(), at.y()))


def test_probe_cannot_be_dragged_over_a_result(app, dialog):
    from types import SimpleNamespace

    from PySide6.QtCore import QPointF

    view, at = dialog.view, _spot(dialog.view)
    x, y, z = view._axes()
    view.movie = SimpleNamespace(x_mm=x, y_mm=y, z_mm=z)
    try:
        _drag(view, at, at + QPointF(40, 0))
        assert dialog.setup.probes.rows() == [0]
        assert dialog.setup.probes.points() == ((21.0, 7.5),)
    finally:
        view.movie = None


def test_step_buttons_draw_their_arrows(app, dialog):
    for button in (dialog.prev, dialog.next):
        assert not button.text() and button.accessibleName() == button.toolTip()
    dialog.timeline.setEnabled(True)
    left, right = dialog.prev.grab().toImage(), dialog.next.grab().toImage()
    assert left != right and left.height() == dialog.play.grab().toImage().height()


@pytest.mark.parametrize("style", ["Uniform", "Proportional", "Square root", "Hidden"])
def test_arrow_lengths(app, style):
    from PySide6.QtCore import QPointF

    from fysa.viewer.transient_field import FieldView

    class Lines:
        def __init__(self):
            self.drawn = []

        def setPen(self, pen):  # noqa: N802
            pass

        def drawLine(self, a, b):  # noqa: N802
            self.drawn.append(float(np.hypot(b.x() - a.x(), b.y() - a.y())))

    view, p = FieldView(), Lines()
    view.arrows, view._k = style, 10.0
    u = v = np.array([0.0, 1.0])
    # Along x, at 1, 1/4, 1/25 and 1/1000 of the scale.
    data = np.array([[1.0, 0.25], [0.04, 0.001]])
    vectors = np.stack((data, np.zeros_like(data), np.zeros_like(data)), -1)
    view._draw_arrows(p, vectors, data, 1.0, u, v, QPointF(), QPointF(10, 0), QPointF(0, 10),
                      (0, 1))
    shafts = p.drawn[::3]
    assert shafts == pytest.approx({
        "Uniform": [12, 12], "Proportional": [20, 5], "Square root": [14, 7, 2.8], "Hidden": [],
    }[style])


def test_coupon_copper_is_flat_and_to_scale(app, dialog):
    import math

    from PySide6.QtCore import QPointF

    view, t = dialog.view, dialog.view.t
    # From above, the feed is the trace's width and the pad its diameter.
    view.set_pose(0.0, math.pi / 2, 1.0)
    view._set_projection()
    track = view._track(0.0, t.x_mm, t.length_mm)
    assert track.boundingRect().height() == pytest.approx(t.pad_mm * view._k, rel=0.01)
    centre = view._project(4.0, t.y_mm, t.length_mm)
    for off, inside in ((0.45, True), (0.55, False)):
        edge = QPointF(0, off * t.trace_mm * view._k)
        assert track.contains(centre + edge) is track.contains(centre - edge) is inside
    # The end is square: nothing is drawn past the edge of the coupon.
    assert track.boundingRect().left() == pytest.approx(
        view._project(0.0, t.y_mm, t.length_mm).x())
    # Edge on, it has no thickness.
    view.set_pose(-0.36, 0.0, 1.0)
    view._set_projection()
    assert view._track(0.0, t.x_mm, t.length_mm).boundingRect().height() < 1e-6
    # The via is a round barrel of the drill's diameter.
    assert view._disc(t.x_mm, t.y_mm, 0.0, t.drill_mm / 2).boundingRect().width() == (
        pytest.approx(t.drill_mm * view._k, rel=0.01))
    for elevation in (-math.pi / 2, -0.6, 0.0, 0.6, math.pi / 2):
        view.set_pose(-0.36, elevation, 1.0)
        assert not view.grab().isNull()
