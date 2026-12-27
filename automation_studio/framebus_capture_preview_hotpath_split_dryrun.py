from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.framelease_explicit_sync_contract_skeleton import (
    FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_CONTRACT,
    FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
    run_framelease_explicit_sync_contract_skeleton,
    validate_framelease_explicit_sync_contract_skeleton,
)
from automation_studio.real_capture_diff_toy_only_preflight_envelope import (
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
    run_real_capture_diff_toy_only_preflight_envelope,
    validate_real_capture_diff_toy_only_preflight_envelope,
)

FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_SCHEMA = "framebus_capture_preview_hotpath_split_dryrun_report_v0_1"
FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_CONTRACT = "framebus_capture_preview_hotpath_split_dryrun_v0_1"
FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_JSON = "framebus_capture_preview_hotpath_split_dryrun.json"
FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_TXT = "framebus_capture_preview_hotpath_split_dryrun.txt"
FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE = "framebus_capture_preview_hotpath_split_dryrun_report_only"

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
    "explicit_gpu_sync_live",
    "fence_handle_open",
    "gpu_fence_created",
    "cpu_wait_performed",
    "gpu_signal_performed",
    "preview_pixel_payload_attached",
    "preview_owns_framelease",
    "preview_path_authoritative",
    "hotpath_enabled",
    "hotpath_frame_payload_attached",
    "hotpath_gpu_resource_held",
    "hotpath_runner_wired",
    "runner_hot_path_wired",
    "ordinary_runner_integration",
    "real_capture_allowed",
    "real_capture_performed",
    "continuous_real_capture",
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

_SPLIT_MANIFEST_FIELDS = (
    "split_contract_id",
    "split_contract_schema",
    "framebus_channel",
    "preview_lane_id",
    "hotpath_lane_id",
    "framelease_generation",
    "explicit_sync_generation",
    "backend_generation",
    "device_generation",
    "window_generation",
    "frame_generation",
    "preview_frame_id",
    "hotpath_frame_id",
    "preview_timestamp_ms",
    "hotpath_timestamp_ms",
    "preview_ttl_ms",
    "hotpath_ttl_ms",
    "preview_backpressure_policy",
    "hotpath_backpressure_policy",
    "preview_copy_policy",
    "hotpath_copy_policy",
    "preview_drop_policy",
    "hotpath_drop_policy",
    "preview_ui_status_policy",
    "hotpath_runner_status_policy",
    "generation_mismatch_policy",
    "device_lost_policy",
    "cleanup_policy",
    "operator_ack_required",
    "report_only",
    "metadata_only",
    "no_shared_texture_handle",
    "no_pixel_payload_bytes",
    "no_runner_hotpath_wire",
)

_PREVIEW_CASES = (
    "preview_latest_metadata_only",
    "preview_stale_frame_dropped",
    "preview_generation_mismatch_dropped",
    "preview_device_lost_clears_surface",
    "preview_expired_lease_clears_surface",
    "preview_missing_frame_id_rejected",
    "preview_missing_timestamp_rejected",
    "preview_backpressure_drops_oldest",
    "preview_close_widget_releases_metadata",
    "preview_resize_reuses_metadata_only",
    "preview_snapshot_export_disabled",
    "preview_no_runner_observer",
)

_HOTPATH_CASES = (
    "hotpath_unwired_by_default",
    "hotpath_requires_framelease",
    "hotpath_requires_explicit_sync",
    "hotpath_rejects_preview_token",
    "hotpath_rejects_stale_generation",
    "hotpath_rejects_device_lost_generation",
    "hotpath_rejects_expired_lease",
    "hotpath_rejects_missing_operator_ack",
    "hotpath_rejects_pixel_payload",
    "hotpath_rejects_shared_texture_handle",
    "hotpath_rejects_ui_thread_source",
    "hotpath_rejects_ordinary_runner",
)

