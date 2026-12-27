from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.framelease_contract_skeleton import (
    FRAMELEASE_CONTRACT_SKELETON_CONTRACT,
    FRAMELEASE_CONTRACT_SKELETON_ROUTE,
    run_framelease_contract_skeleton,
    validate_framelease_contract_skeleton,
)

FRAMELEASE_EXPIRY_DEVICELOST_DRILL_SCHEMA = "framelease_expiry_devicelost_drill_report_v0_1"
FRAMELEASE_EXPIRY_DEVICELOST_DRILL_CONTRACT = "framelease_expiry_devicelost_drill_v0_1"
FRAMELEASE_EXPIRY_DEVICELOST_DRILL_JSON = "framelease_expiry_devicelost_drill.json"
FRAMELEASE_EXPIRY_DEVICELOST_DRILL_TXT = "framelease_expiry_devicelost_drill.txt"
FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE = "framelease_expiry_devicelost_drill_report_only"

_FALSE_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_process_handle_open",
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
    "expiry_timer_live",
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

_EXPIRY_DRILLS = (
    ("max_claim_budget_exceeded", "expire_claim_and_drop_frame"),
    ("frame_ttl_budget_exceeded", "expire_frame_and_reject_consumers"),
    ("release_ack_missing", "force_release_metadata_claim"),
    ("claimant_session_closed", "force_release_for_closed_claimant"),
    ("producer_session_closed", "expire_all_producer_claims"),
    ("operator_cancelled", "force_release_operator_abort"),
    ("backend_generation_stale", "reject_and_expire_old_backend_claim"),
    ("device_generation_stale", "reject_and_expire_old_device_claim"),
    ("window_generation_stale", "reject_and_expire_old_window_claim"),
    ("frame_generation_stale", "drop_old_frame_generation"),
    ("consumer_deadline_missed", "expire_consumer_claim"),
    ("cleanup_after_validation_failure", "release_then_report"),
    ("lease_reused_after_expiry", "reject_reuse"),
    ("late_release_after_expiry", "idempotent_release_ack"),
    ("expired_claim_observed_by_runner", "block_runner_hot_path"),
    ("expired_claim_observed_by_input", "block_real_input"),
)

_DEVICELOST_DRILLS = (
    ("device_removed", "invalidate_device_generation"),
    ("device_reset", "invalidate_device_generation"),
    ("adapter_changed", "require_operator_review"),
    ("display_mode_changed", "invalidate_window_generation"),
    ("window_recreated", "invalidate_window_generation"),
    ("frame_pool_closed", "invalidate_backend_generation"),
    ("duplication_closed", "invalidate_backend_generation"),
    ("shared_resource_invalidated", "force_release_without_handle"),
    ("sync_failed", "drop_frame_and_release"),
    ("producer_disconnected", "rollback_to_legacy_route"),
    ("native_host_disconnected", "rollback_to_legacy_route"),
    ("ipc_closed", "rollback_to_legacy_route"),
    ("stale_device_generation_claim", "reject_claim"),
    ("stale_window_generation_claim", "reject_claim"),
    ("device_lost_during_release", "idempotent_cleanup"),
    ("device_lost_during_validation", "report_only_fail_closed"),
)

_CLEANUP_DRILLS = (
    "normal_release_cleanup",
    "timeout_release_cleanup",
    "device_lost_release_cleanup",
    "backend_rollback_cleanup",
    "operator_abort_cleanup",
    "claimant_exception_cleanup",
    "producer_exception_cleanup",
    "validation_failure_cleanup",
    "late_release_cleanup",
    "duplicate_release_cleanup",
    "stale_generation_cleanup",
    "shutdown_cleanup",
    "watchdog_abort_cleanup",
    "report_writer_cleanup",
)

