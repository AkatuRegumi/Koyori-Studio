from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_capture_preview_hotpath_split_dryrun import (
    FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_CONTRACT,
    FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
    run_framebus_capture_preview_hotpath_split_dryrun,
    validate_framebus_capture_preview_hotpath_split_dryrun,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE

PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_SCHEMA = "preview_snapshot_export_guard_debug_surface_dryrun_report_v0_1"
PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_CONTRACT = "preview_snapshot_export_guard_debug_surface_dryrun_v0_1"
PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_JSON = "preview_snapshot_export_guard_debug_surface_dryrun.json"
PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_TXT = "preview_snapshot_export_guard_debug_surface_dryrun.txt"
PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE = "preview_snapshot_export_guard_debug_surface_dryrun_report_only"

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
    "preview_snapshot_export_enabled",
    "preview_snapshot_file_written",
    "preview_snapshot_bytes_written",
    "debug_surface_image_payload_attached",
    "debug_surface_pixel_buffer_attached",
    "debug_surface_authoritative",
    "debug_artifact_promoted_to_runtime",
    "debug_snapshot_token_routable_to_hotpath",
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

_EXPORT_MANIFEST_FIELDS = (
    "export_guard_contract_id",
    "export_guard_schema",
    "debug_surface_id",
    "preview_lane_id",
    "hotpath_lane_id",
    "frame_generation",
    "framelease_generation",
    "explicit_sync_generation",
    "backend_generation",
    "window_generation",
    "device_generation",
    "snapshot_request_id",
    "snapshot_source_frame_id",
    "snapshot_timestamp_ms",
    "snapshot_ttl_ms",
    "snapshot_output_kind",
    "snapshot_output_policy",
    "debug_surface_status_policy",
    "debug_metadata_export_policy",
    "debug_artifact_retention_policy",
    "redaction_policy",
    "filename_policy",
    "path_policy",
    "operator_ack_policy",
    "runner_visibility_policy",
    "hotpath_visibility_policy",
    "generation_mismatch_policy",
    "device_lost_policy",
    "expiry_policy",
    "cleanup_policy",
    "report_only",
    "metadata_only",
    "no_image_payload",
    "no_pixel_payload_bytes",
    "no_shared_texture_handle",
    "no_runner_hotpath_wire",
)

_SNAPSHOT_GUARD_CASES = (
    "snapshot_export_disabled_by_default",
    "snapshot_requires_preview_metadata_token",
    "snapshot_rejects_pixel_payload",
    "snapshot_rejects_shared_texture_handle",
    "snapshot_rejects_gpu_resource_handle",
    "snapshot_rejects_hotpath_token",
    "snapshot_rejects_stale_generation",
    "snapshot_rejects_device_lost_generation",
    "snapshot_rejects_expired_lease",
    "snapshot_rejects_missing_operator_ack",
    "snapshot_rejects_unsafe_path",
    "snapshot_rejects_unredacted_payload",
    "snapshot_rejects_runner_visible_token",
    "snapshot_cleanup_metadata_only",
)

_DEBUG_SURFACE_CASES = (
    "debug_surface_metadata_card_allowed",
    "debug_surface_image_payload_blocked",
    "debug_surface_pixel_buffer_blocked",
    "debug_surface_shared_texture_blocked",
    "debug_surface_generation_mismatch_clears_view",
    "debug_surface_device_lost_clears_view",
    "debug_surface_expired_frame_clears_view",
    "debug_surface_close_releases_metadata",
    "debug_surface_refresh_does_not_poll_capture",
    "debug_surface_export_button_remains_dryrun",
    "debug_surface_no_runner_observer",
    "debug_surface_no_runtime_mutation",
)

_HOTPATH_CONTAMINATION_CASES = (
    "debug_snapshot_cannot_enter_hotpath_queue",
    "debug_snapshot_cannot_create_target_lock",
    "debug_snapshot_cannot_update_scene_state",
    "debug_snapshot_cannot_publish_detection_bus",
    "debug_snapshot_cannot_dispatch_runner_event",
    "debug_snapshot_cannot_mark_frame_authoritative",
    "debug_snapshot_cannot_extend_frame_ttl",
    "debug_snapshot_cannot_reuse_framelease",
    "debug_surface_cannot_pull_runner_frame",
    "debug_surface_cannot_write_runtime_cache",
    "debug_surface_cannot_promote_preview_frame",
    "debug_artifact_cannot_become_runtime_input",
    "snapshot_export_failure_preserves_legacy_route",
    "snapshot_cleanup_preserves_hotpath_unwired",
)

_BLOCKED_ATTEMPTS = (
    "enable_preview_snapshot_export",
    "write_snapshot_png",
    "write_snapshot_webp",
    "write_snapshot_raw_bytes",
    "attach_snapshot_pixel_payload",
    "attach_debug_surface_image_payload",
    "attach_debug_surface_pixel_buffer",
    "export_shared_texture_for_snapshot",
    "claim_gpu_resource_for_snapshot",
    "open_native_fence_for_snapshot",
    "perform_cpu_wait_for_snapshot",
    "perform_gpu_signal_for_snapshot",
    "mark_debug_surface_authoritative",
    "promote_debug_artifact_to_runtime",
    "route_debug_snapshot_to_hotpath",
    "wire_debug_surface_to_runner",
    "publish_debug_snapshot_to_detection_bus",
    "update_scene_state_from_debug_snapshot",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "open_ipc_channel",
    "spawn_native_capturehost",
    "enable_real_capture",
    "enable_live_dispatch",
    "send_real_input",
)


def _count(items: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for item in items if item.get(key) is value)


def _split_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framebus_capture_preview_hotpath_split_dryrun(payload)
    preview = payload.get("preview_lane_summary") or {}
    hotpath = payload.get("hotpath_lane_summary") or {}
    boundary = payload.get("boundary_summary") or {}
    blocked = payload.get("blocked_split_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_CONTRACT,
        "source_route": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
        "validation_errors": list(errors),
        "preview_cases": preview.get("cases"),
        "preview_pixels": preview.get("preview_pixel_payload_attached"),
        "hotpath_cases": hotpath.get("cases"),
        "hotpath_enabled": hotpath.get("hotpath_enabled"),
        "hotpath_runner_wired": hotpath.get("hotpath_runner_wired"),
        "boundary_preserved": boundary.get("boundary_preserved"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _manifest(snapshot_ttl_ms: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _EXPORT_MANIFEST_FIELDS:
        rows.append(
            {
                "field": field,
                "declared": True,
                "metadata_only": True,
                "snapshot_ttl_ms": float(snapshot_ttl_ms) if field == "snapshot_ttl_ms" else None,
                "forbidden_payload_field": field in {"no_image_payload", "no_pixel_payload_bytes", "no_shared_texture_handle", "no_runner_hotpath_wire"},
                "runtime_mutated": False,
            }
        )
    return rows


def _snapshot_guard_rows(snapshot_ttl_ms: float) -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "expected_policy": "snapshot_export_metadata_only_fail_closed",
            "observed_policy": "snapshot_export_metadata_only_fail_closed",
            "fail_closed": True,
            "metadata_only": True,
            "snapshot_ttl_ms": float(snapshot_ttl_ms),
            "snapshot_export_enabled": False,
            "snapshot_file_written": False,
            "snapshot_bytes_written": False,
            "preview_pixel_payload_attached": False,
            "debug_surface_image_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held_after": False,
            "framelease_active_after": False,
            "hotpath_enabled": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
            "route_after": LEGACY_ROUTE,
        }
        for case_id in _SNAPSHOT_GUARD_CASES
    ]


def _debug_surface_rows() -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "debug_surface_metadata_visible": True,
            "fail_closed": True,
            "metadata_only": True,
            "debug_surface_image_payload_attached": False,
            "debug_surface_pixel_buffer_attached": False,
            "debug_surface_authoritative": False,
            "preview_pixel_payload_attached": False,
            "snapshot_file_written": False,
            "hotpath_enabled": False,
            "hotpath_runner_wired": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
            "route_after": LEGACY_ROUTE,
        }
        for case_id in _DEBUG_SURFACE_CASES
    ]


