"""Run the checks."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping

from fysa.boardcheck import crosstalk, pairs, ports, power, reference, routing
from fysa.boardcheck.context import Check, Context
from fysa.boardcheck.model import FAIL, PASS, UNCHECKED, WARN, BoardCheckResult, CheckResult
from fysa.boardcheck.rules import RULES
from fysa.boardcheck.setup import CheckSetup

log = logging.getLogger(__name__)

CHECKS: dict[str, Check] = {
    **reference.CHECKS, **crosstalk.CHECKS, **routing.CHECKS, **pairs.CHECKS, **power.CHECKS,
    **ports.CHECKS}


def _one(text: str) -> str:
    """"1 pairs" as "1 pair"."""
    text = re.sub(r"\b1 ((?:\w+ )*?\w+?)ies\b", r"1 \1y", text)
    text = re.sub(r"\b1 ((?:\w+ )*?\w+?)s\b", r"1 \1", text)
    return re.sub(r"\b(1 \w+) are\b", r"\1 is", text)


def settle(r: CheckResult) -> None:
    """The check's verdict from its open findings."""
    have = {f.status for f in r.open}
    if FAIL in have or WARN in have:
        r.status = FAIL if FAIL in have else WARN
    elif r.missing or not r.looked_at:
        r.status = UNCHECKED
    else:
        r.status = PASS


def accept(c: Context, r: CheckResult) -> None:
    """Mark the findings the user accepted, unless the copper there changed."""
    for f in r.findings:
        f.copper = c.fingerprint(f)
        mine = c.setup.accepted.get(f.key)
        if mine is None:
            continue
        if mine.copper == f.copper:
            f.accepted = mine.note
        else:
            f.reopened = True


def run_board_check(board, project, *, xnets=None, copper=None, coupling=None,
                    page_verdicts: Mapping[str, str] | None = None,
                    only: Iterable[str] | None = None,
                    progress: Callable[[str], None] | None = None) -> BoardCheckResult:
    """Every check that is switched on (or those of *only*). *coupling*: the
    Coupling tab's scan, if there is one; *page_verdicts*: what the
    Interfaces pages say, by page."""
    from fysa.board import project_cache_dir
    from fysa.viewer.copper import load_or_build_copper
    from fysa.xnets import XnetRules, build_extended_nets
    say = progress or (lambda _m: None)
    setup = CheckSetup.of(project)
    if xnets is None:
        r = project.xnet_rules
        xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                     r.get("min_series_farad", 10e-9)))
    if copper is None:
        say("Copper for the board checks…")
        copper = load_or_build_copper(board, project_cache_dir(board.path))
    say("Sorting nets and parts…")
    c = Context(board, project, xnets, copper, setup, say, coupling)
    wanted = [r for r in RULES if r.id not in setup.off] if only is None else \
        [r for r in RULES if r.id in set(only)]
    out = BoardCheckResult([], [r for r in RULES if r.id in setup.off] if only is None else [])
    for i, r in enumerate(wanted):
        say(f"{r.id} {r.title} ({i + 1} of {len(wanted)})…")
        res = CheckResult(r, UNCHECKED)
        try:
            CHECKS[r.id](c, res)
        except Exception as exc:  # noqa: BLE001 - one check must not take the others with it
            log.exception("Board check %s", r.id)
            res.findings, res.looked_at, res.notes = [], "", []
            res.missing = [f"The check stopped with an error: {exc}"]
        for page in res.elsewhere:
            res.elsewhere[page] = (page_verdicts or {}).get(page, "")
        res.looked_at = _one(res.looked_at)
        res.missing, res.notes = [_one(x) for x in res.missing], [_one(x) for x in res.notes]
        accept(c, res)
        settle(res)
        out.checks.append(res)
    out.net_groups, out.part_kinds = dict(c.groups.of), dict(c.kinds)
    return out
