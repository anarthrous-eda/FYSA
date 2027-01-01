"""A routed board signal as an SI Lab topology ("send to SI Lab").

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
  or more lines is one block of that many lines. Signals opened together
  (:func:`topology_from_selection`) are all coupled to each other wherever
  they run side by side, whichever is the main one;
* series parts and shunts are resistors, capacitors and inductors. Pull-ups
  use the voltage in the supply name or, with a warning, the configured
  signal swing when the rail has no voltage in its name;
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
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING

import numpy as np

from fysa.prelayout.topology import Block, Topology, auto_layout
from fysa.sim.circuit import coupled_lc, coupled_lc_n
from fysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from fysa.sim.netcircuit import (
    _far_plane_m,
    _layer_loss_params,
    IND_DCR_OHM,
    _bead,
    _pin_for_net,
    active_pins,
    microstrip_of,
)
from fysa.sim.netgraph import (
    BarrelPiece,
    BundlePiece,
    CoupledPiece,
    GapPiece,
    LinePiece,
    NetGraph,
    PadCap,
    SegmentKey,
    ViaOptions,
    build_graph,
)
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance
from fysa.xnets import ExtendedNet, XnetRules, build_extended_nets, part_value, two_terminal_elements

if TYPE_CHECKING:
    from fysa.trace_props import SegRef

Pin = tuple[str, str]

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
        self._supplies: dict[str, str] = {}
        self._gnd: str | None = None
        self.selected: frozenset[SegmentKey] = frozenset()
        self.split_all = False
        self.pads = False
        self.by_fields = 0                     # vias sent from their field solution
        self._ids: set[str] = set()
        self._next_suffix: dict[str, int] = {}

    def unique(self, base: str) -> str:
        # Hundreds of individually editable sections can share the same layer.
        root = bid = _ident(base)
        if bid in self._ids:
            i = self._next_suffix.get(root, 2)
            while f"{root}_{i}" in self._ids:
                i += 1
            bid = f"{root}_{i}"
            self._next_suffix[root] = i + 1
        self._ids.add(bid)
        return bid

    def attach(self, node: str, ref: str) -> None:
        self.node_pins[node].append(ref)

    # --- lines -------------------------------------------------------------------

    def record_line(self, block: Block,
                    p: LinePiece | BarrelPiece | CoupledPiece | BundlePiece) -> None:
        from fysa.prelayout.board_geometry import attach_geometry
        layers = [p.layer_id] if isinstance(p, LinePiece) else list(p.layers)
        block.origin.update(
            nets=[p.net] if isinstance(p, (LinePiece, BarrelPiece)) else list(p.nets),
            layers=layers, layer_names=[self.layer_name(lid) for lid in layers],
            length_mm=p.length_mm)
        if isinstance(p, BarrelPiece):
            block.origin.update(via=[p.x, p.y], stub=p.stub)
            if p.parts and block.type == "via":
                # Preserve the frequency-dependent field solution for the
                # transient engine. Edited barrels use the new dimensions.
                block.origin["field_parts"] = [asdict(part) for part in p.parts]
                block.origin["field_params"] = dict(block.params)
            if p.antipad_source != "measured":
                self.notes.append(f"{block.id}: via antipad from {p.antipad_source} "
                                  f"({p.antipad_mm:.3g} mm)")
        else:
            block.origin.update(
                widths_mm=[p.width_mm] if isinstance(p, LinePiece) else list(p.widths_mm),
                segments=[list(k) for k in p.segments],
                spans=[list(span) for span in p.spans],
                selected=not self.selected.isdisjoint(p.segments))
            if block.origin["selected"]:
                block.origin["picked_nets"] = sorted({k[0] for k in p.segments if k in self.selected})
        attach_geometry(block, self.board, p, self.s)
        if warning := block.origin["geometry"].get("warning"):
            self.notes.append(f"{block.id}: {warning}")

    def orient_pair_lines(self, sources: list[str]) -> None:
        """Face generated lines away from the driver regardless of PCB drawing order.

        A uniform coupled section can only be reversed as a whole. Leave it
        alone if the conductors disagree or their direction is ambiguous.
        """
        nodes = {pin: node for node, pins in self.node_pins.items() for pin in pins}
        # Traverse series parts on an extended net without renaming their
        # physical terminals. Shunts have only one end on the signal.
        lines = {b.id for b in self.topo.blocks if b.type in ("tline", "via", "coupled")}
        neighbours: dict[str, list[str]] = defaultdict(list)
        sections: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for pin, a in nodes.items():
            bid, _, name = pin.partition(".")
            if name.startswith("a"):
                other = f"{bid}.b{name[1:]}"
                if other not in nodes:
                    continue
                b = nodes[other]
                if bid in lines:
                    sections[bid].append((pin, other))
                neighbours[a].append(b)
                neighbours[b].append(a)
        depth = dict.fromkeys(sources, 0)
        queue = deque(sources)
        while queue:
            node = queue.popleft()
            for nxt in neighbours[node]:
                if nxt not in depth:
                    depth[nxt] = depth[node] + 1
                    queue.append(nxt)
        swap = {}
        for ends in sections.values():
            if all(depth.get(nodes[a], -1) > depth.get(nodes[b], -1) >= 0 for a, b in ends):
                for a, b in ends:
                    swap[a], swap[b] = b, a
        for pins in self.node_pins.values():
            pins[:] = [swap.get(pin, pin) for pin in pins]
        # An open via stub must stay on the same physical layer after
        # reversing the pin names on its barrel.
        for block in self.topo.blocks:
            if block.type == "via" and f"{block.id}.a" in swap:
                if "field_parts" in block.origin:
                    block.origin["field_reversed"] = True
                for key in ("layers", "layer_names"):
                    if key in block.origin:
                        block.origin[key].reverse()
                pa, pb = block.p("stub_a_mm"), block.p("stub_b_mm")
                if pa != pb:
                    block.params.update(stub_a_mm=pb, stub_b_mm=pa)

    def rlgc_params(self, layer: int, width: float, sides=None) -> dict:
        from fysa.sim import loss as lossmod
        st = self.board.stackup
        ti = trace_impedance(st, layer, width, sides)
        t_m, h_m, _df = _layer_loss_params(st, layer)
        w_m = width * 1e-3
        rough = lossmod.Hammerstad(self.s.roughness_um * 1e-6) if self.s.roughness_um > 0 \
            else None
        rdc = lossmod.dc_resistance(w_m, t_m)
        rs = float(lossmod.ac_resistance(1e9, w_m, t_m, roughness=rough, h_m=h_m,
                                         h2_m=_far_plane_m(st, layer), per_rs=ti.rac_per_rs))
        return {"definition": "rlgc", "l_nh_per_mm": round(ti.l_nh_per_mm, 6),
                "c_pf_per_mm": round(ti.c_pf_per_mm, 7),
                "r_ohm_per_mm": round(rdc * 1e-3, 7), "rs_ohm_per_mm": round(rs * 1e-3, 7),
                "tand": round(ti.tan_eff if self.s.losses else 0.0, 5)}

    def add_line(self, p: LinePiece, *, pad_stub: bool = False) -> None:
        name = self.layer_name(p.layer_id)
        params = self.rlgc_params(p.layer_id, p.width_mm, p.sides_mm)
        params["length_mm"] = round(p.length_mm, 4)
        params["dispersion"] = self.s.dispersion
        ee = trace_impedance(self.board.stackup, p.layer_id, p.width_mm).eps_eff
        m = microstrip_of(self.board.stackup, p.layer_id, p.width_mm, ee)
        if m is not None and self.s.dispersion and p.sides_mm is None:
            params.update(rlgc_dispersion=True, width_mm=p.width_mm,
                          height_mm=round(m.height_m * 1e3, 9), er=round(m.dk, 9))
        label = f"T_{name}"
        if p.pad:
            label = f"PAD_{p.pad}" + ("_STUB" if pad_stub else "")
        b = self.topo.add_block("tline", params=params, block_id=self.unique(label))
        self.record_line(b, p)
        if p.pad:
            b.origin.update(pad=p.pad, stub=pad_stub, trace_width_mm=p.trace_width_mm)
            part, _, pin = p.pad.rpartition(".")
            if part and pin:
                b.origin.update(pins=[[part, pin]], part=part)
        self.attach(p.a, f"{b.id}.a")
        self.attach(p.b, f"{b.id}.b")

    def add_gap(self, p: GapPiece) -> None:
        """A plane-gap crossing as an inductor in series: no SI Lab block
        has the slot line of board mode (:mod:`fysa.sim.planegap`). A closed
        opening is sent as its inductance at low frequency, a split as its
        resistance and reactance at 1 GHz, with a note."""
        z = (complex(p.model.impedance(np.array([1e9]))[0]) if p.geometry.is_open
             else 2j * np.pi * 1e9 * p.model.l_h)
        b = self.topo.add_block("inductor", params={
            "l_nh": round(z.imag / (2 * np.pi * 1e9) * 1e9, 4), "r_ohm": round(z.real, 4)},
            block_id=self.unique("L_SPLIT" if p.geometry.is_open else "L_SLOT"))
        b.origin.update(nets=[p.net])
        self.attach(p.a, f"{b.id}.a")
        self.attach(p.b, f"{b.id}.b")
        what = "split" if p.geometry.is_open else "opening"
        self.notes.append(f"{b.id}: {p.net} crosses a {what} in its reference plane at "
                          f"({p.x:.2f}, {p.y:.2f}): {p.model.describe()}."
                          + (" Sent as its value at 1 GHz (it changes with frequency in "
                             "board mode)." if p.geometry.is_open else
                             " Sent as that inductance alone."))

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
            return not q.parts and touches[q.b if q.a == node else q.a] == 1

        for p in barrels:
            if p.stub:
                continue
            params = {"length_mm": p.length_mm, "er": p.dk,
                      "drill_mm": p.drill_mm, "antipad_mm": p.antipad_mm}
            if p.parts or p.antipad_mm <= p.drill_mm or p.drill_mm <= 0:
                params = {"definition": "impedance", "z0_ohm": p.z0,
                          "length_mm": params["length_mm"], "er": max(params["er"], 1.0)}
            if p.parts:
                self.by_fields += 1                # its size stays, for the other definition
                params |= {"drill_mm": p.drill_mm, "antipad_mm": p.antipad_mm}
            for end, node in (("a", p.a), ("b", p.b)):
                stub = next((q for q in stubs if q.via == p.via and node in (q.a, q.b)
                             and plain(q, node)), None)
                if stub is not None:
                    stubs.remove(stub)
                    params[f"stub_{end}_mm"] = stub.length_mm
            b = self.topo.add_block("via", params=params, block_id=self.unique("VIA"))
            self.record_line(b, p)
            self.attach(p.a, f"{b.id}.a")
            self.attach(p.b, f"{b.id}.b")
        # A via used on one layer only is all stub; so is a stub with a pad on it.
        for p in stubs:
            b = self.topo.add_block("tline", params={
                "definition": "simple", "z0_ohm": round(p.z0, 3), "eps_eff": round(p.dk, 3),
                "length_mm": round(p.length_mm, 4)}, block_id=self.unique("VIA_STUB"))
            self.record_line(b, p)
            self.attach(p.a, f"{b.id}.a")
            self.attach(p.b, f"{b.id}.b")

    def ground(self) -> str:
        """The topology's ground block (made when first needed)."""
        if self._gnd is None:
            self._gnd = self.topo.add_block("ground", block_id=self.unique("GND")).id
        return self._gnd

    def add_pad_cap(self, pc: PadCap) -> None:
        """A via pad's capacitance, as a capacitor to ground at its layer of
        the barrel."""
        b = self.topo.add_block("capacitor", params={
            "c_pf": round(pc.c_pf, 5), "esr_ohm": 0.0, "esl_nh": 0.0},
            block_id=self.unique("C_VIA_PAD"))
        b.origin.update(nets=[pc.net])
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
        self.record_line(b, p)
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
            raise ValueError(f"Bundle {'/'.join(p.nets)} has {n} lines. "
                             "SI Lab supports up to eight. Select fewer neighbours.")

        def text(m) -> str:
            return "; ".join(" ".join(f"{v:.6g}" for v in row) for row in m)
        rl = self.rlgc_params(p.layers[0], p.widths_mm[0])
        b = self.topo.add_block("coupled", params={
            "n_lines": n, "definition": "rlgc", "length_mm": round(p.length_mm, 4),
            "l_matrix": text(L * 1e6), "c_matrix": text(C * 1e9),
            "r_ohm_per_mm": rl["r_ohm_per_mm"], "rs_ohm_per_mm": rl["rs_ohm_per_mm"],
            "tand": rl["tand"]}, block_id=self.unique("X_BUNDLE"))
        self.record_line(b, p)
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
        if self.m.ibis_off(designator, pin):
            path = None
        if path:
            try:
                from fysa.sim.ibis import find_model_for_pin, load_ibis
                ib = load_ibis(path)
                comp = spec.get("component") or (next(iter(ib.components))
                                                  if len(ib.components) == 1 else None)
                model = (find_model_for_pin(ib, comp, pin, self.m.ibis_choice(designator, pin))
                         if comp else None)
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

    def supply(self, net: str) -> str:
        """Represent a supply by an editable, non-switching voltage source."""
        from fysa.netclass import rail_voltage
        if net not in self._supplies:
            volts = rail_voltage(net)
            if volts is None:
                volts = self.s.v_io
                self.notes.append(f"{net} has no voltage in its name. Pull-up supply assumed "
                                  f"to match the signal swing ({volts:g} V). Check the high level.")
            else:
                self.notes.append(f"{net}: pull-up supply inferred as {volts:g} V")
            rail = self.topo.add_block("driver", params={
                "source": "ideal", "v_low_v": 0.0, "v_high_v": volts, "r_out_ohm": 0.001,
                "rise_ps": 1e6, "fall_ps": 1e6, "data": "quiet high"},
                block_id=self.unique(f"V_{net}"))
            rail.origin.update(nets=[net])
            self._supplies[net] = rail.id
        return self._supplies[net]

    def add_parts(self, nets: set[str], pin_node, supplies: bool = True, *,
                  only: set[str] | None = None) -> None:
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
                if only is not None and label not in only:
                    continue
                ends = []
                pins = []
                for side, net in ((0, na), (1, nb)):
                    pin = _pin_for_net(comp, net, label, side)
                    pins.append([comp.designator, pin])
                    if net in nets:
                        ends.append(("node", pin_node(comp.designator, pin)))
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
                bead = _bead(comp.value_text) if prefix.startswith(("FB", "BEAD", "FL")) else None
                if bead is not None:
                    # As board mode: an inductor with the bead's resistance across it.
                    val = bead[0]
                    btype, params = "inductor", {
                        "l_nh": bead[0] / (2 * np.pi * bead[1]) * 1e9, "r_ohm": IND_DCR_OHM}
                elif prefix.startswith("C"):
                    btype, params = "capacitor", {"c_pf": (val or 1e-7) * 1e12}
                elif prefix.startswith(("L", "FB", "BEAD")):
                    btype, params = "inductor", {"l_nh": (val or 1e-8) * 1e9}
                else:
                    btype, params = "resistor", {"r_ohm": val if val is not None else 0.0}
                if val is None:
                    self.notes.append(f"{label}: no value read; set it in SI Lab")
                elements = [(btype, params, label)]
                if bead is not None:
                    elements.append(("resistor", {"r_ohm": bead[0]}, f"{label}_R"))
                for kind_, values, name in elements:
                    b = self.topo.add_block(kind_, params=values, block_id=self.unique(name))
                    b.origin.update(nets=[na, nb], pins=pins, part=comp.designator)
                    for (kind, node), pin in zip(ends, ("a", "b"), strict=True):
                        rail = self.supply(node) if (
                            supplies and kind == "gnd" and btype == "resistor"
                            and node is not None
                            and self.board.net_role(node) == "power") else None
                        if kind == "node" and node is not None:
                            self.attach(node, f"{b.id}.{pin}")
                        elif rail is not None:
                            self.topo.connect(f"{b.id}.{pin}", f"{rail}.out")
                        elif kind == "gnd":
                            self.topo.connect(f"{b.id}.{pin}", f"{self.ground()}.g")
                done.add(comp.designator)

    def wire_nodes(self) -> None:
        for _node, refs in self.node_pins.items():
            for a, b in zip(refs, refs[1:], strict=False):
                self.topo.connect(a, b)


