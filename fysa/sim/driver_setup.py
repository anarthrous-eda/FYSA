"""A driver described on the board as a What-if ideal driver is: single-ended
by its low and high levels, or differential by its open-circuit swing and
common mode, with an output resistance and separate rise and fall times.

Setups are kept in the project (``models.drivers``), keyed by the driving pin
(a pair: its positive pin, with the other leg in ``n_pin``). The keys and
units are those of the What-if driver block (:mod:`fysa.prelayout.topology`),
so :meth:`DriverSetup.block_params` is that block's parameters.

A pin's :class:`LegDrive` is what one leg does into an open circuit: a
differential driver of open-circuit swing ``vod`` moves each leg between
``vcm - vod/2`` and ``vcm + vod/2``, the N leg the other way and ``skew``
later.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

#: The source impedance is at least this (ohm): the solver needs one.
MIN_R_OHM = 0.1
MIN_EDGE_PS = 0.1


@dataclass(frozen=True)
class LegDrive:
    v_low: float
    v_high: float
    r_ohm: float
    rise_s: float
    fall_s: float
    #: -1: this leg moves opposite to its pattern (a pair's N leg).
    polarity: int = 1
    delay_s: float = 0.0

    @property
    def swing(self) -> float:
        return self.v_high - self.v_low


@dataclass(frozen=True)
class DriverSetup:
    diff: bool = False
    v_low_v: float = 0.0
    v_high_v: float = 3.3
    vod_v: float = 0.7
    vcm_v: float = 1.2
    r_out_ohm: float = 40.0
    rise_ps: float = 500.0
    fall_ps: float = 500.0
    skew_ps: float = 0.0
    #: A pair: the pin (``PART.PIN``) of the negative leg.
    n_pin: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> DriverSetup | None:
        """The setup, or ``None`` if *d* is not a usable one."""
        if not isinstance(d, dict):
            return None
        kw: dict[str, Any] = {"diff": d.get("diff") is True, "n_pin": str(d.get("n_pin") or "")}
        for k in ("v_low_v", "v_high_v", "vod_v", "vcm_v", "r_out_ohm", "rise_ps", "fall_ps",
                  "skew_ps"):
            if k in d:
                try:
                    kw[k] = float(d[k])
                except (TypeError, ValueError):
                    return None
        s = cls(**kw)
        return None if s.problem() else s

    def to_dict(self) -> dict[str, Any]:
        drop = ({"v_low_v", "v_high_v"} if self.diff
                else {"vod_v", "vcm_v", "skew_ps", "n_pin"})
        return {k: v for k, v in asdict(self).items() if k not in drop}

    def problem(self) -> str:
        """Why this can't drive anything, or ``""``."""
        nums = (self.v_low_v, self.v_high_v, self.vod_v, self.vcm_v, self.r_out_ohm,
                self.rise_ps, self.fall_ps, self.skew_ps)
        if not all(math.isfinite(v) for v in nums):
            return "Every value must be a number."
        if self.diff:
            if not self.n_pin:
                return "A differential driver needs the pin of its other leg."
            if self.vod_v <= 0:
                return "The open-circuit swing must be above 0 V."
        elif self.v_high_v <= self.v_low_v:
            return "The high level must be above the low level."
        if self.r_out_ohm < MIN_R_OHM:
            return f"The output resistance must be at least {MIN_R_OHM:g} ohm."
        if min(self.rise_ps, self.fall_ps) < MIN_EDGE_PS:
            return f"The rise and fall times must be at least {MIN_EDGE_PS:g} ps."
        return ""

    def leg(self, negative: bool = False) -> LegDrive:
        r, rise, fall = self.r_out_ohm, self.rise_ps * 1e-12, self.fall_ps * 1e-12
        if not self.diff:
            return LegDrive(self.v_low_v, self.v_high_v, r, rise, fall)
        lo, hi = self.vcm_v - self.vod_v / 2, self.vcm_v + self.vod_v / 2
        # skew_ps < 0: the P leg is the later one.
        late = self.skew_ps * 1e-12
        delay = max(late, 0.0) if negative else max(-late, 0.0)
        return LegDrive(lo, hi, r, rise, fall, -1 if negative else 1, delay)

    def block_params(self) -> dict[str, Any]:
        """The parameters of the same driver as a What-if block."""
        d = self.to_dict()
        d.pop("n_pin", None)
        return {"source": "ideal", **d}

    def describe(self) -> str:
        edges = (f"{self.rise_ps:g} ps edges" if self.rise_ps == self.fall_ps
                 else f"{self.rise_ps:g} / {self.fall_ps:g} ps edges")
        what = (f"differential, {self.vod_v:g} V open-circuit, {self.vcm_v:g} V common mode"
                if self.diff else f"single-ended, {self.v_low_v:g} to {self.v_high_v:g} V")
        return f"{what}, {self.r_out_ohm:g} Ω, {edges}"
