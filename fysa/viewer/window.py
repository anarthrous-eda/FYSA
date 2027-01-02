"""The FYSA main window: sidebar, board canvas and tabbed pages.

Laid out like FYPA's viewer (:mod:`fypa.viewer.window`): a sidebar with what
the board shows (physical layers, board features); on its right the
extended-net list, or what is selected (:mod:`fysa.viewer.trace_panel`); tabs for
the board, the nets table, the stackup, messages and settings. Opening a
design runs the import, extended nets and copper triangulation in a worker
thread, with FYPA's loading dialog over the window until it is done.

Every change the user makes (tags, pin roles, stackup edits, rules, variant)
is saved straight away to the project file beside the design
(:func:`fysa.project_file.save_beside`).

The board can be coloured by a result instead of by tag (the list at the
board's top left: impedance deviation, crosstalk, verdict;
:mod:`fysa.viewer.board_colours`), and the Checklist tab lists what the
design still needs (:mod:`fysa.viewer.checklist_tab`).

Hotkeys: Ctrl+O open, Home fit board, F zoom to the selected signal,
B show / hide the sidebar, A / V tag the selected signal aggressor / victim,
Esc clear the selection.
"""
from __future__ import annotations

import contextlib
import html
import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QItemSelectionModel, QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.viewer.title_bar import TitledWindow
from fysa.board import NET_SIGNAL, Board, load_board
from fysa.importers.design_source import ALTIUM, TOOL_NAMES, is_design_path
from fysa.importers.altium.variants import read_variants
from fysa.project_file import (
    PIN_DRIVER,
    PIN_RECEIVER,
    PROJECT_FILE_SUFFIX,
    TAG_AGGRESSOR,
    TAG_VICTIM,
    ProjectFile,
    design_of,
    is_default_project_path,
    is_setup_file,
    load_beside,
    project_path_for,
    save_copy,
    save_beside,
)
from fysa.signals import SignalRules, resolve_signals
from fysa.tags import ResolvedTags, Suggestion, suggest_aggressors, tag_xnet
from fysa.trace_props import net_segments, segment, segment_at
from fysa.units import parse_si_value
from fysa.viewer import board_colours as bc
from fysa.viewer import board_key as bk
from fysa.viewer import model
from fysa.viewer.board_scene import BoardScene, saved_look
from fysa.viewer.canvas import BoardCanvas, Marker, band_tris
from fysa.viewer.checklist_tab import ChecklistTab
from fysa.viewer.copper import BoardCopper, load_or_build_copper
from fysa.viewer.features import BoardFeatures, load_or_build_features
from fysa.viewer.panels import FeaturesPanel, LayersPanel, RealisticFeaturesPanel, style_list
from fysa.sim.eye_mask import MaskChoice
from fysa.sim.models import part_kind
from fysa.sim.settings import SimSettings
from fysa.viewer.driver_panel import make_driver
from fysa.viewer.models_panel import ModelsPanel
from fysa.viewer.viewer_icons import swatch
from fysa.viewer.fypa_copies.solve_progress import _SolveProgressUpdater
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.about import add_website_actions
from fysa.viewer.assets import apply_window_icon
from fysa.viewer.board_check_tab import BoardCheckTab
from fysa.viewer.coupling_tab import CouplingTab
from fysa.viewer.sim_setup_tab import SimSetupTab
from fysa.viewer.interfaces_tab import ALL_PAIRS, InterfacesTab
from fysa.viewer.sim_tabs import NoiseTab, SITab
from fysa.viewer.fypa_copies.tab_strip import GroupedTabWidget, TabGroup, TabStrip
from fysa.viewer.fypa_copies.widgets import SidebarToggleButton
from fysa.viewer.recent_panel import RecentDialog
from fysa.viewer.impedance_tab import ImpedanceTab
from fysa.viewer.report_dialog import generate_report
from fysa.viewer.whatif_tab import WhatIfTab
from fysa.viewer.fypa_copies.table_filter import TableColumnFilter
from fysa.viewer.fypa_copies.theme import (
    _T,
    current_colour_scheme,
    current_theme_mode,
)
from fysa.viewer.live_theme import add_theme_controls, switch_theme, sync_theme_controls, themed_style
from fysa.viewer.page_list import PagedTab
from fysa.viewer.plain_text import plain
from fysa.viewer.prefs import (
    add_recent_design,
    load_tag_colour,
    save_tag_colour,
    save_view_choice,
    save_view_option,
    view_option,
)
from fysa.viewer.progress_dialog import progress_dialog
from fysa.viewer.realistic import FINISHES, MASK_COLOURS, SILK_COLOURS
from fysa.viewer.run_button import RunButton, RunQueue, Step
from fysa.viewer.sections import add_section, show_section
from fysa.viewer.stackup_tab import StackupTab
from fysa.viewer.trace_panel import TracePanel
from fysa.viewer.update_ui import add_update_controls, update_session, update_settings_status
from fysa.xnets import (
    DEFAULT_MAX_SERIES_OHM,
    DEFAULT_MIN_SERIES_FARAD,
    ExtendedNet,
    XnetResult,
    XnetRules,
    build_extended_nets,
)

log = logging.getLogger(__name__)

#: Each tag's row in the board's key, in the key's order.
_TAG_KEYS = {TAG_AGGRESSOR: (bk.AGGRESSOR, "Aggressor"), TAG_VICTIM: (bk.VICTIM, "Victim")}

DESIGN_FILTER = ("Designs (*.PrjPcb *.PcbDoc *.kicad_pcb *.kicad_pro *.brd *.xml *.cvg *.fysa "
                 "*.tgz *.tar.gz *.zip matrix);;"
                 "Altium project or board (*.PrjPcb *.PcbDoc);;"
                 "KiCad board or project (*.kicad_pcb *.kicad_pro);;"
                 "Allegro board (*.brd);;"
                 "IPC-2581 file (*.xml *.cvg);;"
                 "ODB++ job: its archive, or matrix/matrix in its folder "
                 "(*.tgz *.tar.gz *.tar *.zip matrix);;"
                 "FYSA project (*.fysa *.tysa)")
TAG_LABEL = {TAG_AGGRESSOR: "Aggressor", TAG_VICTIM: "Victim", "": ""}
#: A layer whose copper covers more of the board than this is drawn faint.
POUR_FILL = 0.4
TAG_MARK = {TAG_AGGRESSOR: "▲ ", TAG_VICTIM: "◆ ", "": ""}


# --- loading in a worker thread ------------------------------------------------

class _Loaded:
    def __init__(self, board: Board, project: ProjectFile, copper: BoardCopper,
                 features=None) -> None:
        self.board = board
        self.project = project
        self.copper = copper
        self.features = features


class _LoadWorker(QObject):
    """Loads a design; its signals are what FYPA's progress dialog
    (:mod:`fysa.viewer.fypa_copies.solve_progress`) listens to."""

    stage_changed = Signal(str)
    substage_changed = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, path: Path, clean: bool, project_path: Path | None = None) -> None:
        super().__init__()
        self.path = path
        self.clean = clean
        self.project_path = project_path
        # Set by Cancel on the dialog. The steps can't be interrupted, so the
        # load runs on and its result is dropped.
        self.cancel = False

    def run(self) -> None:
        try:
            self.stage_changed.emit(f"Reading {self.path.name}…")
            project = (load_beside(self.path) if self.project_path is None
                       else ProjectFile.load(self.project_path))
            board = load_board(self.path, read_cache=not self.clean,
                               variant=project.variant)
            board.set_stackup_overrides(project.stackup_overrides)
            self.stage_changed.emit("Finding traces…")
            _ = board.traces
            from fysa.board import project_cache_dir
            copper = load_or_build_copper(board, project_cache_dir(self.path),
                                          read_cache=not self.clean,
                                          progress=self.stage_changed.emit)
            self.stage_changed.emit("Board features…")
            features = load_or_build_features(board, project_cache_dir(self.path),
                                              read_cache=not self.clean)
            self.done.emit(_Loaded(board, project, copper, features))
        except Exception as e:  # noqa: BLE001 - reported to the user
            log.exception("Loading %s failed", self.path)
            self.failed.emit(f"{type(e).__name__}: {e}")


#: Cancelled loads whose window closed before their current step ended.
_leftover_loads: set[tuple[QThread, _LoadWorker]] = set()


def _outlive_window(thread: QThread, worker: _LoadWorker) -> None:
    """Let a load run on without its window: Qt crashes the program when a
    running thread is deleted, with the window that owns it or on quitting."""
    worker.cancel = True
    entry = (thread, worker)
    _leftover_loads.add(entry)
    thread.setParent(None)
    thread.finished.connect(lambda: _leftover_loads.discard(entry))
    app = QApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(lambda: thread.wait() if entry in _leftover_loads else None)


def _swatch(colour: str, size: int = 12) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(colour))
    return QIcon(pm)


