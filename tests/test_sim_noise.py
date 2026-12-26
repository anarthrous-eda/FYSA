"""Phase 2: the net graph, the net circuit and the crosstalk noise simulation,
on a synthetic board: a clock line beside an amplifier output that runs
through a series resistor into a filter capacitor and a converter input."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.coupling import run_scan
from fysa.importers.netclasses import match_nets, pairs_by_name
from fysa.project_file import ProjectFile
from fysa.signals import SignalRules, rule_nets
from fysa.sim.crosstalk import NoiseWhatIf, run_noise, simulate_victim
from fysa.sim.netcircuit import build_net_circuit
from fysa.sim.netgraph import build_graph
from fysa.sim.settings import SimSettings
from fysa.xnets import build_extended_nets

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup, tagged


def noisy_board(gap: float = 0.15, length: float = 30.0) -> DesignBuilder:
    w = 0.15
    y = gap + w
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "MCU", {"1": "SCLK"}, at=(0, 0))
    b.part("U2", "DEVICE", {"1": "SCLK"}, at=(length, 0))
    b.track("SCLK", (0, 0), (length, 0), width=w)
    b.part("U3", "OPAMP", {"1": "AIN", "2": "FB"}, at=(0, y))
    b.part("R2", "3k", {"1": "AIN", "2": "FB"}, at=(0, 3))
    b.track("AIN", (0, y), (length, y), width=w)
    b.part("R1", "100R", {"1": "AIN", "2": "AIN_F"}, at=(length, y))
    b.part("C1", "10nF", {"1": "AIN_F", "2": "GND"}, at=(length + 3, 3))
    b.part("U4", "ADC", {"1": "AIN_F"}, at=(length + 6, 3))
    return b


@pytest.fixture(scope="module")
def setup():
    board = noisy_board().board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    return board, project, x, scan


def test_graph_splices_the_coupled_stretch(setup):
    board, _p, _x, scan = setup
    (pair,) = scan.pairs
    g = build_graph(board, ["SCLK", "AIN"], pair.stretches)
    assert len(g.coupled) == 1 and g.coupled[0].length_mm == pytest.approx(30.0, abs=0.5)
    # Both lines are wholly coupled, so no plain line sections remain.
    assert not [p for p in g.lines if p.length_mm > 0.6]
    assert ("U1", "1") in g.pins and ("U3", "1") in g.pins


def test_net_circuit_brings_in_the_filter(setup):
    board, _p, _x, _scan = setup
    nc = build_net_circuit(board, ["AIN"], depth=2)
    kinds = sorted(p[1] for p in nc.passives)
    assert kinds == ["C", "R", "R"]
    assert "AIN_F" in nc.lumped_nets
    # Unmodelled active pins default to 1 kohm.
    assert nc.pin_models[("U4", "1")].r_ohm == pytest.approx(1000.0)


def test_noise_on_the_victim(setup):
    board, project, x, scan = setup
    res = run_noise(board, project, x, scan)
    (v,) = res.victims
    assert v.source_pin == "U3.1"            # the amplifier output (feedback via R2)
    assert v.receiver_pin == "U4.1"          # behind the series R and filter C
    assert v.aggressors[0].driver in ("U1.1", "U2.1")
    assert v.peak_victim_v > 1e-3            # a 1 ns, 3.3 V clock 0.15 mm away
    assert v.peak_rx_v < v.peak_victim_v     # the filter takes most of it out
    assert 100.0 <= v.band_hz <= 10e6
    assert v.inband_rms_v >= 0.0 and v.rectified_v >= 0.0
    assert len(v.t) == len(v.v_rx) > 100


def test_whatifs_reduce_noise(setup):
    board, project, x, scan = setup
    (pair,) = scan.pairs
    s = SimSettings()

    def peak(w):
        return simulate_victim(board, project, x, "AIN", [pair], settings=s, whatif=w
                               ).peak_victim_v
    base = peak(NoiseWhatIf())
    assert peak(NoiseWhatIf("slower", rise_s=4e-9)) < 0.5 * base
    assert peak(NoiseWhatIf("series R", series_r_ohm=100.0)) < base
    assert peak(NoiseWhatIf("guard", guard=True)) < 0.7 * base


def test_signal_rules_pick_nets():
    board = noisy_board().board()
    rules = SignalRules(aggressor_patterns=("SCL?",), victim_patterns=("re:AIN(_F)?",))
    aggs, vics = rule_nets(board, rules)
    assert aggs == ["SCLK"] and set(vics) == {"AIN", "AIN_F"}
    assert match_nets(["P01_X", "P41_X", "P00_Y"], ["P[0-3][0-2]_X"]) == ["P01_X"]
    assert SignalRules.from_dict(rules.to_dict()) == rules


def test_rules_feed_the_scan():
    board = noisy_board().board()
    p = ProjectFile(signal_rules=SignalRules(aggressor_patterns=("SCLK",),
                                             victim_patterns=("AIN",)).to_dict())
    scan = run_scan(board, p)
    assert scan.aggressors_from == "rules" and scan.victims_from == "rules"
    assert [(q.aggressor, q.victim) for q in scan.pairs] == [("SCLK", "AIN")]


def test_pairs_by_name():
    pairs = pairs_by_name(["USB_P", "USB_N", "CLK+", "CLK-", "LONE_P", "DATA"])
    assert {(p.positive, p.negative) for p in pairs} == {("USB_P", "USB_N"),
                                                          ("CLK+", "CLK-")}


def test_settings_round_trip():
    s = SimSettings(clock_hz=25e6, losses=False, ffe_taps="-0.1, 0.9")
    assert SimSettings.from_dict(s.to_dict()) == s
    # A roughness saved in metres by an earlier version.
    assert SimSettings.from_dict({"roughness_um": 1.5e-6}).roughness_um == 1.5
    assert s.changed() == {"clock_hz": 25e6, "losses": False, "ffe_taps": "-0.1, 0.9"}
    assert s.ffe() == [-0.1, 0.9]
    assert np.isclose(SimSettings().fmax(), 5e9)


# --- Phase 3: supply path and budget --------------------------------------------------

def supplied_board(bead: bool = False) -> DesignBuilder:
    """The noisy board with supplies: the bus parts on 3V3, the amplifier on
    2V5_A made from 3V3 by a regulator (or a ferrite bead)."""
    b = noisy_board()
    b.part("C3", "100nF", {"1": "3V3", "2": "GND"}, at=(-5, -8))
    b.part("C4", "1uF", {"1": "2V5_A", "2": "GND"}, at=(-5, -11))
    if bead:
        b.part("FB1", "600R@100MHz", {"1": "3V3", "2": "2V5_A"}, at=(-5, -14))
    else:
        b.part("U5", "LDO 2.5V", {"1": "3V3", "2": "2V5_A", "3": "GND"}, at=(-5, -14))
    return b


def _with_supply_pins(b: DesignBuilder) -> DesignBuilder:
    # Supply pins on the driving MCU and the amplifier (extra pads at the parts).
    from fysa.importers.altium.extract import Pt2D, RawPad
    idx = {c.designator: i for i, c in enumerate(b.components)}
    for des, net in (("U1", "3V3"), ("U3", "2V5_A")):
        ci = idx[des]
        c0 = b.components[ci].center
        b.pads.append(RawPad(center=Pt2D(c0.x - 2, c0.y - 2), width_mm=0.5, height_mm=0.5,
                             hole_mm=0.0, shape=2, rotation_deg=0.0, layer_id=1,
                             net_index=b.net(net), designator="V", component_index=ci,
                             is_through_hole=False, is_smt=True))
    return b


@pytest.mark.parametrize("bead", [False, True])
def test_supply_path_reaches_the_victim(bead):
    from fysa.sim.supply import rail_chain, find_hops, run_supply
    board = _with_supply_pins(supplied_board(bead)).board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    noise = run_noise(board, project, x, scan)
    hops = find_hops(board)
    assert not [h for h in hops if h.part == "U3"]      # an amplifier is not a regulator
    chain = rail_chain(hops, "3V3", "2V5_A")
    assert chain is not None and chain[0].kind == ("filter" if bead else "regulator")
    res = run_supply(board, project, x, scan, noise)
    assert res.rail_current["3V3"] > 0
    (bud,) = res.budgets
    paths = {ln.path for ln in bud.lines}
    assert {"crosstalk", "supply"} <= paths
    sup = [ln for ln in bud.lines if ln.path == "supply"]
    assert all(ln.peak_v > 0 for ln in sup)
    assert bud.peak_v >= max(ln.peak_v for ln in bud.lines if ln.in_total)


def test_supply_line_per_rail_not_per_pin():
    # A part with several pins on one rail gets one supply line for it (the
    # path depends only on the rail); a second pin used to repeat the line.
    from fysa.importers.altium.extract import Pt2D, RawPad
    from fysa.sim.supply import run_supply
    b = _with_supply_pins(supplied_board())
    ci = next(i for i, c in enumerate(b.components) if c.designator == "U3")
    c0 = b.components[ci].center
    b.pads.append(RawPad(center=Pt2D(c0.x + 2, c0.y - 2), width_mm=0.5, height_mm=0.5,
                         hole_mm=0.0, shape=2, rotation_deg=0.0, layer_id=1,
                         net_index=b.net("2V5_A"), designator="V2", component_index=ci,
                         is_through_hole=False, is_smt=True))
    board = b.board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    res = run_supply(board, project, x, scan, run_noise(board, project, x, scan))
    (bud,) = res.budgets
    sup = [(ln.source, ln.detail) for ln in bud.lines if ln.path == "supply"]
    assert sup and len(sup) == len(set(sup))


def test_table_numbers_never_in_exponent_form():
    from fysa.viewer.sim_tabs import _num
    assert _num(67200.0) == "67,200"
    assert _num(289000.0) == "289,000"
    assert _num(213.4) == "213"
    assert _num(0.0404) == "0.0404"
    assert _num(0.0) == "0"
