"""Gather a :class:`~fysa.report.model.Report` from a loaded design."""
from __future__ import annotations

import datetime as _dt
from collections.abc import Callable
from typing import Any

from fysa.board import NET_GROUND, NET_POWER, NET_SIGNAL, Board
from fysa.importers.altium.extract import STACK_PLY_COPPER
from fysa.importers.design_source import TOOL_NAMES
from fysa.impedance import ImpedanceRow, impedance_rows
from fysa.side_copper import side_copper_on
from fysa.project_file import ProjectFile
from fysa.report.model import (
    DETAIL_FAILING,
    CouplingEntry,
    ReturnEntry,
    FAIL,
    PASS,
    UNCHECKED,
    WARN,
    Finding,
    ImpedanceCheck,
    PlyRow,
    Report,
    ReportSettings,
    SignalEntry,
    WhatIfEntry,
)
from fysa.signals import SignalRules, resolve_signals
from fysa.sim.settings import SimSettings
from fysa.whatif import ANALYSIS_METRIC, WhatIf, WhatIfResult, run_whatif
from fysa.xnets import XnetRules, build_extended_nets

FYSA_VERSION = "0.0.0"
#: Coupling pairs listed in the report (the most coupled first).
COUPLING_ROWS = 25
#: Return-path issues listed (all are counted in the findings).
RETURN_ROWS = 50

ASSUMPTIONS = [
    "Reference planes for every trace are the adjacent copper layers, taken as solid "
    "sheets. A trace over a split or void is not detected yet.",
    "Impedance is from a quasi-static 2D field solve (within 0.3 % of exact results for "
    "thin strips and stripline, within 1 % of Wheeler's formula for thick microstrip; see "
    "docs/validation.md). Conductor loss, roughness and the change with frequency "
    "are not in the impedance; the simulations add them.",
    "A net fails its impedance target per row here; FYSA's Impedance tab also counts a "
    "net as off target only when more than 5 % of its length is outside.",
    "Soldermask is modelled as conformal; an inner trace sits in the resin of the ply "
    "above it.",
    "Traces are rectangles (no etch trapezoid).",
    "Extended nets follow two-pin R, L, FB and C parts and isolated resistor arrays "
    "within the series value limits; Not Fitted parts of the chosen variant are "
    "left out.",
]


def _targets(board, project, s: ReportSettings, rows):
    """Each row's check against its net's target: the net class's, else the
    report's own target (as the fallback), else the project's fallback."""
    from fysa.impedance import evaluate, pair_zdiff
    from fysa.targets import net_targets
    try:
        if s.z0_target is not None:
            targets = net_targets(board, project, fallback_ohm=s.z0_target,
                                  fallback_tol_pct=s.z0_tol_pct)
        else:
            targets = net_targets(board, project)
        diff = {r.net for r in rows if r.net in targets and targets[r.net].diff}
        zdiff = pair_zdiff(board, diff) if diff else {}
    except Exception:  # noqa: BLE001 - classes are optional: fall back to the one target
        targets, zdiff = {}, {}
    checks = evaluate(rows, targets, zdiff)
    sources = sorted({c.target.source for c in checks if c.target is not None})
    n_cls = len({c.target.cls for c in checks if c.target is not None and c.target.cls})
    if not sources:
        note = ""
    else:
        note = (f"Targets per net: {n_cls} net class(es) with a target"
                + (f", else {s.z0_target:g} Ω ± {s.z0_tol_pct:g} %"
                   if s.z0_target is not None else "")
                + f" (from: {', '.join(sources)}). A differential target compares Zdiff of "
                "the coupled stretches.")
    return checks, note


