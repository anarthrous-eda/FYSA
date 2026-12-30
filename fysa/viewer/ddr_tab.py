"""The Interfaces tab's DDR page: the timing of each memory interface
(:mod:`fysa.sim.ddr`), as the ``ddr`` command reports it.

The upper table has a row for each byte lane, and one for the clock and
address group at each memory. Below it, for the row picked: the data eyes,
the nets with their skew, every check, and what the interface was judged
with. What FYSA read from the net names, and the timing it does not have,
are typed in here and saved with the project.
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

from fysa import ddr_data
from fysa.ddr_roles import DdrSetup, InterfaceSetup, recognise, role_from_text
from fysa.sim.ddr import (
    ABOUT,
    DIRECTIONS,
    READ,
    UNCHECKED,
    WRITE,
    InterfaceResult,
    group_checks,
    group_verdict,
)
from fysa.sim.models import part_kind
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_tabs import _item, _Table

GROUP_COLUMNS = ["Interface", "Group", "Memory", "Verdict", "Skew (ps)", "Pair skew (ps)",
                 "CK - DQS (ps)", "Write or address margin (ps)", "Read window (ps)",
                 "Write eye (UI)", "Read eye (UI)", "What to look at"]
NET_COLUMNS = ["Net", "Role", "Flight (ps)", "Length (mm)", "Against strobe or clock (ps)",
               "Write eye (UI)", "Write eye (V)", "Read eye (UI)", "Read eye (V)"]
CHECK_COLUMNS = ["Check", "Value", "Limit", "Status", "Limit from"]
PARAM_COLUMNS = ["Parameter", "What it is", "Typed in", "In use", "From"]
_ROLE, _TYPED = 1, 2
WORST = "Worst net"

#: The parameters that can be typed in: the project's key, the term it sets
#: (:func:`fysa.sim.ddr.resolve_timing`) and what it is.
PARAMS = (
    ("data_rate_bps", "", "Data rate, bits per second on each data net"),
    ("tck_ps", "", "Clock period"),
    ("TdIVW_ui", "TdIVW", "Width of the memory's data mask"),
    ("VdIVW_v", "VdIVW", "Height of the memory's data mask"),
    ("tDS_vref_ps", "tDS_vref", "Data setup at the memory, to the Vref crossing"),
    ("tDH_vref_ps", "tDH_vref", "Data hold at the memory, to the Vref crossing"),
    ("tDQSQ_ps", "tDQSQ", "Memory's strobe to data skew, in ps"),
    ("tDQSQ_ui", "tDQSQ", "Memory's strobe to data skew, in UI"),
    ("tQH_tck", "tQH", "Memory's data hold from the strobe, in clock periods"),
    ("tQH_ui", "tQH", "Memory's data hold from the strobe, in UI"),
    ("tDQSS_tck", "tDQSS", "Strobe to clock at the memory, in clock periods"),
    ("tIS_vref_ps", "tIS_vref", "Address setup, to the Vref crossing"),
    ("tIH_vref_ps", "tIH_vref", "Address hold, to the Vref crossing"),
    ("ctrl_tx_skew_ps", "ctrl_tx_skew", "Controller's data to strobe output skew"),
    ("ctrl_rx_setup_ps", "ctrl_rx_setup", "Controller's receiver setup"),
    ("ctrl_rx_hold_ps", "ctrl_rx_hold", "Controller's receiver hold"),
    ("ctrl_ca_offset_ps", "ctrl_ca_offset", "Controller's clock to address offset"),
    ("ca_eye_closure_ps", "ca_eye_closure", "What ringing and crosstalk close of an address bit"),
    ("ca_bit_tck", "ca_bit_tck", "Length of an address bit, in clock periods"),
)
TRAINING = (("write_levelling", "Write levelling"), ("write_centring", "Write centring"),
            ("read_centring", "Read centring"), ("per_bit_deskew", "Per-bit deskew"))
_ABSENT = ("No memory interface found: no net is named as a strobe (DQS). On the Setup tab "
           "below, choose the controller and give each net its role.")


def _ddr_job(*, board, project, xnets, settings, models, simulate, progress):
    from fysa.sim.ddr import run_ddr
    return run_ddr(board, project, xnets, settings=settings, models=models, simulate=simulate,
                   progress=progress)


def _ps(v: float | None) -> QTableWidgetItem:
    return _item("-") if v is None else _item(f"{v * 1e12:.1f}", v * 1e12)


def _span(values) -> QTableWidgetItem:
    v = [x * 1e12 for x in values]
    return _item(f"{min(v):+.1f} to {max(v):+.1f}", max(map(abs, v))) if v else _item("-")


class DdrTab(InterfacePage):
    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Check DDR timing", parent)
        self._filling = False
        self._keep: str | None = None
        self.simulate = QCheckBox("Simulate the eyes")
        self.simulate.setChecked(True)
        self.simulate.setToolTip("Off: skews and flight times only. The margins then take "
                                 "every eye as fully open.")
        self.top.addWidget(self.simulate)
        split = QSplitter(Qt.Orientation.Vertical)
        self.groups = _Table(GROUP_COLUMNS, (5, 6, 7, 8, 9, 10), "DDR timing", self)
        for col, tip in (
                (4, "Byte lane: each data net less the strobe. Address: the clock less each "
                    "net."),
                (7, "Byte lane: the room each side of the strobe when the controller centres "
                    "it. Address: the smaller of setup and hold, as routed."),
                (8, "What the memory and the board leave for the controller's receiver, each "
                    "side of the centred strobe.")):
            head = self.groups.table.horizontalHeaderItem(col)
            if head is not None:
                head.setToolTip(plain(tip))
        self.groups.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(self._pane(self.groups, "Byte lanes, and the address group at each "
                                                "memory"))
        self.views = QTabWidget()
        self.views.addTab(self._eye_view(), "Eyes")
        self.nets = _Table(NET_COLUMNS, tuple(range(2, 9)), "DDR nets", self)
        self.nets.table.itemChanged.connect(self._on_role_edit)
        self.nets.table.itemSelectionChanged.connect(self._on_net)
        self.views.addTab(self._pane(
            self.nets, "Nets (double-click a role to correct it, for example dq:1)"), "Nets")
        self.checks = _Table(CHECK_COLUMNS, (), "DDR checks", self)
        self.views.addTab(self._pane(self.checks, "Checks on this group"), "Checks")
        self.views.addTab(self._setup_view(), "Setup")
        self.params = _Table(PARAM_COLUMNS, (), "DDR parameters", self)
        self.params.table.itemChanged.connect(self._on_param_edit)
        self.views.addTab(self._pane(
            self.params, "Timing parameters (double-click to type in the datasheet's figure)"),
            "Timing parameters")
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.notes)
        self.views.addTab(area, "Notes")
        split.addWidget(self.views)
        split.setSizes([280, 420])
        self.body.addWidget(split)

    def _eye_view(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("Net"))
        self.eye_net = QComboBox()
        self.eye_net.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.eye_net.currentIndexChanged.connect(self._draw_eyes)
        row.addWidget(self.eye_net)
        row.addStretch(1)
        lay.addLayout(row)
        plots = QSplitter(Qt.Orientation.Horizontal)
        self.eyes = {d: PlotCanvas() for d in DIRECTIONS}
        for p in self.eyes.values():
            plots.addWidget(p)
        lay.addWidget(plots, 1)
        return w

    def _setup_view(self) -> QWidget:
        form = QWidget()
        cols = QHBoxLayout(form)
        left, right = QFormLayout(), QFormLayout()
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        self.controller = QComboBox()
        self.controller.activated.connect(self._on_controller)
        left.addRow("Controller", self.controller)
        self.memories = QLineEdit()
        self.memories.setPlaceholderText("from the board, for example U2, U3")
        self.memories.editingFinished.connect(self._on_memories)
        left.addRow("Memories", self.memories)
        self.standard = QComboBox()
        self.standard.addItem("From the net names", "")
        for k, s in ddr_data.standards().items():
            self.standard.addItem(s.label, k)
        self.standard.activated.connect(lambda _i: self._set("standard", (
            self.standard.currentData())))
        left.addRow("Standard", self.standard)
        self.speed = QComboBox()
        self.speed.activated.connect(lambda _i: self._set("speed", self.speed.currentData()))
        left.addRow("Speed (Mb/s)", self.speed)
        self.confirmed = QCheckBox("I have checked the grouping")
        self.confirmed.setToolTip("The controller, memories and roles read from the names are "
                                  "right: takes them off the Checklist")
        self.confirmed.clicked.connect(lambda on: self._set("confirmed", on))
        left.addRow("", self.confirmed)
        role = QHBoxLayout()
        self.role_net, self.role = QLineEdit(), QLineEdit()
        self.role_net.setPlaceholderText("net")
        self.role.setPlaceholderText("dq:0, dm:0, dqs_p:0, ck_p, addr, none")
        self.role_btn = QPushButton("Set")
        self.role_btn.clicked.connect(self._on_role_typed)
        self.role.returnPressed.connect(self._on_role_typed)
        for x in (self.role_net, self.role, self.role_btn):
            role.addWidget(x)
        left.addRow("Role of a net", role)
        self.odt: dict[str, QLineEdit] = {}
        for end, label in (("memory", "Termination in the memory (Ω)"),
                           ("controller", "Termination in the controller (Ω)")):
            e = QLineEdit()
            e.setPlaceholderText("none")
            e.editingFinished.connect(lambda end=end: self._on_odt(end))
            right.addRow(label, e)
            self.odt[end] = e
        self.training: dict[str, QComboBox] = {}
        for key, label in TRAINING:
            c = QComboBox()
            for text, v in (("Not known", None), ("Yes", True), ("No", False)):
                c.addItem(text, v)
            c.activated.connect(lambda _i, k=key: self._on_training(k))
            right.addRow(label, c)
            self.training[key] = c
        self.rule = QComboBox()
        self.rule.addItem("None (listed for information)", "")
        for k, r in ddr_data.layout_rules().items():
            self.rule.addItem(r.label, k)
        self.rule.activated.connect(lambda _i: self._set("rule_set", self.rule.currentData()))
        right.addRow("Judge against layout rule", self.rule)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(form)
        return area

    # --- running ----------------------------------------------------------------------

    @staticmethod
    def count_on(board, project, xnets) -> int:
        return len(recognise(board, project, xnets))

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._keep = self.groups.selected_key()
        self._start(_ddr_job, board=w.board, project=w.project, xnets=w.xnets,
                    settings=self.settings(), models=self.models(),
                    simulate=self.simulate.isChecked())

    def clear(self) -> None:
        super().clear()
        self._keep = None
        self._empty()
        self._fill_setup(None)

    def _empty(self) -> None:
        self._filling = True
        for t in (self.groups, self.nets, self.checks, self.params):
            t.fill([], [])
        self.eye_net.clear()
        self._filling = False
        self.notes.setText("")

    def _on_done(self, res) -> None:
        self.result = res
        rows, keys, verdicts = [], [], []
        for r in res.interfaces:
            lanes, clock = group_checks(r)
            for lt in r.lanes:
                q = {d: r.lane_quality(lt.lane, d) for d in DIRECTIONS}
                m = {d: x.margin if x is not None else None for d, x in q.items()}
                v = group_verdict(lanes[lt.lane], m[WRITE] is not None)
                verdicts.append(v)
                w, rd = m[WRITE], m[READ]
                rows.append([
                    _item(r.interface.name), _item(f"Byte lane {lt.lane}"), _item(lt.memory),
                    status_item(v), _span(lt.dq_minus_dqs_s.values()),
                    _ps(lt.dqs_pair_skew_s), _ps(lt.ck_minus_dqs_s),
                    _ps(w.centred_s if w else None), _ps(rd.centred_s if rd else None),
                    *(_worst_width(q[d]) for d in DIRECTIONS), _item(_look_at(lanes[lt.lane]))])
                keys.append(f"{r.interface.controller}\nlane\n{lt.lane}")
            for c in r.clock:
                v = group_verdict(clock[c.memory], c.margin is not None)
                verdicts.append(v)
                a = c.margin
                rows.append([
                    _item(r.interface.name), _item("Clock, address"), _item(c.memory),
                    status_item(v), _span(c.ck_minus_net_s.values()), _ps(c.ck_pair_skew_s),
                    _item("-"), _ps(min(a.setup_s, a.hold_s) if a else None),
                    *(_item("-") for _ in range(3)), _item(_look_at(clock[c.memory]))])
                keys.append(f"{r.interface.controller}\nclock\n{c.memory}")
        self._empty()
        self.groups.fill(rows, keys)
        bad, warn = verdicts.count("FAIL"), verdicts.count("WARN")
        n, open_ = len(verdicts), verdicts.count(UNCHECKED)
        if res.interfaces:
            good = verdicts.count("PASS")
            self.kpi.set_tiles([
                (str(len(res.interfaces)), "memory interfaces", ""),
                (str(good), "groups pass", good_tone(good)),
                (str(warn), "warning", bad_tone(warn, n)),
                (str(bad), "fail", bad_tone(bad, n, "fail")),
                (str(open_), "without the device's timing", "warn" if open_ else "")])
            self.status.setText("Guidance, not compliance: the Notes tab says what the "
                                "margins rest on.")
        else:
            self.kpi.set_tiles([])
            for p in self.eyes.values():
                p.clear("No memory interface.")
            self.status.setText(plain(" ".join([_ABSENT if not res.skipped else "Failed:",
                                                *res.skipped])))
            self._fill_setup(None)
        self.computed.emit()
        if keys:
            keep = self._keep
            self.groups.select_keys([keep if keep is not None and keep in keys else keys[0]])

    def statuses(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for r in self.result.interfaces if self.result is not None else ():
            lanes, clock = group_checks(r)
            for ln in r.interface.lanes:
                q = r.lane_quality(ln.index, WRITE)
                v = group_verdict(lanes[ln.index], q is not None and q.margin is not None)
                out.update(dict.fromkeys(ln.nets, v))
            vs = [group_verdict(clock[c.memory], c.margin is not None) for c in r.clock]
            v = next((s for s in ("FAIL", "WARN", UNCHECKED) if s in vs), "PASS")
            if vs:
                out.update({n: v for n in (r.interface.ck_p, r.interface.ck_n,
                                           *r.interface.aca) if n})
        return {n: v for n, v in out.items() if v != UNCHECKED}

    # --- the picked row ---------------------------------------------------------------

    def _picked(self) -> tuple[InterfaceResult, str, str] | None:
        key = self.groups.selected_key()
        if key is None or self.result is None:
            return None
        ctrl, kind, which = key.split("\n")
        r = next((r for r in self.result.interfaces if r.interface.controller == ctrl), None)
        return None if r is None else (r, kind, which)

    def _on_pick(self) -> None:
        found = self._picked()
        if found is None or self._filling:
            return
        r, kind, which = found
        i = r.interface
        lanes, clock = group_checks(r)
        rows, keys, names = [], [], []
        if kind == "lane":
            lt = next(x for x in r.lanes if str(x.lane) == which)
            lane = next(x for x in i.lanes if str(x.index) == which)
            checks = lanes[lt.lane]
            eyes = {d: {e.net: e for e in q.bits} for d in DIRECTIONS
                    if (q := r.lane_quality(lt.lane, d)) is not None}
            names = [n for n in lane.data if any(n in e for e in eyes.values())]
            for n in lane.nets:
                f = lt.flights.get(n)
                rows.append([
                    _item(n), _item(i.roles[n].text), _ps(f.total_s if f else None),
                    _item(f"{f.length_mm:.1f}", f.length_mm) if f else _item("-"),
                    _ps(lt.dq_minus_dqs_s.get(n)),
                    *(c for d in DIRECTIONS for c in _eye_cells(eyes.get(d, {}).get(n)))])
                keys.append(n)
        else:
            ct = next(c for c in r.clock if c.memory == which)
            checks = clock[which]
            for n in (i.ck_p, i.ck_n, *i.aca):
                if not n:
                    continue
                f = next((f for f in r.flights if f.net == n and f.memory == which), None)
                rows.append([
                    _item(n), _item(i.roles[n].text), _ps(f.total_s if f else None),
                    _item(f"{f.length_mm:.1f}", f.length_mm) if f else _item("-"),
                    _ps(ct.ck_minus_net_s.get(n)), *(_item("-") for _ in range(4))])
                keys.append(n)
        for cells in rows:
            cells[_ROLE].setFlags(cells[_ROLE].flags() | Qt.ItemFlag.ItemIsEditable)
            cells[_ROLE].setToolTip("Double-click to correct: dq, dm, dqs_p or dqs_n with the "
                                    "byte lane (dq:1), ck_p, ck_n, addr, cmd, ctrl, other or "
                                    "none. Empty: back to the net's name.")
        self._filling = True
        self.nets.fill(rows, keys)
        self.checks.fill([[_item(c.name), _item(c.value), _item(c.limit), status_item(c.status),
                           _item(c.tier)] for c in checks],
                         [str(k) for k in range(len(checks))])
        self.eye_net.clear()
        self.eye_net.addItem(WORST, "")
        for n in names:
            self.eye_net.addItem(n, n)
        self._filling = False
        self._fill_setup(r)
        self._fill_params(r)
        self._draw_eyes()
        t = r.timing
        rate = f"{1e-6 / t.ui_s:.0f} Mb/s" if t.ui_s > 0 else "data rate not known"
        order = f" ({', then '.join(r.order)})" if len(r.order) > 1 else ""
        lines = [f"{t.label}, {rate}. Clock and address routing: {r.topology}{order}."]
        if t.missing:
            lines.append("Not set, so no margin from them: " + ", ".join(t.missing) + ".")
        lines += [f"Assumed: {a}" for a in (*i.assumptions, *(f"{x}." for x in t.assumed))]
        lines += [f"Left out: {a}" for a in i.left_out]
        lines.append(ABOUT)
        lines += list(dict.fromkeys([*r.notes, *(n for q in r.quality for n in q.notes)]))
        self.notes.setText(plain("\n\n".join(lines)))
        if keys:
            self.netPicked.emit(keys[0])

    def _on_net(self) -> None:
        n = self.nets.selected_key()
        if n is None or self._filling:
            return
        self.netPicked.emit(n)
        at = self.eye_net.findData(n)
        if at >= 0:
            self.eye_net.setCurrentIndex(at)

    def _draw_eyes(self) -> None:
        found = self._picked()
        if found is None or self._filling:
            return
        from fysa.sim.ddr import _SPU
        from fysa.sim.eye import eye_diagram
        r, kind, which = found
        net = self.eye_net.currentData()
        for d, plot in self.eyes.items():
            q = r.lane_quality(int(which), d) if kind == "lane" else None
            bits = [e for e in (q.bits if q is not None else ()) if e.wave.size
                    and (not net or e.net == net)]
            if not bits:
                plot.clear("The address and clock eyes are not simulated." if kind != "lane"
                           else f"No {d} eye was simulated.")
                continue
            e = min(bits, key=lambda e: e.width_net_ui)
            try:
                eye = eye_diagram(e.wave, _SPU, skip_ui=e.wave_skip_ui, max_traces=0)
            except ValueError as err:
                plot.clear(str(err))
                continue
            metrics = [f"Height {e.height_net_v:.3g} V", f"Width {e.width_net_ui:.3g} UI",
                       f"Crosstalk {e.xtalk_v * 1e3:.3g} mV, taken off both"]
            if e.mask is not None:
                metrics.append(f"Mask {e.mask.margin_text}")
            plot.set_eye(f"{d.capitalize()} · {e.net} at {e.receiver_pin}", eye,
                         metrics=metrics, mask=e.mask)

    # --- setup ------------------------------------------------------------------------

    def _fill_setup(self, r: InterfaceResult | None) -> None:
        self._filling = True
        s = r.interface.setup if r is not None else InterfaceSetup()
        ctrl = r.interface.controller if r is not None else ""
        board = self.main.board
        self.controller.clear()
        self.controller.addItem("Choose…", "")
        parts = sorted((c.designator for c in board.components
                        if c.fitted and part_kind(c.designator) == "active"),
                       key=lambda d: (len(d), d)) if board is not None else []
        for d in parts:
            self.controller.addItem(d, d)
        self.controller.setCurrentIndex(max(self.controller.findData(ctrl), 0))
        self.memories.setText(", ".join(s.memories))
        self.memories.setModified(False)
        self.standard.setCurrentIndex(max(self.standard.findData(s.standard), 0))
        std = ddr_data.standards().get(r.interface.standard) if r is not None else None
        self.speed.clear()
        self.speed.addItem(f"Not set ({std.default_speed} assumed)"
                           if std is not None and std.default_speed else "Not set", "")
        for b in std.speed_bins if std is not None else ():
            self.speed.addItem(b, b)
        self.speed.setCurrentIndex(max(self.speed.findData(s.speed), 0))
        self.confirmed.setChecked(s.confirmed)
        for end, e in self.odt.items():
            v = s.odt_ohm.get(end)
            e.setText("" if v is None else f"{v:g}")
            e.setModified(False)
        for key, c in self.training.items():
            c.setCurrentIndex(c.findData(s.training.get(key)))
        self.rule.setCurrentIndex(max(self.rule.findData(s.rule_set), 0))
        for w in (self.memories, self.standard, self.speed, self.confirmed, self.rule,
                  *self.odt.values(), *self.training.values()):
            w.setEnabled(r is not None)
        self._filling = False

    def _fill_params(self, r: InterfaceResult) -> None:
        t, typed = r.timing, r.interface.setup.params
        std = ddr_data.standards().get(r.interface.standard)
        need = set(std.required_inputs) if std is not None else {"data_rate_bps"}
        rows, keys = [], []
        for key, term, what in PARAMS:
            x = t.terms.get(term)
            if x is None and key.startswith(("tDQSQ", "tQH")) and key not in need \
                    and key not in typed:
                continue                # the other unit of the same parameter
            if key == "data_rate_bps":
                used, source = (f"{1 / t.ui_s:g}" if t.ui_s > 0 else "-"), "speed"
            elif key == "tck_ps":
                used, source = (f"{t.tck_s * 1e12:g} ps" if t.tck_s > 0 else "-"), "speed"
            elif x is None:
                used, source = "-", "missing" if key in need else "not set"
            elif term in ("VdIVW", "ca_bit_tck"):
                used, source = f"{x.value_s:g}", x.source
            else:
                used, source = f"{x.value_s * 1e12:.4g} ps", f"{x.tier}: {x.source}"
            if key in typed:
                source = "typed in"
            cells = [_item(key), _item(what), _item(f"{typed[key]:g}" if key in typed else ""),
                     _item(used), _item(source)]
            cells[_TYPED].setFlags(cells[_TYPED].flags() | Qt.ItemFlag.ItemIsEditable)
            cells[_TYPED].setToolTip("Double-click to type in a figure. Empty: back to FYSA's "
                                     "own.")
            rows.append(cells)
            keys.append(key)
        self._filling = True
        self.params.fill(rows, keys)
        self._filling = False

    def _change(self, edit) -> None:
        """Apply *edit* to the project's setup of the interface picked."""
        found = self._picked()
        if found is None or self._filling:
            return
        setup = DdrSetup.of(self.main.project)
        edit(setup.interfaces.setdefault(found[0].interface.controller, InterfaceSetup()))
        self._save(setup)

    def _save(self, setup: DdrSetup) -> None:
        new = setup.to_dict()
        if new != self.main.project.ddr:
            self.main.project.ddr = new
            self.edited()

    def _set(self, name: str, value) -> None:
        def edit(s: InterfaceSetup) -> None:
            if name == "standard" and value != s.standard:
                s.speed = ""            # a speed bin belongs to its standard
            setattr(s, name, value)
        self._change(edit)

    def _on_controller(self, _i: int) -> None:
        new = self.controller.currentData()
        found = self._picked()
        old = found[0].interface.controller if found is not None else ""
        if not new or new == old or self.main.project is None:
            return
        setup = DdrSetup.of(self.main.project)
        setup.interfaces[new] = setup.interfaces.pop(old, InterfaceSetup())
        self._save(setup)

    def _on_memories(self) -> None:
        if not self.memories.isModified():
            return
        self.memories.setModified(False)
        names = [x.strip() for x in self.memories.text().split(",") if x.strip()]
        known = {c.designator for c in self.main.board.components}
        odd = [x for x in names if x not in known]
        if odd:
            self.notify(f"No part {odd[0]!r} in the design.")
            return
        self._set("memories", names)

    def _on_odt(self, end: str) -> None:
        e = self.odt[end]
        if not e.isModified():
            return
        e.setModified(False)
        v = _number(e.text())
        if e.text().strip() and (v is None or v <= 0):
            self.notify(f"{e.text().strip()!r} is not a resistance FYSA can use here.")
            return

        def edit(s: InterfaceSetup) -> None:
            if v is None:
                s.odt_ohm.pop(end, None)
            else:
                s.odt_ohm[end] = v
        self._change(edit)

    def _on_training(self, key: str) -> None:
        v = self.training[key].currentData()

        def edit(s: InterfaceSetup) -> None:
            if v is None:
                s.training.pop(key, None)
            else:
                s.training[key] = v
        self._change(edit)

    def _on_param_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != _TYPED:
            return
        first = self.params.table.item(item.row(), 0)
        text = item.text().strip()
        v = _number(text)
        if first is None or (text and (v is None or (v < 0 and "offset" not in first.text()))):
            self.notify(f"{text!r} is not a number FYSA can use here.")
            found = self._picked()
            if found is not None:
                self._fill_params(found[0])
            return
        key = first.text()

        def edit(s: InterfaceSetup) -> None:
            if v is None:
                s.params.pop(key, None)
            else:
                s.params[key] = v
        self._change(edit)

    def _set_role(self, net: str, text: str) -> bool:
        text = text.strip().lower()
        if text and role_from_text(text) is None:
            self.notify(f"{text!r} is not a role: dq:0, dm:0, dqs_p:0, dqs_n:0, ck_p, ck_n, "
                        "addr, cmd, ctrl, other or none.")
            return False
        setup = DdrSetup.of(self.main.project)
        if text:
            setup.roles[net] = text
        else:
            setup.roles.pop(net, None)
        self._save(setup)
        return True

    def _on_role_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != _ROLE:
            return
        first = self.nets.table.item(item.row(), 0)
        if first is None or not self._set_role(first.text(), item.text()):
            self._on_pick()

    def _on_role_typed(self) -> None:
        net = self.role_net.text().strip()
        if self.main.board is None or not net:
            return
        if net not in self.main.board.nets:
            self.notify(f"No net {net!r} in the design.")
        elif self._set_role(net, self.role.text()):
            self.role_net.clear()
            self.role.clear()


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _worst_width(q) -> QTableWidgetItem:
    if q is None or not q.bits:
        return _item("-")
    w = min(e.width_net_ui for e in q.bits)
    return _item(f"{w:.3f}", w)


def _eye_cells(e) -> list[QTableWidgetItem]:
    if e is None:
        return [_item("-"), _item("-")]
    return [_item(f"{e.width_net_ui:.3f}", e.width_net_ui),
            _item(f"{e.height_net_v:.3f}", e.height_net_v)]


def _look_at(checks) -> str:
    worst = [c for s in ("FAIL", "WARN") for c in checks if c.status == s]
    return "; ".join(f"{c.name}: {c.value}" for c in worst[:2]) or "-"
