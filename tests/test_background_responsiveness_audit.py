"""Bounded diagnostic contract, real Qt timer gaps, no physical input/capture."""
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from automation_studio.background_work_diagnostics import BackgroundWorkDiagnostics
from tools import background_responsiveness_audit as audit


def test_wall_cpu_interval_timeline_bounds_and_no_payload():
    profiler = BackgroundWorkDiagnostics(enabled=True, max_events=2)
    private = "PRIVATE_PATH_KEY_COORDINATE"

    @profiler.observe("provider", counter="subprocess_calls")
    def provider(payload):
        time.sleep(.01)
        return payload

    for _ in range(3):
        assert provider(private) == private
    snapshot = profiler.snapshot()
    assert snapshot["dropped_events"] == 1
    assert len(snapshot["recent_events"]) == 2
    row = snapshot["sources"][0]
    assert row["total_elapsed_ms"] >= 20
    assert 0 <= row["total_thread_cpu_ms"] < row["total_elapsed_ms"]
    # The interval is the difference between monotonic *start* timestamps.
    # Do not impose a wall-clock scheduling threshold on this diagnostics test:
    # a mocked/coarse clock can legitimately report 0 while perf_counter
    # still measures the real 10ms calls above.
    first, last = snapshot["recent_events"]
    assert last["start_interval_ms"] == pytest.approx(
        last["started_monotonic_ms"] - first["started_monotonic_ms"]
    )
    # Verify the actual interval arithmetic with an explicit known clock delta,
    # independent of scheduler jitter or other pytest time instrumentation.
    controlled = BackgroundWorkDiagnostics(enabled=True)
    anchor = time.monotonic() - 1.0
    controlled.record_elapsed("interval_probe", anchor)
    controlled.record_elapsed("interval_probe", anchor + 0.025)
    assert controlled.snapshot()["recent_events"][-1]["start_interval_ms"] == pytest.approx(25.0, abs=1e-5)
    assert private not in json.dumps(snapshot)
    snapshot["recent_events"][0]["source"] = private
    assert private not in json.dumps(profiler.snapshot())


def test_expiry_stop_request_snapshot_and_failsoft(tmp_path, monkeypatch):
    profiler = BackgroundWorkDiagnostics(enabled=True, duration_s=10, session_dir=str(tmp_path))
    expired = BackgroundWorkDiagnostics(enabled=True, duration_s=1)
    expired._deadline = time.monotonic() - 1
    assert not expired.active()
    expired.observe("expired")(lambda: None)()
    assert not expired.snapshot()["sources"]
    nonce = audit.write_request(tmp_path, "B")
    profiler.observe("work")(lambda secret: secret)("PRIVATE_SENTINEL")
    report = json.loads((tmp_path / f"{os.getpid()}.json").read_text())
    assert report["nonce"] == nonce and report["phase"] == "B"
    assert "PRIVATE_SENTINEL" not in json.dumps(report)
    profiler._next_request_check = 0
    audit.write_request(tmp_path, "STOP")
    profiler.service_snapshot_request()
    assert not profiler.enabled
    # Invalid/export I/O never changes the wrapped result or exception.
    broken = BackgroundWorkDiagnostics(enabled=True, session_dir=str(tmp_path / "missing"))
    assert broken.observe("work")(lambda: 17)() == 17
    with pytest.raises(ValueError, match="original"):
        broken.observe("fail")(lambda: (_ for _ in ()).throw(ValueError("original")))()


def test_unrequested_disabled_session_never_performs_io(tmp_path, monkeypatch):
    profiler = BackgroundWorkDiagnostics(session_dir=str(tmp_path))
    monkeypatch.setattr(Path, "open", lambda *_a, **_k: pytest.fail("disabled diagnostic I/O"))
    profiler.observe("disabled")(lambda: None)()
    profiler.service_snapshot_request()
    assert not profiler.snapshot()["sources"]


def test_invalid_request_bounded_and_no_arbitrary_export_name(tmp_path):
    profiler = BackgroundWorkDiagnostics(enabled=True, session_dir=str(tmp_path))
    request = tmp_path / "request.json"
    for text in ("x" * 1025, json.dumps({"nonce": "../private", "phase": "B"}),
                 json.dumps({"nonce": "abc", "phase": "execute"})):
        request.write_text(text)
        profiler._next_request_check = 0
        profiler.service_snapshot_request()
        assert not (tmp_path / f"{os.getpid()}.json").exists()


