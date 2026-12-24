"""PDF rendering of a :class:`~fysa.report.model.Report` (reportlab), with the
same sections as the HTML version. Table headings repeat across pages."""
from __future__ import annotations

import io
from html import escape as esc

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from fysa.report.model import FAIL, PASS, UNCHECKED, WARN, Report

_SEV_COLOUR = {FAIL: colors.HexColor("#b3261e"), WARN: colors.HexColor("#8a5a00"),
               PASS: colors.HexColor("#1e6b3a"), UNCHECKED: colors.HexColor("#5f6670")}
_SEV_BG = {FAIL: colors.HexColor("#fdecea"), WARN: colors.HexColor("#fff4dc"),
           PASS: colors.HexColor("#e7f5ec"), UNCHECKED: colors.HexColor("#eef0f3")}


def _styles():
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontSize=8.5, leading=11)
    return {
        "h1": ParagraphStyle("h1", parent=ss["Heading1"], fontSize=18, spaceAfter=2),
        "h2": ParagraphStyle("h2", parent=ss["Heading2"], fontSize=13, spaceBefore=10),
        "h3": ParagraphStyle("h3", parent=ss["Heading3"], fontSize=10.5),
        "kicker": ParagraphStyle("k", parent=body, textColor=colors.HexColor("#5f6670"),
                                 fontSize=8),
        "body": body,
        "muted": ParagraphStyle("m", parent=body, textColor=colors.HexColor("#5f6670")),
        "cell": ParagraphStyle("c", parent=body, fontSize=7.5, leading=9),
    }


