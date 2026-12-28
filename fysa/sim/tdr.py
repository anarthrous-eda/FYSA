"""A net's impedance along its routed path, and its TDR.

* **Path profile.** The route from the transmitter pin to the receiver pin
  (on a net that ends at a series part, to or from that part's pad:
  :func:`path_pins`)
  is the shortest-delay path through the net's graph
  (:mod:`fysa.sim.netgraph`); each piece on it is a section with its own
  impedance: a trace's Z0 from the field solver for its layer and width, a
  via barrel's coaxial Z0, and for a differential pair twice the odd-mode
  impedance of each coupled stretch (twice Z0 where the legs run apart).
  Copper that leaves the path (stubs, branches) is not on the profile, but
  it is in the TDR.
* **TDR.** The reflection seen looking into the transmitter end, with the
  far end terminated in the reference impedance: a step with the given rise
  time through S11 (Sdd11 for a pair) of the bare interconnect, shown as
  the impedance Z = Zref (1 + rho) / (1 - rho) against time. Time maps back
  to distance through the path's own delays (a reflection from a point
  arrives after twice its one-way delay), and distance to a point on the
  board. As on an instrument, everything behind a large discontinuity reads
  through it, and the rise time blurs anything shorter than the edge.

The model is FYSA's quasi-static lines with losses and coaxial via barrels,
not a 3D solution. A surface pad is a stretch of line as wide as the pad
(:mod:`fysa.sim.netgraph`); a crossing of a slot, void or split in the
reference plane is the series element of :mod:`fysa.sim.planegap` (in the
TDR, and named in the profile's notes; it has no length, so it is not a
section). Via pads are not in it.
"""
from __future__ import annotations

import heapq
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from fysa.sim import waveform as wf
from fysa.sim.models import ModelSet
from fysa.sim.netgraph import NetGraph
from fysa.sim.netparams import single_to_mixed
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance

log = logging.getLogger(__name__)

C0 = 299_792_458.0
#: Default TDR edge (10-90 %), as a fast sampling head's.
DEFAULT_RISE_S = 35e-12
#: Highest frequency used, whatever the edge (the model is quasi-static).
F_MAX_HZ = 40e9

LINE = "trace"
COUPLED = "coupled"
VIA = "via"
PAD = "pad"
#: A plane-gap crossing: on the path (so the route goes through it) but not
#: a section of it; it is in the TDR and in the profile's notes.
GAP = "plane gap"


@dataclass(frozen=True)
class PathSection:
    kind: str
    layer: str
    layer_id: int | None
    width_mm: float
    length_mm: float
    #: Z0, or Zdiff on a pair's profile.
    z: float
    start_mm: float
    delay_s: float
    #: The section's polyline on the board, start to end.
    path: tuple[tuple[float, float], ...]
    #: Inside a pad (``kind`` PAD, ``width_mm`` the pad's): the trace's own
    #: width, and which pad.
    trace_width_mm: float = 0.0
    pad: str = ""

    @property
    def end_mm(self) -> float:
        return self.start_mm + self.length_mm


