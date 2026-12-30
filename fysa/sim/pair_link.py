"""USB, LVDS and MIPI links against the limits that suit each
(:mod:`fysa.pair_links` finds them).

Each pair is solved once as bare interconnect from one end to the other,
through its series parts, with the capacitance of what hangs on it (an ESD part)
where that is known, and read at each speed the link has:

* **loss**, **return loss**, **impedance** and **skew in the pair** against the
  interface's profile (:mod:`fysa.profiles`). A USB 3 link's loss is held to a
  host's or device's share when one end is a connector, and to the whole channel
  when both ends are on the board;
* **skew to the clock** of each LVDS and MIPI data pair;
* the **eye** of USB 2.0, LVDS and MIPI, driven and loaded with the interface's
  impedance: USB 2.0 at a connector against the receive eye mask, the others
  against the profile's guide;
* **termination** of LVDS: a resistor across the pair, its value and how far from
  the receiver it is;
* **AC coupling** of USB 3, and the capacitance of the **ESD protection** of USB.

A pair through a common-mode choke, or through a protection part, is solved on
each side of it and the two added up: the inside of the part is left out.

It is guidance, not compliance. ``docs/validation.md`` lists the source of each
limit.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from fysa import profiles as prof
from fysa.pair_links import (
    CLOCK,
    DATA,
    INSIDE,
    LVDS,
    MIPI,
    ON_BOARD,
    PAGES,
    PORT,
    USB2,
    USB3,
    WHOLE,
    Hop,
    Link,
    PairRoute,
    Page,
    Step,
    recognise,
)
from fysa.profiles import FAIL, INFO, PASS, WARN
from fysa.sim.pcie import LinkCheck
from fysa.sim.settings import SimSettings

log = logging.getLogger(__name__)

#: Whole channel's loss, dB at Nyquist, by USB 3 step (USB-IF, "USB 3.1 Channel
#: Loss Budgets", rev 1.0). The profile has a host's or device's share.
USB3_WHOLE_DB = {1: 20.0, 2: 23.0}
#: AC coupling of USB 3: the sending side, and the optional receiving side of a
#: Type-C port (TI TUSB1002A datasheet).
USB3_CAPS_F = ((75e-9, 265e-9), (297e-9, 363e-9))
#: ESD protection per line, farad: USB 2.0 (TI's table of suggested parts), then
#: USB 3 Gen 1 and Gen 2 (TI SLVA793A).
ESD_F = {USB2: {1: 4e-12}, USB3: {1: 0.5e-12, 2: 0.3e-12}}
#: A board's part of the clock to data skew, unit intervals: MIPI D-PHY from AMD
#: UG863; LVDS is FYSA's guide until the receiver's own figure is typed in.
CLOCK_SKEW_UI = {MIPI: 0.075, LVDS: 0.1}
#: LVDS termination: its range, and its distance from the receiver, mm (TI
#: DS90LV048A datasheet: under 10 mm, 12 mm at most).
TERM_OHM = (90.0, 110.0)
TERM_MM = (10.0, 12.0)

ABOUT = "Guidance, not compliance: the board's copper only, with no crosstalk, cable or far board."
KIND_ABOUT = {
    USB2: "The eye is the board's part alone, sent at 400 mV with 500 ps edges.",
    USB3: "The receiver's equaliser decides much of the result, so no eye is judged.",
    LVDS: "LVDS has no skew budget of its own: type in the receiver's.",
    MIPI: "High-speed mode only. The low-power levels are not checked."}


@dataclass
class PairSolve:
    pair: PairRoute
    pins: tuple[str, str]
    length_mm: float
    skew_s: float
    delay_s: float
    zdiff: tuple[float, float] | None
    freqs: np.ndarray
    il_db: np.ndarray
    rl_db: np.ndarray
    #: Differential transmission, as a complex number, less its delay.
    sdd21: np.ndarray
    vias: int
    stub_mm: float
    stub_hz: float | None
    #: Capacitance put on each line for the extra parts, by part.
    extra_f: dict[str, float]
    #: Extra parts whose capacitance is not known.
    unknown: list[str]
    #: Times its return path crosses a gap in a plane.
    gaps: int
    #: Resistor across the pair -> mm to each end.
    term_mm: dict[str, tuple[float, float]]

    def at(self, values: np.ndarray, hz: float) -> float:
        return float(np.interp(math.log(hz), np.log(self.freqs), values))


@dataclass
class PairEye:
    """One pair's eye at one step. Volts are Vp - Vn at the receiver."""
    wave: np.ndarray
    spu: int
    metrics: Any
    mask: Any
    swing_v: float


