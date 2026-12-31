"""Grid lines for an FDTD solve of a :class:`~fysa.solver3d.model.Model3D`.

FDTD works on a rectangular grid, so everything here is one axis at a time:

1. *Fixed lines* where the result depends on them: the copper heights, the
   ports' measuring planes, the via centres, and two lines at each edge of a
   feed line or plane opening, a third of a cell inside the copper and two
   thirds outside (the rule openEMS's own tutorials use for the field
   singularity at a sheet's edge).
2. A *size field*: the wanted cell at each position is the smallest of
   ``h_i + GROWTH * distance`` over the features, capped at the coarse cell.
   Cells therefore never change size abruptly.
3. Each interval between fixed lines is divided so that its cells follow the
   size field (equal steps of the integral of 1/h).
4. Eight more coarse cells on each side, which openEMS turns into its
   absorbing layer.

Fixed lines closer together than ``MERGE`` of a cell are merged (the less
important one is dropped): the smallest cell sets the time step of the whole
solve. The growth, merge and cell counts are FYSA's own choices, held to by
the convergence figures in ``docs/validation.md``, not from a standard.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from fysa.solver3d.model import LinePort, Model3D

C0 = 299_792_458.0
GROWTH = 0.4
MERGE = 0.6
#: An interval this much longer than a whole number of cells is not given one
#: more: its cells are stretched a little instead of all being made short.
ROUND = 0.4
PML_CELLS = 8
#: A round barrel is drawn as the square post of the same electrical radius,
#: with its faces on grid lines: a circle on a coarse grid keeps only the grid
#: points inside it and comes out too thin. The half side is the radius over
#: ``Gamma(1/4)^2 / (2 pi^1.5) = 1.1803``, the logarithmic capacity of a
#: square of half side 1.
SQUARE = 1 / 1.1803
#: Air between the board's face and the absorbing layer (mm).
AIR_MM = 1.2


@dataclass(frozen=True)
class MeshSettings:
    """``cells`` across the thinnest dielectric a signal trace sits on."""
    cells: float = 3.5
    #: Cells per wavelength (in the densest dielectric, at f_max) far away.
    per_wavelength: float = 12.0
    max_cells: int = 12_000_000


@dataclass(frozen=True)
class Grid:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    fine_mm: float
    coarse_mm: float

    @property
    def cells(self) -> int:
        return (len(self.x) - 1) * (len(self.y) - 1) * (len(self.z) - 1)

    @property
    def time_step_s(self) -> float:
        """The Courant limit of the smallest cells, in vacuum: an estimate
        (openEMS computes its own, which is larger in a dielectric)."""
        m = [float(np.min(np.diff(a))) * 1e-3 for a in (self.x, self.y, self.z)]
        return 1.0 / (C0 * math.sqrt(sum(1.0 / d ** 2 for d in m)))


class _Axis:
    def __init__(self, lo: float, hi: float, coarse: float) -> None:
        self.lo, self.hi, self.coarse = lo, hi, coarse
        self.fixed: list[tuple[int, float, float]] = []     # priority, position, local cell
        self.sources: list[tuple[float, float, float]] = []  # from, to, cell
        self.probes: list[float] = []

    def line(self, pos: float, cell: float, priority: int = 1) -> None:
        if self.lo - 1e-9 <= pos <= self.hi + 1e-9:
            self.fixed.append((priority, pos, cell))

    def size(self, a: float, b: float, cell: float) -> None:
        self.sources.append((min(a, b), max(a, b), cell))

    def edge(self, pos: float, copper: int, cell: float, priority: int = 2) -> None:
        self.line(pos + copper * cell / 3, cell, priority)
        self.line(pos - copper * 2 * cell / 3, cell, priority)
        self.size(pos, pos, cell)

    def h(self, x: np.ndarray) -> np.ndarray:
        out = np.full(len(x), self.coarse)
        for a, b, c in self.sources:
            d = np.maximum(np.maximum(a - x, x - b), 0.0)
            out = np.minimum(out, c + GROWTH * d)
        return out

    def lines(self) -> np.ndarray:
        keep: list[tuple[float, float]] = [(self.lo, 0.0), (self.hi, 0.0)]
        # A measuring plane: the line itself and one equal cell on each side,
        # never divided (the propagation constant comes from differences
        # centred on the middle line, so the two cells must be equal).
        whole: list[tuple[float, float]] = []
        # Planes too close for cells of their own between them share one: a
        # port is read at the line nearest to its plane, wherever that is.
        planes: list[list[float]] = []
        for pos in sorted(self.probes):
            c = float(self.h(np.array([pos]))[0])
            if planes and pos - planes[-1][0] < 3 * c:
                planes[-1].append(pos)
            else:
                planes.append([pos])
        for pos in (round(sum(q) / len(q), 6) for q in planes):
            c = float(self.h(np.array([pos]))[0])
            if any(abs(pos - p) < 1e-6 for p, _ in keep):
                continue
            keep += [(pos - c, c), (pos, c), (pos + c, c)]
            whole += [(pos - c, pos), (pos, pos + c)]
        taken = [(a - 1e-9, b + 1e-9) for a, b in whole]
        for _pri, pos, cell in sorted(self.fixed, key=lambda t: (-t[0], t[1])):
            if any(a <= pos <= b for a, b in taken):
                continue
            if all(abs(pos - p) >= MERGE * max(cell, c) - 1e-9 if c or cell else pos != p
                   for p, c in keep):
                keep.append((pos, cell))
        pts = sorted(p for p, _ in keep)
        out = [np.array(pts[:1])]
        for a, b in zip(pts, pts[1:], strict=False):
            if any(abs(a - p) < 1e-9 and abs(b - q) < 1e-9 for p, q in whole):
                out.append(np.array([b]))
                continue
            t = np.linspace(a, b, 200)
            inv = 1.0 / self.h(t)
            cum = np.concatenate([[0.0], np.cumsum((inv[1:] + inv[:-1]) / 2 * np.diff(t))])
            n = max(1, math.ceil(cum[-1] - ROUND))
            out.append(np.interp(np.linspace(0, cum[-1], n + 1)[1:], cum, t))
        return np.concatenate(out)


def _pad_out(a: np.ndarray, coarse: float) -> np.ndarray:
    """Eight more cells on both sides, growing from the outermost cell to the
    coarse one."""
    def run(step: float) -> list[float]:
        out, pos = [], 0.0
        for _ in range(PML_CELLS + 1):
            step = min(step * (1 + GROWTH), coarse)
            pos += step
            out.append(pos)
        return out
    left = a[0] - np.array(run(a[1] - a[0]))[::-1]
    right = a[-1] + np.array(run(a[-1] - a[-2]))
    return np.concatenate([left, a, right])


def build_grid(m: Model3D, s: MeshSettings | None = None) -> Grid:
    s = s or MeshSettings()
    dk = max(sl.dk for sl in m.slabs)
    coarse = C0 / math.sqrt(dk) / m.f_max_hz * 1e3 / s.per_wavelength
    sheet_z = sorted({round(sh.z, 6) for sh in m.sheets})
    gaps = [(a, b) for a, b in zip(sheet_z, sheet_z[1:], strict=False)]
    signal_z = {round(p.z, 6) for p in m.ports}
    near = [b - a for a, b in gaps if a in signal_z or b in signal_z]
    thin = min(near) if near else min(b - a for a, b in gaps)
    sig = [b for b in m.barrels if b.signal]
    # Across the board the cells follow the barrel and the traces; only up and
    # down must they resolve the thin dielectric itself.
    limits = [1.5 * thin / s.cells]
    if sig:                               # at least four cells across a barrel at 3 cells
        limits.append(min(b.radius for b in sig) * 1.5 / s.cells)
    lines = [p for p in m.ports if isinstance(p, LinePort)]
    if lines:
        limits.append(min(p.width for p in lines) * 1.5 / s.cells)
    fine = min(min(limits), coarse / 2)

    x0, y0, x1, y1 = m.box
    ax = (_Axis(x0, x1, coarse), _Axis(y0, y1, coarse))
    for x, y, r in m.focus:
        ax[0].size(x - r, x + r, fine)
        ax[1].size(y - r, y + r, fine)
    for b in m.barrels:
        c = fine if b.signal else 1.5 * fine
        for a, pos in ((0, b.x), (1, b.y)):
            ax[a].line(pos, c, 1 if b.signal else 0)
            for side in (-1, 1):
                ax[a].line(pos + side * SQUARE * b.radius, c, 6 if b.signal else 2)
            ax[a].size(pos - b.radius, pos + b.radius, c)
    for p in m.ports:
        if isinstance(p, LinePort):
            t = 1 - p.axis
            c_xy = (p.x, p.y)
            ax[t].edge(c_xy[t] - p.width / 2, +1, fine, 4)
            ax[t].edge(c_xy[t] + p.width / 2, -1, fine, 4)
            ax[t].line(c_xy[t], fine, 5)
            ax[p.axis].probes.append(c_xy[p.axis] + p.sign * m.ref_mm)
        else:
            ax[0].line(p.x, fine, 5)
            ax[1].line(p.y, fine, 5)
            ax[0].size(p.x, p.x, fine)
            ax[1].size(p.y, p.y, fine)
    for a, pos, side in m.edges:
        ax[a].edge(pos, side, fine, 3)

    # Match the sheet coordinates above. Adding the three dielectric
    # thicknesses can put the outer boundary an ulp beyond its sheet and
    # create a zero-width cell when the grid is serialised.
    zb, zt = round(m.z_bottom, 6), round(m.z_top, 6)
    az = _Axis(zb - AIR_MM, zt + AIR_MM, coarse)
    for z in {*sheet_z, zb, zt}:
        az.line(z, 0.0, 9)
    for a, b in gaps:
        n = s.cells if a in signal_z or b in signal_z else 1.0
        az.size(a, b, max(min((b - a) / n, 2 * fine), 1e-3))
    for z in (zb, zt):
        az.size(z, z, 1.5 * fine)
    return Grid(_pad_out(ax[0].lines(), coarse), _pad_out(ax[1].lines(), coarse),
                _pad_out(az.lines(), coarse), fine, coarse)
