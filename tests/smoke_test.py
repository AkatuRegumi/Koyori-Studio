from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    make_color_demo_project,
    make_logic_branch_demo_project,
    make_logic_selector_demo_project,
    make_logic_wait_until_demo_project,
    make_variable_demo_project,
    make_timer_demo_project,
    make_expression_demo_project,
    make_action_target_point_demo_project,
    make_action_target_resource_demo_project,
    make_action_target_move_demo_project,
    make_complex_input_mouse_demo_project,
    make_complex_input_keyboard_demo_project,
    make_recognition_target_template_demo_project,
    make_recognition_target_offset_demo_project,
    make_recognition_target_fallback_demo_project,
    make_template_match_binding_demo_project,
    make_template_match_score_branch_demo_project,
    make_color_match_binding_demo_project,
    make_multi_color_binding_demo_project,
    make_color_score_branch_demo_project,
    make_coordinate_target_offset_demo_project,
    make_capture_region_recognition_target_demo_project,
    make_target_space_convert_demo_project,
    make_debug_artifact_template_demo_project,
    make_debug_artifact_color_demo_project,
    make_debug_artifact_coordinate_target_demo_project,
    make_run_report_template_success_demo_project,
    make_run_report_color_success_demo_project,
    make_run_report_recognition_miss_demo_project,
    make_debug_preview_template_demo_project,
    make_debug_preview_color_demo_project,
    make_debug_preview_coordinate_target_demo_project,
    make_watcher_template_hit_demo_project,
    make_watcher_color_hit_demo_project,
    make_monitor_wait_event_demo_project,
    make_watcher_target_click_demo_project,
    make_watcher_report_preview_demo_project,
    make_watcher_stable_hits_demo_project,
    make_watcher_timeout_demo_project,
    make_watcher_cooldown_demo_project,
    make_watcher_rearm_demo_project,
    make_watcher_target_click_advanced_demo_project,
    make_watcher_target_offset_demo_project,
    make_watcher_target_random_demo_project,
    make_watcher_target_fallback_demo_project,
    make_auto_data_link_recognition_target_demo_project,
    make_auto_data_link_action_target_click_demo_project,
    make_flow_sequence_data_fanout_demo_project,
    make_condition_group_expression_demo_project,
    make_condition_group_recognition_score_demo_project,
    make_condition_group_template_cases_demo_project,
    make_condition_group_target_click_demo_project,
    make_condition_group_none_matched_demo_project,
    make_condition_predicate_recognition_group_demo_project,
    make_condition_predicate_target_exists_demo_project,
    make_condition_predicate_bool_logic_demo_project,
    make_condition_group_active_eval_demo_project,
    make_wait_any_active_eval_demo_project,
    make_wait_any_timeout_demo_project,
    make_state_machine_scope_demo_project,
    make_state_machine_scope_event_bus_demo_project,
    make_state_machine_scope_watcher_monitor_demo_project,
    make_state_machine_assert_failure_demo_project,
    make_minimal_demo_project,
    make_probe_action_demo_project,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan, run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements, check_runtime_service_requirement_audit, render_runtime_service_requirements_text
from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent
from automation_studio.architecture_guard import run_architecture_guard
from automation_studio.debug_coverage import check_debug_coverage
from automation_studio.debug_artifacts import build_debug_artifact_payloads
from automation_studio.run_reports import build_failure_report, build_run_report_payloads, build_run_summary, render_run_summary_text
from automation_studio.debug_surface_summary import build_debug_surface_summary, render_debug_surface_summary_text
from automation_studio.debug_preview import build_debug_preview_payloads
from automation_studio.watcher_monitor_report import build_watcher_monitor_payloads
from automation_studio.services import ActionTargetResolver, InputRequest, InputService



def _run_project(project, expected_resources: int = 0):
    registry = default_registry()
    validation = validate_blueprint_v2(project, registry)
    assert validation.ok, validation.errors
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    assert len(plan.resources) >= expected_resources
    result = run_minimal_runtime_plan(plan)
    assert result.ok, result.error
    return plan, result



def test_region_resource_node_accepts_resource_id_binding():
    project = BlueprintV2Project(
        name="region resource id validation demo",
        entry_node="start",
        resources=[
            BlueprintV2Resource(
                id="search_region",
                resource_type="region",
                name="搜索区域",
                value={"x": 10, "y": 20, "width": 300, "height": 160, "coordinate_space": "screen"},
            )
        ],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "region_ref",
                "resource.region",
                "区域资源",
                Position(0, 120),
                {"resource_id": "search_region", "x": 0, "y": 0, "width": 0, "height": 0, "space": "screen"},
            ),
            BlueprintV2Node("log", "core.log", "日志", Position(300, 0), {"message": "region resource ok"}),
        ],
        edges=[BlueprintV2Edge("e_start_log", "exec", "start", "success", "log", "exec_in")],
    )
    registry = default_registry()
    validation = validate_blueprint_v2(project, registry)
    assert validation.ok, validation.errors
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    region = next(resource for resource in plan.resources if resource.id == "region_ref")
    assert region.value["__resource_id"] == "search_region"
    assert region.value["x"] == 10
    assert region.value["width"] == 300

def test_minimal_demo():
    plan, result = _run_project(make_minimal_demo_project())
    assert result.visited == ["start", "log_hello", "wait_1", "log_done"]
    assert "Blueprint v2 demo done" in result.log_lines


def test_probe_action_demo():
    plan, result = _run_project(make_probe_action_demo_project(), expected_resources=2)
    assert any(node.id == "probe_button" and node.input_bindings for node in plan.nodes)
    assert any("[PROBE] probe_button template_match" in line for line in result.log_lines)
    assert any("[INPUT] click_button mouse_click" in line for line in result.log_lines)


def test_color_demo():
    plan, result = _run_project(make_color_demo_project(), expected_resources=1)
    assert any(resource.resource_type == "color_point_set" for resource in plan.resources)
    assert any("multi_color_match" in line for line in result.log_lines)




def test_logic_branch_demo():
    plan, result = _run_project(make_logic_branch_demo_project())
    assert result.visited == ["start", "compare_true", "branch", "log_true"]
    assert "logic branch true path" in result.log_lines
    assert result.data_outputs["compare_true"]["result"] is True


def test_logic_wait_until_demo():
    plan, result = _run_project(make_logic_wait_until_demo_project())
    assert result.visited == ["start", "wait_true", "log_success", "wait_false", "log_timeout"]
    assert "wait_until success path" in result.log_lines
    assert "wait_until timeout path" in result.log_lines


def test_logic_selector_demo():
    plan, result = _run_project(make_logic_selector_demo_project())
    assert result.visited == ["start", "selector", "log_b"]
    assert "selector case B" in result.log_lines
    assert result.data_outputs["selector"]["selected"] == "case_b"



def test_variable_demo():
    plan, result = _run_project(make_variable_demo_project())
    assert result.visited == ["start", "set_count", "add_count", "get_count", "compare_count", "branch", "log_true"]
    assert result.variable_store.get("count") == 3
    assert result.data_outputs["compare_count"]["result"] is True
    assert "variable demo true path" in result.log_lines


def test_timer_demo():
    plan, result = _run_project(make_timer_demo_project())
    assert result.visited == ["start", "timer_start", "wait_short", "timer_read", "timer_check", "log_true"]
    assert "main_timer" in result.timer_store
    assert result.data_outputs["timer_check"]["result"] is True
    assert "timer demo true path" in result.log_lines


def test_expression_demo():
    plan, result = _run_project(make_expression_demo_project())
    assert result.visited == ["start", "set_count", "set_flag", "expression", "log_true"]
    assert result.variable_store.get("count") == 3
    assert result.variable_store.get("flag") is True
    assert result.data_outputs["expression"]["result"] is True
    assert "expression demo true path" in result.log_lines


def test_action_target_point_demo():
    plan, result = _run_project(make_action_target_point_demo_project())
    assert result.visited == ["start", "target_point", "click_target", "log_done"]
    assert result.data_outputs["target_point"]["target"]["schema_version"] == "action_target_v1"
    assert result.data_outputs["click_target"]["result"]["target_mode"] == "action_target_v1"
    assert "action target point demo done" in result.log_lines


def test_action_target_resource_demo():
    plan, result = _run_project(make_action_target_resource_demo_project(), expected_resources=1)
    assert result.visited == ["start", "target_from_point", "click_target", "log_done"]
    assert result.data_outputs["target_from_point"]["target"]["x"] == 325
    assert result.data_outputs["target_from_point"]["target"]["y"] == 235
    assert "action target resource demo done" in result.log_lines


def test_action_target_move_demo():
    plan, result = _run_project(make_action_target_move_demo_project())
    assert result.visited == ["start", "target_point", "move_target", "log_done"]
    assert result.data_outputs["target_point"]["target"]["coordinate_space"] == "window_client"
    assert result.data_outputs["move_target"]["result"]["action"] == "mouse_move"
    assert "action target move demo done" in result.log_lines


def test_complex_input_mouse_demo():
    plan, result = _run_project(make_complex_input_mouse_demo_project())
    assert result.visited == ["start", "target_a", "target_b", "click_adv", "double_click", "press_target", "scroll_target", "drag_target", "log_done"]
    assert result.data_outputs["click_adv"]["result"]["metadata"]["click_count"] == 1
    assert result.data_outputs["double_click"]["result"]["action"] == "mouse_double_click"
    assert result.data_outputs["press_target"]["result"]["action"] == "mouse_press"
    assert result.data_outputs["scroll_target"]["result"]["action"] == "mouse_scroll"
    assert result.data_outputs["drag_target"]["result"]["action"] == "mouse_drag"
    assert result.data_outputs["drag_target"]["to_x"] == 420
    assert "complex input mouse demo done" in result.log_lines


def test_complex_input_keyboard_demo():
    plan, result = _run_project(make_complex_input_keyboard_demo_project())
    assert result.visited == ["start", "hotkey", "key_sequence", "type_text", "log_done"]
    assert result.data_outputs["hotkey"]["result"]["action"] == "hotkey"
    assert result.data_outputs["hotkey"]["result"]["metadata"]["keys"] == ["ctrl", "s"]
    assert result.data_outputs["key_sequence"]["result"]["metadata"]["keys"] == ["w", "a", "s", "d"]
    assert result.data_outputs["type_text"]["result"]["metadata"]["text_length"] == len("hello automation")
    assert "complex input keyboard demo done" in result.log_lines



def test_recognition_target_template_demo():
    plan, result = _run_project(make_recognition_target_template_demo_project(), expected_resources=1)
    assert result.visited == ["start", "probe_button", "target_from_recognition", "click_target", "log_done"]
    target = result.data_outputs["target_from_recognition"]["target"]
    assert target["schema_version"] == "action_target_v1"
    assert target["x"] == 640
    assert target["y"] == 360
    assert target["metadata"]["matched"] is True
    assert result.data_outputs["click_target"]["result"]["target_mode"] == "action_target_v1"
    assert "recognition target template demo done" in result.log_lines


