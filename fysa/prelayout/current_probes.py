"""Current monitors on existing What-if elements. No sense resistors are added.

For a multiport, take I = Y V at the actual solved frequencies, before the
transfer functions are interpolated. Near half-wave points Y becomes very
large, so interpolating V first would amplify even tiny voltage errors.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from fysa.prelayout.netlist import Netlist
from fysa.prelayout.topology import Topology
from fysa.sim.circuit import F_FLOOR_HZ, GROUND, Circuit, Solution


@dataclass
class CurrentProbes:
    circuit: Circuit
    # (probe row, branch index, sign)
    branches: list[tuple[int, int, int]] = field(default_factory=list)
    # (block index, probe row for each terminal, -1 to skip)
    blocks: list[tuple[int, list[int]]] = field(default_factory=list)
    labels: dict[str, int] = field(default_factory=dict)
    progress: Callable[[str], None] | None = None

    def row(self, label: str) -> int:
        return self.labels.setdefault(label, len(self.labels))

    def dc(self, op: dict[str, float]) -> np.ndarray:
        v = np.array([op[n] for n in self.circuit.nodes])[None, :, None]
        sol = Solution(np.array([F_FLOOR_HZ]), self.circuit.nodes, {"op": 0}, v)
        return self.sample(sol, ["op"])[0, :, 0].real

    def sample(self, sol: Solution, names: list[str]) -> np.ndarray:
        f = sol.freqs
        src = [sol.sources[n] for n in names]
        zero = np.zeros((f.size, len(src)), complex)
        out = np.zeros((len(f), len(self.labels), len(src)), complex)

        def volt(node: str) -> np.ndarray:
            return zero if node == GROUND else sol.v[:, sol.nodes[node], src]

        for i, k, sign in self.branches:
            br = self.circuit.branches[k]
            out[:, i] += sign * br.y(f)[:, None] * (volt(br.a) - volt(br.b))
        for k, rows in self.blocks:
            blk = self.circuit.blocks[k]
            v = np.stack([volt(n) for n in blk.nodes], axis=1)
            currents = blk.y(f) @ v
            for p, i in enumerate(rows):
                if i >= 0:
                    out[:, i] += currents[:, p]
        return out


def current_probes(topo: Topology, net: Netlist,
                   progress: Callable[[str], None] | None = None, *,
                   joint: dict[int, list[str]] | None = None) -> CurrentProbes:
    """Positive into the named terminal. A two-pin passive is measured a to b.
    An ideal driver is measured separately, from its open-circuit waveform.
    """
    c = net.circuit
    mon = CurrentProbes(c, progress=progress)
    lookup = {b.id: b for b in topo.blocks}
    for b in topo.blocks:
        indices = net.branch_ranges[b.id]
        if b.type in ("resistor", "capacitor", "inductor"):
            mon.branches.append((mon.row(b.id), indices.start, 1))
        elif b.type == "termination" and b.p("mode") in ("ground", "rc", "diff"):
            mon.branches.append((mon.row(b.id), indices.start, 1))
        elif b.type in ("driver", "receiver"):
            if b.type == "driver" and b.p("source") == "ideal":
                continue
            pin = "out" if b.type == "driver" else "in"
            for leg in ((".p", ".n") if b.is_diff else ("",)):
                nd = net.probes[f"{b.id}.{pin}{leg}"][0]
                if nd == GROUND:
                    continue
                for k in indices:
                    br = c.branches[k]
                    if (br.a == nd) != (br.b == nd):
                        sign = 1 if br.a == nd else -1
                        if b.type == "driver":
                            sign *= -1   # positive out of a source
                        mon.branches.append((mon.row(b.id + leg), k, sign))
    seen: set[str] = set()
    for k, blk in enumerate(c.blocks):
        if joint and k in joint:
            mon.blocks.append((k, [mon.row(pin) for pin in joint[k]]))
            continue
        if blk.label not in lookup:
            continue
        b = lookup[blk.label]
        if b.type not in ("tline", "via", "coupled", "nport"):
            continue
        if b.type == "via" and b.id in seen:
            # A separate open-stub section. Include it at the junction only.
            rows = []
            for node in blk.nodes:
                match = next((name for name, (nd, neg) in net.probes.items()
                              if name.startswith(b.id + ".") and nd == node and neg is None), None)
                rows.append(mon.row(match) if match else -1)
        else:
            pins = [f"{b.id}.{pin}{leg}" for pin, width in topo.pins_of(b)
                    for leg in ((".p", ".n") if width == 2 else ("",))]
            if b.type == "tline" and b.p("definition") == "touchstone":
                from fysa.prelayout.lines import parse_ports
                order = parse_ports(str(b.p("port_map")), len(pins))
                pins = [pins[i] for i in np.argsort(order)]
            rows = [mon.row(pin) for pin in pins]
        seen.add(b.id)
        mon.blocks.append((k, rows))
    return mon
