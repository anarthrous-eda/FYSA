"""I2C buses against the standard: rise and fall times, levels, clock limit
and pull-up size at 100 kHz, 400 kHz and 1 MHz.

The limits are those of NXP's UM10204 Rev. 7.0 (Tables 10 and 11) for
Standard-mode, Fast-mode and Fast-mode Plus. For each line (SCL and SDA) of
each bus :mod:`fysa.i2c_bus` finds, the circuit is:

* the **capacitance** of the routed copper (traces from the 2D field solver,
  via barrels and pads), of every device pin, and of any capacitor on the line;
* the **pull-ups** to their supply, and any series resistor between the nets
  of the line;
* the **leakage** of every device pin, taken as pulling the line down, all at
  its largest at once;
* a device pulling the line LOW as its output resistance (its LOW level over
  its test current), or as a fixed level for a buffer's offset side.

It is solved in time without steps: between switchings the circuit is linear,
so its response is a sum of exponentials. Every device is tried as the driver
and the edge is measured at every device, between 0.3 VDD and 0.7 VDD.

Left out: the inductance and delay of the traces and their resistance (below
1 ohm for 100 mm; an I2C edge is far longer than any board), the switching
speed of the pull-down transistor (so a real falling edge is no faster than
the device's own), and hysteresis.

**Pull-up range.** The largest is where the rise time reaches the mode's limit
or the leakage takes the HIGH level's noise margin (0.2 VDD); the smallest is
where a device has to sink more than it is specified for, or the LOW level's
noise margin (0.1 VDD) goes. Both are solved on the same circuit.

**Highest clock** (UM10204 section 7.2.1): 1 / (tLOW + tHIGH + tr + tf), with
the mode's shortest LOW and HIGH and the simulated edges, no higher than the
mode's own limit.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from fysa.i2c_bus import (
    LINES,
    SCL,
    SDA,
    BusDevice,
    I2cBus,
    I2cSetup,
    bus_devices,
    recognise,
    spec_sink,
)
from fysa.netclass import rail_voltage
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.units import parse_si_value

PASS, WARN, FAIL, UNCHECKED, INFO = "PASS", "WARN", "FAIL", "UNCHECKED", "INFO"
C0 = 299_792_458.0
#: Margins below this share of the limit are a warning.
THIN_MARGIN = 0.10
#: Pull-up tried on a line that has none, only to find the range.
_TRIAL_OHM = 4700.0
#: A via's capacitance over that of its barrel alone as a coaxial line: the
#: pads about double it (field solutions of 80 vias: 0.20 pF against 0.10 pF).
VIA_PADS = 2.0
#: Series parts below this are a plain connection.
_LINK_OHM = 1.0
E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3,
       4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)

ABOUT = ("Limits: UM10204 Rev. 7.0, Tables 10 and 11. Every device's leakage is taken at its "
         "largest and pulling the line down. An assumed figure is the I2C limit for a device "
         "(10 µA, 10 pF), not that part's own. Guidance, not compliance.")


@dataclass(frozen=True)
class Mode:
    """One column of UM10204 Tables 10 and 11 (SI units)."""
    key: str
    name: str
    f_hz: float
    t_low: float
    t_high: float
    tr_max: float
    tf_max: float
    cb_max: float
    t_su_dat: float


MODES = (
    Mode("standard", "Standard-mode", 100e3, 4.7e-6, 4.0e-6, 1000e-9, 300e-9, 400e-12, 250e-9),
    Mode("fast", "Fast-mode", 400e3, 1.3e-6, 0.6e-6, 300e-9, 300e-9, 400e-12, 100e-9),
    Mode("fast_plus", "Fast-mode Plus", 1e6, 0.5e-6, 0.26e-6, 120e-9, 120e-9, 550e-12, 50e-9),
)


# --- the line as a circuit ---------------------------------------------------------

@dataclass(frozen=True)
class PullUp:
    designator: str
    node: int
    ohm: float
    volts: float


@dataclass(frozen=True)
class Sink:
    """A device holding the line LOW: ``v0`` behind ``ohm``; ``limit_a`` is
    the most it is specified to sink."""
    name: str
    node: int
    v0: float
    ohm: float
    limit_a: float


@dataclass(frozen=True)
class RcLine:
    """A line as nodes with capacitance to ground, joined by resistors."""
    c: np.ndarray                                  # F per node
    links: tuple[tuple[int, int, float], ...]      # node, node, ohm
    leak: np.ndarray                               # A drawn from each node
    pullups: tuple[PullUp, ...]
    pulldowns: tuple[tuple[int, float], ...] = ()  # node, ohm

    def scaled(self, k: float) -> RcLine:
        """Every pull-up times *k*."""
        return replace(self, pullups=tuple(replace(p, ohm=p.ohm * k) for p in self.pullups))

    @property
    def r_total(self) -> float:
        g = sum(1.0 / p.ohm for p in self.pullups)
        return 1.0 / g if g > 0 else math.inf

    def matrices(self, sink: Sink | None = None) -> tuple[np.ndarray, np.ndarray]:
        n = len(self.c)
        g = np.zeros((n, n))
        b = -self.leak.astype(float)
        for i, j, r in self.links:
            y = 1.0 / r
            g[i, i] += y
            g[j, j] += y
            g[i, j] -= y
            g[j, i] -= y
        for p in self.pullups:
            g[p.node, p.node] += 1.0 / p.ohm
            b[p.node] += p.volts / p.ohm
        for i, r in self.pulldowns:
            g[i, i] += 1.0 / r
        if sink is not None:
            g[sink.node, sink.node] += 1.0 / sink.ohm
            b[sink.node] += sink.v0 / sink.ohm
        return g, b

    def settled(self, sink: Sink | None = None) -> np.ndarray:
        """The node voltages at rest. A line can't be leaked below ground."""
        g, b = self.matrices(sink)
        return np.maximum(np.linalg.solve(g, b), 0.0)

    def response(self, v0: np.ndarray, sink: Sink | None = None
                 ) -> tuple[Callable[[np.ndarray], np.ndarray], float]:
        """``(v(t), slowest time constant)`` from *v0*: exact, from the
        eigenvalues of the symmetric form of C dv/dt = b - G v."""
        g, b = self.matrices(sink)
        root = np.sqrt(self.c)
        lam, q = np.linalg.eigh(g / root[:, None] / root[None, :])
        end = np.linalg.solve(g, b)
        a = q.T @ (root * (np.asarray(v0) - end))

        def v(t: np.ndarray) -> np.ndarray:
            t = np.atleast_1d(np.asarray(t, float))
            e = np.exp(-np.outer(np.maximum(t, 0.0), lam))
            return end + (e * a) @ q.T / root
        return v, 1.0 / float(lam[0])


