"""Event-triggered Qt reads: one active job, no pending queue or retry loop."""
from __future__ import annotations
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot, Qt
from automation_studio.background_work_diagnostics import background_work


class _Signals(QObject):
    finished = Signal(object)


class _Read(QRunnable):
    def __init__(self, read, signals):
        super().__init__()
        self.read, self.signals = read, signals

    def run(self):
        with background_work.span("desktop_shell.status_read_worker"):
            try:
                outcome = (True, self.read())
            except Exception as exc:
                outcome = (False, exc)
        self.signals.finished.emit(outcome)


class SingleFlightRead(QObject):
    ready = Signal(object)
    failed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self._closed = False
        self.skipped = 0
        self._signals = _Signals()
        self._signals.finished.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def request(self, read) -> bool:
        if self._closed or self._active:
            self.skipped += 1
            return False
        self._active = True
        # Global Qt pool owns the finite read job. No per-window thread shutdown
        # blocks the GUI; only the original UI timer can request the next read.
        QThreadPool.globalInstance().start(_Read(read, self._signals))
        return True

    @Slot(object)
    def _deliver(self, outcome):
        self._active = False
        if not self._closed:
            (self.ready if outcome[0] else self.failed).emit(outcome[1])

    def close(self):
        self._closed = True
