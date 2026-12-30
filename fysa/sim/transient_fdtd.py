"""Small, self-contained Yee solver for the finite four-layer via experiment.

SI units internally. E components on cell edges, H on faces. The deliberately coarse
mesh and graded absorbing skirt keep the interactive simulation small. Unlike a
port-only solve this evolves six field components in air and throughout the board.
The rectangular plane ends are inside the air box, not in the absorber.
"""
from __future__ import annotations

import math

import numpy as np

from fysa.sim.plane import C0, EPS0, MU0
from fysa.transient import Transition


def _make_step(e, h, ce, cz, damp, ax, ay, az, dt, dx, dy, dz):
    """Precompute six pairs of forward/backward differences on flat views.

    A shift by one x, y or z index is a stride of 1, nx or nx*ny. Shifting the
    contiguous interior this way includes extra values on the outside faces.
    All six faces are zeroed immediately after *each* curl, before any of
    those wrapped values could reach an interior sample. Two work arrays are
    reused for every component on every step.
    """
    ex, ey, ez = e
    hx, hy, hz = h
    _, ny, nx = ex.shape
    x, y, z = 1, nx, nx * ny
    a = np.empty(ex.size - z, dtype="f")
    b = np.empty_like(a)
    sx, sy, sz = 1e3 / dx, 1e3 / dy, 1e3 / dz
    ch = dt / MU0

    def plan(dest, u, v, i, j, ci, cj, coefficient=None):
        forward = coefficient is None
        base = 0 if forward else z

        def at(w, offset=0):
            start = base + offset
            return w.ravel()[start:start + a.size]

        return (at(dest), at(u, i if forward else 0), at(u, 0 if forward else -i),
                at(v, j if forward else 0), at(v, 0 if forward else -j),
                np.float32(ci), np.float32(cj), None if forward else at(coefficient))

    magnetic = (plan(hx, ey, ez, z, y, ch * sz, ch * sy),
                plan(hy, ez, ex, x, z, ch * sx, ch * sz),
                plan(hz, ex, ey, y, x, ch * sy, ch * sx))
    electric = (plan(ex, hz, hy, y, z, sy, sz, ce),
                plan(ey, hx, hz, z, x, sz, sx, ce),
                plan(ez, hy, hx, x, y, sx, sy, cz))

    def curl(components):
        for dest, u1, u0, v1, v0, ci, cj, coefficient in components:
            np.subtract(u1, u0, out=a)
            np.multiply(a, ci, out=a)
            np.subtract(v1, v0, out=b)
            np.multiply(b, cj, out=b)
            np.subtract(a, b, out=a)
            if coefficient is not None:
                np.multiply(a, coefficient, out=a)
            dest += a

    def step():
        curl(magnetic)
        np.multiply(h, damp, out=h)
        curl(electric)
        np.multiply(ex, ax, out=ex)
        np.multiply(ey, ay, out=ey)
        np.multiply(ez, az, out=ez)

    return step


def _cell_centres(e, h, out_e, out_h):
    """Four like-directed edges for E and two opposite faces for H. All
    samples lie at the same half step when called."""
    ex, ey, ez = e
    hx, hy, hz = h
    out_e[..., 0] = (ex[:-1, :-1, :-1] + ex[1:, :-1, :-1]
                     + ex[:-1, 1:, :-1] + ex[1:, 1:, :-1]) * .25
    out_e[..., 1] = (ey[:-1, :-1, :-1] + ey[1:, :-1, :-1]
                     + ey[:-1, :-1, 1:] + ey[1:, :-1, 1:]) * .25
    out_e[..., 2] = (ez[:-1, :-1, :-1] + ez[:-1, 1:, :-1]
                     + ez[:-1, :-1, 1:] + ez[:-1, 1:, 1:]) * .25
    out_h[..., 0] = (hx[:-1, :-1, :-1] + hx[:-1, :-1, 1:]) * .5
    out_h[..., 1] = (hy[:-1, :-1, :-1] + hy[:-1, 1:, :-1]) * .5
    out_h[..., 2] = (hz[:-1, :-1, :-1] + hz[1:, :-1, :-1]) * .5


