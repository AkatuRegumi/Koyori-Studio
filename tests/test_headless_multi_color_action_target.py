from pathlib import Path

from automation_studio.blueprint_v2 import make_headless_multi_color_action_target_demo_project, make_headless_multi_color_action_target_miss_demo_project, save_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_multi_color_action_target import (
    build_headless_multi_color_action_target,
    build_headless_multi_color_action_target_miss,
    check_headless_multi_color_action_target_payload,
    check_headless_multi_color_action_target_miss_payload,
)


def test_headless_multi_color_action_target_project_success(tmp_path: Path) -> None:
    project = make_headless_multi_color_action_target_demo_project()
    project_path = tmp_path / "headless_multi_color_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_multi_color_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_multi_color_action_target_payload(payload) == []
    focus = payload["focus"]
    assert payload["ok"] is True
    assert focus["matched"] is True
    assert focus["point_count"] == 3
    assert focus["matched_count"] == 3
    assert focus["anchor_point"] == {"x": 370, "y": 213}
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert focus["target_source_kind"] == "headless_multi_color_match"
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False


def test_headless_multi_color_action_target_project_miss_safety(tmp_path: Path) -> None:
    project = make_headless_multi_color_action_target_miss_demo_project()
    project_path = tmp_path / "headless_multi_color_action_target_miss_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_multi_color_action_target_miss(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_multi_color_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert payload["ok"] is True
    assert focus["matched"] is False
    assert focus["point_count"] == 3
    assert focus["failed_count"] == 1
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert payload["reason"] == "multi_color_no_match_no_action_target"
