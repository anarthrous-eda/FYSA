"""Nets, their parts and their pins as a circuit (:class:`fysa.sim.circuit.Circuit`).

:func:`build_net_circuit` takes the **distributed** nets (their routing
becomes transmission lines, :mod:`fysa.sim.netgraph`) and adds everything
attached:

* **Line sections** get Z0 and delay from the 2D field solver for their
  layer, width and any ground copper beside them
  (:func:`fysa.solver2d.board_xsec.trace_impedance`), and, with losses on,
  skin-effect and rough-copper resistance and wideband dielectric loss
  (:mod:`fysa.sim.loss`), both from the same field solution. A single trace on an outer layer
  also gets microstrip dispersion (:mod:`fysa.sim.dispersion`, setting
  *Microstrip dispersion*). Coupled sections are two-line MTLs built from
  each line's own Z0 and the stretch's kL and kC, without dispersion.
* **Plane gaps** (setting *Model plane gaps*): a crossing of a slot, void
  or split in the reference plane is its series impedance
  (:mod:`fysa.sim.planegap`) between the two halves of the trace.
* **Passive parts** come from their values (R; C with ESR and ESL; L; a
  ferrite bead's ``600R@100MHz`` as an inductor in parallel with its
  resistance). A part leading to a net that is not distributed brings that
  net in as a **lumped** node, followed for ``depth`` parts: a victim's
  series resistor and the filter capacitor and converter input behind it
  are in the circuit even though only the victim's own copper is a line.
  Supplies and grounds are AC ground.
* **Active pins** get a linear model (:mod:`fysa.sim.models`): a driver a
  Thevenin source, everything else a resistance and/or capacitance to AC
  ground.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from fysa.sim import loss as lossmod
from fysa.sim.circuit import GROUND, Circuit, coupled_lc, coupled_lc_n
from fysa.sim.discontinuity import Extras, Section, extras_of
from fysa.sim.dispersion import DISPERSION_NOTE, Microstrip, add_dispersion
from fysa.sim.models import DRIVER, PASSIVE, ModelSet, PinModel, part_kind
from fysa.sim.netgraph import CoupledPiece, NetGraph, ViaOptions, build_graph
from fysa.sim.viafields import add_barrels
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import Sides, layer_df, pair_loss, trace_impedance
from fysa.xnets import part_value, two_terminal_elements

log = logging.getLogger(__name__)

C0 = 299_792_458.0
#: Parasitics of signal passives (mounted).
CAP_ESR_OHM = 0.01
CAP_ESL_H = 0.5e-9
IND_DCR_OHM = 0.05
_BEAD_RE = re.compile(r"^\s*([\d.]+\s*[kKmM]?)\s*(?:R|Ω|ohm)?\s*@\s*([\d.]+\s*[kKMG]?)\s*Hz",
                      re.IGNORECASE)


@dataclass
class NetCircuit:
    circuit: Circuit
    graph: NetGraph
    pin_nodes: dict[tuple[str, str], str]
    pin_models: dict[tuple[str, str], PinModel]
    sources: dict[str, tuple[str, str]]          # source name -> (designator, pin)
    lumped_nets: dict[str, int]                   # net -> depth
    passives: list[tuple[str, str, str, str, str, str]]  # label, kind, node a/b, net a/b
    notes: list[str] = field(default_factory=list)

    def node_of_pin(self, designator: str, pin: str) -> str | None:
        return self.pin_nodes.get((designator, pin))


def _layer_loss_params(st, layer_id: int) -> tuple[float, float, float]:
    """``(thickness_m, h_m, df)`` of a layer: copper thickness, height to
    the nearer plane, and the thickness-weighted Df of the dielectric
    around it."""
    c = st.layer(layer_id)
    h = min((g.thickness_mm for g in (c.above, c.below) if g is not None), default=0.1)
    return c.thickness_mm * 1e-3, h * 1e-3, layer_df(st, layer_id)


def _far_plane_m(st, layer_id: int) -> float | None:
    """The distance to the farther plane of a layer between two (m); None on
    an outer layer."""
    c = st.layer(layer_id)
    if c.above is None or c.below is None:
        return None
    return max(c.above.thickness_mm, c.below.thickness_mm) * 1e-3


def _roughness(s: SimSettings) -> lossmod.Hammerstad | None:
    return lossmod.Hammerstad(s.roughness_um * 1e-6) if s.roughness_um > 0 else None


def _loss_fns(st, layer_id: int, width_mm: float, c_per_m: float, eps_eff: float,
              s: SimSettings, sides: Sides | None = None):
    """A trace's losses, both from its solved cross-section: the dielectric's
    share of the field, and Wheeler's rule for the copper."""
    ti = trace_impedance(st, layer_id, width_mm, sides)
    t_m, h_m, _df = _layer_loss_params(st, layer_id)
    df, per_rs = ti.tan_eff, ti.rac_per_rs
    rough = _roughness(s)
    w_m = width_mm * 1e-3
    h2_m = _far_plane_m(st, layer_id)

    def r(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(f, 1.0)
        rac = lossmod.ac_resistance(fr, w_m, t_m, roughness=rough, h_m=h_m, h2_m=h2_m,
                                    per_rs=per_rs)
        rr = np.hypot(lossmod.dc_resistance(w_m, t_m), rac)
        li = lossmod.internal_inductance(fr, rac)
        return rr + 1j * 2 * np.pi * fr * li

    def g(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(f, 1.0)
        gg, cc = lossmod.dielectric_conductance_ds(fr, c_per_m, eps_eff, df)
        return gg + 1j * 2 * np.pi * fr * (cc - c_per_m)
    return r, g


def microstrip_of(st, layer_id: int, width_mm: float, eps_eff: float) -> Microstrip | None:
    """The bare-microstrip equivalent of a trace on an outer layer, for its
    dispersion (:mod:`fysa.sim.dispersion`); None on an inner layer. A
    soldermask counts through *eps_eff* only."""
    c = st.layer(layer_id)
    if c.above is not None and c.below is not None:
        return None
    gap = c.below or c.above
    if gap is None or gap.thickness_mm <= 0 or not gap.dk:
        return None
    return Microstrip(width_mm * 1e-3, gap.thickness_mm * 1e-3, gap.dk, eps_eff)


def line_fns(st, layer_id: int, width_mm: float, l_per_m: float, c_per_m: float,
             eps_eff: float, s: SimSettings, losses: bool = True, sides: Sides | None = None):
    """``(r_fn, g_fn)`` of a single trace: its losses, and on an outer layer
    its dispersion. Either is None where there is nothing to add. With ground
    copper beside it (*sides*) a trace is part coplanar line, which the
    microstrip dispersion formula does not cover: it gets none."""
    rf = gf = None
    if losses:
        rf, gf = _loss_fns(st, layer_id, width_mm, c_per_m, eps_eff, s, sides)
    if s.dispersion and sides is None:
        m = microstrip_of(st, layer_id, width_mm, eps_eff)
        if m is not None:
            rf, gf = add_dispersion(m, l_per_m, c_per_m, rf, gf)
    return rf, gf


def pair_fns(st, p: CoupledPiece, C: np.ndarray, imp, s: SimSettings):
    """``(r_fn, g_fn)`` of two coupled traces. Side by side, of one width and
    with a known gap, both matrices come from the pair's own field solution.
    Otherwise each trace has the resistance it has alone, and the two share
    their mean loss tangent."""
    if (p.layers[0] == p.layers[1] and p.spacing_mm > 0
            and abs(p.widths_mm[0] - p.widths_mm[1]) < 1e-4):
        # A 2 % step in the gap: far finer than the result needs, and few solves.
        gap = float(f"{math.exp(round(math.log(p.spacing_mm) / 0.02) * 0.02):.4g}")
        q = pair_loss(st, p.layers[0], p.widths_mm[0], gap)
        per_rs, g_per_omega = q.rac_per_rs, q.g_per_omega
        if per_rs is not None:
            t_m = _layer_loss_params(st, p.layers[0])[0]
            w_m = [w * 1e-3 for w in p.widths_mm]
            rough = _roughness(s)
            return (lambda f: lossmod.series_impedance(np.maximum(f, 1.0), w_m, t_m, per_rs,
                                                       rough),
                    lambda f: lossmod.dielectric_admittance(np.maximum(f, 1.0), g_per_omega))
    return bundle_fns(st, p, C, imp, s)


def bundle_fns(st, p, C: np.ndarray, imp, s: SimSettings):
    """``(r_fn, g_fn)`` of N coupled traces from each one's own loss."""
    q = [imp(lid, w) for lid, w in zip(p.layers, p.widths_mm, strict=True)]
    fns = [_loss_fns(st, lid, w, c, ee, s)[0]
           for lid, w, (_z, ee, c) in zip(p.layers, p.widths_mm, q, strict=True)]
    tan = float(np.mean([trace_impedance(st, lid, w).tan_eff
                         for lid, w in zip(p.layers, p.widths_mm, strict=True)]))

    def r(f):
        out = np.zeros((len(f), len(fns), len(fns)), complex)
        for i, fn in enumerate(fns):
            out[:, i, i] = fn(f)
        return out
    return r, lambda f: lossmod.dielectric_admittance(np.maximum(f, 1.0), tan * C)


def dispersion_notes(st, g: NetGraph, s: SimSettings, eps_eff) -> list[str]:
    """What dispersion leaves out on these nets, where it would matter:
    coupled sections (the formula is for a single trace), and traces outside
    the published range. *eps_eff* gives a (layer, width)'s static value."""
    if not s.dispersion:
        return []
    f = np.array([s.knee_hz()])

    def matters(lid: int, w: float) -> Microstrip | None:
        m = microstrip_of(st, lid, w, eps_eff(lid, w))
        return m if m is not None and m.eps_ratio(f)[0] - 1.0 > DISPERSION_NOTE else None

    notes: list[str] = []
    length: dict[tuple[str, ...], float] = {}
    worst: dict[tuple[str, ...], float] = {}
    for p in [*g.coupled, *g.bundles]:
        for lid, w in zip(p.layers, p.widths_mm, strict=True):
            if (m := matters(lid, w)) is not None:
                key = tuple(p.nets)
                length[key] = length.get(key, 0.0) + p.length_mm
                worst[key] = max(worst.get(key, 0.0), float(m.eps_ratio(f)[0]) - 1.0)
                break
    for key, mm in length.items():
        notes.append(f"Coupled {'/'.join(key)}: {mm:.1f} mm on an outer layer is solved without "
                     f"microstrip dispersion (a single trace there would have an effective Dk "
                     f"{100 * worst[key]:.0f} % higher at {f[0] / 1e9:.3g} GHz).")
    seen = set()
    for q in g.lines:
        if q.sides_mm is not None:
            continue
        if (q.layer_id, round(q.width_mm, 4)) in seen:
            continue
        seen.add((q.layer_id, round(q.width_mm, 4)))
        m = matters(q.layer_id, q.width_mm)
        if m is None:
            continue
        if why := m.outside(float(f[0])):
            notes.append(f"{q.net}, {q.width_mm:g} mm trace: microstrip dispersion is outside its "
                         f"formula's published range ({why}).")
    return notes


def _bead(text: str) -> tuple[float, float] | None:
    """``(impedance ohm, at Hz)`` of a ferrite bead's value, e.g. 600R@100MHz."""
    m = _BEAD_RE.match(text or "")
    if not m:
        return None
    from fysa.units import parse_si_value
    try:
        return parse_si_value(m.group(1)), parse_si_value(m.group(2))
    except ValueError:
        return None


def build_net_circuit(board, nets: Iterable[str], *, stretches: Sequence = (),
                      roles: Mapping[tuple[str, str], str] | None = None,
                      drivers: Mapping[tuple[str, str], str] | None = None,
                      settings: SimSettings | None = None, models: ModelSet | None = None,
                      depth: int = 2, losses: bool | None = None,
                      include_pins: bool = True, agg_stretches: Sequence = (),
                      bundle: bool = False, port_nodes: Iterable[str] = (),
                      leave_out: Collection[str] = ()) -> NetCircuit:
    """The circuit of *nets* (distributed) and what hangs off them.
    *roles* gives pins a role (``driver``/``receiver``); *drivers* maps
    driver pins to the source name they get (a driver pin not in *drivers*
    is a quiet driver: its output resistance only). With
    ``include_pins=False`` active pins get no model (for S-parameter
    extraction of the bare interconnect). *port_nodes* are ends of the copper
    that a port is put on: they are not open. Parts in *leave_out* are treated
    as not fitted."""
    s = settings or SimSettings()
    mset = models or ModelSet()
    roles = dict(roles or {})
    drivers = dict(drivers or {})
    use_loss = s.losses if losses is None else losses
    nets = list(dict.fromkeys(nets))
    st = board.stackup
    g = build_graph(board, nets, stretches, agg_stretches=agg_stretches, bundle=bundle,
                    pads=s.pads, via_options=ViaOptions.from_settings(s), gaps=s.plane_gaps,
                    cap_esr_ohm=s.cap_esr_ohm, cap_esl_h=s.cap_esl_h, sides=s.side_copper)
    c = Circuit()
    notes = list(g.notes)

    # Results of 3D solves stand in for their vias and plane crossings (first,
    # because that may give the traces at a via nodes of their own).
    in_3d: set[int] = set()
    gaps_3d: set[int] = set()
    if s.use_3d and (g.vias or g.gaps):
        from fysa.solver3d.block import y_function
        from fysa.solver3d.store import place_results
        placed, stale = place_results(board, g, s)
        notes += stale
        for q in placed:
            r = q.result
            c.add_block(q.nodes, y_function(r.freqs_hz, r.s, r.port_nets, r.z_ref, q.ports),
                        label=f"3D: {r.title}")
            in_3d.update(q.vias)
            if q.gap is not None:
                gaps_3d.add(q.gap)
            notes.append(f"{r.title}: solved in 3D (to {r.freqs_hz[-1] / 1e9:.0f} GHz).")

    imp_cache: dict[tuple, tuple[float, float, float]] = {}

    def imp(layer: int, width: float, sides: Sides | None = None) -> tuple[float, float, float]:
        key = (layer, round(width, 4), sides)
        if key not in imp_cache:
            ti = trace_impedance(st, layer, key[1], sides)
            imp_cache[key] = (ti.z0, ti.eps_eff, ti.c_pf_per_mm * 1e-9)
        return imp_cache[key]

    more = Extras()
    if s.steps:
        def section(layer: int, width: float) -> Section | None:
            _z0, ee, cpm = imp(layer, width)
            m = microstrip_of(st, layer, width, ee)
            return Section(m.height_m, m.dk, ee, cpm) if m is not None else None
        more = extras_of(g, section, port_nodes)
    for node, farad in more.caps:
        c.add_c(node, GROUND, farad)
    for na, nb, henry in more.coils:
        c.add_l(na, nb, henry)

    for p in [*g.lines, *g.pad_stubs]:
        z0, ee, cpm = imp(p.layer_id, p.width_mm, p.sides_mm)
        lpm = z0 * z0 * cpm
        rf, gf = line_fns(st, p.layer_id, p.width_mm, lpm, cpm, ee, s, use_loss, p.sides_mm)
        na, nb = more.ends(p)
        c.add_mtl([na], [nb], np.array([[lpm]]), np.array([[cpm]]), p.length_mm * 1e-3,
                  r_per_m=rf, g_per_m=gf, label=f"{p.net} L{p.layer_id}")
    for p in g.coupled:
        (za, ea, _), (zv, ev, _) = (imp(lid, w) for lid, w in
                                    zip(p.layers, p.widths_mm, strict=True))
        L, C = coupled_lc([za, zv], [ea, ev], p.k_l, p.k_c)
        rf, gf = pair_fns(st, p, C, imp, s) if use_loss else (None, None)
        c.add_mtl(list(p.near), list(p.far), L, C, p.length_mm * 1e-3, r_per_m=rf,
                  g_per_m=gf, label=f"coupled {p.nets[0]}/{p.nets[1]}")
    for p in g.bundles:
        params = [imp(lid, w) for lid, w in zip(p.layers, p.widths_mm, strict=True)]
        L, C, scale = coupled_lc_n([q[0] for q in params], [q[1] for q in params],
                                   np.array(p.k_l), np.array(p.k_c))
        if scale < 1.0:
            notes.append(f"Coupled bundle {'/'.join(p.nets)}: the pairwise coupling was "
                         f"scaled by {scale:.2f} to make a physical set.")
        rf, gf = bundle_fns(st, p, C, imp, s) if use_loss else (None, None)
        c.add_mtl(list(p.near), list(p.far), L, C, p.length_mm * 1e-3, r_per_m=rf,
                  g_per_m=gf, label=f"bundle {'/'.join(p.nets)}")
    add_barrels(c, [p for p in g.barrels if p.via not in in_3d])
    for pc in g.pad_caps:                      # each via pad, at its layer of the barrel
        if pc.via in in_3d:
            continue
        c.add_c(pc.node, GROUND, pc.c_pf * 1e-12)
    from fysa.return_path import add_crossings
    crossings = [p for k, p in enumerate(g.gaps) if k not in gaps_3d]
    notes += add_crossings(c, crossings, lambda lid, w: imp(lid, w)[2])
    for p in crossings:
        notes.append(f"{p.net} at ({p.x:.2f}, {p.y:.2f}) crosses "
                     f"{'a split' if p.geometry.is_open else 'an opening'} in its reference "
                     f"plane: {p.model.describe(imp(p.layer_id, p.width_mm)[0])}.")

    notes += dispersion_notes(st, g, s, lambda lid, w: imp(lid, w)[1])

    # --- parts --------------------------------------------------------------------
    pin_nodes: dict[tuple[str, str], str] = dict(g.pins)
    lumped: dict[str, int] = {}
    distributed = set(nets)

    def net_node(net: str, d: int) -> str | None:
        """The node of a non-distributed net, bringing it in at depth *d*."""
        role = board.net_role(net)
        if role in ("ground", "power"):
            return GROUND
        if d > depth:
            return None
        if net not in lumped or lumped[net] > d:
            lumped[net] = min(d, lumped.get(net, d))
        return f"net:{net}"

    def node_for(comp, pin_des: str, net: str, d: int) -> str | None:
        if not net:
            return None
        if net in distributed:
            return pin_nodes.get((comp.designator, pin_des)) or pin_nodes.setdefault(
                (comp.designator, pin_des), f"{comp.designator}.{pin_des}")
        return net_node(net, d)

    pin_models: dict[tuple[str, str], PinModel] = {}
    sources: dict[str, tuple[str, str]] = {}
    passives: list[tuple[str, str, str, str, str, str]] = []
    done: set[str] = set()
    done_pins: set[tuple[str, str]] = set()
    level = dict.fromkeys(nets, 0)
    frontier = list(nets)
    comps_by_net: dict[str, list] = {}
    for comp in board.components:
        if not comp.fitted or comp.designator in leave_out:
            continue
        for net in comp.nets:
            comps_by_net.setdefault(net, []).append(comp)

    while frontier:
        nxt: list[str] = []
        for net in frontier:
            d = level[net]
            for comp in comps_by_net.get(net, ()):
                if comp.designator in done:
                    continue
                kind = part_kind(comp.designator)
                if kind == "ignored":
                    continue
                if kind == PASSIVE:
                    elems, why = two_terminal_elements(comp)
                    if not elems:
                        if why:
                            notes.append(f"{comp.designator}: {why}; left out.")
                        continue
                    # A passive on a net at the depth limit is kept only when
                    # it closes to a node already in the circuit.
                    if d >= depth and any(
                            (na not in distributed and na not in lumped and board.net_role(na)
                             == "signal") or (nb not in distributed and nb not in lumped
                                              and board.net_role(nb) == "signal")
                            for _, na, nb in elems):
                        continue
                    done.add(comp.designator)
                    val = part_value(comp)
                    for label, na, nb in elems:
                        pa = _pin_for_net(comp, na, label, 0)
                        pb = _pin_for_net(comp, nb, label, 1)
                        a = node_for(comp, pa, na, d + 1)
                        b = node_for(comp, pb, nb, d + 1)
                        if a is None or b is None or a == b:
                            continue
                        _add_passive(c, comp, label, a, b, val, notes)
                        passives.append((label, comp.prefix, a, b, na, nb))
                        for other in (na, nb):
                            if other not in level and other in lumped:
                                level[other] = lumped[other]
                                nxt.append(other)
                    continue
                for p in comp.pins:
                    if p.net != net or (comp.designator, p.designator) in done_pins:
                        continue
                    done_pins.add((comp.designator, p.designator))
                    node = node_for(comp, p.designator, p.net, d)
                    if node is None or node == GROUND:
                        continue
                    pin_nodes.setdefault((comp.designator, p.designator), node)
                    if not include_pins:
                        continue
                    key = (comp.designator, p.designator)
                    role = roles.get(key, "receiver" if kind == "connector" else "")
                    m = mset.pin_model(comp.designator, p.designator, role, s)
                    pin_models[key] = m
                    die = node
                    if m.l_h > 0:
                        die = f"{node}:die"
                        c.add_l(node, die, m.l_h)
                    if m.kind == DRIVER and key in drivers:
                        name = drivers[key]
                        c.add_vsource(name, die, GROUND, z=max(m.r_ohm or s.driver_r_ohm, 0.1))
                        sources[name] = key
                    elif m.r_ohm is not None:
                        c.add_r(die, GROUND, m.r_ohm)
                    if m.c_f:
                        c.add_c(die, GROUND, m.c_f)
        frontier = nxt
    # Pins on distributed nets but on no fitted active part still need nodes.
    return NetCircuit(circuit=c, graph=g, pin_nodes=pin_nodes, pin_models=pin_models,
                      sources=sources, lumped_nets=lumped, passives=passives, notes=notes)


def _pin_for_net(comp, net: str, label: str, side: int) -> str:
    """The pin of *comp* on *net* for element *label* (``RN1:2-7`` names
    its pins)."""
    if ":" in label:
        a, b = label.split(":", 1)[1].split("-")
        return (a, b)[side]
    for p in comp.pins:
        if p.net == net:
            return p.designator
    return ""


def _add_passive(c: Circuit, comp, label: str, a: str, b: str, value: float | None,
                 notes: list[str]) -> None:
    prefix = comp.prefix
    if prefix in ("R", "RN", "RA"):
        if value is None:
            notes.append(f"{label}: value {comp.value_text!r} not read; taken as 0 Ω.")
            value = 0.0
        c.add_r(a, b, max(value, 1e-3))
    elif prefix in ("C", "CN"):
        if value is None or value <= 0:
            notes.append(f"{label}: value {comp.value_text!r} not read; left out.")
            return
        c.add_rlc_series(a, b, r=CAP_ESR_OHM, l=CAP_ESL_H, c=value)
    elif prefix in ("FB", "BEAD", "FL"):
        bead = _bead(comp.value_text)
        if bead is None:
            notes.append(f"{label}: bead value {comp.value_text!r} not read; taken as 0 Ω.")
            c.add_r(a, b, 1e-3)
            return
        z, fz = bead
        lh = z / (2 * math.pi * fz)

        def y(f, lh=lh, z=z):
            w = 2 * np.pi * np.maximum(f, 1.0)
            return 1.0 / (IND_DCR_OHM + 1j * w * lh) + 1.0 / z
        c.add_admittance(a, b, y)
    elif prefix == "L":
        if value is None or value <= 0:
            notes.append(f"{label}: value {comp.value_text!r} not read; taken as 0 Ω.")
            c.add_r(a, b, 1e-3)
            return
        c.add_rlc_series(a, b, r=IND_DCR_OHM, l=value)


def active_pins(board, net: str) -> list[tuple[str, str]]:
    """``(designator, pin)`` of the fitted active parts and connectors on
    *net*."""
    out = []
    for comp in board.components:
        if not comp.fitted:
            continue
        k = part_kind(comp.designator)
        if k not in ("active", "connector"):
            continue
        for p in comp.pins:
            if p.net == net:
                out.append((comp.designator, p.designator))
    return out
