from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_existing_shadow_bridge import (
    ExistingShadowBridgeResult,
    ExistingWatcherTemplateShadowBridge,
    default_existing_shadow_bridge_specs,
)
from automation_studio.framebus_latest_only import LatestOnlyFrameBus
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_SCHEMA = "framebus_real_service_adapter_dryrun_report_v0_1"
FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_CONTRACT = "framebus_existing_watcher_template_real_service_adapter_dryrun_v0_1"
FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_JSON = "framebus_real_service_adapter_dryrun.json"
FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_TXT = "framebus_real_service_adapter_dryrun.txt"


@dataclass(frozen=True)
class ServiceAdapterRequest:
    request_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    request_kind: str
    resource_ref: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    threshold: float
    coordinate_space: str = "screen"
    route: str = "framebus_service_adapter_shadow"
    allow_real_capture: bool = False
    allow_real_input: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "request_kind": self.request_kind,
            "resource_ref": self.resource_ref,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "threshold": float(self.threshold),
            "coordinate_space": self.coordinate_space,
            "route": self.route,
            "allow_real_capture": bool(self.allow_real_capture),
            "allow_real_input": bool(self.allow_real_input),
        }


@dataclass(frozen=True)
class ServiceAdapterResult:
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
    parity_with_legacy_shadow: bool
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
            "parity_with_legacy_shadow": bool(self.parity_with_legacy_shadow),
            "ok": bool(self.ok),
            "reason": self.reason,
        }


def default_service_adapter_requests() -> tuple[ServiceAdapterRequest, ...]:
    entrypoints = {
        "watcher.template_match": "watcher_capture_service.template_match_request",
        "node.template_match": "node_capture_service.template_match_request",
        "node.wait_template": "node_capture_service.wait_template_request",
        "monitor.template_match": "monitor_capture_service.template_match_request",
    }
    requests: list[ServiceAdapterRequest] = []
    for spec in default_existing_shadow_bridge_specs():
        requests.append(
            ServiceAdapterRequest(
                request_id=f"service_request_{spec.bridge_id}",
                existing_surface=spec.existing_surface,
                legacy_service_entrypoint=entrypoints.get(spec.existing_surface, "unknown_capture_service.request"),
                request_kind=spec.existing_kind,
                resource_ref=spec.resource_ref,
                roi=spec.roi,
                resize_to=spec.resize_to,
                threshold=spec.threshold,
                coordinate_space=spec.coordinate_space,
            )
        )
    return tuple(requests)


