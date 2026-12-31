"""The Simulation tab (SETUP): what to simulate and with which models.

Four pages:

* **Signals** - every signal in a table with buttons that tag the selected
  ones (:meth:`fysa.viewer.window.FysaWindow.build_signal_table`), and beside
  it aggressors and victims by net class or differential pair
  (:mod:`fysa.viewer.signal_picker`) and by name pattern (wildcards with
  ranges, or ``re:`` regular expressions). The tags are the Board tab's.
* **Drivers and receivers** - every signal with the pin that drives it, what
  that sends and how it is modelled, and its receivers, with the values set
  for a single pin (:mod:`fysa.viewer.drivers_page`).
* **Settings** - every :class:`fysa.sim.settings.SimSettings` value, a
  page per group behind a list on the left, with units and help.
* **Parts and power** - per part: an IBIS file and component, PSRR, EMIRR,
  an edge rate and whether it is a regulator; the PDN Touchstone files FYPA
  exports (one per rail), their ports mapped to parts by the .ports.json FYPA
  writes beside each. Values stored for pins that are on no signal are listed
  here, where there are any.

Every change is saved to the project file and marks the results out of
date.
"""
from __future__ import annotations

import logging
from pathlib import Path
from dataclasses import fields, replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.coupling import choose_signals
from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM
from fysa.signals import SignalRules
from fysa.sim.eye_mask import MaskChoice
from fysa.sim.models import ModelSet
from fysa.sim.pdn import PdnMap, PdnPort, pdn_map, ports_json_path
from fysa.sim.settings import AGG, VIC, SimSettings, settings_fields
from fysa.viewer.driver_panel import PIN_FIELDS, pin_text
from fysa.viewer.drivers_page import DriversPage
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.page_list import PagedTab
from fysa.viewer.plain_text import plain
from fysa.viewer.signal_picker import SignalPicker

log = logging.getLogger(__name__)

PART_COLUMNS = ["Part", "IBIS file", "IBIS component", "PSRR (dB)", "EMIRR (dB)", "Regulator",
                "Edge (ns)"]
#: Tooltip of the edge-rate column.
EDGE_TIP = ("10-90 % edge of this part's outputs when they drive an aggressor. Blank: the IBIS "
            "ramp if a model is set, else the global edge rate. One pin's own edge is on "
            "Drivers and receivers.")

#: The line at the top of a Settings page whose values a pin or part can replace.
#: Its links name pages of this tab.
SETTINGS_NOTES = {
    AGG: ("<b>These are defaults</b>, used for any driver or receiver without values of its own. "
          "Override them per pin in <a href='Drivers and receivers'>Drivers and receivers</a>, or "
          "per part in <a href='Parts and power'>Parts and power</a>."),
    VIC: ("<b>Unmodelled pin impedance and Default EMIRR are defaults.</b> Override the impedance "
          "per pin in <a href='Drivers and receivers'>Drivers and receivers</a>, and EMIRR per "
          "part in <a href='Parts and power'>Parts and power</a>. The other settings apply to "
          "every victim."),
}


def _float_or_none(text: str) -> float | None:
    try:
        return float(text.strip())
    except ValueError:
        return None


def _typed(text: str, old: float | None, scale: float) -> float | None:
    """A table cell's value in the project's units (*scale*: the cell's per
    stored unit); *old* where the cell still shows it, as it is rounded."""
    if old is not None and text.strip() == f"{old * scale:g}":
        return old
    v = _float_or_none(text)
    return None if v is None else v / scale


