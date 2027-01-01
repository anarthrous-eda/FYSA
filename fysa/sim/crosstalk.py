"""Phase 2: coupled-line simulation of crosstalk noise on each victim.

For each victim the Phase 1 scan found coupled to aggressors, one circuit
(:mod:`fysa.sim.netcircuit`) holds the victim's nets and its strongest
aggressors' nets as transmission lines, the coupled stretches as two-line
MTLs, and every part and pin around them. Each aggressor's driver is its
own source, so a single solve gives every aggressor's transfer to every
victim pin, and the contributions superpose.

From those transfers:

* **Noise waveform**: the periodic steady state for the aggressors
  toggling as a clock (exact from the clock's harmonics,
  :mod:`fysa.sim.waveform`), at every active pin of the victim, and the
  worst-case sum with every aggressor's edges aligned.
  A driver with its own frequency or pattern (:mod:`fysa.sim.stimulus`)
  sends that instead. Aggressors that share a clock have their edges
  aligned; those at different frequencies slide past each other, so their
  extremes add.
* **Spectrum** of the noise at the victim's receiver.
* **In-band noise**: the noise below the victim's band edge after the
  victim's own filter, i.e. at the receiving pin behind the series
  resistor and filter capacitor. With burst activity (a transfer of N
  cycles each frame) the low-frequency content of the bursts is what
  lands in band. The band edge is the -3 dB point from the victim's source
  pin to its receiver, unless set.
* **Rectified offset** (an estimate): amplifier inputs rectify RF; the
  offset follows the EMIRR definition (a 100 mV peak RF signal shifts the
  offset by 100 mV x 10^(-EMIRR/20), scaling with the square of the RF
  amplitude), weighted by the bus's activity.

**Driver choice** per aggressor: a pin tagged as driver in the project; else
one with a driver setup or a frequency of its own; else an IBIS output model; else the part on the most aggressor buses drives the
outgoing lines (clock, MOSI, chip selects) and the part on the fewest
drives data returning to it (MISO, SDO). Every other active pin on an
aggressor is a receiver.

**What-ifs** (:class:`NoiseWhatIf`) re-run a victim with the stretches'
spacing scaled, a grounded guard trace in the gap, a series resistor at
each aggressor driver, or slower edges.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from fysa.sim import waveform as wf
from fysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from fysa.sim.netcircuit import NetCircuit, active_pins, build_net_circuit
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import DATA, Activity, Lines, overlay, worst_peak

log = logging.getLogger(__name__)

#: Net names whose data flows back towards the bus master.
_RETURNING = re.compile(r"MISO|SDO|DOUT|SOMI|CIPO|_RX\b|RXD|DRDY|_SO\b|_SO\d", re.IGNORECASE)
#: Lowest frequency counted as RF for rectification (Hz).
RF_FLOOR_HZ = 10e6


@dataclass(frozen=True)
class NoiseWhatIf:
    label: str = "base"
    spacing_scale: float = 1.0
    guard: bool = False
    guard_width_mm: float = 0.1
    guard_clearance_mm: float = 0.1
    series_r_ohm: float = 0.0
    rise_s: float | None = None

    @property
    def is_base(self) -> bool:
        return (self.spacing_scale == 1.0 and not self.guard and self.series_r_ohm == 0.0
                and self.rise_s is None)


@dataclass
class AggressorNoise:
    aggressor: str
    driver: str                      # "U1.5"
    driver_model: str
    coupled_mm: float
    peak_victim_v: float             # worst victim pin
    peak_rx_v: float                 # at the receiver
    inband_rms_v: float              # at the receiver, in band
    #: Its driver's own frequency and pattern, in words ("": the settings').
    stimulus: str = ""


@dataclass
class VictimNoise:
    victim: str
    nets: tuple[str, ...]
    source_pin: str | None
    receiver_pin: str | None
    band_hz: float
    band_from: str
    aggressors: list[AggressorNoise]
    peak_rx_v: float                 # aligned worst case at the receiver
    peak_victim_v: float
    inband_rms_v: float              # RSS of the aggressors, in band
    rectified_v: float
    pins: list[tuple[str, str]]      # (pin, model description)
    z_rx_ohm: float                  # |Z| at the receiver node at the clock frequency
    t: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    v_rx: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    v_victim: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    spec_f: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    spec_v: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    notes: list[str] = field(default_factory=list)
    whatif: str = "base"
    flagged: bool = False


@dataclass
class NoiseResult:
    victims: list[VictimNoise]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)

    def worst(self) -> list[VictimNoise]:
        return sorted(self.victims, key=lambda v: -v.peak_rx_v)

    def own_stimuli(self) -> str:
        """The aggressors with a frequency or pattern of their own, in words."""
        own = {a.aggressor: a.stimulus for v in self.victims for a in v.aggressors if a.stimulus}
        shown = [f"{n} {text}" for n, text in sorted(own.items())]
        more = f" and {len(shown) - 6} more" if len(shown) > 6 else ""
        return ", ".join(shown[:6]) + more


# --- driver choice ---------------------------------------------------------------

def choose_driver(board, xnet, project, models: ModelSet, bus_parts: dict[str, int],
                  pins: list[tuple[str, str]] | None = None) -> tuple[str, str] | None:
    """The driving pin of an aggressor extended net (see the module
    docstring). *pins*: the net's active pins, where they are known."""
    if pins is None:
        pins = [(d, p) for n in xnet.nets for d, p in active_pins(board, n)]
    if not pins:
        return None
    for d, p in pins:
        if project is not None and project.pin_role(d, p) == "driver":
            return d, p
    for d, p in pins:
        if models.driver_setup(d, p) is not None:
            return d, p
    for d, p in pins:
        if models.stimulus(d, p) is not None:
            return d, p
    for d, p in pins:
        spec = models.part(d)
        if spec.get("ibis"):
            m = models.pin_model(d, p, DRIVER, SimSettings())
            if m.kind == DRIVER and m.source.startswith("IBIS"):
                return d, p
    active = [(d, p) for d, p in pins if part_kind(d) == "active"] or pins
    returning = bool(_RETURNING.search(xnet.name))
    key = (lambda dp: (bus_parts.get(dp[0], 0), dp[0])) if returning else (
        lambda dp: (-bus_parts.get(dp[0], 0), dp[0]))
    return sorted(active, key=key)[0]


