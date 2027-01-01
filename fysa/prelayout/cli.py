"""``FYSA silab ...`` (or its earlier name, ``whatif``): SI Lab topologies from the command line.

    python FYSA.py silab new  LINK.whatif [--template lvds|split|cmos|multidrop|crosstalk|blank]
    python FYSA.py silab check LINK.whatif
    python FYSA.py silab run  LINK.whatif [--engine live|accurate] [--corner typ|min|max|all]
                               [--set BLOCK.key=VALUE ...] [--csv OUT.csv] [--plot OUT.png]
                               [--mask NAME] [--mask-set NAME=VALUE ...]
    python FYSA.py silab masks
    python FYSA.py silab ibis FILE.ibs [--search TEXT] [--drivers | --receivers]
    python FYSA.py silab from-board DESIGN OUT.whatif (--net NET | --pair POS NEG)
    python FYSA.py gui LINK.whatif                     the schematic editor

``run`` exits with status 1 when a receiver fails a margin, or a supply
rail block its noise limit, so it can gate a script.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fysa.atomic_write import write_text
from fysa.prelayout.topology import CORNERS, ENGINES, EXTENSION, Topology, coerce, spec


def add_parser(sub) -> None:
    w = sub.add_parser("silab", aliases=["whatif"], help="SI Lab: pre-layout SI with no board "
                       "(drivers, lines, receivers; ideal or IBIS)")
    ws = w.add_subparsers(dest="whatif_command", required=True)
    sp = ws.add_parser("new", help="Write a new topology from a template")
    sp.add_argument("file", type=Path, help=f"The {EXTENSION} file to write")
    from fysa.prelayout.templates import TEMPLATES
    sp.add_argument("--template", default="lvds", choices=sorted(TEMPLATES))
    sp.add_argument("--force", action="store_true", help="Overwrite an existing file")
    sp = ws.add_parser("check", help="List what stops a topology simulating")
    sp.add_argument("file", type=Path)
    sp = ws.add_parser("run", help="Simulate a topology and list each receiver's margins")
    sp.add_argument("file", type=Path)
    sp.add_argument("--engine", choices=ENGINES, help="Default: the file's setting")
    sp.add_argument("--corner", choices=(*CORNERS, "all"), help="Default: the file's setting")
    sp.add_argument("--set", action="append", default=[], metavar="BLOCK.key=VALUE",
                    help="Change a block parameter for this run (repeatable); "
                         "--save keeps the changes")
    sp.add_argument("--save", action="store_true", help="Save --set and --mask changes into the file")
    sp.add_argument("--mask", metavar="NAME", help="Hold the eyes to this eye mask (see "
                    "silab masks), or: custom, off. Default: the file's setting")
    sp.add_argument("--mask-set", action="append", default=[], metavar="NAME=VALUE",
                    help="A value of the eye mask (repeatable): mask_x1_ui, mask_x2_ui, "
                         "mask_inner_v, mask_outer_v, mask_centre_v, mask_jitter_ui, mask_shift, "
                         "mask_point (rx_pins, rx_connector, tx_connector)")
    sp.add_argument("--csv", type=Path, help="Write the results table as CSV")
    sp.add_argument("--plot", type=Path, help="Write the receivers' waveforms as an image")
    sp.add_argument("--pdf", type=Path, help="Write a PDF report (schematic, results, "
                    "waveforms, eyes)")
    sp.add_argument("--html", type=Path, help="Write the same report as one HTML file")
    ws.add_parser("masks", help="List the built-in eye masks and where each is from")
    sp = ws.add_parser("from-board", help="A board signal or differential pair as a topology")
    sp.add_argument("design", type=Path, help="Altium .PrjPcb / .PcbDoc, KiCad .kicad_pcb, "
                    "Allegro .brd, IPC-2581 .xml or ODB++ job")
    sp.add_argument("file", type=Path, help=f"The {EXTENSION} file to write")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--net", action="append", help="Named signal. Repeat for additional signals")
    g.add_argument("--pair", nargs=2, metavar=("POS", "NEG"), help="A differential pair")
    sp.add_argument("--aggressors", type=int, default=0, metavar="N",
                    help="Also take the N most strongly coupled signals as "
                         "aggressors on coupled lines (default 0)")
    sp.add_argument("--split-all", action="store_true",
                    help="Keep each source track or arc individually editable")
    sp.add_argument("--pads", action="store_true", default=None,
                    help="Include surface pad widths and open pad stubs")
    sp.add_argument("--force", action="store_true", help="Overwrite an existing file")
    sp = ws.add_parser("ibis", help="List an IBIS file's models (indexes a large file once); "
                       "PWR marks power-aware models ([Composite Current] or ISSO tables)")
    sp.add_argument("file", type=Path)
    sp.add_argument("--search", default="", help="Words the model name, type or pin "
                    "signal names must contain")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--drivers", action="store_true", help="Only models that can drive")
    g.add_argument("--receivers", action="store_true", help="Only input-only models")


def run(args: argparse.Namespace) -> int:
    cmd = args.whatif_command
    if cmd == "new":
        from fysa.prelayout.templates import make
        if args.file.exists() and not args.force:
            print(f"FYSA: {args.file} exists; --force to overwrite", file=sys.stderr)
            return 2
        topo = make(args.template)
        topo.name = args.file.stem if args.template == "blank" else topo.name
        print(f"Wrote {topo.save(args.file)}")
        return 0
    if cmd == "ibis":
        return _ibis(args)
    if cmd == "from-board":
        return _from_board(args)
    if cmd == "masks":
        print(_masks())
        return 0
    if not args.file.exists():
        print(f"FYSA: file not found: {args.file}", file=sys.stderr)
        return 2
    try:
        topo = Topology.load(args.file)
    except ValueError as e:
        print(f"FYSA: {e}", file=sys.stderr)
        return 2
    if cmd == "check":
        probs = topo.problems()
        print("\n".join(probs) if probs else f"{topo.name}: ready to simulate "
              f"({len(topo.blocks)} blocks, {len(topo.wires)} wires)")
        return 1 if probs else 0
    for item in args.set:
        try:
            target, _, value = item.partition("=")
            bid, _, key = target.partition(".")
            b = topo.block(bid)
            b.params[key] = coerce(spec(b.type, key), value)
        except (KeyError, ValueError) as e:
            print(f"FYSA: --set {item}: {e}", file=sys.stderr)
            return 2
    try:
        _set_mask(topo, args.mask, args.mask_set)
    except ValueError as e:
        print(f"FYSA: {e}", file=sys.stderr)
        return 2
    if args.save and (args.set or args.mask or args.mask_set):
        topo.save()
    from fysa.prelayout.run import simulate
    try:
        res = simulate(topo, engine=args.engine, corner=args.corner,
                       progress=lambda m, f: print(f"  {m}", file=sys.stderr) if m else None)
    except ValueError as e:
        print(f"FYSA: {e}", file=sys.stderr)
        return 2
    print(format_result(res))
    if args.csv:
        write_text(args.csv, res.to_csv())
        print(f"Wrote {args.csv}")
    if args.plot:
        plot_result(res, args.plot)
        print(f"Wrote {args.plot}")
    if args.pdf or args.html:
        from fysa.prelayout.report import block_summary, write_html, write_pdf
        png = _schematic_png(topo, {b.id: block_summary(b, res) for b in topo.blocks})
        if args.pdf:
            print(f"Wrote {write_pdf(topo, res, args.pdf, schematic_png=png)}")
        if args.html:
            print(f"Wrote {write_html(topo, res, args.html, schematic_png=png)}")
    failed = any(cr.passed is False for cr in res.cases)
    return 1 if failed else 0


def _set_mask(topo: Topology, mask: str | None, values: list[str]) -> None:
    """``--mask`` and ``--mask-set`` over the file's eye mask."""
    from fysa.sim.eye_mask import CUSTOM, MaskChoice, mask_names
    if not mask and not values:
        return
    d = MaskChoice.from_dict(topo.setting("eye_mask")).to_dict()
    if mask:
        if mask not in mask_names(auto=False):
            raise ValueError(f"no eye mask {mask!r}; silab masks lists them")
        d["eye_mask"] = mask
    for item in values:
        key, _, text = item.partition("=")
        key, text = key.strip(), text.strip()
        if key not in vars(MaskChoice()) or key == "eye_mask":
            raise ValueError(f"--mask-set {item}: no such value")
        value = text.lower() in ("1", "true", "yes", "on") if key == "mask_shift" else text
        d[key] = value
        kept = getattr(MaskChoice.from_dict(d), key)
        if str(kept) != text and key in ("mask_point", "mask_centre_v"):
            raise ValueError(f"--mask-set {item}: not a value it can take")
        if key not in ("mask_point", "mask_centre_v", "mask_shift"):
            try:
                float(text)
            except ValueError:
                raise ValueError(f"--mask-set {item}: not a number") from None
    choice = MaskChoice.from_dict(d)
    m = choice.mask()
    if choice.eye_mask == CUSTOM and m is not None and m.problem():
        raise ValueError(m.problem())
    topo.settings["eye_mask"] = choice.to_dict()