@dataclass
class PathProfile:
    name: str
    nets: tuple[str, ...]
    is_pair: bool
    tx: str
    rx: str
    sections: list[PathSection]
    z_ref: float
    rise_s: float = DEFAULT_RISE_S
    #: TDR: time (s), impedance (ohm) and the distance (mm) each sample maps to.
    tdr_t: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    tdr_z: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    tdr_d: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    #: Length the TDR's edge smears a feature over (mm).
    blur_mm: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def length_mm(self) -> float:
        return self.sections[-1].end_mm if self.sections else 0.0

    @property
    def delay_s(self) -> float:
        return sum(s.delay_s for s in self.sections)

    @property
    def z_range(self) -> tuple[float, float] | None:
        """Lowest and highest impedance of the trace itself."""
        z = [s.z for s in self.sections if s.kind not in (VIA, PAD)]
        return (min(z), max(z)) if z else None

    @property
    def pad_range(self) -> tuple[float, float] | None:
        """Lowest and highest impedance inside a pad."""
        z = [s.z for s in self.sections if s.kind == PAD]
        return (min(z), max(z)) if z else None

    @property
    def tdr_range(self) -> tuple[float, float] | None:
        """Lowest and highest TDR impedance along the path (clear of the
        far end, where the trace turns to the termination)."""
        if not self.tdr_z.size:
            return None
        sel = (self.tdr_d >= 0) & (self.tdr_d <= self.length_mm - self.blur_mm)
        z = self.tdr_z[sel]
        return (float(z.min()), float(z.max())) if z.size else None

    def point_at(self, d_mm: float) -> tuple[float, float, int | None] | None:
        """The board position *d_mm* along the path."""
        for s in self.sections:
            if s.start_mm - 1e-9 <= d_mm <= s.end_mm + 1e-9 and s.path:
                return (*_along(s.path, (d_mm - s.start_mm) / max(s.length_mm, 1e-12)),
                        s.layer_id)
        return None

    def section_at(self, d_mm: float) -> PathSection | None:
        return next((s for s in self.sections
                     if s.start_mm - 1e-9 <= d_mm <= s.end_mm + 1e-9), None)


def _along(path: Sequence[tuple[float, float]], u: float) -> tuple[float, float]:
    """The point a share *u* (0..1) of the way along polyline *path*."""
    if len(path) == 1:
        return path[0]
    seg = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:], strict=False)]
    total = sum(seg)
    if total <= 0:
        return path[0]
    want = min(max(u, 0.0), 1.0) * total
    for (a, b), ln in zip(zip(path, path[1:], strict=False), seg, strict=True):
        if want <= ln or (a, b) == (path[-2], path[-1]):
            t = 0.0 if ln <= 0 else min(want / ln, 1.0)
            return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        want -= ln
    return path[-1]


# --- the path -----------------------------------------------------------------------

def _edges(board, g: NetGraph, leg: str) -> dict[str, list[tuple[str, float, tuple]]]:
    """Adjacency of *leg*'s pieces: node -> (other node, delay, piece info)."""
    st = board.stackup
    names = {c.layer_id: c.name for c in st.copper}
    cache: dict[tuple, tuple[float, float]] = {}

    def line(layer: int, w: float, sides=None) -> tuple[float, float]:
        key = (layer, round(w, 4), sides)
        if key not in cache:
            ti = trace_impedance(st, layer, key[1], sides)
            cache[key] = (ti.z0, ti.delay_ps_per_mm * 1e-12)
        return cache[key]

    adj: dict[str, list[tuple[str, float, tuple]]] = {}

    def link(a: str, b: str, delay: float, info: tuple) -> None:
        adj.setdefault(a, []).append((b, delay, (*info, a, b)))
        adj.setdefault(b, []).append((a, delay, (*info, a, b)))

    for p in g.lines:
        if p.net != leg:
            continue
        z0, d = line(p.layer_id, p.width_mm, p.sides_mm)
        link(p.a, p.b, p.length_mm * d,
             (PAD if p.pad else LINE, names.get(p.layer_id, str(p.layer_id)), p.layer_id,
              p.width_mm, p.length_mm, z0, None, p.path, p.trace_width_mm, p.pad))
    for p in g.coupled:
        for i in (0, 1):
            if p.nets[i] != leg:
                continue
            z0, d = line(p.layers[i], p.widths_mm[i])
            # Odd mode of the two lines: L(1 - kL), C(1 + kC).
            z_odd = z0 * math.sqrt(max(1.0 - p.k_l, 1e-6) / (1.0 + p.k_c))
            link(p.near[i], p.far[i], p.length_mm * d,
                 (COUPLED, names.get(p.layers[i], str(p.layers[i])), p.layers[i],
                  p.widths_mm[i], p.length_mm, z0, z_odd, (), p.widths_mm[i], ""))
    for b in g.bundles:
        for i, n in enumerate(b.nets):
            if n != leg:
                continue
            z0, d = line(b.layers[i], b.widths_mm[i])
            link(b.near[i], b.far[i], b.length_mm * d,
                 (LINE, names.get(b.layers[i], str(b.layers[i])), b.layers[i],
                  b.widths_mm[i], b.length_mm, z0, None, (), b.widths_mm[i], ""))
    for p in g.barrels:
        if p.net != leg or p.stub:
            continue
        # With via pads modelled: the barrel as one short line carrying them.
        link(p.a, p.b, p.delay_s,
             (VIA, "via", None, 0.0, p.length_mm, p.z_apparent, None, (), 0.0, ""))
    for p in g.gaps:
        if p.net != leg:
            continue
        z0, _d = line(p.layer_id, p.width_mm)
        link(p.a, p.b, 0.0, (GAP, names.get(p.layer_id, str(p.layer_id)), p.layer_id,
                             p.width_mm, 0.0, z0, None, (), p.width_mm, ""))
    return adj