@dataclass
class StepResult:
    step: Step
    allowed_db: float | None
    allowed_from: str
    verdict: str
    checks: list[LinkCheck]
    eyes: dict[str, PairEye] = field(default_factory=dict)

    @property
    def limited_by(self) -> str:
        """The worst check, in words."""
        for status in (FAIL, WARN):
            bad = [c for c in self.checks if c.status == status]
            if bad:
                c = min(bad, key=lambda c: math.inf if c.margin is None else c.margin)
                return f"{c.name}{f' of {c.where}' if c.where else ''}: {c.value} ({c.limit})"
        return ""


@dataclass
class PairLinkResult:
    link: Link
    pairs: list[PairSolve]
    steps: list[StepResult]
    notes: list[str] = field(default_factory=list)

    @property
    def highest(self) -> StepResult | None:
        best = None
        for g in self.steps:
            if g.verdict == FAIL:
                break
            best = g
        return best

    @property
    def next_limit(self) -> str:
        """What stops the step above the highest one, in words."""
        g = next((g for g in self.steps if g.verdict == FAIL), None)
        return f"{g.step.label}: {g.limited_by}" if g is not None else ""

    @property
    def shown(self) -> StepResult:
        """The step the verdict is at: the wanted one, else the highest, else
        the first."""
        want = self.link.setup.want
        return next((g for g in self.steps if g.step.number == want), None) or \
            self.highest or self.steps[0]

    @property
    def verdict(self) -> str:
        return self.shown.verdict

    def pair_verdict(self, p: PairRoute) -> str:
        got = [c.status for c in self.shown.checks if c.where == p.name]
        return next((s for s in (FAIL, WARN) if s in got), PASS)


@dataclass
class PairLinksResult:
    page: Page
    links: list[PairLinkResult]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return any(r.verdict != PASS for r in self.links)

    def net_verdicts(self) -> dict[str, str]:
        """Net -> the verdict of its own pair."""
        return {n: r.pair_verdict(p) for r in self.links for p in r.link.pairs
                for n in (*p.p_nets, *p.n_nets)}


def highest_text(r: PairLinkResult) -> str:
    h = r.highest
    if h is None:
        return f"none: {r.steps[0].step.label} fails"
    return h.step.label + (", with warnings" if h.verdict == WARN else "")


def parts_text(p: PairRoute) -> str:
    """What is on the pair between its ends."""
    from fysa.sim.fmt import eng
    caps = [f"{d} {eng(v, 'F') if v else '(value not read)'}" for d, v in p.caps]
    res = [f"{d} {f'{v:g} Ω' if v is not None else '(value not read)'} across"
           for d, v in p.across]
    return ", ".join([*caps, *p.others, *p.extras, *res]) or "-"


# --- one pair --------------------------------------------------------------------------

def _pin_node(board, g, part: str, nets: Sequence[str]) -> str | None:
    """The node of *part*'s pin on one of *nets*."""
    for c in board.components:
        if c.designator == part:
            for p in c.pins:
                if p.net in nets and (part, p.designator) in g.pins:
                    return g.pins[part, p.designator]
    return None


