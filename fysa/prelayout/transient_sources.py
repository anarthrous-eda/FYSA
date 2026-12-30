"""Single-shot and repeating sources for the transient simulator. SI units throughout."""
from __future__ import annotations

import ast
import csv
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from fysa.sim.eye import prbs

Samples = tuple[np.ndarray, np.ndarray]


@dataclass(frozen=True)
class Stimulus:
    """Ideal source levels and 10–90% ramp times. Width is measured between
    the start of the rising edge and the start of the falling edge. Frequency
    is the clock or sine frequency, or the bit rate for PRBS and patterns.
    A pulse occurs once. A pattern repeats, starting at delay_s.
    """
    kind: str = "step"
    low_v: float = 0.0
    high_v: float = 1.0
    delay_s: float = 1e-9
    rise_s: float = 100e-12
    fall_s: float = 100e-12
    width_s: float = 2e-9
    frequency_hz: float = 100e6
    duty: float = 0.5
    phase_deg: float = 0.0
    pattern: str = "01011010"
    order: int = 7
    expression: str = "sin(2*pi*1e8*t)"
    samples: Samples | None = None
    source_ohm: float | None = None


_SCALE = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
          "k": 1e3, "meg": 1e6, "g": 1e9}


def _quantity(token: str, unit: str, scale: float = 1.0) -> float:
    token = token.strip().casefold().replace("μ", "u")
    m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*(meg|[fpnumkg]?)([sv]?)",
                     token)
    if not m or (m[3] and m[3] != unit):
        raise ValueError(f"Expected a value in {unit}, found {token!r}")
    return float(m[1]) * (_SCALE[m[2]] if m[2] or m[3] else scale)


def _check_samples(t, v) -> Samples:
    t, v = np.asarray(t, float), np.asarray(v, float)
    if t.ndim != 1 or v.shape != t.shape or len(t) < 2:
        raise ValueError("A waveform needs at least two time and voltage pairs")
    if not np.all(np.isfinite(t)) or not np.all(np.isfinite(v)):
        raise ValueError("Waveform times and voltages must be finite")
    if np.any(np.diff(t) < 0) or t[-1] <= t[0]:
        raise ValueError("Waveform time must increase")
    return t, v


def read_waveform(path: Path | str) -> Samples:
    """CSV/TSV or whitespace time and voltage, or an explicit SPICE PWL.
    The first two columns are used. Accept SI suffixes, a header such as
    Time [ns],CH1 [mV], and repeated times for vertical transitions.
    No SPICE code or file references are executed.
    """
    raw = Path(path).read_text(encoding="utf-8-sig")
    lines = [s.split("#")[0].strip() for s in raw.splitlines()
             if not s.lstrip().startswith(("*", ";", "//"))]
    lines = [s for s in lines if s]
    text = "\n".join(lines)
    if re.search(r"\bpwl\s*\(", text, re.I):
        matches = re.findall(r"\bpwl\s*\(([^()]*)\)", text, re.I)
        if len(matches) != 1:
            raise ValueError("Supply one complete PWL(time voltage ...) waveform")
        values = re.split(r"[\s,]+", re.sub(r"(?m)^\s*\+\s*", "", matches[0]).strip())
        if len(values) % 2:
            raise ValueError("PWL needs time and voltage pairs")
        return _check_samples([_quantity(s, "s") for s in values[::2]],
                              [_quantity(s, "v") for s in values[1::2]])
    times, volts = [], []
    scales = [1., 1.]
    header = False
    for index, line in enumerate(lines, 1):
        sep = next((c for c in ",;\t" if c in line), None)
        row = next(csv.reader([line], delimiter=sep)) if sep else line.split()
        if len(row) < 2:
            raise ValueError(f"Waveform row {index} needs time and voltage")
        try:
            t = _quantity(row[0], "s", scales[0])
            v = _quantity(row[1], "v", scales[1])
        except ValueError as exc:
            if times or header or not re.search("[a-z]", row[0], re.I) or re.match(
                    r"\s*[0-9+.-]", row[0]):
                raise ValueError(f"Invalid waveform row {index}: {exc}") from exc
            header = True
            for i, unit in enumerate(("s", "v")):
                match = re.search(rf"(?:^|[^a-z])(meg|[fpnumkg]?){unit}\b",
                                  row[i].casefold().replace("μ", "u"))
                if match:
                    scales[i] = _SCALE[match[1]]
            continue
        times.append(t)
        volts.append(v)
    return _check_samples(times, volts)


_OPS: dict[type, Callable] = {
        ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide,
        ast.Pow: np.power, ast.Mod: np.mod, ast.Lt: np.less, ast.LtE: np.less_equal,
        ast.Gt: np.greater, ast.GtE: np.greater_equal, ast.Eq: np.equal, ast.NotEq: np.not_equal}
_FUNCTIONS = {"sin": (np.sin, 1), "cos": (np.cos, 1), "tanh": (np.tanh, 1), "exp": (np.exp, 1),
              "abs": (np.abs, 1), "sqrt": (np.sqrt, 1), "log": (np.log, 1), "floor": (np.floor, 1),
              "minimum": (np.minimum, 2), "maximum": (np.maximum, 2), "where": (np.where, 3)}


