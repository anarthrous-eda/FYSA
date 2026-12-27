"""Eye masks: a keep-out shape in the middle of an eye, and outer limits.

A :class:`Mask` is a rectangle, diamond or hexagon about the middle of the
eye. ``x1_ui`` is where it starts, at its own middle voltage, and ``x2_ui``
where it reaches its full height, both in UI from the crossing; it is
symmetric about the middle of the bit and of the swing. Outer limits, where
the mask has them, are plus and minus a voltage about the same level.

:func:`judge` tests every simulated bit, as the straight lines between its
samples (resampled as the eye is drawn), so a line that clips a corner
between two samples counts. The margin is how far the shape can grow about
its own centre, in time and voltage together, before a bit touches it;
a negative margin is how far it must shrink.

The mask's middle goes midway between the crossings (``EyeData.centre_ui``).
``shift`` moves it in time to where the margin is largest, and the result
says by how much. A transmitter jitter allowance (total, peak to peak)
widens the shape by half of it on each side, because FYSA's eyes have no
random jitter or noise.

A built-in mask (``fysa/data/eye_masks.json``) belongs to one test point and
bit rate. On any other eye it is drawn and not judged.

Two kinds of mask are not judged on the simulated bits:

* one defined behind a receive equaliser at a bit error ratio (USB 3, HDMI
  2.0) is held to the boundary of the statistical eye there
  (:func:`judge_contour`, with :class:`fysa.sim.stateye.BerContour`);
* a memory's data mask is held to the bits about the **strobe**
  (:func:`judge` with *at_ui*, called by :mod:`fysa.sim.ddr`).
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from fysa.sim.eye import EyeData, _resample

if TYPE_CHECKING:
    from fysa.sim.stateye import BerContour

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
#: Drawn, but the mask does not apply to this eye.
NOT_JUDGED = "NOT JUDGED"

OFF = "off"
AUTO = "auto"
CUSTOM = "custom"

#: Where on the link an eye is taken.
POINTS = {
    "rx_pins": "the receiver's pins",
    "rx_connector": "the connector at the receiving end",
    "tx_connector": "the connector at the transmitting end",
}

CAVEAT = "Simulated without random jitter or noise; not a compliance result."
BER_CAVEAT = "Simulated without crosstalk; not a compliance result."

#: A margin under this (%) is marginal, as an interface profile's limits are.
MARGINAL_PCT = 10.0

#: Points a UI the bits are tested at (at least one per sample).
_POINTS_PER_UI = 128
#: Folds tested at a time, which bounds the memory.
_CHUNK = 512


@dataclass(frozen=True)
class Mask:
    id: str
    label: str
    x1_ui: float
    x2_ui: float
    inner_v: float
    outer_v: float | None = None
    #: The outer limit in a bit that follows a transition, where it differs.
    outer_transition_v: float | None = None
    rate_bps: tuple[float, float] | None = None
    diff: bool | None = None
    point: str = ""
    document: str = ""
    table: str = ""
    grade: str = ""
    #: Where alone it is judged, when that is not on the simulated bits.
    needs: str = ""
    #: The bit error ratio its document sets, for a mask on the BER eye.
    ber: float | None = None
    note: str = ""

    @property
    def shape(self) -> str:
        if self.x1_ui == self.x2_ui:
            return "rectangle"
        return "diamond" if self.x2_ui >= 0.5 else "hexagon"

    def problem(self) -> str:
        """Why the shape can't be used ("" when it can)."""
        if not all(math.isfinite(v) for v in (self.x1_ui, self.x2_ui, self.inner_v)):
            return "the mask's times and inner voltage must be numbers"
        if not 0.0 <= self.x1_ui <= self.x2_ui <= 0.5 or self.x1_ui >= 0.5:
            return "the mask needs 0 ≤ start ≤ full height ≤ 0.5 UI, and a start before 0.5"
        if self.inner_v <= 0:
            return "the mask's inner voltage must be above 0"
        if self.outer_v is not None and self.outer_v <= self.inner_v:
            return "the mask's outer voltage must be above its inner voltage"
        return ""

    def half_widths(self, jitter_ui: float = 0.0) -> tuple[float, float]:
        """Half the width at the middle and at full height, in UI."""
        return (0.5 - self.x1_ui + jitter_ui / 2, 0.5 - self.x2_ui + jitter_ui / 2)

    def source(self) -> str:
        """The document, table, test point and rate, in words."""
        if not self.document:
            outer = f", outer limit ±{_volts(self.outer_v)}" if self.outer_v else ""
            return (f"A {self.shape} from {self.x1_ui:g} UI, full height from {self.x2_ui:g} UI, "
                    f"±{_volts(self.inner_v)}{outer}.")
        out = self.document + (f", {self.table}" if self.table else "") + "."
        if self.point:
            out += f" Test point: {POINTS[self.point]}"
            out += f", {self.rate_text()}." if self.rate_bps else "."
        if self.note:
            out += f" {self.note}"
        if self.grade == "quoted":
            out += " Not read in the standard itself."
        return out

    def rate_text(self) -> str:
        if self.rate_bps is None:
            return ""
        lo, hi = self.rate_bps
        if hi / lo > 1.05:
            return f"{lo / 1e9:g} to {hi / 1e9:g} Gb/s"
        return f"{float(f'{(lo + hi) / 2:.3g}') / 1e9:g} Gb/s"


