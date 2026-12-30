"""What a board check gives back."""
from __future__ import annotations

from dataclasses import dataclass, field

from fysa.boardcheck.rules import Rule, rule

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
UNCHECKED = "UNCHECKED"
_ORDER = {FAIL: 0, WARN: 1, PASS: 2, UNCHECKED: 3}


@dataclass
class Finding:
    """One place, or one group of repeats, that breaks a rule."""
    rule_id: str
    status: str
    nets: tuple[str, ...]
    x: float
    y: float
    measured: str
    limit: str
    source: str
    detail: str = ""
    parts: tuple[str, ...] = ()
    layers: tuple[str, ...] = ()
    #: Every place of the group; the first is ``(x, y)``.
    spots: list[tuple[float, float]] = field(default_factory=list)
    #: Copper to mark on the board, as polylines.
    lines: list[tuple[tuple[float, float], ...]] = field(default_factory=list)
    #: How far past the limit, for sorting (larger is worse).
    badness: float = 0.0
    #: The note it was accepted with (None: open).
    accepted: str | None = None
    #: The copper round it, for accepting it (:class:`fysa.boardcheck.setup.Accepted`).
    copper: str = ""
    #: It was accepted, and the copper there has changed since.
    reopened: bool = False

    def __post_init__(self) -> None:
        if not self.spots:
            self.spots = [(self.x, self.y)]

    @property
    def rule(self) -> Rule:
        return rule(self.rule_id)

    @property
    def key(self) -> str:
        """The same on every run while the finding stays where it is."""
        return "|".join((self.rule_id, ",".join(sorted(self.nets)), ",".join(sorted(self.parts)),
                         f"{self.x:.2f},{self.y:.2f}"))

    @property
    def where(self) -> str:
        parts = ", ".join(self.parts[:3]) + (" …" if len(self.parts) > 3 else "")
        at = f"({self.x:.2f}, {self.y:.2f})"
        more = f" and {len(self.spots) - 1} more" if len(self.spots) > 1 else ""
        return " ".join(x for x in (parts, ", ".join(self.layers), at + more) if x)

    @property
    def nets_text(self) -> str:
        shown = ", ".join(self.nets[:3])
        return shown + (f" and {len(self.nets) - 3} more" if len(self.nets) > 3 else "")


@dataclass
class CheckResult:
    rule: Rule
    status: str
    findings: list[Finding] = field(default_factory=list)
    #: What was looked at: "12 pairs", "3 nets".
    looked_at: str = ""
    #: Why nothing could be checked.
    missing: list[str] = field(default_factory=list)
    #: What was left out while the rest was checked, and other remarks.
    notes: list[str] = field(default_factory=list)
    #: Verdicts another tab gives in this check's place: page -> verdict.
    elsewhere: dict[str, str] = field(default_factory=dict)

    @property
    def open(self) -> list[Finding]:
        return [f for f in self.findings if f.accepted is None]

    @property
    def remarks(self) -> str:
        """Why it was not checked, or what was looked at and left out."""
        if self.missing:
            return " ".join([*self.missing, *self.notes])
        return ". ".join(x for x in (self.looked_at, " ".join(self.notes)) if x)


@dataclass
class BoardCheckResult:
    checks: list[CheckResult]
    #: Checks the user switched off.
    off: list[Rule] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Extended net -> (group, why); what the checks took each net for.
    net_groups: dict[str, tuple[str, str]] = field(default_factory=dict)
    part_kinds: dict[str, str] = field(default_factory=dict)

    @property
    def findings(self) -> list[Finding]:
        """Every finding, open before accepted, worst first."""
        out = [f for c in self.checks for f in c.findings]
        order = {c.rule.id: i for i, c in enumerate(self.checks)}
        return sorted(out, key=lambda f: (f.accepted is not None, _ORDER[f.status],
                                          order[f.rule_id], -f.badness))

    @property
    def open(self) -> list[Finding]:
        return [f for f in self.findings if f.accepted is None]

    def count(self, status: str) -> int:
        return sum(1 for c in self.checks if c.status == status)

    @property
    def verdict(self) -> str:
        have = {c.status for c in self.checks}
        return next((s for s in (FAIL, WARN, PASS) if s in have), UNCHECKED)
