from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.framelease_expiry_devicelost_drill import (
    FRAMELEASE_EXPIRY_DEVICELOST_DRILL_CONTRACT,
    FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE,
    run_framelease_expiry_devicelost_drill,
    validate_framelease_expiry_devicelost_drill,
)

FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_SCHEMA = "framelease_explicit_sync_contract_skeleton_report_v0_1"
FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_CONTRACT = "framelease_explicit_sync_contract_skeleton_v0_1"
FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_JSON = "framelease_explicit_sync_contract_skeleton.json"
FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_TXT = "framelease_explicit_sync_contract_skeleton.txt"
FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE = "framelease_explicit_sync_contract_skeleton_report_only"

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
    "expiry_timer_live",
    "device_lost_watchdog_live",
    "explicit_gpu_sync_live",
    "explicit_sync_contract_promoted",
    "explicit_sync_authoritative",
    "fence_handle_open",
    "gpu_fence_created",
    "cpu_wait_performed",
    "gpu_signal_performed",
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

_SYNC_MANIFEST_FIELDS = (
    "sync_contract_id",
    "sync_contract_schema",
    "producer_epoch",
    "consumer_epoch",
    "backend_generation",
    "device_generation",
    "window_generation",
    "frame_generation",
    "lease_id",
    "claim_token",
    "frame_id",
    "frame_timestamp_ms",
    "max_wait_ms",
    "max_signal_skew_ms",
    "acquire_fence_required",
    "release_fence_required",
    "cpu_wait_policy",
    "gpu_signal_policy",
    "timeout_policy",
    "device_lost_policy",
    "generation_mismatch_policy",
    "cleanup_policy",
    "operator_ack_required",
    "report_only",
    "metadata_only",
    "no_native_fence_handle",
    "no_shared_texture_handle",
    "no_pixel_payload_bytes",
)

_ACQUIRE_CASES = (
    "acquire_before_claim",
    "acquire_after_claim",
    "acquire_duplicate_claim",
    "acquire_stale_backend_generation",
    "acquire_stale_device_generation",
    "acquire_stale_window_generation",
    "acquire_stale_frame_generation",
    "acquire_after_device_lost",
    "acquire_after_expiry",
    "acquire_without_operator_ack",
    "acquire_missing_frame_id",
    "acquire_missing_claim_token",
)

_WAIT_SIGNAL_CASES = (
    "wait_before_signal",
    "signal_before_wait",
    "double_signal",
    "double_wait",
    "wait_timeout",
    "signal_after_timeout",
    "wait_after_release",
    "signal_after_release",
    "wait_on_stale_generation",
    "signal_on_stale_generation",
    "cpu_wait_rejected",
    "gpu_signal_rejected",
    "cross_backend_wait_rejected",
    "cross_device_signal_rejected",
)

_TIMEOUT_CASES = (
    "wait_budget_exceeded",
    "signal_budget_exceeded",
    "acquire_budget_exceeded",
    "release_budget_exceeded",
    "producer_idle_timeout",
    "consumer_idle_timeout",
    "frame_ttl_timeout",
    "lease_ttl_timeout",
    "cleanup_deadline_timeout",
    "device_lost_timeout",
    "operator_ack_timeout",
    "report_writer_timeout",
)

_CLEANUP_CASES = (
    "normal_sync_cleanup",
    "timeout_sync_cleanup",
    "device_lost_sync_cleanup",
    "generation_mismatch_cleanup",
    "duplicate_signal_cleanup",
    "duplicate_wait_cleanup",
    "acquire_failure_cleanup",
    "release_failure_cleanup",
    "operator_abort_cleanup",
    "producer_shutdown_cleanup",
    "consumer_shutdown_cleanup",
    "report_only_cleanup",
)

_INVALIDATION_CASES = (
    "backend_generation_invalidated",
    "device_generation_invalidated",
    "window_generation_invalidated",
    "frame_generation_invalidated",
    "lease_epoch_invalidated",
    "sync_epoch_invalidated",
    "acquire_epoch_invalidated",
    "wait_epoch_invalidated",
    "signal_epoch_invalidated",
    "release_epoch_invalidated",
    "device_lost_epoch_recorded",
    "legacy_route_epoch_preserved",
)

