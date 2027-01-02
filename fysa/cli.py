"""FYSA command line.

    python FYSA.py summary  DESIGN            nets, layers, stackup, parts
    python FYSA.py stackup  DESIGN            ply-by-ply stack and gaps
    python FYSA.py traces   DESIGN [--net N] [--layer L]
    python FYSA.py xnets    DESIGN [--all] [--max-r OHM] [--min-c F]
    python FYSA.py tags     DESIGN [--suggest] [--accept] [--set NET TAG]
    python FYSA.py impedance DESIGN [--net N] [--layer L]
    python FYSA.py impedance DESIGN --layer L --width W [--gap G]   calculator
    python FYSA.py gaps     DESIGN [--for ANALYSIS] [--json]   what the design still needs
    python FYSA.py path     DESIGN --net N [--net N2]   impedance along a net, and its TDR
    python FYSA.py ddr      DESIGN [--roles] [--json]   memory interface timing
                            (:mod:`fysa.cli_ddr`)
    python FYSA.py i2c      DESIGN [--json]   I2C margins, clock limit and pull-ups
                            (:mod:`fysa.cli_i2c`)
    python FYSA.py pcie     DESIGN [--json]   PCI Express links: loss, skew, highest generation
                            (:mod:`fysa.cli_pcie`)
    python FYSA.py check    DESIGN [--json]   board check: geometry rules on the layout
                            (:mod:`fysa.cli_check`)
    python FYSA.py usb|lvds|mipi DESIGN [--json]   those links: loss, skew, eye, highest speed
    python FYSA.py spi|sd   DESIGN [--json]   those buses: timing, ringing, highest clock
                            (:mod:`fysa.cli_interfaces`)
    python FYSA.py gui      [DESIGN]          the board viewer (or a .whatif file)
    python FYSA.py silab    new|check|run|ibis ...   SI Lab, no board
                            (:mod:`fysa.prelayout.cli`)

The project file beside the design (``<design>.fysa``) supplies the variant,
stackup overrides, extended-net rules and tags; options override it. Only
``tags --accept`` / ``--set`` write it.

``impedance``, ``coupling``, ``noise``, ``si``, ``channel``, ``ddr``, ``i2c``, ``pcie``,
``usb``, ``lvds``, ``mipi``, ``spi``, ``sd``, ``check``, ``gaps`` and ``path`` take ``--json``: the
full result on stdout as one JSON document
(:mod:`fysa.cli_json`), with progress on stderr. With ``--fail-exit`` they
exit with status 1 when something fails or is flagged; a missing design or
bad arguments exit with 2. ``report --json`` without an output file prints the
report's numbers the same way and writes no report.

DESIGN is an Altium .PrjPcb / .PcbDoc, a KiCad .kicad_pcb / .kicad_pro, an
Allegro .brd, an IPC-2581 .xml or an ODB++ job (its folder, or a .tgz /
.tar.gz / .zip of it).
"""
from __future__ import annotations

import argparse
import io
import logging
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path

from fysa.board import NET_GROUND, NET_POWER, NET_SIGNAL, Board, load_board
from fysa.project_file import NET_TAGS, TAG_AGGRESSOR, ProjectFile, load_beside, save_beside
from fysa.safe_paths import OtherComputerError, allow_share
from fysa.stackup import Stackup
from fysa.tags import resolve_tags, suggest_aggressors, tag_xnet
from fysa.xnets import (
    DEFAULT_MAX_SERIES_OHM,
    DEFAULT_MIN_SERIES_FARAD,
    XnetRules,
    build_extended_nets,
)

_DESIGN_HELP = ("Altium .PrjPcb / .PcbDoc, KiCad .kicad_pcb / .kicad_pro, Allegro .brd, "
                "IPC-2581 .xml, or an ODB++ job (folder, .tgz, .tar.gz or .zip)")


def _layer_name(board: Board, layer_id: int) -> str:
    st = board.stackup
    return st.layer(layer_id).name if st.has_layer(layer_id) else str(layer_id)


def _fmt_dk(dk: float | None, assumed: bool) -> str:
    if dk is None:
        return "-"
    return f"{dk:.2f}{'*' if assumed else ''}"


