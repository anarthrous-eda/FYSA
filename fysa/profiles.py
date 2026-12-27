"""Interface profiles: what a class of nets is, and the limits a channel on
it is judged against.

A profile names an interface (USB, PCIe, DDR, LVDS ...) with its target
impedance, data rate, transmitter edge and swing, and limits for insertion
loss and return loss at Nyquist, skew and the eye. The built-in set is
``fysa/data/profiles.json``; ``~/.fysa/profiles.json`` (the same format) adds
to it or replaces entries by id.

**Every limit is a guide value** chosen for a first look at a board, not a
standard's compliance limit: the standards budget a whole channel
(connectors, cables, the far board) and often an equalising receiver, which
FYSA's board-only, unequalised check does not reproduce. The verdict says so.
Where the standard's receiver equalises, a profile may carry its reference
equaliser and the eye limits after it (:class:`RxEq`, ``rx_eq`` in the
file); the statistical eye at the BER is then judged. No built-in profile
has one, because none could be traced to a source (``docs/validation.md``).
Each profile's ``basis`` records which of its numbers were checked against
published sources and which are FYSA's own (``docs/validation.md`` has the
table).

A net class gets a profile from the project (``targets.classes.<class>.
profile``) or from an interface keyword in its name (:func:`profile_for_name`,
an assumption that the Checklist lists).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
INFO = "INFO"

_BUILTIN = Path(__file__).resolve().parent / "data" / "profiles.json"
#: A result within this share of a limit is marginal (a warning).
MARGIN = 0.10


@dataclass(frozen=True)
class RxEq:
    """The reference receive equaliser a standard judges a channel through,
    and the eye it must leave (``rx_eq`` in a profile).

    A CTLE of one zero and two poles tried at each of ``ctle_dc_gain_db``
    (:func:`fysa.sim.chanstat.reference_ctle`; no gains: no CTLE), then a DFE
    of ``dfe_taps`` taps, each limited to ``dfe_tap_limit_v`` volts of
    feedback or to ``dfe_tap_limit`` of the main cursor (one value for all
    taps or one per tap; empty: no limit). The eye is read at
    ``target_ber`` and judged against ``min_eye_height_v`` (volts, the
    tallest opening) and ``min_eye_width_ui``; a limit left out is not
    judged. ``basis`` names the source of every number: a profile only gets
    an ``rx_eq`` whose numbers can be traced.
    """
    ctle_dc_gain_db: tuple[float, ...] = ()
    ctle_f_zero_hz: float | None = None
    ctle_f_pole1_hz: float | None = None
    ctle_f_pole2_hz: float | None = None
    dfe_taps: int = 0
    dfe_tap_limit_v: tuple[float, ...] = ()
    dfe_tap_limit: tuple[float, ...] = ()
    target_ber: float = 1e-12
    min_eye_height_v: float | None = None
    min_eye_width_ui: float | None = None
    basis: str = ""

    @property
    def has_ctle(self) -> bool:
        return bool(self.ctle_dc_gain_db) and bool(self.ctle_f_pole1_hz) \
            and bool(self.ctle_f_pole2_hz)

    @property
    def judged(self) -> bool:
        return self.min_eye_height_v is not None or self.min_eye_width_ui is not None

    def describe(self) -> str:
        parts = []
        if self.has_ctle:
            g = self.ctle_dc_gain_db
            parts.append(f"CTLE {min(g):g} to {max(g):g} dB" if len(g) > 1 else f"CTLE {g[0]:g} dB")
        if self.dfe_taps:
            parts.append(f"{self.dfe_taps}-tap DFE")
        return " and ".join(parts) or "no equaliser"


def _rx_eq(d: Any) -> RxEq | None:
    """``rx_eq`` of a profile, or ``None`` when it is missing or unusable."""
    if not isinstance(d, dict):
        return None

    def nums(key: str) -> tuple[float, ...]:
        v = d.get(key)
        if v is None:
            return ()
        try:
            return tuple(float(x) for x in (v if isinstance(v, (list, tuple)) else [v]))
        except (TypeError, ValueError):
            return ()

    def num(key: str) -> float | None:
        v = nums(key)
        return v[0] if v else None
    try:
        taps = max(int(d.get("dfe_taps") or 0), 0)
    except (TypeError, ValueError):
        taps = 0
    ber = num("target_ber")
    rx = RxEq(ctle_dc_gain_db=nums("ctle_dc_gain_db"), ctle_f_zero_hz=num("ctle_f_zero_hz"),
              ctle_f_pole1_hz=num("ctle_f_pole1_hz"), ctle_f_pole2_hz=num("ctle_f_pole2_hz"),
              dfe_taps=taps, dfe_tap_limit_v=nums("dfe_tap_limit_v"),
              dfe_tap_limit=nums("dfe_tap_limit"),
              target_ber=ber if ber is not None and 0.0 < ber < 0.5 else 1e-12,
              min_eye_height_v=num("min_eye_height_v"),
              min_eye_width_ui=num("min_eye_width_ui"), basis=str(d.get("basis") or ""))
    if rx.ctle_dc_gain_db and not rx.has_ctle:
        log.warning("A profile's rx_eq gives CTLE gains without both poles; it is ignored.")
        return None
    return rx if rx.has_ctle or rx.dfe_taps or rx.judged else None


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    diff: bool
    z_ohm: float
    tol_pct: float = 10.0
    keywords: tuple[str, ...] = ()
    data_rate_bps: float | None = None
    tx_rise_s: float | None = None
    tx_swing_v: float | None = None
    max_il_db: float | None = None
    min_rl_db: float | None = None
    max_skew_s: float | None = None
    min_eye_height: float | None = None      # share of the swing
    min_eye_width_ui: float | None = None
    equalised: bool = False
    note: str = ""
    #: Which of the numbers were checked against published sources, and
    #: which are FYSA's own.
    basis: str = ""
    #: The standard's reference receive equaliser and the eye after it, where
    #: its numbers could be traced (else ``None``: the eye is not judged).
    rx_eq: RxEq | None = None

    @property
    def has_channel(self) -> bool:
        """Whether the profile sets the channel's rate (else: impedance only)."""
        return self.data_rate_bps is not None

    def describe(self) -> str:
        kind = "differential" if self.diff else "single-ended"
        out = f"{self.label}: {self.z_ohm:g} Ω {kind} ± {self.tol_pct:g} %"
        if self.data_rate_bps:
            out += f", {self.data_rate_bps / 1e9:g} Gb/s"
        return out


