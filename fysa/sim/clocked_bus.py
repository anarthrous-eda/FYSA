"""Timing and signal quality of SPI and SD/eMMC buses
(:mod:`fysa.clocked_bus` finds them).

Each line is run on the board's copper as its host and each of its devices
drive it (:func:`fysa.sim.si.simulate_net`), which gives the time an edge takes
to each part and the ringing there. The time is to half the swing, so it holds
the loading as well as the length. Then, at each clock or speed mode:

* **writing**: the host changes the data half a clock before the edge the device
  reads it on (a quarter with data on both edges). The device's setup and hold
  time have to fit round that edge, less the host's own delay and the difference
  between the data's flight and the clock's;
* **reading**: the clock has to reach the device, the device has to answer (its
  clock to output time) and the data has to come back and meet the host's setup
  time, all before the host reads it. This is what limits most buses;
* the modes whose host **tunes** its read point (SDR104, HS200) only need the
  data lines to arrive close together.

SPI has no standard timing: each part's figures are typed in from its datasheet.
SD and eMMC devices have the published figures of each mode, and only the host's
are typed in. A figure that is not known counts as zero: a check that fails like
that fails with any part, and one that passes is UNCHECKED.

It is guidance, not compliance. ``docs/validation.md`` lists the source of each
limit.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from fysa.clocked_bus import (
    CLOCK,
    CMD,
    DAT,
    EMMC,
    PAGES,
    SPI,
    STROBE,
    BusesSetup,
    Line,
    Page,
    recognise,
)
from fysa.clocked_bus import Bus as BoardBus
from fysa.profiles import FAIL, INFO, PASS, WARN
from fysa.sim.pcie import UNCHECKED, LinkCheck
from fysa.sim.settings import SimSettings

log = logging.getLogger(__name__)

ABOUT = "Guidance, not compliance: board flight times with the parts' figures, no crosstalk."
#: The clocks an SPI bus is tried at, Hz.
SPI_CLOCKS = (10e6, 20e6, 33e6, 50e6, 80e6, 104e6, 133e6)
#: Pull-ups on CMD and the data lines: the widest of the SD and eMMC ranges.
PULLUP_OHM = (4.7e3, 100e3)
#: A line that settles below this part of the swing is held down by something.
LEAST_LEVEL = 0.5
#: How far apart the data lines of a tuned mode may arrive, unit intervals: what
#: eMMC 5.1 lets the valid window lose between the device (0.575) and the host
#: (0.475) in HS200. For SDR104 it is FYSA's guide.
TUNED_SKEW_UI = 0.1


@dataclass(frozen=True)
class Figures:
    """One part's timing, s. ``None`` is not known."""
    su_s: float | None = None
    h_s: float | None = None
    tv_s: float | None = None
    fmax_hz: float | None = None


@dataclass(frozen=True)
class Mode:
    """One clock or speed mode a bus is tried at."""
    number: int
    label: str
    clock_hz: float
    #: The device's figures on the data lines, and on CMD where they differ. SPI
    #: devices have their own instead.
    device: Figures = Figures()
    cmd: Figures | None = None
    #: Data on both edges.
    ddr: bool = False
    #: The host reads this part of a clock after the edge the device answers.
    read: float = 0.5
    #: The host moves its read point to suit the data.
    tuned: bool = False
    #: Read data comes with its own strobe.
    strobe: bool = False

    @property
    def full(self) -> str:
        text = f"{self.clock_hz / 1e6:g} MHz"
        return text if self.label == text else f"{self.label} ({text}" + \
            (", both edges)" if self.ddr else ")")


def _ns(su: float, h: float, tv: float | None) -> Figures:
    return Figures(su * 1e-9, h * 1e-9, None if tv is None else tv * 1e-9)


_HS200 = _ns(1.4, 0.8, None)
MODES: dict[str, tuple[Mode, ...]] = {
    "sd": (
        Mode(1, "Default speed", 25e6, _ns(5, 5, 14)),
        Mode(2, "High speed", 50e6, _ns(6, 2, 14), read=1.0),
        Mode(3, "DDR50", 50e6, _ns(3, 0.8, 7.0), _ns(3, 0.8, 13.7), ddr=True),
        Mode(4, "SDR50", 100e6, _ns(3, 0.8, 7.5), read=1.0),
        Mode(5, "SDR104", 208e6, _ns(1.4, 0.8, None), tuned=True)),
    "emmc": (
        Mode(1, "High speed SDR", 52e6, _ns(3, 3, 13.7), read=1.0),
        Mode(2, "High speed DDR", 52e6, _ns(2.5, 2.5, 7.0), _ns(3, 3, 13.7), ddr=True),
        Mode(3, "HS200", 200e6, _HS200, tuned=True),
        Mode(4, "HS400", 200e6, _ns(0.4, 0.4, None), _HS200, ddr=True, tuned=True, strobe=True))}