def format_stackup(st: Stackup) -> str:
    lines = ["Copper layers (top to bottom):",
             f"  {'#':>2}  {'Layer':<16} {'Cu mm':>7} {'Below mm':>9} {'Dk':>6}  Notes"]
    for c in st.copper:
        notes = []
        if c.is_plane:
            notes.append(f"plane {c.plane_net or ''}".strip())
        if c.mask is not None:
            notes.append(f"mask {c.mask.thickness_mm:.4f} mm Dk "
                         f"{_fmt_dk(c.mask.dk, c.mask.dk_assumed)}")
        below = (f"{c.below.thickness_mm:9.4f} {_fmt_dk(c.below.dk, c.below.dk_assumed):>6}"
                 if c.below else f"{'-':>9} {'-':>6}")
        lines.append((f"  {c.index + 1:>2}  {c.name:<16} {c.thickness_mm:7.4f} {below}  "
                      + ", ".join(notes)).rstrip())
    lines.append(f"  Board thickness {st.total_thickness_mm:.3f} mm "
                 "(* = Dk assumed, not in the design)")
    for n in st.notes:
        lines.append(f"  Note: {n}")
    return "\n".join(lines)


def format_plies(st: Stackup) -> str:
    lines = [f"  {'Ply':<34} {'Kind':<11} {'z mm':>8} {'t mm':>8} {'Dk':>6} {'Df':>7}"]
    for p in st.plies:
        df = f"{p.df:.4f}" if p.df is not None else "-"
        lines.append(f"  {p.name:<34} {p.kind:<11} {p.z_top_mm:8.4f} {p.thickness_mm:8.4f} "
                     f"{_fmt_dk(p.dk, p.dk_assumed):>6} {df:>7}")
    return "\n".join(lines)


def _shown(text: str) -> str:
    """Text from a design, for the console: a terminal acts on the control
    characters in it, so they are written out."""
    return "".join(c if c in "\n\t" or not (ord(c) < 32 or 127 <= ord(c) < 160)
                   else f"\\x{ord(c):02x}" for c in text)


def cmd_summary(board: Board) -> str:
    x = board.extract
    roles = Counter(board.net_role(n) for n in board.nets)
    prefixes = Counter(c.prefix or "?" for c in board.components)
    routed: dict[int, float] = defaultdict(float)
    routed_nets: set[str] = set()
    for (net, lid), runs in board.traces.items():
        routed[lid] += sum(t.length_mm for t in runs)
        routed_nets.add(net)
    lines = [
        f"Design : {board.path.name} ({board.kind})",
        f"Board  : {len(board.stackup.copper)} copper layers, "
        f"{len(x.pcb_components)} parts, {len(x.vias)} vias",
        f"Nets   : {len(board.nets)} ({roles[NET_SIGNAL]} signal, "
        f"{roles[NET_POWER]} power, {roles[NET_GROUND]} ground); "
        f"{len(routed_nets)} with routed traces",
        "Parts  : " + ", ".join(f"{p} {n}" for p, n in prefixes.most_common()),
        f"Variant: {board.variant.label if board.variant else '-'}"
        + (f" ({len(board.not_fitted)} parts not fitted)" if board.not_fitted else ""),
        "",
        format_stackup(board.stackup),
        "",
        "Routed trace length per layer:",
    ]
    for c in board.stackup.copper:
        if routed.get(c.layer_id):
            lines.append(f"  {c.name:<16} {routed[c.layer_id]:10.1f} mm")
    for note in x.load_notes:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def cmd_traces(board: Board, net: str | None, layer: str | None) -> str:
    lines = [f"  {'Net':<24} {'Layer':<14} {'Runs':>4} {'Length mm':>10}  Widths mm"]
    for (n, lid), runs in sorted(board.traces.items()):
        lname = _layer_name(board, lid)
        if net is not None and n != net:
            continue
        if layer is not None and layer.lower() not in (lname.lower(), str(lid)):
            continue
        widths = sorted({w for t in runs for w in t.widths_mm})
        lines.append(f"  {n:<24} {lname:<14} {len(runs):>4} "
                     f"{sum(t.length_mm for t in runs):10.2f}  "
                     + ", ".join(f"{w:g}" for w in widths))
    if len(lines) == 1:
        lines.append("  (no routed traces match)")
    return "\n".join(lines)


def cmd_xnets(board: Board, show_all: bool, rules: XnetRules) -> str:
    res = build_extended_nets(board, rules)
    shown = [x for x in res.xnets if show_all or x.is_extended]
    lines = [f"{sum(1 for x in res.xnets if x.is_extended)} extended nets "
             f"(of {len(res.xnets)} signal nets / groups)"]
    for x in shown:
        lines.append(f"{x.name}: {' + '.join(x.nets)}")
        for lk in x.links:
            lines.append(f"    series {lk.designator:<8} {lk.value_text or '?':<10} "
                         f"{lk.net_a} - {lk.net_b}")
        for s in x.shunts:
            lines.append(f"    shunt  {s.designator:<8} {s.value_text or '?':<10} "
                         f"{s.net} - {s.to_net} ({s.to_role})")
    if res.rejected:
        lines.append("")
        lines.append("Not taken as series:")
        for r in res.rejected:
            lines.append(f"    {r.designator:<8} {' - '.join(r.nets)}: {r.reason}")
    return "\n".join(lines)


