"""Phase 4: general signal integrity per net and per bus.

* **Reflections and termination.** Each net is simulated from its driver
  (Thevenin source: IBIS-linearised or the default 40 ohm and edge) through
  its routing, vias and parts to every receiver (IBIS input capacitance or
  the default). From the step response at each receiver: overshoot,
  undershoot (ringback after the first crossing), settling time to 5 %,
  flight time (to 50 %, against the driver into no line) and whether the
  edge is monotonic through the threshold region (30-70 %). A net with too
  much overshoot or a non-monotonic edge gets a suggested series
  termination R = Z0 - R_driver (to the E24 series) at the driver, and is
  re-simulated with it to show the effect.
* **Length, skew and timing.** Nets are grouped into buses by the parts
  they connect (the same driver and receivers). Each net's delay from its
  driver to each receiver is the shortest path through its sections (field
  solved delay per layer and width, plus the via barrels). A bus whose
  delay spread exceeds the skew limit is flagged. A bus with a clock and
  data returning to the master (MISO, SDO) gets the round-trip check
  margin = T/2 - (t_clock + tco + t_data + tsu).
* **Via stubs.** Every via on the nets whose barrel runs past its last
  used layer has a stub; its quarter-wave resonance f = c / (4 L sqrt(Dk))
  is flagged when below the margin times the signal's knee frequency
  (0.35 / rise time).
* **Eye diagrams.** A PRBS at the clock rate through the net's step response
  (:mod:`fysa.sim.eye`), at every receiver; a net's figure is its smallest. A driver with its own frequency and pattern
  (:mod:`fysa.sim.stimulus`) runs at those: random data at its bit rate, or
  its clock, whose "eye" is the clock's two halves laid over each other.

IBIS drivers are linearised (output resistance and edge rate), so the
driver's nonlinear I-V is not modelled here; :mod:`fysa.sim.si_accurate`
runs chosen nets again with the full tables. Receiver clamps are an estimate
(setting *Receiver clamp estimate*, on): each receiver's voltage is clipped
where its clamps conduct (its IBIS clamp curves, else a diode drop beyond
ground and the swing) before overshoot is measured, and the linear figure
is kept beside it. The clamps' damping of later ringing is not modelled.
"""
from __future__ import annotations

import heapq
import logging
import math
import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from fysa.sim import eye as eyemod
from fysa.sim import waveform as wf
from fysa.sim.eye_mask import MaskChoice, MaskResult, judge_choice
from fysa.sim.models import DRIVER, RECEIVER, ModelSet, part_kind
from fysa.sim.netcircuit import NetCircuit, active_pins, build_net_circuit
from fysa.sim.netgraph import NetGraph, ViaOptions
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import Activity
from fysa.solver2d.board_xsec import trace_impedance

if TYPE_CHECKING:
    from fysa.sim.si_accurate import AccurateSI

log = logging.getLogger(__name__)

C0 = 299_792_458.0
E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3,
       4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)
_CLOCK = re.compile(r"SCLK|SCK|CLK|CLOCK", re.IGNORECASE)
_RETURNING = re.compile(r"MISO|SDO|DOUT|SOMI|CIPO", re.IGNORECASE)


def e24(r: float) -> float:
    """The nearest E24 value."""
    if r <= 0:
        return 0.0
    dec = 10 ** math.floor(math.log10(r))
    return min((v * dec for v in (*E24, 10.0)), key=lambda v: abs(math.log(v / r)))


@dataclass
class ReceiverResult:
    pin: str
    overshoot: float               # fraction of the settled swing
    undershoot: float
    settle_s: float
    flight_s: float
    monotonic: bool
    #: Linear overshoot, before the clamp estimate (``None``: no clipping).
    overshoot_unclamped: float | None = None


@dataclass
class ReceiverEye:
    """The eye at one receiver."""
    #: ``None``: it could not be measured.
    metrics: eyemod.EyeMetrics | None
    wave: np.ndarray = field(repr=False)
    spu: int
    #: The eye against the chosen eye mask (:func:`judge_masks`).
    mask: MaskResult | None = None


