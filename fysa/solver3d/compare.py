"""A 3D result beside FYSA's fast model of the same structure.

Both are S-parameters at the same ports, at 50 ohm, right at the structure
(no line on either side), and the step response (TDR) made from them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fysa.return_path import add_crossings
from fysa.solver2d.board_xsec import trace_impedance

from fysa.sim import waveform as wf
from fysa.sim.circuit import GROUND, Circuit
from fysa.sim.settings import SimSettings
from fysa.sim.viafields import add_barrels
from fysa.solver3d.block import dc_s, s_function
from fysa.solver3d.extract import graph_for
from fysa.solver3d.solve import Result3D
from fysa.solver3d.store import FOOTPRINT, GAP, Target, same_place
from fysa.validation.similarity import similarity, similarity_tier

F_LOW_HZ = 1e9
TDR_RISE_S = 35e-12


@dataclass
class Comparison3D:
    freqs_hz: np.ndarray
    s3d: np.ndarray
    fast: np.ndarray
    similarity: float                      # percent, 1 GHz to the top
    tier: str
    worst: float                           # largest |difference| of any term
    worst_hz: float
    verdict: str
    tdr: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)


def fast_s(board, t: Target, r: Result3D, freqs: np.ndarray, settings=None) -> np.ndarray:
    """What the fast model says at the ports of *r*. A footprint has no fast
    model: FYSA joins its traces to the pins directly."""
    if t.kind == FOOTPRINT:
        return np.broadcast_to(dc_s(r.port_nets), (len(freqs), *r.s.shape[1:])).astype(complex)
    g = graph_for(board, t.nets, settings or SimSettings())
    c = Circuit()
    nodes: list[str] = []
    if t.kind == GAP:
        net, x, y = t.places[0]
        p = next(p for p in g.gaps if p.net == net and p.layer_id == t.layer_id
                 and same_place(p.x, p.y, x, y))
        add_crossings(c, [p], lambda lid, w: trace_impedance(
            board.stackup, lid, round(w, 4)).c_pf_per_mm * 1e-9)
        nodes = [p.b, p.a]                 # port 0 leads on along the run
    else:
        vias = {i: v for i, v in enumerate(g.vias) for net, x, y in t.places
                if v["net"] == net and same_place(v["x"], v["y"], x, y)}
        add_barrels(c, [b for b in g.barrels if b.via in vias])
        for pc in g.pad_caps:
            if pc.via in vias:
                c.add_c(pc.node, GROUND, pc.c_pf * 1e-12)
        for net, lid in zip(r.port_nets, r.port_layers, strict=True):
            nodes.append(next(v for v in vias.values() if v["net"] == net)["nodes"][lid])
    # With 50 ohm at every port already, S = (2 / Z0) Z - 1; unlike the open
    # circuit Z matrix this one always exists.
    for n in nodes:
        c.add_r(n, GROUND, r.z_ref)
    z = c.port_impedance(np.asarray(freqs, float), [(n, GROUND) for n in nodes])
    return 2.0 * z / r.z_ref - np.eye(len(nodes))


def tdr_of(freqs: np.ndarray, s: np.ndarray, nets, port: int, *, rise_s: float = TDR_RISE_S,
           z_ref: float = 50.0) -> tuple[np.ndarray, np.ndarray]:
    """``(t, Z)`` looking into *port* with the others ended in *z_ref*. The
    edge is no faster than the solved band allows (0.35 / f_max)."""
    rise = max(rise_s, 0.35 / float(freqs[-1]))
    edge = rise / 0.8
    period = 60.0 * edge
    n = max(int(min(1.5 / rise, float(freqs[-1])) * period), 8)
    stim = wf.pulse(period / 2 - edge, edge, period, v_high=1.0)
    f = stim.freqs(n)
    s11 = s_function(freqs, s, nets)(np.asarray(f, float))[:, port, port]
    t, refl = wf.synthesize(stim.harmonics(n) * s11, period, 4096)
    refl = refl - float(np.mean(refl[-32:]))
    sel = t < 12 * edge
    rho = np.clip(refl[sel], -0.98, 0.98)
    return t[sel], z_ref * (1.0 + rho) / (1.0 - rho)


def _verdict(t: Target, score: float, tier: str, worst: float, f_worst: float) -> str:
    where = f"largest difference {worst:.2f} at {f_worst / 1e9:.0f} GHz"
    if t.kind == FOOTPRINT:
        return (f"Without this result FYSA joins the traces to the pins directly; the "
                f"footprint differs from that by up to {worst:.2f} (at {f_worst / 1e9:.0f} GHz).")
    if tier == "good":
        return f"The fast model agrees with the 3D result ({score:.1f} % similar, {where})."
    if tier == "acceptable":
        return (f"The fast model is close to the 3D result, with visible differences "
                f"({score:.1f} % similar, {where}).")
    return (f"The fast model does not describe this structure well ({score:.1f} % similar, "
            f"{where}): use the 3D result.")


def compare_with_fast(board, t: Target, r: Result3D, settings=None) -> Comparison3D:
    f = r.freqs_hz
    fast = fast_s(board, t, r, f, settings)
    k = f >= F_LOW_HZ
    score = float(similarity(f, r.s, fast, f_min_hz=F_LOW_HZ))
    tier = similarity_tier(score)
    d = np.abs(r.s - fast)[k].max(axis=(1, 2))
    i = int(np.argmax(d))
    worst, fw = float(d[i]), float(f[k][i])
    tdr = {}
    for name, s in (("3D", r.s), ("Fast model", fast)):
        tdr[name] = tdr_of(f, s, r.port_nets, 0, z_ref=r.z_ref)
    return Comparison3D(f, r.s, fast, score, tier, worst, fw,
                        _verdict(t, score, tier, worst, fw), tdr)


def write_result(path: Path, r: Result3D) -> None:
    """The result as a Touchstone file."""
    from fysa.sim.touchstone import Network, write_touchstone
    names = [f"{n} {p}" for n, p in zip(r.port_nets, r.port_names, strict=True)]
    write_touchstone(path, Network(
        freqs_hz=r.freqs_hz, s=r.s, z0=np.full(len(names), r.z_ref),
        comments=[f"FYSA 3D solve (openEMS): {r.title}", *r.notes], ports=names),
        port_names=names)
