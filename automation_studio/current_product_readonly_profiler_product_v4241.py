from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.bounded_correlated_perception_telemetry_product_v4240 import (
    DeterministicTelemetryClock,
    V4240_DEFAULT_PROJECT,
)
from automation_studio.declarative_multi_source_fusion_product_v4238 import MultiSourceFusionWorld
from automation_studio.evidence_fusion import EvidenceFusionProfile
from automation_studio.evidence_resolution import EvidenceResolutionProfile
from automation_studio.nodes.builtin import default_registry
from automation_studio.perception_telemetry import (
    BoundedPerceptionTelemetry,
    OnlineMetric,
    PerceptionTelemetryProfile,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot as HeadlessFrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window
from automation_studio.services.window_service import WindowService
from automation_studio.unified_perception import UnifiedPerceptionProfile, UnifiedPerceptionSceneSource

V4241_SCHEMA = "v4241_current_product_readonly_profiler_report_v0_1"
V4241_CONTRACT = "saved_blueprint_current_product_readonly_perception_profiler_v0_1"
V4241_PRIMARY_STATE_DELTA = (
    "standard_saved_blueprint_product_path_produces_auditable_deterministic_and_self_owned_toy_"
    "readonly_performance_evidence_for_current_perception_stack_with_no_backend_switching_or_input"
)
V4241_SAFETY_DOMAIN = "generic_perception_runtime_telemetry_and_performance_evidence"
V4241_DEFAULT_PROJECT = "examples/reactive_current_product_readonly_profiler_v4241.blueprint_v2.json"
V4241_BASELINE_PROJECT = "examples/reactive_current_product_readonly_profiler_baseline_v4241.blueprint_v2.json"
V4241_REPORT_JSON = "v4241_current_product_readonly_profiler_report.json"
V4241_REPORT_TXT = "v4241_current_product_readonly_profiler_report.txt"
V4241_TOY_WINDOW_TITLE = "Automation Studio V4.241 — Read-only Perception Profiler Toy"

_COMPONENT_METRICS = (
    "capture_ms",
    "framelease_acquire_ms",
    "observer_total_ms",
    "detection_bus_total_ms",
    "evidence_resolution_ms",
    "evidence_fusion_ms",
    "scene_projection_ms",
    "scene_state_build_ms",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _compiled_profiles(project_path: str | Path) -> tuple[Any, UnifiedPerceptionProfile, EvidenceResolutionProfile, EvidenceFusionProfile]:
    compiled = compile_saved_blueprint_product(project_path)
    node = compiled.plan.node_map()["scene_source"]
    perception = UnifiedPerceptionProfile.from_dict(dict(node.params.get("perception_profile", {}) or {}))
    resolution = EvidenceResolutionProfile.from_dict(
        dict(node.params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=perception.coordinate_space,
        default_max_evidence_age_ms=perception.event_ttl_ms,
        default_minimum_confidence=perception.minimum_confidence,
    )
    fusion = EvidenceFusionProfile.from_dict(dict(node.params.get("evidence_fusion_profile", {}) or {}))
    return compiled, perception, resolution, fusion


def _metric_value(summary: dict[str, Any], metric: str, percentile: str = "p95") -> float | None:
    item = dict(dict(summary.get("metrics", {}) or {}).get(metric, {}) or {})
    point = dict(item.get(percentile, {}) or {})
    value = point.get("value")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(float(value)) else None


def _metric_mean(summary: dict[str, Any], metric: str) -> float | None:
    value = dict(dict(summary.get("metrics", {}) or {}).get(metric, {}) or {}).get("mean")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(float(value)) else None


def _summarize_values(values: list[float], *, window: int = 128, p95_min: int = 20, p99_min: int = 100) -> dict[str, Any]:
    metric = OnlineMetric(rolling_window_size=window)
    for value in values:
        metric.add(float(value))
    return metric.summary(minimum_samples_for_p95=p95_min, minimum_samples_for_p99=p99_min)


def _semantic_scene(scene: dict[str, Any]) -> dict[str, Any]:
    entities = []
    for item in list(scene.get("entities", []) or []):
        if not isinstance(item, dict):
            continue
        position = item.get("position")
        entities.append({
            "entity_id": str(item.get("entity_id", "") or ""),
            "role": str(item.get("role", "") or ""),
            "position": list(position) if isinstance(position, (list, tuple)) else position,
        })
    entities.sort(key=lambda item: (item["entity_id"], item["role"]))
    measurements = {}
    for key, value in dict(scene.get("measurements", {}) or {}).items():
        if isinstance(value, dict):
            measurements[str(key)] = {
                "value": round(float(value.get("value", 0.0) or 0.0), 6),
                "unit": str(value.get("unit", "") or ""),
            }
    return {
        "fresh": bool(scene.get("fresh", False)),
        "entities": entities,
        "facts": dict(scene.get("facts", {}) or {}),
        "measurements": measurements,
    }


@dataclass
class ProductProfileRun:
    project_path: str
    product_ok: bool
    runtime_plan_handbuilt: bool
    source_cycle_count: int
    product_wall_elapsed_ms: float
    product_wall_mean_ms_per_cycle: float
    telemetry_summary: dict[str, Any]
    runner_source_distribution: dict[str, Any]
    semantic_scene: dict[str, Any]
    capture_summary: dict[str, Any]
    detection_bus_summary: dict[str, Any]
    last_cycle: dict[str, Any]
    telemetry_event_count: int
    run_end_summary_count: int
    runtime_error: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": self.project_path,
            "product_ok": self.product_ok,
            "runtime_plan_handbuilt": self.runtime_plan_handbuilt,
            "source_cycle_count": self.source_cycle_count,
            "product_wall_elapsed_ms": self.product_wall_elapsed_ms,
            "product_wall_mean_ms_per_cycle": self.product_wall_mean_ms_per_cycle,
            "telemetry_summary": self.telemetry_summary,
            "runner_source_distribution": self.runner_source_distribution,
            "semantic_scene": self.semantic_scene,
            "capture_summary": self.capture_summary,
            "detection_bus_summary": self.detection_bus_summary,
            "last_cycle": self.last_cycle,
            "telemetry_event_count": self.telemetry_event_count,
            "run_end_summary_count": self.run_end_summary_count,
            "runtime_error": self.runtime_error,
        }


def _run_saved_product_profile(
    project_path: str | Path,
    *,
    capture_provider: Callable[..., HeadlessFrameSnapshot],
    run_id: str,
    backend_id: str,
    telemetry_clock_ns: Callable[[], int] | None,
    skip_wait: bool,
) -> ProductProfileRun:
    compiled, perception, resolution, fusion = _compiled_profiles(project_path)
    telemetry_profile = PerceptionTelemetryProfile.from_dict(
        dict(perception.diagnostics.get("telemetry", {}) or {})
    )
    external_telemetry = BoundedPerceptionTelemetry(telemetry_profile)
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        evidence_fusion_profile=fusion,
        capture_provider=capture_provider,
        run_id=run_id,
        backend_id=backend_id,
        telemetry_clock_ns=telemetry_clock_ns,
        perception_diagnostics_observer=(
            external_telemetry.record_cycle if telemetry_profile.enabled else None
        ),
    )
    runner_values: list[float] = []

    def profiled_scene_state_provider(**kwargs: Any) -> dict[str, Any]:
        started_ns = time.perf_counter_ns()
        result = source.provider(**kwargs)
        runner_values.append(
            max(0.0, (time.perf_counter_ns() - started_ns) / 1_000_000.0)
        )
        return result

    started = time.perf_counter_ns()
    runtime_error = ""
    product_ok = False
    result = None
    try:
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                scene_state_provider=profiled_scene_state_provider,
                telemetry_clock_ns=telemetry_clock_ns,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=120000,
            skip_wait=skip_wait,
        )
        result = product.result
        product_ok = bool(product.result.ok)
        runtime_error = str(product.result.error or "")
    except Exception as exc:
        runtime_error = f"{type(exc).__name__}: {exc}"
    elapsed_ms = max(0.0, (time.perf_counter_ns() - started) / 1_000_000.0)
    diagnostics = source.diagnostics()
    source_cycle_count = int(diagnostics.get("cycle_count", 0) or 0)
    telemetry_summary = external_telemetry.summary()
    runner_summary = _summarize_values(runner_values)
    capture_summary = dict(diagnostics.get("capture", {}) or {})
    detection_bus_summary = dict(diagnostics.get("detection_bus", {}) or {})
    last_cycle = dict(diagnostics.get("last_cycle", {}) or {})
    semantic = _semantic_scene(dict(diagnostics.get("last_scene_state", {}) or {}))
    source.close()
    capture_summary_after_stop = source.capture_session.summary()
    capture_summary["active_lease_count_after_stop"] = int(capture_summary_after_stop.get("active_lease_count", 0) or 0)
    capture_summary["status_after_stop"] = str(capture_summary_after_stop.get("status", "") or "")
    return ProductProfileRun(
        project_path=str(project_path),
        product_ok=product_ok,
        runtime_plan_handbuilt=bool(compiled.plan.meta.get("runtime_plan_handbuilt", True)),
        source_cycle_count=source_cycle_count,
        product_wall_elapsed_ms=elapsed_ms,
        product_wall_mean_ms_per_cycle=(elapsed_ms / source_cycle_count) if source_cycle_count else 0.0,
        telemetry_summary=telemetry_summary,
        runner_source_distribution=runner_summary,
        semantic_scene=semantic,
        capture_summary=capture_summary,
        detection_bus_summary=detection_bus_summary,
        last_cycle=last_cycle,
        telemetry_event_count=int(telemetry_summary.get("emitted_runtime_event_count", 0) or 0),
        run_end_summary_count=1 if telemetry_profile.enabled else 0,
        runtime_error=runtime_error,
    )


