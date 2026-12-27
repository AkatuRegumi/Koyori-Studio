from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.capture_backend_v2_fallback_rollback_drill import (
    CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT,
    CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_ROUTE,
    run_capture_backend_v2_fallback_rollback_drill,
    validate_capture_backend_v2_fallback_rollback_drill,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE

NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_SCHEMA = "native_capturehost_launch_config_skeleton_report_v0_1"
NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT = "native_capturehost_launch_config_skeleton_v0_1"
NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_JSON = "native_capturehost_launch_config_skeleton.json"
NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_TXT = "native_capturehost_launch_config_skeleton.txt"
NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE = "native_capturehost_launch_config_skeleton_report_only"


_FALSE_SAFETY_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_launch_performed",
    "native_capture_host_launch_config_promoted",
    "native_capture_host_launch_config_authoritative",
    "native_capture_host_autostart_enabled",
    "native_capture_host_restart_timer_live",
    "native_capture_host_heartbeat_live",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "transport_timer_live",
    "session_timer_live",
    "wgc_backend_enabled",
    "dxgi_backend_enabled",
    "frame_payload_attached",
    "gpu_resource_held",
    "framelease_active",
    "real_capture_allowed",
    "real_capture_performed",
    "continuous_real_capture",
    "framebus_hot_path_wired",
    "runner_hot_path_wired",
    "ordinary_runner_integration",
    "ready_for_live_dispatch",
    "live_dispatch_enabled",
    "real_input",
    "continuous_real_input",
    "runtime_semantics_changed",
    "blueprint_v2_changed",
    "runtime_plan_changed",
    "runner_v2_changed",
    "detection_bus_changed",
)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _prerequisite_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_capture_backend_v2_fallback_rollback_drill(payload)
    rollback = payload.get("rollback_summary") or {}
    fallback = payload.get("fallback_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT,
        "route": payload.get("source"),
        "expected_route": CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_ROUTE,
        "route_matches": payload.get("source") == CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_ROUTE,
        "validation_errors": list(errors),
        "rollback_failures": rollback.get("rollback_failures"),
        "route_mutations": rollback.get("route_mutations"),
        "fallback_fail_closed": fallback.get("fail_closed_cases") == fallback.get("cases"),
        "legacy_route_unchanged": rollback.get("legacy_route_unchanged_drills") == rollback.get("drills"),
        "review_only": review.get("safe_for_operator_review_only"),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "real_capture_performed": payload.get("real_capture_performed"),
    }


def _field(name: str, purpose: str, *, required: bool = True, default: Any = None) -> dict[str, Any]:
    return {
        "name": name,
        "purpose": purpose,
        "required": bool(required),
        "default": default,
        "metadata_only": True,
        "dryrun_only": True,
        "report_only": True,
        "launch_effect": False,
        "process_side_effect": False,
        "ipc_side_effect": False,
        "real_capture_side_effect": False,
    }


