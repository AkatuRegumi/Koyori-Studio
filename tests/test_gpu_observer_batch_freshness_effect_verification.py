from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from automation_studio.action_effect_verification import (
    ACTION_EFFECT_VERIFICATION_CONTRACT,
    evaluate_action_effect,
)
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
    dispatch_provider_gpu_color_batch,
)
from automation_studio.observation_barrier import OBSERVATION_BARRIER_CONTRACT, ObservationBarrierRequest
from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry

ROOT = Path(__file__).resolve().parents[1]

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "gpu_observer_batch_freshness_effect_verification",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _NativeError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class _BatchRegionClient:
    error_type = _NativeError
    host_session_id = "session:batch"

    def __init__(self, boxes_by_rgb: dict[tuple[int, int, int], list[tuple[int, int, int, int]]]) -> None:
        self.boxes_by_rgb = boxes_by_rgb
        self.batch_calls: list[list[dict[str, Any]]] = []
        self.single_call_count = 0

    def observe_color_region(self, **_kwargs: Any) -> dict[str, Any]:
        self.single_call_count += 1
        raise AssertionError("batch-capable client must not use the scalar command")

    def observe_color_regions_batch(
        self,
        *,
        surface_token: str,
        requests: list[dict[str, Any]],
        timeout_ms: float,
    ) -> list[dict[str, Any]]:
        del timeout_ms
        assert surface_token == "surface:batch"
        self.batch_calls.append([dict(item) for item in requests])
        return [self._observe(surface_token, request) for request in requests]

    def _observe(self, surface_token: str, request: dict[str, Any]) -> dict[str, Any]:
        target_rgb = tuple(int(v) for v in request["target_rgb"])
        left, top, width, height = (int(v) for v in request["region"])
        right, bottom = left + width, top + height
        intersections: list[tuple[int, int, int, int]] = []
        for x, y, box_width, box_height in self.boxes_by_rgb.get(target_rgb, []):
            x0, y0 = max(left, x), max(top, y)
            x1, y1 = min(right, x + box_width), min(bottom, y + box_height)
            if x1 > x0 and y1 > y0:
                intersections.append((x0, y0, x1 - x0, y1 - y0))
        count = sum(item[2] * item[3] for item in intersections)
        matched = bool(intersections) and count >= int(request.get("min_pixels", 1) or 1)
        if matched:
            x0 = min(item[0] for item in intersections)
            y0 = min(item[1] for item in intersections)
            x1 = max(item[0] + item[2] for item in intersections)
            y1 = max(item[1] + item[3] for item in intersections)
            sum_x = sum(item[3] * sum(range(item[0], item[0] + item[2])) for item in intersections)
            sum_y = sum(item[2] * sum(range(item[1], item[1] + item[3])) for item in intersections)
        else:
            x0 = y0 = x1 = y1 = sum_x = sum_y = 0
        return {
            "ok": True,
            "host_session_id": self.host_session_id,
            "surface_token": surface_token,
            "observer_type": request["observer_type"],
            "frame_id": 41,
            "matched": matched,
            "point_present": matched,
            "bbox_present": matched,
            "match_count": count if matched else 0,
            "sample_count": width * height,
            "point_x": sum_x / count if matched else 0.0,
            "point_y": sum_y / count if matched else 0.0,
            "bbox_x": x0,
            "bbox_y": y0,
            "bbox_width": x1 - x0,
            "bbox_height": y1 - y0,
            "confidence": 1.0 if matched else 0.0,
            "reason": "gpu_matched" if matched else "gpu_missing",
            "result_readback_bytes": NATIVE_GPU_REDUCTION_READBACK_BYTES,
            "whole_frame_cpu_readback": False,
            "gpu_roi_executed": True,
            "native_pointer_exposed": False,
            "timing_ms": {"gpu_dispatch_ms": 0.1, "gpu_result_readback_ms": 0.05},
        }




