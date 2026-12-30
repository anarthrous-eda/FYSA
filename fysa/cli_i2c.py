"""The ``i2c`` command: I2C buses against the standard (:mod:`fysa.sim.i2c`).

    python FYSA.py i2c DESIGN                       margins at 100 kHz, 400 kHz and 1 MHz
    python FYSA.py i2c DESIGN --only I2C1           one bus, with every check
    python FYSA.py i2c DESIGN --json --fail-exit    for scripts and CI

What the board does not say is typed in, and kept in the project file's
``i2c`` section with ``--save``:

    --bus SENSORS=NET1,NET2                a bus FYSA did not find (SCL, SDA)
    --vdd I2C1=3.3                         the supply its pull-ups go to
    --pullup I2C1=2.2k                     one pull-up on each line, for the board's own
    --extra-pf I2C1=100                    cable and off-board devices, on each line
    --device U3:leak_ua=1 --device U3:c_pf=8,sink_ma=3,fmax_khz=400
"""
from __future__ import annotations

import sys

from fysa.project_file import ProjectFile

#: --device's names -> (the project's key, its scale to SI units).
DEVICE = {"leak_ua": ("leak_a", 1e-6), "c_pf": ("c_f", 1e-12), "sink_ma": ("iol_a", 1e-3),
          "fmax_khz": ("fmax_hz", 1e3)}


def add_parser(design_cmd) -> None:
    sp = design_cmd("i2c", "I2C buses: margins against the standard at 100 kHz, 400 kHz and "
                           "1 MHz, highest clock and pull-up range")
    sp.add_argument("--only", metavar="BUS", help="Only this bus, with every check listed")
    sp.add_argument("--bus", action="append", default=[], metavar="NAME=SCL,SDA",
                    help="A bus FYSA did not find: its name and two nets (repeatable)")
    sp.add_argument("--vdd", action="append", default=[], metavar="BUS=V",
                    help="The supply of a bus's pull-ups (repeatable)")
    sp.add_argument("--pullup", action="append", default=[], metavar="BUS=OHM",
                    help="One pull-up on each line of a bus, in place of the board's "
                         "(repeatable)")
    sp.add_argument("--extra-pf", action="append", default=[], metavar="BUS=PF",
                    help="Off-board capacitance on each line of a bus (repeatable)")
    sp.add_argument("--device", action="append", default=[], metavar="PART:NAME=VALUE",
                    help="A device pin's figures: " + ", ".join(DEVICE) + " (repeatable)")
    sp.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="Override a simulation setting (SI units; repeatable)")
    sp.add_argument("--save", action="store_true",
                    help="Keep these options (and --set values) in the project")
    sp.add_argument("--json", action="store_true",
                    help="Print the full result as JSON (progress stays on stderr)")
    sp.add_argument("--fail-exit", action="store_true",
                    help="Exit with status 1 when a bus is flagged at 100 kHz (warning or fail)")


def apply_options(board, project: ProjectFile, args) -> bool:
    """Put the options into ``project.i2c``; whether anything changed."""
    from fysa.cli_ddr import _kv
    from fysa.i2c_bus import I2cSetup
    from fysa.units import parse_si_value

    def number(text: str, what: str) -> float:
        try:
            v = parse_si_value(text)
        except ValueError:
            v = -1.0
        if v < 0:
            raise SystemExit(f"FYSA: {what} needs a number, got {text!r}")
        return v
    setup = I2cSetup.of(project)
    before = setup.to_dict()
    for text in args.bus:
        name, nets = _kv(text, "--bus")
        pair = [n.strip() for n in nets.split(",")]
        if len(pair) != 2:
            raise SystemExit(f"FYSA: --bus expects NAME=SCL,SDA, got {text!r}")
        for n in pair:
            if n not in board.nets:
                raise SystemExit(f"FYSA: no net {n!r} in the design")
        setup.named[name] = (pair[0], pair[1])
    for texts, what, key, scale in ((args.vdd, "--vdd", "vdd_v", 1.0),
                                    (args.pullup, "--pullup", "pullup_ohm", 1.0),
                                    (args.extra_pf, "--extra-pf", "extra_f", 1e-12)):
        for text in texts:
            name, v = _kv(text, what)
            setup.set_value("buses", name, key, number(v, what) * scale)
    parts = {c.designator for c in board.components}
    for text in args.device:
        part, _, rest = text.partition(":")
        if part not in parts:
            raise SystemExit(f"FYSA: no part {part!r} in the design")
        for item in rest.split(","):
            name, v = _kv(item, "--device")
            if name not in DEVICE:
                raise SystemExit(f"FYSA: --device expects one of {', '.join(DEVICE)}")
            key, scale = DEVICE[name]
            setup.set_value("devices", part, key, number(v, "--device") * scale)
    project.i2c = setup.to_dict()
    return project.i2c != before


