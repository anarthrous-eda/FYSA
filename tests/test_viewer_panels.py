"""The viewer: side panels, settings and the board view, headless."""
# ruff: noqa: F811  (the imported fixtures are also argument names)
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.project_file import TAG_AGGRESSOR, ProjectFile  # noqa: E402
from fysa.viewer.copper import build_copper  # noqa: E402

from .test_viewer import qapp, window  # noqa: E402, F401  (fixtures)


def test_layers_panel(window, tmp_path):
    lp = window.layers_panel
    lp._isolate(39)                                   # Shift+click L2
    assert window.canvas.visible_layers == {39}
    lp._isolate(39)                                   # again: invert
    assert window.canvas.visible_layers == {1, 40, 32}
    lp._on_all_eye(True)
    assert window.canvas.visible_layers == {1, 39, 40, 32}
    lp._on_all_transp(4)
    assert all(0 < a < 1 for a in window.canvas.layer_opacity.values())
    lp._on_all_fill(False)
    assert not any(window.canvas.layer_solid.values())
    lp._on_item_clicked(lp.items[40])
    assert window.canvas.active_layer == 40
    window._save_project()
    saved = ProjectFile.load(tmp_path / "Sandbox.fysa")
    assert saved.viewer_settings["physical_layers"]["active"] == 40


def test_features_panel(window):
    from fysa.viewer.features import BOTTOM, TOP
    fp = window.features_panel
    keys = {d.key[0] for d in window.canvas.feature_draws}
    assert {"vias", "pths", "board_outline"} <= keys      # FYPA's defaults
    assert "pads" not in keys
    fp.st["pads"]["both"]["vis"] = "all"
    fp.changed.emit()
    pads = [d for d in window.canvas.feature_draws if d.key[0] == "pads"]
    assert {d.key[1] for d in pads} == {TOP, BOTTOM}
    # Split: the two sides get their own state.
    fp._on_split("pads", True)
    fp.st["pads"][BOTTOM]["vis"] = None
    fp.changed.emit()
    assert {d.key[1] for d in window.canvas.feature_draws if d.key[0] == "pads"} == {TOP}
    # The signals eye draws only the selected signal's pads.
    fp.st["pads"][TOP]["vis"] = "signals"
    window.select("P1V_TRACE")
    (d,) = [d for d in window.canvas.feature_draws if d.key[0] == "pads"]
    mesh = window.features.meshes[d.key]
    assert d.items is not None and {mesh.nets[i] for i in d.items} == {"P1V_TRACE"}
    fp.st["designators"]["both"]["vis"] = "all"
    fp.changed.emit()
    assert len(window.canvas.text_draws) == 26


def test_coupling_tab_on_sandbox(window):
    tab = window.coupling_tab
    window.select("P1V_ARC")
    window.tag_selected(TAG_AGGRESSOR)
    tab.rise.setText("0.5")
    tab.run()
    assert tab.wait(600)
    res = tab.result
    assert res is not None and res.coupling.aggressors == ["P1V_ARC"]
    assert res.coupling.settings.rise_time_ns == 0.5
    assert tab.pairs.rowCount() == len(res.coupling.pairs)
    if res.coupling.pairs:
        tab.pairs.selectRow(0)
        assert window.coupling_pair is not None
        assert len(window.canvas.overlay_lines) > 0


def test_the_coupling_table_keeps_a_useful_order(window):
    from fysa.coupling import BROADSIDE, SAME, PairResult, ScanResult, ScanSettings, Stretch
    from fysa.scan import Phase1Result

    def pair(a, nxt):
        s = Stretch(a, "V", a, "V", SAME, 1, 1, 1.0, 0.1, 0.1, 0.1, nxt, 0.0,
                    (0, 0), (1, 0), (0, 0.2), (1, 0.2))
        return PairResult(a, "V", [s])
    sc = ScanResult([pair("A", 0.01), pair("B", 0.05), pair("C", 0.02)], ["A", "B", "C"],
                    ["V"], "tags", "tags", ScanSettings())
    window.coupling_tab._on_done(Phase1Result(sc, [], ["A"]))
    t = window.coupling_tab.pairs
    assert [t.item(r, 0).text() for r in range(3)] == ["B", "C", "A"]     # worst first
    assert BROADSIDE   # imported for completeness of the scan kinds


