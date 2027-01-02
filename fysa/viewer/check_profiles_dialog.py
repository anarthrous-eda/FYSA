"""The Board check's Export and Import windows for limit profiles
(:mod:`fysa.boardcheck.profiles`)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.boardcheck.profiles import ProfileFile, Profiles, find, in_order
from fysa.boardcheck.rules import RULES
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.kpi import status_colour
from fysa.viewer.plain_text import plain

_OK = QDialogButtonBox.StandardButton.Ok
_TIP_LINES = 15


def count(n: int, what: str = "profile") -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


def limits_text(limits: dict[str, float]) -> str:
    """A profile's limits, one a line."""
    lines = [f"{r.id} {r.title}, {k.label}: {limits[f'{r.id}.{k.key}']:.4g} {k.unit}"
             for r in RULES for k in r.limits if f"{r.id}.{k.key}" in limits]
    if len(lines) > _TIP_LINES:
        lines = [*lines[:_TIP_LINES], f"and {len(lines) - _TIP_LINES} more"]
    return "\n".join(lines) or "Every limit is FYSA's own."


class _ProfileTable(QTableWidget):
    """Profiles by name, with how many limits each changes and a remark."""

    def __init__(self, profiles: Profiles, last: str, ticked: set[str] | None) -> None:
        self.names = in_order(profiles)
        super().__init__(len(self.names), 3)
        self.setHorizontalHeaderLabels(["Profile", "Limits changed", last])
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        # The dark theme draws an unticked box in almost the table's own colour.
        self.setStyleSheet("QTableWidget::indicator:unchecked { width: 12px; height: 12px;"
                           f" border: 1px solid {_T()['fg_muted']}; }}")
        for row, name in enumerate(self.names):
            limits = profiles[name]
            for col, text in enumerate((name, str(len(limits)), "")):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                it.setToolTip(plain(limits_text(limits)))
                if col == 0 and ticked is not None:
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if name in ticked
                                     else Qt.CheckState.Unchecked)
                self.setItem(row, col, it)
        head = self.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def ticked(self) -> list[str]:
        return [n for row, n in enumerate(self.names)
                if (it := self.item(row, 0)) is not None
                and it.checkState() == Qt.CheckState.Checked]

    def remark(self, name: str, text: str, colour: str | None = None) -> None:
        it = self.item(self.names.index(name), 2)
        if it is not None:
            it.setText(text)
            it.setForeground(QColor(colour or _T()["fg"]))


def _label(text: str, muted: bool = False) -> QLabel:
    lab = QLabel(plain(text))
    lab.setWordWrap(True)
    if muted:
        lab.setStyleSheet(f"QLabel {{ color: {_T()['fg_muted']}; }}")
    return lab


class _Dialog(QDialog):
    def _add_buttons(self, lay: QVBoxLayout) -> None:
        self.buttons = QDialogButtonBox(_OK | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)


class ExportProfilesDialog(_Dialog):
    """Which profiles go in the file."""

    def __init__(self, profiles: Profiles, note: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Board Check Profiles")
        self.resize(460, 340)
        lay = QVBoxLayout(self)
        lay.addWidget(_label("Tick the profiles to export. Only their limits go in the file."))
        self.table = _ProfileTable(profiles, "", set(profiles))
        self.table.setColumnHidden(2, True)
        self.table.itemChanged.connect(self._refresh)
        lay.addWidget(self.table, 1)
        if note:
            lay.addWidget(_label(note, muted=True))
        self._add_buttons(lay)
        self._refresh()

    def chosen(self) -> list[str]:
        return self.table.ticked()

    def _refresh(self, *_a) -> None:
        n = len(self.chosen())
        ok = self.buttons.button(_OK)
        ok.setText(f"Export {count(n)}…")
        ok.setEnabled(n > 0)


class ImportProfilesDialog(_Dialog):
    """The file's profiles to tick, beside the user's own. One that would
    replace one of the user's starts unticked, and both sides say so once it
    is ticked. Nothing is saved here."""

    def __init__(self, parsed: ProfileFile, mine: Profiles, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.parsed = parsed
        self.mine = mine
        self.setWindowTitle("Import Board Check Profiles")
        self.resize(900, 420)
        lay = QVBoxLayout(self)
        src = parsed.path.name
        if parsed.app or parsed.exported:
            src += " (" + ", ".join(x for x in (parsed.app, parsed.exported) if x) + ")"
        lay.addWidget(_label(f"From {src}. Tick the profiles to add to yours."))
        new = {n for n in parsed.profiles if find(mine, n) is None}
        self.incoming = _ProfileTable(parsed.profiles, "On import", new)
        self.current = _ProfileTable(mine, "After import", None)
        sides = QHBoxLayout()
        for title, table in (("In the file", self.incoming), ("Your profiles", self.current)):
            side = QVBoxLayout()
            side.addWidget(QLabel(f"<b>{title}</b>"))
            side.addWidget(table, 1)
            sides.addLayout(side, 1)
        lay.addLayout(sides, 1)
        if parsed.notes:
            lay.addWidget(_label("\n".join(parsed.notes), muted=True))
        self.warning = _label("")
        self.warning.setStyleSheet(
            f"QLabel {{ color: {status_colour('WARN')}; font-weight: bold; }}")
        lay.addWidget(self.warning)
        self._add_buttons(lay)
        self.incoming.itemChanged.connect(self._refresh)
        self._refresh()

    def chosen(self) -> list[str]:
        return self.incoming.ticked()

    def overwritten(self) -> list[str]:
        """The user's profiles that the ticked ones replace."""
        return [old for n in self.chosen() if (old := find(self.mine, n)) is not None]

    def _refresh(self, *_a) -> None:
        chosen = self.chosen()
        lost = self.overwritten()
        warn = status_colour("WARN")
        self.incoming.blockSignals(True)
        for n in self.incoming.names:
            old = find(self.mine, n)
            if old is None:
                self.incoming.remark(n, "New")
            elif n in chosen:
                self.incoming.remark(n, "Overwrites yours", warn)
            elif self.mine[old] == self.parsed.profiles[n]:
                self.incoming.remark(n, "Same as yours")
            else:
                self.incoming.remark(n, "You have this name")
        self.incoming.blockSignals(False)
        for n in self.current.names:
            if n in lost:
                self.current.remark(n, "Overwritten", warn)
            else:
                self.current.remark(n, "Kept")
        self.warning.setText(plain(
            f"Importing overwrites {count(len(lost))} of yours: {', '.join(lost)}. "
            "This can't be undone." if lost else ""))
        ok = self.buttons.button(_OK)
        ok.setText(f"Import {count(len(chosen))}"
                   + (f", overwriting {len(lost)}" if lost else ""))
        ok.setEnabled(bool(chosen))