def _extra_caps(board, pair: PairRoute, link: Link, models, s: SimSettings
                ) -> tuple[dict[str, float], list[str]]:
    """What each extra part puts on a line: as typed for the link, else from
    its simulation model. The second list has no figure."""
    known: dict[str, float] = {}
    nets = {*pair.p_nets, *pair.n_nets}
    comps = {c.designator: c for c in board.components}
    for d in pair.extras:
        if link.setup.extra_f is not None:
            known[d] = link.setup.extra_f
            continue
        for p in comps[d].pins:
            if p.net in nets:
                m = models.pin_model(d, p.designator, "receiver", s)
                if m.c_f is not None and not m.source.startswith("default"):
                    known[d] = m.c_f
                    break
    return known, [d for d in pair.extras if d not in known]


def _solve_hop(board, xnets, h: Hop, s: SimSettings, freqs: np.ndarray, z_ref: float,
               caps: dict[str, float], across: Sequence[str], curves):
    """``(delays, mean length, S mixed-mode, zdiffs, vias, stubs, resistor
    distances)`` of one hop, or ``None`` when its copper does not join its ends."""
    from fysa.sim.channel import pair_sections, pair_stretches
    from fysa.sim.circuit import GROUND
    from fysa.sim.ddr import _length_adj, _series_links, _shortest
    from fysa.sim.netcircuit import build_net_circuit
    from fysa.sim.netgraph import ViaOptions, build_graph
    from fysa.sim.netparams import single_to_mixed, z_to_s
    from fysa.sim.si import path_delays, via_stubs
    delays, lengths, vias, stubs = [], [], 0, []
    ports: dict[tuple[int, int], str] = {}
    term: dict[str, list[tuple[float, float]]] = {}
    for leg, nets in enumerate((h.p_nets, h.n_nets)):
        g = build_graph(board, nets, via_options=ViaOptions.from_settings(s), pads=s.pads,
                        sides=s.side_copper)
        start, end = _pin_node(board, g, h.a, nets), _pin_node(board, g, h.b, nets)
        if start is None or end is None:
            return None
        joined = _series_links(board, xnets.of(nets[0]), g) if h.whole else []
        d = path_delays(board, g, start, joined).get(end)
        if d is None:
            return None
        adj = _length_adj(g)
        near, far = _shortest(adj, start, joined), _shortest(adj, end, joined)
        for r in across:
            node = _pin_node(board, g, r, nets)
            if node is not None and node in near:
                term.setdefault(r, []).append((near[node], far[node]))
        delays.append(d)
        lengths.append(near[end])
        vias = max(vias, len(g.vias))
        stubs += via_stubs(g, s, 10e-12)
        ports[0, leg], ports[1, leg] = start, end
    stretches = [x for p, n in h.segments for x in pair_stretches(board, p, n, curves)]
    names = [ports[k] for k in ((0, 0), (0, 1), (1, 0), (1, 1))]
    nc = build_net_circuit(board, h.nets, stretches=stretches, settings=s, depth=0,
                           include_pins=False, port_nodes=names, leave_out=across)
    for part, farad in caps.items():
        for nets in (h.p_nets, h.n_nets):
            node = _pin_node(board, nc.graph, part, nets)
            if node is not None:
                nc.circuit.add_c(node, GROUND, farad)
    z = nc.circuit.port_impedance(freqs, [(n, GROUND) for n in names])
    mm = single_to_mixed(z_to_s(z, z_ref), [(0, 1), (2, 3)])
    z_sections = [x.zdiff for x in pair_sections(board, stretches)]
    return delays, sum(lengths) / 2, mm, z_sections, vias, stubs, len(nc.graph.gaps), {
        r: (max(a for a, _b in v), max(b for _a, b in v)) for r, v in term.items()}


