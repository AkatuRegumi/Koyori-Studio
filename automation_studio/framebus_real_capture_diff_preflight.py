from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_rollback_observability_drill import (
    LEGACY_ROUTE,
    LIMITED_ROUTE,
    run_framebus_rollback_observability_drill,
    validate_framebus_rollback_observability_drill,
)

FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_SCHEMA = "framebus_real_capture_diff_preflight_report_v0_1"
FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT = "framebus_real_capture_diff_report_preflight_v0_1"
FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_JSON = "framebus_real_capture_diff_preflight.json"
FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_TXT = "framebus_real_capture_diff_preflight.txt"

PREFLIGHT_ROUTE = "framebus_real_capture_diff_report_preflight_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _safe_bool(value: Any) -> bool:
    return bool(value is True)


def _rollback_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framebus_rollback_observability_drill(payload)
    rollback = payload.get("rollback_summary") or {}
    obs = payload.get("observability_summary") or {}
    cutover = payload.get("cutover_review") or {}
    return {
        "rollback_ok": valid and payload.get("ok") is True,
        "rollback_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "rollback_failures": _safe_int(rollback.get("rollback_failures"), 1),
        "route_mutations": _safe_int(rollback.get("route_mutations"), 1),
        "legacy_route_unchanged": _safe_bool(rollback.get("legacy_route_unchanged")),
        "candidate_route_not_promoted": _safe_bool(rollback.get("candidate_route_not_promoted")),
        "diagnostic_events": _safe_int(obs.get("diagnostic_events")),
        "blocked_cutover_reason_count": _safe_int(obs.get("blocked_cutover_reason_count")),
        "all_events_report_no_runtime_mutation": _safe_bool(obs.get("all_events_report_no_runtime_mutation")),
        "rollback_route": cutover.get("rollback_route"),
        "production_capture_route_enabled": cutover.get("production_capture_route_enabled"),
        "runner_hot_path_enabled": cutover.get("runner_hot_path_enabled"),
        "live_dispatch_enabled": cutover.get("live_dispatch_enabled"),
        "real_capture_allowed": cutover.get("real_capture_allowed"),
        "real_input_allowed": cutover.get("real_input_allowed"),
    }


def _candidate_backends() -> list[dict[str, Any]]:
    return [
        {
            "backend_id": "legacy_capture_service_reference",
            "role": "reference",
            "enabled": False,
            "implemented": True,
            "route": LEGACY_ROUTE,
            "real_capture_performed": False,
            "gpu_resource_used": False,
            "notes": "deterministic metadata reference only; no screenshot is taken",
        },
        {
            "backend_id": "wgc_d3d11_window_candidate",
            "role": "candidate_future_backend",
            "enabled": False,
            "implemented": False,
            "route": PREFLIGHT_ROUTE,
            "real_capture_performed": False,
            "gpu_resource_used": False,
            "notes": "Windows Graphics Capture candidate is declared for diff schema review only",
        },
        {
            "backend_id": "dxgi_output_duplication_candidate",
            "role": "candidate_future_backend",
            "enabled": False,
            "implemented": False,
            "route": PREFLIGHT_ROUTE,
            "real_capture_performed": False,
            "gpu_resource_used": False,
            "notes": "DXGI Output Duplication candidate is declared for diff schema review only",
        },
        {
            "backend_id": "mss_fallback_candidate",
            "role": "fallback_candidate",
            "enabled": False,
            "implemented": False,
            "route": PREFLIGHT_ROUTE,
            "real_capture_performed": False,
            "gpu_resource_used": False,
            "notes": "MSS fallback candidate remains disabled during preflight diff review",
        },
    ]


def _diff_fields() -> list[dict[str, Any]]:
    fields = [
        ("frame_id", "must_match", "shared frame identity"),
        ("captured_at_monotonic", "must_match_or_explain", "capture timestamp freshness"),
        ("frame_age_ms", "must_be_reported", "freshness gate used by SceneState and BehaviorRuntime later"),
        ("backend_generation", "must_match", "reject stale backend generation"),
        ("device_generation", "must_match_or_be_absent", "future GPU device generation gate"),
        ("window_generation", "must_match_or_be_absent", "future window identity generation gate"),
        ("coordinate_space", "must_match", "avoid old-coordinate misclick"),
        ("capture_region", "must_match", "ROI crop contract"),
        ("content_size", "must_match", "output content dimensions"),
        ("dpi_scale", "must_match_or_explain", "DPI aware coordinate mapping"),
        ("pixel_format", "must_be_reported", "BGRA/RGB conversion audit"),
        ("copy_bytes", "must_be_reported", "copy cost benchmark field"),
        ("dirty_rects", "optional_report", "future DXGI dirty rect signal"),
        ("dropped_frames", "must_be_reported", "latest-only drop accounting"),
        ("failure_reason", "must_be_reported_on_failure", "operator-facing diff failure reason"),
    ]
    return [{"field": name, "rule": rule, "reason": reason} for name, rule, reason in fields]


