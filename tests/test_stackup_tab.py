# Adapted from FYTA (github.com/anarthrous-eda/FYTA) tests/test_stackup_tab.py at commit 12d6dd6,
# for FYSA's Dk and Df. AGPL-3.0-or-later; see NOTICE.
"""The Stackup tab, on a copy of the Sandbox (a symmetric nine-ply stack:
soldermask, four coppers, three dielectrics), off screen: values typed,
confirmed and put back, the key selecting a kind's plies or those that differ
from their mirror, an edit of one selected ply going to them all, and Auto
mirror."""
from __future__ import annotations

import os
import shutil
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.project_file import ProjectFile  # noqa: E402

from .conftest import SANDBOX, menu_entries  # noqa: E402


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    from PySide6.QtWidgets import QApplication

    from fysa.surface_format import install_default_surface_format
    install_default_surface_format()
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    d = tmp_path_factory.mktemp("sandbox")
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, d / f.name)
    w = FysaWindow()
    w.show()
    w.open_design(d / SANDBOX.name)
    assert w.wait_loaded(300000) and w.board is not None
    yield w
    w.close()
    app.processEvents()


@pytest.fixture
def said(window, monkeypatch):
    """What the tab reports, newest last."""
    out: list[str] = []
    monkeypatch.setattr(window.stackup_tab, "_notify", out.append)
    return out


@pytest.fixture
def tab(window, said):
    """The tab as the design gives it, and put back so afterwards."""
    st = window.stackup_tab
    st.fill()
    yield st
    st.mirror_btn.setChecked(False)
    st.table.select_rows(())
    st.reset_all()
    st.fill()


def _settle() -> None:
    """Let the refill an edit asks for happen."""
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()


def _rows(st, kind: str) -> set[int]:
    return {r for r, p in enumerate(st._plies) if p.kind == kind}


def _names(st) -> list[str]:
    return [p.name for p in st._plies]


def _type(st, row: int, col: int, text: str) -> None:
    from fysa.viewer.stackup_view import TYPED_ROLE
    st.table.item(row, col).setData(TYPED_ROLE, text)
    _settle()


def test_parse_value():
    from fysa.viewer.stackup_tab import parse_value
    assert parse_value("thickness_mm", "0.1") == pytest.approx(0.1)
    assert parse_value("thickness_mm", " 4 mil") == pytest.approx(0.1016)
    assert parse_value("thickness_mm", "35um") == pytest.approx(0.035)
    assert parse_value("thickness_mm", "1oz") == pytest.approx(0.0348)
    assert parse_value("dk", "4,2") == pytest.approx(4.2)
    assert parse_value("df", "0") == 0.0
    for key, text in (("thickness_mm", "0"), ("thickness_mm", "3 kg"), ("thickness_mm", "mil"),
                      ("dk", "0.9"), ("dk", "nan"), ("dk", "inf"), ("dk", "4mil"),
                      ("df", "-0.1"), ("df", "1"), ("df", "x")):
        with pytest.raises(ValueError, match=" is a"):
            parse_value(key, text)


def test_symmetry_mismatches(sandbox):
    from fysa.viewer.stackup_tab import symmetry_mismatches
    plies = list(sandbox.stackup.plies)
    n = len(plies)
    assert symmetry_mismatches(plies) == []
    plies[2] = replace(plies[2], dk=plies[2].dk * 1.05, df=None)
    plies[1] = replace(plies[1], thickness_mm=plies[1].thickness_mm * 1.005)   # within 1 %
    assert symmetry_mismatches(plies) == [(2, n - 3, ("dk", "df"))]
    plies[0] = replace(plies[0], kind="dielectric")
    assert symmetry_mismatches(plies)[0] == (0, n - 1, ("kind",))


def test_ply_delay():
    from fysa.viewer.stackup_tab import ply_delay
    assert ply_delay(1.0) == pytest.approx(3.33564, rel=1e-5)     # 1 / c
    assert ply_delay(4.0) == pytest.approx(2 * 3.33564, rel=1e-5)