def _launch_config_fields() -> list[dict[str, Any]]:
    specs = [
        ("config_schema_version", "versioned launch config skeleton schema", True, "native_capturehost_launch_config_v0_1"),
        ("config_id", "stable operator-visible config id", True, "dryrun_launch_config_default"),
        ("host_kind", "declares intended Native CaptureHost flavor without selecting a binary", True, "external_process_placeholder"),
        ("executable_path_policy", "path policy placeholder; no executable path is resolved in this report", True, "placeholder_only"),
        ("working_directory_policy", "working directory policy placeholder; no cwd is opened", True, "placeholder_only"),
        ("argv_template", "argument template tokens only; not executed", True, ["--dry-run", "--metadata-only"]),
        ("environment_allowlist", "explicit env keys that may be passed later", True, []),
        ("environment_redaction_policy", "redacts private path/window/user data from reports", True, "redact_private_fields"),
        ("startup_timeout_ms", "future startup wait budget; no wait timer is armed", True, 3000),
        ("shutdown_timeout_ms", "future shutdown wait budget; no process is signalled", True, 1500),
        ("heartbeat_interval_ms", "future heartbeat cadence; no live heartbeat starts", True, 250),
        ("heartbeat_timeout_ms", "future heartbeat stale budget; no live heartbeat starts", True, 1000),
        ("restart_policy", "future restart intent; remains disabled", True, "disabled"),
        ("max_restart_attempts", "future restart cap; restart timer remains disabled", True, 0),
        ("backoff_profile", "future crash backoff profile id; timer remains disabled", True, "deterministic_dryrun_backoff"),
        ("ipc_transport", "future IPC transport selection; channel remains closed", True, "disabled"),
        ("ipc_endpoint_policy", "future endpoint naming policy; no endpoint is opened", True, "placeholder_only"),
        ("message_catalog_contract", "expected transport catalog contract", True, "native_capturehost_transport_envelope_message_catalog_dryrun_v0_1"),
        ("session_generation_policy", "future session/generation token policy", True, "strict_generation_match_required"),
        ("window_identity_policy", "future window identity binding policy", True, "explicit_operator_binding_required"),
        ("capture_backend_candidates", "future backend candidate list; all disabled in skeleton", True, ["mss_fallback", "wgc_d3d11", "dxgi_output_duplication"]),
        ("preferred_backend", "future preferred backend name; no backend enabled", True, "none"),
        ("fallback_backend", "manual fallback route remains legacy capture service", True, LEGACY_ROUTE),
        ("frame_payload_policy", "frame payload attachment policy", True, "forbidden_in_skeleton"),
        ("gpu_resource_policy", "GPU handle/resource policy", True, "forbidden_in_skeleton"),
        ("preview_policy", "UI preview policy separated from hot path", True, "sampled_debug_copy_only"),
        ("operator_approval_policy", "future launch requires explicit operator approval", True, "required_before_any_process_start"),
        ("real_input_policy", "real input policy remains disabled", True, "disabled"),
        ("report_only", "skeleton produces report artifacts only", True, True),
        ("dryrun_only", "skeleton cannot launch or mutate runtime", True, True),
    ]
    return [_field(name, purpose, required=required, default=default) for name, purpose, required, default in specs]


def _config_validation_matrix() -> list[dict[str, Any]]:
    specs = [
        ("valid_skeleton_default", True, "default skeleton is inspectable but not launchable"),
        ("explicit_operator_review_required", True, "operator review policy is present"),
        ("fallback_route_legacy_preserved", True, "legacy capture service route remains rollback route"),
        ("preview_policy_hot_path_split", True, "preview policy declares debug-copy-only separation"),
        ("missing_config_schema_rejected", False, "missing schema version is rejected"),
        ("missing_config_id_rejected", False, "missing config id is rejected"),
        ("unknown_host_kind_rejected", False, "unknown host kind is rejected"),
        ("resolved_executable_path_rejected", False, "resolved executable path is not allowed in skeleton"),
        ("network_path_rejected", False, "network/UNC path is rejected"),
        ("shell_command_rejected", False, "shell command launch shape is rejected"),
        ("argv_shell_injection_rejected", False, "shell-like argv mutation is rejected"),
        ("environment_secret_leak_rejected", False, "unredacted environment leakage is rejected"),
        ("autostart_true_rejected", False, "autostart is rejected"),
        ("restart_attempts_nonzero_rejected", False, "restart attempts are rejected while no process lifecycle exists"),
        ("ipc_transport_live_rejected", False, "live IPC transport is rejected"),
        ("heartbeat_live_rejected", False, "live heartbeat timer is rejected"),
        ("wgc_preferred_backend_rejected", False, "WGC backend cannot be enabled from config skeleton"),
        ("dxgi_preferred_backend_rejected", False, "DXGI backend cannot be enabled from config skeleton"),
        ("frame_payload_allowed_rejected", False, "frame payload policy cannot be relaxed"),
        ("gpu_resource_allowed_rejected", False, "GPU resource policy cannot be relaxed"),
        ("runner_hot_path_wiring_rejected", False, "Runner hot path wiring is rejected"),
        ("real_input_policy_enabled_rejected", False, "real input policy cannot be enabled"),
    ]
    return [
        {
            "case_id": case_id,
            "accepted": bool(accepted),
            "rejected": not bool(accepted),
            "fail_closed": True,
            "reason": reason,
            "effective_route": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "metadata_only": True,
            "dryrun_only": True,
            "report_only": True,
            "config_mutated": False,
            "launch_performed": False,
            "native_capture_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "real_input": False,
        }
        for case_id, accepted, reason in specs
    ]