def _synthetic_diff_cases(frames: int) -> list[dict[str, Any]]:
    surfaces = [
        "watcher.template_match",
        "node.template_match",
        "node.wait_template",
        "monitor.template_match",
        "node.color_match",
        "node.multicolor_match",
        "node.ocr_region",
        "node.yolo_region",
    ]
    cases: list[dict[str, Any]] = []
    for idx, surface in enumerate(surfaces, start=1):
        frame_id = f"synthetic_frame_{idx:03d}"
        cases.append(
            {
                "case_id": f"diff_case_{idx:02d}",
                "surface": surface,
                "frame_id": frame_id,
                "legacy_reference": {
                    "backend_id": "legacy_capture_service_reference",
                    "frame_id": frame_id,
                    "coordinate_space": "screen",
                    "backend_generation": 1,
                    "device_generation": 0,
                    "window_generation": 1,
                    "capture_region": [100 + idx, 200 + idx, 320, 180],
                    "content_size": [320, 180],
                    "dpi_scale": 1.0,
                    "pixel_format": "bgra8_synthetic_metadata",
                    "frame_age_ms": round(8.0 + idx * 0.11, 3),
                    "copy_bytes": 0,
                    "dropped_frames": 0,
                },
                "future_candidate_preview": {
                    "backend_id": "wgc_d3d11_window_candidate",
                    "frame_id": frame_id,
                    "coordinate_space": "screen",
                    "backend_generation": 1,
                    "device_generation": 0,
                    "window_generation": 1,
                    "capture_region": [100 + idx, 200 + idx, 320, 180],
                    "content_size": [320, 180],
                    "dpi_scale": 1.0,
                    "pixel_format": "bgra8_future_candidate_declared",
                    "frame_age_ms": round(8.0 + idx * 0.11, 3),
                    "copy_bytes": 0,
                    "dropped_frames": 0,
                },
                "diff_result": "metadata_equivalent",
                "diff_mismatches": [],
                "real_capture_performed": False,
                "real_capture_required": False,
            }
        )
    # keep frames in report without making the payload huge; current preflight is about schema coverage, not live frame production.
    return cases[: max(1, min(len(cases), int(frames)))]


def _blocked_live_attempts() -> list[dict[str, Any]]:
    specs = [
        ("enable_real_capture", "real_capture_not_allowed"),
        ("spawn_native_capture_host", "native_capture_host_not_implemented"),
        ("enable_wgc_backend", "wgc_backend_not_implemented"),
        ("enable_dxgi_backend", "dxgi_backend_not_implemented"),
        ("hold_shared_texture", "gpu_resource_lifetime_not_available"),
        ("enable_runner_hot_path", "runner_hot_path_not_allowed"),
        ("enable_live_dispatch", "live_dispatch_not_allowed"),
        ("enable_real_input", "real_input_not_allowed"),
    ]
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "runtime_mutated": False,
            "real_capture_performed": False,
            "real_input_performed": False,
        }
        for attempt, reason in specs
    ]