def test_the_stack(tab):
    t = tab.table
    assert len(_rows(tab, "dielectric")) == 3 and len(_rows(tab, "copper")) == 4
    assert len(_rows(tab, "soldermask")) == 2 and t.rowCount() == 9
    assert "4" in tab.t_copper.value.text() and "2 planes" in tab.t_copper.value.text()
    assert "4.10 to 4.80" in tab.t_dk.value.text()
    assert "Symmetric" in tab.t_symmetry.value.text()
    notes = [t.item(r, tab.C_NOTES).text() for r in sorted(_rows(tab, "copper"))]
    assert "Plane GND" in notes[2] and "0.07112 mm to L2" in notes[0]
    assert not tab.reset_btn.isEnabled()


def test_edit_saved_marked_and_put_back(tab, window):
    from fysa.viewer.stackup_view import EDITED_ROLE
    d = min(_rows(tab, "dielectric"))
    name = _names(tab)[d]
    _type(tab, d, tab.C_DK, "3.9")
    _type(tab, d, tab.C_TH, "4mil")
    want = {name: {"dk": 3.9, "thickness_mm": pytest.approx(0.1016)}}
    assert window.project.stackup_overrides == want
    assert ProjectFile.load(window.design.with_suffix(".fysa")).stackup_overrides == want
    assert window.board.stackup.plies[d].dk == 3.9
    assert tab.table.item(d, tab.C_DK).data(EDITED_ROLE)
    assert "2 edited" in tab.reset_btn.text()
    tab._reset_cell(d, tab.C_DK)
    _settle()
    assert not tab.table.item(d, tab.C_DK).data(EDITED_ROLE)
    _type(tab, d, tab.C_TH, "")                         # cleared: the design's again
    assert not window.project.stackup_overrides and not tab.reset_btn.isEnabled()


def test_refused_value_changes_nothing(tab, window, said):
    d = min(_rows(tab, "dielectric"))
    before = tab.table.item(d, tab.C_DK).text()
    _type(tab, d, tab.C_DK, "0.5")
    assert said == ["Dk is a number of 1 or more."]
    assert not window.project.stackup_overrides
    assert tab.table.item(d, tab.C_DK).text() == before


def test_assumed_dk_confirmed_by_typing_it_again(tab, window, monkeypatch):
    """A Dk the design lacks is marked and counted; the editor's Enter on the
    same value confirms it, and an editor left untouched does not."""
    from PySide6.QtWidgets import QLineEdit

    from fysa.viewer.stackup_view import SUFFIX_ROLE
    x = window.board.extract
    d = min(_rows(tab, "dielectric"))
    plies = [replace(p, dk=None, df=None) if i == d else p for i, p in enumerate(x.stack_plies)]
    monkeypatch.setattr(window.board, "extract", replace(x, stack_plies=tuple(plies)))
    window.board.set_stackup_overrides({})
    tab.fill()
    t = tab.table
    cell = t.item(d, tab.C_DK)
    assert (cell.text(), cell.data(SUFFIX_ROLE)) == ("4.50", " assumed")
    assert t.item(d, tab.C_DF).data(SUFFIX_ROLE) == "not set"
    assert t.item(d, tab.C_NOTES).text() == "No Dk or Df in the design"
    assert "1" in tab.t_assumed.value.text() and tab.notes.isVisibleTo(tab)
    edit = QLineEdit("4.50")
    index = t.model().index(d, tab.C_DK)
    t.itemDelegate().setModelData(edit, t.model(), index)
    assert not window.project.stackup_overrides
    edit.setModified(True)
    t.itemDelegate().setModelData(edit, t.model(), index)
    _settle()
    assert window.project.stackup_overrides == {_names(tab)[d]: {"dk": 4.5}}
    assert not t.item(d, tab.C_DK).data(SUFFIX_ROLE)
    monkeypatch.undo()


