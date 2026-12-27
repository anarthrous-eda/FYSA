"""Cut a 3D model out of a board.

What is taken from the board as it is: the copper of the ground and supply
nets on every layer (planes with their antipads, slots and splits, pours,
pads), their vias, the signal's barrels, pads, back-drilling and trace
widths, and the stackup's dielectrics.

What is redrawn: the signal's own traces. A grid of rectangular cells solves
a trace along an axis well and a slanted one badly, so each trace that leaves
the structure becomes a straight feed line of its width along the nearest
axis, and the whole model is turned so that the turns are as small as they
can be. The feed lines are taken off again after the solve
(:mod:`fysa.solver3d.ports`), so the result is the structure alone and FYSA's
own line models carry on from its centre.

What is left out: other signals' copper and vias (their antipads in the
planes stay), solder mask, copper on the signal's layer nearer to a feed line
than three times its height, the walls' thickness and plating of the barrels.
Copper layers are sheets; to keep the barrel's full length, the thickness of
the inner copper is added to the dielectric gap farthest from any signal
trace (FYSA's own choice).
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from fysa.sim.netgraph import _run_from_trace, build_graph
from fysa.solver3d.mesh import PML_CELLS, C0
from fysa.solver3d.model import Barrel, LinePort, LumpedPort, Model3D, Sheet, Slab

#: Return vias farther than this from the structure are not brought in.
RETURN_REACH_MM = 4.0
MAX_PORTS = 8
_ROUND = 8                                   # quarter-circle segments


class ModelError(ValueError):
    """The structure cannot be made into a 3D model; the text says why."""


@dataclass(frozen=True)
class _Exit:
    net: str
    via: int
    layer_id: int
    x: float
    y: float
    angle: float                             # rad, board frame
    width: float


# --- stackup ------------------------------------------------------------------------

def _heights(board, signal_layers: set[int]) -> tuple[dict[int, float], list[Slab]]:
    """Sheet heights (z up, lowest copper 0) and the dielectrics between."""
    cu = board.stackup.copper
    if len(cu) < 2:
        raise ModelError("A 3D model needs at least two copper layers.")
    gaps = [c.below for c in cu[:-1]]
    if any(g is None or g.thickness_mm <= 0 for g in gaps):
        raise ModelError("A dielectric in the stackup has no thickness.")
    t = [g.thickness_mm for g in gaps]
    inner = sum(c.thickness_mm for c in cu[1:-1])
    free = [i for i in range(len(t)) if cu[i].layer_id not in signal_layers
            and cu[i + 1].layer_id not in signal_layers]
    grow = max(free or range(len(t)), key=lambda i: t[i])
    t[grow] += inner
    z = {cu[-1].layer_id: 0.0}
    for i in range(len(t) - 1, -1, -1):
        z[cu[i].layer_id] = round(z[cu[i + 1].layer_id] + t[i], 6)
    slabs = []
    for i, g in enumerate(gaps):
        h = sum(p.thickness_mm for p in g.plies)
        df = sum(p.thickness_mm * (p.df or 0.0) for p in g.plies) / h
        slabs.append(Slab(z[cu[i + 1].layer_id], z[cu[i].layer_id], g.dk, df))
    return z, slabs


# --- copper -------------------------------------------------------------------------

def _ref_nets(board, exclude: set[str]) -> set[str]:
    return {n for n in board.nets if board.net_role(n) in ("ground", "power")} - exclude


def _to_model(geom, origin, angle_deg: float):
    g = affinity.translate(geom, -origin[0], -origin[1])
    return affinity.rotate(g, -angle_deg, origin=(0, 0)) if angle_deg else g


def _extrude(shape, b: tuple[float, float, float, float], by: float):
    """*shape* clipped to the box and carried on straight past each side:
    the absorbing layer must see copper that does not change across it."""
    x0, y0, x1, y1 = b
    core = shapely.intersection(shape, box(*b))
    parts = [core]
    eps = 1e-4
    for line, fn in (
            (LineString([(x0 + eps, y0), (x0 + eps, y1)]), lambda p, q: box(x0 - by, p, x0 + eps, q)),
            (LineString([(x1 - eps, y0), (x1 - eps, y1)]), lambda p, q: box(x1 - eps, p, x1 + by, q)),
            (LineString([(x0, y0 + eps), (x1, y0 + eps)]), lambda p, q: box(p, y0 - by, q, y0 + eps)),
            (LineString([(x0, y1 - eps), (x1, y1 - eps)]), lambda p, q: box(p, y1 - eps, q, y1 + by))):
        k = 1 if line.coords[0][0] == line.coords[1][0] else 0
        for s in getattr(core.intersection(line), "geoms", [core.intersection(line)]):
            if s.is_empty or s.length < 1e-6:
                continue
            c = sorted(q[k] for q in s.coords)
            parts.append(fn(c[0], c[-1]))
    for cx, sx in ((x0, -1), (x1, 1)):
        for cy, sy in ((y0, -1), (y1, 1)):
            if core.distance(Point(cx, cy)) < 1e-3:
                xa, xb = sorted((cx - sx * eps, cx + sx * by))
                ya, yb = sorted((cy - sy * eps, cy + sy * by))
                parts.append(box(xa, ya, xb, yb))
    return shapely.union_all(parts)


def _simplify(g):
    """Drop detail far below any cell, which would only slow openEMS down."""
    g = g.simplify(0.004)
    polys = [Polygon(q.exterior, [h for h in q.interiors if Polygon(h).area > 0.003])
             for q in getattr(g, "geoms", [g]) if isinstance(q, Polygon) and q.area > 0.003]
    return shapely.union_all(polys) if polys else Polygon()


# --- where the traces leave -----------------------------------------------------------

def _exits(board, net: str, vi: int, lid: int, x: float, y: float, reach: float) -> list[_Exit]:
    out: list[_Exit] = []
    far = max(2.0 * reach, 0.6)

    def add(r, s0: float, d: int) -> None:
        room = r.length - s0 if d > 0 else s0
        if room < 1e-3:
            return
        step = min(far, room)
        px, py = r.point_at(s0 + d * step)
        if math.hypot(px - x, py - y) < 1e-3:
            return
        a = math.atan2(py - y, px - x)
        if any(abs(math.remainder(a - e.angle, 2 * math.pi)) < 0.2 for e in out):
            return
        out.append(_Exit(net, vi, lid, x, y, a, r.width_at(s0 + d * step * 0.99)))

    for tr in board.traces.get((net, lid), ()):
        r = _run_from_trace(tr)
        if r is None:
            continue
        s, dist = r.project(x, y)
        if dist > reach:
            continue
        add(r, s, 1)
        add(r, s, -1)
    return out


def _arrange(exits: Sequence[_Exit], blocked, planes_between, extra_angles: Iterable[float]
             ) -> tuple[float, list[tuple[int, int]], float]:
    """``(model angle rad, (axis, sign) per exit, worst turn rad)``: the
    turn of the model and the axis direction of each feed line with the
    least bending, such that no two feeds and no feed and via collide.
    *blocked(angle, dirs)* tells whether an arrangement collides."""
    dirs = ((0, 1), (1, 1), (0, -1), (1, -1))
    best = None
    quarter = math.pi / 2
    cands = sorted({round(a % quarter, 6) for a in [e.angle for e in exits] + list(extra_angles)})
    for phi in cands or [0.0]:
        # Each exit's two nearest directions are enough to try, and the
        # other two only when nothing else fits.
        opts = []
        for e in exits:
            err = [(abs(math.remainder(e.angle - phi - k * quarter, 2 * math.pi)), k)
                   for k in range(4)]
            opts.append(sorted(err)[:3])
        for pick in itertools.product(*opts):
            worst = max(p[0] for p in pick)
            cost = sum(p[0] ** 2 for p in pick)
            if best is not None and cost >= best[0] - 1e-9:
                continue
            chosen = [dirs[k] for _e, k in pick]
            if blocked(phi, chosen) or planes_between(phi, chosen):
                continue
            best = (cost, phi, chosen, worst)
    if best is None:
        raise ModelError("The traces cannot be led out of the model without crossing another "
                         "via or each other.")
    return best[1], best[2], best[3]


# --- the model --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Post:
    """A plated hole of the signal nets: centre, drill, pad, layers' ends."""
    net: str
    x: float
    y: float
    drill: float
    pad: float
    top: int                                  # layer ids of its first and last layer
    bottom: int
    layers: tuple[int, ...]                   # that need a pad


