"""Coupling coefficients between two traces, as cached curves.

The coupling scan meets thousands of coupled stretches; solving each one
would take minutes. Coupling depends on the layer(s), the widths and the
spacing, so for every (layer, width) it solves a short curve of the
inductive and capacitive coupling coefficients ``kL``, ``kC`` against the
gap (same layer, edge to edge) or the lateral offset (broadside, adjacent
layers, centre to centre), and interpolates on it (log of k against gap).
Curves are cached in memory, for every :class:`CouplingCurves` of the same
stackup, and on disk (keyed on the stackup), so a design's second scan solves
nothing.

Simplifications, stated with the results:

* two traces of different widths are solved at their mean width;
* broadside pairs are on adjacent copper layers, with the copper layers
  either side of the pair as the reference planes (the same assumption as
  :mod:`fysa.solver2d.board_xsec`); a reference that is missing (the pair is
  on the outside) leaves that side open;
* the solves use a coarser convergence tolerance (0.4 %) than single-trace
  impedance; the coefficients agree with the fine solve to 0.1 %
  (checked on a production board's top and inner layers).
"""
from __future__ import annotations

import hashlib
import logging
import math
import pickle
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fysa.atomic_write import replacing
from fysa.importers.altium.extract import STACK_PLY_COPPER, STACK_PLY_SOLDERMASK
from fysa.solver2d.batch import Count, run_all
from fysa.solver2d.board_xsec import build_trace_section
from fysa.solver2d.fem import CrossSection, Slab, Strip, conformal_mask
from fysa.solver2d.lines import solve_lines
from fysa.stackup import Stackup

log = logging.getLogger(__name__)

COUPLING_TOL = 4e-3
OPEN_BOX_FACTOR = 25.0
#: Gaps (same layer) as multiples of the trace's height over its plane.
GAP_FACTORS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
#: Broadside lateral offsets as multiples of the layer separation.
OFFSET_FACTORS = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
_K_FLOOR = 1e-6
CACHE_NAME = "coupling-curves.pkl"
#: Curves kept in memory (a few numbers each).
_KEEP = 2000


@dataclass
class Curve:
    x: np.ndarray        # gap or offset, mm, increasing
    kl: np.ndarray
    kc: np.ndarray

    def at(self, v: float) -> tuple[float, float]:
        """``(kL, kC)`` at gap / offset *v*; 0 beyond the curve."""
        if v > self.x[-1]:
            return 0.0, 0.0
        v = max(v, float(self.x[0]))
        lk = np.interp(v, self.x, np.log(np.maximum(self.kl, _K_FLOOR)))
        lc = np.interp(v, self.x, np.log(np.maximum(self.kc, _K_FLOOR)))
        kl, kc = math.exp(lk), math.exp(lc)
        return (0.0 if kl <= _K_FLOOR * 1.01 else kl, 0.0 if kc <= _K_FLOOR * 1.01 else kc)


_solved: dict[tuple, Curve] = {}
_solved_lock = threading.Lock()


def _solve_curve(key: tuple, xs: list[float], section: Callable[[float], CrossSection],
                 count: Count | None) -> tuple[Curve, int]:
    """The curve through *xs*, and how many solves it took: none when this
    session has solved *key* (the stackup, layers and width) before."""
    with _solved_lock:
        found = _solved.get(key)
    if found is not None:
        return found, 0

    def one(x: float) -> tuple[float, float]:
        return solve_lines(section(x), tol=COUPLING_TOL, resistance=False).coupling()
    k = run_all([lambda x=x: one(x) for x in xs], count)
    cur = Curve(np.array(xs), np.array([max(kl, 0.0) for kl, _kc in k]),
                np.array([max(kc, 0.0) for _kl, kc in k]))
    with _solved_lock:
        while len(_solved) >= _KEEP:
            _solved.pop(next(iter(_solved)))
        _solved[key] = cur
    return cur, len(xs)


def stackup_key(st: Stackup) -> str:
    """A hash of the stackup's plies (what the curves depend on)."""
    h = hashlib.sha1(b"mask follows the copper")     # the model, where it changed
    for p in st.plies:
        h.update(repr((p.name, p.kind, round(p.thickness_mm, 6), p.dk, p.df,
                       p.layer_id)).encode())
    return h.hexdigest()