def rules_from(project: ProjectFile, max_r: float | None,
               min_c: float | None) -> XnetRules:
    r = project.xnet_rules
    return XnetRules(
        max_r if max_r is not None else r.get("max_series_ohm", DEFAULT_MAX_SERIES_OHM),
        min_c if min_c is not None else r.get("min_series_farad", DEFAULT_MIN_SERIES_FARAD))


def cmd_tags(board: Board, project: ProjectFile, rules: XnetRules, suggest: bool,
             accept: bool, sets: list[list[str]]) -> tuple[str, bool]:
    """Show, suggest and change tags. Returns the text and whether the
    project changed."""
    res = build_extended_nets(board, rules)
    changed = False
    lines: list[str] = []
    for net, tag in sets:
        tag = tag.lower()
        if tag not in (*NET_TAGS, "none"):
            raise SystemExit(f"FYSA: tag must be one of {', '.join(NET_TAGS)}, none")
        try:
            xname = res.of(net).name
        except KeyError:
            raise SystemExit(f"FYSA: {net} is not a signal net of this design") from None
        tag_xnet(project.net_tags, res, xname, None if tag == "none" else tag)
        changed = True
    tags = resolve_tags(project.net_tags, res)
    sugg = suggest_aggressors(board, res, tags.by_xnet) if (suggest or accept) else []
    if accept:
        for s_ in sugg:
            tag_xnet(project.net_tags, res, s_.xnet, TAG_AGGRESSOR)
        changed = changed or bool(sugg)
        tags = resolve_tags(project.net_tags, res)
    lines.append(f"Aggressors ({len(tags.aggressors)}): " + ", ".join(tags.aggressors))
    lines.append(f"Victims ({len(tags.victims)}): " + ", ".join(tags.victims))
    for x in tags.conflicts:
        lines.append(f"Conflict: {x} is tagged both aggressor and victim; not used")
    for n in tags.unknown_nets:
        lines.append(f"Tag on {n}, which is not a signal net of this design; not used")
    if sugg and not accept:
        lines.append("")
        lines.append(f"Suggested aggressors ({len(sugg)}); --accept to tag them:")
        for s_ in sugg:
            lines.append(f"    {s_.xnet:<24} {s_.reason} ({s_.net})")
    return "\n".join(lines), changed


def _find_layer(board: Board, layer: str) -> int:
    for c in board.stackup.copper:
        if layer.lower() in (c.name.lower(), str(c.layer_id)):
            return c.layer_id
    raise SystemExit(f"FYSA: no copper layer {layer!r} "
                     f"(layers: {', '.join(c.name for c in board.stackup.copper)})")


def cmd_gaps(board: Board, project: ProjectFile, only: str | None,
             as_json: bool) -> tuple[str, bool]:
    """The Checklist: ``(text, something high or medium is open)``."""
    from fysa import readiness as rd
    gaps = rd.find_gaps(board, project)
    if only:
        gaps = [g for g in gaps if only in g.affects]
    ready = rd.readiness(gaps)
    failed = any(not ok for a, (ok, _n) in ready.items() if not only or a == only)
    if as_json:
        from fysa import cli_json
        doc = cli_json.header("gaps", board) | rd.gaps_to_dict(gaps)
        doc["verdict"] = "WARN" if failed else "PASS"
        return cli_json.dumps(doc), failed
    lines = [f"Checklist: {rd.summary_text(gaps)}"]
    for a, (ok, n) in ready.items():
        if only and a != only:
            continue
        lines.append(f"  {rd.ANALYSIS_LABEL[a]:<16} {'ready' if ok else 'not ready'}"
                     + (f" ({n} open)" if n else ""))
    for g in gaps:
        lines.append("")
        lines.append(f"[{'dismissed' if g.dismissed else g.priority}] {g.title}  ({g.id})")
        lines.append(f"    {g.detail}")
        if g.items:
            lines.append("    Items: " + ", ".join(g.items))
        lines.append(f"    Affects: {', '.join(rd.ANALYSIS_LABEL[a] for a in g.affects)}")
        lines.append(f"    Fix on the {g.tab} tab: {g.action}")
    return "\n".join(lines), failed


