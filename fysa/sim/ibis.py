"""IBIS (.ibs) reader and linearised driver / receiver models.

IBIS describes a buffer by tables rather than by a netlist: I-V curves for
the pull-down and pull-up transistors and the two clamp diodes, a ramp (or
full V-t waveforms) for the switching edge, the die capacitance ``C_comp``
and the package parasitics, each with typical, minimum and maximum columns.
FYSA's simulator works in the frequency domain, so it cannot step those
non-linear curves in time. What it needs instead is a Thevenin-style
approximation that holds for the small-signal behaviour around each logic
level:

* a driver as an ideal step between ``v_low`` and ``v_high`` with a finite
  rise / fall time, behind an output resistance and ``C_comp``
* a receiver as ``C_comp`` with, optionally, a clamp resistance for the
  region where a clamp diode conducts

The output resistance comes from the slope of the pull-down table near
``Vout = 0`` (and of the pull-up table near ``Vout = Vcc``, where its
voltage column ``Vcc - Vout`` is near zero). That's the part of the curve a
properly terminated line actually works in; the saturated region further out
only matters for heavily mismatched lines, where a linear model is
optimistic anyway.

The parser covers the parts of IBIS 2.1 - 7.x that these models need and
skips the rest: keywords are case-insensitive (spaces and underscores are
the same), ``|`` starts a comment unless ``[Comment Char]`` changes it, and
numbers take the spec's scale letters (``T G M k m u n p f``, so ``M`` is
mega and ``m`` milli) with any trailing unit ignored, e.g. ``1.2nH`` or
``50mohm``. ``NA`` reads as ``None`` and a missing min / max falls back to
typ, as the spec says.

Power-aware keywords (IBIS 5.0 and later) are read as data and left to the
SI Lab Accurate engine (:mod:`fysa.prelayout.supply`): the
``[Composite Current]`` I-t table under a V-t waveform (BIRD95), the
``[ISSO PU]`` / ``[ISSO PD]`` tables (BIRD98), the ``C_comp_pullup`` ...
split of ``C_comp`` and the component's ``[Pin Mapping]``.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

import numpy as np

Corner = Literal["typ", "min", "max"]

#: Model_type values from the IBIS specification (lower case). Unknown types
#: are kept as written rather than rejected.
MODEL_TYPES = frozenset({
    "input", "output", "i/o", "3-state", "open_drain", "open_sink", "open_source",
    "i/o_open_drain", "i/o_open_sink", "i/o_open_source", "input_ecl", "output_ecl",
    "i/o_ecl", "3-state_ecl", "terminator", "series", "series_switch",
    "input_diff", "output_diff", "i/o_diff", "3-state_diff",
})

#: Types that can't drive, whatever tables they carry.
_RECEIVE_ONLY = frozenset({"input", "input_ecl", "input_diff", "terminator"})

_SCALE = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9,
          "p": 1e-12, "f": 1e-15}
_NUMBER = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)(.*)$")
_KEYWORD = re.compile(r"^\s*\[([^\]]+)\]\s*(.*)$")


def parse_number(token: str) -> float | None:
    """One IBIS number: scale letter applied, unit ignored, ``NA`` -> None.

    Raises ValueError for text that isn't a number."""
    t = token.strip()
    if t.upper() == "NA":
        return None
    m = _NUMBER.match(t)
    if m is None:
        raise ValueError(f"not an IBIS number: {token!r}")
    value = float(m.group(1))
    rest = m.group(2)
    if rest and rest[0] in _SCALE:
        value *= _SCALE[rest[0]]
    return value


# --------------------------------------------------------------------------- data model


@dataclass(frozen=True)
class TypMinMax:
    """A typ / min / max triple; ``None`` where the file says ``NA``."""
    typ: float | None
    min: float | None = None
    max: float | None = None

    def get(self, corner: Corner = "typ") -> float | None:
        """Value at *corner*, falling back to typ when that column is NA."""
        v = getattr(self, corner)
        return self.typ if v is None else v


_NONE3 = TypMinMax(None)


@dataclass(frozen=True, eq=False)
class IVTable:
    """An I-V table: voltage (V) ascending, currents (A, into the pin) per
    corner, NaN where the file says NA."""
    voltage: np.ndarray
    typ: np.ndarray
    min: np.ndarray
    max: np.ndarray

    def current(self, corner: Corner = "typ") -> np.ndarray:
        """Current column at *corner*, with typ filling any NA entries."""
        col = getattr(self, corner)
        return np.where(np.isnan(col), self.typ, col)


