"""2D electrostatic field solver for transmission-line cross-sections.

Solves Laplace's equation ``div(eps grad phi) = 0`` on a cross-section with
first-order (P1) triangles, and returns the per-unit-length capacitance
matrix of its conductors.

Model
-----
* The section is a box ``x in [-half_width, half_width]``, ``y in [0, top]``.
* **Dielectrics** are horizontal slabs (:class:`Slab`), across the whole box
  or between two ``x``; a later slab covers an earlier one, and anything
  outside every slab is air. A slab carries a relative permittivity and a loss
  tangent.
* **Conductors** are rectangles (:class:`Strip`); a zero thickness
  (``y0 == y1``) gives an ideal thin strip, meshed as a slit.
* **Ground** is the bottom edge ``y = 0`` (always), any rectangle in
  ``grounds`` (copper poured beside a trace), and the top edge when
  ``ground_top`` is set (stripline). Without a top ground the top edge is
  still held at 0 V but far away, standing in for "infinitely far"
  (microstrip); the box sides are left free (zero normal field). The default
  box sizes keep that truncation error below 0.1 % (see docs/validation.md).

Method
------
Conductor and ground nodes are Dirichlet nodes. For excitation *i*
(conductor *i* at 1 V, the rest at 0 V) the free nodes are solved, and the
charge on conductor *j* is the reaction ``(K phi)`` summed over its nodes,
times eps0: that is column *i* of the Maxwell capacitance matrix. One sparse
LU factorisation serves every excitation.

The starting mesh is graded geometrically around every strip corner, where
the charge density is singular. It is then refined adaptively: each pass
splits the 15 % of triangles that hold the most field energy, until the
capacitance matrix changes by less than ``tol`` between passes (0.1 % by
default; the answer converges from above, so it ends within about that of
the exact value - see docs/validation.md).

Dielectric loss: with any loss tangent set, the solve uses the complex
permittivity ``eps' (1 - j tan d)``; the real part of the result is C and
``-Im / ...`` is G / omega (see :class:`Capacitance`).

Lengths are in any consistent unit (FYSA uses mm); capacitance per unit
length is unit-free in 2D, returned in F/m.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import triangle as tr

log = logging.getLogger(__name__)

EPS0 = 8.8541878128e-12       # F/m

#: Triangle keeps its state in globals: one mesh at a time.
_MESHING = threading.Lock()


@dataclass(frozen=True, slots=True)
class Slab:
    y0: float
    y1: float
    er: float
    tand: float = 0.0
    x0: float | None = None        # both None: across the whole box
    x1: float | None = None


@dataclass(frozen=True, slots=True)
class Strip:
    name: str
    x0: float
    x1: float
    y0: float
    y1: float

    @property
    def thin(self) -> bool:
        return self.y1 <= self.y0


@dataclass(frozen=True, slots=True)
class CrossSection:
    strips: tuple[Strip, ...]
    slabs: tuple[Slab, ...]
    top: float
    half_width: float
    ground_top: bool = False
    grounds: tuple[Strip, ...] = ()

    @property
    def metal(self) -> tuple[Strip, ...]:
        return (*self.strips, *self.grounds)

    def er_at(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Relative permittivity and loss tangent at the points *x*, *y*."""
        er = np.ones_like(y)
        td = np.zeros_like(y)
        for s in self.slabs:
            inside = (y >= s.y0) & (y <= s.y1)
            if s.x0 is not None and s.x1 is not None:
                inside &= (x >= s.x0) & (x <= s.x1)
            er[inside] = s.er
            td[inside] = s.tand
        return er, td


#: How far a mask is drawn beyond the outermost copper, in heights of it over
#: the plane. Drawn right across, it changes Z0 by 0.06 % and takes 2 to 8
#: times as long to solve.
MASK_REACH = 8.0


