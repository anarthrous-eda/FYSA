"""A topology at one corner as a linear circuit plus its nonlinear IBIS pads.

:func:`build` turns every wire-joined group of pins into a circuit node (a
pair's pins into two, ``.p`` and ``.n``; a ground symbol's group into
ground) and stamps each block:

* an **ideal driver** is a Thevenin source per leg (a pattern between two
  levels behind its output resistance); an **ideal receiver** its input
  capacitance and resistances;
* an **IBIS driver or receiver** is a *device* at its die node - the
  behavioural buffer of :mod:`fysa.prelayout.buffer`, left to the engine -
  with ``C_comp`` there, and its package (the file's R/L/C, or a Touchstone
  model) to the pin; a pair's on-die termination is the [Series Pin
  Mapping] model between its die nodes;
* **lines** are multiconductor transmission lines or Touchstone blocks
  (:mod:`fysa.prelayout.lines`); a **via** is the line of its barrel, with
  an open line for each stub; **R, L, C** and **terminations** are lumped;
  a termination to Vtt or a Thevenin pair has a DC source;
* a **supply rail** is an ideal supply behind a series R and L (and, when
  given, a Touchstone PDN's self impedance) to its power node ``vdd``, a
  series R and L from its ground node ``vss`` to ground, and a decoupling
  capacitor between the two. An IBIS driver that names the rail takes its
  pull-up and pull-down references - and ``C_comp`` - from those nodes
  instead of ideal rails (:mod:`fysa.prelayout.supply`). A topology
  without a rail block is unchanged.
* a **Multiport PDN** supplies all its assigned rails from one impedance
  matrix, including quiet rails. Each rail retains its additional local
  components and return connection.

Every block pin (and every die node) is a *probe*. A differential terminal
has a pair probe for Vp - Vn and separate .p and .n probes for its pins.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

import numpy as np

from fysa.sim.circuit import GROUND, Circuit, FreqFn
from fysa.sim.dispersion import DISPERSION_NOTE, Microstrip, add_dispersion
from fysa.sim.ibis import Corner, pin_parasitics
from fysa.sim.ibis_index import IbisLibrary, open_library
from fysa.sim.pdn import PdnPort, pdn_map
from fysa.solver2d.lines import LineParams
from fysa.prelayout.buffer import Buffer, make_buffer
from fysa.prelayout.lines import (
    LineModel,
    line_model,
    load_network,
    network_admittance,
    network_delay,
    parse_ports,
    via_line,
)
from fysa.prelayout.multiport import SharedPdn, shared_pdn
from fysa.prelayout.topology import Block, Topology

log = logging.getLogger(__name__)

#: Least series resistance (ohm) of a line or inductor. With none at all it is
#: purely reactive at the solver's DC floor, and the operating point, which
#: keeps the conductances only, would see an open circuit instead of a short.
R_SHORT_OHM = 1e-6

#: Leak to ground (S) that holds a conductor nothing else holds at DC, such as
#: an unconnected line beside a driven one. The solver's own gmin is lost in
#: rounding beside the conductance of a line (up to 1 / R_SHORT_OHM): the
#: matrix is then singular, or the conductor sits at an arbitrary voltage.
G_HOLD_S = 1e-6


def _series_r(lm: LineModel) -> FreqFn:
    """A line's series impedance per metre, or the least resistance if it
    has none."""
    if lm.r_fn is not None:
        return lm.r_fn
    r = R_SHORT_OHM / max(lm.length_m, 1e-9)
    return lambda f: np.broadcast_to(r * np.eye(lm.n), (len(f), lm.n, lm.n))


def _line_fns(lm: LineModel) -> tuple[FreqFn, FreqFn | None]:
    """A line's series impedance beyond jwL and shunt admittance beyond jwC,
    with a single microstrip's dispersion."""
    r, g = _series_r(lm), lm.g_fn
    if lm.microstrip is None or lm.n > 1:
        return r, g
    assert lm.L is not None and lm.C is not None
    return add_dispersion(lm.microstrip, float(lm.L[0, 0]), float(lm.C[0, 0]), r, g)


@dataclass
class Device:
    """A nonlinear IBIS pad: its die node, buffer and role. *polarity* -1
    is the inverting leg of a pair."""
    block: str
    leg: str                       # "", "p" or "n"
    node: str
    buffer: Buffer
    driving: bool
    polarity: int = 1
    delay_s: float = 0.0
    data: str = "main"
    variant: int = 0               # which uncorrelated pattern an "other" driver plays
    #: the power and ground nodes of its supply rail block (None: ideal)
    vdd: str | None = None
    vss: str | None = None
    #: whether its clamps sit on those nodes too
    clamps_on_rail: bool = True


@dataclass
class Rail:
    """A supply rail block: its power and ground nodes (None for a pin
    wired straight to ground), the supply values behind them and the noise
    limit."""
    block: str
    vdd: str | None
    vss: str | None
    v_supply: float
    v_ground: float = 0.0
    limit_v: float = 0.0
    compare_ideal: bool = True
    #: the block's decoupling capacitance between its two nodes (F)
    c_decap_f: float = 0.0
    #: the driver blocks on it
    drivers: list[str] = field(default_factory=list)


