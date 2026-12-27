"""Transmission-line blocks: per-unit-length matrices and losses from what the
user typed, a cross-section, RLGC values or a Touchstone file.

* **simple** - Z0 (or Zdiff and the common-mode impedance) and an effective
  Dk, with an optional loss in dB/mm at one frequency, split evenly between
  conductor loss (as sqrt f, with the matching internal reactance so the
  line stays causal) and dielectric loss (as f, Djordjevic-Sarkar).
* **stackup** - a microstrip or stripline cross-section solved by FYSA's 2D
  field solver (:mod:`fysa.solver2d`); skin-effect and rough-copper
  resistance and wideband dielectric loss as on the board
  (:mod:`fysa.sim.loss`).
* **rlgc** - L, C (and mutual terms for a pair), DC and skin resistance, a
  loss tangent: the W-element form.
* **touchstone** - an S-parameter file, with its ports mapped to the
  line's ends.

A **via** block is a line too: its barrel (:func:`via_line`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from fysa.sim import loss as lossmod
from fysa.sim import netparams
from fysa.sim.circuit import FreqFn
from fysa.sim.netgraph import barrel_z0
from fysa.sim.touchstone import Network, read_touchstone
from fysa.solver2d.fem import CrossSection, Slab, Strip
from fysa.solver2d.lines import LineParams, solve_lines
from fysa.prelayout.topology import Block

C_LIGHT = 299_792_458.0
NP_PER_DB = 1.0 / 8.685889638


@dataclass
class LineModel:
    """N conductors (1, or 2 for a pair) of *length_m*: per-metre L and C
    matrices and loss functions of frequency (``r_fn`` the series
    impedance beyond jwL, ``g_fn`` the shunt admittance beyond jwC, each
    (F, N, N) or (F,)). A Touchstone line has *network* and *ports*
    instead."""
    n: int
    length_m: float
    L: np.ndarray | None = None
    C: np.ndarray | None = None
    r_fn: FreqFn | None = None
    g_fn: FreqFn | None = None
    network: Network | None = None
    ports: tuple[int, ...] = ()
    summary: str = ""
    delay_s: float = 0.0
    impedance: float = 0.0          # Z0, or Zdiff for a pair
    section: LineParams | None = None  # cached field solution for stackup lines


def _ds_g(C: np.ndarray, dk: float, df: float, f_ref: float):
    """Shunt admittance beyond jwC of a dielectric following Djordjevic-
    Sarkar (fitted to *dk*, *df* at *f_ref*), proportional to *C*."""
    def g(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(np.asarray(f, float), 1.0)
        eps = lossmod.djordjevic_sarkar(fr, dk, df, f_ref)
        w = 2 * np.pi * fr
        fac = (w * (-eps.imag) / dk) + 1j * w * (eps.real / dk - 1.0)
        return fac[:, None, None] * C[None]
    return g


def _skin_r(r_dc: np.ndarray, r_ac_at: np.ndarray, f_ref: float):
    """Series impedance beyond jwL: DC resistance blended with a skin
    resistance growing as sqrt f, plus the equal internal reactance."""
    def r(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(np.asarray(f, float), 1.0)
        rac = r_ac_at[None] * np.sqrt(fr / f_ref)[:, None, None]
        return np.sqrt(r_dc[None] ** 2 + rac ** 2) + 1j * rac
    return r


def simple_line(b: Block) -> LineModel:
    length = b.si("length_mm")
    eps = float(b.p("eps_eff"))
    v = C_LIGHT / math.sqrt(max(eps, 1.0))
    alpha = float(b.p("loss_db_per_mm")) * 1e3 * NP_PER_DB     # Np/m at f0
    f0 = b.si("loss_at_ghz")
    if b.is_diff:
        zo, ze = float(b.p("zdiff_ohm")) / 2, 2 * float(b.p("zcomm_ohm"))
        L = np.array([[ze + zo, ze - zo], [ze - zo, ze + zo]]) / (2 * v)
        C = np.array([[1 / zo + 1 / ze, -(1 / zo - 1 / ze)],
                      [-(1 / zo - 1 / ze), 1 / zo + 1 / ze]]) / (2 * v)
        z_mode = zo
        summary = f"Zdiff {2 * zo:g} ohm, Zcm {ze / 2:g} ohm"
        imp = 2 * zo
    else:
        z0 = float(b.p("z0_ohm"))
        L, C = np.array([[z0 / v]]), np.array([[1 / (z0 * v)]])
        z_mode = z0
        summary = f"Z0 {z0:g} ohm"
        imp = z0
    n = L.shape[0]
    r_fn = g_fn = None
    if alpha > 0:
        r_at = np.eye(n) * 2 * z_mode * alpha / 2               # half the loss: conductor
        r_fn = _skin_r(np.zeros((n, n)), r_at, f0)
        tand = (alpha / 2) * C_LIGHT / (math.pi * f0 * math.sqrt(eps))
        g_fn = _ds_g(C, eps, tand, f0)
        summary += f", {b.p('loss_db_per_mm'):g} dB/mm @ {f0 / 1e9:g} GHz"
    delay = length / v
    summary += f", {delay * 1e12:.0f} ps"
    return LineModel(n, length, L, C, r_fn, g_fn, summary=summary, delay_s=delay,
                     impedance=imp)


@lru_cache(maxsize=256)
def _solve_section(structure: str, w: float, gap: float, t: float, h: float, h2: float,
                   er: float, df: float, mask_t: float, mask_er: float, pair: bool
                   ) -> LineParams:
    widths = (w, w) if pair else (w,)
    span = sum(widths) + (gap if pair else 0.0)
    slabs = [Slab(0.0, h, er, df)]
    if structure == "stripline":
        top = h + t + h2
        slabs = [Slab(0.0, top, er, df)]
        half = 8.0 * top + span
        ground_top = True
    else:
        if mask_t > 0:
            slabs.append(Slab(h, h + t + mask_t, mask_er, 0.0))
        top = 60.0 * max(h + t, span / 4)
        half = top + span
        ground_top = False
    x = -span / 2
    strips = []
    for i, wi in enumerate(widths):
        strips.append(Strip(f"t{i}", x, x + wi, h, h + t))
        x += wi + gap
    xs = CrossSection(strips=tuple(strips), slabs=tuple(slabs), top=top, half_width=half,
                      ground_top=ground_top)
    return solve_lines(xs)


def stackup_line(b: Block) -> LineModel:
    w = float(b.p("width_mm"))
    t = float(b.p("thickness_um")) * 1e-3
    h = float(b.p("height_mm"))
    h2 = float(b.p("height2_mm"))
    er, df = float(b.p("er")), float(b.p("df"))
    gap = float(b.p("gap_mm")) if b.is_diff else 0.0
    structure = str(b.p("structure"))
    mask_t = float(b.p("mask_um")) * 1e-3 if structure == "microstrip" else 0.0
    lp = _solve_section(structure, round(w, 6), round(gap, 6), round(t, 6), round(h, 6),
                        round(h2, 6), er, df, round(mask_t, 6), float(b.p("mask_er")),
                        b.is_diff)
    L, C = lp.L.copy(), lp.C.copy()
    n = L.shape[0]
    length = b.si("length_mm")
    eps_eff = float(lp.C[0, 0] / lp.C0[0, 0])
    tan_eff = float(lp.G_per_omega[0, 0] / lp.C[0, 0]) if lp.C[0, 0] else df
    rough = lossmod.Hammerstad(float(b.p("roughness_um")) * 1e-6) \
        if float(b.p("roughness_um")) > 0 else None
    w_m, t_m, h_m = w * 1e-3, t * 1e-3, h * 1e-3
    h2_m = h2 * 1e-3 if structure == "stripline" else None

    def r_fn(f: np.ndarray) -> np.ndarray:
        fr = np.maximum(np.asarray(f, float), 1.0)
        rr = lossmod.conductor_resistance(fr, w_m, t_m, roughness=rough, h_m=h_m,
                                          h2_m=h2_m)
        rac = lossmod.ac_resistance(fr, w_m, t_m, roughness=rough, h_m=h_m, h2_m=h2_m)
        li = lossmod.internal_inductance(fr, rac)
        z = rr + 1j * 2 * np.pi * fr * li
        return z[:, None, None] * np.eye(n)[None]
    g_fn = _ds_g(C, eps_eff, max(tan_eff, 0.0), 1e9) if tan_eff > 0 else None
    v = 1.0 / math.sqrt(L[0, 0] * C[0, 0])
    if b.is_diff:
        imp = lp.zdiff()
        summary = f"Zdiff {imp:.1f} ohm"
    else:
        imp = lp.z0()
        summary = f"Z0 {imp:.1f} ohm"
    delay = length / v
    summary += f", eps_eff {eps_eff:.2f}, {delay * 1e12:.0f} ps"
    return LineModel(n, length, L, C, r_fn, g_fn, summary=summary, delay_s=delay,
                     impedance=imp, section=lp)


def rlgc_line(b: Block) -> LineModel:
    l_, c_ = b.si("l_nh_per_mm"), b.si("c_pf_per_mm")
    if b.is_diff:
        lm, cm = b.si("lm_nh_per_mm"), b.si("cm_pf_per_mm")
        L = np.array([[l_, lm], [lm, l_]])
        C = np.array([[c_, -cm], [-cm, c_]])
    else:
        L, C = np.array([[l_]]), np.array([[c_]])
    n = L.shape[0]
    r0, rs = b.si("r_ohm_per_mm"), b.si("rs_ohm_per_mm")
    r_fn = _skin_r(np.eye(n) * r0, np.eye(n) * rs, 1e9) if (r0 > 0 or rs > 0) else None
    tand = float(b.p("tand"))
    g_fn = None
    if tand > 0:
        def g_fn(f: np.ndarray, C=C, tand=tand) -> np.ndarray:
            w = 2 * np.pi * np.maximum(np.asarray(f, float), 1.0)
            return (w * tand)[:, None, None] * C[None]
    length = b.si("length_mm")
    v = 1.0 / math.sqrt(L[0, 0] * C[0, 0])
    if b.is_diff:
        zo = math.sqrt((L[0, 0] - L[0, 1]) / (C[0, 0] - C[0, 1]))
        imp, summary = 2 * zo, f"Zdiff {2 * zo:.1f} ohm"
    else:
        imp = math.sqrt(L[0, 0] / C[0, 0])
        summary = f"Z0 {imp:.1f} ohm"
    delay = length / v
    summary += f", {delay * 1e12:.0f} ps"
    return LineModel(n, length, L, C, r_fn, g_fn, summary=summary, delay_s=delay,
                     impedance=imp)


def parse_ports(text: str, n: int) -> tuple[int, ...]:
    """'1,2,3,4' -> zero-based port indices; blank: 0..n-1."""
    if not text.strip():
        return tuple(range(n))
    try:
        out = tuple(int(x) - 1 for x in text.replace(";", ",").replace(" ", ",").split(",")
                    if x.strip())
    except ValueError:
        raise ValueError(f"port order {text!r}: use numbers separated by commas") from None
    if len(out) != n:
        raise ValueError(f"port order {text!r}: needs {n} port numbers")
    return out


def touchstone_line(b: Block, path: Path) -> LineModel:
    net = load_network(path)
    need = 4 if b.is_diff else 2
    if net.n_ports != need:
        raise ValueError(f"{path.name} has {net.n_ports} ports; a "
                         f"{'pair' if b.is_diff else 'single line'} needs {need}")
    ports = parse_ports(str(b.p("port_map")), need)
    if sorted(ports) != list(range(need)):
        raise ValueError(f"port order {b.p('port_map')!r} must use each port once")
    delay = network_delay(net)
    summary = f"{path.name}, {net.freqs_hz[-1] / 1e9:g} GHz, ~{delay * 1e12:.0f} ps"
    return LineModel(need // 2, 0.0, network=net, ports=ports, summary=summary, delay_s=delay)


_networks: dict[tuple[Path, int, int], Network] = {}


def load_network(path: Path) -> Network:
    p = path.resolve()
    st = p.stat()
    key = (p, st.st_mtime_ns, st.st_size)
    hit = _networks.get(key)
    if hit is None:
        hit = read_touchstone(p)
        _networks[key] = hit
    return hit


def network_delay(net: Network) -> float:
    """The bulk delay of the strongest transmission term (group delay from
    its unwrapped phase), for interpolating without smearing the phase."""
    n = net.n_ports
    if n < 2:
        return 0.0
    mag = np.abs(net.s).mean(axis=0)
    np.fill_diagonal(mag, 0.0)
    i, j = np.unravel_index(int(np.argmax(mag)), mag.shape)
    f = net.freqs_hz
    ph = np.unwrap(np.angle(net.s[:, i, j]))
    if len(f) < 3 or f[-1] <= f[0]:
        return 0.0
    slope = np.polyfit(f, ph, 1)[0]
    return max(0.0, float(-slope / (2 * np.pi)))


def network_admittance(net: Network, delay: float):
    """Y(f) of a Touchstone network on any frequency grid (interpolated,
    end values held).

    A lossless thru has ``S = [[0, 1], [1, 0]]`` at DC (and at every half
    wavelength), where ``I + S`` is singular and Y infinite. S is shrunk by
    one part in a million first - a loss far below any measurement - so Y
    is always finite (a near-short where the network is a short)."""
    def y(f: np.ndarray) -> np.ndarray:
        s = netparams.interpolate(net.freqs_hz, net.s, np.maximum(np.asarray(f, float), 0.0),
                                  delay_s=delay)
        return netparams.s_to_y(s * (1.0 - 1e-6), net.z0)
    return y


def line_model(b: Block, resolve) -> LineModel:
    d = b.p("definition")
    if d == "simple":
        return simple_line(b)
    if d == "stackup":
        return stackup_line(b)
    if d == "rlgc":
        return rlgc_line(b)
    path = resolve(b.p("sparam_file"))
    if path is None or not path.exists():
        raise ValueError(f"{b.id}: Touchstone file not found")
    return touchstone_line(b, path)


# --- vias ---------------------------------------------------------------------------------

def via_line(b: Block) -> LineModel:
    """A via block's barrel between its two layers: the coaxial line board
    mode uses (:func:`fysa.sim.netgraph.barrel_z0`), lossless; a pair is two
    of them, uncoupled. Its stubs are more of the same line."""
    er = max(float(b.p("er")), 1.0)
    if b.p("definition") == "geometry":
        z0 = barrel_z0(float(b.p("drill_mm")), float(b.p("antipad_mm")), er)
    else:
        z0 = max(float(b.p("z0_ohm")), 1e-3)
    n = 2 if b.is_diff else 1
    v = C_LIGHT / math.sqrt(er)
    length = b.si("length_mm")
    delay = length / v
    summary = f"Z0 {z0:.1f} ohm" + (" per leg" if n == 2 else "")
    stub = max(b.si("stub_a_mm"), b.si("stub_b_mm"))
    if stub > 0:
        summary += f", stub resonance {v / (4 * stub) / 1e9:.3g} GHz"
    summary += f", {delay * 1e12:.3g} ps"
    return LineModel(n, length, np.eye(n) * z0 / v, np.eye(n) / (z0 * v), summary=summary,
                     delay_s=delay, impedance=z0)


# --- coupled lines (crosstalk) ------------------------------------------------------------

def parse_matrix(text: str, n: int) -> np.ndarray:
    """``"a b; c d"`` -> an n x n symmetric matrix. Raises ValueError."""
    rows = [r for r in text.replace(",", " ").split(";") if r.strip()]
    try:
        m = np.array([[float(x) for x in r.split()] for r in rows], dtype=float)
    except ValueError:
        raise ValueError("use numbers, rows separated by ';'") from None
    if m.shape != (n, n):
        raise ValueError(f"needs {n} rows of {n} numbers")
    if not np.allclose(m, m.T, rtol=1e-6, atol=1e-12):
        raise ValueError("must be symmetric")
    return m


@lru_cache(maxsize=128)
def _solve_multi(structure: str, n: int, w: float, s: float, t: float, h: float, h2: float,
                 er: float, df: float, mask_t: float, mask_er: float) -> LineParams:
    span = n * w + (n - 1) * s
    if structure == "stripline":
        top = h + t + h2
        slabs = [Slab(0.0, top, er, df)]
        half, ground_top = 8.0 * top + span, True
    else:
        slabs = [Slab(0.0, h, er, df)]
        if mask_t > 0:
            slabs.append(Slab(h, h + t + mask_t, mask_er, 0.0))
        top = 60.0 * max(h + t, span / 4)
        half, ground_top = top + span, False
    x = -span / 2
    strips = []
    for i in range(n):
        strips.append(Strip(f"t{i}", x, x + w, h, h + t))
        x += w + s
    return solve_lines(CrossSection(strips=tuple(strips), slabs=tuple(slabs), top=top,
                                    half_width=half, ground_top=ground_top))


def coupled_line(b: Block) -> LineModel:
    """N coupled single-ended lines (see the ``coupled`` block)."""
    from fysa.sim.circuit import coupled_lc_n
    n = max(2, min(8, int(b.p("n_lines"))))
    length = b.si("length_mm")
    d = b.p("definition")
    r_fn = g_fn = None
    if d == "simple":
        z0, eps = float(b.p("z0_ohm")), float(b.p("eps_eff"))
        kb = float(b.p("next_pct")) / 100.0
        k = np.zeros((n, n))
        for i in range(n - 1):
            k[i, i + 1] = k[i + 1, i] = 2.0 * kb        # kL = kC: homogeneous
        L, C, scale = coupled_lc_n([z0] * n, [eps] * n, k, k)
        alpha = float(b.p("loss_db_per_mm")) * 1e3 * NP_PER_DB
        f0 = b.si("loss_at_ghz")
        if alpha > 0:
            r_fn = _skin_r(np.zeros((n, n)), np.eye(n) * z0 * alpha, f0)
            tand = (alpha / 2) * C_LIGHT / (math.pi * f0 * math.sqrt(eps))
            g_fn = _ds_g(C, eps, tand, f0)
        summary = f"{n} x Z0 {z0:g} ohm, Kb {b.p('next_pct'):g} %"
        if scale < 1.0:
            summary += f" (coupling scaled {scale:.2f} to be physical)"
    elif d == "stackup":
        w, s = float(b.p("width_mm")), float(b.p("spacing_mm"))
        t = float(b.p("thickness_um")) * 1e-3
        h, h2 = float(b.p("height_mm")), float(b.p("height2_mm"))
        er, df = float(b.p("er")), float(b.p("df"))
        structure = str(b.p("structure"))
        mask_t = float(b.p("mask_um")) * 1e-3 if structure == "microstrip" else 0.0
        lp = _solve_multi(structure, n, round(w, 6), round(s, 6), round(t, 6), round(h, 6),
                          round(h2, 6), er, df, round(mask_t, 6), float(b.p("mask_er")))
        L, C = lp.L.copy(), lp.C.copy()
        eps_eff = float(lp.C[0, 0] / lp.C0[0, 0])
        tan_eff = float(lp.G_per_omega[0, 0] / lp.C[0, 0]) if lp.C[0, 0] else df
        rough = lossmod.Hammerstad(float(b.p("roughness_um")) * 1e-6) \
            if float(b.p("roughness_um")) > 0 else None
        w_m, t_m, h_m = w * 1e-3, t * 1e-3, h * 1e-3
        h2_m = h2 * 1e-3 if structure == "stripline" else None

        def r_fn(f: np.ndarray) -> np.ndarray:
            fr = np.maximum(np.asarray(f, float), 1.0)
            rr = lossmod.conductor_resistance(fr, w_m, t_m, roughness=rough, h_m=h_m,
                                              h2_m=h2_m)
            rac = lossmod.ac_resistance(fr, w_m, t_m, roughness=rough, h_m=h_m, h2_m=h2_m)
            li = lossmod.internal_inductance(fr, rac)
            return (rr + 1j * 2 * np.pi * fr * li)[:, None, None] * np.eye(n)[None]
        g_fn = _ds_g(C, eps_eff, max(tan_eff, 0.0), 1e9) if tan_eff > 0 else None
        kb = lp.next_coefficient(0, 1)
        summary = (f"{n} x Z0 {lp.z0(0):.1f} ohm, Kb {kb * 100:.2f} %, "
                   f"FEXT {lp.fext_per_m(0, 1) * 1e12 / 1e3:.3f} ps/mm")
    else:
        L = parse_matrix(str(b.p("l_matrix")), n) * 1e-6       # nH/mm -> H/m
        C = parse_matrix(str(b.p("c_matrix")), n) * 1e-9       # pF/mm -> F/m
        off = ~np.eye(n, dtype=bool)
        C[off] = -np.abs(C[off])                               # Maxwell form
        r0, rs = b.si("r_ohm_per_mm"), b.si("rs_ohm_per_mm")
        if r0 > 0 or rs > 0:
            r_fn = _skin_r(np.eye(n) * r0, np.eye(n) * rs, 1e9)
        tand = float(b.p("tand"))
        if tand > 0:
            def g_fn(f: np.ndarray, C=C, tand=tand) -> np.ndarray:
                w_ = 2 * np.pi * np.maximum(np.asarray(f, float), 1.0)
                return (w_ * tand)[:, None, None] * C[None]
        if np.min(np.linalg.eigvalsh(L)) <= 0 or np.min(np.linalg.eigvalsh(C)) <= 0:
            raise ValueError(f"{b.id}: the L and C matrices must be positive definite")
        z = math.sqrt(L[0, 0] / C[0, 0])
        kl = L[0, 1] / math.sqrt(L[0, 0] * L[1, 1])
        kc = -C[0, 1] / math.sqrt(C[0, 0] * C[1, 1])
        summary = f"{n} x Z0 {z:.1f} ohm, Kb {(kl + kc) / 4 * 100:.2f} %"
    v = 1.0 / math.sqrt(L[0, 0] * C[0, 0])
    delay = length / v
    summary += f", {delay * 1e12:.0f} ps"
    return LineModel(n, length, L, C, r_fn, g_fn, summary=summary, delay_s=delay,
                     impedance=math.sqrt(L[0, 0] / C[0, 0]))
