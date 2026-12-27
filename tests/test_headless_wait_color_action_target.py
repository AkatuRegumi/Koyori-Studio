from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import make_headless_wait_color_action_target_demo_project, make_headless_wait_color_action_target_timeout_demo_project, save_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_wait_color_action_target import (
    HEADLESS_WAIT_COLOR_ACTION_TARGET_POLLING,
    HEADLESS_WAIT_COLOR_ACTION_TARGET_TIMEOUT_SAFETY,
    build_headless_wait_color_action_target,
    build_headless_wait_color_action_target_timeout,
    check_headless_wait_color_action_target_payload,
    check_headless_wait_color_action_target_timeout_payload,
)


def test_headless_wait_color_action_target_polling_smoke(tmp_path):
    payload = build_headless_wait_color_action_target(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_WAIT_COLOR_ACTION_TARGET_POLLING
    assert payload["ok"] is True
    assert check_headless_wait_color_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 3
    assert focus["recognition_center"] == {"x": 370, "y": 213}
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False


def test_headless_wait_color_action_target_timeout_smoke(tmp_path):
    payload = build_headless_wait_color_action_target_timeout(output_dir=tmp_path)
    assert payload["integration"] == HEADLESS_WAIT_COLOR_ACTION_TARGET_TIMEOUT_SAFETY
    assert payload["ok"] is True
    assert check_headless_wait_color_action_target_timeout_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 0
    assert focus["wait_timeout"] is True
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert payload["reason"] == "wait_color_match_timeout_no_action_target"


def test_headless_wait_color_project_uses_connected_color_resource(tmp_path: Path):
    project = make_headless_wait_color_action_target_demo_project()
    wait_node = next(node for node in project.nodes if node.id == "wait_color_match")
    # The fallback color would hit the early miss frames; matched_at=3 proves the
    # connected color resource drives the polling sample.
    assert wait_node.params["color"] == "#203040"
    assert any(edge.dst_node == "wait_color_match" and edge.dst_port == "color_points" for edge in project.edges)
    project_path = tmp_path / "headless_wait_color_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_color_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_wait_color_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["color"] == "#F0AA5A"
    assert focus["wait_attempts"] == 3
    assert focus["wait_matched_at"] == 3


def test_headless_wait_color_timeout_project_uses_connected_color_resource(tmp_path: Path):
    project = make_headless_wait_color_action_target_timeout_demo_project()
    wait_node = next(node for node in project.nodes if node.id == "wait_color_match")
    # The fallback color would match every timeout frame; timeout proves the
    # connected target-color resource is authoritative.
    assert wait_node.params["color"] == "#203040"
    project_path = tmp_path / "headless_wait_color_action_target_timeout_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_wait_color_action_target_timeout(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_wait_color_action_target_timeout_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["color"] == "#F0AA5A"
    assert focus["wait_timeout"] is True
    assert payload["safe_no_input"] is True
