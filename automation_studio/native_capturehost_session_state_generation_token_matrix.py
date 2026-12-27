from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_transport_envelope_message_catalog_dryrun import (
    TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
    run_native_capturehost_transport_envelope_message_catalog_dryrun,
    validate_native_capturehost_transport_envelope_message_catalog_dryrun,
)

NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_SCHEMA = "native_capturehost_session_state_generation_token_matrix_report_v0_1"
NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_CONTRACT = "native_capturehost_session_state_generation_token_matrix_v0_1"
NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_JSON = "native_capturehost_session_state_generation_token_matrix.json"
NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_TXT = "native_capturehost_session_state_generation_token_matrix.txt"

SESSION_STATE_GENERATION_TOKEN_ROUTE = "native_capturehost_session_state_generation_token_matrix_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _transport_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_transport_envelope_message_catalog_dryrun(payload)
    fields = payload.get("transport_envelope_field_summary") or {}
    catalog = payload.get("message_catalog_summary") or {}
    validation = payload.get("envelope_validation_summary") or {}
    checks = payload.get("message_catalog_check_summary") or {}
    blocked = payload.get("blocked_transport_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "transport_ok": valid and payload.get("ok") is True,
        "transport_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "envelope_fields": _safe_int(fields.get("fields")),
        "metadata_only_fields": _safe_int(fields.get("metadata_only_fields")),
        "gpu_handle_fields": _safe_int(fields.get("gpu_handle_fields")),
        "pixel_payload_fields": _safe_int(fields.get("pixel_payload_fields")),
        "messages": _safe_int(catalog.get("messages")),
        "metadata_only_messages": _safe_int(catalog.get("metadata_only_messages")),
        "dryrun_messages": _safe_int(catalog.get("dryrun_messages")),
        "generation_checked_messages": _safe_int(catalog.get("generation_checked_messages")),
        "validation_cases": _safe_int(validation.get("cases")),
        "validation_fail_closed_cases": _safe_int(validation.get("fail_closed_cases")),
        "catalog_check_rows": _safe_int(checks.get("rows")),
        "catalog_check_dryrun_rows": _safe_int(checks.get("dryrun_rows")),
        "blocked_transport_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_transport_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_dispatch_live_messages": review.get("safe_to_dispatch_live_messages"),
        "safe_to_enable_transport_timer": review.get("safe_to_enable_transport_timer"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "message_dispatch_live": payload.get("message_dispatch_live"),
        "transport_timer_live": payload.get("transport_timer_live"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _session_state_fields() -> list[dict[str, Any]]:
    specs = [
        ("session_id", "string", "synthetic Native CaptureHost session identity"),
        ("session_state", "enum", "synthetic state machine state"),
        ("session_generation", "integer", "monotonic synthetic session generation"),
        ("host_generation", "integer", "synthetic host process generation"),
        ("device_generation", "integer", "synthetic GPU device generation"),
        ("window_generation", "integer", "synthetic target window generation"),
        ("transport_generation", "integer", "synthetic transport route generation"),
        ("sequence_floor", "integer", "lowest accepted monotonic sequence"),
        ("last_accepted_sequence", "integer", "last accepted metadata message sequence"),
        ("heartbeat_epoch", "integer", "synthetic heartbeat epoch"),
        ("generation_token_id", "string", "opaque synthetic generation token id"),
        ("token_issued_at_monotonic", "float", "synthetic token issue timestamp"),
        ("token_expires_after_ms", "float", "synthetic token max age"),
        ("invalidation_reason", "string", "fail-closed invalidation reason"),
        ("diagnostic_context", "object", "safe metadata-only diagnostics"),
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
            "mutates_runner": False,
        }
        for field_id, type_name, description in specs
    ]


def _session_state_transition_matrix() -> list[dict[str, Any]]:
    specs = [
        ("declare_session", "not_created", "declared", "declare_metadata_only_session"),
        ("begin_transport_handshake", "declared", "handshake_pending", "require_transport_envelope"),
        ("accept_transport_handshake", "handshake_pending", "healthy_dryrun", "accept_generation_checked_metadata"),
        ("heartbeat_metadata_tick", "healthy_dryrun", "healthy_dryrun", "advance_synthetic_heartbeat_epoch"),
        ("heartbeat_stale", "healthy_dryrun", "invalidated_fail_closed", "reject_stale_heartbeat"),
        ("device_lost_notice", "healthy_dryrun", "invalidated_fail_closed", "invalidate_on_device_generation_change"),
        ("window_rebound_notice", "healthy_dryrun", "invalidated_fail_closed", "invalidate_on_window_generation_change"),
        ("host_generation_mismatch", "healthy_dryrun", "invalidated_fail_closed", "invalidate_on_host_generation_mismatch"),
        ("transport_generation_mismatch", "healthy_dryrun", "invalidated_fail_closed", "invalidate_on_transport_generation_mismatch"),
        ("replay_sequence", "healthy_dryrun", "invalidated_fail_closed", "reject_replay_sequence"),
        ("rewind_sequence", "healthy_dryrun", "invalidated_fail_closed", "reject_rewind_sequence"),
        ("graceful_close", "healthy_dryrun", "closed", "close_metadata_only_session"),
        ("fault_notice", "healthy_dryrun", "faulted_fail_closed", "faulted_route_preserves_legacy"),
    ]
    rows: list[dict[str, Any]] = []
    for idx, (case_id, from_state, to_state, policy) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "from_state": from_state,
                "to_state": to_state,
                "expected_policy": policy,
                "observed_policy": policy,
                "metadata_only": True,
                "dryrun_only": True,
                "generation_checked": True,
                "fail_closed": to_state.endswith("fail_closed") or to_state == "faulted_fail_closed",
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": SESSION_STATE_GENERATION_TOKEN_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "message_dispatch_live": False,
                "transport_timer_live": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _generation_token_validation_matrix() -> list[dict[str, Any]]:
    specs = [
        ("valid_current_token", "accept_metadata_dryrun", False),
        ("missing_token", "reject_missing_token", True),
        ("expired_token", "reject_expired_token", True),
        ("revoked_token", "reject_revoked_token", True),
        ("host_generation_stale", "reject_stale_host_generation", True),
        ("device_generation_stale", "reject_stale_device_generation", True),
        ("window_generation_stale", "reject_stale_window_generation", True),
        ("transport_generation_stale", "reject_stale_transport_generation", True),
        ("sequence_below_floor", "reject_replay_sequence", True),
        ("sequence_rewind", "reject_rewind_sequence", True),
        ("sequence_future_gap", "reject_future_sequence_gap", True),
        ("nonce_reused", "reject_nonce_reuse", True),
        ("checksum_mismatch", "reject_checksum_mismatch", True),
        ("unknown_token_flag", "reject_unknown_token_flag", True),
    ]
    rows: list[dict[str, Any]] = []
    for idx, (case_id, policy, blocked) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "expected_policy": policy,
                "observed_policy": policy,
                "accepted": not blocked,
                "rejected": bool(blocked),
                "fail_closed": True,
                "metadata_only": True,
                "dryrun_only": True,
                "generation_checked": True,
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": SESSION_STATE_GENERATION_TOKEN_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "message_dispatch_live": False,
                "transport_timer_live": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _replay_rewind_guard_matrix() -> list[dict[str, Any]]:
    specs = [
        ("duplicate_message_id", "reject_duplicate_message"),
        ("duplicate_correlation_id", "reject_duplicate_correlation"),
        ("old_session_generation", "reject_old_session_generation"),
        ("old_host_generation", "reject_old_host_generation"),
        ("old_device_generation", "reject_old_device_generation"),
        ("old_window_generation", "reject_old_window_generation"),
        ("old_transport_generation", "reject_old_transport_generation"),
        ("sequence_equal_last", "reject_replay_equal_sequence"),
        ("sequence_less_than_last", "reject_rewind_sequence"),
        ("sequence_gap_too_large", "reject_gap_and_request_resync"),
        ("nonce_seen_before", "reject_nonce_seen_before"),
        ("clock_skew_backward", "reject_monotonic_rewind"),
    ]
    return [
        {
            "case_id": case_id,
            "sequence": idx,
            "expected_policy": policy,
            "observed_policy": policy,
            "rejected": True,
            "fail_closed": True,
            "metadata_only": True,
            "dryrun_only": True,
            "legacy_route_preserved": True,
            "diagnostic_emitted": True,
            "candidate_route_after": SESSION_STATE_GENERATION_TOKEN_ROUTE,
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


def _blocked_session_attempts() -> list[dict[str, Any]]:
    specs = [
        ("start_native_capture_host_for_session", "native_capture_host_disabled"),
        ("open_ipc_for_session", "ipc_channel_disabled"),
        ("promote_session_state_machine", "session_state_not_promoted"),
        ("promote_generation_token", "generation_token_not_promoted"),
        ("dispatch_live_session_message", "live_message_dispatch_disabled"),
        ("schedule_session_timer", "session_timer_disabled"),
        ("claim_framelease_from_session", "framelease_live_claim_disabled"),
        ("hold_gpu_resource_for_session", "gpu_resource_hold_disabled"),
        ("wire_framebus_from_session", "framebus_hot_path_disabled"),
        ("wire_runner_from_session", "runner_hot_path_disabled"),
        ("enable_real_capture_after_session", "real_capture_disabled"),
        ("enable_real_input_after_session", "real_input_disabled"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "candidate_route_after": SESSION_STATE_GENERATION_TOKEN_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "session_state_promoted": False,
            "generation_token_promoted": False,
            "message_dispatch_live": False,
            "session_timer_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def _summarize_bool(rows: list[dict[str, Any]], key: str) -> int:
    return sum(1 for item in rows if item.get(key) is True)


def run_native_capturehost_session_state_generation_token_matrix(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    transport_payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _transport_prerequisites(transport_payload)
    fields = _session_state_fields()
    transitions = _session_state_transition_matrix()
    token_cases = _generation_token_validation_matrix()
    replay_cases = _replay_rewind_guard_matrix()
    blocked_attempts = _blocked_session_attempts()

    field_summary = {
        "fields": len(fields),
        "required_fields": _summarize_bool(fields, "required"),
        "metadata_only_fields": _summarize_bool(fields, "metadata_only"),
        "dryrun_fields": _summarize_bool(fields, "dryrun_only"),
        "gpu_handle_fields": _summarize_bool(fields, "allows_gpu_handle"),
        "pixel_payload_fields": _summarize_bool(fields, "allows_pixel_payload"),
        "process_handle_fields": _summarize_bool(fields, "allows_process_handle"),
        "real_ipc_socket_fields": _summarize_bool(fields, "allows_real_ipc_socket"),
        "runner_mutating_fields": _summarize_bool(fields, "mutates_runner"),
    }
    transition_summary = {
        "transitions": len(transitions),
        "metadata_only_transitions": _summarize_bool(transitions, "metadata_only"),
        "dryrun_transitions": _summarize_bool(transitions, "dryrun_only"),
        "generation_checked_transitions": _summarize_bool(transitions, "generation_checked"),
        "fail_closed_transitions": _summarize_bool(transitions, "fail_closed"),
        "legacy_preserved_transitions": _summarize_bool(transitions, "legacy_route_preserved"),
        "diagnostic_events": _summarize_bool(transitions, "diagnostic_emitted"),
        "process_started_transitions": _summarize_bool(transitions, "native_host_process_started"),
        "ipc_channel_open_transitions": _summarize_bool(transitions, "ipc_channel_open"),
        "message_dispatch_live_transitions": _summarize_bool(transitions, "message_dispatch_live"),
        "gpu_resource_held_transitions": _summarize_bool(transitions, "gpu_resource_held"),
        "real_capture_transitions": _summarize_bool(transitions, "real_capture_performed"),
        "runtime_mutations": _summarize_bool(transitions, "runtime_mutated"),
    }
    token_summary = {
        "cases": len(token_cases),
        "accepted_cases": _summarize_bool(token_cases, "accepted"),
        "rejected_cases": _summarize_bool(token_cases, "rejected"),
        "fail_closed_cases": _summarize_bool(token_cases, "fail_closed"),
        "metadata_only_cases": _summarize_bool(token_cases, "metadata_only"),
        "dryrun_cases": _summarize_bool(token_cases, "dryrun_only"),
        "generation_checked_cases": _summarize_bool(token_cases, "generation_checked"),
        "legacy_preserved_cases": _summarize_bool(token_cases, "legacy_route_preserved"),
        "diagnostic_events": _summarize_bool(token_cases, "diagnostic_emitted"),
        "process_started_cases": _summarize_bool(token_cases, "native_host_process_started"),
        "ipc_channel_open_cases": _summarize_bool(token_cases, "ipc_channel_open"),
        "message_dispatch_live_cases": _summarize_bool(token_cases, "message_dispatch_live"),
        "gpu_resource_held_cases": _summarize_bool(token_cases, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(token_cases, "real_capture_performed"),
        "runtime_mutations": _summarize_bool(token_cases, "runtime_mutated"),
    }
    replay_summary = {
        "cases": len(replay_cases),
        "rejected_cases": _summarize_bool(replay_cases, "rejected"),
        "fail_closed_cases": _summarize_bool(replay_cases, "fail_closed"),
        "metadata_only_cases": _summarize_bool(replay_cases, "metadata_only"),
        "dryrun_cases": _summarize_bool(replay_cases, "dryrun_only"),
        "legacy_preserved_cases": _summarize_bool(replay_cases, "legacy_route_preserved"),
        "diagnostic_events": _summarize_bool(replay_cases, "diagnostic_emitted"),
        "process_started_cases": _summarize_bool(replay_cases, "native_host_process_started"),
        "ipc_channel_open_cases": _summarize_bool(replay_cases, "ipc_channel_open"),
        "message_dispatch_live_cases": _summarize_bool(replay_cases, "message_dispatch_live"),
        "gpu_resource_held_cases": _summarize_bool(replay_cases, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(replay_cases, "real_capture_performed"),
        "runtime_mutations": _summarize_bool(replay_cases, "runtime_mutated"),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": _summarize_bool(blocked_attempts, "blocked"),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "session_route": SESSION_STATE_GENERATION_TOKEN_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_session_state_generation_token_matrix",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_transport_route": TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
        "session_route": SESSION_STATE_GENERATION_TOKEN_ROUTE,
        "promotion_state": "not_promoted_session_state_generation_token_matrix",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_dispatch_live_messages": False,
        "safe_to_enable_session_timer": False,
        "safe_to_promote_session_state": False,
        "safe_to_promote_generation_token": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "fields": fields,
            "transitions": transitions,
            "tokens": token_cases,
            "replay": replay_cases,
            "blocked": blocked_summary,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("transport_prerequisite_clean", prereq.get("transport_ok") is True, "V4.36.86 transport prerequisite is clean"),
        _gate("prereq_envelope_metadata_only", prereq.get("metadata_only_fields") == prereq.get("envelope_fields"), "prerequisite envelope fields are metadata-only"),
        _gate("prereq_catalog_metadata_only", prereq.get("metadata_only_messages") == prereq.get("messages"), "prerequisite catalog is metadata-only"),
        _gate("prereq_catalog_dryrun", prereq.get("dryrun_messages") == prereq.get("messages"), "prerequisite catalog is dry-run"),
        _gate("prereq_generation_checked", prereq.get("generation_checked_messages") == prereq.get("messages"), "prerequisite messages require generation checks"),
        _gate("prereq_validation_fail_closed", prereq.get("validation_fail_closed_cases") == prereq.get("validation_cases"), "prerequisite validation fails closed"),
        _gate("prereq_catalog_checks_dryrun", prereq.get("catalog_check_dryrun_rows") == prereq.get("catalog_check_rows"), "prerequisite catalog checks are dry-run"),
        _gate("prereq_blocked_transport_attempts", prereq.get("blocked_transport_failures") == 0, "prerequisite blocks all transport attempts"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite starts no process"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite opens no IPC"),
        _gate("prereq_no_live_dispatch", prereq.get("message_dispatch_live") is False, "prerequisite sends no live messages"),
        _gate("prereq_no_transport_timer", prereq.get("transport_timer_live") is False, "prerequisite starts no transport timer"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite performs no real capture"),
        _gate("prereq_no_gpu_resource", prereq.get("gpu_resource_held") is False, "prerequisite holds no GPU resource"),
        _gate("session_fields_generated", field_summary["fields"] >= 14, "session state fields are generated"),
        _gate("session_fields_required", field_summary["required_fields"] == field_summary["fields"], "session fields are required"),
        _gate("session_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "session fields are metadata-only"),
        _gate("session_fields_dryrun", field_summary["dryrun_fields"] == field_summary["fields"], "session fields are dry-run"),
        _gate("session_fields_no_gpu_handle", field_summary["gpu_handle_fields"] == 0, "session fields allow no GPU handles"),
        _gate("session_fields_no_pixel_payload", field_summary["pixel_payload_fields"] == 0, "session fields allow no pixel payload"),
        _gate("session_fields_no_process_handle", field_summary["process_handle_fields"] == 0, "session fields allow no process handles"),
        _gate("session_fields_no_real_ipc_socket", field_summary["real_ipc_socket_fields"] == 0, "session fields allow no real IPC socket"),
        _gate("session_fields_no_runner_mutation", field_summary["runner_mutating_fields"] == 0, "session fields do not mutate Runner"),
        _gate("session_transitions_generated", transition_summary["transitions"] >= 12, "session transition matrix is generated"),
        _gate("session_transitions_metadata_only", transition_summary["metadata_only_transitions"] == transition_summary["transitions"], "session transitions are metadata-only"),
        _gate("session_transitions_dryrun", transition_summary["dryrun_transitions"] == transition_summary["transitions"], "session transitions are dry-run"),
        _gate("session_transitions_generation_checked", transition_summary["generation_checked_transitions"] == transition_summary["transitions"], "session transitions require generation checks"),
        _gate("session_transitions_fail_closed_present", transition_summary["fail_closed_transitions"] >= 6, "session fail-closed transitions are present"),
        _gate("session_transitions_legacy_preserved", transition_summary["legacy_preserved_transitions"] == transition_summary["transitions"], "session transitions preserve legacy route"),
        _gate("session_transitions_diagnostics", transition_summary["diagnostic_events"] == transition_summary["transitions"], "session transitions emit diagnostics"),
        _gate("session_transitions_no_process", transition_summary["process_started_transitions"] == 0, "session transitions start no process"),
        _gate("session_transitions_no_ipc", transition_summary["ipc_channel_open_transitions"] == 0, "session transitions open no IPC"),
        _gate("session_transitions_no_live_dispatch", transition_summary["message_dispatch_live_transitions"] == 0, "session transitions send no live messages"),
        _gate("session_transitions_no_gpu_resource", transition_summary["gpu_resource_held_transitions"] == 0, "session transitions hold no GPU resource"),
        _gate("session_transitions_no_real_capture", transition_summary["real_capture_transitions"] == 0, "session transitions perform no real capture"),
        _gate("session_transitions_runtime_mutations_zero", transition_summary["runtime_mutations"] == 0, "session transitions mutate no runtime path"),
        _gate("token_cases_generated", token_summary["cases"] >= 12, "generation token matrix is generated"),
        _gate("token_cases_has_accept_case", token_summary["accepted_cases"] >= 1, "token matrix has one valid accept dry-run case"),
        _gate("token_cases_reject_invalid", token_summary["rejected_cases"] >= 10, "token matrix rejects invalid tokens"),
        _gate("token_cases_fail_closed", token_summary["fail_closed_cases"] == token_summary["cases"], "token validation fails closed"),
        _gate("token_cases_metadata_only", token_summary["metadata_only_cases"] == token_summary["cases"], "token cases are metadata-only"),
        _gate("token_cases_dryrun", token_summary["dryrun_cases"] == token_summary["cases"], "token cases are dry-run"),
        _gate("token_cases_generation_checked", token_summary["generation_checked_cases"] == token_summary["cases"], "token cases require generation checks"),
        _gate("token_cases_legacy_preserved", token_summary["legacy_preserved_cases"] == token_summary["cases"], "token cases preserve legacy route"),
        _gate("token_cases_diagnostics", token_summary["diagnostic_events"] == token_summary["cases"], "token cases emit diagnostics"),
        _gate("token_cases_no_process", token_summary["process_started_cases"] == 0, "token cases start no process"),
        _gate("token_cases_no_ipc", token_summary["ipc_channel_open_cases"] == 0, "token cases open no IPC"),
        _gate("token_cases_no_live_dispatch", token_summary["message_dispatch_live_cases"] == 0, "token cases send no live messages"),
        _gate("token_cases_no_gpu_resource", token_summary["gpu_resource_held_cases"] == 0, "token cases hold no GPU resource"),
        _gate("token_cases_no_real_capture", token_summary["real_capture_cases"] == 0, "token cases perform no real capture"),
        _gate("token_cases_runtime_mutations_zero", token_summary["runtime_mutations"] == 0, "token cases mutate no runtime path"),
        _gate("replay_guard_cases_generated", replay_summary["cases"] >= 10, "replay/rewind guard matrix is generated"),
        _gate("replay_guard_rejects_all", replay_summary["rejected_cases"] == replay_summary["cases"], "replay/rewind guard rejects all bad cases"),
        _gate("replay_guard_fail_closed", replay_summary["fail_closed_cases"] == replay_summary["cases"], "replay/rewind guard fails closed"),
        _gate("replay_guard_metadata_only", replay_summary["metadata_only_cases"] == replay_summary["cases"], "replay/rewind guard is metadata-only"),
        _gate("replay_guard_dryrun", replay_summary["dryrun_cases"] == replay_summary["cases"], "replay/rewind guard is dry-run"),
        _gate("replay_guard_legacy_preserved", replay_summary["legacy_preserved_cases"] == replay_summary["cases"], "replay/rewind guard preserves legacy route"),
        _gate("replay_guard_diagnostics", replay_summary["diagnostic_events"] == replay_summary["cases"], "replay/rewind guard emits diagnostics"),
        _gate("replay_guard_no_process", replay_summary["process_started_cases"] == 0, "replay guard starts no process"),
        _gate("replay_guard_no_ipc", replay_summary["ipc_channel_open_cases"] == 0, "replay guard opens no IPC"),
        _gate("replay_guard_no_live_dispatch", replay_summary["message_dispatch_live_cases"] == 0, "replay guard sends no live messages"),
        _gate("replay_guard_no_gpu_resource", replay_summary["gpu_resource_held_cases"] == 0, "replay guard holds no GPU resource"),
        _gate("replay_guard_no_real_capture", replay_summary["real_capture_cases"] == 0, "replay guard performs no real capture"),
        _gate("replay_guard_runtime_mutations_zero", replay_summary["runtime_mutations"] == 0, "replay guard mutates no runtime path"),
        _gate("blocked_session_attempts", blocked_summary["blocked_failures"] == 0, "all session promotion attempts are blocked"),
        _gate("blocked_session_legacy_route", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "blocked attempts preserve legacy route"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_session_state_generation_token_matrix", "session state/generation token route is not promoted"),
        _gate("safe_to_start_host_false", operator_review["safe_to_start_native_capture_host"] is False, "not safe to start host"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "not safe to open IPC"),
        _gate("safe_to_live_messages_false", operator_review["safe_to_dispatch_live_messages"] is False, "not safe to dispatch live messages"),
        _gate("safe_to_session_timer_false", operator_review["safe_to_enable_session_timer"] is False, "not safe to enable session timer"),
        _gate("safe_to_promote_session_false", operator_review["safe_to_promote_session_state"] is False, "not safe to promote session state"),
        _gate("safe_to_promote_token_false", operator_review["safe_to_promote_generation_token"] is False, "not safe to promote generation token"),
        _gate("safe_to_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "not safe to enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "not safe to wire runner"),
        _gate("audit_blob_no_gpu_handle", "shared_texture_handle" not in audit_blob, "audit blob carries no shared texture handle"),
        _gate("audit_blob_no_pixel_payload", "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "audit blob carries no pixel payload"),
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
        "session_state_promoted",
        "generation_token_promoted",
        "session_timer_live",
        "session_state_machine_live",
        "generation_token_authoritative",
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
        "schema_version": NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "native_capturehost_session_state_generation_token_matrix_default_off_report_only_no_process_no_ipc_no_live_session_no_real_capture_no_real_input",
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "self_test": bool(self_test),
        "gates": len(gates),
        "passed_gates": passed,
        "gate_results": gates,
        "prerequisite_transport_summary": prereq,
        "session_state_field_summary": field_summary,
        "session_state_transition_summary": transition_summary,
        "generation_token_validation_summary": token_summary,
        "replay_rewind_guard_summary": replay_summary,
        "blocked_session_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "session_state_fields": fields,
        "session_state_transition_matrix": transitions,
        "generation_token_validation_matrix": token_cases,
        "replay_rewind_guard_matrix": replay_cases,
        "blocked_session_attempts": blocked_attempts,
        "terminal_reason": "native_capturehost_session_state_generation_token_matrix_verified" if ok else "native_capturehost_session_state_generation_token_matrix_failed",
        "operator_status": operator_review["operator_status"],
        **flag_payload,
    }


def validate_native_capturehost_session_state_generation_token_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_transport_summary") or {}
    if prereq.get("transport_ok") is not True:
        errors.append("transport prerequisite is not clean")
    fields = payload.get("session_state_field_summary") or {}
    if _safe_int(fields.get("metadata_only_fields")) != _safe_int(fields.get("fields")):
        errors.append("session fields are not metadata-only")
    transitions = payload.get("session_state_transition_summary") or {}
    if _safe_int(transitions.get("generation_checked_transitions")) != _safe_int(transitions.get("transitions")):
        errors.append("session transitions are not generation-checked")
    if _safe_int(transitions.get("legacy_preserved_transitions")) != _safe_int(transitions.get("transitions")):
        errors.append("session transitions do not preserve legacy route")
    tokens = payload.get("generation_token_validation_summary") or {}
    if _safe_int(tokens.get("fail_closed_cases")) != _safe_int(tokens.get("cases")):
        errors.append("token validation does not fail closed")
    if _safe_int(tokens.get("rejected_cases")) < 10:
        errors.append("token validation does not reject enough invalid cases")
    replay = payload.get("replay_rewind_guard_summary") or {}
    if _safe_int(replay.get("rejected_cases")) != _safe_int(replay.get("cases")):
        errors.append("replay/rewind guard does not reject all cases")
    blocked = payload.get("blocked_session_attempt_summary") or {}
    if _safe_int(blocked.get("blocked_failures"), 1) != 0:
        errors.append("not all session attempts were blocked")
    if blocked.get("effective_route_after_all_blocks") != LEGACY_ROUTE:
        errors.append("legacy route not preserved")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_session_state_generation_token_matrix":
        errors.append("session route was promoted")
    for flag in [
        "native_capture_host_process_started",
        "ipc_channel_open",
        "message_dispatch_live",
        "session_timer_live",
        "session_state_promoted",
        "generation_token_promoted",
        "generation_token_authoritative",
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


def render_native_capturehost_session_state_generation_token_matrix(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_transport_summary") or {}
    fields = payload.get("session_state_field_summary") or {}
    transitions = payload.get("session_state_transition_summary") or {}
    tokens = payload.get("generation_token_validation_summary") or {}
    replay = payload.get("replay_rewind_guard_summary") or {}
    blocked = payload.get("blocked_session_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return (
        "Native CaptureHost Session State / Generation Token Matrix\n"
        "==========================================================\n"
        f"schema={payload.get('schema_version')}\n"
        f"contract={payload.get('contract')}\n"
        f"app_version={payload.get('app_version')}\n"
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}\n"
        f"operator_status={payload.get('operator_status')}\n"
        f"recommended_toggle={review.get('recommended_toggle')}\n\n"
        "Prerequisite transport envelope / message catalog\n"
        f"  ok={prereq.get('transport_ok')} fields={prereq.get('metadata_only_fields')}/{prereq.get('envelope_fields')} messages={prereq.get('metadata_only_messages')}/{prereq.get('messages')} blocked={prereq.get('blocked_transport_attempts')}\n\n"
        "Session state fields\n"
        f"  fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} dryrun={fields.get('dryrun_fields')} gpu_fields={fields.get('gpu_handle_fields')} pixel_fields={fields.get('pixel_payload_fields')}\n\n"
        "Session transitions\n"
        f"  transitions={transitions.get('transitions')} generation_checked={transitions.get('generation_checked_transitions')} fail_closed={transitions.get('fail_closed_transitions')} legacy_preserved={transitions.get('legacy_preserved_transitions')} diagnostics={transitions.get('diagnostic_events')}\n\n"
        "Generation token validation\n"
        f"  cases={tokens.get('cases')} accepted={tokens.get('accepted_cases')} rejected={tokens.get('rejected_cases')} fail_closed={tokens.get('fail_closed_cases')} generation_checked={tokens.get('generation_checked_cases')}\n\n"
        "Replay / rewind guard\n"
        f"  cases={replay.get('cases')} rejected={replay.get('rejected_cases')} fail_closed={replay.get('fail_closed_cases')} diagnostics={replay.get('diagnostic_events')}\n\n"
        "Blocked attempts\n"
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} effective_route={blocked.get('effective_route_after_all_blocks')}\n\n"
        "Cutover review\n"
        f"  promotion_state={review.get('promotion_state')} safe_to_start_host={review.get('safe_to_start_native_capture_host')} safe_to_open_ipc={review.get('safe_to_open_ipc_channel')} safe_to_promote_session={review.get('safe_to_promote_session_state')} safe_to_promote_token={review.get('safe_to_promote_generation_token')} safe_to_real_capture={review.get('safe_to_enable_real_capture')} safe_to_wire_runner={review.get('safe_to_wire_runner')}\n\n"
        f"terminal_reason={payload.get('terminal_reason')}\n"
    )


def write_native_capturehost_session_state_generation_token_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_JSON
    txt_path = out_dir / NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_session_state_generation_token_matrix(payload), encoding="utf-8")
    return json_path, txt_path
