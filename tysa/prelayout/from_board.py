"""A routed board signal as a What-if topology ("send to What-if").

The signal's extended net (its nets joined through series parts) is turned
into the graph the board simulations use (:func:`tysa.sim.netgraph.build_graph`)
and each piece becomes a block:

* a routed section is a line defined by **RLGC**: L and C per mm from the 2D
  field solver for its layer and width, DC and skin resistance from its
  copper (roughness from the simulation settings), and the loss tangent of
  the dielectric around it - the same numbers board mode uses. Consecutive
  sections of one layer and width with nothing attached between them are
  merged;
* a via is its barrel (a simple line of its impedance and Dk); a stub past
  the last used layer is left open at its far end;
* a coupled stretch of a differential pair is a **coupled-lines** block with
  the stretch's L and C matrices;
* series parts between the nets, and parts to a supply or ground (AC
  ground), are resistors, capacitors and inductors;
* the driver and receivers are the pins board mode picks (tagged roles,
  else IBIS outputs, else by designator): IBIS where the project assigns a
  file to the part (the pin's own model and package), else ideal from the
  simulation settings and pin models.

The result is a starting point to experiment on (change a length, swap a
buffer, add a termination) without touching the design.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict

from tysa.prelayout.topology import Topology, auto_layout
from tysa.sim.circuit import coupled_lc
from tysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from tysa.sim.netcircuit import _layer_loss_params, active_pins
from tysa.sim.netgraph import BarrelPiece, CoupledPiece, LinePiece, build_graph
from tysa.sim.settings import SimSettings
from tysa.solver2d.board_xsec import trace_impedance
from tysa.xnets import build_extended_nets, part_value, two_terminal_elements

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
        from tysa.sim import loss as lossmod
        st = self.board.stackup
        ti = trace_impedance(st, layer, width)
        t_m, h_m, df = _layer_loss_params(st, layer)
        w_m = width * 1e-3
        rough = lossmod.Hammerstad(self.s.roughness_um * 1e-6) if self.s.roughness_um > 0 \
            else None
        rdc = lossmod.dc_resistance(w_m, t_m)
        rs = float(lossmod.ac_resistance(1e9, w_m, t_m, roughness=rough, h_m=h_m))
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

    def add_barrel(self, p: BarrelPiece) -> None:
        b = self.topo.add_block("tline", params={
            "definition": "simple", "z0_ohm": round(p.z0, 3), "eps_eff": round(p.dk, 3),
            "length_mm": round(p.length_mm, 4)}, block_id=self.unique("VIA_STUB" if p.stub
                                                                     else "VIA"))
        self.attach(p.a, f"{b.id}.a")
        self.attach(p.b, f"{b.id}.b")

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

    def layer_name(self, layer_id: int) -> str:
        st = self.board.stackup
        return st.layer(layer_id).name if st.has_layer(layer_id) else str(layer_id)

    # --- buffers -----------------------------------------------------------------

    def buffer_params(self, designator: str, pin: str, role: str) -> dict:
        """IBIS where the project assigns a file to the part, else ideal."""
        spec = self.m.part(designator)
        path = spec.get("ibis")
        if path:
            try:
                from tysa.sim.ibis import find_model_for_pin, load_ibis
                ib = load_ibis(path)
                comp = spec.get("component") or (next(iter(ib.components))
                                                  if len(ib.components) == 1 else None)
                model = find_model_for_pin(ib, comp, pin) if comp else None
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

    def add_parts(self, nets: set[str], pin_node) -> None:
        done: set[str] = set()
        gnd_id: str | None = None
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
                        ends.append(("gnd", None))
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
                    if kind == "node" and node is not None:
                        self.attach(node, f"{b.id}.{pin}")
                    elif kind == "gnd":
                        if gnd_id is None:
                            gnd_id = self.topo.add_block("ground", block_id="GND").id
                        self.topo.connect(f"{b.id}.{pin}", f"{gnd_id}.g")
                done.add(comp.designator)

    @staticmethod
    def _pin_of(comp, net: str, label: str, side: int, pin_node) -> str | None:
        from tysa.sim.netcircuit import _pin_for_net
        pin = _pin_for_net(comp, net, label, side)
        return pin_node(comp.designator, pin)

    def wire_nodes(self) -> None:
        for _node, refs in self.node_pins.items():
            for a, b in zip(refs, refs[1:], strict=False):
                self.topo.connect(a, b)


def topology_from_net(board, project, net: str, *, settings: SimSettings | None = None,
                      models: ModelSet | None = None) -> Topology:
    """The extended net containing *net* as a What-if topology."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    res = build_extended_nets(board)
    x = res.of(net)
    from tysa.sim.crosstalk import choose_driver
    drv = choose_driver(board, x, project, mset, {})
    if drv is None:
        raise ValueError(f"{x.name} has no active pin to drive it")
    pins = [(d, p) for n in x.nets for d, p in active_pins(board, n)]
    g = build_graph(board, x.nets)
    bld = _Builder(board, project, s, mset)
    bld.topo.name = f"{x.name} from {board.path.name}"
    bld.topo.notes = (f"Sent from board mode: {board.path.name}, signal {x.name} "
                      f"({', '.join(x.nets)}).")
    bld.topo.settings["stimulus"].update(kind="step", window_ns=0.0)
    _build_pieces(bld, g)

    def pin_node(d: str, p: str) -> str | None:
        return g.pins.get((d, p))
    for d, p in pins:
        node = pin_node(d, p)
        if node is None:
            bld.notes.append(f"{d}.{p}: no routed copper reaches it; left out")
            continue
        role = DRIVER if (d, p) == drv else RECEIVER
        btype = "driver" if role == DRIVER else "receiver"
        b = bld.topo.add_block(btype, params=bld.buffer_params(d, p, role),
                               block_id=bld.unique(f"{d}_{p}"))
        bld.attach(node, f"{b.id}.{'out' if btype == 'driver' else 'in'}")
    bld.add_parts(set(x.nets), pin_node)
    return _finish(bld, g)


def topology_from_pair(board, project, positive: str, negative: str, *,
                       settings: SimSettings | None = None,
                       models: ModelSet | None = None) -> Topology:
    """A differential pair as a What-if topology: each leg's routing, the
    coupled stretches as coupled lines, a differential driver and receiver."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    from tysa.sim.channel import _ends, pair_stretches
    tx, rx = _ends(board, project, [positive, negative], mset)
    if len(tx) != 2 or len(rx) != 2:
        raise ValueError(f"{positive} / {negative}: no driver and receiver on both legs")
    g = build_graph(board, [positive, negative], pair_stretches(board, positive, negative))
    bld = _Builder(board, project, s, mset)
    bld.topo.name = f"{positive}/{negative} from {board.path.name}"
    bld.topo.notes = f"Sent from board mode: {board.path.name}, pair {positive} / {negative}."
    bld.topo.settings["stimulus"].update(kind="prbs", bit_rate_mbps=s.data_rate_bps / 1e6)
    _build_pieces(bld, g)
    for role, ends in ((DRIVER, tx), (RECEIVER, rx)):
        d, p = ends[0]
        params = bld.buffer_params(d, p, role)
        params["diff"] = True
        if params.get("source") == "ideal" and role == DRIVER:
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
    for p in g.barrels:
        bld.add_barrel(p)
    for p in g.coupled:
        bld.add_coupled(p)
    if g.bundles:
        bld.notes.append(f"{len(g.bundles)} coupled bundle(s) of three or more lines not "
                         "carried over")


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
