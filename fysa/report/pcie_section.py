"""Report sections for the PCI Express links (:mod:`fysa.sim.pcie`): each link
at each generation, its lanes, and the checks at the generation that matters."""
from __future__ import annotations

from fysa.report.model import FAIL, PASS, WARN, Finding, SimSection
from fysa.sim.pcie import ABOUT, GENERATIONS, caps_text, highest_text

_STATUS = {"PASS": PASS, "WARN": WARN, "FAIL": FAIL, "INFO": PASS, "UNCHECKED": WARN}


def pcie_sections(res) -> tuple[list[SimSection], list[Finding]]:
    links, l_status, lanes, checks, c_status = [], [], [], [], []
    findings: list[Finding] = []
    notes = []
    for r in res.links:
        name = r.link.name
        notes.append(f"{name}: x{r.link.width}, {' to '.join(r.link.ends)}, highest generation "
                     f"{highest_text(r)}.")
        notes += [f"{name}: {n}" for n in r.notes]
        for g in r.gens:
            links.append([name, g.gen.full, g.verdict,
                          "-" if g.allowed_db is None else f"{g.allowed_db:.1f} dB",
                          g.allowed_from or "not known", g.limited_by or "-"])
            l_status.append(_STATUS[g.verdict])
        for p in r.pairs:
            lanes.append([name, p.pair.name, " / ".join(p.pair.nets), f"{p.length_mm:.1f}",
                          f"{p.skew_s * 1e12:.2f}",
                          f"{p.zdiff[0]:.0f} to {p.zdiff[1]:.0f}" if p.zdiff else "-",
                          caps_text(p.pair),
                          *(f"{p.at(p.il_db, g.nyquist_hz):.1f}" for g in GENERATIONS)])
        shown = r.shown
        for c in shown.checks:
            checks.append([name, shown.gen.label, c.where or "link", c.name, c.value, c.limit,
                           c.status])
            c_status.append(_STATUS[c.status])
        if r.verdict in ("WARN", "FAIL"):
            findings.append(Finding(_STATUS[r.verdict], f"PCIe link {name} at {shown.gen.label}",
                                    shown.limited_by))
    return [
        SimSection(
            id="pcie_links", title="PCIe links: each generation",
            note=ABOUT + " " + " ".join(notes),
            columns=["Link", "Generation", "Verdict", "Loss allowed", "Allowed from",
                     "Limited by"],
            rows=links, statuses=l_status),
        SimSection(
            id="pcie_lanes", title="PCIe links: lanes",
            note="Loss in dB at each generation's Nyquist frequency.",
            columns=["Link", "Pair", "Nets", "Length (mm)", "Skew (ps)", "Impedance (Ω)",
                     "AC coupling", *(f"Loss {g.label}" for g in GENERATIONS)],
            rows=lanes, statuses=[PASS] * len(lanes)),
        SimSection(
            id="pcie_checks", title="PCIe links: checks",
            note="At the generation wanted, or the highest one reached when none is set.",
            columns=["Link", "Generation", "Where", "Check", "Value", "Limit", "Status"],
            rows=checks, statuses=c_status),
    ], findings
