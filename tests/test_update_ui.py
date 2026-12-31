# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_update_ui.py at commit b2ab0a4,
# with changes for FYSA's windows and background work. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) tests/test_update_ui.py
# at commit 3b5aaeb, for FYTA's windows, background work and Settings
# layout.
# AGPL-3.0-or-later; see NOTICE.
"""The update prompt, its choices, and what holds an update back."""
from __future__ import annotations

import sys
import time

import pytest

pytest.importorskip("PySide6")

from fysa import update_guard, updates  # noqa: E402

NEW = updates.Update("2.0.0", "1.0.0", False, 345_000_000, "Notes")
OLD = updates.Update("0.9.0", "1.0.0", True, 345_000_000, "Notes")


@pytest.fixture(scope="module")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _own_settings(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    before = QSettings.defaultFormat()
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path / "settings"))
    yield
    QSettings.setDefaultFormat(before)


@pytest.fixture(autouse=True)
def _without_the_test_runners_threads(monkeypatch):
    """Hide the thread through which pytest -n talks to each of its workers. It
    never ends and FYSA has none like it, so it would count as work."""
    def of_the_runner(frame):
        while frame is not None:
            if frame.f_globals.get("__name__", "").startswith("execnet."):
                return True
            frame = frame.f_back
        return False
    real = sys._current_frames
    monkeypatch.setattr(sys, "_current_frames", lambda: {
        ident: frame for ident, frame in real().items() if not of_the_runner(frame)})


class Window:
    """What the updater needs of a FYSA window."""

    def __init__(self, events, *, saves=True, closes=True):
        self.events, self.saves, self.closes = events, saves, closes
        self.project, self.shown = object(), True

    def _save_project(self):
        self.events.append(("save",))
        return self.saves

    def close(self):
        self.events.append(("close",))
        self.shown = not self.closes
        return self.closes


@pytest.fixture
def ui(qapp, monkeypatch, tmp_path):
    """update_ui in an installed FYSA with nothing else running. Everything
    that would show a dialog or leave the program records itself instead."""
    from fysa.viewer import launcher, update_ui
    events: list = []
    monkeypatch.setattr(updates, "is_installed", lambda: True)
    monkeypatch.setattr(updates, "install_root", lambda: tmp_path)
    monkeypatch.setattr(updates, "check", lambda channel: NEW)
    monkeypatch.setattr(updates, "apply_after_exit",
                        lambda channel, update: events.append(("apply", channel, update.version)))
    monkeypatch.setattr(update_guard, "other_processes", lambda root: [])
    monkeypatch.setattr(update_ui, "_own_work", lambda: "")
    monkeypatch.setattr(update_ui.UpdateSession, "_message",
                        lambda self, parent, text, **k: events.append(("message", text)))
    monkeypatch.setattr(update_ui, "_open_dialog", lambda: "")
    monkeypatch.setattr(update_ui, "_SETTLE_S", 0.2)
    windows: list = []
    monkeypatch.setattr(update_ui, "_main_windows",
                        lambda: [w for w in windows if w.shown])
    monkeypatch.setattr(update_ui.UpdateSession, "_reopen",
                        lambda self: update_ui._main_windows()
                        or events.append(("launcher",)))
    monkeypatch.setattr(launcher, "_launchers", [])
    monkeypatch.setattr(qapp, "exit", lambda code=0: events.append(("exit",)), raising=False)
    update_ui.events, update_ui.windows = events, windows
    yield update_ui
    del update_ui.events, update_ui.windows


@pytest.fixture
def session(ui):
    s = ui.UpdateSession()
    yield s
    s._timer.stop()


def _answer(ui, monkeypatch, choice):
    """Answer every prompt with *choice*; returns the updates offered."""
    offered: list[str] = []

    def run(prompt):
        offered.append(prompt.summary.text())
        prompt._choose(choice)

    monkeypatch.setattr(ui.UpdatePrompt, "exec", run)
    return offered


def _wait(qapp, done):
    end = time.monotonic() + 10
    while not done() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert done()


def _automatic(session, qapp):
    session._automatic_check()
    _wait(qapp, lambda: not session._tasks)


# --- the prompt ---------------------------------------------------------------

def test_prompt_shows_what_and_how_big(ui):
    channel = updates.CHANNELS["stable"]
    prompt = ui.UpdatePrompt(None, NEW, channel)
    assert "v2.0.0" in prompt.summary.text() and "v1.0.0" in prompt.summary.text()
    assert "345 MB" in prompt.size_label.text() and "Stable" in prompt.size_label.text()
    assert {b.text() for b in prompt.buttons.values()} == {
        "Update and restart", "Later", "Skip this version"}
    prompt.reject()                     # Esc or the window's X
    assert prompt.choice == ui.LATER


