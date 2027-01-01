"""An SI Lab run as a PDF report.

One document per run: a summary (pass / fail per receiver, the worst
margin), the schematic (when an image of it is given - the window renders
its scene; the command line draws one offscreen), the setup (engine,
corners, stimulus, sweeps), every block with its parameters, the lines as
computed, the results table, each receiver's waveforms (every run
overlaid) and its eye at the worst run, and the notes. Written with
reportlab, as board mode's report is.
"""
from __future__ import annotations

import datetime as _dt
import io
from html import escape as esc
from pathlib import Path

import numpy as np

from fysa.atomic_write import write_text
from fysa.prelayout.metrics import ReceiverMetrics
from fysa.prelayout.run import RunResult
from fysa.prelayout.topology import (
    BLOCK_LABELS,
    CORNER_LABELS,
    ENGINE_LABELS,
    Block,
    Topology,
    default_params,
    param_specs,
)


def block_summary(b: Block, res: RunResult | None = None) -> str:
    """One line about a block (the schematic's label under it)."""
    if res is not None and res.cases and b.id in res.cases[0].lines:
        return res.cases[0].lines[b.id]
    t = b.type
    if t in ("driver", "receiver"):
        if b.p("source") == "ibis":
            name = b.p("ibis_model") or "(choose a model)"
            rail = f", on {b.p('rail')}" if t == "driver" and str(b.p("rail")).strip() else ""
            return (f"IBIS {name}" + ("" if t == "receiver" or b.p("enabled") else ", idle")
                    + rail)
        if t == "driver":
            if b.is_diff:
                return (f"{b.p('vod_v'):g} V o/c, {b.p('r_out_ohm'):g} Ω/leg, "
                        f"{b.p('rise_ps'):g} ps")
            return f"{b.p('v_high_v'):g} V, {b.p('r_out_ohm'):g} Ω, {b.p('rise_ps'):g} ps"
        txt = f"{b.p('c_in_pf'):g} pF"
        if b.is_diff and float(b.p("r_diff_ohm")) > 0:
            txt += f", {b.p('r_diff_ohm'):g} Ω across"
        return txt
    if t == "tline":
        d = b.p("definition")
        if d == "simple":
            z = f"Zdiff {b.p('zdiff_ohm'):g} Ω" if b.is_diff else f"Z0 {b.p('z0_ohm'):g} Ω"
            return f"{z}, {b.p('length_mm'):g} mm"
        if d == "touchstone":
            return Path(str(b.p("sparam_file"))).name or "(choose a file)"
        return f"{d}, {b.p('length_mm'):g} mm"
    if t == "via":
        size = f"Z0 {b.p('z0_ohm'):g} Ω" if b.p("definition") == "impedance" \
            else f"{b.p('drill_mm'):g} mm hole"
        stub = max(float(b.p("stub_a_mm")), float(b.p("stub_b_mm")))
        return f"{size}, {b.p('length_mm'):g} mm" + (f", {stub:g} mm stub" if stub > 0 else "")
    if t == "coupled":
        if b.p("definition") == "simple":
            return (f"{int(b.p('n_lines'))} x {b.p('z0_ohm'):g} Ω, Kb {b.p('next_pct'):g} %, "
                    f"{b.p('length_mm'):g} mm")
        return f"{int(b.p('n_lines'))} lines, {b.p('definition')}, {b.p('length_mm'):g} mm"
    if t == "resistor":
        return f"{b.p('r_ohm'):g} Ω"
    if t == "capacitor":
        return f"{b.p('c_pf'):g} pF"
    if t == "inductor":
        return f"{b.p('l_nh'):g} nH"
    if t == "termination":
        return f"{b.p('r_ohm'):g} Ω"
    if t == "nport":
        return Path(str(b.p("sparam_file"))).name or "(choose a file)"
    if t == "pdn":
        name = Path(str(b.p("pdn_file"))).name or "(choose a file)"
        return f"{b.p('voltage_v'):g} V, {name}"
    if t == "rail":
        if group := b.p("pdn_group"):
            return f"{group} port {b.p('pdn_port')}"
        text = f"L {b.p('l_vdd_nh'):g} / {b.p('l_vss_nh'):g} nH"
        if float(b.p("c_decap_nf")) > 0:
            text += f", C {b.p('c_decap_nf'):g} nF"
        if b.p("pdn_file"):
            text += f", {Path(str(b.p('pdn_file'))).name}"
        return text
    return ""