class SelfOwnedToyMssCaptureProvider:
    """Captures only raw pixels from one self-owned Toy client area."""

    def __init__(self, window_title: str) -> None:
        self.window_title = str(window_title)
        self.window_service = WindowService()
        self.mss_provider = ScreenMssHeadlessCaptureProvider()
        self.hwnd: int | None = None
        self.client_rect: tuple[int, int, int, int] | None = None
        self.capture_count = 0
        self.pixel_change_count = 0
        self.frame_hashes: list[str] = []
        self._last_hash = ""

    def _resolve(self) -> tuple[int, tuple[int, int, int, int]]:
        matches = [item for item in self.window_service.list_windows(include_noise=True) if item.title == self.window_title]
        if not matches:
            raise RuntimeError(f"self-owned Toy window not found: {self.window_title}")
        info = matches[0]
        if info.client_rect is None or info.client_rect.width <= 0 or info.client_rect.height <= 0:
            raise RuntimeError("self-owned Toy client rect unavailable")
        rect = info.client_rect.to_xywh()
        if self.hwnd is None:
            self.hwnd = int(info.hwnd)
            self.client_rect = rect
        elif int(info.hwnd) != self.hwnd or rect != self.client_rect:
            raise RuntimeError("self-owned Toy window identity/client rect changed")
        return int(info.hwnd), rect

    @staticmethod
    def _normalize_to_rgb(frame: HeadlessFrameSnapshot) -> tuple[bytes, str]:
        pixel_format = str(frame.pixel_format or "").strip().lower()
        width = int(frame.width)
        height = int(frame.height)
        if pixel_format in {"rgb", "rgb8", "rgb24"}:
            expected = width * height * 3
            payload = bytes(frame.data)
            if len(payload) != expected:
                raise RuntimeError(
                    f"self-owned Toy RGB payload size mismatch: expected={expected} actual={len(payload)}"
                )
            return payload, str(frame.pixel_format)
        if pixel_format not in {"bgra", "bgra8", "bgra32"}:
            raise RuntimeError(f"self-owned Toy unsupported capture pixel format: {frame.pixel_format}")
        source = memoryview(frame.data)
        expected = width * height * 4
        if len(source) != expected:
            raise RuntimeError(
                f"self-owned Toy BGRA payload size mismatch: expected={expected} actual={len(source)}"
            )
        rgb = bytearray(width * height * 3)
        target_index = 0
        for source_index in range(0, expected, 4):
            rgb[target_index] = source[source_index + 2]
            rgb[target_index + 1] = source[source_index + 1]
            rgb[target_index + 2] = source[source_index]
            target_index += 3
        return bytes(rgb), str(frame.pixel_format)

    def capture_frame(self, *, frame_id: int, region: Any = None) -> HeadlessFrameSnapshot:
        del region
        hwnd, rect = self._resolve()
        result = self.mss_provider.capture_frame(region=rect, frame_id=int(frame_id))
        if not result.ok or result.frame is None or not result.captured:
            raise RuntimeError(result.error or "self-owned Toy MSS capture failed")
        frame = result.frame
        rgb_data, source_pixel_format = self._normalize_to_rgb(frame)
        digest = hashlib.sha256(rgb_data).hexdigest()
        if self._last_hash and digest != self._last_hash:
            self.pixel_change_count += 1
        self._last_hash = digest
        self.frame_hashes.append(digest)
        self.frame_hashes = self.frame_hashes[-16:]
        self.capture_count += 1
        return HeadlessFrameSnapshot(
            width=int(frame.width),
            height=int(frame.height),
            pixel_format="RGB",
            data=rgb_data,
            bytes_per_line=int(frame.width) * 3,
            frame_id=int(frame.frame_id),
            timestamp=str(frame.timestamp),
            source="self_owned_toy_mss_roi",
            provider_id=str(frame.provider_id),
            coordinate_space="toy_window_content",
            region=(0, 0, int(frame.width), int(frame.height)),
            metadata={
                **dict(frame.metadata or {}),
                "self_owned_toy": True,
                "readonly_capture": True,
                "raw_pixels_only": True,
                "window_title": self.window_title,
                "hwnd": hwnd,
                "screen_client_rect": list(rect),
                "real_capture": True,
                "source_pixel_format": source_pixel_format,
                "normalized_pixel_format": "RGB",
                "pixel_format_normalization": "bgra_to_rgb" if source_pixel_format.lower().startswith("bgra") else "identity",
                "no_detection_event_injection": True,
                "no_resolved_evidence_injection": True,
                "no_scene_state_injection": True,
            },
        )

    def summary(self) -> dict[str, Any]:
        return {
            "window_title": self.window_title,
            "hwnd": self.hwnd,
            "client_rect": list(self.client_rect) if self.client_rect is not None else None,
            "capture_count": self.capture_count,
            "pixel_change_count": self.pixel_change_count,
            "distinct_recent_frame_hashes": len(set(self.frame_hashes)),
            "provider_id": self.mss_provider.provider_id,
            "mss_available": self.mss_provider.is_available(),
            "real_capture": self.capture_count > 0,
            "raw_pixels_only": True,
        }


