"""A rail's plane pair as a resonant cavity: TYSA's own PDN estimate.

The impedance between points on a pair of parallel planes is the classic
cavity model (Okoshi; Lei, Techentin and Gilbert, 1999) for a rectangle
``a x b`` with spacing ``h``::

    Z_ij(w) = jw mu h / (a b) * sum_mn phi_mn(i) phi_mn(j) / (k_mn^2 - k^2)

    phi_mn(i) = e_m e_n cos(m pi x_i / a) cos(n pi y_i / b) sinc(m pi w_p / 2a)
    k_mn^2    = (m pi / a)^2 + (n pi / b)^2,  e_0 = 1, e_m = sqrt(2)
    k^2       = w^2 mu eps (1 - j (tan d + delta_s / h))

The (0, 0) term is the plane capacitance; the others give the spreading
inductance between points, which grows with their distance, and the plane
resonances. A port is a strip carrying uniform current, of width
``w_p = r e^1.5`` (``r`` the port radius): a strip's geometric mean distance
from itself is ``w e^-1.5``, so its equivalent radius is ``r`` and, far from
the edges, the loop inductance between two ports is
``mu0 h / pi * ln(d / r)``, the textbook infinite-plane value (to 0.2 % on a
large plane; checked in the tests). The (0, 0) mode has dielectric loss
only: it carries no current along the planes.

The double sum converges slowly, so it is split. Modes up to about 1.5 times
the highest frequency's wavenumber are summed exactly (the resonances). The
rest are summed once as a frequency-independent inductance, using the closed
form of the sum over ``n``::

    sum_n e_n^2 cos(n pi y_i / b) cos(n pi y_j / b) / (k_x^2 + (n pi / b)^2)
        = b / (2 k_x) [cosh(k_x (b - |y_i - y_j|)) + cosh(k_x (b - y_i - y_j))]
          / sinh(k_x b)

which leaves one series over ``m`` (and a closed-form ``m = 0`` row).

The rail's network puts the regulator (R + jwL) and every decoupling
capacitor (ESR + jw ESL + 1/jwC) on their ports, and leaves the drivers and
the victim end open: ``Z_net = (I + Z Y)^-1 Z``. It is solved once per rail
on a frequency grid and interpolated.

What it leaves out: the plane pair is one rectangle with the overlap's area
and proportions (cut-outs, splits and other layers' copper are not
modelled); a part's port sits at its pins on the rail; via inductance above
the planes is in each capacitor's mounted ESL; the regulator is a point.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

MU0 = 4e-7 * math.pi
EPS0 = 8.8541878128e-12
C0 = 299_792_458.0
RHO_CU = 1.72e-8

#: Exact low modes kept (above this the highest frequency is reduced).
MAX_LOW_MODES = 2500
#: Caps are merged by position above this many (one port per cluster).
MAX_CAP_PORTS = 80
#: Frequency grid the network is solved on.
GRID_POINTS = 160
#: Pairs of ports farther apart than this (mm, along the series' closed-form
#: side) need no more terms of the slow series past the point where e^-20 is
#: reached; nearer pairs are summed to the end.
CONVERGED_MM = 5.0
#: Smallest rail / ground overlap treated as a plane pair (mm^2); below it
#: (pads and short pours over ground) the rail is one point.
MIN_PLANE_MM2 = 100.0


@dataclass
class PlanePair:
    """The rectangle standing in for a rail's plane pair, and how board
    coordinates (mm) map onto it (metres)."""
    rail: str
    rail_layer: str
    return_layer: str
    a_m: float
    b_m: float
    h_m: float
    dk: float
    tan_d: float
    area_mm2: float
    fill: float                       # overlap area / its bounding box
    centre_mm: tuple[float, float]
    scale: float                      # board mm -> rectangle mm

    def to_rect(self, x_mm: float, y_mm: float) -> tuple[float, float, bool]:
        """``(x, y, clipped)`` in metres on the rectangle."""
        cx, cy = self.centre_mm
        x = ((x_mm - cx) * self.scale) * 1e-3 + self.a_m / 2
        y = ((y_mm - cy) * self.scale) * 1e-3 + self.b_m / 2
        xc = min(max(x, 0.0), self.a_m)
        yc = min(max(y, 0.0), self.b_m)
        return xc, yc, (xc != x or yc != y)

    @property
    def c_f(self) -> float:
        return EPS0 * self.dk * self.a_m * self.b_m / self.h_m

    def describe(self) -> str:
        return (f"plane pair {self.rail_layer}/{self.return_layer} "
                f"({self.a_m * 1e3:.0f} × {self.b_m * 1e3:.0f} mm, "
                f"{self.h_m * 1e3:.3g} mm, Dk {self.dk:.2f})")


def find_plane_pair(board, rail: str, copper) -> PlanePair | None:
    """The rail's largest copper that faces ground copper on an adjacent
    layer, as a :class:`PlanePair`; ``None`` when the rail has no such
    overlap of at least :data:`MIN_PLANE_MM2` (a rail routed as traces, or
    only pads over ground)."""
    if copper is None:
        return None
    st = board.stackup
    order = [c.layer_id for c in st.copper]
    best = None
    for (lid, net), shape in copper.shapes.items():
        if net != rail or lid not in order or shape.is_empty:
            continue
        layer = st.layer(lid)
        i = order.index(lid)
        for gap, j in ((layer.above, i - 1), (layer.below, i + 1)):
            if gap is None or not 0 <= j < len(order):
                continue
            other = order[j]
            grounds = [g for (l2, n2), g in copper.shapes.items()
                       if l2 == other and board.net_role(n2) == "ground" and not g.is_empty]
            if not grounds:
                continue
            from shapely import union_all
            ov = shape.intersection(union_all(grounds))
            if ov.is_empty or ov.area <= 0:
                continue
            if best is None or ov.area > best[0].area:
                best = (ov, layer, st.layer(other), gap)
    if best is None or best[0].area < MIN_PLANE_MM2:
        return None
    ov, layer, ret, gap = best
    dfs = [p.df for p in gap.plies if p.df]
    return _rect(rail, ov, layer.name, ret.name, gap.thickness_mm, gap.dk,
                 float(np.mean(dfs)) if dfs else 0.02)


def _rect(rail: str, ov, name_a: str, name_b: str, h_mm: float, dk: float,
          tan_d: float) -> PlanePair:
    """The rectangle with the overlap's area and proportions."""
    x0, y0, x1, y1 = ov.bounds
    w, hgt = max(x1 - x0, 1e-3), max(y1 - y0, 1e-3)
    area = float(ov.area)
    scale = math.sqrt(area / (w * hgt))
    return PlanePair(rail, name_a, name_b, w * scale * 1e-3, hgt * scale * 1e-3,
                     max(h_mm, 1e-3) * 1e-3, dk, tan_d, area, area / (w * hgt),
                     ((x0 + x1) / 2, (y0 + y1) / 2), scale)


