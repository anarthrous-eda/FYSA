"""The eye mask controls beside every eye: which mask, a dialog for its
values, and the result in words.

One :class:`MaskBar` serves What-if's Eye tab and the board's Reflections and
Interfaces tabs. It holds a :class:`fysa.sim.eye_mask.MaskChoice` and emits it
when the user changes something; its owner saves it with the project and
judges the eyes already simulated again.
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fysa.sim.eye_mask import (
    AUTO,
    CUSTOM,
    OFF,
    POINTS,
    MaskChoice,
    MaskResult,
    builtin_masks,
    mask_names,
)
from fysa.viewer.kpi import status_colour
from fysa.viewer.plain_text import plain


def _mask_combo(auto: bool) -> QComboBox:
    combo = QComboBox()
    for key, name in mask_names(auto=auto).items():
        combo.addItem(name, key)
        m = builtin_masks().get(key)
        if m is not None:
            combo.setItemData(combo.count() - 1, plain(m.source()), Qt.ItemDataRole.ToolTipRole)
    return combo


class MaskDialog(QDialog):
    """Every value of a :class:`MaskChoice`."""

    def __init__(self, choice: MaskChoice, *, auto: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Eye mask")
        self._auto = auto
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.mask_combo = _mask_combo(auto)
        form.addRow("Mask", self.mask_combo)
        self.source = QLabel()
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setWordWrap(True)
        self.source.setMinimumWidth(430)
        form.addRow("Source", self.source)
        self.x1 = self._spin(0.0, 0.499, 3, " UI", "From the crossing to the mask's outer corner.")
        self.x2 = self._spin(0.0, 0.5, 3, " UI",
                             "From the crossing. The same as the start gives a rectangle, 0.5 a "
                             "diamond, anything between a hexagon.")
        self.inner = self._spin(0.1, 1e5, 1, " mV", "Plus and minus this about the mask's middle.")
        self.outer = self._spin(0.0, 1e5, 1, " mV", "Plus and minus this about the mask's middle "
                                "is the furthest the signal may go.")
        self.outer.setSpecialValueText("none")
        self.centre = QLineEdit()
        self.centre.setPlaceholderText("0 V on a pair, mid level on a single line")
        self.centre.setToolTip("The mask's middle voltage, in volts. Leave it blank for the default.")
        self.rows = []
        for label, w in (("Starts at", self.x1), ("Full height from", self.x2),
                         ("Inner voltage ±", self.inner), ("Outer voltage ±", self.outer),
                         ("Middle (V)", self.centre)):
            form.addRow(label, w)
            self.rows.append(w)
        self.point = QComboBox()
        for key, name in POINTS.items():
            self.point.addItem(name[0].upper() + name[1:], key)
        self.point.setToolTip("Where the simulated eye is on the link. A built-in mask is judged "
                              "only at the test point its document gives.")
        form.addRow("The eye is at", self.point)
        self.jitter = self._spin(0.0, 0.9, 3, " UI p-p",
                                 "The transmitter's total jitter, peak to peak. The mask is widened "
                                 "by half of it on each side, because the simulated eye has no "
                                 "random jitter.")
        form.addRow("Transmitter jitter", self.jitter)
        self.shift = QCheckBox("Move the mask to its best position in time")
        self.shift.setToolTip("Off: midway between the crossings. On can hide a timing error, so "
                              "the result says how far the mask moved.")
        form.addRow("", self.shift)
        lay.addLayout(form)
        self.problem = QLabel()
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._typed = replace(choice)
        i = self.mask_combo.findData(choice.eye_mask)
        self.mask_combo.setCurrentIndex(max(i, 0))
        self.point.setCurrentIndex(self.point.findData(choice.mask_point))
        self.jitter.setValue(choice.mask_jitter_ui)
        self.shift.setChecked(choice.mask_shift)
        self._show_mask()
        self.mask_combo.currentIndexChanged.connect(self._show_mask)
        for w in (self.x1, self.x2, self.inner, self.outer):
            w.valueChanged.connect(self._check)
        self.centre.textChanged.connect(self._check)

    @staticmethod
    def _spin(lo: float, hi: float, decimals: int, suffix: str, tip: str) -> QDoubleSpinBox:
        w = QDoubleSpinBox()
        w.setDecimals(decimals)
        w.setRange(lo, hi)
        w.setSingleStep(0.01 if decimals == 3 else 10.0)
        w.setSuffix(suffix)
        w.setToolTip(plain(tip))
        return w

    def _show_mask(self, _i: int = 0) -> None:
        """The chosen mask's own values, or the typed-in ones to edit."""
        key = self.mask_combo.currentData()
        custom = key == CUSTOM
        m = replace(self._typed, eye_mask=CUSTOM).mask() if custom else builtin_masks().get(key)
        for w in self.rows:
            w.setEnabled(custom)
        if m is not None:
            for w, v in ((self.x1, m.x1_ui), (self.x2, m.x2_ui), (self.inner, m.inner_v * 1e3),
                         (self.outer, (m.outer_v or 0.0) * 1e3)):
                with QSignalBlocker(w):
                    w.setValue(v)
            with QSignalBlocker(self.centre):
                self.centre.setText(self._typed.mask_centre_v if custom else "")
        self.source.setText(
            {OFF: "No mask is drawn.", CUSTOM: "Typed in below.",
             AUTO: "Each channel takes the mask of its interface profile, where there is one: "
                   "USB 2.0 receive and PCIe 1.x."}.get(key)
            or builtin_masks()[key].source())
        self._check()

    def value(self) -> MaskChoice:
        key = self.mask_combo.currentData()
        out = replace(self._typed, eye_mask=key, mask_point=self.point.currentData(),
                      mask_jitter_ui=round(self.jitter.value(), 6),
                      mask_shift=self.shift.isChecked())
        if key == CUSTOM:
            out = replace(out, mask_x1_ui=round(self.x1.value(), 6),
                          mask_x2_ui=round(self.x2.value(), 6),
                          mask_inner_v=round(self.inner.value() / 1e3, 9),
                          mask_outer_v=round(self.outer.value() / 1e3, 9),
                          mask_centre_v=self.centre.text().strip())
        return out

    def _check(self, *_a) -> None:
        v = self.value()
        m = v.mask()
        text = m.problem() if m is not None else ""
        if not text and v.eye_mask == CUSTOM and v.mask_centre_v:
            if MaskChoice.from_dict(v.to_dict()).mask_centre_v != v.mask_centre_v:
                text = "the mask's middle must be a voltage, or blank"
        self.problem.setText(text[:1].upper() + text[1:])
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not text)