def test_update_prompt_preserves_emoji_headings(ui):
    notes = ("🚀 What's new in FYSA v2.0.0\n\n"
             "⚠️ Before you upgrade\n- Settings: Save a copy.\n\n"
             "✨ New features\n- Layout checks: Check board geometry.\n\n"
             "🔧 Improvements\n- Reports: Choose the output folder.\n\n"
             "🐛 Fixes\n- Imports: Keep layer names.\n\n"
             "📚 Examples and tutorials\n- Boards: Try the new example.")
    update = updates.Update("2.0.0", "1.0.0", False, 1, notes)
    prompt = ui.UpdatePrompt(None, update, updates.CHANNELS["stable"])
    assert prompt.notes.toPlainText() == notes


def test_release_notes_are_text_only(ui):
    evil = "<img src='file://server/x'><a href='http://x'>go</a>\n![i](file:///c:/x)"
    prompt = ui.UpdatePrompt(None, updates.Update("<b>2</b>", "1", False, 1, evil),
                             updates.CHANNELS["stable"])
    assert prompt.notes.toPlainText() == evil and prompt.notes.isReadOnly()
    assert prompt.summary.textFormat() == ui.Qt.TextFormat.PlainText
    long = ui.UpdatePrompt(None, updates.Update("2", "1", False, 1, "x" * 10**6),
                           updates.CHANNELS["stable"])
    assert len(long.notes.toPlainText()) < 20_010


def test_going_back_names_both_versions_and_defaults_to_keeping(ui):
    prompt = ui.UpdatePrompt(None, OLD, updates.CHANNELS["stable"])
    assert prompt.buttons[ui.UPDATE].text() == "Go back to v0.9.0"
    assert prompt.buttons[ui.LATER].text() == "Keep v1.0.0"
    assert prompt.buttons[ui.LATER].isDefault() and ui.SKIP not in prompt.buttons


# --- the automatic check ------------------------------------------------------

def test_later_is_asked_again_the_next_day(ui, session, qapp, monkeypatch):
    from fysa.viewer import prefs
    offered = _answer(ui, monkeypatch, ui.LATER)
    _automatic(session, qapp)
    _automatic(session, qapp)
    assert len(offered) == 1
    prefs.save_offered_update(NEW.version, time.time() - 25 * 3600)
    _automatic(session, qapp)
    assert len(offered) == 2
    prefs.save_offered_update(NEW.version, time.time() + 25 * 3600)
    _automatic(session, qapp)           # the clock was changed
    assert len(offered) == 3


def test_a_release_is_found_at_the_next_start(ui, session, qapp, monkeypatch):
    """Not a day after the last check: 2.0.1 came out two hours after 2.0.0."""
    offered = _answer(ui, monkeypatch, ui.LATER)
    monkeypatch.setattr(updates, "check", lambda channel: None)
    _automatic(session, qapp)
    assert offered == []
    monkeypatch.setattr(updates, "check", lambda channel: NEW)
    _automatic(session, qapp)
    assert len(offered) == 1
    newer = updates.Update("2.0.1", "1.0.0", False, 1, "")
    monkeypatch.setattr(updates, "check", lambda channel: newer)
    _automatic(session, qapp)
    assert len(offered) == 2


def test_a_waiting_prompt_is_dropped_once_offered_elsewhere(
        ui, session, qapp, monkeypatch):
    from fysa.viewer import prefs
    working = ["a run"]
    monkeypatch.setattr(ui, "_own_work", lambda: working[0])
    monkeypatch.setattr(ui, "_RETRY_PROMPT_MS", 10)
    session._timer.setInterval(5)
    offered = _answer(ui, monkeypatch, ui.LATER)
    session._prompt_when_idle(NEW, "stable")
    prefs.save_offered_update(NEW.version, time.time())     # another window
    working[0] = ""
    _wait(qapp, lambda: not session._tasks)
    assert offered == []


def test_automatic_check_can_be_switched_off(ui, session, qapp, monkeypatch):
    from fysa.viewer import prefs
    offered = _answer(ui, monkeypatch, ui.LATER)
    prefs.save_update_auto_check(False)
    _automatic(session, qapp)
    assert offered == []


