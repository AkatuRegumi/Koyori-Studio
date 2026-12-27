from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_HOST_PROTOCOL,
    NativeWgcGpuSurfaceError,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.native_wgc_gpu_surface_g2 import (
    DeterministicNativeWgcGpuHostTransport,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_screen_capture import build_synthetic_screen_frame
from automation_studio.runtime_plan.models import (
    RuntimeEdge,
    RuntimeInputBinding,
    RuntimeNode,
    RuntimePlan,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.scene_state_source import SCENE_STATE_SOURCE_OP
from automation_studio.unified_perception import (
    FRAME_PROBE_ONLY_MODE,
    UnifiedPerceptionSceneSource,
)

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = ROOT / "examples/control_observatory_mouse_reaction_v4332_hotfix9_wgc_idle_terminal_repair.blueprint_v2.json"


class _TimeoutAfterFramesTransport(DeterministicNativeWgcGpuHostTransport):
    def __init__(self, successful_frames: int) -> None:
        super().__init__()
        self.successful_frames = int(successful_frames)

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        if str(payload.get("command", "") or "") == "next_frame" and self.frame_id >= self.successful_frames:
            del timeout_ms
            return {
                "request_id": str(payload.get("request_id", "") or "deterministic-request"),
                "ok": False,
                "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                "error_code": "NATIVE_WGC_GPU_FRAME_TIMEOUT",
                "error": "no frame newer than after_frame_id before wait timeout",
            }
        return super().request(payload, timeout_ms=timeout_ms)


class _OneIdleThenResumeTransport(DeterministicNativeWgcGpuHostTransport):
    def __init__(self) -> None:
        super().__init__()
        self.next_frame_calls = 0

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        if str(payload.get("command", "") or "") == "next_frame":
            self.next_frame_calls += 1
            if self.next_frame_calls == 2:
                del timeout_ms
                return {
                    "request_id": str(payload.get("request_id", "") or "deterministic-request"),
                    "ok": False,
                    "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                    "error_code": "NATIVE_WGC_GPU_FRAME_TIMEOUT",
                    "error": "bounded idle between two real frames",
                }
        return super().request(payload, timeout_ms=timeout_ms)


def _native_provider(successful_frames: int) -> NativeWgcGpuSurfaceProvider:
    return NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(
            first_frame_timeout_ms=5000.0,
            max_frame_wait_ms=750.0,
            command_timeout_ms=6500.0,
        ),
        window_hwnd=0xA004,
        window_title="WGC transient idle test",
        client=NativeWgcGpuSurfaceHostClient(
            transport=_TimeoutAfterFramesTransport(successful_frames)
        ),
    )


def test_native_wgc_only_maps_post_first_frame_timeout_to_transient_idle() -> None:
    provider = _native_provider(successful_frames=1)
    frame = provider.capture_frame(frame_id=1)
    assert frame.frame_id == 1

    with pytest.raises(CaptureProviderTransientIdle) as idle:
        provider.capture_frame(frame_id=2)
    assert idle.value.reason == "capture_provider_no_new_frame"
    assert idle.value.provider_id == "native_wgc_gpu_surface"
    assert idle.value.wait_timeout_ms == 750.0

    summary = provider.summary()
    assert summary["returned_count"] == 1
    assert summary["transient_idle_count"] == 1
    assert summary["last_transient_idle_reason"] == "NATIVE_WGC_GPU_FRAME_TIMEOUT"
    assert summary["last_error"] == ""
    provider.close()


def test_native_wgc_can_resume_with_a_new_frame_after_transient_idle() -> None:
    transport = _OneIdleThenResumeTransport()
    provider = NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(max_frame_wait_ms=750.0),
        window_hwnd=0xA005,
        window_title="WGC idle resume test",
        client=NativeWgcGpuSurfaceHostClient(transport=transport),
    )
    first = provider.capture_frame(frame_id=1)
    with pytest.raises(CaptureProviderTransientIdle):
        provider.capture_frame(frame_id=2)
    resumed = provider.capture_frame(frame_id=3)

    assert first.frame_id == 1
    assert resumed.frame_id == 3
    assert resumed.metadata["host_frame_id"] == 2
    summary = provider.summary()
    assert summary["returned_count"] == 2
    assert summary["transient_idle_count"] == 1
    assert summary["last_error"] == ""
    provider.close()
    assert len(transport.released) == 2


