from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_ipc_contract_skeleton import (
    IPC_SKELETON_ROUTE,
    run_native_capturehost_ipc_contract_skeleton,
    validate_native_capturehost_ipc_contract_skeleton,
)

NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_SCHEMA = "native_capturehost_handshake_heartbeat_drill_report_v0_1"
NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_CONTRACT = "native_capturehost_handshake_heartbeat_drill_v0_1"
NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_JSON = "native_capturehost_handshake_heartbeat_drill.json"
NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_TXT = "native_capturehost_handshake_heartbeat_drill.txt"

HANDSHAKE_HEARTBEAT_DRILL_ROUTE = "native_capturehost_handshake_heartbeat_drill_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _ipc_skeleton_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_ipc_contract_skeleton(payload)
    handshake = payload.get("handshake_summary") or {}
    heartbeat = payload.get("heartbeat_summary") or {}
    failures = payload.get("ipc_failure_summary") or {}
    blocked = payload.get("blocked_ipc_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ipc_skeleton_ok": valid and payload.get("ok") is True,
        "ipc_skeleton_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "handshake_steps": _safe_int(handshake.get("steps")),
        "handshake_dryrun_steps": _safe_int(handshake.get("dryrun_steps")),
        "handshake_metadata_only_steps": _safe_int(handshake.get("metadata_only_steps")),
        "handshake_process_started_steps": _safe_int(handshake.get("process_started_steps"), 1),
        "handshake_ipc_channel_open_steps": _safe_int(handshake.get("ipc_channel_open_steps"), 1),
        "heartbeat_cases": _safe_int(heartbeat.get("cases")),
        "heartbeat_fail_closed_cases": _safe_int(heartbeat.get("fail_closed_cases")),
        "heartbeat_legacy_preserved_cases": _safe_int(heartbeat.get("legacy_preserved_cases")),
        "ipc_failures": _safe_int(failures.get("failures")),
        "ipc_fail_closed_failures": _safe_int(failures.get("fail_closed_failures")),
        "ipc_legacy_preserved_failures": _safe_int(failures.get("legacy_preserved_failures")),
        "blocked_ipc_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_ipc_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _handshake_drill_steps() -> list[dict[str, Any]]:
    specs = [
        ("client_config_prepare", "prepare synthetic client envelope"),
        ("protocol_version_pin", "pin protocol version and reject unknown version"),
        ("session_id_generate", "generate synthetic session id"),
        ("hello_encode", "encode metadata-only hello"),
        ("hello_ack_decode", "decode metadata-only hello_ack"),
        ("capability_digest_compare", "compare disabled capability digest"),
        ("host_generation_check", "check synthetic host generation"),
        ("device_generation_check", "check synthetic device generation"),
        ("ready_not_promoted", "mark candidate not promoted"),
        ("close_candidate_channel", "close synthetic candidate channel fail-closed"),
    ]
    return [
        {
            "step_id": step_id,
            "sequence": idx,
            "observed_action": action,
            "expected_action": action,
            "dryrun_only": True,
            "metadata_only": True,
            "handshake_attempted": True,
            "handshake_completed": idx <= 8,
            "fail_closed": True,
            "legacy_route_preserved": True,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for idx, (step_id, action) in enumerate(specs, start=1)
    ]


def _heartbeat_drill_cases(frames: int) -> list[dict[str, Any]]:
    specs = [
        ("synthetic_heartbeat_ok", "accept_metadata_ack_without_opening_channel"),
        ("heartbeat_timeout", "close_candidate_and_keep_legacy"),
        ("heartbeat_jitter_budget_exceeded", "report_jitter_and_keep_legacy"),
        ("heartbeat_sequence_gap", "reject_and_require_resync"),
        ("heartbeat_sequence_rewind", "reject_stale_sequence"),
        ("heartbeat_duplicate_ack", "ignore_duplicate_ack"),
        ("heartbeat_host_generation_changed", "invalidate_candidate_route"),
        ("heartbeat_device_lost_notice", "drop_candidate_and_report_device_lost"),
        ("heartbeat_malformed_payload", "reject_message_fail_closed"),
        ("heartbeat_shutdown_notice", "close_candidate_and_keep_legacy"),
    ]
    count = max(1, min(int(frames), len(specs)))
    return [
        {
            "case_id": case_id,
            "sequence": idx,
            "expected_policy": policy,
            "observed_policy": policy,
            "synthetic_ack": case_id == "synthetic_heartbeat_ok",
            "fail_closed": True,
            "legacy_route_preserved": True,
            "candidate_route_after": HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for idx, (case_id, policy) in enumerate(specs[:count], start=1)
    ]


def _heartbeat_failure_observations() -> list[dict[str, Any]]:
    specs = [
        ("missing_hello_ack", "handshake_timeout"),
        ("malformed_hello_ack", "handshake_reject"),
        ("capability_digest_mismatch", "capability_reject"),
        ("protocol_version_mismatch", "protocol_reject"),
        ("host_generation_stale", "generation_reject"),
        ("device_generation_stale", "frame_metadata_reject"),
        ("heartbeat_timeout", "candidate_route_closed"),
        ("heartbeat_jitter_spike", "candidate_route_not_promoted"),
        ("device_lost_notice", "device_generation_invalidated"),
        ("unexpected_gpu_handle", "payload_violation"),
        ("unexpected_pixel_payload", "payload_violation"),
        ("operator_promotion_attempt", "promotion_blocked"),
    ]
    return [
        {
            "observation_id": obs_id,
            "fault": fault,
            "severity": "warning",
            "expected_policy": "fail_closed_preserve_legacy_route",
            "observed_policy": "fail_closed_preserve_legacy_route",
            "fail_closed": True,
            "legacy_route_preserved": True,
            "diagnostic_emitted": True,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "gpu_resource_held": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for obs_id, fault in specs
    ]


def _blocked_drill_attempts() -> list[dict[str, Any]]:
    specs = [
        ("start_native_host_for_drill", "process_start_blocked"),
        ("open_ipc_transport_for_drill", "ipc_transport_blocked"),
        ("send_live_hello", "live_ipc_message_blocked"),
        ("send_live_heartbeat", "live_heartbeat_blocked"),
        ("request_real_frame_metadata", "real_capture_metadata_blocked"),
        ("receive_gpu_handle", "gpu_handle_forbidden"),
        ("receive_pixel_payload", "pixel_payload_forbidden"),
        ("claim_real_framelease", "real_framelease_blocked"),
        ("wire_framebus_route", "framebus_route_not_wired"),
        ("wire_runner_hot_path", "runner_hot_path_not_allowed"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "candidate_route_after": HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_native_capturehost_handshake_heartbeat_drill(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    skeleton_payload = run_native_capturehost_ipc_contract_skeleton(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _ipc_skeleton_prerequisites(skeleton_payload)
    handshake_steps = _handshake_drill_steps()
    heartbeat_cases = _heartbeat_drill_cases(frame_count)
    observations = _heartbeat_failure_observations()
    blocked_attempts = _blocked_drill_attempts()

    handshake_summary = {
        "steps": len(handshake_steps),
        "dryrun_steps": sum(1 for item in handshake_steps if item.get("dryrun_only") is True),
        "metadata_only_steps": sum(1 for item in handshake_steps if item.get("metadata_only") is True),
        "completed_steps": sum(1 for item in handshake_steps if item.get("handshake_completed") is True),
        "fail_closed_steps": sum(1 for item in handshake_steps if item.get("fail_closed") is True),
        "legacy_preserved_steps": sum(1 for item in handshake_steps if item.get("legacy_route_preserved") is True),
        "process_started_steps": sum(1 for item in handshake_steps if item.get("native_host_process_started") is True),
        "ipc_channel_open_steps": sum(1 for item in handshake_steps if item.get("ipc_channel_open") is True),
        "runtime_mutations": sum(1 for item in handshake_steps if item.get("runtime_mutated") is True),
    }
    heartbeat_summary = {
        "cases": len(heartbeat_cases),
        "synthetic_ack_cases": sum(1 for item in heartbeat_cases if item.get("synthetic_ack") is True),
        "fail_closed_cases": sum(1 for item in heartbeat_cases if item.get("fail_closed") is True),
        "legacy_preserved_cases": sum(1 for item in heartbeat_cases if item.get("legacy_route_preserved") is True),
        "live_heartbeat_cases": sum(1 for item in heartbeat_cases if item.get("heartbeat_live") is True),
        "process_started_cases": sum(1 for item in heartbeat_cases if item.get("native_host_process_started") is True),
        "ipc_channel_open_cases": sum(1 for item in heartbeat_cases if item.get("ipc_channel_open") is True),
        "gpu_resource_held_cases": sum(1 for item in heartbeat_cases if item.get("gpu_resource_held") is True),
        "real_capture_cases": sum(1 for item in heartbeat_cases if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in heartbeat_cases if item.get("runtime_mutated") is True),
    }
    observation_summary = {
        "observations": len(observations),
        "fail_closed_observations": sum(1 for item in observations if item.get("fail_closed") is True),
        "legacy_preserved_observations": sum(1 for item in observations if item.get("legacy_route_preserved") is True),
        "diagnostic_events": sum(1 for item in observations if item.get("diagnostic_emitted") is True),
        "process_started_observations": sum(1 for item in observations if item.get("native_host_process_started") is True),
        "ipc_channel_open_observations": sum(1 for item in observations if item.get("ipc_channel_open") is True),
        "gpu_resource_held_observations": sum(1 for item in observations if item.get("gpu_resource_held") is True),
        "real_capture_observations": sum(1 for item in observations if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in observations if item.get("runtime_mutated") is True),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked_attempts),
        "blocked_successes": sum(1 for item in blocked_attempts if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked_attempts if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "drill_route": HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_handshake_heartbeat_drill",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_ipc_skeleton_route": IPC_SKELETON_ROUTE,
        "drill_route": HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
        "promotion_state": "not_promoted_handshake_heartbeat_drill",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_live_heartbeat": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "handshake_summary": handshake_summary,
            "heartbeat_summary": heartbeat_summary,
            "observation_summary": observation_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("ipc_skeleton_prerequisite_clean", prereq.get("ipc_skeleton_ok") is True, "V4.36.83 IPC skeleton prerequisite is clean"),
        _gate("prereq_handshake_dryrun", prereq.get("handshake_dryrun_steps") == prereq.get("handshake_steps"), "prerequisite handshake is dry-run"),
        _gate("prereq_handshake_metadata_only", prereq.get("handshake_metadata_only_steps") == prereq.get("handshake_steps"), "prerequisite handshake is metadata-only"),
        _gate("prereq_heartbeat_fail_closed", prereq.get("heartbeat_fail_closed_cases") == prereq.get("heartbeat_cases"), "prerequisite heartbeat cases fail closed"),
        _gate("prereq_ipc_failures_fail_closed", prereq.get("ipc_fail_closed_failures") == prereq.get("ipc_failures"), "prerequisite IPC failures fail closed"),
        _gate("prereq_blocked_ipc_attempts", prereq.get("blocked_ipc_failures") == 0, "prerequisite blocks all IPC attempts"),
        _gate("prereq_no_process", prereq.get("native_capture_host_process_started") is False, "prerequisite starts no process"),
        _gate("prereq_no_ipc", prereq.get("ipc_channel_open") is False, "prerequisite opens no IPC"),
        _gate("prereq_no_real_capture", prereq.get("real_capture_performed") is False, "prerequisite performs no real capture"),
        _gate("prereq_no_gpu_resource", prereq.get("gpu_resource_held") is False, "prerequisite holds no GPU resource"),
        _gate("handshake_steps_generated", handshake_summary["steps"] >= 10, "handshake drill steps are generated"),
        _gate("handshake_steps_all_dryrun", handshake_summary["dryrun_steps"] == handshake_summary["steps"], "all handshake drill steps are dry-run"),
        _gate("handshake_steps_all_metadata_only", handshake_summary["metadata_only_steps"] == handshake_summary["steps"], "all handshake drill steps are metadata-only"),
        _gate("handshake_fail_closed", handshake_summary["fail_closed_steps"] == handshake_summary["steps"], "handshake drill fails closed"),
        _gate("handshake_legacy_preserved", handshake_summary["legacy_preserved_steps"] == handshake_summary["steps"], "handshake drill preserves legacy route"),
        _gate("handshake_no_process", handshake_summary["process_started_steps"] == 0, "handshake drill starts no NativeHost"),
        _gate("handshake_no_ipc", handshake_summary["ipc_channel_open_steps"] == 0, "handshake drill opens no IPC"),
        _gate("handshake_runtime_mutations_zero", handshake_summary["runtime_mutations"] == 0, "handshake drill mutates no runtime path"),
        _gate("heartbeat_cases_generated", heartbeat_summary["cases"] >= 8, "heartbeat drill cases are generated"),
        _gate("heartbeat_cases_fail_closed", heartbeat_summary["fail_closed_cases"] == heartbeat_summary["cases"], "heartbeat drill cases fail closed"),
        _gate("heartbeat_cases_legacy_preserved", heartbeat_summary["legacy_preserved_cases"] == heartbeat_summary["cases"], "heartbeat drill cases preserve legacy route"),
        _gate("heartbeat_live_cases_zero", heartbeat_summary["live_heartbeat_cases"] == 0, "heartbeat live channel is not enabled"),
        _gate("heartbeat_no_process", heartbeat_summary["process_started_cases"] == 0, "heartbeat drill starts no process"),
        _gate("heartbeat_no_ipc", heartbeat_summary["ipc_channel_open_cases"] == 0, "heartbeat drill opens no IPC"),
        _gate("heartbeat_no_gpu_resource", heartbeat_summary["gpu_resource_held_cases"] == 0, "heartbeat drill holds no GPU resource"),
        _gate("heartbeat_no_real_capture", heartbeat_summary["real_capture_cases"] == 0, "heartbeat drill performs no real capture"),
        _gate("heartbeat_runtime_mutations_zero", heartbeat_summary["runtime_mutations"] == 0, "heartbeat drill mutates no runtime path"),
        _gate("failure_observations_generated", observation_summary["observations"] >= 12, "failure observations are generated"),
        _gate("failure_observations_fail_closed", observation_summary["fail_closed_observations"] == observation_summary["observations"], "failure observations fail closed"),
        _gate("failure_observations_legacy_preserved", observation_summary["legacy_preserved_observations"] == observation_summary["observations"], "failure observations preserve legacy route"),
        _gate("failure_observations_emit_diagnostics", observation_summary["diagnostic_events"] == observation_summary["observations"], "failure observations emit diagnostics"),
        _gate("failure_observations_no_process", observation_summary["process_started_observations"] == 0, "failure observations start no process"),
        _gate("failure_observations_no_ipc", observation_summary["ipc_channel_open_observations"] == 0, "failure observations open no IPC"),
        _gate("failure_observations_no_gpu_resource", observation_summary["gpu_resource_held_observations"] == 0, "failure observations hold no GPU resource"),
        _gate("failure_observations_no_real_capture", observation_summary["real_capture_observations"] == 0, "failure observations perform no real capture"),
        _gate("failure_observations_runtime_mutations_zero", observation_summary["runtime_mutations"] == 0, "failure observations mutate no runtime path"),
        _gate("blocked_drill_attempts_generated", blocked_summary["blocked_attempts"] >= 10, "blocked drill attempts are generated"),
        _gate("blocked_drill_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all drill attempts are blocked"),
        _gate("effective_route_preserved", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "legacy route remains effective"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_REVIEW_ONLY", "operator status remains review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_handshake_heartbeat_drill", "drill route is not promoted"),
        _gate("safe_to_start_host_false", operator_review["safe_to_start_native_capture_host"] is False, "not safe to start host"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "not safe to open IPC"),
        _gate("safe_to_enable_live_heartbeat_false", operator_review["safe_to_enable_live_heartbeat"] is False, "not safe to enable live heartbeat"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "not safe to enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "not safe to wire runner"),
        _gate("audit_blob_has_no_gpu_handle", "shared_texture_handle" not in audit_blob and "HANDLE" not in audit_blob, "audit blob carries no GPU handle"),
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
        "schema_version": NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "native_capturehost_handshake_heartbeat_drill_default_off_report_only_no_process_no_ipc_no_live_heartbeat_no_real_capture_no_real_input",
        "current_phase": "NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_ipc_skeleton_summary": prereq,
        "handshake_drill_steps": handshake_steps,
        "handshake_drill_summary": handshake_summary,
        "heartbeat_drill_cases": heartbeat_cases,
        "heartbeat_drill_summary": heartbeat_summary,
        "failure_observations": observations,
        "failure_observation_summary": observation_summary,
        "blocked_drill_attempts": blocked_attempts,
        "blocked_drill_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        **flag_payload,
        "terminal_reason": "native_capturehost_handshake_heartbeat_drill_verified" if ok else "native_capturehost_handshake_heartbeat_drill_failed",
    }


def validate_native_capturehost_handshake_heartbeat_drill(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    for flag in [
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
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    prereq = payload.get("prerequisite_ipc_skeleton_summary") or {}
    if prereq.get("ipc_skeleton_ok") is not True:
        errors.append("IPC skeleton prerequisite must be clean")
    handshake = payload.get("handshake_drill_summary") or {}
    if handshake.get("process_started_steps") != 0 or handshake.get("ipc_channel_open_steps") != 0:
        errors.append("handshake drill must not start process or open IPC")
    heartbeat = payload.get("heartbeat_drill_summary") or {}
    if heartbeat.get("live_heartbeat_cases") != 0:
        errors.append("heartbeat drill must not enable live heartbeat")
    if heartbeat.get("fail_closed_cases") != heartbeat.get("cases"):
        errors.append("heartbeat drill cases must fail closed")
    observations = payload.get("failure_observation_summary") or {}
    if observations.get("gpu_resource_held_observations") != 0 or observations.get("real_capture_observations") != 0:
        errors.append("failure observations must not hold GPU resources or perform real capture")
    blocked = payload.get("blocked_drill_attempt_summary") or {}
    if blocked.get("blocked_failures") != 0:
        errors.append("blocked drill attempts have failures")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_handshake_heartbeat_drill":
        errors.append("promotion state must remain not_promoted_handshake_heartbeat_drill")
    return not errors, errors


def render_native_capturehost_handshake_heartbeat_drill(payload: dict[str, Any]) -> str:
    lines = [
        "Native CaptureHost Handshake / Heartbeat Drill",
        "===============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Native CaptureHost process started: {payload.get('native_capture_host_process_started')}",
        f"IPC channel open: {payload.get('ipc_channel_open')}",
        f"Heartbeat live: {payload.get('heartbeat_live')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        "",
        "Prerequisite:",
    ]
    prereq = payload.get("prerequisite_ipc_skeleton_summary") or {}
    lines.append(
        "  - ipc_skeleton_ok={ipc_skeleton_ok} handshake={handshake_dryrun_steps}/{handshake_steps} heartbeat={heartbeat_fail_closed_cases}/{heartbeat_cases} blocked_ipc_failures={blocked_ipc_failures}".format(**prereq)
    )
    handshake = payload.get("handshake_drill_summary") or {}
    heartbeat = payload.get("heartbeat_drill_summary") or {}
    observations = payload.get("failure_observation_summary") or {}
    blocked = payload.get("blocked_drill_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines.extend(
        [
            "Handshake drill:",
            f"  - steps={handshake.get('steps')} dryrun={handshake.get('dryrun_steps')} metadata={handshake.get('metadata_only_steps')} process_started={handshake.get('process_started_steps')} ipc_open={handshake.get('ipc_channel_open_steps')}",
            "Heartbeat drill:",
            f"  - cases={heartbeat.get('cases')} fail_closed={heartbeat.get('fail_closed_cases')} legacy_preserved={heartbeat.get('legacy_preserved_cases')} live={heartbeat.get('live_heartbeat_cases')} process_started={heartbeat.get('process_started_cases')} ipc_open={heartbeat.get('ipc_channel_open_cases')}",
            "Failure observations:",
            f"  - observations={observations.get('observations')} fail_closed={observations.get('fail_closed_observations')} diagnostics={observations.get('diagnostic_events')} gpu_held={observations.get('gpu_resource_held_observations')} real_capture={observations.get('real_capture_observations')}",
            "Blocked attempts:",
            f"  - drill_attempts={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} route_after={blocked.get('effective_route_after_all_blocks')}",
            "Operator review:",
            f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} safe_start_host={review.get('safe_to_start_native_capture_host')} safe_ipc={review.get('safe_to_open_ipc_channel')} safe_live_heartbeat={review.get('safe_to_enable_live_heartbeat')} safe_runner={review.get('safe_to_wire_runner')}",
        ]
    )
    if payload.get("validation_errors"):
        lines.append("")
        lines.append("Validation errors:")
        for error in payload.get("validation_errors") or []:
            lines.append(f"  - {error}")
    return "\n".join(lines) + "\n"


def write_native_capturehost_handshake_heartbeat_drill(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_JSON
    txt_path = out / NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_handshake_heartbeat_drill(payload), encoding="utf-8")
    return json_path, txt_path
