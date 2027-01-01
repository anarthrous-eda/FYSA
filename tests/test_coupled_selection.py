"""Signals opened in SI Lab together are coupled to each other wherever they run
side by side, whichever is the main one."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pytest

from fysa.board import load_board
from fysa.cli_sim import _attach_copper
from fysa.prelayout.from_board import topology_from_selection
from fysa.prelayout.lines import parse_matrix
from fysa.prelayout.run import simulate
from fysa.project_file import ProjectFile, load_beside
from fysa.sim.linegroups import MAX_LINES, SNAP_MM, Beside, line_groups
from fysa.viewer.board_extraction import summary

from .conftest import REPO
from .design_builder import DesignBuilder
from .test_bundles import sandwich
from .test_coupling import four_layer_stackup

SPI = ["SPI_SCK", "SPI_MOSI", "SPI_MISO", "SPI_CS"]


@pytest.fixture(scope="module")
def demo():
    design = REPO / "ExampleDesigns" / "Demo_Board" / "Demo_Board.kicad_pcb"
    project = load_beside(design)
    board = load_board(design)
    board.set_stackup_overrides(project.stackup_overrides)
    _attach_copper(board)
    return board, project


def sections(topo):
    """Each coupled section by its nets and length, with each two nets' mutual
    inductance and capacitance: the same whatever the order of its lines."""
    out = []
    for b in topo.blocks:
        if b.type != "coupled":
            continue
        nets, n = b.origin["nets"], int(b.p("n_lines"))
        k = np.argsort(nets)
        out.append((sorted(nets), b.p("length_mm"), *(
            parse_matrix(b.p(m), n)[np.ix_(k, k)] for m in ("l_matrix", "c_matrix"))))
    return sorted(out, key=lambda s: (s[0], s[1]))


def lengths(topo):
    """The copper of each net in the schematic, its vias apart."""
    out = defaultdict(float)
    for b in topo.blocks:
        if b.type in ("tline", "coupled") and not b.origin.get("via"):
            for net in b.origin["nets"]:
                out[net] += b.p("length_mm")
    return out


def test_bus_and_analogue_input_do_not_depend_on_the_order(demo):
    first = topology_from_selection(*demo, [*SPI, "AIN"])
    assert not first.problems()
    for order in (["AIN", *SPI], [*SPI[::-1], "AIN"]):
        a, b = sections(first), sections(topology_from_selection(*demo, order))
        assert len(a) == len(b)
        for x, y in zip(a, b, strict=True):
            assert x[0] == y[0] and x[1] == pytest.approx(y[1])
            assert np.allclose(x[2], y[2]) and np.allclose(x[3], y[3])


def test_every_neighbour_on_the_bus_is_coupled(demo):
    topo = topology_from_selection(*demo, ["AIN", *SPI])
    together = defaultdict(float)
    for nets, mm, ind, cap in sections(topo):
        for i, one in enumerate(nets):
            for j in range(i + 1, len(nets)):
                if ind[i, j] > 0:
                    assert cap[i, j] < 0
                    together[one.removesuffix("_R"), nets[j].removesuffix("_R")] += mm
    assert together["AIN", "SPI_SCK"] == pytest.approx(16)
    assert together["SPI_MOSI", "SPI_SCK"] > 25      # lost when AIN was the main signal
    assert together["SPI_MISO", "SPI_MOSI"] == pytest.approx(30)
    assert together["SPI_CS", "SPI_MISO"] == pytest.approx(18)
    text = summary(topo)
    assert "Coupled together" in text and "AIN + SPI_SCK + SPI_MOSI + SPI_MISO   ·   12 mm" in text


def test_no_copper_is_lost_or_counted_twice(demo):
    board, _project = demo
    mm = lengths(topology_from_selection(*demo, [*SPI, "AIN"], pads=False))
    for net, got in mm.items():
        drawn = sum(s.length_mm for (n, _l), runs in board.traces.items() if n == net
                    for t in runs for s in t.segments)
        assert got == pytest.approx(drawn, abs=0.05), net


def test_a_victim_opened_with_the_bus_is_held_quiet(demo):
    topo = topology_from_selection(*demo, [*SPI, "AIN"])
    data = {b.origin["nets"][0]: b.p("data") for b in topo.blocks if b.type == "driver"}
    assert data == {"SPI_SCK_R": "main", "SPI_MOSI": "other", "SPI_MISO": "other",
                    "SPI_CS": "other", "AMP_OUT": "quiet low"}
    assert "AIN is a victim" in topo.notes
    board, _project = demo
    plain = topology_from_selection(board, ProjectFile(), [*SPI, "AIN"])
    assert all(b.p("data") != "quiet low" for b in plain.blocks if b.type == "driver")
    (case,) = simulate(topo).cases
    noise = {m.block: m.noise_pp_v for m in case.metrics if m.quiet}
    assert 0.001 < noise["U2_1"] < 0.5


def test_an_uncoupled_signal_is_named(demo):
    topo = topology_from_selection(*demo, ["SPI_MOSI", "SPI_MISO", "STEPPED"])
    assert "STEPPED: not beside any of the other signals" in topo.notes


def test_same_matrices_as_the_bundle_round_a_victim():
    """Where all lines run beside the victim the two ways agree."""
    from fysa.prelayout.from_board import topology_from_net
    board = sandwich(one_side=True).board()
    old = [s for s in sections(topology_from_net(board, None, "AIN", aggressors=2))
           if len(s[0]) == 3]
    new = [s for s in sections(topology_from_selection(board, None, ["SCLKA", "AIN", "SCLKB"]))
           if len(s[0]) == 3]
    assert sum(s[1] for s in new) == pytest.approx(sum(s[1] for s in old))
    for s in new:
        assert np.allclose(s[2], old[0][2], rtol=1e-4) and np.allclose(s[3], old[0][3], rtol=1e-4)


def test_a_wide_bus_is_split_at_its_weakest_coupling():
    b = DesignBuilder(stackup=four_layer_stackup())
    nets = [f"D{i}" for i in range(10)]
    y = 0.0
    for i, net in enumerate(nets):
        y += 0.5 if i == 4 else 0.3        # the gap after D3 is the widest
        b.part(f"U{i + 1}", "BUF", {"1": net}, at=(0, y))
        b.part(f"U{i + 21}", "DEV", {"1": net}, at=(20, y))
        b.track(net, (0, y), (20, y), width=0.15)
    topo = topology_from_selection(b.board(), None, nets)
    assert not topo.problems()
    widths = [int(x.p("n_lines")) for x in topo.blocks if x.type == "coupled"]
    assert widths and max(widths) <= MAX_LINES
    found = [set(s[0]) for s in sections(topo)]
    assert not any({"D3", "D4"} <= s for s in found)
    assert "More than 8 lines run together" in topo.notes and "D3 / D4" in topo.notes


def test_cuts_are_carried_through_a_line_in_between():
    """Run 2 has a junction at 4. Run 0 is beside run 1 alone, which faces the
    other way, and is cut opposite it."""
    groups, left = line_groups(
        [Beside(0, 0, 10, 1, 10, 0, 0.2, 0.1), Beside(1, 0, 10, 2, 0, 10, 0.3, 0.2)],
        {0: [0, 10], 1: [0, 10], 2: [0, 4, 10]})
    assert not left and sorted(g.length_mm for g in groups) == pytest.approx([4, 6])
    for g in groups:
        at = {r: (a, b) for r, a, b in g.lines}
        assert at[1] == at[2] and at[0] == pytest.approx((10 - at[1][0], 10 - at[1][1]))


def test_tracks_at_a_slight_angle_end():
    """Three lines whose stretches don't quite agree: the cuts are finite."""
    d = 2.5 * SNAP_MM
    groups, _left = line_groups(
        [Beside(0, 0, 50, 1, 0, 50 - d, 0.2, 0.2), Beside(1, 0, 50, 2, d, 50, 0.2, 0.2),
         Beside(0, 0, 50, 2, 0, 50, 0.05, 0.05)], {r: [0, 20, 50] for r in range(3)})
    assert len(groups) < 12
    assert sum(g.length_mm for g in groups if len(g.lines) == 3) > 49


def test_results_name_the_board_net(demo):
    topo = topology_from_selection(*demo, [*SPI, "AIN"])
    res = simulate(topo)
    assert {r["Receiver"]: r["Net"] for r in res.rows()}["U2_3"] == "SPI_SCK"
    assert res.net_of("U2_3.in") == res.net_of("U2_3.die") == "SPI_SCK"
    bundle = next(b for b in topo.blocks if b.type == "coupled")
    assert res.net_of(f"{bundle.id}.a1") == bundle.origin["nets"][0]
    assert "Net" in res.to_csv().splitlines()[0]
    res.nets = {}
    assert all("Net" not in r for r in res.rows())       # a design drawn by hand
