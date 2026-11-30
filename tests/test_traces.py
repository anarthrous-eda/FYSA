"""Trace centre-lines: filtering, chaining, lengths, arcs."""
from __future__ import annotations

import math

import pytest

from tysa.traces import extract_traces

from .design_builder import DesignBuilder


def test_segments_chain_in_any_order_and_direction():
    b = DesignBuilder()
    # An L-shape plus a jog, given out of order and partly reversed.
    b.track("SIG", (10, 0), (10, 5), width=0.2)
    b.track("SIG", (0, 0), (10, 0), width=0.2)
    b.track("SIG", (12, 5), (10, 5), width=0.3)
    runs = extract_traces(b.project())[("SIG", 1)]
    assert len(runs) == 1
    run = runs[0]
    assert run.length_mm == pytest.approx(17.0)
    assert {(run.start.x, run.start.y), (run.end.x, run.end.y)} == {(0, 0), (12, 5)}
    assert set(run.widths_mm) == {0.2, 0.3}
    # Consecutive segments join head to tail.
    for s, t in zip(run.segments, run.segments[1:], strict=False):
        assert (s.b.x, s.b.y) == pytest.approx((t.a.x, t.a.y))


def test_branch_splits_runs():
    b = DesignBuilder()
    b.track("SIG", (0, 0), (5, 0)).track("SIG", (5, 0), (10, 0)).track("SIG", (5, 0), (5, 4))
    runs = extract_traces(b.project())[("SIG", 1)]
    assert sorted(round(r.length_mm, 6) for r in runs) == [4.0, 5.0, 5.0]


def test_closed_loop():
    b = DesignBuilder()
    for a, c in [((0, 0), (1, 0)), ((1, 0), (1, 1)), ((1, 1), (0, 1)), ((0, 1), (0, 0))]:
        b.track("LOOP", a, c)
    (run,) = extract_traces(b.project())[("LOOP", 1)]
    assert run.is_closed and run.length_mm == pytest.approx(4.0)


def test_arc_length_and_join():
    b = DesignBuilder()
    # Quarter circle r=2 about the origin from (2,0) to (0,2), then a line on.
    b.arc("SIG", (0, 0), 2.0, 0.0, 90.0)
    b.track("SIG", (0, 2), (-3, 2))
    (run,) = extract_traces(b.project())[("SIG", 1)]
    assert run.length_mm == pytest.approx(math.pi + 3.0)
    arc = next(s for s in run.segments if s.is_arc)
    pts = arc.points(step_deg=45.0)
    assert len(pts) == 3
    for p in pts:
        assert math.hypot(p.x, p.y) == pytest.approx(2.0)


def test_arc_sweep_wraps_through_zero():
    b = DesignBuilder()
    b.arc("SIG", (0, 0), 1.0, 270.0, 90.0)    # CCW 270 -> 90 is 180 degrees
    (run,) = extract_traces(b.project())[("SIG", 1)]
    assert run.length_mm == pytest.approx(math.pi)


def test_non_routing_copper_is_dropped():
    b = DesignBuilder()
    b.track("SIG", (0, 0), (1, 0))
    b.track("POUR", (0, 0), (1, 0), polygon=3)               # pour artwork / hatch
    b.track("POUR2", (0, 0), (1, 0), outline=True)
    b.track("PADSHAPE", (0, 0), (1, 0), component=0)
    b.track("KEEP", (0, 0), (1, 0), keepout=True)
    b.track("", (0, 0), (1, 0))                              # no net
    b.track("MECH", (0, 0), (1, 0), layer=72)                # not a copper layer
    assert set(extract_traces(b.project())) == {("SIG", 1)}


def test_sandbox_traces(sandbox):
    t = sandbox.traces
    (run,) = t[("P1V_TRACE", 1)]
    assert run.length_mm == pytest.approx(30.0)
    assert run.widths_mm == (1.0,)
    arc_runs = t[("P1V_ARC", 1)]
    assert sum(r.length_mm for r in arc_runs) == pytest.approx(53.15, abs=0.01)
    assert all(s.is_arc for r in arc_runs for s in r.segments)
    # Only Top Layer carries routing on this board.
    assert {lid for _, lid in t} == {1}
