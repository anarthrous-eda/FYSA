"""A routed board signal as a What-if topology ("send to What-if").

The signal's extended net (its nets joined through series parts) is turned
into the graph the board simulations use (:func:`fysa.sim.netgraph.build_graph`)
and each piece becomes a block:

* a routed section is a line defined by **RLGC**: L and C per mm from the 2D
  field solver for its layer and width, DC and skin resistance from its
  copper (roughness from the simulation settings), and the loss tangent of
  the dielectric around it - the same numbers board mode uses. Consecutive
  sections of one layer and width with nothing attached between them are
  merged;
* a via is a **via** block with its hole, antipad, Dk and stubs (one block
  per section where it joins more than two layers); a via used on one layer
  only is a line left open at its far end;
* a crossing of a slot, void or split in the reference plane
  (:mod:`fysa.sim.planegap`, with *Model plane gaps* on) is an **inductor**
  in series: the opening's inductance, or for a split its resistance and
  reactance at 1 GHz;
* a coupled stretch (of a differential pair, or of an aggressor beside the
  signal) is a **coupled-lines** block with the stretch's L and C matrices;
  where several aggressors run beside it together, the **bundle** of three
  or more lines is one block of that many lines;
* series parts between the nets, and parts to a supply or ground (AC
  ground), are resistors, capacitors and inductors;
* the driver and receivers are the pins board mode picks (tagged roles,
  else IBIS outputs, else by designator): IBIS where the project assigns a
  file to the part (the pin's own model and package), else ideal from the
  simulation settings and pin models.

With *aggressors*, the signal's strongest coupled neighbours (by the
coupling scan's score, as board mode's noise simulation chooses them) come
too: their routing, their stretches beside the signal and beside each
other, and their drivers - each playing its own uncorrelated pattern
(*Data: other*) - and receivers.

The result is a starting point to experiment on (change a length, swap a
buffer, add a termination) without touching the design.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Sequence

import numpy as np

from fysa.prelayout.topology import Topology, auto_layout
from fysa.sim.circuit import coupled_lc, coupled_lc_n
from fysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from fysa.sim.netcircuit import _far_plane_m, _layer_loss_params, active_pins
from fysa.sim.netgraph import (
    BarrelPiece,
    BundlePiece,
    CoupledPiece,
    LinePiece,
    PadCap,
    ViaOptions,
    build_graph,
)
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance
from fysa.xnets import build_extended_nets, part_value, two_terminal_elements

log = logging.getLogger(__name__)


def _ident(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", text)
    return s if re.match(r"[A-Za-z_]", s) else f"P_{s}"


class _Builder:
    def __init__(self, board, project, settings: SimSettings, models: ModelSet) -> None:
        self.board = board
        self.project = project
        self.s = settings
        self.m = models
        self.topo = Topology()
        self.node_pins: dict[str, list[str]] = defaultdict(list)
        self.notes: list[str] = []
        self._supplies: dict[str, str | None] = {}
        self._gnd: str | None = None

    def unique(self, base: str) -> str:
        bid = _ident(base)
        if not self.topo.has_block(bid):
            return bid
        i = 2
        while self.topo.has_block(f"{bid}_{i}"):
            i += 1
        return f"{bid}_{i}"

    def attach(self, node: str, ref: str) -> None:
        self.node_pins[node].append(ref)

    # --- lines -------------------------------------------------------------------

    def rlgc_params(self, layer: int, width: float) -> dict:
        from fysa.sim import loss as lossmod
        st = self.board.stackup
        ti = trace_impedance(st, layer, width)
        t_m, h_m, df = _layer_loss_params(st, layer)
        w_m = width * 1e-3
        rough = lossmod.Hammerstad(self.s.roughness_um * 1e-6) if self.s.roughness_um > 0 \
            else None
        rdc = lossmod.dc_resistance(w_m, t_m)
        rs = float(lossmod.ac_resistance(1e9, w_m, t_m, roughness=rough, h_m=h_m,
                                         h2_m=_far_plane_m(st, layer)))
        return {"definition": "rlgc", "l_nh_per_mm": round(ti.l_nh_per_mm, 6),
                "c_pf_per_mm": round(ti.c_pf_per_mm, 7),
                "r_ohm_per_mm": round(rdc * 1e-3, 7), "rs_ohm_per_mm": round(rs * 1e-3, 7),
                "tand": round(df if self.s.losses else 0.0, 5)}

    def add_line(self, p: LinePiece) -> None:
        name = self.layer_name(p.layer_id)
        params = self.rlgc_params(p.layer_id, p.width_mm)
        params["length_mm"] = round(p.length_mm, 4)
        b = self.topo.add_block("tline", params=params,
                                block_id=self.unique(f"T_{name}"))
        self.attach(p.a, f"{b.id}.a")
        self.attach(p.b, f"{b.id}.b")

    def add_gap(self, p) -> None:
        """A plane-gap crossing as an inductor in series. A closed opening
        is one (:mod:`fysa.sim.planegap`); a split's impedance changes with
        frequency, which no What-if block does, so it is sent as its
        resistance and reactance at 1 GHz, with a note."""
        z = complex(p.model.impedance(np.array([1e9]))[0])
        b = self.topo.add_block("inductor", params={
            "l_nh": round(z.imag / (2 * np.pi * 1e9) * 1e9, 4), "r_ohm": round(z.real, 4)},
            block_id=self.unique("L_SPLIT" if p.geometry.is_open else "L_SLOT"))
        self.attach(p.a, f"{b.id}.a")
        self.attach(p.b, f"{b.id}.b")
        what = "split" if p.geometry.is_open else "opening"
        self.notes.append(f"{b.id}: {p.net} crosses a {what} in its reference plane at "
                          f"({p.x:.2f}, {p.y:.2f}): {p.model.describe()}."
                          + (" Sent as its value at 1 GHz (it changes with frequency in "
                             "board mode)." if p.geometry.is_open else ""))

    def add_barrels(self, barrels: list[BarrelPiece], pad_caps: Sequence[PadCap] = ()) -> None:
        """Each section of a via between two used layers as a via block, with
        the via's stubs on the sections they hang from. A stub that carries
        more than its own open end (a via pad's capacitance on it, or a
        second length of stub past a pad) stays a line of its own, so that
        what hangs on it still has a place to connect."""
        stubs = [p for p in barrels if p.stub]
        touches: dict[str, int] = {}
        for p in barrels:
            for node in (p.a, p.b):
                touches[node] = touches.get(node, 0) + 1
        for pc in pad_caps:
            touches[pc.node] = touches.get(pc.node, 0) + 1

        def plain(q: BarrelPiece, node: str) -> bool:
            """The stub *q* hanging from *node* ends open, with nothing on it."""
            return touches[q.b if q.a == node else q.a] == 1

        for p in barrels:
            if p.stub:
                continue
            params = {"length_mm": round(p.length_mm, 4), "er": round(p.dk, 3),
                      "drill_mm": round(p.drill_mm, 4), "antipad_mm": round(p.antipad_mm, 4)}
            if p.antipad_mm <= p.drill_mm or p.drill_mm <= 0:
                params = {"definition": "impedance", "z0_ohm": round(p.z0, 3),
                          "length_mm": params["length_mm"], "er": params["er"]}
            for end, node in (("a", p.a), ("b", p.b)):
                stub = next((q for q in stubs if q.via == p.via and node in (q.a, q.b)
                             and plain(q, node)), None)
                if stub is not None:
                    stubs.remove(stub)
                    params[f"stub_{end}_mm"] = round(stub.length_mm, 4)
            b = self.topo.add_block("via", params=params, block_id=self.unique("VIA"))
            self.attach(p.a, f"{b.id}.a")
            self.attach(p.b, f"{b.id}.b")
        # A via used on one layer only is all stub; so is a stub with a pad on it.
        for p in stubs:
            b = self.topo.add_block("tline", params={
                "definition": "simple", "z0_ohm": round(p.z0, 3), "eps_eff": round(p.dk, 3),
                "length_mm": round(p.length_mm, 4)}, block_id=self.unique("VIA_STUB"))
            self.attach(p.a, f"{b.id}.a")
            self.attach(p.b, f"{b.id}.b")

    def ground(self) -> str:
        """The topology's ground block (made when first needed)."""
        if self._gnd is None:
            self._gnd = self.topo.add_block("ground", block_id="GND").id
        return self._gnd

    def add_pad_cap(self, pc: PadCap) -> None:
        """A via pad's capacitance, as a capacitor to ground at its layer of
        the barrel."""
        b = self.topo.add_block("capacitor", params={
            "c_pf": round(pc.c_pf, 5), "esr_ohm": 0.0, "esl_nh": 0.0},
            block_id=self.unique("C_VIA_PAD"))
        self.attach(pc.node, f"{b.id}.a")
        self.topo.connect(f"{b.id}.b", f"{self.ground()}.g")

    def add_coupled(self, p: CoupledPiece) -> None:
        st = self.board.stackup
        imp = [trace_impedance(st, lid, w) for lid, w in zip(p.layers, p.widths_mm,
                                                             strict=True)]
        L, C = coupled_lc([imp[0].z0, imp[1].z0], [imp[0].eps_eff, imp[1].eps_eff],
                          p.k_l, p.k_c)
        Lm, Cm = L * 1e6, C * 1e9             # H/m -> nH/mm, F/m -> pF/mm

        def text(m) -> str:
            return "; ".join(" ".join(f"{v:.6g}" for v in row) for row in m)
        rl = self.rlgc_params(p.layers[0], p.widths_mm[0])
        b = self.topo.add_block("coupled", params={
            "n_lines": 2, "definition": "rlgc", "length_mm": round(p.length_mm, 4),
            "l_matrix": text(Lm), "c_matrix": text(Cm),
            "r_ohm_per_mm": rl["r_ohm_per_mm"], "rs_ohm_per_mm": rl["rs_ohm_per_mm"],
            "tand": rl["tand"]}, block_id=self.unique("X_PAIR"))
        for i in range(2):
            self.attach(p.near[i], f"{b.id}.a{i + 1}")
            self.attach(p.far[i], f"{b.id}.b{i + 1}")

    def add_bundle(self, p: BundlePiece) -> None:
        st = self.board.stackup
        imp = [trace_impedance(st, lid, w) for lid, w in zip(p.layers, p.widths_mm,
                                                             strict=True)]
        L, C, scale = coupled_lc_n([i.z0 for i in imp], [i.eps_eff for i in imp],
                                   np.array(p.k_l), np.array(p.k_c))
        if scale < 1.0:
            self.notes.append(f"Bundle {'/'.join(p.nets)}: coupling scaled by {scale:.2f} "
                              "to make a physical set")
        n = len(p.nets)
        if n > 8:
            self.notes.append(f"Bundle {'/'.join(p.nets)}: {n} lines; What-if takes 8")
            return

        def text(m) -> str:
            return "; ".join(" ".join(f"{v:.6g}" for v in row) for row in m)
        rl = self.rlgc_params(p.layers[0], p.widths_mm[0])
        b = self.topo.add_block("coupled", params={
            "n_lines": n, "definition": "rlgc", "length_mm": round(p.length_mm, 4),
            "l_matrix": text(L * 1e6), "c_matrix": text(C * 1e9),
            "r_ohm_per_mm": rl["r_ohm_per_mm"], "rs_ohm_per_mm": rl["rs_ohm_per_mm"],
            "tand": rl["tand"]}, block_id=self.unique("X_BUNDLE"))
        for i in range(n):
            self.attach(p.near[i], f"{b.id}.a{i + 1}")
            self.attach(p.far[i], f"{b.id}.b{i + 1}")

    def layer_name(self, layer_id: int) -> str:
        st = self.board.stackup
        return st.layer(layer_id).name if st.has_layer(layer_id) else str(layer_id)

    # --- buffers -----------------------------------------------------------------

    def buffer_params(self, designator: str, pin: str, role: str) -> dict:
        """A driver's setup where the board has one, then IBIS where the
        project assigns a file to the part, else ideal."""
        if role == DRIVER:
            leg = self.m.pin_model(designator, pin, role, self.s).drive
            if leg is not None:
                return {"source": "ideal", "v_low_v": round(leg.v_low, 6),
                        "v_high_v": round(leg.v_high, 6), "r_out_ohm": round(leg.r_ohm, 3),
                        "rise_ps": round(leg.rise_s * 1e12, 3),
                        "fall_ps": round(leg.fall_s * 1e12, 3),
                        **({"invert": True} if leg.polarity < 0 else {})}
        spec = self.m.part(designator)
        path = spec.get("ibis")
        ov = self.m.pins.get(f"{designator}.{pin}")
        if isinstance(ov, dict) and (ov.get("r") is not None or ov.get("c") is not None):
            path = None                          # the pin's own R and C come first
        if path:
            try:
                from fysa.sim.ibis import find_model_for_pin, load_ibis
                ib = load_ibis(path)
                comp = spec.get("component") or (next(iter(ib.components))
                                                  if len(ib.components) == 1 else None)
                model = find_model_for_pin(ib, comp, pin) if comp else None
                if model is not None and role == DRIVER and not _can_drive(model):
                    self.notes.append(f"{designator}.{pin}: {model.name} "
                                      f"({model.model_type}) cannot drive; an ideal driver "
                                      "is used")
                    model = None
                if model is not None:
                    return {"source": "ibis", "ibis_file": str(path),
                            "ibis_model": model.name, "ibis_pin": pin, "package": "ibis"}
            except Exception as e:  # noqa: BLE001 - fall back to ideal, say why
                self.notes.append(f"{designator}.{pin}: IBIS not used ({e})")
        pm = self.m.pin_model(designator, pin, role, self.s)
        if role == DRIVER:
            return {"source": "ideal", "v_low_v": 0.0, "v_high_v": round(self.s.v_io, 4),
                    "r_out_ohm": round(pm.r_ohm or self.s.driver_r_ohm, 3),
                    "rise_ps": round((pm.rise_s or self.s.rise_s) * 1e12, 3),
                    "fall_ps": round((pm.rise_s or self.s.rise_s) * 1e12, 3)}
        c_pf = (pm.c_f or 0.0) * 1e12
        r = pm.r_ohm or 0.0
        return {"source": "ideal", "c_in_pf": round(c_pf, 4), "r_in_ohm": round(r, 3),
                "vinh_v": round(0.7 * self.s.v_io, 3), "vinl_v": round(0.3 * self.s.v_io, 3)}

    # --- parts -------------------------------------------------------------------

    def supply(self, net: str) -> str | None:
        """A block holding supply *net* at the voltage in its name (an ideal
        driver that never switches), or ``None`` where the name has none."""
        from fysa.netclass import rail_voltage
        if net not in self._supplies:
            volts = rail_voltage(net)
            if volts is None:
                self.notes.append(f"{net}: no voltage in its name; parts to it go to ground")
                self._supplies[net] = None
            else:
                self._supplies[net] = self.topo.add_block("driver", params={
                    "source": "ideal", "v_low_v": 0.0, "v_high_v": volts, "r_out_ohm": 0.001,
                    "rise_ps": 1e6, "fall_ps": 1e6, "data": "quiet high"},
                    block_id=self.unique(f"V_{net}")).id
        return self._supplies[net]

    def add_parts(self, nets: set[str], pin_node, supplies: bool = False) -> None:
        """The parts on *nets*. *supplies*: a resistor to a supply goes to
        that supply's voltage, not to (AC) ground."""
        done: set[str] = set()
        for comp in self.board.components:
            if not comp.fitted or comp.designator in done:
                continue
            if not (set(comp.nets) & nets) or part_kind(comp.designator) != "passive":
                continue
            elems, why = two_terminal_elements(comp)
            if not elems:
                if why:
                    self.notes.append(f"{comp.designator}: {why}; left out")
                continue
            val = part_value(comp)
            for label, na, nb in elems:
                ends = []
                for side, net in ((0, na), (1, nb)):
                    if net in nets:
                        ends.append(("node", self._pin_of(comp, net, label, side, pin_node)))
                    elif self.board.net_role(net) in ("ground", "power"):
                        ends.append(("gnd", net))
                    else:
                        ends.append(("skip", net))
                if any(k == "skip" for k, _ in ends) or all(k == "gnd" for k, _ in ends):
                    skipped = [n for k, n in ends if k == "skip"]
                    if skipped:
                        self.notes.append(f"{label}: to {skipped[0]}, outside this signal; "
                                          "left out")
                    continue
                prefix = comp.prefix.upper()
                if prefix.startswith("C"):
                    btype, params = "capacitor", {"c_pf": (val or 1e-7) * 1e12}
                elif prefix.startswith(("L", "FB", "BEAD")):
                    btype, params = "inductor", {"l_nh": (val or 1e-8) * 1e9}
                else:
                    btype, params = "resistor", {"r_ohm": val if val is not None else 0.0}
                if val is None:
                    self.notes.append(f"{label}: no value read; set it in What-if")
                b = self.topo.add_block(btype, params=params, block_id=self.unique(label))
                for (kind, node), pin in zip(ends, ("a", "b"), strict=True):
                    rail = self.supply(node) if (
                        supplies and kind == "gnd" and btype == "resistor"
                        and node is not None and self.board.net_role(node) == "power") else None
                    if kind == "node" and node is not None:
                        self.attach(node, f"{b.id}.{pin}")
                    elif rail is not None:
                        self.topo.connect(f"{b.id}.{pin}", f"{rail}.out")
                    elif kind == "gnd":
                        self.topo.connect(f"{b.id}.{pin}", f"{self.ground()}.g")
                done.add(comp.designator)

    @staticmethod
    def _pin_of(comp, net: str, label: str, side: int, pin_node) -> str | None:
        from fysa.sim.netcircuit import _pin_for_net
        pin = _pin_for_net(comp, net, label, side)
        return pin_node(comp.designator, pin)

    def wire_nodes(self) -> None:
        for _node, refs in self.node_pins.items():
            for a, b in zip(refs, refs[1:], strict=False):
                self.topo.connect(a, b)