def _can_drive(model) -> bool:
    kind = str(model.model_type).lower()
    return any(k in kind for k in ("output", "i/o", "3-state", "open"))


def coupled_aggressors(board, project, xnets, victim: str, limit: int, *,
                       include: Sequence[str] = ()) -> tuple[list, list]:
    """The chosen signals and *limit* additional strongest neighbours.
    Consider coupling between neighbours even when neither of them is
    alongside the primary signal."""
    from fysa.coupling import ScanSettings, _scan_pairs, segments_of, stretches_between
    from fysa.solver2d.coupling_xsec import load_curves
    if limit <= 0 and not include:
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
              and (x.name in include or (limit and any(
                  board.net_role(n) == "signal" for n in x.nets)))]
    pairs = _scan_pairs(board, segments_of(board, xnets, others),
                        segments_of(board, xnets, [victim]), curves, s, lambda _m: None)
    ranked = [pairs[a, victim] for a in include if (a, victim) in pairs]
    ranked += sorted((p for (a, v), p in pairs.items()
                      if a not in include and v == victim and p.stretches),
                     key=lambda p: (-p.score, p.aggressor))[:limit]
    aggs = list(dict.fromkeys([*include, *(p.aggressor for p in ranked)]))
    between = stretches_between(board, xnets, aggs, settings=s, curves=curves) \
        if len(aggs) > 1 else []
    return ranked, between


