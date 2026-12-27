from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Node,
    BlueprintV2SubBlueprintRef,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import (
    SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT,
    compile_blueprint_v2_to_runtime_plan,
    run_minimal_runtime_plan,
    validate_runtime_subblueprint_call_plan,
)
from automation_studio.runtime_plan.contract import validate_runtime_plan_contract
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC


def _write_fixture(tmp_path: Path) -> Path:
    child = make_minimal_demo_project()
    child.name = "Child Contract"
    child.interface = BlueprintV2Interface(
        inputs=[
            BlueprintV2InterfacePort("required_count", "number", "data", required=True),
            BlueprintV2InterfacePort("optional_mode", "string", "data", default="safe"),
        ],
        outputs=[BlueprintV2InterfacePort("completed", "bool", "data")],
    )
    child_path = tmp_path / "child.json"
    save_blueprint_v2(child, child_path)

    root = make_minimal_demo_project()
    root.name = "Parent Contract"
    root.subblueprints = [BlueprintV2SubBlueprintRef("child", "child.json", "Child Contract")]
    root.nodes.extend(
        [
            BlueprintV2Node(
                "call_child",
                SUBBLUEPRINT_CALL_SPEC,
                "Call Child",
                params={
                    "reference_id": "child",
                    "input_bindings": {"required_count": "enemy_count"},
                    "output_bindings": {"completed": "done"},
                },
            ),
            BlueprintV2Node("success_log", "core.log", params={"message": "success"}),
            BlueprintV2Node("failure_log", "core.log", params={"message": "failure"}),
        ]
    )
    root.edges.extend(
        [
            BlueprintV2Edge("start_call", "exec", "start", "success", "call_child", "exec_in"),
            BlueprintV2Edge("call_success", "exec", "call_child", "success", "success_log", "exec_in"),
            BlueprintV2Edge("call_failure", "exec", "call_child", "failure", "failure_log", "exec_in"),
        ]
    )
    root_path = tmp_path / "root.json"
    save_blueprint_v2(root, root_path)
    return root_path


def test_ordinary_runtime_plan_shape_stays_legacy_when_no_calls() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_minimal_demo_project(), default_registry())
    payload = plan.to_dict()
    assert plan.schema_version == 3
    assert "subblueprint_calls" not in payload


def test_call_plan_compilation_requires_saved_parent_path(tmp_path: Path) -> None:
    root_path = _write_fixture(tmp_path)
    root = load_blueprint_v2(root_path)
    with pytest.raises(ValueError, match="SUBBLUEPRINT_CALL_PLAN_SOURCE_PATH_REQUIRED"):
        compile_blueprint_v2_to_runtime_plan(
            root,
            default_registry(),
            include_subblueprint_call_plan=True,
        )


def test_non_executable_runtime_call_plan_snapshots_interfaces_and_routes(tmp_path: Path) -> None:
    root_path = _write_fixture(tmp_path)
    root = load_blueprint_v2(root_path)
    plan = compile_blueprint_v2_to_runtime_plan(
        root,
        default_registry(),
        source_path=root_path,
        include_subblueprint_call_plan=True,
    )

    assert plan.schema_version == 4
    assert len(plan.subblueprint_calls) == 1
    call = plan.subblueprint_calls[0]
    assert call.contract == SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT
    assert call.execution_enabled is False
    assert call.reference_id == "child"
    assert call.child_project_name == "Child Contract"
    assert call.child_entry_node == "start"
    assert [item.child_port for item in call.input_bindings] == ["required_count", "optional_mode"]
    assert call.input_bindings[0].parent_field == "enemy_count"
    assert call.input_bindings[1].parent_field == ""
    assert call.input_bindings[1].has_default is True
    assert call.input_bindings[1].default == "safe"
    assert call.output_bindings[0].parent_field == "done"
    assert [item.edge_id for item in call.incoming_exec_routes] == ["start_call"]
    assert [item.edge_id for item in call.success_routes] == ["call_success"]
    assert [item.edge_id for item in call.failure_routes] == ["call_failure"]
    assert plan.meta["subblueprint_runtime_call_plan_enabled"] is True
    assert plan.meta["subblueprint_runtime_call_plan_execution_enabled"] is False
    assert plan.meta["subblueprint_call_runtime_enabled"] is False
    assert validate_runtime_subblueprint_call_plan(plan) == []
    assert validate_runtime_plan_contract(plan, path=root_path).ok is True

    payload = plan.to_dict()
    assert payload["subblueprint_calls"][0]["contract"] == SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT
    assert payload["subblueprint_calls"][0]["success_routes"][0]["dst_node"] == "success_log"


def test_runner_refuses_non_executable_call_plan(tmp_path: Path) -> None:
    root_path = _write_fixture(tmp_path)
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(root_path),
        default_registry(),
        source_path=root_path,
        include_subblueprint_call_plan=True,
    )
    result = run_minimal_runtime_plan(plan)
    assert result.ok is False
    assert result.mode == "subblueprint_call_plan_only"
    assert result.run_state == "failed"
    assert "SUBBLUEPRINT_CALL_RUNTIME_DISABLED" in result.error
    assert result.visited == []


def test_default_compiler_still_rejects_call_execution(tmp_path: Path) -> None:
    root_path = _write_fixture(tmp_path)
    with pytest.raises(ValueError, match="SUBBLUEPRINT_CALL_RUNTIME_DISABLED"):
        compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(root_path), default_registry())


def test_qt_compile_preview_uses_plan_only_contract_for_call_nodes() -> None:
    root = Path(__file__).resolve().parents[1]
    main_window = (root / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    assert 'node.spec == "subblueprint.call"' in main_window
    assert "compile_blueprint_authoring_preview" in main_window
    assert "include_legacy_subblueprint_call_plan=has_subblueprint_calls" in main_window
    assert "source_path=self.project_path" in main_window
    assert "子蓝图调用计划=" in main_window
