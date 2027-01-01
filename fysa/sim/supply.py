"""Phase 3: the supply path, and each victim's combined noise budget.

Crosstalk is one way an aggressor reaches a victim. The other common way
is through the supplies: every edge an aggressor driver makes pulls charge
from its rail, the rail's impedance turns that current into ripple, the
ripple travels to the rails that power the victim's parts (through the
regulators and filters between rails) and those parts pass a share of it
to their outputs (their PSRR). This module follows that chain and adds the
return-path estimates, giving every victim a noise budget by path.

**Switching current.** A driver charging its line and receivers draws
I = C dV/dt from its supply on each rising edge (falling edges discharge
to ground). C is the routed line's capacitance (field solver) plus the
receivers' input capacitance. Drivers sharing a rail add up, edges
aligned. The current's line spectrum comes from the activity pattern
(clock, or a burst of N cycles every frame), or from a driver's own
frequency and pattern (:mod:`fysa.sim.stimulus`); drivers at different
frequencies slide past each other, so their ripples' extremes add.

**Rail impedance.** From FYPA when its PDN Touchstone file is given
(``models.pdn``: the file and a map from its ports to ``U5.12`` pins or
``rail:NAME``): the transfer impedance from the aggressor driver's port to
the victim part's port (see :mod:`fysa.sim.pdn`). Otherwise FYSA's own
**estimate**: where the rail has a plane pair, a cavity model of it
(:mod:`fysa.sim.plane`) with the regulator's output (R + jwL), every
decoupling capacitor (value, mounted ESR and ESL) and the drivers and the
victim end at their positions, so spreading inductance and plane
resonances are in; a rail with no plane pair is one point (the same parts
in parallel with its plane capacitance).

**Between rails.** A regulator (an active part powered from one rail with
an output on another) passes 10^(-PSRR/20), rising 20 dB/decade above
its corner; a ferrite bead or inductor between rails forms an LC filter
with the downstream rail's capacitors. The path is the cheapest chain of
hops from the aggressor's rail to the victim part's rail.

**Victim parts.** The victim's source (an amplifier) and receiver (a
converter) each pass their rail ripple with their PSRR (per part in the
models, else the defaults). The source's share then goes through the
victim's own filter to the receiver. A converter's PSRR is specified in
its signal band, so only the in-band ripple counts for the receiver.

**Return paths** (an estimate). A Phase 1 return-path issue on an
aggressor within a few millimetres of the victim's copper forces the
return current round a detour; its inductance (about 1 nH/mm of detour)
times the edge's dI/dt is a voltage between the reference planes there.
How much of it a victim picks up depends on where its source and receiver
are referenced, which the layout alone does not say, so these lines are
listed as warnings beside the budget, not added into its totals. Each is
scaled to the receiver by the victim's own filter at the edge's knee
frequency (0.35 / rise time).
"""
from __future__ import annotations

import logging
import math
import re
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from fysa.sim import waveform as wf
from fysa.sim.models import ModelSet, part_kind
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import Activity, Lines, worst_peak

log = logging.getLogger(__name__)

EPS0 = 8.854e-12
#: Return-detour inductance per mm (H/mm), and the reach of an issue (mm).
DETOUR_H_PER_MM = 1e-9
RETURN_REACH_MM = 5.0
#: Pins on a regulator-like part, at most.
_MAX_REG_PINS = 24


@dataclass
class RailModel:
    name: str
    caps: list[tuple[str, float]]
    plane_c_f: float
    source: str                    # "estimate" or the Touchstone file
    #: The plane-pair network (fysa.sim.plane), when the rail has planes.
    plane: Any = None

    def z(self, f: np.ndarray, s: SimSettings) -> np.ndarray:
        w = 2 * np.pi * np.maximum(np.asarray(f, float), 1.0)
        y = 1.0 / (s.vrm_r_ohm + 1j * w * s.vrm_l_h)
        for _d, c in self.caps:
            y = y + 1.0 / (s.cap_esr_ohm + 1j * w * s.cap_esl_h + 1.0 / (1j * w * c))
        y = y + 1j * w * self.plane_c_f
        return 1.0 / y


@dataclass
class Hop:
    kind: str                      # "regulator" | "filter"
    part: str
    from_rail: str
    to_rail: str


