"""Power and ground (G1 to G9)."""
from __future__ import annotations

import math
from collections import defaultdict

import shapely
from shapely import STRtree
from shapely.geometry.base import BaseGeometry

from fysa.board import Component
from fysa.boardcheck import parts as pk
from fysa.boardcheck.context import NET_GROUND, NET_POWER, XY, Context, gathered, polygons
from fysa.boardcheck.model import WARN, CheckResult
from fysa.xnets import part_value

#: What counts as a wide area at each end of a neck (mm²).
_WIDE_MM2 = 25.0
_C0_MM_S = 2.998e11
#: The dielectric constant the signal's wavelength is taken at.
_DK = 4.0


# --- capacitors ---------------------------------------------------------------------------

def _decouplers(c: Context) -> dict[str, list[tuple[Component, str]]]:
    """Supply net -> its capacitors to ground, each with the ground net."""
    got = c.__dict__.get("_decoupling")
    if got is None:
        got = defaultdict(list)
        for p in c.parts_of(pk.CAPACITOR):
            nets = sorted(p.nets)
            if len(nets) != 2:
                continue
            for a, b in (nets, nets[::-1]):
                if c.role(a) == NET_POWER and c.role(b) == NET_GROUND:
                    got[a].append((p, b))
        c.__dict__["_decoupling"] = got
    return got


def _pad_shapes(c: Context, designator: str, net: str) -> list[tuple]:
    return [(p, g) for p, n, g in c.pads_of.get(designator, ()) if n == net]


def _chips(c: Context, out: CheckResult) -> list[tuple[Component, str]]:
    """Every chip with each supply it has a pin on."""
    found = [(x, n) for x in c.parts_of(pk.CHIP) if len(x.pins) >= 4
             for n in sorted(x.nets) if c.role(n) == NET_POWER]
    if found:
        out.looked_at = f"{len(found)} chip supplies"
    else:
        out.missing.append("No chip has a pin on a net known to be a supply.")
    return found


def _gap(a: list[tuple], b: list[tuple]) -> float:
    return min((g.distance(h) for _p, g in a for _q, h in b), default=math.inf)


def g2(c: Context, out: CheckResult) -> None:
    least, near = c.limit("G2", "count"), c.limit("G2", "near")
    caps = _decouplers(c)
    for x, net in _chips(c, out):
        pads = _pad_shapes(c, x.designator, net)
        if not pads:
            continue
        n = sum(1 for cap, _g in caps.get(net, ())
                if _gap(pads, _pad_shapes(c, cap.designator, net)) <= near)
        if n >= least:
            continue
        # One pin of a chip that has another supply may be an input tied high.
        tied = len(pads) == 1 and any(c.role(o) == NET_POWER for o in x.nets - {net})
        p = pads[0][0]
        out.findings.append(c.finding(
            "G2", "count", [net], (p.center.x, p.center.y),
            f"{n} capacitors within {near:g} mm", f"at least {least:g}",
            "Only one pin is on this supply, so it may be an input tied high." if tied else "",
            parts=[x.designator], badness=len(pads), status=WARN if tied else None))
    out.findings = gathered(out.findings, lambda f: (f.nets,), "pins or chips")


def g3(c: Context, out: CheckResult) -> None:
    far, near = c.limit("G3", "far"), c.limit("G2", "near")
    caps = _decouplers(c)
    for x, net in _chips(c, out):
        mine = [_pad_shapes(c, cap.designator, net) for cap, _g in caps.get(net, ())]
        best = [(min((_gap([p], m) for m in mine), default=math.inf), p[0])
                for p in _pad_shapes(c, x.designator, net)]
        best = [b for b in best if b[0] <= max(near, far)]              # none at all is G2's
        if not best:
            continue
        d, p = max(best, key=lambda b: b[0])
        if d > far:
            out.findings.append(c.finding(
                "G3", "far", [net], (p.center.x, p.center.y), f"{d:.1f} mm", f"at most {far:g} mm",
                f"From pin {p.designator}.", parts=[x.designator], badness=d / max(far, 1e-9)))
    out.findings = gathered(out.findings, lambda f: (f.nets,), "chips")


