# Adapted from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/setup_tabs.py (StackupTab) at
# commit 12d6dd6: Dk, Df and delay in place of the thermal materials. AGPL-3.0-or-later; see NOTICE.
"""The Stackup tab: the plies in a tinted table beside a cross-section drawn
to scale, with the whole board's figures above.

A thickness, Dk or Df typed here overrides the design's value, and a material
picked from the library (:mod:`fysa.materials`) sets Dk and Df. An edit to a
row of a selection of several is made to every row of it (the key below the
table selects the plies of a kind, or those that differ from their mirror),
and with Auto mirror on to each one's mirror too.

The tab works out the overrides and hands them on (:attr:`StackupTab.edited`);
the window applies and saves them, then calls :meth:`StackupTab.fill`.
"""
from __future__ import annotations

import html
import logging
import math
import re
from collections.abc import Callable, Mapping, Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
)
from fysa.materials import LIBRARY, Material, find
from fysa.solver2d.board_xsec import (
    WIDTH_RANGE_MM,
    build_trace_section,
    width_for_impedance,
)
from fysa.solver2d.lines import C_LIGHT
from fysa.stackup import OZ_MM, CopperLayer, Ply, Stackup, build_stackup
from fysa.viewer.fypa_copies.table_export import TableCsvExport
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.widgets import HelpBadge
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.sim_worker import BackgroundRun
from fysa.viewer.stackup_view import (
    ASYM_KEY,
    ASYM_ROLE,
    EDITED_ROLE,
    KIND_ROLE,
    SUFFIX_ROLE,
    TYPED_ROLE,
    CrossSection,
    DrawnPly,
    KindKey,
    PlyTable,
    StackupDelegate,
    copper_oz,
)
from fysa.viewer.toggle_switch import ToggleSwitch

log = logging.getLogger(__name__)

#: Mirror plies whose values differ by less than this share of the larger
#: (thicknesses: or by under :data:`SYMMETRY_ABS_MM`) count as the same.
SYMMETRY_REL = 0.01
SYMMETRY_ABS_MM = 0.0005

#: In the project's viewer settings: True while Auto mirror is on.
AUTO_MIRROR_KEY = "stackup_auto_mirror"

#: The impedance the trace width column is for.
WIDTH_OHM = 50.0

_NAMES = {"thickness_mm": "Thickness", "dk": "Dk", "df": "Df"}
_LENGTH = re.compile(r"([^a-zµμ\"]+)([a-zµμ\"]*)")
_MM_PER = {"": 1.0, "mm": 1.0, "um": 1e-3, "µm": 1e-3, "μm": 1e-3, "mil": 0.0254,
           "mils": 0.0254, "thou": 0.0254, "in": 25.4, '"': 25.4, "oz": OZ_MM}


def parse_value(key: str, text: str) -> float:
    """What was typed for ``thickness_mm`` (mm, or with its unit: ``4mil``,
    ``35um``, ``1oz``), ``dk`` or ``df``. Raises ValueError saying what the
    value has to be."""
    text = text.strip().lower().replace(",", ".")
    scale: float | None = 1.0
    if key == "thickness_mm":
        m = _LENGTH.fullmatch(text)
        scale = _MM_PER.get(m[2]) if m else None
        text = m[1] if m else text
    try:
        v = float(text) * scale if scale is not None else math.nan
    except ValueError:
        v = math.nan
    if key == "thickness_mm":
        ok, need = v > 0, "a positive number of mm (or with its unit: 0.035mm, 1.4mil, 1oz)"
    elif key == "dk":
        ok, need = v >= 1, "a number of 1 or more"
    else:
        ok, need = 0 <= v < 1, "a number from 0 up to 1, such as 0.02"
    if not ok or not math.isfinite(v):
        raise ValueError(f"{_NAMES[key]} is {need}.")
    return v


def ply_delay(dk: float) -> float:
    """Delay in ps/mm of a wave wholly inside a dielectric of *dk*."""
    return math.sqrt(dk) / C_LIGHT * 1e9


