"""Per-unit-length line parameters from two field solves.

A TEM / quasi-TEM line's inductance doesn't depend on the dielectric, so
``L = mu0 eps0 C0^-1``, where ``C0`` is the capacitance with every
dielectric replaced by air. With ``C`` (real dielectrics) that gives the
single-line impedance ``Z0 = sqrt(L / C)``, effective permittivity
``C / C0``, the delay ``sqrt(L C)``, and for a symmetric pair the even / odd
mode impedances.

Crosstalk coefficients (weak coupling, matched terminations):

* backward (NEXT) ``Kb = (kL + kC) / 4``
* forward (FEXT) per unit length ``Kf / len = (kC - kL) / (2 v)``, zero in
  a homogeneous dielectric (stripline)

with ``kL = L12 / sqrt(L11 L22)`` and ``kC = |C12| / sqrt(C11 C22)``
(Maxwell ``C12`` is negative).

R (conductor loss) is left out here: it needs the current distribution
(skin and proximity effect), which an electrostatic solve doesn't give. G
comes from the loss tangents (``G = omega * G_per_omega``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from fysa.solver2d.fem import Capacitance, CrossSection, recession_slope, solve_capacitance

MU0 = 4e-7 * math.pi * 1.00000000055
EPS0 = 8.8541878128e-12
C_LIGHT = 1.0 / math.sqrt(MU0 * EPS0)


@dataclass(frozen=True)
class LineParams:
    """Per-unit-length matrices (SI: F/m, H/m, S/m per rad/s) of the
    conductors in :attr:`names` order."""
    names: tuple[str, ...]
    C: np.ndarray
    C0: np.ndarray
    L: np.ndarray
    G_per_omega: np.ndarray
    n_nodes: int
    #: Skin-effect resistance over the surface resistance (1/m), smooth
    #: copper, the planes included; None for copper of no thickness.
    rac_per_rs: np.ndarray | None = None

    def z0(self, i: int = 0) -> float:
        """Impedance of line *i* with the others held at 0 V (alone when it
        is the only conductor)."""
        return math.sqrt(self.L[i, i] / self.C[i, i])

    def eps_eff(self, i: int = 0) -> float:
        return float(self.C[i, i] / self.C0[i, i])

    def delay_ps_per_mm(self, i: int = 0) -> float:
        return math.sqrt(self.L[i, i] * self.C[i, i]) * 1e12 / 1e3

    def even_odd(self) -> tuple[float, float]:
        """Even- and odd-mode impedance of a symmetric pair (lines 0, 1)."""
        L, C = self.L, self.C
        ze = math.sqrt((L[0, 0] + L[0, 1]) / (C[0, 0] + C[0, 1]))
        zo = math.sqrt((L[0, 0] - L[0, 1]) / (C[0, 0] - C[0, 1]))
        return ze, zo

    def zdiff(self) -> float:
        return 2.0 * self.even_odd()[1]

    def coupling(self, i: int = 0, j: int = 1) -> tuple[float, float]:
        """``(kL, kC)`` between lines *i* and *j*."""
        L, C = self.L, self.C
        kl = float(L[i, j] / math.sqrt(L[i, i] * L[j, j]))
        kc = float(abs(C[i, j]) / math.sqrt(C[i, i] * C[j, j]))
        return kl, kc

    def next_coefficient(self, i: int = 0, j: int = 1) -> float:
        kl, kc = self.coupling(i, j)
        return (kl + kc) / 4.0

    def fext_per_m(self, i: int = 0, j: int = 1) -> float:
        """Forward crosstalk coefficient per metre of coupled length, in
        seconds per metre (multiply by length / rise time for the voltage
        ratio)."""
        kl, kc = self.coupling(i, j)
        v = 1.0 / math.sqrt(self.L[i, i] * self.C[i, i])
        return (kc - kl) / (2.0 * v)


def solve_lines(xs: CrossSection, *, tol: float = 1e-3, resistance: bool = True) -> LineParams:
    """Solve the section with its dielectrics (refining the mesh), then with
    air on the same mesh, and combine. Without *resistance*
    :attr:`LineParams.rac_per_rs` is left out."""
    real = solve_capacitance(xs, tol=tol, keep_mesh=True)
    air_xs = replace(xs, slabs=tuple(replace(s, er=1.0, tand=0.0) for s in xs.slabs))
    air = solve_capacitance(air_xs, mesh=real.mesh)
    L = MU0 * EPS0 * np.linalg.inv(air.C)
    # Wheeler's incremental inductance rule, R = (Rs / mu0) dL/dn, with every
    # copper surface receding by n (lengths in mm here, so 1e3 per metre).
    dc = None
    if resistance:
        assert real.mesh is not None and air.phi is not None
        dc = recession_slope(xs, *real.mesh, air.phi)
    rac = None if dc is None else -L @ dc @ L / (MU0 * EPS0) / MU0 * 1e3
    return LineParams(names=real.names, C=real.C, C0=air.C, L=L,
                      G_per_omega=real.G_per_omega, n_nodes=real.n_nodes, rac_per_rs=rac)


def capacitance_only(xs: CrossSection, *, tol: float = 1e-3) -> Capacitance:
    return solve_capacitance(xs, tol=tol)
