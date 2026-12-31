"""A drop-down as wide as its longest entry, for a row of labelled controls."""
from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QComboBox, QSizePolicy

#: The gap between one label-and-control group and the next in a row, in pixels.
GROUP_GAP = 20
#: Room beside the longest entry, in pixels.
_MARGIN = 12


class SnugCombo(QComboBox):
    """Takes its longest entry's width and no more. In a narrow window it gives
    way down to about *min_chars* characters, so long entries never hold the
    window wide."""

    def __init__(self, min_chars: int = 8, parent=None) -> None:
        super().__init__(parent)
        self._min_chars = min_chars
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return super().sizeHint() + QSize(_MARGIN, 0)

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        # The two extra characters are the arrow's.
        least = self.fontMetrics().horizontalAdvance("0") * (self._min_chars + 2)
        return QSize(min(hint.width(), least), hint.height())
