"""Help icons in the column headings of a table, with a link to the website.

:class:`BadgeHeader` is a table's horizontal header that keeps a
:class:`LinkBadge` beside the text of the columns it is told to. The badge is
the round "i" of the section titles, except that its help stays open while the
cursor is on it, so that the link in it can be clicked.
"""
from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidget, QWidget

from fysa.viewer.about import WEBSITE_URL, open_web_page
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.widgets import HelpBadge

#: The website's page on how Dk and Df change with frequency.
DK_DF_URL = f"{WEBSITE_URL}docs/guide/dk-and-df/"
DK_DF_LINK = "More about Dk, Df and frequency"

# The board and What-if lines take fysa.sim.loss.djordjevic_sarkar's default
# f_ref; tests/test_header_badge.py checks these figures against it.
DK_HELP = ("<b>Dk at 1 GHz.</b> FYSA works out the other frequencies from Dk and Df. "
           "Dk falls slowly as the frequency rises: by about 3 % from 1 to 10 GHz "
           "with a Df of 0.02, and by less with a lower Df.")
DF_HELP = ("<b>Df at 1 GHz.</b> FYSA works out the other frequencies from it. "
           "Df stays almost the same, so the dielectric loss in dB "
           "rises roughly in proportion to the frequency.")


class LinkBadge(HelpBadge):
    """A :class:`HelpBadge` whose help ends in a link. The help stays up while
    the cursor is on the badge or on the help itself."""

    #: Time to move the cursor from the badge to its help (ms).
    LINGER_MS = 350

    def __init__(self, text: str, link: str, url: str, parent: QWidget | None = None) -> None:
        self._parts = (text, link, url)
        super().__init__(text, parent)
        pop = self._popup
        pop.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        pop.setTextFormat(Qt.TextFormat.RichText)
        pop.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        pop.setMaximumWidth(360)
        pop.linkActivated.connect(self._open)
        pop.installEventFilter(self)
        self._leave = QTimer(self)
        self._leave.setSingleShot(True)
        self._leave.setInterval(self.LINGER_MS)
        self._leave.timeout.connect(self._close_if_left)

    def apply_theme(self) -> None:
        """Also the link's colour, which would otherwise be the system's."""
        super().apply_theme()
        text, link, url = self._parts
        self._popup.setText(f"{text}<br><a href='{url}' style='color: {_T()['accent']}'>"
                            f"{link}</a>")

    def _open(self, url: str) -> None:
        self._popup.hide()
        open_web_page(self.window(), url)

    def _close_if_left(self) -> None:
        if not (self.underMouse() or self._popup.underMouse()):
            self._popup.hide()

    def _show_help(self) -> None:
        """Right under the badge, so that the cursor can reach it; above it
        where the screen ends."""
        self._leave.stop()
        pop = self._popup
        pop.adjustSize()
        pos = self.mapToGlobal(QPoint(-6, self.height() + 1))
        screen = QApplication.screenAt(self.mapToGlobal(self.rect().center()))
        if screen is not None:
            avail = screen.availableGeometry()
            pos.setX(max(avail.left(), min(pos.x(), avail.right() - pop.width())))
            if pos.y() + pop.height() > avail.bottom():
                pos.setY(self.mapToGlobal(QPoint(0, 0)).y() - pop.height() - 1)
        pop.move(pos)
        pop.show()
        pop.raise_()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt override
        if event.type() == QEvent.Type.Leave:
            self._leave.start()
        return super().eventFilter(obj, event)

    def event(self, e) -> bool:  # Qt override
        if e.type() == QEvent.Type.Leave:
            self._leave.start()
            self.update()
            return QWidget.event(self, e)        # HelpBadge would close the help
        return super().event(e)


class BadgeHeader(QHeaderView):
    """A table's horizontal header with a badge beside the text of some
    columns. Headings are centred, as Qt draws them by default."""

    GAP = 4

    def __init__(self, table: QTableWidget) -> None:
        super().__init__(Qt.Orientation.Horizontal, table)
        # What a table sets on the header it makes itself.
        self.setSectionsClickable(True)
        self.setHighlightSections(True)
        self.badges: dict[int, QWidget] = {}
        self.sectionResized.connect(self._place)
        self.geometriesChanged.connect(self._place)

    def set_badges(self, badges: Mapping[int, QWidget]) -> None:
        """Put each badge in the column it is listed under."""
        for col, badge in badges.items():
            badge.setParent(self.viewport())
            badge.show()
            self.badges[col] = badge
        self._place()

    def sectionSizeFromContents(self, logical: int) -> QSize:  # noqa: N802 - Qt override
        size = super().sectionSizeFromContents(logical)
        badge = self.badges.get(logical)
        if badge is not None:
            # On both sides, as the text is centred.
            size.setWidth(size.width() + 2 * (badge.width() + self.GAP))
        return size

    def _place(self, *_args) -> None:
        model = self.model()
        if model is None:
            return
        for col, badge in self.badges.items():
            text = str(model.headerData(col, Qt.Orientation.Horizontal) or "")
            left, width = self.sectionViewportPosition(col), self.sectionSize(col)
            x = left + (width + self.fontMetrics().horizontalAdvance(text)) // 2 + self.GAP
            # In a column made narrower than its heading, at the right edge.
            x = min(x, left + width - badge.width() - 2)
            badge.move(x, (self.viewport().height() - badge.height()) // 2)

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802 - Qt override
        super().scrollContentsBy(dx, dy)
        self._place()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._place()


def add_dk_df_badges(table: QTableWidget, dk_col: int, df_col: int) -> BadgeHeader:
    """Give *table* a header that says, beside Dk and Df, which frequency the
    values are for. Call it before the header is set up in any other way."""
    header = BadgeHeader(table)
    table.setHorizontalHeader(header)
    header.set_badges({dk_col: LinkBadge(DK_HELP, DK_DF_LINK, DK_DF_URL),
                       df_col: LinkBadge(DF_HELP, DK_DF_LINK, DK_DF_URL)})
    return header
