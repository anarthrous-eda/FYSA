"""Shared transient simulator. Only Apply edits the SI Lab circuit."""

from __future__ import annotations

from dataclasses import asdict
from functools import partial
from threading import Event
from typing import Any

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.transient import Transition, demo_topology, from_block
from fysa.solver3d.transient_validation import Comparison, check_video, matches_preset
from fysa.transient_run import (
    CIRCUIT,
    COMPARE,
    CUT,
    FDTD,
    OPEN,
    PLANES,
    Result,
    run_experiment,
    video_experiment,
)
from fysa.viewer.plain_text import plain
from fysa.viewer.sim_worker import BackgroundRun
from fysa.viewer.transient_field import ARROW_LENGTHS, COMBINED, DUAL, FIELD_UNITS, FieldView
from fysa.viewer.transient_plot import TransientPlot
from fysa.viewer.transient_setup import Setup, _coords, choice, hint, number, row

_DEMO_COUNTS = {"demo": 0, "demo-return": 1, "demo-four": 4}


def _extract_board(board, project, copper, names, *, progress):
    from fysa.viewer.board_extraction import _extract

    return _extract(
        board=board, project=project, nets=names, copper=copper, split_all=True, progress=progress
    )


def _slider(value, low=0, high=100):
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(low, high)
    slider.setValue(value)
    return slider


class StepButton(QPushButton):
    """A drawn arrow and bar. As text, Windows takes the arrow from a small bitmap font."""

    def __init__(self, name, direction):
        super().__init__()
        self.direction = direction
        self.setToolTip(plain(name))
        self.setAccessibleName(name)
        self.setFixedWidth(44)

    def sizeHint(self):  # noqa: N802
        # As tall as the Play button beside it, which has text.
        size = super().sizeHint()
        return QSize(44, max(size.height(), QPushButton("Play").sizeHint().height()))

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        group = QPalette.ColorGroup.Normal if self.isEnabled() else QPalette.ColorGroup.Disabled
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(group, QPalette.ColorRole.ButtonText))
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(self.direction, 1)
        p.drawPolygon(QPolygonF([QPointF(-5, -5.5), QPointF(3.5, 0), QPointF(-5, 5.5)]))
        p.drawRect(QRectF(3.5, -5.5, 2, 11))
        p.end()


