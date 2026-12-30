"""Time-domain voltage in a finite, rectangular reference-plane pair.

The open-edge cosine modes, strip ports and static high-mode inductance are
those of :mod:`fysa.sim.plane`. Here the drive is prescribed current, and
the *loaded* modes are superposed for all aggressors before projecting them
onto the plane. Probes are open-circuit plane voltages, not the voltage at
the receiver on a neighbouring trace. This is a parallel-plate model, with
no vertical / radiating modes, slots or additional conductors.

For a causal transient the loss terms use the thick-copper surface impedance
and a broadband dielectric (log-distributed Debye poles, Dk at 1 GHz).
Evaluate the Laplace transform on a vertical line to suppress periodic
wrap-around, including the charge integrated on an unstitched plane pair.
The DC mode is never discarded. Cached linear current responses are reused
when only the waveform or observation points change.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np
from scipy.fft import irfft, next_fast_len, rfft

from fysa.sim.plane import C0, MU0, RHO_CU, PlanePair, _static_sum
from fysa.sim.returns import VIA_SHORT_OHM

Point = tuple[float, float]
Aggressors = dict[str, tuple[Point, np.ndarray]]
Cancel = Callable[[], bool] | None

_MAX_SHUNTS = 24
_MAX_MODES = 1200
_MAX_BINS = 4096


@dataclass(frozen=True)
class Capacitor:
    x_mm: float
    y_mm: float
    c_f: float
    esr_ohm: float = 0.015
    esl_h: float = 0.6e-9


@dataclass(frozen=True)
class Cavity:
    """Coordinates in mm from the (0, 0) corner of the overlap rectangle."""
    width_mm: float
    height_mm: float
    gap_mm: float
    dk: float
    source_mm: Point
    refs: tuple[str, str] = ("GND", "GND")
    tan_d: float = 0.02
    port_radius_mm: float = 0.2
    stitches_mm: tuple[Point, ...] = ()
    caps: tuple[Capacitor, ...] = ()


@dataclass
class CavityResult:
    time_s: np.ndarray
    probes_v: dict[str, np.ndarray]
    freq_hz: np.ndarray
    transfer_ohm: dict[str, np.ndarray]
    frame_time_s: np.ndarray
    x_mm: np.ndarray
    y_mm: np.ndarray
    voltage_v: np.ndarray                  # (frame, y, x), signed plane difference
    stitch_a: np.ndarray                   # (stitch, time), positive out of upper plane
    notes: list[str]
    cap_a: np.ndarray


@dataclass
class Comparison:
    name: str
    stitches_mm: tuple[Point, ...]
    caps: tuple[Capacitor, ...]
    peak_v: float
    rms_v: float
    peak_hz: float                         # largest local |Z| peak, or band maximum
    peak_ohm: float
    freq_hz: np.ndarray
    transfer_ohm: dict[str, np.ndarray]


def _check(cancel: Cancel) -> None:
    if cancel is not None and cancel():
        raise InterruptedError("Cavity analysis cancelled.")


def _point(c: Cavity, p: Point) -> Point:
    x, y = map(float, p)
    if not (0 <= x <= c.width_mm and 0 <= y <= c.height_mm):
        raise ValueError(f"Point ({x:g}, {y:g}) mm is outside the plane overlap.")
    return x, y


def _geometry(c: Cavity) -> Cavity:
    if not (0 < c.width_mm <= 5000 and 0 < c.height_mm <= 5000 and 0 < c.gap_mm <= 100
            and 1 <= c.dk <= 1000 and 0 <= c.tan_d < 0.2
            and 0 < 2 * c.port_radius_mm <= min(c.width_mm, c.height_mm)):
        raise ValueError("Check plane dimensions, port radius, dielectric constant and loss.")
    if len(c.refs) != 2 or not all(n and n.strip() for n in c.refs):
        raise ValueError("Identify both reference nets before analysing a layer change.")
    if c.stitches_mm and c.refs[0] != c.refs[1]:
        raise ValueError("A stitch would short different reference nets. Use a mounted capacitor.")
    if len(c.stitches_mm) + len(c.caps) > _MAX_SHUNTS:
        raise ValueError(f"Select up to {_MAX_SHUNTS} return elements for the cavity model.")
    for cap in c.caps:
        _point(c, (cap.x_mm, cap.y_mm))
        if not (0 < cap.c_f < math.inf and 0 <= cap.esr_ohm < math.inf
                and 0 <= cap.esl_h < math.inf):
            raise ValueError("Specify positive capacitance and non-negative ESR and ESL.")
    stitches = tuple(_point(c, p) for p in c.stitches_mm)
    if len(set(stitches)) != len(stitches) or c.source_mm in stitches:
        raise ValueError("Signal and stitching vias need distinct positions.")
    return replace(c, refs=tuple(c.refs), source_mm=_point(c, c.source_mm),
                   stitches_mm=stitches, caps=tuple(c.caps))


@dataclass
class _Run:
    time: np.ndarray
    sources: tuple[Point, ...]
    probes: dict[str, Point]
    nfft: int
    sigma: float
    f_max: float
    spectrum: np.ndarray                   # (frequency, drive), weighted current
    notes: list[str]


def _size(c: Cavity, f: float) -> tuple[int, int]:
    k = 3 * math.sqrt(c.dk) * f * 1e-3 / C0
    return int(k * c.width_mm) + 3, int(k * c.height_mm) + 3


def _prepare(c: Cavity, time_s: np.ndarray, current_a: np.ndarray,
             probes_mm: dict[str, Point], aggressors: Aggressors | None, f_max_hz: float) -> _Run:
    t = np.asarray(time_s, float)
    if t.ndim != 1 or not 3 <= t.size <= 500_000 or not np.isfinite(t).all():
        raise ValueError("Use 3–500,000 finite time samples for the cavity.")
    dt = (t[-1] - t[0]) / (len(t) - 1)
    if dt <= 0 or not np.allclose(np.diff(t), dt, rtol=1e-5, atol=1e-20):
        raise ValueError("Cavity analysis needs uniformly increasing time samples.")
    if not 0 < f_max_hz < math.inf:
        raise ValueError("Specify a positive, finite sweep limit.")
    extra = list((aggressors or {}).values())
    if len(extra) > 15 or len(probes_mm) > 64:
        raise ValueError("Select up to 16 aggressors and 64 observation points.")
    points = {n: _point(c, xy) for n, xy in probes_mm.items()} or {"At via": c.source_mm}
    src = (c.source_mm, *(_point(c, xy) for xy, _ in extra))
    if t.size * (len(src) + len(points) + _MAX_SHUNTS) > 10_000_000:
        raise ValueError("Shorten the time window or reduce the number of probes.")
    notes = ["Finite rectangular plane pair with open edges, prescribed currents and "
             "unloaded voltage probes. No receiver loading, splits or radiation."]
    # Keep the time transform causal, with about 12 e-folds of wrap suppression.
    f_max = min(f_max_hz, 0.5 / dt, C0 / (2e-3 * c.gap_mm * math.sqrt(c.dk)))
    while math.prod(_size(c, f_max)) > _MAX_MODES:
        f_max *= 0.9
    # Short time records still need enough transform bins in the band.
    if f_max * dt < 24 / 3e6:
        raise ValueError("The sample interval is too short for the cavity bandwidth. "
                         "Increase the sample interval or choose a smaller plane pair.")
    nfft = next_fast_len(max(6 * len(t), math.ceil(24 / (f_max * dt))), real=True)
    sigma = 12 / (nfft * dt)
    df = 1 / (nfft * dt)
    f_max = min(f_max, _MAX_BINS * df)
    if f_max < 0.999 * f_max_hz:
        notes.append(f"Cavity bandwidth limited to {f_max * 1e-9:.3g} GHz by sampling, "
                     "duration or plane dimensions.")
    nf = int(f_max / df) + 1
    win = np.exp(-sigma * dt * np.arange(2 * len(t)))
    # Holding the final value before fading avoids synthesising a falling edge
    # at the end of an unfinished step. Use a band-limited time response.
    win[len(t):] *= 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, len(t)))
    taper = 0.5 + 0.5 * np.cos(np.pi * np.clip((np.arange(nf) * df / f_max - 0.8) * 5, 0, 1))
    spectra = []
    for current in [current_a, *(i for _, i in extra)]:
        i = np.asarray(current, float)
        if i.shape != t.shape or not np.isfinite(i).all():
            raise ValueError("Every current must have one finite value per time sample.")
        spectra.append(rfft(np.pad(i, (0, len(t)), mode="edge") * win, n=nfft)[:nf] * taper)
    return _Run(t, src, points, nfft, sigma, f_max, np.column_stack(spectra), notes)


@dataclass
class _Ports:
    pair: PlanePair
    swap: bool
    xy_m: np.ndarray
    kx: np.ndarray
    ky: np.ndarray
    wx: np.ndarray
    wy: np.ndarray
    w2: np.ndarray
    phi: np.ndarray                        # (mode, drive/shunt)
    residual: np.ndarray                   # high-mode inductance (port, port)
    strip_m: float

    def basis(self, xy_m: np.ndarray) -> np.ndarray:
        px = self.wx[:, None] * np.cos(np.outer(self.kx, xy_m[:, 0]))
        py = self.wy[:, None] * np.cos(np.outer(self.ky, xy_m[:, 1]))
        return (px[:, None, :] * py[None, :, :]).reshape(len(self.w2), -1)

    def high(self, static: np.ndarray, phi: np.ndarray) -> np.ndarray:
        pp = self.pair
        low = (phi[1:].T / self.w2[1:]) @ self.phi[1:]
        return MU0 * pp.h_m / (pp.a_m * pp.b_m) * static - low / pp.c_f

    def observe(self, probes: dict[str, Point]) -> tuple[np.ndarray, np.ndarray]:
        obs = np.array(list(probes.values())) * 1e-3
        if self.swap:
            obs = obs[:, ::-1]
        phi = self.basis(obs)
        p = len(self.xy_m)
        # Only source-to-probe entries are needed. Bound the size of the
        # closed form's intermediate matrices when many victims are selected.
        rows = []
        for start in range(0, len(obs), 16):
            x, y = np.vstack([self.xy_m, obs[start:start + 16]]).T
            rows.append(_static_sum(self.pair, x, y, self.strip_m)[p:, :p])
        return phi, self.high(np.vstack(rows), phi)


@lru_cache(maxsize=12)
def _ports(c: Cavity, sources: tuple[Point, ...], f_max: float) -> _Ports:
    pts = [*sources, *c.stitches_mm, *((cap.x_mm, cap.y_mm) for cap in c.caps)]
    xy = np.asarray(pts) * 1e-3
    nx, ny = _size(c, f_max)
    a, b, h = c.width_mm * 1e-3, c.height_mm * 1e-3, c.gap_mm * 1e-3
    swap = a > b
    if swap:  # same strip orientation as plane.cavity_z
        a, b, nx, ny, xy = b, a, ny, nx, xy[:, ::-1]
    pp = PlanePair(" / ".join(c.refs), *c.refs, a, b, h, c.dk, c.tan_d, a * b * 1e6,
                   1.0, (a * 500, b * 500), 1.0)
    strip = c.port_radius_mm * 1e-3 * math.exp(1.5)
    kx, ky = np.arange(nx) * np.pi / a, np.arange(ny) * np.pi / b
    wx = np.where(kx > 0, math.sqrt(2), 1.0) * np.sinc(kx * strip / (2 * np.pi))
    wy = np.where(ky > 0, math.sqrt(2), 1.0)
    w2 = ((kx[:, None] ** 2 + ky[None, :] ** 2) * C0 ** 2 / c.dk).ravel()
    ports = _Ports(pp, swap, xy, kx, ky, wx, wy, w2, np.empty(0), np.empty(0), strip)
    ports.phi = ports.basis(xy)
    ports.residual = ports.high(_static_sum(pp, xy[:, 0], xy[:, 1], strip), ports.phi)
    return ports


def _weights(ports: _Ports, s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Impedance per mode and complex frequency multiplier for the static term."""
    pp = ports.pair
    hi, lo = 2 * np.pi * 1e12, 2 * np.pi * 1e4
    dielectric = 1 + 2 * pp.tan_d / np.pi * (np.log((s + hi) / (s + lo)) - math.log(1000))
    series = s + (2 / pp.h_m) * np.sqrt(s * RHO_CU / MU0)
    z = series[:, None] / pp.c_f / (ports.w2 + (s * dielectric * series)[:, None])
    return z, series


