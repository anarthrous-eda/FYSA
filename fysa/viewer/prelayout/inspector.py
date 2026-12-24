"""The inspector: the selected block's name and parameters.

The form is built from the block type's parameter specifications
(:func:`fysa.prelayout.topology.param_specs`), showing only those that apply
to the current choices (a differential driver shows its swing and common
mode, an IBIS one its file and model). A number may be typed with a unit
(``2.5 in``, ``1.2 ns``); a bad value is outlined and not applied. Each
numeric parameter has a sweep button (filled when it is swept).

Edits go to the window as ``(block id, key, value)``; the window applies
them through its undo stack and refreshes this form.
"""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fysa.prelayout.topology import (
    BLOCK_LABELS,
    Block,
    Param,
    Topology,
    coerce,
    default_params,
    param_specs,
)
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain

_FILE_FILTERS = {
    "ibis_file": "IBIS models (*.ibs *.IBS);;All files (*)",
    "sparam_file": "Touchstone (*.s*p *.S*P *.ts);;All files (*)",
    "pkg_file": "Touchstone (*.s*p *.S*P);;All files (*)",
    "pkg_file_min": "Touchstone (*.s*p *.S*P);;All files (*)",
    "pkg_file_max": "Touchstone (*.s*p *.S*P);;All files (*)",
}

#: Parameters whose change shows or hides others: rebuild the form.
_STRUCTURAL = {"diff", "source", "definition", "mode", "structure", "package", "odt"}


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


class Inspector(QWidget):
    param_changed = Signal(str, str, object)       # block id, key, value
    rename_requested = Signal(str, str)            # old, new
    sweep_requested = Signal(str)                  # "BLOCK.key"
    choose_ibis = Signal(str)                      # block id

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.topo: Topology | None = None
        self.block_id: str | None = None
        self._edits: dict[str, QWidget] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(self._scroll)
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

    def show_block(self, topo: Topology | None, block_id: str | None,
                   summary: str = "") -> None:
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
        form.addRow("Name", name)
        self._edits = {"__name__": name}
        params = {**default_params(b.type), **b.params}
        swept = {s.key for s in topo.sweeps if s.block == b.id}
        for p in param_specs(b.type):
            if not p.applies(params):
                continue
            row = self._row(b, p, p.key in swept)
            label = p.label + (f" ({p.unit})" if p.unit and p.kind in ("float", "int") else "")
            form.addRow(label, row)
        if b.type in ("driver", "receiver") and b.p("source") == "ibis":
            btn = QPushButton("Choose IBIS Model…")
            btn.setToolTip("Pick a file and search its models (large files are indexed once)")
            btn.clicked.connect(lambda _c=False, bid=b.id: self.choose_ibis.emit(bid))
            form.addRow("", btn)
        if summary:
            info = QLabel(plain(summary))
            info.setWordWrap(True)
            themed_style(info, lambda t: f"color: {t['fg_dim']};")
            form.addRow(info)
        self._scroll.setWidget(host)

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
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        e = QLineEdit(_fmt(value))
        e.setToolTip(plain(tip + ("\n\nA unit may be typed: 2.5 in, 1.2 ns, 100 nF"
                            if p.kind in ("float", "int") else "")))
        if p.kind == "text" and p.key == "ibis_model":
            e.setReadOnly(True)
            e.setPlaceholderText("(Choose IBIS Model…)")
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
        return holder

    # --- edits --------------------------------------------------------------------

    def _commit(self, block_id: str, p: Param, edit: QLineEdit) -> None:
        if self.topo is None or not self.topo.has_block(block_id):
            return
        text = edit.text().strip()
        try:
            value = coerce(p, text)
        except ValueError as e:
            edit.setStyleSheet(f"QLineEdit {{ border: 1px solid {_T()['err']}; }}")
            edit.setToolTip(plain(str(e)))
            return
        edit.setStyleSheet("")
        if value != self.topo.block(block_id).p(p.key):
            self.param_changed.emit(block_id, p.key, value)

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
