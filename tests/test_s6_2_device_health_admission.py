from __future__ import annotations

from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import hashlib
import threading
import time

import pytest

from automation_studio.device_health_body import DeviceHealthBodyService, DeviceHealthPolicy
from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
from automation_studio.resident_local_control import (
    CONTROL_DEVICE_HEALTH_ADMISSION, RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlClient, ResidentLocalControlServer,
)

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused",), "area": "s6_2_health_admission", "serial": True,
                   "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
                   "materializes_shared_artifact": False}


class Sensors:
    provider_id = "isolated.health"

    def __init__(self):
        self.temp = 35
        self.support = "SUPPORTED"
        self.cpu_support = "SUPPORTED"
        self.calls = 0

    def sample(self, *, now_ms):
        self.calls += 1
        def metric(name, value, support="SUPPORTED"):
            return {"metric_id": name, "value": value, "support": support, "reason": "isolated sensor"}
        return {"schema": "device_telemetry_provider_snapshot_v0_1", "provider_id": self.provider_id, "provider_state": "OK", "source_generation": self.calls,
                "sampled_at_ms": now_ms, "components": [
                    {"component_id": "ram", "component_kind": "MEMORY", "support": "SUPPORTED",
                     "metrics": [metric("used_pct", 20, self.cpu_support)]},
                    {"component_id": "gpu", "component_kind": "GPU", "support": self.support,
                     "metrics": [metric("temperature_core_c", self.temp, self.support), metric("vram_used_pct", 20, self.support)]},
                ]}


@pytest.fixture
def health(monkeypatch):
    clock = [int(time.time() * 1000)]
    sensors = Sensors()
    policy = replace(DeviceHealthPolicy.default(), sample_interval_ms=250, stale_after_ms=1000,
                     cooldown_min_ms=1000, cooldown_healthy_samples=3)
    owner = DeviceHealthBodyService(providers=(sensors,), policy=policy, now_ms=lambda: clock[0])
    owner.sample_if_due(force=True)
    monkeypatch.setattr("automation_studio.device_health_admission.time.time", lambda: clock[0] / 1000)
    original = ResidentLocalControlClient.request
    def request(client, operation, payload=None):
        if operation == CONTROL_DEVICE_HEALTH_ADMISSION:
            return {"ok": True, "result": owner.new_work_admission(**payload)}
        return original(client, operation, payload)
    monkeypatch.setattr(ResidentLocalControlClient, "request", request)
    return owner, sensors, clock


def configure(health, state):
    owner, sensors, clock = health
    if state in {"HOT", "CRITICAL", "COOLDOWN"}:
        sensors.temp = 86 if state == "HOT" else 95
        for _ in range(2):
            clock[0] += 250
            owner.sample_if_due(force=True)
        if state == "COOLDOWN":
            sensors.temp = 35
            clock[0] += 250
            owner.sample_if_due(force=True)
    elif state == "stale":
        clock[0] += 1001
    elif state == "unsupported":
        sensors.support = "UNSUPPORTED"
        sensors.cpu_support = "UNSUPPORTED"
        clock[0] += 250
        owner.sample_if_due(force=True)
    elif state == "recovered":
        configure(health, "CRITICAL")
        sensors.temp = 35
        for delta in (250, 500, 600):
            clock[0] += delta
            owner.sample_if_due(force=True)


@pytest.mark.parametrize("workload,device", [("brain_invoke", ""), ("model_materialization", "0"), ("training", "0")])
@pytest.mark.parametrize("state", ["normal", "HOT", "CRITICAL", "COOLDOWN", "stale", "unsupported"])
def test_same_owner_state_support_and_freshness_gate(health, workload, device, state):
    configure(health, state)
    owner, sensors, _ = health
    calls = sensors.calls
    generation = owner.snapshot()["health_generation"]
    if state == "normal":
        decision = require_device_health_admission(workload=workload, device=device)
        assert decision["admitted"] is True
        assert decision["source"] == "DeviceHealthBodyService"
        assert decision["health_generation"] == generation
    else:
        with pytest.raises(DeviceHealthAdmissionError) as raised:
            require_device_health_admission(workload=workload, device=device)
        decision = raised.value.decision
        assert decision["admitted"] is False
        assert decision["source_reason_codes"] == owner.snapshot()["reason_codes"]
        if state in {"HOT", "CRITICAL", "COOLDOWN"}:
            assert decision["reason"] == f"HEALTH_STATE_{state}"
        if state == "unsupported":
            assert decision["support_issues"]
    assert sensors.calls == calls
    assert owner.snapshot()["health_generation"] == generation


