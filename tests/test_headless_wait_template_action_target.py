from automation_studio.blueprint_v2.demo import (
    make_headless_wait_template_action_target_demo_project,
    make_headless_wait_template_action_target_timeout_demo_project,
)
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_wait_template_action_target import (
    HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING,
    HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY,
    build_headless_wait_template_action_target_polling,
    build_headless_wait_template_action_target_timeout_safety,
    check_headless_wait_template_action_target_payload,
    check_headless_wait_template_action_target_timeout_payload,
)


def test_headless_wait_template_action_target_polling_smoke(tmp_path):
    payload = build_headless_wait_template_action_target_polling(output_dir=tmp_path)
    assert payload["schema_version"] == "headless_wait_template_action_target_polling_report_v0_1"
    assert payload["integration"] == HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING
    assert payload["ok"] is True
    assert check_headless_wait_template_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 3
    assert focus["wait_timeout"] is False
    assert focus["target_exists"] is True
    assert focus["input_executed"] is True
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False
    assert focus["target_xy"] == focus["input_xy"] == focus["recognition_center"]


def test_headless_wait_template_action_target_polling_project(tmp_path):
    project_path = tmp_path / "headless_wait_template_action_target_demo.blueprint_v2.json"
    project = make_headless_wait_template_action_target_demo_project()
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_template_action_target_polling(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert payload["integration"] == HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING
    assert payload["ok"] is True
    assert check_headless_wait_template_action_target_payload(payload) == []
    assert payload["visited"] == ["start", "wait_template_match", "target_from_wait", "click_target", "log_done"]
    focus = payload["focus"]
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 3
    assert focus["target_xy"] == focus["input_xy"] == focus["recognition_center"]


def test_headless_wait_template_action_target_timeout_smoke(tmp_path):
    payload = build_headless_wait_template_action_target_timeout_safety(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY
    assert payload["ok"] is True
    assert check_headless_wait_template_action_target_timeout_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 0
    assert focus["wait_timeout"] is True
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert "click_target" not in payload["visited"]


def test_headless_wait_template_action_target_timeout_project(tmp_path):
    project_path = tmp_path / "headless_wait_template_action_target_timeout_demo.blueprint_v2.json"
    project = make_headless_wait_template_action_target_timeout_demo_project()
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_template_action_target_timeout_safety(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert payload["integration"] == HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY
    assert payload["ok"] is True
    assert check_headless_wait_template_action_target_timeout_payload(payload) == []
    assert payload["visited"] == ["start", "wait_template_match", "target_from_wait", "log_safe"]
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["wait_timeout"] is True
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