def cmd_path(board: Board, project: ProjectFile, nets: list[str], rise_ps: float | None,
             as_json: bool) -> str:
    """Impedance along a net (or a pair, two nets) and its TDR."""
    from fysa.sim.tdr import net_path_profile
    for n in nets:
        if n not in board.nets:
            raise SystemExit(f"FYSA: {n} is not a net of this design")
    if len(nets) not in (1, 2):
        raise SystemExit("FYSA: path takes one net, or two for a differential pair")
    from fysa.cli_sim import _attach_copper
    _attach_copper(board)
    p = net_path_profile(board, project, nets, rise_s=rise_ps * 1e-12 if rise_ps else None)
    if p is None:
        raise SystemExit(f"FYSA: {', '.join(nets)} has no active pin or connector to "
                         "start from")
    what = "Zdiff" if p.is_pair else "Z0"
    if as_json:
        from fysa import cli_json
        doc = cli_json.header("path", board)
        doc.update({
            "nets": list(p.nets), "from": p.tx, "to": p.rx, "length_mm": p.length_mm,
            "delay_s": p.delay_s, "reference_ohm": p.z_ref, "rise_s": p.rise_s,
            "sections": [{"kind": s.kind, "layer": s.layer, "width_mm": s.width_mm,
                          "start_mm": s.start_mm, "length_mm": s.length_mm,
                          "impedance_ohm": s.z, "delay_s": s.delay_s} for s in p.sections],
            "tdr": {"time_s": p.tdr_t.tolist(), "impedance_ohm": p.tdr_z.tolist(),
                    "distance_mm": p.tdr_d.tolist()},
            "notes": list(p.notes)})
        return cli_json.dumps(doc)
    lines = [f"{p.name}: {p.tx} to {p.rx}, {p.length_mm:.1f} mm, "
             f"{p.delay_s * 1e12:.0f} ps",
             f"  {'From mm':>8} {'Length mm':>9}  {'Kind':<8} {'Layer':<14} {'Width mm':>8} "
             f"{what + ' ohm':>9}"]
    for s in p.sections:
        lines.append(f"  {s.start_mm:8.2f} {s.length_mm:9.2f}  {s.kind:<8} {s.layer:<14} "
                     f"{s.width_mm:8.4g} {s.z:9.1f}")
    r = p.tdr_range
    if r is not None:
        lines.append(f"TDR ({p.rise_s * 1e12:g} ps edge, {p.z_ref:g} ohm reference): "
                     f"{r[0]:.1f} to {r[1]:.1f} ohm along the path")
    for n in p.notes:
        lines.append(f"Note: {n}")
    return "\n".join(lines)


