"""What the viewer shows, worked out without Qt (so it is unit-tested).

The window (:mod:`fysa.viewer.window`) only lays this out: rows of the nets
table, what lies under a click, where the pin markers go, layer colours.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely

from fysa.board import NET_SIGNAL, Board
from fysa.importers.altium.extract import RawPad
from fysa.project_file import ProjectFile
from fysa.tags import ResolvedTags, Suggestion
from fysa.viewer.copper import BoardCopper
from fysa.xnets import ExtendedNet, XnetResult

MULTI_LAYER_PAD_LAYER_ID = 74

# FYPA's physical-layer colours (fypa/viewer/panels/layers.py): the first
# layer in the stackup red, the last blue, inner layers from this cycle.
TOP_COLOUR = "#ff0000"
BOTTOM_COLOUR = "#0000ff"
INNER_CYCLE = (
    "#bc8e00", "#70dbfa", "#00cc66", "#9966ff", "#00ffff", "#800080",
    "#ff00ff", "#808000", "#ffff00", "#808080", "#ffffff", "#800080",
    "#008080", "#c0c0c0",
)


def layer_colour(rank: int, n_layers: int) -> str:
    """Colour of the copper layer at stackup position *rank* (0 = top)."""
    if rank == 0:
        return TOP_COLOUR
    if rank == n_layers - 1:
        return BOTTOM_COLOUR
    return INNER_CYCLE[(rank - 1) % len(INNER_CYCLE)]


@dataclass(frozen=True, slots=True)
class NetRow:
    xnet: str
    tag: str
    nets: str
    series: str
    shunts: str
    length_mm: float
    layers: str
    suggestion: str
    #: Tagged by a net class or a name pattern, not by itself.
    by_rule: bool = False


def routed_length(board: Board, x: ExtendedNet) -> tuple[float, list[int]]:
    """Total routed length of the extended net and the layers it uses."""
    total = 0.0
    used: set[int] = set()
    for (net, lid), runs in board.traces.items():
        if net in x.nets:
            total += sum(t.length_mm for t in runs)
            used.add(lid)
    order = [c.layer_id for c in board.stackup.copper]
    return total, sorted(used, key=lambda lid: order.index(lid) if lid in order else 99)


def net_rows(board: Board, xnets: XnetResult, tags: ResolvedTags,
             suggestions: list[Suggestion]) -> list[NetRow]:
    names = {c.layer_id: c.name for c in board.stackup.copper}
    sugg = {s.xnet: s.reason for s in suggestions}
    rows: list[NetRow] = []
    for x in xnets.xnets:
        length, used = routed_length(board, x)
        rows.append(NetRow(
            xnet=x.name,
            tag=tags.of(x.name) or "",
            nets=", ".join(x.nets),
            series=", ".join(f"{lk.designator} {lk.value_text}".strip() for lk in x.links),
            shunts=", ".join(f"{s.designator} {s.value_text} to {s.to_net}".strip()
                             for s in x.shunts),
            length_mm=length,
            layers=", ".join(names.get(lid, str(lid)) for lid in used),
            suggestion=sugg.get(x.name, ""),
            by_rule=x.name in tags.from_rules,
        ))
    return rows


@dataclass(frozen=True, slots=True)
class PinHit:
    designator: str
    pin: str
    net: str
    x: float
    y: float


def _pad_contains(p: RawPad, x: float, y: float) -> bool:
    if p.custom_outlines:                # its size is only its anchor's
        from fysa.viewer.features import pad_polygon
        return bool(shapely.intersects_xy(pad_polygon(p), x, y))
    a = math.radians(-p.rotation_deg)
    dx, dy = x - p.center.x, y - p.center.y
    lx = dx * math.cos(a) - dy * math.sin(a)
    ly = dx * math.sin(a) + dy * math.cos(a)
    return abs(lx) <= p.width_mm / 2 and abs(ly) <= p.height_mm / 2


def pin_at(board: Board, layer_id: int, x: float, y: float) -> PinHit | None:
    """The component pin whose pad on *layer_id* covers ``(x, y)``."""
    comps = board.extract.pcb_components
    for p in board.extract.pads:
        if p.component_index < 0:
            continue
        if p.layer_id not in (layer_id, MULTI_LAYER_PAD_LAYER_ID):
            continue
        if _pad_contains(p, x, y):
            return PinHit(designator=comps[p.component_index].designator,
                          pin=p.designator, net=board.net_name(p.net_index),
                          x=p.center.x, y=p.center.y)
    return None


def pin_markers(board: Board, project: ProjectFile) -> list[tuple[float, float, str]]:
    """``(x, y, role)`` of every pin with a driver / receiver role."""
    roles = {(r.designator, r.pin): r.role for r in project.pin_roles}
    out: list[tuple[float, float, str]] = []
    if not roles:
        return out
    comps = board.extract.pcb_components
    seen: set[tuple[str, str]] = set()
    for p in board.extract.pads:
        if p.component_index < 0:
            continue
        key = (comps[p.component_index].designator, p.designator)
        if key in roles and key not in seen:
            seen.add(key)
            out.append((p.center.x, p.center.y, roles[key]))
    return out


def xnet_bounds(copper: BoardCopper, x: ExtendedNet
                ) -> tuple[float, float, float, float] | None:
    geoms = [g for (_, n), g in copper.shapes.items() if n in x.nets]
    if not geoms:
        return None
    b = shapely.total_bounds(geoms)
    pad = max(b[2] - b[0], b[3] - b[1]) * 0.1 + 1.0
    return (float(b[0] - pad), float(b[1] - pad), float(b[2] + pad), float(b[3] + pad))


def signals_in_box(board: Board, xnets: XnetResult, layers: list[int],
                   box: tuple[float, float, float, float], touching: bool) -> list[str]:
    """The signals a selection *box* (two corners, mm) takes by their traces
    on *layers*: with *touching* each one with a trace it reaches, else only
    those whose traces are wholly inside. Vias, pads, planes and poured copper
    do not count, and power and ground are left out."""
    lines, half, owner = [], [], []
    for i, x in enumerate(xnets.xnets):
        for net in x.nets:
            if board.net_role(net) != NET_SIGNAL:
                continue
            for lid in layers:
                for run in board.traces.get((net, lid), ()):
                    for s in run.segments:
                        lines.append(shapely.LineString([(p.x, p.y) for p in s.points()]))
                        half.append(s.width_mm / 2)
                        owner.append(i)
    if not lines:
        return []
    x0, x1 = sorted((box[0], box[2]))
    y0, y1 = sorted((box[1], box[3]))
    w, who = np.array(half), np.array(owner)
    if touching:
        taken = np.unique(who[shapely.distance(lines, shapely.box(x0, y0, x1, y1)) <= w])
    else:
        b = shapely.bounds(lines)
        out = ((b[:, 0] - w < x0) | (b[:, 1] - w < y0) | (b[:, 2] + w > x1) | (b[:, 3] + w > y1))
        taken = np.setdiff1d(who, who[out])
    return [xnets.xnets[i].name for i in taken]


def describe_net(board: Board, net: str) -> str:
    """One line for a non-signal net the user clicked."""
    role = board.net_role(net)
    if role == NET_SIGNAL:
        return net
    return f"{net} ({role} net; not part of a signal)"


def trace_width_at(board: Board, layer_id: int, net: str, x: float, y: float) -> float | None:
    """Width of *net*'s trace on *layer_id* under ``(x, y)``, if a trace
    (not a pad or pour) is there."""
    best: float | None = None
    for t in board.traces.get((net, layer_id), ()):
        for s in t.segments:
            pts = s.points(step_deg=15.0)
            for (ax, ay), (bx, by) in zip(((p.x, p.y) for p in pts),
                                          ((p.x, p.y) for p in pts[1:]), strict=False):
                dx, dy = bx - ax, by - ay
                ll = dx * dx + dy * dy
                u = 0.0 if ll == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ll))
                d = math.hypot(ax + u * dx - x, ay + u * dy - y)
                if d <= s.width_mm / 2 + 1e-6 and (best is None or s.width_mm < best):
                    best = s.width_mm
    return best


@dataclass(frozen=True, slots=True)
class HoverInfo:
    net: str
    role: str
    layer: str
    layer_id: int
    xnet: str | None
    tag: str | None
    pin: PinHit | None
    width_mm: float | None

    def text(self, z0: float | None = None) -> str:
        lines = [f"{self.net or '(no net)'}" + ("" if self.role == NET_SIGNAL
                                                 else f"  ({self.role})")]
        if self.xnet and self.xnet != self.net:
            lines.append(f"Signal {self.xnet}")
        if self.tag:
            lines.append(self.tag.capitalize())
        lines.append(f"Layer {self.layer}")
        if self.pin is not None:
            lines.append(f"Pin {self.pin.designator}.{self.pin.pin}")
        if self.width_mm is not None:
            w = f"Trace {self.width_mm:.4g} mm"
            if z0 is not None:
                w += f", Z0 {z0:.1f} Ω"
            lines.append(w)
        return "\n".join(lines)


def hover_info(board: Board, copper: BoardCopper, layers: list[int], x: float, y: float,
               xnets: XnetResult | None = None, tags: ResolvedTags | None = None
               ) -> HoverInfo | None:
    """What lies under ``(x, y)`` on the first of *layers* (top first) that
    has copper there."""
    for lid in layers:
        net = copper.net_at(lid, x, y)
        if net is None:
            continue
        xn = None
        if xnets is not None and net:
            try:
                xn = xnets.of(net).name
            except KeyError:
                xn = None
        name = (board.stackup.layer(lid).name if board.stackup.has_layer(lid) else str(lid))
        return HoverInfo(net=net, role=board.net_role(net) if net else "",
                         layer=name, layer_id=lid, xnet=xn,
                         tag=tags.of(xn) if tags is not None and xn else None,
                         pin=pin_at(board, lid, x, y),
                         width_mm=trace_width_at(board, lid, net, x, y) if net else None)
    return None
