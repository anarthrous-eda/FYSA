# Follows FYTA's SectionTitle (github.com/anarthrous-eda/FYTA fyta/viewer/window.py at commit
# b2ab0a4) with the look of FYPA's sidebar titles (fypa/viewer/sections.py at 3f5fcfc).
# AGPL-3.0-or-later; see NOTICE.
"""The Board sidebar's sections: an icon, a title and an arrow that folds the
section away, remembered from one run to the next."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from fysa.viewer import prefs
from fysa.viewer.fypa_copies.theme import current_theme
from fysa.viewer.fypa_copies.widgets import HelpBadge
from fysa.viewer.viewer_icons import icon


class SectionTitle(QWidget):
    """Click it, or press Space or Enter on it, to fold or open the section."""

    toggled = Signal(bool)          # True: open
    badge: QWidget | None = None    # the section's help

    def __init__(self, title: str, glyph: str, expanded: bool = True) -> None:
        super().__init__()
        self._glyph = glyph
        self._expanded = bool(expanded)
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(23)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 4, 0)
        row.setSpacing(5)
        self.mark, self.label, self.arrow = QLabel(), QLabel(f"<b>{title}</b>"), QLabel()
        self.mark.setFixedSize(18, 18)
        self.arrow.setFixedSize(14, 18)
        for item in (self.mark, self.label, self.arrow):
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(item, 0, Qt.AlignmentFlag.AlignVCenter)
        self.apply_theme()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        if bool(expanded) == self._expanded:
            return
        self._expanded = bool(expanded)
        self.apply_theme()
        self.toggled.emit(self._expanded)

    def apply_theme(self) -> None:
        t = current_theme()
        self.setAccessibleDescription("Open" if self._expanded else "Folded")
        focused = self.hasFocus()
        self.label.setStyleSheet(f"color: {t['accent' if focused else 'fg']};")
        self.arrow.setPixmap(icon("down" if self._expanded else "right",
                                  t["fg_muted"]).pixmap(12, 12))
        self.mark.setPixmap(icon(self._glyph, t["accent"]).pixmap(16, 16))

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_expanded(not self._expanded)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.set_expanded(not self._expanded)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().focusInEvent(event)
        self.apply_theme()

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().focusOutEvent(event)
        self.apply_theme()


def add_section(side: QVBoxLayout, key: str, title: str, glyph: str, help_text: str,
                body: QWidget, stretch: int = 0) -> SectionTitle:
    """Add *body* to the sidebar under a title that folds it away. *key* is
    what the fold is remembered under."""
    heading = SectionTitle(title, glyph, not prefs.load_section_folded(key))
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 6, 0)
    row.addWidget(heading, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addStretch(1)
    badge = HelpBadge(help_text)
    badge.set_baseline_lift(0)
    row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
    heading.badge = badge
    side.addLayout(row)
    side.addWidget(body, stretch)
    body.setVisible(heading.is_expanded())

    def fold(on: bool) -> None:
        body.setVisible(on)
        prefs.save_section_folded(key, not on)

    heading.toggled.connect(fold)
    return heading


def show_section(heading: SectionTitle, body: QWidget, on: bool) -> None:
    """Show or take away a whole section, whether it is folded or not."""
    heading.setVisible(on)
    if heading.badge is not None:
        heading.badge.setVisible(on)
    body.setVisible(on and heading.is_expanded())