def _profile(pid: str, d: dict[str, Any]) -> Profile | None:
    def num(key: str) -> float | None:
        v = d.get(key)
        try:
            return None if v is None else float(v)
        except (TypeError, ValueError):
            return None
    z = num("z_ohm")
    if z is None or z <= 0:
        return None
    return Profile(
        id=pid, label=str(d.get("label") or pid), diff=bool(d.get("diff", False)), z_ohm=z,
        tol_pct=num("tol_pct") or 10.0,
        keywords=tuple(str(k).upper() for k in d.get("keywords") or ()),
        data_rate_bps=num("data_rate_bps"), tx_rise_s=num("tx_rise_s"),
        tx_swing_v=num("tx_swing_v"), max_il_db=num("max_il_db"), min_rl_db=num("min_rl_db"),
        max_skew_s=num("max_skew_s"), min_eye_height=num("min_eye_height"),
        min_eye_width_ui=num("min_eye_width_ui"), equalised=bool(d.get("equalised", False)),
        note=str(d.get("note") or ""), basis=str(d.get("basis") or ""),
        rx_eq=_rx_eq(d.get("rx_eq")))


def _read(path: Path) -> dict[str, Profile]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("Could not read interface profiles from %s (%s).", path, e)
        return {}
    out: dict[str, Profile] = {}
    for pid, d in (doc.get("profiles") or {}).items():
        if isinstance(d, dict):
            p = _profile(str(pid), d)
            if p is not None:
                out[p.id] = p
    return out


