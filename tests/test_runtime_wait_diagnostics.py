"""Explicit stack readback never uses the worker event loop or user locals."""
import json
import threading
from types import SimpleNamespace

from automation_studio.ui_qt import runtime_worker as module


def test_one_shot_readback_while_canonical_facade_is_blocked(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def canonical(ticket, **kwargs):
        private_value = "PRIVATE_SENTINEL_DO_NOT_EXPORT"
        entered.set()
        release.wait(3)
        return SimpleNamespace(receipt=SimpleNamespace(ok=False, terminal_reason="cancelled"),
            view_model=SimpleNamespace(lifecycle_state="cancelled"))
    monkeypatch.setattr(module, "execute_canonical_application_run", canonical)
    ticket = SimpleNamespace(run_id="isolated", request=SimpleNamespace(run_timeout_ms=1500))
    request = module.RuntimeWorkerRequest(label="isolated", ticket=ticket)
    worker = module.RuntimePlanWorker(request)
    thread = threading.Thread(target=worker.run)
    before = worker.wait_diagnostic_snapshot()
    assert not before["stack_available"]
    thread.start()
    try:
        assert entered.wait(1)
        snapshot = worker.wait_diagnostic_snapshot()
        assert snapshot["stack_available"] and not snapshot["worker_finished"]
        assert 0 < len(snapshot["stack"]) <= 24
        assert any(r["function"] == "canonical" for r in snapshot["stack"])
        encoded = json.dumps(snapshot)
        assert "PRIVATE_SENTINEL" not in encoded and "C:\\" not in encoded
        assert snapshot["requested_run_timeout_ms"] == 1500
        assert thread.is_alive() and not release.is_set()
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    final = worker.wait_diagnostic_snapshot()
    assert final["worker_finished"] and not final["stack_available"]
