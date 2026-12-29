"""Phase 1 coupling scan: which aggressors couple into which victims, how
much, and where.

Pure geometry plus the field solver's coupling coefficients; no time-domain
simulation (that is Phase 2).

1. **Segments.** Each signal's routed centre-lines (:mod:`fysa.traces`),
   arcs cut into 15-degree chords.
2. **Coupled stretches.** An aggressor segment and a victim segment couple
   when they run parallel (within :attr:`ScanSettings.angle_deg`) and
   overlap along their length, either
   * on the **same layer**, with an edge gap up to the solver curve's reach
     (16x the trace's height over its plane - beyond that kC is ~0), or
   * **broadside**, on adjacent copper layers, with a lateral (centre to
     centre) offset within the curve's reach.
3. **Coefficients.** ``kL`` and ``kC`` for the stretch's layer(s), width and
   gap, from the field solver curves (:mod:`fysa.solver2d.coupling_xsec`).
4. **Crosstalk estimate** (weak coupling, matched terminations), as a
   fraction of the aggressor's swing, for a rise time ``tr``:
   * near end (NEXT): ``(kL + kC) / 4 * min(1, 2 Td / tr)``,
   * far end (FEXT): ``|kC - kL| / 2 * Td / tr``,
   where ``Td`` is the stretch's delay (its length times the aggressor
   line's delay per mm). A pair's estimate sums its stretches as if they
   add in phase. That is an upper bound only while every end is matched:
   reflections at the ends of an unmatched victim can take it higher.

What this leaves out: the victim's real terminations (a high-impedance
victim picks up mostly capacitive coupling, a low-impedance one mostly
inductive - Phase 2 simulates that), non-parallel crossings, coupling
between non-adjacent layers, and lossy / dispersive lines.

Which signals: tagged aggressors and victims. With no aggressor tagged, the
suggested ones (SPI, clocks) are scanned; with no victim tagged, every other
signal is a victim.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import STRtree

from fysa.board import Board
from fysa.project_file import ProjectFile
from fysa.solver2d.board_xsec import trace_impedance
from fysa.solver2d.coupling_xsec import CouplingCurves, load_curves, save_curves
from fysa.tags import resolve_tags, suggest_aggressors
from fysa.xnets import XnetResult, XnetRules, build_extended_nets

log = logging.getLogger(__name__)

SAME = "same layer"
BROADSIDE = "broadside"
_ARC_STEP_DEG = 15.0


@dataclass
class ScanSettings:
    rise_time_ns: float = 1.0
    angle_deg: float = 15.0
    min_length_mm: float = 0.2

    def to_dict(self) -> dict:
        return {"rise_time_ns": self.rise_time_ns, "angle_deg": self.angle_deg,
                "min_length_mm": self.min_length_mm}

    @classmethod
    def from_dict(cls, d: dict | None) -> ScanSettings:
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                try:
                    setattr(s, k, float(v))
                except (TypeError, ValueError):
                    pass
        return s


@dataclass(frozen=True, slots=True)
class Seg:
    net: str
    xnet: str
    layer_id: int
    ax: float
    ay: float
    bx: float
    by: float
    width_mm: float

    @property
    def length(self) -> float:
        return math.hypot(self.bx - self.ax, self.by - self.ay)


@dataclass(frozen=True, slots=True)
class Stretch:
    """One coupled stretch between an aggressor and a victim segment.
    ``a0``/``a1`` lie on the aggressor's centre-line, ``v0``/``v1`` on the
    victim's, over the overlap."""
    aggressor: str
    victim: str
    agg_net: str
    vic_net: str
    kind: str
    agg_layer: int
    vic_layer: int
    length_mm: float
    spacing_mm: float          # edge gap (same layer) or lateral offset (broadside)
    k_l: float
    k_c: float
    next: float
    fext: float
    a0: tuple[float, float]
    a1: tuple[float, float]
    v0: tuple[float, float]
    v1: tuple[float, float]
    agg_width_mm: float = 0.0
    vic_width_mm: float = 0.0