def modes_of(bus: BoardBus) -> tuple[Mode, ...]:
    if bus.kind != SPI:
        return MODES[bus.kind]
    clocks = sorted({*SPI_CLOCKS, *([bus.setup.clock_hz] if bus.setup.clock_hz else [])})
    return tuple(Mode(k, f"{hz / 1e6:g} MHz", hz, read=1.0 if bus.setup.late else 0.5)
                 for k, hz in enumerate(clocks, 1))


@dataclass
class Flight:
    """One line, driven from one part."""
    line: Line
    driver: str
    #: Receiving part -> time to half its swing there, s.
    to: dict[str, float]
    overshoot: float
    #: Receiving parts where the edge turns back in the threshold region.
    turns_back: list[str]
    #: Receiving parts that nothing arrives at.
    lost: list[str]
    #: What the line settles to, as a part of the driver's swing.
    level: float
    suggested_r: float | None
    overshoot_r: float | None
    t: np.ndarray = field(repr=False)
    waves: dict[str, np.ndarray] = field(repr=False)


@dataclass
class ModeResult:
    mode: Mode
    verdict: str
    checks: list[LinkCheck]

    @property
    def limited_by(self) -> str:
        for status in (FAIL, WARN):
            bad = [c for c in self.checks if c.status == status]
            if bad:
                c = min(bad, key=lambda c: math.inf if c.margin is None else c.margin)
                return f"{c.name}{f' of {c.where}' if c.where else ''}: {c.value} ({c.limit})"
        return ""


@dataclass
class BusResult:
    bus: BoardBus
    parts: dict[str, Figures]
    flights: list[Flight]
    modes: list[ModeResult]
    #: The highest clock the timing leaves room for (SPI), Hz.
    fmax_hz: float | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def highest(self) -> ModeResult | None:
        """The fastest that does not fail. A slower one still can: a host that
        tunes its read point makes up for a round trip that others can't."""
        return next((m for m in reversed(self.modes) if m.verdict != FAIL), None)

    @property
    def next_limit(self) -> str:
        """The first mode that fails, the ones above the highest first, and why."""
        h = self.highest
        failed = [m for m in self.modes if m.verdict == FAIL]
        above = [m for m in failed if h is None or m.mode.number > h.mode.number]
        m = next(iter(above or failed), None)
        return f"{m.mode.label}: {m.limited_by}" if m is not None else ""

    @property
    def shown(self) -> ModeResult:
        """What the verdict is at: the mode wanted, else the highest, else the
        first."""
        s = self.bus.setup
        want = next((m for m in self.modes if m.mode.clock_hz == s.clock_hz
                     or (s.want and m.mode.number == s.want)), None)
        return want or self.highest or self.modes[0]

    @property
    def verdict(self) -> str:
        return self.shown.verdict

    def line_verdict(self, line: Line) -> str:
        got = [c.status for c in self.shown.checks
               if c.where.split(" at ")[0] == line.signal.name]
        return next((s for s in (FAIL, WARN, UNCHECKED) if s in got), PASS)


@dataclass
class BusesResult:
    page: Page
    links: list[BusResult]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return any(r.verdict != PASS for r in self.links)

    def net_verdicts(self) -> dict[str, str]:
        """Net -> its line's verdict; a line that was not judged is left out."""
        return {n: v for r in self.links for k in r.bus.lines
                if (v := r.line_verdict(k)) != UNCHECKED for n in k.xnet.nets}


def highest_text(r: BusResult) -> str:
    h = r.highest
    if h is None:
        return f"none: {r.modes[0].mode.label} fails"
    tail = ", if the parts allow it" if any(c.status == UNCHECKED for c in h.checks) else ""
    return h.mode.label + tail + (", with warnings" if h.verdict == WARN else "")


# --- running the lines -----------------------------------------------------------------