def pair_between(board, copper, ref_a: tuple[str, int], ref_b: tuple[str, int]
                 ) -> PlanePair | None:
    """The cavity between two reference pours ``(net, layer)``, adjacent or
    not (a signal's return moving from one to the other at a via): their
    overlap, the full distance between the layers, and the mean Dk of the
    dielectric between. ``None`` when they overlap by less than
    :data:`MIN_PLANE_MM2`."""
    if copper is None:
        return None
    (na, la), (nb, lb) = ref_a, ref_b
    ga, gb = copper.shapes.get((la, na)), copper.shapes.get((lb, nb))
    st = board.stackup
    if ga is None or gb is None or la == lb or not (st.has_layer(la) and st.has_layer(lb)):
        return None
    ov = ga.intersection(gb)
    if ov.is_empty or ov.area < MIN_PLANE_MM2:
        return None
    upper, lower = sorted((st.layer(la), st.layer(lb)), key=lambda c: c.index)
    gaps = [c.below for c in st.copper if upper.index <= c.index < lower.index and c.below]
    plies = [p for g in gaps for p in g.plies]
    h = sum(p.thickness_mm for p in plies) or st.dielectric_between(la, lb)
    dk = (h / sum(p.thickness_mm / (p.dk or 1.0) for p in plies)) if plies else 4.2
    dfs = [p.df for p in plies if p.df]
    return _rect(f"{na}/{nb}", ov, f"{upper.name} ({na if upper.layer_id == la else nb})",
                 f"{lower.name} ({nb if lower.layer_id == lb else na})", h, dk,
                 float(np.mean(dfs)) if dfs else 0.02)