def test_key_selects_a_kind(tab):
    """A click selects the kind's plies and draws the entry selected; again
    clears; Ctrl adds a kind or takes it out. The cross-section follows."""
    from fysa.viewer.stackup_view import ASYM_KEY
    t, key = tab.table, tab.key
    diel, cu = _rows(tab, "dielectric"), _rows(tab, "copper")
    assert ASYM_KEY not in key._available and "soldermask" in key._available
    key.picked.emit("dielectric", False)
    assert t.selected_rows() == diel and tab.section._selected == diel
    assert key._active == {"dielectric"}
    key.picked.emit("dielectric", False)
    assert t.selected_rows() == set() and not key._active
    key.picked.emit("dielectric", False)
    key.picked.emit("copper", True)
    assert t.selected_rows() == diel | cu and key._active == {"dielectric", "copper"}
    key.picked.emit("copper", True)
    assert t.selected_rows() == diel
    tab.section.plyToggled.emit(1)
    assert 1 in t.selected_rows()
    tab.section.plyClicked.emit(3)
    assert t.selected_rows() == {3}


def test_edit_on_several(tab, window, said):
    """One value typed goes to every selected ply, as one change; copper has
    no Dk and is said to be left out; the selection outlives the refill."""
    t, names = tab.table, _names(tab)
    diel, cu = _rows(tab, "dielectric"), _rows(tab, "copper")
    changes = []
    tab.edited.connect(changes.append)
    try:
        t.select_rows(diel | cu)
        _type(tab, min(diel), tab.C_DK, "3.7")
    finally:
        tab.edited.disconnect(changes.append)
    assert len(changes) == 1
    assert window.project.stackup_overrides == {names[r]: {"dk": 3.7} for r in diel}
    assert said == ["Dk set on 3 plies. Copper has no Dk: 4 plies left out."]
    assert t.selected_rows() == diel | cu
    tab._reset_cell(max(diel), tab.C_DK)
    _settle()
    assert not window.project.stackup_overrides
    assert said[-1].startswith("Dk put back on 3 plies.")


def test_asymmetry_marked_and_selected(tab):
    from fysa.viewer.stackup_view import ASYM_KEY, ASYM_ROLE
    d = min(_rows(tab, "dielectric"))
    m = tab.table.rowCount() - 1 - d
    _type(tab, d, tab.C_DF, "0.004")
    assert "1" in tab.t_symmetry.value.text() and "Df" in tab.t_symmetry.toolTip()
    assert tab.table.item(m, tab.C_DF).data(ASYM_ROLE)
    assert not tab.table.item(m, tab.C_DK).data(ASYM_ROLE)
    tab.key.picked.emit(ASYM_KEY, False)
    assert tab.table.selected_rows() == {d, m}


