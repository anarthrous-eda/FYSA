"""The What-if window's Settings tab: only what What-if mode uses.

* **Appearance** - the theme (shared with board mode).
* **Simulation** and **Stimulus** - kept in the ``.whatif`` file, changed
  through the window's undo stack: engine, IBIS corner, the most runs a
  sweep may make, the time step (samples on the fastest edge, samples per
  pattern at most), whether IBIS-AMI libraries run; the pattern driven.
* **Editing** - this computer's: whether Live re-runs after each edit, and
  how long after.
* **IBIS models** - this computer's: the index cache of large IBIS files
  (clear it to re-index), and the list of recent IBIS files.
"""
from __future__ import annotations

import shutil

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from tysa.prelayout.topology import CORNER_LABELS, ENGINE_LABELS, Topology
from tysa.viewer.fypa_copies.theme import _T, current_theme_mode

_LIVE_KEY = "prelayout/live_autorun"
_DELAY_KEY = "prelayout/live_delay_ms"
DEFAULT_DELAY_MS = 350


def live_autorun() -> bool:
    from tysa.viewer.prefs import _load_bool
    return _load_bool(_LIVE_KEY, True)


def live_delay_ms() -> int:
    from tysa.viewer.prefs import _settings
    try:
        return max(50, min(5000, int(_settings().value(_DELAY_KEY, DEFAULT_DELAY_MS))))
    except (TypeError, ValueError):
        return DEFAULT_DELAY_MS


def _save(key: str, value) -> None:
    from tysa.viewer.prefs import _save as save
    save(key, value)


