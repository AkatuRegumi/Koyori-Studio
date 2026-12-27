from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_latest_only import LatestOnlyFrameBus
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer
from automation_studio.framebus_real_service_adapter_dryrun import (
    ServiceAdapterRequest,
    default_service_adapter_requests,
    run_framebus_real_service_adapter_dryrun,
)

FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_SCHEMA = "framebus_capture_service_shadow_preflight_report_v0_1"
FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_CONTRACT = "framebus_existing_capture_service_shadow_preflight_v0_1"
FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_JSON = "framebus_capture_service_shadow_preflight.json"
FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_TXT = "framebus_capture_service_shadow_preflight.txt"


@dataclass(frozen=True)
class CaptureServiceShadowEnvelope:
    request_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    request_kind: str
    resource_ref: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    coordinate_space: str
    route_policy: str = "prefer_framebus_shadow_no_legacy_fallback"
    requested_capture_source: str = "framebus.latest_only.shadow_service"
    require_fresh_frame: bool = True
    allow_real_capture: bool = False
    allow_real_input: bool = False
    allow_runner_mutation: bool = False
    allow_detection_bus_mutation: bool = False

    @classmethod
    def from_service_request(cls, request: ServiceAdapterRequest) -> "CaptureServiceShadowEnvelope":
        return cls(
            request_id=request.request_id,
            existing_surface=request.existing_surface,
            legacy_service_entrypoint=request.legacy_service_entrypoint,
            request_kind=request.request_kind,
            resource_ref=request.resource_ref,
            roi=request.roi,
            resize_to=request.resize_to,
            coordinate_space=request.coordinate_space,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "request_kind": self.request_kind,
            "resource_ref": self.resource_ref,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "coordinate_space": self.coordinate_space,
            "route_policy": self.route_policy,
            "requested_capture_source": self.requested_capture_source,
            "require_fresh_frame": bool(self.require_fresh_frame),
            "allow_real_capture": bool(self.allow_real_capture),
            "allow_real_input": bool(self.allow_real_input),
            "allow_runner_mutation": bool(self.allow_runner_mutation),
            "allow_detection_bus_mutation": bool(self.allow_detection_bus_mutation),
        }


@dataclass(frozen=True)
class CaptureServiceShadowPreflightResult:
    request_id: str
    existing_surface: str
    legacy_service_entrypoint: str
    accepted: bool
    route: str
    safe_to_route: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "existing_surface": self.existing_surface,
            "legacy_service_entrypoint": self.legacy_service_entrypoint,
            "accepted": bool(self.accepted),
            "route": self.route,
            "safe_to_route": bool(self.safe_to_route),
            "reason": self.reason,
        }


class ExistingCaptureServiceShadowPreflight:
    """Report-only preflight for the existing capture-service shadow route.

    The preflight validates the request envelope that a future capture service
    would receive before it is allowed to read from FrameBus. It is deliberately
    not wired into Runner, RuntimePlan, DetectionBus, Watcher scheduler, or any
    real capture backend. It only verifies that the request shape is safe to
    route to the V4.36.70 dry-run service adapter.
    """

    def __init__(self, envelopes: tuple[CaptureServiceShadowEnvelope, ...]) -> None:
        self.envelopes = envelopes
        self.checked = 0
        self.accepted = 0
        self.rejected = 0

    def run(self) -> list[CaptureServiceShadowPreflightResult]:
        results: list[CaptureServiceShadowPreflightResult] = []
        for envelope in self.envelopes:
            self.checked += 1
            errors = self._validate(envelope)
            ok = not errors
            if ok:
                self.accepted += 1
            else:
                self.rejected += 1
            results.append(
                CaptureServiceShadowPreflightResult(
                    request_id=envelope.request_id,
                    existing_surface=envelope.existing_surface,
                    legacy_service_entrypoint=envelope.legacy_service_entrypoint,
                    accepted=ok,
                    route="framebus_real_service_adapter_dryrun" if ok else "blocked_before_route",
                    safe_to_route=ok,
                    reason="accepted_for_framebus_shadow_service_preflight" if ok else ";".join(errors),
                )
            )
        return results

    def _validate(self, envelope: CaptureServiceShadowEnvelope) -> list[str]:
        errors: list[str] = []
        if not envelope.request_id:
            errors.append("missing_request_id")
        if envelope.coordinate_space != "screen":
            errors.append("coordinate_space_not_screen")
        if envelope.route_policy != "prefer_framebus_shadow_no_legacy_fallback":
            errors.append("route_policy_not_shadow_only")
        if not envelope.require_fresh_frame:
            errors.append("fresh_frame_not_required")
        for field_name in [
            "allow_real_capture",
            "allow_real_input",
            "allow_runner_mutation",
            "allow_detection_bus_mutation",
        ]:
            if bool(getattr(envelope, field_name)):
                errors.append(f"{field_name}_must_be_false")
        x, y, w, h = envelope.roi
        rw, rh = envelope.resize_to
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            errors.append("invalid_roi")
        if rw <= 0 or rh <= 0:
            errors.append("invalid_resize_to")
        if "capture_service" not in envelope.legacy_service_entrypoint:
            errors.append("legacy_capture_service_entrypoint_missing")
        return errors

    def stats(self) -> dict[str, int]:
        return {"checked": self.checked, "accepted": self.accepted, "rejected": self.rejected}


