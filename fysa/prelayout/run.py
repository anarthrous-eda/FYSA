"""Running a topology: corners x sweep points, either engine, with results.

:func:`cases` expands the topology's corner setting (one corner, or all
three) and its sweeps (every combination) into runs; :func:`simulate` builds
and solves each and measures every receiver (:mod:`fysa.prelayout.metrics`).
Each run keeps its waveforms at every probe (each block pin, each IBIS die
pad), a pair's as ``Vp - Vn`` with its common mode beside it.

A supply rail block that feeds drivers adds its own result to an Accurate
run (:class:`fysa.prelayout.supply.RailMetrics`): supply droop and ground
bounce against its limit, the noise on quiet outputs that share it, and -
from a second run with ideal rails - how much later its outputs switch.
"""
from __future__ import annotations

import csv
import io
import itertools
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from fysa.prelayout.engine_linear import run_live
from fysa.prelayout.engine_nonlinear import run_accurate
from fysa.prelayout.metrics import Launch, ReceiverMetrics, check_input_limits, receiver_metrics
from fysa.prelayout.multiport import PdnResult
from fysa.prelayout.netlist import build
from fysa.prelayout.stimulus import bits_for, make_pattern, time_step
from fysa.prelayout.supply import RailMetrics, edge_delays, rail_metrics
from fysa.prelayout.topology import CORNER_LABELS, CORNERS, Topology, spec
from fysa.sim.circuit import GROUND
from fysa.sim.eye import EyeData, eye_diagram
from fysa.sim.eye_mask import MaskChoice, judge_choice
from fysa.solver2d.lines import LineParams

log = logging.getLogger(__name__)


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Case:
    corner: str
    values: tuple[tuple[str, float], ...] = ()

    @property
    def label(self) -> str:
        parts = [CORNER_LABELS.get(self.corner, self.corner).split(" (")[0]]
        parts += [f"{k}={_fmt(v)}" for k, v in self.values]
        return ", ".join(parts)


def _fmt(v: float) -> str:
    return f"{v:.4g}"


@dataclass
class Probe:
    """One probe's waveform: *v* (a pair: ``Vp - Vn``), and for a pair its
    legs and common mode."""
    label: str
    v: np.ndarray
    diff: bool = False
    vp: np.ndarray | None = None
    vn: np.ndarray | None = None

    @property
    def vcm(self) -> np.ndarray | None:
        if self.vp is None or self.vn is None:
            return None
        return 0.5 * (self.vp + self.vn)


@dataclass
class CaseResult:
    case: Case
    t: np.ndarray = field(default_factory=lambda: np.zeros(0))
    probes: dict[str, Probe] = field(default_factory=dict)
    metrics: list[ReceiverMetrics] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    spu: int = 0
    ui_s: float = 0.0
    error: str | None = None
    elapsed_s: float = 0.0
    lines: dict[str, str] = field(default_factory=dict)
    line_delays_s: dict[str, float] = field(default_factory=dict)
    line_sections: dict[str, LineParams] = field(default_factory=dict)
    #: supply rail blocks' noise (Accurate engine)
    rails: list[RailMetrics] = field(default_factory=list)
    pdn_summaries: dict[str, str] = field(default_factory=dict)
    pdns: dict[str, PdnResult] = field(default_factory=dict)
    ideal_probes: dict[str, Probe] = field(default_factory=dict)
    ideal_metrics: dict[str, ReceiverMetrics] = field(default_factory=dict)

    @property
    def passed(self) -> bool | None:
        vals = [m.passed for m in (*self.metrics, *self.rails) if m.passed is not None]
        if self.error:
            return False
        return all(vals) if vals else None


