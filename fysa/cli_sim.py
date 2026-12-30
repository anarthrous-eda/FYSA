"""Command-line commands for the simulation phases.

``rules``    signal rules (aggressor / victim net classes and name patterns)
``noise``    Phase 2 crosstalk simulation and Phase 3 supply path, per victim
``si``       Phase 4 reflections, bus timing and via stubs
``channel``  Phase 5 differential pairs and channels
``sparams``  Touchstone export of a net's or pair's interconnect

Simulation settings come from the project file; ``--set name=value``
overrides one for this run, and ``noise --pdn FILE`` adds a PDN export from
FYPA (``--save`` keeps either).

``noise``, ``si`` and ``channel`` take ``--json`` (the full result as JSON
on stdout, :mod:`fysa.cli_json`; progress stays on stderr) and
``--fail-exit`` (exit status 1 when anything is flagged, 0 otherwise), for
scripts and CI.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fysa.project_file import ProjectFile
from fysa.sim.fmt import eng


def add_parsers(sub, design_cmd) -> None:
    sp = design_cmd("rules", "Signal rules: aggressor / victim net classes and name patterns")
    for side in ("aggressor", "victim"):
        sp.add_argument(f"--{side}-class", action="append", default=[], metavar="CLASS",
                        help=f"Add a net class whose nets are {side}s (repeatable)")
        sp.add_argument(f"--{side}-pattern", action="append", default=[], metavar="PATTERN",
                        help=f"Add a net-name pattern for {side}s: wildcards with ranges "
                             "(SIG_[0-3]*), or re:REGEX (repeatable)")
    sp.add_argument("--clear", action="store_true", help="Remove every rule first")
    sp.add_argument("--classes", action="store_true",
                    help="List the design's net classes and differential pairs")

    def sim_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                       help="Override a simulation setting (SI units; repeatable), e.g. "
                            "--set clock_hz=25e6")
        p.add_argument("--save", action="store_true", help="Keep --set values in the project")
        p.add_argument("--top", type=int, default=20, help="Rows to list (default 20)")
        p.add_argument("--json", action="store_true",
                       help="Print the full result as JSON (every row, with the settings "
                            "and assumptions used)")
        p.add_argument("--fail-exit", action="store_true",
                       help="Exit with status 1 when anything is flagged")

    sp = design_cmd("noise", "Crosstalk and supply noise on each victim (Phases 2 and 3)")
    sim_opts(sp)
    sp.add_argument("--victim", action="append", default=[], metavar="PATTERN",
                    help="Only victims matching (repeatable)")
    sp.add_argument("--no-supply", action="store_true", help="Crosstalk only")
    sp.add_argument("--pdn", action="append", default=[], metavar="FILE",
                    help="A rail's PDN Touchstone file from FYPA (FYPA.py export-z); its "
                         ".ports.json maps the ports to parts. Repeatable; added to the "
                         "project's files for this run (--save keeps them)")
    sp.add_argument("--spacing", type=float, help="Scenario: scale every coupled gap")
    sp.add_argument("--guard", action="store_true", help="Scenario: grounded guard traces")
    sp.add_argument("--series-r", type=float, help="Scenario: series R at aggressor drivers")
    sp.add_argument("--edge", type=float, help="Scenario: aggressor edge time, ns")
    sp = design_cmd("si", "Reflections, termination, bus timing and via stubs (Phase 4)")
    sim_opts(sp)
    sp.add_argument("--net", action="append", default=[], metavar="PATTERN",
                    help="Nets to check (default: the aggressors)")
    sp = design_cmd("channel", "Differential pairs and channel eyes (Phase 5)")
    sim_opts(sp)
    sp.add_argument("--pair", action="append", default=[], metavar="POS,NEG",
                    help="A pair to check (default: the design's pairs)")
    sp.add_argument("--net", action="append", default=[], metavar="NET",
                    help="A single-ended net to check as a channel")
    sp = design_cmd("sparams", "Touchstone S-parameters of a net's or pair's interconnect")
    sp.add_argument("output", type=Path, help="Touchstone file (.s2p, .s4p ...)")
    sp.add_argument("--net", action="append", required=True, metavar="NET",
                    help="Net to include (repeat for a pair)")
    sp.add_argument("--port", action="append", required=True, metavar="PART.PIN",
                    help="A port at this pin (in order; repeatable)")
    sp.add_argument("--fmax", type=float, default=20e9, help="Highest frequency, Hz")
    sp.add_argument("--points", type=int, default=1000, help="Frequency points")


def _settings(project: ProjectFile, pairs: list[str], save: bool):
    from fysa.sim.settings import SimSettings
    s = SimSettings.from_dict(project.sim_settings)
    over: dict[str, str] = {}
    for kv in pairs:
        if "=" not in kv:
            raise SystemExit(f"FYSA: --set expects NAME=VALUE, got {kv!r}")
        k, v = kv.split("=", 1)
        if not hasattr(s, k.strip()):
            raise SystemExit(f"FYSA: no setting {k.strip()!r}")
        over[k.strip()] = v.strip()
    if over:
        s = SimSettings.from_dict({**s.to_dict(), **{
            k: (v.lower() in ("1", "true", "yes", "on")) if isinstance(getattr(s, k), bool)
            else v for k, v in over.items()}})
        if save:
            project.sim_settings = s.changed()
    return s


def _with_pdn(project: ProjectFile, files: list[str], save: bool):
    """The project's models with *files* added to its PDN files."""
    from fysa.sim.models import ModelSet
    from fysa.sim.pdn import pdn_entries
    ms = ModelSet.from_dict(project.models)
    if not files:
        return ms
    entries = pdn_entries(ms.pdn)
    known = {str(Path(e["touchstone"]).resolve()) for e in entries}
    for f in files:
        path = Path(f)
        if not path.is_file():
            raise SystemExit(f"FYSA: PDN file not found: {f}")
        if str(path.resolve()) not in known:
            entries.append({"touchstone": str(path.resolve())})
    ms.pdn = {"files": entries}
    if save:
        project.models = ms.to_dict()
    return ms


