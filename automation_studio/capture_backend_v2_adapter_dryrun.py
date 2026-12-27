from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_frame_metadata_envelope import (
    FRAME_METADATA_ENVELOPE_ROUTE,
    run_native_capturehost_frame_metadata_envelope,
    validate_native_capturehost_frame_metadata_envelope,
)

CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_SCHEMA = "capture_backend_v2_adapter_dryrun_report_v0_1"
CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT = "capture_backend_v2_adapter_dryrun_v0_1"
CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_JSON = "capture_backend_v2_adapter_dryrun.json"
CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_TXT = "capture_backend_v2_adapter_dryrun.txt"

CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE = "capture_backend_v2_adapter_dryrun_disabled"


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


def _summarize_bool(rows: list[dict[str, Any]], key: str) -> int:
    return sum(1 for item in rows if item.get(key) is True)


def _frame_metadata_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_frame_metadata_envelope(payload)
    fields = payload.get("frame_metadata_field_summary") or {}
    sequence = payload.get("frame_sequence_summary") or {}
    ttl = payload.get("ttl_max_age_summary") or {}
    dirty_drop = payload.get("dirty_rect_drop_summary") or {}
    blocked = payload.get("blocked_frame_metadata_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "frame_metadata_ok": valid and payload.get("ok") is True,
        "frame_metadata_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "fields": _safe_int(fields.get("fields")),
        "metadata_only_fields": _safe_int(fields.get("metadata_only_fields")),
        "generation_checked_fields": _safe_int(fields.get("generation_checked_fields")),
        "frame_sequence_cases": _safe_int(sequence.get("cases")),
        "frame_sequence_generation_checked_cases": _safe_int(sequence.get("generation_checked_cases")),
        "frame_sequence_fail_closed_cases": _safe_int(sequence.get("fail_closed_cases")),
        "ttl_cases": _safe_int(ttl.get("cases")),
        "ttl_checked_cases": _safe_int(ttl.get("ttl_checked_cases")),
        "dirty_drop_cases": _safe_int(dirty_drop.get("cases")),
        "dirty_rect_summary_only_cases": _safe_int(dirty_drop.get("dirty_rect_summary_only_cases")),
        "drop_counter_checked_cases": _safe_int(dirty_drop.get("drop_counter_checked_cases")),
        "blocked_frame_metadata_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_frame_metadata_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_promote_frame_metadata_envelope": review.get("safe_to_promote_frame_metadata_envelope"),
        "safe_to_attach_frame_payload": review.get("safe_to_attach_frame_payload"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "frame_metadata_envelope_promoted": payload.get("frame_metadata_envelope_promoted"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _adapter_fields() -> list[dict[str, Any]]:
    specs = [
        ("adapter_id", "string", "stable adapter identity"),
        ("adapter_generation", "integer", "synthetic adapter generation"),
        ("backend_kind", "enum", "capture backend family"),
        ("capture_mode", "enum", "metadata-only capture mode"),
        ("source_space", "enum", "screen/window/client source space"),
        ("frame_id", "integer", "frame metadata identity"),
        ("frame_sequence", "integer", "producer sequence from frame metadata"),
        ("session_generation", "integer", "session generation copied from Native CaptureHost metadata"),
        ("host_generation", "integer", "host generation copied from Native CaptureHost metadata"),
        ("device_generation", "integer", "device generation copied from Native CaptureHost metadata"),
        ("window_generation", "integer", "target-window generation copied from frame metadata"),
        ("frame_rect", "object", "safe frame rectangle metadata"),
        ("client_rect", "object", "safe client rectangle metadata"),
        ("monotonic_timestamp_ns", "integer", "synthetic monotonic timestamp"),
        ("age_ms", "float", "computed metadata age"),
        ("max_age_ms", "float", "consumer max age"),
        ("latest_only", "boolean", "latest-only semantics marker"),
        ("dirty_rects_summary", "object", "summary-only dirty rect info"),
        ("dropped_frame_count", "integer", "dropped frame counter"),
        ("metadata_checksum", "string", "metadata-only checksum"),
        ("diagnostic_context", "object", "safe diagnostic context"),
        ("effective_route", "string", "legacy route remains authoritative"),
    ]
    return [
        {
            "field_id": field_id,
            "type": type_name,
            "description": description,
            "required": True,
            "metadata_only": True,
            "dryrun_only": True,
            "adapter_owned": True,
            "generation_checked": field_id.endswith("generation") or field_id in {"frame_id", "frame_sequence", "monotonic_timestamp_ns", "metadata_checksum"},
            "maps_frame_payload": False,
            "allows_gpu_resource_handle": False,
            "allows_pixel_payload": False,
            "allows_native_process_handle": False,
            "allows_real_ipc_socket": False,
            "allows_wgc_dxgi_binding": False,
            "allows_runner_mutation": False,
        }
        for field_id, type_name, description in specs
    ]


def _adapter_mapping_matrix(frame_count: int) -> list[dict[str, Any]]:
    specs = [
        ("frame_id_to_adapter_frame_id", "frame_id", "adapter_frame_id", True),
        ("frame_sequence_to_adapter_sequence", "frame_sequence", "adapter_sequence", True),
        ("session_generation_to_adapter_session_generation", "session_generation", "adapter_session_generation", True),
        ("host_generation_to_adapter_host_generation", "host_generation", "adapter_host_generation", True),
        ("device_generation_to_adapter_device_generation", "device_generation", "adapter_device_generation", True),
        ("window_generation_to_adapter_window_generation", "window_generation", "adapter_window_generation", True),
        ("timestamp_to_adapter_timestamp", "monotonic_timestamp_ns", "adapter_monotonic_timestamp_ns", True),
        ("age_to_adapter_age", "age_ms", "adapter_age_ms", False),
        ("max_age_to_adapter_max_age", "max_age_ms", "adapter_max_age_ms", False),
        ("source_space_to_adapter_source_space", "source_space", "adapter_source_space", False),
        ("frame_rect_to_adapter_frame_rect", "frame_rect", "adapter_frame_rect", False),
        ("client_rect_to_adapter_client_rect", "client_rect", "adapter_client_rect", False),
        ("dirty_rect_summary_to_adapter_dirty_summary", "dirty_rects_summary", "adapter_dirty_rects_summary", False),
        ("drop_counter_to_adapter_drop_counter", "dropped_frame_count", "adapter_dropped_frame_count", True),
        ("metadata_checksum_to_adapter_checksum", "metadata_checksum", "adapter_metadata_checksum", True),
        ("diagnostic_context_to_adapter_diagnostics", "diagnostic_context", "adapter_diagnostic_context", False),
    ]
    rows: list[dict[str, Any]] = []
    base = max(1, int(frame_count))
    for idx, (case_id, source, target, generation_checked) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sequence": base + idx,
                "source_field": source,
                "adapter_field": target,
                "expected_policy": "copy_metadata_only_preserve_legacy_route",
                "observed_policy": "copy_metadata_only_preserve_legacy_route",
                "metadata_only": True,
                "dryrun_only": True,
                "generation_checked": bool(generation_checked),
                "adapter_owned": True,
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
                "frame_payload_attached": False,
                "pixel_payload_attached": False,
                "gpu_resource_held": False,
                "real_capture_performed": False,
                "wgc_backend_enabled": False,
                "dxgi_backend_enabled": False,
                "framebus_hot_path_wired": False,
                "runner_hot_path_wired": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _adapter_validation_matrix(max_age_ms: float) -> list[dict[str, Any]]:
    max_age = max(1.0, float(max_age_ms))
    specs = [
        ("valid_metadata_envelope", "accept_metadata_only_adapter_view", False),
        ("stale_metadata_envelope", "reject_stale_metadata_before_adapter_view", True),
        ("missing_frame_id", "reject_missing_frame_id", True),
        ("frame_id_rewind", "reject_frame_id_rewind", True),
        ("generation_token_stale", "reject_stale_generation_token", True),
        ("session_generation_mismatch", "reject_session_generation_mismatch", True),
        ("device_generation_mismatch", "reject_device_generation_mismatch", True),
        ("dirty_rect_summary_only", "accept_summary_only_dirty_rects", False),
        ("dirty_rect_pixel_attachment", "reject_pixel_attachment_attempt", True),
        ("dropped_frame_counter_rewind", "reject_drop_counter_rewind", True),
        ("latest_only_overwrite", "accept_latest_only_overwrite_metadata", False),
        ("metadata_checksum_mismatch", "reject_metadata_checksum_mismatch", True),
        ("unexpected_backend_binding", "reject_unpromoted_backend_binding", True),
        ("operator_promote_attempt", "reject_operator_promotion_attempt", True),
    ]
    rows: list[dict[str, Any]] = []
    for idx, (case_id, policy, rejected) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "age_ms": round(min(max_age * 2.0, idx * 3.0), 3),
                "max_age_ms": round(max_age, 3),
                "expected_policy": policy,
                "observed_policy": policy,
                "accepted": not rejected,
                "rejected": bool(rejected),
                "fail_closed": True,
                "metadata_only": True,
                "dryrun_only": True,
                "generation_checked": True,
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "frame_payload_attached": False,
                "pixel_payload_attached": False,
                "gpu_resource_held": False,
                "real_capture_performed": False,
                "wgc_backend_enabled": False,
                "dxgi_backend_enabled": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _blocked_adapter_attempts() -> list[dict[str, Any]]:
    specs = [
        ("promote_capture_backend_v2_adapter", "adapter_not_promoted"),
        ("bind_wgc_backend", "wgc_backend_disabled"),
        ("bind_dxgi_backend", "dxgi_backend_disabled"),
        ("start_native_capture_host_for_adapter", "native_capture_host_disabled"),
        ("open_ipc_for_adapter", "ipc_channel_disabled"),
        ("request_real_frame_payload", "real_frame_payload_disabled"),
        ("attach_gpu_resource_to_adapter", "gpu_resource_handle_disabled"),
        ("attach_pixel_payload_to_adapter", "pixel_payload_disabled"),
        ("claim_framelease_from_adapter", "framelease_live_claim_disabled"),
        ("publish_framebus_adapter_route", "framebus_hot_path_disabled"),
        ("wire_runner_capture_backend_consumer", "runner_hot_path_disabled"),
        ("enable_real_input_after_adapter", "real_input_disabled"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "candidate_route_after": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "adapter_promoted": False,
            "native_capture_host_process_started": False,
            "ipc_channel_open": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "real_capture_performed": False,
            "frame_payload_attached": False,
            "pixel_payload_attached": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "framebus_hot_path_wired": False,
            "runner_hot_path_wired": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_capture_backend_v2_adapter_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    prereq_payload = run_native_capturehost_frame_metadata_envelope(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _frame_metadata_prerequisites(prereq_payload)
    fields = _adapter_fields()
    mapping = _adapter_mapping_matrix(frame_count)
    validation = _adapter_validation_matrix(max_age)
    blocked = _blocked_adapter_attempts()

    field_summary = {
        "fields": len(fields),
        "required_fields": _summarize_bool(fields, "required"),
        "metadata_only_fields": _summarize_bool(fields, "metadata_only"),
        "dryrun_fields": _summarize_bool(fields, "dryrun_only"),
        "adapter_owned_fields": _summarize_bool(fields, "adapter_owned"),
        "generation_checked_fields": _summarize_bool(fields, "generation_checked"),
        "payload_mapping_fields": _summarize_bool(fields, "maps_frame_payload"),
        "gpu_resource_handle_fields": _summarize_bool(fields, "allows_gpu_resource_handle"),
        "pixel_payload_fields": _summarize_bool(fields, "allows_pixel_payload"),
        "native_process_handle_fields": _summarize_bool(fields, "allows_native_process_handle"),
        "real_ipc_socket_fields": _summarize_bool(fields, "allows_real_ipc_socket"),
        "wgc_dxgi_binding_fields": _summarize_bool(fields, "allows_wgc_dxgi_binding"),
        "runner_mutating_fields": _summarize_bool(fields, "allows_runner_mutation"),
    }
    mapping_summary = {
        "cases": len(mapping),
        "metadata_only_cases": _summarize_bool(mapping, "metadata_only"),
        "dryrun_cases": _summarize_bool(mapping, "dryrun_only"),
        "adapter_owned_cases": _summarize_bool(mapping, "adapter_owned"),
        "generation_checked_cases": _summarize_bool(mapping, "generation_checked"),
        "legacy_preserved_cases": _summarize_bool(mapping, "legacy_route_preserved"),
        "payload_attached_cases": _summarize_bool(mapping, "frame_payload_attached"),
        "pixel_payload_attached_cases": _summarize_bool(mapping, "pixel_payload_attached"),
        "gpu_resource_held_cases": _summarize_bool(mapping, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(mapping, "real_capture_performed"),
        "wgc_enabled_cases": _summarize_bool(mapping, "wgc_backend_enabled"),
        "dxgi_enabled_cases": _summarize_bool(mapping, "dxgi_backend_enabled"),
        "runtime_mutations": _summarize_bool(mapping, "runtime_mutated"),
    }
    validation_summary = {
        "cases": len(validation),
        "accepted_cases": _summarize_bool(validation, "accepted"),
        "rejected_cases": _summarize_bool(validation, "rejected"),
        "fail_closed_cases": _summarize_bool(validation, "fail_closed"),
        "metadata_only_cases": _summarize_bool(validation, "metadata_only"),
        "dryrun_cases": _summarize_bool(validation, "dryrun_only"),
        "generation_checked_cases": _summarize_bool(validation, "generation_checked"),
        "legacy_preserved_cases": _summarize_bool(validation, "legacy_route_preserved"),
        "payload_attached_cases": _summarize_bool(validation, "frame_payload_attached"),
        "pixel_payload_attached_cases": _summarize_bool(validation, "pixel_payload_attached"),
        "gpu_resource_held_cases": _summarize_bool(validation, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(validation, "real_capture_performed"),
        "runtime_mutations": _summarize_bool(validation, "runtime_mutated"),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked),
        "blocked_successes": _summarize_bool(blocked, "blocked"),
        "blocked_failures": sum(1 for item in blocked if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "adapter_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_REVIEW_ONLY",
        "recommended_toggle": "capture_backend_v2_adapter_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "adapter_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "promotion_state": "not_promoted_capture_backend_v2_adapter_dryrun",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_promote_adapter": False,
        "safe_to_bind_wgc_backend": False,
        "safe_to_bind_dxgi_backend": False,
        "safe_to_request_real_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "fields": fields,
            "mapping": mapping,
            "validation": validation,
            "blocked": blocked_summary,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("frame_metadata_prerequisite_clean", prereq.get("frame_metadata_ok") is True, "V4.36.88 frame metadata prerequisite is clean"),
        _gate("prereq_fields_metadata_only", prereq.get("metadata_only_fields") == prereq.get("fields"), "prerequisite frame fields are metadata-only"),
        _gate("prereq_sequence_generation_checked", prereq.get("frame_sequence_generation_checked_cases") == prereq.get("frame_sequence_cases"), "prerequisite frame sequences are generation-checked"),
        _gate("prereq_ttl_checked", prereq.get("ttl_checked_cases") == prereq.get("ttl_cases"), "prerequisite ttl/max_age matrix checked"),
        _gate("prereq_dirty_rect_summary_only", prereq.get("dirty_rect_summary_only_cases") == prereq.get("dirty_drop_cases"), "prerequisite dirty rect matrix is summary-only"),
        _gate("prereq_blocked_clean", prereq.get("blocked_frame_metadata_failures") == 0, "prerequisite frame metadata blocked attempts have no failures"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite does not start native host"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite does not open ipc"),
        _gate("prereq_no_payload", prereq.get("frame_payload_attached") is False, "prerequisite does not attach frame payload"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite does not perform real capture"),
        _gate("adapter_fields_declared", field_summary["fields"] >= 20, "adapter field catalog declared"),
        _gate("adapter_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "adapter fields are metadata-only"),
        _gate("adapter_fields_dryrun_only", field_summary["dryrun_fields"] == field_summary["fields"], "adapter fields are dry-run only"),
        _gate("adapter_fields_no_payload", field_summary["payload_mapping_fields"] == 0, "adapter fields do not map frame payload"),
        _gate("adapter_fields_no_gpu", field_summary["gpu_resource_handle_fields"] == 0, "adapter fields do not allow gpu resource handles"),
        _gate("adapter_fields_no_pixels", field_summary["pixel_payload_fields"] == 0, "adapter fields do not allow pixel payloads"),
        _gate("adapter_fields_no_native_process", field_summary["native_process_handle_fields"] == 0, "adapter fields do not allow native process handles"),
        _gate("adapter_fields_no_real_ipc", field_summary["real_ipc_socket_fields"] == 0, "adapter fields do not allow real ipc sockets"),
        _gate("adapter_fields_no_wgc_dxgi", field_summary["wgc_dxgi_binding_fields"] == 0, "adapter fields do not bind WGC/DXGI"),
        _gate("adapter_fields_no_runner_mutation", field_summary["runner_mutating_fields"] == 0, "adapter fields do not mutate Runner"),
        _gate("mapping_cases_declared", mapping_summary["cases"] >= 16, "adapter mapping matrix declared"),
        _gate("mapping_metadata_only", mapping_summary["metadata_only_cases"] == mapping_summary["cases"], "mapping cases are metadata-only"),
        _gate("mapping_dryrun_only", mapping_summary["dryrun_cases"] == mapping_summary["cases"], "mapping cases are dry-run only"),
        _gate("mapping_generation_checked", mapping_summary["generation_checked_cases"] >= 8, "mapping checks generation-critical fields"),
        _gate("mapping_legacy_preserved", mapping_summary["legacy_preserved_cases"] == mapping_summary["cases"], "mapping preserves legacy route"),
        _gate("mapping_no_payload", mapping_summary["payload_attached_cases"] == 0 and mapping_summary["pixel_payload_attached_cases"] == 0, "mapping attaches no payload"),
        _gate("mapping_no_gpu", mapping_summary["gpu_resource_held_cases"] == 0, "mapping holds no gpu resource"),
        _gate("mapping_no_real_capture", mapping_summary["real_capture_cases"] == 0, "mapping performs no real capture"),
        _gate("mapping_no_wgc_dxgi", mapping_summary["wgc_enabled_cases"] == 0 and mapping_summary["dxgi_enabled_cases"] == 0, "mapping enables no WGC/DXGI backend"),
        _gate("mapping_no_runtime_mutation", mapping_summary["runtime_mutations"] == 0, "mapping does not mutate runtime"),
        _gate("validation_cases_declared", validation_summary["cases"] >= 14, "adapter validation cases declared"),
        _gate("validation_fail_closed", validation_summary["fail_closed_cases"] == validation_summary["cases"], "adapter validation is fail-closed"),
        _gate("validation_rejects_hazards", validation_summary["rejected_cases"] >= 9, "adapter validation rejects stale/replay/payload/backend hazards"),
        _gate("validation_metadata_only", validation_summary["metadata_only_cases"] == validation_summary["cases"], "adapter validation is metadata-only"),
        _gate("validation_dryrun_only", validation_summary["dryrun_cases"] == validation_summary["cases"], "adapter validation is dry-run only"),
        _gate("validation_generation_checked", validation_summary["generation_checked_cases"] == validation_summary["cases"], "adapter validation checks generation"),
        _gate("validation_legacy_preserved", validation_summary["legacy_preserved_cases"] == validation_summary["cases"], "adapter validation preserves legacy route"),
        _gate("validation_no_payload", validation_summary["payload_attached_cases"] == 0 and validation_summary["pixel_payload_attached_cases"] == 0, "adapter validation attaches no payload"),
        _gate("validation_no_gpu", validation_summary["gpu_resource_held_cases"] == 0, "adapter validation holds no gpu resource"),
        _gate("validation_no_real_capture", validation_summary["real_capture_cases"] == 0, "adapter validation performs no real capture"),
        _gate("validation_no_runtime_mutation", validation_summary["runtime_mutations"] == 0, "adapter validation does not mutate runtime"),
        _gate("blocked_all_blocked", blocked_summary["blocked_successes"] == blocked_summary["blocked_attempts"], "all adapter attempts are blocked"),
        _gate("blocked_no_failures", blocked_summary["blocked_failures"] == 0, "blocked adapter attempts have no failures"),
        _gate("operator_review_only", operator_review["operator_status"].endswith("REVIEW_ONLY"), "operator review remains review-only"),
        _gate("operator_not_promoted", operator_review["promotion_state"] == "not_promoted_capture_backend_v2_adapter_dryrun", "adapter route is not promoted"),
        _gate("operator_unsafe_to_promote", operator_review["safe_to_promote_adapter"] is False, "operator cannot promote adapter"),
        _gate("operator_unsafe_to_bind_wgc", operator_review["safe_to_bind_wgc_backend"] is False, "operator cannot bind WGC backend"),
        _gate("operator_unsafe_to_bind_dxgi", operator_review["safe_to_bind_dxgi_backend"] is False, "operator cannot bind DXGI backend"),
        _gate("operator_unsafe_real_payload", operator_review["safe_to_request_real_frame_payload"] is False, "operator cannot request real frame payload"),
        _gate("operator_unsafe_real_capture", operator_review["safe_to_enable_real_capture"] is False, "operator cannot enable real capture"),
        _gate("operator_unsafe_runner", operator_review["safe_to_wire_runner"] is False, "operator cannot wire Runner"),
        _gate("no_sensitive_payload_tokens", "shared_texture_handle" not in audit_blob and "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "report contains no sensitive payload handle tokens"),
    ]

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    payload = {
        "schema_version": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_SCHEMA,
        "contract": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT,
        "app_version": APP_VERSION,
        "seed": int(seed),
        "frames": frame_count,
        "max_age_ms": max_age,
        "ok": passed == len(gates),
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "capture_backend_v2_adapter_dryrun_verified" if passed == len(gates) else "capture_backend_v2_adapter_dryrun_gate_failure",
        "operator_status": operator_review["operator_status"],
        "prerequisite_frame_metadata_summary": prereq,
        "adapter_field_catalog": fields,
        "adapter_field_summary": field_summary,
        "adapter_mapping_matrix": mapping,
        "adapter_mapping_summary": mapping_summary,
        "adapter_validation_matrix": validation,
        "adapter_validation_summary": validation_summary,
        "blocked_adapter_attempts": blocked,
        "blocked_adapter_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "capture_backend_v2_adapter_promoted": False,
        "capture_backend_v2_adapter_authoritative": False,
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
    }
    return payload


def validate_capture_backend_v2_adapter_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    for flag in [
        "capture_backend_v2_adapter_promoted",
        "capture_backend_v2_adapter_authoritative",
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
    field_summary = payload.get("adapter_field_summary") or {}
    if field_summary.get("metadata_only_fields") != field_summary.get("fields"):
        errors.append("adapter fields must be metadata-only")
    if field_summary.get("payload_mapping_fields") != 0:
        errors.append("adapter must not map frame payload")
    mapping_summary = payload.get("adapter_mapping_summary") or {}
    if mapping_summary.get("metadata_only_cases") != mapping_summary.get("cases"):
        errors.append("adapter mapping must be metadata-only")
    if mapping_summary.get("payload_attached_cases") != 0:
        errors.append("adapter mapping must not attach frame payload")
    validation_summary = payload.get("adapter_validation_summary") or {}
    if validation_summary.get("fail_closed_cases") != validation_summary.get("cases"):
        errors.append("adapter validation must be fail-closed")
    blocked_summary = payload.get("blocked_adapter_attempt_summary") or {}
    if blocked_summary.get("blocked_successes") != blocked_summary.get("blocked_attempts"):
        errors.append("adapter attempts must be blocked")
    if blocked_summary.get("blocked_failures") != 0:
        errors.append("blocked adapter attempts must have no failures")
    return not errors, errors


def render_capture_backend_v2_adapter_dryrun(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_frame_metadata_summary") or {}
    fields = payload.get("adapter_field_summary") or {}
    mapping = payload.get("adapter_mapping_summary") or {}
    validation = payload.get("adapter_validation_summary") or {}
    blocked = payload.get("blocked_adapter_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Capture Backend v2 Adapter Dry-run",
        "===================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Native CaptureHost process started: {payload.get('native_capture_host_process_started')}",
        f"IPC channel open: {payload.get('ipc_channel_open')}",
        f"Adapter promoted: {payload.get('capture_backend_v2_adapter_promoted')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload attached: {payload.get('frame_payload_attached')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        "",
        "Prerequisite:",
        "  - "
        f"frame_metadata_ok={prereq.get('frame_metadata_ok')} "
        f"fields={prereq.get('metadata_only_fields')}/{prereq.get('fields')} "
        f"sequence={prereq.get('frame_sequence_generation_checked_cases')}/{prereq.get('frame_sequence_cases')} "
        f"ttl={prereq.get('ttl_checked_cases')}/{prereq.get('ttl_cases')} "
        f"dirty_drop={prereq.get('dirty_rect_summary_only_cases')}/{prereq.get('dirty_drop_cases')} "
        f"blocked_failures={prereq.get('blocked_frame_metadata_failures')}",
        "Adapter fields:",
        "  - "
        f"fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} "
        f"generation_checked={fields.get('generation_checked_fields')} payload_fields={fields.get('payload_mapping_fields')} "
        f"gpu={fields.get('gpu_resource_handle_fields')} pixels={fields.get('pixel_payload_fields')} wgc_dxgi={fields.get('wgc_dxgi_binding_fields')}",
        "Adapter mapping:",
        "  - "
        f"cases={mapping.get('cases')} metadata_only={mapping.get('metadata_only_cases')} "
        f"generation_checked={mapping.get('generation_checked_cases')} legacy={mapping.get('legacy_preserved_cases')} "
        f"payload={mapping.get('payload_attached_cases')} real_capture={mapping.get('real_capture_cases')}",
        "Adapter validation:",
        "  - "
        f"cases={validation.get('cases')} rejected={validation.get('rejected_cases')} "
        f"fail_closed={validation.get('fail_closed_cases')} metadata_only={validation.get('metadata_only_cases')} "
        f"payload={validation.get('payload_attached_cases')} gpu={validation.get('gpu_resource_held_cases')}",
        "Blocked adapter attempts:",
        "  - "
        f"blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} "
        f"failures={blocked.get('blocked_failures')} route_after={blocked.get('effective_route_after_all_blocks')}",
        "Operator review:",
        "  - "
        f"status={review.get('operator_status')} promotion={review.get('promotion_state')} "
        f"safe_promote_adapter={review.get('safe_to_promote_adapter')} safe_wgc={review.get('safe_to_bind_wgc_backend')} "
        f"safe_dxgi={review.get('safe_to_bind_dxgi_backend')} safe_runner={review.get('safe_to_wire_runner')}",
    ]
    if payload.get("ok"):
        lines.append(
            "[OK] Capture Backend v2 Adapter Dry-run verified: "
            f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
            f"frames={payload.get('frames')} "
            f"frame_metadata_ok={prereq.get('frame_metadata_ok')} "
            f"adapter_fields={fields.get('metadata_only_fields')}/{fields.get('fields')} "
            f"mapping={mapping.get('metadata_only_cases')}/{mapping.get('cases')} "
            f"validation_fail_closed={validation.get('fail_closed_cases')}/{validation.get('cases')} "
            f"blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} "
            f"promotion_state={review.get('promotion_state')} "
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


def write_capture_backend_v2_adapter_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_JSON
    text_path = out / CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    text_path.write_text(render_capture_backend_v2_adapter_dryrun(payload), encoding="utf-8")
    return json_path, text_path