def _crossings(v: Callable[[np.ndarray], np.ndarray], node: int, wanted: Sequence[float],
               rising: bool, tau: float) -> list[float]:
    """When ``v`` at *node* first passes each level (inf: never)."""
    grid = np.concatenate(([0.0], np.geomspace(tau * 1e-6, tau * 40.0, 240)))
    coarse = v(grid)[:, node]
    out = []
    for level in wanted:
        hit = np.flatnonzero(coarse >= level if rising else coarse <= level)
        if hit.size == 0:
            out.append(math.inf)
            continue
        k = int(hit[0])
        if k == 0:
            out.append(0.0)
            continue
        lo, hi = grid[k - 1], grid[k]
        for _ in range(3):             # each pass narrows the bracket 32 times
            t = np.linspace(lo, hi, 33)
            y = v(t)[:, node]
            j = int(np.argmax(y >= level if rising else y <= level))
            lo, hi = t[max(j - 1, 0)], t[j]
        out.append(float(0.5 * (lo + hi)))
    return out


@dataclass(frozen=True)
class Edge:
    """The slowest edge, 0.3 to 0.7 VDD, and between which devices."""
    seconds: float
    driver: str
    at: str


def edge(line: RcLine, sinks: Sequence[Sink], at: Sequence[tuple[str, int]], vdd: float,
         rising: bool) -> Edge:
    worst = Edge(0.0, "", "")
    high = line.settled()
    # Devices on the same node see the same edge, and alike drivers make it.
    spots = {node: name for name, node in reversed(at)}
    alike = {(s.node, s.v0, s.ohm): s for s in reversed(sinks)}
    share = (0.3, 0.7) if rising else (0.7, 0.3)
    for s in alike.values():
        low = line.settled(s)
        v, tau = line.response(low if rising else high, None if rising else s)
        for node, name in spots.items():
            first, last = _crossings(v, node, [q * vdd for q in share], rising, tau)
            dt = last - first if math.isfinite(last) else math.inf
            if dt > worst.seconds or not worst.driver:
                worst = Edge(dt, s.name, name)
    return worst


@dataclass(frozen=True)
class Levels:
    low_v: float                      # highest settled LOW at any device
    low_driver: str
    high_v: float                     # lowest settled HIGH at any device
    sink_a: float                     # the most-loaded device's current
    sink_limit_a: float
    sink_driver: str
    #: The LOW level of a buffer's offset side, when one is the worst.
    offset: bool = False


def levels(line: RcLine, sinks: Sequence[Sink], at: Sequence[tuple[str, int]],
           offsets: frozenset[str] = frozenset()) -> Levels:
    nodes = [n for _, n in at] or [0]
    high = float(line.settled()[nodes].min())
    low, who, load = 0.0, "", (-1.0, 0.0, 1.0, "")
    for s in sinks:
        v = line.settled(s)
        top = float(v[nodes].max())
        if top > low:
            low, who = top, s.name
        amps = max(float(v[s.node] - s.v0) / s.ohm, 0.0)
        if amps / s.limit_a > load[0]:
            load = (amps / s.limit_a, amps, s.limit_a, s.name)
    return Levels(low, who, high, load[1], load[2], load[3], who in offsets)


# --- a bus line of the board ---------------------------------------------------------

@dataclass
class LineResult:
    """One line (SCL or SDA) of a bus."""
    which: str
    nets: tuple[str, ...]
    devices: list[BusDevice]
    c_copper_f: float
    c_devices_f: float
    c_parts_f: float                  # capacitors on the line
    c_extra_f: float                  # off-board, typed in
    length_mm: float
    pullups: list[PullUp]
    leak_a: float
    line: RcLine = field(repr=False)
    points: list[tuple[str, int]] = field(repr=False, default_factory=list)
    #: The pull-up is only a trial value: the line has none.
    no_pullup: bool = False
    vdd: float = 3.3
    notes: list[str] = field(default_factory=list)

    @property
    def cb_f(self) -> float:
        return self.c_copper_f + self.c_devices_f + self.c_parts_f + self.c_extra_f

    @property
    def r_ohm(self) -> float | None:
        return None if self.no_pullup else self.line.r_total