def cmd_impedance(board: Board, project: ProjectFile | None, net: str | None,
                  layer: str | None, width: float | None, gap: float | None,
                  as_json: bool = False) -> tuple[str, bool]:
    """``(text, a net is outside its target)``."""
    from fysa.impedance import FAIL, evaluate, impedance_rows, net_checks, pair_zdiff
    from fysa.targets import net_targets
    from fysa.solver2d.board_xsec import pair_impedance, trace_impedance
    if width is not None:
        if layer is None:
            raise SystemExit("FYSA: --width needs --layer")
        lid = _find_layer(board, layer)
        z = trace_impedance(board.stackup, lid, width)
        lines = [f"{z.kind} on {_layer_name(board, lid)}, {width:g} mm wide, "
                 f"reference {' / '.join(z.refs)}",
                 f"  Z0 {z.z0:.2f} ohm   eps_eff {z.eps_eff:.3f}   "
                 f"delay {z.delay_ps_per_mm:.3f} ps/mm   "
                 f"C {z.c_pf_per_mm:.4f} pF/mm   L {z.l_nh_per_mm:.4f} nH/mm"]
        if gap is not None:
            q = pair_impedance(board.stackup, lid, width, gap)
            lines.append(f"  pair, {gap:g} mm gap: Zdiff {q.zdiff:.2f} ohm  Zodd {q.z_odd:.2f}  "
                         f"Zeven {q.z_even:.2f}  kL {q.k_l:.4f}  kC {q.k_c:.4f}  "
                         f"NEXT {q.next_coefficient:.4f}")
        lines.append(f"  typical accuracy: {z.accuracy_level} +/-{z.accuracy_pct:g} %")
        return "\n".join(lines), False
    lid = _find_layer(board, layer) if layer is not None else None
    nets = [net] if net is not None else None
    from fysa.cli_sim import _attach_copper
    from fysa.side_copper import side_copper_on
    _attach_copper(board)
    rows = [r for r in impedance_rows(board, nets, sides=side_copper_on(project)) if lid is None or r.layer_id == lid]
    targets = net_targets(board, project)
    diff_nets = {r.net for r in rows if r.net in targets and targets[r.net].diff}
    checks = evaluate(rows, targets, pair_zdiff(board, diff_nets) if diff_nets else None)
    per_net = net_checks(rows, checks)
    failed = any(n.status == FAIL for n in per_net.values())
    if as_json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.impedance_doc(board, rows, checks, per_net)), failed
    lines = [f"  {'Net':<24} {'Layer':<14} {'Width mm':>8} {'Length mm':>9} "
             f"{'Z0 ohm':>7} {'eps_eff':>7} {'Delay ps':>8} {'Target':>10} {'Dev %':>6} "
             f"{'Status':<9} {'+/- %':>5}  Kind / reference"]
    for r, c in zip(rows, checks, strict=True):
        tgt = "-" if c.target is None else f"{c.target.z_ohm:g}{' diff' if c.is_diff else ''}"
        dev = "-" if c.dev_pct is None else f"{c.dev_pct:+.1f}"
        lines.append(f"  {r.net:<24} {r.layer:<14} {r.width_mm:8.4g} {r.length_mm:9.2f} "
                     f"{r.z0:7.2f} {r.eps_eff:7.3f} {r.delay_ps:8.1f} {tgt:>10} {dev:>6} "
                     f"{c.status:<9} {r.accuracy_pct:5.1f}  "
                     f"{r.kind} / {r.references}")
    if len(lines) == 1:
        lines.append("  (no routed traces match)")
    judged = [n for n in per_net.values() if n.status != "UNCHECKED"]
    if judged:
        lines.append(f"{len(judged)} nets with a target, "
                     f"{sum(1 for n in judged if n.status == FAIL)} outside it (more than "
                     "5 % of their length). A differential target compares Zdiff of the "
                     "coupled stretches (twice Z0 where the legs run apart).")
    else:
        lines.append("No target impedances: name a net class 50Z or 90Z_Diff, or set "
                     "targets on the Impedance tab.")
    lines.append("Reference planes are the adjacent copper layers, taken as solid. 'same layer': "
                 "ground copper close beside the trace is counted too, and Z0 is the mean over the "
                 "length. "
                 "+/- % is the solver's typical deviation for that kind of section.")
    return "\n".join(lines), failed


def cmd_coupling(board: Board, project: ProjectFile, rise: float | None, top: int,
                 n_returns: int, as_json: bool = False) -> tuple[str, bool]:
    """``(text, a pair is over the crosstalk limit or a return path has an
    issue)``."""
    from fysa.coupling import ScanSettings
    from fysa.report.model import ReportSettings
    from fysa.scan import run_phase1
    settings = ScanSettings.from_dict(project.viewer_settings.get("coupling_scan"))
    if rise is not None:
        settings.rise_time_ns = rise
    res = run_phase1(board, project, settings=settings,
                     progress=lambda m: print(m, file=sys.stderr))
    sc = res.coupling
    limit = ReportSettings.from_dict(project.report_settings).xtalk_limit_pct
    failed = bool(res.returns) or any(100 * p.score > limit for p in sc.pairs)
    if as_json:
        from fysa import cli_json
        return cli_json.dumps(cli_json.coupling_doc(board, res, limit)), failed
    names = {c.layer_id: c.name for c in board.stackup.copper}
    lines = [f"Aggressors: {len(sc.aggressors)} ({sc.aggressors_from}); victims: "
             f"{len(sc.victims)} ({sc.victims_from}); rise time {settings.rise_time_ns:g} ns",
             f"{len(sc.pairs)} coupled pairs. Crosstalk as % of the aggressor's swing, "
             "both ends of every line taken as matched, stretches summed. A victim that is not "
             "matched can pick up more; the noise command simulates its real ends.",
             f"  {'Aggressor':<18} {'Victim':<20} {'Same mm':>8} {'Broad mm':>8} "
             f"{'Gap mm':>7} {'kC':>6} {'NEXT %':>7} {'FEXT %':>7}  Layers"]
    for p in sc.pairs[:top]:
        lines.append(f"  {p.aggressor:<18} {p.victim:<20} {p.length_same:8.1f} "
                     f"{p.length_broadside:8.1f} {p.min_spacing:7.3f} {p.max_kc:6.3f} "
                     f"{100 * p.next:7.2f} {100 * p.fext:7.2f}  "
                     + ", ".join(names.get(lid, str(lid)) for lid in sorted(p.layers)))
    lines.append("")
    lines.append(f"Return paths of {len(res.checked)} signals: {len(res.returns)} issues")
    for i in res.returns[:n_returns]:
        lines.append(f"  {i.kind:<14} {i.net:<18} {names.get(i.layer_id, i.layer_id)!s:<10} "
                     f"({i.x:.2f}, {i.y:.2f})  {i.detail}")
    return "\n".join(lines), failed