def conformal_mask(metal: tuple[Strip, ...], y0: float, thickness: float, er: float,
                   tand: float = 0.0) -> list[Slab]:
    """A soldermask that follows the copper: *thickness* on the bare laminate
    at *y0*, and the same over and beside each of *metal* (runs of it that
    meet are one). It ends ``MASK_REACH`` heights beyond the copper, where it
    no longer matters, to spare the mesh."""
    reach = MASK_REACH * max(y0, thickness)
    out = [Slab(y0, y0 + thickness, er, tand, min(s.x0 for s in metal) - reach,
                max(s.x1 for s in metal) + reach)]
    runs: list[list[float]] = []
    for s in sorted(metal, key=lambda s: s.x0):
        a, b, top = s.x0 - thickness, s.x1 + thickness, s.y1 + thickness
        if runs and a <= runs[-1][1] + 1e-9:
            runs[-1][1], runs[-1][2] = max(runs[-1][1], b), max(runs[-1][2], top)
        else:
            runs.append([a, b, top])
    return out + [Slab(y0, top, er, tand, a, b) for a, b, top in runs]


@dataclass(frozen=True)
class Capacitance:
    """Maxwell capacitance matrix ``C`` (F/m) and ``G_per_omega`` (G / 2 pi f,
    S/m per rad/s) of the strips, in :attr:`names` order; ``n_nodes`` and
    ``passes`` describe the final mesh."""
    names: tuple[str, ...]
    C: np.ndarray
    G_per_omega: np.ndarray
    n_nodes: int
    passes: int
    mesh: tuple[np.ndarray, np.ndarray] | None = field(default=None, repr=False)
    #: On a *mesh* given: the node potentials, a column per strip at 1 V.
    phi: np.ndarray | None = field(default=None, repr=False)


# --- mesh --------------------------------------------------------------------

def _key(x: float, y: float) -> tuple[int, int]:
    return (round(x * 1e9), round(y * 1e9))