@pytest.mark.parametrize("consumer", ["brain", "goal", "model", "training", "adapter", "prelabel"])
@pytest.mark.parametrize("state", ["normal", "HOT", "CRITICAL", "COOLDOWN", "stale", "unsupported", "recovered"])
def test_real_consumer_boundary_before_worker_start(health, tmp_path, monkeypatch, consumer, state):
    configure(health, state)
    should_issue = state in {"normal", "recovered"}
    calls = []
    def worker(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("isolated-worker-boundary")
    if consumer == "brain":
        from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderSpec
        from automation_studio.brain_context_projection import project_brain_context
        now = int(time.time() * 1000)
        projection = project_brain_context(goal_ref="goal:health", goal_summary="inspect", constraints=(),
                                           source_facts=(), now_ms=now)
        request = projection.build_turn_request(session_id="session:health", request_id="request:health",
                                               turn_id="turn:health", constraints=(), ttl_ms=60000)
        spec = BrainProviderSpec(provider_id="provider:health", model_id="model:health", worker_argv=(sys.executable,))
        host = BrainProviderHost((spec,), device_health_service=health[0])
        monkeypatch.setattr("automation_studio.brain_provider_host.subprocess.Popen", worker)
        result = host.invoke(projection, request, provider_id=spec.provider_id, model_id=spec.model_id, timeout_ms=5000)
        if not should_issue:
            assert result.error_code.startswith("HEALTH_")
            assert result.status == "REJECTED"
        assert host.active_worker_count() == 0
    elif consumer == "goal":
        from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
        spec = GoalModelProviderWorkerSpec("provider:health", "model:health", (sys.executable,))
        monkeypatch.setattr("automation_studio.goal_model_provider_host.subprocess.Popen", worker)
        result, _, _, error = BoundedGoalModelProviderHost((spec,)).invoke_bounded(spec,
            {"provider_id": spec.provider_id, "model_id": spec.model_id, "request_id": "request:health"}, 5000)
        assert result is None
        if not should_issue:
            assert isinstance(error, DeviceHealthAdmissionError)
    elif consumer == "model":
        from automation_studio.approved_model_runtime_product import _start_persistent_yolo_session
        with pytest.raises(RuntimeError):
            _start_persistent_yolo_session(worker, SimpleNamespace(device="0", artifact_path=tmp_path / "model.pt", artifact_sha256="hash"))
    elif consumer == "training":
        from automation_studio.training_runner import TrainingJobSpec, UltralyticsLocalTrainingBackend
        monkeypatch.setattr("automation_studio.training_runner.subprocess.run", worker)
        with pytest.raises((ValueError, RuntimeError)):
            UltralyticsLocalTrainingBackend(sys.executable, project_root=ROOT).run(
                snapshot=SimpleNamespace(data_yaml=tmp_path / "data.yaml", snapshot_id="snapshot", snapshot_hash="hash"),
                spec=TrainingJobSpec(), job_dir=tmp_path)
    elif consumer == "adapter":
        from automation_studio.runtime_adapters.yolo_backend_registry import UltralyticsYOLOAdapter
        monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=worker))
        with pytest.raises(RuntimeError):
            UltralyticsYOLOAdapter()._load_model(tmp_path / "model.pt", "0")
    else:
        from automation_studio.isolated_yolo_inference import IsolatedUltralyticsYOLOAdapter
        path = tmp_path / "model.pt"
        path.write_bytes(b"isolated-artifact")
        monkeypatch.setattr("automation_studio.isolated_yolo_inference.subprocess.run", worker)
        result = IsolatedUltralyticsYOLOAdapter(training_python=sys.executable, project_root=ROOT).detect(
            SimpleNamespace(png_bytes=b"isolated", frame_id="frame", width=2, height=2),
            SimpleNamespace(model={"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "device": "0"},
                            class_filter=(), confidence_threshold=0.5, iou_threshold=0.5, max_detections=10))
        assert result.ok is False
        if not should_issue:
            assert result.raw["error_code"].startswith("HEALTH_")
    assert calls == ([1] if should_issue else [])


def test_recovery_requires_existing_cooldown_and_new_fresh_sample(health):
    owner, sensors, clock = health
    configure(health, "CRITICAL")
    sensors.temp = 35
    for delta in (250, 500):
        clock[0] += delta
        owner.sample_if_due(force=True)
        assert owner.new_work_admission(workload="training", device="0")["admitted"] is False
    clock[0] += 600
    owner.sample_if_due(force=True)
    assert owner.new_work_admission(workload="training", device="0")["admitted"] is True
    clock[0] += 1001
    assert owner.new_work_admission(workload="training", device="0")["admitted"] is False


def test_cpu_workload_partial_support_does_not_claim_gpu_health(health):
    owner, sensors, clock = health
    sensors.support = "UNSUPPORTED"
    clock[0] += 250
    owner.sample_if_due(force=True)
    assert owner.new_work_admission(workload="training", device="cpu")["admitted"] is True
    assert owner.new_work_admission(workload="training", device="cpu")["risk_coverage"]["state"] == "PARTIAL"
    assert owner.new_work_admission(workload="training", device="0")["admitted"] is False


def test_slow_probe_uses_last_committed_fresh_generation_without_waiting_or_sampling(health):
    owner, sensors, _ = health
    held, release = threading.Event(), threading.Event()
    generation = owner.snapshot()["health_generation"]

    def hold():
        with owner._sample_lock:
            held.set()
            release.wait(2)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(1)
        started = time.monotonic()
        decision = owner.new_work_admission(workload="brain_invoke")
        elapsed = time.monotonic() - started
        assert decision["admitted"] is True
        assert decision["health_generation"] == generation
        assert elapsed < 0.2
        assert sensors.calls == 1
        assert owner.snapshot()["health_generation"] == generation
    finally:
        release.set()
        thread.join()


def test_slow_probe_does_not_override_stale_or_critical_committed_health(health):
    owner, sensors, clock = health
    held, release = threading.Event(), threading.Event()

    # A concurrent sample never turns stale committed truth into permission.
    clock[0] += 1001

    def hold_stale():
        with owner._sample_lock:
            held.set()
            release.wait(2)

    thread = threading.Thread(target=hold_stale)
    thread.start()
    try:
        assert held.wait(1)
        stale = owner.new_work_admission(workload="brain_invoke")
        assert stale["admitted"] is False
        assert stale["reason"] == "HEALTH_SENSOR_STALE"
    finally:
        release.set()
        thread.join()

    # And a committed critical state remains a hard rejection while a later
    # sample is in flight.
    clock[0] += 1
    sensors.temp = 95
    owner.sample_if_due(force=True)
    held.clear()
    release.clear()

    def hold_critical():
        with owner._sample_lock:
            held.set()
            release.wait(2)

    thread = threading.Thread(target=hold_critical)
    thread.start()
    try:
        assert held.wait(1)
        critical = owner.new_work_admission(workload="model_materialization", device="0")
        assert critical["admitted"] is False
        assert critical["reason"] == "HEALTH_STATE_CRITICAL"
    finally:
        release.set()
        thread.join()


def test_health_ipc_is_read_only_strict_and_shutdown_does_not_need_health(health, tmp_path):
    owner, sensors, _ = health
    server = ResidentLocalControlServer(host=SimpleNamespace(), inbox=SimpleNamespace(), state_dir=tmp_path,
        request_process_stop=lambda: None, started_at_ms=1, device_health_admission_provider=owner.new_work_admission)
    assert CONTROL_DEVICE_HEALTH_ADMISSION in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert server._dispatch(CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": "brain_invoke"})["admitted"] is True
    with pytest.raises(ValueError):
        server._dispatch(CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": "brain_invoke", "force": True})
    with pytest.raises(ValueError):
        server._dispatch(CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": "cleanup"})
    configure(health, "CRITICAL")
    calls = sensors.calls
    server.begin_shutdown()
    server.close()
    assert sensors.calls == calls


def test_owner_unavailable_and_delayed_reply_fail_closed(monkeypatch):
    monkeypatch.setattr(ResidentLocalControlClient, "request", lambda *a, **kw: {"ok": False, "reason": "offline"})
    with pytest.raises(DeviceHealthAdmissionError, match="HEALTH_OWNER_UNAVAILABLE"):
        require_device_health_admission(workload="training", device="cpu")
    response = {"schema": "device_health_new_work_admission_v0_1", "source": "DeviceHealthBodyService",
                "workload": "brain_invoke", "device": "", "admitted": True, "sampled_at_ms": 1, "expires_at_ms": 2}
    monkeypatch.setattr(ResidentLocalControlClient, "request", lambda *a, **kw: {"ok": True, "result": response})
    with pytest.raises(DeviceHealthAdmissionError, match="HEALTH_SENSOR_STALE"):
        require_device_health_admission(workload="brain_invoke")


def test_model_health_denial_is_not_sticky_warm_failure_and_close_bypasses(health):
    from automation_studio.approved_model_runtime_product import ApprovedYoloModelStackRuntime, ApprovedModelRuntimeError
    runtime = ApprovedYoloModelStackRuntime(models_by_observer={}, sessions_by_model_resource={}, observer_registry=None)
    future = Future()
    future.set_exception(ApprovedModelRuntimeError("HEALTH_STATE_HOT", "owner reason"))
    runtime.session_warm_futures["model"] = future
    runtime.summary()
    assert not runtime.session_warm_futures
    assert not runtime.warm_start_failures
    configure(health, "CRITICAL")
    from automation_studio.approved_model_runtime_product import MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
    runtime.residency_mode = MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
    runtime.session_factory = lambda **kwargs: None
    runtime.session_warm_executor = SimpleNamespace(submit=lambda *args: pytest.fail("Health must reject before queue"),
                                                   shutdown=lambda **kwargs: None)
    with pytest.raises(ApprovedModelRuntimeError, match="HEALTH_STATE_CRITICAL"):
        runtime.request_nonblocking_session(SimpleNamespace(model_id="model", device="0"))
    assert not runtime.session_warm_futures
    runtime.close()
    assert runtime.closed


@pytest.mark.parametrize("state", ["HOT", "CRITICAL", "COOLDOWN", "stale", "unsupported"])
def test_cancel_release_and_terminal_close_never_request_health(health, monkeypatch, state):
    from automation_studio.atomic_input_product import AtomicInputProductRuntime
    from automation_studio.brain_provider_host import BrainProviderHost
    from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
    from automation_studio.approved_model_runtime_product import ApprovedYoloModelStackRuntime, ApprovedModelRuntimeError
    configure(health, state)
    def forbidden(**kwargs):
        raise AssertionError("cleanup must bypass health admission")
    monkeypatch.setattr("automation_studio.device_health_admission.require_device_health_admission", forbidden)
    brain = BrainProviderHost((), device_health_service=health[0])
    assert brain.cancel_request("pending") is False
    assert brain.cancel_session("session") == 0
    goal = BoundedGoalModelProviderHost(())
    assert goal.cancel_run("run") == 0
    goal.finalize_run("run")
    atomic = AtomicInputProductRuntime(authorization=None, input_service=None, input_window_service=None,
        lease=None, lease_validator=None, now_ms=lambda: 1, backend_id="isolated")
    atomic.terminal_input_release_confirmed = False
    assert atomic.release_all("cancel") is False
    atomic.close()
    assert atomic.input_clean is True
    assert atomic.terminal_input_release_confirmed is False
    runtime = ApprovedYoloModelStackRuntime(models_by_observer={}, sessions_by_model_resource={}, observer_registry=None)
    pending = Future()
    pending.set_exception(ApprovedModelRuntimeError("HEALTH_STATE_HOT", "denied before issue"))
    runtime.session_warm_futures["model"] = pending
    runtime.close()
    assert runtime.closed and not runtime.session_warm_futures


def test_authenticated_health_read_uses_exact_owner_and_no_sampling(tmp_path):
    owner = DeviceHealthBodyService(providers=(Sensors(),))
    owner.sample_if_due(force=True)
    generation = owner.snapshot()["health_generation"]
    server = ResidentLocalControlServer(host=SimpleNamespace(), inbox=SimpleNamespace(), state_dir=tmp_path,
        request_process_stop=lambda: None, started_at_ms=1, device_health_admission_provider=owner.new_work_admission)
    server.start()
    try:
        response = ResidentLocalControlClient(tmp_path).request(CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": "training", "device": "cpu"})
        assert response["ok"] is True
        assert response["result"]["health_generation"] == generation
        assert response["result"]["admitted"] is True
        assert owner.snapshot()["health_generation"] == generation
        server.begin_shutdown()
        assert ResidentLocalControlClient(tmp_path).request(CONTROL_DEVICE_HEALTH_ADMISSION, {"workload": "training", "device": "cpu"})["ok"] is True
    finally:
        server.close()


def test_elevated_is_not_hot_and_cached_sessions_are_not_new_work(health, monkeypatch, tmp_path):
    from automation_studio.runtime_adapters.yolo_backend_registry import UltralyticsYOLOAdapter
    owner, sensors, clock = health
    sensors.temp = 78
    for _ in range(2):
        clock[0] += 250
        owner.sample_if_due(force=True)
    assert owner.snapshot()["state"] == "ELEVATED"
    assert owner.new_work_admission(workload="model_materialization", device="0")["admitted"] is True
    adapter = UltralyticsYOLOAdapter()
    path = tmp_path / "model.pt"
    existing = object()
    adapter._models[(str(path.resolve()), "0")] = existing
    def forbidden(**kwargs):
        raise AssertionError("cache hits must not be health-admitted again")
    monkeypatch.setattr("automation_studio.device_health_admission.require_device_health_admission", forbidden)
    configure(health, "CRITICAL")
    assert adapter._load_model(path, "0") == (existing, True)


def test_unmatched_ipc_workload_identity_is_rejected(monkeypatch):
    now = int(time.time() * 1000)
    response = {"schema": "device_health_new_work_admission_v0_1", "source": "DeviceHealthBodyService",
                "workload": "training", "device": "cpu", "admitted": True,
                "sampled_at_ms": now, "expires_at_ms": now + 1000}
    monkeypatch.setattr(ResidentLocalControlClient, "request", lambda *a, **kw: {"ok": True, "result": response})
    with pytest.raises(DeviceHealthAdmissionError, match="HEALTH_ADMISSION_IDENTITY_INVALID"):
        require_device_health_admission(workload="brain_invoke")
