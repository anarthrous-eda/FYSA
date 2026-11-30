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
    QHBoxLayout,
    QLabel,
    QMainWindow,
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
        link = f"color:{t['accent']}; text-decoration:underline; font-weight:600;"
        text = QLabel(
            "<div style='text-align:center;'>"
            f"<h3 style='color:{t['fg']};'>Transmission-line Y-parameter Signal Analyser</h3>"
            f"<p style='color:{t['accent']};'>No design open.</p>"
            f"<p style='color:{t['fg_dim']};'>"
            f"<a href='open' style='{link}'>Open Design&hellip;</a> (Ctrl+O) to pick an "
            "Altium <code>.PrjPcb</code> / <code>.PcbDoc</code> or a KiCad "
            "<code>.kicad_pcb</code> / <code>.kicad_pro</code>,<br>"
            f"<a href='open-clean' style='{link}'>Open Design (Clean)&hellip;</a> "
            "(Ctrl+Shift+L) to read it again, without the caches.</p>"
            f"<p style='color:{t['fg_dim']}; font-size:smaller; font-style:italic;'>"
            "TYSA is a design-aid tool. Treat its results as guidance and "
            "validate against measurement.</p></div>")
        text.setTextFormat(Qt.TextFormat.RichText)
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                     | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        text.linkActivated.connect(lambda href: self.pick_design(clean=href == "open-clean"))
        lay.addWidget(text)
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
        from tysa.viewer.window import TysaWindow
        win = TysaWindow()
        win.show()
        win.open_design(path, clean=clean)
        self.main_window = win
        self.close()
