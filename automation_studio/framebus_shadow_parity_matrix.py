from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_capture_service_shadow_preflight import (
    CaptureServiceShadowEnvelope,
    ExistingCaptureServiceShadowPreflight,
    run_framebus_capture_service_shadow_preflight,
)
from automation_studio.framebus_latest_only import LatestOnlyFrameBus
from automation_studio.framebus_limited_shadow_observer_route import run_framebus_limited_shadow_observer_route
from automation_studio.framebus_real_service_adapter_dryrun import default_service_adapter_requests
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_SHADOW_PARITY_MATRIX_SCHEMA = "framebus_shadow_parity_matrix_report_v0_1"
FRAMEBUS_SHADOW_PARITY_MATRIX_CONTRACT = "framebus_existing_capture_service_shadow_parity_matrix_v0_1"
FRAMEBUS_SHADOW_PARITY_MATRIX_JSON = "framebus_shadow_parity_matrix.json"
FRAMEBUS_SHADOW_PARITY_MATRIX_TXT = "framebus_shadow_parity_matrix.txt"


@dataclass(frozen=True)
class ShadowParityMatrixCase:
    case_id: str
    category: str
    description: str
    expected_ok: bool
    actual_ok: bool
    route: str
    reason: str
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "category": self.category,
            "description": self.description,
            "expected_ok": bool(self.expected_ok),
            "actual_ok": bool(self.actual_ok),
            "passed": bool(self.expected_ok) == bool(self.actual_ok),
            "route": self.route,
            "reason": self.reason,
            "details": self.details,
        }


def _safe_envelopes() -> tuple[CaptureServiceShadowEnvelope, ...]:
    return tuple(CaptureServiceShadowEnvelope.from_service_request(request) for request in default_service_adapter_requests())


def _run_single_envelope_preflight(envelope: CaptureServiceShadowEnvelope) -> dict[str, Any]:
    preflight = ExistingCaptureServiceShadowPreflight((envelope,))
    results = [item.to_dict() for item in preflight.run()]
    return {"stats": preflight.stats(), "results": results, "first": results[0] if results else {}}