@dataclass
class Source:
    """A linear voltage source (already in the circuit, by *name*): a
    pattern between ``v_low`` and ``v_high`` with linear edges, or DC."""
    name: str
    block: str
    kind: str                      # "pattern" | "dc"
    v_low: float = 0.0
    v_high: float = 0.0
    rise_s: float = 0.0
    fall_s: float = 0.0
    polarity: int = 1
    delay_s: float = 0.0
    data: str = "main"
    variant: int = 0


@dataclass
class AmiModelRef:
    """An IBIS-AMI library to run: its block, library, .ami file and the
    user's parameter overrides."""
    block: str
    lib: Path
    ami: Path
    overrides: dict[str, str] = field(default_factory=dict)


@dataclass
class Receiver:
    """What a receiver's results are judged against."""
    block: str
    probe: str                     # probe label of the pad (die) or pin
    pin_probe: str
    diff: bool
    vinh: float | None = None
    vinl: float | None = None
    vth_diff: float | None = None
    #: IBIS-AMI: the algorithmic library and .ami file to run after the pad
    ami_lib: Path | None = None
    ami_file: Path | None = None
    ami_overrides: dict[str, str] = field(default_factory=dict)


@dataclass
class Netlist:
    circuit: Circuit
    devices: list[Device] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    #: label -> (node, inverting node or None)
    probes: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    receivers: list[Receiver] = field(default_factory=list)
    drivers: list[str] = field(default_factory=list)     # probe labels of driving pins
    #: transmitters whose IBIS-AMI library runs (FFE) before the channel
    tx_ami: list[AmiModelRef] = field(default_factory=list)
    #: driver block -> its "other" pattern number (aggressors differ)
    variants: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    #: fastest edge (10-90 %, s) and longest delay (s), for the time step and window
    edge_min_s: float = 1e-9
    #: Microstrip lines by block, with how many conductors each has.
    microstrips: dict[str, tuple[Microstrip, int]] = field(default_factory=dict)
    delay_total_s: float = 0.0
    #: Touchstone data above this frequency is held at its last point
    f_data_max: float | None = None
    line_summaries: dict[str, str] = field(default_factory=dict)
    line_delays_s: dict[str, float] = field(default_factory=dict)
    line_sections: dict[str, LineParams] = field(default_factory=dict)
    #: the two ends of every line conductor (joined at DC)
    conductors: list[tuple[str, str]] = field(default_factory=list)
    #: a coupled-lines block: crosstalk follows the slope of the edges
    crosstalk: bool = False
    #: supply rail blocks that feed at least one IBIS driver
    rails: list[Rail] = field(default_factory=list)
    # Branches stamped by each component. Retain their exact admittances
    # for transient current probes, including package models and ESL/ESR.
    branch_ranges: dict[str, range] = field(default_factory=dict)
    pdn_summaries: dict[str, str] = field(default_factory=dict)
    pdns: dict[str, SharedPdn] = field(default_factory=dict)


