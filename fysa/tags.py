"""Aggressor / victim tags on extended nets, and aggressor suggestions.

A tag is saved against a net name (:attr:`ProjectFile.net_tags`) and covers
the whole extended net that net is in, so tagging either side of a series
resistor tags the signal. :func:`resolve_tags` turns the saved tags into one
tag per extended net, and reports conflicts (one member tagged aggressor,
another victim) and tags on nets the design no longer has.

:func:`suggest_aggressors` proposes digital aggressors from net names: SPI
(clock, data, chip select), QSPI and other clocks. Names on real boards fuse
the function with a channel or bus letter (``SCLKZ9``, ``MOSIZ5``,
``CS5_FLASH``), so the patterns match a function word at the start of a name
or after a separator; a short word such as ``CS`` must be followed by a
digit, a separator, the end, or a letter and a digit (``CS42``, ``CS_MCU``,
``CSB2``), so ``CSENSE`` is not taken.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from fysa.board import NET_SIGNAL, Board
from fysa.project_file import NET_TAGS, TAG_AGGRESSOR
from fysa.xnets import XnetResult

# (pattern, reason), tried at the start of the name and after each
# separator (an ``N`` / ``n`` active-low prefix is skipped there too). Soft
# start (SS) and SYNC are left out: on most boards they are regulator pins.
_AGGRESSOR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[QO]?SPI\d*(?:_|$)"), "SPI bus"),
    (re.compile(r"MOSI|MISO|SIMO|SOMI|COPI|CIPO|SD[IO](?:\d|_|$|[A-Z]\d)"), "SPI data"),
    (re.compile(r"CS(?:\d|_|$|[A-Z]\d)"), "SPI chip select"),
    (re.compile(r"S?CLK|SCK(?![A-Z])|[MB]CLK|LRCLK"), "clock"),
)
_SEP = re.compile(r"(?:^|[_\-./\\])N?")


@dataclass(frozen=True, slots=True)
class Suggestion:
    xnet: str
    net: str
    reason: str


def aggressor_reason(name: str) -> str | None:
    """Why *name* looks like a digital aggressor, or ``None``."""
    up = name.upper()
    starts = sorted({m.end() for m in _SEP.finditer(up)} | {0})
    for pattern, reason in _AGGRESSOR_PATTERNS:
        for i in starts:
            if pattern.match(up, i):
                return reason
    return None


def suggest_aggressors(board: Board, xnets: XnetResult,
                       already: dict[str, str] | None = None) -> list[Suggestion]:
    """Extended nets whose member net names look like SPI or clocks, skipping
    those already tagged (``already`` = :func:`resolve_tags` output)."""
    already = already or {}
    out: list[Suggestion] = []
    for x in xnets.xnets:
        if x.name in already:
            continue
        for n in x.nets:
            if board.net_role(n) != NET_SIGNAL:
                continue
            reason = aggressor_reason(n)
            if reason:
                out.append(Suggestion(xnet=x.name, net=n, reason=reason))
                break
    return out


@dataclass(frozen=True, slots=True)
class ResolvedTags:
    by_xnet: dict[str, str]
    conflicts: tuple[str, ...]
    unknown_nets: tuple[str, ...]
    #: Those of ``by_xnet`` picked by a net class or a name pattern, not a tag
    #: (:func:`fysa.signals.resolve_signals`).
    from_rules: frozenset[str] = frozenset()

    def of(self, xnet: str) -> str | None:
        return self.by_xnet.get(xnet)

    @property
    def aggressors(self) -> list[str]:
        return sorted(k for k, v in self.by_xnet.items() if v == TAG_AGGRESSOR)

    @property
    def victims(self) -> list[str]:
        return sorted(k for k, v in self.by_xnet.items() if v != TAG_AGGRESSOR)


def resolve_tags(net_tags: dict[str, str], xnets: XnetResult) -> ResolvedTags:
    """One tag per extended net. A conflicting extended net (members tagged
    both ways) gets no tag and is listed in ``conflicts``."""
    by_member = {n: x.name for x in xnets.xnets for n in x.nets}
    seen: dict[str, set[str]] = {}
    unknown: list[str] = []
    for net, tag in net_tags.items():
        if tag not in NET_TAGS:
            continue
        x = by_member.get(net)
        if x is None:
            unknown.append(net)
            continue
        seen.setdefault(x, set()).add(tag)
    by_xnet = {x: next(iter(t)) for x, t in seen.items() if len(t) == 1}
    conflicts = tuple(sorted(x for x, t in seen.items() if len(t) > 1))
    return ResolvedTags(by_xnet=by_xnet, conflicts=conflicts,
                        unknown_nets=tuple(sorted(unknown)))


def tag_xnet(net_tags: dict[str, str], xnets: XnetResult, xnet: str,
             tag: str | None) -> None:
    """Set (or with ``None`` clear) the tag of extended net *xnet* in
    ``net_tags``: the tag is stored on the extended net's name, and any tag
    on its other member nets is removed so it can't conflict."""
    x = next(x for x in xnets.xnets if x.name == xnet)
    for n in x.nets:
        net_tags.pop(n, None)
    if tag is not None:
        if tag not in NET_TAGS:
            raise ValueError(f"unknown net tag {tag!r}")
        net_tags[x.name] = tag
