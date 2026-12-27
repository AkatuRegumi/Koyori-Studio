from __future__ import annotations

from automation_studio.debug_snapshot_retention_redaction_policy_matrix import (
    run_debug_snapshot_retention_redaction_policy_matrix,
    validate_debug_snapshot_retention_redaction_policy_matrix,
)


def _payload():
    return run_debug_snapshot_retention_redaction_policy_matrix(self_test=True, frames=12, seed=20260616)


def test_debug_snapshot_retention_redaction_payload_validates():
    payload = _payload()
    ok, errors = validate_debug_snapshot_retention_redaction_policy_matrix(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "debug_snapshot_retention_redaction_policy_matrix_verified"


def test_prerequisite_and_policy_manifest_are_metadata_only():
    payload = _payload()
    prereq = payload["prerequisite_preview_snapshot_export_guard_summary"]
    manifest = payload["policy_manifest_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["snapshot_file_written"] == 0
    assert prereq["snapshot_bytes_written"] == 0
    assert prereq["debug_image_payload"] == 0
    assert prereq["debug_pixel_buffer"] == 0
    assert manifest["fields"] >= 40
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["forbidden_payload_fields"] >= 5
    assert manifest["runtime_mutations"] == 0
    assert manifest["max_snapshot_count"] == 0


def test_retention_policy_is_report_only_and_keeps_no_files():
    payload = _payload()
    retention = payload["retention_policy_summary"]
    assert retention["cases"] >= 14
    assert retention["fail_closed"] == retention["cases"]
    assert retention["metadata_only"] == retention["cases"]
    assert retention["file_written"] == 0
    assert retention["bytes_written"] == 0
    assert retention["file_retained"] == 0
    assert retention["policy_persisted"] == 0
    assert retention["retention_timer_live"] == 0
    assert retention["debug_snapshot_token_routable_to_hotpath"] == 0
    assert retention["runner_hot_path_wired"] == 0
    assert retention["runtime_mutations"] == 0


def test_redaction_policy_never_touches_pixels_or_runtime():
    payload = _payload()
    redaction = payload["redaction_policy_summary"]
    assert redaction["cases"] >= 16
    assert redaction["metadata_visible"] == redaction["cases"]
    assert redaction["metadata_only"] == redaction["cases"]
    assert redaction["redaction_applied_to_pixels"] == 0
    assert redaction["unredacted_payload_retained"] == 0
    assert redaction["detection_bus_published"] == 0
    assert redaction["scene_state_updated"] == 0
    assert redaction["debug_artifact_promoted_to_runtime"] == 0
    assert redaction["debug_snapshot_token_routable_to_hotpath"] == 0


def test_path_and_purge_policy_are_fail_closed():
    payload = _payload()
    path = payload["path_safety_summary"]
    purge = payload["purge_policy_summary"]
    assert path["cases"] >= 14
    assert path["fail_closed"] == path["cases"]
    assert path["path_materialized"] == 0
    assert path["absolute_path_allowed"] == 0
    assert path["path_traversal_allowed"] == 0
    assert path["external_path_allowed"] == 0
    assert purge["cases"] >= 12
    assert purge["fail_closed"] == purge["cases"]
    assert purge["file_deleted"] == 0
    assert purge["purge_job_live"] == 0
    assert purge["runtime_mutations"] == 0


def test_blocked_attempts_and_top_level_flags_are_safe():
    payload = _payload()
    blocked = payload["blocked_retention_redaction_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    for key in (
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
        assert blocked[key] == 0
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "debug_snapshot_retention_enabled",
        "debug_snapshot_file_retained",
        "debug_snapshot_file_deleted",
        "debug_snapshot_path_materialized",
        "debug_snapshot_redaction_applied_to_pixels",
        "debug_snapshot_unredacted_payload_retained",
        "debug_snapshot_external_path_allowed",
        "debug_snapshot_absolute_path_allowed",
        "debug_snapshot_path_traversal_allowed",
        "debug_snapshot_policy_persisted",
        "debug_snapshot_retention_timer_live",
        "debug_snapshot_purge_job_live",
        "hotpath_enabled",
        "hotpath_runner_wired",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False
    review = payload["operator_review"]
    assert review["safe_to_show_redacted_metadata"] is True
    assert review["safe_to_write_snapshot_file"] is False
    assert review["safe_to_retain_snapshot_file"] is False
    assert review["safe_to_delete_snapshot_file"] is False
    assert review["safe_to_materialize_snapshot_path"] is False
    assert review["safe_to_route_debug_snapshot_to_hotpath"] is False
    assert review["safe_to_enable_real_input"] is False