@dataclass(frozen=True)
class Check:
    name: str
    line: str                          # SCL, SDA or "" for the bus
    value: float | None
    limit: float | None
    unit: str
    status: str
    #: Room left, as a share of the limit (negative: over).
    margin: float | None = None
    detail: str = ""


@dataclass(frozen=True)
class PullUpRange:
    """The pull-up one line needs at one speed: all of its pull-ups in
    parallel."""
    r_min: float
    r_max: float
    now: float | None
    #: "keep", "change" (to ``suggested``) or "none" (no value works)
    action: str
    suggested: float | None = None
    limited_by: str = ""

    @property
    def possible(self) -> bool:
        return self.r_max >= self.r_min


@dataclass
class ModeResult:
    mode: Mode
    verdict: str
    checks: list[Check]
    rise: dict[str, Edge]
    fall: dict[str, Edge]
    pullup: dict[str, PullUpRange]
    #: 1 / (tLOW + tHIGH + tr + tf) with this mode's shortest times.
    f_period_hz: float | None
    #: The bus itself (its edges, levels, capacitance) meets the mode.
    bus_ok: bool


@dataclass
class BusResult:
    bus: I2cBus
    vdd: float
    vdd_source: str
    lines: dict[str, LineResult]
    modes: list[ModeResult]
    #: Highest clock within the standard as the board is (None: no mode is met).
    fmax_bus_hz: float | None = None
    #: Lowest rated clock of the devices whose rating is known.
    fmax_devices_hz: float | None = None
    fmax_device: str = ""
    #: The clock the edges alone allow, whatever the limits say: at the fastest
    #: mode the devices are rated for (400 kHz when a rating is not known).
    fmax_period_hz: float | None = None
    #: Highest clock the bus could meet with other pull-ups.
    fmax_changed_hz: float | None = None
    unrated: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.bus.name

    @property
    def fmax_hz(self) -> float | None:
        if self.fmax_bus_hz is None:
            return None
        return min(self.fmax_bus_hz, self.fmax_devices_hz or math.inf)

    @property
    def nets(self) -> tuple[str, ...]:
        return (*self.bus.scl.nets, *self.bus.sda.nets)

    @property
    def verdict(self) -> str:
        """At Standard-mode, which every bus has to meet; a faster mode is a
        choice."""
        return FAIL if self.bus.faults else self.modes[0].verdict


@dataclass
class I2cResult:
    buses: list[BusResult]
    notes: list[str] = field(default_factory=list)
    #: The nets' copper, for a run that changes only devices or pull-ups.
    copper: Copper | None = field(repr=False, default=None)

    @property
    def flagged(self) -> bool:
        return any(b.verdict in (WARN, FAIL) for b in self.buses)


def _grid(sides: tuple[float, float] | None) -> tuple[float, float] | None:
    """The ground copper beside a trace on a 10 % grid of distances: each new
    pair is a field solution of its own, and a step changes the capacitance by
    about 1 % at most."""
    if sides is None:
        return None
    a, b = (10.0 ** (round(24.0 * math.log10(max(q, 1e-3))) / 24.0)
            if math.isfinite(q) else q for q in sides)
    return a, b


@dataclass
class Copper:
    """The routed copper of each net of the buses."""
    c_f: dict[str, float]
    length_mm: dict[str, float]
    notes: dict[str, str] = field(default_factory=dict)


def copper_capacitance(board, nets: Sequence[str], s: SimSettings,
                       progress: Callable[[str], None] | None = None) -> Copper:
    """The capacitance of the nets' traces, pads and vias. Each different
    trace cross-section is one field solution, several at a time."""
    from fysa.sim.netgraph import ViaOptions, build_graph
    from fysa.solver2d.batch import run_all
    from fysa.solver2d.board_xsec import trace_impedance
    # The field solution of every via would take far longer than the traces
    # for a pF or so a line: the coaxial barrel, and the pads as a factor.
    vias = replace(ViaOptions.from_settings(s), fields=False, pads=False)
    g = build_graph(board, nets, (), pads=s.pads, via_options=vias,
                    gaps=False, cap_esr_ohm=s.cap_esr_ohm, cap_esl_h=s.cap_esl_h,
                    sides=s.side_copper)
    pieces = [(p.net, p.length_mm, (p.layer_id, round(p.width_mm, 3), _grid(p.sides_mm)))
              for p in [*g.lines, *g.pad_stubs]]
    sections = list(dict.fromkeys(k for _, _, k in pieces))

    def solve(k: tuple) -> float | str:
        try:
            return trace_impedance(board.stackup, *k).c_pf_per_mm
        except Exception as e:  # noqa: BLE001 - one odd trace must not stop the bus
            return str(e)

    def told(done: int, total: int) -> None:
        if progress:
            progress(f"I2C: trace cross-sections, {done} of {total}…")
    solved = dict(zip(sections, run_all([lambda k=k: solve(k) for k in sections], told),
                      strict=True))
    out = Copper(dict.fromkeys(nets, 0.0), {n: g.routed_length_mm(n) for n in nets})
    for net, mm, k in pieces:
        pf = solved[k]
        if isinstance(pf, str):
            out.notes[net] = (f"{net}: a trace could not be solved ({pf}); 1 pF per 10 mm "
                              "is used for it.")
            pf = 0.1
        out.c_f[net] += pf * mm * 1e-12
    for q in g.barrels:
        out.c_f[q.net] += VIA_PADS * q.barrel_delay_s / q.z0
    return out