def _cap_ways(c: Context):
    """``(capacitor, net, pad, trace length, via, path)`` of every surface pad
    of a decoupling capacitor that reaches a via by trace."""
    got = c.__dict__.get("_cap_way_list")
    if got is None:
        got = []
        seen = set()
        for net, caps in _decouplers(c).items():
            for cap, gnd in caps:
                if cap.designator in seen:
                    continue
                seen.add(cap.designator)
                for n in (net, gnd):
                    for p, g in _pad_shapes(c, cap.designator, n):
                        if p.is_through_hole:
                            continue
                        way = c.to_via(n, p.layer_id, g)
                        if way is not None:
                            got.append((cap, n, p, *way))
        c.__dict__["_cap_way_list"] = got
    return got


def g4(c: Context, out: CheckResult) -> None:
    lim = c.limit("G4", "trace")
    n = sum(len(v) for v in _decouplers(c).values())
    if not n:
        out.missing.append("The board has no capacitor from a supply to ground.")
        return
    out.looked_at = f"{n} capacitors"
    by: dict[str, list] = defaultdict(list)
    for way in _cap_ways(c):
        if way[3] > lim:
            by[way[0].designator].append(way)
    for des, ways in by.items():
        _cap, net, p, length, _via, path = max(ways, key=lambda w: w[3])
        out.findings.append(c.finding(
            "G4", "trace", [net], (p.center.x, p.center.y), f"{length:.1f} mm",
            f"at most {lim:g} mm", parts=[des], layers=[p.layer_id], lines=path, badness=length))
    out.findings = gathered(out.findings, lambda f: (f.nets,), "capacitors")


def g5(c: Context, out: CheckResult) -> None:
    ways = _cap_ways(c)
    if not ways:
        out.missing.append("No decoupling capacitor reaches a via by a trace of its own.")
        return
    out.looked_at = f"{len({w[0].designator for w in ways})} capacitors"
    at: dict[tuple, list] = defaultdict(list)
    for w in ways:
        at[(w[1], round(w[4][0], 2), round(w[4][1], 2))].append(w)
    nets = {k[0] for k in at}
    for x in c.parts_of(pk.CHIP):
        for p, net, g in c.pads_of.get(x.designator, ()):
            if net not in nets or p.is_through_hole:
                continue
            if not any(k[0] == net and math.dist(k[1:], (p.center.x, p.center.y)) < 10 for k in at):
                continue
            way = c.to_via(net, p.layer_id, g)
            if way is None:
                continue
            key = (net, round(way[1][0], 2), round(way[1][1], 2))
            for w in at.pop(key, ()):
                out.findings.append(c.finding(
                    "G5", None, [net], key[1:], f"{w[0].designator} and {x.designator}",
                    "a via each", f"Pin {p.designator} of {x.designator}.",
                    parts=[w[0].designator, x.designator], lines=[*way[2], *w[5]], badness=1.0))
    out.findings = gathered(out.findings, lambda f: (f.nets, f.parts[1:]), "shared vias")


def g6(c: Context, out: CheckResult) -> None:
    ratio, split = c.limit("G6", "ratio"), c.limit("G6", "bulk") * 1e-6
    n = unknown = 0
    for net, caps in _decouplers(c).items():
        values = [part_value(p) for p, _g in caps]
        unknown += sum(1 for v in values if v is None)
        small = [v for v in values if v is not None and v < split]
        if len(small) < 3:
            continue                                    # a chip's own pin, not a supply
        n += 1
        bulk = sum(v for v in values if v is not None and v >= split)
        if bulk >= ratio * sum(small) and bulk > 0:
            continue
        p = caps[0][0]
        part = any(v is None for v in values)
        out.findings.append(c.finding(
            "G6", "ratio", [net], (p.pins[0].center.x, p.pins[0].center.y),
            f"{bulk * 1e6:.3g} µF bulk", f"at least {ratio * sum(small) * 1e6:.3g} µF",
            f"{len(small)} small capacitors add up to {sum(small) * 1e6:.3g} µF."
            + (" Some values could not be read." if part else ""),
            badness=sum(small) / max(bulk, 1e-9), status=WARN if part else None))
    if n:
        out.looked_at = f"{n} supplies"
    else:
        out.missing.append("No supply has three or more small capacitors of known value.")
    if unknown:
        out.notes.append(f"The value of {unknown} capacitors could not be read.")


