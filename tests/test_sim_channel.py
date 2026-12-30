"""Phase 5: differential pairs, channel eyes and S-parameter export on a
synthetic board."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.project_file import ProjectFile
from fysa.sim.channel import export_sparams, run_channels, simulate_channel
from fysa.sim.netparams import passivity_violation, reciprocity_error
from fysa.sim.settings import SimSettings
from fysa.sim.touchstone import read_touchstone

from .design_builder import DesignBuilder
from .test_coupling import four_layer_stackup


def pair_board(length: float = 80.0, gap: float = 0.15, w: float = 0.15) -> DesignBuilder:
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(0, 0))
    b.part("U2", "PHY", {"1": "LNK_P", "2": "LNK_N"}, at=(length + 4, 0))
    pitch = gap + w
    for k, net in enumerate(("LNK_P", "LNK_N")):
        y = 3 + k * pitch
        b.track(net, (k, 0), (k, y), width=w)
        b.track(net, (k, y), (length + 4 + k, y), width=w)
        b.track(net, (length + 4 + k, y), (length + 4 + k, 0), width=w)
    return b


@pytest.fixture(scope="module")
def board():
    return pair_board().board()


def test_pair_channel(board):
    s = SimSettings(data_rate_bps=1e9)
    r = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"], settings=s)
    assert r is not None and r.kind == "pair"
    assert r.tx.startswith("U1.") and r.rx.startswith("U2.")
    assert r.sections and r.zdiff_range is not None
    lo, hi = r.zdiff_range
    assert 50 < lo <= hi < 150
    assert r.skew_s < 20e-12                 # the legs differ by 1 mm at each end only
    assert 0.0 < r.il_db_nyquist < 6.0       # 8 cm of FR4-like line at 500 MHz
    assert r.eye is not None and r.eye.height_v > 0.3
    assert r.pda is not None and r.pda.height_v <= r.eye.height_v + 1e-6


def test_a_pairs_swing_is_each_legs_and_matches_pre_layout(board):
    """0.35 V a leg is an LVDS driver's |VOD|: Vp - Vn runs from -0.35 V to
    +0.35 V. The same pair sent to the pre-layout editor must agree."""
    from fysa.prelayout.from_board import topology_from_pair
    from fysa.prelayout.run import simulate
    s = SimSettings(data_rate_bps=655e6, tx_rise_s=260e-12, tx_swing_v=0.35)
    r = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"], settings=s)
    assert r is not None and r.eye is not None
    assert r.eye.level_one == pytest.approx(0.35, rel=0.05)
    assert r.eye.level_zero == pytest.approx(-0.35, rel=0.05)
    assert any(c.name == "eye" and int(c.value.split("%")[0]) in range(90, 101)
               for c in r.checks)
    case = simulate(topology_from_pair(board, ProjectFile(), "LNK_P", "LNK_N",
                                       settings=s)).cases[0]
    rx = next(m for m in case.metrics if m.probe and m.probe.startswith("U2"))
    assert rx.eye_height_v == pytest.approx(r.eye.height_v, rel=0.05)


def test_losses_close_the_eye_at_higher_rates(board):
    slow = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"],
                            settings=SimSettings(data_rate_bps=1e9))
    fast = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"],
                            settings=SimSettings(data_rate_bps=10e9, tx_rise_s=20e-12))
    assert slow is not None and fast is not None
    assert fast.il_db_nyquist > slow.il_db_nyquist
    assert fast.eye is not None and slow.eye is not None
    assert fast.eye.height_v < slow.eye.height_v


def test_run_channels_finds_named_pairs(board):
    res = run_channels(board, ProjectFile(), settings=SimSettings(data_rate_bps=1e9))
    assert [c.name for c in res.channels] == ["LNK"]


def test_sparameter_export(board, tmp_path):
    f = np.geomspace(1e6, 5e9, 60)
    path = tmp_path / "lnk.s2p"
    net = export_sparams(board, ["LNK_P"], [("U1", "1"), ("U2", "1")], path, freqs=f)
    assert path.is_file()
    back = read_touchstone(path)
    assert back.s.shape == (60, 2, 2) and back.ports == ["U1.1", "U2.1"]
    assert np.allclose(back.s, net.s, atol=1e-9)
    assert np.max(reciprocity_error(net.s)) < 1e-6
    assert np.max(passivity_violation(net.s)) < 1e-6
    assert abs(net.s[0, 1, 0]) > 0.95           # a thru at low frequency
    assert abs(net.s[-1, 1, 0]) < abs(net.s[0, 1, 0])
    four = export_sparams(board, ["LNK_P", "LNK_N"],
                          [("U1", "1"), ("U1", "2"), ("U2", "1"), ("U2", "2")], None, freqs=f)
    assert four.s.shape == (60, 4, 4)


def test_report_has_the_simulation_sections(tmp_path):
    from fysa.report import ReportSettings, build_report, write_report

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board
    board = _with_supply_pins(supplied_board()).board()
    project = tagged(["SCLK"], ["AIN"])
    s = ReportSettings(include_noise=True, include_si=True, include_channels=True)
    rep = build_report(board, project, s)
    ids = [sec.id for sec in rep.sim_sections]
    assert ids == ["noise", "si", "timing", "stubs", "channels"]
    assert rep.sim_sections[0].rows[0][0] == "AIN"
    assert any(a.startswith("Simulation, aggressor drive:") for a in rep.assumptions)
    html_path, = write_report(rep, tmp_path / "r.html")
    text = html_path.read_text(encoding="utf-8")
    assert "Crosstalk and supply noise" in text and "Reflections and termination" in text
    pdf_path, = write_report(rep, tmp_path / "r.pdf")
    assert pdf_path.stat().st_size > 1000


def test_a_pair_takes_the_verdict_of_its_own_page():
    from types import SimpleNamespace

    from fysa.sim.channel import ChannelResult, defer
    a, b = (SimpleNamespace(nets=(f"{n}_P", f"{n}_N"), own=None, verdict="FAIL")
            for n in ("PCIE_TX0", "OTHER"))
    defer([a, b], {"PCIe": {"PCIE_TX0_P": "PASS", "PCIE_TX0_N": "WARN", "OTHER_P": "PASS"}})
    assert a.own == ("PCIe", "WARN") and b.own is None
    assert ChannelResult.standing.fget(a) == "WARN" and ChannelResult.standing.fget(b) == "FAIL"
    assert ChannelResult.reasons.fget(a) == "From the PCIe page"
