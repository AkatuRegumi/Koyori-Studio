from __future__ import annotations

import ast
from pathlib import Path
import threading
import time
from typing import Any

import pytest

from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.explicit_wgc_window_capture_product_v4244 import V4244_WGC_PROJECT, _fake_environment
from automation_studio.resident_application_host import (
    HOST_OBSERVATION_HANDOFF_FAILED,
    HOST_STATE_IDLE,
    HOST_STATE_RUNNING,
    ResidentApplicationHost,
)
from automation_studio.resident_environment_context import (
    MINIMUM_LOW_FREQUENCY_INTERVAL_MS,
    OBSERVATION_DEFERRED_ACTIVE_TASK,
    OBSERVATION_LOW_FREQUENCY_RUNNING,
    OBSERVATION_SESSION_STOP_TIMEOUT,
    OBSERVATION_MODE_ACTIVE_TASK,
    OBSERVATION_MODE_DISABLED,
    OBSERVATION_MODE_LOW_FREQUENCY,
    OBSERVATION_MODE_ON_DEMAND,
    OBSERVATION_OK,
    ResidentEnvironmentContext,
)

ROOT = Path(__file__).resolve().parents[1]
MINIMAL_PROJECT = ROOT / V4254_MINIMAL_PROJECT


class _FakeObservationRuntime:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.count = 0
        self.closed = False
        self.close_reasons: list[str] = []

    @property
    def scene_state_provider(self):
        def _provider() -> dict[str, Any]:
            if self.closed:
                raise RuntimeError("capture after close")
            self.count += 1
            return {
                "ok": True,
                "scene_state": {
                    "session_id": self.session_id,
                    "sequence": self.count,
                    "perception": {"frame_manifest": {"backend_id": "mss_window_client"}},
                    "fresh": True,
                },
            }
        return _provider

    def close(self, reason: str = "") -> None:
        self.closed = True
        self.close_reasons.append(reason)

    def summary(self) -> dict[str, Any]:
        return {
            "closed": self.closed,
            "active_lease_count": 0,
            "session_id": self.session_id,
            "count": self.count,
        }


class _FakeSessionFactory:
    def __init__(self) -> None:
        self.created: list[_FakeObservationRuntime] = []
        self.paths: list[Path] = []
        self.lock = threading.Lock()

    def __call__(self, path: Path, session_id: str) -> _FakeObservationRuntime:
        runtime = _FakeObservationRuntime(session_id)
        with self.lock:
            self.paths.append(path)
            self.created.append(runtime)
        return runtime


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached before timeout")


def _wait_host(host: ResidentApplicationHost, states: set[str], timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    last = host.health()
    while time.monotonic() < deadline:
        last = host.health()
        if last.state in states:
            return last
        time.sleep(0.005)
    raise AssertionError(f"host did not reach {states}; last={last.to_dict()}")


def test_practice_observer_is_scoped_and_invalidated_by_source_change(tmp_path):
    from automation_studio.resident_environment_context import practice_observation_session
    source = tmp_path / "source.blueprint_v2.json"
    source.write_bytes(MINIMAL_PROJECT.read_bytes())
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=source)
    with practice_observation_session():
        a = context.observe_fresh_once()
        context.enter_active_task()
        assert not context.observe_fresh_once().ok
        context.exit_active_task()
        b = context.observe_fresh_once()
        assert a.ok and b.ok and a.observation_session_id == b.observation_session_id
        assert factory.created[0].count == 2
        assert not factory.created[0].closed
        source.write_bytes(source.read_bytes() + b" ")
        c = context.observe_fresh_once()
        assert c.ok and c.observation_session_id != a.observation_session_id
        assert factory.created[0].closed
    assert factory.created[1].closed
    context.close()


def test_phase15e_on_demand_materializes_fresh_session_per_observation_and_closes_it() -> None:
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    configured = context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=MINIMAL_PROJECT)
    assert configured.configured_mode == OBSERVATION_MODE_ON_DEMAND
    assert configured.active_observation_session_id == ""

    first = context.observe_once()
    second = context.observe_once()

    assert first.ok is True and first.reason == OBSERVATION_OK
    assert second.ok is True and second.reason == OBSERVATION_OK
    assert first.observation_session_id != second.observation_session_id
    assert [runtime.closed for runtime in factory.created] == [True, True]
    assert first.session_summary["active_lease_count"] == 0
    assert second.session_summary["active_lease_count"] == 0
    assert context.snapshot().active_observation_session_id == ""
    assert context.snapshot().observation_count == 2
    context.close()


