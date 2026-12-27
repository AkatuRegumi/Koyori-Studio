from automation_studio.capture_backend_contract_comparison_matrix import (
    CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT,
    CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
    run_capture_backend_contract_comparison_matrix,
    validate_capture_backend_contract_comparison_matrix,
)


def _payload():
    return run_capture_backend_contract_comparison_matrix(self_test=True, frames=12, seed=20260616)


def test_capture_backend_contract_comparison_payload_validates():
    payload = _payload()
    ok, errors = validate_capture_backend_contract_comparison_matrix(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["contract"] == CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT
    assert payload["source"] == CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE
    assert payload["terminal_reason"] == "capture_backend_contract_comparison_matrix_verified"
    assert payload["passed_gates"] == payload["gates"]


def test_comparison_consumes_wgc_dxgi_and_fallback_prerequisites():
    payload = _payload()
    wgc = payload["prerequisite_wgc_backend_contract_skeleton"]
    dxgi = payload["prerequisite_dxgi_backend_contract_skeleton"]
    fallback = payload["fallback_contract_prerequisite"]
    assert wgc["ok"] is True
    assert dxgi["ok"] is True
    assert fallback["ok"] is True
    assert wgc["route_matches"] is True
    assert dxgi["route_matches"] is True
    assert fallback["route_matches"] is True
    assert wgc["wgc_backend_enabled"] is False
    assert dxgi["dxgi_backend_enabled"] is False
    assert fallback["real_capture_performed"] is False


def test_backend_summary_keeps_all_routes_review_only():
    payload = _payload()
    summary = payload["backend_summary"]
    assert summary["cases"] == 3
    assert summary["accepted_for_report"] == summary["cases"]
    assert summary["rejected_for_promotion"] == summary["cases"]
    assert summary["auto_promoted"] == 0
    assert summary["route_mutations"] == 0
    for row in payload["backend_summary_matrix"]:
        assert row["report_only"] is True
        assert row["safe_for_operator_review_only"] is True
        assert row["not_real_capture_readiness"] is True
        assert row["auto_promoted"] is False
        assert row["real_capture_performed"] is False
        assert row["real_input"] is False


def test_contract_shape_route_and_safety_matrices_match_without_promotion():
    payload = _payload()
    shape = payload["contract_shape_summary"]
    route = payload["route_parity_summary"]
    safety = payload["safety_parity_summary"]
    assert shape["cases"] >= 38
    assert shape["matched"] == shape["cases"]
    assert shape["rejected_for_promotion"] == shape["cases"]
    assert shape["auto_promoted"] == 0
    assert route["cases"] >= 18
    assert route["matched"] == route["cases"]
    assert route["route_mutations"] == 0
    assert safety["cases"] >= 30
    assert safety["matched"] == safety["cases"]
    assert safety["real_capture_cases"] == 0
    assert safety["real_input_cases"] == 0


def test_blocked_comparison_attempts_never_enable_backends_or_input():
    payload = _payload()
    summary = payload["blocked_comparison_attempt_summary"]
    assert summary["attempts"] >= 20
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["process_started_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["wgc_enabled_attempts"] == 0
    assert summary["dxgi_enabled_attempts"] == 0
    assert summary["frame_payload_attempts"] == 0
    assert summary["gpu_resource_attempts"] == 0
    assert summary["real_capture_attempts"] == 0
    assert summary["real_input_attempts"] == 0
    assert summary["route_mutations"] == 0


def test_operator_review_is_not_real_capture_readiness():
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_for_operator_review_only"] is True
    assert review["comparison_is_real_capture_readiness"] is False
    assert review["safe_to_spawn_process"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_enable_wgc_backend"] is False
    assert review["safe_to_enable_dxgi_backend"] is False
    assert review["safe_to_auto_select_backend"] is False
    assert review["safe_to_export_shared_texture_handle"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False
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
        "wgc_backend_contract_promoted",
        "wgc_capture_session_created",
        "wgc_frame_pool_created",
        "wgc_shared_texture_exported",
        "dxgi_backend_enabled",
        "dxgi_backend_contract_promoted",
        "dxgi_capture_session_created",
        "dxgi_frame_pool_created",
        "dxgi_shared_texture_exported",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "real_capture_allowed",
        "real_capture_performed",
        "framebus_hot_path_wired",
        "runner_hot_path_wired",
        "ordinary_runner_integration",
        "ready_for_live_dispatch",
        "real_input",
        "continuous_real_input",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        assert payload[key] is False, key


def test_report_contains_no_real_capture_or_gpu_payload_tokens():
    payload = _payload()
    serialized = repr(payload)
    for token in (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "IDXGIOutputDuplication*",
        "AcquireNextFrame(",
        "DuplicateOutput(",
        "GraphicsCaptureItem*",
        "Direct3D11CaptureFramePool*",
        "pixel_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
    ):
        assert token not in serialized
