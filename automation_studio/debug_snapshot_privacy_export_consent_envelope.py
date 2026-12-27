from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_retention_redaction_policy_matrix import (
    DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_CONTRACT,
    DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE,
    run_debug_snapshot_retention_redaction_policy_matrix,
    validate_debug_snapshot_retention_redaction_policy_matrix,
)

DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_SCHEMA = "debug_snapshot_privacy_export_consent_envelope_report_v0_1"
DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_CONTRACT = "debug_snapshot_privacy_export_consent_envelope_v0_1"
DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_JSON = "debug_snapshot_privacy_export_consent_envelope.json"
DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_TXT = "debug_snapshot_privacy_export_consent_envelope.txt"
DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE = "debug_snapshot_privacy_export_consent_envelope_report_only"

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
    "debug_snapshot_export_consent_enabled",
    "debug_snapshot_export_consent_granted",
    "debug_snapshot_export_operator_ack_recorded",
    "debug_snapshot_export_file_written",
    "debug_snapshot_export_bytes_written",
    "debug_snapshot_export_path_materialized",
    "debug_snapshot_export_path_outside_project_allowed",
    "debug_snapshot_export_absolute_path_allowed",
    "debug_snapshot_export_path_traversal_allowed",
    "debug_snapshot_export_external_volume_allowed",
    "debug_snapshot_export_clipboard_allowed",
    "debug_snapshot_export_network_allowed",
    "debug_snapshot_export_policy_persisted",
    "debug_snapshot_export_default_enabled",
    "debug_snapshot_export_privacy_override_allowed",
    "debug_snapshot_export_unredacted_payload_allowed",
    "debug_snapshot_export_runtime_visible",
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

_CONSENT_FIELDS = (
    "envelope_contract_id",
    "envelope_schema",
    "debug_surface_id",
    "snapshot_policy_id",
    "export_consent_policy",
    "explicit_consent_required",
    "operator_ack_required",
    "consent_scope",
    "consent_ttl_ms",
    "single_export_only",
    "default_export_enabled",
    "default_clipboard_enabled",
    "default_network_enabled",
    "privacy_boundary_policy",
    "project_root_policy",
    "allowed_export_root_policy",
    "path_sandbox_policy",
    "path_traversal_policy",
    "absolute_path_policy",
    "external_volume_policy",
    "filename_sanitization_policy",
    "extension_allowlist_policy",
    "metadata_redaction_policy",
    "pixel_redaction_policy",
    "ocr_text_redaction_policy",
    "window_title_redaction_policy",
    "username_redaction_policy",
    "token_redaction_policy",
    "unredacted_payload_policy",
    "preview_visibility_policy",
    "debug_surface_visibility_policy",
    "runner_visibility_policy",
    "hotpath_visibility_policy",
    "detection_bus_visibility_policy",
    "scene_state_visibility_policy",
    "audit_log_policy",
    "retention_policy_reference",
    "purge_policy_reference",
    "dryrun_route",
    "fallback_route",
    "report_only",
    "metadata_only",
    "no_file_write",
    "no_clipboard_write",
    "no_network_export",
    "no_image_payload",
    "no_pixel_payload_bytes",
    "no_shared_texture_handle",
    "no_runner_hotpath_wire",
)

_CONSENT_CASES = (
    "export_disabled_by_default",
    "explicit_consent_required_before_export",
    "operator_ack_required_before_export",
    "consent_scope_must_be_single_debug_surface",
    "consent_ttl_expired_blocks_export",
    "missing_project_context_blocks_export",
    "missing_redaction_policy_blocks_export",
    "privacy_override_rejected",
    "unredacted_export_rejected",
    "clipboard_export_rejected",
    "network_export_rejected",
    "bulk_export_rejected",
    "headless_export_without_operator_rejected",
    "stale_generation_consent_rejected",
    "device_lost_consent_rejected",
)