class ReceiverEyes:
    """What a run says about its eyes, one per receiver pin. *eye* and
    *eye_wave* are the receiver's with the smallest eye height, and *mask*
    the closest to its mask (or furthest into it), which can be another's."""
    eyes: dict[str, ReceiverEye]

    @property
    def eye_pin(self) -> str | None:
        """The receiver with the smallest eye height. One whose eye can't be
        measured comes first: it has no opening to report."""
        heights = [(-math.inf if e.metrics is None else e.metrics.height_v, i, k)
                   for i, (k, e) in enumerate(self.eyes.items())]
        return min(heights)[2] if heights else None

    @property
    def _worst_eye(self) -> ReceiverEye | None:
        pin = self.eye_pin
        return None if pin is None else self.eyes[pin]

    @property
    def eye(self) -> eyemod.EyeMetrics | None:
        e = self._worst_eye
        return None if e is None else e.metrics

    @property
    def eye_wave(self) -> np.ndarray:
        e = self._worst_eye
        return np.zeros(0) if e is None else e.wave

    @property
    def eye_spu(self) -> int:
        e = self._worst_eye
        return 32 if e is None else e.spu

    @property
    def mask_pin(self) -> str | None:
        """The receiver whose eye has the least room to the mask."""
        room = [(e.mask.margin_pct if e.mask.judged else math.inf, i, k)
                for i, (k, e) in enumerate(self.eyes.items()) if e.mask is not None]
        return min(room)[2] if room else None

    @property
    def mask(self) -> MaskResult | None:
        pin = self.mask_pin
        return None if pin is None else self.eyes[pin].mask


@dataclass
class NetSI(ReceiverEyes):
    net: str
    nets: tuple[str, ...]
    driver: str
    driver_model: str
    z0: float
    length_mm: float
    delay_s: float
    receivers: list[ReceiverResult]
    suggested_r: float | None = None
    overshoot_terminated: float | None = None
    flagged: bool = False
    t: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    waves: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    waves_terminated: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    eyes: dict[str, ReceiverEye] = field(repr=False, default_factory=dict)
    notes: list[str] = field(default_factory=list)
    driver_pin: tuple[str, str] | None = None
    #: FYSA picked the driver itself: no role, driver model or stimulus names it.
    driver_inferred: bool = False
    #: When the falling edge starts in *waves* (the rising one starts at 0).
    fall_start_s: float = 0.0
    #: The full-table run, where one was asked for.
    accurate: AccurateSI | None = None
    #: What the driver sends, for the eye.
    activity: Activity | None = None

    @property
    def needs_attention(self) -> bool:
        """The verdict: the Accurate run's where there is one, else the
        linear run's (*flagged*)."""
        return self.flagged if self.accurate is None else self.accurate.flagged

    @property
    def worst_overshoot(self) -> float:
        return max((r.overshoot for r in self.receivers), default=0.0)


@dataclass
class BusTiming:
    name: str
    nets: list[str]
    delays_s: dict[str, float]
    skew_s: float
    flagged: bool
    round_trip_margin_s: float | None = None
    clock: str | None = None
    detail: str = ""


@dataclass
class ViaStub:
    net: str
    x: float
    y: float
    stub_mm: float
    f_res_hz: float
    flagged: bool
    #: "" (not back-drilled), "file" (the design records it) or "setting"
    #: (the Back-drilled nets setting); ``full_stub_mm`` is the stub before.
    backdrill: str = ""
    full_stub_mm: float = 0.0


@dataclass
class SIResult:
    nets: list[NetSI]
    buses: list[BusTiming]
    stubs: list[ViaStub]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)


# --- delays on the graph ----------------------------------------------------------

