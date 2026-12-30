"""I2C buses: which nets, parts and pull-ups make one.

:func:`recognise` finds the buses of a board from its net names: a clock
(SCL, SMBCLK, PMBUS_CLK) and a data net (SDA, SMBDAT, PMBUS_DATA) whose names
are otherwise the same. Each line is a whole extended net (:mod:`fysa.xnets`),
so a series resistor or a 0 ohm link does not end the bus. What was found is a
guess from names; the project file's ``i2c`` section corrects it
(:class:`I2cSetup`).

Each device pin on a line gets a leakage current, a capacitance and a sink
current, each from the first of these that has it:

1. the project (typed in by the user);
2. the part's datasheet figures (``data/i2c_devices.json``, matched on the
   part number);
3. for the capacitance, the part's simulation model (a pin override or IBIS);
4. the I2C limit every device has to meet (UM10204 Table 10: 10 uA, 10 pF,
   3 mA at 0.4 V, or 2 mA at 0.2 VDD on a supply of 2 V or less).

A figure from step 4 is marked as assumed. A connector gets no load of its
own: what is plugged in is not on this board, so it is the bus's ``extra_pf``.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from fysa.sim.models import ModelSet, part_kind

SCL, SDA = "scl", "sda"
LINES = (SCL, SDA)

#: UM10204 Table 10, every mode.
SPEC_LEAK_A = 10e-6
SPEC_C_F = 10e-12

USER, DATASHEET, MODEL, ASSUMED = "user", "datasheet", "model", "assumed"

_BEFORE = r"(?:(?<![A-Z])|(?<=I2C)|(?<=IIC)|(?<=SMB)|(?<=PMB)|(?<=TWI)|(?<=DDC))"
_NAMES = (
    (SCL, re.compile(_BEFORE + r"SCL(?![A-Z])")),
    (SDA, re.compile(_BEFORE + r"SDA(?![A-Z])")),
    (SCL, re.compile(r"(?<=SMB|PMB)_?(?:CLK|SCK)(?![A-Z])|(?<=MBUS)_?(?:CLK|SCK)(?![A-Z])")),
    (SDA, re.compile(r"(?<=SMB|PMB)_?DATA?(?![A-Z])|(?<=MBUS)_?DATA?(?![A-Z])")),
)
_MARK = "\0"


def line_of_name(net: str) -> tuple[str, str] | None:
    """``(scl or sda, the name with that word taken out)`` of a net name;
    ``None`` when it names neither."""
    up = net.upper()
    for line, rx in _NAMES:
        found = list(rx.finditer(up))
        if found:
            m = found[-1]
            return line, up[:m.start()] + _MARK + up[m.end():]
    return None


def _label(stem: str) -> str:
    s = stem.rsplit("/", 1)[-1]
    bare = re.sub(r"[^A-Z0-9]+", "_", s.replace(_MARK, "_")).strip("_")
    if re.search(r"[A-Z]", bare):
        return bare
    return f"I2C{bare}"


# --- the user's corrections -------------------------------------------------------

#: Keys of a bus and of a device in the project file, all numbers in SI units.
BUS_KEYS = ("vdd_v", "pullup_ohm", "extra_f")
DEVICE_KEYS = ("leak_a", "c_f", "iol_a", "fmax_hz")


def _numbers(d: Any, keys: tuple[str, ...]) -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(d, dict):
        for k in keys:
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e12:
                out[k] = float(v)
    return out


@dataclass
class I2cSetup:
    """The project file's ``i2c`` section."""
    #: Buses named by hand: name -> (SCL net, SDA net).
    named: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: Bus name -> supply, pull-up (each line, in place of the board's own) and
    #: off-board capacitance.
    buses: dict[str, dict[str, float]] = field(default_factory=dict)
    #: Designator -> its pins' figures.
    devices: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def of(cls, project) -> I2cSetup:
        d = project.i2c if project is not None and isinstance(project.i2c, dict) else {}
        named = {}
        for k, v in (d.get("named") or {}).items():
            if isinstance(v, (list, tuple)) and len(v) == 2:
                named[str(k)] = (str(v[0]), str(v[1]))
        out = cls(named=named)
        for name, keys, into in (("buses", BUS_KEYS, out.buses),
                                 ("devices", DEVICE_KEYS, out.devices)):
            for k, v in (d.get(name) or {}).items():
                clean = _numbers(v, keys)
                if clean:
                    into[str(k)] = clean
        return out

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.named:
            out["named"] = {k: list(v) for k, v in self.named.items()}
        if any(self.buses.values()):
            out["buses"] = {k: dict(v) for k, v in self.buses.items() if v}
        if any(self.devices.values()):
            out["devices"] = {k: dict(v) for k, v in self.devices.items() if v}
        return out

    def set_value(self, table: str, name: str, key: str, value: float | None) -> None:
        """Set one number of a bus or device; ``None`` goes back to FYSA's own."""
        t = self.buses if table == "buses" else self.devices
        row = t.setdefault(name, {})
        if value is None:
            row.pop(key, None)
        else:
            row[key] = float(value)
        if not row:
            t.pop(name)


# --- buses --------------------------------------------------------------------------

@dataclass(frozen=True)
class I2cBus:
    name: str
    scl: Any                       # ExtendedNet
    sda: Any
    #: What is wrong with the wiring itself (a clock joined to a data net).
    faults: tuple[str, ...] = ()

    def line(self, which: str):
        return self.scl if which == SCL else self.sda


def _crossed(xnet, want: str) -> list[str]:
    return [n for n in xnet.nets if (r := line_of_name(n)) is not None and r[0] != want]


def recognise(board, setup: I2cSetup, xnets) -> list[I2cBus]:
    """The board's I2C buses, named ones first. A pair of nets with no active
    part or connector on either is left out."""
    of = {n: x for x in xnets.xnets for n in x.nets}
    lines: dict[str, dict[str, Any]] = {}
    for n, x in of.items():
        found = line_of_name(n)
        if found is not None:
            lines.setdefault(found[1], {}).setdefault(found[0], x)
    pins: dict[str, int] = {}
    for c in board.components:
        if c.fitted and part_kind(c.designator) in ("active", "connector"):
            for p in c.pins:
                if p.net:
                    pins[p.net] = pins.get(p.net, 0) + 1

    out: list[I2cBus] = []
    taken: set[frozenset[str]] = set()
    names: set[str] = set()

    def add(name: str, scl, sda) -> None:
        key = frozenset((scl.name, sda.name))
        if key in taken:
            return
        taken.add(key)
        base, k = name, 2
        while name in names:
            name, k = f"{base}#{k}", k + 1
        names.add(name)
        faults = []
        if scl is sda:
            faults.append(f"SCL and SDA are the same signal: {', '.join(scl.nets)}.")
        else:
            for x, want in ((scl, SCL), (sda, SDA)):
                wrong = _crossed(x, want)
                right = [n for n in x.nets if n not in wrong and line_of_name(n)]
                if wrong and right:
                    parts = ", ".join(lk.designator for lk in x.links)
                    faults.append(f"{', '.join(wrong)} is joined to {', '.join(right)}"
                                  + (f" (through {parts})" if parts else "") + ".")
        out.append(I2cBus(name, scl, sda, tuple(faults)))

    for name, (a, b) in setup.named.items():
        if a in of and b in of:
            add(name, of[a], of[b])

    def rank(stem: str) -> tuple:
        x = lines[stem]
        n = sum(pins.get(net, 0) for line in x.values() for net in line.nets)
        bus_word = re.search(r"I2C|IIC|SMB|PMB|MBUS|TWI", stem) is not None
        return (not bus_word, -n, len(stem), stem)
    for stem in sorted((s for s, v in lines.items() if len(v) == 2), key=rank):
        scl, sda = lines[stem][SCL], lines[stem][SDA]
        if any(pins.get(n) for n in (*scl.nets, *sda.nets)):
            add(_label(stem), scl, sda)
    return sorted(out, key=lambda b: (b.name not in setup.named, b.name))


# --- device figures ----------------------------------------------------------------

@lru_cache(maxsize=1)
def library() -> tuple[dict[str, Any], ...]:
    path = Path(__file__).resolve().parent / "data" / "i2c_devices.json"
    return tuple(json.loads(path.read_text(encoding="utf-8"))["parts"])


def _part_texts(comp) -> list[str]:
    """The part's value, then its other part-number fields."""
    out = [comp.value_text]
    for k, v in comp.parameters.items():
        key = re.sub(r"[^a-z]", "", str(k).lower())
        if any(w in key for w in ("partnumber", "mpn", "partname", "designitemid",
                                  "manufacturerpart", "comment", "devicetype")):
            out.append(str(v))
    return [t.strip() for t in out if t and t.strip()]


def library_part(comp) -> dict[str, Any] | None:
    for text in _part_texts(comp):
        for part in library():
            if re.match(part["match"], text, re.IGNORECASE):
                return part
    return None


@dataclass(frozen=True)
class Figure:
    """One number and where it came from."""
    value: float
    basis: str                   # user / datasheet / model / assumed
    note: str = ""               # "max", "typ", the model's name

    @property
    def text(self) -> str:
        return f"{self.basis}, {self.note}" if self.note else self.basis


@dataclass(frozen=True)
class BusDevice:
    """One part on one line of a bus."""
    designator: str
    pins: tuple[str, ...]
    net: str
    value_text: str
    role: str                    # device, controller, buffer, switch, connector, clamp
    leak: Figure                 # all its pins on the line together
    c: Figure
    #: Sink current at ``vol_v``; None: cannot pull the line LOW.
    iol: Figure | None
    vol_v: float
    #: The LOW level is ``vol_v`` whatever the current (a buffer's offset side).
    offset: bool
    fmplus_a: float | None
    fmax_hz: float | None
    source: str = ""
    note: str = ""

    @property
    def assumed(self) -> bool:
        return self.role != "connector" and ASSUMED in (self.leak.basis, self.c.basis)


def spec_sink(vdd: float) -> tuple[float, float]:
    """``(VOL, sink current)`` every Standard- and Fast-mode device meets."""
    return (0.4, 3e-3) if vdd > 2.0 else (0.2 * vdd, 2e-3)


def _model_c(models: ModelSet, designator: str, pin: str) -> Figure | None:
    ov = models.pins.get(f"{designator}.{pin}")
    if isinstance(ov, dict) and isinstance(ov.get("c"), (int, float)):
        return Figure(float(ov["c"]), MODEL, "pin model")
    found, src = models._ibis_model(designator, pin)
    if found is None or found[0] is None:
        return None
    c = found[0].c_comp.get("typ")
    if c is None:
        return None
    pkg = found[1][2] if found[1] and len(found[1]) > 2 and found[1][2] else 0.0
    return Figure(float(c) + float(pkg), MODEL, src)


def bus_devices(board, xnet, line: str, vdd: float, setup: I2cSetup, models: ModelSet
                ) -> list[BusDevice]:
    """The parts on one line of a bus with their figures."""
    out = []
    nets = set(xnet.nets)
    for comp in board.components:
        kind = part_kind(comp.designator)
        if not comp.fitted or kind not in ("active", "connector"):
            continue
        by_net: dict[str, list[str]] = {}
        for p in comp.pins:
            if p.net in nets:
                by_net.setdefault(p.net, []).append(p.designator)
        for net, pins in by_net.items():
            out.append(_device(comp, tuple(pins), net, kind, line, vdd, setup, models))
    return sorted(out, key=lambda d: (d.role == "connector", d.designator, d.net))


def _device(comp, pins, net, kind, line, vdd, setup, models) -> BusDevice:
    own: Mapping[str, float] = setup.devices.get(comp.designator, {})
    part: dict[str, Any] = library_part(comp) or {}
    port: dict[str, Any] = next((q for q in part.get("ports", ()) if set(pins) & set(q["pins"])),
                                {})
    data: dict[str, Any] = {**part, **port}
    n = len(pins)
    if kind == "connector":
        role = "connector"
    elif comp.prefix in ("D", "TVS", "ESD", "Z", "ZD"):
        role = "clamp"
    else:
        role = part.get("role", "device")

    def figure(key: str, sheet: float | None, note: str, spec: float) -> Figure:
        if key in own:
            return Figure(own[key], USER)
        if sheet is not None:
            return Figure(sheet * n, DATASHEET, note)
        if role == "connector":
            return Figure(0.0, ASSUMED, "off-board load not known")
        if key == "c_f" and (m := [f for p in pins if (f := _model_c(models, comp.designator, p))
                                   is not None]):
            return Figure(sum(f.value for f in m), MODEL, m[0].note)
        return Figure(spec * n, ASSUMED, "I2C limit")

    c = data.get("c_pf")
    c = c.get(line) if isinstance(c, dict) else c
    leak = data.get("leak_ua")
    vol, amps = spec_sink(vdd)
    iol = Figure(amps, ASSUMED, "I2C minimum")
    if data.get("iol_ma") is not None and vdd > 2.0:
        vol, iol = float(data["vol_v"]), Figure(data["iol_ma"] * 1e-3, DATASHEET)
    elif data.get("offset"):
        vol, iol = float(data["vol_v"]), Figure(data["iol_ma"] * 1e-3, DATASHEET)
    if "iol_a" in own and own["iol_a"] > 0:
        iol = Figure(own["iol_a"], USER)
    plus = data.get("fmplus_ma")
    fmax = own.get("fmax_hz") or (data["fmax_khz"] * 1e3 if "fmax_khz" in data else None)
    return BusDevice(
        designator=comp.designator, pins=pins, net=net, value_text=comp.value_text, role=role,
        leak=figure("leak_a", None if leak is None else leak * 1e-6, "max", SPEC_LEAK_A),
        c=figure("c_f", None if c is None else c * 1e-12, data.get("c_basis", ""), SPEC_C_F),
        iol=None if role in ("connector", "clamp") else iol, vol_v=vol,
        offset=bool(data.get("offset")),
        fmplus_a=plus * 1e-3 if plus is not None and vdd >= 2.7 and "iol_a" not in own else None,
        fmax_hz=fmax, source=data.get("source", ""),
        note=" ".join(x for x in (f"{port['name']}." if port else "", data.get("note", "")) if x))
