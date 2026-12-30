"""What the checks read the board through: its copper, which nets are which,
the routing of a net, and how a finding is written down. Everything is
worked out once, when a check first asks for it."""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from functools import cached_property

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.board import NET_GROUND, NET_POWER, NET_SIGNAL, Board, Component
from fysa.boardcheck import parts as pk
from fysa.boardcheck.groups import CRITICAL, PAIR, SENSITIVE, HsPair, NetGroups, sort_nets
from fysa.boardcheck.model import FAIL, WARN, CheckResult, Finding
from fysa.boardcheck.route import Edge, Route, build_route
from fysa.boardcheck.rules import rule
from fysa.boardcheck.setup import CheckSetup
from fysa.coupling import Seg, _overlap
from fysa.return_path import RefCopper
from fysa.sim.models import ModelSet
from fysa.sim.settings import SimSettings
from fysa.viewer.fypa_copies.via_kinds import via_layer_span

XY = tuple[float, float]

#: Holes in the reference larger than this count as its edge, not a hole (mm²).
HOLE_MM2 = 20.0
#: Copper is cut into squares this size, so a trace is held against the
#: copper near it and not a whole plane.
_TILE_MM = 10.0
_COS = math.cos(math.radians(15.0))
#: Signal speed used where the field solver can't place a trace (ps/mm).
_DELAY_PS_MM = 6.7


def line_of(points: Sequence[XY]) -> shapely.LineString:
    return shapely.LineString(points)


def polygons(g: BaseGeometry) -> list[shapely.Polygon]:
    return [p for p in shapely.get_parts(g) if p.geom_type == "Polygon" and not p.is_empty]