def _return_posts(board, refs: set[str]) -> list[tuple[float, float, float, int, int]]:
    out = [(v.center.x, v.center.y, v.hole_diameter_mm, v.layer_start, v.layer_end)
           for v in board.extract.vias if board.net_name(v.net_index) in refs]
    cu = board.stackup.copper
    out += [(p.center.x, p.center.y, p.hole_mm, cu[0].layer_id, cu[-1].layer_id)
            for p in board.extract.pads
            if p.is_through_hole and p.hole_mm > 0 and p.is_plated and p.net_index >= 0
            and board.net_name(p.net_index) in refs]
    return out


def _build(board, title: str, posts: Sequence[_Post], exits: Sequence[_Exit], nets: set[str], *,
           lumped: Sequence[tuple[str, str, int, float, float]] = (), smd=(),
           f_max_hz: float, losses: bool, extra_angles: Iterable[float] = (),
           centre: tuple[float, float] | None = None, edges_near: float = 0.0,
           reach_mm: float = 0.0, side_mm: float = 0.0) -> Model3D:
    shapes = board.copper_shapes
    if not shapes:
        raise ModelError("The board's copper is not loaded.")
    n_ports = len(exits) + len(lumped)
    if n_ports == 0:
        raise ModelError("No trace leaves this structure, so there is nothing to connect to.")
    if n_ports > MAX_PORTS:
        raise ModelError(f"The structure has {n_ports} connections; at most {MAX_PORTS} are "
                         "solved at once. Pick fewer nets.")
    st = board.stackup
    order = [c.layer_id for c in st.copper]
    signal_layers = {e.layer_id for e in exits} | {p[2] for p in lumped}
    z, slabs = _heights(board, signal_layers)
    refs = _ref_nets(board, nets)
    notes: list[str] = []
    ox = centre[0] if centre else sum(p.x for p in posts) / len(posts)
    oy = centre[1] if centre else sum(p.y for p in posts) / len(posts)

    # Reference copper around the structure, in the board's frame.
    span = 14.0 + max((math.hypot(p.x - ox, p.y - oy) for p in posts), default=0.0)
    window = box(ox - span, oy - span, ox + span, oy + span)
    ref_cu: dict[int, BaseGeometry] = {}
    for lid in order:
        parts = [g.intersection(window) for (layer, n), g in shapes.items()
                 if layer == lid and n in refs and g.intersects(window)]
        ref_cu[lid] = shapely.union_all(parts) if parts else Polygon()

    def neighbours(lid: int) -> list[int]:
        i = order.index(lid)
        return [order[j] for j in (i - 1, i + 1) if 0 <= j < len(order)]

    def refs_at(lid: int, px: float, py: float) -> list[int]:
        """The layers a trace at the point refers to: the first copper met
        going up and going down, there or over half of the ground around it (a
        trace over a field of antipads still belongs to that plane)."""
        i = order.index(lid)
        around = Point(px, py).buffer(1.5)
        found = []
        for seq in (range(i - 1, -1, -1), range(i + 1, len(order))):
            for j in seq:
                cu_j = ref_cu[order[j]]
                if cu_j.distance(Point(px, py)) <= 1e-3 or (
                        cu_j.intersection(around).area > 0.5 * around.area):
                    found.append(order[j])
                    break
        return found

    # Height of each signal layer over its nearest neighbour sets how far the
    # measuring planes and the driving points have to be.
    h_sig = max(min(abs(z[lid] - z[n]) for n in neighbours(lid)) for lid in signal_layers)
    w_max = max((e.width for e in exits), default=0.0)
    r_post = 0.0
    for p in posts:
        for lid in order:
            d = ref_cu[lid].distance(Point(p.x, p.y))
            if 0 < d < 1.5:
                r_post = max(r_post, d)
    ref_mm = max(1.5, r_post + 2.0 * h_sig, reach_mm)
    margin = max(2.0, 4.0 * h_sig, 1.2 * w_max)

    returns = [r for r in _return_posts(board, refs)
               if any(math.hypot(r[0] - p.x, r[1] - p.y) <= RETURN_REACH_MM for p in posts)
               or (not posts and math.hypot(r[0] - ox, r[1] - oy) <= RETURN_REACH_MM)]

    def turned(px: float, py: float, phi: float) -> tuple[float, float]:
        c, s = math.cos(-phi), math.sin(-phi)
        dx, dy = px - ox, py - oy
        return dx * c - dy * s, dx * s + dy * c

    reach = ref_mm + margin + 2.0

    def corridor(e: _Exit, d: tuple[int, int], phi: float):
        x, y = turned(e.x, e.y, phi)
        a, b = [x, y], [x, y]
        b[d[0]] += d[1] * reach
        return LineString([a, b]).buffer(e.width / 2, cap_style="flat")

    def blocked(phi: float, dirs) -> bool:
        bodies = [corridor(e, d, phi) for e, d in zip(exits, dirs, strict=True)]
        for i, e in enumerate(exits):
            for j in range(i):
                o = exits[j]
                if (o.x, o.y) == (e.x, e.y):
                    if dirs[i] == dirs[j]:
                        return True
                elif o.layer_id == e.layer_id and bodies[i].distance(bodies[j]) < 0.5 * min(
                        e.width, o.width):
                    return True
            for q in posts:
                if (q.x, q.y) != (e.x, e.y) and bodies[i].distance(
                        Point(turned(q.x, q.y, phi))) < q.pad / 2 + 0.05:
                    return True
            for r in returns:
                if bodies[i].distance(Point(turned(r[0], r[1], phi))) < r[2] / 2 + 0.05:
                    return True
        return False

    def crossing(phi: float, dirs) -> bool:
        """Feeds of two layers above each other with no plane between."""
        for i, e in enumerate(exits):
            for j in range(i):
                o = exits[j]
                if o.layer_id == e.layer_id or (o.x, o.y) == (e.x, e.y):
                    continue
                if abs(order.index(o.layer_id) - order.index(e.layer_id)) == 1 and corridor(
                        e, dirs[i], phi).intersection(corridor(o, dirs[j], phi)).area > 0.02:
                    return True
        return False

    if exits:
        phi, dirs, worst = _arrange(exits, blocked, crossing, extra_angles)
    else:
        phi, dirs, worst = 0.0, [], 0.0
    if worst > math.radians(3):
        notes.append(f"A trace leaves the structure at an angle; its feed line is turned by up to "
                     f"{math.degrees(worst):.0f} degrees.")
    deg = math.degrees(phi)

    # --- the box: every port's measuring plane and drive, every post, the return vias
    xs, ys = [], []
    for e, d in zip(exits, dirs, strict=True):
        x, y = turned(e.x, e.y, phi)
        c = [x, y]
        c[d[0]] += d[1] * (ref_mm + margin)
        xs += [x, c[0]]
        ys += [y, c[1]]
        side = max(2.0, 5 * h_sig + e.width / 2, side_mm)
        for v, k in ((ys if d[0] == 0 else xs, 1 - d[0]),):
            v += [c[k] - side, c[k] + side]
    for q in posts:
        x, y = turned(q.x, q.y, phi)
        xs += [x - 2.0, x + 2.0]
        ys += [y - 2.0, y + 2.0]
    for r in returns:
        x, y = turned(r[0], r[1], phi)
        xs += [x - 0.7, x + 0.7]
        ys += [y - 0.7, y + 0.7]
    for _n, _net, _l, lx, ly in lumped:
        x, y = turned(lx, ly, phi)
        xs += [x - 2.0, x + 2.0]
        ys += [y - 2.0, y + 2.0]
    b = (min(xs), min(ys), max(xs), max(ys))
    dk = max(s.dk for s in slabs)
    beyond = (PML_CELLS + 4) * C0 / math.sqrt(dk) / f_max_hz * 1e3 / 10.0

    # --- ports and their reference planes
    ports: list = []
    # Under a feed line, from just inside its measuring plane outwards, the
    # reference is made solid: the line is the model's own and must be uniform.
    solid: dict[int, list] = {lid: [] for lid in order}
    straps: list = []
    for k, (e, d) in enumerate(zip(exits, dirs, strict=True)):
        x, y = turned(e.x, e.y, phi)
        m = [x, y]
        m[d[0]] += d[1] * ref_mm
        c, s = math.cos(phi), math.sin(phi)
        bx, by = ox + m[0] * c - m[1] * s, oy + m[0] * s + m[1] * c
        rl = refs_at(e.layer_id, bx, by)
        if not rl:
            raise ModelError(f"There is no ground or supply copper under or over the trace of "
                             f"{e.net} on {st.layer(e.layer_id).name} "
                             f"{ref_mm:.1f} mm from the structure to refer to.")
        near = min(abs(z[r] - z[e.layer_id]) for r in rl)
        rl = [r for r in rl if abs(z[r] - z[e.layer_id]) <= 8 * near]
        p0, p1 = [x, y], [x, y]
        p0[d[0]] += d[1] * (ref_mm - 0.4)
        p1[d[0]] += d[1] * (ref_mm + margin + 3.0)
        for r in rl:
            solid[r].append(LineString([p0, p1]).buffer(e.width / 2 + 3 * near, cap_style="flat"))
        ports.append(LinePort(f"{e.net} {st.layer(e.layer_id).name} #{k + 1}", e.net, e.layer_id,
                              round(x, 6), round(y, 6), d[0], d[1], e.width,
                              z[e.layer_id], tuple(z[r] for r in rl), e.angle))
    for name, net, lid, lx, ly in lumped:
        rl = refs_at(lid, lx, ly) or sorted(
            (n for n in order if n != lid and ref_cu[n].distance(Point(lx, ly)) < 1.5),
            key=lambda n: abs(z[n] - z[lid]))
        if not rl:
            raise ModelError(f"There is no ground copper near {name} to refer to.")
        r = min(rl, key=lambda n: abs(z[n] - z[lid]))
        x, y = turned(lx, ly, phi)
        hole = next((q for q in posts if (q.x, q.y) == (lx, ly)), None)
        if hole is not None:
            # The barrel is in the way at the pad's centre: the port stands on
            # the pad's ring, and a short strap on the plane's layer brings the
            # plane under it, on the side away from the traces.
            away = [(a, sg) for a in (0, 1) for sg in (1, -1)]
            taken = [d for e, d in zip(exits, dirs, strict=True) if (e.x, e.y) == (lx, ly)]
            crowd = [turned(q.x, q.y, phi) for q in posts if q is not hole]

            def room(d: tuple[int, int], x=x, y=y, crowd=crowd, taken=taken) -> float:
                c = (x + d[1] * (1 - d[0]), y + d[1] * d[0])
                near = min((math.hypot(c[0] - a, c[1] - b_) for a, b_ in crowd), default=9.0)
                return near - (100.0 if d in taken else 0.0)
            d = max(away, key=room)
            ring = 0.485 * hole.pad                     # as far from the barrel as the pad goes
            gap = ref_cu[r].distance(Point(lx, ly))
            a, c = [x, y], [x, y]
            a[d[0]] += d[1] * (ring - 0.01)
            c[d[0]] += d[1] * (max(gap, ring) + 0.3)
            w = max(hole.pad - hole.drill, 0.2) / 2
            solid[r].append(LineString([a, c]).buffer(w / 2, cap_style="flat"))
            straps.append(solid[r][-1])
            pos = [x, y]
            pos[d[0]] += d[1] * ring
            x, y = pos
        ports.append(LumpedPort(name, net, lid, round(x, 6), round(y, 6), z[lid], z[r]))

    # --- copper of each layer
    sheets = []
    feeds = {lid: [corridor(e, d, phi) for e, d in zip(exits, dirs, strict=True)
                   if e.layer_id == lid] for lid in order}
    for c in st.copper:
        lid = c.layer_id
        g = _to_model(ref_cu[lid], (ox, oy), deg)
        if solid[lid]:
            under = shapely.union_all(solid[lid])
            for q in posts:
                under = under.difference(Point(turned(q.x, q.y, phi)).buffer(q.pad / 2 + 0.15))
            g = shapely.union_all([g, under, *(t for t in straps if t in solid[lid])])
        h = min(abs(z[lid] - z[n]) for n in neighbours(lid))
        if feeds[lid]:
            g = g.difference(shapely.union_all([q.buffer(3 * h) for q in feeds[lid]]))
        g = _extrude(_simplify(g), b, beyond)
        own = []
        for q in posts:
            if lid in q.layers and q.pad > 0:
                own.append(Point(turned(q.x, q.y, phi)).buffer(q.pad / 2, _ROUND))
        own += [_to_model(s, (ox, oy), deg) for layer, s in smd if layer == lid]
        if own:
            pads = shapely.union_all(own)
            g = shapely.union_all([g.difference(pads.buffer(0.05)), pads])
        sheets.append(Sheet(lid, c.name, z[lid], g, c.thickness_mm))

    barrels = []
    for q in posts:
        x, y = turned(q.x, q.y, phi)
        barrels.append(Barrel(round(x, 6), round(y, 6), q.drill / 2, z[q.bottom], z[q.top], True))
    far = 0
    for r in returns:
        x, y = turned(r[0], r[1], phi)
        ends = [z[k] for k in (r[3], r[4]) if k in z]
        if len(ends) < 2 or not (b[0] < x < b[2] and b[1] < y < b[3]):
            far += 1
            continue
        barrels.append(Barrel(round(x, 6), round(y, 6), r[2] / 2, min(ends), max(ends)))
    if posts and len(barrels) == len(posts):
        notes.append(f"No ground or supply via within {RETURN_REACH_MM:.0f} mm: the return "
                     "current passes between the planes alone.")
    others = sum(1 for v in board.extract.vias
                 if v.net_index >= 0 and board.net_name(v.net_index) not in refs | nets
                 and b[0] < turned(v.center.x, v.center.y, phi)[0] < b[2]
                 and b[1] < turned(v.center.x, v.center.y, phi)[1] < b[3])
    if others:
        notes.append(f"{others} via{'s' if others > 1 else ''} of other signals nearby left out.")

    # Straight edges of plane openings near the crossing deserve grid lines.
    edges: list[tuple[int, float, int]] = []
    if edges_near > 0:
        for sh in sheets:
            if not any(isinstance(p, LinePort) and sh.z in p.refs for p in ports):
                continue
            edges += _axis_edges(sh.shape, edges_near)
    focus = tuple((*turned(q.x, q.y, phi), q.pad / 2 + 0.1) for q in posts)
    return Model3D(title, tuple(round(v, 4) for v in b), tuple(slabs), tuple(sheets),
                   tuple(barrels), tuple(ports), f_max_hz, ref_mm, tuple(edges), focus, losses,
                   origin=(ox, oy), angle_deg=deg, notes=tuple(notes))


