from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import (
    make_headless_condition_group_action_target_demo_project,
    make_headless_condition_group_none_demo_project,
    make_headless_condition_group_priority_demo_project,
    make_headless_wait_any_action_target_demo_project,
    make_headless_wait_any_timeout_demo_project,
    make_headless_wait_any_priority_demo_project,
    save_blueprint_v2,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_condition_wait_any_action_target import (
    HEADLESS_CONDITION_GROUP_ACTION_TARGET,
    HEADLESS_CONDITION_GROUP_NONE_SAFETY,
    HEADLESS_WAIT_ANY_ACTION_TARGET,
    HEADLESS_WAIT_ANY_TIMEOUT_SAFETY,
    build_headless_condition_group_action_target,
    build_headless_condition_group_none_safety,
    build_headless_condition_group_priority_determinism,
    build_headless_wait_any_action_target,
    build_headless_wait_any_timeout_safety,
    build_headless_wait_any_priority_determinism,
    check_headless_condition_group_action_target_payload,
    check_headless_condition_group_none_payload,
    check_headless_condition_group_priority_payload,
    check_headless_wait_any_action_target_payload,
    check_headless_wait_any_timeout_payload,
    check_headless_wait_any_priority_payload,
)


def test_headless_condition_group_action_target_smoke(tmp_path):
    payload = build_headless_condition_group_action_target(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_CONDITION_GROUP_ACTION_TARGET
    assert payload["ok"] is True
    assert check_headless_condition_group_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["matched_name"] == "color_hit"
    assert focus["recognition_op"] == "color_match"
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}


def test_headless_condition_group_none_safety_smoke(tmp_path):
    payload = build_headless_condition_group_none_safety(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_CONDITION_GROUP_NONE_SAFETY
    assert payload["ok"] is True
    assert check_headless_condition_group_none_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False


def test_headless_wait_any_action_target_smoke(tmp_path):
    payload = build_headless_wait_any_action_target(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_WAIT_ANY_ACTION_TARGET
    assert payload["ok"] is True
    assert check_headless_wait_any_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["attempts"] == 3
    assert focus["matched_name"] == "multi_color_hit"
    assert focus["recognition_op"] == "multi_color_match"
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}


def test_headless_wait_any_timeout_safety_smoke(tmp_path):
    payload = build_headless_wait_any_timeout_safety(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_WAIT_ANY_TIMEOUT_SAFETY
    assert payload["ok"] is True
    assert check_headless_wait_any_timeout_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["timed_out"] is True
    assert focus["attempts"] == 3
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False


def test_condition_group_project_consumes_external_predicates(tmp_path: Path):
    project = make_headless_condition_group_action_target_demo_project()
    assert any(edge.dst_node == "condition_group" and edge.dst_port == "case_2_bool" for edge in project.edges)
    project_path = tmp_path / "headless_condition_group_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_condition_group_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_condition_group_action_target_payload(payload) == []
    assert payload["focus"]["matched_name"] == "color_hit"


def test_condition_group_none_project_safe_no_input(tmp_path: Path):
    project = make_headless_condition_group_none_demo_project()
    project_path = tmp_path / "headless_condition_group_none_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_condition_group_none_safety(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_condition_group_none_payload(payload) == []
    assert payload["safe_no_input"] is True


def test_wait_any_project_consumes_external_predicates(tmp_path: Path):
    project = make_headless_wait_any_action_target_demo_project()
    assert any(edge.dst_node == "wait_any" and edge.dst_port == "condition_2_bool" for edge in project.edges)
    project_path = tmp_path / "headless_wait_any_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_any_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_wait_any_action_target_payload(payload) == []
    assert payload["focus"]["attempts"] == 3
    assert payload["focus"]["matched_name"] == "multi_color_hit"


def test_wait_any_timeout_project_safe_no_input(tmp_path: Path):
    project = make_headless_wait_any_timeout_demo_project()
    project_path = tmp_path / "headless_wait_any_timeout_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_any_timeout_safety(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_wait_any_timeout_payload(payload) == []
    assert payload["safe_no_input"] is True
    assert payload["focus"]["timed_out"] is True


def test_headless_condition_group_priority_smoke(tmp_path):
    payload = build_headless_condition_group_priority_determinism(output_dir=tmp_path)
    assert payload["ok"] is True
    assert check_headless_condition_group_priority_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched_name"] == "color_high_priority_hit"
    assert focus["matched_priority"] == 90
    assert focus["evaluation_mode"] == "priority"
    assert focus["route"] == "case_2"
    assert focus["recognition_op"] == "color_match"
    assert focus["target_xy"] == {"x": 370, "y": 213}


def test_headless_wait_any_priority_smoke(tmp_path):
    payload = build_headless_wait_any_priority_determinism(output_dir=tmp_path)
    assert payload["ok"] is True
    assert check_headless_wait_any_priority_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched_name"] == "multi_color_high_priority_hit"
    assert focus["matched_priority"] == 90
    assert focus["evaluation_mode"] == "priority"
    assert focus["attempts"] == 2
    assert focus["recognition_op"] == "multi_color_match"
    assert focus["target_xy"] == {"x": 370, "y": 213}


def test_condition_group_priority_project_deterministic(tmp_path: Path):
    project = make_headless_condition_group_priority_demo_project()
    project_path = tmp_path / "headless_condition_group_priority_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_condition_group_priority_determinism(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_condition_group_priority_payload(payload) == []
    assert payload["focus"]["matched_name"] == "color_high_priority_hit"
    assert payload["focus"]["route"] == "case_2"


def test_wait_any_priority_project_deterministic(tmp_path: Path):
    project = make_headless_wait_any_priority_demo_project()
    project_path = tmp_path / "headless_wait_any_priority_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_any_priority_determinism(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_wait_any_priority_payload(payload) == []
    assert payload["focus"]["matched_name"] == "multi_color_high_priority_hit"
    assert payload["focus"]["attempts"] == 2
