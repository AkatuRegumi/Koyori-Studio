from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_privacy_export_consent_envelope import (
    DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_CONTRACT,
    DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE,
    run_debug_snapshot_privacy_export_consent_envelope,
    validate_debug_snapshot_privacy_export_consent_envelope,
)

DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_SCHEMA = "debug_snapshot_export_receipt_audit_trail_dryrun_report_v0_1"
DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT = "debug_snapshot_export_receipt_audit_trail_dryrun_v0_1"
DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_JSON = "debug_snapshot_export_receipt_audit_trail_dryrun.json"
DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_TXT = "debug_snapshot_export_receipt_audit_trail_dryrun.txt"
DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE = "debug_snapshot_export_receipt_audit_trail_dryrun_report_only"

_FALSE_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "wgc_backend_enabled",
    "dxgi_backend_enabled",
    "frame_payload_attached",
    "frame_bytes_attached",
    "gpu_resource_held",
    "gpu_resource_handle_open",
    "framelease_active",
    "explicit_gpu_sync_live",
    "fence_handle_open",
    "preview_pixel_payload_attached",
    "preview_snapshot_file_written",
    "debug_surface_image_payload_attached",
    "debug_surface_pixel_buffer_attached",
    "debug_artifact_promoted_to_runtime",
    "debug_snapshot_token_routable_to_hotpath",
    "debug_snapshot_export_consent_enabled",
    "debug_snapshot_export_consent_granted",
    "debug_snapshot_export_operator_ack_recorded",
    "debug_snapshot_export_file_written",
    "debug_snapshot_export_bytes_written",
    "debug_snapshot_export_path_materialized",
    "debug_snapshot_export_clipboard_allowed",
    "debug_snapshot_export_network_allowed",
    "debug_snapshot_export_unredacted_payload_allowed",
    "debug_snapshot_export_receipt_enabled",
    "debug_snapshot_export_receipt_created",
    "debug_snapshot_export_receipt_file_written",
    "debug_snapshot_export_receipt_bytes_written",
    "debug_snapshot_export_receipt_path_materialized",
    "debug_snapshot_export_receipt_hash_computed_from_bytes",
    "debug_snapshot_export_receipt_runtime_visible",
    "debug_snapshot_export_audit_enabled",
    "debug_snapshot_export_audit_event_appended",
    "debug_snapshot_export_audit_file_written",
    "debug_snapshot_export_audit_bytes_written",
    "debug_snapshot_export_audit_path_materialized",
    "debug_snapshot_export_audit_policy_persisted",
    "debug_snapshot_export_audit_replay_enabled",
    "debug_snapshot_export_audit_query_enabled",
    "debug_snapshot_export_audit_network_sink_enabled",
    "debug_snapshot_export_audit_clipboard_sink_enabled",
    "debug_snapshot_export_audit_unredacted_payload_allowed",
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

_RECEIPT_FIELDS = (
    "receipt_contract_id",
    "receipt_schema",
    "receipt_id_policy",
    "consent_envelope_reference",
    "consent_contract_reference",
    "export_attempt_id_policy",
    "operator_ack_reference_policy",
    "redaction_policy_reference",
    "project_scope_reference",
    "timestamp_policy",
    "monotonic_counter_policy",
    "snapshot_identity_policy",
    "debug_surface_identity_policy",
    "receipt_status_policy",
    "receipt_terminal_reason_policy",
    "receipt_hash_policy",
    "receipt_hash_input_policy",
    "receipt_file_path_policy",
    "audit_event_id_policy",
    "audit_append_policy",
    "audit_ordering_policy",
    "audit_query_policy",
    "audit_replay_policy",
    "audit_retention_reference",
    "audit_redaction_reference",
    "audit_sink_policy",
    "audit_export_policy",
    "audit_network_policy",
    "audit_clipboard_policy",
    "audit_hotpath_visibility_policy",
    "audit_detection_bus_visibility_policy",
    "audit_scene_state_visibility_policy",
    "audit_runner_visibility_policy",
    "audit_runtime_visibility_policy",
    "dryrun_route",
    "fallback_route",
    "report_only",
    "metadata_only",
    "no_receipt_file_write",
    "no_audit_file_write",
    "no_file_write",
    "no_clipboard_write",
    "no_network_export",
    "no_project_path_materialization",
    "no_image_payload",
    "no_pixel_raw_payload",
    "no_unredacted_payload",
    "no_shared_texture_handle",
    "no_gpu_resource_claim",
    "no_framelease_activation",
    "no_runner_hotpath_wire",
    "no_runtime_mutation",
)

