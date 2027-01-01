"""Board mode and SI Lab on the same signals: does Open in SI Lab carry the
circuit over, and do the two simulators then give the same waveforms?

The demo board's signals are run twice with one set of settings, drivers and
loads: by board mode's own analyses (Signal Integrity, Channels, Noise), and by
exporting them with :func:`topology_from_selection` and running the schematic.
Waveforms are compared point by point on one time axis, with no alignment.
Board mode's receiver clamp estimate is off: SI Lab's linear engine has none.

What is left between the two, by design: the export has no width-step
capacitance, sends a via as one lossless line with its inductance at 1 GHz, and
gives a line a loss tangent that does not change its Dk.
"""
from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pytest

from fysa.board import load_board
from fysa.cli_sim import _attach_copper, _xnets
from fysa.coupling import run_scan
from fysa.prelayout.from_board import topology_from_selection
from fysa.prelayout.netlist import build
from fysa.prelayout.run import simulate
from fysa.project_file import ProjectFile, load_beside
from fysa.sim.channel import simulate_channel
from fysa.sim.crosstalk import simulate_victim
from fysa.sim.models import DRIVER, RECEIVER, ModelSet
from fysa.sim.netcircuit import active_pins, build_net_circuit
from fysa.sim.settings import SimSettings
from fysa.sim.si import simulate_net
from fysa.xnets import build_extended_nets, part_value

from .conftest import REPO
from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup

SETTINGS = SimSettings(rx_clamps=False)
SPI = ["SPI_SCK", "SPI_MOSI", "SPI_MISO", "SPI_CS"]
EIGHT = [*SPI, "AIN", "LINK_P", "LINK_N", "STEPPED"]
#: Real loads on AIN. Without them board mode's Noise takes 1 kohm at every pin
#: of a victim with no model, where the export has its driver and receivers.
AIN_PINS = {"U3.3": {"r": 40.0, "role": "driver"}, "U2.1": {"c": 5e-12, "role": "receiver"},
            "U3.4": {"c": 5e-12, "role": "receiver"}}


@pytest.fixture(scope="module")
def demo():
    design = REPO / "ExampleDesigns" / "Demo_Board" / "Demo_Board.kicad_pcb"
    project = load_beside(design)
    board = load_board(design)
    board.set_stackup_overrides(project.stackup_overrides)
    _attach_copper(board)
    return board, project, _xnets(board, project)


def _run(topo, engine="live", per_edge=24, **stimulus):
    topo = topo.copy()
    topo.settings["stimulus"].update(stimulus)
    topo.settings["samples_per_edge"] = per_edge
    (case,) = simulate(topo, engine=engine).cases
    assert case.error is None, case.error
    return case


def _at(case, probe, t, period):
    """The waveform at *probe* at the times *t* of a repeating pattern."""
    v = case.probes[probe].v
    return np.interp(np.mod(t, period), np.append(case.t, period), np.append(v, v[0]))


def _off(board_v, lab_v):
    """``(largest, rms)`` difference as a share of the board's swing."""
    e = (lab_v - board_v) / np.ptp(board_v)
    return float(np.abs(e).max()), float(np.sqrt(np.mean(e ** 2)))


# --- what the export carries over -----------------------------------------------------

def test_export_has_all_the_routed_copper(demo):
    """Every signal's track length, against the board file's tracks and arcs."""
    board, project, x = demo
    topo = topology_from_selection(board, project, EIGHT, pairs=[("LINK_P", "LINK_N")],
                                   settings=SETTINGS, pads=False, xnets=x)
    got: dict[str, float] = {}
    for b in topo.blocks:
        if b.type in ("tline", "coupled"):
            for net in b.origin["nets"]:
                got[net] = got.get(net, 0.0) + b.p("length_mm")
    want: dict[str, float] = {}
    for (net, _layer), runs in board.traces.items():
        want[net] = want.get(net, 0.0) + sum(r.length_mm for r in runs)
    nets = {n for name in EIGHT for n in x.of(name).nets}
    assert set(got) == nets
    for net in nets:
        assert got[net] == pytest.approx(want[net], rel=0.01), net