def _make_lifecycle_step(step_id: str, event: str, reason: str, *, accepted: bool = True) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "event": event,
        "accepted": bool(accepted),
        "rejected": not bool(accepted),
        "fail_closed": True,
        "reason": reason,
        "operator_visible": True,
        "diagnostic_event_id": f"native_capturehost_launch_config_diag_{step_id}",
        "effective_route": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "process_state_before": "not_started",
        "process_state_after": "not_started",
        "launch_performed": False,
        "stop_signal_sent": False,
        "kill_signal_sent": False,
        "restart_scheduled": False,
        "heartbeat_live": False,
        "ipc_channel_open": False,
        "native_capture_host_process_started": False,
        "real_capture_performed": False,
        "real_input": False,
        "route_mutations": 0,
    }


def _lifecycle_plan() -> list[dict[str, Any]]:
    specs = [
        ("preview_config", "preview launch config", "config can be reviewed without side effects", True),
        ("validate_config", "validate launch config", "validation matrix runs without process start", True),
        ("prepare_start_blocked", "prepare start", "start is intentionally blocked in skeleton", False),
        ("start_process_blocked", "start process", "process creation is blocked", False),
        ("open_ipc_blocked", "open ipc", "IPC channel opening is blocked", False),
        ("start_heartbeat_blocked", "start heartbeat", "heartbeat timer is blocked", False),
        ("enable_backend_blocked", "enable capture backend", "WGC/DXGI backend enable is blocked", False),
        ("attach_payload_blocked", "attach frame payload", "frame payload attachment is blocked", False),
        ("claim_gpu_blocked", "claim GPU resource", "GPU resource claim is blocked", False),
        ("stop_without_process_noop", "stop without process", "stop is a visible no-op with no process", True),
        ("crash_simulation_reported", "simulate crash diagnostic", "crash is reported as diagnostic only", True),
        ("restart_blocked", "restart process", "restart scheduling is blocked", False),
    ]
    return [_make_lifecycle_step(step_id, event, reason, accepted=accepted) for step_id, event, reason, accepted in specs]


def _blocked_launch_attempts() -> list[dict[str, Any]]:
    specs = [
        ("spawn_native_capturehost_process", "process_spawn_blocked"),
        ("spawn_shell_command", "shell_launch_blocked"),
        ("resolve_executable_path", "path_resolution_blocked"),
        ("open_ipc_channel", "ipc_open_blocked"),
        ("start_live_heartbeat", "heartbeat_live_blocked"),
        ("enable_wgc_backend", "wgc_backend_blocked"),
        ("enable_dxgi_backend", "dxgi_backend_blocked"),
        ("attach_frame_payload", "frame_payload_attachment_blocked"),
        ("claim_gpu_resource", "gpu_resource_claim_blocked"),
        ("wire_framebus_hot_path", "framebus_hot_path_blocked"),
        ("wire_ordinary_runner", "runner_hot_path_blocked"),
        ("enable_live_dispatch", "live_dispatch_blocked"),
        ("enable_real_input", "real_input_blocked"),
        ("schedule_auto_restart", "restart_timer_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "fail_closed": True,
            "reason_code": reason_code,
            "effective_route": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "operator_visible": True,
            "launch_performed": False,
            "native_capture_host_process_started": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "real_input": False,
            "route_mutations": 0,
        }
        for attempt_id, reason_code in specs
    ]


def _summaries(fields: list[dict[str, Any]], validations: list[dict[str, Any]], lifecycle: list[dict[str, Any]], blocked: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        "launch_config_field_summary": {
            "fields": len(fields),
            "metadata_only_fields": sum(1 for row in fields if row.get("metadata_only") is True),
            "dryrun_only_fields": sum(1 for row in fields if row.get("dryrun_only") is True),
            "process_side_effect_fields": sum(1 for row in fields if row.get("process_side_effect") is True),
            "ipc_side_effect_fields": sum(1 for row in fields if row.get("ipc_side_effect") is True),
            "real_capture_side_effect_fields": sum(1 for row in fields if row.get("real_capture_side_effect") is True),
        },
        "config_validation_summary": {
            "cases": len(validations),
            "accepted": sum(1 for row in validations if row.get("accepted") is True),
            "rejected": sum(1 for row in validations if row.get("rejected") is True),
            "fail_closed_cases": sum(1 for row in validations if row.get("fail_closed") is True),
            "launch_performed_cases": sum(1 for row in validations if row.get("launch_performed") is True),
        },
        "lifecycle_plan_summary": {
            "steps": len(lifecycle),
            "accepted_noop_steps": sum(1 for row in lifecycle if row.get("accepted") is True),
            "blocked_steps": sum(1 for row in lifecycle if row.get("rejected") is True),
            "fail_closed_steps": sum(1 for row in lifecycle if row.get("fail_closed") is True),
            "launch_performed_steps": sum(1 for row in lifecycle if row.get("launch_performed") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in lifecycle),
        },
        "blocked_launch_attempt_summary": {
            "attempts": len(blocked),
            "blocked": sum(1 for row in blocked if row.get("blocked") is True),
            "fail_closed": sum(1 for row in blocked if row.get("fail_closed") is True),
            "launch_performed_attempts": sum(1 for row in blocked if row.get("launch_performed") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in blocked),
        },
    }


