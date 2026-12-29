# Adapted from FYPA (github.com/anarthrous-eda/FYPA) fypa/viewer/canvas.py at commit
# 3f5fcfc, with the controls FYSA has. AGPL-3.0-or-later; see NOTICE.
"""The controls floating over the board view: what the copper's colours show
at the top left, the view's own buttons at the top middle.

Every button drives a menu entry or the window's choice of colours and follows
it back, so there is one state whichever way it is changed.
"""
from __future__ import annotations

import textwrap

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QToolButton

from fysa.viewer import board_colours as bc
from fysa.viewer.fypa_copies.chevrons import ChevronToolButton
from fysa.viewer.fypa_copies.theme import current_theme
from fysa.viewer.plain_text import plain
from fysa.viewer.prefs import view_option
from fysa.viewer.viewer_icons import icon

_TOP = 12
_GAP = 6
_LEFT = 12
#: The narrowest board view that shows the buttons' names.
_CAPTIONS_FROM_PX = 680
#: Why Scenario change is greyed out.
NO_SCENARIOS_TIP = "No scenarios yet: create one on the Scenarios tab first"

_TEXT = Qt.ToolButtonStyle.ToolButtonTextBesideIcon
_ICON = Qt.ToolButtonStyle.ToolButtonIconOnly

MODE_ICONS = {
    bc.MODE_TAGS: "board",
    bc.MODE_IMPEDANCE: "imp",
    bc.MODE_CROSSTALK: "coupling",
    bc.MODE_VERDICT: "check",
    bc.MODE_SCENARIO: "compare",
    bc.MODE_COPPER: "layers",
}