def _ohms(q) -> float | None:
    """A resistor's value, also from a text with its tolerance ("2.2K 1%")."""
    if q.value is not None:
        return q.value
    text = re.sub(r"[±(]*\s*\d+(?:\.\d+)?\s*%\)?", "", q.value_text).strip()
    try:
        return parse_si_value(text) if text else None
    except ValueError:
        return None


def _supply(xnets: Sequence, own: dict[str, float], s: SimSettings
            ) -> tuple[float, str, list[str]]:
    if own.get("vdd_v"):
        return own["vdd_v"], "typed in", []
    found = {q.to_net: v for x in xnets for q in x.shunts
             if q.kind == "R" and q.to_role == "power" and (v := rail_voltage(q.to_net)) and v > 0}
    if found:
        net = max(found, key=lambda k: found[k])
        notes = [] if len(set(found.values())) == 1 else [
            "Pull-ups go to supplies of different voltage ("
            + ", ".join(f"{n} {v:g} V" for n, v in sorted(found.items())) + ")."]
        return found[net], net, notes
    return s.v_io, "assumed", [f"The supply voltage could not be read from the board: "
                               f"{s.v_io:g} V is assumed."]


def build_line(board, bus: I2cBus, which: str, vdd: float, setup: I2cSetup, models: ModelSet,
               copper: Copper, rejected: Sequence = ()) -> LineResult:
    x = bus.line(which)
    own = setup.buses.get(bus.name, {})
    devices = bus_devices(board, x, which, vdd, setup, models)
    cu = {n: copper.c_f[n] for n in x.nets}
    length = sum(copper.length_mm[n] for n in x.nets)
    notes = [copper.notes[n] for n in x.nets if n in copper.notes]
    if length == 0:
        notes.append(f"{', '.join(x.nets)}: no routed traces found, so no copper capacitance.")

    # Nodes: the nets, joined where only a 0 ohm link or a coil is between them.
    parent = {n: n for n in x.nets}

    def find(n: str) -> str:
        while parent[n] != n:
            n = parent[n]
        return n
    series = []
    for lk in x.links:
        if lk.kind == "C":
            notes.append(f"{lk.designator} is a capacitor in series with the line: I2C needs a "
                         "DC path. It is taken as a connection.")
        ohm = (lk.value or 0.0) if lk.kind == "R" else 0.0
        if lk.kind == "R" and lk.value is None:
            notes.append(f"{lk.designator}: value {lk.value_text!r} not read; taken as 0 Ω.")
        if ohm < _LINK_OHM:
            parent[find(lk.net_a)] = find(lk.net_b)
        else:
            series.append((lk, ohm))
    roots = sorted({find(n) for n in x.nets})
    idx = {n: roots.index(find(n)) for n in x.nets}
    c = np.full(len(roots), 1e-14)
    leak = np.zeros(len(roots))
    for n, f in cu.items():
        c[idx[n]] += f
    for d in devices:
        c[idx[d.net]] += d.c.value
        leak[idx[d.net]] += d.leak.value
    links = tuple((idx[lk.net_a], idx[lk.net_b], r) for lk, r in series
                  if idx[lk.net_a] != idx[lk.net_b])

    c_parts = 0.0
    pullups: list[PullUp] = []
    downs: list[tuple[int, float]] = []
    for q in x.shunts:
        if q.kind == "C":
            if q.value:
                c_parts += q.value
                c[idx[q.net]] += q.value
        elif q.kind == "R" and q.to_role == "power":
            ohm = _ohms(q)
            if not ohm:
                notes.append(f"{q.designator} pulls {q.net} up to {q.to_net}, but its value "
                             f"({q.value_text or 'none'}) could not be read. Type the pull-up in.")
                continue
            pullups.append(PullUp(q.designator, idx[q.net], ohm,
                                  own.get("vdd_v") or rail_voltage(q.to_net) or vdd))
        elif q.kind == "R" and (ohm := _ohms(q)):
            downs.append((idx[q.net], ohm))
            notes.append(f"{q.designator} ({q.value_text}) pulls {q.net} down to {q.to_net}.")
    main = pullups[0].node if pullups else idx[max(x.nets, key=lambda n: cu[n])]
    if own.get("pullup_ohm"):
        pullups = [PullUp("typed in", main, own["pullup_ohm"], vdd)]
    for r in rejected:
        if set(r.nets) & set(x.nets) and "bussed" in r.reason:
            notes.append(f"{r.designator} is on this line but its pins could not be paired "
                         f"({r.reason}). If it is the pull-up, type its value in.")
    none = not pullups
    if none:
        pullups = [PullUp("trial", main, _TRIAL_OHM, vdd)]
    extra = own.get("extra_f", 0.0)
    c[main] += extra
    line = RcLine(c, links, leak, tuple(pullups), tuple(downs))
    points = [(d.designator, idx[d.net]) for d in devices] or [("line", main)]
    return LineResult(which, x.nets, devices, sum(cu.values()), sum(d.c.value for d in devices),
                      c_parts, extra, length, [] if none else pullups, float(leak.sum()), line,
                      list(dict.fromkeys(points)), none, vdd, notes)


