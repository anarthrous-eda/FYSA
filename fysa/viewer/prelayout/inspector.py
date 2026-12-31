"""The inspector: the selected block's name and parameters.

The form is built from the block type's parameter specifications
(:func:`fysa.prelayout.topology.param_specs`), showing only those that apply
to the current choices (a differential driver shows its swing and common
mode, an IBIS one its file and model). A number may be typed with a unit
(``2.5 in``, ``1.2 ns``); a bad value is outlined and not applied. Each
numeric model parameter has a sweep button (filled when it is swept).
The receiver input limits apply to every run.

Edits go to the window as ``(block id, key, value)``; the window applies
them through its undo stack and refreshes this form.
"""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fysa.materials import matches, material_label
from fysa.prelayout.run import CaseResult
from fysa.prelayout.topology import (
    BLOCK_LABELS,
    Block,
    Param,
    Topology,
    coerce,
    default_params,
    param_specs,
)
from fysa.sim.ibis_index import loaded_library
from fysa.solver2d.lines import LineParams
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.widgets import HelpBadge
from fysa.viewer.live_theme import themed_style
from fysa.viewer.material_menu import add_library
from fysa.viewer.plain_text import plain
from fysa.viewer.prelayout.pdn_editor import PortChoice, port_choices

_FILE_FILTERS = {
    "ibis_file": "IBIS models (*.ibs *.IBS);;All files (*)",
    "sparam_file": "Touchstone (*.s*p *.S*P *.ts);;All files (*)",
    "pdn_file": "PDN Touchstone (*.s*p *.S*P *.ts);;All files (*)",
    "pkg_file": "Touchstone (*.s*p *.S*P);;All files (*)",
    "pkg_file_min": "Touchstone (*.s*p *.S*P);;All files (*)",
    "pkg_file_max": "Touchstone (*.s*p *.S*P);;All files (*)",
}

#: Parameters whose change shows or hides others: rebuild the form.
_STRUCTURAL = {"diff", "rlgc_dispersion", "source", "definition", "mode", "structure", "package", "odt",
               "per_line", "n_lines", "pdn_group", "pdn_file", "pdn_port", "terminations"}


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