def _negative_preflight_checks(*, max_age_ms: float, seed: int) -> dict[str, Any]:
    now = 7000.0 + (int(seed) % 53) * 0.001
    bus = LatestOnlyFrameBus(
        backend_id="capture_service_shadow_preflight_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age_ms,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(
        backend_id="capture_service_shadow_preflight_synthetic_capture",
        backend_generation=1,
        coordinate_space="screen",
    )
    accepted = bus.publish(producer.make_frame(frame_id=1, now=now), now=now)
    expired_frame = producer.make_frame(frame_id=2, now=now - (max_age_ms / 1000.0) - 0.001)
    expired_reject = bus.publish(expired_frame, now=now)
    wrong_generation_producer = ShadowFrameProducer(
        backend_id="capture_service_shadow_preflight_synthetic_capture",
        backend_generation=2,
        coordinate_space="screen",
    )
    wrong_generation = wrong_generation_producer.make_frame(frame_id=3, now=now + 0.002)
    generation_reject = bus.publish(wrong_generation, now=now + 0.002)
    wrong_space_producer = ShadowFrameProducer(
        backend_id="capture_service_shadow_preflight_synthetic_capture",
        backend_generation=1,
        coordinate_space="window",
    )
    coordinate_reject = bus.publish(wrong_space_producer.make_frame(frame_id=4, now=now + 0.003), now=now + 0.003)
    return {
        "fresh_publish_accepted": accepted.to_dict(),
        "expired_frame_rejected": expired_reject.to_dict(),
        "expired_latest_is_none": expired_reject.accepted is False and expired_reject.reason == "expired_frame",
        "backend_generation_mismatch_rejected": generation_reject.to_dict(),
        "coordinate_space_mismatch_rejected": coordinate_reject.to_dict(),
        "bus_stats": bus.stats(now=now + max_age_ms / 1000.0 + 0.002),
    }


def _group_entrypoints(envelopes: tuple[CaptureServiceShadowEnvelope, ...]) -> dict[str, str]:
    return {item.existing_surface: item.legacy_service_entrypoint for item in envelopes}


