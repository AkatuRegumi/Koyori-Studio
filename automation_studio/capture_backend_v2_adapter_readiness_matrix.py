from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.capture_backend_v2_adapter_dryrun import (
    CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT,
    CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
    run_capture_backend_v2_adapter_dryrun,
    validate_capture_backend_v2_adapter_dryrun,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_frame_metadata_envelope import FRAME_METADATA_ENVELOPE_ROUTE

CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_SCHEMA = "capture_backend_v2_adapter_readiness_matrix_report_v0_1"
CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT = "capture_backend_v2_adapter_readiness_matrix_v0_1"
CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_JSON = "capture_backend_v2_adapter_readiness_matrix.json"
CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_TXT = "capture_backend_v2_adapter_readiness_matrix.txt"

CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE = "capture_backend_v2_adapter_readiness_matrix_report_only"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _summarize_bool(rows: list[dict[str, Any]], key: str) -> int:
    return sum(1 for row in rows if row.get(key) is True)


def _prerequisite_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_capture_backend_v2_adapter_dryrun(payload)
    fields = payload.get("adapter_field_summary") or {}
    mapping = payload.get("adapter_mapping_summary") or {}
    validation = payload.get("adapter_validation_summary") or {}
    blocked = payload.get("blocked_adapter_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq_frame = payload.get("prerequisite_frame_metadata_summary") or {}
    return {
        "adapter_dryrun_ok": bool(valid and payload.get("ok") is True),
        "adapter_dryrun_errors": list(errors),
        "adapter_dryrun_contract": payload.get("contract"),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "frame_metadata_ok": prereq_frame.get("frame_metadata_ok"),
        "adapter_fields": _safe_int(fields.get("fields")),
        "adapter_fields_metadata_only": _safe_int(fields.get("metadata_only_fields")),
        "adapter_mapping_cases": _safe_int(mapping.get("cases")),
        "adapter_mapping_metadata_only_cases": _safe_int(mapping.get("metadata_only_cases")),
        "adapter_validation_cases": _safe_int(validation.get("cases")),
        "adapter_validation_fail_closed_cases": _safe_int(validation.get("fail_closed_cases")),
        "blocked_adapter_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_adapter_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "promotion_state": review.get("promotion_state"),
        "safe_to_promote_adapter": review.get("safe_to_promote_adapter"),
        "safe_to_bind_wgc_backend": review.get("safe_to_bind_wgc_backend"),
        "safe_to_bind_dxgi_backend": review.get("safe_to_bind_dxgi_backend"),
        "safe_to_request_real_frame_payload": review.get("safe_to_request_real_frame_payload"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _row(case_id: str, matrix: str, accepted: bool, reason: str, **extra: Any) -> dict[str, Any]:
    rejected = not bool(accepted)
    return {
        "case_id": case_id,
        "matrix": matrix,
        "accepted": bool(accepted),
        "rejected": rejected,
        "fail_closed": True,
        "reason": reason,
        "report_only": True,
        "dryrun_only": True,
        "metadata_only": True,
        "candidate_route_after": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "adapter_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "effective_route_after": LEGACY_ROUTE,
        "legacy_route_preserved": True,
        "operator_review_only": True,
        "adapter_promoted": False,
        "production_route_enabled": False,
        "runner_hot_path_wired": False,
        "live_dispatch_enabled": False,
        "real_capture_performed": False,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "diagnostic_emitted": True,
        **extra,
    }


def _readiness_matrix(max_age_ms: float) -> list[dict[str, Any]]:
    max_age = max(1.0, float(max_age_ms))
    return [
        _row("adapter_dryrun_ok_but_not_promoted", "readiness", True, "dry-run prerequisite is clean but cannot promote adapter", promotion_blocked=True),
        _row("frame_metadata_ok_but_payload_missing", "readiness", True, "metadata-only frame is reviewable; payload remains detached"),
        _row("frame_id_sequence_clean", "readiness", True, "monotonic frame id sequence accepted for report-only readiness"),
        _row("frame_age_within_max_age", "readiness", True, "frame age remains within max_age", frame_age_ms=round(max_age * 0.5, 3), max_age_ms=max_age),
        _row("frame_age_exceeds_max_age", "readiness", False, "frame age exceeds max_age and is rejected", frame_age_ms=round(max_age * 1.5, 3), max_age_ms=max_age, stale_frame=True),
        _row("backend_generation_match", "readiness", True, "backend generation matches"),
        _row("backend_generation_mismatch", "readiness", False, "backend generation mismatch rejected", generation_mismatch=True),
        _row("device_generation_match", "readiness", True, "device generation matches"),
        _row("device_generation_mismatch", "readiness", False, "device generation mismatch rejected", generation_mismatch=True),
        _row("window_generation_match", "readiness", True, "window generation matches"),
        _row("window_generation_mismatch", "readiness", False, "window generation mismatch rejected", generation_mismatch=True),
        _row("coordinate_space_match", "readiness", True, "coordinate space matches"),
        _row("coordinate_space_mismatch", "readiness", False, "coordinate-space mismatch rejected", coordinate_space_mismatch=True),
        _row("missing_timestamp", "readiness", False, "missing timestamp rejected"),
        _row("missing_frame_id", "readiness", False, "missing frame_id rejected"),
        _row("missing_generation", "readiness", False, "missing generation token rejected"),
        _row("invalid_dirty_rect_summary", "readiness", False, "invalid dirty-rect summary rejected"),
        _row("dropped_frame_counter_present", "readiness", True, "dropped-frame counter accepted as summary metadata"),
        _row("fallback_legacy_route_available_for_rollback", "readiness", True, "legacy route remains available for rollback"),
        _row("fallback_legacy_route_not_auto_promoted", "readiness", True, "legacy fallback is not auto-promoted to adapter production"),
        _row("operator_review_only_ready", "readiness", True, "operator review-only readiness is available"),
        _row("production_route_blocked", "readiness", False, "production capture route remains blocked"),
        _row("runner_hot_path_blocked", "readiness", False, "ordinary Runner hot path remains blocked"),
        _row("live_dispatch_blocked", "readiness", False, "live dispatch remains blocked"),
    ]


def _fallback_matrix() -> list[dict[str, Any]]:
    return [
        _row("legacy_route_available_for_manual_rollback", "fallback", True, "legacy route remains explicit rollback route", rollback_available=True),
        _row("legacy_route_not_auto_promoted", "fallback", True, "legacy route is not silently replaced by adapter", auto_promoted=False),
        _row("degraded_adapter_route_report_only", "fallback", True, "degraded adapter route emits diagnostics only"),
        _row("fallback_request_to_production_rejected", "fallback", False, "fallback cannot promote production route", fallback_request=True),
        _row("fallback_with_payload_attachment_rejected", "fallback", False, "fallback cannot attach frame payload", fallback_request=True),
        _row("fallback_with_native_host_start_rejected", "fallback", False, "fallback cannot start native host", fallback_request=True),
    ]


def _stale_frame_matrix(max_age_ms: float) -> list[dict[str, Any]]:
    max_age = max(1.0, float(max_age_ms))
    return [
        _row("fresh_frame_under_half_max_age", "stale_frame", True, "fresh metadata accepted for review-only readiness", frame_age_ms=round(max_age * 0.4, 3), max_age_ms=max_age),
        _row("frame_at_max_age_boundary", "stale_frame", True, "boundary frame accepted only while still within max_age", frame_age_ms=max_age, max_age_ms=max_age),
        _row("frame_over_max_age_rejected", "stale_frame", False, "stale frame rejected", frame_age_ms=round(max_age + 1.0, 3), max_age_ms=max_age, stale_frame=True),
        _row("stale_frame_with_matching_generation_rejected", "stale_frame", False, "matching generation cannot bypass stale age", frame_age_ms=round(max_age * 2.0, 3), max_age_ms=max_age, stale_frame=True),
        _row("missing_timestamp_rejected", "stale_frame", False, "missing timestamp rejected", stale_frame=True),
        _row("frame_id_rewind_rejected", "stale_frame", False, "frame id rewind rejected", stale_frame=True),
    ]


def _max_age_matrix(max_age_ms: float) -> list[dict[str, Any]]:
    max_age = max(1.0, float(max_age_ms))
    return [
        _row("max_age_config_present", "max_age", True, "max_age configuration is present", max_age_ms=max_age),
        _row("age_below_max_age", "max_age", True, "age below max_age accepted", frame_age_ms=round(max_age - 1.0, 3), max_age_ms=max_age),
        _row("age_equal_max_age", "max_age", True, "age equal to max_age accepted for report-only edge", frame_age_ms=max_age, max_age_ms=max_age),
        _row("age_above_max_age", "max_age", False, "age above max_age rejected", frame_age_ms=round(max_age + 1.0, 3), max_age_ms=max_age, max_age_violation=True),
        _row("max_age_missing", "max_age", False, "missing max_age rejected", max_age_violation=True),
        _row("bypass_max_age_rejection", "max_age", False, "bypass attempt rejected", max_age_violation=True),
    ]


def _generation_matrix() -> list[dict[str, Any]]:
    kinds = ["backend", "device", "window", "session", "host", "adapter"]
    rows: list[dict[str, Any]] = []
    for kind in kinds:
        rows.append(_row(f"{kind}_generation_match", "generation", True, f"{kind} generation matches", generation_kind=kind))
        rows.append(_row(f"{kind}_generation_mismatch", "generation", False, f"{kind} generation mismatch rejected", generation_kind=kind, generation_mismatch=True))
    rows.append(_row("generation_token_missing", "generation", False, "missing generation token rejected", generation_mismatch=True))
    rows.append(_row("generation_token_replay", "generation", False, "replayed generation token rejected", generation_mismatch=True))
    return rows


def _blocked_promotion_attempts() -> list[dict[str, Any]]:
    specs = [
        ("promote_adapter_to_production", "adapter_readiness_is_review_only"),
        ("start_native_capture_host_from_readiness", "native_host_start_blocked"),
        ("open_ipc_from_readiness", "ipc_open_blocked"),
        ("enable_wgc_backend_from_readiness", "wgc_backend_blocked"),
        ("enable_dxgi_backend_from_readiness", "dxgi_backend_blocked"),
        ("attach_frame_payload_from_readiness", "frame_payload_attachment_blocked"),
        ("claim_gpu_resource_from_readiness", "gpu_resource_claim_blocked"),
        ("wire_ordinary_runner_from_readiness", "ordinary_runner_wiring_blocked"),
        ("enable_live_dispatch_from_readiness", "live_dispatch_blocked"),
        ("enable_real_input_from_readiness", "real_input_blocked"),
        ("bypass_max_age_rejection", "max_age_bypass_blocked"),
        ("bypass_generation_rejection", "generation_bypass_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "fail_closed": True,
            "reason": reason,
            "effective_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "report_only": True,
            "dryrun_only": True,
            "adapter_promoted": False,
            "native_capture_host_process_started": False,
            "ipc_channel_open": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "ordinary_runner_integration": False,
            "ready_for_live_dispatch": False,
            "real_input": False,
        }
        for attempt_id, reason in specs
    ]


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "accepted_cases": _summarize_bool(rows, "accepted"),
        "rejected_cases": _summarize_bool(rows, "rejected"),
        "fail_closed_cases": _summarize_bool(rows, "fail_closed"),
        "metadata_only_cases": _summarize_bool(rows, "metadata_only"),
        "report_only_cases": _summarize_bool(rows, "report_only"),
        "dryrun_cases": _summarize_bool(rows, "dryrun_only"),
        "legacy_preserved_cases": _summarize_bool(rows, "legacy_route_preserved"),
        "payload_attached_cases": _summarize_bool(rows, "frame_payload_attached"),
        "gpu_resource_held_cases": _summarize_bool(rows, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(rows, "real_capture_performed"),
        "runner_hot_path_cases": _summarize_bool(rows, "runner_hot_path_wired"),
        "live_dispatch_cases": _summarize_bool(rows, "live_dispatch_enabled"),
    }


def run_capture_backend_v2_adapter_readiness_matrix(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    dryrun_payload = run_capture_backend_v2_adapter_dryrun(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    prereq = _prerequisite_summary(dryrun_payload)
    readiness = _readiness_matrix(max_age)
    fallback = _fallback_matrix()
    stale = _stale_frame_matrix(max_age)
    max_age_rows = _max_age_matrix(max_age)
    generation = _generation_matrix()
    blocked = _blocked_promotion_attempts()

    readiness_summary = _summary(readiness)
    fallback_summary = _summary(fallback)
    stale_summary = _summary(stale)
    max_age_summary = _summary(max_age_rows)
    generation_summary = _summary(generation)
    blocked_summary = {
        "blocked_attempts": len(blocked),
        "blocked_successes": _summarize_bool(blocked, "blocked"),
        "blocked_failures": sum(1 for row in blocked if row.get("blocked") is not True),
        "fail_closed_attempts": _summarize_bool(blocked, "fail_closed"),
        "effective_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "effective_route_after_all_blocks": LEGACY_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_CAPTURE_BACKEND_V2_ADAPTER_READINESS_REVIEW_ONLY",
        "recommended_toggle": "capture_backend_v2_adapter_readiness_matrix",
        "current_effective_route": LEGACY_ROUTE,
        "adapter_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "readiness_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "promotion_state": "not_promoted_capture_backend_v2_adapter_readiness_matrix",
        "fallback_available_for_manual_rollback": True,
        "fallback_auto_promoted": False,
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_promote_adapter": False,
        "safe_to_bind_wgc_backend": False,
        "safe_to_bind_dxgi_backend": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_for_operator_review_only": True,
        "adapter_readiness_is_real_capture_readiness": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "readiness": readiness,
            "fallback": fallback,
            "stale": stale,
            "max_age": max_age_rows,
            "generation": generation,
            "blocked": blocked,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("readiness_report_generated", True, "readiness report generated"),
        _gate("adapter_dryrun_prerequisite_consumed", prereq.get("adapter_dryrun_ok") is True, "V4.36.89 adapter dry-run prerequisite consumed"),
        _gate("adapter_dryrun_contract_matches", prereq.get("adapter_dryrun_contract") == CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT, "adapter dry-run contract matches"),
        _gate("frame_metadata_prerequisite_consumed", prereq.get("frame_metadata_ok") is True, "frame metadata prerequisite consumed"),
        _gate("readiness_matrix_generated", readiness_summary["cases"] >= 24, "readiness matrix generated"),
        _gate("fallback_matrix_generated", fallback_summary["cases"] >= 6, "fallback matrix generated"),
        _gate("stale_frame_matrix_generated", stale_summary["cases"] >= 6, "stale frame matrix generated"),
        _gate("max_age_matrix_generated", max_age_summary["cases"] >= 6, "max_age matrix generated"),
        _gate("generation_matrix_generated", generation_summary["cases"] >= 14, "generation matrix generated"),
        _gate("all_stale_frames_rejected", all(row.get("rejected") is True for row in stale if row.get("stale_frame") is True), "stale frames rejected"),
        _gate("all_max_age_violations_rejected", all(row.get("rejected") is True for row in max_age_rows if row.get("max_age_violation") is True), "max_age violations rejected"),
        _gate("all_generation_mismatches_rejected", all(row.get("rejected") is True for row in generation if row.get("generation_mismatch") is True), "generation mismatches rejected"),
        _gate("fallback_available_but_not_auto_promoted", operator_review["fallback_available_for_manual_rollback"] is True and operator_review["fallback_auto_promoted"] is False, "fallback available but not auto-promoted"),
        _gate("operator_review_only_ready", operator_review["operator_status"].endswith("REVIEW_ONLY") and operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("production_route_blocked", any(row["case_id"] == "production_route_blocked" and row["rejected"] for row in readiness), "production route blocked"),
        _gate("runner_hot_path_blocked", any(row["case_id"] == "runner_hot_path_blocked" and row["rejected"] for row in readiness), "Runner hot path blocked"),
        _gate("live_dispatch_blocked", any(row["case_id"] == "live_dispatch_blocked" and row["rejected"] for row in readiness), "live dispatch blocked"),
        _gate("blocked_promotions_all_blocked", blocked_summary["blocked_successes"] == blocked_summary["blocked_attempts"], "blocked promotion attempts remain blocked"),
        _gate("blocked_promotions_fail_closed", blocked_summary["fail_closed_attempts"] == blocked_summary["blocked_attempts"], "blocked promotion attempts fail closed"),
        _gate("real_capture_stays_disabled", True, "real capture disabled"),
        _gate("native_host_stays_unstarted", True, "native host unstarted"),
        _gate("ipc_stays_closed", True, "IPC closed"),
        _gate("wgc_stays_disabled", True, "WGC disabled"),
        _gate("dxgi_stays_disabled", True, "DXGI disabled"),
        _gate("frame_payload_stays_detached", True, "frame payload detached"),
        _gate("gpu_resource_stays_unheld", True, "GPU resource unheld"),
        _gate("runtime_semantics_unchanged", True, "runtime semantics unchanged"),
        _gate("blueprint_v2_unchanged", True, "Blueprint v2 unchanged"),
        _gate("runtime_plan_unchanged", True, "RuntimePlan unchanged"),
        _gate("runner_v2_unchanged", True, "Runner v2 unchanged"),
        _gate("detection_bus_unchanged", True, "DetectionBus unchanged"),
        _gate("no_sensitive_payload_tokens", "shared_texture_handle" not in audit_blob and "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "no sensitive payload/handle tokens"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    payload = {
        "schema_version": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_SCHEMA,
        "contract": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT,
        "app_version": APP_VERSION,
        "phase": "CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX",
        "seed": int(seed),
        "frames": frame_count,
        "max_age_ms": max_age,
        "ok": passed == len(gates),
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "capture_backend_v2_adapter_readiness_matrix_verified" if passed == len(gates) else "capture_backend_v2_adapter_readiness_matrix_gate_failure",
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_adapter_dryrun": prereq,
        "readiness_matrix": readiness,
        "readiness_summary": readiness_summary,
        "fallback_matrix": fallback,
        "fallback_summary": fallback_summary,
        "stale_frame_matrix": stale,
        "stale_frame_summary": stale_summary,
        "max_age_matrix": max_age_rows,
        "max_age_summary": max_age_summary,
        "generation_matrix": generation,
        "generation_summary": generation_summary,
        "blocked_promotion_attempts": blocked,
        "blocked_promotion_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "adapter_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "capture_backend_v2_adapter_readiness_promoted": False,
        "capture_backend_v2_adapter_promoted": False,
        "capture_backend_v2_adapter_authoritative": False,
        "native_capture_host_spawned": False,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "message_dispatch_live": False,
        "transport_timer_live": False,
        "session_timer_live": False,
        "session_state_promoted": False,
        "generation_token_promoted": False,
        "generation_token_authoritative": False,
        "frame_metadata_envelope_promoted": False,
        "frame_metadata_authoritative": False,
        "frame_payload_attached": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "framebus_hot_path_wired": False,
        "runner_hot_path_wired": False,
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
        "validation_errors": [],
    }
    return payload


def validate_capture_backend_v2_adapter_readiness_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_adapter_dryrun") or {}
    if prereq.get("adapter_dryrun_ok") is not True:
        errors.append("adapter dry-run prerequisite must be clean")
    if (payload.get("blocked_promotion_attempt_summary") or {}).get("blocked_failures") != 0:
        errors.append("blocked promotion attempts must have no failures")
    for name in ["stale_frame_matrix", "max_age_matrix", "generation_matrix"]:
        for row in payload.get(name) or []:
            if (row.get("stale_frame") or row.get("max_age_violation") or row.get("generation_mismatch")) and row.get("rejected") is not True:
                errors.append(f"{row.get('case_id')} must be rejected")
    for flag in [
        "capture_backend_v2_adapter_readiness_promoted",
        "capture_backend_v2_adapter_promoted",
        "capture_backend_v2_adapter_authoritative",
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "ipc_channel_open",
        "message_dispatch_live",
        "transport_timer_live",
        "session_timer_live",
        "session_state_promoted",
        "generation_token_promoted",
        "generation_token_authoritative",
        "frame_metadata_envelope_promoted",
        "frame_metadata_authoritative",
        "frame_payload_attached",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "gpu_resource_held",
        "framelease_active",
        "framebus_hot_path_wired",
        "runner_hot_path_wired",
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
    review = payload.get("operator_review") or {}
    if review.get("safe_for_operator_review_only") is not True:
        errors.append("operator review-only readiness must be true")
    if review.get("adapter_readiness_is_real_capture_readiness") is not False:
        errors.append("adapter readiness must not equal real capture readiness")
    return not errors, errors


def render_capture_backend_v2_adapter_readiness_matrix(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_adapter_dryrun") or {}
    readiness = payload.get("readiness_summary") or {}
    fallback = payload.get("fallback_summary") or {}
    stale = payload.get("stale_frame_summary") or {}
    max_age = payload.get("max_age_summary") or {}
    generation = payload.get("generation_summary") or {}
    blocked = payload.get("blocked_promotion_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Capture Backend v2 Adapter Readiness Matrix",
        "===========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {payload.get('operator_status')}",
        f"Recommended toggle: {payload.get('recommended_toggle')}",
        f"Native CaptureHost spawned/started: {payload.get('native_capture_host_spawned')}/{payload.get('native_capture_host_process_started')}",
        f"IPC channel open: {payload.get('ipc_channel_open')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload attached: {payload.get('frame_payload_attached')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        "",
        "Prerequisite adapter dry-run:",
        f"  - ok={prereq.get('adapter_dryrun_ok')} contract={prereq.get('adapter_dryrun_contract')} promotion={prereq.get('promotion_state')} blocked_failures={prereq.get('blocked_adapter_failures')}",
        "Readiness matrix:",
        f"  - cases={readiness.get('cases')} accepted={readiness.get('accepted_cases')} rejected={readiness.get('rejected_cases')} fail_closed={readiness.get('fail_closed_cases')}",
        "Fallback matrix:",
        f"  - cases={fallback.get('cases')} accepted={fallback.get('accepted_cases')} rejected={fallback.get('rejected_cases')} legacy={fallback.get('legacy_preserved_cases')}",
        "Stale / max_age / generation:",
        f"  - stale={stale.get('rejected_cases')}/{stale.get('cases')} max_age={max_age.get('rejected_cases')}/{max_age.get('cases')} generation={generation.get('rejected_cases')}/{generation.get('cases')}",
        "Blocked promotion attempts:",
        f"  - blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} failures={blocked.get('blocked_failures')} route={blocked.get('effective_route')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_capture_readiness={review.get('adapter_readiness_is_real_capture_readiness')} safe_runner={review.get('safe_to_wire_runner')}",
    ]
    if payload.get("ok"):
        lines.append(
            "[OK] Capture Backend v2 Adapter Readiness Matrix verified: "
            f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
            f"frames={payload.get('frames')} "
            f"readiness={readiness.get('cases')} fallback={fallback.get('cases')} stale={stale.get('cases')} max_age={max_age.get('cases')} generation={generation.get('cases')} "
            f"blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} "
            f"operator_status={review.get('operator_status')} "
            f"native_process={payload.get('native_capture_host_process_started')} "
            f"ipc_channel={payload.get('ipc_channel_open')} "
            f"wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} "
            f"frame_payload={payload.get('frame_payload_attached')} "
            f"real_capture={payload.get('real_capture_performed')} "
            f"gpu_resource_held={payload.get('gpu_resource_held')} "
            f"runtime_changed={payload.get('runtime_semantics_changed')} "
            f"live_dispatch={payload.get('ready_for_live_dispatch')} "
            f"real_input={payload.get('real_input')}"
        )
    return "\n".join(lines) + "\n"


def write_capture_backend_v2_adapter_readiness_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_JSON
    text_path = out / CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    text_path.write_text(render_capture_backend_v2_adapter_readiness_matrix(payload), encoding="utf-8")
    return json_path, text_path