def _expression(s: Stimulus, t: np.ndarray) -> np.ndarray:
    """Evaluate a short arithmetic expression over vectors, with no eval, attribute
    access, Python callbacks, user-defined objects, or optional output buffers.
    """
    if len(s.expression) > 1024:
        raise ValueError("Source expression is too long")
    env = {"t": t, "f": s.frequency_hz, "pi": np.pi, "lo": s.low_v, "hi": s.high_v}

    def visit(node: ast.AST):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return visit(node.operand) * (-1. if isinstance(node.op, ast.USub) else 1.)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](visit(node.left), visit(node.right))
        if (isinstance(node, ast.Compare) and len(node.ops) == 1
                and type(node.ops[0]) in _OPS):
            return _OPS[type(node.ops[0])](visit(node.left), visit(node.comparators[0]))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id in _FUNCTIONS:
                fn, argc = _FUNCTIONS[node.func.id]
                if len(node.args) == argc:
                    return fn(*(visit(arg) for arg in node.args))
        raise ValueError("Unsupported source expression. Use t, f, pi, lo, hi and math functions")
    try:
        tree = ast.parse(s.expression.strip(), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 128:
            raise ValueError("Source expression is too complex")
        with np.errstate(all="ignore"):
            return np.broadcast_to(np.asarray(visit(tree.body), float), t.shape).copy()
    except (SyntaxError, OverflowError, TypeError, RecursionError) as exc:
        raise ValueError("Invalid source expression") from exc


def _events(s: Stimulus, duration_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Times and new states of the digital source, before ramping."""
    if s.kind == "step":
        return np.array([0.]), np.array([True])
    if s.kind == "pulse":
        if s.width_s <= 0:
            raise ValueError("Pulse width must be positive")
        return np.array([0., s.width_s]), np.array([True, False])
    if s.frequency_hz <= 0:
        raise ValueError("Frequency or bit rate must be positive")
    count = duration_s * s.frequency_hz
    if count > 1_000_000:
        raise ValueError("Too many stimulus cycles. Shorten the simulation or lower the rate")
    n = max(1, 1 + int(count))
    if s.kind == "clock":
        if not 0. < s.duty < 1.:
            raise ValueError("Duty cycle must be between 0 and 1")
        times = (np.arange(n)[:, None] + np.array([0., s.duty])) / s.frequency_hz
        return times.ravel(), np.tile([True, False], n)
    if s.kind == "prbs":
        bits = prbs(s.order, n)
    elif s.kind == "pattern":
        seq = re.sub(r"[\s_,]", "", s.pattern)
        if not seq or set(seq) - {"0", "1"}:
            raise ValueError("Recorded pattern must contain bits 0 and 1")
        bits = np.resize(np.frombuffer(seq.encode("ascii"), np.uint8) - 48, n)
    else:
        raise ValueError(f"Unknown stimulus {s.kind!r}")
    edges = np.flatnonzero(np.diff(bits, prepend=0))
    return edges / s.frequency_hz, bits[edges].astype(bool)


def _ramp(t: np.ndarray, times: np.ndarray, levels: np.ndarray,
          rise: float, fall: float) -> np.ndarray:
    """Piecewise linear 0..1. A short pulse turns back at its attained level."""
    if not times.size:
        return np.zeros_like(t)
    durations = np.where(levels, rise, fall) / 0.8
    start = np.zeros(len(times))
    if np.any(np.diff(times) < durations[:-1]):
        for j, gap in enumerate(np.diff(times)):
            change = gap / durations[j] if durations[j] > 0 else 1.
            start[j + 1] = min(1., start[j] + change) if levels[j] else max(0., start[j] - change)
    else:
        start[1:] = levels[:-1]
    # np.interp takes the last value at repeated times (a zero-time edge).
    ends = times + np.abs(levels - start) * durations
    ends[:-1] = np.minimum(ends[:-1], times[1:])
    xs = np.column_stack([times, ends]).ravel()
    ys = np.column_stack([start, np.r_[start[1:], float(levels[-1])]]).ravel()
    return np.interp(t, xs, ys, left=0.)


def sample_stimulus(stimulus: Stimulus, t: np.ndarray, *, logic: bool = False) -> np.ndarray:
    """Sample the open-circuit voltage. Time is in seconds. For IBIS,
    logic=True returns command levels before the output buffer's own edge.
    """
    s = stimulus
    if not all(math.isfinite(v) for v in (s.low_v, s.high_v, s.delay_s, s.rise_s,
                                            s.fall_s, s.width_s, s.frequency_hz,
                                            s.duty, s.phase_deg)):
        raise ValueError("Source values must be finite")
    if min(s.rise_s, s.fall_s, s.delay_s) < 0:
        raise ValueError("Delay and edge times cannot be negative")
    x = np.asarray(t, float) - s.delay_s
    if x.ndim != 1 or x.size == 0 or not np.all(np.isfinite(x)):
        raise ValueError("Expected a finite time vector")
    span = s.high_v - s.low_v
    if s.kind == "pwl":
        if s.samples is None:
            raise ValueError("Choose a waveform file")
        times, volts = _check_samples(*s.samples)
        wave = np.interp(x, times, volts)
    elif s.kind == "expression":
        wave = _expression(s, np.maximum(x, 0.))
    elif s.kind == "sine":
        if s.frequency_hz <= 0:
            raise ValueError("Sine frequency must be positive")
        angle = 2 * np.pi * s.frequency_hz * np.maximum(x, 0.) + math.radians(s.phase_deg)
        wave = s.low_v + 0.5 * span * (1. + np.sin(angle))
    else:
        times, levels = _events(s, max(0., float(np.max(x))))
        if logic:
            return _ramp(x, times, levels, 0., 0.).astype(np.int8)
        wave = s.low_v + span * _ramp(x, times, levels, s.rise_s, s.fall_s)
    if not np.all(np.isfinite(wave)):
        raise ValueError("The source produced non-finite voltages")
    if logic:
        return ((wave >= (s.high_v + s.low_v) * 0.5) if span >= 0 else
                (wave <= (s.high_v + s.low_v) * 0.5)).astype(np.int8)
    return wave
