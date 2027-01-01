"""Placement of coupled paths. Keep the drawing independent of electrical pin order."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fysa.prelayout.topology import Topology


def _right(ref: str) -> bool:
    return ref.partition(".")[2].partition(".")[0].startswith(("b", "out"))


def _through_wires(topo: Topology) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """Bypass open stubs for *placement* and remember the pin each taps.

    Three pins on one node can be saved as A--stub.a and stub.a--B.
    Treating the stub as a series link reverses the entire remaining path.
    If its open end has since been wired by the user, it is no longer a stub.
    """
    # A saved pair connection and two explicit leg connections have the
    # same through paths, including when one leg has a separate tap.
    physical = topo.physical_wires()
    stubs = {b.id for b in topo.blocks if b.type == "tline" and b.origin.get("stub")}
    if not stubs:
        return physical, {}
    for a, b in physical:
        for ref in (a, b):
            if ref.partition(".")[2].partition(".")[0] == "b":
                stubs.discard(ref.partition(".")[0])
    hosts = {}
    for a, b in physical:
        for ref, other in ((a, b), (b, a)):
            name = ref.partition(".")[0]
            if name in stubs and other.partition(".")[0] not in stubs:
                hosts.setdefault(name, other)
    wires = []
    for a, b in physical:
        a = hosts.get(a.partition(".")[0], a)
        b = hosts.get(b.partition(".")[0], b)
        if a != b:
            wires.append((a, b))
    return wires, hosts


def mirrored_blocks(topo: Topology) -> set[str]:
    """Face adjacent ports towards one another, starting at the main source.

    A board section can be digitised in either direction. Two conductors of
    a coupled line can even carry data in opposite directions. Only the drawing
    changes: the solver and the editor keep the original pins and polarity.
    """
    graph = defaultdict(list)
    wires, stubs = _through_wires(topo)
    for a, b in wires:
        u, v = a.partition(".")[0], b.partition(".")[0]
        swap = _right(a) == _right(b)
        graph[u].append((v, swap))
        graph[v].append((u, swap))
    sources = sorted((b for b in topo.blocks if b.type == "driver"),
                     key=lambda b: b.p("data") != "main")
    seen = {b.id for b in topo.blocks if b.type in ("ground", "nport", "termination")}
    flipped = set()
    for source in sources:
        if source.id in seen:
            continue
        seen.add(source.id)
        queue = deque([source.id])
        while queue:
            parent = queue.popleft()
            for child, swap in graph[parent]:
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
                    if (parent in flipped) != swap:
                        flipped.add(child)
    for stub, ref in stubs.items():
        if _right(ref) == (ref.partition(".")[0] in flipped):
            flipped.add(stub)
    return flipped


def channel_positions(topo: Topology) -> dict[str, tuple[float, float]]:
    """Align parallel paths, leaving space for the longest chain between taps.

    Rank the physical symbols left to right. Independently trace each conductor
    through a coupled symbol to keep neighbouring runs in the same vertical
    order as its pins. Fall back to the tree layout for cycles.
    """
    from fysa.prelayout.topology import GRID, bundle_pitch

    blocks = {b.id: b for b in topo.blocks}
    coupled = {b.id: len(b.pins()) // 2 for b in topo.blocks if b.type == "coupled"}
    grounds = {k for k, b in blocks.items() if b.type == "ground"}
    wires, stubs = _through_wires(topo)
    if not (coupled or grounds or stubs):
        return {}
    flipped = mirrored_blocks(topo)
    next_blocks = defaultdict(list)
    hosts = {}
    for a, b in wires:
        u, v = a.partition(".")[0], b.partition(".")[0]
        if u in grounds or v in grounds:
            hosts.setdefault(u if u in grounds else v, b if u in grounds else a)
    # A shunt belongs beside the point it taps, never in the middle of
    # the through path. Its other end may have been entered first.
    shunts = {pin.partition(".")[0] for pin in hosts.values()}
    shunts &= {k for k, b in blocks.items() if b.type in ("resistor", "capacitor", "inductor")}
    inputs = dict.fromkeys(blocks.keys() - grounds - shunts - stubs.keys(), 0)
    neighbours = defaultdict(list)

    def channel(ref: str) -> tuple[str, str]:
        name, _, pin = ref.partition(".")
        if name in coupled:
            return name, pin[1:]
        return name, pin.rpartition(".")[2] if "." in pin else ""

    for a, b in wires:
        u, v = a.partition(".")[0], b.partition(".")[0]
        if u not in blocks or v not in blocks or u == v:
            continue
        if u in grounds or v in grounds:
            continue
        if u in shunts or v in shunts:
            hosts.setdefault(u if u in shunts else v, b if u in shunts else a)
            continue
        neighbours[channel(a)].append(channel(b))
        neighbours[channel(b)].append(channel(a))
        if _right(a) == (u in flipped):
            u, v = v, u
        next_blocks[u].append(v)
        inputs[v] += 1

    ranks = dict.fromkeys(inputs, 0)
    queue = deque(k for k in inputs if not inputs[k])
    order = []
    while queue:
        u = queue.popleft()
        order.append(u)
        for v in next_blocks[u]:
            ranks[v] = max(ranks[v], ranks[u] + 1)
            inputs[v] -= 1
            if not inputs[v]:
                queue.append(v)
    if any(inputs.values()):
        return {}

    # Centre shorter runs between the same two coupled sections. For example,
    # put a continuous trace opposite the middle of a via / trace / via path.
    latest = ranks.copy()
    for k in reversed(order):
        if next_blocks[k] and blocks[k].type != "driver":
            latest[k] = min(latest[v] for v in next_blocks[k]) - 1
            ranks[k] = (ranks[k] + latest[k]) // 2

    rows = defaultdict(list)
    lanes = {}
    row = 0
    # Start at the widest bundle. Also give independent signals their own
    # rows, even when they have no stretches coupled to any other signal.
    bundles = sorted(coupled, key=lambda k: (-coupled[k], ranks[k], k))
    seeds = [(k, str(i + 1)) for k in bundles for i in range(coupled[k])]
    seeds.extend(neighbours)
    for seed in seeds:
        if seed in lanes:
            continue
        lanes[seed] = row
        pending = [seed]
        while pending:
            pin = pending.pop()
            rows[pin[0]].append(row)
            for other in neighbours[pin]:
                if other not in lanes:
                    lanes[other] = row
                    pending.append(other)
        row += 1

    pos = {}
    bottom = {}
    pitch = 400 if stubs else 200
    col_pitch = max(240.0, bundle_pitch(max(coupled.values(), default=2)))
    top_count = Counter(ranks[k] for k in ranks if rows[k] == [0])
    for k in sorted(ranks, key=lambda k: (ranks[k], min(rows[k], default=row), k)):
        col = ranks[k]
        # The centre of a coupled symbol sits between the conductors it serves.
        centre = (min(rows[k]) + max(rows[k])) * 0.5 if rows[k] else row
        height = 60 + (coupled.get(k, 2) - 2) * 2 * GRID
        y = round((centre * pitch + 30 - height / 2) / GRID) * GRID
        if rows[k] == [0]:
            y -= (top_count[col] - 1) * 200
        y = max(y, bottom.get(col, y))
        pos[k] = (col * col_pitch, y)
        bottom[col] = y + ((height + 140 + GRID - 1) // GRID) * GRID
    hosts.update(stubs)
    for k in sorted(stubs) + sorted(shunts) + sorted(grounds):
        ref = hosts.get(k, "")
        host = ref.partition(".")[0]
        x, y = pos.get(host, (0, 0))
        side = 1 if _right(ref) != (host in flipped) else -1
        if k in grounds:
            x += side * 180
            y += 40
        else:
            x += side * col_pitch
        if k in grounds and host in pos and any(
                abs(x - px) < 160 and abs(y - py) < 160 for px, py in pos.values()):
            # No room beside its part. Put it under that part's pin: a row
            # further away its wire would run along another signal's.
            hx, hy = pos[host]
            below = hx + side * 40, hy + 80
            if all(abs(below[0] - px) >= 120 or abs(below[1] - py) >= 80
                   for px, py in pos.values()):
                pos[k] = below
                continue
        step = 0 if k in grounds else 1
        direction = 1
        if k in stubs and host in coupled:
            # Fan out from each channel in pin order, leaving the through
            # wires on the inside and their open ends on the outside.
            lane = lanes.get(channel(ref))
            if lane is not None:
                y = lane * pitch
                direction = -1 if y < pos[host][1] else 1
        while True:
            yy = y + direction * step * 200
            if all(abs(x - px) >= 160 or abs(yy - py) >= 160 for px, py in pos.values()):
                pos[k] = (x, yy)
                break
            step = -step if step > 0 else 1 - step
    return pos