def test_a_copy_that_is_not_installed_never_checks(ui, session, monkeypatch):
    monkeypatch.setattr(updates, "is_installed", lambda: False)
    monkeypatch.setattr(ui.QTimer, "singleShot",
                        lambda *a: pytest.fail("scheduled a check"))
    session.start_automatic()
    session.check_now(None)
    assert "doesn't update itself" in ui.events[-1][1]


def test_automatic_check_fails_quietly(ui, session, qapp, monkeypatch):
    def offline(channel):
        raise RuntimeError("no network")
    monkeypatch.setattr(updates, "check", offline)
    offered = _answer(ui, monkeypatch, ui.LATER)
    _automatic(session, qapp)
    assert offered == [] and ui.events == []


def test_automatic_check_never_offers_an_older_version(ui, session, qapp, monkeypatch):
    monkeypatch.setattr(updates, "check", lambda channel: OLD)
    offered = _answer(ui, monkeypatch, ui.UPDATE)
    _automatic(session, qapp)
    assert offered == [] and ui.events == []


def test_the_prompt_waits_for_a_running_solve(ui, session, qapp, monkeypatch):
    working = ["a run"]
    monkeypatch.setattr(ui, "_own_work", lambda: working[0])
    monkeypatch.setattr(ui, "_RETRY_PROMPT_MS", 10)
    session._timer.setInterval(5)
    offered = _answer(ui, monkeypatch, ui.LATER)
    session._prompt_when_idle(NEW, "stable")
    for _ in range(5):
        qapp.processEvents()
        time.sleep(0.02)
    assert offered == []
    working[0] = ""
    _wait(qapp, lambda: offered)


# --- skip, and the manual check -----------------------------------------------

def test_skip_hides_one_version_from_the_automatic_check_only(
        ui, session, qapp, monkeypatch):
    from fysa.viewer import prefs
    offered = _answer(ui, monkeypatch, ui.SKIP)
    _automatic(session, qapp)
    assert prefs.load_skipped_update() == "2.0.0"
    prefs.save_offered_update("", 0)
    _automatic(session, qapp)
    assert len(offered) == 1
    session.check_now(None)             # asked for: offered again
    _wait(qapp, lambda: len(offered) == 2)
    newer = updates.Update("2.0.1", "1.0.0", False, 1, "")
    monkeypatch.setattr(updates, "check", lambda channel: newer)
    prefs.save_offered_update("", 0)
    _automatic(session, qapp)
    assert len(offered) == 3 and ("apply", "stable", "2.0.0") not in ui.events


def test_manual_check_reports_up_to_date_and_errors(ui, session, qapp, monkeypatch):
    monkeypatch.setattr(updates, "check", lambda channel: None)
    session.check_now(None)
    _wait(qapp, lambda: ui.events)
    assert "up to date on the Stable channel" in ui.events[0][1]

    def offline(channel):
        raise RuntimeError("no network")
    monkeypatch.setattr(updates, "check", offline)
    session.check_now(None)
    _wait(qapp, lambda: len(ui.events) == 2)
    assert "couldn't check" in ui.events[1][1]


@pytest.mark.parametrize("error, says, blames_connection, link", [
    ("Network error: Http error: http status: 404", "aren't publicly available", False, False),
    ("Network error: Http error: http status: 403", "too many checks", False, True),
    ("Network error: Http error: http status: 502", "error 502", False, True),
    ("Network error: Http error: io: No connection could be made because the target "
     "machine actively refused it. (os error 10061)", "Check the internet", True, True)])
def test_a_failed_check_says_what_is_wrong(
        ui, session, qapp, monkeypatch, error, says, blames_connection, link):
    """Texts as Velopack words them."""
    shown = []
    monkeypatch.setattr(ui.UpdateSession, "_message",
                        lambda self, parent, text, **k: shown.append((text, k)))

    def fails(channel):
        raise RuntimeError(error)
    monkeypatch.setattr(updates, "check", fails)
    session.check_now(None)
    _wait(qapp, lambda: shown)
    text, options = shown[0]
    assert says in text and ("Check the internet" in text) == blames_connection
    assert options["link"] == link and options["detail"] == error


def test_the_check_uses_the_chosen_channel(ui, session, qapp, monkeypatch):
    from fysa.viewer import prefs
    asked = []
    monkeypatch.setattr(updates, "check", asked.append)
    prefs.save_update_channel("commit")
    session.check_now(None)
    _wait(qapp, lambda: ui.events)
    prefs.save_update_channel("nonsense")
    assert asked == ["commit"] and prefs.load_update_channel() == "stable"