def _loss_metric(res: WhatIfResult) -> list[tuple[str, str, list[tuple[str, str, str, str]]]]:
    """A scenario's loss per mm at each frequency, largest change first."""
    out = []
    for hz in res.rows[0].loss if res.rows else ():
        top = sorted(res.rows, key=lambda r: -abs(r.loss_delta_pct(hz)))[:15]
        out.append((f"Trace loss at {hz / 1e9:g} GHz", "dB/mm", [
            (f"{r.net} on {r.layer}, {r.new_width_mm:g} mm wide", _text(r.base_loss[hz]),
             _text(r.loss[hz]), f"{r.loss_delta_pct(hz):+.1f} %") for r in top]))
    return out


def _text(v: float | None) -> str:
    return "—" if v is None else f"{v:.3g}" if abs(v) < 1000 else f"{v:,.0f}"


def build_report(board: Board, project: ProjectFile, settings: ReportSettings | None = None,
                 *, rows: list[ImpedanceRow] | None = None,
                 whatif_results: dict[str, WhatIfResult] | None = None,
                 run_missing_whatifs: bool = True,
                 phase1=None, noise=None, supply=None, si=None, channels=None,
                 i2c=None, ddr=None, pcie=None, interfaces: dict[str, Any] | None = None,
                 board_check=None,
                 progress: Callable[[str], None] | None = None) -> Report:
    s = settings or ReportSettings.from_dict(project.report_settings)
    say = progress or (lambda _m: None)
    r = project.xnet_rules
    xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                 r.get("min_series_farad", 10e-9)))
    tags = resolve_signals(board, xnets, project.net_tags,
                           SignalRules.from_dict(project.signal_rules))
    if rows is None:
        say("Solving impedances…")
        rows = impedance_rows(board, sides=side_copper_on(project))
    xnet_of = {n: x.name for x in xnets.xnets for n in x.nets}
    tagged = set(tags.by_xnet)
    if s.scope == "tagged" and tagged:
        rows = [row for row in rows if xnet_of.get(row.net) in tagged]

    findings: list[Finding] = []
    checks = []
    row_checks, target_note = _targets(board, project, s, rows)
    for row, rc in zip(rows, row_checks, strict=True):
        xn = xnet_of.get(row.net, row.net)
        t = rc.target
        checks.append(ImpedanceCheck(
            net=row.net, xnet=xn, tag=tags.of(xn) or "", layer=row.layer,
            width_mm=row.width_mm, length_mm=row.length_mm, kind=row.kind,
            refs=row.references, z0=row.z0, eps_eff=row.eps_eff,
            delay_ps=row.delay_ps, status=rc.status,
            target="" if t is None else (f"{t.z_ohm:g} Ω{' diff' if t.diff else ''} "
                                         f"± {t.tol_pct:g} %"),
            compared=rc.z if t is not None else None, dev_pct=rc.dev_pct,
            accuracy=row.accuracy))
    judged = sum(1 for c in checks if c.status != UNCHECKED)
    fails = [c for c in checks if c.status == FAIL]
    if fails:
        worst = max(fails, key=lambda c: abs(c.dev_pct or 0.0))
        findings.append(Finding(FAIL, f"{len(fails)} trace segments outside their target",
                                f"Furthest: {worst.net} on {worst.layer}, {worst.width_mm:g} mm, "
                                f"{worst.compared or worst.z0:.1f} Ω against {worst.target} "
                                f"({worst.dev_pct:+.0f} %)."))
    if s.detail == DETAIL_FAILING and any(c.status != UNCHECKED for c in checks):
        checks = [c for c in checks if c.status != PASS]
    checks.sort(key=lambda c: (c.status != FAIL, c.net, c.layer, c.width_mm))

    st = board.stackup
    plies = []
    for p in st.plies:
        note = []
        if p.dk_assumed:
            note.append("Dk assumed")
        if p.overridden:
            note.append("overridden: " + ", ".join(k.replace("_mm", "") for k in p.overridden))
        plies.append(PlyRow(name=p.name, kind=p.kind, z_top_mm=p.z_top_mm,
                            thickness_mm=p.thickness_mm,
                            dk="" if p.kind == STACK_PLY_COPPER or p.dk is None else f"{p.dk:.2f}",
                            df="" if p.df is None else f"{p.df:.4f}", note=", ".join(note)))
    assumed = [p.name for p in st.plies if p.dk_assumed]
    if assumed:
        findings.append(Finding(WARN, "Dielectric constants assumed",
                                f"The design stores no Dk for {', '.join(assumed)}; "
                                "defaults were used. Set them in the Stackup tab."))
    for x in tags.conflicts:
        findings.append(Finding(WARN, f"{x} is tagged both aggressor and victim",
                                "The tag is not used until one is removed."))
    if tags.unknown_nets:
        findings.append(Finding(WARN, "Tags on nets the design no longer has",
                                ", ".join(tags.unknown_nets)))
    if not tagged:
        findings.append(Finding(UNCHECKED, "No aggressors or victims tagged",
                                "Tag signals on the board (or Signals > Suggest "
                                "Aggressors) to list them here."))

    signals = []
    lengths: dict[str, float] = {}
    for row in impedance_rows_lengths(rows):
        lengths[row[0]] = lengths.get(row[0], 0.0) + row[1]
    for x in xnets.xnets:
        tag = tags.of(x.name)
        if not tag:
            continue
        signals.append(SignalEntry(
            name=x.name, tag=tag, nets=", ".join(x.nets),
            series=", ".join(f"{lk.designator} {lk.value_text}".strip() for lk in x.links),
            shunts=", ".join(f"{sh.designator} {sh.value_text} to {sh.to_net}".strip()
                             for sh in x.shunts),
            length_mm=sum(lengths.get(n, 0.0) for n in x.nets)))
    signals.sort(key=lambda e: (e.tag, e.name))

    whatifs: list[WhatIfEntry] = []
    if s.include_whatifs and project.what_ifs:
        results = dict(whatif_results or {})
        base_rows = rows
        for d in project.what_ifs:
            w = WhatIf.from_dict(d)
            res = results.get(w.id)
            if res is None and run_missing_whatifs and not w.is_empty:
                say(f"Running scenario {w.name}…")
                res = run_whatif(board, w, base_rows=list(base_rows),
                                 settings=SimSettings.from_dict(project.sim_settings))
            if res is None:
                continue
            top = sorted(res.rows, key=lambda c: -abs(c.delta_pct))[:15]
            whatifs.append(WhatIfEntry(
                name=w.name, changes=w.describe(), summary=res.summary(),
                rows=[(c.net, c.layer, c.new_width_mm, c.base_z0, c.z0, c.delta_pct)
                      for c in top],
                metrics=_loss_metric(res) + [
                         (*ANALYSIS_METRIC[key],
                          [(m.name, _text(m.base), m.note or _text(m.value),
                            "" if m.change is None else f"{m.change:+.3g}") for m in ms[:15]])
                         for key, ms in res.metrics.items() if ms],
                notes=list(res.notes)))

    coupling: list[CouplingEntry] = []
    returns: list[ReturnEntry] = []
    coupling_note = ""
    if s.include_coupling:
        if phase1 is None:
            say("Coupling scan…")
            from fysa.coupling import ScanSettings
            from fysa.scan import run_phase1
            phase1 = run_phase1(board, project, settings=ScanSettings.from_dict(
                project.viewer_settings.get("coupling_scan")), progress=say)
        sc = phase1.coupling
        lname = {c.layer_id: c.name for c in st.copper}
        over = 0
        for pr in sc.pairs[:COUPLING_ROWS]:
            pct = 100 * pr.score
            status = WARN if pct > s.xtalk_limit_pct else PASS
            over += status == WARN
            coupling.append(CouplingEntry(
                aggressor=pr.aggressor, victim=pr.victim, same_mm=pr.length_same,
                broadside_mm=pr.length_broadside, min_spacing_mm=pr.min_spacing,
                max_kc=pr.max_kc, next_pct=100 * pr.next, fext_pct=100 * pr.fext,
                layers=", ".join(lname.get(x, str(x)) for x in sorted(pr.layers)),
                status=status))
        over_all = sum(1 for pr in sc.pairs if 100 * pr.score > s.xtalk_limit_pct)
        if over_all:
            findings.append(Finding(WARN, f"{over_all} aggressor-victim pairs estimated above "
                                    f"{s.xtalk_limit_pct:g} % crosstalk",
                                    f"Worst: {sc.pairs[0].aggressor} → {sc.pairs[0].victim}, "
                                    f"{100 * sc.pairs[0].score:.1f} % at "
                                    f"{sc.settings.rise_time_ns:g} ns."))
        coupling_note = (
            f"{len(sc.pairs)} coupled pairs: {len(sc.aggressors)} aggressors "
            f"({sc.aggressors_from}) against {len(sc.victims)} victims ({sc.victims_from}), "
            f"rise time {sc.settings.rise_time_ns:g} ns. Crosstalk is a share of the "
            "aggressor's swing with both ends of every line taken as matched, every coupled "
            "stretch added. A victim that is not matched can pick up more; the noise "
            "simulation uses its real ends.")
        for i in phase1.returns:
            returns.append(ReturnEntry(kind=i.kind, signal=i.xnet,
                                       layer=lname.get(i.layer_id, str(i.layer_id)),
                                       x=i.x, y=i.y, detail=i.detail))
        if returns:
            from collections import Counter
            kinds = Counter(r.kind for r in returns)
            findings.append(Finding(
                WARN, f"{len(returns)} return-path issues on {len(phase1.checked)} signals",
                ", ".join(f"{n} {k}" for k, n in kinds.most_common())))

    sim_sections, sim_assumptions = _simulation(board, project, s, xnets, phase1, noise,
                                                supply, si, channels, i2c, ddr, pcie,
                                                dict(interfaces or {}), board_check, findings,
                                                say)

    gaps: list[dict] = []
    try:
        from fysa import readiness as rd
        open_ = rd.open_gaps(rd.find_gaps(board, project, xnets))
        gaps = [g.to_dict() for g in open_]
        need = [g for g in open_ if g.priority in (rd.HIGH, rd.MEDIUM)]
        if need:
            # Listed without changing the verdict: the items that matter to a
            # result (an assumed Dk, say) raise their own warnings above.
            findings.append(Finding(
                UNCHECKED, f"{len(need)} checklist item(s) open: results rest on defaults",
                "; ".join(g.title for g in need) + ". See FYSA's Checklist tab or "
                "`FYSA gaps`."))
    except Exception:  # noqa: BLE001 - the checklist must not stop a report
        pass

    roles = {NET_SIGNAL: 0, NET_POWER: 0, NET_GROUND: 0}
    for n in board.nets:
        roles[board.net_role(n)] += 1
    variant = board.variant.label if board.variant is not None else "-"
    return Report(
        settings=s, project_name=board.path.stem, design_path=str(board.path),
        tool=TOOL_NAMES[board.kind],
        generated=_dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        fysa_version=FYSA_VERSION, variant=variant,
        layer_count=len(st.copper), board_thickness_mm=st.total_thickness_mm,
        net_counts=roles, part_count=len(board.components),
        extended_count=sum(1 for x in xnets.xnets if x.is_extended),
        plies=plies, impedance=checks, signals=signals, whatifs=whatifs,
        findings=findings,
        assumptions=list(ASSUMPTIONS) + list(st.notes) + sim_assumptions,
        coupling=coupling, coupling_note=coupling_note, returns=returns,
        sim_sections=sim_sections, target_note=target_note, gaps=gaps, judged=judged)


