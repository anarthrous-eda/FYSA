# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_tab_strip_caption.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""A group caption cut short by its bracket gives the whole caption on hover."""
import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_cut_short_caption_has_full_text_tooltip(qapp):
    from fysa.viewer.fypa_copies.tab_strip import _GroupCaption

    cap = _GroupCaption("RESULTS (CORRELATIONS)", "ok")
    cap.resize(400, cap.height())
    cap.show()  # a hidden widget gets no resize events
    assert cap.toolTip() == ""  # shown in full: nothing to add
    cap.set_caption("RESULTS (CORRELATIONS) - OUT OF DATE", "warn")
    cap.resize(120, cap.height())
    assert cap._shown_text().endswith("…")
    assert cap.toolTip() == "RESULTS (CORRELATIONS) - OUT OF DATE"
    cap.resize(600, cap.height())
    assert cap.toolTip() == ""
    cap.deleteLater()