# --- installing ---------------------------------------------------------------

@pytest.fixture
def downloads(ui, monkeypatch):
    made = []
    monkeypatch.setattr(ui.UpdateSession, "_download",
                        lambda self, parent, update, channel: made.append(update) or True)
    return made


def test_update_saves_and_closes_the_windows_then_hands_over(ui, session, downloads):
    ui.windows.append(Window(ui.events))
    assert session._install(None, NEW, "stable")
    assert ui.events == [("save",), ("close",), ("apply", "stable", "2.0.0"),
                         ("exit",)]


def test_nothing_is_downloaded_while_blocked(ui, session, downloads, monkeypatch):
    monkeypatch.setattr(ui.UpdateSession, "_clear", lambda self, parent: False)
    assert not session._install(None, NEW, "stable")
    assert downloads == [] and ui.events == []


@pytest.mark.parametrize("cleared", [[True, False], [True, True, False]])
def test_work_started_later_still_blocks(ui, session, downloads, monkeypatch, cleared):
    """After the download, and after saving."""
    monkeypatch.setattr(ui.UpdateSession, "_clear", lambda self, parent: cleared.pop(0))
    assert not session._install(None, NEW, "stable")
    assert ui.events == [] and cleared == []


def test_a_window_opened_at_the_last_moment_stops_the_hand_over(
        ui, session, downloads, monkeypatch):
    """FYSA stays open, with the launcher in place of the closed window."""
    reasons = ["", "", "", "Another FYSA window is running."]
    monkeypatch.setattr(ui, "blockers", lambda: reasons.pop(0))
    ui.windows.append(Window(ui.events))
    assert not session._install(None, NEW, "stable")
    assert [e[0] for e in ui.events] == ["save", "close", "launcher", "message"]


def test_an_updater_that_does_not_start_leaves_fysa_open(
        ui, session, downloads, monkeypatch):
    def broken(channel, update):
        raise OSError("no Update.exe")
    monkeypatch.setattr(updates, "apply_after_exit", broken)
    assert not session._install(None, NEW, "stable")
    assert [e[0] for e in ui.events] == ["launcher", "message"]


@pytest.mark.parametrize("window, steps", [
    ({"saves": False}, ["save", "message"]),
    ({"closes": False}, ["save", "close", "message"])])   # Cancel in Unsaved Changes
def test_a_window_can_stop_the_update(ui, session, downloads, window, steps):
    ui.windows.append(Window(ui.events, **window))
    assert not session._install(None, NEW, "stable")
    assert [e[0] for e in ui.events] == steps


def test_blockers_explain_themselves(ui, monkeypatch):
    assert ui.blockers() == ""
    one = update_guard.Process(5, 1, "FYSA.exe")
    monkeypatch.setattr(update_guard, "other_processes", lambda root: [one])
    assert "Another FYSA window or command is running" in ui.blockers()
    monkeypatch.setattr(update_guard, "other_processes", lambda root: [one, one])
    assert "2 other FYSA windows" in ui.blockers()

    def unknown(root):
        raise update_guard.ProcessesUnknown("no")
    monkeypatch.setattr(update_guard, "other_processes", unknown)
    assert "could not tell" in ui.blockers()

    def broken(root):
        raise ZeroDivisionError
    monkeypatch.setattr(update_guard, "other_processes", broken)
    assert "could not tell" in ui.blockers()
    monkeypatch.setattr(ui, "_open_dialog", lambda: "IBIS models")
    assert "IBIS models" in ui.blockers()
    monkeypatch.setattr(ui, "_own_work", lambda: "a report")
    assert "busy with a report" in ui.blockers()


def test_a_busy_window_is_named(monkeypatch):
    """From the moment the work is asked for, before its thread runs."""
    from types import SimpleNamespace

    from fysa.viewer import update_ui
    board = SimpleNamespace(_thread=None, open_design=print)
    whatif = SimpleNamespace(_thread=None)
    monkeypatch.setattr(update_ui, "_main_windows", lambda: [board, whatif])
    monkeypatch.setattr(update_ui.sys, "_current_frames", dict)
    assert update_ui._own_work() == ""
    whatif._thread = object()
    assert update_ui._own_work() == "a run"
    board._thread = object()
    assert update_ui._own_work() == "opening a design"