def _xnets(board, project):
    from fysa.xnets import XnetRules, build_extended_nets
    r = project.xnet_rules
    return build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                r.get("min_series_farad", 10e-9)))


def cmd_rules(board, project: ProjectFile, args) -> tuple[str, bool]:
    from fysa.importers.netclasses import design_classes
    from fysa.signals import SignalRules, rule_nets
    lines: list[str] = []
    if args.classes:
        dc = design_classes(board)
        lines.append(f"Net classes ({len(dc.net_classes)}):")
        for k, v in sorted(dc.net_classes.items()):
            lines.append(f"  {k:<28} {len(v):4d} nets")
        lines.append(f"Differential pairs ({len(dc.diff_pairs)}):")
        for p in dc.diff_pairs:
            lines.append(f"  {p.name:<28} {p.positive} / {p.negative}")
    r = SignalRules() if args.clear else SignalRules.from_dict(project.signal_rules)
    new = SignalRules(
        aggressor_classes=tuple(dict.fromkeys([*r.aggressor_classes, *args.aggressor_class])),
        aggressor_patterns=tuple(dict.fromkeys([*r.aggressor_patterns,
                                                *args.aggressor_pattern])),
        victim_classes=tuple(dict.fromkeys([*r.victim_classes, *args.victim_class])),
        victim_patterns=tuple(dict.fromkeys([*r.victim_patterns, *args.victim_pattern])))
    changed = new != SignalRules.from_dict(project.signal_rules)
    if changed:
        project.signal_rules = new.to_dict()
    aggs, vics = rule_nets(board, new)
    lines.append("Rules:")
    for k, v in new.to_dict().items():
        lines.append(f"  {k.replace('_', ' '):<20} {', '.join(v) or '-'}")
    lines.append(f"Matching: {len(aggs)} aggressor nets, {len(vics)} victim nets")
    return "\n".join(lines), changed


def _attach_copper(board) -> None:
    """Give the board its copper shapes (cached on disk), so vias read
    their real antipads as they do in the viewer."""
    if getattr(board, "copper_shapes", None):
        return
    try:
        from fysa.board import project_cache_dir
        from fysa.viewer.copper import load_or_build_copper
        load_or_build_copper(board, project_cache_dir(board.path))
    except Exception as e:  # noqa: BLE001 - the models fall back to assumed geometry
        print(f"FYSA: copper not built ({e}); via antipads are assumed.", file=sys.stderr)