def g7(c: Context, out: CheckResult) -> None:
    lim = c.limit("G7", "trace")
    n = 0
    for x in c.parts_of(pk.CHIP):
        bad = []
        for p, net, g in c.pads_of.get(x.designator, ()):
            if p.is_through_hole or c.role(net) != NET_GROUND:
                continue
            n += 1
            way = c.to_via(net, p.layer_id, g)
            if way is not None and way[0] > lim:
                bad.append((way[0], p, net, way[2]))
        if bad:
            length, p, net, _path = max(bad, key=lambda b: b[0])
            out.findings.append(c.finding(
                "G7", "trace", [net], (p.center.x, p.center.y), f"{length:.1f} mm",
                f"at most {lim:g} mm", f"Pins {', '.join(str(b[1].designator) for b in bad[:8])}.",
                parts=[x.designator], layers=[p.layer_id], lines=[y for b in bad for y in b[3]],
                spots=[(b[1].center.x, b[1].center.y) for b in bad], badness=length))
    if n:
        out.looked_at = f"{n} ground pins"
    else:
        out.missing.append("No chip has a surface ground pin.")


# --- the copper itself -------------------------------------------------------------------------

def _holders(c: Context, net: str) -> list[tuple[XY, set[int]]]:
    """Vias and plated holes of a net, with the layers they join."""
    out = [((v.center.x, v.center.y), set(s)) for v, s in c.vias.get(net, ())]
    out += [((p.center.x, p.center.y), set(c.order)) for p, _g, _d in c.pads_on_net.get(net, ())
            if p.is_through_hole]
    return out


def _elsewhere(c: Context, net: str, lid: int, a: BaseGeometry, b: BaseGeometry) -> bool:
    """Whether two areas of a layer are joined through another layer."""
    hold = _holders(c, net)
    ends = [[h for h in hold if lid in h[1] and g.distance(shapely.Point(h[0])) < 0.5]
            for g in (a, b)]
    if not all(ends):
        return False
    for other in c.order:
        shape = c.copper.shapes.get((other, net)) if other != lid else None
        if shape is None:
            continue
        bodies = STRtree(polygons(shape))
        on = [{int(k) for xy, layers in e if other in layers
               for k in bodies.query(shapely.Point(xy), predicate="dwithin", distance=0.5)}
              for e in ends]
        if on[0] & on[1]:
            return True
    return False


def _wide(g: BaseGeometry) -> list[shapely.Polygon]:
    return [p for p in polygons(g) if p.area >= _WIDE_MM2]


def g1(c: Context, out: CheckResult) -> None:
    lim, ratio = c.limit("G1", "width"), c.limit("G1", "ratio")
    n = 0
    for (lid, net), shape in c.copper.shapes.items():
        if not net or lid not in c.layer_name or c.role(net) not in (NET_POWER, NET_GROUND):
            continue
        for body in polygons(shape):
            if body.area < 2 * _WIDE_MM2:
                continue
            n += 1
            body = shapely.simplify(body, 0.01)
            pieces = _wide(body.buffer(-lim / 2, quad_segs=2))
            if len(pieces) < 2:
                continue
            pieces.sort(key=lambda p: -p.area)
            main = pieces[0]
            for piece in pieces[1:]:
                line = shapely.shortest_line(main, piece)
                if _elsewhere(c, net, lid, main, piece):
                    continue
                lo, hi = 0.0, lim
                a, b = main.representative_point(), piece.representative_point()
                for _ in range(5):                      # the width at which the two part
                    w = (lo + hi) / 2
                    whole = any(q.contains(a) and q.contains(b)
                                for q in polygons(body.buffer(-w / 2, quad_segs=2)))
                    lo, hi = (w, hi) if whole else (lo, w)
                width = (lo + hi) / 2
                extra = max(width / max(ratio, 1e-6) - lim, 0.0) / 2
                if any(q.buffer(-extra, quad_segs=2).is_empty for q in (main, piece)):
                    continue
                mid = line.interpolate(0.5, normalized=True)
                out.findings.append(c.finding(
                    "G1", "width", [net], (mid.x, mid.y), f"{width:.2f} mm wide",
                    f"at least {lim:g} mm",
                    f"It joins areas of {main.area:.0f} and {piece.area:.0f} mm². Areas under "
                    f"{_WIDE_MM2:g} mm² are left out.", layers=[lid],
                    lines=[tuple(line.coords)] if line.length > 0 else [], badness=1 - width / lim))
    if n:
        out.looked_at = f"{n} areas"
    else:
        out.missing.append("The board has no wide supply or ground copper.")