def solve_pair(board, xnets, pair: PairRoute, link: Link, models, s: SimSettings,
               curves=None) -> PairSolve | None:
    """*pair* from one end to the other, or ``None`` when its copper does not
    join them."""
    steps = link.steps
    z_ref = steps[0].profile.z_ohm / 2
    freqs = np.union1d(np.geomspace(1e6, 20e9, 220), [g.nyquist_hz for g in steps])
    caps, unknown = _extra_caps(board, pair, link, models, s)
    delay = [0.0, 0.0]
    length, vias, gaps, z, stubs = 0.0, 0, 0, [], []
    h21 = np.ones(len(freqs), complex)
    rl: list[np.ndarray] = []
    term: dict[str, tuple[float, float]] = {}
    for k, h in enumerate(pair.hops):
        # A part between two hops is on both: its capacitance counts once.
        here = {d: v for d, v in caps.items() if k == 0 or d != h.a}
        got = _solve_hop(board, xnets, h, s, freqs, z_ref, here, [d for d, _v in pair.across],
                         curves)
        if got is None:
            return None
        d, mm_len, mm, zs, n, st, crossed, tm = got
        gaps += crossed
        delay = [delay[0] + d[0], delay[1] + d[1]]
        h21 = h21 * mm.sdd[:, 1, 0]
        if k == 0:
            rl.append(mm.sdd[:, 0, 0])
        if k == len(pair.hops) - 1:
            rl.append(mm.sdd[:, 1, 1])
        for r, (a, b) in term.items():
            term[r] = (a, b + mm_len)
        term.update({r: (a + length, b) for r, (a, b) in tm.items()})
        length += mm_len
        vias += n
        z += zs
        stubs += st

    def db(x: np.ndarray) -> np.ndarray:
        return -20 * np.log10(np.maximum(np.abs(x), 1e-12))
    mean = sum(delay) / 2
    worst = min(stubs, key=lambda v: v.f_res_hz, default=None)

    def pin(part: str, nets: Sequence[str]) -> str:
        c = next(c for c in board.components if c.designator == part)
        return f"{part}.{next(p.designator for p in c.pins if p.net in nets)}"
    return PairSolve(
        pair, (pin(pair.ends[0], pair.hops[0].p_nets), pin(pair.ends[1], pair.hops[-1].p_nets)),
        length, abs(delay[0] - delay[1]), mean, (min(z), max(z)) if z else None, freqs, db(h21),
        np.minimum(*(db(x) for x in rl)), h21 * np.exp(2j * np.pi * freqs * mean), vias,
        worst.stub_mm if worst else 0.0, worst.f_res_hz if worst else None, caps, unknown, gaps, term)


def pair_eye(r: PairSolve, step: Step, at_connector: bool) -> PairEye | None:
    """The eye the pair leaves of the interface's own swing and edge, between a
    matched driver and load. The USB 2.0 mask is for a connector, so it is used
    only there."""
    from fysa.sim import eye as eyemod
    from fysa.sim import waveform as wf
    p = step.profile
    if not p.tx_swing_v or not p.tx_rise_s:
        return None
    ui = 1 / step.rate_bps
    rise = min(p.tx_rise_s, 0.35 * ui)
    period, spu = ui * 256, 64
    stim = wf.bit(ui, rise, period)
    n = min(int(min(max(3 / rise, 2.5 * step.rate_bps), r.freqs[-1]) * period), 128 * spu - 1)
    f = stim.freqs(n)
    logf = np.log(np.maximum(f, r.freqs[0]))
    known = np.log(r.freqs)
    mag = np.interp(logf, known, np.abs(r.sdd21))
    # Its delay is out of it, so the phase left turns slowly and can be unwrapped.
    turn = np.interp(logf, known, np.unwrap(np.angle(r.sdd21))) * np.minimum(f / r.freqs[0], 1)
    swing = 2 * p.tx_swing_v
    c = stim.harmonics(n) * swing * mag * np.exp(1j * turn - 2j * np.pi * f * 2 * ui)
    _t, y = wf.synthesize(c, period, 256 * spu)
    pulse = y[: 64 * spu]
    bits = eyemod.prbs(7, 508)
    wave = eyemod.waveform_from_pulse(pulse, bits, spu, v_high=0.5, v_low=-0.5)
    try:
        met = eyemod.eye_metrics(wave, spu, bits=bits,
                                 max_delay_ui=eyemod.delay_search_ui(pulse, spu))
    except ValueError as e:
        log.debug("no eye for %s: %s", r.pair.name, e)
        return None
    mask = None
    if p.id == "usb2" and at_connector:
        from fysa.sim.eye_mask import PROFILE_MASKS, MaskChoice, judge_choice
        mask = judge_choice(eyemod.eye_diagram(wave, spu, max_traces=0),
                            MaskChoice(eye_mask=PROFILE_MASKS["usb2"],
                                       mask_point="rx_connector"), diff=True,
                            rate_bps=step.rate_bps, profile=p.id)
    return PairEye(wave, spu, met, mask, swing)