def topology_from_net(board, project, net: str, *, settings: SimSettings | None = None,
                      models: ModelSet | None = None, aggressors: int = 0) -> Topology:
    """The extended net containing *net* and its strongest neighbours."""
    return net_topology(board, project, net, settings=settings, models=models,
                        aggressors=aggressors)[0]


def topology_from_pair(board, project, positive: str, negative: str, *,
                       settings: SimSettings | None = None,
                       models: ModelSet | None = None) -> Topology:
    """A differential link, including series parts on either leg."""
    return topology_from_selection(board, project, [positive, negative],
                                   pairs=[(positive, negative)], settings=settings, models=models)


def net_topology(board, project, net: str, *, settings: SimSettings | None = None,
                 models: ModelSet | None = None, aggressors: int = 0, xnets=None,
                 driver: Pin | None = None, supplies: bool = True
                 ) -> tuple[Topology, dict[Pin, str]]:
    """As topology_from_net, also returning the main signal's buffer IDs.

    Board Accurate SI passes an explicit driver so its pin selection agrees
    with the preceding linear run.
    """
    bld = _builder(board, project, settings, models)
    return _whole(bld, [net], xnets, (), aggressors, driver, supplies)


def _builder(board, project, settings, models) -> _Builder:
    bld = _Builder(board, project,
                   settings or SimSettings.from_dict(project.sim_settings if project else None),
                   models or ModelSet.from_dict(project.models if project else None))
    # Existing saved projects without a pad preference retain the original
    # SI Lab transfer. Board Accurate SI passes its resolved settings.
    bld.pads = settings.pads if settings is not None else bool(
        project and project.sim_settings.get("pads", False))
    return bld


