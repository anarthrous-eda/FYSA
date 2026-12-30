"""The Interfaces tab's All pairs page: every differential pair of the design by
itself, and single-ended nets typed in (:mod:`fysa.sim.channel`).

Each is run through its channel, with its eye and S-parameters, and judged
against its net class's interface profile. A pair that an interface's own page
checks (:meth:`AllPairsTab.set_own`) shows that page's verdict.
"""
from __future__ import annotations

import html
from collections.abc import Mapping

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from fysa.sim.fmt import eng
from fysa.sim.settings import SimSettings
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.item_colours import status_item
from fysa.viewer.kpi import bad_tone, good_tone
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_tabs import _draw_eye, _item, _mask_item, _Table


def _channel_job(*, board, project, settings, models, singles, progress):
    from fysa.sim.channel import run_channels
    return run_channels(board, project, singles=singles, settings=settings, models=models,
                        progress=progress)


CHANNEL_COLUMNS = ["Channel", "Verdict", "Kind", "Profile", "Zdiff (Ω)", "Length (mm)",
                   "Uncoupled (mm)", "Skew (ps)", "IL at Nyquist (dB)", "RL at Nyquist (dB)",
                   "Eye height (V)", "Eye width (UI)", "PDA height (V)", "Mode conv. (dB)",
                   "Eye mask margin (%)", "Why"]
CHANNEL_NUMERIC = (5, 6, 7, 8, 9, 10, 11, 12, 13, 14)


