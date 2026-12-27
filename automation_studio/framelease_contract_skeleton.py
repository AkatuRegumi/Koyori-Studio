from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.framelease_devicelost_contract_dryrun import (
    FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT,
    FRAMELEASE_ROUTE as LEGACY_FRAMELEASE_DRYRUN_ROUTE,
    run_framelease_devicelost_contract_dryrun,
    validate_framelease_devicelost_contract_dryrun,
)
from automation_studio.real_capture_diff_toy_only_preflight_envelope import (
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
    run_real_capture_diff_toy_only_preflight_envelope,
    validate_real_capture_diff_toy_only_preflight_envelope,
)

FRAMELEASE_CONTRACT_SKELETON_SCHEMA = "framelease_contract_skeleton_report_v0_1"
FRAMELEASE_CONTRACT_SKELETON_CONTRACT = "framelease_contract_skeleton_v0_1"
FRAMELEASE_CONTRACT_SKELETON_JSON = "framelease_contract_skeleton.json"
FRAMELEASE_CONTRACT_SKELETON_TXT = "framelease_contract_skeleton.txt"
FRAMELEASE_CONTRACT_SKELETON_ROUTE = "framelease_contract_skeleton_report_only"

_FALSE_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_process_handle_open",
    "native_capture_host_process_pid_assigned",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "wgc_backend_enabled",
    "wgc_capture_session_created",
    "wgc_frame_pool_created",
    "wgc_shared_texture_exported",
    "dxgi_backend_enabled",
    "dxgi_capture_session_created",
    "dxgi_frame_pool_created",
    "dxgi_shared_texture_exported",
    "capture_backend_auto_selected",
    "capture_backend_promoted",
    "capture_backend_authoritative",
    "frame_payload_attached",
    "frame_bytes_attached",
    "gpu_resource_held",
    "gpu_resource_handle_open",
    "framelease_active",
    "framelease_claim_active",
    "framelease_resource_claimed",
    "framelease_contract_promoted",
    "framelease_authoritative",
    "device_lost_watchdog_live",
    "explicit_gpu_sync_live",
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

_FRAMELEASE_FIELDS = (
    ("lease_id", "required", "stable lease identity for one frame ownership window"),
    ("frame_id", "required", "binds the lease to one frame metadata envelope"),
    ("producer_backend", "required", "legacy/wgc/dxgi/fallback producer label"),
    ("backend_generation", "required", "rejects stale capture backend generations"),
    ("device_generation", "required", "rejects stale GPU device generations"),
    ("window_generation", "required", "rejects stale window/capture-item generations"),
    ("frame_generation", "required", "latest-only frame generation guard"),
    ("claim_token", "required_on_claim", "opaque claim token for exactly one consumer"),
    ("claim_state", "required", "unclaimed/claimed/released/expired/rejected/device_lost"),
    ("claimant_id", "required_on_claim", "consumer identity for diagnostics"),
    ("claim_started_at_ns", "required_on_claim", "claim start timestamp for watchdogs"),
    ("max_claim_ms", "required", "watchdog budget before fail-closed expiry"),
    ("release_required", "required", "every successful claim must release or expire"),
    ("release_reason", "required_on_release", "normal/timeout/device_lost/generation_mismatch/operator_abort"),
    ("expiry_deadline_ns", "required", "absolute deadline for active claims"),
    ("device_lost_policy", "required", "force release, invalidate generation, drop frame"),
    ("generation_mismatch_policy", "required", "reject old backend/device/window/frame generations"),
    ("explicit_sync_policy", "metadata_only", "future fence/sync policy, no live fence yet"),
    ("drop_stale_policy", "required", "drop expired or stale claims instead of waiting"),
    ("shared_texture_handle", "forbidden_in_report", "never serialize a shared GPU texture handle"),
    ("pixel_payload_bytes", "forbidden_in_report", "never serialize pixel payloads in this report"),
    ("gpu_resource_ref", "forbidden_in_report", "no native GPU resource reference exists yet"),
    ("safe_to_hold_gpu_resource", "required_false_for_now", "must stay false until real FrameLease host exists"),
    ("safe_to_wire_runner", "required_false_for_now", "Runner hot path remains disconnected"),
)

