"""One side of Simulation > Signals: the aggressors, or the victims.

A dropdown picks what the list shows: the design's net classes or its
differential pairs. Single signals are tagged in the table beside it. Classes
and name patterns are kept as the project's signal rules
(:mod:`fysa.signals`). A pair is kept as a tag (:mod:`fysa.tags`), the same
one the table's and the Board tab's Aggressor and Victim buttons set, so they
always agree. A class that is ticked and a pattern say how many signals they
put on this side.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from fysa.project_file import TAG_AGGRESSOR
from fysa.signals import SignalRules, rule_xnets
from fysa.viewer.plain_text import plain

CLASSES, PAIRS = "class", "pair"
_MODES = ((CLASSES, "Net classes"), (PAIRS, "Differential pairs"))
_EMPTY = {CLASSES: "(the design has no net classes)",
          PAIRS: "(the design has no differential pairs)"}
_KEY = Qt.ItemDataRole.UserRole
_SEARCH = Qt.ItemDataRole.UserRole + 1


def _patterns(text: str) -> tuple[str, ...]:
    return tuple(p.strip() for p in text.split(",") if p.strip())


class SignalPicker(QGroupBox):
    """*window* holds the board, project, extended nets and tags; *changed*
    is called when a class or a pattern was edited."""

    def __init__(self, window, tag: str, title: str, changed: Callable[[], None]) -> None:
        super().__init__(title)
        self.main = window
        self.tag = tag
        self._changed = changed
        self._filling = False
        self._classes: tuple[str, ...] = ()
        #: Pair name -> the extended nets of its two legs.
        self._pairs: dict[str, tuple[str, ...]] = {}
        lay = QVBoxLayout(self)
        self.mode = QComboBox()
        for key, label in _MODES:
            self.mode.addItem(label, key)
        self.mode.setToolTip("What the list below shows. Changing it keeps what is chosen.")
        self.mode.currentIndexChanged.connect(self._fill_list)
        lay.addWidget(self.mode)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.filter)
        self.list = QListWidget()
        self.list.itemChanged.connect(self._on_item)
        lay.addWidget(self.list, 1)
        lay.addWidget(QLabel("Name patterns"))
        self.patterns = QLineEdit()
        self.patterns.setPlaceholderText("e.g. SCLK*, re:CS\\d+")
        self.patterns.setToolTip(plain(
            "Wildcards with ranges, e.g. SIG_[0-3]?_*, or regular expressions written re:...; "
            "separate several with commas"))
        self.patterns.editingFinished.connect(changed)
        lay.addWidget(self.patterns)
        self.pattern_use = QLabel("")
        self.pattern_use.setWordWrap(True)
        self.pattern_use.setToolTip("How many signals each pattern puts on this side")
        self.pattern_use.hide()
        lay.addWidget(self.pattern_use)

    # --- the rules this side holds ----------------------------------------------------

    def set_board(self, rules: SignalRules, has_classes: bool) -> None:
        """A design was opened: take its rules, and start on a list that has
        something in it."""
        self.load_rules(rules)
        self.filter.clear()
        self.mode.setCurrentIndex(self.mode.findData(CLASSES if has_classes else PAIRS))

    def load_rules(self, rules: SignalRules) -> None:
        own = self.tag == TAG_AGGRESSOR
        self._classes = rules.aggressor_classes if own else rules.victim_classes
        self.patterns.setText(", ".join(rules.aggressor_patterns if own
                                        else rules.victim_patterns))

    def rule(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """This side's ``(classes, patterns)``."""
        return self._classes, _patterns(self.patterns.text())

    # --- showing ----------------------------------------------------------------------

    def refresh(self) -> None:
        """Show the project's choices as they are now."""
        w = self.main
        if w.board is None or w.xnets is None or w.tags is None:
            return
        from fysa.importers.netclasses import design_classes
        of = {n: x.name for x in w.xnets.xnets for n in x.nets}
        self._pairs = {p.name: tuple(dict.fromkeys((of[p.positive], of[p.negative])))
                       for p in design_classes(w.board).diff_pairs
                       if p.positive in of and p.negative in of}
        self._fill_list()
        self.pattern_use.setText(plain("\n".join(
            f"{p}: {self._in_use(SignalRules(aggressor_patterns=(p,)))}"
            for p in self.rule()[1])))
        self.pattern_use.setVisible(bool(self.pattern_use.text()))

    def _own_tag(self, xnet: str) -> str | None:
        """The tag set on the signal itself, not by a class or pattern."""
        tags = self.main.tags
        return None if xnet in tags.from_rules else tags.of(xnet)

    def _rows(self) -> list[tuple[str, str, str, Qt.CheckState]]:
        """``(key, text, searched text, ticked)`` of the kind on show."""
        from fysa.importers.netclasses import design_classes
        w = self.main
        on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
        mode = self.mode.currentData()
        if mode == CLASSES:
            names = dict.fromkeys([*sorted(design_classes(w.board).net_classes),
                                   *self._classes])
            return [(n, f"{n}  –  {self._in_use(SignalRules(aggressor_classes=(n,)))}", n, on)
                    if n in self._classes else (n, n, n, off) for n in names]
        rows = []
        for name, legs in sorted(self._pairs.items()):
            n = sum(self._own_tag(x) == self.tag for x in legs)
            rows.append((name, name + self._note(legs), " ".join((name, *legs)),
                         on if n == len(legs) else
                         Qt.CheckState.PartiallyChecked if n else off))
        return rows

    def _note(self, xnets: tuple[str, ...]) -> str:
        """What else already decides these signals, for an unticked row."""
        tags = self.main.tags
        for x in xnets:
            tag = tags.of(x)
            by_rule = x in tags.from_rules
            if tag is None or (tag == self.tag and not by_rule):
                continue
            other = "" if tag == self.tag else tag
            how = "by class or pattern" if by_rule else ""
            return "  –  " + " ".join(s for s in (other, how) if s)
        return ""

    def _fill_list(self, *_a) -> None:
        w = self.main
        if w.board is None or w.xnets is None or w.tags is None:
            return
        rows = self._rows()
        lst = self.list
        self._filling = True
        try:
            # Rows are changed in place where they can be: this also runs from
            # a tick in this list, whose item must outlive it, and it keeps the
            # scroll position.
            if [lst.item(i).data(_KEY) for i in range(lst.count())] != \
                    [(self.mode.currentData(), key) for key, *_ in rows] or not rows:
                lst.clear()
                for key, *_ in rows:
                    it = QListWidgetItem()
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setData(_KEY, (self.mode.currentData(), key))
                    lst.addItem(it)
                if not rows:
                    it = QListWidgetItem(_EMPTY[self.mode.currentData()])
                    it.setFlags(Qt.ItemFlag.NoItemFlags)
                    lst.addItem(it)
            for i, (_key, text, search, state) in enumerate(rows):
                it = lst.item(i)
                it.setText(text)
                it.setData(_SEARCH, search.lower())
                it.setCheckState(state)
        finally:
            self._filling = False
        self._apply_filter()

    def _apply_filter(self, *_a) -> None:
        text = self.filter.text().strip().lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            search = it.data(_SEARCH)
            it.setHidden(bool(text) and search is not None and text not in search)

    def _in_use(self, rules: SignalRules) -> str:
        """How many of a rule's signals end up on this side: a signal's own
        tag comes before a rule."""
        w = self.main
        a, v = rule_xnets(w.board, w.xnets, rules)
        got = a or v
        used = sum(w.tags.of(x) == self.tag for x in got)
        count = str(used) if used == len(got) else f"{used} of {len(got)}"
        return f"{count} signal{'' if len(got) == 1 else 's'}"

    # --- choosing ---------------------------------------------------------------------

    def _on_item(self, it: QListWidgetItem) -> None:
        if self._filling or it.data(_KEY) is None:
            return
        kind, key = it.data(_KEY)
        self.choose(kind, key, it.checkState() == Qt.CheckState.Checked)

    def choose(self, kind: str, key: str, on: bool) -> None:
        """Put a class or a pair on this side, or take it off."""
        if kind == CLASSES:
            rest = tuple(c for c in self._classes if c != key)
            self._classes = (*rest, key) if on else rest
            self._changed()
            return
        self.main.retag(list(self._pairs[key]), self.tag if on else None)
