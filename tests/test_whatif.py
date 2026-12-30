"""What-If scenarios (Qt-free)."""
from __future__ import annotations

import pytest

from fysa.whatif import (
    ANALYSES,
    Cancelled,
    WhatIf,
    WidthChange,
    compare_scenario,
    run_whatif,
    scenario_board,
    scenario_stackup,
    solve_base,
)


def test_round_trip_and_cleaning():
    s = WhatIf("A", {"Dielectric 1": {"dk": 3.9, "thickness_mm": 0.3}},
               [WidthChange("Top Layer", 0.254, 0.2)])
    d = s.to_dict()
    t = WhatIf.from_dict(d)
    assert t.to_dict() == d
    bad = WhatIf.from_dict({"name": "B", "stackup_overrides": {"x": {"dk": -2, "df": "?"}},
                            "width_changes": [{"layer": "L", "from_mm": 0, "to_mm": 1}, 5]})
    assert bad.is_empty
    assert "Dielectric 1: dk 3.9, thickness 0.3" in s.describe()


def test_scenario_stackup_layers_on_project_overrides(sandbox):
    from dataclasses import replace
    board = replace(sandbox)
    board.set_stackup_overrides({"Dielectric 2": {"dk": 4.0, "df": 0.01}})
    st = scenario_stackup(board, WhatIf("x", {"Dielectric 2": {"dk": 3.0}}))
    ply = next(p for p in st.plies if p.name == "Dielectric 2")
    assert ply.dk == 3.0 and ply.df == 0.01       # scenario wins, the rest kept


def test_run_whatif(sandbox):
    s = WhatIf("narrow", width_changes=[WidthChange("Top Layer", 1.0, 0.5)])
    res = run_whatif(sandbox, s)
    trace = next(r for r in res.rows if r.net == "P1V_TRACE")
    assert trace.new_width_mm == 0.5 and trace.z0 > trace.base_z0
    other = next(r for r in res.rows if r.net == "P1V_ARC")
    assert other.z0 == pytest.approx(other.base_z0)   # untouched widths don't move
    assert "traces" in res.summary()


def test_loss_is_compared(sandbox):
    """A better laminate lowers the loss of every trace, more so at 5 GHz; a
    trace the scenario leaves alone keeps its own; the figures are the Trace
    panel's."""
    from fysa.sim.settings import SimSettings
    from fysa.solver2d.board_xsec import trace_impedance
    from fysa.trace_props import unit_loss
    dielectrics = [p.name for p in sandbox.stackup.plies if p.kind == "dielectric"]
    res = run_whatif(sandbox, WhatIf("better", {n: {"dk": 3.3, "df": 0.003}
                                                for n in dielectrics}))
    for r in res.rows:
        assert r.loss_delta_pct(5e9) < r.loss_delta_pct(1e9) < 0
        z = trace_impedance(sandbox.stackup, r.layer_id, r.width_mm)
        assert r.base_loss == unit_loss(sandbox, z, SimSettings())
    assert res.loss_hz == 5e9 and "Loss per mm at 5 GHz changes -" in res.summary()
    res = run_whatif(sandbox, WhatIf("narrow", width_changes=[
        WidthChange("Top Layer", 1.0, 0.5)]))
    change = {r.net: r.loss_delta_pct(5e9) for r in res.rows}
    assert change["P1V_TRACE"] != 0 and change["P1V_ARC"] == 0


def test_loss_takes_the_roughness_setting(sandbox):
    from fysa.project_file import ProjectFile
    project = ProjectFile()
    rough, _ = compare_scenario(sandbox, project, WhatIf("w", {"Dielectric 2": {"dk": 3.0}}))
    project.sim_settings = {"roughness_um": 0.0}
    assert rough.is_stale(sandbox, project)
    smooth, _ = compare_scenario(sandbox, project, WhatIf("w", {"Dielectric 2": {"dk": 3.0}}))
    assert smooth.rows[0].base_loss[5e9] < rough.rows[0].base_loss[5e9]


def test_changes_undo_one_at_a_time(sandbox):
    s = WhatIf("x", {"Dielectric 2": {"dk": 3.0, "thickness_mm": 0.05}},
               [WidthChange("Top Layer", 1.0, 0.8)])
    changes = s.changes(sandbox.stackup)
    assert [c.text.split(":")[0] for c in changes] == ["Dielectric 2", "Dielectric 2",
                                                       "Top Layer"]
    assert "→ 3" in changes[0].text                       # with the value it replaces
    s.undo(changes[0])
    assert s.stackup_overrides == {"Dielectric 2": {"thickness_mm": 0.05}}
    s.undo(changes[1])
    s.undo(changes[2])
    assert s.is_empty


