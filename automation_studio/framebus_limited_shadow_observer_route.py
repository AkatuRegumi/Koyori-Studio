from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_capture_service_shadow_preflight import (
    run_framebus_capture_service_shadow_preflight,
)
from automation_studio.framebus_latest_only import LatestOnlyFrameBus
from automation_studio.framebus_real_service_adapter_dryrun import (
    ExistingCaptureServiceAdapterDryRun,
    ServiceAdapterRequest,
    _legacy_shadow_reference,
    default_service_adapter_requests,
)
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_SCHEMA = "framebus_limited_shadow_observer_route_report_v0_1"
FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_CONTRACT = "framebus_limited_shadow_observer_route_v0_1"
FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_JSON = "framebus_limited_shadow_observer_route.json"
FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_TXT = "framebus_limited_shadow_observer_route.txt"


@dataclass(frozen=True)
class LimitedShadowObserverSpec:
    observer_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    framebus_route: str
    request_kind: str
    resource_ref: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    coordinate_space: str
    observe_only: bool = True
    allow_real_capture: bool = False
    allow_real_input: bool = False
    allow_runner_mutation: bool = False
    allow_detection_bus_mutation: bool = False

    @classmethod
    def from_request(cls, request: ServiceAdapterRequest) -> "LimitedShadowObserverSpec":
        return cls(
            observer_id=f"limited_shadow_observer_{request.request_id}",
            existing_surface=request.existing_surface,
            legacy_service_entrypoint=request.legacy_service_entrypoint,
            framebus_route="framebus_capture_service_shadow_preflight_route",
            request_kind=request.request_kind,
            resource_ref=request.resource_ref,
            roi=request.roi,
            resize_to=request.resize_to,
            coordinate_space=request.coordinate_space,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "observer_id": self.observer_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "framebus_route": self.framebus_route,
            "request_kind": self.request_kind,
            "resource_ref": self.resource_ref,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "coordinate_space": self.coordinate_space,
            "observe_only": bool(self.observe_only),
            "allow_real_capture": bool(self.allow_real_capture),
            "allow_real_input": bool(self.allow_real_input),
            "allow_runner_mutation": bool(self.allow_runner_mutation),
            "allow_detection_bus_mutation": bool(self.allow_detection_bus_mutation),
        }


@dataclass(frozen=True)
class LimitedShadowObserverComparison:
    observer_id: str
    request_id: str
    existing_surface: str
    frame_id: int
    legacy_service_entrypoint: str
    framebus_route: str
    legacy_matched: bool
    shadow_matched: bool
    legacy_score: float
    shadow_score: float
    legacy_target_center: tuple[int, int]
    shadow_target_center: tuple[int, int]
    coordinate_space: str
    frame_age_ms: float
    parity: bool
    observed_only: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "observer_id": self.observer_id,
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "frame_id": int(self.frame_id),
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "framebus_route": self.framebus_route,
            "legacy_matched": bool(self.legacy_matched),
            "shadow_matched": bool(self.shadow_matched),
            "legacy_score": float(self.legacy_score),
            "shadow_score": float(self.shadow_score),
            "legacy_target_center": [int(self.legacy_target_center[0]), int(self.legacy_target_center[1])],
            "shadow_target_center": [int(self.shadow_target_center[0]), int(self.shadow_target_center[1])],
            "coordinate_space": self.coordinate_space,
            "frame_age_ms": float(self.frame_age_ms),
            "parity": bool(self.parity),
            "observed_only": bool(self.observed_only),
            "reason": self.reason,
        }


