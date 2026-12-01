"""The launcher window, shown when TYSA starts with no design.

Laid out like FYPA's (:mod:`fypa.viewer.launcher`): a Home tab with the
collapsible Recent side panel down its left edge
(:mod:`tysa.viewer.recent_panel`) beside the logo and the links to open a
design, and a Settings tab (theme). The open-tab bar is the neutral APP
colour, as on FYPA's launcher; blue marks the setup tabs in the main
window. Picking a design opens the main window
(:class:`tysa.viewer.window.TysaWindow`) and closes the launcher.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tysa.viewer.assets import apply_window_icon, eye_pixmap, wordmark_pixmap
from tysa.viewer.fypa_copies.theme import (
    _T,
    apply_app_theme,
    current_theme_mode,
    save_theme_mode,
)
from tysa.viewer.recent_panel import RecentPanel

DESIGN_FILTER = ("Designs (*.PrjPcb *.PcbDoc *.kicad_pcb *.kicad_pro);;"
                 "Altium project or board (*.PrjPcb *.PcbDoc);;"
                 "KiCad board or project (*.kicad_pcb *.kicad_pro)")


class LauncherWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("TYSA")
        self.resize(1000, 560)
        self.main_window = None
        self._icon_applied = False
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_home_tab(), "Home")
        self.tabs.addTab(self._build_settings_tab(), "Settings")
        self._style_launcher_tabs()
        self.setCentralWidget(self.tabs)
        self._build_menubar()

    def _style_launcher_tabs(self) -> None:
        """The open-tab bar in the neutral APP-group colour (FYPA's launcher)."""
        self.tabs.setStyleSheet(
            f"QTabBar::tab:selected {{ border-top-color: {_T()['tab_bar_neutral']}; }}")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._icon_applied:
            self._icon_applied = True
            apply_window_icon(self)

    def _build_menubar(self) -> None:
        m = self.menuBar().addMenu("&File")
        act = QAction("&Open Design…", self)
        act.setShortcut(QKeySequence.StandardKey.Open)
        act.triggered.connect(lambda: self.pick_design(clean=False))
        m.addAction(act)
        act = QAction("Open Design (&Clean)…", self)
        act.setShortcut("Ctrl+Shift+L")
        act.setToolTip("Open without the extract and copper caches")
        act.triggered.connect(lambda: self.pick_design(clean=True))
        m.addAction(act)
        m.addSeparator()
        from tysa.prelayout.templates import TEMPLATES
        new = m.addMenu("&New What-if")
        for key, (label, desc, _fn) in TEMPLATES.items():
            a = QAction(label, self)
            a.setToolTip(desc)
            a.triggered.connect(lambda _c=False, k=key: self.new_whatif(k))
            new.addAction(a)
        act = QAction("Open &What-if…", self)
        act.triggered.connect(self.pick_whatif)
        m.addAction(act)
        m.addSeparator()
        act = QAction("E&xit", self)
        act.setShortcut(QKeySequence.StandardKey.Quit)
        act.triggered.connect(self.close)
        m.addAction(act)

    def _build_home_tab(self) -> QWidget:
        t = _T()
        centre = QWidget(self)
        lay = QVBoxLayout(centre)
        lay.setContentsMargins(40, 40, 40, 40)
        lay.addStretch(1)
        eye = eye_pixmap(150)
        if eye is not None:
            lab = QLabel()
            lab.setPixmap(eye)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lab)
        word = wordmark_pixmap(50, dark=current_theme_mode() == "dark", text_colour=t["fg"])
        if word is not None:
            lab = QLabel()
            lab.setPixmap(word)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lab)
        title = QLabel(f"<h3 style='color:{t['fg']}; text-align:center;'>"
                       "Transmission-line Y-parameter Signal Analyser</h3>")
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)
        # Two modes: a board to analyse, or a what-if with no board yet.
        cards = QHBoxLayout()
        cards.addStretch(1)
        cards.addWidget(self._mode_card(
            "Board",
            "Analyse an Altium or KiCad design: crosstalk, supply noise, reflections, "
            "timing and channels.",
            [("Open Design…", "Ctrl+O: an Altium .PrjPcb / .PcbDoc or a KiCad .kicad_pcb / "
              ".kicad_pro", lambda _b: self.pick_design(clean=False)),
             ("Open (Clean)…", "Ctrl+Shift+L: read the design again, without the caches",
              lambda _b: self.pick_design(clean=True))]))
        cards.addSpacing(18)
        cards.addWidget(self._mode_card(
            "What-if",
            "Try a link before there is a board: drivers, lines and receivers on a "
            "schematic, ideal or IBIS, at every corner and over sweeps.",
            [("New…", "Start from a template (LVDS, single-ended, multi-drop, blank)",
              self._new_whatif_menu),
             ("Open…", "Open a .whatif topology", lambda _b: self.pick_whatif())]))
        cards.addStretch(1)
        lay.addLayout(cards)
        note = QLabel(f"<p style='color:{t['fg_dim']}; font-size:smaller; font-style:italic;"
                      " text-align:center;'>TYSA is a design-aid tool. Treat its results as "
                      "guidance and validate against measurement.</p>")
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(note)
        lay.addStretch(2)
        centre.setStyleSheet(f"background-color: {t['bg']};")

        # FYPA's Home tab: the collapsible Recent panel down the left edge.
        home = QWidget(self)
        row = QHBoxLayout(home)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self._recent_panel = RecentPanel(self, home)
        row.addWidget(self._recent_panel)
        row.addWidget(centre, 1)
        return home

    def _mode_card(self, title: str, text: str, buttons) -> QFrame:
        """One mode on the Home tab: a title, what it is for, its actions."""
        t = _T()
        card = QFrame()
        card.setObjectName("modeCard")
        card.setStyleSheet(
            f"QFrame#modeCard {{ background-color: {t['bg_alt']}; border: 1px solid "
            f"{t['border']}; border-radius: 8px; }}")
        card.setFixedWidth(330)
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 14, 16, 14)
        head = QLabel(f"<span style='font-size:13pt; font-weight:700; color:{t['fg_strong']};'>"
                      f"{title}</span>")
        head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(head)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setStyleSheet(f"color: {t['fg_label']}; border: none;")
        v.addWidget(body)
        row = QHBoxLayout()
        for label, tip, slot in buttons:
            b = QPushButton(label)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, s=slot, btn=b: s(btn))
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return card

    def _new_whatif_menu(self, button: QPushButton | None = None) -> None:
        from tysa.prelayout.templates import TEMPLATES
        menu = QMenu(self)
        for key, (label, desc, _fn) in TEMPLATES.items():
            a = menu.addAction(label)
            a.setToolTip(desc)
            a.setData(key)
        menu.setToolTipsVisible(True)
        pos = button.mapToGlobal(button.rect().bottomLeft()) if button is not None else \
            self.mapToGlobal(self.rect().center())
        chosen = menu.exec(pos)
        if chosen is not None:
            self.new_whatif(str(chosen.data()))

    def new_whatif(self, template: str) -> None:
        from tysa.viewer.prelayout.window import open_whatif_window
        self.main_window = open_whatif_window(template=template)
        self.close()

    def pick_whatif(self) -> None:
        from tysa.viewer.prelayout.window import FILE_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "Open What-if", "", FILE_FILTER)
        if path:
            self.open_design(Path(path))

    def _build_settings_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark", "Light"])
        self.theme_combo.setCurrentIndex(0 if current_theme_mode() == "dark" else 1)
        self.theme_combo.currentIndexChanged.connect(self._on_theme)
        f.addRow("Theme", self.theme_combo)
        return w

    def _on_theme(self, index: int) -> None:
        mode = "dark" if index == 0 else "light"
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_theme(app, mode)
        save_theme_mode(mode)
        # Rebuild the Home tab: its inline colours and the wordmark follow the theme.
        old = self.tabs.widget(0)
        self.tabs.removeTab(0)
        self.tabs.insertTab(0, self._build_home_tab(), "Home")
        if old is not None:
            old.deleteLater()
        self.tabs.setCurrentIndex(1)
        self._style_launcher_tabs()

    # --- opening -------------------------------------------------------------------

    def pick_design(self, clean: bool = False) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Design", "", DESIGN_FILTER)
        if path:
            self.open_design(Path(path), clean=clean)

    def open_design(self, path: Path, clean: bool = False) -> None:
        if path.suffix.lower() == ".whatif":
            from tysa.viewer.prelayout.window import open_whatif_window
            self.main_window = open_whatif_window(path)
            self.close()
            return
        from tysa.viewer.window import TysaWindow
        win = TysaWindow()
        win.show()
        win.open_design(path, clean=clean)
        self.main_window = win
        self.close()
