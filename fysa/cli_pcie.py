"""The ``pcie`` command: PCI Express links against each generation
(:mod:`fysa.sim.pcie`).

    python FYSA.py pcie DESIGN                      highest generation and what limits it
    python FYSA.py pcie DESIGN --only PCIE          one link, with every check
    python FYSA.py pcie DESIGN --json --fail-exit   for scripts and CI

What the board does not say is typed in, and kept in the project file's
``pcie`` section with ``--save``:

    --want PCIE=4                          the generation the link has to run at
    --board PCIE=system|card|whole         what this board is to the link
    --share PCIE=60                        this board's part of the channel's loss, %
    --role NETP=tx:0                       a pair's role: tx:N, rx:N, clk or none
    --pair NETP,NETN=tx:0                  a pair FYSA did not find
"""
from __future__ import annotations

import sys

from fysa.project_file import ProjectFile


def add_parser(design_cmd) -> None:
    sp = design_cmd("pcie", "PCI Express links: loss, skew, impedance and AC coupling at each "
                            "generation, and the highest one that passes")
    sp.add_argument("--only", metavar="LINK", help="Only this link, with every check listed")
    sp.add_argument("--want", action="append", default=[], metavar="LINK=GEN",
                    help="The generation a link has to run at, 1 to 5 (repeatable)")
    sp.add_argument("--board", action="append", default=[], metavar="LINK=WHAT",
                    help="What this board is to a link: whole, system or card (repeatable)")
    sp.add_argument("--share", action="append", default=[], metavar="LINK=PERCENT",
                    help="This board's part of the whole channel's loss (repeatable)")
    sp.add_argument("--role", action="append", default=[], metavar="NET=ROLE",
                    help="The role of a pair, by its positive net: tx:N, rx:N, clk or none "
                         "(repeatable)")
    sp.add_argument("--pair", action="append", default=[], metavar="P,N=ROLE",
                    help="A pair FYSA did not find, and its role (repeatable)")
    sp.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="Override a simulation setting (SI units; repeatable)")
    sp.add_argument("--save", action="store_true",
                    help="Keep these options (and --set values) in the project")
    sp.add_argument("--json", action="store_true",
                    help="Print the full result as JSON (progress stays on stderr)")
    sp.add_argument("--fail-exit", action="store_true",
                    help="Exit with status 1 when a link is flagged (warning or fail)")


def apply_options(board, project: ProjectFile, args) -> bool:
    """Put the options into ``project.pcie``; whether anything changed."""
    from fysa.cli_ddr import _kv
    from fysa.pcie_links import CARD, SYSTEM, WHOLE, LinkSetup, PcieSetup, role_from_text
    setup = PcieSetup.of(project)
    before = setup.to_dict()

    def link(name: str) -> LinkSetup:
        return setup.links.setdefault(name, LinkSetup())

    def net(name: str) -> str:
        if name not in board.nets:
            raise SystemExit(f"FYSA: no net {name!r} in the design")
        return name
    for text in args.want:
        name, v = _kv(text, "--want")
        if v not in ("1", "2", "3", "4", "5"):
            raise SystemExit(f"FYSA: --want expects a generation, 1 to 5, got {v!r}")
        link(name).want = int(v)
    for text in args.board:
        name, v = _kv(text, "--board")
        if v not in (WHOLE, SYSTEM, CARD):
            raise SystemExit(f"FYSA: --board expects whole, system or card, got {v!r}")
        link(name).board = v
    for text in args.share:
        name, v = _kv(text, "--share")
        try:
            share = float(v.rstrip("%")) / 100
        except ValueError:
            share = 0.0
        if not 0 < share <= 1:
            raise SystemExit(f"FYSA: --share expects a percentage from 1 to 100, got {v!r}")
        link(name).share = share
    for texts, what in ((args.role, "--role"), (args.pair, "--pair")):
        for text in texts:
            nets, v = _kv(text, what)
            role = role_from_text(v)
            if role is None:
                raise SystemExit(f"FYSA: {what} expects tx:N, rx:N, clk or none, got {v!r}")
            p, _, n = (x.strip() for x in nets.partition(","))
            if (what == "--pair") != bool(n):
                raise SystemExit(f"FYSA: {what} expects "
                                 + ("P,N=ROLE" if what == "--pair" else "NET=ROLE")
                                 + f", got {text!r}")
            d = setup.pairs.setdefault(net(p), {})
            d["role"] = role.text
            if n:
                d["n"] = net(n)
    project.pcie = setup.to_dict()
    return project.pcie != before


def result_text(res, every_check: bool = False) -> str:
    from fysa.sim.pcie import ABOUT, BOARDS, GENERATIONS, caps_text, highest_text
    out: list[str] = []
    for r in res.links:
        k = r.link
        out.append(f"Link {k.name}: x{k.width}, {' to '.join(k.ends)}, this board is "
                   f"{BOARDS[k.board]}   {r.verdict}"
                   + (f" at Gen {k.setup.want}" if k.setup.want else ""))
        out.append(f"  Highest generation: {highest_text(r)}")
        out.append(f"  {'Pair':<12}{'mm':>7}{'Skew ps':>9}{'Zdiff ohm':>12}  {'AC coupling':<18}"
                   + "".join(f"{g.label:>8}" for g in GENERATIONS) + "  (loss, dB)")
        for p in r.pairs:
            z = f"{p.zdiff[0]:.0f} to {p.zdiff[1]:.0f}" if p.zdiff else "-"
            out.append(f"  {p.pair.name:<12}{p.length_mm:>7.1f}{p.skew_s * 1e12:>9.2f}{z:>12}  "
                       f"{caps_text(p.pair):<18}"
                       + "".join(f"{p.at(p.il_db, g.nyquist_hz):>8.1f}" for g in GENERATIONS))
        for g in r.gens:
            allowed = "loss allowed not known" if g.allowed_db is None else \
                f"loss allowed {g.allowed_db:.1f} dB, {g.allowed_from}"
            out.append(f"  {g.gen.full:<18}{g.verdict:<10}{allowed}"
                       + (f". {g.limited_by}" if g.limited_by else ""))
        if every_check:
            out.append(f"  Checks at {r.shown.gen.label}:")
            out += [f"    {c.status:<10}{c.where or 'link':<12}{c.name}: {c.value} ({c.limit})"
                    for c in r.shown.checks]
        out.append(f"  Lane to lane skew: {r.lane_skew_s * 1e12:.0f} ps (not judged)")
        out += [f"  Note: {n}" for n in r.notes]
        out.append("")
    if not res.links:
        out.append("No PCIe link found: no pair is named as one (for example PCIE_TX0_P). Give "
                   "a pair its role with --pair NETP,NETN=tx:0.")
    out += res.skipped
    out.append(ABOUT)
    return "\n".join(out)


def cmd_pcie(board, project: ProjectFile, args) -> tuple[str, bool, bool]:
    """``(output, project changed and to be saved, anything flagged)``."""
    from fysa.cli_sim import _attach_copper, _settings, _xnets
    from fysa.sim.pcie import result_doc, run_pcie
    s = _settings(project, args.set, args.save)
    changed = apply_options(board, project, args)
    x = _xnets(board, project)
    _attach_copper(board)
    res = run_pcie(board, project, x, settings=s, only=args.only,
                   progress=lambda m: print(m, file=sys.stderr))
    if args.only and not res.links:
        raise SystemExit(f"FYSA: no PCIe link named {args.only!r}")
    save = args.save and (changed or bool(args.set))
    if args.json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.header("pcie", board) | result_doc(res)), save, res.flagged
    return result_text(res, every_check=bool(args.only)), save, res.flagged
