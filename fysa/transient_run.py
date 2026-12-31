"""One immutable experiment per worker. Results are independent of the editor."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from threading import Event
from typing import Any

import numpy as np

from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import (
    Stimulus,
    coupled_transitions,
    sample_stimulus,
    simulate_transient,
)
from fysa.sim.transient_cavity import Capacitor, compare_stitches, solve_cavity
from fysa.sim.transient_via import cavity_for, s_parameters, series_current, via_admittance
from fysa.transient import Transition, from_block, video_topology

CIRCUIT = "Circuit"
PLANES = "Circuit + plane voltage"
COMPARE = "Compare return paths"
FDTD = "3D fields • built-in"
OPEN = "3D fields • openEMS coupon"
CUT = "3D fields • openEMS board cutout"


@dataclass
class Experiment:
    topo: Topology
    t: Transition
    via: str
    source: Stimulus
    probes: dict[str, tuple[float, float]]
    engine: str = PLANES
    duration_s: float = 1e-9
    dt_s: float = 2e-12
    f_max: float = 10e9
    radius: float = 1.2
    corner: str = "typ"
    finite: bool = True
    fine: bool = False
    load: float = 50.0
    custom: tuple | None = None
    extra_cap: Capacitor | None = None
    coupled: bool = False
    board: Any = None
    driver: str = ""
    replay: bool = False
    original: Transition | None = None


def video_experiment(*, return_count: int = 0) -> Experiment:
    """Common inputs for the editable video preset and the independent solver check."""
    topo = video_topology(return_count=return_count)
    t = from_block(topo.block("V1"))
    driver = topo.block("TX")
    pulse = Stimulus(
        kind="pulse", low_v=0.0, high_v=driver.p("v_high_v"),
        source_ohm=driver.p("r_out_ohm"), delay_s=0.0, width_s=80e-12,
        rise_s=driver.p("rise_ps") * 1e-12, fall_s=driver.p("fall_ps") * 1e-12,
    )
    return Experiment(
        topo, t, "V1", pulse, {"P1": (t.x_mm + 0.2 * t.width_mm, t.y_mm)},
        engine=FDTD, duration_s=600e-12,
    )


@dataclass
class Result:
    time: np.ndarray
    volts: dict
    amps: dict
    notes: list
    movie: Any = None
    cavity: Any = None
    model: Any = None
    cases: list = field(default_factory=list)
    metrics: list = field(default_factory=list)
    sweep: dict = field(default_factory=dict)
    freq: Any = None


def _circuit(job: Experiment, progress):
    overrides = {}
    if job.finite and job.via:
        b = job.topo.block(job.via)
        if b.is_diff or b.p("stub_a_mm") or b.p("stub_b_mm"):
            raise ValueError(
                "The finite via model needs one single-ended barrel without stubs. "
                "Turn off the finite via substitution to retain the circuit model."
            )
        overrides[job.via] = partial(via_admittance, job.t)
    source = Stimulus(kind="board") if job.driver else job.source
    run = simulate_transient(
        job.topo,
        source,
        duration_s=job.duration_s,
        dt_s=job.dt_s,
        progress=progress,
        corner=job.corner,
        via_admittance=overrides,
        coupled_vias=(job.via, job.t) if job.coupled and overrides else None,
        driver_stimuli={job.driver: job.source} if job.driver else None,
    )
    if overrides:
        run.notes.append(
            f"{job.via} replaced by a finite plane pair, outer posts and pad "
            "capacitance. Short-barrel estimate with local references."
        )
    return run


def _ports(job, run):
    tx = next(
        (
            b.id + ".out"
            for b in job.topo.blocks
            if b.type == "driver"
            and (not job.driver or b.id == job.driver)
            and b.id + ".out" in run.voltages
        ),
        "",
    )
    rx = [
        b.id + ".in"
        for b in job.topo.blocks
        if b.type == "receiver" and b.id + ".in" in run.voltages
    ]
    return tx, rx


def _fields(job, progress, stop):
    from fysa.solver3d import install
    from fysa.solver3d.transient import build_fixture, capture
    from fysa.sim.transient_fdtd import simulate_fields

    t, model = job.t, None
    notes = []
    probes = list(job.probes.values())
    if job.engine == FDTD:
        resistance = job.source.source_ohm if job.source.source_ohm is not None else 50.0
        if job.replay:
            run = _circuit(job, progress)
            tx, _ = _ports(job, run)
            if not tx:
                raise ValueError("Select a single-ended driver for terminal replay.")
            ts, volts = run.t, run.voltages[tx]
            # Launch the loaded terminal voltage as an incident wave from a
            # matched generator. The 3D solver does not feed the driver back.
            source = 2 * volts
            resistance = 50.0
            notes.extend(
                [
                    *run.notes,
                    f"{tx} replayed as the incident voltage into 50 Ω. "
                    "One-way coupling, no feedback from the 3D model.",
                ]
            )
        else:
            if job.source.kind == "board":
                raise ValueError("Select a pulse or enable replay to use the circuit's stimulus.")
            n = round(job.duration_s / job.dt_s) + 1
            ts = np.linspace(0.0, job.duration_s, n)
            source = sample_stimulus(job.source, ts)
        movie = simulate_fields(
            t,
            ts,
            source,
            resistance=resistance,
            load=job.load,
            progress=progress,
            cancel=stop.is_set,
            probes_mm=probes,
            fine=job.fine,
        )
        notes.extend(f"Planes {i + 1} = {name}" for i, name in enumerate(job.probes))
    else:
        exe = install.find_solver()
        if not exe:
            raise ValueError(
                "Set up openEMS in Board > Simulate > Solve in 3D, or use 3D fields • built-in."
            )
        if job.engine == CUT:
            from fysa.solver3d.store import Target, VIA, model_for

            origin = job.topo.block(job.via).origin
            net = origin["nets"][0]
            model = model_for(job.board, Target(VIA, ((net, *origin["via"]),)))
            notes.append("Original board via cutout. Coupon dimensions and edits do not apply.")
        movie = capture(
            model or build_fixture(t),
            exe,
            finite=model is None,
            cancel=stop,
            rise_ps=job.source.rise_s * 1e12,
            duration_ps=job.duration_s * 1e12,
            quality="normal" if job.fine else "quick",
            progress=progress,
            probes_mm=probes if model is None else None,
        )
    history = movie.history
    return Result(
        history.times_s if history else movie.times_s,
        history.volts if history else movie.probes,
        history.amps if history else movie.currents,
        [*notes, *movie.notes],
        movie=movie,
        model=model,
    )


def run_experiment(job: Experiment, stop: Event, *, progress) -> Result:
    def say(text):
        if stop.is_set():
            raise InterruptedError("Stopped")
        progress(text)

    say("Preparing transient simulation")
    if not 2 <= job.duration_s / job.dt_s < 262144:
        raise ValueError("Choose between 3 and 262,144 time samples.")
    if job.engine not in (CIRCUIT, CUT) or job.finite:
        job.t.validate()
    if job.engine in (FDTD, OPEN, CUT):
        return _fields(job, say, stop)
    run = _circuit(job, say)
    tx, rx = _ports(job, run)
    ordered = [name for name in [tx, *rx] if name]
    volts = {n: run.voltages[n] for n in ordered} | run.voltages
    result = Result(run.t, volts, run.currents.copy(), list(run.notes))
    if tx and rx:
        from fysa.prelayout.transient_metrics import receiver_metrics

        ui = (
            1.0 / job.source.frequency_hz
            if job.source.kind in ("pattern", "prbs")
            else 0.5 / job.source.frequency_hz
            if job.source.kind == "clock"
            else None
        )
        for name in rx:
            metrics = receiver_metrics(run.t, volts[tx], volts[name], ui_s=ui)
            result.notes.append(
                f"{name}   " + "   •   ".join(f"{k} {v}" for k, v in metrics.items())
            )
    if job.engine == CIRCUIT:
        return result
    a, b = (job.via + "." + pin for pin in ("a", "b"))
    if a not in run.currents or b not in run.currents:
        raise ValueError("Choose a single-ended via with current probes, or use Circuit.")
    current = (
        series_current(job.t, run.t, volts[a], volts[b], run.currents[a], run.currents[b])
        if job.finite
        else 0.5 * (run.currents[a] - run.currents[b])
    )
    result.amps["Via through"] = current
    extra = {}
    if job.coupled:
        for key, (other, sign) in coupled_transitions(job.topo, job.via, job.t).items():
            if key == job.via:
                continue
            pa, pb = key + ".a", key + ".b"
            ia, ib = run.currents[pa], run.currents[pb]
            through = (
                series_current(other, run.t, volts[pa], volts[pb], ia, ib)
                if job.finite
                else 0.5 * (ia - ib)
            )
            extra[key] = ((other.x_mm, other.y_mm), sign * through)
        result.notes.append("Additional same-pair via currents: " + (", ".join(extra) or "none"))
    say("Solving the finite reference planes")
    cav = solve_cavity(
        cavity_for(job.t),
        run.t,
        current,
        job.probes,
        f_max_hz=job.f_max,
        cancel=stop.is_set,
        aggressors=extra,
    )
    result.cavity = cav
    result.notes.extend(cav.notes)
    result.volts = cav.probes_v | volts
    for name, channels in (("Stitch", cav.stitch_a), ("Cap", cav.cap_a)):
        for i, trace in enumerate(channels):
            result.amps[f"{name} {i + 1}"] = trace
    result.freq = cav.freq_hz
    result.sweep = {name: abs(z) for name, z in cav.transfer_ohm.items()}
    if job.engine == COMPARE:
        say("Sweeping return paths at equal injected current")
        origin = job.original or job.t
        result.cases = compare_stitches(
            cavity_for(origin),
            run.t,
            current,
            job.probes,
            radius_mm=job.radius,
            custom_mm=job.custom,
            min_radius_mm=(origin.antipad_mm + origin.drill_mm) / 2 + 0.01,
            cap=job.extra_cap,
            f_max_hz=job.f_max,
            cancel=stop.is_set,
            aggressors=extra,
        )
        result.notes.append(
            "Variants share the same injected current. S11 and S21 are at "
            "50 Ω local ports. Candidate positions still need layout checks."
        )
        for case in result.cases:
            say(f"Evaluating {case.name}")
            variant = replace(
                origin,
                stitches=case.stitches_mm,
                caps=tuple((c.x_mm, c.y_mm, c.c_f, c.esr_ohm, c.esl_h) for c in case.caps),
            )
            f = min(job.f_max, 1e9)
            s = s_parameters(variant, np.array([f]))[0]
            result.metrics.append(20 * np.log10(np.maximum(1e-12, abs(s[:, 0]))))
            result.sweep[case.name + " • worst probe"] = np.max(
                np.abs(list(case.transfer_ohm.values())), axis=0
            )
    return result