class _Nodes:
    """Conductor-level union of pins into nodes."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}
        self.ground: set[str] = set()

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb

    def node(self, key: str) -> str:
        r = self.find(key)
        if any(self.find(g) == r for g in self.ground):
            return GROUND
        return r


def _conductors(topo: Topology) -> tuple[_Nodes, dict[str, int]]:
    nodes = _Nodes()
    widths: dict[str, int] = {}
    for b in topo.blocks:
        for pin, w in topo.pins_of(b):
            ref = f"{b.id}.{pin}"
            widths[ref] = w
            if w == 2:
                nodes.find(f"{ref}.p")
                nodes.find(f"{ref}.n")
            else:
                nodes.find(ref)
            if b.type == "ground":
                nodes.ground.add(ref)
    for a, c in topo.physical_wires():
        if widths.get(a, 1) == widths.get(c, 1) == 1:
            nodes.join(a, c)
    return nodes, widths


_buffers: dict[tuple, Buffer] = {}


def ibis_buffer(path: Path, model: str, corner: str) -> tuple[Buffer, IbisLibrary]:
    """The buffer (cached) and the library it came from."""
    lib = open_library(path)
    st = path.stat()
    key = (str(path.resolve()), st.st_mtime_ns, model, corner)
    buf = _buffers.get(key)
    if buf is None:
        buf = make_buffer(lib.model(model), cast(Corner, corner))
        _buffers[key] = buf
    return buf, lib


def build(topo: Topology, corner: str = "typ", *, ideal_rails: bool = False) -> Netlist:
    """The circuit of *topo* at IBIS *corner* (``typ``, ``min`` or ``max``).
    *ideal_rails*: use a stiff feed at the shared PDN's configured bias.
    Standalone rails retain the original IBIS ideal-reference comparison.
    Raises ValueError when a block can't be built."""
    if ideal_rails:
        topo = topo.copy()
        models = {b.id: b for b in topo.blocks if b.type == "pdn"}
        shared = set()
        for b in topo.blocks:
            if b.type == "rail" and (group := str(b.p("pdn_group")).strip()) in models:
                # Keep the IBIS reference pins and the exact same nominal
                # voltage, even if the device corner has a different VCC.
                shared.add(b.id)
                b.params.update(pdn_group="", voltage_v=models[group].p("voltage_v"),
                                r_vdd_mohm=0., l_vdd_nh=0., r_vss_mohm=0., l_vss_nh=0.,
                                c_decap_nf=0.)
        topo.blocks = [b for b in topo.blocks if b.type != "pdn"]
        for b in topo.blocks:
            if b.type == "driver" and str(b.p("rail")).strip() not in shared:
                b.params["rail"] = ""
    nodes, widths = _conductors(topo)
    c = Circuit()
    net = Netlist(circuit=c)
    k = 0
    for b in topo.blocks:
        if b.type == "driver" and b.p("data") == "other":
            net.variants[b.id] = k
            k += 1
    edges: list[float] = []

    def pin_nodes(b: Block, pin: str) -> list[str]:
        ref = f"{b.id}.{pin}"
        if widths.get(ref) == 2:
            return [nodes.node(f"{ref}.p"), nodes.node(f"{ref}.n")]
        return [nodes.node(ref)]

    def probe(label: str, ns: list[str]) -> None:
        net.probes[label] = (ns[0], ns[1] if len(ns) > 1 else None)
        if widths.get(label) == 2:
            # Both aliases use the same solved node voltages as the pair.
            net.probes[f"{label}.p"] = (ns[0], None)
            net.probes[f"{label}.n"] = (ns[1], None)

    for b in topo.blocks:
        try:
            start = len(c.branches)
            _stamp(topo, b, corner, c, net, pin_nodes, probe, edges)
            net.branch_ranges[b.id] = range(start, len(c.branches))
        except (OSError, KeyError) as e:
            raise ValueError(f"{b.id}: {e}") from e
    _shared_sources(topo, net, pin_nodes)
    # Every node must be reachable from ground through something: a node
    # touched by nothing but wires (an unconnected pin) is fine - gmin holds it.
    for a, bn in list(net.probes.values()):
        for nd in (a, bn):
            if nd is not None and nd != GROUND and not c.has_node(nd):
                c.add_g(nd, GROUND, 1e-12)
    _hold_floating(net)
    net.edge_min_s = min(edges) if edges else 1e-9
    _dispersion_notes(net)
    return net


def _dispersion_notes(net: Netlist) -> None:
    """Where microstrip dispersion would matter at the fastest edge here but is
    left out, or its formula is outside its published range."""
    f = 0.35 / net.edge_min_s
    for bid, (ms, n) in net.microstrips.items():
        rise = float(ms.eps_ratio(np.array([f]))[0]) - 1.0
        if rise <= DISPERSION_NOTE:
            continue
        if n > 1:
            net.notes.append(f"{bid}: coupled microstrips are solved without dispersion (a single "
                             f"trace there would have an effective Dk {100 * rise:.0f} % higher at "
                             f"{f / 1e9:.3g} GHz)")
        elif why := ms.outside(f):
            net.notes.append(f"{bid}: microstrip dispersion is outside its formula's published "
                             f"range ({why})")


def _hold_floating(net: Netlist) -> None:
    """Tie every group of nodes joined at DC, but with no DC path to ground,
    to ground through :data:`G_HOLD_S`."""
    c = net.circuit
    groups = _Nodes()
    for a, b in net.conductors:
        groups.join(a, b)
    dc = np.array([0.0])
    for br in c.branches:
        if float(np.real(br.y(dc)[0])) > 1e-9:          # not a capacitor
            groups.join(br.a, br.b)
    for d in net.devices:
        i, _ = d.buffer.current(np.linspace(0.0, d.buffer.vcc, 5))
        if d.driving or np.max(np.abs(i)) > 1e-8:
            groups.join(d.node, GROUND)
    lines = {nd for ends in net.conductors for nd in ends}
    for blk in c.blocks:
        # S-parameter data: its DC paths are its own.
        if not lines.issuperset(blk.nodes):
            for nd in blk.nodes:
                groups.join(nd, GROUND)
    held = {groups.find(GROUND)}
    for a, _ in net.conductors:
        root = groups.find(a)
        if root not in held:
            held.add(root)
            c.add_g(a, GROUND, G_HOLD_S)