@dataclass
class BudgetLine:
    path: str                      # "crosstalk" | "supply" | "return path"
    source: str                    # aggressor, rail chain or issue
    detail: str
    peak_v: float                  # at the victim's receiver
    inband_rms_v: float
    estimate: bool = False
    in_total: bool = True


@dataclass
class VictimBudget:
    victim: str
    receiver_pin: str | None
    lines: list[BudgetLine]
    notes: list[str] = field(default_factory=list)

    @property
    def peak_v(self) -> float:
        """Worst case at the receiver: the paths' peaks added, edges aligned."""
        return sum(b.peak_v for b in self.lines if b.in_total)

    @property
    def inband_rms_v(self) -> float:
        return math.sqrt(sum(b.inband_rms_v ** 2 for b in self.lines if b.in_total))

    @property
    def warning_peak_v(self) -> float:
        return max((b.peak_v for b in self.lines if not b.in_total), default=0.0)

    def by_path(self) -> dict[str, float]:
        """Peak at the receiver per path (the paths in the total)."""
        out: dict[str, float] = {}
        for b in self.lines:
            if b.in_total:
                out[b.path] = out.get(b.path, 0.0) + b.peak_v
        return out


@dataclass
class SupplyResult:
    budgets: list[VictimBudget]
    rails: dict[str, RailModel]
    hops: list[Hop]
    rail_current: dict[str, float]          # peak switching current per rail (A)
    settings: SimSettings
    notes: list[str] = field(default_factory=list)


# --- rails -------------------------------------------------------------------------

def power_pins(board, designator: str) -> list[tuple[str, str]]:
    """``(pin, net)`` of a part's supply pins (power nets, not ground)."""
    for c in board.components:
        if c.designator == designator:
            return [(p.designator, p.net) for p in c.pins
                    if p.net and board.net_role(p.net) == "power"]
    return []


def rail_model(board, rail: str, copper=None) -> RailModel:
    caps: list[tuple[str, float]] = []
    from fysa.xnets import part_value
    for c in board.components:
        if not c.fitted or c.prefix != "C" or len(c.pins) != 2:
            continue
        nets = [p.net for p in c.pins]
        if rail in nets and any(board.net_role(n) == "ground" for n in nets):
            v = part_value(c)
            if v and v > 0:
                caps.append((c.designator, v))
    plane = 0.0
    if copper is not None:
        st = board.stackup
        for (lid, net), shape in copper.shapes.items():
            if net != rail or not st.has_layer(lid):
                continue
            layer = st.layer(lid)
            gaps = [g for g in (layer.above, layer.below) if g is not None]
            if not gaps:
                continue
            g = min(gaps, key=lambda q: q.thickness_mm)
            area_m2 = float(shape.area) * 1e-6
            plane += EPS0 * g.dk * area_m2 / max(g.thickness_mm * 1e-3, 1e-6)
    return RailModel(rail, caps, plane, "estimate")


#: Words in a part's value or description that mark a regulator.
_REG_WORDS = re.compile(
    r"regulator|\bldo\b|\bvreg|buck|boost|dc[-/ ]?dc|switcher|step[- ]?(down|up)|"
    r"\b(lt30|lt31|lt17|lt19|ltm4|ltc3|lt86|adp1|adp3|adp7|tps6|tps7|tlv7|lm11|lm317|lm337|"
    r"mic5|ncp1|ap21|max16|max88|max389|mcp17|rt9)", re.IGNORECASE)


def _negative(rail: str) -> bool:
    return rail.lstrip().startswith(("-", "N", "VN", "VEE", "V-")) and not rail.upper(
        ).startswith(("NET",))


def is_regulator(c, models: ModelSet | None = None) -> bool:
    """A regulator: declared in the models (``parts[X].regulator``), or a
    part whose value or description says so."""
    if models is not None and models.part(c.designator).get("regulator"):
        return True
    text = " ".join([c.value_text, *(str(v) for k, v in c.parameters.items()
                                     if str(k).lower() in ("description", "comment",
                                                           "part number", "mpn",
                                                           "manufacturer part number"))])
    return bool(_REG_WORDS.search(text))