# --- the cavity impedance -------------------------------------------------------------

def _k2(pp: PlanePair, f: np.ndarray, *, conductor: bool = True) -> np.ndarray:
    """k^2 with dielectric loss and, for the modes that carry current along
    the planes, conductor loss (skin depth over spacing, both planes)."""
    w = 2 * np.pi * np.maximum(np.asarray(f, float), 1.0)
    loss = np.full(w.shape, pp.tan_d)
    if conductor:
        loss = loss + np.sqrt(2 * RHO_CU / (w * MU0)) / pp.h_m
    return w ** 2 * MU0 * EPS0 * pp.dk * (1 - 1j * loss)


def _sinc(u: np.ndarray) -> np.ndarray:
    return np.sinc(u / np.pi)


def _static_sum(pp: PlanePair, x: np.ndarray, y: np.ndarray, w_p: float) -> np.ndarray:
    """sum over (m, n) != (0, 0) of phi phi / k_mn^2, all modes (N, N)."""
    a, b = pp.a_m, pp.b_m
    dy = np.abs(y[:, None] - y[None, :])
    sy = y[:, None] + y[None, :]
    # m = 0 row: sum_{n>=1} 2 cos cos / (n pi / b)^2, closed form.
    th1, th2 = np.pi * dy / b, np.pi * sy / b

    def clausen2(t):
        return np.pi ** 2 / 6 - np.pi * t / 2 + t ** 2 / 4

    s = (b / np.pi) ** 2 * (clausen2(th1) + clausen2(th2))
    # m >= 1: single series with the closed-form n sum. Each term falls as
    # e^(-k d), d the pair's shortest distance in y, image included; pairs
    # farther apart than CONVERGED_MM have converged (to e^-20) by
    # m_split, so past it only the near pairs are summed.
    m_max = int(min(max(40 * a / (np.pi * w_p), 50), 20000))
    m_split = int(min(m_max, max(20, 20 * a / (np.pi * CONVERGED_MM * 1e-3))))
    m = np.arange(1, m_max + 1, dtype=float)
    kx = m * np.pi / a
    sx = _sinc(kx * w_p / 2) ** 2
    cx = np.cos(np.outer(kx, x))                         # (M, N)

    def terms(k, d1, d2, c_i, c_j, sxs):
        den = 1.0 - np.exp(-2 * k * b)
        # cosh(k(b - d)) / sinh(kb) for 0 <= d <= 2b, as exponentials.
        t = (b / (2 * k)) * ((np.exp(-k * d1) + np.exp(-k * (2 * b - d1)))
                             + (np.exp(-k * d2) + np.exp(-k * (2 * b - d2)))) / den
        return 2.0 * sxs * c_i * c_j * t

    for lo in range(0, m_split, 128):
        sl = slice(lo, min(lo + 128, m_split))
        s = s + np.sum(terms(kx[sl][:, None, None], dy, sy, cx[sl][:, :, None],
                             cx[sl][:, None, :], sx[sl][:, None, None]), axis=0)
    if m_max > m_split:
        near = np.minimum(np.minimum(dy, 2 * b - dy), np.minimum(sy, 2 * b - sy))
        ii, jj = np.nonzero(near < CONVERGED_MM * 1e-3)
        if ii.size:
            d1, d2 = dy[ii, jj], sy[ii, jj]
            acc = np.zeros(ii.size)
            for lo in range(m_split, m_max, 256):
                sl = slice(lo, min(lo + 256, m_max))
                acc += np.sum(terms(kx[sl][:, None], d1[None], d2[None], cx[sl][:, ii],
                                    cx[sl][:, jj], sx[sl][:, None]), axis=0)
            s[ii, jj] += acc
    return s