def _pslg(xs: CrossSection) -> dict:
    """Vertices, segments and holes for Triangle."""
    hw, top = xs.half_width, xs.top
    pts: dict[tuple[int, int], int] = {}
    xy: list[tuple[float, float]] = []

    def vid(x: float, y: float) -> int:
        k = _key(x, y)
        if k not in pts:
            pts[k] = len(xy)
            xy.append((x, y))
        return pts[k]

    # Horizontal lines: y -> list of (x0, x1) spans that must be mesh edges.
    hlines: dict[float, list[tuple[float, float]]] = {}
    wide = [s for s in xs.slabs if s.x0 is None or s.x1 is None]
    blocks = [(max(s.x0, -hw), min(s.x1, hw), s.y0, s.y1) for s in xs.slabs
              if s.x0 is not None and s.x1 is not None]
    for y in {0.0, top, *(s.y0 for s in wide), *(s.y1 for s in wide)}:
        if 0.0 <= y <= top:
            hlines.setdefault(y, []).append((-hw, hw))
    for x0, x1, y0, y1 in blocks:
        for y in (y0, y1):
            hlines.setdefault(y, []).append((x0, x1))
    for s in xs.metal:
        hlines.setdefault(s.y0, []).append((s.x0, s.x1))
        if not s.thin:
            hlines.setdefault(s.y1, []).append((s.x0, s.x1))
    thick = [s for s in xs.metal if not s.thin]

    segs: set[tuple[int, int]] = set()

    def add(a: int, b: int) -> None:
        if a != b:
            segs.add((min(a, b), max(a, b)))

    ys_all = sorted(hlines)
    for y, spans in hlines.items():
        bx = sorted({x for sp_ in spans for x in sp_}
                    | {s.x0 for s in xs.metal if s.y0 <= y <= max(s.y1, s.y0)}
                    | {s.x1 for s in xs.metal if s.y0 <= y <= max(s.y1, s.y0)}
                    | {x for a, b, y0, y1 in blocks if y0 <= y <= y1 for x in (a, b)})
        for xa, xb in zip(bx, bx[1:], strict=False):
            xm = 0.5 * (xa + xb)
            if not any(a - 1e-12 <= xm <= b + 1e-12 for a, b in spans):
                continue
            # Inside a thick conductor's interior: not part of the mesh.
            if any(s.x0 < xm < s.x1 and s.y0 < y < s.y1 for s in thick):
                continue
            add(vid(xa, y), vid(xb, y))
    # Vertical edges: box sides, thick strip sides and the sides of slabs that
    # end inside the box, split at every horizontal line they cross.
    for x, ya, yb in [(-hw, 0.0, top), (hw, 0.0, top)] + \
            [(s.x0, s.y0, s.y1) for s in thick] + [(s.x1, s.y0, s.y1) for s in thick] + \
            [(x, y0, y1) for a, b, y0, y1 in blocks for x in (a, b) if -hw < x < hw]:
        ys = [y for y in ys_all if ya <= y <= yb
              and any(a - 1e-12 <= x <= b + 1e-12 for a, b in hlines[y]) or y in (ya, yb)]
        for y0, y1 in zip(ys, ys[1:], strict=False):
            add(vid(x, y0), vid(x, y1))
    # Geometric grading around every strip corner (and both ends of a thin
    # strip): rings of points at radii shrinking by half, so the mesh is fine
    # where the edge singularity of the charge is and coarse elsewhere.
    feat = _feature_size(xs)
    for s in xs.metal:
        corners = {(s.x0, s.y0), (s.x1, s.y0), (s.x0, s.y1), (s.x1, s.y1)}
        for cx, cy in corners:
            r = feat * 0.5
            while r > feat * GRADING_DEPTH:
                for k in range(8):
                    a = (k + 0.5) * np.pi / 4
                    px, py = cx + r * np.cos(a), cy + r * np.sin(a)
                    if not (-hw < px < hw and 0.0 < py < top):
                        continue
                    if any(t.x0 <= px <= t.x1 and t.y0 <= py <= t.y1 for t in thick):
                        continue
                    vid(px, py)
                r *= 0.5
    out: dict = {"vertices": np.array(xy, float),
                 "segments": np.array(sorted(segs), int)}
    if thick:
        out["holes"] = np.array([[(s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2] for s in thick])
    return out


#: Grading rings go down to this fraction of the smallest feature.
GRADING_DEPTH = 1.0 / 256


def _feature_size(xs: CrossSection) -> float:
    """The smallest strip width, gap between strips, or slab thickness."""
    sizes = [s.x1 - s.x0 for s in xs.metal]
    sizes += [s.y1 - s.y0 for s in xs.slabs if s.y1 > s.y0]
    sizes += [s.y1 - s.y0 for s in xs.metal if not s.thin]
    st = sorted(xs.metal, key=lambda s: s.x0)
    for a, b in zip(st, st[1:], strict=False):
        if b.x0 > a.x1:
            sizes.append(b.x0 - a.x1)
    # Distance from each strip to the planes.
    for s in xs.metal:
        if s.y0 > 0:
            sizes.append(s.y0)
        if xs.ground_top:
            sizes.append(xs.top - max(s.y0, s.y1))
    return max(min(x for x in sizes if x > 0), 1e-9)


# --- FEM ---------------------------------------------------------------------

def _stiffness(xy: np.ndarray, tris: np.ndarray, coef: np.ndarray) -> sp.csr_matrix:
    p = xy[tris]
    b = np.stack([p[:, 1, 1] - p[:, 2, 1], p[:, 2, 1] - p[:, 0, 1], p[:, 0, 1] - p[:, 1, 1]], 1)
    c = np.stack([p[:, 2, 0] - p[:, 1, 0], p[:, 0, 0] - p[:, 2, 0], p[:, 1, 0] - p[:, 0, 0]], 1)
    area2 = b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0]           # 2 * signed area
    ke = (b[:, :, None] * b[:, None, :] + c[:, :, None] * c[:, None, :]) \
        * (coef / (2.0 * np.abs(area2)))[:, None, None]
    rows = np.repeat(tris, 3, axis=1).ravel()
    cols = np.tile(tris, (1, 3)).ravel()
    n = len(xy)
    return sp.csr_matrix((ke.ravel(), (rows, cols)), shape=(n, n))


