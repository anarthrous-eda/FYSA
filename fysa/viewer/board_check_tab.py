"""The Board check tab: geometry rules read from the layout
(:mod:`fysa.boardcheck`).

*Findings* lists what breaks a rule, one row for each place or group of
repeats; picking a row marks it on the board. *Checks and limits* has every
check with its verdict, its limits and where they come from. *Net groups*
and *Part types* show what each net and part was taken for, and let the user
correct it.

The limits can be saved under a name as a profile, picked for any board, and
exported and imported (:mod:`fysa.boardcheck.profiles`).

A change of one limit runs only its own check again. Accepting a finding
runs nothing.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.boardcheck import (
    FAIL,
    GROUPS,
    PASS,
    RULES,
    UNCHECKED,
    WARN,
    BoardCheckResult,
    CheckResult,
    CheckSetup,
    Finding,
    Rule,
    run_board_check,
)
from fysa.boardcheck import profiles as pf
from fysa.boardcheck.groups import NET_GROUPS
from fysa.boardcheck.parts import KINDS
from fysa.boardcheck.run import settle
from fysa.boardcheck.setup import Accepted
from fysa.viewer.check_profiles_dialog import ExportProfilesDialog, ImportProfilesDialog, count
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import STATUS_GLYPH, STATUS_TEXT, bad_tone, good_tone, status_colour
from fysa.viewer.plain_text import plain
from fysa.viewer.sim_tabs import _item, _SimTab, _Table

FINDING_COLUMNS = ["Verdict", "Check", "Nets", "Where", "Measured", "Limit", "Source"]
CHECK_COLUMNS = ["Check", "Verdict", "Findings", "Limit", "Unit", "Source, or what was looked at"]
NET_COLUMNS = ["Net", "Group", "Why", "Connector"]
PART_COLUMNS = ["Part", "Type", "Value", "Footprint"]
_LIMIT_COL = 3
_BY_FYSA = "as FYSA sorts it"
_ROLE = Qt.ItemDataRole.UserRole


def _number(text: str) -> float:
    return float(text.strip().replace(",", "."))


class BoardCheckTab(_SimTab):
    #: A finding to mark on the board (a fysa.boardcheck.Finding).
    findingPicked = Signal(object)
    #: The setup changed and is in the project.
    setupChanged = Signal()

    def __init__(self, window, notify: Callable[[str], None], file_stem: Callable[[], str],
                 start_dir: Callable[[], str], parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Run board check", parent)
        self.result: BoardCheckResult | None = None
        self._only: list[str] | None = None
        self._pending: set[str] = set()
        self._by_key: dict[str, Finding] = {}
        self._filling = False
        self.views = QTabWidget()
        self.views.addTab(self._build_findings(), "Findings")
        self.views.addTab(self._build_checks(), "Checks and limits")
        self.nets, self.net_kind = self._build_sorting(
            "Net groups", NET_COLUMNS, NET_GROUPS, self._sort_nets,
            "Which group each net is in decides which checks it gets. Select nets and set their "
            "group if FYSA has it wrong, then run the check again.")
        self.parts, self.part_kind = self._build_sorting(
            "Part types", PART_COLUMNS, KINDS, self._sort_parts,
            "The type is a guess from the part's name, value and footprint. Select parts and set "
            "their type if FYSA has it wrong, then run the check again.")
        self.body.addWidget(self.views)
        self._show_detail()

    # --- the pages ------------------------------------------------------------------

    def _build_findings(self) -> QWidget:
        page = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        lay = QVBoxLayout(top)
        lay.setContentsMargins(0, 0, 0, 0)
        self.findings = _Table(FINDING_COLUMNS, (), "Board check", self)
        bar = self.findings.bar("Findings, worst first")
        self.show_accepted = QCheckBox("Show accepted")
        self.show_accepted.setToolTip("Also list the findings you accepted")
        self.show_accepted.toggled.connect(self._fill_findings)
        bar.insertWidget(2, self.show_accepted)
        lay.addLayout(bar)
        lay.addWidget(self.findings.table)
        self.findings.table.itemSelectionChanged.connect(self._on_pick)
        page.addWidget(top)
        low = QWidget()
        lay = QVBoxLayout(low)
        lay.setContentsMargins(0, 0, 0, 0)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.detail, 1)
        row = QHBoxLayout()
        self.board_btn = QPushButton("Show on board")
        self.board_btn.clicked.connect(lambda: self.main._go_to_tab("Board"))
        self.tab_btn = QPushButton()
        self.tab_btn.clicked.connect(self._open_tab)
        self.accept_btn = QPushButton()
        self.accept_btn.clicked.connect(self._accept)
        for b in (self.board_btn, self.tab_btn, self.accept_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        page.addWidget(low)
        page.setStretchFactor(0, 4)
        page.setStretchFactor(1, 1)
        return page

    def _build_checks(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        note = QLabel("Untick a check, or a whole group, to leave it out. Double-click a limit to "
                      "change it; empty it for FYSA's own. A limit with no published source only "
                      "gives warnings until you type your own.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addLayout(self._build_profiles())
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(CHECK_COLUMNS)
        self.tree.setEditTriggers(QTreeWidget.EditTrigger.NoEditTriggers)
        self.tree.itemDoubleClicked.connect(self._edit_limit)
        self.tree.itemChanged.connect(self._on_tree)
        self.tree.currentItemChanged.connect(lambda *_a: self._show_rule())
        lay.addWidget(self.tree, 1)
        self.about = QLabel()
        self.about.setWordWrap(True)
        self.about.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(self.about)
        row = QHBoxLayout()
        self.reset_btn = QPushButton("Reset every limit")
        self.reset_btn.setToolTip("Go back to FYSA's own limits. Your profiles are kept.")
        self.reset_btn.clicked.connect(self._reset_limits)
        row.addWidget(self.reset_btn)
        row.addStretch(1)
        lay.addLayout(row)
        return page

    def _build_profiles(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Limit profile"))
        self.profile = QComboBox()
        self.profile.setMinimumWidth(220)
        self.profile.setToolTip("A set of limits saved under a name, for any board. Picking one "
                                "changes the limits only, not which checks are on.")
        self.profile.activated.connect(self._pick_profile)
        row.addWidget(self.profile)

        def button(text: str, tip: str, slot: Callable[[], object]) -> QPushButton:
            b = QPushButton(text)
            b.setToolTip(plain(tip))
            b.clicked.connect(lambda: slot())
            row.addWidget(b)
            return b
        self.save_btn = button("Save", "Save this board's limits in the profile",
                               self._save_profile)
        self.save_as_btn = button("Save as…", "Save this board's limits as a new profile",
                                  self._save_profile_as)
        self.rename_btn = button("Rename…", "Give the profile another name", self._rename_profile)
        self.delete_btn = button("Delete…", "Delete the profile. This board keeps its limits.",
                                 self._delete_profile)
        row.addStretch(1)
        self.import_btn = button("Import…", "Add profiles from a file", self._import_profiles)
        self.export_btn = button("Export…", "", self._export_profiles)
        return row

    def _build_sorting(self, title: str, columns: list[str], kinds: tuple[str, ...],
                       apply: Callable[[], None], text: str) -> tuple[_Table, QComboBox]:
        page = QWidget()
        lay = QVBoxLayout(page)
        note = QLabel(text)
        note.setWordWrap(True)
        lay.addWidget(note)
        table = _Table(columns, (), title, self)
        table.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        bar = table.bar(title)
        kind = QComboBox()
        for k in (*kinds, _BY_FYSA):
            kind.addItem(k)
        button = QPushButton("Set for the selected rows")
        button.clicked.connect(apply)
        bar.insertWidget(2, kind)
        bar.insertWidget(3, button)
        lay.addLayout(bar)
        lay.addWidget(table.table)
        self.views.addTab(page, title)
        return table, kind

    # --- running ---------------------------------------------------------------------------

    def setup(self) -> CheckSetup:
        return CheckSetup.of(self.main.project)

    def _keep(self, setup: CheckSetup) -> None:
        self.main.project.board_check = setup.to_dict()
        self.setupChanged.emit()

    def run(self) -> None:
        self._run(None)

    def _run(self, only: list[str] | None) -> None:
        if not self.ready():
            if only:
                self._pending |= set(only)              # after the run that is on now
            return
        self._only = only
        w = self.main
        scan = w.current_result(w.coupling_tab)
        self._start(run_board_check, board=w.board, project=w.project, xnets=w.xnets,
                    copper=w.copper, coupling=scan.coupling if scan is not None else None,
                    only=only)

    def _on_done(self, res: BoardCheckResult) -> None:
        if self._only is not None and self.result is not None:
            new = {c.rule.id: c for c in res.checks}
            have = {c.rule.id: c for c in self.result.checks} | new
            off = self.setup().off
            res = BoardCheckResult(
                [have[r.id] for r in RULES if r.id in have and r.id not in off],
                [r for r in RULES if r.id in off], [], self.result.net_groups,
                self.result.part_kinds)
        self.result = res
        partly = self._only is not None
        self._only = None
        self._fill()
        if not partly:
            self.computed.emit()

    def _on_finished(self) -> None:
        super()._on_finished()
        if self._pending:
            again, self._pending = sorted(self._pending), set()
            self._run(again)

    def clear(self) -> None:
        super().clear()
        self._pending = set()
        self._by_key = {}
        for t in (self.findings, self.nets, self.parts):
            t.fill([], [])
        self._fill_tree()
        self._show_detail()

    def set_stale(self, stale: bool) -> None:
        super().set_stale(stale)
        self._fill_tree()

    def pages_changed(self) -> None:
        """An Interfaces page has another verdict: this tab quotes them."""
        if self.result is not None:
            self._fill_tree()

    # --- showing ------------------------------------------------------------------------------

    def _check(self, rule_id: str) -> CheckResult | None:
        return None if self.result is None else next(
            (c for c in self.result.checks if c.rule.id == rule_id), None)

    def page_verdicts(self) -> dict[str, str]:
        """What the Interfaces pages say now."""
        order = (FAIL, WARN, PASS)
        out = {}
        for name, page in self.main.interfaces_tab.pages.items():
            have = set() if page.stale else set(page.statuses().values())
            out[name] = next((s for s in order if s in have), "")
        return out

    def _fill(self) -> None:
        r = self.result
        if r is None:
            return
        n = {s: r.count(s) for s in (FAIL, WARN, PASS, UNCHECKED)}
        done = n[FAIL] + n[WARN] + n[PASS]
        accepted = len(r.findings) - len(r.open)
        self.status.setText(f"{len(r.checks)} checks, {len(r.open)} open findings."
                            + (f" {len(r.off)} checks are switched off." if r.off else ""))
        self.kpi.set_tiles([
            (str(n[FAIL]), "checks failed", bad_tone(n[FAIL], done, "fail")),
            (str(n[WARN]), "checks with a warning", bad_tone(n[WARN], done)),
            (str(n[PASS]), "checks passed", good_tone(n[PASS])),
            (str(n[UNCHECKED]), "not checked", ""),
            (str(accepted), "findings accepted", "")])
        self._fill_findings()
        self._fill_tree()
        self._fill_sorting()
        self.main.show_findings(r.open)

    def _fill_findings(self) -> None:
        r = self.result
        keep = self.findings.selected_key()
        shown = [] if r is None else r.findings if self.show_accepted.isChecked() else r.open
        self._by_key = {f.key: f for f in shown}
        rows = []
        for f in self._by_key.values():
            first = status_item(f.status) if f.accepted is None else status_item(UNCHECKED,
                                                                                 "accepted")
            rows.append([first, _item(f"{f.rule_id} {f.rule.title}"), _item(f.nets_text),
                         _item(f.where), _item(f.measured), _item(f.limit), _item(f.source)])
        t = self.findings.table
        t.blockSignals(True)
        self.findings.fill(rows, list(self._by_key))
        for col, widest in ((2, 320), (3, 320), (4, 260), (6, 260)):
            t.setColumnWidth(col, min(t.columnWidth(col), widest))
        if keep in self._by_key:
            self.findings.select_keys([keep])
        t.blockSignals(False)
        self._show_detail()

    def _finding(self) -> Finding | None:
        return self._by_key.get(self.findings.selected_key() or "")

    def _on_pick(self) -> None:
        f = self._finding()
        self._show_detail()
        if f is not None:
            self.findingPicked.emit(f)

    def _show_detail(self) -> None:
        f = self._finding()
        for b in (self.board_btn, self.tab_btn, self.accept_btn):
            b.setEnabled(f is not None)
        self.tab_btn.setVisible(f is not None and bool(f.rule.tab))
        self.accept_btn.setText("Take back" if f is not None and f.accepted is not None
                                else "Accept…")
        self.accept_btn.setToolTip("Keep this finding with a note, and stop counting it. It comes "
                                   "back if the copper there changes.")
        if f is None:
            self.detail.setText("Pick a finding to see it on the board." if self._by_key else
                                "" if self.result is None else "Nothing to show.")
            return
        self.tab_btn.setText(f"Open in {f.rule.tab}")
        lines = [f"{f.rule_id} {f.rule.title}. {f.rule.about}", f.detail,
                 f"What to do: {f.rule.advice}", f"Limit: {f.limit}. Source: {f.source}."]
        if len(f.nets) > 3:
            lines.append("Nets: " + ", ".join(f.nets))
        if f.accepted is not None:
            lines.append(f"Accepted: {f.accepted or 'no note'}")
        elif f.reopened:
            lines.append("You accepted this before, but the copper there has changed since.")
        self.detail.setText("\n".join(x for x in lines if x))

    def _open_tab(self) -> None:
        f = self._finding()
        if f is not None and f.rule.tab:
            self.main._go_to_tab(f.rule.tab)
            self.main._on_impedance_pick(f.nets[0])

    def _accept(self) -> None:
        f = self._finding()
        if f is None or self.main.project is None:
            return
        setup = self.setup()
        if f.accepted is not None:
            setup.accepted.pop(f.key, None)
            f.accepted = None
        else:
            note, ok = QInputDialog.getText(self, "Accept this finding", "Why it is fine here:")
            if not ok:
                return
            setup.accepted[f.key] = Accepted(note.strip(), f.copper)
            f.accepted, f.reopened = note.strip(), False
        self._keep(setup)
        c = self._check(f.rule_id)
        if c is not None:
            settle(c)
        self._fill()

    # --- checks and limits -------------------------------------------------------------------------

    def _fill_tree(self) -> None:
        self._filling = True
        cur = self.tree.currentItem()
        at = cur.data(0, _ROLE) if cur is not None else None
        closed = {g.text(0) for g in self._groups() if not g.isExpanded()}
        first = self.tree.topLevelItemCount() == 0
        self.tree.clear()
        setup = self.setup()
        pages = self.page_verdicts() if self.result is not None else {}
        for name in GROUPS:
            g = QTreeWidgetItem([name])
            g.setFlags(g.flags() | Qt.ItemFlag.ItemIsAutoTristate
                       | Qt.ItemFlag.ItemIsUserCheckable)
            self.tree.addTopLevelItem(g)
            for r in (r for r in RULES if r.group == name):
                it = self._rule_row(r, setup, pages)
                g.addChild(it)
                if at == (r.id, ""):
                    self.tree.setCurrentItem(it)
                for k in r.limits:
                    v = setup.limit(r.id, k.key)
                    row = QTreeWidgetItem([
                        k.label, "", "", "" if v is None else f"{v:.4g}", k.unit,
                        "Yours" if setup.is_yours(r.id, k.key) else k.source])
                    row.setData(0, _ROLE, (r.id, k.key))
                    row.setFlags(row.flags() | Qt.ItemFlag.ItemIsEditable)
                    row.setToolTip(5, plain(row.text(5)))
                    it.addChild(row)
                    if at == (r.id, k.key):
                        self.tree.setCurrentItem(row)
                it.setExpanded(True)
            g.setExpanded(name not in closed)
        if first:
            for i, w in enumerate((330, 110, 80, 70, 90)):
                self.tree.setColumnWidth(i, w)
            self.tree.header().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self._filling = False
        self._show_rule()
        self._fill_profiles()

    def _groups(self) -> list[QTreeWidgetItem]:
        return [g for i in range(self.tree.topLevelItemCount())
                if (g := self.tree.topLevelItem(i)) is not None]

    def _rule_row(self, r: Rule, setup: CheckSetup, pages: dict[str, str]) -> QTreeWidgetItem:
        c = self._check(r.id)
        on = r.id not in setup.off
        verdict, found, looked = "", "", ""
        if not on:
            verdict = "switched off"
        elif c is not None:
            verdict = f"{STATUS_GLYPH[c.status]} {STATUS_TEXT[c.status]}"
            found = str(len(c.open)) if c.status != UNCHECKED else ""
            looked = c.missing[0] if c.missing else c.looked_at
            for page in c.elsewhere:
                s = pages.get(page, "")
                looked += f" {page} page: {STATUS_TEXT[s] if s else 'not run'}."
        it = QTreeWidgetItem([f"{r.id} {r.title}", verdict, found, "", "", looked])
        it.setData(0, _ROLE, (r.id, ""))
        it.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        it.setToolTip(0, plain(r.about))
        it.setToolTip(5, plain(looked))
        if on and c is not None:
            colour = _T()["fg_dim"] if self.stale else status_colour(c.status)
            it.setForeground(1, QBrush(QColor(colour)))
        return it

    def _show_rule(self) -> None:
        it = self.tree.currentItem()
        at = it.data(0, _ROLE) if it is not None else None
        r = next((r for r in RULES if at and r.id == at[0]), None)
        if r is None:
            self.about.setText("")
            return
        c = self._check(r.id)
        lines = [f"{r.id} {r.title}. {r.about}", f"What to do: {r.advice}",
                 f"Source: {r.source}." if r.source else "Source: FYSA's own rule.",
                 *([*c.missing, *c.notes] if c is not None else [])]
        self.about.setText("\n".join(lines))

    def _edit_limit(self, it: QTreeWidgetItem, column: int) -> None:
        at = it.data(0, _ROLE)
        if at and at[1] and column == _LIMIT_COL:
            self.tree.editItem(it, column)

    def _on_tree(self, it: QTreeWidgetItem, column: int) -> None:
        if self._filling or self.main.project is None:
            return
        at = it.data(0, _ROLE)
        if not at:                                      # a group: its checks report themselves
            return
        rule_id, key = at
        setup = self.setup()
        if key:
            if column != _LIMIT_COL:
                return
            text = it.text(_LIMIT_COL)
            try:
                value = _number(text) if text.strip() else None
                if value is not None and value == setup.default(rule_id, key).value:
                    value = None
                setup.set_limit(rule_id, key, value)
            except ValueError:
                self.notify(plain(f"{text!r} is not a limit."))
                self._later(self._fill_tree)
                return
        elif it.checkState(0) == Qt.CheckState.Unchecked:
            setup.off.add(rule_id)
        else:
            setup.off.discard(rule_id)
        if setup == self.setup():
            return
        self._keep(setup)
        self._after_change({rule_id})

    def _later(self, fn: Callable[[], None]) -> None:
        """Not from inside the tree's own signal, which is still using the row."""
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self, fn)

    def _after_change(self, rules: set[str]) -> None:
        """Bring the result in line with a new limit or a check switched on or
        off, running only the checks concerned."""
        if self.result is None:
            self._later(self._fill_tree)
            return
        self._pending |= rules

        def go() -> None:
            todo, self._pending = self._pending, set()
            if not todo or self.result is None:
                return
            off = self.setup().off
            self.result.checks = [c for c in self.result.checks if c.rule.id not in off]
            self.result.off = [r for r in RULES if r.id in off]
            self._fill()
            if todo - off:
                self._run(sorted(todo - off))
        self._later(go)

    def _reset_limits(self) -> None:
        setup = self.setup()
        if self.main.project is not None and (setup.limits or setup.profile):
            self._use_limits("", {})

    # --- limit profiles ----------------------------------------------------------------------------

    def _profiles(self) -> pf.Profiles:
        """The user's profiles; none when their file can't be read."""
        try:
            return pf.load()
        except pf.ProfileError as e:
            self.notify(plain(str(e)))
            return {}

    def _save_profiles(self, change: Callable[[pf.Profiles], None]) -> bool:
        """Carry out *change* on the user's profiles and save them."""
        try:
            have = pf.load()
            change(have)
            pf.save(have)
        except (pf.ProfileError, OSError) as e:
            QMessageBox.warning(self, "Board Check Profiles", plain(
                f"Your profiles could not be saved.\n\n{e}\n\nThey are in {pf.store_path()}"))
            return False
        return True

    @staticmethod
    def _saved(setup: CheckSetup, have: pf.Profiles) -> bool:
        """The board's limits are those of its profile, or FYSA's own."""
        if not setup.profile:
            return not setup.limits
        name = pf.find(have, setup.profile)
        return name is not None and have[name] == setup.limits

    def _fill_profiles(self) -> None:
        setup, have = self.setup(), self._profiles()
        name = pf.find(have, setup.profile) if setup.profile else None
        saved = self._saved(setup, have)
        c = self.profile
        c.blockSignals(True)
        c.clear()
        if not saved:                       # no item to pick: what the board has now
            c.addItem(f"{name} (changed)" if name else
                      f"{setup.profile} (not in your profiles)" if setup.profile else
                      "Not saved as a profile")
        c.addItem(pf.OWN, "")
        for n in pf.in_order(have):
            c.addItem(n, n)
        c.setCurrentIndex(0 if not saved else c.findData(name or ""))
        c.blockSignals(False)
        project = self.main.project is not None
        c.setEnabled(project)
        self.save_btn.setEnabled(project and not saved)
        self.save_as_btn.setEnabled(project)
        self.reset_btn.setEnabled(project and bool(setup.limits or setup.profile))
        self.rename_btn.setEnabled(name is not None)
        self.delete_btn.setEnabled(name is not None)
        self.export_btn.setEnabled(bool(have))
        self.export_btn.setToolTip("Write profiles to a file, for another computer or user"
                                   if have else "Save a profile first")

    def _use_limits(self, name: str, limits: dict[str, float]) -> None:
        """Give the board these limits, which are those of profile *name*."""
        setup = self.setup()
        old = setup.limits
        changed = {k.split(".")[0] for k in old.keys() | limits.keys()
                   if old.get(k) != limits.get(k)}
        setup.profile, setup.limits = name, dict(limits)
        self._keep(setup)
        self._fill_profiles()
        if changed:
            self._after_change(changed)

    def _pick_profile(self, index: int) -> None:
        name = self.profile.itemData(index)
        if name is None:                                    # what the board has now
            return
        if not self._keep_or_drop():
            self._fill_profiles()
            return
        have = self._profiles()
        if name and name not in have:                       # deleted in another window
            self._fill_profiles()
            return
        self._use_limits(name, have[name] if name else {})

    def _keep_or_drop(self) -> bool:
        """Ask about limits that no profile has, before they are replaced.
        False to stay with them."""
        setup = self.setup()
        if self._saved(setup, self._profiles()):
            return True
        where = f"the profile {setup.profile}" if setup.profile else "a profile"
        std = QMessageBox.StandardButton
        ans = QMessageBox.question(
            self, "Board Check Profiles",
            plain(f"This board's limits are not saved in {where}. Save them first?"),
            std.Save | std.Discard | std.Cancel, std.Save)
        return ans == std.Discard or (ans == std.Save and self._save_profile())

    def _ask_name(self, title: str, start: str) -> str | None:
        text = start
        while True:
            text, ok = QInputDialog.getText(self, title, "Name of the profile:", text=text)
            if not ok:
                return None
            try:
                return pf.clean_name(text)
            except pf.ProfileError as e:
                QMessageBox.warning(self, title, plain(str(e)))

    def _save_profile(self) -> bool:
        setup = self.setup()
        if not setup.profile:
            return self._save_profile_as()
        return self._store(setup.profile)

    def _save_profile_as(self) -> bool:
        title = "Save Limits as a Profile"
        name = self._ask_name(title, "")
        if name is None:
            return False
        old = pf.find(self._profiles(), name)
        if old is not None and QMessageBox.question(
                self, title, plain(f"You already have a profile named {old}. Overwrite it?")) \
                != QMessageBox.StandardButton.Yes:
            return False
        return self._store(name)

    def _store(self, name: str) -> bool:
        """Save the board's limits as profile *name*, which the board then has."""
        setup = self.setup()
        if not self._save_profiles(lambda have: pf.put(have, name, setup.limits)):
            return False
        setup.profile = name
        self._keep(setup)
        self._fill_profiles()
        self.notify(plain(f"Saved the profile {name}."))
        return True

    def _rename_profile(self) -> None:
        setup, have = self.setup(), self._profiles()
        old = pf.find(have, setup.profile)
        name = self._ask_name("Rename Profile", old) if old else None
        if old is None or name is None or name == old:
            return
        taken = pf.find(have, name)
        if taken not in (None, old):
            QMessageBox.warning(self, "Rename Profile",
                                plain(f"You already have a profile named {taken}."))
            return

        def change(p: pf.Profiles) -> None:
            limits = p.pop(old, have[old])
            pf.put(p, name, limits)
        if self._save_profiles(change):
            setup.profile = name
            self._keep(setup)
            self._fill_profiles()

    def _delete_profile(self) -> None:
        setup = self.setup()
        name = pf.find(self._profiles(), setup.profile)
        if name is None or QMessageBox.question(
                self, "Delete Profile",
                plain(f"Delete the profile {name}? This can't be undone. This board keeps its "
                      "limits.")) != QMessageBox.StandardButton.Yes:
            return

        def change(have: pf.Profiles) -> None:
            have.pop(name, None)
        if self._save_profiles(change):
            setup.profile = ""
            self._keep(setup)
            self._fill_profiles()

    def _export_profiles(self) -> None:
        have, setup = self._profiles(), self.setup()
        if not have:
            return
        names = list(have)
        changed = not self._saved(setup, have)
        if len(have) > 1 or changed:
            note = ("This board's limits are not saved in a profile, so they are not in the list. "
                    "Cancel and save them first to export them." if changed else "")
            if changed and pf.find(have, setup.profile):
                note = (f"This board's changes to {setup.profile} are not saved, so they are not "
                        "exported. Cancel and save them first to export them.")
            dlg = ExportProfilesDialog(have, note, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            names = dlg.chosen()
        start = str(Path(self.start_dir()) / pf.DEFAULT_NAME)
        path, _ = QFileDialog.getSaveFileName(self, "Export Board Check Profiles", start,
                                              pf.FILE_FILTER)
        if not path:
            return
        try:
            done = pf.write(path, {n: have[n] for n in names})
        except OSError as e:
            QMessageBox.warning(self, "Export Board Check Profiles", plain(
                f"Could not write {Path(path).name}: {e.strerror or e}."))
            return
        self.notify(plain(f"Exported {count(len(names))} to {done.name}."))

    def _import_profiles(self) -> None:
        title = "Import Board Check Profiles"
        path, _ = QFileDialog.getOpenFileName(self, title, self.start_dir(), pf.FILE_FILTER)
        if not path:
            return
        try:
            parsed = pf.read(path)
            mine = pf.load()
        except pf.ProfileError as e:
            QMessageBox.warning(self, title, plain(str(e)))
            return
        if not parsed.profiles:
            QMessageBox.information(self, title, plain("\n".join(
                [f"{parsed.path.name} has no profiles to import.", *parsed.notes])))
            return
        dlg = ImportProfilesDialog(parsed, mine, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        names = dlg.chosen()
        setup = self.setup()
        followed = bool(setup.profile) and self._saved(setup, mine)

        def change(have: pf.Profiles) -> None:
            for n in names:
                pf.put(have, n, parsed.profiles[n])
        if not self._save_profiles(change):
            return
        # A board that has a profile as it was saved goes along with its new limits.
        mine_now = pf.find(names, setup.profile)
        if followed and mine_now is not None:
            self._use_limits(mine_now, parsed.profiles[mine_now])
        self._fill_profiles()
        self.notify(plain(f"Imported {count(len(names))}. Pick one under Limit profile to use it."))

    # --- nets and parts ----------------------------------------------------------------------------

    def _fill_sorting(self) -> None:
        r, board = self.result, self.main.board
        if r is None or board is None:
            return
        setup = self.setup()
        jacks: dict[str, list[str]] = {}
        parts = {c.designator: c for c in board.components}
        of = {n: x.name for x in self.main.xnets.xnets for n in x.nets} if self.main.xnets else {}
        for d, kind in r.part_kinds.items():
            if kind == "connector":
                for n in parts[d].nets:
                    jacks.setdefault(of.get(n, n), []).append(d)
        order = {g: i for i, g in enumerate(NET_GROUPS)}
        nets = sorted(r.net_groups.items(), key=lambda t: (order.get(t[1][0], 9), t[0]))
        self.nets.fill([[_item(x), _item(setup.nets.get(x, g)),
                         _item("set by hand" if x in setup.nets else why),
                         _item(", ".join(sorted(jacks.get(x, ()))))]
                        for x, (g, why) in nets], [x for x, _g in nets])
        rows = sorted(r.part_kinds)
        self.parts.fill([[_item(d), _item(setup.parts.get(d, r.part_kinds[d])),
                          _item(parts[d].value_text), _item(parts[d].footprint)] for d in rows],
                        rows)

    def _sort(self, table: _Table, kind: str, which: str) -> None:
        keys = table.selected_keys()
        if not keys or self.main.project is None:
            return
        setup = self.setup()
        by_hand: dict[str, str] = getattr(setup, which)
        for k in keys:
            if kind == _BY_FYSA:
                by_hand.pop(k, None)
            else:
                by_hand[k] = kind
        self._keep(setup)
        self._fill_sorting()
        table.select_keys(keys)
        self.main.board_check_stale()

    def _sort_nets(self) -> None:
        self._sort(self.nets, self.net_kind.currentText(), "nets")

    def _sort_parts(self) -> None:
        self._sort(self.parts, self.part_kind.currentText(), "parts")
