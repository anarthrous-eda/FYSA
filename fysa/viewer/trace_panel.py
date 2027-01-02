"""The Board tab's right-hand panel: the signals, or the trace clicked.

With nothing selected it lists every signal. The list and the selection's tag
and pin buttons are the window's (:meth:`TracePanel.add_board_controls`), which
also says which page to show (:meth:`TracePanel.set_page`).

A click on a trace shows its net's figures; Shift+click picks single segments
of it and the figures become theirs. :mod:`fysa.trace_props` works them out,
off the GUI thread: the field solver takes up to a second for each new width.
A differential pair's coupled figures take longer and follow on their own.
A bar shows how many of the solves are done.
For one leg of a pair a button turns the panel to both legs together
(:mod:`fysa.pair_props`) and back.
Nothing is worked out while the panel is folded away or another tab shows.
"""
from __future__ import annotations

import html
import math
from collections.abc import Sequence
from dataclasses import replace
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QPointF,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from fysa.board import NET_SIGNAL
from fysa.impedance import FAIL, PASS, WIDTH_ROUND
from fysa.pair_props import PairStretch, PairView, pair_to_view, pair_view
from fysa.side_copper import side_copper_on
from fysa.sim.tdr import PAD, VIA, PathProfile, PathSection
from fysa.solver2d.batch import SolveStep
from fysa.trace_props import (
    LOSS_HZ,
    REF_OK,
    RefCover,
    Section,
    SegRef,
    SideCover,
    TraceProps,
    net_segments,
    trace_props,
)
from fysa.viewer.clearance_dialog import ClearanceDialog, effect_text
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.widgets import HelpBadge, _ClickAbsorbingPanel
from fysa.viewer.kpi import STATUS_GLYPH, WARN, status_colour
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.plot_data import TOUCHING, Trace
from fysa.viewer.plotting import PlotCanvas
from fysa.viewer.sim_worker import BackgroundRun

LIST_HELP = (
    "Every signal, as extended nets (nets joined through series parts). "
    "▲ marks an aggressor, ◆ a victim; (+n) the extra nets a signal spans."
    "<p><b>Click</b> a signal here, or its trace on the board, for its impedance, capacitance, "
    "inductance and delay. <b>Ctrl+click</b> or <b>Shift+click</b> here selects several, and "
    "the list stays. <b>Drag a box</b> on the board to select several traces.</p>"
    "<p><b>Esc</b>, or a click beside the copper, comes back to this list.</p>")
HELP = (
    "<b>Click</b> a trace for the whole net. <b>Shift+click</b> a segment for that segment "
    "alone; Shift+click more to add them or take them out. <b>Ctrl+Shift+click</b> adds "
    "every segment from the last one picked to this one."
    "<p><b>Drag a box</b> to select several signals: from left to right for those wholly inside "
    "it, from right to left for every one it touches. Only traces count. They are listed here, to open in SI Lab "
    "together.</p>"
    "<p><b>Aggressor</b> (A) and <b>Victim</b> (V) tag what is selected. Click a pad for "
    "<b>Driver</b> and <b>Receiver</b>, which mark its pin and open Simulation &gt; Drivers "
    "and receivers, where it is set up. <b>All signals</b> goes back to the list, and the "
    "arrows beside it step through the signals in it.</p>"
    "<p>Impedance, capacitance and inductance come from the 2D field solver, for the trace on "
    "its own over <b>solid planes</b> on the neighbouring copper layers, whichever nets those "
    "are. <i>Reference copper</i> says how much of the trace really has ground or supply copper "
    "there; rest the cursor on the symbol beside a figure for the details.</p>"
    "<p>Ground or supply copper poured close <b>beside the trace on its own layer</b> lowers the "
    "impedance, and is included (<i>Ground copper beside traces</i> on the Simulation tab turns "
    "it off). It is taken as tied to the planes by vias nearby. Where it comes and goes, a "
    "section's figures are the mean over its length. A differential pair's figures leave it out. "
    "Connected pins are not included.</p>"
    "<p><b>Per unit length</b> figures are of one width on one layer, or of one pad: the box "
    "says which. It starts at the one most of the trace is routed at. The graph "
    "marks where it is in yellow.</p>"
    "<p>The <b>total of the trace</b> adds up every width and layer, each over its own length. "
    "It takes the trace at its own width inside its <b>pads</b>; what the pads and vias add is "
    "listed below it, and then the total with them. A taper drawn as tracks is added up track "
    "by track. A teardrop drawn as a copper shape is not included.</p>"
    "<p><b>Capacitance</b> is summed over all the net's trace. <b>Inductance, delay, resistance "
    "and loss</b> are summed from one end to the other, so branches off that path are left out. "
    "<b>Loop inductance</b> is that of the loop the trace makes with its planes. Mutual "
    "inductance to neighbouring traces is not included. In the differential pair view the loop "
    "runs out along one leg and back along the other, and the coupling between the legs is "
    "included.</p>"
    "<p><b>View differential pair</b> is there when the net is one leg of a pair. The figures "
    "are then differential, for opposite signals on the two legs, unless they say <i>each leg</i>. "
    "The choice stays for the next pair you click. Z<sub>diff</sub> is taken stretch by stretch, "
    "as the board's impedance colours are. The Impedance tab judges the pair on its average, "
    "and its path plot takes the legs as fully apart wherever they aren't parallel, so it can "
    "read higher at a bend or where the legs spread.</p>"
    "<p><b>Loss</b> is for a matched line, with the losses and copper roughness set on the "
    "Simulation tab. <b>Vias</b> are a reduced model, good to about 25&nbsp;%.</p>")

Row = tuple[str, str, str]          # label, value, verdict ("" for none)


class Group(NamedTuple):
    """Rows under a title, with a line saying what they are of."""
    title: str
    rows: list[Row]
    note: str = ""


def num(v: float, digits: int = 4) -> str:
    """*v* to *digits* figures, never in powers of ten."""
    if v == 0 or not math.isfinite(v):
        return "0" if v == 0 else "–"
    places = max(0, digits - 1 - math.floor(math.log10(abs(v))))
    return f"{v:.{min(places, 6)}f}"


def _loss_rows(loss: dict[float, float], unit: str) -> list[Row]:
    return [(f"Loss at {f / 1e9:g} GHz", f"{num(db, 3)} {unit}", "") for f, db in loss.items()]


def _range(lo: float, hi: float) -> str:
    a, b = f"{lo:.1f}", f"{hi:.1f}"
    return a if a == b else f"{a} to {b}"


def choices(p: TraceProps) -> list[Section]:
    """The sections the per unit length figures can be of: the trace's, the
    longest first, then the stretches inside its pads."""
    pads = p.base.pads.sections if p.base.pads is not None and not p.segments else ()
    return [*sorted(p.sections, key=lambda s: -s.length_mm), *pads]


def section_name(p: TraceProps, s: Section) -> str:
    """Which section it is, and how much of the trace."""
    if s.pad:
        return f"Pad {s.pad}: {s.width_mm:.3g} mm on {s.layer}"
    share = s.length_mm / p.length_mm * 100
    of = "the picked" if p.segments else "the trace"
    return (f"{s.width_mm:.3g} mm on {s.layer}, "
            + (f"{share:.0f} %" if share >= 1 else "under 1 %") + f" of {of}")


