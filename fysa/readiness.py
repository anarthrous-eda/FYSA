"""What a design still needs before its results mean much: the Checklist.

FYSA runs on a board as it is opened, filling everything the design does
not say with a default. This module lists those defaults as **gaps**: what
is missing or assumed, how much it matters, which analyses it affects and
where to fix it. The viewer shows them on the Checklist tab, ``FYSA gaps``
prints them, and the report lists them.

A gap has a priority:

* ``high``: an analysis has nothing to work on, or its results are not
  meaningful, until this is done;
* ``medium``: results are computed but rest on a default that often
  matters;
* ``low``: a refinement.

Each analysis (impedance, coupling, noise, si, channels, ddr) is **ready** when
it has no open high or medium gap. A gap the user has looked at and
accepts can be dismissed (kept in the project file); it then stops counting.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

HIGH = "high"
MEDIUM = "medium"
LOW = "low"
PRIORITIES = (HIGH, MEDIUM, LOW)

IMPEDANCE = "impedance"
COUPLING = "coupling"
NOISE = "noise"
SI = "si"
CHANNELS = "channels"
DDR = "ddr"
ANALYSES = (IMPEDANCE, COUPLING, NOISE, SI, CHANNELS, DDR)
ANALYSIS_LABEL = {IMPEDANCE: "Impedance", COUPLING: "Coupling", NOISE: "Noise", SI: "Signal Integrity",
                  CHANNELS: "All pairs", DDR: "DDR"}

#: Where to fix a gap: a tab of the main window.
TAB_BOARD = "Board"
TAB_STACKUP = "Stackup"
TAB_SIMULATION = "Simulation"
TAB_IMPEDANCE = "Impedance"
TAB_SETTINGS = "Settings"
TAB_INTERFACES = "Interfaces"


@dataclass(frozen=True)
class Gap:
    id: str
    priority: str
    title: str
    #: What is missing and what FYSA uses instead.
    detail: str
    affects: tuple[str, ...]
    #: Where to set it (a tab) and what to do there.
    tab: str
    action: str
    #: The layers, classes, nets or parts concerned (a few, for display).
    items: tuple[str, ...] = ()
    dismissed: bool = False

    def to_dict(self) -> dict:
        return {"id": self.id, "priority": self.priority, "title": self.title,
                "detail": self.detail, "affects": list(self.affects), "tab": self.tab,
                "action": self.action, "items": list(self.items),
                "dismissed": self.dismissed}


def _few(names: Iterable[str], n: int = 8) -> tuple[str, ...]:
    names = list(dict.fromkeys(names))
    return tuple(names[:n] + ([f"and {len(names) - n} more"] if len(names) > n else []))


def find_gaps(board, project, xnets=None) -> list[Gap]:
    """Every gap of *board* with its *project*, open and dismissed, in
    priority order."""
    from fysa.importers.netclasses import design_classes
    from fysa.signals import SignalRules
    from fysa.sim.models import ModelSet
    from fysa.sim.netcircuit import active_pins
    from fysa.tags import resolve_tags
    from fysa.targets import class_targets, fallback_target, net_targets
    from fysa.xnets import XnetRules, build_extended_nets
    if xnets is None:
        r = project.xnet_rules
        xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                     r.get("min_series_farad", 10e-9)))
    gaps: list[Gap] = []
    st = board.stackup

    # --- stackup -------------------------------------------------------------------
    from fysa.importers.altium.extract import STACK_PLY_COPPER
    from fysa.importers.allegro.extract import stackup_cautions, uses_default_stackup
    from fysa.importers.design_source import ALLEGRO
    typed = {name for name, o in board.stackup_overrides.items() if "thickness_mm" in o}
    default_h = [p.name for p in st.plies if p.kind != STACK_PLY_COPPER and p.name not in typed]
    notes = board.extract.load_notes if board.kind == ALLEGRO else ()
    if board.kind == ALLEGRO and default_h and uses_default_stackup(notes):
        gaps.append(Gap(
            "stackup-thickness", HIGH, "Layer thicknesses not read from the Allegro board",
            "FYSA could not read this Allegro file's stackup, so these layers have a default "
            "thickness (a 1.6 mm board, evenly divided, with 1 oz copper). Impedance and "
            "coupling depend directly on the height over the reference plane.",
            ANALYSES, TAB_STACKUP, "Type each layer's thickness from the fabricator's "
            "stackup.", _few(default_h)))
    cautions = stackup_cautions(notes)
    if cautions:
        gaps.append(Gap(
            "stackup-check", MEDIUM, "Check the stackup read from the Allegro board",
            "FYSA read the layer thicknesses, Dk and Df from the Allegro file, but: "
            + " Also: ".join(cautions),
            ANALYSES, TAB_STACKUP, "Compare the Stackup tab with the fabricator's stackup "
            "drawing and correct what differs."))
    from fysa.importers.design_source import IPC2581
    from fysa.importers.ipc2581.extract import STACKUP_DEFAULT_NOTE
    if board.kind == IPC2581 and default_h and any(
            n.startswith(STACKUP_DEFAULT_NOTE) for n in board.extract.load_notes):
        gaps.append(Gap(
            "stackup-thickness", HIGH, "Layer thicknesses not in the IPC-2581 file",
            "The file has no usable stack-up section (it can be left out when the file is "
            "exported), so these layers have a default thickness (a 1.6 mm board, evenly "
            "divided, with 1 oz copper). Impedance and coupling depend directly on the "
            "height over the reference plane.",
            ANALYSES, TAB_STACKUP, "Type each layer's thickness from the fabricator's "
            "stackup, or export the file again with its stack-up.", _few(default_h)))
    from fysa.importers.design_source import ODBPP
    if board.kind == ODBPP:
        # An ODB++ job may carry its stackup; only the layers it gives no
        # thickness for are asked about (fysa.importers.odbpp.stack).
        from fysa.importers.odbpp.stack import default_thickness_plies
        missing = [n for n in default_thickness_plies(board.extract) if n not in typed]
        if missing:
            gaps.append(Gap(
                "stackup-thickness", HIGH, "Layer thicknesses not in the ODB++ job",
                "The job stores no thickness for these layers (no .layer_dielectric attribute "
                "and no matrix/stackup.xml entry), so they have a default thickness (a 1.6 mm "
                "board, evenly divided). Impedance and coupling depend directly on the height "
                "over the reference plane.",
                ANALYSES, TAB_STACKUP, "Type each layer's thickness from the fabricator's "
                "stackup.", _few(missing)))
    assumed = [p.name for p in st.plies if p.dk_assumed]
    if assumed:
        gaps.append(Gap(
            "stackup-dk", HIGH if len(assumed) >= sum(1 for p in st.plies if p.dk is not None)
            else MEDIUM, "Dielectric constants not in the design",
            "The design stores no Dk for these layers, so a default is used (4.5 for a "
            "dielectric, 3.5 for soldermask). Impedance moves by about half the error in Dk: "
            "a laminate at 3.8 reads 8 % higher than the default says.",
            ANALYSES, TAB_STACKUP, "Type each layer's Dk from the laminate's datasheet or the "
            "fabricator's stackup.", _few(assumed)))
    no_df = [p.name for p in st.plies if p.kind != STACK_PLY_COPPER and p.df is None]
    if no_df:
        gaps.append(Gap(
            "stackup-df", LOW, "Loss tangents not in the design",
            "No Df is stored for these layers; line loss uses 0.02 (standard FR-4). A "
            "low-loss laminate has a quarter of that or less.",
            (NOISE, SI, CHANNELS), TAB_STACKUP, "Type each layer's Df.", _few(no_df)))
    for note in st.notes:
        if "assum" in note.lower() and not assumed:
            gaps.append(Gap("stackup-note", MEDIUM, "Stackup assumption", note, ANALYSES,
                            TAB_STACKUP, "Check the stackup table."))

    # --- signals to analyse ----------------------------------------------------------
    tags = resolve_tags(project.net_tags, xnets)
    rules = SignalRules.from_dict(project.signal_rules)
    aggs = [x for x, t in tags.by_xnet.items() if t == "aggressor"]
    vics = [x for x, t in tags.by_xnet.items() if t == "victim"]
    has_agg_rule = bool(rules.aggressor_classes or rules.aggressor_patterns)
    has_vic_rule = bool(rules.victim_classes or rules.victim_patterns)
    if not aggs and not has_agg_rule:
        gaps.append(Gap(
            "no-aggressors", HIGH, "No aggressors chosen",
            "No signal is tagged as an aggressor and no rule picks any. The coupling scan "
            "then treats every routed signal as a possible aggressor, and the noise and signal integrity "
            "runs have nothing to drive.",
            (COUPLING, NOISE, SI), TAB_BOARD, "Click a fast switching signal and press A, "
            "use Signals > Suggest Aggressors, or set a rule by net class or name on "
            "Simulation > Signals."))
    if not vics and not has_vic_rule:
        gaps.append(Gap(
            "no-victims", HIGH, "No victims chosen",
            "No signal is tagged as a victim and no rule picks any, so there is no "
            "sensitive signal to report noise on.",
            (COUPLING, NOISE), TAB_BOARD, "Click a sensitive signal and press V, or set a "
            "rule by net class or name on Simulation > Signals."))
    if tags.conflicts:
        gaps.append(Gap(
            "tag-conflicts", MEDIUM, "Signals tagged both aggressor and victim",
            "Two nets of one extended net carry different tags; the signal is used as "
            "neither until one is removed.", (COUPLING, NOISE, SI), TAB_BOARD,
            "Select the signal and tag it once.", _few(tags.conflicts)))
    if tags.unknown_nets:
        gaps.append(Gap(
            "tag-unknown", LOW, "Tags on nets the design no longer has",
            "These tags name nets that are not in the design as loaded (renamed, or "
            "another variant).", (COUPLING, NOISE, SI), TAB_BOARD,
            "Signals > Clear All Tags and tag again, or tag the renamed nets.",
            _few(tags.unknown_nets)))

    # --- targets ---------------------------------------------------------------------
    dc = design_classes(board)
    ct = class_targets(board, project)
    nt = net_targets(board, project)
    paired = {n for p in dc.diff_pairs for n in (p.positive, p.negative)}
    fallback = fallback_target(project)
    if not ct and fallback is None:
        gaps.append(Gap(
            "no-targets", HIGH if dc.net_classes or paired else MEDIUM,
            "No target impedances",
            "No net class carries a target impedance, in its name (50Z, 90Z_Diff, "
            "DIFF100) or in the project, so no trace is judged against one.",
            (IMPEDANCE, CHANNELS), TAB_IMPEDANCE, "Set a target per net class under "
            "Class targets, or type a fallback target for every net."))
    else:
        no_target = sorted(n for n in paired if (n not in nt or not nt[n].diff)
                           and n in board.nets)
        if no_target:
            gaps.append(Gap(
                "pairs-without-target", MEDIUM, "Differential pairs with no target",
                "These pair nets are in no class with a target impedance; their channels "
                "are judged against the simulation settings' differential target only.",
                (IMPEDANCE, CHANNELS), TAB_IMPEDANCE, "Give their net class a target under "
                "Class targets.", _few(no_target)))
    guessed = sorted(c for c, t in ct.items() if t.source.startswith("interface keyword"))
    if guessed:
        gaps.append(Gap(
            "targets-from-keywords", MEDIUM, "Targets guessed from class names",
            "These classes have no impedance in their name; the target and interface "
            "profile come from an interface keyword in it (USB, PCIE, LVDS ...). That is an "
            "assumption: confirm it or set the target.",
            (IMPEDANCE, CHANNELS), TAB_IMPEDANCE, "Under Class targets, set each class's "
            "target or profile (which confirms it).",
            _few(f"{c}: {ct[c].describe()}" for c in guessed)))
    no_profile = sorted(c for c, t in ct.items() if t.diff and (
        t.profile is None or t.profile.startswith("diff")))
    if no_profile and dc.diff_pairs:
        gaps.append(Gap(
            "classes-without-profile", LOW, "Pair classes with no interface profile",
            "These classes have a target but no interface (USB, PCIe, LVDS ...), so their "
            "channels run at the simulation settings' data rate and are judged only on an "
            "open eye, skew and impedance.",
            (CHANNELS,), TAB_IMPEDANCE, "Pick a profile for the class under Class targets.",
            _few(no_profile)))
    if not dc.diff_pairs:
        gaps.append(Gap(
            "no-pairs", LOW, "No differential pairs found",
            "The design declares no differential pairs and no nets are named X_P / X_N or "
            "X+ / X-. The Interfaces tab's All pairs page has nothing to run unless "
            "single-ended nets are typed in.", (CHANNELS,), "All pairs",
            "Name single-ended nets on the All pairs page, or declare the pairs in the "
            "design."))

    # --- drivers and receivers ---------------------------------------------------------
    models = ModelSet.from_dict(project.models)
    members = {x.name: x.nets for x in xnets.xnets}
    roles = {(p.designator, p.pin): p.role for p in project.pin_roles}

    def unmodelled(names: list[str]) -> list[str]:
        out = []
        for name in names:
            pins = [dp for n in members.get(name, ()) for dp in active_pins(board, n)]
            if pins and not any(
                    models.part(d) or (d, p) in roles or models.pins.get(f"{d}.{p}")
                    or models.driver_setup(d, p) is not None
                    for d, p in pins):
                out.append(name)
        return out
    plain_aggs = unmodelled(aggs)
    plain_vics = unmodelled(vics)
    if plain_aggs:
        gaps.append(Gap(
            "aggressor-drivers", MEDIUM, "Aggressors on the default driver",
            "No pin of these aggressors has a role, an IBIS model or an override. Each is "
            "driven from a guessed pin by the default driver (40 Ω, 1 ns edges, 3.3 V); a "
            "faster real edge couples more.",
            (NOISE, SI), TAB_SIMULATION, "On Simulation > Drivers and receivers pick each "
            "signal, its driving pin and a driver model. Or click the driving pad on the "
            "board and press Driver, which opens that page.", _few(plain_aggs)))
    if plain_vics:
        gaps.append(Gap(
            "victim-pins", MEDIUM, "Victims with unmodelled pins",
            "No pin of these victims has a role, a model or an override; each active pin "
            "is taken as 1 kΩ to AC ground, and the source and receiver are guessed.",
            (NOISE,), TAB_SIMULATION, "Click the victim's source and receiver pads on the "
            "board and mark them, or set the pins on Simulation > Drivers and receivers.",
            _few(plain_vics)))
    if (aggs or vics) and not (models.pdn or {}):
        gaps.append(Gap(
            "pdn-estimate", LOW, "Supply impedance is estimated",
            "No PDN file from FYPA is attached; each rail's impedance is FYSA's own "
            "plane-pair estimate.", (NOISE,), TAB_SIMULATION,
            "Attach a PDN Touchstone file on Simulation > Parts and power if you have one from "
            "FYPA."))

    # --- memory interfaces (none on a board without strobes) -------------------------
    from fysa.ddr_roles import ddr_gaps
    gaps += ddr_gaps(board, project, xnets)

    # --- variant ---------------------------------------------------------------------
    try:
        from fysa.importers.altium.variants import read_variants
        pv = read_variants(board.path)
        if pv.names and project.variant is None and not pv.current:
            gaps.append(Gap(
                "variant", MEDIUM, "Assembly variant not chosen",
                "The design has assembly variants and none is selected; every part is "
                "taken as fitted, so alternative parts all load their nets.",
                ANALYSES, TAB_SETTINGS, "Pick the variant under Settings > Assembly variant.",
                _few(pv.names)))
    except Exception:  # noqa: BLE001 - a synthetic board has no variants file
        pass

    dismissed = set(project.dismissed_gaps or ())
    order = {p: i for i, p in enumerate(PRIORITIES)}
    out = [Gap(g.id, g.priority, g.title, g.detail, g.affects, g.tab, g.action, g.items,
               g.id in dismissed) for g in gaps]
    out.sort(key=lambda g: (g.dismissed, order[g.priority]))
    return out


def open_gaps(gaps: Iterable[Gap]) -> list[Gap]:
    return [g for g in gaps if not g.dismissed]


def readiness(gaps: Iterable[Gap]) -> dict[str, tuple[bool, int]]:
    """Per analysis: ``(ready, open gap count)``. Ready means no open high
    or medium gap affects it. DDR is listed only when the design has a
    memory interface, which is when some gap (open or dismissed) names it: a
    board without one has nothing to be ready for."""
    gaps = list(gaps)
    has_ddr = any(DDR in g.affects for g in gaps)
    gaps = open_gaps(gaps)
    out = {}
    for a in ANALYSES:
        if a == DDR and not has_ddr:
            continue
        mine = [g for g in gaps if a in g.affects]
        out[a] = (not any(g.priority in (HIGH, MEDIUM) for g in mine), len(mine))
    return out


def summary_text(gaps: Iterable[Gap]) -> str:
    gaps = list(gaps)
    counts = {p: sum(1 for g in open_gaps(gaps) if g.priority == p) for p in PRIORITIES}
    if not any(counts.values()):
        return "Nothing open: every analysis has what it needs."
    return ", ".join(f"{n} {p}" for p, n in counts.items() if n) + " priority open"


def gaps_to_dict(gaps: Iterable[Gap]) -> dict:
    gaps = list(gaps)
    return {"gaps": [g.to_dict() for g in gaps],
            "ready": {a: {"ready": ok, "open": n} for a, (ok, n) in readiness(gaps).items()}}