@dataclass
class PairResult:
    aggressor: str
    victim: str
    stretches: list[Stretch] = field(default_factory=list)

    @property
    def length_same(self) -> float:
        return sum(s.length_mm for s in self.stretches if s.kind == SAME)

    @property
    def length_broadside(self) -> float:
        return sum(s.length_mm for s in self.stretches if s.kind == BROADSIDE)

    @property
    def min_spacing(self) -> float:
        return min((s.spacing_mm for s in self.stretches), default=math.inf)

    @property
    def max_kc(self) -> float:
        return max((s.k_c for s in self.stretches), default=0.0)

    @property
    def max_kl(self) -> float:
        return max((s.k_l for s in self.stretches), default=0.0)

    @property
    def next(self) -> float:
        return sum(s.next for s in self.stretches)

    @property
    def fext(self) -> float:
        return sum(s.fext for s in self.stretches)

    @property
    def score(self) -> float:
        return max(self.next, self.fext)

    @property
    def layers(self) -> set[int]:
        return {s.agg_layer for s in self.stretches} | {s.vic_layer for s in self.stretches}


@dataclass
class ScanResult:
    pairs: list[PairResult]
    aggressors: list[str]
    victims: list[str]
    aggressors_from: str          # "tags" | "suggested"
    victims_from: str             # "tags" | "all other signals"
    settings: ScanSettings
    solves: int = 0

    def pair(self, aggressor: str, victim: str) -> PairResult | None:
        return next((p for p in self.pairs
                     if p.aggressor == aggressor and p.victim == victim), None)


# --- segments ------------------------------------------------------------------

def segments_of(board: Board, xnets: XnetResult, names: list[str]) -> list[Seg]:
    """Centre-line segments of the given extended nets."""
    by_net = {n: x.name for x in xnets.xnets if x.name in set(names) for n in x.nets}
    out: list[Seg] = []
    for (net, lid), runs in board.traces.items():
        xn = by_net.get(net)
        if xn is None:
            continue
        for t in runs:
            for s in t.segments:
                pts = s.points(step_deg=_ARC_STEP_DEG)
                for p, q in zip(pts, pts[1:], strict=False):
                    if math.hypot(q.x - p.x, q.y - p.y) > 1e-6:
                        out.append(Seg(net, xn, lid, p.x, p.y, q.x, q.y, s.width_mm))
    return out


def _overlap(a: Seg, v: Seg, cos_tol: float) -> tuple[float, float, tuple, tuple, tuple,
                                                       tuple] | None:
    """Parallel overlap of *v* onto *a*: ``(length, centre distance, a0, a1,
    v0, v1)``, or None when they are not parallel or don't overlap."""
    ax, ay = a.bx - a.ax, a.by - a.ay
    la = math.hypot(ax, ay)
    vx, vy = v.bx - v.ax, v.by - v.ay
    lv = math.hypot(vx, vy)
    if la < 1e-9 or lv < 1e-9:
        return None
    ux, uy = ax / la, ay / la
    if abs(ux * vx / lv + uy * vy / lv) < cos_tol:
        return None
    t1 = (v.ax - a.ax) * ux + (v.ay - a.ay) * uy
    t2 = (v.bx - a.ax) * ux + (v.by - a.ay) * uy
    lo, hi = max(0.0, min(t1, t2)), min(la, max(t1, t2))
    if hi - lo <= 1e-6:
        return None
    nx, ny = -uy, ux
    d1 = (v.ax - a.ax) * nx + (v.ay - a.ay) * ny
    d2 = (v.bx - a.ax) * nx + (v.by - a.ay) * ny
    # Distance at the middle of the overlap (the victim may be slightly tilted).
    tm = (lo + hi) / 2
    f = (tm - t1) / (t2 - t1) if abs(t2 - t1) > 1e-12 else 0.5
    dm = abs(d1 + (d2 - d1) * f)
    a0 = (a.ax + ux * lo, a.ay + uy * lo)
    a1 = (a.ax + ux * hi, a.ay + uy * hi)

    def on_v(t: float) -> tuple[float, float]:
        g = (t - t1) / (t2 - t1) if abs(t2 - t1) > 1e-12 else 0.0
        return (v.ax + vx * g, v.ay + vy * g)

    return hi - lo, dm, a0, a1, on_v(lo), on_v(hi)