def _stamp(topo: Topology, b: Block, corner: str, c: Circuit, net: Netlist, pin_nodes,
           probe, edges: list[float]) -> None:
    t = b.type
    if t == "driver":
        pins = pin_nodes(b, "out")
        probe(f"{b.id}.out", pins)
        if b.p("enabled"):
            net.drivers.append(f"{b.id}.out")
        if b.p("source") == "ideal":
            _ideal_driver(b, pins, c, net, edges)
        else:
            rail = None
            rail_id = str(b.p("rail")).strip()
            if rail_id:
                rb = topo.block(rail_id)
                rail = (_rail_node(pin_nodes(rb, "vdd")[0]), _rail_node(pin_nodes(rb, "vss")[0]))
            _ibis_block(topo, b, corner, pins, c, net, probe, edges,
                        driving=bool(b.p("enabled")), rail=rail)
    elif t == "pdn":
        return  # stamped after every associated rail and its local components
    elif t == "rail":
        _rail(topo, b, corner, pin_nodes, c, net, probe)
    elif t == "receiver":
        pins = pin_nodes(b, "in")
        probe(f"{b.id}.in", pins)
        if b.p("source") == "ideal":
            for nd in pins:
                if b.si("c_in_pf") > 0:
                    c.add_c(nd, GROUND, b.si("c_in_pf"))
                if float(b.p("r_in_ohm")) > 0:
                    c.add_r(nd, GROUND, float(b.p("r_in_ohm")))
            if b.is_diff and float(b.p("r_diff_ohm")) > 0:
                c.add_r(pins[0], pins[1], float(b.p("r_diff_ohm")))
            net.receivers.append(Receiver(
                b.id, f"{b.id}.in", f"{b.id}.in", b.is_diff,
                vinh=float(b.p("vinh_v")), vinl=float(b.p("vinl_v")),
                vth_diff=float(b.p("vth_diff_v"))))
        else:
            _ibis_block(topo, b, corner, pins, c, net, probe, edges, driving=False)
    elif t == "tline":
        a, bb = pin_nodes(b, "a"), pin_nodes(b, "b")
        probe(f"{b.id}.a", a)
        probe(f"{b.id}.b", bb)
        lm = line_model(b, topo.resolve)
        net.line_summaries[b.id] = lm.summary
        net.line_delays_s[b.id] = lm.delay_s
        if lm.section is not None:
            net.line_sections[b.id] = lm.section
        net.delay_total_s += lm.delay_s
        if lm.network is not None:
            order = [*a, *bb]
            nodes_by_port = [""] * len(order)
            for k, port in enumerate(lm.ports):
                nodes_by_port[port] = order[k]
            c.add_block(nodes_by_port, network_admittance(lm.network, lm.delay_s), b.id)
            fmax = float(lm.network.freqs_hz[-1])
            net.f_data_max = fmax if net.f_data_max is None else min(net.f_data_max, fmax)
        else:
            assert lm.L is not None and lm.C is not None
            net.conductors += zip(a, bb, strict=True)
            if lm.microstrip is not None:
                net.microstrips[b.id] = (lm.microstrip, lm.n)
            r, g = _line_fns(lm)
            c.add_mtl(a, bb, lm.L, lm.C, lm.length_m, r_per_m=r, g_per_m=g, label=b.id)
    elif t == "via":
        a, bb = pin_nodes(b, "a"), pin_nodes(b, "b")
        probe(f"{b.id}.a", a)
        probe(f"{b.id}.b", bb)
        lm = via_line(b)
        net.line_summaries[b.id] = lm.summary
        net.line_delays_s[b.id] = lm.delay_s
        # The barrel between the layers, then what runs on past each, open.
        parts = [(a, bb, lm)]
        for end, near in (("a", a), ("b", bb)):
            stub = b.si(f"stub_{end}_mm")
            if stub > 0:
                tip = [f"{b.id}.{end}|stub{i}" for i in range(lm.n)]
                parts.append((near, tip, replace(lm, length_m=stub,
                                                 delay_s=lm.delay_s * stub / lm.length_m)))
        for near, far, part in parts:
            assert part.L is not None and part.C is not None
            net.delay_total_s += part.delay_s
            net.conductors += zip(near, far, strict=True)
            c.add_mtl(near, far, part.L, part.C, part.length_m, r_per_m=_series_r(part),
                      label=b.id)
    elif t == "coupled":
        from fysa.prelayout.lines import coupled_line
        lm = coupled_line(b)
        net.crosstalk = True
        near = [pin_nodes(b, f"a{i + 1}")[0] for i in range(lm.n)]
        far = [pin_nodes(b, f"b{i + 1}")[0] for i in range(lm.n)]
        for i in range(lm.n):
            probe(f"{b.id}.a{i + 1}", [near[i]])
            probe(f"{b.id}.b{i + 1}", [far[i]])
        net.line_summaries[b.id] = lm.summary
        net.line_delays_s[b.id] = lm.delay_s
        net.delay_total_s += lm.delay_s
        if lm.microstrip is not None:
            net.microstrips[b.id] = (lm.microstrip, lm.n)
        assert lm.L is not None and lm.C is not None
        net.conductors += zip(near, far, strict=True)
        c.add_mtl(near, far, lm.L, lm.C, lm.length_m, r_per_m=_series_r(lm), g_per_m=lm.g_fn,
                  label=b.id)
    elif t in ("resistor", "capacitor", "inductor"):
        (na,), (nb,) = pin_nodes(b, "a"), pin_nodes(b, "b")
        probe(f"{b.id}.a", [na])
        probe(f"{b.id}.b", [nb])
        if t == "resistor":
            c.add_r(na, nb, float(b.p("r_ohm")))
        elif t == "capacitor":
            c.add_rlc_series(na, nb, r=float(b.p("esr_ohm")), l=b.si("esl_nh"),
                             c=b.si("c_pf"))
        else:
            c.add_rlc_series(na, nb, r=max(float(b.p("r_ohm")), R_SHORT_OHM), l=b.si("l_nh"))
    elif t == "termination":
        ns = pin_nodes(b, "a")
        probe(f"{b.id}.a", ns)
        _termination(b, ns, c, net)
    elif t == "nport":
        path = topo.resolve(b.p("sparam_file"))
        if path is None or not path.exists():
            raise ValueError("Touchstone file not found")
        nw = load_network(path)
        ns = [pin_nodes(b, f"p{i + 1}")[0] for i in range(nw.n_ports)]
        for i, nd in enumerate(ns):
            probe(f"{b.id}.p{i + 1}", [nd])
        c.add_block(ns, network_admittance(nw, network_delay(nw)), b.id)
        fmax = float(nw.freqs_hz[-1])
        net.f_data_max = fmax if net.f_data_max is None else min(net.f_data_max, fmax)
    # ground: its pin's node is ground already