def reach(adj: dict, start: str) -> dict[str, float]:
    """Delay from *start* to every node its copper reaches."""
    dist = {start: 0.0}
    q = [(0.0, start)]
    while q:
        d, u = heapq.heappop(q)
        if d > dist[u]:
            continue
        for v, w, _info in adj.get(u, ()):
            if d + w < dist.get(v, math.inf):
                dist[v] = d + w
                heapq.heappush(q, (d + w, v))
    return dist


def path_pins(board, project, net: str, models: ModelSet,
              pins: dict[tuple[str, str], str], adj: dict
              ) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """The pins *net*'s path runs between: its transmitter and receiver
    when it has both. A net that ends at a series part has one active part
    or none, and its path then runs to the pin furthest along the trace,
    the part's pad. *pins* are the net's routed pins with their nodes.
    ``None`` when no trace joins two pins."""
    from fysa.sim.channel import _ends
    tx, rx = _ends(board, project, [net], models)
    a, b = (tx[0], rx[0]) if tx else (None, None)
    receives = project is not None and b is not None and project.pin_role(*b) == "receiver"
    if a is not None and b is not None and a in pins and b in pins \
            and (a[0] != b[0] or (a != b and receives)) \
            and pins[a] != pins[b] and pins[b] in reach(adj, pins[a]):
        return a, b
    best = None
    for start in ([a] if a in pins else list(pins)[:60]):
        dist = reach(adj, pins[start])
        for k, node in pins.items():
            if node != pins[start] and node in dist and (best is None or dist[node] > best[0]):
                best = (dist[node], start, k)
    if best is None:
        return None
    _d, start, end = best
    # A receiver is where the signal arrives, so the path starts at the part.
    if project is not None and project.pin_role(*start) == "receiver":
        start, end = end, start
    return start, end


def path_sections(board, g: NetGraph, leg: str, start: str, end: str, *,
                  differential: bool = False) -> list[PathSection]:
    """The sections of *leg* along the shortest-delay path from node *start*
    to node *end* (empty when they are not joined by routed copper)."""
    adj = _edges(board, g, leg)
    dist = {start: 0.0}
    prev: dict[str, tuple[str, float, tuple]] = {}
    q = [(0.0, start)]
    while q:
        d, u = heapq.heappop(q)
        if d > dist.get(u, math.inf):
            continue
        if u == end:
            break
        for v, w, info in adj.get(u, ()):
            nd = d + w
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                prev[v] = (u, w, info)
                heapq.heappush(q, (nd, v))
    if end not in prev and end != start:
        return []
    steps = []
    node = end
    while node != start:
        u, w, info = prev[node]
        steps.append((u, node, w, info))
        node = u
    steps.reverse()
    out: list[PathSection] = []
    pos = 0.0
    for u, v, delay, info in steps:
        kind, layer, lid, width, length, z0, z_odd, path, own, pad, a, _b = info
        if kind == GAP:
            continue
        pts = tuple(path)
        if not pts:
            xa, xb = g.node_xy.get(u), g.node_xy.get(v)
            pts = tuple((x[0], x[1]) for x in (xa, xb) if x is not None)
        elif u != a:                       # walked against the piece's direction
            pts = tuple(reversed(pts))
        if differential:
            z = 2.0 * (z_odd if z_odd is not None else z0)
        else:
            z = z0
        # A via barrel has height, not length along the board.
        out.append(PathSection(kind=kind, layer=layer, layer_id=lid, width_mm=width,
                               length_mm=length, z=z, start_mm=pos, delay_s=delay, path=pts,
                               trace_width_mm=own, pad=pad))
        pos += length
    return out