def build_parser() -> argparse.ArgumentParser:
    from fysa import __version__
    p = argparse.ArgumentParser(prog="FYSA", description="FYSA signal-integrity tools")
    p.add_argument("--version", action="version", version=f"FYSA {__version__}")
    p.add_argument("-v", "--verbose", action="store_true", help="Log progress")
    sub = p.add_subparsers(dest="command", required=True)

    def design_cmd(name: str, help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("design", type=Path, help=_DESIGN_HELP)
        sp.add_argument("--clean", action="store_true",
                        help="Ignore the extract cache and read the design again")
        sp.add_argument("--allow-share", action="append", metavar="//SERVER/SHARE",
                        help="A server's share that the design and its setup may name files on")
        sp.add_argument("--variant", default=None,
                        help="Assembly variant to apply (default: the one Altium "
                             "has selected; \"\" for the base design)")
        return sp

    def machine_opts(sp: argparse.ArgumentParser, when: str) -> None:
        sp.add_argument("--json", action="store_true",
                        help="Print the full result as JSON (progress stays on stderr)")
        sp.add_argument("--fail-exit", action="store_true",
                        help=f"Exit with status 1 when {when}")

    from fysa.prelayout.templates import TEMPLATES
    sp = sub.add_parser("gui", help="Open a board or SI Lab workspace")
    source = sp.add_mutually_exclusive_group()
    source.add_argument("design", type=Path, nargs="?", default=None, help=_DESIGN_HELP)
    source.add_argument("--silab", "--whatif", dest="whatif", choices=sorted(TEMPLATES),
                        help="Open a fresh SI Lab topology from a template")
    design_cmd("summary", "Summarise nets, layers, stackup and parts")
    design_cmd("stackup", "Show the ply-by-ply stack and the gap per layer")
    sp = design_cmd("traces", "Routed trace length and widths per net and layer")
    sp.add_argument("--net", help="Only this net")
    sp.add_argument("--layer", help="Only this layer (name or id)")
    sp = design_cmd("xnets", "Extended nets through series parts")
    sp.add_argument("--all", action="store_true",
                    help="Also list signal nets with no series part")
    sp.add_argument("--max-r", type=float, default=None,
                    help="Largest resistor taken as series, ohms (default "
                         f"{DEFAULT_MAX_SERIES_OHM:g}, or the project's)")
    sp.add_argument("--min-c", type=float, default=None,
                    help="Smallest capacitor taken as AC coupling, farads (default "
                         f"{DEFAULT_MIN_SERIES_FARAD:g}, or the project's)")
    sp = design_cmd("impedance", "Trace impedance from the 2D field solver")
    sp.add_argument("--net", help="Only this net")
    sp.add_argument("--layer", help="Only this layer (name or id)")
    sp.add_argument("--width", type=float, help="Calculator: trace width, mm")
    sp.add_argument("--gap", type=float, help="Calculator: pair gap (edge to edge), mm")
    machine_opts(sp, "a net is outside its target impedance")
    sp = design_cmd("coupling", "Coupling scan: aggressor -> victim ranking and return paths")
    sp.add_argument("--rise", type=float, help="Aggressor rise time, ns (default 1)")
    sp.add_argument("--top", type=int, default=25, help="Pairs to list (default 25)")
    sp.add_argument("--returns", type=int, default=25,
                    help="Return-path issues to list (default 25)")
    machine_opts(sp, "a pair is over the crosstalk limit or a return path has an issue")
    sp = design_cmd("gaps", "Checklist: what the design still needs before its results "
                            "mean much")
    sp.add_argument("--for", dest="only", choices=("impedance", "coupling", "noise", "si",
                                                   "channels", "ddr"),
                    help="Only the gaps that affect this analysis")
    machine_opts(sp, "a high or medium priority gap is open")
    sp = design_cmd("path", "Impedance along a net's routed path, and its TDR")
    sp.add_argument("--net", action="append", required=True, metavar="NET",
                    help="The net (repeat with the other leg for a differential pair)")
    sp.add_argument("--rise", type=float, metavar="PS",
                    help="TDR edge, 10-90 %%, ps (default 35)")
    sp.add_argument("--json", action="store_true", help="Print the result as JSON")
    sp = design_cmd("report", "Write a design report (HTML or PDF)")
    sp.add_argument("output", type=Path, nargs="?", default=None,
                    help="Report file; .html or .pdf picks the format. Omit it with --json "
                         "to print only the numbers")
    sp.add_argument("--target", type=float, help="Target impedance, ohms (default: the "
                    "project's, else unchecked)")
    sp.add_argument("--tol", type=float, help="Impedance tolerance, %% (default 10)")
    sp.add_argument("--scope", choices=("signals", "tagged"),
                    help="Impedance rows for all routed signals or only tagged ones")
    sp.add_argument("--detail", choices=("all", "failing"), help="Impedance rows to list")
    sp.add_argument("--author", help="Prepared by")
    sp.add_argument("--revision", help="Design revision")
    sp.add_argument("--json", action="store_true",
                    help="Also write the numbers as JSON. Without an output file, print them "
                         "and write no report")
    sp.add_argument("--noise", action="store_true",
                    help="Include the crosstalk and supply noise simulation")
    sp.add_argument("--si", action="store_true",
                    help="Include reflections, bus timing and via stubs")
    sp.add_argument("--channels", action="store_true",
                    help="Include differential pairs and channels")
    sp.add_argument("--ddr", action="store_true",
                    help="Include the DDR memory interface timing")
    sp.add_argument("--i2c", action="store_true",
                    help="Include the I2C buses: margins, clock limit and pull-ups")
    sp.add_argument("--check", action="store_true",
                    help="Include the board check, its geometry rules on the layout")
    sp.add_argument("--pcie", action="store_true",
                    help="Include the PCIe links: loss, skew and highest generation")
    from fysa.cli_interfaces import COMMANDS
    for name, text in COMMANDS.items():
        sp.add_argument(f"--{name}", action="store_true", help=f"Include the {text}")
    sp.add_argument("--fail-exit", action="store_true",
                    help="Exit with status 1 when the report has a failure")
    sp = design_cmd("tags", "Aggressor / victim tags, and aggressor suggestions")
    sp.add_argument("--suggest", action="store_true",
                    help="List suggested aggressors (SPI, clocks) from net names")
    sp.add_argument("--accept", action="store_true",
                    help="Tag every suggested aggressor, and save")
    sp.add_argument("--set", nargs=2, action="append", default=[],
                    metavar=("NET", "TAG"),
                    help="Tag the extended net containing NET as aggressor, "
                         "victim or none, and save (repeatable)")
    from fysa.cli_sim import add_parsers
    add_parsers(sub, design_cmd)
    from fysa.cli_ddr import add_parser as add_ddr
    add_ddr(design_cmd)
    from fysa.cli_i2c import add_parser as add_i2c
    add_i2c(design_cmd)
    from fysa.cli_pcie import add_parser as add_pcie
    add_pcie(design_cmd)
    from fysa.cli_check import add_parser as add_check
    add_check(design_cmd)
    from fysa.cli_interfaces import add_parsers as add_interfaces
    add_interfaces(design_cmd)
    from fysa.cli_3d import add_parser as add_3d
    add_3d(design_cmd)
    from fysa.prelayout.cli import add_parser as add_whatif
    add_whatif(sub)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None and len(sys.argv) == 1:
        # No arguments (double-click, or Run in the IDE): open the launcher,
        # as FYPA does.
        logging.basicConfig(level=logging.WARNING,
                            format="%(levelname)s %(name)s: %(message)s")
        from fysa import log_buffer
        log_buffer.install()
        from fysa.viewer.app import main as gui_main
        return gui_main(None)
    # Part values and the help text carry characters such as "Ω" that the Windows console code
    # page can't encode: write UTF-8 when redirected, and never fail on one.
    # (pytest's capture replaces stdout with an object that is not a
    # TextIOWrapper; leave that alone.)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    from fysa import log_buffer
    log_buffer.install()
    if args.command == "gui":
        from fysa.viewer.app import main as gui_main
        return gui_main(args.design, template=args.whatif)
    if args.command in ("silab", "whatif"):
        from fysa.prelayout.cli import run as run_whatif
        return run_whatif(args)
    if not args.design.exists():
        print(f"FYSA: design not found: {args.design}", file=sys.stderr)
        return 2
    from fysa.importers.odbpp import odbpp_job_path
    args.design = odbpp_job_path(args.design)    # an ODB++ job's matrix file: its folder
    if args.command == "report" and args.output is None and not args.json:
        print("FYSA: give a report file to write, or --json to print the numbers.",
              file=sys.stderr)
        return 2
    for share in args.allow_share or ():
        allow_share(share.replace("\\", "/").rstrip("/"))
    try:
        project = load_beside(args.design)
    except OtherComputerError as e:
        print(f"FYSA: {e}\nTo use it as it is, add --allow-share {e.share}", file=sys.stderr)
        return 2
    variant = args.variant if args.variant is not None else project.variant
    board = load_board(args.design, read_cache=not args.clean, variant=variant)
    board.set_stackup_overrides(project.stackup_overrides)
    if board.variant is not None and board.variant.note:
        print(f"FYSA: {board.variant.note}", file=sys.stderr)
    failed = False
    if args.command == "summary":
        out = cmd_summary(board)
    elif args.command == "stackup":
        out = format_stackup(board.stackup) + "\n\nPlies (top to bottom):\n" \
            + format_plies(board.stackup)
    elif args.command == "traces":
        out = cmd_traces(board, args.net, args.layer)
    elif args.command == "coupling":
        out, failed = cmd_coupling(board, project, args.rise, args.top, args.returns,
                                   args.json)
    elif args.command == "gaps":
        out, failed = cmd_gaps(board, project, args.only, args.json)
    elif args.command == "path":
        out = cmd_path(board, project, args.net, args.rise, args.json)
    elif args.command == "report":
        from fysa.report import ReportSettings, build_report, report_to_json, write_report
        from fysa.report.model import FAIL
        from fysa.report.model import PAGES
        settings = ReportSettings.from_dict(project.report_settings)
        for key, value in (("z0_target", args.target), ("z0_tol_pct", args.tol),
                           ("scope", args.scope), ("detail", args.detail),
                           ("author", args.author), ("revision", args.revision),
                           ("include_noise", args.noise or None),
                           ("include_si", args.si or None),
                           ("include_channels", args.channels or None),
                           ("include_ddr", args.ddr or None),
                           ("include_i2c", args.i2c or None),
                           ("include_pcie", args.pcie or None),
                           ("include_board_check", args.check or None),
                           *((f"include_{k}", getattr(args, k) or None) for k in PAGES)):
            if value is not None:
                setattr(settings, key, value)
        from fysa.cli_sim import _attach_copper
        _attach_copper(board)
        report = build_report(board, project, settings)
        sev, head, _ = report.verdict()
        if args.output is None:
            # Nothing else may go to stdout: the caller parses it.
            print(report_to_json(report))
        else:
            written = write_report(report, args.output, json_sidecar=args.json)
            print(_shown(f"{sev}: {head}"))
            for path in written:
                print(f"Wrote {path}")
        return 1 if args.fail_exit and sev == FAIL else 0
    elif args.command in ("rules", "noise", "si", "channel", "sparams"):
        from fysa.cli_sim import run as run_sim
        out, changed, failed = run_sim(args.command, board, project, args)
        if changed:
            where = save_beside(project, args.design)
            if getattr(args, "json", False):
                print(f"Saved {where}", file=sys.stderr)
            else:
                out += f"\nSaved {where}"
    elif args.command in ("ddr", "i2c", "pcie", "usb", "lvds", "mipi", "spi", "sd", "check"):
        from fysa.cli_check import cmd_check
        from fysa.cli_ddr import cmd_ddr
        from fysa.cli_i2c import cmd_i2c
        from fysa.cli_interfaces import cmd_interface
        from fysa.cli_pcie import cmd_pcie
        cmd = {"ddr": cmd_ddr, "i2c": cmd_i2c, "pcie": cmd_pcie,
               "check": cmd_check}.get(args.command, cmd_interface)
        out, changed, failed = cmd(board, project, args)
        if changed:
            where = save_beside(project, args.design)
            if args.json:
                print(f"Saved {where}", file=sys.stderr)
            else:
                out += f"\nSaved {where}"
    elif args.command == "solve3d":
        from fysa.cli_3d import cmd_solve3d
        out, failed = cmd_solve3d(board, project, args)
        if failed:
            print(_shown(out), file=sys.stderr)
            return 1
    elif args.command == "impedance":
        out, failed = cmd_impedance(board, project, args.net, args.layer, args.width,
                                    args.gap, args.json)
    elif args.command == "xnets":
        out = cmd_xnets(board, args.all, rules_from(project, args.max_r, args.min_c))
    else:
        out, changed = cmd_tags(board, project, rules_from(project, None, None),
                                args.suggest, args.accept, args.set)
        if changed:
            where = save_beside(project, args.design)
            out += f"\nSaved {where}"
    print(out if getattr(args, "json", False) else _shown(out))
    return 1 if failed and getattr(args, "fail_exit", False) else 0