def _bus_parts(board, xnets, aggressors: Sequence[str]) -> dict[str, int]:
    """How many aggressor extended nets each part touches."""
    count: dict[str, int] = {}
    for a in aggressors:
        try:
            x = xnets.of(a) if a not in {y.name for y in xnets.xnets} else next(
                y for y in xnets.xnets if y.name == a)
        except (KeyError, StopIteration):
            continue
        parts = {d for n in x.nets for d, _ in active_pins(board, n)}
        for d in parts:
            count[d] = count.get(d, 0) + 1
    return count


def _xnet(xnets, name: str):
    for x in xnets.xnets:
        if x.name == name:
            return x
    return xnets.of(name)


# --- what-ifs on stretches ------------------------------------------------------------

def _guarded_k(st, layer_id: int, w_a: float, w_v: float, gap: float, w_g: float,
               clr: float) -> tuple[float, float, float]:
    """kL, kC between two traces with a grounded guard trace centred in the
    gap (widened to fit it); returns ``(kl, kc, gap used)``."""
    from fysa.solver2d.board_xsec import build_trace_section
    from fysa.solver2d.lines import solve_lines
    g_used = max(gap, w_g + 2 * clr)
    side = (g_used - w_g) / 2
    ts = build_trace_section(st, layer_id, (w_a, w_g, w_v), (side, side))
    p = solve_lines(ts.section, tol=4e-3)
    sel = [0, 2]
    C = p.C[np.ix_(sel, sel)]
    L = p.L
    Lss = L[np.ix_(sel, sel)]
    Lsg = L[np.ix_(sel, [1])]
    Lgg = L[1, 1]
    Leff = Lss - (Lsg @ Lsg.T) / Lgg
    kl = float(Leff[0, 1] / math.sqrt(Leff[0, 0] * Leff[1, 1]))
    kc = float(abs(C[0, 1]) / math.sqrt(C[0, 0] * C[1, 1]))
    return max(kl, 0.0), kc, g_used