def _piece_delays(board, g: NetGraph) -> dict[str, list[tuple[str, float]]]:
    st = board.stackup
    adj: dict[str, list[tuple[str, float]]] = {}
    cache: dict[tuple[int, float], float] = {}

    def d_per_mm(layer: int, w: float) -> float:
        key = (layer, round(w, 4))
        if key not in cache:
            cache[key] = trace_impedance(st, layer, key[1]).delay_ps_per_mm * 1e-12
        return cache[key]

    def link(a: str, b: str, d: float) -> None:
        adj.setdefault(a, []).append((b, d))
        adj.setdefault(b, []).append((a, d))
    for p in g.lines:
        link(p.a, p.b, p.length_mm * d_per_mm(p.layer_id, p.width_mm))
    for p in g.coupled:
        for i in (0, 1):
            link(p.near[i], p.far[i], p.length_mm * d_per_mm(p.layers[i], p.widths_mm[i]))
    for b in g.bundles:
        for i in range(len(b.nets)):
            link(b.near[i], b.far[i], b.length_mm * d_per_mm(b.layers[i], b.widths_mm[i]))
    for p in g.barrels:
        link(p.a, p.b, p.delay_s)              # with its pads' capacitance, if modelled
    return adj


def path_delays(board, g: NetGraph, start: str, links: Iterable[tuple[str, str]] = ()
                ) -> dict[str, float]:
    """Shortest delay (s) from node *start* to every node. *links* joins nodes
    with no delay between them: the two ends of a series part."""
    adj = _piece_delays(board, g)
    for a, b in links:
        adj.setdefault(a, []).append((b, 0.0))
        adj.setdefault(b, []).append((a, 0.0))
    dist = {start: 0.0}
    q = [(0.0, start)]
    while q:
        d, u = heapq.heappop(q)
        if d > dist.get(u, math.inf):
            continue
        for v, w in adj.get(u, ()):
            nd = d + w
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                heapq.heappush(q, (nd, v))
    return dist


# --- step metrics -----------------------------------------------------------------

def step_metrics(t: np.ndarray, v: np.ndarray, t_ref: float, t_end: float
                 ) -> tuple[float, float, float, float, bool]:
    """``(overshoot, undershoot, settle, flight, monotonic)`` of a rising
    step response over ``t <= t_end``; *t_ref* is the driver's own 50 %
    time."""
    sel = t <= t_end
    tt, vv = t[sel], v[sel]
    vf = float(np.median(vv[int(len(vv) * 0.85):]))
    if abs(vf) < 1e-12:
        return 0.0, 0.0, 0.0, 0.0, True
    vn = vv / vf
    over = max(0.0, float(vn.max()) - 1.0)
    i50 = int(np.argmax(vn >= 0.5))
    flight = max(0.0, float(tt[i50]) - t_ref)
    i80 = int(np.argmax(vn >= 0.8))
    under = max(0.0, 1.0 - float(vn[i80:].min())) if vn[i80:].size and vn.max() >= 1.0 else 0.0
    out_band = np.nonzero(np.abs(vn - 1.0) > 0.05)[0]
    settle = float(tt[out_band[-1]] - tt[0]) if len(out_band) else 0.0
    # Monotonic through 30-70 %: no reversal of more than 2 % once it is above 30 %.
    i30 = int(np.argmax(vn >= 0.3))
    i70 = int(np.argmax(vn >= 0.7))
    seg = vn[i30:max(i70, i30 + 1) + 1]
    mono = bool(np.all(np.maximum.accumulate(seg) - seg < 0.02)) if seg.size else True
    # Ringback back into the threshold region after crossing 70 %.
    if vn[i70:].size and vn[i70:].min() < 0.7 and vn.max() >= 0.7:
        mono = False
    return over, under, settle, flight, mono


# --- one net -----------------------------------------------------------------------

def _xnet(xnets, name: str):
    for x in xnets.xnets:
        if x.name == name:
            return x
    return xnets.of(name)


