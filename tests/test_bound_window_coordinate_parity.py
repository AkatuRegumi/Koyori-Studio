from automation_studio.runtime_plan.bound_window_coordinate_parity import (
    BOUND_WINDOW_COORDINATE_PARITY_GUARD,
    BOUND_WINDOW_COORDINATE_PARITY_SCHEMA,
    BOUND_WINDOW_DPI_METADATA_CONTRACT,
    BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT,
    build_bound_window_coordinate_frame_parity_guard,
    check_bound_window_coordinate_frame_parity_guard,
    write_bound_window_coordinate_frame_parity_guard,
)
from automation_studio.runtime_plan.bound_window_headless_preflight import BOUND_WINDOW_COORDINATE_CONTRACT


def test_bound_window_coordinate_frame_parity_guard_contract(tmp_path):
    payload = build_bound_window_coordinate_frame_parity_guard()
    assert payload["schema_version"] == BOUND_WINDOW_COORDINATE_PARITY_SCHEMA
    assert payload["guard"] == BOUND_WINDOW_COORDINATE_PARITY_GUARD
    assert payload["coordinate_contract"] == BOUND_WINDOW_COORDINATE_CONTRACT
    assert payload["dpi_metadata_contract"] == BOUND_WINDOW_DPI_METADATA_CONTRACT
    assert payload["snapshot_freshness_contract"] == BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT
    assert payload["runtime_routing_enabled"] is False
    assert payload["real_capture"] is False
    assert payload["real_input"] is False
    assert payload["action_target_enabled"] is False
    assert payload["case_count"] == 10
    assert payload["accepted_count"] == 5
    assert payload["rejected_count"] == 5
    assert payload["safe_rejection_count"] == 5
    assert payload["full_region_equivalent"] is True
    assert payload["window_move_parity_ok"] is True
    assert payload["dpi_physical_pixel_cases_ok"] is True
    assert payload["snapshot_conflicts_rejected"] is True
    assert check_bound_window_coordinate_frame_parity_guard(payload) == []

    paths = write_bound_window_coordinate_frame_parity_guard(payload, output_dir=tmp_path)
    assert paths["bound_window_coordinate_frame_parity_guard.json"].exists()
    assert paths["bound_window_coordinate_frame_parity_guard.txt"].exists()


def test_bound_window_coordinate_examples_dpi_and_snapshot_rejections():
    payload = build_bound_window_coordinate_frame_parity_guard()
    cases = {item["case"]: item for item in payload["cases"]}

    equivalent = cases["full_client_region_coordinate_equivalence"]
    assert equivalent["accepted"] is True
    assert equivalent["full_window_client_point"] == {"x": 58, "y": 74}
    assert equivalent["crop_window_client_point"] == {"x": 58, "y": 74}
    assert equivalent["full_screen_point"] == {"x": 370, "y": 272}
    assert equivalent["crop_screen_point"] == {"x": 370, "y": 272}

    moved = cases["window_move_screen_delta_parity"]
    assert moved["window_client_stable"] is True
    assert moved["screen_before"] == {"x": 370, "y": 272}
    assert moved["screen_after"] == {"x": 570, "y": 392}
    assert moved["screen_delta"] == {"x": 200, "y": 120}

    negative = cases["negative_virtual_desktop_roundtrip"]
    assert negative["screen_point"] == {"x": -570, "y": 212}
    assert negative["roundtrip_window_client_point"] == {"x": 58, "y": 74}

    dpi144 = cases["dpi_144_physical_pixel_no_double_scale"]
    assert dpi144["accepted"] is True
    assert dpi144["dpi_metadata"]["coordinate_unit"] == "physical_pixel"
    assert dpi144["dpi_metadata"]["dpi_transform_applied_to_capture_coordinates"] is False
    assert dpi144["screen_point"] == {"x": 370, "y": 272}
    assert dpi144["double_scale_applied"] is False

    expected = {
        "snapshot_generation_stale_rejected": "bound_window_snapshot_stale",
        "snapshot_handle_mismatch_rejected": "bound_window_snapshot_handle_mismatch",
        "snapshot_client_rect_conflict_rejected": "bound_window_snapshot_client_rect_conflict",
        "frame_region_origin_mismatch_rejected": "bound_frame_region_origin_mismatch",
        "dpi_metadata_invalid_rejected": "bound_window_dpi_metadata_invalid",
    }
    for name, reason in expected.items():
        item = cases[name]
        assert item["accepted"] is False
        assert item["rejection_reason"] == reason
        assert item["action_target_created"] is False
        assert item["input_executed"] is False
        assert item["real_input"] is False