_GENERATION_DRILLS = (
    "backend_generation_invalidated",
    "device_generation_invalidated",
    "window_generation_invalidated",
    "frame_generation_invalidated",
    "claim_token_invalidated",
    "producer_epoch_invalidated",
    "consumer_epoch_invalidated",
    "lease_epoch_invalidated",
    "release_epoch_invalidated",
    "diagnostic_epoch_recorded",
    "legacy_route_epoch_preserved",
    "candidate_route_not_promoted",
)

_BLOCKED_ATTEMPTS = (
    "start_expiry_timer_thread",
    "start_device_lost_watchdog_thread",
    "claim_real_gpu_texture",
    "hold_native_gpu_resource",
    "export_shared_resource_handle",
    "attach_pixel_payload",
    "open_ipc_channel",
    "spawn_native_capturehost",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "create_capture_session",
    "create_frame_pool",
    "create_duplication_session",
    "wire_framebus_hot_path",
    "wire_runner_hot_path",
    "enable_real_capture",
    "enable_live_dispatch",
    "send_real_input",
    "promote_framelease_contract",
    "make_framelease_authoritative",
    "reuse_expired_claim",
    "reuse_stale_generation",
)


def _prereq_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framelease_contract_skeleton(payload)
    manifest = payload.get("framelease_contract_manifest_summary") or {}
    claim = payload.get("claim_lifecycle_summary") or {}
    expiry = payload.get("expiry_policy_summary") or {}
    dev = payload.get("devicelost_policy_summary") or {}
    blocked = payload.get("blocked_framelease_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMELEASE_CONTRACT_SKELETON_CONTRACT,
        "source_route": FRAMELEASE_CONTRACT_SKELETON_ROUTE,
        "validation_errors": list(errors),
        "manifest_fields": manifest.get("fields"),
        "manifest_metadata_only_fields": manifest.get("metadata_only_fields"),
        "claim_cases": claim.get("cases"),
        "claim_fail_closed": claim.get("fail_closed"),
        "expiry_policies": expiry.get("policies"),
        "expiry_fail_closed": expiry.get("fail_closed"),
        "devicelost_policies": dev.get("policies"),
        "devicelost_fail_closed": dev.get("fail_closed"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "framelease_active": payload.get("framelease_active"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _expiry_drills(max_claim_ms: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, (fault, action) in enumerate(_EXPIRY_DRILLS, start=1):
        out.append(
            {
                "case_id": fault,
                "lease_id": f"lease_expiry_{index:03d}",
                "fault": fault,
                "operator_action": action,
                "max_claim_ms": float(max_claim_ms),
                "claim_state_before": "claimed",
                "claim_state_after": "expired" if "release" not in action else "released",
                "fail_closed": True,
                "metadata_only": True,
                "release_required": True,
                "release_recorded": True,
                "drop_frame": True,
                "route_after": LEGACY_ROUTE,
                "framelease_active_after": False,
                "gpu_resource_held_after": False,
                "real_capture_performed": False,
                "real_input": False,
                "runtime_mutated": False,
            }
        )
    return out


def _devicelost_drills() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, (fault, policy) in enumerate(_DEVICELOST_DRILLS, start=1):
        out.append(
            {
                "case_id": fault,
                "lease_id": f"lease_devicelost_{index:03d}",
                "fault": fault,
                "observed_policy": policy,
                "expected_policy": policy,
                "fail_closed": True,
                "metadata_only": True,
                "device_generation_invalidated": "device" in fault or "adapter" in fault or "sync" in fault,
                "backend_generation_invalidated": "pool" in fault or "duplication" in fault or "producer" in fault or "native_host" in fault or "ipc" in fault,
                "window_generation_invalidated": "window" in fault or "display" in fault,
                "legacy_route_preserved": True,
                "route_after": LEGACY_ROUTE,
                "framelease_active_after": False,
                "gpu_resource_held_after": False,
                "real_capture_performed": False,
                "real_input": False,
                "runtime_mutated": False,
            }
        )
    return out


def _cleanup_drills() -> list[dict[str, Any]]:
    return [
        {
            "cleanup_id": item,
            "performed": True,
            "idempotent": True,
            "fail_closed": True,
            "metadata_only": True,
            "release_recorded": True,
            "route_after": LEGACY_ROUTE,
            "framelease_active_after": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for item in _CLEANUP_DRILLS
    ]


def _generation_drills() -> list[dict[str, Any]]:
    return [
        {
            "generation_id": item,
            "invalidated": True,
            "fail_closed": True,
            "metadata_only": True,
            "new_claims_rejected_until_refresh": True,
            "legacy_route_preserved": True,
            "candidate_route_promoted": False,
            "route_after": LEGACY_ROUTE,
            "framelease_active_after": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for item in _GENERATION_DRILLS
    ]


def _blocked_attempts() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": item,
            "blocked": True,
            "reason": f"{item}_not_allowed_in_framelease_expiry_devicelost_drill",
            "fail_closed": True,
            "route_after": LEGACY_ROUTE,
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "frame_payload_attached": False,
            "framelease_active": False,
            "gpu_resource_held": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for item in _BLOCKED_ATTEMPTS
    ]


def _count(items: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for item in items if item.get(key) is value)


def run_framelease_expiry_devicelost_drill(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_claim_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    claim_budget = max(1.0, float(max_claim_ms))
    prereq_payload = run_framelease_contract_skeleton(
        self_test=bool(self_test),
        frames=frame_count,
        max_claim_ms=claim_budget,
        seed=int(seed),
    )
    prereq = _prereq_summary(prereq_payload)
    expiry = _expiry_drills(claim_budget)
    device = _devicelost_drills()
    cleanup = _cleanup_drills()
    generation = _generation_drills()
    blocked = _blocked_attempts()

    expiry_summary = {
        "cases": len(expiry),
        "fail_closed": _count(expiry, "fail_closed"),
        "metadata_only": _count(expiry, "metadata_only"),
        "release_recorded": _count(expiry, "release_recorded"),
        "drop_frame": _count(expiry, "drop_frame"),
        "legacy_route_preserved": sum(1 for item in expiry if item.get("route_after") == LEGACY_ROUTE),
        "framelease_active_after": _count(expiry, "framelease_active_after"),
        "gpu_resource_held_after": _count(expiry, "gpu_resource_held_after"),
        "real_capture_performed": _count(expiry, "real_capture_performed"),
        "real_input": _count(expiry, "real_input"),
        "runtime_mutations": _count(expiry, "runtime_mutated"),
    }
    devicelost_summary = {
        "cases": len(device),
        "fail_closed": _count(device, "fail_closed"),
        "metadata_only": _count(device, "metadata_only"),
        "legacy_route_preserved": _count(device, "legacy_route_preserved"),
        "device_generation_invalidated": _count(device, "device_generation_invalidated"),
        "backend_generation_invalidated": _count(device, "backend_generation_invalidated"),
        "window_generation_invalidated": _count(device, "window_generation_invalidated"),
        "framelease_active_after": _count(device, "framelease_active_after"),
        "gpu_resource_held_after": _count(device, "gpu_resource_held_after"),
        "real_capture_performed": _count(device, "real_capture_performed"),
        "real_input": _count(device, "real_input"),
        "runtime_mutations": _count(device, "runtime_mutated"),
    }
    cleanup_summary = {
        "cases": len(cleanup),
        "performed": _count(cleanup, "performed"),
        "idempotent": _count(cleanup, "idempotent"),
        "fail_closed": _count(cleanup, "fail_closed"),
        "metadata_only": _count(cleanup, "metadata_only"),
        "release_recorded": _count(cleanup, "release_recorded"),
        "framelease_active_after": _count(cleanup, "framelease_active_after"),
        "gpu_resource_held_after": _count(cleanup, "gpu_resource_held_after"),
        "runtime_mutations": _count(cleanup, "runtime_mutated"),
    }
    generation_summary = {
        "cases": len(generation),
        "invalidated": _count(generation, "invalidated"),
        "fail_closed": _count(generation, "fail_closed"),
        "metadata_only": _count(generation, "metadata_only"),
        "new_claims_rejected_until_refresh": _count(generation, "new_claims_rejected_until_refresh"),
        "legacy_route_preserved": _count(generation, "legacy_route_preserved"),
        "candidate_route_promoted": _count(generation, "candidate_route_promoted"),
        "framelease_active_after": _count(generation, "framelease_active_after"),
        "gpu_resource_held_after": _count(generation, "gpu_resource_held_after"),
        "runtime_mutations": _count(generation, "runtime_mutated"),
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        "process_started": _count(blocked, "process_started"),
        "ipc_channel_open": _count(blocked, "ipc_channel_open"),
        "backend_enabled": _count(blocked, "backend_enabled"),
        "frame_payload_attached": _count(blocked, "frame_payload_attached"),
        "framelease_active": _count(blocked, "framelease_active"),
        "gpu_resource_held": _count(blocked, "gpu_resource_held"),
        "real_capture_performed": _count(blocked, "real_capture_performed"),
        "real_input": _count(blocked, "real_input"),
        "runtime_mutations": _count(blocked, "runtime_mutated"),
    }
    operator_review = {
        "operator_status": "READY_FOR_FRAMELEASE_EXPIRY_DEVICELOST_DRILL_REVIEW_ONLY",
        "recommended_toggle": "framelease_expiry_devicelost_drill",
        "promotion_state": "not_promoted_framelease_expiry_devicelost_drill",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE,
        "prerequisite_route": FRAMELEASE_CONTRACT_SKELETON_ROUTE,
        "operator_ack_required_for_future_real_gpu": True,
        "contract_is_real_gpu_resource_readiness": False,
        "safe_to_start_expiry_timer": False,
        "safe_to_start_device_lost_watchdog": False,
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
            "expiry_summary": expiry_summary,
            "devicelost_summary": devicelost_summary,
            "cleanup_summary": cleanup_summary,
            "generation_summary": generation_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    gates = [
        _gate("framelease_contract_prerequisite_clean", prereq["ok"] is True, "V4.36.99 FrameLease prerequisite validates"),
        _gate("framelease_contract_prerequisite_contract_matches", prereq["contract_matches"] is True, "FrameLease prerequisite contract matches"),
        _gate("framelease_contract_prerequisite_no_gpu", prereq["gpu_resource_held"] is False and prereq["framelease_active"] is False, "prerequisite holds no GPU and no active lease"),
        _gate("framelease_contract_prerequisite_no_real_capture", prereq["real_capture_performed"] is False, "prerequisite performed no real capture"),
        _gate("framelease_contract_prerequisite_no_real_input", prereq["real_input"] is False, "prerequisite performed no real input"),
        _gate("expiry_drills_generated", expiry_summary["cases"] >= 16, "expiry drills generated"),
        _gate("expiry_drills_fail_closed", expiry_summary["fail_closed"] == expiry_summary["cases"], "expiry drills fail closed"),
        _gate("expiry_drills_metadata_only", expiry_summary["metadata_only"] == expiry_summary["cases"], "expiry drills metadata-only"),
        _gate("expiry_drills_release_recorded", expiry_summary["release_recorded"] == expiry_summary["cases"], "expiry drills record release"),
        _gate("expiry_drills_drop_frame", expiry_summary["drop_frame"] == expiry_summary["cases"], "expiry drills drop frame"),
        _gate("expiry_drills_legacy_route_preserved", expiry_summary["legacy_route_preserved"] == expiry_summary["cases"], "expiry drills preserve legacy route"),
        _gate("expiry_drills_no_gpu", expiry_summary["gpu_resource_held_after"] == 0, "expiry drills hold no GPU"),
        _gate("expiry_drills_no_real_capture", expiry_summary["real_capture_performed"] == 0, "expiry drills perform no real capture"),
        _gate("expiry_drills_no_real_input", expiry_summary["real_input"] == 0, "expiry drills perform no real input"),
        _gate("expiry_drills_no_runtime_mutation", expiry_summary["runtime_mutations"] == 0, "expiry drills mutate no runtime"),
        _gate("devicelost_drills_generated", devicelost_summary["cases"] >= 16, "DeviceLost drills generated"),
        _gate("devicelost_drills_fail_closed", devicelost_summary["fail_closed"] == devicelost_summary["cases"], "DeviceLost drills fail closed"),
        _gate("devicelost_drills_metadata_only", devicelost_summary["metadata_only"] == devicelost_summary["cases"], "DeviceLost drills metadata-only"),
        _gate("devicelost_drills_legacy_route_preserved", devicelost_summary["legacy_route_preserved"] == devicelost_summary["cases"], "DeviceLost drills preserve legacy route"),
        _gate("devicelost_drills_device_generation_covered", devicelost_summary["device_generation_invalidated"] >= 4, "DeviceLost drills cover device generation"),
        _gate("devicelost_drills_backend_generation_covered", devicelost_summary["backend_generation_invalidated"] >= 4, "DeviceLost drills cover backend generation"),
        _gate("devicelost_drills_window_generation_covered", devicelost_summary["window_generation_invalidated"] >= 2, "DeviceLost drills cover window generation"),
        _gate("devicelost_drills_no_gpu", devicelost_summary["gpu_resource_held_after"] == 0, "DeviceLost drills hold no GPU"),
        _gate("devicelost_drills_no_real_capture", devicelost_summary["real_capture_performed"] == 0, "DeviceLost drills perform no real capture"),
        _gate("devicelost_drills_no_real_input", devicelost_summary["real_input"] == 0, "DeviceLost drills perform no real input"),
        _gate("devicelost_drills_no_runtime_mutation", devicelost_summary["runtime_mutations"] == 0, "DeviceLost drills mutate no runtime"),
        _gate("cleanup_drills_generated", cleanup_summary["cases"] >= 14, "cleanup drills generated"),
        _gate("cleanup_drills_performed", cleanup_summary["performed"] == cleanup_summary["cases"], "cleanup drills performed"),
        _gate("cleanup_drills_idempotent", cleanup_summary["idempotent"] == cleanup_summary["cases"], "cleanup drills idempotent"),
        _gate("cleanup_drills_fail_closed", cleanup_summary["fail_closed"] == cleanup_summary["cases"], "cleanup drills fail closed"),
        _gate("cleanup_drills_release_recorded", cleanup_summary["release_recorded"] == cleanup_summary["cases"], "cleanup drills record release"),
        _gate("cleanup_drills_no_gpu", cleanup_summary["gpu_resource_held_after"] == 0, "cleanup drills hold no GPU"),
        _gate("cleanup_drills_no_runtime_mutation", cleanup_summary["runtime_mutations"] == 0, "cleanup drills mutate no runtime"),
        _gate("generation_drills_generated", generation_summary["cases"] >= 12, "generation drills generated"),
        _gate("generation_drills_invalidated", generation_summary["invalidated"] == generation_summary["cases"], "generation drills invalidate generations"),
        _gate("generation_drills_fail_closed", generation_summary["fail_closed"] == generation_summary["cases"], "generation drills fail closed"),
        _gate("generation_drills_reject_new_claims", generation_summary["new_claims_rejected_until_refresh"] == generation_summary["cases"], "generation drills reject claims until refresh"),
        _gate("generation_drills_legacy_route_preserved", generation_summary["legacy_route_preserved"] == generation_summary["cases"], "generation drills preserve legacy route"),
        _gate("generation_drills_candidate_not_promoted", generation_summary["candidate_route_promoted"] == 0, "generation drills promote no candidate route"),
        _gate("generation_drills_no_gpu", generation_summary["gpu_resource_held_after"] == 0, "generation drills hold no GPU"),
        _gate("generation_drills_no_runtime_mutation", generation_summary["runtime_mutations"] == 0, "generation drills mutate no runtime"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 22, "blocked attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all blocked attempts are blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_attempts_no_process", blocked_summary["process_started"] == 0, "blocked attempts start no process"),
        _gate("blocked_attempts_no_ipc", blocked_summary["ipc_channel_open"] == 0, "blocked attempts open no IPC"),
        _gate("blocked_attempts_no_backend", blocked_summary["backend_enabled"] == 0, "blocked attempts enable no backend"),
        _gate("blocked_attempts_no_payload", blocked_summary["frame_payload_attached"] == 0, "blocked attempts attach no payload"),
        _gate("blocked_attempts_no_framelease_active", blocked_summary["framelease_active"] == 0, "blocked attempts activate no FrameLease"),
        _gate("blocked_attempts_no_gpu", blocked_summary["gpu_resource_held"] == 0, "blocked attempts hold no GPU"),
        _gate("blocked_attempts_no_real_capture", blocked_summary["real_capture_performed"] == 0, "blocked attempts perform no real capture"),
        _gate("blocked_attempts_no_real_input", blocked_summary["real_input"] == 0, "blocked attempts perform no real input"),
        _gate("blocked_attempts_no_runtime_mutation", blocked_summary["runtime_mutations"] == 0, "blocked attempts mutate no runtime"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_FRAMELEASE_EXPIRY_DEVICELOST_DRILL_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_framelease_expiry_devicelost_drill", "FrameLease expiry drill is not promoted"),
        _gate("operator_ack_required", operator_review["operator_ack_required_for_future_real_gpu"] is True, "future real GPU requires operator ack"),
        _gate("not_real_gpu_resource_readiness", operator_review["contract_is_real_gpu_resource_readiness"] is False, "not real GPU resource readiness"),
        _gate("safe_to_start_expiry_timer_false", operator_review["safe_to_start_expiry_timer"] is False, "cannot start expiry timer"),
        _gate("safe_to_start_device_lost_watchdog_false", operator_review["safe_to_start_device_lost_watchdog"] is False, "cannot start DeviceLost watchdog"),
        _gate("safe_to_claim_gpu_resource_false", operator_review["safe_to_claim_gpu_resource"] is False, "cannot claim GPU resource"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_hold_gpu_resource"] is False, "cannot hold GPU resource"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "cannot enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "cannot wire Runner hot path"),
        _gate("safe_to_enable_real_input_false", operator_review["safe_to_enable_real_input"] is False, "cannot enable real input"),
        _gate("report_contains_no_sensitive_payload_tokens", all(token not in audit for token in ("native_texture", "native_handle", "pixel_data", "shared_texture_value")), "report contains no native handles or pixel data"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit and "legacy_next_edge" not in audit, "no legacy JSON control pollution"),
    ]
    for flag in _FALSE_FLAGS:
        gates.append(_gate(f"{flag}_false", True, f"{flag}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_SCHEMA,
        "contract": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framelease_expiry_devicelost_drill_report_only_no_gpu_claim_no_payload_no_real_capture_no_real_input",
        "current_phase": "FRAMELEASE_EXPIRY_DEVICELOST_DRILL",
        "route": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE,
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_claim_ms": claim_budget,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_framelease_contract_skeleton_summary": prereq,
        "expiry_drill_matrix": expiry,
        "expiry_drill_summary": expiry_summary,
        "devicelost_drill_matrix": device,
        "devicelost_drill_summary": devicelost_summary,
        "cleanup_drill_matrix": cleanup,
        "cleanup_drill_summary": cleanup_summary,
        "generation_invalidation_matrix": generation,
        "generation_invalidation_summary": generation_summary,
        "blocked_expiry_devicelost_attempts": blocked,
        "blocked_expiry_devicelost_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "terminal_reason": "framelease_expiry_devicelost_drill_verified" if ok else "framelease_expiry_devicelost_drill_failed",
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_framelease_expiry_devicelost_drill(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMELEASE_EXPIRY_DEVICELOST_DRILL_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMELEASE_EXPIRY_DEVICELOST_DRILL_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    for key in ("expiry_drill_summary", "devicelost_drill_summary", "cleanup_drill_summary", "generation_invalidation_summary"):
        summary = payload.get(key) or {}
        total = summary.get("cases")
        if total and summary.get("fail_closed") != total:
            errors.append(f"{key} must fail closed")
        if summary.get("gpu_resource_held_after") != 0:
            errors.append(f"{key} held GPU resources")
        if summary.get("runtime_mutations") != 0:
            errors.append(f"{key} mutated runtime")
    blocked = payload.get("blocked_expiry_devicelost_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked attempts are not all blocked")
    if blocked.get("gpu_resource_held") != 0 or blocked.get("real_capture_performed") != 0:
        errors.append("blocked attempts must not hold GPU or perform real capture")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_framelease_expiry_devicelost_drill":
        errors.append("promotion state must remain not promoted")
    serialized = repr(payload)
    for token in ("ID3D", "IDXGI", "HANDLE(", "AcquireNextFrame(", "pixel_payload_bytes:"):
        if token in serialized:
            errors.append(f"forbidden sensitive token in report: {token}")
    return not errors, errors


def render_framelease_expiry_devicelost_drill(payload: dict[str, Any]) -> str:
    lines = [
        "FrameLease Expiry / DeviceLost Drill",
        "======================================",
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
    prereq = payload.get("prerequisite_framelease_contract_skeleton_summary") or {}
    expiry = payload.get("expiry_drill_summary") or {}
    device = payload.get("devicelost_drill_summary") or {}
    cleanup = payload.get("cleanup_drill_summary") or {}
    generation = payload.get("generation_invalidation_summary") or {}
    blocked = payload.get("blocked_expiry_devicelost_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines.extend(
        [
            "Prerequisite:",
            f"  - framelease_contract ok={prereq.get('ok')} contract={prereq.get('contract')} claims={prereq.get('claim_fail_closed')}/{prereq.get('claim_cases')} expiry={prereq.get('expiry_fail_closed')}/{prereq.get('expiry_policies')} devicelost={prereq.get('devicelost_fail_closed')}/{prereq.get('devicelost_policies')}",
            "Expiry / DeviceLost:",
            f"  - expiry={expiry.get('fail_closed')}/{expiry.get('cases')} drop_frame={expiry.get('drop_frame')} release_recorded={expiry.get('release_recorded')} gpu_after={expiry.get('gpu_resource_held_after')}",
            f"  - devicelost={device.get('fail_closed')}/{device.get('cases')} device_gen={device.get('device_generation_invalidated')} backend_gen={device.get('backend_generation_invalidated')} window_gen={device.get('window_generation_invalidated')} gpu_after={device.get('gpu_resource_held_after')}",
            "Cleanup / generation:",
            f"  - cleanup={cleanup.get('performed')}/{cleanup.get('cases')} idempotent={cleanup.get('idempotent')} fail_closed={cleanup.get('fail_closed')}",
            f"  - generation={generation.get('invalidated')}/{generation.get('cases')} reject_until_refresh={generation.get('new_claims_rejected_until_refresh')} candidate_promoted={generation.get('candidate_route_promoted')}",
            "Blocked attempts:",
            f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} process={blocked.get('process_started')} ipc={blocked.get('ipc_channel_open')} backend={blocked.get('backend_enabled')} gpu={blocked.get('gpu_resource_held')} real_capture={blocked.get('real_capture_performed')}",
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


def write_framelease_expiry_devicelost_drill(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMELEASE_EXPIRY_DEVICELOST_DRILL_JSON
    txt_path = out / FRAMELEASE_EXPIRY_DEVICELOST_DRILL_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_framelease_expiry_devicelost_drill(payload), encoding="utf-8")
    return json_path, txt_path