def test_export_has_the_pins_parts_and_vias(demo):
    board, project, x = demo
    topo = topology_from_selection(board, project, EIGHT, pairs=[("LINK_P", "LINK_N")],
                                   settings=SETTINGS, pads=False, xnets=x)
    nets = {n for name in EIGHT for n in x.of(name).nets}
    ends = {tuple(p): b.type for b in topo.blocks if b.type in (DRIVER, RECEIVER)
            for p in b.origin["pins"]}
    assert set(ends) == {p for n in nets for p in active_pins(board, n)}
    for pin, kind in ends.items():
        if project.pin_role(*pin):
            assert kind == project.pin_role(*pin), pin
    parts = {c.designator: c for c in board.components}
    assert topo.block("R1").p("r_ohm") == part_value(parts["R1"])
    assert topo.block("R2").p("r_ohm") == part_value(parts["R2"])
    assert topo.block("C1").p("c_pf") == pytest.approx(part_value(parts["C1"]) * 1e12)
    assert topo.block("U1_1").p("r_out_ohm") == 18.0
    assert topo.block("U1_1").p("rise_ps") == 400.0
    vias = [b for b in topo.blocks if b.type == "via"]
    assert sorted(b.origin["via"] for b in vias) == [[140.0, -127.0], [152.0, -127.0]]


F = np.array([1e5, 1e7, 1e8, 3e8, 1e9])


def _transfers(board, project, x, name, settings):
    """Each receiver's voltage per volt of the driver, over frequency: the
    circuit board mode solves, and the one the export makes."""
    from fysa.sim.crosstalk import choose_driver
    models = ModelSet.from_dict(project.models)
    xn = x.of(name)
    pins = [p for n in xn.nets for p in active_pins(board, n)]
    drv = choose_driver(board, xn, project, models, {})
    nc = build_net_circuit(board, xn.nets, settings=settings, models=models, depth=1,
                           roles={p: DRIVER if p == drv else RECEIVER for p in pins},
                           drivers={drv: "drv"})
    ours = nc.circuit.solve(F)
    topo = topology_from_selection(board, project, [name], settings=settings, pads=settings.pads,
                                   xnets=x)
    net = build(topo)
    theirs = net.circuit.solve(F)
    ids = {tuple(b.origin["pins"][0]): b.id for b in topo.blocks
           if b.type in (DRIVER, RECEIVER) and b.origin.get("pins")}     # not a supply
    source = next(s.name for s in net.sources if s.block == ids[drv])
    for p in pins:
        if p != drv:
            node = net.probes[f"{ids[p]}.in"][0]
            yield p, ours.transfer(nc.pin_nodes[p], "drv"), theirs.transfer(node, source)


@pytest.mark.parametrize("design", [
    "Demo_Board/Demo_Board", "I2C_Board/I2C_Board", "Via_Transition/Via_Transition",
    "Via_Transition_One_Return/Via_Transition_One_Return",
    "Validation_FR4_Stepped_Line/FR4_GCPW"])
def test_exported_circuit_has_the_boards_transfer(design):
    path = REPO / "ExampleDesigns" / f"{design}.kicad_pcb"
    board, project = load_board(path), load_beside(path)
    board.set_stackup_overrides(project.stackup_overrides)
    _attach_copper(board)
    x = _xnets(board, project)
    settings = SimSettings.from_dict(project.sim_settings)
    seen = 0
    for xn in x.xnets:
        if board.net_role(xn.nets[0]) != "signal" or sum(
                len(active_pins(board, n)) for n in xn.nets) < 2:
            continue
        # A via with no return via near it: its resistance and its changing
        # inductance stay behind (see the module docstring).
        limit = 0.055 if xn.name == "SPI_CS" else 0.015
        for pin, a, b in _transfers(board, project, x, xn.name, settings):
            assert np.abs(a - b).max() < limit, (xn.name, pin, np.abs(a - b))
            seen += 1
    assert seen


@pytest.mark.parametrize("part, value, to", [
    ("R1", "33", None), ("C1", "100n", None), ("L1", "10n", None), ("FB1", "600R@100MHz", None),
    ("R1", "50", "GND"), ("R1", "4k7", "+3V3"), ("C1", "22p", "GND"),
    ("FB1", "120R@100MHz", "+3V3")])
