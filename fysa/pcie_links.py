"""PCI Express links on a board: which pairs are lanes, which way each goes, and
what each runs between.

A pair is a lane's when a net or net class name says PCIe (``PCIE``, ``PCI_E``,
``PEX``, ``PEG``) and the net name has a direction (``TX``/``RX``,
``PET``/``PER``, ``HSO``/``HSI``), or when it has a connector's own lane name
(``PETp0``, ``PERn3``). A pair with ``CLK`` in its name is a reference clock. A
pair is followed through its AC coupling capacitors (:mod:`fysa.xnets`), so
both sides of the capacitors are one pair.

The project's ``pcie`` section corrects this (:class:`PcieSetup`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from fysa.sim.models import part_kind

TX, RX, CLOCK, NONE = "tx", "rx", "clk", "none"

_PCIE = re.compile(r"(?<![A-Z])(?:PCI[_-]?E(?:X|XP|XPRESS)?|PEX|PEG)(?![A-DF-SU-Z])", re.I)
_CONNECTOR = re.compile(r"(?<![A-Z])PE([TR])[PN]?_?(\d+)", re.I)
_DIRECTION = re.compile(r"(?<![A-Z])(PET|PER(?!ST)|TX|RX|HSO|HSI)[DPN]?_?(?:[PN](?![A-Z]))?_?(\d+)?", re.I)
_LANE = re.compile(r"(?:LANE|LN|(?<![A-Z])L)_?(\d+)_?$", re.I)
_CLOCK = re.compile(r"CLK|CLOCK|REFCK", re.I)
_SENDS = {"PET": TX, "TX": TX, "HSO": TX, "PER": RX, "RX": RX, "HSI": RX}

#: What the board is to a link (:data:`fysa.sim.pcie.ALLOWED` has the loss of
#: each): all of it, the board with the slot, or the card.
WHOLE, SYSTEM, CARD = "whole", "system", "card"


@dataclass(frozen=True)
class Role:
    """What a pair is: ``tx:0``, ``rx:3``, ``clk`` or ``none``."""
    kind: str
    lane: int = 0

    @property
    def text(self) -> str:
        return f"{self.kind}:{self.lane}" if self.kind in (TX, RX) else self.kind


def role_from_text(text: str) -> Role | None:
    kind, _, lane = text.strip().lower().partition(":")
    if kind in (CLOCK, NONE):
        return None if lane else Role(kind)
    if kind not in (TX, RX) or (lane and not lane.isdecimal()):
        return None
    return Role(kind, int(lane or 0))


def parse_name(name: str, says_pcie: bool = False) -> tuple[str, Role] | None:
    """``(the link's part of the name, role)`` of one leg of a pair by its net
    name, or ``None``. *says_pcie*: its net class already says it is PCIe."""
    text = re.split(r"[/.]", name.strip("/."))[-1] or name
    c = _CONNECTOR.search(text)
    p = _PCIE.search(name)
    if not (says_pcie or p or c):
        return None
    if _CLOCK.search(text):
        return "PCIe", Role(CLOCK)
    if c and not p:
        return "PCIe", Role(TX if c[1].upper() == "T" else RX, int(c[2]))
    found = list(_DIRECTION.finditer(text))
    if not found:
        return None
    d = found[-1]
    before = text[:d.start()]
    lane = d[2]
    if lane is None and (m := _LANE.search(before)):
        lane, before = m[1], before[:m.start()]
    if lane is None and (m := re.match(r"_?(\d+)(?=[_PN]|$)", text[d.end():], re.I)):
        lane = m[1]
    return before.strip("_- ") or "PCIe", Role(_SENDS[d[1].upper()], int(lane or 0))


@dataclass
class LinkSetup:
    """What the user has set for one link (by its name)."""
    board: str = ""                    # WHOLE, SYSTEM or CARD; "" is from the parts
    #: This board's part of the whole channel's loss, 0 to 1.
    share: float | None = None
    #: The generation it has to run at; 0 is not set.
    want: int = 0


@dataclass
class PcieSetup:
    """The project file's ``pcie`` section."""
    links: dict[str, LinkSetup] = field(default_factory=dict)
    #: Positive net -> ``{"n": negative net, "role": "tx:0", "link": name}``.
    #: The negative net and link are only there for a pair typed in by hand.
    pairs: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        links = {}
        for name, s in self.links.items():
            d: dict[str, Any] = {}
            if s.board:
                d["board"] = s.board
            if s.share is not None:
                d["share"] = s.share
            if s.want:
                d["want"] = s.want
            if d:
                links[name] = d
        if links:
            out["links"] = links
        if self.pairs:
            out["pairs"] = {k: dict(v) for k, v in self.pairs.items()}
        return out

    @classmethod
    def from_dict(cls, d: Any) -> PcieSetup:
        d = d if isinstance(d, dict) else {}
        links = {}
        for name, v in (d.get("links") or {}).items():
            if not isinstance(v, dict):
                continue
            share, want, board = v.get("share"), v.get("want"), str(v.get("board") or "")
            ok = isinstance(share, (int, float)) and not isinstance(share, bool) and 0 < share <= 1
            links[str(name)] = LinkSetup(
                board if board in (WHOLE, SYSTEM, CARD) else "", float(share) if ok else None,
                want if isinstance(want, int) and 1 <= want <= 5 else 0)
        pairs = {str(k): {str(a): str(b) for a, b in v.items()}
                 for k, v in (d.get("pairs") or {}).items()
                 if isinstance(v, dict) and role_from_text(str(v.get("role") or "")) is not None}
        return cls(links, pairs)

    @classmethod
    def of(cls, project) -> PcieSetup:
        return cls.from_dict(getattr(project, "pcie", None) if project is not None else None)


@dataclass
class LanePair:
    """One pair, through its series parts. ``ends`` are the two parts it runs
    between, a connector last."""
    role: Role
    p_nets: tuple[str, ...]
    n_nets: tuple[str, ...]
    #: The pair of nets on each side of the capacitors.
    segments: list[tuple[str, str]]
    ends: tuple[str, ...]
    #: Series capacitors: ``(designator, farad or None)``.
    caps: list[tuple[str, float | None]]
    #: Other series parts (resistors, filters).
    others: list[str]
    #: The two leg names shown for it: the shortest with the role in them.
    nets: tuple[str, str]

    @property
    def name(self) -> str:
        if self.role.kind == CLOCK:
            return "Reference clock"
        return f"Lane {self.role.lane} {self.role.kind.upper()}"


@dataclass
class Link:
    name: str
    ends: tuple[str, ...]
    pairs: list[LanePair]
    clock: LanePair | None
    setup: LinkSetup
    connector: str = ""                 # the end that is a connector, if one is
    notes: list[str] = field(default_factory=list)

    @property
    def lanes(self) -> dict[int, dict[str, LanePair]]:
        out: dict[int, dict[str, LanePair]] = {}
        for p in self.pairs:
            out.setdefault(p.role.lane, {})[p.role.kind] = p
        return dict(sorted(out.items()))

    @property
    def width(self) -> int:
        """Lanes from 0 up with both directions."""
        n = 0
        while set(self.lanes.get(n, {})) >= {TX, RX}:
            n += 1
        return n

    @property
    def board(self) -> str:
        """What the board is to this link: as set, else from its ends."""
        return self.setup.board or (SYSTEM if self.connector else WHOLE)


def _ends(board, p_nets, n_nets) -> list[str]:
    """The parts on both legs, connectors last, then those with most
    pins first."""
    legs = []
    for nets in (set(p_nets), set(n_nets)):
        legs.append({c.designator for c in board.components
                     if c.fitted and part_kind(c.designator) in ("active", "connector")
                     and any(p.net in nets for p in c.pins)})
    size = {c.designator: len(c.pins) for c in board.components}
    return sorted(legs[0] & legs[1], key=lambda d: (part_kind(d) == "connector", -size[d], d))


def recognise(board, setup: PcieSetup, xnets) -> tuple[list[Link], list[str]]:
    """The board's PCIe links, and what was left out and why."""
    from fysa.importers.netclasses import design_classes
    from fysa.profiles import profile_for_name
    dc = design_classes(board)
    in_class = {n for cls, nets in dc.net_classes.items()
                if (q := profile_for_name(cls)) is not None and q.id.startswith("pcie")
                for n in nets}
    of = {n: x for x in xnets.xnets for n in x.nets}
    typed = {k: v for k, v in setup.pairs.items() if k in of}
    jobs = [(d.positive, d.negative) for d in dc.diff_pairs]
    jobs += [(k, v["n"]) for k, v in typed.items()
             if v.get("n") in of and (k, v["n"]) not in jobs]
    segments: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for p, n in jobs:
        if p in of and n in of and of[p] is not of[n]:
            segments.setdefault((of[p].name, of[n].name), []).append((p, n))
    links: dict[tuple[str, frozenset[str]], Link] = {}
    clocks: list[LanePair] = []
    left: list[str] = []
    for segs in segments.values():
        xp, xn = of[segs[0][0]], of[segs[0][1]]
        segs.sort(key=lambda s: (len(s[0]), s))         # PCIE_TX0_P before PCIE_TX0_C_P
        own = next((typed[p] for p, _n in segs if p in typed), None)
        named = None
        shown = segs[0]
        for p, n in segs:
            got = parse_name(p, p in in_class or n in in_class)
            if got is not None:
                named, shown = got, (p, n)
                break
        role = role_from_text(own["role"]) if own else (named[1] if named else None)
        if role is None or role.kind == NONE:
            continue
        ends = _ends(board, xp.nets, xn.nets)
        caps = [(k.designator, k.value) for x in (xp, xn) for k in x.links if k.kind == "C"]
        pair = LanePair(role, xp.nets, xn.nets, segs, tuple(ends[:2]), caps,
                        [k.designator for x in (xp, xn) for k in x.links if k.kind != "C"], shown)
        if role.kind == CLOCK:
            clocks.append(pair)
            continue
        if len(ends) < 2:
            left.append(f"{shown[0]} / {shown[1]}: reaches "
                        + (f"only {ends[0]}" if ends else "no part") + ", so it has no far end")
            continue
        stem = (own or {}).get("link") or (named[0] if named else "PCIe")
        key = (stem.upper(), frozenset(pair.ends))
        link = links.get(key)
        if link is None:
            jack = next((d for d in pair.ends if part_kind(d) == "connector"), "")
            link = links[key] = Link(stem, pair.ends, [], None, LinkSetup(), jack)
        if len(ends) > 2:
            link.notes.append(f"{pair.name}: also reaches {', '.join(ends[2:])}. It is checked "
                              f"from {ends[0]} to {ends[1]}.")
        if role.kind in link.lanes.get(role.lane, {}):
            left.append(f"{shown[0]} / {shown[1]}: a second {pair.name} of {stem}; the first is "
                        "checked")
            continue
        link.pairs.append(pair)
    out = sorted(links.values(), key=lambda k: (k.name, k.ends))
    names = [k.name for k in out]
    for link in out:
        if names.count(link.name) > 1:
            link.name = f"{link.name} ({' - '.join(link.ends)})"
        link.setup = setup.links.get(link.name) or LinkSetup()
        link.pairs.sort(key=lambda p: (p.role.lane, p.role.kind != TX))
        link.clock = next((c for c in clocks if set(c.ends) == set(link.ends)), None) or next(
            (c for c in clocks if set(c.ends) & set(link.ends)), None)
    return out, left
