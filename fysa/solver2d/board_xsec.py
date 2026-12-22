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
* **Soldermask** is treated as conformal: the mask's Dk fills the band
  beside an outer trace, and a layer of the mask's thickness lies over the
  trace top. With no mask in the stackup the outer trace is bare, in air.

Lengths in mm. Solves are cached per (stackup, layer, widths, gaps).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from fysa.importers.altium.extract import STACK_PLY_COPPER
from fysa.solver2d.fem import (
    CrossSection,
    FieldSolution,
    Slab,
    Strip,
    solve_capacitance,
    solve_field,
)
from fysa.solver2d.lines import LineParams, solve_lines
from fysa.stackup import CopperLayer, Ply, Stackup

MICROSTRIP = "microstrip"
STRIPLINE = "stripline"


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
                        gaps: tuple[float, ...] = ()) -> TraceSection:
    """The cross-section of one or more parallel traces on *layer_id*
    (``widths`` left to right, ``gaps`` edge to edge), centred at x = 0."""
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

    def add_plies(z0: float, z1: float) -> None:
        for p in _plies_between(st, min(z0, z1), max(z0, z1)):
            a, b = sorted((y_of(p.z_top_mm), y_of(p.z_top_mm + p.thickness_mm)))
            slabs.append(Slab(a, b, p.dk or 1.0, p.df or 0.0))

    add_plies(zref, zc1 if below is not None else zc0)
    span = sum(widths) + sum(gaps)
    if other is not None:
        zfar = other.z_top_mm + other.thickness_mm
        add_plies(zfar, zc0)
        resin = (c.above.plies[-1] if c.above is not None and c.above.plies
                 else c.below.plies[0] if c.below is not None and c.below.plies else None)
        if resin is not None:
            slabs.append(Slab(ytr0, ytr1, resin.dk or 1.0, resin.df or 0.0))
        top = y_of(zfar)
        kind, ground_top, half = STRIPLINE, True, 8.0 * top + span
        refs = (other.name, face.name)
    else:
        mask = c.mask
        if mask is not None and mask.thickness_mm > 0:
            slabs.append(Slab(ytr0, ytr1 + mask.thickness_mm,
                              mask.dk or 1.0, mask.df or 0.0))
        top = 60.0 * max(ytr1, span / 4)
        kind, ground_top, half = MICROSTRIP, False, top + span
        refs = (face.name,)
    x = -span / 2.0
    strips = []
    for i, w in enumerate(widths):
        strips.append(Strip(f"t{i}", x, x + w, ytr0, ytr1))
        x += w + (gaps[i] if i < len(gaps) else 0.0)
    xs = CrossSection(strips=tuple(strips), slabs=tuple(slabs), top=top,
                      half_width=half, ground_top=ground_top)
    return TraceSection(section=xs, kind=kind, refs=refs, height_mm=ytr0, thickness_mm=t)


@lru_cache(maxsize=1024)
def _cached(st: Stackup, layer_id: int, widths: tuple[float, ...],
            gaps: tuple[float, ...]) -> tuple[TraceSection, LineParams]:
    ts = build_trace_section(st, layer_id, widths, gaps)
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


def trace_impedance(st: Stackup, layer_id: int, width_mm: float) -> TraceImpedance:
    """Single-ended impedance of a trace *width_mm* wide on *layer_id*."""
    w = round(width_mm, 5)
    ts, p = _cached(st, layer_id, (w,), ())
    from fysa.accuracy import impedance_accuracy
    acc = impedance_accuracy(ts.kind, ts.thickness_mm, ts.height_mm, _dk_assumed(st, layer_id))
    return TraceImpedance(layer_id=layer_id, width_mm=w, kind=ts.kind, refs=ts.refs,
                          z0=p.z0(), eps_eff=p.eps_eff(),
                          delay_ps_per_mm=p.delay_ps_per_mm(),
                          c_pf_per_mm=float(p.C[0, 0]) * 1e12 / 1e3,
                          l_nh_per_mm=float(p.L[0, 0]) * 1e9 / 1e3,
                          accuracy_pct=acc.pct, accuracy_level=acc.level,
                          height_mm=ts.height_mm, thickness_mm=ts.thickness_mm)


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
                         refs=ts.refs, z_even=ze, z_odd=zo, k_l=kl, k_c=kc)