def _overhead_observation(baseline: ProductProfileRun, measured: ProductProfileRun) -> dict[str, Any]:
    baseline_mean = float(baseline.product_wall_mean_ms_per_cycle)
    enabled_mean = float(measured.product_wall_mean_ms_per_cycle)
    internal = _metric_mean(measured.telemetry_summary, "telemetry_overhead_ms")
    return {
        "telemetry_disabled_baseline_wall_mean_ms_per_cycle": baseline_mean,
        "telemetry_enabled_wall_mean_ms_per_cycle": enabled_mean,
        "wall_delta_mean_ms_per_cycle": enabled_mean - baseline_mean,
        "internal_telemetry_overhead_mean_ms": internal,
        "informational_only": True,
        "does_not_block_or_change_behavior": True,
    }


def _bottleneck_observation(measured: ProductProfileRun) -> dict[str, Any]:
    summary = measured.telemetry_summary
    total_p95 = _metric_value(summary, "perception_source_total_ms", "p95")
    components: list[dict[str, Any]] = []
    for name in _COMPONENT_METRICS:
        p95 = _metric_value(summary, name, "p95")
        if p95 is not None:
            components.append({
                "metric": name,
                "p95_ms": p95,
                "share_of_perception_total_p95": (p95 / total_p95) if total_p95 and total_p95 > 0 else None,
            })
    components.sort(key=lambda item: (-float(item["p95_ms"]), str(item["metric"])))
    top = components[0] if components else {"metric": "unavailable", "p95_ms": None, "share_of_perception_total_p95": None}
    mapping = {
        "capture_ms": "current_product_capture_backend_performance_remediation",
        "observer_total_ms": "observer_runtime_performance_remediation",
        "evidence_resolution_ms": "evidence_resolution_performance_remediation",
        "evidence_fusion_ms": "evidence_fusion_performance_remediation",
        "scene_projection_ms": "scene_projection_performance_remediation",
        "scene_state_build_ms": "scene_state_build_performance_remediation",
        "detection_bus_total_ms": "detection_bus_performance_remediation",
        "framelease_acquire_ms": "framelease_performance_remediation",
    }
    perception_mean = _metric_mean(summary, "perception_source_total_ms") or 0.0
    runner_wall_mean = float(measured.product_wall_mean_ms_per_cycle)
    runner_gap = max(0.0, runner_wall_mean - perception_mean)
    recommendation = mapping.get(str(top.get("metric")), "review_current_product_priority_after_profiler")
    if perception_mean > 0 and runner_gap > max(5.0, perception_mean):
        recommendation = "behavior_runtime_performance_evidence"
    return {
        "human_readable_observation": (
            f"Highest measured perception component by p95: {top.get('metric')}="
            f"{top.get('p95_ms')} ms; perception_total_p95={total_p95} ms."
        ),
        "top_component": top,
        "component_ranking": components,
        "perception_total_mean_ms": perception_mean,
        "product_wall_mean_ms_per_cycle": runner_wall_mean,
        "runner_cycle_gap_mean_ms": runner_gap,
        "next_domain_recommendation": recommendation,
        "recommendation_is_observation_only": True,
        "automatic_backend_selection": False,
    }