def test_phase15e_low_frequency_is_bounded_and_yields_to_active_task_with_fresh_restart_session() -> None:
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=20,
    )
    configured = context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=1,
    )
    assert configured.low_frequency_interval_ms == 20
    _wait_until(lambda: context.snapshot().observation_count >= 2)
    before = context.snapshot()
    assert before.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
    assert before.observation_thread_alive is True
    first_session = before.active_observation_session_id
    assert first_session

    during = context.enter_active_task()
    assert during.effective_mode == OBSERVATION_MODE_ACTIVE_TASK
    assert during.observation_thread_alive is False
    assert during.active_observation_session_id == ""
    assert factory.created[0].closed is True
    deferred = context.observe_once()
    assert deferred.ok is False
    assert deferred.reason == OBSERVATION_DEFERRED_ACTIVE_TASK

    context.exit_active_task()
    _wait_until(lambda: len(factory.created) >= 2 and context.snapshot().observation_count >= 3)
    after = context.snapshot()
    assert after.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
    assert after.active_observation_session_id
    assert after.active_observation_session_id != first_session
    assert after.reuses_previous_run_capture is False
    assert after.reuses_previous_run_framebus is False
    assert after.reuses_previous_run_framelease is False
    context.close()
    assert all(runtime.closed for runtime in factory.created)


def test_phase15e_low_frequency_observe_once_is_non_capture_snapshot_not_second_producer() -> None:
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory, minimum_low_frequency_interval_ms=10)
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    _wait_until(lambda: context.snapshot().observation_count >= 1)
    created_before = len(factory.created)
    result = context.observe_once()
    assert result.reason == OBSERVATION_LOW_FREQUENCY_RUNNING
    assert len(factory.created) == created_before == 1
    context.close()


def test_on_demand_reuses_definition_not_frame_and_recompiles_changed_bytes(tmp_path, monkeypatch):
    import automation_studio.resident_environment_context as owner
    window, wgc, _ = _fake_environment()
    context = ResidentEnvironmentContext(capture_window_service=window, windows_capture_module=wgc)
    source = tmp_path / "source.blueprint_v2.json"
    source.write_bytes((ROOT / V4244_WGC_PROJECT).read_bytes())
    context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=source)
    compile_plan = owner.compile_blueprint_v2_to_runtime_plan
    calls = []

    def count_compile(*args, **kwargs):
        calls.append(1)
        return compile_plan(*args, **kwargs)

    monkeypatch.setattr(owner, "compile_blueprint_v2_to_runtime_plan", count_compile)
    try:
        first, second = context.observe_once(), context.observe_once()
        assert first.ok and second.ok and len(calls) == 1
        assert first.observation_session_id != second.observation_session_id
        assert first.session_summary["closed"] and second.session_summary["closed"]
        source.write_bytes(source.read_bytes() + b" ")
        assert context.observe_once().ok and len(calls) == 2
    finally:
        context.close()


def test_phase15e_default_product_materialization_uses_saved_blueprint_standard_compiler_and_existing_capture_boundary() -> None:
    window_service, wgc_module, _mss = _fake_environment()
    context = ResidentEnvironmentContext(
        capture_window_service=window_service,
        windows_capture_module=wgc_module,
    )
    context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=ROOT / V4244_WGC_PROJECT,
    )
    result = context.observe_once()
    assert result.ok is True, result.to_dict()
    assert result.scene_state.get("fresh") is True
    assert result.session_summary.get("closed") is True
    perception = dict(result.session_summary.get("perception", {}) or {})
    assert int(perception.get("active_lease_count", -1)) == 0
    assert result.session_summary.get("real_input") is False
    assert context.snapshot().active_observation_session_id == ""
    context.close()


def test_phase15e_host_yields_resident_low_frequency_observation_before_canonical_run_and_restarts_fresh_after_terminal() -> None:
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory, minimum_low_frequency_interval_ms=10)
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, environment_context=context)
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    _wait_until(lambda: host.environment_snapshot().observation_count >= 1)
    first_session = host.environment_snapshot().active_observation_session_id

    submission = host.submit(CanonicalApplicationRunRequest(
        project_path=MINIMAL_PROJECT,
        execution_mode="dry_run",
        requested_run_id="phase15e_host_handoff",
        skip_wait=False,
        max_steps=32,
        source_surface="phase15e_test",
    ))
    assert submission.accepted is True
    running = _wait_host(host, {HOST_STATE_RUNNING})
    resident = running.resident_observation
    assert resident["effective_mode"] == OBSERVATION_MODE_ACTIVE_TASK
    assert resident["observation_thread_alive"] is False
    assert resident["active_observation_session_id"] == ""
    assert factory.created[0].closed is True

    host.command(submission.run_id, "cancel", reason="phase15e handoff proof")
    _wait_host(host, {HOST_STATE_IDLE})
    _wait_until(lambda: len(factory.created) >= 2 and bool(host.environment_snapshot().active_observation_session_id))
    after = host.environment_snapshot()
    assert after.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
    assert after.active_observation_session_id != first_session
    host.shutdown()
    assert all(runtime.closed for runtime in factory.created)



class _BlockingObservationRuntime(_FakeObservationRuntime):
    def __init__(self, session_id: str, started: threading.Event, release: threading.Event) -> None:
        super().__init__(session_id)
        self.started = started
        self.release = release

    @property
    def scene_state_provider(self):
        def _provider() -> dict[str, Any]:
            self.started.set()
            self.release.wait(timeout=2.0)
            return {"ok": True, "scene_state": {"session_id": self.session_id, "fresh": True}}
        return _provider


