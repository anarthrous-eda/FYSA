"""The What-if workspace strip, inline parameter editor and receiver readout."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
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
from fysa.prelayout.topology import (
    BLOCK_LABELS, Block, Param, Topology, coerce, default_params, param_specs, spec,
)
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


class _Value(QLineEdit):
    """Edit precisely with the keyboard, or adjust in steps by wheel or drag."""
    commit = Signal(str, object)
    invalid = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(68)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setToolTip("Enter a value with units. Drag left or right, or scroll while focused. "
                        "Hold Shift for fine adjustment. Escape cancels.")
        self.param: Param | None = None
        self.number = 0.0
        self._origin: int | None = None
        self._dragging = False
        self._wheel = 0
        self.returnPressed.connect(self._submit)
        self.editingFinished.connect(self.reset_text)

    def load(self, p: Param, block: Block) -> None:
        self.param = p
        self.number = block.p(p.key)
        self.setAccessibleName(f"{block.id} {p.label} {p.unit}".strip())
        self.reset_text()

    def reset_text(self) -> None:
        self.setText(f"{self.number:.9g}")

    def busy(self) -> bool:
        return self._origin is not None or (self.hasFocus() and self.isModified())

    def _submit(self) -> None:
        if not self.param:
            return
        try:
            value = coerce(self.param, self.text())
        except ValueError as exc:
            self.invalid.emit(str(exc))
            self.reset_text()
            return
        self.setModified(False)
        if value != self.number:
            self.commit.emit(self.param.key, value)

    def _step(self, steps: int, fine: bool) -> None:
        p = self.param
        if p is None:
            return
        # One step adjusts the second significant digit. Shift adds precision.
        magnitude = abs(self.number) or abs(float(p.default)) or 1.0
        increment = 10.0 ** (math.floor(math.log10(magnitude)) - (2 if fine else 1))
        if p.kind == "int":
            increment = max(increment, 1)
        value = self.number + steps * increment
        if p.minimum is not None:
            value = max(p.minimum, value)
        self.setText(f"{value:.10g}")

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.hasFocus() or self.busy():
            event.ignore()
            return
        self._wheel += event.angleDelta().y()
        steps = int(self._wheel / 120)
        self._wheel -= steps * 120
        if steps:
            self._step(steps, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            self._submit()
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self.isModified():
            self._origin = event.globalPosition().toPoint().x()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            dx = event.globalPosition().toPoint().x() - self._origin
            if self._dragging or abs(dx) >= 6:
                self._dragging = True
                self.setCursor(Qt.CursorShape.SizeHorCursor)
                self._step(int(dx / 6), bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        self._origin = None
        if self._dragging:
            self._dragging = False
            self.unsetCursor()
            self._submit()

    def event(self, event) -> bool:
        # The window also binds Escape to Stop. A pending edit takes priority.
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape
                and (self.isModified() or self._origin is not None)):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._origin = None
            self._dragging = False
            self.unsetCursor()
            self.reset_text()
            event.accept()
            return
        super().keyPressEvent(event)


# The first applicable entries appear side by side. Everything else stays
# accessible through the first field's menu and the Properties tab.
_PRIMARY = {
    "tline": ("length_mm", "z0_ohm", "zdiff_ohm", "eps_eff", "width_mm", "er"),
    "coupled": ("length_mm", "z0_ohm", "eps_eff", "width_mm", "er"),
    "driver": ("v_high_v", "vod_v", "r_out_ohm", "rise_ps", "fall_ps"),
    "receiver": ("c_in_pf", "vinh_v", "vinl_v", "vth_diff_v", "r_diff_ohm"),
}
_SHORT = {
    "z0_ohm": "Z0", "zdiff_ohm": "Zdiff", "eps_eff": "Eff. Dk", "v_high_v": "High",
    "r_out_ohm": "Rout", "rise_ps": "Rise", "fall_ps": "Fall",
    "vinh_v": "Vinh", "vinl_v": "Vinl", "c_in_pf": "Cin", "vod_v": "Swing",
    "length_mm": "Length", "vth_diff_v": "Vth", "r_diff_ohm": "Rdiff",
}


def _unit(p: Param) -> str:
    return p.unit.replace("ohm", "Ω")


class QuickEdit(QWidget):
    edited = Signal(str, str, object)
    invalid = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.block: Block | None = None
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        # Leave a stable gap so Inspector stays at the right edge on deselection.
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(275)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(5)
        self.name = QLabel()
        self.name.setMaximumWidth(82)
        themed_style(self.name, lambda t: f"color: {t['accent']}; font-weight: 600;")
        self.kind = QLabel()
        self.param = QComboBox()
        self.param.setAccessibleName("Parameter")
        self.param.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.param.setMinimumWidth(89)
        self.param.setMaximumWidth(128)
        self.value = _Value()
        self.unit = QLabel()
        self.length = QSlider(Qt.Orientation.Horizontal)
        self.length.setAccessibleName("Line length in millimetres")
        self.length.setToolTip("Drag to preview line length in mm. Release to apply one edit.")
        self.length.setFixedWidth(88)
        self.length.setTracking(False)
        self.length.sliderMoved.connect(lambda v: self.value.setText(str(v)))
        self.length.valueChanged.connect(self._slide)
        for w in (self.name, self.kind, self.param, self.value, self.unit, self.length):
            row.addWidget(w)
        self.extras = []
        self.fields = [self.value]
        for _ in range(3):
            box = QWidget()
            group = QHBoxLayout(box)
            group.setContentsMargins(6, 0, 0, 0)
            group.setSpacing(4)
            label, field, unit = QLabel(), _Value(), QLabel()
            for w in (label, field, unit):
                group.addWidget(w)
            self.extras.append((box, label, field, unit))
            self.fields.append(field)
            row.addWidget(box)
        self.delay = QLabel()
        self.delay.setToolTip("One-way propagation delay of the selected line model")
        themed_style(self.delay, lambda t: f"color: {t['accent']}; padding-left: 6px;")
        row.addWidget(self.delay)
        row.addStretch()
        for field in self.fields:
            field.commit.connect(self._commit)
            field.invalid.connect(self.invalid.emit)
        self.param.currentIndexChanged.connect(self._load)
        self._preferred: list[str] = []
        self.hide()

    def show_block(self, topo: Topology, block: Block | None, delay: float | None = None) -> None:
        self.delay.setText(f"Delay  {delay * 1e12:.4g} ps" if delay is not None else "")
        if block is self.block and (self.length.isSliderDown() or any(f.busy() for f in self.fields)):
            return
        previous = self.param.currentData() if self.block and block and (
            self.block.type == block.type) else None
        self.block = block
        if block is None:
            self.hide()
            return
        self.name.setText(plain(block.id))
        self.kind.setText(BLOCK_LABELS[block.type])
        self.name.setToolTip(plain(f"{block.id} · {BLOCK_LABELS[block.type]}"))
        params = {**default_params(block.type), **block.params}
        swept = {s.key for s in topo.sweeps if s.block == block.id and s.values}
        eligible = [p for p in param_specs(block.type) if p.sweepable
                    and p.applies(params) and p.key not in swept]
        keys = {p.key for p in eligible}
        self._preferred = [k for k in _PRIMARY.get(block.type, ()) if k in keys]
        with QSignalBlocker(self.param):
            self.param.clear()
            for p in eligible:
                self.param.addItem(_SHORT.get(p.key, p.label), p.key)
            index = self.param.findData(previous) if previous else -1
            if index < 0 and self._preferred:
                index = self.param.findData(self._preferred[0])
            self.param.setCurrentIndex(max(0, index))
        self.setVisible(bool(eligible))
        self._load()

    def _load(self) -> None:
        key = self.param.currentData()
        if self.block is None or not key:
            return
        p = spec(self.block.type, key)
        self.param.setToolTip(plain(p.label))
        self.value.load(p, self.block)
        self.unit.setText(_unit(p))
        if key == "length_mm" and 0 < self.value.number <= 1e6:
            with QSignalBlocker(self.length):
                self.length.setRange(1, max(300, math.ceil(self.value.number / 100) * 100))
                self.length.setValue(round(self.value.number))
        other = [k for k in self._preferred if k != key]
        for i, (_, label, field, unit) in enumerate(self.extras):
            if i >= len(other):
                field.param = None
                continue
            p = spec(self.block.type, other[i])
            label.setText(_SHORT.get(p.key, p.label))
            label.setToolTip(plain(p.label))
            field.load(p, self.block)
            unit.setText(_unit(p))
        self._fit()

    def _fit(self) -> None:
        free = self.width() - 24 - sum(w.sizeHint().width() if w in (self.name, self.unit)
                                       else w.width() for w in (self.name, self.param,
                                                               self.value, self.unit))

        def offer(w: QWidget, applicable: bool) -> None:
            nonlocal free
            width = w.sizeHint().width() + 8
            if w is self.length:
                width = self.length.width() + 8
            show = applicable and free >= width
            w.setVisible(show)
            if show:
                free -= width

        offer(self.delay, bool(self.delay.text()))
        for box, _, field, _ in self.extras:
            offer(box, field.param is not None)
        offer(self.length, self.param.currentData() == "length_mm" and 0 < self.value.number <= 1e6)
        offer(self.kind, bool(self.kind.text()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _slide(self, value: int) -> None:
        if self.param.currentData() == "length_mm":
            self._commit("length_mm", float(value))

    def _commit(self, key: str, value: object) -> None:
        if self.block and self.block.p(key) != value:
            self.edited.emit(self.block.id, key, value)


class WorkspaceBar(QWidget):
    """One navigation row shared by the schematic and the application pages."""
    mode_requested = Signal(str)
    page_requested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 5, 7, 5)
        row.setSpacing(3)
        self.blocks = QPushButton("Blocks")
        self.blocks.setCheckable(True)
        self.blocks.setToolTip("Show or hide the block palette")
        row.addWidget(self.blocks)
        row.addSpacing(7)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for title, tip in (
            ("Draft", "Draw on the full canvas. Live results stay in the background."),
            ("Probe", "Select a wire, pin or block to inspect waveforms."),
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
        row.addSpacing(7)
        self.context = QWidget()
        inline = QHBoxLayout(self.context)
        inline.setContentsMargins(0, 0, 0, 0)
        self.edit = QuickEdit()
        inline.addWidget(self.edit, 1)
        self.case = QComboBox()
        self.case.setAccessibleName("Run for receiver margins and highlighted waveforms")
        self.case.setMaximumWidth(208)
        self.case.setMinimumWidth(100)
        self.case.hide()
        inline.addWidget(self.case)
        self.inspector = QPushButton("Inspector")
        self.inspector.setCheckable(True)
        self.inspector.setToolTip("Show or hide properties, measurements and receivers")
        inline.addWidget(self.inspector)
        row.addWidget(self.context, 1)
        self.spacer = QWidget()
        row.addWidget(self.spacer, 1)
        row.addSpacing(8)
        self.pages = {}
        for i, text in enumerate(("Messages", "Settings", "Help"), 1):
            button = QPushButton(text)
            button.setObjectName("page")
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, index=i: self.page_requested.emit(index))
            self.pages[i] = button
            row.addWidget(button)
        themed_style(self, lambda t: (
            f"QPushButton {{ border: 1px solid {t['gridline']}; border-radius: 4px;"
            f"padding: 5px 10px; color: {t['fg_muted']}; background: {t['bg']}; }}"
            "QPushButton#page { border-color: transparent; padding: 5px 7px; }"
            f"QPushButton#mode {{ font-weight: 600; background: {t['bg_alt']}; }}"
            f"QPushButton:hover, QPushButton#mode:hover {{ background: {t['bg_hover']};"
            f"color: {t['fg_strong']}; }}"
            f"QPushButton:checked, QPushButton#page:checked {{ border-color: {t['border']};"
            f"color: {t['accent']}; background: {t['bg_alt']}; }}"
            f"QPushButton#mode:checked {{ background: {t['bg_selection']};"
            f"color: {t['fg_strong']}; border-color: {t['accent']}; }}"
            f"QPushButton:disabled {{ color: {t['fg_dim']}; }}"
        ))
        self.sync(0, "Draft")

    def sync(self, page: int, mode: str) -> None:
        self.context.setVisible(page == 0)
        self.spacer.setVisible(page != 0)
        self.blocks.setVisible(page == 0)
        self.group.setExclusive(False)
        for name, button in self.buttons.items():
            button.setChecked(page == 0 and name == mode)
        self.group.setExclusive(True)
        for index, button in self.pages.items():
            button.setChecked(index == page)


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
        self.reference = QWidget()
        banner = QVBoxLayout(self.reference)
        banner.setContentsMargins(10, 5, 10, 5)
        banner.setSpacing(4)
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
        banner.addWidget(self.pin_row)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        themed_style(self.note, lambda t: f"color: {t['accent']};")
        banner.addWidget(self.note)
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
        self.reference.setVisible(comparing or bool(note))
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