def sinks_of(r: LineResult, mode: Mode) -> list[Sink]:
    """The devices that can pull the line LOW. In Fast-mode Plus a part with
    a switchable strong pull-down uses it."""
    node = dict(r.points)
    out = []
    for d in r.devices:
        if d.iol is None:
            continue
        if d.offset:
            out.append(Sink(d.designator, node[d.designator], d.vol_v, 1.0, d.iol.value))
            continue
        amps = d.iol.value
        if mode.key == "fast_plus" and d.fmplus_a:
            amps = d.fmplus_a
        out.append(Sink(d.designator, node[d.designator], 0.0, d.vol_v / amps, amps))
    if not out:                       # only connectors: whatever is plugged in drives it
        vol, amps = spec_sink(r.vdd)
        out.append(Sink("off-board device", r.points[0][1], 0.0, vol / amps, amps))
    return out


# --- limits and margins ---------------------------------------------------------------

def _judge(value: float, limit: float, lower_is_better: bool = True) -> tuple[str, float]:
    m = (limit - value) / limit if lower_is_better else (value - limit) / limit
    return (FAIL if m < -1e-9 else WARN if m < THIN_MARGIN else PASS), m


def _solve_k(ok: Callable[[float], bool], up: bool) -> float:
    """The largest (*up*) or smallest factor on the pull-ups that is still
    *ok*, between 1/10000 and 10000 times."""
    lo, hi = math.log(1e-4), math.log(1e4)
    if up and ok(math.exp(hi)):
        return math.exp(hi)
    if not up and ok(math.exp(lo)):
        return math.exp(lo)
    for _ in range(34):
        mid = 0.5 * (lo + hi)
        if ok(math.exp(mid)) == up:
            lo = mid
        else:
            hi = mid
    return math.exp(lo if up else hi)


def _e24_between(lo: float, hi: float) -> list[float]:
    if not 0 < lo <= hi:
        return []
    out = []
    for dec in range(math.floor(math.log10(lo)), math.floor(math.log10(hi)) + 1):
        out += [round(v * 10.0 ** dec, 6) for v in E24 if lo <= v * 10.0 ** dec <= hi]
    return out


def suggest(r_min: float, r_max: float, now: float | None) -> tuple[str, float | None]:
    """``(action, value)``: keep the pull-up when it is in the range, else the
    E24 value nearest to it that leaves 10 % to both ends (or, when none does,
    that is in the range)."""
    if r_max < r_min:
        return "none", None
    if now is not None and r_min <= now <= r_max:
        return "keep", None
    pick = _e24_between(r_min * 1.1, r_max * 0.9) or _e24_between(r_min, r_max)
    if not pick:
        return "change", math.sqrt(r_min * r_max)
    if now is None:
        lm = 0.5 * math.log(r_min * r_max)
        near = [abs(math.log(v) - lm) for v in pick]
        return "change", pick[near.index(min(near))]
    return "change", pick[-1] if now > r_max else pick[0]


def pullup_range(r: LineResult, mode: Mode, vdd: float) -> PullUpRange:
    sinks = sinks_of(r, mode)
    base = r.line

    def rises(k: float) -> bool:
        ln = base.scaled(k)
        return edge(ln, sinks, r.points, vdd, True).seconds <= mode.tr_max

    def holds_high(k: float) -> bool:
        return levels(base.scaled(k), (), r.points).high_v >= 0.9 * vdd

    def sinks_ok(k: float) -> bool:
        lv = levels(base.scaled(k), sinks, r.points)
        return lv.sink_a <= lv.sink_limit_a and lv.low_v <= 0.2 * vdd + 1e-12
    k_rise, k_high = _solve_k(rises, True), _solve_k(holds_high, True)
    k_min = _solve_k(sinks_ok, False)
    r0 = base.r_total
    r_max, r_min = r0 * min(k_rise, k_high), r0 * k_min
    action, value = suggest(r_min, r_max, r.r_ohm)
    return PullUpRange(r_min, r_max, r.r_ohm, action, value,
                       "rise time" if k_rise <= k_high else "leakage")


def _one_value(ranges: dict[str, PullUpRange]) -> dict[str, PullUpRange]:
    """The same suggested pull-up for both lines, where one value fits both."""
    lo = max(p.r_min for p in ranges.values())
    hi = min(p.r_max for p in ranges.values())
    out = dict(ranges)
    for k, p in ranges.items():
        if p.action == "change" and hi >= lo:
            out[k] = replace(p, suggested=suggest(lo, hi, None if p.now is None else
                                                  p.now if not lo <= p.now <= hi else None)[1])
    return out