def test_recognition_target_offset_demo():
    plan, result = _run_project(make_recognition_target_offset_demo_project(), expected_resources=1)
    assert result.visited == ["start", "probe_box", "target_from_recognition", "move_target", "log_done"]
    target = result.data_outputs["target_from_recognition"]["target"]
    assert target["x"] == 560
    assert target["y"] == 335
    assert target["metadata"]["anchor"] == "bottom_right"
    assert target["metadata"]["anchor_source"] == "box.bottom_right"
    assert "recognition target offset demo done" in result.log_lines


def test_recognition_target_fallback_demo():
    plan, result = _run_project(make_recognition_target_fallback_demo_project(), expected_resources=1)
    assert result.visited == ["start", "probe_missing", "target_fallback", "click_target", "log_done"]
    target = result.data_outputs["target_fallback"]["target"]
    assert target["x"] == 50
    assert target["y"] == 60
    assert target["source_kind"] == "fallback_recognition"
    assert target["metadata"]["matched"] is False
    assert target["metadata"]["used_fallback"] is True
    assert "recognition target fallback demo done" in result.log_lines



def test_template_match_binding_demo():
    plan, result = _run_project(make_template_match_binding_demo_project(), expected_resources=2)
    assert result.visited == ["start", "template_match", "target_from_match", "click_target", "log_done"]
    recognition = result.recognition_results["template_match"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["result_type"] == "template_match"
    assert recognition["metadata"]["template"]["resource_id"] == "template_button"
    assert recognition["metadata"]["capture_source"]["resource_id"] == "capture_screen"
    assert result.data_outputs["template_match"]["score"] == 0.97
    assert result.data_outputs["template_match"]["center_x"] == 640
    assert result.data_outputs["template_match"]["center_y"] == 360
    target = result.data_outputs["target_from_match"]["target"]
    assert target["x"] == 640
    assert target["y"] == 360
    assert result.data_outputs["click_target"]["result"]["target_mode"] == "action_target_v1"
    assert "template match binding demo done" in result.log_lines


def test_template_match_score_branch_demo():
    plan, result = _run_project(make_template_match_score_branch_demo_project(), expected_resources=1)
    assert result.visited == ["start", "template_match", "compare_score", "branch", "log_true"]
    assert result.data_outputs["template_match"]["score"] == 0.96
    assert result.data_outputs["compare_score"]["result"] is True
    assert "template match score branch true" in result.log_lines




def test_color_match_binding_demo():
    plan, result = _run_project(make_color_match_binding_demo_project(), expected_resources=1)
    assert result.visited == ["start", "color_match", "target_from_color", "click_target", "log_done"]
    recognition = result.recognition_results["color_match"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["result_type"] == "color_match"
    assert recognition["metadata"]["color"] == "#B97879"
    assert recognition["metadata"]["tolerance"] == 18
    assert result.data_outputs["color_match"]["score"] == 0.94
    assert result.data_outputs["color_match"]["matched_count"] == 1
    target = result.data_outputs["target_from_color"]["target"]
    assert target["x"] == 240
    assert target["y"] == 180
    assert result.data_outputs["click_target"]["result"]["target_mode"] == "action_target_v1"
    assert "color match binding demo done" in result.log_lines


def test_multi_color_binding_demo():
    plan, result = _run_project(make_multi_color_binding_demo_project(), expected_resources=2)
    assert result.visited == ["start", "multi_color_match", "target_from_multi", "move_target", "log_done"]
    recognition = result.recognition_results["multi_color_match"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["result_type"] == "multi_color_match"
    assert recognition["metadata"]["color_points"]["resource_id"] == "colors"
    assert recognition["point_count"] == 3
    assert recognition["matched_count"] == 3
    assert result.data_outputs["multi_color_match"]["center_x"] == 120
    assert result.data_outputs["multi_color_match"]["center_y"] == 133
    target = result.data_outputs["target_from_multi"]["target"]
    assert target["x"] == 120
    assert target["y"] == 133
    assert result.data_outputs["move_target"]["result"]["action"] == "mouse_move"
    assert "multi color binding demo done" in result.log_lines


def test_color_score_branch_demo():
    plan, result = _run_project(make_color_score_branch_demo_project(), expected_resources=1)
    assert result.visited == ["start", "color_match", "compare_score", "branch", "log_true"]
    assert result.data_outputs["color_match"]["score"] == 0.93
    assert result.data_outputs["color_match"]["matched"] is True
    assert result.data_outputs["compare_score"]["result"] is True
    assert "color score branch true" in result.log_lines



def test_coordinate_target_offset_demo():
    plan, result = _run_project(make_coordinate_target_offset_demo_project())
    assert result.visited == ["start", "target_point", "target_offset", "move_target", "log_done"]
    target = result.data_outputs["target_offset"]["target"]
    assert target["x"] == 110
    assert target["y"] == 195
    assert target["coordinate_space"] == "window_client"
    assert result.data_outputs["move_target"]["result"]["coordinate_space"] == "window_client"
    assert "coordinate target offset demo done" in result.log_lines


def test_capture_region_recognition_target_demo():
    plan, result = _run_project(make_capture_region_recognition_target_demo_project(), expected_resources=2)
    assert result.visited == ["start", "color_match_region", "target_from_region", "convert_to_screen", "click_target", "log_done"]
    recognition = result.recognition_results["color_match_region"]
    assert recognition["coordinate_space"] == "region"
    assert recognition["source_region"]["x"] == 100
    assert recognition["source_region"]["y"] == 200
    raw_target = result.data_outputs["target_from_region"]["target"]
    assert raw_target["x"] == 20
    assert raw_target["y"] == 30
    assert raw_target["coordinate_space"] == "region"
    converted = result.data_outputs["convert_to_screen"]["target"]
    assert converted["x"] == 120
    assert converted["y"] == 230
    assert converted["coordinate_space"] == "screen"
    assert result.data_outputs["convert_to_screen"]["transform"]["mode"] == "region_offset"
    assert "capture region recognition target demo done" in result.log_lines


def test_target_space_convert_demo():
    plan, result = _run_project(make_target_space_convert_demo_project())
    assert result.visited == ["start", "capture_target", "convert_to_screen", "debug_target", "move_target", "log_done"]
    converted = result.data_outputs["convert_to_screen"]["target"]
    assert converted["x"] == 50
    assert converted["y"] == 60
    assert converted["coordinate_space"] == "screen"
    assert result.data_outputs["convert_to_screen"]["transform"]["mode"] == "no_service_transform"
    assert any("[TARGET_DEBUG] debug_target" in line for line in result.log_lines)
    assert "target space convert demo done" in result.log_lines


def test_debug_artifact_template_demo():
    plan, result = _run_project(make_debug_artifact_template_demo_project(), expected_resources=2)
    assert result.visited == ["start", "template_match", "target_from_match", "click_target", "log_done"]
    payloads = build_debug_artifact_payloads(result, project_path="examples/debug_artifact_template_demo.blueprint_v2.json")
    assert payloads["recognition_results.json"]["count"] >= 1
    assert payloads["action_targets.json"]["count"] >= 1
    assert payloads["runtime_node_results.json"]["count"] >= 5
    assert "debug artifact template demo done" in result.log_lines


def test_debug_artifact_color_demo():
    plan, result = _run_project(make_debug_artifact_color_demo_project(), expected_resources=1)
    assert result.visited == ["start", "color_match", "target_from_color", "move_target", "log_done"]
    payloads = build_debug_artifact_payloads(result, project_path="examples/debug_artifact_color_demo.blueprint_v2.json")
    assert payloads["recognition_results.json"]["items"][0]["result_type"] == "color_match"
    assert payloads["action_targets.json"]["count"] >= 1
    assert "debug artifact color demo done" in result.log_lines


def test_debug_artifact_coordinate_target_demo():
    plan, result = _run_project(make_debug_artifact_coordinate_target_demo_project(), expected_resources=2)
    assert result.visited == ["start", "color_match_region", "target_from_region", "convert_to_screen", "debug_target", "click_target", "log_done"]
    payloads = build_debug_artifact_payloads(result, project_path="examples/debug_artifact_coordinate_target_demo.blueprint_v2.json")
    assert payloads["recognition_results.json"]["count"] >= 1
    assert payloads["action_targets.json"]["count"] >= 1
    assert payloads["coordinate_transforms.json"]["count"] >= 1
    transform = payloads["coordinate_transforms.json"]["items"][0]
    assert transform["mode"] == "region_offset"
    assert transform["from_space"] == "region"
    assert transform["to_space"] == "screen"
    assert "debug artifact coordinate target demo done" in result.log_lines

def test_run_report_template_success_demo():
    plan, result = _run_project(make_run_report_template_success_demo_project(), expected_resources=2)
    assert result.visited == ["start", "template_match", "target_from_match", "click_target", "log_done"]
    payloads = build_run_report_payloads(result, project_path="examples/run_report_template_success_demo.blueprint_v2.json")
    assert payloads["run_summary.json"]["ok"] is True
    assert payloads["run_summary.json"]["recognition_matched_count"] >= 1
    assert payloads["run_summary.json"]["action_target_count"] >= 1
    assert payloads["debug_timeline.json"]["count"] >= 5
    assert "run report template success demo done" in result.log_lines


def test_run_report_color_success_demo():
    plan, result = _run_project(make_run_report_color_success_demo_project(), expected_resources=1)
    assert result.visited == ["start", "color_match", "target_from_color", "move_target", "log_done"]
    payloads = build_run_report_payloads(result, project_path="examples/run_report_color_success_demo.blueprint_v2.json")
    assert payloads["run_summary.json"]["recognition_count"] >= 1
    assert payloads["run_summary.json"]["action_target_count"] >= 1
    assert payloads["failure_report.json"]["suggestions"]
    assert "run report color success demo done" in result.log_lines


def test_run_report_recognition_miss_demo():
    plan, result = _run_project(make_run_report_recognition_miss_demo_project(), expected_resources=2)
    assert result.ok is True
    assert result.visited == ["start", "template_match_miss", "log_miss"]
    payloads = build_run_report_payloads(result, project_path="examples/run_report_recognition_miss_demo.blueprint_v2.json")
    summary = payloads["run_summary.json"]
    failure = payloads["failure_report.json"]
    assert summary["recognition_missed_count"] == 1
    assert summary["attention_event_count"] >= 1
    assert failure["has_attention_events"] is True
    assert failure["failure_node"] == "template_match_miss"
    assert "run report recognition miss path" in result.log_lines


def test_debug_preview_template_demo():
    plan, result = _run_project(make_debug_preview_template_demo_project(), expected_resources=2)
    assert result.visited == ["start", "template_match", "target_from_match", "click_target", "log_done"]
    payloads = build_debug_preview_payloads(result, project_path="examples/debug_preview_template_demo.blueprint_v2.json")
    manifest = payloads["debug_preview_manifest.json"]
    annotated = payloads["annotated_metadata.json"]
    assert manifest["counts"]["recognition"] >= 1
    assert manifest["counts"]["action_target"] >= 1
    assert annotated["recognition_annotations"][0]["kind"] == "recognition"
    assert "debug preview template demo done" in result.log_lines


def test_debug_preview_color_demo():
    plan, result = _run_project(make_debug_preview_color_demo_project(), expected_resources=1)
    assert result.visited == ["start", "color_match", "target_from_color", "move_target", "log_done"]
    payloads = build_debug_preview_payloads(result, project_path="examples/debug_preview_color_demo.blueprint_v2.json")
    annotated = payloads["annotated_metadata.json"]
    assert annotated["recognition_annotations"][0]["result_type"] == "color_match"
    assert annotated["target_annotations"]
    assert "debug preview color demo done" in result.log_lines


def test_debug_preview_coordinate_target_demo():
    plan, result = _run_project(make_debug_preview_coordinate_target_demo_project(), expected_resources=2)
    assert result.visited == ["start", "color_match_region", "target_from_region", "convert_to_screen", "debug_target", "click_target", "log_done"]
    payloads = build_debug_preview_payloads(result, project_path="examples/debug_preview_coordinate_target_demo.blueprint_v2.json")
    manifest = payloads["debug_preview_manifest.json"]
    annotated = payloads["annotated_metadata.json"]
    assert manifest["counts"]["coordinate_transform"] >= 1
    assert annotated["transform_annotations"][0]["mode"] == "region_offset"
    assert "debug preview coordinate target demo done" in result.log_lines


def test_watcher_template_hit_demo():
    plan, result = _run_project(make_watcher_template_hit_demo_project(), expected_resources=2)
    assert result.visited == ["start", "watch_template", "monitor_poll", "target_from_watcher", "click_target", "log_done"]
    assert any(node.task_type == "watcher" for node in plan.nodes)
    assert any(node.task_type == "monitor" for node in plan.nodes)
    recognition = result.recognition_results["watch_template"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["metadata"]["watcher_v2"] is True
    assert result.data_outputs["monitor_poll"]["event_found"] is True
    assert result.data_outputs["click_target"]["result"]["target_mode"] == "action_target_v1"
    assert "watcher template hit demo done" in result.log_lines


def test_watcher_color_hit_demo():
    plan, result = _run_project(make_watcher_color_hit_demo_project(), expected_resources=1)
    assert result.visited == ["start", "watch_color", "monitor_wait", "target_from_color", "move_target", "log_done"]
    assert result.recognition_results["watch_color"]["result_type"] == "watcher_color_match"
    assert result.data_outputs["monitor_wait"]["event_found"] is True
    assert result.data_outputs["move_target"]["result"]["action"] == "mouse_move"
    assert "watcher color hit demo done" in result.log_lines


def test_monitor_wait_event_demo():
    plan, result = _run_project(make_monitor_wait_event_demo_project())
    assert result.visited == ["start", "watch_color_miss", "monitor_wait", "log_timeout"]
    assert result.recognition_results["watch_color_miss"]["matched"] is False
    assert result.data_outputs["monitor_wait"]["event_found"] is False
    assert "monitor wait event timeout path" in result.log_lines


def test_watcher_target_click_demo():
    plan, result = _run_project(make_watcher_target_click_demo_project(), expected_resources=1)
    assert result.visited == ["start", "watch_color_region", "target_from_region", "convert_to_screen", "click_target", "log_done"]
    converted = result.data_outputs["convert_to_screen"]["target"]
    assert converted["x"] == 125
    assert converted["y"] == 235
    assert converted["coordinate_space"] == "screen"
    assert "watcher target click demo done" in result.log_lines


def test_watcher_report_preview_demo():
    plan, result = _run_project(make_watcher_report_preview_demo_project(), expected_resources=1)
    assert result.visited == ["start", "watch_multi", "monitor_poll", "target_from_multi", "convert_target", "debug_target", "move_target", "log_done"]
    artifact_payloads = build_debug_artifact_payloads(result, project_path="examples/watcher_report_preview_demo.blueprint_v2.json")
    report_payloads = build_run_report_payloads(result, project_path="examples/watcher_report_preview_demo.blueprint_v2.json")
    preview_payloads = build_debug_preview_payloads(result, project_path="examples/watcher_report_preview_demo.blueprint_v2.json")
    assert artifact_payloads["recognition_results.json"]["count"] >= 2
    assert report_payloads["run_summary.json"]["recognition_count"] >= 2
    assert preview_payloads["debug_preview_manifest.json"]["counts"]["recognition"] >= 2
    assert preview_payloads["debug_preview_manifest.json"]["counts"]["coordinate_transform"] >= 1
    assert "watcher report preview demo done" in result.log_lines



def test_watcher_stable_hits_demo():
    plan, result = _run_project(make_watcher_stable_hits_demo_project())
    assert result.visited == ["start", "watch_stable", "monitor_poll", "log_done"]
    recognition = result.recognition_results["watch_stable"]
    assert recognition["matched"] is True
    assert recognition["metadata"]["watcher_lifecycle_v1"] is True
    assert recognition["watcher_attempts"] >= 2
    assert recognition["stable_hits_required"] == 2
    assert recognition["stable_hits_current"] == 2
    payloads = build_watcher_monitor_payloads(result, project_path="examples/watcher_stable_hits_demo.blueprint_v2.json")
    event = payloads["watcher_events.json"]["items"][0]
    assert event["watcher_attempts"] >= 2
    assert event["stable_hits_required"] == 2
    assert event["watcher_outcome"] == "found"
    assert "watcher stable hits demo done" in result.log_lines


def test_watcher_timeout_demo():
    plan, result = _run_project(make_watcher_timeout_demo_project())
    assert result.visited == ["start", "watch_timeout", "monitor_wait", "log_timeout"]
    recognition = result.recognition_results["watch_timeout"]
    assert recognition["matched"] is False
    assert recognition["watcher_outcome"] == "timeout"
    assert recognition["watcher_attempts"] >= 1
    assert result.data_outputs["monitor_wait"]["event_found"] is False
    payloads = build_watcher_monitor_payloads(result, project_path="examples/watcher_timeout_demo.blueprint_v2.json")
    event = payloads["watcher_events.json"]["items"][0]
    assert event["matched"] is False
    assert event["watcher_outcome"] == "timeout"
    assert event["watcher_attempts"] >= 1
    assert payloads["monitor_events.json"]["items"][0]["outcome"] == "timeout"
    assert "watcher timeout demo timeout path" in result.log_lines


def test_watcher_target_click_advanced_demo():
    plan, result = _run_project(make_watcher_target_click_advanced_demo_project())
    assert result.visited == ["start", "watch_button", "monitor_poll", "target_from_event", "click_target", "log_done"]
    target = result.action_targets["target_from_event"]
    assert target["x"] == 550
    assert target["y"] == 315
    meta = target["metadata"]
    assert meta["watcher_action_target_v1"] is True
    assert meta["consumed_watcher"]["watcher_name"] == "advanced_button_watcher"
    assert meta["consumed_event_node"] == "watch_button"
    assert meta["target_before_offset"] == {"x": 540, "y": 320}
    assert meta["target_after_offset"] == {"x": 550, "y": 315}
    assert result.data_outputs["click_target"]["result"]["metadata"]["action_target"]["metadata"]["consumed_watcher"]["event_found"] is True
    assert "watcher target click advanced demo done" in result.log_lines


def test_watcher_target_offset_demo():
    plan, result = _run_project(make_watcher_target_offset_demo_project())
    assert result.visited == ["start", "watch_color", "target_from_event", "debug_target", "log_done"]
    target = result.action_targets["target_from_event"]
    assert target["x"] == 212
    assert target["y"] == 118
    assert target["metadata"]["target_after_offset"] == {"x": 212, "y": 118}
    assert target["metadata"]["consumed_watcher_name"] == "offset_color_watcher"
    assert "watcher target offset demo done" in result.log_lines


def test_watcher_target_random_demo():
    plan, result = _run_project(make_watcher_target_random_demo_project())
    assert result.visited == ["start", "watch_box", "target_from_event", "move_target", "log_done"]
    target = result.action_targets["target_from_event"]
    assert 377 <= target["x"] <= 423
    assert 287 <= target["y"] <= 313
    meta = target["metadata"]
    assert meta["box_random"] is True
    assert meta["random_radius"] == 3
    assert meta["target_before_offset"] != {}
    assert "watcher target random demo done" in result.log_lines


def test_watcher_target_fallback_demo():
    plan, result = _run_project(make_watcher_target_fallback_demo_project())
    assert result.visited == ["start", "watch_miss", "target_from_event", "debug_target", "log_done"]
    target = result.action_targets["target_from_event"]
    assert target["x"] == 165
    assert target["y"] == 95
    assert target["source_kind"] == "watcher_recognition_fallback"
    assert target["metadata"]["event_found"] is False
    assert target["metadata"]["fallback_to_recognition_result"] is True
    assert target["metadata"]["consumed_watcher"]["watcher_outcome"] == "timeout"
    assert "watcher target fallback demo done" in result.log_lines

def test_auto_data_link_recognition_target_demo():
    _plan, result = _run_project(make_auto_data_link_recognition_target_demo_project())
    assert result.visited == ["start", "match", "target", "click", "log_done"]
    assert result.action_targets["target"]["x"] == 420
    assert any("source=connected_action_target" in line for line in result.log_lines)
    assert "auto data link recognition target demo done" in result.log_lines


def test_auto_data_link_action_target_click_demo():
    _plan, result = _run_project(make_auto_data_link_action_target_click_demo_project())
    assert result.visited == ["start", "point", "convert", "click", "log_done"]
    assert result.action_targets["convert"]["coordinate_space"] == "screen"
    assert any("source=connected_action_target" in line for line in result.log_lines)
    assert "auto data link action target click demo done" in result.log_lines


def test_flow_sequence_data_fanout_demo():
    _plan, result = _run_project(make_flow_sequence_data_fanout_demo_project())
    assert result.visited == ["start", "point", "sequence", "debug_target", "click", "log_done"]
    assert result.data_outputs["sequence"]["branch_count"] == 2
    assert result.action_targets["debug_target"]["x"] == 320
    assert any("flow sequence data fanout demo done" in line for line in result.log_lines)


def test_action_target_v1_resolver_bridge_contract():
    resolver = ActionTargetResolver()
    target = {
        "schema_version": "action_target_v1",
        "ok": True,
        "x": 2439,
        "y": 1291,
        "coordinate_space": "screen",
        "source_kind": "recognition_result",
        "source_node": "template_match",
        "created_at": "2026-06-10T03:26:21.168+00:00",
    }
    result = resolver.resolve(
        {
            "target_mode": "action_target_v1",
            "x": 2439,
            "y": 1291,
            "coordinate_space": "screen",
            "__output_metadata": {"action_target": target},
        },
        {},
    )
    assert result.ok, result.error
    assert result.target_mode == "action_target_v1"
    assert result.resolved_xy == {"x": 2439, "y": 1291}
    assert result.source == "recognition_result"
    assert result.recognition_node_id == "template_match"


def test_target_derived_input_bridge_contract():
    service = InputService()
    result = service.execute(
        InputRequest(
            action="mouse_click",
            backend="dry_run",
            x=2439,
            y=1291,
            button="left",
            coordinate_space="screen",
            target_mode="action_target_v1",
            metadata={
                "action_target": {
                    "schema_version": "action_target_v1",
                    "ok": True,
                    "x": 2439,
                    "y": 1291,
                    "coordinate_space": "screen",
                },
                "strict_runtime_contract_v1": True,
            },
        )
    )
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["target_mode"] == "action_target_v1"
    assert payload["resolved_xy"] == {"x": 2439, "y": 1291}


def test_target_derived_complex_input_bridge_contract():
    service = InputService()
    result = service.execute(
        InputRequest(
            action="mouse_drag",
            backend="dry_run",
            x=100,
            y=120,
            button="left",
            coordinate_space="screen",
            target_mode="action_target_v1",
            metadata={
                "action_target": {"schema_version": "action_target_v1", "ok": True, "x": 100, "y": 120},
                "to_xy": {"x": 200, "y": 220},
                "strict_runtime_contract_v1": True,
            },
        )
    )
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["action"] == "mouse_drag"
    assert payload["target_mode"] == "action_target_v1"
    assert payload["resolved_xy"] == {"x": 100, "y": 120}


def test_architecture_guard():
    report = run_architecture_guard(ROOT)
    assert report.ok, [issue.format() for issue in report.errors]


def test_debug_coverage():
    report = check_debug_coverage(ROOT)
    assert report.ok, [issue.format() for issue in report.errors]


def test_output_backend_bound_window_coordinate_transform_contract():
    from automation_studio.services.input_service import InputRequest, InputService

    service = InputService()
    backends = {item["backend_id"]: item for item in service.available_backends()}
    assert "bound_foreground_pyautogui" in backends
    assert backends["bound_foreground_pyautogui"]["requires_foreground"] is True
    assert backends["bound_foreground_pyautogui"]["supports_window_handle"] is True

    result = service.execute(
        InputRequest(
            action="mouse_click",
            backend="bound_foreground_pyautogui",
            x=24,
            y=36,
            button="left",
            coordinate_space="window_client",
            target_mode="action_target_v1",
            hwnd=1234,
            window_title="Mock Bound Window",
            metadata={
                "simulate_dispatch": True,
                "bound_window": {
                    "hwnd": 1234,
                    "title": "Mock Bound Window",
                    "rect": {"left": 90, "top": 80, "right": 900, "bottom": 700},
                    "client_rect": {"left": 100, "top": 120, "right": 900, "bottom": 700},
                },
            },
        )
    )
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["backend"] == "bound_foreground_pyautogui"
    assert payload["requested_xy"] == {"x": 24, "y": 36}
    assert payload["resolved_xy"] == {"x": 124, "y": 156}
    assert payload["coordinate_space"] == "screen"
    assert payload["target_space_before"] == "window_client"
    assert payload["target_space_after"] == "screen"
    assert payload["metadata"]["window_target_transform"]["mode"] == "window_client_to_screen"



def test_run_control_success_metadata():
    plan, result = _run_project(make_minimal_demo_project())
    assert result.run_id.startswith("run_")
    assert result.run_state == "completed"
    assert result.run_control["schema_version"] == "run_control_v0_1"
    assert result.run_control["state"] == "completed"
    assert result.run_control["tick_index"] >= len(result.visited)
    assert any(event["event"] == "started" for event in result.control_events)
    assert any(event["event"] == "finished" for event in result.control_events)


def test_run_control_global_timeout_interrupts_wait():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan, run_timeout_ms=1)
    assert result.ok is False
    assert result.run_state == "timeout"
    assert result.run_control["state"] == "timeout"
    assert any("[RUN_CONTROL]" in line for line in result.log_lines)
    assert any(event.outcome == "timeout" for event in result.trace)




def test_run_summary_marks_controlled_timeout():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan, run_timeout_ms=1)
    summary = build_run_summary(result, project_path="examples/minimal_demo.blueprint_v2.json")
    text = render_run_summary_text(summary)
    assert result.run_state == "timeout"
    assert summary["final_state"] == "timeout"
    assert summary["controlled_stop"] is True
    assert "controlled_stop=True" in text
    assert "final_state=timeout" in text

def test_run_control_stop_requested_before_run():
    from automation_studio.runtime_plan import create_run_control

    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    control = create_run_control()
    control.request_stop("test stop before runner enters first node")
    result = run_minimal_runtime_plan(plan, run_control=control)
    assert result.ok is False
    assert result.run_state == "stopped"
    assert result.visited == []
    assert "run_control stopped" in result.error
    assert any(event["event"] == "stop_requested" for event in result.control_events)


def test_run_control_sleep_pump_keeps_ui_cooperative():
    from automation_studio.runtime_plan import create_run_control

    control = create_run_control(run_timeout_ms=0)
    calls = []
    control.sleep_pump = lambda: calls.append("pump")
    control.start()
    interrupt = control.sleep(0.12, node_id="wait", detail="ui_cooperative_sleep")
    assert interrupt == ""
    assert len(calls) >= 2
    assert control.state == "running"


def test_runtime_event_callback_receives_sleep_ticks():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    events = []
    result = run_minimal_runtime_plan(
        plan,
        run_timeout_ms=0,
        runtime_event_callback=lambda event: events.append(dict(event)),
    )
    assert result.ok is True
    assert result.run_state == "completed"
    assert any(event.get("event") == "sleep_tick" for event in events)



def test_worker_lifecycle_report_surface():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "log_done"],
        log_lines=["done"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("log_done", "log", "success", "done")],
        mode="runtime_dry_run_worker",
        run_id="run_worker_test",
        run_state="completed",
        run_elapsed_ms=12,
        run_control={"run_id": "run_worker_test", "state": "completed", "tick_index": 2, "run_timeout_ms": 0},
        control_events=[{"event": "run_started"}, {"event": "run_finished"}],
    )
    result.metadata = {
        "runtime_worker_thread": True,
        "runtime_worker_version": "runtime_worker_thread_v0_1",
        "runtime_worker_label": "主运行Dry-run",
        "worker_run_lifecycle_trace": "worker_run_lifecycle_trace_v0_1",
        "runtime_worker_mode": "safe_ui_run_migration",
        "runtime_worker_source_run_path": "run_runtime_plan",
        "runtime_worker_safe_ui_migration": True,
        "runtime_worker_fallback_reason": "",
        "safe_ui_run_migration": "safe_ui_run_migration_v0_1",
        "runtime_worker_state_snapshot": {"state": "running", "label": "主运行Dry-run", "worker_mode": "safe_ui_run_migration"},
    }
    summary = build_run_summary(result, project_path="worker_demo")
    assert summary["runtime_worker_thread"] is True
    assert summary["runtime_worker_mode"] == "safe_ui_run_migration"
    assert summary["worker_run_lifecycle_trace"] == "worker_run_lifecycle_trace_v0_1"
    text = render_run_summary_text(summary)
    assert "Runtime Worker:" in text
    assert "safe_ui_run_migration" in text
    surface = build_debug_surface_summary(result, project_path="worker_demo")
    assert surface["runtime_worker_focus"]
    assert surface["last_runtime_worker_focus"]["worker_run_lifecycle_trace"] == "worker_run_lifecycle_trace_v0_1"
    surface_text = render_debug_surface_summary_text(surface)
    assert "Runtime Worker focus" in surface_text