class _RowLabel(QLabel):
    """A row's label, with an (i) after it that shows *info*. With *gutter*
    the (i)'s space is left empty where there is none, so that the labels of a
    form still end at one line."""

    #: The (i) and the space before it (px).
    GUTTER = int(HelpBadge._DIAM) + 2 + 4

    def __init__(self, text: str, info: str = "", *, gutter: bool = False) -> None:
        super().__init__(text)
        self.badge = HelpBadge(plain(info), self) if info else None
        if self.badge is not None or gutter:
            self.setContentsMargins(0, 0, self.GUTTER, 0)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        if self.badge is not None:
            self.badge.move(self.width() - self.badge.width(),
                            (self.height() - self.badge.height()) // 2)


def _has_no_ami(topo: Topology, b: Block) -> bool:
    """Whether *b*'s IBIS model is known to have no AMI part. False while the
    file has not been read, or can't be."""
    path = topo.resolve(str(b.p("ibis_file")))
    lib = loaded_library(path) if path is not None else None
    model = lib.summary(str(b.p("ibis_model"))) if lib is not None else None
    return model is not None and not model.ami


def _pin_warning(topo: Topology, b: Block) -> str:
    """What is wrong with *b*'s Package of pin, "" while its IBIS file has not
    been read, or can't be."""
    path = topo.resolve(str(b.p("ibis_file")))
    lib = loaded_library(path) if path is not None else None
    if lib is None:
        return ""
    return lib.pin_warning(str(b.p("ibis_pin")).strip(), str(b.p("ibis_model")), pair=b.is_diff)


class StackupReadout(QFrame):
    """Computed line properties shared by the parameter and measurement tabs."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("stackupReadout")
        themed_style(self, lambda t: (
            f"QFrame#stackupReadout {{background: {t['bg_alt']}; border-top: 1px solid {t['border']};}}"
            f"QLabel {{background: transparent; color: {t['fg_muted']};}}"
            f"QLabel#value {{color: {t['fg']};}}"
            f"QLabel#headline {{color: {t['accent']}; font-weight: 600;}}"
        ))
        grid = QGridLayout(self)
        grid.setContentsMargins(10, 8, 10, 9)
        grid.setHorizontalSpacing(5)
        grid.setColumnMinimumWidth(2, 10)
        grid.setVerticalSpacing(4)
        self.title, self.impedance = QLabel(), QLabel()
        self.title.setObjectName("headline")
        self.impedance.setObjectName("headline")
        self.impedance.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(self.title, 0, 0, 1, 2)
        grid.addWidget(self.impedance, 0, 3, 1, 2, Qt.AlignmentFlag.AlignRight)
        self.fields = []
        for i in range(6):
            row, col = i // 2 + 1, (i % 2) * 3
            label, value = QLabel(), QLabel()
            value.setObjectName("value")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(label, row, col)
            grid.addWidget(value, row, col + 1, Qt.AlignmentFlag.AlignRight)
            self.fields.append((label, value))
        self.hide()

    def show_line(self, block: Block | None, case: CaseResult | None) -> None:
        if block is None or block.type != "tline" or block.p("definition") != "stackup":
            self.hide()
            return
        self.show()
        if case is None or block.id not in case.line_sections:
            self.title.setText("Computed stackup")
            self.impedance.setText("Run (F5)" if case is None else "Unavailable")
            for label, value in self.fields:
                label.hide()
                value.hide()
            return
        length = dict(case.case.values).get(f"{block.id}.length_mm", block.p("length_mm"))
        self._display(case.line_sections[block.id], length)

    def _display(self, section: LineParams, length_mm: float) -> None:
        self.title.setText("Computed · Single-ended" if len(section.names) == 1
                           else "Computed · Differential")
        if len(section.names) == 1:
            self.impedance.setText(f"Z0  {section.z0():.2f} Ω")
            pair = (("C′", f"{section.C[0, 0] * 1e9:.4g} pF/mm", "Capacitance per unit length"),
                    ("L′", f"{section.L[0, 0] * 1e6:.4g} nH/mm", "Inductance per unit length"))
        else:
            self.impedance.setText(f"Zdiff  {section.zdiff():.2f} Ω")
            even, odd = section.even_odd()
            pair = (("Zeven", f"{even:.2f} Ω", "Even-mode impedance"),
                    ("Zodd", f"{odd:.2f} Ω", "Odd-mode impedance"))
        delay = section.delay_ps_per_mm()
        rows = (*pair, ("Eff. Dk", f"{section.eps_eff():.3f}", "Effective dielectric constant"),
                ("Delay", f"{delay:.4g} ps/mm", "Propagation delay per unit length"),
                ("Length", f"{length_mm:g} mm", "Length at the selected sweep point"),
                ("Total", f"{delay * length_mm:.4g} ps", "One-way model delay"))
        for (label, value), (name, text, tip) in zip(self.fields, rows, strict=True):
            label.setText(name)
            value.setText(text)
            label.setToolTip(plain(tip))
            value.setAccessibleName(tip)
            label.show()
            value.show()


class Inspector(QWidget):
    param_changed = Signal(str, str, object)       # block id, key, value
    geometry_changed = Signal(str, dict)           # layer and cross-section as one undo step
    rename_requested = Signal(str, str)            # old, new
    sweep_requested = Signal(str)                  # "BLOCK.key"
    choose_ibis = Signal(str)                      # block id
    create_rails = Signal(str)                     # Multiport PDN id
    show_rail = Signal(str)                        # mapped rail id

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.topo: Topology | None = None
        self.block_id: str | None = None
        self._edits: dict[str, QWidget] = {}
        self._ami_rows: list[tuple[QFormLayout, QWidget, Param]] = []
        self._pin_note: tuple[QFormLayout, QLabel] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(self._scroll)
        # Model readouts can change while a parameter field still owns focus.
        self.summary = QLabel()
        self.summary.setContentsMargins(10, 6, 10, 7)
        self.summary.setWordWrap(True)
        themed_style(self.summary, lambda t: f"color: {t['fg_muted']};")
        lay.addWidget(self.summary)
        self.summary.hide()
        self._empty()

    # --- building -----------------------------------------------------------------

    def _empty(self, text: str = "") -> None:
        w = QLabel(plain(text or "Select a block to see its parameters.\n\n"
                   "Drag blocks from the palette, or right-click the schematic. "
                   "Wire pins by dragging from one pin to another."))
        w.setWordWrap(True)
        w.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        w.setContentsMargins(10, 10, 10, 10)
        themed_style(w, lambda t: f"color: {t['fg_dim']};")
        self._scroll.setWidget(w)
        self._edits = {}
        self._ami_rows = []
        self._pin_note = None

    def show_summary(self, text: str) -> None:
        self.summary.setText(plain(text))
        self.summary.setVisible(bool(text))

    def show_block(self, topo: Topology | None, block_id: str | None) -> None:
        self.topo = topo
        self.block_id = block_id
        if topo is None or block_id is None or not topo.has_block(block_id):
            self._empty()
            return
        b = topo.block(block_id)
        host = QWidget()
        form = QFormLayout(host)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        title = QLabel(f"<b>{html.escape(BLOCK_LABELS.get(b.type, b.type))}</b>")
        form.addRow(title)
        name = QLineEdit(b.id)
        name.setToolTip("The block's name (letters, digits and _)")
        name.editingFinished.connect(lambda e=name, bid=b.id: self._rename(bid, e))
        params = {**default_params(b.type), **b.params}
        gutter = any(p.info and p.applies(params) for p in param_specs(b.type))
        name_label = _RowLabel("Name", gutter=gutter)
        name_label.setBuddy(name)
        form.addRow(name_label, name)
        self._edits = {"__name__": name}
        self._ami_rows = []
        self._pin_note = None
        if b.type in ("tline", "coupled", "via") and b.origin.get("geometry"):
            self._geometry(form, b)
        swept = {s.key for s in topo.sweeps if s.block == b.id}
        ratings = []
        ports: list[PortChoice] = []
        message = ""
        source = b
        if b.type in ("pdn", "rail"):
            if b.type == "rail" and (group := b.p("pdn_group")):
                source = next((m for m in topo.blocks if m.id == group and m.type == "pdn"), b)
            if source.p("pdn_file") or b.type == "pdn":
                ports, message = port_choices(topo, source)
        for p in param_specs(b.type):
            if not p.applies(params):
                continue
            if p.rating:
                ratings.append(p)
                continue
            if p.key == "er" and any(q.key == "df" and q.applies(params)
                                      for q in param_specs(b.type)):
                form.addRow("Material", self._material(b))
            if p.key in ("pdn_group", "rail"):
                is_group = p.key == "pdn_group"
                kind = "pdn" if is_group else "rail"
                options = [("Independent" if is_group else "Ideal rails", "", True)]
                for m in topo.blocks:
                    if m.type == kind:
                        text = m.id
                        if not is_group and m.p("pdn_group"):
                            text += f" ({m.p('pdn_group')} port {m.p('pdn_port')})"
                        options.append((text, m.id, True))
                row = self._selector(b, p, options, p.key in swept)
            elif p.key == "pdn_port" and ports:
                options = [(pt.label + ("" if pt.available or pt.rail == b.id else f" · {pt.owner}"),
                            pt.index, pt.available or pt.rail == b.id) for pt in ports]
                row = self._selector(b, p, options, p.key in swept)
            else:
                row = self._row(b, p, p.key in swept)
            label = p.label
            if p.key == "length_mm" and b.origin.get("geometry", {}).get("stub"):
                label = "Open stub length"
            elif b.type == "coupled" and b.p("per_line"):
                label = {"width_mm": "Line 1 width", "spacing_mm": "Gap 1"}.get(p.key, label)
            if p.unit and p.kind in ("float", "int"):
                label += f" ({p.unit})"
            text = _RowLabel(label, p.help if p.info else "", gutter=gutter)
            text.setBuddy(row)
            form.addRow(text, row)
            if p.ami:
                self._ami_rows.append((form, row, p))
            if p.key == "ibis_pin":
                note = QLabel()
                note.setWordWrap(True)
                note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                themed_style(note, lambda t: f"color: {t['warn']};")
                form.addRow(note)
                self._pin_note = form, note
            if p.key == "voltage_v" and b.type == "rail" and source.type == "pdn":
                if not b.p("voltage_v"):
                    self._note(form, f"Zero inherits {source.p('voltage_v'):g} V from {source.id}.")
        if b.type == "pdn":
            self._pdn_panel(form, b, ports)
        elif b.type == "rail":
            selected = next((pt for pt in ports if pt.index == b.p("pdn_port")), None)
            if selected is not None:
                self._note(form, selected.port.description)
            elif ports:
                self._note(form, "Choose a valid PDN port.")
        if message:
            self._note(form, message)
        if ratings:
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            group = QGroupBox("Input voltage limits")
            themed_style(group, lambda t: f"QLineEdit {{ placeholder-text-color: {t['fg_muted']}; }}")
            limits = QFormLayout(group)
            limits.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
            for p in ratings:
                limits.addRow(f"{p.label} ({p.unit})", self._row(b, p, False))
            pins = "Each P/N pin" if b.is_diff else "Input pin"
            hint = QLabel(f"{pins} to ground. 0 ps flags any excursion.")
            hint.setWordWrap(True)
            themed_style(hint, lambda t: f"color: {t['fg_muted']};")
            limits.addRow(hint)
            form.addRow(group)
        self.update_ibis(topo)
        self._scroll.setWidget(host)

    def update_ami_rows(self, topo: Topology) -> None:
        """Hide the AMI settings while they are at their defaults and the
        chosen IBIS model is known to have no AMI part."""
        if not self._ami_rows or self.block_id is None or not topo.has_block(self.block_id):
            return
        b = topo.block(self.block_id)
        none = _has_no_ami(topo, b)
        for form, row, p in self._ami_rows:
            form.setRowVisible(row, not none or b.p(p.key) != p.default)

    def _selector(self, b: Block, p: Param, choices: list[tuple], swept: bool) -> QWidget:
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(9)
        combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        combo.setAccessibleName(p.label)
        for label, value, enabled in choices:
            combo.addItem(label, value)
            i = combo.count() - 1
            combo.setItemData(i, plain(label), Qt.ItemDataRole.ToolTipRole)
            if not enabled:
                model = combo.model()
                if isinstance(model, QStandardItemModel):
                    model.item(i).setEnabled(False)
        index = combo.findData(b.p(p.key))
        if index < 0:
            combo.addItem(f"Missing · {b.p(p.key)}", b.p(p.key))
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        combo.setToolTip(plain(combo.currentText() + "\n" + p.help))
        combo.currentIndexChanged.connect(
            lambda i: self.param_changed.emit(b.id, p.key, combo.itemData(i)) if i >= 0 else None)
        self._edits[p.key] = combo
        if p.key != "pdn_port":
            return combo
        # Keep port sweep support available when a map replaces the numerical entry.
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(combo, 1)
        self._add_sweep(h, b, p, swept)
        return holder

    @staticmethod
    def _note(form: QFormLayout, text: str) -> None:
        note = QLabel(plain(text))
        note.setWordWrap(True)
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        themed_style(note, lambda t: f"color: {t['fg_muted']};")
        form.addRow(note)

    def _pdn_panel(self, form: QFormLayout, b: Block, ports: list[PortChoice]) -> None:
        edit = self._edits["terminations"]
        if isinstance(edit, QLineEdit):
            edit.setPlaceholderText("Open, or 2=50, 3=short")
        if not ports:
            return
        self._note(form, "Assign a supply rail per used port. Choose that rail on each "
                         "IBIS driver. Run Accurate to see the shared supply response.")
        btn = QPushButton("Create supply rails")
        available = sum(pt.available for pt in ports)
        btn.setEnabled(available > 0)
        btn.setToolTip(plain(
            f"Add rails for {available} open ports. Keep existing assignments and "
            "terminations. Undo removes the new rails together."))
        btn.clicked.connect(lambda _c=False: self.create_rails.emit(b.id))
        self._edits["__create_rails__"] = btn
        form.addRow(btn)
        group = QGroupBox("Port assignments")
        grid = QGridLayout(group)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        for i, pt in enumerate(ports):
            label = QLabel(plain(pt.label))
            label.setWordWrap(True)
            label.setToolTip(plain(pt.port.description))
            grid.addWidget(label, i, 0)
            if pt.rail:
                button = QPushButton(pt.rail)
                button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                button.setToolTip(plain(f"Inspect supply rail {pt.rail}"))
                button.clicked.connect(lambda _c=False, rail=pt.rail: self.show_rail.emit(rail))
                grid.addWidget(button, i, 1)
            else:
                value = QLabel(plain(pt.owner))
                value.setWordWrap(True)
                value.setAlignment(Qt.AlignmentFlag.AlignCenter)
                grid.addWidget(value, i, 1)
        form.addRow(group)

    def _geometry(self, form: QFormLayout, b: Block) -> None:
        """Offer the actual board dimensions before changing the electrical definition."""
        geo = b.origin["geometry"]
        group = QGroupBox("Board geometry")
        grid = QFormLayout(group)
        grid.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        grid.setContentsMargins(8, 6, 8, 8)

        def note(text: str) -> None:
            w = QLabel(plain(text))
            w.setWordWrap(True)
            themed_style(w, lambda t: f"color: {t['fg_muted']};")
            grid.addRow(w)

        form.addRow(group)
        nets = b.board_nets()
        if nets and b.type == "coupled":
            picked = b.origin.get("picked_nets", [])
            for i, net in enumerate(nets, 1):
                marker = " (picked)" if net in picked else ""
                note(f"Line {i}  ·  {net}{marker}")
        elif nets:
            note(" / ".join(nets))
        if geo.get("warning"):
            note(geo["warning"])
            return
        if geo.get("kind") == "via":
            kind = "Open stub" if geo.get("stub") else "Barrel"
            names = " to ".join(b.origin.get("layer_names", []))
            note(f"{kind} {names}".strip())
            if source := geo.get("antipad_source"):
                note(f"Board antipad source is {source}")
            return
        active = b.p("definition") == "stackup"
        layers = geo["layers"]
        profile = layers.get(b.p("board_layer"))
        if not profile:
            note("Saved layer unavailable. Check the cross-section before running.")
            return
        if active:
            combo = QComboBox()
            for key, layer in layers.items():
                if not layer["plane"] or key == b.p("board_layer"):
                    combo.addItem(layer["name"], key)
            combo.setCurrentIndex(combo.findData(b.p("board_layer")))
            combo.setToolTip("Load this layer's board dimensions and material properties")
            combo.currentIndexChanged.connect(
                lambda i: self.geometry_changed.emit(
                    b.id, dict(layers[combo.itemData(i)]["params"])) if i >= 0 else None)
            self._edits["board_layer"] = combo
            grid.addRow("Layer", combo)
            note("Referenced to " + " and ".join(profile["refs"]))
            if len(profile["slabs"]) > 1:
                note("Editing Dk or Df sets that value across the laminate. "
                     "Soldermask is separate.")
        else:
            text = f"{profile['name']}, {b.p('structure')}, width {b.p('width_mm'):g} mm"
            if b.type == "coupled":
                text += f", gap {b.p('spacing_mm'):g} mm"
            note(text)
        if order := geo.get("order"):
            note("From left to right, " + ", ".join(f"line {i + 1}" for i in order))
        label = "Use RLGC" if active else "Edit board geometry"
        button = QPushButton(label)
        button.setToolTip("Switch to the stored electrical values" if active else
                          "Recalculate this block from the saved dimensions and materials")
        definition = "rlgc" if active else "stackup"
        button.clicked.connect(lambda _checked=False: self.param_changed.emit(
            b.id, "definition", definition))
        grid.addRow(button)
        self._edits["__geometry__"] = button

    def _material(self, b: Block) -> QPushButton:
        """The library's dielectrics: picking one sets Dk and Df together."""
        button = QPushButton()
        # A long name must not widen the panel, and loses its end, not its start.
        button.setStyleSheet("text-align: left;")
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        menu = QMenu(button)
        add_library(menu, lambda m, bid=b.id: self.geometry_changed.emit(
            bid, {"er": m.dk, "df": m.df}))
        button.setMenu(menu)
        self._edits["__material__"] = button
        self._show_material(b)
        return button

    def _show_material(self, b: Block) -> None:
        """The material *b*'s Dk and Df belong to, or Custom."""
        button = self._edits.get("__material__")
        if isinstance(button, QPushButton):
            found = matches(b.p("er"), b.p("df"))
            button.setText(material_label(found) if found else "Custom")
            button.setToolTip(plain((f"{material_label(found)}. {found[0].note}. " if found else "")
                                    + "Sets Dk and Df from the library. You can still type "
                                      "your own below"))

    def _ibis_model(self, b: Block, p: Param) -> QPushButton:
        """The chosen IBIS model; clicking it opens the picker."""
        button = QPushButton()
        # As the material: a long name must not widen the panel.
        button.setStyleSheet("text-align: left;")
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        button.clicked.connect(lambda _c=False, bid=b.id: self.choose_ibis.emit(bid))
        self._edits[p.key] = button
        self._show_ibis_model(b)
        return button

    def _show_ibis_model(self, b: Block) -> None:
        button = self._edits.get("ibis_model")
        if isinstance(button, QPushButton):
            name = str(b.p("ibis_model") or "")
            # "&&" shows as "&": a single one would mark a shortcut letter.
            button.setText(name.replace("&", "&&") or "Choose IBIS Model…")
            button.setAccessibleName(f"IBIS model: {name or 'none chosen'}")
            button.setToolTip(plain(
                (f"{name}\n\n" if name else "")
                + "Pick a file and search its models (large files are indexed once)"))

    def update_ibis(self, topo: Topology) -> None:
        """Show the block's IBIS model as it is in *topo* now, and the rows
        that follow it. Leaves the field being typed in alone."""
        if self.block_id is not None and topo.has_block(self.block_id):
            b = topo.block(self.block_id)
            self._show_ibis_model(b)
            self.update_ami_rows(topo)
            if self._pin_note is not None:
                form, note = self._pin_note
                warning = _pin_warning(topo, b)
                note.setText(plain(f"⚠ {warning}" if warning else ""))
                form.setRowVisible(note, bool(warning))

    def _row(self, b: Block, p: Param, swept: bool) -> QWidget:
        value = b.p(p.key)
        tip = p.help
        if p.kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(value))
            w.setToolTip(plain(tip))
            w.toggled.connect(lambda on, bid=b.id, key=p.key: self.param_changed.emit(bid, key, on))
            self._edits[p.key] = w
            return w
        if p.kind == "choice":
            w = QComboBox()
            w.addItems(list(p.choices))
            w.setCurrentText(str(value))
            w.setToolTip(plain(tip))
            w.currentTextChanged.connect(
                lambda txt, bid=b.id, key=p.key: self.param_changed.emit(bid, key, txt))
            self._edits[p.key] = w
            return w
        if p.key == "ibis_model":
            return self._ibis_model(b, p)
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        e = QLineEdit(_fmt(value))
        if p.rating:
            e.setAccessibleName(f"{p.label} ({p.unit})")
            if p.default is None:
                e.setPlaceholderText("Off")
                e.setClearButtonEnabled(True)
        elif p.kind in ("float", "int"):
            tip += "\n\nA unit may be typed: 2.5 in, 1.2 ns, 100 nF"
        e.setToolTip(plain(tip))
        e.editingFinished.connect(lambda ed=e, bid=b.id, prm=p: self._commit(bid, prm, ed))
        h.addWidget(e, 1)
        self._edits[p.key] = e
        if p.kind == "file":
            btn = QToolButton()
            btn.setText("…")
            btn.setToolTip("Browse")
            btn.clicked.connect(lambda _c=False, bid=b.id, prm=p, ed=e: self._browse(bid, prm, ed))
            h.addWidget(btn)
        if p.sweepable:
            self._add_sweep(h, b, p, swept)
        return holder

    def _add_sweep(self, h: QHBoxLayout, b: Block, p: Param, swept: bool) -> None:
        sw = QToolButton()
        sw.setText("⇄")
        sw.setCheckable(True)
        sw.setChecked(swept)
        sw.setToolTip("Swept - edit the sweep" if swept else "Sweep this parameter")
        sw.clicked.connect(lambda _c=False, bid=b.id, key=p.key, btn=sw: (
            btn.setChecked(swept), self.sweep_requested.emit(f"{bid}.{key}")))
        if swept:
            sw.setStyleSheet(f"QToolButton {{ color: {_T()['code']}; font-weight: bold; }}")
        h.addWidget(sw)

    # --- edits --------------------------------------------------------------------

    def _commit(self, block_id: str, p: Param, edit: QLineEdit) -> None:
        if self.topo is None or not self.topo.has_block(block_id):
            return
        text = edit.text().strip()
        # Focusing an imported combined Dk must not round it and inadvertently
        # replace all the ply values with that rounded number.
        if text == _fmt(self.topo.block(block_id).p(p.key)):
            edit.setStyleSheet("")
            return
        try:
            value = coerce(p, text)
        except ValueError as e:
            edit.setStyleSheet(f"QLineEdit {{ border: 1px solid {_T()['err']}; }}")
            edit.setToolTip(plain(str(e)))
            return
        edit.setStyleSheet("")
        if p.rating:
            edit.setToolTip(plain(p.help))
            if not text:
                edit.setText(_fmt(value))
        if value != self.topo.block(block_id).p(p.key):
            self.param_changed.emit(block_id, p.key, value)
            if p.key in ("er", "df") and self.topo is not None and self.topo.has_block(block_id):
                self._show_material(self.topo.block(block_id))

    def _browse(self, block_id: str, p: Param, edit: QLineEdit) -> None:
        start = ""
        if self.topo is not None:
            cur = self.topo.resolve(edit.text())
            if cur is not None:
                start = str(cur.parent)
            elif self.topo.path is not None:
                start = str(self.topo.path.parent)
        path, _ = QFileDialog.getOpenFileName(self, p.label, start,
                                              _FILE_FILTERS.get(p.key, "All files (*)"))
        if path:
            edit.setText(path)
            self.param_changed.emit(block_id, p.key, str(Path(path)))

    def _rename(self, block_id: str, edit: QLineEdit) -> None:
        new = edit.text().strip()
        if new and new != block_id:
            self.rename_requested.emit(block_id, new)

    def is_structural(self, key: str) -> bool:
        return key in _STRUCTURAL