def _axis_edges(shape, near: float) -> list[tuple[int, float, int]]:
    """Copper edges along an axis within *near* of the origin:
    ``(axis, position, side of the copper)``."""
    out: set[tuple[int, float, int]] = set()
    zone = box(-near, -near, near, near)
    for q in getattr(shape, "geoms", [shape]):
        for ring in (q.exterior, *q.interiors):
            pts = np.asarray(ring.coords)
            for p, r in zip(pts, pts[1:], strict=False):
                for a in (0, 1):
                    if abs(p[a] - r[a]) > 2e-3 or abs(p[1 - a] - r[1 - a]) < 0.3:
                        continue
                    if not zone.intersects(LineString([p, r])):
                        continue
                    pos = float(p[a] + r[a]) / 2
                    mid = [0.0, 0.0]
                    mid[1 - a] = float(np.clip(0.0, min(p[1 - a], r[1 - a]) + 0.05,
                                               max(p[1 - a], r[1 - a]) - 0.05))
                    mid[a] = pos + 0.01
                    up = shape.distance(Point(mid)) < 1e-6
                    out.add((a, round(pos, 4), 1 if up else -1))
    return sorted(out)


def _post_of(board, rec: dict) -> _Post:
    """The barrel of a via record of :class:`~fysa.sim.netgraph.NetGraph`,
    with what back-drilling leaves."""
    v = rec["raw"]
    order = [c.layer_id for c in board.stackup.copper]
    keep = [lid for lid in order if lid in rec["kept_layers"]]
    # Which layers have a pad, by the rules of the via pad model
    # (fysa.sim.netgraph): the used ones and the hole's own ends always, the
    # others unless the file or the setting says they were removed.
    gone = set(getattr(v, "unconnected_layer_ids", ()) or ())
    pads = [lid for lid in keep if lid in rec["layers"] or (lid not in gone and (
        rec["unused_pads"] or lid in rec["span"]))]
    return _Post(rec["net"], v.center.x, v.center.y, v.hole_diameter_mm, v.diameter_mm,
                 keep[0], keep[-1], tuple(pads))


