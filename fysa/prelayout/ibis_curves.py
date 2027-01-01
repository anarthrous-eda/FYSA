"""What an IBIS model's curves look like, for comparing models before one is
chosen: the switching edge, the output I-V curve and the clamps, all typical.

The tables are read as the Accurate engine reads them
(:mod:`fysa.prelayout.buffer`): against the pin's voltage, with each table's
own reference rail.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from fysa.prelayout.buffer import IVCurve, _rails
from fysa.sim.ibis import Model, driver_model

#: I-V curves closer than this part of their peak current count as the same.
SAME = 0.01
#: An edge has settled within this part of its swing.
SETTLED = 0.03
#: How far past the rails the clamps are drawn (V).
PAST_RAIL = 1.0


@dataclass(frozen=True, eq=False)
class Edge:
    """The output's voltage (V) over time (s) while it switches into *load*."""
    t: np.ndarray
    v: np.ndarray
    load: str
    #: a straight line from [Ramp]: the file has no V-t table for this edge
    ramp: bool = False

    @property
    def settled(self) -> float:
        """When the voltage stays near its final value (s)."""
        away = np.flatnonzero(np.abs(self.v - self.v[-1]) > SETTLED * np.ptp(self.v))
        return float(self.t[min(away[-1] + 1, len(self.t) - 1)]) if away.size else 0.0


@dataclass(frozen=True, eq=False)
class PinCurve:
    """Current into the pin (A) against its voltage (V). *kind*: ``low``
    (pull-down on), ``high`` (pull-up on) or ``clamp``."""
    kind: str
    v: np.ndarray
    i: np.ndarray


@dataclass(frozen=True)
class Numbers:
    """What the linear buffer takes from a model; None where it has none."""
    c_comp: float | None
    r_out: float | None = None
    t_rise: float | None = None
    t_fall: float | None = None


def numbers(model: Model) -> Numbers:
    c = model.c_comp.get()
    try:
        d = driver_model(model)
    except ValueError:                    # it can't drive
        return Numbers(c)
    return Numbers(c, d.r_out, d.t_rise_s, d.t_fall_s)


def edge(model: Model, rising: bool) -> Edge | None:
    """The edge the output drives itself: of several V-t tables, a rising one
    into the lowest fixture voltage and a falling one into the highest. In
    the others the load does the pulling, and all speed grades look alike."""
    def fixture(w) -> float:
        return w.v_fixture.get() or 0.0
    vcc = _rails(model, "typ")[0]
    waves = model.rising if rising else model.falling
    if waves:
        w = min(waves, key=fixture) if rising else max(waves, key=fixture)
        v = w.voltage()
        ok = ~np.isnan(v)
        if np.count_nonzero(ok) < 2:
            return None
        to = fixture(w)
        rail = "VCC" if to and abs(to - vcc) < 0.01 * abs(vcc) else f"{to:g} V"
        return Edge(w.time[ok], v[ok], f"{w.r_fixture:g} Ω to {rail}")
    r = model.ramp
    if r is None:
        return None
    dv, dt = (r.dv_r.get(), r.dt_r.get()) if rising else (r.dv_f.get(), r.dt_f.get())
    if not dv or not dt:
        return None
    # [Ramp] gives the 20-80 % part of the swing.
    swing, t_full = abs(dv) / 0.6, dt / 0.6
    to_vcc = model.pullup is None or (not rising and model.pulldown is not None)
    low = vcc - swing if to_vcc else _rails(model, "typ")[1]
    v = np.array([low, low + swing])
    return Edge(np.array([0.0, t_full]), v if rising else v[::-1],
                f"{r.r_load:g} Ω to {'VCC' if to_vcc else '0 V'}", ramp=True)


def output_curves(model: Model) -> list[PinCurve]:
    """The pull-down's and the pull-up's curve between the rails."""
    vpu, vpd, _vpc, _vgc = _rails(model, "typ")
    out = []
    for kind, table, ref, flip in (("low", model.pulldown, vpd, False),
                                   ("high", model.pullup, vpu, True)):
        c = IVCurve.of(table, "typ", ref, flip)
        if c is None:
            continue
        a, b = _span(c)
        lo, hi = max(a, min(vpd, vpu)), min(b, max(vpd, vpu))
        if hi > lo:
            v = np.linspace(lo, hi, 200)
            out.append(PinCurve(kind, v, c.current(v)[0]))
    return out


def clamp_curves(model: Model) -> list[PinCurve]:
    """Both clamps together, to just past the rails."""
    _vpu, _vpd, vpc, vgc = _rails(model, "typ")
    found = [c for c in (IVCurve.of(model.gnd_clamp, "typ", vgc, False),
                         IVCurve.of(model.power_clamp, "typ", vpc, True)) if c is not None]
    if not found:
        return []
    spans = [_span(c) for c in found]
    lo = max(min(a for a, _ in spans), vgc - PAST_RAIL)
    hi = min(max(b for _, b in spans), vpc + PAST_RAIL)
    if hi <= lo:
        return []
    v = np.linspace(lo, hi, 300)
    return [PinCurve("clamp", v, np.sum([c.current(v)[0] for c in found], axis=0))]


def _span(c: IVCurve) -> tuple[float, float]:
    """The pin voltages a table covers."""
    ends = (c.ref - c.v[-1], c.ref - c.v[0]) if c.flip else (c.ref + c.v[0], c.ref + c.v[-1])
    return float(ends[0]), float(ends[1])


def same(a: Sequence[PinCurve], b: Sequence[PinCurve]) -> bool:
    """Whether two models' curves would be drawn on top of each other."""
    if not a or [c.kind for c in a] != [c.kind for c in b]:
        return False
    for p, q in zip(a, b, strict=True):
        if not np.allclose((p.v[0], p.v[-1]), (q.v[0], q.v[-1]), atol=1e-3):
            return False
        peak = max(np.abs(p.i).max(), np.abs(q.i).max())
        if np.abs(p.i - q.i).max() > SAME * peak:
            return False
    return True


def groups(curves: Sequence[Sequence[PinCurve]]) -> list[list[int]]:
    """The indices of *curves*, those that are the same together."""
    out: list[list[int]] = []
    for k, c in enumerate(curves):
        for g in out:
            if same(curves[g[0]], c):
                g.append(k)
                break
        else:
            out.append([k])
    return out