def _joined(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """*spans* with those that touch made one."""
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] <= TOUCHING:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def section_spans(p: TraceProps, s: Section) -> list[tuple[float, float]]:
    """Where section *s* is on the path the graph shows (mm from its start).
    A width is marked outside the pads, where the graph is at its Z₀; inside
    them only when it is nowhere else. Empty: it is on a branch."""
    if p.base.path is None:
        return []
    clear, inside = [], []
    for q in p.base.path.sections:
        if q.kind == VIA or q.layer_id != s.layer_id:
            continue
        in_pad = q.kind == PAD
        if s.pad and q.pad != s.pad:
            continue
        width = q.trace_width_mm if in_pad and not s.pad else q.width_mm
        if round(width, WIDTH_ROUND) == s.width_mm and (in_pad or not s.pad):
            (inside if in_pad else clear).append((q.start_mm, q.end_mm))
    spans = clear or inside
    if p.segments:
        spans = [(max(a, c), min(b, d)) for a, b in spans for c, d in p.on_path
                 if min(b, d) - max(a, c) > 1e-6]
    return _joined(spans)


def section_group(p: TraceProps, s: Section) -> Group:
    """The per unit length figures of one section."""
    z = s.z
    lo, hi = (f"{x:.1f}" for x in s.z_range)
    here = [("Z₀ here", f"{z.z0:.1f} Ω  (± {z.accuracy_pct:g} %)", "")]
    if lo != hi:
        here = [("Z₀ here, mean", here[0][1], ""), ("Z₀ here, range", f"{lo} to {hi} Ω", "")]
    if s.parts:
        here += [("Without same layer", f"{s.z_alone.z0:.1f} Ω", ""),
                 ("Same-layer effect", effect_text(z.z0, s.z_alone.z0), "")]
    return Group("Per unit length", [
        *here,
        ("Length", f"{s.length_mm:.2f} mm" + (" inside the pad" if s.pad else ""), ""),
        ("Capacitance", f"{num(z.c_pf_per_mm)} pF/mm", ""),
        ("Loop inductance", f"{num(z.l_nh_per_mm)} nH/mm", ""),
        ("Delay", f"{num(z.delay_ps_per_mm)} ps/mm", ""),
        *_loss_rows(s.loss_db_per_mm, "dB/mm"),
        ("Effective Dk", f"{z.eps_eff:.2f}", ""),
        ("Speed", f"{100 / math.sqrt(z.eps_eff):.0f} % of light", "")])


def _reference_rows(refs: list[RefCover]) -> list[Row]:
    rows: list[Row] = []
    for r in refs:
        where = f"{r.layer} to {r.ref}" if len({x.layer for x in refs}) > 1 else r.ref
        if r.share is None:
            rows.append((where, "copper not known", ""))
        else:
            nets = ", ".join(r.nets[:2]) + (" …" if len(r.nets) > 2 else "")
            rows.append((where, f"{r.share * 100:.0f} %" + (f"  {nets}" if nets else ""),
                         "" if r.share >= REF_OK else WARN))
    return rows


def reference_tip(r: RefCover) -> str:
    """What a reference copper figure means and is made of, as HTML."""
    if r.share is None:
        return ""
    esc = html.escape
    said = [f"<b>{r.share * 100:.0f} % of the {r.length_mm:.2f} mm on {esc(r.layer)} has ground or "
            f"supply copper facing it on {esc(r.ref)}.</b>"]
    if r.nets:
        said.append("<br>".join(["Copper there, by length of trace:",
                                 *(f"&nbsp;&nbsp;{esc(n)}: {mm:.2f} mm"
                                   for n, mm in zip(r.nets, r.net_mm, strict=True))]))
    if r.bare_mm >= 0.005:
        other = r.bare_mm - r.own_mm
        own = "the clearance holes around the trace's own vias and through-hole pads"
        rest = "other gaps: cut-outs, splits, or copper and vias of other signals"
        if other < 0.005:
            why = f"All of it is in {own}. There is no other gap."
        elif r.own_mm < 0.005:
            why = f"It is in {rest}."
        else:
            why = f"{r.own_mm:.2f} mm is in {own}, and {other:.2f} mm in {rest}."
        said.append(f"No copper there: {r.bare_mm:.2f} mm. {why}")
        said.append("Z₀ is solved as if this layer were solid. Where the copper is missing, the "
                    "real impedance is higher.")
    return "".join(f"<p>{x}</p>" for x in said)


def _beside_row(b: SideCover) -> Row:
    nets = ", ".join(b.nets[:2]) + (" …" if len(b.nets) > 2 else "")
    return f"{b.layer}, same layer", f"{b.share * 100:.0f} %" + (f"  {nets}" if nets else ""), ""


def beside_tip(b: SideCover) -> str:
    """What the figure for copper beside the trace means, as HTML."""
    esc = html.escape
    said = [f"<b>{b.share * 100:.0f} % of the {b.length_mm:.2f} mm on {esc(b.layer)} has ground or "
            "supply copper close beside it on the same layer.</b>",
            f"On both sides: {b.both_mm:.2f} mm<br>On one side: {b.one_mm:.2f} mm<br>"
            f"Nearest: about {b.nearest_mm:.2g} mm from the trace's edge"]
    if b.nets:
        said.append("Nets: " + esc(", ".join(b.nets)))
    said += [f"It is counted in Z₀: {b.z0:.1f} Ω on average on this layer, and {b.z0_alone:.1f} Ω "
             "without it.",
             "It is taken as tied to the planes by vias nearby."]
    return "".join(f"<p>{x}</p>" for x in said)


def reference_tips(refs: list[RefCover], beside: Sequence[SideCover] = ()) -> dict[Row, str]:
    """The tip of each row of the group."""
    tips = {row: tip for row, r in zip(_reference_rows(refs), refs, strict=True)
            if (tip := reference_tip(r))}
    return tips | {_beside_row(b): beside_tip(b) for b in beside}


#: Side of the symbol after a figure that has a tip (px).
MARK_PX = 13