def find_hops(board, models: ModelSet | None = None) -> list[Hop]:
    """Regulators and series filters between supply rails. Rails of
    opposite polarity are never joined (a dual-supply amplifier is not a
    regulator between them)."""
    hops: list[Hop] = []
    for c in board.components:
        if not c.fitted:
            continue
        rails = sorted({p.net for p in c.pins if p.net and board.net_role(p.net) == "power"})
        if len(rails) < 2:
            continue
        kind = part_kind(c.designator)
        if c.prefix in ("FB", "L") and len(c.pins) == 2:
            hops.append(Hop("filter", c.designator, rails[0], rails[1]))
            hops.append(Hop("filter", c.designator, rails[1], rails[0]))
        elif (kind == "active" and len(c.pins) <= _MAX_REG_PINS and len(rails) <= 3
              and is_regulator(c, models)):
            for a in rails:
                for b in rails:
                    if a != b and _negative(a) == _negative(b):
                        hops.append(Hop("regulator", c.designator, a, b))
    return hops


def rail_chain(hops: Sequence[Hop], start: str, goal: str) -> list[Hop] | None:
    if start == goal:
        return []
    prev: dict[str, Hop] = {}
    q = deque([start])
    seen = {start}
    while q:
        r = q.popleft()
        for h in hops:
            if h.from_rail == r and h.to_rail not in seen:
                seen.add(h.to_rail)
                prev[h.to_rail] = h
                if h.to_rail == goal:
                    out = [h]
                    while out[0].from_rail != start:
                        out.insert(0, prev[out[0].from_rail])
                    return out
                q.append(h.to_rail)
    return None


def _attenuation(f: np.ndarray, rej_db: float, corner_hz: float) -> np.ndarray:
    a = 10 ** (-rej_db / 20.0) * np.sqrt(1.0 + (np.asarray(f) / corner_hz) ** 2)
    return np.minimum(a, 1.0)


def hop_transfer(f: np.ndarray, hop: Hop, rails: dict[str, RailModel], models: ModelSet,
                 s: SimSettings, board) -> np.ndarray:
    if hop.kind == "regulator":
        psrr = models.psrr_db(hop.part)
        return _attenuation(f, s.ldo_psrr_db if psrr is None else psrr, s.ldo_corner_hz)
    comp = next((c for c in board.components if c.designator == hop.part), None)
    from fysa.xnets import part_value
    from fysa.sim.netcircuit import _bead
    w = 2 * np.pi * np.maximum(f, 1.0)
    z_ser: np.ndarray
    bead = _bead(comp.value_text) if comp is not None else None
    if bead is not None:
        z100, fz = bead
        lh = z100 / (2 * math.pi * fz)
        z_ser = 1.0 / (1.0 / (0.05 + 1j * w * lh) + 1.0 / z100)
    else:
        lv = part_value(comp) if comp is not None else None
        z_ser = 0.05 + 1j * w * (lv or 1e-6)
    zr = rails[hop.to_rail].z(f, s)
    return np.abs(zr / (zr + z_ser))


# --- switching current ---------------------------------------------------------------

def supply_current_coeffs(stim: wf.Pwl, c_load: float, n: int) -> np.ndarray:
    """Harmonics 0..n of the supply current C dV/dt on rising edges."""
    rise = max(float(np.min(np.diff(np.concatenate([stim.times, [stim.times[0] +
                                                                    stim.period]])))), 1e-12)
    m = int(min(max(4 * n + 4, stim.period / (rise / 16)), 2 ** 22))
    t = np.arange(m) * stim.period / m
    v = stim.sample(t)
    i = c_load * np.maximum(np.gradient(v, t), 0.0)
    spec = np.fft.rfft(i) / m
    out = np.zeros(n + 1, complex)
    k = min(n + 1, len(spec))
    out[:k] = spec[:k]
    return out


def line_capacitance(board, nets: Sequence[str]) -> float:
    from fysa.solver2d.board_xsec import trace_impedance
    total = 0.0
    for (net, lid), runs in board.traces.items():
        if net not in nets:
            continue
        for tr in runs:
            for w in tr.widths_mm[:1]:
                ti = trace_impedance(board.stackup, lid, w)
                total += ti.c_pf_per_mm * 1e-12 * tr.length_mm
    return total


# --- budget -------------------------------------------------------------------------

def _pin_key(text: str | None) -> tuple[str, str] | None:
    if not text or "." not in text:
        return None
    d, p = text.rsplit(".", 1)
    return d, p