@dataclass(frozen=True)
class Ramp:
    """[Ramp]: the 20-80 % swing (V) and time (s) of each edge into R_load."""
    dv_r: TypMinMax
    dt_r: TypMinMax
    dv_f: TypMinMax
    dt_f: TypMinMax
    r_load: float = 50.0


@dataclass(frozen=True, eq=False)
class CurrentTable:
    """A [Composite Current] I-t table: the current (A) through the buffer's
    [Pullup Reference] terminal over time (s) per corner, recorded with the
    V-t table above it (same time axis, same fixture). NaN where the file
    says NA."""
    time: np.ndarray
    typ: np.ndarray
    min: np.ndarray
    max: np.ndarray

    def current(self, corner: Corner = "typ") -> np.ndarray:
        col = getattr(self, corner)
        return np.where(np.isnan(col), self.typ, col)


@dataclass(frozen=True, eq=False)
class Waveform:
    """A [Rising Waveform] / [Falling Waveform]: the buffer's die voltage
    (V) over time (s) per corner, switching into its fixture: ``r_fixture``
    to ``v_fixture`` (per corner), with the optional fixture and DUT
    parasitics. NaN where the file says NA."""
    r_fixture: float
    v_fixture: TypMinMax
    time: np.ndarray
    typ: np.ndarray
    min: np.ndarray
    max: np.ndarray
    c_fixture: float = 0.0
    l_fixture: float = 0.0
    r_dut: float = 0.0
    l_dut: float = 0.0
    c_dut: float = 0.0
    #: the [Composite Current] table that follows this waveform, if any
    composite: CurrentTable | None = None

    def voltage(self, corner: Corner = "typ") -> np.ndarray:
        col = getattr(self, corner)
        return np.where(np.isnan(col), self.typ, col)


@dataclass(frozen=True)
class Rlc:
    """Package parasitics R_pkg / L_pkg / C_pkg (ohm, H, F)."""
    r: TypMinMax = _NONE3
    l: TypMinMax = _NONE3  # noqa: E741 - the spec's own name
    c: TypMinMax = _NONE3


@dataclass(frozen=True)
class Pin:
    """One [Pin] row; per-pin parasitics are None when not given."""
    signal_name: str
    model_name: str
    r_pin: float | None = None
    l_pin: float | None = None
    c_pin: float | None = None


@dataclass(frozen=True)
class DiffPin:
    """One [Diff Pin] row: the inverting pin of a pair, the receiver's
    differential threshold (V) and the driver's skew (s, per corner)."""
    inv_pin: str
    vdiff: float | None
    tdelay: TypMinMax


@dataclass(frozen=True)
class PinMapping:
    """One [Pin Mapping] row: the bus label each of a pin's supply
    references connects to (None for ``NC`` or a column left out)."""
    pulldown_ref: str | None = None
    pullup_ref: str | None = None
    gnd_clamp_ref: str | None = None
    power_clamp_ref: str | None = None
    ext_ref: str | None = None


@dataclass(frozen=True)
class Component:
    name: str
    manufacturer: str
    package: Rlc
    pins: dict[str, Pin]
    #: non-inverting pin -> its pair ([Diff Pin])
    diff_pins: dict[str, DiffPin] = field(default_factory=dict)
    #: (pin, pin_2) -> series model name ([Series Pin Mapping])
    series_pins: dict[tuple[str, str], str] = field(default_factory=dict)
    #: pin -> its supply buses ([Pin Mapping]); empty when the file has none
    pin_mapping: dict[str, PinMapping] = field(default_factory=dict)