class _LegacyScalarRegionClient(_BatchRegionClient):
    capabilities = {
        "gpu_color_region_observer": True,
        "gpu_region_coverage_observer": True,
        "gpu_roi_preprocess": True,
        "scalar_reduction_readback_only": True,
        "backend_neutral_gpu_observer": True,
        "gpu_observer_timing_opt_in": True,
        # Deliberately no gpu_color_observer_batch capability.
    }

    def observe_color_region(
        self,
        *,
        surface_token: str,
        observer_type: str,
        target_rgb: tuple[int, int, int],
        tolerance: int,
        region: tuple[int, int, int, int],
        min_pixels: int,
        timeout_ms: float,
    ) -> dict[str, Any]:
        del timeout_ms
        self.single_call_count += 1
        return self._observe(surface_token, {
            "observer_type": observer_type,
            "target_rgb": target_rgb,
            "tolerance": tolerance,
            "region": region,
            "min_pixels": min_pixels,
        })

    def observe_color_regions_batch(self, **_kwargs: Any) -> list[dict[str, Any]]:
        raise AssertionError("legacy host batch command must not be called")


def _profile(observer_id: str, rgb: tuple[int, int, int], *, multi: bool) -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict({
        "observer_id": observer_id,
        "observer_type": "rgb_color_region",
        "params": {
            "target_rgb": list(rgb),
            "tolerance": 0,
            "min_pixels": 2,
            "multi_instance": multi,
            "component_min_pixels": 2,
            "component_max_instances": 16,
            "component_density_threshold": 0.65,
            "component_max_queries": 96,
            "component_max_depth": 10,
            "component_merge_gap_px": 0,
        },
        "output": {"kind": "entity_position", "entity_role": "target", "entity_id": observer_id},
    })


def _gpu_frame() -> Any:
    surface = GpuSurfaceDescriptor(
        surface_token="surface:batch",
        native_host_session_id="session:batch",
        backend_id="native_wgc_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="batch-materialization",
        adapter_luid="00000000:00000001",
        pixel_format="B8G8R8A8_UNORM",
        width=64,
        height=40,
        coordinate_space="window_client",
        capture_region=(0, 0, 64, 40),
        sync=GpuSyncDescriptor(sync_token="sync:batch"),
        expires_at_monotonic=time.monotonic() + 60,
    )
    return SimpleNamespace(gpu_surface=surface, payload=b"", content_size=(64, 40), width=64, height=40)


def test_native_gpu_batch_coalesces_multiple_observers_without_scalar_fallback() -> None:
    blue, pink = (32, 92, 255), (220, 32, 112)
    client = _BatchRegionClient({
        blue: [(2, 2, 5, 4), (30, 5, 6, 4)],
        pink: [(45, 25, 7, 5)],
    })
    profiles = [_profile("normal", blue, multi=True), _profile("critical", pink, multi=True)]

    results = dispatch_provider_gpu_color_batch(
        client=client,
        frame=_gpu_frame(),
        profile_regions=[(profile, (0, 0, 64, 40)) for profile in profiles],
        current_surface_token="surface:batch",
        current_host_frame_id=41,
        command_timeout_ms=6500,
    )

    assert client.single_call_count == 0
    assert client.batch_calls
    assert any(len(call) >= 2 for call in client.batch_calls)
    assert len(results) == 2
    assert results[0]["contract"] == NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT
    assert results[0]["instance_count"] == 2
    assert results[1]["instance_count"] == 1
    assert all(item["whole_frame_cpu_readback"] is False for item in results)
    assert all(item["batch_observer_count"] == 2 for item in results)


def test_registry_observe_many_uses_one_batch_dispatcher_call() -> None:
    profiles = [
        _profile("normal", (32, 92, 255), multi=True),
        _profile("critical", (220, 32, 112), multi=True),
    ]
    calls: list[list[str]] = []

    def batch_dispatcher(_frame: Any, requested: list[DeclarativeObserverProfile]) -> list[dict[str, Any]]:
        calls.append([item.observer_id for item in requested])
        return [{
            "ok": True,
            "matched": True,
            "point_present": True,
            "bbox_present": True,
            "point_x": 10.0 + index,
            "point_y": 20.0,
            "bbox_x": 8 + index,
            "bbox_y": 18,
            "bbox_width": 4,
            "bbox_height": 4,
            "match_count": 16,
            "aggregate_match_count": 16,
            "confidence": 1.0,
            "instances": [{
                "instance_id": f"instance:{index}",
                "point_x": 10.0 + index,
                "point_y": 20.0,
                "bbox_x": 8 + index,
                "bbox_y": 18,
                "bbox_width": 4,
                "bbox_height": 4,
                "match_count": 16,
                "confidence": 1.0,
            }],
            "component_extraction_complete": True,
            "result_readback_bytes": NATIVE_GPU_REDUCTION_READBACK_BYTES,
            "whole_frame_cpu_readback": False,
            "gpu_roi_executed": True,
            "batch_observer_count": len(requested),
            "batch_round_count": 1,
            "batch_total_query_count": len(requested),
            "timing_ms": {"gpu_batch_host_roundtrip_share_ms": 0.2},
        } for index, _profile_item in enumerate(requested)]

    registry = ObserverRuntimeRegistry(gpu_color_batch_dispatcher=batch_dispatcher)
    observed = registry.observe_many_timed(_gpu_frame(), profiles)

    assert calls == [["normal", "critical"]]
    assert [item[0].observer_id for item in observed] == ["normal", "critical"]
    assert [len(item[0].instances) for item in observed] == [1, 1]
    summary = registry.summary()
    assert summary["gpu_batch_call_count"] == 1
    assert summary["gpu_batch_observer_count"] == 2
    assert summary["gpu_dispatch_count"] == 2




