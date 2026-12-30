"""The help icons beside Dk and Df in table headings, off screen: what they
say agrees with the loss model, where they sit, and that the help stays open
long enough for its link to be clicked."""
from __future__ import annotations

import inspect
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fysa.sim import loss  # noqa: E402


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def table(app):
    from PySide6.QtWidgets import QTableWidget

    from fysa.viewer.header_badge import add_dk_df_badges
    t = QTableWidget(1, 4)
    t.setHorizontalHeaderLabels(["Ply", "Dk", "Df", "Notes"])
    add_dk_df_badges(t, 1, 2)
    t.resize(600, 200)
    t.resizeColumnsToContents()
    t.show()
    app.processEvents()
    yield t
    t.close()


def test_help_agrees_with_the_loss_model():
    """1 GHz is where the model is fitted, and the changes from 1 to 10 GHz
    are those the help gives."""
    for fn in (loss.djordjevic_sarkar, loss.dielectric_admittance,
               loss.dielectric_conductance_ds):
        assert inspect.signature(fn).parameters["f_ref"].default == 1e9
    at_1, at_10 = loss.djordjevic_sarkar([1e9, 10e9], 4.2, 0.02)
    assert at_1.real == pytest.approx(4.2) and -at_1.imag / at_1.real == pytest.approx(0.02)
    assert 1 - at_10.real / at_1.real == pytest.approx(0.03, abs=0.003)
    assert -at_10.imag / at_10.real == pytest.approx(0.02, rel=0.03)


def test_badges_sit_beside_the_text(table):
    header = table.horizontalHeader()
    assert set(header.badges) == {1, 2}
    for col, badge in header.badges.items():
        left, width = header.sectionViewportPosition(col), header.sectionSize(col)
        text = header.fontMetrics().horizontalAdvance(table.horizontalHeaderItem(col).text())
        assert badge.isVisible()
        assert badge.x() >= left + (width + text) // 2
        assert badge.geometry().right() < left + width
    before = header.badges[2].x()
    header.resizeSection(0, header.sectionSize(0) + 50)
    assert header.badges[2].x() == before + 50


def test_help_stays_for_its_link(table, app, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtTest import QTest

    from fysa.viewer import header_badge
    opened = []
    monkeypatch.setattr(header_badge, "open_web_page", lambda _w, url: opened.append(url))
    badge = table.horizontalHeader().badges[1]
    badge._show_help()
    pop = badge._popup
    assert pop.isVisible() and header_badge.DK_DF_URL in pop.text()

    monkeypatch.setattr(pop, "underMouse", lambda: True, raising=False)
    app.sendEvent(badge, QEvent(QEvent.Type.Leave))
    QTest.qWait(badge.LINGER_MS + 150)
    assert pop.isVisible()                          # the cursor is on the help
    monkeypatch.setattr(pop, "underMouse", lambda: False, raising=False)
    app.sendEvent(pop, QEvent(QEvent.Type.Leave))
    QTest.qWait(badge.LINGER_MS + 150)
    assert not pop.isVisible()

    badge._show_help()
    pop.linkActivated.emit(header_badge.DK_DF_URL)
    assert opened == [header_badge.DK_DF_URL] and not pop.isVisible()