# --- scan ----------------------------------------------------------------------

def choose_signals(board: Board, project: ProjectFile, xnets: XnetResult
                   ) -> tuple[list[str], str, list[str], str]:
    """Aggressors and victims, each with where they came from. Tags and the
    project's signal rules (net classes, name patterns) are combined; with
    neither, aggressors are suggested from names and every other signal is
    a victim."""
    from fysa.signals import SignalRules, rule_xnets
    tags = resolve_tags(project.net_tags, xnets)
    rules = SignalRules.from_dict(project.signal_rules)
    r_aggs, r_vics = rule_xnets(board, xnets, rules)
    aggs = list(dict.fromkeys([*tags.aggressors, *r_aggs]))
    agg_from = ("tags and rules" if tags.aggressors and r_aggs
                else "rules" if r_aggs else "tags")
    if not aggs:
        aggs = [s.xnet for s in suggest_aggressors(board, xnets, tags.by_xnet)]
        agg_from = "suggested"
    agg_set = set(aggs)
    vics = [v for v in dict.fromkeys([*tags.victims, *r_vics]) if v not in agg_set]
    vic_from = ("tags and rules" if tags.victims and r_vics
                else "rules" if r_vics else "tags")
    if not vics:
        vics = [x.name for x in xnets.xnets if x.name not in set(aggs)]
        vic_from = "all other signals"
    return aggs, agg_from, vics, vic_from


def _scan_pairs(board: Board, a_segs: list[Seg], v_segs: list[Seg], curves: CouplingCurves,
                s: ScanSettings, say: Callable[[str], None]) -> dict[tuple[str, str], PairResult]:
    """Coupled stretches of every aggressor segment against the victim
    segments (same layer and the layers either side), by signal pair."""
    st = board.stackup
    index = {c.layer_id: c.index for c in st.copper}
    by_index = {c.index: c.layer_id for c in st.copper}
    # Victim segments per layer, in an STRtree.
    v_by_layer: dict[int, list[Seg]] = defaultdict(list)
    for v in v_segs:
        v_by_layer[v.layer_id].append(v)
    trees = {lid: STRtree([shapely.LineString([(v.ax, v.ay), (v.bx, v.by)]) for v in segs])
             for lid, segs in v_by_layer.items()}
    cos_tol = math.cos(math.radians(s.angle_deg))
    tr_ps = s.rise_time_ns * 1000.0
    delay_cache: dict[tuple[int, float], float] = {}

    def delay(lid: int, w: float) -> float:
        key = (lid, round(w, 4))
        if key not in delay_cache:
            delay_cache[key] = trace_impedance(st, lid, key[1]).delay_ps_per_mm
        return delay_cache[key]

    pairs: dict[tuple[str, str], PairResult] = {}
    n = len(a_segs)
    for i, a in enumerate(a_segs):
        if i % 500 == 0:
            say(f"Coupling scan: segment {i} of {n} (field solves so far: {curves.solves})")
        if a.layer_id not in index:
            continue
        reach_same = curves.max_gap(a.layer_id)
        ia = index[a.layer_id]
        for kind, lid in [(SAME, a.layer_id)] + [
                (BROADSIDE, by_index[j]) for j in (ia - 1, ia + 1) if j in by_index]:
            tree = trees.get(lid)
            if tree is None:
                continue
            reach = reach_same + a.width_mm if kind == SAME else 4 * reach_same + a.width_mm
            box = shapely.LineString([(a.ax, a.ay), (a.bx, a.by)]).buffer(reach)
            for j in tree.query(box):
                v = v_by_layer[lid][int(j)]
                if v.xnet == a.xnet:
                    continue
                ov = _overlap(a, v, cos_tol)
                if ov is None:
                    continue
                length, dist, a0, a1, v0, v1 = ov
                if length < s.min_length_mm:
                    continue
                w = (a.width_mm + v.width_mm) / 2
                if kind == SAME:
                    gap = dist - (a.width_mm + v.width_mm) / 2
                    if gap <= 0:
                        continue
                    curve = curves.same_layer(lid, w)
                    kl, kc = curve.at(gap)
                    spacing = gap
                else:
                    upper, lower = ((a.layer_id, lid) if index[a.layer_id] < index[lid]
                                    else (lid, a.layer_id))
                    curve = curves.broadside(upper, lower, w)
                    kl, kc = curve.at(dist)
                    spacing = dist
                if kl <= 0 and kc <= 0:
                    continue
                td = length * delay(a.layer_id, a.width_mm)
                nxt = (kl + kc) / 4.0 * min(1.0, 2.0 * td / tr_ps)
                fxt = abs(kc - kl) / 2.0 * td / tr_ps
                pr = pairs.setdefault((a.xnet, v.xnet), PairResult(a.xnet, v.xnet))
                pr.stretches.append(Stretch(
                    aggressor=a.xnet, victim=v.xnet, agg_net=a.net, vic_net=v.net,
                    kind=kind, agg_layer=a.layer_id, vic_layer=lid, length_mm=length,
                    spacing_mm=spacing, k_l=kl, k_c=kc, next=nxt, fext=fxt,
                    a0=a0, a1=a1, v0=v0, v1=v1, agg_width_mm=a.width_mm,
                    vic_width_mm=v.width_mm))
    return pairs