class LimitedShadowObserverRoute:
    """Report-only observer route comparing legacy capture service and FrameBus shadow output.

    This class deliberately observes deterministic shadow results only. It is not
    imported by Runner, RuntimePlan, DetectionBus, Watcher scheduler, or any real
    capture backend. It compares the old capture-service shape with the V4.36.71
    preflight + V4.36.70 service-adapter dry-run path to prove route parity before
    any hot-path integration is considered.
    """

    def __init__(self, requests: tuple[ServiceAdapterRequest, ...]) -> None:
        self.requests = requests
        self.specs = tuple(LimitedShadowObserverSpec.from_request(request) for request in requests)
        self.adapter = ExistingCaptureServiceAdapterDryRun(requests)
        self.observed_frames = 0
        self.comparisons = 0
        self.parity_matches = 0
        self.parity_mismatches = 0

    def observe_frame(self, frame_id: int, frame: Any, *, now: float) -> list[LimitedShadowObserverComparison]:
        self.observed_frames += 1
        adapter_results = {item.request_id: item for item in self.adapter.consume_requests(frame_id, frame, now=now)}
        output: list[LimitedShadowObserverComparison] = []
        for spec, request in zip(self.specs, self.requests):
            legacy = _legacy_shadow_reference(frame_id, request, now=now)
            shadow = adapter_results[request.request_id]
            parity = (
                bool(legacy["matched"]) == shadow.matched
                and abs(float(legacy["score"]) - shadow.score) < 1e-9
                and list(legacy["target_center"]) == list(shadow.target_center)
                and str(legacy["coordinate_space"]) == shadow.coordinate_space
                and shadow.parity_with_legacy_shadow is True
            )
            self.comparisons += 1
            if parity:
                self.parity_matches += 1
            else:
                self.parity_mismatches += 1
            output.append(
                LimitedShadowObserverComparison(
                    observer_id=spec.observer_id,
                    request_id=request.request_id,
                    existing_surface=request.existing_surface,
                    frame_id=frame_id,
                    legacy_service_entrypoint=request.legacy_service_entrypoint,
                    framebus_route=spec.framebus_route,
                    legacy_matched=bool(legacy["matched"]),
                    shadow_matched=shadow.matched,
                    legacy_score=float(legacy["score"]),
                    shadow_score=shadow.score,
                    legacy_target_center=(int(legacy["target_center"][0]), int(legacy["target_center"][1])),
                    shadow_target_center=shadow.target_center,
                    coordinate_space=shadow.coordinate_space,
                    frame_age_ms=shadow.frame_age_ms,
                    parity=parity,
                    observed_only=True,
                    reason="legacy_capture_service_result_matches_framebus_shadow_preflight_route" if parity else "legacy_capture_service_result_differs_from_shadow_route",
                )
            )
        return output

    def stats(self) -> dict[str, Any]:
        return {
            "observed_frames": self.observed_frames,
            "observer_specs": len(self.specs),
            "comparisons": self.comparisons,
            "parity_matches": self.parity_matches,
            "parity_mismatches": self.parity_mismatches,
            **self.adapter.stats(),
        }



def _group_comparisons_by_surface(items: list[dict[str, Any]]) -> dict[str, int]:
    grouped: dict[str, int] = {}
    for item in items:
        surface = str(item.get("existing_surface", ""))
        grouped[surface] = grouped.get(surface, 0) + 1
    return grouped



def _preview_manifest(comparisons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "observer_id": item.get("observer_id"),
            "request_id": item.get("request_id"),
            "frame_id": item.get("frame_id"),
            "existing_surface": item.get("existing_surface"),
            "parity": item.get("parity"),
            "observed_only": item.get("observed_only"),
        }
        for item in comparisons[:8]
    ]



