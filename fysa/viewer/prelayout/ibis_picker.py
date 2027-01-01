"""Choosing an IBIS model: a file, a search over its models, the details.

FPGA files hold a thousand models or more; the picker lists them all from
the file's index (:mod:`fysa.sim.ibis_index`, built once in the background
for a large file) and narrows them as words are typed - the model's name,
its type and the pin signal names that use it all count, so ``lvds 1.3`` or
``hstl12 40`` find what an I/O standard and drive strength name.

Selecting a model shows what FYSA will use of it: type, rails, C_comp,
V-t waveforms or ramp, thresholds per corner, temperature range, whether
the file pairs it ([Diff Pin], with its threshold) and terminates the pair
([Series Pin Mapping]), and whether it is IBIS-AMI (simulated without its
algorithmic part). Its curves are drawn beside the list with those of the
models ticked under *Compare* (:mod:`fysa.viewer.prelayout.ibis_preview`).
"""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
)

from fysa.sim.ibis_index import IbisLibrary, open_library
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_controls import swatch
from fysa.viewer.prelayout.ibis_preview import MOST, SELECTED, IbisPreview, Shown, colour

_RECENT_KEY = "prelayout/recent_ibis"


def recent_ibis_files() -> list[str]:
    from fysa.viewer.prefs import _settings
    try:
        v = _settings().value(_RECENT_KEY, [])
    except Exception:  # noqa: BLE001
        return []
    if isinstance(v, str):
        v = [v]
    return [str(x) for x in (v or []) if x]


def remember_ibis_file(path: str) -> None:
    from fysa.viewer.prefs import _save
    items = [path] + [x for x in recent_ibis_files() if x.lower() != path.lower()]
    _save(_RECENT_KEY, items[:12])


