"""The Live engine: IBIS buffers linearised at their operating points, the
whole circuit solved in the frequency domain.

1. The DC operating point is found with the pattern high and with it low
   (:mod:`fysa.prelayout.dc`), the buffers at their full nonlinear curves.
2. Each driving buffer becomes a Thevenin source: one output resistance
   (the mean of its small-signal resistance in the two states) and per
   state the open-circuit voltage that puts its pad at the operating point
   found - so both DC levels are exact. Its edge is the shape of the IBIS
   switching coefficients (:mod:`fysa.prelayout.buffer`), so the V-t tables'
   timing and shape carry through. A receiving buffer becomes the chord
   through its clamp curve between the two states' pad voltages.
3. The circuit is solved at the harmonics of the pattern's period and every
   source's sampled waveform is passed through its transfer to every probe
   (periodic steady state: exact for a linear circuit, no start-up).

What a linear model can't show: clamps conducting on a badly mismatched
line (overshoot is overstated - the result says so), and an output
impedance that changes through the edge.
"""
from __future__ import annotations

import numpy as np
from scipy.interpolate import CubicSpline

from fysa.sim.circuit import GROUND, Circuit
from fysa.prelayout.buffer import Buffer, linearise_driver, linearise_held, linearise_receiver
from fysa.prelayout.current_probes import CurrentProbes
from fysa.prelayout.dc import element_high, operating_point
from fysa.prelayout.netlist import Netlist, Source
from fysa.prelayout.stimulus import Pattern, bits_for, edge_train, ramp_edge, ramp_state

#: Harmonics solved without interpolating.
MAX_DIRECT = 6000
#: Interpolation error allowed over a whole waveform, as a share of the largest source swing.
INTERP_TOL = 1e-3


def k_shape(buf: Buffer):
    """The normalised edge (0 low -> 1 high) of a buffer's switching
    coefficients, as an :data:`~fysa.prelayout.stimulus.EdgeFn`."""
    def norm(rising: bool, t: np.ndarray) -> np.ndarray:
        sw = buf.rise if rising else buf.fall
        if sw is None:
            ramp = np.clip(t / 1e-9, 0.0, 1.0)
            return ramp if rising else 1.0 - ramp
        ku, kd = sw.at(t)
        parts = []
        lo_u, hi_u = buf.state_k(False)[0], buf.state_k(True)[0]
        lo_d, hi_d = buf.state_k(False)[1], buf.state_k(True)[1]
        if buf.pu is not None and abs(hi_u - lo_u) > 1e-6:
            parts.append((ku - lo_u) / (hi_u - lo_u))
        if buf.pd is not None and abs(hi_d - lo_d) > 1e-6:
            parts.append((kd - lo_d) / (hi_d - lo_d))
        if not parts:
            ramp = np.clip(t / 1e-9, 0.0, 1.0)
            return ramp if rising else 1.0 - ramp
        return np.mean(parts, axis=0)

    def edge(rising: bool, dts: np.ndarray, start: np.ndarray) -> np.ndarray:
        return norm(rising, dts)[None, :]
    return edge