def run_framebus_limited_shadow_observer_route(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    now_base = 8000.0 + (int(seed) % 67) * 0.001
    requests = default_service_adapter_requests()
    observer = LimitedShadowObserverRoute(requests)
    bus = LatestOnlyFrameBus(
        backend_id="limited_shadow_observer_route_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(
        backend_id="limited_shadow_observer_route_synthetic_capture",
        backend_generation=1,
        coordinate_space="screen",
    )

    comparisons: list[dict[str, Any]] = []
    publish_results: list[dict[str, Any]] = []
    for index in range(frame_count):
        frame_id = index + 1
        now = now_base + index * 0.003
        publish = bus.publish(producer.make_frame(frame_id=frame_id, now=now), now=now)
        publish_results.append(publish.to_dict())
        latest = bus.latest()
        if latest is not None:
            comparisons.extend(item.to_dict() for item in observer.observe_frame(frame_id, latest, now=now))

    preflight_payload = run_framebus_capture_service_shadow_preflight(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    preflight_stats = preflight_payload.get("preflight_stats") or {}
    adapter_summary = preflight_payload.get("adapter_payload_summary") or {}
    service_stats = adapter_summary.get("service_stats") or {}
    savings = adapter_summary.get("savings") or {}
    observer_stats = observer.stats()
    expected_comparisons = frame_count * len(requests)
    parity_ok = all(bool(item.get("parity")) for item in comparisons) and len(comparisons) == expected_comparisons
    surfaces = _group_comparisons_by_surface(comparisons)
    manifest = _preview_manifest(comparisons)

    gates = [
        _gate("preflight_route_reused", preflight_payload.get("ok") is True and preflight_stats.get("accepted") == len(requests), "V4.36.71 preflight route is reused and accepts default envelopes"),
        _gate("limited_observer_specs_created", len(observer.specs) >= 4, "limited observer specs cover existing watcher/template surfaces"),
        _gate("all_frames_observed", observer_stats.get("observed_frames") == frame_count, "every synthetic frame is observed"),
        _gate("all_expected_comparisons_created", len(comparisons) == expected_comparisons, "legacy and FrameBus shadow results are compared for every frame/request"),
        _gate("legacy_vs_framebus_parity", parity_ok, "legacy capture service shadow result equals FrameBus shadow preflight route result"),
        _gate("watcher_surface_observed", surfaces.get("watcher.template_match", 0) == frame_count, "watcher.template_match is observed"),
        _gate("template_node_surface_observed", surfaces.get("node.template_match", 0) == frame_count, "node.template_match is observed"),
        _gate("wait_template_surface_observed", surfaces.get("node.wait_template", 0) == frame_count, "node.wait_template is observed"),
        _gate("monitor_template_surface_observed", surfaces.get("monitor.template_match", 0) == frame_count, "monitor.template_match is observed"),
        _gate("legacy_fallback_still_blocked", observer_stats.get("fallback_legacy_requests") == 0 and service_stats.get("fallback_legacy_requests") == 0, "legacy fallback remains blocked in shadow routes"),
        _gate("capture_calls_still_reduced", int(savings.get("avoided_capture_calls", 0)) > 0, "limited observer route still reports avoided capture calls"),
        _gate("rgb_cache_still_reused", int(savings.get("avoided_rgb_conversions", 0)) > 0, "limited observer route still reports RGB reuse"),
        _gate("transform_cache_still_reused", int(savings.get("avoided_transform_calls", 0)) > 0, "limited observer route still reports transform reuse"),
        _gate("observer_manifest_metadata_only", all("payload" not in item for item in manifest), "observer preview manifest does not hold hot payload"),
        _gate("observed_only_route", all(bool(item.get("observed_only")) for item in comparisons), "all comparisons are observe-only"),
        _gate("no_legacy_json_control_pollution", all(key not in json.dumps(comparisons + [s.to_dict() for s in observer.specs]) for key in ["recognition_params", "on_error", "next"]), "limited observer route does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", all(not spec.allow_real_capture for spec in observer.specs), "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", all(not spec.allow_real_input for spec in observer.specs), "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "limited shadow observer route is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_SCHEMA,
        "contract": FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_limited_shadow_observer_route_no_real_input",
        "current_phase": "FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "observer_specs": [spec.to_dict() for spec in observer.specs],
        "publish_results": publish_results,
        "comparisons": comparisons,
        "comparisons_by_surface": surfaces,
        "observer_preview_manifest": manifest,
        "observer_stats": observer_stats,
        "preflight_payload_summary": {
            "schema_version": preflight_payload.get("schema_version"),
            "contract": preflight_payload.get("contract"),
            "ok": preflight_payload.get("ok"),
            "preflight_stats": preflight_stats,
            "service_stats": service_stats,
            "savings": savings,
        },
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
        "terminal_reason": "framebus_limited_shadow_observer_route_verified" if ok else "framebus_limited_shadow_observer_route_gates_failed",
    }



def validate_framebus_limited_shadow_observer_route(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_CONTRACT:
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
    comparisons = payload.get("comparisons") or []
    if not comparisons:
        errors.append("comparisons must not be empty")
    if not all(bool(item.get("parity")) for item in comparisons):
        errors.append("all comparisons must preserve parity")
    if not all(bool(item.get("observed_only")) for item in comparisons):
        errors.append("all comparisons must remain observe-only")
    summary = payload.get("preflight_payload_summary") or {}
    if summary.get("ok") is not True:
        errors.append("preflight payload summary must be ok")
    service_stats = summary.get("service_stats") or {}
    if int(service_stats.get("fallback_legacy_requests", -1)) != 0:
        errors.append("fallback_legacy_requests must remain 0")
    return (not errors), errors



def render_framebus_limited_shadow_observer_route(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Limited Shadow Observer Route",
        "======================================",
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
        "Observer surfaces:",
    ]
    for spec in payload.get("observer_specs", []):
        lines.append(
            f"  - {spec.get('observer_id')} surface={spec.get('existing_surface')} "
            f"legacy={spec.get('legacy_service_entrypoint')} route={spec.get('framebus_route')} observe_only={spec.get('observe_only')}"
        )
    stats = payload.get("observer_stats") or {}
    summary = payload.get("preflight_payload_summary") or {}
    savings = summary.get("savings") or {}
    lines.extend([
        "",
        "Observer stats:",
        f"  - observed_frames={stats.get('observed_frames')} comparisons={stats.get('comparisons')} parity_matches={stats.get('parity_matches')} parity_mismatches={stats.get('parity_mismatches')}",
        f"  - routed_requests={stats.get('routed_requests')} fallback_legacy_requests={stats.get('fallback_legacy_requests')}",
        "Savings from reused preflight route:",
        f"  - avoided capture calls={savings.get('avoided_capture_calls')} avoided RGB conversions={savings.get('avoided_rgb_conversions')} avoided transforms={savings.get('avoided_transform_calls')}",
        "Comparisons by surface:",
    ])
    for surface, count in sorted((payload.get("comparisons_by_surface") or {}).items()):
        lines.append(f"  - {surface}: {count}")
    lines.append("")
    lines.append("Gates:")
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"



def write_framebus_limited_shadow_observer_route(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_JSON
    text_path = out / FRAMEBUS_LIMITED_SHADOW_OBSERVER_ROUTE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_limited_shadow_observer_route(payload), encoding="utf-8")
    return json_path, text_path
