"""Power-aware IBIS: buffers that draw their current from supply rail nodes.

Without a supply rail block a buffer's rails are ideal: its I-V tables are
looked up against fixed reference voltages and its supply current goes
nowhere. With one (:class:`fysa.prelayout.netlist.Rail`), the buffer's
pull-up and pull-down references are circuit nodes, and the Accurate engine
solves them with the pads. Each buffer is then a three-terminal device
(pad, power node ``Vu``, ground node ``Vd``), every current positive into
the buffer:

    I_pad = Ku Ksu Ipu(Vu - V) + Kd Ksd Ipd(V - Vd) + Ipc(Vcu - V) + Igc(V - Vcd)
    I_vdd = -Ku Ksu Ipu - Ipc + Ix(t)
    I_vss = -Kd Ksd Ipd - Igc - Ix(t)

so ``I_pad + I_vdd + I_vss = 0``. The parts, and where each comes from:

* **Table lookup at the node voltages.** The I-V tables are indexed by the
  voltage between the pad and the *node* (``Vu - V``, ``V - Vd``), not the
  nominal rail. IBIS defines the tables against their reference terminals
  ([Pullup Reference] etc.); using the instantaneous terminal voltage is
  FYSA's reading of that (BIRD98.3's reference algorithm writes the nominal
  rail in the table argument), and is what makes a quiet low output follow
  its ground node.
* **Gate modulation (BIRD98).** ``Ksu = Ksso_pu(Vt_pu)`` and ``Ksd =
  Ksso_pd(Vt_pd)`` with ``Ksso(Vt) = Isso(Vt) / Isso(0)`` from [ISSO PU] /
  [ISSO PD], ``Vt_pu = Vpu,nominal - Vu`` (a 5.0 V rail at 4.7 V gives 0.3)
  and ``Vt_pd = Vd - Vpd,nominal`` (ground risen to 0.2 V gives 0.2), each
  node measured against ideal ground and re-evaluated every time step: the
  reference algorithm of BIRD98.3 ("Gate Modulation Effect (table format)",
  accepted by the IBIS Open Forum 2 November 2007; in IBIS 5.0 as [ISSO PU]
  / [ISSO PD]). BIRD98.3 itself says "the algorithm itself is not
  officially standardized". Beyond a table's ends FYSA holds the end value.
  A model without the tables has ``Ksso = 1``.
* **Composite current (BIRD95).** ``Ix(t)`` is the edge's extra supply
  current from the [Composite Current] tables
  (:func:`fysa.prelayout.buffer._extra_current`): pre-driver, crowbar and
  on-die bypass current, replayed at each edge as recorded. BIRD95.6
  ("Power Integrity Analysis using IBIS", accepted 7 October 2005) records
  only the current through the [Pullup Reference] terminal and leaves its
  use to the simulator. FYSA's choices: ``Ix`` leaves through the
  pull-down reference (the table says nothing of the ground terminal; this
  is the assumption the IBIS summit study "IBIS PDN Feature Studies",
  Wang / Wolff, June 2011, describes tools making), and it is not scaled
  with the rail voltage or the load. A model without the table has
  ``Ix = 0``: only the pad current is drawn from the rail, which
  under-estimates the supply current.
* **Clamps** sit on the same nodes as the pull-up / pull-down when their
  reference voltages are the same and [Pin Mapping] (when the file has it)
  puts them on the same bus; otherwise they keep ideal rails.
* **C_comp** is a linear capacitor from the die to the rail nodes
  (:mod:`fysa.prelayout.netlist`): ``C_comp_pullup + C_comp_power_clamp`` to
  the power node, the rest - all of a plain ``C_comp`` - to the ground node.

The Accurate engine treats the rail nodes as further ports beside the pads
(:mod:`fysa.prelayout.engine_nonlinear`): this module gives it the device
currents and their Jacobian over pads and rail nodes together, the extra
current of each rail node over the pattern, the rail nodes' kernels in a
form that steps stably (:func:`rail_kernels`), and afterwards the rail
measurements.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from fysa.sim.circuit import GROUND, Circuit
from fysa.prelayout.buffer import interp_slope
from fysa.prelayout.netlist import Netlist, Rail
from fysa.prelayout.stimulus import Pattern, bits_for, edge_train

_V_POINTS = 4001
_K_POINTS = 2001

#: A capacitive rail node (or pair of nodes) gets a reference conductance
#: that lets it settle over about this many time steps (see
#: :meth:`SupplyTables.set_reference`). FYSA's own numerical choice.
_REF_STEPS = 100.0


def rail_kernels(Hp: np.ndarray, H: np.ndarray, pads_on_rail: np.ndarray, n_ports: int,
                 freqs: np.ndarray, dt: float) -> np.ndarray:
    """The engine's port kernels (as spectra, *Hp* = impedance times the
    spectrum of a current linear between samples) with the rail nodes' rows
    made fit to step.

    A rail node is not like a pad. A pad has ``C_comp``, so its impedance
    falls with frequency and the transform, cut off at the Nyquist
    frequency, loses nothing. A rail node can be a bare inductance, whose
    impedance rises with frequency; then its voltage ``L dI/dt`` jumps at
    every sample of a piecewise-linear current, and stepping on the sampled
    kernel is the trapezoidal rule, which rings at Nyquist when a buffer
    cuts its current off. So the impedance's form at the Nyquist frequency,
    a resistance and an inductance ``Z = R + j w L`` (the real part there,
    and the imaginary part over ``w`` when it is positive), is taken out of
    the transform and put back in discrete form: the resistance as the
    instantaneous ``R I_k`` (exact), the inductance as the backward-Euler
    ``L (I_k - I_k-1) / dt`` (damped, first-order accurate in the time
    step). What is left (decoupling resonances, a Touchstone PDN's detail)
    goes through the transform as before.

    A pad whose ``C_comp`` ends on a rail node (*pads_on_rail*) rather
    than on ground is no longer shorted to ground by it at high frequency:
    it rides on the rail node, so its impedance at Nyquist, and its
    coupling to the rail nodes and to the other such pads, are treated
    likewise (without this, high-impedance buffers on a rail ring at the
    time step's rate). Other pads' rows are left exactly as they are
    without a rail block.

    These are FYSA's own numerical choices; ``docs/validation.md`` checks
    them against an independent time-stepper."""
    x = freqs * dt
    w = 2.0 * np.pi * freqs
    tri = (np.sinc(x) ** 2)[:, None, None]
    delay = np.exp(-1j * w * dt)[:, None, None]
    n_pads = len(pads_on_rail)
    ports = slice(0, n_ports)
    rows = np.ones(n_ports)
    rows[:n_pads] = pads_on_rail
    out = Hp.copy()
    r_inf = H[-1, ports, ports].real * rows[:, None]
    out[:, ports, :] += r_inf[None, :, :] * (1.0 - tri)
    l_inf = np.maximum(H[-1, ports, ports].imag, 0.0) / max(w[-1], 1e-30)
    l_inf = l_inf * rows[:, None] * rows[None, :]
    out[:, ports, :] += l_inf[None, :, :] * ((1.0 - delay) / dt
                                             - 1j * w[:, None, None] * tri)
    return out


def exact_dc(W: np.ndarray, H: np.ndarray, pads_on_rail: np.ndarray) -> np.ndarray:
    """The kernels *W* ``(n, targets, ports)`` with the sums - the DC
    response - of the rows :func:`rail_kernels` changed made exact.

    A spectrum cut off at the Nyquist frequency gives a kernel with a
    little of its response before ``t = 0``, which the engine drops; the
    sum of what is kept, the level the run settles at, is then slightly
    off. Here the dropped part is put on the first sample, so the settled
    levels are those of the DC operating point. FYSA's own numerical
    choice, used only for rail nodes and the pads on them."""
    n_ports = W.shape[2]
    rows = np.ones(n_ports, dtype=bool)
    rows[:len(pads_on_rail)] = pads_on_rail
    out = W.copy()
    lost = H[0, :n_ports, :n_ports].real - W[:, :n_ports, :].sum(axis=0)
    out[0, :n_ports, :] += lost * rows[:, None]
    return out


class SupplyTables:
    """Every device's currents over pads and rail nodes (see the module
    docstring). ``nodes`` lists the ports: the device pads in order, then
    each rail node once."""

    def __init__(self, net: Netlist) -> None:
        devs = net.devices
        P = len(devs)
        rail_nodes: list[str] = []
        for r in net.rails:
            for nd in (r.vdd, r.vss):
                if nd is not None and nd not in rail_nodes:
                    rail_nodes.append(nd)
        self.rail_nodes = rail_nodes
        self.rails = list(net.rails)
        self.nodes = [d.node for d in devs] + rail_nodes
        self.n_pads = P
        M = len(self.nodes)
        self.M = M
        port = {nd: P + i for i, nd in enumerate(rail_nodes)}
        # Reference node of each branch (pull-up, pull-down, power clamp,
        # ground clamp): a port, or M for an ideal rail at ``nominal``.
        ref = np.full((P, 4), M, dtype=np.intp)
        nominal = np.zeros((P, 4))
        offset = np.zeros((P, 4))          # clamp reference above its rail node
        self.vt_nominal = np.zeros((P, 2))
        vmax = max((max(d.buffer.vcc, d.buffer.vlo) for d in devs), default=1.0)
        vmin = min((min(d.buffer.vcc, d.buffer.vlo) for d in devs), default=0.0)
        span = max(vmax - vmin, 1.0)
        self.x0 = -3.0 * span - 1.0
        x1 = 4.0 * span + 1.0
        self.dx = (x1 - self.x0) / (_V_POINTS - 1)
        grid = self.x0 + self.dx * np.arange(_V_POINTS)
        tab = np.zeros((P, 4, _V_POINTS))
        k_range = span
        for d in devs:
            for ks in (d.buffer.ksso_pu, d.buffer.ksso_pd):
                if ks is not None:
                    k_range = max(k_range, float(np.max(np.abs(ks[0]))))
        self.k0 = -k_range
        self.dk = 2.0 * k_range / (_K_POINTS - 1)
        k_grid = self.k0 + self.dk * np.arange(_K_POINTS)
        ktab = np.ones((P, 2, _K_POINTS))
        for i, d in enumerate(devs):
            b = d.buffer
            curves = (b.pu, b.pd, b.pc, b.gc)
            for j, cv in enumerate(curves):
                if cv is None:
                    continue
                tab[i, j] = interp_slope(cv.v, cv.i, grid)[0]
                nominal[i, j] = cv.ref
            self.vt_nominal[i] = (b.vcc, b.vlo)
            on_clamps = d.clamps_on_rail
            for j, (node, with_clamp) in enumerate(((d.vdd, False), (d.vss, False),
                                                    (d.vdd, True), (d.vss, True))):
                if node is None or (with_clamp and not on_clamps) or curves[j] is None:
                    continue
                ref[i, j] = port[node]
                # A clamp referenced a little off its rail keeps that offset.
                offset[i, j] = nominal[i, j] - (b.vcc if j in (0, 2) else b.vlo)
            if d.vdd is not None and b.ksso_pu is not None:
                ktab[i, 0] = np.interp(k_grid, *b.ksso_pu)
            if d.vss is not None and b.ksso_pd is not None:
                ktab[i, 1] = np.interp(k_grid, *b.ksso_pd)
        self.tab = tab[:, :, :-1]
        self.slope = np.diff(tab, axis=2) / self.dx
        self.ktab = ktab[:, :, :-1]
        self.kslope = np.diff(ktab, axis=2) / self.dk
        self.ref = ref
        self.nominal = nominal
        self.offset = offset
        #: +1 where the table voltage is ``ref - V`` (pull-up, power clamp)
        self.flip = np.array([1.0, -1.0, 1.0, -1.0])
        self.rows = np.arange(P)[:, None]
        self.cols = np.arange(4)[None, :]
        # Incidence: branch (i, j) puts +I on pad i and -I on its reference.
        B = 4 * P
        pad_sel = np.zeros((M + 1, B))
        ref_sel = np.zeros((M + 1, B))
        for i in range(P):
            for j in range(4):
                pad_sel[i, 4 * i + j] = 1.0
                ref_sel[ref[i, j], 4 * i + j] = 1.0
        self.pad_sel = pad_sel[:M]
        self.ref_sel = ref_sel[:M]
        self.inc = self.pad_sel - self.ref_sel
        self.rail_of = [(port.get(d.vdd, -1) if d.vdd is not None else -1,
                         port.get(d.vss, -1) if d.vss is not None else -1) for d in devs]
        #: reference conductances between two ports (see set_reference)
        self.cross_pairs: list[tuple[str, str, float]] = []
        self.g_cross: np.ndarray | None = None
        #: pads whose C_comp ends on a rail node rather than on ground
        self.pads_on_rail = np.array([
            (d.vdd is not None and d.buffer.c_comp_up > 0)
            or (d.vss is not None and d.buffer.c_comp - d.buffer.c_comp_up > 0)
            for d in devs], dtype=bool)

    def set_reference(self, circuit: Circuit, dt: float, g_pad: np.ndarray) -> np.ndarray:
        """Choose the reference conductances for a run at time step *dt*,
        given the pads' own (*g_pad*, S); returns the conductance to ground
        at every port (S). The others, between two ports, are kept here.

        A pad with a ground rail node has its reference conductance to that
        node, not to ideal ground - as its ``C_comp`` is. To ground it
        would tie the die's rail nodes to ground at high frequency through
        every pad at once, and the kernels of that mixture of resistance
        and supply inductance do not step stably with many pads on a rail.

        The engine works with the response of the linear circuit alone,
        which must die away within the simulated time. A pad's does, given
        a reference conductance to ground that is taken back out of the
        device current. A rail's decoupling capacitance with the supply
        path's inductance rings on, damped only by milliohms - in the real
        circuit it is the buffers that damp it. So where a rail node is
        capacitive to ground, or a block's power and ground nodes are
        capacitive to each other, a conductance ``g = 1 / |Z(f*)|`` goes
        there (``Z`` that impedance at ``f* = 1 / (2 pi 100 dt)``), which
        discharges the capacitance in about 100 time steps yet is far
        smaller than the capacitor's own admittance at the time step's
        scale. A block's own decoupling capacitance ``C`` gets at least
        ``g = C / (100 dt)`` across it: the same rule, which then also
        holds when the supply path's inductance hides the capacitor at
        ``f*`` (a small capacitor that resonates above it).
        :meth:`current` takes the same current back out, so the circuit
        solved is unchanged. A node that is only inductive gets none. The
        rule and the 100 are FYSA's own, not from a standard."""
        f = np.array([1.0 / (2.0 * np.pi * _REF_STEPS * dt)])

        # One factorisation for all reference impedances. Solving the
        # complete network afresh per pair dominates a multiport run.
        index = {node: i for i, node in enumerate(self.rail_nodes)}
        matrix = circuit.port_impedance(f, [(a, GROUND) for a in self.rail_nodes])[0]

        def conductance(a: str, b: str) -> float:
            i = index[a]
            z = complex(matrix[i, i])
            if b != GROUND:
                j = index[b]
                z += matrix[j, j] - matrix[i, j] - matrix[j, i]
            if z.imag < 0 and abs(z.imag) > abs(z.real):
                return min(1.0 / max(abs(z), 1e-12), 1e5)
            return 0.0
        P = self.n_pads
        to_ground = np.array([conductance(nd, GROUND) for nd in self.rail_nodes])
        decap: dict[tuple[str, str], float] = {}
        for r in self.rails:
            g = min(r.c_decap_f / (_REF_STEPS * dt), 1e5)
            if g <= 0 or r.vdd is None:
                continue
            if r.vss is None:
                k = self.rail_nodes.index(r.vdd)
                to_ground[k] = max(to_ground[k], g)
            else:
                decap[(r.vdd, r.vss)] = decap[(r.vss, r.vdd)] = g
        cross = np.zeros((self.M, self.M))
        self.cross_pairs = []
        g_pad = np.array(g_pad[:P], dtype=float)
        for i, (_up, dn) in enumerate(self.rail_of):
            if dn >= 0 and g_pad[i] > 0:
                g = float(g_pad[i])
                self.cross_pairs.append((self.nodes[i], self.nodes[dn], g))
                cross[i, i] += g
                cross[dn, dn] += g
                cross[i, dn] -= g
                cross[dn, i] -= g
                g_pad[i] = 0.0
        for i, a in enumerate(self.rail_nodes):
            for j in range(i + 1, len(self.rail_nodes)):
                g = max(conductance(a, self.rail_nodes[j]),
                        decap.get((a, self.rail_nodes[j]), 0.0))
                if g > 0:
                    self.cross_pairs.append((a, self.rail_nodes[j], g))
                    cross[P + i, P + i] += g
                    cross[P + j, P + j] += g
                    cross[P + i, P + j] -= g
                    cross[P + j, P + i] -= g
        self.g_cross = cross if self.cross_pairs else None
        return np.concatenate([g_pad, to_ground])

    def add_reference(self, circuit: Circuit) -> None:
        """Add the conductances between ports to the engine's circuit."""
        for a, b, g in self.cross_pairs:
            circuit.add_g(a, b, g)

    def pad_k(self, k: np.ndarray, extra: np.ndarray | None = None) -> np.ndarray:
        """Pad coefficients (P,) as a port vector (M,), the rail rows holding
        *extra* (the current, A, the buffers draw from each rail node beyond
        their pad currents)."""
        out = np.zeros(self.M)
        out[:self.n_pads] = k[:self.n_pads]
        if extra is not None:
            out[self.n_pads:] = extra
        return out

    def static_extra(self, net: Netlist, ku: np.ndarray, kd: np.ndarray) -> np.ndarray:
        """The extra current (A) leaving each rail node with every driver
        resting in the state its ``Ku``, ``Kd`` say (the end of that edge's
        [Composite Current] table)."""
        out = np.zeros(len(self.rail_nodes))
        for i, d in enumerate(net.devices):
            if not d.driving:
                continue
            sw = d.buffer.rise if ku[i] >= kd[i] else d.buffer.fall
            if sw is None or sw.ix is None:
                continue
            self._spread(out, i, float(sw.ix[-1]))
        return out

    def _spread(self, out: np.ndarray, i: int, ix) -> None:
        up, dn = self.rail_of[i]
        if up >= 0:
            out[up - self.n_pads] += ix
        if dn >= 0:
            out[dn - self.n_pads] -= ix

    def extra_current(self, net: Netlist, pattern: Pattern, dt: float, n: int) -> np.ndarray:
        """``(rail nodes, n)``: the extra current (A) leaving each rail node
        over the pattern - every driver's ``Ix`` at each of its edges, out of
        its power node and back into its ground node."""
        out = np.zeros((len(self.rail_nodes), n))
        for i, d in enumerate(net.devices):
            buf = d.buffer
            if not d.driving or not buf.has_composite or self.rail_of[i] == (-1, -1):
                continue

            def edge(rising, dts, start, buf=buf):
                sw = buf.rise if rising else buf.fall
                return (np.zeros_like(dts) if sw is None else sw.extra(dts))[None, :]

            def state(high, buf=buf):
                sw = buf.rise if high else buf.fall
                return np.array([0.0 if sw is None or sw.ix is None else float(sw.ix[-1])])
            ix = edge_train(bits_for(pattern, d.data, d.variant), pattern.ui_s, dt, n, edge,
                            state, delay_s=d.delay_s, invert=d.polarity < 0,
                            periodic=False)[0]
            up, dn = self.rail_of[i]
            if up >= 0:
                out[up - self.n_pads] += ix
            if dn >= 0:
                out[dn - self.n_pads] -= ix
        return out

    def current(self, v: np.ndarray, ku: np.ndarray, kd: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray]:
        """``(I, dI/dV)`` over the ports: the current into the devices at
        each port (M,), and its (M, M) Jacobian. *ku* and *kd* are port
        vectors (:meth:`pad_k`); the rail rows of *ku* carry the extra
        current."""
        P, M = self.n_pads, self.M
        vp = v[:P]
        v_ext = np.append(v, 0.0)
        on_node = self.ref < M
        v_ref = np.where(on_node, v_ext[self.ref] + self.offset, self.nominal)   # (P, 4)
        x = (v_ref - vp[:, None]) * self.flip
        xi = (x - self.x0) / self.dx
        k = np.minimum(np.maximum(xi.astype(np.intp), 0), _V_POINTS - 2)
        s = self.slope[self.rows, self.cols, k]
        cur = self.tab[self.rows, self.cols, k] + s * ((xi - k) * self.dx)
        # dI/dV_ref and dI/dV_pad of the bare tables.
        g_ref = s * self.flip
        g_pad = -g_ref
        # Gate modulation of the pull-up and pull-down (BIRD98).
        rail_v = np.where(on_node[:, :2], v_ext[self.ref[:, :2]], self.vt_nominal)
        vt = (self.vt_nominal - rail_v) * self.flip[:2]
        ki = (vt - self.k0) / self.dk
        inside = (ki >= 0) & (ki <= _K_POINTS - 1)
        kk = np.minimum(np.maximum(ki.astype(np.intp), 0), _K_POINTS - 2)
        ks_slope = np.where(inside, self.kslope[self.rows, self.cols[:, :2], kk], 0.0)
        frac = np.clip(ki - kk, 0.0, 1.0)
        ks = self.ktab[self.rows, self.cols[:, :2], kk] + \
            self.kslope[self.rows, self.cols[:, :2], kk] * frac * self.dk
        dks_dvref = -ks_slope * self.flip[:2]
        scale = np.ones((P, 4))
        scale[:, 0] = ku[:P] * ks[:, 0]
        scale[:, 1] = kd[:P] * ks[:, 1]
        i_br = scale * cur
        d_pad = scale * g_pad
        d_ref = scale * g_ref
        d_ref[:, 0] += ku[:P] * dks_dvref[:, 0] * cur[:, 0]
        d_ref[:, 1] += kd[:P] * dks_dvref[:, 1] * cur[:, 1]
        flat = i_br.ravel()
        i = self.inc @ flat
        i[P:] += ku[P:]
        G = self.inc @ (d_pad.ravel()[:, None] * self.pad_sel.T
                        + d_ref.ravel()[:, None] * self.ref_sel.T)
        if self.g_cross is not None:
            # Take back the reference conductances between ports.
            i -= self.g_cross @ v
            G -= self.g_cross
        return i, G


# --- results -----------------------------------------------------------------------------

@dataclass
class RailMetrics:
    """One supply rail block's noise over a run (V, s)."""
    block: str
    v_supply: float
    v_ground: float
    #: the power node's deepest dip below, and highest rise above, its supply value
    droop_v: float = 0.0
    overshoot_v: float = 0.0
    #: the ground node's highest rise above, and deepest dip below, its supply value
    bounce_v: float = 0.0
    undershoot_v: float = 0.0
    limit_v: float = 0.0
    #: quiet driver block -> the peak-to-peak noise on its output pin (V)
    quiet_noise_v: dict[str, float] = field(default_factory=dict)
    #: switching driver block -> (mean, largest) delay of its output's edges
    #: against the same run with ideal rails (s)
    edge_delay_s: dict[str, tuple[float, float]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def worst_v(self) -> float:
        return max(self.droop_v, self.overshoot_v, self.bounce_v, self.undershoot_v)

    @property
    def passed(self) -> bool | None:
        if self.limit_v <= 0:
            return None
        return self.worst_v <= self.limit_v


def rail_metrics(rail: Rail, v: dict[str, np.ndarray]) -> RailMetrics:
    """Droop and bounce of *rail* from the node waveforms *v*."""
    m = RailMetrics(rail.block, rail.v_supply, rail.v_ground, limit_v=rail.limit_v)
    if rail.vdd is not None and rail.vdd in v:
        w = v[rail.vdd]
        m.droop_v = max(0.0, rail.v_supply - float(np.min(w)))
        m.overshoot_v = max(0.0, float(np.max(w)) - rail.v_supply)
    if rail.vss is not None and rail.vss in v:
        w = v[rail.vss]
        m.bounce_v = max(0.0, float(np.max(w)) - rail.v_ground)
        m.undershoot_v = max(0.0, rail.v_ground - float(np.min(w)))
    return m


def edge_delays(t: np.ndarray, v: np.ndarray, v_ideal: np.ndarray) -> tuple[float, float] | None:
    """``(mean, largest)`` time (s) by which the crossings of *v* through
    the middle of the ideal-rail waveform's swing come after that
    waveform's own; None when they can't be paired."""
    from fysa.prelayout.metrics import crossings
    lo, hi = float(np.min(v_ideal)), float(np.max(v_ideal))
    if hi - lo < 1e-3:
        return None
    mid = 0.5 * (lo + hi)
    out = []
    for a, b in zip(crossings(t, v, mid), crossings(t, v_ideal, mid), strict=True):
        if len(a) != len(b):
            return None
        out.append(a - b)
    d = np.concatenate(out)
    if not len(d):
        return None
    return float(np.mean(d)), float(d[np.argmax(np.abs(d))])
