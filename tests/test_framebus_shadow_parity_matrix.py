from automation_studio.framebus_shadow_parity_matrix import (
    run_framebus_shadow_parity_matrix,
    validate_framebus_shadow_parity_matrix,
)


def test_shadow_parity_matrix_validates_and_covers_negative_cases():
    payload = run_framebus_shadow_parity_matrix(self_test=True, frames=5)
    ok, errors = validate_framebus_shadow_parity_matrix(payload)
    assert ok, errors
    counts = payload["matrix_case_counts"]
    assert counts["total"] >= 10
    assert counts["failed"] == 0
    assert counts["expected_rejected"] >= 5
    case_ids = {case["case_id"] for case in payload["matrix_cases"]}
    assert "expired_frame_rejected" in case_ids
    assert "backend_generation_mismatch_rejected" in case_ids
    assert "coordinate_space_mismatch_rejected" in case_ids
    assert "legacy_fallback_policy_blocked" in case_ids


def test_shadow_parity_matrix_preserves_observer_parity_and_surfaces():
    payload = run_framebus_shadow_parity_matrix(self_test=True, frames=3)
    observer = payload["observer_payload_summary"]
    stats = observer["observer_stats"]
    assert stats["comparisons"] == 12
    assert stats["parity_mismatches"] == 0
    surfaces = observer["comparisons_by_surface"]
    assert surfaces["watcher.template_match"] == 3
    assert surfaces["node.template_match"] == 3
    assert surfaces["node.wait_template"] == 3
    assert surfaces["monitor.template_match"] == 3


def test_shadow_parity_matrix_preserves_safety_flags():
    payload = run_framebus_shadow_parity_matrix(self_test=True, frames=2)
    for key in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[key] is False


def test_shadow_parity_matrix_report_is_metadata_only():
    payload = run_framebus_shadow_parity_matrix(self_test=True, frames=1)
    assert "payload" not in str(payload["matrix_cases"])
    assert payload["matrix_case_counts"]["by_category"]["request_variant"] >= 6