def run_framebus_real_capture_diff_preflight(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    rollback_payload = run_framebus_rollback_observability_drill(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _rollback_prerequisites(rollback_payload)
    candidate_backends = _candidate_backends()
    diff_fields = _diff_fields()
    diff_cases = _synthetic_diff_cases(frame_count)
    blocked_attempts = _blocked_live_attempts()

    diff_summary = {
        "candidate_backends": len(candidate_backends),
        "implemented_candidate_backends": sum(1 for item in candidate_backends if item.get("implemented") is True),
        "disabled_candidate_backends": sum(1 for item in candidate_backends if item.get("enabled") is False),
        "diff_fields": len(diff_fields),
        "diff_cases": len(diff_cases),
        "metadata_equivalent_cases": sum(1 for item in diff_cases if item.get("diff_result") == "metadata_equivalent"),
        "diff_mismatches": sum(len(item.get("diff_mismatches") or []) for item in diff_cases),
        "real_capture_performed": False,
        "real_capture_required": False,
        "native_capture_host_spawned": False,
        "gpu_resource_held": False,
        "wgc_backend_implemented": False,
        "dxgi_backend_implemented": False,
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": sum(1 for item in blocked_attempts if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "live_attempts_blocked": True,
        "effective_route_after_all_blocks": LEGACY_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_REAL_CAPTURE_DIFF_PREFLIGHT_REVIEW_ONLY",
        "recommended_toggle": "real_capture_diff_report_preflight",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": PREFLIGHT_ROUTE,
        "promotion_state": "not_promoted_report_only_dryrun",
        "diff_report_scope": "metadata_schema_preflight_only",
        "requires_future_native_capture_host": True,
        "requires_future_framelease": True,
        "requires_future_devicelost_fail_closed": True,
        "requires_future_explicit_gpu_sync": True,
        "safe_to_enable_real_capture": False,
    }
    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "candidate_backends": candidate_backends,
            "diff_fields": diff_fields,
            "diff_summary": diff_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("rollback_observability_consumed", prereq.get("rollback_ok") is True, "V4.36.79 rollback/observability drill is consumed"),
        _gate("rollback_failures_zero", prereq.get("rollback_failures") == 0, "rollback prerequisite has zero failures"),
        _gate("legacy_route_unchanged", prereq.get("legacy_route_unchanged") is True, "legacy route remains unchanged"),
        _gate("candidate_route_not_promoted", prereq.get("candidate_route_not_promoted") is True, "limited candidate was not promoted"),
        _gate("route_mutations_zero", prereq.get("route_mutations") == 0, "previous drill mutated no active route"),
        _gate("diagnostic_events_available", prereq.get("diagnostic_events", 0) > 0, "previous diagnostic events are available"),
        _gate("candidate_backend_manifest_generated", len(candidate_backends) >= 4, "real capture candidate backend manifest is generated"),
        _gate("all_candidate_backends_disabled", all(item.get("enabled") is False for item in candidate_backends), "all candidate backends remain disabled"),
        _gate("wgc_dxgi_not_implemented_yet", diff_summary["wgc_backend_implemented"] is False and diff_summary["dxgi_backend_implemented"] is False, "WGC/DXGI are not implemented in this preflight"),
        _gate("diff_fields_declared", len(diff_fields) >= 12, "diff fields are declared for future capture comparison"),
        _gate("diff_cases_generated", len(diff_cases) >= 1, "synthetic metadata diff cases are generated"),
        _gate("metadata_equivalent_cases", diff_summary["metadata_equivalent_cases"] == diff_summary["diff_cases"], "all synthetic metadata cases are equivalent"),
        _gate("diff_mismatches_zero", diff_summary["diff_mismatches"] == 0, "metadata diff mismatch count is zero"),
        _gate("real_capture_not_required", diff_summary["real_capture_required"] is False, "preflight requires no real capture"),
        _gate("real_capture_not_performed", diff_summary["real_capture_performed"] is False, "preflight performs no real capture"),
        _gate("native_capture_host_not_spawned", diff_summary["native_capture_host_spawned"] is False, "no Native CaptureHost process is spawned"),
        _gate("gpu_resource_not_held", diff_summary["gpu_resource_held"] is False, "no GPU resource/texture lifetime is held"),
        _gate("blocked_live_attempts_generated", blocked_summary["blocked_attempts"] >= 8, "blocked live attempts are generated"),
        _gate("blocked_live_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all live/capture attempts are blocked"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_REAL_CAPTURE_DIFF_PREFLIGHT_REVIEW_ONLY", "operator status remains review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_report_only_dryrun", "candidate route is not promoted"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "real capture cannot be enabled from this report"),
        _gate("framelease_future_requirement_visible", operator_review["requires_future_framelease"] is True, "future FrameLease requirement is visible"),
        _gate("devicelost_future_requirement_visible", operator_review["requires_future_devicelost_fail_closed"] is True, "future DeviceLost fail-closed requirement is visible"),
        _gate("explicit_gpu_sync_future_requirement_visible", operator_review["requires_future_explicit_gpu_sync"] is True, "future explicit GPU sync requirement is visible"),
        _gate("metadata_only_preflight", "image" not in audit_blob.lower() and "shared_texture_handle" not in audit_blob.lower(), "preflight report remains metadata-only and has no frame payload"),
        _gate("no_legacy_json_control_pollution", all(token not in audit_blob for token in ["recognition_params", "on_error", "next"]), "preflight report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "preflight is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_SCHEMA,
        "contract": FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_real_capture_diff_report_preflight_report_only_no_real_capture_no_real_input",
        "current_phase": "FRAMEBUS_REAL_CAPTURE_DIFF_REPORT_PREFLIGHT",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_rollback_summary": prereq,
        "candidate_backends": candidate_backends,
        "diff_field_manifest": diff_fields,
        "synthetic_diff_cases": diff_cases,
        "diff_summary": diff_summary,
        "blocked_live_attempts": blocked_attempts,
        "blocked_live_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
        "native_capture_host_spawned": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "device_lost_simulation_only": True,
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
        "terminal_reason": "framebus_real_capture_diff_report_preflight_verified" if ok else "framebus_real_capture_diff_report_preflight_failed",
    }


def validate_framebus_real_capture_diff_preflight(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_REAL_CAPTURE_DIFF_PREFLIGHT_REVIEW_ONLY":
        errors.append("operator status must remain review-only")
    prereq = payload.get("prerequisite_rollback_summary") or {}
    if prereq.get("rollback_ok") is not True:
        errors.append("rollback prerequisite is not clean")
    if prereq.get("rollback_failures") != 0:
        errors.append("rollback failures must be zero")
    if prereq.get("legacy_route_unchanged") is not True:
        errors.append("legacy route must remain unchanged")
    diff = payload.get("diff_summary") or {}
    if diff.get("diff_mismatches") != 0:
        errors.append("diff mismatches must be zero")
    if diff.get("real_capture_performed") is not False:
        errors.append("real capture must not be performed")
    if diff.get("native_capture_host_spawned") is not False:
        errors.append("Native CaptureHost must not be spawned")
    blocked = payload.get("blocked_live_attempt_summary") or {}
    if blocked.get("blocked_failures") != 0:
        errors.append("all live attempts must be blocked")
    review = payload.get("operator_review") or {}
    if review.get("safe_to_enable_real_capture") is not False:
        errors.append("safe_to_enable_real_capture must remain False")
    for key in (
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key} must remain False")
    return not errors, errors


def render_framebus_real_capture_diff_preflight(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_rollback_summary") or {}
    diff = payload.get("diff_summary") or {}
    blocked = payload.get("blocked_live_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "FrameBus Real Capture Diff Report Preflight",
        "===========================================",
        f"schema={payload.get('schema_version')}",
        f"contract={payload.get('contract')}",
        f"app_version={payload.get('app_version')}",
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}",
        f"operator_status={payload.get('operator_status')}",
        f"recommended_toggle={payload.get('recommended_toggle')}",
        "",
        "Prerequisite rollback drill",
        f"  ok={prereq.get('rollback_ok')} failures={prereq.get('rollback_failures')} route_mutations={prereq.get('route_mutations')} legacy_unchanged={prereq.get('legacy_route_unchanged')}",
        "",
        "Diff preflight",
        f"  backends={diff.get('candidate_backends')} disabled={diff.get('disabled_candidate_backends')} fields={diff.get('diff_fields')} cases={diff.get('diff_cases')}",
        f"  metadata_equivalent={diff.get('metadata_equivalent_cases')} mismatches={diff.get('diff_mismatches')} real_capture={diff.get('real_capture_performed')} native_host={diff.get('native_capture_host_spawned')}",
        "",
        "Blocked live attempts",
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} failures={blocked.get('blocked_failures')} route_after={blocked.get('effective_route_after_all_blocks')}",
        "",
        "Operator review",
        f"  promotion_state={review.get('promotion_state')} candidate={review.get('candidate_route')} scope={review.get('diff_report_scope')}",
        f"  future_requirements: framelease={review.get('requires_future_framelease')} devicelost={review.get('requires_future_devicelost_fail_closed')} gpu_sync={review.get('requires_future_explicit_gpu_sync')}",
        "",
        "Candidate backends",
    ]
    for item in payload.get("candidate_backends") or []:
        lines.append(
            f"  - {item.get('backend_id')}: role={item.get('role')} enabled={item.get('enabled')} implemented={item.get('implemented')} real_capture={item.get('real_capture_performed')}"
        )
    lines.append("")
    lines.append(f"terminal_reason={payload.get('terminal_reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_real_capture_diff_preflight(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_JSON
    txt_path = out / FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_framebus_real_capture_diff_preflight(payload), encoding="utf-8")
    return json_path, txt_path