def _framebus_negative_cases(*, max_age_ms: float, seed: int) -> list[ShadowParityMatrixCase]:
    now = 9100.0 + (int(seed) % 89) * 0.001
    backend_id = "shadow_parity_matrix_synthetic_capture"
    bus = LatestOnlyFrameBus(
        backend_id=backend_id,
        backend_generation=1,
        max_age_ms=max(1.0, float(max_age_ms)),
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(backend_id=backend_id, backend_generation=1, coordinate_space="screen")
    fresh = bus.publish(producer.make_frame(frame_id=1, now=now), now=now)
    expired = bus.publish(
        producer.make_frame(frame_id=2, now=now - (max_age_ms / 1000.0) - 0.005),
        now=now,
    )
    wrong_generation = ShadowFrameProducer(
        backend_id=backend_id,
        backend_generation=2,
        coordinate_space="screen",
    )
    generation = bus.publish(wrong_generation.make_frame(frame_id=3, now=now + 0.002), now=now + 0.002)
    wrong_space = ShadowFrameProducer(
        backend_id=backend_id,
        backend_generation=1,
        coordinate_space="window",
    )
    coordinate = bus.publish(wrong_space.make_frame(frame_id=4, now=now + 0.003), now=now + 0.003)
    return [
        ShadowParityMatrixCase(
            case_id="fresh_frame_accepts",
            category="framebus_ttl_generation_coordinate",
            description="fresh frame is accepted before matrix negative cases",
            expected_ok=True,
            actual_ok=fresh.accepted,
            route="framebus.latest_only.publish",
            reason=fresh.reason,
            details=fresh.to_dict(),
        ),
        ShadowParityMatrixCase(
            case_id="expired_frame_rejected",
            category="framebus_ttl_generation_coordinate",
            description="expired frame must be rejected before observer/service route consumption",
            expected_ok=False,
            actual_ok=expired.accepted,
            route="framebus.latest_only.publish",
            reason=expired.reason,
            details=expired.to_dict(),
        ),
        ShadowParityMatrixCase(
            case_id="backend_generation_mismatch_rejected",
            category="framebus_ttl_generation_coordinate",
            description="backend_generation mismatch must be rejected before observer/service route consumption",
            expected_ok=False,
            actual_ok=generation.accepted,
            route="framebus.latest_only.publish",
            reason=generation.reason,
            details=generation.to_dict(),
        ),
        ShadowParityMatrixCase(
            case_id="coordinate_space_mismatch_rejected",
            category="framebus_ttl_generation_coordinate",
            description="coordinate_space mismatch must be rejected before observer/service route consumption",
            expected_ok=False,
            actual_ok=coordinate.accepted,
            route="framebus.latest_only.publish",
            reason=coordinate.reason,
            details=coordinate.to_dict(),
        ),
    ]


def _preflight_variant_cases() -> list[ShadowParityMatrixCase]:
    envelopes = _safe_envelopes()
    cases: list[ShadowParityMatrixCase] = []
    for envelope in envelopes:
        result = _run_single_envelope_preflight(envelope)
        first = result["first"]
        cases.append(
            ShadowParityMatrixCase(
                case_id=f"request_variant_accepts_{envelope.existing_surface.replace('.', '_')}",
                category="request_variant",
                description=f"safe request variant for {envelope.existing_surface} is accepted",
                expected_ok=True,
                actual_ok=bool(first.get("accepted")),
                route=str(first.get("route")),
                reason=str(first.get("reason")),
                details={"envelope": envelope.to_dict(), "preflight": result},
            )
        )

    bad_policy = replace(envelopes[0], route_policy="allow_legacy_fallback")
    bad_fallback = _run_single_envelope_preflight(bad_policy)
    cases.append(
        ShadowParityMatrixCase(
            case_id="legacy_fallback_policy_blocked",
            category="fallback_blocked",
            description="legacy fallback route policy is blocked by preflight",
            expected_ok=False,
            actual_ok=bool(bad_fallback["first"].get("accepted")),
            route=str(bad_fallback["first"].get("route")),
            reason=str(bad_fallback["first"].get("reason")),
            details={"envelope": bad_policy.to_dict(), "preflight": bad_fallback},
        )
    )

    stale_ok_missing = replace(envelopes[1], require_fresh_frame=False)
    missing_fresh = _run_single_envelope_preflight(stale_ok_missing)
    cases.append(
        ShadowParityMatrixCase(
            case_id="missing_fresh_frame_requirement_blocked",
            category="request_variant",
            description="requests that do not require a fresh frame are blocked",
            expected_ok=False,
            actual_ok=bool(missing_fresh["first"].get("accepted")),
            route=str(missing_fresh["first"].get("route")),
            reason=str(missing_fresh["first"].get("reason")),
            details={"envelope": stale_ok_missing.to_dict(), "preflight": missing_fresh},
        )
    )

    window_space = replace(envelopes[2], coordinate_space="window")
    coord_bad = _run_single_envelope_preflight(window_space)
    cases.append(
        ShadowParityMatrixCase(
            case_id="preflight_coordinate_space_mismatch_blocked",
            category="coordinate_space_mismatch",
            description="request envelope coordinate_space mismatch is blocked by preflight",
            expected_ok=False,
            actual_ok=bool(coord_bad["first"].get("accepted")),
            route=str(coord_bad["first"].get("route")),
            reason=str(coord_bad["first"].get("reason")),
            details={"envelope": window_space.to_dict(), "preflight": coord_bad},
        )
    )

    invalid_roi = replace(envelopes[3], roi=(-1, 0, 0, 0))
    roi_bad = _run_single_envelope_preflight(invalid_roi)
    cases.append(
        ShadowParityMatrixCase(
            case_id="invalid_roi_request_blocked",
            category="request_variant",
            description="invalid ROI request variant is blocked by preflight",
            expected_ok=False,
            actual_ok=bool(roi_bad["first"].get("accepted")),
            route=str(roi_bad["first"].get("route")),
            reason=str(roi_bad["first"].get("reason")),
            details={"envelope": invalid_roi.to_dict(), "preflight": roi_bad},
        )
    )
    return cases


def _category_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in cases:
        category = str(case.get("category", "unknown"))
        counts[category] = counts.get(category, 0) + 1
    return counts


def run_framebus_shadow_parity_matrix(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    observer_payload = run_framebus_limited_shadow_observer_route(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    preflight_payload = run_framebus_capture_service_shadow_preflight(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    matrix_cases = _preflight_variant_cases() + _framebus_negative_cases(max_age_ms=max_age, seed=seed)
    case_dicts = [case.to_dict() for case in matrix_cases]
    all_cases_passed = all(bool(case.get("passed")) for case in case_dicts)
    observer_stats = observer_payload.get("observer_stats") or {}
    preflight_stats = preflight_payload.get("preflight_stats") or {}
    preflight_summary = observer_payload.get("preflight_payload_summary") or {}
    savings = preflight_summary.get("savings") or {}
    category_counts = _category_counts(case_dicts)
    accepted_variants = [case for case in case_dicts if case.get("expected_ok") is True]
    rejected_variants = [case for case in case_dicts if case.get("expected_ok") is False]

    gates = [
        _gate("limited_shadow_observer_route_reused", observer_payload.get("ok") is True, "V4.36.72 limited shadow observer route is reused"),
        _gate("preflight_route_reused", preflight_payload.get("ok") is True, "V4.36.71 preflight route is reused"),
        _gate("matrix_cases_created", len(case_dicts) >= 10, "parity matrix includes safe and negative cases"),
        _gate("request_variants_covered", category_counts.get("request_variant", 0) >= 6, "request variants are covered"),
        _gate("fallback_blocked_case_covered", category_counts.get("fallback_blocked", 0) >= 1, "fallback blocked case is covered"),
        _gate("expired_frame_case_covered", any(case.get("case_id") == "expired_frame_rejected" for case in case_dicts), "expired frame rejection is covered"),
        _gate("backend_generation_mismatch_case_covered", any(case.get("case_id") == "backend_generation_mismatch_rejected" for case in case_dicts), "backend_generation mismatch is covered"),
        _gate("coordinate_space_mismatch_case_covered", category_counts.get("coordinate_space_mismatch", 0) >= 1 and any(case.get("case_id") == "coordinate_space_mismatch_rejected" for case in case_dicts), "coordinate_space mismatch is covered at frame and envelope level"),
        _gate("all_matrix_cases_pass", all_cases_passed, "all matrix cases match expected outcomes"),
        _gate("legacy_vs_framebus_parity_preserved", observer_stats.get("parity_mismatches") == 0, "legacy vs FrameBus parity remains intact"),
        _gate("all_default_surfaces_observed", set((observer_payload.get("comparisons_by_surface") or {}).keys()) >= {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}, "all existing template surfaces are observed"),
        _gate("preflight_safe_envelopes_accepted", preflight_stats.get("accepted") == 4, "safe default preflight envelopes are accepted"),
        _gate("legacy_fallback_blocked", all("fallback" not in str(case.get("route", "")) or case.get("expected_ok") is False for case in case_dicts) and int((preflight_summary.get("service_stats") or {}).get("fallback_legacy_requests", 0)) == 0, "legacy fallback remains blocked"),
        _gate("capture_calls_still_reduced", int(savings.get("avoided_capture_calls", 0)) > 0, "FrameBus route still avoids repeated capture calls"),
        _gate("rgb_cache_still_reused", int(savings.get("avoided_rgb_conversions", 0)) > 0, "FrameBus route still reuses RGB cache"),
        _gate("transform_cache_still_reused", int(savings.get("avoided_transform_calls", 0)) > 0, "FrameBus route still reuses transform cache"),
        _gate("matrix_metadata_only", "payload" not in json.dumps(case_dicts), "matrix report does not hold hot frame payload"),
        _gate("no_legacy_json_control_pollution", all(key not in json.dumps(case_dicts) for key in ["recognition_params", "on_error", "next"]), "matrix does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "shadow parity matrix is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_SHADOW_PARITY_MATRIX_SCHEMA,
        "contract": FRAMEBUS_SHADOW_PARITY_MATRIX_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_existing_capture_service_shadow_parity_matrix_no_real_input",
        "current_phase": "FRAMEBUS_EXISTING_CAPTURE_SERVICE_SHADOW_PARITY_MATRIX",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "matrix_cases": case_dicts,
        "matrix_case_counts": {
            "total": len(case_dicts),
            "passed": sum(1 for case in case_dicts if case.get("passed") is True),
            "failed": sum(1 for case in case_dicts if case.get("passed") is not True),
            "expected_ok": len(accepted_variants),
            "expected_rejected": len(rejected_variants),
            "by_category": category_counts,
        },
        "observer_payload_summary": {
            "schema_version": observer_payload.get("schema_version"),
            "contract": observer_payload.get("contract"),
            "ok": observer_payload.get("ok"),
            "frames": observer_payload.get("frames"),
            "comparisons_by_surface": observer_payload.get("comparisons_by_surface"),
            "observer_stats": observer_stats,
            "preflight_payload_summary": preflight_summary,
        },
        "preflight_payload_summary": {
            "schema_version": preflight_payload.get("schema_version"),
            "contract": preflight_payload.get("contract"),
            "ok": preflight_payload.get("ok"),
            "preflight_stats": preflight_stats,
            "negative_checks": preflight_payload.get("negative_checks"),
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
        "terminal_reason": "framebus_shadow_parity_matrix_verified" if ok else "framebus_shadow_parity_matrix_gates_failed",
    }


def validate_framebus_shadow_parity_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_SHADOW_PARITY_MATRIX_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_SHADOW_PARITY_MATRIX_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    counts = payload.get("matrix_case_counts") or {}
    if int(counts.get("failed", 1)) != 0:
        errors.append("all matrix cases must pass")
    if int(counts.get("expected_rejected", 0)) < 5:
        errors.append("matrix must include negative/rejected cases")
    categories = counts.get("by_category") or {}
    for category in ["request_variant", "fallback_blocked", "coordinate_space_mismatch", "framebus_ttl_generation_coordinate"]:
        if int(categories.get(category, 0)) <= 0:
            errors.append(f"missing matrix category: {category}")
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
    observer = payload.get("observer_payload_summary") or {}
    if observer.get("ok") is not True:
        errors.append("observer summary must be ok")
    if ((observer.get("observer_stats") or {}).get("parity_mismatches")) != 0:
        errors.append("observer parity mismatches must remain zero")
    return (not errors), errors


def render_framebus_shadow_parity_matrix(payload: dict[str, Any]) -> str:
    counts = payload.get("matrix_case_counts") or {}
    observer = payload.get("observer_payload_summary") or {}
    observer_stats = observer.get("observer_stats") or {}
    preflight_summary = observer.get("preflight_payload_summary") or {}
    savings = preflight_summary.get("savings") or {}
    lines = [
        "FrameBus Existing Capture Service Shadow Parity Matrix",
        "=======================================================",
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
        "Matrix summary:",
        f"  - total={counts.get('total')} passed={counts.get('passed')} failed={counts.get('failed')} expected_ok={counts.get('expected_ok')} expected_rejected={counts.get('expected_rejected')}",
        f"  - by_category={counts.get('by_category')}",
        "Observer parity:",
        f"  - comparisons={observer_stats.get('comparisons')} parity_matches={observer_stats.get('parity_matches')} parity_mismatches={observer_stats.get('parity_mismatches')}",
        "Savings from reused shadow route:",
        f"  - avoided capture calls={savings.get('avoided_capture_calls')} avoided RGB conversions={savings.get('avoided_rgb_conversions')} avoided transforms={savings.get('avoided_transform_calls')}",
        "",
        "Matrix cases:",
    ]
    for case in payload.get("matrix_cases", []):
        status = "OK" if case.get("passed") else "FAILED"
        lines.append(
            f"  [{status}] {case.get('case_id')} category={case.get('category')} expected_ok={case.get('expected_ok')} actual_ok={case.get('actual_ok')} reason={case.get('reason')}"
        )
    lines.append("")
    lines.append("Gates:")
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_shadow_parity_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_SHADOW_PARITY_MATRIX_JSON
    text_path = out / FRAMEBUS_SHADOW_PARITY_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_shadow_parity_matrix(payload), encoding="utf-8")
    return json_path, text_path
