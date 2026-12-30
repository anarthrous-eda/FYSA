"""The Accurate engine: IBIS buffers as nonlinear devices in the time domain,
the interconnect as its impulse response.

The linear part of the netlist (lines, packages, C_comp, passives, ideal
sources) is reduced to what its *P* device pads see. Each pad gets a
reference conductance ``g_ref`` to ground inside the linear part, and the
device current is taken back out of it - which changes nothing physically
but gives every pad a resistive path to ground, so the impulse responses
die away in a few line delays rather than ringing on or integrating. With
the pads' injected currents ``i_k(t) = -(I_dev,k(v_k, t) - g_ref,k v_k)``,

    v(t) = v_dc + v_src(t) + sum_k (w_k * di_k)(t),

where ``v_src`` is the response to the ideal sources' changes, ``di`` the
injected currents' changes from DC, and ``w`` the response to a current
that is linear between time samples (the port impedances times the
triangle's spectrum, ``sinc^2(f dt)``, back through the FFT over twice the
simulated time, so nothing wraps; each keeps its DC resistance exactly). Each
step solves the P pads together by
Newton iteration on ``v_n = h_n + W_0 di(v_n)``, with ``h_n`` the history
from earlier steps; ``W`` is applied directly over its first part and in
FFT blocks beyond it.

The run starts at the DC operating point of the last bit's state (no
power-up transient) and steps through the pattern once.

Buffers on a supply rail block (:mod:`fysa.prelayout.supply`) add that
block's power and ground nodes as further ports after the pads: the device
currents then depend on the pad and rail voltages together (a full
Jacobian rather than one conductance per pad), and the rail rows of ``KU``
carry the buffers' extra supply current instead of a switching
coefficient. Without a rail block nothing here changes.
"""
from __future__ import annotations

import math

import numpy as np

from fysa.sim.circuit import GROUND, Circuit
from fysa.prelayout.current_probes import CurrentProbes
from fysa.prelayout.dc import operating_point
from fysa.prelayout.engine_linear import refine_transient_dc, transfers
from fysa.prelayout.netlist import Netlist
from fysa.prelayout.supply import SupplyTables, exact_dc, rail_kernels
from fysa.prelayout.stimulus import (
    Pattern,
    bits_for,
    edge_train,
    last_high,
    ramp_edge,
    ramp_state,
)

_V_POINTS = 4001
_HEAD = 1024


class _Tables:
    """Every device's pull-up, pull-down and clamp currents on one uniform
    voltage grid, for fast evaluation of all pads at once."""

    def __init__(self, net: Netlist) -> None:
        devs = net.devices
        vmax = max(max(d.buffer.vcc, d.buffer.vlo) for d in devs)
        vmin = min(min(d.buffer.vcc, d.buffer.vlo) for d in devs)
        span = max(vmax - vmin, 1.0)
        self.v0 = vmin - 2.0 * span - 1.0
        v1 = vmax + 2.0 * span + 1.0
        self.dv = (v1 - self.v0) / (_V_POINTS - 1)
        grid = self.v0 + self.dv * np.arange(_V_POINTS)
        P = len(devs)
        # (P, 3, points): pull-up, pull-down, both clamps.
        tab = np.zeros((P, 3, _V_POINTS))
        for i, d in enumerate(devs):
            b = d.buffer
            if b.pu is not None:
                tab[i, 0] = b.pu.current(grid)[0]
            if b.pd is not None:
                tab[i, 1] = b.pd.current(grid)[0]
            for cv in (b.pc, b.gc):
                if cv is not None:
                    tab[i, 2] += cv.current(grid)[0]
        self.tab = tab[:, :, :-1]
        self.slope = np.diff(tab, axis=2) / self.dv
        self.rows = np.arange(P)
        self.inv_dv = 1.0 / self.dv

    def current(self, v: np.ndarray, ku: np.ndarray, kd: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray]:
        """``(I, dI/dV)`` of every pad (linear on the grid; beyond it, the
        end segment's slope)."""
        x = (v - self.v0) * self.inv_dv
        k = np.minimum(np.maximum(x.astype(np.intp), 0), _V_POINTS - 2)
        s = self.slope[self.rows, :, k]                 # (P, 3)
        val = self.tab[self.rows, :, k] + s * ((x - k) * self.dv)[:, None]
        return (ku * val[:, 0] + kd * val[:, 1] + val[:, 2],
                ku * s[:, 0] + kd * s[:, 1] + s[:, 2])


