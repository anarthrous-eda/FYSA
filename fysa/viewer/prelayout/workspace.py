"""The What-if workspace strip, inline parameter editor and receiver readout."""
from __future__ import annotations

import math

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fysa.prelayout.metrics import ReceiverMetrics
from fysa.prelayout.run import CaseResult
from fysa.prelayout.topology import Block, Topology, coerce, default_params, param_specs, spec
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain


def _number(value: float, *, sign: bool = False) -> str:
    if not math.isfinite(value):
        return "—"
    # Show small negative margins instead of rounding them to a false zero.
    fmt = ".2g" if 0 < abs(value) < 1 else ".1f"
    return format(value, ("+" if sign else "") + fmt).removesuffix(".0")


def badge(m: ReceiverMetrics) -> tuple[str, bool | None]:
    if m.passed is None:
        return "No margin", None
    status = "PASS" if m.passed else "FAIL"
    return f"{status} {_number(1e3 * m.worst_margin_v, sign=True)} mV", m.passed


def measurements(case: CaseResult | None) -> dict[str, ReceiverMetrics]:
    """Canvas badges represent the physical receiver. AMI has a separate table row."""
    if not case or case.error:
        return {}
    return {m.block: m for m in case.metrics if not m.probe.endswith(".ami")}


def changes(a: Topology, b: Topology) -> list[str]:
    """A short audit trail for A/B, excluding layout and the file name."""
    out = []
    if a.settings != b.settings:
        out.append("Simulation settings changed")
    if a.sweeps != b.sweeps:
        out.append("Sweeps changed")
    if a.wires != b.wires:
        out.append("Connections changed")
    before = {blk.id: blk for blk in a.blocks}
    for blk in b.blocks:
        old = before.pop(blk.id, None)
        if old is None or old.type != blk.type:
            out.append(f"{blk.id} added or replaced")
            continue
        for p in param_specs(blk.type):
            x, y = old.p(p.key), blk.p(p.key)
            if x != y:
                name = f"{blk.id}  {p.label}"
                if p.sweepable:
                    out.append(f"{name}   {x:g} → {y:g} {p.unit}".rstrip())
                else:
                    out.append(f"{name} changed")
    out.extend(f"{bid} removed" for bid in before)
    return out


class QuickEdit(QWidget):
    """Edit an applicable numeric parameter without opening the full Inspector."""
    edited = Signal(str, str, object)
    invalid = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.block: Block | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 4, 0)
        self.name = QLabel()
        self.name.setMaximumWidth(95)
        self.name.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        themed_style(self.name, lambda t: f"color: {t['accent']}; font-weight: 600;")
        self.param = QComboBox()
        self.param.setAccessibleName("Parameter")
        self.param.setMaximumWidth(180)
        self.param.setMinimumWidth(94)
        self.value = QLineEdit()
        self.value.setFixedWidth(86)
        self.value.setAccessibleName("Parameter value")
        self.value.setToolTip("Enter a value with optional units and press Enter")
        self.unit = QLabel()
        self.length = QSlider(Qt.Orientation.Horizontal)
        self.length.setAccessibleName("Line length in millimetres")
        self.length.setToolTip("Drag to preview line length in mm. Release to apply one edit.")
        self.length.setMinimumWidth(52)
        self.length.setMaximumWidth(190)
        self.length.setTracking(False)
        self.length.sliderMoved.connect(lambda v: self.value.setText(str(v)))
        self.length.valueChanged.connect(self._slide)
        for w in (self.name, self.param, self.value, self.unit, self.length):
            row.addWidget(w)
        self.param.currentIndexChanged.connect(self._load)
        self.value.returnPressed.connect(self._submit)
        self.value.editingFinished.connect(self._load)
        self.hide()

    def show_block(self, topo: Topology, block: Block | None) -> None:
        if block is self.block and (self.length.isSliderDown() or (
                self.value.hasFocus() and self.value.isModified())):
            return
        previous = self.param.currentData() if self.block and block and (
            self.block.type == block.type) else "length_mm"
        self.block = block
        if block is None:
            self.hide()
            return
        self.name.setText(plain(block.id))
        self.name.setToolTip(plain(block.id))
        params = {**default_params(block.type), **block.params}
        swept = {s.key for s in topo.sweeps if s.block == block.id and s.values}
        with QSignalBlocker(self.param):
            self.param.clear()
            for p in param_specs(block.type):
                if p.sweepable and p.applies(params) and p.key not in swept:
                    self.param.addItem(p.label, p.key)
            self.param.setCurrentIndex(max(0, self.param.findData(previous)))
        self.setVisible(self.param.count() > 0)
        self._load()

    def _load(self) -> None:
        key = self.param.currentData()
        if self.block and key:
            self.param.setToolTip(plain(self.param.currentText()))
            self.value.setText(str(self.block.p(key)))
            self.unit.setText(spec(self.block.type, key).unit)
            mm = float(self.block.p(key)) if key == "length_mm" else 0.0
            self.length.setVisible(key == "length_mm" and 0 < mm <= 1e6)
            if 0 < mm <= 1e6:
                with QSignalBlocker(self.length):
                    self.length.setRange(1, max(300, math.ceil(mm / 100) * 100))
                    self.length.setValue(round(mm))

    def _slide(self, value: int) -> None:
        if self.block and self.param.currentData() == "length_mm":
            self.edited.emit(self.block.id, "length_mm", float(value))

    def _submit(self) -> None:
        key = self.param.currentData()
        if not self.block or not key:
            return
        try:
            value = coerce(spec(self.block.type, key), self.value.text())
        except ValueError as exc:
            self.invalid.emit(str(exc))
            return
        self.value.setModified(False)
        if value != self.block.p(key):
            self.edited.emit(self.block.id, key, value)