@dataclass(frozen=True)
class Model:
    """One [Model]. Pull-up and power-clamp tables are referenced to their
    rail (voltage column ``Vref - Vout``); the others to ground."""
    name: str
    model_type: str
    c_comp: TypMinMax
    voltage_range: TypMinMax
    pullup_ref: TypMinMax | None = None
    pulldown_ref: TypMinMax | None = None
    gnd_clamp_ref: TypMinMax | None = None
    power_clamp_ref: TypMinMax | None = None
    pulldown: IVTable | None = None
    pullup: IVTable | None = None
    gnd_clamp: IVTable | None = None
    power_clamp: IVTable | None = None
    ramp: Ramp | None = None
    polarity: str = "Non-Inverting"
    enable: str | None = None
    vinl: float | None = None
    vinh: float | None = None
    vmeas: float | None = None
    cref: float | None = None
    rref: float | None = None
    vref: float | None = None
    rising: tuple[Waveform, ...] = ()
    falling: tuple[Waveform, ...] = ()
    #: [Model Spec] rows (lower-case names: vinh, vinl, vmeas, ...)
    model_spec: dict[str, TypMinMax] = field(default_factory=dict)
    temperature_range: TypMinMax | None = None
    #: [R Series] of a Series model (ohm)
    r_series: TypMinMax | None = None
    #: the .ami file of an [Algorithmic Model] (IBIS-AMI)
    algorithmic: str | None = None
    #: its Executable lines: (platform, library, .ami)
    executables: tuple[tuple[str, str, str], ...] = ()
    #: [Add Submodel] names (dynamic clamps, bus hold ...), not modelled
    submodels: tuple[str, ...] = ()
    #: [ISSO PU] / [ISSO PD]: the pull-up's / pull-down's current against
    #: the shift of its own reference rail (IBIS 5.0, BIRD98)
    isso_pu: IVTable | None = None
    isso_pd: IVTable | None = None
    #: C_comp split between the rails (IBIS 5.0); None where not given
    c_comp_pullup: TypMinMax | None = None
    c_comp_pulldown: TypMinMax | None = None
    c_comp_power_clamp: TypMinMax | None = None
    c_comp_gnd_clamp: TypMinMax | None = None

    @property
    def power_aware(self) -> bool:
        """Whether the model carries any [Composite Current] or ISSO table."""
        return (self.isso_pu is not None or self.isso_pd is not None
                or any(w.composite is not None for w in (*self.rising, *self.falling)))

    def threshold(self, name: str, corner: Corner = "typ") -> float | None:
        """Vinh / Vinl / Vmeas ... at *corner*: [Model Spec] when it gives
        one, else the [Model] value."""
        spec = self.model_spec.get(name.lower())
        if spec is not None and spec.get(corner) is not None:
            return spec.get(corner)
        return getattr(self, name.lower(), None)

    def high_rail(self, corner: Corner = "typ") -> float:
        """Pull-up rail voltage (V) at *corner*."""
        for tmm in (self.pullup_ref, self.voltage_range):
            v = None if tmm is None else tmm.get(corner)
            if v is not None:
                return v
        raise ValueError(f"IBIS model {self.name!r} has no [Voltage Range]")

    def low_rail(self, corner: Corner = "typ") -> float:
        """Pull-down rail voltage (V) at *corner* (0 unless referenced)."""
        if self.pulldown_ref is not None:
            v = self.pulldown_ref.get(corner)
            if v is not None:
                return v
        return 0.0


@dataclass(frozen=True)
class IbisFile:
    version: str
    file_name: str
    components: dict[str, Component]
    models: dict[str, Model]
    #: selector name -> [(model name, description), ...]; the first is the default
    model_selectors: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


# --------------------------------------------------------------------------- parsing


@dataclass
class _Section:
    keyword: str
    args: str
    lines: list[str]


def _norm(keyword: str) -> str:
    return " ".join(keyword.replace("_", " ").lower().split())


def _split_sections(text: str) -> list[_Section]:
    """Text -> keyword sections with comments and blank lines removed."""
    comment = "|"
    sections: list[_Section] = []
    current: _Section | None = None
    for raw in text.splitlines():
        m = _KEYWORD.match(raw)
        if m and _norm(m.group(1)) == "comment char":
            arg = m.group(2).split()
            if arg and arg[0][1:].lower() == "_char":
                comment = arg[0][0]
            continue
        line = raw.split(comment, 1)[0].strip()
        if not line:
            continue
        m = _KEYWORD.match(line)
        if m:
            current = _Section(_norm(m.group(1)), m.group(2).strip(), [])
            sections.append(current)
            if current.keyword == "end":
                break
        elif current is not None:
            current.lines.append(line)
    return sections


def _triple(tokens: list[str]) -> TypMinMax:
    vals = [parse_number(t) for t in tokens[:3]]
    vals += [None] * (3 - len(vals))
    return TypMinMax(vals[0], vals[1], vals[2])


def _section_triple(sec: _Section) -> TypMinMax:
    tokens = sec.args.split() or (sec.lines[0].split() if sec.lines else [])
    return _triple(tokens)