def run_supply(board, project, xnets, scan, noise, *, settings: SimSettings | None = None,
               models: ModelSet | None = None, returns: Sequence = (), copper=None,
               progress: Callable[[str], None] | None = None) -> SupplyResult:
    """Phase 3 for every victim in *noise* (a
    :class:`fysa.sim.crosstalk.NoiseResult`), adding the supply and
    return-path lines to each victim's crosstalk lines."""
    from fysa.sim.crosstalk import _bus_parts, _xnet, choose_driver
    from fysa.sim.netcircuit import build_net_circuit
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    say = progress or (lambda _m: None)
    notes: list[str] = []
    hops = find_hops(board, mset)
    from fysa.sim.pdn import load_pdn
    pdn = load_pdn(mset.pdn)
    notes += pdn.problems
    rails: dict[str, RailModel] = {}

    def rail(name: str) -> RailModel:
        if name not in rails:
            rails[name] = rail_model(board, name, copper)
        return rails[name]

    def with_plane(name: str) -> RailModel:
        """The rail with its plane-pair network built (once)."""
        r = rail(name)
        if s.plane_model and copper is not None and r.plane is None and name not in no_plane:
            say(f"Supply path: plane pair of {name}…")
            r.plane = _build_plane(board, r, copper, hops, s)
            if r.plane is None:
                no_plane.add(name)
            else:
                notes.extend(r.plane.notes)
        return r

    no_plane: set[str] = set()

    # Switching current per rail.
    say("Supply path: aggressor switching currents…")
    bus = _bus_parts(board, xnets, scan.aggressors)
    rail_load: dict[str, float] = {}
    #: Load capacitance per rail, split by what the drivers send, their edge
    #: rates and their swings.
    rail_edges: dict[str, dict[tuple[Activity, float, float], float]] = {}
    rail_drivers: dict[str, list[str]] = {}
    rail_driver_parts: dict[str, list[str]] = {}
    agg_edge: dict[str, tuple[float, float]] = {}
    agg_act: dict[str, Activity] = {}
    for a in scan.aggressors:
        ax = _xnet(xnets, a)
        drv = choose_driver(board, ax, project, mset, bus)
        act = agg_act[a] = mset.activity(*drv, s) if drv else Activity.of(None, s)
        if drv is None:
            continue
        pp = power_pins(board, drv[0])
        if not pp:
            continue
        c_line = line_capacitance(board, ax.nets)
        n_rx = sum(1 for n in ax.nets for c in board.components if c.fitted
                   and c.designator != drv[0] and part_kind(c.designator) == "active"
                   and any(p.net == n for p in c.pins))
        c_load = c_line + n_rx * s.receiver_c_f
        from fysa.sim.crosstalk import aggressor_rise
        m = mset.pin_model(drv[0], drv[1], "driver", s)
        # The whole swing's ramp, not its 10-90 %. A driver setup's own swing;
        # any other driver's is the settings'.
        edge_a = (aggressor_rise(m, s) / 0.8, m.drive.swing if m.drive else s.v_io)
        agg_edge[a] = edge_a
        # Shared between the part's supply rails in proportion to their pins.
        for _pin, net in pp:
            rail_load[net] = rail_load.get(net, 0.0) + c_load / len(pp)
            by_edge = rail_edges.setdefault(net, {})
            drive = (act, *edge_a)
            by_edge[drive] = by_edge.get(drive, 0.0) + c_load / len(pp)
            drv_list = rail_drivers.setdefault(net, [])
            if a not in drv_list:
                drv_list.append(a)
            parts_list = rail_driver_parts.setdefault(net, [])
            if drv[0] not in parts_list:
                parts_list.append(drv[0])
    rail_current = {r: sum(c * v / rise for (_act, rise, v), c in rail_edges[r].items())
                    for r in rail_load}
    fastest = min((rise for e in rail_edges.values() for _act, rise, _v in e),
                  default=s.rise_s / 0.8) * 0.8              # 10-90 %
    used = list(dict.fromkeys(agg_act.values())) or [Activity.of(None, s)]
    waves = {act.wave_key: act.wave_freqs(s.fmax(fastest)) for act in used}

    def wave_currents(rail_name: str) -> dict[Any, tuple[float, np.ndarray]]:
        """``wave key -> (period, coefficients)`` of the rail's switching
        current, each driver group with its own edges."""
        out: dict[Any, tuple[float, np.ndarray]] = {}
        for (act, rise, v), c in rail_edges[rail_name].items():
            key = act.wave_key
            _p, had = out.get(key, (0.0, 0.0))
            out[key] = act.wave_period, had + act.wave_current(len(waves[key]) - 1, rise, v, c)
        return out

    def band_currents(rail_name: str, lines_: Lines) -> dict[Activity, np.ndarray]:
        out: dict[Activity, np.ndarray] = {}
        for (act, rise, v), c in rail_edges[rail_name].items():
            out[act] = out.get(act, 0.0) + act.band_current(lines_.freqs(act), rise, v, c)
        return out

    # Return-path cavities: one network per aggressor layer change, observed
    # at every victim's source and receiver.
    agg_set = set(scan.aggressors)
    agg_returns = [r for r in returns if r.xnet in agg_set]
    vpoints: dict[str, tuple[float, float]] = {}
    for v in noise.victims:
        for role, pin in (("src", v.source_pin), ("rx", v.receiver_pin)):
            xy = _pin_xy(board, _pin_key(pin))
            if xy is not None:
                vpoints[f"{v.victim}|{role}"] = xy
    cavities: dict[int, Any] = {}

    def cavity_of(k: int):
        if k not in cavities:
            from fysa.return_path import LAYER_CHANGE
            from fysa.sim.returns import build_issue_cavity
            iss = agg_returns[k]
            cavities[k] = None
            if (s.return_cavity and iss.kind == LAYER_CHANGE and copper is not None
                    and vpoints):
                try:
                    cavities[k] = build_issue_cavity(
                        board, copper, iss, vpoints, f_max=s.fmax(fastest),
                        port_r_mm=s.plane_port_r_m * 1e3, cap_esr=s.cap_esr_ohm,
                        cap_esl=s.cap_esl_h)
                except Exception:  # noqa: BLE001 - falls back to the detour estimate
                    log.warning("Return-path cavity at (%.1f, %.1f) not built", iss.x, iss.y,
                                exc_info=True)
        return cavities[k]

    budgets: list[VictimBudget] = []
    for i, v in enumerate(noise.victims):
        say(f"Supply path: victim {i + 1} of {len(noise.victims)} ({v.victim})")
        lines = [BudgetLine("crosstalk", a.aggressor, f"{a.coupled_mm:.1f} mm coupled, driver "
                            f"{a.driver}", a.peak_rx_v, a.inband_rms_v) for a in v.aggressors]
        vnotes: list[str] = []
        src = _pin_key(v.source_pin)
        rx = _pin_key(v.receiver_pin)
        # Victim circuit: source-to-receiver voltage transfer.
        vx = _xnet(xnets, v.victim)
        nc = build_net_circuit(board, vx.nets, settings=s, models=mset)
        h_v = None
        lines_ = Lines({**waves, **{act: act.band_freqs(v.band_hz) for act in used}})
        f_all = lines_.grid
        if src and rx and src in nc.pin_nodes and rx in nc.pin_nodes:
            nc.circuit.add_isource("inj", nc.pin_nodes[src])
            sol = nc.circuit.solve(f_all)
            vs = sol.transfer(nc.pin_nodes[src], "inj")
            vr = sol.transfer(nc.pin_nodes[rx], "inj")
            h_v = np.where(np.abs(vs) > 0, vr / np.where(np.abs(vs) > 0, vs, 1), 0)
        parts = [(src, "source", h_v), (rx, "receiver", None)]
        for key, role, h in parts:
            if key is None:
                continue
            pp = power_pins(board, key[0])
            if not pp:
                vnotes.append(f"{key[0]}: no supply pins found; no supply path.")
                continue
            psrr = mset.psrr_db(key[0])
            psrr = s.psrr_dc_db if psrr is None else psrr
            # One line per rail the part draws from (not per pin: the path
            # depends only on the rail, and a part has many pins on each).
            for vrail in sorted({n for _p, n in pp})[:4]:
                best: BudgetLine | None = None
                for arail, i_amp in rail_current.items():
                    chain = rail_chain(hops, arail, vrail)
                    if chain is None:
                        continue
                    by_band = band_currents(arail, lines_)
                    z_a, z_src = _rail_impedance(pdn, with_plane(arail), arail,
                                                 rail_driver_parts.get(arail, []), key,
                                                 chain[0].part if chain else None, f_all, s)
                    t_chain = np.ones(len(f_all))
                    for hp in chain:
                        rail(hp.to_rail)
                        t_chain = t_chain * hop_transfer(f_all, hp, rails, mset, s, board)
                    dev = _attenuation(f_all, psrr, s.psrr_corner_hz)
                    tf = z_a * t_chain * dev
                    if h is not None:
                        tf = tf * h
                    in_band = {act: c * lines_.of(act, tf) for act, c in by_band.items()}
                    if role == "receiver":
                        # A converter's PSRR is in its signal band; only that counts.
                        ripple = [wf.synthesize(c, act.band_period(v.band_hz), 4096)[1]
                                  for act, c in in_band.items()]
                    else:
                        ripple = [wf.synthesize(c * lines_.of(key_, tf), period, 2048)[1]
                                  for key_, (period, c) in wave_currents(arail).items()]
                    peak = worst_peak([w - w.mean() for w in ripple])
                    ib = math.sqrt(sum(wf.band_rms(lines_.freqs(act), c, 1.0, v.band_hz) ** 2
                                       for act, c in in_band.items()))
                    route = " → ".join([arail, *[f"{hp.part} → {hp.to_rail}" for hp in chain]])
                    line = BudgetLine(
                        "supply", route,
                        f"{len(rail_drivers.get(arail, []))} driver(s), {i_amp:.3g} A peak; "
                        f"{key[0]} ({role}) PSRR {psrr:g} dB; {z_src}",
                        peak, ib, estimate=z_src.startswith("estimated"))
                    if best is None or line.peak_v > best.peak_v:
                        best = line
                if best is not None:
                    lines.append(best)
        # Return-path noise near this victim (the aggressors' issues): through
        # the cavity between the reference planes for a layer change, else
        # the detour estimate through the victim's filter at the knee.
        filt = 1.0
        if h_v is not None:
            knee = 0.35 / fastest
            near = f_all[: sum(map(len, waves.values()))] if f_all is lines_.f else f_all
            k = int(np.argmin(np.abs(near - knee)))
            filt = float(min(abs(h_v[k]), 1.0))
        ctx = _ReturnCtx(s, lines_, h_v, v.band_hz, agg_edge, agg_act)
        lines += _return_lines(board, v, agg_returns, s, filt, cavity_of=cavity_of, ctx=ctx)
        budgets.append(VictimBudget(v.victim, v.receiver_pin, lines, vnotes))
    if not rail_current:
        notes.append("No aggressor driver's supply pins were found; no supply path.")
    return SupplyResult(budgets=budgets, rails=rails, hops=hops, rail_current=rail_current,
                        settings=s, notes=notes)


