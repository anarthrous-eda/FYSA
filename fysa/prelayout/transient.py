"""One-shot transient simulation of an SI Lab schematic, including extracted boards.

Use the same stamped multiport, transmission lines, packages and nonlinear
IBIS compilers as SI Lab. The Accurate time-stepper accepts independent
sampled source waveforms and returns current monitors in the same solve.
No temporary project files or changes to the source topology are required.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import numpy as np
from scipy.fft import next_fast_len

from fysa.prelayout.current_probes import current_probes
from fysa.prelayout.engine_nonlinear import run_accurate
from fysa.prelayout.netlist import Netlist, R_SHORT_OHM, build
from fysa.prelayout.stimulus import Pattern, bits_for, edge_train, make_pattern, ramp_edge, ramp_state
from fysa.prelayout.topology import Block, Topology
from fysa.prelayout.transient_coupling import coupled_admittance, coupled_transitions
from fysa.prelayout.transient_sources import Stimulus, read_waveform, sample_stimulus
from fysa.sim.circuit import F_FLOOR_HZ, FreqFn
from fysa.sim.viafields import Cavity, cavity_impedance

if TYPE_CHECKING:
    from fysa.transient import Transition

__all__ = ["Stimulus", "TransientResult", "read_waveform", "sample_stimulus", "simulate_transient",
           "coupled_transitions"]

MAX_SAMPLES = 262144


@dataclass
class TransientResult:
    t: np.ndarray
    voltages: dict[str, np.ndarray]
    currents: dict[str, np.ndarray]
    sources: dict[str, np.ndarray]
    notes: list[str]


def _board_via(b: Block) -> FreqFn | None:
    """Reconstitute the saved via as cascaded shunts and line sections.
    This uses each barrel's self-impedance. It does not solve mutual
    coupling between independently extracted via blocks.
    """
    parts = b.origin.get("field_parts")
    if not parts or b.is_diff or b.p("stub_a_mm") or b.p("stub_b_mm"):
        return None
    if any(b.p(k) != v for k, v in b.origin["field_params"].items()):
        return None
    sections = []
    for part in parts:
        cav = part["cavity"]
        if cav:
            cav = Cavity(cav["layers"], cav["height_mm"], cav["dk"], cav["x"], cav["y"],
                         cav["radius_mm"], tuple((x, y, r) for x, y, r in cav["returns"]))
        sections.append((part["l_h"], part["c_f"], cav, abs(part["hi"] - part["lo"])))

    def y(f: np.ndarray) -> np.ndarray:
        jw = 2j * np.pi * np.maximum(f, F_FLOOR_HZ)
        a, d = np.ones_like(jw), np.ones_like(jw)
        # The same minute contact resistance as the SI Lab DC path.
        z, g = np.full_like(jw, R_SHORT_OHM), np.zeros_like(jw)
        for lh, cf, cavity, share in sections:
            yp = jw * cf
            if lh <= 0:
                a, g = a + z * yp, g + d * yp
                continue
            zp = jw * lh if cavity is None else cavity_impedance(f, [cavity])[:, 0, 0] * share
            gamma = np.sqrt(zp * yp)
            u = np.cosh(gamma)
            scale = np.sinc(gamma / (1j * np.pi))
            v, w = zp * scale, yp * scale
            a, z, g, d = a*u + z*w, a*v + z*u, g*u + d*w, g*v + d*u
        result = np.empty((len(f), 2, 2), complex)
        result[:, 0, 0], result[:, 1, 1] = d / z, a / z
        result[:, 0, 1] = result[:, 1, 0] = -1 / z
        return result[:, ::-1, ::-1] if b.origin.get("field_reversed") else result
    return y


def _via_models(topo: Topology, net: Netlist, overrides: Mapping[str, FreqFn], *,
                joint: set[str]) -> None:
    """Replace an entire single-ended via, including any integral stub."""
    models = {k: fn for k, fn in overrides.items() if k not in joint}
    for b in topo.blocks:
        if b.type != "via" or b.id in models or b.id in joint:
            continue
        if model := _board_via(b):
            models[b.id] = model
            net.notes.append(f"{b.id}: using the extracted via's frequency-dependent "
                             "field model (self impedance only).")
    if not models:
        return
    c = net.circuit
    for name, model in models.items():
        if not topo.has_block(name) or topo.block(name).type != "via" or topo.block(name).is_diff:
            raise ValueError(f"{name}: a via model needs a single-ended via")
        a, b = (net.probes[f"{name}.{pin}"][0] for pin in ("a", "b"))
        c.blocks[:] = [blk for blk in c.blocks if blk.label != name]

        def checked(f, fn=model, bid=name):
            y = np.asarray(fn(f), complex)
            if y.shape != (len(f), 2, 2) or not np.all(np.isfinite(y)):
                raise ValueError(f"{bid}: expected a finite 2 × 2 admittance per frequency")
            return y
        c.add_block([a, b], checked, name)


def _sources(topo: Topology, net: Netlist, stimulus: Stimulus, t: np.ndarray,
             by_driver: Mapping[str, Stimulus]
             ) -> tuple[Pattern, dict[str, np.ndarray], dict[str, float]]:
    """Assemble arbitrary ideal sources and IBIS command bits on the same grid."""
    dt = t[1]
    n = len(t)
    native = None
    channels = {}
    waves = {}
    initial_v = {}

    def chosen(block, data):
        if block in by_driver:
            return by_driver[block]
        return stimulus if data == "main" else Stimulus(kind="board")

    def board_pattern():
        nonlocal native
        if native is None:
            native = make_pattern(topo.stimulus(), delay_s=net.delay_total_s,
                                  edge_s=net.edge_min_s)
        return native

    for src in net.sources:
        if src.kind == "dc":
            continue
        cfg = chosen(src.block, src.data)
        if cfg.kind == "board":
            pat = board_pattern()
            data = bits_for(pat, src.data, src.variant)
            count = int(np.ceil(t[-1] / pat.period_s)) + 1
            if count * len(data) > 1_000_000:
                raise ValueError("Too many bits. Shorten the simulation or lower the bit rate")
            wave = edge_train(np.tile(data, count), pat.ui_s, dt, n,
                              ramp_edge(src.v_low, src.v_high, src.rise_s, src.fall_s),
                              ramp_state(src.v_low, src.v_high),
                              delay_s=src.delay_s, invert=src.polarity < 0, periodic=False)[0]
        else:
            wave = sample_stimulus(cfg, t - src.delay_s)
            if src.polarity < 0:
                wave = cfg.low_v + cfg.high_v - wave
            # A zero-delay ideal step can already be high at sample zero.
            # Establish its DC operating point just before the transition.
            if cfg.kind in ("step", "pulse", "clock", "prbs", "pattern"):
                initial_v[src.name] = cfg.low_v if src.polarity > 0 else cfg.high_v
        waves[src.name] = wave
    for dev in net.devices:
        if not dev.driving:
            continue
        key = f"transient:{dev.block}"
        if key not in channels:
            cfg = chosen(dev.block, dev.data)
            if cfg.kind == "board":
                pat = board_pattern()
                data = bits_for(pat, dev.data, dev.variant)
                times = np.floor(t / pat.ui_s + 1e-10).astype(np.int64)
                bits = data[times % len(data)]
                initial = data[-1]
            else:
                bits = sample_stimulus(cfg, t, logic=True)
                initial = bits[0] if cfg.kind in ("sine", "expression", "pwl") else 0
                net.notes.append(f"{dev.block}: IBIS sets the voltage and edge shape. "
                                 "Analogue commands switch at the midpoint of low and high.")
            # The time stepper takes its DC state from the final bit. This
            # guard sample is beyond the displayed window.
            bits[-1] = initial
            channels[key] = bits
        dev.data = key
    return Pattern("transient", np.zeros(n, np.int8), dt, channels=channels), waves, initial_v


def simulate_transient(topo: Topology, stimulus: Stimulus, *, duration_s: float, dt_s: float,
                       corner: str = "typ", progress: Callable[[str], None] | None = None,
                       via_admittance: Mapping[str, FreqFn] | None = None,
                       coupled_vias: tuple[str, Transition] | None = None,
                       driver_stimuli: Mapping[str, Stimulus] | None = None) -> TransientResult:
    """DC initial state followed by one pass, in seconds, volts and amperes.

    For an ideal driver positive current flows out. For passive multiports it
    flows into each terminal. R, L and C currents are from a to b. AC probe
    names match the schematic's physical terminal labels. A via_admittance
    override maps a block ID to a callable returning Y[f, (a,b), (a,b)].
    With coupled_vias=(selected_id, transition), eligible vias on its tagged
    plane pair share one finite multiport instead of individual overrides.
    """
    def say(msg: str) -> None:
        if progress is not None:
            progress(msg)

    if not (math.isfinite(duration_s) and math.isfinite(dt_s) and 0 < dt_s <= duration_s):
        raise ValueError("Duration and time step must be positive, with step ≤ duration")
    if duration_s / dt_s >= MAX_SAMPLES:
        raise ValueError(f"Use at most {MAX_SAMPLES:,} samples. Increase the time step")
    count = int(math.floor(duration_s / dt_s + 1e-9)) + 1
    if corner not in ("typ", "min", "max"):
        raise ValueError("Select one IBIS corner")
    say("Building transient circuit")
    overrides = driver_stimuli or {}
    problems = topo.problems()
    if problems:
        raise ValueError("\n".join(problems))
    for name in overrides:
        if not topo.has_block(name) or topo.block(name).type != "driver":
            raise ValueError(f"Unknown driver {name}")
    # Keep the user's saved drivers intact when overriding the source resistance.
    topo = replace(topo, blocks=[replace(b, params=b.params.copy()) for b in topo.blocks])
    for b in topo.blocks:
        if b.type != "driver" or b.p("source") != "ideal" or not b.p("enabled"):
            continue
        if b.id not in overrides and b.p("data") != "main":
            continue
        r = overrides.get(b.id, stimulus).source_ohm
        if r is not None:
            if not math.isfinite(r) or r < 0:
                raise ValueError("Source resistance must be finite and non-negative")
            b.params["r_out_ohm"] = r
    net = build(topo, corner)
    members = coupled_transitions(topo, *coupled_vias) if coupled_vias else {}
    _via_models(topo, net, via_admittance or {}, joint=set(members) if len(members) > 1 else set())
    joint = {}
    if coupled_vias is not None:
        if len(members) > 1:
            c = net.circuit
            c.blocks[:] = [blk for blk in c.blocks if blk.label not in members]
            pins = [f"{bid}.{end}" for bid in members for end in ("a", "b")]
            joint[len(c.blocks)] = pins
            c.add_block([net.probes[pin][0] for pin in pins], coupled_admittance(members),
                        "Shared finite plane pair")
            net.notes.append("Loaded coupling via a common plane pair for "
                             + ", ".join(members) + ". The selected via defines the plane "
                             "returns and effective spreading radius. Each barrel has its "
                             "own pads and outer posts.")
        else:
            net.notes.append("No other eligible vias on this tagged plane pair.")
    monitor = current_probes(topo, net, progress, joint=joint)
    # Additional samples isolate the end of a single-shot record from
    # truncation at the last point of a non-periodic input.
    n = count + 32
    t = np.arange(n) * dt_s
    pat, waves, initial_v = _sources(topo, net, stimulus, t, overrides)
    fft_samples = 2 * next_fast_len(n)
    # Bound dense transforms for multi-drop buses. Avoid an OS allocation
    # failure and leave the simulation time scale under the user's control.
    rows = len(net.circuit.nodes) + len(monitor.labels)
    ports = len(net.devices) + 2 * len(net.rails)
    budget = 25_000_000 // (max(rows, 1) * max(1, len(waves) + ports))
    if fft_samples > budget:
        raise ValueError("Too many circuit nodes for this sample count. Increase the time step "
                         "or simulate a shorter section of the route")
    if via_admittance or joint:
        # Thinly sampled resonances of a finite plane pair can cause a
        # visible pre-echo in sub-ns records. Improve frequency resolution
        # for those short runs without changing the requested time grid.
        extra = min(6000., budget // 2, 4e-9 / dt_s)
        padded = 2 * next_fast_len(math.ceil(extra))
        if padded <= budget:
            fft_samples = max(fft_samples, padded)
    if net.tx_ami or any(rx.ami_lib for rx in net.receivers):
        net.notes.append("IBIS-AMI equalisers are excluded from single-shot transients.")
    if net.delay_total_s > duration_s:
        net.notes.append("The total interconnect delay exceeds the recorded window. "
                         "Lengthen the run to see the complete response.")
    say("Solving the DC operating point")
    _, values, notes = run_accurate(
        net, pat, dt_s, source_waves=waves, source_initial=initial_v, monitor=monitor,
        fft_samples=fft_samples,
        progress=lambda fraction: say(f"Stepping nonlinear IBIS models {100*fraction:.0f}%"))
    voltages = {name: (values[a] if b is None else values[a] - values[b])[:count]
                for name, (a, b) in net.probes.items()}
    currents = {label: values[f"I|{label}"][:count] for label in monitor.labels}
    for pdn in net.pdns.values():
        for number, node in zip(pdn.ports, pdn.current_nodes, strict=True):
            currents[f"{pdn.group}.p{number}"] = values[node][:count]
    for src in net.circuit.sources:
        if src.name in waves and src.z is not None:
            r_out = float(src.z(np.array([0.]))[0].real)
            currents[src.name] = (waves[src.name][:count] - values[src.a][:count]) / r_out
    if not all(np.isfinite(w).all() for w in (*voltages.values(), *currents.values())):
        raise ValueError("The circuit produced non-finite results. Check the models and time step")
    say("Collecting transient probes")
    return TransientResult(t[:count], voltages, currents,
                           {name: w[:count] for name, w in waves.items()}, net.notes + notes)