def _node_sets(xs: CrossSection, xy: np.ndarray) -> tuple[np.ndarray, list[np.ndarray]]:
    tol = 1e-9 * max(xs.half_width, xs.top)
    x, y = xy[:, 0], xy[:, 1]
    ground = np.abs(y) <= tol
    ground |= np.abs(y - xs.top) <= tol       # top: ground plane, or far boundary

    def on(s: Strip) -> np.ndarray:
        return ((x >= s.x0 - tol) & (x <= s.x1 + tol)
                & (y >= s.y0 - tol) & (y <= max(s.y1, s.y0) + tol))
    for s in xs.grounds:
        ground |= on(s)
    return np.nonzero(ground)[0], [np.nonzero(on(s))[0] for s in xs.strips]


def _recession(xs: CrossSection, xy: np.ndarray) -> np.ndarray:
    """How each node moves when every copper surface recedes by one unit."""
    tol = 1e-9 * max(xs.half_width, xs.top)
    x, y = xy[:, 0], xy[:, 1]
    d = np.zeros_like(xy)
    d[np.abs(y) <= tol, 1] = -1.0
    if xs.ground_top:
        d[np.abs(y - xs.top) <= tol, 1] = 1.0
    for s in xs.metal:
        beside = (y >= s.y0 - tol) & (y <= s.y1 + tol)
        over = (x >= s.x0 - tol) & (x <= s.x1 + tol)
        d[beside & (np.abs(x - s.x0) <= tol), 0] = 1.0
        d[beside & (np.abs(x - s.x1) <= tol), 0] = -1.0
        d[over & (np.abs(y - s.y0) <= tol), 1] = 1.0
        d[over & (np.abs(y - s.y1) <= tol), 1] = -1.0
    return d


def recession_slope(xs: CrossSection, xy: np.ndarray, tris: np.ndarray, phi: np.ndarray
                    ) -> np.ndarray | None:
    """``dC / dn`` (F/m per unit length) of the section in air as every copper
    surface recedes by ``n``: what Wheeler's incremental inductance rule needs.
    The energy at fixed voltages is stationary in the potential, so to first
    order only the element matrices change and no further solve is needed:
    *phi* is the potentials of the section in air (:attr:`Capacitance.phi`).
    None for copper of no thickness, which cannot recede."""
    if any(s.thin for s in xs.metal):
        return None
    one = np.ones(len(tris))
    # A step far below the smallest triangle, so none turns over.
    p = xy[tris]
    side = np.sqrt(min(float(np.min(np.sum((p[:, i] - p[:, i - 1]) ** 2, axis=1)))
                       for i in range(3)))
    n = 1e-3 * side
    d = _recession(xs, xy) * n
    dK = _stiffness(xy + d, tris, one) - _stiffness(xy - d, tris, one)
    return EPS0 * (phi.T @ (dK @ phi)) / (2 * n)