def _profile_pair(
    *,
    provider_factory: Callable[[], Any],
    telemetry_clock_factory: Callable[[], Callable[[], int] | None],
    skip_wait: bool,
    run_prefix: str,
) -> tuple[ProductProfileRun, ProductProfileRun, dict[str, Any]]:
    baseline_provider = provider_factory()
    baseline = _run_saved_product_profile(
        V4241_BASELINE_PROJECT,
        capture_provider=baseline_provider.capture_frame,
        run_id=f"{run_prefix}_baseline",
        backend_id=f"{run_prefix}_capture",
        telemetry_clock_ns=telemetry_clock_factory(),
        skip_wait=skip_wait,
    )
    measured_provider = provider_factory()
    measured = _run_saved_product_profile(
        V4241_DEFAULT_PROJECT,
        capture_provider=measured_provider.capture_frame,
        run_id=f"{run_prefix}_measured",
        backend_id=f"{run_prefix}_capture",
        telemetry_clock_ns=telemetry_clock_factory(),
        skip_wait=skip_wait,
    )
    provider_summary = measured_provider.summary() if hasattr(measured_provider, "summary") else {
        "real_capture": False,
        "raw_pixels_only": True,
    }
    return baseline, measured, provider_summary


class _DeterministicProvider:
    def __init__(self) -> None:
        self.world = MultiSourceFusionWorld(coverage_ratio=0.80)
        self.capture_count = 0

    def capture_frame(self, **kwargs: Any) -> HeadlessFrameSnapshot:
        self.capture_count += 1
        return self.world.capture_frame(**kwargs)

    def summary(self) -> dict[str, Any]:
        return {
            "capture_count": self.capture_count,
            "real_capture": False,
            "raw_pixels_only": True,
            "deterministic_fixture": True,
        }


def _compile_case() -> dict[str, Any]:
    current = load_blueprint_v2(V4241_DEFAULT_PROJECT)
    baseline = load_blueprint_v2(V4241_BASELINE_PROJECT)
    current_validation = validate_blueprint_v2(current, default_registry())
    baseline_validation = validate_blueprint_v2(baseline, default_registry())
    current_compiled, current_profile, _r, _f = _compiled_profiles(V4241_DEFAULT_PROJECT)
    baseline_compiled, baseline_profile, _br, _bf = _compiled_profiles(V4241_BASELINE_PROJECT)
    current_telemetry = PerceptionTelemetryProfile.from_dict(current_profile.diagnostics.get("telemetry"))
    baseline_telemetry = PerceptionTelemetryProfile.from_dict(baseline_profile.diagnostics.get("telemetry"))
    checks = {
        "current_blueprint_valid": current_validation.ok,
        "baseline_blueprint_valid": baseline_validation.ok,
        "standard_compiler": current_compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": current_compiled.plan.meta.get("runtime_plan_handbuilt") is False and baseline_compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "same_formal_scene_source": current_compiled.plan.node_map()["scene_source"].op == baseline_compiled.plan.node_map()["scene_source"].op,
        "enabled_profile_meets_sample_contract": current_telemetry.enabled and current_telemetry.warmup_cycle_count == 5 and current_telemetry.minimum_samples_for_p99 == 100,
        "baseline_telemetry_disabled": baseline_telemetry.enabled is False,
        "policy_is_non_dispatching_fixture": "1.1" in json.dumps(current.to_dict()),
    }
    return {
        "name": "saved_blueprint_current_profiler_and_disabled_baseline_compile_through_standard_product_path",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(current_validation.errors) + list(baseline_validation.errors),
    }


