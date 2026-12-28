"""What-if's via block: the barrel and stubs of board mode's via model."""
from __future__ import annotations

import math

import numpy as np
import pytest

from fysa.prelayout.from_board import _Builder, _build_pieces, _finish
from fysa.prelayout.lines import via_line
from fysa.prelayout.netlist import build
from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Block, Topology
from fysa.sim.models import ModelSet
from fysa.sim.netgraph import barrel_z0, build_graph
from fysa.sim.settings import SimSettings

from .design_builder import DesignBuilder
from .test_targets_checks import four_layer_stackup, via_board

VIA = {"length_mm": 0.4, "stub_a_mm": 0.3, "stub_b_mm": 1.2, "drill_mm": 0.25,
       "antipad_mm": 0.8, "er": 4.0}


def link(middle: list[dict], wires: list, diff: bool = False) -> Topology:
    """A 50 ps edge through *middle* (pins M.a to M.b) between two lines."""
    line = {"diff": diff, "length_mm": 20}
    return Topology.from_dict({
        "settings": {"stimulus": {"kind": "prbs", "bit_rate_mbps": 5000, "n_bits": 31}},
        "blocks": [{"id": "U1", "type": "driver", "params": {
                        "diff": diff, "r_out_ohm": 50, "rise_ps": 50, "fall_ps": 50}},
                   {"id": "T1", "type": "tline", "params": line}, *middle,
                   {"id": "T2", "type": "tline", "params": line},
                   {"id": "U2", "type": "receiver", "params": {"diff": diff, "c_in_pf": 0.2}}],
        "wires": [["U1.out", "T1.a"], ["T1.b", "M.a"], ["M.b", "T2.a"], ["T2.b", "U2.in"],
                  *wires]})


def wave(topo: Topology) -> np.ndarray:
    assert not topo.problems(), topo.problems()
    case = simulate(topo).cases[0]
    assert not case.error, case.error
    return np.asarray(case.probes["U2.in"].v)


def test_a_via_is_its_barrel_with_an_open_line_for_each_stub():
    z0 = 60 / math.sqrt(4.0) * math.log(0.8 / 0.25)
    assert barrel_z0(0.25, 0.8, 4.0) == pytest.approx(z0)

    def piece(name: str, mm: float) -> dict:
        return {"id": name, "type": "tline", "params": {
            "z0_ohm": z0, "eps_eff": 4.0, "length_mm": mm}}
    via = wave(link([{"id": "M", "type": "via", "params": VIA}], []))
    lines = wave(link([piece("M", 0.4), piece("SA", 0.3), piece("SB", 1.2)],
                      [["M.a", "SA.a"], ["M.b", "SB.a"]]))
    assert via == pytest.approx(lines, abs=1e-6)
    bare = wave(link([{"id": "M", "type": "via",
                       "params": {**VIA, "stub_a_mm": 0, "stub_b_mm": 0}}], []))
    assert np.max(np.abs(via - bare)) > 0.01        # the stubs do something


def test_summary_gives_impedance_stub_resonance_and_delay():
    lm = via_line(Block("V1", "via", VIA))
    assert lm.delay_s == pytest.approx(0.4e-3 * 2 / 299_792_458.0)
    # A quarter wave of the longer stub: c / (4 x 1.2 mm x 2) = 31.2 GHz.
    assert lm.summary == "Z0 34.9 ohm, stub resonance 31.2 GHz, 2.67 ps"
    typed = via_line(Block("V1", "via", {"definition": "impedance", "z0_ohm": 42}))
    assert typed.impedance == 42 and "stub" not in typed.summary


def test_reversing_a_via_in_a_pair_keeps_each_stub_on_its_layer():
    bld = _Builder(None, None, SimSettings(), ModelSet())
    via = bld.topo.add_block("via", block_id="V1", params=VIA.copy())
    bld.attach("load", "V1.a")
    bld.attach("source", "V1.b")
    bld.orient_pair_lines(["source"])
    assert bld.node_pins["source"] == ["V1.a"]
    assert bld.node_pins["load"] == ["V1.b"]
    assert via.p("stub_a_mm") == VIA["stub_b_mm"]
    assert via.p("stub_b_mm") == VIA["stub_a_mm"]


