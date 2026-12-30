"""Board check: geometry rules read from the finished layout.

:mod:`rules` lists the checks with their limits and where each limit comes
from, :mod:`setup` holds what the user changed (kept in the project),
:mod:`parts` and :mod:`groups` say which part and which net is what, and
:func:`run_board_check` runs the checks. No Qt here: the tab is
:mod:`fysa.viewer.board_check_tab`, the command :mod:`fysa.cli_check`.
"""
from fysa.boardcheck.model import (
    FAIL,
    PASS,
    UNCHECKED,
    WARN,
    BoardCheckResult,
    CheckResult,
    Finding,
)
from fysa.boardcheck.rules import GROUPS, RULES, Rule, rule
from fysa.boardcheck.run import run_board_check
from fysa.boardcheck.setup import CheckSetup

__all__ = ["FAIL", "GROUPS", "PASS", "RULES", "UNCHECKED", "WARN", "BoardCheckResult",
           "CheckResult", "CheckSetup", "Finding", "Rule", "rule", "run_board_check"]