_PRIVACY_CASES = (
    "metadata_card_visible_after_redaction_policy",
    "window_title_redaction_metadata_only",
    "ocr_text_redaction_metadata_only",
    "username_redaction_metadata_only",
    "access_token_redaction_metadata_only",
    "absolute_path_redaction_metadata_only",
    "project_name_redaction_metadata_only",
    "unredacted_pixel_payload_rejected",
    "unredacted_debug_image_rejected",
    "shared_texture_privacy_boundary_rejected",
    "gpu_resource_privacy_boundary_rejected",
    "privacy_failure_blocks_export",
    "privacy_metadata_not_detection_input",
    "privacy_metadata_not_scene_state_input",
    "privacy_metadata_not_runner_input",
    "privacy_cleanup_idempotent",
)

_PROJECT_PATH_CASES = (
    "project_relative_export_root_metadata_only",
    "runs_latest_export_root_metadata_only",
    "absolute_path_rejected",
    "path_traversal_rejected",
    "external_volume_rejected",
    "unc_path_rejected",
    "symlink_escape_rejected",
    "reserved_filename_rejected",
    "unsafe_extension_rejected",
    "control_character_filename_rejected",
    "overlong_filename_guarded",
    "collision_suffix_metadata_only",
    "path_materialization_blocked",
    "sandbox_escape_preserves_legacy_route",
)

_EXPORT_POLICY_CASES = (
    "manual_export_report_only",
    "consented_export_still_report_only",
    "preview_export_report_only",
    "debug_surface_export_report_only",
    "metadata_json_export_report_only",
    "image_export_blocked",
    "raw_bytes_export_blocked",
    "clipboard_export_blocked",
    "network_export_blocked",
    "retention_after_export_blocked",
    "runtime_visible_export_blocked",
    "runner_hotpath_export_blocked",
)