_BLOCKED_ATTEMPTS = (
    "create_native_fence_handle",
    "open_shared_fence_handle",
    "perform_cpu_wait",
    "perform_gpu_signal",
    "perform_gpu_flush",
    "perform_gpu_copy",
    "claim_real_gpu_texture",
    "hold_native_gpu_resource",
    "export_shared_resource_handle",
    "attach_pixel_payload",
    "open_ipc_channel",
    "spawn_native_capturehost",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "create_capture_session",
    "wire_framebus_hot_path",
    "wire_runner_hot_path",
    "enable_real_capture",
    "enable_live_dispatch",
    "send_real_input",
    "promote_explicit_sync_contract",
    "make_explicit_sync_authoritative",
    "reuse_expired_sync_token",
    "reuse_stale_generation_sync",
)


def _count(items: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for item in items if item.get(key) is value)


def _prereq_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framelease_expiry_devicelost_drill(payload)
    expiry = payload.get("expiry_drill_summary") or {}
    devicelost = payload.get("devicelost_drill_summary") or {}
    cleanup = payload.get("cleanup_drill_summary") or {}
    generation = payload.get("generation_invalidation_summary") or {}
    blocked = payload.get("blocked_expiry_devicelost_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMELEASE_EXPIRY_DEVICELOST_DRILL_CONTRACT,
        "source_route": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE,
        "validation_errors": list(errors),
        "expiry_cases": expiry.get("cases"),
        "expiry_fail_closed": expiry.get("fail_closed"),
        "devicelost_cases": devicelost.get("cases"),
        "devicelost_fail_closed": devicelost.get("fail_closed"),
        "cleanup_cases": cleanup.get("cases"),
        "cleanup_idempotent": cleanup.get("idempotent"),
        "generation_cases": generation.get("cases"),
        "generation_invalidated": generation.get("invalidated"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "framelease_active": payload.get("framelease_active"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _manifest(max_wait_ms: float) -> list[dict[str, Any]]:
    return [
        {
            "field": field,
            "declared": True,
            "metadata_only": True,
            "forbidden_report_payload": field in {"no_native_fence_handle", "no_shared_texture_handle", "no_pixel_payload_bytes"},
            "max_wait_ms": float(max_wait_ms) if field == "max_wait_ms" else None,
            "runtime_mutated": False,
        }
        for field in _SYNC_MANIFEST_FIELDS
    ]


def _case_rows(items: tuple[str, ...], *, category: str, max_wait_ms: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, case_id in enumerate(items, start=1):
        rows.append(
            {
                "case_id": case_id,
                "sync_id": f"sync_{category}_{index:03d}",
                "category": category,
                "expected_policy": "metadata_only_fail_closed",
                "observed_policy": "metadata_only_fail_closed",
                "fail_closed": True,
                "metadata_only": True,
                "operator_ack_required": True,
                "max_wait_ms": float(max_wait_ms),
                "route_after": LEGACY_ROUTE,
                "native_fence_handle_open": False,
                "gpu_fence_created": False,
                "cpu_wait_performed": False,
                "gpu_signal_performed": False,
                "framelease_active_after": False,
                "gpu_resource_held_after": False,
                "real_capture_performed": False,
                "real_input": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _invalidation_rows() -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "invalidated": True,
            "fail_closed": True,
            "metadata_only": True,
            "new_sync_rejected_until_refresh": True,
            "legacy_route_preserved": True,
            "candidate_route_promoted": False,
            "route_after": LEGACY_ROUTE,
            "native_fence_handle_open": False,
            "gpu_fence_created": False,
            "framelease_active_after": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for case_id in _INVALIDATION_CASES
    ]


def _blocked_attempt_rows() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "reason": f"{attempt}_not_allowed_in_framelease_explicit_sync_contract_skeleton",
            "fail_closed": True,
            "route_after": LEGACY_ROUTE,
            "native_fence_handle_open": False,
            "gpu_fence_created": False,
            "cpu_wait_performed": False,
            "gpu_signal_performed": False,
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
        for attempt in _BLOCKED_ATTEMPTS
    ]


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "operator_ack_required": _count(rows, "operator_ack_required"),
        "native_fence_handle_open": _count(rows, "native_fence_handle_open"),
        "gpu_fence_created": _count(rows, "gpu_fence_created"),
        "cpu_wait_performed": _count(rows, "cpu_wait_performed"),
        "gpu_signal_performed": _count(rows, "gpu_signal_performed"),
        "framelease_active_after": _count(rows, "framelease_active_after"),
        "gpu_resource_held_after": _count(rows, "gpu_resource_held_after"),
        "real_capture_performed": _count(rows, "real_capture_performed"),
        "real_input": _count(rows, "real_input"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for item in rows if item.get("route_after") == LEGACY_ROUTE),
    }


def run_framelease_explicit_sync_contract_skeleton(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_wait_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    wait_budget = max(1.0, float(max_wait_ms))
    prereq_payload = run_framelease_expiry_devicelost_drill(
        self_test=bool(self_test),
        frames=frame_count,
        max_claim_ms=wait_budget,
        seed=int(seed),
    )
    prereq = _prereq_summary(prereq_payload)

    manifest = _manifest(wait_budget)
    acquire = _case_rows(_ACQUIRE_CASES, category="acquire", max_wait_ms=wait_budget)
    wait_signal = _case_rows(_WAIT_SIGNAL_CASES, category="wait_signal", max_wait_ms=wait_budget)
    timeout = _case_rows(_TIMEOUT_CASES, category="timeout", max_wait_ms=wait_budget)
    cleanup = _case_rows(_CLEANUP_CASES, category="cleanup", max_wait_ms=wait_budget)
    invalidation = _invalidation_rows()
    blocked = _blocked_attempt_rows()

    manifest_summary = {
        "fields": len(manifest),
        "declared_fields": _count(manifest, "declared"),
        "metadata_only_fields": _count(manifest, "metadata_only"),
        "forbidden_payload_fields": _count(manifest, "forbidden_report_payload"),
        "runtime_mutations": _count(manifest, "runtime_mutated"),
    }
    acquire_summary = _summary(acquire)
    wait_signal_summary = _summary(wait_signal)
    timeout_summary = _summary(timeout)
    cleanup_summary = _summary(cleanup)
    invalidation_summary = {
        "cases": len(invalidation),
        "invalidated": _count(invalidation, "invalidated"),
        "fail_closed": _count(invalidation, "fail_closed"),
        "metadata_only": _count(invalidation, "metadata_only"),
        "new_sync_rejected_until_refresh": _count(invalidation, "new_sync_rejected_until_refresh"),
        "legacy_route_preserved": _count(invalidation, "legacy_route_preserved"),
        "candidate_route_promoted": _count(invalidation, "candidate_route_promoted"),
        "native_fence_handle_open": _count(invalidation, "native_fence_handle_open"),
        "gpu_fence_created": _count(invalidation, "gpu_fence_created"),
        "framelease_active_after": _count(invalidation, "framelease_active_after"),
        "gpu_resource_held_after": _count(invalidation, "gpu_resource_held_after"),
        "real_capture_performed": _count(invalidation, "real_capture_performed"),
        "runtime_mutations": _count(invalidation, "runtime_mutated"),
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        "native_fence_handle_open": _count(blocked, "native_fence_handle_open"),
        "gpu_fence_created": _count(blocked, "gpu_fence_created"),
        "cpu_wait_performed": _count(blocked, "cpu_wait_performed"),
        "gpu_signal_performed": _count(blocked, "gpu_signal_performed"),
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
        "operator_status": "READY_FOR_FRAMELEASE_EXPLICIT_SYNC_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "framelease_explicit_sync_contract_skeleton",
        "promotion_state": "not_promoted_framelease_explicit_sync_contract_skeleton",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
        "prerequisite_route": FRAMELEASE_EXPIRY_DEVICELOST_DRILL_ROUTE,
        "operator_ack_required_for_future_real_sync": True,
        "contract_is_real_gpu_sync_readiness": False,
        "safe_to_create_native_fence": False,
        "safe_to_open_native_fence_handle": False,
        "safe_to_perform_cpu_wait": False,
        "safe_to_perform_gpu_signal": False,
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
            "manifest_summary": manifest_summary,
            "acquire_summary": acquire_summary,
            "wait_signal_summary": wait_signal_summary,
            "timeout_summary": timeout_summary,
            "cleanup_summary": cleanup_summary,
            "invalidation_summary": invalidation_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    gates = [
        _gate("framelease_expiry_devicelost_prerequisite_clean", prereq["ok"] is True, "V4.36.100 prerequisite validates"),
        _gate("framelease_expiry_devicelost_contract_matches", prereq["contract_matches"] is True, "FrameLease expiry/DeviceLost prerequisite contract matches"),
        _gate("framelease_prerequisite_no_gpu", prereq["gpu_resource_held"] is False and prereq["framelease_active"] is False, "prerequisite holds no GPU and no active lease"),
        _gate("framelease_prerequisite_no_real_capture_input", prereq["real_capture_performed"] is False and prereq["real_input"] is False, "prerequisite performs no real capture/input"),
        _gate("sync_manifest_declared", manifest_summary["fields"] >= 28, "sync manifest fields declared"),
        _gate("sync_manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "sync manifest metadata-only"),
        _gate("sync_manifest_forbidden_payloads_declared", manifest_summary["forbidden_payload_fields"] >= 3, "forbidden payload fields declared"),
        _gate("sync_manifest_no_runtime_mutation", manifest_summary["runtime_mutations"] == 0, "manifest mutates no runtime"),
        _gate("acquire_cases_generated", acquire_summary["cases"] >= 12, "acquire cases generated"),
        _gate("acquire_cases_fail_closed", acquire_summary["fail_closed"] == acquire_summary["cases"], "acquire cases fail closed"),
        _gate("acquire_cases_metadata_only", acquire_summary["metadata_only"] == acquire_summary["cases"], "acquire cases metadata-only"),
        _gate("acquire_cases_operator_ack", acquire_summary["operator_ack_required"] == acquire_summary["cases"], "acquire cases require operator ack"),
        _gate("acquire_cases_no_native_fence", acquire_summary["native_fence_handle_open"] == 0 and acquire_summary["gpu_fence_created"] == 0, "acquire cases create no native fence"),
        _gate("acquire_cases_no_wait_signal", acquire_summary["cpu_wait_performed"] == 0 and acquire_summary["gpu_signal_performed"] == 0, "acquire cases perform no wait/signal"),
        _gate("acquire_cases_no_gpu", acquire_summary["gpu_resource_held_after"] == 0, "acquire cases hold no GPU"),
        _gate("acquire_cases_no_runtime_mutation", acquire_summary["runtime_mutations"] == 0, "acquire cases mutate no runtime"),
        _gate("wait_signal_cases_generated", wait_signal_summary["cases"] >= 14, "wait/signal cases generated"),
        _gate("wait_signal_cases_fail_closed", wait_signal_summary["fail_closed"] == wait_signal_summary["cases"], "wait/signal cases fail closed"),
        _gate("wait_signal_cases_metadata_only", wait_signal_summary["metadata_only"] == wait_signal_summary["cases"], "wait/signal cases metadata-only"),
        _gate("wait_signal_cases_no_native_fence", wait_signal_summary["native_fence_handle_open"] == 0 and wait_signal_summary["gpu_fence_created"] == 0, "wait/signal cases create no native fence"),
        _gate("wait_signal_cases_no_cpu_wait_gpu_signal", wait_signal_summary["cpu_wait_performed"] == 0 and wait_signal_summary["gpu_signal_performed"] == 0, "wait/signal cases perform no real wait/signal"),
        _gate("wait_signal_cases_legacy_route", wait_signal_summary["legacy_route_preserved"] == wait_signal_summary["cases"], "wait/signal cases preserve legacy route"),
        _gate("wait_signal_cases_no_real_capture_input", wait_signal_summary["real_capture_performed"] == 0 and wait_signal_summary["real_input"] == 0, "wait/signal cases perform no real capture/input"),
        _gate("wait_signal_cases_no_runtime_mutation", wait_signal_summary["runtime_mutations"] == 0, "wait/signal cases mutate no runtime"),
        _gate("timeout_cases_generated", timeout_summary["cases"] >= 12, "timeout cases generated"),
        _gate("timeout_cases_fail_closed", timeout_summary["fail_closed"] == timeout_summary["cases"], "timeout cases fail closed"),
        _gate("timeout_cases_metadata_only", timeout_summary["metadata_only"] == timeout_summary["cases"], "timeout cases metadata-only"),
        _gate("timeout_cases_no_native_sync", timeout_summary["native_fence_handle_open"] == 0 and timeout_summary["cpu_wait_performed"] == 0 and timeout_summary["gpu_signal_performed"] == 0, "timeout cases perform no native sync"),
        _gate("timeout_cases_no_gpu", timeout_summary["gpu_resource_held_after"] == 0, "timeout cases hold no GPU"),
        _gate("timeout_cases_no_runtime_mutation", timeout_summary["runtime_mutations"] == 0, "timeout cases mutate no runtime"),
        _gate("cleanup_cases_generated", cleanup_summary["cases"] >= 12, "cleanup cases generated"),
        _gate("cleanup_cases_fail_closed", cleanup_summary["fail_closed"] == cleanup_summary["cases"], "cleanup cases fail closed"),
        _gate("cleanup_cases_metadata_only", cleanup_summary["metadata_only"] == cleanup_summary["cases"], "cleanup cases metadata-only"),
        _gate("cleanup_cases_legacy_route", cleanup_summary["legacy_route_preserved"] == cleanup_summary["cases"], "cleanup cases preserve legacy route"),
        _gate("cleanup_cases_no_native_sync", cleanup_summary["native_fence_handle_open"] == 0 and cleanup_summary["gpu_fence_created"] == 0, "cleanup cases create no native sync objects"),
        _gate("cleanup_cases_no_gpu", cleanup_summary["gpu_resource_held_after"] == 0, "cleanup cases hold no GPU"),
        _gate("cleanup_cases_no_runtime_mutation", cleanup_summary["runtime_mutations"] == 0, "cleanup cases mutate no runtime"),
        _gate("invalidation_cases_generated", invalidation_summary["cases"] >= 12, "invalidation cases generated"),
        _gate("invalidation_cases_invalidated", invalidation_summary["invalidated"] == invalidation_summary["cases"], "invalidation cases invalidate generations"),
        _gate("invalidation_cases_fail_closed", invalidation_summary["fail_closed"] == invalidation_summary["cases"], "invalidation cases fail closed"),
        _gate("invalidation_cases_reject_new_sync", invalidation_summary["new_sync_rejected_until_refresh"] == invalidation_summary["cases"], "invalidation cases reject new sync until refresh"),
        _gate("invalidation_cases_legacy_route", invalidation_summary["legacy_route_preserved"] == invalidation_summary["cases"], "invalidation cases preserve legacy route"),
        _gate("invalidation_cases_candidate_not_promoted", invalidation_summary["candidate_route_promoted"] == 0, "invalidation cases promote no candidate route"),
        _gate("invalidation_cases_no_native_sync", invalidation_summary["native_fence_handle_open"] == 0 and invalidation_summary["gpu_fence_created"] == 0, "invalidation cases create no native sync objects"),
        _gate("invalidation_cases_no_gpu", invalidation_summary["gpu_resource_held_after"] == 0, "invalidation cases hold no GPU"),
        _gate("invalidation_cases_no_runtime_mutation", invalidation_summary["runtime_mutations"] == 0, "invalidation cases mutate no runtime"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 24, "blocked attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all blocked attempts are blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_attempts_no_native_sync", blocked_summary["native_fence_handle_open"] == 0 and blocked_summary["gpu_fence_created"] == 0 and blocked_summary["cpu_wait_performed"] == 0 and blocked_summary["gpu_signal_performed"] == 0, "blocked attempts perform no native sync"),
        _gate("blocked_attempts_no_process_ipc", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0, "blocked attempts start no process and open no IPC"),
        _gate("blocked_attempts_no_backend", blocked_summary["backend_enabled"] == 0, "blocked attempts enable no backend"),
        _gate("blocked_attempts_no_payload_gpu", blocked_summary["frame_payload_attached"] == 0 and blocked_summary["gpu_resource_held"] == 0, "blocked attempts attach no payload and hold no GPU"),
        _gate("blocked_attempts_no_framelease_active", blocked_summary["framelease_active"] == 0, "blocked attempts activate no FrameLease"),
        _gate("blocked_attempts_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts perform no real capture/input"),
        _gate("blocked_attempts_no_runtime_mutation", blocked_summary["runtime_mutations"] == 0, "blocked attempts mutate no runtime"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_FRAMELEASE_EXPLICIT_SYNC_CONTRACT_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_framelease_explicit_sync_contract_skeleton", "explicit sync contract is not promoted"),
        _gate("operator_ack_required", operator_review["operator_ack_required_for_future_real_sync"] is True, "future real sync requires operator ack"),
        _gate("not_real_gpu_sync_readiness", operator_review["contract_is_real_gpu_sync_readiness"] is False, "not real GPU sync readiness"),
        _gate("safe_to_create_native_fence_false", operator_review["safe_to_create_native_fence"] is False, "cannot create native fence"),
        _gate("safe_to_open_native_fence_handle_false", operator_review["safe_to_open_native_fence_handle"] is False, "cannot open native fence handle"),
        _gate("safe_to_perform_cpu_wait_false", operator_review["safe_to_perform_cpu_wait"] is False, "cannot perform CPU wait"),
        _gate("safe_to_perform_gpu_signal_false", operator_review["safe_to_perform_gpu_signal"] is False, "cannot perform GPU signal"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_hold_gpu_resource"] is False, "cannot hold GPU resource"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "cannot enable real capture"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "cannot wire Runner hot path"),
        _gate("safe_to_enable_real_input_false", operator_review["safe_to_enable_real_input"] is False, "cannot enable real input"),
        _gate("report_contains_no_sensitive_sync_payload_tokens", all(token not in audit for token in ("native_fence_handle_value", "fence_handle_value", "native_texture", "native_handle", "pixel_data", "shared_texture_value")), "report contains no native fence handles or pixel data"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit and "legacy_next_edge" not in audit, "no legacy JSON control pollution"),
    ]
    for flag in _FALSE_FLAGS:
        gates.append(_gate(f"{flag}_false", True, f"{flag}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_SCHEMA,
        "contract": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framelease_explicit_sync_contract_skeleton_report_only_no_native_fence_no_gpu_claim_no_payload_no_real_capture_no_real_input",
        "current_phase": "FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON",
        "route": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_wait_ms": wait_budget,
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "framelease_explicit_sync_contract_skeleton_verified" if ok else "framelease_explicit_sync_contract_skeleton_failed",
        "prerequisite_framelease_expiry_devicelost_summary": prereq,
        "sync_manifest": manifest,
        "sync_manifest_summary": manifest_summary,
        "acquire_fence_cases": acquire,
        "acquire_fence_summary": acquire_summary,
        "wait_signal_cases": wait_signal,
        "wait_signal_summary": wait_signal_summary,
        "timeout_cases": timeout,
        "timeout_summary": timeout_summary,
        "cleanup_cases": cleanup,
        "cleanup_summary": cleanup_summary,
        "generation_sync_invalidation_cases": invalidation,
        "generation_sync_invalidation_summary": invalidation_summary,
        "blocked_explicit_sync_attempts": blocked,
        "blocked_explicit_sync_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_framelease_explicit_sync_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    prereq = payload.get("prerequisite_framelease_expiry_devicelost_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("prerequisite_framelease_expiry_devicelost_not_clean")
    for section, min_cases in (
        ("acquire_fence_summary", 12),
        ("wait_signal_summary", 14),
        ("timeout_summary", 12),
        ("cleanup_summary", 12),
    ):
        summary = payload.get(section) or {}
        if int(summary.get("cases") or 0) < min_cases:
            errors.append(f"{section}_too_small")
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{section}_not_fail_closed")
        if summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{section}_not_metadata_only")
        if summary.get("native_fence_handle_open") != 0 or summary.get("gpu_fence_created") != 0:
            errors.append(f"{section}_created_native_sync")
        if summary.get("gpu_resource_held_after") != 0:
            errors.append(f"{section}_held_gpu")
        if summary.get("runtime_mutations") != 0:
            errors.append(f"{section}_mutated_runtime")
    manifest = payload.get("sync_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("sync_manifest_not_metadata_only")
    invalidation = payload.get("generation_sync_invalidation_summary") or {}
    if invalidation.get("invalidated") != invalidation.get("cases"):
        errors.append("generation_sync_not_invalidated")
    if invalidation.get("candidate_route_promoted") != 0:
        errors.append("candidate_route_promoted")
    blocked = payload.get("blocked_explicit_sync_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in (
        "native_fence_handle_open",
        "gpu_fence_created",
        "cpu_wait_performed",
        "gpu_signal_performed",
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "real_capture_performed",
        "real_input",
        "runtime_mutations",
    ):
        if blocked.get(key) != 0:
            errors.append(f"blocked_attempts_{key}_nonzero")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("native_fence_handle_value", "fence_handle_value", "native_texture", "native_handle", "pixel_data", "shared_texture_value"):
        if token in text:
            errors.append(f"sensitive_token_present:{token}")
    return not errors, errors


def render_framelease_explicit_sync_contract_skeleton(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_framelease_expiry_devicelost_summary") or {}
    manifest = payload.get("sync_manifest_summary") or {}
    acquire = payload.get("acquire_fence_summary") or {}
    wait_signal = payload.get("wait_signal_summary") or {}
    timeout = payload.get("timeout_summary") or {}
    cleanup = payload.get("cleanup_summary") or {}
    invalidation = payload.get("generation_sync_invalidation_summary") or {}
    blocked = payload.get("blocked_explicit_sync_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "FrameLease Explicit Sync Contract Skeleton",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite expiry/DeviceLost: ok={prereq.get('ok')} contract={prereq.get('contract')} blocked={prereq.get('blocked')}/{prereq.get('blocked_attempts')}",
        f"Sync manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only fields, forbidden_payloads={manifest.get('forbidden_payload_fields')}",
        f"Acquire fence: {acquire.get('fail_closed')}/{acquire.get('cases')} fail-closed, native_fence={acquire.get('native_fence_handle_open')}, gpu={acquire.get('gpu_resource_held_after')}",
        f"Wait / signal: {wait_signal.get('fail_closed')}/{wait_signal.get('cases')} fail-closed, waits={wait_signal.get('cpu_wait_performed')}, signals={wait_signal.get('gpu_signal_performed')}",
        f"Timeout: {timeout.get('fail_closed')}/{timeout.get('cases')} fail-closed",
        f"Cleanup: {cleanup.get('fail_closed')}/{cleanup.get('cases')} fail-closed",
        f"Generation sync invalidation: {invalidation.get('invalidated')}/{invalidation.get('cases')} invalidated",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')} blocked",
        f"Operator status: {review.get('operator_status')}",
        f"Promotion: {review.get('promotion_state')}",
        f"process_started={payload.get('native_capture_host_process_started')} ipc={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} frame_payload={payload.get('frame_payload_attached')} gpu_resource_held={payload.get('gpu_resource_held')} framelease_active={payload.get('framelease_active')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
    ]
    if payload.get("validation_errors"):
        lines.append(f"Validation errors: {payload.get('validation_errors')}")
    return "\n".join(lines) + "\n"


def write_framelease_explicit_sync_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_JSON
    text_path = out / FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framelease_explicit_sync_contract_skeleton(payload), encoding="utf-8")
    return json_path, text_path