def test_recent_list_prefs_and_panel(qapp, tmp_path):
    """FYPA's recent list: newest first, de-duplicated, a Type chip per row,
    the panel refreshing when the list changes."""
    from fysa.viewer import prefs
    from fysa.viewer.launcher import LauncherWindow
    prefs.clear_recent_projects()
    a, b = tmp_path / "a.PrjPcb", tmp_path / "b.kicad_pcb"
    a.write_text("")
    b.write_text("")
    prefs.add_recent_design(str(a))
    prefs.add_recent_design(str(b))
    prefs.add_recent_design(str(a))
    assert prefs.load_recent_designs() == [str(a), str(b)]
    lw = LauncherWindow()
    panel = lw._recent_panel
    assert [e["path"] for e in panel.entries()] == [str(a), str(b)]
    from PySide6.QtWidgets import QLabel
    chips = [panel._table.cellWidget(r, 0).findChild(QLabel) for r in range(2)]
    assert [c.text() for c in chips] == ["Altium", "KiCad"]
    prefs.remove_recent_project_entry({"path": str(b)})
    assert [e["path"] for e in panel.entries()] == [str(a)]     # listener refresh
    prefs.clear_recent_projects()
    assert panel.entries() == []
    lw.close()


def test_launcher_tab_bar_is_neutral(qapp):
    """Only setup tabs get the blue bar (FYPA's scheme); the launcher's is neutral."""
    from fysa.viewer.fypa_copies.theme import _T
    from fysa.viewer.launcher import LauncherWindow
    lw = LauncherWindow()
    assert _T()["tab_bar_neutral"] in lw.tabs.styleSheet()
    assert _T()["accent"] not in lw.tabs.styleSheet()
    lw.close()


def test_sidebar_collapses(window):
    """The Board sidebar collapses and expands like FYPA's (B / the toggle)."""
    window.show()
    assert window.sidebar.isVisible()
    window._toggle_sidebar()
    assert not window.sidebar.isVisible()
    window._toggle_sidebar()
    assert window.sidebar.isVisible()


