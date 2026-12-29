"""Cross-sections of the board's traces, built from the stackup, and their
impedance.

For a trace on copper layer *n* the **reference planes are taken to be the
adjacent copper layers** (*n-1* above, *n+1* below), as solid sheets. An
outer layer is microstrip over the next layer in; an inner layer is
(asymmetric) stripline between its neighbours. Phase 1 will find the plane a
trace really runs over from the copper itself; until then this is the usual
design assumption, and every result names the planes it used.

Dielectric slabs follow the stackup ply by ply (thickness, Dk, Df). Two
choices fill in what a slab stack can't say:

* **Beside an inner trace** (the band as thick as the copper) the resin is
  that of the ply above the trace: prepreg flows into the gaps.
* **Soldermask** follows the copper: a coat of the stackup's thickness on the
  bare laminate and on the top and sides of an outer trace. With no mask in the
  stackup the outer trace is bare, in air.
* **Ground copper beside a trace** (*sides*: the distance to it left and
  right) is at 0 V, as thick as the trace, and reaches ``SIDE_WIDTH`` heights
  outwards.
* **A ply with no loss tangent** takes the layer's mean, as the board's loss
  settings do (:func:`layer_df`).

Lengths in mm. Solves are cached per (stackup, layer, widths, gaps).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from fysa.importers.altium.extract import STACK_PLY_COPPER
from fysa.solver2d.fem import (
    CrossSection,
    FieldSolution,
    Slab,
    Strip,
    conformal_mask,
    solve_capacitance,
    solve_field,
)
from fysa.solver2d.lines import LineParams, solve_lines
from fysa.stackup import CopperLayer, Ply, Stackup

MICROSTRIP = "microstrip"
STRIPLINE = "stripline"
#: Ground copper beside a trace is drawn this many heights wide (more changes
#: the impedance by less than 0.1 %).
SIDE_WIDTH = 4.0
#: Loss tangent where the design gives none at all.
DEFAULT_DF = 0.02
#: Distances to the ground copper left and right of a trace (mm); inf: none.
Sides = tuple[float, float]


def layer_df(st: Stackup, layer_id: int) -> float:
    """The thickness-weighted loss tangent of the dielectric around a layer,
    over the plies that give one."""
    c = st.layer(layer_id)
    known = [(p.thickness_mm, p.df) for g in (c.above, c.below) if g is not None
             for p in g.plies if p.df is not None]
    den = sum(t for t, _ in known)
    return sum(t * d for t, d in known) / den if den > 0 else DEFAULT_DF


@dataclass(frozen=True)
class TraceSection:
    section: CrossSection
    kind: str
    refs: tuple[str, ...]          # reference layer names
    height_mm: float               # facing plane to the trace's near face
    thickness_mm: float


def _plies_between(st: Stackup, z0: float, z1: float) -> list[Ply]:
    """Non-copper plies lying wholly between depths *z0* and *z1*."""
    return [p for p in st.plies
            if p.kind != STACK_PLY_COPPER and p.z_top_mm >= z0 - 1e-9
            and p.z_top_mm + p.thickness_mm <= z1 + 1e-9]


def build_trace_section(st: Stackup, layer_id: int, widths: tuple[float, ...],
                        gaps: tuple[float, ...] = (), sides: Sides | None = None
                        ) -> TraceSection:
    """The cross-section of one or more parallel traces on *layer_id*
    (``widths`` left to right, ``gaps`` edge to edge), centred at x = 0, with
    ground copper *sides* away from the outer edges."""
    if len(gaps) != len(widths) - 1:
        raise ValueError("need one gap between each pair of traces")
    c = st.layer(layer_id)
    above = st.copper[c.index - 1] if c.index > 0 else None
    below = st.copper[c.index + 1] if c.index + 1 < len(st.copper) else None
    t = c.thickness_mm
    zc0, zc1 = c.z_top_mm, c.z_top_mm + t
    # "Facing" coordinates: y = 0 on the plane the trace faces, y up away from
    # it. With no layer below (the bottom layer) the section is flipped so
    # the layer above is that plane.
    face: CopperLayer
    other: CopperLayer | None
    if below is not None:
        face, other, sign = below, above, -1.0
        zref = below.z_top_mm
    elif above is not None:
        face, other, sign = above, None, 1.0
        zref = above.z_top_mm + above.thickness_mm
    else:
        raise ValueError("a single-layer board has no reference plane")

    def y_of(z: float) -> float:
        return sign * (z - zref)

    ytr0, ytr1 = sorted((y_of(zc0), y_of(zc1)))
    slabs: list[Slab] = []
    df = layer_df(st, layer_id)

    def tand(p: Ply) -> float:
        return df if p.df is None else p.df

    def add_plies(z0: float, z1: float) -> None:
        for p in _plies_between(st, min(z0, z1), max(z0, z1)):
            a, b = sorted((y_of(p.z_top_mm), y_of(p.z_top_mm + p.thickness_mm)))
            slabs.append(Slab(a, b, p.dk or 1.0, tand(p)))

    add_plies(zref, zc1 if below is not None else zc0)
    span = sum(widths) + sum(gaps)
    x = -span / 2.0
    strips = []
    for i, w in enumerate(widths):
        strips.append(Strip(f"t{i}", x, x + w, ytr0, ytr1))
        x += w + (gaps[i] if i < len(gaps) else 0.0)
    near = ytr0 if other is None else min(ytr0, y_of(other.z_top_mm + other.thickness_mm) - ytr1)
    grounds = []
    for name, gap, edge, d in zip(("gl", "gr"), sides or (), (-span / 2, span / 2), (-1, 1),
                                  strict=False):
        if math.isfinite(gap):
            a, b = sorted((edge + d * gap, edge + d * (gap + SIDE_WIDTH * near)))
            grounds.append(Strip(name, a, b, ytr0, ytr1))
    if other is not None:
        zfar = other.z_top_mm + other.thickness_mm
        add_plies(zfar, zc0)
        resin = (c.above.plies[-1] if c.above is not None and c.above.plies
                 else c.below.plies[0] if c.below is not None and c.below.plies else None)
        if resin is not None:
            slabs.append(Slab(ytr0, ytr1, resin.dk or 1.0, tand(resin)))
        top = y_of(zfar)
        kind, ground_top, half = STRIPLINE, True, 8.0 * top + span
        refs = (other.name, face.name)
    else:
        mask = c.mask
        if mask is not None and mask.thickness_mm > 0:
            slabs += conformal_mask((*strips, *grounds), ytr0, mask.thickness_mm,
                                    mask.dk or 1.0, tand(mask))
        top = 60.0 * max(ytr1, span / 4)
        kind, ground_top, half = MICROSTRIP, False, top + span
        refs = (face.name,)
    xs = CrossSection(strips=tuple(strips), slabs=tuple(slabs), top=top,
                      half_width=half, ground_top=ground_top, grounds=tuple(grounds))
    return TraceSection(section=xs, kind=kind, refs=refs, height_mm=ytr0, thickness_mm=t)


@lru_cache(maxsize=1024)
def _cached(st: Stackup, layer_id: int, widths: tuple[float, ...],
            gaps: tuple[float, ...], sides: Sides | None = None
            ) -> tuple[TraceSection, LineParams]:
    ts = build_trace_section(st, layer_id, widths, gaps, sides)
    return ts, solve_lines(ts.section)


@dataclass(frozen=True)
class TraceImpedance:
    layer_id: int
    width_mm: float
    kind: str
    refs: tuple[str, ...]
    z0: float
    eps_eff: float
    delay_ps_per_mm: float
    c_pf_per_mm: float
    l_nh_per_mm: float
    #: Typical deviation of ``z0`` for this kind of section (fysa.accuracy).
    accuracy_pct: float = 0.5
    accuracy_level: str = "field solver"
    #: Trace's near face to the plane it faces, and its copper thickness.
    height_mm: float = 0.0
    thickness_mm: float = 0.0
    #: Loss tangent of the whole cross-section, the field in the air counted.
    tan_eff: float = 0.0
    #: Skin-effect resistance of smooth copper over the surface resistance
    #: (1/m), from Wheeler's rule on the solved section.
    rac_per_rs: float | None = None
    #: Ground copper beside the trace that was counted.
    sides_mm: Sides | None = None


def trace_impedance(st: Stackup, layer_id: int, width_mm: float,
                    sides: Sides | None = None) -> TraceImpedance:
    """Single-ended impedance of a trace *width_mm* wide on *layer_id*, with
    ground copper *sides* away from its two edges."""
    w = round(width_mm, 5)
    if sides is not None:              # the section's mirror image is the same line
        lo, hi = sorted(round(x, 5) for x in sides)
        sides = (lo, hi) if math.isfinite(lo) else None
    ts, p = _cached(st, layer_id, (w,), (), sides)
    from fysa.accuracy import impedance_accuracy
    acc = impedance_accuracy(ts.kind, ts.thickness_mm, ts.height_mm, _dk_assumed(st, layer_id))
    return TraceImpedance(layer_id=layer_id, width_mm=w, kind=ts.kind, refs=ts.refs,
                          z0=p.z0(), eps_eff=p.eps_eff(),
                          delay_ps_per_mm=p.delay_ps_per_mm(),
                          c_pf_per_mm=float(p.C[0, 0]) * 1e12 / 1e3,
                          l_nh_per_mm=float(p.L[0, 0]) * 1e9 / 1e3,
                          accuracy_pct=acc.pct, accuracy_level=acc.level,
                          height_mm=ts.height_mm, thickness_mm=ts.thickness_mm,
                          tan_eff=float(p.G_per_omega[0, 0] / p.C[0, 0]),
                          rac_per_rs=None if p.rac_per_rs is None else float(p.rac_per_rs[0, 0]),
                          sides_mm=sides)


#: The trace widths :func:`width_for_impedance` looks between (mm).
WIDTH_RANGE_MM = (0.02, 10.0)
_WIDTH_TOL_OHM = 0.05
#: Widths found, by the section around the trace: an edit of one ply leaves
#: the layers it is not next to as they were.
_widths: dict[tuple, float | None] = {}


def _section_key(ts: TraceSection) -> tuple:
    """What sets a single trace's impedance besides its width. A stripline
    and its mirror image share a key, so that the mirror layers of a
    symmetric stack get the same width."""
    s, top = ts.section.strips[0], ts.section.top

    def key(flip: bool) -> tuple:
        def span(y0: float, y1: float) -> tuple[float, float]:
            a, b = (top - y1, top - y0) if flip else (y0, y1)
            return round(a, 6), round(b, 6)
        return (span(s.y0, s.y1),
                tuple(sorted((*span(p.y0, p.y1), p.er) for p in ts.section.slabs)))

    if ts.kind == STRIPLINE:
        return ts.kind, round(top, 6), min(key(False), key(True))
    return ts.kind, 0.0, key(False)


def width_for_impedance(st: Stackup, layer_id: int, z_ohm: float) -> float | None:
    """The width in mm of a single-ended trace of *z_ohm* on *layer_id*, or
    None when no width in :data:`WIDTH_RANGE_MM` gives it."""
    ts = build_trace_section(st, layer_id, (1.0,))
    key = (z_ohm, _section_key(ts))
    if key not in _widths:
        if len(_widths) >= 1024:
            _widths.clear()
        _widths[key] = _find_width(st, layer_id, z_ohm, ts.height_mm)
    return _widths[key]


def _find_width(st: Stackup, layer_id: int, z_ohm: float, height_mm: float) -> float | None:
    """Secant steps on the logarithm of the width, in which the impedance is
    close to a straight line (it falls as the trace widens)."""
    lo, hi = (math.log(w) for w in WIDTH_RANGE_MM)
    x = min(max(math.log(max(1.5 * height_mm, 1e-6)), lo), hi)
    slope = -24.0                       # ohm per e-fold of width, to start with
    last: tuple[float, float] | None = None
    for _ in range(12):
        err = trace_impedance(st, layer_id, math.exp(x)).z0 - z_ohm
        if abs(err) <= _WIDTH_TOL_OHM:
            return math.exp(x)
        if (x == lo and err < 0) or (x == hi and err > 0):
            return None
        if last is not None and abs(x - last[0]) > 1e-9:
            got = (err - last[1]) / (x - last[0])
            slope = got if got < -1.0 else slope
        last = (x, err)
        x = min(max(x - err / slope, lo), hi)
    return math.exp(x) if abs(err) <= 0.01 * z_ohm else None


#: Pair drives for :func:`trace_field`: opposite (odd) or equal (even).
ODD = "odd"
EVEN = "even"


@lru_cache(maxsize=32)
def _field_mesh(st: Stackup, layer_id: int, widths: tuple[float, ...],
                gaps: tuple[float, ...]) -> tuple[TraceSection, tuple]:
    ts = build_trace_section(st, layer_id, widths, gaps)
    mesh = solve_capacitance(ts.section, keep_mesh=True).mesh
    assert mesh is not None
    return ts, mesh


def trace_field(st: Stackup, layer_id: int, width_mm: float, gap_mm: float | None = None,
                mode: str = ODD) -> tuple[TraceSection, FieldSolution]:
    """The electric field around a trace *width_mm* wide on *layer_id*, at
    1 V over its planes; with *gap_mm*, around a pair of them driven ``ODD``
    (+1 V / -1 V) or ``EVEN`` (+1 V / +1 V). The mesh is the one the
    impedance solve converges to, kept per section, so switching the mode
    only re-solves the potential."""
    if mode not in (ODD, EVEN):
        raise ValueError(f"mode must be {ODD!r} or {EVEN!r}")
    w = round(width_mm, 5)
    if gap_mm is None:
        widths, gaps, volts = (w,), (), (1.0,)
    else:
        widths, gaps = (w, w), (round(gap_mm, 5),)
        volts = (1.0, -1.0) if mode == ODD else (1.0, 1.0)
    ts, mesh = _field_mesh(st, layer_id, widths, gaps)
    return ts, solve_field(ts.section, volts, mesh=mesh)


def _dk_assumed(st: Stackup, layer_id: int) -> bool:
    """Whether a dielectric beside *layer_id* carries a default Dk."""
    c = st.layer(layer_id)
    return any(g is not None and g.dk_assumed for g in (c.above, c.below))


@dataclass(frozen=True)
class PairImpedance:
    layer_id: int
    width_mm: float
    gap_mm: float
    kind: str
    refs: tuple[str, ...]
    z_even: float
    z_odd: float
    k_l: float
    k_c: float
    #: One trace's inductance and capacitance with the pair driven oppositely.
    l_odd_nh_per_mm: float = 0.0
    c_odd_pf_per_mm: float = 0.0

    @property
    def zdiff(self) -> float:
        return 2.0 * self.z_odd

    @property
    def next_coefficient(self) -> float:
        """Backward (near-end) crosstalk coefficient, weak coupling."""
        return (self.k_l + self.k_c) / 4.0


def pair_impedance(st: Stackup, layer_id: int, width_mm: float, gap_mm: float
                   ) -> PairImpedance:
    """Two equal traces *gap_mm* apart (edge to edge): even / odd mode
    impedance and coupling (a differential pair, or an aggressor beside a
    victim)."""
    w, g = round(width_mm, 5), round(gap_mm, 5)
    ts, p = _cached(st, layer_id, (w, w), (g,))
    ze, zo = p.even_odd()
    kl, kc = p.coupling()
    return PairImpedance(layer_id=layer_id, width_mm=w, gap_mm=g, kind=ts.kind,
                         refs=ts.refs, z_even=ze, z_odd=zo, k_l=kl, k_c=kc,
                         l_odd_nh_per_mm=float(p.L[0, 0] - p.L[0, 1]) * 1e6,
                         c_odd_pf_per_mm=float(p.C[0, 0] - p.C[0, 1]) * 1e9)


@dataclass(frozen=True)
class PairLoss:
    """Two equal traces' loss terms as 2 x 2 matrices: G over omega (S/m per
    rad/s) and skin-effect resistance over the surface resistance (1/m)."""
    g_per_omega: np.ndarray
    rac_per_rs: np.ndarray | None


def pair_loss(st: Stackup, layer_id: int, width_mm: float, gap_mm: float) -> PairLoss:
    """The loss terms of the pair :func:`pair_impedance` solves (same solve)."""
    _, p = _cached(st, layer_id, (round(width_mm, 5),) * 2, (round(gap_mm, 5),))
    return PairLoss(p.G_per_omega, p.rac_per_rs)