def test_worker_sync_fallback_report_surface():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_fallback",
        run_state="completed",
        run_control={"run_id": "run_worker_fallback", "state": "completed"},
    )
    result.metadata = {
        "worker_run_lifecycle_trace": "worker_run_lifecycle_trace_v0_1",
        "runtime_worker_thread": False,
        "runtime_worker_mode": "sync_fallback",
        "runtime_worker_source_run_path": "run_runtime_plan",
        "runtime_worker_safe_ui_migration": False,
        "runtime_worker_fallback_reason": "requires_ui_vision_probe:template_match",
        "safe_ui_run_migration": "safe_ui_run_migration_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_fallback_demo")
    assert summary["runtime_worker_thread"] is False
    assert summary["runtime_worker_mode"] == "sync_fallback"
    assert summary["runtime_worker_fallback_reason"] == "requires_ui_vision_probe:template_match"
    assert "requires_ui_vision_probe" in render_run_summary_text(summary)
    failure = build_failure_report(result, project_path="worker_fallback_demo", summary=summary)
    assert failure["runtime_worker_mode"] == "sync_fallback"
    assert any("fallback reason" in item for item in failure["suggestions"])


def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_minimal_demo()
    test_probe_action_demo()
    test_color_demo()
    test_logic_branch_demo()
    test_logic_wait_until_demo()
    test_logic_selector_demo()
    test_variable_demo()
    test_timer_demo()
    test_expression_demo()
    test_action_target_point_demo()
    test_action_target_resource_demo()
    test_action_target_move_demo()
    test_complex_input_mouse_demo()
    test_complex_input_keyboard_demo()
    test_recognition_target_template_demo()
    test_recognition_target_offset_demo()
    test_recognition_target_fallback_demo()
    test_template_match_binding_demo()
    test_template_match_score_branch_demo()
    test_color_match_binding_demo()
    test_multi_color_binding_demo()
    test_color_score_branch_demo()
    test_coordinate_target_offset_demo()
    test_capture_region_recognition_target_demo()
    test_target_space_convert_demo()
    test_debug_artifact_template_demo()
    test_debug_artifact_color_demo()
    test_debug_artifact_coordinate_target_demo()
    test_run_report_template_success_demo()
    test_run_report_color_success_demo()
    test_run_report_recognition_miss_demo()
    test_debug_preview_template_demo()
    test_debug_preview_color_demo()
    test_debug_preview_coordinate_target_demo()
    test_watcher_template_hit_demo()
    test_watcher_color_hit_demo()
    test_monitor_wait_event_demo()
    test_watcher_target_click_demo()
    test_watcher_report_preview_demo()
    test_watcher_stable_hits_demo()
    test_watcher_timeout_demo()
    test_watcher_target_click_advanced_demo()
    test_watcher_target_offset_demo()
    test_watcher_target_random_demo()
    test_watcher_target_fallback_demo()
    test_auto_data_link_recognition_target_demo()
    test_auto_data_link_action_target_click_demo()
    test_flow_sequence_data_fanout_demo()
    test_action_target_v1_resolver_bridge_contract()
    test_target_derived_input_bridge_contract()
    test_target_derived_complex_input_bridge_contract()
    test_output_backend_bound_window_coordinate_transform_contract()
    test_architecture_guard()
    test_debug_coverage()
    print("[OK] smoke_test passed")


