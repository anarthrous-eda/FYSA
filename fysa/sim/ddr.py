"""DDR memory interface timing from the board: a first version.

For each interface that :mod:`fysa.ddr_roles` recognises:

* **Flight times.** Every net's delay from its controller pin to each
  memory pin: the shortest path through its sections, with the field-solved
  delay per layer and width and the via barrels (:func:`fysa.sim.si.
  path_delays`, as the Signal Integrity tab's bus skew), through its series parts. A
  package delay is added per pin where one is given (a pin-delay table in
  the project, else an IBIS file's per-pin ``L_pin`` and ``C_pin`` as
  ``sqrt(L C)``, the delay of a lossless line with that total inductance
  and capacitance: Pozar, *Microwave Engineering*, 4th ed., section 2.1,
  ``v_p = 1 / sqrt(L C)`` per unit length).
* **Skews**, in seconds and as a share of the unit interval: data to strobe
  in each byte lane, and the spread among the data nets; strobe to clock at
  each memory; address, command and control to clock at each memory; clock
  and strobe pairs leg to leg; and, on a net to several memories, each
  memory's branch off the main route (the fly-by stub).
* **Signal quality** (optional): each data net's eye at the receiver, for
  writes (at the memory) and reads (at the controller), with the lane's
  other nets coupled to it, and **the strobe's position against that eye**
  (:class:`StrobePosition`).
* **The receiver's mask** (writes): each data eye against the memory's data
  mask with its middle on the strobe (:func:`judge_masks`,
  :mod:`fysa.sim.eye_mask`): the project's ``TdIVW_ui`` and ``VdIVW_v``, or
  the built-in LPDDR4 figure for the data rate.
* **Margins**: for each lane and direction the range of strobe positions
  in which every data net is valid (:func:`composite_window`), from the
  eyes, the strobe positions and the device's parameters; and the address
  setup and hold against the clock at each memory.

Sign conventions, used everywhere: ``dq_minus_dqs`` is the data net's
flight time less the strobe's; ``ck_minus_dqs`` and ``ck_minus_net`` are
the clock's less the other's (the vendor guides' "CLK - DQS"); a strobe
offset is the strobe's sampling instant less the data eye's centre,
positive when the strobe is late.

What the controller's **training** does is kept apart from what it cannot
do. A strobe that is early or late for the whole lane is moved by the
controller where it trains (write levelling moves the strobe against the
clock; write and read centring move it against the lane's data), so the
margin is given both *as routed* and *with the strobe centred*. The spread
between the data nets of one lane is not removed by moving the strobe: only
a controller with per-bit deskew takes it out, and that case is a third
figure.

Device parameters come from :mod:`fysa.ddr_data` (quoted from a datasheet
table that was read: DDR3) or from the project (everything else); none is
guessed. Every verdict is guidance, not compliance. ``docs/validation.md``
lists what this leaves out.
"""
from __future__ import annotations

import heapq
import logging
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from fysa import ddr_data
from fysa.ddr_roles import ACA, DM, DQ, DdrSetup, Interface, Lane, recognise
from fysa.profiles import FAIL, INFO, PASS, WARN
from fysa.sim import eye as eyemod
from fysa.sim import eye_mask
from fysa.sim import waveform as wf
from fysa.sim.models import DRIVER, RECEIVER, ModelSet
from fysa.sim.netcircuit import active_pins, build_net_circuit
from fysa.sim.netgraph import NetGraph, ViaOptions, build_graph
from fysa.sim.settings import SimSettings
from fysa.sim.si import path_delays

log = logging.getLogger(__name__)

WRITE, READ = "write", "read"
UNCHECKED = "UNCHECKED"
DIRECTIONS = (WRITE, READ)
P2P, FLYBY, TREE = "point-to-point", "fly-by", "tree"
#: Samples per unit interval of the eye simulation (at least).
_SPU = 64
_NBITS = 127 * 3


# --- results ---------------------------------------------------------------------------

@dataclass
class PinFlight:
    """One net from its controller pin to one memory pin."""
    net: str
    role: str
    memory: str
    ctrl_pin: str
    mem_pin: str
    board_s: float
    length_mm: float
    pkg_ctrl_s: float | None = None
    pkg_mem_s: float | None = None
    #: Where the package delays came from ("pin delay table", "IBIS pin L, C").
    pkg_source: str = ""
    #: The memory's branch off the route to the farthest memory.
    stub_s: float = 0.0
    stub_mm: float = 0.0

    @property
    def package_s(self) -> float:
        return (self.pkg_ctrl_s or 0.0) + (self.pkg_mem_s or 0.0)

    @property
    def total_s(self) -> float:
        return self.board_s + self.package_s


@dataclass
class NetTopology:
    net: str
    kind: str
    #: The memories in the order the signal reaches them.
    order: list[str]


@dataclass
class LaneTiming:
    lane: int
    memory: str
    #: Net -> its flight to the lane's memory.
    flights: dict[str, PinFlight]
    t_dqs_s: float | None
    #: Positive leg less negative leg.
    dqs_pair_skew_s: float | None
    #: Data or mask net -> its flight less the strobe's.
    dq_minus_dqs_s: dict[str, float]
    #: The clock's flight less the strobe's, at the lane's memory.
    ck_minus_dqs_s: float | None

    @property
    def dq_dqs_min_s(self) -> float:
        return min(self.dq_minus_dqs_s.values(), default=0.0)

    @property
    def dq_dqs_max_s(self) -> float:
        return max(self.dq_minus_dqs_s.values(), default=0.0)

    @property
    def dq_spread_s(self) -> float:
        """Longest data net less the shortest: what moving the strobe
        cannot take out."""
        return self.dq_dqs_max_s - self.dq_dqs_min_s


@dataclass
class ClockTiming:
    """The clock and the address, command and control nets at one memory."""
    memory: str
    t_ck_s: float | None
    ck_pair_skew_s: float | None
    ck_stub_s: float
    ck_stub_mm: float
    #: Net -> the clock's flight less the net's.
    ck_minus_net_s: dict[str, float]
    stubs_s: dict[str, float] = field(default_factory=dict)
    margin: Margin | None = None

    @property
    def spread_s(self) -> float:
        v = self.ck_minus_net_s.values()
        return max(v) - min(v) if v else 0.0


@dataclass
class BitEye:
    """One data net's eye at its receiver, in one direction."""
    net: str
    direction: str
    driver_pin: str
    receiver_pin: str
    driver_model: str
    swing_v: float
    eye_height_v: float
    eye_width_ui: float
    #: Worst-case crosstalk from the lane's other nets at the sampling
    #: instant (peak to peak), and what it takes off the eye's width.
    xtalk_v: float = 0.0
    xtalk_width_ui: float = 0.0
    aggressors: int = 0
    #: The strobe's sampling instant less this eye's centre (as routed).
    strobe_offset_s: float | None = None
    #: The eye against the memory's data mask about the strobe (writes).
    mask: eye_mask.MaskResult | None = None
    #: The simulated bits, without crosstalk, and the UI they are read from.
    wave: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    wave_skip_ui: int = 0

    @property
    def height_net_v(self) -> float:
        return self.eye_height_v - self.xtalk_v

    @property
    def width_net_ui(self) -> float:
        return max(0.0, self.eye_width_ui - self.xtalk_width_ui)


@dataclass
class StrobePosition:
    """Where a lane's strobe samples, against each data net's eye.

    ``offsets_s[net]`` is the strobe's sampling instant less the centre of
    that net's eye at the receiver (the memory for a write, the controller
    for a read), in seconds, positive when the strobe is late. It is the
    position **as routed, before any training**, for a controller and a
    memory that launch ideally: on a write the controller puts the strobe's
    edge in the middle of the data bit; on a read the memory launches strobe
    and data edge together and the controller delays the strobe by half a
    unit interval. The eye's centre is midway between its crossings of the
    mid level, as :func:`fysa.sim.eye.eye_diagram` centres the eye it draws.

    ``source`` says how it was found: ``simulated`` (the strobe pair's
    crossing and the data eye, both through the board with their drivers
    and loads) or ``flight times`` (the path delays only, where the
    simulation was not run or failed).
    """
    controller: str
    lane: int
    memory: str
    direction: str
    #: The part the eye and the strobe are seen at.
    at: str
    ui_s: float
    offsets_s: dict[str, float]
    source: str = "simulated"

    @property
    def min_s(self) -> float:
        return min(self.offsets_s.values(), default=0.0)

    @property
    def max_s(self) -> float:
        return max(self.offsets_s.values(), default=0.0)

    @property
    def mid_s(self) -> float:
        """The offset a lane-wide strobe delay would have to take out."""
        return 0.5 * (self.min_s + self.max_s)

    @property
    def spread_s(self) -> float:
        """What is left between the data nets once the strobe is centred."""
        return self.max_s - self.min_s

    def after_centring_s(self, net: str) -> float:
        """*net*'s offset once the controller has centred the strobe on
        the lane (its offset less the lane's middle)."""
        return self.offsets_s[net] - self.mid_s

    def offset_ui(self, net: str) -> float:
        return self.offsets_s[net] / self.ui_s if self.ui_s > 0 else float("nan")

    def to_dict(self) -> dict[str, Any]:
        ui = self.ui_s
        return {
            "controller": self.controller, "lane": self.lane, "memory": self.memory,
            "direction": self.direction, "at": self.at, "source": self.source,
            "ui_ps": _ps(ui) if ui > 0 else None,
            "offset_ps": {n: _ps(v) for n, v in self.offsets_s.items()},
            "offset_ui": {n: (v / ui if ui > 0 else None) for n, v in self.offsets_s.items()},
            "mid_ps": _ps(self.mid_s), "min_ps": _ps(self.min_s), "max_ps": _ps(self.max_s),
            "spread_ps": _ps(self.spread_s),
            "after_centring_ps": {n: _ps(self.after_centring_s(n)) for n in self.offsets_s},
            "convention": "strobe sampling instant minus data eye centre at the receiver; "
                          "positive = strobe late; as routed, before training"}


