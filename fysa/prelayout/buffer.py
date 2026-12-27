"""IBIS buffers as behavioural devices: the current into the pad as a function
of its voltage and the switching state.

An IBIS buffer is the sum of four I-V tables (IBIS 7.x, section 6), each
current positive *into* the component:

    I(V, t) = Ku(t) Ipu(Vpu - V) + Kd(t) Ipd(V - Vpd) + Ipc(Vpc - V) + Igc(V - Vgc)

The pull-up and power-clamp tables are indexed by the voltage *below* their
rail, the pull-down and ground-clamp tables by the voltage *above* theirs.
The pull-up / pull-down transistors switch through the coefficients
``Ku(t)`` and ``Kd(t)``; the clamps are always there. ``C_comp`` (die
capacitance) is a linear part of the circuit, not of this current.

Switching coefficients come from the V-t tables. Each [Rising Waveform] /
[Falling Waveform] records the die voltage while the buffer switches into a
fixture (``R_fixture`` to ``V_fixture``, optionally ``C_fixture``). At each
instant the device current is then known,

    I(t) = -(V(t) - V_fixture) / R_fixture - (C_comp + C_fixture) dV/dt,

and with two waveforms (the usual pair, fixtures to ground and to the rail)
the two equations ``Ku Ipu + Kd Ipd = I - Iclamp`` give ``Ku`` and ``Kd``
at that instant. With one waveform ``Kd = 1 - Ku`` is assumed; with none,
the [Ramp] gives a linear ``Ku`` over its edge (20-80 % time / 0.6). Fixture
and DUT inductances are not modelled.

Power-aware data (IBIS 5.0; used only by the Accurate engine when the
driver sits on a supply rail block, see :mod:`fysa.prelayout.supply`):

* ``[ISSO PU]`` / ``[ISSO PD]`` become the BIRD98 coefficients
  ``Ksso(Vt) = Isso(Vt) / Isso(0)`` (BIRD98.3, "Gate Modulation Effect",
  accepted 2 November 2007, and IBIS 5.0);
* each ``[Composite Current]`` table (BIRD95.6: "all of the current through
  the [Pullup Reference] terminal", time-correlated with its V-t table)
  gives the *extra* current of the edge: what the table holds beyond the
  current that reaches the pad through the pull-up, the power clamp and the
  pull-up share of ``C_comp`` in that same fixture,

      Ix(t) = Icc(t) - [ -Ku(t) Ipu(Vpu - V(t)) - Ipc(Vpc - V(t)) - Cup dV/dt ]

  (with ``Cup`` = C_comp_pullup + C_comp_power_clamp, zero for a plain
  C_comp). That is the pre-driver, crowbar and on-die bypass current. The
  specification says what the table holds, not how a simulator uses it;
  this split is FYSA's choice. With two tables for an edge, the mean of the
  two ``Ix`` is used.

Not modelled: [Add Submodel] (dynamic clamps, bus hold), [Driver Schedule],
and the algorithmic (IBIS-AMI) part of a model.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from fysa.sim.ibis import Corner, IVTable, Model, Waveform

#: Model types whose pull-up / pull-down never switch.
RECEIVE_ONLY = frozenset({"input", "input_ecl", "input_diff", "terminator"})


@dataclass(frozen=True)
class IVCurve:
    """One I-V table at a corner, with its reference rail: the table voltage
    is ``ref - Vpin`` when *flip*, else ``Vpin - ref``."""
    v: np.ndarray
    i: np.ndarray
    ref: float
    flip: bool

    @classmethod
    def of(cls, table: IVTable | None, corner: Corner, ref: float, flip: bool
           ) -> IVCurve | None:
        if table is None:
            return None
        i = table.current(corner)
        ok = ~np.isnan(i)
        if np.count_nonzero(ok) < 2:
            return None
        v, i = table.voltage[ok], i[ok]
        order = np.argsort(v)
        return cls(v[order], i[order], float(ref), flip)

    def current(self, vpin: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """``(I, dI/dVpin)`` at pad voltage(s) *vpin*; linear between table
        points and extrapolated with the end slopes."""
        vp = np.asarray(vpin, dtype=float)
        x = self.ref - vp if self.flip else vp - self.ref
        i, g = interp_slope(self.v, self.i, x)
        return i, (-g if self.flip else g)


def interp_slope(xs: np.ndarray, ys: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Piecewise-linear interpolation with linear extrapolation: ``(y, dy/dx)``."""
    k = np.clip(np.searchsorted(xs, x, side="right") - 1, 0, len(xs) - 2)
    dx = xs[k + 1] - xs[k]
    slope = np.where(dx > 0, (ys[k + 1] - ys[k]) / np.where(dx > 0, dx, 1.0), 0.0)
    return ys[k] + slope * (x - xs[k]), slope