def cmd_noise(board, project: ProjectFile, args) -> tuple[str, bool]:
    from fysa.scan import run_phase1
    from fysa.signals import match_nets
    from fysa.sim.crosstalk import NoiseWhatIf, run_noise
    from fysa.sim.supply import run_supply
    s = _settings(project, args.set, args.save)
    say = (lambda m: print(m, file=sys.stderr))
    p1 = run_phase1(board, project, progress=say)
    x = _xnets(board, project)
    victims = None
    if args.victim:
        victims = match_nets(list(dict.fromkeys(p.victim for p in p1.coupling.pairs)),
                             args.victim)
    w = None
    if any(v is not None for v in (args.spacing, args.series_r, args.edge)) or args.guard:
        w = NoiseWhatIf("scenario", spacing_scale=args.spacing or 1.0, guard=args.guard,
                        series_r_ohm=args.series_r or 0.0,
                        rise_s=args.edge * 1e-9 if args.edge else None)
    noise = run_noise(board, project, x, p1.coupling, settings=s, victims=victims, whatif=w,
                      progress=say)
    lines = [f"Victims simulated: {len(noise.victims)} (aggressors {p1.coupling.aggressors_from}"
             f", victims {p1.coupling.victims_from}); {s.clock_hz / 1e6:g} MHz, "
             f"{s.rise_s * 1e9:g} ns edges, {s.pattern} activity"
             + (f", except {own}" if (own := noise.own_stimuli()) else "")
             + (f"; scenario: {w}" if w else "")]
    budgets = {}
    sup = None
    if not args.no_supply:
        from fysa.board import project_cache_dir
        from fysa.viewer.copper import load_or_build_copper
        copper = load_or_build_copper(board, project_cache_dir(board.path))
        models = _with_pdn(project, args.pdn, args.save)
        sup = run_supply(board, project, x, p1.coupling, noise, settings=s, returns=p1.returns,
                         copper=copper, progress=say, models=models)
        budgets = {b.victim: b for b in sup.budgets}
        for n in sup.notes:
            lines.append(f"Note: {n}")
    failed = any(v.flagged or (budgets[v.victim].peak_v if v.victim in budgets
                               else v.peak_rx_v) > s.noise_limit_v for v in noise.victims)
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.noise_doc(board, p1, noise, sup)), failed
    lines.append(f"  {'Victim':<22} {'Source':<14} {'Receiver':<14} {'Band':>9} "
                 f"{'Xtalk pk':>9} {'Supply pk':>9} {'Total pk':>9} {'In-band':>9} "
                 f"{'Rectified':>9}")
    for v in noise.victims[: args.top]:
        b = budgets.get(v.victim)
        paths = b.by_path() if b else {}
        total = b.peak_v if b else v.peak_rx_v
        inband = b.inband_rms_v if b else v.inband_rms_v
        lines.append(f"  {v.victim:<22} {v.source_pin or '-':<14} {v.receiver_pin or '-':<14} "
                     f"{eng(v.band_hz, 'Hz'):>9} {eng(v.peak_rx_v, 'V'):>9} "
                     f"{eng(paths.get('supply', 0.0), 'V'):>9} {eng(total, 'V'):>9} "
                     f"{eng(inband, 'V'):>9} {eng(v.rectified_v, 'V'):>9}"
                     + ("  FLAG" if v.flagged else ""))
    if noise.victims:
        v = noise.victims[0]
        lines.append("")
        lines.append(f"Worst victim {v.victim}: pins")
        for pin, desc in v.pins:
            lines.append(f"  {pin:<18} {desc}")
        b = budgets.get(v.victim)
        if b:
            lines.append("Budget (at the receiver):")
            for ln in b.lines:
                tag = " (estimate)" if ln.estimate else ""
                tag += " (warning, not in the total)" if not ln.in_total else ""
                lines.append(f"  {ln.path:<12} {ln.source[:40]:<40} {eng(ln.peak_v, 'V'):>10} "
                             f"{eng(ln.inband_rms_v, 'V'):>10}  {ln.detail}{tag}")
    for sk in noise.skipped:
        lines.append(f"Skipped: {sk}")
    return "\n".join(lines), failed


