"""What the pages of the Interfaces tab share."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from fysa.viewer.sim_tabs import _SimTab, _Table


class InterfacePage(_SimTab):
    #: A net of the picked row (to select it on the board).
    netPicked = Signal(str)
    #: This page's section of the project was edited here.
    setupChanged = Signal()

    @staticmethod
    def count_on(board, project, xnets) -> int:
        """How many of this interface the board has, by its net names."""
        raise NotImplementedError

    @staticmethod
    def _pane(table: _Table, title: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(table.bar(title))
        lay.addWidget(table.table)
        return w
