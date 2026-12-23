"""Touchstone (.sNp) reader and writer.

Vendor models and measured channels arrive as Touchstone files, and the
circuit engine wants S parameters on a known reference, so everything read
is converted to S and kept with its per-port reference impedances.

Supported:

* **Version 1.x** - the option line ``# <unit> <param> <format> R <z0>``
  (defaults ``GHz S MA R 50``), the port count from the ``.sNp`` extension,
  data records wrapping across lines, the 2-port column order
  ``S11 S21 S12 S22`` (every other size is row-major), Y / Z data
  normalised by ``R``, and trailing 2-port noise data (ignored).
* **Version 2.0** - ``[Version]``, ``[Number of Ports]``,
  ``[Two-Port Data Order]``, ``[Number of Frequencies]``, ``[Reference]``
  (per-port, may wrap), ``[Matrix Format]`` (Full, Lower, Upper),
  ``[Network Data]``, ``[End]``; Y / Z data are in siemens / ohms.
  ``[Begin Information]`` blocks and noise data are skipped; mixed-mode
  files are refused.

H and G parameters are refused. Port names come from ``! Port[n] = name``
comments, which the writer also emits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fysa.atomic_write import write_text
from fysa.sim import netparams

_UNITS = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}
_PARAMS = ("S", "Y", "Z")
_FORMATS = ("RI", "MA", "DB")
_PORT_NAME = re.compile(r"^\s*Port\[(\d+)\]\s*=\s*(.*?)\s*$", re.IGNORECASE)
_EXT = re.compile(r"\.s(\d+)p$", re.IGNORECASE)


@dataclass(frozen=True)
class Network:
    """An N-port sweep: S parameters ``(F, N, N)`` referenced to the real
    port impedances *z0* ``(N,)`` at *freqs_hz* ``(F,)``."""
    freqs_hz: np.ndarray
    s: np.ndarray
    z0: np.ndarray
    comments: list[str] = field(default_factory=list)
    ports: list[str] = field(default_factory=list)

    @property
    def n_ports(self) -> int:
        return int(self.s.shape[1])

    def z(self) -> np.ndarray:
        """Z parameters (ohms), ``(F, N, N)``."""
        return netparams.s_to_z(self.s, self.z0)

    def y(self) -> np.ndarray:
        """Y parameters (siemens), ``(F, N, N)``."""
        return netparams.s_to_y(self.s, self.z0)


# --------------------------------------------------------------------------- reading


@dataclass
class _Header:
    """What the option line and keywords say about the data."""
    unit: float = 1e9
    param: str = "S"
    fmt: str = "MA"
    r: float = 50.0
    version: int = 1
    n_ports: int | None = None
    order_21_12: bool | None = None
    n_freqs: int | None = None
    reference: list[float] = field(default_factory=list)
    matrix_format: str = "FULL"


def _parse_option_line(text: str, h: _Header) -> None:
    tokens = text.upper().split()
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in _UNITS:
            h.unit = _UNITS[t]
        elif t in _FORMATS:
            h.fmt = t
        elif t in ("H", "G"):
            raise ValueError(f"Touchstone {t} parameters are not supported")
        elif t in _PARAMS:
            h.param = t
        elif t == "R":
            if i + 1 >= len(tokens):
                raise ValueError("option line: 'R' without a value")
            h.r = float(tokens[i + 1])
            i += 1
        else:
            raise ValueError(f"option line: unrecognised token {t!r}")
        i += 1


def _split_lines(text: str) -> tuple[list[str], list[str]]:
    """Strip comments: returns (content lines, comment texts)."""
    content: list[str] = []
    comments: list[str] = []
    for raw in text.splitlines():
        body, bang, comment = raw.partition("!")
        if bang:
            comments.append(comment.strip())
        if body.strip():
            content.append(body.strip())
    return content, comments


def _record_length(n: int, matrix_format: str) -> int:
    entries = n * n if matrix_format == "FULL" else n * (n + 1) // 2
    return 1 + 2 * entries


def _read_v2_keyword(line: str, lines: list[str], i: int, h: _Header) -> tuple[int, bool]:
    """Handle the keyword on ``lines[i]``. Returns the next line index and
    whether network data starts there."""
    close = line.index("]")
    key = line[1:close].strip().upper()
    arg = line[close + 1:].strip()
    if key == "VERSION":
        if not arg.startswith("2"):
            raise ValueError(f"unsupported Touchstone version {arg!r}")
        h.version = 2
    elif key == "NUMBER OF PORTS":
        h.n_ports = int(arg)
    elif key == "TWO-PORT DATA ORDER":
        order = arg.upper()
        if order not in ("12_21", "21_12"):
            raise ValueError(f"[Two-Port Data Order] must be 12_21 or 21_12, got {arg!r}")
        h.order_21_12 = order == "21_12"
    elif key == "NUMBER OF FREQUENCIES":
        h.n_freqs = int(arg)
    elif key == "NUMBER OF NOISE FREQUENCIES":
        pass
    elif key == "REFERENCE":
        if h.n_ports is None:
            raise ValueError("[Reference] before [Number of Ports]")
        values = [float(v) for v in arg.split()]
        while len(values) < h.n_ports:
            i += 1
            if i >= len(lines) or lines[i].startswith("["):
                raise ValueError("[Reference] has fewer values than ports")
            values += [float(v) for v in lines[i].split()]
        h.reference = values[: h.n_ports]
    elif key == "MATRIX FORMAT":
        fmt = arg.upper()
        if fmt not in ("FULL", "LOWER", "UPPER"):
            raise ValueError(f"unknown [Matrix Format] {arg!r}")
        h.matrix_format = fmt
    elif key == "MIXED-MODE ORDER":
        raise ValueError("mixed-mode Touchstone files are not supported")
    elif key == "BEGIN INFORMATION":
        while i + 1 < len(lines) and not lines[i + 1].upper().startswith("[END INFORMATION"):
            i += 1
        i += 1
    elif key == "NETWORK DATA":
        return i + 1, True
    else:
        raise ValueError(f"unknown Touchstone keyword [{line[1:close]}]")
    return i + 1, False


def _collect_records(lines: list[str], start: int, h: _Header, n: int) -> np.ndarray:
    """Numeric records from *start* until the end, a keyword, or (v1) the
    frequency stepping backwards into noise data. Shape ``(F, record)``."""
    length = _record_length(n, h.matrix_format)
    records: list[list[float]] = []
    buf: list[float] = []
    last_freq = -np.inf
    for line in lines[start:]:
        if line.startswith("["):
            break
        values = [float(v) for v in line.split()]
        if not buf and values and h.version == 1 and values[0] <= last_freq:
            break  # noise parameters follow the network data
        buf += values
        while len(buf) >= length:
            records.append(buf[:length])
            last_freq = buf[0]
            buf = buf[length:]
    if buf:
        raise ValueError(f"incomplete data record: {len(buf)} values left over")
    return np.asarray(records, dtype=float).reshape(-1, length)


def _to_complex(pairs: np.ndarray, fmt: str) -> np.ndarray:
    a, b = pairs[..., 0], pairs[..., 1]
    if fmt == "RI":
        return a + 1j * b
    mag = a if fmt == "MA" else 10.0 ** (a / 20.0)
    return mag * np.exp(1j * np.deg2rad(b))


def _unpack_matrices(values: np.ndarray, n: int, h: _Header) -> np.ndarray:
    """Record values (without frequency) to ``(F, N, N)`` complex."""
    f = values.shape[0]
    c = _to_complex(values.reshape(f, -1, 2), h.fmt)
    if h.matrix_format == "FULL":
        m = c.reshape(f, n, n)
        if n == 2 and h.order_21_12:
            m = m.swapaxes(-1, -2)
        return m
    rows, cols = np.tril_indices(n) if h.matrix_format == "LOWER" else np.triu_indices(n)
    m = np.zeros((f, n, n), dtype=complex)
    m[:, rows, cols] = c
    m[:, cols, rows] = c
    return m


def read_touchstone(path: str | Path, *, n_ports: int | None = None) -> Network:
    """Read a Touchstone 1.x or 2.0 file as S parameters.

    The port count of a version 1 file comes from its ``.sNp`` extension
    unless *n_ports* is given.
    """
    path = Path(path)
    lines, comments = _split_lines(path.read_text(encoding="utf-8", errors="replace"))
    h = _Header()
    seen_option = False
    data_start: int | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#"):
            if not seen_option:  # later option lines are ignored, as the spec says
                _parse_option_line(line[1:], h)
                seen_option = True
            i += 1
        elif line.startswith("["):
            i, starts_data = _read_v2_keyword(line, lines, i, h)
            if starts_data:
                data_start = i
                break
        else:
            data_start = i
            break
    if h.version == 2:
        if data_start is None or h.n_ports is None:
            raise ValueError("Touchstone 2.0 file without [Number of Ports] / [Network Data]")
        n = h.n_ports
        if n == 2 and h.order_21_12 is None:
            raise ValueError("2-port Touchstone 2.0 file without [Two-Port Data Order]")
    else:
        if h.matrix_format != "FULL":
            raise ValueError("[Matrix Format] needs [Version] 2.0")
        n = n_ports if n_ports is not None else _ports_from_name(path)
        h.order_21_12 = True  # version 1 two-ports always list S21 before S12
    records = _collect_records(lines, data_start if data_start is not None else len(lines), h, n)
    if h.n_freqs is not None and records.shape[0] != h.n_freqs:
        raise ValueError(
            f"[Number of Frequencies] says {h.n_freqs}, file has {records.shape[0]}"
        )
    freqs = records[:, 0] * h.unit
    data = _unpack_matrices(records[:, 1:], n, h)
    z0 = np.asarray(h.reference if h.reference else [h.r] * n, dtype=float)
    s = _to_s(data, h, z0)
    return Network(
        freqs_hz=freqs, s=s, z0=z0, comments=comments, ports=_port_names(comments, n)
    )


def _ports_from_name(path: Path) -> int:
    m = _EXT.search(path.name)
    if not m:
        raise ValueError(f"can't tell the port count of {path.name}: expected .sNp")
    return int(m.group(1))


def _to_s(data: np.ndarray, h: _Header, z0: np.ndarray) -> np.ndarray:
    if h.param == "S":
        return data
    if h.version == 1:  # version 1 Y / Z values are normalised to R
        data = data * h.r if h.param == "Z" else data / h.r
    if h.param == "Z":
        return netparams.z_to_s(data, z0)
    return netparams.y_to_s(data, z0)


def _port_names(comments: list[str], n: int) -> list[str]:
    names = [str(k + 1) for k in range(n)]
    for c in comments:
        m = _PORT_NAME.match(c)
        if m and 1 <= int(m.group(1)) <= n:
            names[int(m.group(1)) - 1] = m.group(2)
    return names


# --------------------------------------------------------------------------- writing


def _format_pair(v: complex, fmt: str) -> str:
    if fmt == "RI":
        a, b = v.real, v.imag
    else:
        mag = abs(v)
        a = mag if fmt == "MA" else 20.0 * np.log10(max(mag, 1e-300))
        b = float(np.degrees(np.angle(v)))
    return f"{a: .15e} {b: .15e}"


def _data_lines(freq: float, m: np.ndarray, fmt: str) -> list[str]:
    """One frequency's record: 2-ports on one line (S11 S21 S12 S22), larger
    networks one matrix row per line, at most four pairs per line."""
    n = m.shape[0]
    head = f"{freq:.15g}"
    if n <= 2:
        cells = m.T.ravel() if n == 2 else m.ravel()
        return [head + " " + " ".join(_format_pair(v, fmt) for v in cells)]
    out: list[str] = []
    for r in range(n):
        for c0 in range(0, n, 4):
            text = " ".join(_format_pair(v, fmt) for v in m[r, c0:c0 + 4])
            out.append((head if r == 0 and c0 == 0 else " " * len(head)) + " " + text)
    return out


def write_touchstone(
    path: str | Path,
    network: Network,
    *,
    fmt: str = "RI",
    unit: str = "GHz",
    version: int = 1,
    port_names: list[str] | None = None,
    comments: list[str] | None = None,
) -> None:
    """Write *network* as S parameters in Touchstone *version* 1 or 2.

    *comments* (default: the network's own, minus port-name lines) go at the
    top, followed by ``! Port[n] = name`` lines. Version 1 holds one
    reference impedance for every port, so a network with unequal *z0*
    needs version 2. 2-port data use the ``S11 S21 S12 S22`` order in both
    versions (declared as ``21_12`` in version 2).
    """
    fmt = fmt.upper()
    if fmt not in _FORMATS:
        raise ValueError(f"fmt must be one of {_FORMATS}, got {fmt!r}")
    scale = _UNITS.get(unit.upper())
    if scale is None:
        raise ValueError(f"unit must be one of Hz, kHz, MHz, GHz, got {unit!r}")
    if version not in (1, 2):
        raise ValueError(f"version must be 1 or 2, got {version}")
    n = network.n_ports
    z0 = np.asarray(network.z0, dtype=float)
    if version == 1 and not np.allclose(z0, z0[0]):
        raise ValueError("Touchstone 1 needs equal reference impedances: use version=2")
    names = port_names if port_names is not None else network.ports
    if len(names) != n:
        raise ValueError(f"{len(names)} port names for {n} ports")
    if comments is None:
        comments = [c for c in network.comments if not _PORT_NAME.match(c)]

    out = [f"! {c}" if c else "!" for c in comments]
    out += [f"! Port[{k + 1}] = {name}" for k, name in enumerate(names)]
    if version == 2:
        out.append("[Version] 2.0")
    out.append(f"# {unit} S {fmt} R {z0[0]:.15g}")
    if version == 2:
        out.append(f"[Number of Ports] {n}")
        if n == 2:
            out.append("[Two-Port Data Order] 21_12")
        out.append(f"[Number of Frequencies] {len(network.freqs_hz)}")
        out.append("[Reference] " + " ".join(f"{z:.15g}" for z in z0))
        out.append("[Network Data]")
    for f, m in zip(network.freqs_hz, network.s, strict=True):
        out += _data_lines(float(f) / scale, m, fmt)
    if version == 2:
        out.append("[End]")
    write_text(path, "\n".join(out) + "\n")
