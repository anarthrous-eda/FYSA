"""USB, LVDS and MIPI links on a board: which differential pairs belong to one,
what each pair carries and what it runs between.

:func:`recognise` goes by the names of the nets (and by an interface profile in
the net class's name):

* **USB**: a pair with ``USB`` or ``SSTX``/``SSRX`` in its name. One with a
  direction (``TX``/``RX``) is a SuperSpeed lane, any other is D+/D-;
* **LVDS** has no standard net names, so a pair needs ``LVDS`` in its name or
  its class's, or to be named by the user;
* **MIPI**: ``MIPI``, ``CSI``, ``DSI``, ``DPHY`` or ``CAM``, then a clock or a
  data lane.

A pair is followed through its series parts (:mod:`fysa.xnets`) and through a
common-mode choke, a part in series with both legs, or a small part that has the
pair in at one side and out at the other. What else hangs on it, an
ESD protection part say, is an extra; a resistor from one leg to the other is a
termination.

The project's ``interfaces`` section corrects this (:class:`LinksSetup`).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fysa.sim.models import part_kind

TX, RX, DATA, CLOCK, NONE = "tx", "rx", "d", "clk", "none"
ROLES = "tx:0, rx:0, d:0, clk or none"

USB2, USB3, LVDS, MIPI = "usb2", "usb3", "lvds", "mipi"
#: What the board is to a USB 3 link.
WHOLE, PORT = "whole", "port"
#: Where an LVDS pair is terminated.
ON_BOARD, INSIDE = "board", "inside"

#: Most pins of a part taken to pass a pair straight through.
THROUGH_PINS = 12
#: Parts that carry both legs of a pair in series.
CHOKES = frozenset({"L", "FL", "FB", "CMC", "CM", "EMI", "T", "LF"})


@dataclass(frozen=True)
class Step:
    """One speed a link is held to."""
    number: int
    label: str
    full: str
    rate_bps: float
    #: The interface profile (:mod:`fysa.profiles`) with its guide limits.
    profile_id: str

    @property
    def nyquist_hz(self) -> float:
        return self.rate_bps / 2

    @property
    def profile(self):
        from fysa import profiles
        p = profiles.get(self.profile_id)
        assert p is not None
        return p


STEPS: dict[str, tuple[Step, ...]] = {
    USB2: (Step(1, "High speed", "USB 2.0 high speed (480 Mb/s)", 480e6, "usb2"),),
    USB3: (Step(1, "Gen 1", "USB 3.2 Gen 1 (5 Gb/s)", 5e9, "usb3_gen1"),
           Step(2, "Gen 2", "USB 3.2 Gen 2 (10 Gb/s)", 10e9, "usb3_gen2")),
    LVDS: (Step(1, "655 Mb/s", "655 Mb/s", 655e6, "lvds"),),
    MIPI: tuple(Step(k, f"{g:g} Gb/s", f"D-PHY, {g:g} Gb/s per lane", g * 1e9, "mipi_dphy")
                for k, g in enumerate((1.0, 1.5, 2.5, 4.5), 1))}


def steps_of(kind: str, setup: LinkSetup) -> tuple[Step, ...]:
    if kind == LVDS and setup.rate_bps:
        text = f"{setup.rate_bps / 1e6:g} Mb/s"
        return (Step(1, text, text, setup.rate_bps, "lvds"),)
    return STEPS[kind]


@dataclass(frozen=True)
class Role:
    kind: str
    lane: int = 0

    @property
    def text(self) -> str:
        return f"{self.kind}:{self.lane}" if self.kind in (TX, RX, DATA) else self.kind


def role_from_text(text: str) -> Role | None:
    kind, _, lane = text.strip().lower().partition(":")
    if kind in (CLOCK, NONE):
        return None if lane else Role(kind)
    if kind not in (TX, RX, DATA) or (lane and not (lane.isascii() and lane.isdigit())):
        return None
    return Role(kind, int(lane or 0))


# --- names -----------------------------------------------------------------------------

_USB = re.compile(r"USB|(?<![A-Z])SS_?[TR]X", re.I)
_WAY = re.compile(r"(?:(?<![A-Z])|SS_?)([TR])X[DPN]?_?(\d+)?(?![A-CE-MO-Z])", re.I)
_NOT_DATA = re.compile(r"CLK|CLOCK|REF|VBUS|(?<![A-Z])(?:I2C|SPI)", re.I)
_LVDS = re.compile(r"LVDS", re.I)
_MIPI = re.compile(r"(?<![A-Z])(?:MIPI|CSI|DSI|D[_-]?PHY|CAM)[_-]?\d*(?![A-Z])", re.I)
_CLOCK = re.compile(r"CLK|CLOCK|(?<![A-Z])CK?(?![A-Z])", re.I)
_LANE = re.compile(r"(?<![A-Z])(?:DATA|LANE|LN|D|L)?_?(\d+)", re.I)
_D = re.compile(r"(?<![A-Z])(?:DATA|D)(?![A-Z])", re.I)


#: What marks the positive leg, and the same in the negative one.
_POLARITY = ((re.compile(r"\+"), "-"), (re.compile(r"(?<![A-Za-z])P(?![A-Za-z])"), "N"),
             (re.compile(r"(?<=[Dd])P(?![A-Za-z])"), "M"),
             (re.compile(r"(?<=[DXKdxk])P(?![A-Za-z])"), "N"))


def pair_name(p: str, n: str) -> str:
    """The name the two legs share, without its sheet: what differs is taken
    out (``USB_D_P`` and ``USB_D_N``: ``USB_D``)."""
    p, n = p.rstrip("/").rsplit("/", 1)[-1], n.rstrip("/").rsplit("/", 1)[-1]
    a = 0
    while a < min(len(p), len(n)) and p[a] == n[a]:
        a += 1
    b = 0
    while b < min(len(p), len(n)) - a and p[-1 - b] == n[-1 - b]:
        b += 1
    head, tail = p[:a], p[len(p) - b:]
    if head.endswith(("_", "-")) and (not tail or tail[0] in "_-"):
        head = head[:-1]
    return head + tail


def _last(pattern: re.Pattern[str], name: str) -> re.Match[str] | None:
    found = list(pattern.finditer(name))
    return found[-1] if found else None


def _tidy(text: str, other: str) -> str:
    return text.strip("_-. ") or other


def parse_usb(name: str, profile: str = "") -> tuple[str, str, Role] | None:
    if not (_USB.search(name) or profile.startswith("usb")) or _NOT_DATA.search(name):
        return None
    m = _last(_WAY, name)
    if m is not None:
        stem = re.sub(r"[_-]?SS$", "", name[:m.start()], flags=re.I)
        return _tidy(stem, "USB"), USB3, Role(TX if m[1] in "Tt" else RX, int(m[2] or 0))
    if profile.startswith("usb3"):
        return None                     # a SuperSpeed class, but no direction in the name
    return _tidy(re.sub(r"(?<![A-Z])D(?:ATA)?(?![A-Z]).*$", "", name, flags=re.I), "USB"), \
        USB2, Role(DATA)


def parse_lvds(name: str, profile: str = "") -> tuple[str, str, Role] | None:
    m = _LVDS.search(name)
    if m is None and profile != "lvds":
        return None
    stem, rest = (name[:m.end()], name[m.end():]) if m is not None else ("", name)
    if c := _CLOCK.search(rest):
        return _tidy(stem or rest[:c.start()], "LVDS"), LVDS, Role(CLOCK)
    d = _LANE.search(rest)
    return _tidy(stem or rest[:d.start() if d else None], "LVDS"), LVDS, \
        Role(DATA, int(d[1]) if d else 0)


def parse_mipi(name: str, profile: str = "") -> tuple[str, str, Role] | None:
    m = _last(_MIPI, name)
    if m is None and profile != "mipi_dphy":
        return None
    stem, rest = (name[:m.end()], name[m.end():]) if m is not None else ("", name)
    c, d = _CLOCK.search(rest), _LANE.search(rest)
    if c is not None:
        return _tidy(stem or rest[:c.start()], "MIPI"), MIPI, Role(CLOCK)
    if d is None:
        d = _D.search(rest)
        return (_tidy(stem or rest[:d.start()], "MIPI"), MIPI, Role(DATA)) if d else None
    return _tidy(stem or rest[:d.start()], "MIPI"), MIPI, Role(DATA, int(d[1]))


@dataclass(frozen=True)
class Page:
    """A family of links with a page, a command and a report section."""
    id: str
    title: str
    kinds: tuple[str, ...]
    parse: Callable[[str, str], tuple[str, str, Role] | None]
    example: str


PAGES: dict[str, Page] = {p.id: p for p in (
    Page("usb", "USB", (USB2, USB3), parse_usb, "USB_D_P or USB_TX_P"),
    Page("lvds", "LVDS", (LVDS,), parse_lvds, "LVDS_D0_P, or a net class named LVDS"),
    Page("mipi", "MIPI", (MIPI,), parse_mipi, "CSI0_D0_P"))}
KIND_NAMES = {USB2: "USB 2.0", USB3: "USB 3.2", LVDS: "LVDS", MIPI: "MIPI D-PHY"}


# --- what the user sets ----------------------------------------------------------------

@dataclass
class LinkSetup:
    """What the user has set for one link (by its name)."""
    #: WHOLE or PORT (USB 3); "" is from the parts.
    board: str = ""
    #: This board's part of the whole channel's loss, 0 to 1 (USB 3).
    share: float | None = None
    #: The number of the step it has to run at; 0 is not set.
    want: int = 0
    #: Bits a second in each pair (LVDS).
    rate_bps: float | None = None
    #: Capacitance of each extra part (ESD protection), per line, farad.
    extra_f: float | None = None
    #: Skew the receiver allows between the clock and a data pair, seconds.
    skew_s: float | None = None
    #: ON_BOARD or INSIDE the receiver (LVDS); "" is not said.
    termination: str = ""


_LIMITS = {"share": (0.0, 1.0), "rate_bps": (1e6, 10e9), "extra_f": (0.0, 1e-9),
           "skew_s": (0.0, 1e-6)}


def number_ok(key: str, v: Any) -> bool:
    lo, hi = _LIMITS[key]
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo < v <= hi


@dataclass
class LinksSetup:
    """One page's part of the project file's ``interfaces`` section."""
    links: dict[str, LinkSetup] = field(default_factory=dict)
    #: Positive net -> ``{"n": negative net, "role": "d:0", "link": name}``. The
    #: negative net and the link are only there for a pair typed in by hand.
    pairs: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        links = {k: d for k, s in self.links.items()
                 if (d := {a: b for a, b in vars(s).items() if b not in (None, "", 0)})}
        if links:
            out["links"] = links
        if self.pairs:
            out["pairs"] = {k: dict(v) for k, v in self.pairs.items()}
        return out

    @classmethod
    def from_dict(cls, d: Any) -> LinksSetup:
        d = d if isinstance(d, dict) else {}
        links = {}
        for name, v in _dict(d.get("links")).items():
            if not isinstance(v, dict):
                continue
            s = LinkSetup()
            for k in _LIMITS:
                if number_ok(k, v.get(k)):
                    setattr(s, k, float(v[k]))
            if v.get("board") in (WHOLE, PORT):
                s.board = v["board"]
            if v.get("termination") in (ON_BOARD, INSIDE):
                s.termination = v["termination"]
            if v.get("want") in (1, 2, 3, 4) and not isinstance(v["want"], bool):
                s.want = int(v["want"])
            links[str(name)] = s
        pairs = {str(k): {str(a): str(b) for a, b in v.items()}
                 for k, v in _dict(d.get("pairs")).items()
                 if isinstance(v, dict) and role_from_text(str(v.get("role") or "")) is not None}
        return cls(links, pairs)

    @classmethod
    def of(cls, project, page: str) -> LinksSetup:
        return cls.from_dict(_dict(getattr(project, "interfaces", None)).get(page))

    def store(self, project, page: str) -> bool:
        """Put it in the project; whether that changed anything."""
        return store_section(project, page, self.to_dict())


def store_section(project, page: str, new: dict[str, Any]) -> bool:
    """Set *page*'s part of the project's ``interfaces`` section."""
    if new == (project.interfaces.get(page) or {}):
        return False
    project.interfaces = {k: v for k, v in (project.interfaces | {page: new}).items() if v}
    return True


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


# --- what the board has ----------------------------------------------------------------

@dataclass
class Hop:
    """One stretch of a pair between two parts with nothing but two-pin series
    parts on the way."""
    p_nets: tuple[str, ...]
    n_nets: tuple[str, ...]
    segments: list[tuple[str, str]]
    #: The nets are extended nets of their own (else a resistor between the
    #: legs has joined the two, and each leg is its one net).
    whole: bool = True
    a: str = ""
    b: str = ""

    @property
    def nets(self) -> tuple[str, ...]:
        return (*self.p_nets, *self.n_nets)


@dataclass
class PairRoute:
    role: Role
    kind: str
    #: The two leg names shown for it.
    nets: tuple[str, str]
    hops: list[Hop]
    ends: tuple[str, ...]
    #: Series capacitors: ``(designator, farad or None)``.
    caps: list[tuple[str, float | None]] = field(default_factory=list)
    #: Other series parts.
    others: list[str] = field(default_factory=list)
    #: Parts that hang on it and are not its ends.
    extras: list[str] = field(default_factory=list)
    #: Resistors between the legs: ``(designator, ohm or None)``.
    across: list[tuple[str, float | None]] = field(default_factory=list)

    @property
    def p_nets(self) -> tuple[str, ...]:
        return tuple(n for h in self.hops for n in h.p_nets)

    @property
    def n_nets(self) -> tuple[str, ...]:
        return tuple(n for h in self.hops for n in h.n_nets)

    @property
    def name(self) -> str:
        r = self.role
        if r.kind == CLOCK:
            return "Clock"
        if r.kind == DATA:
            return "D+/D-" if self.kind == USB2 else f"Data {r.lane}"
        return f"Lane {r.lane} {r.kind.upper()}"


@dataclass
class Link:
    name: str
    kind: str
    ends: tuple[str, ...]
    pairs: list[PairRoute]
    setup: LinkSetup
    connector: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def clock(self) -> PairRoute | None:
        return next((p for p in self.pairs if p.role.kind == CLOCK), None)

    @property
    def board(self) -> str:
        return self.setup.board or (PORT if self.connector else WHOLE)

    @property
    def steps(self) -> tuple[Step, ...]:
        return steps_of(self.kind, self.setup)


def _parts_on(board, nets) -> list:
    have = set(nets)
    return [c for c in board.components if c.fitted and any(p.net in have for p in c.pins)]


def _choke_between(board, h: Hop) -> list[tuple[str, tuple[str, str]]]:
    """``(designator, the two nets on its other side)`` of each choke at *h*."""
    out = []
    for c in _parts_on(board, h.nets):
        pins = [p for p in c.pins if p.net]
        if c.prefix not in CHOKES or len(pins) != 4:
            continue
        here = [p.net for p in pins if p.net in h.nets]
        far = [p.net for p in pins if p.net not in h.nets]
        if len(here) == 2 and len(set(here)) == 2 and len(set(far)) == 2 and \
                (here[0] in h.p_nets) != (here[1] in h.p_nets) and \
                all(board.net_role(n) == "signal" for n in far):
            out.append((c.designator, (far[0], far[1])))
    return out


def _named_pairs(page: Page, nets: set[str], in_class: dict[str, str]) -> list[tuple[str, str]]:
    """Pairs among *nets* that the design does not define as pairs, by names
    that differ only in their polarity, wherever in the name that is
    (``LVDS_P0`` and ``LVDS_N0``, ``CSI_CLK+_J`` and ``CSI_CLK-_J``)."""
    out = []
    for p in sorted(nets):
        for pos, neg in _POLARITY:
            n = next((x for m in pos.finditer(p)
                      if (x := p[:m.start()] + neg + p[m.end():]) in nets), None)
            if n is not None:
                if page.parse(pair_name(p, n), in_class.get(p, "")) is not None:
                    out.append((p, n))
                break
    return out


def _through(board, h: Hop, others: list[Hop]) -> list[tuple[str, Hop]]:
    """``(designator, hop)`` of each small part that leads *h* on to one of
    *others*: a protection part or a filter with the pair in at one side and out
    at the other."""
    out = []
    for c in _parts_on(board, h.nets):
        nets = {p.net for p in c.pins}
        filt = _is_filter(c.prefix)
        if len(c.pins) > (4 if filt else 1) * THROUGH_PINS or part_kind(c.designator) == "connector" or \
                not (nets & set(h.p_nets) and nets & set(h.n_nets)):
            continue
        out += [(c.designator, o) for o in others
                if nets & set(o.p_nets) and nets & set(o.n_nets)]
    return out


def _plain(stem: str) -> str:
    """A link's name without what marks the connector's side of a part."""
    return re.sub(r"_(?:J|CONN?|F|ESD|R)(?=_|$)", "", stem.upper())


def _is_filter(prefix: str) -> bool:
    return prefix in CHOKES or prefix.endswith("FL")


def _is_extra(designator: str, prefix: str) -> bool:
    return part_kind(designator) == "active" or prefix in ("TV", "TVS")


def _pick_ends(board, hops: list[Hop]) -> list[tuple[str, int]]:
    """The two parts the pair runs between, and the hop each is on: its largest
    IC and a connector, else its two largest parts. A diode is the last choice."""
    found: dict[str, tuple[int, int, bool]] = {}
    prefix = {c.designator: c.prefix for c in board.components}
    for k, h in enumerate(hops):
        for c in _parts_on(board, h.nets):
            nets = {p.net for p in c.pins}
            kind = part_kind(c.designator)
            if kind in ("active", "connector") and nets & set(h.p_nets) and nets & set(h.n_nets):
                found.setdefault(c.designator, (k, len(c.pins), kind == "connector"))
    size = sorted(found, key=lambda d: (prefix[d].startswith("D"), -found[d][1], d))
    chips = [d for d in size if not found[d][2]]
    jacks = [d for d in size if found[d][2]]
    return [(d, found[d][0]) for d in ([chips[0], jacks[0]] if chips and jacks
                                       else (chips or jacks)[:2])]


def _route(hops: list[Hop], links: dict[tuple[int, int], str], start: tuple[str, int],
           end: tuple[str, int]) -> list[Hop] | None:
    """The hops from one end to the other, each with the parts at its ends."""
    came: dict[int, int] = {start[1]: -1}
    todo = [start[1]]
    while todo:
        k = todo.pop(0)
        for a, b in links:
            if a == k and b not in came:
                came[b] = k
                todo.append(b)
    if end[1] not in came:
        return None
    path = [end[1]]
    while came[path[-1]] >= 0:
        path.append(came[path[-1]])
    path.reverse()
    for i, k in enumerate(path):
        hops[k].a = start[0] if i == 0 else links[path[i - 1], k]
        hops[k].b = end[0] if i == len(path) - 1 else links[k, path[i + 1]]
    return [hops[k] for k in path]


def recognise(board, project, page: Page, xnets) -> tuple[list[Link], list[str]]:
    """The board's links of *page*'s kinds, and what was left out and why."""
    from fysa.importers.netclasses import design_classes
    from fysa.pcie_links import parse_name
    from fysa.profiles import profile_for_name
    setup = LinksSetup.of(project, page.id)
    dc = design_classes(board)
    in_class = {n: q.id for cls, nets in dc.net_classes.items()
                if (q := profile_for_name(cls)) is not None for n in nets}
    of = {n: x for x in xnets.xnets for n in x.nets}
    typed = {k: v for k, v in setup.pairs.items() if k in of}
    jobs = [(d.positive, d.negative) for d in dc.diff_pairs]
    jobs += _named_pairs(page, set(of) - {n for j in jobs for n in j}, in_class)
    jobs += [(k, v["n"]) for k, v in typed.items()
             if v.get("n") in of and (k, v["n"]) not in jobs]
    hops: dict[tuple[str, str], Hop] = {}

    def hop(p: str, n: str) -> tuple[str, str]:
        whole = of[p] is not of[n]
        key = (of[p].name, of[n].name) if whole else (p, n)
        if whole and key[::-1] in hops:
            return key[::-1]
        h = hops.setdefault(key, Hop(of[p].nets if whole else (p,), of[n].nets if whole else (n,),
                                     [], whole))
        if (p, n) not in h.segments:
            h.segments.append((p, n))
        return key

    named: dict[tuple[str, str], tuple[str, str, Role, tuple[str, str]]] = {}
    for p, n in jobs:
        if p not in of or n not in of or p == n:
            continue
        cls = in_class.get(p) or in_class.get(n) or ""
        own = typed.get(p)
        pcie = cls.startswith("pcie") or parse_name(p) is not None
        got = None if pcie else page.parse(pair_name(p, n), cls)
        if own:
            role = role_from_text(own["role"])
            assert role is not None
            kind = page.kinds[0] if len(page.kinds) == 1 else USB3 if role.kind in (TX, RX) \
                else USB2
            got = (own.get("link") or (got[0] if got else page.title), kind, role)
        if got is None:
            continue
        key = hop(p, n)
        old = named.get(key)
        if old is None or own or len(p) < len(old[3][0]):
            if old is None or old[3][0] not in typed:
                named[key] = (*got, (p, n))

    prefix = {c.designator: c.prefix for c in board.components}
    links: dict[tuple[str, str, frozenset[str]], Link] = {}
    left: list[str] = []
    done: set[tuple[str, str]] = set()
    for first in sorted(named, key=lambda k: (len(named[k][3][0]), named[k][3])):
        if first in done:
            continue
        # Through the common-mode chokes to the rest of the pair.
        chain, joins = [first], {}
        for k, key in enumerate(chain):
            for part, (a, b) in _choke_between(board, hops[key]):
                if a not in of or b not in of:
                    continue
                far = next((x for x, h in hops.items() if a in h.nets and b in h.nets), None)
                far = far or hop(a, b)
                if far not in chain:
                    chain.append(far)
                joins[k, chain.index(far)] = joins[chain.index(far), k] = part
            # The same pair by name, on the other side of a part.
            what = (named[first][0].upper(), *named[first][1:3])
            rest = {x: hops[x] for x, v in named.items()
                    if x not in chain and v[1:3] == what[1:]}
            for part, h in _through(board, hops[key], list(rest.values())):
                far = next(x for x, o in rest.items() if o is h)
                # Two links can meet in one part: only a filter may rename a pair.
                if _plain(named[far][0]) != _plain(what[0]) and not _is_filter(prefix[part]):
                    continue
                if far not in chain:
                    chain.append(far)
                joins[k, chain.index(far)] = joins[chain.index(far), k] = part
        done.update(chain)
        stem, kind, role, shown = named[first]
        if role.kind == NONE:
            continue
        run = [hops[k] for k in chain]
        ends = _pick_ends(board, run)
        what = f"{shown[0]} / {shown[1]}"
        if len(ends) < 2:
            left.append(f"{what}: reaches " + (f"only {ends[0][0]}" if ends else "no part")
                        + ", so it has no far end")
            continue
        path = _route(run, joins, ends[0], ends[1])
        if path is None:
            left.append(f"{what}: {ends[0][0]} and {ends[1][0]} are not joined")
            continue
        pair = PairRoute(role, kind, shown, path, (ends[0][0], ends[1][0]))
        _describe(board, of, pair)
        key = (stem.upper(), kind, frozenset(pair.ends))
        link = links.get(key)
        if link is None:
            jack = next((d for d in pair.ends if part_kind(d) == "connector"), "")
            link = links[key] = Link(stem, kind, pair.ends, [], LinkSetup(), jack)
        if any(p.role == role for p in link.pairs):
            left.append(f"{what}: a second {pair.name} of {stem}; the first is checked")
            continue
        link.pairs.append(pair)
    out = sorted(links.values(), key=lambda k: (k.name, k.kind, k.ends))
    names = {k.name: {x.kind for x in out if x.name == k.name} for k in out}
    for link in out:
        if len(names[link.name]) > 1:
            link.name = f"{link.name} {KIND_NAMES[link.kind]}"
    all_names = [k.name for k in out]
    for link in out:
        if all_names.count(link.name) > 1:
            link.name = f"{link.name} ({' - '.join(link.ends)})"
    for link in out:
        link.setup = setup.links.get(link.name) or LinkSetup()
        link.pairs.sort(key=lambda p: (p.role.kind != CLOCK, p.role.lane, p.role.kind != TX))
    return out, left


def _describe(board, of, pair: PairRoute) -> None:
    """Fill in the parts along *pair*."""
    from fysa.xnets import part_value
    nets_p, nets_n = set(pair.p_nets), set(pair.n_nets)
    series: dict[str, Any] = {}
    for h in pair.hops:
        for x in ((of[h.p_nets[0]], of[h.n_nets[0]]) if h.whole else ()):
            series.update({k.designator: k for k in x.links})
    pair.caps = [(d, k.value) for d, k in series.items() if k.kind == "C"]
    between = [h.b for h in pair.hops[:-1]]
    prefix = {c.designator: c.prefix for c in board.components}
    chokes = [d for d in between if _is_filter(prefix[d]) or not _is_extra(d, prefix[d])]
    pair.others = [d for d, k in series.items() if k.kind != "C"] + chokes
    for c in _parts_on(board, (*nets_p, *nets_n)):
        d = c.designator
        nets = [p.net for p in c.pins if p.net]
        if c.prefix == "R" and len(nets) == 2 and set(nets) & nets_p and set(nets) & nets_n:
            pair.across.append((d, part_value(c)))
        elif d not in pair.ends and d not in chokes and _is_extra(d, c.prefix):
            pair.extras.append(d)