def _same(a: float | None, b: float | None, tol: float = 0.0) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= max(tol, SYMMETRY_REL * max(abs(a), abs(b)))


def symmetry_mismatches(plies: Sequence[Ply]) -> list[tuple[int, int, tuple[str, ...]]]:
    """Mirror pairs that differ: ``(i, j, what)`` with *j* the mirror of *i*
    (the first ply with the last, and so on inwards; a middle ply has none)
    and *what* naming ``"kind"``, or ``"thickness_mm"``, ``"dk"`` and / or
    ``"df"``."""
    out = []
    n = len(plies)
    for i in range(n // 2):
        a, b = plies[i], plies[n - 1 - i]
        if a.kind != b.kind:
            what = ["kind"]
        else:
            what = [] if _same(a.thickness_mm, b.thickness_mm, SYMMETRY_ABS_MM) \
                else ["thickness_mm"]
            what += [k for k in ("dk", "df") if not _same(getattr(a, k), getattr(b, k))]
        if what:
            out.append((i, n - 1 - i, tuple(what)))
    return out


def _shown(key: str, value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.2f}" if key == "dk" else f"{value:.4f}"


def _plies(n: int) -> str:
    return f"{n} {'ply' if n == 1 else 'plies'}"


def _width_job(*, stack: Stackup, layer_id: int, progress
               ) -> tuple[Stackup, int, float | None]:
    return stack, layer_id, width_for_impedance(stack, layer_id, WIDTH_OHM)


class _Tile(QFrame):
    """One figure of the summary strip."""

    def __init__(self, caption: str, tip: str, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setToolTip(plain(tip))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(0)
        self.caption = QLabel(caption)
        themed_style(self.caption, lambda t: f"color: {t['fg_muted']}")
        self.value = QLabel("-")
        self.value.setTextFormat(Qt.TextFormat.RichText)
        f = self.value.font()
        f.setPointSizeF(f.pointSizeF() * 1.3)
        self.value.setFont(f)
        self._last = ("-", "", False)
        lay.addWidget(self.caption)
        lay.addWidget(self.value)

    def apply_theme(self) -> None:
        self.set(*self._last)

    def set(self, value: str, unit: str = "", warn: bool = False) -> None:
        self._last = (value, unit, warn)
        t = _T()
        text = html.escape(value)
        if warn:
            text = f"<span style='color: {t['warn']}'>{text}</span>"
        if unit:
            text += (f" <span style='font-size: small; color: {t['fg_muted']}'>"
                     f"{html.escape(unit)}</span>")
        self.value.setText(text)


class StackupTab(QWidget):
    """The plies, drawn beside the table as a cross-section, with the whole
    board's figures above. *window* gives the board, the project and the
    design."""

    #: The project's new stackup overrides: ply name -> key -> value.
    edited = Signal(dict)
    COLS = ["Ply", "Thickness (mm)", "Material", "Dk", "Df", "Delay (ps/mm)",
            "Depth (mm)", f"{WIDTH_OHM:g} Ω width (mm)", "Notes"]
    C_PLY, C_TH, C_MAT, C_DK, C_DF, C_DELAY, C_DEPTH, C_WIDTH, C_NOTES = range(9)
    KEYS = {C_TH: "thickness_mm", C_DK: "dk", C_DF: "df"}

    def __init__(self, window, notify: Callable[[str], None], parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self._notify = notify
        self._filling = False
        self._plies: list[Ply] = []
        #: Rows whose ply differs from its mirror.
        self._asym_rows: set[int] = set()
        #: The stack the widths are for, those found so far (None: no width
        #: gives the impedance) and the layers still to do.
        self._width_stack: Stackup | None = None
        self._widths: dict[int, float | None] = {}
        self._width_todo: list[int] = []
        self._width_now: int | None = None
        self.width_run = BackgroundRun(self)
        lay = QVBoxLayout(self)

        strip = QHBoxLayout()
        self.t_copper = _Tile("Copper layers", "Copper layers in the stack, and how many the "
                              "design marks as planes")
        self.t_total = _Tile("Total thickness", "Every ply added up, masks included")
        self.t_dk = _Tile("Dielectric Dk", "The lowest and highest Dk between the copper layers "
                          "(soldermask left out)")
        self.t_assumed = _Tile("On an assumed Dk", "Plies the design stores no Dk for. FYSA uses "
                               "4.5 for a dielectric and 3.5 for soldermask until you type one")
        self.t_no_df = _Tile("Without a Df", "Plies the design stores no loss tangent for. "
                             "Losses use that of the plies beside the same copper, or 0.02 "
                             "(standard FR-4) when none has one")
        self.t_symmetry = _Tile("Symmetry", "")
        for tile in (self.t_copper, self.t_total, self.t_dk, self.t_assumed, self.t_no_df,
                     self.t_symmetry):
            strip.addWidget(tile, 1)
        lay.addLayout(strip)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        lay.addLayout(buttons)

        body = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(self._build_section())
        body.addWidget(self._build_table())
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([250, 900])
        lay.addWidget(body, 1)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        themed_style(self.notes, lambda t: f"color: {t['fg_muted']}")
        lay.addWidget(self.notes)

        self.mirror_btn = ToggleSwitch("Auto mirror")
        self.mirror_btn.setToolTip(plain(
            "While on, a value you change (or put back with ↺) is changed on the ply's "
            "mirror too: the first ply with the last, and so on inwards. A mirror of another "
            "kind is left as it is, and the middle ply of an odd stack has none. Kept with "
            "the project."))
        self.mirror_btn.toggled.connect(self._on_mirror_toggled)
        buttons.addWidget(self.mirror_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        # A setting, apart from the two actions after it.
        buttons.addSpacing(12)
        self.reset_btn = QPushButton("Reset values")
        self.reset_btn.setToolTip("Put the design's thickness, Dk and Df back on every ply")
        self.reset_btn.clicked.connect(self.reset_all)
        buttons.addWidget(self.reset_btn)
        self.export = TableCsvExport(
            self.table, name="Stackup",
            numeric_cols=(self.C_TH, self.C_DK, self.C_DF, self.C_DELAY, self.C_DEPTH,
                          self.C_WIDTH),
            cell_text={self.C_PLY: lambda it: f"{it.text()} ({it.data(KIND_ROLE)})"},
            file_stem=lambda: window.design.stem if window.design else "design",
            start_dir=lambda: str(window.design.parent) if window.design else "",
            notify=notify)
        buttons.addWidget(self.export.make_button())

    def _build_section(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 6, 0)
        head.addWidget(QLabel("Cross-section"), 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        head.addWidget(HelpBadge(
            f"To scale; plies too thin to see are drawn {CrossSection.MIN_PX} px thick. "
            "Click a ply to select its row, Ctrl-click to add it to the selection or take "
            "it out; hover one for its name and thickness."), 0, Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(head)
        self.section = CrossSection()
        self.section.plyClicked.connect(self.select_row)
        self.section.plyToggled.connect(self._toggle_row)
        lay.addWidget(self.section, 1)
        return w

    def _build_table(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        t = self.table = PlyTable(0, len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.setItemDelegate(StackupDelegate(self.C_PLY, self.KEYS, self._reset_cell, t,
                                          menu_col=self.C_MAT, menu=self._material_menu))
        t.itemChanged.connect(self._on_edit)
        t.itemSelectionChanged.connect(self._on_selection)
        again = "Clear it to put the design's value back"
        tips = {self.C_TH: "Double-click to type a thickness (with a unit if you like: 0.035mm, "
                           f"1.4mil, 1oz). {again}. Copper also shows its weight",
                self.C_MAT: "Click a dielectric's to pick a material from the library, which "
                            "sets its Dk and Df. You can still type your own",
                self.C_DK: f"Relative permittivity. Double-click to type one. {again}",
                self.C_DF: f"Loss tangent. Double-click to type one. {again}",
                self.C_DELAY: "Delay of a wave wholly inside the ply's material: √Dk over the "
                              "speed of light. An outer trace is faster, because part of its "
                              "field is in air; the Impedance tab gives each trace's own delay",
                self.C_DEPTH: "From the top face of the top copper down to the ply's top face",
                self.C_WIDTH: f"The trace width that gives {WIDTH_OHM:g} Ω single-ended on each "
                              "copper layer, from the field solver, worked out again when the "
                              "stack changes. The copper layers next to it are taken as solid "
                              "planes. Blank on a layer the design marks as a plane",
                self.C_NOTES: "Copper: its plane net, and the dielectric to the copper layers "
                              "next to it"}
        for c, tip in tips.items():
            head = QTableWidgetItem(self.COLS[c])
            head.setToolTip(plain(tip))
            t.setHorizontalHeaderItem(c, head)
        lay.addWidget(t, 1)
        self.key = KindKey()
        self.key.picked.connect(self._on_key)
        lay.addWidget(self.key)
        return w

    # --- selection --------------------------------------------------------------

    def select_row(self, row: int) -> None:
        """Select the one row *row*."""
        if 0 <= row < self.table.rowCount():
            self.table.select_rows({row}, row)
            item = self.table.item(row, self.C_PLY)
            if item is not None:
                self.table.scrollToItem(item)

    def _toggle_row(self, row: int) -> None:
        """Add *row* to the selection, or take it out."""
        self.table.select_rows(self.table.selected_rows() ^ {row}, row)

    def _key_rows(self, key: str) -> set[int]:
        """The rows a key entry stands for: the plies of a kind, or those
        that differ from their mirror."""
        if key == ASYM_KEY:
            return set(self._asym_rows)
        return {r for r, p in enumerate(self._plies) if p.kind == key}

    def _on_key(self, key: str, add: bool) -> None:
        """A click on the key selects its plies (again: clears the
        selection); a Ctrl-click adds them or, all in already, takes them
        out."""
        rows = self._key_rows(key)
        sel = self.table.selected_rows()
        if add:
            new = sel - rows if rows <= sel else sel | rows
        else:
            new = set() if sel == rows else rows
        self.table.select_rows(new, self.table.currentRow())

    def _on_selection(self) -> None:
        if self._filling:
            return
        rows = self.table.selected_rows()
        self.section.set_selected(rows)
        entries = {k: self._key_rows(k) for k, _name in KindKey.ENTRIES}
        self.key.set_state((k for k, r in entries.items() if r and r <= rows),
                           (k for k, r in entries.items() if r))

    # --- what it shows ------------------------------------------------------------

    def fill(self) -> None:
        w = self.main
        if w.board is None or w.project is None:
            return
        # The selection outlives the refill an edit brings: kept by ply name.
        names = [p.name for p in self._plies]
        keep = {names[r] for r in self.table.selected_rows()}
        cur = self.table.currentRow()
        cur_name = names[cur] if 0 <= cur < len(names) else None
        stack = w.board.stackup
        plies = self._plies = list(stack.plies)
        design = {p.name: p for p in build_stackup(w.board.extract).plies}
        mismatches = symmetry_mismatches(plies)
        mirror: dict[int, tuple[Ply, tuple[str, ...]]] = {}
        for i, j, what in mismatches:
            mirror[i], mirror[j] = (plies[j], what), (plies[i], what)
        self._asym_rows = set(mirror)
        layers = {c.layer_id: c for c in stack.copper}
        if stack != self._width_stack:
            self._width_stack, self._widths = stack, {}
            self._width_todo = [c.layer_id for c in stack.copper if not c.is_plane] \
                if len(stack.copper) > 1 else []

        self._filling = True
        self.mirror_btn.setChecked(bool(w.project.viewer_settings.get(AUTO_MIRROR_KEY)))
        t = self.table
        t.setRowCount(len(plies))
        for r, p in enumerate(plies):
            self._fill_row(r, p, design.get(p.name), mirror.get(r),
                           self._note(p, layers.get(p.layer_id), stack))
        t.resizeColumnsToContents()
        t.resizeRowsToContents()
        t.horizontalHeader().setSectionResizeMode(self.C_NOTES, QHeaderView.ResizeMode.Stretch)
        self.section.set_plies([DrawnPly(p.name, p.kind, p.thickness_mm, i in mirror)
                                for i, p in enumerate(plies)])
        rows = [r for r, p in enumerate(plies) if p.name in keep]
        t.select_rows(rows, next((r for r in rows if plies[r].name == cur_name), None))
        self._fill_figures(stack, mismatches)
        self._filling = False
        self._on_selection()
        self._next_width()

    # --- the width column ---------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self._next_width()

    def _next_width(self) -> None:
        """Work out the next layer's width in the background, while the tab
        is on screen."""
        if self._width_todo and self.isVisible() and not self.width_run.busy:
            self._width_now = self._width_todo.pop(0)
            self.width_run.start(_width_job, stack=self._width_stack,
                                 layer_id=self._width_now)

    def _on_progress(self, _msg: str) -> None:
        pass

    def _on_done(self, result: tuple[Stackup, int, float | None]) -> None:
        stack, lid, width = result
        if stack is not self._width_stack:
            return                      # the stack has changed since
        self._widths[lid] = width
        row = next(r for r, p in enumerate(self._plies)
                   if p.kind == STACK_PLY_COPPER and p.layer_id == lid)
        self._filling = True
        self.table.setItem(row, self.C_WIDTH, self._width_item(self._plies[row]))
        self._filling = False

    def _on_failed(self, _msg: str) -> None:
        """The worker has logged why."""
        for r, p in enumerate(self._plies):
            if p.kind == STACK_PLY_COPPER and p.layer_id == self._width_now \
                    and p.layer_id not in self._widths and self._width_now not in self._width_todo:
                self._filling = True
                it = self._item("failed", p.kind)
                it.setToolTip("The field solver gave no answer: see the Messages tab")
                self.table.setItem(r, self.C_WIDTH, it)
                self._filling = False

    def _on_finished(self) -> None:
        self._next_width()

    def shutdown(self) -> None:
        """Start no more widths and wait for the one under way."""
        self._width_todo = []
        self.width_run.wait(10)

    def _width_item(self, p: Ply) -> QTableWidgetItem:
        stack, lid = self._width_stack, p.layer_id
        if stack is None or p.kind != STACK_PLY_COPPER or len(stack.copper) < 2 \
                or stack.layer(lid).is_plane:
            text, width, tip = "", None, ""
        elif lid not in self._widths:
            text, width, tip = "…", None, "Being worked out"
        else:
            width = self._widths[lid]
            text = "none" if width is None else f"{width:.3f}"
            if width is None:
                tip = (f"No width from {WIDTH_RANGE_MM[0]:g} to {WIDTH_RANGE_MM[1]:g} mm gives "
                       f"{WIDTH_OHM:g} Ω on this layer")
            else:
                ts = build_trace_section(stack, lid, (width,))
                tip = (f"{WIDTH_OHM:g} Ω {ts.kind} on {p.name}, with {' and '.join(ts.refs)} "
                       f"taken as solid plane{'s' if len(ts.refs) > 1 else ''}")
        it = self._item(text, p.kind, width)
        it.setData(Qt.ItemDataRole.TextAlignmentRole,
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        it.setToolTip(plain(tip))
        return it

    # --- its rows and figures -------------------------------------------------------

    @staticmethod
    def _note(p: Ply, layer: CopperLayer | None, stack: Stackup) -> str:
        """Copper: its plane net and the dielectric to its neighbours. Others:
        whether the design has their values."""
        if p.kind == STACK_PLY_COPPER:
            if layer is None:
                return ""
            parts = [f"Plane {layer.plane_net or ''}".strip()] if layer.is_plane else []
            near = [f"{gap.thickness_mm:.4g} mm to {stack.copper[i].name}"
                    for gap, i in ((layer.above, layer.index - 1), (layer.below, layer.index + 1))
                    if gap is not None]
            return " · ".join([*parts, ", ".join(near)] if near else parts)
        missing = [name for name, gone in (("Dk", p.dk_assumed), ("Df", p.df is None)) if gone]
        return f"No {' or '.join(missing)} in the design" if missing else ""

    def _item(self, text: str, kind: str, number: float | None = None) -> QTableWidgetItem:
        it = QTableWidgetItem(text)
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
        it.setData(KIND_ROLE, kind)
        if number is not None:
            it.setData(Qt.ItemDataRole.UserRole, float(number))
        return it

    def _material_item(self, p: Ply) -> QTableWidgetItem:
        """Where a dielectric's Dk and Df come from: a material of the
        library, typed values or the design."""
        if p.kind != STACK_PLY_DIELECTRIC:
            return self._item("", p.kind)
        material = find(p.dk, p.df) if {"dk", "df"} & set(p.overridden) else None
        if material is not None:
            text, tip = material.name, f"{material.note}. Values at 1 GHz"
        elif {"dk", "df"} & set(p.overridden):
            text, tip = "Custom", "Dk or Df typed by hand"
        else:
            text = "Not set" if p.dk_assumed and p.df is None else "From design"
            tip = ""
        it = self._item(text, p.kind)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
        it.setToolTip(plain(". ".join(filter(None, (tip, "Click to pick a material")))))
        return it

    def _fill_row(self, r: int, p: Ply, design: Ply | None,
                  mirror: tuple[Ply, tuple[str, ...]] | None, note: str) -> None:
        t = self.table
        other, what = mirror if mirror is not None else (None, ())
        copper = p.kind == STACK_PLY_COPPER
        name = self._item(p.name, p.kind)
        if other is not None and "kind" in what:
            name.setData(ASYM_ROLE, True)
            name.setToolTip(plain(f"Not symmetric: its mirror, {other.name}, is {other.kind}, "
                                  f"not {p.kind}."))
        t.setItem(r, self.C_PLY, name)
        for col, key in self.KEYS.items():
            value = getattr(p, key)
            it = self._item(_shown(key, value), p.kind, value)
            t.setItem(r, col, it)
            if copper and key != "thickness_mm":
                continue
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
            tips = []
            if copper:
                oz = copper_oz(p.thickness_mm)
                it.setData(SUFFIX_ROLE, f" · {oz}" if oz else "")
            elif key == "dk" and p.dk_assumed:
                it.setData(SUFFIX_ROLE, " assumed")
                tips.append("The design stores no Dk for this ply. Type its value, or this one "
                            "again to confirm it.")
            elif value is None:
                it.setData(SUFFIX_ROLE, "not set")
                tips.append("The design stores no Df for this ply. Losses use that of the plies "
                            "beside the same copper, or 0.02 (standard FR-4) when none has one.")
            if key in p.overridden:
                it.setData(EDITED_ROLE, True)
                was = None if design is None or (key == "dk" and design.dk_assumed) \
                    else getattr(design, key)
                tips.append(f"Edited: the design gives {_shown(key, was) or 'none'}. "
                            "Click ↺ to put it back.")
            if other is not None and key in what:
                it.setData(ASYM_ROLE, True)
                tips.append(f"Not symmetric: its mirror, {other.name}, has "
                            f"{_shown(key, getattr(other, key)) or 'none'}.")
            it.setToolTip(plain("\n".join(tips)))
        t.setItem(r, self.C_MAT, self._material_item(p))
        right = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        delay = None if copper or p.dk is None else ply_delay(p.dk)
        for col, number, text in (
                (self.C_DELAY, delay, "" if delay is None else f"{delay:.2f}"),
                (self.C_DEPTH, p.z_top_mm, f"{p.z_top_mm:.4f}")):
            it = self._item(text, p.kind, number)
            it.setData(Qt.ItemDataRole.TextAlignmentRole, right)
            t.setItem(r, col, it)
        t.setItem(r, self.C_WIDTH, self._width_item(p))
        notes = self._item(note, p.kind)
        notes.setToolTip(plain(note))
        t.setItem(r, self.C_NOTES, notes)

    def _fill_figures(self, stack: Stackup,
                      mismatches: list[tuple[int, int, tuple[str, ...]]]) -> None:
        plies = self._plies
        planes = sum(c.is_plane for c in stack.copper)
        self.t_copper.set(str(len(stack.copper)),
                          f"{planes} plane{'' if planes == 1 else 's'}" if planes else "")
        self.t_total.set(f"{stack.total_thickness_mm:.3f}", "mm")
        dks = [p.dk for p in plies if p.kind == STACK_PLY_DIELECTRIC and p.dk is not None]
        ends = [f"{v:.2f}" for v in (min(dks), max(dks))] if dks else ["-", "-"]
        self.t_dk.set(ends[0] if ends[0] == ends[1] else f"{ends[0]} to {ends[1]}")
        others = [p for p in plies if p.kind != STACK_PLY_COPPER]
        n_assumed = sum(p.dk_assumed for p in others)
        self.t_assumed.set(str(n_assumed), f"of {_plies(len(others))}", warn=n_assumed > 0)
        self.t_no_df.set(str(sum(p.df is None for p in others)), f"of {_plies(len(others))}")
        about = "An unbalanced stack can warp when it is soldered."
        if mismatches:
            n = len(mismatches)
            self.t_symmetry.set(str(n), f"mirror pair{'' if n == 1 else 's'} "
                                f"differ{'s' if n == 1 else ''}", warn=True)
            lines = [f"{plies[i].name} / {plies[j].name}: "
                     + ", ".join(_NAMES.get(k, k) for k in what) for i, j, what in mismatches]
            tip = ("Mirror pairs that differ (amber in the table and the cross-section):\n"
                   + "\n".join(lines) + f"\n{about}")
        else:
            self.t_symmetry.set("Symmetric")
            tip = ("Every ply matches its mirror (the first with the last, and so on inwards) "
                   f"in kind, thickness, Dk and Df, within {SYMMETRY_REL:.0%}. {about}")
        self.t_symmetry.setToolTip(plain(tip))
        n_edit = sum(len(p.overridden) for p in plies)
        self.reset_btn.setText(f"Reset values ({n_edit} edited)" if n_edit else "Reset values")
        self.reset_btn.setEnabled(bool(self.main.project.stackup_overrides))
        self.notes.setText(plain(" ".join(stack.notes)))
        self.notes.setVisible(bool(stack.notes))

    # --- edits ----------------------------------------------------------------------

    def _on_mirror_toggled(self, on: bool) -> None:
        w = self.main
        if self._filling or w.project is None:
            return
        if on:
            w.project.viewer_settings[AUTO_MIRROR_KEY] = True
        else:
            w.project.viewer_settings.pop(AUTO_MIRROR_KEY, None)
        w._save_project()

    def _targets(self, row: int) -> tuple[list[int], list[tuple[int, int]]]:
        """The rows an edit of *row* goes to: the selection when *row* is in
        it (else *row* alone) and, with Auto mirror on, each one's mirror of
        the same kind; then the ``(row, mirror)`` pairs left out because
        the mirror is of another kind."""
        sel = self.table.selected_rows()
        base = sel if row in sel else {row}
        rows, skipped = set(base), []
        if self.mirror_btn.isChecked():
            for b in sorted(base):
                m = len(self._plies) - 1 - b
                if m in base:
                    continue
                if self._plies[m].kind == self._plies[b].kind:
                    rows.add(m)
                else:
                    skipped.append((b, m))
        return sorted(rows), skipped

    def _on_edit(self, item: QTableWidgetItem) -> None:
        """A value typed: made to every row :meth:`_targets` gives. An empty
        one puts the design's back."""
        key = self.KEYS.get(item.column())
        if self._filling or key is None or self.main.project is None:
            return
        typed = item.data(TYPED_ROLE)
        text = (item.text() if typed is None else typed).strip()
        try:
            value = parse_value(key, text) if text else None
        except ValueError as e:
            self._notify(str(e))
            self._refill()
            return
        self._set(item.row(), key, value)

    def _reset_cell(self, row: int, col: int) -> None:
        self._set(row, self.KEYS[col], None)

    def _material_menu(self, row: int) -> None:
        """Offer the library under the Material cell of *row*."""
        if not 0 <= row < len(self._plies):
            return
        menu = self._build_material_menu(row)
        rect = self.table.visualRect(self.table.model().index(row, self.C_MAT))
        menu.exec(self.table.viewport().mapToGlobal(rect.bottomLeft()))
        menu.deleteLater()

    def _build_material_menu(self, row: int) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        ply = self._plies[row]
        edited = bool({"dk", "df"} & set(ply.overridden))
        shown = find(ply.dk, ply.df) if edited else None
        design = menu.addAction("From design")
        design.setCheckable(True)
        design.setChecked(not edited)
        design.setToolTip("Put the design's own Dk and Df back")
        design.triggered.connect(lambda: self.set_material(row, None))
        menu.addSeparator()
        menu.addAction("Library\tDk / Df at 1 GHz").setEnabled(False)
        for m in LIBRARY:
            act = menu.addAction(f"{m.name}\t{m.dk:.2f} / {m.df:.3f}")
            act.setCheckable(True)
            act.setChecked(m is shown)
            act.setToolTip(plain(m.note))
            act.triggered.connect(lambda _on=False, m=m: self.set_material(row, m))
        return menu

    def set_material(self, row: int, material: Material | None) -> None:
        """Give *row*, and every dielectric that goes with it, the Dk and Df
        of *material* (None: put the design's back)."""
        self._change(row, {"dk": material.dk if material else None,
                           "df": material.df if material else None},
                     "Material", material.name if material else None, (STACK_PLY_DIELECTRIC,))

    def _set(self, row: int, key: str, value: float | None) -> None:
        """Override *key* with *value* (None: put the design's back) on
        *row* and every row that goes with it, as one change."""
        kinds = (STACK_PLY_DIELECTRIC, STACK_PLY_SOLDERMASK)
        self._change(row, {key: value}, _NAMES[key], None if value is None else f"{value:g}",
                     kinds if key != "thickness_mm" else (STACK_PLY_COPPER, *kinds))

    def _change(self, row: int, values: Mapping[str, float | None], what: str,
                shown: str | None, kinds: tuple[str, ...]) -> None:
        """Override each key of *values* (None: put the design's back) on
        *row* and every row that goes with it, as one change. Plies not of
        *kinds* are left out. The change is reported as *what* set to *shown*
        (None: put back)."""
        overrides = {k: dict(v) for k, v in self.main.project.stackup_overrides.items()}
        rows, skipped = self._targets(row)
        left_out = [r for r in rows if self._plies[r].kind not in kinds]
        done = 0
        for r in rows:
            if r in left_out:
                continue
            own = overrides.setdefault(self._plies[r].name, {})
            before = dict(own)
            for key, value in values.items():
                if value is None:
                    own.pop(key, None)
                else:
                    own[key] = value
            done += own != before
        overrides = {k: v for k, v in overrides.items() if v}
        if not done:
            self._refill()
            return
        log.info("Stackup: %s of %s %s", what,
                 ", ".join(self._plies[r].name for r in rows if r not in left_out),
                 "put back to the design's" if shown is None else f"set to {shown}")
        said = []
        if done > 1:
            said.append(f"{what} {'put back' if shown is None else 'set'} on {_plies(done)}.")
        for b, m in skipped:
            pb, pm = self._plies[b], self._plies[m]
            said.append(f"{pm.name}, the mirror of {pb.name}, is {pm.kind}, not {pb.kind}: "
                        "left as it was.")
        for kind in (STACK_PLY_COPPER, STACK_PLY_SOLDERMASK):
            n = sum(self._plies[r].kind == kind for r in left_out)
            if n:
                said.append(f"{kind.capitalize()} has no {what}: {_plies(n)} left out.")
        if said:
            self._notify(" ".join(said))
        self.edited.emit(overrides)

    def _refill(self) -> None:
        """Show the cells as they were, once the edit under way is over."""
        QTimer.singleShot(0, self, self.fill)

    def reset_all(self) -> None:
        if self.main.project is not None and self.main.project.stackup_overrides:
            self.edited.emit({})
