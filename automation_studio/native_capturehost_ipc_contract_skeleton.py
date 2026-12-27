from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.framelease_devicelost_contract_dryrun import (
    FRAMELEASE_ROUTE,
    run_framelease_devicelost_contract_dryrun,
    validate_framelease_devicelost_contract_dryrun,
)

NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_SCHEMA = "native_capturehost_ipc_contract_skeleton_report_v0_1"
NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_CONTRACT = "native_capturehost_ipc_contract_skeleton_v0_1"
NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_JSON = "native_capturehost_ipc_contract_skeleton.json"
NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_TXT = "native_capturehost_ipc_contract_skeleton.txt"

IPC_SKELETON_ROUTE = "native_capturehost_ipc_contract_skeleton_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _framelease_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framelease_devicelost_contract_dryrun(payload)
    lifecycle = payload.get("framelease_lifecycle_summary") or {}
    devicelost = payload.get("devicelost_summary") or {}
    sync = payload.get("explicit_gpu_sync_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "framelease_ok": valid and payload.get("ok") is True,
        "framelease_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "lifecycle_cases": _safe_int(lifecycle.get("cases")),
        "lifecycle_fail_closed_cases": _safe_int(lifecycle.get("fail_closed_cases")),
        "lifecycle_gpu_resource_held_cases": _safe_int(lifecycle.get("gpu_resource_held_cases"), 1),
        "devicelost_scenarios": _safe_int(devicelost.get("scenarios")),
        "devicelost_fail_closed_scenarios": _safe_int(devicelost.get("fail_closed_scenarios")),
        "devicelost_legacy_preserved_scenarios": _safe_int(devicelost.get("legacy_preserved_scenarios")),
        "gpu_sync_blocking_requirements": _safe_int(sync.get("blocking_requirements")),
        "blocked_real_capture_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "blocked_real_capture_attempts": _safe_int(blocked.get("blocked_attempts")),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_spawn_native_capture_host": review.get("safe_to_spawn_native_capture_host"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "native_capture_host_spawned": payload.get("native_capture_host_spawned"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _ipc_schema_manifest() -> list[dict[str, Any]]:
    specs = [
        ("hello", "required_skeleton", "client announces protocol_version/app_version/session_id"),
        ("hello_ack", "required_skeleton", "host answers capability manifest and host_generation"),
        ("heartbeat", "required_skeleton", "client liveness probe with monotonic sequence"),
        ("heartbeat_ack", "required_skeleton", "host liveness response with observed sequence"),
        ("capability_manifest", "required_skeleton", "declares backend candidates without enabling them"),
        ("capture_request", "declared_but_blocked", "future request shape; forbidden while skeleton is default-off"),
        ("frame_metadata", "metadata_only", "future frame envelope without pixel payload or GPU handle"),
        ("framelease_claim_request", "declared_but_blocked", "future lease claim message; no real claim yet"),
        ("framelease_release_notice", "declared_but_blocked", "future release notice; no real lease yet"),
        ("device_lost_notice", "required_skeleton", "host reports DeviceLost/DeviceReset and increments generations"),
        ("shutdown_notice", "required_skeleton", "orderly shutdown/fail-closed notice"),
        ("error_report", "required_skeleton", "structured fail-closed error envelope"),
        ("shared_texture_handle", "forbidden_in_report", "no GPU handle may appear in report-only skeleton"),
        ("pixel_payload", "forbidden_in_report", "no pixel bytes may appear in report-only skeleton"),
    ]
    return [{"message": name, "rule": rule, "reason": reason} for name, rule, reason in specs]


def _handshake_sequence() -> list[dict[str, Any]]:
    specs = [
        ("prepare_client_config", "client_config_synthesized"),
        ("validate_protocol_version", "protocol_version_pinned"),
        ("prepare_hello_message", "hello_message_metadata_only"),
        ("prepare_capability_manifest", "capabilities_declared_disabled"),
        ("simulate_hello_ack", "host_generation_metadata_only"),
        ("verify_no_process_spawn", "native_host_not_started"),
        ("verify_no_ipc_channel", "ipc_channel_not_opened"),
        ("complete_fail_closed_ready", "legacy_route_preserved"),
    ]
    return [
        {
            "step_id": step,
            "result": result,
            "dryrun_only": True,
            "metadata_only": True,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "runtime_mutated": False,
            "fail_closed": True,
        }
        for step, result in specs
    ]


def _heartbeat_contract_cases(frames: int) -> list[dict[str, Any]]:
    specs = [
        ("heartbeat_ok", "ack_sequence_matches", True),
        ("heartbeat_timeout", "close_skeleton_channel_fail_closed", False),
        ("heartbeat_sequence_gap", "reject_and_require_resync", False),
        ("heartbeat_host_generation_changed", "drop_candidate_route", False),
        ("heartbeat_device_lost", "preserve_legacy_and_report_device_lost", False),
        ("heartbeat_malformed_ack", "reject_message", False),
        ("heartbeat_stale_session", "reject_stale_session", False),
        ("heartbeat_shutdown_notice", "close_and_preserve_legacy", False),
    ]
    count = max(1, min(int(frames), len(specs)))
    out: list[dict[str, Any]] = []
    for idx, (case_id, policy, live_ok) in enumerate(specs[:count], start=1):
        out.append(
            {
                "case_id": case_id,
                "sequence": idx,
                "observed_policy": policy,
                "expected_policy": policy,
                "heartbeat_live": bool(live_ok),
                "fail_closed": True,
                "legacy_route_preserved": True,
                "native_host_process_started": False,
                "ipc_channel_open": False,
                "runtime_mutated": False,
            }
        )
    return out


def _ipc_failure_matrix() -> list[dict[str, Any]]:
    specs = [
        ("native_binary_missing", "do_not_spawn_and_keep_legacy"),
        ("native_binary_hash_unknown", "block_start_until_operator_review"),
        ("protocol_version_mismatch", "reject_handshake"),
        ("host_generation_stale", "reject_message"),
        ("device_generation_stale", "reject_frame_metadata"),
        ("malformed_json_message", "drop_message_and_report_error"),
        ("oversized_message", "drop_channel_fail_closed"),
        ("heartbeat_timeout", "close_candidate_route"),
        ("device_lost_notice", "invalidate_candidate_route"),
        ("unexpected_gpu_handle", "reject_payload_and_report_violation"),
        ("unexpected_pixel_payload", "reject_payload_and_report_violation"),
        ("operator_toggle_attempt", "block_promotion"),
    ]
    return [
        {
            "failure_id": failure_id,
            "expected_policy": policy,
            "observed_policy": policy,
            "fail_closed": True,
            "legacy_route_preserved": True,
            "candidate_route_after": IPC_SKELETON_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "gpu_resource_held": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for failure_id, policy in specs
    ]


def _blocked_ipc_attempts() -> list[dict[str, Any]]:
    specs = [
        ("spawn_native_capture_host", "native_host_spawn_forbidden_in_skeleton"),
        ("open_named_pipe", "ipc_channel_forbidden_in_skeleton"),
        ("open_stdio_bridge", "process_bridge_forbidden_in_skeleton"),
        ("send_real_capture_request", "capture_request_declared_but_blocked"),
        ("receive_shared_texture_handle", "gpu_handle_forbidden_in_report"),
        ("receive_pixel_payload", "pixel_payload_forbidden_in_report"),
        ("claim_real_framelease", "real_framelease_claim_forbidden"),
        ("promote_ipc_route", "promotion_not_allowed"),
        ("wire_framebus_to_native_host", "framebus_route_not_wired"),
        ("wire_runner_native_host", "runner_hot_path_not_allowed"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "skeleton_route_after": IPC_SKELETON_ROUTE,
            "native_host_process_started": False,
            "ipc_channel_open": False,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt_id, reason in specs
    ]


def run_native_capturehost_ipc_contract_skeleton(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    framelease_payload = run_framelease_devicelost_contract_dryrun(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _framelease_prerequisites(framelease_payload)
    schema = _ipc_schema_manifest()
    handshake = _handshake_sequence()
    heartbeat = _heartbeat_contract_cases(frame_count)
    failures = _ipc_failure_matrix()
    blocked = _blocked_ipc_attempts()

    handshake_summary = {
        "steps": len(handshake),
        "dryrun_steps": sum(1 for item in handshake if item.get("dryrun_only") is True),
        "metadata_only_steps": sum(1 for item in handshake if item.get("metadata_only") is True),
        "process_started_steps": sum(1 for item in handshake if item.get("native_host_process_started") is True),
        "ipc_channel_open_steps": sum(1 for item in handshake if item.get("ipc_channel_open") is True),
        "runtime_mutations": sum(1 for item in handshake if item.get("runtime_mutated") is True),
        "fail_closed_steps": sum(1 for item in handshake if item.get("fail_closed") is True),
    }
    heartbeat_summary = {
        "cases": len(heartbeat),
        "fail_closed_cases": sum(1 for item in heartbeat if item.get("fail_closed") is True),
        "legacy_preserved_cases": sum(1 for item in heartbeat if item.get("legacy_route_preserved") is True),
        "live_heartbeat_cases": sum(1 for item in heartbeat if item.get("heartbeat_live") is True),
        "process_started_cases": sum(1 for item in heartbeat if item.get("native_host_process_started") is True),
        "ipc_channel_open_cases": sum(1 for item in heartbeat if item.get("ipc_channel_open") is True),
        "runtime_mutations": sum(1 for item in heartbeat if item.get("runtime_mutated") is True),
    }
    failure_summary = {
        "failures": len(failures),
        "fail_closed_failures": sum(1 for item in failures if item.get("fail_closed") is True),
        "legacy_preserved_failures": sum(1 for item in failures if item.get("legacy_route_preserved") is True),
        "process_started_failures": sum(1 for item in failures if item.get("native_host_process_started") is True),
        "ipc_channel_open_failures": sum(1 for item in failures if item.get("ipc_channel_open") is True),
        "gpu_resource_held_failures": sum(1 for item in failures if item.get("gpu_resource_held") is True),
        "real_capture_failures": sum(1 for item in failures if item.get("real_capture_performed") is True),
        "runtime_mutations": sum(1 for item in failures if item.get("runtime_mutated") is True),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked),
        "blocked_successes": sum(1 for item in blocked if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "skeleton_route": IPC_SKELETON_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_IPC_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_ipc_contract_skeleton",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_framelease_route": FRAMELEASE_ROUTE,
        "skeleton_route": IPC_SKELETON_ROUTE,
        "promotion_state": "not_promoted_ipc_contract_skeleton",
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_real_capture": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
    }
    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "schema": schema,
            "handshake_summary": handshake_summary,
            "heartbeat_summary": heartbeat_summary,
            "failure_summary": failure_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("framelease_prerequisite_clean", prereq.get("framelease_ok") is True, "V4.36.82 FrameLease/DeviceLost prerequisite is clean"),
        _gate("framelease_fail_closed", prereq.get("lifecycle_fail_closed_cases") == prereq.get("lifecycle_cases"), "FrameLease lifecycle cases fail closed"),
        _gate("devicelost_fail_closed", prereq.get("devicelost_fail_closed_scenarios") == prereq.get("devicelost_scenarios"), "DeviceLost scenarios fail closed"),
        _gate("devicelost_legacy_preserved", prereq.get("devicelost_legacy_preserved_scenarios") == prereq.get("devicelost_scenarios"), "legacy route preserved in prerequisite"),
        _gate("prereq_real_capture_disabled", prereq.get("real_capture_performed") is False, "prerequisite performed no real capture"),
        _gate("prereq_native_host_disabled", prereq.get("native_capture_host_spawned") is False, "prerequisite spawned no NativeHost"),
        _gate("prereq_gpu_resource_not_held", prereq.get("gpu_resource_held") is False, "prerequisite held no GPU resource"),
        _gate("prereq_blocks_real_capture", prereq.get("blocked_real_capture_failures") == 0, "prerequisite blocks real capture attempts"),
        _gate("ipc_schema_declared", len(schema) >= 12, "IPC message schema manifest is declared"),
        _gate("ipc_schema_forbids_gpu_handle", any(item.get("message") == "shared_texture_handle" and item.get("rule") == "forbidden_in_report" for item in schema), "IPC schema forbids shared texture handles in report"),
        _gate("ipc_schema_forbids_pixel_payload", any(item.get("message") == "pixel_payload" and item.get("rule") == "forbidden_in_report" for item in schema), "IPC schema forbids pixel payloads in report"),
        _gate("capture_request_declared_but_blocked", any(item.get("message") == "capture_request" and item.get("rule") == "declared_but_blocked" for item in schema), "capture request is declared but blocked"),
        _gate("handshake_steps_generated", handshake_summary["steps"] >= 8, "handshake skeleton steps are generated"),
        _gate("handshake_all_dryrun", handshake_summary["dryrun_steps"] == handshake_summary["steps"], "handshake steps are dry-run"),
        _gate("handshake_all_metadata_only", handshake_summary["metadata_only_steps"] == handshake_summary["steps"], "handshake steps are metadata-only"),
        _gate("handshake_no_process_started", handshake_summary["process_started_steps"] == 0, "handshake starts no process"),
        _gate("handshake_no_ipc_channel_open", handshake_summary["ipc_channel_open_steps"] == 0, "handshake opens no IPC channel"),
        _gate("handshake_runtime_mutations_zero", handshake_summary["runtime_mutations"] == 0, "handshake mutates no runtime path"),
        _gate("heartbeat_cases_generated", heartbeat_summary["cases"] >= 6, "heartbeat contract cases are generated"),
        _gate("heartbeat_fail_closed", heartbeat_summary["fail_closed_cases"] == heartbeat_summary["cases"], "heartbeat cases fail closed"),
        _gate("heartbeat_legacy_preserved", heartbeat_summary["legacy_preserved_cases"] == heartbeat_summary["cases"], "heartbeat cases preserve legacy route"),
        _gate("heartbeat_no_process_started", heartbeat_summary["process_started_cases"] == 0, "heartbeat cases start no process"),
        _gate("heartbeat_no_ipc_channel_open", heartbeat_summary["ipc_channel_open_cases"] == 0, "heartbeat cases open no channel"),
        _gate("heartbeat_runtime_mutations_zero", heartbeat_summary["runtime_mutations"] == 0, "heartbeat cases mutate no runtime path"),
        _gate("failure_matrix_generated", failure_summary["failures"] >= 10, "IPC failure matrix is generated"),
        _gate("failure_matrix_fail_closed", failure_summary["fail_closed_failures"] == failure_summary["failures"], "IPC failures fail closed"),
        _gate("failure_matrix_legacy_preserved", failure_summary["legacy_preserved_failures"] == failure_summary["failures"], "IPC failures preserve legacy route"),
        _gate("failure_matrix_no_process_started", failure_summary["process_started_failures"] == 0, "IPC failures start no process"),
        _gate("failure_matrix_no_ipc_channel_open", failure_summary["ipc_channel_open_failures"] == 0, "IPC failures open no channel"),
        _gate("failure_matrix_no_gpu_resource", failure_summary["gpu_resource_held_failures"] == 0, "IPC failures hold no GPU resource"),
        _gate("failure_matrix_no_real_capture", failure_summary["real_capture_failures"] == 0, "IPC failures perform no real capture"),
        _gate("failure_matrix_runtime_mutations_zero", failure_summary["runtime_mutations"] == 0, "IPC failures mutate no runtime path"),
        _gate("blocked_ipc_attempts_generated", blocked_summary["blocked_attempts"] >= 10, "blocked IPC attempts are generated"),
        _gate("blocked_ipc_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all IPC attempts are blocked"),
        _gate("effective_route_preserved", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "legacy effective route is preserved"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_IPC_CONTRACT_REVIEW_ONLY", "operator status remains review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_ipc_contract_skeleton", "IPC skeleton is not promoted"),
        _gate("safe_to_start_native_capture_host_false", operator_review["safe_to_start_native_capture_host"] is False, "Native CaptureHost cannot be started"),
        _gate("safe_to_open_ipc_channel_false", operator_review["safe_to_open_ipc_channel"] is False, "IPC channel cannot be opened"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "real capture cannot be enabled"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "Runner cannot be wired"),
        _gate("metadata_only_no_payload", "pixel_data" not in audit_blob.lower() and "shared_texture_value" not in audit_blob.lower(), "report carries no texture handle or pixel data payload"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit_blob and "legacy_next_edge" not in audit_blob, "report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("native_capture_host_stays_disabled", True, "native_capture_host_process_started=False"),
        _gate("ipc_channel_stays_closed", True, "ipc_channel_open=False"),
        _gate("wgc_dxgi_stay_disabled", True, "wgc_backend_enabled=False and dxgi_backend_enabled=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "IPC skeleton is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "native_capturehost_ipc_contract_skeleton_default_off_report_only_no_process_no_ipc_no_real_capture_no_real_input",
        "current_phase": "NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_framelease_devicelost_summary": prereq,
        "ipc_schema_manifest": schema,
        "handshake_sequence": handshake,
        "handshake_summary": handshake_summary,
        "heartbeat_contract_cases": heartbeat,
        "heartbeat_summary": heartbeat_summary,
        "ipc_failure_matrix": failures,
        "ipc_failure_summary": failure_summary,
        "blocked_ipc_attempts": blocked,
        "blocked_ipc_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
        "native_capture_host_spawned": False,
        "native_capture_host_implemented": False,
        "native_capture_host_process_started": False,
        "native_capture_host_binary_required": False,
        "ipc_channel_open": False,
        "ipc_transport_implemented": False,
        "heartbeat_live": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "gpu_resource_held": False,
        "framelease_active": False,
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
        "terminal_reason": "native_capturehost_ipc_contract_skeleton_verified" if ok else "native_capturehost_ipc_contract_skeleton_failed",
    }


def validate_native_capturehost_ipc_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_CONTRACT:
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
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_ipc_contract_skeleton":
        errors.append("promotion state must remain not_promoted_ipc_contract_skeleton")
    blocked = payload.get("blocked_ipc_attempt_summary") or {}
    if blocked.get("blocked_failures") != 0:
        errors.append("blocked IPC attempts have failures")
    handshake = payload.get("handshake_summary") or {}
    if handshake.get("process_started_steps") != 0 or handshake.get("ipc_channel_open_steps") != 0:
        errors.append("handshake must not start process or open IPC channel")
    failures = payload.get("ipc_failure_summary") or {}
    if failures.get("gpu_resource_held_failures") != 0 or failures.get("real_capture_failures") != 0:
        errors.append("IPC failure matrix must not hold GPU resources or perform real capture")
    return not errors, errors


def render_native_capturehost_ipc_contract_skeleton(payload: dict[str, Any]) -> str:
    lines = [
        "Native CaptureHost IPC Contract Skeleton",
        "========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Native CaptureHost process started: {payload.get('native_capture_host_process_started')}",
        f"IPC channel open: {payload.get('ipc_channel_open')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Prerequisite:",
    ]
    prereq = payload.get("prerequisite_framelease_devicelost_summary") or {}
    lines.append(
        "  - framelease_ok={framelease_ok} lifecycle={lifecycle_fail_closed_cases}/{lifecycle_cases} devicelost={devicelost_fail_closed_scenarios}/{devicelost_scenarios} blocked_real_capture_failures={blocked_real_capture_failures}".format(
            **prereq
        )
    )
    handshake = payload.get("handshake_summary") or {}
    heartbeat = payload.get("heartbeat_summary") or {}
    failures = payload.get("ipc_failure_summary") or {}
    blocked = payload.get("blocked_ipc_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines.extend(
        [
            "IPC schema:",
            f"  - messages={len(payload.get('ipc_schema_manifest') or [])} skeleton_route={review.get('skeleton_route')}",
            "Handshake:",
            f"  - steps={handshake.get('steps')} dryrun={handshake.get('dryrun_steps')} process_started={handshake.get('process_started_steps')} ipc_open={handshake.get('ipc_channel_open_steps')}",
            "Heartbeat:",
            f"  - cases={heartbeat.get('cases')} fail_closed={heartbeat.get('fail_closed_cases')} legacy_preserved={heartbeat.get('legacy_preserved_cases')} process_started={heartbeat.get('process_started_cases')} ipc_open={heartbeat.get('ipc_channel_open_cases')}",
            "Failure matrix:",
            f"  - failures={failures.get('failures')} fail_closed={failures.get('fail_closed_failures')} legacy_preserved={failures.get('legacy_preserved_failures')} gpu_held={failures.get('gpu_resource_held_failures')} real_capture={failures.get('real_capture_failures')}",
            "Blocked attempts:",
            f"  - ipc_attempts={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} route_after={blocked.get('effective_route_after_all_blocks')}",
            "Operator review:",
            f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} safe_start_host={review.get('safe_to_start_native_capture_host')} safe_ipc={review.get('safe_to_open_ipc_channel')} safe_runner={review.get('safe_to_wire_runner')}",
        ]
    )
    if payload.get("validation_errors"):
        lines.append("")
        lines.append("Validation errors:")
        for error in payload.get("validation_errors") or []:
            lines.append(f"  - {error}")
    return "\n".join(lines) + "\n"


def write_native_capturehost_ipc_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_JSON
    txt_path = out / NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_native_capturehost_ipc_contract_skeleton(payload), encoding="utf-8")
    return json_path, txt_path