def _rail_node(node: str) -> str | None:
    """A rail pin's node, or None when it is wired straight to ground."""
    return None if node == GROUND else node


def _pdn_note(b: Block, port: PdnPort, warning: str) -> str:
    """A supply block adds to the imported network. Flag numerical matches
    without dropping any intentional extra component from the circuit."""
    parts = [f"PDN port {int(b.p('pdn_port'))} ({port.name}). {port.description}."]
    if warning:
        parts.append(warning)
    included = port.included_elements
    if included:
        via = included.get("via_l_h", 0.0)
        pkg = included.get("package_l_h", 0.0)
        matches = []
        for field_name, label, values in (
            ("r_vdd_mohm", "Power path R", (included.get("package_r_ohm", 0.0),)),
            ("l_vdd_nh", "Power path L", (via, pkg, via + pkg)),
            ("c_decap_nf", "Decoupling C", (included.get("package_c_f", 0.0),)),
        ):
            if any(v > 0 and math.isclose(b.si(field_name), v, rel_tol=1e-6) for v in values):
                matches.append(label)
        if matches:
            parts.append("Possible double counting. Check " + ", ".join(matches)
                         + " against the imported values. Set matching fields to zero unless "
                         "they represent additional components.")
    return " ".join(parts)


def _shared_sources(topo: Topology, net: Netlist, pin_nodes) -> None:
    for model in topo.blocks:
        if model.type != "pdn":
            continue
        members = sorted((b for b in topo.blocks if b.type == "rail"
                          and str(b.p("pdn_group")).strip() == model.id),
                         key=lambda b: int(b.p("pdn_port")))
        pdn = shared_pdn(topo, model, members)
        net.pdns[model.id] = pdn
        net.notes.extend(pdn.notes)
        net.pdn_summaries[model.id] = " ".join(pdn.notes)
        fmax = float(pdn.freqs_hz[-1])
        net.f_data_max = fmax if net.f_data_max is None else min(net.f_data_max, fmax)
        pdn.stamp(net.circuit, [pin_nodes(b, "vdd")[0] for b in members],
                  np.array([b.si("r_vdd_mohm") for b in members]),
                  np.array([b.si("l_vdd_nh") for b in members]))
        for b, port in zip(members, pdn.metadata, strict=True):
            text = f"{model.id} · " + _pdn_note(b, port, "")
            net.pdn_summaries[b.id] = text
            net.notes.append(f"{b.id}: {text}")
            net.sources.append(Source(f"{b.id}.supply", b.id, "dc", pdn.nominal_v, pdn.nominal_v))