class WorkspaceBar(QWidget):
    mode_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for title, tip in (
            ("Draft", "Draw on the full canvas. Live results stay in the background."),
            ("Probe", "Select a wire or block to inspect its waveforms."),
            ("Compare", "Pin the current run as A and compare subsequent results as B."),
        ):
            button = QPushButton(title)
            button.setObjectName("mode")
            button.setToolTip(plain(tip))
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, name=title: self.mode_requested.emit(name))
            self.group.addButton(button)
            self.buttons[title] = button
            row.addWidget(button)
        self.edit = QuickEdit()
        row.addSpacing(8)
        row.addWidget(self.edit)
        row.addStretch()
        self.case = QComboBox()
        self.case.setAccessibleName("Run for receiver margins and highlighted waveforms")
        self.case.setMaximumWidth(240)
        self.case.setMinimumWidth(100)
        self.case.hide()
        row.addWidget(self.case)
        self.blocks = QPushButton("Blocks")
        self.inspector = QPushButton("Inspector")
        self.fit = QPushButton("Fit")
        self.fit.setToolTip("Fit schematic (Home)")
        for btn in (self.blocks, self.inspector, self.fit):
            btn.setCheckable(btn is not self.fit)
            row.addWidget(btn)
        themed_style(self, lambda t: (
            f"QPushButton {{ border: 1px solid {t['gridline']}; border-radius: 4px;"
            f"padding: 5px 11px; color: {t['fg_muted']}; background: {t['bg']}; }}"
            f"QPushButton:hover {{ background: {t['bg_hover']}; color: {t['fg_strong']}; }}"
            f"QPushButton:checked {{ background: {t['bg_selection']}; color: {t['fg_strong']}; }}"
            f"QPushButton#mode {{ font-weight: 600; padding: 5px 15px; }}"
            f"QPushButton#mode:checked {{ border-color: {t['accent']}; }}"
            f"QPushButton:disabled {{ color: {t['fg_dim']}; }}"
        ))


_METRICS = [
    ("Low margin", "low_margin_v", 1e3, "mV"),
    ("High margin", "high_margin_v", 1e3, "mV"),
    ("Flight time", "flight_s", 1e12, "ps"),
    ("Eye height", "eye_height_v", 1e3, "mV"),
]