def build_broadside_section(st: Stackup, upper: int, lower: int, width_mm: float,
                            offset_mm: float) -> CrossSection:
    """Two traces of *width_mm* on adjacent copper layers *upper* (above)
    and *lower*, centres *offset_mm* apart sideways."""
    a, b = st.layer(upper), st.layer(lower)
    if b.index != a.index + 1:
        raise ValueError("broadside coupling needs adjacent copper layers")
    ref_up = st.copper[a.index - 1] if a.index > 0 else None
    ref_dn = st.copper[b.index + 1] if b.index + 1 < len(st.copper) else None
    if ref_dn is None and ref_up is None:
        raise ValueError("no reference plane")
    # y = 0 on the lower reference's top face (or, with none below, on the
    # upper reference's bottom face, flipped).
    if ref_dn is not None:
        zref, sign = ref_dn.z_top_mm, -1.0
        zfar = ref_up.z_top_mm + ref_up.thickness_mm if ref_up is not None else None
    else:
        assert ref_up is not None
        zref, sign = ref_up.z_top_mm + ref_up.thickness_mm, 1.0
        zfar = None

    def y_of(z: float) -> float:
        return sign * (z - zref)

    slabs: list[Slab] = []
    for p in st.plies:
        if p.kind == STACK_PLY_COPPER:
            continue
        z0, z1 = p.z_top_mm, p.z_top_mm + p.thickness_mm
        # Plies on the traces' side of the y = 0 reference, and (stripline)
        # short of the far reference.
        if sign < 0 and z1 > zref + 1e-9:
            continue
        if sign > 0 and z0 < zref - 1e-9:
            continue
        if zfar is not None and z0 < zfar - 1e-9:
            continue
        y0, y1 = sorted((y_of(z0), y_of(z1)))
        if p.kind != STACK_PLY_SOLDERMASK:
            slabs.append(Slab(y0, y1, p.dk or 1.0, p.df or 0.0))
    strips = []
    for name, c, x in (("a", a, -offset_mm / 2), ("b", b, offset_mm / 2)):
        y0, y1 = sorted((y_of(c.z_top_mm), y_of(c.z_top_mm + c.thickness_mm)))
        # Beside the trace: soldermask on an outer layer (following the copper,
        # as in board_xsec), otherwise the resin of the ply above it.
        strip = Strip(name, x - width_mm / 2, x + width_mm / 2, y0, y1)
        strips.append(strip)
        if c.is_outer and c.mask is not None:
            if zfar is None and y0 > 0:
                slabs += conformal_mask((strip,), y0, c.mask.thickness_mm, c.mask.dk or 1.0,
                                        c.mask.df or 0.0)
            continue
        resin = (c.above.plies[-1] if c.above is not None and c.above.plies
                 else c.below.plies[0] if c.below is not None and c.below.plies else None)
        if resin is not None:
            slabs.append(Slab(y0, y1, resin.dk or 1.0, resin.df or 0.0))
    if zfar is not None:
        top = y_of(zfar)
        ground_top = True
        half = 8.0 * top + offset_mm + width_mm
    else:
        h = max(s.y1 for s in strips)
        # Open box 25 heights out: coupling falls off fast, and a wider box
        # fills the thin soldermask slab with needless triangles.
        top = OPEN_BOX_FACTOR * max(h, width_mm)
        ground_top = False
        half = top + offset_mm + width_mm
    return CrossSection(strips=tuple(strips), slabs=tuple(slabs), top=top,
                        half_width=half, ground_top=ground_top)


@dataclass
class CouplingCurves:
    """Same-layer and broadside coupling curves for one stackup."""
    st: Stackup
    same: dict[tuple[int, float], Curve] = field(default_factory=dict)
    broad: dict[tuple[int, int, float], Curve] = field(default_factory=dict)
    solves: int = 0
    #: Told how far the curve being solved has got.
    count: Count | None = None

    def _height(self, lid: int) -> float:
        c = self.st.layer(lid)
        gaps = [g.thickness_mm for g in (c.above, c.below) if g is not None]
        return max(min(gaps) if gaps else 0.1, 0.02)

    def same_layer(self, lid: int, width_mm: float) -> Curve:
        key = (lid, round(width_mm, 4))
        cur = self.same.get(key)
        if cur is None:
            h = self._height(lid)
            cur, n = _solve_curve(
                (self.st, *key), [h * f for f in GAP_FACTORS],
                lambda g: build_trace_section(self.st, lid, (key[1], key[1]), (g,)).section,
                self.count)
            self.solves += n
            self.same[key] = cur
        return cur

    def broadside(self, upper: int, lower: int, width_mm: float) -> Curve:
        key = (upper, lower, round(width_mm, 4))
        cur = self.broad.get(key)
        if cur is None:
            a, b = self.st.layer(upper), self.st.layer(lower)
            sep = max(b.z_top_mm - (a.z_top_mm + a.thickness_mm), 0.02)
            cur, n = _solve_curve(
                (self.st, *key), [sep * f for f in OFFSET_FACTORS],
                lambda off: build_broadside_section(self.st, upper, lower, key[2], off),
                self.count)
            self.solves += n
            self.broad[key] = cur
        return cur

    def max_gap(self, lid: int) -> float:
        return self._height(lid) * GAP_FACTORS[-1]


def load_curves(st: Stackup, cache_dir: Path | None) -> CouplingCurves:
    curves = CouplingCurves(st=st)
    if cache_dir is None:
        return curves
    path = Path(cache_dir) / CACHE_NAME
    try:
        with open(path, "rb") as f:
            d = pickle.load(f)
        if isinstance(d, dict) and d.get("key") == stackup_key(st):
            curves.same = d.get("same", {})
            curves.broad = d.get("broad", {})
    # ImportError: a cache pickled before the rename from TYSA names
    # tysa.* classes; it is rebuilt like any other unreadable cache.
    except (OSError, pickle.UnpicklingError, EOFError, AttributeError, ImportError):
        pass
    return curves


def save_curves(curves: CouplingCurves, cache_dir: Path | None) -> None:
    if cache_dir is None:
        return
    path = Path(cache_dir) / CACHE_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with replacing(path) as f:
            pickle.dump({"key": stackup_key(curves.st), "same": curves.same,
                         "broad": curves.broad}, f, protocol=pickle.HIGHEST_PROTOCOL)
    except OSError as e:
        log.warning("Couldn't save coupling curves (%s)", e)
