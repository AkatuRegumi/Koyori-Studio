from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.capture_backend_product import (
    CAPTURE_SOURCE_TARGET_DESTROYED,
    CAPTURE_SOURCE_WINDOW_UNAVAILABLE,
    CaptureSourceProviderAdapter,
)
from automation_studio.capture_source_registry import CaptureSourceContractError
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.unified_perception import (
    OBSERVER_EVALUATION_ALL,
    OBSERVER_EVALUATION_ORDERED_FIRST_MATCH,
    ObserverOutputProfile,
    ObserverResult,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "perception_critical_path_profile",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _FrameProvider:
    provider_id = "deterministic_frame_provider"

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        assert region is None
        return FrameSnapshot(
            width=8,
            height=6,
            pixel_format="RGB",
            data=bytes(8 * 6 * 3),
            bytes_per_line=8 * 3,
            frame_id=int(frame_id),
            timestamp="2026-08-03T00:00:00Z",
            source="deterministic",
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=(0, 0, 8, 6),
            metadata={"backend_generation": 1, "window_generation": 1},
        )

    def summary(self) -> dict[str, Any]:
        return {"backend_generation": 1, "window_generation": 1}

    def close(self, _reason: str = "") -> None:
        return None


class _HealthWindowService:
    def __init__(self, *, exists: bool = True, minimized: bool = False, width: int = 8, height: int = 6) -> None:
        self.health = {
            "supported": True,
            "exists": exists,
            "minimized": minimized,
            "client_width": width,
            "client_height": height,
        }
        self.health_calls = 0
        self.window_info_calls = 0

    def capture_target_health(self, hwnd: int) -> dict[str, Any]:
        assert hwnd == 0x1234
        self.health_calls += 1
        return dict(self.health)

    def window_info(self, hwnd: int) -> Any:
        self.window_info_calls += 1
        raise AssertionError(f"heavy window_info path must not run for HWND {hwnd}")


class _FallbackWindowService:
    def __init__(self) -> None:
        self.window_info_calls = 0

    def window_info(self, hwnd: int) -> Any:
        assert hwnd == 0x1234
        self.window_info_calls += 1
        return SimpleNamespace(client_rect=SimpleNamespace(width=8, height=6))

    def is_window_minimized(self, hwnd: int) -> bool:
        assert hwnd == 0x1234
        return False


def _adapter(window_service: Any) -> CaptureSourceProviderAdapter:
    return CaptureSourceProviderAdapter(
        _FrameProvider(),
        compiled_source={
            "source_id": "capture_source:generic",
            "source_kind": "window_client",
            "coordinate_space": "window_client",
            "window_binding_id": "window_binding:generic",
            "normalized_roi": {"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
        },
        compiled_window_binding={"binding_id": "window_binding:generic"},
        resolved_window=SimpleNamespace(hwnd=0x1234),
        window_service=window_service,
        materialization_id="run:generic:capture_source:generic",
    )


def _observer(observer_id: str, *, scalar: bool = False) -> dict[str, Any]:
    if scalar:
        output = {
            "kind": "scalar_measurement",
            "scene_path": "measurements.complete",
            "measurement_unit": "ratio",
        }
        observer_type = "rgb_region_coverage"
        params = {
            "target_rgb": [0, 224, 255],
            "tolerance": 12,
            "sample_region": {"x": 0, "y": 0, "width": 8, "height": 6},
        }
    else:
        output = {
            "kind": "entity_position",
            "entity_role": "target",
            "entity_id": "target",
        }
        observer_type = "rgb_color_region"
        params = {"target_rgb": [32, 92, 255], "tolerance": 12, "min_pixels": 1}
    return {
        "observer_id": observer_id,
        "observer_type": observer_type,
        "enabled": True,
        "params": params,
        "output": output,
    }


def _profile(mode: str) -> dict[str, Any]:
    return {
        "schema_version": "unified_perception_profile_v0_2",
        "source_id": "ordered-observer-test",
        "coordinate_space": "window_client",
        "observer_evaluation_mode": mode,
        "frame_max_age_ms": 1000,
        "event_ttl_ms": 1000,
        "state_ttl_ms": 1000,
        "minimum_confidence": 0.1,
        "observers": [_observer("target"), _observer("complete", scalar=True)],
    }


def _registry(calls: list[str], *, first_matched: bool = True) -> ObserverRuntimeRegistry:
    def color(_frame: Any, profile: Any) -> ObserverResult:
        calls.append(profile.observer_id)
        return ObserverResult(
            matched=first_matched,
            observer_id=profile.observer_id,
            observer_type=profile.observer_type,
            output=profile.output,
            point_x=4.0 if first_matched else None,
            point_y=3.0 if first_matched else None,
            bbox=(2, 1, 4, 4) if first_matched else None,
            match_count=16 if first_matched else 0,
            confidence=1.0 if first_matched else 0.0,
            reason="matched" if first_matched else "missing",
        )

    def coverage(_frame: Any, profile: Any) -> ObserverResult:
        calls.append(profile.observer_id)
        return ObserverResult(
            matched=True,
            observer_id=profile.observer_id,
            observer_type=profile.observer_type,
            output=profile.output,
            scalar_value=0.0,
            sample_count=48,
            confidence=1.0,
            reason="measured",
        )

    return ObserverRuntimeRegistry(
        handlers={
            "rgb_color_region": color,
            "rgb_region_coverage": coverage,
        }
    )


def _observe_once(mode: str, *, first_matched: bool = True) -> tuple[list[str], UnifiedPerceptionSceneSource]:
    calls: list[str] = []
    source = UnifiedPerceptionSceneSource(
        profile=_profile(mode),
        capture_provider=_FrameProvider().capture_frame,
        run_id=f"ordered-observer-{mode}",
        observer_registry=_registry(calls, first_matched=first_matched),
    )
    source.observe()
    return calls, source


def test_minimal_live_target_health_avoids_heavy_window_identity_refresh() -> None:
    service = _HealthWindowService()
    adapter = _adapter(service)

    frame = adapter.capture_frame(frame_id=1)
    summary = adapter.summary()

    assert frame.frame_id == 1
    assert service.health_calls == 1
    assert service.window_info_calls == 0
    assert summary["fast_target_validation_count"] == 1
    assert summary["full_target_validation_count"] == 0
    assert summary["last_target_health"]["mode"] == "minimal_live_health"


@pytest.mark.parametrize(
    ("service", "reason"),
    [
        (_HealthWindowService(exists=False), CAPTURE_SOURCE_TARGET_DESTROYED),
        (_HealthWindowService(minimized=True), CAPTURE_SOURCE_WINDOW_UNAVAILABLE),
        (_HealthWindowService(width=0), CAPTURE_SOURCE_WINDOW_UNAVAILABLE),
    ],
)
def test_minimal_live_target_health_preserves_fail_closed_lifecycle(service: Any, reason: str) -> None:
    with pytest.raises(CaptureSourceContractError) as error:
        _adapter(service).capture_frame(frame_id=1)
    assert error.value.code == reason


def test_capture_target_health_falls_back_for_non_native_or_test_services() -> None:
    service = _FallbackWindowService()
    adapter = _adapter(service)
    adapter.capture_frame(frame_id=1)
    summary = adapter.summary()
    assert service.window_info_calls == 1
    assert summary["fast_target_validation_count"] == 0
    assert summary["full_target_validation_count"] == 1
    assert summary["last_target_health"]["mode"] == "full_window_info_fallback"


def test_default_observer_evaluation_still_executes_every_observer() -> None:
    calls, source = _observe_once(OBSERVER_EVALUATION_ALL)
    try:
        assert calls == ["target", "complete"]
        assert source.last_cycle["evaluated_observer_count"] == 2
        assert source.last_cycle["skipped_observer_count"] == 0
        assert source.last_cycle["short_circuit_observer_id"] == ""
    finally:
        source.close()


def test_ordered_first_match_skips_lower_priority_observers_after_match() -> None:
    calls, source = _observe_once(OBSERVER_EVALUATION_ORDERED_FIRST_MATCH)
    try:
        assert calls == ["target"]
        assert source.last_scene_state["navigation"]["target_visible"] is True
        assert source.last_cycle["evaluated_observer_count"] == 1
        assert source.last_cycle["skipped_observer_count"] == 1
        assert source.last_cycle["short_circuit_observer_id"] == "target"
        assert source.last_scene_state["perception"]["observer_evaluation_mode"] == OBSERVER_EVALUATION_ORDERED_FIRST_MATCH
    finally:
        source.close()


def test_ordered_first_match_continues_when_earlier_observer_does_not_match() -> None:
    calls, source = _observe_once(OBSERVER_EVALUATION_ORDERED_FIRST_MATCH, first_matched=False)
    try:
        assert calls == ["target", "complete"]
        assert source.last_cycle["evaluated_observer_count"] == 2
        assert source.last_cycle["skipped_observer_count"] == 0
        assert source.last_cycle["short_circuit_observer_id"] == "complete"
    finally:
        source.close()


def test_profile_rejects_unknown_observer_evaluation_mode() -> None:
    payload = _profile("invented_parallel_magic")
    with pytest.raises(ValueError, match="observer_evaluation_mode"):
        UnifiedPerceptionProfile.from_dict(payload)


def test_perception_critical_path_blueprint_compiles_through_standard_product_path() -> None:
    path = Path(__file__).resolve().parents[1] / "examples" / "control_observatory_spatial_stress_60s_wgc_perception_critical_path_v4332_hotfix9.blueprint_v2.json"
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    scene = compiled.plan.node_map()["scene"]
    profile = UnifiedPerceptionProfile.from_dict(scene.params["perception_profile"])
    assert profile.observer_evaluation_mode == OBSERVER_EVALUATION_ORDERED_FIRST_MATCH
    assert [item.observer_id for item in profile.observers] == ["benchmark_target", "benchmark_complete"]


def test_perception_critical_path_core_contains_no_scenario_identity_branch() -> None:
    combined = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in (
            Path("automation_studio/services/window_service.py"),
            Path("automation_studio/capture_backend_product.py"),
            Path("automation_studio/unified_perception.py"),
        )
    )
    for forbidden in ("control_observatory", "spatial_stress", "mouse_reaction", "benchmark_target"):
        assert forbidden not in combined