def test_condition_group_expression_demo():
    _plan, result = _run_project(make_condition_group_expression_demo_project())
    assert result.visited == ["start", "set_count", "condition_group", "log_ready"]
    output = result.data_outputs["condition_group"]
    assert output["condition_result"]["schema_version"] == "condition_result_v1"
    assert output["matched_index"] == 2
    assert output["matched_name"] == "ready"


def test_condition_group_recognition_score_demo():
    _plan, result = _run_project(make_condition_group_recognition_score_demo_project(), expected_resources=1)
    assert result.visited == ["start", "match", "condition_group", "log_high"]
    output = result.data_outputs["condition_group"]
    assert output["matched_index"] == 1
    assert output["recognition_result"]["matched"] is True
    assert output["matched_score"] >= 0.9


def test_condition_group_template_cases_demo():
    _plan, result = _run_project(make_condition_group_template_cases_demo_project())
    assert result.visited == ["start", "condition_group", "log_case2"]
    output = result.data_outputs["condition_group"]
    assert output["matched_index"] == 2
    assert output["recognition_result"]["condition_group_case"] == "case_2"


def test_condition_group_target_click_demo():
    _plan, result = _run_project(make_condition_group_target_click_demo_project())
    assert result.visited == ["start", "point", "condition_group", "click", "log_done"]
    assert result.data_outputs["condition_group"]["matched_index"] == 1
    assert result.action_targets["condition_group"]["x"] == 512
    assert any("condition group target click done" in line for line in result.log_lines)