# --- judging ---------------------------------------------------------------------------

def allowance(link: Link, step: Step) -> tuple[float | None, str]:
    """``(dB, where it is from)`` for this board's part of the link."""
    if link.kind != USB3:
        return step.profile.max_il_db, "FYSA's guide"
    whole = USB3_WHOLE_DB[step.number]
    if link.setup.share is not None:
        return whole * link.setup.share, f"{link.setup.share:.0%} of the channel's {whole:g} dB"
    if link.board == WHOLE:
        return whole, "the whole channel"
    return step.profile.max_il_db, "a Type-C host's or device's part of the channel"


def _pair_checks(r: PairSolve, link: Link, step: Step, allowed: float | None, target,
                 eye: PairEye | None) -> list[LinkCheck]:
    p, where, hz = step.profile, r.pair.name, step.nyquist_hz
    out = []
    il, rl = r.at(r.il_db, hz), r.at(r.rl_db, hz)
    if allowed is not None:
        out.append(LinkCheck("Loss", where, f"{il:.2f} dB", f"at most {allowed:.3g} dB",
                             prof._upper(il, allowed), 1 - il / allowed))
    if p.min_rl_db is not None:
        out.append(LinkCheck("Return loss", where, f"{rl:.1f} dB", f"at least {p.min_rl_db:g} dB",
                             prof._lower(rl, p.min_rl_db), rl / p.min_rl_db - 1))
    if p.max_skew_s is not None:
        out.append(LinkCheck("Skew in the pair", where, f"{r.skew_s * 1e12:.2f} ps",
                             f"at most {p.max_skew_s * 1e12:g} ps",
                             prof._upper(r.skew_s, p.max_skew_s), 1 - r.skew_s / p.max_skew_s))
    if r.zdiff is not None:
        z, tol = (target.z_ohm, target.tol_pct) if target is not None else (p.z_ohm, p.tol_pct)
        ok = z * (1 - tol / 100) <= r.zdiff[0] and r.zdiff[1] <= z * (1 + tol / 100)
        out.append(LinkCheck("Impedance", where, f"{r.zdiff[0]:.0f} to {r.zdiff[1]:.0f} Ω",
                             f"{z:g} Ω ± {tol:g} %", PASS if ok else WARN))
    if link.kind in ESD_F and r.pair.extras:
        most = ESD_F[link.kind][step.number]
        limit = f"at most {most * 1e12:g} pF per line"
        if r.extra_f:
            total = sum(r.extra_f.values())
            out.append(LinkCheck("ESD protection", where, f"{', '.join(r.extra_f)}: "
                                 f"{total * 1e12:.3g} pF", limit,
                                 WARN if total > most else PASS, 1 - total / most))
        if r.unknown:
            out.append(LinkCheck("ESD protection", where, f"{', '.join(r.unknown)}: capacitance "
                                 "not known", limit, INFO))
    if link.kind != USB3:
        out += _eye_checks(eye, step, where)
    return out