def user_profiles_path() -> Path:
    """The user's own profiles (optional): ``~/.fysa/profiles.json``, or
    ``~/.tysa/profiles.json`` (from before the rename from TYSA) when only
    that one exists."""
    path = Path.home() / ".fysa" / "profiles.json"
    legacy = Path.home() / ".tysa" / "profiles.json"
    if not path.is_file() and legacy.is_file():
        return legacy
    return path


@lru_cache(maxsize=1)
def all_profiles() -> dict[str, Profile]:
    """Built-in profiles, then the user's (which replace by id). Listed in
    file order: the more specific interfaces come first, so their keywords
    win."""
    out = _read(_BUILTIN)
    try:
        user = user_profiles_path()
        if user.is_file():
            out = {**out, **_read(user)}
    except Exception as e:  # noqa: BLE001 - the user file is optional
        log.debug("No user profiles: %s", e)
    return out


def get(profile_id: str | None) -> Profile | None:
    return all_profiles().get(profile_id) if profile_id else None


def _tokens(name: str) -> str:
    """*name* upper-cased with separators as single underscores, padded so a
    keyword matches whole tokens only."""
    return "_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") + "_"


def profile_for_name(name: str) -> Profile | None:
    """The profile whose keyword appears in *name* (a net class name) as
    whole tokens: ``USB3_SS`` is USB 3, ``BUSBAR`` is nothing."""
    text = _tokens(name)
    for p in all_profiles().values():
        for k in p.keywords:
            if "_" + re.sub(r"[^A-Z0-9]+", "_", k).strip("_") + "_" in text:
                return p
    return None


@dataclass
class Check:
    name: str
    value: str
    limit: str
    status: str


@dataclass
class Verdict:
    status: str = PASS
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add(self, name: str, value: str, limit: str, status: str) -> None:
        self.checks.append(Check(name, value, limit, status))
        order = (INFO, PASS, WARN, FAIL)
        if status != INFO and order.index(status) > order.index(self.status):
            self.status = status

    def reasons(self) -> str:
        bad = [f"{c.name} {c.value} (guide {c.limit})" for c in self.checks
               if c.status in (WARN, FAIL)]
        return "; ".join(bad)


def _upper(value: float, limit: float) -> str:
    """Status of *value* against an upper *limit*."""
    if value > limit:
        return FAIL
    return WARN if value > limit * (1.0 - MARGIN) else PASS


def _lower(value: float, limit: float) -> str:
    if value < limit:
        return FAIL
    return WARN if value < limit * (1.0 + MARGIN) else PASS


