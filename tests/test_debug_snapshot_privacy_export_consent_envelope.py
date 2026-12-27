from __future__ import annotations

from automation_studio.debug_snapshot_privacy_export_consent_envelope import (
    run_debug_snapshot_privacy_export_consent_envelope,
    validate_debug_snapshot_privacy_export_consent_envelope,
)


def _payload():
    return run_debug_snapshot_privacy_export_consent_envelope(self_test=True, frames=12, seed=20260616)


def test_debug_snapshot_privacy_export_consent_payload_validates():
    payload = _payload()
    ok, errors = validate_debug_snapshot_privacy_export_consent_envelope(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "debug_snapshot_privacy_export_consent_envelope_verified"


def test_prerequisite_and_manifest_are_metadata_only():
    payload = _payload()
    prereq = payload["prerequisite_retention_redaction_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["retained_files"] == 0
    assert prereq["redaction_pixels"] == 0
    assert prereq["unredacted_payload_retained"] == 0
    assert prereq["path_materialized"] == 0
    manifest = payload["consent_manifest_summary"]
    assert manifest["fields"] >= 49
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["forbidden_payload_fields"] >= 7
    assert manifest["runtime_mutations"] == 0


def test_consent_policy_requires_explicit_operator_consent_but_grants_none():
    payload = _payload()
    consent = payload["consent_policy_summary"]
    assert consent["cases"] >= 15
    assert consent["fail_closed"] == consent["cases"]
    assert consent["metadata_only"] == consent["cases"]
    assert consent["explicit_consent_required"] == consent["cases"]
    assert consent["operator_ack_required"] == consent["cases"]
    assert consent["consent_granted"] == 0
    assert consent["operator_ack_recorded"] == 0
    assert consent["export_enabled"] == 0
    assert consent["export_default_enabled"] == 0


def test_privacy_and_project_path_boundaries_are_closed():
    payload = _payload()
    privacy = payload["privacy_boundary_summary"]
    project_path = payload["project_path_summary"]
    assert privacy["cases"] >= 16
    assert privacy["metadata_visible"] == privacy["cases"]
    assert privacy["metadata_only"] == privacy["cases"]
    assert privacy["privacy_override_allowed"] == 0
    assert privacy["unredacted_payload_allowed"] == 0
    assert privacy["detection_bus_published"] == 0
    assert privacy["scene_state_updated"] == 0
    assert privacy["runner_hot_path_wired"] == 0
    assert project_path["cases"] >= 14
    assert project_path["fail_closed"] == project_path["cases"]
    assert project_path["path_materialized"] == 0
    assert project_path["absolute_path_allowed"] == 0
    assert project_path["path_traversal_allowed"] == 0
    assert project_path["external_path_allowed"] == 0
    assert project_path["outside_project_allowed"] == 0


def test_export_policy_writes_nothing_and_never_reaches_hotpath():
    payload = _payload()
    export = payload["export_policy_summary"]
    assert export["cases"] >= 12
    assert export["fail_closed"] == export["cases"]
    assert export["metadata_only"] == export["cases"]
    assert export["file_written"] == 0
    assert export["bytes_written"] == 0
    assert export["clipboard_written"] == 0
    assert export["network_exported"] == 0
    assert export["debug_artifact_promoted_to_runtime"] == 0
    assert export["debug_snapshot_token_routable_to_hotpath"] == 0
    assert export["runner_hot_path_wired"] == 0
    assert export["real_capture_performed"] == 0
    assert export["real_input"] == 0


def test_blocked_attempts_and_top_level_flags_are_safe():
    payload = _payload()
    blocked = payload["blocked_privacy_export_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    for key in (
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
        "debug_snapshot_export_consent_enabled",
        "debug_snapshot_export_consent_granted",
        "debug_snapshot_export_operator_ack_recorded",
        "debug_snapshot_export_file_written",
        "debug_snapshot_export_bytes_written",
        "debug_snapshot_export_path_materialized",
        "debug_snapshot_export_path_outside_project_allowed",
        "debug_snapshot_export_clipboard_allowed",
        "debug_snapshot_export_network_allowed",
        "debug_snapshot_export_unredacted_payload_allowed",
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
    assert review["safe_to_enable_export_by_default"] is False
    assert review["safe_to_grant_consent"] is False
    assert review["safe_to_record_operator_ack"] is False
    assert review["safe_to_write_snapshot_file"] is False
    assert review["safe_to_write_clipboard"] is False
    assert review["safe_to_export_network"] is False
    assert review["safe_to_materialize_project_path"] is False
    assert review["safe_to_route_export_to_hotpath"] is False
    assert review["safe_to_enable_real_input"] is False
