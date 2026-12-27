from __future__ import annotations

import ast
import json
from pathlib import Path

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.external_bounded_input import InputExecutionPolicy

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "examples" / "product_window_target_binding_wb7_observation.blueprint_v2.json"
INPUT = ROOT / "examples" / "product_window_target_binding_wb7_input_guard.blueprint_v2.json"
TOOL = ROOT / "tools" / "product_window_target_binding_wb7_real_product_validation.py"
BAT = ROOT / "scripts" / "run_product_window_target_binding_wb7_real_product_validation_keep_open.bat"


def test_wb7_observation_is_ordinary_saved_blueprint_using_product_target_role_only() -> None:
    raw = json.loads(OBS.read_text(encoding="utf-8"))
    assert raw["schema"] == "blueprint_v2"
    assert raw["entry_node"] == "start"
    assert raw["settings"]["real_input"] is False
    assert raw["settings"]["dry_run"] is True
    assert not any(item.get("resource_type") == "window_binding" for item in raw["resources"])
    capture = next(item for item in raw["resources"] if item["resource_type"] == "capture_source")
    assert capture["value"]["source_kind"] == "window_client"
    assert capture["value"]["coordinate_space"] == "window_client"
    assert capture["value"]["target_role"] == "primary"
    assert capture["value"].get("window_binding_id", "") == ""
    text = OBS.read_text(encoding="utf-8")
    for forbidden in (
        "Koyori WB7 Self-Owned App A",
        "Koyori WB7 Self-Owned App B",
        "hwnd",
        "process_id",
        "process_executable",
    ):
        assert forbidden not in text
    compiled = compile_saved_blueprint_product(OBS)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False


def test_wb7_input_guard_is_normal_product_target_role_policy_and_never_windowbinding_owned() -> None:
    raw = json.loads(INPUT.read_text(encoding="utf-8"))
    assert not any(item.get("resource_type") == "window_binding" for item in raw["resources"])
    compiled = compile_saved_blueprint_product(INPUT)
    resource = next(item for item in compiled.plan.resources if item.resource_type == "input_execution_policy")
    policy = InputExecutionPolicy.from_dict(resource.value)
    assert policy.target_role == "primary"
    assert policy.window_binding_id == ""
    assert policy.max_dispatches == 1
    verified = compiled.plan.node_map()["verified"]
    assert "input_execution_policy" in verified.input_bindings
    assert "window_binding" not in verified.input_bindings


def test_wb7_real_validator_uses_existing_product_paths_not_a_purpose_specific_executor() -> None:
    source = TOOL.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(TOOL))
    classes = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    forbidden_classes = {
        "RuntimeSession",
        "WB7Runner",
        "WindowBindingRunner",
        "CaptureWindowBindingService",
        "InputWindowBindingService",
        "WB7Executor",
    }
    assert classes.isdisjoint(forbidden_classes)
    for required in (
        "ProductWindowTargetAuthority",
        "ResidentEnvironmentContext",
        "ResidentApplicationHost",
        "run_saved_blueprint_product",
        "materialize_generic_input_product",
        "RuntimeServiceBundle",
        "WindowService",
    ):
        assert required in source
    for forbidden in (
        "automation_studio.human_demonstration",
        "human_demonstration_learning_chapter_graduation_exam",
        "HD12B",
        "Koyori Human Demonstration Graduation Target",
        "pyautogui.",
        "SendInput",
        "keybd_event",
        "mouse_event",
    ):
        assert forbidden not in source
    assert "WB7_REAL_INPUT_DISPATCH_FORBIDDEN" in source
    assert "target_role=primary" not in source  # no hand-built RuntimePlan or encoded plan text


def test_wb7_real_validator_encodes_required_product_cases_and_zero_input_guards() -> None:
    source = TOOL.read_text(encoding="utf-8")
    for required in (
        "bind_a_resolved",
        "resident_capture_a",
        "foreground_is_b",
        "resident_stays_on_a_when_b_foreground",
        "canonical_stays_on_a_when_b_foreground",
        "close_a_unavailable",
        "unavailable_blocks_capture",
        "unavailable_blocks_input",
        "relaunch_reidentified_same_profile",
        "relaunch_capture_fresh_a",
        "second_a_ambiguous",
        "ambiguous_blocks_capture",
        "ambiguous_blocks_input",
        "no_real_input_dispatched",
    ):
        assert required in source
    assert "matched_window_count" in source
    assert "window_generation" in source
    assert "binding_generation" in source
    assert "runtime_lease" in source


def test_wb7_bat_runs_source_gate_then_real_windows_product_validation_and_keeps_graduation_paused() -> None:
    source = BAT.read_text(encoding="utf-8")
    assert "tests\\test_product_window_target_binding_wb7.py" in source
    assert "tools\\product_window_target_binding_wb7_real_product_validation.py" in source
    assert "WB7 real product validation passed" in source
    assert "Human Demonstration Graduation remains paused" in source
    assert "Full Local Regression" in source
    assert "HD12B" in source