def _solve_once(xs: CrossSection, xy: np.ndarray, tris: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Capacitance (complex if lossy), per-triangle field energy, and the
    node potentials, a column per strip at 1 V."""
    mid = xy[tris].mean(axis=1)
    er, td = xs.er_at(mid[:, 0], mid[:, 1])
    lossy = bool(np.any(td > 0))
    coef = er * (1 - 1j * td) if lossy else er
    K = _stiffness(xy, tris, coef)
    ground, conds = _node_sets(xs, xy)
    n = len(xy)
    fixed = np.zeros(n, bool)
    fixed[ground] = True
    for c in conds:
        fixed[c] = True
    free = np.nonzero(~fixed)[0]
    Kff = K[free][:, free].tocsc()
    lu = spla.splu(Kff)
    m = len(conds)
    Cm = np.zeros((m, m), complex if lossy else float)
    energy = np.zeros(len(tris))
    phis = np.zeros((n, m), Kff.dtype)
    for i in range(m):
        phi = np.zeros(n, Kff.dtype)
        phi[conds[i]] = 1.0
        rhs = -(K[free] @ phi)
        phi[free] = lu.solve(rhs)
        phis[:, i] = phi
        q = K @ phi
        for j in range(m):
            Cm[j, i] = q[conds[j]].sum()
        # Field energy per triangle, for refinement.
        ph = np.abs(phi)[tris]
        p = xy[tris]
        area2 = ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                 - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        gx = (ph[:, 0] * (p[:, 1, 1] - p[:, 2, 1]) + ph[:, 1] * (p[:, 2, 1] - p[:, 0, 1])
              + ph[:, 2] * (p[:, 0, 1] - p[:, 1, 1])) / area2
        gy = (ph[:, 0] * (p[:, 2, 0] - p[:, 1, 0]) + ph[:, 1] * (p[:, 0, 0] - p[:, 2, 0])
              + ph[:, 2] * (p[:, 1, 0] - p[:, 0, 0])) / area2
        energy += er * (gx * gx + gy * gy) * np.abs(area2) / 2
    return Cm * EPS0, energy, phis


def _triangulate(m: dict, options: str) -> dict:
    with _MESHING:
        return tr.triangulate(m, options)


def solve_capacitance(xs: CrossSection, *, tol: float = 1e-3, max_passes: int = 10,
                      max_nodes: int = 150_000, keep_mesh: bool = False,
                      mesh: tuple[np.ndarray, np.ndarray] | None = None) -> Capacitance:
    """The strips' Maxwell capacitance matrix, refined to *tol* (relative
    change of the largest entry between passes). With *mesh* given, solve
    once on that mesh (no refinement)."""
    if not xs.strips:
        raise ValueError("cross-section has no conductors")
    if mesh is not None:
        Cm, _, phi = _solve_once(xs, mesh[0], mesh[1])
        return Capacitance(names=tuple(s.name for s in xs.strips), C=Cm.real,
                           G_per_omega=-Cm.imag if np.iscomplexobj(Cm) else np.zeros(Cm.shape),
                           n_nodes=len(mesh[0]), passes=1, mesh=mesh, phi=phi)
    # Quality mesh of the graded PSLG; no global area limit (the grading
    # rings already put small triangles where the field varies fastest).
    m = _triangulate(_pslg(xs), "pq30Q")
    prev: np.ndarray | None = None
    Cm = None
    passes = 0
    for _ in range(max_passes):
        passes += 1
        xy, tris = m["vertices"], m["triangles"]
        Cm, energy, _ = _solve_once(xs, xy, tris)
        scale = np.max(np.abs(Cm.real))
        if prev is not None and np.max(np.abs(Cm - prev)) <= tol * scale:
            break
        if len(xy) > max_nodes:
            log.warning("Field solve stopped at %d nodes before converging "
                        "(last change %.2g)", len(xy),
                        np.max(np.abs(Cm - prev)) / scale if prev is not None else 1.0)
            break
        prev = Cm
        # Split the triangles carrying the most energy: everything above the
        # 70th percentile of energy gets a quarter of its area.
        p = xy[tris]
        area = 0.5 * np.abs((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                            - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        thresh = np.quantile(energy, 0.85)
        max_area = np.where(energy > thresh, area / 4.0, area * 1.0)
        m = _triangulate({**m, "triangle_max_area": max_area}, "rpq30aQ")
    assert Cm is not None
    C = Cm.real
    Gw = -Cm.imag if np.iscomplexobj(Cm) else np.zeros_like(C)
    return Capacitance(names=tuple(s.name for s in xs.strips), C=C, G_per_omega=Gw,
                       n_nodes=len(m["vertices"]), passes=passes,
                       mesh=(m["vertices"], m["triangles"]) if keep_mesh else None)


# --- the field itself -------------------------------------------------------------

@dataclass(frozen=True)
class FieldSolution:
    """The potential of one excitation: ``phi`` (V) at the nodes ``xy`` of the
    triangles ``tris``, with each strip held at ``volts`` (in strip order) and
    the planes at 0 V. ``er`` is each triangle's relative permittivity."""
    xy: np.ndarray = field(repr=False)
    tris: np.ndarray = field(repr=False)
    phi: np.ndarray = field(repr=False)
    er: np.ndarray = field(repr=False)
    volts: tuple[float, ...]

    def e_field(self) -> tuple[np.ndarray, np.ndarray]:
        """E = -grad phi on each triangle (V per length unit), constant
        across a first-order triangle."""
        p = self.xy[self.tris]
        ph = self.phi[self.tris]
        area2 = ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                 - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        gx = (ph[:, 0] * (p[:, 1, 1] - p[:, 2, 1]) + ph[:, 1] * (p[:, 2, 1] - p[:, 0, 1])
              + ph[:, 2] * (p[:, 0, 1] - p[:, 1, 1])) / area2
        gy = (ph[:, 0] * (p[:, 2, 0] - p[:, 1, 0]) + ph[:, 1] * (p[:, 0, 0] - p[:, 2, 0])
              + ph[:, 2] * (p[:, 1, 0] - p[:, 0, 0])) / area2
        return -gx, -gy

    def node_field(self) -> tuple[np.ndarray, np.ndarray]:
        """E at the nodes: each triangle's (constant) field averaged over the
        triangles around a node, weighted by area. Continuous, so it
        interpolates without the facets of the raw per-triangle field; it
        smooths the jump in the normal field at a dielectric interface."""
        ex, ey = self.e_field()
        p = self.xy[self.tris]
        area = 0.5 * np.abs((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                            - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        n = len(self.xy)
        w = np.bincount(self.tris.ravel(), np.repeat(area, 3), minlength=n)
        sx = np.bincount(self.tris.ravel(), np.repeat(area * ex, 3), minlength=n)
        sy = np.bincount(self.tris.ravel(), np.repeat(area * ey, 3), minlength=n)
        w = np.where(w > 0, w, 1.0)
        return sx / w, sy / w


def solve_potential(xs: CrossSection, xy: np.ndarray, tris: np.ndarray,
                    volts: tuple[float, ...]) -> np.ndarray:
    """Node potentials on the mesh (*xy*, *tris*) with strip *i* at
    ``volts[i]`` and the planes at 0 V. The real permittivity only: the loss
    tangent barely moves the field's shape."""
    if len(volts) != len(xs.strips):
        raise ValueError("need one voltage per strip")
    mid = xy[tris].mean(axis=1)
    er, _ = xs.er_at(mid[:, 0], mid[:, 1])
    K = _stiffness(xy, tris, er)
    ground, conds = _node_sets(xs, xy)
    n = len(xy)
    fixed = np.zeros(n, bool)
    fixed[ground] = True
    phi = np.zeros(n)
    for c, v in zip(conds, volts, strict=True):
        fixed[c] = True
        phi[c] = v
    free = np.nonzero(~fixed)[0]
    rhs = -(K[free] @ phi)
    phi[free] = spla.splu(K[free][:, free].tocsc()).solve(rhs)
    return phi


def solve_field(xs: CrossSection, volts: tuple[float, ...], *, tol: float = 1e-3,
                mesh: tuple[np.ndarray, np.ndarray] | None = None) -> FieldSolution:
    """The field of one excitation (strip *i* at ``volts[i]``) on the mesh
    :func:`solve_capacitance` converges to (or on *mesh*, when given). The
    mesh is refined on the energy of every strip's excitation, so it serves
    odd, even or any other drive."""
    if mesh is None:
        mesh = solve_capacitance(xs, tol=tol, keep_mesh=True).mesh
    assert mesh is not None
    xy, tris = mesh
    phi = solve_potential(xs, xy, tris, tuple(float(v) for v in volts))
    mid = xy[tris].mean(axis=1)
    er, _ = xs.er_at(mid[:, 0], mid[:, 1])
    return FieldSolution(xy=xy, tris=tris, phi=phi, er=er, volts=tuple(volts))