def test_the_names_read_from_a_window_exist(qapp):
    """A renamed attribute would otherwise read as nothing running."""
    from fysa.viewer.prelayout.window import PrelayoutWindow
    from fysa.viewer.window import FysaWindow
    board, whatif = FysaWindow(), PrelayoutWindow()
    for name in ("_thread", "project", "open_design", "_save_project"):
        assert hasattr(board, name), name
    assert hasattr(whatif, "_thread") and not hasattr(whatif, "open_design")
    assert not hasattr(whatif, "project")
    assert board._save_project() is True            # nothing open, nothing to lose
    board.close()
    whatif.close()


def test_a_failed_save_is_reported_to_the_updater(qapp, monkeypatch):
    from pathlib import Path

    from fysa.viewer import window as board_window

    def full(*a):
        raise OSError("disk full")

    w = board_window.FysaWindow()
    w.project, w.design = object(), Path("Board.PcbDoc")
    monkeypatch.setattr(board_window, "save_beside", full)
    assert w._save_project() is False
    w.project = None
    w.close()


def test_an_open_dialog_is_found(qapp):
    from PySide6.QtWidgets import QDialog

    from fysa.viewer.update_ui import _open_dialog
    dialog = QDialog()
    dialog.setWindowTitle("IBIS models")
    assert _open_dialog() != "IBIS models"
    dialog.show()
    assert _open_dialog() == "IBIS models"
    dialog.close()


def test_idle_and_harmless_threads_are_not_work(qapp):
    """Pool threads wait for the next job, and a look for changed files can be cut short."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from fysa.viewer.update_ui import _own_work
    _wait(qapp, lambda: not _own_work())
    stop = threading.Event()
    with ThreadPoolExecutor(2) as pool, ThreadPoolExecutor(
            1, thread_name_prefix="fysa-design-watch") as warmup:
        warmup.submit(stop.wait, 20)
        pool.submit(int).result(5)
        _wait(qapp, lambda: not _own_work())
        job = pool.submit(stop.wait, 20)
        try:
            _wait(qapp, _own_work)
        finally:
            stop.set()
        job.result(5)
        _wait(qapp, lambda: not _own_work())


@pytest.mark.parametrize("kind", ["QThread", "QThreadPool", "threading"])
def test_any_background_task_counts_as_work(qapp, kind):
    import gc
    import threading

    from PySide6.QtCore import QThread, QThreadPool

    from fysa.viewer.update_ui import _own_work
    running, stop = threading.Event(), threading.Event()

    def work():
        running.set()
        stop.wait(20)

    class Worker(QThread):
        def run(self):
            work()

    _wait(qapp, lambda: not _own_work())
    worker = None
    if kind == "QThread":
        worker = Worker()
        worker.start()
    elif kind == "QThreadPool":
        QThreadPool.globalInstance().start(work)
    else:
        threading.Thread(target=work, daemon=True).start()
    try:
        assert running.wait(10)
        gc.freeze()                     # as after every load and solve
        assert _own_work()
    finally:
        gc.unfreeze()
        stop.set()
        if worker is not None:
            assert worker.wait(5000)
    _wait(qapp, lambda: not _own_work())


def test_a_pool_that_is_kept_for_later_is_not_work(qapp):
    """The viewer keeps its worker process pools open while it runs."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    from fysa.viewer.update_ui import _own_work
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as pool:
        job = pool.submit(time.sleep, 1)
        assert _own_work()
        job.result(60)
        _wait(qapp, lambda: not _own_work())


def test_the_update_check_itself_is_not_work(qapp, monkeypatch):
    import threading

    from fysa.viewer import update_ui
    _wait(qapp, lambda: not update_ui._own_work())
    stop, running = threading.Event(), threading.Event()

    def slow_check(channel):
        running.set()
        stop.wait(20)

    monkeypatch.setattr(updates, "check", slow_check)
    check = update_ui.UpdateSession()
    check._check("stable", lambda *a: None)
    try:
        assert running.wait(10)
        assert not update_ui._own_work()
    finally:
        stop.set()
        check._timer.stop()


# --- the download dialog, and Settings ----------------------------------------

class FakeDownload:
    def __init__(self, messages):
        self.messages, self.closed = messages, False

    def poll(self):
        return [self.messages.pop(0)] if self.messages else []

    def close(self):
        self.closed = True


@pytest.mark.parametrize("messages, ok, says", [
    ([("progress", updates.Progress(9, 9)), ("progress", updates.Progress(1, 20)),
      ("done", None)], True, 0),
    ([("progress", updates.Progress(1, 20)), ("error", "disk full")], False, 1)])