def simulate_fields(t: Transition, time_s, source_v, *, resistance=50., load=50.,
                    frames=121, progress=None, cancel=None, probes_mm=(), fine=False):
    """Thevenin drive, voltage measured relative to the launch/receive reference.
    A capacitor is a series RLC branch integrated at the E-step midpoint.
    """
    from fysa.solver3d.transient import FieldMovie, ProbeHistory

    t.validate()
    time_s, source_v = np.asarray(time_s, float), np.asarray(source_v, float)
    if (time_s.ndim != 1 or len(time_s) < 2 or source_v.shape != time_s.shape or
            not np.isfinite(time_s).all() or not np.isfinite(source_v).all()
            or time_s[0] != 0 or np.any(np.diff(time_s) <= 0)
            or not all(math.isfinite(v) and v > 0 for v in (resistance, load))
            or not 2 <= frames <= 250):
        raise ValueError("Check field sampling, port resistances and time interval.")
    w, h = t.width_mm, t.height_mm
    # Snap layer heights, choosing an integer number of cells in each outer gap.
    spacing = min(t.drill_mm, t.antipad_mm / 3, t.trace_mm) / (1.5 if fine else 1.)
    dx = w / max(10, round(w / spacing))
    dy = h / max(10, round(h / spacing))
    dz = min(t.top_mm, t.bottom_mm, t.gap_mm / 3, spacing) / (2 if fine else 1)
    nb, ng, nt = [max(1, round(d / dz)) for d in (t.bottom_mm, t.gap_mm, t.top_mm)]
    edge = 6
    nx, ny = round(w / dx) + 1, round(h / dy) + 1
    nz = nb + ng + nt + 1
    shape = (nz + 2 * edge, ny + 2 * edge, nx + 2 * edge)
    cells = math.prod(shape)
    dt = .94e-3 / (C0 * math.sqrt(dx**-2 + dy**-2 + dz**-2))
    steps = max(1, math.ceil(time_s[-1] / dt))
    if cells > 700000:
        raise ValueError(f"3D mesh needs {cells:,} cells. Limit is 700,000. Use a smaller "
                         "coupon, the coarse grid or the cavity solver.")
    limit = min(15000, 1_650_000_000 // cells)
    if steps > limit:
        raise ValueError(f"3D mesh needs {cells:,} cells × {steps:,} steps. "
                         f"Shorten duration to {math.floor(limit*dt*1e12)*.001:g} ns or less, "
                         "use a smaller coupon or choose the cavity solver.")
    dt = float(time_s[-1]) / steps
    frames = min(frames, steps, int(140e6 // (24 * (nx - 1) * (ny - 1) * (nz - 1))))
    if frames < 3:
        raise ValueError("Field window too small. Increase duration or reduce board size.")
    frame_steps = np.rint(np.linspace(1, steps, frames)).astype(int)
    source = np.interp((np.arange(steps) + .5) * dt, time_s, source_v)
    ix, iy = round(t.x_mm / dx) + edge, round(t.y_mm / dy) + edge
    bot, low, high, top = edge, edge + nb, edge + nb + ng, edge + nz - 1
    left, right = edge, edge + nx - 1
    if min(ix - left, right - ix, iy - edge, edge + ny - 1 - iy) < 3:
        raise ValueError("Move the signal via at least three mesh cells from each edge.")
    if not (t.antipad_mm >= t.drill_mm + max(dx, dy)):
        raise ValueError("The grid cannot resolve the antipad. Try the fine mesh.")
    x = (np.arange(shape[2]) - ix) * dx
    y = (np.arange(shape[1])[:, None] - iy) * dy
    r = np.hypot(x, y)
    xs, ys = slice(left, right + 1), slice(edge, edge + ny)
    core = slice(bot, top + 1), ys, xs
    # A graded impedance-matched loss in the surrounding air, backed by PEC.
    skirt = np.zeros(shape, 'f')
    for axis, n in enumerate(shape):
        q = np.arange(n)
        taper = np.maximum(0, 1 - np.minimum(q, n - 1 - q) / (edge - 1)) ** 3
        skirt += taper.reshape(tuple(n if i == axis else 1 for i in range(3)))
    damp = np.exp(-.75 * skirt)
    damp[:, :, (0, -1)] = damp[:, (0, -1), :] = damp[(0, -1), :, :] = 0
    er = np.ones(shape, 'f')
    er[core] = t.dk
    ezr = er.copy()
    ezr[top] = 1
    er[[bot, top], ys, xs] = (1 + t.dk) / 2
    # Loss tangent represented as a conductivity at 5 GHz.
    loss = np.exp(-dt * 2 * math.pi * 5e9 * t.tan_d)
    decay = damp * np.where(er > 1, loss, np.float32(1.)).astype('f')
    az = damp * np.where(ezr > 1, loss, np.float32(1.)).astype('f')
    ce, cz = (dt / EPS0) / er, (dt / EPS0) / ezr
    # Sheet tangential components live half a cell apart.
    for k, (offx, offy) in enumerate(((dx/2, 0.), (0., dy/2))):
        xx, yy = x + offx, y + offy
        dist = np.hypot(xx, yy)
        plane = dist >= t.antipad_mm / 2
        strip = np.abs(yy) <= t.trace_mm / 2
        pad = dist <= t.pad_mm / 2
        mask = np.ones(shape, 'f')
        for j, region in ((low, plane), (high, plane),
                          (top, pad | (strip & (xx <= 0))),
                          (bot, pad | (strip & (xx >= 0)))):
            mask[j, ys, xs] = ~region[ys, xs]
        if k == 0:
            ax = mask * decay
        else:
            ay = mask * decay
    signal = r <= t.drill_mm / 2
    az[bot:top, signal] = 0
    stitches = []
    for px, py in t.stitches:
        i, j = round(px/dx) + edge, round(py/dy) + edge
        if r[j, i] <= t.antipad_mm/2 or (i, j) in stitches:
            raise ValueError("Stitching detail is below the mesh resolution.")
        stitches.append((i, j))
        az[low:high, j, i] = 0

    e, h_field = np.zeros((2, 3, *shape), 'f')
    ez = e[2]
    hx, hy = h_field[:2]
    advance = _make_step(e, h_field, ce, cz, damp, ax, ay, az, dt, dx, dy, dz)
    # Each port is a vertical column of edges. Positive integrated E points
    # from positive terminal to local return. Trapezoidal resistance companion.
    branches = []
    occupied = set(stitches)
    for i, j, k0, k1, sign, ohms, cap, ind in (
            (left + 1, iy, high, top, -1, resistance, 0., 0.),
            (right - 1, iy, bot, low, 1, load, 0., 0.),
            *((round(px/dx) + edge, round(py/dy) + edge, low, high, 1, rs, c, ls)
              for px, py, c, rs, ls in t.caps)):
        if cap:
            if r[j, i] <= t.antipad_mm / 2 or (i, j) in occupied:
                raise ValueError("Move the capacitor away from the antipad or another return.")
            occupied.add((i, j))
        path = ez[k0:k1, j, i]
        gain = float(cz[k0, j, i]) / (dx * dy * 1e-6)
        length = (k1 - k0) * dz * 1e-3
        eq = ohms + gain * length / 2 + 2 * ind / dt + (dt / (2 * cap) if cap else 0.)
        branches.append((path, sign * dz * 1e-3, sign * gain, eq, cap, ind))
    ports = [(0., 0., 0.) for _ in branches]
    for px, py in probes_mm:
        if not (0 <= px <= w and 0 <= py <= h):
            raise ValueError("Probe is outside the finite board.")
    obs = [(round(px/dx) + edge, round(py/dy) + edge) for px, py in probes_mm]
    if any(r[j, i] < t.antipad_mm / 2 for i, j in obs):
        raise ValueError("Place the plane probe outside the signal antipad.")
    e_out = np.empty((frames, nz - 1, ny - 1, nx - 1, 3), 'f')
    h_out = np.empty_like(e_out)
    # Port and plane histories are small. Preserve every time step even
    # when a finer mesh reduces the number of field frames we can retain.
    v_out = np.empty((2 + len(obs), steps))
    probe_xy = np.asarray(obs, dtype=int).reshape(-1, 2)
    previous_plane = np.zeros(len(obs))
    currents = {k: np.empty(steps) for k in
                ("Port 1", "Port 2", "Via", *(f"Stitch {i+1}" for i in range(len(stitches))),
                 *(f"Cap {i+1}" for i in range(len(t.caps))))}
    # Integral of H around the dual face of a shorted z edge. Summing
    # adjacent faces cancels their shared sides for a wider conductor.
    mid = (high + low) // 2
    barrel_y, barrel_x = np.nonzero(signal)

    def upward(i, j):
        return ((hy[mid, j, i] - hy[mid, j, i-1]) * dy
                - (hx[mid, j, i] - hx[mid, j-1, i]) * dx) * 1e-3

    board_e, board_h = e[:, *core], h_field[:, *core]
    before = np.empty_like(board_e)
    frame = 0
    for step in range(1, steps + 1):
        if step % 16 == 1 and cancel and cancel():
            raise InterruptedError("Stopped")
        if progress and step % max(1, steps // 30) == 0:
            progress(f"Yee grid {nx} × {ny} × {nz}  •  {100*step//steps}%")
        record = step == frame_steps[frame]
        if record:
            before[:] = board_e
        advance()
        for k, (path, length_d, gain, eq, cap, ind) in enumerate(branches):
            prev, vcap, prev_i = ports[k]
            predicted = float(path.sum()) * length_d
            drive = source[step-1] if k == 0 else 0.
            current = (drive - (predicted + prev) / 2 - vcap + 2*ind/dt * prev_i) / eq
            path += gain * current
            ports[k] = (float(path.sum()) * length_d,
                        vcap + (dt * current / cap if cap else 0.), 2*current - prev_i)
            if k < 2:
                v_out[k, step-1] = .5 * (prev + ports[k][0])
                currents[f"Port {k+1}"][step-1] = current if k == 0 else -current
            else:
                currents[f"Cap {k-1}"][step-1] = -current
        if obs:
            plane = -dz * 1e-3 * ez[low:high, probe_xy[:,1], probe_xy[:,0]].sum(axis=0)
            v_out[2:, step-1] = .5 * (previous_plane + plane)
            previous_plane = plane
        currents["Via"][step-1] = -float(upward(barrel_x, barrel_y).sum())
        for k, (i, j) in enumerate(stitches):
            currents[f"Stitch {k+1}"][step-1] = upward(i, j)
        if record:
            # H and the branch currents live at the midpoint of the E step.
            before += board_e
            before *= .5
            _cell_centres(before, board_h, e_out[frame], h_out[frame])
            frame += 1
    if not np.isfinite(e_out).all() or not np.isfinite(h_out).all():
        raise ValueError("Field solution diverged. Check the ports and geometry.")
    names = ["Port 1", "Port 2", *(f"Planes {i+1}" for i in range(len(obs)))]
    history = ProbeHistory((np.arange(steps) + .5) * dt, dict(zip(names, v_out, strict=True)),
                           currents)
    idx = frame_steps - 1
    return FieldMovie(history.times_s[idx], (np.arange(nx-1) + .5)*dx,
                      (np.arange(ny-1) + .5)*dy, (np.arange(nz-1) + .5)*dz,
                      e_out, h_out, {k: v[idx] for k,v in history.volts.items()},
                      (f"Finite coupon • {nx} × {ny} × {nz} • Δt {dt*1e12:.3g} ps. "
                       "Fields interpolated to cell centres at the midpoint of each sampled step. "
                       "Perfect conductors, straight feeds, "
                       "absorbing air skirt. Check convergence before relying on amplitudes.",
                       f"Source {resistance:g} Ω, load {load:g} Ω. Snapped layer gaps "
                       f"{nt*dz:g} / {ng*dz:g} / {nb*dz:g} mm.",
                       "Port currents are positive out of the source and into the load. "
                       "Via current is positive downward, stitch and capacitor currents upward."),
                      {k: v[idx] for k,v in currents.items()}, history)
