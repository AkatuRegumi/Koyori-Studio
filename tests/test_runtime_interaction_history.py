"""Isolated formal Runner/probe/input diagnostics, never real game execution."""
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import threading
import time
from types import SimpleNamespace

import pytest

from automation_studio.background_work_diagnostics import BackgroundWorkDiagnostics
from automation_studio.runtime_interaction_diagnostics import RuntimeInteractionDiagnostics, interaction_diagnostics
from automation_studio.runtime_plan.models import RuntimePlan, RuntimeNode, RuntimeEdge
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.runtime_plan.runner import RuntimeInputResult, RuntimeProbeResult, run_minimal_runtime_plan
from tools.runtime_interaction_history import HistoryArchive


@pytest.fixture
def recorder(monkeypatch):
    profiler = BackgroundWorkDiagnostics(enabled=True)
    monkeypatch.setattr(interaction_diagnostics, "enabled", True)
    monkeypatch.setattr(interaction_diagnostics, "profiler", profiler)
    monkeypatch.setattr(interaction_diagnostics, "_windows_state", lambda keys: {
        "available": True, "foreground_hwnd": 101, "focus_hwnd": 102,
        "authored_key_state": {key: "NOT_REPORTED_DOWN" for key in keys}})
    monkeypatch.setattr(interaction_diagnostics, "_last_sample", {})
    return profiler


@pytest.mark.parametrize("scenario,move,close", [("inventory", "right", "esc"), ("document", "down", "enter")])
def test_formal_runner_probe_input_ownership_and_branch_time_order(recorder, scenario, move, close):
    from automation_studio.input_ownership import InputOwnership
    from automation_studio.services.input_service import InputService, InputRequest
    plan = RuntimePlan(project_name=scenario, entry_node="observe", nodes=[
        RuntimeNode(id="observe", op="template_match"),
        RuntimeNode(id="close", op="key_down", params={"key": close}),
        RuntimeNode(id="move", op="key_down", params={"key": move}),
        RuntimeNode(id="done", op="log")], edges=[
        RuntimeEdge("hit", "exec", "observe", "success", "close", "exec_in"),
        RuntimeEdge("closed", "exec", "close", "success", "move", "exec_in"),
        RuntimeEdge("moved", "exec", "move", "success", "done", "exec_in")])
    ownership = InputOwnership()
    service = InputService()
    def probe(node, plan):
        return RuntimeProbeResult(True, True, recognition_result={"matched": True, "score": .95})
    def execute(node, plan, *args):
        ownership.key_down("isolated_owner", node.params["key"])
        result = service.execute(InputRequest(action=node.op, key=node.params["key"], backend="dry_run"))
        return RuntimeInputResult(True, input_result=result.to_dict())
    control = RunControl(run_id="run_" + scenario)
    result = run_minimal_runtime_plan(plan, run_control=control, probe_executor=probe, input_executor=execute)
    assert result.ok
    facts = recorder.snapshot()["recent_facts"]
    branches = [r for r in facts if r.get("event") == "branch_selected"]
    assert any(r.get("node_id") == "observe" and r.get("next_node") == "close" for r in branches)
    requests = [r for r in facts if r["category"] == "input_request"]
    assert [r["key"] for r in requests] == [close, move]
    assert all(r["run_id"] == control.run_id for r in requests)
    assert requests[0]["input_request_ref"] != requests[1]["input_request_ref"]
    for request in requests:
        returned = next(r for r in facts if r["category"] == "input_result" and r["input_request_ref"] == request["input_request_ref"])
        assert request["sequence"] < returned["sequence"] and returned["dry_run"]
        assert not returned["native_events"]  # A dry-run result cannot prove OS acceptance.
    held = [r for r in facts if r["category"] == "input_ownership"]
    assert any(close in r["held_keys"] and move in r["held_keys"] for r in held)
    assert not any(r["category"] == "physical_input_observed" for r in facts)


def test_existing_control_observer_keeps_pre_recovery_stack_without_qt_click(recorder):
    from automation_studio.canonical_product_run_service import _RunControlProjectionObserver
    entered, release = threading.Event(), threading.Event()
    plan = RuntimePlan(project_name="isolated", entry_node="probe", nodes=[RuntimeNode("probe", "template_match")])
    control = RunControl(run_id="run_blocked_probe")
    def pending_probe(node, plan):
        private_chat = "PRIVATE_CHAT_SENTINEL"
        entered.set()
        release.wait(2)
        return RuntimeProbeResult(True, True, recognition_result={"matched": True})
    worker = threading.Thread(target=lambda: run_minimal_runtime_plan(plan, run_control=control, probe_executor=pending_probe))
    observer = _RunControlProjectionObserver(control, SimpleNamespace(record_control_event=lambda event: None))
    worker.start()
    try:
        assert entered.wait(1)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            samples = [r for r in recorder.snapshot()["recent_facts"] if r["category"] == "runtime_sample"]
            if any(any(s["function"] == "pending_probe" for s in thread["stack"]) for r in samples for thread in r["stacks"]):
                break
            time.sleep(.02)
        else:
            pytest.fail("existing observer did not retain the blocked probe stack")
        before = recorder.snapshot()["recent_facts"]
        # Synthetic event notification does not release the wait or modify RunControl.
        interaction_diagnostics.physical_event("mouse", 0x0201, False, 1234)
        assert worker.is_alive() and not control.pause_requested and not control.stop_requested
        release.set()  # Test-only release; no causal inference about Windows.
        worker.join(2)
        facts = recorder.snapshot()["recent_facts"]
        physical = next(r for r in facts if r["category"] == "physical_input_observed")
        assert any(r["sequence"] < physical["sequence"] for r in before if r["category"] == "runtime_sample")
        assert any(r["sequence"] > physical["sequence"] for r in facts if r["category"] == "node_result")
        assert "PRIVATE_CHAT_SENTINEL" not in json.dumps(facts)
    finally:
        release.set(); worker.join(2); observer.close()


