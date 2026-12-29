"""Running a simulation off the GUI thread.

:class:`BackgroundRun` runs a callable in a ``QThread`` and reports
progress, the result or the error through signals. The worker's signals
are connected to **bound methods** of the receiving widget, never to
lambdas: a lambda has no thread affinity, so Qt would call it on the worker
thread and touch widgets from there (which crashes).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

log = logging.getLogger(__name__)


class _Worker(QObject):
    progress = Signal(object)            # a line of text, or what the job reports
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[..., Any], kwargs: dict[str, Any]) -> None:
        super().__init__()
        self.fn = fn
        self.kwargs = kwargs

    def run(self) -> None:
        try:
            self.done.emit(self.fn(progress=self.progress.emit, **self.kwargs))
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("Simulation failed")
            self.failed.emit(f"{type(e).__name__}: {e}")


class BackgroundRun(QObject):
    """One run at a time. *owner* provides ``_on_progress(object)``,
    ``_on_done(object)``, ``_on_failed(str)`` and ``_on_finished()``."""

    def __init__(self, owner) -> None:
        super().__init__(owner)
        self.owner = owner
        self._thread: QThread | None = None
        self._worker: _Worker | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def start(self, fn: Callable[..., Any], **kwargs: Any) -> bool:
        if self._thread is not None:
            return False
        thread = QThread(self)
        worker = _Worker(fn, kwargs)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self.owner._on_progress)
        worker.done.connect(self.owner._on_done)
        worker.failed.connect(self.owner._on_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._finished)
        self._thread, self._worker = thread, worker
        thread.start()
        return True

    def _finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._thread = self._worker = None
        self.owner._on_finished()

    def wait(self, timeout_s: float = 900.0) -> bool:
        """Block (processing events) until the run ends. For tests."""
        from PySide6.QtWidgets import QApplication
        end = time.monotonic() + timeout_s
        while self._thread is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return self._thread is None