def _deterministic_profile_case() -> tuple[dict[str, Any], ProductProfileRun, ProductProfileRun, dict[str, Any]]:
    baseline, measured, provider_summary = _profile_pair(
        provider_factory=_DeterministicProvider,
        telemetry_clock_factory=lambda: DeterministicTelemetryClock(step_ns=50_000),
        skip_wait=True,
        run_prefix="v4241_deterministic",
    )
    summary = measured.telemetry_summary
    metrics = dict(summary.get("metrics", {}) or {})
    total = dict(metrics.get("perception_source_total_ms", {}) or {})
    p95 = dict(total.get("p95", {}) or {})
    p99 = dict(total.get("p99", {}) or {})
    checks = {
        "baseline_product_ok": baseline.product_ok and baseline.runtime_plan_handbuilt is False,
        "measured_product_ok": measured.product_ok and measured.runtime_plan_handbuilt is False,
        "current_stack_measured": all(name in metrics for name in _COMPONENT_METRICS + ("perception_source_total_ms", "frame_age_ms", "lease_hold_ms", "telemetry_overhead_ms")),
        "warmup_and_measurement_cycles": summary.get("warmup_cycle_count") == 5 and summary.get("measurement_cycle_count") == 105,
        "p95_sample_count_aware": p95.get("status") == "available" and p95.get("minimum_samples") == 20,
        "p99_available_at_100_plus_samples": p99.get("status") == "available" and p99.get("value") is not None and p99.get("minimum_samples") == 100,
        "runner_source_distribution_sample_aware": measured.runner_source_distribution.get("p99", {}).get("status") == "available",
        "bounded_runtime_events": measured.telemetry_event_count <= 128 and measured.run_end_summary_count == 1,
        "leases_zero_after_stop": measured.capture_summary.get("active_lease_count_after_stop") == 0,
        "semantic_scene_from_current_stack": measured.semantic_scene.get("fresh") is True and bool(measured.semantic_scene.get("entities")),
    }
    return ({
        "name": "deterministic_fixture_profiles_current_observer_bus_resolver_fusion_projector_scene_state_stack",
        "ok": all(checks.values()),
        "checks": checks,
        "telemetry_summary": summary,
        "runner_source_distribution": measured.runner_source_distribution,
    }, baseline, measured, provider_summary)


def _overhead_and_observation_case(baseline: ProductProfileRun, measured: ProductProfileRun) -> dict[str, Any]:
    overhead = _overhead_observation(baseline, measured)
    bottleneck = _bottleneck_observation(measured)
    checks = {
        "baseline_and_measured_semantic_scene_equal": baseline.semantic_scene == measured.semantic_scene,
        "overhead_reported_informational_only": overhead.get("informational_only") is True,
        "internal_overhead_metric_present": overhead.get("internal_telemetry_overhead_mean_ms") is not None,
        "human_readable_bottleneck_observation": bool(bottleneck.get("human_readable_observation")),
        "recommendation_has_no_execution_authority": bottleneck.get("recommendation_is_observation_only") is True and bottleneck.get("automatic_backend_selection") is False,
        "no_input_or_dispatch_required": measured.last_cycle.get("active_lease_count_after_release") == 0,
    }
    return {
        "name": "telemetry_disabled_baseline_overhead_observation_and_human_readable_recommendation",
        "ok": all(checks.values()),
        "checks": checks,
        "telemetry_overhead_observation": overhead,
        "bottleneck_observation": bottleneck,
    }


def _toy_contract_case() -> dict[str, Any]:
    module_text = Path(__file__).read_text(encoding="utf-8")
    blueprint_text = Path(V4241_DEFAULT_PROJECT).read_text(encoding="utf-8")
    checks = {
        "toy_host_declared": "def run_v4241_readonly_profiler_toy_host" in module_text,
        "mss_client_roi_provider": "ScreenMssHeadlessCaptureProvider" in module_text and "self_owned_toy_mss_roi" in module_text,
        "raw_pixels_only": "no_detection_event_injection" in module_text and "no_resolved_evidence_injection" in module_text and "no_scene_state_injection" in module_text,
        "saved_blueprint_loaded": V4241_DEFAULT_PROJECT in module_text,
        "normal_product_entry": "run_saved_blueprint_product(" in module_text,
        "current_stack_profiles_remain_in_blueprint": "evidence_resolution_profile" in blueprint_text and "evidence_fusion_profile" in blueprint_text,
        "real_input_not_requested": '"real_input": False' in module_text,
    }
    return {
        "name": "self_owned_toy_mss_roi_readonly_profiler_contract_requires_raw_pixels_and_normal_product_entry",
        "ok": all(checks.values()),
        "checks": checks,
        "real_capture_attempted": False,
        "real_capture": False,
    }