def test_a_pair_is_two_uncoupled_barrels():
    lm = via_line(Block("V1", "via", {**VIA, "diff": True}))
    assert lm.n == 2 and lm.L[0, 1] == 0 and lm.C[0, 1] == 0
    t = link([{"id": "M", "type": "via", "params": {**VIA, "diff": True}}], [], diff=True)
    assert np.ptp(wave(t)) > 0.1
    # Barrel and two stubs, both legs each.
    assert sum("stub" in b for _a, b in build(t).conductors) == 4


@pytest.mark.parametrize(("params", "says"), [
    ({"length_mm": 0}, "length between the two layers"),
    ({"drill_mm": 0}, "drilled hole must be above 0"),
    ({"antipad_mm": 0.2}, "antipad must be wider"),
    ({"definition": "impedance", "z0_ohm": 0}, "impedance must be above 0"),
    ({"er": 0.5}, "Dk must be at least 1")])
def test_impossible_vias_are_refused(params, says):
    t = link([{"id": "M", "type": "via", "params": {**VIA, **params}}], [])
    assert any(says in p for p in t.problems())


def test_a_stub_can_be_swept_and_the_block_saved(tmp_path):
    t = link([{"id": "M", "type": "via", "params": VIA}], [])
    assert Topology.load(t.save(tmp_path / "v.whatif")).block("M").params == VIA
    t = Topology.from_dict({**t.to_dict(), "sweeps": [
        {"target": "M.stub_b_mm", "values": [0, 1.2]}]})
    res = simulate(t)
    assert len(res.cases) == 2 and not any(c.error for c in res.cases)


def sent(board) -> tuple[Topology, object]:
    g = build_graph(board, ["SIG"])
    bld = _Builder(board, None, SimSettings(), ModelSet())
    _build_pieces(bld, g)
    return _finish(bld, g), g


def test_a_board_via_is_sent_as_a_via_block():
    topo, g = sent(via_board(pours=True, return_via=None))
    (via,) = [b for b in topo.blocks if b.type == "via"]
    assert via_line(via).impedance == pytest.approx(g.barrels[0].z0, rel=1e-3)
    assert via.p("length_mm") == pytest.approx(g.barrels[0].length_mm, abs=1e-3)
    assert via.p("antipad_mm") == pytest.approx(1.2, rel=0.02)
    assert via.p("stub_a_mm") == via.p("stub_b_mm") == 0


def test_a_board_vias_stub_comes_with_it():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.track("SIG", (0, 0), (15, 0), width=0.15, layer=1)
    d.via("SIG", 15, 0, start=1, end=32)
    d.track("SIG", (15, 0), (30, 0), width=0.15, layer=2)
    topo, g = sent(d.board())
    (stub,) = [p for p in g.barrels if p.stub]
    (via,) = [b for b in topo.blocks if b.type == "via"]
    assert stub.length_mm > 0
    ends = [via.p("stub_a_mm"), via.p("stub_b_mm")]
    assert sorted(ends) == pytest.approx([0, stub.length_mm], abs=1e-3)
    # The stub hangs from the layer-2 end.
    lower = "a" if ends[0] else "b"
    assert any(f"{via.id}.{lower}" in w and any("T_" in r for r in w) for w in topo.wires)
    assert not any(b.id.startswith("VIA_STUB") for b in topo.blocks)


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_a_via_passes_dc(engine):
    """Its two ends settle to the same level into a load (the driver starts
    high: from 0 V an open circuit would look right too)."""
    t = Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": [{"id": "U1", "type": "driver", "params": {"r_out_ohm": 50, "invert": True}},
                   {"id": "V1", "type": "via", "params": VIA},
                   {"id": "RT", "type": "termination", "params": {"r_ohm": 50}}],
        "wires": [["U1.out", "V1.a"], ["V1.b", "RT.a"]]})
    far = simulate(t, engine=engine).cases[0].probes["RT.a"].v
    assert np.median(far[: len(far) // 5]) == pytest.approx(1.65, abs=0.01)
