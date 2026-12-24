# RunButton is copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/run_button.py at
# commit b2ab0a4, with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""The window's Run button, pinned at the right-hand end of the tab row, and
the run it starts: every analysis whose results are missing or out of date, one
after another.

The button goes grey while the results on screen are up to date: nothing has
changed since the last run, so another would give the same answer. A plain click
then does nothing; a Ctrl+click runs everything again anyway, in case a change
went unnoticed.

Grey is drawn as Qt draws a disabled button (text and icon), but the button
stays enabled so the Ctrl+click reaches it.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QPushButton, QStyle, QStyleOptionButton, QStylePainter, QWidget

from fysa.viewer.prelayout.window import run_icon


class RunButton(QPushButton):
    """Run; grey (but Ctrl+clickable) while the results are up to date."""

    #: A click that asks for a run. True: a Ctrl+click on up-to-date results.
    runRequested = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(run_icon(), "Run", parent)
        # Half as wide again as the text and icon need, so it stands out in
        # the tab row; the label stays centred.
        self.setFixedWidth(round(self.sizeHint().width() * 1.5))
        self.setEnabled(False)
        self._up_to_date = False
        self.clicked.connect(lambda _checked=False: self.runRequested.emit(self._up_to_date))

    @property
    def up_to_date(self) -> bool:
        return self._up_to_date

    def set_up_to_date(self, on: bool) -> None:
        """Grey the button (*on*) while the results shown are up to date."""
        on = bool(on)
        if on != self._up_to_date:
            self._up_to_date = on
            self.update()

    def paintEvent(self, e) -> None:  # noqa: N802 - Qt override
        if not self._up_to_date or self.isDown():
            super().paintEvent(e)       # as it is; a Ctrl+click shows its press
            return
        p = QStylePainter(self)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.state &= ~(QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_MouseOver)
        p.drawControl(QStyle.ControlElement.CE_PushButton, opt)

    def mousePressEvent(self, e) -> None:  # noqa: N802 - Qt override
        # Grey: only a Ctrl+click goes through (no press, no click otherwise).
        if (self._up_to_date and e.button() == Qt.MouseButton.LeftButton
                and not e.modifiers() & Qt.KeyboardModifier.ControlModifier):
            e.accept()
            return
        super().mousePressEvent(e)


@dataclass(frozen=True)
class Step:
    """One analysis: how to start it, and whether it is running."""
    name: str
    start: Callable[[], None]
    busy: Callable[[], bool]


class RunQueue(QObject):
    """Runs steps one after another, each as its own tab's button would."""

    #: The step now running and how many there are: (name, number, total).
    stepStarted = Signal(str, int, int)
    finished = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._steps: list[Step] = []
        self._at = -1
        # Asked rather than told: a step that fails, or has nothing to start,
        # ends like any other.
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._poll)

    @property
    def running(self) -> bool:
        return self._at >= 0

    def start(self, steps: list[Step]) -> None:
        if self.running or not steps:
            return
        self._steps = list(steps)
        self._at = 0
        self._begin()
        self._timer.start()

    def cancel(self) -> None:
        """Start nothing more; the step under way ends by itself."""
        self._timer.stop()
        self._steps, self._at = [], -1

    def _begin(self) -> None:
        step = self._steps[self._at]
        self.stepStarted.emit(step.name, self._at + 1, len(self._steps))
        # One already started from its own tab is waited for, not started twice.
        if not step.busy():
            step.start()

    def _poll(self) -> None:
        if self._steps[self._at].busy():
            return
        self._at += 1
        if self._at < len(self._steps):
            self._begin()
            return
        self.cancel()
        self.finished.emit()