def test_phase15e_active_task_handoff_fails_closed_if_resident_observation_cannot_quiesce() -> None:
    started = threading.Event()
    release = threading.Event()
    created: list[_BlockingObservationRuntime] = []

    def factory(path: Path, session_id: str) -> _BlockingObservationRuntime:
        del path
        runtime = _BlockingObservationRuntime(session_id, started, release)
        created.append(runtime)
        return runtime

    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=10,
        worker_stop_timeout_s=0.05,
    )
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        environment_context=context,
    )
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    assert started.wait(timeout=1.0)

    rejected = host.submit(CanonicalApplicationRunRequest(
        project_path=MINIMAL_PROJECT,
        execution_mode="dry_run",
        requested_run_id="phase15e_stop_timeout",
        skip_wait=True,
        max_steps=32,
        source_surface="phase15e_test",
    ))
    assert rejected.accepted is False
    assert rejected.reason == HOST_OBSERVATION_HANDOFF_FAILED
    assert OBSERVATION_SESSION_STOP_TIMEOUT in host.health().last_error
    assert host._application_service.active_run_ids() == ()

    release.set()
    _wait_until(lambda: not context.snapshot().observation_thread_alive)
    host.shutdown()


def test_phase15e_modes_are_explicit_and_active_task_is_not_user_persistent_configuration() -> None:
    context = ResidentEnvironmentContext(session_factory=_FakeSessionFactory())
    assert context.snapshot().configured_mode == OBSERVATION_MODE_DISABLED
    assert context.snapshot().low_frequency_interval_ms >= MINIMUM_LOW_FREQUENCY_INTERVAL_MS
    with pytest.raises(ValueError):
        context.configure(mode=OBSERVATION_MODE_ACTIVE_TASK, source_blueprint_path=MINIMAL_PROJECT)
    with pytest.raises(ValueError):
        context.configure(mode="FAST_60FPS", source_blueprint_path=MINIMAL_PROJECT)
    context.close()


def test_phase15e_source_has_no_runner_input_or_previous_run_runtime_adoption_path() -> None:
    source_path = ROOT / "automation_studio" / "resident_environment_context.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
            imported_names.update(alias.name for alias in node.names)

    assert not any(module.endswith("runtime_plan.runner") for module in imported_modules)
    assert "RuntimeServiceBundle" not in imported_names
    assert "InputService" not in imported_names
    assert "run_saved_blueprint_product" not in imported_names
    assert "run_compiled_blueprint_product" not in imported_names
    assert "CanonicalApplicationRunService" not in imported_names
    assert "FrameLease" not in imported_names
    assert "InputOwnership" not in imported_names
    assert "24/7" not in source


def test_phase15e_low_frequency_fresh_once_reuses_existing_session_and_performs_one_provider_cycle() -> None:
    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory, minimum_low_frequency_interval_ms=10)
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=500,
    )
    _wait_until(lambda: context.snapshot().observation_count >= 1 and bool(context.snapshot().active_observation_session_id))
    created_before = len(factory.created)
    runtime = factory.created[0]
    count_before = runtime.count
    result = context.observe_fresh_once()
    assert result.ok is True
    assert result.reason == "OBSERVATION_FRESH_CYCLE_OK"
    assert len(factory.created) == created_before == 1
    assert runtime.count >= count_before + 1
    assert result.session_summary["reused_existing_observation_session"] is True
    assert result.session_summary["second_capture_producer"] is False
    assert result.scene_state["fresh"] is True
    context.close()


def test_phase15e_exit_active_task_waits_boundedly_for_restarted_low_frequency_session_readiness() -> None:
    class _DelayedRestartSessionFactory(_FakeSessionFactory):
        def __init__(self) -> None:
            super().__init__()
            self.call_count = 0
            self.second_materialization_started = threading.Event()

        def __call__(self, path: Path, session_id: str) -> _FakeObservationRuntime:
            with self.lock:
                self.call_count += 1
                call_index = self.call_count
            if call_index == 2:
                self.second_materialization_started.set()
                time.sleep(0.05)
            return super().__call__(path, session_id)

    factory = _DelayedRestartSessionFactory()
    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=10,
        worker_stop_timeout_s=0.5,
    )
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=500,
    )
    _wait_until(lambda: context.snapshot().observation_count >= 1)
    first_session = context.snapshot().active_observation_session_id
    assert first_session

    context.enter_active_task()
    assert context.snapshot().active_observation_session_id == ""

    started_at = time.monotonic()
    resumed = context.exit_active_task()
    elapsed = time.monotonic() - started_at

    assert factory.second_materialization_started.is_set()
    assert elapsed >= 0.04, "exit_active_task must not report resumed before the restarted session is published"
    assert resumed.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
    assert resumed.active_observation_session_id
    assert resumed.active_observation_session_id != first_session
    assert len(factory.created) == 2

    fresh = context.observe_fresh_once()
    assert fresh.ok is True
    assert fresh.reason == "OBSERVATION_FRESH_CYCLE_OK"
    assert fresh.observation_session_id == resumed.active_observation_session_id
    assert fresh.session_summary["reused_existing_observation_session"] is True
    assert fresh.session_summary["second_capture_producer"] is False
    assert len(factory.created) == 2, "readiness handoff must not create a second observation producer"
    context.close()
