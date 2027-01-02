"""What the user changed in Board check, kept in the project file's
``board_check`` section: limits and the profile they came from, checks switched off, nets and parts sorted
by hand, and accepted findings."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from fysa.boardcheck.rules import RULES, Limit, rule

_KNOWN = {f"{r.id}.{k.key}" for r in RULES for k in r.limits}
_IDS = {r.id for r in RULES}


@dataclass
class Accepted:
    note: str
    #: The copper round the finding when it was accepted
    #: (:meth:`fysa.boardcheck.context.Context.fingerprint`).
    copper: str


def _text_map(d: Any) -> dict[str, str]:
    return {str(k): v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}


@dataclass
class CheckSetup:
    #: ``"S1.gap"`` -> the user's limit.
    limits: dict[str, float] = field(default_factory=dict)
    off: set[str] = field(default_factory=set)
    #: Extended net -> its group (:mod:`fysa.boardcheck.groups`).
    nets: dict[str, str] = field(default_factory=dict)
    #: Designator -> its kind (:mod:`fysa.boardcheck.parts`).
    parts: dict[str, str] = field(default_factory=dict)
    #: Finding key -> why it is accepted.
    accepted: dict[str, Accepted] = field(default_factory=dict)
    #: The profile the limits came from (:mod:`fysa.boardcheck.profiles`), "" for
    #: none. They may have been changed since, here or in the profile.
    profile: str = ""

    def limit(self, rule_id: str, key: str) -> float | None:
        mine = self.limits.get(f"{rule_id}.{key}")
        return mine if mine is not None else self.default(rule_id, key).value

    @staticmethod
    def default(rule_id: str, key: str) -> Limit:
        return next(x for x in rule(rule_id).limits if x.key == key)

    def is_yours(self, rule_id: str, key: str) -> bool:
        return f"{rule_id}.{key}" in self.limits

    def set_limit(self, rule_id: str, key: str, value: float | None) -> None:
        """*value*, or None for FYSA's own."""
        name = f"{rule_id}.{key}"
        if name not in _KNOWN:
            raise KeyError(name)
        if value is None:
            self.limits.pop(name, None)
        elif not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} can't be {value}")
        else:
            self.limits[name] = float(value)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.limits:
            out["limits"] = dict(sorted(self.limits.items()))
        if self.profile:
            out["profile"] = self.profile
        if self.off:
            out["off"] = sorted(self.off)
        if self.nets:
            out["nets"] = dict(sorted(self.nets.items()))
        if self.parts:
            out["parts"] = dict(sorted(self.parts.items()))
        if self.accepted:
            out["accepted"] = {k: {"note": a.note, "copper": a.copper}
                               for k, a in sorted(self.accepted.items())}
        return out

    @classmethod
    def from_dict(cls, d: Any) -> CheckSetup:
        """What can be used of *d*; the rest is dropped."""
        from fysa.boardcheck.groups import NET_GROUPS
        from fysa.boardcheck.parts import KINDS
        d = d if isinstance(d, dict) else {}
        s = cls()
        limits = d.get("limits")
        for k, v in (limits.items() if isinstance(limits, dict) else ()):
            if k in _KNOWN and isinstance(v, (int, float)) and not isinstance(v, bool) \
                    and math.isfinite(v) and v >= 0:
                s.limits[k] = float(v)
        if isinstance(d.get("profile"), str):
            s.profile = d["profile"]
        off = d.get("off")
        s.off = {x for x in off if x in _IDS} if isinstance(off, list) else set()
        s.nets = {k: v for k, v in _text_map(d.get("nets")).items() if v in NET_GROUPS}
        s.parts = {k: v for k, v in _text_map(d.get("parts")).items() if v in KINDS}
        acc = d.get("accepted")
        for k, v in (acc.items() if isinstance(acc, dict) else ()):
            if isinstance(v, dict) and isinstance(v.get("copper"), str):
                s.accepted[str(k)] = Accepted(str(v.get("note") or ""), v["copper"])
        return s

    @classmethod
    def of(cls, project) -> CheckSetup:
        return cls.from_dict(project.board_check if project is not None else None)