def _rail_impedance(pdn, r: RailModel, rail: str, drivers: list[str],
                    victim_key: tuple[str, str] | None, via_part: str | None,
                    f: np.ndarray, s: SimSettings) -> tuple[np.ndarray, str]:
    """``(|Z|, source)`` of *rail* from its drivers to the victim end: FYPA's
    PDN export when a file covers the rail and its ports reach the parts
    (see :mod:`fysa.sim.pdn`), else the estimate, with the reason."""
    z, why = pdn.transfer(rail, drivers, victim_key, via_part, f)
    if z is not None:
        return z, why
    fypa = f"; {why}" if pdn.files else ""
    if r.plane is not None:
        end = via_part or (victim_key[0] if victim_key else None)
        got = r.plane.transfer(drivers, end, f)
        if got is not None:
            return got[0], f"estimated PDN, {got[1]}{fypa}"
    why_lumped = ("no plane pair" if s.plane_model else "plane-pair model off")
    return np.abs(r.z(f, s)), f"estimated PDN, lumped ({why_lumped}{fypa})"


def _build_plane(board, r: RailModel, copper, hops: Sequence[Hop], s: SimSettings):
    """The rail's plane-pair network (``None`` without a plane pair). The
    regulator sits at a part that feeds the rail: a regulator or filter
    joining it to another rail, else a connector with a pin on it."""
    from fysa.sim.plane import build_rail_plane
    sources = [h.part for h in hops if h.to_rail == r.name and h.kind == "regulator"]
    sources += [h.part for h in hops if h.to_rail == r.name and h.kind == "filter"]
    sources += [c.designator for c in board.components if c.fitted
                and part_kind(c.designator) == "connector"
                and any(p.net == r.name for p in c.pins)]
    return build_rail_plane(board, r.name, copper, caps=r.caps, sources=sources,
                            f_max=s.fmax(), port_r_mm=s.plane_port_r_m * 1e3,
                            vrm_r=s.vrm_r_ohm, vrm_l=s.vrm_l_h, cap_esr=s.cap_esr_ohm,
                            cap_esl=s.cap_esl_h)


