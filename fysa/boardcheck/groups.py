"""Which nets each check applies to.

Every signal (an extended net) goes in one group:

* **high-speed pair**: a differential pair FYSA finds, unless its name says
  it is a slow one (current sense, CAN, audio ...);
* **critical**: clocks, SPI, DDR, and anything tagged as an aggressor;
* **sensitive**: anything tagged as a victim;
* **other**: the rest, which most checks skip.

A net that reaches a connector's pin is a connector net besides. The user
can put any signal in another group.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from fysa.board import NET_SIGNAL, Board
from fysa.boardcheck import parts as pk
from fysa.xnets import XnetResult

log = logging.getLogger(__name__)

PAIR = "high-speed pair"
CRITICAL = "critical"
SENSITIVE = "sensitive"
OTHER = "other"
NET_GROUPS = (PAIR, CRITICAL, SENSITIVE, OTHER)

#: Named after a clock without being one.
_NO_CLOCK = re.compile(r"CLK_?(?:REQ|EN|SEL|OE|DET|OK)|(?:REQ|EN|SEL|OE)_?CLK", re.IGNORECASE)
_SLOW = re.compile(
    r"(?:^|[_\-./\\])(?:I|V|CUR|KELVIN)?(?:SENSE|SNS|SEN)\d*(?:[_\-./\\PN+]|$)|"
    r"(?:^|[_\-./\\\d])(?:CAN\d?|CANFD|RS485|RS422|AUDIO|SPK|SPKR|MIC\d?|HP|LINE(?:IN|OUT)?|AIN\d*|"
    r"SHUNT|THERM|NTC|RTD|COIL|MOTOR|LED\d*|VREF)(?:[_\-./\\PN+]|$)", re.IGNORECASE)


@dataclass(frozen=True)
class HsPair:
    """A pair followed through its series parts: two extended nets."""
    name: str
    p: str
    n: str
    #: The pair's stretches between series parts, ``(positive, negative)``.
    legs: tuple[tuple[str, str], ...]
    #: "usb2", "pcie3", "sata" ... or "" (not recognised).
    interface: str = ""
    rate_bps: float | None = None
    #: The Interfaces page that judges it ("" for none).
    page: str = ""

    @property
    def nets(self) -> tuple[str, ...]:
        return tuple(n for leg in self.legs for n in leg)


@dataclass
class NetGroups:
    #: Extended net -> (group, why).
    of: dict[str, tuple[str, str]] = field(default_factory=dict)
    pairs: list[HsPair] = field(default_factory=list)
    clocks: set[str] = field(default_factory=set)
    #: Extended net -> the connectors it reaches.
    connectors: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Extended net -> the Interfaces page it belongs to.
    pages: dict[str, str] = field(default_factory=dict)

    def names(self, group: str) -> list[str]:
        return [x for x, (g, _why) in self.of.items() if g == group]


def _interface(board: Board, project, nets: tuple[str, ...]) -> tuple[str, float | None]:
    """``(profile id, bits per second)`` a pair's class or name gives."""
    from fysa import profiles as prof
    from fysa.targets import net_targets
    targets = net_targets(board, project)
    text = " ".join(nets).upper()
    p = next((q for n in nets if (t := targets.get(n)) is not None
              and (q := prof.get(t.profile)) is not None), None)
    if p is None:
        p = next((q for n in nets if (q := prof.profile_for_name(n)) is not None and q.diff), None)
    if p is None and "SATA" in text:
        return "sata", 6e9
    if p is not None and p.id == "usb2" and re.search(r"SS|[TR]X", text):
        p = prof.get("usb3_gen1") or p                  # only USB 3 has TX and RX pairs
    return (p.id, p.data_rate_bps) if p is not None else ("", None)


