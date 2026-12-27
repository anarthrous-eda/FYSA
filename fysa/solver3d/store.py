"""Which structures can be solved in 3D, and the results kept for them.

A result is kept in the design's cache folder under a fingerprint of the
model it belongs to: the copper, stackup, ports and settings that decide the
answer. Before a simulation uses one, FYSA builds the model again from the
board as it is now; if the fingerprint differs the result is out of date and
is not used.
"""
from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from fysa.solver3d.extract import (
    MAX_PORTS,
    ModelError,
    footprint_model,
    gap_model,
    graph_for,
    via_group,
    via_model,
)
from fysa.solver3d.model import Model3D
from fysa.solver3d.solve import Result3D

log = logging.getLogger(__name__)

VIA, GAP, FOOTPRINT = "via", "gap", "footprint"
#: A structure is the same one when it is this close (mm).
SAME_MM = 0.02


@dataclass(frozen=True)
class Target:
    """One thing to solve: vias ``(net, x, y)``, a plane crossing, or the
    pins of a part on some nets."""
    kind: str
    places: tuple[tuple[str, float, float], ...]
    layer_id: int = 0
    part: str = ""
    f_max_hz: float = 30e9
    losses: bool = True

    @property
    def nets(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(p[0] for p in self.places))

    @property
    def label(self) -> str:
        n = ", ".join(self.nets)
        if self.kind == FOOTPRINT:
            return f"{self.part} pins ({n})"
        _net, x, y = self.places[0]
        what = {VIA: "via" if len(self.places) == 1 else "vias", GAP: "plane crossing"}[self.kind]
        return f"{n} {what} at ({x:.2f}, {y:.2f})"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "places": [list(p) for p in self.places],
                "layer": self.layer_id, "part": self.part, "f_max_hz": self.f_max_hz,
                "losses": self.losses}

    @classmethod
    def from_dict(cls, d: dict) -> Target:
        return cls(str(d["kind"]), tuple((str(a), float(b), float(c)) for a, b, c in d["places"]),
                   int(d.get("layer", 0)), str(d.get("part", "")), float(d["f_max_hz"]),
                   bool(d["losses"]))


def same_place(ax: float, ay: float, bx: float, by: float) -> bool:
    return math.hypot(ax - bx, ay - by) <= SAME_MM


def _crossing_angle(board, net: str, layer: int, x: float, y: float) -> float:
    """The trace's direction there, along its run (from the graph piece's
    node ``a`` towards ``b``)."""
    from fysa.sim.netgraph import _run_from_trace
    best = None
    for tr in board.traces.get((net, layer), ()):
        r = _run_from_trace(tr)
        if r is None:
            continue
        s, d = r.project(x, y)
        if best is None or d < best[0]:
            best = (d, r, s)
    if best is None or best[0] > 0.1:
        raise ModelError(f"{net} has no trace at ({x:.2f}, {y:.2f}).")
    _d, r, s = best
    p, q = r.point_at(s - 0.05), r.point_at(s + 0.05)
    return math.atan2(q[1] - p[1], q[0] - p[0])


def find_targets(board, nets: Iterable[str], settings=None, *, f_max_hz: float = 30e9,
                 losses: bool = True) -> list[Target]:
    """The vias (a pair's two together) and plane crossings of *nets*."""
    g = graph_for(board, nets, settings)
    out: list[Target] = []
    seen: set[int] = set()
    for i, _v in enumerate(g.vias):
        if i in seen:
            continue
        group = via_group(board, g, i)
        seen |= {k for k, v in enumerate(g.vias) if any(v is o for o in group)}
        out.append(Target(VIA, tuple((v["net"], v["x"], v["y"]) for v in group),
                          f_max_hz=f_max_hz, losses=losses))
    out += [Target(GAP, ((p.net, p.x, p.y),), p.layer_id, f_max_hz=f_max_hz, losses=losses)
            for p in g.gaps]
    return out