def cavity_z(pp: PlanePair, xy_m: np.ndarray, f: np.ndarray, port_r_m: float
             ) -> np.ndarray:
    """``Z`` (F, N, N) between ports at ``xy_m`` (N, 2) metres on the
    rectangle, with nothing attached."""
    if pp.a_m > pp.b_m:
        # Sum the slow series across the short side (fewer terms, and the
        # long side's distances make most pairs converge early): the result
        # does not depend on which side is called x.
        from dataclasses import replace
        return cavity_z(replace(pp, a_m=pp.b_m, b_m=pp.a_m), xy_m[:, ::-1].copy(), f,
                        port_r_m)
    x, y = xy_m[:, 0], xy_m[:, 1]
    a, b = pp.a_m, pp.b_m
    w_p = port_r_m * math.exp(1.5)
    f = np.asarray(f, float)
    k2 = _k2(pp, f)
    # The (0, 0) mode is the plane capacitance: no current along the planes,
    # so only dielectric loss.
    k2_00 = _k2(pp, f, conductor=False)
    kmax = math.sqrt(abs(k2[-1].real)) if f.size else 0.0
    m_lo = int(1.5 * kmax * a / np.pi) + 3
    n_lo = int(1.5 * kmax * b / np.pi) + 3
    while m_lo * n_lo > MAX_LOW_MODES:
        m_lo, n_lo = max(2, int(m_lo * 0.9)), max(2, int(n_lo * 0.9))
    m = np.arange(m_lo, dtype=float)
    n = np.arange(n_lo, dtype=float)
    kx, ky = m * np.pi / a, n * np.pi / b
    em = np.where(m == 0, 1.0, math.sqrt(2.0)) * _sinc(kx * w_p / 2)
    en = np.where(n == 0, 1.0, math.sqrt(2.0))
    px = em[:, None] * np.cos(np.outer(kx, x))          # (M, N)
    py = en[:, None] * np.cos(np.outer(ky, y))          # (Nn, N)
    phi = (px[:, None, :] * py[None, :, :]).reshape(m_lo * n_lo, -1)   # (modes, N)
    kmn2 = (kx[:, None] ** 2 + ky[None, :] ** 2).ravel()
    nz = kmn2 > 0
    s_low = (phi[nz].T / kmn2[nz]) @ phi[nz]
    s_high = _static_sum(pp, x, y, w_p) - s_low
    w = 2 * np.pi * np.maximum(f, 1.0)
    pref = 1j * w * MU0 * pp.h_m / (a * b)
    out = np.empty((f.size, x.size, x.size), complex)
    for i in range(f.size):
        g = 1.0 / (kmn2 - k2[i])
        g[~nz] = 1.0 / (0.0 - k2_00[i])
        out[i] = pref[i] * ((phi.T * g) @ phi + s_high)
    return out


# --- the rail network --------------------------------------------------------------------

@dataclass
class RailPlane:
    """A rail's plane network: ports and ``Z_net`` on a frequency grid."""
    pair: PlanePair
    ports: list[str]                  # part designators (caps merged: "C3+4")
    freqs_hz: np.ndarray
    z_net: np.ndarray                 # (F, N, N)
    notes: list[str] = field(default_factory=list)
    index: dict[str, int] = field(default_factory=dict)

    def port_of(self, part: str) -> int | None:
        return self.index.get(part)

    def transfer(self, drivers: list[str], end: str | None, f: np.ndarray
                 ) -> tuple[np.ndarray, str] | None:
        """|Z| from the drivers (current shared between them) to ``end``;
        the drivers' own point when ``end`` has no port. ``None`` when no
        driver has a port."""
        a = [i for d in drivers if (i := self.port_of(d)) is not None]
        if not a:
            return None
        b = self.port_of(end) if end else None
        note = ""
        if b is None:
            note = f"; {end or 'the victim'} not on the plane, driver point used"
        z = np.zeros(self.freqs_hz.size, complex)
        for i in a:
            z = z + self.z_net[:, b if b is not None else i, i]
        z = z / len(a)
        fq = np.maximum(np.asarray(f, float), self.freqs_hz[0])
        lf = np.log(self.freqs_hz)
        zr = np.interp(np.log(fq), lf, z.real)
        zi = np.interp(np.log(fq), lf, z.imag)
        names = ", ".join(drivers[:2]) + ("…" if len(drivers) > 2 else "")
        return np.abs(zr + 1j * zi), (f"{self.pair.describe()}, {names} → "
                                      f"{end if b is not None else names}{note}")


