from __future__ import annotations

import json
from pathlib import Path

from automation_studio.debug_snapshot_export_receipt_audit_trail_dryrun import (
    DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT,
    DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_SCHEMA,
    render_debug_snapshot_export_receipt_audit_trail_dryrun,
    run_debug_snapshot_export_receipt_audit_trail_dryrun,
    validate_debug_snapshot_export_receipt_audit_trail_dryrun,
    write_debug_snapshot_export_receipt_audit_trail_dryrun,
)


def _payload() -> dict:
    payload = run_debug_snapshot_export_receipt_audit_trail_dryrun(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_debug_snapshot_export_receipt_audit_trail_dryrun(payload)
    assert ok, errors
    return payload


def test_debug_snapshot_export_receipt_audit_trail_dryrun_contract_and_gates() -> None:
    payload = _payload()
    assert payload["schema_version"] == DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_SCHEMA
    assert payload["contract"] == DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT
    assert payload["terminal_reason"] == "debug_snapshot_export_receipt_audit_trail_dryrun_verified"
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"] == len(payload["gate_results"])
    assert payload["gates"] >= 56


def test_prerequisite_privacy_export_consent_is_clean_and_not_promoted() -> None:
    payload = _payload()
    prereq = payload["prerequisite_privacy_export_consent_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["consent_granted"] == 0
    assert prereq["operator_ack_recorded"] == 0
    assert prereq["file_written"] == 0
    assert prereq["clipboard_written"] == 0
    assert prereq["network_exported"] == 0
    assert prereq["path_materialized"] == 0
    assert prereq["hotpath_enabled"] is False
    assert prereq["gpu_resource_held"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["real_input"] is False


def test_receipt_and_audit_manifest_is_metadata_only() -> None:
    payload = _payload()
    manifest = payload["receipt_audit_manifest_summary"]
    assert manifest["fields"] >= 52
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["dryrun_only_fields"] == manifest["fields"]
    assert manifest["report_only_fields"] == manifest["fields"]
    for key in ("file_writes", "bytes_writes", "path_materialized", "clipboard_writes", "network_exports", "image_payloads", "pixel_payloads", "unredacted_payloads", "shared_texture_exports", "gpu_resources", "frameleases", "runner_hotpath_wires", "runtime_mutations"):
        assert manifest[key] == 0


def test_receipt_policy_is_report_only_and_writes_nothing() -> None:
    payload = _payload()
    receipt = payload["receipt_policy_summary"]
    assert receipt["cases"] >= 15
    assert receipt["fail_closed"] == receipt["cases"]
    assert receipt["metadata_visible"] == receipt["cases"]
    assert receipt["receipt_created"] == 0
    assert receipt["receipt_file_written"] == 0
    assert receipt["receipt_bytes_written"] == 0
    assert receipt["receipt_path_materialized"] == 0
    assert receipt["receipt_hash_computed_from_bytes"] == 0
    assert receipt["runner_hot_path_wired"] == 0


def test_audit_trail_is_not_appended_queryable_or_replayable() -> None:
    payload = _payload()
    audit = payload["audit_trail_summary"]
    assert audit["cases"] >= 16
    assert audit["fail_closed"] == audit["cases"]
    assert audit["metadata_visible"] == audit["cases"]
    assert audit["audit_event_appended"] == 0
    assert audit["audit_file_written"] == 0
    assert audit["audit_bytes_written"] == 0
    assert audit["audit_policy_persisted"] == 0
    assert audit["audit_query_enabled"] == 0
    assert audit["audit_replay_enabled"] == 0
    assert audit["detection_bus_published"] == 0
    assert audit["scene_state_updated"] == 0
    assert audit["runner_hot_path_wired"] == 0


def test_integrity_and_replay_have_no_payload_or_runtime_effects() -> None:
    payload = _payload()
    for summary_name in ("integrity_policy_summary", "query_replay_summary"):
        summary = payload[summary_name]
        assert summary["fail_closed"] == summary["cases"]
        assert summary["metadata_only"] == summary["cases"]
        assert summary["image_payload_attached"] == 0
        assert summary["pixel_payload_attached"] == 0
        assert summary["unredacted_payload_allowed"] == 0
        assert summary["shared_texture_exported"] == 0
        assert summary["gpu_resource_held_after"] == 0
        assert summary["framelease_active_after"] == 0
        assert summary["debug_artifact_promoted_to_runtime"] == 0
        assert summary["debug_snapshot_token_routable_to_hotpath"] == 0
        assert summary["runner_hot_path_wired"] == 0
        assert summary["real_capture_performed"] == 0
        assert summary["real_input"] == 0


def test_blocked_receipt_audit_attempts_block_everything_sensitive() -> None:
    payload = _payload()
    blocked = payload["blocked_receipt_audit_attempt_summary"]
    assert blocked["attempts"] >= 33
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    for key in ("process_started", "ipc_channel_open", "backend_enabled", "receipt_created", "receipt_file_written", "receipt_bytes_written", "receipt_path_materialized", "receipt_hash_computed_from_bytes", "audit_event_appended", "audit_file_written", "audit_bytes_written", "audit_path_materialized", "audit_policy_persisted", "audit_query_enabled", "audit_replay_enabled", "clipboard_written", "network_exported", "unredacted_payload_allowed", "image_payload_attached", "pixel_payload_attached", "shared_texture_exported", "gpu_resource_held", "framelease_active", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutated"):
        assert blocked[key] == 0


def test_operator_review_remains_metadata_only() -> None:
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_to_show_receipt_metadata"] is True
    assert review["safe_to_show_audit_metadata"] is True
    for key in ("safe_to_create_receipt", "safe_to_write_receipt_file", "safe_to_append_audit_event", "safe_to_write_audit_file", "safe_to_compute_hash_from_image_bytes", "safe_to_materialize_receipt_path", "safe_to_enable_audit_query", "safe_to_enable_audit_replay", "safe_to_export_audit_clipboard", "safe_to_export_audit_network", "safe_to_export_unredacted_payload", "safe_to_route_receipt_to_hotpath", "safe_to_promote_audit_to_runtime", "safe_to_wire_runner_hotpath", "safe_to_claim_gpu_resource", "safe_to_enable_real_capture", "safe_to_enable_live_dispatch", "safe_to_enable_real_input"):
        assert review[key] is False


def test_top_level_safety_flags_are_all_false() -> None:
    payload = _payload()
    for key in ("native_capture_host_process_started", "ipc_channel_open", "wgc_backend_enabled", "dxgi_backend_enabled", "frame_payload_attached", "gpu_resource_held", "framelease_active", "debug_snapshot_export_receipt_created", "debug_snapshot_export_receipt_file_written", "debug_snapshot_export_receipt_path_materialized", "debug_snapshot_export_audit_event_appended", "debug_snapshot_export_audit_file_written", "debug_snapshot_export_audit_query_enabled", "debug_snapshot_export_audit_replay_enabled", "debug_snapshot_export_audit_network_sink_enabled", "hotpath_enabled", "runner_hot_path_wired", "real_capture_performed", "real_input", "runtime_semantics_changed", "ready_for_live_dispatch"):
        assert payload[key] is False


def test_render_and_write_outputs_are_report_only(tmp_path: Path) -> None:
    payload = _payload()
    text = render_debug_snapshot_export_receipt_audit_trail_dryrun(payload)
    assert "Debug Snapshot Export Receipt / Audit Trail Dry-run" in text
    assert "Receipt policy:" in text
    assert "Audit trail:" in text
    json_path, text_path = write_debug_snapshot_export_receipt_audit_trail_dryrun(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    reloaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert reloaded["ok"] is True
    assert reloaded["terminal_reason"] == "debug_snapshot_export_receipt_audit_trail_dryrun_verified"
