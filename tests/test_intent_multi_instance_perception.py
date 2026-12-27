from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

from automation_studio.framebus_latest_only import FrameSnapshot as BusFrameSnapshot
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
    dispatch_provider_gpu_color,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    ObserverRuntimeRegistry,
    UnifiedPerceptionSceneSource,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_multi_instance_perception",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

TARGET = (32, 92, 255)


def _profile(*, max_instances: int = 16) -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict({
        "observer_id": "multi_target",
        "observer_type": "rgb_color_region",
        "params": {
            "target_rgb": list(TARGET),
            "tolerance": 0,
            "min_pixels": 2,
            "multi_instance": True,
            "component_min_pixels": 2,
            "component_max_instances": max_instances,
            "component_density_threshold": 0.65,
            "component_max_queries": 96,
            "component_max_depth": 10,
            "component_merge_gap_px": 0,
        },
        "output": {
            "kind": "entity_position",
            "entity_role": "target",
            "entity_id": "multi_target",
        },
    })


def _rgb_payload(width: int, height: int, boxes: list[tuple[int, int, int, int]]) -> bytes:
    pixels = bytearray(width * height * 3)
    for x, y, box_width, box_height in boxes:
        for row in range(y, y + box_height):
            for column in range(x, x + box_width):
                offset = (row * width + column) * 3
                pixels[offset:offset + 3] = bytes(TARGET)
    return bytes(pixels)


def test_cpu_color_observer_emits_independent_connected_components() -> None:
    boxes = [(1, 1, 3, 2), (9, 2, 2, 3), (4, 7, 4, 2)]
    frame = BusFrameSnapshot(
        frame_id=1,
        captured_at_monotonic=time.monotonic(),
        backend_id="cpu",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="multi-instance-cpu",
        coordinate_space="window_client",
        capture_region=(0, 0, 16, 12),
        content_size=(16, 12),
        pixel_format="RGB",
        payload=_rgb_payload(16, 12, boxes),
    )

    result = ObserverRuntimeRegistry().observe(frame, _profile())

    assert result.matched is True
    assert result.component_extraction_complete is True
    assert result.aggregate_match_count == 20
    assert [item.bbox for item in result.instances] == boxes
    assert len({item.instance_id for item in result.instances}) == 3
    assert result.bbox == boxes[0]


def test_cpu_component_limit_fails_closed_without_partial_instances() -> None:
    boxes = [(1, 1, 2, 2), (6, 1, 2, 2), (11, 1, 2, 2)]
    frame = BusFrameSnapshot(
        frame_id=1,
        captured_at_monotonic=time.monotonic(),
        backend_id="cpu",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="multi-instance-cpu-limit",
        coordinate_space="window_client",
        capture_region=(0, 0, 16, 8),
        content_size=(16, 8),
        pixel_format="RGB",
        payload=_rgb_payload(16, 8, boxes),
    )

    result = ObserverRuntimeRegistry().observe(frame, _profile(max_instances=2))

    assert result.matched is False
    assert result.component_extraction_complete is False
    assert result.instances == ()
    assert result.reason == "component_instance_limit_exceeded"