def cmd_si(board, project: ProjectFile, args) -> tuple[str, bool]:
    from fysa.coupling import choose_signals
    from fysa.signals import match_nets
    from fysa.sim.si import run_si
    s = _settings(project, args.set, args.save)
    x = _xnets(board, project)
    if args.net:
        names = list(dict.fromkeys(x.of(n).name for n in match_nets(board.nets, args.net)))
    else:
        names, *_ = choose_signals(board, project, x)
    _attach_copper(board)
    res = run_si(board, project, x, names, settings=s,
                 progress=lambda m: print(m, file=sys.stderr))
    failed = (any(r.flagged for r in res.nets) or any(b.flagged for b in res.buses)
              or any(v.flagged for v in res.stubs))
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.si_doc(board, res)), failed
    lines = [f"Nets: {len(res.nets)}; driver edge {s.rise_s * 1e9:g} ns "
             f"(where no IBIS model), overshoot limit {s.overshoot_limit:.0%}",
             f"  {'Net':<20} {'Driver':<14} {'Z0':>6} {'Length':>8} {'Delay':>8} "
             f"{'Over':>6} {'Mono':>5} {'Series R':>9} {'After':>6}"]
    for r in res.nets[: args.top]:
        mono = all(q.monotonic for q in r.receivers)
        lines.append(f"  {r.net:<20} {r.driver:<14} {r.z0:6.1f} {r.length_mm:7.1f}mm "
                     f"{eng(r.delay_s, 's'):>8} {r.worst_overshoot:6.1%} {'yes' if mono else 'NO':>5} "
                     f"{eng(r.suggested_r, 'Ω') if r.suggested_r else '-':>9} "
                     f"{'' if r.overshoot_terminated is None else f'{r.overshoot_terminated:.1%}':>6}")
    lines += _mask_lines([(r.net, r.mask) for r in res.nets[: args.top]])
    lines.append("")
    lines.append(f"Buses ({len(res.buses)}):")
    for b in res.buses[: args.top]:
        m = "" if b.round_trip_margin_s is None else \
            f", round-trip margin {eng(b.round_trip_margin_s, 's')} ({b.detail})"
        lines.append(f"  {b.name:<30} {len(b.nets):3d} nets, skew {eng(b.skew_s, 's')}{m}"
                     + ("  FLAG" if b.flagged else ""))
    flagged = [v for v in res.stubs if v.flagged]
    lines.append("")
    lines.append(f"Via stubs: {len(res.stubs)}, {len(flagged)} resonating below "
                 f"{s.via_stub_factor:g}x the knee frequency")
    for v in (flagged or res.stubs)[: min(args.top, 10)]:
        drilled = (f" (back-drilled, {v.backdrill}; {v.full_stub_mm:.2f} mm before)"
                   if v.backdrill else "")
        lines.append(f"  {v.net:<20} ({v.x:.2f}, {v.y:.2f}) stub {v.stub_mm:.2f} mm{drilled}, "
                     f"resonance {eng(v.f_res_hz, 'Hz')}")
    for sk in res.skipped:
        lines.append(f"Skipped: {sk}")
    return "\n".join(lines), failed


def _mask_lines(eyes) -> list[str]:
    """``(name, mask result or None)`` of each eye, in words."""
    eyes = [(n, m) for n, m in eyes if m is not None]
    if not eyes:
        return []
    out = ["", "Eye mask:"]
    out += [f"  {n:<22} {m.verdict()} {m.details()}".rstrip() for n, m in eyes]
    return out + [f"  {t}" for t in dict.fromkeys(f"{m.mask.label}: {m.mask.source()}"
                                                  for _n, m in eyes)]