def _rail(topo: Topology, b: Block, corner: str, pin_nodes, c: Circuit, net: Netlist,
          probe) -> None:
    """Stamp a supply rail block (see the module docstring)."""
    vdd, vss = pin_nodes(b, "vdd")[0], pin_nodes(b, "vss")[0]
    probe(f"{b.id}.vdd", [vdd])
    probe(f"{b.id}.vss", [vss])
    if vdd == GROUND or vdd == vss:
        raise ValueError("the power node is wired to ground (or to the ground node)")
    users = [d for d in topo.blocks if d.type == "driver" and d.p("source") == "ibis"
             and str(d.p("rail")).strip() == b.id]
    # The supply values: as set, else the first buffer's own references.
    refs = []
    for d in users:
        path = topo.resolve(d.p("ibis_file"))
        if path is not None and path.exists():
            buf, _ = ibis_buffer(path, str(d.p("ibis_model")), corner)
            refs.append((d.id, buf.vcc, buf.vlo))
    group = str(b.p("pdn_group")).strip()
    v_set = float(b.p("voltage_v"))
    if group:
        if not topo.has_block(group) or topo.block(group).type != "pdn":
            raise ValueError(f"{b.id}: unknown shared PDN {group!r}")
        v_set = float(topo.block(group).p("voltage_v"))
        net.probes[f"{b.id}.supply"] = (vdd, vss)
    v_supply = v_set if v_set else (refs[0][1] if refs else 0.0)
    v_ground = refs[0][2] if refs else 0.0
    if not v_set and len({round(r[1], 6) for r in refs}) > 1:
        net.notes.append(f"{b.id}: its drivers have different supply voltages ("
                         + ", ".join(f"{i} {v:g} V" for i, v, _ in refs)
                         + f"); {v_supply:g} V is used - set the rail voltage to choose")
    r_up = max(b.si("r_vdd_mohm"), R_SHORT_OHM)
    l_up = b.si("l_vdd_nh")
    z_pdn = None
    if not group and b.p("pdn_file"):
        fp = topo.resolve(b.p("pdn_file"))
        if fp is None or not fp.exists():
            raise ValueError(f"PDN Touchstone file not found: {b.p('pdn_file')!r}")
        nw = load_network(fp)
        port = int(b.p("pdn_port"))
        if not 1 <= port <= nw.n_ports:
            raise ValueError(f"{fp.name} has {nw.n_ports} port(s); there is no port {port}")
        info = pdn_map(fp, nw)
        note = _pdn_note(b, info.ports[port - 1], info.warning)
        net.pdn_summaries[b.id] = note
        net.notes.append(f"{b.id}: {note}")
        f_pdn = np.asarray(nw.freqs_hz, float)
        z_self = nw.z()[:, port - 1, port - 1]
        fmax = float(f_pdn[-1])
        net.f_data_max = fmax if net.f_data_max is None else min(net.f_data_max, fmax)

        def z_pdn(f: np.ndarray, f_pdn=f_pdn, z_self=z_self) -> np.ndarray:
            # Held at the first and last points outside the file's range.
            return np.interp(f, f_pdn, z_self.real) + 1j * np.interp(f, f_pdn, z_self.imag)

    def z_up(f: np.ndarray) -> np.ndarray:
        z = r_up + 2j * np.pi * np.asarray(f, float) * l_up
        return z + z_pdn(f) if z_pdn is not None else z
    if not group:
        name = f"{b.id}.supply"
        c.add_vsource(name, vdd, GROUND, z=z_up)
        net.sources.append(Source(name, b.id, "dc", v_supply, v_supply))
    if vss != GROUND:
        r_dn = max(b.si("r_vss_mohm"), R_SHORT_OHM)
        l_dn = b.si("l_vss_nh")
        if v_ground:
            name = f"{b.id}.return"
            c.add_vsource(name, vss, GROUND,
                          z=lambda f: r_dn + 2j * np.pi * np.asarray(f, float) * l_dn)
            net.sources.append(Source(name, b.id, "dc", v_ground, v_ground))
        else:
            c.add_rlc_series(vss, GROUND, r=r_dn, l=l_dn)
    if b.si("c_decap_nf") > 0:
        c.add_rlc_series(vdd, vss, r=max(b.si("esr_mohm"), R_SHORT_OHM), l=b.si("esl_nh"),
                         c=b.si("c_decap_nf"))
    if users or group:
        net.rails.append(Rail(b.id, vdd, _rail_node(vss), v_supply, v_ground,
                              b.si("limit_mv"), bool(b.p("compare_ideal")),
                              b.si("c_decap_nf"), [d.id for d in users]))


def _ideal_driver(b: Block, pins: list[str], c: Circuit, net: Netlist,
                  edges: list[float]) -> None:
    r = max(float(b.p("r_out_ohm")), 1e-3)
    rise, fall = b.si("rise_ps"), b.si("fall_ps")
    edges += [rise, fall]
    pol = -1 if b.p("invert") else 1
    skew = b.si("skew_ps") if b.is_diff else 0.0
    if b.is_diff:
        vcm, vod = float(b.p("vcm_v")), float(b.p("vod_v"))
        legs = [("p", pins[0], vcm - vod / 2, vcm + vod / 2, pol, 0.0),
                ("n", pins[1], vcm - vod / 2, vcm + vod / 2, -pol, skew)]
    else:
        legs = [("", pins[0], float(b.p("v_low_v")), float(b.p("v_high_v")), pol, 0.0)]
    for leg, nd, lo, hi, p, extra in legs:
        name = f"{b.id}{'.' + leg if leg else ''}"
        c.add_vsource(name, nd, GROUND, z=r)
        if b.p("enabled"):
            net.sources.append(Source(name, b.id, "pattern", lo, hi, rise, fall, p,
                                      b.si("delay_ps") + extra, str(b.p("data")),
                                      net.variants.get(b.id, 0)))
        else:
            # An idle ideal driver holds its low level.
            net.sources.append(Source(name, b.id, "dc", lo, lo))