def footprint_target(board, designator: str, nets: Sequence[str], *, f_max_hz: float = 30e9,
                     losses: bool = True) -> Target:
    comp = board.component(designator)
    pins = tuple((p.net, p.center.x, p.center.y) for p in comp.pins if p.net in nets)
    if not pins:
        raise ModelError(f"{designator} has no pin on the chosen nets.")
    return Target(FOOTPRINT, pins, part=designator, f_max_hz=f_max_hz, losses=losses)


def model_for(board, t: Target, settings=None) -> Model3D:
    """The model of *t* on the board as it is now."""
    if t.kind == FOOTPRINT:
        return footprint_model(board, t.part, t.nets, f_max_hz=t.f_max_hz, losses=t.losses)
    g = graph_for(board, t.nets, settings)
    if t.kind == GAP:
        net, x, y = t.places[0]
        p = next((p for p in g.gaps if p.net == net and p.layer_id == t.layer_id
                  and same_place(p.x, p.y, x, y)), None)
        if p is None:
            raise ModelError(f"{net} no longer crosses a plane opening at ({x:.2f}, {y:.2f}).")
        return gap_model(board, net, p.layer_id, p.x, p.y, width_mm=p.width_mm,
                         angle=_crossing_angle(board, net, p.layer_id, p.x, p.y),
                         gap_mm=p.geometry.gap_mm, sides_mm=p.geometry.sides_mm,
                         f_max_hz=t.f_max_hz, losses=t.losses)
    recs = []
    for net, x, y in t.places:
        v = next((v for v in g.vias if v["net"] == net and same_place(v["x"], v["y"], x, y)), None)
        if v is None:
            raise ModelError(f"{net} has no via at ({x:.2f}, {y:.2f}) any more.")
        recs.append(v)
    return via_model(board, recs, f_max_hz=t.f_max_hz, losses=t.losses)


class Store:
    """The kept results of one design."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    @classmethod
    def of(cls, board) -> Store:
        kept = board.__dict__.get("_store3d")
        if kept is None:
            from fysa.board import project_cache_dir
            kept = board.__dict__["_store3d"] = cls(project_cache_dir(board.path) / "solve3d")
        return kept

    def entries(self) -> list[tuple[Target, str]]:
        """``(target, key)`` of every kept result, the newest first."""
        out = []
        try:
            files = sorted(self.folder.glob("*.json"), key=lambda p: -p.stat().st_mtime)
        except OSError:
            return []
        for p in files:
            try:
                out.append((Target.from_dict(json.loads(p.read_text("utf-8"))["target"]), p.stem))
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("Unreadable 3D result %s ignored", p.name)
        return out

    def save(self, t: Target, r: Result3D) -> None:
        """Keep *r*, in place of any earlier result for the same structure."""
        self.folder.mkdir(parents=True, exist_ok=True)
        earlier = [k for old, k in self.entries() if same_structure(old, t) and k != r.key]
        meta = {"target": t.to_dict(), "names": r.port_names, "nets": r.port_nets,
                "layers": r.port_layers, "title": r.title, "cells": r.cells,
                "fine_mm": r.fine_mm, "wall_s": r.wall_s, "line_z0": r.line_z0,
                "reciprocity": r.reciprocity, "mesh_change": r.mesh_change, "notes": r.notes,
                "z_ref": r.z_ref, "angles": r.port_angles,
                "quality": r.quality}
        tmp = self.folder / f"{r.key}.tmp.npz"
        np.savez_compressed(tmp, f=r.freqs_hz, s=r.s)
        os.replace(tmp, self.folder / f"{r.key}.npz")
        tj = self.folder / f"{r.key}.json.tmp"
        tj.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        os.replace(tj, self.folder / f"{r.key}.json")
        for k in earlier:
            self.remove(k)

    def load(self, key: str) -> Result3D | None:
        try:
            meta = json.loads((self.folder / f"{key}.json").read_text("utf-8"))
            with np.load(self.folder / f"{key}.npz", allow_pickle=False) as z:
                f, s = z["f"], z["s"]
            return Result3D(f, s, tuple(meta["names"]), tuple(meta["nets"]),
                            tuple(meta["layers"]), meta["title"], key, meta["cells"],
                            meta["fine_mm"], meta["wall_s"], tuple(meta["line_z0"]),
                            meta["reciprocity"], meta["mesh_change"], list(meta["notes"]),
                            z_ref=meta["z_ref"], port_angles=tuple(meta["angles"]),
                            quality=str(meta.get("quality", "")))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def remove(self, key: str) -> None:
        for ext in (".json", ".npz"):
            (self.folder / f"{key}{ext}").unlink(missing_ok=True)


def same_structure(a: Target, b: Target) -> bool:
    """Whether two targets are the same place on the board, whatever the
    frequency range or losses they are solved with."""
    return (a.kind, a.layer_id, a.part, len(a.places)) == (b.kind, b.layer_id, b.part,
                                                           len(b.places)) and all(
        n == m and same_place(x, y, u, v)
        for (n, x, y), (m, u, v) in zip(a.places, b.places, strict=True))


NOT_SOLVED, CURRENT, STALE = "", "solved", "out of date"


def state_of(board, t: Target, settings=None) -> tuple[str, Target, str]:
    """``(state, the target as it was solved, key)`` of the newest kept
    result for *t*'s place."""
    for old, key in Store.of(board).entries():
        if same_structure(t, old):
            return (CURRENT if _current_key(board, old, settings) == key else STALE), old, key
    return NOT_SOLVED, t, ""