class MaskBar(QWidget):
    """The mask of the eye below it, and how the eye did against it. *inline*:
    the owner places ``verdict`` itself, so the bar can share a row."""

    changed = Signal(object)

    def __init__(self, *, auto: bool = True, inline: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._auto = auto
        self._choice = MaskChoice()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        row = QHBoxLayout()
        row.addWidget(QLabel("Eye mask"))
        self.combo = _mask_combo(auto)
        self.combo.setAccessibleName("Eye mask")
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(18)
        self.combo.currentIndexChanged.connect(self._picked)
        row.addWidget(self.combo, 1)
        self.edit = QPushButton("Mask settings…")
        self.edit.setToolTip("Type in a mask, and set the test point and a jitter allowance")
        self.edit.clicked.connect(self._open)
        row.addWidget(self.edit)
        lay.addLayout(row)
        self.verdict = QLabel()
        self.verdict.setTextFormat(Qt.TextFormat.PlainText)
        self.verdict.setWordWrap(True)
        self.verdict.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.verdict.hide()
        if not inline:
            lay.addWidget(self.verdict)
        self._result: MaskResult | None = None

    def choice(self) -> MaskChoice:
        return self._choice

    def set_choice(self, choice: MaskChoice) -> None:
        self._choice = choice
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(max(self.combo.findData(choice.eye_mask), 0))

    def _picked(self, _i: int) -> None:
        self._set(replace(self._choice, eye_mask=self.combo.currentData()))

    def _open(self) -> None:
        dlg = MaskDialog(self._choice, auto=self._auto, parent=self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._set(dlg.value())
        finally:
            dlg.deleteLater()

    def _set(self, choice: MaskChoice) -> None:
        if choice != self._choice:
            self.set_choice(choice)
            self.changed.emit(choice)

    def show_result(self, result: MaskResult | None) -> None:
        """The verdict of the eye on show (``None``: hide it)."""
        self._result = result
        self.verdict.setVisible(result is not None)
        if result is None:
            self.verdict.setText("")
            return
        self.verdict.setText(f"{result.verdict()} {result.details()}".strip())
        self.verdict.setToolTip(plain(result.mask.source()))
        self.apply_theme()

    def apply_theme(self) -> None:
        r = self._result
        self.verdict.setStyleSheet(
            f"color: {status_colour(r.status)};" if r is not None and r.judged else "")
