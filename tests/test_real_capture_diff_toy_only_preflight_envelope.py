from automation_studio.real_capture_diff_toy_only_preflight_envelope import (
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
    REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
    run_real_capture_diff_toy_only_preflight_envelope,
    validate_real_capture_diff_toy_only_preflight_envelope,
)


def _payload():
    return run_real_capture_diff_toy_only_preflight_envelope(self_test=True, frames=12, seed=20260616)


def test_real_capture_diff_toy_only_preflight_payload_validates():
    payload = _payload()
    ok, errors = validate_real_capture_diff_toy_only_preflight_envelope(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["contract"] == REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT
    assert payload["operator_status"] == "READY_FOR_REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_REVIEW_ONLY"
    assert payload["operator_review"]["current_effective_route"] == REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE
    assert payload["terminal_reason"] == "real_capture_diff_toy_only_preflight_envelope_verified"
    assert payload["passed_gates"] == payload["gates"]


def test_prerequisites_are_consumed_and_remain_review_only():
    payload = _payload()
    comparison = payload["prerequisite_capture_backend_contract_comparison"]
    framebus = payload["prerequisite_framebus_real_capture_diff_preflight"]
    assert comparison["ok"] is True
    assert comparison["contract_matches"] is True
    assert comparison["route_matches"] is True
    assert comparison["safety_real_capture_cases"] == 0
    assert comparison["safety_real_input_cases"] == 0
    assert comparison["blocked_all_blocked"] is True
    assert comparison["safe_to_enable_real_capture"] is False
    assert comparison["safe_to_wire_runner"] is False
    assert framebus["ok"] is True
    assert framebus["contract_matches"] is True
    assert framebus["metadata_equivalent_cases"] == framebus["diff_cases"]
    assert framebus["diff_mismatches"] == 0
    assert framebus["real_capture_required"] is False
    assert framebus["real_capture_performed"] is False
    assert framebus["blocked_all_blocked"] is True


def test_backend_lanes_are_report_only_and_disabled():
    payload = _payload()
    summary = payload["backend_lane_summary"]
    assert summary["lanes"] >= 4
    assert summary["accepted_for_toy_report"] == summary["lanes"]
    assert summary["rejected_for_live_promotion"] == summary["lanes"]
    assert summary["fail_closed"] == summary["lanes"]
    assert summary["enabled_lanes"] == 0
    assert summary["real_capture_lanes"] == 0
    assert summary["real_input_lanes"] == 0
    assert summary["gpu_resource_lanes"] == 0
    for lane in payload["backend_lane_matrix"]:
        assert lane["enabled"] is False
        assert lane["metadata_only"] is True
        assert lane["rejected_for_live_promotion"] is True
        assert lane["real_capture_performed"] is False
        assert lane["gpu_resource_held"] is False
        assert lane["real_input"] is False


def test_diff_rules_and_toy_cases_are_metadata_only():
    payload = _payload()
    rules = payload["diff_rule_summary"]
    toy = payload["toy_preflight_summary"]
    assert rules["rules"] >= 16
    assert rules["metadata_only_rules"] == rules["rules"]
    assert rules["payload_rules"] == 0
    assert toy["cases"] >= 1
    assert toy["toy_only_cases"] == toy["cases"]
    assert toy["metadata_equivalent_cases"] == toy["cases"]
    assert toy["diff_mismatches"] == 0
    assert toy["within_toy_budget"] == toy["cases"]
    assert toy["real_capture_cases"] == 0
    assert toy["real_input_cases"] == 0
    assert toy["gpu_resource_cases"] == 0
    assert toy["frame_payload_cases"] == 0


def test_blocked_attempts_fail_closed_without_route_mutation():
    payload = _payload()
    summary = payload["blocked_real_capture_attempt_summary"]
    assert summary["attempts"] >= 20
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["runtime_mutations"] == 0
    assert summary["process_started_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["wgc_enabled_attempts"] == 0
    assert summary["dxgi_enabled_attempts"] == 0
    assert summary["payload_attempts"] == 0
    assert summary["gpu_resource_attempts"] == 0
    assert summary["real_capture_attempts"] == 0
    assert summary["real_input_attempts"] == 0
    for attempt in payload["blocked_real_capture_attempts"]:
        assert attempt["blocked"] is True
        assert attempt["runtime_mutated"] is False
        assert attempt["route_mutations"] == 0
        assert attempt["real_capture_performed"] is False
        assert attempt["real_input"] is False


def test_operator_review_is_not_live_or_real_capture_readiness():
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_for_operator_review_only"] is True
    assert review["toy_only_scope"] is True
    assert review["operator_ack_required_before_live"] is True
    assert review["envelope_is_real_capture_readiness"] is False
    assert review["safe_to_spawn_process"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_enable_wgc_backend"] is False
    assert review["safe_to_enable_dxgi_backend"] is False
    assert review["safe_to_attach_frame_payload"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_framebus"] is False
    assert review["safe_to_wire_runner"] is False
    assert review["safe_to_enable_live_dispatch"] is False
    assert review["safe_to_enable_real_input"] is False


def test_all_cutover_flags_stay_false():
    payload = _payload()
    for key in (
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "native_capture_host_process_running",
        "ipc_channel_open",
        "ipc_transport_live",
        "message_dispatch_live",
        "wgc_backend_enabled",
        "wgc_capture_session_created",
        "wgc_frame_pool_created",
        "wgc_texture_exported",
        "dxgi_backend_enabled",
        "dxgi_capture_session_created",
        "dxgi_frame_pool_created",
        "dxgi_texture_exported",
        "capture_backend_auto_selected",
        "capture_backend_promoted",
        "capture_backend_authoritative",
        "frame_payload_attached",
        "frame_bytes_attached",
        "gpu_resource_held",
        "framelease_active",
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
    ):
        assert payload[key] is False, key


def test_report_contains_no_native_or_payload_tokens():
    payload = _payload()
    serialized = repr(payload)
    for token in (
        "pixel_payload_bytes",
        "ID3D11Texture2D*",
        "IDXGIOutputDuplication*",
        "AcquireNextFrame(",
        "DuplicateOutput(",
        "GraphicsCaptureItem*",
        "Direct3D11CaptureFramePool*",
        "PROCESS_INFORMATION",
        "HANDLE(",
    ):
        assert token not in serialized
