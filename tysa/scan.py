"""The Phase 1 scan as one call: coupling between aggressors and victims,
and return-path checks on the aggressors (and on tagged victims).

Used by the CLI (``TYSA.py coupling``), the viewer's Coupling tab and the
report.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from tysa.board import Board, project_cache_dir
from tysa.coupling import ScanResult, ScanSettings, run_scan, segments_of
from tysa.project_file import ProjectFile
from tysa.return_path import ReturnIssue, ReturnSettings, check_segments
from tysa.viewer.copper import BoardCopper, load_or_build_copper
from tysa.xnets import XnetRules, build_extended_nets


@dataclass
class Phase1Result:
    coupling: ScanResult
    returns: list[ReturnIssue]
    checked: list[str]                 # signals whose return paths were checked


def run_phase1(board: Board, project: ProjectFile, *, copper: BoardCopper | None = None,
               settings: ScanSettings | None = None,
               return_settings: ReturnSettings | None = None,
               progress: Callable[[str], None] | None = None,
               use_cache: bool = True) -> Phase1Result:
    say = progress or (lambda _m: None)
    cache = project_cache_dir(board.path) if use_cache else None
    r = project.xnet_rules
    xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                 r.get("min_series_farad", 10e-9)))
    scan = run_scan(board, project, settings, cache_dir=cache, progress=say, xnets=xnets)
    if copper is None:
        say("Copper for the return-path checks…")
        copper = load_or_build_copper(board, cache)
    checked = list(scan.aggressors)
    if scan.victims_from != "all other signals":
        checked += scan.victims
    say(f"Checking return paths of {len(checked)} signals…")
    issues = check_segments(board, copper, segments_of(board, xnets, checked), return_settings)
    order = {"void": 0, "split crossing": 1, "layer change": 2}
    issues.sort(key=lambda i: (order.get(i.kind, 9), i.xnet, i.layer_id))
    return Phase1Result(coupling=scan, returns=issues, checked=checked)