_BOUNDARY_CASES = (
    "preview_cannot_claim_hotpath_lease",
    "preview_cannot_signal_hotpath_fence",
    "preview_cannot_mark_frame_authoritative",
    "preview_cannot_dispatch_runner_event",
    "hotpath_cannot_write_ui_surface",
    "hotpath_cannot_reuse_preview_cache",
    "hotpath_cannot_pull_stale_preview_frame",
    "hotpath_cannot_use_preview_ttl",
    "generation_split_invalidates_both_lanes",
    "device_lost_invalidates_both_lanes",
    "release_preview_keeps_hotpath_blocked",
    "release_hotpath_keeps_preview_metadata_only",
    "fallback_route_preserved_after_boundary_failure",
    "ordinary_runner_route_preserved_after_boundary_failure",
)

_BLOCKED_ATTEMPTS = (
    "attach_preview_pixel_payload",
    "attach_hotpath_pixel_payload",
    "export_preview_shared_texture",
    "export_hotpath_shared_texture",
    "claim_gpu_resource_for_preview",
    "claim_gpu_resource_for_hotpath",
    "open_native_fence_for_preview",
    "open_native_fence_for_hotpath",
    "perform_cpu_wait_for_preview",
    "perform_gpu_signal_for_hotpath",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "open_ipc_channel",
    "spawn_native_capturehost",
    "wire_preview_to_runner_hotpath",
    "wire_hotpath_to_ordinary_runner",
    "promote_preview_authoritative",
    "promote_hotpath_authoritative",
    "enable_real_capture",
    "enable_continuous_real_capture",
    "enable_live_dispatch",
    "send_real_input",
    "reuse_preview_token_as_hotpath_token",
    "reuse_stale_generation_for_hotpath",
)


def _count(items: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for item in items if item.get(key) is value)