def topology_from_selection(board, project, nets: Sequence[str], *,
                            segments: Sequence[SegRef] = (), scope: str = "whole",
                            pins: Sequence[Pin] = (), pairs: Sequence[tuple[str, str]] = (),
                            aggressors: int = 0, split_all: bool = False,
                            source_ohm: float = 50.0, load_ohm: float = 50.0,
                            settings: SimSettings | None = None, models: ModelSet | None = None,
                            xnets=None, pads: bool | None = None) -> Topology:
    """Convert Board selections into an independent editable circuit.

    Whole channels include their extended nets, loads and the coupling
    among them. Picked tracks and arcs keep their own boundaries even
    where adjacent sections have the same width. The two cut modes
    operate on one signal and omit branches outside the chosen path.
    """
    if not nets:
        raise ValueError("Select at least one signal.")
    if aggressors < 0:
        raise ValueError("The number of additional aggressors cannot be negative.")
    bld = _builder(board, project, settings, models)
    bld.selected = frozenset((r.net, r.layer_id, r.run, r.index) for r in segments)
    bld.split_all = split_all
    if pads is not None:
        bld.pads = pads
    if scope == "whole":
        return _whole(bld, nets, xnets, pairs, aggressors, mutual=True)[0]
    if scope not in ("path", "segments"):
        raise ValueError(f"Unknown extraction scope {scope!r}.")
    if len(nets) != 1 or pairs or aggressors:
        raise ValueError("For a cut, choose a single signal without coupled neighbours.")
    return _cut(bld, nets[0], xnets, scope, pins, segments, source_ohm, load_ohm)


