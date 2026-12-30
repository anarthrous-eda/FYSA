"""HTML rendering of a :class:`~fysa.report.model.Report`.

The page styling (``_CSS``) is FYPA's report stylesheet
(fypa/report/html.py at commit a2c931c, AGPL-3.0-or-later), so the two
products' reports look alike.
"""
from __future__ import annotations

from html import escape as esc

from fysa.report.model import FAIL, INFO, PASS, UNCHECKED, WARN, Report

# FYPA's report stylesheet, unchanged.
_CSS = """
:root{--bg:#fff;--bg-alt:#f6f7f9;--fg:#1d1d1f;--muted:#5f6670;--border:#dde1e6;
--accent:#1a5fbf;--fail:#b3261e;--fail-bg:#fdecea;--warn:#8a5a00;--warn-bg:#fff4dc;
--warn-edge:#e0a400;--pass:#1e6b3a;--pass-bg:#e7f5ec;--na:#5f6670;--na-bg:#eef0f3}
*{box-sizing:border-box}
body{margin:0;background:#e9ecf0;color:var(--fg);
font:14px/1.45 "Segoe UI",system-ui,-apple-system,sans-serif}
.page{max-width:1000px;margin:24px auto;background:var(--bg);padding:40px 48px;
box-shadow:0 1px 4px rgba(0,0,0,.08)}
h1{font-size:26px;margin:0 0 4px}
h2{font-size:19px;margin:36px 0 12px;padding-bottom:6px;border-bottom:2px solid var(--fg)}
h3{font-size:15px;margin:22px 0 8px}
h3 .n{color:var(--muted);font-weight:500;margin-right:6px}
.muted{color:var(--muted)}
td.num,th.num,.num{font-variant-numeric:tabular-nums}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.hdr{display:flex;justify-content:space-between;gap:24px;flex-wrap:wrap;
border-bottom:1px solid var(--border);padding-bottom:16px}
.kicker{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.meta{display:grid;grid-template-columns:auto auto;gap:2px 14px;font-size:13px;margin:0}
.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
.banner{display:flex;align-items:center;gap:18px;flex-wrap:wrap;margin:20px 0;
padding:14px 18px;border-radius:6px;border-left:6px solid}
.banner .big{font-size:20px;font-weight:700}
.banner.fail{border-color:var(--fail);background:var(--fail-bg)}.banner.fail .big{color:var(--fail)}
.banner.warn{border-color:var(--warn-edge);background:var(--warn-bg)}.banner.warn .big{color:var(--warn)}
.banner.pass{border-color:var(--pass);background:var(--pass-bg)}.banner.pass .big{color:var(--pass)}
.banner.na{border-color:var(--na);background:var(--na-bg)}.banner.na .big{color:var(--na)}
.counts{display:flex;gap:10px;margin-left:auto;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:999px;
font-size:12px;font-weight:600;white-space:nowrap}
.chip.fail{color:var(--fail);background:var(--fail-bg)}
.chip.warn{color:var(--warn);background:var(--warn-bg)}
.chip.pass{color:var(--pass);background:var(--pass-bg)}
.chip.na{color:var(--na);background:var(--na-bg)}
.chip.fail::before{content:"\\2716"}.chip.warn::before{content:"\\25B2"}
.chip.pass::before{content:"\\2714"}.chip.na::before{content:"\\-"}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-weight:600;color:var(--muted);font-size:12px;
border-bottom:1px solid var(--fg);padding:6px 8px;vertical-align:bottom}
td{padding:6px 8px;border-bottom:1px solid var(--border);vertical-align:top}
td.num,th.num{text-align:right;white-space:nowrap}
td .chip+.chip{margin-top:3px}
td.bad{color:var(--fail);font-weight:600;background:var(--fail-bg)}
td.caution{color:var(--warn);font-weight:600;background:var(--warn-bg)}
td.nolimit{color:var(--na)}
tr.row-fail td:first-child{box-shadow:inset 4px 0 0 var(--fail)}
tr.row-warn td:first-child{box-shadow:inset 4px 0 0 var(--warn-edge)}
.scroll{overflow-x:auto}
.findings{list-style:none;margin:0;padding:0}
.findings li{display:grid;grid-template-columns:104px 1fr;gap:10px;padding:8px 0;
border-bottom:1px solid var(--border)}
.findings .what{font-weight:600}.findings .why{color:var(--muted);font-size:13px}
.rail{margin-top:40px;border-top:4px solid var(--fg);padding-top:4px}
.rail.fail{border-top-color:var(--fail)}.rail.warn{border-top-color:var(--warn-edge)}
.rail.pass{border-top-color:var(--pass)}
.rail-head{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
.rail-head h2{border:0;margin:10px 0 4px;padding:0;font-size:22px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.kpi{background:var(--bg-alt);border-radius:6px;padding:10px 12px}
.kpi .l{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.kpi .v{font-size:19px;font-weight:600}.kpi .s{font-size:12px;color:var(--muted)}
.kpi.fail{background:var(--fail-bg)}.kpi.fail .v{color:var(--fail)}
.kpi.warn{background:var(--warn-bg)}.kpi.warn .v{color:var(--warn)}
.figs{display:grid;grid-template-columns:1fr 1fr;gap:14px}
figure{margin:0;border:1px solid var(--border);border-radius:6px;padding:8px;background:#fff}
figure img,figure svg{display:block;max-width:100%;height:auto;margin:0 auto}
figcaption{font-size:12px;color:var(--muted);margin-top:4px}
.na-line{padding:8px 12px;background:var(--na-bg);color:var(--na);border-radius:4px;font-size:13px}
.collapsed{padding:10px 14px;background:var(--bg-alt);border-radius:6px;font-size:13px}
.signoff{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;margin-top:14px}
.signoff div{border-bottom:1px solid var(--fg);padding-top:28px;font-size:12px;color:var(--muted)}
.note{font-size:12px;color:var(--muted);margin-top:6px}
details>summary{cursor:pointer;color:var(--accent);font-size:13px;margin:8px 0}
.topo{overflow-x:auto;text-align:center}
@media (max-width:700px){.page{padding:20px 16px}.figs{grid-template-columns:1fr}
.signoff{grid-template-columns:1fr}.findings li{grid-template-columns:1fr}}
@media print{body{background:#fff}.page{box-shadow:none;margin:0;max-width:none;padding:0}
.rail{break-before:page}table,figure,.kpis{break-inside:avoid}thead{display:table-header-group}
*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

_CHIP = {FAIL: "fail", WARN: "warn", PASS: "pass", UNCHECKED: "na", INFO: "na"}
_GLYPH = {FAIL: "✖", WARN: "▲", PASS: "✔", UNCHECKED: "-", INFO: "-"}


def chip(sev: str, text: str) -> str:
    return f'<span class="chip {_CHIP.get(sev, "na")}">{esc(text)}</span>'


def _header(r: Report) -> str:
    rows = [("Design", r.design_path), ("Tool", r.tool), ("Variant", r.variant),
            ("Generated", r.generated), ("FYSA", r.fysa_version)]
    if r.settings.revision:
        rows.append(("Revision", r.settings.revision))
    rows.append(("Prepared by", r.settings.author or "-"))
    meta = "".join(f"<dt>{esc(k)}</dt><dd>{esc(str(v))}</dd>" for k, v in rows)
    rev = f"Rev {esc(r.settings.revision)} · " if r.settings.revision else ""
    return (f'<div class="hdr"><div><div class="kicker">FYSA · Signal Integrity '
            f'Assessment</div><h1>{esc(r.project_name)}</h1>'
            f'<div class="muted">{rev}Impedance and signal review</div></div>'
            f'<dl class="meta">{meta}</dl></div>')


def _summary(r: Report) -> str:
    sev, head, why = r.verdict()
    counts = []
    n_fail = sum(1 for c in r.impedance if c.status == FAIL)
    n_warn = sum(1 for f in r.findings if f.severity == WARN)
    if n_fail:
        counts.append(chip(FAIL, f"{n_fail} failing"))
    if n_warn:
        counts.append(chip(WARN, f"{n_warn} warning{'s' if n_warn != 1 else ''}"))
    out = ['<h2 id="summary">1 · Executive summary</h2>',
           f'<div class="banner {_CHIP.get(sev, "na")}"><div><div class="big">{_GLYPH[sev]} '
           f'{esc(head)}</div><div>{esc(why)}</div></div>'
           f'<div class="counts">{"".join(counts)}</div></div>']
    kpis = [("Copper layers", str(r.layer_count), f"{r.board_thickness_mm:.3f} mm thick"),
            ("Signal nets", str(r.net_counts.get("signal", 0)),
             f"{r.extended_count} extended nets"),
            ("Parts", str(r.part_count), f"variant {r.variant}"),
            ("Tagged", str(len(r.signals)), "aggressors and victims")]
    out.append('<div class="kpis">' + "".join(
        f'<div class="kpi"><div class="l">{esc(a)}</div><div class="v">{esc(b)}</div>'
        f'<div class="s">{esc(c)}</div></div>' for a, b, c in kpis) + "</div>")
    if r.findings:
        out.append('<ul class="findings">' + "".join(
            f'<li><div>{chip(f.severity, f.severity.lower())}</div><div>'
            f'<div class="what">{esc(f.title)}</div><div class="why">{esc(f.detail)}</div>'
            f'</div></li>' for f in r.findings) + "</ul>")
    return "\n".join(out)


def _stackup(r: Report, n: int) -> str:
    rows = "".join(
        f"<tr><td>{esc(p.name)}</td><td>{esc(p.kind)}</td><td class='num'>{p.z_top_mm:.4f}</td>"
        f"<td class='num'>{p.thickness_mm:.4f}</td><td class='num'>{esc(p.dk)}</td>"
        f"<td class='num'>{esc(p.df)}</td><td>{esc(p.note)}</td></tr>" for p in r.plies)
    return (f'<h2 id="stackup">{n} · Stackup</h2><div class="scroll"><table><thead><tr>'
            "<th>Layer</th><th>Kind</th><th class='num'>Top z (mm)</th>"
            "<th class='num'>Thickness (mm)</th><th class='num'>Dk</th><th class='num'>Df</th>"
            f"<th>Notes</th></tr></thead><tbody>{rows}</tbody></table></div>")


def _impedance(r: Report, n: int) -> str:
    s = r.settings
    target = r.target_note or (
        f"Target {s.z0_target:g} Ω ± {s.z0_tol_pct:g} %." if s.z0_target is not None
        else "No target set: values are listed, not checked.")
    scope = "tagged signals" if s.scope == "tagged" else "all routed signals"
    rows = []
    for c in r.impedance:
        cls = " class='row-fail'" if c.status == FAIL else ""
        zcls = " bad" if c.status == FAIL else ""
        rows.append(
            f"<tr{cls}><td>{esc(c.net)}</td><td>{esc(c.tag)}</td><td>{esc(c.layer)}</td>"
            f"<td class='num'>{c.width_mm:g}</td><td class='num'>{c.length_mm:.1f}</td>"
            f"<td class='num{zcls}'>{c.z0:.1f}</td><td class='num'>{c.eps_eff:.2f}</td>"
            f"<td class='num'>{c.delay_ps:.0f}</td><td>{esc(c.kind)} / {esc(c.refs)}</td>"
            f"<td>{esc(c.target or '-')}</td>"
            f"<td class='num'>{'-' if c.dev_pct is None else f'{c.dev_pct:+.1f}'}</td>"
            f"<td>{chip(c.status, c.status.lower())}</td></tr>")
    body = "".join(rows) or "<tr><td colspan='12' class='muted'>No routed traces.</td></tr>"
    return (f'<h2 id="impedance">{n} · Trace impedance</h2>'
            f'<p class="muted">{esc(target)} Scope: {scope}. One row per net, layer and '
            'width.</p><div class="scroll"><table><thead><tr><th>Net</th><th>Tag</th>'
            "<th>Layer</th><th class='num'>Width (mm)</th><th class='num'>Length (mm)</th>"
            "<th class='num'>Z0 (Ω)</th><th class='num'>Eff. Dk</th>"
            "<th class='num'>Delay (ps)</th><th>Kind / reference</th><th>Target</th>"
            "<th class='num'>Deviation (%)</th><th>Check</th></tr>"
            f"</thead><tbody>{body}</tbody></table></div>")


def _signals(r: Report, n: int) -> str:
    if not r.signals:
        return (f'<h2 id="signals">{n} · Aggressors and victims</h2>'
                '<div class="na-line">No signals are tagged.</div>')
    rows = "".join(
        f"<tr><td>{esc(e.name)}</td><td>{esc(e.tag)}</td><td>{esc(e.nets)}</td>"
        f"<td>{esc(e.series)}</td><td>{esc(e.shunts)}</td>"
        f"<td class='num'>{e.length_mm:.1f}</td></tr>" for e in r.signals)
    return (f'<h2 id="signals">{n} · Aggressors and victims</h2><div class="scroll"><table>'
            "<thead><tr><th>Signal</th><th>Tag</th><th>Nets</th><th>Series parts</th>"
            "<th>Shunts</th><th class='num'>Routed (mm)</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>")


def _whatifs(r: Report, n: int) -> str:
    out = [f'<h2 id="whatif">{n} · Scenarios</h2>']
    for w in r.whatifs:
        rows = "".join(
            f"<tr><td>{esc(a)}</td><td>{esc(b)}</td><td class='num'>{c:g}</td>"
            f"<td class='num'>{d:.1f}</td><td class='num'>{e:.1f}</td>"
            f"<td class='num'>{f:+.1f}</td></tr>" for a, b, c, d, e, f in w.rows)
        out.append(f"<h3>{esc(w.name)}</h3><p class='muted'>{esc(w.changes)}</p>"
                   f"<p>{esc(w.summary)}</p><div class='scroll'><table><thead><tr>"
                   "<th>Net</th><th>Layer</th><th class='num'>Width (mm)</th>"
                   "<th class='num'>Base Z0</th><th class='num'>Scenario Z0</th>"
                   "<th class='num'>Change (%)</th></tr></thead>"
                   f"<tbody>{rows}</tbody></table></div>"
                   "<p class='note'>The largest changes, up to 15 rows.</p>")
        for what, unit, lines in w.metrics:
            rows = "".join(f"<tr><td>{esc(a)}</td>" + "".join(
                f"<td class='num'>{esc(x)}</td>" for x in rest) + "</tr>"
                for a, *rest in lines)
            out.append(f"<h4>{esc(what)} ({esc(unit)})</h4><div class='scroll'><table><thead>"
                       "<tr><th>Signal</th><th class='num'>Base</th>"
                       "<th class='num'>Scenario</th><th class='num'>Change</th></tr></thead>"
                       f"<tbody>{rows}</tbody></table></div>")
        out += [f"<p class='note'>{esc(x)}</p>" for x in w.notes]
    return "\n".join(out)


def _coupling(r: Report, n: int) -> str:
    rows = []
    for c in r.coupling:
        cls = " class='row-warn'" if c.status == WARN else ""
        rows.append(
            f"<tr{cls}><td>{esc(c.aggressor)}</td><td>{esc(c.victim)}</td>"
            f"<td class='num'>{c.same_mm:.1f}</td><td class='num'>{c.broadside_mm:.1f}</td>"
            f"<td class='num'>{c.min_spacing_mm:.3f}</td><td class='num'>{c.max_kc:.3f}</td>"
            f"<td class='num'>{c.next_pct:.2f}</td><td class='num'>{c.fext_pct:.2f}</td>"
            f"<td>{esc(c.layers)}</td><td>{chip(c.status, c.status.lower())}</td></tr>")
    body = "".join(rows) or "<tr><td colspan='10' class='muted'>No coupling found.</td></tr>"
    out = [f'<h2 id="coupling">{n} · Coupling scan</h2>',
           f'<p class="muted">{esc(r.coupling_note)} Limit '
           f'{r.settings.xtalk_limit_pct:g} %.</p>',
           '<div class="scroll"><table><thead><tr><th>Aggressor</th><th>Victim</th>'
           "<th class='num'>Same layer (mm)</th><th class='num'>Broadside (mm)</th>"
           "<th class='num'>Min spacing (mm)</th><th class='num'>Max kC</th>"
           "<th class='num'>NEXT (%)</th><th class='num'>FEXT (%)</th><th>Layers</th>"
           f"<th>Check</th></tr></thead><tbody>{body}</tbody></table></div>"]
    if r.returns:
        from fysa.report.collect import RETURN_ROWS
        rr = "".join(
            f"<tr><td>{esc(i.kind)}</td><td>{esc(i.signal)}</td><td>{esc(i.layer)}</td>"
            f"<td class='num'>{i.x:.2f}, {i.y:.2f}</td><td>{esc(i.detail)}</td></tr>"
            for i in r.returns[:RETURN_ROWS])
        more = (f"<p class='note'>{len(r.returns) - RETURN_ROWS} more in FYSA's Board "
                "check tab.</p>" if len(r.returns) > RETURN_ROWS else "")
        out.append("<h3>Return paths</h3><div class='scroll'><table><thead><tr><th>Issue</th>"
                   "<th>Signal</th><th>Layer</th><th class='num'>At (mm)</th><th>Detail</th>"
                   f"</tr></thead><tbody>{rr}</tbody></table></div>{more}")
    return "\n".join(out)


def _sim_section(sec, n: int) -> str:
    head = "".join(f"<th>{esc(c)}</th>" for c in sec.columns) + "<th>Check</th>"
    rows = []
    for cells, st in zip(sec.rows, sec.statuses, strict=False):
        cls = " class='row-warn'" if st == WARN else ""
        rows.append(f"<tr{cls}>" + "".join(f"<td>{esc(str(c))}</td>" for c in cells)
                    + f"<td>{chip(st, st.lower())}</td></tr>")
    body = "".join(rows) or (f"<tr><td colspan='{len(sec.columns) + 1}' class='muted'>"
                             "Nothing to list.</td></tr>")
    return (f'<h2 id="{esc(sec.id)}">{n} · {esc(sec.title)}</h2>'
            f'<p class="muted">{esc(sec.note)}</p>'
            f"<div class='scroll'><table><thead><tr>{head}</tr></thead>"
            f"<tbody>{body}</tbody></table></div>")


def _assumptions(r: Report, n: int) -> str:
    items = "".join(f"<li>{esc(a)}</li>" for a in r.assumptions)
    return f'<h2 id="assumptions">{n} · Assumptions and limits</h2><ul>{items}</ul>'


def _signoff() -> str:
    return ('<h2>Sign-off</h2><div class="signoff"><div>Prepared</div><div>Reviewed</div>'
            "<div>Approved</div></div>")


def render_html(r: Report) -> str:
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           f"<title>{esc(r.project_name)} - FYSA report</title>",
           f"<style>{_CSS}</style>", "</head>", "<body>", '<div class="page">',
           _header(r), _summary(r)]
    n = 2
    for part in (_stackup, _impedance, _signals):
        out.append(part(r, n))
        n += 1
    if r.coupling or r.coupling_note:
        out.append(_coupling(r, n))
        n += 1
    for sec in r.sim_sections:
        out.append(_sim_section(sec, n))
        n += 1
    if r.whatifs:
        out.append(_whatifs(r, n))
        n += 1
    out.append(_assumptions(r, n))
    out.append(_signoff())
    out.append("</div></body></html>")
    return "\n".join(out)
