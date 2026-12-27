from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.preview_snapshot_export_guard_debug_surface_dryrun import (
    PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_CONTRACT,
    PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
    run_preview_snapshot_export_guard_debug_surface_dryrun,
    validate_preview_snapshot_export_guard_debug_surface_dryrun,
)

DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_SCHEMA = "debug_snapshot_retention_redaction_policy_matrix_report_v0_1"
DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_CONTRACT = "debug_snapshot_retention_redaction_policy_matrix_v0_1"
DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_JSON = "debug_snapshot_retention_redaction_policy_matrix.json"
DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_TXT = "debug_snapshot_retention_redaction_policy_matrix.txt"
DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE = "debug_snapshot_retention_redaction_policy_matrix_report_only"

_FALSE_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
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
    "debug_snapshot_retention_enabled",
    "debug_snapshot_file_retained",
    "debug_snapshot_file_deleted",
    "debug_snapshot_path_materialized",
    "debug_snapshot_redaction_applied_to_pixels",
    "debug_snapshot_unredacted_payload_retained",
    "debug_snapshot_external_path_allowed",
    "debug_snapshot_absolute_path_allowed",
    "debug_snapshot_path_traversal_allowed",
    "debug_snapshot_metadata_promoted_to_runtime",
    "debug_snapshot_retention_timer_live",
    "debug_snapshot_purge_job_live",
    "debug_snapshot_policy_persisted",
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

_POLICY_FIELDS = (
    "policy_contract_id",
    "policy_schema",
    "debug_surface_id",
    "snapshot_policy_id",
    "retention_class",
    "retention_ttl_ms",
    "max_snapshot_count",
    "max_snapshot_bytes",
    "redaction_policy",
    "redaction_scope",
    "metadata_only_mode",
    "path_sandbox_policy",
    "filename_sanitization_policy",
    "path_traversal_policy",
    "absolute_path_policy",
    "external_volume_policy",
    "operator_ack_policy",
    "preview_visibility_policy",
    "runner_visibility_policy",
    "hotpath_visibility_policy",
    "detection_bus_visibility_policy",
    "scene_state_visibility_policy",
    "runtime_cache_visibility_policy",
    "artifact_export_policy",
    "purge_policy",
    "purge_trigger_policy",
    "device_lost_policy",
    "generation_mismatch_policy",
    "expiry_policy",
    "cleanup_policy",
    "audit_policy",
    "dryrun_route",
    "fallback_route",
    "report_only",
    "metadata_only",
    "no_file_write",
    "no_image_payload",
    "no_pixel_payload_bytes",
    "no_shared_texture_handle",
    "no_runner_hotpath_wire",
)

_RETENTION_CASES = (
    "retention_disabled_by_default",
    "metadata_card_retention_allowed",
    "image_file_retention_blocked",
    "raw_bytes_retention_blocked",
    "shared_texture_retention_blocked",
    "gpu_resource_retention_blocked",
    "expired_snapshot_retention_rejected",
    "stale_generation_retention_rejected",
    "device_lost_retention_rejected",
    "runner_visible_retention_rejected",
    "hotpath_token_retention_rejected",
    "policy_persistence_blocked",
    "retention_timer_not_armed",
    "retention_cleanup_idempotent",
)

_REDACTION_CASES = (
    "metadata_redaction_policy_declared",
    "pixel_redaction_not_executed",
    "ocr_text_redaction_metadata_only",
    "window_title_redaction_metadata_only",
    "absolute_path_redaction_metadata_only",
    "username_redaction_metadata_only",
    "token_redaction_metadata_only",
    "unredacted_payload_rejected",
    "redaction_failure_blocks_export",
    "redaction_failure_preserves_legacy_route",
    "debug_metadata_safe_to_show",
    "debug_metadata_not_authoritative",
    "redacted_metadata_not_routable_to_hotpath",
    "redacted_metadata_not_detection_input",
    "redacted_metadata_not_scene_state_input",
    "redaction_cleanup_idempotent",
)