@dataclass
class Term:
    """One line of a budget: a number and where it came from."""
    name: str
    value_s: float
    tier: str
    source: str


@dataclass
class Margin:
    """The strobe (or clock) positions in which every bit is valid.

    ``lo_s`` .. ``hi_s`` is that range, measured from where the strobe is as
    routed. ``setup_s`` and ``hold_s`` are the margins there; ``centred_s``
    is the margin each side once the strobe is moved to the middle of the
    range (what lane-wide training reaches); ``per_bit_s`` is the smallest
    margin each side if every bit were centred on its own (per-bit deskew).
    A negative figure is a violation."""
    what: str
    lo_s: float
    hi_s: float
    per_bit_s: float
    terms: list[Term] = field(default_factory=list)
    #: Eye height less the receiver's mask height, where one is set.
    height_v: float | None = None
    #: The margins rest on parameters that are not all set.
    complete: bool = True
    note: str = ""

    @property
    def setup_s(self) -> float:
        return -self.lo_s

    @property
    def hold_s(self) -> float:
        return self.hi_s

    @property
    def centred_s(self) -> float:
        return 0.5 * (self.hi_s - self.lo_s)


@dataclass
class LaneQuality:
    lane: int
    direction: str
    bits: list[BitEye]
    strobe: StrobePosition | None
    margin: Margin | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class DdrCheck:
    name: str
    value: str
    limit: str
    status: str
    #: Where the limit comes from: a datasheet table, a vendor layout rule,
    #: FYSA's guide, or the user's input.
    tier: str


@dataclass
class Timing:
    """The interface's rate and device parameters, each with its source."""
    standard: str
    label: str
    speed: str
    ui_s: float
    tck_s: float
    swing_v: float
    rise_s: float
    terms: dict[str, Term] = field(default_factory=dict)
    #: Parameters the margins need that are not set.
    missing: list[str] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)

    def get(self, name: str) -> float | None:
        t = self.terms.get(name)
        return None if t is None else t.value_s


@dataclass
class InterfaceResult:
    interface: Interface
    timing: Timing
    topology: str
    order: list[str]
    net_topology: dict[str, NetTopology]
    flights: list[PinFlight]
    lanes: list[LaneTiming]
    clock: list[ClockTiming]
    quality: list[LaneQuality]
    checks: list[DdrCheck]
    rule_checks: list[DdrCheck]
    notes: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        order = (PASS, WARN, FAIL)
        worst = PASS
        for c in self.checks:
            if c.status in order and order.index(c.status) > order.index(worst):
                worst = c.status
        return worst

    def lane_quality(self, lane: int, direction: str) -> LaneQuality | None:
        return next((q for q in self.quality if q.lane == lane and q.direction == direction),
                    None)

    def strobe_position(self, lane: int, direction: str) -> StrobePosition | None:
        """The strobe's position against lane *lane*'s data eyes for
        ``"write"`` or ``"read"``; ``None`` when the lane has no strobe."""
        q = self.lane_quality(lane, direction)
        return None if q is None else q.strobe


def group_checks(r: InterfaceResult) -> tuple[dict[int, list[DdrCheck]],
                                              dict[str, list[DdrCheck]]]:
    """The interface's checks by byte lane, and those of the clock and address
    group by memory."""
    lanes: dict[int, list[DdrCheck]] = {ln.index: [] for ln in r.interface.lanes}
    clock: dict[str, list[DdrCheck]] = {c.memory: [] for c in r.clock}
    for c in r.checks:
        lane = re.match(r"lane (\d+) ", c.name)
        mem = re.search(r" at (\S+)(?: \[.*)?$", c.name)
        if lane:
            lanes.setdefault(int(lane[1]), []).append(c)
        elif mem:
            clock.setdefault(mem[1], []).append(c)
    return lanes, clock


def group_verdict(checks: Sequence[DdrCheck], judged: bool) -> str:
    """The worst status of a group. With no timing margin to judge (*judged*
    false: a device parameter is missing) skews within FYSA's guides are not
    a pass."""
    for status in (FAIL, WARN):
        if any(c.status == status for c in checks):
            return status
    return PASS if judged else UNCHECKED


@dataclass
class DdrResult:
    interfaces: list[InterfaceResult]
    settings: SimSettings
    simulated: bool
    skipped: list[str] = field(default_factory=list)

    def strobe_positions(self) -> list[StrobePosition]:
        """Every lane's strobe position, both directions, all interfaces."""
        return [q.strobe for r in self.interfaces for q in r.quality if q.strobe is not None]

    @property
    def flagged(self) -> bool:
        return any(r.verdict != PASS for r in self.interfaces)

    def net_verdicts(self) -> dict[str, str]:
        """Net -> the verdict of its byte lane or clock group; nets of a group
        that was not judged are left out."""
        out: dict[str, str] = {}
        for r in self.interfaces:
            lanes, clock = group_checks(r)
            for ln in r.interface.lanes:
                q = r.lane_quality(ln.index, WRITE)
                v = group_verdict(lanes[ln.index], q is not None and q.margin is not None)
                out.update(dict.fromkeys(ln.nets, v))
            vs = [group_verdict(clock[c.memory], c.margin is not None) for c in r.clock]
            if vs:
                v = next((s for s in ("FAIL", "WARN", "UNCHECKED") if s in vs), PASS)
                out.update({n: v for n in (r.interface.ck_p, r.interface.ck_n,
                                           *r.interface.aca) if n})
        return {n: v for n, v in out.items() if v != "UNCHECKED"}


def _ps(v: float | None) -> float | None:
    return None if v is None else round(v * 1e12, 3)


# --- delays ----------------------------------------------------------------------------

def _xnet(xnets, name: str):
    for x in xnets.xnets:
        if x.name == name:
            return x
    return xnets.of(name)


def _length_adj(g: NetGraph) -> dict[str, list[tuple[str, float]]]:
    """The graph's sections as lengths (mm), as ``si._piece_delays`` has
    them as delays."""
    adj: dict[str, list[tuple[str, float]]] = {}

    def link(a: str, b: str, d: float) -> None:
        adj.setdefault(a, []).append((b, d))
        adj.setdefault(b, []).append((a, d))
    for p in g.lines:
        link(p.a, p.b, p.length_mm)
    for p in g.coupled:
        for i in (0, 1):
            link(p.near[i], p.far[i], p.length_mm)
    for b in g.bundles:
        for i in range(len(b.nets)):
            link(b.near[i], b.far[i], b.length_mm)
    for p in g.barrels:
        link(p.a, p.b, p.length_mm)
    return adj


def _shortest(adj: dict[str, list[tuple[str, float]]], start: str,
              links: Sequence[tuple[str, str]] = ()) -> dict[str, float]:
    adj = {k: list(v) for k, v in adj.items()}
    for a, b in links:
        adj.setdefault(a, []).append((b, 0.0))
        adj.setdefault(b, []).append((a, 0.0))
    dist = {start: 0.0}
    q = [(0.0, start)]
    while q:
        d, u = heapq.heappop(q)
        if d > dist.get(u, math.inf):
            continue
        for v, w in adj.get(u, ()):
            if d + w < dist.get(v, math.inf):
                dist[v] = d + w
                heapq.heappush(q, (d + w, v))
    return dist


def _series_links(board, x, g: NetGraph) -> list[tuple[str, str]]:
    """The two ends of each of the extended net's series parts, as nodes."""
    comps = {c.designator: c for c in board.components}
    members = set(x.nets)
    out = []
    for lk in x.links:
        des, _, pair = lk.designator.partition(":")
        c = comps.get(des)
        if c is None:
            continue
        if pair:
            pins = pair.split("-")
        else:
            pins = [p.designator for p in c.pins if p.net in members]
        nodes = [g.pins.get((des, p)) for p in pins[:2]]
        if len(nodes) == 2 and nodes[0] and nodes[1]:
            out.append((nodes[0], nodes[1]))
    return out