def _extensions(bld: _Builder, xnets):
    if xnets is not None:
        return xnets
    rules = bld.project.xnet_rules if bld.project else {}
    return build_extended_nets(bld.board, XnetRules(
        rules.get("max_series_ohm", 1000.0), rules.get("min_series_farad", 10e-9)))


def _whole(bld: _Builder, names: Sequence[str], xnets, pairs: Sequence[tuple[str, str]],
           aggressors: int, driver: Pin | None = None, supplies: bool = True,
           *, mutual: bool = False) -> tuple[Topology, dict[Pin, str]]:
    from fysa.sim.crosstalk import choose_driver
    board, project, s, mset = bld.board, bld.project, bld.s, bld.m
    res = _extensions(bld, xnets)
    chosen = {x.name: x for x in map(res.of, names)}
    paired: dict[str, tuple[str, str]] = {}
    for pos, neg in pairs:
        legs = res.of(pos).name, res.of(neg).name
        if legs[0] == legs[1] or any(n not in chosen or n in paired for n in legs):
            raise ValueError(f"Select two distinct signals for {pos}/{neg}, each in one pair.")
        for n in legs:
            paired[n] = legs
    main = next(iter(chosen))
    # Keep P as the first conductor in a pair's coupled-line blocks.
    victim = paired[main][1] if main in paired else main
    extras = [n for n in chosen if n != victim]
    coupled, between = coupled_aggressors(board, project, res, victim, aggressors,
                                         include=extras)
    signals = dict(chosen)
    for pr in coupled:
        if pr.aggressor not in signals:
            signals[pr.aggressor] = res.of(pr.aggressor)
    drivers: dict[str, Pin] = {}
    for name, signal in list(signals.items()):
        drv = driver if name == main and driver else choose_driver(board, signal, project, mset, {})
        if drv is None:
            if name in chosen:
                raise ValueError(f"{name} has no active pin to drive it. "
                                 "Pick a run of segments and send just that section.")
            bld.notes.append(f"{name}: no active driver pin, omitted as an aggressor")
            del signals[name]
        else:
            drivers[name] = drv

    nets = [n for sx in signals.values() for n in sx.nets]
    stretches = [st for pr in coupled for st in pr.stretches]
    g = build_graph(board, nets, stretches, agg_stretches=between, bundle=len(signals) > 2,
                    track_origin=True, split_segments=bld.selected, split_all=bld.split_all,
                    pads=bld.pads, via_options=ViaOptions.from_settings(s), gaps=s.plane_gaps,
                    cap_esr_ohm=s.cap_esr_ohm, cap_esl_h=s.cap_esl_h, sides=s.side_copper,
                    mutual={n: name for name, sx in signals.items() for n in sx.nets}
                    if mutual and len(signals) > 2 else None)
    title = "/".join(paired[main]) if main in paired else main
    if len(chosen) > (2 if main in paired else 1):
        title = ", ".join(chosen)
    bld.topo.name = f"{title} from {board.path.name}"
    bld.topo.notes = (f"Sent from board mode: {board.path.name}, {title} "
                      f"({', '.join(n for x in chosen.values() for n in x.nets)})")
    added = [n for n in signals if n not in chosen]
    if added:
        bld.topo.notes += f" with aggressors {', '.join(added)}"
    bld.topo.notes += "."
    if _own_stimulus(bld, drivers[main], len(signals) > 1, main in paired):
        pass
    elif len(signals) > 1:
        rate = s.data_rate_bps if main in paired else 2 * s.clock_hz
        bld.topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=rate / 1e6, n_bits=127)
    else:
        bld.topo.settings["stimulus"].update(kind="step", window_ns=0.0)
    if len(signals) > 1 and not g.coupled and not g.bundles:
        bld.notes.append("No coupled stretches found. The selected traces are uncoupled.")
    elif len(signals) > 1:
        beside = {n for piece in [*g.coupled, *g.bundles] for n in piece.nets}
        bld.notes += [f"{name}: not beside any of the other signals, so nothing couples to it."
                      for name, sx in signals.items() if beside.isdisjoint(sx.nets)]
    sent = mset.activity(*drivers[main], s)
    for name, drv in drivers.items():
        act = mset.activity(*drv, s)
        if name not in paired.get(main, (main,)) and act != sent:
            bld.notes.append(f"{name}: its driver sends a {act.describe()} on the board. An SI Lab "
                             f"schematic has one stimulus, so here it runs at {main}'s rate.")
    _check_selection(g, bld.selected)
    _build_pieces(bld, g)
    quiet = _victims(board, project, res) if mutual else set()

    blocks: dict[Pin, str] = {}
    for name, sx in signals.items():
        if name in paired:
            pos, neg = paired[name]
            if name == pos:
                _add_pair(bld, g, (signals[pos], signals[neg]), (drivers[pos], drivers[neg]),
                          secondary=main not in (pos, neg), quiet={pos, neg} <= quiet)
            continue
        drv = drivers[name]
        pins = _active(board, sx)
        if len(pins) < 2:
            bld.notes.append(f"{name}: no separate receiver pin. Check the load.")
        for pin in pins:
            role = DRIVER if pin == drv else RECEIVER
            bid = _add_pin(bld, g, pin, role, drv, secondary=name != main, quiet=name if name in quiet else "")
            if name == main:
                blocks[pin] = bid
    bld.add_parts(set(nets), lambda d, p: g.pins.get((d, p)), supplies)
    if paired:
        bld.orient_pair_lines([g.pins[drivers[n]] for n in paired if drivers[n] in g.pins])
    return _finish(bld, g), blocks


