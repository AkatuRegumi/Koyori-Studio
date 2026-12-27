from __future__ import annotations

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_promotion_readiness import (
    SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT,
    create_subblueprint_promotion_readiness_demo,
    run_subblueprint_promotion_readiness,
    validate_subblueprint_promotion_readiness,
)


def test_subblueprint_promotion_readiness_matrix(tmp_path) -> None:
    project = create_subblueprint_promotion_readiness_demo(tmp_path / "demo")
    result = run_subblueprint_promotion_readiness(project, default_registry(), repeat_runs=4)
    assert result.contract == SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT
    assert result.ok is True
    assert result.promotion_candidate_ready is True
    assert validate_subblueprint_promotion_readiness(result) == []
    assert {item.name for item in result.scenarios} >= {
        "baseline_success",
        "call_budget_exceeded",
        "step_budget_exceeded",
        "per_call_timeout",
        "global_timeout",
        "executor_exception",
        "invalid_output_type",
        "nested_stack_imbalance",
        "repeated_run_leak_guard",
    }
    assert all(item.passed for item in result.scenarios)
    assert all(item.run is None or item.run.subblueprint_call_stack_empty for item in result.scenarios)


def test_subblueprint_promotion_readiness_keeps_dangerous_surfaces_disabled(tmp_path) -> None:
    project = create_subblueprint_promotion_readiness_demo(tmp_path / "demo")
    result = run_subblueprint_promotion_readiness(project, default_registry(), repeat_runs=2)
    payload = result.to_dict()
    assert payload["default_on"] is False
    assert payload["self_check_only"] is True
    assert payload["real_input_enabled"] is False
    assert payload["persistent_stack_enabled"] is False
    assert payload["global_watcher_scheduler_enabled"] is False


def test_global_timeout_is_injected_after_call_boundary_deterministically(tmp_path) -> None:
    project = create_subblueprint_promotion_readiness_demo(tmp_path / "demo")
    for _ in range(12):
        result = run_subblueprint_promotion_readiness(project, default_registry(), repeat_runs=1)
        scenario = next(item for item in result.scenarios if item.name == "global_timeout")
        assert scenario.passed is True
        assert scenario.run is not None
        assert scenario.run.run_state == "timeout"
        assert scenario.run.visited == ["start", "call_middle_a"]
        assert scenario.run.subblueprint_call_stack_empty is True
        assert any(bool(item.get("injected_at_call_boundary")) for item in scenario.budget_events)