@dataclass
class _ReturnCtx:
    s: SimSettings
    lines: Lines
    h_v: np.ndarray | None
    band_hz: float
    #: Each aggressor's edge (s, the whole ramp) and swing (V).
    agg_edge: dict[str, tuple[float, float]]
    #: What each aggressor's driver sends.
    agg_act: dict[str, Activity]


def _pin_xy(board, key: tuple[str, str] | None) -> tuple[float, float] | None:
    if key is None:
        return None
    for c in board.components:
        if c.designator == key[0]:
            for p in c.pins:
                if p.designator == key[1]:
                    return (p.center.x, p.center.y)
    return None


def _cavity_line(iss, cav, v, ctx: _ReturnCtx) -> BudgetLine | None:
    """The voltage the cavity puts between the victim's two ends, at its
    receiver (through its filter), from the aggressor's return current."""
    s = ctx.s
    a, b = f"{v.victim}|src", f"{v.victim}|rx"
    t = cav.transfer(a, b, ctx.lines.grid)
    if t is None:
        return None
    rise, swing = ctx.agg_edge.get(iss.xnet, (s.rise_s / 0.8, s.v_io))
    act = ctx.agg_act[iss.xnet]
    th = t * ctx.h_v if ctx.h_v is not None else t
    f_w, f_b = ctx.lines.freqs(act.wave_key), ctx.lines.freqs(act)
    i_w = act.wave(len(f_w) - 1, rise, rise, swing) / 50.0
    i_b = act.band(f_b, rise, rise, swing) / 50.0
    _t, wave = wf.synthesize(i_w * ctx.lines.of(act.wave_key, th), act.wave_period, 2048)
    peak = float(np.max(np.abs(wave - wave.mean())))
    ib = wf.band_rms(f_b, i_b * ctx.lines.of(act, th), 1.0, ctx.band_hz)
    return BudgetLine(
        "return path", iss.xnet,
        f"{iss.kind} at ({iss.x:.1f}, {iss.y:.1f}): its return crosses the cavity "
        f"{cav.pair.describe().replace('plane pair ', '')}, returned by {cav.shunts}; "
        "the voltage between the victim's ends (cavity model)",
        peak, ib, estimate=True, in_total=s.return_in_total)