def apply_whatif(stretches: Sequence, board, w: NoiseWhatIf, curves=None) -> list:
    if w.spacing_scale == 1.0 and not w.guard:
        return list(stretches)
    st = board.stackup
    if curves is None:
        from fysa.solver2d.coupling_xsec import load_curves
        curves = load_curves(st, None)
    out = []
    guard_cache: dict[tuple, tuple[float, float, float]] = {}
    for s in stretches:
        kl, kc = s.k_l, s.k_c
        w_mean = ((s.agg_width_mm + s.vic_width_mm) / 2) or 0.1
        if s.agg_layer == s.vic_layer:
            gap = s.spacing_mm * w.spacing_scale
            if w.guard:
                key = (s.agg_layer, round(gap, 3), s.agg_width_mm, s.vic_width_mm)
                if key not in guard_cache:
                    guard_cache[key] = _guarded_k(
                        st, s.agg_layer, s.agg_width_mm or w_mean, s.vic_width_mm or w_mean,
                        gap, w.guard_width_mm, w.guard_clearance_mm)
                kl, kc, _ = guard_cache[key]
            elif w.spacing_scale != 1.0:
                kl, kc = curves.same_layer(s.agg_layer, w_mean).at(gap)
        elif w.spacing_scale != 1.0:
            up, lo = sorted((s.agg_layer, s.vic_layer),
                            key=lambda lid: st.layer(lid).index)
            kl, kc = curves.broadside(up, lo, w_mean).at(s.spacing_mm * w.spacing_scale)
        out.append(replace(s, k_l=kl, k_c=kc))
    return out


# --- one victim ----------------------------------------------------------------