def _can_drive(model) -> bool:
    kind = str(model.model_type).lower()
    return any(k in kind for k in ("output", "i/o", "3-state", "open"))


def coupled_aggressors(board, project, xnets, victim: str, limit: int) -> tuple[list, list]:
    """The *limit* signals most strongly coupled to *victim* (the coupling
    scan's pairs, ranked by score) and the stretches among them: ``(pairs,
    aggressor-to-aggressor stretches)``."""
    from fysa.coupling import ScanSettings, _scan_pairs, segments_of, stretches_between
    from fysa.solver2d.coupling_xsec import load_curves
    if limit <= 0:
        return [], []
    s = ScanSettings.from_dict(project.viewer_settings.get("coupling_scan")) \
        if project is not None else ScanSettings()
    try:
        from fysa.board import project_cache_dir
        cache = project_cache_dir(board.path)
    except Exception:  # noqa: BLE001 - solve afresh without a cache
        cache = None
    curves = load_curves(board.stackup, cache)
    others = [x.name for x in xnets.xnets if x.name != victim
              and any(board.net_role(n) == "signal" for n in x.nets)]
    pairs = _scan_pairs(board, segments_of(board, xnets, others),
                        segments_of(board, xnets, [victim]), curves, s, lambda _m: None)
    ranked = sorted((p for (_a, v), p in pairs.items() if v == victim and p.stretches),
                    key=lambda p: -p.score)[:limit]
    aggs = [p.aggressor for p in ranked]
    between = stretches_between(board, xnets, aggs, settings=s, curves=curves) \
        if len(aggs) > 1 else []
    return ranked, between