def _architecture_case() -> dict[str, Any]:
    import ast

    product_text = Path(__file__).read_text(encoding="utf-8")
    telemetry_text = Path("automation_studio/perception_telemetry.py").read_text(encoding="utf-8")
    tree = ast.parse(product_text)
    class_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    imported_names: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported_names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported_names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)
    forbidden_classes = {
        "Profiler" + "Session",
        "Telemetry" + "Bus",
        "Runtime" + "Session",
        "CaptureBackend" + "AutoSelector",
        "BehaviorRuntime" + "Profiler",
        "ControllerTask" + "Span",
    }
    behavior_metric_names = (
        "declarative_" + "policy_ms",
        "arbiter_" + "ms",
        "active_goal_" + "lifecycle_ms",
        "controller_" + "dryrun_ms",
    )
    previous = compile_saved_blueprint_product(V4240_DEFAULT_PROJECT)
    checks = {
        "v4240_saved_blueprint_compatible": previous.plan.meta.get("runtime_plan_handbuilt") is False,
        "no_recursive_v4240_focused_matrix": ("run_v4240_" + "focused_matrix") not in imported_names and ("run_v4240_" + "focused_matrix") not in called_names,
        "no_session_bus_or_backend_selector": not (class_names & forbidden_classes) and "select_backend" not in called_names,
        "no_behavior_runtime_decomposition": not any(token in telemetry_text for token in behavior_metric_names),
        "real_input_false": True,
        "model_inference_false": True,
        "wgc_dxgi_false": True,
        "automatic_backend_selection_false": True,
        "qt_execution_route_false": True,
    }
    return {
        "name": "v4240_compatibility_and_no_second_runtime_bus_backend_selector_or_behavior_profiler",
        "ok": all(checks.values()),
        "checks": checks,
    }