class _Indexer(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            lib = open_library(self.path, progress=self.progress.emit)
        except Exception as e:  # noqa: BLE001 - shown in the dialog
            self.failed.emit(f"{type(e).__name__}: {e}")
            return
        self.done.emit(lib)


class IbisPicker(QDialog):
    """``exec()`` then :attr:`file` and :attr:`model` (None when cancelled).
    *fixed*: only a model of *file* is asked for."""

    COLS = ("Model", "Type", "V", "C_comp", "V-t", "AMI", "Pins", "Compare")
    PINS, COMPARE = 6, 7             # Compare is shown first

    def __init__(self, parent=None, *, file: str = "", model: str = "",
                 drivers_only: bool = False, base_dir: Path | None = None,
                 fixed: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose IBIS Model")
        room = self.screen().availableSize()
        self.resize(min(1240, room.width() - 40), min(800, room.height() - 60))
        self.lib: IbisLibrary | None = None
        self.file: str | None = None
        self.model: str | None = None
        self.paired = False
        self._want = model
        #: the ticked models and the colour each keeps
        self._compare: dict[str, int] = {}
        self._base = base_dir
        self._thread: QThread | None = None
        self._worker: _Indexer | None = None
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.file_combo = QComboBox()
        self.file_combo.setEditable(True)
        self.file_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        files = recent_ibis_files()
        if file and file not in files:
            files.insert(0, file)
        self.file_combo.addItems(files)
        if file:
            self.file_combo.setCurrentText(file)
        le = self.file_combo.lineEdit()
        if le is not None:
            le.returnPressed.connect(self._load_current)
        self.file_combo.activated.connect(lambda _i: self._load_current())
        row.addWidget(QLabel("IBIS file"))
        row.addWidget(self.file_combo, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        self.file_combo.setEnabled(not fixed)
        browse.setVisible(not fixed)
        row.addWidget(browse)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: words in the model name, type or pin names "
                                       "(e.g. lvds 1.3, hstl12 40)")
        self.search.textChanged.connect(self._fill)
        row.addWidget(self.search, 1)
        self.drivers = QCheckBox("Only models that can drive")
        self.drivers.setChecked(drivers_only)
        self.drivers.toggled.connect(self._fill)
        row.addWidget(self.drivers)
        lay.addLayout(row)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color: {_T()['fg_dim']};")
        lay.addWidget(self.status)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(list(self.COLS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(
            self.PINS, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().moveSection(self.COMPARE, 0)
        self.table.setIconSize(QSize(18, 12))
        # An empty tick box is hard to see on the dark theme without an outline.
        self.table.setStyleSheet("QTableWidget::indicator:unchecked { width: 12px; height: 12px;"
                                 f" border: 1px solid {_T()['fg_dim']}; border-radius: 2px; }}")
        self.table.itemSelectionChanged.connect(self._on_pick)
        self.table.itemChanged.connect(self._on_tick)
        self.table.doubleClicked.connect(
            lambda i: self._accept() if i.column() != self.COMPARE else None)
        split.addWidget(self.table)
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(False)
        self.preview = IbisPreview(receiver=not drivers_only)
        self.preview.removed.connect(self._untick)
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.preview)
        right.addWidget(self.detail)
        right.setStretchFactor(0, 1)
        right.setSizes([480, 180])
        split.addWidget(right)
        split.setSizes([620, 620])
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        self._ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setEnabled(False)
        lay.addWidget(bb)
        if self.file_combo.currentText():
            self._load_current()

    # --- loading ------------------------------------------------------------------

    def _resolve(self, text: str) -> Path:
        p = Path(text)
        if not p.is_absolute() and self._base is not None:
            p = self._base / p
        return p

    def _browse(self) -> None:
        start = str(self._resolve(self.file_combo.currentText()).parent) \
            if self.file_combo.currentText() else ""
        path, _ = QFileDialog.getOpenFileName(self, "IBIS file", start,
                                              "IBIS models (*.ibs *.IBS);;All files (*)")
        if path:
            self.file_combo.setCurrentText(path)
            self._load_current()

    def _load_current(self) -> None:
        text = self.file_combo.currentText().strip()
        if not text:
            return
        p = self._resolve(text)
        if not p.exists():
            self.status.setText(plain(f"Not found: {p}"))
            return
        if self._thread is not None:
            return
        self.status.setText(plain(f"Reading {p.name}…"))
        self.table.setRowCount(0)
        self._thread = QThread(self)
        self._worker = _Indexer(p)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.status.setText)
        self._worker.done.connect(self._on_loaded)
        self._worker.failed.connect(self._on_failed)
        self._worker.done.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._thread_done)
        self._thread.start()

    def _thread_done(self) -> None:
        self._thread = None
        self._worker = None

    def wait_loaded(self, ms: int = 120000) -> bool:
        """Block until the file is read (tests)."""
        from PySide6.QtCore import QCoreApplication, QElapsedTimer
        t = QElapsedTimer()
        t.start()
        while self._thread is not None and t.elapsed() < ms:
            QCoreApplication.processEvents()
        return self.lib is not None

    def _on_failed(self, msg: str) -> None:
        self.status.setText(plain(f"Could not read the file: {msg}"))

    def _on_loaded(self, lib: IbisLibrary) -> None:
        self.lib = lib
        self._compare.clear()
        remember_ibis_file(str(lib.path))
        comps = ", ".join(lib.components) or "no [Component]"
        self.status.setText(plain(f"{lib.file_name}: IBIS {lib.version}, {len(lib.summaries)} "
                            f"models ({comps})" + (" - indexed" if lib.indexed else "")))
        self._fill()
        if self._want:
            self.select(self._want)

    def _fill(self) -> None:
        if self.lib is None:
            return
        found = self.lib.search(self.search.text(),
                                can_drive=True if self.drivers.isChecked() else None)
        t = self.table
        picked = self._picked()
        t.selectionModel().clear()   # the rows are about to hold other models
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.setRowCount(len(found))
        for r, s in enumerate(found):
            vt = f"{s.n_rising}/{s.n_falling}" if (s.n_rising or s.n_falling) else \
                ("ramp" if s.has_ramp else "-")
            vals = (s.name, s.model_type, f"{s.v_range:g}" if s.v_range else "-",
                    f"{s.c_comp_f * 1e12:.2f} pF" if s.c_comp_f else "-", vt,
                    "yes" if s.ami else "", ", ".join(s.signals[:4])
                    + (f" (+{len(s.signals) - 4})" if len(s.signals) > 4 else ""))
            for c, v in enumerate(vals):
                t.setItem(r, c, QTableWidgetItem(v))
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                          | Qt.ItemFlag.ItemIsUserCheckable)
            self._mark(tick, s.name)
            t.setItem(r, self.COMPARE, tick)
        t.setSortingEnabled(True)
        t.blockSignals(False)
        t.resizeColumnsToContents()
        shown = f"{len(found)} of {len(self.lib.summaries)} models"
        base = self.status.text().split(" | ")[0]
        self.status.setText(plain(f"{base} | {shown}"))
        if picked:
            self.select(picked)

    def _row(self, name: str) -> int | None:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.text() == name:
                return r
        return None

    def _picked(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        it = self.table.item(rows[0].row(), 0) if rows else None
        return it.text() if it is not None else ""

    def select(self, name: str) -> None:
        r = self._row(name)
        if r is not None:
            self.table.selectRow(r)
            self.table.scrollTo(self.table.model().index(r, 0))

    # --- comparing ----------------------------------------------------------------

    def _mark(self, tick: QTableWidgetItem, name: str) -> None:
        """Show on a model's tick whether it is compared, and its colour."""
        slot = self._compare.get(name)
        tick.setCheckState(Qt.CheckState.Unchecked if slot is None else Qt.CheckState.Checked)
        tick.setIcon(QIcon() if slot is None else QIcon(swatch(colour(slot))))

    def _on_tick(self, item: QTableWidgetItem) -> None:
        it = self.table.item(item.row(), 0)
        if item.column() != self.COMPARE or it is None:
            return
        name = it.text()
        if item.checkState() != Qt.CheckState.Checked:
            self._compare.pop(name, None)
        elif name not in self._compare and len(self._compare) < MOST:
            self._compare[name] = min(set(range(MOST)) - set(self._compare.values()))
        self.table.blockSignals(True)
        self._mark(item, name)       # a tick too many is taken off again
        self.table.blockSignals(False)
        self.table.viewport().update()
        self._show_preview()

    def _untick(self, name: str) -> None:
        r = self._row(name)
        tick = self.table.item(r, self.COMPARE) if r is not None else None
        if tick is not None:
            tick.setCheckState(Qt.CheckState.Unchecked)
        else:                        # the search hides it
            self._compare.pop(name, None)
            self._show_preview()

    def _show_preview(self) -> None:
        slots = dict(self._compare)
        picked = self._picked()
        if picked:
            slots.setdefault(picked, SELECTED)
        shown = []
        for name, slot in slots.items():
            try:
                model = self.lib.model(name) if self.lib is not None else None
            except Exception:  # noqa: BLE001 - the details say why
                continue
            if model is not None:
                shown.append(Shown(name, model, slot, name in self._compare))
        self.preview.show_models(shown)

    def _on_pick(self) -> None:
        name = self._picked()
        self._ok.setEnabled(bool(name))
        self.detail.setHtml(model_html(self.lib, name) if name and self.lib is not None else "")
        self._show_preview()

    def _accept(self) -> None:
        name = self._picked()
        if not name or self.lib is None:
            return
        self.model = name
        self.file = str(self.lib.path)
        self.paired = self.lib.pair_info(self.model) is not None
        self.accept()


def model_html(lib: IbisLibrary, name: str) -> str:
    """What FYSA will use of a model, as HTML."""
    t = _T()
    try:
        m = lib.model(name)
    except Exception as e:  # noqa: BLE001
        return f"<p style='color:{t['err']}'>Could not read {html.escape(name)}: {html.escape(str(e))}</p>"
    rows: list[tuple[str, str]] = [("Type", m.model_type)]

    def tmm(x, unit: str, scale: float = 1.0) -> str:
        if x is None or x.typ is None:
            return "-"
        vals = [x.get(c) for c in ("typ", "min", "max")]
        return " / ".join(f"{v * scale:.4g}" if v is not None else "NA" for v in vals) + \
            f" {unit} (typ / min / max)"
    rows.append(("Voltage", tmm(m.voltage_range, "V")))
    rows.append(("C_comp", tmm(m.c_comp, "pF", 1e12)))
    if m.temperature_range is not None:
        rows.append(("Temperature", tmm(m.temperature_range, "°C")))
    if m.rising or m.falling:
        fx = ", ".join(f"{w.r_fixture:g} Ω to {w.v_fixture.typ:g} V" for w in m.rising)
        rows.append(("Switching", f"{len(m.rising)} rising / {len(m.falling)} falling V-t "
                     f"tables ({fx})"))
    elif m.ramp is not None:
        rows.append(("Switching", "[Ramp] only"))
    for key in ("vinh", "vinl"):
        if m.model_spec.get(key) is not None or getattr(m, key) is not None:
            spec = m.model_spec.get(key)
            rows.append((key.capitalize(), tmm(spec, "V") if spec is not None
                         else f"{getattr(m, key):g} V"))
    pair = lib.pair_info(name)
    if pair is not None:
        txt = f"pins {pair.pin} / {pair.inv_pin}"
        if pair.vdiff is not None:
            txt += f", receiver threshold ±{pair.vdiff * 1e3:g} mV"
        rows.append(("Pair ([Diff Pin])", txt))
        if pair.series_model:
            rows.append(("On-die termination",
                         f"{pair.series_model}: {tmm(pair.r_series, 'Ω')}"))
    if m.algorithmic:
        rows.append(("IBIS-AMI", f"{m.algorithmic} - the analog buffer is simulated; the "
                     "algorithmic (equaliser) part is not"))
    if m.submodels:
        rows.append(("Not modelled", "[Add Submodel] " + ", ".join(m.submodels)))
    users = lib.pins_of(name)
    if users:
        sig = ", ".join(f"{comp.pins[p].signal_name} ({p})" for comp, p in users[:6])
        rows.append(("Used by", sig + (" …" if len(users) > 6 else "")))
    body = "".join(f"<tr><td style='color:{t['fg_dim']}; padding-right:8px'>{html.escape(k)}</td>"
                   f"<td>{html.escape(v)}</td></tr>" for k, v in rows)
    return f"<h3>{html.escape(name)}</h3><table>{body}</table>"

