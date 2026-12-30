"""Accurate signal integrity on routed nets: the Signal Integrity tab's *Run Accurate*.

:func:`fysa.sim.si.simulate_net` checks every net with linear buffers. Here
one net is run again with its IBIS buffers as they are: the net becomes the
same circuit *Open in SI Lab* makes (:mod:`fysa.prelayout.from_board`),
from the same driver, and SI Lab's Accurate engine
(:mod:`fysa.prelayout.engine_nonlinear`) steps the full pull-up, pull-down
and clamp curves and the switching waveforms in time.

* The step run holds the line high, then low, for as long as the linear run
  does. Overshoot, ringback, settling and monotonicity are the worse of the
  two edges, as a fraction of the settled swing, because a buffer's pull-up
  and pull-down differ.
* Flight time is to 50 % of the swing, against the same driver into no line
  (as in the linear run). The waveforms are shifted so that this reference
  falls where the linear driver's does, so the two can be drawn together.
* The eye is what the linear one is: PRBS7 at the clock rate, one bit per
  cycle, or what its driver is set to (:mod:`fysa.sim.stimulus`).
* A pin with no IBIS model stays ideal. Such a receiver keeps the *Receiver
  clamp estimate*, if it is on. With no IBIS model on any pin the run would
  repeat the linear one, so it is refused.
* A resistor to a supply whose voltage is in its name pulls to that voltage:
  a nonlinear buffer's current depends on it.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

from fysa.sim import eye as eyemod
from fysa.sim.models import DRIVER, RECEIVER, ModelSet
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import Activity
from fysa.sim.si import (
    NetSI, ReceiverEye, ReceiverEyes, ReceiverResult, clamp_levels, eye_mask, step_metrics,
)

log = logging.getLogger(__name__)

#: IBIS corner -> how it is shown.
CORNER_NAMES = {"typ": "typical", "min": "slow", "max": "fast"}

EYE_BITS = 127
_EYE_SKIP = 16                     # bits before the eye is measured
_MAX_SPU = 512
_EYE_PER_EDGE = 6                  # time steps on the fastest edge, for the eye


@dataclass
class AccurateSI(ReceiverEyes):
    """One net's Accurate run."""
    corner: str
    receivers: list[ReceiverResult]
    flagged: bool
    t: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    waves: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    #: The falling edge, over the same times.
    waves_falling: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    eyes: dict[str, ReceiverEye] = field(repr=False, default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def worst_overshoot(self) -> float:
        return max((r.overshoot for r in self.receivers), default=0.0)

    @property
    def monotonic(self) -> bool:
        return all(r.monotonic for r in self.receivers)


@dataclass
class AccurateRun:
    """The nets run, and why the others were not."""
    corner: str
    nets: dict[str, AccurateSI] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def _crossing(t: np.ndarray, v: np.ndarray, level: float) -> float:
    """When *v* first rises through *level* (interpolated)."""
    i = int(np.argmax(v >= level))
    if i == 0:
        return float(t[0])
    f = (level - v[i - 1]) / (v[i] - v[i - 1])
    return float(t[i - 1] + f * (t[i] - t[i - 1]))


def _driver_reference(topo, driver_block: str, corner: str, dt: float) -> float:
    """Seconds from the start of a bit until the driver, into no line, is
    half way up."""
    from fysa.prelayout.engine_nonlinear import run_accurate
    from fysa.prelayout.netlist import build
    from fysa.prelayout.stimulus import Pattern
    from fysa.prelayout.topology import Topology
    alone = Topology()
    alone.add_block("driver", params=dict(topo.block(driver_block).params), block_id="DRV")
    net = build(alone, corner)
    n = max(8, int(round(max(20 * net.edge_min_s, 10e-9) / dt)))
    t, v, _notes = run_accurate(
        net, Pattern("step", np.array([0, 1, 1, 0], dtype=np.int8), n * dt), dt)
    w = v[net.probes["DRV.out"][0]][n:3 * n]
    return _crossing(t[:2 * n], w, 0.5 * (float(w[0]) + float(np.median(w[-n // 2:]))))


def _worse(rise: tuple, fall: tuple) -> tuple[float, float, float, float, bool]:
    """The worse of two edges' metrics; flight time is the rising edge's."""
    return (max(rise[0], fall[0]), max(rise[1], fall[1]), max(rise[2], fall[2]), rise[3],
            rise[4] and fall[4])


def simulate_net_accurate(board, project, xnets, linear: NetSI, *,
                          settings: SimSettings, models: ModelSet,
                          corner: str = "typ", with_eye: bool = True) -> AccurateSI:
    """The net of *linear* again, with its full IBIS tables. Raises
    ``ValueError`` where no pin has a usable IBIS model."""
    from fysa.prelayout.engine_nonlinear import run_accurate
    from fysa.prelayout.from_board import net_topology
    from fysa.prelayout.netlist import build
    from fysa.prelayout.stimulus import Pattern, time_step
    s = settings
    drv = linear.driver_pin
    if drv is None:
        raise ValueError("no driver found")
    topo, blocks = net_topology(board, project, linear.net, settings=s, models=models,
                                xnets=xnets, driver=drv, supplies=True)
    if drv not in blocks:
        raise ValueError(f"no routed copper reaches the driver {linear.driver}")
    # The net is run by itself: a pair's N leg as its P leg, rising first.
    topo.block(blocks[drv]).params.pop("invert", None)
    tables = [k for k, b in blocks.items() if topo.block(b).p("source") == "ibis"]
    if not tables:
        raise ValueError("no pin has an IBIS model, so the result would not change. Assign one "
                         "on Simulation > Drivers and receivers, then run it again")
    net = build(topo, corner)
    notes = [n for n in topo.notes.splitlines()[1:] if n.strip()] + list(net.notes)
    ideal = [f"{d}.{p}" for d, p in blocks if (d, p) not in tables]
    if ideal:
        notes.append("No IBIS model used for " + ", ".join(ideal) + ": kept linear.")
    if drv in tables and models.rise_s(*drv) is not None:
        notes.append(f"The edge rate set for {linear.driver} is not used: its IBIS model gives "
                     "the switching.")

    # The step: high as long as the linear run, then low as long.
    m = models.pin_model(*drv, DRIVER, s)
    rise = m.rise_s or s.rise_s
    slow = max(rise, m.drive.fall_s) if m.drive else rise
    v_high = m.drive.v_high if m.drive else m.v_swing or s.v_io
    ui = max(40 * linear.delay_s, 40 * slow, 200e-9) / 4
    step = Pattern("step", np.array([0, 1, 1, 0, 0], dtype=np.int8), ui)
    dt, spu, more = time_step(step, net.edge_min_s)
    notes += more
    t, v, more = run_accurate(net, step, dt)
    notes += more
    t_ref = rise / 0.8 / 2
    shift = _driver_reference(topo, blocks[drv], corner, dt) - t_ref
    probes = {k: net.probes[f"{b}.in"][0] for k, b in blocks.items() if k != drv}
    clamps = {k: clamp_levels(models.pin_model(*k, RECEIVER, s), v_high, s)
              for k in probes if s.rx_clamps and k not in tables}

    def at_pin(k, w: np.ndarray) -> np.ndarray:
        return np.clip(w, *clamps[k]) if k in clamps else w

    t_edge = t[: 2 * spu] - shift
    first = int(np.argmax(t_edge >= -t_ref))
    results, waves, falling = [], {}, {}
    for k, node in probes.items():
        w = at_pin(k, v[node])
        up, down = w[spu:3 * spu], w[3 * spu:]
        if abs(float(np.median(up[-spu // 4:])) - float(up[0])) < 1e-3:
            raise ValueError(f"{k[0]}.{k[1]} does not switch")
        edges = [step_metrics(t_edge, x, t_ref, math.inf) for x in (up - up[0], down[0] - down)]
        results.append(ReceiverResult(f"{k[0]}.{k[1]}", *_worse(*edges)))
        waves[f"{k[0]}.{k[1]}"] = up[first:]
        falling[f"{k[0]}.{k[1]}"] = down[first:]
    if not results:
        raise ValueError("no receiver on the net")
    out = AccurateSI(
        corner=corner, receivers=results, t=t_edge[first:], waves=waves,
        waves_falling=falling,
        flagged=any(r.overshoot > s.overshoot_limit or not r.monotonic for r in results),
        notes=list(dict.fromkeys(notes)))
    if with_eye:
        act = models.activity(*drv, s)
        out.eyes, more = _eyes(net, probes, at_pin, act, linear.delay_s)
        out.notes += [n for n in more if n not in out.notes]
        for e in out.eyes.values():
            e.mask = eye_mask(e.wave, e.spu, s, act)
    return out


def _eyes(net, probes: dict, at_pin: Callable[..., np.ndarray], act: Activity,
          delay_s: float) -> tuple[dict[str, ReceiverEye], list[str]]:
    """What the driver sends, at each receiver of *probes* (pin -> node)."""
    from fysa.prelayout.engine_nonlinear import run_accurate
    from fysa.prelayout.stimulus import Pattern, time_step
    ui = act.ui_s
    bits = act.eye_bits(EYE_BITS + _EYE_SKIP).astype(np.int8)
    pattern = Pattern("prbs", bits, ui)
    dt, spu, notes = time_step(pattern, net.edge_min_s, per_edge=_EYE_PER_EDGE)
    _t, v, more = run_accurate(net, pattern, dt)
    keep = min(spu, _MAX_SPU)
    out = {}
    for k, node in probes.items():
        wave = at_pin(k, v[node])
        if spu > keep:
            x = np.arange(len(bits) * keep) / keep
            wave = np.interp(x, np.arange(len(wave)) / spu, wave)
        try:
            met = eyemod.clock_metrics(wave, keep, skip_ui=_EYE_SKIP) if act.clock_eye \
                else eyemod.eye_metrics(wave, keep, bits=bits, skip_ui=_EYE_SKIP,
                                        max_delay_ui=min(8 + math.ceil(delay_s / ui), 64))
        except Exception as e:  # noqa: BLE001 - an eye that can't be measured is reported
            log.debug("eye metrics failed: %s", e)
            met = None
        out[f"{k[0]}.{k[1]}"] = ReceiverEye(met, wave, keep)
    return out, notes + more


def run_accurate_nets(board, project, xnets, nets: Sequence[NetSI], *, settings: SimSettings,
                      models: ModelSet, corner: str = "typ",
                      progress: Callable[[str], None] | None = None) -> AccurateRun:
    """*nets* one after another; a net that can't be run is listed with why."""
    run = AccurateRun(corner)
    for i, r in enumerate(nets):
        if progress is not None:
            progress(f"Accurate, {CORNER_NAMES[corner]} corner: net {i + 1} of {len(nets)} "
                     f"({r.net})")
        try:
            run.nets[r.net] = simulate_net_accurate(board, project, xnets, r, settings=settings,
                                                    models=models, corner=corner)
        except ValueError as e:
            run.skipped.append(f"{r.net}: {e}")
        except Exception as e:  # noqa: BLE001 - one bad net must not stop the rest
            log.exception("Accurate SI failed for %s", r.net)
            run.skipped.append(f"{r.net}: {type(e).__name__}: {e}")
    return run
