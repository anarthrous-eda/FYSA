# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/window.py (_progress_dialog and
# _CloseIsCancel) at commit 9afbc5e, as functions of their own. AGPL-3.0-or-later; see NOTICE.
"""The pop-up FYPA and FYTA show while a design loads."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QProgressDialog, QPushButton, QWidget

from fysa.viewer.plain_text import plain


class _CloseIsCancel(QObject):
    """On a progress dialog: its title bar's close clicks its button instead
    of hiding it."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt's name
        if event.type() == QEvent.Type.Close:
            event.ignore()
            btn = obj.findChild(QPushButton)
            if btn is not None and btn.isEnabled():
                btn.click()
            return True
        return False


def progress_dialog(parent: QWidget, title: str, text: str, on_cancel,
                    button: str = "Cancel") -> QProgressDialog:
    """FYPA's progress dialog: application-modal, barber pole until the
    worker says how many stages, a *button* that calls *on_cancel*, 44 %
    wider than Qt's own size."""
    dlg = QProgressDialog(plain(text), button, 0, 0, parent)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
    # Qt's own cancel() hides the dialog and empties its bar, and the next
    # stage's setValue() shows it again: off, so the button only calls
    # *on_cancel* and the dialog stays as it was until we close it.
    dlg.canceled.disconnect(dlg.cancel)
    dlg.canceled.connect(on_cancel)
    dlg.installEventFilter(_CloseIsCancel(dlg))
    # Size for two lines (stage + "Currently:") before fixing the size, so the
    # second line is not clipped once it appears. The second line is blank:
    # the dialog paints during processEvents, and a copy of the text there
    # would show the message twice.
    dlg.setLabelText(plain(f"{text}\n "))
    dlg.show()
    QApplication.processEvents()
    size = dlg.sizeHint().expandedTo(dlg.size())
    dlg.setFixedSize(int(size.width() * 1.44), size.height())
    dlg.setLabelText(plain(text))
    return dlg