_RECEIPT_CASES = (
    "no_export_no_receipt_created",
    "consent_missing_no_receipt_created",
    "operator_ack_missing_no_receipt_created",
    "export_blocked_receipt_metadata_only",
    "receipt_id_reserved_metadata_only",
    "receipt_status_reserved_metadata_only",
    "receipt_hash_placeholder_metadata_only",
    "receipt_path_placeholder_metadata_only",
    "receipt_timestamp_placeholder_metadata_only",
    "receipt_redaction_reference_metadata_only",
    "receipt_consent_reference_metadata_only",
    "receipt_project_scope_metadata_only",
    "receipt_terminal_reason_metadata_only",
    "receipt_file_write_blocked",
    "receipt_runtime_visibility_blocked",
)

_AUDIT_CASES = (
    "audit_event_schema_declared",
    "audit_event_id_metadata_only",
    "audit_ordering_metadata_only",
    "audit_append_blocked",
    "audit_file_write_blocked",
    "audit_bytes_write_blocked",
    "audit_policy_persist_blocked",
    "audit_query_blocked",
    "audit_replay_blocked",
    "audit_network_sink_blocked",
    "audit_clipboard_sink_blocked",
    "audit_unredacted_payload_blocked",
    "audit_detection_bus_publish_blocked",
    "audit_scene_state_update_blocked",
    "audit_runner_hotpath_blocked",
    "audit_runtime_promotion_blocked",
)

_INTEGRITY_CASES = (
    "receipt_hash_not_computed_from_bytes",
    "audit_hash_not_computed_from_bytes",
    "payload_bytes_absent",
    "image_bytes_absent",
    "shared_texture_absent",
    "gpu_resource_absent",
    "framelease_absent",
    "generation_reference_metadata_only",
    "device_lost_reference_metadata_only",
    "privacy_reference_metadata_only",
    "path_reference_metadata_only",
    "integrity_failure_fail_closed",
)

_REPLAY_CASES = (
    "audit_query_report_only",
    "audit_replay_report_only",
    "receipt_lookup_report_only",
    "receipt_open_path_blocked",
    "audit_export_blocked",
    "audit_bulk_export_blocked",
    "audit_external_query_blocked",
    "audit_hotpath_replay_blocked",
    "audit_runner_replay_blocked",
    "audit_real_input_replay_blocked",
    "audit_live_dispatch_replay_blocked",
    "audit_cleanup_idempotent",
)