def test_condition_group_none_matched_demo():
    _plan, result = _run_project(make_condition_group_none_matched_demo_project())
    assert result.visited == ["start", "condition_group", "log_none"]
    output = result.data_outputs["condition_group"]
    assert output["condition_result"]["matched"] is False
    assert output["condition_result"]["route"] == "none_matched"



def test_condition_predicate_recognition_group_demo():
    _plan, result = _run_project(make_condition_predicate_recognition_group_demo_project(), expected_resources=1)
    assert result.visited == ["start", "match", "predicate", "condition_group", "click", "log_done"]
    assert result.data_outputs["predicate"]["result"] is True
    assert result.data_outputs["predicate"]["condition_result"]["schema_version"] == "condition_result_v1"
    assert result.data_outputs["predicate"]["action_target"]["schema_version"] == "action_target_v1"
    assert any("condition predicate recognition click done" in line for line in result.log_lines)


def test_condition_predicate_target_exists_demo():
    _plan, result = _run_project(make_condition_predicate_target_exists_demo_project())
    assert result.visited == ["start", "point", "predicate", "condition_group", "click", "log_done"]
    assert result.data_outputs["predicate"]["result"] is True
    assert result.data_outputs["predicate"]["condition_result"]["predicate_type"] == "action_target_exists"
    assert any("condition predicate target exists click done" in line for line in result.log_lines)


def test_condition_predicate_bool_logic_demo():
    _plan, result = _run_project(make_condition_predicate_bool_logic_demo_project(), expected_resources=2)
    assert result.visited == ["start", "match_a", "check_a", "match_b", "check_b", "bool_and", "condition_group", "log_ok"]
    assert result.data_outputs["check_a"]["result"] is True
    assert result.data_outputs["check_b"]["result"] is True
    assert result.data_outputs["bool_and"]["result"] is True
    assert any("condition predicate bool logic both ok" in line for line in result.log_lines)


def test_run_control_success_metadata():
    plan, result = _run_project(make_minimal_demo_project())
    assert result.run_id.startswith("run_")
    assert result.run_state == "completed"
    assert result.run_control["schema_version"] == "run_control_v0_1"
    assert result.run_control["state"] == "completed"
    assert result.run_control["tick_index"] >= len(result.visited)
    assert any(event["event"] == "started" for event in result.control_events)
    assert any(event["event"] == "finished" for event in result.control_events)


def test_run_control_global_timeout_interrupts_wait():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan, run_timeout_ms=1)
    assert result.ok is False
    assert result.run_state == "timeout"
    assert result.run_control["state"] == "timeout"
    assert any("[RUN_CONTROL]" in line for line in result.log_lines)
    assert any(event.outcome == "timeout" for event in result.trace)


def test_run_control_stop_requested_before_run():
    from automation_studio.runtime_plan import create_run_control

    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    control = create_run_control()
    control.request_stop("test stop before runner enters first node")
    result = run_minimal_runtime_plan(plan, run_control=control)
    assert result.ok is False
    assert result.run_state == "stopped"
    assert result.visited == []
    assert "run_control stopped" in result.error
    assert any(event["event"] == "stop_requested" for event in result.control_events)


def test_run_control_sleep_pump_keeps_ui_cooperative():
    from automation_studio.runtime_plan import create_run_control

    control = create_run_control(run_timeout_ms=0)
    calls = []
    control.sleep_pump = lambda: calls.append("pump")
    control.start()
    interrupt = control.sleep(0.12, node_id="wait", detail="ui_cooperative_sleep")
    assert interrupt == ""
    assert len(calls) >= 2
    assert control.state == "running"


def test_runtime_event_callback_receives_sleep_ticks():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    events = []
    result = run_minimal_runtime_plan(
        plan,
        run_timeout_ms=0,
        runtime_event_callback=lambda event: events.append(dict(event)),
    )
    assert result.ok is True
    assert result.run_state == "completed"
    assert any(event.get("event") == "sleep_tick" for event in events)



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    # V4.15.9.x condition tests are defined after the historical script block,
    # so keep this small bottom block to cover the new condition ecosystem when
    # the file is run directly with `py tests/smoke_test.py`.
    test_condition_group_expression_demo()
    test_condition_group_recognition_score_demo()
    test_condition_group_template_cases_demo()
    test_condition_group_target_click_demo()
    test_condition_group_none_matched_demo()
    test_condition_predicate_recognition_group_demo()
    test_condition_predicate_target_exists_demo()
    test_condition_predicate_bool_logic_demo()


def test_condition_group_active_eval_demo():
    plan, result = _run_project(make_condition_group_active_eval_demo_project(), expected_resources=2)
    assert result.visited == ["start", "condition_group", "log_case2"]
    assert "active condition case2" in result.log_lines
    group = result.data_outputs["condition_group"]
    assert group["matched_index"] == 2
    evaluated = group["evaluated_conditions"]
    assert evaluated[0]["matched"] is False
    assert evaluated[0]["source"] == "predicate_graph"
    assert evaluated[1]["matched"] is True
    bindings = group["case_bindings"]
    assert bindings[0]["connected"] is True
    assert bindings[0]["port"] == "case_1_bool"
    assert bindings[1]["connected"] is True
    surface = build_debug_surface_summary(result, project_path="condition_group_active_eval")
    assert surface["counts"]["condition_group"] == 1
    focus = surface["condition_group_focus"][0]
    assert focus["route"] == "case_2"
    assert focus["connected_case_bool_ports"] == ["case_1_bool", "case_2_bool"]
    report = build_run_report_payloads(result, project_path="condition_group_active_eval")["run_summary.json"]
    assert report["condition_group_count"] == 1
    assert report["last_condition_group_focus"]["matched_case"] == "case_2"
    assert any("[COND_EVAL] match_1 probe outcome=false" in line for line in result.log_lines)
    assert any("[COND_EVAL] match_2 probe outcome=true" in line for line in result.log_lines)


def test_condition_group_external_bool_unbound_case_does_not_fallback_to_true():
    """Regression for V4.15.9.5.

    Existing projects may still have Case 1 saved as expression=True from old
    defaults.  When another case is wired through case_N_bool, that unbound Case
    1 must be skipped instead of short-circuiting the external predicate chain.
    """
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, Position

    project = BlueprintV2Project(
        name="ConditionGroup external bool strict regression",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_2", "resource.template_image", "模板2：不存在", Position(0, 180), {"path": "assets/missing_case_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "条件2找图：不命中", Position(300, 180), {"mock_hit": False, "mock_score": 0.10, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2：识别转条件", Position(640, 180), {"min_score": 0.85}),
            BlueprintV2Node(
                "condition_group",
                "logic.condition_group",
                "条件组：Case1旧默认但未接线",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "case_1_enabled": True,
                    "case_1_name": "old_default_true",
                    "case_1_type": "expression",
                    "case_1_expression": "True",
                    "case_1_bool": True,
                    "case_2_enabled": True,
                    "case_2_name": "external_missing",
                    "case_2_type": "bool",
                    "case_2_bool": False,
                    "case_3_enabled": False,
                    "case_4_enabled": False,
                    "case_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_case1", "core.log", "日志：不应到达Case1", Position(1320, -160), {"message": "wrong case1"}),
            BlueprintV2Node("log_none", "core.log", "日志：无命中", Position(1320, 80), {"message": "external bool none"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_group", "exec", "start", "success", "condition_group", "exec_in"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_group", "data", "predicate_2", "result", "condition_group", "case_2_bool"),
            BlueprintV2Edge("e_group_case1", "exec", "condition_group", "case_1", "log_case1", "exec_in"),
            BlueprintV2Edge("e_group_none", "exec", "condition_group", "none_matched", "log_none", "exec_in"),
        ],
    )
    plan, result = _run_project(project, expected_resources=1)
    group_node = plan.node_map()["condition_group"]
    assert "case_2_bool" in group_node.input_bindings
    assert "case_1_bool" not in group_node.input_bindings
    assert result.visited == ["start", "condition_group", "log_none"]
    group = result.data_outputs["condition_group"]
    assert group["matched"] is False
    assert group["condition_result"]["route"] == "none_matched"
    first = group["evaluated_conditions"][0]
    assert first["source"] == "unbound_external_bool"
    assert first["error"] == "CASE_BOOL_UNBOUND_STRICT"
    assert group["case_bindings"][0]["connected"] is False
    assert group["case_bindings"][1]["connected"] is True
    surface = build_debug_surface_summary(result, project_path="condition_group_unbound_regression")
    focus = surface["condition_group_focus"][0]
    assert focus["unbound_skipped_count"] == 1
    assert focus["connected_case_bool_ports"] == ["case_2_bool"]
    assert any("skipped params fallback" in line for line in result.log_lines)


def test_run_control_success_metadata():
    plan, result = _run_project(make_minimal_demo_project())
    assert result.run_id.startswith("run_")
    assert result.run_state == "completed"
    assert result.run_control["schema_version"] == "run_control_v0_1"
    assert result.run_control["state"] == "completed"
    assert result.run_control["tick_index"] >= len(result.visited)
    assert any(event["event"] == "started" for event in result.control_events)
    assert any(event["event"] == "finished" for event in result.control_events)


def test_run_control_global_timeout_interrupts_wait():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan, run_timeout_ms=1)
    assert result.ok is False
    assert result.run_state == "timeout"
    assert result.run_control["state"] == "timeout"
    assert any("[RUN_CONTROL]" in line for line in result.log_lines)
    assert any(event.outcome == "timeout" for event in result.trace)


def test_run_control_stop_requested_before_run():
    from automation_studio.runtime_plan import create_run_control

    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    control = create_run_control()
    control.request_stop("test stop before runner enters first node")
    result = run_minimal_runtime_plan(plan, run_control=control)
    assert result.ok is False
    assert result.run_state == "stopped"
    assert result.visited == []
    assert "run_control stopped" in result.error
    assert any(event["event"] == "stop_requested" for event in result.control_events)


def test_run_control_sleep_pump_keeps_ui_cooperative():
    from automation_studio.runtime_plan import create_run_control

    control = create_run_control(run_timeout_ms=0)
    calls = []
    control.sleep_pump = lambda: calls.append("pump")
    control.start()
    interrupt = control.sleep(0.12, node_id="wait", detail="ui_cooperative_sleep")
    assert interrupt == ""
    assert len(calls) >= 2
    assert control.state == "running"


def test_runtime_event_callback_receives_sleep_ticks():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    events = []
    result = run_minimal_runtime_plan(
        plan,
        run_timeout_ms=0,
        runtime_event_callback=lambda event: events.append(dict(event)),
    )
    assert result.ok is True
    assert result.run_state == "completed"
    assert any(event.get("event") == "sleep_tick" for event in events)



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    # Keep late-defined V4.15.9.4+ regression tests covered for direct script runs.
    test_condition_group_active_eval_demo()
    test_condition_group_external_bool_unbound_case_does_not_fallback_to_true()


