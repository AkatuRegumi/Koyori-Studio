from __future__ import annotations

import json
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.subblueprint_call_frame_dry_run import (
    SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT,
    create_subblueprint_call_frame_demo,
    render_subblueprint_call_frame_dry_run,
    run_subblueprint_call_frame_dry_run,
    validate_subblueprint_call_frame_dry_run,
    write_subblueprint_call_frame_dry_run,
)


def _plan(tmp_path: Path):
    parent_path = create_subblueprint_call_frame_demo(tmp_path)
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(parent_path),
        default_registry(),
        source_path=parent_path,
        include_subblueprint_call_plan=True,
    )
    return parent_path, plan


def test_call_frame_dry_run_injects_inputs_executes_child_and_projects_outputs(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    result = run_subblueprint_call_frame_dry_run(
        plan,
        default_registry(),
        parent_store={"enemy_count": 4, "untouched": "keep"},
    )
    assert result.ok is True
    assert result.contract == SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT
    assert result.real_execution_enabled is False
    assert result.runner_call_stack_enabled is False
    assert result.global_watcher_scheduler_enabled is False
    assert result.frame is not None
    frame = result.frame
    assert frame.outcome == "success"
    assert frame.child_store_before == {"required_count": 4, "optional_mode": "safe"}
    assert frame.child_store_after["required_count"] == 5
    assert frame.child_store_after["completed"] is True
    assert frame.parent_store_after["child_done"] is True
    assert frame.parent_store_after["untouched"] == "keep"
    assert frame.continuation_nodes == ["call_success"]
    assert frame.state_history == [
        "created",
        "inputs_bound",
        "child_running",
        "child_completed",
        "outputs_projected",
        "returned",
    ]
    assert validate_subblueprint_call_frame_dry_run(result) == []


def test_call_frame_dry_run_rejects_missing_required_input(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    result = run_subblueprint_call_frame_dry_run(plan, default_registry(), parent_store={})
    assert result.ok is False
    assert result.frame is not None
    assert result.frame.state == "input_rejected"
    assert result.frame.continuation_nodes == ["call_failure"]
    assert "SUBBLUEPRINT_CALL_FRAME_REQUIRED_INPUT_MISSING" in result.error


def test_call_frame_dry_run_routes_injected_child_failure(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    result = run_subblueprint_call_frame_dry_run(
        plan,
        default_registry(),
        parent_store={"enemy_count": 2},
        fault_injection="child_failure",
    )
    assert result.ok is False
    assert result.frame is not None
    assert result.frame.outcome == "failure"
    assert result.frame.state == "child_failed"
    assert result.frame.continuation_port == "failure"
    assert result.frame.continuation_nodes == ["call_failure"]
    assert "FAULT_INJECTED_CHILD_FAILURE" in result.error


def test_call_frame_dry_run_enforces_depth_guard_before_child_execution(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    plan.subblueprint_calls[0].max_depth = 2
    result = run_subblueprint_call_frame_dry_run(
        plan,
        default_registry(),
        parent_store={"enemy_count": 2},
        depth=2,
    )
    assert result.ok is False
    assert result.frame is not None
    assert result.frame.state == "rejected"
    assert result.frame.child_visited == []
    assert result.frame.continuation_nodes == ["call_failure"]
    assert "MAX_DEPTH_EXCEEDED" in result.error


def test_call_frame_dry_run_report_is_serializable(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    result = run_subblueprint_call_frame_dry_run(
        plan,
        default_registry(),
        parent_store={"enemy_count": 1},
    )
    json_path, text_path = write_subblueprint_call_frame_dry_run(result, tmp_path / "report")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["contract"] == SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT
    assert payload["frame"]["parent_store_after"]["child_done"] is True
    text = text_path.read_text(encoding="utf-8")
    assert "real_execution_enabled=False" in text
    assert "runner_call_stack_enabled=False" in text
    assert render_subblueprint_call_frame_dry_run(result) == text


def test_minimal_runner_initial_variable_store_is_isolated(tmp_path: Path) -> None:
    _parent_path, plan = _plan(tmp_path)
    initial = {"enemy_count": 9}
    result = run_subblueprint_call_frame_dry_run(
        plan,
        default_registry(),
        parent_store=initial,
    )
    assert result.ok is True
    assert initial == {"enemy_count": 9}