class Tiles:
    """A large shape cut into squares."""

    def __init__(self, shape: BaseGeometry) -> None:
        cut: list[BaseGeometry] = []
        if not shape.is_empty:
            x0, y0, x1, y1 = shape.bounds
            for i in range(int((x1 - x0) // _TILE_MM) + 1):
                xa = x0 + i * _TILE_MM
                strip = shapely.make_valid(
                    shapely.clip_by_rect(shape, xa, y0, xa + _TILE_MM, y1))
                for j in range(int((y1 - y0) // _TILE_MM) + 1):
                    ya = y0 + j * _TILE_MM
                    t = shapely.make_valid(
                        shapely.clip_by_rect(strip, xa, ya, xa + _TILE_MM, ya + _TILE_MM))
                    if not t.is_empty and t.area > 0:
                        cut.append(t)
        self.parts = cut
        self.tree = STRtree(cut)

    def on(self, g: BaseGeometry) -> BaseGeometry:
        """The part of *g* on the shape."""
        hits = self.tree.query(g, predicate="intersects")
        if not len(hits):
            return shapely.GeometryCollection()
        return shapely.union_all([g.intersection(self.parts[i]) for i in hits])

    def at(self, x: float, y: float) -> bool:
        return bool(len(self.tree.query(shapely.Point(x, y), predicate="intersects")))


class Neighbour:
    """Two traces that run side by side: all their stretches together."""

    def __init__(self, a: str, b: str) -> None:
        self.a, self.b = a, b
        self.run = 0.0
        #: ``(gap, length, segment of a, a0, a1, v0, v1)``
        self.stretches: list[tuple] = []

    @property
    def tightest(self) -> tuple:
        return min(self.stretches, key=lambda s: s[0])


class Context:
    def __init__(self, board: Board, project, xnets, copper, setup: CheckSetup,
                 say: Callable[[str], None] = lambda _m: None, coupling=None) -> None:
        self.board, self.project, self.xnets, self.copper = board, project, xnets, copper
        self.setup = setup
        self.say = say
        self._coupling = coupling
        self.settings = SimSettings.from_dict(project.sim_settings)
        self.models = ModelSet.from_dict(project.models)
        self.kinds = pk.part_kinds(board, setup.parts)
        self.groups: NetGroups = sort_nets(board, project, xnets, self.kinds, setup.nets)
        self.xnet_of = {n: x.name for x in xnets.xnets for n in x.nets}
        self.by_xnet = {x.name: x for x in xnets.xnets}
        self.layer_name = {c.layer_id: c.name for c in board.stackup.copper}
        self.order = [c.layer_id for c in board.stackup.copper]
        self._routes: dict[str, Route] = {}
        self._tiles: dict[tuple, Tiles] = {}
        self._delay: dict[tuple[int, float], float] = {}
        self._cover: dict[tuple, BaseGeometry] = {}

    # --- limits and findings --------------------------------------------------------------

    def limit(self, rule_id: str, key: str) -> float:
        """A limit that is always set."""
        v = self.setup.limit(rule_id, key)
        if v is None:
            raise ValueError(f"{rule_id}.{key} is not set")
        return v

    def status(self, rule_id: str, key: str | None = None) -> str:
        """A fail only against a published limit, or the user's own."""
        if key is None:
            return FAIL if rule(rule_id).sourced else WARN
        return FAIL if self.setup.is_yours(rule_id, key) \
            or self.setup.default(rule_id, key).sourced else WARN

    def source(self, rule_id: str, key: str | None = None) -> str:
        if key is None:
            return rule(rule_id).source or "FYSA's own rule, no published source"
        return "Yours" if self.setup.is_yours(rule_id, key) \
            else self.setup.default(rule_id, key).source

    def finding(self, rule_id: str, key: str | None, nets: Iterable[str], at: XY, measured: str,
                limit: str, detail: str = "", *, layers: Iterable[int] = (),
                parts: Iterable[str] = (), spots: Sequence[XY] = (),
                lines: Sequence[Sequence[XY]] = (), badness: float = 0.0,
                status: str | None = None) -> Finding:
        rest = [p for p in spots if p != at]
        return Finding(rule_id, status or self.status(rule_id, key), tuple(dict.fromkeys(nets)),
                       at[0], at[1], measured, limit, self.source(rule_id, key), detail,
                       tuple(dict.fromkeys(parts)),
                       tuple(self.layer_name.get(k, str(k)) for k in dict.fromkeys(layers)),
                       [at, *rest], [tuple(x) for x in lines], badness)

    def fingerprint(self, f: Finding) -> str:
        """The copper within 1.5 mm of the finding's first places, as text that
        changes when the copper does."""
        h = hashlib.sha1()
        for x, y in f.spots[:20]:
            box = (x - 1.5, y - 1.5, x + 1.5, y + 1.5)
            for lid in self.order:
                tree, nets, geoms = self._shape_tree(lid)
                for i in sorted(tree.query(shapely.box(*box)), key=lambda k: nets[k]):
                    cut = shapely.clip_by_rect(geoms[i], *box)
                    if cut.area > 1e-4:
                        c = cut.centroid
                        h.update(f"{lid}|{nets[i]}|{cut.area:.3f}|{cut.length:.2f}|"
                                 f"{c.x - x:.2f}|{c.y - y:.2f}\n".encode())
        return h.hexdigest()[:16]

    # --- nets --------------------------------------------------------------------------------

    @property
    def pairs(self) -> list[HsPair]:
        return self.groups.pairs

    @cached_property
    def pair_of(self) -> dict[str, HsPair]:
        return {n: p for p in self.pairs
                for x in (p.p, p.n) for n in self.by_xnet[x].nets}

    def _nets(self, group: str) -> list[str]:
        return [n for x in self.groups.names(group) for n in self.by_xnet[x].nets]

    @cached_property
    def pair_nets(self) -> list[str]:
        return self._nets(PAIR)

    @cached_property
    def critical_nets(self) -> list[str]:
        return self._nets(CRITICAL)

    @cached_property
    def sensitive_nets(self) -> list[str]:
        return self._nets(SENSITIVE)

    @cached_property
    def fast_nets(self) -> list[str]:
        """High-speed pairs and critical nets, those with trace."""
        return [n for n in [*self.pair_nets, *self.critical_nets] if n in self.segs]

    def role(self, net: str) -> str:
        return self.board.net_role(net) if net else ""

    # --- parts --------------------------------------------------------------------------------

    @cached_property
    def fitted(self) -> list[Component]:
        return [c for c in self.board.components if c.fitted]

    def parts_of(self, kind: str) -> list[Component]:
        return [c for c in self.fitted if self.kinds.get(c.designator) == kind]

    @cached_property
    def _body(self) -> dict[str, BaseGeometry]:
        raw = {c.designator: i for i, c in enumerate(self.board.extract.pcb_components)}
        own: dict[int, list[BaseGeometry]] = defaultdict(list)
        for b in getattr(self.board.extract, "component_bodies", ()) or ():
            if len(b.outline) >= 3:
                own[b.component_index].append(shapely.Polygon([(p.x, p.y) for p in b.outline]))
        out = {}
        for c in self.board.components:
            pads = self.pads_of.get(c.designator, [])
            shapes = [*own.get(raw.get(c.designator, -1), []), *(g for _p, _n, g in pads)]
            if shapes:
                out[c.designator] = shapely.make_valid(
                    shapely.union_all([shapely.make_valid(s) for s in shapes])).convex_hull
        return out

    def body(self, designator: str) -> BaseGeometry | None:
        """A part seen from above: its body and pads, filled in."""
        return self._body.get(designator)

    def side(self, c: Component) -> int:
        """The outer copper layer the part sits on."""
        pins = [p.layer_id for p in c.pins if p.layer_id in (self.order[0], self.order[-1])]
        if pins:
            return pins[0]
        return self.order[-1] if "BOT" in c.side.upper() or c.side.startswith("B.") \
            else self.order[0]

    def joined_parts(self, x: str) -> tuple[str, ...]:
        """The chips, connectors and unknown parts a signal joins."""
        nets = set(self.by_xnet[x].nets)
        return tuple(sorted(p.designator for p in self.fitted
                            if self.kinds[p.designator] in (pk.CHIP, pk.CONNECTOR, pk.OTHER)
                            and nets & p.nets))

    # --- pads and vias --------------------------------------------------------------------------

    @cached_property
    def pads(self) -> list[tuple]:
        """``(raw pad, net, shape, designator)`` of every copper pad."""
        from fysa.geometry.altium_geometry import _pad_outer_shape
        comps = self.board.extract.pcb_components
        out = []
        for p in self.board.extract.pads:
            if not p.is_plated and p.is_through_hole:
                continue
            g = _pad_outer_shape(p)
            if g is None or g.is_empty:
                continue
            net = self.board.net_name(p.net_index) if p.net_index >= 0 else ""
            des = comps[p.component_index].designator if 0 <= p.component_index < len(comps) else ""
            out.append((p, net, g, des))
        return out

    @cached_property
    def pads_of(self) -> dict[str, list[tuple]]:
        """Designator -> its ``(raw pad, net, shape)``."""
        out: dict[str, list[tuple]] = defaultdict(list)
        for p, net, g, des in self.pads:
            if des:
                out[des].append((p, net, g))
        return out

    @cached_property
    def pads_on_net(self) -> dict[str, list[tuple]]:
        out: dict[str, list[tuple]] = defaultdict(list)
        for p, net, g, des in self.pads:
            if net:
                out[net].append((p, g, des))
        return out

    def pad_on(self, pad, lid: int) -> bool:
        return pad.is_through_hole or pad.layer_id == lid or pad.layer_id not in self.layer_name

    @cached_property
    def vias(self) -> dict[str, list[tuple]]:
        """Net -> its ``(via, layers it passes through)``."""
        out: dict[str, list[tuple]] = defaultdict(list)
        for v in self.board.extract.vias:
            if v.net_index >= 0 and (net := self.board.net_name(v.net_index)):
                out[net].append((v, via_layer_span(v.layer_start, v.layer_end, self.order)))
        return out

    @cached_property
    def ground_vias(self) -> list[tuple[float, float, set[int]]]:
        """Vias and plated holes of the ground nets: x, y, layers."""
        out = [(v.center.x, v.center.y, set(span)) for net, vs in self.vias.items()
               if self.role(net) == NET_GROUND for v, span in vs]
        out += [(p.center.x, p.center.y, set(self.order)) for p, net, _g, _d in self.pads
                if p.is_through_hole and self.role(net) == NET_GROUND]
        return out

    # --- traces ------------------------------------------------------------------------------------

    @cached_property
    def segs(self) -> dict[str, list[Seg]]:
        """Net -> its trace as straight pieces."""
        out: dict[str, list[Seg]] = defaultdict(list)
        for (net, lid), runs in self.board.traces.items():
            if lid not in self.layer_name:
                continue
            for t in runs:
                for s in t.segments:
                    pts = s.points(step_deg=15.0)
                    for p, q in zip(pts, pts[1:], strict=False):
                        if math.hypot(q.x - p.x, q.y - p.y) > 1e-6:
                            out[net].append(Seg(net, self.xnet_of.get(net, net), lid, p.x, p.y,
                                                q.x, q.y, s.width_mm))
        return out

    @cached_property
    def _seg_trees(self) -> dict[int, tuple[STRtree, list[Seg]]]:
        by: dict[int, list[Seg]] = defaultdict(list)
        for net, segs in self.segs.items():
            if self.role(net) == NET_SIGNAL:
                for s in segs:
                    by[s.layer_id].append(s)
        return {lid: (STRtree(shapely.linestrings(
            np.array([[(s.ax, s.ay), (s.bx, s.by)] for s in segs]))), segs)
            for lid, segs in by.items()}

    def width(self, net: str) -> float:
        """The width most of the net is routed at (mm)."""
        by: dict[float, float] = defaultdict(float)
        for s in self.segs.get(net, ()):
            by[round(s.width_mm, 4)] += s.length
        return max(by, key=lambda w: by[w]) if by else 0.0

    def neighbours(self, nets: Iterable[str], reach: Callable[[Seg], float],
                   want: Callable[[str, str], bool], *, step: int = 0
                   ) -> dict[tuple[str, str], Neighbour]:
        """Signal traces parallel to those of *nets* with less than
        ``reach(segment)`` between them, by extended nets ``(a, b)``. *step*
        1: on the copper layer below, their distance then being between
        centres."""
        out: dict[tuple[str, str], Neighbour] = {}
        for net in nets:
            for a in self.segs.get(net, ()):
                i = self.order.index(a.layer_id)
                for j in ([i] if not step else [i - 1, i + 1]):
                    if not 0 <= j < len(self.order) or self.order[j] not in self._seg_trees:
                        continue
                    tree, segs = self._seg_trees[self.order[j]]
                    far = reach(a)
                    line = shapely.LineString([(a.ax, a.ay), (a.bx, a.by)])
                    for k in tree.query(line, predicate="dwithin", distance=far + 3 * a.width_mm):
                        b = segs[k]
                        if b.xnet == a.xnet or not want(a.xnet, b.xnet):
                            continue
                        got = _overlap(a, b, _COS)
                        if got is None:
                            continue
                        length, dist, a0, a1, v0, v1 = got
                        gap = dist if step else dist - (a.width_mm + b.width_mm) / 2
                        if gap >= far or (not step and gap <= 0):
                            continue
                        n = out.get((a.xnet, b.xnet))
                        if n is None:
                            n = out[(a.xnet, b.xnet)] = Neighbour(a.xnet, b.xnet)
                        n.run += length
                        n.stretches.append((gap, length, a, a0, a1, v0, v1))
        return out

    # --- the copper beside a trace ----------------------------------------------------------------

    @cached_property
    def ref(self) -> RefCopper:
        return RefCopper(self.board, self.copper)

    def beside(self, lid: int) -> list[int]:
        i = self.order.index(lid)
        return [self.order[j] for j in (i - 1, i + 1) if 0 <= j < len(self.order)]

    def _tile(self, lid: int, ground: bool) -> Tiles | None:
        items = [g for n, g in self.ref.by_layer.get(lid, ())
                 if not ground or self.role(n) == NET_GROUND]
        if not items:
            return None
        key = (lid, ground)
        if key not in self._tiles:
            self._tiles[key] = Tiles(shapely.union_all(items) if ground else self.ref.union[lid])
        return self._tiles[key]

    def has_ref(self, lid: int, x: float, y: float) -> bool:
        t = self._tile(lid, False)
        return t is not None and t.at(x, y)

    def covered(self, lid: int, line: BaseGeometry, ground: bool = False) -> BaseGeometry:
        """The part of *line*, on layer *lid*, with reference copper on a
        layer beside it."""
        parts = [t.on(line) for nb in self.beside(lid) if (t := self._tile(nb, ground)) is not None]
        return shapely.union_all(parts) if parts else shapely.GeometryCollection()

    def cover(self, net: str) -> tuple[float, float]:
        """``(length with reference copper beside it, length)`` of a net."""
        on = total = 0.0
        for lid, segs in self.segs_by_layer(net).items():
            line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
            total += line.length
            on += min(self.covered_net(net, lid).length, line.length)
        return on, total

    def covered_net(self, net: str, lid: int) -> BaseGeometry:
        key = (net, lid)
        if key not in self._cover:
            segs = self.segs_by_layer(net)[lid]
            line = shapely.MultiLineString([[(s.ax, s.ay), (s.bx, s.by)] for s in segs])
            self._cover[key] = self.covered(lid, line)
        return self._cover[key]

    def segs_by_layer(self, net: str) -> dict[int, list[Seg]]:
        out: dict[int, list[Seg]] = defaultdict(list)
        for s in self.segs.get(net, ()):
            out[s.layer_id].append(s)
        return out

    def height(self, lid: int, x: float, y: float) -> float | None:
        """Distance from the trace layer to the nearest layer with reference
        copper at ``(x, y)`` (mm); None: no layer has any."""
        i = self.order.index(lid)
        best = None
        for way in (range(i - 1, -1, -1), range(i + 1, len(self.order))):
            for j in way:
                if self.has_ref(self.order[j], x, y):
                    h = self.board.stackup.dielectric_between(lid, self.order[j])
                    best = h if best is None else min(best, h)
                    break
        return best

    def seg_height(self, s: Seg) -> float:
        """:meth:`height` under the middle of a segment; with no copper
        anywhere, the distance to the layer beside it."""
        h = self.height(s.layer_id, (s.ax + s.bx) / 2, (s.ay + s.by) / 2)
        if h is not None:
            return h
        return min((self.board.stackup.dielectric_between(s.layer_id, nb)
                    for nb in self.beside(s.layer_id)), default=0.2)

    def _shape_tree(self, lid: int) -> tuple[STRtree, list[str], list[BaseGeometry]]:
        cache = self.__dict__.setdefault("_shape_trees", {})
        if lid not in cache:
            nets = [n for (k, n) in self.copper.shapes if k == lid]
            geoms = [self.copper.shapes[(lid, n)] for n in nets]
            cache[lid] = (STRtree(geoms), nets, geoms)
        return cache[lid]

    # --- timing -------------------------------------------------------------------------------------

    def delay_ps_mm(self, lid: int, width: float) -> float:
        key = (lid, round(width, 3))
        if key not in self._delay:
            from fysa.solver2d.board_xsec import trace_impedance
            try:
                self._delay[key] = trace_impedance(self.board.stackup, *key).delay_ps_per_mm
            except Exception:  # noqa: BLE001 - an odd section only loses accuracy here
                self._delay[key] = _DELAY_PS_MM
        return self._delay[key]

    def edge_delay_ps(self, e: Edge) -> float:
        if e.kind == "trace":
            return e.length_mm * self.delay_ps_mm(e.layer_id, e.width_mm)
        return e.length_mm * _DELAY_PS_MM

    def rise_ps(self, xnet: str) -> float:
        """The edge the signal is taken to have: its driver's model, its
        interface's, else the Simulation tab's."""
        from fysa import profiles as prof
        nets = set(self.by_xnet[xnet].nets)
        own = [r for c in self.fitted for p in c.pins if p.net in nets
               and (r := self.models.rise_s(c.designator, p.designator))]
        if own:
            return min(own) * 1e12
        pair = next((p for p in self.pairs if xnet in (p.p, p.n)), None)
        q = prof.get(pair.interface) if pair is not None else None
        return (q.tx_rise_s if q is not None and q.tx_rise_s else self.settings.rise_s) * 1e12

    def route(self, xnet: str) -> Route:
        if xnet not in self._routes:
            self._routes[xnet] = build_route(self.board, self.by_xnet[xnet], self.settings)
        return self._routes[xnet]

    # --- from a pad to the plane ------------------------------------------------------------------------

    def on_pour(self, net: str, lid: int, pad: BaseGeometry) -> bool:
        """Whether the pad meets an area of copper there, not just a trace:
        what is left near it of copper 0.6 mm wide, other pads aside."""
        g = self.copper.shapes.get((lid, net))
        if g is None:
            return False
        near = shapely.make_valid(shapely.clip_by_rect(g, *pad.buffer(1.0).bounds))
        mine = [p for p in polygons(near) if p.intersects(pad)]
        if not mine:
            return False
        solid = shapely.union_all(mine).buffer(-0.3).buffer(0.31)
        pads = [q.buffer(0.05) for p, q, _d in self.pads_on_net.get(net, ())
                if self.pad_on(p, lid) and q.distance(pad) < 1.5]
        return solid.difference(shapely.union_all([pad.buffer(0.05), *pads])).area > 0.2

    def to_via(self, net: str, lid: int, pad: BaseGeometry
               ) -> tuple[float, XY, list[tuple[XY, ...]]] | None:
        """``(trace length, via, path)`` from a surface pad to the first via or
        plated hole its trace reaches. None: it meets an area of copper
        instead, or no via is reached."""
        if self.on_pour(net, lid, pad):
            return None
        stops = [(v.center.x, v.center.y, v.diameter_mm / 2) for v, span in self.vias.get(net, ())
                 if lid in span]
        stops += [(p.center.x, p.center.y, min(p.width_mm, p.height_mm) / 2)
                  for p, _g, _d in self.pads_on_net.get(net, ()) if p.is_through_hole]
        for x, y, r in stops:
            if pad.distance(shapely.Point(x, y)) <= r + 0.01:
                return 0.0, (x, y), []
        if not stops:
            return None
        key = (net, lid)
        cache = self.__dict__.setdefault("_walks", {})
        if key not in cache:
            adj: dict[XY, list[tuple[XY, float]]] = defaultdict(list)
            for s in self.segs_by_layer(net).get(lid, ()):
                a, b = (round(s.ax, 3), round(s.ay, 3)), (round(s.bx, 3), round(s.by, 3))
                adj[a].append((b, s.length))
                adj[b].append((a, s.length))
            ends = list(adj)
            tree = STRtree([shapely.Point(x, y) for x, y, _r in stops])
            hits: dict[XY, XY] = {}
            for a in ends:
                k = tree.nearest(shapely.Point(a))
                if k is not None and math.dist(a, stops[k][:2]) <= stops[k][2] + 0.01:
                    hits[a] = (stops[k][0], stops[k][1])
            cache[key] = (adj, ends, STRtree([shapely.Point(a) for a in ends]), hits)
        adj, ends, tree, hits = cache[key]
        if not ends:
            return None
        import heapq
        dist: dict[XY, float] = {}
        came: dict[XY, XY] = {}
        for k in tree.query(pad.buffer(0.01), predicate="intersects"):
            dist[ends[k]] = 0.0
        q = [(0.0, a) for a in dist]
        heapq.heapify(q)
        while q:
            d, a = heapq.heappop(q)
            if d > dist[a]:
                continue
            if a in hits:
                path = [a]
                while path[-1] in came:
                    path.append(came[path[-1]])
                line = tuple(reversed(path))
                out = shapely.LineString(line).difference(pad).length if len(line) > 1 else 0.0
                return out, hits[a], [line] if len(line) > 1 else []
            for b, w in adj[a]:
                if d + w < dist.get(b, math.inf):
                    dist[b], came[b] = d + w, a
                    heapq.heappush(q, (d + w, b))
        return None

    @cached_property
    def coupling(self):
        """The Coupling tab's scan."""
        if self._coupling is not None:
            return self._coupling
        from fysa.board import project_cache_dir
        from fysa.coupling import run_scan
        return run_scan(self.board, self.project, None,
                        cache_dir=project_cache_dir(self.board.path), progress=self.say,
                        xnets=self.xnets)


# --- repeats -----------------------------------------------------------------------------------------

def together(findings: list[Finding], reach_mm: float) -> list[Finding]:
    """Findings of one check whose places lie within *reach_mm* of each other,
    on the same layers and with the same verdict, as one."""
    parent = list(range(len(findings)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    pts, owner = [], []
    for i, f in enumerate(findings):
        pts += [shapely.Point(p) for p in f.spots]
        owner += [i] * len(f.spots)
    if pts:
        a, b = STRtree(pts).query(pts, predicate="dwithin", distance=reach_mm)
        for i, j in zip(a.tolist(), b.tolist(), strict=True):
            f, g = findings[owner[i]], findings[owner[j]]
            if f.layers == g.layers and f.status == g.status and f.limit == g.limit:
                parent[find(owner[i])] = find(owner[j])
    sets: dict[int, list[Finding]] = defaultdict(list)
    for i, f in enumerate(findings):
        sets[find(i)].append(f)
    return [_merged(fs) for fs in sets.values()]


def _merged(fs: list[Finding]) -> Finding:
    fs = sorted(fs, key=lambda f: (-f.badness, f.x, f.y))
    top = fs[0]
    if len(fs) == 1:
        return top
    top.nets = tuple(dict.fromkeys(n for f in fs for n in f.nets))
    top.parts = tuple(dict.fromkeys(p for f in fs for p in f.parts))
    top.spots = list(dict.fromkeys(p for f in fs for p in f.spots))
    top.lines = list(dict.fromkeys(x for f in fs for x in f.lines))
    top.detail = " ".join(dict.fromkeys(f.detail for f in fs[:3] if f.detail))
    return top


def gathered(findings: list[Finding], key: Callable[[Finding], tuple], what: str) -> list[Finding]:
    """One finding for all with the same *key*, the worst one measured, with
    how many *what* there are."""
    sets: dict[tuple, list[Finding]] = defaultdict(list)
    for f in findings:
        sets[(f.status, f.limit, *key(f))].append(f)
    out = []
    for fs in sets.values():
        top = _merged(fs)
        if len(fs) > 1:
            top.measured = f"{len(fs)} {what}, the worst {top.measured}"
        out.append(top)
    return out


Check = Callable[[Context, CheckResult], None]

__all__ = ["CRITICAL", "HOLE_MM2", "NET_GROUND", "NET_POWER", "NET_SIGNAL", "PAIR", "SENSITIVE",
           "XY", "Check", "CheckResult", "Context", "Finding", "HsPair", "Neighbour", "Tiles",
           "gathered", "line_of", "polygons", "together"]