def _eye_checks(eye: PairEye | None, step: Step, where: str) -> list[LinkCheck]:
    p = step.profile
    if eye is None or eye.metrics is None:
        return [LinkCheck("Eye", where, "closed", "open", FAIL)]
    if eye.mask is not None:
        m = eye.mask
        return [LinkCheck("Eye", where, f"margin {m.margin_text}", f"clear of {m.mask.label}",
                          m.status if m.judged else INFO, m.margin_pct / 100)]
    out = []
    frac = eye.metrics.height_v / eye.swing_v
    if p.min_eye_height is not None:
        out.append(LinkCheck("Eye height", where, f"{frac:.0%} of the swing",
                             f"at least {p.min_eye_height:.0%}",
                             prof._lower(frac, p.min_eye_height), frac / p.min_eye_height - 1))
    if p.min_eye_width_ui is not None:
        w = eye.metrics.width_ui
        out.append(LinkCheck("Eye width", where, f"{w:.2f} UI", f"at least {p.min_eye_width_ui:g} UI",
                             prof._lower(w, p.min_eye_width_ui), w / p.min_eye_width_ui - 1))
    return out


def _clock_checks(link: Link, solved: list[PairSolve], step: Step) -> list[LinkCheck]:
    """Each data pair's delay against the clock pair's."""
    data = [r for r in solved if r.pair.role.kind == DATA]
    clock = next((r for r in solved if r.pair.role.kind == CLOCK), None)
    name = "Skew to the clock"
    if link.clock is None:
        return [LinkCheck(name, "", "no clock pair found by name", "not judged", INFO)]
    if clock is None:
        return []
    ui = CLOCK_SKEW_UI[link.kind]
    own = link.setup.skew_s
    limit = own if own is not None else ui / step.rate_bps
    source = "the receiver's" if own is not None else f"{ui:g} UI"
    out = []
    for r in data:
        d = r.delay_s - clock.delay_s
        status = prof._upper(abs(d), limit)
        if own is None and link.kind == LVDS and status == FAIL:
            status = WARN               # FYSA's own guide
        out.append(LinkCheck(name, r.pair.name, f"{d * 1e12:+.1f} ps",
                             f"within ± {limit * 1e12:.3g} ps, {source}", status,
                             1 - abs(d) / limit))
    return out


def _termination(link: Link, r: PairSolve) -> list[LinkCheck]:
    name, where = "Termination", r.pair.name
    lo, hi = TERM_OHM
    want = f"one resistor of {lo:g} to {hi:g} Ω at the receiver"
    found = r.pair.across
    if not found:
        if link.setup.termination == INSIDE:
            return [LinkCheck(name, where, "inside the receiver", want, PASS)]
        if link.setup.termination == ON_BOARD:
            return [LinkCheck(name, where, "none on this board", want, FAIL)]
        if link.connector:
            return [LinkCheck(name, where, "none on this board", "check the far board and the "
                              "receiver", INFO)]
        return [LinkCheck(name, where, "none on this board", "needed unless it is inside the "
                          "receiver: say so on Setup", WARN)]
    out = []
    if len(found) > 1 or link.setup.termination == INSIDE:
        out.append(LinkCheck(name, where, f"{', '.join(d for d, _v in found)}"
                             + (" and one inside the receiver"
                                if link.setup.termination == INSIDE else ""), want, FAIL))
    for d, ohm in found:
        if ohm is None:
            out.append(LinkCheck(name, where, f"{d}: value not read", want, WARN))
        else:
            out.append(LinkCheck(name, where, f"{d} {ohm:g} Ω", want,
                                 PASS if lo <= ohm <= hi else FAIL))
        if d in r.term_mm:
            mm = min(r.term_mm[d])
            near = r.pair.ends[0 if r.term_mm[d][0] <= r.term_mm[d][1] else 1]
            out.append(LinkCheck("Termination distance", where, f"{d}: {mm:.1f} mm from {near}",
                                 f"under {TERM_MM[0]:g} mm, {TERM_MM[1]:g} mm at most",
                                 PASS if mm < TERM_MM[0] else WARN if mm <= TERM_MM[1] else FAIL,
                                 1 - mm / TERM_MM[1]))
    return out


