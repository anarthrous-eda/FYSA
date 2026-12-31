# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/example_open.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""Choose and open one of the example designs that ship with FYSA
(:mod:`fysa.examples`)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.examples import TAGS, Example, example_designs
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.plain_text import plain

#: Chip colour of each tag. The text is always dark, as on the Recent list's chips.
_TAG_COLOURS = {
    "demo": "#bcd8f0",
    "tutorial": "#c9e8c3",
    "guide": "#cfe6e2",
    "validation": "#f6e2a6",
    "verification": "#e3d3ee",
}
_CHIP_FG = "#2a2a2a"


def open_example(window: Any, path: Path, opener: Callable[[Path], Any] | None = None) -> None:
    """Open the example at *path* in *window* (the launcher or a board
    window): the user's own copy of it in a packaged FYSA. *opener* is called in
    place of *window*'s ``open_design``."""
    from fysa.examples import working_copy
    try:
        path = working_copy(path)
    except OSError as e:
        QMessageBox.warning(window, "Examples",
                            plain(f"Couldn't make a copy of the example to open:\n\n{e}"))
        return
    (opener or window.open_design)(path)


def _chip(tag: str) -> QLabel:
    name, meaning = TAGS[tag]
    chip = QLabel(name)
    chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
    chip.setToolTip(plain(meaning))
    chip.setStyleSheet(f"background-color:{_TAG_COLOURS[tag]}; color:{_CHIP_FG};"
                       "border-radius:4px; padding:1px 7px;")
    return chip


class _RowList(QListWidget):
    """A list whose row widgets are always as wide as the list shows.

    Qt keeps the rows at the widest they have been laid out, so when the list
    gets narrower (the dialog's first showing, its scroll bar appearing, or
    the user) their right-hand ends would be cut off."""

    def updateEditorGeometries(self) -> None:  # noqa: N802 - Qt override
        super().updateEditorGeometries()
        width = self.viewport().width()
        for i in range(self.count()):
            row = self.itemWidget(self.item(i))
            if row is not None:
                row.resize(width, row.height())


class ExamplesDialog(QDialog):
    """The examples, each with the tags that say what it is for: boards on one
    tab, SI Lab designs on the other. *whatif* opens on the SI Lab designs."""

    def __init__(self, parent: QWidget | None = None, *, whatif: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open Example")
        v = QVBoxLayout(self)
        self.tabs = QTabWidget()
        v.addWidget(self.tabs)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.open_button = box.button(QDialogButtonBox.StandardButton.Open)
        v.addWidget(box)
        examples = example_designs()
        for group, name in ((False, "Boards"), (True, "SI Lab designs")):
            rows = [e for e in examples if e.is_whatif == group]
            if rows:
                page = self._add_tab(name, rows)
                if group == whatif:
                    self.tabs.setCurrentWidget(page)
        self.tabs.currentChanged.connect(self._update_open_button)
        self._update_open_button()
        # The arrow keys choose an example straight away, not a tab.
        if self.tabs.count():
            self.tabs.currentWidget().setFocus()
        self.resize(640, 560)

    def _add_tab(self, name: str, examples: list[Example]) -> _RowList:
        """A tab listing *examples*, the first of them chosen."""
        page = _RowList()
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setAccessibleName(name)
        for e in examples:
            self._add_example(page, e)
        page.setCurrentRow(0)
        page.itemDoubleClicked.connect(self.accept)
        page.currentItemChanged.connect(self._update_open_button)
        self.tabs.addTab(page, f"{name} ({len(examples)})")
        return page

    def _update_open_button(self, *_args: object) -> None:
        self.open_button.setEnabled(self.chosen() is not None)

    def _add_example(self, page: _RowList, e: Example) -> None:
        row = QWidget()
        v = QVBoxLayout(row)
        v.setContentsMargins(10, 6, 10, 6)
        v.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(QLabel(plain(e.label)))
        head.addStretch(1)
        for tag in e.tags:
            head.addWidget(_chip(tag))
        v.addLayout(head)
        desc = QLabel(plain(e.desc))
        desc.setStyleSheet(f"color: {_T()['fg_dim']};")
        v.addWidget(desc)
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, str(e.path))
        # The row draws its own text; this is what a screen reader says.
        names = ", ".join(TAGS[tag][0] for tag in e.tags)
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{e.label} ({names}): {e.desc}")
        item.setSizeHint(row.sizeHint())
        page.addItem(item)
        page.setItemWidget(item, row)

    def chosen(self) -> Path | None:
        """The example chosen on the tab that shows."""
        page = self.tabs.currentWidget()
        item = page.currentItem() if isinstance(page, QListWidget) else None
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None


def choose_example(window: Any, *, whatif: bool = False,
                   opener: Callable[[Path], Any] | None = None) -> None:
    """Let the user pick an example, and open it in *window* (or with *opener*)."""
    if not example_designs():
        QMessageBox.information(
            window, "Examples", "The example designs (the ExampleDesigns folder) are not "
            "in this copy of FYSA.")
        return
    dlg = ExamplesDialog(window, whatif=whatif)
    path = dlg.chosen() if dlg.exec() == QDialog.DialogCode.Accepted else None
    dlg.deleteLater()
    if path is not None:
        open_example(window, path, opener)
