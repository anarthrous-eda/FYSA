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

    #: An edit came in during a run: run again when it ends.
    _again = False
    #: The nets' names say whether the board has it (All pairs: any pair does).
    named = True
    #: Its verdicts depend on the net classes' impedance targets.
    uses_targets = False

    def found(self) -> int:
        """How many of this interface the open board has."""
        w = self.main
        if w.board is None or w.project is None or w.xnets is None:
            return 0
        return self.count_on(w.board, w.project, w.xnets)

    @staticmethod
    def count_on(board, project, xnets) -> int:
        """How many of this interface the board has, by its net names."""
        raise NotImplementedError

    def _go(self) -> None:
        """Run with the project as it is now."""
        self.run()

    def edited(self) -> None:
        """This page's setup was changed: keep it, and run again, after the
        run under way if there is one."""
        self.setupChanged.emit()
        if self.runner.busy:
            self._again = True
        else:
            self._go()

    def _on_finished(self) -> None:
        super()._on_finished()
        if self._again:
            self._again = False
            self._go()

    def clear(self) -> None:
        super().clear()
        self._again = False

    @staticmethod
    def _pane(table: _Table, title: str) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(table.bar(title))
        lay.addWidget(table.table)
        return w