@lru_cache(maxsize=16)
def _mark(warn: bool, colour: str, dpr: float) -> str:
    """The symbol after a figure, as an ``<img>``: a warning triangle or an
    "i" in a ring. Drawn, as the font's own are blurred at this size."""
    pm = QPixmap(round(MARK_PX * dpr), round(MARK_PX * dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(pm.width() / MARK_PX, pm.height() / MARK_PX)
    p.setPen(QPen(QColor(colour), 1.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    stem, dot = (4.8, 9.9) if warn else (5.8, 3.9)
    if warn:
        p.drawPolygon(QPolygonF([QPointF(6.5, 1.2), QPointF(12.2, 11.8), QPointF(0.8, 11.8)]))
    else:
        p.drawEllipse(QPointF(6.5, 6.5), 5.4, 5.4)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(colour))
    p.drawRoundedRect(QRectF(5.85, stem, 1.3, 3.6), 0.4, 0.4)
    p.drawEllipse(QPointF(6.5, dot), 0.85, 0.85)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pm.save(buf, "PNG")
    data = bytes(buf.data().toBase64().data()).decode("ascii")
    return (f"<img src='data:image/png;base64,{data}' width='{MARK_PX}' height='{MARK_PX}' "
            "style='vertical-align: middle;'>")


def property_groups(p: TraceProps) -> list[Group]:
    """The panel's other figures, the impedance first, in plain text."""
    out: list[Group] = []
    one = p.sections[0].z if len(p.sections) == 1 else None

    rows: list[Row] = []
    acc = max(s.z.accuracy_pct for s in p.sections)
    lo, hi = p.z_range
    if f"{lo:.1f}" == f"{hi:.1f}":
        rows.append(("Z₀", f"{lo:.1f} Ω  (± {acc:g} %)", ""))
    else:
        rows += [("Z₀, most of it", f"{p.main.z.z0:.1f} Ω  (± {acc:g} %)", ""),
                 ("Z₀, all of it", f"{lo:.1f} to {hi:.1f} Ω", "")]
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
    v = p.base.vias if not p.segments else None
    if p.segments:
        pads = None
    apart = " and ".join(w for w, there in (("pads", pads), ("vias", v)) if there is not None)
    out.append(Group("Impedance", rows, f"Of the trace itself, not its {apart}." if apart else ""))

    rows = [("Length", f"{p.length_mm:.2f} mm", "")]
    if p.branched:
        rows.append(("End to end", f"{p.series_mm:.2f} mm", ""))
    rows += [("Capacitance", f"{num(p.c_pf)} pF", ""),
             ("Loop inductance", f"{num(p.l_nh)} nH", ""),
             ("Delay", f"{num(p.delay_ps)} ps", ""),
             ("DC resistance", f"{num(p.r_ohm * 1e3, 3)} mΩ at 20 °C", "")]
    rows += _loss_rows(p.loss_db, "dB")
    n = len({s.width_mm for s in p.sections}), len({s.layer_id for s in p.sections})
    added = " and ".join(f"{k} {w}s" for k, w in zip(n, ("width", "layer"), strict=True) if k > 1)
    note = " ".join(([f"Adds up its {added}."] if added else [])
                    + ([f"Its {apart} are listed below."] if apart else []))
    out.append(Group(f"Total of {len(p.segments)} segment{'s' * (len(p.segments) > 1)}"
                     if p.segments else "Total of the trace", rows, note))

    if v is not None:
        rows = [("Number", str(v.count), ""), ("Capacitance", f"{num(v.c_pf, 2)} pF", "")]
        if v.height_mm > 0:
            rows += [("Inductance", f"{num(v.l_nh, 2)} nH", ""),
                     ("Delay", f"{num(v.delay_ps, 2)} ps", "")]
        out.append(Group("Vias, not in the total above", rows))
    if pads is not None:
        out.append(Group("Pads, not in the total above", [
            ("Number", str(pads.count), ""),
            ("Added capacitance", f"{num(pads.c_pf, 2)} pF", "")]))
    if apart:
        c = p.c_pf + (v.c_pf if v is not None else 0.0) + (pads.c_pf if pads is not None else 0.0)
        rows = [("Capacitance", f"{num(c)} pF", "")]
        if p.base.path is not None:
            rows.append(("Delay", f"{num(p.base.path.delay_s * 1e12)} ps", ""))
        out.append(Group(f"Total with its {apart}", rows))

    rows = [*_reference_rows(p.refs), *(_beside_row(b) for b in p.beside)]
    if one is not None and one.height_mm > 0:
        rows.append(("Height over plane", f"{one.height_mm:.3f} mm", ""))
    if rows:
        out.append(Group("Reference copper along it", rows))

    if not p.segments and p.base.path is not None:
        edge = p.base.edge_s
        delay = p.base.path.delay_s
        long = p.is_long
        rows = [("Path", f"{p.base.path.tx} to {p.base.path.rx}", ""),
                ("Against the edge", f"{delay / edge * 100:.0f} % of {num(edge * 1e9, 3)} ns", ""),
                ("Behaves as", "a transmission line" if long else "a short connection", "")]
        out.append(Group("Signal", rows))
    if p.pair is not None:
        q = p.pair
        rows = [("Partner", q.partner, ""), ("Coupled length", f"{q.coupled_mm:.2f} mm", "")]
        if q.length_diff_mm is not None and q.delay_diff_ps is not None:
            rows += [("Length difference", f"{q.length_diff_mm:+.3f} mm", ""),
                     ("Delay difference", f"{q.delay_diff_ps:+.2f} ps", "")]
        out.append(Group(f"Differential pair {q.name}", rows))
    return out


def _gap(s: PairStretch) -> str:
    if s.gap_mm is None:
        return "legs apart"
    a, b = (f"{g:.3g}" for g in s.gap_mm)
    gap = f"gap {a} mm" if a == b else f"gap {a} to {b} mm"
    return gap if s.parallel else f"legs not parallel, {gap}"


def pair_section_name(s: PairStretch) -> str:
    share = s.share * 100
    return (f"{s.width_mm:.3g} mm on {s.layer}, {_gap(s)}, "
            + (f"{share:.0f} %" if share >= 1 else "under 1 %") + " of the pair")


def pair_section_group(s: PairStretch) -> Group:
    """The differential figures per unit length of one section."""
    lo, hi = (f"{z:.1f}" for z in s.z_range)
    rows = [("Zdiff here", f"{s.zdiff:.1f} Ω  (± {s.alone.accuracy_pct:g} %)", "")]
    if lo != hi:
        rows = [("Zdiff here", f"{lo} to {hi} Ω", ""), ("Zdiff, mean", f"{s.zdiff:.1f} Ω", "")]
    return Group("Differential, per unit length", [
        *rows,
        ("Length", f"{s.length_mm:.2f} mm of each leg", ""),
        ("Capacitance", f"{num(s.c_pf_per_mm)} pF/mm", ""),
        ("Loop inductance", f"{num(s.l_nh_per_mm)} nH/mm", ""),
        ("Delay", f"{num(s.delay_ps_per_mm)} ps/mm", ""),
        *_loss_rows(s.loss_db_per_mm, "dB/mm"),
        ("Effective Dk", f"{s.eps_eff:.2f}", ""),
        ("Speed", f"{100 / math.sqrt(s.eps_eff):.0f} % of light", ""),
        ("Z₀, each leg alone", f"{s.alone.z0:.1f} Ω", "")])


def pair_groups(v: PairView) -> list[Group]:
    """A pair's other figures, the impedance first, in plain text."""
    out: list[Group] = []
    acc = max(s.alone.accuracy_pct for s in v.sections)
    lo, hi = v.z_range
    if f"{lo:.1f}" == f"{hi:.1f}":
        rows: list[Row] = [("Zdiff", f"{lo:.1f} Ω  (± {acc:g} %)", "")]
    else:
        rows = [("Zdiff, most of it", f"{v.main.zdiff:.1f} Ω  (± {acc:g} %)", ""),
                ("Zdiff, all of it", f"{lo:.1f} to {hi:.1f} Ω", "")]
    if v.target is not None and v.within is not None:
        rows += [("Target", v.target.describe(), ""),
                 ("On target", f"{v.within * 100:.0f} % of its length",
                  v.status if v.status in (PASS, FAIL) else "")]
        if v.off_mm >= 0.005 and v.worst_pct is not None:
            rows.append(("Off target", f"{v.off_mm:.2f} mm of each leg, up to {v.worst_pct:+.1f} %",
                         WARN))
    if v.pad_range is not None:
        rows.append(("In its pads", f"{_range(*v.pad_range)} Ω", ""))
    vias = [g.vias for g in v.legs if g.vias is not None]
    pads = [g.pads for g in v.legs if g.pads is not None]
    apart = " and ".join(w for w, there in (("pads", pads), ("vias", vias)) if there)
    out.append(Group("Impedance, differential", rows, "Between the two legs"
                     + (f", not in their {apart}." if apart else ".")))

    rows = [("Capacitance", f"{num(v.c_pf)} pF", ""), ("Loop inductance", f"{num(v.l_nh)} nH", ""),
            ("Delay", f"{num(v.delay_ps)} ps", ""),
            ("DC resistance", f"{num(v.r_ohm * 1e3, 3)} mΩ at 20 °C, out and back", "")]
    rows += _loss_rows(v.loss_db, "dB")
    out.append(Group("Total of the pair, differential", rows, "Delay and loss are the mean of the legs."
                     + (f" Their {apart} are listed below." if apart else "")))
    if vias:
        out.append(Group("Vias, not in the total above", [
            ("Number", f"{sum(x.count for x in vias)} on both legs", ""),
            ("Capacitance", f"{num(v.vias_c_pf, 2)} pF", "")]))
    if pads:
        out.append(Group("Pads, not in the total above", [
            ("Number", f"{sum(x.count for x in pads)} on both legs", ""),
            ("Added capacitance", f"{num(v.pads_c_pf, 2)} pF", "")]))
    if apart:
        out.append(Group(f"Total with its {apart}", [
            ("Capacitance", f"{num(v.c_pf + v.vias_c_pf + v.pads_c_pf)} pF", ""),
            ("Delay", f"{num(v.delay_all_ps)} ps", "")]))

    rows = [(f"Length, {g.net}", f"{g.length_mm:.2f} mm", "") for g in v.legs]
    if v.length_diff_mm is not None:
        rows.append(("Length skew", f"{v.length_diff_mm:+.3f} mm", ""))
    rows += [(f"Delay, {g.net}", f"{num(g.delay_ps)} ps", "") for g in v.legs]
    if v.delay_diff_ps is not None:
        rows.append(("Delay skew", f"{v.delay_diff_ps:+.2f} ps", ""))
    rows += [(f"Z₀, {g.net}", f"{_range(*g.z0)} Ω", "") for g in v.legs]
    rows.append(("Coupled length", f"{v.coupled_mm:.2f} mm", ""))
    out.append(Group("Each leg on its own", rows,
                     f"End to end, single-ended. The skew is {v.nets[0]} less {v.nets[1]}."))

    rows = _reference_rows(v.refs)
    if rows:
        out.append(Group("Reference copper along both legs", rows))
    ends = [f"{g.path.tx} to {g.path.rx}" for g in v.legs if g.path is not None]
    if ends:
        out.append(Group("Signal", [
            *((f"Path, {g.net}", f"{g.path.tx} to {g.path.rx}", "")
              for g in v.legs if g.path is not None),
            ("Against the edge", f"{v.delay_all_ps * 1e-12 / v.edge_s * 100:.0f} % of "
                                 f"{num(v.edge_s * 1e9, 3)} ns", ""),
            ("Behaves as", "a transmission line" if v.is_long else "a short connection", "")]))
    return out


#: Of the copied text's per unit length tables.
_LOSS_COLUMNS = tuple(f"dB/mm at {f / 1e9:g} GHz" for f in LOSS_HZ)


def pair_as_text(v: PairView) -> str:
    """The pair's figures, tab separated, for the clipboard."""
    lines = [f"{' / '.join(v.nets)} (differential pair {v.name})", "",
             "Differential, per unit length",
             "\t".join(("Section", "Layer", "Width mm", "Length mm", "Zdiff ohm", "Lowest ohm",
                        "Highest ohm", "pF/mm", "nH/mm", "ps/mm", "Effective Dk", *_LOSS_COLUMNS))]
    lines += ["\t".join((_gap(s), s.layer, f"{s.width_mm:g}", f"{s.length_mm:.3f}",
                         f"{s.zdiff:.2f}", *(f"{z:.2f}" for z in s.z_range), num(s.c_pf_per_mm),
                         num(s.l_nh_per_mm), num(s.delay_ps_per_mm), f"{s.eps_eff:.2f}",
                         *(num(db, 3) for db in s.loss_db_per_mm.values())))
              for s in v.sections]
    for title, rows, note in pair_groups(v):
        lines += ["", title, *([note] if note else []), *(f"{a}\t{b}" for a, b, _v in rows)]
    return "\n".join([*lines, *([""] + v.notes if v.notes else [])])


def as_text(p: TraceProps) -> str:
    """Everything in the panel, tab separated, for the clipboard, with every
    section's figures per unit length."""
    lines = [p.net + (f" ({len(p.segments)} segment{'s' * (len(p.segments) > 1)})" if p.segments else ""),
             "", "Per unit length",
             "\t".join(("Section", "Layer", "Width mm", "Length mm", "Z0 ohm", "pF/mm", "nH/mm",
                        "ps/mm", "Effective Dk", *_LOSS_COLUMNS))]
    lines += ["\t".join((f"Pad {s.pad}" if s.pad else "Trace", s.layer, f"{s.width_mm:g}",
                         f"{s.length_mm:.3f}", f"{s.z.z0:.2f}", num(s.z.c_pf_per_mm),
                         num(s.z.l_nh_per_mm), num(s.z.delay_ps_per_mm), f"{s.z.eps_eff:.2f}",
                         *(num(db, 3) for db in s.loss_db_per_mm.values())))
              for s in choices(p)]
    for title, rows, note in property_groups(p):
        lines += ["", title, *([note] if note else []), *(f"{a}\t{b}" for a, b, _v in rows)]
    return "\n".join([*lines, *([""] + p.notes if p.notes else [])])


def _paragraphs(said: list[str]) -> str:
    return "".join(f"<p style='color:{_T()['fg_dim']};'>{html.escape(x)}</p>" for x in said)


#: What the figures take as the reference, under all of them.
_PLANES = ("Reference used: the copper layers next to the trace's own, as solid planes, whether they "
           "are ground or supply")
SOLVED = _PLANES + ", and ground or supply copper close beside the trace on its own layer."
SOLVED_ALONE = (_PLANES + ". Ground beside the trace on its own layer is not counted{why}; close "
                "to the trace it makes the real impedance lower than shown.")

#: An answer that comes sooner than this shows no progress (ms).
PROGRESS_AFTER_MS = 150


def _job(*, board, project, net, segs, base, pair, stopped, progress):
    return trace_props(board, project, net, segs, base, pair=pair, stopped=stopped,
                       progress=progress)


def _pair_job(*, board, project, net, base, stopped, progress):
    return pair_view(board, project, net, base, stopped=stopped, progress=progress)


def _pair_route(path: PathProfile, parts: list[tuple[float, float, float, float]],
                window: tuple[float, float] | None) -> list[PathSection]:
    """The sections of a pair's *path* for its graph, with *parts* its Zdiff
    (:attr:`fysa.pair_props.PairView.profile`). They divide by layer and
    width, and where Zdiff crosses the target's *window*, so one spread of
    the legs counts as one section outside it."""
    out: list[PathSection] = []
    side = 0
    for a, b, za, zb in parts:
        s = path.section_at((a + b) / 2)
        if s is None or s.kind in ("via", "pad"):
            continue
        cuts = [a, *sorted(a + (b - a) * (z - za) / (zb - za) for z in window or ()
                           if min(za, zb) < z < max(za, zb)), b]
        for x, y in zip(cuts, cuts[1:], strict=False):
            ends = [float(np.interp(u, (a, b), (za, zb))) for u in (x, y)]
            mid = sum(ends) / 2
            now = 0 if window is None else int(mid > window[1]) - int(mid < window[0])
            # The value furthest out stands for a section outside the target.
            z = max(ends) if now > 0 else min(ends) if now < 0 else mid
            last = out[-1] if out else None
            if (last is not None and now == side and abs(x - last.end_mm) <= TOUCHING
                    and (last.layer_id, last.width_mm) == (s.layer_id, s.width_mm)):
                if now:
                    z = max(z, last.z) if now > 0 else min(z, last.z)
                else:
                    z = (z * (y - x) + last.z * last.length_mm) / (y - last.start_mm)
                out[-1] = replace(last, length_mm=y - last.start_mm, z=z)
            else:
                out.append(replace(s, start_mm=x, length_mm=y - x, z=z))
            side = now
    out += [s for s in path.sections if s.kind in ("via", "pad")]
    return sorted(out, key=lambda s: s.start_mm)


class TracePanel(_ClickAbsorbingPanel):
    """:meth:`show_net` and :meth:`toggle_segment` say what to show. The left
    edge is FYPA's resize grip, as on FYTA's right-hand panel."""

    #: The segments picked changed: a list of SegRef.
    picked = Signal(object)
    #: A point on the board under the profile's cursor (NaN: none).
    probe = Signal(float, float)
    #: The other leg of the pair shown, or None: the board outlines it too.
    pairShown = Signal(object)
    #: Open this net on the Impedance tab.
    openImpedance = Signal(str)
    #: Back to the list of signals.
    backRequested = Signal()
    #: +1: the next signal of the list, -1: the one before.
    stepRequested = Signal(int)
    #: Count the copper beside traces in the impedance, or don't.
    sidesToggled = Signal(bool)

    def __init__(self, notify=None, parent=None) -> None:
        super().__init__(parent, absorb_wheel=False)
        self.notify = notify or (lambda _m: None)
        self.board = None
        self.project = None
        self.net: str | None = None
        self.segments: list[SegRef] = []
        self.props: TraceProps | None = None
        self._section: tuple[str, int, float] | None = None    # the one chosen (None: main)
        self.pair: PairView | None = None    # of pair_nets, once worked out
        self.pair_nets: tuple[str, str] | None = None    # the pair net is in
        self._as_pair = False                # the user's choice, kept from pair to pair
        self._pair_section: tuple | None = None
        self._supply = ""                    # a power or ground net is selected
        self._listing = True                 # the list of signals shows
        self._selection = False              # something is selected
        self._any_signal = False             # and it has signals to open in SI Lab
        self._note = ""
        self._signals: list[str] = []        # several selected: listed, with no figures
        self._base = None                    # what the net's last figures found
        self._wanted = False                 # figures are due for net and segments
        self._pair = False                   # the run due is the pair's
        self._ticket = 0                     # raised by every change of what is asked for
        self._running = -1
        self.runner = BackgroundRun(self)
        self._late = QTimer(self)            # the work has taken long enough to show
        self._late.setSingleShot(True)
        self._late.setInterval(PROGRESS_AFTER_MS)
        self._late.timeout.connect(self._show_busy)
        self.signals_page: QWidget | None = None
        self.selection_body: QWidget | None = None
        self._build()
        self._render()

    def _build(self) -> None:
        box = QVBoxLayout(self)
        box.setContentsMargins(self._GRIP_W + 2, 0, 0, 0)     # clear of the grip
        box.setSpacing(6)
        self.nav = QWidget()
        row = QHBoxLayout(self.nav)
        row.setContentsMargins(0, 0, 0, 0)
        self.back_btn = QPushButton("‹  All signals")
        self.back_btn.setToolTip("Back to the list of signals")
        self.back_btn.clicked.connect(self.backRequested)
        self.at_label = QLabel()
        themed_style(self.at_label, lambda t: f"QLabel {{ color: {t['fg_dim']}; }}")
        self.prev_btn, self.next_btn = QPushButton("▲"), QPushButton("▼")
        row.addWidget(self.back_btn)
        row.addStretch(1)
        row.addWidget(self.at_label)
        for b, step, what in ((self.prev_btn, -1, "previous"), (self.next_btn, 1, "next")):
            b.setFixedWidth(30)
            b.setToolTip(plain(f"The {what} signal in the list"))
            b.setAccessibleName(f"{what.capitalize()} signal")
            b.clicked.connect(lambda _=False, step=step: self.stepRequested.emit(step))
            row.addWidget(b)
        box.addWidget(self.nav)
        row = QHBoxLayout()
        self.title = QLabel()
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.title, 1)
        self.help_badge, self.list_badge = HelpBadge(HELP), HelpBadge(LIST_HELP)
        for badge in (self.help_badge, self.list_badge):
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(row)
        # What is selected: above the controls that both pages have, and below.
        self.head, self.foot = QWidget(), QWidget()
        box.addWidget(self.head)
        outer, box = box, QVBoxLayout(self.head)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.net_box = QComboBox()
        self.net_box.setToolTip("The nets of this signal: a series part joins them")
        self.net_box.activated.connect(self._on_net_box)
        box.addWidget(self.net_box)
        self.sub = QLabel()
        self.sub.setWordWrap(True)
        themed_style(self.sub, lambda t: f"QLabel {{ color: {t['fg_dim']}; }}")
        box.addWidget(self.sub)
        self.busy = QWidget()
        col = QVBoxLayout(self.busy)
        col.setContentsMargins(0, 2, 0, 4)
        col.setSpacing(4)
        self.busy_text = QLabel()
        self.busy_text.setWordWrap(True)
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 1000)
        col.addWidget(self.busy_text)
        col.addWidget(self.busy_bar)
        self.busy.hide()
        box.addWidget(self.busy)
        self.pair_btn = QPushButton()
        self.pair_btn.clicked.connect(self._on_pair_btn)
        box.addWidget(self.pair_btn)
        self.signals_body = self._text()
        self.names_area = QScrollArea()          # as high as the names, if there is room
        self.names_area.setWidget(self.signals_body)
        self.names_area.setWidgetResizable(True)
        self.names_area.setFrameShape(QFrame.Shape.NoFrame)
        self.names_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.names_area, 1000)
        self.whatif_btn = QPushButton("Open in SI Lab…")
        self.whatif_btn.setToolTip(
            "Keep the whole signal with picked segments individually editable, "
            "or extract just a section (Ctrl+Shift+W)")
        outer.addWidget(self.whatif_btn)
        outer.addWidget(self.foot, 1)
        box = QVBoxLayout(self.foot)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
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
        # The impedance, one section's figures per unit length, the rest.
        self.imp_body, self.section_body, self.body = (self._text() for _ in range(3))
        self._tips: list[str] = []           # of the symbols in the body, by their links
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.body.linkHovered.connect(self._on_mark)
        self.body.linkActivated.connect(self._on_mark)
        self.section_box = QComboBox()
        # As narrow as the panel, however long the names are.
        self.section_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.section_box.setMinimumContentsLength(12)
        self.section_box.activated.connect(self._on_section_box)
        per_unit = QVBoxLayout()
        per_unit.setSpacing(2)
        self.section_title = self._text()
        for w in (self.section_title, self.section_box, self.section_body):
            per_unit.addWidget(w)
        self.sides_row = QWidget()
        row = QHBoxLayout(self.sides_row)
        row.setContentsMargins(0, 2, 0, 0)
        self.sides_check = QCheckBox("Count same-layer copper")
        self.sides_check.setToolTip(plain(
            "Count ground and supply copper poured close beside a trace on its own layer. It is "
            "the project's setting Ground copper beside traces on the Simulation tab: it holds for "
            "every trace, the Impedance tab and the simulations."))
        self.sides_check.toggled.connect(self.sidesToggled)
        self.clearance_btn = QPushButton("Clearance…")
        self.clearance_btn.clicked.connect(self._on_clearance)
        row.addWidget(self.sides_check)
        row.addStretch(1)
        row.addWidget(self.clearance_btn)
        per_unit.addWidget(self.sides_row)
        col.addWidget(self.imp_body)
        col.addLayout(per_unit)
        col.addWidget(self.body)
        col.addStretch(1)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(inner)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box.addWidget(self.scroll_area, 1)

    def add_board_controls(self, signals: QWidget, selection: QWidget) -> None:
        """The window's list of signals, above Open in SI Lab, and the
        selection's tag and pin buttons, below it."""
        box = self.layout()
        assert isinstance(box, QVBoxLayout)
        box.insertWidget(box.indexOf(self.names_area), signals, 1000)
        box.insertWidget(box.indexOf(self.foot), selection)
        self.signals_page, self.selection_body = signals, selection
        self._render()

    def set_page(self, *, listing: bool, selection: bool, signals: bool, at: int,
                 of: int) -> None:
        """Show the list of signals, or what is selected. *selection*:
        something is; *signals*: with signals in it. *at* is the one's place
        among the *of* listed (-1: not in the list)."""
        turned = listing != self._listing
        self._listing, self._selection, self._any_signal = listing, selection, signals
        self.at_label.setText(f"{at + 1} of {of}" if at >= 0 else "")
        self.prev_btn.setEnabled(at > 0)
        self.next_btn.setEnabled(0 <= at < of - 1)
        for w in (self.prev_btn, self.next_btn):
            w.setVisible(at >= 0)
        self._render()
        if turned:
            self._reset_busy()
            self._start()

    def _show_page(self) -> None:
        listing = self._listing
        for w in (self.nav, self.head, self.foot, self.help_badge):
            w.setVisible(not listing)
        self.list_badge.setVisible(listing)
        self.names_area.setVisible(bool(self._signals) and not listing)
        if self.signals_page is not None and self.selection_body is not None:
            self.signals_page.setVisible(listing)
            self.selection_body.setVisible(self._selection)
        if listing:
            self.title.setText("<b>Signals</b>")
            self.title.setToolTip("")
            self.whatif_btn.setVisible(self._any_signal)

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
        self._note, self._supply = note, ""
        self._signals = []
        self._ask(net, [])

    def show_supply(self, net: str) -> None:
        """A power or ground net is selected: only its segments have figures."""
        self.show_net(None, note=(
            f"{net} is a power or ground net, with no one path along it. Click or "
            "Shift+click a trace segment of it for that segment's properties."))
        self._supply = net
        self._render()

    def show_signals(self, names: list[str]) -> None:
        """List several selected signals, to open in SI Lab together."""
        self._offer([], None)
        self._note = f"{len(names)} signals. Click one trace to see its properties."
        self._signals, self._supply = list(names), ""
        self._ask(None, [])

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
            self.show_supply(self.net)       # a supply is only looked at by segment
        else:
            self._ask(self.net, [])

    def refresh(self) -> None:
        """The setup changed: the same trace again from the start."""
        if self.board is None or self.net is None:
            return
        known = set(net_segments(self.board, self.net))
        self.props = self.pair = None
        self._ask(self.net, [s for s in self.segments if s in known])

    def _ask(self, net: str | None, segs: list[SegRef]) -> None:
        old = self.props
        if net != self.net:
            self.props = None
            self._section = None
        pair = (pair_to_view(self.board, net) if self.board is not None and net is not None
                and self.board.net_role(net) == NET_SIGNAL else None)
        if pair != self.pair_nets:
            self.pair_nets, self.pair, self._pair_section = pair, None, None
        self.net, self.segments = net, segs
        if net is not None:
            self._note = ""
            self._signals = []
        self._base = old.base if old is not None and old.net == net else None
        self._wanted, self._pair = net is not None, False
        if self.showing_pair:
            self._wanted = self.pair is None
        self.picked.emit(list(segs))
        self._changed()

    def _changed(self) -> None:
        """What is asked for changed: show it, and work out what it needs."""
        self._ticket += 1
        self.probe.emit(float("nan"), float("nan"))
        self.pairShown.emit(self.partner)
        self._render()
        self._reset_busy()
        self._start()

    @property
    def showing_pair(self) -> bool:
        """Both legs together. Segments picked are always shown on their own."""
        return self._as_pair and self.pair_nets is not None and not self.segments

    @property
    def partner(self) -> str | None:
        """The other leg, while the pair is shown."""
        if not self.showing_pair or self.pair_nets is None:
            return None
        return next(n for n in self.pair_nets if n != self.net)

    def _on_pair_btn(self) -> None:
        self._as_pair = not self.showing_pair
        if self.segments:
            self._ask(self.net, [])              # the pair is of whole traces
            return
        self._note = ""
        self._want()
        self._changed()

    def _want(self) -> None:
        """Ask for what the view needs and doesn't have yet."""
        p = self.props
        if self.showing_pair:
            self._wanted = self.pair is None
        else:
            self._pair = p is not None           # then only the coupled figures can be missing
            self._wanted = p is None or bool(p.base.partner and p.pair is None)

    # --- the background run ---------------------------------------------------------------

    def _start(self) -> None:
        if not self._wanted or self._listing or self.runner.busy or not self.isVisible():
            return
        self._wanted = False
        ticket = self._running = self._ticket
        if self.showing_pair:
            self.runner.start(_pair_job, board=self.board, project=self.project, net=self.net,
                              base=self._base, stopped=lambda: ticket != self._ticket)
            return
        self.runner.start(_job, board=self.board, project=self.project, net=self.net,
                          segs=tuple(self.segments), base=self._base, pair=self._pair,
                          stopped=lambda: ticket != self._ticket)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        self._start()

    @property
    def working(self) -> bool:
        """Figures are being worked out for what is shown, or are due."""
        return self._wanted or (self.runner.busy and self._running == self._ticket)

    def _reset_busy(self) -> None:
        """Progress from the start, for figures that are now due."""
        self.busy_bar.setValue(0)
        self.busy_bar.setFormat("Starting")
        self.busy_text.setText(self._busy_line())
        if not self.working:
            self._late.stop()
            self._show_busy()
        elif self.busy.isHidden():
            self._late.start()
        else:
            self._show_busy()

    def _busy_line(self, step: SolveStep | None = None) -> str:
        pair = self.showing_pair or self._pair
        line = f"<b>Working out the {'pair' if pair else 'trace'}</b>"
        if step is not None and step.steps > 1:
            line += f"<br>Step {step.step} of {step.steps}: {html.escape(step.text)}"
        return line

    def _show_busy(self) -> None:
        working = self.working
        self.busy.setVisible(working)
        # With no figures yet, the line under the title would only say the same.
        self.sub.setVisible(not working or self._shown is not None)

    @property
    def _shown(self) -> TraceProps | PairView | None:
        """The figures of just what is asked for, once there."""
        if self.showing_pair:
            return self.pair
        p = self.props
        return p if p is not None and p.segments == tuple(self.segments) else None

    def _on_progress(self, step: SolveStep) -> None:
        if self._running != self._ticket:
            return
        done = round(step.share * self.busy_bar.maximum())
        if done < self.busy_bar.value():
            return                               # more to solve than was known: never back
        self.busy_bar.setFormat(f"Solving {step.done} / {step.total}" if step.total else "Solving")
        self.busy_text.setText(self._busy_line(step))
        self.busy_bar.setValue(done)

    def _on_done(self, res: TraceProps | PairView | None) -> None:
        if self._running != self._ticket:
            return
        if self.showing_pair:
            assert not isinstance(res, TraceProps)
            self.pair = res
            if res is None:                      # no trace of it outside its pads
                self.pair_nets = None
                self._want()
                self.pairShown.emit(None)
            self._render()
            return
        assert not isinstance(res, PairView)
        self.props = res
        if res is None:
            self._note = "This net has no trace: it is joined by pads or poured copper only."
        else:
            self._base = res.base
            if res.base.partner and res.pair is None:
                self._wanted = self._pair = True      # now the pair's figures
                self._reset_busy()
        self._render()

    def _on_failed(self, msg: str) -> None:
        if self._running == self._ticket:
            self._note = f"The properties could not be worked out: {msg}"
            if not self.showing_pair:
                self.props = None
            self._render()

    def _on_finished(self) -> None:
        self._start()
        if not self.working:
            self._reset_busy()

    def wait(self, timeout_s: float = 120.0) -> bool:
        """Block (processing events) until nothing more is due. For tests."""
        while self.runner.busy or (self._wanted and self.isVisible() and not self._listing):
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
        self._render_selected()
        self._show_page()

    def _render_selected(self) -> None:
        paired = self.showing_pair
        self.signals_body.setVisible(bool(self._signals))
        self.signals_body.setText("<br>".join(html.escape(n) for n in self._signals))
        self.names_area.setMaximumHeight(self.signals_body.sizeHint().height() + 2)
        self.pair_btn.setVisible(self.pair_nets is not None)
        self.pair_btn.setText("View single" if paired else "View differential pair")
        both = " and ".join(self.pair_nets or ())
        self.pair_btn.setToolTip(plain(
            "Show this leg of the pair on its own" if paired
            else f"Show the figures of {both} together, as a differential pair"))
        if paired:
            self._render_pair()
            return
        p, net = self.props, self.net
        fresh = p is not None and p.segments == tuple(self.segments)
        named = net or self._supply
        self.title.setText(f"<b>{html.escape(named)}</b>" if named else
                           "<b>Multiple traces selected</b>" if self._signals else
                           "<b>No net</b>")
        self.title.setToolTip(plain(named))
        self.whatif_btn.setVisible(bool(net or self._signals))
        for b in (self.imp_btn, self.copy_btn):
            b.setVisible(net is not None)
            b.setEnabled(p is not None)
        self.whole_btn.setVisible(bool(self.segments))
        if net is None:
            self.sub.setText(plain(self._note))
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
        for w in (self.imp_body, self.section_title, self.section_body, self.body):
            w.setVisible(p is not None)
        self.section_box.setVisible(False)
        self.sides_row.setVisible(p is not None)
        if p is not None:
            self._show_sides(p, fresh)
            groups = property_groups(p)
            self.imp_body.setText(self._table(groups[:1], dim=not fresh))
            self.body.setText(self._table(groups[1:], not fresh, self._ref_marks(p.refs, p.beside))
                              + self._remarks(p))
            self._show_section(p, dim=not fresh)
        self._draw_profile(p)

    def _render_pair(self) -> None:
        v, nets = self.pair, self.pair_nets
        assert nets is not None
        both = " / ".join(nets)
        self.title.setText(f"<b>{html.escape(both)}</b>")
        self.title.setToolTip(plain(both))
        self.whatif_btn.setVisible(True)
        for b in (self.imp_btn, self.copy_btn):
            b.setVisible(True)
            b.setEnabled(v is not None)
        self.whole_btn.setVisible(False)
        if v is None:
            self.sub.setText(plain(self._note or "Working out the pair's figures…"))
        else:
            where = ", ".join(dict.fromkeys(s.layer for s in v.sections))
            w = [s.width_mm for s in v.sections]
            width = f"{min(w):.3g}" + (f" to {max(w):.3g}" if max(w) > min(w) else "")
            self.sub.setText(plain(f"Differential pair {v.name}, both legs. {width} mm wide on "
                                   f"{where}."))
        for x in (self.imp_body, self.section_title, self.section_body, self.body):
            x.setVisible(v is not None)
        self.section_box.setVisible(False)
        self.sides_row.hide()                    # a pair is solved without such copper
        if v is not None:
            groups = pair_groups(v)
            self.imp_body.setText(self._table(groups[:1], False))
            self.body.setText(self._table(groups[1:], False, self._ref_marks(v.refs))
                              + self._pair_remarks(v))
            self._show_pair_section(v)
        self._draw_pair_profile(v)

    @staticmethod
    def _text() -> QLabel:
        w = QLabel()
        w.setWordWrap(True)
        w.setTextFormat(Qt.TextFormat.RichText)
        w.setAlignment(Qt.AlignmentFlag.AlignTop)
        w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return w

    def _show_section(self, p: TraceProps, dim: bool = False) -> None:
        """One section's figures per unit length, and the box to pick it in
        when there are several."""
        offered = choices(p)
        s = self._chosen(p)
        group = section_group(p, s)
        if p.base.path is not None and not section_spans(p, s):
            group.rows.append(("In the graph", "no, it is on a branch", ""))
        self._show_one([section_name(p, x) for x in offered], offered.index(s), group,
                       f"{s.width_mm:.3g} mm on {s.layer}", dim)
        self.section_box.setToolTip(
            "Which part of the trace these figures are of. The one most of it is routed at "
            "comes first, then its other widths and layers, then its pads. The graph marks it "
            "in yellow")

    def _show_sides(self, p: TraceProps, fresh: bool) -> None:
        """The switch for the copper beside the trace, and the way to its
        clearance, for the section chosen."""
        known = self.board is not None and bool(self.board.copper_shapes)
        on, s = side_copper_on(self.project), self._chosen(p)
        with QSignalBlocker(self.sides_check):
            self.sides_check.setChecked(on)
        self.sides_check.setEnabled(known and self.project is not None)
        # With it off, whether there is any is only known once it is asked for.
        why = ("The board's copper shapes are not loaded" if not known else
               "Not for the stretch inside a pad" if s.pad else
               "No ground or supply copper close beside this section on its own layer"
               if on and not s.parts else "")
        self.clearance_btn.setEnabled(fresh and not why)
        self.clearance_btn.setToolTip(plain(
            why or "Show this section's impedance against the clearance kept to the copper poured "
                   "beside it, to choose the clearance rule in your PCB tool"))

    def _on_clearance(self) -> None:
        p = self.props
        if p is None or self.board is None:
            return
        s, t = self._chosen(p), p.target
        band = (*t.window, "Target") if t is not None and not t.diff else None
        picked = {(r.layer_id, r.run, r.index) for r in p.segments} or None
        ClearanceDialog(self.board, p.net, s.layer_id, s.width_mm, picked, band, self).exec()

    def _chosen(self, p: TraceProps) -> Section:
        """The section picked in the box: the first until one is."""
        offered = choices(p)
        return next((s for s in offered if s.key == self._section), offered[0])

    def _marks(self, p: TraceProps) -> list[tuple[float, float]]:
        """What the graph marks: nothing when there is only one section."""
        return section_spans(p, self._chosen(p)) if len(choices(p)) > 1 else []

    def _show_pair_section(self, v: PairView) -> None:
        """:meth:`_show_section`, of a pair."""
        s = self._chosen_of_pair(v)
        group = pair_section_group(s)
        if v.legs[0].path is not None and not s.on_path:
            group.rows.append(("In the graph", f"no, not on {v.nets[0]}'s path", ""))
        self._show_one([pair_section_name(x) for x in v.sections], v.sections.index(s), group,
                       f"{s.width_mm:.3g} mm on {s.layer}, {_gap(s)}")
        self.section_box.setToolTip(
            "Which part of the pair these figures are of, by width, layer and the gap "
            "between the legs. The one most of it is routed at comes first. The graph marks it "
            "in yellow")

    def _chosen_of_pair(self, v: PairView) -> PairStretch:
        return next((s for s in v.sections if s.key == self._pair_section), v.sections[0])

    def _pair_marks(self, v: PairView) -> list[tuple[float, float]]:
        return _joined(list(self._chosen_of_pair(v).on_path)) if len(v.sections) > 1 else []

    def _show_one(self, names: list[str], at: int, group: Group, only: str,
                  dim: bool = False) -> None:
        """Section *at* of those *names* offers; *only* says which when there
        is no other."""
        self.section_box.clear()
        self.section_box.addItems(names)
        self.section_box.setCurrentIndex(at)
        several = len(names) > 1
        self.section_box.setVisible(several)
        self.section_title.setText("<b>" + html.escape(
            group.title + (" of this section" if several else f", {only}")) + "</b>")
        self.section_body.setText(self._table([Group("", group.rows)], dim))

    def _ref_marks(self, refs: list[RefCover], beside: Sequence[SideCover] = ()
                   ) -> dict[Row, str]:
        """The symbol for each reference copper row, a link to its tip."""
        tips = reference_tips(refs, beside)
        self._tips = list(tips.values())
        t, dpr = _T(), self.devicePixelRatioF()
        return {row: f"<a href='tip:{i}'>"
                     + _mark(bool(row[2]), status_colour(WARN) if row[2] else t["fg_dim"], dpr)
                     + "</a>" for i, row in enumerate(tips)}

    def _on_mark(self, link: str) -> None:
        """The cursor came onto a symbol, or left it (no link)."""
        i = link.removeprefix("tip:")
        if not i.isdecimal() or int(i) >= len(self._tips):
            QToolTip.hideText()
            return
        # Up for as long as the cursor is there.
        QToolTip.showText(QCursor.pos(), self._tips[int(i)], self.body, self.body.rect(), 600_000)

    @staticmethod
    def _table(groups: list[Group], dim: bool, marks: dict[Row, str] | None = None) -> str:
        t = _T()
        esc = html.escape
        fg, soft = (t["fg_dim"], t["fg_dim"]) if dim else (t["fg_strong"], t["fg_dim"])
        out = ["<table width='100%' cellspacing='0' cellpadding='2'>"]
        for title, rows, note in groups:
            if title:
                out.append("<tr><td colspan='2' style='padding-top:9px; padding-bottom:2px;'>"
                           f"<b>{esc(title)}</b>"
                           + (f"<br><span style='color:{soft};'>{esc(note)}</span>" if note else "")
                           + "</td></tr>")
            for row in rows:
                label, value, verdict = row
                colour = status_colour(verdict) if verdict and not dim else fg
                after = (marks or {}).get(row, "")
                mark = STATUS_GLYPH[verdict] + " " if verdict and not after else ""
                name = esc(label).replace(" ", "&nbsp;")
                out.append(f"<tr><td width='42%' style='color:{soft};'>{name}</td>"
                           f"<td style='color:{colour};'>{esc(mark + value)}"
                           + (f"&nbsp;&nbsp;{after}" if after else "") + "</td></tr>")
        return "".join([*out, "</table>"])

    @staticmethod
    def _remarks(p: TraceProps) -> str:
        """What to bear in mind about the figures."""
        said = []
        if any(r.share is not None and r.share < REF_OK for r in p.refs):
            said.append("Where the trace has no plane under it its real impedance is higher "
                        "than shown.")
        known = all(r.share is not None for r in p.refs)
        said += [*p.notes, SOLVED if p.sides_counted else SOLVED_ALONE.format(
            why=" (off on the Simulation tab)" if known else "")]
        return _paragraphs(said)

    @staticmethod
    def _pair_remarks(v: PairView) -> str:
        said = []
        if any(r.share is not None and r.share < REF_OK for r in v.refs):
            said.append("Where the pair has no plane under it its real impedance is higher "
                        "than shown.")
        said += [*v.notes,
                 "A single-ended target, the largest Z₀ step, the figures of one pad and picked "
                 "segments do not apply to a pair: View single has them.",
                 "Zdiff is taken stretch by stretch, as the board's impedance colours are. The "
                 "Impedance tab judges the pair on its average, and its path plot takes the legs "
                 "as fully apart where they aren't parallel.",
                 "Vias and pads are taken as uncoupled.", SOLVED_ALONE.format(why=" for a pair")]
        return _paragraphs(said)

    def _draw_pair_profile(self, v: PairView | None) -> None:
        """Zdiff from one end to the other, along the positive leg."""
        path = v.legs[0].path if v is not None else None
        parts = v.profile if v is not None else []
        self.plot.setVisible(path is not None and bool(parts))
        if v is None or path is None or not parts:
            return
        a, b, z, z_end = (np.array(c) for c in zip(*parts, strict=True))
        t = v.target
        vias = [s for s in path.sections if s.kind == "via"]
        self.plot.set_traces(
            f"{path.tx} → {path.rx}, along {v.nets[0]}",
            [Trace("Zdiff", a, z, ends=b, y_ends=z_end, emphasis=True)],
            x_label=f"Distance from {path.tx}", x_unit="mm", y_label="Zdiff", unit="Ω",
            route=_pair_route(path, parts, t.window if t is not None else None),
            band=(*t.window, f"{t.z_ohm:g} Ω ± {t.tol_pct:g}%") if t is not None else None,
            vertical=[((s.start_mm + s.end_mm) / 2, f"Via {i}") for i, s in enumerate(vias, 1)],
            xlim=(0.0, max(path.length_mm, 1e-3)), highlight=self._pair_marks(v))

    def _draw_profile(self, p: TraceProps | None) -> None:
        """Z₀ from one end to the other, also where it is the same all the
        way."""
        path = p.base.path if p is not None else None
        lines = [s for s in path.sections if s.kind != "via"] if path is not None else []
        self.plot.setVisible(bool(lines))
        if p is None or path is None or not lines:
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
            xlim=(0.0, max(path.length_mm, 1e-3)), highlight=self._marks(p))

    # --- the user --------------------------------------------------------------------------

    def _on_probe(self, x: float) -> None:
        if self.showing_pair:
            path = self.pair.legs[0].path if self.pair is not None else None
        else:
            path = self.props.base.path if self.props is not None else None
        at = path.point_at(x) if path is not None else None
        if at is not None:
            self.probe.emit(at[0], at[1])

    def _on_probe_left(self) -> None:
        self.probe.emit(float("nan"), float("nan"))

    def _on_net_box(self, index: int) -> None:
        self._ask(self.net_box.itemData(index), [])

    def _on_section_box(self, index: int) -> None:
        if self.showing_pair:
            if self.pair is not None:
                self._pair_section = self.pair.sections[index].key
                self._show_pair_section(self.pair)
                self.plot.set_highlight(self._pair_marks(self.pair))
        elif self.props is not None:
            self._section = choices(self.props)[index].key
            self._show_section(self.props)
            self.plot.set_highlight(self._marks(self.props))

    def _on_open_impedance(self) -> None:
        if self.net is not None:
            self.openImpedance.emit(self.net)

    def _on_copy(self) -> None:
        if self.showing_pair:
            if self.pair is not None:
                QApplication.clipboard().setText(pair_as_text(self.pair))
                self.notify("Differential pair properties copied.")
        elif self.props is not None:
            QApplication.clipboard().setText(as_text(self.props))
            self.notify("Trace properties copied.")