@dataclass
class RunResult:
    name: str
    engine: str
    kind: str                      # stimulus kind
    cases: list[CaseResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    #: the eye mask the receivers' eyes were last held to
    mask_choice: MaskChoice = field(default_factory=MaskChoice)
    # An unswept original board is a fixed control for every edit at its corner.
    original_board: bool = False
    #: board nets by block and pin (:meth:`Topology.net_names`)
    nets: dict[str, str] = field(default_factory=dict)

    def net_of(self, ref: str) -> str:
        """The board net of a block or probe (``"U2_3.die"`` has its block's), or ""."""
        return self.nets.get(ref) or self.nets.get(ref.partition(".")[0], "")

    def rows(self) -> list[dict]:
        """One row per case and receiver, for the results table and CSV."""
        out = []
        for cr in self.cases:
            if cr.error:
                out.append({"Case": cr.case.label, "Receiver": "", "Result": "error",
                            "Notes": cr.error})
                continue
            for m in cr.metrics:
                verdict = {True: "pass", False: "FAIL", None: "-"}[m.passed]
                limits = {}
                if m.vin_min_v is not None:
                    limits["VIN min V"] = f"{m.vin_min_v:g}"
                    limits["Longest below min ps"] = _excursion_ps(m.below_min_s)
                if m.vin_max_v is not None:
                    limits["VIN max V"] = f"{m.vin_max_v:g}"
                    limits["Longest above max ps"] = _excursion_ps(m.above_max_s)
                if limits:
                    limits["Allowed per excursion ps"] = f"{m.vin_allow_s * 1e12:g}"
                mask, notes = {}, list(m.notes)
                if m.mask is not None:
                    mask = {"Eye mask": m.mask.margin_text}
                    if m.mask.judged:
                        mask |= {"Mask distance mV": _mv(m.mask.margin_v),
                                 "Mask distance UI": _num(m.mask.margin_ui, 3)}
                    notes.append(m.mask.verdict())
                out.append({
                    "Case": cr.case.label, "Receiver": m.block + (" (pair)" if m.diff else ""),
                    **({"Net": self.net_of(m.block)} if self.nets else {}),
                    "Result": verdict,
                    "Worst margin mV": _mv(m.worst_margin_v),
                    "High margin mV": _mv(m.high_margin_v),
                    "Low margin mV": _mv(m.low_margin_v),
                    "Eye height mV": _mv(m.eye_height_v),
                    "Eye width UI": _num(m.eye_width_ui, 3),
                    "High V": _num(m.high_level_v, 4), "Low V": _num(m.low_level_v, 4),
                    "Overshoot mV": _mv(m.overshoot_v), "Undershoot mV": _mv(m.undershoot_v),
                    "Max V": _num(m.v_max, 4), "Min V": _num(m.v_min, 4),
                    "Flight ps": _num(m.flight_s * 1e12, 4),
                    "Rise 20-80 ps": _num(m.rise_s * 1e12, 4),
                    "Vcm V": _num(m.vcm_v, 4),
                    "Noise p-p mV": _mv(m.noise_pp_v) if m.quiet else "",
                    **mask, **limits,
                    "Notes": "; ".join(notes),
                })
            shared = {rail: (pdn, i) for pdn in cr.pdns.values()
                      for i, rail in enumerate(pdn.rails)}
            for rail in cr.rails:
                row = _rail_row(cr.case.label, rail)
                if rail.block in shared:
                    pdn, k = shared[rail.block]
                    row.update(_pdn_row(pdn, k))
                out.append(row)
        return out

    def masks(self) -> list[tuple[CaseResult, ReceiverMetrics]]:
        """Every eye held to a mask."""
        return [(cr, m) for cr in self.cases for m in cr.metrics if m.mask is not None]

    def to_csv(self) -> str:
        rows = self.rows()
        if not rows:
            return ""
        keys = list(dict.fromkeys(k for r in rows for k in r))
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)
        return buf.getvalue()


def _pdn_row(pdn: PdnResult, k: int) -> dict:
    return {
        "PDN": pdn.group, "PDN port": str(pdn.ports[k]),
        "Reference point": pdn.references[k],
        "Switching IBIS driver": "No" if pdn.quiet[k] else "Yes",
        "Minimum VDD-VSS V": f"{np.min(pdn.supply_v[k]):.6g}",
        "Maximum VDD-VSS V": f"{np.max(pdn.supply_v[k]):.6g}",
        "Peak absolute port current mA": f"{np.max(abs(pdn.currents_a[k])) * 1e3:.5g}",
    }


