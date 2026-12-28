"""What-if mode, second round: intra-pair skew, per-driver data and quiet
victims, coupled-line crosstalk, sending a board signal to What-if, running
IBIS-AMI libraries, and the PDF report."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Topology

from . import prelayout_ibis
from .test_prelayout import _ibis, _link


@pytest.fixture(scope="module")
def synth(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    prelayout_ibis.write(p)
    return p


# --- skew, data patterns, quiet lines --------------------------------------------------------

def _rising(t, v, level):
    s = v - level
    i = np.nonzero((s[:-1] < 0) & (s[1:] >= 0))[0]
    return t[i] + s[i] / (s[i] - s[i + 1]) * (t[i + 1] - t[i])


def test_skew_on_the_n_leg(synth):
    t = _link({"diff": True, "skew_ps": 100.0, "rise_ps": 100, "fall_ps": 100,
               "r_out_ohm": 50}, {"diff": True},
              {"diff": True, "zdiff_ohm": 100, "length_mm": 50})
    cr = simulate(t).cases[0]
    pr = cr.probes["U1.out"]
    assert pr.vp is not None and pr.vn is not None
    p_up = _rising(cr.t, pr.vp, float(np.mean(pr.vp)))
    n_dn = _rising(cr.t, -pr.vn, float(np.mean(-pr.vn)))
    assert n_dn[0] - p_up[0] == pytest.approx(100e-12, abs=15e-12)
    # An IBIS pair's [Diff Pin] tdelay (20 ps typ) is added on its own.
    t2 = _link(_ibis(synth, "lvds_out", diff=True), _ibis(synth, "lvds_in", diff=True),
               {"diff": True, "zdiff_ohm": 100, "length_mm": 50},
               stim={"kind": "prbs", "bit_rate_mbps": 400, "n_bits": 31})
    res = simulate(t2)
    assert any("[Diff Pin] skew 20 ps" in n for n in res.notes)


@pytest.mark.parametrize("engine", ["live", "accurate"])
def test_independent_breakout_lengths_change_the_common_mode(engine):
    from fysa.prelayout.templates import make

    t = make("split")
    matched = simulate(t, engine=engine).cases[0]
    assert matched.passed and matched.metrics[0].diff
    assert np.ptp(matched.probes["RX.in"].vcm) < 1e-4
    t.block("TX_N").params["length_mm"] *= 2
    skewed = simulate(t, engine=engine).cases[0]
    delays = skewed.line_delays_s
    assert delays["TX_N"] == pytest.approx(2 * delays["TX_P"])
    assert np.ptp(skewed.probes["RX.in"].vcm) > 0.05


def test_other_and_quiet_data():
    from fysa.prelayout.stimulus import bits_for, make_pattern
    p = make_pattern({"kind": "prbs", "prbs_order": 7, "n_bits": 127, "bit_rate_mbps": 100})
    assert not np.array_equal(bits_for(p, "other"), p.bits)
    assert bits_for(p, "quiet low").sum() == 0 and bits_for(p, "quiet high").all()
    t = _link({"data": "quiet low"}, {"c_in_pf": 2},
              stim={"kind": "prbs", "bit_rate_mbps": 200, "n_bits": 31})
    m = simulate(t).cases[0].metrics[0]
    assert m.quiet and m.passed and np.isnan(m.high_margin_v)
    assert m.low_margin_v == pytest.approx(0.8, abs=1e-3)        # Vinl - 0 V


def test_quiet_ibis_driver_holds_its_level(synth):
    for engine in ("live", "accurate"):
        t = _link(_ibis(synth, "drv", data="quiet high"), _ibis(synth, "rcv"),
                  stim={"kind": "prbs", "bit_rate_mbps": 200, "n_bits": 31})
        v = simulate(t, engine=engine).cases[0].probes["U2.die"].v
        assert np.allclose(v, prelayout_ibis.VCC, atol=0.01), engine


# --- coupled lines ----------------------------------------------------------------------------

def _xtalk(next_pct: float, **cpl) -> Topology:
    """An aggressor and a quiet victim on matched coupled lines (every end
    in Z0)."""
    return Topology.from_dict({
        "settings": {"stimulus": {"kind": "step", "window_ns": 40}},
        "blocks": [
            {"id": "A", "type": "driver", "params": {"r_out_ohm": 50, "v_high_v": 1.0,
                                                     "rise_ps": 100, "fall_ps": 100}},
            {"id": "V", "type": "driver", "params": {"r_out_ohm": 50, "data": "quiet low"}},
            {"id": "X", "type": "coupled", "params": {"z0_ohm": 50, "eps_eff": 4.0,
                                                      "next_pct": next_pct,
                                                      "length_mm": 300, **cpl}},
            {"id": "RA", "type": "termination", "params": {"r_ohm": 50}},
            {"id": "RV", "type": "termination", "params": {"r_ohm": 50}}],
        "wires": [["A.out", "X.a1"], ["V.out", "X.a2"], ["X.b1", "RA.a"], ["X.b2", "RV.a"]]})


def test_coupled_next_closed_form():
    """Homogeneous coupled lines, matched: the victim's near end sees Kb times
    the incident step once the line is longer than half the edge; the far
    end sees almost nothing."""
    t = _xtalk(3.0)
    cr = simulate(t, engine="live").cases[0]
    near = cr.probes["X.a2"].v
    far = cr.probes["X.b2"].v
    assert np.max(near) == pytest.approx(0.03 * 0.5, rel=0.08)
    assert np.max(np.abs(far)) < 0.1 * np.max(near)
    assert "Kb 3 %" in cr.lines["X"]
    acc = simulate(t, engine="accurate").cases[0]
    assert np.max(np.abs(acc.probes["X.a2"].v - near)) < 2e-3


def test_coupled_stackup_and_rlgc():
    from fysa.prelayout.lines import coupled_line, parse_matrix
    t = Topology.from_dict({"blocks": [{"id": "X", "type": "coupled", "params": {
        "definition": "stackup", "n_lines": 3, "width_mm": 0.15, "spacing_mm": 0.15,
        "height_mm": 0.1}}]})
    lm = coupled_line(t.block("X"))
    assert lm.L is not None and lm.L.shape == (3, 3)
    assert lm.L[0, 1] > lm.L[0, 2] > 0                       # nearer lines couple more
    assert "FEXT" in lm.summary
    with pytest.raises(ValueError):
        parse_matrix("1 2; 3 4", 2)                            # not symmetric
    with pytest.raises(ValueError):
        parse_matrix("1 2 3", 2)
    t2 = Topology.from_dict({"blocks": [{"id": "X", "type": "coupled", "params": {
        "definition": "rlgc", "l_matrix": "0.33 0.04; 0.04 0.33",
        "c_matrix": "0.13 0.01; 0.01 0.13"}}]})
    lm2 = coupled_line(t2.block("X"))
    assert lm2.C is not None and lm2.C[0, 1] < 0               # mutual taken as Maxwell
    bad = Topology.from_dict({"blocks": [{"id": "X", "type": "coupled", "params": {
        "definition": "rlgc", "l_matrix": "0.33"}}]})
    assert any("L matrix" in p for p in bad.problems())


def test_crosstalk_template_runs():
    from fysa.prelayout.templates import make
    res = simulate(make("crosstalk"))
    rows = {r["Receiver"]: r for r in res.rows()}
    assert rows["VIC_RX"]["Noise p-p mV"]
    assert rows["AGG_RX"]["Result"] == "pass"


# --- from a board -----------------------------------------------------------------------------

def test_from_board_net(sandbox):
    from fysa.prelayout.from_board import topology_from_net
    from fysa.project_file import ProjectFile
    from fysa.solver2d.board_xsec import trace_impedance
    t = topology_from_net(sandbox, ProjectFile(), "P1V_TRACE")
    assert not t.problems()
    types = sorted(b.type for b in t.blocks)
    assert types.count("driver") == 1 and "receiver" in types and "tline" in types
    line = next(b for b in t.blocks if b.type == "tline")
    ti = trace_impedance(sandbox.stackup, 1, 1.0)
    assert line.p("definition") == "rlgc"
    assert line.p("c_pf_per_mm") == pytest.approx(ti.c_pf_per_mm, rel=1e-3)
    assert line.p("length_mm") == pytest.approx(30.0, rel=0.05)
    assert not simulate(t).cases[0].error


def test_from_board_pair():
    from fysa.prelayout.from_board import topology_from_pair
    from fysa.project_file import ProjectFile

    from .test_sim_channel import pair_board
    board = pair_board().board()
    t = topology_from_pair(board, ProjectFile(), "LNK_P", "LNK_N")
    assert not t.problems(), t.problems()
    kinds = {b.type for b in t.blocks}
    assert {"driver", "receiver", "coupled"} <= kinds
    assert next(b for b in t.blocks if b.type == "driver").is_diff
    m = simulate(t).cases[0].metrics[0]
    assert m.diff and m.passed and m.eye_height_v > 0.2


def test_pair_drawn_from_receiver_faces_forward_without_changing_voltages():
    from dataclasses import replace

    from fysa.prelayout.from_board import topology_from_pair
    from fysa.project_file import ProjectFile

    from .test_sim_channel import pair_board

    design = pair_board()
    forward = topology_from_pair(design.board(), ProjectFile(), "LNK_P", "LNK_N")
    design.tracks = [replace(t, a=t.b, b=t.a) for t in reversed(design.tracks)]
    reverse = topology_from_pair(design.board(), ProjectFile(), "LNK_P", "LNK_N")
    for topo in (forward, reverse):
        for wire in topo.wires:
            left, right = sorted(wire, key=lambda pin: topo.block(pin.split(".")[0]).pos[0])
            assert left.partition(".")[2].startswith(("out.", "b"))
            assert right.partition(".")[2].startswith(("in.", "a"))
    original = simulate(forward).cases[0]
    redrawn = simulate(reverse).cases[0]
    for pin in ("U2_RX.in.p", "U2_RX.in.n"):
        np.testing.assert_allclose(original.probes[pin].v, redrawn.probes[pin].v, atol=1e-9)


# --- IBIS-AMI ---------------------------------------------------------------------------------

class _FakeAmi:
    """Stands in for a vendor library: a first-order peaking filter (a
    CTLE) with an output offset, through both entry points."""
    has_getwave = True

    def __init__(self, path, log):
        self.path = path
        self.log = log
        self.message = "fake"
        self.params_out = ""
        self.state = 0.0

    def init(self, impulse, dt, ui, params):
        m = np.atleast_2d(impulse)
        self.log.append(("init", params, m.shape[1], dt, ui, m.shape[0]))
        return 2.0 * np.asarray(impulse)

    def getwave(self, wave):
        self.log.append(("getwave", len(wave)))
        out = np.empty_like(wave)
        for i, x in enumerate(wave):
            out[i] = 0.5 + x + 0.3 * (x - self.state)
            self.state = x
        return out

    def close(self):
        self.log.append(("close",))


def test_ami_file_and_parameter_string():
    from fysa.prelayout.ami import parameter_string, parse_ami
    from fysa.prelayout.netlist import parse_overrides
    a = parse_ami(prelayout_ibis.AMI_TEXT)
    assert a.root == "rx" and a.getwave_exists and a.init_returns_impulse
    assert a.ignore_bits == 300
    assert parameter_string(a) == '(rx (Modulation "NRZ") (CTLE (Mode 2) (Gain_dB 0)))'
    s2 = parameter_string(a, {"CTLE.Mode": "3", "gain_db": "4"})
    assert "(Mode 3)" in s2 and "(Gain_dB 4)" in s2
    assert parse_overrides("CTLE.Mode=3; Gain_dB = 4") == {"CTLE.Mode": "3", "Gain_dB": "4"}


def test_ami_runs_after_the_pad(synth, monkeypatch):
    from fysa.prelayout import ami as amimod
    log: list = []
    monkeypatch.setattr(amimod, "load_library", lambda p: _FakeAmi(p, log))
    t = _link(_ibis(synth, "lvds_out", diff=True),
              _ibis(synth, "lvds_in", diff=True, ami_params="CTLE.Mode=1"),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 100},
              stim={"kind": "prbs", "bit_rate_mbps": 800, "n_bits": 63})
    res = simulate(t, engine="live")
    cr = res.cases[0]
    assert "U2.ami" in cr.probes
    rows = {r["Receiver"]: r for r in res.rows()}
    assert rows["U2 (AMI) (pair)"]["Result"] == "pass"
    init = next(x for x in log if x[0] == "init" and x[1].startswith("(rx"))
    assert "(Mode 1)" in init[1] and init[2] > 10
    fed = sum(x[1] for x in log if x[0] == "getwave")
    assert fed >= (300 // 63 + 1) * len(cr.probes["U2.die"].v)   # past Ignore_Bits
    assert ("close",) in log
    assert np.mean(cr.probes["U2.ami"].v) == pytest.approx(0.5, abs=0.05)
    assert any("RX GetWave)" in n and "TX GetWave" in n for n in res.notes)
    t.block("U2").params["ami"] = "off"
    t.block("U1").params["ami"] = "off"
    res2 = simulate(t, engine="live")
    assert "U2.ami" not in res2.cases[0].probes
    assert any("its equaliser is not (set off)" in n for n in res2.notes)


def test_ami_unloadable_library_is_a_note(synth):
    t = _link(_ibis(synth, "lvds_out", diff=True), _ibis(synth, "lvds_in", diff=True),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 100},
              stim={"kind": "prbs", "bit_rate_mbps": 800, "n_bits": 31})
    res = simulate(t)
    assert not res.cases[0].error
    assert any("IBIS-AMI not run" in n for n in res.notes)        # the empty stand-in


@pytest.mark.skipif(not os.environ.get("FYSA_AGILEX_IBIS"),
                    reason="set FYSA_AGILEX_IBIS to Altera's agilex_5_device_gpio.ibs")
def test_agilex_ami_dll():
    f = Path(os.environ["FYSA_AGILEX_IBIS"])
    t = _link(_ibis(f, "tds13_out_poff_vhigh", diff=True, package="ibis"),
              _ibis(f, "tds13_in_e0t100", diff=True, package="ibis"),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 300, "loss_db_per_mm": 0.03},
              stim={"kind": "prbs", "bit_rate_mbps": 1250, "n_bits": 63})
    res = simulate(t)
    rows = {r["Receiver"]: r for r in res.rows()}
    assert "U2 (AMI) (pair)" in rows
    assert any("rx_hcm_ctle_off_win64.dll run (RX GetWave)" in n for n in res.notes)


# --- PDF report -------------------------------------------------------------------------------

def test_pdf_report(tmp_path):
    from fysa.prelayout.report import write_pdf
    from fysa.prelayout.templates import make
    t = make("lvds")
    t.settings["corner"] = "all"
    res = simulate(t)
    data = write_pdf(t, res, tmp_path / "r.pdf").read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 20000
    assert data.count(b"/Subtype /Image") >= 2              # waveform and eye figures


def test_cli_pdf_and_from_board(tmp_path):
    from fysa.cli import main

    from .conftest import SANDBOX
    f = tmp_path / "x.whatif"
    assert main(["whatif", "new", str(f), "--template", "crosstalk"]) == 0
    pdf = tmp_path / "x.pdf"
    assert main(["whatif", "run", str(f), "--pdf", str(pdf)]) in (0, 1)
    assert pdf.read_bytes().startswith(b"%PDF")
    out = tmp_path / "net.whatif"
    assert main(["whatif", "from-board", str(SANDBOX), str(out), "--net", "P1V_TRACE"]) == 0
    assert Topology.load(out).blocks
    assert main(["whatif", "from-board", str(SANDBOX), str(out), "--net", "P1V_TRACE"]) == 2


class _Identity(_FakeAmi):
    """A model that changes nothing: Init and GetWave pass their input."""

    def init(self, impulse, dt, ui, params):
        m = np.atleast_2d(impulse)
        self.log.append(("init", str(self.path.name), m.shape[0]))
        return np.asarray(impulse).copy()

    def getwave(self, wave):
        self.log.append(("getwave", str(self.path.name), len(wave)))
        return np.asarray(wave).copy()


def test_tx_ami_chain_rebuilds_the_pad_signal(synth, monkeypatch):
    """With a transmitter model that changes nothing, the superposition the
    chain builds (stimulus through the TX model, then the channel's impulse
    response) is the pad waveform the Live engine simulates."""
    from fysa.prelayout import ami as amimod
    log: list = []
    monkeypatch.setattr(amimod, "load_library", lambda p: _Identity(p, log))
    t = _link(_ibis(synth, "lvds_out", diff=True),
              _ibis(synth, "lvds_in", diff=True, ami="off"),
              {"diff": True, "zdiff_ohm": 100, "length_mm": 100},
              stim={"kind": "prbs", "bit_rate_mbps": 800, "n_bits": 63})
    res = simulate(t, engine="live")
    cr = res.cases[0]
    assert any(x[0] == "getwave" and x[1].startswith("tx") for x in log)
    pad, rebuilt = cr.probes["U2.die"].v, cr.probes["U2.ami"].v
    assert np.max(np.abs(rebuilt - pad)) < 0.01 * np.ptp(pad) + 1e-3
    m = next(x for x in cr.metrics if x.block == "U2 (AMI)")
    assert "judged against the receiver's thresholds" in " ".join(m.notes)
    assert m.vinh == pytest.approx(0.1)                     # the pad's +/-vdiff


def test_aggressors_go_to_ami_init(synth, monkeypatch):
    from fysa.prelayout import ami as amimod
    log: list = []
    monkeypatch.setattr(amimod, "load_library", lambda p: _Identity(p, log))
    t = Topology.from_dict({
        "settings": {"stimulus": {"kind": "prbs", "bit_rate_mbps": 200, "n_bits": 31}},
        "blocks": [
            {"id": "A", "type": "driver", "params": {"data": "other", "v_high_v": 1.8,
                                                     "rise_ps": 300, "fall_ps": 300}},
            {"id": "V", "type": "driver", "params": _ibis(synth, "drv")},
            {"id": "X", "type": "coupled", "params": {"next_pct": 5.0, "length_mm": 150}},
            {"id": "RA", "type": "receiver", "params": {"c_in_pf": 2}},
            {"id": "RV", "type": "receiver", "params": _ibis(synth, "rcv")}],
        "wires": [["A.out", "X.a1"], ["V.out", "X.a2"], ["X.b1", "RA.in"], ["X.b2", "RV.in"]]})
    res = simulate(t)
    rows = [x for x in log if x[0] == "init"]
    assert rows and rows[0][2] == 2                       # the channel and one aggressor
    m = next(x for x in res.cases[0].metrics if x.block == "RV (AMI)")
    assert "1 aggressor(s) in AMI_Init" in " ".join(m.notes)


def test_aggressors_play_their_own_patterns():
    from fysa.prelayout.stimulus import bits_for, make_pattern
    p = make_pattern({"kind": "prbs", "prbs_order": 7, "n_bits": 127, "bit_rate_mbps": 100})
    a, b = bits_for(p, "other", 0), bits_for(p, "other", 1)
    assert not np.array_equal(a, b) and not np.array_equal(a, p.bits)


# --- aggressors and bundles from a board --------------------------------------------------------

def test_from_board_with_aggressors_as_a_bundle(tmp_path):
    """The victim between two clock lines (the noise tests' sandwich): its
    aggressors come too, the three lines side by side as one 3-line coupled
    block, each aggressor driver with its own pattern."""
    from fysa.prelayout.from_board import topology_from_net
    from fysa.project_file import ProjectFile

    from .test_bundles import sandwich
    board = sandwich().board()
    t = topology_from_net(board, ProjectFile(), "AIN", aggressors=2)
    assert not t.problems(), t.problems()
    bundles = [b for b in t.blocks if b.type == "coupled"]
    assert bundles and all(int(b.p("n_lines")) == 3 for b in bundles)
    assert sum(b.p("length_mm") for b in bundles) == pytest.approx(42.0, rel=0.05)
    others = [b for b in t.blocks if b.type == "driver" and b.p("data") == "other"]
    assert len(others) == 2
    assert "with aggressors" in t.notes
    res = simulate(t)
    assert not res.cases[0].error and len(res.cases[0].metrics) == 3
    # Without aggressors: the victim alone.
    alone = topology_from_net(board, ProjectFile(), "AIN")
    assert not any(b.type == "coupled" for b in alone.blocks)


# --- HTML report --------------------------------------------------------------------------------

def test_html_report(tmp_path):
    from fysa.prelayout.report import write_report
    from fysa.prelayout.templates import make
    t = make("lvds")
    res = simulate(t)
    html = write_report(t, res, tmp_path / "r.html", schematic_png=b"\x89PNG fake").read_text(
        encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert "<h2>Results</h2>" in html and html.count("data:image/png;base64,") >= 3
    assert 'class="pass"' in html
    pdf = write_report(t, res, tmp_path / "r.pdf")
    assert pdf.read_bytes().startswith(b"%PDF")


def test_cli_html_and_aggressors(tmp_path):
    from fysa.cli import main
    f = tmp_path / "x.whatif"
    assert main(["whatif", "new", str(f), "--template", "lvds"]) == 0
    out = tmp_path / "x.html"
    assert main(["whatif", "run", str(f), "--html", str(out)]) == 0
    assert "<h2>Waveforms</h2>" in out.read_text(encoding="utf-8")
