"""The Board tab's right-hand panel: the properties of the trace clicked.

A click on a trace shows its net's figures; Shift+click picks single segments
of it and the figures become theirs. :mod:`fysa.trace_props` works them out,
off the GUI thread: the field solver takes up to a second for each new width.
A differential pair's coupled figures take longer and follow on their own.
Nothing is worked out while the panel is folded away or another tab shows.
"""
from __future__ import annotations

import html
import math

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fysa.board import NET_SIGNAL
from fysa.impedance import FAIL, PASS
from fysa.trace_props import REF_OK, SegRef, TraceProps, net_segments, trace_props
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.widgets import HelpBadge, _ClickAbsorbingPanel
from fysa.viewer.kpi import STATUS_GLYPH, WARN, status_colour
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_worker import BackgroundRun

HINT = ("Click a trace on the board to see its impedance, capacitance, inductance and "
        "delay.\n\nShift+click picks one segment of it.")
HELP = (
    "<b>Click</b> a trace for the whole net. <b>Shift+click</b> a segment for that segment "
    "alone; Shift+click more to add them or take them out. <b>Ctrl+Shift+click</b> adds "
    "every segment from the last one picked to this one."
    "<p>Impedance, capacitance and inductance come from the 2D field solver, for the trace on "
    "its own over <b>solid planes</b> on the neighbouring copper layers. <i>Reference copper</i> "
    "says how much of the trace really has a plane there. Copper beside the trace on its own "
    "layer and connected pins are not included. <b>Pads</b> are in the graph, and what they add "
    "is listed apart from the totals.</p>"
    "<p><b>Capacitance</b> is summed over all the net's trace. <b>Inductance, delay, resistance "
    "and loss</b> are summed from one end to the other, so branches off that path are left out. "
    "The inductance is that of the loop the trace makes with its planes.</p>"
    "<p><b>Loss</b> is for a matched line, with the losses and copper roughness set on the "
    "Simulation tab. <b>Vias</b> are a reduced model, good to about 25&nbsp;%, and are not in "
    "the totals.</p>")

Row = tuple[str, str, str]          # label, value, verdict ("" for none)


def num(v: float, digits: int = 4) -> str:
    """*v* to *digits* figures, never in powers of ten."""
    if v == 0 or not math.isfinite(v):
        return "0" if v == 0 else "–"
    places = max(0, digits - 1 - math.floor(math.log10(abs(v))))
    return f"{v:.{min(places, 6)}f}"


def _range(lo: float, hi: float) -> str:
    a, b = f"{lo:.1f}", f"{hi:.1f}"
    return a if a == b else f"{a} to {b}"