def via_group(board, graph, index: int, *, partner_mm: float = 2.0) -> list[dict]:
    """The via record *index* of *graph* and the vias of the graph's other
    nets close enough to couple with it (a differential pair's other via)."""
    me = graph.vias[index]
    out = [me]
    for v in graph.vias:
        if v["net"] != me["net"] and math.hypot(v["x"] - me["x"], v["y"] - me["y"]) <= partner_mm:
            if all(v["net"] != o["net"] for o in out):
                out.append(v)
    return sorted(out[:4], key=lambda v: (v["net"], v["x"], v["y"]))


def via_model(board, vias: Sequence[dict], *, f_max_hz: float = 30e9,
              losses: bool = True) -> Model3D:
    """The model of one via, or of several that couple (a pair's), given as
    via records of :func:`fysa.sim.netgraph.build_graph`. Port order: by via,
    then layer from the top, then direction."""
    if not vias:
        raise ModelError("No via to solve.")
    order = [c.layer_id for c in board.stackup.copper]
    posts = [_post_of(board, v) for v in vias]
    exits: list[_Exit] = []
    for i, (v, p) in enumerate(zip(vias, posts, strict=True)):
        for lid in sorted(v["layers"], key=order.index):
            found = _exits(board, v["net"], i, lid, p.x, p.y, p.pad / 2)
            if not found:
                name = board.stackup.layer(lid).name
                raise ModelError(f"The via of {v['net']} at ({p.x:.2f}, {p.y:.2f}) joins a pin "
                                 f"on {name} with no trace between; such a via-in-pad is not "
                                 "modelled in 3D yet.")
            exits += sorted(found, key=lambda e: round(e.angle, 4))
    if not exits:
        raise ModelError("No trace joins this via.")
    if len(vias) == 1:
        title = f"Via of {vias[0]['net']}"
    else:
        title = "Vias of " + ", ".join(v["net"] for v in vias)
    extra = [math.atan2(b.y - a.y, b.x - a.x) for a, b in itertools.pairwise(posts)]
    return _build(board, f"{title} at ({posts[0].x:.2f}, {posts[0].y:.2f})", posts, exits,
                  {v["net"] for v in vias}, f_max_hz=f_max_hz, losses=losses, extra_angles=extra)


