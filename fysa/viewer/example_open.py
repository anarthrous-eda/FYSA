# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/example_open.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""Choose and open one of the example designs that ship with FYSA
(:mod:`fysa.examples`)."""
from __future__ import annotations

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


def open_example(window: Any, path: Path) -> None:
    """Open the example at *path* in *window* (the launcher or a board
    window): the user's own copy of it in a packaged FYSA."""
    from fysa.examples import working_copy
    try:
        path = working_copy(path)
    except OSError as e:
        QMessageBox.warning(window, "Examples",
                            plain(f"Couldn't make a copy of the example to open:\n\n{e}"))
        return
    window.open_design(path)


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
    """The examples, each with the tags that say what it is for. *whatif*
    lists the What-if designs first."""

    def __init__(self, parent: QWidget | None = None, *, whatif: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open Example")
        v = QVBoxLayout(self)
        self.list = _RowList()
        self.list.setObjectName("examples")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        v.addWidget(self.list)
        examples = example_designs()
        for group in (True, False) if whatif else (False, True):
            rows = [e for e in examples if e.is_whatif == group]
            if rows:
                self._add_heading("What-if designs" if group else "Boards")
            for e in rows:
                self._add_example(e)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.open_button = box.button(QDialogButtonBox.StandardButton.Open)
        v.addWidget(box)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.currentItemChanged.connect(
            lambda *_a: self.open_button.setEnabled(self.chosen() is not None))
        self.list.setCurrentRow(1)
        self.resize(640, 560)

    def _add_heading(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        label = QLabel(f"<b>{text}</b>")
        label.setContentsMargins(6, 8, 6, 2)
        item.setText("")
        item.setSizeHint(label.sizeHint())
        self.list.addItem(item)
        self.list.setItemWidget(item, label)

    def _add_example(self, e: Example) -> None:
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
        self.list.addItem(item)
        self.list.setItemWidget(item, row)

    def _on_double_click(self, item: QListWidgetItem) -> None:
        if item.data(Qt.ItemDataRole.UserRole):
            self.accept()

    def chosen(self) -> Path | None:
        item = self.list.currentItem()
        path = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return Path(path) if path else None


def choose_example(window: Any, *, whatif: bool = False) -> None:
    """Let the user pick an example, and open it in *window*."""
    if not example_designs():
        QMessageBox.information(
            window, "Examples", "The example designs (the ExampleDesigns folder) are not "
            "in this copy of FYSA.")
        return
    dlg = ExamplesDialog(window, whatif=whatif)
    path = dlg.chosen() if dlg.exec() == QDialog.DialogCode.Accepted else None
    dlg.deleteLater()
    if path is not None:
        open_example(window, path)