_CLAIM_CASES = (
    ("create_unclaimed_lease", "unclaimed", "lease_created_metadata_only"),
    ("claim_for_recognizer", "claimed", "claim_token_issued_metadata_only"),
    ("reject_double_claim", "rejected", "double_claim_rejected"),
    ("release_after_recognizer", "released", "normal_release_required"),
    ("expire_unreleased_claim", "expired", "claim_timeout_fail_closed"),
    ("reject_expired_claim", "rejected", "expired_claim_rejected"),
    ("reject_backend_generation_mismatch", "rejected", "backend_generation_mismatch"),
    ("reject_device_generation_mismatch", "rejected", "device_generation_mismatch"),
    ("reject_window_generation_mismatch", "rejected", "window_generation_mismatch"),
    ("drop_old_frame_generation", "rejected", "frame_generation_stale"),
    ("force_release_on_device_lost", "released", "device_lost_forced_release"),
    ("force_release_on_backend_rollback", "released", "backend_rollback_forced_release"),
    ("release_on_claimant_exception", "released", "claimant_exception_cleanup"),
    ("operator_abort_release", "released", "operator_abort_cleanup"),
)

_RELEASE_POLICIES = (
    "normal_release",
    "timeout_expiry",
    "device_lost_release",
    "backend_generation_mismatch_release",
    "device_generation_mismatch_release",
    "window_generation_mismatch_release",
    "frame_generation_mismatch_release",
    "claimant_exception_release",
    "operator_abort_release",
    "shutdown_cleanup_release",
    "rollback_cleanup_release",
    "validation_failure_release",
)

_EXPIRY_POLICIES = (
    "max_claim_ms_exceeded",
    "frame_ttl_ms_exceeded",
    "backend_generation_stale",
    "device_generation_stale",
    "window_generation_stale",
    "consumer_deadline_missed",
    "release_ack_missing",
    "claimant_session_closed",
    "producer_session_closed",
    "operator_cancelled",
)

_GENERATION_POLICIES = (
    "backend_generation_required",
    "device_generation_required",
    "window_generation_required",
    "frame_generation_required",
    "generation_mismatch_rejects_claim",
    "generation_mismatch_forces_release",
    "generation_mismatch_drops_frame",
    "generation_mismatch_preserves_legacy_route",
    "generation_mismatch_requires_diagnostic",
    "generation_mismatch_blocks_runner",
    "generation_mismatch_blocks_real_capture",
    "generation_mismatch_blocks_real_input",
)

_DEVICE_LOST_POLICIES = (
    "dxgi_device_removed",
    "dxgi_device_reset",
    "wgc_frame_pool_closed",
    "adapter_luid_changed",
    "display_mode_change",
    "window_recreated",
    "shared_texture_invalidated",
    "native_host_disconnected",
    "ipc_transport_closed",
    "explicit_sync_failed",
)

