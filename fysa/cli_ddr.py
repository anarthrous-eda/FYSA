"""The ``ddr`` command: memory interface timing (:mod:`fysa.sim.ddr`).

    python FYSA.py ddr DESIGN                       the timing report
    python FYSA.py ddr DESIGN --roles               only the grouping FYSA found
    python FYSA.py ddr DESIGN --json --fail-exit    for scripts and CI

The grouping and the inputs are corrected with options, kept in the project
file's ``ddr`` section with ``--save``:

    --controller U1 --memory U2 --memory U3     which parts
    --standard ddr3 --speed 1600                which device timing
    --role DDR_D7=dq:0 --role TP_CLK=none       one net's role
    --param ctrl_tx_skew_ps=50                  a device or controller parameter
    --odt memory=60 --odt controller=60         on-die termination, ohm
    --training write_levelling=yes              what the controller trains
    --pin-delays U1=u1_pins.csv                 package delays (pin, ps)
    --rule-set intel_agilex7m_ddr4_discrete     judge against a vendor's layout rule
    --confirm                                   the grouping has been checked
"""
from __future__ import annotations

import sys

from fysa.project_file import ProjectFile

TRAINING = ("write_levelling", "write_centring", "read_centring", "per_bit_deskew")


def add_parser(design_cmd) -> None:
    from fysa import ddr_data
    sp = design_cmd("ddr", "DDR memory interface timing: skews, eyes, strobe position, "
                           "margins")
    sp.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="Override a simulation setting (SI units; repeatable)")
    sp.add_argument("--save", action="store_true",
                    help="Keep the interface options (and --set values) in the project")
    sp.add_argument("--json", action="store_true",
                    help="Print the full result as JSON (progress stays on stderr)")
    sp.add_argument("--fail-exit", action="store_true",
                    help="Exit with status 1 when an interface is flagged (warning or fail)")
    sp.add_argument("--roles", action="store_true",
                    help="List the interfaces and each net's role, and stop")
    sp.add_argument("--no-sim", action="store_true",
                    help="Flight times and skews only: no eyes (margins then take every "
                         "eye as fully open)")
    sp.add_argument("--no-xtalk", action="store_true",
                    help="Simulate each data net alone, without the lane's other nets")
    sp.add_argument("--controller", metavar="PART", help="The controller part (also picks "
                    "the interface the other options apply to)")
    sp.add_argument("--memory", action="append", default=[], metavar="PART",
                    help="A memory part (repeatable)")
    sp.add_argument("--standard", choices=sorted(ddr_data.standards()),
                    help="The memory standard")
    sp.add_argument("--speed", metavar="BIN", help="The speed bin, e.g. 1600")
    sp.add_argument("--role", action="append", default=[], metavar="NET=ROLE",
                    help="A net's role: dq:N, dm:N, dqs_p:N, dqs_n:N (N the byte lane), "
                         "ck_p, ck_n, addr, cmd, ctrl, other, or none (repeatable)")
    sp.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                    help="A device or controller timing parameter, e.g. TdIVW_ui=0.2, "
                         "ctrl_tx_skew_ps=50 (repeatable; see docs/validation.md)")
    sp.add_argument("--odt", action="append", default=[], metavar="END=OHM",
                    help="On-die termination at the receiving end: memory=60, "
                         "controller=60")
    sp.add_argument("--training", action="append", default=[], metavar="NAME=yes|no",
                    help="What the controller's training does: " + ", ".join(TRAINING))
    sp.add_argument("--rule-set", metavar="ID", choices=sorted(ddr_data.layout_rules()),
                    help="Judge the skews against this vendor layout rule")
    sp.add_argument("--pin-delays", action="append", default=[], metavar="PART=FILE",
                    help="Package delays of a part's pins: a text file of 'pin, delay in ps'")
    sp.add_argument("--confirm", action="store_true",
                    help="Mark the grouping as checked (it leaves the Checklist)")