def stretches_between(board: Board, xnets: XnetResult, names: Sequence[str], *,
                      settings: ScanSettings | None = None, curves: CouplingCurves | None = None
                      ) -> list[Stretch]:
    """Coupled stretches between the signals *names* themselves (each pair
    once, the first-named as the "aggressor"), as the scan finds them: used
    to couple a victim's aggressors to each other."""
    names = list(dict.fromkeys(names))
    if len(names) < 2:
        return []
    s = settings or ScanSettings()
    if curves is None:
        curves = load_curves(board.stackup, None)
    segs = segments_of(board, xnets, names)
    order = {n: i for i, n in enumerate(names)}
    pairs = _scan_pairs(board, segs, segs, curves, s, lambda _m: None)
    return [st for (a, v), pr in pairs.items() if order[a] < order[v] for st in pr.stretches]


def run_scan(board: Board, project: ProjectFile, settings: ScanSettings | None = None,
             *, cache_dir=None, progress: Callable[[str], None] | None = None,
             xnets: XnetResult | None = None) -> ScanResult:
    s = settings or ScanSettings.from_dict(project.viewer_settings.get("coupling_scan"))
    say = progress or (lambda _m: None)
    if xnets is None:
        r = project.xnet_rules
        xnets = build_extended_nets(board, XnetRules(r.get("max_series_ohm", 1000.0),
                                                     r.get("min_series_farad", 10e-9)))
    aggs, agg_from, vics, vic_from = choose_signals(board, project, xnets)
    st = board.stackup
    curves: CouplingCurves = load_curves(st, cache_dir)
    say(f"Scanning {len(aggs)} aggressors against {len(vics)} victims…")
    pairs = _scan_pairs(board, segments_of(board, xnets, aggs),
                        segments_of(board, xnets, vics), curves, s, say)
    save_curves(curves, cache_dir)
    ranked = sorted(pairs.values(), key=lambda p: -p.score)
    log.info("Coupling scan: %d coupled pairs, %d field solves", len(ranked), curves.solves)
    return ScanResult(pairs=ranked, aggressors=aggs, victims=vics, aggressors_from=agg_from,
                      victims_from=vic_from, settings=s, solves=curves.solves)


def overlay_lines(stretches: list[Stretch]) -> np.ndarray:
    """``(2n, 2)`` line segments marking the coupled stretches on both
    traces, for the board overlay."""
    out = []
    for st in stretches:
        out += [st.a0, st.a1, st.v0, st.v1]
    return np.asarray(out, np.float32).reshape(-1, 2)