def property_groups(p: TraceProps) -> list[tuple[str, list[Row]]]:
    """The panel's figures as titled groups of rows, in plain text."""
    out: list[tuple[str, list[Row]]] = []
    one = p.sections[0].z if len(p.sections) == 1 else None

    rows: list[Row] = []
    acc = max(s.z.accuracy_pct for s in p.sections)
    rows.append(("Z₀", f"{_range(*p.z_range)} Ω  (± {acc:g} %)", ""))
    if p.pair is not None and p.pair.zdiff is not None:
        rows.append(("Zdiff, coupled", f"{_range(*p.pair.zdiff)} Ω", ""))
    if p.target is not None:
        rows.append(("Target", p.target.describe(), ""))
        if p.within is not None:
            rows.append(("On target", f"{p.within * 100:.0f} % of its length",
                         p.status if p.status in (PASS, FAIL) else ""))
        elif p.base.partner and p.pair is None:
            rows.append(("On target", "working out the pair…", ""))
    if not p.segments and p.largest_step is not None:
        a, b, r = p.largest_step
        rows.append(("Largest step", f"{a:.1f} to {b:.1f} Ω, reflects {r * 100:.1f} %", ""))
    pads = p.base.pads
    if pads is not None and pads.z is not None and not p.segments:
        rows.append(("In its pads", f"{_range(*pads.z)} Ω", ""))
    out.append(("Impedance", rows))

    if one is not None:
        out.append(("Per unit length", [
            ("Capacitance", f"{num(one.c_pf_per_mm)} pF/mm", ""),
            ("Inductance", f"{num(one.l_nh_per_mm)} nH/mm", ""),
            ("Delay", f"{num(one.delay_ps_per_mm)} ps/mm", ""),
            ("Effective Dk", f"{one.eps_eff:.2f}", ""),
            ("Speed", f"{100 / math.sqrt(one.eps_eff):.0f} % of light", "")]))

    rows = [("Length", f"{p.length_mm:.2f} mm", "")]
    if p.branched:
        rows.append(("End to end", f"{p.series_mm:.2f} mm", ""))
    rows += [("Capacitance", f"{num(p.c_pf)} pF", ""),
             ("Inductance", f"{num(p.l_nh)} nH", ""),
             ("Delay", f"{num(p.delay_ps)} ps", ""),
             ("DC resistance", f"{num(p.r_ohm * 1e3, 3)} mΩ at 20 °C", "")]
    rows += [(f"Loss at {f / 1e9:g} GHz", f"{num(db, 3)} dB", "") for f, db in p.loss_db.items()]
    out.append((f"Total of {len(p.segments)} segment{'s' * (len(p.segments) > 1)}"
                if p.segments else "Total of the trace", rows))

    v = p.base.vias
    if v is not None and not p.segments:
        rows = [("Number", str(v.count), ""), ("Capacitance", f"{num(v.c_pf, 2)} pF", "")]
        if v.height_mm > 0:
            rows += [("Inductance", f"{num(v.l_nh, 2)} nH", ""),
                     ("Delay", f"{num(v.delay_ps, 2)} ps", "")]
        out.append(("Vias, not in the totals", rows))

    if pads is not None and not p.segments:
        out.append(("Pads, not in the totals", [
            ("Number", str(pads.count), ""),
            ("Added capacitance", f"{num(pads.c_pf, 2)} pF", "")]))

    rows = []
    for r in p.refs:
        where = f"{r.layer} to {r.ref}" if len({x.layer for x in p.refs}) > 1 else r.ref
        if r.share is None:
            rows.append((where, "copper not known", ""))
        else:
            nets = ", ".join(r.nets[:2]) + (" …" if len(r.nets) > 2 else "")
            rows.append((where, f"{r.share * 100:.0f} %" + (f"  {nets}" if nets else ""),
                         "" if r.share >= REF_OK else WARN))
    if one is not None and one.height_mm > 0:
        rows.append(("Height over plane", f"{one.height_mm:.3f} mm", ""))
    if rows:
        out.append(("Reference copper along it", rows))

    if not p.segments and p.base.path is not None:
        edge = p.base.edge_s
        delay = p.base.path.delay_s
        long = p.is_long
        rows = [("Path", f"{p.base.path.tx} to {p.base.path.rx}", ""),
                ("Delay with vias", f"{num(delay * 1e12)} ps", ""),
                ("Against the edge", f"{delay / edge * 100:.0f} % of {num(edge * 1e9, 3)} ns", ""),
                ("Behaves as", "a transmission line" if long else "a short connection", "")]
        out.append(("Signal", rows))
    if p.pair is not None:
        q = p.pair
        rows = [("Partner", q.partner, ""), ("Coupled length", f"{q.coupled_mm:.2f} mm", "")]
        if q.length_diff_mm is not None and q.delay_diff_ps is not None:
            rows += [("Length difference", f"{q.length_diff_mm:+.3f} mm", ""),
                     ("Delay difference", f"{q.delay_diff_ps:+.2f} ps", "")]
        out.append((f"Differential pair {q.name}", rows))
    return out


def as_text(p: TraceProps) -> str:
    """Everything in the panel, tab separated, for the clipboard."""
    lines = [p.net + (f" ({len(p.segments)} segment{'s' * (len(p.segments) > 1)})" if p.segments else "")]
    if len(p.sections) > 1:
        lines += ["", "\t".join(("Layer", "Width mm", "Length mm", "Z0 ohm", "pF/mm", "nH/mm",
                                 "ps/mm"))]
        lines += ["\t".join((s.layer, f"{s.width_mm:g}", f"{s.length_mm:.3f}", f"{s.z.z0:.2f}",
                             num(s.z.c_pf_per_mm), num(s.z.l_nh_per_mm),
                             num(s.z.delay_ps_per_mm))) for s in p.sections]
    for title, rows in property_groups(p):
        lines += ["", title, *(f"{a}\t{b}" for a, b, _v in rows)]
    return "\n".join([*lines, *([""] + p.notes if p.notes else [])])


def _job(*, board, project, net, segs, base, pair, stopped, progress):
    progress(net)
    return trace_props(board, project, net, segs, base, pair=pair, stopped=stopped)


