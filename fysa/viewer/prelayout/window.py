"""The SI Lab window: a schematic of a pre-layout topology, run as you edit.

Tabs, grouped as in board mode, open **Schematic** (the block palette on the left,
the schematic in the middle, the inspector - the selected block's
parameters - on the right, and the results - waveforms, eye, table - along
the bottom), then **Messages** (the log, the topology's problems and the
runs' notes), **Settings** (SI Lab's own: engine, corner, time step,
stimulus, IBIS-AMI, Live re-runs, the IBIS index cache) and **Help** (F1).
The tab row ends with **Run** (F5) or **Stop** (Esc). The toolbar holds the engine -
*Live* (IBIS linearised; re-runs a moment after every edit) or *Accurate*
(nonlinear IBIS; runs when asked) - the IBIS corner (one, or all three), the
stimulus and the sweeps.

The window holds one :class:`~fysa.prelayout.topology.Topology`. Every edit
goes through :meth:`PrelayoutWindow.commit`, which keeps a snapshot for undo
(Ctrl+Z / Ctrl+Y), marks the file modified and refreshes the views.
Simulations run on a worker thread; a newer edit cancels a Live run still
going.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QObject, QSignalBlocker, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from fysa.viewer.title_bar import TitledWindow
from fysa.prelayout.pdn_examples import pdn_examples
from fysa.prelayout.report import block_summary
from fysa.prelayout.run import (
    Cancelled,
    Case,
    CaseResult,
    RunResult,
    apply_case,
    judge_masks,
    simulate,
)
from fysa.prelayout.templates import make as make_template
from fysa.prelayout.topology import (
    CORNER_LABELS,
    ENGINE_LABELS,
    EXTENSION,
    ROW_STEP,
    Sweep,
    Topology,
    auto_layout,
    param_specs,
    port_ref,
    sweep_values,
)
from fysa.viewer.assets import apply_window_icon
from fysa.safe_paths import OtherComputerError
from fysa.sim.eye_mask import MaskChoice
from fysa.sim.ibis_index import IbisLibrary, loaded_library, open_library
from fysa.viewer.about import add_website_actions, show_about
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.share_prompt import apply_allowed_shares, ask_shares
from fysa.viewer.update_ui import update_session
from fysa.viewer.prelayout.ibis_picker import IbisPicker
from fysa.viewer.prelayout.inspector import Inspector, StackupReadout
from fysa.viewer.prelayout.measurements import MeasurementsPanel
from fysa.viewer.prelayout.results import ResultsPanel, matching_case
from fysa.viewer.prelayout.workspace import (
    ReceiverPanel, WorkspaceBar, badge, changes, measurements, vin_readout,
)
from fysa.viewer.prelayout.schematic import (
    BLOCK_MIME,
    PALETTE,
    BOTH_LEGS,
    PAIR_INSERTS,
    SINGLE_INSERTS,
    SchematicScene,
    SchematicView,
    snap,
    symbol_pixmap,
)

log = logging.getLogger(__name__)

FILE_FILTER = f"SI Lab designs (*{EXTENSION});;JSON (*.json);;All files (*)"
#: Shown for a design with nothing in it, which is not a problem to report.
_EMPTY_HINT = "Add a driver to start"
_CLIP_MIME = "application/x-fysa-whatif-blocks"

#: Open SI Lab windows (kept so they aren't collected).
_open_windows: list[QMainWindow] = []


def open_whatif_window(path: Path | None = None, *, template: str | None = None,
                       topology: Topology | None = None) -> PrelayoutWindow:
    """Open *path*, a *topology* (unsaved, e.g. sent from a board) or a new
    one from *template*, in a new window."""
    win = PrelayoutWindow()
    if path is not None:
        win.open_file(path)
    elif topology is not None:
        win.set_topology(topology, path=None)
        win.setWindowModified(True)
    else:
        win.set_topology(make_template(template or "lvds"), path=None)
    win.show()
    _open_windows.append(win)
    win.destroyed.connect(lambda *_a, w=win: _open_windows.remove(w)
                          if w in _open_windows else None)
    return win


# --- undo ----------------------------------------------------------------------------------

class _Snapshot(QUndoCommand):
    def __init__(self, win: PrelayoutWindow, text: str, before: dict, after: dict) -> None:
        super().__init__(text)
        self.win, self.before, self.after = win, before, after
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self.win.restore(self.after)

    def undo(self) -> None:
        self.win.restore(self.before)


@dataclass
class _IbisRead:
    """An IBIS file being read because a block changed to it: does it have
    the block's model? No Qt object, so the thread may outlive the window."""
    block_id: str
    path: Path
    model: str
    command: _Snapshot              # the undo step of the change
    signal: tuple[str, str] | None  # the package pin's, and the file it is from
    thread: threading.Thread | None = None
    library: list[IbisLibrary] = field(default_factory=list)

    def start(self) -> None:
        self.thread = threading.Thread(target=self._read, name="ibis-read", daemon=True)
        self.thread.start()

    def _read(self) -> None:
        try:
            self.library.append(open_library(self.path))
        except Exception as e:  # noqa: BLE001 - an unreadable file proves nothing
            log.debug("IBIS file %s not read: %s", self.path, e)


def _lacks(lib: IbisLibrary, model: str) -> bool:
    """Whether *lib* is an IBIS file without *model*. A file with no models at
    all is taken for something else, or damaged."""
    return bool(lib.summaries) and lib.summary(model) is None


# --- running -------------------------------------------------------------------------------

class _RunWorker(QObject):
    progress = Signal(str, float)
    done = Signal(object, int)
    failed = Signal(str, int)

    def __init__(self, topo: Topology, gen: int, *, compare_board: bool = False) -> None:
        super().__init__()
        self.topo = topo
        self.gen = gen
        self.cancelled = False
        self.reference = topo.board_reference if compare_board else None
        self.reference_run: RunResult | None = None
        # The worker and each sweep point only need the active circuit.
        self.topo.board_reference = None

    def run(self) -> None:
        try:
            ref = self.reference
            if ref is not None:
                # Compare the original copper at the same corner and engine.
                # Never apply the edited circuit's component sweeps to A.
                for key in ("engine", "corner"):
                    ref.settings[key] = self.topo.setting(key)
                self.reference_run = simulate(
                    ref, progress=lambda m, f: self.progress.emit(f"Original board · {m}", f / 2),
                    cancel=lambda: self.cancelled)
                self.reference_run.original_board = True
                if not any(not case.error for case in self.reference_run.cases):
                    raise ValueError("Original board simulation failed. " + next(
                        (c.error for c in self.reference_run.cases if c.error), "No results."))
            start = 0.5 if ref is not None else 0.0
            res = simulate(self.topo, progress=lambda m, f: self.progress.emit(m, start + (1 - start) * f),
                           cancel=lambda: self.cancelled)
        except Cancelled:
            self.failed.emit("", self.gen)
            return
        except Exception as e:  # noqa: BLE001 - reported in the window
            log.debug("SI Lab run failed", exc_info=True)
            self.failed.emit(str(e) or type(e).__name__, self.gen)
            return
        self.done.emit(res, self.gen)


# --- palette -------------------------------------------------------------------------------

