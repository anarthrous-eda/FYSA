"""A small synthetic board with a PCI Express link for the PCIe tests: a root
(U1) and, 60 mm away, a device (U2) or a slot (J1).

Each leg is one straight trace, broken 10 mm from the end that sends by its
AC coupling capacitor, so its length is exactly what is asked for. The slot's
receive pairs have no capacitor: they are on the card.
"""
from __future__ import annotations

from pathlib import Path

from .ddr_board import build, write_board
from .design_builder import DesignBuilder

LENGTH_MM = 60.0
PITCH_MM = 0.3                  # 0.15 mm traces with 0.15 mm between them
PAD_MM = 0.2


def layout(lanes: int = 2, *, slot: bool = False, caps: bool = True, cap: str = "220nF",
           length_mm: float = LENGTH_MM, extra_mm: dict[str, float] | None = None):
    """``(parts, tracks, values)``, as :func:`tests.ddr_board.layout`.
    *extra_mm* lengthens a leg, by its name without the capacitor's ``_C``."""
    far = "J1" if slot else "U2"
    parts: dict[str, list[tuple[str, str, float, float]]] = {"U1": [], far: []}
    values = {"U1": "ROOT", far: "SLOT" if slot else "SSD"}
    tracks = []

    def pad(des: str, net: str, x: float, y: float) -> None:
        pads = parts.setdefault(des, [])
        pads.append((str(len(pads) + 1), net, x, y))
    x = 0.0
    for lane in range(lanes):
        for way in ("TX", "RX"):
            for leg in "PN":
                net = f"PCIE_{way}{lane}_{leg}"
                end = length_mm + (extra_mm or {}).get(net, 0.0)
                other = net
                if caps and not (slot and way == "RX"):
                    y = 10.0 if way == "TX" else length_mm - 10.6
                    c = f"C{len(values) - 1}"
                    values[c] = cap
                    other = f"PCIE_{way}{lane}_C_{leg}"
                    pad(c, net, x, y)
                    pad(c, other, x, y + 0.6)
                    tracks += [(net, (x, 0.0), (x, y)), (other, (x, y + 0.6), (x, end))]
                else:
                    tracks.append((net, (x, 0.0), (x, end)))
                pad("U1", net, x, 0.0)
                pad(far, other, x, end)
                x += PITCH_MM
            x += 1.2
    for leg in "PN":
        net = f"PCIE_REFCLK_{leg}"
        pad("U1", net, x, 0.0)
        pad(far, net, x, length_mm)
        tracks.append((net, (x, 0.0), (x, length_mm)))
        x += PITCH_MM
    return parts, tracks, values


def pcie_design(lanes: int = 2, **how) -> DesignBuilder:
    parts, tracks, values = layout(lanes, **how)
    return build(parts, tracks, values, pad_mm=PAD_MM)


def write_kicad(folder: Path, lanes: int = 4, **how) -> Path:
    parts, tracks, values = layout(lanes, **how)
    return write_board(folder, "pcie_link", parts, tracks, values,
                       {"PCIE": ["PCIE_*"]}, PAD_MM)
