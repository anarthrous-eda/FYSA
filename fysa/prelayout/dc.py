"""The DC operating point of a netlist with its IBIS devices.

At DC every inductor is a short and every capacitor open, so the linear part
of the circuit is its admittance matrix at the solver's floor frequency
(:data:`fysa.sim.circuit.F_FLOOR_HZ`). Each IBIS device adds its pad
current ``I(V)`` (:meth:`fysa.prelayout.buffer.Buffer.current`) at its
switching state, and the node voltages solve

    Y V + I_dev(V) = J

(``J`` the sources' Norton currents) by damped Newton iteration. Both
engines start here: the Live engine linearises each buffer at the points
this finds in the high and low states, the Accurate engine steps away from
it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from fysa.sim.circuit import F_FLOOR_HZ, GROUND, Circuit
from fysa.prelayout.netlist import Netlist

if TYPE_CHECKING:
    from fysa.prelayout.supply import SupplyTables


class ConvergenceError(RuntimeError):
    pass


def element_high(data: str, polarity: int, high: bool) -> bool:
    """Whether a driver (or leg) is high when the main pattern is *high*: a
    quiet driver holds its level; an inverting leg is the opposite."""
    if data == "quiet low":
        level = False
    elif data == "quiet high":
        level = True
    else:
        level = high
    return level if polarity > 0 else not level


def device_k(net: Netlist, high: bool) -> tuple[np.ndarray, np.ndarray]:
    """(Ku, Kd) of every device with the pattern in state *high*."""
    ku = np.zeros(len(net.devices))
    kd = np.zeros(len(net.devices))
    for i, d in enumerate(net.devices):
        if d.driving:
            ku[i], kd[i] = d.buffer.state_k(element_high(d.data, d.polarity, high))
    return ku, kd


def source_values(net: Netlist, high: bool) -> dict[str, float]:
    out = {}
    for s in net.sources:
        if s.kind == "dc":
            out[s.name] = s.v_low
        else:
            on = element_high(s.data, s.polarity, high)
            out[s.name] = s.v_high if on else s.v_low
    return out


def operating_point(net: Netlist, high: bool, *, circuit: Circuit | None = None,
                    values: dict[str, float] | None = None,
                    k: tuple[np.ndarray, np.ndarray] | None = None,
                    g_ref: np.ndarray | None = None,
                    tol: float = 1e-7, max_iter: int = 200,
                    supply: bool | SupplyTables = False) -> dict[str, float]:
    """Node voltages at DC with the pattern in state *high* (or the source
    *values* and device *k* given). ``g_ref`` is a conductance at each
    device node that *circuit* already holds; the same current is taken
    back out of the device, so the solution is unchanged (the Accurate
    engine's form)."""
    c = circuit or net.circuit
    nodes = c.nodes
    n = len(nodes)
    Y = c.admittance_matrix(np.array([F_FLOOR_HZ]))[0].real
    vals = values if values is not None else source_values(net, high)
    J = np.zeros(n)
    f0 = np.array([F_FLOOR_HZ])
    for s in c.sources:
        v = vals.get(s.name, 0.0)
        inj = v * (1.0 / s.z(f0)).real[0] if s.z is not None else v
        if s.a in nodes:
            J[nodes[s.a]] += inj
        if s.b in nodes:
            J[nodes[s.b]] -= inj
    ku, kd = k if k is not None else device_k(net, high)
    if supply and net.rails and net.devices:
        return _with_rails(net, nodes, Y, J, ku, kd, g_ref, tol, max_iter,
                           None if supply is True else supply)
    idx = np.array([nodes[d.node] for d in net.devices], dtype=int)
    gr = np.zeros(len(net.devices)) if g_ref is None else g_ref
    V = np.zeros(n)
    if not len(net.devices):
        V = np.linalg.solve(Y, J)
        return {name: float(V[i]) for name, i in nodes.items()} | {GROUND: 0.0}
    # Start from a guess where every driver pad sits at its state's rail.
    vcc = max(d.buffer.vcc for d in net.devices)
    V[:] = 0.0
    for i, d in enumerate(net.devices):
        V[idx[i]] = d.buffer.vcc * (ku[i] > kd[i]) if d.driving else 0.5 * d.buffer.vcc
    step_cap = max(0.25, 0.2 * vcc)
    for _ in range(max_iter):
        vd = V[idx]
        i_dev = np.zeros(len(idx))
        g_dev = np.zeros(len(idx))
        for j, d in enumerate(net.devices):
            ii, gg = d.buffer.current(vd[j], ku[j], kd[j])
            i_dev[j], g_dev[j] = float(ii), float(gg)
        F = Y @ V - J
        np.add.at(F, idx, i_dev - gr * vd)
        Jm = Y.copy()
        Jm[idx, idx] += g_dev - gr
        try:
            dV = np.linalg.solve(Jm, -F)
        except np.linalg.LinAlgError:
            dV = np.linalg.lstsq(Jm, -F, rcond=None)[0]
        m = float(np.max(np.abs(dV))) if dV.size else 0.0
        if m > step_cap:
            dV *= step_cap / m
        V += dV
        if m < tol:
            return {name: float(V[i]) for name, i in nodes.items()} | {GROUND: 0.0}
    raise ConvergenceError("the DC operating point did not converge (check the IBIS "
                           "tables and the supply levels)")


def _with_rails(net: Netlist, nodes: dict[str, int], Y: np.ndarray, J: np.ndarray,
                ku: np.ndarray, kd: np.ndarray, g_ref: np.ndarray | None, tol: float,
                max_iter: int, tables: SupplyTables | None = None) -> dict[str, float]:
    """The same Newton iteration with the buffers' rail nodes as unknowns
    beside their pads (:class:`fysa.prelayout.supply.SupplyTables`). *ku*,
    *kd* are per pad, or per port with the rail rows of *ku* holding the
    extra supply current. *tables*: the engine's own, which take back the
    reference conductances it put between rail nodes."""
    from fysa.prelayout.supply import SupplyTables
    if tables is None:
        tables = SupplyTables(net)
    M = tables.M
    if len(ku) < M:
        ku = tables.pad_k(ku, tables.static_extra(net, ku, kd))
        kd = tables.pad_k(kd)
    idx = np.array([nodes[nd] for nd in tables.nodes], dtype=int)
    gr = np.zeros(M) if g_ref is None else g_ref
    V = np.zeros(len(nodes))
    vcc = max(d.buffer.vcc for d in net.devices)
    for i, d in enumerate(net.devices):
        V[idx[i]] = d.buffer.vcc * (ku[i] > kd[i]) if d.driving else 0.5 * d.buffer.vcc
    for r in net.rails:
        if r.vdd is not None:
            V[nodes[r.vdd]] = r.v_supply
        if r.vss is not None:
            V[nodes[r.vss]] = r.v_ground
    step_cap = max(0.25, 0.2 * vcc)
    sub = np.ix_(idx, idx)
    for _ in range(max_iter):
        vd = V[idx]
        i_dev, g_dev = tables.current(vd, ku, kd)
        F = Y @ V - J
        np.add.at(F, idx, i_dev - gr * vd)
        Jm = Y.copy()
        Jm[sub] += g_dev - np.diag(gr)
        try:
            dV = np.linalg.solve(Jm, -F)
        except np.linalg.LinAlgError:
            dV = np.linalg.lstsq(Jm, -F, rcond=None)[0]
        m = float(np.max(np.abs(dV))) if dV.size else 0.0
        if m > step_cap:
            dV *= step_cap / m
        V += dV
        if m < tol:
            return {name: float(V[i]) for name, i in nodes.items()} | {GROUND: 0.0}
    raise ConvergenceError("the DC operating point did not converge (check the IBIS "
                           "tables, the supply levels and the supply rail blocks)")