class ReceiverPanel(QScrollArea):
    """Overview for one case. Clicking a row selects the corresponding symbol."""
    picked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setMinimumWidth(290)
        host = QWidget()
        self.setWidget(host)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(7)
        self.pin_row = QWidget()
        row = QHBoxLayout(self.pin_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("<b>A / B</b>"))
        row.addStretch()
        self.pin = QPushButton("Replace A")
        self.pin.setToolTip("Use the current simulation as the new reference")
        self.clear = QPushButton("Clear A")
        row.addWidget(self.pin)
        row.addWidget(self.clear)
        lay.addWidget(self.pin_row)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        themed_style(self.note, lambda t: f"color: {t['accent']};")
        lay.addWidget(self.note)
        self.title = QLabel()
        lay.addWidget(self.title)
        self.rows = QTreeWidget()
        self.rows.setRootIsDecorated(False)
        self.rows.setUniformRowHeights(True)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.setHeaderLabels(["Receiver", "Status", "Min mV", "Δ mV"])
        self.rows.header().setStretchLastSection(False)
        self.rows.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setToolTip("The smaller of the high and low margins. Select a receiver to probe it.")
        self.rows.itemClicked.connect(lambda item, _: self.picked.emit(item.text(0)))
        self.rows.itemActivated.connect(lambda item, _: self.picked.emit(item.text(0)))
        themed_style(self.rows, lambda t: (
            f"QTreeWidget {{ border: 1px solid {t['gridline']}; border-radius: 4px; }}"
            "QTreeWidget::item { padding: 4px 2px; }"
            f"QTreeWidget::item:selected {{ background: {t['bg_selection']}; }}"
        ))
        lay.addWidget(self.rows)
        self.detail = QWidget()
        grid = QGridLayout(self.detail)
        grid.setContentsMargins(0, 5, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        self.cells = {}
        for r in range(len(_METRICS) + 1):
            for c in range(4):
                cell = QLabel()
                if c:
                    cell.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                grid.addWidget(cell, r, c)
                self.cells[r, c] = cell
        grid.setColumnStretch(0, 1)
        lay.addWidget(self.detail)
        lay.addStretch()
        self.active = ""

    def display(self, case: CaseResult | None, reference: CaseResult | None,
                *, comparing: bool, note: str) -> None:
        self.pin_row.setVisible(comparing)
        self.note.setText(plain(note))
        self.note.setVisible(bool(note))
        self.latest = measurements(case)
        self.original = measurements(reference)
        self.comparing = comparing
        self.rows.clear()
        self.rows.setColumnHidden(3, not comparing)
        t = _T()
        for bid, m in self.latest.items():
            old = self.original.get(bid)
            delta = (m.worst_margin_v - old.worst_margin_v if old and m.probe == old.probe
                     and m.diff == old.diff else math.nan)
            item = QTreeWidgetItem(self.rows, [
                bid, {True: "Pass", False: "FAIL", None: "—"}[m.passed],
                _number(1e3 * m.worst_margin_v, sign=True), _number(1e3 * delta, sign=True),
            ])
            if m.passed is not None:
                item.setForeground(1, QColor(t["ok" if m.passed else "err"]))
            for c in range(4):
                item.setToolTip(c, plain(f"{bid}  {badge(m)[0]}"))
                if c > 1:
                    item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        n = len(self.latest)
        self.title.setText("<b>Receiver margins</b>" if n else "No receiver results for this run")
        self.rows.setVisible(bool(n))
        self.rows.setFixedHeight(self.rows.header().sizeHint().height() + 6 +
                                 min(5, n) * max(24, self.rows.sizeHintForRow(0)))
        self.detail.setVisible(bool(n))
        if self.active not in self.latest:
            self.active = min(self.latest, default="", key=lambda bid: (
                self.latest[bid].worst_margin_v if self.latest[bid].passed is not None else math.inf))
        self.focus_receiver(self.active)

    def focus_receiver(self, bid: str) -> None:
        if bid not in self.latest:
            return
        self.active = bid
        for i in range(self.rows.topLevelItemCount()):
            item = self.rows.topLevelItem(i)
            if item is not None and item.text(0) == bid:
                self.rows.setCurrentItem(item)
                break
        m, old = self.latest[bid], self.original.get(bid)
        if old and (m.diff != old.diff or m.probe != old.probe):
            old = None
        for c, label in enumerate((m.probe or bid, "A", "B" if self.comparing else "Value", "B − A")):
            self.cells[0, c].setText(plain(label))
            self.cells[0, c].setStyleSheet(f"color: {_T()['accent']}; font-weight: 600;")
        for r, (name, field, scale, unit) in enumerate(_METRICS, 1):
            a = getattr(old, field) * scale if old else math.nan
            b = getattr(m, field) * scale
            self.cells[r, 0].setText(f"{name} ({unit})")
            for c, v in enumerate((a, b, b - a), 1):
                cell = self.cells[r, c]
                cell.setText(_number(v, sign=c == 3))
                cell.setStyleSheet(f"color: {_T()['err']};" if c == 2 and r <= 2 and v < 0 else "")
        for r in range(len(_METRICS) + 1):
            for c in (1, 3):
                self.cells[r, c].setVisible(self.comparing)