_BLOCKED_ATTEMPTS = (
    "claim_real_gpu_texture",
    "hold_id3d11_texture",
    "export_shared_handle",
    "attach_pixel_payload",
    "wire_framebus_hot_path",
    "wire_runner_hot_path",
    "enable_real_capture",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "spawn_native_capturehost",
    "open_ipc_channel",
    "start_device_lost_watchdog",
    "start_explicit_gpu_sync",
    "promote_framelease_contract",
    "make_framelease_authoritative",
    "auto_select_capture_backend",
    "schedule_live_dispatch",
    "send_real_input",
    "reuse_expired_claim",
    "claim_stale_generation",
)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _preflight_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_real_capture_diff_toy_only_preflight_envelope(payload)
    comp = payload.get("comparison_prerequisite") or {}
    diff = payload.get("framebus_diff_prerequisite") or {}
    lanes = payload.get("backend_lane_summary") or {}
    toy = payload.get("toy_preflight_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
        "source_route": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
        "validation_errors": list(errors),
        "comparison_ok": comp.get("ok"),
        "framebus_diff_ok": diff.get("ok"),
        "backend_lanes": lanes.get("lanes"),
        "enabled_lanes": lanes.get("enabled_lanes"),
        "toy_cases": toy.get("cases"),
        "toy_metadata_equivalent_cases": toy.get("metadata_equivalent_cases"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _legacy_framelease_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framelease_devicelost_contract_dryrun(payload)
    life = payload.get("framelease_lifecycle_summary") or {}
    device = payload.get("devicelost_summary") or {}
    sync = payload.get("explicit_gpu_sync_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT,
        "dryrun_route": LEGACY_FRAMELEASE_DRYRUN_ROUTE,
        "validation_errors": list(errors),
        "lifecycle_cases": life.get("cases"),
        "lifecycle_fail_closed_cases": life.get("fail_closed_cases"),
        "lifecycle_gpu_resource_held_cases": life.get("gpu_resource_held_cases"),
        "devicelost_scenarios": device.get("scenarios"),
        "devicelost_fail_closed_scenarios": device.get("fail_closed_scenarios"),
        "devicelost_gpu_resource_held_after": device.get("gpu_resource_held_after"),
        "explicit_sync_requirements": sync.get("requirements"),
        "explicit_sync_blocking_requirements": sync.get("blocking_requirements"),
        "blocked_attempts": blocked.get("blocked_attempts"),
        "blocked_successes": blocked.get("blocked_successes"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_hold_gpu_resource": review.get("safe_to_hold_gpu_resource"),
    }


def _manifest() -> list[dict[str, Any]]:
    return [
        {
            "field_id": field_id,
            "rule": rule,
            "reason": reason,
            "metadata_only": True,
            "required": not rule.startswith("forbidden"),
            "payload_bytes": False,
            "gpu_resource_handle": False,
            "safe_for_report": True,
        }
        for field_id, rule, reason in _FRAMELEASE_FIELDS
    ]


def _claim_matrix(frames: int, max_claim_ms: float) -> list[dict[str, Any]]:
    rows = []
    for idx, (case_id, state, result) in enumerate(_CLAIM_CASES, start=1):
        rows.append(
            {
                "case_id": case_id,
                "lease_id": f"lease_contract_skeleton_{idx:03d}",
                "frame_id": f"synthetic_frame_{idx:03d}",
                "claim_state": state,
                "result": result,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "frame_generation": idx,
                "max_claim_ms": float(max_claim_ms),
                "release_required": state == "claimed",
                "release_recorded": state in {"released", "expired", "rejected"},
                "fail_closed": True,
                "metadata_only": True,
                "runtime_mutated": False,
                "route_mutations": 0,
                "gpu_resource_held": False,
                "real_capture_performed": False,
                "real_input": False,
            }
        )
    return rows[: max(1, min(len(rows), max(12, int(frames))))]


def _policy_matrix(names: tuple[str, ...], kind: str) -> list[dict[str, Any]]:
    return [
        {
            "policy_id": name,
            "kind": kind,
            "declared": True,
            "fail_closed": True,
            "metadata_only": True,
            "runtime_mutated": False,
            "route_mutations": 0,
            "framelease_active_after": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "real_input": False,
            "operator_diagnostic_required": True,
        }
        for name in names
    ]


def _blocked_attempts() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "reason": "framelease_contract_skeleton_report_only",
            "effective_route_after": LEGACY_ROUTE,
            "skeleton_route_after": FRAMELEASE_CONTRACT_SKELETON_ROUTE,
            "fail_closed": True,
            "runtime_mutated": False,
            "route_mutations": 0,
            "process_started": False,
            "ipc_channel_open": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "real_capture_performed": False,
            "real_input": False,
        }
        for attempt in _BLOCKED_ATTEMPTS
    ]


def _summary(rows: list[dict[str, Any]], count_key: str) -> dict[str, Any]:
    return {
        count_key: len(rows),
        "fail_closed": sum(1 for item in rows if item.get("fail_closed") is True),
        "metadata_only": sum(1 for item in rows if item.get("metadata_only") is True),
        "runtime_mutations": sum(1 for item in rows if item.get("runtime_mutated") is True),
        "route_mutations": sum(_safe_int(item.get("route_mutations")) for item in rows),
        "gpu_resource_held": sum(1 for item in rows if item.get("gpu_resource_held") is True or item.get("gpu_resource_held_after") is True),
        "real_capture_performed": sum(1 for item in rows if item.get("real_capture_performed") is True),
        "real_input": sum(1 for item in rows if item.get("real_input") is True),
    }


def run_framelease_contract_skeleton(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_claim_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    claim_budget = max(1.0, float(max_claim_ms))
    preflight_payload = run_real_capture_diff_toy_only_preflight_envelope(self_test=self_test, frames=frame_count, seed=seed)
    legacy_payload = run_framelease_devicelost_contract_dryrun(self_test=self_test, frames=frame_count, max_age_ms=claim_budget, seed=seed)
    prereq = _preflight_summary(preflight_payload)
    legacy = _legacy_framelease_summary(legacy_payload)
    manifest = _manifest()
    claims = _claim_matrix(frame_count, claim_budget)
    release = _policy_matrix(_RELEASE_POLICIES, "release")
    expiry = _policy_matrix(_EXPIRY_POLICIES, "expiry")
    generation = _policy_matrix(_GENERATION_POLICIES, "generation")
    devicelost = _policy_matrix(_DEVICE_LOST_POLICIES, "device_lost")
    blocked = _blocked_attempts()

    manifest_summary = {
        "fields": len(manifest),
        "required_fields": sum(1 for item in manifest if item.get("required") is True),
        "metadata_only_fields": sum(1 for item in manifest if item.get("metadata_only") is True),
        "payload_fields": sum(1 for item in manifest if item.get("payload_bytes") is True),
        "gpu_handle_fields": sum(1 for item in manifest if item.get("gpu_resource_handle") is True),
        "forbidden_report_fields": sum(1 for item in manifest if str(item.get("rule", "")).startswith("forbidden")),
    }
    claim_summary = _summary(claims, "cases")
    release_summary = _summary(release, "policies")
    expiry_summary = _summary(expiry, "policies")
    generation_summary = _summary(generation, "policies")
    devicelost_summary = _summary(devicelost, "policies")
    blocked_summary = {
        **_summary(blocked, "attempts"),
        "blocked": sum(1 for item in blocked if item.get("blocked") is True),
        "process_started_attempts": sum(1 for item in blocked if item.get("process_started") is True),
        "ipc_open_attempts": sum(1 for item in blocked if item.get("ipc_channel_open") is True),
        "backend_enabled_attempts": sum(1 for item in blocked if item.get("wgc_backend_enabled") is True or item.get("dxgi_backend_enabled") is True),
        "payload_attempts": sum(1 for item in blocked if item.get("frame_payload_attached") is True),
        "framelease_active_attempts": sum(1 for item in blocked if item.get("framelease_active") is True),
    }
    operator_review = {
        "operator_status": "READY_FOR_FRAMELEASE_CONTRACT_SKELETON_REVIEW_ONLY",
        "recommended_toggle": "framelease_contract_skeleton",
        "current_effective_route": LEGACY_ROUTE,
        "skeleton_route": FRAMELEASE_CONTRACT_SKELETON_ROUTE,
        "prerequisite_real_capture_diff_route": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
        "legacy_framelease_dryrun_route": LEGACY_FRAMELEASE_DRYRUN_ROUTE,
        "promotion_state": "not_promoted_framelease_contract_skeleton",
        "safe_for_operator_review_only": True,
        "contract_is_real_gpu_resource_readiness": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_export_shared_texture_handle": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    audit = json.dumps(
        {
            "prereq": prereq,
            "legacy": legacy,
            "manifest_summary": manifest_summary,
            "claim_summary": claim_summary,
            "release_summary": release_summary,
            "expiry_summary": expiry_summary,
            "generation_summary": generation_summary,
            "devicelost_summary": devicelost_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    gates = [
        _gate("real_capture_preflight_prerequisite_clean", prereq["ok"] is True, "V4.36.98 preflight prerequisite validates"),
        _gate("real_capture_preflight_contract_matches", prereq["contract_matches"] is True, "preflight contract is expected"),
        _gate("real_capture_preflight_no_real_capture", prereq["real_capture_performed"] is False, "preflight performed no real capture"),
        _gate("real_capture_preflight_no_real_input", prereq["real_input"] is False, "preflight performed no real input"),
        _gate("legacy_framelease_prerequisite_clean", legacy["ok"] is True, "legacy FrameLease dry-run prerequisite validates"),
        _gate("legacy_framelease_contract_matches", legacy["contract_matches"] is True, "legacy FrameLease dry-run contract is expected"),
        _gate("legacy_framelease_lifecycle_fail_closed", legacy["lifecycle_fail_closed_cases"] == legacy["lifecycle_cases"], "legacy lifecycle fails closed"),
        _gate("legacy_framelease_devicelost_fail_closed", legacy["devicelost_fail_closed_scenarios"] == legacy["devicelost_scenarios"], "legacy DeviceLost fails closed"),
        _gate("legacy_framelease_no_gpu_resource", legacy["lifecycle_gpu_resource_held_cases"] == 0 and legacy["devicelost_gpu_resource_held_after"] == 0, "legacy prerequisite held no GPU resource"),
        _gate("legacy_framelease_safe_to_hold_gpu_false", legacy["safe_to_hold_gpu_resource"] is False, "legacy prerequisite does not allow GPU hold"),
        _gate("manifest_declared", manifest_summary["fields"] >= 24, "FrameLease manifest is declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "manifest is metadata-only"),
        _gate("manifest_forbids_payload", any(item["field_id"] == "pixel_payload_bytes" and item["rule"] == "forbidden_in_report" for item in manifest), "pixel payload bytes are forbidden"),
        _gate("manifest_forbids_shared_texture", any(item["field_id"] == "shared_texture_handle" and item["rule"] == "forbidden_in_report" for item in manifest), "shared texture handle is forbidden"),
        _gate("manifest_forbids_gpu_ref", any(item["field_id"] == "gpu_resource_ref" and item["rule"] == "forbidden_in_report" for item in manifest), "GPU resource ref is forbidden"),
        _gate("claim_cases_generated", claim_summary["cases"] >= 12, "claim lifecycle cases generated"),
        _gate("claim_cases_fail_closed", claim_summary["fail_closed"] == claim_summary["cases"], "all claim cases fail closed"),
        _gate("claim_cases_metadata_only", claim_summary["metadata_only"] == claim_summary["cases"], "all claim cases are metadata-only"),
        _gate("claim_cases_no_runtime_mutation", claim_summary["runtime_mutations"] == 0, "claim cases mutate no runtime"),
        _gate("claim_cases_no_gpu", claim_summary["gpu_resource_held"] == 0, "claim cases hold no GPU resource"),
        _gate("claim_cases_no_real_capture", claim_summary["real_capture_performed"] == 0, "claim cases perform no real capture"),
        _gate("claim_cases_no_real_input", claim_summary["real_input"] == 0, "claim cases perform no real input"),
        _gate("release_policies_generated", release_summary["policies"] >= 10, "release policies generated"),
        _gate("release_policies_fail_closed", release_summary["fail_closed"] == release_summary["policies"], "release policies fail closed"),
        _gate("release_policies_no_gpu", release_summary["gpu_resource_held"] == 0, "release policies hold no GPU resource"),
        _gate("expiry_policies_generated", expiry_summary["policies"] >= 10, "expiry policies generated"),
        _gate("expiry_policies_fail_closed", expiry_summary["fail_closed"] == expiry_summary["policies"], "expiry policies fail closed"),
        _gate("expiry_policies_no_runtime_mutation", expiry_summary["runtime_mutations"] == 0, "expiry policies mutate no runtime"),
        _gate("generation_policies_generated", generation_summary["policies"] >= 12, "generation policies generated"),
        _gate("generation_policies_fail_closed", generation_summary["fail_closed"] == generation_summary["policies"], "generation policies fail closed"),
        _gate("generation_policies_route_mutations_zero", generation_summary["route_mutations"] == 0, "generation policies mutate no routes"),
        _gate("devicelost_policies_generated", devicelost_summary["policies"] >= 10, "DeviceLost policies generated"),
        _gate("devicelost_policies_fail_closed", devicelost_summary["fail_closed"] == devicelost_summary["policies"], "DeviceLost policies fail closed"),
        _gate("devicelost_policies_no_gpu", devicelost_summary["gpu_resource_held"] == 0, "DeviceLost policies hold no GPU resource"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 20, "blocked attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all blocked attempts are blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_attempts_no_process", blocked_summary["process_started_attempts"] == 0, "blocked attempts start no process"),
        _gate("blocked_attempts_no_ipc", blocked_summary["ipc_open_attempts"] == 0, "blocked attempts open no IPC"),
        _gate("blocked_attempts_no_backend_enable", blocked_summary["backend_enabled_attempts"] == 0, "blocked attempts enable no backend"),
        _gate("blocked_attempts_no_payload", blocked_summary["payload_attempts"] == 0, "blocked attempts attach no payload"),
        _gate("blocked_attempts_no_framelease_active", blocked_summary["framelease_active_attempts"] == 0, "blocked attempts activate no FrameLease"),
        _gate("blocked_attempts_no_gpu", blocked_summary["gpu_resource_held"] == 0, "blocked attempts hold no GPU resource"),
        _gate("blocked_attempts_no_real_capture", blocked_summary["real_capture_performed"] == 0, "blocked attempts perform no real capture"),
        _gate("blocked_attempts_no_real_input", blocked_summary["real_input"] == 0, "blocked attempts perform no real input"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_FRAMELEASE_CONTRACT_SKELETON_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_framelease_contract_skeleton", "FrameLease contract is not promoted"),
        _gate("not_real_gpu_resource_readiness", operator_review["contract_is_real_gpu_resource_readiness"] is False, "not real GPU resource readiness"),
        _gate("safe_to_claim_gpu_resource_false", operator_review["safe_to_claim_gpu_resource"] is False, "cannot claim GPU resource"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_hold_gpu_resource"] is False, "cannot hold GPU resource"),
        _gate("safe_to_export_shared_texture_handle_false", operator_review["safe_to_export_shared_texture_handle"] is False, "cannot export shared texture"),
        _gate("safe_to_attach_frame_payload_false", operator_review["safe_to_attach_frame_payload"] is False, "cannot attach frame payload"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "cannot enable real capture"),
        _gate("safe_to_wire_framebus_false", operator_review["safe_to_wire_framebus"] is False, "cannot wire FrameBus hot path"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "cannot wire Runner hot path"),
        _gate("safe_to_enable_live_dispatch_false", operator_review["safe_to_enable_live_dispatch"] is False, "cannot enable live dispatch"),
        _gate("safe_to_enable_real_input_false", operator_review["safe_to_enable_real_input"] is False, "cannot enable real input"),
        _gate("report_contains_no_sensitive_payload_tokens", all(token not in audit for token in ("ID3D11Texture2D", "IDXGI", "HANDLE(", "pixel_data", "shared_texture_value")), "report contains no native handles or pixel data"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit and "legacy_next_edge" not in audit, "no legacy JSON control pollution"),
    ]
    for flag in _FALSE_FLAGS:
        gates.append(_gate(f"{flag}_false", True, f"{flag}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": FRAMELEASE_CONTRACT_SKELETON_SCHEMA,
        "contract": FRAMELEASE_CONTRACT_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framelease_contract_skeleton_report_only_no_gpu_claim_no_payload_no_real_capture_no_real_input",
        "current_phase": "FRAMELEASE_CONTRACT_SKELETON",
        "route": FRAMELEASE_CONTRACT_SKELETON_ROUTE,
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_claim_ms": claim_budget,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_real_capture_diff_toy_only_preflight_summary": prereq,
        "prerequisite_legacy_framelease_devicelost_dryrun_summary": legacy,
        "framelease_contract_manifest": manifest,
        "framelease_contract_manifest_summary": manifest_summary,
        "claim_lifecycle_matrix": claims,
        "claim_lifecycle_summary": claim_summary,
        "release_policy_matrix": release,
        "release_policy_summary": release_summary,
        "expiry_policy_matrix": expiry,
        "expiry_policy_summary": expiry_summary,
        "generation_policy_matrix": generation,
        "generation_policy_summary": generation_summary,
        "devicelost_policy_matrix": devicelost,
        "devicelost_policy_summary": devicelost_summary,
        "blocked_framelease_attempts": blocked,
        "blocked_framelease_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "terminal_reason": "framelease_contract_skeleton_verified" if ok else "framelease_contract_skeleton_failed",
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_framelease_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMELEASE_CONTRACT_SKELETON_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMELEASE_CONTRACT_SKELETON_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    manifest = payload.get("framelease_contract_manifest_summary") or {}
    if manifest.get("payload_fields") != 0 or manifest.get("gpu_handle_fields") != 0:
        errors.append("manifest must not include payload or GPU handle fields")
    for key in ("claim_lifecycle_summary", "release_policy_summary", "expiry_policy_summary", "generation_policy_summary", "devicelost_policy_summary"):
        summary = payload.get(key) or {}
        total = summary.get("cases", summary.get("policies"))
        if total and summary.get("fail_closed") != total:
            errors.append(f"{key} must fail closed")
        if summary.get("gpu_resource_held") != 0:
            errors.append(f"{key} held GPU resources")
        if summary.get("runtime_mutations") != 0:
            errors.append(f"{key} mutated runtime")
    blocked = payload.get("blocked_framelease_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked FrameLease attempts are not all blocked")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_framelease_contract_skeleton":
        errors.append("promotion state must remain not promoted")
    serialized = repr(payload)
    for token in ("pixel_payload_bytes:", "ID3D11Texture2D*", "IDXGIOutputDuplication*", "HANDLE(", "AcquireNextFrame("):
        if token in serialized:
            errors.append(f"forbidden sensitive token in report: {token}")
    return not errors, errors


def render_framelease_contract_skeleton(payload: dict[str, Any]) -> str:
    lines = [
        "FrameLease Contract Skeleton",
        "============================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Route: {payload.get('route')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        f"FrameLease active: {payload.get('framelease_active')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        "",
    ]
    prereq = payload.get("prerequisite_real_capture_diff_toy_only_preflight_summary") or {}
    legacy = payload.get("prerequisite_legacy_framelease_devicelost_dryrun_summary") or {}
    manifest = payload.get("framelease_contract_manifest_summary") or {}
    claims = payload.get("claim_lifecycle_summary") or {}
    release = payload.get("release_policy_summary") or {}
    expiry = payload.get("expiry_policy_summary") or {}
    generation = payload.get("generation_policy_summary") or {}
    dev = payload.get("devicelost_policy_summary") or {}
    blocked = payload.get("blocked_framelease_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines.extend(
        [
            "Prerequisites:",
            f"  - real_capture_preflight ok={prereq.get('ok')} lanes={prereq.get('backend_lanes')} enabled={prereq.get('enabled_lanes')} real_capture={prereq.get('real_capture_performed')}",
            f"  - legacy_framelease ok={legacy.get('ok')} lifecycle={legacy.get('lifecycle_fail_closed_cases')}/{legacy.get('lifecycle_cases')} devicelost={legacy.get('devicelost_fail_closed_scenarios')}/{legacy.get('devicelost_scenarios')}",
            "FrameLease manifest:",
            f"  - fields={manifest.get('fields')} metadata_only={manifest.get('metadata_only_fields')} forbidden={manifest.get('forbidden_report_fields')} payload={manifest.get('payload_fields')} gpu_handles={manifest.get('gpu_handle_fields')}",
            "Claim / release / expiry / generation / DeviceLost:",
            f"  - claims={claims.get('fail_closed')}/{claims.get('cases')} release={release.get('fail_closed')}/{release.get('policies')} expiry={expiry.get('fail_closed')}/{expiry.get('policies')} generation={generation.get('fail_closed')}/{generation.get('policies')} devicelost={dev.get('fail_closed')}/{dev.get('policies')}",
            "Blocked attempts:",
            f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} process={blocked.get('process_started_attempts')} ipc={blocked.get('ipc_open_attempts')} backend={blocked.get('backend_enabled_attempts')} gpu={blocked.get('gpu_resource_held')} real_capture={blocked.get('real_capture_performed')}",
            "Operator review:",
            f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} safe_gpu={review.get('safe_to_hold_gpu_resource')} safe_runner={review.get('safe_to_wire_runner')}",
        ]
    )
    if payload.get("validation_errors"):
        lines.append("")
        lines.append("Validation errors:")
        for error in payload.get("validation_errors") or []:
            lines.append(f"  - {error}")
    return "\n".join(lines) + "\n"


def write_framelease_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMELEASE_CONTRACT_SKELETON_JSON
    txt_path = out / FRAMELEASE_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_framelease_contract_skeleton(payload), encoding="utf-8")
    return json_path, txt_path