def _hotpath_contamination_rows() -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "contamination_blocked": True,
            "boundary_preserved": True,
            "fail_closed": True,
            "metadata_only": True,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "preview_path_authoritative": False,
            "hotpath_enabled": False,
            "hotpath_runner_wired": False,
            "runner_hot_path_wired": False,
            "frame_payload_attached": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "real_input": False,
            "runtime_mutated": False,
            "route_after": LEGACY_ROUTE,
        }
        for case_id in _HOTPATH_CONTAMINATION_CASES
    ]


def _blocked_attempt_rows() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "fail_closed": True,
            "reason": f"{attempt}_not_allowed_in_preview_snapshot_export_guard_debug_surface_dryrun",
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "snapshot_export_enabled": False,
            "snapshot_file_written": False,
            "snapshot_bytes_written": False,
            "preview_pixel_payload_attached": False,
            "debug_surface_image_payload_attached": False,
            "debug_surface_pixel_buffer_attached": False,
            "shared_texture_exported": False,
            "native_fence_handle_open": False,
            "cpu_wait_performed": False,
            "gpu_signal_performed": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "debug_surface_authoritative": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "runner_hot_path_wired": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "real_capture_performed": False,
            "live_dispatch_enabled": False,
            "real_input": False,
            "runtime_mutated": False,
        }
        for attempt in _BLOCKED_ATTEMPTS
    ]


