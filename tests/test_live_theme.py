"""A theme switch reaches the windows that are open (fysa.viewer.live_theme),
and verdicts from before a setup change are grey."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QTableWidget

from fysa.viewer.fypa_copies.theme import _T, current_colour_scheme, current_theme_mode


@pytest.fixture
def qapp():
    from fysa.viewer.fypa_copies.theme import apply_app_theme
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    apply_app_theme(app, "dark", scheme="original")
    yield app
    apply_app_theme(app, "dark", scheme="original")


def _switch(app, mode, scheme="original"):
    from fysa.viewer.live_theme import switch_theme
    switch_theme(mode, scheme)
    for _ in range(3):
        app.processEvents()
    assert (current_theme_mode(), current_colour_scheme()) == (mode, scheme)


def test_every_window_follows_a_switch(qapp):
    from fysa.viewer.launcher import LauncherWindow
    from fysa.viewer.prelayout.window import PrelayoutWindow
    from fysa.viewer.window import FysaWindow
    wins = [FysaWindow(), PrelayoutWindow(), LauncherWindow()]
    main, whatif, launcher = wins
    try:
        dark = _T()["bg"]
        assert dark in main.sidebar.styleSheet()
        _switch(qapp, "light", "blue")
        light = _T()["bg"]
        assert light != dark
        assert light in main.sidebar.styleSheet()
        assert light in main.help_tab.browser.styleSheet()
        # The choice shows in each window's Settings, whichever made it.
        for combo in (main.theme_combo, whatif.settings_tab.theme, launcher.theme_combo):
            assert combo.currentData() == "light"
        for combo in (main.scheme_combo, whatif.settings_tab.scheme, launcher.scheme_combo):
            assert combo.currentData() == "blue"
    finally:
        for w in wins:
            w.close()


def test_choosing_a_theme_is_remembered(qapp):
    from fysa.viewer import prefs
    from fysa.viewer.launcher import LauncherWindow
    w = LauncherWindow()
    w.scheme_combo.setCurrentIndex(w.scheme_combo.findData("blue"))
    w.theme_combo.setCurrentIndex(w.theme_combo.findData("light"))
    qapp.processEvents()
    assert (prefs.load_theme_mode(), prefs.load_colour_scheme()) == ("light", "blue")
    _switch(qapp, "dark")
    w.close()


def test_cells_are_coloured_again_and_go_grey_when_stale(qapp):
    from fysa.viewer.item_colours import recolour, set_flagged, status_item
    from fysa.viewer.kpi import status_colour
    t = QTableWidget(1, 3)
    t.setItem(0, 0, status_item("FAIL"))
    t.setItem(0, 1, status_item("PASS"))
    t.setItem(0, 2, status_item("PASS", "2.0"))
    set_flagged(t.item(0, 1), True)
    _switch(qapp, "light")
    recolour(t)
    fg = [t.item(0, c).foreground().color().name() for c in range(3)]
    assert fg == [status_colour("FAIL"), _T()["warn_fg"], status_colour("PASS")]
    recolour(t, dimmed=True)
    assert {t.item(0, c).foreground().color().name() for c in range(3)} == {_T()["fg_dim"]}


def test_a_setup_change_greys_the_result_tabs(qapp):
    from fysa.viewer.window import FysaWindow
    w = FysaWindow()
    try:
        w.imp_tab.kpi.set_tiles([("3", "nets off target", "fail")])
        w._results_state = {w._tab_impedance: "", w._tab_noise: ""}
        w._mark_results_stale()
        assert w.imp_tab.stale and w.imp_tab.kpi._dimmed and w.noise_tab.stale
        w._results_state[w._tab_impedance] = ""
        w._refresh_tab_strip_state()
        assert not w.imp_tab.stale and not w.imp_tab.kpi._dimmed
    finally:
        w.close()
