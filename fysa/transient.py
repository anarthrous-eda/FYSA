"""The four-layer equivalent of a selected transition, in local millimetres.

The circuit retains the complete route. The finite-plane and quick field experiments
use one rectangular overlap and straight feeds. Direct board openEMS uses the original
cutout instead. An absent reference pair is never silently replaced by two grounds.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

from fysa.prelayout.topology import Block, Topology, auto_layout


@dataclass(frozen=True)
class Transition:
    width_mm: float = 30.0
    height_mm: float = 15.0
    x_mm: float = 15.0
    y_mm: float = 7.5
    gap_mm: float = 1.0
    top_mm: float = 0.2
    bottom_mm: float = 0.2
    dk: float = 4.2
    tan_d: float = 0.02
    drill_mm: float = 0.3
    pad_mm: float = 0.6
    antipad_mm: float = 1.0
    trace_mm: float = 0.38
    stitches: tuple[tuple[float, float], ...] = ()
    ref_a: str = "GND"
    ref_b: str = "GND"
    caps: tuple[tuple[float, float, float, float, float], ...] = ()
    # Candidate through vias to observe, in the same coordinates as the source.
    victims: tuple[tuple[str, float, float], ...] = ()
    label: str = "Four-layer coupon"

    @property
    def length_mm(self) -> float:
        return self.top_mm + self.gap_mm + self.bottom_mm

    def validate(self) -> None:
        for k, v in asdict(self).items():
            if k.endswith("_mm") or k == "dk":
                if not isinstance(v, (float, int)) or not 0 < v <= 10000:
                    raise ValueError(f"Invalid transition parameter {k}")
        if not (1 <= self.dk <= 100 and 0 <= self.tan_d <= 1):
            raise ValueError("Check the dielectric constant and loss tangent.")
        if not self.ref_a.strip() or not self.ref_b.strip():
            raise ValueError("Identify both reference nets.")
        if self.ref_a != self.ref_b and self.stitches:
            raise ValueError("Stitching vias can only join the same reference net.")
        if not self.drill_mm <= self.pad_mm or self.drill_mm >= self.antipad_mm:
            raise ValueError("Check drill, pad and antipad diameters.")
        if not (0 < self.x_mm < self.width_mm and 0 < self.y_mm < self.height_mm):
            raise ValueError("Move the signal via inside the plane pair.")
        for _x, _y, c, r, l in self.caps:
            if not (0 < c <= 1 and 0 <= r <= 1e9 and 0 <= l <= 1):
                raise ValueError("Check capacitance, ESR and ESL.")
        for x, y in (*self.stitches, *((cap[0], cap[1]) for cap in self.caps)):
            if not (0 <= x <= self.width_mm and 0 <= y <= self.height_mm):
                raise ValueError("A return element is outside the plane pair.")
            if math.hypot(x - self.x_mm, y - self.y_mm) < self.antipad_mm / 2:
                raise ValueError("Return element inside the signal antipad.")

    def ring(self, count: int, radius: float) -> Transition:
        if count and self.ref_a != self.ref_b:
            raise ValueError("The reference nets are different.")
        points = tuple(
            (
                self.x_mm + radius * math.cos(2 * math.pi * k / count),
                self.y_mm + radius * math.sin(2 * math.pi * k / count),
            )
            for k in range(count)
        )
        result = replace(self, stitches=points)
        result.validate()
        return result


def demo_topology(*, return_count: int = 0, with_return: bool = False) -> Topology:
    """The SI Lab circuits for the four-layer boards. The old flag selects one via."""
    if with_return:
        if return_count not in (0, 1):
            raise ValueError("with_return selects the one-return example.")
        return_count = 1
    return _demo_circuit(Transition(), return_count)


def video_topology(*, return_count: int = 0) -> Topology:
    """Shorter feeds and an earlier edge arrival for the return-path animation."""
    t = Transition(
        width_mm=14.0, height_mm=4.0, x_mm=7.0, y_mm=2.0,
        top_mm=0.1, bottom_mm=0.1, trace_mm=0.19,
        label="Video demo • estimated dimensions",
    )
    topo = _demo_circuit(t, return_count, rise_ps=32.0)
    topo.notes = (
        "Video-inspired example with estimated dimensions and pulse timing. "
        "Follow the current on L2 outer and the electric field between the planes. "
        "Pin the first run and change Stitching on the Via tab to compare return paths."
    )
    return topo


def _demo_circuit(t: Transition, return_count: int, *, rise_ps: float = 40.0) -> Topology:
    if return_count == 0:
        variant = "without a return via"
    elif return_count == 1:
        variant = "with one return via"
        # Offset across the trace so the GND via clears both outer feeds.
        t = replace(t, stitches=((t.x_mm, t.y_mm + 1.2),))
    elif return_count == 4:
        variant = "with four return vias"
        t = t.ring(4, 1.2)
    else:
        raise ValueError("Choose 0, 1 or 4 return vias for the demo.")
    topo = Topology(name=f"Via transition {variant}")
    topo.add_block(
        "driver",
        block_id="TX",
        params={"v_high_v": 2.0, "r_out_ohm": 50.0, "rise_ps": rise_ps, "fall_ps": rise_ps},
    )
    for name, length in (("Top", t.x_mm), ("Bottom", t.width_mm - t.x_mm)):
        topo.add_block(
            "tline",
            block_id=name,
            params={"definition": "simple", "z0_ohm": 50.0, "eps_eff": 3.2, "length_mm": length},
        )
    via = topo.add_block(
        "via",
        block_id="V1",
        params={
            "length_mm": t.length_mm,
            "drill_mm": t.drill_mm,
            "antipad_mm": t.antipad_mm,
            "er": t.dk,
        },
    )
    via.origin["transition"] = asdict(t)
    topo.add_block("receiver", block_id="RX", params={"c_in_pf": 0.0, "r_in_ohm": 50.0})
    topo.wires = [
        ("TX.out", "Top.a"),
        ("Top.b", "V1.a"),
        ("V1.b", "Bottom.a"),
        ("Bottom.b", "RX.in"),
    ]
    topo.settings["stimulus"] = {"kind": "step", "window_ns": 2.0}
    auto_layout(topo)
    return topo


def from_block(b: Block) -> Transition:
    data = b.origin.get("transition")
    if isinstance(data, dict):
        p = dict(data)
        for key in ("stitches", "caps", "victims"):
            p[key] = tuple(tuple(v) for v in p.get(key, ()))
        t = Transition(**p)
        # Honour later edits from the schematic's inspector.
        if b.params.get("definition", "geometry") == "geometry":
            t = replace(t, drill_mm=b.p("drill_mm"), antipad_mm=b.p("antipad_mm"))
        return t
    if b.origin.get("via"):
        raise ValueError("No distinct pair of reference planes was resolved for this via.")
    length = float(b.p("length_mm"))
    return Transition(
        gap_mm=length * 5 / 7,
        top_mm=length / 7,
        bottom_mm=length / 7,
        drill_mm=b.p("drill_mm"),
        antipad_mm=b.p("antipad_mm"),
        dk=b.p("er"),
        label="Assumed four-layer coupon • edit the dimensions",
    )


def attach_transitions(topo: Topology, board, copper=None) -> None:
    """Best-effort plane snapshots on independent via sections.

    Use each route's own copper and trace width just outside its antipad.
    Index the physical spans once and share plane intersections and nearest
    neighbour searches across all exported sections of a multi-drop bus.
    Missing, ambiguous or malformed geometry must leave the schematic usable.
    """
    import logging
    from functools import cache
    from types import SimpleNamespace

    from scipy.spatial import KDTree
    from shapely import LineString, Point, get_parts, prepare

    from fysa.board import NET_SIGNAL
    from fysa.sim.plane import MIN_PLANE_MM2, pair_between
    from fysa.xnets import part_value

    log = logging.getLogger(__name__)
    blocks = [b for b in topo.blocks if b.type == "via" and b.origin.get("via")]
    if not blocks:
        return

    try:
        st = board.stackup
        lids = [c.layer_id for c in st.copper]
        order = {lid: i for i, lid in enumerate(lids)}
        if len(lids) < 4:
            return
        shapes = getattr(copper, "shapes", copper) if copper is not None else board.copper_shapes
        if shapes is None:
            # No viewer in batch use. Do not triangulate an entire board.
            from fysa.geometry.altium_geometry import build_net_layer_shapes

            raw = build_net_layer_shapes(board.extract, lids, include_vias=True)
            shapes = {(layer, board.net_name(n)): g for (layer, n), g in raw.items() if n >= 0}
        # An isolated via annulus on another pour of the same net cannot
        # provide a reference. Keep connected plane islands separate.
        planes = {}
        for (lid, n), shape in shapes.items():
            if not n or lid not in order or board.net_role(n) == NET_SIGNAL:
                continue
            if shape is None or shape.area < MIN_PLANE_MM2:
                continue
            for area in get_parts(shape):
                if area.area >= MIN_PLANE_MM2:
                    prepare(area)
                    planes.setdefault(lid, []).append((n, area))
        if len(planes) < 2:
            return
        vias = []
        for v in board.extract.vias:
            if v.layer_start not in order or v.layer_end not in order:
                continue
            # IDs 39..54 can be between layer 1 and layer 32.
            lo, hi = sorted((order[v.layer_start], order[v.layer_end]))
            name = board.net_name(v.net_index)
            if (
                not name
                or not math.isfinite(v.center.x)
                or not math.isfinite(v.center.y)
                or not 0 < v.hole_diameter_mm <= v.diameter_mm
            ):
                continue
            vias.append((name, v, lo, hi, board.net_role(name) == NET_SIGNAL))
        if not vias:
            return
        via_tree = KDTree([(v.center.x, v.center.y) for _, v, *_ in vias])
    except Exception:
        log.debug("Cannot index optional transition geometry", exc_info=True)
        return

    @cache
    def endpoints(net, layer):
        segs = [
            s
            for tr in board.traces.get((net, layer), ())
            for s in tr.segments
            if s.width_mm > 0 and s.length_mm > 0
        ]
        ends = segs + [s.reversed() for s in segs]
        return (KDTree([(s.a.x, s.a.y) for s in ends]), ends) if ends else (None, [])

    def reference(net, layer, ref_layer, x, y, pad, hole):
        islands = planes.get(ref_layer, ())
        if not islands:
            return None
        tree, segs = endpoints(net, layer)
        point, width, reach = Point(x, y), 0.0, hole / 2 + 0.05
        if tree is not None:
            dist, idx = tree.query((x, y))
            if dist <= pad / 2 + 0.002:
                seg = segs[idx]
                width = seg.width_mm
                line = LineString([(p.x, p.y) for p in seg.points()])
                point = line.interpolate(hole / 2 + max(width / 2, 0.1))
                reach = max(0.01, hole / 2 + 0.05 - point.distance(Point(x, y)))
        hits = [i for i, (n, g) in enumerate(islands) if n != net and g.dwithin(point, reach)]
        return (ref_layer, hits[0], width) if len(hits) == 1 else None

    def index(rows):
        return (KDTree([r[:2] for r in rows]), rows) if rows else (None, [])

    @cache
    def network(key):
        (la, i), (lb, j) = key
        (ra, ga), (rb, gb) = planes[la][i], planes[lb][j]
        cu = SimpleNamespace(shapes={(la, ra): ga, (lb, rb): gb})
        pp = pair_between(board, cu, (ra, la), (rb, lb))
        if pp is None:
            return None
        lo, hi = sorted((order[la], order[lb]))
        returns, signals, caps = [], [], []
        for name, v, start, end, signal in vias:
            if start > lo or end < hi or not (signal or name == ra == rb):
                continue
            px, py = v.center.x, v.center.y
            if pp.to_rect(px, py)[2]:
                continue
            if signal:
                signals.append((px, py, name))
            else:
                returns.append((px, py, v.hole_diameter_mm / 2 + 0.01))
        if ra != rb:
            for part in board.components:
                if part.prefix != "C" or not part.fitted or part.nets != {ra, rb}:
                    continue
                val = part_value(part)
                if val and 0 < val <= 1:
                    px = sum(p.center.x for p in part.pins) / len(part.pins)
                    py = sum(p.center.y for p in part.pins) / len(part.pins)
                    if not pp.to_rect(px, py)[2]:
                        caps.append((px, py, val, 0.015, 0.6e-9))
        return pp, index(returns), index(signals), index(caps)

    def extract(b):
        x, y = b.origin["via"]
        a, z = b.origin["layers"]
        (net,) = b.origin["nets"]
        start, end = order[a], order[z]
        lo, hi = sorted((start, end))
        if hi - lo < 3 or b.origin.get("geometry", {}).get("warning"):
            return None
        # Respect blind/buried sections and select the actual barrel when
        # microvias on the same net share an x/y coordinate.
        match = [
            vias[k]
            for k in via_tree.query_ball_point((x, y), 0.002)
            if vias[k][0] == net and vias[k][2] <= lo and vias[k][3] >= hi
        ]
        if len(match) != 1:
            return None
        _, raw, _, _, _ = match[0]
        x, y, pad = raw.center.x, raw.center.y, raw.diameter_mm
        drill = raw.hole_diameter_mm
        hole = b.params.get("antipad_mm")
        if not hole or hole <= drill:
            return None
        direction = 1 if start < end else -1
        first = reference(net, a, lids[start + direction], x, y, pad, hole)
        last = reference(net, z, lids[end - direction], x, y, pad, hole)
        if first is None or last is None:
            return None
        la, i, wa = first
        lb, j, wb = last
        selected = network(tuple(sorted(((la, i), (lb, j)))))
        if selected is None or not (wa or wb):
            return None
        pp, returns, signals, caps = selected
        if pp.to_rect(x, y)[2]:
            return None
        vx, vy, _ = pp.to_rect(x, y)
        vx, vy = round(vx * 1000, 8), round(vy * 1000, 8)

        def nearest(items, count, victim=False, contact=False):
            tree, rows = items
            if tree is None:
                return ()
            size = min(len(rows), count + 4)
            while True:
                result = []
                for k in tree.query((x, y), k=list(range(1, size + 1)))[1]:
                    px, py, *data = rows[k]
                    u, v, _ = pp.to_rect(px, py)
                    u = min(round(u * 1000, 8), pp.a_m * 1000)
                    v = min(round(v * 1000, 8), pp.b_m * 1000)
                    if math.hypot(u - vx, v - vy) < hole / 2:
                        continue
                    if victim and data[0] == net:
                        continue
                    if contact:
                        # Check only the nearest candidates against the large
                        # connected pours, allowing a cut-out for the bore.
                        point = Point(px, py)
                        reach = data.pop()
                        if not (
                            planes[la][i][1].dwithin(point, reach)
                            and planes[lb][j][1].dwithin(point, reach)
                        ):
                            continue
                    row = (data[0], u, v) if victim else (u, v, *data)
                    if row not in result:
                        result.append(row)
                    if len(result) == count:
                        return tuple(result)
                if size >= len(rows):
                    return tuple(result)
                size = min(size * 2, len(rows))

        result = Transition(
            width_mm=pp.a_m * 1000,
            height_mm=pp.b_m * 1000,
            x_mm=vx,
            y_mm=vy,
            gap_mm=pp.h_m * 1000,
            top_mm=st.dielectric_between(a, la),
            bottom_mm=st.dielectric_between(z, lb),
            dk=pp.dk,
            tan_d=pp.tan_d,
            drill_mm=drill,
            pad_mm=pad,
            antipad_mm=hole,
            trace_mm=wa or wb,
            stitches=nearest(returns, 16, contact=True),
            ref_a=planes[la][i][0],
            ref_b=planes[lb][j][0],
            caps=nearest(caps, 16),
            victims=nearest(signals, 8, victim=True),
            label=f"{net} · {st.layer(la).name} / {st.layer(lb).name} · local equivalent",
        )
        result.validate()
        # Two ground planes can carry the same net name. Keep their physical
        # order and the island location for signed multi-via superposition.
        return result, [la, lb, *pp.centre_mm]

    for b in blocks:
        try:
            if snapshot := extract(b):
                result, pair_id = snapshot
                b.origin["transition"] = asdict(result)
                b.origin["transition_pair"] = pair_id
        except Exception:
            log.debug("Cannot resolve reference planes for %s", b.id, exc_info=True)