def _victims(board, project, xnets) -> set[str]:
    """The signals tagged as victims, by hand or by a rule."""
    from fysa.signals import SignalRules, resolve_signals
    if project is None:
        return set()
    return set(resolve_signals(board, xnets, project.net_tags,
                               SignalRules.from_dict(project.signal_rules)).victims)


def _note_quiet(bld: _Builder, driver: str, signal: str) -> None:
    bld.notes.append(f"{driver}: {signal} is a victim, so its driver is held low and its receiver "
                     "shows the noise it picks up. Change the driver's Data to switch it.")


def _own_stimulus(bld: _Builder, drv: Pin, several: bool, pair: bool) -> bool:
    """Set the schematic's stimulus to the driver's own frequency and pattern,
    if it has them (:mod:`fysa.sim.stimulus`)."""
    from fysa.sim.stimulus import CLOCK, DATA
    st = bld.m.stimulus(*drv)
    if st is None:
        return False
    hz = bld.m.activity(*drv, bld.s).hz
    stim = bld.topo.settings["stimulus"]
    if st.pattern == CLOCK:
        stim.update(kind="clock", clock_mhz=hz / 1e6)
    elif st.pattern == DATA:
        stim.update(kind="prbs", bit_rate_mbps=hz / 1e6, n_bits=127)
    elif pair:
        return False
    elif several:                 # a frequency alone: as the settings' clock would be sent
        stim.update(kind="prbs", bit_rate_mbps=2 * hz / 1e6, n_bits=127)
    else:
        stim.update(kind="step", window_ns=0.0, clock_mhz=hz / 1e6, bit_rate_mbps=hz / 1e6)
    return True


def _check_selection(g: NetGraph, picked: frozenset[SegmentKey]) -> None:
    if picked:
        found = {k for piece in [*g.lines, *g.coupled, *g.bundles] for k in piece.segments}
        if not picked <= found:
            raise ValueError("Some picked segments are outside this signal or have no distinct "
                             "routed length. Check the selection.")


def _active(board, signal: ExtendedNet) -> list[Pin]:
    return [pin for n in signal.nets for pin in active_pins(board, n)]


def _record_buffer(bld: _Builder, g: NetGraph, block: Block, pins: Sequence[Pin]) -> None:
    block.origin.update(nets=[g.pin_nets[p] for p in pins], pins=[list(p) for p in pins],
                        part=pins[0][0])
    identity = " / ".join(".".join(p) for p in pins)
    if block.type == DRIVER and not any(
            (bld.project and bld.project.pin_role(*p) == DRIVER) or bld.m.driver_setup(*p)
            for p in pins):
        bld.notes.append(f"{identity}: inferred driver. Check the direction.")
    if block.p("source") == "ideal":
        bld.notes.append(f"{identity}: ideal {block.type} model")