def _termination(b: Block, ns: list[str], c: Circuit, net: Netlist) -> None:
    mode = b.p("mode")
    r = max(float(b.p("r_ohm")), 1e-3)
    if mode == "ground":
        c.add_r(ns[0], GROUND, r)
    elif mode == "vtt":
        name = f"{b.id}.vtt"
        c.add_vsource(name, ns[0], GROUND, z=r)
        v = float(b.p("vtt_v"))
        net.sources.append(Source(name, b.id, "dc", v, v))
    elif mode == "thevenin":
        name = f"{b.id}.vcc"
        c.add_vsource(name, ns[0], GROUND, z=r)
        v = float(b.p("vcc_v"))
        net.sources.append(Source(name, b.id, "dc", v, v))
        c.add_r(ns[0], GROUND, max(float(b.p("r2_ohm")), 1e-3))
    elif mode == "rc":
        c.add_rlc_series(ns[0], GROUND, r=r, c=b.si("c_pf"))
    elif mode == "diff":
        c.add_r(ns[0], ns[1], r)
    else:   # split
        ct = f"{b.id}.ct"
        c.add_r(ns[0], ct, r / 2)
        c.add_r(ns[1], ct, r / 2)
        c.add_c(ct, GROUND, b.si("c_pf"))


def parse_overrides(text: str) -> dict[str, str]:
    """``"a=1; CTLE.Mode=2"`` -> ``{"a": "1", "CTLE.Mode": "2"}``."""
    out = {}
    for part in text.replace(",", ";").split(";"):
        k, sep, v = part.partition("=")
        if sep and k.strip():
            out[k.strip()] = v.strip()
    return out


def _ibis_block(topo: Topology, b: Block, corner: str, pins: list[str], c: Circuit,
                net: Netlist, probe, edges: list[float], *, driving: bool,
                rail: tuple[str | None, str | None] | None = None) -> None:
    path = topo.resolve(b.p("ibis_file"))
    if path is None or not path.exists():
        raise ValueError(f"IBIS file not found: {b.p('ibis_file')!r}")
    buf, lib = ibis_buffer(path, str(b.p("ibis_model")), corner)
    for n in buf.notes:
        if n not in net.notes:
            net.notes.append(n)
    model = lib.model(str(b.p("ibis_model")))
    ami_exe = None
    if model.algorithmic:
        from fysa.prelayout.ami import pick_executable, platform_tags
        ami_on = b.p("ami") == "auto" and bool(topo.setting("ami_enabled"))
        ami_exe = pick_executable(model.executables, path.parent) \
            if ami_on and (b.type == "receiver" or driving) else None
        if ami_exe is not None and not ami_exe[0].exists():
            net.notes.append(f"{b.id}: {ami_exe[0].name} (IBIS-AMI) not found beside the "
                             "IBIS file; the equaliser is not run")
            ami_exe = None
        if ami_exe is None:
            why = "set off" if b.p("ami") == "off" else "off in Settings" \
                if not topo.setting("ami_enabled") else (
                "it is not driving" if b.type == "driver" and not driving else
                f"no library for {'-'.join(map(str, platform_tags()))}")
            net.notes.append(f"{b.id}: {model.name} is an IBIS-AMI model ({model.algorithmic}); "
                             f"its analog buffer is simulated, its equaliser is not ({why})")
    if driving and not buf.can_drive:
        raise ValueError(f"{model.name} ({model.model_type}) cannot drive; use it in a "
                         "receiver, or pick an output model")
    legs = ["p", "n"] if b.is_diff else [""]
    dies = [f"{b.id}.die{'.' + leg if leg else ''}" for leg in legs]
    # Package: die -> pin.
    pkg = b.p("package")
    if pkg == "touchstone":
        f = {"min": b.p("pkg_file_min"), "max": b.p("pkg_file_max")}.get(corner) \
            or b.p("pkg_file")
        fp = topo.resolve(f)
        if fp is None or not fp.exists():
            raise ValueError(f"package Touchstone file not found: {f!r}")
        nw = load_network(fp)
        need = 2 * len(legs)
        if nw.n_ports != need:
            raise ValueError(f"{fp.name} has {nw.n_ports} ports; this package needs {need}")
        ports = parse_ports(str(b.p("pkg_ports")), need)
        order = [*dies, *pins]
        by_port = [""] * need
        for k, port in enumerate(ports):
            by_port[port] = order[k]
        c.add_block(by_port, network_admittance(nw, network_delay(nw)), f"{b.id}.pkg")
    elif pkg == "ibis":
        users = lib.pins_of(model.name)
        want = str(b.p("ibis_pin")).strip()
        if want:
            users = [(cp, pn) for cp in lib.components.values() for pn in cp.pins
                     if pn == want] or users
        if users:
            comp, pin = users[0]
            r, l_, cp = pin_parasitics(comp, pin, cast(Corner, corner))
        else:
            r = l_ = cp = 0.0
            net.notes.append(f"{b.id}: no pin of {lib.file_name} uses {model.name}; "
                             "no package modelled")
        for die, nd in zip(dies, pins, strict=True):
            if r > 0 or l_ > 0:
                c.add_rlc_series(die, nd, r=max(r, R_SHORT_OHM), l=l_)
            else:
                c.add_r(die, nd, 1e-3)
            if cp > 0:
                c.add_c(nd, GROUND, cp)
    else:
        for die, nd in zip(dies, pins, strict=True):
            c.add_r(die, nd, 1e-3)
    pair = lib.pair_info(model.name) if b.is_diff else None
    delay = b.si("delay_ps") if b.type == "driver" else 0.0
    skew = 0.0
    if b.type == "driver" and b.is_diff:
        skew = b.si("skew_ps")
        tdelay = pair.tdelay.get(cast(Corner, corner)) if pair is not None else None
        if tdelay:
            skew += tdelay
            net.notes.append(f"{b.id}: [Diff Pin] skew {tdelay * 1e12:g} ps on the N leg")
    pol = -1 if (b.type == "driver" and b.p("invert")) else 1
    data = str(b.p("data")) if b.type == "driver" else "main"
    vdd, vss = rail if rail is not None else (None, None)
    clamps_on_rail = True
    if rail is not None:
        clamps_on_rail = _rail_notes(b, buf, lib, model.name, net)
    for i, die in enumerate(dies):
        if buf.c_comp > 0:
            # On a supply rail C_comp goes to the rail nodes: the pull-up's
            # share to the power node, the rest to the ground node.
            c_up = buf.c_comp_up if rail is not None else 0.0
            if c_up > 0:
                c.add_c(die, vdd or GROUND, c_up)
            if buf.c_comp - c_up > 0:
                c.add_c(die, vss or GROUND, buf.c_comp - c_up)
        leg = legs[i]
        net.devices.append(Device(b.id, leg, die, buf, driving,
                                  polarity=pol * (-1 if leg == "n" else 1),
                                  delay_s=delay + (skew if leg == "n" else 0.0), data=data,
                                  variant=net.variants.get(b.id, 0),
                                  vdd=vdd, vss=vss, clamps_on_rail=clamps_on_rail))
    probe(f"{b.id}.die", dies)
    if driving:
        e = buf.edge_10_90()
        if e:
            edges.append(e)
    if b.type == "receiver" and b.is_diff:
        odt = b.p("odt")
        r_odt = None
        if odt == "custom":
            r_odt = float(b.p("odt_ohm"))
        elif odt == "auto" and pair is not None and pair.r_series is not None:
            r_odt = pair.r_series.get(cast(Corner, corner))
        if r_odt:
            c.add_r(dies[0], dies[1], r_odt)
            net.notes.append(f"{b.id}: on-die termination {r_odt:g} ohm across the pair"
                             + (f" ({pair.series_model})" if odt == "auto" and pair else ""))
    if b.type == "receiver" or not driving:
        vth = pair.vdiff if pair is not None and pair.vdiff else None
        rx = Receiver(
            b.id, f"{b.id}.die", f"{b.id}.{'in' if b.type == 'receiver' else 'out'}",
            b.is_diff,
            vinh=buf.vinh if buf.vinh is not None else 0.7 * buf.vcc,
            vinl=buf.vinl if buf.vinl is not None else 0.3 * buf.vcc,
            vth_diff=vth if vth is not None else 0.1)
        if ami_exe is not None:
            rx.ami_lib, rx.ami_file = ami_exe
            rx.ami_overrides = parse_overrides(str(b.p("ami_params")))
        net.receivers.append(rx)
    elif ami_exe is not None and str(b.p("data")) == "main":
        net.tx_ami.append(AmiModelRef(b.id, ami_exe[0], ami_exe[1],
                                      parse_overrides(str(b.p("ami_params")))))