def test_simulation_tabs(qapp, tmp_path):
    """The Simulation setup tab and the Noise, SI and Channels result tabs on
    a synthetic board with a clock beside an amplifier output."""
    from fysa.viewer.window import FysaWindow

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board
    board = _with_supply_pins(supplied_board()).board()
    w = FysaWindow()
    w.show()
    project = tagged(["SCLK"], ["AIN"])
    w.show_loaded(tmp_path / "synthetic.PrjPcb", board, project, build_copper(board))
    # Setup: a victim pattern through the Signals page, a setting through the form.
    w.sim_setup.vic_patterns.setText("AIN*")
    w.sim_setup._on_rules_changed()
    assert w.project.signal_rules["victim_patterns"] == ["AIN*"]
    assert "victim signal" in w.sim_setup.rules_count.text()
    clock = w.sim_setup.setting_widgets["clock_hz"]
    clock.setText("25")
    w.sim_setup._on_settings_changed()
    assert w.project.sim_settings == {"clock_hz": 25e6}
    rough = w.sim_setup.setting_widgets["roughness_um"]
    assert rough.text() == "1"
    rough.setText("1.5")
    w.sim_setup._on_settings_changed()
    assert w.project.sim_settings == {"clock_hz": 25e6, "roughness_um": 1.5}
    assert rough.text() == "1.5"
    # A part's edge rate (ns in the table, seconds in the project).
    w.sim_setup.part_edit.setText("U1")
    w.sim_setup._add_part()
    w.sim_setup.parts.item(0, 6).setText("2")
    assert w.project.models["parts"]["U1"]["rise_s"] == pytest.approx(2e-9)
    w.sim_setup.parts.item(0, 6).setText("")
    assert "rise_s" not in w.project.models["parts"]["U1"]
    # A PDN export from FYPA: its port map fills the ports table.
    from .test_pdn import port_model_export
    ts = port_model_export(tmp_path)
    w.sim_setup.add_pdn_files([str(ts)])
    files = w.sim_setup.pdn_files
    assert files.rowCount() == 1 and files.item(0, 1).text() == "3V3"
    ports = w.sim_setup.pdn_ports
    assert [ports.item(i, 1).text() for i in range(ports.rowCount())] == ["U1", "U5"]
    assert [ports.item(i, 3).text() for i in range(ports.rowCount())] == ["IC die", "PCB plane"]
    assert "Die C 200 nF" in ports.item(0, 4).text()
    assert "Joint" in w.sim_setup.pdn_status.text()
    assert w.project.models["pdn"]["files"][0]["touchstone"] == str(ts)
    ports.item(0, 2).setText("rail:3V3")
    assert w.project.models["pdn"]["files"][0]["ports"] == {"U1_probe": "rail:3V3"}
    ports.item(0, 2).setText("")
    # Noise.
    w.noise_tab.run()
    assert w.noise_tab.wait(600), w.noise_tab.status.text()
    t = w.noise_tab.victims.table
    assert t.rowCount() == 1 and t.item(0, 0).text() == "AIN"
    assert w.noise_tab.budget.table.rowCount() >= 2      # crosstalk and supply
    assert w.noise_tab.wave_plot.split.isChecked()
    assert len(w.noise_tab.wave_plot.figure.axes) == 2
    spectrum = w.noise_tab.spec_plot
    spectrum.jump(0, 0, True)
    victim = w.noise_tab.result[1].victims[0]
    assert spectrum.current.y == pytest.approx(2e6 * max(victim.spec_v[1:]))
    assert spectrum.current.x > 0
    assert w.coupling_pair is not None
    assert w._results_state.get(w._tab_noise) == ""
    w.noise_tab.w_spacing.setText("3")
    w.noise_tab.run_whatif()
    assert w.noise_tab.wait(600)
    assert w.noise_tab.whatif_result is not None
    assert len(w.noise_tab.whatif_plot.traces) == 2
    assert w.noise_tab.whatif_result.peak_rx_v < w.noise_tab.result[1].victims[0].peak_rx_v
    # SI on the aggressor.
    w.si_tab.run()
    assert w.si_tab.wait(600), w.si_tab.status.text()
    assert w.si_tab.nets.table.rowCount() == 1
    assert w.si_tab.wave_plot.traces and w.si_tab.eye_plot.grids
    # Channels: no pairs, one single-ended net.
    w.channel_tab.singles.setText("SCLK")
    w.channel_tab.run()
    assert w.channel_tab.wait(600), w.channel_tab.status.text()
    assert w.channel_tab.chans.table.rowCount() == 1
    assert w.channel_tab.eye_plot.grids
    sp = w.channel_tab.sp_plot
    assert [tr.name for tr in sp.traces] == ["S21", "S11"]
    sp.jump(0, 1, False)
    assert sp.current.y == min(sp.traces[1].y)
    # A setup change marks the results out of date.
    w.sim_setup._reset_settings()
    assert w._results_state.get(w._tab_noise) == "stale"
    w.close()


def test_settings_pages(window):
    """The Settings tab and the Simulation tab's Settings are pages behind a
    list, as in FYTA and FYPA, and each row says how its page is set."""
    from fysa.sim.settings import settings_fields
    from fysa.viewer.page_list import STATUS_ROLE
    w = window

    def status(tab, key: str) -> str:
        return tab.pages.item(tab.page_keys().index(key)).data(STATUS_ROLE)

    def page(tab, key: str):
        return tab.stack.widget(tab.page_keys().index(key))

    tab = w.settings_tab
    assert tab.page_keys() == ["appearance", "xnets", "variant", "share", "updates"]
    for key, widgets in (("appearance", [w.theme_combo, w.scheme_combo, w.captions_box,
                                         *w.look_combos.values(), *w.colour_btns.values()]),
                         ("xnets", [w.max_r_edit, w.min_c_edit]),
                         ("variant", [w.variant_combo]),
                         ("updates", [w.update_channel_combo])):
        assert all(page(tab, key).isAncestorOf(x) for x in widgets)
    assert status(tab, "appearance") in ("dark", "light")
    assert status(tab, "xnets") == "defaults"
    assert status(tab, "variant") == "design default"
    was = (w.max_r_edit.text(), w.min_c_edit.text())
    w.max_r_edit.setText("10k")
    w._on_apply_rules()
    assert status(tab, "xnets") == "edited"
    w.max_r_edit.setText(was[0])
    w._on_apply_rules()
    assert status(tab, "xnets") == "defaults"

    # A page per group of simulation settings, with every setting on its group's.
    sim = w.sim_setup
    tab = sim.setting_pages
    for name, meta, _default in settings_fields():
        assert page(tab, meta["group"]).isAncestorOf(sim.setting_widgets[name])
    # The pages whose values a pin or part can replace say so, and link there.
    from fysa.viewer.sim_setup_tab import SETTINGS_NOTES, SettingsNote
    for key, text in SETTINGS_NOTES.items():
        note = page(tab, key).findChild(SettingsNote)
        for title in ("Drivers and receivers", "Parts and power"):
            assert f"<a href='{title}'>" in text and f"href='{title}'>" in note.text()
            note.linkActivated.emit(title)
            assert sim.pages.tabText(sim.pages.currentIndex()) == title
    tab.show_page("Losses")
    assert tab.stack.currentWidget() is page(tab, "Losses")
    assert status(tab, "Losses") == status(tab, "Timing") == "defaults"
    sim.setting_widgets["roughness_um"].setText("1.5")
    sim.setting_widgets["losses"].setChecked(False)
    assert w.project.sim_settings == {"losses": False, "roughness_um": 1.5}
    assert status(tab, "Losses") == "2 changed" and status(tab, "Timing") == "defaults"
    sim._reset_settings()
    assert w.project.sim_settings == {} and status(tab, "Losses") == "defaults"