def _iv_table(lines: list[str]) -> IVTable | None:
    rows: list[tuple[float, float, float, float]] = []
    for line in lines:
        tok = line.split()
        if len(tok) < 2:
            continue
        try:
            vals = [parse_number(t) for t in tok[:4]]
        except ValueError:
            continue
        vals += [None] * (4 - len(vals))
        if vals[0] is None or vals[1] is None:
            continue
        f = [math.nan if v is None else v for v in vals]
        rows.append((f[0], f[1], f[2], f[3]))
    if not rows:
        return None
    a = np.array(sorted(rows), dtype=float)
    return IVTable(a[:, 0], a[:, 1], a[:, 2], a[:, 3])


def _ratio(token: str) -> tuple[float | None, float | None]:
    if "/" not in token:
        return None, None
    dv, dt = token.split("/", 1)
    return parse_number(dv), parse_number(dt)


def _ramp(lines: list[str]) -> Ramp:
    edges: dict[str, tuple[TypMinMax, TypMinMax]] = {}
    r_load = 50.0
    for line in lines:
        tok = line.replace("=", " ").split()
        key = tok[0].lower()
        if key == "r_load" and len(tok) > 1:
            r_load = parse_number(tok[1]) or r_load
        elif key in ("dv/dt_r", "dv/dt_f"):
            pairs = [_ratio(t) for t in tok[1:4]]
            pairs += [(None, None)] * (3 - len(pairs))
            edges[key[-1]] = (TypMinMax(*(p[0] for p in pairs)),
                              TypMinMax(*(p[1] for p in pairs)))
    rise = edges.get("r", (_NONE3, _NONE3))
    fall = edges.get("f", (_NONE3, _NONE3))
    return Ramp(rise[0], rise[1], fall[0], fall[1], r_load)


def _safe_triple(tokens: list[str]) -> TypMinMax:
    try:
        return _triple(tokens)
    except ValueError:
        return _NONE3


def _waveform(lines: list[str]) -> Waveform | None:
    """A [Rising Waveform] / [Falling Waveform] section: fixture lines
    (``R_fixture = 50``) then ``time V(typ) V(min) V(max)`` rows."""
    fixture: dict[str, float | None] = {}
    rows: list[tuple[float, float, float, float]] = []
    for line in lines:
        if "=" in line:
            key, _, val = line.partition("=")
            try:
                fixture[key.strip().lower()] = parse_number(val.split()[0]) if val.split() else None
            except ValueError:
                pass
            continue
        tok = line.split()
        try:
            vals = [parse_number(t) for t in tok[:4]]
        except ValueError:
            continue
        vals += [None] * (4 - len(vals))
        if vals[0] is None or vals[1] is None:
            continue
        f = [math.nan if v is None else v for v in vals]
        rows.append((f[0], f[1], f[2], f[3]))
    if len(rows) < 2 or fixture.get("r_fixture") is None:
        return None
    a = np.array(sorted(rows), dtype=float)
    vfix = fixture.get("v_fixture")

    def fx(key: str) -> float:
        v = fixture.get(key)
        return 0.0 if v is None else v
    return Waveform(
        r_fixture=fixture["r_fixture"] or 50.0,
        v_fixture=TypMinMax(vfix, fixture.get("v_fixture_min"), fixture.get("v_fixture_max")),
        time=a[:, 0], typ=a[:, 1], min=a[:, 2], max=a[:, 3],
        c_fixture=fx("c_fixture"), l_fixture=fx("l_fixture"), r_dut=fx("r_dut"),
        l_dut=fx("l_dut"), c_dut=fx("c_dut"))


def _current_table(lines: list[str]) -> CurrentTable | None:
    """A [Composite Current] section: ``time I(typ) I(min) I(max)`` rows."""
    rows: list[tuple[float, float, float, float]] = []
    for line in lines:
        tok = line.split()
        try:
            vals = [parse_number(t) for t in tok[:4]]
        except ValueError:
            continue
        vals += [None] * (4 - len(vals))
        if vals[0] is None or vals[1] is None:
            continue
        f = [math.nan if v is None else v for v in vals]
        rows.append((f[0], f[1], f[2], f[3]))
    if len(rows) < 2:
        return None
    a = np.array(sorted(rows), dtype=float)
    return CurrentTable(a[:, 0], a[:, 1], a[:, 2], a[:, 3])


