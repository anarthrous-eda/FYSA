"""The demo board, the setups examples ship with, and the Run button."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from fysa.project_file import (  # noqa: E402
    example_setup_for,
    load_beside,
    project_path_for,
    save_beside,
)
from fysa.sim.si import run_si  # noqa: E402
from fysa.viewer.kpi import bad_tone, good_tone  # noqa: E402
from fysa.viewer.run_button import RunButton, RunQueue, Step  # noqa: E402
from fysa.xnets import build_extended_nets  # noqa: E402

from .design_builder import DesignBuilder  # noqa: E402
from .test_coupling import four_layer_stackup  # noqa: E402
from .test_results_views import qapp  # noqa: E402, F401

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "ExampleDesigns" / "Demo_Board"
FR4 = ROOT / "ExampleDesigns" / "Validation_FR4_Microstrip"


def wait_until(done, seconds: float = 120.0) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "timed out"
        # Not QTest.qWait: it keeps the analysis thread from running.
        QApplication.processEvents()
        time.sleep(0.01)


@pytest.fixture
def demo(tmp_path, qapp):  # noqa: F811
    from fysa.viewer.window import FysaWindow
    folder = tmp_path / "Demo_Board"
    shutil.copytree(DEMO, folder, ignore=shutil.ignore_patterns("Demo_Board.fysa"))
    w = FysaWindow()
    w.show()
    w.open_design(folder / "Demo_Board.kicad_pcb")
    assert w.wait_loaded(120000)
    yield w
    w.close()


def test_generator_writes_the_committed_board(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "make_example_board", ROOT / "tools" / "make_example_board.py")
    tool = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, tool)     # its dataclasses look there
    spec.loader.exec_module(tool)
    tool.OUT = tmp_path / "Demo_Board"
    tool.main()
    written = {p.relative_to(tool.OUT) for p in tool.OUT.rglob("*") if p.is_file()}
    assert len(written) > 5
    for rel in written:
        assert (tool.OUT / rel).read_text(encoding="utf-8") == \
            (DEMO / rel).read_text(encoding="utf-8"), rel


def test_example_setup_is_read_and_never_written(tmp_path):
    board = tmp_path / "FR4_Microstrip.kicad_pcb"
    for name in (board.name, "FR4_Microstrip.example.fysa"):
        shutil.copy(FR4 / name, tmp_path / name)
    shipped = example_setup_for(board).read_bytes()
    project = load_beside(board)
    assert project.targets["fallback_ohm"] == 50.0
    project.net_tags["L50_1"] = "aggressor"
    save_beside(project, board)
    assert example_setup_for(board).read_bytes() == shipped
    assert project_path_for(board).is_file()
    assert load_beside(board).net_tags == {"L50_1": "aggressor"}


def test_run_gives_every_tab_results(demo):
    from fysa.readiness import find_gaps
    w = demo
    assert not [g.title for g in find_gaps(w.board, w.project, w.xnets) if g.priority != "low"]
    assert w.run_btn.isEnabled() and not w.run_btn.up_to_date
    fitted, selected = [], w.selected
    w.canvas.fit = lambda *a: fitted.append(a)
    QTest.mouseClick(w.run_btn, Qt.MouseButton.LeftButton)
    assert not w.run_btn.isEnabled()
    wait_until(lambda: not w._run_queue.running)

    # The board stays where it was: only a row the user picks moves it.
    assert fitted == [] and w.selected == selected and w.coupling_pair is None
    w.coupling_tab.pairPicked.emit("SPI_SCK", "AIN")
    assert len(fitted) == 1

    assert w._nothing_to_check() == []
    assert w.run_btn.isEnabled() and w.run_btn.up_to_date
    verdicts = w.net_verdicts()
    assert verdicts["SPI_MOSI"] == "WARN" and verdicts["SPI_SCK"] == "PASS"
    assert verdicts["AIN"] == "WARN"
    # 0.1 mm of the pair is alone at each end, 13 % over 100 ohm.
    assert verdicts["LINK_P"] == "WARN"

    # Up to date: a click does nothing, a Ctrl+click runs them all again.
    asked = []
    w._run_queue.start = asked.append
    QTest.mouseClick(w.run_btn, Qt.MouseButton.LeftButton)
    assert asked == []
    QTest.mouseClick(w.run_btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier)
    assert [s.name for s in asked[0]] == [
        "Impedance", "Coupling", "Board check", "Noise", "Signal Integrity", "Interfaces"]

    # Only what is out of date is run by a plain click.
    w._results_state[w._tab_si] = "stale"
    w._refresh_tab_strip_state()
    assert not w.run_btn.up_to_date
    QTest.mouseClick(w.run_btn, Qt.MouseButton.LeftButton)
    assert [s.name for s in asked[1]] == ["Signal Integrity"]


def test_ground_plane_selection_preserves_tag_colours(demo):
    c = demo.canvas
    tags = c.highlights.copy()
    assert tags and c.dim_others
    # A clear patch of the board with only the two inner planes under the cursor.
    pos = QPointF(*c.world_to_screen(110.0, -140.0)).toPoint()
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=pos)
    assert demo.selected_net == "GND" and demo.selected is None
    assert c.highlights == tags and c.dim_others
    assert c.selected_nets == {"GND"}
    demo.clear_selection()
    assert not c.selected_nets and c.highlights == tags

    # Selecting two tagged signals outlines both sides of the series resistor too.
    demo.select_many(["SPI_SCK", "SPI_MOSI"])
    assert c.selected_nets == {"SPI_SCK", "SPI_SCK_R", "SPI_MOSI"}
    assert c.highlights == tags


def test_key_names_what_is_on_the_board_and_hides_it(demo):
    from fysa.viewer import board_key as bk
    w = demo
    c = w.canvas

    def labels():
        return [r.label for r in c.key_rows()]

    def click(label):
        box = next(b for b, r in bk.key_rects(c.key_rows(), c.width(), c.key_top)
                   if r.label == label)
        QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=box.center().toPoint())

    assert labels() == ["Driver", "Receiver", "Aggressor", "Victim"]
    w.show_violations([(140.0, -127.0)])
    assert labels()[-1] == "Board check finding"

    # Receivers are solid, as drivers are: one triangle each.
    tris = c._marker_triangles()
    assert len(tris["receiver"]) == 3 * sum(m.role == "receiver" for m in c.markers) > 0

    clicked, picked = [], w.selected
    c.clicked.connect(lambda *a: clicked.append(a))
    click("Receiver")
    assert not len(c._marker_triangles()["receiver"]) and len(c._marker_triangles()["driver"])
    assert "Receiver" in labels(), "a hidden row stays, to be shown again"
    click("Board check finding")
    assert not len(c._overlay_tris()[1])
    before = len(c.highlights)
    click("Victim")
    assert len(c.highlights) == before - 1
    for label in ("Victim", "Board check finding", "Receiver"):
        click(label)
    assert not c.hidden_keys and len(c.highlights) == before
    assert clicked == [] and w.selected == picked, "a click on the key is not one on the board"

    # The buttons keep clear of the key; too narrow for both, it goes below them.
    size = c.size()
    for width in (1100, 420):
        c.resize(width, 500)
        w.canvas_controls.place()
        row = w.canvas_controls if not w.canvas_controls.isHidden() else w.canvas_controls.more
        key = bk.key_rects(c.key_rows(), c.width(), c.key_top)[0][0]
        assert row.geometry().right() < key.left() or row.geometry().bottom() < key.top()
    c.resize(size)
    w.set_colour_mode("verdict")
    assert "Aggressor" not in labels(), "the tags are not drawn over a result"


def test_run_needs_a_board(qapp):  # noqa: F811
    from fysa.viewer.window import FysaWindow
    w = FysaWindow()
    assert not w.run_btn.isEnabled()
    w.run_analyses()
    assert not w._run_queue.running
    w.close()


def test_queue_runs_in_turn_and_stops_when_cancelled(qapp):  # noqa: F811
    parent, log, busy = QObject(), [], set()

    def step(name):
        def start():
            assert not busy, "two at once"
            busy.add(name)
            log.append(name)
            QTimer.singleShot(60, parent, lambda: busy.discard(name))
        return Step(name, start, lambda: name in busy)

    queue, ended = RunQueue(parent), []
    queue.finished.connect(lambda: ended.append(True))
    queue.start([step("a"), step("b"), Step("nothing to do", lambda: None, lambda: False)])
    wait_until(lambda: ended, 10)
    assert log == ["a", "b"] and not queue.running

    queue.start([step("c"), step("d")])
    queue.cancel()
    QTest.qWait(200)
    assert log[2:] == ["c"] and len(ended) == 1


def test_grey_run_button_ignores_a_plain_click(qapp):  # noqa: F811
    b, asked = RunButton(), []
    b.setEnabled(True)
    b.runRequested.connect(asked.append)
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    b.set_up_to_date(True)
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    QTest.mouseClick(b, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier)
    assert asked == [False, True]


def test_tiles_have_no_tick_when_nothing_was_checked():
    assert good_tone(0) == "" and good_tone(3) == "pass"
    assert bad_tone(0, 0) == "" and bad_tone(0, 4) == "pass"
    assert bad_tone(2, 4) == "warn" and bad_tone(2, 4, "fail") == "fail"


def test_delay_passes_through_a_series_resistor():
    from fysa.project_file import PinRole, ProjectFile
    b = DesignBuilder(stackup=four_layer_stackup())
    b.part("U1", "MCU", {"1": "A", "2": "B"}, at=(0, 0))
    b.part("U2", "DEVICE", {"1": "A2", "2": "B"}, at=(60, 0))
    b.part("R1", "33R", {"1": "A", "2": "A2"}, at=(10, 5))
    b.track("A", (0, 0), (10, 5), width=0.15)
    b.track("A2", (11, 5), (60, 0), width=0.15)
    b.track("B", (1, 0), (61, 0), width=0.15)
    board = b.board()
    project = ProjectFile(net_tags={"A": "aggressor", "B": "aggressor"},
                          pin_roles=[PinRole("U1", "1", "driver"), PinRole("U1", "2", "driver")])
    result = run_si(board, project, build_extended_nets(board), ["A", "B"])
    delays = {n.net: n.delay_s for n in result.nets}
    assert delays["A"] == pytest.approx(delays["B"], rel=0.05)
