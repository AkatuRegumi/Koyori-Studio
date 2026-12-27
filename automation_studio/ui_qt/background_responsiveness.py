"""Explicit, bounded Qt event-loop probe; no input hooks or product scheduling."""
from __future__ import annotations

import time

from automation_studio.background_work_diagnostics import background_work


def install_background_responsiveness_probe(app):
    # No timer, file check or window enumeration during ordinary product startup.
    if not background_work.active():
        return None
    existing = getattr(app, "_background_responsiveness_probe", None)
    if existing is not None:
        return existing
    from PySide6.QtCore import QTimer, Qt

    timer = QTimer(app)
    timer.setInterval(100)
    timer.setTimerType(Qt.PreciseTimer)
    previous = time.perf_counter()

    def tick():
        nonlocal previous
        if not background_work.active():
            timer.stop()
            return
        now = time.perf_counter()
        state = ("foreground" if app.applicationState() == Qt.ApplicationActive else "background")
        background_work.record_interval("qt.event_loop." + state, (now - previous) * 1000, 100)
        previous = now
        background_work.service_snapshot_request()
        from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics
        interaction_diagnostics.sample_if_due()

    timer.timeout.connect(tick)
    timer.start()
    app._background_responsiveness_probe = timer
    return timer
