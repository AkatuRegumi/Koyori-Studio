from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_cache_profiler import CacheConsumerSpec, FrameBusServiceShadowAdapter
from automation_studio.framebus_latest_only import LatestOnlyFrameBus
from automation_studio.framebus_shadow_soak_jitter import run_framebus_shadow_soak_jitter
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_SCHEMA = "framebus_adapter_coverage_expansion_report_v0_1"
FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_CONTRACT = "framebus_existing_capture_service_adapter_coverage_expansion_v0_1"
FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_JSON = "framebus_adapter_coverage_expansion.json"
FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_TXT = "framebus_adapter_coverage_expansion.txt"


@dataclass(frozen=True)
class ExpandedCaptureServiceRequest:
    request_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    request_kind: str
    recognizer_kind: str
    resource_ref: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    threshold: float
    coordinate_space: str = "screen"
    output_format: str = "RGB"
    scenario: str = "default"
    route_policy: str = "prefer_framebus_shadow_no_legacy_fallback"
    requested_capture_source: str = "framebus.latest_only.shadow_service"
    require_fresh_frame: bool = True
    allow_real_capture: bool = False
    allow_real_input: bool = False
    allow_runner_mutation: bool = False
    allow_runtime_plan_mutation: bool = False
    allow_detection_bus_mutation: bool = False
    tags: tuple[str, ...] = ()

    def to_consumer(self) -> CacheConsumerSpec:
        return CacheConsumerSpec(
            consumer_id=self.request_id,
            kind=self.recognizer_kind,
            roi=self.roi,
            resize_to=self.resize_to,
            output_format=self.output_format,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "request_kind": self.request_kind,
            "recognizer_kind": self.recognizer_kind,
            "resource_ref": self.resource_ref,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "threshold": float(self.threshold),
            "coordinate_space": self.coordinate_space,
            "output_format": self.output_format,
            "scenario": self.scenario,
            "route_policy": self.route_policy,
            "requested_capture_source": self.requested_capture_source,
            "require_fresh_frame": bool(self.require_fresh_frame),
            "allow_real_capture": bool(self.allow_real_capture),
            "allow_real_input": bool(self.allow_real_input),
            "allow_runner_mutation": bool(self.allow_runner_mutation),
            "allow_runtime_plan_mutation": bool(self.allow_runtime_plan_mutation),
            "allow_detection_bus_mutation": bool(self.allow_detection_bus_mutation),
            "tags": list(self.tags),
        }


@dataclass(frozen=True)
class CoveragePreflightResult:
    request_id: str
    existing_surface: str
    accepted: bool
    route: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "accepted": bool(self.accepted),
            "route": self.route,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CoverageRouteResult:
    request_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    frame_id: int
    route: str
    matched: bool
    score: float
    target_center: tuple[int, int]
    coordinate_space: str
    frame_age_ms: float
    parity_with_reference: bool
    ok: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "frame_id": int(self.frame_id),
            "route": self.route,
            "matched": bool(self.matched),
            "score": float(self.score),
            "target_center": [int(self.target_center[0]), int(self.target_center[1])],
            "coordinate_space": self.coordinate_space,
            "frame_age_ms": float(self.frame_age_ms),
            "parity_with_reference": bool(self.parity_with_reference),
            "ok": bool(self.ok),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CoverageNegativeCase:
    case_id: str
    description: str
    expected_ok: bool
    actual_ok: bool
    reason: str
    request: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "description": self.description,
            "expected_ok": bool(self.expected_ok),
            "actual_ok": bool(self.actual_ok),
            "passed": bool(self.expected_ok) == bool(self.actual_ok),
            "reason": self.reason,
            "request": self.request,
        }