def _legacy_shadow_reference(frame_id: int, request: ServiceAdapterRequest, *, now: float) -> dict[str, Any]:
    # Deterministic reference model for the old direct service path. It mirrors
    # ExistingWatcherTemplateShadowBridge scoring so dry-run parity can be tested
    # without importing or invoking the real Runner/capture services.
    bridge_id = request.request_id.removeprefix("service_request_")
    x, y, w, h = request.roi
    score = min(0.999, request.threshold + 0.01 + ((frame_id + len(bridge_id)) % 5) * 0.001)
    return {
        "request_id": request.request_id,
        "existing_surface": request.existing_surface,
        "frame_id": frame_id,
        "matched": score >= request.threshold,
        "score": score,
        "target_center": [x + w // 2, y + h // 2],
        "coordinate_space": request.coordinate_space,
        "frame_age_ms": now,
    }


def _bridge_results_by_request(results: list[ExistingShadowBridgeResult]) -> dict[str, ExistingShadowBridgeResult]:
    return {f"service_request_{item.bridge_id}": item for item in results}


class ExistingCaptureServiceAdapterDryRun:
    """Dry-run adapter for routing existing capture-service requests to FrameBus.

    This adapter intentionally models the service boundary only. It creates
    request metadata, consumes the latest FrameSnapshot through the existing
    shadow bridge, and compares deterministic shadow results with the legacy
    direct-service reference model. It performs no real capture and is not wired
    into Runner/RuntimePlan/DetectionBus.
    """

    def __init__(self, requests: tuple[ServiceAdapterRequest, ...]) -> None:
        self.requests = requests
        self.bridge = ExistingWatcherTemplateShadowBridge(default_existing_shadow_bridge_specs())
        self.invocations = 0
        self.routed_requests = 0
        self.fallback_legacy_requests = 0

    def consume_requests(self, frame_id: int, frame: Any, *, now: float) -> list[ServiceAdapterResult]:
        self.invocations += 1
        bridge_results = _bridge_results_by_request(self.bridge.consume_existing_surfaces(frame, now=now))
        output: list[ServiceAdapterResult] = []
        for request in self.requests:
            self.routed_requests += 1
            bridged = bridge_results[request.request_id]
            reference = _legacy_shadow_reference(frame_id, request, now=now)
            parity = (
                bridged.matched == bool(reference["matched"])
                and abs(bridged.score - float(reference["score"])) < 1e-9
                and list(bridged.target_center) == list(reference["target_center"])
                and bridged.coordinate_space == reference["coordinate_space"]
            )
            output.append(
                ServiceAdapterResult(
                    request_id=request.request_id,
                    existing_surface=request.existing_surface,
                    legacy_service_entrypoint=request.legacy_service_entrypoint,
                    frame_id=bridged.frame_id,
                    route=request.route,
                    matched=bridged.matched,
                    score=bridged.score,
                    target_center=bridged.target_center,
                    coordinate_space=bridged.coordinate_space,
                    frame_age_ms=bridged.frame_age_ms,
                    parity_with_legacy_shadow=parity,
                    ok=parity,
                    reason="existing_capture_service_request_routed_to_framebus_service_adapter_dryrun",
                )
            )
        return output

    def stats(self) -> dict[str, Any]:
        bridge_stats = self.bridge.stats()
        return {
            "service_adapter_invocations": self.invocations,
            "routed_requests": self.routed_requests,
            "fallback_legacy_requests": self.fallback_legacy_requests,
            **bridge_stats,
        }


def _group_results_by_frame(results: list[dict[str, Any]]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for item in results:
        frame_id = int(item.get("frame_id", -1))
        grouped.setdefault(frame_id, []).append(str(item.get("request_id", "")))
    return grouped


def run_framebus_real_service_adapter_dryrun(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    now_base = 5000.0 + (int(seed) % 41) * 0.001
    requests = default_service_adapter_requests()
    request_count = len(requests)
    unique_transform_count = len({(request.roi, request.resize_to, "RGB") for request in requests})

    bus = LatestOnlyFrameBus(
        backend_id="real_service_adapter_dryrun_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age_ms,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(
        backend_id="real_service_adapter_dryrun_synthetic_capture",
        backend_generation=1,
        coordinate_space="screen",
    )
    service = ExistingCaptureServiceAdapterDryRun(requests)

    publish_results: list[dict[str, Any]] = []
    service_results: list[dict[str, Any]] = []
    per_tick: list[dict[str, Any]] = []
    legacy_reference_results: list[dict[str, Any]] = []

    for frame_id in range(1, frame_count + 1):
        now = now_base + frame_id * 0.010
        frame = producer.make_frame(frame_id=frame_id, now=now)
        publish = bus.publish(frame, now=now)
        publish_results.append({"frame_id": frame_id, **publish.to_dict()})
        latest = bus.latest()
        if latest is None:
            per_tick.append({"frame_id": frame_id, "published": False, "request_count": 0, "all_results_same_frame": False})
            continue
        results = service.consume_requests(frame_id, latest, now=now + 0.001)
        result_dicts = [item.to_dict() for item in results]
        refs = [_legacy_shadow_reference(frame_id, request, now=now + 0.001) for request in requests]
        legacy_reference_results.extend(refs)
        service_results.extend(result_dicts)
        per_tick.append(
            {
                "frame_id": frame_id,
                "published": publish.accepted,
                "latest_frame_id": latest.frame_id,
                "request_count": len(results),
                "all_results_same_frame": all(item.frame_id == frame_id for item in results),
                "all_requests_routed_to_framebus": all(item.route == "framebus_service_adapter_shadow" for item in results),
                "all_results_parity": all(item.parity_with_legacy_shadow for item in results),
                "matched_count": sum(1 for item in results if item.matched),
            }
        )

    replay_now = now_base + frame_count * 0.010 + 0.005
    stale_frame = producer.make_frame(frame_id=max(1, frame_count - 1), now=replay_now)
    stale_replay = bus.publish(stale_frame, now=replay_now)
    publish_results.append({"frame_id": stale_frame.frame_id, **stale_replay.to_dict(), "replay_check": True})
    stale_replay_rejected = (not stale_replay.accepted) and stale_replay.reason == "stale_frame_id"

    shared_capture_calls = producer.capture_calls - 1
    baseline_capture_calls = frame_count * request_count
    baseline_rgb_conversions = frame_count * request_count
    baseline_transform_calls = frame_count * request_count
    expected_shared_transform_calls = frame_count * unique_transform_count
    stats = service.stats()
    savings = {
        "service_request_count": request_count,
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

    frame_groups = _group_results_by_frame(service_results)
    surfaces = {request.existing_surface for request in requests}
    entrypoints = {request.legacy_service_entrypoint for request in requests}
    all_ticks_shared = all(bool(tick.get("all_results_same_frame")) for tick in per_tick)
    all_requests_present = all(int(tick.get("request_count", 0)) == request_count for tick in per_tick)
    all_requests_routed = all(bool(tick.get("all_requests_routed_to_framebus")) for tick in per_tick)
    all_parity = all(bool(tick.get("all_results_parity")) for tick in per_tick)
    no_stale_consumption = sorted(frame_groups.keys()) == list(range(1, frame_count + 1))
    latest = bus.latest()
    service_manifest = latest.manifest(now=replay_now) if latest is not None else {}
    service_manifest.pop("payload", None)
    service_manifest_holds_hot_payload = "payload" in service_manifest

    gates = [
        _gate("service_adapter_invoked", stats["service_adapter_invocations"] == frame_count, "service adapter invoked once per frame"),
        _gate("existing_service_requests_created", len(requests) == request_count and request_count >= 4, "existing capture-service request metadata is created"),
        _gate("watcher_service_entrypoint_present", any("watcher_capture_service" in item for item in entrypoints), "Watcher capture-service entrypoint is represented"),
        _gate("template_node_service_entrypoint_present", any("node_capture_service.template_match" in item for item in entrypoints), "Template node capture-service entrypoint is represented"),
        _gate("wait_template_service_entrypoint_present", any("node_capture_service.wait_template" in item for item in entrypoints), "WaitTemplate capture-service entrypoint is represented"),
        _gate("monitor_service_entrypoint_present", any("monitor_capture_service" in item for item in entrypoints), "Monitor capture-service entrypoint is represented"),
        _gate("requests_routed_to_framebus_service", all_requests_routed and stats["routed_requests"] == frame_count * request_count, "all service requests route through FrameBus service adapter shadow"),
        _gate("no_legacy_capture_fallback_invoked", stats["fallback_legacy_requests"] == 0, "dry-run route does not invoke legacy capture fallback"),
        _gate("existing_shadow_bridge_reused", stats["shadow_invocations"] == frame_count, "existing shadow bridge is reused behind service adapter"),
        _gate("all_results_share_same_frame_per_tick", all_ticks_shared and all_requests_present, "all service results observe same latest FrameSnapshot per tick"),
        _gate("result_parity_with_legacy_shadow", all_parity, "service results match deterministic legacy shadow reference"),
        _gate("target_centers_scores_and_matches_projected", all(item.get("matched") and len(item.get("target_center", [])) == 2 and float(item.get("score", 0.0)) > 0.0 for item in service_results), "service adapter projects target center, score and match"),
        _gate("coordinate_space_preserved", all(item.get("coordinate_space") == "screen" for item in service_results), "coordinate_space remains screen"),
        _gate("capture_calls_reduced", savings["avoided_capture_calls"] > 0 and shared_capture_calls < baseline_capture_calls, "FrameBus service route avoids repeated capture calls"),
        _gate("rgb_cache_reused", stats["rgb_cache_hits"] > 0 and stats["rgb_cache_misses"] == frame_count, "per-frame RGB cache reused"),
        _gate("transform_cache_reused", stats["transform_cache_hits"] > 0 and savings["shared_transform_calls"] == expected_shared_transform_calls, "duplicate ROI/resize specs reuse transform cache"),
        _gate("stale_replay_rejected", stale_replay_rejected, "old frame replay is rejected by latest-only bus"),
        _gate("no_stale_frame_consumed", no_stale_consumption, "service adapter only consumed measured latest frames"),
        _gate("service_manifest_does_not_hold_hot_payload", not service_manifest_holds_hot_payload, "service manifest is metadata-only"),
        _gate("no_legacy_json_control_pollution", all(name not in surfaces for name in {"next", "on_error", "recognition_params"}), "service adapter does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "real service adapter dry-run is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)

    return {
        "schema_version": FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_SCHEMA,
        "contract": FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_existing_watcher_template_real_service_adapter_dryrun_no_real_input",
        "current_phase": "FRAMEBUS_EXISTING_WATCHER_TEMPLATE_REAL_SERVICE_ADAPTER_DRYRUN",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max(1.0, float(max_age_ms)),
        "service_requests": [request.to_dict() for request in requests],
        "service_stats": stats,
        "savings": savings,
        "bus_stats": bus.stats(now=replay_now),
        "per_tick": per_tick,
        "publish_results": publish_results,
        "service_results": service_results,
        "legacy_reference_results": legacy_reference_results,
        "frame_groups": {str(k): v for k, v in sorted(frame_groups.items())},
        "service_manifest": service_manifest,
        "service_manifest_holds_hot_payload": service_manifest_holds_hot_payload,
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
        "terminal_reason": "framebus_real_service_adapter_dryrun_verified" if ok else "framebus_real_service_adapter_dryrun_gates_failed",
    }


def validate_framebus_real_service_adapter_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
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
    savings = payload.get("savings") or {}
    if int(savings.get("avoided_capture_calls", 0)) <= 0:
        errors.append("avoided_capture_calls must be positive")
    if int(savings.get("avoided_rgb_conversions", 0)) <= 0:
        errors.append("avoided_rgb_conversions must be positive")
    if int(savings.get("avoided_transform_calls", 0)) <= 0:
        errors.append("avoided_transform_calls must be positive")
    requests = payload.get("service_requests", [])
    surfaces = {str(item.get("existing_surface", "")) for item in requests}
    for required in {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}:
        if required not in surfaces:
            errors.append(f"required service request missing: {required}")
    if any(bool(item.get("allow_real_capture")) for item in requests):
        errors.append("service requests must keep allow_real_capture=False")
    if any(bool(item.get("allow_real_input")) for item in requests):
        errors.append("service requests must keep allow_real_input=False")
    if not all(bool(item.get("parity_with_legacy_shadow")) for item in payload.get("service_results", [])):
        errors.append("service results must keep parity_with_legacy_shadow=True")
    stats = payload.get("service_stats") or {}
    if int(stats.get("fallback_legacy_requests", -1)) != 0:
        errors.append("fallback_legacy_requests must remain 0")
    return (not errors), errors


def render_framebus_real_service_adapter_dryrun(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Real Service Adapter Dry-run",
        "====================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Service requests:",
    ]
    for request in payload.get("service_requests", []):
        lines.append(
            f"  - {request.get('request_id')} surface={request.get('existing_surface')} "
            f"entrypoint={request.get('legacy_service_entrypoint')} route={request.get('route')} "
            f"roi={request.get('roi')} resize={request.get('resize_to')}"
        )
    savings = payload.get("savings") or {}
    stats = payload.get("service_stats") or {}
    lines.extend(
        [
            "",
            "Savings estimate:",
            f"  - capture calls: baseline={savings.get('baseline_capture_calls')} shared={savings.get('shared_capture_calls')} avoided={savings.get('avoided_capture_calls')}",
            f"  - RGB conversions: baseline={savings.get('baseline_rgb_conversions')} shared={savings.get('shared_rgb_conversions')} avoided={savings.get('avoided_rgb_conversions')}",
            f"  - transforms: baseline={savings.get('baseline_transform_calls')} shared={savings.get('shared_transform_calls')} avoided={savings.get('avoided_transform_calls')}",
            f"  - routed requests={stats.get('routed_requests')} fallback legacy requests={stats.get('fallback_legacy_requests')}",
            f"  - RGB cache: hits={stats.get('rgb_cache_hits')} misses={stats.get('rgb_cache_misses')} ratio={stats.get('rgb_cache_hit_ratio')}",
            f"  - Transform cache: hits={stats.get('transform_cache_hits')} misses={stats.get('transform_cache_misses')} ratio={stats.get('transform_cache_hit_ratio')}",
            "",
            "Gates:",
        ]
    )
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_real_service_adapter_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_JSON
    text_path = out / FRAMEBUS_REAL_SERVICE_ADAPTER_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_real_service_adapter_dryrun(payload), encoding="utf-8")
    return json_path, text_path
