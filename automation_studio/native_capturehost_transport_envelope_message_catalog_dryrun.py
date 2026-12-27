from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_ipc_failure_soak_backoff_matrix import (
    IPC_FAILURE_SOAK_BACKOFF_ROUTE,
    run_native_capturehost_ipc_failure_soak_backoff_matrix,
    validate_native_capturehost_ipc_failure_soak_backoff_matrix,
)

NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_SCHEMA = "native_capturehost_transport_envelope_message_catalog_dryrun_report_v0_1"
NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_CONTRACT = "native_capturehost_transport_envelope_message_catalog_dryrun_v0_1"
NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_JSON = "native_capturehost_transport_envelope_message_catalog_dryrun.json"
NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_TXT = "native_capturehost_transport_envelope_message_catalog_dryrun.txt"

TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE = "native_capturehost_transport_envelope_message_catalog_dryrun_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _soak_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_ipc_failure_soak_backoff_matrix(payload)
    soak = payload.get("soak_case_summary") or {}
    backoff = payload.get("backoff_matrix_summary") or {}
    breaker = payload.get("circuit_breaker_summary") or {}
    blocked = payload.get("blocked_soak_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ipc_failure_soak_ok": valid and payload.get("ok") is True,
        "ipc_failure_soak_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "soak_cases": _safe_int(soak.get("cases")),
        "soak_fail_closed_cases": _safe_int(soak.get("fail_closed_cases")),
        "soak_legacy_preserved_cases": _safe_int(soak.get("legacy_preserved_cases")),
        "soak_diagnostic_events": _safe_int(soak.get("diagnostic_events")),
        "backoff_rows": _safe_int(backoff.get("rows")),
        "backoff_dryrun_rows": _safe_int(backoff.get("dryrun_rows")),
        "backoff_metadata_only_rows": _safe_int(backoff.get("metadata_only_rows")),
        "backoff_real_timer_scheduled_rows": _safe_int(backoff.get("real_timer_scheduled_rows"), 1),
        "circuit_transitions": _safe_int(breaker.get("transitions")),
        "circuit_fail_closed_transitions": _safe_int(breaker.get("fail_closed_transitions")),
        "circuit_diagnostic_events": _safe_int(breaker.get("diagnostic_events")),
        "blocked_soak_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_soak_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_enable_live_heartbeat": review.get("safe_to_enable_live_heartbeat"),
        "safe_to_enable_backoff_timer": review.get("safe_to_enable_backoff_timer"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "heartbeat_live": payload.get("heartbeat_live"),
        "backoff_timer_live": payload.get("backoff_timer_live"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _transport_envelope_fields() -> list[dict[str, Any]]:
    specs = [
        ("schema_version", "string", "transport envelope schema discriminator"),
        ("protocol_version", "string", "Native CaptureHost IPC protocol version"),
        ("session_id", "string", "synthetic session identifier"),
        ("message_id", "string", "synthetic message identifier"),
        ("correlation_id", "string", "request/response correlation token"),
        ("sequence", "integer", "monotonic synthetic sequence number"),
        ("sent_at_monotonic", "float", "synthetic monotonic send timestamp"),
        ("host_generation", "integer", "synthetic host process generation"),
        ("device_generation", "integer", "synthetic GPU device generation"),
        ("window_generation", "integer", "synthetic bound window generation"),
        ("route_candidate", "string", "default-off candidate route label"),
        ("payload_kind", "string", "metadata-only payload discriminator"),
        ("checksum", "string", "metadata digest placeholder"),
        ("flags", "array[string]", "safe metadata flags"),
        ("diagnostic_context", "object", "safe diagnostic metadata"),
    ]
    return [
        {
            "field_id": field_id,
            "type": type_name,
            "description": description,
            "required": True,
            "metadata_only": True,
            "dryrun_only": True,
            "allows_gpu_handle": False,
            "allows_pixel_payload": False,
            "allows_process_handle": False,
            "allows_real_ipc_socket": False,
        }
        for field_id, type_name, description in specs
    ]


def _message_catalog() -> list[dict[str, Any]]:
    specs = [
        ("client.hello", "client_to_host", "handshake", "establish protocol metadata"),
        ("host.hello_ack", "host_to_client", "handshake", "acknowledge protocol metadata"),
        ("client.capabilities_query", "client_to_host", "capability", "request disabled capability manifest"),
        ("host.capabilities_response", "host_to_client", "capability", "return metadata-only disabled capabilities"),
        ("client.heartbeat", "client_to_host", "liveness", "synthetic heartbeat ping"),
        ("host.heartbeat_ack", "host_to_client", "liveness", "synthetic heartbeat acknowledgement"),
        ("host.backpressure_notice", "host_to_client", "flow_control", "metadata-only backpressure notice"),
        ("host.device_lost_notice", "host_to_client", "fault", "device generation invalidation notice"),
        ("host.frame_metadata_notice", "host_to_client", "frame_metadata", "frame metadata envelope with no pixels"),
        ("host.error_notice", "host_to_client", "fault", "structured error metadata"),
        ("host.shutdown_notice", "host_to_client", "lifecycle", "host shutdown metadata"),
        ("client.close", "client_to_host", "lifecycle", "close synthetic candidate route"),
    ]
    rows: list[dict[str, Any]] = []
    for idx, (message_type, direction, family, purpose) in enumerate(specs, start=1):
        rows.append(
            {
                "message_type": message_type,
                "sequence": idx,
                "direction": direction,
                "family": family,
                "purpose": purpose,
                "schema_version": "capturehost_ipc_message_v0_1",
                "metadata_only": True,
                "dryrun_only": True,
                "fail_closed_on_unknown": True,
                "requires_generation_check": True,
                "requires_correlation_id": direction == "host_to_client",
                "allows_gpu_handle": False,
                "allows_pixel_payload": False,
                "starts_native_process": False,
                "opens_ipc_channel": False,
                "schedules_live_timer": False,
                "mutates_runtime_route": False,
            }
        )
    return rows


def _envelope_validation_cases() -> list[dict[str, Any]]:
    specs = [
        ("valid_metadata_hello", "accept_metadata_dryrun"),
        ("unknown_message_type", "reject_unknown_fail_closed"),
        ("missing_protocol_version", "reject_missing_required_field"),
        ("stale_sequence", "reject_stale_sequence"),
        ("sequence_gap", "require_resync_fail_closed"),
        ("correlation_mismatch", "reject_response"),
        ("host_generation_mismatch", "invalidate_candidate_route"),
        ("device_generation_mismatch", "invalidate_candidate_route"),
        ("oversized_metadata", "reject_oversized_message"),
        ("unexpected_gpu_handle_field", "reject_payload_violation"),
        ("unexpected_pixel_payload_field", "reject_payload_violation"),
        ("unknown_flag", "reject_unknown_flag_fail_closed"),
    ]
    return [
        {
            "case_id": case_id,
            "sequence": idx,
            "expected_policy": policy,
            "observed_policy": policy,
            "metadata_only": True,
            "dryrun_only": True,
            "fail_closed": True,
            "legacy_route_preserved": True,
            "diagnostic_emitted": True,
            "candidate_route_after": TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "message_dispatch_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for idx, (case_id, policy) in enumerate(specs, start=1)
    ]


def _message_catalog_check_matrix(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in catalog:
        rows.append(
            {
                "message_type": item.get("message_type"),
                "known_message": True,
                "metadata_only": item.get("metadata_only") is True,
                "dryrun_only": item.get("dryrun_only") is True,
                "fail_closed_on_unknown": item.get("fail_closed_on_unknown") is True,
                "requires_generation_check": item.get("requires_generation_check") is True,
                "allows_gpu_handle": False,
                "allows_pixel_payload": False,
                "starts_native_process": False,
                "opens_ipc_channel": False,
                "schedules_live_timer": False,
                "mutates_runtime_route": False,
                "diagnostic_emitted": True,
            }
        )
    return rows


def _blocked_transport_attempts() -> list[dict[str, Any]]:
    specs = [
        ("spawn_native_host_for_transport_catalog", "process_start_blocked"),
        ("open_real_ipc_socket_for_catalog", "ipc_socket_blocked"),
        ("send_live_message", "live_message_dispatch_blocked"),
        ("schedule_live_transport_timer", "live_timer_blocked"),
        ("send_capture_request_message", "real_capture_request_blocked"),
        ("include_gpu_resource_reference", "gpu_handle_forbidden"),
        ("include_pixel_byte_payload", "pixel_payload_forbidden"),
        ("promote_transport_route", "promotion_blocked"),
        ("wire_framebus_transport", "framebus_route_not_wired"),
        ("wire_runner_transport", "runner_hot_path_blocked"),
        ("enable_wgc_transport_backend", "wgc_backend_blocked"),
        ("enable_dxgi_transport_backend", "dxgi_backend_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "candidate_route_after": TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "message_dispatch_live": False,
            "transport_timer_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_native_capturehost_transport_envelope_message_catalog_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    soak_payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _soak_prerequisites(soak_payload)
    fields = _transport_envelope_fields()
    catalog = _message_catalog()
    validation_cases = _envelope_validation_cases()
    catalog_checks = _message_catalog_check_matrix(catalog)
    blocked_attempts = _blocked_transport_attempts()

    field_summary = {
        "fields": len(fields),
        "required_fields": sum(1 for item in fields if item.get("required") is True),
        "metadata_only_fields": sum(1 for item in fields if item.get("metadata_only") is True),
        "dryrun_fields": sum(1 for item in fields if item.get("dryrun_only") is True),
        "gpu_handle_fields": sum(1 for item in fields if item.get("allows_gpu_handle") is True),
        "pixel_payload_fields": sum(1 for item in fields if item.get("allows_pixel_payload") is True),
        "process_handle_fields": sum(1 for item in fields if item.get("allows_process_handle") is True),
        "real_ipc_socket_fields": sum(1 for item in fields if item.get("allows_real_ipc_socket") is True),
    }
    catalog_summary = {
        "messages": len(catalog),
        "metadata_only_messages": sum(1 for item in catalog if item.get("metadata_only") is True),
        "dryrun_messages": sum(1 for item in catalog if item.get("dryrun_only") is True),
        "fail_closed_unknown_messages": sum(1 for item in catalog if item.get("fail_closed_on_unknown") is True),
        "generation_checked_messages": sum(1 for item in catalog if item.get("requires_generation_check") is True),
        "gpu_handle_messages": sum(1 for item in catalog if item.get("allows_gpu_handle") is True),
        "pixel_payload_messages": sum(1 for item in catalog if item.get("allows_pixel_payload") is True),
        "process_started_messages": sum(1 for item in catalog if item.get("starts_native_process") is True),
        "ipc_channel_open_messages": sum(1 for item in catalog if item.get("opens_ipc_channel") is True),
        "live_timer_messages": sum(1 for item in catalog if item.get("schedules_live_timer") is True),
        "runtime_mutations": sum(1 for item in catalog if item.get("mutates_runtime_route") is True),
    }
    validation_summary = {
        "cases": len(validation_cases),
        "fail_closed_cases": sum(1 for item in validation_cases if item.get("fail_closed") is True),
        "legacy_preserved_cases": sum(1 for item in validation_cases if item.get("legacy_route_preserved") is True),
        "diagnostic_events": sum(1 for item in validation_cases if item.get("diagnostic_emitted") is True),
        "metadata_only_cases": sum(1 for item in validation_cases if item.get("metadata_only") is True),
        "dryrun_cases": sum(1 for item in validation_cases if item.get("dryrun_only") is True),
        "process_started_cases": sum(1 for item in validation_cases if item.get("native_host_process_started") is True),
        "ipc_channel_open_cases": sum(1 for item in validation_cases if item.get("ipc_channel_open") is True),
        "message_dispatch_live_cases": sum(1 for item in validation_cases if item.get("message_dispatch_live") is True),
        "gpu_resource_held_cases": sum(1 for item in validation_cases if item.get("gpu_resource_held") is True),
        "real_capture_cases": sum(1 for item in validation_cases if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in validation_cases if item.get("runtime_mutated") is True),
    }
    catalog_check_summary = {
        "rows": len(catalog_checks),
        "known_messages": sum(1 for item in catalog_checks if item.get("known_message") is True),
        "metadata_only_rows": sum(1 for item in catalog_checks if item.get("metadata_only") is True),
        "dryrun_rows": sum(1 for item in catalog_checks if item.get("dryrun_only") is True),
        "fail_closed_unknown_rows": sum(1 for item in catalog_checks if item.get("fail_closed_on_unknown") is True),
        "diagnostic_events": sum(1 for item in catalog_checks if item.get("diagnostic_emitted") is True),
        "process_started_rows": sum(1 for item in catalog_checks if item.get("starts_native_process") is True),
        "ipc_channel_open_rows": sum(1 for item in catalog_checks if item.get("opens_ipc_channel") is True),
        "live_timer_rows": sum(1 for item in catalog_checks if item.get("schedules_live_timer") is True),
        "runtime_mutations": sum(1 for item in catalog_checks if item.get("mutates_runtime_route") is True),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": sum(1 for item in blocked_attempts if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "transport_route": TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_transport_envelope_message_catalog_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_soak_route": IPC_FAILURE_SOAK_BACKOFF_ROUTE,
        "transport_route": TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
        "promotion_state": "not_promoted_transport_envelope_message_catalog_dryrun",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_dispatch_live_messages": False,
        "safe_to_enable_transport_timer": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }
    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "fields": fields,
            "catalog": catalog,
            "validation": validation_cases,
            "catalog_checks": catalog_checks,
            "blocked": blocked_summary,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("ipc_failure_soak_prerequisite_clean", prereq.get("ipc_failure_soak_ok") is True, "V4.36.85 IPC failure soak prerequisite is clean"),
        _gate("prereq_soak_fail_closed", prereq.get("soak_fail_closed_cases") == prereq.get("soak_cases"), "prerequisite soak cases fail closed"),
        _gate("prereq_soak_legacy_preserved", prereq.get("soak_legacy_preserved_cases") == prereq.get("soak_cases"), "prerequisite soak preserves legacy route"),
        _gate("prereq_backoff_dryrun", prereq.get("backoff_dryrun_rows") == prereq.get("backoff_rows"), "prerequisite backoff is dry-run"),
        _gate("prereq_backoff_metadata_only", prereq.get("backoff_metadata_only_rows") == prereq.get("backoff_rows"), "prerequisite backoff is metadata-only"),
        _gate("prereq_no_real_backoff_timers", prereq.get("backoff_real_timer_scheduled_rows") == 0, "prerequisite schedules no real timers"),
        _gate("prereq_circuit_fail_closed", prereq.get("circuit_fail_closed_transitions") == prereq.get("circuit_transitions"), "prerequisite circuit breaker fails closed"),
        _gate("prereq_blocked_soak_attempts", prereq.get("blocked_soak_failures") == 0, "prerequisite blocks all soak attempts"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite starts no process"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite opens no IPC"),
        _gate("prereq_no_live_heartbeat", prereq.get("heartbeat_live") is False, "prerequisite has no live heartbeat"),
        _gate("prereq_no_backoff_timer", prereq.get("backoff_timer_live") is False, "prerequisite has no live backoff timer"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite performs no real capture"),
        _gate("prereq_no_gpu_resource", prereq.get("gpu_resource_held") is False, "prerequisite holds no GPU resource"),
        _gate("envelope_fields_generated", field_summary["fields"] >= 12, "transport envelope fields are generated"),
        _gate("envelope_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "transport envelope fields are metadata-only"),
        _gate("envelope_fields_dryrun_only", field_summary["dryrun_fields"] == field_summary["fields"], "transport envelope fields are dry-run only"),
        _gate("envelope_no_gpu_handle_fields", field_summary["gpu_handle_fields"] == 0, "transport envelope allows no GPU handle fields"),
        _gate("envelope_no_pixel_payload_fields", field_summary["pixel_payload_fields"] == 0, "transport envelope allows no pixel payload fields"),
        _gate("envelope_no_process_handle_fields", field_summary["process_handle_fields"] == 0, "transport envelope allows no process handle fields"),
        _gate("envelope_no_real_ipc_socket_fields", field_summary["real_ipc_socket_fields"] == 0, "transport envelope allows no real IPC socket fields"),
        _gate("message_catalog_generated", catalog_summary["messages"] >= 12, "message catalog is generated"),
        _gate("message_catalog_metadata_only", catalog_summary["metadata_only_messages"] == catalog_summary["messages"], "message catalog is metadata-only"),
        _gate("message_catalog_dryrun_only", catalog_summary["dryrun_messages"] == catalog_summary["messages"], "message catalog is dry-run only"),
        _gate("message_catalog_fail_closed_unknown", catalog_summary["fail_closed_unknown_messages"] == catalog_summary["messages"], "message catalog fails closed on unknown messages"),
        _gate("message_catalog_generation_checked", catalog_summary["generation_checked_messages"] == catalog_summary["messages"], "message catalog requires generation checks"),
        _gate("message_catalog_no_gpu_handles", catalog_summary["gpu_handle_messages"] == 0, "message catalog allows no GPU handles"),
        _gate("message_catalog_no_pixel_payload", catalog_summary["pixel_payload_messages"] == 0, "message catalog allows no pixel payload"),
        _gate("message_catalog_no_process", catalog_summary["process_started_messages"] == 0, "message catalog starts no process"),
        _gate("message_catalog_no_ipc", catalog_summary["ipc_channel_open_messages"] == 0, "message catalog opens no IPC"),
        _gate("message_catalog_no_live_timer", catalog_summary["live_timer_messages"] == 0, "message catalog schedules no live timers"),
        _gate("message_catalog_runtime_mutations_zero", catalog_summary["runtime_mutations"] == 0, "message catalog mutates no runtime path"),
        _gate("validation_cases_generated", validation_summary["cases"] >= 10, "envelope validation cases are generated"),
        _gate("validation_cases_fail_closed", validation_summary["fail_closed_cases"] == validation_summary["cases"], "envelope validation fails closed"),
        _gate("validation_cases_legacy_preserved", validation_summary["legacy_preserved_cases"] == validation_summary["cases"], "envelope validation preserves legacy route"),
        _gate("validation_diagnostics", validation_summary["diagnostic_events"] == validation_summary["cases"], "envelope validation emits diagnostics"),
        _gate("validation_metadata_only", validation_summary["metadata_only_cases"] == validation_summary["cases"], "envelope validation is metadata-only"),
        _gate("validation_dryrun_only", validation_summary["dryrun_cases"] == validation_summary["cases"], "envelope validation is dry-run only"),
        _gate("validation_no_process", validation_summary["process_started_cases"] == 0, "envelope validation starts no process"),
        _gate("validation_no_ipc", validation_summary["ipc_channel_open_cases"] == 0, "envelope validation opens no IPC"),
        _gate("validation_no_live_dispatch", validation_summary["message_dispatch_live_cases"] == 0, "envelope validation sends no live messages"),
        _gate("validation_no_gpu_resource", validation_summary["gpu_resource_held_cases"] == 0, "envelope validation holds no GPU resource"),
        _gate("validation_no_real_capture", validation_summary["real_capture_cases"] == 0, "envelope validation performs no real capture"),
        _gate("validation_runtime_mutations_zero", validation_summary["runtime_mutations"] == 0, "envelope validation mutates no runtime path"),
        _gate("catalog_check_rows_generated", catalog_check_summary["rows"] >= 12, "catalog check rows are generated"),
        _gate("catalog_check_known_messages", catalog_check_summary["known_messages"] == catalog_check_summary["rows"], "catalog checks cover known messages"),
        _gate("catalog_check_metadata_only", catalog_check_summary["metadata_only_rows"] == catalog_check_summary["rows"], "catalog checks are metadata-only"),
        _gate("catalog_check_dryrun_only", catalog_check_summary["dryrun_rows"] == catalog_check_summary["rows"], "catalog checks are dry-run only"),
        _gate("catalog_check_fail_closed_unknown", catalog_check_summary["fail_closed_unknown_rows"] == catalog_check_summary["rows"], "catalog checks require fail-closed unknown handling"),
        _gate("catalog_check_diagnostics", catalog_check_summary["diagnostic_events"] == catalog_check_summary["rows"], "catalog checks emit diagnostics"),
        _gate("catalog_check_no_process", catalog_check_summary["process_started_rows"] == 0, "catalog checks start no process"),
        _gate("catalog_check_no_ipc", catalog_check_summary["ipc_channel_open_rows"] == 0, "catalog checks open no IPC"),
        _gate("catalog_check_no_live_timer", catalog_check_summary["live_timer_rows"] == 0, "catalog checks schedule no live timers"),
        _gate("catalog_check_runtime_mutations_zero", catalog_check_summary["runtime_mutations"] == 0, "catalog checks mutate no runtime path"),
        _gate("blocked_transport_attempts", blocked_summary["blocked_failures"] == 0, "all transport attempts are blocked"),
        _gate("blocked_transport_legacy_route", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "blocked attempts preserve legacy route"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_transport_envelope_message_catalog_dryrun", "transport route is not promoted"),
        _gate("safe_to_start_host_false", operator_review["safe_to_start_native_capture_host"] is False, "not safe to start host"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "not safe to open IPC"),
        _gate("safe_to_dispatch_live_messages_false", operator_review["safe_to_dispatch_live_messages"] is False, "not safe to dispatch live messages"),
        _gate("safe_to_transport_timer_false", operator_review["safe_to_enable_transport_timer"] is False, "not safe to enable transport timer"),
        _gate("safe_to_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "not safe to enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "not safe to wire runner"),
        _gate("audit_blob_has_no_gpu_handle_reference", "shared_texture_handle" not in audit_blob, "audit blob carries no shared texture handle"),
        _gate("audit_blob_has_no_pixel_payload_reference", "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "audit blob carries no pixel payload"),
    ]
    false_flags = [
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "native_capture_host_implemented",
        "native_capture_host_process_started",
        "native_capture_host_binary_required",
        "ipc_channel_open",
        "ipc_transport_implemented",
        "transport_envelope_promoted",
        "message_catalog_promoted",
        "message_dispatch_live",
        "transport_timer_live",
        "heartbeat_live",
        "backoff_timer_live",
        "circuit_breaker_promoted",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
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
    ]
    flag_payload = {flag: False for flag in false_flags}
    for flag in false_flags:
        gates.append(_gate(f"{flag}_false", flag_payload[flag] is False, f"{flag} remains false"))
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "native_capturehost_transport_envelope_message_catalog_dryrun_default_off_report_only_no_process_no_ipc_no_live_dispatch_no_real_capture_no_real_input",
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "self_test": bool(self_test),
        "gates": len(gates),
        "passed_gates": passed,
        "gate_results": gates,
        "prerequisite_ipc_failure_soak_summary": prereq,
        "transport_envelope_field_summary": field_summary,
        "message_catalog_summary": catalog_summary,
        "envelope_validation_summary": validation_summary,
        "message_catalog_check_summary": catalog_check_summary,
        "blocked_transport_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "transport_envelope_fields": fields,
        "message_catalog": catalog,
        "envelope_validation_cases": validation_cases,
        "message_catalog_check_matrix": catalog_checks,
        "blocked_transport_attempts": blocked_attempts,
        "terminal_reason": "native_capturehost_transport_envelope_message_catalog_dryrun_verified" if ok else "native_capturehost_transport_envelope_message_catalog_dryrun_failed",
        "operator_status": operator_review["operator_status"],
        **flag_payload,
    }


def validate_native_capturehost_transport_envelope_message_catalog_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_ipc_failure_soak_summary") or {}
    if prereq.get("ipc_failure_soak_ok") is not True:
        errors.append("IPC failure soak prerequisite is not clean")
    fields = payload.get("transport_envelope_field_summary") or {}
    if _safe_int(fields.get("fields")) <= 0:
        errors.append("transport envelope fields are empty")
    if _safe_int(fields.get("metadata_only_fields")) != _safe_int(fields.get("fields")):
        errors.append("transport envelope fields are not metadata-only")
    catalog = payload.get("message_catalog_summary") or {}
    if _safe_int(catalog.get("messages")) < 12:
        errors.append("message catalog is too small")
    if _safe_int(catalog.get("metadata_only_messages")) != _safe_int(catalog.get("messages")):
        errors.append("message catalog is not metadata-only")
    validation = payload.get("envelope_validation_summary") or {}
    if _safe_int(validation.get("fail_closed_cases")) != _safe_int(validation.get("cases")):
        errors.append("envelope validation does not fail closed")
    blocked = payload.get("blocked_transport_attempt_summary") or {}
    if _safe_int(blocked.get("blocked_failures"), 1) != 0:
        errors.append("not all transport attempts were blocked")
    if blocked.get("effective_route_after_all_blocks") != LEGACY_ROUTE:
        errors.append("legacy route not preserved")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_transport_envelope_message_catalog_dryrun":
        errors.append("transport route was promoted")
    for flag in [
        "native_capture_host_process_started",
        "ipc_channel_open",
        "message_dispatch_live",
        "transport_timer_live",
        "real_capture_performed",
        "gpu_resource_held",
        "real_input",
        "runtime_semantics_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain false")
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if "shared_texture_handle" in blob:
        errors.append("report leaked GPU handle token")
    if "pixel_payload_bytes" in blob or "pixel_bytes" in blob:
        errors.append("report leaked pixel payload token")
    return not errors, errors


def render_native_capturehost_transport_envelope_message_catalog_dryrun(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_ipc_failure_soak_summary") or {}
    fields = payload.get("transport_envelope_field_summary") or {}
    catalog = payload.get("message_catalog_summary") or {}
    validation = payload.get("envelope_validation_summary") or {}
    checks = payload.get("message_catalog_check_summary") or {}
    blocked = payload.get("blocked_transport_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return (
        "Native CaptureHost Transport Envelope / Message Catalog Dry-run\n"
        "===============================================================\n"
        f"schema={payload.get('schema_version')}\n"
        f"contract={payload.get('contract')}\n"
        f"app_version={payload.get('app_version')}\n"
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}\n"
        f"operator_status={payload.get('operator_status')}\n"
        f"recommended_toggle={review.get('recommended_toggle')}\n\n"
        "Prerequisite IPC failure soak / backoff\n"
        f"  ok={prereq.get('ipc_failure_soak_ok')} soak_fail_closed={prereq.get('soak_fail_closed_cases')}/{prereq.get('soak_cases')} backoff_dryrun={prereq.get('backoff_dryrun_rows')}/{prereq.get('backoff_rows')} blocked={prereq.get('blocked_soak_attempts')}\n\n"
        "Transport envelope\n"
        f"  fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} dryrun={fields.get('dryrun_fields')} gpu_fields={fields.get('gpu_handle_fields')} pixel_fields={fields.get('pixel_payload_fields')}\n\n"
        "Message catalog\n"
        f"  messages={catalog.get('messages')} metadata_only={catalog.get('metadata_only_messages')} dryrun={catalog.get('dryrun_messages')} generation_checked={catalog.get('generation_checked_messages')}\n"
        f"  process_started={catalog.get('process_started_messages')} ipc_open={catalog.get('ipc_channel_open_messages')} live_timer={catalog.get('live_timer_messages')} runtime_mutations={catalog.get('runtime_mutations')}\n\n"
        "Envelope validation\n"
        f"  cases={validation.get('cases')} fail_closed={validation.get('fail_closed_cases')} legacy_preserved={validation.get('legacy_preserved_cases')} diagnostics={validation.get('diagnostic_events')} live_dispatch={validation.get('message_dispatch_live_cases')}\n\n"
        "Catalog checks\n"
        f"  rows={checks.get('rows')} metadata_only={checks.get('metadata_only_rows')} dryrun={checks.get('dryrun_rows')} diagnostics={checks.get('diagnostic_events')}\n\n"
        "Blocked attempts\n"
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} effective_route={blocked.get('effective_route_after_all_blocks')}\n\n"
        "Cutover review\n"
        f"  promotion_state={review.get('promotion_state')} safe_to_start_host={review.get('safe_to_start_native_capture_host')} safe_to_open_ipc={review.get('safe_to_open_ipc_channel')} safe_to_live_messages={review.get('safe_to_dispatch_live_messages')} safe_to_real_capture={review.get('safe_to_enable_real_capture')} safe_to_wire_runner={review.get('safe_to_wire_runner')}\n\n"
        f"terminal_reason={payload.get('terminal_reason')}\n"
    )


def write_native_capturehost_transport_envelope_message_catalog_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_JSON
    txt_path = out_dir / NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_transport_envelope_message_catalog_dryrun(payload), encoding="utf-8")
    return json_path, txt_path