def test_native_gpu_batch_preference_falls_back_to_legacy_scalar_host() -> None:
    blue, pink = (32, 92, 255), (220, 32, 112)
    client = _LegacyScalarRegionClient({
        blue: [(2, 2, 5, 4), (30, 5, 6, 4)],
        pink: [(45, 25, 7, 5)],
    })
    profiles = [_profile("normal", blue, multi=True), _profile("critical", pink, multi=True)]

    results = dispatch_provider_gpu_color_batch(
        client=client,
        frame=_gpu_frame(),
        profile_regions=[(profile, (0, 0, 64, 40)) for profile in profiles],
        current_surface_token="surface:batch",
        current_host_frame_id=41,
        command_timeout_ms=6500,
    )

    assert client.single_call_count > 0
    assert client.batch_calls == []
    assert [result["instance_count"] for result in results] == [2, 1]
    assert all(result["execution_backend"] == "native_gpu" for result in results)
    assert all(result["gpu_dispatch_mode"] == "sequential_compat" for result in results)
    assert all(result["batch_fallback_reason"] == "native_host_capability_missing" for result in results)
    assert all(result["whole_frame_cpu_readback"] is False for result in results)


def test_registry_reports_batch_fallback_without_false_batch_telemetry() -> None:
    profiles = [
        _profile("normal", (32, 92, 255), multi=False),
        _profile("critical", (220, 32, 112), multi=False),
    ]

    def fallback_dispatcher(_frame: Any, requested: list[DeclarativeObserverProfile]) -> list[dict[str, Any]]:
        return [{
            "ok": True,
            "matched": True,
            "point_present": True,
            "bbox_present": True,
            "point_x": 10.0 + index,
            "point_y": 20.0,
            "bbox_x": 8 + index,
            "bbox_y": 18,
            "bbox_width": 4,
            "bbox_height": 4,
            "match_count": 16,
            "confidence": 1.0,
            "result_readback_bytes": NATIVE_GPU_REDUCTION_READBACK_BYTES,
            "whole_frame_cpu_readback": False,
            "gpu_roi_executed": True,
            "execution_backend": "native_gpu",
            "gpu_dispatch_mode": "sequential_compat",
            "batch_fallback_reason": "native_host_capability_missing",
            "timing_ms": {"gpu_host_roundtrip_ms": 0.2},
        } for index, _profile_item in enumerate(requested)]

    registry = ObserverRuntimeRegistry(gpu_color_batch_dispatcher=fallback_dispatcher)
    observed = registry.observe_many_timed(_gpu_frame(), profiles)
    assert len(observed) == 2
    assert all(item[1]["execution_backend"] == "native_gpu" for item in observed)
    assert all(item[1]["gpu_dispatch_mode"] == "sequential_compat" for item in observed)
    summary = registry.summary()
    assert summary["gpu_batch_call_count"] == 0
    assert summary["gpu_batch_observer_count"] == 0
    assert summary["gpu_batch_fallback_call_count"] == 1
    assert summary["gpu_batch_fallback_observer_count"] == 2
    assert summary["last_gpu_batch_fallback_reason"] == "native_host_capability_missing"


