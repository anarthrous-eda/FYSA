# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/stackup_view.py at commit 12d6dd6,
# with names changed for FYSA, millimetres only, and the cells FYSA edits (thickness, Dk and Df)
# in place of FYTA's material and resistance ones. AGPL-3.0-or-later; see NOTICE.
"""The Stackup tab's drawing: tinted rows by ply kind, the cells the table
paints itself (a ply's kind as a swatch, a copper weight, an edited value's
badge and reset, a value the design does not store), the key below the table
(which also selects the plies of a kind), the table's selection rules and the
cross-section beside the table.

Colours are read when painting, so a theme switch shows at once.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PySide6.QtCore import (
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QLineEdit,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QToolTip,
    QWidget,
)

from fysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
)
from fysa.stackup import OZ_MM
from fysa.viewer.fypa_copies.theme import _T, current_theme_mode
from fysa.viewer.plain_text import plain

#: The ply's kind, on every cell of its row.
KIND_ROLE = Qt.ItemDataRole.UserRole + 60
#: Value cells: True when the user overrode the design's value.
EDITED_ROLE = Qt.ItemDataRole.UserRole + 61
#: Value cells: the dim words after the value (a copper weight, "assumed").
SUFFIX_ROLE = Qt.ItemDataRole.UserRole + 62
#: Value cells: what was typed, set by the delegate.
TYPED_ROLE = Qt.ItemDataRole.UserRole + 63
#: Ply and value cells: True when it differs from the mirror ply's.
ASYM_ROLE = Qt.ItemDataRole.UserRole + 64

#: The key's entry for the plies that differ from their mirror (the others
#: are ply kinds).
ASYM_KEY = "asym"

#: The ply as drawn: the same in both themes.
SOLID = {STACK_PLY_COPPER: "#c87533", STACK_PLY_DIELECTRIC: "#a8924a",
         STACK_PLY_SOLDERMASK: "#2f7a45"}
_TINT = {
    "dark": {STACK_PLY_COPPER: "#714222", STACK_PLY_DIELECTRIC: "#6a6237",
             STACK_PLY_SOLDERMASK: "#33542d"},
    "light": {STACK_PLY_COPPER: "#f6e0cf", STACK_PLY_DIELECTRIC: "#faf3d2",
              STACK_PLY_SOLDERMASK: "#ddf0e1"},
}
_KIND_TEXT = {
    "dark": {STACK_PLY_COPPER: "#f0b080", STACK_PLY_DIELECTRIC: "#ecd987",
             STACK_PLY_SOLDERMASK: "#9edcae"},
    "light": {STACK_PLY_COPPER: "#8a4a1a", STACK_PLY_DIELECTRIC: "#6e5a10",
              STACK_PLY_SOLDERMASK: "#2a6a3a"},
}


def _mode() -> str:
    return "light" if current_theme_mode() == "light" else "dark"


def tint(kind: str) -> QColor | None:
    c = _TINT[_mode()].get(kind)
    return QColor(c) if c else None


def kind_text(kind: str) -> QColor:
    return QColor(_KIND_TEXT[_mode()].get(kind, _T()["fg_dim"]))


def copper_oz(thickness_mm: float) -> str:
    """A copper thickness as its weight to the nearest quarter ounce
    (``"1 oz"``), or ``""`` under a quarter."""
    oz = round(thickness_mm / OZ_MM * 4) / 4
    return f"{oz:g} oz" if oz >= 0.25 else ""


class StackupDelegate(QStyledItemDelegate):
    """Paints every cell of the Stackup table. *ply_col* is the column of the
    ply names and *value_cols* are those that can be edited; *reset(row,
    column)* is called when an edited value's ↺ is clicked. A cell of
    *menu_col* that can be edited opens a menu, by *menu(row)*, on a click or
    from the keyboard."""

    def __init__(self, ply_col: int, value_cols: Iterable[int],
                 reset: Callable[[int, int], None], parent=None, *,
                 menu_col: int = -1, menu: Callable[[int], None] | None = None) -> None:
        super().__init__(parent)
        self._ply_col = ply_col
        self._value_cols = frozenset(value_cols)
        self._reset = reset
        self._menu_col = menu_col
        self._menu = menu

    # --- geometry ---------------------------------------------------------

    @staticmethod
    def _small(font: QFont) -> QFont:
        f = QFont(font)
        f.setPointSizeF(max(6.0, f.pointSizeF() * 0.82))
        return f

    @staticmethod
    def _value_parts(rect: QRect, index, fm: QFontMetrics, sm: QFontMetrics
                     ) -> tuple[QRectF | None, QRect | None, int]:
        """Where a value cell's "edited" badge and ↺ go (None when not
        edited), and the x where the cell's content ends."""
        x = rect.left() + 8 + fm.horizontalAdvance(
            (index.data() or "") + (index.data(SUFFIX_ROLE) or ""))
        if not index.data(EDITED_ROLE):
            return None, None, x
        x += 8
        pw = sm.horizontalAdvance("edited") + 10
        pill = QRectF(x, rect.center().y() - sm.height() / 2 - 1, pw, sm.height() + 2)
        x += pw + 2
        rw = fm.horizontalAdvance("↺") + 10
        return pill, QRect(x, rect.top(), rw, rect.height()), x + rw

    def sizeHint(self, option, index):  # noqa: N802 - Qt override
        s = super().sizeHint(option, index)
        fm = option.fontMetrics
        col = index.column()
        w = s.width() + 14
        if col == self._ply_col:
            w = 26 + fm.horizontalAdvance(index.data() or "") + 12
        elif col in self._value_cols:
            w = self._value_parts(QRect(0, 0, 10000, 20), index, fm,
                                  QFontMetrics(self._small(option.font)))[2] + 12
        elif col == self._menu_col:
            w = 8 + fm.horizontalAdvance((index.data() or "") + "  ▾") + 14
        return s.expandedTo(QSize(w, fm.height() + 10))

    # --- painting ---------------------------------------------------------

    def paint(self, p: QPainter, option, index) -> None:
        t = _T()
        r = option.rect
        kind = index.data(KIND_ROLE) or ""
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bg = QColor(t["bg_selection"]) if selected else tint(kind)
        if bg is not None:
            p.fillRect(r, bg)
        p.setPen(QPen(QColor(t["border"]), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        fg = QColor(t["warn"] if index.data(ASYM_ROLE)
                    else t["fg_strong"] if selected else t["fg"])
        dim = QColor(t["fg_muted"])
        fm = option.fontMetrics
        inner = r.adjusted(8, 0, -6, 0)
        col = index.column()
        text = index.data() or ""
        mid = Qt.AlignmentFlag.AlignVCenter

        if col == self._ply_col:
            sw = QRect(inner.left(), r.center().y() - 5, 10, 10)
            p.fillRect(sw, QColor(SOLID.get(kind, t["border"])))
            x = sw.right() + 8
            p.setPen(fg)
            p.drawText(QRect(x, r.top(), inner.right() - x, r.height()), mid,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, inner.right() - x))
        elif col in self._value_cols:
            p.setPen(fg)
            p.drawText(inner, mid, text)
            x = inner.left() + fm.horizontalAdvance(text)
            p.setPen(dim)
            p.drawText(QRect(x, r.top(), inner.right() - x, r.height()), mid,
                       index.data(SUFFIX_ROLE) or "")
            small = self._small(option.font)
            pill, reset, _end = self._value_parts(r, index, fm, QFontMetrics(small))
            if pill is not None and reset is not None:
                p.setPen(QPen(QColor(t["accent"]), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
                p.setFont(small)
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "edited")
                p.setFont(option.font)
                p.drawText(reset, Qt.AlignmentFlag.AlignCenter, "↺")
        elif col == self._menu_col and index.flags() & Qt.ItemFlag.ItemIsEditable:
            arrow = fm.horizontalAdvance("▾")
            p.setPen(fg)
            p.drawText(inner, mid, fm.elidedText(text, Qt.TextElideMode.ElideRight,
                                                 inner.width() - arrow - 6))
            p.setPen(dim)
            p.drawText(inner, Qt.AlignmentFlag.AlignRight | mid, "▾")
        else:
            align = index.data(Qt.ItemDataRole.TextAlignmentRole)
            align = Qt.AlignmentFlag(align) if align else Qt.AlignmentFlag.AlignLeft
            p.setPen(fg)
            p.drawText(inner, align | mid,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, inner.width()))
        p.restore()

    # --- the reset glyph and the typed value --------------------------------

    def editorEvent(self, event, model, option, index):  # noqa: N802 - Qt override
        if (index.column() in self._value_cols and index.data(EDITED_ROLE)
                and event.type() == QEvent.Type.MouseButtonRelease):
            reset = self._value_parts(option.rect, index, option.fontMetrics,
                                      QFontMetrics(self._small(option.font)))[1]
            if reset is not None and reset.contains(event.position().toPoint()):
                self._reset(index.row(), index.column())
                return True
        if (index.column() == self._menu_col and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                             | Qt.KeyboardModifier.ShiftModifier)
                and index.flags() & Qt.ItemFlag.ItemIsEditable):
            self._open_menu(index.row())
            return True
        return super().editorEvent(event, model, option, index)

    def _open_menu(self, row: int) -> None:
        """Once the event under way is over: the menu runs its own loop."""
        menu = self._menu
        if menu is not None:
            QTimer.singleShot(0, self, lambda: menu(row))

    def createEditor(self, parent, option, index):  # noqa: N802 - Qt override
        """The menu column has no editor: a key opens its menu instead. (A
        double-click has opened it already, by its first click.)"""
        if index.column() == self._menu_col:
            self._open_menu(index.row())
            return None
        return super().createEditor(parent, option, index)

    def setModelData(self, editor, model, index) -> None:  # noqa: N802 - Qt override
        """What was typed, also when it is the value shown: that is how an
        assumed value is confirmed. An editor left untouched changes nothing."""
        if isinstance(editor, QLineEdit):
            if editor.isModified():
                model.setData(index, editor.text(), TYPED_ROLE)
            return
        super().setModelData(editor, model, index)


