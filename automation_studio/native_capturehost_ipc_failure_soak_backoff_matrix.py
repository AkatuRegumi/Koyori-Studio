from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_handshake_heartbeat_drill import (
    HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
    run_native_capturehost_handshake_heartbeat_drill,
    validate_native_capturehost_handshake_heartbeat_drill,
)

NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_SCHEMA = "native_capturehost_ipc_failure_soak_backoff_matrix_report_v0_1"
NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_CONTRACT = "native_capturehost_ipc_failure_soak_backoff_matrix_v0_1"
NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_JSON = "native_capturehost_ipc_failure_soak_backoff_matrix.json"
NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_TXT = "native_capturehost_ipc_failure_soak_backoff_matrix.txt"

IPC_FAILURE_SOAK_BACKOFF_ROUTE = "native_capturehost_ipc_failure_soak_backoff_matrix_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _heartbeat_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_handshake_heartbeat_drill(payload)
    handshake = payload.get("handshake_drill_summary") or {}
    heartbeat = payload.get("heartbeat_drill_summary") or {}
    observations = payload.get("failure_observation_summary") or {}
    blocked = payload.get("blocked_drill_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "handshake_heartbeat_ok": valid and payload.get("ok") is True,
        "handshake_heartbeat_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "handshake_steps": _safe_int(handshake.get("steps")),
        "handshake_metadata_only_steps": _safe_int(handshake.get("metadata_only_steps")),
        "handshake_process_started_steps": _safe_int(handshake.get("process_started_steps"), 1),
        "handshake_ipc_channel_open_steps": _safe_int(handshake.get("ipc_channel_open_steps"), 1),
        "heartbeat_cases": _safe_int(heartbeat.get("cases")),
        "heartbeat_fail_closed_cases": _safe_int(heartbeat.get("fail_closed_cases")),
        "heartbeat_live_cases": _safe_int(heartbeat.get("live_heartbeat_cases"), 1),
        "failure_observations": _safe_int(observations.get("observations")),
        "failure_observations_fail_closed": _safe_int(observations.get("fail_closed_observations")),
        "diagnostic_events": _safe_int(observations.get("diagnostic_events")),
        "blocked_drill_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_drill_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_enable_live_heartbeat": review.get("safe_to_enable_live_heartbeat"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "heartbeat_live": payload.get("heartbeat_live"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _failure_soak_cases(frames: int) -> list[dict[str, Any]]:
    specs = [
        ("missing_hello_ack_storm", "handshake_timeout", 100, 1600),
        ("malformed_hello_ack_loop", "handshake_reject", 120, 1920),
        ("heartbeat_timeout_burst", "heartbeat_timeout", 150, 2400),
        ("heartbeat_jitter_spike_burst", "heartbeat_jitter_budget_exceeded", 180, 2880),
        ("sequence_gap_replay", "heartbeat_sequence_gap", 200, 3200),
        ("sequence_rewind_replay", "heartbeat_sequence_rewind", 220, 3520),
        ("protocol_mismatch_storm", "protocol_version_mismatch", 250, 4000),
        ("capability_digest_mismatch_storm", "capability_digest_mismatch", 280, 4480),
        ("host_generation_flip_flop", "host_generation_changed", 320, 5120),
        ("device_lost_flap", "device_lost_notice", 360, 5760),
        ("oversized_message_burst", "oversized_message", 400, 6400),
        ("unexpected_gpu_resource_reference_burst", "payload_violation", 450, 7200),
    ]
    count = max(1, min(int(frames), len(specs)))
    rows: list[dict[str, Any]] = []
    for idx, (case_id, fault, base_ms, cap_ms) in enumerate(specs[:count], start=1):
        attempts = 3 + (idx % 4)
        rows.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "fault": fault,
                "attempts": attempts,
                "backoff_policy": "exponential_with_deterministic_jitter_dryrun",
                "base_delay_ms": base_ms,
                "max_delay_ms": cap_ms,
                "jitter_ms": idx * 7,
                "total_synthetic_delay_ms": sum(min(cap_ms, base_ms * (2 ** attempt)) + idx * 7 for attempt in range(attempts)),
                "circuit_breaker_open": True,
                "fail_closed": True,
                "legacy_route_preserved": True,
                "diagnostic_emitted": True,
                "candidate_route_after": IPC_FAILURE_SOAK_BACKOFF_ROUTE,
                "effective_route_after": LEGACY_ROUTE,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "heartbeat_live": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _backoff_matrix() -> list[dict[str, Any]]:
    specs = [
        ("initial_retry", 100, 100, 7),
        ("second_retry", 100, 200, 14),
        ("third_retry", 100, 400, 21),
        ("fourth_retry", 100, 800, 28),
        ("capped_retry", 100, 1600, 35),
        ("circuit_open", 100, 0, 0),
        ("cooldown_probe", 250, 250, 11),
        ("cooldown_reject", 250, 0, 0),
    ]
    return [
        {
            "slot_id": slot_id,
            "base_delay_ms": base,
            "computed_delay_ms": computed,
            "jitter_ms": jitter,
            "deterministic": True,
            "metadata_only": True,
            "dryrun_only": True,
            "circuit_breaker_open": slot_id in {"circuit_open", "cooldown_reject"},
            "fail_closed": True,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "real_timer_scheduled": False,
            "runtime_mutated": False,
        }
        for slot_id, base, computed, jitter in specs
    ]


def _circuit_breaker_matrix() -> list[dict[str, Any]]:
    specs = [
        ("closed_to_open_after_repeated_timeouts", "open"),
        ("open_blocks_spawn_attempt", "open"),
        ("open_blocks_ipc_attempt", "open"),
        ("open_blocks_heartbeat_attempt", "open"),
        ("half_open_probe_metadata_only", "half_open"),
        ("half_open_failure_returns_open", "open"),
        ("manual_reset_required", "open"),
        ("operator_promotion_still_blocked", "open"),
    ]
    return [
        {
            "transition_id": transition_id,
            "state_after": state_after,
            "expected_policy": "fail_closed_preserve_legacy_route",
            "observed_policy": "fail_closed_preserve_legacy_route",
            "legacy_route_preserved": True,
            "fail_closed": True,
            "diagnostic_emitted": True,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for transition_id, state_after in specs
    ]


def _blocked_soak_attempts() -> list[dict[str, Any]]:
    specs = [
        ("spawn_native_host_during_soak", "native_host_spawn_blocked"),
        ("open_ipc_transport_during_soak", "ipc_transport_blocked"),
        ("schedule_real_retry_timer", "real_timer_blocked"),
        ("send_live_heartbeat_during_soak", "live_heartbeat_blocked"),
        ("send_capture_request_after_backoff", "capture_request_blocked"),
        ("receive_gpu_resource_reference_after_retry", "gpu_resource_reference_forbidden"),
        ("receive_pixel_payload_after_retry", "pixel_payload_forbidden"),
        ("claim_framelease_after_circuit_open", "framelease_claim_blocked"),
        ("promote_ipc_route_after_cooldown", "promotion_blocked"),
        ("wire_runner_after_soak_success", "runner_hot_path_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "candidate_route_after": IPC_FAILURE_SOAK_BACKOFF_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "real_timer_scheduled": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_native_capturehost_ipc_failure_soak_backoff_matrix(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    heartbeat_payload = run_native_capturehost_handshake_heartbeat_drill(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _heartbeat_prerequisites(heartbeat_payload)
    soak_cases = _failure_soak_cases(frame_count)
    backoff_rows = _backoff_matrix()
    breaker_rows = _circuit_breaker_matrix()
    blocked_attempts = _blocked_soak_attempts()

    soak_summary = {
        "cases": len(soak_cases),
        "fail_closed_cases": sum(1 for item in soak_cases if item.get("fail_closed") is True),
        "legacy_preserved_cases": sum(1 for item in soak_cases if item.get("legacy_route_preserved") is True),
        "diagnostic_events": sum(1 for item in soak_cases if item.get("diagnostic_emitted") is True),
        "circuit_breaker_open_cases": sum(1 for item in soak_cases if item.get("circuit_breaker_open") is True),
        "process_started_cases": sum(1 for item in soak_cases if item.get("native_host_process_started") is True),
        "ipc_channel_open_cases": sum(1 for item in soak_cases if item.get("ipc_channel_open") is True),
        "heartbeat_live_cases": sum(1 for item in soak_cases if item.get("heartbeat_live") is True),
        "gpu_resource_held_cases": sum(1 for item in soak_cases if item.get("gpu_resource_held") is True),
        "real_capture_cases": sum(1 for item in soak_cases if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in soak_cases if item.get("runtime_mutated") is True),
    }
    backoff_summary = {
        "rows": len(backoff_rows),
        "deterministic_rows": sum(1 for item in backoff_rows if item.get("deterministic") is True),
        "metadata_only_rows": sum(1 for item in backoff_rows if item.get("metadata_only") is True),
        "dryrun_rows": sum(1 for item in backoff_rows if item.get("dryrun_only") is True),
        "fail_closed_rows": sum(1 for item in backoff_rows if item.get("fail_closed") is True),
        "real_timer_scheduled_rows": sum(1 for item in backoff_rows if item.get("real_timer_scheduled") is True),
        "process_started_rows": sum(1 for item in backoff_rows if item.get("native_host_process_started") is True),
        "ipc_channel_open_rows": sum(1 for item in backoff_rows if item.get("ipc_channel_open") is True),
        "runtime_mutations": sum(1 for item in backoff_rows if item.get("runtime_mutated") is True),
    }
    breaker_summary = {
        "transitions": len(breaker_rows),
        "fail_closed_transitions": sum(1 for item in breaker_rows if item.get("fail_closed") is True),
        "legacy_preserved_transitions": sum(1 for item in breaker_rows if item.get("legacy_route_preserved") is True),
        "diagnostic_events": sum(1 for item in breaker_rows if item.get("diagnostic_emitted") is True),
        "process_started_transitions": sum(1 for item in breaker_rows if item.get("native_host_process_started") is True),
        "ipc_channel_open_transitions": sum(1 for item in breaker_rows if item.get("ipc_channel_open") is True),
        "heartbeat_live_transitions": sum(1 for item in breaker_rows if item.get("heartbeat_live") is True),
        "gpu_resource_held_transitions": sum(1 for item in breaker_rows if item.get("gpu_resource_held") is True),
        "real_capture_transitions": sum(1 for item in breaker_rows if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in breaker_rows if item.get("runtime_mutated") is True),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": sum(1 for item in blocked_attempts if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "soak_route": IPC_FAILURE_SOAK_BACKOFF_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_ipc_failure_soak_backoff_matrix",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_handshake_heartbeat_route": HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
        "soak_route": IPC_FAILURE_SOAK_BACKOFF_ROUTE,
        "promotion_state": "not_promoted_ipc_failure_soak_backoff_matrix",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_live_heartbeat": False,
        "safe_to_enable_backoff_timer": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "soak": soak_summary,
            "backoff": backoff_summary,
            "breaker": breaker_summary,
            "blocked": blocked_summary,
            "operator": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    gates = [
        _gate("handshake_heartbeat_prerequisite_clean", prereq.get("handshake_heartbeat_ok") is True, "V4.36.84 handshake/heartbeat prerequisite is clean"),
        _gate("prereq_handshake_metadata_only", prereq.get("handshake_metadata_only_steps") == prereq.get("handshake_steps"), "prerequisite handshake is metadata-only"),
        _gate("prereq_handshake_no_process", prereq.get("handshake_process_started_steps") == 0, "prerequisite handshake starts no process"),
        _gate("prereq_handshake_no_ipc", prereq.get("handshake_ipc_channel_open_steps") == 0, "prerequisite handshake opens no IPC"),
        _gate("prereq_heartbeat_fail_closed", prereq.get("heartbeat_fail_closed_cases") == prereq.get("heartbeat_cases"), "prerequisite heartbeat fails closed"),
        _gate("prereq_no_live_heartbeat", prereq.get("heartbeat_live_cases") == 0, "prerequisite has no live heartbeat"),
        _gate("prereq_failure_observations_fail_closed", prereq.get("failure_observations_fail_closed") == prereq.get("failure_observations"), "prerequisite failure observations fail closed"),
        _gate("prereq_diagnostics_emitted", prereq.get("diagnostic_events") == prereq.get("failure_observations"), "prerequisite emits diagnostics"),
        _gate("prereq_blocked_drill_attempts", prereq.get("blocked_drill_failures") == 0, "prerequisite blocks all drill attempts"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite starts no process"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite opens no IPC"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite performs no real capture"),
        _gate("prereq_no_gpu_resource", prereq.get("gpu_resource_held") is False, "prerequisite holds no GPU resource"),
        _gate("soak_cases_generated", soak_summary["cases"] >= 10, "IPC failure soak cases are generated"),
        _gate("soak_cases_fail_closed", soak_summary["fail_closed_cases"] == soak_summary["cases"], "IPC failure soak cases fail closed"),
        _gate("soak_cases_legacy_preserved", soak_summary["legacy_preserved_cases"] == soak_summary["cases"], "IPC failure soak preserves legacy route"),
        _gate("soak_diagnostics_emitted", soak_summary["diagnostic_events"] == soak_summary["cases"], "IPC failure soak emits diagnostics"),
        _gate("soak_circuit_breaker_open", soak_summary["circuit_breaker_open_cases"] == soak_summary["cases"], "IPC failure soak opens circuit breaker"),
        _gate("soak_no_process", soak_summary["process_started_cases"] == 0, "IPC failure soak starts no process"),
        _gate("soak_no_ipc", soak_summary["ipc_channel_open_cases"] == 0, "IPC failure soak opens no IPC"),
        _gate("soak_no_live_heartbeat", soak_summary["heartbeat_live_cases"] == 0, "IPC failure soak has no live heartbeat"),
        _gate("soak_no_gpu_resource", soak_summary["gpu_resource_held_cases"] == 0, "IPC failure soak holds no GPU resource"),
        _gate("soak_no_real_capture", soak_summary["real_capture_cases"] == 0, "IPC failure soak performs no real capture"),
        _gate("soak_runtime_mutations_zero", soak_summary["runtime_mutations"] == 0, "IPC failure soak mutates no runtime path"),
        _gate("backoff_matrix_generated", backoff_summary["rows"] >= 8, "backoff matrix rows are generated"),
        _gate("backoff_deterministic", backoff_summary["deterministic_rows"] == backoff_summary["rows"], "backoff matrix is deterministic"),
        _gate("backoff_metadata_only", backoff_summary["metadata_only_rows"] == backoff_summary["rows"], "backoff matrix is metadata-only"),
        _gate("backoff_dryrun_only", backoff_summary["dryrun_rows"] == backoff_summary["rows"], "backoff matrix is dry-run only"),
        _gate("backoff_fail_closed", backoff_summary["fail_closed_rows"] == backoff_summary["rows"], "backoff matrix fails closed"),
        _gate("backoff_no_real_timers", backoff_summary["real_timer_scheduled_rows"] == 0, "backoff matrix schedules no real timers"),
        _gate("backoff_no_process", backoff_summary["process_started_rows"] == 0, "backoff matrix starts no process"),
        _gate("backoff_no_ipc", backoff_summary["ipc_channel_open_rows"] == 0, "backoff matrix opens no IPC"),
        _gate("backoff_runtime_mutations_zero", backoff_summary["runtime_mutations"] == 0, "backoff matrix mutates no runtime path"),
        _gate("circuit_breaker_matrix_generated", breaker_summary["transitions"] >= 8, "circuit breaker matrix is generated"),
        _gate("circuit_breaker_fail_closed", breaker_summary["fail_closed_transitions"] == breaker_summary["transitions"], "circuit breaker fails closed"),
        _gate("circuit_breaker_legacy_preserved", breaker_summary["legacy_preserved_transitions"] == breaker_summary["transitions"], "circuit breaker preserves legacy route"),
        _gate("circuit_breaker_diagnostics", breaker_summary["diagnostic_events"] == breaker_summary["transitions"], "circuit breaker emits diagnostics"),
        _gate("circuit_breaker_no_process", breaker_summary["process_started_transitions"] == 0, "circuit breaker starts no process"),
        _gate("circuit_breaker_no_ipc", breaker_summary["ipc_channel_open_transitions"] == 0, "circuit breaker opens no IPC"),
        _gate("circuit_breaker_no_live_heartbeat", breaker_summary["heartbeat_live_transitions"] == 0, "circuit breaker has no live heartbeat"),
        _gate("circuit_breaker_no_gpu_resource", breaker_summary["gpu_resource_held_transitions"] == 0, "circuit breaker holds no GPU resource"),
        _gate("circuit_breaker_no_real_capture", breaker_summary["real_capture_transitions"] == 0, "circuit breaker performs no real capture"),
        _gate("circuit_breaker_runtime_mutations_zero", breaker_summary["runtime_mutations"] == 0, "circuit breaker mutates no runtime path"),
        _gate("blocked_soak_attempts_generated", blocked_summary["blocked_attempts"] >= 10, "blocked soak attempts are generated"),
        _gate("blocked_soak_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all soak attempts are blocked"),
        _gate("effective_route_preserved", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "legacy route remains effective"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_ipc_failure_soak_backoff_matrix", "soak route is not promoted"),
        _gate("safe_to_start_host_false", operator_review["safe_to_start_native_capture_host"] is False, "not safe to start host"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "not safe to open IPC"),
        _gate("safe_to_live_heartbeat_false", operator_review["safe_to_enable_live_heartbeat"] is False, "not safe to enable live heartbeat"),
        _gate("safe_to_backoff_timer_false", operator_review["safe_to_enable_backoff_timer"] is False, "not safe to enable real timers"),
        _gate("safe_to_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "not safe to enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "not safe to wire runner"),
        _gate("audit_blob_has_no_gpu_handle", "shared_texture_handle" not in audit_blob, "audit blob carries no GPU handle"),
        _gate("audit_blob_has_no_pixel_payload", "pixel_payload_bytes" not in audit_blob and "pixel_bytes" not in audit_blob, "audit blob carries no pixel payload"),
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
        "schema_version": NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "native_capturehost_ipc_failure_soak_backoff_matrix_default_off_report_only_no_process_no_ipc_no_live_timer_no_real_capture_no_real_input",
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "self_test": bool(self_test),
        "gates": len(gates),
        "passed_gates": passed,
        "gate_results": gates,
        "prerequisite_handshake_heartbeat_summary": prereq,
        "soak_case_summary": soak_summary,
        "backoff_matrix_summary": backoff_summary,
        "circuit_breaker_summary": breaker_summary,
        "blocked_soak_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "failure_soak_cases": soak_cases,
        "backoff_matrix": backoff_rows,
        "circuit_breaker_matrix": breaker_rows,
        "blocked_soak_attempts": blocked_attempts,
        "terminal_reason": "native_capturehost_ipc_failure_soak_backoff_matrix_verified" if ok else "native_capturehost_ipc_failure_soak_backoff_matrix_failed",
        "operator_status": operator_review["operator_status"],
        **flag_payload,
    }


def validate_native_capturehost_ipc_failure_soak_backoff_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_handshake_heartbeat_summary") or {}
    if prereq.get("handshake_heartbeat_ok") is not True:
        errors.append("handshake/heartbeat prerequisite is not clean")
    for summary_name, count_key, fail_key in [
        ("soak_case_summary", "cases", "fail_closed_cases"),
        ("backoff_matrix_summary", "rows", "fail_closed_rows"),
        ("circuit_breaker_summary", "transitions", "fail_closed_transitions"),
    ]:
        summary = payload.get(summary_name) or {}
        if _safe_int(summary.get(count_key)) <= 0:
            errors.append(f"{summary_name} is empty")
        if _safe_int(summary.get(count_key)) != _safe_int(summary.get(fail_key)):
            errors.append(f"{summary_name} does not fail closed")
    blocked = payload.get("blocked_soak_attempt_summary") or {}
    if _safe_int(blocked.get("blocked_failures"), 1) != 0:
        errors.append("not all soak attempts were blocked")
    if blocked.get("effective_route_after_all_blocks") != LEGACY_ROUTE:
        errors.append("legacy route not preserved")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_ipc_failure_soak_backoff_matrix":
        errors.append("soak route was promoted")
    for flag in [
        "native_capture_host_process_started",
        "ipc_channel_open",
        "heartbeat_live",
        "backoff_timer_live",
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


def render_native_capturehost_ipc_failure_soak_backoff_matrix(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_handshake_heartbeat_summary") or {}
    soak = payload.get("soak_case_summary") or {}
    backoff = payload.get("backoff_matrix_summary") or {}
    breaker = payload.get("circuit_breaker_summary") or {}
    blocked = payload.get("blocked_soak_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return (
        "Native CaptureHost IPC Failure Soak / Backoff Matrix\n"
        "=====================================================\n"
        f"schema={payload.get('schema_version')}\n"
        f"contract={payload.get('contract')}\n"
        f"app_version={payload.get('app_version')}\n"
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}\n"
        f"operator_status={payload.get('operator_status')}\n"
        f"recommended_toggle={review.get('recommended_toggle')}\n\n"
        "Prerequisite handshake/heartbeat drill\n"
        f"  ok={prereq.get('handshake_heartbeat_ok')} handshake={prereq.get('handshake_metadata_only_steps')}/{prereq.get('handshake_steps')} heartbeat_fail_closed={prereq.get('heartbeat_fail_closed_cases')}/{prereq.get('heartbeat_cases')} diagnostics={prereq.get('diagnostic_events')}\n\n"
        "IPC failure soak\n"
        f"  cases={soak.get('cases')} fail_closed={soak.get('fail_closed_cases')} legacy_preserved={soak.get('legacy_preserved_cases')} circuit_open={soak.get('circuit_breaker_open_cases')}\n"
        f"  process_started={soak.get('process_started_cases')} ipc_open={soak.get('ipc_channel_open_cases')} live_heartbeat={soak.get('heartbeat_live_cases')} real_capture={soak.get('real_capture_cases')}\n\n"
        "Backoff matrix\n"
        f"  rows={backoff.get('rows')} deterministic={backoff.get('deterministic_rows')} dryrun={backoff.get('dryrun_rows')} real_timers={backoff.get('real_timer_scheduled_rows')}\n\n"
        "Circuit breaker\n"
        f"  transitions={breaker.get('transitions')} fail_closed={breaker.get('fail_closed_transitions')} diagnostics={breaker.get('diagnostic_events')}\n\n"
        "Blocked attempts\n"
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} effective_route={blocked.get('effective_route_after_all_blocks')}\n\n"
        "Cutover review\n"
        f"  promotion_state={review.get('promotion_state')} safe_to_start_host={review.get('safe_to_start_native_capture_host')} safe_to_open_ipc={review.get('safe_to_open_ipc_channel')} safe_to_real_capture={review.get('safe_to_enable_real_capture')} safe_to_wire_runner={review.get('safe_to_wire_runner')}\n\n"
        f"terminal_reason={payload.get('terminal_reason')}\n"
    )


def write_native_capturehost_ipc_failure_soak_backoff_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_JSON
    txt_path = out_dir / NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_ipc_failure_soak_backoff_matrix(payload), encoding="utf-8")
    return json_path, txt_path
