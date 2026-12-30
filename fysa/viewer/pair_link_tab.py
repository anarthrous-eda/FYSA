"""The Interfaces tab's USB, LVDS and MIPI pages: each link against the limits
that suit it (:mod:`fysa.sim.pair_link`).

The upper table has a row for each link, with the highest speed its routing
supports and what stops the next one. Below it, for the link picked: its pairs,
their loss and eyes, every speed, every check, and what the user has to say
about the link, which is saved with the project.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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

from fysa.pair_links import (
    INSIDE,
    KIND_NAMES,
    LVDS,
    MIPI,
    ON_BOARD,
    PAGES,
    PORT,
    ROLES,
    USB2,
    USB3,
    WHOLE,
    LinkSetup,
    LinksSetup,
    number_ok,
    recognise,
    role_from_text,
)
from fysa.sim.pair_link import ABOUT, PairLinkResult, StepResult, highest_text, parts_text
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plotting import PlotCanvas, Trace
from fysa.viewer.sim_tabs import _item, _Table

LINK_COLUMNS = ["Link", "Interface", "Between", "Pairs", "Verdict", "Highest speed", "Wanted",
                "What stops the next one"]
PAIR_COLUMNS = ["Pair", "Role", "Positive net", "Negative net", "Loss (dB)", "Return loss (dB)",
                "Skew (ps)", "To clock (ps)", "Delay (ps)", "Impedance (Ω)", "Length (mm)",
                "Vias", "Parts on it"]
STEP_COLUMNS = ["Speed", "Verdict", "Nyquist (GHz)", "Loss allowed (dB)", "Allowed from",
                "Limited by"]
CHECK_COLUMNS = ["Where", "Check", "Value", "Limit", "Status"]
_ROLE, _POSITIVE, _TO_CLOCK = 1, 2, 7
_BAD_ROLE = f"is not a role: {ROLES}."


def _pair_job(*, page, board, project, xnets, settings, progress):
    from fysa.sim.pair_link import run_pair_links
    return run_pair_links(page, board, project, xnets, settings=settings, progress=progress)


def _num(v: float | None, digits: int = 1) -> QTableWidgetItem:
    return _item("-") if v is None else _item(f"{v:.{digits}f}", v)


class PairLinkTab(InterfacePage):
    uses_targets = True
    page_id = ""

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        self.page = PAGES[self.page_id]
        t = self.page.title
        super().__init__(window, notify, file_stem, start_dir, f"Check {t} links", parent)
        self._filling = False
        self._keep: str | None = None
        split = QSplitter(Qt.Orientation.Vertical)
        self.links = _Table(LINK_COLUMNS, (3,), f"{t} links", self)
        self.links.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(self._pane(self.links, "Links"))
        lower = QWidget()
        lay = QVBoxLayout(lower)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Pairs and checks at"))
        self.step = QComboBox()
        self.step.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.step.currentIndexChanged.connect(self._fill_at)
        row.addWidget(self.step)
        row.addStretch(1)
        lay.addLayout(row)
        self.views = QTabWidget()
        lay.addWidget(self.views, 1)
        self.pairs = _Table(PAIR_COLUMNS, (4, 5, 6, 7, 8, 10, 11), f"{t} pairs", self)
        self.pairs.table.itemChanged.connect(self._on_role_edit)
        self.pairs.table.itemSelectionChanged.connect(self._on_pair_pick)
        example = "tx:0" if self.page_id == "usb" else "d:1"
        self.views.addTab(self._pane(
            self.pairs, f"Pairs (double-click a role to correct it, for example {example})"),
            "Pairs")
        self.plot = PlotCanvas()
        self.views.addTab(self.plot, "Loss")
        self.eye_plot = PlotCanvas()
        self.views.addTab(self.eye_plot, "Eye")
        self.steps = _Table(STEP_COLUMNS, (2, 3), f"{t} speeds", self)
        self.views.addTab(self._pane(self.steps, "The whole link at each speed"), "Speeds")
        self.checks = _Table(CHECK_COLUMNS, (), f"{t} checks", self)
        self.views.addTab(self._pane(self.checks, "Checks at this speed"), "Checks")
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

    # --- the Setup tab ----------------------------------------------------------------

    def _setup_view(self) -> QWidget:
        w = QWidget()
        self.form = form = QFormLayout(w)
        self.numbers: dict[str, tuple[QLineEdit, float]] = {}
        #: Setup row -> the kinds of link it is for.
        self.for_kinds: dict[QWidget, tuple[str, ...]] = {}

        def number(key: str, label: str, scale: float, empty: str, tip: str,
                   *kinds: str) -> None:
            e = QLineEdit()
            e.setPlaceholderText(empty)
            e.setToolTip(plain(tip))
            e.editingFinished.connect(lambda: self._on_number(key))
            form.addRow(label, e)
            self.numbers[key] = (e, scale)
            self.for_kinds[e] = kinds

        def choice(key: str, label: str, items, *kinds: str) -> QComboBox:
            c = QComboBox()
            for text, v in items:
                c.addItem(text, v)
            c.activated.connect(lambda _i: self._set(**{key: c.currentData()}))
            form.addRow(label, c)
            self.for_kinds[c] = kinds
            return c
        self.board_is = self.termination = None
        if self.page_id == "usb":
            self.board_is = choice("board", "This board has", (
                ("From the parts at its ends", ""),
                ("The whole link: both ends are on it", WHOLE),
                ("A host or a device, up to its connector", PORT)), USB3)
            number("share", "Its share of the channel's loss (%)", 0.01,
                   "from what the board has", "How much of the whole channel's loss this board "
                   "may use. Empty: a host's or device's part.", USB3)
        if self.page_id == "lvds":
            number("rate_bps", "Bits in each pair (Mb/s)", 1e6, "655",
                   "The bit rate of one pair. On a display link this is 7 times the pixel "
                   "clock.", LVDS)
            self.termination = choice("termination", "The 100 Ω termination is", (
                ("Not said", ""), ("A resistor on this board", ON_BOARD),
                ("Inside the receiver", INSIDE)), LVDS)
        if self.page_id != "usb":
            number("skew_s", "Skew the receiver allows to the clock (ps)", 1e-12,
                   "0.1 UI" if self.page_id == "lvds" else "0.075 UI",
                   "From the receiver's datasheet: how far a data pair may be from the clock at "
                   "its pins, less what the package and the far board use.", LVDS, MIPI)
        number("extra_f", "Protection parts, capacitance per line (pF)", 1e-12,
               "from the parts' models", "The capacitance each ESD protection part puts on a "
               "line, from its datasheet.", USB2, USB3, LVDS, MIPI)
        self.want = choice("want", "It has to run at", (), USB2, USB3, LVDS, MIPI)
        row = QHBoxLayout()
        self.pair_p, self.pair_n, self.pair_role = QLineEdit(), QLineEdit(), QLineEdit()
        for e, text in ((self.pair_p, "positive net"), (self.pair_n, "negative net"),
                        (self.pair_role, ROLES)):
            e.setPlaceholderText(text)
            row.addWidget(e)
        self.pair_role.returnPressed.connect(self._on_pair)
        self.pair_btn = QPushButton("Set")
        self.pair_btn.clicked.connect(self._on_pair)
        row.addWidget(self.pair_btn)
        form.addRow("Role of a pair", row)
        return w

    # --- running ----------------------------------------------------------------------

    @classmethod
    def count_on(cls, board, project, xnets) -> int:
        return len(recognise(board, project, PAGES[cls.page_id], xnets)[0])

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._keep = self.links.selected_key()
        self._start(_pair_job, page=self.page_id, board=w.board, project=w.project,
                    xnets=w.xnets, settings=self.settings())

    def clear(self) -> None:
        super().clear()
        self._keep = None
        self._empty()

    def _empty(self) -> None:
        self._filling = True
        for t in (self.links, self.pairs, self.steps, self.checks):
            t.fill([], [])
        self.step.clear()
        self._filling = False
        self.plot.clear(f"No {self.page.title} link.")
        self.eye_plot.clear(f"No {self.page.title} link.")
        self.notes.setText("")
        self._fill_setup(None)

    def _on_done(self, res) -> None:
        self.result = res
        self._empty()

        def wanted(r: PairLinkResult) -> str:
            n = r.link.setup.want
            return next((g.step.label for g in r.steps if g.step.number == n), "-")
        self.links.fill([[
            _item(r.link.name), _item(KIND_NAMES[r.link.kind]), _item(" - ".join(r.link.ends)),
            _item(str(len(r.link.pairs)), len(r.link.pairs)), status_item(r.verdict),
            _item(highest_text(r)), _item(wanted(r)), _item(r.next_limit or "-")]
            for r in res.links], [r.link.name for r in res.links])
        verdicts = [r.verdict for r in res.links]
        n = len(verdicts)
        good, warn, bad = (verdicts.count(v) for v in ("PASS", "WARN", "FAIL"))
        if n:
            self.kpi.set_tiles([
                (str(n), "links", ""), (str(good), "pass", good_tone(good)),
                (str(warn), "warning", bad_tone(warn, n)),
                (str(bad), "fail", bad_tone(bad, n, "fail"))])
            self.status.setText(plain(ABOUT))
        else:
            self.kpi.set_tiles([])
            self.status.setText(plain(" ".join([
                f"No {self.page.title} link found: no pair is named as one (for example "
                f"{self.page.example}). Give each pair its role on the Setup tab below.",
                *res.skipped[:3]])))
        self.computed.emit()
        names = [r.link.name for r in res.links]
        if names:
            keep = self._keep
            self.links.select_keys([keep if keep is not None and keep in names else names[0]])

    def statuses(self) -> dict[str, str]:
        return self.result.net_verdicts() if self.result is not None else {}

    # --- the picked link --------------------------------------------------------------

    def _picked(self) -> PairLinkResult | None:
        key = self.links.selected_key()
        return next((r for r in (self.result.links if self.result is not None else ())
                     if r.link.name == key), None)

    def _on_pick(self) -> None:
        r = self._picked()
        if r is None or self._filling:
            return
        self._fill_setup(r)
        self.steps.fill([[
            _item(g.step.full, g.step.number), status_item(g.verdict),
            _num(g.step.nyquist_hz / 1e9, 3), _num(g.allowed_db), _item(g.allowed_from),
            _item(g.limited_by or "-")] for g in r.steps], [str(g.step.number) for g in r.steps])
        self.notes.setText(plain("\n\n".join([
            f"{r.link.name}: {ABOUT}", *r.notes,
            *(self.result.skipped if self.result is not None else ())])))
        self._filling = True
        self.step.clear()
        for g in r.steps:
            self.step.addItem(g.step.full, g.step.number)
        self.step.setCurrentIndex(self.step.findData(r.shown.step.number))
        self._filling = False
        self._fill_at()

    def _at(self) -> tuple[PairLinkResult, StepResult] | None:
        r = self._picked()
        g = next((g for g in r.steps if g.step.number == self.step.currentData()), None) \
            if r is not None else None
        return (r, g) if r is not None and g is not None else None

    def _fill_at(self) -> None:
        """The pairs, their plots and the checks, at the speed chosen."""
        at = self._at()
        if at is None or self._filling:
            return
        r, g = at
        hz = g.step.nyquist_hz
        solved = {p.pair.name: p for p in r.pairs}
        clock = solved.get("Clock")
        keep = self.pairs.selected_key()
        rows, keys = [], []
        for pair in r.link.pairs:
            p = solved.get(pair.name)
            z = p.zdiff if p is not None else None
            role = _item(pair.role.text)
            role.setFlags(role.flags() | Qt.ItemFlag.ItemIsEditable)
            rows.append([
                _item(pair.name), role, _item(pair.nets[0]), _item(pair.nets[1]),
                _num(p.at(p.il_db, hz) if p else None, 2),
                _num(p.at(p.rl_db, hz) if p else None),
                _num(p.skew_s * 1e12 if p else None, 2),
                _num((p.delay_s - clock.delay_s) * 1e12 if p and clock and p is not clock
                     else None),
                _num(p.delay_s * 1e12 if p else None),
                _item(f"{z[0]:.0f} to {z[1]:.0f}" if z else "-"),
                _num(p.length_mm if p else None), _num(p.vias if p else None, 0),
                _item(parts_text(pair))])
            keys.append(pair.name)
        self._filling = True
        self.pairs.fill(rows, keys)
        self.pairs.table.setColumnHidden(_TO_CLOCK, r.link.kind not in (LVDS, MIPI))
        self.checks.fill([[_item(c.where or "Link"), _item(c.name), _item(c.value),
                           _item(c.limit), status_item(c.status)] for c in g.checks],
                         [str(k) for k in range(len(g.checks))])
        if keep is not None and keep in keys:
            self.pairs.select_keys([keep])
        self._filling = False
        self._draw(r, g)
        self._draw_eye()

    def _draw(self, r: PairLinkResult, g: StepResult) -> None:
        traces = [Trace(p.pair.name, p.freqs / 1e9, -p.il_db, k % 6,
                        "--" if p.pair.role.kind in ("rx", "clk") else "-")
                  for k, p in enumerate(r.pairs)]
        ghz = g.step.nyquist_hz / 1e9
        ref = f"{g.step.label} Nyquist {ghz:g} GHz"
        if g.allowed_db is not None and traces:
            traces.append(Trace(f"{g.step.label} allowed at {ghz:g} GHz", traces[0].x[[0, -1]],
                                traces[0].y[[0, -1]] * 0 - g.allowed_db, 7, ":"))
        self.plot.set_traces(f"{r.link.name} · Loss of each pair", traces, x_label="Frequency",
                             x_unit="GHz", y_label="Sdd21", unit="dB", landmarks=[(ref, ghz)],
                             vertical=[(ghz, ref)], metrics=[ref])

    def _draw_eye(self) -> None:
        """The eye of the pair picked, or of the one with the lowest."""
        from fysa.sim.eye import eye_diagram
        at = self._at()
        if at is None:
            return
        r, g = at
        if r.link.kind == USB3:
            self.eye_plot.clear("USB 3 has no eye here: the receiver's equaliser decides much of "
                                "it, and its setting is not known. See the Loss tab.")
            return
        name = self.pairs.selected_key()
        if name not in g.eyes and g.eyes:
            name = min(g.eyes, key=lambda k: g.eyes[k].metrics.height_v)
        e = g.eyes.get(name or "")
        if e is None:
            self.eye_plot.clear("No eye for this pair.")
            return
        m = e.metrics
        self.eye_plot.set_eye(
            f"{r.link.name} · {name} at {g.step.label}", eye_diagram(e.wave, e.spu),
            differential=True, metrics=[f"Height {m.height_v * 1e3:.0f} mV",
                                        f"Width {m.width_ui:.2f} UI"], mask=e.mask)

    def _on_pair_pick(self) -> None:
        r, key = self._picked(), self.pairs.selected_key()
        if r is None or key is None or self._filling:
            return
        pair = next((p for p in r.link.pairs if p.name == key), None)
        if pair is not None:
            self._draw_eye()
            self.netPicked.emit(pair.nets[0])

    # --- what the user sets -----------------------------------------------------------

    def _fill_setup(self, r: PairLinkResult | None) -> None:
        s = r.link.setup if r is not None else LinkSetup()
        for w, kinds in self.for_kinds.items():
            w.setEnabled(r is not None and r.link.kind in kinds)
        for c, v in ((self.board_is, s.board), (self.termination, s.termination)):
            if c is not None:
                c.setCurrentIndex(max(c.findData(v), 0))
        self.want.clear()
        self.want.addItem("Not set: show the highest that passes", 0)
        for g in r.link.steps if r is not None else ():
            self.want.addItem(g.full, g.number)
        self.want.setCurrentIndex(max(self.want.findData(s.want), 0))
        for key, (e, scale) in self.numbers.items():
            v = getattr(s, key)
            e.setText("" if v is None else f"{v / scale:g}")

    def _set(self, **values) -> None:
        r = self._picked()
        if r is None:
            return
        setup = LinksSetup.of(self.main.project, self.page_id)
        s = setup.links.setdefault(r.link.name, LinkSetup())
        for k, v in values.items():
            setattr(s, k, v)
        self._save(setup)

    def _save(self, setup: LinksSetup) -> None:
        if setup.store(self.main.project, self.page_id):
            self.edited()

    def _on_number(self, key: str) -> None:
        r = self._picked()
        if r is None:
            return
        e, scale = self.numbers[key]
        text = e.text().strip().rstrip("%").strip()
        now = getattr(r.link.setup, key)
        if text == ("" if now is None else f"{now / scale:g}"):
            return
        if not text:
            self._set(**{key: None})
            return
        try:
            v = float(text) * scale
        except ValueError:
            v = -1.0
        if number_ok(key, v):
            self._set(**{key: v})
        else:
            self.notify(f"{text!r} is out of range for this figure.")
            self._fill_setup(r)

    def _on_role_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != _ROLE:
            return
        p = self.pairs.table.item(item.row(), _POSITIVE)
        text = item.text().strip().lower()
        role = role_from_text(text)
        if p is None or (text and role is None):
            self.notify(f"{text!r} {_BAD_ROLE}")
            self._fill_at()
            return
        r, net = self._picked(), p.text()
        setup = LinksSetup.of(self.main.project, self.page_id)
        # The role may have been typed for a net further along the pair.
        pair = next((x for x in (r.link.pairs if r is not None else ()) if x.nets[0] == net), None)
        old = next((k for k in (pair.p_nets if pair is not None else ()) if k in setup.pairs), net)
        if role is None:
            setup.pairs.pop(old, None)
        else:
            setup.pairs.setdefault(old, {})["role"] = role.text
        self._save(setup)

    def _on_pair(self) -> None:
        w = self.main
        if w.board is None or w.project is None:
            return
        p, n = self.pair_p.text().strip(), self.pair_n.text().strip()
        role = role_from_text(self.pair_role.text())
        missing = next((x for x in (p, n) if x not in w.board.nets), None)
        if missing is not None:
            self.notify(f"No net {missing!r} in the design.")
        elif p == n:
            self.notify("The two nets of a pair have to be different.")
        elif role is None:
            self.notify(f"{self.pair_role.text().strip()!r} {_BAD_ROLE}")
        else:
            setup = LinksSetup.of(w.project, self.page_id)
            setup.pairs[p] = {"n": n, "role": role.text}
            self._save(setup)
            for e in (self.pair_p, self.pair_n, self.pair_role):
                e.clear()


class LvdsTab(PairLinkTab):
    page_id = "lvds"


class UsbTab(PairLinkTab):
    page_id = "usb"


class MipiTab(PairLinkTab):
    page_id = "mipi"