def g8(c: Context, out: CheckResult) -> None:
    least = c.limit("G8", "area")
    n = 0
    for (lid, net), shape in c.copper.shapes.items():
        if not net or lid not in c.layer_name or not c.board.nets or net not in c.board.nets:
            continue
        held: list[BaseGeometry] = [shapely.Point(v.center.x, v.center.y).buffer(
            v.diameter_mm / 2) for v, s in c.vias.get(net, ()) if lid in s]
        held += [g for p, g, _d in c.pads_on_net.get(net, ()) if c.pad_on(p, lid)]
        tree = STRtree(held)
        for body in polygons(shape):
            n += 1
            if body.area < least or len(tree.query(body, predicate="intersects")):
                continue
            at = body.representative_point()
            out.findings.append(c.finding(
                "G8", None, [net], (at.x, at.y), f"{body.area:.1f} mm²", "none", layers=[lid],
                lines=[tuple(body.exterior.coords)], badness=body.area))
    out.findings = gathered(out.findings, lambda f: (f.nets, f.layers), "islands")
    out.looked_at = f"{n} pieces of copper"


def g9(c: Context, out: CheckResult) -> None:
    share, least = c.limit("G9", "arm"), c.limit("G9", "area")
    knee = 0.35 / c.settings.rise_s
    reach = share * _C0_MM_S / (knee * math.sqrt(_DK))
    layers: dict[int, float] = defaultdict(float)
    grounds = [(lid, net, g) for (lid, net), g in c.copper.shapes.items()
               if net and lid in c.layer_name and c.role(net) == NET_GROUND]
    for lid, _net, g in grounds:
        layers[lid] += g.area
    if len(layers) < 2:
        out.missing.append("The board has ground copper on fewer than two layers.")
        return
    plane = max(layers, key=lambda k: layers[k])
    n = 0
    for lid, net, g in grounds:
        if lid == plane:
            continue
        hold = [shapely.Point(xy) for xy, s in _holders(c, net) if lid in s and len(s) > 1]
        tree = STRtree(hold)
        for body in polygons(g):
            if body.area < least:
                continue
            n += 1
            mine = [hold[k] for k in tree.query(body, predicate="intersects")]
            if not mine:
                continue                                # on parts' pads only, or an island: G8
            stitches = STRtree(mine)
            edge = shapely.segmentize(body.exterior, 1.0)
            pts = shapely.points(shapely.get_coordinates(edge))
            _i, d = stitches.query_nearest(pts, return_distance=True, all_matches=False)
            k = int(d.argmax())
            if d[k] <= reach:
                continue
            at = (float(pts[k].x), float(pts[k].y))
            out.findings.append(c.finding(
                "G9", "arm", [net], at, f"{d[k]:.0f} mm from a via", f"at most {reach:.0f} mm",
                f"{share:g} of the wavelength at {knee / 1e6:.0f} MHz, the knee of the "
                f"Simulation tab's {c.settings.rise_s * 1e9:g} ns edge. The area has {len(mine)} "
                f"via{'s' if len(mine) > 1 else ''}.", layers=[lid], badness=float(d[k]) / reach))
    if n:
        out.looked_at = f"{n} ground areas off {c.layer_name[plane]}"
    else:
        out.missing.append("There is no ground area besides the plane.")


CHECKS = {"G1": g1, "G2": g2, "G3": g3, "G4": g4, "G5": g5, "G6": g6, "G7": g7, "G8": g8,
          "G9": g9}
