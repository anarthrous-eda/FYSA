"""Report sections for the USB, LVDS, MIPI, SPI and SD/eMMC pages: each link or
bus at each speed, its pairs or lines, and the checks at the speed that matters
(:mod:`fysa.sim.pair_link`, :mod:`fysa.sim.clocked_bus`)."""
from __future__ import annotations

from fysa.clocked_bus import KIND_NAMES as BUS_KINDS
from fysa.pair_links import KIND_NAMES as PAIR_KINDS
from fysa.report.model import FAIL, PASS, WARN, Finding, SimSection
from fysa.sim import clocked_bus, pair_link

_STATUS = {"PASS": PASS, "WARN": WARN, "FAIL": FAIL, "INFO": PASS, "UNCHECKED": WARN}


def _sections(page, what: str, about: str, rows: list, shown: list, table: SimSection,
              notes: list[str]) -> tuple[list[SimSection], list[Finding]]:
    """*rows* are ``(name, speed, verdict, limited by)``, *shown* the
    ``(name, verdict, speed, limited by, checks)`` of each link or bus."""
    checks = [(name, speed, c) for name, _v, speed, _why, got in shown for c in got]
    findings = [Finding(_STATUS[v], f"{page.title} {what} {name} at {speed}", why)
                for name, v, speed, why, _c in shown if v in ("WARN", "FAIL")]
    return [
        SimSection(
            id=f"{page.id}_speeds", title=f"{page.title}: each speed",
            note=" ".join([about, *notes]),
            columns=[what.capitalize(), "Speed", "Verdict", "Limited by"],
            rows=[[n, s, v, why or "-"] for n, s, v, why in rows],
            statuses=[_STATUS[v] for _n, _s, v, _w in rows]),
        table,
        SimSection(
            id=f"{page.id}_checks", title=f"{page.title}: checks",
            note="At the speed wanted, or the highest one reached when none is set.",
            columns=[what.capitalize(), "Speed", "Where", "Check", "Value", "Limit", "Status"],
            rows=[[n, s, c.where or "-", c.name, c.value, c.limit, c.status]
                  for n, s, c in checks],
            statuses=[_STATUS[c.status] for _n, _s, c in checks]),
    ], findings


def _pairs(res) -> tuple[list[SimSection], list[Finding]]:
    speeds, shown, pairs, notes = [], [], [], []
    for r in res.links:
        name = r.link.name
        notes.append(f"{name}: {PAIR_KINDS[r.link.kind]}, {' to '.join(r.link.ends)}, highest "
                     f"speed {pair_link.highest_text(r)}.")
        notes += [f"{name}: {n}" for n in r.notes]
        speeds += [(name, g.step.full, g.verdict, g.limited_by) for g in r.steps]
        at = r.shown
        shown.append((name, r.verdict, at.step.label, at.limited_by, at.checks))
        for p in r.pairs:
            pairs.append([name, p.pair.name, " / ".join(p.pair.nets), f"{p.length_mm:.1f}",
                          f"{p.skew_s * 1e12:.2f}",
                          f"{p.zdiff[0]:.0f} to {p.zdiff[1]:.0f}" if p.zdiff else "-",
                          pair_link.parts_text(p.pair),
                          f"{p.at(p.il_db, at.step.nyquist_hz):.2f}",
                          f"{p.at(p.rl_db, at.step.nyquist_hz):.1f}"])
    return _sections(res.page, "link", pair_link.ABOUT, speeds, shown, SimSection(
        id=f"{res.page.id}_pairs", title=f"{res.page.title}: pairs",
        note="Loss and return loss in dB at the Nyquist frequency of the speed judged.",
        columns=["Link", "Pair", "Nets", "Length (mm)", "Skew (ps)", "Impedance (Ω)", "Parts",
                 "Loss", "Return loss"],
        rows=pairs, statuses=[PASS] * len(pairs)), notes)


def _buses(res) -> tuple[list[SimSection], list[Finding]]:
    speeds, shown, lines, notes = [], [], [], []
    for r in res.links:
        name = r.bus.name
        notes.append(f"{name}: {BUS_KINDS[r.bus.kind]}, {r.bus.host} to "
                     f"{', '.join(r.bus.devices)}, highest speed {clocked_bus.highest_text(r)}.")
        notes += [f"{name}: {n}" for n in r.notes]
        speeds += [(name, m.mode.full, m.verdict, m.limited_by) for m in r.modes]
        at = r.shown
        shown.append((name, r.verdict, at.mode.label, at.limited_by, at.checks))
        for f in r.flights:
            lines.append([name, f.line.signal.name, f.line.net, f.driver,
                          ", ".join(f"{d} {v * 1e9:.2f}" for d, v in f.to.items()) or "-",
                          f"{f.overshoot:.0%}" if f.to else "-",
                          f"{f.suggested_r:g} Ω" if f.to and f.suggested_r is not None else "-"])
    return _sections(res.page, "bus", clocked_bus.ABOUT, speeds, shown, SimSection(
        id=f"{res.page.id}_lines", title=f"{res.page.title}: lines",
        note="",
        columns=["Bus", "Line", "Net", "Driven by", "Arrives after (ns)", "Overshoot",
                 "Series resistor to try"],
        rows=lines, statuses=[PASS] * len(lines)), notes)


def interface_sections(res) -> tuple[list[SimSection], list[Finding]]:
    return _pairs(res) if isinstance(res, pair_link.PairLinksResult) else _buses(res)