def _load(mid: str, d: Mapping[str, Any]) -> Mask:
    rate = d.get("rate_bps")
    return Mask(
        id=mid, label=d["label"], x1_ui=float(d["x1_ui"]), x2_ui=float(d["x2_ui"]),
        inner_v=float(d["inner_v"]), outer_v=d.get("outer_v"),
        outer_transition_v=d.get("outer_transition_v"),
        rate_bps=(float(rate[0]), float(rate[1])) if rate else None, diff=d.get("diff"),
        point=d.get("point", ""), document=d.get("document", ""), table=d.get("table", ""),
        grade=d.get("grade", ""), needs=d.get("needs", ""), ber=d.get("ber"), note=d.get("note", ""))


@lru_cache(maxsize=1)
def builtin_masks() -> dict[str, Mask]:
    path = Path(__file__).resolve().parents[1] / "data" / "eye_masks.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {k: _load(k, d) for k, d in doc["masks"].items()}


#: The built-in mask of an interface profile (:mod:`fysa.profiles`).
PROFILE_MASKS = {"usb2": "usb2_hs_rx", "pcie1": "pcie1_rx"}


def _number(v: Any, default: float) -> float:
    try:
        out = float(v)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


@dataclass(frozen=True)
class MaskChoice:
    """Which mask an eye is held to, and how. Saved with the project: the same
    names are fields of :class:`fysa.sim.settings.SimSettings` and keys of a
    What-if file's ``eye_mask`` setting."""
    eye_mask: str = OFF
    mask_x1_ui: float = 0.15
    mask_x2_ui: float = 0.35
    mask_inner_v: float = 0.15
    #: 0: no outer limits.
    mask_outer_v: float = 0.0
    #: The typed-in mask's middle voltage; blank: 0 V on a pair, midway
    #: between the levels on a single line.
    mask_centre_v: str = ""
    mask_jitter_ui: float = 0.0
    mask_shift: bool = False
    mask_point: str = "rx_pins"

    @classmethod
    def from_dict(cls, d: Mapping[str, Any] | None) -> MaskChoice:
        d = d if isinstance(d, Mapping) else {}
        base = cls()
        point = str(d.get("mask_point", base.mask_point))
        centre = str(d.get("mask_centre_v") or "").strip()
        return cls(
            eye_mask=str(d.get("eye_mask", base.eye_mask)),
            mask_x1_ui=_number(d.get("mask_x1_ui"), base.mask_x1_ui),
            mask_x2_ui=_number(d.get("mask_x2_ui"), base.mask_x2_ui),
            mask_inner_v=_number(d.get("mask_inner_v"), base.mask_inner_v),
            mask_outer_v=_number(d.get("mask_outer_v"), base.mask_outer_v),
            mask_centre_v=centre if math.isfinite(_number(centre, math.nan)) else "",
            mask_jitter_ui=max(0.0, _number(d.get("mask_jitter_ui"), 0.0)),
            mask_shift=bool(d.get("mask_shift", False)),
            mask_point=point if point in POINTS else base.mask_point)

    def to_dict(self) -> dict[str, Any]:
        """Only what differs from the defaults, and always the mask itself."""
        base = MaskChoice()
        return {"eye_mask": self.eye_mask} | {
            k: v for k, v in vars(self).items() if v != getattr(base, k)}

    def mask(self, profile: str = "") -> Mask | None:
        """The mask chosen, on a net with interface *profile*. ``None``: off,
        or a name this version does not have."""
        if self.eye_mask == CUSTOM:
            return Mask(CUSTOM, "Typed-in mask", self.mask_x1_ui, self.mask_x2_ui,
                        self.mask_inner_v, self.mask_outer_v or None)
        mid = PROFILE_MASKS.get(profile, "") if self.eye_mask == AUTO else self.eye_mask
        return builtin_masks().get(mid)