def package_delay(models: ModelSet, setup: DdrSetup, designator: str, pin: str
                  ) -> tuple[float | None, str]:
    """A pin's package delay (s) and where it came from: the project's pin
    delay table, else the part's IBIS file when it gives this pin its own
    ``L_pin`` and ``C_pin`` (``sqrt(L C)``). The file's [Package] default is
    the same for every pin, says nothing about skew, and is not used."""
    v = setup.pin_delays.get(f"{designator}.{pin}")
    if v is not None:
        return float(v), "pin delay table"
    spec = models.part(designator)
    path = spec.get("ibis")
    if not path:
        return None, ""
    try:
        from fysa.sim.ibis import load_ibis
        ib = load_ibis(path)
        comp = spec.get("component") or (next(iter(ib.components))
                                         if len(ib.components) == 1 else None)
        p = ib.components[comp].pins.get(pin) if comp else None
        if p is not None and p.l_pin is not None and p.c_pin is not None \
                and p.l_pin > 0 and p.c_pin > 0:
            return math.sqrt(p.l_pin * p.c_pin), "IBIS pin L, C"
    except Exception as e:  # noqa: BLE001 - a bad model gives no package delay
        log.debug("no package delay for %s.%s: %s", designator, pin, e)
    return None, ""


def read_pin_delays(path, designator: str) -> dict[str, float]:
    """A pin delay file for one part: text rows of ``pin, delay`` (comma,
    semicolon, tab or space separated; ``#`` starts a comment; a header row
    is skipped). The delay is in picoseconds unless the header's second
    column names another unit (``ns`` or ``s``); where a row has a minimum
    and a maximum (three columns) their mean is used, as AMD's UG863 asks.
    Returns ``{"U1.A3": seconds}``."""
    from pathlib import Path
    scale = 1e-12
    out: dict[str, float] = {}
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        cells = [c.strip().strip('"') for c in re.split(r"[,;\t ]+", line) if c.strip()]
        if len(cells) < 2:
            continue
        try:
            nums = [float(c) for c in cells[1:3]]
        except ValueError:
            try:
                nums = [float(cells[1])]
            except ValueError:
                head = " ".join(cells[1:]).lower()
                if "ns" in head:
                    scale = 1e-9
                elif re.search(r"\(s\)|_s\b|seconds", head):
                    scale = 1.0
                continue
        out[f"{designator}.{cells[0]}"] = sum(nums) / len(nums) * scale
    return out


def net_flights(board, x, role: str, controller: str, memories: Sequence[str],
                s: SimSettings, models: ModelSet, setup: DdrSetup
                ) -> tuple[list[PinFlight], NetTopology | None]:
    """The flight of extended net *x* from *controller* to each of
    *memories* it reaches, and how it is routed when it reaches several."""
    g = build_graph(board, x.nets, via_options=ViaOptions.from_settings(s), pads=s.pads,
                    sides=s.side_copper)
    pins: dict[str, tuple[str, str]] = {}
    for (d, p), _node in g.pins.items():
        if d == controller or d in memories:
            pins.setdefault(d, (d, p))
    if controller not in pins:
        return [], None
    links = _series_links(board, x, g)
    start = g.pins[pins[controller]]
    delay = path_delays(board, g, start, links)
    ladj = _length_adj(g)
    length = _shortest(ladj, start, links)
    reached = [m for m in memories if m in pins and g.pins[pins[m]] in delay]
    if not reached:
        return [], None
    far = max(reached, key=lambda m: delay[g.pins[pins[m]]])
    far_node = g.pins[pins[far]]
    back = path_delays(board, g, far_node, links) if len(reached) > 1 else {}
    back_len = _shortest(ladj, far_node, links) if len(reached) > 1 else {}
    cpkg, csrc = package_delay(models, setup, *pins[controller])
    out: list[PinFlight] = []
    for m in reached:
        node = g.pins[pins[m]]
        mpkg, msrc = package_delay(models, setup, *pins[m])
        f = PinFlight(net=x.name, role=role, memory=m, ctrl_pin=".".join(pins[controller]),
                      mem_pin=".".join(pins[m]), board_s=delay[node],
                      length_mm=length.get(node, 0.0), pkg_ctrl_s=cpkg, pkg_mem_s=mpkg,
                      pkg_source=csrc or msrc)
        if len(reached) > 1 and node in back:
            # In a tree the branch off the path to the farthest memory is
            # (d(c, m) + d(m, far) - d(c, far)) / 2.
            f.stub_s = max(0.0, 0.5 * (delay[node] + back[node] - delay[far_node]))
            f.stub_mm = max(0.0, 0.5 * (length.get(node, 0.0) + back_len.get(node, 0.0)
                                        - length.get(far_node, 0.0)))
        out.append(f)
    out.sort(key=lambda f: f.board_s)
    if len(out) == 1:
        return out, NetTopology(x.name, P2P, [out[0].memory])
    share = float(ddr_data.guides().get("flyby_stub_share", 0.5))
    branch = [f.board_s - f.stub_s for f in out]
    flyby = all(out[i].stub_s < share * (branch[i + 1] - branch[i])
                for i in range(len(out) - 1))
    return out, NetTopology(x.name, FLYBY if flyby else TREE, [f.memory for f in out])


# --- parameters ------------------------------------------------------------------------

def resolve_timing(iface: Interface) -> Timing:
    """The interface's data rate and device parameters: the user's where
    set, else the standard's table for the speed bin, each with its tier
    and source; what is missing is listed, never filled in."""
    stds = ddr_data.standards()
    std = stds.get(iface.standard)
    p = dict(iface.setup.params)
    guides = ddr_data.guides()
    terms: dict[str, Term] = {}
    missing: list[str] = []
    assumed: list[str] = []
    user = ddr_data.TIER_USER
    if std is None:
        rate = p.get("data_rate_bps", 0.0)
        ui = 1.0 / rate if rate > 0 else 0.0
        t = Timing(iface.standard, "unknown standard", "", ui, 2 * ui, 0.0, 0.0)
        if ui <= 0:
            t.missing.append("standard (or data_rate_bps)")
        return t
    speed = iface.speed or std.default_speed
    bins = std.speed_bins
    b = bins.get(speed, {})
    if not iface.speed and speed:
        assumed.append(f"speed bin {std.label.split()[0]}-{speed} (not set)")
    rate = p.get("data_rate_bps") or b.get("data_rate_bps") or 0.0
    ui = 1.0 / rate if rate > 0 else 0.0
    tck = p["tck_ps"] * 1e-12 if "tck_ps" in p else (
        b["tck_ps"] * 1e-12 if "tck_ps" in b else 2 * ui)
    if ui <= 0:
        missing.append("data_rate_bps")
    src = f"{std.label}-{speed} datasheet table ({std.id} in ddr_timing.json)"
    tier = ddr_data.TIER_DATASHEET

    def put(name: str, value_s: float, tier_: str, source: str) -> None:
        terms[name] = Term(name, value_s, tier_, source)

    raw = std.raw
    levels = raw.get("levels_mv") or {}
    slew = float(raw.get("base_slew_v_per_ns") or 1.0)

    def vref_referred(base_key: str, level_key: str, name: str, what: str) -> None:
        """A base setup or hold time moved from its AC or DC level to the
        Vref crossing: base + level / base slew (see docs/validation.md)."""
        over = p.get(f"{name}_vref_ps")
        if over is not None:
            put(f"{name}_vref", over * 1e-12, user, "project")
            return
        level = str(raw.get(level_key) or "")
        base = (b.get(base_key) or {}).get(level)
        if base is None or level not in levels:
            return
        put(f"{name}_vref", (base + levels[level] / slew) * 1e-12, tier,
            f"{name}(base) {level} {base:g} ps + {levels[level]:g} mV / {slew:g} V/ns; "
            f"{what}; {src}")

    vref_referred("tDS_base_ps", "data_setup_level", "tDS", "data setup, to the Vref crossing")
    vref_referred("tDH_base_ps", "data_hold_level", "tDH", "data hold, to the Vref crossing")
    vref_referred("tIS_base_ps", "ca_setup_level", "tIS", "address setup, to the Vref crossing")
    vref_referred("tIH_base_ps", "ca_hold_level", "tIH", "address hold, to the Vref crossing")
    # Output skew and hold of the memory (reads), strobe to clock (writes).
    if "tDQSQ_ps" in p or "tDQSQ_ui" in p:
        put("tDQSQ", p["tDQSQ_ps"] * 1e-12 if "tDQSQ_ps" in p else p["tDQSQ_ui"] * ui,
            user, "project")
    elif "tDQSQ_ps" in b:
        put("tDQSQ", b["tDQSQ_ps"] * 1e-12, tier, f"tDQSQ max; {src}")
    if "tQH_ui" in p or "tQH_tck" in p:
        put("tQH", p["tQH_ui"] * ui if "tQH_ui" in p else p["tQH_tck"] * tck, user, "project")
    elif "tQH_tck" in b:
        put("tQH", b["tQH_tck"] * tck, tier, f"tQH min {b['tQH_tck']:g} tCK; {src}")
    if "tDQSS_tck" in p:
        put("tDQSS", p["tDQSS_tck"] * tck, user, "project")
    elif "tDQSS_tck" in b:
        put("tDQSS", b["tDQSS_tck"] * tck, tier, f"tDQSS +/-{b['tDQSS_tck']:g} tCK; {src}")
    if "TdIVW_ui" in p:
        put("TdIVW", p["TdIVW_ui"] * ui, user, "project")
    if "VdIVW_v" in p:
        terms["VdIVW"] = Term("VdIVW", p["VdIVW_v"], user, "project")   # volts, not seconds
    for key in ("ctrl_tx_skew_ps", "ctrl_rx_setup_ps", "ctrl_rx_hold_ps", "ctrl_ca_offset_ps",
                "ca_eye_closure_ps"):
        if key in p:
            put(key[:-3], p[key] * 1e-12, user, "project")
    if "ca_bit_tck" in p:
        terms["ca_bit_tck"] = Term("ca_bit_tck", p["ca_bit_tck"], user, "project")
    for need in std.required_inputs:
        if need not in p and need != "data_rate_bps":
            missing.append(need)
    rise_ps = (guides.get("tx_rise_ps") or {}).get(std.id)
    return Timing(std.id, std.label, speed, ui, tck, std.vddq_v,
                  float(rise_ps) * 1e-12 if rise_ps else 0.0, terms, missing, assumed)


