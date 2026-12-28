"""3D solves with a real openEMS, against the stored fine-mesh runs of
tests/data/crosscheck/openems. Skipped where FYSA finds no openEMS; set
FYSA_OPENEMS to its program to run them (about a minute)."""
from __future__ import annotations

import threading

import numpy as np
import pytest

from fysa.sim.channel import export_sparams
from fysa.solver2d.board_xsec import trace_impedance
from fysa.solver3d.extract import footprint_model
from fysa.solver3d.install import find_solver, solver_version
from fysa.solver3d.openems import Cancelled
from fysa.solver3d.solve import solve_at
from fysa.solver3d.store import Store, find_targets, model_for
from scripts import crosscheck_3d as cc
from tests.solver3d_boards import PLAIN, board

EXE = find_solver()
pytestmark = pytest.mark.skipif(EXE is None, reason="openEMS is not installed (FYSA_OPENEMS)")


def test_the_program_says_its_version():
    assert solver_version(EXE)[0].isdigit()


@pytest.mark.parametrize(("name", "s11", "s21"), [
    ("via_through", 0.02, 0.025), ("via_stub", 0.04, 0.05), ("slot", 0.025, 0.025)])
def test_board_to_result_to_circuit_matches_the_fine_runs(name, s11, s21, tmp_path):
    """RMS error of the whole link (12 mm of trace) to 20 GHz."""
    b = board(name, tmp_path)
    t = find_targets(b, ["SIG"], PLAIN, losses=False)[0]
    r = solve_at(model_for(b, t, PLAIN), EXE)
    assert r.reciprocity < 0.03
    assert np.linalg.norm(r.s, 2, axis=(1, 2)).max() < 1.03
    Store.of(b).save(t, r)
    f, o11, o21, _info = cc.load_openems(name, "fine")
    k = f <= 20e9
    n = export_sparams(b, ["SIG"], [("J1", "1"), ("J2", "1")], None, freqs=f, settings=PLAIN,
                       z_ref=trace_impedance(b.stackup, 1, 0.4).z0)
    assert np.sqrt(np.mean(np.abs(n.s[k, 0, 0] - o11[k]) ** 2)) < s11
    assert np.sqrt(np.mean(np.abs(n.s[k, 1, 0] - o21[k]) ** 2)) < s21


def test_progress_keeps_moving_and_the_program_output_is_closed(tmp_path):
    """openEMS reports every few seconds; the bar must move between."""
    import gc
    import time
    import warnings
    b = board("via_through", tmp_path)
    m = model_for(b, find_targets(b, ["SIG"], PLAIN)[0], PLAIN)
    seen: list[tuple[float, float]] = []
    said: list[str] = []

    def tell(x: float, text: str) -> None:
        seen.append((time.monotonic(), x))
        said.append(text)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        solve_at(m, EXE, "quick", progress=tell)
        gc.collect()
    x = [v for _t, v in seen]
    assert x == sorted(x) and x[-1] == 1.0
    moved = [t for (t, v), (_t, w) in zip(seen[1:], seen, strict=False) if v > w]
    assert max(np.diff(moved)) < 1.5
    assert said[0].startswith("Setting up") and not said[-1].startswith("Setting up")


def test_a_solve_can_be_stopped(tmp_path):
    b = board("via_through", tmp_path)
    m = model_for(b, find_targets(b, ["SIG"], PLAIN)[0], PLAIN)
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    with pytest.raises(Cancelled):
        solve_at(m, EXE, "fine", cancel=stop)


@pytest.mark.parametrize("through_hole", [False, True])
def test_a_footprint_port_passes_the_signal_to_its_trace(through_hole):
    """At 1 GHz a pad is a plain joint: a port shorted by its own barrel
    would read near zero."""
    from tests.solver3d_boards import connector_board
    m = footprint_model(connector_board(through_hole), "J1", ["A"], losses=False)
    r = solve_at(m, EXE, "quick")
    i = int(np.argmin(np.abs(r.freqs_hz - 1e9)))
    assert len(m.ports) == 2 and abs(r.s[i, 1, 0]) > 0.98 and abs(r.s[i, 0, 0]) < 0.06