def test_wait_any_active_eval_demo():
    plan, result = _run_project(make_wait_any_active_eval_demo_project(), expected_resources=2)
    assert result.visited == ["start", "wait_any", "log_success"]
    assert "wait_any success condition2" in result.log_lines
    wait = result.data_outputs["wait_any"]
    assert wait["matched"] is True
    assert wait["matched_index"] == 2
    assert wait["condition_result"]["route"] == "success"
    assert wait["condition_result"]["matched_condition"] == "condition_2"
    evaluated = wait["evaluated_conditions"]
    assert evaluated[0]["matched"] is False
    assert evaluated[0]["source"] == "predicate_graph"
    assert evaluated[1]["matched"] is True
    assert wait["condition_bindings"][0]["connected"] is True
    assert wait["condition_bindings"][1]["connected"] is True
    assert any("[WAIT_ANY] wait_any" in line and "matched=condition_2" in line for line in result.log_lines)
    surface = build_debug_surface_summary(result, project_path="wait_any_active_eval")
    assert surface["counts"].get("wait_any") == 1
    assert surface["last_wait_any_focus"]["matched_condition"] == "condition_2"
    report = build_run_report_payloads(result, project_path="wait_any_active_eval")["run_summary.json"]
    assert report["wait_any_count"] == 1
    assert report["last_wait_any_focus"]["route"] == "success"


def test_wait_any_timeout_demo():
    _plan, result = _run_project(make_wait_any_timeout_demo_project(), expected_resources=2)
    assert result.visited == ["start", "wait_any", "log_timeout"]
    assert "wait_any timeout all missed" in result.log_lines
    wait = result.data_outputs["wait_any"]
    assert wait["matched"] is False
    assert wait["timed_out"] is True
    assert wait["condition_result"]["route"] == "timeout"
    assert wait["condition_result"]["attempts"] == 1
    assert all(item["matched"] is False for item in wait["evaluated_conditions"][:2])
    surface = build_debug_surface_summary(result, project_path="wait_any_timeout")
    assert surface["counts"].get("wait_any") == 1
    assert surface["last_wait_any_focus"]["route"] == "timeout"


def test_wait_any_external_bool_unbound_condition_does_not_fallback_to_true():
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, Position

    project = BlueprintV2Project(
        name="WaitAny external bool strict regression",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_2", "resource.template_image", "模板2：不存在", Position(0, 180), {"path": "assets/wait_any_missing_case_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "条件2找图：不命中", Position(300, 180), {"mock_hit": False, "mock_score": 0.10, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2：识别转条件", Position(640, 180), {"min_score": 0.85}),
            BlueprintV2Node(
                "wait_any",
                "logic.wait_any",
                "等待任意：条件1旧默认但未接线",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "timeout_ms": 0,
                    "interval_ms": 0,
                    "condition_1_enabled": True,
                    "condition_1_name": "old_default_true",
                    "condition_1_type": "expression",
                    "condition_1_expression": "True",
                    "condition_1_bool": True,
                    "condition_2_enabled": True,
                    "condition_2_name": "external_missing",
                    "condition_2_type": "bool",
                    "condition_2_bool": False,
                    "condition_3_enabled": False,
                    "condition_4_enabled": False,
                    "condition_5_enabled": False,
                },
            ),
            BlueprintV2Node("log_success", "core.log", "日志：不应成功", Position(1320, -160), {"message": "wrong wait any success"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1320, 80), {"message": "wait any strict timeout"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_any", "exec_in"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_wait", "data", "predicate_2", "result", "wait_any", "condition_2_bool"),
            BlueprintV2Edge("e_wait_success", "exec", "wait_any", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "wait_any", "timeout", "log_timeout", "exec_in"),
        ],
    )
    plan, result = _run_project(project, expected_resources=1)
    wait_node = plan.node_map()["wait_any"]
    assert "condition_2_bool" in wait_node.input_bindings
    assert "condition_1_bool" not in wait_node.input_bindings
    assert result.visited == ["start", "wait_any", "log_timeout"]
    wait = result.data_outputs["wait_any"]
    first = wait["evaluated_conditions"][0]
    assert first["source"] == "unbound_external_bool"
    assert first["error"] == "WAIT_ANY_BOOL_UNBOUND_STRICT"
    assert wait["condition_result"]["route"] == "timeout"
    assert any("skipped params fallback" in line for line in result.log_lines)


def test_wait_any_connected_conditions_are_active_without_enable_checkbox():
    """Connected condition_N_bool ports must be treated as explicit user intent.

    The Qt node defaults keep condition_N_enabled unchecked to avoid unsafe params
    fallback.  A data wire into condition_N_bool should still activate that
    condition, otherwise a freshly wired WaitAny node silently routes to timeout.
    """
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, Position

    project = BlueprintV2Project(
        name="WaitAny connected predicates active by binding",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_1", "resource.template_image", "模板1", Position(0, -220), {"path": "assets/wait_any_auto_active_missing_1.png"}),
            BlueprintV2Node("match_1", "vision.template_match", "条件1：不命中", Position(300, -220), {"mock_hit": False, "mock_score": 0.10, "threshold": 0.85}),
            BlueprintV2Node("predicate_1", "condition.from_recognition", "条件1转布尔", Position(640, -220), {"min_score": 0.85}),
            BlueprintV2Node("template_2", "resource.template_image", "模板2", Position(0, 180), {"path": "assets/wait_any_auto_active_hit_2.png"}),
            BlueprintV2Node("match_2", "vision.template_match", "条件2：命中", Position(300, 180), {"mock_hit": True, "mock_score": 0.96, "threshold": 0.85}),
            BlueprintV2Node("predicate_2", "condition.from_recognition", "条件2转布尔", Position(640, 180), {"min_score": 0.85}),
            BlueprintV2Node(
                "wait_any",
                "logic.wait_any",
                "等待任意：只接线不勾启用",
                Position(980, 0),
                {
                    "evaluation_mode": "order",
                    "timeout_ms": 0,
                    "interval_ms": 0,
                    # Deliberately keep condition_1_enabled / condition_2_enabled unset/False.
                    # The data wires below must activate both predicates.
                    "condition_1_name": "auto_active_missing",
                    "condition_2_name": "auto_active_hit",
                },
            ),
            BlueprintV2Node("log_success", "core.log", "日志：成功", Position(1320, -80), {"message": "wait any auto active success"}),
            BlueprintV2Node("log_timeout", "core.log", "日志：超时", Position(1320, 160), {"message": "wrong wait any timeout"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait_any", "exec_in"),
            BlueprintV2Edge("e_template_1_match", "resource", "template_1", "template", "match_1", "template"),
            BlueprintV2Edge("e_match_1_predicate", "data", "match_1", "result", "predicate_1", "recognition"),
            BlueprintV2Edge("e_predicate_1_wait", "data", "predicate_1", "result", "wait_any", "condition_1_bool"),
            BlueprintV2Edge("e_template_2_match", "resource", "template_2", "template", "match_2", "template"),
            BlueprintV2Edge("e_match_2_predicate", "data", "match_2", "result", "predicate_2", "recognition"),
            BlueprintV2Edge("e_predicate_2_wait", "data", "predicate_2", "result", "wait_any", "condition_2_bool"),
            BlueprintV2Edge("e_wait_success", "exec", "wait_any", "success", "log_success", "exec_in"),
            BlueprintV2Edge("e_wait_timeout", "exec", "wait_any", "timeout", "log_timeout", "exec_in"),
        ],
    )
    plan, result = _run_project(project, expected_resources=2)
    wait_node = plan.node_map()["wait_any"]
    assert "condition_1_bool" in wait_node.input_bindings
    assert "condition_2_bool" in wait_node.input_bindings
    assert result.visited == ["start", "wait_any", "log_success"]
    wait = result.data_outputs["wait_any"]
    assert wait["matched"] is True
    assert wait["matched_index"] == 2
    assert wait["condition_result"]["route"] == "success"
    assert wait["evaluated_conditions"][0]["active_by_binding"] is True
    assert wait["evaluated_conditions"][1]["active_by_binding"] is True
    assert wait["condition_bindings"][0]["active_by_binding"] is True
    assert wait["condition_bindings"][1]["active_by_binding"] is True
    assert any("[WAIT_ANY_EVAL] wait_any" in line for line in result.log_lines)


def test_run_control_success_metadata():
    plan, result = _run_project(make_minimal_demo_project())
    assert result.run_id.startswith("run_")
    assert result.run_state == "completed"
    assert result.run_control["schema_version"] == "run_control_v0_1"
    assert result.run_control["state"] == "completed"
    assert result.run_control["tick_index"] >= len(result.visited)
    assert any(event["event"] == "started" for event in result.control_events)
    assert any(event["event"] == "finished" for event in result.control_events)


def test_run_control_global_timeout_interrupts_wait():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan, run_timeout_ms=1)
    assert result.ok is False
    assert result.run_state == "timeout"
    assert result.run_control["state"] == "timeout"
    assert any("[RUN_CONTROL]" in line for line in result.log_lines)
    assert any(event.outcome == "timeout" for event in result.trace)


def test_run_control_stop_requested_before_run():
    from automation_studio.runtime_plan import create_run_control

    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    control = create_run_control()
    control.request_stop("test stop before runner enters first node")
    result = run_minimal_runtime_plan(plan, run_control=control)
    assert result.ok is False
    assert result.run_state == "stopped"
    assert result.visited == []
    assert "run_control stopped" in result.error
    assert any(event["event"] == "stop_requested" for event in result.control_events)


def test_run_control_sleep_pump_keeps_ui_cooperative():
    from automation_studio.runtime_plan import create_run_control

    control = create_run_control(run_timeout_ms=0)
    calls = []
    control.sleep_pump = lambda: calls.append("pump")
    control.start()
    interrupt = control.sleep(0.12, node_id="wait", detail="ui_cooperative_sleep")
    assert interrupt == ""
    assert len(calls) >= 2
    assert control.state == "running"


def test_runtime_event_callback_receives_sleep_ticks():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    events = []
    result = run_minimal_runtime_plan(
        plan,
        run_timeout_ms=0,
        runtime_event_callback=lambda event: events.append(dict(event)),
    )
    assert result.ok is True
    assert result.run_state == "completed"
    assert any(event.get("event") == "sleep_tick" for event in events)



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    # Keep late-defined V4.15.10+ WaitAny regression tests covered for direct script runs.
    test_wait_any_active_eval_demo()
    test_wait_any_timeout_demo()
    test_wait_any_external_bool_unbound_condition_does_not_fallback_to_true()
    test_wait_any_connected_conditions_are_active_without_enable_checkbox()
    test_run_control_success_metadata()
    test_run_control_global_timeout_interrupts_wait()
    test_run_summary_marks_controlled_timeout()
    test_run_control_stop_requested_before_run()
    test_run_control_sleep_pump_keeps_ui_cooperative()
    test_runtime_event_callback_receives_sleep_ticks()


