"""Small synthetic boards with a USB, an LVDS or a MIPI link for their tests: a
chip (U1) and, 40 mm away, another (U2) or a connector (J1).

Each leg is one straight trace on the top layer, so its length is exactly what
is asked for.
"""
from __future__ import annotations

from pathlib import Path

from .ddr_board import build, write_board
from .design_builder import DesignBuilder

LENGTH_MM = 40.0
PITCH_MM = 0.3                  # 0.15 mm traces with 0.15 mm between them
PAD_MM = 0.2

USB2 = {"USB_D": ("USB_D_P", "USB_D_N")}
USB3 = {"TX": ("USB_SSTX_P", "USB_SSTX_N"), "RX": ("USB_SSRX_P", "USB_SSRX_N")}
LVDS = {"CLK": ("LVDS_CLK_P", "LVDS_CLK_N"), "D0": ("LVDS_D0_P", "LVDS_D0_N"),
        "D1": ("LVDS_D1_P", "LVDS_D1_N")}
MIPI = {"CLK": ("CSI0_CLK_P", "CSI0_CLK_N"), "D0": ("CSI0_D0_P", "CSI0_D0_N"),
        "D1": ("CSI0_D1_P", "CSI0_D1_N")}


def layout(pairs: dict[str, tuple[str, str]], *, connector: bool = False,
           length_mm: float = LENGTH_MM, extra_mm: dict[str, float] | None = None,
           esd: bool = False, choke: bool = False, term: str = "", term_at_mm: float = 1.0,
           cap: str = "", capped: tuple[str, ...] = ("TX",)):
    """``(parts, tracks, values)``, as :func:`tests.ddr_board.layout`.

    *extra_mm* lengthens a leg, by its net. *esd* puts a protection part D1 5 mm
    from the far end; *choke* a common-mode choke half way, with the nets after
    it named ``_F_P``; *term* a resistor of that value across each pair,
    *term_at_mm* from the far end; *cap* a capacitor in each leg of the pairs in
    *capped*, 10 mm from U1."""
    far = "J1" if connector else "U2"
    parts: dict[str, list[tuple[str, str, float, float]]] = {"U1": [], far: []}
    values = {"U1": "SOC", far: "SOCKET" if connector else "PHY"}
    tracks = []

    def pad(des: str, net: str, x: float, y: float) -> None:
        pads = parts.setdefault(des, [])
        pads.append((str(len(pads) + 1), net, x, y))

    def change(net: str, tail: str) -> str:
        return net[:-2] + tail + net[-2:]
    x = 0.0
    for k, (name, legs) in enumerate(pairs.items()):
        for leg, net in enumerate(legs):
            end = length_mm + (extra_mm or {}).get(net, 0.0)
            at, now = 0.0, net
            pad("U1", net, x, 0.0)
            if cap and name in capped:
                c, new = f"C{2 * k + leg + 1}", change(net, "_C")
                values[c] = cap
                pad(c, now, x, 10.0)
                pad(c, new, x, 10.6)
                tracks.append((now, (x, at), (x, 10.0)))
                at, now = 10.6, new
            if choke:
                part, new, y = f"L{k + 1}", change(net, "_F"), length_mm / 2
                values[part] = "90R"
                pad(part, now, x, y)
                pad(part, new, x, y + 1.0)
                tracks.append((now, (x, at), (x, y)))
                at, now = y + 1.0, new
            tracks.append((now, (x, at), (x, end)))
            pad(far, now, x, end)
            if esd:
                values["D1"] = "ESD"
                pad("D1", now, x, length_mm - 5.0)
            if term:
                values[f"R{k + 1}"] = term
                pad(f"R{k + 1}", now, x, length_mm - term_at_mm)
            x += PITCH_MM
        x += 1.2
    return parts, tracks, values


def pair_design(pairs: dict[str, tuple[str, str]], **how) -> DesignBuilder:
    parts, tracks, values = layout(pairs, **how)
    return build(parts, tracks, values, pad_mm=PAD_MM)


def write_kicad(folder: Path, pairs: dict[str, tuple[str, str]], **how) -> Path:
    parts, tracks, values = layout(pairs, **how)
    return write_board(folder, "pair_link", parts, tracks, values, {}, PAD_MM)
