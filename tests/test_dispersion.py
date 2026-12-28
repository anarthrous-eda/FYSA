"""Microstrip dispersion (fysa.sim.dispersion): the formula's limits, stored
results of two full-wave solvers, and where FYSA does and does not use it.
The comparison with a measured board is in test_measured_microstrip.py."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from fysa.board import load_board
from fysa.coupling import stretches_between
from fysa.prelayout import netlist
from fysa.prelayout.from_board import topology_from_net
from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Topology
from fysa.project_file import ProjectFile
from fysa.sim.circuit import GROUND, Circuit
from fysa.sim.dispersion import C0, EPS_H_LAMBDA, Microstrip, add_dispersion
from fysa.sim.netcircuit import build_net_circuit, microstrip_of
from fysa.sim.settings import SimSettings
from fysa.solver2d.board_xsec import trace_impedance
from fysa.xnets import build_extended_nets
from scripts import crosscheck_2d, crosscheck_3d

from .test_sim_channel import pair_board
from .test_sim_si import bus_board

ROOT = Path(__file__).resolve().parents[1]
STEPPED = ROOT / "ExampleDesigns" / "Validation_FR4_Stepped_Line" / "FR4_Stepped.kicad_pcb"
#: 2.94 mm on 1.55 mm FR-4, and 0.15 mm on 0.1 mm.
THICK = Microstrip(2.94e-3, 1.55e-3, 4.849, 3.61)
THIN = Microstrip(0.15e-3, 0.1e-3, 4.2, 2.93)


@pytest.fixture(scope="module")
def stepped():
    return load_board(STEPPED, use_cache=False)


# --- the formula --------------------------------------------------------------------

def test_static_at_dc_and_rising_to_the_boards_dk():
    for m in (THICK, THIN):
        l, c = m.ratios(np.array([0.0, 1.0]))
        assert l == pytest.approx(1.0, abs=1e-6) and c == pytest.approx(1.0, abs=1e-6)
        e = m.eps_eff * m.eps_ratio(np.logspace(6, 13, 400))
        assert np.all(np.diff(e) > 0) and e[-1] < m.dk
        assert e[-1] == pytest.approx(m.dk, rel=0.01)


def test_size_grows_with_height():
    f = np.array([10e9])
    assert THICK.eps_ratio(f)[0] == pytest.approx(1.10, abs=0.02)
    assert THIN.eps_ratio(f)[0] < 1.005


def test_nothing_to_add_on_an_air_line_or_at_the_boards_dk():
    f = np.array([1e9, 50e9])
    for m in (Microstrip(1e-3, 1e-3, 1.0, 1.0), Microstrip(1e-3, 1e-3, 4.2, 4.2),
              Microstrip(1e-3, 1e-3, 4.2, 4.4)):
        assert not m.applies and np.all(m.eps_ratio(f) == 1.0)
        assert add_dispersion(m, 3e-7, 1e-10, None, None) == (None, None)


def test_outside_the_published_range_stays_bounded_and_is_reported():
    f = np.logspace(8, 13, 200)
    for m in (Microstrip(0.01e-3, 1.5e-3, 4.2, 2.8), Microstrip(200e-3, 1e-3, 4.2, 4.1),
              Microstrip(1e-3, 1e-3, 30.0, 20.5)):
        l, c = m.ratios(f)
        assert np.all(np.isfinite(l)) and np.all(np.isfinite(c))
        assert np.all(l > 0.5) and np.all(l < 3.0) and np.all(c > 0.5) and np.all(c < 3.0)
        assert m.outside()
    assert not THICK.outside(14e9)
    assert THICK.f_limit_hz() == pytest.approx(EPS_H_LAMBDA * C0 / 1.55e-3)
    assert "25.1 GHz" in THICK.outside(30e9)


# --- against full-wave solvers ---------------------------------------------------------

def test_against_the_stored_full_wave_line_constants():
    """1.5 mm on 0.8 mm at 10 GHz: js-2d-fields' full-wave L and C are 3 % and
    1 % above its static ones. With dispersion FYSA is within 0.6 % of both."""
    case = crosscheck_2d.CASES["ms_wide"]
    ref = crosscheck_2d.load("js2d")["cases"]["ms_wide"]["fullwave"]["freqs"]["1e+10"]
    on = crosscheck_2d.fysa_case(case)["freqs"]["1e+10"]
    off = crosscheck_2d.fysa_case(case, dispersion=False)["freqs"]["1e+10"]
    for q in ("l", "c"):
        assert on[q] / ref[q] == pytest.approx(1.0, abs=0.006), q
    assert off["l"] / ref["l"] < 0.975 and off["c"] / ref["c"] < 0.994


def test_against_the_stored_openems_line():
    """0.4 mm on 0.2 mm in 3D: the rise in effective Dk from 2 GHz, from the
    phase of S21 on the finest mesh."""
    f, _, s21, _ = crosscheck_3d.load_openems("line", "fine")
    ti = crosscheck_3d.fysa_line()
    m = microstrip_of(crosscheck_3d.fysa_board(crosscheck_3d.geo.STRUCTURES["line"]).stackup,
                      crosscheck_3d.L1, crosscheck_3d.geo.TRACE_W_MM, ti.eps_eff)
    e = (np.unwrap(np.angle(s21)) / f) ** 2
    at = lambda ghz: int(np.argmin(abs(f - ghz * 1e9)))  # noqa: E731
    k = m.eps_ratio(f)
    for ghz in (5, 10, 15, 20, 25, 30):
        assert k[at(ghz)] / k[at(2)] == pytest.approx(e[at(ghz)] / e[at(2)], abs=0.005), ghz


# --- in a line --------------------------------------------------------------------------

def test_a_step_does_not_arrive_before_light():
    """100 mm of the thick line, matched, 50 ps ramp. The formula is not
    exactly causal: what arrives sooner than light in air could is held here
    under 0.2 % of the step."""
    z0, tr, length = 47.6, 50e-12, 0.1
    v = C0 / THICK.eps_eff ** 0.5
    l, c = z0 / v, 1 / (z0 * v)
    n, dt = 2 ** 14, tr / 50
    f = np.fft.rfftfreq(n, dt)
    ckt = Circuit()
    ckt.add_vsource("s", "a", z=z0)
    r, g = add_dispersion(THICK, l, c, None, None)
    ckt.add_mtl(["a"], ["b"], np.array([[l]]), np.array([[c]]), length, r_per_m=r, g_per_m=g)
    ckt.add_r("b", GROUND, z0)
    t = np.arange(n) * dt
    x = np.clip(t / tr, 0, 1) - np.clip((t - n * dt / 2) / tr, 0, 1)
    y = 2 * np.fft.irfft(np.fft.rfft(x) * ckt.solve(f).transfer("b", "s"), n)
    assert abs(y[t < length / C0]).max() < 2e-3
    late = y[(t > length / v + 1e-9) & (t < n * dt / 2)]
    assert late == pytest.approx(1.0, abs=0.01)
    # The middle of the step is later than the low-frequency delay.
    mid = t[int(np.argmax(y > 0.5))] - tr / 2
    assert 5e-12 < mid - length / v < 40e-12


# --- on a board -----------------------------------------------------------------------

def test_outer_layers_only():
    st = bus_board().board().stackup
    outer = trace_impedance(st, 1, 0.15)
    m = microstrip_of(st, 1, 0.15, outer.eps_eff)
    assert m is not None and m.width_m == pytest.approx(0.15e-3)
    assert m.height_m == pytest.approx(0.1e-3)
    inner = next(c.layer_id for c in st.copper if c.above is not None and c.below is not None)
    assert microstrip_of(st, inner, 0.15, 4.2) is None


def _blocks(board, net: str, f, **kw):
    nc = build_net_circuit(board, [net], settings=SimSettings(**kw), depth=0, include_pins=False)
    return [b.y(f) for b in nc.circuit.blocks], nc


def test_the_setting(stepped):
    f = np.array([1e6, 5e9])
    (on, *_), nc = _blocks(stepped, "L3_100MM", f)
    (off, *_), _ = _blocks(stepped, "L3_100MM", f, dispersion=False)
    assert abs(on[0] / off[0] - 1).max() < 1e-4         # nothing at 1 MHz
    assert abs(on[1] / off[1] - 1).max() > 0.05
    assert not [n for n in nc.notes if "dispersion" in n]
    # Lossless as well: the line then has dispersion and no loss.
    (ll, *_), _ = _blocks(stepped, "L3_100MM", f, losses=False)
    assert abs(ll.real).max() < 1e-9


def test_coupled_traces_are_unchanged_and_say_so():
    thin = pair_board().board()
    f = np.array([1e9, 10e9])
    on, _ = _blocks(thin, "LNK_P", f)
    assert on
    nets = ["LNK_P", "LNK_N"]
    st = stretches_between(thin, build_extended_nets(thin), nets)
    a, b = (build_net_circuit(thin, nets, stretches=st, depth=0, include_pins=False,
                              settings=SimSettings(tx_rise_s=5e-12, dispersion=d))
            for d in (True, False))
    assert a.graph.coupled
    n = len(a.graph.lines) + len(a.graph.pad_stubs)
    for x, y in zip(a.circuit.blocks[n:], b.circuit.blocks[n:], strict=True):
        assert np.array_equal(x.y(f), y.y(f))
    assert any("solved without microstrip dispersion" in t for t in a.notes)
    assert not any("dispersion" in t for t in b.notes)


# --- What-if --------------------------------------------------------------------------

def _line(**params) -> Topology:
    """A 50 ohm driver, one line and a 50 ohm load."""
    return Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": [{"id": "U1", "type": "driver", "params": {"r_out_ohm": 50, "invert": True}},
                   {"id": "T1", "type": "tline", "params": params},
                   {"id": "RT", "type": "termination", "params": {"r_ohm": 50}}],
        "wires": [["U1.out", "T1.a"], ["T1.b", "RT.a"]]})


THICK_LINE = {"definition": "stackup", "structure": "microstrip", "width_mm": 2.94,
              "height_mm": 1.55, "er": 4.849, "length_mm": 100.0}


def _y(t: Topology, f) -> np.ndarray:
    return next(b for b in netlist.build(t).circuit.blocks if b.label == "T1").y(f)


def test_what_if_stackup_line():
    f = np.array([1e6, 10e9])
    on, off = _y(_line(**THICK_LINE), f), _y(_line(**THICK_LINE, dispersion=False), f)
    assert abs(on[0] / off[0] - 1).max() < 1e-4 and abs(on[1] / off[1] - 1).max() > 0.05
    strip = {**THICK_LINE, "structure": "stripline", "height2_mm": 1.55}
    assert np.array_equal(_y(_line(**strip), f), _y(_line(**strip, dispersion=False), f))


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_what_if_runs_it_in_both_engines(engine):
    """The line still passes DC: 1.65 V, then 0 V."""
    for d in (True, False):
        case = simulate(_line(**THICK_LINE, dispersion=d), engine=engine).cases[0]
        assert not case.error
        p = case.probes["RT.a"]
        n = len(p.v)
        assert np.median(p.v[: n // 5]) == pytest.approx(1.65, abs=0.02)
        assert np.median(p.v[n * 2 // 5: n // 2]) == pytest.approx(0.0, abs=0.02)


def test_a_line_sent_from_a_board_is_the_boards_line(stepped):
    f = np.linspace(1e8, 10e9, 25)
    topo = topology_from_net(stepped, ProjectFile(), "L3_100MM",
                             settings=SimSettings(losses=False, pads=False))
    line = next(b for b in topo.blocks if b.type == "tline")
    assert line.p("definition") == "rlgc" and line.p("rlgc_dispersion")
    lm = netlist.line_model(line, topo.resolve)
    assert lm.microstrip is not None
    _, nc = _blocks(stepped, "L3_100MM", f, losses=False, pads=False)
    p = nc.graph.lines[0]
    m = microstrip_of(stepped.stackup, p.layer_id, p.width_mm,
                      trace_impedance(stepped.stackup, p.layer_id, p.width_mm).eps_eff)
    assert lm.microstrip.eps_ratio(f) == pytest.approx(m.eps_ratio(f), rel=1e-4)
    off = topology_from_net(stepped, ProjectFile(), "L3_100MM",
                            settings=SimSettings(dispersion=False))
    line = next(b for b in off.blocks if b.type == "tline")
    assert not line.p("rlgc_dispersion") and not line.p("dispersion")