def _model(name: str, sections: list[_Section]) -> Model:
    refs: dict[str, TypMinMax] = {}
    tables: dict[str, IVTable | None] = {}
    ramp: Ramp | None = None
    params: dict[str, list[str]] = {}
    spec: dict[str, list[str]] = {}
    rising: list[Waveform] = []
    falling: list[Waveform] = []
    temperature: TypMinMax | None = None
    r_series: TypMinMax | None = None
    algorithmic: str | None = None
    executables: list[tuple[str, str, str]] = []
    submodels: list[str] = []
    last_wave: list[Waveform] | None = None
    for sec in sections:
        k = sec.keyword
        if k == "model":
            for line in sec.lines:
                tok = line.replace("=", " ").split()
                params[tok[0].lower()] = tok[1:]
        elif k == "model spec":
            for line in sec.lines:
                tok = line.split()
                spec[tok[0].lower()] = tok[1:]
        elif k in ("voltage range", "pullup reference", "pulldown reference",
                   "gnd clamp reference", "power clamp reference"):
            refs[k.replace(" ", "_").replace("reference", "ref")] = _section_triple(sec)
        elif k in ("pulldown", "pullup", "gnd clamp", "power clamp", "isso pu", "isso pd"):
            tables[k.replace(" ", "_")] = _iv_table(sec.lines)
        elif k == "ramp":
            ramp = _ramp(sec.lines)
        elif k in ("rising waveform", "falling waveform"):
            wf = _waveform(sec.lines)
            last_wave = None
            if wf is not None:
                last_wave = rising if k.startswith("rising") else falling
                last_wave.append(wf)
        elif k == "composite current":
            # It belongs to the V-t table right above it (IBIS 5.0, BIRD95).
            table = _current_table(sec.lines)
            if table is not None and last_wave:
                last_wave[-1] = replace(last_wave[-1], composite=table)
            last_wave = None
        elif k == "temperature range":
            temperature = _safe_triple(sec.args.split() or
                                       (sec.lines[0].split() if sec.lines else []))
        elif k == "r series":
            r_series = _safe_triple(sec.args.split() or
                                    (sec.lines[0].split() if sec.lines else []))
        elif k == "algorithmic model":
            for line in sec.lines:
                tok = line.split()
                if tok and tok[0].lower() == "executable" and len(tok) >= 4:
                    executables.append((tok[1], tok[2], tok[3]))
                    algorithmic = algorithmic or tok[3]
        elif k == "add submodel":
            submodels += [line.split()[0] for line in sec.lines if line.split()]

    def scalar(key: str) -> float | None:
        if key in params and params[key]:
            return parse_number(params[key][0])
        if key in spec and spec[key]:
            return parse_number(spec[key][0])
        return None

    c_comp = _triple(params["c_comp"]) if "c_comp" in params else None
    if c_comp is None:
        # IBIS 5+: C_comp may be split between the rails; the total is what loads the pin.
        parts = [_triple(params[p]) for p in ("c_comp_pullup", "c_comp_pulldown",
                                              "c_comp_power_clamp", "c_comp_gnd_clamp")
                 if p in params]
        if parts:
            c_comp = TypMinMax(*(
                sum(p.get(c) or 0.0 for p in parts) for c in ("typ", "min", "max")))
    model_type = params.get("model_type", ["Input"])

    def part(key: str) -> TypMinMax | None:
        return _safe_triple(params[key]) if key in params else None
    return Model(
        name=name,
        model_type=model_type[0] if model_type else "Input",
        c_comp=c_comp or _NONE3,
        voltage_range=refs.get("voltage_range", _NONE3),
        pullup_ref=refs.get("pullup_ref"),
        pulldown_ref=refs.get("pulldown_ref"),
        gnd_clamp_ref=refs.get("gnd_clamp_ref"),
        power_clamp_ref=refs.get("power_clamp_ref"),
        pulldown=tables.get("pulldown"),
        pullup=tables.get("pullup"),
        gnd_clamp=tables.get("gnd_clamp"),
        power_clamp=tables.get("power_clamp"),
        ramp=ramp,
        polarity=(params.get("polarity") or ["Non-Inverting"])[0],
        enable=(params.get("enable") or [None])[0],
        vinl=scalar("vinl"), vinh=scalar("vinh"), vmeas=scalar("vmeas"),
        cref=scalar("cref"), rref=scalar("rref"), vref=scalar("vref"),
        rising=tuple(rising), falling=tuple(falling),
        model_spec={key: _safe_triple(tok) for key, tok in spec.items() if tok},
        temperature_range=temperature, r_series=r_series, algorithmic=algorithmic,
        executables=tuple(executables),
        submodels=tuple(submodels),
        isso_pu=tables.get("isso_pu"), isso_pd=tables.get("isso_pd"),
        c_comp_pullup=part("c_comp_pullup"), c_comp_pulldown=part("c_comp_pulldown"),
        c_comp_power_clamp=part("c_comp_power_clamp"),
        c_comp_gnd_clamp=part("c_comp_gnd_clamp"),
    )


