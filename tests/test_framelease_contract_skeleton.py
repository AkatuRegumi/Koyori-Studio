from __future__ import annotations

from automation_studio.framelease_contract_skeleton import (
    FRAMELEASE_CONTRACT_SKELETON_CONTRACT,
    FRAMELEASE_CONTRACT_SKELETON_SCHEMA,
    run_framelease_contract_skeleton,
    validate_framelease_contract_skeleton,
)


def _payload():
    return run_framelease_contract_skeleton(self_test=True, frames=12, seed=20260616)


def test_framelease_contract_skeleton_validates():
    payload = _payload()
    ok, errors = validate_framelease_contract_skeleton(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMELEASE_CONTRACT_SKELETON_SCHEMA
    assert payload["contract"] == FRAMELEASE_CONTRACT_SKELETON_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framelease_contract_skeleton_verified"


def test_framelease_contract_skeleton_consumes_prerequisites():
    payload = _payload()
    preflight = payload["prerequisite_real_capture_diff_toy_only_preflight_summary"]
    legacy = payload["prerequisite_legacy_framelease_devicelost_dryrun_summary"]
    assert preflight["ok"] is True
    assert preflight["contract_matches"] is True
    assert preflight["enabled_lanes"] == 0
    assert preflight["real_capture_performed"] is False
    assert legacy["ok"] is True
    assert legacy["contract_matches"] is True
    assert legacy["lifecycle_fail_closed_cases"] == legacy["lifecycle_cases"]
    assert legacy["devicelost_fail_closed_scenarios"] == legacy["devicelost_scenarios"]
    assert legacy["safe_to_hold_gpu_resource"] is False


def test_framelease_manifest_is_metadata_only_and_forbids_payloads():
    payload = _payload()
    summary = payload["framelease_contract_manifest_summary"]
    manifest = {item["field_id"]: item for item in payload["framelease_contract_manifest"]}
    assert summary["fields"] >= 24
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["payload_fields"] == 0
    assert summary["gpu_handle_fields"] == 0
    assert manifest["shared_texture_handle"]["rule"] == "forbidden_in_report"
    assert manifest["pixel_payload_bytes"]["rule"] == "forbidden_in_report"
    assert manifest["gpu_resource_ref"]["rule"] == "forbidden_in_report"
    assert manifest["safe_to_hold_gpu_resource"]["rule"] == "required_false_for_now"


def test_framelease_claim_release_expiry_generation_devicelost_are_fail_closed():
    payload = _payload()
    for key in (
        "claim_lifecycle_summary",
        "release_policy_summary",
        "expiry_policy_summary",
        "generation_policy_summary",
        "devicelost_policy_summary",
    ):
        summary = payload[key]
        total = summary.get("cases", summary.get("policies"))
        assert total >= 10
        assert summary["fail_closed"] == total
        assert summary["metadata_only"] == total
        assert summary["runtime_mutations"] == 0
        assert summary["route_mutations"] == 0
        assert summary["gpu_resource_held"] == 0
        assert summary["real_capture_performed"] == 0
        assert summary["real_input"] == 0


def test_framelease_blocked_attempts_stay_default_off():
    payload = _payload()
    summary = payload["blocked_framelease_attempt_summary"]
    assert summary["attempts"] >= 20
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["process_started_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["backend_enabled_attempts"] == 0
    assert summary["payload_attempts"] == 0
    assert summary["framelease_active_attempts"] == 0
    assert summary["gpu_resource_held"] == 0
    assert summary["real_capture_performed"] == 0
    assert summary["real_input"] == 0
    for attempt in payload["blocked_framelease_attempts"]:
        assert attempt["blocked"] is True
        assert attempt["runtime_mutated"] is False
        assert attempt["gpu_resource_held"] is False
        assert attempt["framelease_active"] is False


def test_operator_review_is_not_real_gpu_resource_readiness():
    payload = _payload()
    review = payload["operator_review"]
    assert review["operator_status"] == "READY_FOR_FRAMELEASE_CONTRACT_SKELETON_REVIEW_ONLY"
    assert review["promotion_state"] == "not_promoted_framelease_contract_skeleton"
    assert review["contract_is_real_gpu_resource_readiness"] is False
    assert review["safe_to_claim_gpu_resource"] is False
    assert review["safe_to_hold_gpu_resource"] is False
    assert review["safe_to_export_shared_texture_handle"] is False
    assert review["safe_to_attach_frame_payload"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_framebus"] is False
    assert review["safe_to_wire_runner"] is False
    assert review["safe_to_enable_live_dispatch"] is False
    assert review["safe_to_enable_real_input"] is False


def test_all_live_cutover_flags_remain_false():
    payload = _payload()
    for key, value in payload.items():
        if key.endswith(("enabled", "started", "running", "open", "wired")) or key in {
            "gpu_resource_held",
            "framelease_active",
            "framelease_resource_claimed",
            "real_capture_allowed",
            "real_capture_performed",
            "continuous_real_capture",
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
        }:
            assert value is False, key


def test_report_contains_no_native_payload_tokens():
    serialized = repr(_payload())
    for token in (
        "ID3D11Texture2D*",
        "IDXGIOutputDuplication*",
        "AcquireNextFrame(",
        "DuplicateOutput(",
        "HANDLE(",
        "pixel_data",
        "shared_texture_value",
    ):
        assert token not in serialized