def gap_model(board, net: str, layer_id: int, x: float, y: float, *, angle: float,
              width_mm: float, gap_mm: float = 0.0,
              sides_mm: tuple[float, float] = (math.inf, math.inf), f_max_hz: float = 30e9,
              losses: bool = True) -> Model3D:
    """A straight trace crossing an opening of its reference plane at
    ``(x, y)``, running at *angle* (rad). *sides_mm* is how far a closed
    opening reaches to the left and the right of the trace: the box holds
    the whole of it (up to 12 mm each side), an open split runs through."""
    ex = [_Exit(net, 0, layer_id, x, y, angle + (math.pi if k else 0.0), width_mm)
          for k in (0, 1)]
    return _build(board, f"{net} over a plane opening at ({x:.2f}, {y:.2f})", [], ex, {net},
                  f_max_hz=f_max_hz, losses=losses, centre=(x, y), edges_near=gap_mm + 1.5,
                  reach_mm=gap_mm / 2 + 1.5,
                  side_mm=max((min(v, 12.0) + 1.5 for v in sides_mm if math.isfinite(v)),
                              default=0.0))


def footprint_model(board, designator: str, nets: Sequence[str], *, f_max_hz: float = 30e9,
                    losses: bool = True) -> Model3D:
    """The landing pattern of a connector or other part for *nets*: each pin
    has a 50 ohm port from its pad to the plane on the part's side, and a
    feed line where its trace leaves. The part itself is not modelled."""
    ex = board.extract
    order = [c.layer_id for c in board.stackup.copper]
    ci = next((i for i, c in enumerate(ex.pcb_components) if c.designator == designator), None)
    if ci is None:
        raise ModelError(f"There is no part {designator}.")
    comp = board.component(designator)
    bottom = "bot" in str(comp.side).lower() or str(comp.side).lower().startswith("b.")
    posts, exits, lumped, smd = [], [], [], []
    for pad in ex.pads:
        if pad.component_index != ci or pad.net_index < 0:
            continue
        net = board.net_name(pad.net_index)
        if net not in nets:
            continue
        x, y = pad.center.x, pad.center.y
        side = order[-1] if bottom else order[0]
        if pad.is_through_hole:
            if pad.hole_mm <= 0:
                continue
            found = [e for lid in order for e in _exits(board, net, len(posts), lid, x, y,
                                                        min(pad.width_mm, pad.height_mm) / 2)]
            posts.append(_Post(net, x, y, pad.hole_mm, min(pad.width_mm, pad.height_mm),
                               order[0], order[-1],
                               tuple(lid for lid in order if lid in (order[0], order[-1])
                                     or any(e.layer_id == lid for e in found))))
        else:
            side = pad.layer_id
            found = _exits(board, net, len(smd), side, x, y,
                           max(pad.width_mm, pad.height_mm) / 2)
            w, h = pad.width_mm / 2, pad.height_mm / 2
            smd.append((side, affinity.translate(affinity.rotate(
                box(-w, -h, w, h), pad.rotation_deg, origin=(0, 0)), x, y)))
        exits += found
        lumped.append((f"{designator}.{pad.designator}", net, side, x, y))
    if not lumped:
        raise ModelError(f"{designator} has no pin on the chosen nets.")
    cx = sum(p[3] for p in lumped) / len(lumped)
    cy = sum(p[4] for p in lumped) / len(lumped)
    return _build(board, f"Footprint of {designator}: {', '.join(dict.fromkeys(nets))}", posts,
                  exits, set(nets), lumped=lumped, smd=smd, f_max_hz=f_max_hz, losses=losses,
                  centre=(cx, cy), extra_angles=[0.0])


def graph_for(board, nets: Iterable[str], settings=None):
    """The simulation's own graph of *nets*, for :func:`via_model`."""
    from fysa.sim.netgraph import ViaOptions
    from fysa.sim.settings import SimSettings
    s = settings or SimSettings()
    return build_graph(board, nets, via_options=ViaOptions.from_settings(s), gaps=s.plane_gaps)
