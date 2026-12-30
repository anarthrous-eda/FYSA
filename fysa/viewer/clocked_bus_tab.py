"""The Interfaces tab's SPI and SD/eMMC pages: each bus against each clock or
speed mode (:mod:`fysa.sim.clocked_bus`).

The upper table has a row for each bus, with the highest clock or mode its
routing supports and what stops the next one. Below it, for the bus picked: its
lines and their waveforms, every mode, every check, the parts' timing figures
and what else the user has to say, which is saved with the project.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.clocked_bus import (
    KIND_NAMES,
    PAGES,
    SPI,
    BusesSetup,
    BusSetup,
    part_number_ok,
    recognise,
    signal_from_text,
)
from fysa.sim.clocked_bus import ABOUT, UNCHECKED, BusResult, ModeResult, highest_text, modes_of
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plotting import PlotCanvas, Trace
from fysa.viewer.sim_tabs import _item, _Table

BUS_COLUMNS = ["Bus", "Interface", "Host", "Devices", "Lines", "Verdict", "Highest speed",
               "Wanted", "What stops the others"]
LINE_COLUMNS = ["Line", "Role", "Net", "Driven by", "Arrives after (ns)", "Overshoot",
                "Edge", "Series resistor", "Overshoot with it"]
MODE_COLUMNS = ["Speed", "Clock (MHz)", "Verdict", "Limited by"]
CHECK_COLUMNS = ["Where", "Check", "Value", "Limit", "Status"]
PART_COLUMNS = ["Part", "It is", "Input setup (ns)", "Input hold (ns)", "Clock to output (ns)",
                "Highest clock (MHz)"]
#: Column of the parts table -> the figure's name and its scale.
_FIGURES = {2: ("su_s", 1e-9), 3: ("h_s", 1e-9), 4: ("tv_s", 1e-9), 5: ("fmax_hz", 1e6)}
_ROLE, _NET = 1, 2


def _bus_job(*, page, board, project, xnets, settings, progress):
    from fysa.sim.clocked_bus import run_buses
    return run_buses(page, board, project, xnets, settings=settings, progress=progress)


class ClockedBusTab(InterfacePage):
    page_id = ""

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        self.page = PAGES[self.page_id]
        t = self.page.title
        super().__init__(window, notify, file_stem, start_dir, f"Check {t} buses", parent)
        self._filling = False
        self._keep: str | None = None
        split = QSplitter(Qt.Orientation.Vertical)
        self.buses = _Table(BUS_COLUMNS, (4,), f"{t} buses", self)
        self.buses.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(self._pane(self.buses, "Buses"))
        lower = QWidget()
        lay = QVBoxLayout(lower)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Checks at"))
        self.mode = QComboBox()
        self.mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.mode.currentIndexChanged.connect(self._fill_at)
        row.addWidget(self.mode)
        row.addStretch(1)
        lay.addLayout(row)
        self.views = QTabWidget()
        lay.addWidget(self.views, 1)
        self.checks = _Table(CHECK_COLUMNS, (), f"{t} checks", self)
        self.views.addTab(self._pane(self.checks, "Checks at this speed"), "Checks")
        self.lines = _Table(LINE_COLUMNS, (4, 5, 7, 8), f"{t} lines", self)
        self.lines.table.itemChanged.connect(self._on_role_edit)
        self.lines.table.itemSelectionChanged.connect(self._on_line)
        example = "miso" if self.page_id == "spi" else "dat:1"
        self.views.addTab(self._pane(
            self.lines, f"Lines (double-click a role to correct it, for example {example})"),
            "Lines")
        self.plot = PlotCanvas()
        self.views.addTab(self.plot, "Waveforms")
        self.modes = _Table(MODE_COLUMNS, (1,), f"{t} speeds", self)
        self.views.addTab(self._pane(self.modes, "The whole bus at each speed"), "Speeds")
        self.parts = _Table(PART_COLUMNS, (2, 3, 4, 5), f"{t} parts", self)
        self.parts.table.itemChanged.connect(self._on_part_edit)
        self.views.addTab(self._pane(
            self.parts, "Parts (double-click a figure to type it in from the datasheet)"), "Parts")
        self.views.addTab(self._setup_view(), "Setup")
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.notes)
        self.views.addTab(area, "Notes")
        split.addWidget(lower)
        split.setSizes([200, 460])
        self.body.addWidget(split)

    def _setup_view(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.host = QComboBox()
        self.host.activated.connect(lambda _i: self._set(host=self.host.currentData()))
        form.addRow("The host is", self.host)
        self.clock = QLineEdit()
        self.want = QComboBox()
        self.late = QCheckBox("The host reads data half a clock later")
        if self.page_id == "spi":
            self.clock.setPlaceholderText("not set: show the highest that passes")
            self.clock.editingFinished.connect(self._on_clock)
            form.addRow("It has to run at (MHz)", self.clock)
            self.late.setToolTip("Many controllers can do this for fast flash memories. It gives "
                                 "read data a whole clock instead of half of one.")
            self.late.clicked.connect(lambda on: self._set(late=bool(on)))
            form.addRow("", self.late)
        else:
            self.want.activated.connect(lambda _i: self._set(want=self.want.currentData()))
            form.addRow("It has to run at", self.want)
        row = QHBoxLayout()
        self.net, self.role, self.bus = QLineEdit(), QLineEdit(), QLineEdit()
        for e, text in ((self.net, "net"), (self.role, self.page.roles),
                        (self.bus, "bus, for example FLASH")):
            e.setPlaceholderText(text)
            row.addWidget(e)
        self.bus.returnPressed.connect(self._on_net)
        self.net_btn = QPushButton("Set")
        self.net_btn.clicked.connect(self._on_net)
        row.addWidget(self.net_btn)
        form.addRow("Role of a net", row)
        return w

    # --- running ----------------------------------------------------------------------

    @classmethod
    def count_on(cls, board, project, xnets) -> int:
        return len(recognise(board, project, PAGES[cls.page_id], xnets)[0])

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._keep = self.buses.selected_key()
        self._start(_bus_job, page=self.page_id, board=w.board, project=w.project,
                    xnets=w.xnets, settings=self.settings())

    def clear(self) -> None:
        super().clear()
        self._keep = None
        self._empty()

    def _empty(self) -> None:
        self._filling = True
        for t in (self.buses, self.lines, self.modes, self.checks, self.parts):
            t.fill([], [])
        self.mode.clear()
        self._filling = False
        self.plot.clear(f"No {self.page.title} bus.")
        self.notes.setText("")
        self._fill_setup(None)

    def _on_done(self, res) -> None:
        self.result = res
        self._empty()

        def wanted(r: BusResult) -> str:
            s = r.bus.setup
            if s.clock_hz:
                return f"{s.clock_hz / 1e6:g} MHz"
            return next((m.mode.label for m in r.modes if m.mode.number == s.want), "-")
        self.buses.fill([[
            _item(r.bus.name), _item(KIND_NAMES[r.bus.kind]), _item(r.bus.host),
            _item(", ".join(r.bus.devices)), _item(str(len(r.bus.lines)), len(r.bus.lines)),
            status_item(r.verdict), _item(highest_text(r)), _item(wanted(r)),
            _item(r.next_limit or "-")] for r in res.links], [r.bus.name for r in res.links])
        verdicts = [r.verdict for r in res.links]
        n = len(verdicts)
        good, warn, bad, open_ = (verdicts.count(v) for v in ("PASS", "WARN", "FAIL", UNCHECKED))
        if n:
            self.kpi.set_tiles([
                (str(n), "buses", ""), (str(good), "pass", good_tone(good)),
                (str(warn), "warning", bad_tone(warn, n)),
                (str(bad), "fail", bad_tone(bad, n, "fail")),
                *([(str(open_), "need the parts' figures", "warn")] if open_ else [])])
            self.status.setText(plain(ABOUT))
        else:
            self.kpi.set_tiles([])
            self.status.setText(plain(" ".join([
                f"No {self.page.title} bus found: no nets are named as one (for example "
                f"{self.page.example}). Give each net its role on the Setup tab below.",
                *res.skipped[:3]])))
        self.computed.emit()
        names = [r.bus.name for r in res.links]
        if names:
            keep = self._keep
            self.buses.select_keys([keep if keep is not None and keep in names else names[0]])

    def statuses(self) -> dict[str, str]:
        return self.result.net_verdicts() if self.result is not None else {}

    # --- the picked bus ---------------------------------------------------------------

    def _picked(self) -> BusResult | None:
        key = self.buses.selected_key()
        return next((r for r in (self.result.links if self.result is not None else ())
                     if r.bus.name == key), None)

    def _on_pick(self) -> None:
        r = self._picked()
        if r is None or self._filling:
            return
        self._fill_setup(r)
        self.modes.fill([[
            _item(m.mode.label), _item(f"{m.mode.clock_hz / 1e6:g}", m.mode.clock_hz),
            status_item(m.verdict), _item(m.limited_by or "-")] for m in r.modes],
            [str(m.mode.number) for m in r.modes])
        self.notes.setText(plain("\n\n".join([
            f"{r.bus.name}: {ABOUT}", *r.notes,
            *(self.result.skipped if self.result is not None else ())])))
        self._fill_lines(r)
        self._fill_parts(r)
        self._filling = True
        self.mode.clear()
        for m in r.modes:
            self.mode.addItem(m.mode.full, m.mode.number)
        self.mode.setCurrentIndex(self.mode.findData(r.shown.mode.number))
        self._filling = False
        self._fill_at()
        self._draw()

    def _fill_lines(self, r: BusResult) -> None:
        rows, keys = [], []
        for line in r.bus.lines:
            runs = [f for f in r.flights if f.line is line]
            for k, f in enumerate(runs or [None]):
                role = _item(line.signal.text)
                role.setFlags(role.flags() | Qt.ItemFlag.ItemIsEditable)
                rows.append([
                    _item(line.signal.name), role, _item(line.net),
                    _item(f.driver if f else "-"),
                    _item(", ".join(f"{d} {v * 1e9:.2f}" for d, v in f.to.items()) or "-",
                          max(f.to.values(), default=0.0)) if f else _item("-"),
                    _item(f"{f.overshoot:.0%}", f.overshoot) if f and f.to else _item("-"),
                    _item("-" if not f or not f.to else "turns back at "
                          + ", ".join(f.turns_back) if f.turns_back else "clean"),
                    _item(f"{f.suggested_r:g} Ω", f.suggested_r)
                    if f and f.suggested_r is not None and f.to else _item("-"),
                    _item(f"{f.overshoot_r:.0%}", f.overshoot_r)
                    if f and f.overshoot_r is not None and f.to else _item("-")])
                keys.append(f"{line.signal.name}|{k}")
        self._filling = True
        self.lines.fill(rows, keys)
        self._filling = False

    def _fill_parts(self, r: BusResult) -> None:
        rows = []
        for d, f in r.parts.items():
            host = d == r.bus.host
            row = [_item(d), _item("host" if host else "device")]
            for key, scale in _FIGURES.values():
                v = getattr(f, key)
                # An SD or eMMC device has the times of the mode; a host reads
                # with a setup time and has no hold figure here.
                fixed = (r.bus.kind != SPI and not host and key != "fmax_hz") or \
                    (host and key == "h_s")
                it = _item(("-" if host else "by the mode") if fixed else
                           "" if v is None else f"{v / scale:g}", v)
                if not fixed:
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
                row.append(it)
            rows.append(row)
        self._filling = True
        self.parts.fill(rows, list(r.parts))
        self._filling = False

    def _at(self) -> tuple[BusResult, ModeResult] | None:
        r = self._picked()
        m = next((m for m in r.modes if m.mode.number == self.mode.currentData()), None) \
            if r is not None else None
        return (r, m) if r is not None and m is not None else None

    def _fill_at(self) -> None:
        at = self._at()
        if at is None or self._filling:
            return
        self.checks.fill([[_item(c.where or "Bus"), _item(c.name), _item(c.value),
                           _item(c.limit), status_item(c.status)] for c in at[1].checks],
                         [str(k) for k in range(len(at[1].checks))])

    def _draw(self) -> None:
        """The waveforms of the line picked, or of the clock."""
        r = self._picked()
        if r is None or not r.flights:
            self.plot.clear("No waveform for this bus.")
            return
        key = self.lines.selected_key() or f"{r.bus.clock.signal.name}|0"
        name, _, k = key.partition("|")
        runs = [f for f in r.flights if f.line.signal.name == name]
        f = runs[int(k)] if int(k) < len(runs) else r.flights[0]
        end = len(f.t) // 2
        self.plot.set_traces(
            f"{r.bus.name} · {f.line.signal.name} driven by {f.driver}",
            [Trace(f"At {pin}", f.t[:end] * 1e9, v[:end], c % 6)
             for c, (pin, v) in enumerate(f.waves.items())],
            x_label="Time", x_unit="ns", y_label="Voltage", unit="V")

    def _on_line(self) -> None:
        r, key = self._picked(), self.lines.selected_key()
        if r is None or key is None or self._filling:
            return
        self._draw()
        line = next((k for k in r.bus.lines if k.signal.name == key.partition("|")[0]), None)
        if line is not None:
            self.netPicked.emit(line.net)

    # --- what the user sets -----------------------------------------------------------

    def _fill_setup(self, r: BusResult | None) -> None:
        s = r.bus.setup if r is not None else BusSetup()
        for w in (self.host, self.clock, self.want, self.late):
            w.setEnabled(r is not None)
        self.host.clear()
        self.host.addItem("The largest IC on the clock", "")
        for d in (r.bus.host, *r.bus.devices) if r is not None else ():
            self.host.addItem(d, d)
        self.host.setCurrentIndex(max(self.host.findData(s.host), 0))
        self.clock.setText(f"{s.clock_hz / 1e6:g}" if s.clock_hz else "")
        self.late.setChecked(s.late)
        self.want.clear()
        self.want.addItem("Not set: show the highest that passes", 0)
        if r is not None and r.bus.kind != SPI:
            for m in modes_of(r.bus):
                self.want.addItem(m.full, m.number)
        self.want.setCurrentIndex(max(self.want.findData(s.want), 0))

    def _set(self, **values) -> None:
        r = self._picked()
        if r is None:
            return
        setup = BusesSetup.of(self.main.project, self.page_id)
        s = setup.buses.setdefault(r.bus.name, BusSetup())
        for k, v in values.items():
            setattr(s, k, v)
        self._save(setup)

    def _save(self, setup: BusesSetup) -> None:
        if setup.store(self.main.project, self.page_id):
            self.edited()

    def _on_clock(self) -> None:
        r = self._picked()
        if r is None:
            return
        text = self.clock.text().strip()
        now = r.bus.setup.clock_hz
        if text == (f"{now / 1e6:g}" if now else ""):
            return
        v = _number(text, 1e6)
        if text and not part_number_ok("clock_hz", v):
            self.notify("The clock is a number of MHz, up to 1000.")
            self._fill_setup(r)
        else:
            self._set(clock_hz=v)

    def _on_part_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() not in _FIGURES:
            return
        r, first = self._picked(), self.parts.table.item(item.row(), 0)
        if r is None or first is None:
            return
        key, scale = _FIGURES[item.column()]
        text = item.text().strip()
        v = _number(text, scale)
        if text and not part_number_ok(key, v):
            self.notify(f"{text!r} is out of range for this figure.")
            self._fill_parts(r)
            return
        setup = BusesSetup.of(self.main.project, self.page_id)
        row = setup.parts.setdefault(first.text(), {})
        if v is None:
            row.pop(key, None)
        else:
            row[key] = v
        self._save(setup)

    def _set_net(self, net: str, text: str, bus: str = "") -> bool:
        role = signal_from_text(text)
        if role is None and (text or bus):
            self.notify(f"{text!r} is not a role: {self.page.roles}.")
            return False
        setup = BusesSetup.of(self.main.project, self.page_id)
        if role is None:
            setup.nets.pop(net, None)
        else:
            own = setup.nets.setdefault(net, {})
            own["role"] = role.text
            if bus:
                own["bus"] = bus
        self._save(setup)
        return True

    def _on_role_edit(self, item: QTableWidgetItem) -> None:
        r, net = self._picked(), self.lines.table.item(item.row(), _NET)
        if self._filling or item.column() != _ROLE or net is None or r is None:
            return
        text = item.text().strip().lower()
        old = BusesSetup.of(self.main.project, self.page_id).nets.get(net.text(), {})
        # The line stays on the bus it was corrected on, whatever its name says.
        if not self._set_net(net.text(), text, "" if not text else old.get("bus") or r.bus.name):
            self._fill_lines(r)

    def _on_net(self) -> None:
        w = self.main
        if w.board is None or w.project is None:
            return
        net, bus = self.net.text().strip(), self.bus.text().strip()
        if net not in w.board.nets:
            self.notify(f"No net {net!r} in the design.")
        elif not bus:
            self.notify("Name the bus this net is on.")
        elif self._set_net(net, self.role.text().strip().lower(), bus):
            for e in (self.net, self.role):
                e.clear()


def _number(text: str, scale: float) -> float | None:
    """The number typed, in SI units; -1 for what is not a number, ``None``
    when empty."""
    if not text:
        return None
    try:
        return float(text) * scale
    except ValueError:
        return -1.0


class SpiTab(ClockedBusTab):
    page_id = "spi"


class SdTab(ClockedBusTab):
    page_id = "sd"
