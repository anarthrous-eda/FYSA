"""Frequency-domain nodal circuit solver.

Every FYSA simulation (crosstalk noise, supply noise, reflections, channels,
S-parameter export) is a linear circuit solved in the frequency domain and
brought back to time through the FFT (:mod:`fysa.sim.waveform`). A
:class:`Circuit` collects elements between named nodes; :meth:`Circuit.solve`
stamps them into the nodal admittance matrix at every frequency, all
frequencies at once, and solves for the node voltages per unit source.

Elements:

* lumped R, L, C and G, and a general impedance given as a function of
  frequency (a capacitor with its ESR and ESL, a pin model ...);
* **multiconductor transmission lines** (:meth:`Circuit.add_mtl`): N coupled
  conductors over a common reference, given per-unit-length L and C
  matrices and optional frequency-dependent R and G. The 2N-port admittance
  comes from the modal solution of the telegrapher's equations (Paul,
  *Analysis of Multiconductor Transmission Lines*, 2nd ed. 2008, ch. 7):
  with Z' = R + jwL, Y' = G + jwC and Z'Y' = T diag(g^2) T^-1,

      Yc = Z'^-1 T diag(g) T^-1,
      Y11 = Y22 = Yc T diag(coth(g l)) T^-1,  Y12 = Y21 = -Yc T diag(csch(g l)) T^-1.

  A single line is the N = 1 case (:meth:`Circuit.add_tline`);
* **N-port blocks** given as admittance matrices over frequency (a
  Touchstone file from FYPA, :mod:`fysa.sim.touchstone`);
* **sources**: a voltage source with a series impedance (Norton form), or a
  current source. Each source is solved as its own right-hand side, so one
  solve gives the transfer from every source to every node and the
  responses superpose.

DC is approached, not reached: frequencies below :data:`F_FLOOR_HZ` are
solved at the floor (inductors then are near-shorts, capacitors near-opens),
and every node has a tiny conductance to ground (SPICE's *gmin*) so a node
held only by capacitors still solves.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

#: Frequencies below this are solved at it (Hz).
F_FLOOR_HZ = 1.0
#: Conductance from every node to ground (S), as SPICE's gmin.
GMIN = 1e-12

GROUND = "0"

#: f (Hz, shape (F,)) -> complex values, shape (F,) or (F, N, N).
FreqFn = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True, slots=True)
class _Branch:
    a: str
    b: str
    y: FreqFn                     # admittance of the branch


@dataclass(frozen=True, slots=True)
class _Block:
    nodes: tuple[str, ...]
    y: FreqFn                     # (F, n, n) admittance seen at ``nodes`` (to ground)
    label: str = ""


@dataclass(frozen=True, slots=True)
class Source:
    name: str
    a: str
    b: str
    #: Series impedance of a voltage source; ``None`` for a current source.
    z: FreqFn | None


@dataclass
class Solution:
    """Node voltages per unit source: :attr:`v` has shape (F, nodes, sources).
    For a voltage source the unit is 1 V of open-circuit source voltage; for
    a current source 1 A."""
    freqs: np.ndarray
    nodes: dict[str, int]
    sources: dict[str, int]
    v: np.ndarray

    def transfer(self, node: str, source: str) -> np.ndarray:
        """The voltage at *node* per unit of *source*, over frequency."""
        if node == GROUND:
            return np.zeros(len(self.freqs), complex)
        return self.v[:, self.nodes[node], self.sources[source]]

    def diff(self, a: str, b: str, source: str) -> np.ndarray:
        return self.transfer(a, source) - self.transfer(b, source)


def _const(value: complex) -> FreqFn:
    return lambda f: np.full(len(f), value, complex)


def _omega(f: np.ndarray) -> np.ndarray:
    return 2.0 * np.pi * np.maximum(np.asarray(f, float), F_FLOOR_HZ)


@dataclass
class Circuit:
    branches: list[_Branch] = field(default_factory=list)
    blocks: list[_Block] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    _nodes: dict[str, int] = field(default_factory=dict)

    # --- nodes ----------------------------------------------------------------

    def _touch(self, *names: str) -> None:
        for n in names:
            if n != GROUND and n not in self._nodes:
                self._nodes[n] = len(self._nodes)

    @property
    def nodes(self) -> dict[str, int]:
        return dict(self._nodes)

    def has_node(self, name: str) -> bool:
        return name == GROUND or name in self._nodes

    # --- lumped elements ---------------------------------------------------------

    def add_admittance(self, a: str, b: str, y: FreqFn) -> None:
        self._touch(a, b)
        self.branches.append(_Branch(a, b, y))

    def add_impedance(self, a: str, b: str, z: FreqFn) -> None:
        self.add_admittance(a, b, lambda f, z=z: 1.0 / z(f))

    def add_r(self, a: str, b: str, ohm: float) -> None:
        self.add_admittance(a, b, _const(1.0 / max(ohm, 1e-9)))

    def add_g(self, a: str, b: str, siemens: float) -> None:
        self.add_admittance(a, b, _const(siemens))

    def add_c(self, a: str, b: str, farad: float) -> None:
        self.add_admittance(a, b, lambda f, c=farad: 1j * _omega(f) * c)

    def add_l(self, a: str, b: str, henry: float) -> None:
        h = max(henry, 1e-18)
        self.add_admittance(a, b, lambda f: 1.0 / (1j * _omega(f) * h))

    def add_rlc_series(self, a: str, b: str, r: float = 0.0, l: float = 0.0,
                       c: float | None = None) -> None:
        """R, L and C in series (a capacitor with ESR and ESL; ``c=None`` for
        no capacitor)."""
        def z(f: np.ndarray, r=r, l=l, c=c) -> np.ndarray:
            w = _omega(f)
            out = r + 1j * w * l + 0j
            if c is not None:
                out = out + 1.0 / (1j * w * c)
            return np.where(np.abs(out) < 1e-9, 1e-9, out)
        self.add_impedance(a, b, z)

    # --- blocks -----------------------------------------------------------------

    def add_block(self, nodes: Sequence[str], y: FreqFn, label: str = "") -> None:
        """An N-port admittance block between *nodes* and ground."""
        self._touch(*nodes)
        self.blocks.append(_Block(tuple(nodes), y, label))

    def add_mtl(self, near: Sequence[str], far: Sequence[str], l_per_m: np.ndarray,
                c_per_m: np.ndarray, length_m: float, *,
                r_per_m: FreqFn | None = None, g_per_m: FreqFn | None = None,
                ref_near: str = GROUND, ref_far: str = GROUND, label: str = "") -> None:
        """N coupled lines from *near* to *far* (conductor i runs from
        ``near[i]`` to ``far[i]``). ``r_per_m``/``g_per_m`` give (F, N, N)
        matrices (or (F,) for one line). The reference conductor is ideal; a
        non-ground reference node (``ref_near``/``ref_far``) is supported
        for the 1-line case only."""
        n = len(near)
        L = np.atleast_2d(np.asarray(l_per_m, float))
        C = np.atleast_2d(np.asarray(c_per_m, float))
        if L.shape != (n, n) or C.shape != (n, n) or len(far) != n:
            raise ValueError("MTL matrices must be N x N for N near and far nodes")
        length = max(float(length_m), 1e-9)

        def y(f: np.ndarray) -> np.ndarray:
            return mtl_admittance(f, L, C, length, r_per_m, g_per_m)
        if ref_near == GROUND and ref_far == GROUND:
            self.add_block([*near, *far], y, label)
            return
        if n != 1:
            raise ValueError("a floating reference is supported for single lines only")
        # Single line over a floating reference: the 2-port acts on the
        # differences (near - ref_near, far - ref_far).
        nodes = [near[0], far[0], ref_near, ref_far]

        def y4(f: np.ndarray) -> np.ndarray:
            y2 = y(f)
            m = np.array([[1, 0, -1, 0], [0, 1, 0, -1]], float)
            return np.einsum("ij,fjk,kl->fil", m.T, y2, m)
        self.add_block(nodes, y4, label)

    def add_tline(self, a: str, b: str, z0: float, delay_s: float, *,
                  r_per_m: FreqFn | None = None, g_per_m: FreqFn | None = None,
                  length_m: float = 1.0, label: str = "") -> None:
        """A single line of impedance *z0* and delay *delay_s*. Losses are per
        metre of a line *length_m* long (the lossless line ignores the
        length)."""
        v = length_m / max(delay_s, 1e-18)
        L = np.array([[z0 / v]])
        C = np.array([[1.0 / (z0 * v)]])
        self.add_mtl([a], [b], L, C, length_m, r_per_m=r_per_m, g_per_m=g_per_m, label=label)

    # --- sources ----------------------------------------------------------------

    def add_vsource(self, name: str, a: str, b: str = GROUND,
                    z: FreqFn | float = 50.0) -> None:
        """A voltage source from *b* to *a* with series impedance *z*."""
        zf: FreqFn = _const(complex(z)) if isinstance(z, (int, float)) else z
        self._touch(a, b)
        self.sources.append(Source(name, a, b, zf))
        # The source impedance loads the circuit whether or not it drives.
        self.add_impedance(a, b, zf)

    def add_isource(self, name: str, a: str, b: str = GROUND) -> None:
        """A current source pushing 1 A into *a* (out of *b*)."""
        self._touch(a, b)
        self.sources.append(Source(name, a, b, None))

    # --- solve ------------------------------------------------------------------

    def admittance_matrix(self, freqs: np.ndarray) -> np.ndarray:
        f = np.asarray(freqs, float)
        n = len(self._nodes)
        Y = np.zeros((len(f), n, n), complex)
        idx = np.arange(n)
        Y[:, idx, idx] += GMIN
        for br in self.branches:
            y = np.broadcast_to(br.y(f), (len(f),))
            ia = self._nodes.get(br.a)
            ib = self._nodes.get(br.b)
            if ia is not None:
                Y[:, ia, ia] += y
            if ib is not None:
                Y[:, ib, ib] += y
            if ia is not None and ib is not None:
                Y[:, ia, ib] -= y
                Y[:, ib, ia] -= y
        for blk in self.blocks:
            yb = blk.y(f)
            ix = [self._nodes.get(nm) for nm in blk.nodes]
            for p, ip in enumerate(ix):
                if ip is None:
                    continue
                for q, iq in enumerate(ix):
                    if iq is None:
                        continue
                    Y[:, ip, iq] += yb[:, p, q]
        return Y

    def solve(self, freqs: np.ndarray, *, chunk: int = 512) -> Solution:
        f = np.asarray(freqs, float)
        n = len(self._nodes)
        srcs = {s.name: i for i, s in enumerate(self.sources)}
        v = np.zeros((len(f), n, len(self.sources)), complex)
        for lo in range(0, len(f), chunk):
            fs = f[lo:lo + chunk]
            Y = self.admittance_matrix(fs)
            rhs = np.zeros((len(fs), n, len(self.sources)), complex)
            for k, s in enumerate(self.sources):
                inj = 1.0 / s.z(fs) if s.z is not None else np.ones(len(fs), complex)
                if s.a in self._nodes:
                    rhs[:, self._nodes[s.a], k] += inj
                if s.b in self._nodes:
                    rhs[:, self._nodes[s.b], k] -= inj
            try:
                v[lo:lo + chunk] = np.linalg.solve(Y, rhs)
            except np.linalg.LinAlgError:
                # A piece of copper joined to nothing else: GMIN is lost beside
                # its own conductances. A gigaohm to ground holds it.
                idx = np.arange(n)
                Y[:, idx, idx] += 1e-9
                v[lo:lo + chunk] = np.linalg.solve(Y, rhs)
        return Solution(freqs=f, nodes=dict(self._nodes), sources=srcs, v=v)

    def port_impedance(self, freqs: np.ndarray, ports: Sequence[tuple[str, str]]) -> np.ndarray:
        """The (F, P, P) impedance matrix seen at *ports* (``(node, return)``
        pairs), with every source in the circuit off (voltage sources keep
        their series impedance)."""
        sub = Circuit(list(self.branches), list(self.blocks), [], dict(self._nodes))
        for i, (a, b) in enumerate(ports):
            sub.add_isource(f"__port{i}", a, b)
        sol = sub.solve(freqs)
        P = len(ports)
        z = np.zeros((len(sol.freqs), P, P), complex)
        for j in range(P):
            for i, (a, b) in enumerate(ports):
                z[:, i, j] = sol.diff(a, b, f"__port{j}")
        return z


# --- MTL ------------------------------------------------------------------------

def _per_f(fn: FreqFn | None, f: np.ndarray, n: int) -> np.ndarray:
    if fn is None:
        return np.zeros((len(f), n, n), complex)
    m = np.asarray(fn(f), complex)
    if m.ndim == 1:
        m = m[:, None, None] * np.eye(n)
    return m


def mtl_admittance(f: np.ndarray, L: np.ndarray, C: np.ndarray, length_m: float,
                   r_per_m: FreqFn | None = None, g_per_m: FreqFn | None = None
                   ) -> np.ndarray:
    """The (F, 2N, 2N) admittance matrix of N coupled lines of *length_m*,
    ports ordered near 1..N, far 1..N (see the module docstring)."""
    f = np.asarray(f, float)
    n = L.shape[0]
    w = _omega(f)[:, None, None]
    Zp = _per_f(r_per_m, f, n) + 1j * w * L[None]
    Yp = _per_f(g_per_m, f, n) + 1j * w * C[None]
    lam, T = np.linalg.eig(Zp @ Yp)
    g = np.sqrt(lam.astype(complex))
    g = np.where(g.real < 0, -g, g)
    x = g * length_m
    # Stable coth / csch for large |x|.
    e2 = np.exp(-2.0 * x)
    coth = (1.0 + e2) / (1.0 - e2)
    csch = 2.0 * np.exp(-x) / (1.0 - e2)
    Ti = np.linalg.inv(T)
    Zi = np.linalg.inv(Zp)
    Yc = Zi @ (T * g[:, None, :]) @ Ti
    A = (T * coth[:, None, :]) @ Ti
    B = (T * csch[:, None, :]) @ Ti
    Y11 = Yc @ A
    Y12 = -(Yc @ B)
    out = np.empty((len(f), 2 * n, 2 * n), complex)
    out[:, :n, :n] = Y11
    out[:, :n, n:] = Y12
    out[:, n:, :n] = Y12
    out[:, n:, n:] = Y11
    return out


def lc_from_line(z0: float, eps_eff: float) -> tuple[float, float]:
    """Per-metre L and C of a line of impedance *z0* and effective Dk."""
    c0 = 299_792_458.0
    v = c0 / np.sqrt(eps_eff)
    return z0 / v, 1.0 / (z0 * v)


def coupled_lc_n(z0: Sequence[float], eps_eff: Sequence[float], k_l: np.ndarray,
                 k_c: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """L and C matrices (per metre) of N lines from their own Z0 and
    effective Dk and the N x N coupling coefficients (as :func:`coupled_lc`).

    Pairwise coefficients measured one pair at a time need not make a
    physical (positive-definite) set. When they don't, the mutual terms are
    scaled down together until they do; the scale (1.0 when untouched) is
    returned so the caller can say so."""
    n = len(z0)
    lc = [lc_from_line(z0[i], eps_eff[i]) for i in range(n)]
    ls = np.array([x[0] for x in lc])
    cs = np.array([x[1] for x in lc])
    kl = np.array(k_l, float)
    kc = np.array(k_c, float)
    scale = 1.0
    for _ in range(40):
        ml = kl * scale
        mc = kc * scale
        np.fill_diagonal(ml, 1.0)
        np.fill_diagonal(mc, 1.0)
        L = ml * np.sqrt(np.outer(ls, ls))
        C = -mc * np.sqrt(np.outer(cs, cs))
        np.fill_diagonal(C, cs)
        if np.min(np.linalg.eigvalsh(L)) > 0 and np.min(np.linalg.eigvalsh(C)) > 0:
            return L, C, scale
        scale *= 0.9
    np.fill_diagonal(kl, 1.0)
    return np.diag(ls), np.diag(cs), 0.0


def coupled_lc(z0: Sequence[float], eps_eff: Sequence[float], k_l: float, k_c: float
               ) -> tuple[np.ndarray, np.ndarray]:
    """L and C matrices (per metre) of two lines with their own Z0 and
    effective Dk and the coupling coefficients kL, kC (as
    :meth:`fysa.solver2d.lines.LineParams.coupling` defines them: kL =
    L12/sqrt(L11 L22), kC = |C12|/sqrt(C11 C22), C the Maxwell matrix)."""
    l1, c1 = lc_from_line(z0[0], eps_eff[0])
    l2, c2 = lc_from_line(z0[1], eps_eff[1])
    lm = k_l * np.sqrt(l1 * l2)
    cm = k_c * np.sqrt(c1 * c2)
    L = np.array([[l1, lm], [lm, l2]])
    C = np.array([[c1, -cm], [-cm, c2]])
    return L, C
