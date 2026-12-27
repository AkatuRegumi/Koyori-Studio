from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.subblueprint_controlled_runner import (
    SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT,
    compile_controlled_subblueprint_project,
    create_subblueprint_controlled_runner_demo,
    render_subblueprint_controlled_runner,
    run_subblueprint_controlled_runner,
    validate_subblueprint_controlled_runner,
    write_subblueprint_controlled_runner,
)


def test_controlled_runner_routes_parent_through_virtual_call_and_returns(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_controlled_runner_demo(tmp_path / "demo")
    plan = compile_controlled_subblueprint_project(root, registry)

    result = run_subblueprint_controlled_runner(
        plan,
        registry,
        initial_variable_store={"root_count": 3},
    )

    assert result.contract == SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT
    assert result.ok is True
    assert result.runtime_result.ok is True
    assert result.runtime_result.mode == "subblueprint_controlled_runner_self_check"
    assert result.runtime_result.visited == ["start", "call_middle", "root_success"]
    assert result.runtime_result.variable_store["final_done"] is True
    assert len(result.runtime_result.subblueprint_call_results) == 1
    assert result.runtime_result.subblueprint_call_results[0]["call_id"] == "call_middle"
    assert result.runtime_result.subblueprint_call_stack_empty is True
    assert validate_subblueprint_controlled_runner(result) == []
    runner_events = [
        item["event"]
        for item in result.runtime_result.subblueprint_call_stack_events
        if item.get("runner_owned")
    ]
    assert runner_events == ["push", "return", "pop"]


def test_runner_gate_remains_default_off_and_self_check_only(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_controlled_runner_demo(tmp_path / "demo")
    plan = compile_controlled_subblueprint_project(root, registry)

    blocked = run_minimal_runtime_plan(plan, self_check=True, skip_wait=True)
    assert blocked.ok is False
    assert "SUBBLUEPRINT_CALL_RUNTIME_DISABLED" in blocked.error

    rejected = run_minimal_runtime_plan(
        plan,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
    )
    assert rejected.ok is False
    assert rejected.error == "SUBBLUEPRINT_CONTROLLED_RUNNER_REQUIRES_SELF_CHECK"


def test_controlled_runner_nested_failure_uses_parent_failure_route(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_controlled_runner_demo(tmp_path / "demo")
    plan = compile_controlled_subblueprint_project(root, registry)

    result = run_subblueprint_controlled_runner(
        plan,
        registry,
        initial_variable_store={"root_count": 3},
        fault_call_id="call_leaf",
    )

    # The call itself fails, but the parent graph has an explicit failure route
    # to root_failure, so the controlled structural Runner completes that branch.
    assert result.ok is True
    assert result.runtime_result.visited == ["start", "call_middle", "root_failure"]
    assert result.runtime_result.subblueprint_call_results[0]["ok"] is False
    runner_events = [
        item["event"]
        for item in result.runtime_result.subblueprint_call_stack_events
        if item.get("runner_owned")
    ]
    assert runner_events == ["push", "unwind", "pop"]
    assert result.runtime_result.subblueprint_call_stack_empty is True


def test_controlled_runner_report_roundtrip(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_controlled_runner_demo(tmp_path / "demo")
    plan = compile_controlled_subblueprint_project(root, registry)
    result = run_subblueprint_controlled_runner(
        plan,
        registry,
        initial_variable_store={"root_count": 3},
    )

    json_path, text_path = write_subblueprint_controlled_runner(result, tmp_path / "report")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["controlled_runner_default_on"] is False
    assert payload["runtime"]["subblueprint_call_stack_empty"] is True
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_controlled_runner(result)