def candidates(board, nets: Sequence[str], settings=None, *, f_max_hz: float = 30e9,
               losses: bool = True) -> list[Target]:
    """Everything on *nets* that can be put to a 3D solve: vias, plane
    crossings, and the footprints of the parts they end at."""
    from fysa.sim.models import part_kind
    out = find_targets(board, nets, settings, f_max_hz=f_max_hz, losses=losses)
    for comp in board.components:
        if comp.fitted and part_kind(comp.designator) in ("connector", "active") \
                and any(p.net in nets for p in comp.pins):
            t = footprint_target(board, comp.designator, nets, f_max_hz=f_max_hz, losses=losses)
            if len(t.places) <= MAX_PORTS // 2:
                out.append(t)
    return out


@dataclass
class Placed:
    """A kept result fitted into a graph: the circuit nodes of the ports the
    graph has (``ports``), and what it stands in for."""
    result: Result3D
    ports: list[int]
    nodes: list[str]
    vias: list[int]
    gap: int | None = None


def place_results(board, g, settings) -> tuple[list[Placed], list[str]]:
    """The kept results that stand in for vias and plane crossings of graph
    *g*, and notes on those that are out of date."""
    store = Store.of(board)
    entries = [(t, k) for t, k in store.entries() if t.kind != FOOTPRINT]
    if not entries or not board.copper_shapes:
        return [], []
    nets = set(g.nets)
    # Whole structures first (both vias of a pair when both nets are here),
    # then those with a net missing.
    entries.sort(key=lambda e: (not set(e[0].nets) <= nets, -len(e[0].places)))
    out: list[Placed] = []
    notes: list[str] = []
    stale: list[Target] = []
    used_v: set[int] = set()
    used_g: set[int] = set()
    for t, key in entries:
        if not set(t.nets) & nets:
            continue
        if t.kind == GAP:
            net, x, y = t.places[0]
            k = next((i for i, p in enumerate(g.gaps) if p.net == net and same_place(p.x, p.y, x, y)
                      and p.layer_id == t.layer_id), None)
            if k is None or k in used_g:
                continue
        else:
            here = {i: v for i, v in enumerate(g.vias) for net, x, y in t.places
                    if v["net"] == net and same_place(v["x"], v["y"], x, y)}
            if not here or used_v & set(here):
                continue
        if _current_key(board, t, settings) != key:
            stale.append(t)
            continue
        r = store.load(key)
        if r is None:
            continue
        if t.kind == GAP:
            assert k is not None
            used_g.add(k)
            # Port 0 leads on along the run (node b), port 1 back (node a).
            out.append(Placed(r, [1, 0], [g.gaps[k].a, g.gaps[k].b], [], k))
            continue
        nodes, ports = [], []
        for p, (net, lid) in enumerate(zip(r.port_nets, r.port_layers, strict=True)):
            v = next((v for v in here.values() if v["net"] == net), None)
            if v is not None:
                ports.append(p)
                nodes.append(v["nodes"][lid])
        _part_nodes(g, r, ports, nodes)
        used_v |= set(here)
        out.append(Placed(r, ports, nodes, sorted(here)))
    done = {(p[0], round(p[1], 2), round(p[2], 2)) for pl in out for i in pl.vias
            for p in [(g.vias[i]["net"], g.vias[i]["x"], g.vias[i]["y"])]}
    for t in stale:
        if not all((n, round(x, 2), round(y, 2)) in done for n, x, y in t.places):
            notes.append(f"The 3D result of the {t.label} no longer matches the board or the "
                         "settings and was not used; solve it again.")
    return out, notes


