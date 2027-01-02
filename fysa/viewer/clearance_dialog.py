"""What a wider clearance to the copper poured beside a trace would do to its
impedance: :func:`fysa.side_copper.clearance_curve`, solved when asked for."""
from __future__ import annotations

import html
import math

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
)

from fysa.side_copper import ClearanceCurve, clearance_curve
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_worker import BackgroundRun

#: The clearance first offered leaves no more than this of the effect (%).
SMALL_PCT = 1.0


def effect_text(z0: float, alone: float) -> str:
    """What same-layer copper does to an impedance: "-3.0 Ω (-7.3 %)"."""
    return f"{z0 - alone:+.1f} Ω  ({100 * (z0 / alone - 1):+.1f} %)".replace("-", "−")


def _job(*, progress, **kwargs) -> ClearanceCurve | None:
    return clearance_curve(count=lambda done, total: progress((done, total)), **kwargs)


class ClearanceDialog(QDialog):
    """*segments* as for :func:`clearance_curve`; *band* is the target's lowest
    and highest impedance and its name."""

    def __init__(self, board, net: str, layer_id: int, width_mm: float, segments=None,
                 band: tuple[float, float, str] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.curve: ClearanceCurve | None = None
        self.band = band
        self._stop = False
        self.layer = board.stackup.layer(layer_id).name
        self.setWindowTitle("Impedance against copper clearance")
        self.resize(660, 620)
        lay = QVBoxLayout(self)
        self.head = QLabel(f"<b>{html.escape(net)}</b>, {width_mm:.3g} mm wide on "
                           f"{html.escape(self.layer)}")
        self.plot = PlotCanvas()
        self.bar = QProgressBar()
        self.bar.setFormat("Solving %v / %m")
        row = QHBoxLayout()
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(3)
        self.spin.setSingleStep(0.01)
        self.spin.setSuffix(" mm")
        self.spin.setKeyboardTracking(False)
        self.spin.setEnabled(False)
        self.spin.valueChanged.connect(self._show)
        label = QLabel("Copper &clearance")
        label.setBuddy(self.spin)
        self.answer = QLabel()
        row.addWidget(label)
        row.addWidget(self.spin)
        row.addSpacing(8)
        row.addWidget(self.answer, 1)
        self.said, self.note = QLabel(), QLabel()
        for w in (self.said, self.note):
            w.setWordWrap(True)
            w.setTextFormat(Qt.TextFormat.RichText)
            w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        themed_style(self.note, lambda t: f"QLabel {{ color: {t['fg_dim']}; }}")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(self.head)
        lay.addWidget(self.plot, 1)
        lay.addWidget(self.bar)
        lay.addLayout(row)
        for w in (self.said, self.note, buttons):
            lay.addWidget(w)
        self.plot.clear("Solving the trace at several clearances…")
        self.runner = BackgroundRun(self)
        self.runner.start(_job, board=board, net=net, layer_id=layer_id, width_mm=width_mm,
                          segments=segments, stopped=lambda: self._stop)

    def done(self, result: int) -> None:
        self._stop = True
        self.runner.wait(30.0)
        super().done(result)

    # --- the background run

    def _on_progress(self, at: tuple[int, int]) -> None:
        self.bar.setMaximum(max(at[1], 1))
        self.bar.setValue(at[0])

    def _on_failed(self, msg: str) -> None:
        self.plot.clear("No results.")
        self.said.setText(html.escape(f"The impedance could not be worked out: {msg}"))

    def _on_finished(self) -> None:
        self.bar.hide()

    def _on_done(self, curve: ClearanceCurve | None) -> None:
        if self._stop:
            return
        self.curve = c = curve
        if c is None:
            self.plot.clear("No ground or supply copper close beside this trace on its own layer.")
            return
        enough = c.clearance_for(SMALL_PCT)
        now, drawn = c.clearance_mm[0], c.drawn.z0
        # Rounded up, so that what is offered does keep the effect under it.
        offered = math.ceil((enough or c.clearance_mm[-1]) * 100) / 100
        with QSignalBlocker(self.spin):
            self.spin.setRange(now, c.clearance_mm[-1])
            self.spin.setValue(offered)
        self.spin.setEnabled(True)
        esc_row = ("<tr><td style='padding-right:14px;'>{}</td><td style='padding-right:14px;'>"
                   "<b>{:.1f} Ω</b></td><td>{}</td></tr>")
        text = "<table>" + esc_row.format(
            f"As drawn, nearest about {now:.2g} mm", drawn, effect_text(drawn, c.alone.z0)
        ) + esc_row.format("Without same-layer copper", c.alone.z0, "") + "</table>"
        if enough == now:
            text += f"<p>The copper as drawn already takes off less than {SMALL_PCT:g} %.</p>"
        elif enough is not None:
            text += (f"<p>From about <b>{offered:.2f} mm</b> the copper takes off less than "
                     f"{SMALL_PCT:g} %.</p>")
        self.said.setText(text)
        self.note.setText(
            "The clearance is from the trace's edge to ground or supply copper on its own layer. "
            "Copper already further away stays where it is, and all of it is taken as tied to the "
            "planes by vias nearby. Change the rule in your PCB tool, pour the copper again and "
            "reload the board for the real result. Everywhere else, FYSA leaves out copper more "
            f"than {c.reach_mm:.2g} mm from this trace, so it then shows no effect at all.")
        self._show()

    def _show(self, *_a) -> None:
        c = self.curve
        if c is None:
            return
        at = min(max(self.spin.value(), c.clearance_mm[0]), c.clearance_mm[-1])
        z = c.z0_at(at)
        self.answer.setText(f"<b>{z:.1f} Ω</b>, same-layer effect {effect_text(z, c.alone.z0)}")
        x = np.geomspace(c.clearance_mm[0], c.clearance_mm[-1], 60)
        ends = np.array([x[0], x[-1]])
        self.plot.set_traces(
            "Z₀ against copper clearance",
            [Trace("Mean Z₀", x, np.array([c.z0_at(v) for v in x])),
             Trace("Without same-layer copper", ends, np.full(2, c.alone.z0), colour=1, style="--")],
            y_label="Z₀", unit="Ω", x_label="Clearance", x_unit="mm", band=self.band,
            vertical=[(at, "Clearance")])


__all__ = ["ClearanceDialog", "effect_text"]
