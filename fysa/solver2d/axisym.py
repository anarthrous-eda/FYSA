"""Axisymmetric electrostatic solver: the capacitance of bodies of revolution.

Solves Laplace's equation ``div(eps grad phi) = 0`` in the half-plane
``(r, z)`` of a problem that is the same at every angle round the z axis (a
via's barrel, its pads and the holes in the planes round it), and returns
the capacitance between a **signal** body at 1 V and a **ground** body at
0 V.

Method
------
In cylindrical coordinates the energy of a field with no angular variation
is ``pi * integral eps |grad phi|^2 r dr dz``: the planar 2D problem with
every area element weighted by its radius. For first-order (P1) triangles
the gradient is constant on a triangle, so that weight is exactly the
radius of the triangle's centroid. The stiffness matrix is therefore the
planar one of :mod:`fysa.solver2d.fem` (the same assembly routine, which is
the one validated in docs/validation.md) with the coefficient
``eps_r * r_centroid``, and the capacitance is ``2 pi eps0`` times the
reaction charge on the signal nodes. (Standard finite-element practice; see
e.g. P. P. Silvester and R. L. Ferrari, *Finite Elements for Electrical
Engineers*, 3rd ed., Cambridge University Press 1996, the chapter on
axisymmetric scalar fields. The book could not be opened from here to give
a section number; the identity above is derived in this docstring and
checked against closed forms in ``tests/test_via_pads.py``.)

Conductors are axis-aligned rectangles in ``(r, z)`` (a rectangle touching
``r = 0`` is a solid cylinder, one away from it a ring). The outer edges of
the box are left free (zero normal field) except where a conductor lies on
them. Dielectrics are slabs in z; outside every slab it is air.

The mesh is graded geometrically round every conductor corner and refined
where the field energy is, until the capacitance changes by less than
``tol`` between passes, as the planar solver does.

Lengths are mm; the result is in pF.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence

import numpy as np
import scipy.sparse.linalg as spla
import triangle as tr

from fysa.solver2d.fem import EPS0, _stiffness

log = logging.getLogger(__name__)

#: ``(r0, r1, z0, z1)`` in mm.
Box = tuple[float, float, float, float]
#: ``(z0, z1, relative permittivity)``.
DielectricSlab = tuple[float, float, float]

#: Grading rings go down to this fraction of the smallest feature.
GRADING_DEPTH = 1.0 / 64


def _union(boxes: Sequence[Box]):
    import shapely
    from shapely.ops import unary_union
    return unary_union([shapely.box(r0, z0, r1, z1) for r0, r1, z0, z1 in boxes
                        if r1 > r0 and z1 > z0])


def _polygons(geom) -> list:
    if geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [g for g in getattr(geom, "geoms", ()) if g.geom_type == "Polygon"]


def _pslg(free, sig, gnd, slabs: Sequence[DielectricSlab], r_max: float, feat: float) -> dict:
    """Vertices and segments for Triangle: the free region's outline,
    the dielectric interfaces inside it, and grading points at the corners."""
    import shapely
    from shapely.ops import unary_union
    lines = [free.boundary]
    for z in sorted({z for s in slabs for z in s[:2]}):
        cut = shapely.LineString([(0.0, z), (r_max, z)]).intersection(free)
        if not cut.is_empty:
            lines.append(cut)
    noded = unary_union(lines)
    ids: dict[tuple[int, int], int] = {}
    xy: list[tuple[float, float]] = []
    segs: set[tuple[int, int]] = set()

    def vid(x: float, y: float) -> int:
        k = (round(x * 1e7), round(y * 1e7))
        if k not in ids:
            ids[k] = len(xy)
            xy.append((x, y))
        return ids[k]

    for ln in getattr(noded, "geoms", [noded]):
        if ln.geom_type != "LineString":
            continue
        c = list(ln.coords)
        for (xa, ya), (xb, yb) in zip(c, c[1:], strict=False):
            a, b = vid(xa, ya), vid(xb, yb)
            if a != b:
                segs.add((min(a, b), max(a, b)))
    corners = {(round(x, 7), round(y, 7)) for body in (sig, gnd) for p in _polygons(body)
               for x, y in p.exterior.coords}
    ring: list[tuple[float, float]] = []
    for cx, cy in corners:
        r = feat * 0.5
        while r > feat * GRADING_DEPTH:
            for k in range(8):
                a = (k + 0.5) * np.pi / 4
                ring.append((cx + r * np.cos(a), cy + r * np.sin(a)))
            r *= 0.5
    if ring:
        pts = np.array(ring)
        # Clear of every outline by a good fraction of its own ring radius,
        # so that no sliver triangle is forced.
        inside = shapely.contains_xy(free.buffer(-feat * GRADING_DEPTH / 4), pts[:, 0], pts[:, 1])
        for x, y in pts[inside]:
            vid(float(x), float(y))
    # No hole points: a conductor that reaches the box's edge is a concavity
    # of the outline, which Triangle leaves out by itself, and a hole point
    # there lies outside the mesh, which can crash it. Any triangles left
    # inside a conductor have all their nodes held at its voltage and take
    # no part in the answer.
    return {"vertices": np.array(xy, float), "segments": np.array(sorted(segs), int)}


def axisym_capacitance_pf(signal: Sequence[Box], ground: Sequence[Box], *, r_max: float,
                          z_lo: float, z_hi: float, slabs: Sequence[DielectricSlab] = (),
                          tol: float = 2e-3, max_passes: int = 8,
                          max_nodes: int = 60_000) -> float:
    """Capacitance (pF) between the *signal* and *ground* bodies of
    revolution inside the cylinder ``r <= r_max``, ``z_lo <= z <= z_hi``."""
    _xy, q = axisym_charges_pf(signal, ground, r_max=r_max, z_lo=z_lo, z_hi=z_hi, slabs=slabs,
                               tol=tol, max_passes=max_passes, max_nodes=max_nodes)
    return float(q.sum())


def axisym_charges_pf(signal: Sequence[Box], ground: Sequence[Box], *, r_max: float,
                      z_lo: float, z_hi: float, slabs: Sequence[DielectricSlab] = (),
                      tol: float = 2e-3, max_passes: int = 8,
                      max_nodes: int = 60_000) -> tuple[np.ndarray, np.ndarray]:
    """Where the charge of :func:`axisym_capacitance_pf` is: the points
    ``(r, z)`` of the signal bodies' surface and the charge at each (pC at
    1 V, so pF). They add up to the capacitance."""
    import shapely
    domain = shapely.box(0.0, z_lo, r_max, z_hi)
    sig = _union(signal).intersection(domain)
    gnd = _union(ground).intersection(domain)
    if sig.is_empty or gnd.is_empty:
        return np.zeros((0, 2)), np.zeros(0)
    if sig.intersects(gnd):
        raise ValueError("signal and ground bodies touch")
    free = domain.difference(sig).difference(gnd)
    sizes = [sig.distance(gnd)]
    for r0, r1, z0, z1 in (*signal, *ground):
        sizes += [r1 - r0, z1 - z0]
    feat = max(min(x for x in sizes if x > 0), 1e-3)
    m = tr.triangulate(_pslg(free, sig, gnd, slabs, r_max, feat), "pq30Q")
    tol_xy = 1e-6 * max(r_max, z_hi - z_lo)
    prev = None
    for _ in range(max_passes):
        xy, tris = m["vertices"], m["triangles"]
        cen = xy[tris].mean(axis=1)
        er = np.ones(len(tris))
        for z0, z1, e in slabs:
            er[(cen[:, 1] >= z0) & (cen[:, 1] <= z1)] = e
        coef = er * cen[:, 0]
        K = _stiffness(xy, tris, coef)
        pts = shapely.points(xy)
        on_sig = shapely.distance(pts, sig) <= tol_xy
        on_gnd = shapely.distance(pts, gnd) <= tol_xy
        free_n = np.nonzero(~(on_sig | on_gnd))[0]
        phi = np.zeros(len(xy))
        phi[on_sig] = 1.0
        phi[free_n] = spla.splu(K[free_n][:, free_n].tocsc()).solve(-(K[free_n] @ phi))
        charge = (K @ phi)[on_sig] * 2.0 * np.pi * EPS0 * 1e-3 * 1e12
        c_pf = float(charge.sum())
        if prev is not None and abs(c_pf - prev) <= tol * abs(c_pf):
            break
        if len(xy) > max_nodes:
            log.warning("Axisymmetric solve stopped at %d nodes before converging", len(xy))
            break
        prev = c_pf
        p = xy[tris]
        area2 = ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                 - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
        ph = phi[tris]
        gx = (ph[:, 0] * (p[:, 1, 1] - p[:, 2, 1]) + ph[:, 1] * (p[:, 2, 1] - p[:, 0, 1])
              + ph[:, 2] * (p[:, 0, 1] - p[:, 1, 1])) / area2
        gy = (ph[:, 0] * (p[:, 2, 0] - p[:, 1, 0]) + ph[:, 1] * (p[:, 0, 0] - p[:, 2, 0])
              + ph[:, 2] * (p[:, 1, 0] - p[:, 0, 0])) / area2
        energy = coef * (gx * gx + gy * gy) * np.abs(area2) / 2
        area = np.abs(area2) / 2
        thresh = np.quantile(energy, 0.85)
        m = tr.triangulate({**m, "triangle_max_area": np.where(energy > thresh, area / 4.0, area)},
                           "rpq30aQ")
    return xy[on_sig], charge