class _Palette(QListWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setIconSize(symbol_pixmap("driver", 34).size())
        self.setSpacing(2)
        for t, label in PALETTE.items():
            it = QListWidgetItem(QIcon(symbol_pixmap(t, 34)), label)
            it.setData(Qt.ItemDataRole.UserRole, t)
            tip = f"Drag onto the schematic, or double-click to add a {label.lower()}"
            if any(p.key == "diff" for p in param_specs(t)):
                tip += "\nFor a pair, tick Differential in its Properties"
            if t in BOTH_LEGS:
                tip += "\nHold Shift as you drop it on a pair to insert it in both wires"
            it.setToolTip(plain(tip))
            self.addItem(it)

    def mimeData(self, items):  # noqa: N802 - Qt override
        md = QMimeData()
        if items:
            md.setData(BLOCK_MIME, str(items[0].data(Qt.ItemDataRole.UserRole)).encode())
        return md


# --- dialogs -------------------------------------------------------------------------------

class SweepsDialog(QDialog):
    """Sweeps: a parameter and its values per row. Values are a list
    (``50, 100, 200``) or a range (``50:200:4``, ``1:100:5 log``)."""

    def __init__(self, topo: Topology, focus: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sweeps")
        self.resize(620, 320)
        self.topo = topo
        self.targets = [f"{b.id}.{p.key}" for b in topo.blocks for p in param_specs(b.type)
                        if p.sweepable and p.applies({**{q.key: q.default
                                                          for q in param_specs(b.type)},
                                                       **b.params})]
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Every combination of the sweeps runs, at each corner chosen. "
                           "Values: a list (50, 100, 200) or start:stop:points "
                           "(add 'log' for log spacing), in the parameter's unit."))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Parameter", "Values"])
        self.table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.table, 1)
        for s in topo.sweeps:
            self._add(s.target, ", ".join(f"{x:g}" for x in s.values))
        if focus and focus not in [s.target for s in topo.sweeps]:
            b = topo.block(focus.split(".")[0])
            self._add(focus, f"{float(b.p(focus.split('.', 1)[1])):g}")
        row = QHBoxLayout()
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add(self.targets[0] if self.targets else "", ""))
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove)
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch(1)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.sweeps: list[Sweep] = []
        if focus:
            for r in range(self.table.rowCount()):
                if self._target(r) == focus:
                    self.table.setCurrentCell(r, 1)

    def _add(self, target: str, values: str) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        combo = QComboBox()
        combo.addItems(self.targets)
        if target and target not in self.targets:
            combo.addItem(target)
        combo.setCurrentText(target)
        self.table.setCellWidget(r, 0, combo)
        self.table.setItem(r, 1, QTableWidgetItem(values))

    def _target(self, r: int) -> str:
        w = self.table.cellWidget(r, 0)
        return w.currentText() if isinstance(w, QComboBox) else ""

    def _remove(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _ok(self) -> None:
        out = []
        for r in range(self.table.rowCount()):
            target = self._target(r)
            it = self.table.item(r, 1)
            text = it.text().strip() if it is not None else ""
            if not target or not text:
                continue
            try:
                values = parse_values(text)
            except ValueError as e:
                QMessageBox.warning(self, "Sweeps", plain(f"{target}: {e}"))
                return
            out.append(Sweep(target, values))
        self.sweeps = out
        self.accept()


def parse_values(text: str) -> list[float]:
    """``50, 100, 200`` or ``start:stop:points [log]`` (units allowed in
    neither; the parameter's own unit)."""
    t = text.strip()
    if ":" in t:
        log_ = t.lower().endswith("log")
        parts = [x.strip() for x in t.lower().replace("log", "").split(":")]
        if len(parts) != 3:
            raise ValueError("a range is start:stop:points")
        start, stop, n = float(parts[0]), float(parts[1]), int(float(parts[2]))
        return sweep_values({"start": start, "stop": stop, "points": n, "log": log_})
    vals = [float(x) for x in t.replace(";", ",").split(",") if x.strip()]
    if not vals:
        raise ValueError("no values")
    return vals


HELP_HTML = """
<h2>SI Lab</h2>
<p>Try a link before there is a board: draw drivers, lines and receivers,
choose ideal or IBIS buffers, and see waveforms, eyes and margins.</p>
<p>The top-right <b>Run</b> button (F5) becomes <b>Stop</b> (Esc) during a simulation.
It stays available on every tab. Clear <b>Auto-run</b> next to <b>Engine</b>
to edit values or change corners without running. Press F5 when ready.</p>
<h3>Draft, Probe and Compare</h3>
<p>The controls at the top centre of the canvas switch between <b>Draft</b>,
<b>Probe</b> and <b>Compare</b>. <b>Blocks</b> opens the palette in any mode.
Draft gives the drawing the whole canvas.
Select a block to edit its values above the canvas. Type a value with units and press Enter,
drag a number horizontally, or scroll over a focused field. Hold Shift for finer steps.
Double-click a block for Properties. Open Sweeps to change a swept parameter.</p>
<p><b>Probe</b> opens after the first simulation. Select T3 on the multi-drop bus to
see T3.a and T3.b. Hover over a pin or a plotted trace to find its counterpart.
Click a pin or its name to probe it. Shift-click to add or remove a probe.
Drag between pins to wire them. Click empty space to restore your checked signals.</p>
<p>Under <b>Display</b>, choose Off (hover only), Selected or All for pin names.
Each mode remembers its own setting. Zoom, Fit and Pan sit beside Display.
<b>Board net names</b> shows which signal of the board each driver, receiver and
coupled conductor is.</p>
<p>The Inspector keeps your chosen tab as you select components, wires or pins.
<b>Measurements</b> shows the selected pins. Model delay comes
from the line model. The measured delay uses the rising 50% crossings from a to b.
<b>Receivers</b> shows the high and low margins. Click a receiver row to locate it.
Each badge shows the smaller margin. AMI results have separate Table rows.</p>
<p>Search <b>Signals</b> by component, pin or board net. Use the pin icon or P to keep a trace
visible across selections. Turn off Follow selection to choose signals manually.
Double-click a waveform legend entry to solo it. Double-click again to restore the others.
Use Cursors for time and voltage differences. Choose the precision and voltage
units in <b>Settings &gt; Waveform readout</b>.</p>
<p><b>Ctrl+drag</b> a rectangle to zoom in once. For repeated zooms, choose
<b>Box zoom</b> next to Fit graph or press <b>Z</b> with the plot focused.
Esc cancels box zoom. Fit graph restores the full range.</p>
<p>Right-click a waveform, its legend entry or a plotted row in Signals to edit
the colour, pattern and width. You can also choose a signal under Plot settings
and select <b>Trace style</b>. Reset restores the solid line and automatic colour.
Each trace keeps its colour when other traces are hidden. Styles last until
you close or replace the topology.</p>
<p>Enter optional <b>VIN max</b> and <b>VIN min</b> in receiver Properties.
A blank field disables that limit. Red dashed lines show limits on external
input pins. For a pair, select P, N and common mode to see the limits on
each leg. An excursion longer than <b>Allowed excursion</b> fails the
receiver. Zero flags any excursion. Use the ratings for your device.</p>
<p>For a stackup transmission line, run the model and select the line to see
its solved impedance and delay. A single-ended line also shows capacitance
in pF/mm and inductance in nH/mm.</p>
<p><b>Compare</b> pins the completed simulation as A. Edit a value and let Live run,
or press F5 for B. The muted A traces and B − A figures use matching corners, sweep
points and probes. Open the <b>Multi-drop bus</b> example and change S2 from 8 to 300 mm.
Replace A starts a new comparison. Clear A releases it. The reference lasts until
you close or replace this topology. Reports and CSV use the current run only.</p>
<h3>Drawing</h3>
<ul>
<li>Drag blocks from the <b>palette</b> (or right-click the schematic).</li>
<li>Drop a resistor, capacitor, inductor, via or transmission line onto a highlighted
single-ended wire to insert it in series. Ctrl+Z reverses the insertion and placement.</li>
<li>Wire pins by dragging from one pin to another. A pin takes any number of
wires: three or more pins on a node is a multi-drop junction.</li>
<li>For a differential pair, add the ordinary driver, receiver, transmission line or via
and tick <i>Differential</i> at the top of its Properties, or right-click it.
Drag from the upper P (+) or lower N (−) pin to route one leg. Shift-drag from
P to P or N to N to connect both. Use two transmission lines to set different
lengths or impedances, or one differential line to model the pair together.
Hold Shift as you drop a transmission line or via on a straight-through pair to insert it
in both wires. Coupled lines always take both. Both wires highlight first. Click a pin for its voltage
or select the block for the differential voltage.</li>
<li>Drag a box on bare canvas to select. Drag it <b>upward</b> (start below where
you finish) and only blocks and wires wholly inside are taken; drag it <b>downward</b>
(start above where you finish) and everything the box touches is taken.</li>
<li>Delete removes the selection; Ctrl+C / Ctrl+V / Ctrl+D copy, paste and
duplicate; Ctrl+Z / Ctrl+Y undo and redo. Wheel zooms, middle button or
Space + drag pans, Home fits.</li>
</ul>
<h3>Blocks</h3>
<ul>
<li><b>Driver / Receiver</b> - <i>ideal</i> (levels, output resistance, edges /
input C, thresholds) or <i>IBIS</i>: choose a file and search its models.
Large FPGA files are indexed once. A receiver pair's on-die termination comes
from the file's [Series Pin Mapping]; its threshold from [Diff Pin].</li>
<li><b>Transmission line</b> - <i>simple</i> (Z0 or Zdiff, effective Dk, a loss
figure), <i>stackup</i> (a microstrip or stripline cross-section, field
solved), <i>RLGC</i>, or a <i>Touchstone</i> file with its ports mapped.</li>
<li><b>Termination</b> - to ground, to Vtt, Thevenin, RC, across a pair, or
split with a centre-tap capacitor. <b>S-parameter block</b> - any N-port.</li>
<li><b>Multiport PDN</b> shares a network across supply rails. Choose the PDN
Touchstone file and set the nominal voltage. Leave unused ports open or enter
terminations in ohms, for example <i>2=50, 3=short</i>. Click <b>Create supply rails</b>
to add a rail per open port, or choose <b>Shared PDN</b> and <b>PDN port</b> on
existing rails. The assignment connects each rail to the model. Select that
<b>Supply rail</b> on each IBIS driver at the same port. A rail without a driver
can serve as a quiet observation point. Run <b>Accurate</b> for supply noise.
See <b>File &gt; Multiport PDN examples</b> for the two tutorials.</li>
<li><b>Supply rail</b> - on an independent rail a PDN file adds the selected port's self impedance.
Keep FYPA's .ports.json beside it. After running, select the rail to check
the reference plane and included elements. Enter only additional R, L and C.
Run Accurate for switching noise.</li>
<li><b>Coupled lines</b> - 2 to 8 lines side by side, for crosstalk: Z0 and a
near-end coefficient, a cross-section, or L and C matrices. Route P and N
through separate channels, for example a1 to b1 and a2 to b2.</li>
<li>A driver's <b>Data</b>: <i>main</i> (the stimulus), <i>other</i> (an
uncorrelated pattern, for an aggressor) or <i>quiet</i> (a victim held low or
high; its receiver is judged on noise). A differential driver has a
<i>skew</i>; an IBIS pair's [Diff Pin] tdelay is added.</li>
</ul>
<h3>Running</h3>
<ul>
<li><b>Live</b> and <b>Manual</b> use the same frequency-domain solver.
It linearises IBIS buffers at the operating point and warns where clamps
would conduct. <b>Auto-run</b> enables Live updates after edits.</li>
<li><b>Accurate</b> steps the buffers' full I-V tables and switching
waveforms in time against the interconnect (F5 to run, Esc to stop).</li>
<li><b>Corner</b>: typical, slow-weak (min), fast-strong (max), or all three.
IBIS temperature is part of each corner.</li>
<li><b>Sweeps</b>: the ⇄ button beside any number, or Simulate &gt; Sweeps.
Every combination runs at each corner chosen.</li>
<li><b>IBIS-AMI</b> transmitters and receivers run their vendor libraries:
AMI_Init on the impulse matrix (the channel and each aggressor), the
transmitter's AMI_GetWave on the stimulus, the receiver's on the signal at its
pad. The result is the probe <i>BLOCK.ami</i> and its own table row (judged
about its own mid level after a receiver model). Set <i>IBIS-AMI equaliser</i> off,
or override .ami defaults in <i>AMI parameters</i> (<code>CTLE.Mode=2</code>).
The library runs inside FYSA: use models from vendors you trust.</li>
</ul>
<h3>Results</h3>
<p><b>Table</b>: pass / fail per receiver - margins to its thresholds, eye
height and width, levels, overshoot, flight time (from a quarter of the way
into the driver's edge, or a pair's zero crossing) and 20-80 % rise. Click a row to pick that run out
on the plots. <b>Waveforms</b>: tick any pin or die pad.
<b>Eye</b>: one receiver, one run.</p>
<p><b>Eye mask</b> (Eye tab): a shape the signal must stay out of, and outer
limits. Pick a built-in one or type your own under <i>Mask settings</i>; it is
saved with the design, and every receiver and run is held to it without a new
simulation. The result gives how far the shape can grow before a bit touches it
(negative: must shrink) and the smallest distance in mV and UI. A cross marks
the tightest place. The <i>Mask</i> button above the plot shows or hides it. A
built-in mask is judged only at its own bit rate and test point: say where the
eye is under <i>The eye is at</i>. Elsewhere it is drawn dashed and not judged.
The eyes have no random jitter or noise, so clearing a mask is not a compliance
result; <i>Transmitter jitter</i> widens the mask to allow for some.</p>
<p><b>File &gt; Export Report</b> (Ctrl+P): the schematic, setup, table,
waveforms and eyes of the last run, as PDF or HTML.</p>
<p>From board mode, <b>Signals &gt; Open in SI Lab</b> (Ctrl+Shift+W)
opens an editable circuit. Amber corners mark tracks picked on the board.
Double-click a line to edit length or choose <b>Edit board geometry</b> to
recalculate its electrical model. Click a symbol to highlight its original
copper. <b>Simulate &gt; Compare with Original Board</b> uses the saved extraction
as A. Each sweep point in B is compared with the original at the same corner.</p>
<p>The file is JSON; it can be written by hand or a script and run from the
command line: <code>FYSA silab run link.whatif --corner all --pdf link.pdf</code>.</p>
<h3>Tabs and settings</h3>
<p><b>Messages</b>: the application log with the topology's problems (errors) and
the last run's notes (cautions as warnings) - filter by level or by any column.
<b>Settings</b>: the engine, corner, time step, stimulus and IBIS-AMI switch are
saved with the topology (and can be undone); whether Live re-runs after each edit,
and the IBIS index cache, are this computer's. <b>File &gt; Close SI Lab</b>
(Ctrl+W) returns to the launcher; the window's close button or <b>File &gt; Exit</b>
(Ctrl+Q) quits.</p>
"""


def help_sections() -> list[tuple[str, str]]:
    """The help as collapsible sections (the Help tab), one per heading."""
    parts = re.split(r"<h3>(.*?)</h3>", HELP_HTML)
    out = [("Getting started", parts[0].replace("<h2>SI Lab</h2>", ""))]
    out += [(parts[k], parts[k + 1]) for k in range(1, len(parts) - 1, 2)]
    return out


# --- the window ----------------------------------------------------------------------------

class PrelayoutWindow(TitledWindow):
    run_finished = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.topo = Topology()
        self.result: RunResult | None = None
        self.summaries: dict[str, str] = {}
        self.undo = QUndoStack(self)
        self.undo.cleanChanged.connect(self._clean_changed)
        self.mode = "Draft"
        self._pins: list[str] = []
        self._run_blocker = ""
        self.baseline: RunResult | None = None
        self._baseline_topo: Topology | None = None
        self._case_key: Case | None = None
        self._open_probe = True
        self._gen = 0
        self._thread: QThread | None = None
        self._worker: _RunWorker | None = None
        self._pending: str | None = None
        self._running_gen = -1
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.timeout.connect(lambda: self.run(auto=True))
        self._ibis_reads: dict[str, _IbisRead] = {}         # by block id
        self._ibis_said = ""
        self._ibis_timer = QTimer(self)
        self._ibis_timer.setInterval(50)
        self._ibis_timer.timeout.connect(self._ibis_read_done)
        self.resize(1500, 950)
        self._build()
        self._update_title()

    # --- construction -----------------------------------------------------------

    def _build(self) -> None:
        # Share the board window’s grouped tab strip.
        from PySide6.QtWidgets import QSplitter

        from fysa.viewer.fypa_copies.tab_strip import GroupedTabWidget, TabGroup, TabStrip
        from fysa.viewer.help_tab import HelpTab
        from fysa.viewer.messages_tab import MessagesTab
        from fysa.viewer.prelayout.settings_tab import WhatIfSettingsTab
        from fysa.viewer.run_button import RunButton

        shell = QWidget(self)
        shell_lay = QVBoxLayout(shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)
        self.tabs = GroupedTabWidget(shell)
        self._tab_strip = TabStrip(self.tabs, shell)
        self.tabs.strip = self._tab_strip
        self.workspace = WorkspaceBar()
        self.run_btn = RunButton()
        self.run_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.run_btn.setFixedWidth(max(120, self.run_btn.width()))
        self.run_btn.runRequested.connect(self._run_or_stop)
        themed_style(self.run_btn, lambda t: (
            f"QPushButton {{ background: {t['accent_btn']}; color: #ffffff; padding: 5px;"
            "border: 0; border-radius: 5px; font-weight: 600; }"
            f"QPushButton:hover {{ background: {t['accent_btn_hov']}; }}"
            f"QPushButton:disabled {{ background: {t['bg_header']}; color: {t['fg_dim']}; }}"
        ))
        header = QHBoxLayout()
        header.setSpacing(0)
        header.addWidget(self._tab_strip)
        # Leave the same right and bottom clearance as the board's Run corner.
        corner = QHBoxLayout()
        corner.setContentsMargins(0, 0, 11, 8)
        corner.addWidget(self.workspace, 1, Qt.AlignmentFlag.AlignBottom)
        corner.addWidget(self.run_btn, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        header.addLayout(corner, 1)
        shell_lay.addLayout(header)
        shell_lay.addWidget(self.tabs, 1)
        self.setCentralWidget(shell)
        self.scene = SchematicScene(self)
        self.view = SchematicView(self.scene, self)
        q = Qt.ConnectionType.QueuedConnection
        self.scene.wire_requested.connect(self._on_wire, q)
        self.scene.blocks_moved.connect(self._on_moved, q)
        self.scene.delete_requested.connect(self._on_delete, q)
        self.scene.add_requested.connect(self._on_add, q)
        self.scene.insert_requested.connect(self._on_insert, q)
        self.scene.context_requested.connect(self._on_context, q)
        self.scene.block_activated.connect(self._open_inspector)
        self.scene.selectionChanged.connect(self._selection_changed)

        self.block_palette = _Palette()
        self.block_palette.itemDoubleClicked.connect(self._add_from_palette)
        self.inspector = Inspector()
        self.inspector.param_changed.connect(self._on_param, q)
        self.inspector.geometry_changed.connect(self._on_geometry, q)
        self.inspector.rename_requested.connect(self._on_rename, q)
        self.inspector.sweep_requested.connect(self.edit_sweeps, q)
        self.inspector.choose_ibis.connect(self.choose_ibis, q)
        self.inspector.create_rails.connect(self._create_pdn_rails, q)
        self.inspector.show_rail.connect(self._open_inspector, q)
        self.inspector.setMinimumWidth(280)
        self.results = ResultsPanel()

        self.pin_panel = MeasurementsPanel()
        self.scene.pin_clicked.connect(self._probe_pin)
        self.scene.pin_hovered.connect(self.results.set_hovered_probe)
        self.scene.block_pressed.connect(self._body_pressed)
        self.results.probe_hovered.connect(self._highlight_pin)
        self.results.probe_colours_changed.connect(self._probe_colours)
        self.view.modes.mode_requested.connect(self.set_mode)
        self.workspace.edit.edited.connect(self._on_param)
        self.workspace.edit.invalid.connect(lambda msg: self.statusBar().showMessage(msg, 6000))
        self.workspace.case.currentIndexChanged.connect(self._select_case)
        self.results.case_picked.connect(self.workspace.case.setCurrentIndex)
        self.results.eye_case.currentIndexChanged.connect(self._eye_case_changed)
        self.results.mask_bar.changed.connect(self._on_mask)
        self.receiver_panel = ReceiverPanel()
        self.receiver_panel.picked.connect(self._locate_receiver)
        self.receiver_panel.pin.clicked.connect(self.pin_baseline)
        self.receiver_panel.clear.clicked.connect(self.clear_baseline)

        def titled(title: str, w: QWidget) -> QWidget:
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(2)
            lab = QLabel(f"<b>{title}</b>")
            lab.setContentsMargins(6, 4, 6, 0)
            v.addWidget(lab)
            v.addWidget(w, 1)
            return box
        self.palette_pane = titled("Blocks", self.block_palette)
        self.inspector_pane = QTabWidget()
        self.inspector_pane.addTab(self.inspector, "Properties")
        self.inspector_pane.addTab(self.pin_panel, "Measurements")
        self.inspector_pane.addTab(self.receiver_panel, "Receivers")
        self.inspector_pane.setMinimumWidth(315)
        self.details = QWidget()
        sidebar = QVBoxLayout(self.details)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.setSpacing(2)
        sidebar.addWidget(self.receiver_panel.reference)
        sidebar.addWidget(self.inspector_pane, 1)
        self.stackup_readout = StackupReadout()
        sidebar.addWidget(self.stackup_readout)
        self.inspector_pane.currentChanged.connect(self._show_stackup)
        self.results_pane = self.results
        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(self.palette_pane)
        top.addWidget(self.view)
        top.addWidget(self.details)
        top.setChildrenCollapsible(False)
        top.setStretchFactor(1, 1)
        top.setSizes([185, 900, 365])
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(top)
        split.addWidget(self.results_pane)
        split.setChildrenCollapsible(False)
        split.setSizes([455, 300])
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(split, 1)
        self.schematic_page = page
        self._tab_schematic = self.tabs.addTab(page, "Schematic")

        self.messages = MessagesTab(self, live=True, name="SI Lab messages",
                                    notify=lambda m: self.statusBar().showMessage(m, 6000),
                                    file_stem=lambda: self.topo.name,
                                    start_dir=lambda: str(self.topo.path.parent)
                                    if self.topo.path else "")
        self._tab_messages = self.tabs.addTab(self.messages, "Messages")
        self.settings_tab = WhatIfSettingsTab()
        self.settings_tab.settings_changed.connect(self._on_settings)
        self.settings_tab.editing_changed.connect(self._on_run_preference)
        for plot in (self.results.wave_plot, self.results.eye_plot,
                     self.results.ideal_eye_plot, self.results.pdn_panel.plot):
            self.settings_tab.readout_changed.connect(plot.set_readout_format)
            plot.set_readout_format(self.settings_tab.readout_digits.value(),
                                    self.settings_tab.voltage_unit.currentData())
        self._tab_settings = self.tabs.addTab(self.settings_tab, "Settings")
        self.help_tab = HelpTab(sections=help_sections(), expanded={"Getting started"})
        self._tab_help = self.tabs.addTab(self.help_tab, "Help")
        self._tab_strip.rebuild([
            TabGroup([self._tab_schematic], caption="SI LAB", key="views", tone="accent"),
            TabGroup([self._tab_messages, self._tab_settings, self._tab_help], caption="APP",
                     key="app", tone="neutral"),
        ])
        self.tabs.currentChanged.connect(
            lambda page: self.workspace.setVisible(page == self._tab_schematic))
        self._build_menus()
        self._build_toolbar()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)

    def _act(self, menu: QMenu, text: str, slot: Callable, shortcut=None, tip: str = ""
             ) -> QAction:
        a = QAction(text, self)
        if shortcut is not None:
            a.setShortcut(shortcut)
        if tip:
            a.setToolTip(plain(tip))
            a.setStatusTip(plain(tip))
        a.triggered.connect(lambda _c=False: slot())
        menu.addAction(a)
        return a

    def _build_menus(self) -> None:
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "&New SI Lab Design", self.new_blank, tip="Start a blank SI Lab design")
        examples = pdn_examples()
        if examples:
            pdn = f.addMenu("Multiport PDN examples")
            for example in examples:
                self._act(pdn, example.label, lambda path=example.path: self._open_pdn(path),
                          tip=example.desc)
            pdn.addSeparator()
            self._act(pdn, "Open tutorials", lambda: self._open_pdn(examples[0].path, guide=True))
        self._act(f, "&Open…", self.open_dialog, QKeySequence.StandardKey.Open)
        self._act(f, "Open &Recent…", self._open_recent,
                  tip="Recent boards, projects and SI Lab designs")
        self._act(f, "Open &Example…", self._open_example,
                  tip="The examples that ship with FYSA, SI Lab designs first")
        self._act(f, "&Save", self.save, QKeySequence.StandardKey.Save)
        self._act(f, "Save &As…", self.save_as, QKeySequence("Ctrl+Shift+S"))
        f.addSeparator()
        self._act(f, "Export Results &CSV…", self._export_csv)
        self._act(f, "Export &Report…", self.export_pdf, QKeySequence("Ctrl+P"),
                  tip="The schematic, setup, results, waveforms and eyes of the last run, "
                  "as PDF or HTML")
        f.addSeparator()
        self._act(f, "Open &Board Design…", self._open_board,
                  tip="Board mode: open an Altium or KiCad design")
        f.addSeparator()
        self._act(f, "&Close SI Lab", self._close_to_launcher, QKeySequence.StandardKey.Close,
                  tip="Close this topology and go back to the launcher")
        f.addSeparator()
        self._act(f, "E&xit", _quit, QKeySequence.StandardKey.Quit, tip="Quit FYSA (every window)")

        e = mb.addMenu("&Edit")
        a = self.undo.createUndoAction(self, "&Undo")
        a.setShortcut(QKeySequence.StandardKey.Undo)
        e.addAction(a)
        a = self.undo.createRedoAction(self, "&Redo")
        a.setShortcuts([*QKeySequence.keyBindings(QKeySequence.StandardKey.Redo),
                      QKeySequence("Ctrl+Y")])
        e.addAction(a)
        e.addSeparator()
        self._act(e, "&Copy", self.copy_selection, QKeySequence.StandardKey.Copy)
        self._act(e, "&Paste", self.paste, QKeySequence.StandardKey.Paste)
        self._act(e, "&Duplicate", self.duplicate, QKeySequence("Ctrl+D"))
        self._act(e, "De&lete", self._delete_selection, QKeySequence.StandardKey.Delete)
        self._act(e, "Select &All", self._select_all, QKeySequence.StandardKey.SelectAll)
        e.addSeparator()
        self._act(e, "Re-&layout Schematic", self._relayout,
                  tip="Place every block left to right from the drivers")

        v = mb.addMenu("&View")
        self._act(v, "&Fit Schematic", self.view.fit, QKeySequence("Home"))
        self.locate_action = self._act(v, "Show Selection on &Board", self._show_on_board,
                                       tip="Locate the original copper in the open board")
        self.locate_action.setVisible(False)
        for label, button, pane in (("&Blocks", self.view.modes.blocks, self.palette_pane),
                                    ("&Inspector", self.workspace.inspector, self.details)):
            a = QAction(label, self)
            a.setCheckable(True)
            a.toggled.connect(button.setChecked)
            button.toggled.connect(a.setChecked)
            button.toggled.connect(pane.setVisible)
            pane.hide()
            v.addAction(a)
        self.view.display_menu.setTitle("Canvas display")
        v.addMenu(self.view.display_menu)
        self.show_results = QAction("&Results", self)
        self.show_results.setCheckable(True)
        self.show_results.triggered.connect(lambda on: self.set_mode("Probe" if on else "Draft"))
        v.addAction(self.show_results)
        self.set_mode("Draft")
        v.addSeparator()
        for label, tab, key in (("&Schematic", "_tab_schematic", "Ctrl+1"),
                                ("&Messages", "_tab_messages", "Ctrl+2"),
                                ("S&ettings", "_tab_settings", "Ctrl+3")):
            self._act(v, label, lambda t=tab: self.tabs.setCurrentIndex(getattr(self, t)),
                      QKeySequence(key))

        s = mb.addMenu("&Simulate")
        self.run_act = self._act(s, "&Run", self._manual_run, QKeySequence("F5"))
        self.stop_act = self._act(s, "&Stop", self.stop, QKeySequence("Esc"))
        self.run_act.setIcon(run_icon())
        self.stop_act.setIcon(stop_icon())
        s.addSeparator()
        self._act(s, "S&timulus and Settings…", self.edit_stimulus)
        self._act(s, "S&weeps…", lambda: self.edit_sweeps(None))
        self.transient_act = self._act(s, "&Transient Simulator…", self.open_transient,
                                       QKeySequence("Ctrl+Shift+T"))
        self.board_action = self._act(s, "Compare with Original &Board", self.compare_board,
                                      tip="Use the saved board extraction as A and this circuit as B")
        self.board_action.setVisible(False)

        h = mb.addMenu("&Help")
        self._act(h, "SI Lab &Help", self.show_help, QKeySequence("F1"))
        h.addSeparator()
        add_website_actions(h, self)
        self._act(h, "Check for &Updates…", lambda: update_session().check_now(self))
        self._act(h, "&About FYSA", lambda: show_about(self))

    def _build_toolbar(self) -> None:
        tb = QToolBar("Simulation settings", self)
        tb.setObjectName("run")
        tb.setMovable(False)
        self.addToolBar(tb)
        self._sync_run_button()
        tb.addWidget(QLabel(" Engine "))
        self.engine_combo = QComboBox()
        for k, label in ENGINE_LABELS.items():
            self.engine_combo.addItem(label, k)
        self.engine_combo.setToolTip(plain(self.settings_tab.engine.toolTip()))
        self.engine_combo.currentIndexChanged.connect(self._on_engine)
        tb.addWidget(self.engine_combo)
        tb.addSeparator()
        self.auto_run = QCheckBox("Auto-run")
        self.auto_run.toggled.connect(self.settings_tab.autorun.setChecked)
        tb.addWidget(self.auto_run)
        self._sync_auto_run()
        tb.addWidget(QLabel("  Corner "))
        self.corner_combo = QComboBox()
        for k in ("typ", "min", "max", "all"):
            self.corner_combo.addItem(CORNER_LABELS[k], k)
        self.corner_combo.setToolTip("The IBIS columns to use (temperature is part of each "
                                     "corner); All runs the three")
        self.corner_combo.currentIndexChanged.connect(self._on_corner)
        tb.addWidget(self.corner_combo)
        tb.addSeparator()
        self.stim_btn = QPushButton("Stimulus…")
        self.stim_btn.setToolTip("The pattern driven, and run settings")
        self.stim_btn.clicked.connect(self.edit_stimulus)
        tb.addWidget(self.stim_btn)
        self.sweep_btn = QPushButton("Sweeps…")
        self.sweep_btn.clicked.connect(lambda: self.edit_sweeps(None))
        tb.addWidget(self.sweep_btn)
        tb.addSeparator()
        self.state_label = QLabel("")
        self.state_label.setContentsMargins(8, 0, 8, 0)
        self.state_label.linkActivated.connect(lambda _href: self._open_table())
        tb.addWidget(self.state_label)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not getattr(self, "_icon_done", False):
            self._icon_done = True
            apply_window_icon(self)

    # --- topology -----------------------------------------------------------------

    def set_topology(self, topo: Topology, *, path: Path | None) -> None:
        self._cancel_obsolete()
        self.board_action.setVisible(topo.board_reference is not None)
        self.locate_action.setVisible(bool(topo.board_key))
        self._pins.clear()
        self.scene.highlight_probe("")
        self.scene.clearSelection()
        self.topo = topo
        self.topo.path = path.resolve() if path is not None else topo.path
        self.undo.clear()
        self._ibis_reads.clear()
        self.result = None
        self.summaries = {}
        self.baseline = self._baseline_topo = None
        self._case_key = None
        self.receiver_panel.active = ""
        self._run_blocker = ""
        self.results.clear("Run (F5) to simulate")
        self.workspace.case.clear()
        self.workspace.inspector.setChecked(False)
        self.view.modes.blocks.setChecked(not self.topo.blocks)
        self.tabs.setCurrentIndex(self._tab_schematic)
        self.set_mode("Draft")
        self._open_probe = True
        self._sync_controls()
        self.refresh(rerun=True)
        picked = [b.id for b in self.topo.blocks if b.origin.get("selected")]
        if picked:
            with QSignalBlocker(self.scene):
                for bid in picked:
                    self.scene.blocks[bid].setSelected(True)
            self._on_selection()
        QTimer.singleShot(0, self, self.view.fit)
        self._update_title()

    def restore(self, data: dict) -> None:
        """Undo / redo: put the topology back as *data* had it."""
        sel = self.scene.selected_block_ids()
        self.topo = Topology.from_dict(data, self.topo.path)
        self._sync_controls()
        self.refresh(rerun=True)
        for bid in sel:
            if bid in self.scene.blocks:
                self.scene.blocks[bid].setSelected(True)

    def commit(self, text: str, fn: Callable[[Topology], None], *, rerun: bool = True) -> bool:
        """Apply *fn* to the topology as one undoable edit. Returns False (and
        says why) when *fn* raises ValueError."""
        before = self.topo.to_dict()
        try:
            fn(self.topo)
        except (ValueError, KeyError) as e:
            self.topo = Topology.from_dict(before, self.topo.path)
            QMessageBox.warning(self, text, plain(str(e).strip("'\"")))
            self.refresh(rerun=False)
            return False
        self.topo.drop_dangling_wires()
        after = self.topo.to_dict()
        if after == before:
            self.refresh(rerun=False)
            return True
        self.undo.push(_Snapshot(self, text, before, after))
        self.refresh(rerun=rerun)
        return True

    def refresh(self, *, rerun: bool) -> None:
        self._sync_controls()
        probs = self.topo.problems()
        blocked = bool(self._run_blocker)
        empty = not self.topo.blocks
        self._run_blocker = f"{_EMPTY_HINT}." if empty else probs[0] if probs else ""
        if rerun:
            self._cancel_obsolete()
            self.statusBar().clearMessage()
            self._ibis_said = ""
            if self.result is not None or blocked != bool(probs):
                self.result = None
                message = (f"{_EMPTY_HINT}." if empty else
                           "Resolve the design problems in Messages before running." if probs else
                           "Design changed. Run (F5) for updated results.")
                self.results.clear(message, keep_checks=True)
                self.workspace.case.clear()
        self.summaries = {b.id: block_summary(b, self.result) for b in self.topo.blocks}
        with QSignalBlocker(self.scene):
            self.scene.sync(self.topo, self.summaries)
        self._update_workspace()
        self.inspector.update_ibis(self.topo)
        self._show_state(probs)
        if rerun and not probs and self.auto_run.isChecked():
            self._live_timer.start(self.settings_tab.delay.value())

    def _sync_auto_run(self) -> None:
        live = self.engine() == "live"
        enabled = self.settings_tab.autorun.isChecked()
        with QSignalBlocker(self.auto_run):
            self.auto_run.setEnabled(live)
            self.auto_run.setChecked(live and enabled)
        self.auto_run.setToolTip(
            "Run automatically after edits or corner changes. Turn off to run manually with F5."
            if live else "Accurate uses manual runs only. Press F5 to run.")
        label = ENGINE_LABELS["live"] if enabled else "Manual (linearised)"
        for combo in (self.engine_combo, self.settings_tab.engine):
            combo.setItemText(combo.findData("live"), label)

    def _on_run_preference(self) -> None:
        # Scheduling is a local preference. Keep the current simulation and cursors.
        self._sync_auto_run()
        self._live_timer.stop()
        if not self.auto_run.isChecked():
            if self._pending == "auto":
                self._pending = None
                self._sync_run_button()
        elif (self.result is None and not self._run_blocker
              and (self._worker is None or self._worker.cancelled)):
            self._live_timer.start(self.settings_tab.delay.value())
        if self.result is None and self._thread is None and not self._run_blocker:
            self._show_state([])

    def _show_state(self, probs: list[str]) -> None:
        t = _T()
        if not self.topo.blocks:
            self.state_label.setText(_EMPTY_HINT)
            self.state_label.setStyleSheet(f"color: {t['fg_dim']};")
            self.state_label.setToolTip("Drag one from Blocks onto the schematic")
        elif probs:
            self.state_label.setText(plain(f"{len(probs)} problem{'s' if len(probs) > 1 else ''} "
                                     "- see Messages"))
            self.state_label.setStyleSheet(f"color: {t['warn']}; font-weight: 600;")
            self.state_label.setToolTip(plain("\n".join(probs)))
        else:
            self.state_label.setToolTip("")
            if self.result is None:
                self.state_label.setText("Ready" if self.auto_run.isChecked() else "Ready · F5 to run")
                self.state_label.setStyleSheet(f"color: {t['fg_dim']};")
        self.messages.set_records(self._message_records(probs))

    def _message_records(self, probs: list[str]) -> list:
        """The Messages rows: the topology's problems (errors), the last
        run's errors, its notes (cautions as warnings, the rest as info)
        and a line about the run."""
        from fysa.viewer.messages_tab import record
        if not self.topo.blocks:
            out = [record(logging.INFO, "Topology", f"{_EMPTY_HINT}.")]
        else:
            out = [record(logging.ERROR, *_split_source(p, "Topology")) for p in probs]
        if self.topo.board_key or self.topo.notes.startswith("Sent from board mode"):
            for line in self.topo.notes.splitlines():
                if line.strip():
                    out.append(record(_note_level(line), "Board extraction", line))
        if self.result is not None:
            res = self.result
            out.append(record(logging.INFO, "Run",
                              f"{len(res.cases)} run(s), {res.engine} engine, "
                              f"{res.elapsed_s:.2f} s"))
            for cr in res.cases:
                if cr.error:
                    out.append(record(logging.ERROR, cr.case.label, cr.error))
            for n in res.notes:
                out.append(record(_note_level(n), *_split_source(n, "Run")))
        if not out:
            out.append(record(logging.INFO, "Topology", "No problems."))
        return out

    def _sync_controls(self) -> None:
        for combo, key in ((self.engine_combo, "engine"), (self.corner_combo, "corner")):
            combo.blockSignals(True)
            i = combo.findData(self.topo.setting(key))
            combo.setCurrentIndex(max(i, 0))
            combo.blockSignals(False)
        st = self.topo.stimulus()
        kind = st["kind"]
        if kind == "prbs":
            txt = f"PRBS{int(st['prbs_order'])} {float(st['bit_rate_mbps']):g} Mb/s"
        elif kind == "clock":
            txt = f"Clock {float(st['clock_mhz']):g} MHz"
        elif kind == "pattern":
            txt = f"Pattern {float(st['bit_rate_mbps']):g} Mb/s"
        else:
            txt = "Step"
        self.stim_btn.setText(f"{txt}…")
        n = sum(1 for s in self.topo.sweeps if s.values)
        self.sweep_btn.setText(f"Sweeps ({n})…" if n else "Sweeps…")
        self.results.mask_bar.set_choice(MaskChoice.from_dict(self.topo.setting("eye_mask")))
        if hasattr(self, "settings_tab"):
            self.settings_tab.load(self.topo)
            self._sync_auto_run()

    def engine(self) -> str:
        return str(self.topo.setting("engine"))

    def _clean_changed(self, clean: bool) -> None:
        self.setWindowModified(not clean)

    def _update_title(self) -> None:
        name = self.topo.path.name if self.topo.path else f"{self.topo.name} (unsaved)"
        self.setWindowTitle(f"FYSA SI Lab - {name}[*]")

    # --- edits from the views -------------------------------------------------------

    def _pin_width(self, ref: str) -> int:
        bid, _, pin = ref.partition(".")
        if not self.topo.has_block(bid):
            return 1
        return dict(self.topo.pins_of(self.topo.block(bid))).get(pin, 1)

    def choose_leg(self, pair_ref: str) -> str | None:
        """Which leg of *pair_ref* a single-ended pin joins (``p``, ``n``,
        or None to cancel); a menu at the cursor. Tests replace it."""
        from PySide6.QtGui import QCursor
        menu = QMenu(self)
        menu.addSection(f"Join one leg of {pair_ref}")
        p = menu.addAction("P (non-inverting)")
        n = menu.addAction("N (inverting)")
        chosen = menu.exec(QCursor.pos())
        return "p" if chosen == p else ("n" if chosen == n else None)

    def _on_wire(self, a: str, c: str) -> None:
        wa, wc = self._pin_width(a), self._pin_width(c)
        if wa != wc:
            # A single-ended pin to a pair: it joins one leg.
            pair = a if wa == 2 else c
            leg = self.choose_leg(pair)
            if leg is None:
                return
            if wa == 2:
                a = f"{a}.{leg}"
            else:
                c = f"{c}.{leg}"
        self.commit("Connect", lambda t: t.connect(a, c))

    def _on_moved(self) -> None:
        pos = self.scene.positions()

        def fn(t: Topology) -> None:
            for b in t.blocks:
                if b.id in pos:
                    b.pos = pos[b.id]
        self.commit("Move", fn, rerun=False)

    def _on_delete(self, ids: list, wires: list) -> None:
        def fn(t: Topology) -> None:
            for bid in ids:
                t.remove_block(bid)
            for a, c in wires:
                t.disconnect(a, c)
        self.commit("Delete", fn)

    def _delete_selection(self) -> None:
        ids = self.scene.selected_block_ids()
        wires = [(w.a, w.b) for w in self.scene.selected_wires()]
        if ids or wires:
            self._on_delete(ids, wires)

    def _on_insert(self, block_type: str, a: str, b: str, x: float, y: float) -> None:
        """Split the highlighted conductor(s) in one undoable edit."""
        paired = block_type in PAIR_INSERTS
        if not paired and block_type not in SINGLE_INSERTS:
            return
        if not any(w.ok and (w.a, w.b) == (a, b) for w in self.scene.wires):
            return
        mate = self.scene.pair_mate(a, b) if paired else None
        if paired and not mate:
            return
        kind = block_type.removeprefix("diff_")

        def pin_position(ref: str):
            bid, pin = ref.split(".", 1)
            return self.scene.blocks[bid].pin_scene_pos(pin)

        left, right = sorted((a, b), key=lambda ref: pin_position(ref).x())
        if paired:
            left, right = port_ref(left), port_ref(right)
        start, end = pin_position(left), pin_position(right)
        leg = next((ref for ref in (left, right) if ref != port_ref(ref)), None)
        width = 100 if kind in ("tline", "coupled") else 60
        nid = self.topo.new_id(kind)

        def insert(t: Topology) -> None:
            px, py = x, y
            if start.x() < end.x() and (start.y() == end.y() or leg or paired):
                # Keep 80 units on each side for pins, wire and parameter labels.
                shift = max(0, snap(width + 160 - (end.x() - start.x())))
                if shift:
                    for block in t.blocks:
                        if block.pos and block.pos[0] >= end.x():
                            block.pos = (block.pos[0] + shift, block.pos[1])
                px = snap(min(max(x, start.x() + 80), end.x() + shift - width - 80))
                if start.y() == end.y():
                    py = snap(start.y() - 30)
                if leg:
                    # Stay on the breakout row, even on a bent wire between
                    # the paired port and an existing single-ended element.
                    upper = leg.endswith(".p")
                    axis = pin_position(port_ref(leg)).y()
                    outside = min if upper else max
                    row = outside(start.y(), end.y(), axis + (-1 if upper else 1) * ROW_STEP / 2)
                    py = snap(row - 30)
            else:
                # A vertical run often falls directly below another symbol.
                for _ in range(len(t.blocks) + 1):
                    if not any(k.pos and abs(k.pos[0] - px) < 160 and abs(k.pos[1] - py) < 140
                               for k in t.blocks):
                        break
                    py += ROW_STEP
            params = {"diff": True} if block_type.startswith("diff_") else {}
            t.add_block(kind, (px, py), params, nid)
            t.disconnect(a, b)
            if mate:
                t.disconnect(mate.a, mate.b)
            if kind == "coupled":
                for i, polarity in enumerate(("p", "n"), 1):
                    t.connect(f"{left}.{polarity}", f"{nid}.a{i}")
                    t.connect(f"{nid}.b{i}", f"{right}.{polarity}")
            else:
                t.connect(left, f"{nid}.a")
                t.connect(f"{nid}.b", right)

        if self.commit(f"Insert {nid}", insert):
            self.scene.select_block(nid)
            self.view.refit()
            self.view.ensureVisible(self.scene.blocks[nid])

    def _on_add(self, block_type: str, x: float, y: float) -> None:
        if block_type not in PALETTE:
            return
        holder: dict[str, str] = {}

        def fn(t: Topology) -> None:
            holder["id"] = t.add_block(block_type, (x, y)).id
        if self.commit(f"Add {PALETTE[block_type].lower()}", fn):
            self.scene.select_block(holder.get("id"))

    def _add_from_palette(self, item: QListWidgetItem) -> None:
        t = str(item.data(Qt.ItemDataRole.UserRole))
        c = self.view.mapToScene(self.view.viewport().rect().center())
        self._on_add(t, snap(c.x()), snap(c.y()))

    def _create_pdn_rails(self, group: str) -> None:
        from fysa.viewer.prelayout.pdn_editor import create_rails
        if not self.topo.has_block(group):
            return
        added = []

        def create(t: Topology) -> None:
            added.extend(create_rails(t, group))

        if self.commit("Create PDN supply rails", create) and added:
            self.scene.select_block(group)
            self.view.fit()
            self.statusBar().showMessage(
                f"Added {len(added)} supply rails. Select a rail on each IBIS driver.", 6000)

    def _on_param(self, block_id: str, key: str, value) -> None:
        if not self.topo.has_block(block_id):
            return
        if key == "pdn_group" and value and self.topo.block(block_id).p("pdn_file"):
            answer = QMessageBox.question(
                self, "Use shared PDN?",
                plain(f"Clear the independent PDN file on {block_id} and use {value}? "
                      "This keeps the rail's extra R, L and C."))
            if answer != QMessageBox.StandardButton.Yes:
                self._on_selection()
                return
        model, path, signal = "", None, None
        if key == "ibis_file" and value != self.topo.block(block_id).p(key):
            model = str(self.topo.block(block_id).p("ibis_model"))
            path = self.topo.resolve(str(value)) if model else None
            signal = self._pin_signal(block_id)
        lib = loaded_library(path) if path is not None else None
        lacks = lib is not None and _lacks(lib, model)

        def fn(t: Topology) -> None:
            b = t.block(block_id)
            if lacks:
                b.params["ibis_model"] = ""
            if key == "pdn_group" and value:
                from fysa.viewer.prelayout.pdn_editor import port_choices
                b.params.pop("pdn_file", None)
                ports, _ = port_choices(t, t.block(value))
                free = [pt.index for pt in ports if pt.available or pt.rail == block_id]
                if ports and not free:
                    raise ValueError(f"{value} has no free port. Share an existing rail or "
                                     "release an unused port first.")
                if free and b.p("pdn_port") not in free:
                    b.params["pdn_port"] = free[0]
            b.params[key] = value
        last = self.undo.command(self.undo.index() - 1)
        done = self.commit(f"{block_id} {key}", fn)
        if key == "ibis_file":
            self._ibis_reads.pop(block_id, None)            # it was for the last file
            if done and lacks and path is not None:
                self._say_model_cleared(block_id, model, path)
            elif done and lib is not None:
                self._say_pin_moved(block_id, signal)
            elif done and lib is None and path is not None and path.is_file():
                step = self.undo.command(self.undo.index() - 1)
                if isinstance(step, _Snapshot) and step is not last:
                    read = self._ibis_reads[block_id] = _IbisRead(
                        block_id, path, model, step, signal)
                    self._live_timer.stop()     # a run now could fail on the old model
                    read.start()
                    self._ibis_timer.start()
        if self.inspector.is_structural(key) or key in ("ibis_model", "ibis_file"):
            self._on_selection()

    def _say_model_cleared(self, block_id: str, model: str, path: Path) -> None:
        self._say_ibis(f"{block_id}: {path.name} has no model {model}. Choose another.")

    def _say_ibis(self, text: str) -> None:
        """Say *text* in the status bar, and again after the run the file
        change starts, whose own messages would hide it at once."""
        self._ibis_said = text
        self.statusBar().showMessage(text, 12000)

    def _pin_signal(self, block_id: str) -> tuple[str, str] | None:
        """The signal on the block's *Package of pin* and the name of its IBIS
        file, None where the pin is not used or the file is not known."""
        b = self.topo.block(block_id)
        pin = str(b.p("ibis_pin")).strip()
        path = self.topo.resolve(str(b.p("ibis_file")))
        if not pin or b.p("source") != "ibis" or b.p("package") != "ibis" or path is None:
            return None
        lib = loaded_library(path)
        found = lib.find_pin(pin) if lib is not None else None
        return (found[0].pins[pin].signal_name, path.name) if found is not None else None

    def _say_pin_moved(self, block_id: str, old: tuple[str, str] | None) -> None:
        """Say so if a new IBIS file has another signal on the package pin. A
        pin with the wrong model has a warning in the Inspector instead."""
        new = self._pin_signal(block_id) if old is not None else None
        if old is None or new is None or old[0] == new[0]:
            return
        b = self.topo.block(block_id)
        path = self.topo.resolve(str(b.p("ibis_file")))
        lib = loaded_library(path) if path is not None else None
        pin = str(b.p("ibis_pin")).strip()
        if lib is None or lib.pin_warning(pin, str(b.p("ibis_model")), pair=b.is_diff):
            return
        self._say_ibis(f"{block_id}: pin {pin} is {new[0]} in {new[1]}. "
                       f"It was {old[0]} in {old[1]}.")

    def _ibis_read_done(self) -> None:
        """Clear the model of each block whose new IBIS file, now read, lacks
        it. The clearing joins the undo step that changed the file."""
        for read in [r for r in self._ibis_reads.values()
                     if r.thread is None or not r.thread.is_alive()]:
            del self._ibis_reads[read.block_id]
            if read.library and _lacks(read.library[0], read.model):
                self._clear_model(read)
            elif read.library and self._is_current(read):
                self._say_pin_moved(read.block_id, read.signal)
        self.inspector.update_ibis(self.topo)
        if not self._ibis_reads:
            self._ibis_timer.stop()
            if (self.auto_run.isChecked() and self.result is None and self._thread is None
                    and not self._run_blocker):
                self._live_timer.start(self.settings_tab.delay.value())

    def _is_current(self, read: _IbisRead) -> bool:
        """Whether the block still has the file and the model of *read*."""
        if not self.topo.has_block(read.block_id):
            return False
        b = self.topo.block(read.block_id)
        path = self.topo.resolve(str(b.p("ibis_file")))
        return (b.p("ibis_model") == read.model and path is not None
                and path.resolve() == read.path.resolve())

    def _clear_model(self, read: _IbisRead) -> None:
        bid, step = read.block_id, read.command
        at = next((i for i in range(self.undo.count()) if self.undo.command(i) is step), None)
        if at is None:
            return                              # undone, and then something else done
        file = next((b["params"].get("ibis_file") for b in step.after["blocks"]
                     if b["id"] == bid), None)

        def clear(state: dict) -> bool:
            params = next((b["params"] for b in state["blocks"] if b["id"] == bid), {})
            if params.get("ibis_model") != read.model or params.get("ibis_file") != file:
                return False
            params["ibis_model"] = ""
            return True

        clear(step.after)
        # Edits made while the file was read hold the old name too.
        for i in range(at + 1, self.undo.count()):
            later = self.undo.command(i)
            if not isinstance(later, _Snapshot) or not clear(later.before) \
                    or not clear(later.after):
                break
        if self.undo.cleanIndex() > at:
            self.undo.resetClean()              # it was saved with the old name
        if not self._is_current(read):
            return
        self.topo.block(bid).params["ibis_model"] = ""
        self.refresh(rerun=True)
        self._say_model_cleared(bid, read.model, read.path)

    def _on_geometry(self, block_id: str, params: dict) -> None:
        self.commit(f"{block_id} cross-section", lambda t: t.block(block_id).params.update(params))
        self._on_selection()

    def _on_rename(self, old: str, new: str) -> None:
        if self.commit("Rename", lambda t: t.rename_block(old, new)):
            self.scene.select_block(new)

    # --- adaptive schematic workspace --------------------------------------------

    def _open_inspector(self, bid: str) -> None:
        if bid not in self.scene.selected_block_ids():
            self.scene.select_block(bid)
        self.workspace.inspector.setChecked(True)
        self.inspector_pane.setCurrentWidget(self.inspector)
        self.inspector.setFocus()

    def set_mode(self, mode: str) -> None:
        """Switch the presentation only. Returning to Draft keeps any pinned run."""
        if mode == "Compare" and (self.baseline is None or self._board_run_outdated()):
            if self.topo.board_reference is not None:
                self.compare_board()
                return
            if not self._can_pin():
                return
            self.baseline = self.result
            self._baseline_topo = self.topo.copy()
        changed = self.mode != mode
        self.mode = mode
        self._open_probe = False
        self.view.set_mode(mode)
        self.show_results.setChecked(mode != "Draft")
        self.results_pane.setVisible(mode != "Draft")
        if mode != "Draft":
            self.workspace.inspector.setChecked(True)
            if changed:
                self.results.tabs.setCurrentIndex(0)
        else:
            self.workspace.inspector.setChecked(False)
            self._pins.clear()
        self._update_workspace()
        if changed:
            QTimer.singleShot(0, self, self.view.refit)

    def _open_table(self) -> None:
        """Show the results table, from whichever tab or mode is open."""
        self.tabs.setCurrentIndex(self._tab_schematic)
        if self.mode == "Draft":
            self.set_mode("Probe")
        self.results.show_table()

    def _can_pin(self) -> bool:
        return self.result is not None and any(not cr.error for cr in self.result.cases)

    def _board_run_outdated(self) -> bool:
        """Manual pins stay fixed. Compare the board at B's engine and corner."""
        return (self.baseline is not None and self.baseline.original_board
                and self._baseline_topo is not None and self.topo.board_reference is not None
                and any(self._baseline_topo.setting(k) != self.topo.setting(k)
                        for k in ("engine", "corner")))

    def open_transient(self):
        from fysa.viewer.transient_dialog import TransientDialog
        dialog = TransientDialog(self, board_mode=False)
        dialog.open()
        return dialog

    def compare_board(self) -> None:
        """Recompute A from the saved circuit, even after editing or reopening B."""
        ref = self.topo.board_reference
        if ref is None:
            return
        if (self.result is not None and self._can_pin() and ref.blocks == self.topo.blocks
                and ref.wires == self.topo.wires
                and ref.settings == self.topo.settings and ref.sweeps == self.topo.sweeps):
            self.baseline = replace(self.result, original_board=True)
            self._baseline_topo = ref
            self.set_mode("Compare")
        else:
            self.run(compare_board=True)

    def pin_baseline(self) -> None:
        if self._can_pin():
            self.baseline = self.result
            self._baseline_topo = self.topo.copy()
            self.set_mode("Compare")

    def clear_baseline(self) -> None:
        self.baseline = self._baseline_topo = None
        self.set_mode("Probe")

    def _locate_receiver(self, bid: str) -> None:
        if bid in self.scene.blocks:
            self.scene.select_block(bid)
            self.view.ensureVisible(self.scene.blocks[bid])
            self.results.follow_box.setChecked(True)
            self.results.tabs.setCurrentIndex(0)

    def _current_case(self) -> CaseResult | None:
        i = self.workspace.case.currentIndex()
        if self.result and 0 <= i < len(self.result.cases):
            return self.result.cases[i]
        return None

    def _eye_case_changed(self, index: int) -> None:
        if index >= 0:
            self.workspace.case.setCurrentIndex(index)

    def _select_case(self, index: int) -> None:
        if index >= 0:
            self._update_workspace()

    def _update_workspace(self) -> None:
        comparing = self.mode == "Compare"
        can_pin = self._can_pin()
        self.view.modes.buttons["Compare"].setEnabled(can_pin or self.baseline is not None
                                                     or self.topo.board_reference is not None)
        self.receiver_panel.pin.setEnabled(can_pin and self.result is not self.baseline)
        self.workspace.case.setVisible(self.mode != "Draft" and self.workspace.case.count() > 1)
        case = self._current_case()
        labels = [cr.case.label for cr in self.result.cases] if self.result else []
        self.workspace.case.setToolTip(plain(
            f"Run shown on the schematic and in Measurements and Receivers: {case.case.label}"
            if case else ""))
        for panel in (self.pin_panel, self.receiver_panel):
            panel.run_label.show_run(self.workspace.case.currentIndex(), labels)
        if case:
            self._case_key = case.case
            if self.workspace.case.count() > 1:
                self.results.set_case(self.workspace.case.currentIndex())
            # Update labels in place. A finishing simulation must not tear down
            # a symbol while it is being dragged.
            values = dict(case.case.values)
            shown = apply_case(self.topo, case.case) if values else self.topo
            for b in shown.blocks:
                item = self.scene.blocks.get(b.id)
                if item is not None:
                    item.swept_length_mm = values.get(f"{b.id}.length_mm")
                    item.summary = case.lines.get(b.id) or block_summary(b)
                    item.update()
        self.results.set_baseline(self.baseline if comparing else None)
        reference = matching_case(self.baseline, case) if comparing and case else None
        note = ""
        diff = []
        if comparing and self._baseline_topo is not None:
            diff = changes(self._baseline_topo, self.topo)
            note = diff[0] if diff else "A pinned. Edit a parameter to compare."
            if len(diff) > 1:
                note += f"  (+{len(diff) - 1} more)"
            if self.baseline and self.baseline.original_board:
                note = "A = original board. " + note
            if case and not reference:
                note = "No matching A run for this corner and sweep point."
        if not case and self._run_blocker:
            note = self._run_blocker
        elif not case:
            note = "Run (F5) to update B. A is pinned." if comparing else "Run (F5) to simulate."
        elif case.error:
            note = "Run failed. See Messages."
        self.receiver_panel.note.setToolTip(plain("\n".join(diff)))
        self.receiver_panel.display(case, reference, comparing=comparing, note=note,
                                    nets=self.topo.net_names())
        stats = measurements(case) if self.mode != "Draft" else {}
        self.scene.set_badges({bid: badge(m) for bid, m in stats.items()})
        self._on_selection()

    def _selection_changed(self) -> None:
        self._pins.clear()
        self._on_selection()
        if self.topo.board_key:
            from fysa.viewer.board_link import show_on_board
            show_on_board(self.topo, self.scene.selected_block_ids())

    def _show_on_board(self, bid: str | None = None) -> None:
        from fysa.viewer.board_link import show_on_board
        ids = [bid] if bid else self._pins or self.scene.selected_block_ids()
        if not ids or not show_on_board(self.topo, ids, zoom=True):
            self.statusBar().showMessage("Select an extracted block and open the matching "
                                         "board revision in Board mode.", 7000)

    def _body_pressed(self, bid: str) -> None:
        if self._pins:
            self._selection_changed()
        if self.mode != "Draft" and bid and self.topo.has_block(bid):
            b = self.topo.block(bid)
            panel = self.results.pdn_panel
            if b.type == "pdn" and panel.group.findText(bid) >= 0:
                panel.group.setCurrentText(bid)
                self.results.tabs.setCurrentWidget(panel)
            elif b.type == "rail" and b.p("pdn_group"):
                panel.select_rail(bid)

    def _probe_pin(self, ref: str, additive: bool) -> None:
        """Pin clicks never select deletable items. Dragging from a pin stays wire mode."""
        pins = self._pins.copy() if additive else []
        if ref in pins:
            pins.remove(ref)
        else:
            pins.append(ref)
        self.scene.clear_for_probe()
        self._pins = pins
        if self.topo.board_key:
            from fysa.viewer.board_link import show_on_board
            show_on_board(self.topo, pins)
        self.results.follow_box.setChecked(True)
        self.results.tabs.setCurrentIndex(0)
        if self.mode == "Draft":
            self.set_mode("Probe")
        else:
            self._on_selection()

    def _highlight_pin(self, ref: str) -> None:
        bid, _, name = ref.partition(".")
        item = self.scene.blocks.get(bid)
        if item and name in ("die", "ami"):
            # Internal models belong to a buffer. Locate its external terminal
            # while retaining the actual die / AMI label in the waveform view.
            ref = f"{bid}.out" if item.block.type == "driver" else f"{bid}.in"
        self.scene.highlight_probe(ref)

    def _probe_colours(self, colours: dict[str, str]) -> None:
        mapped = {}
        if self.mode != "Draft":
            for ref, colour in colours.items():
                bid, _, pin = ref.partition(".")
                item = self.scene.blocks.get(bid)
                if item is not None and pin in ("die", "ami"):
                    pad = "out" if item.block.type == "driver" else "in"
                    mapped.setdefault(f"{bid}.{pad}", colour)
                else:
                    mapped[ref] = colour
        self.scene.set_probe_colours(mapped)
        self.pin_panel.recolour(colours)

    def _show_stackup(self) -> None:
        bid = self.inspector.block_id
        active = self.inspector_pane.currentWidget() is not self.receiver_panel
        block = self.topo.block(bid) if active and bid and self.topo.has_block(bid) else None
        self.stackup_readout.show_line(block, self._current_case())

    def _on_selection(self) -> None:
        def exists(ref: str) -> bool:
            bid, _, pin = ref.partition(".")
            item = self.scene.blocks.get(bid)
            return item is not None and pin in item.pin_geo

        self._pins = [ref for ref in self._pins if exists(ref)]
        self.scene.pin_probe_selection(self._pins)
        ids = self.scene.selected_block_ids()
        if self._pins:
            ids = list(dict.fromkeys(ref.partition(".")[0] for ref in self._pins))
        bid = ids[0] if len(ids) == 1 else None
        case = self._current_case()
        block = self.topo.block(bid) if bid and self.topo.has_block(bid) else None
        focus = QApplication.focusWidget()
        if (bid != self.inspector.block_id or self.inspector.topo is not self.topo
                or not isinstance(focus, QLineEdit) or not self.inspector.isAncestorOf(focus)):
            self.inspector.show_block(self.topo, bid)
        # A width mismatch can prevent the next run. Always show the current
        # configured line instead of leaving an earlier computed result visible.
        summary = ""
        if block and not (block.type == "tline" and block.p("definition") == "stackup"):
            if block.type == "receiver":
                summary = vin_readout(self.receiver_panel.latest.get(block.id))
            elif block.type == "pdn":
                summary = (case.pdn_summaries.get(block.id) if case else None) or (
                    "Assign ports using Supply rail properties. Run Accurate (F5) "
                    "for switching noise.")
            elif block.type == "rail" and (block.p("pdn_file") or block.p("pdn_group")):
                summary = (case.pdn_summaries.get(block.id) if case else None) or (
                    "Run (F5) to check the PDN port. Enter only additional R, L and C.")
            elif case and block.id in case.lines:
                summary = f"Computed · {case.lines[block.id]}"
            elif block.type == "via" or (block.type == "tline"
                                         and block.p("definition") == "simple"):
                summary = f"Configured · {block_summary(block)}"
        self.inspector.show_summary(summary)
        self._show_stackup()
        delay = case.line_delays_s.get(bid) if case and bid and not case.error else None
        self.workspace.edit.show_block(self.topo, block, delay)
        probes: list[str] = []
        if case and not case.error and self.mode != "Draft":
            if self._pins:
                probes = [k for k in self._pins if k in case.probes]
            else:
                selected = set(ids)
                # Body picks retain the differential measurement. Only pin
                # and wire picks request individual conductor voltages.
                probes = [k for k in case.probes if k.partition(".")[0] in selected
                          and not k.endswith((".p", ".n"))]
            for wire in self.scene.selected_wires():
                ends = [k for k in (wire.a, wire.b) if k in case.probes]
                if ends:
                    probes.append(next((k for k in ends if k in self.results.thresholds), ends[0]))
            if block is not None and block.type in ("tline", "coupled", "via"):
                # Keep the receiver overview in sync without relabelling a
                # physical pin as a connected receiver's input.
                for wire in self.scene.wires:
                    for output, load in ((wire.a, wire.b), (wire.b, wire.a)):
                        if (output.startswith(f"{block.id}.b")
                                and (output in probes or port_ref(output) in probes)
                                and port_ref(load) in self.results.thresholds):
                            self.receiver_panel.focus_receiver(load.partition(".")[0])
            for name in probes:
                self.receiver_panel.focus_receiver(name.partition(".")[0])
        self.results.set_focus(probes)
        self._probe_colours(self.results.probe_colours)
        self.pin_panel.show_pins(case, probes, bid, self.mode == "Compare", self.results.probe_colours)

    def _on_context(self, block_id: str, pos) -> None:
        if not self.topo.has_block(block_id):
            return
        b = self.topo.block(block_id)
        menu = QMenu(self)
        a_locate = None
        if self.topo.board_key and b.origin.get("nets"):
            a_locate = menu.addAction("Show on Board")
            menu.addSeparator()
        a_rename = menu.addAction("Rename…")
        a_dup = menu.addAction("Duplicate")
        a_del = menu.addAction("Delete")
        a_diff = a_src = a_ibis = a_en = None
        if b.type in ("driver", "receiver", "tline", "via"):
            menu.addSeparator()
            a_diff = menu.addAction("Differential")
            a_diff.setCheckable(True)
            a_diff.setChecked(b.is_diff)
        if b.type in ("driver", "receiver"):
            a_src = menu.addAction("Use IBIS model" if b.p("source") == "ideal"
                                   else "Use ideal model")
            a_ibis = menu.addAction("Choose IBIS Model…")
        if b.type == "driver":
            a_en = menu.addAction("Driving")
            a_en.setCheckable(True)
            a_en.setChecked(bool(b.p("enabled")))
        chosen = menu.exec(pos)
        if chosen is None:
            return
        if chosen == a_locate:
            self._show_on_board(block_id)
        elif chosen == a_rename:
            new, ok = QInputDialog.getText(self, "Rename", "Name", text=block_id)
            if ok and new.strip():
                self._on_rename(block_id, new.strip())
        elif chosen == a_dup:
            self.scene.select_block(block_id)
            self.duplicate()
        elif chosen == a_del:
            self._on_delete([block_id], [])
        elif chosen == a_diff:
            self._on_param(block_id, "diff", not b.is_diff)
        elif chosen == a_src:
            self._on_param(block_id, "source", "ibis" if b.p("source") == "ideal" else "ideal")
        elif chosen == a_ibis:
            self.choose_ibis(block_id)
        elif chosen == a_en:
            self._on_param(block_id, "enabled", not b.p("enabled"))

    def _select_all(self) -> None:
        for item in self.scene.blocks.values():
            item.setSelected(True)

    def _relayout(self) -> None:
        self.commit("Re-layout", lambda t: auto_layout(t), rerun=False)
        self.view.fit()

    # --- clipboard -------------------------------------------------------------------

    def _selection_json(self) -> str | None:
        ids = set(self.scene.selected_block_ids())
        if not ids:
            return None
        d = self.topo.to_dict()
        d.pop("board_reference", None)
        d.pop("board_key", None)
        d["notes"] = ""
        d["blocks"] = [b for b in d["blocks"] if b["id"] in ids]
        for b in d["blocks"]:
            origin = b.pop("origin", {})
            if "geometry" in origin:
                b["origin"] = {"geometry": origin["geometry"]}
        d["wires"] = [w for w in d["wires"]
                      if w[0].split(".")[0] in ids and w[1].split(".")[0] in ids]
        d["sweeps"] = []
        return json.dumps(d)

    def copy_selection(self) -> None:
        text = self._selection_json()
        if text is None:
            return
        md = QMimeData()
        md.setData(_CLIP_MIME, text.encode())
        md.setText(text)
        QApplication.clipboard().setMimeData(md)

    def paste(self, text: str | None = None) -> None:
        if text is None:
            md = QApplication.clipboard().mimeData()
            if md is None or not md.hasFormat(_CLIP_MIME):
                return
            text = bytes(md.data(_CLIP_MIME).data()).decode()
        try:
            src = Topology.from_dict(json.loads(text))
        except (ValueError, KeyError):
            return
        new_ids: list[str] = []

        def fn(t: Topology) -> None:
            rename: dict[str, str] = {}
            for b in src.blocks:
                nid = b.id if not t.has_block(b.id) and b.id not in rename.values() \
                    else t.new_id(b.type)
                while t.has_block(nid):
                    nid = t.new_id(b.type)
                rename[b.id] = nid
                pos = (b.pos[0] + 40, b.pos[1] + 40) if b.pos else None
                copy = t.add_block(b.type, pos, dict(b.params), nid)
                if "geometry" in b.origin:
                    copy.origin["geometry"] = b.origin["geometry"]
                new_ids.append(nid)
            # Supply links are logical associations, separate from schematic wires.
            # Resolve after every new id is known, including forward references.
            for nid in new_ids:
                copied = t.block(nid)
                key = {"driver": "rail", "rail": "pdn_group"}.get(copied.type)
                if key and copied.p(key) in rename:
                    copied.params[key] = rename[copied.p(key)]
            for a, c in src.wires:
                ra = rename[a.split(".")[0]] + a[len(a.split(".")[0]):]
                rc = rename[c.split(".")[0]] + c[len(c.split(".")[0]):]
                t.connect(ra, rc)
        if self.commit("Paste", fn):
            self.scene.clearSelection()
            for nid in new_ids:
                if nid in self.scene.blocks:
                    self.scene.blocks[nid].setSelected(True)

    def duplicate(self) -> None:
        text = self._selection_json()
        if text is not None:
            self.paste(text)

    # --- IBIS -------------------------------------------------------------------------

    def choose_ibis(self, block_id: str) -> None:
        if not self.topo.has_block(block_id):
            return
        b = self.topo.block(block_id)
        cur = self.topo.resolve(b.p("ibis_file"))
        dlg = IbisPicker(self, file=str(cur) if cur else "", model=str(b.p("ibis_model")),
                         drivers_only=b.type == "driver" and bool(b.p("enabled")),
                         base_dir=self.topo.path.parent if self.topo.path else None)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.model or not dlg.file:
            return
        file, model, paired = dlg.file, dlg.model, dlg.paired

        def fn(t: Topology) -> None:
            blk = t.block(block_id)
            blk.params["source"] = "ibis"
            blk.params["ibis_file"] = file
            blk.params["ibis_model"] = model
            if paired and not blk.is_diff:
                blk.params["diff"] = True
        self.commit(f"{block_id} IBIS model", fn)
        self._on_selection()
        if paired and not b.is_diff:
            self.statusBar().showMessage(f"{model} is a differential pair in its file: "
                                         f"{block_id} is now differential", 8000)

    # --- dialogs -----------------------------------------------------------------------

    def edit_stimulus(self) -> None:
        """The stimulus and run settings are on the Settings tab."""
        self.tabs.setCurrentIndex(self._tab_settings)
        self.settings_tab.focus_stimulus()

    def _on_settings(self, settings: dict, stimulus: dict) -> None:
        """The Settings tab's simulation and stimulus settings, as one edit."""
        def fn(t: Topology) -> None:
            t.settings.update(settings)
            t.settings.setdefault("stimulus", {}).update(stimulus)
        self.commit("Settings", fn)
        self._sync_controls()

    def apply_theme(self) -> None:
        """After a theme switch: the drawings and tables that hold its colours."""
        self.refresh(rerun=False)
        self.results.redraw()
        self.results.draw_eye()

    def edit_sweeps(self, focus: str | None) -> None:
        dlg = SweepsDialog(self.topo, focus, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        sweeps = dlg.sweeps

        def fn(t: Topology) -> None:
            t.sweeps = sweeps
        self.commit("Sweeps", fn)
        self._sync_controls()
        self._on_selection()

    def _on_engine(self, _i: int) -> None:
        key = self.engine_combo.currentData()
        self.topo.settings["engine"] = key
        self._mark_dirty()
        self._sync_controls()
        self.refresh(rerun=True)

    def _on_corner(self, _i: int) -> None:
        self.topo.settings["corner"] = self.corner_combo.currentData()
        self._mark_dirty()
        self._sync_controls()
        self.refresh(rerun=True)

    def _on_mask(self, choice: MaskChoice) -> None:
        """Another eye mask: the eyes simulated already are held to it."""
        self.commit("Eye mask", lambda t: t.settings.update(eye_mask=choice.to_dict()),
                    rerun=False)
        if self.result is not None:
            judge_masks(self.result, self.topo)
            self.results.masks_changed()

    def _mark_dirty(self) -> None:
        self.setWindowModified(True)
        self._dirty_settings = True

    def show_help(self) -> None:
        self.tabs.setCurrentIndex(self._tab_help)

    # --- running -------------------------------------------------------------------------

    def _run_or_stop(self) -> None:
        if self._thread is None:
            self._manual_run()
        else:
            self.stop()

    def _manual_run(self) -> None:
        # F5 and the Run button can arrive while an editor still has focus.
        focus = QApplication.focusWidget()
        if isinstance(focus, QLineEdit) and self.isAncestorOf(focus):
            if focus in self.workspace.edit.fields and focus.isModified():
                focus.returnPressed.emit()
            focus.clearFocus()
            # Inspector edits are queued to let the field finish before a rebuild.
            QApplication.sendPostedEvents(self, QEvent.Type.MetaCall)
        self.run()

    def _sync_run_button(self) -> None:
        running = self._thread is not None
        stopping = running and self._worker is not None and self._worker.cancelled and not self._pending
        self.run_btn.setIcon(self.stop_act.icon() if running else self.run_act.icon())
        self.run_btn.setText("Stopping…" if stopping else "Stop" if running else "Run")
        self.run_btn.setToolTip("Stop the simulation (Esc)" if running else "Run the simulation (F5)")
        self.run_btn.setEnabled(not stopping)

    def run(self, *, auto: bool = False, compare_board: bool = False) -> None:
        self._live_timer.stop()
        if auto and not self.auto_run.isChecked():
            return
        if not auto and self.mode == "Draft":
            self._open_probe = True
        probs = self.topo.problems()
        if probs:
            self._show_state(probs)
            if not auto:
                self.tabs.setCurrentIndex(self._tab_messages)
            return
        if self._thread is not None:
            if self._worker is not None:
                self._worker.cancelled = True
            self._pending = "board" if compare_board else "auto" if auto else "manual"
            self._sync_run_button()
            return
        self._gen += 1
        gen = self._gen
        self._running_gen = gen
        topo = self.topo.copy()
        self._thread = QThread(self)
        if self.mode == "Compare" and self._board_run_outdated():
            compare_board = True
        self._worker = _RunWorker(topo, gen, compare_board=compare_board)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.done.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._on_thread_finished)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.state_label.setText("Running…")
        self.state_label.setStyleSheet(f"color: {_T()['accent']};")
        self._sync_run_button()
        self._thread.start()

    def _cancel_obsolete(self) -> None:
        # A worker may already have posted done() when a model is edited or replaced.
        self._running_gen = -1
        self.stop()

    def stop(self) -> None:
        self._live_timer.stop()
        self._pending = None
        if self._worker is not None:
            self._worker.cancelled = True
            self._sync_run_button()

    def _on_progress(self, msg: str, frac: float) -> None:
        self.progress.setValue(int(frac * 1000))
        if msg and msg != "done":
            self.statusBar().showMessage(msg)

    def _on_done(self, res: RunResult, gen: int) -> None:
        if gen != self._running_gen:
            return
        self.result = res
        if res.mask_choice != MaskChoice.from_dict(self.topo.setting("eye_mask")):
            judge_masks(res, self.topo)            # changed while this ran
        thresholds, defaults = result_probes(self.topo, res)
        self.results.set_result(res, thresholds, defaults)
        self.summaries = {b.id: block_summary(b, res) for b in self.topo.blocks}
        self.inspector.update_ibis(self.topo)          # the run has read the IBIS files
        with QSignalBlocker(self.workspace.case):
            self.workspace.case.clear()
            for cr in res.cases:
                self.workspace.case.addItem(cr.case.label)
            index = next((i for i, cr in enumerate(res.cases) if cr.case == self._case_key),
                         next((i for i, cr in enumerate(res.cases) if not cr.error), 0))
            self.workspace.case.setCurrentIndex(index)
        if self._worker is not None and self._worker.reference_run is not None:
            self.baseline = self._worker.reference_run
            self._baseline_topo = self._worker.reference
            self.set_mode("Compare")
        elif self._open_probe and self.mode == "Draft" and any(not c.error for c in res.cases):
            self.set_mode("Probe")
        else:
            self._update_workspace()
        fails = sum(1 for cr in res.cases for m in cr.metrics if m.passed is False)
        errs = sum(1 for cr in res.cases if cr.error)
        t = _T()
        if errs:
            self.state_label.setText(plain(f"{errs} run(s) failed - see Messages"))
            self.state_label.setStyleSheet(f"color: {t['err']}; font-weight: 600;")
        elif fails:
            # HTML on purpose, with nothing from the design in it.
            self.state_label.setText(f"FAIL: {fails} receiver result(s) - see "
                                     f"<a href='table' style='color: {t['err']}'>Table</a>")
            self.state_label.setStyleSheet(f"color: {t['err']}; font-weight: 600;")
        else:
            self.state_label.setText(plain(f"Pass - {len(res.cases)} run(s), {res.elapsed_s:.2f} s"))
            self.state_label.setStyleSheet(f"color: {t['ok']}; font-weight: 600;")
        self._show_state([])
        engine_label = self.engine_combo.currentText()
        self.statusBar().showMessage(f"{engine_label} · {len(res.cases)} run(s) in "
                                     f"{res.elapsed_s:.2f} s", 6000)
        if self._ibis_said:
            self._say_ibis(self._ibis_said)
            self._ibis_said = ""
        self.run_finished.emit()

    def _on_failed(self, msg: str, gen: int) -> None:
        if gen != self._running_gen:
            return
        if msg:
            from fysa.viewer.messages_tab import record
            self.messages.set_records([record(logging.ERROR, "Run", f"Run failed: {msg}")])
            self.tabs.setCurrentIndex(self._tab_messages)
            self.state_label.setText("Run failed - see Messages")
            self.state_label.setStyleSheet(f"color: {_T()['err']}; font-weight: 600;")
        else:
            self.state_label.setText("Stopped")
        self.run_finished.emit()

    def _on_thread_finished(self) -> None:
        self._thread = None
        self._worker = None
        self.progress.setVisible(False)
        self._sync_run_button()
        if self._pending:
            pending, self._pending = self._pending, None
            self.run(auto=pending == "auto", compare_board=pending == "board")

    def wait_idle(self, ms: int = 120000) -> bool:
        """Process events until no run is going or due (tests)."""
        from PySide6.QtCore import QCoreApplication, QElapsedTimer
        t = QElapsedTimer()
        t.start()
        while t.elapsed() < ms:
            QCoreApplication.processEvents()
            if (self._thread is None and not self._live_timer.isActive() and not self._pending
                    and not self._ibis_reads):
                return True
        return False

    # --- files -------------------------------------------------------------------------

    def _confirm_discard(self) -> bool:
        if not self.isWindowModified():
            return True
        r = QMessageBox.question(
            self, "SI Lab", plain(f"Save changes to {self.topo.name}?"),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        return r == QMessageBox.StandardButton.Discard

    def new_blank(self) -> None:
        if not self._confirm_discard():
            return
        self.set_topology(make_template("blank"), path=None)
        self.setWindowModified(False)

    def _open_pdn(self, path: Path, *, guide: bool = False) -> None:
        from fysa.examples import working_copy
        from fysa.viewer.prelayout.pdn_editor import show_tutorials

        if not guide and not self._confirm_discard():
            return
        try:
            workspace = working_copy(path)
            if guide:
                show_tutorials(self, workspace.parent)
            else:
                self.open_file(workspace)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Multiport PDN examples", plain(str(exc)))

    def open_dialog(self) -> None:
        if not self._confirm_discard():
            return
        start = str(self.topo.path.parent) if self.topo.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Open SI Lab Design", start, FILE_FILTER)
        if path:
            self.open_file(Path(path))

    def open_file(self, path: Path) -> bool:
        apply_allowed_shares()
        try:
            while True:
                try:
                    topo = Topology.load(path)
                    break
                except OtherComputerError as e:
                    # One share at a time: the next pass finds the next.
                    if not e.share or not ask_shares(self, path.name, [e.share]):
                        return False
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Open SI Lab Design", plain(f"{path}\n\n{e}"))
            return False
        self.set_topology(topo, path=path)
        self.setWindowModified(False)
        _remember(path)
        return True

    def save(self) -> bool:
        if self.topo.path is None:
            return self.save_as()
        return self._write(self.topo.path)

    def save_as(self) -> bool:
        start = str(self.topo.path) if self.topo.path else f"{self.topo.name}{EXTENSION}"
        path, _ = QFileDialog.getSaveFileName(self, "Save SI Lab Design", start, FILE_FILTER)
        if not path:
            return False
        p = Path(path)
        if not p.suffix:
            p = p.with_suffix(EXTENSION)
        return self._write(p)

    def _write(self, path: Path) -> bool:
        try:
            if self.topo.name in ("Untitled", "") or self.topo.path is None:
                self.topo.name = self.topo.name if self.topo.name not in ("Untitled", "") \
                    else path.stem
            self.topo.save(path)
        except OSError as e:
            QMessageBox.warning(self, "Save SI Lab Design", plain(f"{path}\n\n{e}"))
            return False
        self.undo.setClean()
        self.setWindowModified(False)
        self._update_title()
        _remember(path)
        self.statusBar().showMessage(f"Saved {path}", 5000)
        return True

    def _export_csv(self) -> None:
        self.results._export_csv()

    def export_pdf(self, path: Path | None = None) -> Path | None:
        """The last run as a PDF report (asks where, unless *path*)."""
        if self.result is None:
            QMessageBox.information(self, "Export Report", "Run the topology first (F5).")
            return None
        if path is None:
            start = (self.topo.path.with_suffix(".pdf") if self.topo.path
                     else Path(f"{self.topo.name}.pdf"))
            chosen, _ = QFileDialog.getSaveFileName(self, "Export Report", str(start),
                                                    "PDF (*.pdf);;HTML (*.html)")
            if not chosen:
                return None
            path = Path(chosen)
        from fysa.prelayout.report import write_report
        from fysa.viewer.prelayout.schematic import render_png
        try:
            png = render_png(self.topo, self.summaries)
            out = write_report(self.topo, self.result, path, schematic_png=png)
        except OSError as e:
            QMessageBox.warning(self, "Export Report", plain(f"{path}\n\n{e}"))
            return None
        self.statusBar().showMessage(f"Wrote {out}", 6000)
        return out

    def _open_board(self) -> None:
        from fysa.viewer.launcher import DESIGN_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "Open Design", "", DESIGN_FILTER)
        if path:
            self._open_window(Path(path))

    def _open_recent(self) -> None:
        from fysa.viewer.recent_panel import RecentDialog
        RecentDialog(self, opener=self._open_window).exec()

    def _open_example(self) -> None:
        from fysa.viewer.example_open import choose_example
        choose_example(self, whatif=True, opener=self._open_window)

    def _open_window(self, path: Path, clean: bool = False) -> None:
        """Open an SI Lab design or a board (from the Recent list or the
        examples) in a window of its own."""
        if path.suffix.lower() == ".whatif":
            open_whatif_window(path)
            return
        from fysa.viewer.window import FysaWindow
        win = FysaWindow()
        win.show()
        win.open_design(path, clean=clean)
        _open_windows.append(win)

    def _close_to_launcher(self) -> None:
        from fysa.viewer.launcher import close_to_launcher
        close_to_launcher(self)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._confirm_discard():
            event.ignore()
            return
        if self.topo.board_key:
            from fysa.viewer.board_link import show_on_board
            show_on_board(self.topo, [])
        self.stop()
        self._live_timer.stop()
        self._ibis_timer.stop()
        self._ibis_reads.clear()
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(5000)
        super().closeEvent(event)