@dataclass(frozen=True)
class Switching:
    """``Ku(t)``, ``Kd(t)`` of one edge, sampled at *t* (s from the edge's
    trigger); after the last sample they hold."""
    t: np.ndarray
    ku: np.ndarray
    kd: np.ndarray
    source: str                    # "2 waveforms", "1 waveform", "ramp"
    #: extra supply current of the edge (A, from the pull-up reference to the
    #: pull-down reference) on the same time grid; None without
    #: [Composite Current]
    ix: np.ndarray | None = None

    def at(self, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return (np.interp(t, self.t, self.ku), np.interp(t, self.t, self.kd))

    def extra(self, t: np.ndarray) -> np.ndarray:
        """The extra supply current (A) at *t*; zero without a table."""
        if self.ix is None:
            return np.zeros_like(np.asarray(t, dtype=float))
        return np.interp(t, self.t, self.ix)

    @property
    def duration(self) -> float:
        return float(self.t[-1])


@dataclass
class Buffer:
    """One IBIS model at one corner, ready to evaluate."""
    name: str
    model_type: str
    corner: Corner
    c_comp: float
    vcc: float                     # pull-up reference (the high rail)
    vlo: float                     # pull-down reference
    pu: IVCurve | None
    pd: IVCurve | None
    pc: IVCurve | None
    gc: IVCurve | None
    rise: Switching | None
    fall: Switching | None
    vinh: float | None
    vinl: float | None
    notes: tuple[str, ...] = ()

    @property
    def can_drive(self) -> bool:
        return (self.model_type.lower() not in RECEIVE_ONLY
                and (self.pu is not None or self.pd is not None))

    def current(self, v: np.ndarray | float, ku: np.ndarray | float = 0.0,
                kd: np.ndarray | float = 0.0) -> tuple[np.ndarray, np.ndarray]:
        """``(I, dI/dV)`` into the pad at *v* with the transistors at
        ``ku``, ``kd`` (0 = off, 1 = fully on)."""
        vv = np.asarray(v, dtype=float)
        i = np.zeros_like(vv)
        g = np.zeros_like(vv)
        for curve, k in ((self.pu, ku), (self.pd, kd), (self.pc, 1.0), (self.gc, 1.0)):
            if curve is None:
                continue
            ci, cg = curve.current(vv)
            i = i + np.asarray(k) * ci
            g = g + np.asarray(k) * cg
        return i, g

    def state_k(self, high: bool) -> tuple[float, float]:
        """``(Ku, Kd)`` held in a logic state (the end of that edge)."""
        sw = self.rise if high else self.fall
        if sw is not None:
            return float(sw.ku[-1]), float(sw.kd[-1])
        return (1.0, 0.0) if high else (0.0, 1.0)

    #: the fastest 10-90 % edge of the V-t tables (s), set by make_buffer
    edge_s: float | None = None
    #: BIRD98 coefficients ``(Vtable, Ksso)`` of the pull-up / pull-down;
    #: None without [ISSO PU] / [ISSO PD]
    ksso_pu: tuple[np.ndarray, np.ndarray] | None = None
    ksso_pd: tuple[np.ndarray, np.ndarray] | None = None
    #: the part of ``c_comp`` (F) tied to the pull-up rail (C_comp_pullup +
    #: C_comp_power_clamp); the rest goes to the pull-down rail
    c_comp_up: float = 0.0
    #: whether the power clamp shares the pull-up's rail (same reference voltage)
    pc_on_pu: bool = True
    gc_on_pd: bool = True

    @property
    def has_composite(self) -> bool:
        return any(sw is not None and sw.ix is not None for sw in (self.rise, self.fall))

    def edge_10_90(self) -> float | None:
        """The fastest edge's 10-90 % time (from the V-t tables, else the
        ramp), for choosing a time step; None when nothing says."""
        return self.edge_s


def _rails(model: Model, corner: Corner) -> tuple[float, float, float, float]:
    """``(Vpu, Vpd, Vpc, Vgc)`` references at *corner*."""
    def ref(tmm, default: float) -> float:
        v = None if tmm is None else tmm.get(corner)
        return default if v is None else v
    vcc = model.voltage_range.get(corner)
    if vcc is None:
        vcc = ref(model.pullup_ref, ref(model.power_clamp_ref, 3.3))
    vpu = ref(model.pullup_ref, vcc)
    vpd = ref(model.pulldown_ref, 0.0)
    vpc = ref(model.power_clamp_ref, vcc)
    vgc = ref(model.gnd_clamp_ref, 0.0)
    return vpu, vpd, vpc, vgc


def make_buffer(model: Model, corner: Corner = "typ") -> Buffer:
    """The behavioural buffer of *model* at *corner*."""
    vpu, vpd, vpc, vgc = _rails(model, corner)
    pu = IVCurve.of(model.pullup, corner, vpu, True)
    pd = IVCurve.of(model.pulldown, corner, vpd, False)
    pc = IVCurve.of(model.power_clamp, corner, vpc, True)
    gc = IVCurve.of(model.gnd_clamp, corner, vgc, False)
    c_comp = model.c_comp.get(corner) or 0.0
    notes: list[str] = []
    buf = Buffer(model.name, model.model_type, corner, c_comp, vpu, vpd, pu, pd, pc, gc,
                 None, None, model.threshold("vinh", corner), model.threshold("vinl", corner))
    buf.pc_on_pu = abs(vpc - vpu) < 1e-9
    buf.gc_on_pd = abs(vgc - vpd) < 1e-9
    c_up = sum((tmm.get(corner) or 0.0) for tmm in (model.c_comp_pullup,
                                                     model.c_comp_power_clamp)
               if tmm is not None)
    buf.c_comp_up = min(c_up, c_comp)
    buf.ksso_pu = _ksso(model.isso_pu, corner, model.name, "[ISSO PU]", notes)
    buf.ksso_pd = _ksso(model.isso_pd, corner, model.name, "[ISSO PD]", notes)
    if buf.can_drive:
        buf.rise = switching(model, buf, True, notes)
        buf.fall = switching(model, buf, False, notes)
        buf.edge_s = _edge_time(model, corner)
    if model.submodels:
        notes.append(f"{model.name}: [Add Submodel] {', '.join(model.submodels)} "
                     "not modelled")
    buf.notes = tuple(notes)
    return buf


def _ksso(table: IVTable | None, corner: Corner, name: str, keyword: str,
          notes: list[str]) -> tuple[np.ndarray, np.ndarray] | None:
    """``(Vtable, Ksso)`` with ``Ksso(Vt) = Isso(Vt) / Isso(0)`` (BIRD98.3;
    IBIS 5.0 [ISSO PU] / [ISSO PD]). None, with a note, for a table that
    doesn't span 0 V or has no current there."""
    if table is None:
        return None
    i = table.current(corner)
    ok = ~np.isnan(i)
    v, i = table.voltage[ok], i[ok]
    if v.size < 2 or v[0] > 0.0 or v[-1] < 0.0:
        notes.append(f"{name}: {keyword} does not span 0 V; not used")
        return None
    i0 = float(np.interp(0.0, v, i))
    if abs(i0) < 1e-12:
        notes.append(f"{name}: {keyword} has no current at 0 V; not used")
        return None
    return v, i / i0


def _edge_time(model: Model, corner: Corner) -> float | None:
    """The fastest 10-90 % edge among the model's V-t tables (each between
    its own first and last value), else from its [Ramp]."""
    best: float | None = None
    for w in (*model.rising, *model.falling):
        v = w.voltage(corner)
        lo, hi = float(v[0]), float(v[-1])
        if abs(hi - lo) < 1e-6:
            continue
        n = (v - lo) / (hi - lo)
        i10 = int(np.argmax(n >= 0.1))
        i90 = int(np.argmax(n >= 0.9))
        if i90 > i10:
            e = float(w.time[i90] - w.time[i10])
            best = e if best is None else min(best, e)
    if best is None and model.ramp is not None:
        for tmm in (model.ramp.dt_r, model.ramp.dt_f):
            dt = tmm.get(corner)
            if dt:
                e = dt / 0.6 * 0.8
                best = e if best is None else min(best, e)
    return best


# --- switching coefficients --------------------------------------------------------------

def switching(model: Model, buf: Buffer, rising: bool, notes: list[str]) -> Switching:
    """``Ku(t)``, ``Kd(t)`` of one edge (see the module docstring)."""
    corner = buf.corner
    waves = list(model.rising if rising else model.falling)
    if waves and (buf.pu is not None or buf.pd is not None):
        try:
            return _from_waveforms(buf, waves[:2], rising, corner)
        except ValueError as e:
            notes.append(f"{model.name}: {'rising' if rising else 'falling'} waveforms "
                         f"unusable ({e}); using the ramp")
    return _from_ramp(model, buf, rising, corner)


def _from_ramp(model: Model, buf: Buffer, rising: bool, corner: Corner) -> Switching:
    t_full = 1e-9
    if model.ramp is not None:
        dt = (model.ramp.dt_r if rising else model.ramp.dt_f).get(corner)
        if dt:
            t_full = dt / 0.6           # the table gives the 20-80 % time
    t = np.linspace(0.0, t_full, 41)
    up = t / t_full
    k_on = up if rising else 1.0 - up
    ku = k_on if buf.pu is not None else np.zeros_like(t)
    kd = 1.0 - k_on if buf.pd is not None else np.zeros_like(t)
    return Switching(t, ku, kd, "ramp")


def _fixture_current(buf: Buffer, w: Waveform, corner: Corner, t: np.ndarray
                     ) -> tuple[np.ndarray, np.ndarray]:
    """Die voltage and the current into the device, on time grid *t*."""
    v = np.interp(t, w.time, w.voltage(corner))
    vfix = w.v_fixture.get(corner)
    vfix = 0.0 if vfix is None else vfix
    dvdt = np.gradient(v, t)
    i_dev = -(v - vfix) / max(w.r_fixture, 1e-6) - (buf.c_comp + w.c_fixture) * dvdt
    return v, i_dev


def _from_waveforms(buf: Buffer, waves: list[Waveform], rising: bool, corner: Corner
                    ) -> Switching:
    t_end = max(float(w.time[-1]) for w in waves)
    steps = [float(np.min(np.diff(w.time))) for w in waves if len(w.time) > 1]
    dt = max(min(steps) if steps else t_end / 200, t_end / 4000)
    t = np.arange(0.0, t_end + dt / 2, dt)
    rows = []
    for w in waves:
        v, i_dev = _fixture_current(buf, w, corner, t)
        ic = np.zeros_like(v)
        for c in (buf.pc, buf.gc):
            if c is not None:
                ic = ic + c.current(v)[0]
        ipu = buf.pu.current(v)[0] if buf.pu is not None else np.zeros_like(v)
        ipd = buf.pd.current(v)[0] if buf.pd is not None else np.zeros_like(v)
        rows.append((ipu, ipd, i_dev - ic))
    ku = np.zeros_like(t)
    kd = np.zeros_like(t)
    if len(rows) == 2 and buf.pu is not None and buf.pd is not None:
        (a1, b1, r1), (a2, b2, r2) = rows
        det = a1 * b2 - a2 * b1
        scale = np.maximum(np.abs(a1 * b2), np.abs(a2 * b1)) + 1e-30
        good = np.abs(det) > 1e-3 * scale
        with np.errstate(divide="ignore", invalid="ignore"):
            ku2 = (r1 * b2 - r2 * b1) / det
            kd2 = (a1 * r2 - a2 * r1) / det
        # Where the pair is ill-conditioned, fall back to the one-wave form.
        ku1, kd1 = _one_wave(rows[0])
        ku = np.where(good, ku2, ku1)
        kd = np.where(good, kd2, kd1)
        source = "2 waveforms"
    else:
        if buf.pu is None:
            ku = np.zeros_like(t)
            kd = _solo(rows[0][1], rows[0][2])
        elif buf.pd is None:
            kd = np.zeros_like(t)
            ku = _solo(rows[0][0], rows[0][2])
        else:
            ku, kd = _one_wave(rows[0])
        source = "1 waveform"
    ku = np.clip(np.nan_to_num(ku, nan=0.0), -0.5, 2.0)
    kd = np.clip(np.nan_to_num(kd, nan=0.0), -0.5, 2.0)
    # The extraction amplifies table noise at a waveform's flat ends; the
    # states before and after the edge are exact: snap them.
    start_u, start_d = (0.0, 1.0) if rising else (1.0, 0.0)
    if buf.pu is None:
        start_u = 0.0
    if buf.pd is None:
        start_d = 0.0
    if not np.all(np.isfinite(ku)) or not np.all(np.isfinite(kd)):
        raise ValueError("no finite solution")
    ku[0], kd[0] = start_u, start_d
    return Switching(t, ku, kd, source, _extra_current(buf, waves, corner, t, ku))


def _extra_current(buf: Buffer, waves: list[Waveform], corner: Corner, t: np.ndarray,
                   ku: np.ndarray) -> np.ndarray | None:
    """The edge's extra supply current ``Ix(t)`` (see the module docstring):
    each [Composite Current] table less the current that reaches the pad
    from the pull-up rail in its fixture; the mean over the tables. The
    table is taken positive for current flowing from the rail into the
    buffer (BIRD95.6 draws it so; it gives no sign rule in words)."""
    found = []
    for w in waves:
        if w.composite is None:
            continue
        v = np.interp(t, w.time, w.voltage(corner))
        i_cc = np.interp(t, w.composite.time, w.composite.current(corner))
        path = np.zeros_like(v)
        if buf.pu is not None:
            path = path - ku * buf.pu.current(v)[0]
        if buf.pc is not None and buf.pc_on_pu:
            path = path - buf.pc.current(v)[0]
        if buf.c_comp_up > 0:
            # The capacitor from the die to the rail charges as the die falls.
            path = path - buf.c_comp_up * np.gradient(v, t)
        found.append(i_cc - path)
    if not found:
        return None
    return np.mean(found, axis=0)


def _one_wave(row: tuple[np.ndarray, np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    ipu, ipd, r = row
    den = ipu - ipd
    with np.errstate(divide="ignore", invalid="ignore"):
        ku = np.where(np.abs(den) > 1e-12, (r - ipd) / den, 0.0)
    return ku, 1.0 - ku


def _solo(a: np.ndarray, r: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.abs(a) > 1e-12, r / a, 0.0)


# --- Live linearisation ---------------------------------------------------------------

@dataclass(frozen=True)
class Linearised:
    """A buffer replaced, for the Live engine, by a Thevenin source:
    ``voc_low`` / ``voc_high`` behind ``r_out`` (a driver), or a conductance
    with an offset current (a receiver: ``I = g V + i_off`` into the pad)."""
    r_out: float
    voc_low: float
    voc_high: float
    g: float = 0.0
    i_off: float = 0.0


def linearise_driver(buf: Buffer, v_low: float, v_high: float) -> Linearised:
    """Thevenin form of a driver whose pad sits at *v_low* / *v_high* in the
    two states (from the DC operating point): one output resistance (the
    mean of the two states' small-signal resistances) and, per state, the
    open-circuit voltage that puts the pad at the same point."""
    rs = []
    vals = []
    for high, v in ((False, v_low), (True, v_high)):
        ku, kd = buf.state_k(high)
        i, g = buf.current(v, ku, kd)
        vals.append((float(v), float(i)))
        if float(g) > 1e-9:
            rs.append(1.0 / float(g))
    r = float(np.mean(rs)) if rs else 50.0
    r = min(max(r, 0.1), 1e6)
    (vl, il), (vh, ih) = vals
    return Linearised(r, vl - r * il, vh - r * ih)


def linearise_held(buf: Buffer, v: float, high: bool) -> Linearised:
    """A driver that never switches (a quiet victim), held *high* or low with
    its pad at *v*: its small-signal resistance there and the open-circuit
    voltage that keeps the pad at *v*."""
    ku, kd = buf.state_k(high)
    i, g = buf.current(v, ku, kd)
    r = 1.0 / float(g) if float(g) > 1e-9 else 50.0
    r = min(max(r, 0.1), 1e6)
    voc = float(v) - r * float(i)
    return Linearised(r, voc, voc)


def linearise_receiver(buf: Buffer, v_a: float, v_b: float) -> Linearised:
    """A receiver (or an idle driver) at pad voltages *v_a*, *v_b*: the
    chord through its clamp curve, so both states' currents are right."""
    i_a, g_a = buf.current(v_a)
    i_b, g_b = buf.current(v_b)
    i_a, i_b = float(i_a), float(i_b)
    if abs(v_b - v_a) > 1e-3:
        g = (i_b - i_a) / (v_b - v_a)
    else:
        g = 0.5 * (float(g_a) + float(g_b))
    g = max(g, 0.0)
    return Linearised(math.inf, 0.0, 0.0, g=g, i_off=i_a - g * v_a)