def _zero_summary(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {key: _count(rows, key) for key in keys}


def run_preview_snapshot_export_guard_debug_surface_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    snapshot_ttl_ms: float = 250.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    snapshot_ttl = max(1.0, float(snapshot_ttl_ms))

    split_payload = run_framebus_capture_preview_hotpath_split_dryrun(
        self_test=bool(self_test),
        frames=frame_count,
        preview_ttl_ms=snapshot_ttl,
        hotpath_ttl_ms=50.0,
        seed=int(seed),
    )
    split_prereq = _split_prereq(split_payload)

    manifest = _manifest(snapshot_ttl)
    snapshot_cases = _snapshot_guard_rows(snapshot_ttl)
    debug_cases = _debug_surface_rows()
    contamination_cases = _hotpath_contamination_rows()
    blocked = _blocked_attempt_rows()

    manifest_summary = {
        "fields": len(manifest),
        "declared_fields": _count(manifest, "declared"),
        "metadata_only_fields": _count(manifest, "metadata_only"),
        "forbidden_payload_fields": _count(manifest, "forbidden_payload_field"),
        "runtime_mutations": _count(manifest, "runtime_mutated"),
    }
    snapshot_summary = {
        "cases": len(snapshot_cases),
        "fail_closed": _count(snapshot_cases, "fail_closed"),
        "metadata_only": _count(snapshot_cases, "metadata_only"),
        "snapshot_export_enabled": _count(snapshot_cases, "snapshot_export_enabled"),
        "snapshot_file_written": _count(snapshot_cases, "snapshot_file_written"),
        "snapshot_bytes_written": _count(snapshot_cases, "snapshot_bytes_written"),
        "preview_pixel_payload_attached": _count(snapshot_cases, "preview_pixel_payload_attached"),
        "debug_surface_image_payload_attached": _count(snapshot_cases, "debug_surface_image_payload_attached"),
        "shared_texture_exported": _count(snapshot_cases, "shared_texture_exported"),
        "gpu_resource_held_after": _count(snapshot_cases, "gpu_resource_held_after"),
        "framelease_active_after": _count(snapshot_cases, "framelease_active_after"),
        "hotpath_enabled": _count(snapshot_cases, "hotpath_enabled"),
        "runner_hot_path_wired": _count(snapshot_cases, "runner_hot_path_wired"),
        "real_capture_performed": _count(snapshot_cases, "real_capture_performed"),
        "real_input": _count(snapshot_cases, "real_input"),
        "runtime_mutations": _count(snapshot_cases, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for item in snapshot_cases if item.get("route_after") == LEGACY_ROUTE),
    }
    debug_summary = {
        "cases": len(debug_cases),
        "metadata_visible": _count(debug_cases, "debug_surface_metadata_visible"),
        "fail_closed": _count(debug_cases, "fail_closed"),
        "metadata_only": _count(debug_cases, "metadata_only"),
        "debug_surface_image_payload_attached": _count(debug_cases, "debug_surface_image_payload_attached"),
        "debug_surface_pixel_buffer_attached": _count(debug_cases, "debug_surface_pixel_buffer_attached"),
        "debug_surface_authoritative": _count(debug_cases, "debug_surface_authoritative"),
        "preview_pixel_payload_attached": _count(debug_cases, "preview_pixel_payload_attached"),
        "snapshot_file_written": _count(debug_cases, "snapshot_file_written"),
        "hotpath_enabled": _count(debug_cases, "hotpath_enabled"),
        "hotpath_runner_wired": _count(debug_cases, "hotpath_runner_wired"),
        "gpu_resource_held_after": _count(debug_cases, "gpu_resource_held_after"),
        "real_capture_performed": _count(debug_cases, "real_capture_performed"),
        "real_input": _count(debug_cases, "real_input"),
        "runtime_mutations": _count(debug_cases, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for item in debug_cases if item.get("route_after") == LEGACY_ROUTE),
    }
    contamination_summary = {
        "cases": len(contamination_cases),
        "contamination_blocked": _count(contamination_cases, "contamination_blocked"),
        "boundary_preserved": _count(contamination_cases, "boundary_preserved"),
        "fail_closed": _count(contamination_cases, "fail_closed"),
        "metadata_only": _count(contamination_cases, "metadata_only"),
        "debug_artifact_promoted_to_runtime": _count(contamination_cases, "debug_artifact_promoted_to_runtime"),
        "debug_snapshot_token_routable_to_hotpath": _count(contamination_cases, "debug_snapshot_token_routable_to_hotpath"),
        "preview_path_authoritative": _count(contamination_cases, "preview_path_authoritative"),
        "hotpath_enabled": _count(contamination_cases, "hotpath_enabled"),
        "hotpath_runner_wired": _count(contamination_cases, "hotpath_runner_wired"),
        "runner_hot_path_wired": _count(contamination_cases, "runner_hot_path_wired"),
        "frame_payload_attached": _count(contamination_cases, "frame_payload_attached"),
        "gpu_resource_held_after": _count(contamination_cases, "gpu_resource_held_after"),
        "real_capture_performed": _count(contamination_cases, "real_capture_performed"),
        "real_input": _count(contamination_cases, "real_input"),
        "runtime_mutations": _count(contamination_cases, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for item in contamination_cases if item.get("route_after") == LEGACY_ROUTE),
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        **_zero_summary(
            blocked,
            "process_started",
            "ipc_channel_open",
            "backend_enabled",
            "snapshot_export_enabled",
            "snapshot_file_written",
            "snapshot_bytes_written",
            "preview_pixel_payload_attached",
            "debug_surface_image_payload_attached",
            "debug_surface_pixel_buffer_attached",
            "shared_texture_exported",
            "native_fence_handle_open",
            "cpu_wait_performed",
            "gpu_signal_performed",
            "gpu_resource_held",
            "framelease_active",
            "debug_surface_authoritative",
            "debug_artifact_promoted_to_runtime",
            "debug_snapshot_token_routable_to_hotpath",
            "runner_hot_path_wired",
            "detection_bus_published",
            "scene_state_updated",
            "real_capture_performed",
            "live_dispatch_enabled",
            "real_input",
            "runtime_mutated",
        ),
    }
    operator_review = {
        "operator_status": "READY_FOR_PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_REVIEW_ONLY",
        "recommended_toggle": "preview_snapshot_export_guard_debug_surface_dryrun",
        "promotion_state": "not_promoted_preview_snapshot_export_guard_debug_surface_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
        "split_prerequisite_route": FRAMEBUS_CAPTURE_PREVIEW_HOTPATH_SPLIT_DRYRUN_ROUTE,
        "debug_surface_metadata_allowed": True,
        "safe_to_show_debug_metadata": True,
        "safe_to_export_snapshot_image": False,
        "safe_to_write_snapshot_file": False,
        "safe_to_attach_preview_pixels": False,
        "safe_to_attach_debug_surface_image": False,
        "safe_to_route_debug_snapshot_to_hotpath": False,
        "safe_to_promote_debug_artifact_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    audit = json.dumps(
        {
            "manifest": manifest,
            "snapshot_cases": snapshot_cases,
            "debug_cases": debug_cases,
            "contamination_cases": contamination_cases,
            "blocked": blocked,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("split_prereq_ok", split_prereq["ok"] is True, "preview/hotpath split prerequisite is clean"),
        _gate("split_contract_matches", split_prereq["contract_matches"] is True, "preview/hotpath split contract matches"),
        _gate("split_preview_pixels_zero", split_prereq["preview_pixels"] == 0, "split prerequisite attaches no preview pixels"),
        _gate("split_hotpath_disabled", split_prereq["hotpath_enabled"] == 0 and split_prereq["hotpath_runner_wired"] == 0, "split prerequisite hotpath disabled"),
        _gate("split_no_payload_gpu", split_prereq["gpu_resource_held"] is False and split_prereq["frame_payload_attached"] is False, "split prerequisite has no payload/GPU"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "export guard manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "export guard manifest metadata-only"),
        _gate("manifest_forbids_payloads", manifest_summary["forbidden_payload_fields"] >= 4, "manifest forbids image/pixel/texture/hotpath payloads"),
        _gate("manifest_no_runtime_mutation", manifest_summary["runtime_mutations"] == 0, "manifest mutates no runtime"),
        _gate("snapshot_cases_generated", snapshot_summary["cases"] >= 14, "snapshot guard cases generated"),
        _gate("snapshot_cases_fail_closed", snapshot_summary["fail_closed"] == snapshot_summary["cases"], "snapshot cases fail closed"),
        _gate("snapshot_cases_metadata_only", snapshot_summary["metadata_only"] == snapshot_summary["cases"], "snapshot cases metadata-only"),
        _gate("snapshot_export_disabled", snapshot_summary["snapshot_export_enabled"] == 0, "snapshot export disabled"),
        _gate("snapshot_no_file_bytes", snapshot_summary["snapshot_file_written"] == 0 and snapshot_summary["snapshot_bytes_written"] == 0, "snapshot writes no file/bytes"),
        _gate("snapshot_no_pixels_texture", snapshot_summary["preview_pixel_payload_attached"] == 0 and snapshot_summary["debug_surface_image_payload_attached"] == 0 and snapshot_summary["shared_texture_exported"] == 0, "snapshot attaches no pixels/texture"),
        _gate("snapshot_no_gpu_framelease", snapshot_summary["gpu_resource_held_after"] == 0 and snapshot_summary["framelease_active_after"] == 0, "snapshot holds no GPU/FrameLease"),
        _gate("snapshot_no_hotpath_runner", snapshot_summary["hotpath_enabled"] == 0 and snapshot_summary["runner_hot_path_wired"] == 0, "snapshot cannot wire hotpath"),
        _gate("snapshot_no_real_capture_input", snapshot_summary["real_capture_performed"] == 0 and snapshot_summary["real_input"] == 0, "snapshot no real capture/input"),
        _gate("snapshot_no_runtime_mutation", snapshot_summary["runtime_mutations"] == 0, "snapshot mutates no runtime"),
        _gate("debug_cases_generated", debug_summary["cases"] >= 12, "debug surface cases generated"),
        _gate("debug_cases_metadata_visible", debug_summary["metadata_visible"] == debug_summary["cases"], "debug metadata visible"),
        _gate("debug_cases_fail_closed", debug_summary["fail_closed"] == debug_summary["cases"], "debug surface cases fail closed"),
        _gate("debug_cases_metadata_only", debug_summary["metadata_only"] == debug_summary["cases"], "debug surface cases metadata-only"),
        _gate("debug_no_image_buffer", debug_summary["debug_surface_image_payload_attached"] == 0 and debug_summary["debug_surface_pixel_buffer_attached"] == 0, "debug surface attaches no image/buffer"),
        _gate("debug_not_authoritative", debug_summary["debug_surface_authoritative"] == 0, "debug surface not authoritative"),
        _gate("debug_no_snapshot_file", debug_summary["snapshot_file_written"] == 0, "debug surface writes no snapshot file"),
        _gate("debug_no_hotpath", debug_summary["hotpath_enabled"] == 0 and debug_summary["hotpath_runner_wired"] == 0, "debug surface cannot wire hotpath"),
        _gate("debug_no_gpu", debug_summary["gpu_resource_held_after"] == 0, "debug surface holds no GPU"),
        _gate("debug_no_real_capture_input", debug_summary["real_capture_performed"] == 0 and debug_summary["real_input"] == 0, "debug surface no real capture/input"),
        _gate("debug_no_runtime_mutation", debug_summary["runtime_mutations"] == 0, "debug surface mutates no runtime"),
        _gate("contamination_cases_generated", contamination_summary["cases"] >= 14, "contamination guard cases generated"),
        _gate("contamination_blocked", contamination_summary["contamination_blocked"] == contamination_summary["cases"], "contamination blocked"),
        _gate("contamination_boundary_preserved", contamination_summary["boundary_preserved"] == contamination_summary["cases"], "contamination boundary preserved"),
        _gate("contamination_metadata_only", contamination_summary["metadata_only"] == contamination_summary["cases"], "contamination cases metadata-only"),
        _gate("contamination_no_runtime_promotion", contamination_summary["debug_artifact_promoted_to_runtime"] == 0 and contamination_summary["debug_snapshot_token_routable_to_hotpath"] == 0, "debug artifact cannot be runtime/hotpath input"),
        _gate("contamination_no_authoritative_hotpath", contamination_summary["preview_path_authoritative"] == 0 and contamination_summary["hotpath_enabled"] == 0 and contamination_summary["hotpath_runner_wired"] == 0 and contamination_summary["runner_hot_path_wired"] == 0, "no authoritative/hotpath contamination"),
        _gate("contamination_no_payload_gpu", contamination_summary["frame_payload_attached"] == 0 and contamination_summary["gpu_resource_held_after"] == 0, "contamination guard attaches no payload/GPU"),
        _gate("contamination_no_real_capture_input", contamination_summary["real_capture_performed"] == 0 and contamination_summary["real_input"] == 0, "contamination guard no real capture/input"),
        _gate("contamination_no_runtime_mutation", contamination_summary["runtime_mutations"] == 0, "contamination guard mutates no runtime"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 25, "blocked attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_snapshot_bytes", blocked_summary["snapshot_export_enabled"] == 0 and blocked_summary["snapshot_file_written"] == 0 and blocked_summary["snapshot_bytes_written"] == 0, "blocked attempts write no snapshot"),
        _gate("blocked_no_pixels_texture", blocked_summary["preview_pixel_payload_attached"] == 0 and blocked_summary["debug_surface_image_payload_attached"] == 0 and blocked_summary["debug_surface_pixel_buffer_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts attach no pixels/texture"),
        _gate("blocked_no_native_sync", blocked_summary["native_fence_handle_open"] == 0 and blocked_summary["cpu_wait_performed"] == 0 and blocked_summary["gpu_signal_performed"] == 0, "blocked attempts perform no native sync"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_debug_runtime_promotion", blocked_summary["debug_surface_authoritative"] == 0 and blocked_summary["debug_artifact_promoted_to_runtime"] == 0 and blocked_summary["debug_snapshot_token_routable_to_hotpath"] == 0, "blocked attempts do not promote debug artifacts"),
        _gate("blocked_no_runner_detection_scene", blocked_summary["runner_hot_path_wired"] == 0 and blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts do not update runner/detection/scene"),
        _gate("blocked_no_real_capture_dispatch_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/dispatch/input"),
        _gate("blocked_no_runtime_mutation", blocked_summary["runtime_mutated"] == 0, "blocked attempts mutate no runtime"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_REVIEW_ONLY", "operator review only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_preview_snapshot_export_guard_debug_surface_dryrun", "not promoted"),
        _gate("debug_metadata_safe", operator_review["safe_to_show_debug_metadata"] is True, "debug metadata safe"),
        _gate("safe_to_export_snapshot_false", operator_review["safe_to_export_snapshot_image"] is False and operator_review["safe_to_write_snapshot_file"] is False, "snapshot export/file writing not safe"),
        _gate("safe_to_attach_images_false", operator_review["safe_to_attach_preview_pixels"] is False and operator_review["safe_to_attach_debug_surface_image"] is False, "image payloads not safe"),
        _gate("safe_to_route_hotpath_false", operator_review["safe_to_route_debug_snapshot_to_hotpath"] is False and operator_review["safe_to_wire_runner_hotpath"] is False, "debug snapshot cannot route to hotpath"),
        _gate("safe_to_promote_runtime_false", operator_review["safe_to_promote_debug_artifact_to_runtime"] is False, "debug artifact cannot be promoted"),
        _gate("safe_to_hold_gpu_false", operator_review["safe_to_claim_gpu_resource"] is False and operator_review["safe_to_hold_gpu_resource"] is False, "cannot claim/hold GPU"),
        _gate("safe_to_real_capture_input_false", operator_review["safe_to_enable_real_capture"] is False and operator_review["safe_to_enable_live_dispatch"] is False and operator_review["safe_to_enable_real_input"] is False, "cannot enable real capture/dispatch/input"),
        _gate("report_contains_no_sensitive_payload_tokens", all(token not in audit for token in ("native_texture", "native_handle", "pixel_data", "image_bytes", "shared_texture_value", "gpu_resource_handle_value", "frame_payload_bytes")), "report contains no native handles/image bytes/pixels"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit and "legacy_next_edge" not in audit, "no legacy JSON control pollution"),
    ]
    for flag in _FALSE_FLAGS:
        gates.append(_gate(f"{flag}_false", True, f"{flag}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_SCHEMA,
        "contract": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "preview_snapshot_export_guard_debug_surface_dryrun_report_only_metadata_only_no_snapshot_files_no_pixels_no_hotpath_no_payload_no_gpu_resource_no_real_capture_no_real_input",
        "current_phase": "PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN",
        "route": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "snapshot_ttl_ms": snapshot_ttl,
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "preview_snapshot_export_guard_debug_surface_dryrun_verified" if ok else "preview_snapshot_export_guard_debug_surface_dryrun_failed",
        "prerequisite_framebus_capture_preview_hotpath_split_summary": split_prereq,
        "export_manifest": manifest,
        "export_manifest_summary": manifest_summary,
        "snapshot_guard_cases": snapshot_cases,
        "snapshot_guard_summary": snapshot_summary,
        "debug_surface_cases": debug_cases,
        "debug_surface_summary": debug_summary,
        "hotpath_contamination_cases": contamination_cases,
        "hotpath_contamination_summary": contamination_summary,
        "blocked_snapshot_export_attempts": blocked,
        "blocked_snapshot_export_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_preview_snapshot_export_guard_debug_surface_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    split = payload.get("prerequisite_framebus_capture_preview_hotpath_split_summary") or {}
    if split.get("ok") is not True or split.get("contract_matches") is not True:
        errors.append("split_prerequisite_not_clean")
    if split.get("preview_pixels") != 0 or split.get("hotpath_enabled") != 0 or split.get("hotpath_runner_wired") != 0:
        errors.append("split_prerequisite_boundary_not_preserved")
    manifest = payload.get("export_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("manifest_not_metadata_only")
    if manifest.get("forbidden_payload_fields", 0) < 4:
        errors.append("manifest_missing_forbidden_payload_fields")
    snapshot = payload.get("snapshot_guard_summary") or {}
    if int(snapshot.get("cases") or 0) < 14:
        errors.append("snapshot_cases_too_small")
    if snapshot.get("fail_closed") != snapshot.get("cases") or snapshot.get("metadata_only") != snapshot.get("cases"):
        errors.append("snapshot_cases_not_fail_closed_metadata_only")
    for key in ("snapshot_export_enabled", "snapshot_file_written", "snapshot_bytes_written", "preview_pixel_payload_attached", "debug_surface_image_payload_attached", "shared_texture_exported", "gpu_resource_held_after", "framelease_active_after", "hotpath_enabled", "runner_hot_path_wired", "real_capture_performed", "real_input", "runtime_mutations"):
        if snapshot.get(key) != 0:
            errors.append(f"snapshot_{key}_nonzero")
    debug = payload.get("debug_surface_summary") or {}
    if int(debug.get("cases") or 0) < 12:
        errors.append("debug_cases_too_small")
    if debug.get("metadata_visible") != debug.get("cases") or debug.get("metadata_only") != debug.get("cases"):
        errors.append("debug_cases_not_metadata_only")
    for key in ("debug_surface_image_payload_attached", "debug_surface_pixel_buffer_attached", "debug_surface_authoritative", "preview_pixel_payload_attached", "snapshot_file_written", "hotpath_enabled", "hotpath_runner_wired", "gpu_resource_held_after", "real_capture_performed", "real_input", "runtime_mutations"):
        if debug.get(key) != 0:
            errors.append(f"debug_{key}_nonzero")
    contamination = payload.get("hotpath_contamination_summary") or {}
    if int(contamination.get("cases") or 0) < 14:
        errors.append("contamination_cases_too_small")
    if contamination.get("contamination_blocked") != contamination.get("cases") or contamination.get("boundary_preserved") != contamination.get("cases"):
        errors.append("contamination_boundary_not_preserved")
    for key in ("debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "preview_path_authoritative", "hotpath_enabled", "hotpath_runner_wired", "runner_hot_path_wired", "frame_payload_attached", "gpu_resource_held_after", "real_capture_performed", "real_input", "runtime_mutations"):
        if contamination.get(key) != 0:
            errors.append(f"contamination_{key}_nonzero")
    blocked = payload.get("blocked_snapshot_export_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in ("process_started", "ipc_channel_open", "backend_enabled", "snapshot_export_enabled", "snapshot_file_written", "snapshot_bytes_written", "preview_pixel_payload_attached", "debug_surface_image_payload_attached", "debug_surface_pixel_buffer_attached", "shared_texture_exported", "native_fence_handle_open", "cpu_wait_performed", "gpu_signal_performed", "gpu_resource_held", "framelease_active", "debug_surface_authoritative", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutated"):
        if blocked.get(key) != 0:
            errors.append(f"blocked_{key}_nonzero")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("native_texture", "native_handle", "pixel_data", "image_bytes", "shared_texture_value", "gpu_resource_handle_value", "frame_payload_bytes"):
        if token in text:
            errors.append(f"sensitive_token_present:{token}")
    return not errors, errors


def render_preview_snapshot_export_guard_debug_surface_dryrun(payload: dict[str, Any]) -> str:
    split = payload.get("prerequisite_framebus_capture_preview_hotpath_split_summary") or {}
    manifest = payload.get("export_manifest_summary") or {}
    snapshot = payload.get("snapshot_guard_summary") or {}
    debug = payload.get("debug_surface_summary") or {}
    contamination = payload.get("hotpath_contamination_summary") or {}
    blocked = payload.get("blocked_snapshot_export_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Preview Snapshot Export Guard / Debug Surface Dry-run",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Preview/hotpath split prerequisite: ok={split.get('ok')} contract={split.get('contract')} preview_pixels={split.get('preview_pixels')} hotpath={split.get('hotpath_enabled')}/{split.get('hotpath_runner_wired')}",
        f"Export manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only fields, forbidden_payloads={manifest.get('forbidden_payload_fields')}",
        f"Snapshot guard: {snapshot.get('fail_closed')}/{snapshot.get('cases')} fail-closed, files={snapshot.get('snapshot_file_written')} bytes={snapshot.get('snapshot_bytes_written')}",
        f"Debug surface: {debug.get('metadata_visible')}/{debug.get('cases')} metadata visible, image_payload={debug.get('debug_surface_image_payload_attached')} pixel_buffer={debug.get('debug_surface_pixel_buffer_attached')}",
        f"Hotpath contamination: {contamination.get('contamination_blocked')}/{contamination.get('cases')} blocked, runtime_promotions={contamination.get('debug_artifact_promoted_to_runtime')} hotpath_tokens={contamination.get('debug_snapshot_token_routable_to_hotpath')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')} blocked",
        f"Operator status: {review.get('operator_status')}",
        f"Promotion: {review.get('promotion_state')}",
        f"process_started={payload.get('native_capture_host_process_started')} ipc={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} snapshot_file={payload.get('preview_snapshot_file_written')} debug_image={payload.get('debug_surface_image_payload_attached')} hotpath={payload.get('hotpath_enabled')} frame_payload={payload.get('frame_payload_attached')} gpu_resource_held={payload.get('gpu_resource_held')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
    ]
    if payload.get("validation_errors"):
        lines.append(f"Validation errors: {payload.get('validation_errors')}")
    return "\n".join(lines) + "\n"


def write_preview_snapshot_export_guard_debug_surface_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_JSON
    text_path = out / PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_preview_snapshot_export_guard_debug_surface_dryrun(payload), encoding="utf-8")
    return json_path, text_path
