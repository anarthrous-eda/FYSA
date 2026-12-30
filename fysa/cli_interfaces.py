"""The ``usb``, ``lvds``, ``mipi``, ``spi`` and ``sd`` commands: the Interfaces
tab's pages of those names (:mod:`fysa.sim.pair_link`, :mod:`fysa.sim.clocked_bus`).

    python FYSA.py usb DESIGN                       every link, and its highest speed
    python FYSA.py spi DESIGN --only FLASH          one bus, with every check
    python FYSA.py sd DESIGN --json --fail-exit     for scripts and CI

What the board does not say is typed in, and kept in the project file's
``interfaces`` section with ``--save``:

    --link USB:want=2,share_pct=40                  a link's settings (usb, lvds, mipi)
    --role NETP=d:0                                 a pair's role: tx:N, rx:N, d:N, clk or none
    --pair NETP,NETN=d:0                            a pair FYSA did not find
    --bus FLASH:host=U1,clock_mhz=50,late=yes       a bus's settings (spi, sd)
    --part U2:su_ns=2,h_ns=3,tv_ns=6,fmax_mhz=104   a part's figures from its datasheet
    --net NET=mosi@FLASH                            a net's role, and the bus it is on
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from fysa import clocked_bus, pair_links
from fysa.project_file import ProjectFile

#: Command -> what its help says.
COMMANDS = {
    "usb": "USB 2.0 and USB 3.2 links: loss, skew, impedance, eye, ESD parts and AC coupling",
    "lvds": "LVDS links: skew to the clock, termination, impedance and eye",
    "mipi": "MIPI D-PHY links: clock to data skew and the highest rate",
    "spi": "SPI and QSPI buses: the highest clock, ringing and series resistors",
    "sd": "SD and eMMC buses: timing in each speed mode, ringing and pull-ups"}

#: --link's numbers -> (the project's key, its scale to SI units).
LINK = {"share_pct": ("share", 0.01), "rate_mbps": ("rate_bps", 1e6),
        "extra_pf": ("extra_f", 1e-12), "skew_ps": ("skew_s", 1e-12)}
LINK_WORDS = {"board": (pair_links.WHOLE, pair_links.PORT),
              "termination": (pair_links.ON_BOARD, pair_links.INSIDE)}
#: --part's names, the same way.
PART = {"su_ns": ("su_s", 1e-9), "h_ns": ("h_s", 1e-9), "tv_ns": ("tv_s", 1e-9),
        "fmax_mhz": ("fmax_hz", 1e6)}


def add_parsers(design_cmd) -> None:
    for name, text in COMMANDS.items():
        sp = design_cmd(name, text)
        pairs = name in pair_links.PAGES
        what = "link" if pairs else "bus"
        sp.add_argument("--only", metavar=what.upper(),
                        help=f"Only this {what}, with every check listed")
        if pairs:
            sp.add_argument("--link", action="append", default=[], metavar="LINK:NAME=VALUE",
                            help="A link's settings: want (a speed's number), "
                                 + ", ".join([*LINK, *(f"{k} ({' or '.join(v)})"
                                                       for k, v in LINK_WORDS.items())])
                                 + " (repeatable)")
            sp.add_argument("--role", action="append", default=[], metavar="NET=ROLE",
                            help=f"The role of a pair, by its positive net: {pair_links.ROLES} "
                                 "(repeatable)")
            sp.add_argument("--pair", action="append", default=[], metavar="P,N=ROLE",
                            help="A pair FYSA did not find, and its role (repeatable)")
        else:
            sp.add_argument("--bus", action="append", default=[], metavar="BUS:NAME=VALUE",
                            help="A bus's settings: host, " + ("clock_mhz, late (yes or no)"
                                 if name == "spi" else "want (a speed mode's number)")
                                 + " (repeatable)")
            sp.add_argument("--part", action="append", default=[], metavar="PART:NAME=VALUE",
                            help="A part's datasheet figures: " + ", ".join(PART)
                                 + " (repeatable)")
            sp.add_argument("--net", action="append", default=[], metavar="NET=ROLE@BUS",
                            help=f"A net's role ({clocked_bus.PAGES[name].roles}) and its bus "
                                 "(repeatable)")
        sp.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                        help="Override a simulation setting (SI units; repeatable)")
        sp.add_argument("--save", action="store_true",
                        help="Keep these options (and --set values) in the project")
        sp.add_argument("--json", action="store_true",
                        help="Print the full result as JSON (progress stays on stderr)")
        sp.add_argument("--fail-exit", action="store_true",
                        help=f"Exit with status 1 when a {what} is flagged (not a pass)")


def _items(texts: list[str], what: str):
    """``(name, key, value)`` of each NAME:KEY=VALUE,KEY=VALUE. A net or link
    name can hold a colon, so the last one before the first ``=`` divides them."""
    from fysa.cli_ddr import _kv
    for text in texts:
        name, sep, rest = text.partition("=")[0].rpartition(":")
        if not sep or not name:
            raise SystemExit(f"FYSA: {what} expects NAME:KEY=VALUE, got {text!r}")
        for item in (rest + text[len(name) + 1 + len(rest):]).split(","):
            key, v = _kv(item, what)
            yield name.strip(), key, v


def _number(v: str, scale: float, ok: Callable[[float], bool], what: str) -> float:
    try:
        x = float(v) * scale
    except ValueError:
        x = float("nan")
    if not ok(x):
        raise SystemExit(f"FYSA: {what} is out of range or not a number: {v!r}")
    return x


def _want(v: str, last: int, what: str) -> int:
    if not v.isdigit() or not 1 <= int(v) <= last:
        raise SystemExit(f"FYSA: {what} want expects a number from 1 to {last}, got {v!r}")
    return int(v)


def _net(board, name: str) -> str:
    if name not in board.nets:
        raise SystemExit(f"FYSA: no net {name!r} in the design")
    return name


def _pair_options(board, project: ProjectFile, args, page: str) -> bool:
    from fysa.cli_ddr import _kv
    setup = pair_links.LinksSetup.of(project, page)
    for name, key, v in _items(args.link, "--link"):
        s = setup.links.setdefault(name, pair_links.LinkSetup())
        if key == "want":
            s.want = _want(v, 4, "--link")
        elif key in LINK_WORDS:
            if v not in LINK_WORDS[key]:
                raise SystemExit(f"FYSA: --link {key} expects "
                                 f"{' or '.join(LINK_WORDS[key])}, got {v!r}")
            setattr(s, key, v)
        elif key in LINK:
            own, scale = LINK[key]
            setattr(s, own, _number(v, scale, lambda x, k=own: pair_links.number_ok(k, x),
                                    f"--link {key}"))
        else:
            raise SystemExit("FYSA: --link expects one of "
                             + ", ".join(["want", *LINK, *LINK_WORDS]))
    for texts, what in ((args.role, "--role"), (args.pair, "--pair")):
        for text in texts:
            nets, v = _kv(text, what)
            role = pair_links.role_from_text(v)
            if role is None:
                raise SystemExit(f"FYSA: {what} expects {pair_links.ROLES}, got {v!r}")
            p, _, n = (x.strip() for x in nets.partition(","))
            if (what == "--pair") != bool(n):
                raise SystemExit(f"FYSA: {what} expects "
                                 + ("P,N=ROLE" if what == "--pair" else "NET=ROLE")
                                 + f", got {text!r}")
            d = setup.pairs.setdefault(_net(board, p), {})
            d["role"] = role.text
            if n:
                d["n"] = _net(board, n)
    return setup.store(project, page)


def _bus_options(board, project: ProjectFile, args, page: str) -> bool:
    from fysa.cli_ddr import _kv
    setup = clocked_bus.BusesSetup.of(project, page)
    parts = {c.designator for c in board.components}

    def part(name: str) -> str:
        if name not in parts:
            raise SystemExit(f"FYSA: no part {name!r} in the design")
        return name
    for name, key, v in _items(args.bus, "--bus"):
        s = setup.buses.setdefault(name, clocked_bus.BusSetup())
        if key == "host":
            s.host = part(v)
        elif key == "clock_mhz" and page == "spi":
            s.clock_hz = _number(v, 1e6, lambda x: clocked_bus.part_number_ok("fmax_hz", x),
                                 "--bus clock_mhz")
        elif key == "late" and page == "spi" and v in ("yes", "no"):
            s.late = v == "yes"
        elif key == "want" and page == "sd":
            s.want = _want(v, 5, "--bus")
        else:
            raise SystemExit("FYSA: --bus expects " + (
                "host=PART, clock_mhz=N or late=yes|no" if page == "spi" else
                "host=PART or want=N") + f", got {key}={v}")
    for name, key, v in _items(args.part, "--part"):
        if key not in PART:
            raise SystemExit(f"FYSA: --part expects one of {', '.join(PART)}")
        own, scale = PART[key]
        setup.parts.setdefault(part(name), {})[own] = _number(
            v, scale, lambda x, k=own: clocked_bus.part_number_ok(k, x), f"--part {key}")
    for text in args.net:
        net, v = _kv(text, "--net")
        role, _, bus = (x.strip() for x in v.partition("@"))
        sig = clocked_bus.signal_from_text(role)
        if sig is None:
            raise SystemExit(f"FYSA: --net expects a role ({clocked_bus.PAGES[page].roles}), "
                             f"got {role!r}")
        d = setup.nets.setdefault(_net(board, net), {})
        d["role"] = sig.text
        if bus:
            d["bus"] = bus
    return setup.store(project, page)


def _tail(r: Any, shown: str, checks: list, every_check: bool) -> list[str]:
    out = []
    if every_check:
        out.append(f"  Checks at {shown}:")
        out += [f"    {c.status:<10}{c.where or 'all':<14}{c.name}: {c.value} ({c.limit})"
                for c in checks]
    return [*out, *(f"  Note: {n}" for n in r.notes), ""]


def pairs_text(res, every_check: bool = False) -> str:
    from fysa.sim.pair_link import ABOUT, highest_text, parts_text
    out: list[str] = []
    for r in res.links:
        k = r.link
        out.append(f"Link {k.name}: {pair_links.KIND_NAMES[k.kind]}, {' to '.join(k.ends)}   "
                   f"{r.verdict} at {r.shown.step.label}")
        out.append(f"  Highest speed: {highest_text(r)}")
        labels = [g.step.label for g in r.steps]
        out.append(f"  {'Pair':<18}{'mm':>7}{'Skew ps':>9}{'Zdiff ohm':>12}"
                   + "".join(f"{x:>12}" for x in labels) + "  (loss, dB)  Parts")
        for p in r.pairs:
            z = f"{p.zdiff[0]:.0f} to {p.zdiff[1]:.0f}" if p.zdiff else "-"
            out.append(f"  {p.pair.name:<18}{p.length_mm:>7.1f}{p.skew_s * 1e12:>9.2f}{z:>12}"
                       + "".join(f"{p.at(p.il_db, g.step.nyquist_hz):>12.2f}" for g in r.steps)
                       + f"  {parts_text(p.pair)}")
        for g in r.steps:
            out.append(f"  {g.step.full:<30}{g.verdict:<10}{g.limited_by}".rstrip())
        out += _tail(r, r.shown.step.label, r.shown.checks, every_check)
    if not res.links:
        out.append(f"No {res.page.title} link found: no pair is named as one (for example "
                   f"{res.page.example}). Give a pair its role with --pair NETP,NETN=ROLE.")
    return "\n".join([*out, *res.skipped, ABOUT])


def buses_text(res, every_check: bool = False) -> str:
    from fysa.sim.clocked_bus import ABOUT, highest_text
    out: list[str] = []
    for r in res.links:
        b = r.bus
        out.append(f"Bus {b.name}: {clocked_bus.KIND_NAMES[b.kind]}, {b.host} to "
                   f"{', '.join(b.devices)}   {r.verdict} at {r.shown.mode.label}")
        out.append(f"  Highest speed: {highest_text(r)}")
        out.append(f"  {'Line':<8}{'From':<8}{'Overshoot':>10}  Arrives after, ns")
        for f in r.flights:
            over = f"{f.overshoot:.0%}" if f.to else "-"
            out.append(f"  {f.line.signal.name:<8}{f.driver:<8}{over:>10}  "
                       + (", ".join(f"{d} {v * 1e9:.2f}" for d, v in f.to.items()) or "-"))
        for m in r.modes:
            out.append(f"  {m.mode.full:<36}{m.verdict:<11}{m.limited_by}".rstrip())
        out += _tail(r, r.shown.mode.label, r.shown.checks, every_check)
    if not res.links:
        out.append(f"No {res.page.title} bus found: no nets are named as one (for example "
                   f"{res.page.example}). Give each net its role with --net NET=ROLE@BUS.")
    return "\n".join([*out, *res.skipped, ABOUT])


def cmd_interface(board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed and to be saved, anything flagged)``."""
    from fysa.cli_sim import _attach_copper, _settings, _xnets
    page = args.command
    s = _settings(project, args.set, args.save)
    pairs = page in pair_links.PAGES
    changed = (_pair_options if pairs else _bus_options)(board, project, args, page)
    x = _xnets(board, project)
    _attach_copper(board)
    res = run_page(page, board, project, x, settings=s, only=args.only,
                   progress=lambda m: print(m, file=sys.stderr))
    if args.only and not res.links:
        raise SystemExit(f"FYSA: no {res.page.title} {'link' if pairs else 'bus'} named "
                         f"{args.only!r}")
    save = args.save and (changed or bool(args.set))
    if args.json:
        from fysa import cli_json
        from fysa.sim import clocked_bus as buses
        from fysa.sim import pair_link
        doc = (pair_link if pairs else buses).result_doc(res)
        return cli_json.dumps(cli_json.header(page, board) | doc), save, res.flagged
    return (pairs_text if pairs else buses_text)(res, bool(args.only)), save, res.flagged


def run_page(page: str, board, project, xnets, **how):
    """The result of one of :data:`COMMANDS`' pages."""
    if page in pair_links.PAGES:
        from fysa.sim.pair_link import run_pair_links
        return run_pair_links(page, board, project, xnets, **how)
    from fysa.sim.clocked_bus import run_buses
    return run_buses(page, board, project, xnets, **how)
