"""Large IBIS files: an index of their models, and one model parsed at a time.

FPGA vendors ship an I/O bank's every standard, drive strength, slew and
termination option in one file: Altera's Agilex 5 GPIO file is 131 MB with
1,208 models, its EMIF file 394 MB. Parsing such a file whole
(:func:`fysa.sim.ibis.parse_ibis`) takes minutes and gigabytes, and a
simulation needs two or three of its models.

:class:`IbisLibrary` instead finds every keyword line in one regular-
expression pass over a memory map of the file (no Python loop over its
lines), and records where each ``[Model]`` starts and ends. Everything
outside the models (the header, ``[Component]`` with its ``[Pin]``,
``[Diff Pin]`` and ``[Series Pin Mapping]`` lists, ``[Model Selector]``\\ s)
is small and is parsed at once; a model is parsed from its own byte range
when it is first asked for. A summary of each model (type, C_comp, voltage,
how many V-t waveforms, whether it is IBIS-AMI) comes from its first lines
and keyword list, so a picker can list and search them all.

The index is kept as JSON in ``.cache/ibis/`` and reused until the file's
size or modification time changes. Files under :data:`SMALL_FILE_BYTES` are
parsed whole instead, through the same interface.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mmap
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from fysa.atomic_write import write_text
from fysa.sim.ibis import (
    Component,
    IbisFile,
    Model,
    TypMinMax,
    load_ibis,
    parse_ibis,
    parse_number,
)

log = logging.getLogger(__name__)

#: Below this a file is parsed whole rather than indexed.
SMALL_FILE_BYTES = 4_000_000
_INDEX_VERSION = 3

#: Keywords that end a [Model]'s scope (file-level keywords).
_TOP_LEVEL = frozenset({
    "component", "model", "submodel", "model selector", "define package model",
    "end package model", "end", "external circuit", "end external circuit",
    "begin board description", "end board description", "interconnect model set",
    "end interconnect model set", "test data", "test load", "ibis ver", "file name",
    "file rev", "date", "source", "notes", "disclaimer", "copyright", "comment char",
})
_KEYWORD_LINE = re.compile(rb"(?m)^[ \t]*\[([A-Za-z][A-Za-z0-9 _/.-]*)\][^\r\n]*")


def _norm(keyword: bytes | str) -> str:
    k = keyword.decode("latin-1") if isinstance(keyword, bytes) else keyword
    return " ".join(k.replace("_", " ").lower().split())


@dataclass(frozen=True)
class ModelSummary:
    """What a picker shows of one model, without parsing its tables."""
    name: str
    model_type: str
    c_comp_f: float | None = None
    v_range: float | None = None
    n_rising: int = 0
    n_falling: int = 0
    has_ramp: bool = False
    ami: str | None = None
    #: it has [Composite Current] or [ISSO PU] / [ISSO PD] tables
    power_aware: bool = False
    #: signal names of the pins that use it (directly or through a selector)
    signals: tuple[str, ...] = ()

    @property
    def can_drive(self) -> bool:
        t = self.model_type.lower()
        return t not in ("input", "input_ecl", "input_diff", "terminator", "series",
                         "series_switch")

    @property
    def is_series(self) -> bool:
        return self.model_type.lower() in ("series", "series_switch")


@dataclass(frozen=True)
class PairInfo:
    """A model used by a differential pair ([Diff Pin]): the pair's pins,
    the receiver threshold, the driver skew and the on-die series model
    between the two pins ([Series Pin Mapping]), if any."""
    pin: str
    inv_pin: str
    vdiff: float | None
    tdelay: TypMinMax
    series_model: str | None = None
    r_series: TypMinMax | None = None


@dataclass
class IbisLibrary:
    """One IBIS file: its components and selectors at once, its models on
    demand (see the module docstring)."""
    path: Path
    file_name: str
    version: str
    components: dict[str, Component]
    selectors: dict[str, list[tuple[str, str]]]
    summaries: dict[str, ModelSummary]
    _ranges: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False)
    _models: dict[str, Model] = field(default_factory=dict, repr=False)
    indexed: bool = False

    # --- models -------------------------------------------------------------------

    def model(self, name: str) -> Model:
        """The model *name* (or a selector's default model), parsed."""
        if name in self.selectors and self.selectors[name]:
            name = self.selectors[name][0][0]
        hit = self._models.get(name)
        if hit is not None:
            return hit
        rng = self._ranges.get(name)
        if rng is None:
            lower = {k.lower(): k for k in self._ranges}
            if name.lower() in lower:
                name = lower[name.lower()]
                rng = self._ranges[name]
        if rng is None:
            raise KeyError(f"no model {name!r} in {self.file_name}")
        with open(self.path, "rb") as f:
            f.seek(rng[0])
            text = f.read(rng[1] - rng[0]).decode("latin-1")
        parsed = parse_ibis(text, self.file_name).models
        model = parsed.get(name) or next(iter(parsed.values()), None)
        if model is None:
            raise KeyError(f"model {name!r} in {self.file_name} could not be read")
        self._models[name] = model
        return model

    def summary(self, name: str) -> ModelSummary | None:
        """The summary of what :meth:`model` gives for *name*, None where the
        file has no such model. Reads nothing."""
        if self.selectors.get(name):
            name = self.selectors[name][0][0]
        hit = self.summaries.get(name)
        if hit is None:
            hit = next((s for k, s in self.summaries.items() if k.lower() == name.lower()), None)
        return hit

    def model_names(self) -> list[str]:
        return list(self.summaries)

    def search(self, text: str = "", *, can_drive: bool | None = None) -> list[ModelSummary]:
        """Models whose name, type or pin signal names contain every word of
        *text* (case-insensitive)."""
        words = text.lower().split()
        out = []
        for s in self.summaries.values():
            if s.is_series:
                continue
            if can_drive is not None and s.can_drive != can_drive:
                continue
            hay = " ".join((s.name, s.model_type, *s.signals)).lower()
            if all(w in hay for w in words):
                out.append(s)
        return out

    # --- pairs ----------------------------------------------------------------

    def pins_of(self, model_name: str) -> list[tuple[Component, str]]:
        """The (component, pin) pairs that use *model_name*, directly or
        through a [Model Selector]."""
        sel = {s for s, entries in self.selectors.items()
               if any(m == model_name for m, _ in entries)}
        out = []
        for comp in self.components.values():
            for pin, p in comp.pins.items():
                if p.model_name == model_name or p.model_name in sel:
                    out.append((comp, pin))
        return out

    def find_pin(self, pin: str) -> tuple[Component, str] | None:
        """The first (component, pin) with the number *pin*."""
        return next(((c, pin) for c in self.components.values() if pin in c.pins), None)

    def package_pin(self, pin: str, model_name: str) -> tuple[Component, str] | None:
        """The pin whose package values a buffer gets: *pin* if the file lists
        it, else the first one that uses *model_name*."""
        return (self.find_pin(pin) if pin else None) or next(iter(self.pins_of(model_name)), None)

    def uses_model(self, pin: str, model_name: str, *, pair: bool = False) -> bool:
        """Whether *pin* uses *model_name*, directly or through a [Model
        Selector]. With *pair* its partner in a [Diff Pin] pair counts too."""
        found = self.find_pin(pin)
        if found is None:
            return False
        comp = found[0]
        pins = {pin}
        if pair:
            pins |= {i for p, d in comp.diff_pins.items() for i in (p, d.inv_pin)
                     if pin in (p, d.inv_pin)}
        return any(c is comp and p in pins for c, p in self.pins_of(model_name))

    def pin_warning(self, pin: str, model_name: str, *, pair: bool = False) -> str:
        """What is wrong with taking the package of *pin* for *model_name*, ""
        where nothing is. An empty *model_name* is one not chosen yet."""
        if not pin or not self.components:
            return ""
        model = self.summary(model_name) if model_name else None
        name = model.name if model is not None else ""
        found = self.find_pin(pin)
        if found is None:
            text = f"Pin {pin} is not in {self.path.name}."
            if name:
                used = self.package_pin("", name)
                text += (f" The package of pin {used[1]} is used instead." if used is not None
                         else " No package is used.")
            return text
        if not name or self.uses_model(pin, name, pair=pair):
            return ""
        entry = found[0].pins[pin]
        return (f"Pin {pin} is {entry.signal_name} in {self.path.name}. Its model is "
                f"{entry.model_name}, not {name}.")

    def pair_info(self, model_name: str) -> PairInfo | None:
        """How the file pairs *model_name*'s pins, when it does."""
        for comp, pin in self.pins_of(model_name):
            dp = comp.diff_pins.get(pin)
            inv = dp.inv_pin if dp is not None else None
            if dp is None:
                for p, d in comp.diff_pins.items():
                    if d.inv_pin == pin:
                        dp, pin, inv = d, p, pin
                        break
            if dp is None or inv is None:
                continue
            series = comp.series_pins.get((pin, inv)) or comp.series_pins.get((inv, pin))
            r = None
            if series is not None:
                try:
                    r = self.model(series).r_series
                except KeyError:
                    series = None
            return PairInfo(pin, inv, dp.vdiff, dp.tdelay, series, r)
        return None


# --- opening ---------------------------------------------------------------------

_libraries: dict[Path, tuple[int, int, IbisLibrary]] = {}


def open_library(path: str | Path, *, cache_dir: Path | None = None,
                 progress: Callable[[str], None] | None = None) -> IbisLibrary:
    """The library of *path*, from memory, the on-disk index or a fresh
    scan (``cache_dir=None``: ``.cache/ibis`` beside FYSA)."""
    p = Path(path).resolve()
    st = p.stat()
    hit = _libraries.get(p)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    if st.st_size < SMALL_FILE_BYTES:
        lib = _from_parsed(p, load_ibis(p))
    else:
        lib = _open_indexed(p, st, cache_dir, progress)
    _libraries[p] = (st.st_mtime_ns, st.st_size, lib)
    return lib


def loaded_library(path: str | Path) -> IbisLibrary | None:
    """The library of *path* if this session has already read the file as it
    is now, else None. Never reads the file, so the interface may call it."""
    try:
        p = Path(path).resolve()
        st = p.stat()
    except OSError:
        return None
    hit = _libraries.get(p)
    return hit[2] if hit is not None and hit[:2] == (st.st_mtime_ns, st.st_size) else None


def _summaries_from(ibis: IbisFile) -> dict[str, ModelSummary]:
    out = {}
    for name, m in ibis.models.items():
        out[name] = ModelSummary(
            name=name, model_type=m.model_type, c_comp_f=m.c_comp.get("typ"),
            v_range=m.voltage_range.get("typ"), n_rising=len(m.rising),
            n_falling=len(m.falling), has_ramp=m.ramp is not None, ami=m.algorithmic,
            power_aware=m.power_aware)
    return out


def _with_signals(summaries: dict[str, ModelSummary], components: dict[str, Component],
                  selectors: dict[str, list[tuple[str, str]]]) -> dict[str, ModelSummary]:
    sig: dict[str, list[str]] = {}
    for comp in components.values():
        for p in comp.pins.values():
            names = [p.model_name]
            names += [m for m, _ in selectors.get(p.model_name, [])]
            for n in names:
                sig.setdefault(n, []).append(p.signal_name)
    out = {}
    for name, s in summaries.items():
        out[name] = replace(s, signals=tuple(sig.get(name, ())))
    return out


def _from_parsed(p: Path, ibis: IbisFile) -> IbisLibrary:
    lib = IbisLibrary(path=p, file_name=ibis.file_name or p.name, version=ibis.version,
                      components=dict(ibis.components), selectors=dict(ibis.model_selectors),
                      summaries=_with_signals(_summaries_from(ibis), ibis.components,
                                              ibis.model_selectors))
    lib._models.update(ibis.models)
    lib._ranges.update(dict.fromkeys(ibis.models, (0, 0)))
    return lib


def _index_path(p: Path, cache_dir: Path | None) -> Path:
    if cache_dir is None:
        from fysa.board import writable_cache_root
        cache_dir = writable_cache_root() / "ibis"
    h = hashlib.sha1(str(p).lower().encode()).hexdigest()[:10]
    return cache_dir / f"{p.stem}_{h}.json"


def _open_indexed(p: Path, st, cache_dir: Path | None,
                  progress: Callable[[str], None] | None) -> IbisLibrary:
    ipath = _index_path(p, cache_dir)
    data = None
    try:
        data = json.loads(ipath.read_text(encoding="utf-8"))
        if (data.get("version") != _INDEX_VERSION or data.get("size") != st.st_size
                or data.get("mtime_ns") != st.st_mtime_ns):
            data = None
    except (OSError, ValueError):
        data = None
    if data is None:
        if progress:
            progress(f"Indexing {p.name} ({st.st_size / 1e6:.0f} MB) - once per file version")
        data = _scan(p)
        data.update(version=_INDEX_VERSION, size=st.st_size, mtime_ns=st.st_mtime_ns)
        try:
            ipath.parent.mkdir(parents=True, exist_ok=True)
            write_text(ipath, json.dumps(data))
        except OSError as e:
            log.debug("could not write the IBIS index %s: %s", ipath, e)
    # The non-model text (header, components, selectors) is small: parse it.
    parts = []
    with open(p, "rb") as f:
        for a, b in data["other"]:
            f.seek(a)
            parts.append(f.read(b - a).decode("latin-1"))
    head = parse_ibis("\n".join(parts), p.name)
    summaries = {name: ModelSummary(**s) for name, s in data["summaries"].items()}
    lib = IbisLibrary(path=p, file_name=head.file_name or p.name,
                      version=head.version or data.get("ibis_ver", ""),
                      components=dict(head.components), selectors=dict(head.model_selectors),
                      summaries=_with_signals(summaries, head.components, head.model_selectors),
                      indexed=True)
    lib._ranges.update({n: (int(a), int(b)) for n, (a, b) in data["models"].items()})
    return lib


def _line(mm, start: int, limit: int = 400) -> str:
    end = mm.find(b"\n", start, start + limit)
    return mm[start:end if end >= 0 else start + limit].decode("latin-1")


def _scan(p: Path) -> dict:
    """Keyword offsets and model summaries of a large file (see the module
    docstring)."""
    models: dict[str, list[int]] = {}
    summaries: dict[str, dict] = {}
    other: list[list[int]] = []
    with open(p, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        size = len(mm)
        kws = [(m.start(), m.end(), _norm(m.group(1))) for m in _KEYWORD_LINE.finditer(mm)]
        # Scopes: a [Model] runs to the next file-level keyword.
        cur: str | None = None
        cur_kws: list[tuple[int, int, str]] = []
        other_start = 0

        def close(at: int) -> None:
            nonlocal cur, cur_kws
            if cur is not None:
                models[cur] = [models[cur][0], at]
                summaries[cur] = _summary(mm, cur, cur_kws, at)
            cur, cur_kws = None, []

        for i, (a, b, k) in enumerate(kws):
            if k in _TOP_LEVEL:
                if cur is not None:
                    close(a)
                    other_start = a
                if k == "model":
                    if a > other_start:
                        other.append([other_start, a])
                    name_text = _line(mm, a).split("]", 1)[1].split("|", 1)[0].split()
                    nm = name_text[0] if name_text else f"model_{i}"
                    cur = nm
                    models[nm] = [a, a]
                    cur_kws = [(a, b, k)]
                elif k == "end":
                    break
            elif cur is not None:
                cur_kws.append((a, b, k))
        if cur is not None:
            close(size)
            other_start = size
        if other_start < size:
            other.append([other_start, size])
    return {"models": models, "summaries": summaries, "other": other}


def _summary(mm, name: str, kws: list[tuple[int, int, str]], end: int) -> dict:
    """A model's summary from its [Model] block and keyword list."""
    first_end = kws[1][0] if len(kws) > 1 else min(end, kws[0][1] + 4000)
    body = mm[kws[0][1]:first_end].decode("latin-1")
    model_type, c_comp = "Input", None
    c_parts = 0.0
    for raw in body.splitlines():
        line = raw.split("|", 1)[0].strip()
        if not line:
            continue
        tok = line.replace("=", " ").split()
        key = tok[0].lower()
        if key == "model_type" and len(tok) > 1:
            model_type = tok[1]
        elif key == "c_comp" and len(tok) > 1:
            c_comp = _num(tok[1])
        elif key.startswith("c_comp_") and len(tok) > 1:
            c_parts += _num(tok[1]) or 0.0
    if c_comp is None and c_parts:
        c_comp = c_parts
    v_range = None
    ami = None
    n_r = n_f = 0
    ramp = False
    power_aware = any(k in ("composite current", "isso pu", "isso pd") for _, _, k in kws)
    for i, (a, b, k) in enumerate(kws):
        if k == "voltage range":
            tok = _line(mm, a).split("]", 1)[1].split("|", 1)[0].split()
            if not tok and i + 1 <= len(kws):
                tok = _line(mm, b + 1).split()
            v_range = _num(tok[0]) if tok else None
        elif k == "rising waveform":
            n_r += 1
        elif k == "falling waveform":
            n_f += 1
        elif k == "ramp":
            ramp = True
        elif k == "algorithmic model":
            stop = kws[i + 1][0] if i + 1 < len(kws) else end
            for raw in mm[b:stop].decode("latin-1").splitlines():
                tok = raw.split("|", 1)[0].split()
                if tok and tok[0].lower() == "executable" and len(tok) >= 4:
                    ami = tok[3]
                    break
            ami = ami or "yes"
    return {"name": name, "model_type": model_type, "c_comp_f": c_comp, "v_range": v_range,
            "n_rising": n_r, "n_falling": n_f, "has_ramp": ramp, "ami": ami,
            "power_aware": power_aware}


def _num(token: str) -> float | None:
    try:
        return parse_number(token)
    except ValueError:
        return None
