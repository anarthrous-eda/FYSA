"""Grouped SI Lab probe browser. The leaves retain the simulator's pin names."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QModelIndex, QPointF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTreeView

from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.plain_text import plain

#: A row's probe, whatever its text.
_LABEL = Qt.ItemDataRole.UserRole + 1


def _pin_icon(pinned: bool) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor(_T()["accent" if pinned else "fg_dim"])
    painter.setPen(QPen(ink, 1.35))
    if pinned:
        painter.setBrush(ink)
    painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in
                                   ((4, 2), (12, 2), (11, 3), (11, 7),
                                    (13, 10), (3, 10), (5, 7), (5, 3))]))
    painter.drawLine(8, 10, 8, 15)
    painter.end()
    return QIcon(pixmap)


class SignalTree(QTreeView):
    """Components with checkable pins and a separate latch for keeping a signal."""

    probe_hovered = Signal(str)
    style_requested = Signal(str)
    pin_toggled = Signal(str)
    visibility_changed = Signal(str)

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setMouseTracking(True)
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setUniformRowHeights(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._model = QStandardItemModel(0, 2, self)
        self.setModel(self._model)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(1, 26)
        self._items: list[QStandardItem] = []
        self.leaves: dict[str, QStandardItem] = {}
        self._pins: dict[str, QStandardItem] = {}
        self._groups: dict[str, QStandardItem] = {}
        self._expanded: set[str] = set()
        self._pin_checks: set[str] = set()
        self._nets: dict[str, str] = {}
        self._search = ""
        self._hover = ""
        self.clicked.connect(self._on_click)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._request_style)
        self.entered.connect(self._on_enter)
        self.viewportEntered.connect(lambda: self._emit_hover(""))
        self._model.dataChanged.connect(self._on_change)

    def count(self) -> int:
        return len(self._items)

    def item(self, i: int) -> QStandardItem:
        return self._items[i]

    def checked(self) -> list[str]:
        return [lab for lab, it in self.leaves.items() if it.checkState() == Qt.CheckState.Checked]

    def set_pins(self, pinned: set[str]) -> None:
        """Make pins visible without overwriting the user's checkbox selection."""
        with QSignalBlocker(self):
            for lab in self._pin_checks.difference(pinned):
                self.leaves[lab].setCheckState(Qt.CheckState.Unchecked)
            self._pin_checks.intersection_update(pinned)
            for lab in pinned.intersection(self.leaves):
                if self.leaves[lab].checkState() != Qt.CheckState.Checked:
                    self.leaves[lab].setCheckState(Qt.CheckState.Checked)
                    self._pin_checks.add(lab)

    def manual_checks(self) -> dict[str, Qt.CheckState]:
        return {k: Qt.CheckState.Unchecked if k in self._pin_checks else it.checkState()
                for k, it in self.leaves.items()}

    def clear(self) -> None:
        self._emit_hover("")
        self._items.clear()
        self.leaves.clear()
        self._pins.clear()
        self._groups.clear()
        self._expanded.clear()
        self._pin_checks.clear()
        self._model.removeRows(0, self._model.rowCount())

    def populate(self, labels: list[str], checked: set[str], pinned: set[str],
                 net_of: Callable[[str], str] | None = None) -> None:
        """*net_of*: the board net of a component or pin, shown beside it and searched."""
        self.clear()
        self._nets = {k: net_of(k) if net_of else ""
                      for k in (*labels, *(x.partition(".")[0] for x in labels))}
        # Show included groups first, preserving trace order within the groups.
        self._expanded = {lab.partition(".")[0] for lab in checked | pinned}
        blocks = dict.fromkeys(label.partition(".")[0] for label in labels)
        font = self.font()
        font.setBold(True)
        for block in sorted(blocks, key=lambda b: b not in self._expanded):
            net = self._nets[block]
            group = QStandardItem(f"{block} · {net}" if net else block)
            group.setToolTip(plain(f"{block}\nOriginal board · {net}" if net else block))
            group.setFont(font)
            group.setSizeHint(QSize(30, max(22, self.fontMetrics().height() + 4)))
            self._groups[block] = group
            self._model.appendRow(group)
        pins = _pin_icon(False)
        for label in labels:
            block = label.partition(".")[0]
            net = self._nets[label]
            # A pin repeats the net only where its component is on several.
            own = net if net != self._nets[block] else ""
            item = QStandardItem(f"{label} · {own}" if own else label)
            item.setData(label, _LABEL)
            item.setToolTip(plain((f"Original board · {net}\n" if net else "") + f"{label} · Check to plot. P pins it across selections. "
                                   "Right-click a plotted signal to change its style."))
            item.setCheckable(True)
            item.setCheckState(Qt.CheckState.Checked if label in checked else Qt.CheckState.Unchecked)
            pin = QStandardItem(pins, "")
            self._groups[block].appendRow([item, pin])
            self.leaves[label] = item
            self._items.append(item)
            self._pins[label] = pin
        self.set_pins(pinned)
        self._apply_filter()

    def set_search(self, text: str) -> None:
        if not self._search:
            self._expanded = {k for k, group in self._groups.items() if self.isExpanded(group.index())}
        self._search = text.casefold().strip()
        self._apply_filter()

    def _apply_filter(self) -> None:
        matches = set()
        for label, item in self.leaves.items():
            shown = self._search in f"{label} {self._nets[label]}".casefold()
            self.setRowHidden(item.row(), item.index().parent(), not shown)
            if shown:
                matches.add(label.partition(".")[0])
        for name, group in self._groups.items():
            self.setRowHidden(group.row(), QModelIndex(), name not in matches)
            self.setExpanded(group.index(), bool(self._search) or name in self._expanded)

    def decorate(self, icons: dict[str, QIcon], pinned: set[str]) -> None:
        """Match the actual waveform palette, even after zooming, soloing or retheming."""
        pins = (_pin_icon(False), _pin_icon(True))
        for label, item in self.leaves.items():
            item.setIcon(icons.get(label, QIcon()))
            pin = self._pins[label]
            on = label in pinned
            pin.setIcon(pins[int(on)])
            action = "Unpin" if on else "Pin across selections"
            pin.setToolTip(plain(f"{action} · {label} (P)"))
            pin.setAccessibleText(plain(f"{action} {label}"))

    def highlight(self, label: str) -> None:
        item = self.leaves.get(label)
        if item is None:
            self.clearSelection()
        else:
            self.setCurrentIndex(item.index())

    def _on_change(self, first: QModelIndex, _last: QModelIndex, roles: list[int]) -> None:
        if first.parent().isValid() and Qt.ItemDataRole.CheckStateRole in roles:
            self.visibility_changed.emit(first.siblingAtColumn(0).data(_LABEL))

    @staticmethod
    def _label(index: QModelIndex) -> str:
        return index.siblingAtColumn(0).data(_LABEL) if index.parent().isValid() else ""

    def _request_style(self, pos) -> None:
        if label := self._label(self.indexAt(pos)):
            self.style_requested.emit(label)

    def _on_click(self, index: QModelIndex) -> None:
        if index.column() == 1 and (label := self._label(index)):
            self.pin_toggled.emit(label)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if (event.key() == Qt.Key.Key_P and not event.modifiers()
                and (label := self._label(self.currentIndex()))):
            self.pin_toggled.emit(label)
            return
        super().keyPressEvent(event)

    def _emit_hover(self, label: str) -> None:
        if label != self._hover:
            self._hover = label
            self.probe_hovered.emit(label)

    def _on_enter(self, index: QModelIndex) -> None:
        self._emit_hover(self._label(index))

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._emit_hover("")
        super().leaveEvent(event)