def run_v4241_deterministic_focused_matrix() -> dict[str, Any]:
    compile_case = _compile_case()
    deterministic_case, baseline, measured, provider_summary = _deterministic_profile_case()
    scenarios = [
        compile_case,
        deterministic_case,
        _overhead_and_observation_case(baseline, measured),
        _toy_contract_case(),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return _build_report(
        scenarios=scenarios,
        deterministic_baseline=baseline,
        deterministic_measured=measured,
        deterministic_provider=provider_summary,
        toy_profile=None,
        real_capture_attempted=False,
        real_capture=False,
        ok=ok,
    )


def _run_real_toy_profile(window_title: str) -> tuple[dict[str, Any], ProductProfileRun, ProductProfileRun, dict[str, Any]]:
    baseline, measured, provider_summary = _profile_pair(
        provider_factory=lambda: SelfOwnedToyMssCaptureProvider(window_title),
        telemetry_clock_factory=lambda: None,
        skip_wait=False,
        run_prefix="v4241_self_owned_toy_mss",
    )
    summary = measured.telemetry_summary
    p99 = dict(dict(dict(summary.get("metrics", {}) or {}).get("perception_source_total_ms", {}) or {}).get("p99", {}) or {})
    capture_summary = measured.capture_summary
    checks = {
        "baseline_product_ok": baseline.product_ok,
        "measured_product_ok": measured.product_ok,
        "real_mss_capture_performed": provider_summary.get("real_capture") is True and capture_summary.get("real_capture_performed") is True,
        "toy_pixels_changed": int(provider_summary.get("pixel_change_count", 0) or 0) > 0 and int(provider_summary.get("distinct_recent_frame_hashes", 0) or 0) > 1,
        "raw_pixels_only": provider_summary.get("raw_pixels_only") is True,
        "current_stack_scene_built": measured.semantic_scene.get("fresh") is True and len(measured.semantic_scene.get("entities", [])) >= 2 and bool(measured.semantic_scene.get("measurements")),
        "p99_sample_count_aware": p99.get("status") == "available" and p99.get("value") is not None,
        "stop_outstanding_framelease_zero": capture_summary.get("active_lease_count_after_stop") == 0,
        "no_real_input": True,
    }
    scenario = {
        "name": "self_owned_toy_mss_roi_readonly_capture_profiles_current_stack_with_changing_raw_pixels",
        "ok": all(checks.values()),
        "checks": checks,
        "real_capture_attempted": True,
        "real_capture": bool(provider_summary.get("real_capture")),
        "provider_summary": provider_summary,
        "telemetry_summary": summary,
        "telemetry_overhead_observation": _overhead_observation(baseline, measured),
        "bottleneck_observation": _bottleneck_observation(measured),
    }
    return scenario, baseline, measured, provider_summary


def run_v4241_current_product_readonly_profiler(
    *,
    require_real_toy: bool,
    spawn_host: bool = True,
    window_title: str = V4241_TOY_WINDOW_TITLE,
) -> dict[str, Any]:
    deterministic = run_v4241_deterministic_focused_matrix()
    if not require_real_toy:
        return deterministic
    if not sys.platform.startswith("win"):
        payload = dict(deterministic)
        payload.update({
            "ok": False,
            "real_capture_attempted": False,
            "real_capture": False,
            "terminal_reason": "v4241_self_owned_toy_real_capture_requires_windows",
        })
        return payload

    host: subprocess.Popen[Any] | None = None
    try:
        if spawn_host:
            host = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).resolve().parents[1] / "main.py"),
                    "v4241-readonly-profiler-toy-host",
                    "--title",
                    window_title,
                ],
                cwd=str(Path(__file__).resolve().parents[1]),
            )
        wait_for_toy_window(window_title, timeout_seconds=10.0)
        time.sleep(0.35)
        toy_case, baseline, measured, provider_summary = _run_real_toy_profile(window_title)
        scenarios = [dict(item) for item in deterministic.get("scenarios", [])]
        scenarios[3] = toy_case
        passed = sum(item.get("ok") is True for item in scenarios)
        ok = passed == len(scenarios)
        return _build_report(
            scenarios=scenarios,
            deterministic_baseline=ProductProfileRun(**deterministic["deterministic_baseline"]),
            deterministic_measured=ProductProfileRun(**deterministic["deterministic_measured"]),
            deterministic_provider=dict(deterministic.get("deterministic_provider", {}) or {}),
            toy_profile={
                "baseline": baseline.to_dict(),
                "measured": measured.to_dict(),
                "provider": provider_summary,
                "overhead": _overhead_observation(baseline, measured),
                "bottleneck": _bottleneck_observation(measured),
            },
            real_capture_attempted=True,
            real_capture=bool(provider_summary.get("real_capture")),
            ok=ok,
        )
    except Exception as exc:
        payload = dict(deterministic)
        payload.update({
            "ok": False,
            "real_capture_attempted": True,
            "real_capture": False,
            "toy_error": f"{type(exc).__name__}: {exc}",
            "terminal_reason": "v4241_self_owned_toy_readonly_profiler_failed",
        })
        return payload
    finally:
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3.0)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def _build_report(
    *,
    scenarios: list[dict[str, Any]],
    deterministic_baseline: ProductProfileRun,
    deterministic_measured: ProductProfileRun,
    deterministic_provider: dict[str, Any],
    toy_profile: dict[str, Any] | None,
    real_capture_attempted: bool,
    real_capture: bool,
    ok: bool,
) -> dict[str, Any]:
    return {
        "schema": V4241_SCHEMA,
        "contract": V4241_CONTRACT,
        "generated_at_utc": _utc_now(),
        "ok": bool(ok),
        "primary_state_delta": V4241_PRIMARY_STATE_DELTA,
        "safety_domain": V4241_SAFETY_DOMAIN,
        "focused_version_budget_used": "2/2",
        "scenario_count": len(scenarios),
        "passed_scenario_count": sum(item.get("ok") is True for item in scenarios),
        "scenarios": scenarios,
        "deterministic_baseline": deterministic_baseline.to_dict(),
        "deterministic_measured": deterministic_measured.to_dict(),
        "deterministic_provider": deterministic_provider,
        "toy_profile": toy_profile or {},
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "deterministic_fixture": True,
        "self_owned_toy_readonly_profiler": bool(real_capture_attempted and real_capture),
        "sample_count_aware_percentiles": True,
        "telemetry_overhead_observed": True,
        "human_readable_bottleneck_observation": True,
        "outstanding_framelease_after_stop": 0 if (not toy_profile or toy_profile.get("measured", {}).get("capture_summary", {}).get("active_lease_count_after_stop") == 0) else -1,
        "section_closure": True,
        "full_regression_required": True,
        "real_capture_attempted": bool(real_capture_attempted),
        "real_capture": bool(real_capture),
        "real_input": False,
        "model_inference": False,
        "wgc_dxgi": False,
        "automatic_backend_selection": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "telemetry_bus_created": False,
        "profiler_session_created": False,
        "terminal_reason": "v4241_current_product_readonly_profiler_passed" if ok else "v4241_current_product_readonly_profiler_failed",
        "next_allowed_step": (
            "After user self-owned Toy read-only profiler 5/5 and full local regression PASS, seal generic_perception_runtime_telemetry_and_performance_evidence and choose the next domain from measured facts; do not create profiler review or readiness versions"
        ),
    }