def test_reports_correlation_ring_and_private_console_answer(tmp_path):
    report = {"process_id": 12345, "enabled": True, "dropped_events": 3,
              "sources": [{"source": "health", "wake_count": 2, "thread_id": 3,
                           "thread_name": "MainThread", "main_thread": True}],
              "recent_events": [{"source": "health", "wake": 20, "elapsed_ms": 250,
                                 "thread_cpu_ms": 2, "start_interval_ms": 2000}]}
    (tmp_path / "12345.json").write_text(json.dumps({"nonce": "old", "diagnostics": report}))
    assert audit.read_reports(tmp_path, "new") == []
    (tmp_path / "12345.json").write_text(json.dumps({"nonce": "new", "diagnostics": report}))
    reports = audit.read_reports(tmp_path, "new")
    prior = {12345: {"health": 1}}
    summary = audit.phase_summary(reports, 19, 21, prior)
    assert summary[0]["sources"][0]["calls_since_previous_readback"] == 1
    assert summary[0]["sources"][0]["start_interval"]["max_ms"] == 2000
    assert summary[0]["dropped_events"] == 3
    assert audit.phase_summary(reports, 21, 22, prior)[0]["events"] == []


def test_collector_schedule_readonly_counts_no_coordinates():
    now = [0.0]
    def sleep(seconds):
        now[0] += .08  # isolated scheduling delay, not a Windows stall
    point = iter([(10001, 10002), (20001, 20002), None])
    report = audit.collect_schedule(.2, lambda: next(point),
        monotonic=lambda: now[0], sleep=sleep, wall=lambda: 123)
    assert report["schedule_gap"]["max_ms"] >= 79
    assert report["position_change_count"] == 1
    assert "10001" not in json.dumps(report) and "20002" not in json.dumps(report)
    assert "UNKNOWN" in report["meaning"]


def test_owner_readback_is_allowlist_no_controls_or_private_values(tmp_path):
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"private": "PRIVATE_SENTINEL", "player1_physical_activity": {
        "backend_diagnostics": {"mouse_hook_installed": True, "last_error": "PRIVATE_SENTINEL"}},
        "human_demonstration_recording": {"active": False, "target_hwnd": 123456}}))
    controller = SimpleNamespace(status_path=status, environment_snapshot=lambda: {
        "active_task": False, "observation_thread_alive": False, "observation_count": 0,
        "configured_mode": "ON_DEMAND", "source_blueprint_path": "PRIVATE_SENTINEL"})
    result = audit.safe_owner_state(controller)
    assert result["player1_hooks"]["mouse_hook_installed"] is True
    assert result["recording_active"] is False
    assert "PRIVATE" not in json.dumps(result) and "123456" not in json.dumps(result)


@pytest.mark.parametrize("surface_hidden", [False, True])
def test_real_qt_probe_detects_block_without_controlling_window_or_owner(monkeypatch, surface_hidden):
    from automation_studio.ui_qt import background_responsiveness as qt_probe
    app = QApplication.instance() or QApplication([])
    profiler = BackgroundWorkDiagnostics(enabled=True)
    monkeypatch.setattr(qt_probe, "background_work", profiler)
    if hasattr(app, "_background_responsiveness_probe"):
        del app._background_responsiveness_probe
    window = QWidget()
    if not surface_hidden:
        window.show()
    before = window.isVisible()
    timer = qt_probe.install_background_responsiveness_probe(app)
    assert timer is qt_probe.install_background_responsiveness_probe(app)
    QTimer.singleShot(30, lambda: time.sleep(.18))  # deliberate UI-thread wait
    QTest.qWait(350)
    events = profiler.snapshot()["recent_events"]
    assert events and max(e["late_ms"] for e in events) >= 70
    assert all(e["main_thread"] for e in events)
    assert window.isVisible() == before
    profiler.enabled = False
    QTest.qWait(130)
    assert not timer.isActive()
    window.close()
    timer.deleteLater()
    del app._background_responsiveness_probe


def test_disabled_qt_probe_has_no_timer(monkeypatch):
    from automation_studio.ui_qt import background_responsiveness as module
    monkeypatch.setattr(module, "background_work", BackgroundWorkDiagnostics())
    assert module.install_background_responsiveness_probe(object()) is None


def test_existing_input_dispatch_instrumentation_records_no_keys_or_coordinates(monkeypatch):
    from automation_studio.background_work_diagnostics import background_work
    from automation_studio.services.input_service import (
        InputRequest, InputService, _execute_observed_input_backend)
    monkeypatch.setattr(background_work, "enabled", True)
    monkeypatch.setattr(background_work, "_deadline", None)
    service = InputService()
    service.execute(InputRequest(action="key_press", backend="dry_run", key="PRIVATE_SENTINEL"))
    # Fake backend only; no native registration, activation or input.
    result = object()
    backend = SimpleNamespace(execute=lambda request: result)
    assert _execute_observed_input_backend(backend, SimpleNamespace(secret="PRIVATE_SENTINEL")) is result
    snapshot = background_work.snapshot()
    rows = {row["source"]: row for row in snapshot["sources"]}
    assert rows["input.service.execute"]["counters"]["input_requests"] >= 1
    assert rows["input.non_dry_backend"]["counters"]["backend_attempts"] >= 1
    assert "PRIVATE_SENTINEL" not in json.dumps(snapshot)