def result_text(res, every_check: bool = False) -> str:
    from fysa.sim.i2c import (
        ABOUT,
        LINES,
        change_text,
        fmax_text,
        hz_text,
        ohm_text,
        range_text,
        value_text,
    )
    out: list[str] = []
    for b in res.buses:
        out.append(f"Bus {b.name}: {b.vdd:g} V ({b.vdd_source})   {b.verdict} at 100 kHz")
        out.append(f"  Highest clock: {fmax_text(b)}")
        if b.unrated:
            out.append(f"  Clock rating not known: {', '.join(b.unrated)}")
        for k in LINES:
            r = b.lines[k]
            out.append(f"  {k.upper()}: {', '.join(r.nets)}")
            out.append(f"    {r.cb_f * 1e12:.0f} pF = copper {r.c_copper_f * 1e12:.1f} "
                       f"({r.length_mm:.0f} mm) + devices {r.c_devices_f * 1e12:.1f}"
                       + (f" + capacitors {r.c_parts_f * 1e12:.1f}" if r.c_parts_f else "")
                       + (f" + off-board {r.c_extra_f * 1e12:.1f}" if r.c_extra_f else "")
                       + f"; leakage {r.leak_a * 1e6:.1f} µA; pull-up {ohm_text(r.r_ohm)}"
                       + (f" ({', '.join(p.designator for p in r.pullups)})" if r.pullups
                          else ""))
        out.append(f"  {'Device':<12}{'Part':<22}{'Leakage µA':>11}  {'from':<18}"
                   f"{'C pF (SCL/SDA)':>15}  from")
        sda = {d.designator: d for d in b.lines["sda"].devices}
        for d in b.lines["scl"].devices:
            if d.role == "connector":
                continue
            e = sda.get(d.designator, d)
            out.append(f"  {d.designator:<12}{d.value_text[:20]:<22}{d.leak.value * 1e6:>11.3g}  "
                       f"{d.leak.text:<18}"
                       f"{f'{d.c.value * 1e12:.3g}/{e.c.value * 1e12:.3g}':>15}  {d.c.text}")
        for m in b.modes:
            out.append(f"  {hz_text(m.mode.f_hz)} ({m.mode.name}): {m.verdict}")
            shown = m.checks if every_check else [
                c for c in m.checks if c.status in ("WARN", "FAIL")
                or c.name in ("Rise time", "HIGH noise margin", "LOW level")]
            for c in shown:
                lim = "" if c.limit is None else f" (limit {value_text(c.limit, c.unit)})"
                left = "" if c.margin is None else f", margin {c.margin * 100:+.0f} %"
                out.append(f"    {c.status:<5}{c.line:<4}{c.name}: "
                           f"{value_text(c.value, c.unit)}{lim}{left}"
                           + (f"  [{c.detail}]" if c.detail and every_check else ""))
            for k in LINES:
                p = m.pullup[k]
                out.append(f"    Pull-up {k.upper()}: {range_text(p)}. {change_text(p)}")
        out += [f"  Note: {n}" for n in b.notes]
        out.append("")
    out += res.notes
    out.append(ABOUT)
    return "\n".join(out)


def cmd_i2c(board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed and to be saved, anything flagged)``."""
    from fysa.cli_sim import _attach_copper, _settings, _xnets
    from fysa.sim.i2c import result_doc, run_i2c
    s = _settings(project, args.set, args.save)
    changed = apply_options(board, project, args)
    x = _xnets(board, project)
    _attach_copper(board)
    res = run_i2c(board, project, x, settings=s, only=args.only,
                  progress=lambda m: print(m, file=sys.stderr))
    if args.only and not res.buses:
        raise SystemExit(f"FYSA: no I2C bus named {args.only!r}")
    save = args.save and (changed or bool(args.set))
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.header("i2c", board) | result_doc(res)), save, res.flagged
    return result_text(res, every_check=bool(args.only)), save, res.flagged