def _rail_notes(b: Block, buf: Buffer, lib: IbisLibrary, model_name: str,
                net: Netlist) -> bool:
    """Say what a driver on a supply rail is missing, and whether its
    clamps share the rail's nodes: yes unless their reference voltages
    differ from the pull-up's / pull-down's, or the file's [Pin Mapping]
    puts them on other buses."""
    def note(text: str) -> None:
        if text not in net.notes:
            net.notes.append(text)
    if not buf.has_composite:
        note(f"{model_name} has no [Composite Current]: on a supply rail only its pad "
             "current is drawn from the rail, without pre-driver and crowbar current, "
             "so its supply current and rail noise are under-estimated")
    if buf.ksso_pu is None and buf.ksso_pd is None:
        note(f"{model_name} has no [ISSO PU] / [ISSO PD]: rail noise changes its drive "
             "only through the voltage across its I-V tables")
    on_rail = buf.pc_on_pu and buf.gc_on_pd
    want = str(b.p("ibis_pin")).strip()
    for comp, pin in lib.pins_of(model_name):
        if want and pin != want:
            continue
        pm = comp.pin_mapping.get(pin)
        if pm is not None:
            if (pm.power_clamp_ref or pm.pullup_ref) != pm.pullup_ref or \
                    (pm.gnd_clamp_ref or pm.pulldown_ref) != pm.pulldown_ref:
                on_rail = False
        break
    if not on_rail:
        note(f"{b.id}: the clamps of {model_name} are on other supplies than its pull-up "
             "/ pull-down; they keep ideal rails")
    return on_rail
