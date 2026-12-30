"""Simulation > Drivers and receivers: every signal's two ends, without the board.

The table on the left lists the signals with the pin that drives each, what it
is modelled as, its frequency and its pattern. On the right are the selected
signal's settings: which pin drives, the IBIS file of its part, the same
settings as the Board tab's Driver setup
(:class:`fysa.viewer.driver_panel.DriverPanel`), and the receiving pins with
their IBIS model, resistance and capacitance.

Nothing is kept here: it all goes to the project's models and pin roles, where
the Board tab and Simulation > Models show it too. The driver of a signal that
has none marked is worked out as the simulations do
(:func:`fysa.sim.crosstalk.choose_driver`), and shown as assumed.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.board import NET_SIGNAL
from fysa.coupling import choose_signals
from fysa.project_file import PIN_DRIVER
from fysa.sim.crosstalk import choose_driver
from fysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import CLOCK, DATA
from fysa.viewer.driver_panel import DriverPanel, make_driver
from fysa.viewer.plain_text import plain

log = logging.getLogger(__name__)

Pin = tuple[str, str]

COLUMNS = ("Signal", "Driver", "Driver model", "Frequency", "Pattern", "Receivers")
RX_COLUMNS = ("Receiver", "IBIS file", "IBIS model", "R to ground (Ω)", "C to ground (pF)",
              "Simulated as")
_KEY = Qt.ItemDataRole.UserRole


def _cell(text: str, *, edit: bool = False, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if not edit:
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if tip:
        it.setToolTip(plain(tip))
    return it


class DriversPage(QWidget):
    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self._loading = False
        self._dirty = True
        #: The design's signals: name -> its active pins with their nets.
        self._pins: dict[str, list[tuple[Pin, str]]] = {}
        self._pins_of: object = None
        self._drivers: dict[str, Pin] = {}
        self._rx: list[Pin] = []
        #: The signal shown on the right.
        self.signal: str | None = None

        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(split, 1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by signal or part…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        self.only_set = QCheckBox("Set up only")
        self.only_set.setToolTip("Only signals whose driver you marked or gave settings of its own")
        self.only_set.toggled.connect(self._apply_filter)
        row.addWidget(self.filter, 1)
        row.addWidget(self.only_set)
        ll.addLayout(row)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._on_row)
        ll.addWidget(self.table, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.head = QLabel()
        rl.addWidget(self.head)
        self.driver_box = QGroupBox("Driver")
        dl = QVBoxLayout(self.driver_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Driving pin"))
        self.driver = QComboBox()
        self.driver.setToolTip("The pin that drives this signal. Automatic: a pin with settings of "
                               "its own, else an IBIS output, else a guess from the parts on the "
                               "bus.")
        self.driver.currentIndexChanged.connect(self._later(self._on_driver))
        row.addWidget(self.driver, 1)
        dl.addLayout(row)
        row = QHBoxLayout()
        self.driver_ibis = QLabel()
        self.driver_ibis.setWordWrap(True)
        row.addWidget(self.driver_ibis, 1)
        self.driver_file = QPushButton("IBIS file…")
        self.driver_file.clicked.connect(lambda: self._browse(self._driver_part()))
        self.driver_clear = QPushButton("Remove")
        self.driver_clear.setToolTip("Take the IBIS file away from this part")
        self.driver_clear.clicked.connect(lambda: self.set_ibis(self._driver_part(), None))
        row.addWidget(self.driver_file)
        row.addWidget(self.driver_clear)
        dl.addLayout(row)
        self.panel = DriverPanel(window, choose=self._shown_pin)
        dl.addWidget(self.panel)
        rl.addWidget(self.driver_box)

        self.rx_box = QGroupBox("Receivers")
        vl = QVBoxLayout(self.rx_box)
        self.rx = QTableWidget(0, len(RX_COLUMNS))
        self.rx.setHorizontalHeaderLabels(RX_COLUMNS)
        self.rx.verticalHeader().setVisible(False)
        self.rx.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rx.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rx.setMinimumHeight(140)
        self.rx.itemChanged.connect(self._later(self._on_rx_value))
        self.rx.itemSelectionChanged.connect(self._on_rx_row)
        vl.addWidget(self.rx, 1)
        row = QHBoxLayout()
        self.rx_file = QPushButton("IBIS file for selected…")
        self.rx_file.clicked.connect(lambda: self._browse(self._rx_part()))
        self.rx_clear = QPushButton("Remove IBIS file")
        self.rx_clear.clicked.connect(lambda: self.set_ibis(self._rx_part(), None))
        row.addWidget(self.rx_file)
        row.addWidget(self.rx_clear)
        row.addStretch(1)
        vl.addLayout(row)
        rl.addWidget(self.rx_box, 1)
        note = QLabel("An IBIS file belongs to its part, so it is used on the part's other pins too.")
        note.setWordWrap(True)
        rl.addWidget(note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(right)
        split.addWidget(scroll)
        split.setSizes([620, 520])
        split.setChildrenCollapsible(False)
        self._show_signal()

    def _later(self, fn: Callable[[], None]) -> Callable[..., None]:
        """*fn* once Qt is done with the cell or list that was changed, which
        *fn* fills again."""
        def changed(*_a) -> None:
            if not self._loading:
                QTimer.singleShot(0, self, fn)
        return changed

    # --- what the project says --------------------------------------------------

    def _models(self) -> ModelSet:
        return ModelSet.from_dict(self.main.project.models if self.main.project else None)

    def _settings(self) -> SimSettings:
        return SimSettings.from_dict(self.main.project.sim_settings)

    def _read_pins(self) -> None:
        w = self.main
        by_net: dict[str, list[Pin]] = {}
        for comp in w.board.components:
            if comp.fitted and part_kind(comp.designator) in ("active", "connector"):
                for p in comp.pins:
                    if p.net:
                        by_net.setdefault(p.net, []).append((comp.designator, p.designator))
        self._pins = {}
        for x in w.xnets.xnets:
            pins = [(q, n) for n in x.nets for q in by_net.get(n, ())]
            if pins and w.board.net_role(x.nets[0]) == NET_SIGNAL:
                self._pins[x.name] = pins

    def refresh(self) -> None:
        """The design, or the project's drivers, models or settings changed."""
        self._dirty = True
        if self.isVisible():
            self._fill()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        if self._dirty:
            self._fill()

    # --- the signals ------------------------------------------------------------

    def _fill(self) -> None:
        w = self.main
        if w.board is None or w.project is None or w.xnets is None:
            return
        self._dirty = False
        if self._pins_of is not w.xnets:
            self._pins_of = w.xnets
            self._read_pins()
        ms, s = self._models(), self._settings()
        aggressors, *_ = choose_signals(w.board, w.project, w.xnets)
        # As the simulations count them, so that the same pin is assumed.
        bus: dict[str, int] = {}
        for a in aggressors:
            for d in {q[0] for q, _n in self._pins.get(a, ())}:
                bus[d] = bus.get(d, 0) + 1
        by_name = {x.name: x for x in w.xnets.xnets}
        self._drivers = {}
        self._loading = True
        try:
            self.table.setRowCount(len(self._pins))
            for r, (name, pins) in enumerate(sorted(self._pins.items())):
                drv = choose_driver(w.board, by_name[name], w.project, ms, bus,
                                    [q for q, _n in pins])
                assert drv is not None
                self._drivers[name] = drv
                marked = w.project.pin_role(*drv) == PIN_DRIVER
                st, found = ms.stimulus(*drv), ms.driver_setup(*drv)
                act = ms.activity(*drv, s)
                unit = "Mb/s" if act.own and act.kind == DATA else "MHz"
                rate = f"{act.hz / 1e6:g} {unit}"
                pattern = {CLOCK: "Clock", DATA: "Random data"}.get(st.pattern if st else "",
                                                                    "Settings")
                rx = [".".join(q) for q, _n in pins if q != drv]
                cells = (
                    _cell(name),
                    _cell(".".join(drv) + ("" if marked else " (assumed)")),
                    _cell(found[1].describe() if found
                          else ms.pin_model(*drv, DRIVER, s).describe()),
                    _cell(rate if st and st.rate_hz else f"{rate} (settings)"),
                    _cell(pattern),
                    _cell(", ".join(rx) or "none", tip="\n".join(rx[:40])))
                cells[0].setData(_KEY, (name, marked or st is not None or found is not None))
                for c, it in enumerate(cells):
                    self.table.setItem(r, c, it)
            if self.signal not in self._pins:
                self.signal = None
            self._select(self.signal)
        finally:
            self._loading = False
        self.table.resizeColumnsToContents()
        for c, most in ((0, 180), (2, 260), (5, 260)):
            self.table.setColumnWidth(c, min(self.table.columnWidth(c), most))
        self._apply_filter()
        self._show_signal()

    def _select(self, name: str | None) -> None:
        self.table.clearSelection()
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if name is not None and it is not None and it.text() == name:
                self.table.selectRow(r)

    def show_signal(self, name: str) -> None:
        """Pick the signal *name* in the table."""
        self._select(name)

    def _apply_filter(self, *_a) -> None:
        words = self.filter.text().lower().split()
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            assert it is not None
            text = " ".join(c.text() for c in (self.table.item(r, 0), self.table.item(r, 1),
                                               self.table.item(r, 5)) if c is not None).lower()
            self.table.setRowHidden(r, not all(x in text for x in words)
                                    or (self.only_set.isChecked() and not it.data(_KEY)[1]))

    def _on_row(self) -> None:
        if self._loading:
            return
        rows = self.table.selectionModel().selectedRows()
        it = self.table.item(rows[0].row(), 0) if rows else None
        self.signal = it.data(_KEY)[0] if it is not None else None
        self._show_signal()

    # --- the signal picked --------------------------------------------------------

    def _shown_pin(self) -> tuple[Pin, str] | None:
        """Its driving pin and that pin's net, for the driver settings."""
        drv = self._drivers.get(self.signal or "")
        return next(((q, n) for q, n in self._pins.get(self.signal or "", ()) if q == drv), None)

    def _driver_part(self) -> str | None:
        got = self._shown_pin()
        return got[0][0] if got else None

    def _show_signal(self) -> None:
        got = self._shown_pin()
        self.driver_box.setVisible(got is not None)
        self.rx_box.setVisible(got is not None)
        self.head.setText(plain(self.signal) if got else
                          "Pick a signal in the list to set up its driver and receivers.")
        if got is None or self.signal is None:
            return
        w, ms, s = self.main, self._models(), self._settings()
        drv = got[0]
        pins = [q for q, _n in self._pins[self.signal]]
        marked = w.project.pin_role(*drv) == PIN_DRIVER
        self._loading = True
        try:
            self.driver.clear()
            self.driver.addItem("Automatic" if marked else f"Automatic ({'.'.join(drv)})", None)
            for q in pins:
                self.driver.addItem(".".join(q), q)
            self.driver.setCurrentIndex(1 + pins.index(drv) if marked else 0)
            name, tip = self._file_text(ms, drv[0])
            self.driver_ibis.setText(plain(f"IBIS file of {drv[0]}: {name or 'none'}"))
            self.driver_ibis.setToolTip(plain(tip))
            self.driver_clear.setEnabled(bool(name))
            self._rx = [q for q in pins if q != drv]
            keep = self.rx.currentRow()
            self.rx.setRowCount(0)
            self.rx.setRowCount(len(self._rx))
            for r, q in enumerate(self._rx):
                self._fill_rx(r, q, ms, s)
            if self._rx:
                self.rx.selectRow(min(max(keep, 0), len(self._rx) - 1))
            self.rx.resizeColumnsToContents()
            self.rx.horizontalHeader().setSectionResizeMode(
                len(RX_COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        finally:
            self._loading = False
        self._on_rx_row()
        self.panel.refresh()

    @staticmethod
    def _file_text(ms: ModelSet, part: str) -> tuple[str, str]:
        """A part's IBIS file and component, short and in full."""
        spec = ms.part(part)
        path, comp = str(spec.get("ibis") or ""), str(spec.get("component") or "")
        if not path:
            return "", ""
        return Path(path).name + (f", {comp}" if comp else ""), path

    def _fill_rx(self, r: int, q: Pin, ms: ModelSet, s: SimSettings) -> None:
        key = ".".join(q)
        name, tip = self._file_text(ms, q[0])
        ov = ms.pins.get(key) or {}
        self.rx.setItem(r, 0, _cell(key))
        self.rx.setItem(r, 1, _cell(name or "none", tip=tip))
        choices = ms.ibis_choices(*q)
        self.rx.setItem(r, 2, _cell(choices[0][0] if len(choices) == 1 else ""))
        if len(choices) > 1:
            combo = QComboBox()
            for i, (model, text) in enumerate(choices):
                combo.addItem(model + (f" ({text})" if text else ""), model if i else "")
            combo.setCurrentIndex(max(combo.findData(ms.ibis_choice(*q)), 0))
            # Qt is done with the list before the table, and the list with it, is filled again.
            combo.currentIndexChanged.connect(lambda i: QTimer.singleShot(
                0, self, lambda: self._on_rx_model(key, choices[i][0] if i > 0 else "")))
            self.rx.setCellWidget(r, 2, combo)
        for c, k, scale in ((3, "r", 1.0), (4, "c", 1e12)):
            v = ov.get(k)
            self.rx.setItem(r, c, _cell("" if v is None else f"{v * scale:.6g}", edit=True, tip=(
                "Blank: from the IBIS model, else the settings. A value here is used in place of "
                "the pin's IBIS model.")))
        self.rx.setItem(r, 5, _cell(ms.pin_model(*q, RECEIVER, s).describe()))

    def _rx_part(self) -> str | None:
        r = self.rx.currentRow()
        return self._rx[r][0] if 0 <= r < len(self._rx) else None

    def _on_rx_row(self) -> None:
        part = self._rx_part()
        self.rx_file.setEnabled(part is not None)
        self.rx_clear.setEnabled(part is not None and bool(self._models().part(part).get("ibis")))

    # --- changes ------------------------------------------------------------------

    def _on_driver(self) -> None:
        if self.signal is None:
            return
        q = self.driver.currentData()
        if q is not None:
            make_driver(self.main, *q)
        else:
            for p, _n in self._pins[self.signal]:
                if self.main.project.pin_role(*p) == PIN_DRIVER:
                    self.main.project.set_pin_role(*p, None)
        self.main.driver_setup_changed()

    def _on_rx_model(self, key: str, model: str) -> None:
        chosen = {k: m for k, m in (self.main.project.models.get("pin_ibis") or {}).items()
                  if k != key}
        if model:
            chosen[key] = model
        self._store("pin_ibis", chosen)

    def _on_rx_value(self) -> None:
        """An R or C was typed: a pin override, as in Simulation > Models."""
        pins = {k: dict(v) for k, v in (self.main.project.models.get("pins") or {}).items()}
        before = {k: dict(v) for k, v in pins.items()}
        for r, q in enumerate(self._rx):
            key = ".".join(q)
            spec = pins.get(key, {})
            for c, k, scale in ((3, "r", 1.0), (4, "c", 1e12)):
                it = self.rx.item(r, c)
                text = it.text().strip() if it is not None else ""
                old = spec.get(k)
                if text == ("" if old is None else f"{old * scale:.6g}"):
                    continue
                if not text:
                    spec.pop(k, None)
                    continue
                try:
                    v = float(text) / scale
                except ValueError:
                    continue                    # the old value is shown again
                if 0 <= v < float("inf") and (v > 0 or k == "c"):
                    spec[k] = v
            if spec:
                pins[key] = spec
            else:
                pins.pop(key, None)
        if pins != before:
            self._store("pins", pins)
        else:
            self._show_signal()

    def _browse(self, part: str | None) -> None:
        if part is None:
            return
        w = self.main
        path, _ = QFileDialog.getOpenFileName(
            self, f"IBIS model of {part}", str(w.design.parent) if w.design else "",
            "IBIS (*.ibs *.IBS);;All files (*)")
        if not path:
            return
        from fysa.sim.ibis import load_ibis
        try:
            names = list(load_ibis(path).components)
        except Exception as e:  # noqa: BLE001 - shown to the user
            QMessageBox.warning(self, "IBIS file", plain(f"{path} could not be read: {e}"))
            return
        if not names:
            QMessageBox.warning(self, "IBIS file", plain(f"{path} has no components."))
            return
        name = names[0]
        if len(names) > 1:
            name, ok = QInputDialog.getItem(self, "IBIS component",
                                            plain(f"Which component of the file is {part}?"), names, 0,
                                            False)
            if not ok:
                return
        self.set_ibis(part, path, name)

    def set_ibis(self, part: str | None, path: str | None, component: str = "") -> None:
        """Give *part* an IBIS file and component, or with None take it away."""
        if part is None:
            return
        parts = {k: dict(v) for k, v in (self.main.project.models.get("parts") or {}).items()}
        spec = {k: v for k, v in parts.pop(part, {}).items() if k not in ("ibis", "component")}
        if path:
            spec.update(ibis=path, **({"component": component} if component else {}))
        if spec:
            parts[part] = spec
        self._store("parts", parts)

    def _store(self, key: str, values: dict) -> None:
        w = self.main
        models = {k: v for k, v in w.project.models.items() if k != key}
        if values:
            models[key] = values
        w.project.models = models
        w.sim_setup.show_models()
        w.driver_setup_changed()
