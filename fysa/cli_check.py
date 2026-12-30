"""``FYSA.py check DESIGN``: the board check (:mod:`fysa.boardcheck`), its
geometry rules read from the layout.

    python FYSA.py check DESIGN                     what breaks a rule
    python FYSA.py check DESIGN --all               every check, and why one could not be judged
    python FYSA.py check DESIGN --rules             the checks, their limits and sources
    python FYSA.py check DESIGN --only S1 --only X2
    python FYSA.py check DESIGN --limit X2.height=2 --off R1 --save
"""
from __future__ import annotations

import argparse
import sys

from fysa.boardcheck import FAIL, RULES, UNCHECKED, WARN, CheckSetup, rule, run_board_check
from fysa.project_file import ProjectFile

IDS = [r.id for r in RULES]


def add_parser(design_cmd) -> None:
    sp = design_cmd("check", "Board check: geometry rules for reference, spacing, routing, "
                             "pairs, supplies and connectors")
    sp.add_argument("--only", action="append", default=[], metavar="ID",
                    help="Run only this check, such as S1 (repeatable)")
    sp.add_argument("--off", action="append", default=[], metavar="ID",
                    help="Leave a check out (repeatable)")
    sp.add_argument("--on", action="append", default=[], metavar="ID",
                    help="Put a check back that the project leaves out (repeatable)")
    sp.add_argument("--limit", action="append", default=[], metavar="ID.KEY=VALUE",
                    help="Your own limit, such as X2.height=2; no value goes back to FYSA's own "
                         "(repeatable; --rules lists the keys)")
    sp.add_argument("--all", action="store_true",
                    help="List every check, with what it looked at or why it was not judged")
    sp.add_argument("--rules", action="store_true",
                    help="List the checks, their limits and where those come from; run nothing")
    sp.add_argument("--save", action="store_true",
                    help="Keep --off, --on and --limit in the project file")
    sp.add_argument("--json", action="store_true",
                    help="Print the full result as JSON (progress stays on stderr)")
    sp.add_argument("--fail-exit", action="store_true",
                    help="Exit with status 1 when a check fails or warns")


def _id(text: str) -> str:
    if text.upper() not in IDS:
        raise SystemExit(f"FYSA: no check named {text!r}; --rules lists them")
    return text.upper()


def apply_options(project: ProjectFile, args: argparse.Namespace) -> bool:
    """The options into the project; True when they changed it."""
    before = project.board_check
    setup = CheckSetup.of(project)
    setup.off |= {_id(x) for x in args.off}
    setup.off -= {_id(x) for x in args.on}
    for text in args.limit:
        name, eq, value = text.partition("=")
        rule_id, dot, key = name.strip().partition(".")
        if not eq or not dot:
            raise SystemExit(f"FYSA: --limit takes ID.KEY=VALUE, not {text!r}")
        rule_id = _id(rule_id)
        keys = [k.key for k in rule(rule_id).limits]
        if key not in keys:
            raise SystemExit(f"FYSA: {rule_id} has no limit {key!r}; it has "
                             + (", ".join(keys) or "none"))
        try:
            setup.set_limit(rule_id, key, float(value) if value.strip() else None)
        except ValueError:
            raise SystemExit(f"FYSA: {value!r} is not a limit for {rule_id}.{key}") from None
    project.board_check = setup.to_dict()
    return project.board_check != before


def rules_text(setup: CheckSetup) -> str:
    out = []
    group = ""
    for r in RULES:
        if r.group != group:
            group = r.group
            out += ["", group]
        out.append(f"  {r.id:<4}{r.title}" + ("  (switched off)" if r.id in setup.off else ""))
        out.append(f"      {r.about}")
        for k in r.limits:
            v = setup.limit(r.id, k.key)
            source = "yours" if setup.is_yours(r.id, k.key) else k.source
            out.append(f"      {r.id}.{k.key} = {'none' if v is None else f'{v:.4g}'} {k.unit}  "
                       f"{k.label} ({source})")
    return "\n".join(out[1:])


def result_text(res, every: bool = False) -> str:
    out: list[str] = []
    for f in res.open:
        out.append(f"{f.status:<5}{f.rule_id:<4}{f.rule.title}: {f.nets_text}, {f.where}")
        out.append(f"         {f.measured}; limit {f.limit} ({f.source})")
        if f.detail:
            out.append(f"         {f.detail}")
    if not res.open:
        out.append("Nothing breaks a rule that could be judged.")
    accepted = len(res.findings) - len(res.open)
    if accepted:
        out.append(f"Findings accepted before: {accepted}")
    if every:
        out.append("")
        for c in res.checks:
            text = " ".join([c.looked_at, *c.missing, *c.notes]).strip()
            out.append(f"{c.status:<10}{c.rule.id:<4}{c.rule.title}" + (f": {text}" if text else ""))
        out += [f"{'OFF':<10}{r.id:<4}{r.title}" for r in res.off]
    out.append("")
    out.append(f"Checks: {res.count(FAIL)} failed, {res.count(WARN)} with a warning, "
               f"{res.count('PASS')} passed, {res.count(UNCHECKED)} not checked"
               + (f", {len(res.off)} switched off" if res.off else "")
               + ("" if every else ". --all lists them"))
    return "\n".join(out)


def result_doc(res) -> dict:
    return {
        "verdict": res.verdict,
        "checks": [{"id": c.rule.id, "title": c.rule.title, "group": c.rule.group,
                    "status": c.status, "looked_at": c.looked_at, "missing": c.missing,
                    "notes": c.notes, "judged_on_page": sorted(c.elsewhere)}
                   for c in res.checks],
        "findings": [{"check": f.rule_id, "status": f.status, "nets": list(f.nets),
                      "parts": list(f.parts), "x_mm": f.x, "y_mm": f.y, "where": f.where,
                      "measured": f.measured, "limit": f.limit, "source": f.source,
                      "detail": f.detail, "accepted": f.accepted} for f in res.findings],
        "switched_off": [r.id for r in res.off],
        "net_groups": {n: {"group": g, "why": why} for n, (g, why) in res.net_groups.items()},
        "part_types": dict(res.part_kinds)}


def cmd_check(board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed and to be saved, anything flagged)``."""
    from fysa import cli_json
    from fysa.cli_sim import _attach_copper, _xnets
    changed = apply_options(project, args) and args.save
    setup = CheckSetup.of(project)
    if args.rules:
        if args.json:
            return cli_json.dumps(cli_json.header("check", board) | {"rules": [
                {"id": r.id, "title": r.title, "group": r.group, "about": r.about,
                 "advice": r.advice, "off": r.id in setup.off,
                 "limits": [{"key": k.key, "label": k.label, "unit": k.unit,
                             "value": setup.limit(r.id, k.key),
                             "source": "yours" if setup.is_yours(r.id, k.key) else k.source}
                            for k in r.limits]} for r in RULES]}), changed, False
        return rules_text(setup), changed, False
    only = [_id(x) for x in args.only] or None
    _attach_copper(board)
    res = run_board_check(board, project, xnets=_xnets(board, project), only=only,
                          progress=lambda m: print(m, file=sys.stderr))
    flagged = res.verdict in (FAIL, WARN)
    if args.json:
        return cli_json.dumps(cli_json.header("check", board) | result_doc(res)), changed, flagged
    return result_text(res, args.all), changed, flagged