def check_mode(lines: dict[str, LineResult], mode: Mode, vdd: float,
               faults: Sequence[str] = ()) -> ModeResult:
    checks: list[Check] = []
    rise: dict[str, Edge] = {}
    fall: dict[str, Edge] = {}
    ranges = _one_value({k: pullup_range(r, mode, vdd) for k, r in lines.items()})
    judged = not any(r.no_pullup for r in lines.values())
    if judged:
        for k, r in lines.items():
            up = k.upper()
            sinks = sinks_of(r, mode)
            offsets = frozenset(d.designator for d in r.devices if d.offset)
            lv = levels(r.line, sinks, r.points, offsets)
            rise[k] = edge(r.line, sinks, r.points, vdd, True)
            fall[k] = edge(r.line, sinks, r.points, vdd, False)
            for name, e, lim in (("Rise time", rise[k], mode.tr_max),
                                 ("Fall time", fall[k], mode.tf_max)):
                st, m = _judge(e.seconds, lim)
                checks.append(Check(name, up, e.seconds, lim, "s", st, m,
                                    f"{e.driver} driving, at {e.at}" if e.driver else ""))
            st, m = _judge(r.cb_f, mode.cb_max)
            checks.append(Check("Bus capacitance", up, r.cb_f, mode.cb_max, "F", st, m))
            st, m = _judge(lv.sink_a, lv.sink_limit_a)
            checks.append(Check("Sink current", up, lv.sink_a, lv.sink_limit_a, "A", st, m,
                                lv.sink_driver))
            vol_max = 0.4 if vdd > 2.0 else 0.2 * vdd
            st, m = _judge(lv.low_v, vol_max)
            if lv.offset and st == FAIL:
                st = WARN
            checks.append(Check("LOW level", up, lv.low_v, vol_max, "V", st, m,
                                f"{lv.low_driver}: this buffer's fixed level, by design"
                                if lv.offset else lv.low_driver))
            st, m = _judge(0.3 * vdd - lv.low_v, 0.1 * vdd, False)
            checks.append(Check("LOW noise margin", up, 0.3 * vdd - lv.low_v, 0.1 * vdd, "V",
                                st, m))
            st, m = _judge(lv.high_v - 0.7 * vdd, 0.2 * vdd, False)
            checks.append(Check("HIGH noise margin", up, lv.high_v - 0.7 * vdd, 0.2 * vdd, "V",
                                st, m, "all leakage at its largest"))
    f_period = None
    if judged:
        tr, tf = (max(e.seconds for e in d.values()) for d in (rise, fall))
        t = mode.t_low + mode.t_high + tr + tf
        f_period = 1.0 / t if math.isfinite(t) else 0.0
        slack = 1.0 / mode.f_hz - t
        # The limits add up to the period exactly, so no slack is still a pass.
        checks.append(Check("Clock period", "", t, 1.0 / mode.f_hz, "s",
                            PASS if slack >= -1e-12 else FAIL, slack * mode.f_hz,
                            "shortest LOW and HIGH plus both edges"))
        room = mode.t_low - tr - mode.t_su_dat
        checks.append(Check("Time for data output", "SDA", room, None, "s", INFO, None,
                            "from SCL falling to a device starting its data bit"))
    bus_ok = judged and all(c.status in (PASS, WARN, INFO) for c in checks)
    known: dict[str, float] = {}
    for r in lines.values():
        for d in r.devices:
            if d.fmax_hz:
                known[f"{d.designator} {d.value_text}".strip()] = d.fmax_hz
    slow = {n: f for n, f in known.items() if f < mode.f_hz}
    if known:
        worst = min(known, key=lambda n: known[n])
        checks.append(Check("Device rating", "", known[worst], mode.f_hz, "Hz",
                            FAIL if slow else PASS, known[worst] / mode.f_hz - 1.0,
                            ", ".join(slow) if slow else worst))
    verdict = UNCHECKED
    if judged:
        verdict = (FAIL if faults or any(c.status == FAIL for c in checks) else
                   WARN if any(c.status == WARN for c in checks) else PASS)
    return ModeResult(mode, verdict, checks, rise, fall, ranges, f_period, bus_ok)


def analyse_bus(board, bus: I2cBus, setup: I2cSetup, models: ModelSet, s: SimSettings,
                copper: Copper, rejected: Sequence = ()) -> BusResult:
    vdd, source, notes = _supply((bus.scl, bus.sda), setup.buses.get(bus.name, {}), s)
    lines = {k: build_line(board, bus, k, vdd, setup, models, copper, rejected) for k in LINES}
    modes = [check_mode(lines, m, vdd, bus.faults) for m in MODES]
    out = BusResult(bus, vdd, source, lines, modes)
    for m in modes:
        if m.bus_ok and m.f_period_hz:
            out.fmax_bus_hz = max(out.fmax_bus_hz or 0.0, min(m.mode.f_hz, m.f_period_hz))
        cb_ok = all(r.cb_f <= m.mode.cb_max for r in lines.values())
        if cb_ok and all(p.possible for p in m.pullup.values()):
            out.fmax_changed_hz = m.mode.f_hz
    every = {(d.designator, d.value_text): d for r in lines.values() for d in r.devices
             if d.role not in ("connector", "clamp")}
    rated = {k: d.fmax_hz for k, d in every.items() if d.fmax_hz}
    if rated:
        k = min(rated, key=lambda q: rated[q])
        out.fmax_devices_hz, out.fmax_device = rated[k], f"{k[0]} {k[1]}".strip()
    out.unrated = [f"{k[0]} {k[1]}".strip() for k, d in every.items() if not d.fmax_hz]
    rating = min(out.fmax_devices_hz or math.inf, 400e3 if out.unrated else math.inf)
    out.fmax_period_hz = max((min(m.mode.f_hz, m.f_period_hz) for m in modes
                              if m.f_period_hz and m.mode.f_hz <= rating), default=None)
    out.notes = [*bus.faults, *notes]
    if any(r.no_pullup for r in lines.values()):
        bare = " and ".join(k.upper() for k, r in lines.items() if r.no_pullup)
        out.notes.append(f"No pull-up with a known value on {bare}: it may be on another board or "
                         "inside a part. The range each speed needs is given; type the pull-up in "
                         "to judge the bus.")
    if any(d.role == "connector" for r in lines.values() for d in r.devices) \
            and not any(r.c_extra_f for r in lines.values()):
        names = sorted({d.designator for r in lines.values() for d in r.devices
                        if d.role == "connector"})
        out.notes.append(f"The bus leaves the board at {', '.join(names)}: cable and off-board "
                         "devices are not counted. Type their capacitance in.")
    guessed = sorted({f"{d.designator} {d.value_text}".strip() for r in lines.values()
                      for d in r.devices if d.assumed})
    if guessed:
        out.notes.append("Leakage or capacitance not known, so the I2C limit is used: "
                         + ", ".join(guessed) + ".")
    for r in lines.values():
        out.notes += [n for n in r.notes if n not in out.notes]
    for d in every.values():
        if d.note:
            out.notes.append(f"{d.designator}: {d.note}")
    return out


