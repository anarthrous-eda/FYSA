"""Mouse interaction between the column filter, resize grips and sort labels."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QTableWidget

from fysa.viewer.fypa_copies.table_filter import TableColumnFilter


@pytest.fixture
def table():
    app = QApplication.instance() or QApplication([])
    table = QTableWidget(1, 2)
    table.setHorizontalHeaderLabels(["Limit", "Source"])
    TableColumnFilter(table)
    table.setSortingEnabled(True)
    table.resize(400, 120)
    table.show()
    app.processEvents()
    yield table
    table.close()


@pytest.mark.parametrize("column, offset", [(0, -1), (1, -1), (0, 1)])
def test_dragging_a_resize_grip_does_not_open_the_filter(table, column, offset):
    header = table.horizontalHeader()
    if offset > 0:
        # The next column can be narrow enough for its funnel to reach the divider.
        header.setMinimumSectionSize(16)
        header.resizeSection(1, 16)
    requests = QSignalSpy(header.filterRequested)
    view = header.viewport()
    width = header.sectionSize(column)
    edge = header.sectionViewportPosition(column) + width
    window = table.windowHandle()
    start = view.mapTo(table, QPoint(edge + offset, view.height() // 2))
    end = start + QPoint(24, 0)
    QTest.mouseMove(window, start)
    assert view.cursor().shape() == Qt.CursorShape.SplitHCursor
    QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(window, end)
    QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=end)
    assert requests.count() == 0
    assert header.sectionSize(column) == width + 24


def test_funnel_filters_and_label_sorts(table):
    header = table.horizontalHeader()
    window = table.windowHandle()
    requests = QSignalSpy(header.filterRequested)
    clicks = QSignalSpy(header.sectionClicked)
    section = header._section_rect(1)
    funnel = header._button_rect(section).center()
    # Send through the window so the popup receives the release as it does on screen.
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=header.viewport().mapTo(table, funnel))
    popup = QApplication.activePopupWidget()
    assert popup is not None and popup.objectName() == "filterPopup"
    assert requests.count() == 1 and requests.at(0)[0] == 1
    assert clicks.count() == 0
    popup.close()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton,
                     pos=header.viewport().mapTo(table, section.center()))
    assert clicks.count() == 1 and header.sortIndicatorSection() == 1
    assert requests.count() == 1