def run_accurate(net: Netlist, pattern: Pattern, dt: float, *,
                 progress=None, source_waves: dict[str, np.ndarray] | None = None,
                 source_initial: dict[str, float] | None = None,
                 monitor: CurrentProbes | None = None,
                 fft_samples: int = 0) -> tuple[np.ndarray, dict[str, np.ndarray], list[str]]:
    """``(t, {node: v(t)}, notes)`` over one pass of the pattern. A transient
    simulation can supply sampled ideal sources and request extra current rows."""
    notes: list[str] = []
    ui = pattern.ui_s
    n = int(round(pattern.period_s / dt))
    devs = net.devices
    # Ports: the pads, then the nodes of any supply rail blocks in use.
    sup = SupplyTables(net) if net.rails and devs else None
    port_nodes = sup.nodes if sup is not None else [d.node for d in devs]
    P = len(port_nodes)
    probe_nodes = sorted({nd for a, b in net.probes.values() for nd in (a, b)
                          if nd is not None and nd != GROUND})
    # Current unknowns of the shared PDNs travel through the very same
    # linear responses as voltage probes, including the DC operating point.
    for pdn in net.pdns.values():
        probe_nodes.extend(pdn.current_nodes)
    # The DC state the run starts from: each driver at its own last bit.
    ku0, kd0 = np.zeros(P), np.zeros(P)
    for i, d in enumerate(devs):
        if d.driving:
            ku0[i], kd0[i] = d.buffer.state_k(last_high(pattern, d.data, d.polarity,
                                                           d.variant))
    vals0: dict[str, float] = {}
    for s in net.sources:
        if source_initial is not None and s.name in source_initial:
            vals0[s.name] = source_initial[s.name]
        elif source_waves is not None and s.name in source_waves:
            vals0[s.name] = float(source_waves[s.name][0])
        elif s.kind == "dc":
            vals0[s.name] = s.v_low
        else:
            vals0[s.name] = s.v_high if last_high(pattern, s.data, s.polarity, s.variant) \
                else s.v_low
    if sup is not None:
        ku0[len(devs):] = sup.static_extra(net, ku0, kd0)
    # Reference conductances: each pad's small-signal conductance at DC,
    # kept between 1/200 and 1/20 S.
    g_ref = np.full(P, 1 / 50.0)
    op0 = operating_point(net, True, values=vals0, k=(ku0, kd0), supply=True) if P else {}
    for i, d in enumerate(devs):
        _, g = d.buffer.current(op0[d.node], ku0[i], kd0[i])
        g_ref[i] = min(max(float(g), 1 / 200.0), 1 / 20.0)
    c = Circuit(list(net.circuit.branches), list(net.circuit.blocks),
                list(net.circuit.sources), dict(net.circuit.nodes))
    if sup is not None:
        g_ref = sup.set_reference(net.circuit, dt, g_ref)
        sup.add_reference(c)
    for i, nd in enumerate(port_nodes):
        c.add_g(nd, GROUND, float(g_ref[i]))
        c.add_isource(f"port{i}", nd, GROUND)
    # DC with the reference conductances in (same solution).
    op = operating_point(net, True, circuit=c, values=vals0, k=(ku0, kd0), g_ref=g_ref,
                         supply=sup if sup is not None else True)
    # Source waveforms and device switching.
    src_waves: dict[str, np.ndarray] = {}
    for s in net.sources:
        if s.kind == "dc":
            continue
        if source_waves is not None and s.name in source_waves:
            src_waves[s.name] = source_waves[s.name] - vals0[s.name]
            continue
        w = edge_train(bits_for(pattern, s.data, s.variant), ui, dt, n,
                       ramp_edge(s.v_low, s.v_high, s.rise_s, s.fall_s),
                       ramp_state(s.v_low, s.v_high), delay_s=s.delay_s,
                       invert=s.polarity < 0, periodic=False)[0]
        src_waves[s.name] = w - vals0[s.name]
    KU = np.zeros((P, n))
    KD = np.zeros((P, n))
    for i, d in enumerate(devs):
        if not d.driving:
            continue
        buf = d.buffer

        def edge(rising, dts, start, buf=buf):
            sw = buf.rise if rising else buf.fall
            if sw is None:
                k_on = np.clip(dts / 1e-9, 0, 1)
                k_on = k_on if rising else 1 - k_on
                return np.vstack([k_on, 1 - k_on])
            ku, kd = sw.at(dts)
            return np.vstack([ku, kd])
        kk = edge_train(bits_for(pattern, d.data, d.variant), ui, dt, n, edge,
                        lambda high, buf=buf: np.array(buf.state_k(high)),
                        delay_s=d.delay_s, invert=d.polarity < 0, periodic=False)
        KU[i], KD[i] = kk[0], kk[1]
    if sup is not None:
        KU[len(devs):] = sup.extra_current(net, pattern, dt, n)
    # Responses: ports and sources to every probe node and to the ports.
    m = max(2 * n, fft_samples)
    nf = m // 2 + 1
    freqs = np.arange(nf) / (m * dt)
    targets = list(dict.fromkeys([*port_nodes, *probe_nodes]))
    src_names = [f"port{i}" for i in range(P)] + list(src_waves)
    if not src_names:
        t = np.arange(n) * dt
        out = {nd: np.full(n, op[nd]) for nd in targets}
        if monitor is not None:
            out.update({f"I|{label}": np.full(n, value)
                        for label, value in zip(monitor.labels, monitor.dc(op), strict=True)})
        out[GROUND] = np.zeros(n)
        return t, out, notes
    spec, swing = _spectra(net, src_waves, KU, KD, P, m)
    H = transfers(c, freqs, targets, src_names, net.delay_total_s, spec, swing, monitor)
    if monitor is not None:
        # Supply port kernels use exact_dc below, which requires the
        # original DC response of the linear network.
        if sup is None:
            refine_transient_dc(c, H, freqs[1], targets, src_names, monitor)
        op.update({f"I|{label}": value
                   for label, value in zip(monitor.labels, monitor.dc(op), strict=True)})
        targets.extend(f"I|{label}" for label in monitor.labels)
    # Ideal sources: their change from DC, through the circuit.
    v_src = np.zeros((len(targets), n))
    for j, name in enumerate(src_names[P:], start=P):
        x = np.zeros(m)
        x[:n] = src_waves[name]
        v_src += np.fft.irfft(H[:, :, j] * np.fft.rfft(x)[:, None], m, axis=0)[:n].T
    # Current-port kernels (current linear between samples).
    tri = np.sinc(freqs * dt) ** 2
    Hp = H[:, :, :P] * tri[:, None, None]
    if sup is not None:
        Hp = rail_kernels(Hp, H, sup.pads_on_rail, P, freqs, dt)
    current_rows = [targets.index(node) for pdn in net.pdns.values() for node in pdn.current_nodes]
    if current_rows and sup is not None:
        # A direct current feedthrough must be sampled instantaneously,
        # exactly as a rail's R*I term in rail_kernels. Sinc filtering it
        # separately would show artificial ringing on a resistive network.
        gain = H[-1, current_rows, :P].real
        Hp[:, current_rows] += gain[None] * (1. - tri[:, None, None])
    W = np.fft.irfft(Hp, m, axis=0)                                     # (m, targets, P)
    W = np.ascontiguousarray(W.transpose(1, 2, 0))                     # (targets, P, m)
    # The spectrum stops at the Nyquist frequency, so a response that starts
    # between two samples also has a little before t = 0, which the FFT puts
    # at the end. Without it a kernel does not add up to its DC resistance
    # and every level settles off. What is left of the second half is later
    # than the simulated time.
    early = m - n // 2
    W[:, :, n:early] = 0.0
    # The stepped pads cannot look ahead: that part goes into their sample at 0.
    Wp = W[:P, :, :n].copy()                                            # ports only
    Wp[:, :, 0] += W[:P, :, early:].sum(axis=2)
    if sup is not None:
        # Rail nodes, and the pads on them, to their DC resistance exactly.
        Wp = np.ascontiguousarray(
            exact_dc(Wp.transpose(2, 0, 1), H, sup.pads_on_rail).transpose(1, 2, 0))
    if current_rows and sup is not None:
        # Preserve DC after folding the short pre-response into step zero.
        W[current_rows, :, n:] = 0.
        W[current_rows, :, 0] += H[0, current_rows, :P].real - W[current_rows, :, :n].sum(axis=2)
    v_dc = np.array([op[nd] for nd in targets])
    di = np.zeros((P, n))
    v_port = np.zeros((P, n))
    if P:
        _step(net, Wp, v_dc[:P], v_src[:P], KU, KD, g_ref, op, di, v_port, progress, sup)
        if sup is not None:
            notes += _rail_ringing(sup, Wp)
    # All probes: DC + sources + port currents (FFT convolution).
    out_v = v_dc[:, None] + v_src
    if P:
        Dn = np.fft.rfft(di, m, axis=1)                                 # (P, nf)
        Wf = np.fft.rfft(W, m, axis=2)                                  # (targets, P, nf)
        if sup is not None and sup.pads_on_rail.any():
            # With C_comp on a rail node the other nodes' kernels lose too
            # much by being cut to t >= 0: use their whole spectra.
            Wf = np.ascontiguousarray(Hp.transpose(1, 2, 0))
            if current_rows:
                Wf[current_rows] = np.fft.rfft(W[current_rows], m, axis=2)
        out_v += np.fft.irfft(np.einsum("tpf,pf->tf", Wf, Dn), m, axis=1)[:, :n]
        # The pads themselves: the stepped values (identical up to rounding).
        out_v[:P] = v_port
    t = np.arange(n) * dt
    out = {nd: out_v[i] for i, nd in enumerate(targets)}
    out[GROUND] = np.zeros(n)
    if net.f_data_max is not None and 0.5 / dt > net.f_data_max * 1.01:
        notes.append(f"S-parameter data ends at {net.f_data_max / 1e9:g} GHz; the "
                     f"simulation runs to {0.5 / dt / 1e9:.0f} GHz with the last point held")
    return t, out, notes