def test_physical_callback_nonblocking_rate_limited_and_no_payload(recorder):
    recorder._lock.acquire()
    try:
        interaction_diagnostics.physical_event("keyboard", 0x100, False, 7)
        assert recorder._fact_contention_drops == 1
    finally:
        recorder._lock.release()
    interaction_diagnostics._last_move = 0
    for _ in range(100):
        interaction_diagnostics.physical_event("mouse", 0x200, False, 8)
    interaction_diagnostics.physical_event("mouse", 0x201, False, 9)
    rows = recorder.snapshot()["recent_facts"]
    assert len([r for r in rows if r["message"] == 0x200]) == 1
    assert rows[-1]["message"] == 0x201 and rows[-1]["native_time_ms"] == 9
    assert not any(k in json.dumps(rows) for k in ('"key":', '"x":', '"y":'))


def test_native_return_counts_not_promoted_to_application_effect(recorder):
    interaction_diagnostics.native_input("esc", False, 0, 5)
    interaction_diagnostics.native_input("esc", False, 1, 0)
    interaction_diagnostics.native_input("esc", True, 1, 0)
    facts = recorder.snapshot()["recent_facts"]
    assert [r["sent_count"] for r in facts] == [0, 1, 1]
    assert [r["key_up"] for r in facts] == [False, False, True]
    assert all(r["application_effect"] == "UNKNOWN" for r in facts)


@pytest.mark.parametrize("seed", [41, 59])
def test_capture_observation_attempts_real_executor_no_saved_pixels(recorder, tmp_path, seed):
    import numpy as np
    from PIL import Image
    from automation_studio.runtime_plan.capture_contract import FrameSnapshot
    from automation_studio.runtime_plan.headless_template_runtime import GatedHeadlessTemplateProbeExecutor
    template = tmp_path / "template.png"
    rng = np.random.default_rng(seed)
    image = rng.integers(0, 255, (12, 12, 3), dtype=np.uint8)
    Image.fromarray(image).save(template)
    # Product matcher on synthetic pixels, not a real Windows capture.
    plan = RuntimePlan(project_name="isolated", entry_node="probe", nodes=[
        RuntimeNode("probe", "template_match", params={"threshold": .8, "path": str(template)})])
    bgra = np.concatenate((image[:, :, ::-1], np.full((12, 12, 1), 255, dtype=np.uint8)), axis=2)
    frame = FrameSnapshot(12, 12, pixel_format="bgra8", bytes_per_line=48, data=bgra.tobytes(),
        frame_id=8, provider_id="synthetic_test", captured_at_monotonic=time.monotonic(), metadata={"source_generation": 3})
    @interaction_diagnostics.observe_capture
    def capture(request):
        return frame
    executor = GatedHeadlessTemplateProbeExecutor(plan, project_root=tmp_path, require_real_capture=False,
                                                frame_provider=capture)
    result = executor(plan.nodes[0], plan)
    assert result.ok, result.detail
    facts = recorder.snapshot()["recent_facts"]
    assert any(r["category"] == "capture_frame" and r["frame_id"] == 8 and r["generations"]["source_generation"] == 3 for r in facts)
    assert any(r["category"] == "template_result" and r["matched"] for r in facts)
    assert str(tmp_path) not in json.dumps(facts)
    assert image.tobytes().hex() not in json.dumps(facts)


def test_archive_deduplicates_detects_missing_sequences_and_bounds_disk(recorder, tmp_path):
    archive = HistoryArchive(tmp_path, byte_limit=2000)
    interaction_diagnostics.record("example", run_id="run_archive")
    report = recorder.snapshot()
    archive.ingest([report]); size = archive.bytes_written
    archive.ingest([report]); assert archive.bytes_written == size
    late = dict(report, recent_facts=[dict(report["recent_facts"][0], sequence=5)])
    archive.ingest([late]); assert archive.summary()["sequence_gaps"]
    for _ in range(100):
        interaction_diagnostics.record("example", run_id="run_archive")
    archive.ingest([recorder.snapshot()])
    assert archive.full and (tmp_path/"history.jsonl").stat().st_size <= 2000
    assert archive.summary()["root_cause"] == "PENDING"