def _coupling(link: Link) -> list[LinkCheck]:
    """USB 3's AC coupling capacitors: on each sending pair."""
    out = []
    name = "AC coupling"
    sender, receiver = USB3_CAPS_F
    text = f"{sender[0] * 1e9:g} to {sender[1] * 1e9:g} nF in each leg"
    both = f"{text}; {receiver[0] * 1e9:g} to {receiver[1] * 1e9:g} nF at a receiver"
    lanes = sorted({p.role.lane for p in link.pairs})
    for lane in lanes:
        ways = [p for p in link.pairs if p.role.lane == lane]
        have = [p for p in ways if len(p.caps) >= 2]
        if link.board == WHOLE:
            out += [LinkCheck(name, p.name, "no capacitor in each leg", text, FAIL)
                    for p in ways if p not in have]
        elif not have:
            out.append(LinkCheck(name, f"Lane {lane}", "none in either direction",
                                 "on the pair this board sends on", WARN))
    for p in link.pairs:
        for d, v in p.caps:
            ok = v is not None and any(lo <= v <= hi for lo, hi in USB3_CAPS_F)
            if not ok:
                out.append(LinkCheck(name, p.name, f"{d}: value not read" if v is None
                                     else f"{d} {v * 1e9:g} nF", both, WARN))
    if not out:
        out.append(LinkCheck(name, "", ", ".join(sorted({f"{v * 1e9:g} nF" for p in link.pairs
                                                         for _d, v in p.caps if v})), both, PASS))
    return out


def judge(link: Link, solved: list[PairSolve], unsolved: Sequence[str], targets
          ) -> list[StepResult]:
    out = []
    for step in link.steps:
        allowed, source = allowance(link, step)
        checks = [LinkCheck("Route", u, "not joined from end to end", "joined", FAIL)
                  for u in unsolved]
        if link.kind == USB3:
            checks += _coupling(link)
        if link.kind in CLOCK_SKEW_UI:
            checks += _clock_checks(link, solved, step)
        eyes = {}
        for r in solved:
            eye = pair_eye(r, step, bool(link.connector)) if link.kind != USB3 else None
            if eye is not None:
                eyes[r.pair.name] = eye
            if link.kind == LVDS:
                checks += _termination(link, r)
            t = next((targets[n] for n in (*r.pair.p_nets, *r.pair.n_nets) if n in targets), None)
            checks += _pair_checks(r, link, step, allowed, t, eye)
        verdict = next((s for s in (FAIL, WARN) if any(c.status == s for c in checks)), PASS)
        out.append(StepResult(step, allowed, source, verdict, checks, eyes))
    return out


def _targets(board, project) -> dict[str, Any]:
    """The nets with a differential target the user set (not a profile's)."""
    from fysa.targets import net_targets
    try:
        return {n: t for n, t in net_targets(board, project).items() if t.diff and not t.profile}
    except Exception as e:  # noqa: BLE001 - targets are optional
        log.debug("No class targets: %s", e)
        return {}


def _notes(link: Link, solved: list[PairSolve]) -> list[str]:
    out = [KIND_ABOUT[link.kind]]
    if any(len(p.hops) > 1 for p in link.pairs):
        out.append("It goes through a filter or a protection part. The copper on each side of "
                   "it is counted; what is inside the part is not.")
    crossing = [f"{r.pair.name} ({r.gaps})" for r in solved if r.gaps]
    if crossing:
        out.append(f"Crosses a gap in its reference plane: {', '.join(crossing)}. That is in the "
                   "loss and the return loss.")
    unknown = sorted({d for r in solved for d in r.unknown})
    if unknown:
        out.append(f"The capacitance of {', '.join(unknown)} is not known, so it is not in the "
                   "loss, the return loss or the eye. Type it in on Setup.")
    if link.kind == USB3 and link.board == PORT and link.setup.share is None:
        out.append("One end is a connector, so the loss is held to a host's or device's part of "
                   "the channel, which includes the chip's package.")
    if link.kind in CLOCK_SKEW_UI:
        out.append("Skew is of this board's copper: packages and the far board add to it.")
    return out