def _stimulus_text(topo: Topology) -> str:
    st = topo.stimulus()
    k = st["kind"]
    if k == "prbs":
        return (f"PRBS{int(st['prbs_order'])} at {float(st['bit_rate_mbps']):g} Mb/s, "
                f"{int(st['n_bits'])} bits")
    if k == "clock":
        return f"Clock {float(st['clock_mhz']):g} MHz"
    if k == "pattern":
        return f"Pattern {st['pattern']} at {float(st['bit_rate_mbps']):g} Mb/s"
    w = float(st["window_ns"])
    return f"Step ({'automatic window' if w <= 0 else f'{w:g} ns window'})"


def _params_text(b: Block) -> str:
    params = {**default_params(b.type), **b.params}
    out = []
    for p in param_specs(b.type):
        if not p.applies(params):
            continue
        if p.key == "vin_allow_ps" and b.p("vin_min_v") is None and b.p("vin_max_v") is None:
            continue
        v = b.p(p.key)
        if p.kind == "file" and v:
            v = Path(str(v)).name
        if v in ("", None):
            continue
        val = f"{v:g}" if isinstance(v, float) else str(v)
        out.append(f"{p.label} {val}{(' ' + p.unit) if p.unit and p.kind in ('float', 'int') else ''}")
    return "; ".join(out)


def _figure_png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight")
    return buf.getvalue()


def waveform_figures(res: RunResult) -> list[tuple[str, bytes]]:
    """Group large sweeps so each receiver and its full key fit on a report page."""
    import matplotlib
    matplotlib.use("Agg", force=False)
    from matplotlib.figure import Figure
    from fysa.plot_style import print_style
    probes: list[tuple[str, str, float, float]] = []
    for cr in res.cases:
        for m in cr.metrics:
            if m.probe and m.probe not in [p[0] for p in probes]:
                probes.append((m.probe, m.block, m.vinh, m.vinl))
    out = []
    for label, block, vinh, vinl in probes:
        runs = [cr for cr in res.cases if not cr.error and label in cr.probes]
        page_size = 16
        for start in range(0, len(runs), page_size):
            group = runs[start:start + page_size]
            fig = Figure(figsize=(9, 3.2), layout="constrained")
            ax = fig.add_subplot(1, 1, 1)
            for cr in group:
                ax.plot(cr.t * 1e9, cr.probes[label].v, label=cr.case.label)
            for y in {vinh, vinl}:
                if np.isfinite(y):
                    ax.axhline(y, color="#c77700", lw=0.8, ls="--")
            # Absolute ratings belong only on the external single-ended pin plot.
            limits = {v for cr in group for m in cr.metrics
                      if not m.diff and f"{m.block}.in" == label
                      for v in (m.vin_min_v, m.vin_max_v) if v is not None}
            for y in sorted(limits):
                ax.axhline(y, color="#bc2031", lw=1, ls="--")
            ax.set_xlabel("Time (ns)")
            ax.set_ylabel("V (Vp - Vn)" if any(cr.probes[label].diff for cr in group) else "V")
            title = f"{block} ({label})"
            if len(runs) > page_size:
                title += f" · Runs {start + 1}–{start + len(group)} of {len(runs)}"
            ax.set_title(title)
            print_style(ax)
            out.append((label, _figure_png(fig)))
    return out


def _cell(row: dict, column: str) -> str:
    """A results cell, the receiver with its board net."""
    text = row.get(column, "")
    return f"{text} {row['Net']}" if column == "Receiver" and row.get("Net") else text


#: The supply rail table's columns (keys of :meth:`RunResult.rows`).
RAIL_COLUMNS = ["Case", "Receiver", "Result", "Supply droop mV", "Ground bounce mV",
                "Rail limit mV", "Quiet output noise p-p mV", "Edge delay vs ideal rails ps",
                "Notes"]
RAIL_HEADS = {"Receiver": "Rail"}