# --- TDR ----------------------------------------------------------------------------

def _tdr(board, nets: Sequence[str], ports: Sequence[tuple[str, str]], stretches: Sequence,
         is_pair: bool, delay_s: float, rise_s: float, z_ref: float, s: SimSettings
         ) -> tuple[np.ndarray, np.ndarray]:
    """``(t, Z)`` looking into the first port (pair: the first two), the
    others terminated in the reference."""
    from fysa.sim.channel import export_sparams
    edge = rise_s / 0.8                       # 0-100 % of a linear ramp
    period = max(8.0 * delay_s + 40.0 * edge, 60.0 * edge)
    fmax = min(1.5 / rise_s, F_MAX_HZ)
    n = max(int(fmax * period), 8)
    stim = wf.pulse(period / 2 - edge, edge, period, v_high=1.0)
    f = stim.freqs(n)
    fq = f.copy()
    fq[0] = fq[1]                             # the DC term reads as the lowest harmonic
    sp = export_sparams(board, nets, ports, None, freqs=fq, stretches=stretches,
                        z_ref=z_ref, settings=s)
    if is_pair:
        s11 = single_to_mixed(sp.s, [(0, 1), (2, 3)]).sdd[:, 0, 0]
        zr = 2.0 * z_ref
    else:
        s11 = sp.s[:, 0, 0]
        zr = z_ref
    c = stim.harmonics(n)
    n_samp = int(2 ** math.ceil(math.log2(max(4 * n, 2048))))
    t, refl = wf.synthesize(c * s11, period, n_samp)
    # The stimulus is periodic, so the reflection rides on whatever the
    # circuit holds between edges (the stimulus's mean through anything slow,
    # such as an AC-coupling capacitor). A single step from rest is the
    # trace less its settled value just before the edge.
    tail = max(int(len(t) * edge / period), 4)
    refl = refl - float(np.mean(refl[-tail:]))
    # The incident step is 1 V, so the reflected wave is rho (as an
    # instrument shows it: the edge's own ramp is part of the trace).
    sel = t < period / 2 - edge
    rho = np.clip(refl[sel], -0.98, 0.98)
    return t[sel], zr * (1.0 + rho) / (1.0 - rho)