def topology_from_net(board, project, net: str, *, settings: SimSettings | None = None,
                      models: ModelSet | None = None, aggressors: int = 0) -> Topology:
    """The extended net containing *net* as a What-if topology, with its
    *aggressors* strongest coupled neighbours (see the module docstring)."""
    return net_topology(board, project, net, settings=settings, models=models,
                        aggressors=aggressors)[0]


def net_topology(board, project, net: str, *, settings: SimSettings | None = None,
                 models: ModelSet | None = None, aggressors: int = 0, xnets=None,
                 driver: tuple[str, str] | None = None, supplies: bool = False
                 ) -> tuple[Topology, dict[tuple[str, str], str]]:
    """:func:`topology_from_net`, with the block of each pin of the signal
    itself. *driver* fixes the driving pin, *supplies* takes resistors to a
    supply to its voltage (:meth:`_Builder.add_parts`)."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    res = xnets or build_extended_nets(board)
    x = next((y for y in res.xnets if y.name == net), None) or res.of(net)
    from fysa.sim.crosstalk import choose_driver
    drv = driver or choose_driver(board, x, project, mset, {})
    if drv is None:
        raise ValueError(f"{x.name} has no active pin to drive it")
    pairs, between = coupled_aggressors(board, project, res, x.name, aggressors)
    signals = [(x, drv, "main")]
    for p in pairs:
        ax = next((y for y in res.xnets if y.name == p.aggressor), None) \
            or res.of(p.aggressor)
        adrv = choose_driver(board, ax, project, mset, {})
        if adrv is not None:
            signals.append((ax, adrv, "other"))
    nets = [n for sx, _d, _k in signals for n in sx.nets]
    stretches = [st for p in pairs for st in p.stretches]
    g = build_graph(board, nets, stretches, agg_stretches=between, bundle=len(pairs) > 1,
                    via_options=ViaOptions.from_settings(s), gaps=s.plane_gaps,
                    cap_esr_ohm=s.cap_esr_ohm, cap_esl_h=s.cap_esl_h)
    bld = _Builder(board, project, s, mset)
    bld.topo.name = f"{x.name} from {board.path.name}"
    bld.topo.notes = (f"Sent from board mode: {board.path.name}, signal {x.name} "
                      f"({', '.join(x.nets)})"
                      + (f" with aggressors {', '.join(p.aggressor for p in pairs)}"
                         if pairs else "") + ".")
    if pairs:
        bld.topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=2 * s.clock_hz / 1e6,
                                             n_bits=127)
    else:
        bld.topo.settings["stimulus"].update(kind="step", window_ns=0.0)
    _build_pieces(bld, g)

    def pin_node(d: str, p: str) -> str | None:
        return g.pins.get((d, p))
    blocks: dict[tuple[str, str], str] = {}
    for sx, sdrv, data in signals:
        drive = mset.pin_model(*sdrv, DRIVER, s).drive
        for d, p in [(d, p) for n in sx.nets for d, p in active_pins(board, n)]:
            node = pin_node(d, p)
            if node is None:
                bld.notes.append(f"{d}.{p}: no routed copper reaches it; left out")
                continue
            role = DRIVER if (d, p) == sdrv else RECEIVER
            btype = "driver" if role == DRIVER else "receiver"
            params = bld.buffer_params(d, p, role)
            if drive is not None and role == RECEIVER and params["source"] == "ideal":
                # Thresholds at 30 and 70 % of the levels the setup drives.
                params.update(vinh_v=round(drive.v_low + 0.7 * drive.swing, 3),
                              vinl_v=round(drive.v_low + 0.3 * drive.swing, 3))
            if role == DRIVER and data != "main":
                params["data"] = data
            b = bld.topo.add_block(btype, params=params, block_id=bld.unique(f"{d}_{p}"))
            bld.attach(node, f"{b.id}.{'out' if btype == 'driver' else 'in'}")
            if data == "main":
                blocks[(d, p)] = b.id
    bld.add_parts(set(nets), pin_node, supplies)
    return _finish(bld, g), blocks


def topology_from_pair(board, project, positive: str, negative: str, *,
                       settings: SimSettings | None = None,
                       models: ModelSet | None = None) -> Topology:
    """A differential pair as a What-if topology: each leg's routing, the
    coupled stretches as coupled lines, a differential driver and receiver."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    from fysa.sim.channel import _ends, pair_stretches
    tx, rx = _ends(board, project, [positive, negative], mset)
    if len(tx) != 2 or len(rx) != 2:
        raise ValueError(f"{positive} / {negative}: no driver and receiver on both legs")
    g = build_graph(board, [positive, negative], pair_stretches(board, positive, negative),
                    via_options=ViaOptions.from_settings(s), gaps=s.plane_gaps,
                    cap_esr_ohm=s.cap_esr_ohm, cap_esl_h=s.cap_esl_h)
    bld = _Builder(board, project, s, mset)
    bld.topo.name = f"{positive}/{negative} from {board.path.name}"
    bld.topo.notes = f"Sent from board mode: {board.path.name}, pair {positive} / {negative}."
    bld.topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=s.data_rate_bps / 1e6)
    _build_pieces(bld, g)
    for role, ends in ((DRIVER, tx), (RECEIVER, rx)):
        d, p = ends[0]
        params = bld.buffer_params(d, p, role)
        params["diff"] = True
        setup = mset.driver_setup(d, p) if role == DRIVER else None
        if setup is not None:
            _key, su, on_n_leg = setup
            if su.diff:
                params = su.block_params()
                if on_n_leg:            # its positive leg is this pair's negative net
                    params.update(invert=True, skew_ps=-su.skew_ps)
            else:
                params = {"source": "ideal", "diff": True,
                          "vod_v": round(su.v_high_v - su.v_low_v, 6),
                          "vcm_v": round((su.v_high_v + su.v_low_v) / 2, 6),
                          "r_out_ohm": su.r_out_ohm, "rise_ps": su.rise_ps,
                          "fall_ps": su.fall_ps}
        elif params.get("source") == "ideal" and role == DRIVER:
            params = {"source": "ideal", "diff": True, "vod_v": round(2 * s.tx_swing_v, 4),
                      "vcm_v": 1.2, "r_out_ohm": round(s.tx_r_ohm, 3),
                      "rise_ps": round(s.tx_rise_s * 1e12, 3),
                      "fall_ps": round(s.tx_rise_s * 1e12, 3)}
        elif params.get("source") == "ideal":
            params = {"source": "ideal", "diff": True, "r_diff_ohm": round(2 * s.tx_r_ohm, 3),
                      "c_in_pf": params.get("c_in_pf", 0.0)}
        btype = "driver" if role == DRIVER else "receiver"
        pin = "out" if role == DRIVER else "in"
        b = bld.topo.add_block(btype, params=params, block_id=bld.unique(f"{d}_{'TX' if role == DRIVER else 'RX'}"))
        for leg, (dd, pp) in zip(("p", "n"), ends, strict=True):
            node = g.pins.get((dd, pp))
            if node is None:
                bld.notes.append(f"{dd}.{pp}: no routed copper reaches it; left out")
                continue
            bld.attach(node, f"{b.id}.{pin}.{leg}")
    bld.add_parts({positive, negative}, lambda d, p: g.pins.get((d, p)))
    return _finish(bld, g)