def test_event_bus_detection_events_from_recognition_results():
    _plan, result = _run_project(make_template_match_binding_demo_project(), expected_resources=2)
    assert result.event_bus["schema_version"] == "event_bus_v1"
    assert result.event_bus["run_id"] == result.run_id
    assert result.event_bus["event_count"] == len(result.recognition_results)
    assert len(result.detection_events) == len(result.recognition_results)
    event = result.detection_events[0]
    assert event["schema_version"] == "detection_event_v1"
    assert event["event_id"].startswith("evt_")
    assert event["run_id"] == result.run_id
    assert event["frame_id"]
    assert event["timestamp"]
    assert event["source_node"] == "template_match"
    assert event["source_port"] == "result"
    assert event["source_type"] == "recognition"
    assert event["scope"] == "inline"
    assert event["matched"] is True
    assert event["score"] == 0.97
    assert event["point"] == {"x": 640, "y": 360}
    assert event["payload"]["result_type"] == "template_match"


def test_event_bus_debug_surface_and_run_report_focus():
    _plan, result = _run_project(make_color_match_binding_demo_project(), expected_resources=1)
    surface = build_debug_surface_summary(result, project_path="event_bus_color_match")
    assert surface["counts"]["event_bus"] == 1
    assert surface["counts"]["detection_event"] == len(result.detection_events)
    focus = surface["last_event_bus_focus"]
    assert focus["schema_version"] == "event_bus_focus_v1"
    assert focus["event_count"] == len(result.detection_events)
    assert focus["matched_event_count"] >= 1
    report = build_run_report_payloads(result, project_path="event_bus_color_match")["run_summary.json"]
    assert report["detection_event_count"] == len(result.detection_events)
    assert report["event_bus"]["schema_version"] == "event_bus_v1"


def test_event_bus_ttl_and_max_age_contract():
    from automation_studio.runtime_plan import EventBus

    bus = EventBus(run_id="run_test", default_ttl_ms=1, default_max_age_ms=2)
    event = bus.publish_detection({
        "source_node": "match",
        "result_type": "template_match",
        "matched": True,
        "score": 0.9,
        "center": {"x": 1, "y": 2},
    })
    fresh = event.to_dict(now_monotonic=event.timestamp_monotonic)
    stale = event.to_dict(now_monotonic=event.timestamp_monotonic + 0.01)
    assert fresh["expired"] is False
    assert stale["expired"] is True
    assert fresh["ttl_ms"] == 1
    assert fresh["max_age_ms"] == 2
    assert fresh["frame_id"]



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_event_bus_detection_events_from_recognition_results()
    test_event_bus_debug_surface_and_run_report_focus()
    test_event_bus_ttl_and_max_age_contract()


def test_event_bus_query_and_latest_event_contract():
    from automation_studio.runtime_plan import EventBus

    bus = EventBus(run_id="run_query", default_ttl_ms=0, default_max_age_ms=0)
    bus.publish_detection({
        "source_node": "match_a",
        "result_type": "template_match",
        "matched": False,
        "score": 0.1,
        "center": {"x": 1, "y": 2},
        "coordinate_space": "screen",
        "scope": "inline",
    })
    event_b = bus.publish_detection({
        "source_node": "match_b",
        "result_type": "template_match",
        "matched": True,
        "score": 0.91,
        "center": {"x": 3, "y": 4},
        "coordinate_space": "window_client",
        "scope": "battle",
    })
    bus.publish_detection({
        "source_node": "match_c",
        "result_type": "template_match",
        "matched": True,
        "score": 0.3,
        "center": {"x": 5, "y": 6},
        "coordinate_space": "screen",
        "scope": "inline",
    })

    matches = bus.query_events(matched=True, scope="battle", coordinate_space="window_client", min_score=0.9)
    assert [event.event_id for event in matches] == [event_b.event_id]
    latest = bus.latest_event(matched=True, source_node="match_c")
    assert latest is not None
    assert latest.source_node == "match_c"
    assert latest.point == {"x": 5, "y": 6}


def test_event_bus_consumer_guard_rejects_expired_unmatched_and_missing_point():
    from automation_studio.runtime_plan import EventBus

    bus = EventBus(run_id="run_guard", default_ttl_ms=50, default_max_age_ms=0)
    good = bus.publish_detection({
        "source_node": "match_good",
        "result_type": "template_match",
        "matched": True,
        "score": 0.95,
        "center": {"x": 10, "y": 20},
    })
    miss = bus.publish_detection({
        "source_node": "match_miss",
        "result_type": "template_match",
        "matched": False,
        "score": 0.2,
        "center": {"x": 30, "y": 40},
    })
    missing_point = bus.publish_detection({
        "source_node": "match_no_point",
        "result_type": "template_match",
        "matched": True,
        "score": 0.9,
    })
    stale = bus.publish_detection({
        "source_node": "match_stale",
        "result_type": "template_match",
        "matched": True,
        "score": 0.99,
        "center": {"x": 50, "y": 60},
        "timestamp_monotonic": good.timestamp_monotonic - 1.0,
        "ttl_ms": 1,
    })

    guard = bus.consumer_guard(now_monotonic=good.timestamp_monotonic + 0.01)
    assert guard["schema_version"] == "event_consumer_guard_v0_1"
    assert guard["candidate_count"] == 1
    assert guard["latest_candidate_event_id"] == good.event_id
    reasons = {item["event_id"]: set(item["reasons"]) for item in guard["rejections"]}
    assert "not_matched" in reasons[miss.event_id]
    assert "missing_point" in reasons[missing_point.event_id]
    assert "expired" in reasons[stale.event_id]


def test_event_bus_snapshot_includes_query_guard_focus():
    _plan, result = _run_project(make_template_match_binding_demo_project(), expected_resources=2)
    snapshot = result.event_bus
    assert snapshot["schema_version"] == "event_bus_v1"
    assert snapshot["matched_event_count"] >= 1
    assert snapshot["latest_event"]["event_id"]
    assert snapshot["latest_active_event"]["event_id"]
    assert snapshot["consumer_guard"]["schema_version"] == "event_consumer_guard_v0_1"
    assert snapshot["consumer_guard"]["candidate_count"] >= 1

    surface = build_debug_surface_summary(result, project_path="event_bus_guard")
    focus = surface["last_event_bus_focus"]
    assert focus["consumer_guard"]["schema_version"] == "event_consumer_guard_v0_1"
    assert focus["consumer_candidate_count"] >= 1



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_event_bus_query_and_latest_event_contract()
    test_event_bus_consumer_guard_rejects_expired_unmatched_and_missing_point()
    test_event_bus_snapshot_includes_query_guard_focus()


def _make_event_bus_target_click_demo_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="V4.16.2 EventBus Target Click Demo",
        entry_node="start",
        settings={"description": "TemplateMatch -> EventBus -> target.from_event_bus -> click_target demo."},
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node("template_button", "resource.template_image", "模板", Position(0, 180), {"path": "assets/template_button.png"}),
            BlueprintV2Node("template_match", "vision.template_match", "识别按钮", Position(300, 0), {"threshold": 0.85, "mock_hit": True, "mock_score": 0.97, "mock_x": 640, "mock_y": 360, "mock_width": 120, "mock_height": 40}),
            BlueprintV2Node("target_from_event", "target.from_event_bus", "事件转目标", Position(640, 0), {"source_node": "template_match", "source_type": "recognition", "max_age_ms": 1000, "coordinate_space": "source", "offset_x": 5, "offset_y": -3}),
            BlueprintV2Node("click_target", "input.click_target", "点击目标", Position(980, 0), {"button": "left"}),
            BlueprintV2Node("log_done", "core.log", "完成", Position(1280, 0), {"message": "event bus target click demo done"}),
            BlueprintV2Node("log_fail", "core.log", "失败", Position(640, 180), {"message": "event bus target click demo failed"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_probe", "exec", "start", "success", "template_match", "exec_in"),
            BlueprintV2Edge("e_template_probe", "resource", "template_button", "template", "template_match", "template"),
            BlueprintV2Edge("e_probe_target", "exec", "template_match", "success", "target_from_event", "exec_in"),
            BlueprintV2Edge("e_probe_fail", "exec", "template_match", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_click", "exec", "target_from_event", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e_target_fail", "exec", "target_from_event", "failure", "log_fail", "exec_in"),
            BlueprintV2Edge("e_target_data_click", "data", "target_from_event", "target", "click_target", "target"),
            BlueprintV2Edge("e_click_done", "exec", "click_target", "success", "log_done", "exec_in"),
        ],
    )


def _make_event_bus_target_reject_demo_project() -> BlueprintV2Project:
    project = _make_event_bus_target_click_demo_project()
    project.name = "V4.16.2 EventBus Target Reject Demo"
    for node in project.nodes:
        if node.id == "target_from_event":
            node.params["source_node"] = "does_not_exist"
        if node.id == "log_fail":
            node.params["message"] = "event bus target rejected"
    return project


def test_event_bus_target_consumer_creates_action_target_opt_in():
    _plan, result = _run_project(_make_event_bus_target_click_demo_project(), expected_resources=1)
    assert result.visited == ["start", "template_match", "target_from_event", "click_target", "log_done"]
    target = result.data_outputs["target_from_event"]["target"]
    assert target["schema_version"] == "action_target_v1"
    assert target["source_kind"] == "event_bus_latest"
    assert target["x"] == 645
    assert target["y"] == 357
    metadata = target["metadata"]
    assert metadata["consumed_event_id"].startswith("evt_")
    assert metadata["consumed_event_frame_id"]
    assert metadata["consumed_event_source_node"] == "template_match"
    assert metadata["event_consumer_guard"]["candidate_count"] == 1
    assert result.data_outputs["target_from_event"]["consumed_event_id"] == metadata["consumed_event_id"]
    assert result.input_results["click_target"]["metadata"]["action_target"]["metadata"]["consumed_event_id"] == metadata["consumed_event_id"]
    assert any("[TARGET] target_from_event from_event_bus" in line for line in result.log_lines)


def test_event_bus_target_consumer_rejects_filtered_event_safely():
    registry = default_registry()
    project = _make_event_bus_target_reject_demo_project()
    validation = validate_blueprint_v2(project, registry)
    assert validation.ok, validation.errors
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    result = run_minimal_runtime_plan(plan)
    assert result.ok, result.error
    assert result.visited == ["start", "template_match", "target_from_event", "log_fail"]
    output = result.data_outputs["target_from_event"]
    assert output["result"] is None
    assert output["event_consumer_guard"]["candidate_count"] == 0
    assert output["event_consumer_guard"]["rejected_count"] >= 1
    reasons = {reason for item in output["event_consumer_guard"].get("rejections", []) for reason in item.get("reasons", [])}
    assert "source_node_mismatch" in reasons



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_event_bus_target_consumer_creates_action_target_opt_in()
    test_event_bus_target_consumer_rejects_filtered_event_safely()


def test_state_machine_scope_demo():
    plan, result = _run_project(make_state_machine_scope_demo_project())
    assert result.visited == ["start", "enter_menu", "to_battle", "assert_battle", "scope_status", "battle_match", "log_done"]
    assert result.state_machine["current_state"] == "battle"
    assert result.monitor_scope["active_scope"] == "battle"
    assert result.state_machine["transition_count"] >= 2
    assert result.detection_events[-1]["scope"] == "battle"
    assert "state machine scope demo done" in result.log_lines
    surface = build_debug_surface_summary(result, project_path="state_machine_scope")
    assert surface["last_state_machine_focus"]["current_state"] == "battle"
    assert surface["last_monitor_scope_focus_v1"]["active_scope"] == "battle"
    assert surface["last_state_assert_focus"]["matched"] is True
    report = build_run_report_payloads(result, project_path="state_machine_scope")["run_summary.json"]
    assert report["current_state"] == "battle"
    assert report["active_scope"] == "battle"
    assert report["state_assert_count"] >= 1
    assert "battle" in report["state_transition_path"]