def _simulation(board, project, s: ReportSettings, xnets, phase1, noise, supply, si,
                channels, i2c, ddr, pcie, pages: dict[str, Any], board_check,
                findings: list[Finding], say):
    """The simulation sections: from results passed in, else run when the
    report settings ask for them. *pages* is the results of
    :data:`fysa.report.model.PAGES`."""
    from fysa.report.model import PAGES
    from fysa.report import sim_sections as ss
    sections = []
    want_noise = noise is not None or s.include_noise
    if want_noise and noise is None:
        from fysa.coupling import ScanSettings
        from fysa.scan import run_phase1
        from fysa.sim.crosstalk import run_noise
        from fysa.sim.supply import run_supply
        if phase1 is None:
            phase1 = run_phase1(board, project, settings=ScanSettings.from_dict(
                project.viewer_settings.get("coupling_scan")), progress=say)
        noise = run_noise(board, project, xnets, phase1.coupling, progress=say)
        supply = run_supply(board, project, xnets, phase1.coupling, noise,
                            returns=phase1.returns, progress=say)
    if noise is not None:
        sec, f = ss.noise_section(noise, supply)
        sections.append(sec)
        findings += f
    if si is None and s.include_si:
        from fysa.coupling import choose_signals
        from fysa.sim.si import run_si
        names, *_ = choose_signals(board, project, xnets)
        si = run_si(board, project, xnets, names, progress=say)
    if si is not None:
        secs, f = ss.si_sections(si)
        sections += secs
        findings += f
    if ddr is None and s.include_ddr:
        from fysa.sim.ddr import run_ddr
        ddr = run_ddr(board, project, xnets, progress=say)
    if pcie is None and s.include_pcie:
        from fysa.sim.pcie import run_pcie
        pcie = run_pcie(board, project, xnets, progress=say)
    for page in PAGES:
        if page not in pages and getattr(s, f"include_{page}"):
            from fysa.cli_interfaces import run_page
            pages[page] = run_page(page, board, project, xnets, progress=say)
    if channels is None and s.include_channels:
        from fysa.sim.channel import run_channels
        channels = run_channels(board, project, progress=say)
    if channels is not None:
        from fysa.sim.channel import defer
        # A pair in a section of its own has that section's verdict here too.
        defer(channels.channels, {k: r.net_verdicts() for k, r in
                                  (("DDR", ddr), ("PCIe", pcie), ("USB", pages.get("usb")),
                                   ("LVDS", pages.get("lvds")), ("MIPI", pages.get("mipi")))
                                  if r is not None})
        sec, f = ss.channel_section(channels)
        sections.append(sec)
        findings += f
    if ddr is not None and ddr.interfaces:
        from fysa.report.ddr_section import ddr_sections
        secs, f = ddr_sections(ddr)
        sections += secs
        findings += f
    if pcie is not None and pcie.links:
        from fysa.report.pcie_section import pcie_sections
        secs, f = pcie_sections(pcie)
        sections += secs
        findings += f
    if i2c is None and s.include_i2c:
        from fysa.sim.i2c import run_i2c
        i2c = run_i2c(board, project, xnets, progress=say)
    if i2c is not None and i2c.buses:
        from fysa.report.i2c_section import i2c_sections
        secs, f = i2c_sections(i2c)
        sections += secs
        findings += f
    for page in PAGES:
        if page in pages and pages[page].links:
            from fysa.report.interfaces_section import interface_sections
            secs, f = interface_sections(pages[page])
            sections += secs
            findings += f
    if board_check is None and s.include_board_check:
        from fysa.boardcheck import run_board_check
        board_check = run_board_check(
            board, project, xnets=xnets,
            coupling=phase1.coupling if phase1 is not None else None, progress=say)
    if board_check is not None:
        from fysa.report.board_check_section import board_check_sections
        secs, f = board_check_sections(board_check)
        sections += secs
        findings += f
    assumptions = (ss.settings_assumptions(SimSettings.from_dict(project.sim_settings))
                   if sections else [])
    return sections, assumptions


def impedance_rows_lengths(rows: list[ImpedanceRow]) -> list[tuple[str, float]]:
    return [(r.net, r.length_mm) for r in rows]
