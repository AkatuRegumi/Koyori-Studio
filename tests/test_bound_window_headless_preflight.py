from automation_studio.runtime_plan.bound_window_headless_preflight import (
    BOUND_WINDOW_COORDINATE_CONTRACT,
    BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT,
    BOUND_WINDOW_HEADLESS_PREFLIGHT_SCHEMA,
    BOUND_WINDOW_SAFETY_GATE_CONTRACT,
    build_bound_window_headless_capture_preflight,
    check_bound_window_headless_capture_preflight,
)


def test_bound_window_headless_capture_preflight_contract_and_safety():
    payload = build_bound_window_headless_capture_preflight()
    assert payload["schema_version"] == BOUND_WINDOW_HEADLESS_PREFLIGHT_SCHEMA
    assert payload["contract"] == BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT
    assert payload["coordinate_contract"] == BOUND_WINDOW_COORDINATE_CONTRACT
    assert payload["safety_gate_contract"] == BOUND_WINDOW_SAFETY_GATE_CONTRACT
    assert payload["runtime_routing_enabled"] is False
    assert payload["real_capture"] is False
    assert payload["real_input"] is False
    assert payload["action_target_enabled"] is False
    assert payload["case_count"] == 11
    assert payload["accepted_count"] == 4
    assert payload["rejected_count"] == 7
    assert payload["safe_rejection_count"] == 7
    assert payload["preflight_ready_provider_count"] == 2
    assert payload["movement_probe"]["ok"] is True
    assert payload["movement_probe"]["screen_delta"] == {"x": 200, "y": 120}
    assert check_bound_window_headless_capture_preflight(payload) == []


def test_bound_window_coordinate_examples_and_rejection_reasons():
    payload = build_bound_window_headless_capture_preflight()
    cases = {item["case"]: item for item in payload["cases"]}

    full = cases["bound_mss_full_client_ready"]
    assert full["frame_local_point"] == {"x": 58, "y": 74}
    assert full["window_client_point"] == {"x": 58, "y": 74}
    assert full["screen_point"] == {"x": 370, "y": 272}

    crop = cases["bound_printwindow_region_ready"]
    assert crop["frame_local_point"] == {"x": 26, "y": 50}
    assert crop["window_client_point"] == {"x": 58, "y": 74}
    assert crop["screen_point"] == {"x": 370, "y": 272}

    moved = cases["window_moved_coordinate_stability"]
    assert moved["window_client_point"] == crop["window_client_point"]
    assert moved["screen_point"] == {"x": 570, "y": 392}

    negative = cases["negative_virtual_desktop_coordinate_ready"]
    assert negative["accepted"] is True
    assert negative["screen_point"]["x"] < 0

    expected = {
        "missing_binding_rejected": "bound_window_missing",
        "invalid_window_rejected": "bound_window_invalid",
        "minimized_window_rejected": "bound_window_minimized",
        "invalid_client_rect_rejected": "bound_window_client_rect_invalid",
        "region_out_of_bounds_rejected": "bound_capture_region_out_of_client_bounds",
        "frame_size_mismatch_rejected": "bound_frame_region_size_mismatch",
        "policy_provider_deferred_rejected": "bound_headless_provider_not_ready",
    }
    for name, reason in expected.items():
        assert cases[name]["accepted"] is False
        assert cases[name]["rejection_reason"] == reason
        assert cases[name]["action_target_created"] is False
        assert cases[name]["input_executed"] is False
        assert cases[name]["real_input"] is False
