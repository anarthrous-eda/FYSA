"""From probe records to S-parameters at the structure itself.

Each run drives one port and records the voltage and current at every port.
With all N runs, ``V = Z I`` gives the impedance matrix without assuming
anything about the lines' impedance. A line port is measured ``ref_mm`` away
from the point it belongs to; the feed line in between is taken off by moving
V and I along it with the line's own propagation constant and impedance,

    V(at point) = V cosh(g l) - Z0 I sinh(g l)
    I(at point) = I cosh(g l) - V sinh(g l) / Z0

(the transmission-line equations; Pozar, Microwave Engineering, section 2.1),
both read from the solve: the voltage on three grid lines and the current
between them give ``g^2 = V''/V`` and ``Z0^2 = V V' / (I I')`` in the form
openEMS's own microstrip port uses. The values are fitted over frequency with
a few smooth terms, because the direct estimate is useless where a standing
wave has a null.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from fysa.solver3d.mesh import C0, Grid
from fysa.solver3d.model import LinePort, Model3D
from fysa.solver3d.openems import SolverError, port_probes, read_probe

Z_REF = 50.0


@dataclass
class LineFit:
    """A feed line as the solve sees it: real impedance and propagation."""
    z0: np.ndarray
    gamma: np.ndarray              # 1/m
    eps_eff: np.ndarray


def dft(t: np.ndarray, v: np.ndarray, f: np.ndarray) -> np.ndarray:
    dt = float(t[1] - t[0])
    out = np.empty(len(f), complex)
    for i in range(0, len(f), 32):
        w = np.exp(-2j * math.pi * np.outer(f[i:i + 32], t))
        out[i:i + 32] = w @ v
    return out * dt * 2.0


def _records(folder: Path, m: Model3D, f: np.ndarray) -> list[dict]:
    out = []
    for n, p in enumerate(m.ports):
        if isinstance(p, LinePort):
            u = []
            for k in range(3):
                parts = [dft(*read_probe(folder / f"u{n}_{k}_{r}"), f)
                         for r in range(len(p.refs))]
                u.append(sum(parts) / len(parts))
            i = [dft(*read_probe(folder / f"i{n}_{k}"), f) for k in range(2)]
            out.append({"u": u, "i": i})
        else:
            out.append({"u": [dft(*read_probe(folder / f"u{n}"), f)],
                        "i": [dft(*read_probe(folder / f"i{n}"), f)]})
    return out


def _robust_fit(f: np.ndarray, y: np.ndarray, w: np.ndarray, terms) -> np.ndarray:
    a = np.stack([t(f) for t in terms], axis=1)
    use = np.isfinite(y) & (w > 0)
    if use.sum() < 2 * a.shape[1]:
        raise SolverError("The feed line's impedance could not be read from the solve.")
    c = np.zeros(a.shape[1])
    for _ in range(8):
        sw = np.sqrt(w[use])
        c = np.linalg.lstsq(a[use] * sw[:, None], y[use] * sw, rcond=None)[0]
        r = np.abs(y - a @ c)
        lim = 3.0 * np.median(r[use]) + 1e-12
        new = np.isfinite(y) & (w > 0) & (r <= lim)
        if new.sum() < 2 * a.shape[1] or (new == use).all():
            break
        use = new
    return a @ c


def fit_line(m: Model3D, g: Grid, p: LinePort, rec: dict, f: np.ndarray) -> LineFit:
    """The feed line of *p* from the run that drove it."""
    pr = port_probes(m, g, p)
    du = abs(pr["u"][2] - pr["u"][0]) * 1e-3
    di = abs(pr["i"][1] - pr["i"][0]) * 1e-3
    v, i = rec["u"][1], (rec["i"][0] + rec["i"][1]) / 2
    dv, dcur = (rec["u"][2] - rec["u"][0]) / du, (rec["i"][1] - rec["i"][0]) / di
    with np.errstate(all="ignore"):
        g2 = dv * dcur / (v * i)
        z2 = v * dv / (i * dcur)
        ee = np.real(-g2) * (C0 / (2 * math.pi * f)) ** 2
        z = np.sqrt(np.real(z2))
        # The estimate is worst where V or I has a null, and at low
        # frequency where the three lines read nearly the same.
        a, b = np.abs(v), np.abs(i) * np.nanmedian(np.where(np.isfinite(z), z, np.nan))
        w = (np.minimum(a, b) / np.maximum(a, b)) ** 2 * np.minimum(f / f[-1], 0.5)
    w = np.where(np.isfinite(w) & (ee > 1.0) & (ee < 25.0) & (f > 0.1 * f[-1]), w, 0.0)
    x = f / f[-1]
    terms = (lambda q: np.ones_like(q), lambda q: q ** 2)
    ee_fit = _robust_fit(x, ee, w, terms)
    z_fit = _robust_fit(x, z, w, terms)
    beta = 2 * math.pi * f / C0 * np.sqrt(ee_fit)
    alpha = np.zeros_like(f)
    if m.losses:
        with np.errstate(all="ignore"):
            al = np.imag(g2) / (2 * beta)                # g^2 = (a + jb)^2, a << b
        alpha = np.maximum(_robust_fit(x, al, w, (np.sqrt, lambda q: q)), 0.0)
    return LineFit(z_fit, alpha + 1j * beta, ee_fit)


@dataclass
class PortResult:
    freqs_hz: np.ndarray
    s: np.ndarray                      # (F, N, N), 50 ohm
    lines: dict[int, LineFit]
    reciprocity: float                 # largest |Sij - Sji|


def assemble(m: Model3D, g: Grid, folders: list[Path], f: np.ndarray,
             shift_mm: float = 0.0) -> PortResult:
    """S-parameters from the N runs in *folders* (run n drove port n).
    *shift_mm* leaves that much of each feed line on."""
    n = len(m.ports)
    recs = [_records(d, m, f) for d in folders]
    lines = {k: fit_line(m, g, p, recs[k][k], f)
             for k, p in enumerate(m.ports) if isinstance(p, LinePort)}
    v = np.empty((len(f), n, n), complex)
    i = np.empty((len(f), n, n), complex)
    for run, rec in enumerate(recs):
        for k, p in enumerate(m.ports):
            if isinstance(p, LinePort):
                ln = lines[k]
                pr = port_probes(m, g, p)
                at = abs(pr["u"][1] - (p.x, p.y)[p.axis])
                vk, ik = rec[k]["u"][1], (rec[k]["i"][0] + rec[k]["i"][1]) / 2
                # The mean of two currents a cell apart, back at the middle
                # line: I(+d) + I(-d) = 2 I cosh(g d) (d: half the spacing),
                # and the pair may sit off the middle on an uneven grid.
                d = abs(pr["i"][1] - pr["i"][0]) / 2 * 1e-3
                off = (pr["i"][0] + pr["i"][1]) / 2 - pr["u"][1]
                off = -p.sign * off * 1e-3                # >0: towards the structure
                gm = ln.gamma
                ik = ik / np.cosh(gm * d)
                ik = ik + off * gm / ln.z0 * vk
                th = gm * (at - shift_mm) * 1e-3
                v[:, k, run] = vk * np.cosh(th) - ln.z0 * ik * np.sinh(th)
                i[:, k, run] = ik * np.cosh(th) - vk / ln.z0 * np.sinh(th)
            else:
                v[:, k, run], i[:, k, run] = rec[k]["u"][0], rec[k]["i"][0]
    # S = (V - Z0 I)(V + Z0 I)^-1 for real equal references.
    a, b = v + Z_REF * i, v - Z_REF * i
    s = np.linalg.solve(a.transpose(0, 2, 1), b.transpose(0, 2, 1)).transpose(0, 2, 1)
    if not np.isfinite(s).all():
        raise SolverError("The solve gave no usable S-parameters.")
    asym = float(np.max(np.abs(s - s.transpose(0, 2, 1)))) if n > 1 else 0.0
    return PortResult(f, (s + s.transpose(0, 2, 1)) / 2, lines, asym)