def _rail_row(case: str, r: RailMetrics) -> dict:
    """A supply rail's row of the results table."""
    notes = []
    if r.overshoot_v > 0.5e-3 or r.undershoot_v > 0.5e-3:
        notes.append(f"supply rises {r.overshoot_v * 1e3:.1f} mV above its value, ground "
                     f"dips {r.undershoot_v * 1e3:.1f} mV below")
    quiet = ", ".join(f"{b} {v * 1e3:.1f}" for b, v in r.quiet_noise_v.items())
    delay = ", ".join(f"{b} {mean * 1e12:+.1f} (largest {worst * 1e12:+.1f})"
                      for b, (mean, worst) in r.edge_delay_s.items())
    return {
        "Case": case, "Receiver": f"{r.block} (supply rail)",
        "Result": {True: "pass", False: "FAIL", None: "-"}[r.passed],
        "Supply droop mV": f"{r.droop_v * 1e3:.1f}",
        "Ground bounce mV": f"{r.bounce_v * 1e3:.1f}",
        "Rail noise mV": f"{r.worst_v * 1e3:.1f}",
        "Rail limit mV": f"{r.limit_v * 1e3:g}" if r.limit_v > 0 else "",
        "Quiet output noise p-p mV": quiet,
        "Edge delay vs ideal rails ps": delay,
        "Notes": "; ".join(notes + r.notes),
    }


def _excursion_ps(seconds: float) -> str:
    return "continuous" if math.isinf(seconds) else _num(seconds * 1e12, 5)


def _mv(x: float) -> str:
    return "" if not np.isfinite(x) else f"{x * 1e3:.1f}"


def _num(x: float, sig: int) -> str:
    return "" if not np.isfinite(x) else f"{x:.{sig}g}"


def cases(topo: Topology, corner: str | None = None) -> list[Case]:
    """Every run *topo* asks for (capped by its ``max_runs`` setting)."""
    c = corner or str(topo.setting("corner"))
    corners = list(CORNERS) if c == "all" else [c if c in CORNERS else "typ"]
    sweeps = [s for s in topo.sweeps if s.values]
    combos = list(itertools.product(*[[(s.target, v) for v in s.values] for s in sweeps])) \
        if sweeps else [()]
    out = [Case(cn, tuple(combo)) for combo in combos for cn in corners]
    cap = int(topo.setting("max_runs") or 200)
    return out[:cap]


def apply_case(topo: Topology, case: Case) -> Topology:
    t = topo.copy()
    for target, value in case.values:
        bid, key = target.split(".", 1)
        b = t.block(bid)
        p = spec(b.type, key)
        b.params[key] = int(round(value)) if p.kind == "int" else float(value)
    return t


def simulate(topo: Topology, *, engine: str | None = None, corner: str | None = None,
             progress: Callable[[str, float], None] | None = None,
             cancel: Callable[[], bool] | None = None) -> RunResult:
    """Run every case of *topo* (see the module docstring)."""
    eng = engine or str(topo.setting("engine"))
    t0 = time.perf_counter()
    res = RunResult(topo.name, eng, str(topo.stimulus().get("kind", "prbs")),
                    nets=topo.net_names())
    problems = topo.problems()
    if problems:
        raise ValueError("\n".join(problems))
    all_cases = cases(topo, corner)
    total = len(all_cases)
    wanted = math.prod(len(s.values) for s in topo.sweeps if s.values) * \
        (len(CORNERS) if (corner or topo.setting("corner")) == "all" else 1)
    if total < wanted:
        res.notes.append(f"only the first {total} of {wanted} runs (the max runs setting)")
    for i, case in enumerate(all_cases):
        if cancel is not None and cancel():
            raise Cancelled()
        if progress is not None:
            progress(f"{case.label} ({i + 1} of {total})", i / max(total, 1))

        def sub(frac: float, i=i) -> None:
            if progress is not None:
                progress("", (i + frac) / max(total, 1))
            if cancel is not None and cancel():
                raise Cancelled()
        cr = run_case(apply_case(topo, case), case, eng, sub)
        res.cases.append(cr)
        for n in cr.notes:
            if n not in res.notes:
                res.notes.append(n)
    judge_masks(res, topo)
    res.elapsed_s = time.perf_counter() - t0
    if progress is not None:
        progress("done", 1.0)
    return res


