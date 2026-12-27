from automation_studio.blueprint_v2.demo import (
    make_headless_template_action_target_dry_run_demo_project,
    make_headless_template_action_target_miss_demo_project,
)
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_template_action_target import (
    HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
    HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY,
    HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION,
    build_headless_template_action_target_dry_run,
    build_headless_template_action_target_miss_safety,
    build_headless_template_action_target_project_dry_run,
    check_headless_template_action_target_miss_payload,
    check_headless_template_action_target_payload,
    check_headless_template_action_target_project_payload,
)


def test_headless_template_action_target_dry_run_smoke(tmp_path):
    payload = build_headless_template_action_target_dry_run(output_dir=tmp_path)
    assert payload["schema_version"] == "headless_template_action_target_dry_run_report_v0_1"
    assert payload["integration"] == HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION
    assert payload["ok"] is True
    assert check_headless_template_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False
    assert focus["target_xy"] == focus["input_xy"] == focus["recognition_center"]
    assert focus["target_coordinate_space"] == "screen"
    assert focus["input_coordinate_space"] == "screen"


def test_headless_template_action_target_project_dry_run(tmp_path):
    project_path = tmp_path / "headless_template_action_target_dry_run_demo.blueprint_v2.json"
    project = make_headless_template_action_target_dry_run_demo_project()
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_template_action_target_project_dry_run(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert payload["integration"] == HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION
    assert payload["ok"] is True
    assert check_headless_template_action_target_project_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["target_exists"] is True
    assert focus["input_executed"] is True
    assert focus["target_xy"] == focus["input_xy"] == focus["recognition_center"]


def test_headless_template_action_target_miss_safety_smoke(tmp_path):
    payload = build_headless_template_action_target_miss_safety(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY
    assert payload["ok"] is True
    assert check_headless_template_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert "click_target" not in payload["visited"]


def test_headless_template_action_target_miss_safety_project(tmp_path):
    project_path = tmp_path / "headless_template_action_target_miss_demo.blueprint_v2.json"
    project = make_headless_template_action_target_miss_demo_project()
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_template_action_target_miss_safety(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert payload["integration"] == HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY
    assert payload["ok"] is True
    assert check_headless_template_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert payload["visited"] == ["start", "template_match", "target_from_match", "log_safe"]