def _item(text: str, *, number: float | None = None, editable: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if number is not None:
        it.setData(Qt.ItemDataRole.UserRole, float(number))
    flags = it.flags()
    if editable:
        it.setFlags(flags | Qt.ItemFlag.ItemIsEditable)
    else:
        it.setFlags(flags & ~Qt.ItemFlag.ItemIsEditable)
    return it


class _BoardPage(QWidget):
    """The Board tab's page: says when its size changes."""

    resized = Signal()

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self.resized.emit()


class FysaWindow(TitledWindow):
    """The main window. ``open_design`` loads a design in the background;
    ``show_loaded`` puts a loaded design on screen (tests call it directly)."""

    # FYPA's sidebar widths (fypa/viewer/ui_build.py): drag-resizable between
    # MIN and MAX, with room kept for the always-on vertical scrollbar.
    _SIDEBAR_DEFAULT_W = 260
    _SIDEBAR_MIN_W = 180
    _SIDEBAR_MAX_W = 520
    _SIDEBAR_SCROLLBAR_W = 18
    # The Trace panel on the right of the board: as FYTA's editor panel, it
    # can be widened until the board view is at its smallest. Narrower than
    # MIN its buttons and graph are cut off.
    _TRACE_DEFAULT_W = 340
    _TRACE_MIN_W = 290

    loaded = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("FYSA")
        self.resize(1400, 900)
        self.design: Path | None = None
        self.board: Board | None = None
        self.project: ProjectFile | None = None
        self.copper: BoardCopper | None = None
        self.xnets: XnetResult | None = None
        self.tags: ResolvedTags | None = None
        self.suggestions: list[Suggestion] = []
        self.solve3d = None                           # the Solve in 3D window, once opened
        self.selected: str | None = None              # extended-net name
        #: Several signals selected at once (Ctrl+click, or several rows of a
        #: list); empty for a single selection, which is :attr:`selected`.
        self.selected_many: list[str] = []
        self.selected_net: str | None = None          # the clicked net itself
        self.selected_pin: model.PinHit | None = None
        #: Signals are being picked in the right panel's list, so it stays there.
        self._listing = False
        self.coupling_pair: tuple[str, str] | None = None
        #: The project file in use when it is not the one beside the design
        #: (File > Save Project As…, or a .fysa opened); None: beside it.
        self.project_path: Path | None = None
        self._pending_project_path: Path | None = None
        self._thread: QThread | None = None
        self._worker: _LoadWorker | None = None
        #: The loading dialog and what fills it in, while a design loads.
        self._load_dialog: QProgressDialog | None = None
        self._load_updater: _SolveProgressUpdater | None = None
        self._last_rows: list[model.NetRow] = []
        self.last_report: Path | None = None

        # Every log record goes to the Messages tab through the process-wide
        # buffer (fysa.log_buffer, as FYPA's), info and up.
        from fysa import log_buffer
        log_buffer.install()
        if logging.getLogger().level > logging.INFO or logging.getLogger().level == 0:
            logging.getLogger().setLevel(logging.INFO)

        self._build_menus()
        self._build_ui()
        from fysa.viewer.find_bar import FindBar
        self.find_bar = FindBar(self)
        self.view3d_act.toggled.connect(lambda _on: self.find_bar.sync())
        from fysa.viewer.view_cube import ViewCube
        self.view_cube = ViewCube(self)
        self.loaded.connect(self.view_cube.sync)
        self.view3d_act.toggled.connect(lambda _on: self.scene.update())
        from fysa.viewer.canvas_controls import CanvasControls
        self.canvas_controls = CanvasControls(self)
        self.loaded.connect(self.canvas_controls.sync)
        self.loaded.connect(lambda: self.turn_act.setEnabled(True))
        self._board_side = self.canvas.from_bottom
        self.canvas.viewChanged.connect(self._follow_board_side)
        self.tabs.currentChanged.connect(lambda _i: self._sync_find_act())
        self.loaded.connect(self._sync_find_act)
        self.loaded.connect(self.find_bar.refresh)
        self._install_hotkeys()
        self._show_empty_state()

    # ======================================================================
    # Construction
    # ======================================================================

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        act = QAction("&Open Design…", self)
        act.setShortcut(QKeySequence.StandardKey.Open)
        act.triggered.connect(self._on_open)
        m.addAction(act)
        act = QAction("Open &Recent…", self)
        act.setToolTip("Recent designs (the launcher's Recent list)")
        act.triggered.connect(self._on_open_recent)
        m.addAction(act)
        from fysa.viewer.example_open import choose_example
        act = QAction("Open &Example…", self)
        act.setToolTip("The examples that ship with FYSA: demos, and cases to check it against")
        act.triggered.connect(lambda: choose_example(self))
        m.addAction(act)
        self.reload_act = QAction("Re&load Design", self)
        self.reload_act.setToolTip("Read the design again, ignoring the extract cache")
        self.reload_act.triggered.connect(lambda: self._reload(clean=True))
        self.reload_act.setEnabled(False)
        m.addAction(self.reload_act)
        m.addSeparator()
        # Changes save as they are made; these choose where, and make copies.
        self.save_acts: list[QAction] = []
        for text, key, tip, slot in (
                ("&Save", QKeySequence.StandardKey.Save,
                 "Changes are saved as you make them; this saves now and says where",
                 self._on_save_now),
                ("Save Project &As…", QKeySequence("Ctrl+Shift+S"),
                 "Save the setup to a .fysa of your choosing and go on working in it (the "
                 "design stays where it is)", lambda: self._on_save_as(keep_working=False)),
                ("Save a Cop&y…", None,
                 "Save a copy of the setup to a .fysa of your choosing, and go on working in "
                 "this one", lambda: self._on_save_as(keep_working=True))):
            act = QAction(text, self)
            if key is not None:
                act.setShortcut(key)
            act.setToolTip(plain(tip))
            act.triggered.connect(slot)
            act.setEnabled(False)
            m.addAction(act)
            self.save_acts.append(act)
        m.addSeparator()
        act = QAction("Export &Settings…", self)
        act.setToolTip("Save FYSA's settings to a file, to use them on another computer or "
                       "share them with a team")
        act.triggered.connect(self._on_export_settings)
        m.addAction(act)
        act = QAction("&Import Settings…", self)
        act.setToolTip("Read FYSA's settings from a file exported by Export Settings; you see "
                       "what changes first")
        act.triggered.connect(self._on_import_settings)
        m.addAction(act)
        m.addSeparator()
        act = QAction("&Close Project", self)
        act.setShortcut(QKeySequence.StandardKey.Close)
        act.setToolTip("Close this design and go back to the launcher")
        act.triggered.connect(self._close_to_launcher)
        m.addAction(act)
        m.addSeparator()
        act = QAction("E&xit", self)
        act.setShortcut(QKeySequence.StandardKey.Quit)
        act.setToolTip("Quit FYSA (every window)")
        act.triggered.connect(self._quit_app)
        m.addAction(act)

        v = mb.addMenu("&View")
        act = QAction("&Fit Board", self)
        act.setShortcut("Home")
        act.triggered.connect(lambda: self.canvas.fit())
        v.addAction(act)
        act = QAction("Zoom to &Selected Signal", self)
        act.setShortcut("F")
        act.triggered.connect(self._zoom_to_selected)
        v.addAction(act)
        # Find: on the Board tab with a design open (_sync_find_act), so
        # Ctrl+F does nothing elsewhere.
        self.find_act = QAction("Fi&nd Part…", self)
        self.find_act.setShortcut(QKeySequence.StandardKey.Find)
        self.find_act.setToolTip("Find a part on the board by its designator or part number; "
                                 "its signals are selected and a ring marks it")
        self.find_act.triggered.connect(lambda: self.find_bar.open())
        self.find_act.setEnabled(False)
        v.addAction(self.find_act)
        self.view3d_act = QAction("&3D View", self)
        self.view3d_act.setCheckable(True)
        self.view3d_act.setToolTip("Show the layers stacked in 3D (keys 2 / 3; 0 resets)")
        self.view3d_act.toggled.connect(
            lambda on: self.canvas.set_view_mode("3d" if on else "2d"))
        v.addAction(self.view3d_act)
        self.ortho_act = QAction("&Orthographic 3D", self)
        self.ortho_act.setCheckable(True)
        self.ortho_act.setChecked(view_option("ortho"))
        self.ortho_act.setToolTip("Draw 3D without perspective: sizes don't shrink with "
                                  "distance, and side views are true elevations")
        self.ortho_act.toggled.connect(self._on_ortho)
        v.addAction(self.ortho_act)
        self.realistic_act = QAction("&Realistic Board", self)
        self.realistic_act.setCheckable(True)
        self.realistic_act.setChecked(view_option("realistic"))
        self.realistic_act.setShortcut("R")
        self.realistic_act.setToolTip("Draw the board as it is made: solder mask, bare copper in "
                                      "its finish, silkscreen and holes. Results are drawn on "
                                      "the layers")
        self.realistic_act.toggled.connect(self._on_realistic)
        v.addAction(self.realistic_act)
        self.bodies_act = QAction("&Part Bodies in 3D", self)
        self.bodies_act.setCheckable(True)
        self.bodies_act.setChecked(view_option("bodies", True))
        self.bodies_act.setShortcut("Shift+Z")
        self.bodies_act.setToolTip("Stand the parts on the board in 3D: their 3D models where "
                                   "the design has them, their outlines where it does not")
        self.bodies_act.toggled.connect(self._on_bodies)
        v.addAction(self.bodies_act)
        act = QAction("&Reset 3D View", self)
        act.setShortcut("0")
        act.triggered.connect(lambda: self.canvas.reset_3d_view()
                              if self.canvas.mode == "3d" else None)
        v.addAction(act)
        self.turn_act = QAction("Turn Board &Over", self)
        self.turn_act.setToolTip("Look at the board from the other side, in 2D or 3D")
        self.turn_act.triggered.connect(self.flip_board)
        self.turn_act.setEnabled(False)
        v.addAction(self.turn_act)
        from fysa.viewer.prefs import load_show_scale_bar
        self.scale_bar_act = QAction("Scale &Bar", self)
        self.scale_bar_act.setCheckable(True)
        self.scale_bar_act.setChecked(load_show_scale_bar())
        self.scale_bar_act.setToolTip("Show the scale at the bottom of the 2D board view")
        self.scale_bar_act.toggled.connect(self._on_scale_bar)
        v.addAction(self.scale_bar_act)
        self.board_origin_act = QAction("Board Ori&gin (0, 0)", self)
        self.board_origin_act.setCheckable(True)
        self.board_origin_act.setChecked(view_option("board_origin"))
        self.board_origin_act.setToolTip("Mark the board's origin (0 mm, 0 mm), which every "
                                         "position is measured from")
        self.board_origin_act.toggled.connect(self._on_board_origin)
        v.addAction(self.board_origin_act)
        self.tooltip_act = QAction("Cursor &Tooltip", self)
        self.tooltip_act.setCheckable(True)
        self.tooltip_act.setChecked(True)
        self.tooltip_act.setShortcut("T")
        self.tooltip_act.setToolTip("Show what is under the cursor on the board")
        v.addAction(self.tooltip_act)
        act = QAction("Show / Hide &Sidebar", self)
        act.setShortcut("B")
        act.triggered.connect(self._toggle_sidebar)
        v.addAction(act)
        act = QAction("Show / Hide Signal &Panel", self)
        act.setShortcut("P")
        act.setToolTip("The panel on the right of the board: every signal, or what is selected "
                       "and its properties")
        act.triggered.connect(self._toggle_trace_panel)
        v.addAction(act)

        s = mb.addMenu("&Signals")
        act = QAction("&Suggest Aggressors…", self)
        act.triggered.connect(self._on_suggest)
        s.addAction(act)
        act = QAction("&Clear All Tags", self)
        act.triggered.connect(self._on_clear_tags)
        s.addAction(act)
        s.addSeparator()
        act = self.create_whatif_action = QAction("Open in SI &Lab…", self)
        act.setShortcut("Ctrl+Shift+W")
        act.setToolTip("Send selected signals, pairs or trace segments to SI Lab")
        act.triggered.connect(self.send_to_whatif)
        s.addAction(act)

        sim = mb.addMenu("Si&mulate")
        self.transient_act = QAction("&Transient Simulator…", self)
        self.transient_act.setShortcut("Ctrl+Shift+T")
        self.transient_act.triggered.connect(self.open_transient)
        sim.addAction(self.transient_act)
        self.solve3d_act = QAction("Solve in &3D…", self)
        self.solve3d_act.setToolTip("Solve a via, a plane crossing or a footprint of the selected "
                                    "signal with a 3D field solver")
        self.solve3d_act.triggered.connect(self.open_solve3d)
        self.solve3d_act.setEnabled(False)
        sim.addAction(self.solve3d_act)

        r = mb.addMenu("&Reports")
        self.report_act = QAction("&Generate Report…", self)
        self.report_act.setToolTip("Write an HTML or PDF design report")
        self.report_act.triggered.connect(lambda: generate_report(self))
        self.report_act.setEnabled(False)
        r.addAction(self.report_act)

        h = mb.addMenu("&Help")
        act = QAction("FYSA &Help", self)
        act.setShortcut("F1")
        act.triggered.connect(lambda: self.tabs.setCurrentWidget(self.help_tab))
        h.addAction(act)
        h.addSeparator()
        add_website_actions(h, self)
        act = QAction("Check for &Updates…", self)
        act.setToolTip("See whether a newer version of FYSA is available")
        act.triggered.connect(lambda: update_session().check_now(self))
        h.addAction(act)
        act = QAction("&About FYSA", self)
        act.triggered.connect(self._on_about)
        h.addAction(act)

    def _on_open_recent(self) -> None:
        RecentDialog(self).exec()

    def _build_ui(self) -> None:
        # FYPA's shell: the grouped tab strip across the window, the pages
        # under it; the Board page holds the side panel, its collapse /
        # resize handle and the canvas.
        shell = QWidget(self)
        shell_lay = QVBoxLayout(shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)
        self.tabs = GroupedTabWidget(shell)
        self._tab_strip = TabStrip(self.tabs, shell)
        self.tabs.strip = self._tab_strip
        shell_lay.addWidget(self._tab_strip)
        shell_lay.addWidget(self.tabs, 1)
        self.setCentralWidget(shell)

        from fysa.viewer.design_watch import DesignWatch
        self.design_watch = DesignWatch(self, lambda: self._reload(clean=False))
        self.canvas = BoardCanvas()
        # Toasts stack from the board view's corner (clear of the readout strip
        # under it) while it shows; FYPA's toast bar looks for this name.
        self._gl_viewer = self.canvas
        self.canvas.show_scale_bar = self.scale_bar_act.isChecked()
        self.canvas.show_board_origin = self.board_origin_act.isChecked()
        self.canvas.set_projection("orthographic" if self.ortho_act.isChecked()
                                   else "perspective")
        self.canvas.clicked.connect(self._on_canvas_click)
        self.canvas.boxSelected.connect(self._on_canvas_box)
        self.canvas.contextRequested.connect(self._board_context)
        self.canvas.keyClicked.connect(self._refresh_canvas)
        self.canvas.hovered.connect(self._on_canvas_hover)
        # 3Dconnexion SpaceMouse (FYPA's controller): active while this window
        # is; logs once and does nothing without 3DxWare / spacenavd.
        try:
            from fysa.viewer.fypa_copies.spacemouse_nav import SpaceMouseController
            self.spacemouse = SpaceMouseController(self.canvas, on_fit=self.canvas.fit,
                                                   parent=self)
        except Exception as e:  # noqa: BLE001 - optional hardware
            log.info("SpaceMouse: not started (%s)", e)
            self.spacemouse = None

        self.scene = BoardScene(self)
        self.board_page = _BoardPage()
        outer = QHBoxLayout(self.board_page)
        outer.setContentsMargins(8, 8, 8, 8)
        side_widget = self._build_sidebar()
        side_widget.setFixedWidth(self._SIDEBAR_DEFAULT_W)
        self._sidebar_widget = side_widget
        self._sidebar_requested_w = self._SIDEBAR_DEFAULT_W
        self.sidebar = QScrollArea()
        self.sidebar.setWidget(side_widget)
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.sidebar.setFixedWidth(self._SIDEBAR_DEFAULT_W + self._SIDEBAR_SCROLLBAR_W)
        themed_style(self.sidebar, lambda t: f"QScrollArea {{ background-color: {t['bg']}; }}")
        outer.addWidget(self.sidebar)
        self._sidebar_toggle_btn = SidebarToggleButton()
        self._sidebar_toggle_btn.setToolTip(
            "Drag to resize the side panel · Click to collapse / expand (B)")
        self._sidebar_toggle_btn.clicked.connect(self._toggle_sidebar)
        self._sidebar_toggle_btn.pressed.connect(
            lambda: setattr(self, "_sidebar_drag_start_w", self._sidebar_requested_w))
        self._sidebar_toggle_btn.resizedBy.connect(self._on_sidebar_resized_by)
        outer.addWidget(self._sidebar_toggle_btn)
        # The board, and under it the cursor readout strip (FYPA's probe
        # label): messages show as toasts, so there is no status bar to
        # hold it.
        plot = QWidget()
        plot_lay = QVBoxLayout(plot)
        plot_lay.setContentsMargins(0, 0, 0, 0)
        plot_lay.setSpacing(0)
        plot_lay.addWidget(self.canvas, 1)
        self.pos_label = QLabel("Hover the board to read the position and net")
        themed_style(self.pos_label, lambda t: (
            f"QLabel {{ font-family: Consolas, monospace; padding: 6px 10px;"
            f" color: {t['fg']}; background-color: {t['bg']};"
            f" border-top: 1px solid {t['border']}; }}"))
        # A long readout must not set the board's minimum width.
        self.pos_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                     QSizePolicy.Policy.Preferred)
        plot_lay.addWidget(self.pos_label)
        outer.addWidget(plot, 1)
        self._trace_toggle_btn = SidebarToggleButton(mirrored=True)
        self._trace_toggle_btn.setToolTip(
            "Drag to resize the signal panel · Click to collapse / expand (P)")
        self._trace_toggle_btn.clicked.connect(self._toggle_trace_panel)
        self._trace_toggle_btn.pressed.connect(
            lambda: setattr(self, "_trace_drag_start_w", self.trace_panel.width()))
        self._trace_toggle_btn.resizedBy.connect(self._on_trace_panel_resized_by)
        outer.addWidget(self._trace_toggle_btn)
        self.trace_panel = TracePanel(notify=lambda m: self.statusBar().showMessage(m, 6000))
        self._trace_requested_w = self._TRACE_DEFAULT_W
        self.trace_panel.set_panel_width(self._TRACE_DEFAULT_W, self._TRACE_MIN_W)
        self.trace_panel.leftEdgeResized.connect(self._on_trace_panel_resized)
        self.board_page.resized.connect(self._fit_trace_panel)
        self.trace_panel.add_board_controls(self._build_signals_page(),
                                            self._build_selection_body())
        self.trace_panel.backRequested.connect(self._on_all_signals)
        self.trace_panel.stepRequested.connect(self._step_signal)
        shown = view_option("signal_panel", True)
        self.trace_panel.setVisible(shown)
        self._trace_toggle_btn.setCollapsed(not shown)
        self.trace_panel.picked.connect(self._on_segments_picked)
        self.trace_panel.probe.connect(self._on_trace_probe)
        self.trace_panel.pairShown.connect(self._on_pair_shown)
        self.trace_panel.openImpedance.connect(self._on_open_impedance)
        self.trace_panel.sidesToggled.connect(self._on_side_copper)
        self.trace_panel.whatif_btn.clicked.connect(self.create_whatif_action.trigger)
        outer.addWidget(self.trace_panel)

        self._tab_board = self.tabs.addTab(self.board_page, "Board")
        self.checklist = ChecklistTab(self)
        self.checklist.goTo.connect(self._go_to_tab)
        self.checklist.dismissedChanged.connect(self._save_project)
        self.checklist.counted.connect(self._on_checklist_count)
        self._tab_checklist = self.tabs.addTab(self.checklist, "Checklist")
        self.stackup_tab = StackupTab(self, lambda m: self.statusBar().showMessage(m, 6000))
        self.stackup_tab.edited.connect(self._apply_stackup)
        self._tab_stackup = self.tabs.addTab(self.stackup_tab, "Stackup")
        self.sim_setup = SimSetupTab(self)
        self._tab_simsetup = self.tabs.addTab(self.sim_setup, "Simulation")
        self.whatif_tab = WhatIfTab(
            self, on_change=self._on_whatifs_changed,
            notify=lambda m: self.statusBar().showMessage(m, 6000),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "")
        self.whatif_tab.showOnBoard.connect(self._show_scenario)
        self.whatif_tab.makeBase.connect(self._apply_stackup)
        self._tab_whatif = self.tabs.addTab(self.whatif_tab, "Scenarios")
        self.check_tab = BoardCheckTab(
            self, notify=lambda m: self.statusBar().showMessage(m, 6000),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "")
        self.check_tab.findingPicked.connect(self._on_finding)
        self.check_tab.setupChanged.connect(self._save_project)
        self.check_tab.findings.table.cellDoubleClicked.connect(
            lambda _r, _c: self.tabs.setCurrentWidget(self.board_page))
        self._tab_check = self.tabs.addTab(self.check_tab, "Board check")
        self.imp_tab = ImpedanceTab(
            notify=lambda m: self.statusBar().showMessage(m, 6000),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "")
        self.imp_tab.netPicked.connect(self._on_impedance_pick)
        self.imp_tab.targetsChanged.connect(self._on_targets_changed)
        self.imp_tab.probe.connect(self._on_probe)
        self._tab_impedance = self.tabs.addTab(self.imp_tab, "Impedance")
        self.coupling_tab = CouplingTab(
            self, notify=lambda m: self.statusBar().showMessage(m, 6000),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "")
        self.coupling_tab.pairPicked.connect(self._on_coupling_pair)
        self.coupling_tab.pairs.cellDoubleClicked.connect(
            lambda _r, _c: self.tabs.setCurrentWidget(self.board_page))
        self._tab_coupling = self.tabs.addTab(self.coupling_tab, "Coupling")
        notify = self.statusBar().showMessage
        tab_args = (lambda m: notify(m, 6000),
                    lambda: self.design.stem if self.design else "design",
                    lambda: str(self.design.parent) if self.design else "")
        self.noise_tab = NoiseTab(self, *tab_args)
        self.noise_tab.pairPicked.connect(self._on_coupling_pair)
        self._tab_noise = self.tabs.addTab(self.noise_tab, "Noise")
        self.si_tab = SITab(self, *tab_args)
        self.si_tab.netPicked.connect(self._on_impedance_pick)
        self.si_tab.maskChanged.connect(self._on_mask)
        self._tab_si = self.tabs.addTab(self.si_tab, "Signal Integrity")
        self.interfaces_tab = InterfacesTab(self, *tab_args)
        self.channel_tab = self.interfaces_tab.pages[ALL_PAIRS]
        self.channel_tab.maskChanged.connect(self._on_mask)
        self.interfaces_tab.netPicked.connect(self._on_impedance_pick)
        self.interfaces_tab.setupChanged.connect(self._on_interface_setup)
        self._tab_interfaces = self.tabs.addTab(self.interfaces_tab, "Interfaces")
        from fysa.viewer.messages_tab import MessagesTab
        self.messages = MessagesTab(
            self, live=True, notify=lambda m: self.statusBar().showMessage(m, 6000),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "")
        self._tab_messages = self.tabs.addTab(self.messages, "Messages")
        self._tab_settings = self.tabs.addTab(self._build_settings_tab(), "Settings")
        from fysa.viewer.help_tab import HelpTab
        self.help_tab = HelpTab()
        self._tab_help = self.tabs.addTab(self.help_tab, "Help")
        self._results_state: dict[int, str] = {}     # tab -> "" (current) | "stale"
        self._tab_strip.rebuild([
            # The Board is where signals are tagged (setup) and where results
            # are drawn: its bracket shades from setup into the results tone.
            TabGroup([self._tab_board], caption="VIEWS", key="views", tone="accent",
                     tone_end="dim"),
            TabGroup([self._tab_checklist, self._tab_stackup, self._tab_simsetup],
                     caption="SETUP", key="setup", tone="accent"),
            TabGroup([self._tab_whatif, self._tab_check, self._tab_impedance,
                      self._tab_coupling, self._tab_noise, self._tab_si, self._tab_interfaces],
                     caption="RESULTS", key="results", tone="dim"),
            TabGroup([self._tab_messages, self._tab_settings, self._tab_help], caption="APP", key="app",
                     tone="neutral"),
        ])
        self.check_tab.computed.connect(lambda: self._mark_result(self._tab_check))
        self.imp_tab.computed.connect(lambda: self._mark_result(self._tab_impedance))
        self.coupling_tab.computed.connect(lambda: self._mark_result(self._tab_coupling))
        self.whatif_tab.computed.connect(lambda: self._mark_result(self._tab_whatif))
        self.noise_tab.computed.connect(lambda: self._mark_result(self._tab_noise))
        self.si_tab.computed.connect(lambda: self._mark_result(self._tab_si))
        self.interfaces_tab.computed.connect(self._on_interfaces)
        # A fresh result repaints the board when a colour mode shows it.
        for tab in (self.imp_tab, self.coupling_tab, self.noise_tab, self.si_tab,
                    self.interfaces_tab):
            tab.computed.connect(self._refresh_canvas)
        self.whatif_tab.resultsChanged.connect(self._on_scenario_shown)
        self.run_btn = RunButton()
        self.run_btn.runRequested.connect(self.run_analyses)
        self._tab_strip.set_corner_widget(self.run_btn)
        self._run_queue = RunQueue(self)
        self._run_queue.stepStarted.connect(self._on_run_step)
        self._run_queue.finished.connect(self._on_run_finished)
        self._refresh_tab_strip_state()
        self._checklist_timer = QTimer(self)
        self._checklist_timer.setSingleShot(True)
        self._checklist_timer.setInterval(150)
        self._checklist_timer.timeout.connect(self.checklist.refresh)

        self._view_save_timer = QTimer(self)
        self._view_save_timer.setSingleShot(True)
        self._view_save_timer.setInterval(800)
        self._view_save_timer.timeout.connect(self._save_project)
        self.features: BoardFeatures | None = None
        # Cursor tooltip: shown once the cursor rests (as FYPA's T toggle).
        self._hover_xy: tuple[float, float] | None = None
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(250)
        self._hover_timer.timeout.connect(self._show_hover_tip)

    def _build_sidebar(self) -> QWidget:
        """The Board tab's side panel, laid out and styled as FYPA's: bold
        section titles, bordered lists with alternating rows."""
        w = QWidget()
        side = QVBoxLayout(w)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(6)

        self.layers_panel = LayersPanel()
        self.layers_panel.changed.connect(self._on_layers_changed)
        self.layers_panel.activeChanged.connect(self._on_active_layer)

        self.layers_section = add_section(
            side, "layers", "Physical layers", "stack",
            "Copper per layer. The eye shows or hides the layer's copper "
            "(Shift+click: only this layer; again: the rest). Click a row to make "
            "that layer the active one - drawn on top and picked first. The "
            "transparency and wire-mesh / solid buttons style the layer; the All "
            "layers row sets every layer at once. On the realistic board only the eyes "
            "count: hide the solder mask and an outer layer to see the next one down.",
            self.layers_panel)

        side.addSpacing(8)
        self.features_panel = FeaturesPanel()
        self.features_panel.changed.connect(self._on_features_changed)
        self.realistic_panel = RealisticFeaturesPanel()
        self.realistic_panel.changed.connect(self._on_features_changed)
        self.realistic_panel.hide()
        features = QWidget()
        lay = QVBoxLayout(features)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.features_panel)
        lay.addWidget(self.realistic_panel)
        self.via_span_box = QCheckBox("Show via span")
        self.via_span_box.setChecked(view_option("via_spans"))
        self.via_span_box.setToolTip(
            "Write each via's copper layers in its hole, counted from the top: 1:8 is layer 1 "
            "to layer 8, 1:2 a blind via or microvia, 3:4 a buried one. Two that meet on the "
            "layer in view are written one above the other. Zoom in until the holes are large enough to read.")
        self.via_span_box.toggled.connect(self._on_via_spans)
        self.canvas.show_via_spans = self.via_span_box.isChecked()
        self.canvas.realistic_styles = self.realistic_panel.styles
        lay.addWidget(self.via_span_box)
        self.show_tags_box = QCheckBox("Show tags on board")
        self.show_tags_box.setChecked(True)
        self.show_tags_box.toggled.connect(self._refresh_canvas)
        lay.addWidget(self.show_tags_box)

        self.features_section = add_section(
            side, "features", "Board Features", "pins",
            "Non-copper overlays. Each row has two eyes - show on the selected and "
            "tagged signals only (left) or show everywhere (right) - a colour swatch "
            "that opens a picker, transparency, and a wire-mesh / solid fill toggle "
            "on the right. Overlay, pads, components and designators can be split "
            "into separate Top / Bottom rows with the split button. The realistic board "
            "has rows of its own; its copper can be bare, match the pads or take a colour "
            "of your own (click its swatch).",
            features)
        side.addSpacing(8)
        self.models_panel = ModelsPanel()
        self.models_panel.itemChanged.connect(lambda *_: self.scene.update())
        self.model_colours_box = QCheckBox("Model colours")
        self.model_colours_box.setChecked(view_option("model_colours", True))
        self.model_colours_box.setToolTip("Draw the parts' 3D models in the colours their files "
                                          "give them; off, in plain grey")
        self.model_colours_box.toggled.connect(self._on_model_colours)
        self.models_body = QWidget()
        lay = QVBoxLayout(self.models_body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.model_colours_box)
        lay.addWidget(self.models_panel)
        self.models_section = add_section(
            side, "models", "3D models", "cube",
            "The parts standing on the board in 3D. Untick a part, or a side, to hide it. A "
            "part whose 3D model was not found is drawn as its outline and marked so.",
            self.models_body)
        show_section(self.models_section, self.models_body, False)

        # Never shown: it holds the choice of the list over the board
        # (fysa.viewer.canvas_controls).
        self.colour_combo = QComboBox(self)
        self.colour_combo.hide()
        for key, label in bc.MODES:
            self.colour_combo.addItem(label, key)
        self.colour_combo.currentIndexChanged.connect(self._follow_realistic)
        self.colour_combo.currentIndexChanged.connect(self._refresh_canvas)

        #: The tooltip of the list over the board.
        self.colour_by_help = (
            "What the copper's colours mean. Tags and selection: aggressors, victims and "
            "what you picked. Impedance deviation: every stretch of trace against its net's "
            "target (run Impedance first). Crosstalk: each victim's worst coupled pair (run Coupling "
            "first). Verdict: the worst status any analysis gave each net. The legend on "
            "the board names every colour. Copper: the plain board in its Physical layers "
            "colours, without tags or results. A dashed yellow outline marks selected copper.")

        # Takes the spare height, so each title stays with its section as the
        # window is resized.
        side.addStretch(1)
        return w

    def _build_signals_page(self) -> QWidget:
        """Every signal: the right panel while nothing is selected."""
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        self.net_filter = QLineEdit()
        self.net_filter.setPlaceholderText("Filter by net name…")
        self.net_filter.setClearButtonEnabled(True)
        self.net_filter.textChanged.connect(self._fill_signal_list)
        lay.addWidget(self.net_filter)
        self.only_tagged = QCheckBox("Tagged only")
        self.only_tagged.toggled.connect(self._fill_signal_list)
        lay.addWidget(self.only_tagged)
        self.signal_list = QListWidget()
        style_list(self.signal_list)
        self.signal_list.setMinimumHeight(120)
        self.signal_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.signal_list.itemSelectionChanged.connect(self._on_signal_list_pick)
        self.signal_list.itemClicked.connect(self._on_signal_list_click)
        self.signal_list.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.signal_list.addAction(self.create_whatif_action)
        self.signal_list.addAction(self.transient_act)
        lay.addWidget(self.signal_list, 1)
        return body

    def _build_selection_body(self) -> QWidget:
        """What is selected, its tag buttons, and driver / receiver for a pin."""
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        self.sel_label = QLabel()
        self.sel_label.setWordWrap(True)
        self.sel_label.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.sel_label)
        self.tag_row = QWidget()
        row = QHBoxLayout(self.tag_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.btn_aggr = QPushButton("Aggressor")
        self.btn_aggr.setToolTip("Tag the selected signal as an aggressor (A)")
        self.btn_aggr.clicked.connect(lambda: self.tag_selected(TAG_AGGRESSOR))
        self.btn_vict = QPushButton("Victim")
        self.btn_vict.setToolTip("Tag the selected signal as a victim (V)")
        self.btn_vict.clicked.connect(lambda: self.tag_selected(TAG_VICTIM))
        self.btn_untag = QPushButton("Clear")
        self.btn_untag.setToolTip("Remove the selected signal's tag")
        self.btn_untag.clicked.connect(lambda: self.tag_selected(None))
        for b in (self.btn_aggr, self.btn_vict, self.btn_untag):
            row.addWidget(b)
        lay.addWidget(self.tag_row)
        self.pin_box = QWidget()                 # with a pad selected only
        col = QVBoxLayout(self.pin_box)
        col.setContentsMargins(0, 0, 0, 0)
        self.pin_label = QLabel("")
        self.pin_label.setWordWrap(True)
        col.addWidget(self.pin_label)
        row = QHBoxLayout()
        self.btn_drv = QPushButton("Driver")
        self.btn_drv.setToolTip("Mark the selected pin as driving the signal (purple "
                                "triangle), and open its settings in Simulation > Drivers and "
                                "receivers")
        self.btn_drv.clicked.connect(lambda: self.set_selected_pin_role(PIN_DRIVER))
        self.btn_rcv = QPushButton("Receiver")
        self.btn_rcv.setToolTip("Mark the selected pin as receiving the signal (yellow "
                                "triangle), and open its settings in Simulation > Drivers and "
                                "receivers")
        self.btn_rcv.clicked.connect(lambda: self.set_selected_pin_role(PIN_RECEIVER))
        self.btn_pin_clear = QPushButton("Clear")
        self.btn_pin_clear.setToolTip("Remove the selected pin's mark. Its settings are kept.")
        self.btn_pin_clear.clicked.connect(lambda: self.set_selected_pin_role(None))
        for b in (self.btn_drv, self.btn_rcv, self.btn_pin_clear):
            row.addWidget(b)
        col.addLayout(row)
        lay.addWidget(self.pin_box)
        self._set_selection_enabled(False)
        return body

    # --- side panel collapse / resize (FYPA's) ------------------------------------

    def _toggle_sidebar(self) -> None:
        was_visible = self.sidebar.isVisible()
        self.sidebar.setVisible(not was_visible)
        self._sidebar_toggle_btn.setCollapsed(was_visible)
        self._fit_trace_panel()

    def _on_sidebar_resized_by(self, delta_px: int) -> None:
        start = getattr(self, "_sidebar_drag_start_w", self._SIDEBAR_DEFAULT_W)
        w = max(self._SIDEBAR_MIN_W, min(self._SIDEBAR_MAX_W, start + int(delta_px)))
        self._sidebar_requested_w = w
        self._sidebar_widget.setFixedWidth(w)
        self.sidebar.setFixedWidth(w + self._SIDEBAR_SCROLLBAR_W)
        self._fit_trace_panel()

    # --- the Trace panel (fysa.viewer.trace_panel) ----------------------------------

    def _toggle_trace_panel(self) -> None:
        """The user's own choice, so it is kept: folded away, a click on a
        trace no longer opens it."""
        on = not self.trace_panel.isVisible()
        save_view_option("signal_panel", on)
        self._set_trace_panel(on)

    def _set_trace_panel(self, on: bool, at_x: float | None = None) -> None:
        """Show or fold the panel, without the board moving under the cursor
        in 2D. *at_x* (mm) is kept in view: the trace just clicked."""
        if on == self.trace_panel.isVisible():
            return
        c = self.canvas
        x = at_x if at_x is not None else c.cx
        px = c.world_to_screen(x, c.cy)[0] if c.mode == "2d" else 0.0
        self.trace_panel.setVisible(on)
        self._trace_toggle_btn.setCollapsed(not on)
        lay = self.board_page.layout()
        if lay is None or c.mode != "2d":
            return
        lay.activate()
        px = min(px, c.width() - 40.0)
        c.cx = x - (px - c.width() * 0.5) * c.mpp * c._x_direction
        c.view_changed()

    def _on_trace_panel_resized_by(self, delta_px: int) -> None:
        start = getattr(self, "_trace_drag_start_w", self._TRACE_DEFAULT_W)
        self._on_trace_panel_resized(start - int(delta_px))

    def _on_trace_panel_resized(self, proposed: int) -> None:
        """A dragged panel width, from the handle or the panel's own edge."""
        self._trace_requested_w = max(self._TRACE_MIN_W,
                                      min(int(proposed), self._trace_panel_room()))
        self._fit_trace_panel()

    def _trace_panel_room(self) -> int:
        """The widest the panel can be with the board view at its smallest."""
        lay = self.board_page.layout()
        if lay is None:
            return self._TRACE_MIN_W
        m = lay.contentsMargins()
        beside = [w for w in (self.sidebar, self._sidebar_toggle_btn, self._trace_toggle_btn)
                  if not w.isHidden()]
        used = (m.left() + m.right() + sum(w.width() for w in beside)
                + lay.spacing() * (len(beside) + 1))
        return max(self._TRACE_MIN_W,
                   self.board_page.width() - used - self.canvas.minimumWidth())

    def _fit_trace_panel(self) -> None:
        """The width asked for, or what there is room for: a panel narrowed
        with the window gets its width back with it."""
        self.trace_panel.set_panel_width(
            min(self._trace_requested_w, self._trace_panel_room()), self._TRACE_MIN_W)

    def _show_trace(self, x: ExtendedNet | None, net: str | None) -> None:
        """The selection's trace in the panel: *net*, else the net of the
        extended net *x* with the most trace."""
        board = self.board
        if board is None:
            return
        if net is None and x is not None:
            length = dict.fromkeys(x.nets, 0.0)
            for (name, _lid), runs in board.traces.items():
                if name in length:
                    length[name] += sum(t.length_mm for t in runs)
            net = max(length, key=length.__getitem__, default=None)
        if net and board.net_role(net) != NET_SIGNAL:
            self.trace_panel.show_supply(net)
        else:
            self.trace_panel.show_net(net or None, list(x.nets) if x is not None else None)

    def _open_trace_panel(self, at_x: float) -> None:
        if view_option("signal_panel", True):
            self._set_trace_panel(True, at_x)

    def _on_segments_picked(self, segs: list) -> None:
        tris: dict[int, list[np.ndarray]] = {}
        if self.board is not None:
            for r in segs:
                s = segment(self.board, r)
                tris.setdefault(r.layer_id, []).append(
                    band_tris([(p.x, p.y) for p in s.points()], s.width_mm))
        self.canvas.segment_tris = {lid: np.concatenate(v) for lid, v in tris.items()}
        self.canvas.update()

    def _on_trace_probe(self, x: float, y: float) -> None:
        self._on_probe(x, y, -1)

    def _on_open_impedance(self, net: str) -> None:
        self._go_to_tab("Impedance")
        self.imp_tab.open_path(net)

    # --- tab strip state (FYPA's RESULTS caption and marks) --------------------------

    def _mark_result(self, tab: int) -> None:
        """An analysis tab has just been computed for the current setup."""
        self._results_state[tab] = ""
        self._refresh_tab_strip_state()

    def _on_interfaces(self) -> None:
        """A page of the Interfaces tab has run. The tab holds several results,
        so it says itself whether they are all there and current."""
        state = self.interfaces_tab.state()
        if state is None:
            self._results_state.pop(self._tab_interfaces, None)
        else:
            self._results_state[self._tab_interfaces] = state
        self.check_tab.pages_changed()
        self._refresh_tab_strip_state()

    def _on_interface_setup(self) -> None:
        self._save_project()
        self._queue_checklist()

    def _mark_results_stale(self) -> None:
        """The setup changed: results already shown pre-date it."""
        self.interfaces_tab.mark_stale()
        for k in self._results_state:
            self._results_state[k] = "stale"
        self._refresh_tab_strip_state()
        self._queue_checklist()
        # Once the change that called this is in the project.
        QTimer.singleShot(0, self, self.whatif_tab.refresh)
        QTimer.singleShot(0, self, self.trace_panel.refresh)

    def current_result(self, tab):
        """An analysis tab's result, or None when it has none or the setup
        has changed since: for a report, which runs what is missing."""
        stale = tab.stale if tab in self.interfaces_tab.pages.values() else (
            self._results_state.get(self.tabs.indexOf(tab)) == "stale")
        return None if stale else tab.result

    def open_transient(self):
        from fysa.viewer.transient_dialog import TransientDialog
        dialog = TransientDialog(self, board_mode=True)
        dialog.open()
        return dialog

    def open_solve3d(self):
        """The Solve in 3D window, on the selected signal."""
        if self.board is None or self.project is None:
            return None
        if self.solve3d is None:
            from fysa.viewer.solve3d_dialog import Solve3DDialog
            self.solve3d = Solve3DDialog(self)
            self.solve3d.resultsChanged.connect(self._mark_results_stale)
        if self.selection_names():
            self.solve3d.use_selection()
        self.solve3d.show()
        self.solve3d.raise_()
        return self.solve3d

    # --- the Run button --------------------------------------------------------------

    def _run_steps(self) -> list[tuple[int, Step]]:
        """Every analysis of the design as it is: (its tab, how to run it).
        Scenarios are run from their own tab."""
        imp, coup = self.imp_tab, self.coupling_tab
        out = [(self._tab_impedance, Step("Impedance", imp.compute, lambda: imp.busy)),
               (self._tab_coupling, Step("Coupling", coup.run, lambda: coup.busy)),
               # After Coupling, whose scan it uses.
               (self._tab_check, Step("Board check", self.check_tab.run,
                                      lambda: self.check_tab.runner.busy))]
        for index, name, tab in ((self._tab_noise, "Noise", self.noise_tab),
                                 (self._tab_si, "Signal Integrity", self.si_tab)):
            out.append((index, Step(name, tab.run, lambda t=tab: t.runner.busy)))
        out.append((self._tab_interfaces, Step("Interfaces", self.interfaces_tab.run,
                                               lambda: self.interfaces_tab.busy)))
        return out

    def run_analyses(self, again: bool = False) -> None:
        """Run the analyses whose results are missing or out of date (*again*:
        all of them), one after another."""
        if self.board is None or self._run_queue.running:
            return
        self._run_queue.start([step for index, step in self._run_steps()
                               if again or self._results_state.get(index) != ""])
        self._refresh_run_button()

    def _on_run_step(self, name: str, number: int, total: int) -> None:
        self.statusBar().showMessage(f"Running {name} ({number} of {total})…", 0)

    def _on_run_finished(self) -> None:
        self.statusBar().clearMessage()
        missing = [step.name for index, step in self._run_steps()
                   if self._results_state.get(index) != ""]
        verdicts = list(self.net_verdicts().values())
        fail, warn = verdicts.count("FAIL"), verdicts.count("WARN")
        text = (f"Run finished. {len(verdicts)} nets judged: {fail} failed, {warn} with a "
                "warning." if verdicts else "Run finished. No net could be judged.")
        if missing:
            text += f" No results from {', '.join(missing)}: see the tab for why."
        idle = [n for n in self._nothing_to_check() if n not in missing]
        if idle:
            text += (f" Nothing to check for {', '.join(idle)}: the Checklist tab lists what the "
                     "design still needs.")
        self.notify(text)
        self._refresh_run_button()

    def _nothing_to_check(self) -> list[str]:
        """The analyses that ran and found nothing in the design to work on.
        Interfaces are left out: a board without them lacks nothing."""
        out = []
        if self.coupling_tab.result is not None and not self.coupling_tab.result.coupling.pairs:
            out.append("Coupling")
        if self.noise_tab.result is not None and not self.noise_tab.result[1].victims:
            out.append("Noise")
        if self.si_tab.result is not None and not self.si_tab.result.nets:
            out.append("Signal Integrity")
        return out

    def _refresh_run_button(self) -> None:
        running = self._run_queue.running
        fresh = all(self._results_state.get(index) == "" for index, _step in self._run_steps())
        self.run_btn.setEnabled(self.board is not None and not running)
        self.run_btn.set_up_to_date(self.board is not None and not running and fresh)
        self.run_btn.setToolTip(
            "Open a design first." if self.board is None else
            "Running…" if running else
            "The results are up to date. Ctrl+click runs every analysis again." if fresh else
            "Run Impedance, Coupling, Board check, Noise, Signal Integrity and Interfaces, one after "
            "another. Results that are up to date are kept. Scenarios are run from their own tab.")

    # --- checklist ------------------------------------------------------------------

    def _queue_checklist(self) -> None:
        """Rebuild the Checklist shortly (a run of edits rebuilds it once)."""
        timer = getattr(self, "_checklist_timer", None)
        if timer is not None:
            timer.start()

    def _on_checklist_count(self, n: int) -> None:
        self.tabs.setTabText(self._tab_checklist, f"Checklist ({n})" if n else "Checklist")
        strip = getattr(self, "_tab_strip", None)
        if strip is not None:
            strip.set_tab_state(
                self._tab_checklist, "",
                f"{n} item(s) of high or medium priority open: results rest on defaults "
                "until they are set." if n else "Every analysis has what it needs.")

    def _go_to_tab(self, name: str) -> None:
        pages = {"Board": self.board_page, "Stackup": self.stackup_tab,
                 "Simulation": self.sim_setup, "Impedance": self.imp_tab,
                 "Settings": self.tabs.widget(self._tab_settings),
                 "Board check": self.check_tab, "Coupling": self.coupling_tab,
                 "Signal Integrity": self.si_tab,
                 "Interfaces": self.interfaces_tab}
        if name in self.interfaces_tab.pages:
            self.interfaces_tab.show_page(name)
            name = "Interfaces"
        page = pages.get(name)
        if page is not None:
            self.tabs.setCurrentWidget(page)

    def _on_targets_changed(self) -> None:
        self._save_project()
        # Pairs are judged against the targets; the impedance rows are
        # re-judged by their own tab without a new solve.
        self.interfaces_tab.targets_changed()
        self._refresh_tab_strip_state()
        self._queue_checklist()
        self._refresh_canvas()
        self.trace_panel.refresh()

    def show_mask_choice(self) -> None:
        """The project's eye mask on the bars beside the board's eyes."""
        s = SimSettings.from_dict(self.project.sim_settings if self.project else None)
        for tab in (self.si_tab, self.channel_tab):
            tab.mask_bar.set_choice(MaskChoice.from_dict(vars(s)))

    def _on_mask(self, choice: MaskChoice) -> None:
        """Another eye mask picked beside an eye: one setting for the project."""
        if self.project is None:
            self.show_mask_choice()
            return
        s = SimSettings.from_dict(self.project.sim_settings)
        self.project.sim_settings = replace(s, **vars(choice)).changed()
        self.sim_setup.show_settings()
        self.mask_changed()

    def _on_side_copper(self, on: bool) -> None:
        """Same-layer copper counted or not, from the trace panel: the setting
        on the Simulation tab, for the whole project."""
        if self.project is None:
            return
        s = SimSettings.from_dict(self.project.sim_settings)
        self.project.sim_settings = replace(s, side_copper=on).changed()
        self.sim_setup.show_settings()
        self._save_project()
        self._mark_results_stale()

    def mask_changed(self) -> None:
        """Save the project's new eye mask and hold the eyes on show to it. No
        result goes out of date: a mask only judges them."""
        self._save_project()
        self.show_mask_choice()
        for tab in (self.si_tab, self.channel_tab):
            tab.refresh_mask()
        self._refresh_tab_strip_state()
        self._refresh_canvas()

    def _on_probe(self, x: float, y: float, _layer: int) -> None:
        """The Impedance tab's path cursor: mark that point on the board."""
        self.canvas.probe_point = None if x != x else (x, y)      # NaN: no point
        self.canvas.update()

    def _refresh_tab_strip_state(self) -> None:
        strip = getattr(self, "_tab_strip", None)
        if strip is None:
            return
        self._refresh_run_button()
        tabs = (self._tab_whatif, self._tab_check, self._tab_impedance, self._tab_coupling, self._tab_noise,
                self._tab_si, self._tab_interfaces)
        has = bool(self._results_state)
        stale = any(v == "stale" for v in self._results_state.values())
        if not has:
            caption = ("RESULTS - NOT RUN YET", "dim")
        elif stale:
            caption = ("RESULTS - OUT OF DATE", "warn")
        else:
            caption = ("RESULTS", "ok")
        strip.set_group_caption("results", *caption)
        strip.set_group_caption("views", "VIEWS", "accent", caption[1])
        for t in tabs:
            state = self._results_state.get(t)
            page = self.tabs.widget(t)
            if isinstance(page, (BoardCheckTab, ImpedanceTab, CouplingTab, NoiseTab, SITab)):
                page.set_stale(state == "stale")
            strip.set_tab_pending(t, state is None)
            if state is None:
                strip.set_tab_state(t, "", "Not run yet for this design - open the tab "
                                           "and run it.")
            elif state == "stale":
                strip.set_tab_state(t, "stale", "Shows results from before a setup change "
                                                "(tags, stackup, rules or simulation setup) - run it again.")
            else:
                strip.set_tab_state(t, "")

    def build_signal_table(self) -> QWidget:
        """Every signal as a table, with buttons that tag the selected ones:
        the left of Simulation > Signals."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.nets_text = QLineEdit()
        self.nets_text.setPlaceholderText("Filter by net name…")
        self.nets_text.setClearButtonEnabled(True)
        self.nets_text.textChanged.connect(self._apply_nets_filter)
        bar.addWidget(self.nets_text, 1)
        self.nets_tag_combo = QComboBox()
        self.nets_tag_combo.addItems(["All signals", "Extended nets only", "Aggressors",
                                      "Victims", "Untagged", "Suggested aggressors"])
        self.nets_tag_combo.currentIndexChanged.connect(self._apply_nets_filter)
        bar.addWidget(self.nets_tag_combo)
        self.nets_table = QTableWidget(0, 8)
        self.nets_table.setHorizontalHeaderLabels([
            "Signal", "Tag", "Nets", "Series parts", "Shunts", "Routed (mm)",
            "Layers", "Suggested as"])
        self.nets_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.nets_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.nets_table.setSortingEnabled(True)
        self.nets_table.verticalHeader().setVisible(False)
        self.nets_table.itemSelectionChanged.connect(self._on_nets_table_pick)
        self.nets_table.cellDoubleClicked.connect(self._on_nets_table_double)
        self.nets_table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.nets_table.addAction(self.create_whatif_action)
        self.nets_table.addAction(self.transient_act)
        self.nets_whatif_btn = QPushButton("Open in SI Lab…")
        self.nets_whatif_btn.clicked.connect(self.create_whatif_action.trigger)
        bar.addWidget(self.nets_whatif_btn)
        self.nets_filter = TableColumnFilter(self.nets_table, numeric_cols=(5,))
        self.nets_filter.changed.connect(self._apply_nets_filter)
        self.nets_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive)
        bar.addWidget(self.nets_filter.make_clear_button())
        self.nets_export = TableCsvExport(
            self.nets_table, name="Nets", numeric_cols=(5,),
            file_stem=lambda: self.design.stem if self.design else "design",
            start_dir=lambda: str(self.design.parent) if self.design else "",
            notify=lambda m: self.statusBar().showMessage(m, 6000))
        bar.addWidget(self.nets_export.make_button())
        lay.addLayout(bar)
        lay.addWidget(self.nets_table)
        row = QHBoxLayout()
        self.nets_selected = QLabel("")
        row.addWidget(self.nets_selected)
        self.nets_tag_btns: dict[str | None, QPushButton] = {}
        for text, tag, tip in (
                ("Aggressor", TAG_AGGRESSOR, "Tag the selected signals as aggressors"),
                ("Victim", TAG_VICTIM, "Tag the selected signals as victims"),
                ("Clear", None, "Remove the selected signals' tags")):
            b = self.nets_tag_btns[tag] = QPushButton(text)
            b.setToolTip(plain(tip))
            b.clicked.connect(lambda _=False, t=tag: self._tag_table_selection(t))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._show_table_selection()
        return w

    def _build_settings_tab(self) -> QWidget:
        """The app's settings: pages behind a list on the left, as FYTA's and
        FYPA's, each row saying how its page is set."""
        tab = PagedTab()

        lay = tab.add_page("appearance", "Appearance")
        f = QFormLayout()
        lay.addLayout(f)
        self.theme_combo, self.scheme_combo = add_theme_controls(f)
        self.look_combos: dict[str, QComboBox] = {}
        look = saved_look()
        for key, label, choices in (("mask", "Solder mask", MASK_COLOURS),
                                    ("finish", "Copper finish", FINISHES),
                                    ("silk", "Silkscreen", SILK_COLOURS)):
            combo = self.look_combos[key] = QComboBox()
            for value, name, colour in choices:
                combo.addItem(QIcon(swatch(colour)), name, value)
            combo.setCurrentIndex(combo.findData(getattr(look, key)))
            combo.setToolTip("Used by the realistic board (View > Realistic Board)")
            combo.currentIndexChanged.connect(
                lambda _i, k=key, c=combo: self._on_look(k, c))
            f.addRow(label, combo)
        self.captions_box = QCheckBox("Show toolbar captions")
        self.captions_box.setChecked(view_option("captions"))
        self.captions_box.setToolTip("Show names beside the board view's icons when there is "
                                     "enough room")
        self.captions_box.toggled.connect(self._on_captions)
        f.addRow("Canvas", self.captions_box)
        self.colour_btns: dict[str, QPushButton] = {}
        for tag in (TAG_AGGRESSOR, TAG_VICTIM):
            b = QPushButton()
            b.clicked.connect(lambda _=False, t=tag: self._on_pick_colour(t))
            self.colour_btns[tag] = b
            f.addRow(f"{TAG_LABEL[tag]} colour", b)
        self._update_colour_buttons()
        lay.addStretch(1)

        lay = tab.add_page("xnets", "Extended nets")
        f = QFormLayout()
        lay.addLayout(f)
        self.max_r_edit = QLineEdit()
        self.max_r_edit.setToolTip("Largest resistor joined into a signal (blank: no limit)")
        self.min_c_edit = QLineEdit()
        self.min_c_edit.setToolTip("Smallest capacitor joined into a signal as AC coupling "
                                   "(blank: no limit)")
        f.addRow("Largest series R (Ω)", self.max_r_edit)
        f.addRow("Smallest series C (F)", self.min_c_edit)
        btn = QPushButton("Apply")
        btn.clicked.connect(self._on_apply_rules)
        f.addRow("", btn)
        lay.addStretch(1)

        lay = tab.add_page("variant", "Assembly variant")
        f = QFormLayout()
        lay.addLayout(f)
        self.variant_combo = QComboBox()
        self.variant_combo.activated.connect(self._on_variant)
        f.addRow("Variant", self.variant_combo)
        lay.addStretch(1)

        lay = tab.add_page("share", "Share settings")
        self._build_settings_file_form(lay)
        lay.addStretch(1)

        lay = tab.add_page("updates", "Updates")
        f = QFormLayout()
        lay.addLayout(f)
        self.update_channel_combo = add_update_controls(f, self)
        self.update_channel_combo.currentIndexChanged.connect(
            lambda _i: self._show_settings_status())
        lay.addStretch(1)

        self.settings_tab = tab
        self._show_settings_status()
        return tab

    def _show_settings_status(self) -> None:
        """A word beside each Settings page's name on how it is set."""
        xnets = variant = ""
        if self.project is not None:
            xnets = "defaults" if self._rules() == XnetRules() else "edited"
            if self.variant_combo.count():
                value = self.variant_combo.currentData()
                variant = ("design default" if value is None else
                           "none" if value == "" else str(value))
        self.settings_tab.set_status({
            "appearance": current_theme_mode()
                          + (", blue" if current_colour_scheme() == "blue" else ""),
            "xnets": xnets,
            "variant": variant,
            "updates": update_settings_status(),
        })

    def _build_settings_file_form(self, lay: QVBoxLayout) -> None:
        """Export Settings / Import Settings, to share the settings with
        another computer or user (also on the File menu)."""
        note = QLabel("Save FYSA's settings to a file, or read them from one, to use the same "
                      "settings on another computer or across a team. Theme, colour scheme, aggressor and "
                      "victim colours, the scale bar, table export and SI Lab's Live re-runs; not recent "
                      "designs, nor what is saved with a design. You see what an import "
                      "changes before it does.")
        note.setWordWrap(True)
        themed_style(note, lambda t: f"QLabel {{ color: {t['fg_label']}; }}")
        lay.addWidget(note)
        row = QHBoxLayout()
        btn = QPushButton("Export Settings…")
        btn.clicked.connect(self._on_export_settings)
        row.addWidget(btn)
        btn = QPushButton("Import Settings…")
        btn.clicked.connect(self._on_import_settings)
        row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)

    def _settings_start_dir(self) -> str:
        return str(self.design.parent) if self.design else ""

    def _on_export_settings(self) -> None:
        from fysa.viewer.settings_file_dialog import export_settings_interactive
        path = export_settings_interactive(self, self._settings_start_dir())
        if path is not None:
            self.statusBar().showMessage(f"Settings exported to {path}", 6000)
            log.info("Settings exported to %s", path)

    def _on_import_settings(self) -> None:
        from fysa.viewer.settings_file_dialog import import_settings_interactive
        done = import_settings_interactive(self, self._settings_start_dir())
        if done is None:
            return
        self.apply_saved_prefs()
        self.statusBar().showMessage(f"Imported {len(done)} setting(s)", 6000)
        log.info("Imported %d setting(s): %s", len(done), ", ".join(done))

    def apply_saved_prefs(self) -> None:
        """Show the saved preferences again after they changed underneath
        (Import Settings). Table export and SI Lab's Live re-runs read
        theirs each time they are used."""
        from fysa.viewer.prefs import (
            load_colour_scheme,
            load_show_scale_bar,
            load_theme_mode,
        )
        mode, scheme = load_theme_mode(), load_colour_scheme()
        if (mode, scheme) != (current_theme_mode(), current_colour_scheme()):
            switch_theme(mode, scheme)
        self.scale_bar_act.setChecked(load_show_scale_bar())
        self.board_origin_act.setChecked(view_option("board_origin"))
        self.ortho_act.setChecked(view_option("ortho"))
        self._follow_realistic()
        self.bodies_act.setChecked(view_option("bodies", True))
        self.captions_box.setChecked(view_option("captions"))
        self.via_span_box.setChecked(view_option("via_spans"))
        look = saved_look()
        for key, combo in self.look_combos.items():
            combo.setCurrentIndex(combo.findData(getattr(look, key)))
        self._update_colour_buttons()
        if self.project is not None:
            self._refresh_all()              # the tag colours on the board and in the lists

    def _install_hotkeys(self) -> None:
        self._shortcuts = []
        for key, slot in (("2", lambda: self.view3d_act.setChecked(False)),
                          ("3", lambda: self.view3d_act.setChecked(True)),
                          ("M", lambda: self._step_colour_mode(+1)),
                          ("Shift+M", lambda: self._step_colour_mode(-1)),
                          ("A", lambda: self.tag_selected(TAG_AGGRESSOR)),
                          ("V", lambda: self.tag_selected(TAG_VICTIM)),
                          ("F3", lambda: self._find_step(+1)),
                          ("Shift+F3", lambda: self._find_step(-1)),
                          ("Escape", self._on_escape)):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)

    # ======================================================================
    # Opening a design
    # ======================================================================

    def _show_empty_state(self) -> None:
        self.canvas.message = ("No design open.\n\nFile > Open Design… (Ctrl+O) opens an "
                               "Altium .PrjPcb / .PcbDoc, a KiCad .kicad_pcb, an Allegro .brd,\nan IPC-2581 .xml "
                               "or an ODB++ job (.tgz / .zip, or matrix/matrix in its folder).")
        self.canvas.update()

    def _on_open(self) -> None:
        start = str(self.design.parent) if self.design else ""
        path, _ = QFileDialog.getOpenFileName(self, "Open Design", start, DESIGN_FILTER)
        if path:
            self.open_design(Path(path))

    def _reload(self, clean: bool) -> None:
        if self.design is not None:
            self.open_design(self.design, clean=clean, project_path=self.project_path)

    def _quit_app(self) -> None:
        from fysa.viewer.launcher import quit_app
        quit_app()

    def _close_to_launcher(self) -> None:
        from fysa.viewer.launcher import close_to_launcher
        close_to_launcher(self)

    def _board_context(self, x: float, y: float, pos) -> None:
        """Keep a multi-selection or segment picks when right-clicking inside it."""
        if self.copper is None or self.xnets is None:
            return
        for lid in self._pick_layers():
            net = self.copper.net_at(lid, x, y)
            if not net:
                continue
            try:
                name = self.xnets.of(net).name
            except KeyError:
                name = None
            if name not in self.selection_names() and self.selected_net != net:
                self._on_canvas_click(x, y)
            break
        if not self.selection_names() and not self.trace_panel.segments:
            return
        menu = QMenu(self)
        menu.addAction(self.create_whatif_action)
        menu.addAction(self.transient_act)
        menu.exec(pos)
        menu.deleteLater()

    def send_to_whatif(self, *, ask: bool = True, aggressors: int = 0):
        """Review the selected copper and open a separate, editable SI Lab circuit."""
        if self.board is None or self.project is None or self.xnets is None:
            return None
        names = self.selection_names()
        segments = list(self.trace_panel.segments)
        if not names and segments:
            names = [segments[0].net]
        if not names:
            QMessageBox.information(self, "Open in SI Lab",
                                    "Select signals in a list or pick a trace on the board first.")
            return None
        from fysa.viewer.board_extraction import ExtractionDialog, _extract
        dialog = ExtractionDialog(self, names, segments, aggressors)
        try:
            if ask:
                if not dialog.exec() or dialog.topology is None:
                    return None
                topo = dialog.topology
            else:
                topo = _extract(board=self.board, project=self.project, copper=self.copper,
                                progress=lambda _: None, **dialog.options())
        except (ValueError, KeyError) as e:
            QMessageBox.warning(self, "Open in SI Lab", plain(str(e).strip("'\"")))
            return None
        finally:
            dialog.deleteLater()
        from fysa.viewer.prelayout.window import open_whatif_window
        win = open_whatif_window(topology=topo)
        self.statusBar().showMessage(f"Sent {topo.name} to SI Lab ({len(topo.blocks)} blocks)",
                                     8000)
        return win

    def open_design(self, path: Path, clean: bool = False,
                    project_path: Path | None = None) -> None:
        """Open a design, or a project file (``.fysa``) saved anywhere: then
        its design, with that file as the project file. *project_path*: a
        project file for *path* other than the one beside it."""
        if path.suffix.lower() == ".whatif":
            # An SI Lab topology (from the Recent list): its own window.
            from fysa.viewer.prelayout.window import open_whatif_window
            open_whatif_window(path)
            return
        from fysa.importers.odbpp import odbpp_job_path
        path = odbpp_job_path(path)      # an ODB++ job's matrix file stands for its folder
        if self._thread is not None:
            self.statusBar().showMessage("Still loading the previous design…", 4000)
            return
        if project_path is None and path.is_file() and is_setup_file(path):
            # Before anything else reads it: its design may be on a server.
            if not self._shares_allowed(path, path):
                return
            design = self._design_for_setup_file(path)
            if design is None:
                return
            path, project_path = design, path
        if project_path is not None and is_default_project_path(path, project_path):
            project_path = None
        if not is_design_path(path) or not path.exists():
            QMessageBox.warning(self, "FYSA", plain(f"Not a design FYSA can open:\n{path}"))
            return
        if not self._shares_allowed(path, project_path):
            return
        self._flush_view_save()
        if self.design is None:
            self.canvas.message = ""        # not "No design open" behind the dialog
            self.canvas.update()
        thread = QThread(self)
        worker = _LoadWorker(path, clean, project_path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(self._on_worker_done)
        worker.failed.connect(self._on_worker_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)
        self._thread, self._worker = thread, worker
        self._pending_path = path
        self._pending_project_path = project_path
        self._open_load_dialog(worker, path, clean)
        thread.start()

    # The loading dialog is FYTA's (fyta/viewer/window.py at commit 9afbc5e).

    def _open_load_dialog(self, worker: _LoadWorker, path: Path, clean: bool) -> None:
        """FYPA's import dialog (fypa/viewer/project_open.py, 'Loading project'):
        the stage with its time, the total elapsed time and Cancel."""
        title = "Loading project (clean)" if clean else "Loading project"
        text = (f"Loading {path.name} (ignoring cache)…" if clean
                else f"Loading {path.name}…")
        dlg = progress_dialog(self, title, text, self._cancel_load)
        self._load_dialog = dlg
        self._load_updater = _SolveProgressUpdater(dlg, worker, self)

    def _close_load_dialog(self) -> None:
        dlg, upd = self._load_dialog, self._load_updater
        self._load_dialog = self._load_updater = None
        if upd is not None:
            upd.stop()
            upd.deleteLater()
        if dlg is not None:
            dlg.canceled.disconnect(self._cancel_load)
            dlg.hide()
            dlg.deleteLater()

    def _cancel_load(self) -> None:
        """Cancel on the loading dialog: forget the load (it finishes in the
        background, and its result is dropped)."""
        if self._worker is not None:
            self._worker.cancel = True
        self._close_load_dialog()
        if self.design is None:
            self._show_empty_state()
        log.info("Loading %s cancelled", getattr(self, "_pending_path", "?"))

    def _shares_allowed(self, path: Path, project_path: Path | None = None) -> bool:
        """Ask before the setup (*project_path*, else the one beside *path*)
        makes Windows sign in to a server. False: don't open the design."""
        from fysa.project_file import fallback_path_for, legacy_project_path_for, other_shares
        from fysa.viewer.share_prompt import apply_allowed_shares, ask_shares
        apply_allowed_shares()
        files = [project_path] if project_path is not None else [
            project_path_for(path), legacy_project_path_for(path), fallback_path_for(path)]
        return all(ask_shares(self, f.name, other_shares(f)) for f in files)

    def _design_for_setup_file(self, setup: Path) -> Path | None:
        """The design a project file saved anywhere belongs to. When it is
        not where the file says (a file someone sent), ask where it is and
        note the answer in the file. None: not opened."""
        try:
            design = design_of(setup)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "FYSA", plain(f"Could not read {setup.name}: {e}"))
            return None
        if design is not None and design.is_file():
            return design
        named = f"names {design.name}, which is not at\n{design.parent}" if design else \
            "doesn't name its design"
        box = QMessageBox(QMessageBox.Icon.Question, "Find the Design",
                          plain(f"{setup.name} {named}.\n\nFind the design it belongs to?"),
                          QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel,
                          self)
        if box.exec() != QMessageBox.StandardButton.Open:
            return None
        picked, _ = QFileDialog.getOpenFileName(
            self, f"Find the Design for {setup.name}", str(setup.parent),
            "Designs (*.PrjPcb *.PcbDoc *.kicad_pcb *.kicad_pro *.brd *.xml *.cvg)")
        if not picked:
            return None
        picked_path = Path(picked)
        try:
            pf = ProjectFile.load(setup)
            pf.design_path = str(picked_path.resolve())
            pf.save(setup)
        except (OSError, ValueError) as e:
            log.warning("Couldn't note the design's new place in %s (%s).", setup, e)
        return picked_path

    def wait_loaded(self, timeout_ms: int = 300000) -> bool:
        """Block (processing events) until a load started by
        :meth:`open_design` finishes. For tests and scripts."""
        import time
        end = time.monotonic() + timeout_ms / 1000
        while self._thread is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return self._thread is None

    def _on_thread_finished(self) -> None:
        self._close_load_dialog()
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = None
        self._worker = None

    def _on_worker_failed(self, msg: str) -> None:
        self._close_load_dialog()
        path = getattr(self, "_pending_path", None)
        log.error("Could not open %s: %s", path or "?", msg)
        if self._worker is not None and self._worker.cancel:
            return
        if self.design is None:
            self._show_empty_state()
        box = QMessageBox(QMessageBox.Icon.Critical, "Loading project",
                          plain(f"Could not open {path.name if path else 'the design'}.\n\n{msg}"
                          "\n\nMessages has the details."),
                          QMessageBox.StandardButton.Ok, self)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()

    def _on_worker_done(self, res: _Loaded) -> None:
        if self._worker is not None and self._worker.cancel:
            return
        self.show_loaded(self._pending_path, res.board, res.project, res.copper,
                         res.features, project_path=self._pending_project_path)
        self._close_load_dialog()

    def show_loaded(self, path: Path, board: Board, project: ProjectFile,
                    copper: BoardCopper, features: BoardFeatures | None = None,
                    project_path: Path | None = None) -> None:
        self.design = path
        self.project_path = project_path
        self._saved_to: Path | None = None
        self.board = board
        self.project = project
        self.copper = copper
        self.features = features
        self.selected = self.selected_net = None
        self.selected_many = []
        self.selected_pin = None
        self.canvas.find_point = None
        self.canvas.link_points.clear()
        self.canvas.link_tris.clear()
        self._refresh_title()
        for act in self.save_acts:
            act.setEnabled(True)
        self.reload_act.setEnabled(True)
        self.report_act.setEnabled(True)
        self.solve3d_act.setEnabled(True)
        if self.solve3d is not None:
            self.solve3d.board_changed()
        self.design_watch.record(path)
        add_recent_design(str((project_path or path).resolve()))
        self._recompute_xnets()
        self._fill_layers()
        self.stackup_tab.fill()
        self.trace_panel.set_board(board, project)
        self.imp_tab.set_board(board, project)
        self.whatif_tab.set_board(board, project.what_ifs)
        self.coupling_tab.clear()
        for tab in (self.check_tab, self.noise_tab, self.si_tab, self.interfaces_tab):
            tab.clear()
        self.sim_setup.set_board(board, project)
        self.show_mask_choice()
        self._results_state = {}
        self._run_queue.cancel()
        self._refresh_tab_strip_state()
        self.coupling_pair = None
        self.canvas.violations = []
        self.canvas.focus_violation = None
        self.canvas.probe_point = None
        self.canvas.overlay_lines = np.zeros((0, 2), np.float32)
        self._fill_rules()
        self._fill_variants()
        self.canvas.message = ""
        self.canvas.set_copper(copper, [(p.x, p.y) for p in board.extract.board_outline])
        self.canvas.set_features(features)
        self.features_panel.reset_state()
        self.features_panel.set_features(features)
        self.features_panel.set_state(project.viewer_settings.get("board_features") or {})
        self.realistic_panel.reset_state()
        self.scene.reset()
        self.realistic_panel.set_state(project.viewer_settings.get("realistic_features") or {})
        QTimer.singleShot(0, self, lambda: self.canvas.fit())
        self._refresh_all()
        n_x = sum(1 for x in self.xnets.xnets if x.is_extended) if self.xnets else 0
        msg = (f"Opened {path.name}: {len(board.stackup.copper)} layers, "
               f"{len(board.nets)} nets, {n_x} extended nets")
        if board.variant is not None and board.variant.variant is not None:
            msg += f", variant {board.variant.label}"
        log.info(msg)
        self.statusBar().showMessage(msg, 8000)
        for note in board.stackup.notes:
            log.warning("Stackup: %s", note)
        self.checklist.refresh()
        n = self.checklist.open_count()
        if n:
            self.notify(f"Checklist: {n} item(s) to set before the results mean much "
                        "(Checklist tab).", 12000)
        self.loaded.emit()

    # ======================================================================
    # Model updates
    # ======================================================================

    def _rules(self) -> XnetRules:
        r = self.project.xnet_rules if self.project else {}
        return XnetRules(r.get("max_series_ohm", DEFAULT_MAX_SERIES_OHM),
                         r.get("min_series_farad", DEFAULT_MIN_SERIES_FARAD))

    def _recompute_xnets(self) -> None:
        assert self.board is not None and self.project is not None
        self.xnets = build_extended_nets(self.board, self._rules())
        self._recompute_tags()

    def _recompute_tags(self) -> None:
        assert self.board is not None and self.project is not None and self.xnets is not None
        self.tags = resolve_signals(self.board, self.xnets, self.project.net_tags,
                                    SignalRules.from_dict(self.project.signal_rules))
        self.suggestions = suggest_aggressors(self.board, self.xnets, self.tags.by_xnet)
        for x in self.tags.conflicts:
            log.warning("%s is tagged both aggressor and victim; the tag is not used.", x)

    def _save_project(self) -> bool:
        """Save the setup to the open project file. False when that failed."""
        if self.project is None or self.design is None:
            return True
        self._view_save_timer.stop()
        try:
            if self.project_path is not None:
                self.project.save(self.project_path)
                where = self.project_path
            else:
                where = save_beside(self.project, self.design)
        except OSError as e:
            log.error("Could not save the project: %s", e)
            self.statusBar().showMessage(f"Could not save the project: {e}", 8000)
            return False
        self._saved_to = where
        self.statusBar().showMessage(f"Saved {where.name}", 3000)
        return True

    def _flush_view_save(self) -> None:
        """Save now what the view's timer was about to: the timer would
        otherwise save it to whichever project is open by then."""
        if self._view_save_timer.isActive():
            self._save_project()

    def _project_file(self) -> Path:
        """The open project file: the version saved elsewhere, else the one
        beside the design (or its per-user copy, when that is where it went)."""
        assert self.design is not None, "no design open"
        return self.project_path or self._saved_to or project_path_for(self.design)

    def _refresh_title(self) -> None:
        # FYPA's title form: "FYPA -- <project name>".
        title = "FYSA" if self.design is None else f"FYSA -- {self.design.stem}"
        if self.project_path is not None:
            title += f" -- {self.project_path.name}"
        self.setWindowTitle(title)

    # --- File > Save… (FYTA's, fyta/viewer/window.py at commit b2ab0a4) ------------

    def _on_save_now(self) -> None:
        """File > Save (Ctrl+S): changes are already saved; save now and say where."""
        if self.design is not None and self._save_project():
            self.statusBar().showMessage(f"Saved to {self._project_file()}", 6000)

    def _on_save_as(self, keep_working: bool) -> Path | None:
        """File > Save Project As… (*keep_working* False: go on in the new
        file) or Save a Copy… (True: go on in this one). Returns the file
        written."""
        if self.project is None or self.design is None:
            return None
        self._save_project()
        current = self._project_file()
        title = "Save a Copy" if keep_working else "Save Project As"
        picked, _ = QFileDialog.getSaveFileName(
            self, title, str(current.with_name(f"{self.design.stem}_copy{PROJECT_FILE_SUFFIX}")),
            "FYSA project (*.fysa)")
        return self.save_project_as(Path(picked), keep_working=keep_working) if picked else None

    def save_project_as(self, target: Path, keep_working: bool = False) -> Path | None:
        """Write the setup to *target* (see :meth:`_on_save_as`); tests call it
        directly."""
        if self.project is None or self.design is None:
            return None
        title = "Save a Copy" if keep_working else "Save Project As"
        # A setup copied beside another design can still name the first one.
        self.project.design_path = str(self.design.resolve())
        try:
            written = save_copy(self.project, target)
        except OSError as e:
            QMessageBox.warning(self, title, plain(f"Could not write {target.name}: "
                                                   f"{e.strerror or e}."))
            return None
        if written.resolve() == self._project_file().resolve():
            self.statusBar().showMessage(f"Saved to {written}", 6000)
        elif keep_working:
            self.notify(f"Saved a copy to {written}; still working in "
                        f"{self._project_file().name}.", 10000)
        else:
            beside = is_default_project_path(self.design, written)
            self.project_path = None if beside else written
            self._saved_to = written
            self._refresh_title()
            add_recent_design(str((self.design if beside else written).resolve()))
            self.notify(f"Now working in {written} (the design stays at {self.design}).", 10000)
        log.info("%s: %s", title, written)
        return written

    def _xnet(self, name: str | None) -> ExtendedNet | None:
        if name is None or self.xnets is None:
            return None
        return next((x for x in self.xnets.xnets if x.name == name), None)

    # --- tags / pins -------------------------------------------------------------

    def selection_names(self) -> list[str]:
        """Every selected signal: the multi-selection, else the one."""
        if self.selected_many:
            return list(self.selected_many)
        return [self.selected] if self.selected is not None else []

    def tag_selected(self, tag: str | None) -> None:
        if len(self.selected_many) > 1:
            self._mark_results_stale()
            self.tag_many(self.selected_many, tag)
            return
        if self.selected is None or self.project is None or self.xnets is None:
            return
        self._mark_results_stale()
        tag_xnet(self.project.net_tags, self.xnets, self.selected, tag)
        self._recompute_tags()
        self._save_project()
        self._refresh_all()
        self._note_still_ruled([self.selected], tag)

    def retag(self, xnets: list[str], tag: str | None) -> None:
        """Tag signals from the Simulation tab, whatever is selected here."""
        self._mark_results_stale()
        self.tag_many(xnets, tag)

    def signal_rules_changed(self) -> None:
        """The project's net classes or name patterns changed."""
        if self.board is None or self.project is None or self.xnets is None:
            return
        self._mark_results_stale()
        self._recompute_tags()
        self._save_project()
        self._refresh_all()

    def _note_still_ruled(self, xnets: list[str], tag: str | None) -> None:
        """Say why a signal whose tag was cleared is still marked."""
        ruled = [x for x in xnets if tag is None and self.tags and x in self.tags.from_rules]
        if ruled:
            who = f"{ruled[0]} is" if len(ruled) == 1 else f"{len(ruled)} signals are"
            self.notify(f"{who} still chosen by net class or name pattern: change that on "
                        "Simulation > Signals.", 10000)

    def tag_many(self, xnets: list[str], tag: str | None) -> None:
        if self.project is None or self.xnets is None:
            return
        for name in xnets:
            tag_xnet(self.project.net_tags, self.xnets, name, tag)
        self._recompute_tags()
        self._save_project()
        self._refresh_all()
        self._note_still_ruled(xnets, tag)

    def set_selected_pin_role(self, role: str | None) -> None:
        """Mark the selected pin, or with None clear it. Marking one opens its
        settings, on Simulation > Drivers and receivers."""
        pin = self.selected_pin
        if pin is None or self.project is None or self.xnets is None:
            return
        before = set(self.project.pin_roles)
        # A passive part's pin can't drive: it takes the mark from no other.
        if role == PIN_DRIVER and part_kind(pin.designator) in ("active", "connector"):
            make_driver(self, pin.designator, pin.pin)
        else:
            self.project.set_pin_role(pin.designator, pin.pin, role)
        if set(self.project.pin_roles) != before:
            self.driver_setup_changed()
        if role is None:
            return
        try:
            name = self.xnets.of(pin.net).name
        except KeyError:
            name = ""
        if self.sim_setup.drivers.show_pin(name, (pin.designator, pin.pin)):
            self.sim_setup.pages.setCurrentWidget(self.sim_setup.drivers)
            self._go_to_tab("Simulation")
        else:
            self.notify(f"{pin.designator}.{pin.pin} is marked, but it is not an active pin on a "
                        "signal, so it has no settings on Simulation > Drivers and receivers.",
                        10000)

    def show_pin(self, designator: str, pin: str) -> None:
        """The Board tab with a pin and its signal selected, and a ring on the
        pin; framed where the pin is out of view."""
        if self.board is None or self.xnets is None or self.copper is None:
            return
        comp = next((c for c in self.board.components if c.designator == designator), None)
        p = next((q for q in comp.pins if q.designator == pin), None) if comp else None
        if p is None or not p.net:
            return
        x = self.xnets.of(p.net)
        self._go_to_tab("Board")
        self.canvas.link_points.clear()
        self.canvas.link_tris.clear()
        self.canvas.find_point = (p.center.x, p.center.y)
        self.select(x.name, p.net,
                    model.PinHit(designator, pin, p.net, p.center.x, p.center.y))
        if not self.view3d_act.isChecked():
            sx, sy = self.canvas.world_to_screen(p.center.x, p.center.y)
            bounds = model.xnet_bounds(self.copper, x)
            if bounds and not (0 <= sx <= self.canvas.width() and 0 <= sy <= self.canvas.height()):
                self.canvas.fit(bounds)

    def driver_setup_changed(self) -> None:
        """A driver's or receiver's mark or settings changed."""
        self._save_project()
        self._mark_results_stale()
        self._refresh_selection()
        self._refresh_canvas()
        self.sim_setup.drivers.refresh()

    def select(self, xnet: str | None, net: str | None = None,
               pin: model.PinHit | None = None, *, listing: bool = False) -> None:
        """Select the signal *xnet*, shown by its *net*, or a net on no
        signal, and *pin*. Without one, the pin selected before stays only if
        it is on what is selected now. With *listing* the right panel stays on
        the list of signals."""
        self._listing = listing
        self.selected = xnet
        self.selected_net = net
        self.selected_many = []
        if pin is not None:
            self.selected_pin = pin
        elif (old := self.selected_pin) is not None:
            x = self._xnet(xnet)
            if old.net != net and (x is None or old.net not in x.nets):
                self.selected_pin = None
        self._refresh_selection()
        self._refresh_canvas()
        self._sync_lists_to_selection()
        self._show_trace(self._xnet(xnet), net)

    def select_many(self, xnets: list[str], *, sync_lists: bool = True,
                    listing: bool = False) -> None:
        """Select several signals; one or none is a plain selection."""
        names = list(dict.fromkeys(x for x in xnets if x))
        if len(names) <= 1:
            self.select(names[0] if names else None, listing=listing)
            return
        self._listing = listing
        self.selected = names[-1]
        self.selected_net = None
        self.selected_many = names
        self.selected_pin = None
        self.trace_panel.show_signals(names)
        self._refresh_selection()
        self._refresh_canvas()
        if sync_lists:
            self._sync_lists_to_selection()

    def toggle_in_selection(self, xnet: str) -> None:
        """Ctrl+click: add *xnet* to the selection, or take it out."""
        names = self.selection_names()
        if xnet in names:
            names.remove(xnet)
        else:
            names.append(xnet)
        self.select_many(names)

    def _on_all_signals(self) -> None:
        """Back to the list. Several signals stay selected, to add to them
        there; one is let go of."""
        if self.selected_many:
            self._show_listing(True)
        else:
            self.clear_selection()

    def _step_signal(self, step: int) -> None:
        """The next signal of the list as it is filtered, or the one before."""
        row = self._listed_row()
        it = self.signal_list.item(row + step) if row >= 0 else None
        if it is not None:
            self.select(it.data(Qt.ItemDataRole.UserRole))

    def _listed_row(self) -> int:
        """Where the one signal selected is in the list; -1: it isn't."""
        if self.selected is None or self.selected_many:
            return -1
        return next((i for i in range(self.signal_list.count())
                     if self.signal_list.item(i).data(Qt.ItemDataRole.UserRole) == self.selected),
                    -1)

    def _show_listing(self, on: bool) -> None:
        self._listing = on
        self._refresh_selection()

    def _refresh_panel_page(self) -> None:
        """The right panel's page: the signals while nothing is selected or
        they are being picked in the list, else what is selected."""
        some = bool(self.selected or self.selected_net or self.selected_pin)
        signals = bool(self.selection_names())
        listing = self._listing or not some
        self.tag_row.setVisible(signals)
        self.pin_box.setVisible(self.selected_pin is not None and not listing)
        self.trace_panel.set_page(listing=listing, selection=some, signals=signals,
                                  at=self._listed_row(), of=self.signal_list.count())

    def clear_selection(self) -> None:
        self.selected_pin = None
        self.canvas.find_point = None
        self.canvas.link_points.clear()
        self.canvas.link_tris.clear()
        self.select(None)

    def _on_escape(self) -> None:
        """Esc: close Find (the part it found stays selected), else drop the
        trace segments picked, else clear the selection."""
        if self.find_bar.isVisible():
            self.find_bar.close_bar()
            return
        if self.trace_panel.segments:
            self.trace_panel.clear_segments()
            return
        self.clear_selection()

    # --- find (fysa.viewer.find_bar) -----------------------------------------------

    def _sync_find_act(self) -> None:
        """Find is the Board tab's, with a design open."""
        self.find_act.setEnabled(self.board is not None
                                 and self.tabs.currentWidget() is self.board_page)

    def _find_step(self, direction: int) -> None:
        """F3 / Shift+F3: the next match or the one before; with the bar
        closed, open it."""
        if not self.find_act.isEnabled():
            return
        if self.find_bar.isVisible():
            self.find_bar.step(direction)
        else:
            self.find_bar.open()

    def find_candidates(self) -> list[tuple[str, str]]:
        """What Find searches: ``(designator, part number)`` of every part
        with a pad on the board."""
        from fysa.viewer.find_bar import part_number_of
        if self.board is None:
            return []
        return [(c.designator, part_number_of(c.parameters))
                for c in self.board.components if c.pins]

    def find_part(self, designator: str, zoom: bool = True) -> bool:
        """Find's hit: the part's signals selected (power and ground left
        out), replacing the selection as a click does, and a ring on the
        part; with *zoom* framed as well (2D only). False when the part is
        not on the board."""
        if self.board is None or self.xnets is None:
            return False
        try:
            comp = self.board.component(designator)
        except KeyError:
            return False
        if not comp.pins:
            return False
        names: list[str] = []
        for pin in comp.pins:
            if not pin.net or self.board.net_role(pin.net) != NET_SIGNAL:
                continue
            try:
                names.append(self.xnets.of(pin.net).name)
            except KeyError:
                continue
        xs = [p.center.x for p in comp.pins]
        ys = [p.center.y for p in comp.pins]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        self.canvas.find_point = ((x0 + x1) / 2, (y0 + y1) / 2)
        self.selected_pin = None
        self.select_many(names)
        if zoom and not self.view3d_act.isChecked():
            margin = max(5.0, 2.0 * max(x1 - x0, y1 - y0))
            self.canvas.fit((x0 - margin, y0 - margin, x1 + margin, y1 + margin))
        self.canvas.update()
        return True

    # ======================================================================
    # Refresh
    # ======================================================================

    def _refresh_all(self) -> None:
        self._fill_signal_list()
        self._fill_nets_table()
        self.sim_setup.refresh_signals()
        self._refresh_selection()
        self._refresh_canvas()
        self._sync_lists_to_selection()
        self._queue_checklist()

    def colour_mode(self) -> str:
        combo = getattr(self, "colour_combo", None)
        return combo.currentData() if combo is not None else bc.MODE_TAGS

    def _step_colour_mode(self, step: int) -> None:
        combo = self.colour_combo
        idx = (combo.currentIndex() + step) % combo.count()
        while not self.colour_mode_offered(combo.itemData(idx)):
            idx = (idx + step) % combo.count()
        combo.setCurrentIndex(idx)

    def colour_mode_offered(self, mode: str) -> bool:
        """Scenario change needs a scenario, run or not."""
        return mode != bc.MODE_SCENARIO or bool(self.whatif_tab.scenarios)

    def set_colour_mode(self, mode: str) -> None:
        idx = self.colour_combo.findData(mode)
        if idx >= 0:
            self.colour_combo.setCurrentIndex(idx)

    def net_verdicts(self) -> dict[str, str]:
        """Net -> the worst status any analysis run so far gave it."""
        out: dict[str, str] = {}
        members = {x.name: x.nets for x in self.xnets.xnets} if self.xnets else {}

        def add(name: str, status: str) -> None:
            for n in members.get(name, (name,)):
                out[n] = bc.worst_status(out.get(n), status)
        for net, n in self.imp_tab.net_status().items():
            if n.status != "UNCHECKED":
                add(net, n.status)
        for tab in (self.noise_tab, self.si_tab, self.interfaces_tab):
            for name, status in tab.statuses().items():
                add(name, status)
        lim = self.coupling_tab.limit_pct()
        for name, pct in self.coupling_tab.victim_scores().items():
            add(name, "WARN" if pct > lim else "PASS")
        return out

    def _result_colours(self) -> tuple[list, list, str] | None:
        """Highlight groups, legend rows and title of the colour mode, or
        ``None`` in the tags and copper modes. A mode with no result yet has
        no groups and a legend row that says what to run."""
        mode = self.colour_mode()
        if mode == bc.MODE_IMPEDANCE:
            colours = self.imp_tab.board_colours()
            if colours is None:
                return [], [(bc.GREY, "Run Impedance > Compute impedances first")], \
                    "Impedance against target"
            return colours[:3]
        if mode == bc.MODE_CROSSTALK:
            scores = self.coupling_tab.victim_scores()
            if not scores:
                text = ("Run Coupling > Run coupling scan first"
                        if self.coupling_tab.result is None
                        else "The scan found no coupled pairs")
                return [], [(bc.GREY, text)], "Worst crosstalk onto each victim"
            members = {x.name: x.nets for x in self.xnets.xnets} if self.xnets else {}
            return bc.crosstalk_groups(scores, members, self.coupling_tab.limit_pct())
        if mode == bc.MODE_VERDICT:
            verdicts = self.net_verdicts()
            if not verdicts:
                return [], [(bc.GREY, "Run an analysis first (Impedance, Coupling, Noise, "
                                      "Signal Integrity or Interfaces)")], "Worst verdict of the analyses run"
            return bc.verdict_groups(verdicts)
        if mode == bc.MODE_SCENARIO:
            shown = self.whatif_tab.shown_result()
            if shown is None:
                return [], [(bc.GREY, "Pick and run a scenario on the Scenarios tab first")], \
                    "Impedance change"
            res, stale = shown
            s = self.whatif_tab.current()
            return bc.scenario_groups(res.net_changes(), s.name if s else "Scenario", stale)
        return None

    def _show_scenario(self) -> None:
        self.set_colour_mode(bc.MODE_SCENARIO)
        self.tabs.setCurrentWidget(self.board_page)

    def _on_scenario_shown(self) -> None:
        if self.colour_mode() != bc.MODE_SCENARIO:
            return
        if self.colour_mode_offered(bc.MODE_SCENARIO):
            self._refresh_canvas()
        else:                                # the last scenario went
            self.set_colour_mode(bc.MODE_TAGS)

    def _tag_colour(self, tag: str) -> str:
        return load_tag_colour(tag)

    def _outlined_nets(self) -> frozenset[str]:
        """The selection's nets, with the other leg of a pair the Trace panel
        shows as one."""
        nets = {n for name in self.selection_names()
                if (x := self._xnet(name)) is not None for n in x.nets}
        if not nets and self.selected_net:
            # Power and ground planes have no extended signal.
            nets = {self.selected_net}
        partner = self.trace_panel.partner
        if partner is not None and self.trace_panel.net in nets:
            nets.add(partner)
            with contextlib.suppress(KeyError):
                if self.xnets is not None:
                    nets.update(self.xnets.of(partner).nets)
        return frozenset(nets)

    def _on_pair_shown(self, _partner: str | None) -> None:
        if self.board is None:
            return
        nets = self._outlined_nets()
        if nets != self.canvas.selected_nets:
            self.canvas.set_selected_nets(nets)
            self._apply_features()
            self.scene.update()
            self.canvas.update()

    def _refresh_canvas(self) -> None:
        if self.board is None or self.project is None:
            return
        hl: list[tuple[frozenset[str], str]] = []
        tagged: set[str] = set()

        def add_tag(nets: frozenset[str], tag: str) -> None:
            tagged.add(tag)
            if _TAG_KEYS[tag][0] not in self.canvas.hidden_keys:
                hl.append((nets, self._tag_colour(tag)))

        plain = self.colour_mode() == bc.MODE_COPPER
        self.canvas.show_scan = not plain
        self.canvas.plain_copper = plain
        result = self._result_colours()
        by_stretch = self.colour_mode() == bc.MODE_IMPEDANCE
        colours = self.imp_tab.board_colours() if by_stretch else None
        self.canvas.set_result_tris(colours[3] if colours is not None else [])
        self.canvas.legend_title, self.canvas.legend = ("", []) if result is None else (
            result[2], result[1])
        if result is not None:
            # A result colours the board; tags are not drawn over it.
            hl += result[0]
            if hl:
                self.canvas.legend = [*result[1],
                                      bc.PAD_OR_NO_RESULT if by_stretch else bc.NO_RESULT]
        elif self.show_tags_box.isChecked() and self.tags is not None \
                and self.xnets is not None and not plain:
            members = {x.name: x.nets for x in self.xnets.xnets}
            for tag in (TAG_VICTIM, TAG_AGGRESSOR):
                nets = frozenset(n for xn, t in self.tags.by_xnet.items() if t == tag
                                 for n in members.get(xn, ()))
                if nets:
                    add_tag(nets, tag)
        pair = self.coupling_pair if result is None and not plain else None
        if pair is not None:
            for name, tag in ((pair[1], TAG_VICTIM), (pair[0], TAG_AGGRESSOR)):
                x = self._xnet(name)
                if x is not None:
                    add_tag(frozenset(x.nets), tag)
        self.canvas.set_selected_nets(self._outlined_nets())
        self.canvas.highlights = hl
        self.canvas.dim_others = bool(hl)
        self.canvas.base_colour = bc.NO_RESULT[0] if result is not None and result[0] else None
        self.canvas.markers = [Marker(x, y, r) for x, y, r in
                               model.pin_markers(self.board, self.project)]
        self.canvas.tag_rows = [bk.KeyRow(key, label, "line", self._tag_colour(tag))
                                for tag, (key, label) in _TAG_KEYS.items() if tag in tagged]
        self.canvas_controls.place()        # beside the key, whose width this can change
        self._apply_features()
        self.scene.update()
        self.canvas.update()

    def _apply_features(self) -> None:
        # The Board Features "signals" eye follows both outlines and filled nets.
        nets = self.canvas.selected_nets.union(*(group for group, _ in self.canvas.highlights))
        self.canvas.feature_draws = self.features_panel.draws(nets)
        self.canvas.text_draws = self.features_panel.text_draws(nets)

    def _on_features_changed(self) -> None:
        self._apply_features()
        self.scene.update()
        self._remember_view_settings()

    def _on_layers_changed(self) -> None:
        p = self.layers_panel
        self.canvas.visible_layers = p.visible()
        self.canvas.layer_colours = dict(p.colours)
        self.canvas.layer_opacity = p.opacity()
        self.canvas.layer_solid = p.solid()
        self.scene.update()                  # a hidden layer leaves the realistic board too
        self._remember_view_settings()

    def _on_active_layer(self, lid) -> None:
        self.canvas.active_layer = lid
        self.canvas.update()
        self._remember_view_settings()

    def _remember_view_settings(self) -> None:
        """Keep the panels' state in the project (saved shortly after the
        last change, so a run of clicks writes the file once)."""
        if self.project is None:
            return
        self.project.viewer_settings["physical_layers"] = self.layers_panel.state()
        self.project.viewer_settings["board_features"] = self.features_panel.state()
        self.project.viewer_settings["realistic_features"] = self.realistic_panel.state()
        self._view_save_timer.start()

    def _set_selection_enabled(self, on: bool) -> None:
        for b in (self.btn_aggr, self.btn_vict, self.btn_untag):
            b.setEnabled(on)

    def _refresh_selection(self) -> None:
        x = self._xnet(self.selected)
        board = self.board
        if board is None:
            return
        self._refresh_panel_page()
        if len(self.selected_many) > 1:
            self.sel_label.setText(f"<b>{len(self.selected_many)} signals selected</b>")
            self._set_selection_enabled(True)
        elif x is None:
            text = model.describe_net(board, self.selected_net) if self.selected_net else ""
            self.sel_label.setText(html.escape(text).replace("\n", "<br>"))
            self._set_selection_enabled(False)
        else:
            tag = self.tags.of(x.name) if self.tags else None
            by_rule = (", by net class or name pattern"
                       if self.tags and x.name in self.tags.from_rules else "")
            length, used = model.routed_length(board, x)
            names = {c.layer_id: c.name for c in board.stackup.copper}
            # The panel's title has the name, but not while it lists the signals.
            parts = [f"<b>{html.escape(x.name)}</b>"] if self._listing else []
            if tag:
                parts.append(f"<i>{TAG_LABEL[tag]}{by_rule}</i>")
            if x.is_extended:
                parts.append("Nets: " + html.escape(", ".join(x.nets)))
            for lk in x.links:
                parts.append(html.escape(f"Series {lk.designator} {lk.value_text}"))
            for s_ in x.shunts:
                parts.append(html.escape(f"Shunt {s_.designator} {s_.value_text} to {s_.to_net}"))
            parts.append(f"Routed {length:.1f} mm"
                         + (" on " + html.escape(", ".join(names.get(lid, str(lid)) for lid in used))
                            if used else ""))
            sugg = next((s_ for s_ in self.suggestions if s_.xnet == x.name), None)
            if sugg is not None:
                parts.append(f"<i>Suggested aggressor: {html.escape(sugg.reason)}</i>")
            self.sel_label.setText("<br>".join(parts))
            self._set_selection_enabled(True)
        pin = self.selected_pin
        if pin is not None and self.project is not None:
            role = self.project.pin_role(pin.designator, pin.pin)
            self.pin_label.setText(plain(f"Pin {pin.designator}.{pin.pin} on {pin.net or '(no net)'}"
                                   + (f" - {role}" if role else "")))
        else:
            self.pin_label.setText("")
        for b in (self.btn_drv, self.btn_rcv, self.btn_pin_clear):
            b.setEnabled(pin is not None)

    def _fill_layers(self) -> None:
        assert self.board is not None and self.project is not None
        cu = self.board.stackup.copper
        colours = {c.layer_id: model.layer_colour(c.index, len(cu)) for c in cu}
        self.layers_panel.set_layers(
            [(c.layer_id, c.name + (" (plane)" if c.is_plane else ""), colours[c.layer_id])
             for c in cu], cu[0].layer_id if cu else None)
        self.canvas.layer_colours = colours
        # Bottom first so the top layer draws last.
        self.canvas.layer_order = [c.layer_id for c in reversed(cu)]
        self.canvas.visible_layers = {c.layer_id for c in cu}
        # Plane layers, and signal layers that are mostly pour (a GND or PWR
        # layer), are drawn faint: a full sheet would hide everything below.
        fill = self.copper.fill if self.copper is not None else {}
        self.set_layer_heights(self.scene.realistic_shown())
        self.canvas.faint_layers = {c.layer_id for c in cu
                                    if c.is_plane or fill.get(c.layer_id, 0.0) > POUR_FILL}
        self.layers_panel.set_state(self.project.viewer_settings.get("physical_layers") or {})
        self.canvas.active_layer = self.layers_panel.active
        p = self.layers_panel
        self.canvas.visible_layers = p.visible()
        self.canvas.layer_colours = dict(p.colours)
        self.canvas.layer_opacity = p.opacity()
        self.canvas.layer_solid = p.solid()

    def board_depth_mm(self) -> float:
        assert self.board is not None
        return max(self.board.stackup.total_thickness_mm, 0.1)

    def set_layer_heights(self, true_scale: bool) -> None:
        """Where each layer sits in 3D: at its true depth on the realistic
        board; pulled apart in the layer views, so the board's thickness shows
        as about 12 % of its size (real boards are far thinner)."""
        if self.board is None:
            return
        cu = self.board.stackup.copper
        depth = self.board_depth_mm()
        if true_scale:
            heights = {c.layer_id: -min(c.z_top_mm + c.thickness_mm / 2, depth) for c in cu}
            # The outer layers on the board's faces.
            if cu:
                heights[cu[-1].layer_id] = -depth
                heights[cu[0].layer_id] = 0.0
        else:
            b = self.copper.bounds if self.copper is not None else (0.0, 0.0, 1.0, 1.0)
            extent = max(b[2] - b[0], b[3] - b[1], 1.0)
            zscale = max(1.0, 0.12 * extent / depth)
            heights = {c.layer_id: -(c.z_top_mm + c.thickness_mm / 2) * zscale for c in cu}
        self.canvas.set_layer_heights(heights)

    def _signal_label(self, name: str) -> str:
        tag = self.tags.of(name) if self.tags else None
        x = self._xnet(name)
        extra = f"  (+{len(x.nets) - 1})" if x is not None and x.is_extended else ""
        return f"{TAG_MARK.get(tag or '', '')}{name}{extra}"

    def _fill_signal_list(self) -> None:
        if self.xnets is None:
            return
        text = self.net_filter.text().strip().lower()
        tagged_only = self.only_tagged.isChecked()
        at = self.signal_list.verticalScrollBar().value()
        self.signal_list.blockSignals(True)
        self.signal_list.clear()
        for x in self.xnets.xnets:
            tag = self.tags.of(x.name) if self.tags else None
            if tagged_only and not tag:
                continue
            if text and not any(text in n.lower() for n in x.nets):
                continue
            it = QListWidgetItem(self._signal_label(x.name))
            it.setData(Qt.ItemDataRole.UserRole, x.name)
            if tag:
                it.setForeground(QColor(self._tag_colour(tag)))
            self.signal_list.addItem(it)
        self.signal_list.blockSignals(False)
        self.signal_list.verticalScrollBar().setValue(at)
        self._mark_listed()
        self._refresh_panel_page()

    def _on_signal_list_click(self, _item: QListWidgetItem) -> None:
        """A plain click, once let go of, turns the panel to the signal. With
        Ctrl or Shift, or after a drag over several, the list stays to pick more."""
        held = QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier
                                                   | Qt.KeyboardModifier.ShiftModifier)
        if not held and len(self.signal_list.selectedItems()) == 1:
            self._show_listing(False)

    def _on_signal_list_pick(self) -> None:
        self.select_many([it.data(Qt.ItemDataRole.UserRole)
                          for it in self.signal_list.selectedItems()],
                         sync_lists=False, listing=True)

    def _fill_nets_table(self) -> None:
        if self.board is None or self.xnets is None or self.tags is None:
            return
        rows = model.net_rows(self.board, self.xnets, self.tags, self.suggestions)
        self._last_rows = rows
        t = self.nets_table
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            name = _item(r.xnet)
            name.setData(Qt.ItemDataRole.UserRole + 1, r.xnet)
            t.setItem(i, 0, name)
            tag = _item(TAG_LABEL[r.tag] + (" (rule)" if r.by_rule else ""))
            if r.by_rule:
                tag.setToolTip("Chosen by a net class or a name pattern, beside this table")
            if r.tag:
                tag.setForeground(QColor(self._tag_colour(r.tag)))
            t.setItem(i, 1, tag)
            t.setItem(i, 2, _item(r.nets))
            t.setItem(i, 3, _item(r.series))
            t.setItem(i, 4, _item(r.shunts))
            t.setItem(i, 5, _item(f"{r.length_mm:.1f}", number=r.length_mm))
            t.setItem(i, 6, _item(r.layers))
            t.setItem(i, 7, _item(r.suggestion))
        t.setSortingEnabled(True)
        t.blockSignals(False)
        t.resizeColumnsToContents()
        for col, cap in ((2, 320), (3, 240), (4, 320), (6, 220)):
            if t.columnWidth(col) > cap:
                t.setColumnWidth(col, cap)
        self._apply_nets_filter()

    def _apply_nets_filter(self) -> None:
        t = self.nets_table
        text = self.nets_text.text().strip().lower()
        mode = self.nets_tag_combo.currentIndex()
        for row in range(t.rowCount()):
            name_item, tag_item = t.item(row, 0), t.item(row, 1)
            nets_item, sugg_item = t.item(row, 2), t.item(row, 7)
            if name_item is None or tag_item is None or nets_item is None or sugg_item is None:
                continue
            tag = tag_item.text()
            show = (not text or text in nets_item.text().lower()
                    or text in name_item.text().lower())
            if mode == 1:
                show = show and "," in nets_item.text()
            elif mode == 2:
                show = show and tag.startswith(TAG_LABEL[TAG_AGGRESSOR])
            elif mode == 3:
                show = show and tag.startswith(TAG_LABEL[TAG_VICTIM])
            elif mode == 4:
                show = show and not tag
            elif mode == 5:
                show = show and bool(sugg_item.text())
            show = show and self.nets_filter.accepts(row)
            t.setRowHidden(row, not show)
        self._show_table_selection()

    def _table_selected_xnets(self) -> list[str]:
        """The selected signals on show: Ctrl+A and Shift+click also select
        the rows a filter hides, which nobody meant to tag."""
        out = []
        for idx in sorted(self.nets_table.selectionModel().selectedRows(),
                          key=lambda i: i.row()):
            it = self.nets_table.item(idx.row(), 0)
            if it is not None and not self.nets_table.isRowHidden(idx.row()):
                out.append(it.data(Qt.ItemDataRole.UserRole + 1))
        return out

    def _show_table_selection(self) -> None:
        """What the tag buttons under the table would tag."""
        names = self._table_selected_xnets()
        self.nets_selected.setText(plain(
            "Select signals in the table to tag them." if not names else
            f"{names[0] if len(names) == 1 else f'{len(names)} signals'} selected. Tag as:"))
        for b in self.nets_tag_btns.values():
            b.setEnabled(bool(names))

    def _tag_table_selection(self, tag: str | None) -> None:
        if names := self._table_selected_xnets():
            self.retag(names, tag)

    def _on_nets_table_pick(self) -> None:
        self._show_table_selection()
        names = self._table_selected_xnets()
        if len(names) > 1:
            self.select_many(names, sync_lists=False)
            return
        name = names[0] if names else None
        if name is not None and (name != self.selected or self.selected_many):
            self.select(name)

    def _on_nets_table_double(self, _row: int, _col: int) -> None:
        self.tabs.setCurrentWidget(self.board_page)
        self._zoom_to_selected()

    # --- coupling scan ------------------------------------------------------------

    def show_violations(self, points: list[tuple[float, float]]) -> None:
        self.canvas.violations = list(points)
        self.canvas.focus_violation = None
        self.canvas_controls.place()
        self.canvas.update()

    def _on_coupling_pair(self, aggressor: str, victim: str) -> None:
        res = self.coupling_tab.result
        if not aggressor or res is None:
            self.coupling_pair = None
            self.canvas.overlay_lines = np.zeros((0, 2), np.float32)
        elif self._run_queue.running:
            return      # a table picking its first row as it fills, not the user
        else:
            from fysa.coupling import overlay_lines
            self.coupling_pair = (aggressor, victim)
            pr = res.coupling.pair(aggressor, victim)
            self.canvas.overlay_lines = overlay_lines(pr.stretches if pr else [])
            if pr is not None and pr.stretches:
                xs = [c for s_ in pr.stretches for c in (s_.a0[0], s_.a1[0], s_.v0[0], s_.v1[0])]
                ys = [c for s_ in pr.stretches for c in (s_.a0[1], s_.a1[1], s_.v0[1], s_.v1[1])]
                pad = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.15 + 1.0
                self.canvas.fit((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
        self._refresh_canvas()

    def show_findings(self, findings: list) -> None:
        """Ring the Board check's open findings on the board."""
        self.show_violations([p for f in findings for p in f.spots])

    def _on_finding(self, f) -> None:
        """A Board check finding picked: select its signals, mark its copper
        and zoom to it, or to the worst place of a wide group."""
        if self.board is None or self._run_queue.running:
            return
        names = [self.xnets.of(n).name for n in f.nets
                 if self.xnets is not None and n in self.board.nets
                 and self.board.net_role(n) == NET_SIGNAL]
        self.coupling_pair = None
        self.select_many(names)
        pts = [p for line in f.lines for p in zip(line, line[1:], strict=False)]
        self.canvas.overlay_lines = np.asarray(pts, np.float32).reshape(-1, 2)
        self.canvas.focus_violation = (f.x, f.y)
        xs = [f.x, *(p[0] for p in f.spots), *(p[0] for line in f.lines for p in line)]
        ys = [f.y, *(p[1] for p in f.spots), *(p[1] for line in f.lines for p in line)]
        box = (min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2)
        if max(box[2] - box[0], box[3] - box[1]) > 30:
            box = (f.x - 4, f.y - 4, f.x + 4, f.y + 4)
        self.canvas.fit(box)
        self._refresh_canvas()

    def board_check_stale(self) -> None:
        """Nets or parts were sorted by hand: only Board check used that."""
        if self._tab_check in self._results_state:
            self._results_state[self._tab_check] = "stale"
            self._refresh_tab_strip_state()

    def _on_whatifs_changed(self, scenarios: list[dict]) -> None:
        if self.project is not None:
            self.project.what_ifs = scenarios
            self._save_project()

    def _on_impedance_pick(self, net: str) -> None:
        if self.xnets is None or self._run_queue.running:
            return
        try:
            self.select(self.xnets.of(net).name, net)
        except KeyError:
            self.select(None, net)

    def _mark_listed(self) -> None:
        """Mark what is selected in the list of signals."""
        names = set(self.selection_names())
        self.signal_list.blockSignals(True)
        self.signal_list.setCurrentItem(None)  # ty: ignore[invalid-argument-type]
        self.signal_list.clearSelection()
        for i in range(self.signal_list.count()):
            it = self.signal_list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) in names:
                it.setSelected(True)
                if it.data(Qt.ItemDataRole.UserRole) == self.selected:
                    self.signal_list.setCurrentItem(it, QItemSelectionModel.SelectionFlag.Select)
                    self.signal_list.scrollToItem(it)
        self.signal_list.blockSignals(False)

    def _sync_lists_to_selection(self) -> None:
        names = set(self.selection_names())
        if not self._listing:                    # the list is where they are being picked
            self._mark_listed()
        t = self.nets_table
        t.blockSignals(True)
        t.clearSelection()
        mode = t.selectionMode()
        t.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for row in range(t.rowCount()):
            it = t.item(row, 0)
            if it is not None and it.data(Qt.ItemDataRole.UserRole + 1) in names:
                t.selectRow(row)
                if it.data(Qt.ItemDataRole.UserRole + 1) == self.selected:
                    t.scrollToItem(it)
        t.setSelectionMode(mode)
        t.blockSignals(False)
        self._show_table_selection()

    def _zoom_to_selected(self) -> None:
        x = self._xnet(self.selected)
        if x is None or self.copper is None:
            return
        b = model.xnet_bounds(self.copper, x)
        if b is not None:
            self.canvas.fit(b)

    # --- canvas ----------------------------------------------------------------

    def _on_ortho(self, on: bool) -> None:
        save_view_option("ortho", on)
        self.canvas.set_projection("orthographic" if on else "perspective")

    def _on_board_origin(self, on: bool) -> None:
        save_view_option("board_origin", on)
        self.canvas.show_board_origin = on
        self.canvas.update()

    def _on_via_spans(self, on: bool) -> None:
        save_view_option("via_spans", on)
        self.canvas.show_via_spans = on
        self.canvas.update()

    def _on_captions(self, on: bool) -> None:
        save_view_option("captions", on)
        self.canvas_controls.place()

    def _on_scale_bar(self, on: bool) -> None:
        from fysa.viewer.prefs import save_show_scale_bar
        save_show_scale_bar(on)
        self.canvas.show_scale_bar = on
        self.canvas.update()

    def _realistic_option(self) -> str:
        """Copper remembers its own choice of layers or realistic board, so
        picking it shows the layers' colours even with the board realistic
        under the tags."""
        return "realistic_copper" if self.colour_mode() == bc.MODE_COPPER else "realistic"

    def _follow_realistic(self, *_args) -> None:
        self.realistic_act.setChecked(view_option(self._realistic_option()))

    def _on_realistic(self, on: bool) -> None:
        save_view_option(self._realistic_option(), on)
        self.scene.update()

    def _on_bodies(self, on: bool) -> None:
        save_view_option("bodies", on)
        self.scene.update()

    def _on_model_colours(self, on: bool) -> None:
        save_view_option("model_colours", on)
        self.scene.update()

    def _on_look(self, key: str, combo: QComboBox) -> None:
        save_view_choice(key, combo.currentData())
        self.scene.update()

    def sync_scene_panels(self, realistic: bool) -> None:
        """Board Features lists the rows of the board as it is drawn, and the
        3D models section shows with the bodies."""
        self.features_panel.setVisible(not realistic)
        self.realistic_panel.setVisible(realistic)
        show_section(self.models_section, self.models_body,
                     self.scene.bodies_wanted() and bool(self.scene.bodies()))

    def flip_board(self) -> None:
        """Turn the board over; the framing and the layers shown stay."""
        self.canvas.flip_board()

    def _follow_board_side(self) -> None:
        """The view went to the other side of the board (turned over, orbited or
        by the view cube): with an outer layer selected, select the one now
        facing the view. An inner layer stays selected, and a hidden layer is
        never shown."""
        side = self.canvas.from_bottom
        if side == self._board_side:
            return
        self._board_side = side
        order = self.canvas.layer_order
        if (len(order) > 1 and self.canvas.active_layer in (order[0], order[-1])
                and {order[0], order[-1]} <= self.canvas.visible_layers):
            near = order[0] if side else order[-1]
            self.layers_panel.set_active(near)
            self._on_active_layer(near)

    def _pick_layers(self) -> list[int]:
        if self.scene.realistic_shown():
            near = self.canvas.near_layer()      # all there is to see
            return [near] if near is not None else []
        vis = self.canvas.near_first_layers()
        act = self.canvas.active_layer
        if act in vis:
            vis.remove(act)
            vis.insert(0, act)
        return vis

    def _on_canvas_click(self, x: float, y: float) -> None:
        if self.board is None or self.copper is None or self.xnets is None:
            return
        self.canvas.link_points.clear()
        self.canvas.link_tris.clear()
        if not self.canvas.click_ctrl:
            self.canvas.find_point = None        # a click is a new selection: Find's ring goes
        for lid in self._pick_layers():
            net = self.copper.net_at(lid, x, y)
            if net is None:
                continue
            try:
                xn = self.xnets.of(net).name
            except KeyError:
                xn = None
            ref = segment_at(self.board, lid, net, x, y) if net else None
            from fysa.viewer.board_link import follow_board
            pin = model.pin_at(self.board, lid, x, y)
            follow_board(self, ref, pin, net, x, y)
            if self.canvas.click_shift:
                self._pick_segment(ref, xn, x)
                return
            if self.canvas.click_ctrl and xn is not None:
                self.toggle_in_selection(xn)
                if self.selected_many:           # the panel lists them
                    self._open_trace_panel(x)
                return
            self.selected_pin = None             # a click beside a pad lets go of it
            self.select(xn, net, pin)
            if ref is not None and self.board.net_role(net) != NET_SIGNAL:
                self._pick_segment(ref, xn, x)
            elif ref is not None or (net and net_segments(self.board, net)):
                self._open_trace_panel(x)
            return
        if not (self.canvas.click_ctrl or self.canvas.click_shift):
            self.clear_selection()

    def _on_canvas_box(self, x0: float, y0: float, x1: float, y1: float,
                       touching: bool, add: bool, toggle: bool) -> None:
        """A box dragged on the 2D board selects the signals in it, in place of
        the selection; Shift adds them to it, Ctrl adds or takes out each."""
        if self.board is None or self.copper is None or self.xnets is None:
            return
        found = model.signals_in_box(self.board, self.xnets, self._pick_layers(),
                                     (x0, y0, x1, y1), touching)
        if not found:
            self.statusBar().showMessage(
                "The box touched no signal trace." if touching else
                "No signal has its traces wholly inside the box. Drag from right to left to take "
                "every one it touches.", 5000)
            if not (add or toggle):
                self.clear_selection()
            return
        self.canvas.link_points.clear()
        self.canvas.link_tris.clear()
        if add or toggle:
            before = self.selection_names()
            drop = set(found) & set(before) if toggle else set()
            found = [n for n in dict.fromkeys([*before, *found]) if n not in drop]
        else:
            self.canvas.find_point = None
        self.select_many(found)
        if found:
            self._open_trace_panel((x0 + x1) / 2)

    def _pick_segment(self, ref, xnet: str | None, x: float) -> None:
        """Shift+click: add the segment to the ones picked, or take it out;
        with Ctrl too, every segment from the last one picked to it."""
        if ref is None:
            self.statusBar().showMessage("There is no trace segment here to pick.", 4000)
            return
        if ref.net != self.trace_panel.net:
            self.selected_pin = None
            self.select(xnet, ref.net)
        self._show_listing(False)
        self.trace_panel.toggle_segment(ref, run=self.canvas.click_ctrl)
        self._open_trace_panel(x)

    def hover_text(self, x: float, y: float) -> str | None:
        """The cursor tooltip's text at world ``(x, y)``, or None."""
        if self.board is None or self.copper is None:
            return None
        info = model.hover_info(self.board, self.copper, self._pick_layers(), x, y,
                                self.xnets, self.tags)
        if info is None:
            return None
        z0 = None
        if info.width_mm is not None:
            key = (info.net, info.layer_id, round(info.width_mm, 4))
            z0 = next((r.z0 for r in self.imp_tab.rows
                       if (r.net, r.layer_id, r.width_mm) == key), None)
        return info.text(z0)

    def _show_hover_tip(self) -> None:
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QToolTip
        if self._hover_xy is None or not self.tooltip_act.isChecked():
            return
        if not self.canvas.underMouse() or self.canvas.box_dragging:
            return
        text = self.hover_text(*self._hover_xy)
        if text:
            QToolTip.showText(QCursor.pos(), plain(text), self.canvas)
        else:
            QToolTip.hideText()

    def _on_canvas_hover(self, x: float, y: float) -> None:
        self._hover_xy = (x, y)
        if self.tooltip_act.isChecked():
            from PySide6.QtWidgets import QToolTip
            QToolTip.hideText()
            self._hover_timer.start()
        text = f"x {x:.3f}  y {y:.3f} mm"
        if self.copper is not None:
            for lid in self._pick_layers():
                net = self.copper.net_at(lid, x, y)
                if net is not None:
                    name = (self.board.stackup.layer(lid).name
                            if self.board and self.board.stackup.has_layer(lid) else lid)
                    text += f"   {net or '(no net)'} on {name}"
                    break
        self.pos_label.setText(plain(text))

    # --- stackup ----------------------------------------------------------------

    def _apply_stackup(self, overrides: dict[str, dict[str, float]]) -> None:
        """Make *overrides* the project's stackup changes. The impedances
        rest on them, and every other result."""
        if self.board is None or self.project is None:
            return
        self.project.stackup_overrides = {k: dict(v) for k, v in overrides.items()}
        self.board.set_stackup_overrides(self.project.stackup_overrides)
        self._save_project()
        self.imp_tab.set_board(self.board)
        self._mark_results_stale()
        # Not now: the table may be in the middle of the edit that called this.
        QTimer.singleShot(0, self, self.stackup_tab.fill)

    # --- settings ---------------------------------------------------------------

    def _fill_rules(self) -> None:
        r = self._rules()
        self.max_r_edit.setText("" if r.max_series_ohm is None else f"{r.max_series_ohm:g}")
        self.min_c_edit.setText("" if r.min_series_farad is None else f"{r.min_series_farad:g}")
        self._show_settings_status()

    def _on_apply_rules(self) -> None:
        if self.project is None:
            return
        rules: dict[str, float | None] = {}
        for key, edit in (("max_series_ohm", self.max_r_edit),
                          ("min_series_farad", self.min_c_edit)):
            text = edit.text().strip()
            if not text:
                rules[key] = None
                continue
            try:
                rules[key] = parse_si_value(text)
            except ValueError:
                QMessageBox.warning(self, "FYSA", plain(f"{text!r} is not a value."))
                return
        self.project.xnet_rules = rules
        self._show_settings_status()
        self._save_project()
        self._mark_results_stale()
        self._recompute_xnets()
        self._refresh_all()
        log.info("Extended nets rebuilt: %d extended",
                 sum(1 for x in self.xnets.xnets if x.is_extended) if self.xnets else 0)

    def _fill_variants(self) -> None:
        self.variant_combo.clear()
        if self.design is None or self.project is None:
            return
        pv = read_variants(self.design)
        tool = TOOL_NAMES[self.board.kind if self.board is not None else ALTIUM]
        default = f"{tool} default: {pv.current or '[No Variations]'}"
        self.variant_combo.addItem(default, None)
        self.variant_combo.addItem("[No Variations]", "")
        for name in pv.names:
            self.variant_combo.addItem(name, name)
        idx = self.variant_combo.findData(self.project.variant)
        self.variant_combo.setCurrentIndex(max(idx, 0) if self.project.variant is not None else 0)
        self._show_settings_status()

    def _on_variant(self, index: int) -> None:
        if self.project is None:
            return
        value = self.variant_combo.itemData(index)
        if value == self.project.variant:
            return
        self.project.variant = value
        self._save_project()
        self._reload(clean=False)

    def apply_theme(self) -> None:
        """After a theme switch: what the theme's stylesheet does not reach."""
        sync_theme_controls(self.theme_combo, self.scheme_combo)
        self._show_settings_status()
        self.whatif_tab.refresh()
        if self.project is not None:
            self._refresh_all()

    def _update_colour_buttons(self) -> None:
        for tag, b in self.colour_btns.items():
            c = self._tag_colour(tag)
            b.setText(c)
            b.setIcon(_swatch(c, 14))

    def _on_pick_colour(self, tag: str) -> None:
        c = QColorDialog.getColor(QColor(self._tag_colour(tag)), self,
                                  f"{TAG_LABEL[tag]} colour")
        if c.isValid():
            save_tag_colour(tag, c.name())
            self._update_colour_buttons()
            self._refresh_all()

    # --- signals menu -----------------------------------------------------------

    def _on_suggest(self) -> None:
        if not self.suggestions:
            QMessageBox.information(self, "Suggest Aggressors",
                                    "No untagged signal has an SPI or clock name.")
            return
        listing = "\n".join(f"{s.xnet}  ({s.reason})" for s in self.suggestions[:40])
        more = (f"\n… and {len(self.suggestions) - 40} more"
                if len(self.suggestions) > 40 else "")
        box = QMessageBox(self)
        box.setWindowTitle("Suggest Aggressors")
        box.setText(plain(f"{len(self.suggestions)} untagged signals have SPI or clock names. "
                    "Tag them all as aggressors?"))
        box.setDetailedText(listing + more)
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.No)
        if box.exec() == QMessageBox.StandardButton.Yes:
            self.tag_many([s.xnet for s in self.suggestions], TAG_AGGRESSOR)

    def _on_clear_tags(self) -> None:
        if self.project is None or not self.project.net_tags:
            return
        if QMessageBox.question(self, "Clear All Tags",
                                plain(f"Remove all {len(self.project.net_tags)} tags?")) \
                != QMessageBox.StandardButton.Yes:
            return
        self.project.net_tags.clear()
        self._recompute_tags()
        self._save_project()
        self._refresh_all()

    def _on_about(self) -> None:
        from fysa.viewer.about import show_about
        show_about(self)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not getattr(self, "_icon_applied", False):
            self._icon_applied = True
            apply_window_icon(self)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        watch = getattr(self, "design_watch", None)
        if watch is not None:
            watch.position()      # the design-changed chip, at the menu bar's end

    def statusBar(self):  # noqa: N802 (Qt override)
        """Messages show as toasts over the bottom-right of the tab pages
        (FYPA's :mod:`toast`): a real status bar would keep its strip along
        the bottom of the window, taking that height from the board."""
        bar = getattr(self, "_toast_bar", None)
        if bar is None:
            from fysa.viewer.fypa_copies.toast import ToastBar
            bar = self._toast_bar = ToastBar(self)
        return bar

    def notify(self, text: str, timeout_ms: int = 15000) -> None:
        """A message on a card of its own, not replaced by the next status
        message (a run finishing, a design reloaded)."""
        self.statusBar().notify(text, timeout_ms)

    def closeEvent(self, ev) -> None:
        if self.spacemouse is not None:
            self.spacemouse.shutdown()
        if self._thread is not None:
            self._thread.quit()
            if not self._thread.wait(2000) and self._worker is not None:
                _outlive_window(self._thread, self._worker)
        self.trace_panel.shutdown()
        if self.solve3d is not None:
            self.solve3d.shutdown()
        self._run_queue.cancel()
        self.whatif_tab.shutdown()
        self.stackup_tab.shutdown()
        self._flush_view_save()
        super().closeEvent(ev)

    # Themed text colour for labels that need it.
    @staticmethod
    def theme_colour(key: str) -> str:
        return _T()[key]