class TransientDialog(QDialog):
    def __init__(self, parent: Any = None, *, board_mode=False):
        super().__init__(parent)
        self.setWindowTitle("Transient Simulator")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1270, 850)
        self.runner = BackgroundRun(self)
        self.owner: Any = parent
        self.board_mode = board_mode
        self.board = parent.board if board_mode else None
        self.stop = Event()
        self.topo = None
        self.output: Result | None = None
        self.ran = None
        self._restore_video = []
        self._close_after = False
        self._updating = True
        self._times = np.array([])
        self.timer = QTimer(self)
        self.timer.setInterval(38)
        self.timer.timeout.connect(self._tick)
        layout = QVBoxLayout(self)
        self.subject = QComboBox()
        self.subject.setMinimumContentsLength(14)
        self.subject.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        if self.board is not None:
            selected = parent.selection_names()
            if not selected and parent.trace_panel.segments:
                selected = [parent.trace_panel.segments[0].net]
            if selected:
                self.subject.addItem("Selection • " + ", ".join(selected), selected)
            for net in sorted(self.board.nets):
                if self.board.net_role(net) == "signal":
                    self.subject.addItem(net, [net])
        elif parent is not None and not board_mode and parent.topo.blocks:
            self.subject.addItem(parent.topo.name or "Current circuit", "circuit")
        self.subject.addItem("Demo • no return via", "demo")
        self.subject.addItem("Demo • one return via", "demo-return")
        self.subject.addItem("Demo • four return vias", "demo-four")
        self.subject.addItem("Video demo • via transition", "video")
        self.via = QComboBox()
        self.engine = QComboBox()
        self.run_button = QPushButton("Run transient")
        self.run_button.setMinimumWidth(112)
        self.run_button.setObjectName("transientRun")
        self.run_button.setStyleSheet(
            "QPushButton#transientRun {background:#116960;color:white;"
            "font-weight:600;border-radius:4px;padding:7px 14px;}"
        )
        self.run_button.clicked.connect(self._start_or_stop)
        self.run_button.setDefault(True)
        self.engine.setToolTip(
            "What Run transient calculates. The settings on the left change to suit. "
            "Choose a 3D fields solver to see the electric field and surface current."
        )
        self.source_bar = QWidget()
        sources = QHBoxLayout(self.source_bar)
        sources.setContentsMargins(0, 0, 0, 0)
        for name, combo in (("Circuit", self.subject), ("Via", self.via), ("Solver", self.engine)):
            if sources.count():
                sources.addSpacing(12)
            label = QLabel(name)
            label.setBuddy(combo)
            sources.addWidget(label)
            # Only the lists stretch, so each name stays beside its own list.
            sources.addWidget(combo, 1)
        sources.addSpacing(6)
        actions = QHBoxLayout()
        actions.addWidget(self.source_bar, 1)
        actions.addWidget(self.run_button)
        layout.addLayout(actions)
        self.sidebar = QWidget()
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(0, 0, 0, 0)
        self.setup = Setup()
        side.addWidget(self.setup)
        self.apply = QPushButton("Apply via to SI Lab")
        self.apply.clicked.connect(self._apply)
        side.addWidget(self.apply)
        self.validate = QPushButton("Check against openEMS")
        self.validate.setToolTip(
            "Run the same pulse in openEMS and compare the recorded peaks. "
            "Use the video preset with None, 1 via (+Y) or 4 vias at 1.2 mm. "
            "Either mesh is supported."
        )
        self.validate.clicked.connect(self._validate_video)
        self.validate.hide()
        side.addWidget(self.validate)
        self.sidebar.setMinimumWidth(255)
        self.sidebar.setMaximumWidth(430)
        self.tabs = QTabWidget()
        self.view = FieldView()
        self.reference = FieldView()
        self.reference.hide()
        self.reference.locked = self.view.locked
        self.reference.pose_changed.connect(self.view.set_pose)
        self.view.pose_changed.connect(self.reference.set_pose)
        self.pin = QCheckBox("Pin A")
        self.pin.setToolTip(
            "Keep this run on the left for the next simulation. "
            "Use the same solver and time settings for linked playback."
        )
        self.pin.toggled.connect(self._pin)
        self.baseline = None
        field_tab = QWidget()
        field_box = QVBoxLayout(field_tab)
        field_box.setContentsMargins(4, 4, 4, 4)
        self.channel = choice(list(FIELD_UNITS)[:-1])
        self.channel.setToolTip(
            "E + surface current shows mid-plane electric field in colour "
            "and return current direction on the selected face.\n"
            "Jsurf + E field colours the selected face by sheet current (A/m) and the "
            "edges between the two planes by electric field (V/m). Built-in solver only."
        )
        self.section = choice(
            ["XY + XZ", "XY", "XZ", "YZ", "L2 outer", "L2 inner", "L3 inner", "L3 outer"]
        )
        self.arrows = choice(ARROW_LENGTHS)
        self.arrows.setToolTip(
            "The length of the arrows. Uniform shows direction alone, Proportional follows "
            "the magnitude and Square root brings out the weaker arrows. Gain lengthens them."
        )
        self.cut = _slider(50)
        self.gain = _slider(0, -30, 40)
        self.explode = _slider(10, 2, 35)
        self.alpha = _slider(90, 0, 100)
        self.overlay = QCheckBox("Copper")
        self.overlay.setChecked(True)
        self.lock_scale = QCheckBox("Lock scale")
        self.lock_scale.setToolTip("Keep each field’s colour range across runs for A/B comparisons")
        self.lock_scale.toggled.connect(self._lock)
        self.home = QPushButton("Reset view")
        self.home.clicked.connect(self.view.home)
        self.slice_options = row(
            QLabel("Arrows"),
            self.arrows,
            QLabel("Slice"),
            self.cut,
            QLabel("Gain"),
            self.gain,
        )
        self.jsurf_max = number(0, "A/m", digits=2)
        self.edge_max = number(0, "V/m", digits=2)
        for box, name, step in (
            (self.jsurf_max, "Sheet current on the selected face", 1),
            (self.edge_max, "Electric field at the plane edges", 10),
        ):
            box.setSpecialValueText("Auto")
            box.setSingleStep(step)
            box.setToolTip(plain(
                name + ". Set the top of the colour scale for both runs. "
                "Choose zero for automatic scaling. Higher values use the last colour."
            ))
            box.valueChanged.connect(self._display)
        j_label, e_label = QLabel("Jsurf max"), QLabel("E max")
        j_label.setBuddy(self.jsurf_max)
        e_label.setBuddy(self.edge_max)
        self.video_style = QCheckBox("Video style")
        self.video_style.setToolTip(
            "Use ten colour bands, a light background and a low viewing angle. "
            "Only the presentation changes."
        )
        self.video_style.toggled.connect(self._display)
        self.dual_options = row(j_label, self.jsurf_max, e_label, self.edge_max, self.video_style)
        self.dual_options.layout().setStretch(1, 1)
        self.dual_options.layout().setStretch(3, 1)
        self.dual_options.hide()
        self.field_bar = row(self.channel, self.section, self.slice_options, self.dual_options)
        self.field_bar.layout().setStretch(2, 1)
        self.field_bar.layout().setStretch(3, 1)
        field_box.addWidget(self.field_bar)
        field_box.addWidget(row(self.reference, self.view), 1)
        field_box.addWidget(
            row(
                self.pin,
                self.overlay,
                self.lock_scale,
                QLabel("Z scale"),
                self.explode,
                QLabel("Opacity"),
                self.alpha,
                self.home,
            )
        )
        self.tabs.addTab(field_tab, "Field view")
        self.sweep = TransientPlot()
        self.mode_view = FieldView()
        self.mode_view.explode = 0.35
        self.mode_view.home_pose = (0.0, 1.24)
        self.mode_view.home()
        self.mode_view.geometry_on = True
        self.tabs.addTab(self.mode_view, "Impedance")
        self.sweep.cursorMoved.connect(self._frequency)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.cellDoubleClicked.connect(self._take_case)
        compare_tab = QWidget()
        box = QVBoxLayout(compare_tab)
        box.addWidget(
            hint(
                "Peak and RMS use the worst plane probe. All variants use the same "
                "via current. Double-click a row to load that geometry and run it."
            )
        )
        box.addWidget(self.table)
        self.tabs.addTab(compare_tab, "Return paths")
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.tabs.addTab(self.notes, "Measurements && model")
        self.plot = TransientPlot()
        self.plot.cursorMoved.connect(self._seek)
        self.play = QPushButton("Play")
        self.play.clicked.connect(self._toggle)
        self.prev = StepButton("Previous frame", -1)
        self.next = StepButton("Next frame", 1)
        self.prev.clicked.connect(lambda: self._step(-1))
        self.next.clicked.connect(lambda: self._step(1))
        self.scale = _slider(0)
        self.scale.valueChanged.connect(self._frame)
        self.scale.sliderPressed.connect(self._pause)
        self.clock = QLabel("0 ps")
        self.clock.setMinimumWidth(90)
        self.loop = QCheckBox("Loop")
        self.loop.setChecked(True)
        self.timeline = row(self.prev, self.play, self.next, self.scale, self.clock, self.loop)
        bottom = QWidget()
        bottom_box = QVBoxLayout(bottom)
        bottom_box.setContentsMargins(0, 0, 0, 0)
        bottom_box.addWidget(self.timeline)
        bottom_box.addWidget(self.plot, 1)
        self.results = QSplitter(Qt.Orientation.Vertical)
        self.results.addWidget(self.tabs)
        self.scopes = QStackedWidget()
        self.scopes.addWidget(bottom)
        self.scopes.addWidget(self.sweep)
        self.tabs.currentChanged.connect(self._tab)
        self.results.addWidget(self.scopes)
        self.results.setSizes([440, 270])
        self.results.setChildrenCollapsible(False)
        content = QSplitter()
        content.addWidget(self.sidebar)
        content.addWidget(self.results)
        content.setChildrenCollapsible(False)
        content.setSizes([320, 930])
        layout.addWidget(content, 1)
        self.status = hint("")
        layout.addWidget(self.status)
        self.subject.currentIndexChanged.connect(self._select)
        self.via.currentIndexChanged.connect(self._select_via)
        self.engine.currentIndexChanged.connect(self._changed)
        self.setup.edited.connect(self._changed)
        self.view.probe.connect(self._add_probe)
        self.view.stitch.connect(self._move_stitch)
        self.view.probe_picked.connect(self._pick_probe)
        self.view.probe_moved.connect(self._move_probe)
        self.view.probe_removed.connect(self._remove_probes)
        self.setup.probes.selected.connect(self.view.select_probes)
        for slider in (self.gain, self.explode, self.alpha, self.cut):
            slider.valueChanged.connect(self._display)
        self.overlay.toggled.connect(self._display)
        self.channel.currentIndexChanged.connect(self._display)
        self.section.currentIndexChanged.connect(self._display)
        self.arrows.currentIndexChanged.connect(self._display)
        for btn in self.findChildren(QPushButton):
            if btn != self.run_button:
                btn.setAutoDefault(False)
        self._updating = False
        self._select()

    def _select(self):
        self._pause()
        self._clear()
        self.topo = None
        value = self.subject.currentData()
        if self._restore_video:
            self.pin.setChecked(False)
            for restore in self._restore_video:
                restore()
            self._restore_video.clear()
        if value == "video":
            self._video_job = video_experiment()
            self._use_topology(self._video_job.topo)
        elif isinstance(value, str) and value in _DEMO_COUNTS:
            self._use_topology(demo_topology(return_count=_DEMO_COUNTS[value]))
        elif value == "circuit":
            self._use_topology(self.owner.topo.copy())
        else:
            self.stop.clear()
            self._busy(True)
            self.status.setText("Extracting the selected route…")
            self.runner.start(
                _extract_board,
                board=self.board,
                project=self.owner.project,
                copper=self.owner.copper,
                names=value,
            )

    def _use_topology(self, topo):
        self._updating = True
        self.topo = topo
        self.via.clear()
        self.setup.driver.clear()
        self.setup.driver.addItem("Main drivers", "")
        picked = (
            self.owner.scene.selected_block_ids() if self.subject.currentData() == "circuit" else []
        )
        for b in topo.blocks:
            if b.type == "driver":
                self.setup.driver.addItem(b.id, b.id)
            if b.type == "via" and not b.is_diff:
                xy = b.origin.get("via")
                detail = f"  ({xy[0]:.2f}, {xy[1]:.2f})" if xy else ""
                self.via.addItem(b.id + detail, b.id)
                if b.id in picked:
                    self.via.setCurrentIndex(self.via.count() - 1)
        if not self.via.count():
            self.via.addItem("No single via", "")
        self.via.setEnabled(bool(self.via.currentData()))
        self._updating = False
        self._select_via()

    def _select_via(self):
        if self._updating or self.topo is None:
            return
        self._updating = True
        self.pin.setChecked(False)
        bid = self.via.currentData()
        self.engine.clear()
        self.engine.addItem(CIRCUIT)
        issue = ""
        t = None
        is_board = isinstance(self.subject.currentData(), list)
        if bid:
            b = self.topo.block(bid)
            try:
                t = from_block(b)
                t.validate()
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                issue = str(exc)
                t = None
            if t:
                self.setup.set_transition(t, fixed_refs=bool(b.origin.get("via")))
                self.engine.addItems([PLANES, COMPARE, FDTD, OPEN])
                self.setup.finite.setChecked(not (b.p("stub_a_mm") or b.p("stub_b_mm")))
                self.engine.setCurrentText(PLANES)
            if is_board and b.origin.get("via"):
                self.engine.addItem(CUT)
        self._has_via = t is not None
        if not t:
            self.setup.finite.setChecked(False)
        self.apply.setVisible(bool(t and self.subject.currentData() == "circuit"))
        subject = self.subject.currentData()
        if subject == "video":
            self._video_preset()
        elif isinstance(subject, str) and subject in _DEMO_COUNTS:
            self.setup.source.setCurrentIndex(0)
            self.setup.high.setValue(2.0)
            self.setup.duration.setValue(1.0)
            self.setup.delay.setValue(50.0)
            self.setup.rise.setValue(40.0)
            self.setup.fall.setValue(40.0)
            self.setup.pulse_width.setValue(100.0)
            self.setup.dt.setValue(2.0)
            self.setup.override.setChecked(False)
        elif not t:
            self.setup.duration.setValue(10.0)
            self.setup.dt.setValue(5.0)
        self._updating = False
        self._changed()
        if issue:
            self.status.setText(f"{issue}   Circuit probes are available.")
        self.run_button.setEnabled(True)

    def _video_preset(self):
        """Apply the complete editable preset even after a different solver or circuit."""
        job = self._video_job
        s = self.setup
        self.engine.setCurrentText(job.engine)
        # A visit to the demonstration must not replace the user's drive or
        # display limits when they go back to their circuit or board.
        for combo, index in ((s.source, s.source.findData(job.source.kind)), (s, 1)):
            self._restore_video.append(partial(combo.setCurrentIndex, combo.currentIndex()))
            combo.setCurrentIndex(index)
        for spin, value in (
            (s.low, job.source.low_v), (s.high, job.source.high_v),
            (s.delay, job.source.delay_s * 1e12), (s.rise, job.source.rise_s * 1e12),
            (s.fall, job.source.fall_s * 1e12), (s.pulse_width, job.source.width_s * 1e12),
            (s.ohm, job.source.source_ohm), (s.load, job.load),
            (s.duration, job.duration_s * 1e9), (s.dt, job.dt_s * 1e12), (s.radius, job.radius),
            (self.explode, 14), (self.alpha, 88),
            (self.jsurf_max, 59), (self.edge_max, 500),
        ):
            self._restore_video.append(partial(spin.setValue, spin.value()))
            spin.setValue(value)
        for check, on in (
            (s.override, False), (s.replay, False), (s.fine, job.fine),
            (self.overlay, True), (self.lock_scale, False), (self.video_style, True),
        ):
            self._restore_video.append(partial(check.setChecked, check.isChecked()))
            check.setChecked(on)
        s.mode.setCurrentIndex(s.mode.findData(0))
        self._restore_video.append(partial(
            self._preview_field, self.channel.currentText(), self.section.currentText()
        ))
        self._preview_field(DUAL, "L2 outer")

    def _preview_field(self, field, plane):
        with QSignalBlocker(self.channel):
            self.channel.clear()
            self.channel.addItems(
                ["Plane voltage"] if field == "Plane voltage" else list(FIELD_UNITS)[:-1]
            )
            self.channel.setCurrentText(field)
        self.section.setCurrentText(plane)
        self.view.field = field
        self.view.plane = plane
        self.slice_options.setVisible(field != DUAL)
        self.dual_options.setVisible(field == DUAL)
        self._display()
        self.view.home()

    def _changed(self):
        if self._updating or self.topo is None:
            return
        self._pause()
        self._clear()
        engine = self.engine.currentText()
        self.setup.configure(engine, self._has_via)
        if self._has_via and engine != CUT:
            self.tabs.setTabVisible(0, True)
            self.tabs.setCurrentIndex(0)
            try:
                t = self.setup.geometry_data()[0]
                points = self.setup.probe_points()
                t.validate()
                self.view.editable = (
                    len(self.setup.probes.points()) if self.setup.isTabEnabled(2) else 0
                )
                self.view.set_data(t, points)
            except (ValueError, TypeError) as exc:
                self.status.setText(str(exc))
                return
            self.status.setText(
                f"{t.label}   •   {t.ref_a} / {t.ref_b}   •   "
                f"{len(t.stitches)} return via{'s' if len(t.stitches) != 1 else ''}   •   "
                f"{len(t.caps)} capacitor{'s' if len(t.caps) != 1 else ''}"
            )
        else:
            self.tabs.setTabVisible(0, False)
            self.tabs.setCurrentIndex(3)
            self.status.setText(
                "Circuit probes are available on this route."
                if engine == CIRCUIT
                else "The board cutout uses the unedited copper and a Gaussian drive."
            )
        self.notes.setPlainText(
            self.topo.notes or "Run to see receiver measurements and assumptions."
        )
        self.run_button.setEnabled(True)

    def _tab(self, index):
        self.scopes.setCurrentIndex(int(index == 1))
        if index != 0:
            self._pause()

    def _pin(self, keep):
        if keep and self.output is not None and self.ran is not None:
            self.baseline = self.output
            self._baseline_engine = self.ran.engine
            self.reference.set_data(
                self.ran.t,
                self.ran.probes,
                movie=self.output.movie,
                cavity=self.output.cavity,
                model=self.output.model,
            )
            self._locked_before_pin = self.lock_scale.isChecked()
            self.lock_scale.setChecked(True)
            self.lock_scale.setEnabled(False)
            self.status.setText(
                "A pinned. Change the return path and run again with the same time settings."
            )
        elif self.baseline is not None:
            self.baseline = None
            self.reference.hide()
            self.reference.set_data(Transition(), {})
            self.view.caption = ""
            self.lock_scale.setEnabled(True)
            self.lock_scale.setChecked(self._locked_before_pin)
            self.view.update()
            if self.output is not None:
                self.plot.set_curves(self.output.time, self.output.volts, self.output.amps)
                self._frame(self.scale.value())
            self.status.setText("Reference released.")
            self.pin.setEnabled(self.output is not None)

    def _pair(self, result):
        a = self.baseline
        if a is None or self.ran is None:
            return

        def matches(first, second):
            return first.shape == second.shape and np.allclose(first, second, rtol=1e-7, atol=1e-16)

        # The mesh of a 3D run follows its geometry, and its time step the mesh. Two
        # runs over the same duration are linked by time instead.
        fields = a.movie is not None and result.movie is not None
        if (
            self.ran.engine != self._baseline_engine
            or (a.movie is None) != (result.movie is None)
            or (a.cavity is None) != (result.cavity is None)
            or not (abs(a.time[-1] - result.time[-1]) < 0.01 * result.time[-1] if fields
                    else matches(a.time, result.time))
            or (
                a.cavity is not None
                and not matches(a.cavity.frame_time_s, result.cavity.frame_time_s)
            )
        ):
            return

        def label(tag, t):
            if result.model is not None:
                return f"{tag} · Board cutout    "
            n = len(t.stitches)
            return f"{tag} · {n} return{'s' if n != 1 else ''} · {len(t.caps)} caps    "

        self.reference.caption = label("A", self.reference.t)
        self.view.caption = label("B", self.view.t)
        self.reference.show()

        def group(first, second):
            return {
                f"{tag} · {key}": data[key]
                for key in dict.fromkeys([*first, *second])
                for tag, data in (("A", first), ("B", second))
                if key in data
            }

        volts, amps = ({k: np.interp(result.time, a.time, v) for k, v in data.items()}
                       if fields else data for data in (a.volts, a.amps))
        self.plot.set_curves(result.time, group(volts, result.volts), group(amps, result.amps))
        if result.movie is not None and "Planes 1" in a.volts and "Planes 1" in result.volts:
            # Isolate the millivolt-level cavity traces from the much larger drive.
            for key, button in self.plot.checks.items():
                button.setChecked(key.endswith(" · Planes 1"))

    def _lock(self, keep):
        self.view.lock_scale = keep
        if not keep:
            self.view.locked.clear()
        self.view.update()

    def _frequency(self, hz):
        from fysa.sim.transient_via import cavity_for
        from fysa.sim.transient_cavity import resonance_map

        if self.output is None or self.ran is None or self.output.cavity is None:
            return
        f = self.output.freq
        hz = float(np.clip(hz, f[0], f[-1]))
        _, _, z = resonance_map(cavity_for(self.ran.t), hz, f_max_hz=float(f[-1]))
        self.mode_view.transfer = np.abs(z)
        self.mode_view.field = f"Plane |Z| at {hz * 1e-6:.2f} MHz"
        self.mode_view.update()
        self.sweep.set_cursor(hz)

    def _clear(self):
        self.validate.hide()
        self.pin.setEnabled(self.baseline is not None)
        self.reference.hide()
        self.view.caption = ""
        self.timeline.setEnabled(False)
        self.field_bar.setEnabled(False)
        self.tabs.setTabVisible(1, False)
        self.tabs.setTabVisible(2, False)
        if self.output is not None:
            self.plot.set_curves(np.array([]), {}, {})
            self.sweep.set_curves(np.array([]), {}, {})
            self.view.set_data(Transition(), {})
            self.mode_view.set_data(Transition(), {})
        self.output = self.ran = None
        self._times = np.array([])

    def _add_probe(self, x, y):
        if self.runner.busy or not self.setup.isTabEnabled(2):
            return
        self.setup.setCurrentIndex(2)
        self.setup.probes.add(x, y)

    def _pick_probe(self, i):
        if i >= 0 and not self.runner.busy:
            self.setup.setCurrentIndex(2)
        self.setup.probes.select([i] if i >= 0 else [])

    def _move_probe(self, i, x, y):
        if not self.runner.busy:
            self.setup.probes.move_probe(i, x, y)

    def _remove_probes(self, rows):
        if not self.runner.busy:
            self.setup.probes.remove(rows)

    def _move_stitch(self, i, x, y):
        if self.runner.busy:
            return
        points = list(self.view.t.stitches)
        points[i] = (x, y)
        self.setup.setCurrentIndex(1)
        with QSignalBlocker(self.setup):
            self.setup.mode.setCurrentIndex(self.setup.mode.findData(-2))
            self.setup.points.setPlainText(_coords(points))
        self._changed()

    def _apply(self):
        from fysa.prelayout.topology import Topology

        try:
            t = self.setup.geometry_data()[0]
            t.validate()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        bid = self.via.currentData()

        def edit(topo: Topology):
            b = topo.block(bid)
            b.origin["transition"] = asdict(t)
            b.params.update(
                definition="geometry",
                length_mm=t.length_mm,
                er=t.dk,
                drill_mm=t.drill_mm,
                antipad_mm=t.antipad_mm,
            )

        if self.owner.commit("Edit via transition", edit):
            self._select()
            self.status.setText(
                "Via geometry saved in the SI Lab circuit. "
                "Use the finite via option here to include its return path."
            )

    def _validate_video(self):
        if self.runner.busy or self.ran is None or self.output is None:
            return
        self._pause()
        self.stop.clear()
        self._busy(True)
        self.status.setText("Preparing the openEMS comparison…")
        self.runner.start(check_video, job=self.ran, movie=self.output.movie, stop=self.stop)

    def _start_or_stop(self):
        if self.runner.busy:
            self.stop.set()
            self.status.setText("Stopping…")
            return
        if not self.topo:
            return
        self._pause()
        try:
            job = self.setup.job(
                self.topo, self.via.currentData(), self.engine.currentText(), self.board
            )
        except (ValueError, KeyError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self.stop.clear()
        self._clear()
        self.ran = job
        self._busy(True)
        self.status.setText("Preparing transient simulation…")
        self.runner.start(run_experiment, job=job, stop=self.stop)

    def _busy(self, value):
        self.run_button.setText("Stop" if value else "Run transient")
        self.sidebar.setEnabled(not value)
        self.source_bar.setEnabled(not value)
        self.run_button.setEnabled(value or self.topo is not None)

    def _on_progress(self, text):
        if not self.stop.is_set():
            self.status.setText(text)

    def _on_failed(self, message):
        self.status.setText("Stopped." if self.stop.is_set() else message)

    def _on_finished(self):
        self._busy(False)
        if self._close_after:
            self.reject()

    def _on_done(self, result):
        if self.stop.is_set():
            self.status.setText("Stopped.")
            return
        if isinstance(result, Comparison):
            assert self.output is not None and self.topo is not None
            self.notes.setPlainText("\n\n".join([result.report, *self.output.notes, self.topo.notes]))
            self.tabs.setCurrentIndex(3)
            self.status.setText("openEMS check complete. Select Field view to resume playback.")
            return
        if not isinstance(result, Result):
            self._use_topology(result)
            return
        assert self.topo is not None and self.ran is not None
        self.output = result
        if self.subject.currentData() == "video" and self.ran.engine == FDTD:
            self.validate.setEnabled(matches_preset(self.ran))
            self.validate.show()
        self.plot.set_curves(result.time, result.volts, result.amps)
        self.notes.setPlainText("\n\n".join([*result.notes, self.topo.notes]))
        self.tabs.setTabVisible(1, result.freq is not None)
        self.tabs.setTabVisible(2, bool(result.cases))
        if result.freq is not None:
            self.sweep.set_curves(result.freq, result.sweep, {}, frequency=True)
            self.mode_view.set_data(self.ran.t, self.ran.probes, cavity=result.cavity)
            z = next(iter(result.sweep.values()))
            peaks = np.flatnonzero((z[1:-1] >= z[:-2]) & (z[1:-1] > z[2:])) + 1
            self._frequency(result.freq[peaks[np.argmax(z[peaks])] if len(peaks) else np.argmax(z)])
        if result.cases:
            ghz = min(1.0, self.ran.f_max * 1e-9)
            self.table.setColumnCount(8)
            self.table.setHorizontalHeaderLabels(
                [
                    "Case",
                    "Vias",
                    "Peak (mV)",
                    "RMS (mV)",
                    "Peak |Z| (Ω)",
                    "At (MHz)",
                    f"S11 dB @ {ghz:g} GHz",
                    f"S21 dB @ {ghz:g} GHz",
                ]
            )
            self.table.setRowCount(len(result.cases))
            for i, (case, m) in enumerate(zip(result.cases, result.metrics, strict=True)):
                values = [
                    case.name,
                    str(len(case.stitches_mm)),
                    *(
                        f"{v:.4g}"
                        for v in [
                            case.peak_v * 1000,
                            case.rms_v * 1000,
                            case.peak_ohm,
                            case.peak_hz * 1e-6,
                            *m,
                        ]
                    ),
                ]
                for j, val in enumerate(values):
                    self.table.setItem(i, j, QTableWidgetItem(val))
        self._times = result.movie.times_s if result.movie is not None else result.time
        if result.cavity is not None:
            self._times = result.cavity.frame_time_s
        if result.cavity is not None or result.movie is not None:
            self.view.set_data(
                self.ran.t,
                self.ran.probes,
                movie=result.movie,
                cavity=result.cavity,
                model=result.model,
            )
            self.pin.setEnabled(True)
            self._pair(result)
            self.tabs.setTabVisible(0, True)
            self.tabs.setCurrentIndex(2 if result.cases else 0)
            self.field_bar.setEnabled(True)
            self.channel.setEnabled(result.movie is not None)
            previous = self.channel.currentText()
            restore_video = (
                self.subject.currentData() == "video" and self.ran.engine == FDTD
                and self.channel.findText(DUAL) < 0
            )
            with QSignalBlocker(self.channel):
                self.channel.clear()
                fields = list(FIELD_UNITS)[:-1] if result.movie is not None else ["Plane voltage"]
                # Only the built-in solver guarantees samples at the four coupon edges.
                if self.ran.engine != FDTD and DUAL in fields:
                    fields.remove(DUAL)
                self.channel.addItems(fields)
                if restore_video:
                    self.channel.setCurrentText(DUAL)
                elif previous in fields:
                    self.channel.setCurrentText(previous)
            with QSignalBlocker(self.section):
                if restore_video:
                    self.section.setCurrentText("L2 outer")
                elif result.movie is None:
                    self.section.setCurrentText("XY")
                elif previous == "Plane voltage":
                    self.section.setCurrentText("XY + XZ")
            self._display()
        else:
            self.tabs.setCurrentIndex(3)
        self.timeline.setEnabled(True)
        self.scale.setRange(0, len(self._times) - 1)
        self._frame(0)
        self.status.setText(
            f"{len(result.time):,} samples   •   {len(result.volts)} voltage probes"
            f"   •   {len(result.amps)} current probes   •   "
            + (
                "Double-click a case to run it."
                if result.cases
                else "Drag the cursor to inspect a sample."
            )
        )
        if self.baseline is not None and self.reference.isHidden():
            self.status.setText("A is pinned. Choose the same solver and time settings to compare.")
        if result.movie is not None:
            self._toggle()
        elif result.cavity is not None:
            signal = next(iter(result.cavity.probes_v.values()))
            self._seek(result.time[np.argmax(abs(signal))])

    def _take_case(self, index, col):
        if self.output is None or self.ran is None or self.runner.busy:
            return
        case = self.output.cases[index]
        with QSignalBlocker(self.setup):
            if self.ran.t.ref_a == self.ran.t.ref_b:
                self.setup.mode.setCurrentIndex(self.setup.mode.findData(-2))
                self.setup.points.setPlainText(_coords(case.stitches_mm))
            else:
                self.setup.cap.setChecked(case.name == "Add capacitor")
                self.setup.ignore_caps.setChecked(
                    case.name == "No capacitors"
                    or (self.setup.ignore_caps.isChecked() and not self.ran.original.caps)
                )
            self.engine.setCurrentText(PLANES)
        self._changed()
        self._start_or_stop()

    def _display(self):
        v = self.view
        if self.output is not None:
            v.field = self.channel.currentText()
            on_face = v.field in ("Surface current", COMBINED, DUAL)
            if on_face and self.section.currentIndex() < 4:
                with QSignalBlocker(self.section):
                    face = "L2 inner" if v.field == COMBINED else "L2 outer"
                    self.section.setCurrentText(face)
            elif v.field == DUAL and self.sender() == self.channel:
                with QSignalBlocker(self.section):
                    self.section.setCurrentText("L2 outer")
            elif not on_face and self.sender() == self.channel:
                with QSignalBlocker(self.section):
                    self.section.setCurrentText("XY + XZ")
            v.plane = self.section.currentText()
            self.slice_options.setVisible(v.field != DUAL)
            self.dual_options.setVisible(v.field == DUAL)
            self.section.setEnabled(self.output.movie is not None)
            self.cut.setEnabled(self.output.movie is not None and self.section.currentIndex() < 4)
            self.arrows.setEnabled(self.output.movie is not None and v.has_arrows())
        v.arrows = self.arrows.currentText()
        v.level = self.cut.value() / 100
        v.explode = self.explode.value() / 10
        v.gain = 10.0 ** (self.gain.value() / 10) * (4 if v.field == COMBINED else 1)
        v.jsurf_max = self.jsurf_max.value()
        v.edge_max = self.edge_max.value()
        v.opacity = self.alpha.value() / 100
        v.geometry_on = self.overlay.isChecked()
        style = v.field == DUAL and self.video_style.isChecked()
        if v.video_style != style:
            v.set_video_style(style)
            self.reference.set_video_style(style)
            v.home()
        if not self.reference.isHidden():
            for attr in (
                "field",
                "plane",
                "arrows",
                "level",
                "explode",
                "gain",
                "jsurf_max",
                "edge_max",
                "opacity",
                "geometry_on",
                "lock_scale",
            ):
                setattr(self.reference, attr, getattr(v, attr))
            self.reference.update()
        v.update()

    def _seek(self, time_s):
        if len(self._times):
            self._pause()
            self._frame(int(np.argmin(abs(self._times - time_s))))

    def _step(self, step):
        self._pause()
        self._frame(self.scale.value() + step)

    def _frame(self, i):
        if not len(self._times):
            return
        i = max(0, min(len(self._times) - 1, i))
        with QSignalBlocker(self.scale):
            self.scale.setValue(i)
        self.view.frame = i
        self.view.update()
        if not self.reference.isHidden():
            movie = self.reference.movie
            self.reference.frame = i if movie is None else int(
                np.argmin(abs(movie.times_s - self._times[i])))
            self.reference.update()
        t = float(self._times[i])
        self.clock.setText(f"{t * 1e12:.2f} ps" if t < 1e-8 else f"{t * 1e9:.3f} ns")
        self.plot.set_cursor(t)

    def _tick(self):
        i = self.scale.value() + 1
        if i >= len(self._times):
            if not self.loop.isChecked():
                self._pause()
                return
            i = 0
        self._frame(i)

    def _pause(self):
        self.timer.stop()
        self.play.setText("Play")

    def _toggle(self):
        if self.timer.isActive():
            self._pause()
        elif len(self._times):
            if self.scale.value() == self.scale.maximum():
                self._frame(0)
            self.play.setText("Pause")
            self.timer.start()

    def done(self, code):
        self._pause()
        if self.runner.busy:
            self._close_after = True
            self.stop.set()
            return
        super().done(code)