def _add_pin(bld: _Builder, g: NetGraph, pin: Pin, role: str, drv: Pin | None = None,
             *, secondary: bool = False, quiet: str = "") -> str:
    d, p = pin
    params = bld.buffer_params(d, p, role)
    if role == DRIVER and secondary:
        params["data"] = "quiet low" if quiet else "other"
        if quiet:
            _note_quiet(bld, f"{d}.{p}", quiet)
    if role == RECEIVER and drv and params["source"] == "ideal":
        drive = bld.m.pin_model(*drv, DRIVER, bld.s).drive
        if drive is not None:
            params.update(vinh_v=round(drive.v_low + 0.7 * drive.swing, 3),
                          vinl_v=round(drive.v_low + 0.3 * drive.swing, 3))
    block = bld.topo.add_block(role, params=params, block_id=bld.unique(f"{d}_{p}"))
    _record_buffer(bld, g, block, [pin])
    bld.attach(g.pins[pin], f"{block.id}.{'out' if role == DRIVER else 'in'}")
    return block.id


def _add_pair(bld: _Builder, g: NetGraph, legs: tuple[ExtendedNet, ExtendedNet],
              tx: tuple[Pin, Pin], *, secondary: bool,
              quiet: bool = False) -> None:
    # Include every physical net on each side of series capacitors.
    remaining = [[p for p in _active(bld.board, leg) if p != source]
                 for leg, source in zip(legs, tx, strict=True)]
    if not all(remaining):
        raise ValueError(f"{legs[0].name}/{legs[1].name}: need a driver and receiver on each leg.")
    common = {d for d, _ in remaining[0]} & {d for d, _ in remaining[1]}
    rx = []
    for choices in remaining:
        tagged = [p for p in choices if bld.project and bld.project.pin_role(*p) == RECEIVER]
        receiver = sorted(tagged or [p for p in choices if p[0] in common] or choices)[-1]
        rx.append(receiver)
        for pin in choices:
            if pin != receiver:
                _add_pin(bld, g, pin, RECEIVER)
    if tx[0][0] != tx[1][0] or rx[0][0] != rx[1][0]:
        bld.notes.append("Differential pins span different parts. Check both endpoint models.")
    mset, s = bld.m, bld.s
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
            # The settings' input capacitance is a logic pin's. Board mode's
            # channel has the termination alone, plus what is set on the pin.
            own = mset.pins.get(f"{d}.{p}")
            set_c = isinstance(own, dict) and own.get("c") is not None
            params = {"source": "ideal", "diff": True, "r_diff_ohm": round(2 * s.tx_r_ohm, 3),
                      "c_in_pf": params.get("c_in_pf", 0.0) if set_c else 0.0}
        btype = "driver" if role == DRIVER else "receiver"
        pin = "out" if role == DRIVER else "in"
        b = bld.topo.add_block(btype, params=params, block_id=bld.unique(f"{d}_{'TX' if role == DRIVER else 'RX'}"))
        if role == DRIVER and secondary:
            b.params["data"] = "quiet low" if quiet else "other"
            if quiet:
                _note_quiet(bld, " / ".join(".".join(e) for e in ends),
                            f"{legs[0].name}/{legs[1].name}")
        _record_buffer(bld, g, b, ends)
        for leg, (dd, pp) in zip(("p", "n"), ends, strict=True):
            node = g.pins.get((dd, pp))
            if node is None:
                bld.notes.append(f"{dd}.{pp}: no routed copper reaches it; left out")
                continue
            bld.attach(node, f"{b.id}.{pin}.{leg}")


