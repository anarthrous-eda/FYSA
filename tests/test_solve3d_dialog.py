"""Simulate > Solve in 3D: the window, with the solver replaced by a
made-up result."""
from __future__ import annotations

import os
import shutil

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from fysa.solver3d import install  # noqa: E402
from fysa.solver3d.openems import Cancelled  # noqa: E402
from fysa.solver3d.solve import Result3D  # noqa: E402
from fysa.solver3d.store import Store, find_targets  # noqa: E402

from .conftest import REPO  # noqa: E402

DEMO = REPO / "ExampleDesigns" / "Demo_Board" / "Demo_Board.kicad_pcb"


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    folder = tmp_path_factory.mktemp("s3d")
    shutil.copy(DEMO, folder)
    win = FysaWindow()
    win.open_design(folder / DEMO.name)
    assert win.wait_loaded()
    app.processEvents()
    win.board.__dict__["_store3d"] = Store(tmp_path_factory.mktemp("kept"))
    yield win
    win.close()


@pytest.fixture
def dialog(window, tmp_path, monkeypatch):
    monkeypatch.setattr(install, "user_data_dir", lambda: tmp_path)
    exe = tmp_path / "openEMS"
    exe.write_text("x")
    monkeypatch.setenv(install.ENV, str(exe))
    net = next(n for n in sorted({k[0] for k in window.board.traces})
               if n and window.board.net_role(n) == "signal"
               and any(t.kind == "via" for t in find_targets(window.board, [n])))
    d = window.open_solve3d()
    d.set_nets([net])
    settle(d)
    yield d
    d.shutdown()


def settle(d) -> None:
    from PySide6.QtWidgets import QApplication
    for _ in range(6):
        for p in (d.look, d.work):
            assert p.runner.wait(60)
        QApplication.processEvents()


def made_up(m, _exe, quality="normal", *, check=False, progress=None, cancel=None, cpus=None):
    progress(0.5, "half way")
    f = np.linspace(0.125e9, m.f_max_hz, 240)
    n = len(m.ports)
    s = np.zeros((240, n, n), complex)
    for i in range(n - 1):
        s[:, i, i + 1] = s[:, i + 1, i] = 0.6 * np.exp(-2j * np.pi * f * 9e-12)
    return Result3D(f, s, tuple(p.name for p in m.ports), tuple(p.net for p in m.ports),
                    tuple(p.layer_id for p in m.ports), m.title, m.key(), 1000, 0.05, 1.0,
                    port_angles=(0.0,) * n, speed_mcells=77.0, quality=quality,
                    mesh_change=0.01 if check else None)


def test_the_menu_opens_it_and_a_via_is_previewed(window, dialog):
    assert window.solve3d_act.isEnabled() and not dialog.isModal()
    assert dialog.rows and dialog.table.item(0, 1).text() == "Not solved"
    m = dialog.shown.model
    assert m is not None and dialog.layer.count() == len(m.sheets)
    assert "ports, about" in dialog.estimate.text()
    assert dialog.solve_btn.isEnabled() and not dialog.stop_btn.isEnabled()
    dialog.preview.resize(300, 300)
    img = dialog.preview.grab().toImage()
    assert len({img.pixelColor(x, y).name() for x in range(0, 300, 3)
                for y in range(0, 300, 3)}) > 3


def test_solving_keeps_the_result_and_shows_both_models(window, dialog, monkeypatch):
    from fysa.viewer import solve3d_dialog
    monkeypatch.setattr(solve3d_dialog, "solve_at", made_up)
    changed = []
    dialog.resultsChanged.connect(lambda: changed.append(1))
    dialog.check.setChecked(True)
    dialog.solve()
    assert dialog.busy and dialog.stop_btn.isEnabled() and not dialog.solve_btn.isEnabled()
    settle(dialog)
    assert dialog.table.item(dialog.table.currentRow(), 1).text() == "Solved"
    assert changed and install.seen_speed() == 77.0
    assert "3D" in dialog.verdict.text() and "coarser mesh: 0.010" in dialog.verdict.text()
    assert {t.name for t in dialog.tdr_plot.traces} == {"3D", "Fast model"}
    assert dialog.export_btn.isEnabled()
    dialog._on_remove()
    settle(dialog)
    assert dialog.table.item(0, 1).text() == "Not solved"
    assert not dialog.export_btn.isEnabled()


def test_stop_and_failure_are_told(dialog, monkeypatch):
    from fysa.viewer import solve3d_dialog

    def waits(_m, _exe, _q, *, check, progress, cancel):
        assert cancel.wait(30)
        raise Cancelled("The 3D solve was stopped.")
    monkeypatch.setattr(solve3d_dialog, "solve_at", waits)
    dialog.solve()
    dialog.stop()
    settle(dialog)
    assert dialog.status.text() == "Stopped." and dialog.solve_btn.isEnabled()

    def fails(*_a, **_k):
        raise RuntimeError("openEMS stopped with code 3")
    monkeypatch.setattr(solve3d_dialog, "solve_at", fails)
    dialog.solve()
    settle(dialog)
    assert dialog.status.text() == "openEMS stopped with code 3"


def test_without_a_solver_it_says_so_and_does_not_solve(dialog, monkeypatch):
    monkeypatch.delenv(install.ENV)
    monkeypatch.setenv("PATH", "")
    dialog._show_solver()
    dialog._buttons()
    assert "not installed" in dialog.solver_label.text()
    assert not dialog.solve_btn.isEnabled()