def test_scenario_board_is_a_copy(sandbox):
    s = WhatIf("x", {"Dielectric 2": {"dk": 3.0}}, [WidthChange("Top Layer", 1.0, 0.8)])
    before = {k: [t.widths_mm for t in v] for k, v in sandbox.traces.items()}
    b = scenario_board(sandbox, s)
    from fysa.impedance import routed_widths
    top = next(c.layer_id for c in sandbox.stackup.copper if c.name == "Top Layer")
    assert ("P1V_TRACE", top, 0.8) in routed_widths(b)
    assert ("P1V_TRACE", top, 1.0) in routed_widths(sandbox)
    assert before == {k: [t.widths_mm for t in v] for k, v in sandbox.traces.items()}
    assert next(p.dk for p in b.stackup.plies if p.name == "Dielectric 2") == 3.0
    assert not sandbox.stackup_overrides


def test_results_go_stale_with_what_they_rest_on(sandbox):
    from dataclasses import replace
    from fysa.project_file import ProjectFile
    board, project = replace(sandbox), ProjectFile()
    res, base = compare_scenario(board, project, WhatIf("w", {"Dielectric 2": {"dk": 3.0}}))
    assert not res.is_stale(board, project)
    project.set_net_tag("P1V_TRACE", "aggressor")         # impedances don't depend on tags
    assert not res.is_stale(board, project)
    board.set_stackup_overrides({"Dielectric 2": {"thickness_mm": 0.05}})
    assert res.is_stale(board, project)
    again, _ = compare_scenario(board, project, WhatIf("w", {"Dielectric 2": {"dk": 3.0}}),
                                base=base)                 # not the old base
    assert again.rows[0].base_z0 != res.rows[0].base_z0


def test_stopping(sandbox):
    from fysa.project_file import ProjectFile

    def stop(_msg):
        raise Cancelled
    with pytest.raises(Cancelled):
        compare_scenario(sandbox, ProjectFile(), WhatIf("w"), progress=stop)


def _values(board, project, copper):
    """The analyses' own answers for *board*, as the tabs would show them."""
    got = solve_base(board, project, ANALYSES, copper=copper)
    return got, {a: {n: v for n, (v, _f) in got.metrics[a].items()} for a in ANALYSES}


def test_a_scenario_gives_what_the_changed_board_gives():
    """The scenario's coupling, noise and overshoot are those of a board
    drawn at the new width with the new prepreg: the analyses see one and
    the same thing either way."""
    from dataclasses import replace
    from fysa.viewer.copper import build_copper
    from tests.test_coupling import tagged
    from tests.test_sim_noise import _with_supply_pins, supplied_board
    drawn = _with_supply_pins(supplied_board())
    board, project = drawn.board(), tagged(["SCLK"], ["AIN"])
    copper = build_copper(board)
    prepreg = next(p for p in board.stackup.plies if p.kind != "copper").name
    s = WhatIf("wide", {prepreg: {"thickness_mm": 0.15}}, [WidthChange("Top", 0.15, 0.2)])
    res, base = compare_scenario(board, project, s, ANALYSES, copper=copper)

    drawn.tracks = [replace(t, width_mm=0.2) for t in drawn.tracks]
    drawn.stackup = (replace(drawn.stackup[0], dielectric_thickness_mm=0.15), *drawn.stackup[1:])
    _got, want = _values(drawn.board(), project, copper)
    _got, before = _values(board, project, copper)
    for a in ANALYSES:
        assert want[a], a
        assert {r.name: r.value for r in res.metrics[a]} == pytest.approx(want[a], rel=1e-6)
        assert {r.name: r.base for r in res.metrics[a]} == pytest.approx(before[a], rel=1e-6)
    # A higher and wider pair with less gap between its traces couples more.
    (pair,) = res.metrics["coupling"]
    assert pair.change is not None and pair.change > 0
    # The next scenario doesn't run the base design again.
    said: list[str] = []
    compare_scenario(board, project, WhatIf("next"), ANALYSES, copper=copper, base=base,
                     progress=said.append)
    assert not [m for m in said if m.startswith("Base design")]


def test_traces_that_would_touch_are_named():
    from tests.test_coupling import parallel_board, tagged
    board, project = parallel_board(0.1).board(), tagged(["SCLK"], ["AIN"])
    layer = board.stackup.copper[0].name
    res, _ = compare_scenario(board, project,
                              WhatIf("touch", width_changes=[WidthChange(layer, 0.2, 0.3)]),
                              ["coupling"])
    (row,) = res.metrics["coupling"]
    assert row.base and row.value is None and row.flag and "touch" in row.note
    assert "SCLK → AIN" in res.notes[0]


def test_net_change_is_weighted_by_length(sandbox):
    from dataclasses import replace
    res = run_whatif(sandbox, WhatIf("w", width_changes=[WidthChange("Top Layer", 1.0, 0.5)]))
    a = replace(res.rows[0], net="N", length_mm=30.0, base_z0=50.0, z0=55.0)
    b = replace(a, length_mm=10.0, z0=50.0)
    assert replace(res, rows=(a, b)).net_changes() == {"N": pytest.approx(7.5)}
