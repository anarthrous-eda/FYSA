"""The list of plane probes. Rows are always named P1, P2 and so on from the top."""

from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROWS_SHOWN = 6


class _Millimetres(QStyledItemDelegate):
    """Edits a coordinate within the plane. Three decimals are shown, all are kept."""

    def __init__(self, probes):
        super().__init__(probes)
        self.probes = probes

    def displayText(self, value, locale):  # noqa: N802
        return f"{value:.3f}"

    def createEditor(self, parent, option, index):  # noqa: N802
        box = QDoubleSpinBox(parent)
        box.setDecimals(3)
        box.setSingleStep(0.1)
        box.setFrame(False)
        box.setRange(0.0, self.probes.plane_size()[index.column()])
        return box

    def setEditorData(self, editor, index):  # noqa: N802
        editor.setValue(index.data(Qt.ItemDataRole.EditRole))

    def setModelData(self, editor, model, index):  # noqa: N802
        editor.interpretText()
        if abs(editor.value() - index.data(Qt.ItemDataRole.EditRole)) > 5.001e-4:
            model.setData(index, editor.value(), Qt.ItemDataRole.EditRole)


class ProbeList(QWidget):
    edited = Signal()
    #: Rows selected in the list, for the field view to highlight.
    selected = Signal(list)

    def __init__(self, plane_size):
        super().__init__()
        self.plane_size = plane_size
        self._points: list[tuple[float, float]] = []
        self._start: list[tuple[float, float]] = []
        self.table = table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["X (mm)", "Y (mm)"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setItemDelegate(_Millimetres(self))
        table.setTabKeyNavigation(False)
        table.setToolTip("Double-click a position to edit it. Press Delete to remove a probe.")
        table.setFixedHeight(
            table.horizontalHeader().sizeHint().height()
            + ROWS_SHOWN * table.verticalHeader().defaultSectionSize()
            + 2 * table.frameWidth()
        )
        self.add_button = QPushButton("Add")
        self.add_button.setToolTip("Add a probe beside the signal via, then drag it into place.")
        self.remove_button = QPushButton("Remove")
        self.remove_button.setToolTip("Remove the selected probes (Delete)")
        self.reset_button = QPushButton("Reset")
        self.reset_button.setToolTip("Go back to the single probe FYSA placed.")
        buttons = QHBoxLayout()
        for button in (self.add_button, self.remove_button, self.reset_button):
            buttons.addWidget(button)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(table)
        box.addLayout(buttons)
        self.add_button.clicked.connect(self._add_beside)
        self.remove_button.clicked.connect(self.remove_selected)
        self.reset_button.clicked.connect(lambda: self._set(self._start, []))
        delete = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), table)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self.remove_selected)
        table.itemChanged.connect(self._typed)
        table.itemSelectionChanged.connect(self._selection)
        self._selection()

    def points(self):
        return tuple(self._points)

    def set_points(self, points):
        """Show the starting probes of a new via. Reset comes back to them."""
        self._start = list(points)
        self._set(self._start, [])

    def rows(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def select(self, rows):
        model = self.table.selectionModel()
        with QSignalBlocker(self.table):
            model.clearSelection()
            for row in rows:
                index = self.table.model().index(row, 0)
                model.select(
                    index,
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )
                self.table.scrollTo(index)
        self.table.viewport().update()
        self._selection()

    def add(self, x, y):
        self._set([*self._points, (x, y)], [len(self._points)])

    def move_probe(self, row, x, y):
        points = list(self._points)
        points[row] = (x, y)
        self._set(points, [row])

    def remove(self, rows):
        if rows:
            self._set([p for i, p in enumerate(self._points) if i not in rows], [])

    def remove_selected(self):
        self.remove(self.rows())

    def _add_beside(self):
        width, height = self.plane_size()
        x, y = self._start[0] if self._start else (width / 2, height / 2)
        step = 0.06 * width
        for i in range(64):
            spot = ((x + i * step) % width, y)
            if all(abs(spot[0] - u) + abs(spot[1] - v) > step / 2 for u, v in self._points):
                break
        self.add(*spot)

    def _set(self, points, rows):
        self._points = list(points)
        table = self.table
        with QSignalBlocker(table):
            table.setRowCount(len(self._points))
            for row, point in enumerate(self._points):
                for column, value in enumerate(point):
                    item = QTableWidgetItem()
                    item.setData(Qt.ItemDataRole.EditRole, float(value))
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                    table.setItem(row, column, item)
            table.setVerticalHeaderLabels([f"P{i + 1}" for i in range(len(self._points))])
        self.select(rows)
        self.edited.emit()

    def _typed(self, item):
        point = list(self._points[item.row()])
        point[item.column()] = item.data(Qt.ItemDataRole.EditRole)
        self._points[item.row()] = (point[0], point[1])
        self.edited.emit()

    def _selection(self):
        rows = self.rows()
        self.remove_button.setEnabled(bool(rows))
        self.selected.emit(rows)