def _component(name: str, sections: list[_Section]) -> Component:
    manufacturer = ""
    package = Rlc()
    pins: dict[str, Pin] = {}
    diff_pins: dict[str, DiffPin] = {}
    series_pins: dict[tuple[str, str], str] = {}
    pin_mapping: dict[str, PinMapping] = {}
    for sec in sections:
        if sec.keyword == "pin mapping":
            # Columns: pin, pulldown_ref, pullup_ref and optionally
            # gnd_clamp_ref, power_clamp_ref, ext_ref; NC is no connection.
            for line in sec.lines:
                tok = line.split()
                if len(tok) < 3:
                    continue
                refs = [None if t.upper() == "NC" else t for t in tok[1:6]]
                refs += [None] * (5 - len(refs))
                pin_mapping[tok[0]] = PinMapping(*refs)
        elif sec.keyword == "manufacturer":
            manufacturer = sec.args or (sec.lines[0] if sec.lines else "")
        elif sec.keyword == "package":
            vals: dict[str, TypMinMax] = {}
            for line in sec.lines:
                tok = line.split()
                vals[tok[0].lower()] = _triple(tok[1:])
            package = Rlc(vals.get("r_pkg", _NONE3), vals.get("l_pkg", _NONE3),
                          vals.get("c_pkg", _NONE3))
        elif sec.keyword == "pin":
            for line in sec.lines:
                tok = line.split()
                if len(tok) < 3:
                    continue
                try:
                    rlc = [parse_number(t) for t in tok[3:6]] + [None] * 3
                except ValueError:
                    rlc = [None] * 3
                pins[tok[0]] = Pin(tok[1], tok[2], rlc[0], rlc[1], rlc[2])
        elif sec.keyword == "diff pin":
            for line in sec.lines:
                tok = line.split()
                if len(tok) < 2 or tok[0].lower() == "inv_pin":
                    continue
                try:
                    vdiff = parse_number(tok[2]) if len(tok) > 2 else None
                except ValueError:
                    continue
                diff_pins[tok[0]] = DiffPin(tok[1], vdiff, _safe_triple(tok[3:6]))
        elif sec.keyword == "series pin mapping":
            for line in sec.lines:
                tok = line.split()
                if len(tok) >= 3 and tok[0].lower() != "pin_2":
                    series_pins[(tok[0], tok[1])] = tok[2]
    return Component(name, manufacturer, package, pins, diff_pins, series_pins, pin_mapping)


#: Keywords that open a scope whose contents belong to neither a component
#: nor a model (sub-models carry their own [Pulldown] etc.).
_SKIP_SCOPES = frozenset({"submodel", "define package model", "end package model",
                          "external circuit", "begin board description",
                          "end board description", "test data", "test load"})


def parse_ibis(text: str, file_name: str = "") -> IbisFile:
    """Parse IBIS text into an :class:`IbisFile`."""
    version = ""
    declared_name = ""
    scopes: list[tuple[str, str, list[_Section]]] = []  # (kind, name, sections)
    selectors: dict[str, list[tuple[str, str]]] = {}
    for sec in _split_sections(text):
        k = sec.keyword
        if k == "ibis ver":
            version = sec.args
        elif k == "file name":
            declared_name = sec.args
        elif k in ("component", "model"):
            scopes.append((k, sec.args.split()[0] if sec.args else "", [sec]))
        elif k == "model selector":
            entries = []
            for line in sec.lines:
                tok = line.split(None, 1)
                entries.append((tok[0], tok[1] if len(tok) > 1 else ""))
            selectors[sec.args.split()[0] if sec.args else ""] = entries
            scopes.append(("skip", "", []))
        elif k in _SKIP_SCOPES:
            scopes.append(("skip", "", []))
        elif scopes:
            scopes[-1][2].append(sec)
    components: dict[str, Component] = {}
    models: dict[str, Model] = {}
    for kind, name, secs in scopes:
        if kind == "component":
            components[name] = _component(name, secs)
        elif kind == "model":
            models[name] = _model(name, secs)
    return IbisFile(version, declared_name or file_name, components, models, selectors)