class AllPairsTab(InterfacePage):
    named = False
    uses_targets = True

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(window, notify, file_stem, start_dir, "Simulate channels", parent)
        #: Net -> verdict of the other pages' last runs, by page name.
        self._own: dict[str, dict[str, str]] = {}
        self.top.addWidget(QLabel("Also single-ended:"))
        self.singles = QLineEdit()
        self.singles.setPlaceholderText("net names, comma-separated")
        self.singles.setMinimumWidth(200)
        self.singles.editingFinished.connect(self.setupChanged)
        self.top.addWidget(self.singles)
        self.export_btn = QPushButton("Export S-parameters…")
        self.export_btn.setToolTip("Touchstone file of the selected channel's interconnect")
        self.export_btn.clicked.connect(self.export_sparams)
        self.top.addWidget(self.export_btn)
        split = QSplitter(Qt.Orientation.Vertical)
        self.chans = _Table(CHANNEL_COLUMNS, CHANNEL_NUMERIC, "Channels", self)
        w = QWidget()
        wl = QVBoxLayout(w)
        wl.addLayout(self.chans.bar("Differential pairs and channels, worst first"))
        wl.addWidget(self.chans.table)
        self.chans.table.itemSelectionChanged.connect(self._on_pick)
        split.addWidget(w)
        plots = QSplitter(Qt.Orientation.Horizontal)
        self.eye_plot = PlotCanvas()
        self.sp_plot = PlotCanvas()
        plots.addWidget(self._eye_pane(self.eye_plot))
        plots.addWidget(self.sp_plot)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(plots, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ll.addWidget(self.detail)
        split.addWidget(lower)
        split.setSizes([260, 420])
        self.body.addWidget(split)

    @staticmethod
    def count_on(board, project, xnets) -> int:
        from fysa.importers.netclasses import design_classes
        return sum(p.positive in board.nets and p.negative in board.nets
                   for p in design_classes(board).diff_pairs)

    def found(self) -> int:
        return super().found() + len(self._singles())

    def _singles(self) -> list[str]:
        return [s.strip() for s in self.singles.text().split(",") if s.strip()]

    def statuses(self) -> dict[str, str]:
        if self.result is None:
            return {}
        return {n: c.standing for c in self.result.channels for n in c.nets
                if c.standing != "UNCHECKED"}

    def set_own(self, pages: Mapping[str, Mapping[str, str]]) -> None:
        """The verdicts of the pages that check pairs of their own."""
        own = {k: dict(v) for k, v in pages.items() if v}
        if own == self._own:
            return
        self._own = own
        if self.result is not None:
            self._redo()

    def _redo(self) -> None:
        """Judge the result held again, keeping the picked row."""
        from fysa.sim.channel import defer, worst_first
        res = self.result
        if res is None:
            return
        defer(res.channels, self._own)
        res.channels = worst_first(res.channels)
        key = self.chans.selected_key()
        self._show_result()
        if key is not None:
            self.chans.select_keys([key])
        self.set_stale(self.stale)

    def run(self) -> None:
        w = self.main
        if not self.ready():
            return
        self._start(_channel_job, board=w.board, project=w.project, settings=self.settings(),
                    models=self.models(), singles=self._singles())

    def refresh_mask(self) -> None:
        res = self.result
        if res is None:
            return
        from fysa.sim.channel import judge_mask
        res.settings = self._with_mask(res.settings)
        for c in res.channels:
            judge_mask(c, res.settings)
        self._redo()

    def _on_done(self, res) -> None:
        self.result = res
        if res.settings != self._with_mask(res.settings):       # changed while it ran
            self.refresh_mask()
        else:
            self._redo()
        if self.chans.table.rowCount():
            self.chans.table.selectRow(0)
        self.computed.emit()

    def _show_result(self) -> None:
        """The table, status line and tiles of the result held."""
        res = self.result
        if res is None:
            return
        rows, keys = [], []
        if not res.channels:
            self.sp_plot.clear("No channels in this run.")
            self.eye_plot.clear("No channels in this run.")
        for c in res.channels:
            zr = c.zdiff_range
            rows.append([
                _item(c.name), status_item(c.standing), _item(c.kind),
                _item(c.profile_label or "-"),
                _item("-" if zr is None else f"{zr[0]:.0f}-{zr[1]:.0f}"),
                _item(f"{c.length_mm:.1f}", c.length_mm),
                _item(f"{c.uncoupled_mm:.1f}", c.uncoupled_mm),
                _item(f"{c.skew_s * 1e12:.1f}", c.skew_s * 1e12),
                _item(f"{c.il_db_nyquist:.2f}", c.il_db_nyquist),
                _item(f"{c.rl_db_nyquist:.1f}", c.rl_db_nyquist),
                _item("-" if c.eye is None else f"{c.eye.height_v:.3g}",
                      c.eye.height_v if c.eye else 0.0),
                _item("-" if c.eye is None else f"{c.eye.width_ui:.2f}",
                      c.eye.width_ui if c.eye else 0.0),
                _item("-" if c.pda is None else f"{c.pda.height_v:.3g}",
                      c.pda.height_v if c.pda else 0.0),
                _item("-" if c.mode_conv_db_nyquist is None
                      else f"{c.mode_conv_db_nyquist:.0f}",
                      -200.0 if c.mode_conv_db_nyquist is None else c.mode_conv_db_nyquist),
                _mask_item(c.mask), _item(c.reasons)])
            keys.append(c.name)
        self.chans.fill(rows, keys)
        s = res.settings
        n_pass = sum(c.standing == "PASS" for c in res.channels)
        n_warn = sum(c.standing == "WARN" for c in res.channels)
        n_fail = sum(c.standing == "FAIL" for c in res.channels)
        self.kpi.set_tiles([
            (str(len(res.channels)), "channels", ""),
            (str(n_pass), "pass", good_tone(n_pass)),
            (str(n_warn), "warning", bad_tone(n_warn, len(res.channels))),
            (str(n_fail), "fail", bad_tone(n_fail, len(res.channels), "fail")),
            (str(sum(1 for c in res.channels if c.profile)), "judged against a profile", "")])
        self.status.setText(
            plain(f"{len(res.channels)} channels at {eng(s.data_rate_bps, 'b/s')} (a profile or a driver "
            f"with a data rate sets its own), PRBS"
            f"{s.prbs_order}." + (f" {len(res.skipped)} skipped: "
                                  + "; ".join(res.skipped[:3]) if res.skipped else "")
            + ("" if res.channels else " The design declares no differential pairs and none "
               "are named _P/_N or +/-; add single-ended nets above.")))

    def _selected(self):
        key = self.chans.selected_key()
        if key is None or self.result is None:
            return None
        return next((c for c in self.result.channels if c.name == key), None)

    def _on_pick(self) -> None:
        c = self._selected()
        if c is None:
            return
        self.netPicked.emit(c.nets[0])
        self._describe(c)
        pair = c.kind == "pair"
        if c.eye_wave.size:
            _draw_eye(self.eye_plot, self.mask_bar, c.eye_wave, c.eye_spu,
                      f"{c.name} at {eng(c.data_rate, 'b/s')}", c.eye, c.mask, pair)
        else:
            self.mask_bar.show_result(None)
            self.eye_plot.clear("No eye waveform for this channel.")
        traces = []
        if c.freqs.size:
            ghz = c.freqs / 1e9
            for label, values, colour, style in [
                ("Sdd21 · Insertion" if pair else "S21", c.sdd21, 0, "-"),
                ("Sdd11 · Return" if pair else "S11", c.sdd11, 1, "-"),
                ("Scd21 · Conversion", c.scd21, 2, "--"),
            ]:
                if values.size:
                    db = 20 * np.log10(np.maximum(np.abs(values), 1e-12))
                    traces.append(Trace(label, ghz, db, colour, style))
        nyquist = c.data_rate / 2e9
        ref = f"Nyquist {nyquist:g} GHz"
        self.sp_plot.set_traces(
            f"{c.name} · Bare interconnect", traces, x_label="Frequency", x_unit="GHz",
            y_label="Magnitude", unit="dB", separate_scales=True,
            landmarks=[(ref, nyquist)], vertical=[(nyquist, ref)],
            metrics=[ref, f"Insertion loss {c.il_db_nyquist:.3g} dB at Nyquist"])

    def _describe(self, c) -> None:
        """What the channel was run with and each check behind its verdict."""
        from fysa.viewer.kpi import STATUS_GLYPH, status_colour
        col = status_colour(c.verdict)
        head = (f"<b style='color:{col}'>{STATUS_GLYPH.get(c.verdict, '')} {c.verdict}</b> "
                f"{html.escape(f'{c.name}: {c.tx} to {c.rx}')} at {eng(c.data_rate, 'b/s')}, "
                + (f"±{eng(c.swing_v, 'V')} differential" if c.kind == "pair"
                   else f"{eng(c.swing_v, 'V')} swing")
                + (f", judged as {html.escape(c.profile_label)}" if c.profile_label
                   else ", no interface profile (simulation settings)")
                + (f". Driver setup: {html.escape(c.driver_setup)}" if c.driver_setup else "")
                + ".")
        if c.own is not None:
            page, v = c.own
            own = (f"<b style='color:{status_colour(v)}'>{STATUS_GLYPH.get(v, '')} "
                   f"{html.escape(v)}</b> from the {html.escape(page)} page, which checks this "
                   "pair against its own interface's limits. By itself, against the guide: ")
            head = own + head
        checks = " &nbsp;·&nbsp; ".join(
            f"<span style='color:{status_colour(k.status)}'>"
            f"{STATUS_GLYPH.get(k.status, '')} {html.escape(f'{k.name} {k.value}')}</span> ({html.escape(str(k.limit))})"
            for k in c.checks)
        extra = []
        if c.mode_conv_db_nyquist is not None:
            extra.append(f"Mode conversion {c.mode_conv_db_nyquist:.0f} dB at Nyquist "
                         "(information: skew and asymmetry turn the signal into common "
                         "mode).")
        if getattr(c, "stat_eye", None) is not None:
            se, j = c.stat_eye, c.jitter
            extra.append(html.escape(
                f"Eye for random data at BER {se.target_ber:g}: {eng(se.height_v, 'V')} high, "
                f"{se.width_ui:.2f} UI wide"
                + (f" (total jitter {j.tj_ui:.2f} UI)" if j is not None else "")
                + (f", after {c.equaliser}" if c.equaliser else "") + "."))
        extra += [html.escape(n) for n in c.verdict_notes + c.notes[:3]]
        self.detail.setText(head + "<br>" + checks + "<br>" + " ".join(extra))

    def _restyle_detail(self) -> None:
        c = self._selected()
        if c is not None:
            self._describe(c)

    def clear(self) -> None:
        super().clear()
        self.detail.setText("")

    def export_sparams(self) -> None:
        c = self._selected()
        w = self.main
        if c is None or w.board is None:
            self.notify("Run the channels and pick one first.")
            return
        n = 4 if c.kind == "pair" else 2
        start = str(w.design.parent / f"{c.name}.s{n}p") if w.design else f"{c.name}.s{n}p"
        path, _ = QFileDialog.getSaveFileName(self, "Export S-parameters", start,
                                              f"Touchstone (*.s{n}p)")
        if not path:
            return
        from fysa.sim.channel import export_sparams, pair_stretches
        ports = []
        for side in (c.tx, c.rx):
            for pin in side.split(", "):
                d, _, p = pin.rpartition(".")
                ports.append((d, p))
        stretches = pair_stretches(w.board, c.nets[0], c.nets[1]) if c.kind == "pair" else []
        f = np.linspace(10e6, max(4 * c.data_rate, 10e9), 1000)
        try:
            export_sparams(w.board, c.nets, ports, path, freqs=f, stretches=stretches,
                           settings=SimSettings.from_dict(
                               w.project.sim_settings if w.project else None))
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.notify(f"Export failed: {e}")
            return
        self.notify(f"Wrote {path}")