def test_viewer_features(qapp, tmp_path):
    """FYPA's viewer features: toasts instead of a status bar, the readout
    strip, multi-select, the design-changed chip and the Help tab."""
    import time

    from fysa.viewer.design_watch import changed_design_files, design_source_files, snapshot
    from fysa.viewer.fypa_copies.toast import ToastBar
    from fysa.viewer.window import FysaWindow

    from .test_coupling import tagged
    from .test_sim_noise import _with_supply_pins, supplied_board
    board = _with_supply_pins(supplied_board()).board()
    design = tmp_path / "synthetic.kicad_pcb"
    design.write_text("(kicad_pcb)", encoding="utf-8")
    (tmp_path / "synthetic.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
    w = FysaWindow()
    w.show()
    w.show_loaded(design, board, tagged([], []), build_copper(board))
    # Toasts.
    bar = w.statusBar()
    assert isinstance(bar, ToastBar)
    bar.showMessage("hello", 0)
    assert bar.currentMessage() == "hello"
    assert w.pos_label.parent() is not None and "Hover" in w.pos_label.text()
    # Multi-select: Ctrl+click toggles; the tag buttons apply to all.
    names = [x.name for x in w.xnets.xnets][:3]
    w.select(names[0])
    w.toggle_in_selection(names[1])
    w.toggle_in_selection(names[2])
    assert w.selection_names() == names
    assert "3 signals selected" in w.sel_label.text()
    w.toggle_in_selection(names[2])
    assert w.selection_names() == names[:2]
    w.tag_selected(TAG_AGGRESSOR)
    assert all(w.tags.of(n) == TAG_AGGRESSOR for n in names[:2])
    w.nets_table.selectAll()
    assert len(w.selection_names()) == w.nets_table.rowCount()
    w.clear_selection()
    assert w.selection_names() == []
    # Design files: the KiCad board, project and schematics.
    files = {p.name for p in design_source_files(design)}
    assert {"synthetic.kicad_pcb", "synthetic.kicad_sch", "synthetic.kicad_pro"} <= files
    base = snapshot(design)
    assert changed_design_files(base, design) == []
    time.sleep(0.05)
    (tmp_path / "synthetic.kicad_sch").write_text("(kicad_sch (changed))", encoding="utf-8")
    assert changed_design_files(base, design) == ["synthetic.kicad_sch"]
    # The chip appears once a check finds the change (the window recorded the load).
    w.design_watch.check()
    end = time.monotonic() + 5
    while not w.design_watch.changed and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert w.design_watch.changed == ("synthetic.kicad_sch",)
    chip = w.design_watch.chip
    assert chip is not None and chip.isVisible() and "synthetic.kicad_sch" in chip.toolTip()
    # Help: collapsible sections, Expand all.
    from PySide6.QtCore import QUrl
    w.help_tab._on_anchor(QUrl("toggle:*"))
    text = w.help_tab.browser.toPlainText()
    assert "Ctrl+click" in text and "DESIGN CHANGED" in text and "--pdn FILE" in text
    w.help_tab._on_anchor(QUrl("toggle:-"))
    assert "Getting started" in w.help_tab.browser.toPlainText()
    assert w.help_tab.expanded == set()
    w.close()


def test_import_settings_preview_and_live_apply(window, tmp_path):
    """Import Settings: the preview lists only what differs, an unticked row is
    kept, and the window shows the imported colours at once."""
    import json

    from PySide6.QtCore import Qt

    from fysa.viewer import prefs
    from fysa.viewer import settings_file as sf
    from fysa.viewer.settings_file_dialog import ImportSettingsDialog
    w = window
    w.select("P1V_TRACE")
    w.tag_selected(TAG_AGGRESSOR)
    before = (prefs.load_tag_colour(TAG_AGGRESSOR), prefs.load_table_export_plain_numbers())
    f = sf.export_settings(tmp_path / "team")
    assert f.suffix == ".json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["settings"]["colours"]["aggressor"] = "#00aa55"
    doc["settings"]["table_export"]["plain_numbers"] = not before[1]
    f.write_text(json.dumps(doc), encoding="utf-8")
    dlg = ImportSettingsDialog(sf.read_settings_file(f), w)
    assert dlg.table.rowCount() == 2
    names = [dlg.table.item(r, dlg.C_NAME).text() for r in range(2)]
    keep = names.index("Table export: plain numbers")
    dlg.table.item(keep, dlg.C_TICK).setCheckState(Qt.CheckState.Unchecked)
    assert len(dlg.chosen()) == 1
    sf.apply_changes(dlg.chosen())
    w.apply_saved_prefs()
    try:
        assert w.colour_btns[TAG_AGGRESSOR].text() == "#00aa55"
        assert any("P1V_TRACE" in nets and colour == "#00aa55"
                   for nets, colour in w.canvas.highlights)
        assert prefs.load_table_export_plain_numbers() is before[1]   # unticked: kept
    finally:
        prefs.save_tag_colour(TAG_AGGRESSOR, before[0])
        w.apply_saved_prefs()


def test_board_turns_over_and_the_outer_layer_follows(window):
    from PySide6.QtCore import Qt
    c, order = window.canvas, window.canvas.layer_order
    bottom, top = order[0], order[-1]
    cube = window.view_cube
    assert not cube.isVisibleTo(c) and cube.flip.isVisibleTo(c)
    assert window.layers_panel.active == top
    window.turn_act.trigger()
    assert c.from_bottom and cube.flip.isChecked()
    assert c.active_layer == window.layers_panel.active == bottom
    assert window._pick_layers()[0] == bottom
    # In 3D the view cube shows, and its house goes back above the board.
    window.view3d_act.setChecked(True)
    assert cube.isVisibleTo(c) and c.from_bottom
    cube.activate("home")
    c.stop_animation()
    c.set_view_angles(0.0, 89.0, animate=False)
    assert not cube.flip.isChecked() and c.active_layer == top
    # An inner layer stays selected.
    window.layers_panel.set_active(order[1])
    window._on_active_layer(order[1])
    cube.flip.click()
    assert c.from_bottom and c.active_layer == order[1]
    assert cube.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_scale_bar_setting_is_kept(window):
    from fysa.viewer import prefs
    assert window.canvas.scale_bar_layout() is not None
    window.scale_bar_act.setChecked(False)
    assert window.canvas.scale_bar_layout() is None
    assert prefs.load_show_scale_bar() is False
    prefs.save_show_scale_bar(True)
    window.apply_saved_prefs()
    assert window.canvas.show_scale_bar


def test_messages_stack_above_the_view_cube(window):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    window.tabs.setCurrentWidget(window.board_page)
    window.view3d_act.setChecked(True)
    window.statusBar().showMessage("Saved", 5000)
    QTest.qWait(20)
    card = window._toast_bar._status
    cube = window.view_cube
    assert card.isVisible() and cube.isVisible()
    top = cube.mapTo(window, QPoint(0, 0)).y()
    assert card.y() + card.height() <= top
    window.view3d_act.setChecked(False)
    assert card.y() + card.height() > top