class KindKey(QWidget):
    """The key to the row tints (a swatch and a name per ply kind) and to
    the cross-section's amber mark beside a ply that differs from its
    mirror. Each entry is also a button: a click emits :attr:`picked` with
    its key (a ply kind or :data:`ASYM_KEY`) and whether Ctrl was held. An
    entry whose plies are all selected is drawn selected; one with no plies
    is dimmed and does nothing."""

    picked = Signal(str, bool)
    KINDS = ((STACK_PLY_COPPER, "Copper"), (STACK_PLY_DIELECTRIC, "Dielectric"),
             (STACK_PLY_SOLDERMASK, "Soldermask"))
    ASYM = "Differs from its mirror"
    ENTRIES = (*KINDS, (ASYM_KEY, ASYM))
    SWATCH = 12
    #: The asymmetry mark's width, as the cross-section draws it.
    MARK = 3

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._active: frozenset[str] = frozenset()
        self._available: frozenset[str] = frozenset(k for k, _ in self.ENTRIES)
        self._hover: str | None = None
        self.setMouseTracking(True)
        fm = self.fontMetrics()
        self.setFixedHeight(fm.height() + 8)
        self.setMinimumWidth(self._layout(fm)[-1][3].right() + 4)

    def set_state(self, active: Iterable[str], available: Iterable[str]) -> None:
        """Draw the *active* entries selected and let only the *available*
        ones (those with plies) be clicked."""
        active, available = frozenset(active), frozenset(available)
        if (active, available) != (self._active, self._available):
            self._active, self._available = active, available
            self.update()

    def _layout(self, fm: QFontMetrics) -> list[tuple[str, str, QRect, QRect]]:
        """Each entry's key, name, swatch and whole clickable area."""
        out = []
        x, cy = 4, self.height() // 2
        for key, name in self.ENTRIES:
            sw = self.MARK if key == ASYM_KEY else self.SWATCH
            box = QRect(x, cy - self.SWATCH // 2, sw, self.SWATCH)
            text_w = fm.horizontalAdvance(name)
            whole = QRect(x - 4, 1, sw + 6 + text_w + 8, self.height() - 2)
            out.append((key, name, box, whole))
            x = whole.right() + 1 + 10
        return out

    def _entry_at(self, pos: QPoint) -> str | None:
        for key, _name, _box, whole in self._layout(self.fontMetrics()):
            if whole.contains(pos):
                return key
        return None

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt override
        t = _T()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fm = p.fontMetrics()
        for key, name, box, whole in self._layout(fm):
            on, live = key in self._active, key in self._available
            if on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t["bg_selection"]))
                p.drawRoundedRect(QRectF(whole), 3, 3)
            elif live and key == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t["bg_hover"]))
                p.drawRoundedRect(QRectF(whole), 3, 3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            if key == ASYM_KEY:
                p.fillRect(box, QColor(t["warn"]))
            else:
                p.fillRect(box, tint(key) or QColor(t["bg"]))
                p.setPen(QPen(QColor(t["fg_dim"]), 1))
                p.drawRect(box.adjusted(0, 0, -1, -1))
            p.setPen(QColor(t["fg_strong"] if on else t["fg"] if key == self._hover and live
                            else t["fg_muted"] if live else t["fg_dim"]))
            p.drawText(QRect(box.right() + 1 + 6, 0, fm.horizontalAdvance(name) + 2,
                             self.height()), Qt.AlignmentFlag.AlignVCenter, name)
        p.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override
        key = self._entry_at(event.position().toPoint())
        live = key in self._available
        self.setCursor(Qt.CursorShape.PointingHandCursor if live
                       else Qt.CursorShape.ArrowCursor)
        if key != self._hover:
            self._hover = key
            self.update()

    def leaveEvent(self, _event) -> None:  # noqa: N802 - Qt override
        if self._hover is not None:
            self._hover = None
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        key = self._entry_at(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and key in self._available:
            self.picked.emit(key, bool(event.modifiers()
                                       & Qt.KeyboardModifier.ControlModifier))

    def tip(self, key: str) -> str:
        """The tooltip of one entry."""
        if key == ASYM_KEY:
            if key not in self._available:
                return "Every ply matches its mirror"
            what = "every ply that differs from its mirror"
        else:
            name = dict(self.KINDS)[key].lower()
            if key not in self._available:
                return f"No {name} plies in this stack"
            what = f"every {name} ply"
        return (f"Click to select {what}, then edit one of them to change them all. "
                "Ctrl-click adds them to the selection or takes them out; click again "
                "to clear it.")

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.ToolTip:
            key = self._entry_at(e.pos())
            if key is not None:
                QToolTip.showText(e.globalPos(), plain(self.tip(key)), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)


class PlyTable(QTableWidget):
    """The Stackup tab's table: whole rows, any number at a time. A plain
    click on a row inside a selection of several keeps the selection and
    only moves the current row, so a cell of it can be edited for all of
    them; Ctrl and Shift clicks and the keys work as usual."""

    def __init__(self, rows: int, cols: int, parent=None) -> None:
        super().__init__(rows, cols, parent)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        #: The press now under way landed inside a selection of several.
        self._keep = False

    def selected_rows(self) -> set[int]:
        return {i.row() for i in self.selectionModel().selectedRows()}

    def select_rows(self, rows: Iterable[int], current: int | None = None) -> None:
        """Select exactly *rows*; the current row becomes *current* when it is
        one of them, else the first of them."""
        rows = sorted(r for r in set(rows) if 0 <= r < self.rowCount())
        sm, m = self.selectionModel(), self.model()
        if rows:
            cur = current if current in rows else rows[0]
            sm.setCurrentIndex(m.index(cur, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
        sel = QItemSelection()
        last = self.columnCount() - 1
        for r in rows:
            sel.select(m.index(r, 0), m.index(r, last))
        sm.select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect
                  | QItemSelectionModel.SelectionFlag.Rows)

    def selectionCommand(self, index, event=None):  # noqa: N802 - Qt override
        kind = event.type() if event is not None else None
        if isinstance(event, QMouseEvent) and kind == QEvent.Type.MouseButtonPress:
            sm = self.selectionModel()
            self._keep = (event.button() == Qt.MouseButton.LeftButton
                          and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                                       | Qt.KeyboardModifier.ShiftModifier)
                          and index.isValid() and sm.isRowSelected(index.row())
                          and len(sm.selectedRows()) > 1)
        if self._keep and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                                   QEvent.Type.MouseButtonRelease):
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(index, event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().mouseReleaseEvent(event)
        self._keep = False


@dataclass(frozen=True, slots=True)
class DrawnPly:
    name: str
    kind: str
    thickness_mm: float
    #: Differs from its mirror ply: marked beside the board.
    asym: bool = False


class CrossSection(QWidget):
    """The plies drawn to scale, top face up; a ply too thin to see is drawn
    :attr:`MIN_PX` tall. Clicking a ply emits :attr:`plyClicked` with its
    row, and Ctrl-clicking one :attr:`plyToggled`."""

    plyClicked = Signal(int)
    plyToggled = Signal(int)
    MIN_PX = 8

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._plies: list[DrawnPly] = []
        self._selected: frozenset[int] = frozenset()
        self._rects: list[QRect] = []
        self.setMinimumWidth(200)
        self.setMouseTracking(True)

    def set_plies(self, plies: list[DrawnPly]) -> None:
        self._plies = list(plies)
        self.update()

    def set_selected(self, rows: Iterable[int]) -> None:
        """Outline the plies of *rows*."""
        rows = frozenset(rows)
        if rows != self._selected:
            self._selected = rows
            self.update()

    def heights(self, avail: int) -> list[int]:
        """Each ply's height in pixels: to scale, thin plies at least
        :attr:`MIN_PX`, the whole filling *avail* as near as rounding lets."""
        ts = [max(p.thickness_mm, 0.0) for p in self._plies]
        if not ts or avail <= 0:
            return [0] * len(ts)
        floor = set()
        while True:
            rest = avail - self.MIN_PX * len(floor)
            scaled = sum(t for i, t in enumerate(ts) if i not in floor)
            if rest <= 0 or scaled <= 0:
                return [self.MIN_PX] * len(ts)
            s = rest / scaled
            more = {i for i, t in enumerate(ts) if i not in floor and t * s < self.MIN_PX}
            if not more:
                break
            floor |= more
        out, acc, run = [], 0.0, 0
        for i, t in enumerate(ts):
            acc += self.MIN_PX if i in floor else t * s
            h = round(acc) - run
            out.append(h)
            run += h
        return out

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt override
        t = _T()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(t["bg_input"]))
        self._rects = []
        if not self._plies:
            p.end()
            return
        fm = p.fontMetrics()
        pad = 10
        top, bottom = pad, self.height() - pad
        hs = self.heights(bottom - top)
        dim_x = pad
        board_x = dim_x + fm.height() + 14
        board_w = max(50, min(130, int((self.width() - board_x) * 0.5)))
        label_w = max(30, self.width() - board_x - board_w - 14)
        # The total thickness, along the left.
        p.setPen(QPen(QColor(t["fg_dim"]), 1))
        p.drawLine(dim_x, top, dim_x + 8, top)
        p.drawLine(dim_x, bottom, dim_x + 8, bottom)
        p.drawLine(dim_x + 4, top, dim_x + 4, bottom)
        total = sum(pl.thickness_mm for pl in self._plies)
        p.save()
        p.translate(dim_x + 8 + fm.ascent(), (top + bottom) / 2)
        p.rotate(-90)
        label = f"{total:.3f} mm"
        p.setPen(QColor(t["fg_muted"]))
        p.drawText(-fm.horizontalAdvance(label) // 2, 0, label)
        p.restore()
        y = top
        last_label = -1000
        for pl, h in zip(self._plies, hs, strict=True):
            rect = QRect(board_x, y, board_w, h)
            self._rects.append(rect)
            p.fillRect(rect, QColor(SOLID.get(pl.kind, t["border"])))
            if pl.asym:
                p.fillRect(QRect(board_x - 6, y, 3, max(h, 2)), QColor(t["warn"]))
            if h >= 2 * fm.height() + 6 and pl.kind != STACK_PLY_COPPER:
                p.setPen(QColor("#1d1d1d"))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                           f"{fm.elidedText(pl.name, Qt.TextElideMode.ElideRight, board_w - 8)}"
                           f"\n{pl.thickness_mm:.3f} mm")
            if pl.kind == STACK_PLY_COPPER:
                cy = y + h // 2
                if cy - last_label >= fm.height():
                    p.setPen(kind_text(STACK_PLY_COPPER))
                    p.drawText(QRect(board_x + board_w + 8, cy - fm.height() // 2,
                                     self.width() - board_x - board_w - 10, fm.height()),
                               Qt.AlignmentFlag.AlignVCenter,
                               fm.elidedText(pl.name, Qt.TextElideMode.ElideRight, label_w))
                    last_label = cy
            y += h
        p.setPen(QPen(QColor(t["accent"]), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in sorted(self._selected):
            if 0 <= i < len(self._rects):
                p.drawRect(self._rects[i].adjusted(1, 1, -1, -1))
        p.end()

    def _ply_at(self, pos: QPoint) -> int:
        for i, rect in enumerate(self._rects):
            if rect.top() <= pos.y() <= rect.bottom() and rect.left() - 4 <= pos.x():
                return i
        return -1

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        i = self._ply_at(event.position().toPoint())
        if i >= 0:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.plyToggled.emit(i)
            else:
                self.plyClicked.emit(i)

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.ToolTip:
            i = self._ply_at(e.pos())
            if i >= 0:
                pl = self._plies[i]
                QToolTip.showText(e.globalPos(), plain(f"{pl.name} ({pl.kind}), "
                                  f"{pl.thickness_mm:.4f} mm"), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)
