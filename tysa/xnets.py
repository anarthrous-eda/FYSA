"""Extended nets: a signal followed through its series parts.

A signal often passes through a series resistor (source termination, or the
R of an RC filter), a ferrite or inductor, or an AC-coupling capacitor, so it
spans several schematic nets. An :class:`ExtendedNet` joins those nets and
records what hangs off them to a supply or ground (filter capacitors,
pull-ups, terminations), which sets the signal's impedance.

A part is taken as **series** when all of these hold:

- it is fitted, and its designator prefix is R, L, FB or C;
- it has exactly two pins with a net, on two different nets;
- both nets are signal nets (not power or ground; see
  :func:`tysa.board.net_role`);
- its value is within :class:`XnetRules` (a large R is a bias or feedback
  resistor; a small C is a feedback or filter cap, not AC coupling);
- no active part has pins on both nets. That is a feedback part around an
  amplifier (op-amp output to inverting input), and joining the nets would
  make the amplifier's input and output one signal.

Parts that fail a rule are listed in :attr:`XnetResult.rejected` with the
reason, so the choice can be checked. A two-pin passive from a member net to
a power or ground net is a :class:`Shunt` of that extended net.

Resistor arrays are split into their elements when they are the isolated
kind (see :func:`two_terminal_elements`). Not Fitted parts of the chosen
assembly variant are left out (:attr:`tysa.board.Board.not_fitted`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from tysa.board import NET_SIGNAL, Board, Component
from tysa.units import parse_si_value

SERIES_PREFIXES = frozenset({"R", "L", "FB", "C"})
#: Prefixes of resistor arrays (an R with more than two pins is one too).
ARRAY_PREFIXES = frozenset({"RN", "R"})
#: Prefixes of parts that are not active: they never mark a feedback loop.
PASSIVE_PREFIXES = frozenset({
    "R", "RN", "C", "L", "FB", "FL", "TP", "MP", "MH", "H", "FID", "NT", "J",
    "P", "CN", "CON", "X", "JP",
})

# Net names a CAD tool makes up for an unnamed net.
_AUTO_NET_RE = re.compile(r"^(?:Net[-_(]|N\$|unconnected-|Net\w*_\d+$)", re.IGNORECASE)


#: Largest resistor taken as series. Source terminations are 22-100 ohm and
#: anti-alias filter resistors up to a few hundred; bias and feedback
#: resistors are usually 1k and up.
DEFAULT_MAX_SERIES_OHM = 1000.0
#: Smallest capacitor taken as series (AC coupling, typically 100 nF).
DEFAULT_MIN_SERIES_FARAD = 10e-9


@dataclass(frozen=True, slots=True)
class XnetRules:
    """Value limits for a part to count as series. ``None`` turns a limit
    off."""
    max_series_ohm: float | None = DEFAULT_MAX_SERIES_OHM
    min_series_farad: float | None = DEFAULT_MIN_SERIES_FARAD


@dataclass(frozen=True, slots=True)
class SeriesLink:
    designator: str
    kind: str
    net_a: str
    net_b: str
    value: float | None
    value_text: str


@dataclass(frozen=True, slots=True)
class Shunt:
    """A two-pin passive from a member net to a supply or ground."""
    designator: str
    kind: str
    net: str
    to_net: str
    to_role: str
    value: float | None
    value_text: str


@dataclass(frozen=True, slots=True)
class ExtendedNet:
    name: str
    nets: tuple[str, ...]
    links: tuple[SeriesLink, ...]
    shunts: tuple[Shunt, ...]

    @property
    def is_extended(self) -> bool:
        return len(self.nets) > 1


@dataclass(frozen=True, slots=True)
class Rejected:
    designator: str
    nets: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class XnetResult:
    xnets: tuple[ExtendedNet, ...]
    rejected: tuple[Rejected, ...] = field(default_factory=tuple)

    def of(self, net: str) -> ExtendedNet:
        """The extended net that contains *net*."""
        for x in self.xnets:
            if net in x.nets:
                return x
        raise KeyError(net)


def part_value(c: Component) -> float | None:
    """The part's value in SI units, or ``None`` when it can't be read.
    Only the first field of a value like ``"10k, 1%"`` is read."""
    text = c.value_text.split(",")[0].strip()
    if not text:
        return None
    try:
        return parse_si_value(text)
    except ValueError:
        return None


def _value_reason(kind: str, text: str, value: float | None,
                  rules: XnetRules) -> str | None:
    if value is None:
        return None
    if kind == "R" and rules.max_series_ohm is not None and value > rules.max_series_ohm:
        return f"{text} is above the {rules.max_series_ohm:g} ohm series limit"
    if (kind == "C" and rules.min_series_farad is not None
            and value < rules.min_series_farad):
        return f"{text} is below the {rules.min_series_farad:g} F AC-coupling limit"
    return None


def two_terminal_elements(c: Component) -> tuple[list[tuple[str, str, str]], str]:
    """The part's two-terminal elements as ``(label, net_a, net_b)``, and a
    reason when a part that looks like an array can't be split.

    A two-pin R, L, FB or C is one element, labelled with its designator. A
    resistor array (prefix RN, or R with more than two pins) of the common
    isolated kind, pins numbered 1..N with N even, pairs pin *i* with pin
    N+1-*i* (``RN1:1-8``, ``RN1:2-7`` ...). An array with a pin on no net
    keeps its other elements. A bussed array (one common pin, odd pin count,
    or one net on more than two pins) has no fixed pairing and is not
    split."""
    netted = [p for p in c.pins if p.net]
    if c.prefix in SERIES_PREFIXES and len(c.pins) <= 2:
        if len(netted) != 2:
            return [], ""
        return [(c.designator, netted[0].net, netted[1].net)], ""
    if c.prefix not in ARRAY_PREFIXES or len(c.pins) <= 2:
        return [], ""
    by_num: dict[int, str] = {}
    for p in c.pins:
        if not p.designator.isdigit():
            return [], "array pins are not numbered 1..N; not split"
        by_num[int(p.designator)] = p.net
    n = len(by_num)
    if n % 2:
        return [], (f"{n}-pin part (a trimmer, or a bussed array); "
                    "no fixed pin pairs, not split")
    if sorted(by_num) != list(range(1, n + 1)):
        return [], f"array pins are not numbered 1..{n}; not split"
    counts: dict[str, int] = {}
    for net in by_num.values():
        if net:
            counts[net] = counts.get(net, 0) + 1
    if any(k > 2 for k in counts.values()):
        return [], "bussed array (one net on more than two pins); not split"
    out = []
    for i in range(1, n // 2 + 1):
        a, b = by_num[i], by_num[n + 1 - i]
        if a and b:
            out.append((f"{c.designator}:{i}-{n + 1 - i}", a, b))
    return out, ""


def _net_name_rank(name: str) -> tuple[int, int, str]:
    return (1 if _AUTO_NET_RE.match(name) else 0, len(name), name)


def build_extended_nets(board: Board, rules: XnetRules | None = None) -> XnetResult:
    """Every signal net in exactly one :class:`ExtendedNet`."""
    rules = rules or XnetRules()
    signal = [n for n in board.nets if board.net_role(n) == NET_SIGNAL]
    signal_set = set(signal)

    # Active parts on each net, for the feedback check.
    active_on: dict[str, set[str]] = {}
    for c in board.components:
        if c.prefix in PASSIVE_PREFIXES or not c.fitted:
            continue
        for n in c.nets:
            active_on.setdefault(n, set()).add(c.designator)

    parent = {n: n for n in signal}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    links: list[SeriesLink] = []
    shunts: list[Shunt] = []
    rejected: list[Rejected] = []
    for c in board.components:
        if not c.fitted:
            continue
        elements, why_not = two_terminal_elements(c)
        if why_not:
            rejected.append(Rejected(c.designator, tuple(sorted(c.nets)), why_not))
        if not elements:
            continue
        value = part_value(c)
        kind = "R" if c.prefix == "RN" else c.prefix
        for label, a, b in elements:
            if a == b:
                continue
            a_sig, b_sig = a in signal_set, b in signal_set
            if a_sig != b_sig:
                net, other = (a, b) if a_sig else (b, a)
                shunts.append(Shunt(designator=label, kind=kind, net=net,
                                    to_net=other, to_role=board.net_role(other),
                                    value=value, value_text=c.value_text))
                continue
            if not a_sig:
                continue
            a, b = sorted((a, b))
            reason = _value_reason(kind, c.value_text, value, rules)
            if reason is None:
                around = sorted(active_on.get(a, set()) & active_on.get(b, set()))
                if around:
                    reason = f"feedback around {', '.join(around)}"
            if reason is not None:
                rejected.append(Rejected(label, (a, b), reason))
                continue
            links.append(SeriesLink(designator=label, kind=kind,
                                    net_a=a, net_b=b, value=value,
                                    value_text=c.value_text))
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

    groups: dict[str, list[str]] = {}
    for n in signal:
        groups.setdefault(find(n), []).append(n)
    out: list[ExtendedNet] = []
    for members in groups.values():
        member_set = set(members)
        name = min(members, key=_net_name_rank)
        out.append(ExtendedNet(
            name=name,
            nets=tuple(sorted(members)),
            links=tuple(sorted((lk for lk in links if lk.net_a in member_set),
                               key=lambda lk: lk.designator)),
            shunts=tuple(sorted((s for s in shunts if s.net in member_set),
                                key=lambda s: s.designator)),
        ))
    out.sort(key=lambda x: x.name)
    return XnetResult(xnets=tuple(out), rejected=tuple(rejected))
