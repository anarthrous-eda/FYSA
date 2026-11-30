"""What-If scenarios (Qt-free)."""
from __future__ import annotations

import pytest

from tysa.whatif import WhatIf, WidthChange, run_whatif, scenario_stackup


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
