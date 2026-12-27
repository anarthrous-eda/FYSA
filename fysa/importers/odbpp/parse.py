"""Readers for the text files of an ODB++ job.

Section names in the comments are those of the ODB++ Design Format
Specification, Release 8.1 Update 4 (Siemens, August 2024). Lengths are
turned into millimetres as they are read; angles stay as the file has them
(degrees, clockwise).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fysa.importers.odbpp.job import OdbppError

INCH_MM = 25.4
#: Lines in one file (FYSA's own cap; the larger real job's largest file has
#: about 0.4 million).
MAX_LINES = 20_000_000
#: Outline points of one file's surfaces together (FYSA's own cap).
MAX_SURFACE_POINTS = 5_000_000


def units_scale(text: str | None, default_mm: float) -> float:
    """Millimetres per file unit, from a ``UNITS=`` value ("Units of
    Measurement": ``MM`` or ``INCH``; without one, the job's default)."""
    t = (text or "").strip().upper()
    if t == "MM":
        return 1.0
    if t == "INCH":
        return INCH_MM
    return default_mm


def _number(text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise OdbppError(f"not a number in an ODB++ file: {text[:40]!r}") from None
    if v != v or v in (float("inf"), float("-inf")):
        raise OdbppError(f"not a number in an ODB++ file: {text[:40]!r}")
    return v


# --- structured text ("Structured Text Files") --------------------------------------

def parse_structured(text: str) -> tuple[dict[str, str], list[tuple[str, dict[str, str]]]]:
    """``(fields, arrays)`` of a structured text file: the ``name=value``
    lines outside any array, and each ``NAME { ... }`` array in order. Names
    are lower-cased; values are stripped."""
    fields: dict[str, str] = {}
    arrays: list[tuple[str, dict[str, str]]] = []
    current: dict[str, str] | None = None
    pending = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("{"):
            current = {}
            arrays.append(((line[:-1].strip() or pending).lower(), current))
            pending = ""
            continue
        if line == "}":
            current = None
            continue
        name, sep, value = line.partition("=")
        if not sep:
            pending = line            # an array's name on the line before its "{"
            continue
        (fields if current is None else current)[name.strip().lower()] = value.strip()
    return fields, arrays


# --- features ("<layer_name>/features (Graphic Features)") ---------------------------

LINE, PAD, ARC, SURFACE, TEXT, BARCODE = "L", "P", "A", "S", "T", "B"


@dataclass(slots=True)
class Feature:
    """One feature record. Coordinates are in mm. ``rotation_cw`` is the
    pad's rotation in degrees clockwise and ``mirror`` its mirror in x
    (applied after the rotation), from the record's ``orient_def``.
    ``resize_mm`` is the size added to the symbol (``apt_def`` of ``-1``).
    ``contours`` (a surface) is a list of ``(is_island, edges)`` where each
    edge is ``(x, y)`` or ``(x, y, xc, yc, clockwise)`` for an arc ending
    there; the first edge is the start point."""
    kind: str
    positive: bool = True
    symbol: int = -1
    dcode: int = 0
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    xc: float = 0.0
    yc: float = 0.0
    clockwise: bool = False
    rotation_cw: float = 0.0
    mirror: bool = False
    resize_mm: float = 0.0
    attrs: str = ""
    contours: list | None = None


@dataclass(slots=True)
class Features:
    scale_mm: float                                   # mm per file unit
    symbols: dict[int, tuple[str, float]] = field(default_factory=dict)  # name, mm per size unit
    attr_names: dict[int, str] = field(default_factory=dict)
    attr_texts: dict[int, str] = field(default_factory=dict)
    features: list[Feature] = field(default_factory=list)

    def attributes(self, f: Feature) -> dict[str, str]:
        """The feature's attributes by name. A text attribute's value is its
        string; an option's is its number; a boolean's is ``""``."""
        return _attributes(f.attrs, self.attr_names, self.attr_texts)

    def attr_index(self, name: str) -> int | None:
        return next((i for i, n in self.attr_names.items() if n == name), None)


def _attributes(text: str, names: dict[int, str], texts: dict[int, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.split(","):
        key, sep, value = part.partition("=")
        key = key.strip()
        if not key.isdigit():
            continue
        name = names.get(int(key))
        if name is None:
            continue
        value = value.strip()
        out[name] = value if sep else ""
        # A text attribute's value is an index into the strings; an option's
        # or a number's is the value itself. The file does not say which the
        # attribute is, so both are kept: the string under "<name>&".
        if sep and value.isdigit() and int(value) in texts:
            out[name + "&"] = texts[int(value)]
    return out


def raw_attribute(text: str, index: int | None) -> str | None:
    """The value of attribute number *index* in a record's attribute list
    (``""`` for a boolean that is set), None when it is not there."""
    if index is None or not text:
        return None
    for part in text.split(","):
        key, sep, value = part.partition("=")
        if key.strip() == str(index):
            return value.strip() if sep else ""
    return None


def _orientation(tokens: list[str], at: int) -> tuple[float, bool]:
    """``(rotation clockwise, mirror)`` from an ``orient_def`` starting at
    token *at* ("P - Pad Records": 0 to 3 are quarter turns, 4 to 7 the same
    mirrored, 8 and 9 are followed by the angle)."""
    if at >= len(tokens):
        return 0.0, False
    try:
        code = int(tokens[at])
    except ValueError:
        return 0.0, False
    if 0 <= code <= 7:
        return 90.0 * (code % 4), code >= 4
    if code in (8, 9):
        angle = _number(tokens[at + 1]) if at + 1 < len(tokens) else 0.0
        return angle % 360.0, code == 9
    return 0.0, False


def parse_features(text: str, default_mm: float) -> Features:
    """A features file (a layer's, a symbol's, or a profile)."""
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise OdbppError("an ODB++ features file has more lines than FYSA reads")
    scale = default_mm
    for raw in lines[:200]:           # UNITS comes before the first line that uses units
        s = raw.strip()
        if s[:6].upper() == "UNITS=":
            scale = units_scale(s[6:], default_mm)
            break
    out = Features(scale_mm=scale)
    size_default = 0.0254 if scale == INCH_MM else 0.001      # mils, or microns
    feats = out.features
    surface: Feature | None = None
    edges: list | None = None
    points = 0
    for raw in lines:
        raw = raw.strip()
        if not raw or raw[0] == "#":
            continue
        if raw[0] == "O" and surface is not None:     # a surface's outline records
            t = raw.split()
            op = t[0]
            if op == "OS" and edges is not None and len(t) >= 3:
                edges.append((_number(t[1]) * scale, _number(t[2]) * scale))
            elif op == "OC" and edges is not None and len(t) >= 6:
                edges.append((_number(t[1]) * scale, _number(t[2]) * scale,
                              _number(t[3]) * scale, _number(t[4]) * scale,
                              t[5].upper().startswith("Y")))
            elif op == "OB" and len(t) >= 3 and surface.contours is not None:
                edges = [(_number(t[1]) * scale, _number(t[2]) * scale)]
                island = not (len(t) > 3 and t[3].upper().startswith("H"))
                surface.contours.append((island, edges))
            elif op == "OE":
                edges = None
            points += 1
            if points > MAX_SURFACE_POINTS:
                raise OdbppError("an ODB++ features file has more outline points than FYSA "
                                 "reads")
            continue
        head, _, rest = raw.partition(";")
        attrs = rest.partition(";")[0]
        t = head.split()
        if not t:
            continue
        op = t[0]
        try:
            if op == "L" and len(t) >= 7:
                feats.append(Feature(LINE, t[6].upper() != "N", int(t[5]),
                                     _int(t, 7), _number(t[1]) * scale, _number(t[2]) * scale,
                                     _number(t[3]) * scale, _number(t[4]) * scale, attrs=attrs))
            elif op == "P" and len(t) >= 5:
                at = 3
                resize = 0.0
                sym = int(t[3])
                if sym == -1 and len(t) >= 7:
                    # "-1 <sym_num> <resize_factor>", the factor in mils or microns
                    sym = int(t[4])
                    resize = _number(t[5]) * size_default
                    at = 5
                rot, mirror = _orientation(t, at + 3)
                feats.append(Feature(PAD, t[at + 1].upper() != "N", sym, _int(t, at + 2),
                                     _number(t[1]) * scale, _number(t[2]) * scale,
                                     rotation_cw=rot, mirror=mirror, resize_mm=resize,
                                     attrs=attrs))
            elif op == "A" and len(t) >= 9:
                feats.append(Feature(ARC, t[8].upper() != "N", int(t[7]), _int(t, 9),
                                     _number(t[1]) * scale, _number(t[2]) * scale,
                                     _number(t[3]) * scale, _number(t[4]) * scale,
                                     _number(t[5]) * scale, _number(t[6]) * scale,
                                     clockwise=len(t) > 10 and t[10].upper().startswith("Y"),
                                     attrs=attrs))
            elif op == "S" and len(t) >= 2:
                surface = Feature(SURFACE, t[1].upper() != "N", attrs=attrs, contours=[])
                feats.append(surface)
                edges = None
            elif op == "SE":
                surface = None
                edges = None
            elif op == "T":
                feats.append(Feature(TEXT))          # counted: feature numbers must hold
            elif op == "B":
                feats.append(Feature(BARCODE))
            elif op[0] == "$":
                name = t[1] if len(t) > 1 else ""
                unit = size_default
                if len(t) > 2:
                    unit = {"I": 0.0254, "M": 0.001}.get(t[2].upper(), size_default)
                out.symbols[int(op[1:])] = (name, unit)
            elif op[0] == "@" and len(t) > 1:
                out.attr_names[int(op[1:])] = t[1]
            elif op[0] == "&":
                out.attr_texts[int(op[1:])] = raw.partition(" ")[2].strip()
        except (ValueError, IndexError):
            raise OdbppError(f"an ODB++ feature record cannot be read: {raw[:80]!r}") from None
    return out


def _int(tokens: list[str], at: int) -> int:
    try:
        return int(tokens[at])
    except (ValueError, IndexError):
        return 0


# --- eda/data ("eda/data (EDA Data)") -------------------------------------------------

SUB_TOEPRINT, SUB_VIA, SUB_TRACE, SUB_PLANE = "TOP", "VIA", "TRC", "PLN"


@dataclass(slots=True)
class EdaData:
    """Nets and their links to the layers' features.

    ``feature_net`` maps ``(layer name, feature number)`` to a net number
    (the NET records in order); ``feature_sub`` to the kind of subnet the
    feature is in; ``toeprints`` maps ``(side, component number, toeprint
    number)`` to ``(net number, [(layer name, feature number), ...])``.
    ``packages`` are the PKG names in order."""
    nets: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    feature_net: dict[tuple[str, int], int] = field(default_factory=dict)
    feature_sub: dict[tuple[str, int], str] = field(default_factory=dict)
    feature_toeprint: dict[tuple[str, int], tuple[str, int, int]] = field(default_factory=dict)
    toeprints: dict[tuple[str, int, int], tuple[int, list[tuple[str, int]]]] = field(
        default_factory=dict)
    packages: list[str] = field(default_factory=list)


def parse_eda_data(text: str) -> EdaData:
    out = EdaData()
    net = -1
    sub: str | None = None
    toeprint: tuple[str, int, int] | None = None
    layers = out.layers
    for raw in text.splitlines():
        if raw.startswith("FID "):
            if sub is None:
                continue                              # a feature group's, or a package's
            t = raw.split()
            try:
                key = (layers[int(t[2])], int(t[3]))
            except (ValueError, IndexError):
                continue
            out.feature_net.setdefault(key, net)
            out.feature_sub.setdefault(key, sub)
            if toeprint is not None:
                out.feature_toeprint.setdefault(key, toeprint)
                out.toeprints[toeprint][1].append(key)
        elif raw.startswith("SNT "):
            t = raw.split()
            sub = t[1].upper() if len(t) > 1 else SUB_TRACE
            toeprint = None
            if sub == SUB_TOEPRINT and len(t) >= 5:
                try:
                    toeprint = (t[2].upper(), int(t[3]), int(t[4]))
                except ValueError:
                    toeprint = None
                else:
                    out.toeprints.setdefault(toeprint, (net, []))
        elif raw.startswith("NET "):
            name = raw[4:].partition(";")[0].strip()
            out.nets.append(name)
            net = len(out.nets) - 1
            sub = None
            toeprint = None
        elif raw.startswith("PKG "):
            t = raw.split()
            out.packages.append(t[1] if len(t) > 1 else "")
            sub = None
            toeprint = None
        elif raw.startswith("FGR"):
            sub = None
            toeprint = None
        elif raw.startswith("LYR"):
            layers.extend(n.lower() for n in raw.split()[1:])
    return out


# --- components ("<layer_name>/components (Components)") ------------------------------

@dataclass(slots=True)
class Toeprint:
    x: float
    y: float
    net: int
    subnet: int
    name: str


@dataclass(slots=True)
class OdbComponent:
    package: int
    x: float
    y: float
    rotation_cw: float
    mirror: bool
    refdes: str
    part: str
    attributes: dict[str, str]
    properties: dict[str, str] = field(default_factory=dict)
    toeprints: list[Toeprint] = field(default_factory=list)


def parse_components(text: str, default_mm: float) -> list[OdbComponent]:
    scale = default_mm
    names: dict[int, str] = {}
    texts: dict[int, str] = {}
    out: list[OdbComponent] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] == "#":
            continue
        if line[:6].upper() == "UNITS=":
            scale = units_scale(line[6:], default_mm)
        elif line.startswith("CMP "):
            head, _, rest = line.partition(";")
            t = head.split()
            if len(t) < 7:
                continue
            try:
                out.append(OdbComponent(
                    package=int(t[1]), x=_number(t[2]) * scale, y=_number(t[3]) * scale,
                    rotation_cw=_number(t[4]), mirror=t[5].upper() == "M", refdes=t[6],
                    part=t[7] if len(t) > 7 else "",
                    attributes=_attributes(rest.partition(";")[0], names, texts)))
            except ValueError:
                raise OdbppError(f"an ODB++ component record cannot be read: "
                                 f"{line[:80]!r}") from None
        elif line.startswith("TOP ") and out:
            t = line.partition(";")[0].split()
            if len(t) < 8:
                continue
            try:
                out[-1].toeprints.append(Toeprint(
                    x=_number(t[2]) * scale, y=_number(t[3]) * scale, net=int(t[6]),
                    subnet=int(t[7]), name=t[8] if len(t) > 8 else str(len(out[-1].toeprints) + 1)))
            except ValueError:
                continue
        elif line.startswith("PRP ") and out:
            name = line[4:].split(None, 1)
            if len(name) == 2 and "'" in name[1]:
                value = name[1].partition("'")[2].rpartition("'")[0]
                out[-1].properties.setdefault(name[0], value)
        elif line[0] == "@":
            t = line.split()
            if len(t) > 1 and t[0][1:].isdigit():
                names[int(t[0][1:])] = t[1]
        elif line[0] == "&":
            key = line.split()[0][1:]
            if key.isdigit():
                texts[int(key)] = line.partition(" ")[2].strip()
    return out


# --- drill tools ("<layer_name>/tools (Drill Tools)") ---------------------------------

def parse_tools(text: str) -> dict[int, str]:
    """Tool number -> ``PLATED`` / ``NON_PLATED`` / ``VIA``."""
    out: dict[int, str] = {}
    for name, values in parse_structured(text)[1]:
        if name == "tools":
            try:
                out[int(values.get("num", ""))] = values.get("type", "").upper()
            except ValueError:
                continue
    return out