def _part_nodes(g, r: Result3D, ports: list[int], nodes: list[str]) -> None:
    """Two traces that meet at a via on one layer share a node in the graph,
    but have a port each in the solve. Where nothing but those traces' own
    pieces ends at the node, give each its own node (*nodes* and the pieces
    in *g* are changed); otherwise the ports stay joined, which leaves out
    only the short stretch between them."""
    for node in {n for n in nodes if nodes.count(n) > 1}:
        mine = [i for i, n in enumerate(nodes) if n == node]
        ends = [(k, e) for k, p in enumerate(g.lines) for e in ("a", "b") if getattr(p, e) == node]
        elsewhere = {*g.pins.values(), *(p.a for p in g.pad_stubs)}
        for p in (*g.coupled, *g.bundles):
            elsewhere |= {*p.near, *p.far}
        for p in g.gaps:
            elsewhere |= {p.a, p.b}
        if node in elsewhere or len(ends) != len(mine):
            continue
        pick: dict[int, tuple[int, str]] = {}
        for k, e in ends:
            path = g.lines[k].path
            if len(path) < 2:
                break
            (x0, y0), (x1, y1) = (path[0], path[1]) if e == "a" else (path[-1], path[-2])
            a = math.atan2(y1 - y0, x1 - x0)
            i = min(mine, key=lambda i: abs(math.remainder(r.port_angles[ports[i]] - a, math.tau)))
            pick.setdefault(i, (k, e))
        if len(pick) != len(mine):
            continue
        for i, (k, e) in pick.items():
            new = f"{node}|3d{ports[i]}"
            g.lines[k] = replace(g.lines[k], **{e: new})
            g.node_xy[new] = g.node_xy[node]
            nodes[i] = new


def _current_key(board, t: Target, settings) -> str:
    """The fingerprint *t* has on the board now; cached while the board's
    copper, stackup and via settings stay the same."""
    s = settings
    sig = (t, id(board.copper_shapes), id(board.stackup), s.via_measured, s.via_unused_pads,
           s.backdrill_nets, s.backdrill_stub_mm, s.plane_gaps) if s is not None else (t, None)
    cache = board.__dict__.setdefault("_keys3d", {})
    if sig not in cache:
        try:
            cache[sig] = model_for(board, t, settings).key()
        except ModelError:
            cache[sig] = ""
        except Exception:  # noqa: BLE001 - an odd board must not stop a simulation
            log.exception("3D model of %s failed", t.label)
            cache[sig] = ""
    return cache[sig]
