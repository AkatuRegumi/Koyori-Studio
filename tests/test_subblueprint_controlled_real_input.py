from __future__ import annotations

from automation_studio.nodes.builtin import default_registry
from automation_studio.subblueprint_controlled_real_input import (
    SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS,
    SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS,
    SUBBLUEPRINT_CONTROLLED_REAL_INPUT_MAX_DISPATCHES,
    run_subblueprint_controlled_real_input_matrix,
    validate_subblueprint_controlled_real_input,
)


def test_subblueprint_controlled_real_input_matrix(tmp_path) -> None:
    result = run_subblueprint_controlled_real_input_matrix(
        tmp_path / "matrix", default_registry()
    )
    assert result.ok
    assert result.ready
    assert validate_subblueprint_controlled_real_input(result, matrix=True) == []
    assert {item.name for item in result.scenarios} == {
        "default_off_rejected",
        "authorized_simulated_one_dispatch",
        "missing_parent_authority_rejected",
        "missing_delegate_rejected",
        "stale_event_rejected_before_delegate",
        "scope_mismatch_rejected_before_delegate",
        "root_scoped_one_dispatch_budget",
        "unauthorized_nodespec_rejected",
        "non_left_button_rejected",
        "fallback_target_rejected",
        "root_input_rejected",
        "cancelled_before_input_cleanup",
        "stopped_before_input_cleanup",
        "timeout_before_input_cleanup",
        "delegate_failure_consumes_budget",
        "unauthorized_runtime_op_rejected",
    }


def test_subblueprint_controlled_real_input_allowlist_is_exact() -> None:
    assert SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS == {
        "input.click_target"
    }
    assert SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS == {"click_target"}
    assert SUBBLUEPRINT_CONTROLLED_REAL_INPUT_MAX_DISPATCHES == 1