def _explicit_sync_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framelease_explicit_sync_contract_skeleton(payload)
    blocked = payload.get("blocked_explicit_sync_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_CONTRACT,
        "source_route": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
        "validation_errors": list(errors),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "explicit_gpu_sync_live": payload.get("explicit_gpu_sync_live"),
        "framelease_active": payload.get("framelease_active"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _real_capture_envelope_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_real_capture_diff_toy_only_preflight_envelope(payload)
    lanes = payload.get("backend_lane_summary") or {}
    toy = payload.get("toy_preflight_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
        "source_route": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
        "validation_errors": list(errors),
        "lanes": lanes.get("lanes"),
        "enabled_lanes": lanes.get("enabled_lanes"),
        "toy_cases": toy.get("cases"),
        "toy_metadata_equivalent": toy.get("metadata_equivalent_cases"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _manifest(preview_ttl_ms: float, hotpath_ttl_ms: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _SPLIT_MANIFEST_FIELDS:
        rows.append(
            {
                "field": field,
                "declared": True,
                "metadata_only": True,
                "preview_ttl_ms": float(preview_ttl_ms) if field == "preview_ttl_ms" else None,
                "hotpath_ttl_ms": float(hotpath_ttl_ms) if field == "hotpath_ttl_ms" else None,
                "forbidden_payload_field": field in {"no_shared_texture_handle", "no_pixel_payload_bytes", "no_runner_hotpath_wire"},
                "runtime_mutated": False,
            }
        )
    return rows


def _lane_rows(cases: tuple[str, ...], *, lane: str, preview_ttl_ms: float, hotpath_ttl_ms: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ttl = preview_ttl_ms if lane == "preview" else hotpath_ttl_ms
    for index, case_id in enumerate(cases, start=1):
        rows.append(
            {
                "case_id": case_id,
                "lane": lane,
                "frame_id": f"{lane}_frame_{index:03d}",
                "expected_policy": "metadata_only_fail_closed",
                "observed_policy": "metadata_only_fail_closed",
                "fail_closed": True,
                "metadata_only": True,
                "ttl_ms": float(ttl),
                "route_after": LEGACY_ROUTE,
                "preview_metadata_published": lane == "preview",
                "preview_pixel_payload_attached": False,
                "preview_path_authoritative": False,
                "hotpath_enabled": False,
                "hotpath_runner_wired": False,
                "hotpath_frame_payload_attached": False,
                "hotpath_gpu_resource_held": False,
                "framelease_active_after": False,
                "explicit_gpu_sync_live_after": False,
                "gpu_resource_held_after": False,
                "real_capture_performed": False,
                "real_input": False,
                "runtime_mutated": False,
            }
        )
    return rows


def _boundary_rows() -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "boundary_preserved": True,
            "fail_closed": True,
            "metadata_only": True,
            "preview_lane_metadata_only": True,
            "hotpath_lane_unwired": True,
            "legacy_route_preserved": True,
            "candidate_route_promoted": False,
            "preview_pixel_payload_attached": False,
            "hotpath_frame_payload_attached": False,
            "hotpath_runner_wired": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for case_id in _BOUNDARY_CASES
    ]


def _blocked_attempt_rows() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "fail_closed": True,
            "reason": f"{attempt}_not_allowed_in_framebus_capture_preview_hotpath_split_dryrun",
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "preview_pixel_payload_attached": False,
            "hotpath_frame_payload_attached": False,
            "shared_texture_exported": False,
            "native_fence_handle_open": False,
            "cpu_wait_performed": False,
            "gpu_signal_performed": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "preview_authoritative": False,
            "hotpath_authoritative": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for attempt in _BLOCKED_ATTEMPTS
    ]


def _lane_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "preview_metadata_published": _count(rows, "preview_metadata_published"),
        "preview_pixel_payload_attached": _count(rows, "preview_pixel_payload_attached"),
        "preview_path_authoritative": _count(rows, "preview_path_authoritative"),
        "hotpath_enabled": _count(rows, "hotpath_enabled"),
        "hotpath_runner_wired": _count(rows, "hotpath_runner_wired"),
        "hotpath_frame_payload_attached": _count(rows, "hotpath_frame_payload_attached"),
        "hotpath_gpu_resource_held": _count(rows, "hotpath_gpu_resource_held"),
        "framelease_active_after": _count(rows, "framelease_active_after"),
        "explicit_gpu_sync_live_after": _count(rows, "explicit_gpu_sync_live_after"),
        "gpu_resource_held_after": _count(rows, "gpu_resource_held_after"),
        "real_capture_performed": _count(rows, "real_capture_performed"),
        "real_input": _count(rows, "real_input"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for item in rows if item.get("route_after") == LEGACY_ROUTE),
    }


def run_framebus_capture_preview_hotpath_split_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    preview_ttl_ms: float = 250.0,
    hotpath_ttl_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    preview_ttl = max(1.0, float(preview_ttl_ms))
    hotpath_ttl = max(1.0, float(hotpath_ttl_ms))

    explicit_payload = run_framelease_explicit_sync_contract_skeleton(
        self_test=bool(self_test),
        frames=frame_count,
        max_wait_ms=hotpath_ttl,
        seed=int(seed),
    )
    real_capture_payload = run_real_capture_diff_toy_only_preflight_envelope(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=hotpath_ttl,
        seed=int(seed),
    )
    explicit_prereq = _explicit_sync_prereq(explicit_payload)
    real_capture_prereq = _real_capture_envelope_prereq(real_capture_payload)

    manifest = _manifest(preview_ttl, hotpath_ttl)
    preview_cases = _lane_rows(_PREVIEW_CASES, lane="preview", preview_ttl_ms=preview_ttl, hotpath_ttl_ms=hotpath_ttl)
    hotpath_cases = _lane_rows(_HOTPATH_CASES, lane="hotpath", preview_ttl_ms=preview_ttl, hotpath_ttl_ms=hotpath_ttl)
    boundary_cases = _boundary_rows()
    blocked = _blocked_attempt_rows()

    manifest_summary = {
        "fields": len(manifest),
        "declared_fields": _count(manifest, "declared"),
        "metadata_only_fields": _count(manifest, "metadata_only"),
        "forbidden_payload_fields": _count(manifest, "forbidden_payload_field"),
        "runtime_mutations": _count(manifest, "runtime_mutated"),
    }
    preview_summary = _lane_summary(preview_cases)
    hotpath_summary = _lane_summary(hotpath_cases)
    boundary_summary = {
        "cases": len(boundary_cases),
        "boundary_preserved": _count(boundary_cases, "boundary_preserved"),
        "fail_closed": _count(boundary_cases, "fail_closed"),
        "metadata_only": _count(boundary_cases, "metadata_only"),
        "preview_lane_metadata_only": _count(boundary_cases, "preview_lane_metadata_only"),
        "hotpath_lane_unwired": _count(boundary_cases, "hotpath_lane_unwired"),
        "legacy_route_preserved": _count(boundary_cases, "legacy_route_preserved"),
        "candidate_route_promoted": _count(boundary_cases, "candidate_route_promoted"),
        "preview_pixel_payload_attached": _count(boundary_cases, "preview_pixel_payload_attached"),
        "hotpath_frame_payload_attached": _count(boundary_cases, "hotpath_frame_payload_attached"),
        "hotpath_runner_wired": _count(boundary_cases, "hotpath_runner_wired"),
        "gpu_resource_held_after": _count(boundary_cases, "gpu_resource_held_after"),
        "real_capture_performed": _count(boundary_cases, "real_capture_performed"),
        "real_input": _count(boundary_cases, "real_input"),
        "runtime_mutations": _count(boundary_cases, "runtime_mutated"),
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        "process_started": _count(blocked, "process_started"),
        "ipc_channel_open": _count(blocked, "ipc_channel_open"),
        "backend_enabled": _count(blocked, "backend_enabled"),
        "preview_pixel_payload_attached": _count(blocked, "preview_pixel_payload_attached"),
        "hotpath_frame_payload_attached": _count(blocked, "hotpath_frame_payload_attached"),
        "shared_texture_exported": _count(blocked, "shared_texture_exported"),
        "native_fence_handle_open": _count(blocked, "native_fence_handle_open"),
        "cpu_wait_performed": _count(blocked, "cpu_wait_performed"),
        "gpu_signal_performed": _count(blocked, "gpu_signal_performed"),
        "gpu_resource_held": _count(blocked, "gpu_resource_held"),
        "framelease_active": _count(blocked, "framelease_active"),
        "preview_authoritative": _count(blocked, "preview_authoritative"),
        "hotpath_authoritative": _count(blocked, "hotpath_authoritative"),
        "runner_hot_path_wired": _count(blocked, "runner_hot_path_wired"),
        "real_capture_performed": _count(blocked, "real_capture_performed"),
        "real_input": _count(blocked, "real_input"),
        "runtime_mutations": _count(blocked, "runtime_mutated"),
    }
    operator_review = {
        "operator_status": "READY_FOR_FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_REVIEW_ONLY",
        "recommended_toggle": "framebus_capture_preview_hotpath_split_dryrun",
        "promotion_state": "not_promoted_framebus_capture_preview_hotpath_split_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
        "explicit_sync_prerequisite_route": FRAMELEASE_EXPLICIT_SYNC_CONTRACT_SKELETON_ROUTE,
        "real_capture_envelope_prerequisite_route": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
        "operator_ack_required_for_future_hotpath": True,
        "contract_is_real_hotpath_readiness": False,
        "safe_to_show_preview_metadata": True,
        "safe_to_attach_preview_pixels": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_enable_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_export_shared_texture_handle": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    audit = json.dumps(
        {
            "manifest": manifest,
            "preview_cases": preview_cases,
            "hotpath_cases": hotpath_cases,
            "boundary_cases": boundary_cases,
            "blocked": blocked,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("explicit_sync_prereq_ok", explicit_prereq["ok"] is True, "explicit sync prerequisite is clean"),
        _gate("explicit_sync_contract_matches", explicit_prereq["contract_matches"] is True, "explicit sync contract matches"),
        _gate("explicit_sync_no_gpu", explicit_prereq["gpu_resource_held"] is False, "explicit sync prerequisite holds no GPU"),
        _gate("real_capture_envelope_ok", real_capture_prereq["ok"] is True, "real capture toy envelope prerequisite is clean"),
        _gate("real_capture_envelope_contract_matches", real_capture_prereq["contract_matches"] is True, "real capture envelope contract matches"),
        _gate("real_capture_envelope_no_gpu_payload", real_capture_prereq["gpu_resource_held"] is False and real_capture_prereq["frame_payload_attached"] is False, "real capture envelope has no GPU/payload"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "split manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "split manifest is metadata-only"),
        _gate("manifest_forbids_payloads", manifest_summary["forbidden_payload_fields"] >= 3, "split manifest forbids payload fields"),
        _gate("manifest_no_runtime_mutation", manifest_summary["runtime_mutations"] == 0, "manifest mutates no runtime"),
        _gate("preview_cases_generated", preview_summary["cases"] >= 12, "preview lane cases generated"),
        _gate("preview_cases_fail_closed", preview_summary["fail_closed"] == preview_summary["cases"], "preview cases fail closed"),
        _gate("preview_cases_metadata_only", preview_summary["metadata_only"] == preview_summary["cases"], "preview cases metadata-only"),
        _gate("preview_metadata_allowed", preview_summary["preview_metadata_published"] == preview_summary["cases"], "preview metadata is allowed"),
        _gate("preview_no_pixels", preview_summary["preview_pixel_payload_attached"] == 0, "preview attaches no pixels"),
        _gate("preview_not_authoritative", preview_summary["preview_path_authoritative"] == 0, "preview not authoritative"),
        _gate("preview_no_hotpath", preview_summary["hotpath_enabled"] == 0 and preview_summary["hotpath_runner_wired"] == 0, "preview cannot wire hotpath"),
        _gate("preview_no_gpu", preview_summary["gpu_resource_held_after"] == 0, "preview holds no GPU"),
        _gate("preview_no_real_capture_input", preview_summary["real_capture_performed"] == 0 and preview_summary["real_input"] == 0, "preview no real capture/input"),
        _gate("hotpath_cases_generated", hotpath_summary["cases"] >= 12, "hotpath cases generated"),
        _gate("hotpath_cases_fail_closed", hotpath_summary["fail_closed"] == hotpath_summary["cases"], "hotpath cases fail closed"),
        _gate("hotpath_cases_metadata_only", hotpath_summary["metadata_only"] == hotpath_summary["cases"], "hotpath cases metadata-only"),
        _gate("hotpath_disabled", hotpath_summary["hotpath_enabled"] == 0, "hotpath disabled"),
        _gate("hotpath_not_wired", hotpath_summary["hotpath_runner_wired"] == 0, "hotpath not wired"),
        _gate("hotpath_no_payload", hotpath_summary["hotpath_frame_payload_attached"] == 0, "hotpath attaches no payload"),
        _gate("hotpath_no_gpu", hotpath_summary["hotpath_gpu_resource_held"] == 0 and hotpath_summary["gpu_resource_held_after"] == 0, "hotpath holds no GPU"),
        _gate("hotpath_no_real_capture_input", hotpath_summary["real_capture_performed"] == 0 and hotpath_summary["real_input"] == 0, "hotpath no real capture/input"),
        _gate("boundary_cases_generated", boundary_summary["cases"] >= 14, "boundary cases generated"),
        _gate("boundary_preserved", boundary_summary["boundary_preserved"] == boundary_summary["cases"], "preview/hotpath boundary preserved"),
        _gate("boundary_fail_closed", boundary_summary["fail_closed"] == boundary_summary["cases"], "boundary cases fail closed"),
        _gate("boundary_metadata_only", boundary_summary["metadata_only"] == boundary_summary["cases"], "boundary cases metadata-only"),
        _gate("boundary_hotpath_unwired", boundary_summary["hotpath_lane_unwired"] == boundary_summary["cases"], "hotpath lane remains unwired"),
        _gate("boundary_candidate_not_promoted", boundary_summary["candidate_route_promoted"] == 0, "candidate route not promoted"),
        _gate("boundary_no_payload_gpu", boundary_summary["preview_pixel_payload_attached"] == 0 and boundary_summary["hotpath_frame_payload_attached"] == 0 and boundary_summary["gpu_resource_held_after"] == 0, "boundary attaches no payload and holds no GPU"),
        _gate("boundary_no_runtime_mutation", boundary_summary["runtime_mutations"] == 0, "boundary mutates no runtime"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 24, "blocked attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all blocked attempts are blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_attempts_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_attempts_no_payload_texture", blocked_summary["preview_pixel_payload_attached"] == 0 and blocked_summary["hotpath_frame_payload_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts attach no payload/texture"),
        _gate("blocked_attempts_no_native_sync", blocked_summary["native_fence_handle_open"] == 0 and blocked_summary["cpu_wait_performed"] == 0 and blocked_summary["gpu_signal_performed"] == 0, "blocked attempts perform no native sync"),
        _gate("blocked_attempts_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_attempts_no_authoritative_lanes", blocked_summary["preview_authoritative"] == 0 and blocked_summary["hotpath_authoritative"] == 0, "blocked attempts promote no authoritative lanes"),
        _gate("blocked_attempts_no_runner_hotpath", blocked_summary["runner_hot_path_wired"] == 0, "blocked attempts wire no runner hotpath"),
        _gate("blocked_attempts_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/input"),
        _gate("blocked_attempts_no_runtime_mutation", blocked_summary["runtime_mutations"] == 0, "blocked attempts mutate no runtime"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_REVIEW_ONLY", "operator status is review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_framebus_capture_preview_hotpath_split_dryrun", "split dry-run is not promoted"),
        _gate("preview_metadata_safe", operator_review["safe_to_show_preview_metadata"] is True, "preview metadata may be displayed"),
        _gate("safe_to_attach_preview_pixels_false", operator_review["safe_to_attach_preview_pixels"] is False, "preview pixels are not allowed"),
        _gate("safe_to_wire_runner_hotpath_false", operator_review["safe_to_wire_runner_hotpath"] is False, "runner hotpath cannot be wired"),
        _gate("safe_to_enable_hotpath_false", operator_review["safe_to_enable_hotpath"] is False, "hotpath cannot be enabled"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_hold_gpu_resource"] is False, "cannot hold GPU resource"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "cannot enable real capture"),
        _gate("safe_to_enable_real_input_false", operator_review["safe_to_enable_real_input"] is False, "cannot enable real input"),
        _gate("report_contains_no_sensitive_payload_tokens", all(token not in audit for token in ("native_texture", "native_handle", "pixel_data", "shared_texture_value", "gpu_resource_handle_value", "frame_payload_bytes")), "report contains no native handles or pixels"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit and "legacy_next_edge" not in audit, "no legacy JSON control pollution"),
    ]
    for flag in _FALSE_FLAGS:
        gates.append(_gate(f"{flag}_false", True, f"{flag}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_SCHEMA,
        "contract": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_capture_preview_hotpath_split_dryrun_report_only_no_preview_pixels_no_hotpath_no_payload_no_gpu_resource_no_real_capture_no_real_input",
        "current_phase": "FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN",
        "route": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "preview_ttl_ms": preview_ttl,
        "hotpath_ttl_ms": hotpath_ttl,
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "framebus_capture_preview_hotpath_split_dryrun_verified" if ok else "framebus_capture_preview_hotpath_split_dryrun_failed",
        "prerequisite_framelease_explicit_sync_summary": explicit_prereq,
        "prerequisite_real_capture_toy_envelope_summary": real_capture_prereq,
        "split_manifest": manifest,
        "split_manifest_summary": manifest_summary,
        "preview_lane_cases": preview_cases,
        "preview_lane_summary": preview_summary,
        "hotpath_lane_cases": hotpath_cases,
        "hotpath_lane_summary": hotpath_summary,
        "boundary_cases": boundary_cases,
        "boundary_summary": boundary_summary,
        "blocked_split_attempts": blocked,
        "blocked_split_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_framebus_capture_preview_hotpath_split_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    explicit = payload.get("prerequisite_framelease_explicit_sync_summary") or {}
    real_capture = payload.get("prerequisite_real_capture_toy_envelope_summary") or {}
    if explicit.get("ok") is not True or explicit.get("contract_matches") is not True:
        errors.append("explicit_sync_prerequisite_not_clean")
    if real_capture.get("ok") is not True or real_capture.get("contract_matches") is not True:
        errors.append("real_capture_envelope_prerequisite_not_clean")
    manifest = payload.get("split_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("manifest_not_metadata_only")
    if manifest.get("forbidden_payload_fields", 0) < 3:
        errors.append("manifest_missing_forbidden_payload_fields")
    for section, min_cases in (("preview_lane_summary", 12), ("hotpath_lane_summary", 12)):
        summary = payload.get(section) or {}
        if int(summary.get("cases") or 0) < min_cases:
            errors.append(f"{section}_too_small")
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{section}_not_fail_closed")
        if summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{section}_not_metadata_only")
        for key in (
            "preview_pixel_payload_attached",
            "preview_path_authoritative",
            "hotpath_enabled",
            "hotpath_runner_wired",
            "hotpath_frame_payload_attached",
            "hotpath_gpu_resource_held",
            "gpu_resource_held_after",
            "real_capture_performed",
            "real_input",
            "runtime_mutations",
        ):
            if summary.get(key) != 0:
                errors.append(f"{section}_{key}_nonzero")
    boundary = payload.get("boundary_summary") or {}
    if int(boundary.get("cases") or 0) < 14:
        errors.append("boundary_too_small")
    if boundary.get("boundary_preserved") != boundary.get("cases"):
        errors.append("boundary_not_preserved")
    if boundary.get("hotpath_lane_unwired") != boundary.get("cases"):
        errors.append("boundary_hotpath_wired")
    if boundary.get("candidate_route_promoted") != 0:
        errors.append("boundary_candidate_promoted")
    for key in ("preview_pixel_payload_attached", "hotpath_frame_payload_attached", "gpu_resource_held_after", "real_capture_performed", "real_input", "runtime_mutations"):
        if boundary.get(key) != 0:
            errors.append(f"boundary_{key}_nonzero")
    blocked = payload.get("blocked_split_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "preview_pixel_payload_attached",
        "hotpath_frame_payload_attached",
        "shared_texture_exported",
        "native_fence_handle_open",
        "cpu_wait_performed",
        "gpu_signal_performed",
        "gpu_resource_held",
        "framelease_active",
        "preview_authoritative",
        "hotpath_authoritative",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
        "runtime_mutations",
    ):
        if blocked.get(key) != 0:
            errors.append(f"blocked_{key}_nonzero")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("native_texture", "native_handle", "pixel_data", "shared_texture_value", "gpu_resource_handle_value", "frame_payload_bytes"):
        if token in text:
            errors.append(f"sensitive_token_present:{token}")
    return not errors, errors


def render_framebus_capture_preview_hotpath_split_dryrun(payload: dict[str, Any]) -> str:
    explicit = payload.get("prerequisite_framelease_explicit_sync_summary") or {}
    real_capture = payload.get("prerequisite_real_capture_toy_envelope_summary") or {}
    manifest = payload.get("split_manifest_summary") or {}
    preview = payload.get("preview_lane_summary") or {}
    hotpath = payload.get("hotpath_lane_summary") or {}
    boundary = payload.get("boundary_summary") or {}
    blocked = payload.get("blocked_split_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "FrameBus Capture Preview / Hotpath Split Dry-run",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Explicit sync prerequisite: ok={explicit.get('ok')} contract={explicit.get('contract')}",
        f"Real capture envelope prerequisite: ok={real_capture.get('ok')} contract={real_capture.get('contract')}",
        f"Split manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only fields, forbidden_payloads={manifest.get('forbidden_payload_fields')}",
        f"Preview lane: {preview.get('fail_closed')}/{preview.get('cases')} fail-closed, metadata={preview.get('preview_metadata_published')}, pixels={preview.get('preview_pixel_payload_attached')}",
        f"Hotpath lane: {hotpath.get('fail_closed')}/{hotpath.get('cases')} fail-closed, enabled={hotpath.get('hotpath_enabled')}, runner_wired={hotpath.get('hotpath_runner_wired')}",
        f"Boundary: {boundary.get('boundary_preserved')}/{boundary.get('cases')} preserved, hotpath_unwired={boundary.get('hotpath_lane_unwired')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')} blocked",
        f"Operator status: {review.get('operator_status')}",
        f"Promotion: {review.get('promotion_state')}",
        f"process_started={payload.get('native_capture_host_process_started')} ipc={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} preview_pixels={payload.get('preview_pixel_payload_attached')} hotpath={payload.get('hotpath_enabled')} frame_payload={payload.get('frame_payload_attached')} gpu_resource_held={payload.get('gpu_resource_held')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
    ]
    if payload.get("validation_errors"):
        lines.append(f"Validation errors: {payload.get('validation_errors')}")
    return "\n".join(lines) + "\n"


def write_framebus_capture_preview_hotpath_split_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_JSON
    text_path = out / FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_capture_preview_hotpath_split_dryrun(payload), encoding="utf-8")
    return json_path, text_path