def rail_figures(res: RunResult) -> list[tuple[str, bytes]]:
    """Each supply rail block's power and ground node over every run."""
    import matplotlib
    matplotlib.use("Agg", force=False)
    from matplotlib.figure import Figure
    from fysa.plot_style import print_style
    blocks = list(dict.fromkeys(r.block for cr in res.cases for r in cr.rails))
    out = []
    for block in blocks:
        runs = [cr for cr in res.cases if not cr.error
                and any(r.block == block for r in cr.rails)][:16]
        fig = Figure(figsize=(9, 4.2), layout="constrained")
        for row, (pin, name) in enumerate((("vdd", "Supply"), ("vss", "Ground"))):
            ax = fig.add_subplot(2, 1, row + 1)
            for cr in runs:
                pr = cr.probes.get(f"{block}.{pin}")
                rail = next(r for r in cr.rails if r.block == block)
                if pr is None:
                    continue
                ref = rail.v_supply if pin == "vdd" else rail.v_ground
                ax.plot(cr.t * 1e9, (pr.v - ref) * 1e3, label=cr.case.label)
                if rail.limit_v > 0:
                    for y in (rail.limit_v, -rail.limit_v):
                        ax.axhline(y * 1e3, color="#bc2031", lw=1, ls="--")
            ax.set_ylabel(f"{name} noise (mV)")
            if row == 0:
                ax.set_title(f"{block}: supply and ground nodes against their supply values")
            else:
                ax.set_xlabel("Time (ns)")
            print_style(ax)
        out.append((block, _figure_png(fig)))
    return out


def mask_lines(res: RunResult) -> list[str]:
    """What the report says of the eye mask: where it is from, then each eye."""
    found = res.masks()
    if not found:
        return []
    first = found[0][1].mask
    assert first is not None
    out = [f"{first.mask.label}. {first.mask.source()}"]
    for cr, m in found:
        if m.mask is not None:
            who = m.block + (f", {cr.case.label}" if len(res.cases) > 1 else "")
            out.append(f"{who}: {m.mask.verdict()} {m.mask.details()}".strip())
    return out


def eye_figures(res: RunResult) -> list[tuple[str, bytes]]:
    """Each receiver's eye at its worst run (data patterns only)."""
    if res.kind == "step":
        return []
    from matplotlib.figure import Figure
    from fysa.plot_style import draw_eye, draw_mask, print_style
    from fysa.prelayout.run import eye_of
    worst: dict[str, tuple[tuple[bool, float], int, ReceiverMetrics]] = {}
    for ci, cr in enumerate(res.cases):
        for m in cr.metrics:
            if not m.probe or cr.error:
                continue
            w = m.worst_margin_v if np.isfinite(m.worst_margin_v) else np.inf
            if m.mask is not None and m.mask.judged:
                w = m.mask.margin_pct
            key = (m.mask is None or m.mask.status != "FAIL", w)
            if m.probe not in worst or key < worst[m.probe][0]:
                worst[m.probe] = (key, ci, m)
    out = []
    for label, (_w, ci, m) in worst.items():
        cr = res.cases[ci]
        try:
            ed = eye_of(res, cr, label, max_traces=300)
        except ValueError:
            continue
        if ed is None:
            continue
        fig = Figure(figsize=(4.6, 3.2), layout="constrained")
        ax = fig.add_subplot(1, 1, 1)
        draw_eye(ax, ed, (m.vinh, m.vinl))
        if m.mask is not None:
            draw_mask(ax, m.mask)
        ax.set_xlabel("UI")
        ax.set_ylabel("V")
        title = f"{m.block} - {cr.case.label}"
        if m.mask is not None:
            title += f"\n{m.mask.mask.label}: {m.mask.margin_text}"
        ax.set_title(title, fontsize=8)
        print_style(ax, eye=True)
        out.append((label, _figure_png(fig)))
    return out


