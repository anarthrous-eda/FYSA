"""One physical PDN shared by several SI Lab supply rails.

All port numbers in saved data and diagnostics start at one. Arrays use
[frequency, receiving row, driving column] in *bound* port order. Currents
are positive from the PDN into the loads. There is one common board return.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from fysa.prelayout.lines import load_network
from fysa.sim.circuit import Circuit
from fysa.sim.netparams import interpolate
from fysa.sim.pdn import PdnPort, pdn_map

if TYPE_CHECKING:
    from fysa.prelayout.topology import Block, Topology


def parse_terminations(text: str, count: int, used: list[int]) -> dict[int, float]:
    """Parse e.g. '2=50, 3=short'. An omitted terminal draws zero current."""
    out = {}
    seen = set()
    if not text.strip():
        return out
    for item in text.split(","):
        key, _, value = item.partition("=")
        value = value.strip().lower()
        try:
            k = int(key)
            resistance = {"open": math.inf, "short": 0.}.get(value)
            if resistance is None:
                resistance = float(value)
        except ValueError as exc:
            raise ValueError("Use port=ohms, port=open or port=short, separated by commas") from exc
        if not 1 <= k <= count:
            raise ValueError(f"Termination port {k} is outside 1..{count}")
        if k in used or k in seen:
            raise ValueError(f"Port {k} is already assigned")
        seen.add(k)
        if value != "open":
            if resistance < 0 or not math.isfinite(resistance):
                raise ValueError(f"Port {k} needs a finite non-negative resistance in ohms")
            out[k] = resistance
    return out


def terminated(z: np.ndarray, numbers: list[int], loads: dict[int, float]) -> np.ndarray:
    """Retain the requested ports. A termination shunts AC to the nominal rail.

    Open circuits have I=0. For terminated ports b, Vb = -R Ib.
    Eliminate their currents without taking the inverse of the board matrix.
    """
    a = np.asarray(numbers) - 1
    out = z[:, a[:, None], a]
    if loads:
        b = np.array(list(loads)) - 1
        zb = z[:, b[:, None], b] + np.diag(list(loads.values()))
        rhs = z[:, b[:, None], a]
        try:
            currents = np.linalg.solve(zb, rhs)
        except np.linalg.LinAlgError:
            # Redundant ideal shorts on coincident ports can be consistent.
            currents = np.linalg.pinv(zb) @ rhs
            if not np.allclose(zb @ currents, rhs, atol=1e-12, rtol=1e-8):
                raise ValueError("Inconsistent PDN short circuits. Check unused ports.") from None
        out -= z[:, a[:, None], b] @ currents
    return out


def diagnostics(freqs: np.ndarray, z: np.ndarray) -> list[str]:
    """Sampled passivity and finite-band pre-response screens, not proofs."""
    notes = []
    if freqs[0] > 0:
        notes.append(f"PDN sweep starts at {freqs[0]:g} Hz. DC uses the real part of the "
                     "first sample. Verify low-frequency resistance.")
    hermitian = (z + z.conj().swapaxes(1, 2)) * 0.5
    smallest = np.linalg.eigvalsh(hermitian)[:, 0]
    bad = smallest < -np.maximum(1e-9, 1e-7 * np.max(abs(z), axis=(1, 2)))
    if np.any(bad):
        k = int(np.argmin(np.where(bad, smallest, 0.)))
        notes.append(f"Passivity warning at {freqs[k]:g} Hz. Minimum real-power eigenvalue "
                     f"{smallest[k]:.4g} ohm. Check the source model before relying on transients.")
    if len(freqs) < 8 or freqs[-1] <= 0:
        notes.append("Too few frequency samples to screen for pre-response.")
        return notes
    # Measure energy well before the stimulus in a tapered, band-limited
    # impulse. A delayed resonance wrapping around the record can also trip
    # this warning. Work in batches to limit memory for large port counts.
    grid = np.linspace(0., freqs[-1], 513)
    window = .5 * (1 + np.cos(np.pi * grid / grid[-1]))
    pairs = z.reshape(len(freqs), -1)
    worst = 0.
    peak = np.max(abs(z))
    for k in range(0, pairs.shape[1], 64):
        v = interpolate(freqs, pairs[:, k:k + 64], grid)
        h = np.fft.irfft(v * window[:, None], axis=0)
        energy = np.sum(h*h, axis=0)
        before = np.sum(h[len(h)//2:-4] ** 2, axis=0)
        ratio = np.divide(before, energy, out=np.zeros_like(before),
                          where=energy > max(1e-30, (1e-6 * peak)**2))
        worst = max(worst, float(ratio.max()))
    if worst > .05:
        notes.append(f"Causality warning. Up to {worst:.1%} pre-response energy in a "
                     "band-limited impulse. Check delay, sweep density and frequency coverage.")
    return notes


@dataclass
class PdnResult:
    """Solved local voltages, drawn currents and the effective imported Z."""
    group: str
    nominal_v: float
    rails: list[str]
    ports: list[int]
    names: list[str]
    references: list[str]
    quiet: list[bool]
    freqs_hz: np.ndarray
    z: np.ndarray
    supply_v: np.ndarray
    currents_a: np.ndarray
    notes: list[str] = field(default_factory=list)
    dt_s: float = 1.

    def _drops(self, receiver: int) -> tuple[np.ndarray, np.ndarray]:
        """Zij times Ij for each source. A finite record is treated as periodic."""
        if not 0 <= receiver < len(self.ports):
            raise IndexError(receiver)
        n = self.currents_a.shape[1]
        grid = np.fft.rfftfreq(n, self.dt_s)
        z = interpolate(self.freqs_hz, self.z[:, receiver, :], grid).T
        drop = z * np.fft.rfft(self.currents_a, axis=1)
        drop[:, 0] = drop[:, 0].real
        if n % 2 == 0:
            drop[:, -1] = drop[:, -1].real
        return grid, drop

    def contributions(self, receiver: int) -> np.ndarray:
        """Signed PDN drop by source port (V), excluding local series paths."""
        return np.fft.irfft(self._drops(receiver)[1], n=self.currents_a.shape[1], axis=1)

    def spectrum(self, receiver: int) -> tuple[np.ndarray, np.ndarray]:
        """Hz and complex single-sided peak drop (V), retaining DC and phase."""
        freqs, drop = self._drops(receiver)
        n = self.currents_a.shape[1]
        drop /= n
        drop[:, 1:(n+1)//2] *= 2
        return freqs, drop


@dataclass
class SharedPdn:
    group: str
    nominal_v: float
    rails: list[str]
    ports: list[int]
    metadata: list[PdnPort]
    freqs_hz: np.ndarray
    z: np.ndarray
    notes: list[str]
    quiet: list[bool]

    @property
    def current_nodes(self) -> list[str]:
        return [f"@{self.group}.current{p}" for p in self.ports]

    def stamp(self, circuit: Circuit, supply_nodes: list[str], r: np.ndarray,
              l: np.ndarray) -> None:
        """Modified nodal equations. The auxiliary unknowns are port currents.

        The first rows inject I into the external VDD pins. The remaining
        rows enforce V + (Z + diag(R + jwL)) I = Vnom. Each bias source is
        on that equation, never in parallel with the loaded port. This also
        works for a rank-one lumped PDN whose ports share a copper node.
        """
        n = len(self.ports)
        index = np.arange(n)
        if len(set(supply_nodes)) != n:
            raise ValueError(f"{self.group}: two ports share a wired VDD pin. "
                             "Use one supply rail for devices at the same pin.")

        def equations(f):
            m = np.zeros((len(f), 2*n, 2*n), complex)
            m[:, index, n + index] = -1.
            m[:, n + index, index] = 1.
            m[:, n:, n:] = interpolate(self.freqs_hz, self.z, f)
            m[:, n + index, n + index] += r + 2j*np.pi*f[:, None]*l
            # The DC operating point is real. Do not convert the reactance
            # of the first measured sample into a spurious DC conductance.
            if len(f) and f[0] == 0:
                m[0, n:, n:] = m[0, n:, n:].real
            return m

        circuit.add_block([*supply_nodes, *self.current_nodes], equations, self.group)
        for rail, node in zip(self.rails, self.current_nodes, strict=True):
            circuit.add_isource(f"{rail}.supply", node)

    def result(self, v, probes, dt: float) -> PdnResult:
        supply = np.stack([v[probes[f"{rail}.vdd"][0]] - v[probes[f"{rail}.vss"][0]]
                           for rail in self.rails])
        currents = np.stack([v[node] for node in self.current_nodes])
        if not np.isfinite(currents).all() or not np.isfinite(supply).all():
            raise ValueError(f"{self.group}: non-finite PDN solution. Check models and time step.")
        notes = list(self.notes)
        if .5 / dt > self.freqs_hz[-1] * 1.01:
            notes.append(f"PDN data ends at {self.freqs_hz[-1]:g} Hz. The last sample is "
                         f"held up to {0.5/dt:g} Hz.")
        return PdnResult(self.group, self.nominal_v, self.rails, self.ports,
                         [p.name for p in self.metadata], [p.reference for p in self.metadata],
                         self.quiet, self.freqs_hz, self.z, supply, currents, notes, dt)


def shared_pdn(topo: Topology, model: Block, rails: list[Block]) -> SharedPdn:
    """Resolve port numbers once for the shared model, irrespective of drawing order."""
    path = topo.resolve(model.p("pdn_file"))
    if path is None or not path.is_file():
        raise ValueError(f"{model.id}: choose a PDN Touchstone file")
    if not rails:
        raise ValueError(f"{model.id}: assign at least one Supply rail to this PDN")
    nominal = float(model.p("voltage_v"))
    if not math.isfinite(nominal) or nominal <= 0:
        raise ValueError(f"{model.id}: set a positive nominal voltage")
    nw = load_network(path)
    numbers = [int(b.p("pdn_port")) for b in rails]
    for b, port in zip(rails, numbers, strict=True):
        if b.p("pdn_file"):
            raise ValueError(f"{b.id}: choose either a standalone PDN file or a shared PDN")
        if not 1 <= port <= nw.n_ports:
            raise ValueError(f"{b.id}: {path.name} has no port {port}")
        if numbers.count(port) > 1:
            raise ValueError(f"{model.id}: port {port} is assigned twice. "
                             "Connect all drivers at one port to the same rail.")
        if b.p("voltage_v") and not math.isclose(float(b.p("voltage_v")), nominal):
            raise ValueError(f"{b.id}: supply voltage conflicts with {model.id}. "
                             "Use zero to inherit the PDN voltage.")
    loads = parse_terminations(str(model.p("terminations")), nw.n_ports, numbers)
    info = pdn_map(path, nw)
    freqs = np.asarray(nw.freqs_hz, float)
    if (not freqs.size or not np.isfinite(freqs).all() or np.any(np.diff(freqs) <= 0)
            or freqs[0] < 0):
        raise ValueError(f"{path.name}: PDN frequencies must be finite, non-negative and increasing")
    z = terminated(nw.z(), numbers, loads)
    if not np.isfinite(z).all():
        raise ValueError(f"{path.name}: non-finite PDN impedances")
    notes = [f"{model.id} uses {path.name} at {nominal:g} V with a common board return. "
             "VSS bounce includes only the explicit local return paths."]
    if info.warning:
        notes.append(info.warning)
    if loads:
        notes.append("Unused ports terminated to the nominal supply (ohms): "
                     + ", ".join(f"{p}={r:g}" for p, r in loads.items()))
    unused = sorted(set(range(1, nw.n_ports+1)) - set(numbers) - loads.keys())
    if unused:
        notes.append("Open ports: " + ", ".join(map(str, unused)))
    notes.extend(diagnostics(freqs, z))
    active = {str(d.p("rail")).strip() for d in topo.blocks if d.type == "driver"
              and d.p("source") == "ibis" and d.p("enabled")
              and not str(d.p("data")).startswith("quiet")}
    return SharedPdn(model.id, nominal, [b.id for b in rails], numbers,
                     [info.ports[k-1] for k in numbers], freqs, z, notes,
                     [b.id not in active for b in rails])