def judge(*, profile: Profile | None, z_range: tuple[float, float] | None,
          z_target: float | None, z_tol_pct: float, il_db: float, rl_db: float,
          skew_s: float, max_skew_s: float, eye_height_v: float | None,
          eye_width_ui: float | None, swing_v: float, is_pair: bool,
          ber_eye_height_v: float | None = None, ber_eye_width_ui: float | None = None,
          ber: float | None = None, equaliser: str = "",
          reference_equaliser: bool = False) -> Verdict:
    """One channel against *profile* (or, with none, the simulation
    settings' limits: an open eye, the skew limit and the impedance window).
    One function for the viewer, the CLI and the report.

    ``ber_eye_height_v`` and ``ber_eye_width_ui`` are the statistical eye at
    ``ber`` (:mod:`fysa.sim.stateye`) after the receive ``equaliser`` (in
    words). Where the profile's receiver equalises, that eye is judged only
    when it was made with the profile's own reference equaliser
    (``reference_equaliser``) and the profile carries limits for it
    (:class:`RxEq`); otherwise it is listed and not judged."""
    v = Verdict()
    if z_range is not None and z_target:
        lo, hi = z_target * (1 - z_tol_pct / 100), z_target * (1 + z_tol_pct / 100)
        ok = lo <= z_range[0] and z_range[1] <= hi
        v.add("Zdiff" if is_pair else "Z0", f"{z_range[0]:.0f}-{z_range[1]:.0f} Ω",
              f"{z_target:g} Ω ± {z_tol_pct:g} %", PASS if ok else WARN)
    p = profile
    if p is not None and p.max_il_db is not None:
        v.add("loss", f"{il_db:.1f} dB", f"≤ {p.max_il_db:g} dB", _upper(il_db, p.max_il_db))
    if p is not None and p.min_rl_db is not None:
        v.add("return loss", f"{rl_db:.1f} dB", f"≥ {p.min_rl_db:g} dB",
              _lower(rl_db, p.min_rl_db))
    if is_pair:
        lim = p.max_skew_s if p is not None and p.max_skew_s is not None else max_skew_s
        v.add("skew", f"{skew_s * 1e12:.1f} ps", f"≤ {lim * 1e12:g} ps",
              _upper(skew_s, lim) if p is not None and p.max_skew_s is not None
              else (WARN if skew_s > lim else PASS))
    frac = None if eye_height_v is None or swing_v <= 0 else eye_height_v / swing_v
    has_ber = ber_eye_height_v is not None and ber_eye_width_ui is not None and ber
    rx = p.rx_eq if p is not None else None
    if p is not None and p.equalised and rx is not None and rx.judged and has_ber \
            and reference_equaliser:
        assert ber_eye_height_v is not None and ber_eye_width_ui is not None
        if rx.min_eye_height_v is not None:
            v.add(f"eye height at BER {ber:g}", f"{ber_eye_height_v * 1e3:.1f} mV",
                  f"≥ {rx.min_eye_height_v * 1e3:g} mV",
                  _lower(ber_eye_height_v, rx.min_eye_height_v))
        if rx.min_eye_width_ui is not None:
            v.add(f"eye width at BER {ber:g}", f"{ber_eye_width_ui:.2f} UI",
                  f"≥ {rx.min_eye_width_ui:g} UI", _lower(ber_eye_width_ui, rx.min_eye_width_ui))
        v.notes.append(f"The eye is judged after the profile's reference equaliser "
                       f"({equaliser or rx.describe()}), for random data at a BER of {ber:g}. "
                       "It holds this board's inter-symbol interference and only the jitter "
                       "and noise set in the simulation settings (none unless set); no "
                       "crosstalk, no error propagation.")
    elif p is not None and p.equalised:
        if frac is not None:
            v.add("eye (equalised as set)" if equaliser else "eye (unequalised)",
                  f"{frac:.0%} of swing", "not judged", INFO)
        if has_ber:
            assert ber_eye_height_v is not None and ber_eye_width_ui is not None
            v.add(f"eye at BER {ber:g}", f"{ber_eye_height_v * 1e3:.1f} mV, "
                  f"{ber_eye_width_ui:.2f} UI", "not judged", INFO)
        if equaliser:
            v.notes.append(f"The interface's receiver equalises; FYSA's eye is with the "
                           f"equaliser set in the simulation settings ({equaliser}), which "
                           "is not the standard's, and is not judged.")
        else:
            v.notes.append("The interface's receiver equalises; FYSA's eye is without it and "
                           "is not judged.")
    elif p is not None and (p.min_eye_height is not None or p.min_eye_width_ui is not None):
        if frac is None:
            v.add("eye", "not measurable", "open", FAIL)
        else:
            if p.min_eye_height is not None:
                v.add("eye height", f"{frac:.0%} of swing", f"≥ {p.min_eye_height:.0%}",
                      _lower(frac, p.min_eye_height))
            if p.min_eye_width_ui is not None and eye_width_ui is not None:
                v.add("eye width", f"{eye_width_ui:.2f} UI", f"≥ {p.min_eye_width_ui:g} UI",
                      _lower(eye_width_ui, p.min_eye_width_ui))
    else:
        closed = frac is None or frac <= 0.1
        v.add("eye", "closed" if closed else f"{frac:.0%} of swing", "open (> 10 %)",
              FAIL if closed else PASS)
    if p is not None:
        v.notes.append(f"Limits are {p.label} guide values, not the standard's compliance "
                       "limits." + (f" {p.note}" if p.note else ""))
    return v