def test_exported_parts_act_as_on_the_board(part, value, to):
    """In series, or from the line to a supply. A bead used to go as 10 nH."""
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "BUF", {"1": "IN"}, at=(0, 0))
    d.part("U2", "RX", {"1": "OUT"}, at=(60, 0))
    if to is None:
        d.part(part, value, {"1": "IN", "2": "OUT"}, at=(20, 0))
    else:
        d.part("R9", "22", {"1": "IN", "2": "OUT"}, at=(20, 0))
        d.part(part, value, {"1": "OUT", "2": to}, at=(40, 0))
    d.track("IN", (0, 0), (20, 0))
    d.track("OUT", (21, 0), (60, 0))
    board = d.board()
    ((_pin, a, b),) = _transfers(board, ProjectFile(), build_extended_nets(board), "IN", SETTINGS)
    assert np.abs(a - b).max() < 0.015, np.abs(a - b)


# --- the same waveforms ---------------------------------------------------------------

@pytest.mark.parametrize("net", [*SPI, "STEPPED"])
@pytest.mark.parametrize("rate", [50e6, 400e6])
def test_single_ended_waveforms_agree(demo, net, rate):
    """PRBS7 and a step at each receiver (Signal Integrity)."""
    board, project, x = demo
    s = replace(SETTINGS, clock_hz=rate)
    ours = simulate_net(board, project, x, net, settings=s,
                        models=ModelSet.from_dict(project.models))
    topo = topology_from_selection(board, project, [net], settings=s, pads=True, xnets=x)
    limit = 0.025 if net == "SPI_CS" else 0.01            # its two vias
    data = _run(topo, kind="prbs", bit_rate_mbps=rate / 1e6, n_bits=127)
    step = _run(topo, kind="step", window_ns=200.0)
    ((pin, eye),) = ours.eyes.items()
    probe = pin.replace(".", "_") + ".in"
    n = 127 * eye.spu
    t = np.arange(n) / eye.spu / rate
    worst, rms = _off(eye.wave[-n:], _at(data, probe, t, 127 / rate))
    assert worst < limit and rms < 0.01
    m = next(m for m in data.metrics if m.probe == probe)
    assert m.eye_height_v == pytest.approx(eye.metrics.height_v, rel=0.01)
    assert m.eye_width_ui == pytest.approx(eye.metrics.width_ui, abs=0.005)
    on = ours.t < 45e-9
    v = ours.waves[pin][on]
    worst, rms = _off(v, np.interp(ours.t[on] + 50e-9, step.t, step.probes[probe].v))
    assert worst < limit and rms < 0.01


def test_accurate_engine_agrees_too(demo):
    """The time-stepping engine, from rest, against the same board run."""
    board, project, x = demo
    s = replace(SETTINGS, clock_hz=400e6)
    ours = simulate_net(board, project, x, "SPI_MISO", settings=s,
                        models=ModelSet.from_dict(project.models))
    topo = topology_from_selection(board, project, ["SPI_MISO"], settings=s, pads=True, xnets=x)
    case = _run(topo, engine="accurate", kind="prbs", bit_rate_mbps=400, n_bits=127)
    eye = ours.eyes["U1.3"]
    n, skip = 100 * eye.spu, 27
    w = eye.wave[(254 + skip) * eye.spu:][:n]
    t = (np.arange(n) / eye.spu + skip) / 400e6
    worst, rms = _off(w, np.interp(t, case.t, case.probes["U1_3.in"].v))
    assert worst < 0.01 and rms < 0.005


@pytest.mark.parametrize("rate", [1e9, 5e9])
def test_differential_pair_agrees(demo, rate):
    """The LVDS link (Channels). Its receiver used to arrive with a logic
    pin's 5 pF on each leg, which more than halved the 5 Gb/s eye."""
    board, project, x = demo
    s = replace(SETTINGS, data_rate_bps=rate)
    ours = simulate_channel(board, project, ["LINK_P", "LINK_N"], settings=s,
                            models=ModelSet.from_dict(project.models))
    topo = topology_from_selection(board, project, ["LINK_P", "LINK_N"],
                                   pairs=[("LINK_P", "LINK_N")], settings=s, pads=True, xnets=x)
    assert topo.setting("stimulus")["bit_rate_mbps"] == rate / 1e6
    case = _run(topo)
    n = 127 * ours.eye_spu
    first = len(ours.eye_wave) // ours.eye_spu - 127
    t = (np.arange(n) / ours.eye_spu + first) / rate
    worst, rms = _off(ours.eye_wave[-n:], _at(case, "J2_RX.in", t, 127 / rate))
    assert worst < 0.035 and rms < 0.012              # 1 ps on a 50 ps edge is 2 %
    (m,) = case.metrics
    assert m.eye_height_v == pytest.approx(ours.eye.height_v, rel=0.01)
    assert m.eye_width_ui == pytest.approx(ours.eye.width_ui, abs=0.005)