def cmd_channel(board, project: ProjectFile, args) -> tuple[str, bool]:
    from fysa.importers.netclasses import DiffPair
    from fysa.sim.channel import run_channels
    s = _settings(project, args.set, args.save)
    pairs = None
    if args.pair:
        pairs = []
        for p in args.pair:
            a, _, b = p.partition(",")
            pairs.append(DiffPair(a.rstrip("_P+") or a, a.strip(), b.strip()))
    _attach_copper(board)
    res = run_channels(board, project, pairs=pairs, singles=args.net, settings=s,
                       progress=lambda m: print(m, file=sys.stderr))
    failed = any(c.verdict == "FAIL" for c in res.channels)
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.channel_doc(board, res)), failed
    lines = [f"Channels: {len(res.channels)} at {eng(s.data_rate_bps, 'b/s')} "
             f"(PRBS{s.prbs_order}, TX {s.tx_swing_v:g} V / {s.tx_r_ohm:g} Ω / "
             f"{s.tx_rise_s * 1e12:g} ps"
             + (f", FFE {s.ffe_taps}" if s.ffe() else "")
             + (f", CTLE {s.ctle_db:g} dB" if s.ctle_db else "")
             + (f", DFE {s.dfe_taps + s.dfe_floating_taps} taps"
                if s.dfe_taps + s.dfe_floating_taps else "") + ")",
             f"  {'Channel':<22} {'Zdiff':>13} {'Length':>8} {'Uncoupled':>9} {'Skew':>8} "
             f"{'IL@Nyq':>7} {'RL@Nyq':>7} {'Scd21':>7} {'Eye H':>9} {'Eye W':>6} "
             f"{'PDA H':>9} {'BER eye H':>9} {'BER W':>6}  Verdict"]
    for c in res.channels[: args.top]:
        zr = c.zdiff_range
        z = f"{zr[0]:.0f}-{zr[1]:.0f} Ω" if zr else "-"
        lines.append(f"  {c.name:<22} {z:>13} {c.length_mm:7.1f}mm {c.uncoupled_mm:8.1f}mm "
                     f"{eng(c.skew_s, 's'):>8} {c.il_db_nyquist:6.2f}dB {c.rl_db_nyquist:6.1f}dB "
                     + ("      -" if c.mode_conv_db_nyquist is None
                        else f"{c.mode_conv_db_nyquist:5.0f}dB")
                     + f" {eng(c.eye.height_v if c.eye else None, 'V'):>9} "
                     f"{(c.eye.width_ui if c.eye else 0):6.2f} "
                     f"{eng(c.pda.height_v if c.pda else None, 'V'):>9} "
                     f"{eng(c.stat_eye.height_v if c.stat_eye else None, 'V'):>9} "
                     + (f"{c.stat_eye.width_ui:6.2f}" if c.stat_eye else "     -")
                     + f"  {c.verdict}"
                     + (f" [{c.profile_label}]" if c.profile_label else "")
                     + (f": {c.reasons}" if c.reasons else ""))
    stat = [c for c in res.channels[: args.top] if c.stat_eye is not None]
    if stat:
        jit = (f"RJ {s.rj_rms_ui:g} UI rms, DJ {s.dj_pp_ui:g} UI, SJ {s.sj_pp_ui:g} UI, "
               f"noise {eng(s.rx_noise_v, 'V')} rms"
               if s.rj_rms_ui or s.dj_pp_ui or s.sj_pp_ui or s.rx_noise_v
               else "no jitter or noise set: inter-symbol interference only")
        lines.append(f"BER eye: random data ({jit}); no crosstalk, no clock recovery, no DFE "
                     "error propagation.")
        for c in stat:
            j, se = c.jitter, c.stat_eye
            if se is None:
                continue
            lines.append(
                f"  {c.name:<22} at BER {se.target_ber:g}: height "
                f"{eng(se.height_v, 'V')}, width {se.width_ui:.3f} UI"
                + ("" if j is None else
                   f"; jitter RJ {j.rj_rms_ui:.4f} UI rms, DJ {j.dj_pp_ui:.3f} UI, "
                   f"TJ {j.tj_ui:.3f} UI" + ("" if j.fitted else " (no Gaussian tail to fit)"))
                + (f"; {c.equaliser}" if c.equaliser else ""))
    lines += _mask_lines([(c.name, c.mask) for c in res.channels[: args.top]])
    if any(c.profile for c in res.channels):
        lines.append("Profile limits are guide values, not a standard's compliance limits.")
    for sk in res.skipped:
        lines.append(f"Skipped: {sk}")
    return "\n".join(lines), failed


def cmd_sparams(board, project: ProjectFile, args) -> str:
    import numpy as np

    from fysa.sim.channel import export_sparams, pair_stretches
    from fysa.sim.settings import SimSettings
    ports = []
    for p in args.port:
        d, _, pin = p.rpartition(".")
        if not d:
            raise SystemExit(f"FYSA: --port expects PART.PIN, got {p!r}")
        ports.append((d, pin))
    _attach_copper(board)
    stretches = pair_stretches(board, args.net[0], args.net[1]) if len(args.net) == 2 else []
    f = np.linspace(args.fmax / args.points, args.fmax, args.points)
    net = export_sparams(board, args.net, ports, args.output, freqs=f, stretches=stretches,
                         settings=SimSettings.from_dict(project.sim_settings))
    return f"Wrote {args.output} ({net.n_ports} ports, {len(f)} points to {eng(args.fmax, 'Hz')})"


def run(command: str, board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed, anything flagged)`` for a simulation
    command."""
    if command == "rules":
        return (*cmd_rules(board, project, args), False)
    if command == "noise":
        out, failed = cmd_noise(board, project, args)
        return out, args.save, failed
    if command == "si":
        out, failed = cmd_si(board, project, args)
        return out, args.save, failed
    if command == "channel":
        out, failed = cmd_channel(board, project, args)
        return out, args.save, failed
    if command == "sparams":
        return cmd_sparams(board, project, args), False, False
    raise ValueError(command)


SIM_COMMANDS = ("rules", "noise", "si", "channel", "sparams")
