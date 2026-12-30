"""Read one openEMS VTK XML rectilinear-grid dump without a VTK installation.

Only time-domain, point-centred vector data on one Cartesian grid is needed.
VTK can write the values inline or appended, in ASCII, raw or base64. Its
zlib stream has a separately encoded block header and compressed body.
"""
from __future__ import annotations

import base64
import math
import re
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np

from fysa.solver3d.openems import SolverError


def _decode(data: bytes) -> bytes:
    """VTK can base64-encode the byte count and the payload separately."""
    data = b"".join(data.split())
    return b"".join(base64.b64decode(b, validate=True) for b in re.split(rb"(?<==)(?=[^=])", data))


def _binary(buf: bytes, head: np.dtype, compressed: bool, expected: int) -> bytes:
    if not compressed:
        count = int(np.frombuffer(buf, head, count=1)[0])
        if count != expected or len(buf) < head.itemsize + count:
            raise ValueError("invalid binary byte count")
        return buf[head.itemsize:head.itemsize + count]
    n, block, last = map(int, np.frombuffer(buf, head, count=3))
    if not n or not block or last > block or (n - 1) * block + (last or block) != expected:
        raise ValueError("invalid compressed block sizes")
    sizes = np.frombuffer(buf, head, count=n, offset=head.itemsize * 3)
    start = (3 + n) * head.itemsize
    parts = []
    for i, size in enumerate(sizes):
        end = start + int(size)
        limit = last if i == n - 1 and last else block
        inflater = zlib.decompressobj()
        chunk = inflater.decompress(buf[start:end], limit + 1)
        if len(chunk) != limit or not inflater.eof or end > len(buf):
            raise ValueError("incomplete compressed block")
        parts.append(chunk)
        start = end
    return b"".join(parts)


def read_vtr(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return the three axes (file units) and the field as (nz, ny, nx, 3)."""
    try:
        xml = path.read_bytes()
        start = xml.find(b"<AppendedData")
        appended = b""
        if start != -1:
            end = xml.rindex(b"</AppendedData>")
            marker = xml.index(b"_", xml.index(b">", start), end)
            appended = xml[marker + 1:end]
            xml = xml[:marker] + xml[end:]
        root = ET.fromstring(xml)
        app = root.find("AppendedData")
        raw = app is not None and app.get("encoding") == "raw"
        endian = ">" if root.get("byte_order") == "BigEndian" else "<"
        head = np.dtype(endian + {"UInt32": "u4", "UInt64": "u8"}[root.get("header_type", "UInt32")])
        compression = root.get("compressor", "")
        if compression not in ("", "vtkZLibDataCompressor"):
            raise ValueError(f"unsupported VTK compression {compression}")
        piece = root.find("./RectilinearGrid/Piece")
        if piece is None:
            raise ValueError("expected a rectilinear grid")
        ext = list(map(int, piece.attrib["Extent"].split()))
        shape = tuple(ext[i + 1] - ext[i] + 1 for i in (0, 2, 4))
        if min(shape) <= 0 or math.prod(shape) > 12_000_000:
            raise ValueError("unexpected field dimensions")
        offsets = sorted(int(a.attrib["offset"]) for a in root.iter("DataArray")
                         if "offset" in a.attrib)

        def values(node: ET.Element, count: int) -> np.ndarray:
            kind = node.get("format", "ascii")
            dtype = np.dtype(endian + {"Float32": "f4", "Float64": "f8"}[node.attrib["type"]])
            if kind == "ascii":
                a = np.fromstring(node.text or "", sep=" ")
            else:
                if kind == "appended":
                    off = int(node.attrib["offset"])
                    stop = next((v for v in offsets if v > off), len(appended))
                    data = appended[off:stop]
                    if not raw:
                        data = _decode(data)
                elif kind == "binary":
                    data = _decode((node.text or "").encode("ascii"))
                else:
                    raise ValueError(f"unsupported VTK encoding {kind}")
                buf = _binary(data, head, bool(compression), count * dtype.itemsize)
                a = np.frombuffer(buf, dtype)
            if a.size != count or not np.isfinite(a).all():
                raise ValueError("incomplete or non-finite data")
            return a

        coords = piece.findall("./Coordinates/DataArray")
        x, y, z = (values(node, n).astype(float, copy=False)
                   for node, n in zip(coords, shape, strict=True))
        if any(np.any(np.diff(axis) <= 0) for axis in (x, y, z)):
            raise ValueError("invalid coordinates")
        vector = piece.find("./PointData/DataArray[@NumberOfComponents='3']")
        if vector is None:
            raise ValueError("no point vector")
        vec = values(vector, math.prod(shape) * 3)
        return x, y, z, vec.reshape(*shape[::-1], 3).astype(np.float32, copy=False)
    except (OSError, ValueError, KeyError, IndexError, ET.ParseError, zlib.error) as e:
        raise SolverError(f"Cannot read the field dump {path.name}: {e}") from e