# --- margins ---------------------------------------------------------------------------

def composite_window(bits: Sequence[tuple[float, float]], lose_early_s: float,
                     lose_late_s: float) -> tuple[float, float, float]:
    """The strobe positions in which every bit is valid.

    Each of *bits* is ``(offset, width)``: the strobe's instant less the
    bit's eye centre as routed, and the eye's width. Moving the strobe by
    ``x`` from where it is, bit *i* is valid while

        -offset_i - width_i / 2 + lose_early  <=  x  <=
        -offset_i + width_i / 2 - lose_late

    (*lose_early*: what must pass between the eye opening and the strobe,
    a setup time; *lose_late*: between the strobe and the eye closing, a
    hold time). Returns ``(lo, hi, per_bit)``: the range in which all bits
    are valid (``-lo`` is the setup margin as routed, ``hi`` the hold
    margin, ``(hi - lo) / 2`` the margin with the strobe centred), and the
    smallest ``(width - lose_early - lose_late) / 2`` of any bit (the margin
    were each bit centred on its own)."""
    if not bits:
        return 0.0, 0.0, 0.0
    lo = max(-d - w / 2 + lose_early_s for d, w in bits)
    hi = min(-d + w / 2 - lose_late_s for d, w in bits)
    per_bit = min((w - lose_early_s - lose_late_s) / 2 for _d, w in bits)
    return lo, hi, per_bit


def _data_margin(direction: str, bits: Sequence[tuple[float, float]], t: Timing,
                 height_v: float | None) -> Margin | None:
    """The lane's write or read margin, or ``None`` when the device's
    parameters for it are not there."""
    terms: list[Term] = []
    complete = True
    note = ""
    h_margin = None
    if direction == WRITE:
        skew = t.terms.get("ctrl_tx_skew")
        if "TdIVW" in t.terms:
            half = t.terms["TdIVW"].value_s / 2
            early = late = half
            terms.append(t.terms["TdIVW"])
            if "VdIVW" in t.terms and height_v is not None:
                h_margin = height_v - t.terms["VdIVW"].value_s
        elif "tDS_vref" in t.terms and "tDH_vref" in t.terms:
            early, late = t.terms["tDS_vref"].value_s, t.terms["tDH_vref"].value_s
            terms += [t.terms["tDS_vref"], t.terms["tDH_vref"]]
        else:
            return None
        if skew is not None:
            early, late = early + skew.value_s, late + skew.value_s
            terms.append(skew)
        else:
            complete = False
            note = "ideal controller: its data-to-strobe output skew is not set"
    else:
        if "tDQSQ" not in t.terms or "tQH" not in t.terms:
            return None
        early = t.terms["tDQSQ"].value_s
        late = t.ui_s - t.terms["tQH"].value_s
        terms += [t.terms["tDQSQ"], t.terms["tQH"]]
        su, ho = t.terms.get("ctrl_rx_setup"), t.terms.get("ctrl_rx_hold")
        if su is not None and ho is not None:
            early, late = early + su.value_s, late + ho.value_s
            terms += [su, ho]
        else:
            complete = False
            note = "the controller's receiver setup and hold are not set: this is the " \
                   "window left for them, not a margin"
    lo, hi, per_bit = composite_window(bits, early, late)
    return Margin(direction, lo, hi, per_bit, terms, h_margin, complete, note)


def _ca_margin(ct: ClockTiming, t: Timing) -> Margin | None:
    if "tIS_vref" not in t.terms or "tIH_vref" not in t.terms or t.tck_s <= 0 \
            or not ct.ck_minus_net_s:
        return None
    n_tck = t.terms["ca_bit_tck"].value_s if "ca_bit_tck" in t.terms else 1.0
    closure = t.get("ca_eye_closure") or 0.0
    offset = t.get("ctrl_ca_offset") or 0.0
    width = n_tck * t.tck_s - closure
    bits = [(d + offset, width) for d in ct.ck_minus_net_s.values()]
    lo, hi, per_bit = composite_window(bits, t.terms["tIS_vref"].value_s,
                                       t.terms["tIH_vref"].value_s)
    terms = [t.terms["tIS_vref"], t.terms["tIH_vref"]]
    terms += [t.terms[k] for k in ("ctrl_ca_offset", "ca_eye_closure") if k in t.terms]
    complete = "ctrl_ca_offset" in t.terms and "ca_eye_closure" in t.terms
    return Margin("address", lo, hi, per_bit, terms, None, complete,
                  "" if complete else "assumes the controller puts the clock's rising edge in "
                  f"the middle of a {n_tck:g} tCK address bit, and an address eye that is "
                  "fully open (it is not simulated)")


# --- simulation ------------------------------------------------------------------------

def _with_odt(models: ModelSet, s: SimSettings, pins: Sequence[tuple[str, str]],
              odt_ohm: float | None) -> ModelSet:
    """*models* with on-die termination *odt_ohm* at the receiving *pins*:
    a resistance to AC ground beside the pin's own input capacitance. Pins
    the user has given an R or C of their own are left alone."""
    if not odt_ohm or odt_ohm <= 0:
        return models
    out = ModelSet(dict(models.pins), models.parts, models.pdn, models.drivers,
                   models.stimuli, models.pin_ibis)
    for d, p in pins:
        key = f"{d}.{p}"
        ov = out.pins.get(key)
        if isinstance(ov, dict) and (ov.get("r") is not None or ov.get("c") is not None):
            continue
        c = models.pin_model(d, p, RECEIVER, s).c_f
        out.pins[key] = {**(ov if isinstance(ov, dict) else {}), "r": float(odt_ohm),
                         "c": c if c is not None else s.receiver_c_f, "role": RECEIVER}
    return out