class SettingsNote(QLabel):
    """One of :data:`SETTINGS_NOTES`, with its links in the theme's colour,
    which would otherwise be the system's."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self._text = text
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.apply_theme()

    def apply_theme(self) -> None:
        self.setText(self._text.replace("<a ", f"<a style='color: {_T()['accent']}' "))


class SimSetupTab(QWidget):
    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self._loading = False
        self._pdn_entries: list[dict] = []
        lay = QVBoxLayout(self)
        self.pages = QTabWidget()
        lay.addWidget(self.pages)
        self.pages.addTab(self._build_signals(), "Signals")
        self.drivers = DriversPage(window)
        self.pages.addTab(self.drivers, "Drivers and receivers")
        self.pages.addTab(self._build_settings(), "Settings")
        self.pages.addTab(self._build_models(), "Parts and power")

    # --- signals ------------------------------------------------------------------

    def _build_signals(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        table = self.main.build_signal_table()
        split.addWidget(table)
        side = QWidget()
        col = QVBoxLayout(side)
        col.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("Choose many signals at once by net class, differential pair or name "
                       "pattern. A tag set in the table or on the Board tab comes before a net "
                       "class or a pattern.")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.agg_picker = SignalPicker(self.main, TAG_AGGRESSOR, "Aggressors",
                                       self._on_rules_changed)
        self.vic_picker = SignalPicker(self.main, TAG_VICTIM, "Victims", self._on_rules_changed)
        self.agg_patterns = self.agg_picker.patterns
        self.vic_patterns = self.vic_picker.patterns
        col.addWidget(self.agg_picker, 1)
        col.addWidget(self.vic_picker, 1)
        split.addWidget(side)
        split.setStretchFactor(0, 1)
        split.setSizes([1010, 330])
        lay.addWidget(split, 1)
        self.rules_count = QLabel("")
        lay.addWidget(self.rules_count)
        return w

    def _rules(self) -> SignalRules:
        return SignalRules(*self.agg_picker.rule(), *self.vic_picker.rule())

    def _on_rules_changed(self, *_a) -> None:
        if self._loading or self.main.project is None:
            return
        rules = self._rules().to_dict()
        if rules == SignalRules.from_dict(self.main.project.signal_rules).to_dict():
            return
        self.main.project.signal_rules = rules
        self.main.signal_rules_changed()

    def refresh_signals(self) -> None:
        """The tags or the rules changed, here or on the Board tab."""
        w = self.main
        if w.board is None or w.project is None or w.xnets is None:
            return
        self.agg_picker.refresh()
        self.vic_picker.refresh()
        aggs, agg_from, vics, vic_from = choose_signals(w.board, w.project, w.xnets)

        def count(names: list[str], what: str, where: str) -> str:
            return f"{len(names)} {what}{'' if len(names) == 1 else 's'} ({where})"
        self.rules_count.setText(plain(
            f"The simulation uses {count(aggs, 'aggressor signal', agg_from)} and "
            f"{count(vics, 'victim signal', vic_from)}."))
        self.drivers.refresh()
        self._show_other_pins()

    # --- settings --------------------------------------------------------------------

    def _build_settings(self) -> QWidget:
        """The simulation settings: a page per group behind a list on the
        left, as the Settings tab, each row saying whether its page is at the
        defaults."""
        outer = QWidget()
        ol = QVBoxLayout(outer)
        margins = ol.contentsMargins()
        ol.setContentsMargins(0, 0, 0, 0)       # the pages bring their own
        ol.setSpacing(0)
        tab = self.setting_pages = PagedTab()
        tab.pages.setFixedWidth(280)            # the longest group's name and its word
        self.setting_widgets: dict[str, QWidget] = {}
        groups: dict[str, QFormLayout] = {}
        for name, meta, default in settings_fields():
            group = meta.get("group", "")
            if group not in groups:
                page = tab.add_page(group, group)
                if group in SETTINGS_NOTES:
                    note = SettingsNote(SETTINGS_NOTES[group])
                    note.linkActivated.connect(self._show_page)
                    page.addWidget(note)
                    page.addSpacing(6)
                groups[group] = QFormLayout()
                page.addLayout(groups[group])
                page.addStretch(1)
            unit = meta.get("unit", "")
            label = meta["label"] + (f" ({unit})" if unit else "")
            if isinstance(default, bool):
                wdg: QWidget = QCheckBox()
                wdg.toggled.connect(self._on_settings_changed)
            elif meta.get("choices"):
                wdg = QComboBox()
                wdg.addItems(list(meta["choices"]))
                wdg.setMaximumWidth(320)
                wdg.currentIndexChanged.connect(self._on_settings_changed)
            else:
                wdg = QLineEdit()
                wdg.setMaximumWidth(160)
                wdg.editingFinished.connect(self._on_settings_changed)
            wdg.setToolTip(plain(meta.get("help", "")))
            lab = QLabel(plain(label))
            lab.setToolTip(plain(meta.get("help", "")))
            groups[group].addRow(lab, wdg)
            self.setting_widgets[name] = wdg
        ol.addWidget(tab, 1)
        bar = QHBoxLayout()
        bar.setContentsMargins(margins.left(), 0, margins.right(), margins.bottom())
        reset = QPushButton("Reset all to defaults")
        reset.setToolTip("Put every setting on every page here back to its default")
        reset.clicked.connect(self._reset_settings)
        bar.addStretch(1)
        bar.addWidget(reset)
        ol.addLayout(bar)
        return outer

    def _show_page(self, title: str) -> None:
        """Open the page of this tab called *title*."""
        for i in range(self.pages.count()):
            if self.pages.tabText(i) == title:
                self.pages.setCurrentIndex(i)
                return

    def _show_settings(self, s: SimSettings) -> None:
        meta = {name: m for name, m, _ in settings_fields()}
        for f in fields(SimSettings):
            w = self.setting_widgets[f.name]
            v = getattr(s, f.name)
            scale = meta[f.name].get("scale", 1.0) or 1.0
            if isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QComboBox):
                w.setCurrentText(str(v))
            elif isinstance(w, QLineEdit):
                w.setText(f"{v / scale:g}" if isinstance(v, (int, float)) else str(v))
        changed: dict[str, int] = {}
        for name, m, default in settings_fields():
            changed[m["group"]] = changed.get(m["group"], 0) + (getattr(s, name) != default)
        self.setting_pages.set_status({group: f"{n} changed" if n else "defaults"
                                       for group, n in changed.items()})

    def settings(self) -> SimSettings:
        meta = {name: m for name, m, _ in settings_fields()}
        base = SimSettings.from_dict(self.main.project.sim_settings if self.main.project
                                     else None)
        d = base.to_dict()
        for f in fields(SimSettings):
            w = self.setting_widgets[f.name]
            scale = meta[f.name].get("scale", 1.0) or 1.0
            if isinstance(w, QCheckBox):
                d[f.name] = w.isChecked()
            elif isinstance(w, QComboBox):
                d[f.name] = w.currentText()
            elif isinstance(w, QLineEdit):
                cur = getattr(base, f.name)
                if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                    v = _float_or_none(w.text())
                    if v is not None:
                        lo = meta[f.name].get("minimum")
                        val = float(f"{v * scale:.12g}")
                        if lo is not None:
                            val = max(val, lo)
                        if abs(val - cur) <= 1e-9 * max(abs(cur), 1e-30):
                            val = cur          # unchanged (the display rounds)
                        d[f.name] = int(round(val)) if isinstance(cur, int) else val
                else:
                    d[f.name] = w.text()
        return SimSettings.from_dict(d)

    def _on_settings_changed(self, *_a) -> None:
        if self._loading or self.main.project is None:
            return
        s = self.settings()
        new = s.changed()
        self._loading = True
        self._show_settings(s)
        self._loading = False
        old = SimSettings.from_dict(self.main.project.sim_settings)
        if new != self.main.project.sim_settings:
            self.main.project.sim_settings = new
            if s == replace(old, **vars(MaskChoice.from_dict(vars(s)))):
                # Only the eye mask: no result needs running again for it.
                self.main.mask_changed()
            else:
                self._changed()
                self.main.show_mask_choice()

    def show_settings(self) -> None:
        """The project's settings, after another tab changed one."""
        self._loading = True
        self._show_settings(SimSettings.from_dict(self.main.project.sim_settings))
        self._loading = False

    def _reset_settings(self) -> None:
        if self.main.project is None:
            return
        self.main.project.sim_settings = {}
        self._loading = True
        self._show_settings(SimSettings())
        self._loading = False
        self._changed()
        self.main.show_mask_choice()

    # --- models ------------------------------------------------------------------------

    def _build_models(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        g = QGroupBox("Parts")
        gl = QVBoxLayout(g)
        self.parts = QTableWidget(0, len(PART_COLUMNS))
        self.parts.setHorizontalHeaderLabels(PART_COLUMNS)
        if (hdr := self.parts.horizontalHeaderItem(6)) is not None:
            hdr.setToolTip(plain(EDGE_TIP))
        self.parts.verticalHeader().setVisible(False)
        self.parts.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.parts.itemChanged.connect(self._on_models_changed)
        gl.addWidget(self.parts)
        hb = QHBoxLayout()
        self.part_edit = QLineEdit()
        self.part_edit.setPlaceholderText("Designator, e.g. U3")
        self.part_edit.setMaximumWidth(200)
        add = QPushButton("Add part")
        add.clicked.connect(self._add_part)
        ibis = QPushButton("IBIS file for selected…")
        ibis.clicked.connect(self._browse_ibis)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(lambda: self._remove_selected(self.parts))
        for x in (self.part_edit, add, ibis, rm):
            hb.addWidget(x)
        hb.addStretch(1)
        gl.addLayout(hb)
        lay.addWidget(g, 2)

        g = self.other_pins_box = QGroupBox("Values of pins on no signal")
        gl = QVBoxLayout(g)
        note = QLabel("The project holds these for pins that are not on Drivers and receivers: on "
                      "a power or ground net, or of a part that is not fitted or not on the "
                      "board. No simulation uses them.")
        note.setWordWrap(True)
        gl.addWidget(note)
        self.other_pins = QTableWidget(0, 1 + len(PIN_FIELDS))
        self.other_pins.setHorizontalHeaderLabels(["Pin", *(f[1] for f in PIN_FIELDS)])
        self.other_pins.verticalHeader().setVisible(False)
        self.other_pins.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.other_pins.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        gl.addWidget(self.other_pins)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(self._remove_other_pins)
        gl.addWidget(rm, 0, Qt.AlignmentFlag.AlignLeft)
        g.hide()
        lay.addWidget(g, 1)

        g = QGroupBox("Power distribution (FYPA PDN export)")
        g.setToolTip("Touchstone files from FYPA (FYPA.py export-z, or the Impedance tab's "
                     "Touchstone export), one per rail. The .ports.json FYPA writes beside "
                     "each file maps its ports to parts; a rail with no file is estimated.")
        gl = QVBoxLayout(g)
        self.pdn_files = QTableWidget(0, 4)
        self.pdn_files.setHorizontalHeaderLabels(["File", "Rail", "Level", "Ports"])
        self.pdn_files.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.pdn_files.verticalHeader().setVisible(False)
        self.pdn_files.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.pdn_files.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.pdn_files.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.pdn_files.itemSelectionChanged.connect(self._show_pdn_ports)
        gl.addWidget(self.pdn_files)
        hb = QHBoxLayout()
        add = QPushButton("Add files…")
        add.clicked.connect(self._browse_pdn)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(self._remove_pdn)
        for x in (add, rm):
            hb.addWidget(x)
        hb.addStretch(1)
        gl.addLayout(hb)
        self.pdn_status = QLabel()
        self.pdn_status.setWordWrap(True)
        self.pdn_status.hide()
        gl.addWidget(self.pdn_status)
        self.pdn_ports = QTableWidget(0, 5)
        self.pdn_ports.setHorizontalHeaderLabels(
            ["Touchstone port", "From FYPA", "Override", "Reference", "Included elements"])
        header = self.pdn_ports.horizontalHeaderItem(2)
        if header is not None:
            header.setToolTip("PART, PART.PIN or rail:NAME. Changes only the mapping.")
        self.pdn_ports.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents)
        self.pdn_ports.verticalHeader().setVisible(False)
        self.pdn_ports.itemChanged.connect(self._on_pdn_port_edited)
        gl.addWidget(self.pdn_ports)
        lay.addWidget(g, 1)
        return w

    def _remove_selected(self, table: QTableWidget) -> None:
        rows = sorted({i.row() for i in table.selectedIndexes()}, reverse=True)
        for r in rows:
            table.removeRow(r)
        self._on_models_changed()

    def _add_part(self) -> None:
        des = self.part_edit.text().strip()
        if not des:
            return
        self._loading = True
        r = self.parts.rowCount()
        self.parts.insertRow(r)
        self._fill_part_row(r, des, {})
        self._loading = False
        self.part_edit.clear()
        self._on_models_changed()

    def _fill_part_row(self, r: int, des: str, spec: dict) -> None:
        self.parts.setItem(r, 0, QTableWidgetItem(des))
        self.parts.setItem(r, 1, QTableWidgetItem(str(spec.get("ibis") or "")))
        self.parts.setItem(r, 2, QTableWidgetItem(str(spec.get("component") or "")))
        self.parts.setItem(r, 3, QTableWidgetItem("" if spec.get("psrr_db") is None
                                                  else f"{spec['psrr_db']:g}"))
        self.parts.setItem(r, 4, QTableWidgetItem("" if spec.get("emirr_db") is None
                                                  else f"{spec['emirr_db']:g}"))
        reg = QTableWidgetItem("")
        reg.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        reg.setCheckState(Qt.CheckState.Checked if spec.get("regulator")
                          else Qt.CheckState.Unchecked)
        self.parts.setItem(r, 5, reg)
        self.parts.setItem(r, 6, QTableWidgetItem("" if spec.get("rise_s") is None
                                                  else f"{spec['rise_s'] * 1e9:g}"))

    def _show_other_pins(self) -> None:
        """The stored values of the pins that no signal's page can show."""
        w = self.main
        if w.board is None or w.project is None or w.xnets is None:
            return
        pins, shown = ModelSet.from_dict(w.project.models).pins, self.drivers.shown_pins()
        rows = sorted((k, v) for k, v in pins.items() if v and k not in shown)
        self.other_pins.setRowCount(len(rows))
        for r, (key, spec) in enumerate(rows):
            self.other_pins.setItem(r, 0, QTableWidgetItem(key))
            for c, (k, _label, scale, _tip) in enumerate(PIN_FIELDS, 1):
                self.other_pins.setItem(r, c, QTableWidgetItem(pin_text(spec.get(k), scale)))
        self.other_pins_box.setVisible(bool(rows))

    def _remove_other_pins(self) -> None:
        w = self.main
        gone = {it.text() for i in self.other_pins.selectedIndexes()
                if (it := self.other_pins.item(i.row(), 0)) is not None}
        if not gone:
            return
        pins = {k: v for k, v in w.project.models["pins"].items() if k not in gone}
        w.project.models = {**{k: v for k, v in w.project.models.items() if k != "pins"},
                            **({"pins": pins} if pins else {})}
        self._show_other_pins()
        self._changed()

    def _browse_ibis(self) -> None:
        rows = sorted({i.row() for i in self.parts.selectedIndexes()})
        if not rows:
            return
        start = str(self.main.design.parent) if self.main.design else ""
        path, _ = QFileDialog.getOpenFileName(self, "IBIS model", start,
                                              "IBIS (*.ibs *.IBS);;All files (*)")
        if path:
            item = self.parts.item(rows[0], 1)
            if item is not None:
                item.setText(path)

    def _browse_pdn(self) -> None:
        start = str(self.main.design.parent) if self.main.design else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "PDN Touchstone files (from FYPA)", start,
                                                "Touchstone (*.s*p *.ts);;All files (*)")
        self.add_pdn_files(paths)

    def add_pdn_files(self, paths: list[str]) -> None:
        known = {e["touchstone"] for e in self._pdn_entries}
        added = [p for p in paths if p not in known]
        for path in added:
            self._pdn_entries.append({"touchstone": path, "ports": {}})
        if added:
            self._fill_pdn_files(len(self._pdn_entries) - 1)
            self._on_models_changed()

    def _remove_pdn(self) -> None:
        r = self.pdn_files.currentRow()
        if 0 <= r < len(self._pdn_entries):
            del self._pdn_entries[r]
            self._fill_pdn_files(min(r, len(self._pdn_entries) - 1))
            self._on_models_changed()

    @staticmethod
    def _pdn_info(path: str) -> PdnMap:
        from fysa.sim.touchstone import read_touchstone
        try:
            network = read_touchstone(path)
        except Exception as e:  # noqa: BLE001 - shown in the table
            return PdnMap(warning=f"File not read: {e}")
        info = pdn_map(path, network)
        if not ports_json_path(path).is_file():
            info.warning = "No .ports.json. Map the ports manually and check package loading."
        return info

    def _fill_pdn_files(self, select: int = 0) -> None:
        was = self._loading
        self._loading = True
        try:
            self.pdn_files.setRowCount(len(self._pdn_entries))
            for r, e in enumerate(self._pdn_entries):
                info = self._pdn_info(e["touchstone"])
                cells = [Path(e["touchstone"]).name, info.rail or "-", info.level or "-",
                         f"{len(info.ports)}" + (" (check)" if info.warning else "")]
                for c, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if c == 0:
                        it.setToolTip(plain(e["touchstone"]))
                    elif c == 3 and info.warning:
                        it.setToolTip(plain(info.warning))
                    self.pdn_files.setItem(r, c, it)
            if self._pdn_entries:
                self.pdn_files.selectRow(max(select, 0))
        finally:
            self._loading = was
        self._show_pdn_ports()

    def _show_pdn_ports(self) -> None:
        r = self.pdn_files.currentRow()
        was = self._loading
        self._loading = True
        try:
            if not 0 <= r < len(self._pdn_entries):
                self.pdn_ports.setRowCount(0)
                self.pdn_status.hide()
                return
            e = self._pdn_entries[r]
            info = self._pdn_info(e["touchstone"])
            status = info.warning
            if not status and info.ports:
                status = {"joint": "Joint FYPA model. Die capacitors load the whole network.",
                          "board_only": "Board only. No package or die components included."}.get(
                              info.ports[0].model, "Legacy port map. Check the reference planes.")
            self.pdn_status.setText(plain(status))
            self.pdn_status.setVisible(bool(status))
            overrides = dict(e.get("ports") or {})
            names = {p.name for p in info.ports}
            ports = info.ports + [PdnPort(n, "", "") for n in overrides if n not in names]
            self.pdn_ports.setRowCount(len(ports))
            for i, p in enumerate(ports):
                for c, text in enumerate((p.name, p.target or "-", str(overrides.get(p.name, "")),
                                          p.reference, p.elements)):
                    it = QTableWidgetItem(text)
                    if c != 2:
                        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        it.setToolTip(plain(p.description if c >= 3 else text))
                    else:
                        it.setToolTip("Map to PART, PART.PIN or rail:NAME")
                    self.pdn_ports.setItem(i, c, it)
        finally:
            self._loading = was

    def _on_pdn_port_edited(self, *_a) -> None:
        if self._loading:
            return
        r = self.pdn_files.currentRow()
        if not 0 <= r < len(self._pdn_entries):
            return
        ports = {}
        for i in range(self.pdn_ports.rowCount()):
            a, b = self.pdn_ports.item(i, 0), self.pdn_ports.item(i, 2)
            if a and b and b.text().strip():
                ports[a.text()] = b.text().strip()
        self._pdn_entries[r]["ports"] = ports
        self._on_models_changed()

    def model_set(self) -> ModelSet:
        project = self.main.project
        kept = ModelSet.from_dict(project.models if project else None)
        parts: dict[str, dict] = {}
        for r in range(self.parts.rowCount()):
            cells = [self.parts.item(r, c) for c in range(len(PART_COLUMNS))]
            des = cells[0].text().strip() if cells[0] else ""
            if not des:
                continue
            old = kept.part(des)
            spec: dict = {}
            if cells[1] and cells[1].text().strip():
                spec["ibis"] = cells[1].text().strip()
            if cells[2] and cells[2].text().strip():
                spec["component"] = cells[2].text().strip()
            for key, col in (("psrr_db", 3), ("emirr_db", 4)):
                cell = cells[col]
                v = _typed(cell.text(), old.get(key), 1.0) if cell else None
                if v is not None:
                    spec[key] = v
            reg = cells[5]
            if reg is not None and reg.checkState() == Qt.CheckState.Checked:
                spec["regulator"] = True
            v = _typed(cells[6].text(), old.get("rise_s"), 1e9) if cells[6] else None
            if v is not None and v > 0:
                spec["rise_s"] = v
            parts[des] = spec
        pdn: dict = {}
        if self._pdn_entries:
            pdn["files"] = [{"touchstone": e["touchstone"],
                             **({"ports": dict(e["ports"])} if e.get("ports") else {})}
                            for e in self._pdn_entries]
        # What belongs to a pin is set on Drivers and receivers, not here.
        return replace(kept, parts=parts, pdn=pdn)

    def _on_models_changed(self, *_a) -> None:
        if self._loading or self.main.project is None:
            return
        new = self.model_set().to_dict()
        if new != self.main.project.models:
            self.main.project.models = new
            self._changed()

    # --- loading / saving ---------------------------------------------------------------

    def set_board(self, board, project) -> None:
        from fysa.importers.netclasses import design_classes
        self._loading = True
        try:
            rules = SignalRules.from_dict(project.signal_rules)
            has_classes = board is not None and bool(design_classes(board).net_classes)
            self.agg_picker.set_board(rules, has_classes or bool(rules.aggressor_classes))
            self.vic_picker.set_board(rules, has_classes or bool(rules.victim_classes))
            self._show_settings(SimSettings.from_dict(project.sim_settings))
            self.show_models()
        finally:
            self._loading = False

    def show_models(self) -> None:
        """The project's models in the tables, also after another page changed one."""
        was = self._loading
        self._loading = True
        try:
            ms = ModelSet.from_dict(self.main.project.models)
            self.parts.setRowCount(0)
            for des, spec in sorted(ms.parts.items()):
                r = self.parts.rowCount()
                self.parts.insertRow(r)
                self._fill_part_row(r, des, spec)
            self._show_other_pins()
            from fysa.sim.pdn import pdn_entries
            self._pdn_entries = pdn_entries(ms.pdn)
            self._fill_pdn_files(0)
        finally:
            self._loading = was

    def _changed(self) -> None:
        self.main._save_project()
        self.main._mark_results_stale()
        self.drivers.refresh()