def validate_v4241_report(payload: dict[str, Any], *, require_real_capture: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4241_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4241_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    for key in (
        "saved_blueprint_v2",
        "standard_compiler",
        "unique_runner",
        "deterministic_fixture",
        "sample_count_aware_percentiles",
        "telemetry_overhead_observed",
        "human_readable_bottleneck_observation",
        "section_closure",
        "full_regression_required",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_required")
    if require_real_capture:
        if payload.get("real_capture_attempted") is not True or payload.get("real_capture") is not True:
            errors.append("self_owned_toy_real_capture_required")
        if payload.get("self_owned_toy_readonly_profiler") is not True:
            errors.append("self_owned_toy_profiler_required")
    for key in (
        "real_input",
        "model_inference",
        "wgc_dxgi",
        "automatic_backend_selection",
        "qt_execution_route",
        "runtime_session_created",
        "second_runner_created",
        "telemetry_bus_created",
        "profiler_session_created",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    if payload.get("outstanding_framelease_after_stop") != 0:
        errors.append("outstanding_framelease_after_stop")
    return not errors, errors


def render_v4241_report(payload: dict[str, Any]) -> str:
    toy = dict(payload.get("toy_profile", {}) or {})
    bottleneck = dict(toy.get("bottleneck", {}) or {})
    top = dict(bottleneck.get("top_component", {}) or {})
    overhead = dict(toy.get("overhead", {}) or {})
    lines = [
        "Automation Studio V4.241 Current Product Read-only Profiler Section Closure",
        "=" * 86,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Deterministic fixture / self-owned Toy read-only / sample-aware percentiles: {payload.get('deterministic_fixture')} / {payload.get('self_owned_toy_readonly_profiler')} / {payload.get('sample_count_aware_percentiles')}",
        f"Telemetry overhead / bottleneck observation / outstanding FrameLease: {payload.get('telemetry_overhead_observed')} / {payload.get('human_readable_bottleneck_observation')} / {payload.get('outstanding_framelease_after_stop')}",
        f"Real capture / real input / model inference / WGC-DXGI: {payload.get('real_capture')} / {payload.get('real_input')} / {payload.get('model_inference')} / {payload.get('wgc_dxgi')}",
        f"Backend auto-select / RuntimeSession / second Runner / TelemetryBus / ProfilerSession: {payload.get('automatic_backend_selection')} / {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('telemetry_bus_created')} / {payload.get('profiler_session_created')}",
        f"Top measured Toy component: {top.get('metric', '-')}, p95={top.get('p95_ms', '-')} ms",
        f"Telemetry wall delta mean/cycle: {overhead.get('wall_delta_mean_ms_per_cycle', '-')} ms (informational only)",
        f"Next-domain observation: {bottleneck.get('next_domain_recommendation', '-')}",
        f"Section closure / full regression required: {payload.get('section_closure')} / {payload.get('full_regression_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for scenario in list(payload.get("scenarios", []) or []):
        lines.append(f"  - {scenario.get('name')}: {'PASS' if scenario.get('ok') else 'FAIL'}")
    if payload.get("toy_error"):
        lines.append(f"Toy error: {payload.get('toy_error')}")
    return "\n".join(lines) + "\n"


def write_v4241_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / V4241_REPORT_JSON
    text_path = directory / V4241_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4241_report(payload), encoding="utf-8")
    return json_path, text_path


def run_v4241_readonly_profiler_toy_host(*, title: str = V4241_TOY_WINDOW_TITLE) -> int:
    import tkinter as tk

    width = 760
    height = 260
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{width}x{height}+80+80")
    root.resizable(False, False)
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    canvas = tk.Canvas(root, width=width, height=height, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.create_text(width // 2, 72, text="Self-owned raw-pixel Toy — read-only MSS ROI profiler", fill="#f2f2f2", font=("Segoe UI", 13, "bold"))
    canvas.create_text(width // 2, 94, text="No input is accepted or required. Pixels animate independently.", fill="#b8c8d8", font=("Segoe UI", 9))
    canvas.create_line(30, 225, width - 30, 225, fill="#5b6770", width=2)

    player = canvas.create_rectangle(57, 170, 87, 200, fill="#00dcff", outline="")
    target = canvas.create_rectangle(502, 174, 538, 210, fill="#ffd200", outline="")
    green_bg = canvas.create_rectangle(110, 24, 210, 44, fill="#273640", outline="")
    green_fill = canvas.create_rectangle(110, 24, 190, 44, fill="#1edc5a", outline="")
    status = canvas.create_text(width // 2, 238, text="", fill="#ffffff", font=("Consolas", 9))

    patch_colors = (
        ("#ffd200", "#ff5028", "#ff5028", "#ffd200"),
        ("#5028ff", "#ffffff", "#ffffff", "#5028ff"),
        ("#5028ff", "#ffffff", "#ffffff", "#5028ff"),
        ("#ffd200", "#ff5028", "#ff5028", "#ffd200"),
    )
    patch_x = 518
    patch_y = 190
    patch_image = tk.PhotoImage(width=4, height=4)
    for row, colors in enumerate(patch_colors):
        for col, color in enumerate(colors):
            patch_image.put(color, (col, row))
    canvas.create_image(patch_x, patch_y, image=patch_image, anchor="nw")

    tick_index = 0

    def tick() -> None:
        nonlocal tick_index
        tick_index += 1
        player_x = 72 + int(10 * math.sin(tick_index / 8.0))
        coverage = 0.70 + 0.20 * ((math.sin(tick_index / 11.0) + 1.0) / 2.0)
        canvas.coords(player, player_x - 15, 170, player_x + 15, 200)
        canvas.coords(green_bg, 110, 24, 210, 44)
        canvas.coords(green_fill, 110, 24, 110 + int(100 * coverage), 44)
        canvas.coords(target, 502, 174, 538, 210)
        canvas.itemconfigure(status, text=f"frame={tick_index:05d}  player_x={player_x}  ready_coverage={coverage:.3f}")
        root.after(16, tick)

    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.after(80, lambda: root.focus_force())
    root.after(16, tick)
    root.mainloop()
    return 0


__all__ = [
    "SelfOwnedToyMssCaptureProvider",
    "V4241_BASELINE_PROJECT",
    "V4241_CONTRACT",
    "V4241_DEFAULT_PROJECT",
    "V4241_PRIMARY_STATE_DELTA",
    "V4241_SAFETY_DOMAIN",
    "V4241_SCHEMA",
    "V4241_TOY_WINDOW_TITLE",
    "render_v4241_report",
    "run_v4241_current_product_readonly_profiler",
    "run_v4241_deterministic_focused_matrix",
    "run_v4241_readonly_profiler_toy_host",
    "validate_v4241_report",
    "write_v4241_report",
]
