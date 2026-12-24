# Copied from FYPA (github.com/anarthrous-eda/FYPA) fypa/viewer/chevrons.py at commit 3f5fcfc
# (the menu button only), itself from FYTA. AGPL-3.0-or-later; see NOTICE.
"""A menu button whose arrow scales with the display, not the font."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QStyle, QStyleOptionToolButton, QStylePainter, QToolButton

_EXTRA = 16  # Eight logical pixels for the mark and eight for the gap.


def _draw(painter: QPainter, button: QToolButton, x: float) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(button.palette().buttonText().color(), 1.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.translate(x, button.height() / 2)
    painter.drawPolyline(QPolygonF([QPointF(-4, -2), QPointF(0, 2), QPointF(4, -2)]))


class ChevronToolButton(QToolButton):
    """Shows its icon, its text when there is room, and the arrow."""

    def sizeHint(self) -> QSize:
        return super().sizeHint() + QSize(_EXTRA, 0)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        # Have Qt draw the full button with its usual hover/pressed state,
        # then centre its label in the remaining space without a second arrow.
        opt.features &= ~QStyleOptionToolButton.ToolButtonFeature.HasMenu
        bounds = self.style().subControlRect(
            QStyle.ComplexControl.CC_ToolButton, opt, QStyle.SubControl.SC_ToolButton, self)
        label = QStyleOptionToolButton(opt)
        opt.text = ""
        opt.icon = QIcon()
        with QStylePainter(self) as painter:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, opt)
            label.rect.adjust(0, 0, -_EXTRA, 0)
            if label.toolButtonStyle == Qt.ToolButtonStyle.ToolButtonTextBesideIcon:
                # Qt left-aligns icon-and-text labels. Restore the style's inset.
                label.rect.setLeft(max(0, (label.rect.width() - self.iconSize().width()
                                           - self.fontMetrics().horizontalAdvance(self.text()))
                                       // 2 - 6))
            painter.drawControl(QStyle.ControlElement.CE_ToolButtonLabel, label)
            _draw(painter, self, bounds.right() - 12)
