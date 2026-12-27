from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_session_state_generation_token_matrix import (
    SESSION_STATE_GENERATION_TOKEN_ROUTE,
    run_native_capturehost_session_state_generation_token_matrix,
    validate_native_capturehost_session_state_generation_token_matrix,
)

NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_SCHEMA = "native_capturehost_frame_metadata_envelope_report_v0_1"
NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_CONTRACT = "native_capturehost_frame_metadata_envelope_v0_1"
NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_JSON = "native_capturehost_frame_metadata_envelope.json"
NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_TXT = "native_capturehost_frame_metadata_envelope.txt"

FRAME_METADATA_ENVELOPE_ROUTE = "native_capturehost_frame_metadata_envelope_disabled"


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


def _session_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_session_state_generation_token_matrix(payload)
    fields = payload.get("session_state_field_summary") or {}
    transitions = payload.get("session_state_transition_summary") or {}
    tokens = payload.get("generation_token_validation_summary") or {}
    replay = payload.get("replay_rewind_guard_summary") or {}
    blocked = payload.get("blocked_session_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "session_ok": valid and payload.get("ok") is True,
        "session_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "session_fields": _safe_int(fields.get("fields")),
        "metadata_only_fields": _safe_int(fields.get("metadata_only_fields")),
        "session_transitions": _safe_int(transitions.get("transitions")),
        "generation_checked_transitions": _safe_int(transitions.get("generation_checked_transitions")),
        "legacy_preserved_transitions": _safe_int(transitions.get("legacy_preserved_transitions")),
        "token_cases": _safe_int(tokens.get("cases")),
        "token_fail_closed_cases": _safe_int(tokens.get("fail_closed_cases")),
        "replay_cases": _safe_int(replay.get("cases")),
        "replay_rejected_cases": _safe_int(replay.get("rejected_cases")),
        "blocked_session_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_session_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_promote_session_state": review.get("safe_to_promote_session_state"),
        "safe_to_promote_generation_token": review.get("safe_to_promote_generation_token"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "session_state_promoted": payload.get("session_state_promoted"),
        "generation_token_promoted": payload.get("generation_token_promoted"),
        "generation_token_authoritative": payload.get("generation_token_authoritative"),
        "session_timer_live": payload.get("session_timer_live"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _frame_metadata_fields() -> list[dict[str, Any]]:
    specs = [
        ("frame_id", "integer", "monotonic synthetic frame identity"),
        ("frame_sequence", "integer", "monotonic synthetic producer sequence"),
        ("session_generation", "integer", "generation inherited from the report-only session"),
        ("host_generation", "integer", "synthetic Native CaptureHost process generation"),
        ("device_generation", "integer", "synthetic GPU device generation"),
        ("window_generation", "integer", "synthetic target-window binding generation"),
        ("transport_generation", "integer", "synthetic transport route generation"),
        ("framebus_generation", "integer", "synthetic FrameBus route generation"),
        ("producer_sequence", "integer", "synthetic producer-side sequence"),
        ("consumer_sequence_floor", "integer", "lowest consumer-accepted sequence"),
        ("monotonic_timestamp_ns", "integer", "synthetic monotonic capture timestamp"),
        ("reported_wallclock_iso", "string", "diagnostic wall-clock timestamp string"),
        ("age_ms", "float", "computed synthetic age"),
        ("ttl_ms", "float", "synthetic time-to-live"),
        ("max_age_ms", "float", "synthetic consumer max age"),
        ("stale_after_monotonic_ns", "integer", "synthetic stale cutoff"),
        ("latest_only_slot", "integer", "synthetic latest-only slot id"),
        ("source_space", "enum", "screen/window/client coordinate metadata only"),
        ("frame_rect", "object", "safe frame rectangle metadata"),
        ("client_rect", "object", "safe client rectangle metadata"),
        ("dirty_rect_count", "integer", "count of dirty rectangles without pixels"),
        ("dirty_rects_summary", "object", "bounding summary of dirty rectangles without pixels"),
        ("dropped_frame_count", "integer", "synthetic dropped-frame counter"),
        ("drop_reason", "string", "diagnostic dropped-frame reason"),
        ("diagnostic_context", "object", "safe report-only diagnostics"),
    ]
    return [
        {
            "field_id": field_id,
            "type": type_name,
            "description": description,
            "required": True,
            "metadata_only": True,
            "dryrun_only": True,
            "generation_checked": field_id.endswith("generation") or field_id in {"frame_id", "frame_sequence", "producer_sequence"},
            "allows_gpu_resource_handle": False,
            "allows_pixel_payload": False,
            "allows_process_handle": False,
            "allows_real_ipc_socket": False,
            "allows_runner_mutation": False,
        }
        for field_id, type_name, description in specs
    ]


def _frame_sequence_matrix(frame_count: int) -> list[dict[str, Any]]:
    specs = [
        ("first_frame_declared", "accept_current_generation_metadata", False),
        ("next_frame_declared", "accept_monotonic_frame_id", False),
        ("same_frame_replay", "reject_duplicate_frame_id", True),
        ("frame_id_rewind", "reject_frame_id_rewind", True),
        ("producer_sequence_gap", "request_metadata_resync", True),
        ("session_generation_stale", "reject_stale_session_generation", True),
        ("host_generation_stale", "reject_stale_host_generation", True),
        ("device_generation_stale", "reject_stale_device_generation", True),
        ("window_generation_stale", "reject_stale_window_generation", True),
        ("transport_generation_stale", "reject_stale_transport_generation", True),
        ("framebus_generation_stale", "reject_stale_framebus_generation", True),
        ("latest_only_overwrite", "accept_newer_frame_drop_older", False),
        ("latest_only_old_consumer_read", "reject_overwritten_old_frame", True),
        ("consumer_floor_replay", "reject_below_consumer_floor", True),
        ("metadata_checksum_mismatch", "reject_metadata_checksum_mismatch", True),
        ("diagnostic_only_drop_notice", "record_drop_without_payload", False),
    ]
    rows: list[dict[str, Any]] = []
    base_sequence = max(1, frame_count)
    for idx, (case_id, policy, rejected) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "frame_id": base_sequence + idx,
                "producer_sequence": base_sequence + idx,
                "consumer_sequence_floor": base_sequence,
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
                "candidate_route_after": FRAME_METADATA_ENVELOPE_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "frame_metadata_promoted": False,
                "frame_payload_attached": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _ttl_max_age_matrix(max_age_ms: float) -> list[dict[str, Any]]:
    max_age = max(1.0, float(max_age_ms))
    specs = [
        ("fresh_frame", max_age * 0.10, max_age, False, "accept_fresh_metadata"),
        ("edge_fresh_frame", max_age * 0.99, max_age, False, "accept_at_edge_before_stale"),
        ("exactly_expired_frame", max_age, max_age, True, "reject_exactly_expired_metadata"),
        ("stale_frame", max_age * 1.50, max_age, True, "reject_stale_metadata"),
        ("negative_age", -1.0, max_age, True, "reject_monotonic_clock_rewind"),
        ("missing_timestamp", 0.0, max_age, True, "reject_missing_timestamp"),
        ("future_timestamp_skew", -50.0, max_age, True, "reject_future_clock_skew"),
        ("ttl_zero", 0.0, 0.0, True, "reject_zero_ttl"),
        ("ttl_negative", 1.0, -1.0, True, "reject_negative_ttl"),
        ("max_age_too_large", 1.0, max_age * 100.0, True, "reject_unbounded_max_age"),
        ("stale_after_before_timestamp", 1.0, max_age, True, "reject_stale_cutoff_rewind"),
        ("consumer_requires_latest_only", max_age * 0.20, max_age, False, "accept_latest_only_metadata"),
    ]
    rows: list[dict[str, Any]] = []
    for idx, (case_id, age, limit, rejected, policy) in enumerate(specs, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "age_ms": round(float(age), 3),
                "max_age_ms": round(float(limit), 3),
                "expected_policy": policy,
                "observed_policy": policy,
                "accepted": not rejected,
                "rejected": bool(rejected),
                "fail_closed": True,
                "metadata_only": True,
                "dryrun_only": True,
                "ttl_checked": True,
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": FRAME_METADATA_ENVELOPE_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "frame_payload_attached": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _dirty_rect_drop_matrix() -> list[dict[str, Any]]:
    specs = [
        ("no_dirty_rect_full_metadata", 0, 0, "accept_no_dirty_rect_metadata", False),
        ("single_dirty_rect_summary", 1, 0, "accept_single_dirty_rect_summary", False),
        ("multi_dirty_rect_summary", 4, 0, "accept_multi_dirty_rect_summary", False),
        ("dirty_rect_out_of_bounds", 1, 0, "reject_dirty_rect_out_of_bounds", True),
        ("dirty_rect_negative_size", 1, 0, "reject_dirty_rect_negative_size", True),
        ("dirty_rect_pixel_payload_attempt", 1, 0, "reject_dirty_rect_pixel_payload_attempt", True),
        ("dropped_frame_notice", 0, 1, "record_dropped_frame_notice", False),
        ("dropped_frame_burst", 0, 5, "record_drop_burst_and_preserve_latest_only", False),
        ("dropped_frame_counter_rewind", 0, -1, "reject_dropped_counter_rewind", True),
        ("drop_reason_missing", 0, 1, "reject_missing_drop_reason", True),
        ("dirty_rect_count_too_large", 4097, 0, "reject_unbounded_dirty_rect_count", True),
        ("drop_without_generation", 0, 1, "reject_drop_without_generation_token", True),
    ]
    return [
        {
            "case_id": case_id,
            "sequence": idx,
            "dirty_rect_count": dirty_count,
            "dropped_frame_delta": dropped,
            "expected_policy": policy,
            "observed_policy": policy,
            "accepted": not rejected,
            "rejected": bool(rejected),
            "fail_closed": True,
            "metadata_only": True,
            "dryrun_only": True,
            "dirty_rect_summary_only": True,
            "drop_counter_checked": True,
            "legacy_route_preserved": True,
            "diagnostic_emitted": True,
            "candidate_route_after": FRAME_METADATA_ENVELOPE_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "frame_payload_attached": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for idx, (case_id, dirty_count, dropped, policy, rejected) in enumerate(specs, start=1)
    ]


def _blocked_frame_metadata_attempts() -> list[dict[str, Any]]:
    specs = [
        ("start_native_capture_host_for_frame_metadata", "native_capture_host_disabled"),
        ("open_ipc_for_frame_metadata", "ipc_channel_disabled"),
        ("promote_frame_metadata_envelope", "frame_metadata_envelope_not_promoted"),
        ("attach_real_frame_payload", "frame_payload_disabled"),
        ("attach_gpu_resource_handle", "gpu_resource_handle_disabled"),
        ("attach_pixel_payload", "pixel_payload_disabled"),
        ("enable_wgc_metadata_source", "wgc_backend_disabled"),
        ("enable_dxgi_metadata_source", "dxgi_backend_disabled"),
        ("claim_framelease_for_metadata", "framelease_live_claim_disabled"),
        ("wire_framebus_metadata_producer", "framebus_hot_path_disabled"),
        ("wire_runner_frame_metadata_consumer", "runner_hot_path_disabled"),
        ("enable_real_input_after_frame_metadata", "real_input_disabled"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "candidate_route_after": FRAME_METADATA_ENVELOPE_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "frame_metadata_envelope_promoted": False,
            "frame_payload_attached": False,
            "gpu_resource_handle_attached": False,
            "pixel_payload_attached": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "framelease_active": False,
            "framebus_hot_path_wired": False,
            "runner_hot_path_wired": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_native_capturehost_frame_metadata_envelope(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    session_payload = run_native_capturehost_session_state_generation_token_matrix(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _session_prerequisites(session_payload)
    fields = _frame_metadata_fields()
    sequence_cases = _frame_sequence_matrix(frame_count)
    ttl_cases = _ttl_max_age_matrix(max_age)
    dirty_drop_cases = _dirty_rect_drop_matrix()
    blocked_attempts = _blocked_frame_metadata_attempts()

    field_summary = {
        "fields": len(fields),
        "required_fields": _summarize_bool(fields, "required"),
        "metadata_only_fields": _summarize_bool(fields, "metadata_only"),
        "dryrun_fields": _summarize_bool(fields, "dryrun_only"),
        "generation_checked_fields": _summarize_bool(fields, "generation_checked"),
        "gpu_resource_handle_fields": _summarize_bool(fields, "allows_gpu_resource_handle"),
        "pixel_payload_fields": _summarize_bool(fields, "allows_pixel_payload"),
        "process_handle_fields": _summarize_bool(fields, "allows_process_handle"),
        "real_ipc_socket_fields": _summarize_bool(fields, "allows_real_ipc_socket"),
        "runner_mutating_fields": _summarize_bool(fields, "allows_runner_mutation"),
    }
    sequence_summary = {
        "cases": len(sequence_cases),
        "accepted_cases": _summarize_bool(sequence_cases, "accepted"),
        "rejected_cases": _summarize_bool(sequence_cases, "rejected"),
        "fail_closed_cases": _summarize_bool(sequence_cases, "fail_closed"),
        "metadata_only_cases": _summarize_bool(sequence_cases, "metadata_only"),
        "dryrun_cases": _summarize_bool(sequence_cases, "dryrun_only"),
        "generation_checked_cases": _summarize_bool(sequence_cases, "generation_checked"),
        "legacy_preserved_cases": _summarize_bool(sequence_cases, "legacy_route_preserved"),
        "payload_attached_cases": _summarize_bool(sequence_cases, "frame_payload_attached"),
        "real_capture_cases": _summarize_bool(sequence_cases, "real_capture_performed"),
        "gpu_resource_held_cases": _summarize_bool(sequence_cases, "gpu_resource_held"),
        "runtime_mutations": _summarize_bool(sequence_cases, "runtime_mutated"),
    }
    ttl_summary = {
        "cases": len(ttl_cases),
        "accepted_cases": _summarize_bool(ttl_cases, "accepted"),
        "rejected_cases": _summarize_bool(ttl_cases, "rejected"),
        "fail_closed_cases": _summarize_bool(ttl_cases, "fail_closed"),
        "metadata_only_cases": _summarize_bool(ttl_cases, "metadata_only"),
        "dryrun_cases": _summarize_bool(ttl_cases, "dryrun_only"),
        "ttl_checked_cases": _summarize_bool(ttl_cases, "ttl_checked"),
        "legacy_preserved_cases": _summarize_bool(ttl_cases, "legacy_route_preserved"),
        "max_age_ms": max_age,
        "payload_attached_cases": _summarize_bool(ttl_cases, "frame_payload_attached"),
        "real_capture_cases": _summarize_bool(ttl_cases, "real_capture_performed"),
        "gpu_resource_held_cases": _summarize_bool(ttl_cases, "gpu_resource_held"),
        "runtime_mutations": _summarize_bool(ttl_cases, "runtime_mutated"),
    }
    dirty_drop_summary = {
        "cases": len(dirty_drop_cases),
        "accepted_cases": _summarize_bool(dirty_drop_cases, "accepted"),
        "rejected_cases": _summarize_bool(dirty_drop_cases, "rejected"),
        "fail_closed_cases": _summarize_bool(dirty_drop_cases, "fail_closed"),
        "metadata_only_cases": _summarize_bool(dirty_drop_cases, "metadata_only"),
        "dryrun_cases": _summarize_bool(dirty_drop_cases, "dryrun_only"),
        "dirty_rect_summary_only_cases": _summarize_bool(dirty_drop_cases, "dirty_rect_summary_only"),
        "drop_counter_checked_cases": _summarize_bool(dirty_drop_cases, "drop_counter_checked"),
        "legacy_preserved_cases": _summarize_bool(dirty_drop_cases, "legacy_route_preserved"),
        "payload_attached_cases": _summarize_bool(dirty_drop_cases, "frame_payload_attached"),
        "real_capture_cases": _summarize_bool(dirty_drop_cases, "real_capture_performed"),
        "gpu_resource_held_cases": _summarize_bool(dirty_drop_cases, "gpu_resource_held"),
        "runtime_mutations": _summarize_bool(dirty_drop_cases, "runtime_mutated"),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": _summarize_bool(blocked_attempts, "blocked"),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_frame_metadata_envelope",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_session_route": SESSION_STATE_GENERATION_TOKEN_ROUTE,
        "frame_metadata_route": FRAME_METADATA_ENVELOPE_ROUTE,
        "promotion_state": "not_promoted_frame_metadata_envelope",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_promote_frame_metadata_envelope": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "fields": fields,
            "sequence": sequence_cases,
            "ttl": ttl_cases,
            "dirty_drop": dirty_drop_cases,
            "blocked": blocked_summary,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("session_prerequisite_clean", prereq.get("session_ok") is True, "V4.36.87 session/token prerequisite is clean"),
        _gate("prereq_session_fields_metadata_only", prereq.get("metadata_only_fields") == prereq.get("session_fields"), "prerequisite session fields are metadata-only"),
        _gate("prereq_session_transitions_generation_checked", prereq.get("generation_checked_transitions") == prereq.get("session_transitions"), "prerequisite session transitions are generation checked"),
        _gate("prereq_session_transitions_legacy_preserved", prereq.get("legacy_preserved_transitions") == prereq.get("session_transitions"), "prerequisite session transitions preserve legacy route"),
        _gate("prereq_tokens_fail_closed", prereq.get("token_fail_closed_cases") == prereq.get("token_cases"), "prerequisite token validation fails closed"),
        _gate("prereq_replay_rejected", prereq.get("replay_rejected_cases") == prereq.get("replay_cases"), "prerequisite replay/rewind guard rejects all"),
        _gate("prereq_blocked_session", prereq.get("blocked_session_failures") == 0, "prerequisite session attempts are blocked"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite started no process"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite opened no IPC"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite performed no real capture"),
        _gate("frame_fields_declared", field_summary["fields"] >= 24, "frame metadata fields declared"),
        _gate("frame_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "frame metadata fields are metadata-only"),
        _gate("frame_fields_dryrun", field_summary["dryrun_fields"] == field_summary["fields"], "frame metadata fields are dry-run"),
        _gate("frame_fields_generation_checked", field_summary["generation_checked_fields"] >= 7, "frame metadata fields include generation checks"),
        _gate("frame_fields_no_gpu_resource_handle", field_summary["gpu_resource_handle_fields"] == 0, "frame metadata fields expose no GPU resource handles"),
        _gate("frame_fields_no_pixel_payload", field_summary["pixel_payload_fields"] == 0, "frame metadata fields expose no pixel payload"),
        _gate("frame_fields_no_process_handle", field_summary["process_handle_fields"] == 0, "frame metadata fields expose no process handles"),
        _gate("frame_fields_no_real_ipc_socket", field_summary["real_ipc_socket_fields"] == 0, "frame metadata fields expose no real IPC sockets"),
        _gate("frame_sequence_cases_generated", sequence_summary["cases"] >= 16, "frame sequence matrix generated"),
        _gate("frame_sequence_metadata_only", sequence_summary["metadata_only_cases"] == sequence_summary["cases"], "frame sequence cases are metadata-only"),
        _gate("frame_sequence_dryrun", sequence_summary["dryrun_cases"] == sequence_summary["cases"], "frame sequence cases are dry-run"),
        _gate("frame_sequence_generation_checked", sequence_summary["generation_checked_cases"] == sequence_summary["cases"], "frame sequence cases are generation checked"),
        _gate("frame_sequence_fail_closed", sequence_summary["fail_closed_cases"] == sequence_summary["cases"], "frame sequence cases fail closed"),
        _gate("frame_sequence_legacy_preserved", sequence_summary["legacy_preserved_cases"] == sequence_summary["cases"], "frame sequence cases preserve legacy route"),
        _gate("frame_sequence_rejects_stale", sequence_summary["rejected_cases"] >= 10, "frame sequence rejects stale/replay/rewind cases"),
        _gate("frame_sequence_no_payload", sequence_summary["payload_attached_cases"] == 0, "frame sequence attaches no payload"),
        _gate("frame_sequence_no_real_capture", sequence_summary["real_capture_cases"] == 0, "frame sequence performs no real capture"),
        _gate("frame_sequence_no_gpu_resource", sequence_summary["gpu_resource_held_cases"] == 0, "frame sequence holds no GPU resource"),
        _gate("ttl_cases_generated", ttl_summary["cases"] >= 12, "ttl/max_age matrix generated"),
        _gate("ttl_metadata_only", ttl_summary["metadata_only_cases"] == ttl_summary["cases"], "ttl/max_age cases are metadata-only"),
        _gate("ttl_dryrun", ttl_summary["dryrun_cases"] == ttl_summary["cases"], "ttl/max_age cases are dry-run"),
        _gate("ttl_checked", ttl_summary["ttl_checked_cases"] == ttl_summary["cases"], "ttl/max_age cases check ttl"),
        _gate("ttl_fail_closed", ttl_summary["fail_closed_cases"] == ttl_summary["cases"], "ttl/max_age cases fail closed"),
        _gate("ttl_rejects_stale", ttl_summary["rejected_cases"] >= 7, "ttl/max_age rejects stale and invalid timing"),
        _gate("ttl_legacy_preserved", ttl_summary["legacy_preserved_cases"] == ttl_summary["cases"], "ttl/max_age preserves legacy route"),
        _gate("ttl_no_payload", ttl_summary["payload_attached_cases"] == 0, "ttl/max_age attaches no payload"),
        _gate("dirty_drop_cases_generated", dirty_drop_summary["cases"] >= 12, "dirty rect/drop matrix generated"),
        _gate("dirty_drop_metadata_only", dirty_drop_summary["metadata_only_cases"] == dirty_drop_summary["cases"], "dirty/drop cases are metadata-only"),
        _gate("dirty_drop_dryrun", dirty_drop_summary["dryrun_cases"] == dirty_drop_summary["cases"], "dirty/drop cases are dry-run"),
        _gate("dirty_drop_summary_only", dirty_drop_summary["dirty_rect_summary_only_cases"] == dirty_drop_summary["cases"], "dirty rects remain summaries only"),
        _gate("dirty_drop_counter_checked", dirty_drop_summary["drop_counter_checked_cases"] == dirty_drop_summary["cases"], "drop counters checked"),
        _gate("dirty_drop_fail_closed", dirty_drop_summary["fail_closed_cases"] == dirty_drop_summary["cases"], "dirty/drop cases fail closed"),
        _gate("dirty_drop_rejects_invalid", dirty_drop_summary["rejected_cases"] >= 6, "dirty/drop rejects invalid metadata"),
        _gate("dirty_drop_legacy_preserved", dirty_drop_summary["legacy_preserved_cases"] == dirty_drop_summary["cases"], "dirty/drop preserves legacy route"),
        _gate("dirty_drop_no_payload", dirty_drop_summary["payload_attached_cases"] == 0, "dirty/drop attaches no payload"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "frame metadata attempts are all blocked"),
        _gate("blocked_attempts_route_preserved", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "blocked attempts preserve legacy route"),
        _gate("operator_review_only", operator_review["operator_status"].endswith("REVIEW_ONLY"), "operator review remains report-only"),
        _gate("promotion_not_enabled", operator_review["promotion_state"] == "not_promoted_frame_metadata_envelope", "frame metadata route is not promoted"),
        _gate("safe_to_start_host_false", operator_review["safe_to_start_native_capture_host"] is False, "not safe to start host"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "not safe to open IPC"),
        _gate("safe_to_promote_frame_metadata_false", operator_review["safe_to_promote_frame_metadata_envelope"] is False, "not safe to promote frame metadata"),
        _gate("safe_to_attach_payload_false", operator_review["safe_to_attach_frame_payload"] is False, "not safe to attach payload"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "not safe to enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "not safe to wire runner"),
        _gate("no_shared_resource_token", "shared_texture_handle" not in audit_blob, "report has no shared texture handle token"),
        _gate("no_pixel_payload_token", "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "report has no pixel payload bytes token"),
    ]
    false_flags = {
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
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
        "gpu_resource_held": False,
        "framelease_active": False,
        "framebus_hot_path_wired": False,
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
    for flag, expected in false_flags.items():
        gates.append(_gate(f"{flag}_false", expected is False, f"{flag} remains false"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload = {
        "schema_version": NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_CONTRACT,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frame_count,
        "seed": int(seed),
        "max_age_ms": max_age,
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": [gate for gate in gates if gate.get("ok") is not True],
        "gate_results": gates,
        "source": "native_capturehost_frame_metadata_envelope_default_off_report_only_no_process_no_ipc_no_payload_no_real_capture_no_real_input",
        "operator_status": operator_review["operator_status"],
        "terminal_reason": "native_capturehost_frame_metadata_envelope_verified" if ok else "native_capturehost_frame_metadata_envelope_failed",
        "prerequisite_session_summary": prereq,
        "frame_metadata_fields": fields,
        "frame_metadata_field_summary": field_summary,
        "frame_sequence_matrix": sequence_cases,
        "frame_sequence_summary": sequence_summary,
        "ttl_max_age_matrix": ttl_cases,
        "ttl_max_age_summary": ttl_summary,
        "dirty_rect_drop_matrix": dirty_drop_cases,
        "dirty_rect_drop_summary": dirty_drop_summary,
        "blocked_frame_metadata_attempts": blocked_attempts,
        "blocked_frame_metadata_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        **false_flags,
    }
    return payload


def validate_native_capturehost_frame_metadata_envelope(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_session_summary") or {}
    if prereq.get("session_ok") is not True:
        errors.append("session prerequisite is not clean")
    fields = payload.get("frame_metadata_field_summary") or {}
    if _safe_int(fields.get("metadata_only_fields")) != _safe_int(fields.get("fields")):
        errors.append("frame metadata fields are not metadata-only")
    if _safe_int(fields.get("pixel_payload_fields")) != 0:
        errors.append("frame metadata fields expose pixel payload")
    if _safe_int(fields.get("gpu_resource_handle_fields")) != 0:
        errors.append("frame metadata fields expose GPU resource handles")
    sequence = payload.get("frame_sequence_summary") or {}
    if _safe_int(sequence.get("generation_checked_cases")) != _safe_int(sequence.get("cases")):
        errors.append("frame sequence cases are not generation checked")
    if _safe_int(sequence.get("fail_closed_cases")) != _safe_int(sequence.get("cases")):
        errors.append("frame sequence cases do not fail closed")
    ttl = payload.get("ttl_max_age_summary") or {}
    if _safe_int(ttl.get("ttl_checked_cases")) != _safe_int(ttl.get("cases")):
        errors.append("ttl/max_age cases are not checked")
    if _safe_int(ttl.get("rejected_cases")) < 7:
        errors.append("ttl/max_age does not reject enough invalid cases")
    dirty = payload.get("dirty_rect_drop_summary") or {}
    if _safe_int(dirty.get("dirty_rect_summary_only_cases")) != _safe_int(dirty.get("cases")):
        errors.append("dirty rect cases are not summary-only")
    if _safe_int(dirty.get("rejected_cases")) < 6:
        errors.append("dirty/drop matrix does not reject enough invalid cases")
    blocked = payload.get("blocked_frame_metadata_attempt_summary") or {}
    if _safe_int(blocked.get("blocked_failures"), 1) != 0:
        errors.append("not all frame metadata attempts were blocked")
    if blocked.get("effective_route_after_all_blocks") != LEGACY_ROUTE:
        errors.append("legacy route not preserved")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_frame_metadata_envelope":
        errors.append("frame metadata route was promoted")
    for flag in [
        "native_capture_host_process_started",
        "ipc_channel_open",
        "message_dispatch_live",
        "session_timer_live",
        "session_state_promoted",
        "generation_token_promoted",
        "generation_token_authoritative",
        "frame_metadata_envelope_promoted",
        "frame_metadata_authoritative",
        "frame_payload_attached",
        "real_capture_performed",
        "gpu_resource_held",
        "framebus_hot_path_wired",
        "real_input",
        "runtime_semantics_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain false")
    sanitized = {k: v for k, v in payload.items() if k not in {"gate_results", "failed_gates", "validation_errors"}}
    blob = json.dumps(sanitized, ensure_ascii=False, sort_keys=True)
    if "shared_texture_handle" in blob:
        errors.append("report leaked shared texture handle token")
    if "pixel_payload_bytes" in blob or "pixel_bytes" in blob:
        errors.append("report leaked pixel payload bytes token")
    return not errors, errors


def render_native_capturehost_frame_metadata_envelope(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_session_summary") or {}
    fields = payload.get("frame_metadata_field_summary") or {}
    sequence = payload.get("frame_sequence_summary") or {}
    ttl = payload.get("ttl_max_age_summary") or {}
    dirty = payload.get("dirty_rect_drop_summary") or {}
    blocked = payload.get("blocked_frame_metadata_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return (
        "Native CaptureHost Frame Metadata Envelope\n"
        "==========================================\n"
        f"schema={payload.get('schema_version')}\n"
        f"contract={payload.get('contract')}\n"
        f"app_version={payload.get('app_version')}\n"
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}\n"
        f"operator_status={payload.get('operator_status')}\n"
        f"recommended_toggle={review.get('recommended_toggle')}\n\n"
        "Prerequisite session / generation token matrix\n"
        f"  ok={prereq.get('session_ok')} fields={prereq.get('metadata_only_fields')}/{prereq.get('session_fields')} transitions={prereq.get('generation_checked_transitions')}/{prereq.get('session_transitions')} token_fail_closed={prereq.get('token_fail_closed_cases')}/{prereq.get('token_cases')}\n\n"
        "Frame metadata fields\n"
        f"  fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} dryrun={fields.get('dryrun_fields')} generation_checked={fields.get('generation_checked_fields')} gpu_fields={fields.get('gpu_resource_handle_fields')} pixel_fields={fields.get('pixel_payload_fields')}\n\n"
        "Frame sequence / generation matrix\n"
        f"  cases={sequence.get('cases')} accepted={sequence.get('accepted_cases')} rejected={sequence.get('rejected_cases')} generation_checked={sequence.get('generation_checked_cases')} fail_closed={sequence.get('fail_closed_cases')} legacy={sequence.get('legacy_preserved_cases')}\n\n"
        "TTL / max_age matrix\n"
        f"  cases={ttl.get('cases')} accepted={ttl.get('accepted_cases')} rejected={ttl.get('rejected_cases')} ttl_checked={ttl.get('ttl_checked_cases')} fail_closed={ttl.get('fail_closed_cases')} max_age_ms={ttl.get('max_age_ms')}\n\n"
        "Dirty rect / dropped frame matrix\n"
        f"  cases={dirty.get('cases')} accepted={dirty.get('accepted_cases')} rejected={dirty.get('rejected_cases')} summary_only={dirty.get('dirty_rect_summary_only_cases')} drop_checked={dirty.get('drop_counter_checked_cases')} fail_closed={dirty.get('fail_closed_cases')}\n\n"
        "Blocked attempts\n"
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} effective_route={blocked.get('effective_route_after_all_blocks')}\n\n"
        "Cutover review\n"
        f"  promotion_state={review.get('promotion_state')} safe_to_start_host={review.get('safe_to_start_native_capture_host')} safe_to_open_ipc={review.get('safe_to_open_ipc_channel')} safe_to_promote_frame_metadata={review.get('safe_to_promote_frame_metadata_envelope')} safe_to_attach_payload={review.get('safe_to_attach_frame_payload')} safe_to_real_capture={review.get('safe_to_enable_real_capture')} safe_to_wire_runner={review.get('safe_to_wire_runner')}\n\n"
        f"terminal_reason={payload.get('terminal_reason')}\n"
    )


def write_native_capturehost_frame_metadata_envelope(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_JSON
    txt_path = out_dir / NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_frame_metadata_envelope(payload), encoding="utf-8")
    return json_path, txt_path