def write_pdf(topo: Topology, res: RunResult, path: str | Path, *,
              schematic_png: bytes | None = None) -> Path:
    """Write the report (see the module docstring); returns the path."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Image,
        KeepTogether,
        LongTable,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from fysa import __version__
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.5, leading=11)
    cell = ParagraphStyle("c", parent=body, fontSize=7, leading=8.5)
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=17, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12, spaceBefore=8)
    muted = ParagraphStyle("m", parent=body, textColor=colors.HexColor("#5f6670"))
    width = A4[0] - 30 * mm

    def table(head: list[str], rows: list[list[str]], widths=None, status_col=None):
        data = [[Paragraph(f"<b>{esc(h)}</b>", cell) for h in head]]
        data += [[Paragraph(esc(str(v)), cell) for v in r] for r in rows]
        t = LongTable(data, colWidths=widths, repeatRows=1)
        style = [("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
                 ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#dde1e6")),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
        if status_col is not None:
            for i, r in enumerate(rows, start=1):
                v = r[status_col]
                bg = {"pass": "#e7f5ec", "FAIL": "#fdecea", "error": "#fdecea"}.get(v)
                if bg:
                    style.append(("BACKGROUND", (status_col, i), (status_col, i),
                                  colors.HexColor(bg)))
        t.setStyle(TableStyle(style))
        return t

    def image(png: bytes, w: float):
        from reportlab.lib.utils import ImageReader
        ir = ImageReader(io.BytesIO(png))
        iw, ih = ir.getSize()
        return Image(io.BytesIO(png), width=w, height=w * ih / iw)

    story: list = []
    story.append(Paragraph(f"SI Lab report: {esc(topo.name)}", h1))
    story.append(Paragraph(
        f"FYSA {esc(__version__)} &middot; {_dt.datetime.now():%Y-%m-%d %H:%M} &middot; "
        f"{esc(str(topo.path) if topo.path else 'unsaved topology')}", muted))
    rows = res.rows()
    n_fail = sum(1 for r in rows if r.get("Result") in ("FAIL", "error"))
    n_pass = sum(1 for r in rows if r.get("Result") == "pass")
    verdict = "FAIL" if n_fail else ("PASS" if n_pass else "NOT CHECKED")
    colour = {"FAIL": "#b3261e", "PASS": "#1e6b3a"}.get(verdict, "#5f6670")
    margins = [float(r["Worst margin mV"]) for r in rows if r.get("Worst margin mV")]
    worst = f"; worst margin {min(margins):.1f} mV" if margins else ""
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"<font color='{colour}'><b>{verdict}</b></font> - {len(res.cases)} run(s), "
        f"{n_pass} receiver result(s) pass, {n_fail} fail{worst}. "
        f"{esc(ENGINE_LABELS.get(res.engine, res.engine))} engine, {res.elapsed_s:.2f} s.",
        body))
    if topo.notes:
        for line in topo.notes.splitlines():
            story.append(Paragraph(esc(line), muted))
    if schematic_png:
        story.append(Paragraph("Schematic", h2))
        story.append(image(schematic_png, width))
    story.append(Paragraph("Setup", h2))
    corner = str(topo.setting("corner"))
    setup = [["Engine", ENGINE_LABELS.get(res.engine, res.engine)],
             ["Corner", CORNER_LABELS.get(corner, corner)],
             ["Stimulus", _stimulus_text(topo)]]
    for s in topo.sweeps:
        setup.append([f"Sweep {s.target}", ", ".join(f"{v:g}" for v in s.values)])
    t = Table([[Paragraph(f"<b>{esc(a)}</b>", cell), Paragraph(esc(b), cell)]
               for a, b in setup], colWidths=[35 * mm, width - 35 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(t)
    story.append(Paragraph("Blocks", h2))
    story.append(table(["Block", "Type", "Parameters"],
                       [[b.id, BLOCK_LABELS.get(b.type, b.type), _params_text(b)]
                        for b in topo.blocks],
                       [22 * mm, 28 * mm, width - 50 * mm]))
    lines = {}
    for cr in res.cases:
        for k, v in cr.lines.items():
            lines.setdefault(k, v)
    if lines:
        story.append(Paragraph("Lines as computed", h2))
        story.append(table(["Block", "Line"], [[k, v] for k, v in lines.items()],
                           [22 * mm, width - 22 * mm]))
    story.append(Paragraph("Results", h2))
    cols = ["Case", "Receiver", "Result", "Worst margin mV", "Eye height mV", "Eye width UI",
            "Overshoot mV", "Undershoot mV", "Flight ps", "Rise 20-80 ps", "Noise p-p mV"]
    if res.masks():
        cols.insert(6, "Eye mask")
    story.append(table(cols, [[_cell(r, c) for c in cols] for r in rows
                              if "Rail noise mV" not in r], status_col=2))
    rail_rows = [[r.get(c, "") for c in RAIL_COLUMNS] for r in rows if "Rail noise mV" in r]
    if rail_rows:
        story.append(Paragraph("Supply rails", h2))
        story.append(table([RAIL_HEADS.get(c, c) for c in RAIL_COLUMNS], rail_rows,
                           status_col=2))
    figs = waveform_figures(res) + rail_figures(res)
    if figs:
        story.append(Paragraph("Waveforms", h2))
        for _label, png in figs:
            story.append(KeepTogether([image(png, width), Spacer(1, 3)]))
    eyes = eye_figures(res)
    if eyes:
        story.append(Paragraph("Eyes (each receiver at its worst run)", h2))
        cells = [image(png, width / 2 - 3 * mm) for _l, png in eyes]
        grid = [cells[i:i + 2] + ([""] if len(cells[i:i + 2]) == 1 else [])
                for i in range(0, len(cells), 2)]
        story.append(Table(grid, colWidths=[width / 2, width / 2]))
    mask = mask_lines(res)
    if mask:
        story.append(Paragraph("Eye mask", h2))
        story += [Paragraph(esc(line), body) for line in mask]
    notes = list(res.notes)
    for cr in res.cases:
        if cr.error:
            notes.append(f"{cr.case.label}: {cr.error}")
    if notes:
        story.append(Paragraph("Notes", h2))
        for n in notes:
            story.append(Paragraph(esc(n), body))
    story.append(Spacer(1, 6))
    story.append(Paragraph("FYSA is a design-aid tool. Treat its results as guidance and "
                           "validate against measurement.", muted))
    out = Path(path)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"SI Lab report: {topo.name}", author="FYSA")
    doc.build(story)
    return out


_CSS = """
body { font-family: Segoe UI, Helvetica, Arial, sans-serif; margin: 24px auto;
       max-width: 1100px; color: #1d1d1d; font-size: 14px; }
h1 { font-size: 24px; margin-bottom: 2px; } h2 { font-size: 18px; margin-top: 26px; }
.muted { color: #5f6670; } .pass { color: #1e6b3a; } .fail { color: #b3261e; }
table { border-collapse: collapse; margin: 6px 0; font-size: 12px; }
th { text-align: left; border-bottom: 1.5px solid #222; padding: 3px 6px; }
td { border-bottom: 1px solid #dde1e6; padding: 3px 6px; vertical-align: top; }
td.pass { background: #e7f5ec; } td.fail { background: #fdecea; }
img { max-width: 100%; } .eyes img { width: 49%; }
"""


def write_html(topo: Topology, res: RunResult, path: str | Path, *,
               schematic_png: bytes | None = None) -> Path:
    """The report of :func:`write_pdf` as one self-contained HTML file
    (images embedded)."""
    import base64

    from fysa import __version__

    def img(png: bytes, alt: str) -> str:
        data = base64.b64encode(png).decode()
        return f'<img alt="{esc(alt)}" src="data:image/png;base64,{data}">'

    def table(head: list[str], rows: list[list[str]], status_col: int | None = None) -> str:
        out = ["<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in head) + "</tr>"]
        classes = {"pass": ' class="pass"', "FAIL": ' class="fail"', "error": ' class="fail"'}
        for r in rows:
            cells = []
            for i, v in enumerate(r):
                cls = classes.get(str(v), "") if i == status_col else ""
                cells.append(f"<td{cls}>{esc(str(v))}</td>")
            out.append("<tr>" + "".join(cells) + "</tr>")
        return "\n".join(out) + "</table>"

    rows = res.rows()
    n_fail = sum(1 for r in rows if r.get("Result") in ("FAIL", "error"))
    n_pass = sum(1 for r in rows if r.get("Result") == "pass")
    verdict = "FAIL" if n_fail else ("PASS" if n_pass else "NOT CHECKED")
    margins = [float(r["Worst margin mV"]) for r in rows if r.get("Worst margin mV")]
    worst = f"; worst margin {min(margins):.1f} mV" if margins else ""
    corner = str(topo.setting("corner"))
    where = str(topo.path) if topo.path else "unsaved topology"
    cls = "fail" if n_fail else "pass"
    parts = [
        '<!doctype html><html><head><meta charset="utf-8">',
        f"<title>SI Lab report: {esc(topo.name)}</title><style>{_CSS}</style></head><body>",
        f"<h1>SI Lab report: {esc(topo.name)}</h1>",
        f'<p class="muted">FYSA {esc(__version__)} &middot; '
        f"{_dt.datetime.now():%Y-%m-%d %H:%M} &middot; {esc(where)}</p>",
        f'<p><b class="{cls}">{verdict}</b> - {len(res.cases)} run(s), {n_pass} receiver '
        f"result(s) pass, {n_fail} fail{worst}. "
        f"{esc(ENGINE_LABELS.get(res.engine, res.engine))} engine, {res.elapsed_s:.2f} s.</p>"]
    if topo.notes:
        parts.extend(f'<p class="muted">{esc(line)}</p>' for line in topo.notes.splitlines())
    if schematic_png:
        parts += ["<h2>Schematic</h2>", img(schematic_png, "schematic")]
    setup = [["Engine", ENGINE_LABELS.get(res.engine, res.engine)],
             ["Corner", CORNER_LABELS.get(corner, corner)],
             ["Stimulus", _stimulus_text(topo)]]
    setup += [[f"Sweep {s.target}", ", ".join(f"{v:g}" for v in s.values)]
              for s in topo.sweeps]
    parts += ["<h2>Setup</h2>", table(["", ""], setup)]
    parts += ["<h2>Blocks</h2>",
              table(["Block", "Type", "Parameters"],
                    [[b.id, BLOCK_LABELS.get(b.type, b.type), _params_text(b)]
                     for b in topo.blocks])]
    lines: dict[str, str] = {}
    for cr in res.cases:
        for k, v in cr.lines.items():
            lines.setdefault(k, v)
    if lines:
        parts += ["<h2>Lines as computed</h2>",
                  table(["Block", "Line"], [[k, v] for k, v in lines.items()])]
    cols = ["Case", "Receiver", "Result", "Worst margin mV", "Eye height mV", "Eye width UI",
            "Overshoot mV", "Undershoot mV", "Flight ps", "Rise 20-80 ps", "Noise p-p mV",
            "Notes"]
    if res.masks():
        cols.insert(6, "Eye mask")
    parts += ["<h2>Results</h2>",
              table(cols, [[_cell(r, c) for c in cols] for r in rows
                           if "Rail noise mV" not in r], status_col=2)]
    rail_rows = [[r.get(c, "") for c in RAIL_COLUMNS] for r in rows if "Rail noise mV" in r]
    if rail_rows:
        parts += ["<h2>Supply rails</h2>",
                  table([RAIL_HEADS.get(c, c) for c in RAIL_COLUMNS], rail_rows, status_col=2)]
    figs = waveform_figures(res) + rail_figures(res)
    if figs:
        parts.append("<h2>Waveforms</h2>")
        parts += [img(png, label) for label, png in figs]
    eyes = eye_figures(res)
    if eyes:
        parts.append('<h2>Eyes (each receiver at its worst run)</h2><div class="eyes">')
        parts += [img(png, label) for label, png in eyes]
        parts.append("</div>")
    mask = mask_lines(res)
    if mask:
        parts.append("<h2>Eye mask</h2>" + "".join(f"<p>{esc(line)}</p>" for line in mask))
    notes = list(res.notes) + [f"{cr.case.label}: {cr.error}" for cr in res.cases if cr.error]
    if notes:
        parts.append("<h2>Notes</h2><ul>" + "".join(f"<li>{esc(n)}</li>" for n in notes)
                     + "</ul>")
    parts.append('<p class="muted">FYSA is a design-aid tool. Treat its results as guidance '
                 "and validate against measurement.</p></body></html>")
    out = Path(path)
    write_text(out, "\n".join(parts))
    return out


def write_report(topo: Topology, res: RunResult, path: str | Path, *,
                 schematic_png: bytes | None = None) -> Path:
    """HTML for a ``.html`` / ``.htm`` path, else PDF."""
    if Path(path).suffix.lower() in (".html", ".htm"):
        return write_html(topo, res, path, schematic_png=schematic_png)
    return write_pdf(topo, res, path, schematic_png=schematic_png)