def _masks() -> str:
    from fysa.sim.eye_mask import builtin_masks
    out = []
    for m in builtin_masks().values():
        outer = f", outer ±{m.outer_v * 1e3:g} mV" if m.outer_v else ""
        out.append(f"{m.id}: {m.label}, {m.shape}\n    from {m.x1_ui:g} UI, full height from "
                   f"{m.x2_ui:g} UI, inner ±{m.inner_v * 1e3:g} mV{outer}\n    {m.source()}")
        if m.needs:
            out.append(f"    Drawn, not judged here: it is judged only {m.needs}.")
    return "\n".join(out)


def format_result(res) -> str:
    lines = [f"{res.name}: {len(res.cases)} run(s), {res.engine} engine, "
             f"{res.kind} stimulus, {res.elapsed_s:.2f} s"]
    for cr in res.cases:
        for bid, s in cr.lines.items():
            line = f"  {bid}: {s}"
            if line not in lines:
                lines.append(line)
    cols = ("Case", "Receiver", "Result", "Worst margin mV", "Eye height mV", "Eye width UI",
            "Overshoot mV", "Flight ps")
    if res.masks():
        cols += ("Eye mask",)
    if res.nets:
        cols = (*cols[:2], "Net", *cols[2:])
    rail_rows = [r for r in res.rows() if "Rail noise mV" in r]
    rows = [r for r in res.rows() if "Rail noise mV" not in r]
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols} \
        if rows else {c: len(c) for c in cols}
    lines.append("  " + "  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        lines.append("  " + "  ".join(str(r.get(c, "")).ljust(widths[c]) for c in cols))
    for r in rail_rows:
        line = (f"  {r['Receiver']}, {r['Case']}: supply droop {r['Supply droop mV']} mV, "
                f"ground bounce {r['Ground bounce mV']} mV")
        if r["Rail limit mV"]:
            line += f", limit {r['Rail limit mV']} mV: {r['Result']}"
        if r["Quiet output noise p-p mV"]:
            line += f"; quiet outputs p-p mV: {r['Quiet output noise p-p mV']}"
        if r["Edge delay vs ideal rails ps"]:
            line += f"; edges later than with ideal rails, ps: {r['Edge delay vs ideal rails ps']}"
        if r["Notes"]:
            line += f"; {r['Notes']}"
        lines.append(line)
    from fysa.prelayout.report import mask_lines
    lines += [f"Mask: {line}" for line in mask_lines(res)]
    for n in res.notes:
        lines.append(f"Note: {n}")
    return "\n".join(lines)


def plot_result(res, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from fysa.plot_style import print_style
    fig = Figure(figsize=(9, 5), layout="constrained")
    ax = fig.add_subplot(1, 1, 1)
    for cr in res.cases:
        if cr.error:
            continue
        for m in cr.metrics:
            probe = cr.probes.get(f"{m.block}.die") or cr.probes.get(f"{m.block}.in")
            if probe is None:
                continue
            ax.plot(cr.t * 1e9, probe.v, lw=0.9,
                    label=f"{m.block} {'Vdiff' if probe.diff else 'V'} - {cr.case.label}")
    ax.set_xlabel("Time (ns)")
    ax.set_ylabel("V")
    ax.set_title(res.name)
    print_style(ax)
    fig.savefig(path, dpi=130, bbox_inches="tight")


def _schematic_png(topo: Topology, summaries: dict[str, str]) -> bytes | None:
    """The schematic as a PNG, drawn by Qt without a window (None when Qt
    can't start here)."""
    import os
    try:
        if sys.platform != "win32" and not os.environ.get("DISPLAY")                 and not os.environ.get("WAYLAND_DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        _app = QApplication.instance() or QApplication([])
        from fysa.viewer.fypa_copies.theme import apply_app_theme
        if isinstance(_app, QApplication):
            apply_app_theme(_app, "light")
        from fysa.viewer.prelayout.schematic import render_png
        return render_png(topo, summaries)
    except Exception as e:  # noqa: BLE001 - the report goes out without it
        print(f"FYSA: schematic not drawn ({e})", file=sys.stderr)
        return None


def _from_board(args) -> int:
    from fysa.board import load_board
    from fysa.cli_sim import _attach_copper
    from fysa.prelayout.from_board import topology_from_selection
    from fysa.project_file import load_beside
    if args.file.exists() and not args.force:
        print(f"FYSA: {args.file} exists; --force to overwrite", file=sys.stderr)
        return 2
    if not args.design.exists():
        print(f"FYSA: design not found: {args.design}", file=sys.stderr)
        return 2
    project = load_beside(args.design)
    board = load_board(args.design, variant=project.variant)
    board.set_stackup_overrides(project.stackup_overrides)
    _attach_copper(board)
    try:
        pairs = [(args.pair[0], args.pair[1])] if args.pair else []
        topo = topology_from_selection(board, project, args.pair or args.net, pairs=pairs,
                                       aggressors=args.aggressors, split_all=args.split_all,
                                       pads=args.pads)
        topo.keep_board_reference(board.routing_key)
    except (ValueError, KeyError) as e:
        print(f"FYSA: {str(e).strip(chr(39))}", file=sys.stderr)
        return 2
    print(f"Wrote {topo.save(args.file)}: {len(topo.blocks)} blocks, {len(topo.wires)} wires")
    for line in topo.notes.splitlines()[1:]:
        print(f"Note: {line}")
    return 0


def _ibis(args) -> int:
    from fysa.sim.ibis_index import open_library
    if not args.file.exists():
        print(f"FYSA: file not found: {args.file}", file=sys.stderr)
        return 2
    lib = open_library(args.file, progress=lambda m: print(m, file=sys.stderr))
    can = True if args.drivers else (False if args.receivers else None)
    found = lib.search(args.search, can_drive=can)
    print(f"{lib.file_name}: IBIS {lib.version}, {len(lib.summaries)} models, "
          f"components {', '.join(lib.components) or '-'}; {len(found)} shown")
    print(f"  {'Model':<34} {'Type':<12} {'V':>5} {'C_comp':>8} {'V-t':>4}  AMI  PWR  Pins")
    for s in found:
        c = f"{s.c_comp_f * 1e12:.2f}p" if s.c_comp_f else "-"
        v = f"{s.v_range:g}" if s.v_range else "-"
        vt = f"{s.n_rising}/{s.n_falling}" if s.n_rising or s.n_falling else \
            ("ramp" if s.has_ramp else "-")
        sig = ", ".join(s.signals[:3]) + (" ..." if len(s.signals) > 3 else "")
        print(f"  {s.name:<34} {s.model_type:<12} {v:>5} {c:>8} {vt:>4}  "
              f"{'yes' if s.ami else '   '}  {'yes' if s.power_aware else '   '}  {sig}")
    return 0