def test_state_machine_assert_failure_demo():
    plan, result = _run_project(make_state_machine_assert_failure_demo_project())
    assert result.visited == ["start", "enter_menu", "assert_battle", "log_fail"]
    assert result.state_machine["current_state"] == "menu"
    assert result.data_outputs["assert_battle"]["result"] is False
    assert result.data_outputs["assert_battle"]["state_assert"]["matched"] is False
    assert "state assert failure routed" in result.log_lines
    surface = build_debug_surface_summary(result, project_path="state_machine_assert_failure")
    assert surface["last_state_assert_focus"]["matched"] is False
    report_payloads = build_run_report_payloads(result, project_path="state_machine_assert_failure")
    assert report_payloads["run_summary.json"]["last_state_assert_focus"]["outcome"] == "failure"
    assert "State assert:" in report_payloads["failure_report.txt"]



def test_state_machine_scope_gated_event_bus_demo():
    plan, result = _run_project(make_state_machine_scope_event_bus_demo_project())
    assert result.ok, result.error
    assert result.visited == [
        "start",
        "enter_menu",
        "menu_match",
        "to_battle",
        "assert_battle",
        "target_should_reject_menu",
        "log_reject_ok",
        "battle_match",
        "target_battle",
        "click_target",
        "log_done",
    ]
    assert result.state_machine["current_state"] == "battle"
    assert result.monitor_scope["active_scope"] == "battle"
    scopes = [event.get("scope") for event in result.detection_events]
    assert scopes[:2] == ["menu", "battle"]
    rejected = result.data_outputs["target_should_reject_menu"]
    assert rejected["matched"] is False
    assert rejected["scope_policy"] == "active_scope"
    assert rejected["active_scope"] == "battle"
    reasons = {reason for item in rejected["event_consumer_guard"].get("rejections", []) for reason in item.get("reasons", [])}
    assert "scope_mismatch" in reasons

    accepted = result.data_outputs["target_battle"]
    assert accepted["matched"] is True
    assert accepted["scope_policy"] == "active_scope"
    assert accepted["accepted_scopes"] == ["battle"]
    assert accepted["consumed_event"]["scope"] == "battle"
    assert accepted["consumed_event_source_node"] == "battle_match"
    metadata = accepted["target"]["metadata"]
    assert metadata["scope_policy"] == "active_scope"
    assert metadata["active_scope"] == "battle"
    assert metadata["consumed_event_scope"] == "battle"


def test_state_machine_scope_gated_watcher_monitor_demo():
    plan, result = _run_project(make_state_machine_scope_watcher_monitor_demo_project())
    assert result.ok, result.error
    assert result.visited == [
        "start",
        "enter_menu",
        "to_battle",
        "assert_battle",
        "menu_watcher",
        "log_menu_scope_rejected",
        "global_watcher",
        "battle_watcher",
        "battle_monitor",
        "target_from_watcher",
        "click_target",
        "log_done",
    ]
    assert result.state_machine["current_state"] == "battle"
    assert result.monitor_scope["active_scope"] == "battle"

    menu = result.data_outputs["menu_watcher"]
    assert menu["matched"] is False
    assert menu["watcher_outcome"] == "scope_mismatch"
    assert menu["scope"] == "menu"
    assert menu["active_scope"] == "battle"
    assert menu["scope_policy"] == "active_scope_or_global"
    assert menu["scope_gate_accepted"] is False
    assert menu["scope_gate_rejection_reason"] == "scope_mismatch"

    global_watcher = result.data_outputs["global_watcher"]
    assert global_watcher["matched"] is True
    assert global_watcher["scope"] == "global"
    assert global_watcher["scope_gate_accepted"] is True

    battle = result.data_outputs["battle_watcher"]
    assert battle["matched"] is True
    assert battle["scope"] == "battle"
    assert battle["active_scope"] == "battle"
    assert battle["scope_gate_accepted"] is True

    monitor = result.data_outputs["battle_monitor"]
    assert monitor["event_found"] is True
    assert monitor["incoming_scope"] == "battle"
    assert monitor["active_scope"] == "battle"
    assert monitor["scope_policy"] == "active_scope_or_global"
    assert monitor["scope_gate_accepted"] is True
    assert monitor["scope_gate_rejection_reason"] == ""

    target = result.data_outputs["target_from_watcher"]
    assert target["event_found"] is True
    assert target["target"]["x"] == 500
    assert target["target"]["y"] == 300
    assert result.input_results["click_target"]["dry_run"] is True
    assert "menu watcher rejected by scope_mismatch" in result.log_lines
    assert "scope gated watcher monitor demo done" in result.log_lines

    surface = build_debug_surface_summary(result, project_path="state_machine_scope_watcher_monitor")
    assert surface["last_monitor_scope_focus_v1"]["active_scope"] == "battle"
    report_payloads = build_watcher_monitor_payloads(result, project_path="state_machine_scope_watcher_monitor")
    summary = report_payloads["watcher_monitor_summary.json"]
    assert summary["watcher_count"] >= 3
    assert summary["monitor_count"] >= 1
    text = report_payloads["watcher_monitor_summary.txt"]
    assert "scope_mismatch" in text
    assert "active_scope=battle" in text



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_state_machine_scope_demo()
    test_state_machine_assert_failure_demo()
    test_state_machine_scope_gated_event_bus_demo()
    test_state_machine_scope_gated_watcher_monitor_demo()


def test_resource_audit_and_project_bundle_roundtrip():
    import tempfile
    from pathlib import Path
    from automation_studio.blueprint_v2 import save_blueprint_v2, load_blueprint_v2
    from automation_studio.resource_manager import (
        audit_project_resources,
        export_project_bundle,
        check_project_bundle,
        import_project_bundle,
    )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        assets = root / "assets"
        assets.mkdir()
        template_path = assets / "button.png"
        template_path.write_bytes(b"fake-template")
        project = BlueprintV2Project(
            name="bundle roundtrip demo",
            entry_node="start",
            nodes=[
                BlueprintV2Node("start", "core.start", "Start"),
                BlueprintV2Node("template", "resource.template_image", "Template", params={"path": "assets/button.png", "mock_hit": True, "mock_x": 42, "mock_y": 24}),
                BlueprintV2Node("match", "vision.template_match", "Match", params={"mock_hit": True, "mock_x": 42, "mock_y": 24}),
                BlueprintV2Node("log", "core.log", "Log", params={"message": "bundle roundtrip done"}),
            ],
            edges=[
                BlueprintV2Edge("e1", "exec", "start", "success", "match", "exec_in"),
                BlueprintV2Edge("e2", "resource", "template", "template", "match", "template"),
                BlueprintV2Edge("e3", "exec", "match", "success", "log", "exec_in"),
            ],
        )
        project_path = root / "project.blueprint_v2.json"
        save_blueprint_v2(project, project_path)

        audit = audit_project_resources(project_path, strict_missing=True)
        assert audit.ok, [i.format() for i in audit.issues]
        assert audit.path_reference_count == 1

        bundle_dir = root / "bundle"
        manifest, bundle_audit = export_project_bundle(project_path, bundle_dir, strict_missing=True)
        assert bundle_audit.ok, [i.format() for i in bundle_audit.issues]
        assert manifest["schema_version"] == "project_bundle_manifest_v1"
        assert len(manifest["files"]) == 1
        assert (bundle_dir / "project.blueprint_v2.json").exists()
        assert (bundle_dir / manifest["files"][0]["bundle_path"]).exists()

        checked_manifest, issues = check_project_bundle(bundle_dir, strict_missing=True)
        assert not issues, [i.format() for i in issues]
        assert checked_manifest["project_file"] == "project.blueprint_v2.json"

        imported_dir = root / "imported"
        imported_manifest, import_issues = import_project_bundle(bundle_dir, imported_dir)
        assert not import_issues, [i.format() for i in import_issues]
        assert imported_manifest["schema_version"] == "project_bundle_manifest_v1"
        imported_project = imported_dir / "project.blueprint_v2.json"
        registry = default_registry()
        imported = load_blueprint_v2(imported_project)
        validation = validate_blueprint_v2(imported, registry)
        assert validation.ok, validation.errors
        plan = compile_blueprint_v2_to_runtime_plan(imported, registry)
        result = run_minimal_runtime_plan(plan)
        assert result.ok, result.error
        assert "bundle roundtrip done" in result.log_lines



def test_runtime_service_requirement_worker_eligible_minimal():
    registry = default_registry()
    project = make_minimal_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["schema_version"] == "runtime_service_requirement_audit_v0_1"
    assert audit["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert audit["worker_eligible"] is True
    assert audit["blocking_node_count"] == 0
    assert check_runtime_service_requirement_audit(audit).ok
    assert "Worker eligible: True" in render_runtime_service_requirements_text(audit)


def test_runtime_service_requirement_blocks_template_match():
    registry = default_registry()
    project = make_template_match_binding_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="test")
    assert audit["worker_eligible"] is False
    assert "requires_ui_vision_probe:template_match" in audit["unsafe_reasons"]
    assert "ui_vision_probe" in audit["required_services"]
    assert "qt_capture_service" in audit["required_services"]
    assert "qpixmap_preview" in audit["required_services"]
    assert audit["blocking_nodes"] == ["template_match"]
    assert check_runtime_service_requirement_audit(audit).ok


def test_runtime_service_requirement_surfaces_in_reports():
    result = RuntimeRunResult(
        ok=True,
        visited=["start", "template_match", "log"],
        trace=[RuntimeTraceEvent("start", "noop", "success"), RuntimeTraceEvent("template_match", "template_match", "success"), RuntimeTraceEvent("log", "log", "success")],
        mode="runtime_dry_run",
        run_id="run_worker_boundary",
        run_state="completed",
        run_control={"run_id": "run_worker_boundary", "state": "completed"},
    )
    audit = analyze_runtime_service_requirements(
        compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry()),
        input_backend="dry_run",
        main_run=True,
        source_run_path="test",
    )
    result.metadata = {
        "runtime_service_requirement_audit": audit,
        "worker_eligibility_analysis": audit,
        "capture_vision_worker_boundary_contract": "capture_vision_worker_boundary_contract_v0_1",
    }
    summary = build_run_summary(result, project_path="worker_boundary_demo")
    assert summary["worker_boundary_contract"] == "capture_vision_worker_boundary_contract_v0_1"
    assert summary["worker_eligible"] is False
    assert "template_match" in summary["worker_blocking_nodes"]
    assert "Worker Eligibility:" in render_run_summary_text(summary)
    surface = build_debug_surface_summary(result, project_path="worker_boundary_demo")
    assert surface["worker_eligibility_focus"]
    assert surface["last_worker_eligibility_focus"]["worker_eligible"] is False
    assert "Worker Eligibility focus" in render_debug_surface_summary_text(surface)

if __name__ == "__main__":
    test_resource_audit_and_project_bundle_roundtrip()