def net_path_profile(board, project, nets: Sequence[str], *, name: str = "",
                     settings: SimSettings | None = None, models: ModelSet | None = None,
                     rise_s: float | None = None, z_ref: float | None = None,
                     with_tdr: bool = True) -> PathProfile | None:
    """The impedance profile (and TDR) of a net, or of a pair given as its
    two nets, from its transmitter to its receiver (a single net's ends are
    :func:`path_pins`). ``None`` when there is no pin to start from."""
    from fysa.sim.channel import _ends, pair_stretches
    from fysa.sim.netcircuit import build_net_circuit
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    nets = list(nets)
    is_pair = len(nets) == 2
    tx, rx = _ends(board, project, nets, mset)
    if not tx and is_pair:
        return None
    stretches = pair_stretches(board, nets[0], nets[1]) if is_pair else []
    nc = build_net_circuit(board, nets, stretches=stretches, settings=s, depth=0,
                           include_pins=False)
    g = nc.graph
    if not is_pair:
        adj = _edges(board, g, nets[0])
        found = path_pins(board, project, nets[0], mset,
                          {k: n for k, n in g.pins.items() if n in adj}, adj)
        if found is not None:
            missed = [f"{d}.{p}" for d, p in dict.fromkeys([*tx, *rx])
                      if (d, p) not in found and tx[0][0] != rx[0][0]]
            if missed:
                nc.notes.append(f"No trace joins {' and '.join(missed)} to this path (a pour or "
                                "an unrouted stretch); it runs between the pins the trace joins.")
            tx, rx = [found[0]], [found[1]]
        elif not tx:
            return None
    if any(k not in nc.pin_nodes for k in (*tx, *rx)):
        return None
    sections = path_sections(board, g, nets[0], nc.pin_nodes[tx[0]], nc.pin_nodes[rx[0]],
                             differential=is_pair)
    z_single = z_ref or 50.0
    prof = PathProfile(
        name=name or " / ".join(nets), nets=tuple(nets), is_pair=is_pair,
        tx=", ".join(f"{d}.{p}" for d, p in tx), rx=", ".join(f"{d}.{p}" for d, p in rx),
        sections=sections, z_ref=(2.0 * z_single if is_pair else z_single),
        rise_s=rise_s or DEFAULT_RISE_S, notes=list(nc.notes))
    if not sections:
        prof.notes.append("No routed path joins the two ends (a pour or an unrouted net); "
                          "nothing to profile.")
        return prof
    prof.notes += [f"{label} joins the net to {nb if na in nets else na}: the TDR drops where "
                   "it sits, and reads through it from there on."
                   for label, prefix, _a, _b, na, nb in nc.passives if prefix in ("C", "CN")
                   and (na in nets) != (nb in nets) and "ground" in map(board.net_role, (na, nb))]
    if tx[0] == rx[0]:
        prof.notes.append("Only one active pin on the net: the far end is open.")
    if with_tdr:
        ports = list(dict.fromkeys([*tx, *rx]))
        if is_pair and len(ports) != 4:
            prof.notes.append("The pair's ends share a pin; no TDR.")
            return prof
        try:
            t, z = _tdr(board, nets, ports, stretches, is_pair, prof.delay_s, prof.rise_s,
                        z_single, s)
        except Exception as e:  # noqa: BLE001 - the profile still stands
            log.exception("TDR failed for %s", prof.name)
            prof.notes.append(f"TDR failed: {type(e).__name__}: {e}")
            return prof
        # A reflection from one-way delay tau arrives at 2 tau, half an edge late.
        cum_t = np.concatenate([[0.0], np.cumsum([x.delay_s for x in sections])])
        cum_d = np.concatenate([[0.0], np.cumsum([x.length_mm for x in sections])])
        one_way = (t - prof.rise_s / 0.8 / 2) / 2.0
        d = np.interp(one_way, cum_t, cum_d, left=-1.0, right=cum_d[-1] + 1.0)
        # Before the incident edge has finished rising the trace is still
        # the edge itself, not the line.
        keep = (t >= prof.rise_s / 0.8) & (t <= 2.0 * prof.delay_s + 12.0 * prof.rise_s)
        prof.tdr_t, prof.tdr_z, prof.tdr_d = t[keep], z[keep], d[keep]
        blur = prof.rise_s / 2 / max(prof.delay_s, 1e-15) * prof.length_mm
        prof.blur_mm = min(blur, prof.length_mm / 4)
        prof.notes.append(
            f"TDR with a {prof.rise_s * 1e12:g} ps edge into {prof.z_ref:g} Ω"
            f"{' differential' if is_pair else ''}, the far end terminated in it: features "
            f"shorter than about {blur:.1f} mm are blurred.")
    return prof