def test_disabled_projection_never_queries_windows_or_records():
    profiler = BackgroundWorkDiagnostics()
    diag = RuntimeInteractionDiagnostics(enabled=False, profiler=profiler,
        windows_state=lambda keys: pytest.fail("disabled OS query"))
    diag.sample_if_due(); diag.physical_event("mouse", 0x201, False, 1)
    diag.ownership("release", "owner", "esc", {"esc"}, set())
    assert not profiler.snapshot()["recent_facts"]


@pytest.mark.parametrize("sent", [0, 1])
@pytest.mark.parametrize("key_up", [False, True])
def test_actual_sendinput_function_records_fake_api_return_before_raising(recorder, monkeypatch, sent, key_up):
    import ctypes
    from automation_studio.services.input_service import _windows_sendinput_scancode_event
    calls = []
    def send(*args):
        calls.append(args[0])
        return sent
    user32 = SimpleNamespace(MapVirtualKeyW=lambda *_: 1, SendInput=send)
    kernel32 = SimpleNamespace(GetLastError=lambda: 5 if not sent else 0, SetLastError=lambda error: None)
    # Substitute only Win32 API objects; no native events are sent by this test.
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32))
    if sent:
        assert _windows_sendinput_scancode_event("esc", key_up=key_up)["sent_count"] == 1
    else:
        with pytest.raises(RuntimeError, match="NOT_ACCEPTED"):
            _windows_sendinput_scancode_event("esc", key_up=key_up)
    row = next(r for r in recorder.snapshot()["recent_facts"] if r["category"] == "native_sendinput")
    assert calls == [1] and row["sent_count"] == sent and row["key_up"] == key_up
    assert row["application_effect"] == "UNKNOWN"


def test_bounded_history_expiry_and_failsoft_result_projection():
    profiler = BackgroundWorkDiagnostics(enabled=True)
    diag = RuntimeInteractionDiagnostics(enabled=True, profiler=profiler)
    original = SimpleNamespace(metadata=None, backend="dry_run", ok=True, dry_run=True,
                               elapsed_ms=0, error="")
    @diag.observe_input
    def execute(service, request):
        return original
    request = SimpleNamespace(key="PRIVATE_CHAT_SENTINEL", hwnd=None, backend="dry_run", action="type_text")
    assert execute(None, request) is original
    for _ in range(4200):
        diag.record("test", count=1)
    snapshot = profiler.snapshot()
    assert len(snapshot["recent_facts"]) == 4096 and snapshot["dropped_facts"] > 0
    assert "PRIVATE_CHAT_SENTINEL" not in json.dumps(snapshot)
    profiler._deadline = time.monotonic() - 1
    before = snapshot["recent_facts"][-1]["sequence"]
    diag.physical_event("mouse", 0x201, False, 123)
    assert profiler.snapshot()["recent_facts"][-1]["sequence"] == before


def test_history_entry_refuses_active_resident_no_launch(monkeypatch):
    from automation_studio import koyori_desktop_shell_controller as module
    from tools import runtime_interaction_history as tool
    class Controller:
        def __init__(self, **kwargs):
            pass
        def status(self):
            return SimpleNamespace(connected=False, process_state="UNREACHABLE")
        def ensure_resident_running(self):
            pytest.fail("no second or restarted Resident")
    monkeypatch.setattr(module, "KoyoriDesktopShellController", Controller)
    monkeypatch.setattr("builtins.input", lambda *_: "")
    assert tool.main(["--seconds", "30"]) == 2


def test_history_entry_launches_only_canonical_surfaces_and_restores_env(tmp_path, monkeypatch):
    from automation_studio import koyori_desktop_shell_controller as module
    from tools import runtime_interaction_history as tool
    calls = []
    class Controller:
        def __init__(self, **kwargs):
            pass
        def status(self):
            return SimpleNamespace(connected=False, process_state="OFFLINE")
        def ensure_resident_running(self):
            calls.append("canonical_resident")
            return SimpleNamespace(connected=True)
        def _launch_module(self, name, args):
            assert name == "automation_studio.koyori_desktop_shell" and args == ["--no-autostart-resident"]
            calls.append("home")
    clock = [0]
    monkeypatch.setattr(module, "KoyoriDesktopShellController", Controller)
    monkeypatch.setattr(tool.tempfile, "mkdtemp", lambda **kw: str(tmp_path))
    monkeypatch.setattr(tool.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tool.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + 15))
    monkeypatch.setattr("builtins.input", lambda *_: "")
    monkeypatch.setattr(tool, "read_reports", lambda directory, nonce: [{
        "process_id": 999999, "enabled": True,
        "recent_facts": [{"sequence": 1, "category": "runner_event", "run_id": "isolated_run"}]}])
    monkeypatch.setenv("KOYORI_INTERACTION_DIAGNOSTICS", "ORIGINAL")
    assert tool.main(["--seconds", "30"]) == 0
    assert calls == ["canonical_resident", "home"]
    assert os.environ["KOYORI_INTERACTION_DIAGNOSTICS"] == "ORIGINAL"
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["runner_seen"] and summary["run_ids"] == ["isolated_run"]
    assert summary["root_cause"] == "PENDING"
    assert json.loads((tmp_path / "request.json").read_text())["phase"] == "STOP"
