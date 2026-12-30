"""Reports > Generate Report…: the settings dialog and the background build."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QWidget,
)

from fysa.report import ReportSettings, build_report, write_report
from fysa.viewer.plain_text import plain

log = logging.getLogger(__name__)

#: The pages of :data:`fysa.report.model.PAGES`: what the box says, and the tab.
PAGES = {"usb": "USB links: loss, skew, impedance and eye", "lvds": "LVDS links: skew to the clock "
         "and termination", "mipi": "MIPI links: skew and highest rate",
         "spi": "SPI buses: highest clock and ringing", "sd": "SD and eMMC buses: timing at each "
         "speed mode"}
NAMES = {"usb": "USB", "lvds": "LVDS", "mipi": "MIPI", "spi": "SPI", "sd": "SD/eMMC"}


class ReportDialog(QDialog):
    def __init__(self, settings: ReportSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Generate Report")
        f = QFormLayout(self)
        self.target = QLineEdit("" if settings.z0_target is None else f"{settings.z0_target:g}")
        self.target.setPlaceholderText("blank: list impedances without checking")
        self.tol = QLineEdit(f"{settings.z0_tol_pct:g}")
        self.scope = QComboBox()
        self.scope.addItems(["All routed signals", "Tagged signals only"])
        self.scope.setCurrentIndex(1 if settings.scope == "tagged" else 0)
        self.detail = QComboBox()
        self.detail.addItems(["Every trace", "Failing traces only"])
        self.detail.setCurrentIndex(1 if settings.detail == "failing" else 0)
        self.whatifs = QCheckBox("Include scenarios")
        self.whatifs.setChecked(settings.include_whatifs)
        self.noise = QCheckBox("Include crosstalk and supply noise (Noise tab)")
        self.noise.setChecked(settings.include_noise)
        self.si = QCheckBox("Include reflections, timing and via stubs (Signal Integrity tab)")
        self.si.setChecked(settings.include_si)
        self.channels = QCheckBox("Include every differential pair and channel (Interfaces tab)")
        self.channels.setChecked(settings.include_channels)
        self.i2c = QCheckBox("Include I2C buses: margins, clock limit and pull-ups"
                             " (Interfaces tab)")
        self.i2c.setChecked(settings.include_i2c)
        self.ddr = QCheckBox("Include DDR memory timing (Interfaces tab)")
        self.ddr.setChecked(settings.include_ddr)
        self.pcie = QCheckBox("Include PCIe links: loss, skew and highest generation"
                              " (Interfaces tab)")
        self.pcie.setChecked(settings.include_pcie)
        self.board_check = QCheckBox("Include the board check, its geometry rules on the layout")
        self.board_check.setChecked(settings.include_board_check)
        #: Settings name -> its box, for the pages that share a section builder.
        self.pages = {k: QCheckBox(f"Include {text} (Interfaces tab)") for k, text in PAGES.items()}
        for k, cb in self.pages.items():
            cb.setChecked(getattr(settings, f"include_{k}"))
        for cb in (self.noise, self.si, self.channels, self.i2c, self.ddr, self.pcie,
                   *self.pages.values(), self.board_check):
            cb.setToolTip("Uses the tab's results when it has been run; otherwise the "
                          "report runs it (this can take a while).")
        self.author = QLineEdit(settings.author)
        self.revision = QLineEdit(settings.revision)
        f.addRow("Target impedance (Ω)", self.target)
        f.addRow("Tolerance (%)", self.tol)
        f.addRow("Impedance rows for", self.scope)
        f.addRow("List", self.detail)
        f.addRow("", self.whatifs)
        f.addRow("", self.noise)
        f.addRow("", self.si)
        f.addRow("", self.channels)
        f.addRow("", self.i2c)
        f.addRow("", self.ddr)
        f.addRow("", self.pcie)
        f.addRow("", self.board_check)
        for cb in self.pages.values():
            f.addRow("", cb)
        f.addRow("Prepared by", self.author)
        f.addRow("Revision", self.revision)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.settings = settings

    def _accept(self) -> None:
        try:
            target = float(self.target.text()) if self.target.text().strip() else None
            tol = float(self.tol.text())
            if (target is not None and target <= 0) or tol <= 0:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Generate Report",
                                "Target and tolerance must be positive numbers.")
            return
        self.settings = ReportSettings(
            z0_target=target, z0_tol_pct=tol,
            scope="tagged" if self.scope.currentIndex() == 1 else "signals",
            detail="failing" if self.detail.currentIndex() == 1 else "all",
            include_whatifs=self.whatifs.isChecked(),
            include_noise=self.noise.isChecked(), include_si=self.si.isChecked(),
            include_channels=self.channels.isChecked(),
            include_i2c=self.i2c.isChecked(), include_ddr=self.ddr.isChecked(),
            include_pcie=self.pcie.isChecked(),
            include_board_check=self.board_check.isChecked(),
            **{f"include_{k}": cb.isChecked() for k, cb in self.pages.items()},
            author=self.author.text().strip(), revision=self.revision.text().strip())
        self.accept()


class _Worker(QObject):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, board, project, settings, rows, whatif_results, path,
                 phase1=None, sims: dict | None = None) -> None:
        super().__init__()
        self.args = (board, project, settings, rows, whatif_results, path, phase1)
        self.sims = sims or {}

    def run(self) -> None:
        board, project, settings, rows, wres, path, phase1 = self.args
        try:
            report = build_report(board, project, settings, rows=rows,
                                  whatif_results=wres, phase1=phase1,
                                  progress=self.progress.emit, **self.sims)
            self.done.emit((report, write_report(report, path)))
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Report failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


class _Receiver(QObject):
    """Lives in the GUI thread and receives the worker's signals there.
    (A lambda slot would run in the worker's thread and touch widgets from
    it, which Qt does not allow.)"""

    def __init__(self, window, open_after: bool) -> None:
        super().__init__(window)
        self.window = window
        self.open_after = open_after

    def progress(self, msg: str) -> None:
        self.window.statusBar().showMessage(msg)

    def done(self, res) -> None:
        report, written = res
        sev, head, _ = report.verdict()
        self.window.statusBar().showMessage(f"Report written: {head}", 8000)
        log.info("Report %s: %s (%s)", written[0], head, sev)
        self.window.last_report = written[0]
        if self.open_after:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(written[0])))

    def failed(self, msg: str) -> None:
        QMessageBox.warning(self.window, "Generate Report", plain(msg))


def generate_report(window, path: str | None = None, settings: ReportSettings | None = None,
                    open_after: bool = True) -> QThread | None:
    """Ask for settings and a file (unless given), then build in a worker.
    Returns the worker thread (tests wait on it)."""
    if window.board is None or window.project is None:
        return None
    if settings is None:
        dlg = ReportDialog(ReportSettings.from_dict(window.project.report_settings), window)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        settings = dlg.settings
    window.project.report_settings = settings.to_dict()
    window._save_project()
    if path is None:
        start = str(window.design.with_name(window.design.stem + "-SI-report.html"))
        path, _ = QFileDialog.getSaveFileName(window, "Save Report", start,
                                              "HTML report (*.html);;PDF report (*.pdf)")
        if not path:
            return None
    rows = window.imp_tab.rows or None
    thread = QThread(window)
    # Reuse what the tabs have already computed (impedances, What-Ifs, the
    # coupling scan); the report computes whatever is missing.
    sims: dict = {}
    if settings.include_noise and (noise := window.current_result(window.noise_tab)):
        _p1, sims["noise"], sims["supply"] = noise
    if settings.include_si and (si := window.current_result(window.si_tab)):
        sims["si"] = si
    if settings.include_channels and (channels := window.current_result(window.channel_tab)):
        sims["channels"] = channels
    if settings.include_board_check and (check := window.current_result(window.check_tab)):
        sims["board_check"] = check
    pages = window.interfaces_tab.pages
    for name, key, want in (("I2C", "i2c", settings.include_i2c),
                            ("DDR", "ddr", settings.include_ddr),
                            ("PCIe", "pcie", settings.include_pcie)):
        if want and (res := window.current_result(pages[name])):
            sims[key] = res
    sims["interfaces"] = {
        k: res for k in PAGES if getattr(settings, f"include_{k}")
        and (res := window.current_result(pages[NAMES[k]]))}
    worker = _Worker(window.board, window.project, settings, rows,
                     window.whatif_tab.current_results(), Path(path),
                     window.current_result(window.coupling_tab), sims)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    receiver = _Receiver(window, open_after)
    worker.progress.connect(receiver.progress)
    worker.done.connect(receiver.done)
    worker.failed.connect(receiver.failed)
    worker.done.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    window._report_worker = (worker, receiver)
    thread.start()
    return thread