def _part_xy(comp, rail: str) -> tuple[float, float] | None:
    pins = [p for p in comp.pins if p.net == rail]
    if not pins:
        return None
    return (float(np.mean([p.center.x for p in pins])),
            float(np.mean([p.center.y for p in pins])))


def build_rail_plane(board, rail: str, copper, *, caps: list[tuple[str, float]],
                     sources: list[str], f_max: float, port_r_mm: float, vrm_r: float,
                     vrm_l: float, cap_esr: float, cap_esl: float) -> RailPlane | None:
    """The rail's plane network, or ``None`` when it has no plane pair.
    ``sources`` are the parts that feed the rail (regulators, else a
    connector), where the regulator's R + jwL is attached."""
    pp = find_plane_pair(board, rail, copper)
    if pp is None:
        return None
    notes: list[str] = []
    if pp.fill < 0.5:
        notes.append(f"{rail}: the plane overlap fills {pp.fill:.0%} of its bounding box; "
                     "the rectangle stands in for an irregular shape")
    comps = {c.designator: c for c in board.components if c.fitted}
    cap_val = dict(caps)
    open_parts, cap_pts = [], []
    for d, c in comps.items():
        xy = _part_xy(c, rail)
        if xy is None:
            continue
        if d in cap_val:
            cap_pts.append((d, xy, cap_val[d]))
        elif not (c.prefix in ("R",) and len(c.pins) == 2):
            open_parts.append((d, xy))
    # Merge capacitors by position when there are many.
    groups: list[tuple[str, tuple[float, float], list[float]]] = []
    if len(cap_pts) > MAX_CAP_PORTS:
        cell = max(pp.a_m, pp.b_m) * 1e3 / pp.scale / math.sqrt(MAX_CAP_PORTS)
        cells: dict[tuple[int, int], list] = {}
        for d, (x, y), c in cap_pts:
            cells.setdefault((int(x // cell), int(y // cell)), []).append((d, x, y, c))
        for items in cells.values():
            name = items[0][0] + (f"+{len(items) - 1}" if len(items) > 1 else "")
            groups.append((name, (float(np.mean([i[1] for i in items])),
                                  float(np.mean([i[2] for i in items]))),
                           [i[3] for i in items]))
        notes.append(f"{rail}: {len(cap_pts)} capacitors merged into {len(groups)} "
                     "groups by position")
    else:
        groups = [(d, xy, [c]) for d, xy, c in cap_pts]
    names: list[str] = []
    pts: list[tuple[float, float]] = []
    clipped = 0
    for name, (x, y) in [*[(g[0], g[1]) for g in groups], *open_parts]:
        xr, yr, cl = pp.to_rect(x, y)
        clipped += cl
        names.append(name)
        pts.append((xr, yr))
    src = next((s for s in sources if s in names), None)
    if src is None:
        names.append("(regulator)")
        pts.append((pp.a_m / 2, pp.b_m / 2))
        notes.append(f"{rail}: no regulator or connector on the plane; its output is "
                     "modelled at the plane's centre")
        src = "(regulator)"
    if clipped:
        notes.append(f"{rail}: {clipped} part(s) lie off the plane overlap and were "
                     "moved to its edge")
    f = np.geomspace(1e3, max(f_max, 1e6), GRID_POINTS)
    z = cavity_z(pp, np.array(pts), f, port_r_mm * 1e-3)
    w = 2 * np.pi * f
    y = np.zeros((f.size, len(names)), complex)
    for k, (_n, _xy, cs) in enumerate(groups):
        for c in cs:
            y[:, k] += 1.0 / (cap_esr + 1j * w * cap_esl + 1.0 / (1j * w * c))
    y[:, names.index(src)] += 1.0 / (vrm_r + 1j * w * vrm_l)
    eye = np.eye(len(names))
    z_net = np.linalg.solve(eye[None] + z * y[:, None, :], z)
    return RailPlane(pp, names, f, z_net, notes, {n: i for i, n in enumerate(names)})
