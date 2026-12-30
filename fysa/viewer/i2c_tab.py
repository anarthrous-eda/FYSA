"""The I2C tab: every I2C bus of the board against the standard at 100 kHz,
400 kHz and 1 MHz (:mod:`fysa.sim.i2c`).

The upper table has a row for each bus and speed: the verdict, the slowest
rise, the pull-up and what it would have to be. Below it, for the row
picked: the clock and data waveforms, every check, and the devices. A
device's leakage and capacitance, and the bus's supply, pull-up and off-board
capacitance, are typed in here and saved with the project.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSplitter,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.i2c_bus import I2cSetup
from fysa.sim.i2c import (
    ABOUT,
    LINES,
    SCL,
    SDA,
    BusResult,
    ModeResult,
    change_text,
    fmax_text,
    hz_text,
    ohm_text,
    range_text,
    value_text,
    waveforms,
)
from fysa.units import parse_si_value
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_tabs import _item, _num, _SimTab, _Table

BUS_COLUMNS = ["Bus", "Speed", "Verdict", "Rise time (ns)", "Rise limit (ns)", "Margin (%)",
               "Capacitance (pF)", "Pull-up now", "Pull-up range", "Change", "Highest clock"]
CHECK_COLUMNS = ["Check", "Line", "Value", "Limit", "Margin (%)", "Status", "Detail"]
DEVICE_COLUMNS = ["Part", "Line", "Value", "Role", "Leakage (µA)", "Leakage from",
                  "Capacitance (pF)", "Capacitance from", "Clock rating", "Source"]
_LEAK, _CAP = 4, 6
#: Editable device columns: the project's key and its scale to SI units.
_EDITS = {_LEAK: ("leak_a", 1e-6), _CAP: ("c_f", 1e-12)}


def _i2c_job(*, board, project, xnets, settings, models, copper, progress):
    from fysa.sim.i2c import run_i2c
    return run_i2c(board, project, xnets, settings=settings, models=models, copper=copper,
                   progress=progress)


def _both(texts: dict[str, str]) -> str:
    """One text when SCL and SDA say the same, else both."""
    a, b = texts[SCL], texts[SDA]
    return a if a == b else f"SCL {a}; SDA {b}"


class I2cTab(_SimTab):
    netPicked = Signal(str)
    #: The project's ``i2c`` section was edited here.
    setupChanged = Signal()

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Check I2C buses", parent)
        self._filling = False
        self._copper = None
        self._keep: str | None = None
        #: An edit came in during a run: run again when it ends.
        self._again = False
        #: A result that came in while a device's figure was being typed.
        self._held = None
        split = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.buses = _Table(BUS_COLUMNS, (3, 4, 5, 6), "I2C buses", self)
        tl.addLayout(self.buses.bar("Buses at each speed"))
        tl.addWidget(self.buses.table)
        self.buses.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(top)

        low = QWidget()
        ll = QVBoxLayout(low)
        ll.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.bus_label = QLabel("<b>Bus</b>")
        row.addWidget(self.bus_label)
        self.inputs: dict[str, QLineEdit] = {}
        for key, label, hint, tip in (
                ("vdd_v", "Supply (V)", "from the board", "The supply the pull-ups go to"),
                ("pullup_ohm", "Pull-up on each line (Ω)", "from the board",
                 "Used in place of the board's own pull-ups, for example 2.2k"),
                ("extra_f", "Off-board (pF)", "0", "Cable and off-board devices, on each line")):
            row.addWidget(QLabel(label))
            e = QLineEdit()
            e.setPlaceholderText(hint)
            e.setToolTip(plain(f"{tip}. Empty: back to FYSA's own."))
            e.setMaximumWidth(110)
            e.setEnabled(False)
            e.editingFinished.connect(self._on_bus_input)
            row.addWidget(e)
            self.inputs[key] = e
        row.addStretch(1)
        ll.addLayout(row)
        self.views = QTabWidget()
        self.wave_plot = PlotCanvas()
        self.views.addTab(self.wave_plot, "Waveform")
        self.checks = _Table(CHECK_COLUMNS, (4,), "I2C checks", self)
        self.views.addTab(self._pane(self.checks, "Checks at this speed"), "Checks")
        self.devices = _Table(DEVICE_COLUMNS, (_LEAK, _CAP), "I2C devices", self)
        self.devices.table.itemChanged.connect(self._on_device_edit)
        self.devices.table.itemDelegate().closeEditor.connect(
            lambda *_: QTimer.singleShot(0, self, self._show_held))
        self.views.addTab(self._pane(
            self.devices, "Devices (double-click a leakage or capacitance to type it in)"),
            "Devices")
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.views.addTab(self.notes, "Notes")
        ll.addWidget(self.views, 1)
        split.addWidget(low)
        split.setSizes([300, 400])
        self.body.addWidget(split)

    @staticmethod
    def _pane(table: _Table, title: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(table.bar(title))
        lay.addWidget(table.table)
        return w

    # --- running ----------------------------------------------------------------------

    def run(self) -> None:
        self._copper = None
        self._go()

    def _go(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._again, self._held = False, None
        self._keep = self.buses.selected_key()
        self._start(_i2c_job, board=w.board, project=w.project, xnets=w.xnets,
                    settings=self.settings(), models=self.models(), copper=self._copper)

    def clear(self) -> None:
        super().clear()
        self._copper = self._keep = self._held = None
        self._again = False
        self._filling = True
        for t in (self.buses, self.checks, self.devices):
            t.fill([], [])
        self._filling = False
        self.notes.setText("")
        self._show_inputs(None)

    def _on_finished(self) -> None:
        super()._on_finished()
        if self._again:
            self._go()

    def _show_held(self) -> None:
        if self._held is not None:
            self._on_done(self._held)

    def _on_done(self, res) -> None:
        if self.devices.table.state() == QAbstractItemView.State.EditingState:
            self._held = res            # filling the table would close the editor
            return
        self._held = None
        self.result = res
        self._copper = res.copper
        rows, keys = [], []
        for b in res.buses:
            for m in b.modes:
                worst = max(m.rise.values(), key=lambda e: e.seconds, default=None)
                cb = max(r.cb_f for r in b.lines.values()) * 1e12
                if worst is None:
                    rise = [_item("-"), _item(_num(m.mode.tr_max * 1e9), m.mode.tr_max * 1e9),
                            _item("-")]
                else:
                    left = min(c.margin for c in m.checks if c.name == "Rise time") * 100
                    rise = [_item(value_text(worst.seconds, "s").removesuffix(" ns"),
                                  worst.seconds * 1e9),
                            _item(_num(m.mode.tr_max * 1e9), m.mode.tr_max * 1e9),
                            _item(f"{left:+.0f}", left)]
                rows.append([
                    _item(b.name), _item(hz_text(m.mode.f_hz), m.mode.f_hz),
                    status_item(m.verdict), *rise, _item(_num(cb), cb),
                    _item(_both({k: ohm_text(m.pullup[k].now) for k in LINES})),
                    _item(_both({k: range_text(m.pullup[k]) for k in LINES})),
                    _item(_both({k: change_text(m.pullup[k]) for k in LINES})),
                    _item(fmax_text(b))])
                keys.append(f"{b.name}\n{m.mode.key}")
        self.buses.fill(rows, keys)
        if not res.buses:
            self.wave_plot.clear("No I2C bus on this board.")
            self.status.setText(plain(" ".join(res.notes)))
            self.kpi.set_tiles([])
            self.computed.emit()
            return
        judged = [b for b in res.buses if b.verdict != "UNCHECKED"]
        bad = [b for b in judged if b.verdict == "FAIL"]
        fast = [b for b in judged if b.modes[1].verdict in ("PASS", "WARN")]
        open_ = len(res.buses) - len(judged)
        self.kpi.set_tiles([
            (str(len(res.buses)), "I2C buses", ""),
            (str(len(judged) - len(bad)), "within the limits at 100 kHz",
             good_tone(len(judged) - len(bad))),
            (str(len(fast)), "also at 400 kHz", good_tone(len(fast))),
            (str(len(bad)), "over a limit at 100 kHz", bad_tone(len(bad), len(judged), "fail")),
            (str(open_), "without a known pull-up", "warn" if open_ else "")])
        self.status.setText(plain(ABOUT))
        self.computed.emit()
        keep = self._keep
        self.buses.select_keys([keep if keep is not None and keep in keys else keys[0]])

    def statuses(self) -> dict[str, str]:
        if self.result is None:
            return {}
        return {n: b.verdict for b in self.result.buses for n in b.nets
                if b.verdict != "UNCHECKED"}

    # --- the picked row ---------------------------------------------------------------

    def _picked(self) -> tuple[BusResult, ModeResult] | None:
        key = self.buses.selected_key()
        if key is None or self.result is None:
            return None
        name, mode = key.split("\n")
        for b in self.result.buses:
            if b.name == name:
                return b, next(m for m in b.modes if m.mode.key == mode)
        return None

    def _show_inputs(self, b: BusResult | None) -> None:
        own = I2cSetup.of(self.main.project).buses.get(b.name, {}) if b is not None else {}
        self.bus_label.setText(plain(b.name) if b is not None else "Bus")
        for key, e in self.inputs.items():
            if b is not None and e.isModified():
                continue                # a run ended while this was being typed
            v = own.get(key)
            e.setText("" if v is None else f"{v * (1e12 if key == 'extra_f' else 1.0):g}")
            e.setModified(False)
            e.setEnabled(b is not None)

    def _on_pick(self) -> None:
        found = self._picked()
        if found is None:
            return
        b, m = found
        self._show_inputs(b)
        self.netPicked.emit(b.bus.scl.nets[0])
        self._plot(b, m)
        rows = [[
            _item(c.name), _item(c.line or "both"), _item(value_text(c.value, c.unit)),
            _item(value_text(c.limit, c.unit)),
            _item("-") if c.margin is None else _item(f"{c.margin * 100:+.0f}", c.margin * 100),
            status_item(c.status), _item(c.detail)] for c in m.checks]
        self.checks.fill(rows, [str(i) for i in range(len(rows))])
        rows, keys = [], []
        for k in LINES:
            for d in b.lines[k].devices:
                cells = [
                    _item(d.designator), _item(k.upper()), _item(d.value_text), _item(d.role),
                    _item(f"{d.leak.value * 1e6:.3g}", d.leak.value * 1e6), _item(d.leak.text),
                    _item(f"{d.c.value * 1e12:.3g}", d.c.value * 1e12), _item(d.c.text),
                    _item(hz_text(d.fmax_hz) if d.fmax_hz else "-"), _item(d.source or "-")]
                for col in _EDITS:
                    cells[col].setFlags(cells[col].flags() | Qt.ItemFlag.ItemIsEditable)
                    cells[col].setToolTip("Double-click to type in the datasheet's figure (it "
                                          "applies to both lines). Empty: back to FYSA's own.")
                rows.append(cells)
                keys.append(d.designator)
        self._filling = True
        self.devices.fill(rows, keys)
        self._filling = False
        parts = [f"{k.upper()}: {value_text(r.cb_f, 'F')} (copper {r.c_copper_f * 1e12:.1f} pF "
                 f"over {r.length_mm:.0f} mm, devices {r.c_devices_f * 1e12:.1f} pF), leakage "
                 f"{r.leak_a * 1e6:.1f} µA." for k, r in b.lines.items()]
        self.notes.setText(plain("\n\n".join([
            f"Highest clock: {fmax_text(b)}.", *parts, *b.notes,
            *([f"Clock rating not known: {', '.join(b.unrated)}."] if b.unrated else [])])))

    def _plot(self, b: BusResult, m: ModeResult) -> None:
        if any(r.no_pullup for r in b.lines.values()):
            self.wave_plot.clear("No pull-up with a known value on this bus: type it in above.")
            return
        w = waveforms(b, m)
        us = w.t * 1e6
        self.wave_plot.set_traces(
            f"{b.name} · {hz_text(m.mode.f_hz)}", [
                Trace("SCL", us, w.scl), Trace("SDA", us, w.sda, 1)],
            y_label="Voltage", unit="V", x_unit="µs",
            levels=[0.3 * b.vdd, 0.7 * b.vdd],
            metrics=[f"Dashed: 0.3 and 0.7 VDD ({0.3 * b.vdd:.2f} and {0.7 * b.vdd:.2f} V)",
                     f"SCL LOW {w.t_low * 1e6:.2f} µs (at least {m.mode.t_low * 1e6:g})",
                     f"SCL HIGH {w.t_high * 1e6:.2f} µs (at least {m.mode.t_high * 1e6:g})",
                     *(f"{k.upper()} rise {value_text(e.seconds, 's')}"
                       for k, e in m.rise.items())])

    # --- edits ------------------------------------------------------------------------

    def _store(self, table: str, name: str, key: str, text: str, scale: float) -> bool:
        """Put one typed figure in the project and run again, after the run
        under way if there is one; False when it is not a number."""
        value: float | None = None
        if text.strip():
            try:
                value = parse_si_value(text) * scale
            except ValueError:
                value = -1.0
            if value < 0 or (value == 0 and key in ("vdd_v", "pullup_ohm")):
                self.notify(f"{text.strip()!r} is not a number FYSA can use here.")
                return False
        setup = I2cSetup.of(self.main.project)
        setup.set_value(table, name, key, value)
        self.main.project.i2c = setup.to_dict()
        self.setupChanged.emit()
        if self.runner.busy:
            self._again = True
        else:
            self._go()
        return True

    def _on_bus_input(self) -> None:
        found = self._picked()
        edited = next((k for k, e in self.inputs.items() if e.isModified()), None)
        if found is None or edited is None:
            return
        e = self.inputs[edited]
        e.setModified(False)
        if not self._store("buses", found[0].name, edited, e.text(),
                           1e-12 if edited == "extra_f" else 1.0):
            self._show_inputs(found[0])

    def _on_device_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() not in _EDITS:
            return
        first = self.devices.table.item(item.row(), 0)
        key, scale = _EDITS[item.column()]
        if first is None or not self._store(
                "devices", first.text(), key, item.text(), scale):
            self._on_pick()