def test_native_wgc_first_frame_timeout_remains_a_fatal_capture_error() -> None:
    provider = _native_provider(successful_frames=0)
    with pytest.raises(NativeWgcGpuSurfaceError) as failure:
        provider.capture_frame(frame_id=1)
    assert failure.value.code == "NATIVE_WGC_GPU_FRAME_TIMEOUT"
    summary = provider.summary()
    assert summary["returned_count"] == 0
    assert summary["transient_idle_count"] == 0
    assert "NATIVE_WGC_GPU_FRAME_TIMEOUT" in summary["last_error"]
    provider.close()


def test_capture_session_projects_transient_idle_without_fault_or_synthetic_frame() -> None:
    def idle_provider(**_kwargs: Any):
        raise CaptureProviderTransientIdle(
            "capture_provider_no_new_frame",
            "static event-driven source",
            provider_id="event_driven_test",
            wait_timeout_ms=750.0,
        )

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="event_driven_test",
            max_age_ms=1800.0,
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
            allow_synthetic_fallback=False,
        ),
        capture_provider=idle_provider,
    )
    session.start()
    event = session.capture_once()
    summary = session.summary()

    assert event.ok is True
    assert event.event == "capture_idle"
    assert event.frame_id is None
    assert event.reason == "capture_provider_no_new_frame"
    assert session.status == "running"
    assert summary["transient_idle_count"] == 1
    assert summary["source_generation"] == 1
    assert summary["generation_transition_count"] == 0
    assert summary["bus_stats"]["publish_count"] == 0
    assert summary["active_lease_count"] == 0
    session.stop()


def test_unified_perception_idle_cycle_commits_fresh_targetless_state_without_lease_reuse() -> None:
    calls = {"count": 0}

    def provider(*, frame_id: int, region: Any = None):
        del region
        calls["count"] += 1
        if calls["count"] == 1:
            frame = build_synthetic_screen_frame(frame_id=frame_id, width=64, height=48)
            return frame
        raise CaptureProviderTransientIdle(
            "capture_provider_no_new_frame",
            "static source",
            provider_id="event_driven_test",
            wait_timeout_ms=750.0,
        )

    source = UnifiedPerceptionSceneSource(
        profile={
            "schema_version": "unified_perception_profile_v0_2",
            "source_id": "transient-idle-test",
            "observation_mode": FRAME_PROBE_ONLY_MODE,
            "coordinate_space": "screen",
            "frame_max_age_ms": 1800,
            "event_ttl_ms": 1800,
            "state_ttl_ms": 1800,
            "observers": [],
        },
        capture_provider=provider,
        run_id="transient-idle-test-run",
        backend_id="event_driven_test",
    )
    try:
        first = source.provider()
        assert first["ok"] is True
        assert source.capture_session.summary()["lease_acquire_count"] == 1

        idle = source.provider()
        scene = idle["scene_state"]
        perception = scene["perception"]
        summary = source.capture_session.summary()

        assert idle["ok"] is True
        assert scene["fresh"] is True
        assert scene["frame_id"] == ""
        assert scene["perception"]["last_successful_frame_id"] == "1"
        assert "target_visible" not in scene["navigation"]
        assert scene["navigation"]["target_position"] is None
        assert scene["evidence_ids"] == []
        assert perception["capture_idle"] is True
        assert perception["source_frame_reused"] is False
        assert perception["action_target_admissible"] is False
        assert perception["frame_manifest"] == {}
        assert source.last_cycle["lease_acquire_count_this_cycle"] == 0
        assert summary["lease_acquire_count"] == 1
        assert summary["lease_release_count"] == 1
        assert summary["active_lease_count"] == 0
    finally:
        source.close()


