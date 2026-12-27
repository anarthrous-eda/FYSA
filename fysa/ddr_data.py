"""Device timing and layout rules for the DDR timing check, from
``fysa/data/ddr_timing.json``.

The file keeps three tiers apart, and so does this module:

1. :func:`standards`: device parameters **quoted from a named datasheet
   table** that was read (DDR3 only, so far). A standard with nothing
   verified lists the parameters it needs as ``required_inputs``; they come
   from the project file, never from a guess.
2. :func:`layout_rules`: **vendor layout-guide rules**, each written for
   that vendor's controller.
3. :func:`guides`: **FYSA's own guide values**.

Each entry's ``basis`` names the document, revision and table it was read
from, as ``fysa/data/profiles.json`` does.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

_FILE = Path(__file__).resolve().parent / "data" / "ddr_timing.json"

TIER_DATASHEET = "datasheet"
TIER_VENDOR_RULE = "vendor layout rule"
TIER_FYSA = "FYSA guide"
TIER_USER = "user input"


@dataclass(frozen=True)
class Standard:
    id: str
    label: str
    #: ``datasheet`` (tier 1) or ``user input`` (nothing verified).
    tier: str
    vddq_v: float
    speed_bins: dict[str, dict[str, Any]]
    default_speed: str
    required_inputs: tuple[str, ...]
    basis: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class LayoutRule:
    id: str
    label: str
    standards: tuple[str, ...]
    includes_package: bool
    basis: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    def window_s(self, key: str, speed: str = "") -> tuple[float, float] | None:
        """A ``[low, high]`` rule in seconds (``dq_minus_dqs_ps`` ...), or a
        ``..._by_speed`` one for *speed*."""
        v = self.raw.get(key)
        if v is None:
            v = (self.raw.get(key + "_by_speed") or {}).get(speed)
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return float(v[0]) * 1e-12, float(v[1]) * 1e-12
        return None

    def limit_s(self, key: str) -> float | None:
        v = self.raw.get(key)
        return float(v) * 1e-12 if isinstance(v, (int, float)) else None


@lru_cache(maxsize=1)
def _doc() -> dict[str, Any]:
    return json.loads(_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def standards() -> dict[str, Standard]:
    out = {}
    for sid, d in (_doc().get("standards") or {}).items():
        out[sid] = Standard(
            id=sid, label=str(d.get("label") or sid), tier=str(d.get("tier") or TIER_USER),
            vddq_v=float(d.get("vddq_v") or 0.0), speed_bins=dict(d.get("speed_bins") or {}),
            default_speed=str(d.get("default_speed") or ""),
            required_inputs=tuple(d.get("required_inputs") or ()),
            basis=str(d.get("basis") or ""), raw=d)
    return out


@lru_cache(maxsize=1)
def layout_rules() -> dict[str, LayoutRule]:
    out = {}
    for rid, d in (_doc().get("layout_rules") or {}).items():
        out[rid] = LayoutRule(
            id=rid, label=str(d.get("label") or rid),
            standards=tuple(d.get("standards") or ()),
            includes_package=bool(d.get("includes_package", False)),
            basis=str(d.get("basis") or ""), raw=d)
    return out


def guides() -> dict[str, Any]:
    return dict(_doc().get("fysa_guides") or {})