def _pulses(nc, node: str, s: SimSettings, ui: float, rise: float, spu: int
            ) -> dict[str, np.ndarray]:
    """The response at *node* to one bit from each source of the circuit
    (as ``si._eye_for`` builds its pulse)."""
    period = ui * 160
    stim = wf.bit(ui, rise, period)
    n = min(int(s.fmax(rise) * period), 160 * spu // 2 - 1)
    sol = nc.circuit.solve(stim.freqs(n))
    coeff = stim.harmonics(n)
    out = {}
    for name in nc.sources:
        _t, pulse = wf.synthesize(coeff * sol.transfer(node, name), period, 160 * spu)
        out[name] = pulse[: 40 * spu]
    return out


def _wrap(x: float, period: float) -> float:
    return (x + period / 2) % period - period / 2


def _strobe_centre(pulses: Sequence[tuple[np.ndarray, float]], spu: int) -> float | None:
    """The phase (samples, 0 .. spu) half a unit interval after the strobe's
    crossings, for a strobe toggling every bit: the pair's difference where
    both legs are there, else the one leg against its mean."""
    clk = np.arange(_NBITS) % 2
    start = 32 * spu
    p0, v0 = pulses[0]
    wave = eyemod.waveform_from_pulse(p0, clk, spu, v_high=v0)
    if len(pulses) > 1:
        p1, v1 = pulses[1]
        wave = wave - eyemod.waveform_from_pulse(p1, 1 - clk, spu, v_high=v1)
        thr = 0.0
    else:
        thr = float(wave[start:].mean())
    return eyemod._crossing_centre(wave, spu, start, thr)


def _lane_pins(board, xnets, lane: Lane, driving: str
               ) -> tuple[dict[tuple[str, str], str], dict[str, tuple[str, str]]]:
    """Roles of every pin on the lane's nets with part *driving* as the
    driver, and each net's driving pin."""
    roles: dict[tuple[str, str], str] = {}
    drv: dict[str, tuple[str, str]] = {}
    for n in lane.nets:
        for m in _xnet(xnets, n).nets:
            for d, p in active_pins(board, m):
                if d == driving and n not in drv:
                    roles[(d, p)] = DRIVER
                    drv[n] = (d, p)
                else:
                    roles[(d, p)] = RECEIVER
    return roles, drv


def simulate_lane(board, xnets, iface: Interface, lane: Lane, lt: LaneTiming,
                  direction: str, t: Timing, s: SimSettings, models: ModelSet,
                  setup: DdrSetup, *, crosstalk: bool = True, curves=None) -> LaneQuality:
    """The lane's data eyes and strobe position in one direction (see the
    module docstring)."""
    ctrl = iface.controller
    driving, receiving = (ctrl, lane.memory) if direction == WRITE else (lane.memory, ctrl)
    roles, drv = _lane_pins(board, xnets, lane, driving)
    rx: dict[str, tuple[str, str]] = {}
    for n in lane.nets:
        pin = next(((d, p) for m in _xnet(xnets, n).nets for d, p in active_pins(board, m)
                    if d == receiving), None)
        if pin is not None:
            rx[n] = pin
    odt = iface.setup.odt_ohm.get("memory" if direction == WRITE else "controller")
    rx_pins = [k for k, r in roles.items() if r == RECEIVER and k[0] == receiving]
    mset = _with_odt(models, s, rx_pins, odt)
    ui = t.ui_s
    notes: list[str] = []
    if not odt:
        notes.append("No ODT set: the receivers are unterminated.")

    def model_of(nc, pin) -> tuple[float, float, str]:
        m = nc.pin_models.get(pin)
        rise = m.rise_s if m is not None and m.rise_s else s.rise_s
        swing = m.v_swing if m is not None and m.v_swing else s.v_io
        return rise, swing, (m.describe() if m is not None else "")

    spu = _SPU
    # The strobe: each leg through its own net.
    strobe: list[tuple[np.ndarray, float]] = []
    for leg in (lane.dqs_p, lane.dqs_n):
        if leg is None or leg not in drv or leg not in rx:
            continue
        nc = build_net_circuit(board, _xnet(xnets, leg).nets, roles=roles,
                               drivers={drv[leg]: "drv"}, settings=s, models=mset, depth=1)
        if "drv" not in nc.sources or rx[leg] not in nc.pin_nodes:
            continue
        rise, swing, _desc = model_of(nc, drv[leg])
        strobe.append((_pulses(nc, nc.pin_nodes[rx[leg]], s, ui, rise, spu)["drv"], swing))
    c_dqs = _strobe_centre(strobe, spu) if strobe else None
    if c_dqs is None:
        notes.append("The strobe could not be simulated; its position is from the flight "
                     "times.")
    # Coupled stretches between the lane's nets.
    pairs: dict = {}
    if crosstalk and len(lane.nets) > 1:
        from fysa.coupling import ScanSettings, _scan_pairs, segments_of
        from fysa.solver2d.coupling_xsec import load_curves
        if curves is None:
            curves = load_curves(board.stackup, None)
        segs = segments_of(board, xnets, lane.nets)
        pairs = _scan_pairs(board, segs, segs, curves, ScanSettings(), lambda _m: None)
    bits = eyemod.prbs(7, _NBITS)
    eyes: list[BitEye] = []
    offsets: dict[str, float] = {}
    for n in lane.dq:
        if n not in drv or n not in rx:
            notes.append(f"{n}: no pin on {driving} or {receiving}; not simulated.")
            continue
        mine = sorted(((a, pr) for (a, v), pr in pairs.items() if v == n and a != n
                       and a in drv), key=lambda ap: -ap[1].score)[: s.max_aggressors]
        aggs = [a for a, _pr in mine]
        order = {a: i for i, a in enumerate(aggs)}
        stretches = [st for _a, pr in mine for st in pr.stretches]
        between = [st for (a, b), pr in pairs.items()
                   if a in order and b in order and order[a] < order[b] for st in pr.stretches]
        nets = [*_xnet(xnets, n).nets, *(m for a in aggs for m in _xnet(xnets, a).nets)]
        nc = build_net_circuit(
            board, nets, stretches=stretches, roles=roles,
            drivers={drv[n]: "drv", **{drv[a]: f"agg:{a}" for a in aggs}}, settings=s,
            models=mset, depth=1, agg_stretches=between if s.couple_aggressors else (),
            bundle=s.couple_aggressors and len(aggs) > 1)
        if "drv" not in nc.sources or rx[n] not in nc.pin_nodes:
            notes.append(f"{n}: no driver in the circuit; not simulated.")
            continue
        rise, swing, desc = model_of(nc, drv[n])
        ps = _pulses(nc, nc.pin_nodes[rx[n]], s, ui, rise, spu)
        p = ps["drv"]
        wave = eyemod.waveform_from_pulse(p, bits, spu, v_high=swing)
        try:
            met = eyemod.eye_metrics(wave, spu, bits=bits,
                                     max_delay_ui=eyemod.delay_search_ui(p, spu))
        except Exception as e:  # noqa: BLE001 - an eye that can't be measured is reported
            notes.append(f"{n}: eye not measurable ({e}).")
            continue
        start = max(16, int(np.argmax(np.abs(p))) // spu + 4) * spu
        thr = 0.5 * (met.level_one + met.level_zero)
        c_dq = eyemod._crossing_centre(wave, spu, start, thr)
        e = BitEye(net=n, direction=direction, driver_pin=".".join(drv[n]),
                   receiver_pin=".".join(rx[n]), driver_model=desc, swing_v=swing,
                   eye_height_v=met.height_v,
                   eye_width_ui=met.width_ui if np.isfinite(met.width_ui) else 0.0,
                   aggressors=len(aggs), wave=wave, wave_skip_ui=start // spu)
        if aggs and c_dq is not None:
            # Peak distortion of the aggressors' bits (Casper et al., as
            # fysa.sim.eye): the sum of their cursors' magnitudes at the
            # sampling instant, and at the crossing for the width.
            k0 = round(c_dq) % spu
            kx = round(c_dq + spu / 2) % spu
            at_centre = at_cross = 0.0
            for a in aggs:
                pa = ps.get(f"agg:{a}")
                if pa is None:
                    continue
                _r, a_swing, _d = model_of(nc, drv[a])
                at_centre += a_swing * float(np.abs(pa[k0::spu]).sum())
                at_cross += a_swing * float(np.abs(pa[kx::spu]).sum())
            e.xtalk_v = at_centre
            # To time through the data edge's own slope at its crossings:
            # a first-order conversion, FYSA's own estimate.
            seg = wave[start:] - thr
            i = np.nonzero(np.signbit(seg[1:]) != np.signbit(seg[:-1]))[0]
            if len(i):
                slope = float(np.median(np.abs(seg[i + 1] - seg[i])))      # V per sample
                if slope > 0:
                    e.xtalk_width_ui = min(1.0, at_cross / slope / spu)
        static = None
        f = lt.flights.get(n)
        if lt.t_dqs_s is not None and f is not None:
            static = lt.t_dqs_s - f.total_s
        if c_dqs is not None and c_dq is not None:
            off = _wrap(c_dqs - c_dq, spu) * ui / spu
            # Package delays from a pin delay table are not in the circuit.
            off += _table_package(lt, n)
            if static is not None:
                off += round((static - off) / ui) * ui
            e.strobe_offset_s = off
            offsets[n] = off
        elif static is not None:
            e.strobe_offset_s = static
            offsets[n] = static
        eyes.append(e)
    pos = None
    if offsets:
        pos = StrobePosition(ctrl, lane.index, lane.memory, direction, receiving, ui, offsets,
                             "simulated" if c_dqs is not None else "flight times")
    return LaneQuality(lane.index, direction, eyes, pos, notes=notes)


def _table_package(lt: LaneTiming, net: str) -> float:
    """Strobe less data package delay from a pin delay table (an IBIS pin's
    L is already in the simulated circuit)."""
    def pkg(n: str | None) -> float:
        f = lt.flights.get(n or "")
        return f.package_s if f is not None and f.pkg_source == "pin delay table" else 0.0
    legs = [n for n in lt.flights if lt.flights[n].role in ("dqs_p", "dqs_n")]
    strobe = sum(pkg(n) for n in legs) / len(legs) if legs else 0.0
    return strobe - pkg(net)


def _static_quality(iface: Interface, lane: Lane, lt: LaneTiming, direction: str,
                    t: Timing) -> LaneQuality:
    """With no simulation: the strobe's position from the flight times."""
    offsets = {n: -d for n, d in lt.dq_minus_dqs_s.items() if n in lane.dq}
    at = lane.memory if direction == WRITE else iface.controller
    pos = StrobePosition(iface.controller, lane.index, lane.memory, direction, at, t.ui_s,
                         offsets, "flight times") if offsets else None
    return LaneQuality(lane.index, direction, [], pos,
                       notes=["Not simulated: eyes are taken as fully open."])


# --- the memory's data mask ------------------------------------------------------------

def data_mask(t: Timing) -> eye_mask.Mask | None:
    """The memory's data mask: the project's TdIVW and VdIVW where both are
    set, else the built-in one of the standard at this data rate."""
    if t.ui_s <= 0:
        return None
    w, h = t.terms.get("TdIVW"), t.terms.get("VdIVW")
    if w is not None and h is not None:
        x = 0.5 - w.value_s / t.ui_s / 2
        return eye_mask.Mask(eye_mask.CUSTOM, "Typed-in mask", x, x, h.value_s / 2)
    if t.standard != "lpddr4":
        return None
    rate = 1.0 / t.ui_s
    return next((m for k, m in eye_mask.builtin_masks().items() if k.startswith("lpddr4_")
                 and m.rate_bps and m.rate_bps[0] <= rate <= m.rate_bps[1]), None)


def judge_masks(q: LaneQuality, t: Timing, training: dict[str, bool]) -> None:
    """Hold each data eye of a simulated write to the memory's data mask.

    The mask's middle is the strobe: on the bit's own centre where the
    controller deskews each bit; as routed where it is set not to centre the
    strobe; else with the strobe centred on the lane. Its middle voltage is
    midway between that bit's own levels (a trained reference). The lane's
    crosstalk is not in the simulated bits, so half of its worst peak to peak
    is added to the mask's voltage each side, and what it takes off the eye's
    width to the mask's width. The controller's data-to-strobe skew widens
    the mask by itself on each side; without that figure, entering the mask
    is a failure and clearing it is not judged."""
    mask = data_mask(t)
    if q.direction != WRITE or q.strobe is None or mask is None:
        return
    skew = t.terms.get("ctrl_tx_skew")
    if training.get("per_bit_deskew"):
        where = "with each bit deskewed"
    elif training.get("write_centring") is False:
        where = "with the strobe as routed"
    else:
        where = "with the strobe centred on the lane" + (
            "" if training.get("write_centring") else " (assumed)")
    for e in q.bits:
        if e.net not in q.strobe.offsets_s or not e.wave.size:
            continue
        off = 0.0
        if "as routed" in where:
            off = q.strobe.offsets_s[e.net]
        elif "lane" in where:
            off = q.strobe.after_centring_s(e.net)
        try:
            eye = eyemod.eye_diagram(e.wave, _SPU, skip_ui=e.wave_skip_ui, max_traces=0)
        except ValueError as err:
            q.notes.append(f"{e.net}: no eye to hold to the mask ({err}).")
            continue
        m = eye_mask.judge(
            eye, mask, diff=False, rate_bps=1.0 / t.ui_s, at_ui=off / t.ui_s,
            jitter_ui=e.xtalk_width_ui + (2 * skew.value_s / t.ui_s if skew else 0.0),
            grow_v=e.xtalk_v / 2)
        m = replace(m, basis=f"Judged {where}, crosstalk included.")
        if m.judged and m.status != FAIL and skew is None:
            m = replace(m, status=eye_mask.NOT_JUDGED, why=(
                f"it clears by {m.margin_pct:.0f} % for an ideal strobe, and the controller's "
                "data-to-strobe output skew is not set (ctrl_tx_skew_ps)"))
        e.mask = m


# --- one interface ---------------------------------------------------------------------

def _fmt(v: float | None, ui: float = 0.0) -> str:
    if v is None:
        return "-"
    out = f"{v * 1e12:+.1f} ps"
    return out + (f" ({v / ui:+.3f} UI)" if ui > 0 else "")


def _rule_checks(iface: Interface, t: Timing, lanes: Sequence[LaneTiming],
                 clock: Sequence[ClockTiming]) -> list[DdrCheck]:
    """The skews beside each vendor's layout rule for this standard. For
    information unless the project picks one (``rule_set``): each was
    written for that vendor's controller."""
    out: list[DdrCheck] = []
    picked = iface.setup.rule_set
    tier = ddr_data.TIER_VENDOR_RULE
    for rid, rule in ddr_data.layout_rules().items():
        if iface.standard not in rule.standards and rid != picked:
            continue
        mine = rid == picked

        def add(name: str, lo_hi: tuple[float, float], window: tuple[float, float] | None,
                rule=rule, mine=mine) -> None:
            if window is None:
                return
            ok = window[0] <= lo_hi[0] and lo_hi[1] <= window[1]
            out.append(DdrCheck(
                f"{name} [{rule.label}]",
                f"{lo_hi[0] * 1e12:+.1f} to {lo_hi[1] * 1e12:+.1f} ps",
                f"{window[0] * 1e12:g} to {window[1] * 1e12:g} ps",
                (PASS if ok else WARN) if mine else INFO, tier))
        for lt in lanes:
            if lt.dq_minus_dqs_s:
                add(f"lane {lt.lane} DQ - DQS", (lt.dq_dqs_min_s, lt.dq_dqs_max_s),
                    rule.window_s("dq_minus_dqs_ps"))
            if lt.ck_minus_dqs_s is not None:
                w = rule.window_s("ck_minus_dqs_ps", t.speed)
                if w is None and "ck_minus_dqs_tck" in rule.raw and t.tck_s > 0:
                    lo, hi = rule.raw["ck_minus_dqs_tck"]
                    w = (lo * t.tck_s, hi * t.tck_s)
                add(f"lane {lt.lane} CK - DQS at {lt.memory}",
                    (lt.ck_minus_dqs_s, lt.ck_minus_dqs_s), w)
            lim = rule.limit_s("dqs_pair_ps")
            if lim is not None and lt.dqs_pair_skew_s is not None:
                add(f"lane {lt.lane} DQS pair", (lt.dqs_pair_skew_s, lt.dqs_pair_skew_s),
                    (-lim, lim))
        for ct in clock:
            if ct.ck_minus_net_s:
                v = ct.ck_minus_net_s.values()
                add(f"CK - address/command at {ct.memory}", (min(v), max(v)),
                    rule.window_s("ck_minus_aca_ps"))
            lim = rule.limit_s("ck_pair_ps")
            if lim is not None and ct.ck_pair_skew_s is not None:
                add(f"CK pair at {ct.memory}", (ct.ck_pair_skew_s, ct.ck_pair_skew_s),
                    (-lim, lim))
    return out


def _checks(iface: Interface, t: Timing, lanes: Sequence[LaneTiming],
            clock: Sequence[ClockTiming], quality: Sequence[LaneQuality]) -> list[DdrCheck]:
    out: list[DdrCheck] = []
    g = ddr_data.guides()
    fysa = ddr_data.TIER_FYSA
    train = iface.setup.training
    guide = (g.get("dq_dqs_skew_ps") or {}).get(t.standard)
    pair = g.get("pair_skew_ps")
    for lt in lanes:
        if lt.dq_minus_dqs_s and guide:
            worst = max(abs(lt.dq_dqs_min_s), abs(lt.dq_dqs_max_s))
            out.append(DdrCheck(
                f"lane {lt.lane} DQ to DQS skew", f"{worst * 1e12:.1f} ps",
                f"<= {guide:g} ps", WARN if worst > guide * 1e-12 else PASS, fysa))
        if lt.dqs_pair_skew_s is not None and pair:
            out.append(DdrCheck(
                f"lane {lt.lane} DQS pair skew", f"{abs(lt.dqs_pair_skew_s) * 1e12:.1f} ps",
                f"<= {pair:g} ps",
                WARN if abs(lt.dqs_pair_skew_s) > pair * 1e-12 else PASS, fysa))
        tdqss = t.terms.get("tDQSS")
        if lt.ck_minus_dqs_s is not None and tdqss is not None:
            inside = abs(lt.ck_minus_dqs_s) <= tdqss.value_s
            levels = train.get("write_levelling")
            if inside:
                status, how = PASS, "as routed"
            elif levels is False:
                status, how = FAIL, "and the controller does not write-level"
            else:
                status, how = WARN, "needs write levelling" + (
                    "" if levels else " (not confirmed for this controller)")
            out.append(DdrCheck(
                f"lane {lt.lane} DQS to CK at {lt.memory} (tDQSS)",
                f"{_fmt(lt.ck_minus_dqs_s)}, {how}", f"+/-{tdqss.value_s * 1e12:.0f} ps",
                status, tdqss.tier))
    for q in quality:
        m = q.margin
        if m is None:
            continue
        centres = train.get("write_centring" if q.direction == WRITE else "read_centring")
        deskew = train.get("per_bit_deskew")
        name = f"lane {q.lane} {q.direction} window"
        tier = m.terms[0].tier if m.terms else fysa
        value = (f"setup {_fmt(m.setup_s)}, hold {_fmt(m.hold_s)} as routed; "
                 f"{_fmt(m.centred_s)} each side centred; {_fmt(m.per_bit_s)} per bit")
        if not m.complete and q.direction == READ:
            status = INFO if m.centred_s >= 0 else WARN
        elif (m.per_bit_s if deskew else m.centred_s) < 0:
            status = FAIL
        elif m.centred_s < 0:
            status = WARN                       # only per-bit deskew, set, saves it
        elif min(m.setup_s, m.hold_s) < 0:
            status = FAIL if centres is False else WARN
        else:
            status = PASS
        out.append(DdrCheck(name, value, ">= 0" + (f"; {m.note}" if m.note else ""),
                            status, tier))
        if m.height_v is not None:
            out.append(DdrCheck(f"lane {q.lane} {q.direction} eye height over the mask",
                                f"{m.height_v * 1e3:+.0f} mV", ">= 0",
                                FAIL if m.height_v < 0 else PASS, ddr_data.TIER_USER))
    for q in quality:
        held = [(e.net, e.mask) for e in q.bits if e.mask is not None]
        if not held:
            continue
        rank = {FAIL: 0, eye_mask.NOT_JUDGED: 1, WARN: 2, PASS: 3}
        net, k = min(held, key=lambda nm: (rank[nm[1].status], nm[1].margin_pct))
        out.append(DdrCheck(
            f"lane {q.lane} {q.direction} data mask", f"{k.margin_text} at {net}",
            f"clear of {k.mask.label}" + (f"; {k.why}" if k.why else ""),
            k.status if k.judged else INFO,
            ddr_data.TIER_USER if k.mask.id == eye_mask.CUSTOM else "quoted"))
    for ct in clock:
        if ct.ck_pair_skew_s is not None and pair:
            out.append(DdrCheck(
                f"CK pair skew at {ct.memory}", f"{abs(ct.ck_pair_skew_s) * 1e12:.1f} ps",
                f"<= {pair:g} ps",
                WARN if abs(ct.ck_pair_skew_s) > pair * 1e-12 else PASS, fysa))
        m = ct.margin
        if m is not None:
            status = FAIL if min(m.setup_s, m.hold_s) < 0 else PASS
            out.append(DdrCheck(
                f"address/command at {ct.memory}",
                f"setup {_fmt(m.setup_s)}, hold {_fmt(m.hold_s)} as routed",
                ">= 0" + (f"; {m.note}" if m.note else ""), status,
                m.terms[0].tier if m.terms else fysa))
    return out


def analyse_interface(board, project, xnets, iface: Interface, *,
                      settings: SimSettings, models: ModelSet, simulate: bool = True,
                      crosstalk: bool = True, progress: Callable[[str], None] | None = None
                      ) -> InterfaceResult:
    say = progress or (lambda _m: None)
    setup = DdrSetup.of(project)
    t = resolve_timing(iface)
    notes: list[str] = []
    # Every net's flights.
    flights: list[PinFlight] = []
    topo: dict[str, NetTopology] = {}
    by: dict[tuple[str, str], PinFlight] = {}
    for n in iface.nets:
        role = iface.roles[n].role if n in iface.roles else ""
        fl, tp = net_flights(board, _xnet(xnets, n), role, iface.controller, iface.memories,
                             settings, models, setup)
        if not fl:
            notes.append(f"{n}: no routed path from {iface.controller} to a memory; left out.")
            continue
        flights += fl
        if tp is not None:
            topo[n] = tp
        for f in fl:
            by[(n, f.memory)] = f

    def flight(n: str | None, memory: str) -> PinFlight | None:
        return by.get((n or "", memory))

    def mean_pair(p: str | None, n: str | None, memory: str
                  ) -> tuple[float | None, float | None]:
        a, b = flight(p, memory), flight(n, memory)
        if a is not None and b is not None:
            return 0.5 * (a.total_s + b.total_s), a.total_s - b.total_s
        one = a or b
        return (one.total_s if one is not None else None), None

    lanes: list[LaneTiming] = []
    for lane in iface.lanes:
        mem = lane.memory
        t_dqs, pair_skew = mean_pair(lane.dqs_p, lane.dqs_n, mem)
        fl = {n: f for n in lane.nets if (f := flight(n, mem)) is not None}
        dq = {n: fl[n].total_s - t_dqs for n in lane.data if n in fl} \
            if t_dqs is not None else {}
        t_ck, _ = mean_pair(iface.ck_p, iface.ck_n, mem)
        lanes.append(LaneTiming(
            lane.index, mem, fl, t_dqs, pair_skew, dq,
            t_ck - t_dqs if t_ck is not None and t_dqs is not None else None))
    clock: list[ClockTiming] = []
    for mem in iface.memories:
        t_ck, pair_skew = mean_pair(iface.ck_p, iface.ck_n, mem)
        ck_f = flight(iface.ck_p, mem) or flight(iface.ck_n, mem)
        nets = {n: t_ck - f.total_s for n in iface.aca
                if (f := flight(n, mem)) is not None} if t_ck is not None else {}
        stubs = {n: f.stub_s for n in iface.aca if (f := flight(n, mem)) is not None}
        if t_ck is None and not nets:
            continue
        ct = ClockTiming(mem, t_ck, pair_skew, ck_f.stub_s if ck_f else 0.0,
                         ck_f.stub_mm if ck_f else 0.0, nets, stubs)
        ct.margin = _ca_margin(ct, t)
        clock.append(ct)
    # Topology: the clock's, else the commonest among address nets.
    kinds = [topo[n] for n in (iface.ck_p, iface.ck_n, *iface.aca) if n in topo]
    multi = [k for k in kinds if k.kind != P2P]
    top = multi[0] if multi else (kinds[0] if kinds else None)
    topology = top.kind if top is not None else P2P
    order = top.order if top is not None else list(iface.memories)
    if any(k.kind != topology for k in multi):
        notes.append("Not every clock, address and control net is routed the same way "
                     f"({topology} is the clock's, or the first net's).")
    # Eyes and strobe positions.
    quality: list[LaneQuality] = []
    can_sim = simulate and t.ui_s > 0
    s = settings
    if can_sim:
        if not t.rise_s:
            notes.append("No edge time is known for this standard: the simulation used the "
                         f"simulation settings' {settings.rise_s * 1e12:.0f} ps edge on "
                         "pins without an IBIS model.")
        s = replace(settings, clock_hz=1.0 / t.ui_s,
                    rise_s=t.rise_s or settings.rise_s, v_io=t.swing_v or settings.v_io)
    curves = None
    for lane, lt in zip(iface.lanes, lanes, strict=True):
        for direction in DIRECTIONS:
            q = None
            if can_sim:
                say(f"DDR {iface.controller}: lane {lane.index} {direction}")
                try:
                    if crosstalk and curves is None:
                        from fysa.solver2d.coupling_xsec import load_curves
                        curves = load_curves(board.stackup, None)
                    q = simulate_lane(board, xnets, iface, lane, lt, direction, t, s, models,
                                      setup, crosstalk=crosstalk, curves=curves)
                except Exception as e:  # noqa: BLE001 - one lane must not stop the rest
                    log.exception("DDR simulation failed for lane %s", lane.index)
                    notes.append(f"Lane {lane.index} {direction}: simulation failed "
                                 f"({type(e).__name__}: {e}); flight times used.")
            if q is None or q.strobe is None:
                keep = q.notes if q is not None else []
                q = _static_quality(iface, lane, lt, direction, t)
                q.notes = [*keep, *q.notes]
            if q.strobe is not None and t.ui_s > 0:
                eyes = {e.net: e for e in q.bits}
                bits = [(off, (eyes[n].width_net_ui if n in eyes else 1.0) * t.ui_s)
                        for n, off in q.strobe.offsets_s.items()]
                height = min((e.height_net_v for e in q.bits), default=None)
                q.margin = _data_margin(direction, bits, t, height)
                judge_masks(q, t, iface.setup.training)
            quality.append(q)
    if not simulate:
        notes.append("Signal quality was not simulated: margins take every eye as fully "
                     "open and the strobe's position from the flight times.")
    no_pkg = sorted({d for f in flights for d, v in ((iface.controller, f.pkg_ctrl_s),
                                                    (f.memory, f.pkg_mem_s)) if v is None})
    if no_pkg:
        notes.append("No package delay for " + ", ".join(no_pkg) + ": skews are pad to pad "
                     "on the board.")
    res = InterfaceResult(iface, t, topology, order, topo, flights, lanes, clock, quality,
                          [], [], notes)
    res.checks = _checks(iface, t, lanes, clock, quality)
    res.rule_checks = _rule_checks(iface, t, lanes, clock)
    res.checks += [c for c in res.rule_checks if c.status != INFO]
    return res


def run_ddr(board, project, xnets=None, *, settings: SimSettings | None = None,
            models: ModelSet | None = None, simulate: bool = True, crosstalk: bool = True,
            progress: Callable[[str], None] | None = None) -> DdrResult:
    """The DDR timing of every memory interface on *board*."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    if xnets is None:
        from fysa.xnets import XnetRules, build_extended_nets
        r = project.xnet_rules if project is not None else {}
        xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                     r.get("min_series_farad", 10e-9)))
    out: list[InterfaceResult] = []
    skipped: list[str] = []
    for iface in recognise(board, project, xnets):
        try:
            out.append(analyse_interface(board, project, xnets, iface, settings=s,
                                         models=mset, simulate=simulate, crosstalk=crosstalk,
                                         progress=progress))
        except Exception as e:  # noqa: BLE001 - one interface must not stop the rest
            log.exception("DDR timing failed for %s", iface.name)
            skipped.append(f"{iface.name}: {type(e).__name__}: {e}")
    return DdrResult(out, s, simulate, skipped)


def strobe_positions(board, project, xnets=None, **kwargs) -> list[StrobePosition]:
    """Every byte lane's :class:`StrobePosition`, for writes and reads: the
    call for code that needs where the strobe sits against the data eye (an
    eye mask). Keyword arguments are :func:`run_ddr`'s."""
    return run_ddr(board, project, xnets, **kwargs).strobe_positions()


# --- JSON ------------------------------------------------------------------------------

def _margin_dict(m: Margin | None, ui: float) -> dict[str, Any] | None:
    if m is None:
        return None

    def both(v: float) -> dict[str, Any]:
        return {"ps": _ps(v), "ui": v / ui if ui > 0 else None}
    return {
        "setup_as_routed": both(m.setup_s), "hold_as_routed": both(m.hold_s),
        "each_side_strobe_centred": both(m.centred_s),
        "each_side_per_bit_deskew": both(m.per_bit_s),
        "window_ps": [_ps(m.lo_s), _ps(m.hi_s)],
        "eye_height_over_mask_v": m.height_v, "complete": m.complete, "note": m.note,
        "terms": [{"name": x.name, "value_ps": _ps(x.value_s), "tier": x.tier,
                   "source": x.source} for x in m.terms]}


def interface_doc(r: InterfaceResult) -> dict[str, Any]:
    t = r.timing
    ui = t.ui_s

    def ui_of(v: float | None) -> float | None:
        return None if v is None or ui <= 0 else v / ui

    lanes = []
    for lt in r.lanes:
        d: dict[str, Any] = {
            "lane": lt.lane, "memory": lt.memory,
            "flight_ps": {n: _ps(f.total_s) for n, f in lt.flights.items()},
            "dq_minus_dqs_ps": {n: _ps(v) for n, v in lt.dq_minus_dqs_s.items()},
            "dq_dqs_min_ps": _ps(lt.dq_dqs_min_s), "dq_dqs_max_ps": _ps(lt.dq_dqs_max_s),
            "dq_spread_ps": _ps(lt.dq_spread_s), "dq_spread_ui": ui_of(lt.dq_spread_s),
            "dqs_pair_skew_ps": _ps(lt.dqs_pair_skew_s),
            "ck_minus_dqs_ps": _ps(lt.ck_minus_dqs_s),
            "ck_minus_dqs_tck": (lt.ck_minus_dqs_s / t.tck_s
                                 if lt.ck_minus_dqs_s is not None and t.tck_s > 0 else None)}
        for direction in DIRECTIONS:
            q = r.lane_quality(lt.lane, direction)
            if q is None:
                continue
            d[direction] = {
                "eyes": [{"net": e.net, "driver": e.driver_pin, "receiver": e.receiver_pin,
                          "driver_model": e.driver_model, "swing_v": e.swing_v,
                          "eye_height_v": e.eye_height_v, "eye_width_ui": e.eye_width_ui,
                          "eye_width_ps": _ps(e.eye_width_ui * ui),
                          "crosstalk_v": e.xtalk_v, "crosstalk_width_ui": e.xtalk_width_ui,
                          "aggressors": e.aggressors,
                          "eye_height_net_v": e.height_net_v,
                          "eye_width_net_ui": e.width_net_ui,
                          "strobe_offset_ps": _ps(e.strobe_offset_s),
                          "eye_mask": e.mask.to_json() if e.mask else None} for e in q.bits],
                "strobe": q.strobe.to_dict() if q.strobe is not None else None,
                "margin": _margin_dict(q.margin, ui), "notes": list(q.notes)}
        lanes.append(d)
    return {
        "name": r.interface.name, **r.interface.to_dict(),
        "standard_label": t.label, "speed": t.speed,
        "data_rate_bps": 1.0 / ui if ui > 0 else None, "ui_ps": _ps(ui) if ui > 0 else None,
        "tck_ps": _ps(t.tck_s) if t.tck_s > 0 else None,
        "topology": {"kind": r.topology, "order": list(r.order),
                     "nets": {n: {"kind": k.kind, "order": k.order}
                              for n, k in r.net_topology.items()}},
        "parameters": [{"name": x.name, "value_ps": _ps(x.value_s) if x.name not in
                        ("VdIVW", "ca_bit_tck") else None,
                        "value": x.value_s, "tier": x.tier, "source": x.source}
                       for x in t.terms.values()],
        "missing_inputs": list(t.missing), "assumed": list(t.assumed),
        "training": dict(r.interface.setup.training),
        "lanes": lanes,
        "clock": [{"memory": c.memory, "ck_flight_ps": _ps(c.t_ck_s),
                   "ck_pair_skew_ps": _ps(c.ck_pair_skew_s), "ck_stub_ps": _ps(c.ck_stub_s),
                   "ck_stub_mm": c.ck_stub_mm,
                   "ck_minus_net_ps": {n: _ps(v) for n, v in c.ck_minus_net_s.items()},
                   "ck_minus_net_ui": {n: ui_of(v) for n, v in c.ck_minus_net_s.items()},
                   "stub_ps": {n: _ps(v) for n, v in c.stubs_s.items()},
                   "spread_ps": _ps(c.spread_s), "margin": _margin_dict(c.margin, ui)}
                  for c in r.clock],
        "flights": [{"net": f.net, "role": f.role, "memory": f.memory,
                     "controller_pin": f.ctrl_pin, "memory_pin": f.mem_pin,
                     "board_ps": _ps(f.board_s), "length_mm": f.length_mm,
                     "package_controller_ps": _ps(f.pkg_ctrl_s),
                     "package_memory_ps": _ps(f.pkg_mem_s), "package_source": f.pkg_source,
                     "total_ps": _ps(f.total_s), "total_ui": ui_of(f.total_s),
                     "stub_ps": _ps(f.stub_s), "stub_mm": f.stub_mm} for f in r.flights],
        "checks": [{"name": c.name, "value": c.value, "limit": c.limit, "status": c.status,
                    "tier": c.tier} for c in r.checks],
        "vendor_rules": [{"name": c.name, "value": c.value, "limit": c.limit,
                          "status": c.status} for c in r.rule_checks],
        "verdict": r.verdict, "notes": list(r.notes)}


ABOUT = ("Guidance, not compliance. Skews and flight times are from the board's field-solved "
         "delays; margins use device parameters quoted from a datasheet table (DDR3) or typed "
         "in, an ideal controller unless its timing is set, and no model of training: "
         "'as routed' is before training, 'strobe centred' is what lane-wide training "
         "reaches, and the spread between a lane's data nets stays unless the controller "
         "deskews each bit.")


def result_doc(res: DdrResult) -> dict[str, Any]:
    """The whole result as plain data (the ``ddr --json`` document, less its
    header)."""
    return {"about": ABOUT, "simulated": res.simulated,
            "interfaces": [interface_doc(r) for r in res.interfaces],
            "skipped": list(res.skipped),
            "settings": res.settings.to_dict()}


__all__ = [
    "ACA", "DM", "DQ", "READ", "WRITE", "BitEye", "ClockTiming", "DdrCheck", "DdrResult",
    "InterfaceResult", "LaneQuality", "LaneTiming", "Margin", "PinFlight", "StrobePosition",
    "Timing", "analyse_interface", "composite_window", "interface_doc", "net_flights",
    "package_delay", "read_pin_delays", "resolve_timing", "result_doc", "run_ddr",
    "simulate_lane", "strobe_positions",
]