_CAUTION = ("possible double counting", "legacy fypa file", "missing fypa", "ibis not used", "inferred",
            "omitted", "no value", "no voltage", "unavailable",
            "vin fail", "not run", "would conduct", "fewer than", "not found", "left out", "skew",
            "not modelled", "is not", "its model is", "held", "scaled", "limited", "cannot", "no library")


def _note_level(note: str) -> int:
    """A run note's level: a caution (something not modelled or not run, a
    limit that bit) is a warning, the rest information."""
    low = note.lower()
    return logging.WARNING if any(c in low for c in _CAUTION) else logging.INFO


def _split_source(text: str, default: str) -> tuple[str, str]:
    """``"U2: the message"`` -> ``("U2", "the message")``; the source is
    a block name (or a run label) before the first colon."""
    head, sep, rest = text.partition(": ")
    if sep and head and len(head) <= 40 and " " not in head.strip():
        return head.strip(), rest
    return default, text


#: The run controls' colours: a green play, a red stop.
RUN_GREEN = "#2fb344"
STOP_RED = "#d63939"


def _shape_icon(colour: str, draw) -> QIcon:
    """A small icon of one shape, drawn at 16, 24 and 32 px: shaded from a
    lighter top to *colour*, with a thin near-black outline."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap
    icon = QIcon()
    base = QColor(colour)
    for size in (16, 24, 32):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        grad = QLinearGradient(QPointF(0, size * 0.2), QPointF(0, size * 0.8))
        grad.setColorAt(0.0, base.lighter(135))
        grad.setColorAt(1.0, base.darker(110))
        p.setBrush(QBrush(grad))
        pen = QPen(QColor("#111111"), max(1.0, size / 22))
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        draw(p, size)
        p.end()
        icon.addPixmap(pm)
    return icon


def run_icon() -> QIcon:
    """Run: a green play triangle."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPolygonF

    def draw(p, n):
        p.drawPolygon(QPolygonF([QPointF(n * 0.28, n * 0.21), QPointF(n * 0.80, n * 0.5),
                                 QPointF(n * 0.28, n * 0.79)]))
    return _shape_icon(RUN_GREEN, draw)


