"""Report sections for the board check (:mod:`fysa.boardcheck`): what breaks
a rule, what was accepted and why, and every check with its verdict."""
from __future__ import annotations

from fysa.boardcheck import UNCHECKED
from fysa.report.model import FAIL, PASS, WARN, Finding, SimSection

_STATUS = {"PASS": PASS, "WARN": WARN, "FAIL": FAIL, "UNCHECKED": WARN}
NOTE = ("Geometry rules read from the layout. A limit with no published source only gives a "
        "warning, unless it was set for this design.")


def board_check_sections(res) -> tuple[list[SimSection], list[Finding]]:
    rows, statuses = [], []
    for f in res.findings:
        verdict = f.status if f.accepted is None else \
            "accepted" + (f": {f.accepted}" if f.accepted else "")
        rows.append([f"{f.rule_id} {f.rule.title}", f.nets_text, f.where, f.measured, f.limit,
                     f.source, verdict])
        statuses.append(_STATUS[f.status] if f.accepted is None else PASS)
    sections = []
    if rows:
        sections.append(SimSection(
            id="board_check", title="Board check: findings", note=NOTE,
            columns=["Check", "Nets", "Where", "Measured", "Limit", "Source", "Verdict"],
            rows=rows, statuses=statuses))
    off = f" Switched off: {', '.join(r.id for r in res.off)}." if res.off else ""
    sections.append(SimSection(
        id="board_check_list", title="Board check: every check",
        note=("" if rows else NOTE + " ") + "A check that had nothing to judge, or lacked what "
             "it needs, says so." + off,
        columns=["Check", "Verdict", "Looked at"],
        rows=[[f"{c.rule.id} {c.rule.title}",
               "not checked" if c.status == UNCHECKED else c.status,
               " ".join([c.looked_at, *c.missing, *c.notes]).strip() or "-"]
              for c in res.checks],
        # Not judged is neither good nor bad.
        statuses=[PASS if c.status == UNCHECKED else _STATUS[c.status] for c in res.checks]))
    findings = []
    for c in res.checks:
        if c.open:
            worst = c.open[0]
            more = f", and {len(c.open) - 1} more" if len(c.open) > 1 else ""
            findings.append(Finding(
                _STATUS[c.status], f"Board check {c.rule.id}: {c.rule.title}",
                f"{worst.nets_text}, {worst.where}: {worst.measured}, limit {worst.limit}{more}"))
    return sections, findings
