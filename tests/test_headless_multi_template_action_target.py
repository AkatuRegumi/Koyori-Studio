from automation_studio.runtime_plan.headless_multi_template_action_target import (
    HEADLESS_MULTI_TEMPLATE_ACTION_TARGET,
    HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS,
    build_headless_multi_template_action_target,
    build_headless_multi_template_action_target_miss,
    check_headless_multi_template_action_target_payload,
    check_headless_multi_template_action_target_miss_payload,
)


def test_headless_multi_template_action_target_success(tmp_path):
    payload = build_headless_multi_template_action_target(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_MULTI_TEMPLATE_ACTION_TARGET
    assert payload["ok"] is True
    assert check_headless_multi_template_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["matched_template"] == "target_button"
    assert focus["candidate_count"] == 3
    assert focus["recognition_center"] == {"x": 370, "y": 213}
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False


def test_headless_multi_template_action_target_miss_safe(tmp_path):
    payload = build_headless_multi_template_action_target_miss(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS
    assert payload["ok"] is True
    assert check_headless_multi_template_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert "click_target" not in payload["visited"]