def simulate_net(board, project, xnets, net: str, *, settings: SimSettings | None = None,
                 models: ModelSet | None = None, driver: tuple[str, str] | None = None,
                 bus_parts: dict[str, int] | None = None, series_r: float = 0.0,
                 with_eye: bool = True, leave_out: Collection[str] = ()) -> NetSI | None:
    """One net driven from one pin. Parts in *leave_out* are treated as not
    fitted."""
    s = settings or SimSettings()
    mset = models or ModelSet()
    from fysa.sim.crosstalk import choose_driver
    x = _xnet(xnets, net)
    drv = driver or choose_driver(board, x, project, mset, bus_parts or {})
    if drv is None:
        return None
    pins = [(d, p) for n in x.nets for d, p in active_pins(board, n)]
    roles = {k: (DRIVER if k == drv else RECEIVER) for k in pins}
    nc = build_net_circuit(board, x.nets, roles=roles, drivers={drv: "drv"}, settings=s,
                           models=mset, depth=1, leave_out=leave_out)
    if "drv" not in nc.sources:
        return None
    if series_r > 0:
        _add_driver_r(nc, series_r)
    g = nc.graph
    drv_node = nc.pin_nodes[drv]
    # Through the net's series parts, but not through a part to a supply.
    series = [(a, b) for _label, _kind, a, b, na, nb in nc.passives
              if na in x.nets and nb in x.nets]
    delays = path_delays(board, g, drv_node, series)
    rx = [k for k in pins if k != drv and k in nc.pin_nodes and k in nc.pin_models]
    total_delay = max((delays.get(nc.pin_nodes[k], 0.0) for k in rx), default=0.0)
    m = nc.pin_models.get(drv)
    rise = (m.rise_s if m and m.rise_s else s.rise_s)
    swing = (m.v_swing if m and m.v_swing else s.v_io)
    # A driver setup's low level and falling edge. The net is run by itself, so
    # a pair's N leg is run as its P leg is: rising first, with no skew.
    leg = m.drive if m else None
    fall = leg.fall_s if leg else rise
    v_low = leg.v_low if leg else 0.0
    slow = max(rise, fall)
    period = max(40 * total_delay, 40 * slow, 200e-9)
    stim = wf.pulse(period / 2, rise / 0.8, period, fall_s=fall / 0.8, v_high=swing)
    fmax = s.fmax(min(rise, fall))
    n = int(fmax * period)
    f = stim.freqs(n)
    sol = nc.circuit.solve(f)
    coeff = stim.harmonics(n)
    n_samp = int(2 ** math.ceil(math.log2(max(4 * n, 4096))))
    waves: dict[str, np.ndarray] = {}
    results: list[ReceiverResult] = []
    t = np.zeros(0)
    clipped: list[str] = []
    for k in rx:
        h = sol.transfer(nc.pin_nodes[k], "drv")
        t, v = wf.synthesize(coeff * h, period, n_samp)
        base = v_low * float(h[0].real)            # where the driver's low level puts the pin
        v = v + base
        t_ref = rise / 0.8 / 2
        lo, hi = clamp_levels(nc.pin_models.get(k), v_low + swing, s) if s.rx_clamps \
            else (-math.inf, math.inf)
        raw_over = None
        if float(v.max()) > hi or float(v.min()) < lo:
            raw_over = step_metrics(t, v - base, t_ref, period / 2)[0]
            v = np.clip(v, lo, hi)
            clipped.append(f"{k[0]}.{k[1]} ({lo:.2g} to {hi:.2g} V)")
        waves[f"{k[0]}.{k[1]}"] = v
        over, under, settle, flight, mono = step_metrics(t, v - base, t_ref, period / 2)
        if fall != rise or v_low != 0.0:
            # The falling edge too, turned over: its own shape, and clamped
            # from the other side. The worse of the two counts.
            shape = wf.pulse(period / 2, fall / 0.8, period, fall_s=rise / 0.8, v_high=swing)
            _t, d = wf.synthesize(shape.harmonics(n) * h, period, n_samp)
            top = base + swing * float(h[0].real)
            down = top - np.clip(top - d, lo, hi)
            f_over, f_under, f_settle, _f, f_mono = step_metrics(t, down, fall / 0.8 / 2,
                                                                 period / 2)
            if raw_over is not None or f_over > over:
                raw = max(raw_over if raw_over is not None else over,
                          step_metrics(t, d, fall / 0.8 / 2, period / 2)[0])
                raw_over = raw if raw > max(over, f_over) + 1e-9 else raw_over
            over, under, settle = max(over, f_over), max(under, f_under), max(settle, f_settle)
            mono = mono and f_mono
        results.append(ReceiverResult(f"{k[0]}.{k[1]}", over, under, settle, flight, mono,
                                      overshoot_unclamped=raw_over))
    first = next((p for p in g.lines if drv_node in (p.a, p.b)), None) or (
        g.lines[0] if g.lines else None)
    z0 = trace_impedance(board.stackup, first.layer_id, first.trace_width_mm).z0 if first else 50.0
    length = sum(p.length_mm for p in g.lines) + sum(p.length_mm for p in g.coupled)
    out = NetSI(net=net, nets=tuple(x.nets), driver=f"{drv[0]}.{drv[1]}",
                driver_model=m.describe() if m else "", z0=z0, length_mm=length,
                delay_s=total_delay, receivers=results, t=t, waves=waves,
                notes=list(nc.notes), driver_pin=drv,
                driver_inferred=not (project is not None and project.pin_role(*drv) == DRIVER
                                     or mset.driver_setup(*drv) or mset.stimulus(*drv)),
                fall_start_s=rise / 0.8 + period / 2,
                activity=mset.activity(*drv, s))
    if clipped:
        out.notes.append("Receiver clamp estimate: clipped at " + ", ".join(clipped[:4])
                         + (" and more" if len(clipped) > 4 else "")
                         + "; the clamps' damping of later ringing is not modelled.")
    found = mset.driver_setup(*drv)
    if found is not None and found[1].diff:
        out.notes.append(f"{out.driver} is one leg of a differential driver; this is the leg by "
                         "itself. The Interfaces tab's All pairs page runs the pair.")
    bad = out.worst_overshoot > s.overshoot_limit or any(not r.monotonic for r in results)
    out.flagged = bad
    r_drv = (m.r_ohm if m and m.r_ohm else s.driver_r_ohm)
    if bad and series_r == 0.0 and z0 > r_drv:
        rs = e24(z0 - r_drv)
        out.suggested_r = rs
        term = simulate_net(board, project, xnets, net, settings=s, models=mset, driver=drv,
                            series_r=rs, with_eye=False, leave_out=leave_out)
        if term is not None:
            out.overshoot_terminated = term.worst_overshoot
            out.waves_terminated = term.waves
    if with_eye and rx and waves:
        out.eyes = _eyes_for(nc, rx, s, rise, swing, fall, v_low, mset.activity(*drv, s))
    return out