_cache: dict[Path, tuple[int, int, IbisFile]] = {}


def load_ibis(path: str | Path) -> IbisFile:
    """Read and parse an .ibs file, cached on (path, mtime, size)."""
    p = Path(path).resolve()
    st = p.stat()
    hit = _cache.get(p)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    ibis = parse_ibis(p.read_text(encoding="latin-1"), p.name)
    _cache[p] = (st.st_mtime_ns, st.st_size, ibis)
    return ibis


# --------------------------------------------------------------------------- lookups


def _get_component(ibis: IbisFile, component_name: str) -> Component:
    if component_name in ibis.components:
        return ibis.components[component_name]
    for name, comp in ibis.components.items():
        if name.lower() == component_name.lower():
            return comp
    raise KeyError(f"no component {component_name!r} in {ibis.file_name or 'IBIS file'}")


def model_choices(ibis: IbisFile, component_name: str, pin_name: str) -> list[tuple[str, str]]:
    """``(model, description)`` of every model the file offers for a pin, its
    default first: the pin's [Model Selector] entries, or its one model.
    Empty for a pin that has none (POWER, GND, NC) or is not in the file."""
    pin = _get_component(ibis, component_name).pins.get(pin_name)
    if pin is None or pin.model_name.upper() in ("POWER", "GND", "NC"):
        return []
    return [(name, text) for name, text in
            ibis.model_selectors.get(pin.model_name) or [(pin.model_name, "")]
            if name in ibis.models]


def pin_using(ibis: IbisFile, component: Component, model_name: str) -> Pin | None:
    """The component's first pin that uses a model, directly or through a
    [Model Selector]."""
    return next((p for p in component.pins.values() if p.model_name == model_name or any(
        name == model_name for name, _text in ibis.model_selectors.get(p.model_name, ()))), None)


def find_model_for_pin(ibis: IbisFile, component_name: str, pin_name: str,
                       choice: str = "") -> Model | None:
    """The model behind a pin; None for POWER / GND / NC pins. A [Model
    Selector] gives *choice* where it lists it, else its default (first)
    entry. A pin the file offers no model (:func:`model_choices`) can have
    any model of the file as its *choice*."""
    comp = _get_component(ibis, component_name)
    if choice in ibis.models and not model_choices(ibis, comp.name, pin_name):
        return ibis.models[choice]
    pin = comp.pins.get(pin_name)
    if pin is None:
        raise KeyError(f"no pin {pin_name!r} on component {comp.name!r}")
    name = pin.model_name
    if name.upper() in ("POWER", "GND", "NC"):
        return None
    if name in ibis.model_selectors and ibis.model_selectors[name]:
        offered = [entry[0] for entry in ibis.model_selectors[name]]
        name = choice if choice in offered else offered[0]
    if name not in ibis.models:
        raise KeyError(f"pin {pin_name!r} uses model {name!r}, which the file doesn't define")
    return ibis.models[name]


def pin_parasitics(component: Component, pin: str | Pin,
                   corner: Corner = "typ") -> tuple[float, float, float]:
    """(R, L, C) of a pin's package path: per-pin values where given, else
    the [Package] value at *corner* (0 when neither exists)."""
    p = component.pins[pin] if isinstance(pin, str) else pin
    pkg = component.package
    out = []
    for own, tmm in ((p.r_pin, pkg.r), (p.l_pin, pkg.l), (p.c_pin, pkg.c)):
        v = own if own is not None else tmm.get(corner)
        out.append(0.0 if v is None else v)
    return out[0], out[1], out[2]


# --------------------------------------------------------------------------- linearisation


@dataclass(frozen=True)
class LinearDriver:
    """A driver as a step source behind a resistance and C_comp. A resistance
    is None when that side doesn't exist (open-drain, open-source)."""
    v_high: float
    v_low: float
    r_pullup: float | None
    r_pulldown: float | None
    r_out: float
    t_rise_s: float | None
    t_fall_s: float | None
    c_comp: float


@dataclass(frozen=True)
class LinearReceiver:
    """A receiver as C_comp, plus clamp resistances where the clamps' on
    region is close to linear (the clamp conducts beyond ``v_clamp_*``)."""
    c_comp: float
    r_clamp_lo: float | None = None
    r_clamp_hi: float | None = None
    v_clamp_lo: float | None = None
    v_clamp_hi: float | None = None
    vinl: float | None = None
    vinh: float | None = None