def _kv(text: str, what: str) -> tuple[str, str]:
    k, sep, v = text.partition("=")
    if not sep or not k.strip() or not v.strip():
        raise SystemExit(f"FYSA: {what} expects NAME=VALUE, got {text!r}")
    return k.strip(), v.strip()


def apply_options(board, project: ProjectFile, args, xnets) -> bool:
    """Put the command's interface options into ``project.ddr``; whether
    anything changed."""
    from fysa.ddr_roles import DdrSetup, InterfaceSetup, recognise, role_from_text
    from fysa.sim.ddr import read_pin_delays
    setup = DdrSetup.of(project)
    before = setup.to_dict()
    for text in args.role:
        net, role = _kv(text, "--role")
        if role_from_text(role) is None:
            raise SystemExit(f"FYSA: unknown role {role!r} (dq:N, dqs_p:N, ck_p, addr ...)")
        if net not in board.nets:
            raise SystemExit(f"FYSA: no net {net!r} in the design")
        setup.roles[net] = role.lower()
    for text in args.pin_delays:
        part, path = _kv(text, "--pin-delays")
        try:
            delays = read_pin_delays(path, part)
        except OSError as e:
            raise SystemExit(f"FYSA: pin delay file not read: {e}") from e
        if not delays:
            raise SystemExit(f"FYSA: no 'pin, delay' rows in {path}")
        setup.pin_delays.update(delays)
    per_interface = (args.memory or args.standard or args.speed or args.param or args.odt
                     or args.training or args.rule_set or args.confirm)
    ctrl = args.controller
    if ctrl is None and per_interface:
        project.ddr = setup.to_dict()
        found = recognise(board, project, xnets)
        if len(found) != 1:
            raise SystemExit("FYSA: name the interface's controller with --controller "
                             f"({len(found)} interfaces found)")
        ctrl = found[0].controller
    if ctrl is not None:
        if ctrl not in {c.designator for c in board.components}:
            raise SystemExit(f"FYSA: no part {ctrl!r} in the design")
        s = setup.interfaces.setdefault(ctrl, InterfaceSetup())
        if args.memory:
            s.memories = list(dict.fromkeys(args.memory))
        if args.standard:
            s.standard = args.standard
        if args.speed:
            s.speed = args.speed
        for text in args.param:
            k, v = _kv(text, "--param")
            try:
                s.params[k] = float(v)
            except ValueError:
                raise SystemExit(f"FYSA: --param {k} needs a number, got {v!r}") from None
        for text in args.odt:
            k, v = _kv(text, "--odt")
            if k not in ("memory", "controller"):
                raise SystemExit("FYSA: --odt expects memory=OHM or controller=OHM")
            s.odt_ohm[k] = float(v)
        for text in args.training:
            k, v = _kv(text, "--training")
            if k not in TRAINING:
                raise SystemExit(f"FYSA: --training expects one of {', '.join(TRAINING)}")
            s.training[k] = v.lower() in ("1", "yes", "true", "on")
        if args.rule_set:
            s.rule_set = args.rule_set
        if args.confirm:
            s.confirmed = True
    project.ddr = setup.to_dict()
    return project.ddr != before


def _ps(v: float | None, width: int = 8) -> str:
    return f"{'-':>{width}}" if v is None else f"{v * 1e12:>{width}.1f}"


def roles_text(interfaces) -> str:
    if not interfaces:
        return ("No memory interface found: no net is named as a strobe (DQS). Name the "
                "controller with --controller and the nets with --role.")
    lines = []
    for i in interfaces:
        lines.append(f"Interface {i.name}: {i.standard.upper() or 'standard not known'}"
                     + (f"-{i.speed}" if i.speed else "")
                     + ("" if i.setup.confirmed else "  (guessed; --confirm when checked)"))
        lines.append(f"  clock        {i.ck_p or '-'} / {i.ck_n or '-'}")
        for ln in i.lanes:
            lines.append(f"  lane {ln.index} > {ln.memory:<6} strobe {ln.dqs_p or '-'} / "
                         f"{ln.dqs_n or '-'}; data {', '.join(ln.dq) or '-'}"
                         + (f"; mask {', '.join(ln.dm)}" if ln.dm else ""))
        for role in ("addr", "cmd", "ctrl"):
            nets = [n for n, r in i.aca.items() if r == role]
            if nets:
                lines.append(f"  {role:<12} {', '.join(nets)}")
        if i.other:
            lines.append(f"  other        {', '.join(i.other)} (not timed)")
        for a in i.assumptions:
            lines.append(f"  Assumed: {a}")
        for a in i.left_out:
            lines.append(f"  Left out: {a}")
    return "\n".join(lines)


