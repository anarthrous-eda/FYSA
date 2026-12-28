"""What-if mode: topology files, the IBIS additions and index, switching
extraction, both engines (against closed-form answers and each other),
lines, sweeps and the command line."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from fysa.sim import ibis_index
from fysa.sim.ibis import load_ibis, parse_ibis
from fysa.prelayout.buffer import make_buffer
from fysa.prelayout.run import cases, simulate
from fysa.prelayout.topology import Topology, coerce, spec

from . import prelayout_ibis as whatif_ibis

C0 = 299_792_458.0


@pytest.fixture(scope="module")
def synth(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    whatif_ibis.write(p)
    return p


def _link(drv: dict, rx: dict, line: dict | None = None, stim: dict | None = None,
          **settings) -> Topology:
    return Topology.from_dict({
        "name": "t", "settings": {"stimulus": stim or {"kind": "step", "window_ns": 20},
                                  **settings},
        "blocks": [{"id": "U1", "type": "driver", "params": drv},
                   {"id": "T1", "type": "tline",
                    "params": line or {"z0_ohm": 50, "length_mm": 100}},
                   {"id": "U2", "type": "receiver", "params": rx}],
        "wires": [["U1.out", "T1.a"], ["T1.b", "U2.in"]]})


def _ibis(path: Path, model: str, **kw) -> dict:
    return {"source": "ibis", "ibis_file": str(path), "ibis_model": model,
            "package": "none", **kw}


# --- topology files ---------------------------------------------------------------------

def test_units_in_strings():
    assert coerce(spec("tline", "length_mm"), "2 in") == pytest.approx(50.8)
    assert coerce(spec("tline", "length_mm"), "100mil") == pytest.approx(2.54)
    assert coerce(spec("driver", "rise_ps"), "1.2ns") == pytest.approx(1200.0)
    assert coerce(spec("capacitor", "c_pf"), "100nF") == pytest.approx(1e5)
    with pytest.raises(ValueError):
        coerce(spec("tline", "length_mm"), "-5")
    with pytest.raises(ValueError):
        coerce(spec("tline", "definition"), "magic")


def test_round_trip_and_relative_paths(tmp_path, synth):
    sub = tmp_path / "models"
    sub.mkdir()
    (sub / "x.ibs").write_text(synth.read_text(encoding="latin-1"), encoding="latin-1")
    t = _link(_ibis(sub / "x.ibs", "drv"), {"c_in_pf": 3})
    t.sweeps.append(__import__("fysa.prelayout.topology", fromlist=["Sweep"])
                    .Sweep("T1.length_mm", [50.0, 100.0]))
    out = t.save(tmp_path / "link.whatif")
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["format"] == "fysa-whatif"
    assert data["blocks"][0]["params"]["ibis_file"] == "models/x.ibs"
    back = Topology.load(out)
    assert back.block("U1").p("ibis_file") == "models/x.ibs"
    assert back.resolve(back.block("U1").p("ibis_file")) == (sub / "x.ibs").resolve()
    assert back.sweeps[0].values == [50.0, 100.0]
    assert all(b.pos is not None for b in back.blocks)      # laid out on load


def test_nets_and_problems():
    t = Topology.from_dict({
        "blocks": [{"id": "U1", "type": "driver", "params": {"diff": True}},
                   {"id": "T1", "type": "tline", "params": {}},
                   {"id": "R1", "type": "resistor"}],
        "nets": [["U1.out", "T1.a"], ["T1.b", "R1.a", "Q9.x"]],
        "sweeps": [{"target": "T1.definition", "values": [1]}]})
    probs = "\n".join(t.problems())
    assert "joins a pair to a single-ended pin" in probs
    assert "there is no pin Q9.x" in probs
    assert "is not a number" in probs
    t2 = Topology.from_dict({"blocks": [{"id": "T1", "type": "tline"}]})
    assert "There is no driving driver." in t2.problems()


def test_rename_and_remove():
    t = _link({}, {})
    t.sweeps.append(__import__("fysa.prelayout.topology", fromlist=["Sweep"])
                    .Sweep("T1.length_mm", [10.0]))
    t.rename_block("T1", "TL")
    assert ("U1.out", "TL.a") in t.wires and t.sweeps[0].target == "TL.length_mm"
    with pytest.raises(ValueError):
        t.rename_block("TL", "U1")
    t.remove_block("TL")
    assert not t.wires and not t.sweeps


def test_legs_of_a_pair():
    t = Topology.from_dict({
        "blocks": [{"id": "U1", "type": "driver", "params": {"diff": True}},
                   {"id": "T1", "type": "tline", "params": {"diff": True}},
                   {"id": "R1", "type": "termination", "params": {"mode": "ground"}},
                   {"id": "R2", "type": "termination", "params": {"mode": "ground"}}],
        "wires": [["U1.out", "T1.a"], ["T1.b.p", "R1.a"], ["T1.b.n", "R2.a"]]})
    assert not t.problems()
    from fysa.prelayout.netlist import build
    net = build(t)
    a, b = net.probes["T1.b"]
    assert net.probes["R1.a"][0] == a and net.probes["R2.a"][0] == b
    assert net.probes["T1.b.p"] == (a, None) and net.probes["T1.b.n"] == (b, None)


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_pair_probes_across_independent_and_coupled_sections(engine):
    t = _link({"diff": True}, {"diff": True}, {"diff": True})
    t.add_block("tline", block_id="P", params={"length_mm": 20})
    t.add_block("tline", block_id="N", params={"length_mm": 75})
    t.add_block("coupled", block_id="X")
    t.wires = [("U1.out.p", "P.a"), ("U1.out.n", "N.a"),
               ("P.b", "X.a1"), ("N.b", "X.a2"),
               ("X.b1", "T1.a.p"), ("X.b2", "T1.a.n"), ("T1.b", "U2.in")]
    case = simulate(t, engine=engine).cases[0]
    assert not case.error and case.metrics[0].probe == "U2.in"
    probes = case.probes
    for name in ("U1.out", "T1.a", "T1.b", "U2.in"):
        p, n = probes[f"{name}.p"], probes[f"{name}.n"]
        assert not p.diff and not n.diff
        assert p.v is probes[name].vp and n.v is probes[name].vn
        np.testing.assert_array_equal(probes[name].v, p.v - n.v)
    for a, b in t.physical_wires():
        np.testing.assert_array_equal(probes[a].v, probes[b].v)
    assert np.ptp(probes["U2.in"].v) > 0.5
    # Unequal lengths turn some differential swing into common mode.
    assert np.ptp(probes["U2.in"].vcm) > 0.05


# --- IBIS additions and the index --------------------------------------------------------

def test_ibis_waveforms_pairs_and_series(synth):
    ib = load_ibis(synth)
    m = ib.models["drv"]
    assert len(m.rising) == 2 and len(m.falling) == 2
    w = m.rising[1]
    assert w.r_fixture == 50.0 and w.v_fixture.typ == pytest.approx(whatif_ibis.VCC)
    assert m.temperature_range is not None and m.temperature_range.min == 100.0
    rcv = ib.models["rcv"]
    assert rcv.threshold("vinh", "typ") == 1.2 and rcv.threshold("vinh", "max") == 1.3
    comp = ib.components["SYNTH"]
    assert comp.diff_pins["5"].inv_pin == "6" and comp.diff_pins["5"].vdiff == 0.1
    assert comp.series_pins[("5", "6")] == "R_odt_100"
    assert ib.models["R_odt_100"].r_series.get("min") == 110.0
    assert ib.models["lvds_in"].algorithmic == "rx.ami"


def test_index_matches_full_parse(synth, tmp_path, monkeypatch):
    monkeypatch.setattr(ibis_index, "SMALL_FILE_BYTES", 0)
    ibis_index._libraries.clear()
    lib = ibis_index.open_library(synth, cache_dir=tmp_path)
    assert lib.indexed
    full = parse_ibis(synth.read_text(encoding="latin-1"))
    assert set(lib.summaries) == set(full.models)
    s = lib.summaries["drv"]
    assert (s.model_type, s.n_rising, s.n_falling, s.has_ramp) == ("Output", 2, 2, True)
    assert s.c_comp_f == pytest.approx(1e-12) and s.v_range == pytest.approx(1.8)
    assert lib.summaries["lvds_in"].ami == "rx.ami"
    assert "OUT" in s.signals and "SEL" in s.signals          # direct and via the selector
    m = lib.model("drv")
    assert np.allclose(m.rising[0].typ, full.models["drv"].rising[0].typ)
    assert lib.model("drv_sel").name == "drv"                 # a selector's default
    pair = lib.pair_info("lvds_in")
    assert pair is not None and pair.series_model == "R_odt_100"
    assert pair.r_series is not None and pair.r_series.typ == 100.0
    assert [x.name for x in lib.search("lvds", can_drive=True)] == ["lvds_out"]
    assert list(tmp_path.glob("synth_*.json"))                # the index was cached
    ibis_index._libraries.clear()
    again = ibis_index.open_library(synth, cache_dir=tmp_path)
    assert set(again.summaries) == set(lib.summaries)


def test_switching_recovers_the_ramp(synth):
    b = make_buffer(load_ibis(synth).models["drv"], "typ")
    assert b.rise is not None and b.rise.source == "2 waveforms"
    t = np.linspace(0, 1.2e-9, 25)
    expect = np.clip((t - whatif_ibis.T_DELAY) / whatif_ibis.T_EDGE, 0, 1)
    ku, kd = b.rise.at(t)
    assert np.max(np.abs(ku - expect)) < 0.01
    assert np.max(np.abs(kd - (1 - expect))) < 0.01
    ku, kd = b.fall.at(t)
    assert np.max(np.abs(ku - (1 - expect))) < 0.01
    assert b.edge_10_90() is not None and 0.1e-9 < b.edge_10_90() < 1e-9


# --- engines ------------------------------------------------------------------------------

def test_live_matched_line_closed_form():
    """50 ohm source into a matched 50 ohm line, open end: half the step at
    the driver, the full step at the far end one delay later."""
    t = _link({"r_out_ohm": 50, "rise_ps": 50, "fall_ps": 50, "v_high_v": 2.0},
              {"c_in_pf": 0.0}, {"z0_ohm": 50, "length_mm": 150, "eps_eff": 4.0})
    cr = simulate(t).cases[0]
    delay = 0.15 * 2 / C0
    ui = cr.ui_s
    tt = cr.t

    def at(label, when):
        return float(np.interp(when, tt, cr.probes[label].v))
    assert at("U1.out", ui + 0.5 * delay) == pytest.approx(1.0, abs=0.01)
    assert at("U2.in", ui + 0.9 * delay) == pytest.approx(0.0, abs=0.01)
    assert at("U2.in", ui + delay + 0.2e-9) == pytest.approx(2.0, abs=0.01)
    assert at("U1.out", ui + 2 * delay + 0.2e-9) == pytest.approx(2.0, abs=0.01)
    m = cr.metrics[0]
    assert m.flight_s == pytest.approx(delay, rel=0.05)


@pytest.mark.parametrize("edge_ps, rate_mbps, n_bits", [(50, 1000, 127), (100, 1000, 511),
                                                        (50, 4000, 2047)])
def test_live_fast_edges_on_a_resonant_net(monkeypatch, edge_ps, rate_mbps, n_bits):
    """Past MAX_DIRECT harmonics Live solves some and interpolates the rest.
    An unterminated net has resonances a few harmonics wide: a fixed grid
    missed them and read the waveform up to 300 mV wrong."""
    from fysa.prelayout import engine_linear

    order = {127: 7, 511: 9, 2047: 11}[n_bits]
    t = _link({"v_high_v": 3.3, "r_out_ohm": 15, "rise_ps": edge_ps, "fall_ps": edge_ps},
              {"c_in_pf": 3}, {"z0_ohm": 50, "length_mm": 150},
              {"kind": "prbs", "bit_rate_mbps": rate_mbps, "prbs_order": order, "n_bits": n_bits})
    some = simulate(t, engine="live").cases[0].probes["U2.in"].v
    monkeypatch.setattr(engine_linear, "MAX_DIRECT", 1 << 20)
    every = simulate(t, engine="live").cases[0].probes["U2.in"].v
    assert len(every) > 2 * 6000                     # the case does interpolate
    assert float(np.abs(some - every).max()) < 1e-4


@pytest.mark.parametrize("ibis", [False, True])
def test_accurate_fast_edges_on_a_resonant_net(monkeypatch, synth, ibis):
    """Accurate takes its impulse responses from the same refined transfer.
    On a fixed grid it read this net up to 1.7 % of the swing wrong."""
    from fysa.prelayout import engine_linear

    drv = _ibis(synth, "drv") if ibis else {"v_high_v": 3.3, "r_out_ohm": 15,
                                            "rise_ps": 50, "fall_ps": 50}
    rcv = _ibis(synth, "rcv") if ibis else {"c_in_pf": 3}
    t = _link(drv, rcv, {"z0_ohm": 50, "length_mm": 150},
              {"kind": "prbs", "bit_rate_mbps": 100 if ibis else 1000, "prbs_order": 7,
               "n_bits": 127})
    solved = []
    real = engine_linear.transfers
    monkeypatch.setattr("fysa.prelayout.engine_nonlinear.transfers",
                        lambda c, f, *a: solved.append(len(f)) or real(c, f, *a))
    some = simulate(t, engine="accurate").cases[0].probes["U2.in"].v
    monkeypatch.setattr(engine_linear, "MAX_DIRECT", 1 << 20)
    every = simulate(t, engine="accurate").cases[0].probes["U2.in"].v
    assert solved[0] > 6000                          # the case does interpolate
    assert float(np.abs(some - every).max()) < 1e-3


def test_live_and_accurate_agree_on_ibis(synth):
    t = _link(_ibis(synth, "drv"), _ibis(synth, "rcv"),
              stim={"kind": "pattern", "pattern": "0000111100001111", "bit_rate_mbps": 400})
    live = simulate(t, engine="live").cases[0]
    acc = simulate(t, engine="accurate").cases[0]
    assert not live.error and not acc.error
    for label in ("U1.die", "U2.die"):
        diff = np.max(np.abs(live.probes[label].v - acc.probes[label].v))
        assert diff < 0.02, label
    # The DC levels are the buffer's own: 0 and Vcc.
    assert np.max(acc.probes["U2.die"].v) > 1.75


def test_accurate_clamps_where_live_cannot(synth):
    t = _link({"v_high_v": 1.8, "r_out_ohm": 10, "rise_ps": 200, "fall_ps": 200},
              _ibis(synth, "rcv"))
    live = simulate(t, engine="live")
    acc = simulate(t, engine="accurate")
    v_live = live.cases[0].probes["U2.die"].v
    v_acc = acc.cases[0].probes["U2.die"].v
    assert v_live.max() > 3.0                  # unclamped: far end nearly doubles
    assert 2.0 < v_acc.max() < 2.4             # the power clamp's 0.3 V knee and 5 ohm
    assert any("clamps of U2 would conduct" in n for n in live.notes)


def test_lvds_pair_with_odt_and_corners(synth):
    t = _link(_ibis(synth, "lvds_out", diff=True), _ibis(synth, "lvds_in", diff=True),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 100},
              stim={"kind": "prbs", "bit_rate_mbps": 800, "n_bits": 63}, corner="all")
    res = simulate(t, engine="live")
    assert [c.case.corner for c in res.cases] == ["typ", "min", "max"]
    m = {c.case.corner: c.metrics[0] for c in res.cases}
    # 3.5 mA each way into 100 ohm || 2 x 1 kohm: 0.333 V, and the ODT per corner.
    assert m["typ"].high_level_v == pytest.approx(2 * 3.5e-3 / (2 / 100 + 1e-3), rel=0.01)
    assert m["min"].high_level_v > m["typ"].high_level_v > m["max"].high_level_v
    assert m["typ"].vcm_v == pytest.approx(1.2, abs=0.01)
    assert m["typ"].passed
    notes = " ".join(res.notes)
    assert "IBIS-AMI" in notes and "110 ohm" in notes


def test_sweeps_and_cases():
    t = _link({}, {"c_in_pf": 2})
    from fysa.prelayout.topology import Sweep
    t.sweeps = [Sweep("T1.length_mm", [50.0, 100.0, 200.0]), Sweep("U2.c_in_pf", [1.0, 5.0])]
    t.settings["corner"] = "all"
    assert len(cases(t)) == 3 * 2 * 3
    t.settings["corner"] = "typ"
    res = simulate(t)
    assert len(res.cases) == 6
    flights = {c.case.values: c.metrics[0].flight_s for c in res.cases}
    f50 = flights[(("T1.length_mm", 50.0), ("U2.c_in_pf", 1.0))]
    f200 = flights[(("T1.length_mm", 200.0), ("U2.c_in_pf", 1.0))]
    assert f200 > f50 + 0.5e-9


def test_stackup_line_matches_closed_form():
    from fysa.solver2d.closed_form import microstrip_z0
    from fysa.prelayout.lines import stackup_line
    t = Topology.from_dict({"blocks": [{"id": "T1", "type": "tline", "params": {
        "definition": "stackup", "width_mm": 0.3, "height_mm": 0.17, "thickness_um": 0.0001,
        "er": 4.2, "df": 0.0}}]})
    lm = stackup_line(t.block("T1"))
    assert lm.impedance == pytest.approx(microstrip_z0(0.3, 0.17, 4.2), rel=0.02)


def test_touchstone_line_matches_simple(tmp_path):
    """An ideal 50 ohm, 800 ps line written as an .s2p behaves like the
    simple line."""
    f = np.linspace(0, 20e9, 2001)
    tau = 800e-12
    lines = ["# Hz S RI R 50"]
    for fi in f:
        s21 = np.exp(-2j * np.pi * fi * tau)
        lines.append(f"{fi:.6e} 0 0 {s21.real:.9f} {s21.imag:.9f} "
                     f"{s21.real:.9f} {s21.imag:.9f} 0 0")
    (tmp_path / "line.s2p").write_text("\n".join(lines))
    a = _link({"r_out_ohm": 30, "rise_ps": 200, "fall_ps": 200}, {"c_in_pf": 2},
              {"definition": "touchstone", "sparam_file": str(tmp_path / "line.s2p")})
    b = _link({"r_out_ohm": 30, "rise_ps": 200, "fall_ps": 200}, {"c_in_pf": 2},
              {"z0_ohm": 50, "length_mm": tau * C0 / math.sqrt(3.6) * 1e3})
    va = simulate(a).cases[0].probes["U2.in"].v
    vb = simulate(b).cases[0].probes["U2.in"].v
    assert np.max(np.abs(va - vb)) < 0.03


def test_terminations_dc_levels():
    t = Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": [{"id": "U1", "type": "driver", "params": {"r_out_ohm": 50, "v_high_v": 3.3}},
                   {"id": "T1", "type": "tline", "params": {"length_mm": 50}},
                   {"id": "RT", "type": "termination",
                    "params": {"mode": "thevenin", "r_ohm": 100, "r2_ohm": 100, "vcc_v": 3.3}}],
        "wires": [["U1.out", "T1.a"], ["T1.b", "RT.a"]]})
    cr = simulate(t).cases[0]
    v = cr.probes["RT.a"].v
    # Low: 1.65 V Thevenin (50 ohm) against 50 ohm to 0 -> 0.825; high: -> 2.475.
    assert np.median(v[: len(v) // 5]) == pytest.approx(0.825, abs=0.01)
    assert np.median(v[len(v) * 2 // 5: len(v) // 2]) == pytest.approx(2.475, abs=0.01)


# --- lossless parts at DC -----------------------------------------------------------------

_PAIR_100 = {"diff": True, "zdiff_ohm": 100}


@pytest.mark.parametrize("line", [
    {"loss_db_per_mm": 0.0},
    {"definition": "rlgc", "r_ohm_per_mm": 0, "rs_ohm_per_mm": 0},
])
@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_lossless_pair_levels(engine, line):
    """0.7 V open circuit, 2 x 50 ohm into 100 ohm: +/-0.35 V either engine."""
    t = _link({"diff": True, "r_out_ohm": 50}, {"diff": True}, {**_PAIR_100, **line})
    v = simulate(t, engine=engine).cases[0].probes["U2.in"].v
    assert v.min() == pytest.approx(-0.35, abs=0.02)
    assert v.max() == pytest.approx(0.35, abs=0.02)


@pytest.mark.parametrize("engine", ["live", "accurate"])
@pytest.mark.parametrize("middle", [
    ("tline", {}), ("coupled", {"loss_db_per_mm": 0.0}), ("inductor", {"r_ohm": 0.0})])
@pytest.mark.parametrize("ibis", [False, True])
def test_lossless_part_passes_dc(synth, engine, middle, ibis):
    """A part with no resistance is a short at DC: its two ends settle to
    the same level into a 50 ohm load. The driver starts high (inverted):
    from 0 V an open circuit would look right too."""
    kind, params = middle
    a, b = ("a1", "b1") if kind == "coupled" else ("a", "b")
    t = Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": [{"id": "U1", "type": "driver",
                    "params": _ibis(synth, "drv", invert=True) if ibis
                    else {"r_out_ohm": 50, "invert": True}},
                   {"id": "X", "type": kind, "params": params},
                   {"id": "RT", "type": "termination", "params": {"r_ohm": 50}}],
        "wires": [["U1.out", f"X.{a}"], [f"X.{b}", "RT.a"]]})
    p = simulate(t, engine=engine).cases[0].probes
    near, far = p["U1.out"].v, p["RT.a"].v
    n = len(far)
    if not ibis:
        assert np.median(far[: n // 5]) == pytest.approx(1.65, abs=0.01)
        assert np.median(far[n * 2 // 5: n // 2]) == pytest.approx(0.0, abs=0.01)
    for part in (slice(0, n // 5), slice(n * 2 // 5, n // 2)):
        assert np.median(near[part]) == pytest.approx(np.median(far[part]), abs=0.01)


@pytest.mark.parametrize(("kind", "params"), [
    ("tline", {"length_mm": 0.4}), ("tline", {"length_mm": 1.6}), ("tline", {"length_mm": 10}),
    ("tline", {"length_mm": 100}), ("inductor", {"l_nh": 0.3, "r_ohm": 0.0}),
    ("via", {"stub_b_mm": 1.0})])
def test_accurate_settles_to_the_dc_level(synth, kind, params):
    """However short the part, and at the default time step: a part shorter
    than a sample used to leave the load up to 27 mV off."""
    def run(per_edge: int):
        t = Topology.from_dict({
            "settings": {"stimulus": {"kind": "step", "window_ns": 40},
                         "samples_per_edge": per_edge},
            "blocks": [{"id": "U1", "type": "driver", "params": _ibis(synth, "drv", invert=True)},
                       {"id": "X", "type": kind, "params": params},
                       {"id": "RT", "type": "termination", "params": {"r_ohm": 50}}],
            "wires": [["U1.out", "X.a"], ["X.b", "RT.a"]]})
        c = simulate(t, engine="accurate").cases[0]
        assert not c.error
        return c.t, c.probes
    t, p = run(12)
    tf, pf = run(96)
    low = slice(len(t) * 2 // 5, len(t) // 2)
    for pin in ("U1.out", "RT.a"):
        assert np.max(np.abs(p[pin].v[low])) < 1e-4
        assert np.max(np.abs(p[pin].v - np.interp(t, tf, pf[pin].v))) < 3e-3


@pytest.mark.parametrize("engine", ["live", "accurate"])
@pytest.mark.parametrize("line", [
    {}, {"length_mm": 1.0}, {"length_mm": 37.0}, {"n_lines": 4}, {"loss_db_per_mm": 0.01}])
@pytest.mark.parametrize("load", [None, "receiver"])
def test_unconnected_line_stays_near_ground(engine, line, load):
    """A line with nothing holding it at DC beside a driven one: the case
    solves (its matrix must not be singular) and the line settles within the
    crosstalk step (0.1 V here) of 0 V, not at an arbitrary level."""
    blocks = [{"id": "U1", "type": "driver", "params": {"r_out_ohm": 50, "invert": True}},
              {"id": "X", "type": "coupled", "params": line},
              {"id": "RT", "type": "termination", "params": {"r_ohm": 50}}]
    wires = [["U1.out", "X.a1"], ["X.b1", "RT.a"]]
    if load:
        blocks.append({"id": "U2", "type": "receiver", "params": {"r_in_ohm": 0}})
        wires.append(["X.b2", "U2.in"])
    cr = simulate(Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": blocks, "wires": wires}), engine=engine).cases[0]
    assert cr.error is None
    far = cr.probes["RT.a"].v
    n = len(far)
    assert np.median(far[: n // 5]) == pytest.approx(1.65, abs=0.02)
    for pin in ("X.a2", "X.b2"):
        v = cr.probes[pin].v
        for part in (slice(0, n // 5), slice(n * 2 // 5, n // 2)):
            assert abs(np.median(v[part])) < 0.1


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_far_end_crosstalk_has_enough_steps_on_its_edge(engine, monkeypatch):
    """Far-end crosstalk is the edge's slope, so its peak suffers first from a
    coarse time step: the default is within 1 % of one four times finer."""
    from fysa.prelayout import stimulus
    topo = Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 6}},
        "blocks": [
            {"id": "U1", "type": "driver", "params": {"r_out_ohm": 50, "rise_ps": 100}},
            {"id": "X", "type": "coupled", "params": {
                "definition": "rlgc", "length_mm": 100, "l_matrix": "0.33 0.06; 0.06 0.33",
                "c_matrix": "0.13 -0.01; -0.01 0.13"}},
            *({"id": k, "type": "termination", "params": {"r_ohm": 50}}
              for k in ("R1", "R2", "R3"))],
        "wires": [["U1.out", "X.a1"], ["X.b1", "R1.a"], ["X.a2", "R2.a"], ["X.b2", "R3.a"]]})

    def peak() -> float:
        cr = simulate(topo, engine=engine).cases[0]
        assert cr.error is None
        return float(np.abs(cr.probes["R3.a"].v).max())
    got = peak()
    monkeypatch.setattr(stimulus, "CROSSTALK_PER_EDGE", 192)
    assert got == pytest.approx(peak(), rel=0.01) and got > 0.05


# --- command line -------------------------------------------------------------------------

def test_cli_new_check_run(tmp_path, capsys):
    from fysa.cli import main
    f = tmp_path / "x.whatif"
    assert main(["whatif", "new", str(f), "--template", "cmos"]) == 0
    assert main(["whatif", "new", str(f)]) == 2                     # exists
    assert main(["whatif", "check", str(f)]) == 0
    csv_path = tmp_path / "r.csv"
    rc = main(["whatif", "run", str(f), "--set", "T1.length_mm=3 in",
               "--csv", str(csv_path)])
    out = capsys.readouterr().out
    assert rc == 0 and "U2" in out and "pass" in out
    assert "Flight ps" in csv_path.read_text(encoding="utf-8")
    assert main(["whatif", "run", str(f), "--set", "U2.vinh_v=3.4"]) == 1   # fails margin
    assert main(["whatif", "run", str(f), "--set", "Q.x=1"]) == 2


def test_cli_ibis_listing(synth, capsys):
    from fysa.cli import main
    assert main(["whatif", "ibis", str(synth), "--search", "lvds", "--drivers"]) == 0
    out = capsys.readouterr().out
    assert "lvds_out" in out and "lvds_in" not in out


@pytest.mark.skipif(not os.environ.get("FYSA_AGILEX_IBIS"),
                    reason="set FYSA_AGILEX_IBIS to Altera's agilex_5_device_gpio.ibs")
def test_agilex_lvds_link():
    f = os.environ["FYSA_AGILEX_IBIS"]
    t = _link(_ibis(Path(f), "tds13_out_poff_vhigh", diff=True, package="ibis"),
              _ibis(Path(f), "tds13_in_e0t100", diff=True, package="ibis"),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 150},
              stim={"kind": "prbs", "bit_rate_mbps": 800, "n_bits": 31})
    res = simulate(t, engine="live")
    m = res.cases[0].metrics[0]
    assert m.passed and 0.25 < m.high_level_v < 0.5
    assert any("R_ser_out_tds_13V_100" in n for n in res.notes)


def _flight(name: str, engine: str = "live", **changes) -> float:
    from fysa.prelayout.run import simulate
    from fysa.prelayout.templates import make
    t = make(name)
    stim = changes.pop("stimulus", {})
    t.settings["stimulus"].update(stim)
    for key, value in changes.items():
        block, param = key.split("__")
        t.block(block).params[param] = value
    return simulate(t, engine=engine).cases[0].metrics[0].flight_s


def test_flight_time_of_a_matched_driver_on_both_edges():
    """The driver's falling edge stops half way until the reflection is back."""
    delay = 0.12 * 3.6 ** 0.5 / 299792458.0
    got = _flight("cmos", stimulus={"window_ns": 20.0}, U1__r_out_ohm=17.0, U1__rise_ps=20.0,
                  U1__fall_ps=20.0, U2__c_in_pf=0.0)
    assert got == pytest.approx(delay, abs=0.03e-9)


@pytest.mark.parametrize("engine", ["live", "accurate"])
@pytest.mark.parametrize("length_mm, rate", [(150.0, 800.0), (600.0, 800.0), (600.0, 2500.0)])
def test_flight_time_when_the_line_holds_several_bits(engine, length_mm, rate):
    delay = length_mm * 1e-3 * 3.6 ** 0.5 / 299792458.0
    got = _flight("lvds", engine, stimulus={"bit_rate_mbps": rate}, T1__length_mm=length_mm)
    assert delay < got < delay + 0.15e-9


def test_flight_time_is_blank_when_the_receiver_follows_another_driver():
    from fysa.prelayout.metrics import Launch, flight_times
    t = np.arange(400) * 1e-11
    bits = np.array([0, 1, 1, 0], dtype=np.int8)
    v = bits[(np.arange(400) // 100)].astype(float)
    launch = Launch(v, 0.25, 0.75, bits)
    assert flight_times(t, launch, np.roll(v, 30), 0.5, 1e-9) == pytest.approx(
        [0.3e-9] * 2, abs=5e-12)
    other = (np.arange(400) // 5 % 2).astype(float)
    assert flight_times(t, launch, other, 0.5, 1e-9) == []