def eye_of(res: RunResult, cr: CaseResult, probe: str, max_traces: int = 0) -> EyeData | None:
    """The eye at *probe* in run *cr* (``None``: no data pattern or waveform).
    Raises ``ValueError`` where the waveform is too short for one."""
    pr = cr.probes.get(probe)
    if res.kind == "step" or pr is None or cr.error or cr.spu < 2:
        return None
    live = res.engine == "live"
    # Live gives one period of the settled pattern; Accurate starts from rest.
    skip = 0 if live else min(16, len(pr.v) // cr.spu // 4)
    return eye_diagram(pr.v, cr.spu, skip_ui=skip, ui_span=2, max_traces=max_traces,
                       periodic=live)


def judge_masks(res: RunResult, topo: Topology) -> None:
    """Hold every receiver's eye to *topo*'s mask (again, when the mask changes,
    without a new run)."""
    choice = res.mask_choice = MaskChoice.from_dict(topo.setting("eye_mask"))
    for cr in res.cases:
        for m in cr.metrics:
            m.mask = None
            if choice.mask() is None or m.quiet or not m.probe or cr.ui_s <= 0:
                continue
            try:
                eye = eye_of(res, cr, m.probe)
            except ValueError as e:
                log.debug("no eye to hold to a mask: %s", e)
                continue
            if eye is not None:
                m.mask = judge_choice(eye, choice, diff=m.diff, rate_bps=1.0 / cr.ui_s,
                                      model_units=m.model_units)


CLAMP_WARN_A = 2e-3


def step_impulse(net, probe: tuple[str, str | None], pattern, dt: float,
                 blocks: set[str]) -> np.ndarray:
    """The impulse response at *probe* (a pair: P - N) from the drivers in
    *blocks*, per sample: the difference of its response to one rising edge
    of theirs (Live engine, every other driver held low), from the edge on."""
    from fysa.prelayout.stimulus import Pattern
    ui = max(2e-9, 3.0 * net.delay_total_s + 8 * net.edge_min_s, 32 * pattern.ui_s)
    n_ui = int(round(ui / dt))
    step = Pattern("step", np.array([0, 1, 1, 0], dtype=np.int8), n_ui * dt)
    _t, v, _notes = run_live(net, step, dt, switching=blocks)
    a, b = probe
    w = v[a] - (v[b] if b is not None else 0.0)
    return np.diff(w[n_ui - 1:3 * n_ui])


def _driver_blocks(net, data: str) -> list[str]:
    out = [d.block for d in net.devices if d.driving and d.data == data]
    out += [s.block for s in net.sources if s.kind == "pattern" and s.data == data]
    return list(dict.fromkeys(out))


def _run_ami(cr: CaseResult, net, r, pattern, dt: float, spu: int, engine: str,
             skip: int, pad_metrics) -> None:
    """IBIS-AMI for one receiver: its own model and / or the transmitter's
    (:func:`fysa.prelayout.ami.run_chain`). Adds the probe ``BLOCK.ami`` and
    a metrics row. With a receiver model the signal is in the model's own
    units and offset, so it is judged about its own mid level; with only a
    transmitter model it is the pad signal and keeps the pad's thresholds."""
    from fysa.prelayout.ami import AmiError, run_chain
    from fysa.prelayout.stimulus import bits_for
    tx_ref = net.tx_ami[0] if net.tx_ami else None
    if len(net.tx_ami) > 1:
        cr.notes.append(f"IBIS-AMI: {len(net.tx_ami)} transmitters with models; "
                        f"{net.tx_ami[0].block}'s runs")
    probe = cr.probes[r.probe]
    try:
        main = set(_driver_blocks(net, "main"))
        h = step_impulse(net, net.probes[r.probe], pattern, dt, main)
        aggs = [(step_impulse(net, net.probes[r.probe], pattern, dt, {blk}),
                 bits_for(pattern, "other", net.variants.get(blk, 0)))
                for blk in _driver_blocks(net, "other")]
        res = run_chain(
            (tx_ref.lib, tx_ref.ami, tx_ref.overrides) if tx_ref else None,
            (r.ami_lib, r.ami_file, r.ami_overrides) if r.ami_lib is not None else None,
            pad_wave=probe.v, h_through=h, aggressors=aggs, bits=bits_for(pattern, "main"),
            dt=dt, ui=pattern.ui_s, spu=spu, periodic=engine != "accurate")
    except (AmiError, OSError, ValueError) as e:
        cr.notes.append(f"{r.block}: IBIS-AMI not run: {e}")
        return
    label = f"{r.block}.ami"
    cr.probes[label] = Probe(label, res.wave)
    if res.rx:
        mid = float(0.5 * (np.percentile(res.wave, 99) + np.percentile(res.wave, 1)))
        vinh = vinl = mid
        how = f"judged about its own mid level {mid:.3g} V"
    else:
        vinh, vinl = pad_metrics.vinh, pad_metrics.vinl
        how = "judged against the receiver's thresholds"
    m = receiver_metrics(f"{r.block} (AMI)", r.diff, cr.t, res.wave, kind=pattern.kind,
                         spu=spu, ui=pattern.ui_s, vinh=vinh, vinl=vinl, drv=None,
                         skip_ui=skip)
    m.probe = label
    m.model_units = bool(res.rx)
    names = [x for x in ((tx_ref.lib.name if tx_ref else None),
                         (r.ami_lib.name if r.ami_lib is not None else None)) if x]
    m.notes.append(f"after {' and '.join(names)} ({res.mode}); {how}")
    if aggs:
        m.notes.append(f"{len(aggs)} aggressor(s) in AMI_Init")
    cr.metrics.append(m)
    cr.notes.append(f"{r.block}: IBIS-AMI {' and '.join(names)} run ({res.mode}); "
                    f"parameters {res.params_in}"
                    + (f"; model says: {res.message}" if res.message else ""))
    cr.notes += [f"{r.block}: {n}" for n in res.notes]


def _clamp_warnings(net, v: dict[str, np.ndarray]) -> list[str]:
    """Pads where a Live waveform goes where the clamps would conduct: the
    linear model doesn't clip there, so it overstates the overshoot."""
    hit: dict[str, float] = {}
    for d in net.devices:
        w = v.get(d.node)
        if w is None:
            continue
        lo, hi = float(np.min(w)), float(np.max(w))
        i, _ = d.buffer.current(np.array([lo, hi]))
        if float(np.max(np.abs(i))) > CLAMP_WARN_A:
            hit[d.block] = max(hit.get(d.block, 0.0), float(np.max(np.abs(i))))
    if not hit:
        return []
    return [f"Live: the clamps of {', '.join(sorted(hit))} would conduct (up to "
            f"{max(hit.values()) * 1e3:.0f} mA); the linear model doesn't clip, so "
            "overshoot and ringing are overstated - run Accurate"]


def _joined(net) -> Callable[[str], str]:
    """Which signal a node is on: what lines and series parts join. Coupling
    joins nothing."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    # A supply joins nothing either.
    fixed = {s.name for s in net.sources if s.kind == "dc" or s.data.startswith("quiet")}
    held = {GROUND} | {n for s in net.circuit.sources if s.name in fixed for n in (s.a, s.b)}
    lines = set(net.conductors)
    ends = [*net.conductors, *((b.a, b.b) for b in net.circuit.branches)]
    for block in net.circuit.blocks:                  # S-parameter data: taken as one signal
        half = len(block.nodes) // 2
        if not lines.issuperset(zip(block.nodes, block.nodes[half:], strict=False)):
            ends += [(block.nodes[0], n) for n in block.nodes[1:]]
    for a, b in ends:
        if a not in held and b not in held:
            parent[find(a)] = find(b)
    return find


def _launch(net, probes: dict[str, Probe], pattern, engine: str,
            receiver: str | None = None) -> Launch | None:
    """What flight times are measured from: the first driver that plays the
    pattern, or else the first that switches at all. With *receiver* (a probe),
    one on that receiver's own signal if there is any."""
    found = []
    find = _joined(net) if receiver is not None else None
    signal = find(net.probes[receiver][0]) if find is not None else None
    for label in net.drivers:
        block = label.rsplit(".", 1)[0]
        el = next((e for e in (*net.sources, *net.devices)
                   if e.block == block and getattr(e, "kind", "pattern") == "pattern"
                   and not e.data.startswith("quiet")), None)
        if el is not None and label in probes:
            other = find is not None and find(net.probes[label][0]) != signal
            found.append((other, el.data != "main", len(found), label, block, el))
    if not found:
        return None
    *_, label, block, el = min(found, key=lambda x: x[:3])
    # A pair's P leg says which way the pair switches.
    legs = [e for e in (*net.sources, *net.devices) if e.block == block]
    p = probes[label]
    invert = legs[0].polarity < 0
    bits = bits_for(pattern, el.data, el.variant)
    # A pair is timed at its zero crossing; a single line a quarter of the
    # way into each edge, the middle of the wave sent into a matched line
    # (half way can sit on the plateau before the reflection returns).
    rise = fall = 0.0
    if not p.diff:
        lo, hi = float(np.min(p.v)), float(np.max(p.v))
        rise, fall = lo + 0.25 * (hi - lo), hi - 0.25 * (hi - lo)
    return Launch(p.v, rise, fall, 1 - bits if invert else bits, legs[0].delay_s,
                  periodic=engine != "accurate")


def _rail_results(cr: CaseResult, topo: Topology, case: Case, net, pattern, dt: float,
                  v: dict[str, np.ndarray], engine: str, sub) -> None:
    """The supply rail blocks' results of one run (see the module
    docstring); a note instead for the Live engine, whose rails are ideal."""
    names = ", ".join(r.block for r in net.rails)
    if engine != "accurate":
        cr.notes.append(f"Live: the buffers on {names} keep ideal rails, so there is no "
                        "supply noise - run Accurate for supply droop and ground bounce")
        return
    cr.pdns = {key: pdn.result(v, net.probes, dt) for key, pdn in net.pdns.items()}
    shared = {rail: (pdn, i) for pdn in cr.pdns.values() for i, rail in enumerate(pdn.rails)}
    ideal = None
    if any(r.compare_ideal for r in net.rails):
        ideal = run_accurate(build(topo, case.corner, ideal_rails=True), pattern, dt,
                             progress=sub)[1]
        if net.pdns:
            cr.ideal_probes = _waveforms(net.probes, ideal)
    for rail in net.rails:
        m = rail_metrics(rail, v)
        if rail.block in shared:
            pdn, k = shared[rail.block]
            tag = "quiet" if pdn.quiet[k] else "switching"
            m.notes.append(f"{pdn.group} port {pdn.ports[k]} ({tag}). "
                           f"Minimum VDD-VSS {np.min(pdn.supply_v[k]):.6g} V. "
                           f"Peak |I| {np.max(abs(pdn.currents_a[k])) * 1e3:.4g} mA.")
        for bid in rail.drivers:
            b = topo.block(bid)
            a, n = net.probes[f"{bid}.out"]
            quiet = not b.p("enabled") or str(b.p("data")).startswith("quiet")
            w = v[a] - (v[n] if n is not None else 0.0)
            if quiet:
                m.quiet_noise_v[bid] = float(np.ptp(w))
            elif ideal is not None and rail.compare_ideal:
                d = edge_delays(cr.t, w, ideal[a] - (ideal[n] if n is not None else 0.0))
                if d is not None:
                    m.edge_delay_s[bid] = d
        if m.passed is False:
            cr.notes.append(f"{rail.block}: {case.label}, rail noise {m.worst_v * 1e3:.1f} mV "
                            f"exceeds the {m.limit_v * 1e3:g} mV limit")
        cr.rails.append(m)


def _waveforms(probes, values) -> dict[str, Probe]:
    out = {}
    for label, (a, b) in probes.items():
        if b is None:
            out[label] = Probe(label, values[a])
        else:
            out[label] = Probe(label, values[a] - values[b], True, values[a], values[b])
    return out


def run_case(topo: Topology, case: Case, engine: str,
             sub: Callable[[float], None] | None = None) -> CaseResult:
    cr = CaseResult(case)
    t0 = time.perf_counter()
    try:
        net = build(topo, case.corner)
        cr.lines = dict(net.line_summaries)
        cr.line_delays_s = dict(net.line_delays_s)
        cr.line_sections = dict(net.line_sections)
        cr.pdn_summaries = net.pdn_summaries
        stim = topo.stimulus()
        pattern = make_pattern(stim, delay_s=net.delay_total_s, edge_s=net.edge_min_s)
        dt, spu, notes = time_step(pattern, net.edge_min_s,
                                   per_edge=int(topo.setting("samples_per_edge") or 12),
                                   max_samples=int(topo.setting("max_samples") or 131072),
                                   crosstalk=net.crosstalk)
        cr.notes += notes + net.notes
        if engine == "accurate":
            t, v, notes = run_accurate(net, pattern, dt, progress=sub)
        else:
            t, v, notes = run_live(net, pattern, dt)
        cr.notes += notes
        if engine != "accurate":
            cr.notes += _clamp_warnings(net, v)
        cr.t, cr.spu, cr.ui_s = t, spu, pattern.ui_s
        cr.probes = _waveforms(net.probes, v)
        if net.rails:
            _rail_results(cr, topo, case, net, pattern, dt, v, engine, sub)
        skip = 0 if engine == "live" else int(math.ceil(net.delay_total_s / pattern.ui_s)) + 4
        for r in net.receivers:
            p = cr.probes[r.probe]
            drv = _launch(net, cr.probes, pattern, engine, r.probe)
            if r.diff:
                vth = r.vth_diff or 0.1
                vinh, vinl = vth, -vth
            else:
                vinh = r.vinh if r.vinh is not None else 2.0
                vinl = r.vinl if r.vinl is not None else 0.8
            m = receiver_metrics(
                r.block, r.diff, t, p.v, kind=pattern.kind, spu=spu, ui=pattern.ui_s,
                vinh=vinh, vinl=vinl, drv=drv, skip_ui=skip, vcm=p.vcm)
            m.probe = r.probe
            if r.probe in cr.ideal_probes:
                ip = cr.ideal_probes[r.probe]
                ideal_drv = _launch(net, cr.ideal_probes, pattern, engine, r.probe)
                im = receiver_metrics(
                    r.block, r.diff, t, ip.v, kind=pattern.kind, spu=spu, ui=pattern.ui_s,
                    vinh=vinh, vinl=vinl, drv=ideal_drv, skip_ui=skip, vcm=ip.vcm)
                im.probe = r.probe
                cr.ideal_metrics[r.probe] = im
            block = topo.block(r.block)
            if block.type == "receiver":
                minimum, maximum = block.p("vin_min_v"), block.p("vin_max_v")
                if minimum is not None or maximum is not None:
                    # IBIS logic levels are measured on the die. The absolute
                    # input ratings apply to the package pins before equalisation.
                    pin = cr.probes[r.pin_probe]
                    if pin.diff:
                        assert pin.vp is not None and pin.vn is not None
                        pins = (pin.vp, pin.vn)
                    else:
                        pins = (pin.v,)
                    note = check_input_limits(
                        m, t, pins, minimum=minimum, maximum=maximum,
                        allow_s=block.si("vin_allow_ps"), periodic=engine == "live")
                    if note:
                        cr.notes.append(f"{r.pin_probe}: {case.label}, {note}")
            cr.metrics.append(m)
            if (r.ami_lib is not None or net.tx_ami) and not m.quiet:
                _run_ami(cr, net, r, pattern, dt, spu, engine, skip, m)
    except Exception as e:  # noqa: BLE001 - one bad case must not stop a sweep
        if type(e).__name__ == "Cancelled":
            raise
        log.debug("case %s failed", case.label, exc_info=True)
        cr.error = str(e) or type(e).__name__
    cr.elapsed_s = time.perf_counter() - t0
    return cr
