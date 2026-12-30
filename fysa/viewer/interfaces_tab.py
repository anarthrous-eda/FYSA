"""The Interfaces tab: a page for each interface FYSA holds to its own
standard, with the checks and advice that suit it.

A page (:class:`fysa.viewer.interface_page.InterfacePage`) says how many of its
interface the board has, going by the net names. A page whose
interface is not on the board is hidden until *Show interfaces not found* is
ticked. **Check interfaces** (and the window's Run button) runs the pages on
show one after another; each also has its own button.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fysa.viewer.board_colours import worst_status
from fysa.viewer.clocked_bus_tab import SdTab, SpiTab
from fysa.viewer.ddr_tab import DdrTab
from fysa.viewer.i2c_tab import I2cTab
from fysa.viewer.interface_page import InterfacePage
from fysa.viewer.pair_link_tab import LvdsTab, MipiTab, UsbTab
from fysa.viewer.pairs_tab import AllPairsTab
from fysa.viewer.pcie_tab import PcieTab
from fysa.viewer.plain_text import plain
from fysa.viewer.run_button import RunQueue, Step

log = logging.getLogger(__name__)

ALL_PAIRS = "All pairs"
#: ``(name, page class)`` in the order shown and run. All pairs is last: it
#: shows the verdicts of the others.
PAGES: tuple[tuple[str, Callable[..., InterfacePage]], ...] = (
    ("I2C", I2cTab), ("SPI", SpiTab), ("SD/eMMC", SdTab), ("DDR", DdrTab), ("PCIe", PcieTab),
    ("USB", UsbTab), ("LVDS", LvdsTab), ("MIPI", MipiTab), (ALL_PAIRS, AllPairsTab))


class InterfacesTab(QWidget):
    netPicked = Signal(str)
    #: A page changed its section of the project.
    setupChanged = Signal()
    #: A page has a new result, or a check of every page has ended.
    computed = Signal()

    def __init__(self, window, notify, file_stem, start_dir, parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self.found: dict[str, int] = {}
        #: A check ended on a board with none of the interfaces.
        self._nothing = False
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.run_btn = QPushButton("Check interfaces")
        self.run_btn.setToolTip("Check every interface found on the board")
        self.run_btn.clicked.connect(self.run)
        top.addWidget(self.run_btn)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        top.addWidget(self.status, 1)
        self.show_all = QCheckBox("Show interfaces not found")
        self.show_all.setToolTip("Show the page of an interface FYSA did not recognise from "
                                 "the net names")
        self.show_all.toggled.connect(self._show_pages)
        top.addWidget(self.show_all)
        lay.addLayout(top)
        self.views = QTabWidget()
        lay.addWidget(self.views, 1)
        self.pages: dict[str, InterfacePage] = {}
        for name, cls in PAGES:
            page = cls(window, notify, file_stem, start_dir)
            page.netPicked.connect(self.netPicked)
            page.setupChanged.connect(self._on_setup)
            page.computed.connect(lambda p=page: self._on_page(p))
            self.pages[name] = page
            self.views.addTab(page, name)
        self._queue = RunQueue(self)
        self._queue.finished.connect(self._on_ended)
        self._show_pages()

    # --- what the board has -----------------------------------------------------------

    def refresh_found(self) -> None:
        """Look for each interface again: another board, or its setup changed."""
        self.found = {}
        for name, page in self.pages.items():
            try:
                self.found[name] = page.found()
            except Exception:  # noqa: BLE001 - an odd board must still open
                log.exception("Could not look for %s", name)
                self.found[name] = 0
        self._show_pages()

    def _show_pages(self) -> None:
        for i, (name, page) in enumerate(self.pages.items()):
            n = self.found.get(name, 0)
            self.views.setTabText(i, f"{name} ({n})" if n else name)
            self.views.setTabVisible(i, bool(n) or self.show_all.isChecked()
                                     or page.result is not None)
        named = [name for name, p in self.pages.items() if p.named]
        absent = [name for name in named if not self.found.get(name)]
        if self.main.board is None:
            self.status.setText("")
        elif len(absent) == len(named):
            self.status.setText(plain(f"No {_either(named)} found by net name on this "
                                      "board."))
        else:
            self.status.setText(plain(f"Not found by net name: {', '.join(absent)}."
                                      if absent else ""))

    def _present(self) -> list[InterfacePage]:
        return [p for name, p in self.pages.items() if self.found.get(name)]

    # --- running ----------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._queue.running or any(p.runner.busy for p in self.pages.values())

    def run(self) -> None:
        if self.main.board is None or self._queue.running:
            return
        steps = [Step(name, p.run, lambda p=p: p.runner.busy)
                 for name, p in self.pages.items() if self.found.get(name)]
        if not steps:
            self._on_ended()
            return
        self.run_btn.setEnabled(False)
        self._queue.start(steps)

    def _on_ended(self) -> None:
        self.run_btn.setEnabled(True)
        self._nothing = not self._present()
        self.computed.emit()

    def show_page(self, name: str) -> None:
        """Bring up a page, whether or not the board has its interface."""
        page = self.pages[name]
        if not self.found.get(name) and page.result is None:
            self.show_all.setChecked(True)
        self.views.setCurrentWidget(page)

    def _on_page(self, page: InterfacePage) -> None:
        page.set_stale(False)
        pairs = self.pages[ALL_PAIRS]
        if isinstance(pairs, AllPairsTab) and page is not pairs:
            pairs.set_own({name: p.statuses() for name, p in self.pages.items()
                           if p is not pairs and p.result is not None})
        self._show_pages()
        self.computed.emit()

    def _on_setup(self) -> None:
        self.setupChanged.emit()
        self.refresh_found()

    # --- results ----------------------------------------------------------------------

    def state(self) -> str | None:
        """As the window keeps it for a tab: ``None`` with a check still to
        run, ``"stale"`` with a result from before a setup change, else ""."""
        shown = [p for p in self.pages.values() if p.result is not None]
        if any(p.stale for p in shown):
            return "stale"
        if any(p.result is None for p in self._present()):
            return None
        return "" if shown or self._nothing else None

    def mark_stale(self) -> None:
        """The setup changed: results already shown pre-date it."""
        for p in self.pages.values():
            if p.result is not None:
                p.set_stale(True)
        self._nothing = False
        # Once the change that called this is in the project.
        QTimer.singleShot(0, self, self.refresh_found)

    def targets_changed(self) -> None:
        """The impedance targets changed: only some pages are judged on them."""
        for p in self.pages.values():
            if p.uses_targets and p.result is not None:
                p.set_stale(True)
        self.computed.emit()

    def clear(self) -> None:
        self._queue.cancel()
        self.run_btn.setEnabled(True)
        self._nothing = False
        for p in self.pages.values():
            p.clear()
            p.set_stale(False)
        self.refresh_found()

    def apply_theme(self) -> None:
        for p in self.pages.values():
            p.apply_theme()

    def statuses(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for p in self.pages.values():
            for net, status in p.statuses().items():
                out[net] = worst_status(out.get(net), status)
        return out


def _either(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
