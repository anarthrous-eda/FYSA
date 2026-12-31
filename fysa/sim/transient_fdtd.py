"""Small, self-contained Yee solver for the finite four-layer via experiment.

SI units internally. E components on cell edges, H on faces. The update holds the
voltage along each edge and the magnetomotive force along each dual edge, so cells of
any size use the same plain differences and all the geometry is in one coefficient per
sample. The mesh is fine at the edges of the feeds and round the vias and coarse over
the rest of the planes, with a graded absorbing skirt. Unlike a port-only solve this
evolves six field components in air and throughout the board. The rectangular plane
ends are inside the air box, not in the absorber.

Sizes narrower than a cell count in three ways:

* The feeds have a mesh line a third of a cell inside each edge and one two thirds
  outside, as in :mod:`fysa.solver3d.mesh`.
* Edges and faces partly covered by a pad, or partly inside an antipad, keep the
  open fraction of their length and area.
* The cells against a round barrel are scaled until its capacitance and inductance
  per length, in the plane of the board, are those of its real radius.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from fysa.sim.plane import C0, EPS0, MU0
from fysa.solver3d.mesh import _Axis
from fysa.transient import Transition

if TYPE_CHECKING:
    from fysa.solver3d.transient import FieldMovie

#: Cells over the outer dielectrics, the finest cell at a feed's edge against
#: the outer dielectric's height, and the coarse cell (mm): standard and finer.
_STANDARD, _FINE = (2, .5, .4), (3, 1 / 3, .25)
#: Air between the board's faces and the absorber (mm), which must stay clear of the
#: field round a feed, then the absorber's cells and the nepers lost crossing it once.
_AIR, _ABSORBER, _NEPERS = 1.2, 6, 3.
#: How far a feed's edges move in, in heights of the cells under it.
_LIFT = .1
#: The widest cell of the air and absorber (mm).
_WIDE = .5
#: The most cells, and cells x time steps.
_CELLS, _WORK, _STEPS = 1_200_000, 12_000_000_000, 40_000
#: Samples updated together.
_BLOCK = 32_768


def _make_step(e, h, chs, ces, damp, decays):
    """Precompute six pairs of forward/backward differences on flat views.

    A shift by one x, y or z index is a stride of 1, nx or nx*ny. Shifting the
    contiguous interior this way includes extra values on the outside faces.
    All six faces are zeroed with *each* curl, before any of those wrapped values
    could reach an interior sample: each component reads only the other field. The
    samples go in blocks that fit the processor's cache, through two work arrays.
    """
    ex, ey, ez = e
    hx, hy, hz = h
    _, ny, nx = ex.shape
    x, y, z = 1, nx, nx * ny
    count = ex.size - z
    a = np.empty(min(_BLOCK, count), dtype="f")
    b = np.empty_like(a)

    def plan(dest, u, v, i, j, coefficient, decay, forward):
        for base in range(0, count, _BLOCK):
            size = min(_BLOCK, count - base)
            start = base if forward else base + z

            def at(w, offset=0, start=start, size=size):
                return w.ravel()[start + offset:start + offset + size]

            yield (at(dest), at(u, i if forward else 0), at(u, 0 if forward else -i),
                   at(v, j if forward else 0), at(v, 0 if forward else -j),
                   at(coefficient), at(decay), a[:size], b[:size])

    blocks = [*plan(hx, ey, ez, z, y, chs[0], damp, True),
              *plan(hy, ez, ex, x, z, chs[1], damp, True),
              *plan(hz, ex, ey, y, x, chs[2], damp, True),
              *plan(ex, hz, hy, y, z, ces[0], decays[0], False),
              *plan(ey, hx, hz, z, x, ces[1], decays[1], False),
              *plan(ez, hy, hx, x, y, ces[2], decays[2], False)]

    def step():
        for dest, u1, u0, v1, v0, coefficient, decay, p, q in blocks:
            np.subtract(u1, u0, p)
            np.subtract(v1, v0, q)
            np.subtract(p, q, p)
            np.multiply(p, coefficient, p)
            np.add(dest, p, dest)
            np.multiply(dest, decay, dest)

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


def _surface_weights(z, low, high):
    """Reconstruct tangential H at each of the two sides of both PEC planes.

    On a locally flat perfect conductor E_t = H_n = 0. Ampere's law in the
    dielectric then gives dH_t/dn = 0 at the face. Fit H_t(d) = a + b*d²
    using the two closest cell centres *on that side*, at distances d1, d2.
    a = H1 + (H1 - H2)*d1²/(d2² - d1²). The approximation is less accurate
    right at edges and the antipad rim, where the field need not be smooth.
    """
    centres = (z[1:] + z[:-1]) / 2
    weights = {}
    for face, end in ((low, 0), (low, high), (high, low), (high, len(z) - 1)):
        if abs(end - face) < 2:
            continue  # Do not extrapolate across another copper layer.
        normal = 1 if end > face else -1
        i = face if normal > 0 else face - 1
        d1, d2 = centres[i] - z[face], centres[i + normal] - z[face]
        weights[i, normal] = float(d1**2 / (d2**2 - d1**2))
    return weights


def surface_current(movie: FieldMovie, frame: int, index: int, normal: int,
                    coverage: np.ndarray) -> np.ndarray:
    """K = n × H in A/m on one face. Reconstruct only the requested frame.

    Preserve the nearest exterior sample when the solver cannot supply a
    same-layer pair, including for openEMS node-interpolated recordings.
    """
    h = movie.h[frame, index, ..., :2]
    weight = movie.surface_weights.get((index, normal))
    if weight is not None:
        h = h + (h - movie.h[frame, index + normal, ..., :2]) * weight
    k = np.zeros_like(movie.h[frame, index])
    k[..., 0] = -normal * h[..., 1]
    k[..., 1] = normal * h[..., 0]
    k *= coverage[..., None]
    return k


def _skirt_out(a):
    """Air and then the absorber on both sides, in cells growing from the outermost one.
    Returns the lines, the number added on each side and each line's depth into the
    absorber, from 0 to 1."""
    def run(step):
        out = [0.]
        while out[-1] < _AIR:
            step = max(step, min(_WIDE, step * 1.35))
            out.append(out[-1] + step)
        clear = out[-1]
        for _ in range(_ABSORBER):
            out.append(out[-1] + step)
        out = np.array(out[1:])
        return out, np.clip((out - clear) / (out[-1] - clear), 0, 1), out[-1] - clear
    low, low_in, low_mm = run(a[1] - a[0])
    high, high_in, high_mm = run(a[-1] - a[-2])
    # The absorption per second at its outer face, for a cubic profile.
    peak = [4e3 * _NEPERS * C0 / v for v in (low_mm, high_mm)]
    return (np.concatenate([a[0] - low[::-1], a, a[-1] + high]), len(low), len(high),
            np.concatenate([peak[0] * low_in[::-1]**3, np.zeros(len(a)), peak[1] * high_in**3]))


def _mesh(t: Transition, fine: bool):
    """The mesh lines of the board, without the skirt, from its lower left corner."""
    layers, finest, coarse = _FINE if fine else _STANDARD
    cell = min(finest * min(t.top_mm, t.bottom_mm), t.trace_mm / 2.67)
    if fine:
        cell = min(cell, t.trace_mm / 4)
    coarse = max(coarse, cell)
    # The via needs its barrel, pad and antipad told apart.
    near = min(1.25 * cell, (t.antipad_mm - t.drill_mm) / 4) if fine else min(
        1.5 * cell, (t.antipad_mm - t.drill_mm) / 3)
    ax, ay = _Axis(0., t.width_mm, coarse), _Axis(0., t.height_mm, coarse)
    half = t.antipad_mm / 2
    for axis, centre in ((ax, t.x_mm), (ay, t.y_mm)):
        axis.size(centre - half, centre + half, near)
    ax.line(t.x_mm, near, 3)
    # The third of a cell allows for the field at the edge along the board, not for the
    # height of the cells there: another _LIFT of that leaves the closed form's impedance.
    inset = min(_LIFT * min(t.top_mm, t.bottom_mm) / layers, t.trace_mm / 8)
    for side in (-1, 1):
        ay.edge(t.y_mm + side * (t.trace_mm / 2 - inset), -side, cell, 3)
    post = min(coarse, t.drill_mm * (.75 if fine else 1.))
    for x, y in t.stitches:
        for axis, at in ((ax, x), (ay, y)):
            axis.line(at, post)
            axis.size(at, at, post)
    for x, y, *_ in t.caps:
        ax.line(x, coarse)
        ay.line(y, coarse)
    low, high = t.bottom_mm, t.bottom_mm + t.gap_mm
    az = _Axis(0., t.length_mm, coarse)
    az.line(low, 0., 9)
    az.line(high, 0., 9)
    az.size(0., low, t.bottom_mm / layers * 1.001)
    az.size(high, t.length_mm, t.top_mm / layers * 1.001)
    return ax.lines(), ay.lines(), az.lines()


def _post_scale(x, y, px, py, radius):
    """Which mesh columns stand for a round post, and how much to scale the cells
    against it. Solves the post's potential in the plane of the board: with the exact
    logarithm held some cells away, the flux into it must be the exact one."""
    from scipy.sparse import coo_array
    from scipy.sparse.linalg import spsolve

    i, j = int(np.argmin(abs(x - px))), int(np.argmin(abs(y - py)))
    px, py = float(x[i]), float(y[j])
    # The post stands on the nearest column, as the mesh has one within its radius.
    k = 6
    while x[min(i + k, len(x) - 1)] - px < 2 * radius and i + k < len(x) - 1:
        k += 1
    ii = np.arange(max(1, i - k), min(len(x) - 1, i + k + 1))
    jj = np.arange(max(1, j - k), min(len(y) - 1, j + k + 1))
    gx, gy = np.meshgrid(x[ii] - px, y[jj] - py)
    rho = np.hypot(gx, gy)
    dual_x, dual_y = np.gradient(x)[ii], np.gradient(y)[jj]
    n = np.arange(rho.size).reshape(rho.shape)
    pairs = [(n[:, :-1].ravel(), n[:, 1:].ravel(), (dual_y[:, None] / np.diff(x[ii])).ravel()),
             (n[:-1].ravel(), n[1:].ravel(), (dual_x / np.diff(y[jj])[:, None]).ravel())]
    a, b, g = (np.concatenate(v) for v in zip(*pairs, strict=True))
    rim = np.zeros(rho.shape, bool)
    rim[[0, -1]] = rim[:, [0, -1]] = True
    rim = rim.ravel()

    def flux(inside, scale):
        """The flux into the post against the exact one."""
        cond = np.where(inside[a] != inside[b], g * scale, g)
        rows = np.concatenate([a, b, a, b])
        cols = np.concatenate([b, a, a, b])
        lap = coo_array((np.concatenate([-cond, -cond, cond, cond]), (rows, cols)),
                        shape=(rho.size, rho.size)).tocsr()
        v = np.where(rim, np.log(np.maximum(rho.ravel(), 1e-12) / radius), 0.)
        free = ~(rim | inside)
        v[free] = spsolve(lap[free][:, free].tocsc(), -(lap[free][:, rim] @ v[rim]))
        return float(-(lap @ v)[inside].sum()) / (2 * math.pi)

    best = None
    for reach in np.unique(np.round(rho[rho <= max(1.6 * radius, 1e-9)], 9)):
        inside = (rho <= reach + 1e-9).ravel()
        if (inside & rim).any():
            break
        miss = abs(math.log(max(flux(inside, 1.), 1e-6)))
        if best is None or miss < best[0]:
            best = miss, inside
    if best is None:
        raise ValueError("Move the via further from the board edge.")
    inside, lo, hi = best[1], .15, 6.
    for _ in range(24):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if flux(inside, mid) < 1 else (lo, mid)
    where = inside.reshape(rho.shape)
    return [(int(ii[q]), int(jj[p])) for p, q in zip(*np.nonzero(where), strict=True)
            ], math.sqrt(lo * hi)


def _open_fractions(inside, x, y):
    """How much of each x edge, y edge and face between them is outside *inside*."""
    s = (np.arange(16) + .5) / 16
    xs, ys = x[:-1, None] + np.diff(x)[:, None] * s, y[:-1, None] + np.diff(y)[:, None] * s
    along_x = 1 - inside(xs[None], y[:, None, None]).mean(-1)
    along_y = 1 - inside(x[None, :, None], ys[:, None, :]).mean(-1)
    face = 1 - inside(xs[None, :, None, ::2], ys[:, None, ::2, None]).mean((-1, -2))
    return along_x, along_y, face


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
    bx, by, bz = _mesh(t, fine)
    coarse = float(max(np.diff(bx).max(), np.diff(by).max()))
    (x, left, _, lost_x), (y, near, _, lost_y), (z, bot, _, lost_z) = (
        _skirt_out(v) for v in (bx, by, bz))
    nx, ny, nz = len(bx), len(by), len(bz)
    shape = (len(z), len(y), len(x))
    cells = math.prod(shape)
    if cells > _CELLS:
        raise ValueError(f"3D mesh needs {cells:,} cells. Limit is {_CELLS:,}. Use a smaller "
                         "coupon, the coarse grid or the cavity solver.")
    top = bot + nz - 1
    low = int(np.argmin(abs(z - t.bottom_mm)))
    high = int(np.argmin(abs(z - t.bottom_mm - t.gap_mm)))
    right = left + nx - 1
    if min(t.x_mm, w - t.x_mm, t.y_mm, h - t.y_mm) < max(
            t.antipad_mm, t.pad_mm, t.trace_mm) / 2 + 2 * float(np.diff(by).min()):
        raise ValueError("Move the signal via further from the board edges.")
    xs, ys = slice(left, right + 1), slice(near, near + ny)
    core = slice(bot, top + 1), ys, xs

    # The round posts: the mesh columns of each and the scale of the cells against it.
    barrel, k = _post_scale(x, y, t.x_mm, t.y_mm, t.drill_mm / 2)
    posts = [(barrel, k, bot, top)]
    taken = set(barrel)
    for px, py in t.stitches:
        columns, k = _post_scale(x, y, px, py, t.drill_mm / 2)
        if taken.intersection(columns) or any(
                math.hypot(x[i] - t.x_mm, y[j] - t.y_mm) <= t.antipad_mm / 2
                for i, j in columns):
            raise ValueError("Return via overlaps the antipad or another via.")
        taken.update(columns)
        posts.append((columns, k, low, high))
    dx, dy, dz = np.diff(x), np.diff(y), np.diff(z)
    # The Courant limit of the smallest cells, and of the scaled ones at each post.
    rate = float(dx.min()**-2 + dy.min()**-2 + dz.min()**-2)
    for columns, k, *_ in posts:
        i, j = np.array(columns).T
        local = (min(dx[i.min() - 1:i.max() + 1])**-2 + min(dy[j.min() - 1:j.max() + 1])**-2
                 + dz.min()**-2)
        rate = max(rate, float(local) * max(k, 1 / k))
    dt = .95e-3 / (C0 * math.sqrt(rate))
    steps = max(1, math.ceil(time_s[-1] / dt))
    limit = min(_STEPS, _WORK // cells)
    if steps > limit:
        raise ValueError(f"3D mesh needs {cells:,} cells × {steps:,} steps. "
                         f"Shorten duration to {math.floor(limit*dt*1e12)*.001:g} ns or less, "
                         "use a smaller coupon or choose the cavity solver.")
    dt = float(time_s[-1]) / steps
    frames = min(frames, steps, int(200e6 // (24 * (nx - 1) * (ny - 1) * (nz - 1))))
    if frames < 3:
        raise ValueError("Field window too small. Increase duration or reduce board size.")
    frame_steps = np.rint(np.linspace(1, steps, frames)).astype(int)
    source = np.interp((np.arange(steps) + .5) * dt, time_s, source_v)

    # Lengths (m) of the edges and of the dual edges through each mesh line.
    def dual(d):
        return np.concatenate([d[:1], (d[1:] + d[:-1]) / 2, d[-1:]]) * 1e-3

    lx, ly, lz = (np.append(d, d[-1]) * 1e-3 for d in (dx, dy, dz))
    mx, my, mz = dual(dx), dual(dy), dual(dz)
    ch = dt / MU0
    chs = [np.broadcast_to(v, shape).astype("f") for v in (
        ch * mx / (ly[:, None] * lz[:, None, None]),
        ch * my[:, None] / (lx * lz[:, None, None]),
        ch * mz[:, None, None] / (lx * ly[:, None]))]

    # Permittivity and loss of each cell, the loss tangent as a conductivity at 5 GHz.
    # The average over the four cells round an edge is weighted by their areas.
    def inside(lines, size):
        middle = lines + np.append(np.diff(lines), 0.) / 2
        return (middle > 0) & (middle < size)

    board = (inside(z, t.length_mm)[:, None, None] & inside(y, h)[:, None] & inside(x, w))

    def round_edge(cell, axes):
        for axis, d in axes:
            size = np.append(d, 0.).reshape(tuple(-1 if q == axis else 1 for q in range(3)))
            weighted = cell * size
            before = np.roll(weighted, 1, axis)
            both = size + np.roll(size, 1, axis)
            cell = (weighted + before) / both
        return cell

    ces, decays = [], []
    share = [round_edge(board.astype(float), axes) for axes in (
        ((0, dz), (1, dy)), ((0, dz), (2, dx)), ((1, dy), (2, dx)))]
    damp = np.exp(-dt * (lost_x + lost_y[:, None] + lost_z[:, None, None])).astype("f")
    damp[:, :, (0, -1)] = damp[:, (0, -1), :] = damp[(0, -1), :, :] = 0
    for part, length, area in zip(share, (lx, ly[:, None], lz[:, None, None]), (
            my[:, None] * mz[:, None, None], mx * mz[:, None, None], mx * my[:, None]),
            strict=True):
        er = 1 + (t.dk - 1) * part
        ces.append((dt / EPS0 * length / area / er).astype("f"))
        loss = np.exp(-dt * 2 * math.pi * 5e9 * t.tan_d * t.dk * part / er)
        decays.append((damp * loss).astype("f"))

    # Copper sheets. The feeds cover whole edges, between the mesh lines inside them.
    vx, vy = x[xs], y[ys]
    on = abs(vy - t.y_mm) <= t.trace_mm / 2
    along = (vx[1:] + vx[:-1]) / 2
    between = on[1:] & on[:-1]

    def disc(diameter):
        return lambda px, py: (np.hypot(px - t.x_mm, py - t.y_mm) <= diameter / 2)

    def outside_disc(diameter):
        return lambda px, py: (np.hypot(px - t.x_mm, py - t.y_mm) > diameter / 2)

    for level, copper, feed in (
            (low, outside_disc(t.antipad_mm), None), (high, outside_disc(t.antipad_mm), None),
            (top, disc(t.pad_mm), -1), (bot, disc(t.pad_mm), 1)):
        fx, fy, face = _open_fractions(copper, vx, vy)
        if feed is not None:
            fx[on[:, None] & ((along - t.x_mm) * feed >= 0)] = 0
            fy[between[:, None] & ((vx - t.x_mm) * feed >= 0)] = 0
            face[between[:, None] & ((along - t.x_mm) * feed >= 0)] = 0
        # Never less open than half its widest edge, which keeps the time step.
        widest = np.maximum(np.maximum(fx[1:], fx[:-1]), np.maximum(fy[:, 1:], fy[:, :-1]))
        face = np.where(widest > 0, np.maximum(face, widest / 2), 1.)
        ces[0][level, ys, left:right] *= fx.astype("f")
        ces[1][level, near:near + ny - 1, xs] *= fy.astype("f")
        chs[2][level, near:near + ny - 1, left:right] /= face.astype("f")

    # Posts: no field along them, and scaled cells on every edge that ends on one.
    for columns, k, k0, k1 in posts:
        chosen = set(columns)
        for i, j in columns:
            decays[2][k0:k1, j, i] = 0
            for n, m, coefficient, normal, at in (
                    (i - 1, j, ces[0], chs[1], (j, i - 1)), (i + 1, j, ces[0], chs[1], (j, i)),
                    (i, j - 1, ces[1], chs[0], (j - 1, i)), (i, j + 1, ces[1], chs[0], (j, i))):
                if (n, m) in chosen:
                    coefficient[k0:k1 + 1, *at] = 0
                    normal[k0:k1, *at] = 0
                else:
                    coefficient[k0 + 1:k1, *at] /= k
                    normal[k0:k1, *at] *= k

    e, h_field = np.zeros((2, 3, *shape), 'f')
    ez = e[2]
    hx, hy = h_field[:2]
    advance = _make_step(e, h_field, chs, ces, damp, decays)
    # Each port is a set of vertical columns of edges across the feed, in parallel.
    # Positive voltage points from positive terminal to local return. Trapezoidal
    # resistance companion.
    branches = []
    feed_lines = [int(j) + near for j in np.nonzero(on)[0]]
    count = len(feed_lines)
    for i, k0, k1, sign, ohms in ((left + 1, high, top, -1, resistance),
                                  (right - 1, bot, low, 1, load)):
        branches += [(i, j, k0, k1, sign, ohms * count, 0., 0.) for j in feed_lines]
    for px, py, c, rs, ls in t.caps:
        i, j = int(np.argmin(abs(x - px))), int(np.argmin(abs(y - py)))
        if math.hypot(x[i] - t.x_mm, y[j] - t.y_mm) <= t.antipad_mm / 2 or (i, j) in taken:
            raise ValueError("Move the capacitor away from the antipad or another return.")
        taken.add((i, j))
        branches.append((i, j, low, high, 1, rs, c, ls))
    for n, (i, j, k0, k1, sign, ohms, cap, ind) in enumerate(branches):
        gain = ces[2][k0:k1, j, i].copy()
        eq = ohms + float(gain.sum()) / 2 + 2 * ind / dt + (dt / (2 * cap) if cap else 0.)
        branches[n] = (ez[k0:k1, j, i], sign, sign * gain, eq, cap, ind)
    ports = [(0., 0., 0.) for _ in branches]
    # The voltage between the planes at a probe, between the four mesh lines round it.
    obs = []
    for px, py in probes_mm:
        if not (0 <= px <= w and 0 <= py <= h):
            raise ValueError("Probe is outside the finite board.")
        if math.hypot(px - t.x_mm, py - t.y_mm) < t.antipad_mm / 2:
            raise ValueError("Place the plane probe outside the signal antipad.")
        i = min(max(int(np.searchsorted(x, px)) - 1, left), right - 1)
        j = min(max(int(np.searchsorted(y, py)) - 1, near), near + ny - 2)
        u, v = (px - x[i]) / dx[i], (py - y[j]) / dy[j]
        obs.append((i, j, np.array([[(1-u)*(1-v), u*(1-v)], [(1-u)*v, u*v]])))
    e_out = np.empty((frames, nz - 1, ny - 1, nx - 1, 3), 'f')
    h_out = np.empty_like(e_out)
    # Port and plane histories are small. Preserve every time step even
    # when a finer mesh reduces the number of field frames we can retain.
    v_out = np.empty((2 + len(obs), steps))
    previous_plane = np.zeros(len(obs))
    currents = {k: np.empty(steps) for k in
                ("Port 1", "Port 2", "Via", *(f"Stitch {i+1}" for i in range(len(t.stitches))),
                 *(f"Cap {i+1}" for i in range(len(t.caps))))}
    # The magnetomotive force round the dual face of a shorted z edge. Summing
    # adjacent faces cancels their shared sides for a wider conductor.
    mid = (high + low) // 2
    # The first of each port's branches, with the count over which it is shared.
    ends = ((0, slice(0, count)), (1, slice(count, 2 * count)))
    columns = [tuple(np.array(c).T) for c, *_ in posts]

    def upward(ij):
        i, j = ij
        return float((hy[mid, j, i] - hy[mid, j, i-1]
                      - hx[mid, j, i] + hx[mid, j-1, i]).sum())

    board_e, board_h = e[:, *core], h_field[:, *core]
    before = np.empty_like(board_e)
    # From the voltages and forces along the edges to fields.
    to_e = [1 / lx[xs], 1 / ly[ys][:, None], 1 / lz[bot:top + 1][:, None, None]]
    to_h = [1 / mx[xs], 1 / my[ys][:, None], 1 / mz[bot:top + 1][:, None, None]]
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
        amps = np.empty(len(branches))
        volts = np.empty(len(branches))
        for k, (path, sign, gain, eq, cap, ind) in enumerate(branches):
            prev, vcap, prev_i = ports[k]
            predicted = float(path.sum()) * sign
            drive = source[step-1] if k < count else 0.
            current = (drive - (predicted + prev) / 2 - vcap + 2*ind/dt * prev_i) / eq
            path += gain * current
            now = float(path.sum()) * sign
            ports[k] = (now, vcap + (dt * current / cap if cap else 0.), 2*current - prev_i)
            amps[k], volts[k] = current, .5 * (prev + now)
        for k, those in ends:
            v_out[k, step-1] = volts[those].mean()
            currents[f"Port {k+1}"][step-1] = amps[those].sum() * (1 if k == 0 else -1)
        for k, current in enumerate(amps[2 * count:]):
            currents[f"Cap {k+1}"][step-1] = -current
        if obs:
            plane = np.array([-float((ez[low:high, j:j+2, i:i+2].sum(axis=0) * weight).sum())
                              for i, j, weight in obs])
            v_out[2:, step-1] = .5 * (previous_plane + plane)
            previous_plane = plane
        currents["Via"][step-1] = -upward(columns[0])
        for k, ij in enumerate(columns[1:]):
            currents[f"Stitch {k+1}"][step-1] = upward(ij)
        if record:
            # H and the branch currents live at the midpoint of the E step.
            before += board_e
            before *= .5
            _cell_centres([v * k for v, k in zip(before, to_e, strict=True)],
                          [v * k for v, k in zip(board_h, to_h, strict=True)],
                          e_out[frame], h_out[frame])
            frame += 1
    if not np.isfinite(e_out).all() or not np.isfinite(h_out).all():
        raise ValueError("Field solution diverged. Check the ports and geometry.")
    names = ["Port 1", "Port 2", *(f"Planes {i+1}" for i in range(len(obs)))]
    history = ProbeHistory((np.arange(steps) + .5) * dt, dict(zip(names, v_out, strict=True)),
                           currents)
    idx = frame_steps - 1
    x_mm, y_mm, z_mm = ((v[1:] + v[:-1]) / 2 for v in (bx, by, bz))
    return FieldMovie(history.times_s[idx], x_mm, y_mm, z_mm,
                      e_out, h_out, {k: v[idx] for k,v in history.volts.items()},
                      (f"Finite coupon • {nx} × {ny} × {nz} • Δt {dt*1e12:.3g} ps. "
                       "Fields interpolated to cell centres at the midpoint of each sampled step. "
                       "Perfect conductors, straight feeds, "
                       "absorbing air skirt. Check convergence before relying on amplitudes.",
                       "Sheet current uses tangential H on the selected side, extrapolated "
                       "to the plane when two cells fit. Edge peaks are mesh sensitive.",
                       f"Source {resistance:g} Ω, load {load:g} Ω. Cells from "
                       f"{min(dx.min(), dy.min(), dz.min()):.2g} to {coarse:.2g} mm.",
                       "Port currents are positive out of the source and into the load. "
                       "Via current is positive downward, stitch and capacitor currents upward."),
                      {k: v[idx] for k,v in currents.items()}, history,
                      surface_weights=_surface_weights(bz, low - bot, high - bot))