def _scene(target_present: bool, *, frame_id: int, captured_at: float) -> dict[str, Any]:
    entities = []
    if target_present:
        entities.append({
            "entity_id": "entity:target",
            "track_id": "track:target",
            "stable_identity": "track:target",
            "visible": True,
            "position": {"x": 20, "y": 30},
        })
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": str(frame_id),
        "observed_at_ms": int(captured_at * 1000),
        "entities": entities,
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "captured_at_monotonic": captured_at,
                "materialization_id": "run:effect",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
            },
            "entity_observation_coverage": {
                "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                "record_count": 1,
                "records": [{
                    "observer_id": "target_observer",
                    "observer_type": "test_observer",
                    "entity_role": "target",
                    "entity_id": "entity:target",
                    "matched": bool(target_present),
                    "authoritative_absence": not bool(target_present),
                    "component_extraction_complete": True,
                    "reason": "matched" if target_present else "authoritative_absence",
                }],
            },
        },
    }


def _effect_plan(anchor: float, *, timeout_ms: int = 300) -> RuntimePlan:
    receipt = {
        "ok": True,
        "metadata": {
            "input_dispatch_issued_at_monotonic": anchor,
            "input_dispatch_issue_anchor_contract": "output_backend_input_dispatch_issued_monotonic_v0_1",
            "action_target": {"metadata": {
                "materialization_id": "run:effect",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
            }},
        },
    }
    target = {
        "schema_version": "action_target_v1",
        "metadata": {
            "target_identity": "track:target",
            "target_entity_id": "entity:target",
            "target_source_observer_ids": ["target_observer"],
        },
    }
    initial_scene = _scene(True, frame_id=2, captured_at=anchor - 0.010)
    inputs = {
        "action_receipt": RuntimeInputBinding("action_receipt", "receipt", "action_receipt", "data", "d_receipt_verify"),
        "action_target": RuntimeInputBinding("action_target", "target", "value", "data", "d_target_verify"),
        "scene_state": RuntimeInputBinding("scene_state", "scene", "scene_state", "data", "d_scene_verify"),
    }
    return RuntimePlan(
        project_name="effect verification test",
        entry_node="scene",
        nodes=[
            RuntimeNode(id="receipt", op="key_press", params={"key": "A", "fixture_receipt": receipt}),
            RuntimeNode(id="target", op="data_literal", params={"value": target}),
            RuntimeNode(id="scene", op="scene_state_source", params={"fixture_scene": initial_scene}),
            RuntimeNode(
                id="verify",
                op="verify_action_effect",
                params={
                    "effect_kind": "target_absent",
                    "timeout_ms": timeout_ms,
                    "require_same_generation": True,
                    "prefetch_for_next_scene_source": True,
                },
                input_bindings=inputs,
            ),
            RuntimeNode(id="verified", op="log", params={"message": "verified"}),
            RuntimeNode(id="timeout", op="log", params={"message": "timeout"}),
            RuntimeNode(id="failed", op="log", params={"message": "failed"}),
        ],
        edges=[
            RuntimeEdge("e_scene_target", "exec", "scene", "success", "target", "exec_in"),
            RuntimeEdge("e_target_receipt", "exec", "target", "success", "receipt", "exec_in"),
            RuntimeEdge("e_receipt_verify", "exec", "receipt", "success", "verify", "exec_in"),
            RuntimeEdge("e_verify_success", "exec", "verify", "success", "verified", "exec_in"),
            RuntimeEdge("e_verify_timeout", "exec", "verify", "timeout", "timeout", "exec_in"),
            RuntimeEdge("e_verify_failure", "exec", "verify", "failure", "failed", "exec_in"),
            RuntimeEdge("d_receipt_verify", "data", "receipt", "action_receipt", "verify", "action_receipt"),
            RuntimeEdge("d_target_verify", "data", "target", "value", "verify", "action_target"),
            RuntimeEdge("d_scene_verify", "data", "scene", "scene_state", "verify", "scene_state"),
        ],
    )


def _effect_input(node, plan):
    return SimpleNamespace(ok=True, detail="isolated input receipt", input_result=dict(node.params["fixture_receipt"]))