def _spectra(net: Netlist, src_waves: dict[str, np.ndarray], KU: np.ndarray,
             KD: np.ndarray, P: int, m: int) -> tuple[np.ndarray, float]:
    """``(spectrum (F, ports then sources), swing)`` that say where an error
    in the transfer shows (:func:`~fysa.prelayout.engine_linear.transfers`).
    The ports' currents are not known until the run is stepped. Each is taken
    as the largest swing over the least reference resistance (20 ohm),
    with the strongest spectrum of anything that switches."""
    waves = list(src_waves.values())
    vs = [abs(d.buffer.vcc - d.buffer.vlo) for d in net.devices]
    drive = [np.abs(np.fft.rfft(w, m)) for w in waves]
    for i, d in enumerate(net.devices):
        if d.driving:
            drive += [vs[i] * np.abs(np.fft.rfft(k[i] - k[i, 0], m)) for k in (KU, KD)]
    swing = max([*(float(np.ptp(w)) for w in waves), *vs], default=0.0)
    port = np.max(drive, axis=0) / 20.0 if drive else np.zeros(m // 2 + 1)
    return np.column_stack([port] * P + drive[:len(waves)]) / m, swing


def _rail_ringing(sup: SupplyTables, Wp: np.ndarray) -> list[str]:
    """A note when a supply rail network's own response has not died away
    by the end of the simulated time: it then wraps round and the rail
    waveforms are less exact. The 1 % threshold is FYSA's own choice."""
    q = len(sup.rail_nodes)
    if not q:
        return []
    w = np.abs(Wp[-q:, -q:, :])
    n = w.shape[2]
    peak = float(np.max(w[:, :, 1:])) if n > 1 else 0.0
    tail = float(np.max(w[:, :, n - max(1, n // 20):]))
    if peak > 0 and tail > 0.01 * peak:
        return ["a supply rail network's response has not died away within the simulated "
                "time (little damping: a decoupling capacitor ringing with the supply "
                "inductance, or loss-free lines on the drivers); the rail waveforms are "
                "less exact - lengthen the pattern or the step window, or give the lines "
                "their loss"]
    return []


def _step(net: Netlist, Wp: np.ndarray, v_dc: np.ndarray, v_src: np.ndarray,
          KU: np.ndarray, KD: np.ndarray, g_ref: np.ndarray, op: dict[str, float],
          di: np.ndarray, v_port: np.ndarray, progress,
          sup: SupplyTables | None = None) -> None:
    """Time-step the ports (see the module docstring); fills *di* and *v_port*."""
    P, n = KU.shape
    tables = sup if sup is not None else _Tables(net)
    g_diag = np.diag(g_ref)
    W0 = Wp[:, :, 0]
    eye = np.eye(P)
    # Head / tail split of the kernel.
    energy = np.cumsum(np.sum(Wp ** 2, axis=(0, 1))[::-1])[::-1]
    total = float(energy[0]) or 1.0
    eff = int(np.searchsorted(-energy, -1e-12 * total))     # where the tail is negligible
    L = max(2, min(n, eff + 1))
    head = min(L, _HEAD)
    tail = Wp[:, :, head:L] if L > head else None
    nfft = 1 << int(math.ceil(math.log2(max(2, head + (L - head))))) if tail is not None else 0
    tail_f = np.fft.rfft(tail, nfft, axis=2) if tail is not None else None
    acc = np.zeros((P, n + L + nfft))
    # DC injected current (the reference from which di is measured).
    v0 = np.array([op[nd] for nd in (sup.nodes if sup is not None
                                     else [d.node for d in net.devices])])
    i0, _ = tables.current(v0, KU[:, 0], KD[:, 0])
    inj0 = -(i0 - g_ref * v0)
    v = v0.copy()
    v_prev = v0.copy()
    block_start = 0
    report = max(1, n // 20)
    solve = np.linalg.solve
    for k in range(n):
        h = v_dc + v_src[:, k] + acc[:, k]
        ku, kd = KU[:, k], KD[:, k]
        # Start Newton from the straight line through the last two steps.
        v, v_prev = 2.0 * v - v_prev, v
        for _ in range(40):
            i, g = tables.current(v, ku, kd)
            d_inj = -(i - g_ref * v) - inj0
            F = v - h - W0 @ d_inj
            # One conductance per pad, or the full Jacobian with supply rails.
            J = eye + (W0 * (g - g_ref)[None, :] if g.ndim == 1 else W0 @ (g - g_diag))
            try:
                dv = solve(J, -F)
            except np.linalg.LinAlgError:
                dv = -F
            mx = float(np.max(np.abs(dv)))
            if mx > 0.5:
                dv *= 0.5 / mx
            v = v + dv
            if mx < 1e-7:
                break
        i, _g = tables.current(v, ku, kd)
        d_inj = -(i - g_ref * v) - inj0
        di[:, k] = d_inj
        v_port[:, k] = v
        hi = min(head, n - k)
        if hi > 1:
            acc[:, k + 1:k + hi] += np.einsum("jpl,p->jl", Wp[:, :, 1:hi], d_inj)
        # Tail: when a block of `head` steps is complete, its effect from
        # `head` samples on, in one FFT.
        if tail_f is not None and (k + 1 - block_start == head or k == n - 1):
            blk = di[:, block_start:k + 1]
            conv = np.fft.irfft(np.einsum("jpf,pf->jf", tail_f,
                                          np.fft.rfft(blk, nfft, axis=1)), nfft, axis=1)
            lo = block_start + head
            span = min(conv.shape[1], acc.shape[1] - lo)
            if span > 0:
                acc[:, lo:lo + span] += conv[:, :span]
            block_start = k + 1
        if progress is not None and k % report == 0:
            progress(k / n)