def _small_signal_r(table: IVTable, corner: Corner, v_span: float) -> float | None:
    """Resistance |dV/dI| over table voltages 0..v_span, by a least-squares
    line through the (0, I(0)) point."""
    v, i = table.voltage, table.current(corner)
    ok = ~np.isnan(i)
    v, i = v[ok], i[ok]
    if v.size < 2 or v[0] > 0.0 or v[-1] <= 0.0:
        return None
    hi = min(v_span, float(v[-1]))
    vs = np.linspace(0.0, hi, 21)[1:]
    di = np.interp(vs, v, i) - np.interp(0.0, v, i)
    g = float(np.dot(vs, di) / np.dot(vs, vs))
    return None if g == 0.0 else abs(1.0 / g)


def _clamp_fit(table: IVTable | None, corner: Corner, vcc: float,
               on_current: float = 1e-3) -> tuple[float | None, float | None]:
    """(R, knee) of a clamp's conducting region (table V < 0), or (None, None)
    when it doesn't conduct or isn't close to a straight line there."""
    if table is None:
        return None, None
    v, i = table.voltage, table.current(corner)
    on = (v < 0.0) & (v >= -vcc) & (np.abs(i) > on_current) & ~np.isnan(i)
    if np.count_nonzero(on) < 3:
        return None, None
    b, a = np.polyfit(v[on], i[on], 1)
    fit = a + b * v[on]
    ss_res = float(np.sum((i[on] - fit) ** 2))
    ss_tot = float(np.sum((i[on] - i[on].mean()) ** 2))
    if b == 0.0 or ss_tot == 0.0 or 1.0 - ss_res / ss_tot < 0.98:
        return None, None
    return abs(1.0 / b), float(-a / b)


def driver_model(model: Model, corner: Corner = "typ") -> LinearDriver:
    """Linearise a driving model at *corner*. Raises ValueError for a model
    that can't drive (input-only, or no pull-up / pull-down tables)."""
    if model.model_type.lower() in _RECEIVE_ONLY or (
            model.pulldown is None and model.pullup is None):
        raise ValueError(f"IBIS model {model.name!r} ({model.model_type}) has no "
                         "[Pulldown] or [Pullup] table, so it can't be used as a driver")
    v_high, v_low = model.high_rail(corner), model.low_rail(corner)
    span = 0.3 * (v_high - v_low)
    r_pd = _small_signal_r(model.pulldown, corner, span) if model.pulldown else None
    r_pu = _small_signal_r(model.pullup, corner, span) if model.pullup else None
    rs = [r for r in (r_pd, r_pu) if r is not None]
    if not rs:
        raise ValueError(f"IBIS model {model.name!r}: pull-up / pull-down tables "
                         "don't span 0 V, so no output resistance can be taken")
    t_rise = t_fall = None
    if model.ramp is not None:
        # [Ramp] dt is the 20-80 % time; a linear edge covers 10-90 % in 0.8/0.6 of it.
        dt_r, dt_f = model.ramp.dt_r.get(corner), model.ramp.dt_f.get(corner)
        t_rise = None if dt_r is None else dt_r / 0.6 * 0.8
        t_fall = None if dt_f is None else dt_f / 0.6 * 0.8
    return LinearDriver(v_high, v_low, r_pu, r_pd, float(np.mean(rs)), t_rise, t_fall,
                        model.c_comp.get(corner) or 0.0)


def receiver_model(model: Model, corner: Corner = "typ") -> LinearReceiver:
    """Linearise a model as a receiver (any model type) at *corner*."""
    try:
        vcc = model.high_rail(corner) - model.low_rail(corner)
    except ValueError:
        vcc = 5.0
    r_lo, knee_lo = _clamp_fit(model.gnd_clamp, corner, vcc)
    r_hi, knee_hi = _clamp_fit(model.power_clamp, corner, vcc)
    v_hi = None
    if knee_hi is not None:
        # Power-clamp voltages are Vref - Vout: convert the knee to a pin voltage.
        ref = model.power_clamp_ref or model.pullup_ref or model.voltage_range
        ref_v = ref.get(corner)
        v_hi = None if ref_v is None else ref_v - knee_hi
    v_lo = None
    if knee_lo is not None:
        gnd = model.gnd_clamp_ref.get(corner) if model.gnd_clamp_ref else 0.0
        v_lo = knee_lo + (gnd or 0.0)
    return LinearReceiver(model.c_comp.get(corner) or 0.0, r_lo, r_hi, v_lo, v_hi,
                          model.vinl, model.vinh)