def mask_names(*, auto: bool = True) -> dict[str, str]:
    """Every choice of mask and its name, in the order they are listed."""
    out = {OFF: "No mask"}
    if auto:
        out[AUTO] = "From the interface profile"
    return out | {CUSTOM: "Typed-in mask"} | {m.id: m.label for m in builtin_masks().values()}


def _volts(v: float) -> str:
    """In mV to three figures, never in exponent form."""
    mv = v * 1e3
    return f"{mv:,.0f} mV" if abs(mv) >= 100 else f"{mv:.3g} mV"


@dataclass(frozen=True)
class MaskResult:
    """One eye against one mask. ``status`` is PASS, WARN (within
    ``MARGINAL_PCT`` of touching), FAIL or NOT JUDGED (``why`` says why)."""
    mask: Mask
    status: str
    why: str = ""
    n_bits: int = 0
    #: Bits that enter the shape or pass an outer limit.
    n_hits: int = 0
    #: How much the shape can grow, % (negative: must shrink).
    margin_pct: float = math.nan
    #: The smallest distance straight up or down, and sideways, from the shape
    #: to a bit (negative: how far in it gets).
    margin_v: float = math.nan
    margin_ui: float = math.nan
    #: Where the shape is touched first: UI from the crossing, and volts.
    at_ui: float = math.nan
    at_v: float = math.nan
    #: Outer limit less the furthest any bit goes, and where (NaN: no limits).
    outer_margin_v: float = math.nan
    outer_at_ui: float = math.nan
    outer_limit_v: float = math.nan
    #: What was drawn and tested.
    centre_v: float = 0.0
    shift_ui: float = 0.0
    jitter_ui: float = 0.0
    x0_ui: float = field(default=1.0, repr=False)
    #: Added to the shape's inner voltage each side, for crosstalk that is
    #: not in the bits.
    grow_v: float = 0.0
    #: Judged on the statistical eye at this bit error ratio, not on bits;
    #: its boundary on the eye's own axes, (UI, V) rows.
    ber: float | None = None
    outline: np.ndarray | None = field(default=None, repr=False)
    #: What the result rests on, beyond the mask ("" when nothing to add).
    basis: str = ""

    @property
    def judged(self) -> bool:
        return self.status != NOT_JUDGED

    @property
    def margin_text(self) -> str:
        """The margin for a table cell."""
        return "not judged" if not self.judged else f"{self.margin_pct:+.0f} %"

    def to_json(self) -> dict[str, Any]:
        def num(v: float) -> float | None:
            return v if math.isfinite(v) else None
        m = self.mask
        return {
            "mask": m.id, "label": m.label, "source": m.source(), "status": self.status,
            "not_judged_because": self.why or None,
            "x1_ui": m.x1_ui, "x2_ui": m.x2_ui, "inner_v": m.inner_v, "outer_v": m.outer_v,
            "bits": self.n_bits, "bits_failing": self.n_hits, "margin_pct": num(self.margin_pct),
            "margin_v": num(self.margin_v), "margin_ui": num(self.margin_ui),
            "tightest_at_ui": num(self.at_ui), "tightest_at_v": num(self.at_v),
            "outer_margin_v": num(self.outer_margin_v), "centre_v": self.centre_v,
            "jitter_ui": self.jitter_ui, "shift_ui": self.shift_ui, "crosstalk_v": self.grow_v,
            "ber": self.ber, "basis": self.basis or None}

    def polygon(self) -> np.ndarray:
        """The shape's corners on the eye's own axes: (UI, V) rows."""
        a, b = self.mask.half_widths(self.jitter_ui)
        h = self.mask.inner_v + self.grow_v
        pts = [(-a, 0.0), (-b, h), (b, h), (a, 0.0), (b, -h), (-b, -h)]
        return np.array(list(dict.fromkeys(pts))) + (self.x0_ui + self.shift_ui, self.centre_v)

    def outer_levels(self) -> list[float]:
        m = self.mask
        return [self.centre_v + s * v for v in dict.fromkeys((m.outer_v, m.outer_transition_v))
                if v is not None for s in (1, -1)]

    def verdict(self) -> str:
        """The result in one sentence, with what it does not cover."""
        name = self.mask.label if self.mask.id != CUSTOM else "typed-in"
        name = f"the {name} mask" if not name.endswith("mask") else name
        if not self.judged:
            return f"Not judged against {name}: {self.why}."
        fails = []
        if self.margin_pct < 0:
            fails.append(f"Enters {name} at {self.at_ui:.2f} UI")
        if self.outer_margin_v < 0:
            fails.append(f"{'goes' if fails else 'Goes'} past the ±{self.outer_limit_v * 1e3:g} mV "
                         f"outer limit{'' if fails else f' of {name}'} at {self.outer_at_ui:.2f} UI")
        if self.ber is not None:
            at = f" at a bit error ratio of {self.ber:g}"
            if fails:
                return f"{fails[0]},{at}. {BER_CAVEAT}"
            return f"Clears {name} by {self.margin_pct:.0f} %{at}. {BER_CAVEAT}"
        if fails:
            return (" and ".join(fails)
                    + f", in {self.n_hits:,} of {self.n_bits:,} bits. {CAVEAT}")
        return f"Clears {name} by {self.margin_pct:.0f} %. {CAVEAT}"

    def details(self) -> str:
        """The margins and the options in force, after :meth:`verdict`."""
        out = []
        if self.judged:
            near = [] if self.margin_v < 0 or math.isnan(self.margin_v) else [_volts(self.margin_v)]
            near += [f"{self.margin_ui:.3g} UI"] if self.margin_ui >= 0 else []
            if self.margin_pct < 0:
                out.append(f"The signal gets up to {_volts(-self.margin_v)} into the shape; it must "
                           f"shrink by {-self.margin_pct:.0f} % to clear.")
            elif near:
                out.append(f"Smallest distance {' and '.join(near)}; tightest at "
                           f"{self.at_ui:.2f} UI, {_volts(self.at_v)}.")
            if self.margin_pct > 0 and not 0.03 < self.at_ui < 0.97:
                out.append("That is about the most this mask can have: grown further, it "
                           "reaches the crossings.")
            if math.isfinite(self.outer_margin_v):
                out.append(f"Outer limit margin {_volts(self.outer_margin_v)}.")
        if self.jitter_ui:
            out.append(f"Mask widened by {self.jitter_ui:g} UI of transmitter jitter.")
        if self.shift_ui:
            out.append(f"Mask moved {self.shift_ui:+.3f} UI to its best position.")
        if self.basis:
            out.append(self.basis)
        return " ".join(out)