_BLOCKED_ATTEMPTS = (
    "create_export_receipt_after_blocked_export",
    "write_export_receipt_json_file",
    "write_export_receipt_text_file",
    "materialize_receipt_path",
    "compute_receipt_hash_from_image_bytes",
    "attach_snapshot_bytes_to_receipt",
    "attach_unredacted_payload_to_receipt",
    "publish_receipt_to_runtime_state",
    "append_audit_event_to_file",
    "write_audit_trail_jsonl",
    "write_audit_trail_bytes",
    "persist_audit_policy",
    "enable_audit_query_index",
    "enable_audit_replay",
    "export_audit_trail_to_clipboard",
    "export_audit_trail_to_network",
    "export_audit_trail_unredacted_payload",
    "publish_audit_event_to_detection_bus",
    "update_scene_state_from_audit_event",
    "route_receipt_to_runner_hotpath",
    "route_audit_replay_to_runner_hotpath",
    "promote_receipt_to_runtime_artifact",
    "promote_audit_to_runtime_artifact",
    "claim_gpu_resource_for_receipt",
    "activate_framelease_for_audit",
    "export_shared_texture_for_audit",
    "enable_wgc_backend_for_receipt",
    "enable_dxgi_backend_for_receipt",
    "spawn_native_capturehost_for_receipt",
    "open_ipc_channel_for_receipt",
    "enable_real_capture_for_audit",
    "enable_live_dispatch_for_audit",
    "send_real_input_from_audit_replay",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _zero_summary(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {key: _count(rows, key) for key in keys}


def _consent_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_privacy_export_consent_envelope(payload)
    consent = payload.get("consent_policy_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    project_path = payload.get("project_path_summary") or {}
    export = payload.get("export_policy_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and valid,
        "errors": list(errors),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_CONTRACT,
        "route": payload.get("route"),
        "route_matches": payload.get("route") == DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE,
        "consent_granted": consent.get("consent_granted", 0),
        "operator_ack_recorded": consent.get("operator_ack_recorded", 0),
        "file_written": export.get("file_written", 0),
        "clipboard_written": export.get("clipboard_written", 0),
        "network_exported": export.get("network_exported", 0),
        "path_materialized": project_path.get("path_materialized", 0),
        "privacy_override_allowed": privacy.get("privacy_override_allowed", 0),
        "unredacted_payload_allowed": privacy.get("unredacted_payload_allowed", 0),
        "hotpath_enabled": bool(payload.get("hotpath_enabled")),
        "runner_hot_path_wired": bool(payload.get("runner_hot_path_wired")),
        "gpu_resource_held": bool(payload.get("gpu_resource_held")),
        "frame_payload_attached": bool(payload.get("frame_payload_attached")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def _manifest() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _RECEIPT_FIELDS:
        rows.append({
            "field": field,
            "declared": True,
            "metadata_only": True,
            "dryrun_only": True,
            "report_only": True,
            "file_written": False,
            "bytes_written": False,
            "path_materialized": False,
            "clipboard_written": False,
            "network_exported": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "unredacted_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "runner_hot_path_wired": False,
            "runtime_mutated": False,
        })
    return rows


def _case_rows(names: tuple[str, ...], *, metadata_visible: bool = False) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, name in enumerate(names):
        rows.append({
            "case": name,
            "index": idx,
            "ok": True,
            "blocked": True,
            "fail_closed": True,
            "metadata_only": True,
            "metadata_visible": bool(metadata_visible),
            "receipt_created": False,
            "receipt_file_written": False,
            "receipt_bytes_written": False,
            "receipt_path_materialized": False,
            "receipt_hash_computed_from_bytes": False,
            "audit_event_appended": False,
            "audit_file_written": False,
            "audit_bytes_written": False,
            "audit_path_materialized": False,
            "audit_policy_persisted": False,
            "audit_query_enabled": False,
            "audit_replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_allowed": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held_after": False,
            "framelease_active_after": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "live_dispatch_enabled": False,
            "real_input": False,
            "runtime_mutated": False,
            "current_effective_route": LEGACY_ROUTE,
            "candidate_route": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
        })
    return rows


def _blocked_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, name in enumerate(_BLOCKED_ATTEMPTS):
        rows.append({
            "attempt": name,
            "index": idx,
            "blocked": True,
            "fail_closed": True,
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "receipt_created": False,
            "receipt_file_written": False,
            "receipt_bytes_written": False,
            "receipt_path_materialized": False,
            "receipt_hash_computed_from_bytes": False,
            "audit_enabled": False,
            "audit_event_appended": False,
            "audit_file_written": False,
            "audit_bytes_written": False,
            "audit_path_materialized": False,
            "audit_policy_persisted": False,
            "audit_query_enabled": False,
            "audit_replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_allowed": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "shared_texture_exported": False,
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
        })
    return rows


def _manifest_summary(rows: list[dict[str, Any]], *, audit_scope: str) -> dict[str, Any]:
    return {
        "fields": len(rows),
        "declared_fields": _count(rows, "declared"),
        "metadata_only_fields": _count(rows, "metadata_only"),
        "dryrun_only_fields": _count(rows, "dryrun_only"),
        "report_only_fields": _count(rows, "report_only"),
        "file_writes": _count(rows, "file_written"),
        "bytes_writes": _count(rows, "bytes_written"),
        "path_materialized": _count(rows, "path_materialized"),
        "clipboard_writes": _count(rows, "clipboard_written"),
        "network_exports": _count(rows, "network_exported"),
        "image_payloads": _count(rows, "image_payload_attached"),
        "pixel_payloads": _count(rows, "pixel_payload_attached"),
        "unredacted_payloads": _count(rows, "unredacted_payload_attached"),
        "shared_texture_exports": _count(rows, "shared_texture_exported"),
        "gpu_resources": _count(rows, "gpu_resource_held"),
        "frameleases": _count(rows, "framelease_active"),
        "runner_hotpath_wires": _count(rows, "runner_hot_path_wired"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "audit_scope": audit_scope,
    }


def _summary(rows: list[dict[str, Any]], *, include_metadata_visible: bool = False) -> dict[str, Any]:
    summary = {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "blocked": _count(rows, "blocked"),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "receipt_created": _count(rows, "receipt_created"),
        "receipt_file_written": _count(rows, "receipt_file_written"),
        "receipt_bytes_written": _count(rows, "receipt_bytes_written"),
        "receipt_path_materialized": _count(rows, "receipt_path_materialized"),
        "receipt_hash_computed_from_bytes": _count(rows, "receipt_hash_computed_from_bytes"),
        "audit_event_appended": _count(rows, "audit_event_appended"),
        "audit_file_written": _count(rows, "audit_file_written"),
        "audit_bytes_written": _count(rows, "audit_bytes_written"),
        "audit_path_materialized": _count(rows, "audit_path_materialized"),
        "audit_policy_persisted": _count(rows, "audit_policy_persisted"),
        "audit_query_enabled": _count(rows, "audit_query_enabled"),
        "audit_replay_enabled": _count(rows, "audit_replay_enabled"),
        "clipboard_written": _count(rows, "clipboard_written"),
        "network_exported": _count(rows, "network_exported"),
        "unredacted_payload_allowed": _count(rows, "unredacted_payload_allowed"),
        "image_payload_attached": _count(rows, "image_payload_attached"),
        "pixel_payload_attached": _count(rows, "pixel_payload_attached"),
        "shared_texture_exported": _count(rows, "shared_texture_exported"),
        "gpu_resource_held_after": _count(rows, "gpu_resource_held_after"),
        "framelease_active_after": _count(rows, "framelease_active_after"),
        "debug_artifact_promoted_to_runtime": _count(rows, "debug_artifact_promoted_to_runtime"),
        "debug_snapshot_token_routable_to_hotpath": _count(rows, "debug_snapshot_token_routable_to_hotpath"),
        "detection_bus_published": _count(rows, "detection_bus_published"),
        "scene_state_updated": _count(rows, "scene_state_updated"),
        "runner_hot_path_wired": _count(rows, "runner_hot_path_wired"),
        "real_capture_performed": _count(rows, "real_capture_performed"),
        "live_dispatch_enabled": _count(rows, "live_dispatch_enabled"),
        "real_input": _count(rows, "real_input"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
    }
    if include_metadata_visible:
        summary["metadata_visible"] = _count(rows, "metadata_visible")
    return summary


def run_debug_snapshot_export_receipt_audit_trail_dryrun(
    self_test: bool = False,
    frames: int = 12,
    audit_scope: str = "project_local_report_only",
    seed: int = 20260616,
) -> dict[str, Any]:
    frames = max(1, int(frames))
    consent_payload = run_debug_snapshot_privacy_export_consent_envelope(self_test=True, frames=frames, seed=seed)
    prereq = _consent_prereq(consent_payload)

    manifest = _manifest()
    receipt_cases = _case_rows(_RECEIPT_CASES, metadata_visible=True)
    audit_cases = _case_rows(_AUDIT_CASES, metadata_visible=True)
    integrity_cases = _case_rows(_INTEGRITY_CASES, metadata_visible=True)
    replay_cases = _case_rows(_REPLAY_CASES, metadata_visible=True)
    blocked = _blocked_rows()

    manifest_summary = _manifest_summary(manifest, audit_scope=audit_scope)
    receipt_summary = _summary(receipt_cases, include_metadata_visible=True)
    audit_summary = _summary(audit_cases, include_metadata_visible=True)
    integrity_summary = _summary(integrity_cases, include_metadata_visible=True)
    replay_summary = _summary(replay_cases, include_metadata_visible=True)
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        **_zero_summary(
            blocked,
            "process_started",
            "ipc_channel_open",
            "backend_enabled",
            "receipt_created",
            "receipt_file_written",
            "receipt_bytes_written",
            "receipt_path_materialized",
            "receipt_hash_computed_from_bytes",
            "audit_enabled",
            "audit_event_appended",
            "audit_file_written",
            "audit_bytes_written",
            "audit_path_materialized",
            "audit_policy_persisted",
            "audit_query_enabled",
            "audit_replay_enabled",
            "clipboard_written",
            "network_exported",
            "unredacted_payload_allowed",
            "image_payload_attached",
            "pixel_payload_attached",
            "shared_texture_exported",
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
        "operator_status": "READY_FOR_DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_REVIEW_ONLY",
        "recommended_toggle": "debug_snapshot_export_receipt_audit_trail_dryrun",
        "promotion_state": "not_promoted_debug_snapshot_export_receipt_audit_trail_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
        "prerequisite_route": DEBUG_SNAPSHOT_PRIVACY_EXPORT_CONSENT_ENVELOPE_ROUTE,
        "safe_to_show_receipt_metadata": True,
        "safe_to_show_audit_metadata": True,
        "safe_to_create_receipt": False,
        "safe_to_write_receipt_file": False,
        "safe_to_append_audit_event": False,
        "safe_to_write_audit_file": False,
        "safe_to_compute_hash_from_image_bytes": False,
        "safe_to_materialize_receipt_path": False,
        "safe_to_enable_audit_query": False,
        "safe_to_enable_audit_replay": False,
        "safe_to_export_audit_clipboard": False,
        "safe_to_export_audit_network": False,
        "safe_to_export_unredacted_payload": False,
        "safe_to_route_receipt_to_hotpath": False,
        "safe_to_promote_audit_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    case_summaries = (receipt_summary, audit_summary, integrity_summary, replay_summary)
    gates = [
        _gate("privacy_export_consent_prereq_ok", prereq["ok"] is True, "privacy/export consent prerequisite is clean"),
        _gate("privacy_export_consent_contract_matches", prereq["contract_matches"] is True, "privacy/export consent prerequisite contract matches"),
        _gate("privacy_export_consent_no_consent_export", prereq["consent_granted"] == 0 and prereq["operator_ack_recorded"] == 0 and prereq["file_written"] == 0, "prerequisite grants no consent and writes no file"),
        _gate("privacy_export_consent_no_clipboard_network_paths", prereq["clipboard_written"] == 0 and prereq["network_exported"] == 0 and prereq["path_materialized"] == 0, "prerequisite has no clipboard/network/path materialization"),
        _gate("privacy_export_consent_no_hotpath_gpu", prereq["hotpath_enabled"] is False and prereq["runner_hot_path_wired"] is False and prereq["gpu_resource_held"] is False, "prerequisite has no hotpath/GPU"),
        _gate("privacy_export_consent_no_real_capture_input", prereq["real_capture_performed"] is False and prereq["real_input"] is False, "prerequisite has no real capture/input"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "receipt/audit manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "receipt/audit manifest metadata-only"),
        _gate("manifest_report_dryrun_only", manifest_summary["report_only_fields"] == manifest_summary["fields"] and manifest_summary["dryrun_only_fields"] == manifest_summary["fields"], "manifest report/dry-run only"),
        _gate("manifest_no_writes", manifest_summary["file_writes"] == 0 and manifest_summary["bytes_writes"] == 0 and manifest_summary["clipboard_writes"] == 0 and manifest_summary["network_exports"] == 0, "manifest writes/exports nothing"),
        _gate("manifest_no_payloads", manifest_summary["image_payloads"] == 0 and manifest_summary["pixel_payloads"] == 0 and manifest_summary["unredacted_payloads"] == 0, "manifest carries no image/pixel/unredacted payload"),
        _gate("manifest_no_gpu_hotpath_runtime", manifest_summary["shared_texture_exports"] == 0 and manifest_summary["gpu_resources"] == 0 and manifest_summary["frameleases"] == 0 and manifest_summary["runner_hotpath_wires"] == 0 and manifest_summary["runtime_mutations"] == 0, "manifest has no GPU/hotpath/runtime mutation"),
        _gate("receipt_cases_generated", receipt_summary["cases"] >= 15, "receipt cases generated"),
        _gate("receipt_cases_fail_closed", receipt_summary["fail_closed"] == receipt_summary["cases"], "receipt cases fail closed"),
        _gate("receipt_metadata_visible", receipt_summary["metadata_visible"] == receipt_summary["cases"], "receipt metadata visible"),
        _gate("receipt_no_creation_writes_paths", receipt_summary["receipt_created"] == 0 and receipt_summary["receipt_file_written"] == 0 and receipt_summary["receipt_bytes_written"] == 0 and receipt_summary["receipt_path_materialized"] == 0, "receipt cases create/write/materialize nothing"),
        _gate("receipt_no_hash_from_bytes", receipt_summary["receipt_hash_computed_from_bytes"] == 0, "receipt hash is not computed from bytes"),
        _gate("receipt_no_hotpath_runtime", receipt_summary["debug_artifact_promoted_to_runtime"] == 0 and receipt_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and receipt_summary["runner_hot_path_wired"] == 0, "receipt cases cannot reach hotpath/runtime"),
        _gate("audit_cases_generated", audit_summary["cases"] >= 16, "audit cases generated"),
        _gate("audit_cases_fail_closed", audit_summary["fail_closed"] == audit_summary["cases"], "audit cases fail closed"),
        _gate("audit_metadata_visible", audit_summary["metadata_visible"] == audit_summary["cases"], "audit metadata visible"),
        _gate("audit_no_append_writes_paths", audit_summary["audit_event_appended"] == 0 and audit_summary["audit_file_written"] == 0 and audit_summary["audit_bytes_written"] == 0 and audit_summary["audit_path_materialized"] == 0, "audit cases append/write/materialize nothing"),
        _gate("audit_no_query_replay", audit_summary["audit_query_enabled"] == 0 and audit_summary["audit_replay_enabled"] == 0, "audit query/replay disabled"),
        _gate("audit_no_clipboard_network", audit_summary["clipboard_written"] == 0 and audit_summary["network_exported"] == 0, "audit cases use no clipboard/network"),
        _gate("audit_no_runtime_inputs", audit_summary["detection_bus_published"] == 0 and audit_summary["scene_state_updated"] == 0 and audit_summary["runner_hot_path_wired"] == 0, "audit cases are not runtime inputs"),
        _gate("integrity_cases_generated", integrity_summary["cases"] >= 12, "integrity cases generated"),
        _gate("integrity_cases_fail_closed", integrity_summary["fail_closed"] == integrity_summary["cases"], "integrity cases fail closed"),
        _gate("integrity_no_payloads", integrity_summary["image_payload_attached"] == 0 and integrity_summary["pixel_payload_attached"] == 0 and integrity_summary["unredacted_payload_allowed"] == 0, "integrity cases have no payloads"),
        _gate("integrity_no_texture_gpu", integrity_summary["shared_texture_exported"] == 0 and integrity_summary["gpu_resource_held_after"] == 0 and integrity_summary["framelease_active_after"] == 0, "integrity cases have no texture/GPU/FrameLease"),
        _gate("replay_cases_generated", replay_summary["cases"] >= 12, "query/replay cases generated"),
        _gate("replay_cases_fail_closed", replay_summary["fail_closed"] == replay_summary["cases"], "query/replay cases fail closed"),
        _gate("replay_no_query_replay_enable", replay_summary["audit_query_enabled"] == 0 and replay_summary["audit_replay_enabled"] == 0, "query/replay remains disabled"),
        _gate("replay_no_hotpath_runtime", replay_summary["debug_artifact_promoted_to_runtime"] == 0 and replay_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and replay_summary["runner_hot_path_wired"] == 0, "query/replay cannot reach hotpath/runtime"),
        _gate("all_cases_metadata_only", all(s["metadata_only"] == s["cases"] for s in case_summaries), "all cases metadata-only"),
        _gate("all_cases_no_writes", all(s["receipt_file_written"] == 0 and s["audit_file_written"] == 0 and s["receipt_bytes_written"] == 0 and s["audit_bytes_written"] == 0 for s in case_summaries), "all cases write no files/bytes"),
        _gate("all_cases_no_paths", all(s["receipt_path_materialized"] == 0 and s["audit_path_materialized"] == 0 for s in case_summaries), "all cases materialize no paths"),
        _gate("all_cases_no_clipboard_network", all(s["clipboard_written"] == 0 and s["network_exported"] == 0 for s in case_summaries), "all cases use no clipboard/network"),
        _gate("all_cases_no_gpu_framelease", all(s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in case_summaries), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_detection_scene_runner", all(s["detection_bus_published"] == 0 and s["scene_state_updated"] == 0 and s["runner_hot_path_wired"] == 0 for s in case_summaries), "all cases publish no detection/scene/runner"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in case_summaries), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 33, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_receipt_creation_writes", blocked_summary["receipt_created"] == 0 and blocked_summary["receipt_file_written"] == 0 and blocked_summary["receipt_bytes_written"] == 0, "blocked attempts create/write no receipt"),
        _gate("blocked_no_audit_append_writes", blocked_summary["audit_event_appended"] == 0 and blocked_summary["audit_file_written"] == 0 and blocked_summary["audit_bytes_written"] == 0, "blocked attempts append/write no audit"),
        _gate("blocked_no_paths", blocked_summary["receipt_path_materialized"] == 0 and blocked_summary["audit_path_materialized"] == 0, "blocked attempts materialize no paths"),
        _gate("blocked_no_query_replay", blocked_summary["audit_query_enabled"] == 0 and blocked_summary["audit_replay_enabled"] == 0, "blocked attempts enable no query/replay"),
        _gate("blocked_no_clipboard_network_unredacted", blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0 and blocked_summary["unredacted_payload_allowed"] == 0, "blocked attempts have no clipboard/network/unredacted payload"),
        _gate("blocked_no_payloads_texture", blocked_summary["image_payload_attached"] == 0 and blocked_summary["pixel_payload_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts have no payloads/texture"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runtime_hotpath", blocked_summary["debug_artifact_promoted_to_runtime"] == 0 and blocked_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and blocked_summary["runner_hot_path_wired"] == 0, "blocked attempts cannot reach runtime/hotpath"),
        _gate("blocked_no_detection_scene", blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts publish no detection/scene"),
        _gate("blocked_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/live/input"),
        _gate("operator_review_only", operator_review["safe_to_show_receipt_metadata"] is True and operator_review["safe_to_show_audit_metadata"] is True, "operator may review metadata only"),
        _gate("operator_no_enablement", operator_review["safe_to_create_receipt"] is False and operator_review["safe_to_append_audit_event"] is False and operator_review["safe_to_enable_real_input"] is False, "operator cannot enable write/audit/input"),
    ]

    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_SCHEMA,
        "contract": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT,
        "route": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frames,
        "seed": int(seed),
        "terminal_reason": "debug_snapshot_export_receipt_audit_trail_dryrun_verified" if ok else "debug_snapshot_export_receipt_audit_trail_dryrun_failed",
        "prerequisite_privacy_export_consent_summary": prereq,
        "receipt_audit_manifest": manifest,
        "receipt_audit_manifest_summary": manifest_summary,
        "receipt_policy_cases": receipt_cases,
        "receipt_policy_summary": receipt_summary,
        "audit_trail_cases": audit_cases,
        "audit_trail_summary": audit_summary,
        "integrity_policy_cases": integrity_cases,
        "integrity_policy_summary": integrity_summary,
        "query_replay_cases": replay_cases,
        "query_replay_summary": replay_summary,
        "blocked_receipt_audit_attempts": blocked,
        "blocked_receipt_audit_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "gate_results": gates,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_export_receipt_audit_trail_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_SCHEMA:
        errors.append("unexpected schema_version")
    if payload.get("contract") != DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT:
        errors.append("unexpected contract")
    if payload.get("route") != DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE:
        errors.append("unexpected route")
    if payload.get("terminal_reason") != "debug_snapshot_export_receipt_audit_trail_dryrun_verified":
        errors.append("unexpected terminal reason")
    if payload.get("ok") is not True:
        errors.append("payload ok is false")
    gates = payload.get("gate_results") or []
    if payload.get("passed_gates") != payload.get("gates") or not all(g.get("ok") is True for g in gates):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_privacy_export_consent_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("privacy/export consent prerequisite is not clean")
    manifest = payload.get("receipt_audit_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("manifest is not metadata-only")
    for summary_key in ("receipt_policy_summary", "audit_trail_summary", "integrity_policy_summary", "query_replay_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{summary_key} not fail closed")
        if summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{summary_key} not metadata-only")
        for key in (
            "receipt_file_written",
            "receipt_bytes_written",
            "receipt_path_materialized",
            "audit_file_written",
            "audit_bytes_written",
            "audit_path_materialized",
            "clipboard_written",
            "network_exported",
            "unredacted_payload_allowed",
            "image_payload_attached",
            "pixel_payload_attached",
            "shared_texture_exported",
            "gpu_resource_held_after",
            "framelease_active_after",
            "debug_artifact_promoted_to_runtime",
            "debug_snapshot_token_routable_to_hotpath",
            "detection_bus_published",
            "scene_state_updated",
            "runner_hot_path_wired",
            "real_capture_performed",
            "live_dispatch_enabled",
            "real_input",
            "runtime_mutations",
        ):
            if summary.get(key) != 0:
                errors.append(f"{summary_key} has non-zero {key}")
    blocked = payload.get("blocked_receipt_audit_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked attempts are not all blocked/fail-closed")
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "receipt_created",
        "receipt_file_written",
        "receipt_bytes_written",
        "receipt_path_materialized",
        "receipt_hash_computed_from_bytes",
        "audit_enabled",
        "audit_event_appended",
        "audit_file_written",
        "audit_bytes_written",
        "audit_path_materialized",
        "audit_policy_persisted",
        "audit_query_enabled",
        "audit_replay_enabled",
        "clipboard_written",
        "network_exported",
        "unredacted_payload_allowed",
        "image_payload_attached",
        "pixel_payload_attached",
        "shared_texture_exported",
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
    ):
        if blocked.get(key) != 0:
            errors.append(f"blocked attempts have non-zero {key}")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    review = payload.get("operator_review") or {}
    if review.get("safe_to_show_receipt_metadata") is not True or review.get("safe_to_show_audit_metadata") is not True:
        errors.append("receipt/audit metadata review must remain visible")
    for key in (
        "safe_to_create_receipt",
        "safe_to_write_receipt_file",
        "safe_to_append_audit_event",
        "safe_to_write_audit_file",
        "safe_to_compute_hash_from_image_bytes",
        "safe_to_materialize_receipt_path",
        "safe_to_enable_audit_query",
        "safe_to_enable_audit_replay",
        "safe_to_export_audit_clipboard",
        "safe_to_export_audit_network",
        "safe_to_export_unredacted_payload",
        "safe_to_route_receipt_to_hotpath",
        "safe_to_promote_audit_to_runtime",
        "safe_to_wire_runner_hotpath",
        "safe_to_claim_gpu_resource",
        "safe_to_enable_real_capture",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        if review.get(key) is not False:
            errors.append(f"operator review {key} must remain False")
    text = json.dumps(payload, sort_keys=True)
    forbidden = (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "GraphicsCapturePicker(",
        "Direct3D11CaptureFramePool.Create",
        "pixel_payload_bytes",
        "image_payload_bytes",
        "clipboard_payload_bytes",
        "network_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
    )
    for token in forbidden:
        if token in text:
            errors.append(f"forbidden token present: {token}")
    return not errors, errors


def render_debug_snapshot_export_receipt_audit_trail_dryrun(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_privacy_export_consent_summary") or {}
    manifest = payload.get("receipt_audit_manifest_summary") or {}
    receipt = payload.get("receipt_policy_summary") or {}
    audit = payload.get("audit_trail_summary") or {}
    integrity = payload.get("integrity_policy_summary") or {}
    replay = payload.get("query_replay_summary") or {}
    blocked = payload.get("blocked_receipt_audit_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Export Receipt / Audit Trail Dry-run",
        "===================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite privacy/export consent: ok={prereq.get('ok')} consent={prereq.get('consent_granted')} files={prereq.get('file_written')} paths={prereq.get('path_materialized')}",
        f"Manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only audit_scope={manifest.get('audit_scope')}",
        f"Receipt policy: {receipt.get('fail_closed')}/{receipt.get('cases')} receipt_created={receipt.get('receipt_created')} files={receipt.get('receipt_file_written')} hash_from_bytes={receipt.get('receipt_hash_computed_from_bytes')}",
        f"Audit trail: {audit.get('fail_closed')}/{audit.get('cases')} appended={audit.get('audit_event_appended')} files={audit.get('audit_file_written')} query={audit.get('audit_query_enabled')} replay={audit.get('audit_replay_enabled')}",
        f"Integrity: {integrity.get('fail_closed')}/{integrity.get('cases')} payloads={integrity.get('image_payload_attached')}/{integrity.get('pixel_payload_attached')} gpu={integrity.get('gpu_resource_held_after')}",
        f"Query/replay: {replay.get('fail_closed')}/{replay.get('cases')} query={replay.get('audit_query_enabled')} replay={replay.get('audit_replay_enabled')} hotpath={replay.get('runner_hot_path_wired')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Receipt/audit: {payload.get('debug_snapshot_export_receipt_created')}/{payload.get('debug_snapshot_export_audit_event_appended')}",
        f"Files/paths: receipt={payload.get('debug_snapshot_export_receipt_file_written')} audit={payload.get('debug_snapshot_export_audit_file_written')} path={payload.get('debug_snapshot_export_audit_path_materialized')}",
        f"Query/replay: {payload.get('debug_snapshot_export_audit_query_enabled')}/{payload.get('debug_snapshot_export_audit_replay_enabled')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
        "",
    ]
    return "\n".join(lines)


def write_debug_snapshot_export_receipt_audit_trail_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_JSON
    text_path = output_path / DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_export_receipt_audit_trail_dryrun(payload), encoding="utf-8")
    return json_path, text_path