def run_pair_links(page_id: str, board, project, xnets=None, *,
                   settings: SimSettings | None = None, only: str | None = None,
                   progress: Callable[[str], None] | None = None) -> PairLinksResult:
    """Every link of *page_id* (``usb``, ``lvds`` or ``mipi``) on *board*, or the
    one named *only*."""
    from fysa.sim.models import ModelSet
    page = PAGES[page_id]
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    say = progress or (lambda _m: None)
    if xnets is None:
        from fysa.xnets import build_extended_nets
        xnets = build_extended_nets(board)
    links, left = recognise(board, project, page, xnets)
    links = [k for k in links if only in (None, k.name)]
    if not links:
        return PairLinksResult(page, [], s, left)
    from fysa.solver2d.coupling_xsec import load_curves
    curves = load_curves(board.stackup, None)
    targets = _targets(board, project)
    models = ModelSet.from_dict(project.models if project else None)
    s = replace(s, losses=True)
    out = []
    total, done = sum(len(k.pairs) for k in links), 0
    for link in links:
        solved, unsolved, notes = [], [], list(link.notes)
        for p in link.pairs:
            done += 1
            say(f"{page.title}: pair {done} of {total} ({link.name}, {p.name})")
            try:
                r = solve_pair(board, xnets, p, link, models, s, curves)
            except Exception as e:  # noqa: BLE001 - one bad pair must not stop the rest
                log.exception("%s pair failed: %s %s", page.title, link.name, p.name)
                notes.append(f"{p.name}: {type(e).__name__}: {e}")
                r = None
            if r is None:
                unsolved.append(p.name)
            else:
                solved.append(r)
        out.append(PairLinkResult(link, solved, judge(link, solved, unsolved, targets),
                                  [*_notes(link, solved), *notes]))
    return PairLinksResult(page, out, s, left)


# --- JSON ------------------------------------------------------------------------------

def link_doc(r: PairLinkResult) -> dict[str, Any]:
    h = r.highest
    return {
        "name": r.link.name, "kind": r.link.kind, "ends": list(r.link.ends),
        "verdict": r.verdict, "judged_at": r.shown.step.label,
        "highest": h.step.label if h else None,
        "pairs": [{
            "name": p.pair.name, "role": p.pair.role.text, "nets": list(p.pair.nets),
            "pins": list(p.pins), "length_mm": p.length_mm, "delay_ps": p.delay_s * 1e12,
            "skew_ps": p.skew_s * 1e12, "zdiff_ohm": list(p.zdiff) if p.zdiff else None,
            "capacitors": [{"part": d, "farad": v} for d, v in p.pair.caps],
            "across": [{"part": d, "ohm": v} for d, v in p.pair.across],
            "extra_parts": list(p.pair.extras), "plane_gaps": p.gaps, "vias": p.vias,
            "longest_stub_mm": p.stub_mm,
            "loss_db": {g.step.label: p.at(p.il_db, g.step.nyquist_hz) for g in r.steps},
            "return_loss_db": {g.step.label: p.at(p.rl_db, g.step.nyquist_hz) for g in r.steps},
        } for p in r.pairs],
        "steps": [{
            "label": g.step.label, "bits_per_second": g.step.rate_bps, "verdict": g.verdict,
            "loss_allowed_db": g.allowed_db, "loss_allowed_from": g.allowed_from,
            "limited_by": g.limited_by,
            "eyes": {k: {"height_v": e.metrics.height_v, "width_ui": e.metrics.width_ui,
                         "mask": e.mask.to_json() if e.mask is not None else None}
                     for k, e in g.eyes.items() if e.metrics is not None},
            "checks": [vars(c) for c in g.checks]} for g in r.steps],
        "notes": list(r.notes)}


def result_doc(res: PairLinksResult) -> dict[str, Any]:
    return {"about": ABOUT, "links": [link_doc(r) for r in res.links],
            "skipped": list(res.skipped), "settings": res.settings.to_dict()}
