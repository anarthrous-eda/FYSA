"""SPI and SD/eMMC buses on a board: which nets and parts make one.

:func:`recognise` goes by the names of the nets. The nets of one bus have the
same name but for the word that says what each carries (``FLASH_SPI_CLK`` and
``FLASH_SPI_MOSI``). Each line is a whole extended net (:mod:`fysa.xnets`), so a
series resistor does not end it. The host is the largest IC on the clock, unless
the user says otherwise.

The project's ``interfaces`` section corrects this and holds the parts' timing
figures (:class:`BusesSetup`).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fysa.pair_links import _dict, store_section
from fysa.sim.models import part_kind

CLOCK, OUT, IN, IO, CMD, DAT, STROBE, NONE = "clk", "mosi", "miso", "io", "cmd", "dat", "ds", "none"
SPI, SD, EMMC = "spi", "sd", "emmc"


@dataclass(frozen=True)
class Signal:
    kind: str
    bit: int = 0

    @property
    def text(self) -> str:
        return f"{self.kind}:{self.bit}" if self.kind in (IO, DAT) else self.kind

    @property
    def name(self) -> str:
        return {CLOCK: "Clock", OUT: "MOSI", IN: "MISO", CMD: "CMD", STROBE: "Data strobe"}.get(
            self.kind, f"{'IO' if self.kind == IO else 'DAT'}{self.bit}")

    @property
    def to_device(self) -> bool:
        return self.kind in (OUT, IO, CMD, DAT)

    @property
    def to_host(self) -> bool:
        return self.kind in (IN, IO, CMD, DAT)


def signal_from_text(text: str) -> Signal | None:
    kind, _, bit = text.strip().lower().partition(":")
    if kind in (CLOCK, OUT, IN, CMD, STROBE, NONE):
        return None if bit else Signal(kind)
    if kind not in (IO, DAT) or (bit and bit not in "01234567"):
        return None
    return Signal(kind, int(bit or 0))


#: More parts than this on a bus are not on a bus.
MOST_PARTS = 12

# --- names -----------------------------------------------------------------------------

_MARK = "\0"
_SPI = (
    (OUT, re.compile(r"(?<![A-Z])(?:MOSI|COPI)")),
    (IN, re.compile(r"(?<![A-Z])(?:MISO|CIPO)")),
    (CLOCK, re.compile(r"(?<![A-Z])(?:SCLK|SCK|CCLK|MCLK|CLK|CK)(?![A-Z])")),
    (IO, re.compile(r"(?<![A-Z])(?:IO|DQ|SIO|D)_?([0-7])(?![0-9A-Z])")))
#: What makes an IO line, or a clock with no other mark, one of an SPI bus.
_SAYS_SPI = re.compile(r"SPI|FLASH|(?<![A-Z])(?:NOR|SFLASH)(?![A-Z])")
_SD_WORD = r"(?<![A-Z])(?:SDCARD|SDMMC|SDIO|SDHC|SD|E_?MMC|MMC)\d*[_.\-]?"
_SD = (
    (CLOCK, re.compile(f"(?<={_MARK})(?:CLK|CK)(?![A-Z])")),
    (CMD, re.compile(f"(?<={_MARK})CMD(?![A-Z])")),
    (DAT, re.compile(f"(?<={_MARK})D(?:ATA?)?[_<\\[]?([0-7])(?![0-9])[>\\]]?")),
    (STROBE, re.compile(f"(?<={_MARK})(?:DS|RCLK|DQS|STROBE)(?![A-Z])")))


def _leaf(net: str) -> str:
    return net.rstrip("/").rsplit("/", 1)[-1].upper()


def parse_spi(net: str) -> tuple[str, Signal] | None:
    """``(the name with the signal's word taken out, the signal)``."""
    name = _leaf(net)
    if name.endswith(("+", "-")) or re.search(r"(?<![A-Z])[ID]2[CS]|QSFP|DDR|LVDS|^UNCONNECTED", name):
        return None
    for kind, rx in _SPI:
        found = list(rx.finditer(name))
        if not found:
            continue
        m = found[-1]
        if kind == IO and not _SAYS_SPI.search(name):
            return None
        return name[:m.start()] + _MARK + name[m.end():], Signal(kind, int(m[1]) if kind == IO
                                                                 else 0)
    return None


def parse_sd(net: str) -> tuple[str, Signal] | None:
    name = _leaf(net)
    word = None if name.startswith("UNCONNECTED") else re.search(_SD_WORD, name)
    if word is None:
        return None
    head, tail = name[:word.end()], _MARK + name[word.end():]
    for kind, rx in _SD:
        m = rx.match(tail, 1)
        if m is not None:
            return head + _MARK + tail[m.end():], Signal(kind, int(m[1]) if kind == DAT else 0)
    return None


def _label(stem: str, other: str) -> str:
    bare = re.sub(r"[^A-Z0-9.]+", "_", stem.replace(_MARK, "_")).strip("_.")
    return bare if re.search(r"[A-Z]{2}", bare) else f"{other}_{bare}".rstrip("_")


@dataclass(frozen=True)
class Page:
    """A family of buses with a page, a command and a report section."""
    id: str
    title: str
    parse: Callable[[str], tuple[str, Signal] | None]
    example: str
    roles: str


PAGES: dict[str, Page] = {p.id: p for p in (
    Page("spi", "SPI", parse_spi, "SPI_CLK and SPI_MOSI", "clk, mosi, miso, io:0 or none"),
    Page("sd", "SD/eMMC", parse_sd, "SD_CLK and SD_CMD", "clk, cmd, dat:0, ds or none"))}
KIND_NAMES = {SPI: "SPI", SD: "SD", EMMC: "eMMC"}


# --- what the user sets ----------------------------------------------------------------

#: A part's figures: input setup and hold, clock to output, highest clock.
PART_KEYS = ("su_s", "h_s", "tv_s", "fmax_hz")


@dataclass
class BusSetup:
    """What the user has set for one bus (by its name)."""
    #: The host's designator; "" is the largest IC.
    host: str = ""
    #: The clock it has to run at (SPI), Hz.
    clock_hz: float | None = None
    #: The number of the speed mode it has to run at (SD/eMMC); 0 is not set.
    want: int = 0
    #: The host reads data half a clock later than usual (SPI).
    late: bool = False


@dataclass
class BusesSetup:
    """One page's part of the project file's ``interfaces`` section."""
    buses: dict[str, BusSetup] = field(default_factory=dict)
    #: Designator -> its figures, :data:`PART_KEYS`.
    parts: dict[str, dict[str, float]] = field(default_factory=dict)
    #: Net -> ``{"role": "mosi", "bus": name}``.
    nets: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        buses = {k: d for k, s in self.buses.items()
                 if (d := {a: b for a, b in vars(s).items() if b})}
        if buses:
            out["buses"] = buses
        if any(self.parts.values()):
            out["parts"] = {k: dict(v) for k, v in self.parts.items() if v}
        if self.nets:
            out["nets"] = {k: dict(v) for k, v in self.nets.items()}
        return out

    @classmethod
    def from_dict(cls, d: Any) -> BusesSetup:
        d = _dict(d)
        out = cls()
        for name, v in _dict(d.get("buses")).items():
            v = _dict(v)
            s = out.buses[str(name)] = BusSetup(late=v.get("late") is True)
            if isinstance(v.get("host"), str):
                s.host = v["host"]
            if part_number_ok("fmax_hz", v.get("clock_hz")):
                s.clock_hz = float(v["clock_hz"])
            if v.get("want") in (1, 2, 3, 4, 5) and not isinstance(v["want"], bool):
                s.want = int(v["want"])
        for name, v in _dict(d.get("parts")).items():
            got = {k: float(x) for k, x in _dict(v).items()
                   if k in PART_KEYS and part_number_ok(k, x)}
            if got:
                out.parts[str(name)] = got
        for net, v in _dict(d.get("nets")).items():
            v = _dict(v)
            if signal_from_text(str(v.get("role") or "")) is not None:
                out.nets[str(net)] = {k: str(v[k]) for k in ("role", "bus") if v.get(k)}
        return out

    @classmethod
    def of(cls, project, page: str) -> BusesSetup:
        return cls.from_dict(_dict(getattr(project, "interfaces", None)).get(page))

    def store(self, project, page: str) -> bool:
        """Put it in the project; whether that changed anything."""
        return store_section(project, page, self.to_dict())


def part_number_ok(key: str, v: Any) -> bool:
    """A time can be 0 to 1 us, a clock 1 kHz to 1 GHz."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    return 1e3 <= v <= 1e9 if key.endswith("_hz") else 0 <= v <= 1e-6


# --- what the board has ----------------------------------------------------------------

@dataclass
class Line:
    signal: Signal
    xnet: Any                      # ExtendedNet
    #: The net that named it.
    net: str


@dataclass
class Bus:
    name: str
    kind: str
    lines: list[Line]
    host: str
    devices: list[str]
    setup: BusSetup

    def line(self, kind: str, bit: int = 0) -> Line | None:
        return next((k for k in self.lines if k.signal == Signal(kind, bit)), None)

    @property
    def clock(self) -> Line:
        found = self.line(CLOCK)
        assert found is not None
        return found

    @property
    def data(self) -> list[Line]:
        return [k for k in self.lines if k.signal.kind not in (CLOCK, STROBE)]


def recognise(board, project, page: Page, xnets) -> tuple[list[Bus], list[str]]:
    """The board's buses of *page*, and what was left out and why."""
    setup = BusesSetup.of(project, page.id)
    of = {n: x for x in xnets.xnets for n in x.nets}
    groups: dict[str, dict[Signal, Line]] = {}
    #: Bus -> its label when the user named it.
    typed: dict[str, str] = {}
    for net in sorted(of, key=lambda n: (len(n), n)):
        got = page.parse(net)
        own = setup.nets.get(net)
        if own:
            sig = signal_from_text(own["role"])
            assert sig is not None
            stem = own.get("bus") or (got[0] if got else page.title)
            # A bus typed by the name shown for one that was found joins it.
            stem = next((s for s in groups if _label(s, page.title) == stem), stem)
            if own.get("bus") and stem == own["bus"]:
                typed[stem] = stem
        elif got is None or any(n in setup.nets for n in of[net].nets):
            continue
        else:
            stem, sig = got
        if sig.kind == NONE:
            continue
        lines = groups.setdefault(stem, {})
        if own or sig not in lines:
            lines[sig] = Line(sig, of[net], net)

    parts: dict[str, dict[str, Any]] = {}
    for c in board.components:
        if c.fitted and part_kind(c.designator) in ("active", "connector") and \
                not c.prefix.startswith("D"):
            for p in c.pins:
                if p.net in of:
                    parts.setdefault(of[p.net].name, {})[c.designator] = c
    out: list[Bus] = []
    left: list[str] = []
    seen: set[tuple[str, ...]] = set()
    names: set[str] = set()
    for stem, by_signal in groups.items():
        clock = by_signal.get(Signal(CLOCK))
        data = [k for s, k in by_signal.items() if s.kind not in (CLOCK, STROBE)]
        if not data or (clock is None and not any(k.signal.kind != IO for k in data)):
            continue                    # a clock alone, or numbered lines of something else
        name = typed.get(stem) or _label(stem, page.title)
        if clock is None:
            left.append(f"{name}: no clock found by name")
            continue
        key = tuple(sorted({clock.xnet.name, *(k.xnet.name for k in data)}))
        if key in seen:
            continue                    # the same bus on the other side of its resistors
        seen.add(key)
        on_clock = parts.get(clock.xnet.name, {})
        users = {d: c for d, c in on_clock.items()
                 if any(d in parts.get(k.xnet.name, {}) for k in data)}
        base, k = name, 2
        while name in names:
            name, k = f"{base}#{k}", k + 1
        s = setup.buses.get(name) or BusSetup()
        size = sorted(users, key=lambda d: (part_kind(d) == "connector", -len(users[d].pins), d))
        if len(size) > MOST_PARTS:
            left.append(f"{name}: {len(size)} parts are on its clock and data, so one of its nets "
                        "is joined to a supply (set that net's class)")
            continue
        if len(size) < 2:
            left.append(f"{name}: " + (f"only {size[0]} is" if size else "no part is")
                        + " on its clock and data")
            continue
        names.add(name)
        host = s.host if s.host in users else size[0]
        devices = [d for d in size if d != host]
        lines = [clock, *sorted(data, key=lambda x: (x.signal.kind, x.signal.bit))]
        strobe = by_signal.get(Signal(STROBE))
        if strobe is not None:
            lines.append(strobe)
        kind = SPI
        if page.id == "sd":
            card = any(part_kind(d) == "connector" for d in devices)
            wide = any(x.signal.kind == DAT and x.signal.bit > 3 for x in lines)
            kind = EMMC if wide or ("MMC" in stem and "SDMMC" not in stem and not card) else SD
        out.append(Bus(name, kind, lines, host, devices, s))
    out.sort(key=lambda b: b.name)
    return out, sorted(left)