def transfers(c: Circuit, freqs: np.ndarray, nodes: list[str], names: list[str],
              delay_s: float, spec: np.ndarray, swing_v: float,
              monitor: CurrentProbes | None = None) -> np.ndarray:
    """(F, nodes, names) transfer at the harmonics *freqs*, from the sources
    *names* to *nodes*; both engines use it. Up to MAX_DIRECT
    are all solved. Beyond that a subset is solved and the rest interpolated
    (with the bulk delay taken out), solving more wherever the interpolation
    is off by enough to show in the waveform.

    *spec* (F, names) is the sources' spectrum over the number of samples and
    *swing_v* the largest source swing, which sets the error allowed.
    It turns an error in the transfer into volts: a resonance matters where
    the sources drive it. An unterminated net under a short, slow pattern has
    resonances only a few harmonics wide, so a fixed grid can miss them."""
    F = len(freqs)
    if monitor is None and F <= MAX_DIRECT:
        return _pick(c.solve(freqs), nodes, names)
    n_currents = len(monitor.labels) if monitor is not None else 0
    out = np.zeros((F, len(nodes) + n_currents, len(names)), complex)
    turn = np.exp(2j * np.pi * freqs * delay_s)[:, None, None]
    weight = np.abs(spec)

    def solve(k: np.ndarray) -> None:
        # Bound dense matrix memory for whole extracted board paths.
        chunk = min(512, max(1, 2_000_000 // max(1, len(c.nodes))**2))
        for part in np.array_split(k, len(k) // 4096 + 1):
            if monitor is not None and monitor.progress is not None:
                monitor.progress("Solving circuit transfer functions")
            sol = c.solve(freqs[part], chunk=chunk)
            out[part, :len(nodes)] = _pick(sol, nodes, names)
            if monitor is not None:
                out[part, len(nodes):] = monitor.sample(sol, names)
            if F > MAX_DIRECT:
                out[part] *= turn[part]

    if F <= MAX_DIRECT:
        solve(np.arange(F))
        return out

    # Every harmonic near DC, where skin effect bends the transfer most, then
    # a grid fine enough for the ripple of the longest path's reflections.
    stride = F // (MAX_DIRECT // 2) + 1
    if delay_s:
        stride = min(stride, max(1, int(1.0 / (16 * delay_s * freqs[1]))))
    known = np.zeros(F, bool)
    known[:64] = known[::stride] = known[-1] = True
    solve(np.flatnonzero(known))
    # Intervals still to be checked, by their end harmonics.
    ends = np.flatnonzero(known)
    lo, hi = ends[:-1], ends[1:]
    budget = INTERP_TOL * swing_v
    while True:
        gap = hi - lo > 1
        lo, hi = lo[gap], hi[gap]
        if not len(lo):
            break
        mid = (lo + hi) // 2
        at = np.flatnonzero(known)
        guess = CubicSpline(at, out[at])(mid)
        solve(mid)
        known[mid] = True
        # Volts this interval could add if all its harmonics were this far off.
        peak = np.stack([weight[mid], weight[lo], weight[hi]]).max(axis=0)
        volts = 2 * (hi - lo) * (np.abs(out[mid] - guess) * peak[:, None, :]).sum(axis=2).max(axis=1)
        bad = volts > budget * (hi - lo) / F
        # A resonance can sit beside the midpoint, so take the neighbours too.
        near = bad.copy()
        near[1:] |= bad[:-1] & (lo[1:] == hi[:-1])
        near[:-1] |= bad[1:] & (lo[1:] == hi[:-1])
        lo, hi, mid = lo[near], hi[near], mid[near]
        lo, hi = np.sort(np.concatenate([lo, mid])), np.sort(np.concatenate([mid, hi]))
    at, rest = np.flatnonzero(known), np.flatnonzero(~known)
    if len(rest):
        out[rest] = CubicSpline(at, out[at])(rest)
    return out / turn


def _pick(sol, nodes: list[str], names: list[str]) -> np.ndarray:
    out = np.zeros((len(sol.freqs), len(nodes), len(names)), complex)
    for i, nd in enumerate(nodes):
        if nd == GROUND:
            continue
        for j, nm in enumerate(names):
            out[:, i, j] = sol.transfer(nd, nm)
    return out


def refine_transient_dc(c: Circuit, H: np.ndarray, df: float, nodes: list[str],
                        names: list[str], monitor: CurrentProbes) -> None:
    """Resolve slow poles even when a single-shot record is short.

    A uniform FFT grid samples a pole much slower than the first harmonic
    at DC only. Its inverse transform then contains the decaying tails of
    previous copies of the shot, even before the first edge. Replace the
    low-frequency part of the impulse response by numerical integration.
    Smoothly taper to the ordinary FFT over the first 16 bins. The
    correction is band-limited, so a small set of lag samples suffices.
    The two halves of the FFT represent positive and negative lags,
    respectively. For inputs supported on the first half this is linear
    convolution. Only transient mode needs this, not periodic eyes.
    """
    m = 2 * (len(H) - 1)
    k = min(16, m // 4)
    # Gauss integration over unit intervals in Fourier-bin units, refined
    # geometrically towards zero. O(200) extra solves irrespective of dt.
    edges = np.r_[0., np.geomspace(1e-7, 1., 8), np.arange(2, k + 1)]
    x, w = np.polynomial.legendre.leggauss(8)
    h = np.diff(edges)[:, None] / 2
    u = (edges[:-1, None] + h * (x + 1)).ravel()
    sol = c.solve(u * df, chunk=max(1, 2_000_000 // max(len(c.nodes), 1)**2))
    fine = np.concatenate([_pick(sol, nodes, names), monitor.sample(sol, names)], axis=1)
    bins = np.r_[u, np.arange(k + 1)]
    weight = np.r_[(w * h).ravel(), -0.5, -np.ones(k)]
    # Fold negative frequencies onto positive, including half weight for DC.
    z = np.clip((k - bins) / (0.8 * k), 0., 1.)
    weight *= (2. / m) * z**3 * (10. - 15.*z + 6.*z**2)
    grid = np.linspace(-.5, .5, 16 * k + 1)
    kernels = weight * np.exp(2j * np.pi * grid[:, None] * bins)
    lags = np.fft.fftfreq(m)
    for i in range(0, H.shape[1], 32):
        sl = slice(i, i + 32)
        low = np.concatenate([fine[:, sl], H[:k + 1, sl]], axis=0)
        # A frequency-independent transfer is an exact feedthrough, with
        # no tail. Subtraction also preserves the source current balance.
        low -= H[0, sl].real
        correction = np.einsum("tf,fps->tps", kernels, low).real
        delta = CubicSpline(grid, correction)(lags)
        H[:, sl] += np.fft.rfft(delta, axis=0)


def run_live(net: Netlist, pattern: Pattern, dt: float, *,
             switching: set[str] | None = None
             ) -> tuple[np.ndarray, dict[str, np.ndarray], list[str]]:
    """``(t, {node: v(t)}, notes)`` over one period of the pattern. With
    *switching* (driver block ids) only those drivers play the pattern -
    whatever their data - and every other driver is held low: a step
    response from those drivers alone."""

    def data_of(block: str, data: str) -> str:
        if switching is None:
            return data
        return "main" if block in switching else "quiet low"
    notes: list[str] = []
    c = Circuit(list(net.circuit.branches), list(net.circuit.blocks),
                list(net.circuit.sources), dict(net.circuit.nodes))
    sources: list[Source] = list(net.sources)
    waves: dict[str, np.ndarray] = {}
    n = int(round(pattern.period_s / dt))
    ui = pattern.ui_s
    if net.devices:
        op_hi = operating_point(net, True)
        op_lo = operating_point(net, False)
        clamped = []
        for d in net.devices:
            buf = d.buffer
            v_hi, v_lo = op_hi[d.node], op_lo[d.node]
            name = f"dev:{d.node}"
            if d.driving:
                hi_state, lo_state = (v_hi, v_lo) if d.polarity > 0 else (v_lo, v_hi)
                if d.data.startswith("quiet"):
                    # It holds one level in both DC solves: linearise there.
                    hold = element_high(d.data, d.polarity, True)
                    lin = linearise_held(buf, v_hi, hold)
                else:
                    lin = linearise_driver(buf, lo_state, hi_state)
                c.add_vsource(name, d.node, GROUND, z=lin.r_out)
                shape = k_shape(buf)
                span = lin.voc_high - lin.voc_low

                def edge(rising, dts, start, shape=shape, lo=lin.voc_low, span=span):
                    return lo + span * shape(rising, dts, start)
                waves[name] = edge_train(bits_for(pattern, data_of(d.block, d.data), d.variant), ui,
                                         dt, n, edge,
                                         ramp_state(lin.voc_low, lin.voc_high),
                                         delay_s=d.delay_s, invert=d.polarity < 0)[0]
            else:
                lin = linearise_receiver(buf, v_lo, v_hi)
                if lin.g > 0:
                    c.add_g(d.node, GROUND, lin.g)
                c.add_isource(name, d.node, GROUND)
                waves[name] = np.full(n, -lin.i_off)
                # Clamps conducting at either level make the chord a rough fit.
                for v in (v_lo, v_hi):
                    i, _ = buf.current(v)
                    if abs(float(i)) > 1e-3:
                        clamped.append(d.block)
        if clamped:
            notes.append("Live: clamps conduct at a DC level on "
                         + ", ".join(sorted(set(clamped)))
                         + "; the Accurate engine models them properly")
    for s in sources:
        if s.kind == "dc":
            waves[s.name] = np.full(n, s.v_low)
        else:
            waves[s.name] = edge_train(bits_for(pattern, data_of(s.block, s.data), s.variant),
                                       ui, dt, n,
                                       ramp_edge(s.v_low, s.v_high, s.rise_s, s.fall_s),
                                       ramp_state(s.v_low, s.v_high), delay_s=s.delay_s,
                                       invert=s.polarity < 0)[0]
    probe_nodes = sorted({nd for a, b in net.probes.values() for nd in (a, b)
                          if nd is not None})
    freqs = np.arange(n // 2 + 1) / pattern.period_s
    names = [s.name for s in c.sources]
    spec = np.zeros((len(freqs), len(names)), complex)
    for j, nm in enumerate(names):
        w = waves.get(nm)
        if w is not None:
            spec[:, j] = np.fft.rfft(w)
    swing = max((float(np.ptp(w)) for w in waves.values()), default=0.0)
    h = transfers(c, freqs, probe_nodes, names, net.delay_total_s, spec / n, swing)
    v = np.fft.irfft(np.einsum("fqs,fs->fq", h, spec), n, axis=0)
    t = np.arange(n) * dt
    out = {nd: v[:, i] for i, nd in enumerate(probe_nodes)}
    out[GROUND] = np.zeros(n)
    return t, out, notes