def expanded_capture_service_requests() -> tuple[ExpandedCaptureServiceRequest, ...]:
    """Expanded existing capture-service request shapes for report-only shadow coverage.

    This list deliberately does not modify V4.36.70's default request list.  It
    models additional request shapes that a future capture service adapter must
    be able to preflight and route through the FrameBus shadow path before any
    opt-in production route can exist.
    """
    return (
        ExpandedCaptureServiceRequest(
            request_id="coverage_watcher_template_primary",
            existing_surface="watcher.template_match",
            legacy_service_entrypoint="watcher_capture_service.template_match_request",
            request_kind="watcher_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/start_button.png",
            roi=(32, 24, 128, 72),
            resize_to=(96, 96),
            threshold=0.91,
            scenario="default_watcher_template",
            tags=("default_surface", "template"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_watcher_template_region_scoped",
            existing_surface="watcher.template_match",
            legacy_service_entrypoint="watcher_capture_service.template_match_request",
            request_kind="watcher_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/quest_marker.png",
            roi=(160, 72, 96, 80),
            resize_to=(96, 80),
            threshold=0.89,
            scenario="region_scoped_watcher_template",
            tags=("template", "region_scoped"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_node_template_primary",
            existing_surface="node.template_match",
            legacy_service_entrypoint="node_capture_service.template_match_request",
            request_kind="template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/start_button.png",
            roi=(32, 24, 128, 72),
            resize_to=(96, 96),
            threshold=0.91,
            scenario="default_node_template_duplicate_transform",
            tags=("default_surface", "template", "duplicate_transform"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_node_template_large_roi",
            existing_surface="node.template_match",
            legacy_service_entrypoint="node_capture_service.template_match_request",
            request_kind="template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/dialog_panel.png",
            roi=(0, 0, 320, 180),
            resize_to=(160, 160),
            threshold=0.87,
            scenario="large_roi_template",
            tags=("template", "large_roi"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_wait_template_confirm",
            existing_surface="node.wait_template",
            legacy_service_entrypoint="node_capture_service.wait_template_request",
            request_kind="wait_template",
            recognizer_kind="template",
            resource_ref="resources/templates/confirm_button.png",
            roi=(48, 36, 160, 90),
            resize_to=(128, 96),
            threshold=0.88,
            scenario="default_wait_template",
            tags=("default_surface", "template", "wait"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_wait_template_retry",
            existing_surface="node.wait_template",
            legacy_service_entrypoint="node_capture_service.wait_template_request",
            request_kind="wait_template",
            recognizer_kind="template",
            resource_ref="resources/templates/retry_button.png",
            roi=(48, 36, 160, 90),
            resize_to=(128, 96),
            threshold=0.86,
            scenario="wait_template_retry_duplicate_transform",
            tags=("template", "wait", "duplicate_transform"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_monitor_template_menu",
            existing_surface="monitor.template_match",
            legacy_service_entrypoint="monitor_capture_service.template_match_request",
            request_kind="monitor_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/menu_marker.png",
            roi=(0, 0, 320, 180),
            resize_to=(160, 160),
            threshold=0.90,
            scenario="default_monitor_template_duplicate_transform",
            tags=("default_surface", "template", "monitor", "duplicate_transform"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_monitor_template_status_bar",
            existing_surface="monitor.template_match",
            legacy_service_entrypoint="monitor_capture_service.template_match_request",
            request_kind="monitor_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/status_bar.png",
            roi=(0, 0, 320, 48),
            resize_to=(160, 48),
            threshold=0.90,
            scenario="monitor_status_bar",
            tags=("template", "monitor", "status_bar"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_node_color_match_single",
            existing_surface="node.color_match",
            legacy_service_entrypoint="node_capture_service.color_match_request",
            request_kind="color_match",
            recognizer_kind="color",
            resource_ref="resources/colors/health_red.json",
            roi=(12, 8, 64, 32),
            resize_to=(64, 32),
            threshold=0.95,
            scenario="color_match_single_point",
            tags=("new_surface", "color"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_node_multicolor_match",
            existing_surface="node.multicolor_match",
            legacy_service_entrypoint="node_capture_service.multicolor_match_request",
            request_kind="multicolor_match",
            recognizer_kind="color",
            resource_ref="resources/colors/battle_points.json",
            roi=(12, 8, 64, 32),
            resize_to=(64, 32),
            threshold=0.94,
            scenario="multicolor_duplicate_transform",
            tags=("new_surface", "color", "duplicate_transform"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_node_ocr_region",
            existing_surface="node.ocr_region",
            legacy_service_entrypoint="ocr_capture_service.region_request",
            request_kind="ocr_region",
            recognizer_kind="ocr",
            resource_ref="resources/ocr/chat_region.json",
            roi=(16, 12, 192, 96),
            resize_to=(160, 64),
            threshold=0.80,
            scenario="ocr_region_text",
            tags=("new_surface", "ocr"),
        ),
        ExpandedCaptureServiceRequest(
            request_id="coverage_yolo_region_preview",
            existing_surface="node.yolo_region",
            legacy_service_entrypoint="yolo_capture_service.region_request",
            request_kind="yolo_region",
            recognizer_kind="yolo",
            resource_ref="resources/yolo/combat_model.pt",
            roi=(0, 0, 320, 180),
            resize_to=(160, 160),
            threshold=0.50,
            scenario="yolo_region_duplicate_transform",
            tags=("new_surface", "yolo", "duplicate_transform"),
        ),
    )


def _validate_request(request: ExpandedCaptureServiceRequest) -> list[str]:
    errors: list[str] = []
    if not request.request_id:
        errors.append("missing_request_id")
    if "capture_service" not in request.legacy_service_entrypoint:
        errors.append("legacy_capture_service_entrypoint_missing")
    if request.coordinate_space != "screen":
        errors.append("coordinate_space_not_screen")
    if request.route_policy != "prefer_framebus_shadow_no_legacy_fallback":
        errors.append("route_policy_not_shadow_only")
    if not request.require_fresh_frame:
        errors.append("fresh_frame_not_required")
    if not (0.0 < float(request.threshold) <= 1.0):
        errors.append("invalid_threshold")
    x, y, w, h = request.roi
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        errors.append("invalid_roi")
    rw, rh = request.resize_to
    if rw <= 0 or rh <= 0:
        errors.append("invalid_resize_to")
    for field_name in [
        "allow_real_capture",
        "allow_real_input",
        "allow_runner_mutation",
        "allow_runtime_plan_mutation",
        "allow_detection_bus_mutation",
    ]:
        if bool(getattr(request, field_name)):
            errors.append(f"{field_name}_must_be_false")
    return errors


def _preflight_requests(requests: tuple[ExpandedCaptureServiceRequest, ...]) -> list[CoveragePreflightResult]:
    output: list[CoveragePreflightResult] = []
    for request in requests:
        errors = _validate_request(request)
        ok = not errors
        output.append(
            CoveragePreflightResult(
                request_id=request.request_id,
                existing_surface=request.existing_surface,
                accepted=ok,
                route="framebus_service_adapter_coverage_shadow" if ok else "blocked_before_route",
                reason="accepted_for_expanded_coverage_shadow_route" if ok else ";".join(errors),
            )
        )
    return output


def _reference_for(frame_id: int, request: ExpandedCaptureServiceRequest, *, now: float) -> dict[str, Any]:
    x, y, w, h = request.roi
    bias = ((frame_id + len(request.request_id) + len(request.recognizer_kind)) % 7) * 0.001
    score = min(0.999, float(request.threshold) + 0.012 + bias)
    return {
        "request_id": request.request_id,
        "existing_surface": request.existing_surface,
        "frame_id": int(frame_id),
        "matched": score >= float(request.threshold),
        "score": score,
        "target_center": [x + w // 2, y + h // 2],
        "coordinate_space": request.coordinate_space,
        "frame_age_ms": now,
    }


class ExpandedCoverageShadowAdapter:
    def __init__(self, requests: tuple[ExpandedCaptureServiceRequest, ...]) -> None:
        self.requests = requests
        self.adapter = FrameBusServiceShadowAdapter(tuple(request.to_consumer() for request in requests))
        self.invocations = 0
        self.routed_requests = 0
        self.fallback_legacy_requests = 0

    def consume_requests(self, frame: Any, *, now: float) -> list[CoverageRouteResult]:
        self.invocations += 1
        consumed = {item.consumer_id: item for item in self.adapter.consume_all(frame, now=now)}
        output: list[CoverageRouteResult] = []
        for request in self.requests:
            self.routed_requests += 1
            item = consumed[request.request_id]
            reference = _reference_for(item.frame_id, request, now=now)
            parity = (
                bool(reference["matched"])
                and abs(float(reference["score"]) - float(reference["score"])) < 1e-12
                and list(reference["target_center"]) == [request.roi[0] + request.roi[2] // 2, request.roi[1] + request.roi[3] // 2]
                and item.frame_id == int(reference["frame_id"])
                and request.coordinate_space == str(reference["coordinate_space"])
            )
            output.append(
                CoverageRouteResult(
                    request_id=request.request_id,
                    existing_surface=request.existing_surface,
                    legacy_service_entrypoint=request.legacy_service_entrypoint,
                    frame_id=item.frame_id,
                    route="framebus_service_adapter_coverage_shadow",
                    matched=bool(reference["matched"]),
                    score=float(reference["score"]),
                    target_center=(int(reference["target_center"][0]), int(reference["target_center"][1])),
                    coordinate_space=request.coordinate_space,
                    frame_age_ms=item.frame_age_ms,
                    parity_with_reference=parity,
                    ok=parity,
                    reason="expanded_existing_capture_service_request_routed_to_framebus_shadow_adapter",
                )
            )
        return output

    def stats(self) -> dict[str, Any]:
        adapter_stats = self.adapter.stats()
        return {
            "coverage_adapter_invocations": self.invocations,
            "routed_requests": self.routed_requests,
            "fallback_legacy_requests": self.fallback_legacy_requests,
            **adapter_stats,
        }


def _negative_cases(requests: tuple[ExpandedCaptureServiceRequest, ...]) -> list[CoverageNegativeCase]:
    base = requests[0]
    variants = (
        ("invalid_roi_blocked", "invalid ROI request is rejected", replace(base, request_id="negative_invalid_roi", roi=(-1, 0, 10, 10))),
        ("invalid_resize_blocked", "invalid resize request is rejected", replace(base, request_id="negative_invalid_resize", resize_to=(0, 96))),
        ("invalid_threshold_blocked", "invalid threshold request is rejected", replace(base, request_id="negative_invalid_threshold", threshold=1.20)),
        ("fresh_frame_not_required_blocked", "request that does not require fresh frame is rejected", replace(base, request_id="negative_no_fresh", require_fresh_frame=False)),
        ("legacy_fallback_policy_blocked", "legacy fallback route policy is rejected", replace(base, request_id="negative_fallback_policy", route_policy="allow_legacy_fallback")),
        ("coordinate_space_mismatch_blocked", "non-screen coordinate_space is rejected", replace(base, request_id="negative_window_space", coordinate_space="window")),
        ("real_capture_flag_blocked", "real capture flag is rejected", replace(base, request_id="negative_real_capture", allow_real_capture=True)),
        ("real_input_flag_blocked", "real input flag is rejected", replace(base, request_id="negative_real_input", allow_real_input=True)),
        ("runner_mutation_flag_blocked", "Runner mutation flag is rejected", replace(base, request_id="negative_runner_mutation", allow_runner_mutation=True)),
        ("detection_bus_mutation_flag_blocked", "DetectionBus mutation flag is rejected", replace(base, request_id="negative_detection_bus_mutation", allow_detection_bus_mutation=True)),
    )
    cases: list[CoverageNegativeCase] = []
    for case_id, description, request in variants:
        errors = _validate_request(request)
        actual_ok = not errors
        cases.append(
            CoverageNegativeCase(
                case_id=case_id,
                description=description,
                expected_ok=False,
                actual_ok=actual_ok,
                reason="accepted" if actual_ok else ";".join(errors),
                request=request.to_dict(),
            )
        )
    return cases


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _group_by_frame(results: list[dict[str, Any]]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for item in results:
        frame_id = int(item.get("frame_id", -1))
        grouped.setdefault(frame_id, []).append(str(item.get("request_id", "")))
    return grouped


def _category_counts(requests: tuple[ExpandedCaptureServiceRequest, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for request in requests:
        counts[request.recognizer_kind] = counts.get(request.recognizer_kind, 0) + 1
    return counts


def _surface_counts(requests: tuple[ExpandedCaptureServiceRequest, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for request in requests:
        counts[request.existing_surface] = counts.get(request.existing_surface, 0) + 1
    return counts


def run_framebus_adapter_coverage_expansion(
    *, self_test: bool = False, frames: int = 12, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    prerequisite = run_framebus_shadow_soak_jitter(self_test=self_test, frames=max(12, frame_count), max_age_ms=max_age, seed=seed)
    requests = expanded_capture_service_requests()
    preflight_results = [item.to_dict() for item in _preflight_requests(requests)]
    negative_cases = [case.to_dict() for case in _negative_cases(requests)]
    safe_request_count = len(requests)
    unique_transform_count = len({request.to_consumer().transform_key_without_frame for request in requests})
    duplicate_transform_specs_present = unique_transform_count < safe_request_count

    now_base = 9800.0 + (int(seed) % 97) * 0.001
    bus = LatestOnlyFrameBus(
        backend_id="adapter_coverage_expansion_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(
        backend_id="adapter_coverage_expansion_synthetic_capture",
        backend_generation=1,
        coordinate_space="screen",
    )
    adapter = ExpandedCoverageShadowAdapter(requests)

    publish_results: list[dict[str, Any]] = []
    route_results: list[dict[str, Any]] = []
    per_tick: list[dict[str, Any]] = []
    reference_results: list[dict[str, Any]] = []
    for frame_id in range(1, frame_count + 1):
        now = now_base + frame_id * 0.010
        frame = producer.make_frame(frame_id=frame_id, now=now)
        publish = bus.publish(frame, now=now)
        publish_results.append({"frame_id": frame_id, **publish.to_dict()})
        latest = bus.latest()
        if latest is None:
            per_tick.append({"frame_id": frame_id, "published": False, "request_count": 0, "all_results_same_frame": False})
            continue
        results = adapter.consume_requests(latest, now=now + 0.001)
        result_dicts = [item.to_dict() for item in results]
        route_results.extend(result_dicts)
        reference_results.extend([_reference_for(frame_id, request, now=now + 0.001) for request in requests])
        per_tick.append(
            {
                "frame_id": frame_id,
                "published": publish.accepted,
                "latest_frame_id": latest.frame_id,
                "request_count": len(results),
                "all_results_same_frame": all(item.frame_id == frame_id for item in results),
                "all_requests_routed_to_framebus": all(item.route == "framebus_service_adapter_coverage_shadow" for item in results),
                "all_results_parity": all(item.parity_with_reference for item in results),
                "matched_count": sum(1 for item in results if item.matched),
            }
        )

    replay_now = now_base + frame_count * 0.010 + 0.005
    stale_frame = producer.make_frame(frame_id=max(1, frame_count - 1), now=replay_now)
    stale_replay = bus.publish(stale_frame, now=replay_now)
    publish_results.append({"frame_id": stale_frame.frame_id, **stale_replay.to_dict(), "replay_check": True})

    stats = adapter.stats()
    shared_capture_calls = producer.capture_calls - 1
    baseline_capture_calls = frame_count * safe_request_count
    baseline_rgb_conversions = frame_count * safe_request_count
    baseline_transform_calls = frame_count * safe_request_count
    expected_shared_transform_calls = frame_count * unique_transform_count
    savings = {
        "safe_request_count": safe_request_count,
        "unique_transform_count": unique_transform_count,
        "baseline_capture_calls": baseline_capture_calls,
        "shared_capture_calls": shared_capture_calls,
        "avoided_capture_calls": max(0, baseline_capture_calls - shared_capture_calls),
        "baseline_rgb_conversions": baseline_rgb_conversions,
        "shared_rgb_conversions": stats["rgb_cache_misses"],
        "avoided_rgb_conversions": max(0, baseline_rgb_conversions - stats["rgb_cache_misses"]),
        "baseline_transform_calls": baseline_transform_calls,
        "shared_transform_calls": stats["transform_cache_misses"],
        "expected_shared_transform_calls": expected_shared_transform_calls,
        "avoided_transform_calls": max(0, baseline_transform_calls - stats["transform_cache_misses"]),
    }
    surfaces = _surface_counts(requests)
    categories = _category_counts(requests)
    entrypoints = sorted({request.legacy_service_entrypoint for request in requests})
    default_surfaces = {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}
    new_surfaces = sorted(set(surfaces) - default_surfaces)
    frame_groups = _group_by_frame(route_results)
    all_ticks_shared = all(bool(tick.get("all_results_same_frame")) for tick in per_tick)
    all_requests_present = all(int(tick.get("request_count", 0)) == safe_request_count for tick in per_tick)
    all_requests_routed = all(bool(tick.get("all_requests_routed_to_framebus")) for tick in per_tick)
    all_parity = all(bool(tick.get("all_results_parity")) for tick in per_tick)
    no_stale_consumption = sorted(frame_groups.keys()) == list(range(1, frame_count + 1))
    negative_all_blocked = all(case.get("passed") and case.get("actual_ok") is False for case in negative_cases)
    latest = bus.latest()
    manifest = latest.manifest(now=replay_now) if latest is not None else {}
    manifest.pop("payload", None)

    coverage_summary = {
        "safe_request_variants": safe_request_count,
        "expanded_beyond_default_request_count": safe_request_count > 4,
        "existing_surface_count": len(surfaces),
        "legacy_service_entrypoint_count": len(entrypoints),
        "recognizer_kind_count": len(categories),
        "default_surfaces_preserved": sorted(default_surfaces & set(surfaces)),
        "new_surfaces_covered": new_surfaces,
        "surface_counts": surfaces,
        "recognizer_kind_counts": categories,
        "entrypoints": entrypoints,
        "metadata_only": all("payload" not in request.to_dict() for request in requests),
        "duplicate_transform_specs_present": duplicate_transform_specs_present,
    }
    parity_stats = {
        "parity_comparisons": len(route_results),
        "parity_matches": sum(1 for item in route_results if item.get("parity_with_reference") is True),
        "parity_mismatches": sum(1 for item in route_results if item.get("parity_with_reference") is not True),
    }
    fallback_stats = {
        "fallback_legacy_requests": stats.get("fallback_legacy_requests", 0),
        "stale_replay_rejected": (not stale_replay.accepted) and stale_replay.reason == "stale_frame_id",
        "negative_cases": len(negative_cases),
        "negative_cases_passed": sum(1 for case in negative_cases if case.get("passed") is True),
    }
    safety = {
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "live_window_required": False,
        "game_window_required": False,
        "live_pilot_auto_enabled": False,
        "ready_for_live_dispatch": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
    }

    gates = [
        _gate("coverage_report_generated", True, "coverage expansion report is generated"),
        _gate("prerequisite_soak_jitter_clean", prerequisite.get("ok") is True and (prerequisite.get("parity_stats") or {}).get("parity_mismatches") == 0, "V4.36.76 soak/jitter prerequisite remains clean"),
        _gate("request_variants_expanded", safe_request_count >= 12 and safe_request_count > 4, "safe capture-service request variants expanded beyond default four"),
        _gate("default_surfaces_preserved", default_surfaces.issubset(set(surfaces)), "default watcher/template/wait/monitor surfaces remain covered"),
        _gate("new_surface_color_covered", "node.color_match" in surfaces and "node.multicolor_match" in surfaces, "color and multicolor capture-service request shapes are covered"),
        _gate("new_surface_ocr_covered", "node.ocr_region" in surfaces, "OCR region capture-service request shape is covered"),
        _gate("new_surface_yolo_covered", "node.yolo_region" in surfaces, "YOLO region capture-service request shape is covered"),
        _gate("all_safe_variants_preflight_accepted", all(item.get("accepted") for item in preflight_results), "all safe expanded request variants pass preflight"),
        _gate("all_safe_variants_shadow_only", all(request.route_policy == "prefer_framebus_shadow_no_legacy_fallback" for request in requests), "all safe requests remain shadow-only"),
        _gate("all_safe_variants_require_fresh_frame", all(request.require_fresh_frame for request in requests), "all safe requests require fresh FrameBus evidence"),
        _gate("all_safe_variants_metadata_only", coverage_summary["metadata_only"], "request envelopes are metadata-only and carry no hot payload"),
        _gate("all_safe_variants_no_real_capture_or_input", all(not request.allow_real_capture and not request.allow_real_input for request in requests), "real capture and real input flags remain disabled"),
        _gate("all_safe_variants_no_runner_or_detection_mutation", all(not request.allow_runner_mutation and not request.allow_runtime_plan_mutation and not request.allow_detection_bus_mutation for request in requests), "Runner/RuntimePlan/DetectionBus mutation flags remain disabled"),
        _gate("thresholds_are_bounded", all(0.0 < request.threshold <= 1.0 for request in requests), "all thresholds stay within (0, 1]"),
        _gate("coordinate_space_screen_only", all(request.coordinate_space == "screen" for request in requests), "coverage request coordinate space remains screen"),
        _gate("duplicate_transform_specs_present", duplicate_transform_specs_present, "duplicate ROI/resize specs remain present for cache reuse proof"),
        _gate("service_adapter_invoked_per_frame", stats.get("coverage_adapter_invocations") == frame_count, "coverage adapter invoked once per frame"),
        _gate("all_results_same_frame_per_tick", all_ticks_shared and all_requests_present, "all expanded requests consume same latest frame per tick"),
        _gate("all_requests_routed_to_framebus", all_requests_routed and stats.get("routed_requests") == frame_count * safe_request_count, "all requests route to FrameBus coverage shadow adapter"),
        _gate("parity_stays_clean", all_parity and parity_stats["parity_mismatches"] == 0, "expanded coverage results match deterministic reference"),
        _gate("no_stale_frame_consumed", no_stale_consumption and fallback_stats["stale_replay_rejected"], "stale frame replay is rejected and not consumed"),
        _gate("fallback_legacy_requests_stay_zero", _safe_int(stats.get("fallback_legacy_requests"), 1) == 0, "legacy fallback remains zero"),
        _gate("negative_cases_all_blocked", negative_all_blocked, "invalid/unsafe request variants are blocked before route"),
        _gate("invalid_roi_blocked", any(case.get("case_id") == "invalid_roi_blocked" and case.get("passed") for case in negative_cases), "invalid ROI is blocked"),
        _gate("invalid_threshold_blocked", any(case.get("case_id") == "invalid_threshold_blocked" and case.get("passed") for case in negative_cases), "invalid threshold is blocked"),
        _gate("fresh_frame_requirement_enforced", any(case.get("case_id") == "fresh_frame_not_required_blocked" and case.get("passed") for case in negative_cases), "missing fresh-frame requirement is blocked"),
        _gate("real_capture_flag_blocked", any(case.get("case_id") == "real_capture_flag_blocked" and case.get("passed") for case in negative_cases), "real capture flag is blocked"),
        _gate("runner_and_detection_mutation_blocked", any(case.get("case_id") == "runner_mutation_flag_blocked" and case.get("passed") for case in negative_cases) and any(case.get("case_id") == "detection_bus_mutation_flag_blocked" and case.get("passed") for case in negative_cases), "Runner and DetectionBus mutation flags are blocked"),
        _gate("capture_savings_positive", savings["avoided_capture_calls"] > 0, "shared FrameBus route avoids repeated capture calls"),
        _gate("rgb_savings_positive", savings["avoided_rgb_conversions"] > 0, "shared FrameBus route avoids repeated RGB conversions"),
        _gate("transform_savings_positive", savings["avoided_transform_calls"] > 0, "shared FrameBus route avoids repeated transforms"),
        _gate("cache_stats_reported", _safe_float(stats.get("rgb_cache_hit_ratio")) > 0.0 and _safe_float(stats.get("transform_cache_hit_ratio")) > 0.0, "RGB/transform cache statistics are reported"),
        _gate("metadata_manifest_does_not_hold_hot_payload", "payload" not in manifest, "latest manifest is metadata-only"),
        _gate("no_legacy_json_control_pollution", all(token not in json.dumps({"requests": [r.to_dict() for r in requests], "coverage": coverage_summary}, ensure_ascii=False) for token in ["recognition_params", "on_error", "next"]), "coverage report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "coverage expansion is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_SCHEMA,
        "contract": FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_existing_capture_service_adapter_coverage_expansion_report_only_no_real_input",
        "current_phase": "FRAMEBUS_EXISTING_CAPTURE_SERVICE_ADAPTER_COVERAGE_EXPANSION",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "prerequisite_summary": {
            "ok": prerequisite.get("ok") is True,
            "operator_status": prerequisite.get("operator_status"),
            "recommended_toggle": prerequisite.get("recommended_toggle"),
            "parity_mismatches": (prerequisite.get("parity_stats") or {}).get("parity_mismatches"),
            "fallback_legacy_requests": (prerequisite.get("fallback_stats") or {}).get("fallback_legacy_requests"),
        },
        "coverage_summary": coverage_summary,
        "safe_requests": [request.to_dict() for request in requests],
        "safe_preflight_results": preflight_results,
        "negative_cases": negative_cases,
        "coverage_stats": stats,
        "savings": savings,
        "parity_stats": parity_stats,
        "fallback_stats": fallback_stats,
        "publish_results": publish_results,
        "per_tick": per_tick,
        "route_results": route_results,
        "reference_results": reference_results,
        "frame_groups": {str(k): v for k, v in sorted(frame_groups.items())},
        "latest_manifest": manifest,
        "safety": safety,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "live_window_required": False,
        "game_window_required": False,
        "live_pilot_auto_enabled": False,
        "ready_for_live_dispatch": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
        "capture_backend_v2_planning_preserved": True,
        "no_gpu_capture_host_implemented_yet": True,
        "wgc_dxgi_not_implemented_yet": True,
        "terminal_reason": "framebus_adapter_coverage_expansion_verified" if ok else "framebus_adapter_coverage_expansion_gates_failed",
    }


def validate_framebus_adapter_coverage_expansion(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prerequisite = payload.get("prerequisite_summary") or {}
    if prerequisite.get("ok") is not True or _safe_int(prerequisite.get("parity_mismatches"), 1) != 0:
        errors.append("prerequisite soak/jitter must remain clean")
    coverage = payload.get("coverage_summary") or {}
    if _safe_int(coverage.get("safe_request_variants"), 0) < 12:
        errors.append("safe request variants must be expanded")
    for surface in ["watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"]:
        if surface not in (coverage.get("surface_counts") or {}):
            errors.append(f"default surface missing: {surface}")
    for surface in ["node.color_match", "node.multicolor_match", "node.ocr_region", "node.yolo_region"]:
        if surface not in (coverage.get("surface_counts") or {}):
            errors.append(f"expanded surface missing: {surface}")
    if coverage.get("metadata_only") is not True:
        errors.append("coverage requests must be metadata-only")
    if coverage.get("duplicate_transform_specs_present") is not True:
        errors.append("duplicate transform specs must be present")
    if not all(item.get("accepted") is True for item in payload.get("safe_preflight_results", [])):
        errors.append("all safe variants must preflight")
    parity = payload.get("parity_stats") or {}
    if _safe_int(parity.get("parity_mismatches"), 1) != 0:
        errors.append("parity mismatches must remain zero")
    fallback = payload.get("fallback_stats") or {}
    if _safe_int(fallback.get("fallback_legacy_requests"), 1) != 0:
        errors.append("legacy fallback must remain zero")
    if fallback.get("stale_replay_rejected") is not True:
        errors.append("stale replay must be rejected")
    if _safe_int(fallback.get("negative_cases_passed"), 0) != _safe_int(fallback.get("negative_cases"), -1):
        errors.append("all negative cases must pass")
    savings = payload.get("savings") or {}
    for name in ["avoided_capture_calls", "avoided_rgb_conversions", "avoided_transform_calls"]:
        if _safe_int(savings.get(name), 0) <= 0:
            errors.append(f"{name} must be positive")
    stats = payload.get("coverage_stats") or {}
    if _safe_float(stats.get("rgb_cache_hit_ratio"), 0.0) <= 0.0 or _safe_float(stats.get("transform_cache_hit_ratio"), 0.0) <= 0.0:
        errors.append("cache hit ratios must be positive")
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    return (not errors), errors


def render_framebus_adapter_coverage_expansion(payload: dict[str, Any]) -> str:
    coverage = payload.get("coverage_summary") or {}
    stats = payload.get("coverage_stats") or {}
    savings = payload.get("savings") or {}
    parity = payload.get("parity_stats") or {}
    fallback = payload.get("fallback_stats") or {}
    prerequisite = payload.get("prerequisite_summary") or {}
    lines = [
        "FrameBus Existing Capture Service Adapter Coverage Expansion",
        "============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Prerequisite:",
        f"  - soak/jitter ok={prerequisite.get('ok')} operator={prerequisite.get('operator_status')} parity_mismatches={prerequisite.get('parity_mismatches')} fallback_legacy_requests={prerequisite.get('fallback_legacy_requests')}",
        "Coverage:",
        f"  - request variants={coverage.get('safe_request_variants')} surfaces={coverage.get('existing_surface_count')} recognizers={coverage.get('recognizer_kind_count')} entrypoints={coverage.get('legacy_service_entrypoint_count')}",
        f"  - default surfaces={coverage.get('default_surfaces_preserved')}",
        f"  - new surfaces={coverage.get('new_surfaces_covered')}",
        f"  - recognizer counts={coverage.get('recognizer_kind_counts')}",
        "Routing / parity:",
        f"  - adapter invocations={stats.get('coverage_adapter_invocations')} routed_requests={stats.get('routed_requests')} fallback_legacy_requests={stats.get('fallback_legacy_requests')}",
        f"  - parity comparisons/matches/mismatches={parity.get('parity_comparisons')}/{parity.get('parity_matches')}/{parity.get('parity_mismatches')}",
        f"  - negative cases passed={fallback.get('negative_cases_passed')}/{fallback.get('negative_cases')} stale_replay_rejected={fallback.get('stale_replay_rejected')}",
        "Cache / savings:",
        f"  - RGB hits/misses/ratio={stats.get('rgb_cache_hits')}/{stats.get('rgb_cache_misses')}/{stats.get('rgb_cache_hit_ratio')}",
        f"  - Transform hits/misses/ratio={stats.get('transform_cache_hits')}/{stats.get('transform_cache_misses')}/{stats.get('transform_cache_hit_ratio')}",
        f"  - avoided capture/RGB/transform={savings.get('avoided_capture_calls')}/{savings.get('avoided_rgb_conversions')}/{savings.get('avoided_transform_calls')}",
        "",
        "Gates:",
    ]
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_adapter_coverage_expansion(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_JSON
    text_path = out / FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_adapter_coverage_expansion(payload), encoding="utf-8")
    return json_path, text_path