def _switch_notes(results: list[BusResult]) -> None:
    """Say what a channel of a bus switch adds to the buses it joins."""
    on: dict[str, list[BusResult]] = {}
    for b in results:
        for d in b.lines[SCL].devices:
            if d.role == "switch":
                on.setdefault(d.designator, []).append(b)
    for part, buses in on.items():
        if len(buses) < 2:
            continue
        for b in buses:
            others = [o for o in buses if o is not b]
            top = max(others, key=lambda o: o.lines[SCL].cb_f)
            pf = max(r.cb_f for r in top.lines.values()) * 1e12
            r = top.lines[SCL].r_ohm
            b.notes.append(f"{part} can join this bus to {', '.join(o.name for o in others)}: "
                           f"{top.name} would add up to {pf:.0f} pF"
                           + (f" and a {r / 1e3:.3g} kΩ pull-up" if r else "")
                           + ". This is not in the figures.")


def run_i2c(board, project, xnets, *, settings: SimSettings | None = None,
            models: ModelSet | None = None, only: str | None = None,
            copper: Copper | None = None,
            progress: Callable[[str], None] | None = None) -> I2cResult:
    """Every I2C bus of the board (or the one named *only*). *copper*: from an
    earlier run of the same board, to solve only the circuits again."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    m = models or ModelSet.from_dict(project.models if project else None)
    setup = I2cSetup.of(project)
    buses = [b for b in recognise(board, setup, xnets) if only is None or b.name == only]
    if progress and buses:
        progress(f"I2C: routing of {len(buses)} bus{'es' if len(buses) > 1 else ''}…")
    nets = list(dict.fromkeys(n for b in buses for k in LINES for n in b.line(k).nets))
    if copper is None or not set(nets) <= set(copper.c_f):
        copper = copper_capacitance(board, nets, s, progress) if nets else Copper({}, {})
    out = [analyse_bus(board, b, setup, m, s, copper, xnets.rejected) for b in buses]
    _switch_notes(out)
    rank = {FAIL: 0, WARN: 1, UNCHECKED: 2, PASS: 3}
    out.sort(key=lambda r: (rank[r.verdict], r.name))
    return I2cResult(out, [] if out else [
        "No I2C bus found: no two nets are named as an SCL and SDA (or SMBus, PMBus) pair."], copper)


# --- in words ---------------------------------------------------------------------------

def ohm_text(v: float | None) -> str:
    if v is None:
        return "none"
    return f"{v:.0f} Ω" if v < 1000 else f"{v / 1000:.3g} kΩ"


def hz_text(v: float | None) -> str:
    if v is None:
        return "none"
    return f"{v / 1e6:.3g} MHz" if v >= 999.5e3 else f"{v / 1e3:.3g} kHz"


def value_text(v: float | None, unit: str) -> str:
    if v is None:
        return "-"
    if not math.isfinite(v):
        return "never"
    scale, name = {"s": (1e9, "ns"), "F": (1e12, "pF"), "A": (1e3, "mA"), "V": (1.0, "V"),
                   "Hz": (1e-3, "kHz")}[unit]
    return f"{v * scale:.3g} {name}" if abs(v * scale) < 1000 else f"{v * scale:,.0f} {name}"


def range_text(p: PullUpRange) -> str:
    if not p.possible:
        return f"none (needs over {ohm_text(p.r_min)} and under {ohm_text(p.r_max)})"
    return f"{ohm_text(p.r_min)} to {ohm_text(p.r_max)}"


def change_text(p: PullUpRange) -> str:
    """What to do with one line's pull-up for this speed."""
    if p.action == "none":
        return "No pull-up works: less capacitance is needed"
    if p.action == "keep":
        return "Keep"
    if p.now is None:
        return f"Fit {ohm_text(p.suggested)}"
    return f"{ohm_text(p.now)} to {ohm_text(p.suggested)}"


def fmax_text(b: BusResult) -> str:
    """The highest clock to expect, and what sets it."""
    top, dev, edges = b.fmax_hz, b.fmax_devices_hz, b.fmax_period_hz
    if top is None:
        if not edges:
            return "not judged"
        return f"no speed meets every limit; the edges alone allow about {hz_text(edges)}"
    bus = b.fmax_bus_hz or 0.0
    if dev is not None and dev <= bus:
        also = "the bus and " if dev == bus and bus < MODES[-1].f_hz else ""
        return f"{hz_text(top)}, set by {also}the rating of {b.fmax_device}"
    more = (f"; the edges alone allow about {hz_text(edges)}, outside the standard"
            if edges and edges > 1.05 * top else "")
    return f"{hz_text(top)}, set by the bus{more}"