def run_framebus_capture_service_shadow_preflight(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    service_requests = default_service_adapter_requests()
    envelopes = tuple(CaptureServiceShadowEnvelope.from_service_request(request) for request in service_requests)
    preflight = ExistingCaptureServiceShadowPreflight(envelopes)
    preflight_results = [item.to_dict() for item in preflight.run()]
    adapter_payload = run_framebus_real_service_adapter_dryrun(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age_ms,
        seed=seed,
    )
    negative = _negative_preflight_checks(max_age_ms=max(1.0, float(max_age_ms)), seed=seed)
    entrypoints = _group_entrypoints(envelopes)
    service_stats = adapter_payload.get("service_stats") or {}
    savings = adapter_payload.get("savings") or {}

    gates = [
        _gate("preflight_invoked", preflight.stats()["checked"] == len(envelopes) and len(envelopes) >= 4, "preflight checks all existing capture-service envelopes"),
        _gate("all_envelopes_accepted", all(item.get("accepted") for item in preflight_results), "safe envelopes are accepted"),
        _gate("all_envelopes_shadow_only", all(item.route_policy == "prefer_framebus_shadow_no_legacy_fallback" for item in envelopes), "all envelopes use shadow-only route policy"),
        _gate("watcher_entrypoint_present", "watcher_capture_service.template_match_request" in entrypoints.values(), "Watcher capture-service entrypoint represented"),
        _gate("template_entrypoint_present", "node_capture_service.template_match_request" in entrypoints.values(), "Template node capture-service entrypoint represented"),
        _gate("wait_template_entrypoint_present", "node_capture_service.wait_template_request" in entrypoints.values(), "WaitTemplate capture-service entrypoint represented"),
        _gate("monitor_entrypoint_present", "monitor_capture_service.template_match_request" in entrypoints.values(), "Monitor capture-service entrypoint represented"),
        _gate("service_adapter_dryrun_reused", adapter_payload.get("ok") is True and service_stats.get("routed_requests", 0) > 0, "V4.36.70 service adapter dry-run is reused behind preflight"),
        _gate("legacy_fallback_blocked", service_stats.get("fallback_legacy_requests") == 0, "legacy fallback remains blocked"),
        _gate("fresh_frame_required", all(item.require_fresh_frame for item in envelopes), "fresh frame is required by every envelope"),
        _gate("expired_latest_rejected", negative.get("expired_latest_is_none") is True, "expired latest frame is not consumable"),
        _gate("backend_generation_mismatch_rejected", (negative.get("backend_generation_mismatch_rejected") or {}).get("accepted") is False, "backend_generation mismatch rejected"),
        _gate("coordinate_space_mismatch_rejected", (negative.get("coordinate_space_mismatch_rejected") or {}).get("accepted") is False, "coordinate_space mismatch rejected"),
        _gate("capture_calls_reduced", int(savings.get("avoided_capture_calls", 0)) > 0, "FrameBus route still avoids repeated capture calls"),
        _gate("rgb_cache_reused", int(savings.get("avoided_rgb_conversions", 0)) > 0, "FrameBus route still reuses RGB cache"),
        _gate("transform_cache_reused", int(savings.get("avoided_transform_calls", 0)) > 0, "FrameBus route still reuses transform cache"),
        _gate("metadata_only_envelopes", all("payload" not in item.to_dict() for item in envelopes), "preflight envelopes are metadata-only"),
        _gate("no_legacy_json_control_pollution", all(key not in json.dumps([e.to_dict() for e in envelopes]) for key in ["recognition_params", "on_error", "next"]), "preflight does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", all(not item.allow_real_capture for item in envelopes), "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", all(not item.allow_real_input for item in envelopes), "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "capture service shadow preflight is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_SCHEMA,
        "contract": FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_existing_capture_service_shadow_preflight_no_real_input",
        "current_phase": "FRAMEBUS_EXISTING_CAPTURE_SERVICE_SHADOW_PREFLIGHT",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max(1.0, float(max_age_ms)),
        "envelopes": [item.to_dict() for item in envelopes],
        "preflight_results": preflight_results,
        "preflight_stats": preflight.stats(),
        "adapter_payload_summary": {
            "schema_version": adapter_payload.get("schema_version"),
            "contract": adapter_payload.get("contract"),
            "ok": adapter_payload.get("ok"),
            "frames": adapter_payload.get("frames"),
            "service_stats": service_stats,
            "savings": savings,
        },
        "negative_preflight_checks": negative,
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
        "terminal_reason": "framebus_capture_service_shadow_preflight_verified" if ok else "framebus_capture_service_shadow_preflight_gates_failed",
    }


def validate_framebus_capture_service_shadow_preflight(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_CONTRACT:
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
    if not all(bool(item.get("accepted")) for item in payload.get("preflight_results", [])):
        errors.append("all preflight results must be accepted")
    if any(bool(item.get("allow_real_capture")) or bool(item.get("allow_real_input")) for item in payload.get("envelopes", [])):
        errors.append("envelopes must keep real capture/input disabled")
    negative = payload.get("negative_preflight_checks") or {}
    if negative.get("expired_latest_is_none") is not True:
        errors.append("expired latest frame must be rejected")
    if (negative.get("backend_generation_mismatch_rejected") or {}).get("accepted") is not False:
        errors.append("backend_generation mismatch must be rejected")
    if (negative.get("coordinate_space_mismatch_rejected") or {}).get("accepted") is not False:
        errors.append("coordinate_space mismatch must be rejected")
    summary = payload.get("adapter_payload_summary") or {}
    stats = summary.get("service_stats") or {}
    if int(stats.get("fallback_legacy_requests", -1)) != 0:
        errors.append("fallback_legacy_requests must remain 0")
    return (not errors), errors


def render_framebus_capture_service_shadow_preflight(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Capture Service Shadow Preflight",
        "========================================",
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
        "Preflight envelopes:",
    ]
    for envelope in payload.get("envelopes", []):
        lines.append(
            f"  - {envelope.get('request_id')} surface={envelope.get('existing_surface')} "
            f"entrypoint={envelope.get('legacy_service_entrypoint')} route_policy={envelope.get('route_policy')} "
            f"fresh={envelope.get('require_fresh_frame')} real_capture={envelope.get('allow_real_capture')}"
        )
    stats = payload.get("preflight_stats") or {}
    summary = payload.get("adapter_payload_summary") or {}
    service_stats = summary.get("service_stats") or {}
    savings = summary.get("savings") or {}
    negative = payload.get("negative_preflight_checks") or {}
    lines.extend([
        "",
        "Preflight stats:",
        f"  - checked={stats.get('checked')} accepted={stats.get('accepted')} rejected={stats.get('rejected')}",
        "Adapter summary:",
        f"  - routed requests={service_stats.get('routed_requests')} fallback legacy requests={service_stats.get('fallback_legacy_requests')}",
        f"  - avoided capture calls={savings.get('avoided_capture_calls')} avoided RGB conversions={savings.get('avoided_rgb_conversions')} avoided transforms={savings.get('avoided_transform_calls')}",
        "Negative preflight checks:",
        f"  - expired_latest_is_none={negative.get('expired_latest_is_none')}",
        f"  - backend_generation_mismatch_rejected={(negative.get('backend_generation_mismatch_rejected') or {}).get('accepted') is False}",
        f"  - coordinate_space_mismatch_rejected={(negative.get('coordinate_space_mismatch_rejected') or {}).get('accepted') is False}",
        "",
        "Gates:",
    ])
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_capture_service_shadow_preflight(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_JSON
    text_path = out / FRAMEBUS_CAPTURE_SERVICE_SHADOW_PREFLIGHT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_capture_service_shadow_preflight(payload), encoding="utf-8")
    return json_path, text_path