def _build_pieces(bld: _Builder, g) -> None:
    for p in _merged_lines(g):
        bld.add_line(p)
    bld.add_barrels(g.barrels, g.pad_caps)
    for pc in g.pad_caps:
        bld.add_pad_cap(pc)
    for p in g.coupled:
        bld.add_coupled(p)
    for p in g.bundles:
        bld.add_bundle(p)
    for p in g.gaps:
        bld.add_gap(p)


def _finish(bld: _Builder, g) -> Topology:
    bld.wire_nodes()
    bld.notes += list(g.notes)
    if bld.notes:
        bld.topo.notes += "\n" + "\n".join(bld.notes)
    auto_layout(bld.topo)
    return bld.topo


def _merged_lines(g) -> list[LinePiece]:
    """Line pieces with runs of the same net, layer and width joined where
    nothing else attaches between them."""
    ends: dict[str, list[int]] = defaultdict(list)
    for i, p in enumerate(g.lines):
        ends[p.a].append(i)
        ends[p.b].append(i)
    busy = set(g.pins.values())
    for p in [*g.barrels, *g.coupled, *g.bundles]:
        for nd in (getattr(p, "a", None), getattr(p, "b", None),
                   *getattr(p, "near", ()), *getattr(p, "far", ())):
            if nd:
                busy.add(nd)
    pieces = list(g.lines)
    alive = [True] * len(pieces)
    changed = True
    while changed:
        changed = False
        for node, idx in list(ends.items()):
            live = [i for i in idx if alive[i]]
            if len(live) != 2 or node in busy:
                continue
            i, j = live
            p, q = pieces[i], pieces[j]
            if (p.net, p.layer_id, round(p.width_mm, 4)) != (q.net, q.layer_id,
                                                              round(q.width_mm, 4)):
                continue
            a = p.b if p.a == node else p.a
            b = q.b if q.a == node else q.a
            pieces[i] = LinePiece(a, b, p.net, p.layer_id, p.width_mm,
                                  p.length_mm + q.length_mm)
            alive[j] = False
            ends[node] = []
            ends[b] = [i if k == j else k for k in ends[b]]
            changed = True
    return [p for p, ok in zip(pieces, alive, strict=True) if ok]