def _return_lines(board, v, returns: Sequence, s: SimSettings, filt: float = 1.0, *,
                  cavity_of=None, ctx: _ReturnCtx | None = None) -> list[BudgetLine]:
    """Return-path lines for the aggressors' issues near the victim: the
    cavity model for a layer change where it applies, else the detour
    estimate for issues near the victim's copper."""
    if not returns:
        return []
    out: list[BudgetLine] = []
    done: set[int] = set()
    if cavity_of is not None and ctx is not None:
        for k, iss in enumerate(returns):
            cav = cavity_of(k)
            if cav is None:
                continue
            line = _cavity_line(iss, cav, v, ctx)
            if line is not None:
                out.append(line)
                done.add(k)
    pts = []
    for (net, _lid), runs in board.traces.items():
        if net in v.nets:
            for tr in runs:
                for seg in tr.segments:
                    pts.append((seg.a.x, seg.a.y))
                    pts.append((seg.b.x, seg.b.y))
    if not pts:
        out.sort(key=lambda b: -b.peak_v)
        return out[:5]
    arr = np.array(pts)
    for k, iss in enumerate(returns):
        if k in done:
            continue
        rise, swing = (ctx.agg_edge if ctx is not None else {}).get(iss.xnet,
                                                                   (s.rise_s / 0.8, s.v_io))
        di_dt = (swing / 50.0) / rise
        d = float(np.min(np.hypot(arr[:, 0] - iss.x, arr[:, 1] - iss.y)))
        if d > RETURN_REACH_MM:
            continue
        detour = max(iss.length_mm, 1.0)
        vb = DETOUR_H_PER_MM * detour * di_dt
        out.append(BudgetLine("return path", iss.xnet,
                              f"{iss.kind} at ({iss.x:.1f}, {iss.y:.1f}), {d:.1f} mm from the "
                              f"victim; {vb * 1e3:.3g} mV across the detour (detour "
                              "estimate)",
                              vb * min(filt, 1.0), 0.0, estimate=True,
                              in_total=s.return_in_total))
    out.sort(key=lambda b: -b.peak_v)
    return out[:5]
