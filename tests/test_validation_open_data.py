"""FYSA against open measured data: `ExampleDesigns/Validation_FR4_Stepped_Line`
(scikit-rf's boards) and `ExampleDesigns/Validation_Thin_Microstrip_Stubs`
(Antmicro's board). The numbers pinned here are the ones in the two READMEs
and in docs/validation.md; see docs/open-measured-data.md for what the data
is and is not.

These tests measure the models; they do not say the models are right. Where
FYSA is far off (the coplanar line) the gap itself is pinned, so a change to
the model shows up here and the documents get updated with it.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STEPPED = ROOT / "ExampleDesigns" / "Validation_FR4_Stepped_Line"
STUBS = ROOT / "ExampleDesigns" / "Validation_Thin_Microstrip_Stubs"


def load(folder: Path, name: str, monkeypatch):
    monkeypatch.syspath_prepend(str(folder / "reference"))     # compare.py imports make_board
    spec = importlib.util.spec_from_file_location(f"{folder.name}_{name}", folder / "reference" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def same(got, want, tol: float) -> None:
    """Every number in *got* is within *tol* of the one in *want*."""
    if isinstance(want, dict):
        assert got.keys() == want.keys()
        for k in want:
            same(got[k], want[k], tol)
    elif isinstance(want, (int, float)):
        assert got == pytest.approx(want, abs=tol), (got, want)
    else:
        assert got == want


@pytest.fixture(scope="module")
def stepped():
    with pytest.MonkeyPatch.context() as mp:
        compare = load(STEPPED, "compare", mp)
        yield compare, compare.results()


@pytest.fixture(scope="module")
def stubs():
    with pytest.MonkeyPatch.context() as mp:
        compare = load(STUBS, "compare", mp)
        yield compare, compare.results()


def test_generator_writes_the_committed_stepped_boards(tmp_path, monkeypatch):
    make_board = load(STEPPED, "make_board", monkeypatch)
    make_board.main(tmp_path)
    for name in make_board.BOARDS:
        assert (tmp_path / f"{name}.kicad_pcb").read_text(encoding="utf-8") == \
            (STEPPED / f"{name}.kicad_pcb").read_text(encoding="utf-8"), name


def test_stepped_line_results_are_the_committed_ones(stepped):
    _, r = stepped
    same(r, json.loads((STEPPED / "reference" / "results.json").read_text()), 0.003)


def test_stepped_line_is_predicted_from_a_fit_on_the_plain_line(stepped):
    _, r = stepped
    # The fit: effective Dk and loss of the 3 mm line are matched, by construction.
    line = r["lines_mean_0.5-5GHz"]["msl_2018"]
    assert line["fysa"]["eeff"] == pytest.approx(line["measured"]["eeff"], abs=0.005)
    assert line["fysa"]["loss_dB_per_cm"] == pytest.approx(line["measured"]["loss_dB_per_cm"], rel=0.02)
    # Not fitted: that line's impedance, 1 % under the measured 48.6 ohm.
    assert line["measured"]["z_ohm"] == pytest.approx(48.62, abs=0.02)
    assert line["fysa"]["z_ohm"] == pytest.approx(48.20, abs=0.15)
    # The prediction: 8 mm and 1 mm sections, connectors de-embedded.
    low, full = r["stepped_line_rms_error"]["0.01-2 GHz"], r["stepped_line_rms_error"]["0.01-5 GHz"]
    assert low["S11"] == pytest.approx(0.023, abs=0.004) and low["S21"] == pytest.approx(0.015, abs=0.004)
    assert full["S11"] == pytest.approx(0.057, abs=0.006) and full["S21"] == pytest.approx(0.053, abs=0.006)
    # FYSA's first transmission minimum is 4 % high (6 % with the widths joined at a point).
    dip = r["stepped_line_first_S21_minimum"]
    assert dip["measured_GHz"] == pytest.approx(1.93, abs=0.011)
    assert dip["fysa_GHz"] == pytest.approx(2.00, abs=0.02)
    assert dip["fysa_abs_S21"] == pytest.approx(dip["measured_abs_S21"], abs=0.03)


def test_coplanar_line_counts_the_ground_beside_it(stepped):
    """0.5 mm from ground on both sides. Dk and loss tangent are fitted on the
    plain line of the same board. As a plain microstrip it read 30 % high."""
    _, r = stepped
    plain, gcpw = r["lines_mean_0.5-5GHz"]["msl_2017"], r["lines_mean_0.5-5GHz"]["gcpw_2017"]
    assert plain["fysa"]["z_ohm"] == pytest.approx(plain["measured"]["z_ohm"], rel=0.015)
    assert gcpw["measured"]["z_ohm"] == pytest.approx(51.43, abs=0.02)
    assert gcpw["fysa"]["z_ohm"] / gcpw["measured"]["z_ohm"] == pytest.approx(1.03, abs=0.01)
    assert gcpw["fysa"]["eeff"] / gcpw["measured"]["eeff"] == pytest.approx(0.984, abs=0.01)
    assert gcpw["fysa"]["loss_dB_per_cm"] == pytest.approx(gcpw["measured"]["loss_dB_per_cm"], rel=0.02)


def test_ground_copper_beside_a_trace_is_found_on_the_board(monkeypatch):
    from fysa.sim.netgraph import build_graph
    from fysa.sim.settings import SimSettings
    from fysa.sim.netcircuit import build_net_circuit
    compare = load(STEPPED, "compare", monkeypatch)
    board = compare._fysa()[0](STEPPED / "FR4_GCPW.kicad_pcb")
    net = next(n for n, _layer in board.traces if "GND" not in n.upper())
    lines = build_graph(board, [net], sides=True).lines
    sided = [p for p in lines if p.sides_mm is not None]
    assert sum(p.length_mm for p in sided) > 0.9 * sum(p.length_mm for p in lines)
    longest = max(sided, key=lambda p: p.length_mm)
    assert longest.sides_mm == pytest.approx((0.5, 0.5), rel=0.1)      # drawn 0.5 mm away
    assert all(p.sides_mm is None for p in build_graph(board, [net]).lines)
    # Off: a plain microstrip again, with its dispersion.
    off = build_net_circuit(board, [net], settings=SimSettings(side_copper=False))
    assert all(p.sides_mm is None for p in off.graph.lines)


def test_stub_results_are_the_committed_ones(stubs):
    _, r = stubs
    same(r, json.loads((STUBS / "reference" / "results.json").read_text()), 0.01)


def test_stub_resonances_and_reflection(stubs):
    _, r = stubs
    short, long_ = r["stubs"]["stub_short"], r["stubs"]["stub_long"]
    assert short["measured_resonance_GHz"] == pytest.approx(5.147, abs=0.001)
    assert long_["measured_resonance_GHz"] == pytest.approx(1.994, abs=0.001)
    # Nothing fitted: FYSA's stubs resonate 0.3 and 3.5 % low.
    assert short["ports"]["J9"]["resonance_error_percent"] == pytest.approx(-3.5, abs=0.4)
    assert long_["ports"]["J7"]["resonance_error_percent"] == pytest.approx(0.0, abs=0.5)
    for case, part in ((short, "J9"), (long_, "J7")):
        err = case["ports"][part]["abs_S11_rms_error"]
        assert 0.05 < err["0.2-3 GHz"] < 0.09 and 0.05 < err["0.2-6 GHz"] < 0.09
        # With the connector in the measurement the complex error says little.
        assert case["ports"][part]["complex_S11_rms_error_connector_not_removed"]["0.2-6 GHz"] > 0.5


def test_stub_links_read_as_fitted_turn_open_stubs_into_shorts(stubs):
    """The board marks R3 and R4 with a "DNP" field FYSA does not read; the
    example's board carries KiCad's own mark instead."""
    _, r = stubs
    for case in r["stubs"].values():
        low = case["abs_S11_below_0.5GHz"]
        assert low["fysa"] == pytest.approx(low["measured"], abs=0.035)
        assert low["fysa_with_R3_R4_fitted"] > 0.8


def test_meander_data_is_not_a_clean_reference(stubs):
    """Why the meanders are not scored: the measured |S11| of an open line
    goes above 1 and has deep notches FYSA's line cannot have."""
    _, r = stubs
    for m in r["meanders"].values():
        assert m["measured_abs_S11_max"] > 1.05 and m["measured_abs_S11_min"] < 0.35
        assert m["fysa_abs_S11_min"] > 0.7
        assert m["fysa_delay_ps"] == pytest.approx(235.3, abs=2.0)


def test_connector_pads_over_a_cut_out_plane_stay_at_the_trace_width(stubs):
    """The plane is cut away under the SMA connectors' signal pads. With the
    copper loaded FYSA sees that, and the matched stubs still reflect what was
    measured at low frequency with *Model surface pads* on. Without the copper
    the pads become wide lines over a plane that is not there; FYSA says so."""
    from fysa.board import load_board
    from fysa.sim.netgraph import build_graph
    compare, off = stubs
    on = compare.results(compare.curves(pads=True))
    for case in ("stub_short", "stub_long"):
        low = on["stubs"][case]["abs_S11_below_0.5GHz"]
        assert low["fysa"] == pytest.approx(low["measured"], abs=0.035)
    for name, m in on["meanders"].items():
        assert m["fysa_delay_ps"] == off["meanders"][name]["fysa_delay_ps"]
    bare = compare.results(compare.curves(pads=True, copper=False))
    assert bare["stubs"]["stub_long"]["abs_S11_below_0.5GHz"]["fysa"] > 0.3
    g = build_graph(load_board(compare.BOARD, use_cache=False), ["Net-(J7-Pad1)"], pads=True)
    assert any("copper shapes are not loaded" in n for n in g.notes)