def _pin_of(board, part: str, xnet) -> tuple[str, str] | None:
    return next(((part, p.designator) for c in board.components if c.designator == part
                 for p in c.pins if p.net in xnet.nets), None)


def _crossing(t: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    """``(settled level, how far before the first sample over half of it the
    wave crosses half)``: :func:`fysa.sim.si.step_metrics` gives that sample."""
    n = len(t) // 2 + 1
    settled = float(np.median(v[int(n * 0.85):n]))
    k = int(np.argmax(v[:n] * np.sign(settled) >= abs(settled) / 2))
    if k == 0 or v[k] == v[k - 1]:
        return settled, 0.0
    part = float((v[k] - settled / 2) / (v[k] - v[k - 1]))
    return settled, min(max(part, 0.0), 1.0) * float(t[k] - t[k - 1])


def _unread(line: Line) -> set[str]:
    """Pull-ups and pull-downs whose value could not be read: they are left out,
    rather than taken as a short."""
    return {q.designator.partition(":")[0] for q in line.xnet.shunts
            if q.kind == "R" and q.value is None}


def fly(board, project, xnets, line: Line, driver: str, models, s: SimSettings) -> Flight | None:
    from fysa.sim.si import simulate_net
    pin = _pin_of(board, driver, line.xnet)
    if pin is None:
        return None
    r = simulate_net(board, project, xnets, line.xnet.name, settings=s, models=models, driver=pin,
                     with_eye=False, leave_out=_unread(line))
    if r is None or not r.receivers:
        return None
    model = models.pin_model(*pin, "driver", s)
    to: dict[str, float] = {}
    level = 1.0
    reached, lost = [], set()
    for q in r.receivers:
        part = q.pin.rsplit(".", 1)[0]
        settled, early = _crossing(r.t, r.waves[q.pin])
        part_level = abs(settled) / (model.v_swing or s.v_io)
        if part_level < 0.02:
            lost.add(part)
            continue
        reached.append(q)
        level = min(level, part_level)
        to[part] = max(to.get(part, 0.0), q.flight_s - early)
    if level < LEAST_LEVEL:
        to = {}                         # half of next to nothing is no crossing
    return Flight(line, driver, to, max((q.overshoot for q in reached), default=0.0),
                  sorted({q.pin.rsplit(".", 1)[0] for q in reached if not q.monotonic}),
                  sorted(lost), level, r.suggested_r, r.overshoot_terminated, r.t, r.waves)


# --- judging ---------------------------------------------------------------------------

def _known(*figures: float | None) -> bool:
    return all(f is not None for f in figures)


def _slack(name: str, where: str, slack: float, known: bool, used: str, period: float) -> LinkCheck:
    status = FAIL if slack < 0 else PASS if known else UNCHECKED
    return LinkCheck(name, where, f"{slack * 1e9:+.2f} ns", used, status, slack / period)


@dataclass
class _Times:
    """The flights of one bus, by line and part."""
    host: str
    out: dict[tuple[str, str], float]        # (line name, device): from the host
    back: dict[tuple[str, str], float]       # (line name, device): to the host


def _timing(bus: BoardBus, parts: dict[str, Figures], times: _Times, mode: Mode
            ) -> list[LinkCheck]:
    period = 1 / mode.clock_hz
    host = parts[bus.host]
    out = []
    shift = period / (4 if mode.ddr else 2)
    for dev in bus.devices:
        clk = times.out.get((bus.clock.signal.name, dev))
        if clk is None:
            continue
        for line in bus.data:
            sig = line.signal
            where = sig.name + (f" at {dev}" if len(bus.devices) > 1 else "")
            cmd = sig.kind == CMD and mode.cmd is not None
            f = parts[dev] if bus.kind == SPI else mode.cmd if cmd else mode.device
            assert f is not None
            # CMD has data on one edge in every mode.
            half = period / 2 if cmd else shift
            fly_out = times.out.get((sig.name, dev))
            if sig.to_device and fly_out is not None:
                lag = (host.tv_s or 0.0) + fly_out - clk
                out.append(_slack(
                    "Write setup", where, half - lag - (f.su_s or 0.0),
                    _known(host.tv_s, f.su_s), _less(
                        half, _offset(fly_out - clk),
                        (host.tv_s, f"delay of {bus.host}"), (f.su_s, "setup")), period))
                # The host's shortest delay is not in datasheets: none is assumed.
                early = fly_out - clk
                out.append(_slack(
                    "Write hold", where, half + early - (f.h_s or 0.0), _known(f.h_s),
                    _less(half, _offset(-early, late=False), (f.h_s, "hold")), period))
            fly_back = times.back.get((sig.name, dev))
            if not sig.to_host or fly_back is None or (mode.tuned and not
                                                       (cmd and f.tv_s is not None)):
                continue
            room = period * (1.0 if cmd else mode.read)
            trip = clk + fly_back
            out.append(_slack(
                "Read setup", where, room - trip - (f.tv_s or 0.0) - (host.su_s or 0.0),
                _known(f.tv_s, host.su_s), _less(
                    room, (trip, "there and back"), (f.tv_s, "device delay"),
                    (host.su_s, f"setup of {bus.host}")), period))
        fmax = parts[dev].fmax_hz
        if fmax is not None:
            out.append(LinkCheck("Clock of the part", dev, mode.full, f"at most {fmax / 1e6:g} MHz",
                                 PASS if mode.clock_hz <= fmax * (1 + 1e-9) else FAIL,
                                 1 - mode.clock_hz / fmax))
    if host.fmax_hz is not None:
        out.append(LinkCheck("Clock of the part", bus.host, mode.full,
                             f"at most {host.fmax_hz / 1e6:g} MHz",
                             PASS if mode.clock_hz <= host.fmax_hz * (1 + 1e-9) else FAIL,
                             1 - mode.clock_hz / host.fmax_hz))
    if mode.tuned:
        out += _tuned(bus, times, mode, period)
    return out


def _offset(by: float, late: bool = True) -> tuple[float, str]:
    """How far data is behind the clock (*late*) or ahead of it, for
    :func:`_less`; the words follow the sign."""
    words = ("behind", "ahead of") if late else ("ahead of", "behind")
    return by, f"{words[by < 0]} the clock"


def _less(room: float, *used: tuple[float | None, str]) -> str:
    """What there is, and what is taken from it or added to it, in words."""
    return ", ".join([f"{room * 1e9:.2f} ns", *(
        f"less {what} (not known)" if v is None else
        f"{'plus' if v < 0 else 'less'} {abs(v) * 1e9:.2f} ns {what}" for v, what in used)])


def _tuned(bus: BoardBus, times: _Times, mode: Mode, period: float) -> list[LinkCheck]:
    out = []
    ui = period / (2 if mode.ddr else 1)
    for dev in bus.devices:
        back = {k.signal.name: v for k in bus.data if k.signal.kind == DAT
                and (v := times.back.get((k.signal.name, dev))) is not None}
        if len(back) < 2:
            continue
        if mode.strobe:
            ds = times.back.get(("Data strobe", dev))
            if ds is None:
                out.append(LinkCheck("Data strobe", "", "not found by name", "needed for HS400",
                                     FAIL))
            else:
                far = max(back, key=lambda k: abs(back[k] - ds))
                out.append(LinkCheck("Read data to its strobe", far,
                                     f"{(back[far] - ds) * 1e12:+.0f} ps", "not judged: keep the "
                                     "lines matched", INFO))
            continue
        skew, limit = max(back.values()) - min(back.values()), TUNED_SKEW_UI * ui
        out.append(LinkCheck(
            "Read data lines apart", max(back, key=lambda k: back[k]), f"{skew * 1e12:.0f} ps",
            f"at most {limit * 1e12:.0f} ps, {TUNED_SKEW_UI:g} UI",
            PASS if skew <= limit else WARN, 1 - skew / limit))
    return out


def _quality(bus: BoardBus, flights: list[Flight], s: SimSettings) -> list[LinkCheck]:
    """Ringing on each line, the worst of the parts that drive it."""
    out = []
    for line in bus.lines:
        runs = [f for f in flights if f.line is line]
        lost = [f"{d} from {f.driver}" for f in runs for d in f.lost
                if d in (bus.host, *bus.devices)]
        if lost or not runs:
            out.append(LinkCheck(
                "Route", line.signal.name, f"nothing arrives at {', '.join(lost)}" if lost
                else "could not be run", "joined from end to end, and not shorted", FAIL))
        if not any(f.to or f.level < LEAST_LEVEL for f in runs):
            continue
        held = [f for f in runs if f.level < LEAST_LEVEL]
        if held:
            out.append(LinkCheck("Level", line.signal.name, f"settles at {held[0].level:.0%} of "
                                 f"the swing from {held[0].driver}", "a resistor to a supply holds "
                                 "it: check the value FYSA read", WARN))
            continue
        f = max(runs, key=lambda f: f.overshoot)
        fix = ""
        if f.suggested_r is not None and f.overshoot_r is not None:
            fix = f"; {f.suggested_r:g} Ω at {f.driver} gives {f.overshoot_r:.0%}"
        out.append(LinkCheck(
            "Overshoot", line.signal.name, f"{f.overshoot:.0%} from {f.driver}{fix}",
            f"at most {s.overshoot_limit:.0%}", WARN if f.overshoot > s.overshoot_limit else PASS,
            1 - f.overshoot / s.overshoot_limit))
        turned = sorted({p for q in runs for p in q.turns_back})
        if turned and line.signal.kind in (CLOCK, STROBE):
            out.append(LinkCheck("Clean edge", line.signal.name, f"turns back at {', '.join(turned)}",
                                 "one crossing: a second one is an extra clock", WARN))
    return out


def _pullups(board, bus: BoardBus) -> list[LinkCheck]:
    """SD and eMMC: a resistor to a supply on CMD and each data line."""
    if bus.kind == SPI:
        return []
    out, none = [], []
    lo, hi = PULLUP_OHM
    limit = f"{lo / 1e3:g} to {hi / 1e3:g} kΩ to the supply"
    for line in bus.data:
        ups = [q for q in line.xnet.shunts if q.kind == "R" and q.to_role == "power"]
        if not ups:
            none.append(line.signal.name)
        for q in ups:
            ok = q.value is not None and lo <= q.value <= hi
            out.append(LinkCheck("Pull-up", line.signal.name, f"{q.designator}: value not read"
                                 if q.value is None else f"{q.designator} {q.value / 1e3:g} kΩ",
                                 limit, PASS if ok else WARN))
    if none:
        out.append(LinkCheck("Pull-up", "", f"none on {', '.join(none)}",
                             limit + ", here or inside the host", INFO))
    return out


def _verdict(checks: list[LinkCheck]) -> str:
    return next((s for s in (FAIL, WARN, UNCHECKED) if any(c.status == s for c in checks)), PASS)


def spi_fmax(bus: BoardBus, parts: dict[str, Figures], times: _Times) -> float | None:
    """The highest clock whose period holds every setup and hold check, with a
    figure that is not known at zero."""
    probe = Mode(0, "", 1.0, read=1.0 if bus.setup.late else 0.5)
    worst = math.inf
    for c in _timing(bus, replace_fmax(parts), times, probe):
        if c.margin is None:
            continue
        # At 1 Hz each slack is (part of a second) less a fixed time.
        whole = probe.read if c.name == "Read setup" else 0.5
        fixed = whole - c.margin
        if fixed > 0:
            worst = min(worst, whole / fixed)
    tops = [f.fmax_hz for f in parts.values() if f.fmax_hz is not None]
    best = min([worst, *tops])
    return best if math.isfinite(best) else None


def replace_fmax(parts: dict[str, Figures]) -> dict[str, Figures]:
    return {k: replace(f, fmax_hz=None) for k, f in parts.items()}


def _notes(bus: BoardBus, parts: dict[str, Figures], fmax: float | None) -> list[str]:
    out = []
    unread = sorted({d for k in bus.lines for d in _unread(k)})
    if unread:
        out.append(f"The value of {', '.join(unread)} could not be read, so it is left out.")
    if bus.kind == SPI:
        if fmax is not None and any(_known(parts[d].tv_s) for d in bus.devices):
            out.append(f"The timing leaves room for a clock of up to {fmax / 1e6:.1f} MHz.")
        need = [d for d in bus.devices if not _known(parts[d].su_s, parts[d].h_s, parts[d].tv_s)]
        if not _known(parts[bus.host].su_s, parts[bus.host].tv_s):
            need.insert(0, bus.host)
        if need:
            out.append(f"No timing figures, or not all, for {', '.join(need)}: they count as zero, "
                       "so the clock is the most the board's copper allows. Type them in on the "
                       "Parts tab.")
        out.append("The host changes data half a clock before the edge it is read on (modes 0 and "
                   "3 work like that). Chip select is not checked.")
    else:
        host = parts[bus.host]
        if not _known(host.su_s, host.tv_s):
            out.append(f"The host's own timing is not known ({bus.host}): it counts as zero, and "
                       "the margin shown is what is left for it. Type it in on the Parts tab.")
        out.append("HS200 and HS400 run at 1.8 V."
                   if bus.kind == EMMC else "DDR50, SDR50 and SDR104 run at 1.8 V.")
        out.append("The device's times are the published ones of each mode, into 40 pF or less.")
    return out


def run_buses(page_id: str, board, project, xnets=None, *, settings: SimSettings | None = None,
              only: str | None = None, progress: Callable[[str], None] | None = None
              ) -> BusesResult:
    """Every bus of *page_id* (``spi`` or ``sd``) on *board*, or the one named
    *only*."""
    from fysa.sim.models import ModelSet
    page = PAGES[page_id]
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    say = progress or (lambda _m: None)
    if xnets is None:
        from fysa.xnets import build_extended_nets
        xnets = build_extended_nets(board)
    buses, left = recognise(board, project, page, xnets)
    buses = [b for b in buses if only in (None, b.name)]
    setup = BusesSetup.of(project, page_id)
    models = ModelSet.from_dict(project.models if project else None)
    out = []
    for k, bus in enumerate(buses, 1):
        say(f"{page.title}: bus {k} of {len(buses)} ({bus.name})")
        flights, notes = [], []
        times = _Times(bus.host, {}, {})
        for line in bus.lines:
            sig = line.signal
            drivers = [bus.host] if sig.kind == CLOCK or sig.to_device else []
            if sig.to_host or sig.kind == STROBE:
                drivers += bus.devices
            for d in drivers:
                try:
                    f = fly(board, project, xnets, line, d, models, s)
                except Exception as e:  # noqa: BLE001 - one bad line must not stop the rest
                    log.exception("%s failed: %s %s", page.title, bus.name, sig.name)
                    notes.append(f"{sig.name} from {d}: {type(e).__name__}: {e}")
                    continue
                if f is None:
                    continue
                flights.append(f)
                if d == bus.host:
                    times.out.update({(sig.name, p): v for p, v in f.to.items()})
                elif bus.host in f.to:
                    times.back[sig.name, d] = f.to[bus.host]
        parts = {d: Figures(**setup.parts.get(d, {})) for d in (bus.host, *bus.devices)}
        always = [*_quality(bus, flights, s), *_pullups(board, bus)]
        modes = []
        for mode in modes_of(bus):
            if mode.strobe and bus.line(STROBE) is None:
                continue
            checks = [*_timing(bus, parts, times, mode), *always]
            modes.append(ModeResult(mode, _verdict(checks), checks))
        fmax = spi_fmax(bus, parts, times) if bus.kind == SPI else None
        out.append(BusResult(bus, parts, flights, modes, fmax,
                             [*_notes(bus, parts, fmax), *notes]))
    return BusesResult(page, out, s, left)


# --- JSON ------------------------------------------------------------------------------

def bus_doc(r: BusResult) -> dict[str, Any]:
    h = r.highest
    return {
        "name": r.bus.name, "kind": r.bus.kind, "host": r.bus.host, "devices": r.bus.devices,
        "verdict": r.verdict, "judged_at": r.shown.mode.label,
        "highest": h.mode.label if h else None, "timing_allows_hz": r.fmax_hz,
        "lines": [{"name": k.signal.name, "role": k.signal.text, "nets": list(k.xnet.nets)}
                  for k in r.bus.lines],
        "parts": {d: vars(f) for d, f in r.parts.items()},
        "flights": [{"line": f.line.signal.name, "driver": f.driver,
                     "to_ps": {d: v * 1e12 for d, v in f.to.items()}, "overshoot": f.overshoot,
                     "turns_back_at": f.turns_back, "suggested_series_ohm": f.suggested_r,
                     "overshoot_with_it": f.overshoot_r} for f in r.flights],
        "modes": [{"label": m.mode.label, "clock_hz": m.mode.clock_hz, "verdict": m.verdict,
                   "limited_by": m.limited_by, "checks": [vars(c) for c in m.checks]}
                  for m in r.modes],
        "notes": list(r.notes)}


def result_doc(res: BusesResult) -> dict[str, Any]:
    return {"about": ABOUT, "buses": [bus_doc(r) for r in res.links],
            "skipped": list(res.skipped), "settings": res.settings.to_dict()}