def test_effect_evaluator_distinguishes_freshness_from_target_disappearance() -> None:
    target = {
        "metadata": {
            "target_identity": "track:target",
            "target_entity_id": "entity:target",
            "target_source_observer_ids": ["target_observer"],
        }
    }
    present = evaluate_action_effect(_scene(True, frame_id=2, captured_at=10.0), target, effect_kind="target_absent")
    absent = evaluate_action_effect(_scene(False, frame_id=3, captured_at=10.1), target, effect_kind="target_absent")
    assert present.ok is True and present.verified is False and present.status == "pending"
    assert absent.ok is True and absent.verified is True and absent.status == "verified"


def test_runner_effect_verifier_waits_for_progressively_newer_scene_until_absent() -> None:
    anchor = time.monotonic()
    requests: list[ObservationBarrierRequest] = []

    def awaiter(*, request: ObservationBarrierRequest, cancel_requested) -> dict[str, Any]:
        assert cancel_requested() is False
        requests.append(request)
        captured_at = anchor + (0.020 if len(requests) == 1 else 0.040)
        scene = _scene(len(requests) == 1, frame_id=2 + len(requests), captured_at=captured_at)
        return {
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "ok": True,
            "status": "fresh",
            "reason": "TEST_FRESH",
            "scene_state": scene,
            "frame_manifest": scene["perception"]["frame_manifest"],
        }

    result = run_minimal_runtime_plan(_effect_plan(anchor), input_executor=_effect_input, scene_state_provider=lambda **kw: {"ok": True, "scene_state": kw["node"].params["fixture_scene"]}, observation_barrier_awaiter=awaiter)

    assert result.ok is True
    assert result.visited == ["scene", "target", "receipt", "verify", "verified"]
    payload = result.data_outputs["verify"]["verification_result"]
    assert payload["contract"] == ACTION_EFFECT_VERIFICATION_CONTRACT
    assert payload["verified"] is True
    assert payload["verification_attempts"] == 3
    assert payload["barrier_attempts"] == 2
    assert len(requests) == 2
    assert requests[1].minimum_delta_ms > requests[0].minimum_delta_ms


def test_runner_effect_verifier_timeout_and_exception_fail_closed() -> None:
    anchor = time.monotonic()

    def timeout_awaiter(*, request: ObservationBarrierRequest, cancel_requested) -> dict[str, Any]:
        del request, cancel_requested
        return {"contract": OBSERVATION_BARRIER_CONTRACT, "ok": False, "status": "timeout", "reason": "TEST_TIMEOUT"}

    timed = run_minimal_runtime_plan(_effect_plan(anchor), input_executor=_effect_input, scene_state_provider=lambda **kw: {"ok": True, "scene_state": kw["node"].params["fixture_scene"]}, observation_barrier_awaiter=timeout_awaiter)
    assert timed.ok is True
    assert timed.visited[-1] == "timeout"
    assert timed.data_outputs["verify"]["timed_out"] is True

    def raising_awaiter(*, request: ObservationBarrierRequest, cancel_requested) -> dict[str, Any]:
        del request, cancel_requested
        raise RuntimeError("boom")

    failed = run_minimal_runtime_plan(_effect_plan(anchor), input_executor=_effect_input, scene_state_provider=lambda **kw: {"ok": True, "scene_state": kw["node"].params["fixture_scene"]}, observation_barrier_awaiter=raising_awaiter)
    assert failed.ok is True
    assert failed.visited[-1] == "failed"
    reason = failed.data_outputs["verify"]["verification_result"]["reason"]
    assert reason.startswith("ACTION_EFFECT_VERIFICATION_OBSERVATION_EXCEPTION:RuntimeError:boom")


def test_native_source_declares_single_sync_batch_command() -> None:
    header = (ROOT / "native/gpu_observer_core/gpu_color_observer_core.hpp").read_text(encoding="utf-8")
    core = (ROOT / "native/gpu_observer_core/gpu_color_observer_core.cpp").read_text(encoding="utf-8")
    host = (ROOT / "native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")
    assert "observe_batch" in header
    assert "observe_unlocked" in core
    assert "observe_color_regions_batch" in host
    assert 'gpu_color_observer_batch' in host
    assert "single_surface_sync_lease" in host
    build_script = (ROOT / "scripts" / "build_native_wgc_gpu_surface_host_keep_open.bat").read_text(encoding="utf-8")
    assert ":build_msvc" in build_script
    assert "vcvars64.bat" in build_script
    assert "gpu_color_observer_core.cpp" in build_script