class TracePanel(_ClickAbsorbingPanel):
    """:meth:`show_net` and :meth:`toggle_segment` say what to show. The left
    edge is FYPA's resize grip, as on FYTA's right-hand panel."""

    #: The segments picked changed: a list of SegRef.
    picked = Signal(object)
    #: A point on the board under the profile's cursor (NaN: none).
    probe = Signal(float, float)
    #: Open this net on the Impedance tab.
    openImpedance = Signal(str)

    def __init__(self, notify=None, parent=None) -> None:
        super().__init__(parent, absorb_wheel=False)
        self.notify = notify or (lambda _m: None)
        self.board = None
        self.project = None
        self.net: str | None = None
        self.segments: list[SegRef] = []
        self.props: TraceProps | None = None
        self._note = ""
        self._base = None                    # what the net's last figures found
        self._wanted = False                 # figures are due for net and segments
        self._pair = False                   # the run due is the pair's
        self._ticket = 0                     # raised by every change of what is asked for
        self._running = -1
        self.runner = BackgroundRun(self)
        self._build()
        self._render()

    def _build(self) -> None:
        box = QVBoxLayout(self)
        box.setContentsMargins(self._GRIP_W + 2, 0, 0, 0)     # clear of the grip
        box.setSpacing(6)
        row = QHBoxLayout()
        self.title = QLabel()
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.title, 1)
        row.addWidget(HelpBadge(HELP), 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(row)
        self.net_box = QComboBox()
        self.net_box.setToolTip("The nets of this signal: a series part joins them")
        self.net_box.activated.connect(self._on_net_box)
        box.addWidget(self.net_box)
        self.sub = QLabel()
        self.sub.setWordWrap(True)
        themed_style(self.sub, lambda t: f"QLabel {{ color: {t['fg_dim']}; }}")
        box.addWidget(self.sub)
        self.whatif_btn = QPushButton("Create What-if Schematic…")
        self.whatif_btn.setToolTip(
            "Keep the whole signal with picked segments individually editable, "
            "or extract just a section (Ctrl+Shift+W)")
        box.addWidget(self.whatif_btn)
        row = QHBoxLayout()
        self.whole_btn = QPushButton("Whole Trace")
        self.whole_btn.setToolTip("Drop the segments picked and show the whole trace")
        self.whole_btn.clicked.connect(self.clear_segments)
        self.imp_btn = QPushButton("Impedance Tab")
        self.imp_btn.setToolTip("Open this net's path, with its TDR, on the Impedance tab")
        self.imp_btn.clicked.connect(self._on_open_impedance)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy these figures as text, to paste into a document or a "
                                 "spreadsheet")
        self.copy_btn.clicked.connect(self._on_copy)
        for b in (self.whole_btn, self.imp_btn, self.copy_btn):
            row.addWidget(b)
        row.addStretch(1)
        box.addLayout(row)

        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 6, 0)
        col.setSpacing(8)
        self.plot = PlotCanvas()
        self.plot.setFixedHeight(280)
        self.plot.probe.connect(self._on_probe)
        self.plot.probeLeft.connect(self._on_probe_left)
        col.addWidget(self.plot)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.body)
        col.addStretch(1)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(inner)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box.addWidget(self.scroll_area, 1)

    # --- its width ---------------------------------------------------------------------

    def set_panel_width(self, w: int, smallest: int) -> None:
        """Be *w* wide. Not a fixed width: that would keep the window from
        being made narrower than the panel and the rest of the page need."""
        self.setMinimumWidth(min(w, smallest))
        self.setMaximumWidth(w)
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(self.maximumWidth(), super().sizeHint().height())

    # --- what to show ------------------------------------------------------------------

    def set_board(self, board, project) -> None:
        self.board, self.project = board, project
        self.show_net(None)

    def show_net(self, net: str | None, nets: list[str] | None = None, note: str = "") -> None:
        """Show *net* as a whole. *nets* are the ones the user can turn to
        (its extended net's); *note* says why there is nothing to show."""
        self._offer(nets or [], net)
        self._note = note
        self._ask(net, [])

    def _offer(self, nets: list[str], net: str | None) -> None:
        choice = nets if len(nets) > 1 else []
        self.net_box.clear()
        for n in choice:
            self.net_box.addItem(n, n)
        self.net_box.setCurrentIndex(self.net_box.findData(net))
        self.net_box.setVisible(bool(choice))

    def toggle_segment(self, ref: SegRef, *, run: bool = False) -> None:
        """Pick *ref*, or drop it if it was picked. With *run* pick every
        segment from the last one picked to *ref*. A segment of another net
        starts afresh."""
        from fysa.trace_props import segments_between
        segs = self.segments if ref.net == self.net else []
        if run and segs and self.board is not None:
            segs = list(dict.fromkeys(
                [*segs[:-1], *segments_between(self.board, segs[-1], ref)]))
        elif ref in segs:
            segs = [s for s in segs if s != ref]
        else:
            segs = [*segs, ref]
        if self.net_box.findData(ref.net) < 0:
            self._offer([], None)
        else:
            self.net_box.setCurrentIndex(self.net_box.findData(ref.net))
        self._ask(ref.net, segs)

    def clear_segments(self) -> None:
        if self.net is not None and self.board is not None \
                and self.board.net_role(self.net) != NET_SIGNAL:
            self.show_net(None)              # a supply is only looked at by segment
        else:
            self._ask(self.net, [])

    def refresh(self) -> None:
        """The setup changed: the same trace again from the start."""
        if self.board is None or self.net is None:
            return
        known = set(net_segments(self.board, self.net))
        self.props = None
        self._ask(self.net, [s for s in self.segments if s in known])

    def _ask(self, net: str | None, segs: list[SegRef]) -> None:
        old = self.props
        if net != self.net:
            self.props = None
        self.net, self.segments = net, segs
        if net is not None:
            self._note = ""
        self._base = old.base if old is not None and old.net == net else None
        self._ticket += 1
        self._wanted, self._pair = net is not None, False
        self.probe.emit(float("nan"), float("nan"))
        self.picked.emit(list(segs))
        self._render()
        self._start()

    # --- the background run ---------------------------------------------------------------

    def _start(self) -> None:
        if not self._wanted or self.runner.busy or not self.isVisible():
            return
        self._wanted = False
        ticket = self._running = self._ticket
        self.runner.start(_job, board=self.board, project=self.project, net=self.net,
                          segs=tuple(self.segments), base=self._base, pair=self._pair,
                          stopped=lambda: ticket != self._ticket)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        self._start()

    def _on_progress(self, _msg: str) -> None:
        pass

    def _on_done(self, res: TraceProps | None) -> None:
        if self._running != self._ticket:
            return
        self.props = res
        if res is None:
            self._note = "This net has no trace: it is joined by pads or poured copper only."
        else:
            self._base = res.base
            if res.base.partner and res.pair is None:
                self._wanted = self._pair = True      # now the pair's figures
        self._render()

    def _on_failed(self, msg: str) -> None:
        if self._running == self._ticket:
            self._note = f"The properties could not be worked out: {msg}"
            self.props = None
            self._render()

    def _on_finished(self) -> None:
        self._start()

    def wait(self, timeout_s: float = 120.0) -> bool:
        """Block (processing events) until nothing more is due. For tests."""
        while self.runner.busy or (self._wanted and self.isVisible()):
            if not self.runner.wait(timeout_s):
                return False
        return True

    def shutdown(self) -> None:
        """Stop, before the window goes."""
        self._ticket += 1
        self._wanted = False
        self.runner.wait(10.0)

    # --- drawing ---------------------------------------------------------------------------

    def apply_theme(self) -> None:
        self._render()

    def _render(self) -> None:
        p, net = self.props, self.net
        fresh = p is not None and p.segments == tuple(self.segments)
        self.title.setText(f"<b>{html.escape(net)}</b>" if net else "<b>Trace properties</b>")
        self.title.setToolTip(plain(net or ""))
        self.whatif_btn.setVisible(bool(net))
        for b in (self.imp_btn, self.copy_btn):
            b.setVisible(net is not None)
            b.setEnabled(p is not None)
        self.whole_btn.setVisible(bool(self.segments))
        if net is None:
            self.sub.setText(plain(self._note or HINT))
        elif p is None and self._note:
            self.sub.setText(plain(self._note))
        elif not fresh:
            self.sub.setText("Working out the figures…")
        else:
            assert p is not None
            n = len(p.segments)
            what = (f"{n} segment{'s' * (n > 1)} picked" if n
                    else f"Whole trace, {p.n_segments} segment{'s' * (p.n_segments > 1)}")
            where = ", ".join(dict.fromkeys(s.layer for s in p.sections))
            w = [s.width_mm for s in p.sections]
            width = f"{min(w):.3g}" + (f" to {max(w):.3g}" if max(w) > min(w) else "")
            self.sub.setText(plain(f"{what}. {width} mm wide on {where}."))
        self.body.setVisible(p is not None)
        if p is not None:
            self.body.setText(self._html(p, dim=not fresh))
        self._draw_profile(p)

    @staticmethod
    def _html(p: TraceProps, dim: bool) -> str:
        t = _T()
        esc = html.escape
        fg, soft = (t["fg_dim"], t["fg_dim"]) if dim else (t["fg_strong"], t["fg_dim"])
        out = []

        def heading(text: str) -> str:
            return (f"<tr><td colspan='7' style='padding-top:9px; padding-bottom:2px;'>"
                    f"<b>{esc(text)}</b></td></tr>")
        table = "<table width='100%' cellspacing='0' cellpadding='2'>"
        out.append(table)
        for i, (title, rows) in enumerate(property_groups(p)):
            out.append(heading(title))
            for label, value, verdict in rows:
                colour = status_colour(verdict) if verdict and not dim else fg
                mark = STATUS_GLYPH[verdict] + " " if verdict else ""
                name = esc(label).replace(" ", "&nbsp;")
                out.append(f"<tr><td width='42%' style='color:{soft};'>{name}</td>"
                           f"<td style='color:{colour};'>{esc(mark + value)}</td></tr>")
            if i == 0 and len(p.sections) > 1:
                head = "".join(f"<td align='right' style='color:{soft};'>{h}</td>" for h in
                               ("mm wide", "mm long", "Z₀ Ω", "pF/mm", "nH/mm"))
                out.append("</table>" + table + heading("Per unit length, by layer and width")
                           + f"<tr><td style='color:{soft};'>Layer</td>{head}</tr>")
                for s in p.sections:
                    cells = (f"{s.width_mm:.3g}", f"{s.length_mm:.2f}", f"{s.z.z0:.1f}",
                             num(s.z.c_pf_per_mm, 3), num(s.z.l_nh_per_mm, 3))
                    out.append(f"<tr><td style='color:{fg};'>{esc(s.layer)}</td>" + "".join(
                        f"<td align='right' style='color:{fg};'>{c}</td>" for c in cells)
                        + "</tr>")
                out.append("</table>" + table)
        out.append("</table>")
        if any(r.share is not None and r.share < REF_OK for r in p.refs):
            out.append(f"<p style='color:{t['fg_dim']};'>Where the trace has no plane under it "
                       "its real impedance is higher than shown.</p>")
        for note in p.notes:
            out.append(f"<p style='color:{t['fg_dim']};'>{esc(note)}</p>")
        out.append(f"<p style='color:{t['fg_dim']};'>Solved over solid planes on the "
                   "neighbouring layers.</p>")
        return "".join(out)

    def _draw_profile(self, p: TraceProps | None) -> None:
        """Z₀ from one end to the other, for a trace that isn't the same all
        the way."""
        path = p.base.path if p is not None else None
        lines = [s for s in path.sections if s.kind != "via"] if path is not None else []
        changes = path is not None and len({(s.layer_id, round(s.width_mm, 4))
                                            for s in lines}) > 1
        self.plot.setVisible(changes)
        if p is None or path is None or not changes:
            return
        vias = [s for s in path.sections if s.kind == "via"]
        traces = [Trace("Z₀", np.array([s.start_mm for s in lines]),
                        np.array([s.z for s in lines]),
                        ends=np.array([s.end_mm for s in lines]), emphasis=True)]
        parts = [(max(a, s.start_mm), min(b, s.end_mm), s.z) for a, b in p.on_path for s in lines
                 if min(b, s.end_mm) - max(a, s.start_mm) > 1e-6]
        if parts:
            parts.sort()
            a, b, z = (np.array(c) for c in zip(*parts, strict=True))
            traces.append(Trace("Picked", a, z, 1, ends=b, emphasis=True))
        band = None
        if p.target is not None and not p.target.diff:
            band = (*p.target.window, f"{p.target.z_ohm:g} Ω ± {p.target.tol_pct:g}%")
        self.plot.set_traces(
            f"{path.tx} → {path.rx}", traces, x_label=f"Distance from {path.tx}", x_unit="mm",
            y_label="Z₀", unit="Ω", route=path.sections, band=band,
            vertical=[((s.start_mm + s.end_mm) / 2, f"Via {i}") for i, s in enumerate(vias, 1)],
            xlim=(0.0, max(path.length_mm, 1e-3)))

    # --- the user --------------------------------------------------------------------------

    def _on_probe(self, x: float) -> None:
        path = self.props.base.path if self.props is not None else None
        at = path.point_at(x) if path is not None else None
        if at is not None:
            self.probe.emit(at[0], at[1])

    def _on_probe_left(self) -> None:
        self.probe.emit(float("nan"), float("nan"))

    def _on_net_box(self, index: int) -> None:
        self._ask(self.net_box.itemData(index), [])

    def _on_open_impedance(self) -> None:
        if self.net is not None:
            self.openImpedance.emit(self.net)

    def _on_copy(self) -> None:
        if self.props is not None:
            QApplication.clipboard().setText(as_text(self.props))
            self.notify("Trace properties copied.")