def _pages(board: Board, project, xnets: XnetResult) -> dict[str, str]:
    """Extended net -> the Interfaces page it belongs to."""
    out: dict[str, str] = {}
    name_of = {n: x.name for x in xnets.xnets for n in x.nets}
    try:
        from fysa.ddr_roles import recognise as ddr
        for i in ddr(board, project, xnets):
            out.update({name_of.get(n, n): "DDR" for n in i.nets})
    except Exception:  # noqa: BLE001 - an odd board only loses the link to the page
        log.exception("Board check: DDR nets")
    try:
        from fysa.pcie_links import PcieSetup
        from fysa.pcie_links import recognise as pcie
        for link in pcie(board, PcieSetup.of(project), xnets)[0]:
            for pair in [*link.pairs, *([link.clock] if link.clock else [])]:
                out.update({name_of.get(n, n): "PCIe" for n in (*pair.p_nets, *pair.n_nets)})
    except Exception:  # noqa: BLE001
        log.exception("Board check: PCIe nets")
    # LVDS has a page too, but no skew budget of its own to be judged against.
    from fysa.pair_links import PAGES
    from fysa.pair_links import recognise as links
    for page in ("usb", "mipi"):
        try:
            for link in links(board, project, PAGES[page], xnets)[0]:
                for pair in link.pairs:
                    out.update({name_of.get(n, n): PAGES[page].title
                                for n in (*pair.p_nets, *pair.n_nets)})
        except Exception:  # noqa: BLE001
            log.exception("Board check: %s nets", page)
    return out


def sort_nets(board: Board, project, xnets: XnetResult, kinds: dict[str, str],
              by_hand: dict[str, str] | None = None) -> NetGroups:
    from fysa.importers.netclasses import design_classes
    from fysa.signals import SignalRules, resolve_signals
    from fysa.tags import aggressor_reason
    by_hand = by_hand or {}
    g = NetGroups()
    of = {n: x for x in xnets.xnets for n in x.nets}
    tags = resolve_signals(board, xnets, project.net_tags,
                           SignalRules.from_dict(project.signal_rules))
    g.pages = _pages(board, project, xnets)

    legs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for d in design_classes(board).diff_pairs:
        if d.positive in of and d.negative in of and of[d.positive] is not of[d.negative]:
            legs.setdefault((of[d.positive].name, of[d.negative].name), []).append(
                (d.positive, d.negative))
    for (p, n), nets in legs.items():
        mine = {by_hand.get(p), by_hand.get(n)} - {None}
        flat = tuple(x for leg in nets for x in leg)
        slow = next((x for x in flat if _SLOW.search(x)), None)
        if mine and PAIR not in mine or (not mine and slow):
            if slow and not mine:
                g.of[p] = g.of[n] = (OTHER, "a pair, but a slow one by its name")
            continue
        iface, rate = _interface(board, project, flat)
        name = min((x for x, _y in nets), key=len)
        name = re.sub(r"(?:[_\-]?[Pp]|\+)$", "", name) or name
        g.pairs.append(HsPair(name, p, n, tuple(nets), iface, rate, g.pages.get(p, "")))
        why = "set by hand" if mine else "a differential pair"
        g.of[p] = g.of[n] = (PAIR, why + (f", {iface}" if iface else ""))
        if any(aggressor_reason(x) == "clock" for x in flat):
            g.clocks |= {p, n}

    for x in xnets.xnets:
        reason = next((r for m in x.nets if not _NO_CLOCK.search(m)
                       and (r := aggressor_reason(m))), None)
        tag = tags.of(x.name)
        if tag == "aggressor" and x.name not in project.net_tags \
                and any(_NO_CLOCK.search(m) for m in x.nets):
            tag = None
        if reason == "clock" or g.pages.get(x.name) == "DDR" and "CK" in x.name.upper():
            g.clocks.add(x.name)
        if x.name in g.of:
            continue
        hand = by_hand.get(x.name)
        if hand and hand != PAIR:
            g.of[x.name] = (hand, "set by hand")
        elif tag == "aggressor":
            g.of[x.name] = (CRITICAL, "tagged as an aggressor")
        elif tag is not None:
            g.of[x.name] = (SENSITIVE, "tagged as a victim")
        elif g.pages.get(x.name) == "DDR":
            g.of[x.name] = (CRITICAL, "DDR")
        elif reason:
            g.of[x.name] = (CRITICAL, reason)
        else:
            g.of[x.name] = (OTHER, "")

    reach: dict[str, set[str]] = {}
    for c in board.components:
        if kinds.get(c.designator) == pk.CONNECTOR:
            for n in sorted(c.nets):
                if n in of and board.net_role(n) == NET_SIGNAL:
                    reach.setdefault(of[n].name, set()).add(c.designator)
    g.connectors = {k: tuple(sorted(v)) for k, v in reach.items()}
    return g