def simulate_victim(board, project, xnets, victim: str, pairs: Sequence, *,
                    settings: SimSettings | None = None, models: ModelSet | None = None,
                    whatif: NoiseWhatIf | None = None, bus_parts: dict[str, int] | None = None,
                    curves=None, agg_stretches: Sequence | None = None) -> VictimNoise:
    s = settings or SimSettings()
    w = whatif or NoiseWhatIf()
    mset = models or ModelSet()
    if w.rise_s is not None:
        s = replace(s, rise_s=w.rise_s)
    vx = _xnet(xnets, victim)
    pairs = sorted(pairs, key=lambda p: -p.score)[: s.max_aggressors]
    stretches = [st for p in pairs for st in p.stretches]
    stretches = apply_whatif(stretches, board, w, curves)
    # The aggressors' coupling to each other (a guard trace is between an
    # aggressor and the victim only, so it does not change these).
    if s.couple_aggressors and len(pairs) > 1:
        if agg_stretches is None:
            agg_stretches = aggressor_stretches(board, xnets, [p.aggressor for p in pairs],
                                                curves)
        agg_stretches = apply_whatif(agg_stretches, board, replace(w, guard=False), curves)
    else:
        agg_stretches = []
    bus = bus_parts or {}
    roles: dict[tuple[str, str], str] = {}
    drivers: dict[tuple[str, str], str] = {}
    agg_nets: list[str] = []
    agg_info: dict[str, tuple[str, str]] = {}
    notes: list[str] = []
    for p in pairs:
        ax = _xnet(xnets, p.aggressor)
        drv = choose_driver(board, ax, project, mset, bus)
        agg_nets += list(ax.nets)
        if drv is None:
            notes.append(f"{p.aggressor}: no driving part found; left out.")
            continue
        drivers[drv] = f"agg:{p.aggressor}"
        agg_info[p.aggressor] = drv
        for n in ax.nets:
            for d, pin in active_pins(board, n):
                roles[(d, pin)] = DRIVER if (d, pin) == drv else RECEIVER
    nc = build_net_circuit(board, [*vx.nets, *agg_nets], stretches=stretches, roles=roles,
                           drivers=drivers, settings=s, models=mset,
                           agg_stretches=agg_stretches, bundle=s.couple_aggressors)
    if nc.graph.bundles:
        notes.append(f"{len(nc.graph.bundles)} section(s) simulated as coupled bundles of "
                     f"up to {max(len(b.nets) for b in nc.graph.bundles)} lines (aggressors "
                     "coupled to each other).")
    if w.series_r_ohm > 0:
        _add_series_r(nc, w.series_r_ohm)
    notes += nc.notes
    victim_nets = set(vx.nets)
    v_pins = [(k, node) for k, node in nc.pin_nodes.items()
              if k in nc.pin_models and k not in roles
              and (nc.graph.pin_nets.get(k) in victim_nets or node.startswith("net:"))]
    # Source and receiver of the victim.
    src = _victim_source(board, project, nc, victim_nets)
    rx = _victim_receiver(board, project, nc, victim_nets, src, v_pins)
    rx_node = nc.pin_nodes.get(rx) if rx else None
    vic_nodes = [node for k, node in v_pins if nc.graph.pin_nets.get(k) in victim_nets]
    if not vic_nodes:
        vic_nodes = [n for n in nc.circuit.nodes if any(n.startswith(v + "|") for v in vx.nets)]
    if rx_node is None and vic_nodes:
        rx_node = vic_nodes[0]
    if src is not None and src in nc.pin_nodes:
        nc.circuit.add_isource("victim_src", nc.pin_nodes[src])
    # Each aggressor switches with its own driver's edges (the what-if's
    # edge, when set, applies to all of them).
    rises = {a: aggressor_rise(nc.pin_models.get(drv), s, w) for a, drv in agg_info.items()}
    falls = {a: rises[a] if w.rise_s is not None else aggressor_fall(
        nc.pin_models.get(drv), rises[a]) for a, drv in agg_info.items()}
    fmax = s.fmax(min([*rises.values(), *falls.values()], default=s.rise_s))
    acts = {a: mset.activity(*drv, s) for a, drv in agg_info.items()}
    for a, act in acts.items():
        if act.too_slow(rises[a] / 0.8, falls[a] / 0.8):
            notes.append(f"{a}: its edges are too slow for its {act.describe()}, so it never "
                         "reaches its levels.")
    used = list(acts.values()) or [Activity.of(None, s)]
    sweep = np.geomspace(10.0, 1e9, 61)
    lines = Lines({**{act.wave_key: act.wave_freqs(fmax) for act in used}, "sweep": sweep})
    sol = nc.circuit.solve(lines.grid)

    def wave_transfer(node: str, name: str, act: Activity) -> np.ndarray:
        return lines.of(act.wave_key, sol.transfer(node, name))

    # Band edge.
    band, band_from = s.band_hz, "set"
    if band <= 0:
        band, band_from = 1e6, "default (no victim source found)"
        if src is not None and rx_node is not None and "victim_src" in sol.sources:
            h = np.abs(lines.of("sweep", sol.transfer(rx_node, "victim_src")))
            ref = h[0]
            below = np.nonzero(h < ref / math.sqrt(2))[0]
            if ref > 0 and len(below):
                band = float(sweep[below[0]])
                band_from = f"victim filter ({src[0]}.{src[1]} to {rx[0]}.{rx[1]})" \
                    if rx else "victim filter"
    band = min(max(band, 100.0), 100e6)
    # In-band harmonics of the activity pattern.
    blines = Lines({act: act.band_freqs(band) for act in used})
    sol_b = nc.circuit.solve(blines.grid)

    agg_rows: list[AggressorNoise] = []
    # Summed over the aggressors that switch in step: the time, the receiver's
    # and the worst victim pin's voltage.
    totals: dict[tuple[bool, float], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    # The legs of one differential driver switch together, so their voltages
    # add with their signs; different drivers' add as powers.
    inband: dict[tuple[str, Activity], np.ndarray] = {}
    spectra: dict[tuple[str, tuple[bool, float]], np.ndarray] = {}
    coeffs: dict[str, np.ndarray] = {}
    for p in pairs:
        name = f"agg:{p.aggressor}"
        if name not in sol.sources:
            continue
        drv = agg_info[p.aggressor]
        act = acts[p.aggressor]
        key = act.wave_key
        f_wave = lines.freqs(key)
        n_h = len(f_wave) - 1
        rise_a = rises.get(p.aggressor, s.rise_s)
        fall_a = falls.get(p.aggressor, rise_a)
        model = nc.pin_models.get(drv)
        amp = (model.v_swing or s.v_io) if model else s.v_io
        leg = model.drive if model else None
        # A pair's N leg goes the other way (falling where the pattern rises),
        # and later by the skew.
        turn = leg.polarity * np.exp(-2j * np.pi * f_wave * leg.delay_s) if leg else 1.0
        # The edges are 10-90 %; the wave's ramps are the whole swing.
        up, down = rise_a / 0.8, fall_a / 0.8
        if leg and leg.polarity < 0:
            up, down = down, up
        c_wave = act.wave(n_h, up, down) * turn
        coeffs[name] = c_wave * (amp if leg else s.v_io)
        scale = amp
        found = mset.driver_setup(*drv)
        group = f"setup:{found[0]}" if found is not None else name
        h_rx = wave_transfer(rx_node, name, act) if rx_node else np.zeros(n_h + 1, complex)
        t_a, v_rx = wf.synthesize(c_wave * h_rx * scale, act.wave_period, 2048)
        peak_v = 0.0
        v_vic_worst = np.zeros_like(v_rx)
        for node in vic_nodes:
            _, vv = wf.synthesize(c_wave * wave_transfer(node, name, act) * scale,
                                  act.wave_period, 2048)
            pk = float(np.max(np.abs(vv - vv.mean())))
            if pk > peak_v:
                peak_v, v_vic_worst = pk, vv
        ib = 0.0
        if rx_node is not None:
            f_b = blines.freqs(act)
            cb = act.band(f_b, up, down) * blines.of(act, sol_b.transfer(rx_node, name)) * scale
            if leg:
                cb = cb * leg.polarity * np.exp(-2j * np.pi * f_b * leg.delay_s)
            ib = wf.band_rms(f_b, cb, 1.0, band)
            inband[group, act] = inband[group, act] + cb if (group, act) in inband else cb
        spec = c_wave * h_rx * scale
        spectra[group, key] = spectra[group, key] + spec if (group, key) in spectra else spec
        _t, sum_rx, sum_vic = totals.get(key, (t_a, 0.0, 0.0))
        totals[key] = (t_a, sum_rx + v_rx - v_rx.mean(),
                       sum_vic + v_vic_worst - v_vic_worst.mean())
        agg_rows.append(AggressorNoise(
            aggressor=p.aggressor, driver=f"{drv[0]}.{drv[1]}",
            driver_model=(model.describe() if model else "") + f", {rise_a * 1e9:.3g} ns edges",
            coupled_mm=sum(x.length_mm for x in p.stretches),
            peak_victim_v=peak_v, peak_rx_v=float(np.max(np.abs(v_rx - v_rx.mean()))),
            inband_rms_v=ib, stimulus=act.describe() if act.own else ""))
    inband_sq = sum(wf.band_rms(blines.freqs(act), cb, 1.0, band) ** 2
                    for (_group, act), cb in inband.items())
    spec_f, spec_total = _add_spectra([(lines.freqs(key), np.abs(v))
                                       for (_group, key), v in spectra.items()]
                                      or [(lines.freqs(used[0].wave_key), 0.0)])
    t, total_rx = overlay([(tt, rx_) for tt, rx_, _vic in totals.values()])
    _t, total_vic = overlay([(tt, vic) for tt, _rx, vic in totals.values()])
    peak_rx = worst_peak([rx_ for _t, rx_, _vic in totals.values()])
    peak_vic = worst_peak([vic for _t, _rx, vic in totals.values()])
    if len(totals) > 1:
        notes.append("The aggressors run at different frequencies, so their edges line up only "
                     "now and then: the peak and the waveform are for the moment they do.")
    # Rectification at amplifier inputs (active, non-source pins on the victim side).
    rect = 0.0
    if rx_node is not None:
        busiest = max((act.share for act in used), default=1.0)
        for k, node in v_pins:
            if k == src:
                continue
            emirr = mset.emirr_db(k[0])
            emirr = s.emirr_db if emirr is None else emirr
            vrf = 0.0
            for p in pairs:
                name = f"agg:{p.aggressor}"
                if name in coeffs:
                    act = acts[p.aggressor]
                    rf = lines.freqs(act.wave_key) > RF_FLOOR_HZ
                    v_lines = coeffs[name] * wave_transfer(node, name, act) * rf
                    if act.kind == DATA:
                        # Hundreds of small lines, never all in phase: their waveform's peak.
                        pk = float(np.max(np.abs(wf.synthesize(v_lines, act.wave_period)[1])))
                    else:
                        pk = float(np.sum(2 * np.abs(v_lines[rf])))
                    vrf += pk * math.sqrt(act.share / busiest)
            rect = max(rect, busiest * vrf * vrf / 0.1 * 10 ** (-emirr / 20))
    z_rx = 0.0
    if rx_node is not None:
        try:
            z_rx = float(abs(nc.circuit.port_impedance(np.array([s.clock_hz]),
                                                       [(rx_node, "0")])[0, 0, 0]))
        except np.linalg.LinAlgError:
            z_rx = 0.0
    pins_desc = [(f"{k[0]}.{k[1]}", nc.pin_models[k].describe()) for k, _ in v_pins]
    flagged = peak_rx > s.noise_limit_v
    return VictimNoise(
        victim=victim, nets=tuple(vx.nets),
        source_pin=f"{src[0]}.{src[1]}" if src else None,
        receiver_pin=f"{rx[0]}.{rx[1]}" if rx else None,
        band_hz=band, band_from=band_from, aggressors=sorted(agg_rows, key=lambda a: -a.peak_rx_v),
        peak_rx_v=peak_rx, peak_victim_v=peak_vic, inband_rms_v=math.sqrt(inband_sq),
        rectified_v=rect, pins=pins_desc, z_rx_ohm=z_rx, t=t, v_rx=total_rx,
        v_victim=total_vic, spec_f=spec_f, spec_v=spec_total, notes=notes,
        whatif=w.label, flagged=flagged)


def _add_spectra(parts: Sequence[tuple[np.ndarray, np.ndarray | float]]
                 ) -> tuple[np.ndarray, np.ndarray]:
    """``(f, magnitudes)`` of line spectra, those on the same lines added."""
    f = parts[0][0]
    if any(len(g) != len(f) or not np.array_equal(g, f) for g, _v in parts):
        f = np.unique(np.concatenate([g for g, _v in parts]))
        f = f[np.concatenate([[True], np.diff(f) > 1e-9 * f[1:]])]
    out = np.zeros(len(f))
    for g, v in parts:
        out[np.clip(np.searchsorted(f, g * (1 - 1e-9)), 0, len(f) - 1)] += v
    return f, out


def aggressor_stretches(board, xnets, aggressors: Sequence[str], curves=None) -> list:
    """Coupled stretches between the aggressors themselves (each pair once)."""
    from fysa.coupling import stretches_between
    return stretches_between(board, xnets, aggressors, curves=curves)


def aggressor_rise(model, s: SimSettings, w: NoiseWhatIf | None = None) -> float:
    """An aggressor's edge rate: the what-if's when it sets one, else its
    driver model's (pin or part setting, IBIS ramp), else the global one."""
    if w is not None and w.rise_s is not None:
        return w.rise_s
    rise = getattr(model, "rise_s", 0.0) if model is not None else 0.0
    return rise if rise and rise > 0 else s.rise_s


def aggressor_fall(model, rise_s: float) -> float:
    """An aggressor's falling edge: its driver setup's, else as its rising
    edge (*rise_s*)."""
    drive = getattr(model, "drive", None)
    return drive.fall_s if drive is not None else rise_s


def _add_series_r(nc: NetCircuit, r: float) -> None:
    """A series resistor at every aggressor driver: the source impedance
    grows by *r* (the source is rebuilt with the larger impedance)."""
    c = nc.circuit
    new_src = []
    for src in c.sources:
        if src.name.startswith("agg:") and src.z is not None:
            z0 = src.z
            zf = (lambda f, z0=z0: z0(f) + r)
            new_src.append(replace(src, z=zf))
            # Undo the old loading impedance and add the new one.
            c.add_impedance(src.a, src.b, lambda f, z0=z0: -z0(f))
            c.add_impedance(src.a, src.b, zf)
        else:
            new_src.append(src)
    c.sources[:] = new_src


def _victim_source(board, project, nc: NetCircuit, victim_nets: set[str]):
    """The pin driving the victim: one tagged as driver, else an active pin
    on the victim that a passive ties to another pin of the same part (an
    amplifier output with its feedback network), else ``None``."""
    pins = [k for k in nc.pin_models if nc.graph.pin_nets.get(k) in victim_nets]
    for k in pins:
        if project is not None and project.pin_role(*k) == "driver":
            return k
    for k in pins:
        m = nc.pin_models[k]
        if m.kind == "source":
            return k
    comp_nets = {c.designator: {p.net for p in c.pins} for c in board.components}
    for k in pins:
        own = comp_nets.get(k[0], set())
        for _label, _kind, _a, _b, na, nb in nc.passives:
            for here, other in ((na, nb), (nb, na)):
                if here in victim_nets and other in own and other not in victim_nets:
                    return k
    return None


def _victim_receiver(board, project, nc: NetCircuit, victim_nets: set[str], src,
                     v_pins) -> tuple[str, str] | None:
    """The receiving pin: tagged as receiver; else the modelled pin
    deepest behind the victim's series parts (the converter input behind
    the filter); else any victim pin that is not the source."""
    for k, _ in v_pins:
        if project is not None and project.pin_role(*k) == "receiver":
            return k
    src_net = nc.graph.pin_nets.get(src) if src is not None else None
    best = None
    for k, node in v_pins:
        if src is not None and k[0] == src[0]:
            continue                      # the source part's own pins (its feedback input)
        net = nc.graph.pin_nets.get(k) or (node[4:] if node.startswith("net:") else "")
        depth = nc.lumped_nets.get(net, 0)
        score = (net in victim_nets, net != src_net, -depth, k)
        if best is None or score > best[0]:
            best = (score, k)
    return None if best is None else best[1]


# --- all victims ----------------------------------------------------------------

def run_noise(board, project, xnets, scan, *, settings: SimSettings | None = None,
              models: ModelSet | None = None, victims: Sequence[str] | None = None,
              whatif: NoiseWhatIf | None = None,
              progress: Callable[[str], None] | None = None) -> NoiseResult:
    """Phase 2 on the victims of *scan* (a :class:`fysa.coupling.ScanResult`),
    or on *victims*. Victims chosen by tags or rules are all simulated, coupled
    or not (their supply path still matters); when every signal is a victim,
    only those with coupled aggressors are."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    say = progress or (lambda _m: None)
    by_victim: dict[str, list] = {}
    for p in scan.pairs:
        by_victim.setdefault(p.victim, []).append(p)
    if victims is not None:
        names = list(victims)
    elif scan.victims_from == "all other signals":
        names = list(by_victim)
    else:
        names = list(dict.fromkeys([*by_victim, *scan.victims]))
    bus = _bus_parts(board, xnets, scan.aggressors)
    from fysa.solver2d.coupling_xsec import load_curves
    curves = None
    if (whatif is not None and whatif.spacing_scale != 1.0) or s.couple_aggressors:
        from fysa.board import project_cache_dir
        try:
            cache_dir = project_cache_dir(board.path)
        except Exception:  # noqa: BLE001 - a design with no cache folder solves afresh
            cache_dir = None
        curves = load_curves(board.stackup, cache_dir)
    # Aggressor-to-aggressor stretches, per set of aggressors (victims on one
    # bus share it).
    agg_cache: dict[tuple[str, ...], list] = {}
    out: list[VictimNoise] = []
    skipped: list[str] = []
    for i, v in enumerate(names):
        say(f"Noise simulation: victim {i + 1} of {len(names)} ({v})")
        try:
            vp = sorted(by_victim.get(v, []), key=lambda p: -p.score)[: s.max_aggressors]
            key = tuple(sorted(p.aggressor for p in vp))
            agg = None
            if s.couple_aggressors and len(key) > 1:
                if key not in agg_cache:
                    agg_cache[key] = aggressor_stretches(board, xnets, list(key), curves)
                agg = agg_cache[key]
            out.append(simulate_victim(board, project, xnets, v, by_victim.get(v, []),
                                       settings=s,
                                       models=mset, whatif=whatif, bus_parts=bus,
                                       curves=curves, agg_stretches=agg))
        except Exception as e:  # noqa: BLE001 - one bad victim must not stop the rest
            log.exception("Noise simulation failed for %s", v)
            skipped.append(f"{v}: {type(e).__name__}: {e}")
    out.sort(key=lambda r: -r.peak_rx_v)
    return NoiseResult(victims=out, settings=s, skipped=skipped)
