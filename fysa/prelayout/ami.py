"""IBIS-AMI: running models' algorithmic parts (the vendor libraries).

An IBIS-AMI model is the analog buffer (simulated by the engines like any
IBIS model) plus an *algorithmic* model - a compiled library and its
``.ami`` parameter file - that equalises the signal after the pad (CTLE,
DFE, clock recovery). This module runs that library:

* :func:`parse_ami` reads the ``.ami`` file (an S-expression tree): the
  reserved parameters (``Init_Returns_Impulse``, ``GetWave_Exists``,
  ``Ignore_Bits`` ...) and the model-specific ones with their defaults;
  :func:`parameter_string` builds the ``AMI_parameters_in`` string from
  them (every ``In`` / ``InOut`` parameter at its default, or a value the
  user sets).
* :class:`AmiLibrary` loads the library with ``ctypes`` and calls the three
  IBIS-AMI entry points (IBIS 7.x section 10)::

      long AMI_Init(double *impulse_matrix, long row_size, long aggressors,
                    double sample_interval, double bit_time,
                    char *AMI_parameters_in, char **AMI_parameters_out,
                    void **AMI_memory_handle, char **msg);
      long AMI_GetWave(double *wave, long wave_size, double *clock_times,
                       char **AMI_parameters_out, void *AMI_memory);
      long AMI_Close(void *AMI_memory);

* :func:`run_chain` runs a link's transmitter and / or receiver models,
  as IBIS-AMI simulators do (IBIS 7.x section 10.2):

  - ``AMI_Init`` of the transmitter, then of the receiver, gets the impulse
    matrix: the channel's own impulse response (from the main driver to the
    receiver pad, sampled at the simulation step) and one row per crosstalk
    aggressor (from that aggressor's driver to the same pad), up to the
    model's ``Max_Init_Aggressors``;
  - with a transmitter model, the signal at the receiver pad is rebuilt by
    superposition: the stimulus (+/-0.5 per bit) through the transmitter's
    ``AMI_GetWave`` (or its equalised impulse), convolved with the channel,
    plus each aggressor's own pattern through its impulse. Without one, it
    is the engine's simulated pad waveform (nonlinear buffers included);
  - the receiver's ``AMI_GetWave`` then takes that signal, repeated until
    the model's ``Ignore_Bits`` have passed so any adaptation settles; the
    last period is the equalised signal. A receiver with ``AMI_Init`` only
    is rebuilt from its equalised impulse rows by superposition.

The library runs inside FYSA's process: only load models from vendors you
trust. A library for another platform (or 32-bit) can't be loaded; the
result says so and the receiver is judged at its pad only.
"""
from __future__ import annotations

import ctypes
import logging
import math
import os
import platform
import re
import struct
from ctypes import POINTER, byref, c_char_p, c_double, c_long, c_void_p
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fysa.safe_paths import on_other_share

log = logging.getLogger(__name__)

#: Cap on the samples fed through AMI_GetWave for one receiver.
MAX_GETWAVE_SAMPLES = 4_000_000
#: Samples per AMI_GetWave call.
BLOCK = 1 << 14


# --- the .ami file ---------------------------------------------------------------------------

_TOKEN = re.compile(r'"[^"]*"|\(|\)|[^\s()]+')