def _table(head: list[str], rows: list[list], widths=None, status_col: int | None = None,
           statuses: list[str] | None = None) -> LongTable:
    st = _styles()
    data = [[Paragraph(f"<b>{esc(h)}</b>", st["cell"]) for h in head]]
    for r in rows:
        data.append([Paragraph(esc(str(v)), st["cell"]) for v in r])
    t = LongTable(data, colWidths=widths, repeatRows=1)
    style = [("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
             ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#dde1e6")),
             ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    if status_col is not None and statuses:
        for i, s in enumerate(statuses, start=1):
            if s in _SEV_BG and s != PASS:
                style.append(("BACKGROUND", (status_col, i), (status_col, i), _SEV_BG[s]))
    t.setStyle(TableStyle(style))
    return t


def render_pdf(r: Report) -> bytes:
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm,
                            rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{r.project_name} - FYSA report", author=r.settings.author)
    story: list = [Paragraph("FYSA · SIGNAL INTEGRITY ASSESSMENT", st["kicker"]),
                   Paragraph(esc(r.project_name), st["h1"])]
    meta = [["Design", r.design_path], ["Tool / variant", f"{r.tool} / {r.variant}"],
            ["Generated", r.generated], ["Prepared by", r.settings.author or "-"]]
    if r.settings.revision:
        meta.append(["Revision", r.settings.revision])
    mt = Table([[Paragraph(esc(a), st["muted"]), Paragraph(esc(b), st["body"])]
                for a, b in meta], colWidths=[35 * mm, 200 * mm])
    story += [mt, Spacer(1, 4 * mm), Paragraph("1 · Executive summary", st["h2"])]
    sev, head, why = r.verdict()
    banner = Table([[Paragraph(f"<b>{esc(head)}</b><br/>{esc(why)}", st["body"])]],
                   colWidths=[260 * mm])
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _SEV_BG.get(sev)),
                                ("LINEBEFORE", (0, 0), (0, 0), 4, _SEV_COLOUR.get(sev)),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
    story.append(banner)
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        f"{r.layer_count} copper layers ({r.board_thickness_mm:.3f} mm), "
        f"{r.net_counts.get('signal', 0)} signal nets, {r.extended_count} extended nets, "
        f"{r.part_count} parts, {len(r.signals)} tagged signals.", st["body"]))
    if r.findings:
        story.append(_table(["Severity", "Finding", "Detail"],
                            [[f.severity.lower(), f.title, f.detail] for f in r.findings],
                            widths=[22 * mm, 80 * mm, 160 * mm], status_col=0,
                            statuses=[f.severity for f in r.findings]))
    story.append(Paragraph("2 · Stackup", st["h2"]))
    story.append(_table(["Layer", "Kind", "Top z (mm)", "Thickness (mm)", "Dk", "Df", "Notes"],
                        [[p.name, p.kind, f"{p.z_top_mm:.4f}", f"{p.thickness_mm:.4f}", p.dk,
                          p.df, p.note] for p in r.plies]))
    s = r.settings
    story.append(Paragraph("3 · Trace impedance", st["h2"]))
    story.append(Paragraph(
        (r.target_note or (
            f"Target {s.z0_target:g} Ω ± {s.z0_tol_pct:g} %." if s.z0_target is not None
            else "No target set: values are listed, not checked."))
        + " One row per net, layer and width.", st["muted"]))
    story.append(_table(
        ["Net", "Tag", "Layer", "Width (mm)", "Length (mm)", "Z0 (Ω)", "Eff. Dk",
         "Delay (ps)", "Kind / reference", "Target", "Dev. (%)", "Check"],
        [[c.net, c.tag, c.layer, f"{c.width_mm:g}", f"{c.length_mm:.1f}", f"{c.z0:.1f}",
          f"{c.eps_eff:.2f}", f"{c.delay_ps:.0f}", f"{c.kind} / {c.refs}", c.target or "-",
          "-" if c.dev_pct is None else f"{c.dev_pct:+.1f}", c.status.lower()]
         for c in r.impedance],
        widths=[38 * mm, 16 * mm, 20 * mm, 16 * mm, 18 * mm, 14 * mm, 14 * mm, 16 * mm,
                44 * mm, 28 * mm, 14 * mm, 16 * mm], status_col=11,
        statuses=[c.status for c in r.impedance]))
    story.append(Paragraph("4 · Aggressors and victims", st["h2"]))
    if r.signals:
        story.append(_table(["Signal", "Tag", "Nets", "Series parts", "Shunts", "Routed (mm)"],
                            [[e.name, e.tag, e.nets, e.series, e.shunts, f"{e.length_mm:.1f}"]
                             for e in r.signals],
                            widths=[40 * mm, 20 * mm, 60 * mm, 50 * mm, 70 * mm, 22 * mm]))
    else:
        story.append(Paragraph("No signals are tagged.", st["muted"]))
    n = 5
    if r.coupling or r.coupling_note:
        story.append(Paragraph(f"{n} · Coupling scan", st["h2"]))
        story.append(Paragraph(esc(r.coupling_note), st["muted"]))
        if r.coupling:
            story.append(_table(
                ["Aggressor", "Victim", "Same (mm)", "Broadside (mm)", "Min spacing (mm)",
                 "Max kC", "NEXT (%)", "FEXT (%)", "Layers", "Check"],
                [[c.aggressor, c.victim, f"{c.same_mm:.1f}", f"{c.broadside_mm:.1f}",
                  f"{c.min_spacing_mm:.3f}", f"{c.max_kc:.3f}", f"{c.next_pct:.2f}",
                  f"{c.fext_pct:.2f}", c.layers, c.status.lower()] for c in r.coupling],
                widths=[34 * mm, 38 * mm, 18 * mm, 22 * mm, 24 * mm, 16 * mm, 16 * mm, 16 * mm,
                        56 * mm, 16 * mm], status_col=9,
                statuses=[c.status for c in r.coupling]))
        if r.returns:
            from fysa.report.collect import RETURN_ROWS
            story.append(Paragraph("Return paths", st["h3"]))
            story.append(_table(["Issue", "Signal", "Layer", "At (mm)", "Detail"],
                                [[i.kind, i.signal, i.layer, f"{i.x:.2f}, {i.y:.2f}", i.detail]
                                 for i in r.returns[:RETURN_ROWS]],
                                widths=[26 * mm, 36 * mm, 22 * mm, 26 * mm, 150 * mm]))
        n += 1
    for sec in r.sim_sections:
        story.append(Paragraph(f"{n} · {esc(sec.title)}", st["h2"]))
        story.append(Paragraph(esc(sec.note), st["muted"]))
        if sec.rows:
            story.append(_table([*sec.columns, "Check"],
                                [[*cells, stt.lower()] for cells, stt in
                                 zip(sec.rows, sec.statuses, strict=False)],
                                status_col=len(sec.columns), statuses=sec.statuses))
        else:
            story.append(Paragraph("Nothing to list.", st["muted"]))
        n += 1
    if r.whatifs:
        story.append(Paragraph(f"{n} · Scenarios", st["h2"]))
        for w in r.whatifs:
            story.append(KeepTogether([
                Paragraph(esc(w.name), st["h3"]), Paragraph(esc(w.changes), st["muted"]),
                Paragraph(esc(w.summary), st["body"])]))
            story.append(_table(["Net", "Layer", "Width (mm)", "Base Z0", "Scenario Z0",
                                 "Change (%)"],
                                [[a, b, f"{c:g}", f"{d:.1f}", f"{e:.1f}", f"{f:+.1f}"]
                                 for a, b, c, d, e, f in w.rows]))
            for what, unit, lines in w.metrics:
                story.append(Paragraph(f"{esc(what)} ({esc(unit)})", st["muted"]))
                story.append(_table(["Signal", "Base", "Scenario", "Change"],
                                    [list(x) for x in lines]))
            story += [Paragraph(esc(x), st["muted"]) for x in w.notes]
        n += 1
    story.append(Paragraph(f"{n} · Assumptions and limits", st["h2"]))
    for a in r.assumptions:
        story.append(Paragraph("• " + esc(a), st["body"]))

    def footer(canvas, doc_) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#5f6670"))
        canvas.drawString(14 * mm, 8 * mm, f"{r.project_name} · FYSA · {r.generated}")
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 8 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