def test_download_dialog(ui, session, monkeypatch, messages, ok, says):
    fake = FakeDownload(messages)
    monkeypatch.setattr(updates, "Download", lambda channel, update: fake)
    monkeypatch.setattr(ui, "_POLL_MS", 5)
    session._timer.setInterval(5)
    assert session._download(None, NEW, "stable") is ok
    assert fake.closed and len(ui.events) == says


@pytest.mark.parametrize("done, total, speed, text", [
    (0, 345_000_000, None, "0.0 MB of 345 MB"),
    (84_200_000, 345_000_000, 12_300_000,
     "84.2 MB of 345 MB, 12.3 MB/s, about 21 seconds left"),
    (84_200_000, 345_000_000, 850_000,
     "84.2 MB of 345 MB, 850 KB/s, about 5 minutes left"),
    (344_900_000, 345_000_000, 12_300_000,
     "344.9 MB of 345 MB, 12.3 MB/s, about 1 second left"),
    (84_200_000, 345_000_000, 0, "84.2 MB of 345 MB, 0 KB/s"),
    (200_000, 700_000, 100_000, "200 KB of 700 KB, 100 KB/s, about 5 seconds left")])
def test_download_text(ui, done, total, speed, text):
    assert ui._download_text(updates.Progress(done, total), speed) == text


def test_speed_is_the_recent_average(ui):
    speed = ui._Speed()
    assert speed.add(0.0, 0) is None and speed.add(0.5, 50) is None
    assert speed.add(1.0, 100) == 100
    for second in range(2, 11):
        rate = speed.add(second, 100 + 1000 * (second - 1))
    assert rate == 1000                 # the slow start is forgotten
    for second in range(11, 17):
        rate = speed.add(second, 9100)
    assert rate == 0                    # stalled
    assert speed.add(17, 5) is None     # started again


def test_download_window_shows_amount_then_preparing(ui, session, monkeypatch):
    from PySide6.QtWidgets import QApplication, QProgressDialog

    seen = []
    steps = [("progress", updates.Progress(100_000_000, 200_000_000)),
             ("progress", updates.Progress(200_000_000, 200_000_000)),
             ("done", None)]

    class Fake:
        def poll(self):
            window = next(w for w in QApplication.allWidgets()
                          if isinstance(w, QProgressDialog) and w.isVisible())
            seen.append((window.labelText(), window.maximum(), window.value()))
            return [steps.pop(0)] if steps else []

        def close(self):
            seen.append("closed")

    monkeypatch.setattr(updates, "Download", lambda channel, update: Fake())
    monkeypatch.setattr(ui, "_POLL_MS", 5)
    session._timer.setInterval(5)
    assert session._download(None, NEW, "stable") is True
    assert seen[1] == ("Downloading FYSA v2.0.0…\n100.0 MB of 200 MB", 100, 50)
    assert seen[2][:2] == ("Preparing FYSA v2.0.0…\n200 MB downloaded", 0)
    assert seen[-1] == "closed" and ui.events == []


def test_download_can_be_cancelled(ui, session, qapp, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    fake = FakeDownload([])
    monkeypatch.setattr(updates, "Download", lambda channel, update: fake)
    QTimer.singleShot(50, lambda: next(
        w for w in QApplication.allWidgets()
        if isinstance(w, QProgressDialog) and w.isVisible()).cancel())
    assert session._download(None, NEW, "stable") is False
    assert fake.closed and ui.events == []


@pytest.mark.parametrize("installed", [True, False])
def test_settings_controls(ui, monkeypatch, installed):
    from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QWidget

    from fysa.viewer import prefs
    monkeypatch.setattr(updates, "is_installed", lambda: installed)
    page = QWidget()
    ui.add_update_controls(QFormLayout(page), page)
    combo = page.findChild(QComboBox, "updateChannel")
    auto = page.findChild(QCheckBox, "updateAutoCheck")
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Stable", "Pre-release", "Latest commit"]
    assert combo.currentData() == "stable" and auto.isChecked()
    assert combo.isEnabled() is installed and auto.isEnabled() is installed
    # Explanations are in the tooltips, not on the form.
    assert [w.text() for w in page.findChildren(QLabel)] == ["Update channel"]
    assert ("doesn't update itself" in combo.toolTip()) is not installed
    assert ui.update_settings_status() == ("stable" if installed else "not installed")
    combo.setCurrentIndex(2)
    auto.setChecked(False)
    assert prefs.load_update_channel() == "commit"
    assert prefs.load_update_auto_check() is False