def _tokens(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.split("|", 1)[0]      # a '|' starts a comment
        out += _TOKEN.findall(line)
    return out


def _parse(tokens: list[str], i: int = 0) -> tuple[list, int]:
    if tokens[i] != "(":
        raise ValueError("expected '('")
    node: list = []
    i += 1
    while i < len(tokens) and tokens[i] != ")":
        if tokens[i] == "(":
            child, i = _parse(tokens, i)
            node.append(child)
        else:
            node.append(tokens[i])
            i += 1
    return node, i + 1


@dataclass
class AmiParam:
    path: tuple[str, ...]          # branch names below the root, then the name
    usage: str
    ptype: str
    default: str | None
    description: str = ""

    @property
    def name(self) -> str:
        return self.path[-1]


@dataclass
class AmiFile:
    root: str
    reserved: dict[str, AmiParam] = field(default_factory=dict)
    params: list[AmiParam] = field(default_factory=list)

    def reserved_value(self, name: str) -> str | None:
        p = self.reserved.get(name.lower())
        return None if p is None else p.default

    @property
    def init_returns_impulse(self) -> bool:
        return (self.reserved_value("Init_Returns_Impulse") or "").lower() == "true"

    @property
    def getwave_exists(self) -> bool:
        return (self.reserved_value("GetWave_Exists") or "").lower() == "true"

    @property
    def ignore_bits(self) -> int:
        try:
            return max(0, int(float(self.reserved_value("Ignore_Bits") or 0)))
        except ValueError:
            return 0


def _leaf(node: list) -> bool:
    return any(isinstance(c, list) and c and str(c[0]).lower() == "usage" for c in node[1:])


def _value(node: list) -> tuple[str, str, str | None, str]:
    usage = ptype = ""
    default = value = None
    listed: list[str] = []
    ranged: list[str] = []
    desc = ""
    for c in node[1:]:
        if not isinstance(c, list) or not c:
            continue
        key = str(c[0]).lower()
        rest = [str(x) for x in c[1:] if not isinstance(x, list)]
        if key == "usage" and rest:
            usage = rest[0]
        elif key == "type" and rest:
            ptype = rest[0]
        elif key == "default" and rest:
            default = rest[0]
        elif key == "value" and rest:
            value = rest[0]
        elif key == "list":
            listed = rest
        elif key == "range":
            ranged = rest
        elif key == "description" and rest:
            desc = rest[0].strip('"')
    chosen = default or value or (listed[0] if listed else None) or \
        (ranged[0] if ranged else None)
    return usage, ptype, chosen, desc


def parse_ami(text: str) -> AmiFile:
    """The parameter tree of an ``.ami`` file."""
    toks = _tokens(text)
    if not toks:
        raise ValueError("empty .ami file")
    tree, _ = _parse(toks)
    root = str(tree[0])
    out = AmiFile(root)

    def walk(node: list, path: tuple[str, ...], reserved: bool) -> None:
        name = str(node[0])
        if _leaf(node):
            usage, ptype, default, desc = _value(node)
            p = AmiParam((*path, name), usage, ptype, default, desc)
            if reserved:
                out.reserved[name.lower()] = p
            else:
                out.params.append(p)
            return
        for c in node[1:]:
            if isinstance(c, list) and c:
                walk(c, (*path, name), reserved)
    for c in tree[1:]:
        if not isinstance(c, list) or not c:
            continue
        head = str(c[0]).lower()
        if head == "reserved_parameters":
            for r in c[1:]:
                if isinstance(r, list) and r:
                    walk(r, (), True)
        elif head == "model_specific":
            for r in c[1:]:
                if isinstance(r, list) and r:
                    walk(r, (), False)
    return out


def parameter_string(ami: AmiFile, overrides: dict[str, str] | None = None) -> str:
    """``AMI_parameters_in``: the root, the reserved ``In`` parameters and
    every model-specific ``In`` / ``InOut`` parameter (nested as in the
    file), at its default or the override (keyed by name or dotted path)."""
    over = {k.lower(): v for k, v in (overrides or {}).items()}
    tree: dict = {}
    for p in ami.params:
        if p.usage.lower() not in ("in", "inout"):
            continue
        v = over.get(".".join(p.path).lower(), over.get(p.name.lower(), p.default))
        if v is None:
            continue
        node = tree
        for part in p.path[:-1]:
            node = node.setdefault(part, {})
        node[p.name] = v
    parts = []
    for p in ami.reserved.values():
        if p.usage.lower() == "in" and p.default is not None:
            parts.append(f"({p.name} {p.default})")

    def emit(d: dict) -> str:
        out = []
        for k, v in d.items():
            out.append(f"({k} {emit(v)})" if isinstance(v, dict) else f"({k} {v})")
        return " ".join(out)
    body = " ".join(x for x in (" ".join(parts), emit(tree)) if x)
    return f"({ami.root} {body})" if body else f"({ami.root})"


# --- the library ---------------------------------------------------------------------------

def platform_tags() -> tuple[str, int]:
    """(``windows`` / ``linux`` / ``darwin``, 32 or 64) of this process."""
    return platform.system().lower(), struct.calcsize("P") * 8


def pick_executable(executables, base: Path) -> tuple[Path, Path] | None:
    """The (library, .ami) of the [Algorithmic Model] entry for this
    platform, resolved beside the IBIS file; None when there is none."""
    osname, bits = platform_tags()
    best = None
    for plat, lib, ami in executables:
        p = plat.lower()
        if not p.startswith(osname[:5]) and not (osname == "darwin" and "mac" in p):
            continue
        if not p.endswith(str(bits)) and str(bits) not in p:
            continue
        if on_other_share(lib, base) or on_other_share(ami, base):
            log.warning("The algorithmic model %s is on another computer; it is not loaded", lib)
            continue
        best = (base / lib, base / ami)
        break
    return best


class AmiError(RuntimeError):
    pass


class AmiLibrary:
    """One loaded algorithmic model (see the module docstring)."""

    def __init__(self, path: Path) -> None:
        if not path.exists():
            raise AmiError(f"{path.name} not found beside the IBIS file")
        try:
            if hasattr(os, "add_dll_directory"):
                self._dir = os.add_dll_directory(str(path.parent))
            self.lib = ctypes.CDLL(str(path))
        except OSError as e:
            raise AmiError(f"{path.name} could not be loaded ({e}); it may be built for "
                           "another platform") from e
        self.path = path
        lib = self.lib
        lib.AMI_Init.argtypes = [POINTER(c_double), c_long, c_long, c_double, c_double,
                                 c_char_p, POINTER(c_char_p), POINTER(c_void_p),
                                 POINTER(c_char_p)]
        lib.AMI_Init.restype = c_long
        self.has_getwave = hasattr(lib, "AMI_GetWave")
        if self.has_getwave:
            lib.AMI_GetWave.argtypes = [POINTER(c_double), c_long, POINTER(c_double),
                                        POINTER(c_char_p), c_void_p]
            lib.AMI_GetWave.restype = c_long
        lib.AMI_Close.argtypes = [c_void_p]
        lib.AMI_Close.restype = c_long
        self.mem = c_void_p()
        self.message = ""
        self.params_out = ""

    def init(self, impulse: np.ndarray, dt: float, ui: float, params: str) -> np.ndarray:
        """AMI_Init on an impulse row, or a matrix of rows (the channel, then
        each aggressor); returns the rows as the model leaves them."""
        mat = np.atleast_2d(np.asarray(impulse, dtype=np.float64))
        rows, n = mat.shape
        arr = np.ascontiguousarray(mat).reshape(-1).copy()
        out, msg = c_char_p(), c_char_p()
        try:
            rc = self.lib.AMI_Init(arr.ctypes.data_as(POINTER(c_double)), n, rows - 1, dt, ui,
                                   params.encode(), byref(out), byref(self.mem), byref(msg))
        except OSError as e:
            raise AmiError(f"AMI_Init failed in {self.path.name}: {e}") from e
        self.message = (msg.value or b"").decode(errors="replace").strip()
        self.params_out = (out.value or b"").decode(errors="replace").strip()
        if rc != 1:
            raise AmiError(f"AMI_Init returned {rc}: {self.message}")
        out_rows = arr.reshape(rows, n)
        return out_rows[0].copy() if np.ndim(impulse) == 1 else out_rows.copy()

    def getwave(self, wave: np.ndarray) -> np.ndarray:
        arr = np.ascontiguousarray(wave, dtype=np.float64).copy()
        n = len(arr)
        clk = np.zeros(n + 1)
        out = c_char_p()
        try:
            rc = self.lib.AMI_GetWave(arr.ctypes.data_as(POINTER(c_double)), n,
                                      clk.ctypes.data_as(POINTER(c_double)), byref(out),
                                      self.mem)
        except OSError as e:
            raise AmiError(f"AMI_GetWave failed in {self.path.name}: {e}") from e
        if rc != 1:
            raise AmiError(f"AMI_GetWave returned {rc}")
        return arr

    def close(self) -> None:
        if self.mem:
            try:
                self.lib.AMI_Close(self.mem)
            except OSError:
                pass
            self.mem = c_void_p()


#: How a library is loaded (replaced in tests by a stand-in).
def load_library(path: Path) -> AmiLibrary:
    return AmiLibrary(path)


@dataclass
class AmiResult:
    wave: np.ndarray               # the equalised signal over one pattern period
    mode: str                      # what ran, e.g. "TX GetWave, RX GetWave"
    impulse: np.ndarray            # the channel's impulse after the models' Init
    params_in: str
    message: str
    notes: list[str] = field(default_factory=list)
    rx: bool = True                # a receiver model ran (its output is in its own units)


def _circular(x: np.ndarray, h: np.ndarray, n: int) -> np.ndarray:
    """*x* (one period of n samples) through impulse *h*, periodically."""
    hh = np.zeros(n)
    h = np.asarray(h, float)
    for k in range(0, len(h), n):
        seg = h[k:k + n]
        hh[:len(seg)] += seg
    return np.fft.irfft(np.fft.rfft(np.asarray(x, float), n) * np.fft.rfft(hh, n), n)


def _getwave(lib, ami: AmiFile, wave: np.ndarray, n_bits: int, periodic: bool,
             notes: list[str], who: str) -> np.ndarray:
    """*wave* (one period) through AMI_GetWave, repeated past Ignore_Bits."""
    need = ami.ignore_bits
    reps = 1 + (math.ceil(need / max(n_bits, 1)) if periodic else 0)
    reps = max(1, min(reps, MAX_GETWAVE_SAMPLES // max(len(wave), 1)))
    if periodic and reps * n_bits < need + n_bits:
        notes.append(f"AMI {who}: {reps * n_bits} bits run, fewer than the model's "
                     f"Ignore_Bits ({need}) plus one pattern")
    seq = np.tile(np.asarray(wave, float), reps)
    out = np.empty_like(seq)
    for i in range(0, len(seq), BLOCK):
        out[i:i + BLOCK] = lib.getwave(seq[i:i + BLOCK])
    return out[-len(wave):]


def _max_aggressors(ami: AmiFile) -> int:
    try:
        return max(0, int(float(ami.reserved_value("Max_Init_Aggressors") or 0)))
    except ValueError:
        return 0


def run_chain(tx: tuple[Path, Path, dict[str, str]] | None,
              rx: tuple[Path, Path, dict[str, str]] | None, *,
              pad_wave: np.ndarray, h_through: np.ndarray,
              aggressors: list[tuple[np.ndarray, np.ndarray]], bits: np.ndarray,
              dt: float, ui: float, spu: int, periodic: bool) -> AmiResult:
    """Run the transmitter (*tx*) and / or receiver (*rx*) models, each
    ``(library, .ami, overrides)``, on a link (see the module docstring).
    *aggressors* are ``(impulse at this pad, the aggressor's bits)``."""
    from fysa.prelayout.stimulus import nrz
    notes: list[str] = []
    n = len(pad_wave)
    mid = float(np.mean(pad_wave))
    stim = nrz(bits, spu)[:n]
    files = {k: parse_ami(v[1].read_text(encoding="latin-1"))
             for k, v in (("tx", tx), ("rx", rx)) if v is not None}
    params = {k: parameter_string(files[k], v[2])
              for k, v in (("tx", tx), ("rx", rx)) if v is not None}
    libs = {}
    mode: list[str] = []
    messages = []
    try:
        for k, v in (("tx", tx), ("rx", rx)):
            if v is not None:
                libs[k] = load_library(v[0])
        agg_h = [h for h, _ in aggressors]
        # Transmitter: Init on the matrix; its equalised channel row.
        h_tx = np.asarray(h_through, float)
        if "tx" in libs:
            cap = _max_aggressors(files["tx"])
            rows = libs["tx"].init(np.vstack([h_through, *agg_h[:cap]]), dt, ui, params["tx"])
            if files["tx"].init_returns_impulse:
                h_tx = rows[0]
            messages.append(libs["tx"].message)
        # Receiver: Init on the (transmitter-equalised) matrix.
        rx_rows = None
        if "rx" in libs:
            cap = _max_aggressors(files["rx"])
            if len(agg_h) > cap:
                notes.append(f"AMI RX: {len(agg_h)} aggressors, the model takes {cap} in "
                             "AMI_Init")
            rx_rows = libs["rx"].init(np.vstack([h_tx, *agg_h[:cap]]), dt, ui, params["rx"])
            messages.append(libs["rx"].message)
        # The signal at the receiver pad.
        if "tx" in libs:
            tx_lib = libs["tx"]
            if tx_lib.has_getwave and files["tx"].getwave_exists:
                x = _getwave(tx_lib, files["tx"], stim, len(bits), True, notes, "TX")
                ac = _circular(x, h_through, n)
                mode.append("TX GetWave")
            else:
                ac = _circular(stim, h_tx, n)
                mode.append("TX Init")
            for h_a, bits_a in aggressors:
                ac = ac + _circular(nrz(bits_a, spu)[:n], h_a, n)
            # The DC level: the pad's mean (a short PRBS is not balanced, so
            # its mean is not the midpoint) less what the pattern adds to it.
            rx_in = ac + (mid - float(np.mean(ac)))
        else:
            rx_in = np.asarray(pad_wave, float)
        if "rx" in libs and rx_rows is not None:
            rx_lib = libs["rx"]
            if rx_lib.has_getwave and (files["rx"].getwave_exists
                                       or not files["rx"].init_returns_impulse):
                out = _getwave(rx_lib, files["rx"], rx_in, len(bits), periodic, notes, "RX")
                mode.append("RX GetWave")
            else:
                ac = _circular(stim, rx_rows[0], n)
                for k, (_h, bits_a) in enumerate(aggressors[:len(rx_rows) - 1], start=1):
                    ac = ac + _circular(nrz(bits_a, spu)[:n], rx_rows[k], n)
                out = ac + (mid - float(np.mean(ac)))
                mode.append("RX Init")
            imp = rx_rows[0]
        else:
            out, imp = rx_in, h_tx
        return AmiResult(out, ", ".join(mode), imp,
                         " / ".join(params[k] for k in ("tx", "rx") if k in params),
                         "; ".join(m for m in messages if m), notes, rx="rx" in libs)
    finally:
        for lib in libs.values():
            lib.close()


def equalise(lib_path: Path, ami_path: Path, wave: np.ndarray, impulse: np.ndarray,
             bits: np.ndarray, dt: float, ui: float, spu: int, *, periodic: bool,
             overrides: dict[str, str] | None = None) -> AmiResult:
    """A receiver model alone on its pad waveform (:func:`run_chain`)."""
    return run_chain(None, (lib_path, ami_path, dict(overrides or {})), pad_wave=wave,
                     h_through=impulse, aggressors=[], bits=bits, dt=dt, ui=ui, spu=spu,
                     periodic=periodic)