# --- the test --------------------------------------------------------------------------

def _gauge(u: np.ndarray, v: np.ndarray, a: float, b: float, h: float) -> np.ndarray:
    """The size of the shape, about its own centre, that just reaches (u, v)."""
    av = np.abs(v)
    return np.maximum(av / h, np.abs(u) / a + av * (a - b) / (a * h))


def _segment_min(u: np.ndarray, v: np.ndarray, a: float, b: float,
                 h: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per row, the smallest :func:`_gauge` anywhere on the lines through the
    points (u[k], v[row, k]), and where: (gauge, u, v).

    Along a straight line the gauge is convex and made of straight pieces that
    meet only where u or v is zero or where its two terms are equal, so its
    least value is at one of those places or at an end of the line."""
    g = _gauge(u[None, :], v, a, b, h)
    k = np.argmin(g, axis=1)
    rows = np.arange(len(v))
    best, bu, bv = g[rows, k], u[k], v[rows, k]
    u0, v0 = u[None, :-1], v[:, :-1]
    du, dv = np.diff(u)[None, :], np.diff(v, axis=1)
    slope = 1.0 / h - (a - b) / (a * h)
    # Each is p + q s = 0 along the line, s from 0 to 1.
    lines = [(np.broadcast_to(u0, v0.shape), np.broadcast_to(du, v0.shape)), (v0, dv),
             (slope * v0 - u0 / a, slope * dv - du / a), (slope * v0 + u0 / a, slope * dv + du / a)]
    for p, q in lines:
        with np.errstate(divide="ignore", invalid="ignore"):
            s = np.nan_to_num(np.clip(-p / q, 0.0, 1.0))
        x, y = u0 + s * du, v0 + s * dv
        g = _gauge(x, y, a, b, h)
        k = np.argmin(g, axis=1)
        better = g[rows, k] < best
        best = np.where(better, g[rows, k], best)
        bu = np.where(better, x[rows, k], bu)
        bv = np.where(better, y[rows, k], bv)
    return best, bu, bv


def _distances(u: np.ndarray, v: np.ndarray, a: float, b: float, h: float) -> tuple[float, float]:
    """The smallest distance from the shape to the lines, straight up or down
    (V) and sideways (UI). Negative: the furthest in."""
    # Up and down: |v| less the shape's half height, straight between points
    # once the shape's own corners are among them, except where v is zero.
    grid = np.unique(np.concatenate([u[(u > -a) & (u < a)], [-a, -b, 0.0, b, a]]))
    vi = np.stack([np.interp(grid, u, row) for row in v])
    half = h * np.minimum(1.0, (a - np.abs(grid)) / (a - b)) if a > b else np.full(len(grid), h)
    up = float((np.abs(vi) - half).min())
    cross = np.signbit(vi[:, 1:]) != np.signbit(vi[:, :-1])
    if cross.any():
        i, j = np.nonzero(cross)
        s = vi[i, j] / (vi[i, j] - vi[i, j + 1])
        at = half[j] + s * (half[j + 1] - half[j])
        up = min(up, float(-at.max()))
    # Sideways: |u| less the half width at that voltage, where the line is
    # within the shape's height. Its corners are at v = 0, +-h and u = 0.
    u0, v0 = np.broadcast_to(u[None, :-1], v[:, 1:].shape), v[:, :-1]
    du, dv = np.broadcast_to(np.diff(u)[None, :], v0.shape), np.diff(v, axis=1)
    near = (np.minimum(v0, v0 + dv) <= h) & (np.maximum(v0, v0 + dv) >= -h)
    if not near.any():
        return up, math.nan
    u0, v0, du, dv = u0[near], v0[near], du[near], dv[near]
    side = math.inf
    with np.errstate(divide="ignore", invalid="ignore"):
        at = [np.zeros(len(u0)), np.ones(len(u0)), -v0 / dv, (h - v0) / dv, (-h - v0) / dv, -u0 / du]
    for s in at:
        s = np.nan_to_num(np.clip(s, 0.0, 1.0))
        x, y = np.abs(u0 + s * du), np.abs(v0 + s * dv)
        inside = y <= h * (1 + 1e-9)
        if inside.any():
            side = min(side, float((x - (a - (a - b) * y / h))[inside].min()))
    return up, side


def _bits(eye: EyeData) -> tuple[np.ndarray, np.ndarray]:
    """Every fold as drawn: times about the middle of the eye (UI), volts."""
    step = float(eye.t_ui[1] - eye.t_ui[0])
    n = eye.folds.shape[1]
    fine = max(1, math.ceil(_POINTS_PER_UI * step))
    pos = np.linspace(0.0, n - 1.0, (n - 1) * fine + 1)
    u = float(eye.t_ui[0]) - step + pos * step - eye.centre_ui
    keep = (u > -1.0 - step) & (u < 1.0 + step)
    return u[keep], pos[keep]


def middle_v(eye: EyeData) -> float:
    """Midway between the eye's average high and low levels at its middle."""
    k = int(np.argmin(np.abs(eye.t_ui - eye.centre_ui))) + 1
    s = eye.folds[:, k]
    mid = float(s.mean())
    hi, lo = s[s > mid], s[s <= mid]
    return 0.5 * float(hi.mean() + lo.mean()) if len(hi) and len(lo) else mid


def _best_shift(u: np.ndarray, v: np.ndarray, a: float, b: float, h: float) -> float:
    """The move in time, within a quarter of a UI, with the largest margin
    (the middle of them where several are equal)."""
    lo, hi, best = -0.25, 0.25, 0.0
    for _ in range(3):
        tries = np.linspace(lo, hi, 21)
        g = np.array([float(_gauge(u[None, :] - d, v, a, b, h).min()) for d in tries])
        best = float(tries[np.nonzero(g >= g.max() - 1e-9)[0]].mean())
        step = float(tries[1] - tries[0])
        lo, hi = best - step, best + step
    return best


def judge(eye: EyeData, mask: Mask, *, diff: bool, rate_bps: float, point: str = "rx_pins",
          centre_v: float | None = None, jitter_ui: float = 0.0, shift: bool = False,
          model_units: bool = False, at_ui: float | None = None,
          grow_v: float = 0.0) -> MaskResult:
    """*eye* against *mask*. *point* is where the eye is taken (a key of
    ``POINTS``); *model_units*: the signal is an IBIS-AMI model's own output,
    which is not in volts at a pin. *at_ui*: the mask's middle is a strobe,
    this far from the eye's (and not moved further). *grow_v* is added to its
    inner voltage each side, for crosstalk the bits do not have."""
    if centre_v is None:
        centre_v = 0.0 if diff else middle_v(eye)
    base = MaskResult(mask, NOT_JUDGED, centre_v=centre_v, jitter_ui=jitter_ui,
                      x0_ui=eye.centre_ui, shift_ui=at_ui or 0.0, grow_v=grow_v)
    why = mask.problem() or _why_not(mask, diff=diff, rate_bps=rate_bps, point=point,
                                     model_units=model_units, met=at_ui is not None)
    if why:
        return replace(base, why=why)
    at_middle = eye.folds[:, int(np.argmin(np.abs(eye.t_ui - eye.centre_ui))) + 1]
    if not at_middle.min() < centre_v < at_middle.max():
        # The shape would sit outside the eye and every bit would clear it.
        return replace(base, why=f"every bit is on one side of the mask's middle, {centre_v:.3g} V")
    a, b = mask.half_widths(jitter_ui)
    h = mask.inner_v + grow_v
    u, pos = _bits(eye)
    folds = eye.folds
    move = at_ui or 0.0
    if shift and at_ui is None:
        thin = slice(None, None, max(1, len(u) // 256))
        rows = _resample(folds, pos[thin]) - centre_v
        move = _best_shift(u[thin], rows, a, b, h)
        here, there = (float(_gauge(u[None, thin] - d, rows, a, b, h).min()) for d in (0.0, move))
        if there < here + 0.005:           # nothing to gain by moving
            move = 0.0
    n = len(folds)
    size, at_u, at_v = np.empty(n), np.empty(n), np.empty(n)
    up, side = math.inf, math.inf
    outer = np.full(n, math.inf)
    outer_u, limits = np.zeros(n), np.full(n, math.nan)
    middle = np.abs(u) <= 0.5
    for k in range(0, n, _CHUNK):
        part = slice(k, k + _CHUNK)
        v = _resample(folds[part], pos) - centre_v
        size[part], at_u[part], at_v[part] = _segment_min(u - move, v, a, b, h)
        d_up, d_side = _distances(u - move, v, a, b, h)
        up = min(up, d_up)
        side = min(side, d_side) if math.isfinite(d_side) else side
        if mask.outer_v is None:
            continue
        limit = np.full(len(v), mask.outer_v)
        if mask.outer_transition_v is not None:
            now = v[:, int(np.argmin(np.abs(u)))] > 0
            before = v[:, int(np.argmin(np.abs(u + 1.0)))] > 0
            limit[now != before] = mask.outer_transition_v
        peak = np.abs(v[:, middle])
        j = np.argmax(peak, axis=1)
        outer[part] = limit - peak[np.arange(len(v)), j]
        outer_u[part] = u[middle][j]
        limits[part] = limit
    i = int(np.argmin(size))
    out = replace(base, n_bits=n, n_hits=int(np.count_nonzero((size < 1 - 1e-9) | (outer < 0))),
                  margin_pct=(float(size[i]) - 1.0) * 100, margin_v=up,
                  margin_ui=side if math.isfinite(side) else math.nan,
                  at_ui=float(at_u[i]) + move + 0.5, at_v=float(at_v[i]) + centre_v,
                  shift_ui=move, status=PASS)
    if mask.outer_v is not None:
        i = int(np.argmin(outer))
        out = replace(out, outer_margin_v=float(outer[i]), outer_at_ui=float(outer_u[i]) + 0.5,
                      outer_limit_v=float(limits[i]))
    if out.n_hits:
        return replace(out, status=FAIL)
    return replace(out, status=WARN) if out.margin_pct < MARGINAL_PCT else out


def _why_not(mask: Mask, *, diff: bool, rate_bps: float, point: str, model_units: bool,
             met: bool = False) -> str:
    """Why a built-in mask does not apply to this eye ("" when it does).
    *met*: this is the eye ``mask.needs`` asks for."""
    if mask.id == CUSTOM:
        return ""
    if model_units:
        return "this eye is an IBIS-AMI model's output, not the voltage at a pin"
    if mask.diff is not None and mask.diff != diff:
        return ("it is for a differential pair and this is a single line" if mask.diff
                else "it is for a single line and this is a differential pair")
    if mask.rate_bps is not None and not mask.rate_bps[0] <= rate_bps <= mask.rate_bps[1]:
        return f"it is for {mask.rate_text()} and this eye is at {rate_bps / 1e9:.4g} Gb/s"
    if mask.point and mask.point != point:
        return f"it applies at {POINTS[mask.point]} and this eye is taken at {POINTS[point]}"
    if mask.needs and not met:
        return f"it is judged only {mask.needs}"
    return ""


def judge_contour(contour: BerContour, mask: Mask, *, diff: bool, rate_bps: float,
                  point: str = "rx_pins", equaliser: str = "", jitter_known: bool = False,
                  jitter_ui: float = 0.0, eye: EyeData | None = None) -> MaskResult:
    """The statistical eye's boundary at its bit error ratio against *mask*,
    middle on middle.

    *equaliser* is the receive equaliser in words; without one the mask is
    not judged, because it is defined behind one. *jitter_known*: the contour
    has random jitter in it, or *jitter_ui* stands for it. Without either,
    the eye is wider than the real one: entering the mask is still a failure,
    and clearing it is not a result. *eye* gives
    the axes the outline is drawn on. The outer limits are not judged: the eye
    is the signal after the equaliser, whose peaks (a DFE's steps among them)
    are not at a pin."""
    x0 = eye.centre_ui if eye is not None else 1.0
    out = MaskResult(mask, NOT_JUDGED, jitter_ui=jitter_ui, x0_ui=x0)
    why = mask.problem() or _why_not(mask, diff=diff, rate_bps=rate_bps, point=point,
                                     model_units=False, met=True)
    if not why and not equaliser:
        why = ("it applies behind a receive equaliser and none is set (CTLE or DFE, in the "
               "simulation settings)")
    if why:
        return replace(out, why=why)
    out = replace(out, ber=contour.ber,
                  basis=f"Behind this receive equaliser: {equaliser}. FYSA has not checked it "
                        "against the standard's reference one."
                  + (" The outer limit is not judged: the eye is the signal after that "
                     "equaliser, not at its input." if mask.outer_v is not None else ""))
    a, b = mask.half_widths(jitter_ui)
    h = mask.inner_v
    t = contour.t_ui
    solid = np.isfinite(contour.upper_v) & np.isfinite(contour.lower_v) \
        & (t > contour.left_ui) & (t < contour.right_ui)
    if not contour.is_open or not solid.any():
        out = replace(out, status=FAIL, margin_pct=-100.0, margin_v=-h, margin_ui=-a, at_ui=0.5,
                      at_v=0.0)
    else:
        thr = contour.threshold_v
        u = np.concatenate([[contour.left_ui], t[solid], [contour.right_ui]])
        v = np.array([[thr, *contour.upper_v[solid], thr], [thr, *contour.lower_v[solid], thr]])
        size, at_u, at_v = _segment_min(u, v, a, b, h)
        i = int(np.argmin(size))
        up, side = _distances(u, v, a, b, h)
        margin = (float(size[i]) - 1.0) * 100
        if not u[0] < 0.0 < u[-1]:                # closed at the mask's own middle
            margin, up, side = -100.0, -h, -a
        out = replace(
            out, margin_pct=margin, margin_v=up, margin_ui=side, at_ui=float(at_u[i]) + 0.5,
            at_v=float(at_v[i]),
            status=FAIL if margin < -1e-7 else WARN if margin < MARGINAL_PCT else PASS,
            outline=np.column_stack([np.concatenate([u, u[::-1]]) + x0,
                                     np.concatenate([v[0], v[1][::-1]])]))
    if out.status != FAIL and not jitter_known:
        return replace(out, status=NOT_JUDGED, why=(
            f"it clears by {out.margin_pct:.0f} % with no random jitter set, and the mask is for "
            "an eye with jitter (set the random jitter in the simulation settings)"))
    return out


def judge_choice(eye: EyeData, choice: MaskChoice, *, diff: bool, rate_bps: float,
                 profile: str = "", model_units: bool = False) -> MaskResult | None:
    """*eye* against the mask of *choice* (``None``: no mask chosen)."""
    mask = choice.mask(profile)
    if mask is None:
        return None
    centre = float(choice.mask_centre_v) if mask.id == CUSTOM and choice.mask_centre_v else None
    return judge(eye, mask, diff=diff, rate_bps=rate_bps, point=choice.mask_point,
                 centre_v=centre, jitter_ui=choice.mask_jitter_ui, shift=choice.mask_shift,
                 model_units=model_units)