def test_target_from_scene_state_removes_prior_dynamic_target_when_idle_state_has_no_target() -> None:
    scene_binding = RuntimeInputBinding(
        port="scene_state",
        source_node="scene",
        source_port="scene_state",
        source_type="data",
        edge_id="d_scene_target",
    )
    plan = RuntimePlan(
        project_name="transient idle stale target test",
        entry_node="scene",
        nodes=[
            RuntimeNode(
                id="scene",
                op=SCENE_STATE_SOURCE_OP,
                params={"source_id": "scene", "required_fresh": True},
            ),
            RuntimeNode(
                id="target",
                op="target_from_scene_state",
                params={
                    "navigation_path": "navigation.target_position",
                    "require_visible": True,
                    "require_fresh": True,
                },
                input_bindings={"scene_state": scene_binding},
            ),
            RuntimeNode(id="done", op="log", params={"message": "done"}),
        ],
        edges=[
            RuntimeEdge("e_scene_target", "exec", "scene", "success", "target", "exec_in"),
            RuntimeEdge("e_target_scene", "exec", "target", "success", "scene", "exec_in"),
            RuntimeEdge("e_target_done", "exec", "target", "failure", "done", "exec_in"),
            RuntimeEdge("d_scene_target", "data", "scene", "scene_state", "target", "scene_state"),
        ],
    )
    states = iter(
        [
            {
                "ok": True,
                "scene_state": {
                    "fresh": True,
                    "frame_id": "1",
                    "coordinate_space": "window_client",
                    "navigation": {
                        "target_visible": True,
                        "target_position": {"x": 12, "y": 34},
                    },
                    "perception": {"frame_manifest": {"frame_id": 1}},
                },
            },
            {
                "ok": True,
                "scene_state": {
                    "fresh": True,
                    "frame_id": "1",
                    "coordinate_space": "window_client",
                    "navigation": {
                        "target_visible": False,
                        "target_position": None,
                    },
                    "perception": {
                        "capture_idle": True,
                        "source_frame_reused": False,
                        "action_target_admissible": False,
                        "frame_manifest": {},
                    },
                },
            },
        ]
    )

    def scene_provider(**_kwargs: Any) -> dict[str, Any]:
        return next(states)

    result = run_minimal_runtime_plan(plan, max_steps=10, scene_state_provider=scene_provider)
    assert result.ok is True
    assert result.visited == ["scene", "target", "scene", "target", "done"]
    assert result.data_outputs["target"]["target"] is None
    assert "target" not in result.action_targets


def test_explicit_terminal_failure_node_produces_failed_runtime_result() -> None:
    plan = RuntimePlan(
        project_name="explicit terminal failure test",
        entry_node="failed",
        nodes=[
            RuntimeNode(
                id="failed",
                op="terminal_fail",
                params={"reason": "EXPECTED_EXPLICIT_TERMINAL_FAILURE"},
            )
        ],
    )
    events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        plan,
        runtime_event_callback=lambda event: events.append(dict(event)),
    )
    assert result.ok is False
    assert result.error == "EXPECTED_EXPLICIT_TERMINAL_FAILURE"
    assert result.visited == ["failed"]
    assert result.trace[-1].outcome == "failure"
    assert any(item.get("event") == "explicit_terminal_failure" for item in events)


def test_repaired_mouse_reaction_blueprint_compiles_with_formal_failure_terminal() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(BLUEPRINT),
        default_registry(),
        source_path=BLUEPRINT,
    )
    nodes = {node.id: node for node in plan.nodes}
    assert nodes["failed"].op == "terminal_fail"
    assert nodes["failed"].params["reason"] == "CONTROL_OBSERVATORY_MOUSE_REACTION_FAILED_CLOSED"
    assert any(resource.resource_type == "window_binding" for resource in plan.resources)
    assert plan.settings["real_input"] is True