def result_text(res, top: int = 0) -> str:
    from fysa.sim.ddr import ABOUT, DIRECTIONS
    if not res.interfaces:
        return roles_text([]) + "".join(f"\nSkipped: {s}" for s in res.skipped)
    lines: list[str] = []
    for r in res.interfaces:
        t = r.timing
        i = r.interface
        rate = f"{1e-6 / t.ui_s:.0f} Mb/s, UI {t.ui_s * 1e12:.0f} ps, tCK " \
               f"{t.tck_s * 1e12:.0f} ps" if t.ui_s > 0 else "data rate not known"
        lines.append(f"Interface {i.name}: {t.label}" + (f"-{t.speed}" if t.speed else "")
                     + f", {rate}; {r.topology}"
                     + (f" ({' > '.join(r.order)})" if len(r.order) > 1 else "")
                     + f"   {r.verdict}")
        for a in (*i.assumptions, *(f"{x}." for x in t.assumed)):
            lines.append(f"  Assumed: {a}")
        if t.missing:
            lines.append("  Not set, so no margin from them: " + ", ".join(t.missing))
        lines.append("")
        lines.append("  Byte lanes (flight time differences, ps; DQ - DQS over the lane's "
                     "data and mask nets)")
        lines.append(f"  {'Lane':<5}{'Memory':<8}{'DQS flight':>11}{'DQ-DQS min':>11}"
                     f"{'max':>8}{'spread':>8}{'UI':>7}{'DQS pair':>10}{'CK-DQS':>9}")
        for lt in r.lanes:
            ui = f"{lt.dq_spread_s / t.ui_s:7.3f}" if t.ui_s > 0 else f"{'-':>7}"
            lines.append(f"  {lt.lane:<5}{lt.memory:<8}{_ps(lt.t_dqs_s, 11)}"
                         f"{_ps(lt.dq_dqs_min_s, 11)}{_ps(lt.dq_dqs_max_s)}"
                         f"{_ps(lt.dq_spread_s)}{ui}{_ps(lt.dqs_pair_skew_s, 10)}"
                         f"{_ps(lt.ck_minus_dqs_s, 9)}")
        lines.append("")
        lines.append("  Data eyes and strobe position (ps; strobe offset = strobe less eye "
                     "centre at the receiver, as routed)")
        lines.append(f"  {'Lane':<5}{'Dir':<7}{'At':<6}{'Eye W UI':>9}{'Eye H V':>9}"
                     f"{'Xtalk mV':>9}{'Strobe mid':>11}{'spread':>8}{'Setup':>8}{'Hold':>8}"
                     f"{'Centred':>9}{'Per bit':>9}")
        for lt in r.lanes:
            for d in DIRECTIONS:
                q = r.lane_quality(lt.lane, d)
                if q is None:
                    continue
                w = min((e.width_net_ui for e in q.bits), default=None)
                h = min((e.height_net_v for e in q.bits), default=None)
                x = max((e.xtalk_v for e in q.bits), default=None)
                sp, m = q.strobe, q.margin
                lines.append(
                    f"  {lt.lane:<5}{d:<7}{(sp.at if sp else '-'):<6}"
                    + (f"{w:9.3f}" if w is not None else f"{'-':>9}")
                    + (f"{h:9.3f}" if h is not None else f"{'-':>9}")
                    + (f"{x * 1e3:9.1f}" if x is not None else f"{'-':>9}")
                    + _ps(sp.mid_s if sp else None, 11) + _ps(sp.spread_s if sp else None)
                    + _ps(m.setup_s if m else None) + _ps(m.hold_s if m else None)
                    + _ps(m.centred_s if m else None, 9) + _ps(m.per_bit_s if m else None, 9)
                    + ("" if m is None or m.complete else "  *"))
        if any(q.margin is not None and not q.margin.complete for q in r.quality):
            lines.append("  * controller timing not set: a write margin is for an ideal "
                         "controller, a read figure is the window left for the controller.")
        if r.clock:
            lines.append("")
            lines.append("  Clock, address, command and control at each memory (ps; CK - net)")
            lines.append(f"  {'Memory':<8}{'CK flight':>10}{'CK pair':>9}{'CK stub':>9}"
                         f"{'mm':>7}{'CK-net min':>11}{'max':>8}{'Setup':>8}{'Hold':>8}")
            for c in r.clock:
                v = c.ck_minus_net_s.values()
                m = c.margin
                lines.append(f"  {c.memory:<8}{_ps(c.t_ck_s, 10)}{_ps(c.ck_pair_skew_s, 9)}"
                             f"{_ps(c.ck_stub_s, 9)}{c.ck_stub_mm:7.2f}"
                             f"{_ps(min(v) if v else None, 11)}{_ps(max(v) if v else None)}"
                             f"{_ps(m.setup_s if m else None)}{_ps(m.hold_s if m else None)}")
        held = [e.mask for q in r.quality for e in q.bits if e.mask is not None]
        if held:
            lines.append("")
            lines.append(f"  Data mask at the memory, middle on the strobe: {held[0].mask.source()} "
                         f"{held[0].basis}")
        lines.append("")
        lines.append("  Checks")
        for c in r.checks:
            lines.append(f"  {c.status:<5} {c.name}: {c.value}  (limit {c.limit}) [{c.tier}]")
        info = [c for c in r.rule_checks if c.status == "INFO"]
        if info:
            lines.append("")
            lines.append("  Beside vendor layout rules (for information: each is for that "
                         "vendor's controller; pick one with --rule-set)")
            for c in info[: top or len(info)]:
                lines.append(f"    {c.name}: {c.value}  (rule {c.limit})")
        if t.terms:
            lines.append("")
            lines.append("  Parameters used")
            for x in t.terms.values():
                unit = f"{x.value_s * 1e12:.1f} ps" if x.name not in ("VdIVW", "ca_bit_tck") \
                    else f"{x.value_s:g}"
                lines.append(f"    {x.name:<16}{unit:>10}  [{x.tier}] {x.source}")
        for n in (*r.notes, *(n for q in r.quality for n in q.notes)):
            line = f"  Note: {n}"
            if line not in lines:
                lines.append(line)
        lines.append("")
    for s in res.skipped:
        lines.append(f"Skipped: {s}")
    lines.append(ABOUT)
    return "\n".join(lines)


def cmd_ddr(board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed and to be saved, anything flagged)``."""
    from fysa.cli_sim import _attach_copper, _settings, _xnets
    from fysa.ddr_roles import recognise
    from fysa.sim.ddr import result_doc, run_ddr
    s = _settings(project, args.set, args.save)
    x = _xnets(board, project)
    changed = apply_options(board, project, args, x)
    save = args.save and (changed or bool(args.set))
    if args.roles:
        found = recognise(board, project, x)
        if args.json:
            from fysa import cli_json
            return (cli_json.dumps(cli_json.header("ddr", board)
                                   | {"interfaces": [i.to_dict() for i in found]}),
                    save, False)
        return roles_text(found), save, False
    _attach_copper(board)
    res = run_ddr(board, project, x, settings=s, simulate=not args.no_sim,
                  crosstalk=not args.no_xtalk, progress=lambda m: print(m, file=sys.stderr))
    failed = res.flagged or bool(res.skipped)
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.header("ddr", board) | result_doc(res)), save, failed
    return result_text(res), save, failed