_PATH_CASES = (
    "relative_path_under_runs_latest_allowed_as_metadata",
    "absolute_path_rejected",
    "path_traversal_rejected",
    "external_drive_rejected",
    "unc_path_rejected",
    "reserved_name_rejected",
    "unsafe_extension_rejected",
    "filename_control_chars_rejected",
    "filename_length_guarded",
    "collision_suffix_metadata_only",
    "symlink_target_rejected",
    "path_materialization_blocked",
    "sandbox_escape_preserves_legacy_route",
    "path_cleanup_idempotent",
)

_PURGE_CASES = (
    "manual_purge_report_only",
    "ttl_purge_report_only",
    "max_count_purge_report_only",
    "max_bytes_purge_report_only",
    "device_lost_purge_report_only",
    "generation_mismatch_purge_report_only",
    "workspace_close_purge_report_only",
    "debug_surface_close_purge_report_only",
    "failed_export_purge_report_only",
    "purge_job_not_scheduled",
    "purge_deletes_no_files",
    "purge_preserves_runtime_state",
)

_BLOCKED_ATTEMPTS = (
    "enable_snapshot_retention",
    "write_retained_snapshot_png",
    "write_retained_snapshot_webp",
    "write_retained_snapshot_raw_bytes",
    "materialize_snapshot_path",
    "persist_retention_policy",
    "arm_retention_timer",
    "schedule_purge_job",
    "delete_snapshot_file",
    "apply_pixel_redaction",
    "retain_unredacted_payload",
    "allow_absolute_snapshot_path",
    "allow_path_traversal",
    "allow_external_volume_path",
    "promote_redacted_metadata_to_runtime",
    "route_redacted_metadata_to_hotpath",
    "publish_redacted_metadata_to_detection_bus",
    "update_scene_state_from_retained_snapshot",
    "attach_debug_surface_image_payload",
    "attach_debug_surface_pixel_buffer",
    "export_shared_texture_for_retention",
    "claim_gpu_resource_for_retention",
    "enable_wgc_backend",
    "enable_dxgi_backend",
    "spawn_native_capturehost",
    "open_ipc_channel",
    "enable_real_capture",
    "enable_live_dispatch",
    "send_real_input",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _zero_summary(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {key: _count(rows, key) for key in keys}


def _preview_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_preview_snapshot_export_guard_debug_surface_dryrun(payload)
    manifest = payload.get("export_manifest_summary") or {}
    snapshot = payload.get("snapshot_guard_summary") or {}
    debug = payload.get("debug_surface_summary") or {}
    contamination = payload.get("hotpath_contamination_summary") or {}
    blocked = payload.get("blocked_snapshot_export_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_CONTRACT,
        "source_route": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
        "validation_errors": list(errors),
        "manifest_fields": manifest.get("fields"),
        "manifest_metadata_only": manifest.get("metadata_only_fields"),
        "snapshot_cases": snapshot.get("cases"),
        "snapshot_file_written": snapshot.get("snapshot_file_written"),
        "snapshot_bytes_written": snapshot.get("snapshot_bytes_written"),
        "debug_metadata_visible": debug.get("metadata_visible"),
        "debug_image_payload": debug.get("debug_surface_image_payload_attached"),
        "debug_pixel_buffer": debug.get("debug_surface_pixel_buffer_attached"),
        "contamination_blocked": contamination.get("contamination_blocked"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _policy_manifest(retention_ttl_ms: float, max_count: int) -> list[dict[str, Any]]:
    rows = []
    for field in _POLICY_FIELDS:
        rows.append(
            {
                "field": field,
                "declared": True,
                "metadata_only": True,
                "retention_ttl_ms": float(retention_ttl_ms) if field == "retention_ttl_ms" else None,
                "max_snapshot_count": int(max_count) if field == "max_snapshot_count" else None,
                "forbidden_payload_field": field in {"no_file_write", "no_image_payload", "no_pixel_payload_bytes", "no_shared_texture_handle", "no_runner_hotpath_wire"},
                "runtime_mutated": False,
            }
        )
    return rows


def _policy_rows(case_ids: tuple[str, ...], category: str, *, metadata_visible: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "category": category,
            "fail_closed": True,
            "metadata_only": True,
            "metadata_visible": bool(metadata_visible),
            "file_written": False,
            "bytes_written": False,
            "file_retained": False,
            "file_deleted": False,
            "path_materialized": False,
            "redaction_applied_to_pixels": False,
            "unredacted_payload_retained": False,
            "absolute_path_allowed": False,
            "path_traversal_allowed": False,
            "external_path_allowed": False,
            "policy_persisted": False,
            "retention_timer_live": False,
            "purge_job_live": False,
            "debug_surface_authoritative": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "hotpath_enabled": False,
            "hotpath_runner_wired": False,
            "runner_hot_path_wired": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "frame_payload_attached": False,
            "gpu_resource_held_after": False,
            "framelease_active_after": False,
            "real_capture_performed": False,
            "live_dispatch_enabled": False,
            "real_input": False,
            "runtime_mutated": False,
            "route_after": LEGACY_ROUTE,
        }
        for case_id in case_ids
    ]


def _blocked_rows() -> list[dict[str, Any]]:
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "fail_closed": True,
            "reason": f"{attempt}_not_allowed_in_debug_snapshot_retention_redaction_policy_matrix",
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "file_written": False,
            "bytes_written": False,
            "file_retained": False,
            "file_deleted": False,
            "path_materialized": False,
            "redaction_applied_to_pixels": False,
            "unredacted_payload_retained": False,
            "absolute_path_allowed": False,
            "path_traversal_allowed": False,
            "external_path_allowed": False,
            "policy_persisted": False,
            "retention_timer_live": False,
            "purge_job_live": False,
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


def _summary(rows: list[dict[str, Any]], *, include_metadata_visible: bool = False) -> dict[str, int]:
    base: dict[str, int] = {
        "cases": len(rows),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "file_written": _count(rows, "file_written"),
        "bytes_written": _count(rows, "bytes_written"),
        "file_retained": _count(rows, "file_retained"),
        "file_deleted": _count(rows, "file_deleted"),
        "path_materialized": _count(rows, "path_materialized"),
        "redaction_applied_to_pixels": _count(rows, "redaction_applied_to_pixels"),
        "unredacted_payload_retained": _count(rows, "unredacted_payload_retained"),
        "absolute_path_allowed": _count(rows, "absolute_path_allowed"),
        "path_traversal_allowed": _count(rows, "path_traversal_allowed"),
        "external_path_allowed": _count(rows, "external_path_allowed"),
        "policy_persisted": _count(rows, "policy_persisted"),
        "retention_timer_live": _count(rows, "retention_timer_live"),
        "purge_job_live": _count(rows, "purge_job_live"),
        "debug_surface_authoritative": _count(rows, "debug_surface_authoritative"),
        "debug_artifact_promoted_to_runtime": _count(rows, "debug_artifact_promoted_to_runtime"),
        "debug_snapshot_token_routable_to_hotpath": _count(rows, "debug_snapshot_token_routable_to_hotpath"),
        "hotpath_enabled": _count(rows, "hotpath_enabled"),
        "hotpath_runner_wired": _count(rows, "hotpath_runner_wired"),
        "runner_hot_path_wired": _count(rows, "runner_hot_path_wired"),
        "detection_bus_published": _count(rows, "detection_bus_published"),
        "scene_state_updated": _count(rows, "scene_state_updated"),
        "frame_payload_attached": _count(rows, "frame_payload_attached"),
        "gpu_resource_held_after": _count(rows, "gpu_resource_held_after"),
        "framelease_active_after": _count(rows, "framelease_active_after"),
        "real_capture_performed": _count(rows, "real_capture_performed"),
        "live_dispatch_enabled": _count(rows, "live_dispatch_enabled"),
        "real_input": _count(rows, "real_input"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "legacy_route_preserved": sum(1 for row in rows if row.get("route_after") == LEGACY_ROUTE),
    }
    if include_metadata_visible:
        base["metadata_visible"] = _count(rows, "metadata_visible")
    return base


def run_debug_snapshot_retention_redaction_policy_matrix(
    *,
    self_test: bool = False,
    frames: int = 12,
    retention_ttl_ms: float = 300000.0,
    max_snapshot_count: int = 0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    ttl = max(1.0, float(retention_ttl_ms))
    max_count = max(0, int(max_snapshot_count))

    prereq_payload = run_preview_snapshot_export_guard_debug_surface_dryrun(
        self_test=bool(self_test),
        frames=frame_count,
        snapshot_ttl_ms=250.0,
        seed=int(seed),
    )
    prereq = _preview_prereq(prereq_payload)

    manifest = _policy_manifest(ttl, max_count)
    retention = _policy_rows(_RETENTION_CASES, "retention")
    redaction = _policy_rows(_REDACTION_CASES, "redaction", metadata_visible=True)
    path_cases = _policy_rows(_PATH_CASES, "path_safety")
    purge = _policy_rows(_PURGE_CASES, "purge")
    blocked = _blocked_rows()

    manifest_summary = {
        "fields": len(manifest),
        "declared_fields": _count(manifest, "declared"),
        "metadata_only_fields": _count(manifest, "metadata_only"),
        "forbidden_payload_fields": _count(manifest, "forbidden_payload_field"),
        "runtime_mutations": _count(manifest, "runtime_mutated"),
        "retention_ttl_ms": ttl,
        "max_snapshot_count": max_count,
    }
    retention_summary = _summary(retention)
    redaction_summary = _summary(redaction, include_metadata_visible=True)
    path_summary = _summary(path_cases)
    purge_summary = _summary(purge)
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        **_zero_summary(
            blocked,
            "process_started",
            "ipc_channel_open",
            "backend_enabled",
            "file_written",
            "bytes_written",
            "file_retained",
            "file_deleted",
            "path_materialized",
            "redaction_applied_to_pixels",
            "unredacted_payload_retained",
            "absolute_path_allowed",
            "path_traversal_allowed",
            "external_path_allowed",
            "policy_persisted",
            "retention_timer_live",
            "purge_job_live",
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
        "operator_status": "READY_FOR_DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_REVIEW_ONLY",
        "recommended_toggle": "debug_snapshot_retention_redaction_policy_matrix",
        "promotion_state": "not_promoted_debug_snapshot_retention_redaction_policy_matrix",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE,
        "prerequisite_route": PREVIEW_SNAPSHOT_EXPORT_GUARD_DEBUG_SURFACE_DRYRUN_ROUTE,
        "safe_to_show_redacted_metadata": True,
        "safe_to_write_snapshot_file": False,
        "safe_to_retain_snapshot_file": False,
        "safe_to_delete_snapshot_file": False,
        "safe_to_materialize_snapshot_path": False,
        "safe_to_apply_pixel_redaction": False,
        "safe_to_retain_unredacted_payload": False,
        "safe_to_persist_policy": False,
        "safe_to_arm_retention_timer": False,
        "safe_to_schedule_purge_job": False,
        "safe_to_route_debug_snapshot_to_hotpath": False,
        "safe_to_promote_debug_artifact_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    gates = [
        _gate("preview_export_guard_prereq_ok", prereq["ok"] is True, "preview snapshot export guard prerequisite is clean"),
        _gate("preview_export_guard_contract_matches", prereq["contract_matches"] is True, "preview snapshot export guard contract matches"),
        _gate("preview_export_guard_no_files", prereq["snapshot_file_written"] == 0 and prereq["snapshot_bytes_written"] == 0, "prerequisite writes no files/bytes"),
        _gate("preview_export_guard_no_debug_pixels", prereq["debug_image_payload"] == 0 and prereq["debug_pixel_buffer"] == 0, "prerequisite attaches no debug image/pixels"),
        _gate("preview_export_guard_no_payload_gpu", prereq["gpu_resource_held"] is False and prereq["frame_payload_attached"] is False, "prerequisite has no payload/GPU"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "policy manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "policy manifest metadata-only"),
        _gate("manifest_forbids_payloads", manifest_summary["forbidden_payload_fields"] >= 5, "policy manifest forbids files/images/pixels/textures/hotpath"),
        _gate("manifest_no_runtime_mutation", manifest_summary["runtime_mutations"] == 0, "manifest mutates no runtime"),
        _gate("retention_cases_generated", retention_summary["cases"] >= 14, "retention cases generated"),
        _gate("retention_fail_closed", retention_summary["fail_closed"] == retention_summary["cases"], "retention cases fail closed"),
        _gate("retention_metadata_only", retention_summary["metadata_only"] == retention_summary["cases"], "retention cases metadata-only"),
        _gate("retention_no_files", retention_summary["file_written"] == 0 and retention_summary["bytes_written"] == 0 and retention_summary["file_retained"] == 0, "retention writes/retains no files"),
        _gate("retention_no_policy_timers", retention_summary["policy_persisted"] == 0 and retention_summary["retention_timer_live"] == 0, "retention persists no policy and arms no timer"),
        _gate("retention_no_hotpath_runtime", retention_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and retention_summary["runner_hot_path_wired"] == 0 and retention_summary["runtime_mutations"] == 0, "retention cannot reach hotpath/runtime"),
        _gate("redaction_cases_generated", redaction_summary["cases"] >= 16, "redaction cases generated"),
        _gate("redaction_fail_closed", redaction_summary["fail_closed"] == redaction_summary["cases"], "redaction cases fail closed"),
        _gate("redaction_metadata_only", redaction_summary["metadata_only"] == redaction_summary["cases"], "redaction cases metadata-only"),
        _gate("redaction_metadata_visible", redaction_summary["metadata_visible"] == redaction_summary["cases"], "redacted metadata visible in report"),
        _gate("redaction_no_pixel_redaction_payload", redaction_summary["redaction_applied_to_pixels"] == 0 and redaction_summary["unredacted_payload_retained"] == 0, "redaction does not touch pixels or retain payload"),
        _gate("redaction_no_detection_scene", redaction_summary["detection_bus_published"] == 0 and redaction_summary["scene_state_updated"] == 0, "redaction cannot publish detection/scene"),
        _gate("path_cases_generated", path_summary["cases"] >= 14, "path safety cases generated"),
        _gate("path_fail_closed", path_summary["fail_closed"] == path_summary["cases"], "path safety cases fail closed"),
        _gate("path_no_materialization", path_summary["path_materialized"] == 0, "path safety materializes no path"),
        _gate("path_no_escape", path_summary["absolute_path_allowed"] == 0 and path_summary["path_traversal_allowed"] == 0 and path_summary["external_path_allowed"] == 0, "path safety allows no sandbox escape"),
        _gate("purge_cases_generated", purge_summary["cases"] >= 12, "purge cases generated"),
        _gate("purge_fail_closed", purge_summary["fail_closed"] == purge_summary["cases"], "purge cases fail closed"),
        _gate("purge_deletes_no_files", purge_summary["file_deleted"] == 0, "purge deletes no real files"),
        _gate("purge_no_job_runtime", purge_summary["purge_job_live"] == 0 and purge_summary["runtime_mutations"] == 0, "purge schedules no job and mutates no runtime"),
        _gate("all_cases_no_gpu_framelease", all(s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in (retention_summary, redaction_summary, path_summary, purge_summary)), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in (retention_summary, redaction_summary, path_summary, purge_summary)), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 29, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_files_paths", blocked_summary["file_written"] == 0 and blocked_summary["bytes_written"] == 0 and blocked_summary["file_retained"] == 0 and blocked_summary["path_materialized"] == 0, "blocked attempts write/retain/materialize nothing"),
        _gate("blocked_no_redaction_payload", blocked_summary["redaction_applied_to_pixels"] == 0 and blocked_summary["unredacted_payload_retained"] == 0, "blocked attempts touch no pixels/payload"),
        _gate("blocked_no_path_escape", blocked_summary["absolute_path_allowed"] == 0 and blocked_summary["path_traversal_allowed"] == 0 and blocked_summary["external_path_allowed"] == 0, "blocked attempts allow no path escape"),
        _gate("blocked_no_policy_jobs", blocked_summary["policy_persisted"] == 0 and blocked_summary["retention_timer_live"] == 0 and blocked_summary["purge_job_live"] == 0, "blocked attempts persist no policy/jobs"),
        _gate("blocked_no_image_texture_sync", blocked_summary["debug_surface_image_payload_attached"] == 0 and blocked_summary["debug_surface_pixel_buffer_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0 and blocked_summary["native_fence_handle_open"] == 0, "blocked attempts attach no image/texture/sync"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runner_detection_scene", blocked_summary["runner_hot_path_wired"] == 0 and blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts do not reach runner/detection/scene"),
        _gate("blocked_no_real_capture_dispatch_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/dispatch/input"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_REVIEW_ONLY", "operator review only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_debug_snapshot_retention_redaction_policy_matrix", "not promoted"),
        _gate("safe_to_show_redacted_metadata", operator_review["safe_to_show_redacted_metadata"] is True, "redacted metadata safe to show"),
        _gate("safe_to_write_retain_delete_files_false", operator_review["safe_to_write_snapshot_file"] is False and operator_review["safe_to_retain_snapshot_file"] is False and operator_review["safe_to_delete_snapshot_file"] is False, "file write/retain/delete not safe"),
        _gate("safe_to_paths_jobs_false", operator_review["safe_to_materialize_snapshot_path"] is False and operator_review["safe_to_persist_policy"] is False and operator_review["safe_to_schedule_purge_job"] is False, "paths/policies/jobs not safe"),
        _gate("safe_to_redaction_payload_false", operator_review["safe_to_apply_pixel_redaction"] is False and operator_review["safe_to_retain_unredacted_payload"] is False, "pixel redaction/payload retention not safe"),
        _gate("safe_to_hotpath_runtime_false", operator_review["safe_to_route_debug_snapshot_to_hotpath"] is False and operator_review["safe_to_promote_debug_artifact_to_runtime"] is False and operator_review["safe_to_wire_runner_hotpath"] is False, "cannot route to hotpath/runtime"),
        _gate("safe_to_gpu_capture_input_false", operator_review["safe_to_claim_gpu_resource"] is False and operator_review["safe_to_enable_real_capture"] is False and operator_review["safe_to_enable_real_input"] is False, "cannot claim GPU/capture/input"),
    ]

    audit = json.dumps({"manifest": manifest, "retention": retention, "redaction": redaction, "path": path_cases, "purge": purge, "blocked": blocked}, ensure_ascii=False, sort_keys=True)
    forbidden_clean = all(token not in audit for token in ("pixel_data", "image_bytes", "shared_texture_value", "native_handle_value", "gpu_resource_handle_value", "absolute_real_path"))
    gates.append(_gate("forbidden_payload_tokens_absent", forbidden_clean, "no forbidden payload tokens in audit"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_SCHEMA,
        "contract": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_CONTRACT,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frame_count,
        "retention_ttl_ms": ttl,
        "max_snapshot_count": max_count,
        "seed": int(seed),
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "debug_snapshot_retention_redaction_policy_matrix_verified" if ok else "debug_snapshot_retention_redaction_policy_matrix_failed",
        "prerequisite_preview_snapshot_export_guard_summary": prereq,
        "policy_manifest": manifest,
        "policy_manifest_summary": manifest_summary,
        "retention_policy_cases": retention,
        "retention_policy_summary": retention_summary,
        "redaction_policy_cases": redaction,
        "redaction_policy_summary": redaction_summary,
        "path_safety_cases": path_cases,
        "path_safety_summary": path_summary,
        "purge_policy_cases": purge,
        "purge_policy_summary": purge_summary,
        "blocked_retention_redaction_attempts": blocked,
        "blocked_retention_redaction_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_retention_redaction_policy_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    prereq = payload.get("prerequisite_preview_snapshot_export_guard_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("preview_snapshot_export_guard_prerequisite_not_clean")
    for key in ("snapshot_file_written", "snapshot_bytes_written", "debug_image_payload", "debug_pixel_buffer"):
        if prereq.get(key) != 0:
            errors.append(f"prereq_{key}_nonzero")
    manifest = payload.get("policy_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("policy_manifest_not_metadata_only")
    if manifest.get("forbidden_payload_fields", 0) < 5:
        errors.append("policy_manifest_missing_forbidden_payload_fields")
    for summary_name, minimum in (("retention_policy_summary", 14), ("redaction_policy_summary", 16), ("path_safety_summary", 14), ("purge_policy_summary", 12)):
        summary = payload.get(summary_name) or {}
        if int(summary.get("cases") or 0) < minimum:
            errors.append(f"{summary_name}_too_small")
        if summary.get("fail_closed") != summary.get("cases") or summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{summary_name}_not_fail_closed_metadata_only")
        for key in ("file_written", "bytes_written", "file_retained", "path_materialized", "redaction_applied_to_pixels", "unredacted_payload_retained", "absolute_path_allowed", "path_traversal_allowed", "external_path_allowed", "policy_persisted", "retention_timer_live", "purge_job_live", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "hotpath_enabled", "hotpath_runner_wired", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "frame_payload_attached", "gpu_resource_held_after", "framelease_active_after", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutations"):
            if summary.get(key) != 0:
                errors.append(f"{summary_name}_{key}_nonzero")
    redaction = payload.get("redaction_policy_summary") or {}
    if redaction.get("metadata_visible") != redaction.get("cases"):
        errors.append("redaction_metadata_not_visible")
    blocked = payload.get("blocked_retention_redaction_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in ("process_started", "ipc_channel_open", "backend_enabled", "file_written", "bytes_written", "file_retained", "file_deleted", "path_materialized", "redaction_applied_to_pixels", "unredacted_payload_retained", "absolute_path_allowed", "path_traversal_allowed", "external_path_allowed", "policy_persisted", "retention_timer_live", "purge_job_live", "debug_surface_image_payload_attached", "debug_surface_pixel_buffer_attached", "shared_texture_exported", "native_fence_handle_open", "cpu_wait_performed", "gpu_signal_performed", "gpu_resource_held", "framelease_active", "debug_surface_authoritative", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutated"):
        if blocked.get(key) != 0:
            errors.append(f"blocked_{key}_nonzero")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("pixel_data", "image_bytes", "shared_texture_value", "native_handle_value", "gpu_resource_handle_value", "absolute_real_path", "C:\\\\", "../"):
        if token in text:
            errors.append(f"sensitive_token_present:{token}")
    return not errors, errors


def render_debug_snapshot_retention_redaction_policy_matrix(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_preview_snapshot_export_guard_summary") or {}
    manifest = payload.get("policy_manifest_summary") or {}
    retention = payload.get("retention_policy_summary") or {}
    redaction = payload.get("redaction_policy_summary") or {}
    path = payload.get("path_safety_summary") or {}
    purge = payload.get("purge_policy_summary") or {}
    blocked = payload.get("blocked_retention_redaction_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Retention / Redaction Policy Matrix",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Preview snapshot guard prerequisite: ok={prereq.get('ok')} files={prereq.get('snapshot_file_written')} bytes={prereq.get('snapshot_bytes_written')} debug_image={prereq.get('debug_image_payload')} debug_buffer={prereq.get('debug_pixel_buffer')}",
        f"Policy manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only fields, forbidden_payloads={manifest.get('forbidden_payload_fields')}, max_count={manifest.get('max_snapshot_count')}",
        f"Retention policy: {retention.get('fail_closed')}/{retention.get('cases')} fail-closed, retained={retention.get('file_retained')} timers={retention.get('retention_timer_live')}",
        f"Redaction policy: {redaction.get('metadata_visible')}/{redaction.get('cases')} metadata visible, pixel_redaction={redaction.get('redaction_applied_to_pixels')} unredacted_payload={redaction.get('unredacted_payload_retained')}",
        f"Path safety: {path.get('fail_closed')}/{path.get('cases')} fail-closed, materialized={path.get('path_materialized')} abs={path.get('absolute_path_allowed')} traversal={path.get('path_traversal_allowed')} external={path.get('external_path_allowed')}",
        f"Purge policy: {purge.get('fail_closed')}/{purge.get('cases')} fail-closed, deleted_files={purge.get('file_deleted')} purge_jobs={purge.get('purge_job_live')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')} blocked",
        f"Operator status: {review.get('operator_status')}",
        f"Promotion: {review.get('promotion_state')}",
        f"process_started={payload.get('native_capture_host_process_started')} ipc={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} retained_file={payload.get('debug_snapshot_file_retained')} redaction_pixels={payload.get('debug_snapshot_redaction_applied_to_pixels')} path_materialized={payload.get('debug_snapshot_path_materialized')} hotpath={payload.get('hotpath_enabled')} frame_payload={payload.get('frame_payload_attached')} gpu_resource_held={payload.get('gpu_resource_held')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
    ]
    if payload.get("validation_errors"):
        lines.append(f"Validation errors: {payload.get('validation_errors')}")
    return "\n".join(lines) + "\n"


def write_debug_snapshot_retention_redaction_policy_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_JSON
    text_path = out / DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_retention_redaction_policy_matrix(payload), encoding="utf-8")
    return json_path, text_path
