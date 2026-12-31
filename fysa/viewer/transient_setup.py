"""Editable test geometry and stimulus, shared by Board and SI Lab."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Signal, Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.prelayout.transient import Stimulus, read_waveform
from fysa.sim.transient_cavity import Capacitor
from fysa.transient import Transition
from fysa.viewer.plain_text import plain
from fysa.viewer.transient_probes import ProbeList
from fysa.transient_run import CIRCUIT, COMPARE, CUT, FDTD, OPEN, PLANES, Experiment


def row(*widgets):
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    return box


def number(value, unit="", low=0.0, high=1e6, digits=3):
    w = QDoubleSpinBox()
    w.setDecimals(digits)
    w.setRange(low, high)
    w.setSuffix(" " + unit if unit else "")
    w.setValue(value)
    w.setSingleStep(0.1 if value < 10 else 1.0)
    w.setKeyboardTracking(False)
    return w


def choice(entries):
    cb = QComboBox()
    for item in entries:
        if isinstance(item, tuple):
            cb.addItem(*item)
        else:
            cb.addItem(item, item)
    return cb


def hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _points(text):
    values = []
    for line in text.strip().splitlines():
        if line.strip():
            try:
                x, y = map(float, line.replace(",", " ").split())
            except ValueError as e:
                raise ValueError("Use one X, Y pair in mm per line.") from e
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError("X and Y must be finite.")
            values.append((x, y))
    return tuple(values)


def _coords(points):
    return "\n".join(f"{x:.7g}, {y:.7g}" for x, y in points)


class Setup(QTabWidget):
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.base = Transition()
        self.files = None
        self.source_form = f = self._page("Stimulus")
        self.source = choice(
            [
                ("Pulse", "pulse"),
                ("Step", "step"),
                ("Clock", "clock"),
                ("Sine", "sine"),
                ("PRBS", "prbs"),
                ("Bit pattern", "pattern"),
                ("Expression", "expression"),
                ("CSV / SPICE PWL", "pwl"),
                ("Circuit stimulus", "board"),
            ]
        )
        self.driver = choice([("Main drivers", "")])
        self.corner = choice([("Typical", "typ"), ("Weak", "min"), ("Strong", "max")])
        self.high = number(2, "V", -1000, 1000)
        self.low = number(0, "V", -1000, 1000)
        self.delay = number(50, "ps")
        self.rise, self.fall = number(40, "ps", 0.01), number(40, "ps", 0.01)
        self.pulse_width = number(100, "ps", 0.01)
        self.freq = number(1000, "MHz", 0.001)
        self.duty = number(50, "%", 0.01, 99.99)
        self.phase = number(0, "°", -360, 360)
        self.pattern = QLineEdit("01011010")
        self.order = choice([(f"PRBS{v}", v) for v in (7, 9, 11, 15, 23, 31)])
        self.expression = QLineEdit("sin(2*pi*f*t)")
        self.expression.setToolTip(
            "t in seconds, f in Hz, lo and hi in V. Example: hi*exp(-t/1e-9)"
        )
        self.file = QPushButton("Choose waveform…")
        self.file.clicked.connect(self._read)
        self.ohm = number(50, "Ω", 0.001)
        self.override = QCheckBox("Override ideal driver resistance")
        self.load = number(50, "Ω", 0.001)
        self.replay = QCheckBox("Replay loaded TX from circuit")
        self.fine = QCheckBox("Finer 3D mesh")
        self.finite = QCheckBox("Use finite via in circuit")
        self.finite.setToolTip(
            "Replace this single-ended via with a finite plane pair, "
            "including the editable return elements. Stubs are excluded."
        )
        self.duration = number(1.0, "ns", 0.001)
        self.dt = number(2, "ps", 0.001)
        self.maxfreq = number(10, "GHz", 0.001, 200)
        self.notice = hint("")
        for name, widget in (
            ("Duration", self.duration),
            ("Sample interval", self.dt),
            ("Bandwidth", self.maxfreq),
            ("Drive", self.source),
            ("Apply to", self.driver),
            ("IBIS corner", self.corner),
            ("Low", self.low),
            ("High", self.high),
            ("Delay", self.delay),
            ("Rise 10–90%", self.rise),
            ("Fall 90–10%", self.fall),
            ("Pulse width", self.pulse_width),
            ("Frequency", self.freq),
            ("Duty", self.duty),
            ("Phase", self.phase),
            ("Pattern", self.pattern),
            ("Sequence", self.order),
            ("Voltage", self.expression),
            ("Input", self.file),
            ("", self.override),
            ("Source", self.ohm),
            ("Load", self.load),
            ("", self.finite),
            ("", self.replay),
            ("", self.fine),
            ("", self.notice),
        ):
            if name:
                f.addRow(name, widget)
            else:
                f.addRow(widget)
        self.via_form = f = self._page("Via")
        self.ident = hint("")
        f.addRow(self.ident)
        self.mode = choice(
            [
                ("As drawn", -1),
                ("None", 0),
                ("1 via (+Y)", "across"),
                ("1 via (+X)", 1),
                ("2 vias", 2),
                ("4 vias", 4),
                ("Custom", -2),
            ]
        )
        self.radius = number(1.2, "mm", 0.01)
        self.points = QPlainTextEdit()
        self.points.setMaximumHeight(85)
        self.points.setPlaceholderText("X, Y in mm • one pair per line")
        f.addRow("Stitching", self.mode)
        f.addRow("Radius", self.radius)
        f.addRow("Via positions", self.points)
        self.ref_a, self.ref_b = QLineEdit(), QLineEdit()
        f.addRow("Reference A", self.ref_a)
        f.addRow("Reference B", self.ref_b)
        self.ignore_caps = QCheckBox("Remove existing capacitors")
        f.addRow(self.ignore_caps)
        self.cap = QCheckBox("Add a mounted capacitor")
        self.cap_x, self.cap_y = number(0, "mm"), number(0, "mm")
        self.cap_nf = number(100, "nF", 0.001)
        self.esr, self.esl = number(15, "mΩ"), number(0.6, "nH")
        f.addRow(self.cap)
        for label, editor in (
            ("Cap X", self.cap_x),
            ("Cap Y", self.cap_y),
            ("Capacitance", self.cap_nf),
            ("ESR", self.esr),
            ("ESL", self.esl),
        ):
            f.addRow(label, editor)
        self.dim = {}
        for key, label in (
            ("width_mm", "Plane length"),
            ("height_mm", "Plane width"),
            ("x_mm", "Signal via X"),
            ("y_mm", "Signal via Y"),
            ("gap_mm", "Plane spacing"),
            ("top_mm", "Top gap"),
            ("bottom_mm", "Bottom gap"),
            ("trace_mm", "Feed width"),
            ("drill_mm", "Drill"),
            ("pad_mm", "Pad"),
            ("antipad_mm", "Antipad"),
            ("dk", "Dk"),
            ("tan_d", "Loss tangent"),
        ):
            w = self.dim[key] = number(1.0, "mm" if key.endswith("_mm") else "", 0.0, 10000, 5)
            f.addRow(label, w)
        self.reset = QPushButton("Reset geometry")
        self.reset.clicked.connect(
            lambda: self.set_transition(self.base, fixed_refs=self.ref_a.isReadOnly())
        )
        f.addRow(self.reset)
        f.addRow(
            hint(
                "Positions use the plane rectangle's lower left corner. Drag return "
                "vias in the preview to customise their positions."
            )
        )
        self.probe_form = f = self._page("Probes")
        f.addRow(
            hint(
                "Every circuit pin and supported branch is probed automatically. "
                "Select traces in the scope below."
            )
        )
        f.addRow(
            hint(
                "Plane probes measure the voltage between the planes. Double-click the "
                "field view to add one and drag it to move it. X and Y start at the "
                "plane rectangle’s lower left corner."
            )
        )
        self.probes = ProbeList(
            lambda: (self.dim["width_mm"].value(), self.dim["height_mm"].value())
        )
        f.addRow(self.probes)
        self.victims = QCheckBox("Probe neighbouring vias")
        self.multiple = QCheckBox("Include other vias on this plane pair")
        self.multiple.setToolTip(
            "Couple eligible signal vias through their shared plane pair "
            "when the finite via model is enabled. Otherwise sum "
            "their independently calculated currents."
        )
        f.addRow(self.victims)
        f.addRow(self.multiple)
        self.victim_list = hint("")
        f.addRow(self.victim_list)
        f.addRow(
            hint(
                "The plane voltage at a neighbouring via indicates exposure to "
                "cavity noise. Predicting voltage at its receiver also needs its "
                "route and termination."
            )
        )
        for spin in self.findChildren(QDoubleSpinBox):
            spin.valueChanged.connect(self.edited)
        for combo in self.findChildren(QComboBox):
            combo.currentIndexChanged.connect(self.edited)
        for check in self.findChildren(QCheckBox):
            check.toggled.connect(self.edited)
        for edit in self.findChildren(QLineEdit):
            if not isinstance(edit.parent(), QDoubleSpinBox):
                edit.textChanged.connect(self.edited)
        self.probes.edited.connect(self.edited)
        self.points.textChanged.connect(self.edited)

    def _page(self, name):
        body = QWidget()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(body)
        # The stretch takes the spare height. A form alone shares it between its
        # wrapped texts, which leaves large gaps around them.
        box = QVBoxLayout(body)
        form = QFormLayout()
        box.addLayout(form)
        box.addStretch(1)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.addTab(area, name)
        return form

    def _read(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Time and voltage",
            "",
            "Waveforms (*.csv *.pwl *.txt *.tsv *.cir *.dat);;All files (*)",
        )
        if path:
            try:
                self.files = read_waveform(path)
            except (OSError, ValueError) as e:
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.warning(self, "Read waveform", plain(e))
                return
            self.file.setText(Path(path).name[:22])
            self.file.setToolTip(plain(path))
            self.edited.emit()

    def set_transition(self, t, *, fixed_refs=False):
        self.base = t
        with QSignalBlocker(self):
            for key, w in self.dim.items():
                w.setValue(getattr(t, key))
            self.ident.setText(t.label)
            self.ref_a.setText(t.ref_a)
            self.ref_b.setText(t.ref_b)
            self.ref_a.setReadOnly(fixed_refs)
            self.ref_b.setReadOnly(fixed_refs)
            self.mode.setCurrentIndex(0)
            self.ignore_caps.setChecked(False)
            self.cap.setChecked(False)
            self.cap_x.setValue(
                t.x_mm + (1 if t.x_mm < t.width_mm / 2 else -1) * self.radius.value()
            )
            self.cap_y.setValue(t.y_mm)
            self.points.setPlainText(_coords(t.stitches))
            self.probes.set_points([((t.x_mm + 0.2 * t.width_mm) % t.width_mm, t.y_mm)])
            self.victim_list.setText(
                "\n".join(f"{n}   ({x:.2f}, {y:.2f})" for n, x, y in t.victims)
            )
            self.probe_form.setRowVisible(self.victim_list, bool(t.victims))
            self.victims.setChecked(bool(t.victims))
        self.edited.emit()

    def configure(self, engine, has_via):
        f = self.source_form
        k = self.source.currentData()
        ems = engine in (OPEN, CUT)
        field = engine == FDTD
        circuit = engine in (CIRCUIT, PLANES, COMPARE) or (field and self.replay.isChecked())
        custom = k != "board" and not ems
        digital = custom and k not in ("sine", "expression", "pwl")
        for widget, visible in (
            (self.source, not ems),
            (self.replay, field),
            (self.dt, not ems),
            (self.maxfreq, engine in (PLANES, COMPARE)),
            (self.driver, circuit and custom),
            (self.corner, circuit),
            (self.low, custom),
            (self.high, custom),
            (self.delay, custom),
            (self.rise, digital or ems),
            (self.fall, digital),
            (self.pulse_width, digital and k == "pulse"),
            (self.pattern, digital and k == "pattern"),
            (self.freq, custom and k in ("sine", "clock", "prbs", "pattern", "expression")),
            (self.phase, custom and k == "sine"),
            (self.order, digital and k == "prbs"),
            (self.duty, digital and k == "clock"),
            (self.expression, custom and k == "expression"),
            (self.file, custom and k == "pwl"),
            (self.finite, circuit and has_via),
            (self.fine, ems or field),
            (self.override, circuit),
            (self.ohm, (field and not circuit) or (circuit and self.override.isChecked())),
            (self.load, field),
        ):
            f.setRowVisible(widget, visible)
        f.labelForField(self.freq).setText(
            "Bit rate (Mb/s)" if k in ("prbs", "pattern") else "Frequency"
        )
        self.freq.setSuffix(" Mb/s" if k in ("prbs", "pattern") else " MHz")
        self.notice.setText(
            "Gaussian pulse, normalised to 1 V peak. Set up openEMS in Solve in 3D."
            if ems
            else "Finite four-layer coupon with straight feeds. Allow 10 to 30 s per ns, "
            "or a few minutes with Finer 3D mesh. "
            "Sample interval controls the input. The mesh sets the internal time step."
            if field
            else "Time-domain solve of the full circuit. IBIS drivers use the selected "
            "logic transitions and their own switching curves."
        )
        self.setTabEnabled(1, has_via and engine != CUT)
        self.setTabEnabled(2, engine not in (CIRCUIT, CUT))
        same = self.ref_a.text().strip() == self.ref_b.text().strip()
        self.via_form.setRowVisible(self.mode, same)
        self.via_form.setRowVisible(
            self.radius, same and (self.mode.currentData() in ("across", 1, 2, 4) or engine == COMPARE)
        )
        self.via_form.setRowVisible(self.points, same and self.mode.currentData() == -2)
        self.via_form.setRowVisible(self.ignore_caps, not same and bool(self.base.caps))
        self.via_form.setRowVisible(self.cap, not same)
        for widget in (self.cap_x, self.cap_y, self.cap_nf, self.esr, self.esl):
            self.via_form.setRowVisible(widget, not same and self.cap.isChecked())
        self.multiple.setVisible(engine in (PLANES, COMPARE))

    def geometry_data(self):
        a, b = self.ref_a.text().strip(), self.ref_b.text().strip()
        changed = (a, b) != (self.base.ref_a, self.base.ref_b)
        base = replace(
            self.base,
            **{k: w.value() for k, w in self.dim.items()},
            ref_a=a,
            ref_b=b,
            stitches=() if changed else self.base.stitches,
            caps=() if changed or (a != b and self.ignore_caps.isChecked()) else self.base.caps,
        )
        t, cap, custom = base, None, None
        if a == b:
            count = self.mode.currentData()
            if count == "across":
                custom = ((base.x_mm, base.y_mm + self.radius.value()),)
                t = replace(base, stitches=custom)
            elif count >= 0:
                t = base.ring(count, self.radius.value())
            elif count == -2:
                custom = _points(self.points.toPlainText())
                t = replace(base, stitches=custom)
        elif self.cap.isChecked():
            data = (
                self.cap_x.value(),
                self.cap_y.value(),
                self.cap_nf.value() * 1e-9,
                self.esr.value() * 0.001,
                self.esl.value() * 1e-9,
            )
            cap = Capacitor(*data)
            t = replace(base, caps=(*base.caps, data))
        return t, base, custom, cap

    def probe_points(self):
        points = {f"P{i + 1}": p for i, p in enumerate(self.probes.points())}
        if self.victims.isChecked():
            points.update(
                {f"{n} #{i + 1}": (x, y) for i, (n, x, y) in enumerate(self.base.victims)}
            )
        if len(points) > 64:
            raise ValueError("Use at most 64 probes.")
        return points

    def job(self, topo, via, engine, board):
        field_only = engine == FDTD and not self.replay.isChecked()
        replace_via = bool(via and self.finite.isChecked() and not field_only)
        active = engine not in (CIRCUIT, CUT) or (engine == CIRCUIT and replace_via)
        t, orig, custom, cap = self.geometry_data() if active else (self.base, None, None, None)
        stim = Stimulus(
            kind=self.source.currentData(),
            high_v=self.high.value(),
            low_v=self.low.value(),
            rise_s=self.rise.value() * 1e-12,
            fall_s=self.fall.value() * 1e-12,
            width_s=self.pulse_width.value() * 1e-12,
            delay_s=self.delay.value() * 1e-12,
            frequency_hz=self.freq.value() * 1e6,
            duty=self.duty.value() * 0.01,
            phase_deg=self.phase.value(),
            pattern=self.pattern.text(),
            order=self.order.currentData(),
            expression=self.expression.text(),
            samples=self.files,
            source_ohm=self.ohm.value() if field_only or self.override.isChecked() else None,
        )
        return Experiment(
            topo.copy(),
            t,
            via,
            stim,
            self.probe_points() if active else {},
            engine=engine,
            duration_s=self.duration.value() * 1e-9,
            dt_s=self.dt.value() * 1e-12,
            f_max=self.maxfreq.value() * 1e9,
            radius=self.radius.value(),
            corner=self.corner.currentData(),
            finite=replace_via,
            fine=self.fine.isChecked(),
            load=self.load.value(),
            custom=custom,
            extra_cap=cap,
            coupled=engine in (PLANES, COMPARE) and self.multiple.isChecked(),
            board=board,
            driver="" if stim.kind == "board" else (self.driver.currentData() or ""),
            replay=self.replay.isChecked(),
            original=orig,
        )
