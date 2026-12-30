"""A small synthetic board with an SPI or an SD bus for their tests: a host (U1)
and, 60 mm away, a device (U2) or a card socket (J1).

Each line is one straight trace on the top layer, so its length is exactly what
is asked for. The parts and what they are joined by are otherwise nothing real.
"""
from __future__ import annotations

from pathlib import Path

from .ddr_board import build, write_board
from .design_builder import DesignBuilder

LENGTH_MM = 60.0
SPI = ("SPI_CLK", "SPI_MOSI", "SPI_MISO", "SPI_CS")
QSPI = ("FLASH_SPI_CLK", *(f"FLASH_SPI_IO{k}" for k in range(4)))
SD = ("SD_CLK", "SD_CMD", *(f"SD_DAT{k}" for k in range(4)))
EMMC = ("EMMC_CLK", "EMMC_CMD", *(f"EMMC_DAT{k}" for k in range(8)), "EMMC_DS")


def layout(nets: tuple[str, ...] = SPI, *, socket: bool = False,
           length_mm: float = LENGTH_MM, extra_mm: dict[str, float] | None = None,
           pullup: str = "", series: str = "", open_mm: float = 0.0
           ):
    """*extra_mm* lengthens a net. *pullup* is the value of a resistor to 3V3 on
    each net but the clock; *series* of one in the clock, 2 mm from the host,
    with the net after it named ``_R``. *open_mm* is a break in the clock."""
    far = "J1" if socket else "U2"
    parts: dict[str, list[tuple[str, str, float, float]]] = {"U1": [], far: []}
    values = {"U1": "MCU", far: "SOCKET" if socket else "FLASH"}
    tracks = []

    def pad(des: str, net: str, x: float, y: float) -> None:
        pads = parts.setdefault(des, [])
        pads.append((str(len(pads) + 1), net, x, y))
    for k, net in enumerate(nets):
        x, end, now, at = k * 1.5, length_mm + (extra_mm or {}).get(net, 0.0), net, 0.0
        pad("U1", net, x, 0.0)
        if series and k == 0:
            now, at = net + "_R", 2.6
            values["R99"] = series
            pad("R99", net, x, 2.0)
            pad("R99", now, x, 2.6)
            tracks.append((net, (x, 0.0), (x, 2.0)))
        if open_mm and k == 0:
            tracks.append((now, (x, at), (x, 20.0)))
            at = 20.0 + open_mm
        tracks.append((now, (x, at), (x, end)))
        pad(far, now, x, end)
        if pullup and k:
            values[f"R{k}"] = pullup
            pad(f"R{k}", net, x, 5.0)
            pad(f"R{k}", "+3V3", x + 0.6, 5.0)
    # The host has more pins than the device: that is how it is told apart.
    for k in range(6):
        pad("U1", "GND", -2.0 - k, 0.0)
    pad("U1", "+3V3", -9.0, 0.0)
    return parts, tracks, values


def clocked_design(nets: tuple[str, ...] = SPI, **how) -> DesignBuilder:
    return build(*layout(nets, **how))


def write_kicad(folder: Path, nets: tuple[str, ...] = SPI, **how) -> Path:
    parts, tracks, values = layout(nets, **how)
    return write_board(folder, "clocked_bus", parts, tracks, values, {})