def _cut(bld: _Builder, name: str, xnets, scope: str, pins: Sequence[Pin],
         segments: Sequence[SegRef], source_ohm: float, load_ohm: float) -> Topology:
    """Extract a single route. Every cut end receives an explicit buffer."""
    from fysa.prelayout.board_cut import isolate_segments, pin_path
    if not all(np.isfinite(r) and r >= 0 for r in (source_ohm, load_ohm)):
        raise ValueError("Source and load resistances must be finite and non-negative.")
    board = bld.board
    cut = scope == "segments"
    if cut and not segments:
        raise ValueError("Pick a connected run of segments first.")
    if cut and board.net_role(name) in ("ground", "power"):
        signal = ExtendedNet(name, (name,), (), ())
        bld.notes.append("Isolated rail section. Plane and supply connections are omitted.")
    else:
        signal = _extensions(bld, xnets).of(name)
    if cut:
        net = segments[0].net
        if net not in signal.nets or any(s.net != net for s in segments):
            raise ValueError("Pick a connected run of segments of one net.")
        g = build_graph(board, [net], track_origin=True, split_segments=bld.selected,
                        isolated=True, via_options=ViaOptions.from_settings(bld.s), gaps=bld.s.plane_gaps,
                        cap_esr_ohm=bld.s.cap_esr_ohm, cap_esl_h=bld.s.cap_esl_h,
                        sides=bld.s.side_copper)
        _check_selection(g, bld.selected)
        first = segments[0]
        start, end = isolate_segments(g, bld.selected,
                                      (first.net, first.layer_id, first.run, first.index))
        pins = ()
        parts: set[str] = set()
        desc = f"{net} selected segments"
        bld.notes.append("Only the selected copper and connecting vias are included. "
                         "Original drivers, loads and neighbouring signals are omitted.")
    else:
        if len(pins) != 2 or pins[0] == pins[1]:
            raise ValueError("Choose two different pins of the signal.")
        g = build_graph(board, signal.nets, track_origin=True, split_all=bld.split_all,
                        split_segments=bld.selected, join_unrouted=False, pads=bld.pads,
                        via_options=ViaOptions.from_settings(bld.s), gaps=bld.s.plane_gaps,
                        cap_esr_ohm=bld.s.cap_esr_ohm, cap_esl_h=bld.s.cap_esl_h,
                        sides=bld.s.side_copper)
        start, end, parts = pin_path(board, g, signal, pins[0], pins[1])
        g.pad_stubs.clear()  # As with open via stubs, these lie outside the path.
        desc = f"{name} {'.'.join(pins[0])} to {'.'.join(pins[1])}"
        bld.notes.append("Shortest routed path only. Branches, shunts, stubs and neighbours "
                         "outside the path are omitted.")
    bld.topo.name = f"{desc} from {board.path.name}"
    bld.topo.notes = f"Sent from board mode: {board.path.name}, {desc}."
    if not (pins and _own_stimulus(bld, pins[0], False, False)):
        bld.topo.settings["stimulus"].update(kind="step", window_ns=0.0)
    _build_pieces(bld, g)
    if parts:
        bld.add_parts(set(signal.nets), lambda d, p: g.pins.get((d, p)), only=parts)
    active = set(_active(board, signal)) if pins else set()
    for i, node in enumerate((start, end)):
        role = RECEIVER if i else DRIVER
        if pins and pins[i] in active:
            _add_pin(bld, g, pins[i], role, pins[0] if pins[0] in active else None)
            continue
        if role == DRIVER:
            params = {"source": "ideal", "v_low_v": 0.0, "v_high_v": bld.s.v_io,
                      "r_out_ohm": source_ohm, "rise_ps": bld.s.rise_s * 1e12,
                      "fall_ps": bld.s.rise_s * 1e12}
            bid, port = "CUT_SOURCE", "out"
            bld.notes.append(f"Cut source: {source_ohm:g} ohm ideal driver.")
        else:
            params = {"source": "ideal", "r_in_ohm": load_ohm, "c_in_pf": 0.0,
                      "vinl_v": 0.3 * bld.s.v_io, "vinh_v": 0.7 * bld.s.v_io}
            bid, port = "CUT_LOAD", "in"
            load = f"{load_ohm:g} ohm" if load_ohm else "high impedance"
            bld.notes.append(f"Cut load: {load}, no input capacitance.")
        b = bld.topo.add_block(role, params=params, block_id=bld.unique(bid))
        if pins:
            b.origin.update(pins=[list(pins[i])], nets=[g.pin_nets[pins[i]]])
        else:
            b.origin.update(nets=[segments[0].net])
        b.origin.update(cut=True)
        bld.attach(node, f"{b.id}.{port}")
    return _finish(bld, g)


def _build_pieces(bld: _Builder, g) -> None:
    for p in (g.lines if bld.split_all else _merged_lines(g, bld.selected)):
        bld.add_line(p)
    for p in g.pad_stubs:
        bld.add_line(p, pad_stub=True)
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
    if bld.by_fields:
        bld.notes.append("Vias are sent as the line with the inductance (at 1 GHz) and "
                         "capacitance of their field solution: its Dk gives that line's delay, and "
                         "is not the board's.")
    if bld.notes:
        bld.topo.notes += "\n" + "\n".join(bld.notes)
    auto_layout(bld.topo)
    return bld.topo


def _merged_lines(g, selected: frozenset[SegmentKey] = frozenset()) -> list[LinePiece]:
    """Line pieces with runs of the same net, layer and width joined where
    nothing else attaches between them."""
    ends: dict[str, list[int]] = defaultdict(list)
    for i, p in enumerate(g.lines):
        ends[p.a].append(i)
        ends[p.b].append(i)
    busy = set(g.pins.values())
    for line in g.lines:
        if line.pad or not selected.isdisjoint(line.segments):
            busy.update((line.a, line.b))
    for p in [*g.barrels, *g.coupled, *g.bundles, *g.pad_stubs]:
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
                                  p.length_mm + q.length_mm,
                                  segments=tuple(dict.fromkeys((*p.segments, *q.segments))),
                                  spans=p.spans + q.spans)
            alive[j] = False
            ends[node] = []
            ends[b] = [i if k == j else k for k in ends[b]]
            changed = True
    return [p for p, ok in zip(pieces, alive, strict=True) if ok]
