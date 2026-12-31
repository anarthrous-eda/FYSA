"""Simulation > Drivers and receivers: every signal's two ends, without the board.

The table on the left lists the signals with the pin that drives each, what it
is modelled as, its frequency and its pattern. On the right are the selected
signal's settings: which pin drives, what it sends and how it is modelled
(:class:`fysa.viewer.driver_panel.DriverPanel`), and the receiving pins with
their IBIS model, resistance and capacitance. Marking a pin as driver or
receiver on the Board tab opens this page on it (:meth:`DriversPage.show_pin`).

Nothing is kept here: it all goes to the project's models and pin roles. The
driver of a signal that has none marked is worked out as the simulations do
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
from fysa.project_file import PIN_DRIVER, PIN_RECEIVER
from fysa.sim.crosstalk import choose_driver
from fysa.sim.models import DRIVER, NO_IBIS, RECEIVER, ModelSet, part_kind
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import CLOCK, DATA
from fysa.viewer.driver_panel import (
    DriverPanel,
    describe,
    make_driver,
    pick_ibis_model,
    pin_text,
    pin_value,
    with_ibis,
)
from fysa.viewer.plain_text import plain

log = logging.getLogger(__name__)

Pin = tuple[str, str]

COLUMNS = ("Signal", "Driver", "Driver model", "Frequency", "Pattern", "Receivers")
RX_COLUMNS = ("Receiver", "IBIS file", "IBIS model", "R to ground (Ω)", "C to ground (pF)",
              "Edge (ns)", "Simulated as")
#: The receivers' columns that hold ``models.pins`` values, and the units of
#: the cell per stored unit.
RX_VALUES = ((3, "r", 1.0), (4, "c", 1e12), (5, "rise_s", 1e9))
RX_TIP = ("Blank: from the IBIS model, else the settings. A value here is used in place of the "
          "pin's IBIS model.")
RX_EDGE_TIP = "10-90 % edge of this pin where it drives. Not used while it receives."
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
        self.driver_show = self._board_button()
        self.driver_show.clicked.connect(lambda: self._show_on_board(self._drivers.get(
            self.signal or "")))
        row.addWidget(self.driver_show)
        self.driver_note, self.driver_role = self._note_row(dl, self._driver_pin)
        self.panel = DriverPanel(window, choose=self._shown_pin, browse=self._browse)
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
        self.rx_file.clicked.connect(self._on_rx_file)
        self.rx_clear = QPushButton("Remove IBIS file")
        self.rx_clear.clicked.connect(lambda: self.set_ibis(self._rx_part(), None))
        self.rx_show = self._board_button()
        self.rx_show.clicked.connect(lambda: self._show_on_board(self._rx_pin()))
        row.addWidget(self.rx_file)
        row.addWidget(self.rx_clear)
        row.addStretch(1)
        row.addWidget(self.rx_show)
        vl.addLayout(row)
        self.rx_note, self.rx_role = self._note_row(vl, self._rx_pin)
        rl.addWidget(self.rx_box, 1)
        note = QLabel("An IBIS file belongs to its part, so it is used on the part's other pins too.")
        note.setWordWrap(True)
        rl.addWidget(note)
        scroll = self.right_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(right)
        split.addWidget(scroll)
        split.setSizes([620, 520])
        split.setChildrenCollapsible(False)
        self._show_signal()

    @staticmethod
    def _board_button() -> QPushButton:
        b = QPushButton("Show on board")
        b.setToolTip("Go to the Board tab with this signal and this pin selected")
        return b

    def _note_row(self, lay: QVBoxLayout, pin: Callable[[], Pin | None]
                  ) -> tuple[QLabel, QPushButton]:
        """A line about a pin whose stored role is not what the page shows, and
        the button that removes that role."""
        row = QHBoxLayout()
        note = QLabel()
        note.setWordWrap(True)
        b = QPushButton("Remove stored role")
        b.setToolTip("Remove the role an earlier version of FYSA stored with this pin's "
                     "resistance and capacitance")
        b.clicked.connect(lambda: self._drop_role(pin()))
        row.addWidget(note, 1)
        row.addWidget(b)
        lay.addLayout(row)
        return note, b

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

    def shown_pins(self) -> set[str]:
        """Every pin (``PART.PIN``) that is on one of the signals here."""
        self._sync_pins()
        return {".".join(q) for pins in self._pins.values() for q, _n in pins}

    def _sync_pins(self) -> None:
        if self._pins_of is not self.main.xnets:
            self._pins_of = self.main.xnets
            self._read_pins()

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
        self._sync_pins()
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
                          else describe(ms.pin_model(*drv, DRIVER, s))),
                    _cell(rate if st and st.rate_hz else f"{rate} (settings)"),
                    _cell(pattern),
                    _cell(", ".join(rx) or "none", tip="\n".join(rx[:40])))
                own = ".".join(drv)
                cells[0].setData(_KEY, (name, marked or st is not None or found is not None
                                        or own in ms.pins or own in ms.pin_ibis))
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

    def show_pin(self, name: str, pin: Pin) -> bool:
        """Open the signal *name* at *pin*: its driver's settings, or the
        receiver's row. False for a pin that is not on the page."""
        self._sync_pins()
        if pin not in [q for q, _n in self._pins.get(name, ())]:
            return False
        if self._dirty:
            self.signal = name
            self._fill()
        self._select(name)
        rows = self.table.selectionModel().selectedRows()
        if rows and self.table.isRowHidden(rows[0].row()):
            self.filter.clear()
            self.only_set.setChecked(False)
        if rows:
            self.table.scrollTo(rows[0])
        if pin in self._rx:
            r = self._rx.index(pin)
            self.rx.selectRow(r)
            self.rx.scrollTo(self.rx.model().index(r, 0))
            # Once the page is laid out: it may only now be shown.
            QTimer.singleShot(0, self,
                              lambda: self.right_scroll.ensureWidgetVisible(self.rx_box))
        else:
            self.right_scroll.verticalScrollBar().setValue(0)
        return True

    def _show_on_board(self, pin: Pin | None) -> None:
        if pin is not None:
            self.main.show_pin(*pin)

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

    def _driver_pin(self) -> Pin | None:
        got = self._shown_pin()
        return got[0] if got else None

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
            self._rx = [q for q in pins if q != drv]
            keep = self.rx.currentRow()
            self.rx.setRowCount(0)
            self.rx.setRowCount(len(self._rx))
            for r, q in enumerate(self._rx):
                self._fill_rx(r, q, ms, s)
            self.rx.setColumnHidden(5, not any((ms.pins.get(".".join(q)) or {}).get("rise_s")
                                               for q in self._rx))
            if self._rx:
                self.rx.selectRow(min(max(keep, 0), len(self._rx) - 1))
            self.rx.resizeColumnsToContents()
            self.rx.horizontalHeader().setSectionResizeMode(
                len(RX_COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        finally:
            self._loading = False
        self._on_rx_row()
        self._show_driver_note(ms, drv)
        self.panel.refresh()

    def _show_driver_note(self, ms: ModelSet, drv: Pin) -> None:
        text, role = "", self._stored_role(ms, drv, DRIVER)
        if role and ms.driver_setup(*drv) is None:
            text = (f"{'.'.join(drv)} is stored with the role {role}, from an earlier version of "
                    "FYSA, so it is not simulated as a driver.")
        elif self.main.project.pin_role(*drv) == PIN_RECEIVER:
            text = (f"{'.'.join(drv)} is marked as a receiver, but no other pin is marked as the "
                    "driver and the simulations take this one. Pick the driving pin above.")
            role = ""
        else:
            role = ""
        self.driver_note.setText(plain(text))
        self.driver_note.setVisible(bool(text))
        self.driver_role.setVisible(bool(role))

    @staticmethod
    def _stored_role(ms: ModelSet, pin: Pin, shown: str) -> str:
        """The role stored with the pin's resistance or capacitance, where it is
        used and is another than the one the page shows the pin in."""
        ov = ms.pins.get(".".join(pin)) or {}
        role = str(ov.get("role") or "")
        used = ov.get("r") is not None or ov.get("c") is not None
        return role if used and role != shown else ""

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
        marked = self.main.project.pin_role(*q) == PIN_RECEIVER
        self.rx.setItem(r, 0, _cell(key + (" (marked)" if marked else ""), tip=(
            "Marked as a receiver on the Board tab" if marked else "")))
        self.rx.setItem(r, 1, _cell(name or "none", tip=tip))
        choices, off = ms.ibis_choices(*q), ms.ibis_off(*q)
        self.rx.setItem(r, 2, _cell(choices[0][0] if len(choices) == 1 and not off else ""))
        if len(choices) > 1 or (choices and off):
            combo = QComboBox()
            stored = [model if i else "" for i, (model, _text) in enumerate(choices)] + [NO_IBIS]
            for (model, text), d in zip([*choices, ("Not used", "")], stored, strict=True):
                combo.addItem(model + (f" ({text})" if text else ""), d)
            combo.setCurrentIndex(max(combo.findData(NO_IBIS if off else ms.ibis_choice(*q)), 0))
            # Qt is done with the list before the table, and the list with it, is filled again.
            combo.currentIndexChanged.connect(lambda i: QTimer.singleShot(
                0, self, lambda: self._on_rx_model(key, stored[i])))
            self.rx.setCellWidget(r, 2, combo)
        elif ms.ibis_unmatched(*q):
            picked = ms.ibis_picked(*q)
            combo = QComboBox()
            combo.setToolTip(plain(ms.ibis_unmatched(*q)))
            combo.addItem("Not used", "")
            if picked:
                combo.addItem(picked, picked)
            combo.addItem("Choose IBIS Model…", None)
            combo.setCurrentIndex(1 if picked else 0)
            offered = [combo.itemData(i) for i in range(combo.count())]
            combo.currentIndexChanged.connect(lambda i: QTimer.singleShot(
                0, self, lambda: self._on_rx_unmatched(q, offered[i])))
            self.rx.setCellWidget(r, 2, combo)
        for c, k, scale in RX_VALUES:
            self.rx.setItem(r, c, _cell(pin_text(ov.get(k), scale), edit=True,
                                        tip=RX_EDGE_TIP if k == "rise_s" else RX_TIP))
        self.rx.setItem(r, 6, _cell(describe(ms.pin_model(*q, RECEIVER, s))))

    def _rx_pin(self) -> Pin | None:
        r = self.rx.currentRow()
        return self._rx[r] if 0 <= r < len(self._rx) else None

    def _rx_part(self) -> str | None:
        pin = self._rx_pin()
        return pin[0] if pin else None

    def _on_rx_row(self) -> None:
        pin, ms = self._rx_pin(), self._models()
        for b in (self.rx_file, self.rx_show):
            b.setEnabled(pin is not None)
        self.rx_clear.setEnabled(pin is not None and bool(ms.part(pin[0]).get("ibis")))
        role = self._stored_role(ms, pin, RECEIVER) if pin else ""
        if pin:
            self.rx_note.setText(plain(
                f"{'.'.join(pin)} is stored with the role {role}, from an earlier version of FYSA, "
                f"and is simulated as a {role}."))
        self.rx_note.setVisible(bool(role))
        self.rx_role.setVisible(bool(role))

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

    def _on_rx_unmatched(self, q: Pin, model: str | None) -> None:
        """A model for a pin the file offers none; None: ask for it."""
        if model is None:
            model = pick_ibis_model(self, self._models(), *q, driver=False)
            if model is None or q not in self._rx:
                self._show_signal()             # as it was
                return
        if model and (drv := self._driver_pin()) is not None:
            make_driver(self.main, *drv)        # else an I/O model can move the assumed driver
        self._on_rx_model(".".join(q), model)

    def _on_rx_value(self) -> None:
        """A receiver's R, C or edge was typed."""
        pins = {k: dict(v) for k, v in (self.main.project.models.get("pins") or {}).items()}
        before = {k: dict(v) for k, v in pins.items()}
        for r, q in enumerate(self._rx):
            key = ".".join(q)
            had = key in pins
            spec = pins.get(key, {})
            for c, k, scale in RX_VALUES:
                it = self.rx.item(r, c)
                text = it.text().strip() if it is not None else ""
                if text == pin_text(spec.get(k), scale):
                    continue
                v = pin_value(k, text, scale)
                if not text:
                    spec.pop(k, None)
                elif v is not None:             # else the old value is shown again
                    spec[k] = v
            if spec:
                pins[key] = spec
            elif had and before[key]:
                del pins[key]
        if pins != before:
            self._store("pins", pins)
        else:
            self._show_signal()

    def _drop_role(self, pin: Pin | None) -> None:
        if pin is None:
            return
        pins = {k: dict(v) for k, v in (self.main.project.models.get("pins") or {}).items()}
        pins.get(".".join(pin), {}).pop("role", None)
        self._store("pins", pins)

    def _on_rx_file(self) -> None:
        part = self._rx_part()
        got = self._browse(part) if part is not None else None
        if got is not None:
            self.set_ibis(part, *got)

    def _browse(self, part: str) -> tuple[str, str] | None:
        """Ask for an IBIS file for *part*, and which of its components it is."""
        w = self.main
        path, _ = QFileDialog.getOpenFileName(
            self, f"IBIS model of {part}", str(w.design.parent) if w.design else "",
            "IBIS (*.ibs *.IBS);;All files (*)")
        if not path:
            return None
        from fysa.sim.ibis import load_ibis
        try:
            names = list(load_ibis(path).components)
        except Exception as e:  # noqa: BLE001 - shown to the user
            QMessageBox.warning(self, "IBIS file", plain(f"{path} could not be read: {e}"))
            return None
        if not names:
            QMessageBox.warning(self, "IBIS file", plain(f"{path} has no components."))
            return None
        name = names[0]
        if len(names) > 1:
            name, ok = QInputDialog.getItem(self, "IBIS component",
                                            plain(f"Which component of the file is {part}?"), names, 0,
                                            False)
            if not ok:
                return None
        return path, name

    def set_ibis(self, part: str | None, path: str | None, component: str = "") -> None:
        """Give *part* an IBIS file and component, or with None take it away."""
        if part is None:
            return
        self._store("parts", with_ibis(self.main.project.models.get("parts"), part, path,
                                       component))

    def _store(self, key: str, values: dict) -> None:
        w = self.main
        models = {k: v for k, v in w.project.models.items() if k != key}
        if values:
            models[key] = values
        w.project.models = models
        if key == "parts":
            w.sim_setup.show_models()
        w.driver_setup_changed()