def _load_currents(c: Cavity, ports: _Ports, d: int, s: np.ndarray, modes: np.ndarray,
                   series: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return currents into the cavity and its spatially uniform voltage.

    Keep the uniform mode as a separate node. This avoids subtracting two
    gigaohm open-circuit impedances to obtain a milliohm stitched loop at DC.
    """
    k = len(ports.xy_m) - d
    if not k:
        return np.empty((len(s), 0, d), complex), np.repeat(modes[:, :1], d, axis=1)
    phi = ports.phi[1:]
    basis = (phi[:, d:, None] * phi[:, None, :]).reshape(len(phi), -1)
    z = (modes[:, 1:] @ basis).reshape(len(s), k, d + k)
    z += series[:, None, None] * ports.residual[d:]
    for j in range(len(c.stitches_mm)):
        z[:, j, d + j] += VIA_SHORT_OHM
    for j, cap in enumerate(c.caps, len(c.stitches_mm)):
        z[:, j, d + j] += cap.esr_ohm + cap.esl_h * s + 1 / (cap.c_f * s)
    a = np.ones((len(s), k + 1, k + 1), complex)
    a[:, :-1, :-1] = z[:, :, d:]
    a[:, -1, :-1] = -1
    a[:, -1, -1] = 1 / modes[:, 0]
    b = np.ones((len(s), k + 1, d), complex)
    b[:, :-1] = -z[:, :, :d]
    sol = np.linalg.solve(a, b)
    return sol[:, :-1], sol[:, -1]


def driving_impedance(cavity: Cavity, freq_hz: np.ndarray) -> np.ndarray:
    """Loaded return impedance at the signal via for positive frequencies.

    Choose a single modal cutoff for the geometry. Circuit simulations can
    request separate frequency chunks, which must all see the same model.
    Above this cutoff only the residual spreading inductance is included
    for higher modes.
    """
    c = _geometry(cavity)
    f = np.asarray(freq_hz, float)
    if f.ndim != 1 or not np.all(np.isfinite(f) & (f > 0)):
        raise ValueError("Driving-point frequencies must be finite and positive.")
    limit = min(20e9, C0 / (2e-3 * c.gap_mm * math.sqrt(c.dk)))
    while math.prod(_size(c, limit)) > _MAX_MODES:
        limit *= 0.9
    p = _ports(c, (c.source_mm,), limit)
    z = np.empty(len(f), complex)
    for start in range(0, len(f), 512):
        sl = slice(start, start + 512)
        s = 2j * np.pi * f[sl]
        modes, series = _weights(p, s)
        currents, common = _load_currents(c, p, 1, s, modes, series)
        current = np.column_stack([np.ones(len(s)), currents[:, :, 0]])
        spread = (modes[:, 1:] * p.phi[1:, 0]) @ p.phi[1:]
        spread += series[:, None] * p.residual[0]
        z[sl] = common[:, 0] + (spread * current).sum(axis=1)
    return z


@lru_cache(maxsize=6)
def _response(c: Cavity, sources: tuple[Point, ...], f_max: float, n: int,
              sigma: float, df: float) -> tuple[np.ndarray, np.ndarray]:
    """Frequency grid and shunt currents (into cavity) per injected ampere."""
    ports = _ports(c, sources, f_max)
    d = len(sources)
    k = len(ports.xy_m) - d
    if sigma:
        f = np.arange(n) * df
    else:
        f = f_max * np.unique(np.r_[np.geomspace(1e-5, 1, 321), np.arange(1, 1401) / 1400])
    loads = np.empty((len(f), k, d), dtype=complex)
    if k:
        for a in range(0, len(f), 512):
            sl = slice(a, a + 512)
            s = sigma + 2j * np.pi * f[sl]
            modes, series = _weights(ports, s)
            loads[sl], _ = _load_currents(c, ports, d, s, modes, series)
    return f, loads


def _coefficients(ports: _Ports, s: np.ndarray, current: np.ndarray
                  ) -> tuple[np.ndarray, np.ndarray]:
    modes, series = _weights(ports, s)
    modes *= current @ ports.phi.T
    return modes, series[:, None] * current


def _records(c: Cavity, run: _Run, cancel: Cancel):
    """Return frequency transfer, transient voltages, shunt currents, modal coefficients."""
    _check(cancel)
    p = _ports(c, run.sources, run.f_max)
    obs, high = p.observe(run.probes)
    n = len(run.spectrum)
    f, loads = _response(c, run.sources, run.f_max, 0, 0., 0.)
    drive = np.zeros((len(f), len(run.sources)), complex)
    drive[:, 0] = 1
    _check(cancel)
    modes, static = _coefficients(p, 2j * np.pi * f, np.hstack([drive, loads[:, :, 0]]))
    z = modes @ obs + static @ high.T
    _check(cancel)
    dt = run.time[1] - run.time[0]
    df = 1 / (dt * run.nfft)
    ft, loads = _response(c, run.sources, run.f_max, n, run.sigma, df)
    ret = (loads @ run.spectrum[:, :, None])[:, :, 0]
    modes, static = _coefficients(p, run.sigma + 2j * np.pi * ft,
                                  np.hstack([run.spectrum, ret]))
    spec = np.hstack([modes @ obs + static @ high.T, -ret])
    nt = len(run.time)
    volts = np.empty((nt, spec.shape[1]))
    # One inverse transform per probe or shunt. Explicitly truncate the
    # zero-padded tail before rescaling by the Laplace contour.
    for i in range(spec.shape[1]):
        volts[:, i] = irfft(spec[:, i], n=run.nfft)[:nt]
    volts *= np.exp(run.sigma * (run.time - run.time[0]))[:, None]
    _check(cancel)
    v = dict(zip(run.probes, volts.T, strict=False))
    return f, dict(zip(run.probes, z.T, strict=True)), v, volts[:, len(v):].T, modes, static


def _grid_static(p: _Ports, x: np.ndarray, y: np.ndarray, cancel: Cancel) -> np.ndarray:
    """Separable evaluation of plane._static_sum from each port to a grid.

    Builds a grid by ports block only. No Npixel by Npixel matrix, and the
    cosines along the rows are shared by every pixel in the same column.
    """
    a, b = p.pair.a_m, p.pair.b_m
    n = int(min(max(40 * a / (np.pi * p.strip_m), 50), 20000))
    k = np.arange(1, n + 1) * (np.pi / a)
    cx = np.cos(np.outer(k, x))
    g = b * np.sinc(k * p.strip_m / (2 * np.pi)) ** 2 / (k * (1 - np.exp(-2 * k * b)))
    data = []
    for xp, yp in p.xy_m:
        _check(cancel)
        # m=0 closed form and four method-of-images terms for m>=1.
        row = np.zeros((len(y), 1))
        terms = np.zeros((len(y), n))
        for d in (np.abs(y - yp), y + yp):
            t = np.pi * d[:, None] / b
            row += (b / np.pi)**2 * (np.pi**2 / 6 - np.pi * t / 2 + t**2 / 4)
            terms += np.exp(-np.outer(d, k)) + np.exp(-np.outer(2*b - d, k))
        z = row + (terms * (g * np.cos(k * xp))) @ cx
        data.append((z.T if p.swap else z).ravel())
    return np.column_stack(data)


def _grid_basis(p: _Ports, grid: tuple[int, int], cancel: Cancel
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Projection shared by the transient animation and steady-state cursor."""
    nx, ny = grid
    x = np.linspace(0, p.pair.b_m if p.swap else p.pair.a_m, nx)
    y = np.linspace(0, p.pair.a_m if p.swap else p.pair.b_m, ny)
    pts = np.column_stack([a.ravel() for a in np.meshgrid(x, y)])
    basis = p.basis(pts[:, ::-1] if p.swap else pts)
    stat = _grid_static(p, y, x, cancel) if p.swap else _grid_static(p, x, y, cancel)
    residual = p.high(stat, basis)
    return x * 1000, y * 1000, np.vstack([basis, residual.T])


@lru_cache(maxsize=1)
def _cursor_basis(c: Cavity, limit: float, grid: tuple[int, int]):
    """Only the latest coupon is retained while dragging the frequency cursor."""
    return _grid_basis(_ports(c, (c.source_mm,), limit), grid, None)


def resonance_map(cavity: Cavity, frequency_hz: float, *, grid: tuple[int, int] = (41, 25),
                  f_max_hz: float = 10e9) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """x (mm), y (mm), complex transfer impedance [y, x] for one ampere.

    Return paths, uniform mode and high-mode spreading terms match the time
    simulation. Pass the upper frequency of the displayed sweep as f_max_hz
    to keep precisely the same mode count as the probe curves.
    """
    c = _geometry(cavity)
    if not (0 < frequency_hz < math.inf and 0 < f_max_hz < math.inf):
        raise ValueError("Select a positive finite frequency for the resonance map.")
    if not (2 <= min(grid) <= max(grid) <= 256 and math.prod(grid) <= 8192):
        raise ValueError("Reduce the resonance map resolution.")
    limit = min(max(f_max_hz, frequency_hz), C0 / (2e-3 * c.gap_mm * math.sqrt(c.dk)))
    while math.prod(_size(c, limit)) > _MAX_MODES:
        limit *= .9
    p = _ports(c, (c.source_mm,), limit)
    if (len(p.w2) + len(p.xy_m)) * math.prod(grid) <= 2_000_000:
        x, y, basis = _cursor_basis(c, limit, grid)
    else:
        x, y, basis = _grid_basis(p, grid, None)
    s = np.array([2j * np.pi * frequency_hz])
    modes, series = _weights(p, s)
    loads, common = _load_currents(c, p, 1, s, modes, series)
    current = np.r_[1., loads[0, :, 0]]
    coeff = modes[0] * (p.phi @ current)
    coeff[0] = common[0, 0]
    # Avoid converting the entire real projection to complex on every drag.
    z = np.einsum("i,ij->j", np.r_[coeff, series[0] * current], basis)
    return x.copy(), y.copy(), z.reshape(len(y), len(x))


def _maps(p: _Ports, run: _Run, modes: np.ndarray, static: np.ndarray, grid: tuple[int, int],
          frames: np.ndarray, cancel: Cancel) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project only the requested frames, evaluated at the waveform sample times."""
    x, y, phi = _grid_basis(p, grid, cancel)
    nx, ny = grid
    shape = (len(frames), ny, nx)
    maps = np.empty(shape)
    # The truncated, real inverse FFT is a small matrix at sparse frame times.
    # The Nyquist bin, if present, has zero weight from the spectral taper.
    together = np.hstack([modes, static])
    for start in range(0, len(frames), 64):
        _check(cancel)
        sl = slice(start, start + 64)
        idx = frames[sl]
        kernel = np.exp((2j * np.pi / run.nfft) * np.outer(idx, np.arange(len(modes))))
        kernel *= 2.0 / run.nfft
        kernel[:, 0] *= 0.5
        coeff = (kernel @ together).real
        coeff *= np.exp(run.sigma * (run.time[idx] - run.time[0]))[:, None]
        maps[sl] = (coeff @ phi).reshape(len(idx), ny, nx)
    return x, y, maps


def solve_cavity(cavity: Cavity, time_s: np.ndarray, current_a: np.ndarray,
                 probes_mm: dict[str, Point], *, f_max_hz: float = 10e9,
                 grid: tuple[int, int] = (41, 25), max_frames: int = 201,
                 cancel: Cancel = None, aggressors: Aggressors | None = None) -> CavityResult:
    """Predict signed voltage between planes with the indicated return network.

    ``current_a`` and all optional ``aggressors={name: ((x,y), current_a)}``
    are signed currents into the upper plane on the same uniform time grid.
    ``transfer_ohm`` is the response to one ampere at the primary via alone.
    Maps and time traces include the superposition of *all* sources.
    """
    _check(cancel)
    c = _geometry(cavity)
    if not (2 <= min(grid) <= max(grid) <= 256 and math.prod(grid) <= 8192
            and 1 <= max_frames <= 1024 and math.prod(grid) * max_frames <= 4_000_000):
        raise ValueError("Reduce the map resolution or frame count (up to 4 million values).")
    run = _prepare(c, time_s, current_a, probes_mm, aggressors, f_max_hz)
    if any(s in c.stitches_mm for s in run.sources):
        raise ValueError("A return via cannot occupy a signal via.")
    f, z, v, currents, modes, static = _records(c, run, cancel)
    frames = np.rint(np.linspace(0, len(run.time)-1, min(len(run.time), max_frames))).astype(int)
    p = _ports(c, run.sources, run.f_max)
    x, y, maps = _maps(p, run, modes, static, grid, frames, cancel)
    if not c.stitches_mm:
        run.notes.append("No DC return. Sustained net current charges the floating planes.")
    n = len(c.stitches_mm)
    return CavityResult(run.time, v, f, z, run.time[frames], x, y, maps, currents[:n], run.notes,
                        currents[n:])


def _comparison(c: Cavity, name: str, run: _Run, cancel: Cancel) -> Comparison:
    f, z, v, *_ = _records(c, run, cancel)
    voltages = np.array(list(v.values()))
    magnitude = np.max(np.abs(list(z.values())), axis=0)
    peaks = np.flatnonzero((magnitude[1:-1] >= magnitude[:-2])
                           & (magnitude[1:-1] > magnitude[2:])) + 1
    k = peaks[np.argmax(magnitude[peaks])] if len(peaks) else np.argmax(magnitude)
    return Comparison(name, c.stitches_mm, c.caps, float(np.max(np.abs(voltages))),
                      float(np.sqrt(np.max(np.mean(voltages**2, axis=1)))),
                      float(f[k]), float(magnitude[k]), f, z)


def compare_stitches(cavity: Cavity, time_s: np.ndarray, current_a: np.ndarray,
                     probes_mm: dict[str, Point], *, radius_mm: float = 1.0,
                     min_radius_mm: float = 0.0,
                     custom_mm: Sequence[Point] | None = None, f_max_hz: float = 10e9,
                     cancel: Cancel = None, aggressors: Aggressors | None = None,
                     cap: Capacitor | None = None) -> list[Comparison]:
    """Compare replacement return patterns at identical current and bandwidth.

    For unlike nets only an explicitly supplied capacitor is tried. For like
    nets, optimise worst absolute probe voltage over a small search of rings
    and angles. These are candidate positions inside a rectangle, subject
    to layout clearance checks by the caller, never edits to a design.
    """
    _check(cancel)
    c = _geometry(cavity)
    run = _prepare(c, time_s, current_a, probes_mm, aggressors, f_max_hz)
    if any(s in c.stitches_mm for s in run.sources):
        raise ValueError("A return via cannot occupy a signal via.")
    out = [_comparison(c, "Original", run, cancel)]
    if c.refs[0] != c.refs[1]:
        if custom_mm:
            raise ValueError("Cannot add a stitching via between different reference nets.")
        out.append(_comparison(replace(c, caps=()), "No capacitors", run, cancel))
        if cap is not None:
            case = _geometry(replace(c, caps=(*c.caps, cap)))
            out.append(_comparison(case, "Add capacitor", run, cancel))
        return out
    if not 0 < radius_mm < math.inf:
        raise ValueError("Select a positive return via radius.")
    if not 0 <= min_radius_mm < math.inf:
        raise ValueError("Use a non-negative minimum radius for return vias.")
    if cap is not None:
        raise ValueError("Choose a capacitor between different reference nets.")
    out.append(_comparison(replace(c, stitches_mm=()), "No stitches", run, cancel))
    x, y = c.source_mm
    clearance = 2 * c.port_radius_mm
    minimum = max(clearance, min_radius_mm)
    requested = max(minimum, radius_mm)

    def valid(points: tuple[Point, ...]) -> bool:
        for j, (u, v) in enumerate(points):
            if not (c.port_radius_mm <= u <= c.width_mm - c.port_radius_mm
                    and c.port_radius_mm <= v <= c.height_mm - c.port_radius_mm):
                return False
            if any(math.dist((u, v), s) < minimum - 1e-9 for s in run.sources):
                return False
            if any(math.dist((u, v), s) < clearance - 1e-9 for s in points[:j]):
                return False
        return True

    if custom_mm is not None:
        case = _geometry(replace(c, stitches_mm=tuple(custom_mm)))
        if not valid(case.stitches_mm):
            raise ValueError("Check custom via spacing and clearance to the plane edges.")
        out.append(_comparison(case, "Custom", run, cancel))
    candidates = []
    for n in (1, 2, 4):
        baseline = False
        # Keep the requested radius as the first comparison. If the full
        # circle crosses an edge, try rotated arrangements including the
        # inward-facing single return and an edge-parallel pair.
        angles = [0., np.pi/4]
        if min(x, y, c.width_mm-x, c.height_mm-y) < requested + c.port_radius_mm:
            if n == 1:
                angles.extend([np.pi/2, np.pi, 1.5*np.pi])
            elif n == 2:
                angles.extend([np.pi/2, .75*np.pi])
        rings = dict.fromkeys((requested, max(minimum, 0.6 * requested)))
        for r, phase in ((r, a) for r in rings for a in angles):
            points = tuple((x + r * math.cos(t), y + r * math.sin(t))
                           for t in (2 * np.pi * np.arange(n) / n + phase))
            if not valid(points):
                continue
            case = replace(c, stitches_mm=points)
            label = "1 stitch" if n == 1 else f"{n} stitches"
            result = _comparison(case, label, run, cancel)
            candidates.append(result)
            if r == requested and not baseline:
                out.append(result)
                baseline = True
    if candidates:
        best = min(candidates, key=lambda r: (r.peak_v, r.rms_v, len(r.stitches_mm)))
        out.append(replace(best, name="Optimised"))
    return out