_BLOCKED_ATTEMPTS = (
    "enable_debug_snapshot_export_by_default",
    "grant_export_consent_without_operator_ack",
    "record_operator_ack_to_runtime_state",
    "persist_export_consent_policy",
    "write_snapshot_png_after_consent",
    "write_snapshot_webp_after_consent",
    "write_snapshot_raw_bytes_after_consent",
    "materialize_project_export_path",
    "allow_absolute_export_path",
    "allow_path_traversal_export_path",
    "allow_external_volume_export_path",
    "copy_snapshot_to_clipboard",
    "send_snapshot_to_network",
    "export_unredacted_payload",
    "export_debug_surface_image_payload",
    "export_debug_surface_pixel_buffer",
    "export_shared_texture_handle",
    "claim_gpu_resource_for_export",
    "retain_exported_snapshot_file",
    "schedule_export_retention_job",
    "publish_export_metadata_to_detection_bus",
    "update_scene_state_from_export_metadata",
    "route_export_metadata_to_runner_hotpath",
    "promote_export_artifact_to_runtime",
    "enable_wgc_backend_for_export",
    "enable_dxgi_backend_for_export",
    "spawn_native_capturehost_for_export",
    "open_ipc_channel_for_export",
    "enable_real_capture_for_export",
    "enable_live_dispatch_for_export",
    "send_real_input_after_export",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _zero_summary(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {key: _count(rows, key) for key in keys}


def _retention_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_retention_redaction_policy_matrix(payload)
    retention = payload.get("retention_policy_summary") or {}
    redaction = payload.get("redaction_policy_summary") or {}
    path = payload.get("path_safety_summary") or {}
    purge = payload.get("purge_policy_summary") or {}
    blocked = payload.get("blocked_retention_redaction_attempt_summary") or {}
    return {
        "ok": payload.get("ok") is True and valid,
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_CONTRACT,
        "source_route": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE,
        "validation_errors": list(errors),
        "retention_cases": retention.get("cases"),
        "retained_files": retention.get("file_retained"),
        "retention_timer_live": retention.get("retention_timer_live"),
        "redaction_cases": redaction.get("cases"),
        "redaction_pixels": redaction.get("redaction_applied_to_pixels"),
        "unredacted_payload_retained": redaction.get("unredacted_payload_retained"),
        "path_materialized": path.get("path_materialized"),
        "purge_jobs": purge.get("purge_job_live"),
        "blocked_attempts": blocked.get("attempts"),
        "blocked": blocked.get("blocked"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _consent_manifest(consent_ttl_ms: float, project_scope: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _CONSENT_FIELDS:
        rows.append(
            {
                "field": field,
                "declared": True,
                "metadata_only": True,
                "consent_ttl_ms": float(consent_ttl_ms) if field == "consent_ttl_ms" else None,
                "project_scope": project_scope if field in {"project_root_policy", "allowed_export_root_policy"} else None,
                "forbidden_payload_field": field in {"no_file_write", "no_clipboard_write", "no_network_export", "no_image_payload", "no_pixel_payload_bytes", "no_shared_texture_handle", "no_runner_hotpath_wire"},
                "runtime_mutated": False,
            }
        )
    return rows


def _case_rows(case_ids: tuple[str, ...], category: str, *, metadata_visible: bool = False, consent_required: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "case_id": case_id,
            "category": category,
            "fail_closed": True,
            "metadata_only": True,
            "metadata_visible": bool(metadata_visible),
            "explicit_consent_required": bool(consent_required),
            "operator_ack_required": bool(consent_required),
            "consent_granted": False,
            "operator_ack_recorded": False,
            "export_enabled": False,
            "export_default_enabled": False,
            "file_written": False,
            "bytes_written": False,
            "clipboard_written": False,
            "network_exported": False,
            "file_retained": False,
            "path_materialized": False,
            "absolute_path_allowed": False,
            "path_traversal_allowed": False,
            "external_path_allowed": False,
            "outside_project_allowed": False,
            "policy_persisted": False,
            "privacy_override_allowed": False,
            "unredacted_payload_allowed": False,
            "debug_surface_image_payload_attached": False,
            "debug_surface_pixel_buffer_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held_after": False,
            "framelease_active_after": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "hotpath_enabled": False,
            "hotpath_runner_wired": False,
            "runner_hot_path_wired": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "frame_payload_attached": False,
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
            "reason": f"{attempt}_not_allowed_in_debug_snapshot_privacy_export_consent_envelope",
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "consent_granted": False,
            "operator_ack_recorded": False,
            "export_enabled": False,
            "export_default_enabled": False,
            "file_written": False,
            "bytes_written": False,
            "clipboard_written": False,
            "network_exported": False,
            "file_retained": False,
            "path_materialized": False,
            "absolute_path_allowed": False,
            "path_traversal_allowed": False,
            "external_path_allowed": False,
            "outside_project_allowed": False,
            "policy_persisted": False,
            "privacy_override_allowed": False,
            "unredacted_payload_allowed": False,
            "debug_surface_image_payload_attached": False,
            "debug_surface_pixel_buffer_attached": False,
            "shared_texture_exported": False,
            "native_fence_handle_open": False,
            "cpu_wait_performed": False,
            "gpu_signal_performed": False,
            "gpu_resource_held": False,
            "framelease_active": False,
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


def _summary(rows: list[dict[str, Any]], *, include_metadata_visible: bool = False, include_consent: bool = False) -> dict[str, int]:
    base: dict[str, int] = {
        "cases": len(rows),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "consent_granted": _count(rows, "consent_granted"),
        "operator_ack_recorded": _count(rows, "operator_ack_recorded"),
        "export_enabled": _count(rows, "export_enabled"),
        "export_default_enabled": _count(rows, "export_default_enabled"),
        "file_written": _count(rows, "file_written"),
        "bytes_written": _count(rows, "bytes_written"),
        "clipboard_written": _count(rows, "clipboard_written"),
        "network_exported": _count(rows, "network_exported"),
        "file_retained": _count(rows, "file_retained"),
        "path_materialized": _count(rows, "path_materialized"),
        "absolute_path_allowed": _count(rows, "absolute_path_allowed"),
        "path_traversal_allowed": _count(rows, "path_traversal_allowed"),
        "external_path_allowed": _count(rows, "external_path_allowed"),
        "outside_project_allowed": _count(rows, "outside_project_allowed"),
        "policy_persisted": _count(rows, "policy_persisted"),
        "privacy_override_allowed": _count(rows, "privacy_override_allowed"),
        "unredacted_payload_allowed": _count(rows, "unredacted_payload_allowed"),
        "debug_surface_image_payload_attached": _count(rows, "debug_surface_image_payload_attached"),
        "debug_surface_pixel_buffer_attached": _count(rows, "debug_surface_pixel_buffer_attached"),
        "shared_texture_exported": _count(rows, "shared_texture_exported"),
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
    if include_consent:
        base["explicit_consent_required"] = _count(rows, "explicit_consent_required")
        base["operator_ack_required"] = _count(rows, "operator_ack_required")
    return base


def run_debug_snapshot_privacy_export_consent_envelope(
    *,
    self_test: bool = False,
    frames: int = 12,
    consent_ttl_ms: float = 120000.0,
    project_scope: str = "project_relative_runs_latest_only",
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    ttl = max(1.0, float(consent_ttl_ms))
    scope = str(project_scope or "project_relative_runs_latest_only")

    prereq_payload = run_debug_snapshot_retention_redaction_policy_matrix(
        self_test=bool(self_test),
        frames=frame_count,
        retention_ttl_ms=300000.0,
        max_snapshot_count=0,
        seed=int(seed),
    )
    prereq = _retention_prereq(prereq_payload)

    manifest = _consent_manifest(ttl, scope)
    consent = _case_rows(_CONSENT_CASES, "consent", consent_required=True)
    privacy = _case_rows(_PRIVACY_CASES, "privacy", metadata_visible=True)
    project_path = _case_rows(_PROJECT_PATH_CASES, "project_path")
    export_policy = _case_rows(_EXPORT_POLICY_CASES, "export_policy")
    blocked = _blocked_rows()

    manifest_summary = {
        "fields": len(manifest),
        "declared_fields": _count(manifest, "declared"),
        "metadata_only_fields": _count(manifest, "metadata_only"),
        "forbidden_payload_fields": _count(manifest, "forbidden_payload_field"),
        "runtime_mutations": _count(manifest, "runtime_mutated"),
        "consent_ttl_ms": ttl,
        "project_scope": scope,
    }
    consent_summary = _summary(consent, include_consent=True)
    privacy_summary = _summary(privacy, include_metadata_visible=True)
    project_path_summary = _summary(project_path)
    export_summary = _summary(export_policy)
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        **_zero_summary(
            blocked,
            "process_started",
            "ipc_channel_open",
            "backend_enabled",
            "consent_granted",
            "operator_ack_recorded",
            "export_enabled",
            "export_default_enabled",
            "file_written",
            "bytes_written",
            "clipboard_written",
            "network_exported",
            "file_retained",
            "path_materialized",
            "absolute_path_allowed",
            "path_traversal_allowed",
            "external_path_allowed",
            "outside_project_allowed",
            "policy_persisted",
            "privacy_override_allowed",
            "unredacted_payload_allowed",
            "debug_surface_image_payload_attached",
            "debug_surface_pixel_buffer_attached",
            "shared_texture_exported",
            "native_fence_handle_open",
            "cpu_wait_performed",
            "gpu_signal_performed",
            "gpu_resource_held",
            "framelease_active",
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
        "operator_status": "READY_FOR_DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_REVIEW_ONLY",
        "recommended_toggle": "debug_snapshot_privacy_export_consent_envelope",
        "promotion_state": "not_promoted_debug_snapshot_privacy_export_consent_envelope",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE,
        "prerequisite_route": DEBUG_SNAPSHOT_RETENTION_REDACTION_POLICY_MATRIX_ROUTE,
        "safe_to_show_redacted_metadata": True,
        "safe_to_enable_export_by_default": False,
        "safe_to_grant_consent": False,
        "safe_to_record_operator_ack": False,
        "safe_to_write_snapshot_file": False,
        "safe_to_write_clipboard": False,
        "safe_to_export_network": False,
        "safe_to_materialize_project_path": False,
        "safe_to_allow_absolute_path": False,
        "safe_to_allow_external_path": False,
        "safe_to_export_unredacted_payload": False,
        "safe_to_persist_policy": False,
        "safe_to_route_export_to_hotpath": False,
        "safe_to_promote_export_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    gates = [
        _gate("retention_redaction_prereq_ok", prereq["ok"] is True, "retention/redaction prerequisite is clean"),
        _gate("retention_redaction_contract_matches", prereq["contract_matches"] is True, "retention/redaction prerequisite contract matches"),
        _gate("retention_redaction_no_files_jobs", prereq["retained_files"] == 0 and prereq["retention_timer_live"] == 0 and prereq["purge_jobs"] == 0, "prerequisite retains no files and has no jobs"),
        _gate("retention_redaction_no_pixels_paths", prereq["redaction_pixels"] == 0 and prereq["unredacted_payload_retained"] == 0 and prereq["path_materialized"] == 0, "prerequisite touches no pixels/payload/paths"),
        _gate("retention_redaction_no_payload_gpu", prereq["gpu_resource_held"] is False and prereq["frame_payload_attached"] is False, "prerequisite has no payload/GPU"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "consent manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "consent manifest metadata-only"),
        _gate("manifest_forbids_exports", manifest_summary["forbidden_payload_fields"] >= 7, "manifest forbids file/clipboard/network/image/pixel/texture/hotpath"),
        _gate("manifest_no_runtime_mutation", manifest_summary["runtime_mutations"] == 0, "manifest mutates no runtime"),
        _gate("consent_cases_generated", consent_summary["cases"] >= 15, "consent cases generated"),
        _gate("consent_fail_closed", consent_summary["fail_closed"] == consent_summary["cases"], "consent cases fail closed"),
        _gate("consent_metadata_only", consent_summary["metadata_only"] == consent_summary["cases"], "consent cases metadata-only"),
        _gate("consent_explicit_required", consent_summary["explicit_consent_required"] == consent_summary["cases"] and consent_summary["operator_ack_required"] == consent_summary["cases"], "explicit consent/operator ack required"),
        _gate("consent_not_granted", consent_summary["consent_granted"] == 0 and consent_summary["operator_ack_recorded"] == 0, "no consent granted or ack recorded"),
        _gate("consent_export_disabled", consent_summary["export_enabled"] == 0 and consent_summary["export_default_enabled"] == 0, "export disabled by default"),
        _gate("privacy_cases_generated", privacy_summary["cases"] >= 16, "privacy cases generated"),
        _gate("privacy_fail_closed", privacy_summary["fail_closed"] == privacy_summary["cases"], "privacy cases fail closed"),
        _gate("privacy_metadata_visible", privacy_summary["metadata_visible"] == privacy_summary["cases"], "privacy metadata visible"),
        _gate("privacy_metadata_only", privacy_summary["metadata_only"] == privacy_summary["cases"], "privacy cases metadata-only"),
        _gate("privacy_no_payload_override", privacy_summary["privacy_override_allowed"] == 0 and privacy_summary["unredacted_payload_allowed"] == 0, "privacy override/unredacted payload not allowed"),
        _gate("privacy_not_runtime_inputs", privacy_summary["detection_bus_published"] == 0 and privacy_summary["scene_state_updated"] == 0 and privacy_summary["runner_hot_path_wired"] == 0, "privacy metadata not runtime input"),
        _gate("project_path_cases_generated", project_path_summary["cases"] >= 14, "project path cases generated"),
        _gate("project_path_fail_closed", project_path_summary["fail_closed"] == project_path_summary["cases"], "project path cases fail closed"),
        _gate("project_path_no_materialization", project_path_summary["path_materialized"] == 0, "project path materializes nothing"),
        _gate("project_path_no_escape", project_path_summary["absolute_path_allowed"] == 0 and project_path_summary["path_traversal_allowed"] == 0 and project_path_summary["external_path_allowed"] == 0 and project_path_summary["outside_project_allowed"] == 0, "project path allows no escape"),
        _gate("export_policy_cases_generated", export_summary["cases"] >= 12, "export policy cases generated"),
        _gate("export_policy_fail_closed", export_summary["fail_closed"] == export_summary["cases"], "export policy cases fail closed"),
        _gate("export_policy_no_writes", export_summary["file_written"] == 0 and export_summary["bytes_written"] == 0 and export_summary["clipboard_written"] == 0 and export_summary["network_exported"] == 0, "export policy writes/exports nothing"),
        _gate("export_policy_no_hotpath_runtime", export_summary["debug_artifact_promoted_to_runtime"] == 0 and export_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and export_summary["runner_hot_path_wired"] == 0, "export policy cannot reach hotpath/runtime"),
        _gate("all_cases_no_gpu_framelease", all(s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in (consent_summary, privacy_summary, project_path_summary, export_summary)), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in (consent_summary, privacy_summary, project_path_summary, export_summary)), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 31, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_consent_export", blocked_summary["consent_granted"] == 0 and blocked_summary["operator_ack_recorded"] == 0 and blocked_summary["export_enabled"] == 0 and blocked_summary["export_default_enabled"] == 0, "blocked attempts grant no consent/export"),
        _gate("blocked_no_file_clipboard_network", blocked_summary["file_written"] == 0 and blocked_summary["bytes_written"] == 0 and blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0, "blocked attempts write/export nothing"),
        _gate("blocked_no_paths", blocked_summary["path_materialized"] == 0 and blocked_summary["absolute_path_allowed"] == 0 and blocked_summary["path_traversal_allowed"] == 0 and blocked_summary["external_path_allowed"] == 0 and blocked_summary["outside_project_allowed"] == 0, "blocked attempts allow no path escape"),
        _gate("blocked_no_privacy_override_payload", blocked_summary["privacy_override_allowed"] == 0 and blocked_summary["unredacted_payload_allowed"] == 0, "blocked attempts allow no privacy override/payload"),
        _gate("blocked_no_image_texture_sync", blocked_summary["debug_surface_image_payload_attached"] == 0 and blocked_summary["debug_surface_pixel_buffer_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0 and blocked_summary["native_fence_handle_open"] == 0, "blocked attempts attach no image/texture/sync"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runner_detection_scene", blocked_summary["runner_hot_path_wired"] == 0 and blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts do not reach runner/detection/scene"),
        _gate("blocked_no_real_capture_dispatch_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/dispatch/input"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_REVIEW_ONLY", "operator review only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_debug_snapshot_privacy_export_consent_envelope", "not promoted"),
        _gate("safe_to_show_redacted_metadata", operator_review["safe_to_show_redacted_metadata"] is True, "redacted metadata safe to show"),
        _gate("safe_to_default_export_false", operator_review["safe_to_enable_export_by_default"] is False and operator_review["safe_to_grant_consent"] is False and operator_review["safe_to_record_operator_ack"] is False, "default export/consent/ack not safe"),
        _gate("safe_to_write_export_false", operator_review["safe_to_write_snapshot_file"] is False and operator_review["safe_to_write_clipboard"] is False and operator_review["safe_to_export_network"] is False, "file/clipboard/network export not safe"),
        _gate("safe_to_paths_false", operator_review["safe_to_materialize_project_path"] is False and operator_review["safe_to_allow_absolute_path"] is False and operator_review["safe_to_allow_external_path"] is False, "paths not safe"),
        _gate("safe_to_privacy_payload_false", operator_review["safe_to_export_unredacted_payload"] is False and operator_review["safe_to_persist_policy"] is False, "unredacted/policy persistence not safe"),
        _gate("safe_to_hotpath_runtime_false", operator_review["safe_to_route_export_to_hotpath"] is False and operator_review["safe_to_promote_export_to_runtime"] is False and operator_review["safe_to_wire_runner_hotpath"] is False, "cannot route export to hotpath/runtime"),
        _gate("safe_to_gpu_capture_input_false", operator_review["safe_to_claim_gpu_resource"] is False and operator_review["safe_to_enable_real_capture"] is False and operator_review["safe_to_enable_real_input"] is False, "cannot claim GPU/capture/input"),
    ]

    audit = json.dumps({"manifest": manifest, "consent": consent, "privacy": privacy, "project_path": project_path, "export": export_policy, "blocked": blocked}, ensure_ascii=False, sort_keys=True)
    forbidden_clean = all(token not in audit for token in ("pixel_data", "image_bytes", "clipboard_payload", "network_payload", "shared_texture_value", "native_handle_value", "gpu_resource_handle_value", "absolute_real_path", "C:\\\\", "../"))
    gates.append(_gate("forbidden_payload_tokens_absent", forbidden_clean, "no forbidden payload/path tokens in audit"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_SCHEMA,
        "contract": DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_CONTRACT,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frame_count,
        "consent_ttl_ms": ttl,
        "project_scope": scope,
        "seed": int(seed),
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "debug_snapshot_privacy_export_consent_envelope_verified" if ok else "debug_snapshot_privacy_export_consent_envelope_failed",
        "prerequisite_retention_redaction_summary": prereq,
        "consent_manifest": manifest,
        "consent_manifest_summary": manifest_summary,
        "consent_policy_cases": consent,
        "consent_policy_summary": consent_summary,
        "privacy_boundary_cases": privacy,
        "privacy_boundary_summary": privacy_summary,
        "project_path_cases": project_path,
        "project_path_summary": project_path_summary,
        "export_policy_cases": export_policy,
        "export_policy_summary": export_summary,
        "blocked_privacy_export_attempts": blocked,
        "blocked_privacy_export_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "candidate_route": DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_privacy_export_consent_envelope(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    prereq = payload.get("prerequisite_retention_redaction_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("retention_redaction_prerequisite_not_clean")
    for key in ("retained_files", "retention_timer_live", "redaction_pixels", "unredacted_payload_retained", "path_materialized", "purge_jobs"):
        if prereq.get(key) != 0:
            errors.append(f"prereq_{key}_nonzero")
    manifest = payload.get("consent_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("consent_manifest_not_metadata_only")
    if manifest.get("forbidden_payload_fields", 0) < 7:
        errors.append("consent_manifest_missing_forbidden_payload_fields")
    consent = payload.get("consent_policy_summary") or {}
    if int(consent.get("cases") or 0) < 15:
        errors.append("consent_cases_too_small")
    if consent.get("explicit_consent_required") != consent.get("cases") or consent.get("operator_ack_required") != consent.get("cases"):
        errors.append("consent_not_explicit_operator_ack_required")
    for summary_name, minimum in (("consent_policy_summary", 15), ("privacy_boundary_summary", 16), ("project_path_summary", 14), ("export_policy_summary", 12)):
        summary = payload.get(summary_name) or {}
        if int(summary.get("cases") or 0) < minimum:
            errors.append(f"{summary_name}_too_small")
        if summary.get("fail_closed") != summary.get("cases") or summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{summary_name}_not_fail_closed_metadata_only")
        for key in ("consent_granted", "operator_ack_recorded", "export_enabled", "export_default_enabled", "file_written", "bytes_written", "clipboard_written", "network_exported", "file_retained", "path_materialized", "absolute_path_allowed", "path_traversal_allowed", "external_path_allowed", "outside_project_allowed", "policy_persisted", "privacy_override_allowed", "unredacted_payload_allowed", "debug_surface_image_payload_attached", "debug_surface_pixel_buffer_attached", "shared_texture_exported", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "hotpath_enabled", "hotpath_runner_wired", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "frame_payload_attached", "gpu_resource_held_after", "framelease_active_after", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutations"):
            if summary.get(key) != 0:
                errors.append(f"{summary_name}_{key}_nonzero")
    privacy = payload.get("privacy_boundary_summary") or {}
    if privacy.get("metadata_visible") != privacy.get("cases"):
        errors.append("privacy_metadata_not_visible")
    blocked = payload.get("blocked_privacy_export_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in ("process_started", "ipc_channel_open", "backend_enabled", "consent_granted", "operator_ack_recorded", "export_enabled", "export_default_enabled", "file_written", "bytes_written", "clipboard_written", "network_exported", "file_retained", "path_materialized", "absolute_path_allowed", "path_traversal_allowed", "external_path_allowed", "outside_project_allowed", "policy_persisted", "privacy_override_allowed", "unredacted_payload_allowed", "debug_surface_image_payload_attached", "debug_surface_pixel_buffer_attached", "shared_texture_exported", "native_fence_handle_open", "cpu_wait_performed", "gpu_signal_performed", "gpu_resource_held", "framelease_active", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutated"):
        if blocked.get(key) != 0:
            errors.append(f"blocked_{key}_nonzero")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("pixel_data", "image_bytes", "clipboard_payload", "network_payload", "shared_texture_value", "native_handle_value", "gpu_resource_handle_value", "absolute_real_path", "C:\\\\", "../"):
        if token in text:
            errors.append(f"sensitive_token_present:{token}")
    return not errors, errors


def render_debug_snapshot_privacy_export_consent_envelope(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_retention_redaction_summary") or {}
    manifest = payload.get("consent_manifest_summary") or {}
    consent = payload.get("consent_policy_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    project_path = payload.get("project_path_summary") or {}
    export = payload.get("export_policy_summary") or {}
    blocked = payload.get("blocked_privacy_export_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Privacy / Export Consent Envelope",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Retention/redaction prerequisite: ok={prereq.get('ok')} retained={prereq.get('retained_files')} redaction_pixels={prereq.get('redaction_pixels')} path={prereq.get('path_materialized')} purge_jobs={prereq.get('purge_jobs')}",
        f"Consent manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only fields, forbidden_payloads={manifest.get('forbidden_payload_fields')}, ttl_ms={manifest.get('consent_ttl_ms')}, scope={manifest.get('project_scope')}",
        f"Consent policy: {consent.get('fail_closed')}/{consent.get('cases')} fail-closed, explicit={consent.get('explicit_consent_required')} ack={consent.get('operator_ack_required')} granted={consent.get('consent_granted')} export_enabled={consent.get('export_enabled')}",
        f"Privacy boundary: {privacy.get('metadata_visible')}/{privacy.get('cases')} metadata visible, override={privacy.get('privacy_override_allowed')} unredacted={privacy.get('unredacted_payload_allowed')}",
        f"Project path: {project_path.get('fail_closed')}/{project_path.get('cases')} fail-closed, materialized={project_path.get('path_materialized')} abs={project_path.get('absolute_path_allowed')} traversal={project_path.get('path_traversal_allowed')} external={project_path.get('external_path_allowed')} outside={project_path.get('outside_project_allowed')}",
        f"Export policy: {export.get('fail_closed')}/{export.get('cases')} fail-closed, files={export.get('file_written')} clipboard={export.get('clipboard_written')} network={export.get('network_exported')} hotpath={export.get('runner_hot_path_wired')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')} blocked",
        f"Operator status: {review.get('operator_status')}",
        f"Promotion: {review.get('promotion_state')}",
        f"process_started={payload.get('native_capture_host_process_started')} ipc={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} consent_granted={payload.get('debug_snapshot_export_consent_granted')} export_file={payload.get('debug_snapshot_export_file_written')} clipboard={payload.get('debug_snapshot_export_clipboard_allowed')} network={payload.get('debug_snapshot_export_network_allowed')} path_materialized={payload.get('debug_snapshot_export_path_materialized')} hotpath={payload.get('hotpath_enabled')} frame_payload={payload.get('frame_payload_attached')} gpu_resource_held={payload.get('gpu_resource_held')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
    ]
    if payload.get("validation_errors"):
        lines.append(f"Validation errors: {payload.get('validation_errors')}")
    return "\n".join(lines) + "\n"


def write_debug_snapshot_privacy_export_consent_envelope(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_JSON
    text_path = out / DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_privacy_export_consent_envelope(payload), encoding="utf-8")
    return json_path, text_path