def run_native_capturehost_launch_config_skeleton(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    prereq_payload = run_capture_backend_v2_fallback_rollback_drill(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    prereq = _prerequisite_summary(prereq_payload)
    fields = _launch_config_fields()
    validations = _config_validation_matrix()
    lifecycle = _lifecycle_plan()
    blocked = _blocked_launch_attempts()
    summaries = _summaries(fields, validations, lifecycle, blocked)
    field_summary = summaries["launch_config_field_summary"]
    validation_summary = summaries["config_validation_summary"]
    lifecycle_summary = summaries["lifecycle_plan_summary"]
    blocked_summary = summaries["blocked_launch_attempt_summary"]
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_LAUNCH_CONFIG_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_launch_config_skeleton",
        "promotion_state": "not_promoted_native_capturehost_launch_config_skeleton",
        "candidate_route": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "launch_config_is_process_readiness": False,
        "safe_to_resolve_executable_path": False,
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_start_heartbeat": False,
        "safe_to_schedule_restart": False,
        "safe_to_bind_wgc_backend": False,
        "safe_to_bind_dxgi_backend": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
        "version_regression_policy": "keep_main_cli_version_smoke_but_forbid_exact_or_direct_APP_VERSION_release_contract_assertions",
    }
    gates = [
        _gate("launch_config_skeleton_report_generated", True, "launch config skeleton report generated"),
        _gate("fallback_rollback_prerequisite_consumed", prereq.get("ok") is True, "fallback / rollback prerequisite validates"),
        _gate("fallback_rollback_contract_matches", prereq.get("contract_matches") is True, "fallback / rollback contract matches"),
        _gate("fallback_rollback_review_only", prereq.get("review_only") is True, "fallback / rollback remains review-only"),
        _gate("fallback_rollback_route_mutations_zero", prereq.get("route_mutations") == 0, "fallback / rollback route mutations are zero"),
        _gate("fallback_rollback_rollback_failures_zero", prereq.get("rollback_failures") == 0, "fallback / rollback failures are zero"),
        _gate("launch_config_fields_declared", field_summary["fields"] >= 28, "launch config fields declared"),
        _gate("launch_config_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "fields are metadata-only"),
        _gate("launch_config_fields_dryrun_only", field_summary["dryrun_only_fields"] == field_summary["fields"], "fields are dry-run only"),
        _gate("launch_config_no_process_side_effect_fields", field_summary["process_side_effect_fields"] == 0, "fields have no process side effects"),
        _gate("launch_config_no_ipc_side_effect_fields", field_summary["ipc_side_effect_fields"] == 0, "fields have no IPC side effects"),
        _gate("launch_config_no_real_capture_side_effect_fields", field_summary["real_capture_side_effect_fields"] == 0, "fields have no real capture side effects"),
        _gate("config_validation_matrix_generated", validation_summary["cases"] >= 20, "validation matrix generated"),
        _gate("config_validation_fail_closed", validation_summary["fail_closed_cases"] == validation_summary["cases"], "validation matrix fail-closed"),
        _gate("config_validation_rejects_live_shapes", validation_summary["rejected"] >= 12, "validation rejects live shapes"),
        _gate("config_validation_launch_performed_zero", validation_summary["launch_performed_cases"] == 0, "validation performs no launch"),
        _gate("lifecycle_plan_generated", lifecycle_summary["steps"] >= 10, "lifecycle plan generated"),
        _gate("lifecycle_plan_fail_closed", lifecycle_summary["fail_closed_steps"] == lifecycle_summary["steps"], "lifecycle plan fail-closed"),
        _gate("lifecycle_launch_performed_zero", lifecycle_summary["launch_performed_steps"] == 0, "lifecycle performs no launch"),
        _gate("lifecycle_route_mutations_zero", lifecycle_summary["route_mutations"] == 0, "lifecycle route mutations are zero"),
        _gate("blocked_launch_attempts_generated", blocked_summary["attempts"] >= 12, "blocked launch attempts generated"),
        _gate("blocked_launch_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all launch attempts blocked"),
        _gate("blocked_launch_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked launch attempts fail-closed"),
        _gate("blocked_launch_attempts_launch_performed_zero", blocked_summary["launch_performed_attempts"] == 0, "blocked attempts perform no launch"),
        _gate("blocked_launch_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("launch_config_not_process_readiness", operator_review["launch_config_is_process_readiness"] is False, "launch config skeleton is not process readiness"),
        _gate("process_start_blocked", operator_review["safe_to_start_native_capture_host"] is False, "process start remains blocked"),
        _gate("ipc_open_blocked", operator_review["safe_to_open_ipc_channel"] is False, "IPC open remains blocked"),
        _gate("heartbeat_live_blocked", operator_review["safe_to_start_heartbeat"] is False, "live heartbeat remains blocked"),
        _gate("restart_timer_blocked", operator_review["safe_to_schedule_restart"] is False, "restart timer remains blocked"),
        _gate("wgc_dxgi_blocked", operator_review["safe_to_bind_wgc_backend"] is False and operator_review["safe_to_bind_dxgi_backend"] is False, "WGC/DXGI remain blocked"),
        _gate("payload_gpu_blocked", operator_review["safe_to_attach_frame_payload"] is False and operator_review["safe_to_attach_gpu_resource_handle"] is False, "payload/GPU remain blocked"),
        _gate("real_capture_blocked", operator_review["safe_to_enable_real_capture"] is False, "real capture remains blocked"),
        _gate("runner_live_input_blocked", operator_review["safe_to_wire_runner"] is False and operator_review["safe_to_enable_live_dispatch"] is False and operator_review["safe_to_enable_real_input"] is False, "runner/live/input remain blocked"),
        _gate("version_regression_policy_recorded", "forbid_exact" in operator_review["version_regression_policy"], "version regression policy recorded"),
    ]
    ok = all(bool(g.get("ok")) for g in gates)
    payload: dict[str, Any] = {
        "schema_version": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON",
        "source": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
        "report_only": True,
        "dryrun_only": True,
        "metadata_only": True,
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "prerequisite_fallback_rollback": prereq,
        "launch_config_fields": fields,
        "config_validation_matrix": validations,
        "lifecycle_plan": lifecycle,
        "blocked_launch_attempts": blocked,
        "operator_review": operator_review,
        "gates_detail": gates,
        "gates": len(gates),
        "passed_gates": sum(1 for gate in gates if gate.get("ok") is True),
        "validation_errors": [],
        "terminal_reason": "native_capturehost_launch_config_skeleton_verified" if ok else "native_capturehost_launch_config_skeleton_gate_failure",
        **summaries,
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_native_capturehost_launch_config_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("source") != NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE:
        errors.append("source route mismatch")
    if payload.get("ok") is not True:
        errors.append("ok is not true")
    prereq = payload.get("prerequisite_fallback_rollback") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("fallback rollback prerequisite not clean")
    for key in ("report_only", "dryrun_only", "metadata_only"):
        if payload.get(key) is not True:
            errors.append(f"{key} must stay true")
    field_summary = payload.get("launch_config_field_summary") or {}
    if field_summary.get("metadata_only_fields") != field_summary.get("fields"):
        errors.append("launch config fields must be metadata-only")
    if field_summary.get("process_side_effect_fields") != 0:
        errors.append("launch config fields must have no process side effects")
    validation_summary = payload.get("config_validation_summary") or {}
    if validation_summary.get("fail_closed_cases") != validation_summary.get("cases"):
        errors.append("config validation matrix must fail-closed")
    if validation_summary.get("launch_performed_cases") != 0:
        errors.append("validation must not launch")
    lifecycle_summary = payload.get("lifecycle_plan_summary") or {}
    if lifecycle_summary.get("launch_performed_steps") != 0:
        errors.append("lifecycle plan must not launch")
    if lifecycle_summary.get("route_mutations") != 0:
        errors.append("lifecycle plan route mutations must be zero")
    blocked_summary = payload.get("blocked_launch_attempt_summary") or {}
    if blocked_summary.get("blocked") != blocked_summary.get("attempts"):
        errors.append("all launch attempts must be blocked")
    if blocked_summary.get("fail_closed") != blocked_summary.get("attempts"):
        errors.append("all blocked launch attempts must fail-closed")
    if blocked_summary.get("launch_performed_attempts") != 0:
        errors.append("blocked attempts must not launch")
    review = payload.get("operator_review") or {}
    if review.get("safe_for_operator_review_only") is not True:
        errors.append("operator review-only must be true")
    if review.get("launch_config_is_process_readiness") is not False:
        errors.append("launch config skeleton must not be process readiness")
    for key in (
        "safe_to_resolve_executable_path",
        "safe_to_start_native_capture_host",
        "safe_to_open_ipc_channel",
        "safe_to_start_heartbeat",
        "safe_to_schedule_restart",
        "safe_to_bind_wgc_backend",
        "safe_to_bind_dxgi_backend",
        "safe_to_attach_frame_payload",
        "safe_to_attach_gpu_resource_handle",
        "safe_to_enable_real_capture",
        "safe_to_wire_framebus",
        "safe_to_wire_runner",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        if review.get(key) is not False:
            errors.append(f"{key} must stay false")
    for flag in _FALSE_SAFETY_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must stay false")
    banned_report_tokens = (
        "shared_texture_handle",
        "cudaGraphicsD3D11RegisterResource",
        "ID3D11Texture2D*",
        "pixel_payload_bytes",
        "CreateProcessW(",
        "subprocess.Popen(",
    )
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in banned_report_tokens:
        if token in serialized:
            errors.append(f"forbidden live/process token leaked: {token}")
    return not errors, errors


def render_native_capturehost_launch_config_skeleton(payload: dict[str, Any]) -> str:
    field_summary = payload.get("launch_config_field_summary") or {}
    validation_summary = payload.get("config_validation_summary") or {}
    lifecycle_summary = payload.get("lifecycle_plan_summary") or {}
    blocked_summary = payload.get("blocked_launch_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_fallback_rollback") or {}
    lines = [
        "Native CaptureHost Launch Config Skeleton",
        "========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Process spawned/started/running: {payload.get('native_capture_host_spawned')}/{payload.get('native_capture_host_process_started')}/{payload.get('native_capture_host_process_running')}",
        f"IPC/heartbeat/restart live: {payload.get('ipc_channel_open')}/{payload.get('native_capture_host_heartbeat_live')}/{payload.get('native_capture_host_restart_timer_live')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload/GPU held: {payload.get('frame_payload_attached')}/{payload.get('gpu_resource_held')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        "",
        "Prerequisite fallback / rollback drill:",
        f"  - ok={prereq.get('ok')} contract={prereq.get('contract')} rollback_failures={prereq.get('rollback_failures')} route_mutations={prereq.get('route_mutations')}",
        "Launch config fields:",
        f"  - fields={field_summary.get('fields')} metadata_only={field_summary.get('metadata_only_fields')} process_side_effects={field_summary.get('process_side_effect_fields')} ipc_side_effects={field_summary.get('ipc_side_effect_fields')} real_capture_side_effects={field_summary.get('real_capture_side_effect_fields')}",
        "Config validation matrix:",
        f"  - cases={validation_summary.get('cases')} accepted={validation_summary.get('accepted')} rejected={validation_summary.get('rejected')} fail_closed={validation_summary.get('fail_closed_cases')} launch_performed={validation_summary.get('launch_performed_cases')}",
        "Lifecycle plan:",
        f"  - steps={lifecycle_summary.get('steps')} blocked={lifecycle_summary.get('blocked_steps')} launch_performed={lifecycle_summary.get('launch_performed_steps')} route_mutations={lifecycle_summary.get('route_mutations')}",
        "Blocked launch attempts:",
        f"  - blocked={blocked_summary.get('blocked')}/{blocked_summary.get('attempts')} fail_closed={blocked_summary.get('fail_closed')} launch_performed={blocked_summary.get('launch_performed_attempts')} route_mutations={blocked_summary.get('route_mutations')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} process_readiness={review.get('launch_config_is_process_readiness')} safe_process={review.get('safe_to_start_native_capture_host')} safe_ipc={review.get('safe_to_open_ipc_channel')} safe_real_capture={review.get('safe_to_enable_real_capture')} safe_runner={review.get('safe_to_wire_runner')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("validation_errors"):
        lines.append("Validation errors:")
        lines.extend(f"  - {err}" for err in payload.get("validation_errors", []))
    return "\n".join(lines) + "\n"


def write_native_capturehost_launch_config_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_JSON
    text_path = out / NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_native_capturehost_launch_config_skeleton(payload), encoding="utf-8")
    return json_path, text_path