def result_doc(res: I2cResult) -> dict:
    """The result for JSON, in SI units."""
    def line(r: LineResult) -> dict:
        return {
            "nets": list(r.nets), "length_mm": r.length_mm, "cb_f": r.cb_f,
            "c_copper_f": r.c_copper_f, "c_devices_f": r.c_devices_f, "c_parts_f": r.c_parts_f,
            "c_extra_f": r.c_extra_f, "leak_a": r.leak_a, "pullup_ohm": r.r_ohm,
            "pullups": [{"part": p.designator, "ohm": p.ohm, "volts": p.volts}
                        for p in r.pullups],
            "devices": [{
                "part": d.designator, "value": d.value_text, "role": d.role, "net": d.net,
                "pins": list(d.pins), "leak_a": d.leak.value, "leak_basis": d.leak.text,
                "c_f": d.c.value, "c_basis": d.c.text,
                "sink_a": d.iol.value if d.iol else None, "fmax_hz": d.fmax_hz,
                "source": d.source} for d in r.devices]}

    def finite(v: float | None) -> float | None:
        return v if v is not None and math.isfinite(v) else None

    def mode(m: ModeResult) -> dict:
        return {
            "mode": m.mode.name, "f_hz": m.mode.f_hz, "verdict": m.verdict,
            "checks": [{"name": c.name, "line": c.line, "value": finite(c.value),
                        "limit": c.limit, "unit": c.unit, "margin": finite(c.margin),
                        "status": c.status, "detail": c.detail} for c in m.checks],
            "pullup": {k: {"min_ohm": p.r_min, "max_ohm": p.r_max, "now_ohm": p.now,
                           "action": p.action, "suggested_ohm": p.suggested,
                           "max_set_by": p.limited_by} for k, p in m.pullup.items()}}
    return {"about": ABOUT, "notes": res.notes, "buses": [{
        "name": b.name, "verdict": b.verdict, "vdd_v": b.vdd, "vdd_from": b.vdd_source,
        "lines": {k: line(r) for k, r in b.lines.items()}, "modes": [mode(m) for m in b.modes],
        "fmax_hz": b.fmax_hz, "fmax_bus_hz": b.fmax_bus_hz,
        "fmax_devices_hz": b.fmax_devices_hz, "fmax_changed_hz": b.fmax_changed_hz,
        "fmax_edges_hz": b.fmax_period_hz, "unrated": b.unrated,
        "faults": list(b.bus.faults), "notes": b.notes} for b in res.buses]}


# --- waveforms --------------------------------------------------------------------------

@dataclass
class Waves:
    """SCL and SDA over a few clock cycles, each at its slowest device."""
    t: np.ndarray
    scl: np.ndarray
    sda: np.ndarray
    #: Measured on SCL once it repeats: below 0.3 VDD and above 0.7 VDD.
    t_low: float
    t_high: float


def _run(line: RcLine, sink: Sink, node: int, switches: Sequence[tuple[float, bool]],
         t: np.ndarray) -> np.ndarray:
    """The voltage at *node*: from HIGH at rest, *sink* on or off from each
    time in *switches*."""
    out = np.empty_like(t)
    v0 = line.settled()
    seq = [(-1.0, False), *switches, (math.inf, False)]
    for (a, on), (b, _) in zip(seq, seq[1:], strict=False):
        v, _tau = line.response(v0, sink if on else None)
        here = (t >= a) & (t < b)
        if here.any():
            out[here] = v(t[here] - a)[:, node]
        if math.isfinite(b):
            v0 = v(np.array([b - a]))[0]
    return out


def waveforms(b: BusResult, m: ModeResult, cycles: int = 4, points: int = 6000) -> Waves:
    """The bus clocked at the mode's frequency: the slack in the period is
    shared between LOW and HIGH, and SDA sends 0, 1, 0, 1, each bit starting a
    third of the way into SCL's LOW."""
    mode, vdd = m.mode, b.vdd
    period = 1.0 / mode.f_hz
    node: dict[str, int] = {}
    sink: dict[str, Sink] = {}
    for k, r in b.lines.items():
        sinks = sinks_of(r, mode)
        e = edge(r.line, sinks, r.points, vdd, True)
        sink[k] = next((s for s in sinks if s.name == e.driver),
                       Sink("ideal", r.points[0][1], 0.0, 0.4 / 3e-3, 3e-3))
        node[k] = dict(r.points).get(e.at, r.points[0][1])
    ln, sk = b.lines[SCL].line, sink[SCL]
    fall, tau_f = ln.response(ln.settled(), sk)
    rise, tau_r = ln.response(ln.settled(sk))
    f_high, t_fall = _crossings(fall, node[SCL], (0.7 * vdd, 0.3 * vdd), False, tau_f)
    t_rise, r_high = _crossings(rise, node[SCL], (0.3 * vdd, 0.7 * vdd), True, tau_r)
    tr, tf = r_high - t_rise, t_fall - f_high
    slack = period - mode.t_low - mode.t_high - tr - tf
    if math.isfinite(slack):
        on = mode.t_low + 0.5 * slack + t_fall - t_rise
    else:
        on = 0.5 * period
    on = min(max(on, 0.05 * period), 0.95 * period)
    start = 0.25 * period
    clock = [e for i in range(cycles) for e in ((start + i * period, True),
                                                (start + i * period + on, False))]
    data = [(start + i * period + on / 3, i % 2 == 0) for i in range(cycles)]
    t = np.linspace(0.0, start + cycles * period, points)
    scl = _run(ln, sk, node[SCL], clock, t)
    sda = _run(b.lines[SDA].line, sink[SDA], node[SDA], data, t)
    # The third cycle, by when the line repeats itself.
    k = min(2, cycles - 1)
    w = (t >= start + k * period) & (t < start + (k + 1) * period)
    dt = t[1] - t[0]
    return Waves(t, scl, sda, float((scl[w] < 0.3 * vdd).sum() * dt),
                 float((scl[w] > 0.7 * vdd).sum() * dt))
