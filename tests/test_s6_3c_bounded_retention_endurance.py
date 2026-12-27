from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import threading

import automation_studio.device_health_body as health_module
from automation_studio.brain_active_perception import BrainActivePerceptionCoordinator
from automation_studio.brain_task_session import (
    DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT,
    BrainTaskKernel,
)
from automation_studio.brain_tool_workspace_capability import BrainToolWorkspaceCapabilityBus
from automation_studio.device_health_body import DeviceHealthBodyService
from automation_studio.live_control_diagnostics_artifact import (
    write_live_control_diagnostics_artifact,
)
from automation_studio.native_dxgi_gpu_surface import (
    CAPTURE_TIMING_WINDOW_SIZE,
    NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.native_wgc_gpu_surface import (
    CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.resident_brain_controlled_workspace import (
    ResidentBrainControlledWorkspaceService,
)
from automation_studio.resident_brain_minimal_body import ResidentBrainMinimalBodyService


REGRESSION_META = {
    "tiers": ("focused", "s6_3c"),
    "area": "bounded_retention_runtime_endurance",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _HealthProvider:
    provider_id = "s6.3c.fake"

    def sample(self, *, now_ms: int):
        return {
            "schema": "device_telemetry_provider_snapshot_v0_1",
            "provider_id": self.provider_id,
            "provider_state": "OK",
            "source_generation": now_ms,
            "sampled_at_ms": now_ms,
            "components": [],
            "error": "",
            "read_only": True,
        }


class _IdleSupervisor:
    @staticmethod
    def active_count() -> int:
        return 0


def test_brain_task_kernel_terminal_retention_is_bounded_over_many_sessions() -> None:
    kernel = BrainTaskKernel()
    for index in range(DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT + 24):
        session = kernel.create_session(
            session_id=f"retention.session.{index}",
            goal_ref="goal:retention",
            goal_summary="bounded terminal retention",
            now_ms=1_000 + index * 10,
        )
        kernel.checkpoint(session.session_id, now_ms=1_001 + index * 10)
        kernel.cancel(session.session_id, now_ms=1_002 + index * 10)
        retired = kernel.retire_terminal_session(session.session_id)
        assert retired["checkpoint_records_released"] == 1

    info = kernel.diagnostics()
    assert info["session_count"] == 0
    assert info["checkpoint_count"] == 0
    assert info["retired_session_count"] == DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT + 24
    assert info["retained_terminal_summary_count"] == DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT
    assert info["retired_session_summary_limit"] == DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT


def test_session_scoped_body_and_capability_ledgers_release_only_target_session() -> None:
    minimal = object.__new__(ResidentBrainMinimalBodyService)
    minimal._issued_resources = {"old": {"res.a", "res.b"}, "keep": {"res.keep"}}
    minimal._resource_issuance_lineage = {"old": {"res.a": {}}, "keep": {"res.keep": {}}}
    minimal._issued_source_versions = {"old": {"res.a": {}}, "keep": {"res.keep": {}}}
    minimal._released_session_count = 0
    minimal._released_resource_ref_count = 0
    assert minimal.release_session("old")["released_resource_ref_count"] == 2
    assert "old" not in minimal._issued_resources
    assert minimal._issued_resources["keep"] == {"res.keep"}

    controlled = object.__new__(ResidentBrainControlledWorkspaceService)
    controlled._state_lock = threading.RLock()
    controlled._active_task_pids = set()
    controlled._issued_logs = {"old": {"log": Path("x")}, "keep": {"keep": Path("y")}}
    controlled._issued_log_lineage = {"old": {"log": {}}, "keep": {"keep": {}}}
    controlled._issued_task_refs = {"old": {"task"}, "keep": {"keep"}}
    controlled._issued_task_ref_lineage = {"old": {"task": {}}, "keep": {"keep": {}}}
    controlled._issued_edit_source_versions = {"old": {"res": {}}, "keep": {"res": {}}}
    controlled._latest_task_run_by_session_task = {"old": {"task": {}}, "keep": {"keep": {}}}
    controlled._released_session_count = 0
    controlled._released_session_ref_count = 0
    controlled.release_session("old")
    assert "old" not in controlled._issued_task_refs
    assert "keep" in controlled._issued_task_refs

    for cls in (BrainActivePerceptionCoordinator, BrainToolWorkspaceCapabilityBus):
        owner = object.__new__(cls)
        owner._operation_supervisor = _IdleSupervisor()
        owner._plans = {
            "old.plan": SimpleNamespace(session_id="old"),
            "keep.plan": SimpleNamespace(session_id="keep"),
        }
        owner._work_plan = {
            ("old", "work"): "old.plan",
            ("keep", "work"): "keep.plan",
        }
        owner._consumed_plans = {"old.plan", "keep.plan"}
        owner._results = {"old": [(object(), ())], "keep": [(object(), ())]}
        owner._released_session_count = 0
        owner._released_plan_count = 0
        owner._released_result_count = 0
        result = owner.release_session("old")
        assert result["released_plan_count"] == 1
        assert "old.plan" not in owner._plans
        assert "keep.plan" in owner._plans
        assert "old" not in owner._results
        assert "keep" in owner._results


def test_capture_diagnostic_windows_remain_bounded_under_long_sample_stream() -> None:
    dxgi = NativeDxgiGpuSurfaceProvider(profile=NativeDxgiGpuSurfaceProfile())
    for index in range(CAPTURE_TIMING_WINDOW_SIZE * 5):
        dxgi._capture_wait_ms_samples.append(float(index))
        dxgi._capture_wait_sample_total += 1
    assert len(dxgi._capture_wait_ms_samples) == CAPTURE_TIMING_WINDOW_SIZE
    assert dxgi.summary()["capture_wait_sample_total"] == CAPTURE_TIMING_WINDOW_SIZE * 5

    wgc = NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(),
        window_hwnd=1,
    )
    wgc._capture_stage_diagnostics_enabled = True
    for index in range(CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE * 5):
        wgc._capture_wait_ms_samples.append(float(index))
        wgc._capture_idle_wait_ms_samples.append(float(index))
        wgc._capture_wait_sample_total += 1
        wgc._capture_idle_wait_sample_total += 1
    assert len(wgc._capture_wait_ms_samples) == CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE
    assert len(wgc._capture_idle_wait_ms_samples) == CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE
    info = wgc.summary()["capture_stage_diagnostics"]
    assert info["capture_wait_sample_total"] == CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE * 5
    assert info["capture_idle_wait_sample_total"] == CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE * 5


def test_device_health_transition_jsonl_rotates_without_new_scheduler(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(health_module, "DEFAULT_EVENT_LOG_MAX_BYTES", 512)
    monkeypatch.setattr(health_module, "DEFAULT_EVENT_LOG_ARCHIVE_COUNT", 2)
    event_log = tmp_path / "device_health" / "events.jsonl"
    service = DeviceHealthBodyService(
        providers=(_HealthProvider(),),
        event_log_path=event_log,
        now_ms=lambda: 1_000,
    )
    for index in range(40):
        service._generation = index + 1
        service._last_sampled_at_ms = 1_000 + index
        service._record_transition(
            "HEALTHY",
            "ELEVATED" if index % 2 else "HEALTHY",
            now=2_000 + index,
            reasons=(f"RETENTION_{index}_" + "x" * 100,),
        )
    files = sorted(event_log.parent.glob("events.jsonl*"))
    assert event_log.is_file()
    assert len(files) <= 3
    info = service.diagnostics()
    assert info["background_thread_present"] is False
    assert info["hidden_scheduler_present"] is False


def test_live_control_terminal_diagnostics_prune_to_explicit_quota(tmp_path: Path) -> None:
    root = tmp_path / "live_control_timing"
    latest = None
    for index in range(12):
        latest = write_live_control_diagnostics_artifact(
            run_id=f"retention-{index:02d}",
            service_diagnostics={"payload": "x" * 128, "index": index},
            output_root=root,
            retention_max_files=4,
            retention_max_total_bytes=64 * 1024,
            retention_max_age_seconds=24 * 60 * 60,
        )
    files = sorted(root.glob("*_service_diagnostics.json"))
    assert latest is not None and latest.exists()
    assert len(files) <= 4
    assert not list(root.glob("*.tmp"))


def test_retention_source_keeps_ui_and_lifecycle_on_existing_owners() -> None:
    root = Path(__file__).resolve().parents[1]
    conversation = (
        root / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    lifecycle = (
        root / "automation_studio" / "resident_brain_lifecycle.py"
    ).read_text(encoding="utf-8")
    assert "setMaximumBlockCount(MAX_UI_TRANSCRIPT_BLOCKS)" in conversation
    assert "_retire_previous_session_state()" in lifecycle
    assert "self._kernel.retire_terminal_session(previous_session_id)" in lifecycle
