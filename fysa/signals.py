"""Signals chosen by rule: aggressor and victim net classes and name patterns.

Tagging nets one by one does not scale to a board with dozens of buses and
a hundred sensitive inputs. A project can instead say "the aggressors are
the nets of these classes" and "the victims are the nets matching these
patterns"; the rules are kept in the project file
(``signal_rules``) and combined with any tags by :func:`resolve_signals`,
where a signal's own tag comes before a rule.

Patterns are shell wildcards with character ranges (``SIG_[0-3]?_*``) or
regular expressions prefixed ``re:``. Classes come from the design
(:mod:`fysa.importers.netclasses`).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from fysa.importers.netclasses import design_classes, match_nets
from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM
from fysa.tags import ResolvedTags, resolve_tags


def _strings(v: Any) -> tuple[str, ...]:
    if isinstance(v, str):
        v = v.replace(";", ",").split(",")
    return tuple(s.strip() for s in (v or ()) if str(s).strip())


@dataclass(frozen=True)
class SignalRules:
    aggressor_classes: tuple[str, ...] = field(default_factory=tuple)
    aggressor_patterns: tuple[str, ...] = field(default_factory=tuple)
    victim_classes: tuple[str, ...] = field(default_factory=tuple)
    victim_patterns: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> SignalRules:
        d = d or {}
        return cls(_strings(d.get("aggressor_classes")), _strings(d.get("aggressor_patterns")),
                   _strings(d.get("victim_classes")), _strings(d.get("victim_patterns")))

    def to_dict(self) -> dict[str, list[str]]:
        return {"aggressor_classes": list(self.aggressor_classes),
                "aggressor_patterns": list(self.aggressor_patterns),
                "victim_classes": list(self.victim_classes),
                "victim_patterns": list(self.victim_patterns)}

    @property
    def empty(self) -> bool:
        return not (self.aggressor_classes or self.aggressor_patterns
                    or self.victim_classes or self.victim_patterns)


def rule_nets(board, rules: SignalRules) -> tuple[list[str], list[str]]:
    """Member nets of the rules: ``(aggressor nets, victim nets)``."""
    if rules.empty:
        return [], []
    nets = [n for n in board.nets if board.net_role(n) == "signal"]
    known = set(nets)
    dc = design_classes(board) if (rules.aggressor_classes or rules.victim_classes) else None

    def pick(classes: tuple[str, ...], patterns: tuple[str, ...]) -> list[str]:
        out: list[str] = []
        if dc is not None:
            for c in classes:
                out += [n for n in dc.nets_in(c) if n in known]
        out += match_nets(nets, patterns)
        return list(dict.fromkeys(out))
    return (pick(rules.aggressor_classes, rules.aggressor_patterns),
            pick(rules.victim_classes, rules.victim_patterns))


def rule_xnets(board, xnets, rules: SignalRules) -> tuple[list[str], list[str]]:
    """The extended nets holding the rules' nets: ``(aggressors, victims)``."""
    a, v = rule_nets(board, rules)

    def to_x(nets: list[str]) -> list[str]:
        out = []
        for n in nets:
            try:
                out.append(xnets.of(n).name)
            except KeyError:
                continue
        return list(dict.fromkeys(out))
    return to_x(a), to_x(v)


def resolve_signals(board, xnets, net_tags: dict[str, str], rules: SignalRules) -> ResolvedTags:
    """Every aggressor and victim: the tags, then the rules' signals that have
    no tag of their own. A signal tagged both ways stays out, whatever a rule
    says; one that rules pick for both sides is an aggressor."""
    tags = resolve_tags(net_tags, xnets)
    if rules.empty:
        return tags
    aggs, vics = rule_xnets(board, xnets, rules)
    decided = {*tags.by_xnet, *tags.conflicts}
    ruled = {x: t for names, t in ((vics, TAG_VICTIM), (aggs, TAG_AGGRESSOR))
             for x in names if x not in decided}
    return replace(tags, by_xnet={**tags.by_xnet, **ruled}, from_rules=frozenset(ruled))