def stop_icon() -> QIcon:
    """Stop: a red square."""
    from PySide6.QtCore import QRectF

    def draw(p, n):
        p.drawRoundedRect(QRectF(n * 0.24, n * 0.24, n * 0.52, n * 0.52), n * 0.07, n * 0.07)
    return _shape_icon(STOP_RED, draw)


def _quit() -> None:
    from fysa.viewer.launcher import quit_app
    quit_app()


def _remember(path: Path) -> None:
    try:
        from fysa.viewer.prefs import add_recent_design
        add_recent_design(str(path.resolve()))
    except Exception as e:  # noqa: BLE001
        log.debug("could not record a recent file: %s", e)


def result_probes(topo: Topology, res: RunResult
                  ) -> tuple[dict[str, tuple[float, float, bool]], list[str]]:
    """Receiver probes with their thresholds, and the probes to tick first
    (receivers and driving pins)."""
    thresholds: dict[str, tuple[float, float, bool]] = {}
    for cr in res.cases:
        for m in cr.metrics:
            if m.probe and m.probe not in thresholds:
                thresholds[m.probe] = (m.vinh, m.vinl, m.diff)
    defaults = list(thresholds)
    for b in topo.blocks:
        if b.type == "driver" and b.p("enabled"):
            defaults.append(f"{b.id}.out")
    return thresholds, defaults