def clamp_levels(model, v_high: float, s: SimSettings) -> tuple[float, float]:
    """``(low, high)`` pin voltages where a receiver's clamps conduct: from
    its IBIS clamp curves, else a diode drop beyond ground and the driver's
    high level."""
    lo = getattr(model, "clamp_lo_v", None)
    hi = getattr(model, "clamp_hi_v", None)
    return (lo if lo is not None else -s.clamp_vf_v,
            hi if hi is not None else v_high + s.clamp_vf_v)


def _add_driver_r(nc: NetCircuit, r: float) -> None:
    """A series resistor *r* at the driver (its source impedance grows)."""
    from dataclasses import replace as dc_replace
    c = nc.circuit
    new = []
    for src in c.sources:
        if src.name == "drv" and src.z is not None:
            z0 = src.z

            def zf(f, z0=z0):
                return z0(f) + r
            c.add_impedance(src.a, src.b, lambda f, z0=z0: -z0(f))
            c.add_impedance(src.a, src.b, zf)
            new.append(dc_replace(src, z=zf))
        else:
            new.append(src)
    c.sources[:] = new


def _eyes_for(nc: NetCircuit, rx: Sequence[tuple[str, str]], s: SimSettings, rise: float,
              swing: float, fall: float, v_low: float, act: Activity
              ) -> dict[str, ReceiverEye]:
    """What the driver sends (PRBS7 at the clock rate, unless it is set to
    something else) through the net, at each receiver of *rx*."""
    ui = act.ui_s
    # Samples per UI: a quarter of the edge, between 32 and 512.
    spu = int(min(max(32, math.ceil(ui / (min(rise, fall) / 4))), 512))
    nbits = 127
    period = ui * 160
    stim = wf.bit(ui, rise, period)
    n = min(int(s.fmax(min(rise, fall)) * period), 160 * spu // 2 - 1)
    sol = nc.circuit.solve(stim.freqs(n))
    sent = stim.harmonics(n)
    change = wf.edge_change(rise, fall, period).harmonics(n) if fall != rise else None
    bits = act.eye_bits(nbits * 3)
    out = {}
    for k in rx:
        h = sol.transfer(nc.pin_nodes[k], "drv")
        _t, pulse = wf.synthesize(sent * h, period, 160 * spu)
        p_short = pulse[: 40 * spu]
        wave = eyemod.waveform_from_pulse(p_short, bits, spu, v_high=v_low + swing, v_low=v_low)
        if change is not None:
            _t, bump = wf.synthesize(change * h, period, 160 * spu)
            wave = eyemod.add_falling_edges(wave, swing * bump[: 40 * spu], bits, spu)
        try:
            met = eyemod.clock_metrics(wave, spu) if act.clock_eye else eyemod.eye_metrics(
                wave, spu, bits=bits, max_delay_ui=eyemod.delay_search_ui(p_short, spu))
        except Exception as e:  # noqa: BLE001 - an eye that can't be measured is reported
            log.debug("eye metrics failed: %s", e)
            met = None
        out[f"{k[0]}.{k[1]}"] = ReceiverEye(met, wave, spu)
    return out


def eye_mask(wave: np.ndarray, spu: int, s: SimSettings, act: Activity | None = None
             ) -> MaskResult | None:
    """A net's eye (at the clock rate, one bit a clock, unless its driver has
    its own) against the mask set. A mask is for data, so a clock has none."""
    choice = MaskChoice.from_dict(vars(s))
    if not wave.size or choice.mask() is None or (act is not None and act.clock_eye):
        return None
    try:
        eye = eyemod.eye_diagram(wave, spu, max_traces=0)
    except ValueError:
        return None
    return judge_choice(eye, choice, diff=False,
                        rate_bps=act.hz if act is not None and act.own else s.clock_hz)


def judge_masks(nets: Sequence[NetSI], s: SimSettings) -> None:
    """Set the mask result of every eye of *nets*, without running them again.
    It is shown beside a net's verdict, which stays the one on its edges."""
    for r in nets:
        for run in (r, r.accurate):
            for e in run.eyes.values() if run is not None else ():
                e.mask = eye_mask(e.wave, e.spu, s, r.activity)


# --- buses, timing, stubs --------------------------------------------------------------

def group_buses(board, xnets, names: Sequence[str]) -> dict[str, list[str]]:
    """Extended nets grouped by the set of active parts they connect."""
    groups: dict[frozenset[str], list[str]] = {}
    for n in names:
        x = _xnet(xnets, n)
        key = frozenset(d for m in x.nets for d, _ in active_pins(board, m)
                        if part_kind(d) == "active")
        if len(key) >= 2:
            groups.setdefault(key, []).append(x.name)
    out = {}
    for key, members in groups.items():
        if len(members) >= 2:
            out[" + ".join(sorted(key))] = sorted(members)
    return out


def bus_timing(board, xnets, name: str, members: Sequence[str], nets_si: dict[str, NetSI],
               s: SimSettings) -> BusTiming:
    delays = {m: nets_si[m].delay_s for m in members if m in nets_si}
    skew = (max(delays.values()) - min(delays.values())) if len(delays) > 1 else 0.0
    clock = next((m for m in members if _CLOCK.search(m)), None)
    margin = None
    detail = ""
    if clock is not None and clock in delays:
        ret = [m for m in members if _RETURNING.search(m) and m in delays]
        if ret:
            t_data = max(delays[m] for m in ret)
            act = nets_si[clock].activity
            hz = act.hz if act is not None and act.own else s.clock_hz
            margin = 0.5 / hz - (delays[clock] + s.tco_s + t_data + s.tsu_s)
            detail = (f"clock {delays[clock] * 1e12:.0f} ps + tco {s.tco_s * 1e9:g} ns + data "
                      f"{t_data * 1e12:.0f} ps + setup {s.tsu_s * 1e9:g} ns against half a "
                      f"{hz / 1e6:g} MHz period")
    flagged = skew > s.max_skew_s or (margin is not None and margin < 0)
    return BusTiming(name=name, nets=list(members), delays_s=delays, skew_s=skew,
                     flagged=flagged, round_trip_margin_s=margin, clock=clock, detail=detail)


def via_stubs(g: NetGraph, s: SimSettings, rise_s: float) -> list[ViaStub]:
    knee = 0.35 / rise_s
    out = []
    for v in g.vias:
        if v["stub_mm"] <= 0.01:
            continue
        # Quarter-wave, c / (4 L sqrt(Dk)); lower where the stub carries pads.
        f_res = v.get("stub_res_hz") or C0 / (4 * v["stub_mm"] * 1e-3 * math.sqrt(v["dk"]))
        out.append(ViaStub(v["net"], v["x"], v["y"], v["stub_mm"], f_res,
                           f_res < s.via_stub_factor * knee,
                           backdrill=", ".join(dict.fromkeys(x for x in v.get(
                               "backdrill", ()) if x)),
                           full_stub_mm=v.get("stub_full_mm", v["stub_mm"])))
    return out


def run_si(board, project, xnets, names: Sequence[str], *,
           settings: SimSettings | None = None, models: ModelSet | None = None,
           eyes: int = 20, progress: Callable[[str], None] | None = None) -> SIResult:
    """Phase 4 on the extended nets *names*: reflections, timing per bus,
    via stubs, and eyes for the *eyes* worst nets."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    say = progress or (lambda _m: None)
    from fysa.sim.crosstalk import _bus_parts
    bus = _bus_parts(board, xnets, names)
    results: dict[str, NetSI] = {}
    stubs: list[ViaStub] = []
    skipped: list[str] = []
    for i, n in enumerate(names):
        say(f"Signal integrity: net {i + 1} of {len(names)} ({n})")
        try:
            r = simulate_net(board, project, xnets, n, settings=s, models=mset, bus_parts=bus,
                             with_eye=False)
        except Exception as e:  # noqa: BLE001 - one bad net must not stop the rest
            log.exception("SI failed for %s", n)
            skipped.append(f"{n}: {type(e).__name__}: {e}")
            continue
        if r is None:
            skipped.append(f"{n}: no driver found")
            continue
        results[n] = r
    # Eyes for the worst nets.
    worst = sorted(results.values(), key=lambda r: -r.worst_overshoot)[:eyes]
    for r in worst:
        try:
            full = simulate_net(board, project, xnets, r.net, settings=s, models=mset,
                                bus_parts=bus, with_eye=True)
            if full is not None:
                r.eyes = full.eyes
        except Exception as e:  # noqa: BLE001
            log.debug("eye failed for %s: %s", r.net, e)
    # Stubs.
    from fysa.sim.netgraph import build_graph
    for n in results:
        g = build_graph(board, _xnet(xnets, n).nets, via_options=ViaOptions.from_settings(s))
        stubs += via_stubs(g, s, s.rise_s)
    buses = [bus_timing(board, xnets, k, v, results, s)
             for k, v in group_buses(board, xnets, list(results)).items()]
    buses.sort(key=lambda b: (not b.flagged, -b.skew_s))
    nets = sorted(results.values(), key=lambda r: (not r.flagged, -r.worst_overshoot))
    judge_masks(nets, s)
    stubs.sort(key=lambda v: v.f_res_hz)
    return SIResult(nets=nets, buses=buses, stubs=stubs, settings=s, skipped=skipped)