class WhatIfSettingsTab(QWidget):
    """See the module docstring. ``settings_changed(settings, stimulus)``
    carries topology settings for the window to commit; ``theme_changed``
    the theme chosen."""

    settings_changed = Signal(dict, dict)
    theme_changed = Signal(str)
    editing_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._loading = False
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        host = QWidget()
        outer = QVBoxLayout(host)
        outer.setContentsMargins(12, 12, 12, 12)
        host.setMaximumWidth(780)
        scroll.setWidget(host)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)
        t = _T()

        def note(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setStyleSheet(f"color: {t['fg_dim']};")
            return lab

        # Appearance.
        g = QGroupBox("Appearance")
        f = QFormLayout(g)
        self.theme = QComboBox()
        self.theme.addItems(["Dark", "Light"])
        self.theme.setCurrentIndex(0 if current_theme_mode() == "dark" else 1)
        self.theme.currentIndexChanged.connect(
            lambda i: self.theme_changed.emit("dark" if i == 0 else "light"))
        f.addRow("Theme", self.theme)
        outer.addWidget(g)

        # Simulation (the file's).
        g = QGroupBox("Simulation - saved with the topology")
        f = QFormLayout(g)
        self.engine = QComboBox()
        for k, label in ENGINE_LABELS.items():
            self.engine.addItem(label, k)
        self.engine.setToolTip("Live: IBIS buffers linearised at their operating point; "
                               "re-runs as you edit. Accurate: the full nonlinear IBIS "
                               "curves and switching, in time; runs on F5.")
        f.addRow("Engine", self.engine)
        self.corner = QComboBox()
        for k in ("typ", "min", "max", "all"):
            self.corner.addItem(CORNER_LABELS[k], k)
        self.corner.setToolTip("The IBIS columns to use; temperature is part of each corner")
        f.addRow("IBIS corner", self.corner)
        self.max_runs = QSpinBox()
        self.max_runs.setRange(1, 5000)
        self.max_runs.setToolTip("Sweeps x corners are cut off at this many runs")
        f.addRow("Max runs", self.max_runs)
        self.per_edge = QSpinBox()
        self.per_edge.setRange(4, 64)
        self.per_edge.setToolTip("The time step: this many samples on the fastest 10-90 % "
                                 "edge (more is finer and slower)")
        f.addRow("Samples per edge", self.per_edge)
        self.max_samples = QSpinBox()
        self.max_samples.setRange(16, 2048)
        self.max_samples.setSuffix(" k")
        self.max_samples.setToolTip("Samples per pattern at most (a long pattern gets a "
                                    "coarser step; a note says when)")
        f.addRow("Samples per pattern, max", self.max_samples)
        self.ami = QCheckBox("Run IBIS-AMI libraries")
        self.ami.setToolTip("Run the algorithmic (equaliser) part of IBIS-AMI models, where "
                            "a block allows it. The vendor's library runs inside TYSA.")
        f.addRow("", self.ami)
        outer.addWidget(g)

        # Stimulus (the file's).
        g = QGroupBox("Stimulus - saved with the topology")
        self.stimulus_group = g
        f = QFormLayout(g)
        self.kind = QComboBox()
        self.kind.addItems(["prbs", "clock", "step", "pattern"])
        f.addRow("Stimulus", self.kind)
        self.rate = QLineEdit()
        f.addRow("Bit rate (Mb/s)", self.rate)
        self.order = QComboBox()
        self.order.addItems(["7", "9", "11", "15", "23", "31"])
        f.addRow("PRBS order", self.order)
        self.nbits = QSpinBox()
        self.nbits.setRange(8, 4096)
        self.nbits.setToolTip("Bits simulated (the Live engine repeats them, the Accurate "
                              "engine runs them once)")
        f.addRow("Bits", self.nbits)
        self.clock = QLineEdit()
        f.addRow("Clock (MHz)", self.clock)
        self.pattern = QLineEdit()
        self.pattern.setToolTip("0s and 1s, at the bit rate")
        f.addRow("Pattern", self.pattern)
        self.window_ns = QLineEdit()
        self.window_ns.setToolTip("Step: the whole window (low, rise, high, fall); 0 sizes it "
                               "from the line delays and edges")
        f.addRow("Step window (ns)", self.window_ns)
        outer.addWidget(g)

        # Editing (this computer's).
        g = QGroupBox("Editing - this computer")
        f = QFormLayout(g)
        self.autorun = QCheckBox("Live re-runs after each edit")
        self.autorun.setChecked(live_autorun())
        f.addRow("", self.autorun)
        self.delay = QSpinBox()
        self.delay.setRange(50, 5000)
        self.delay.setSingleStep(50)
        self.delay.setSuffix(" ms")
        self.delay.setValue(live_delay_ms())
        self.delay.setToolTip("How long after the last edit the Live run starts")
        f.addRow("Re-run after", self.delay)
        self.autorun.toggled.connect(self._on_editing)
        self.delay.valueChanged.connect(self._on_editing)
        outer.addWidget(g)

        # IBIS models (this computer's).
        g = QGroupBox("IBIS models - this computer")
        v = QVBoxLayout(g)
        from tysa.board import CACHE_ROOT
        self.cache_dir = CACHE_ROOT / "ibis"
        v.addWidget(note(f"Large IBIS files are indexed once; the indexes are kept in "
                         f"{self.cache_dir}"))
        row = QHBoxLayout()
        clear = QPushButton("Clear IBIS Index Cache")
        clear.setToolTip("Delete the indexes; each large file is indexed again when next used")
        clear.clicked.connect(self._clear_cache)
        row.addWidget(clear)
        forget = QPushButton("Forget Recent IBIS Files")
        forget.clicked.connect(self._forget_recent)
        row.addWidget(forget)
        row.addStretch(1)
        v.addLayout(row)
        outer.addWidget(g)
        outer.addStretch(1)

        for w in (self.engine, self.corner, self.kind, self.order):
            w.currentIndexChanged.connect(self._emit)
        for w in (self.max_runs, self.per_edge, self.max_samples, self.nbits):
            w.editingFinished.connect(self._emit)
        self.ami.toggled.connect(self._emit)
        for w in (self.rate, self.clock, self.pattern, self.window_ns):
            w.editingFinished.connect(self._emit)
        self.kind.currentTextChanged.connect(self._sync_enabled)

    # --- the topology's settings ------------------------------------------------

    def load(self, topo: Topology) -> None:
        """Show *topo*'s settings (no signals)."""
        self._loading = True
        try:
            for combo, key in ((self.engine, "engine"), (self.corner, "corner")):
                combo.setCurrentIndex(max(0, combo.findData(topo.setting(key))))
            self.max_runs.setValue(int(topo.setting("max_runs") or 200))
            self.per_edge.setValue(int(topo.setting("samples_per_edge") or 12))
            self.max_samples.setValue(int(topo.setting("max_samples") or 131072) // 1024)
            self.ami.setChecked(bool(topo.setting("ami_enabled")))
            st = topo.stimulus()
            self.kind.setCurrentText(str(st["kind"]))
            self.rate.setText(f"{float(st['bit_rate_mbps']):g}")
            self.order.setCurrentText(str(int(st["prbs_order"])))
            self.nbits.setValue(int(st["n_bits"]))
            self.clock.setText(f"{float(st['clock_mhz']):g}")
            self.pattern.setText(str(st["pattern"]))
            self.window_ns.setText(f"{float(st['window_ns']):g}")
            self._sync_enabled()
        finally:
            self._loading = False

    def _sync_enabled(self, *_a) -> None:
        k = self.kind.currentText()
        self.rate.setEnabled(k in ("prbs", "pattern"))
        self.order.setEnabled(k == "prbs")
        self.nbits.setEnabled(k == "prbs")
        self.clock.setEnabled(k == "clock")
        self.pattern.setEnabled(k == "pattern")
        self.window_ns.setEnabled(k == "step")

    def values(self) -> tuple[dict, dict] | None:
        """``(settings, stimulus)`` as shown, or None (and a red outline)
        when a number doesn't read."""
        bad = []
        nums = {}
        for key, edit, low in (("bit_rate_mbps", self.rate, 1e-9), ("clock_mhz", self.clock, 1e-9),
                               ("window_ns", self.window_ns, 0.0)):
            try:
                v = float(edit.text())
                if v < low:
                    raise ValueError
                nums[key] = v
                edit.setStyleSheet("")
            except ValueError:
                bad.append(edit)
                edit.setStyleSheet(f"QLineEdit {{ border: 1px solid {_T()['err']}; }}")
        pattern = "".join(c for c in self.pattern.text() if c in "01")
        if self.kind.currentText() == "pattern" and len(pattern) < 2:
            bad.append(self.pattern)
        if bad:
            return None
        settings = {"engine": self.engine.currentData(), "corner": self.corner.currentData(),
                    "max_runs": self.max_runs.value(),
                    "samples_per_edge": self.per_edge.value(),
                    "max_samples": self.max_samples.value() * 1024,
                    "ami_enabled": self.ami.isChecked()}
        stimulus = {"kind": self.kind.currentText(), "prbs_order": int(self.order.currentText()),
                    "n_bits": self.nbits.value(), "pattern": pattern or "01", **nums}
        return settings, stimulus

    def _emit(self, *_a) -> None:
        if self._loading:
            return
        vals = self.values()
        if vals is not None:
            self.settings_changed.emit(*vals)

    # --- this computer's ------------------------------------------------------------

    def _on_editing(self, *_a) -> None:
        _save(_LIVE_KEY, self.autorun.isChecked())
        _save(_DELAY_KEY, self.delay.value())
        self.delay.setEnabled(self.autorun.isChecked())
        self.editing_changed.emit()

    def _clear_cache(self) -> None:
        from tysa.sim import ibis_index
        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir, ignore_errors=True)
        ibis_index._libraries.clear()
        QMessageBox.information(self, "IBIS models", "The IBIS index cache is cleared.")

    def _forget_recent(self) -> None:
        from tysa.viewer.prelayout.ibis_picker import _RECENT_KEY
        _save(_RECENT_KEY, [])

    def focus_stimulus(self) -> None:
        self.kind.setFocus(Qt.FocusReason.OtherFocusReason)