def test_sync_resident_ipc_delay_is_measured_on_calling_thread(monkeypatch):
    from automation_studio.background_work_diagnostics import background_work
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    monkeypatch.setattr(background_work, "enabled", True)
    monkeypatch.setattr(background_work, "_deadline", None)
    controller = object.__new__(KoyoriDesktopShellController)
    def request(operation, payload):
        time.sleep(.03)
        return {"ok": True, "result": {"private": "PRIVATE_SENTINEL"}}
    controller._client = lambda: SimpleNamespace(request=request)
    assert controller._request_result("environment_snapshot")["private"] == "PRIVATE_SENTINEL"
    row = next(r for r in background_work.snapshot()["sources"] if r["source"] == "desktop_shell.resident_ipc")
    assert row["max_elapsed_ms"] >= 25 and row["main_thread"]
    assert row["thread_id"] == threading.get_ident()
    assert "PRIVATE_SENTINEL" not in json.dumps(background_work.snapshot())


@pytest.mark.parametrize("item_count", [20, 2000])
def test_actual_minimap_refresh_instrumented_for_two_scene_sizes(monkeypatch, item_count):
    from automation_studio.background_work_diagnostics import background_work
    from automation_studio.ui_qt.widgets.graph_canvas_minimap import GraphCanvasMinimap
    from PySide6.QtWidgets import QGraphicsScene, QGraphicsView
    monkeypatch.setattr(background_work, "enabled", True)
    monkeypatch.setattr(background_work, "_deadline", None)
    app = QApplication.instance() or QApplication([])
    scene = QGraphicsScene()
    for index in range(item_count):
        scene.addRect(index * 2, index % 13, 1, 1)
    canvas = QGraphicsView(scene)
    minimap = GraphCanvasMinimap()
    minimap.set_canvas(canvas)
    minimap.set_context_active(True)
    minimap.refresh()
    row = next(r for r in background_work.snapshot()["sources"] if r["source"] == "qt.minimap.refresh")
    assert row["wake_count"] >= 1 and row["main_thread"]
    assert scene.items().__len__() == item_count
    minimap.set_context_active(False)
    minimap.close()
    canvas.close()


def test_four_phase_entry_uses_single_resident_and_only_readbacks(tmp_path, monkeypatch):
    from automation_studio import koyori_desktop_shell_controller as module
    calls = []
    class Controller:
        def __init__(self, **kwargs):
            pass
        def status(self):
            calls.append("status")
            return SimpleNamespace(connected=False)
        def ensure_resident_running(self):
            calls.append("ensure")
            return SimpleNamespace(connected=True)
        def _launch_module(self, name, args):
            assert name == "automation_studio.koyori_desktop_shell"
            assert args == ["--no-autostart-resident"]
            calls.append("shell")
    monkeypatch.setattr(module, "KoyoriDesktopShellController", Controller)
    monkeypatch.setattr(audit.tempfile, "mkdtemp", lambda **kw: str(tmp_path))
    monkeypatch.setattr(audit, "safe_owner_state", lambda c: {
        "active_task": False, "observation_thread_alive": False, "observation_count": 0})
    monkeypatch.setattr(audit, "collect_schedule", lambda *a: {"isolated": True})
    monkeypatch.setattr(audit, "pointer_reader", lambda: lambda: None)
    monkeypatch.setattr(audit.time, "sleep", lambda _: None)
    monkeypatch.setattr("builtins.input", lambda *a: "PRIVATE_SENTINEL")
    monkeypatch.delenv("KOYORI_BACKGROUND_DIAGNOSTICS_DIR", raising=False)
    monkeypatch.delenv("KOYORI_BACKGROUND_DIAGNOSTICS", raising=False)
    assert audit.main(["--seconds", "10"]) == 0
    assert calls == ["status", "ensure", "shell"]
    payload = json.loads((tmp_path / "summary.json").read_text())
    assert [p["phase"] for p in payload["phases"]] == list("ABCD")
    assert payload["phases"][1]["resident_idle_endpoints_verified"]
    assert "PRIVATE_SENTINEL" not in json.dumps(payload)
    assert "KOYORI_BACKGROUND_DIAGNOSTICS_DIR" not in os.environ
    assert json.loads((tmp_path / "request.json").read_text())["phase"] == "STOP"


@pytest.mark.parametrize("connected,state", [(True, "RUNNING"), (False, "UNREACHABLE")])
def test_live_resident_refuses_restart_or_second_instance(monkeypatch, connected, state):
    from automation_studio import koyori_desktop_shell_controller as module
    class Controller:
        def __init__(self, **kwargs):
            pass
        def status(self):
            return SimpleNamespace(connected=connected, process_state=state)
        def ensure_resident_running(self):
            pytest.fail("must not touch existing Resident")
    monkeypatch.setattr(module, "KoyoriDesktopShellController", Controller)
    monkeypatch.setattr("builtins.input", lambda *a: "")
    assert audit.main([]) == 2
