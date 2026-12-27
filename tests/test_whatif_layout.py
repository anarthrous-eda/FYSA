"""Auto-layout of What-if buses, including schematic files without positions."""

import pytest

from fysa.prelayout.templates import crosstalk, multidrop
from fysa.prelayout.topology import GRID, Topology, auto_layout


def test_individually_editable_tracks_can_form_a_long_unbranched_path():
    t = Topology()
    t.add_block("driver", block_id="TX")
    last = "TX.out"
    for index in range(1100):
        line = t.add_block("tline", block_id=f"T{index}")
        t.connect(last, f"{line.id}.a")
        last = f"{line.id}.b"
    t.add_block("receiver", block_id="RX")
    t.connect(last, "RX.in")
    auto_layout(t)
    positions = _positions(t)
    assert positions["RX"][0] > positions["T1099"][0]
    assert all(y == 0 for _, y in positions.values())


def _positions(t: Topology) -> dict[str, tuple[float, float]]:
    out = {}
    for b in t.blocks:
        assert b.pos is not None
        assert all(v % GRID == 0 for v in b.pos)
        out[b.id] = b.pos
    assert len(set(out.values())) == len(t.blocks)
    return out


def test_multidrop_keeps_termination_on_trunk_and_all_drops_below():
    t = multidrop()
    pos = _positions(t)
    trunk = [pos[k] for k in ("U1", "T1", "T2", "T3", "RT1")]
    assert len({y for x, y in trunk}) == 1
    assert trunk == sorted(trunk)
    drops = [pos[k] for k in ("S1", "U2", "S2", "U3", "S3", "U4")]
    assert len({y for x, y in drops}) == 1
    assert drops[0][1] > trunk[0][1]
    # Leave space for the centered values, receiver badges and next tap.
    assert all(b[0] - a[0] >= 150 for a, b in zip(drops, drops[1:], strict=False))
    for i in range(1, 4):
        assert trunk[i][0] < pos[f"S{i}"][0] < trunk[i + 1][0]


def test_bus_independent_of_order_names_and_values():
    t = multidrop()
    original = _positions(t)
    t.rename_block("S2", "long_branch")
    original["long_branch"] = original.pop("S2")
    t.block("long_branch").params["length_mm"] = 300
    t.blocks.reverse()
    t.wires = [(b, a) for a, b in reversed(t.wires)]
    for b in t.blocks:
        b.pos = None
    before = t.to_dict()
    auto_layout(t)
    assert _positions(t) == original
    after = t.to_dict()
    for block in after["blocks"]:
        del block["pos"]
    assert before == after


@pytest.mark.parametrize("stub", [False, True])
def test_unterminated_bus_with_and_without_stubs(stub):
    t = multidrop()
    t.remove_block("RT1")
    if not stub:
        for i in range(1, 4):
            t.remove_block(f"S{i}")
            t.connect(f"T{i}.b", f"U{i + 1}.in")
    auto_layout(t)
    pos = _positions(t)
    assert pos["T1"][1] == pos["T2"][1] == pos["T3"][1]
    assert pos["U2"][1] == pos["U3"][1] == pos["U4"][1] > pos["T1"][1]


def test_load_fills_only_missing_positions(tmp_path):
    t = multidrop()
    expected = t.block("U4").pos
    t.block("U4").pos = None
    t.block("S1").pos = (320, 460)
    loaded = Topology.load(t.save(tmp_path / "edited.whatif"))
    assert loaded.block("S1").pos == (320, 460)
    assert loaded.block("U4").pos == expected


def test_non_bus_trees_and_disconnected_blocks_still_get_positions():
    t = crosstalk()
    t.add_block("resistor", block_id="R")
    t.add_block("ground", block_id="G")
    t.connect("R.b", "G.g")
    auto_layout(t)
    pos = _positions(t)
    assert pos["AGG"][0] == pos["VIC"][0] < pos["X1"][0]
    assert pos["G"][1] > pos["R"][1]
    bus = multidrop()
    bus.add_block("receiver", block_id="extra")
    bus.connect("S2.b", "extra.in")
    auto_layout(bus)
    _positions(bus)