def test_auto_mirror(tab, window):
    """Kept with the project; a change goes to the mirror ply too, and so
    does a ↺; the middle ply has no mirror."""
    from fysa.viewer.stackup_tab import AUTO_MIRROR_KEY
    names, n = _names(tab), tab.table.rowCount()
    tab.mirror_btn.setChecked(True)
    saved = ProjectFile.load(window.design.with_suffix(".fysa"))
    assert saved.viewer_settings[AUTO_MIRROR_KEY] is True
    _type(tab, 1, tab.C_TH, "0.07")
    assert set(window.project.stackup_overrides) == {names[1], names[n - 2]}
    assert "Symmetric" in tab.t_symmetry.value.text()
    tab._reset_cell(n - 2, tab.C_TH)
    _settle()
    assert not window.project.stackup_overrides
    _type(tab, n // 2, tab.C_TH, "0.5")
    assert set(window.project.stackup_overrides) == {names[n // 2]}
    # The switch follows the project on a refill.
    window.project.viewer_settings.pop(AUTO_MIRROR_KEY)
    tab.fill()
    assert not tab.mirror_btn.isChecked()


def test_mirror_of_another_kind_left_alone(tab, window, said):
    n = tab.table.rowCount()
    tab.mirror_btn.setChecked(True)
    first, last = tab._plies[0], tab._plies[-1]
    tab._plies[-1] = replace(last, kind="copper")
    tab._set(0, "thickness_mm", 0.02)
    assert set(window.project.stackup_overrides) == {first.name}
    assert said == [f"{last.name}, the mirror of {first.name}, is copper, not soldermask: "
                    "left as it was."]
    assert n == 9


def test_csv_says_the_kind(tab):
    rows = [tab.export._cell_text[tab.C_PLY](tab.table.item(r, tab.C_PLY)) for r in range(2)]
    assert rows[0].endswith("(soldermask)") and rows[1].endswith("(copper)")


def test_50_ohm_widths(tab, window):
    """Filled in while the tab shows, for the layers that are not planes, and
    worked out again after an edit."""
    from fysa.solver2d.board_xsec import trace_impedance
    window.tabs.setCurrentWidget(tab)
    tab.fill()

    def widths():
        while tab._width_todo or tab.width_run.busy:
            assert tab.width_run.wait(120)
        return [tab.table.item(r, tab.C_WIDTH) for r in sorted(_rows(tab, "copper"))]
    top, l2, l3, bottom = widths()
    w = float(top.text())
    assert l2.text() == l3.text() == "" and bottom.text() == top.text()
    assert trace_impedance(window.board.stackup, 1, w).z0 == pytest.approx(50, abs=0.3)
    assert "microstrip" in top.toolTip() and "L2" in top.toolTip()
    assert not window.project.stackup_overrides              # filling is no edit
    d = min(_rows(tab, "dielectric"))
    _type(tab, d, tab.C_TH, "0.2")
    top, _l2, _l3, bottom = widths()
    assert float(top.text()) > 2 * w and float(bottom.text()) == pytest.approx(w, abs=0.001)


def _pick(st, row: int, name: str) -> None:
    """Choose an entry of the Material menu of *row*."""
    menu = st._build_material_menu(row)
    menu_entries(menu)[name].trigger()
    _settle()


def test_material_sets_dk_and_df(tab, window, said):
    """One change for the two values, on every dielectric selected; other
    kinds are left out; typing a value makes it Custom; the design's come back."""
    from fysa.materials import LIBRARY
    t, names, diel = tab.table, _names(tab), _rows(tab, "dielectric")
    d = min(diel)
    m = next(m for m in LIBRARY if "1080" in m.name)
    assert t.item(d, tab.C_MAT).text() == "From design"
    changes = []
    tab.edited.connect(changes.append)
    try:
        t.select_rows(range(t.rowCount()))
        _pick(tab, d, m.name)
    finally:
        tab.edited.disconnect(changes.append)
    assert len(changes) == 1
    assert window.project.stackup_overrides == {names[r]: {"dk": m.dk, "df": m.df} for r in diel}
    assert said == ["Material set on 3 plies. Copper has no Material: 4 plies left out. "
                    "Soldermask has no Material: 2 plies left out."]
    assert {t.item(r, tab.C_MAT).text() for r in diel} == {m.name}
    checked = [name for name, a in menu_entries(tab._build_material_menu(d)).items()
               if a.isChecked()]
    assert checked == [m.name]
    t.select_rows({d})
    _type(tab, d, tab.C_DK, "3.95")
    assert t.item(d, tab.C_MAT).text() == "Custom"
    t.select_rows(diel)
    _pick(tab, d, "From design")
    assert not window.project.stackup_overrides


def test_material_of_a_maker(tab):
    """From the submenus; the cell names every product with those values, and
    each of them is ticked."""
    d = min(_rows(tab, "dielectric"))
    _pick(tab, d, "EM-890K(A), 55 % resin")
    assert tab.table.item(d, tab.C_MAT).text() == "EMC EM-890K / EM-890K(A), 55 % resin"
    menu = tab._build_material_menu(d)
    assert [n for n, a in menu_entries(menu).items() if a.isChecked()] == [
        "EM-890K, 55 % resin", "EM-890K(A), 55 % resin"]


def test_material_keeps_a_typed_thickness(tab, window):
    d = min(_rows(tab, "dielectric"))
    _type(tab, d, tab.C_TH, "0.1")
    _pick(tab, d, "FR-4, general")
    _pick(tab, d, "From design")
    assert window.project.stackup_overrides == {_names(tab)[d]: {"thickness_mm": 0.1}}


def test_material_cell_opens_its_menu(tab, window, monkeypatch):
    """A click on a dielectric's cell, or the edit key; not on copper's."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    window.tabs.setCurrentWidget(tab)
    _settle()
    t, opened = tab.table, []
    monkeypatch.setattr(t.itemDelegate(), "_menu", opened.append)
    d, cu = min(_rows(tab, "dielectric")), min(_rows(tab, "copper"))
    for row in (d, cu):
        QTest.mouseClick(t.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         t.visualRect(t.model().index(row, tab.C_MAT)).center())
        QTest.qWait(20)
    assert opened == [d]
    t.setCurrentCell(d, tab.C_MAT)
    QTest.keyClick(t, Qt.Key.Key_F2)
    QTest.qWait(20)
    assert opened == [d, d]


def test_table_and_key_clicks(tab, window):
    """A plain click inside a selection of several keeps it, and one outside
    selects that row alone; each entry of the key is a button."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    window.tabs.setCurrentWidget(tab)
    _settle()
    t, left = tab.table, Qt.MouseButton.LeftButton
    none, ctrl = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier

    def click(row, mod):
        at = t.visualRect(t.model().index(row, tab.C_DEPTH)).center()
        QTest.mouseClick(t.viewport(), left, mod, at)
    t.select_rows({1, 3, 5}, 1)
    click(3, none)
    assert t.selected_rows() == {1, 3, 5} and t.currentRow() == 3
    click(3, ctrl)
    assert t.selected_rows() == {1, 5}
    click(2, none)
    assert t.selected_rows() == {2}
    where = {k: whole.center() for k, _n, _b, whole in tab.key._layout(tab.key.fontMetrics())}
    QTest.mouseClick(tab.key, left, none, where["soldermask"])
    assert t.selected_rows() == _rows(tab, "soldermask")
    tab.grab()                                          # paints


def test_reset_arrow_click(tab, window):
    """The ↺ drawn beside an edited value is what puts it back."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QStyleOptionViewItem
    window.tabs.setCurrentWidget(tab)
    d = min(_rows(tab, "dielectric"))
    _type(tab, d, tab.C_DK, "3.9")
    t, dele = tab.table, tab.table.itemDelegate()
    index = t.model().index(d, tab.C_DK)
    opt = QStyleOptionViewItem()
    t.initViewItemOption(opt)
    arrow = dele._value_parts(t.visualRect(index), index, QFontMetrics(opt.font),
                              QFontMetrics(dele._small(opt.font)))[1]
    assert arrow is not None and arrow.right() <= t.visualRect(index).right()
    QTest.mouseClick(t.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, arrow.center())
    _settle()
    assert not window.project.stackup_overrides


def test_dk_and_df_say_their_frequency(window):
    """The help icons are on the Dk and Df headings here and in the scenario
    editor's stackup."""
    for table in (window.stackup_tab.table, window.whatif_tab.stack):
        badges = table.horizontalHeader().badges
        assert [table.horizontalHeaderItem(c).text() for c in badges] == ["Dk", "Df"]
        assert all("1 GHz" in b._popup.text() for b in badges.values())