class CanvasControls(QFrame):
    """The top middle row; it also owns and places the top left buttons."""

    def __init__(self, win) -> None:
        super().__init__(win.canvas)
        self.win = win
        self.canvas = win.canvas
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._row = row
        self.mode = self._button(ChevronToolButton(self.canvas))
        self.more = self._button(QToolButton(self.canvas))
        self.more.setToolTip("More canvas controls")
        self.more.setAccessibleName("More canvas controls")
        for button, fill in ((self.mode, self._fill_mode_menu), (self.more, self._fill_more_menu)):
            menu = QMenu(button)
            menu.setToolTipsVisible(True)
            menu.aboutToShow.connect(fill)
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.buttons: dict[str, QToolButton] = {}
        for key, action in (("dimension", win.view3d_act.toggle),
                            ("style", win.realistic_act.toggle),
                            ("bodies", win.bodies_act.toggle),
                            ("projection", win.ortho_act.toggle),
                            ("fit", win.canvas.fit)):
            button = self.buttons[key] = self._button(QToolButton(self))
            button.clicked.connect(lambda _on=False, run=action: run())
            row.addWidget(button)
        for act in (win.view3d_act, win.ortho_act, win.realistic_act, win.bodies_act):
            act.toggled.connect(self.sync)
        win.colour_combo.currentIndexChanged.connect(self.sync)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.place)
        self.canvas.installEventFilter(self)
        self.apply_theme()

    @staticmethod
    def _button(button: QToolButton) -> QToolButton:
        button.setObjectName("canvasAction")
        button.setIconSize(QSize(22, 22))
        button.setFixedHeight(34)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._timer.start(0)
        return False

    # --- menus --------------------------------------------------------------------

    def _fill_mode_menu(self) -> None:
        menu = self.mode.menu()
        menu.clear()
        combo = self.win.colour_combo
        for i in range(combo.count()):
            act = menu.addAction(icon(MODE_ICONS[combo.itemData(i)], current_theme()["accent"]),
                                 combo.itemText(i))
            act.setCheckable(True)
            act.setChecked(i == combo.currentIndex())
            if not self.win.colour_mode_offered(combo.itemData(i)):
                act.setEnabled(False)
                act.setToolTip(plain(NO_SCENARIOS_TIP))
            act.triggered.connect(lambda _on=False, n=i: combo.setCurrentIndex(n))

    def _fill_more_menu(self) -> None:
        """The buttons, when the view is too narrow for them."""
        menu = self.more.menu()
        menu.clear()
        for button in self.buttons.values():
            if not button.isHidden():
                act = menu.addAction(button.icon(), button.text())
                act.setToolTip(plain(button.toolTip()))
                act.triggered.connect(button.click)

    # --- state --------------------------------------------------------------------

    def apply_theme(self) -> None:
        sheet = """
        QToolButton#canvasAction {{background:{bg_alt};color:{fg};border:1px solid {border};
          padding:3px 7px;border-radius:7px;}}
        QToolButton#canvasAction:hover {{background:{bg_hover_strong};border-color:{accent};}}
        QToolButton#canvasAction:disabled {{color:{fg_dim};}}
        QToolButton#canvasAction::menu-indicator {{width:0;}}
        QMenu::item:disabled {{color:{fg_dim};}}
        """.format(**current_theme())
        for widget in (self, self.mode, self.more):
            if widget.styleSheet() != sheet:
                widget.setStyleSheet(sheet)
        self.sync()

    def _show(self, key: str, glyph: str, name: str, tip: str, visible: bool = True) -> None:
        button = self.buttons[key]
        button.setVisible(visible)
        button.setText(name)
        button.setAccessibleName(name)
        button.setToolTip(plain(tip))
        button.setIcon(icon(glyph, current_theme()["fg_muted"]))

    def sync(self, *_args) -> None:
        """The buttons' pictures, names and tips from the window's state."""
        w = self.win
        in_3d, ortho = w.view3d_act.isChecked(), w.ortho_act.isChecked()
        combo = w.colour_combo
        self.mode.setText(combo.currentText())
        self.mode.setIcon(icon(MODE_ICONS[combo.currentData()], current_theme()["accent"]))
        self.mode.setAccessibleName(f"Colour by {combo.currentText()}")
        self.mode.setToolTip(plain(f"Colour by: {combo.currentText()} (M / Shift+M)\n\n"
                                   + textwrap.fill(w.colour_by_help, 70)))
        self.more.setIcon(icon("more", current_theme()["fg_muted"]))
        self._show("dimension", "cube" if in_3d else "square", "3D" if in_3d else "2D",
                   "Switch to 2D (2)" if in_3d else "Switch to 3D (3)")
        real = w.realistic_act.isChecked()
        self._show("style", "real" if real else "layers", "Realistic" if real else "Layers",
                   f"Switch to {'the layers' if real else 'the realistic board'} (R)",
                   w.scene.realistic_available())
        bodies = w.bodies_act.isChecked()
        self._show("bodies", "chip" if bodies else "chip_hidden", "Bodies",
                   f"{'Hide' if bodies else 'Show'} the parts' bodies (Shift+Z)", in_3d)
        self._show("projection", "focus_parallel" if ortho else "focus_fan",
                   "Orthographic" if ortho else "Perspective",
                   f"Switch to {'perspective' if ortho else 'orthographic'}", in_3d)
        self._show("fit", "fit", "Fit", "Fit the board in the view (Home)")
        self.place()

    def place(self) -> None:
        """Centre the row, dropping names, then the row itself for the More
        button, as the view narrows."""
        width = self.canvas.width()
        # Beside the key at the top right; too narrow for both, above it.
        for button in self.buttons.values():
            button.setToolButtonStyle(_ICON)
        self.mode.setToolButtonStyle(_TEXT)
        self._row.invalidate()
        needed = self.sizeHint().width() + self.mode.sizeHint().width() + _GAP
        key = self.canvas.key_width()
        beside = width - 2 * _LEFT - key >= needed
        self.canvas.key_top = 8.0 if beside else _TOP + self.mode.height() + 8.0
        right = width - (key if beside else 0)
        room = right - 2 * _LEFT
        captions = view_option("captions") and width > _CAPTIONS_FROM_PX

        def fits() -> bool:
            self._row.invalidate()
            return self.sizeHint().width() + self.mode.sizeHint().width() + _GAP <= room

        for key, button in self.buttons.items():
            button.setToolButtonStyle(_TEXT if captions and key != "dimension" else _ICON)
        self.mode.setToolButtonStyle(_TEXT)
        if not fits():
            for button in self.buttons.values():
                button.setToolButtonStyle(_ICON)
        if not fits():
            self.mode.setToolButtonStyle(_ICON)
        overflow = not fits()
        self.setVisible(not overflow)
        self.more.setVisible(overflow)
        self.mode.show()
        self.mode.adjustSize()
        self.mode.move(_LEFT, _TOP)
        row = self.more if overflow else self
        row.adjustSize()
        start = _LEFT + self.mode.width() + _GAP
        centred = min((width - row.width()) // 2, int(right) - _LEFT - row.width())
        row.move(max(start, centred), _TOP)
        for widget in (self.mode, row):
            widget.raise_()
        self.win.find_bar.position()
