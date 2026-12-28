"""Auto-layout of What-if buses and pairs, including files without positions."""

import pytest

from fysa.prelayout.templates import crosstalk, multidrop, split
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


def test_breakouts_stay_above_and_below_the_pair_without_saved_positions(tmp_path):
    t = split()
    pos = _positions(t)
    assert pos["TX"][1] == pos["T1"][1] == pos["RX"][1]
    for end in ("TX", "RX"):
        x, y = pos[end]
        px, py = pos[end + "_P"]
        nx, ny = pos[end + "_N"]
        assert px == nx and min(x, pos["T1"][0]) < px < max(x, pos["T1"][0])
        assert y - py == ny - y >= 80
    t.blocks.reverse()
    t.wires = [(b, a) for a, b in reversed(t.wires)]
    for b in t.blocks:
        b.pos = None
    assert _positions(Topology.load(t.save(tmp_path / "pair.whatif"))) == pos


def test_unequal_legs_rejoin_after_the_longer_run():
    t = split()
    t.remove_block("TX_P")
    t.connect("TX.out.p", "T1.a.p")
    t.remove_block("RX_N")
    t.add_block("coupled", block_id="X")
    t.disconnect("RX_P.b", "RX.in.p")
    t.connect("RX_P.b", "X.a1")
    t.connect("T1.b.n", "X.a2")
    t.connect("X.b1", "RX.in.p")
    t.connect("X.b2", "RX.in.n")
    auto_layout(t)
    pos = _positions(t)
    assert pos["TX"][1] == pos["T1"][1] == pos["X"][1] == pos["RX"][1]
    assert pos["TX_N"][1] > pos["T1"][1] > pos["RX_P"][1]
    xs = [pos[k][0] for k in ("TX", "TX_N", "T1", "RX_P", "X", "RX")]
    assert xs == sorted(set(xs))


@pytest.mark.parametrize("n", [2, 5, 8])
def test_coupled_line_centres_between_single_ended_channels(n):
    t = Topology()
    t.add_block("coupled", params={"n_lines": n}, block_id="X")
    for i in reversed(range(1, n + 1)):
        t.add_block("driver", block_id=f"D{i}")
        t.add_block("receiver", block_id=f"R{i}")
        t.connect(f"D{i}.out", f"X.a{i}")
        t.connect(f"X.b{i}", f"R{i}.in")
    auto_layout(t)
    pos = _positions(t)
    rows = [pos[f"D{i}"][1] for i in range(1, n + 1)]
    assert rows == sorted(set(rows)) == [pos[f"R{i}"][1] for i in range(1, n + 1)]
    assert (rows[0] + rows[-1]) / 2 == pos["X"][1] + (n - 2) * GRID


def test_single_coupled_section_with_opposing_drivers():
    t = crosstalk()
    t.disconnect("VIC.out", "X1.a2")
    t.disconnect("X1.b2", "VIC_RX.in")
    t.connect("VIC.out", "X1.b2")
    t.connect("X1.a2", "VIC_RX.in")
    auto_layout(t)
    pos = _positions(t)
    assert pos["AGG"][0] < pos["X1"][0] < pos["AGG_RX"][0]
    assert pos["VIC_RX"][0] < pos["X1"][0] < pos["VIC"][0]
    assert pos["VIC_RX"][1] == pos["VIC"][1]


def test_split_pair_with_a_shunt_keeps_legs_aligned_across_pair_wires():
    t = split()
    t.add_block("tline", params={"diff": True}, block_id="T2")
    for leg in ("p", "n"):
        end = f"TX_{leg.upper()}.b"
        t.disconnect(end, f"T1.a.{leg}")
        t.connect(end, f"T2.a.{leg}")
    t.connect("T2.b", "T1.a")
    t.add_block("capacitor", block_id="C")
    t.add_block("ground", block_id="G")
    t.connect("TX_P.b", "C.a")
    t.connect("C.b", "G.g")
    auto_layout(t)
    pos = _positions(t)
    assert pos["TX"][1] == pos["T2"][1] == pos["T1"][1] == pos["RX"][1]
    assert pos["TX_P"][1] == pos["RX_P"][1] < pos["TX"][1]
    assert pos["TX_N"][1] == pos["RX_N"][1] > pos["TX"][1]
    t.wires = t.physical_wires()
    auto_layout(t)
    assert _positions(t) == pos


def test_multidrop_pair_wires_and_individual_legs_give_the_same_layout():
    t = multidrop()
    for b in t.blocks:
        if b.type == "termination":
            b.params["mode"] = "diff"
        else:
            b.params["diff"] = True
    auto_layout(t)
    expected = _positions(t)
    assert expected["S1"][1] == expected["U4"][1] > expected["RT1"][1]
    t.wires = t.physical_wires()
    auto_layout(t)
    assert _positions(t) == expected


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
