"""Part and pin models for simulation, and how a pin's model is chosen.

A simulated net ends at component pins. Passive parts (R, C, L, ferrite
beads) are modelled from their values (:mod:`fysa.sim.netcircuit`). An
active pin needs a model, chosen in this order:

0. a **driver setup** (``models.drivers["U3.7"]``,
   :mod:`fysa.sim.driver_setup`), where the pin drives: its levels,
   resistance and edges;
1. a **pin override** in the project file (``models.pins["U3.7"]``: a
   resistance and/or capacitance to AC ground, optionally a role);
2. an **IBIS model** assigned to the part (``models.parts["U3"]``: file,
   component), linearised by :mod:`fysa.sim.ibis` (a driver's output
   resistance and edge, a receiver's input capacitance). Where the file offers
   the pin several ([Model Selector]), ``models.pin_ibis["U3.7"]`` names the
   one to use, else it is the file's default; :data:`NO_IBIS` there keeps the
   pin off its part's file. A pin the file offers none, such as one it doesn't
   list, can have any of the file's models there, and has none without;
3. the **defaults** in :class:`fysa.sim.settings.SimSettings`: an aggressor
   driver is ``driver_r_ohm`` with ``rise_s`` edges, an aggressor receiver
   ``receiver_c_f``, and any other active pin ``unknown_pin_ohm`` to AC
   ground (1 kohm unless changed).

Every model records where it came from, so results can say which numbers
were read from the design and which were assumed.

What a driver sends is separate from its model: ``models.stimuli["U3.7"]``
gives it its own frequency and pattern (:mod:`fysa.sim.stimulus`).

``models.unused["U3.7"]`` keeps what was typed for a pin and then switched off
(a driver setup, a resistance and capacitance, an IBIS model's name), to be
switched on again. No simulation reads it.

The same file holds supply-path data: per-part PSRR and EMIRR, and the PDN
Touchstone file (from FYPA) with its port map (:mod:`fysa.sim.supply`).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from fysa.netclass import designator_prefix
from fysa.sim.driver_setup import DriverSetup, LegDrive
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import Activity, DriverStimulus

log = logging.getLogger(__name__)

#: Designator prefixes of passive parts (modelled from their values).
PASSIVE_PREFIXES = frozenset({"R", "RN", "RA", "C", "CN", "L", "FB", "FL", "BEAD"})
#: Prefixes of parts with no electrical model here (open circuit).
IGNORED_PREFIXES = frozenset({"TP", "MH", "FID", "H", "TV", "SW", "S", "JP"})
#: Connectors: off-board ends, taken as receivers.
CONNECTOR_PREFIXES = frozenset({"J", "P", "CN", "X", "CON"})

DRIVER, RECEIVER, PASSIVE = "driver", "receiver", "passive"
#: In ``pin_ibis``: the pin does not use its part's IBIS file.
NO_IBIS = "-"


@dataclass(frozen=True)
class PinModel:
    """A linear pin: ``r_ohm`` and ``c_f`` to AC ground (``None`` = absent),
    package ``l_h``; a driver also has a swing and edge times."""
    kind: str
    r_ohm: float | None
    c_f: float | None
    source: str
    l_h: float = 0.0
    v_swing: float = 0.0
    rise_s: float = 0.0
    #: Receivers: the pin voltages where the clamp diodes conduct (IBIS).
    clamp_lo_v: float | None = None
    clamp_hi_v: float | None = None
    #: The driver setup's levels and edges, where the pin has one.
    drive: LegDrive | None = None

    def describe(self) -> str:
        parts = []
        if self.r_ohm is not None:
            parts.append(f"{_eng(self.r_ohm)}Ω")
        if self.c_f is not None and self.c_f > 0:
            parts.append(f"{_eng(self.c_f)}F")
        return (" ‖ ".join(parts) or "open") + f" ({self.source})"


def _eng(v: float) -> str:
    for scale, suf in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"),
                       (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(v) >= scale:
            return f"{v / scale:.3g} {suf}"
    return f"{v:.3g} "


def part_kind(designator: str) -> str:
    p = designator_prefix(designator)
    if p in PASSIVE_PREFIXES:
        return PASSIVE
    if p in IGNORED_PREFIXES:
        return "ignored"
    if p in CONNECTOR_PREFIXES:
        return "connector"
    return "active"


@dataclass
class ModelSet:
    pins: dict[str, dict[str, Any]] = field(default_factory=dict)
    parts: dict[str, dict[str, Any]] = field(default_factory=dict)
    pdn: dict[str, Any] = field(default_factory=dict)
    #: Driver setups by driving pin (a pair: its positive pin).
    drivers: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: A driver's own frequency and pattern, by pin (a pair: on both legs).
    stimuli: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The IBIS model chosen for a pin whose file offers several.
    pin_ibis: dict[str, str] = field(default_factory=dict)
    #: Values typed for a pin that are switched off; not simulated.
    unused: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> ModelSet:
        d = d or {}
        return cls(dict(d.get("pins") or {}), dict(d.get("parts") or {}),
                   dict(d.get("pdn") or {}), dict(d.get("drivers") or {}),
                   dict(d.get("stimuli") or {}), dict(d.get("pin_ibis") or {}),
                   dict(d.get("unused") or {}))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.pins:
            out["pins"] = self.pins
        if self.parts:
            out["parts"] = self.parts
        if self.pdn:
            out["pdn"] = self.pdn
        if self.drivers:
            out["drivers"] = self.drivers
        if self.stimuli:
            out["stimuli"] = self.stimuli
        if self.pin_ibis:
            out["pin_ibis"] = self.pin_ibis
        if self.unused:
            out["unused"] = self.unused
        return out

    # --- what a driver sends -------------------------------------------------

    def stimulus(self, designator: str, pin: str) -> DriverStimulus | None:
        """The pin's own frequency and pattern, if it has one."""
        return DriverStimulus.from_dict(self.stimuli.get(f"{designator}.{pin}"))

    def activity(self, designator: str, pin: str, s: SimSettings) -> Activity:
        """What the pin sends: its own stimulus over the settings'."""
        return Activity.of(self.stimulus(designator, pin), s)

    # --- driver setups -------------------------------------------------------

    def driver_setup(self, designator: str, pin: str) -> tuple[str, DriverSetup, bool] | None:
        """The setup that covers a pin: ``(its key, the setup, whether the pin
        is the pair's negative leg)``."""
        key = f"{designator}.{pin}"
        own = DriverSetup.from_dict(self.drivers.get(key))
        if own is not None:
            return key, own, False
        for k, d in self.drivers.items():
            if isinstance(d, dict) and d.get("diff") is True and d.get("n_pin") == key:
                s = DriverSetup.from_dict(d)
                if s is not None:
                    return k, s, True
        return None

    # --- per part ------------------------------------------------------------

    def part(self, designator: str) -> dict[str, Any]:
        return self.parts.get(designator) or {}

    def psrr_db(self, designator: str) -> float | None:
        v = self.part(designator).get("psrr_db")
        return float(v) if isinstance(v, (int, float)) else None

    def emirr_db(self, designator: str) -> float | None:
        v = self.part(designator).get("emirr_db")
        return float(v) if isinstance(v, (int, float)) else None

    def rise_s(self, designator: str, pin: str | None = None) -> float | None:
        """The edge rate set for a driver: on the pin, else on the part."""
        if pin is not None:
            ov = self.pins.get(f"{designator}.{pin}")
            v = ov.get("rise_s") if isinstance(ov, dict) else None
            if isinstance(v, (int, float)) and v > 0:
                return float(v)
        v = self.part(designator).get("rise_s")
        return float(v) if isinstance(v, (int, float)) and v > 0 else None

    def _ibis_part(self, designator: str) -> tuple[Any, str] | None:
        """``(file, component name)`` of the part's IBIS file. Raises for one
        that can't be read; None where the part has none or no component."""
        spec = self.part(designator)
        path, comp = spec.get("ibis"), spec.get("component")
        if not path:
            return None
        from fysa.sim.ibis import load_ibis
        ib = load_ibis(path)
        if not comp and len(ib.components) == 1:
            comp = next(iter(ib.components))
        return (ib, comp) if comp else None

    def ibis_choices(self, designator: str, pin: str) -> list[tuple[str, str]]:
        """``(model, description)`` of the IBIS models the part's file offers
        for a pin, the file's default first."""
        try:
            from fysa.sim.ibis import model_choices
            got = self._ibis_part(designator)
            return model_choices(*got, pin) if got else []
        except Exception as e:  # noqa: BLE001 - as _ibis_model: a bad file offers nothing
            log.debug("No IBIS models for %s.%s: %s", designator, pin, e)
            return []

    def ibis_unmatched(self, designator: str, pin: str) -> str:
        """Why the part's IBIS file offers the pin no model, where the file can
        be read, so any of its models can be chosen for the pin. Else ""."""
        try:
            from fysa.sim.ibis import _get_component, model_choices
            got = self._ibis_part(designator)
            if got is None or not got[0].models or model_choices(*got, pin):
                return ""
            pins = _get_component(*got).pins
        except Exception as e:  # noqa: BLE001 - as ibis_choices
            log.debug("No IBIS models for %s.%s: %s", designator, pin, e)
            return ""
        if pin in pins:
            return f"The file has no model for pin {pin} ({pins[pin].signal_name})."
        names = ", ".join(list(pins)[:3])
        return f"The file doesn't list pin {pin}" + (
            f". Its pins have names such as {names}." if names else ".")

    def ibis_choice(self, designator: str, pin: str) -> str:
        """The IBIS model chosen for the pin ("": the file's default)."""
        name = str(self.pin_ibis.get(f"{designator}.{pin}") or "")
        return "" if name == NO_IBIS else name

    def ibis_picked(self, designator: str, pin: str) -> str:
        """The model chosen for a pin the file offers none ("": none, or it is
        not in the file any more)."""
        name = self.ibis_choice(designator, pin)
        if not name or not self.ibis_unmatched(designator, pin):
            return ""
        got = self._ibis_part(designator)
        return name if got is not None and name in got[0].models else ""

    def ibis_off(self, designator: str, pin: str) -> bool:
        """Whether the pin is kept off its part's IBIS file."""
        return self.pin_ibis.get(f"{designator}.{pin}") == NO_IBIS

    def _ibis_model(self, designator: str, pin: str):
        if self.ibis_off(designator, pin):
            return None, ""
        try:
            from fysa.sim.ibis import find_model_for_pin, pin_parasitics, pin_using
            got = self._ibis_part(designator)
            if got is None:
                return None, ""
            ib, comp = got
            model = find_model_for_pin(ib, comp, pin, self.ibis_choice(designator, pin))
            pkg = None
            if model is not None:
                part = ib.components[comp]
                # As SI Lab: a pin that isn't in the file has the package of
                # the first one with its model.
                at = part.pins.get(pin) or pin_using(ib, part, model.name)
                pkg = pin_parasitics(part, at) if at is not None else None
            return (model, pkg), f"IBIS {ib.file_name or self.part(designator)['ibis']} {comp}"
        except Exception as e:  # noqa: BLE001 - a bad model falls back to defaults
            log.warning("IBIS model for %s.%s not used: %s", designator, pin, e)
            return None, ""

    # --- per pin --------------------------------------------------------------

    def pin_model(self, designator: str, pin: str, role: str, s: SimSettings) -> PinModel:
        """The model of an active pin in *role* (``driver``: drives an
        aggressor; ``receiver``: an aggressor's load; anything else: a pin
        on a victim, or a pin whose role is unknown).

        A driver's edge rate is the one set on the pin, else on the part,
        else its IBIS ramp, else the global edge rate. A driver setup comes
        before all of them."""
        if role == DRIVER and (found := self.driver_setup(designator, pin)) is not None:
            leg = found[1].leg(found[2])
            ov = self.pins.get(f"{designator}.{pin}")
            c = ov.get("c") if isinstance(ov, dict) else None
            return PinModel(DRIVER, leg.r_ohm, float(c) if c is not None else None,
                            "driver setup", v_swing=leg.swing, rise_s=leg.rise_s, drive=leg)
        m = self._pin_model(designator, pin, role, s)
        if m.kind == DRIVER:
            rise = self.rise_s(designator, pin)
            if rise is not None:
                from dataclasses import replace
                m = replace(m, rise_s=rise)
        return m

    def _pin_model(self, designator: str, pin: str, role: str, s: SimSettings) -> PinModel:
        ov = self.pins.get(f"{designator}.{pin}")
        if isinstance(ov, dict) and (ov.get("r") is not None or ov.get("c") is not None):
            r = ov.get("r")
            c = ov.get("c")
            kind = str(ov.get("role") or role)
            return PinModel(kind, float(r) if r is not None else None,
                            float(c) if c is not None else None, "override",
                            v_swing=s.v_io if kind == DRIVER else 0.0,
                            rise_s=s.rise_s if kind == DRIVER else 0.0)
        found, src = self._ibis_model(designator, pin)
        if found is not None:
            model, pkg = found
            l_pkg = pkg[1] if pkg else 0.0
            if model is not None:
                from fysa.sim.ibis import driver_model, receiver_model
                mtype = str(getattr(model, "model_type", "")).lower()
                is_output = any(k in mtype for k in ("output", "i/o", "3-state", "open"))
                if role == DRIVER and is_output:
                    d = driver_model(model)
                    return PinModel(DRIVER, d.r_out, d.c_comp, src + f" {model.name}",
                                    l_h=l_pkg, v_swing=d.v_high - d.v_low,
                                    rise_s=d.t_rise_s or s.rise_s)
                if is_output and role not in (RECEIVER, DRIVER):
                    # An output on a victim (an amplifier's output): its output
                    # resistance holds the node.
                    try:
                        d = driver_model(model)
                        return PinModel("source", d.r_out, d.c_comp, src + f" {model.name}",
                                        l_h=l_pkg)
                    except ValueError:
                        pass
                rx = receiver_model(model)
                return PinModel(RECEIVER, None, rx.c_comp, src + f" {model.name}", l_h=l_pkg,
                                clamp_lo_v=rx.v_clamp_lo, clamp_hi_v=rx.v_clamp_hi)
        if role == DRIVER:
            return PinModel(DRIVER, s.driver_r_ohm, None, "default driver",
                            v_swing=s.v_io, rise_s=s.rise_s)
        if role == RECEIVER:
            return PinModel(RECEIVER, None, s.receiver_c_f, "default receiver")
        return PinModel("unknown", s.unknown_pin_ohm, None, "unmodelled pin default")
