"""Table cells whose colours come from the theme, so that a theme switch, or
results going out of date, can colour them again without filling the table.

A cell remembers why it is coloured (a verdict, or a flagged value) in a data
role; :func:`recolour` reads that back.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.kpi import status_colour
from fysa.viewer.kpi import status_item as _status_item

_WHY_ROLE = Qt.ItemDataRole.UserRole + 40
_FLAG = "flag"


def _paint(it: QTableWidgetItem, dimmed: bool) -> None:
    why = it.data(_WHY_ROLE)
    if not why:
        return
    t = _T()
    if dimmed:
        it.setBackground(QBrush())
        it.setForeground(QBrush(QColor(t["fg_dim"])))
    elif why == _FLAG:
        it.setBackground(QBrush(QColor(t["warn_bg"])))
        it.setForeground(QBrush(QColor(t["warn_fg"])))
    else:
        it.setForeground(QBrush(QColor(status_colour(why))))


def set_flagged(it: QTableWidgetItem, on: bool) -> None:
    """Mark *it* as a value to look at (or take the mark off)."""
    it.setData(_WHY_ROLE, _FLAG if on else None)
    if on:
        _paint(it, False)
    else:
        it.setBackground(QBrush())
        it.setForeground(QBrush())


def status_item(status: str, text: str | None = None) -> QTableWidgetItem:
    """:func:`fysa.viewer.kpi.status_item`, which :func:`recolour` can redo."""
    it = _status_item(status, text)
    it.setData(_WHY_ROLE, status)
    return it


def recolour(table: QTableWidget, *, dimmed: bool = False) -> None:
    """Colour every marked cell of *table* again in the theme's colours, or
    grey (*dimmed*) when its verdicts are from before a setup change."""
    blocked = table.blockSignals(True)
    for r in range(table.rowCount()):
        for c in range(table.columnCount()):
            it = table.item(r, c)
            if it is not None:
                _paint(it, dimmed)
    table.blockSignals(blocked)
    table.viewport().update()