def test_pair_receiver_keeps_a_capacitance_set_on_its_pin(demo):
    board, project, x = demo
    models = copy.deepcopy(project.models)
    models["pins"].update({"J2.1": {"c": 1e-12}, "J2.2": {"c": 1e-12}})
    topo = topology_from_selection(board, project, ["LINK_P", "LINK_N"], xnets=x,
                                   pairs=[("LINK_P", "LINK_N")], models=ModelSet.from_dict(models))
    assert topo.block("J2_RX").p("c_in_pf") == pytest.approx(1.0)


# --- the same coupling ----------------------------------------------------------------

def _coupling(demo, aggressors, victim, pins, settings=SETTINGS):
    """``(t, board, SI Lab)`` noise at the victim's receiver, every aggressor
    a clock in step."""
    board, project, x = demo
    project = copy.deepcopy(project)
    for net in SPI:
        project.set_net_tag(net, "aggressor" if net in aggressors else None)
    project.set_net_tag("AIN", None)
    project.set_net_tag(victim, "victim")
    project.models["pins"].update(pins)
    models = ModelSet.from_dict(project.models)
    pairs = [p for p in run_scan(board, project, xnets=x).pairs if p.victim == victim]
    assert pairs
    ours = simulate_victim(board, project, x, victim, pairs, settings=settings, models=models)
    topo = topology_from_selection(board, project, [*aggressors, victim], settings=settings,
                                   pads=settings.pads, xnets=x)
    for b in topo.blocks:
        if b.type == DRIVER and b.p("data") == "other":
            b.params["data"] = "main"
    case = _run(topo, per_edge=48, kind="clock", clock_mhz=settings.clock_hz / 1e6)
    v = _at(case, ours.receiver_pin.replace(".", "_") + ".in", ours.t, 16 / settings.clock_hz)
    return ours, ours.v_rx - ours.v_rx.mean(), v - v.mean()


@pytest.mark.parametrize("aggressors", [["SPI_SCK"], SPI])
def test_coupling_into_ain_agrees(demo, aggressors):
    """Noise's aggressor edges used to be a quarter faster than set, which
    nearly doubled the peak here."""
    ours, a, b = _coupling(demo, aggressors, "AIN", AIN_PINS)
    assert ours.receiver_pin == "U2.1"
    worst, rms = _off(a, b)
    assert worst < 0.07 and rms < 0.03
    assert np.abs(b).max() == pytest.approx(np.abs(a).max(), rel=0.1)


def test_coupling_agrees_closer_without_what_the_export_leaves_out(demo):
    _ours, a, b = _coupling(demo, ["SPI_SCK"], "AIN", AIN_PINS, replace(SETTINGS, steps=False))
    worst, rms = _off(a, b)
    assert worst < 0.02 and rms < 0.01


def test_coupling_between_bus_lines_agrees(demo):
    """SPI_MOSI held, its neighbours switching."""
    _ours, a, b = _coupling(demo, ["SPI_SCK", "SPI_MISO"], "SPI_MOSI",
                            {"U2.4": {"c": 5e-12, "role": "receiver"}})
    worst, rms = _off(a, b)
    assert worst < 0.02 and rms < 0.01


# --- timing ---------------------------------------------------------------------------

def test_flight_times_are_from_each_receivers_own_driver(demo):
    """With several signals open they were all timed from the main one's
    driver, which gave SPI_MOSI 500 ns."""
    board, project, x = demo
    topo = topology_from_selection(board, project, [*SPI, "AIN"], settings=SETTINGS, pads=True,
                                   xnets=x)
    together = {m.block: m.flight_s for m in _run(topo).metrics if not m.quiet}
    for net, rx in zip(SPI, ["U2_3", "U2_4", "U1_3", "U2_6"], strict=True):
        alone = topology_from_selection(board, project, [net], settings=SETTINGS, pads=True,
                                        xnets=x)
        (m,) = _run(alone, kind="prbs", bit_rate_mbps=100).metrics
        assert together[rx] == pytest.approx(m.flight_s, abs=10e-12), net
        assert 0.1e-9 < together[rx] < 1e-9
