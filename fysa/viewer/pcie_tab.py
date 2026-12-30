"""The Interfaces tab's PCIe page: each PCI Express link against each
generation (:mod:`fysa.sim.pcie`).

The upper table has a row for each link, with the highest generation its
routing supports and what stops the next one. Below it, for the link picked:
its lanes, their loss against frequency, every generation, every check, and
what the user has to say about the link, which is saved with the project.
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

from fysa.pcie_links import CARD, SYSTEM, WHOLE, LinkSetup, PcieSetup, recognise, role_from_text
from fysa.sim.pcie import (
    ABOUT,
    BOARDS,
    GENERATIONS,
    UNCHECKED,
    Generation,
    LinkResult,
    caps_text,
    highest_text,
)
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plotting import PlotCanvas, Trace
from fysa.viewer.sim_tabs import _item, _Table

LINK_COLUMNS = ["Link", "Between", "Lanes", "This board is", "Verdict", "Highest generation",
                "Wanted", "What stops the next one"]
LANE_COLUMNS = ["Pair", "Role", "Positive net", "Negative net", "Highest generation",
                "Loss (dB)", "Allowed (dB)", "Return loss (dB)", "Skew (ps)", "Impedance (Ω)",
                "Length (mm)", "Vias", "Longest stub (mm)", "AC coupling"]
GEN_COLUMNS = ["Generation", "Verdict", "Nyquist (GHz)", "Loss allowed (dB)", "Allowed from",
               "Limited by"]
CHECK_COLUMNS = ["Where", "Check", "Value", "Limit", "Status"]
_ROLE, _POSITIVE = 1, 2
_ABSENT = ("No PCIe link found: no pair is named as one (for example PCIE_TX0_P). Give each pair "
           "its role on the Setup tab below.")
_BAD_ROLE = "is not a role: tx:0, rx:0, clk or none."


def _pcie_job(*, board, project, xnets, settings, progress):
    from fysa.sim.pcie import run_pcie
    return run_pcie(board, project, xnets, settings=settings, progress=progress)


def _num(v: float | None, digits: int = 1) -> QTableWidgetItem:
    return _item("-") if v is None else _item(f"{v:.{digits}f}", v)


class PcieTab(InterfacePage):
    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Check PCIe links", parent)
        self._filling = False
        self._keep: str | None = None
        split = QSplitter(Qt.Orientation.Vertical)
        self.links = _Table(LINK_COLUMNS, (2,), "PCIe links", self)
        self.links.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(self._pane(self.links, "Links"))
        lower = QWidget()
        lay = QVBoxLayout(lower)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Lanes and checks at"))
        self.gen = QComboBox()
        for g in GENERATIONS:
            self.gen.addItem(g.full, g.number)
        self.gen.currentIndexChanged.connect(self._fill_at)
        row.addWidget(self.gen)
        row.addStretch(1)
        lay.addLayout(row)
        self.views = QTabWidget()
        lay.addWidget(self.views, 1)
        self.lanes = _Table(LANE_COLUMNS, tuple(range(5, 9)) + (10, 11, 12), "PCIe lanes", self)
        self.lanes.table.itemChanged.connect(self._on_role_edit)
        self.lanes.table.itemSelectionChanged.connect(self._on_lane)
        self.views.addTab(self._pane(
            self.lanes, "Lanes (double-click a role to correct it, for example tx:1)"), "Lanes")
        self.plot = PlotCanvas()
        self.views.addTab(self.plot, "Loss")
        self.gens = _Table(GEN_COLUMNS, (2, 3), "PCIe generations", self)
        self.views.addTab(self._pane(self.gens, "The whole link at each generation"),
                          "Generations")
        self.checks = _Table(CHECK_COLUMNS, (), "PCIe checks", self)
        self.views.addTab(self._pane(self.checks, "Checks at this generation"), "Checks")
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
        self.board_is = QComboBox()
        for text, v in (("From the parts at its ends", ""),
                        ("The whole link: both ends are on it", WHOLE),
                        ("The system board, with the slot", SYSTEM),
                        ("The add-in card", CARD)):
            self.board_is.addItem(text, v)
        self.board_is.activated.connect(lambda _i: self._set(board=self.board_is.currentData()))
        form.addRow("This board is", self.board_is)
        self.share = QLineEdit()
        self.share.setPlaceholderText("from what the board is")
        self.share.setToolTip("How much of the whole channel's loss this board may use. Empty: "
                              "the published share of a system board or an add-in card.")
        self.share.editingFinished.connect(self._on_share)
        form.addRow("Its share of the channel's loss (%)", self.share)
        self.want = QComboBox()
        self.want.addItem("Not set: show the highest that passes", 0)
        for g in GENERATIONS:
            self.want.addItem(g.full, g.number)
        self.want.activated.connect(lambda _i: self._set(want=self.want.currentData()))
        form.addRow("It has to run at", self.want)
        row = QHBoxLayout()
        self.pair_p, self.pair_n, self.pair_role = QLineEdit(), QLineEdit(), QLineEdit()
        for e, text in ((self.pair_p, "positive net"), (self.pair_n, "negative net"),
                        (self.pair_role, "tx:0, rx:0, clk or none")):
            e.setPlaceholderText(text)
            row.addWidget(e)
        self.pair_role.returnPressed.connect(self._on_pair)
        self.pair_btn = QPushButton("Set")
        self.pair_btn.clicked.connect(self._on_pair)
        row.addWidget(self.pair_btn)
        form.addRow("Role of a pair", row)
        return w

    # --- running ----------------------------------------------------------------------

    @staticmethod
    def count_on(board, project, xnets) -> int:
        return len(recognise(board, PcieSetup.of(project), xnets)[0])

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._keep = self.links.selected_key()
        self._start(_pcie_job, board=w.board, project=w.project, xnets=w.xnets,
                    settings=self.settings())

    def clear(self) -> None:
        super().clear()
        self._keep = None
        self._empty()

    def _empty(self) -> None:
        self._filling = True
        for t in (self.links, self.lanes, self.gens, self.checks):
            t.fill([], [])
        self._filling = False
        self.plot.clear("No PCIe link.")
        self.notes.setText("")
        self._fill_setup(None)

    def _on_done(self, res) -> None:
        self.result = res
        self._empty()
        self.links.fill([[
            _item(r.link.name), _item(" - ".join(r.link.ends)), _item(f"x{r.link.width}",
                                                                      r.link.width),
            _item(BOARDS[r.link.board]), status_item(r.verdict), _item(highest_text(r)),
            _item(f"Gen {r.link.setup.want}" if r.link.setup.want else "-"),
            _item(r.next_limit or "-")] for r in res.links], [r.link.name for r in res.links])
        verdicts = [r.verdict for r in res.links]
        n, good = len(verdicts), verdicts.count("PASS")
        warn, bad, open_ = (verdicts.count(v) for v in ("WARN", "FAIL", UNCHECKED))
        if n:
            top = min(r.highest.gen.number if r.highest else 0 for r in res.links)
            self.kpi.set_tiles([
                (str(n), "links", ""), (str(good), "pass", good_tone(good)),
                (str(warn), "warning", bad_tone(warn, n)),
                (str(bad), "fail", bad_tone(bad, n, "fail")),
                *([(str(open_), "loss not judged", "warn")] if open_ else []),
                (f"Gen {top}" if top else "none", "highest on every link", "")])
            self.status.setText(plain(ABOUT))
        else:
            self.kpi.set_tiles([])
            self.status.setText(plain(" ".join([_ABSENT, *res.skipped])))
        self.computed.emit()
        names = [r.link.name for r in res.links]
        if names:
            keep = self._keep
            self.links.select_keys([keep if keep is not None and keep in names else names[0]])

    def statuses(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for r in self.result.links if self.result is not None else ():
            for p in r.link.pairs:
                got = [c.status for c in r.shown.checks
                       if c.where in (p.name, f"Lane {p.role.lane}")]
                v = next((s for s in ("FAIL", "WARN", UNCHECKED) if s in got), "PASS")
                out.update(dict.fromkeys((*p.p_nets, *p.n_nets), v))
        return out

    # --- the picked link --------------------------------------------------------------

    def _picked(self) -> LinkResult | None:
        key = self.links.selected_key()
        return next((r for r in (self.result.links if self.result is not None else ())
                     if r.link.name == key), None)

    def _on_pick(self) -> None:
        r = self._picked()
        if r is None or self._filling:
            return
        self._fill_setup(r)
        self.gens.fill([[
            _item(g.gen.full, g.gen.number), status_item(g.verdict),
            _num(g.gen.nyquist_hz / 1e9, 2), _num(g.allowed_db),
            _item(g.allowed_from or "not known: set the board's share on the Setup tab"),
            _item(g.limited_by or "-")] for g in r.gens], [str(g.gen.number) for g in r.gens])
        lines = [f"{r.link.name}: {ABOUT}", *r.notes, "Lane to lane skew: "
                 f"{r.lane_skew_s * 1e12:.0f} ps between the fastest and slowest pair of one "
                 "direction. It is not judged: the receiver takes it out.",
                 "Reference clock: " + (" / ".join(r.link.clock.nets) if r.link.clock is not None
                                        else "none found by name") + ". It is not judged.",
                 *(self.result.skipped if self.result is not None else ())]
        self.notes.setText(plain("\n\n".join(lines)))
        at = self.gen.findData(r.shown.gen.number)
        if at == self.gen.currentIndex():
            self._fill_at()
        else:
            self.gen.setCurrentIndex(at)

    def _fill_at(self) -> None:
        """The lanes, their plot and the checks, at the generation chosen."""
        r = self._picked()
        if r is None or self._filling:
            return
        g = next(g for g in r.gens if g.gen.number == self.gen.currentData())
        hz = g.gen.nyquist_hz
        rows, keys = [], []
        solved = {p.pair.name: p for p in r.pairs}
        for pair in r.link.pairs:
            p = solved.get(pair.name)
            best = r.lane_highest(pair)
            z = p.zdiff if p is not None else None
            role = _item(pair.role.text)
            role.setFlags(role.flags() | Qt.ItemFlag.ItemIsEditable)
            rows.append([
                _item(pair.name), role, _item(pair.nets[0]),
                _item(pair.nets[1]), _item(best.full if best else "none"),
                _num(p.at(p.il_db, hz) if p else None), _num(g.allowed_db),
                _num(p.at(p.rl_db, hz) if p else None), _num(p.skew_s * 1e12 if p else None, 2),
                _item(f"{z[0]:.0f} to {z[1]:.0f}" if z else "-"),
                _num(p.length_mm if p else None), _num(p.vias if p else None, 0),
                _num(p.stub_mm if p else None, 2), _item(caps_text(pair))])
            keys.append(pair.name)
        self._filling = True
        self.lanes.fill(rows, keys)
        self.checks.fill([[_item(c.where or "Link"), _item(c.name), _item(c.value),
                           _item(c.limit), status_item(c.status)] for c in g.checks],
                         [str(k) for k in range(len(g.checks))])
        self._filling = False
        self._draw(r, g.gen, g.allowed_db)

    def _draw(self, r: LinkResult, gen: Generation, allowed: float | None) -> None:
        traces = [Trace(p.pair.name, p.freqs / 1e9, -p.il_db, k % 6,
                        "-" if p.pair.role.kind == "tx" else "--")
                  for k, p in enumerate(r.pairs)]
        ghz = gen.nyquist_hz / 1e9
        ref = f"{gen.label} Nyquist {ghz:g} GHz"
        if allowed is not None and traces:
            traces.append(Trace(f"{gen.label} allowed at {ghz:g} GHz",
                                traces[0].x[[0, -1]], traces[0].y[[0, -1]] * 0 - allowed, 7, ":"))
        self.plot.set_traces(f"{r.link.name} · Loss of each pair", traces, x_label="Frequency",
                             x_unit="GHz", y_label="Sdd21", unit="dB", landmarks=[(ref, ghz)],
                             vertical=[(ghz, ref)], metrics=[ref])

    def _on_lane(self) -> None:
        r, key = self._picked(), self.lanes.selected_key()
        if r is None or key is None or self._filling:
            return
        pair = next((p for p in r.link.pairs if p.name == key), None)
        if pair is not None:
            self.netPicked.emit(pair.nets[0])

    # --- what the user sets -----------------------------------------------------------

    def _fill_setup(self, r: LinkResult | None) -> None:
        s = r.link.setup if r is not None else LinkSetup()
        for w in (self.board_is, self.share, self.want):
            w.setEnabled(r is not None)
        self.board_is.setCurrentIndex(max(self.board_is.findData(s.board), 0))
        self.want.setCurrentIndex(max(self.want.findData(s.want), 0))
        self.share.setText("" if s.share is None else f"{s.share * 100:g}")

    def _set(self, **values) -> None:
        r = self._picked()
        if r is None:
            return
        setup = PcieSetup.of(self.main.project)
        s = setup.links.setdefault(r.link.name, LinkSetup())
        for k, v in values.items():
            setattr(s, k, v)
        self._save(setup)

    def _save(self, setup: PcieSetup) -> None:
        new = setup.to_dict()
        if new != self.main.project.pcie:
            self.main.project.pcie = new
            self.edited()

    def _on_share(self) -> None:
        text = self.share.text().strip().rstrip("%").strip()
        r = self._picked()
        if r is None:
            return
        if not text:
            self._set(share=None)
            return
        try:
            v = float(text)
        except ValueError:
            v = 0.0
        if 0 < v <= 100:
            self._set(share=v / 100)
        else:
            self.notify("The share of the loss is a percentage from 1 to 100.")
            self._fill_setup(r)

    def _on_role_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != _ROLE:
            return
        table = self.lanes.table
        p = table.item(item.row(), _POSITIVE)
        text = item.text().strip().lower()
        role = role_from_text(text)
        if p is None or (text and role is None):
            self.notify(f"{text!r} {_BAD_ROLE}")
            self._fill_at()
            return
        r, net = self._picked(), p.text()
        setup = PcieSetup.of(self.main.project)
        # The role may have been typed for the net on the capacitors' other side.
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
            setup = PcieSetup.of(w.project)
            setup.pairs[p] = {"n": n, "role": role.text}
            self._save(setup)
            for e in (self.pair_p, self.pair_n, self.pair_role):
                e.clear()