class _NativeError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class _RegionClient:
    error_type = _NativeError
    host_session_id = "session:multi"

    def __init__(self, boxes: list[tuple[int, int, int, int]]) -> None:
        self.boxes = boxes
        self.calls: list[tuple[int, int, int, int]] = []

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
        del target_rgb, tolerance, timeout_ms
        assert surface_token == "surface:multi"
        assert observer_type == "rgb_color_region"
        self.calls.append(region)
        left, top, width, height = region
        right, bottom = left + width, top + height
        intersections: list[tuple[int, int, int, int]] = []
        for x, y, box_width, box_height in self.boxes:
            x0, y0 = max(left, x), max(top, y)
            x1, y1 = min(right, x + box_width), min(bottom, y + box_height)
            if x1 > x0 and y1 > y0:
                intersections.append((x0, y0, x1 - x0, y1 - y0))
        count = sum(item[2] * item[3] for item in intersections)
        matched = count >= min_pixels and bool(intersections)
        if matched:
            x0 = min(item[0] for item in intersections)
            y0 = min(item[1] for item in intersections)
            x1 = max(item[0] + item[2] for item in intersections)
            y1 = max(item[1] + item[3] for item in intersections)
            sum_x = sum(
                item[3] * sum(range(item[0], item[0] + item[2]))
                for item in intersections
            )
            sum_y = sum(
                item[2] * sum(range(item[1], item[1] + item[3]))
                for item in intersections
            )
        else:
            x0 = y0 = x1 = y1 = sum_x = sum_y = 0
        return {
            "ok": True,
            "host_session_id": self.host_session_id,
            "surface_token": surface_token,
            "observer_type": observer_type,
            "frame_id": 17,
            "matched": matched,
            "point_present": matched,
            "bbox_present": matched,
            "match_count": count if matched else 0,
            "sample_count": width * height,
            "point_x": (sum_x / count if matched else 0.0),
            "point_y": (sum_y / count if matched else 0.0),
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


def _gpu_frame(width: int = 32, height: int = 20) -> Any:
    surface = GpuSurfaceDescriptor(
        surface_token="surface:multi",
        native_host_session_id="session:multi",
        backend_id="native_wgc_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="multi-instance-gpu",
        adapter_luid="00000000:00000001",
        pixel_format="B8G8R8A8_UNORM",
        width=width,
        height=height,
        coordinate_space="window_client",
        capture_region=(0, 0, width, height),
        sync=GpuSyncDescriptor(sync_token="sync:multi"),
        expires_at_monotonic=time.monotonic() + 60,
    )
    return SimpleNamespace(
        gpu_surface=surface,
        payload=b"",
        content_size=(width, height),
        width=width,
        height=height,
    )


def test_gpu_multi_instance_uses_bounded_scalar_roi_queries_without_cpu_readback() -> None:
    boxes = [(2, 2, 5, 4), (18, 3, 4, 5), (9, 13, 6, 3)]
    client = _RegionClient(boxes)

    result = dispatch_provider_gpu_color(
        client=client,
        frame=_gpu_frame(),
        profile=_profile(),
        native_region=(0, 0, 32, 20),
        current_surface_token="surface:multi",
        current_host_frame_id=17,
        command_timeout_ms=6500,
    )

    assert result["ok"] is True
    assert result["component_extraction_complete"] is True
    assert result["component_extraction_mode"] == NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT
    assert [
        (item["bbox_x"], item["bbox_y"], item["bbox_width"], item["bbox_height"])
        for item in result["instances"]
    ] == boxes
    assert result["aggregate_match_count"] == 58
    assert result["result_readback_bytes"] == len(client.calls) * NATIVE_GPU_REDUCTION_READBACK_BYTES
    assert result["whole_frame_cpu_readback"] is False
    assert 1 < result["component_query_count"] <= 96


class _FrameProvider:
    provider_id = "multi_instance_provider"

    def __init__(self, payload: bytes, width: int, height: int) -> None:
        self.payload = payload
        self.width = width
        self.height = height

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        assert region is None
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=self.payload,
            bytes_per_line=self.width * 3,
            frame_id=frame_id,
            timestamp="2026-08-03T00:00:00Z",
            source="multi_instance_test",
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=(0, 0, self.width, self.height),
            metadata={
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "materialization_id": "multi-instance-scene-materialization",
            },
        )

    def summary(self) -> dict[str, Any]:
        return {"backend_generation": 1, "source_generation": 1, "device_generation": 1, "window_generation": 1}

    def close(self, _reason: str = "") -> None:
        return None


def test_one_observer_publishes_multiple_detection_events_and_scene_entities() -> None:
    boxes = [(1, 1, 3, 2), (9, 2, 2, 3), (4, 7, 4, 2)]
    provider = _FrameProvider(_rgb_payload(16, 12, boxes), 16, 12)
    source = UnifiedPerceptionSceneSource(
        profile={
            "schema_version": "unified_perception_profile_v0_2",
            "source_id": "multi-instance-scene",
            "coordinate_space": "window_client",
            "frame_max_age_ms": 1000,
            "event_ttl_ms": 1000,
            "state_ttl_ms": 1000,
            "minimum_confidence": 0.01,
            "observers": [{
                "observer_id": "multi_target",
                "observer_type": "rgb_color_region",
                "enabled": True,
                "params": dict(_profile().params),
                "output": {
                    "kind": "entity_position",
                    "entity_role": "target",
                    "entity_id": "multi_target",
                },
            }],
        },
        capture_provider=provider.capture_frame,
        run_id="multi-instance-scene-run",
        temporal_scene_profile={
            "schema_version": "temporal_scene_state_profile_v0_1",
            "enabled": True,
            "association_distance_px": 8.0,
            "replacement_distance_px": 32.0,
            "loss_tolerance_frames": 1,
            "max_retained_age_ms": 1000,
            "allow_spatial_reassociation": True,
            "reset_on_source_identity_change": True,
            "selection_policy": "sticky_confidence_continuity",
        },
    )
    try:
        source.observe()
        scene = source.last_scene_state
        events = scene["perception"]["raw_detection_events"]
        entities = [item for item in scene["entities"] if item.get("role") == "target"]
        assert len(events) == 3
        assert len({item["event_id"] for item in events}) == 3
        assert len(entities) == 3
        assert len({item["entity_id"] for item in entities}) == 3
        assert len({item.get("track_id", "") for item in entities}) == 3
    finally:
        source.close()


def test_gpu_multi_instance_extracts_eight_components_with_bounded_query_budget() -> None:
    boxes = [
        (4, 4, 6, 5),
        (22, 6, 5, 5),
        (42, 3, 7, 4),
        (64, 8, 5, 6),
        (10, 32, 6, 5),
        (31, 34, 5, 7),
        (54, 31, 6, 5),
        (77, 35, 5, 5),
    ]
    client = _RegionClient(boxes)

    result = dispatch_provider_gpu_color(
        client=client,
        frame=_gpu_frame(96, 56),
        profile=_profile(max_instances=16),
        native_region=(0, 0, 96, 56),
        current_surface_token="surface:multi",
        current_host_frame_id=17,
        command_timeout_ms=6500,
    )

    extracted = {
        (item["bbox_x"], item["bbox_y"], item["bbox_width"], item["bbox_height"])
        for item in result["instances"]
    }
    assert result["ok"] is True
    assert result["component_extraction_complete"] is True
    assert extracted == set(boxes)
    assert result["component_query_count"] <= 96
    assert result["whole_frame_cpu_readback"] is False
