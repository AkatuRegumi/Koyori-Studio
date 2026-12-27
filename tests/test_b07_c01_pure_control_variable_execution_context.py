from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import (
    query_blueprint_authoring_capabilities,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    EXECUTION_CONTEXT_SELF_CHECK,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


_C01_SPECS = (
    "core.log",
    "core.fail",
    "core.wait",
    "logic.compare",
    "logic.branch",
    "logic.selector",
    "logic.wait_until",
    "logic.wait_any",
    "logic.bool_and",
    "logic.bool_or",
    "logic.bool_not",
    "flow.sequence",
    "variable.set",
    "variable.get",
    "variable.add",
)


def _c01_product_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 C01 Pure Control Variable Product Proof",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node("sequence", "flow.sequence"),
            BlueprintV2Node(
                "set_count",
                "variable.set",
                params={"name": "count", "value": "1", "value_type": "number"},
            ),
            BlueprintV2Node(
                "add_count",
                "variable.add",
                params={"name": "count", "delta": 2.0, "initial": 0.0},
            ),
            BlueprintV2Node(
                "get_count",
                "variable.get",
                params={"name": "count", "default": "0", "value_type": "number"},
            ),
            BlueprintV2Node(
                "compare_count",
                "logic.compare",
                params={
                    "operator": "==",
                    "right": "3",
                    "value_type": "number",
                },
            ),
            BlueprintV2Node(
                "not_compare",
                "logic.bool_not",
                params={"default_value": False},
            ),
            BlueprintV2Node(
                "or_compare",
                "logic.bool_or",
                params={"default_a": False, "default_b": False},
            ),
            BlueprintV2Node(
                "and_compare",
                "logic.bool_and",
                params={"default_a": False, "default_b": False},
            ),
            BlueprintV2Node("branch", "logic.branch"),
            BlueprintV2Node(
                "selector",
                "logic.selector",
                params={"default_a": False, "default_b": False, "default_c": False},
            ),
            BlueprintV2Node(
                "branch_done",
                "core.log",
                params={"message": "C01 branch done"},
            ),
            BlueprintV2Node(
                "wait_until",
                "logic.wait_until",
                params={"mock_condition": True, "timeout_ms": 0, "interval_ms": 0},
            ),
            BlueprintV2Node(
                "wait_until_done",
                "core.log",
                params={"message": "C01 wait_until done"},
            ),
            BlueprintV2Node(
                "wait_any",
                "logic.wait_any",
                params={
                    "timeout_ms": 0,
                    "interval_ms": 0,
                    "max_attempts": 1,
                    "condition_1_enabled": True,
                    "condition_1_name": "pure_bool",
                    "condition_1_type": "bool",
                    "condition_1_bool": True,
                    "condition_1_priority": 100,
                },
            ),
            BlueprintV2Node(
                "wait_any_done",
                "core.log",
                params={"message": "C01 wait_any done"},
            ),
            BlueprintV2Node(
                "fixed_wait",
                "core.wait",
                params={"seconds": 0.0},
            ),
            BlueprintV2Node(
                "fixed_wait_done",
                "core.log",
                params={"message": "C01 fixed wait done"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start_seq", "exec", "start", "success", "sequence", "exec_in"),
            BlueprintV2Edge("e_seq_1", "exec", "sequence", "then_1", "set_count", "exec_in"),
            BlueprintV2Edge("e_set_add", "exec", "set_count", "success", "add_count", "exec_in"),
            BlueprintV2Edge("e_add_get", "exec", "add_count", "success", "get_count", "exec_in"),
            BlueprintV2Edge("e_get_cmp", "exec", "get_count", "success", "compare_count", "exec_in"),
            BlueprintV2Edge("d_get_cmp", "data", "get_count", "value", "compare_count", "left_value"),
            BlueprintV2Edge("e_cmp_not", "exec", "compare_count", "success", "not_compare", "exec_in"),
            BlueprintV2Edge("d_cmp_not", "data", "compare_count", "result", "not_compare", "value"),
            BlueprintV2Edge("e_not_or", "exec", "not_compare", "success", "or_compare", "exec_in"),
            BlueprintV2Edge("d_cmp_or", "data", "compare_count", "result", "or_compare", "a"),
            BlueprintV2Edge("d_not_or", "data", "not_compare", "result", "or_compare", "b"),
            BlueprintV2Edge("e_or_and", "exec", "or_compare", "success", "and_compare", "exec_in"),
            BlueprintV2Edge("d_cmp_and", "data", "compare_count", "result", "and_compare", "a"),
            BlueprintV2Edge("d_or_and", "data", "or_compare", "result", "and_compare", "b"),
            BlueprintV2Edge("e_and_branch", "exec", "and_compare", "success", "branch", "exec_in"),
            BlueprintV2Edge("d_and_branch", "data", "and_compare", "result", "branch", "condition"),
            BlueprintV2Edge("e_branch_true", "exec", "branch", "true", "selector", "exec_in"),
            BlueprintV2Edge("d_and_selector", "data", "and_compare", "result", "selector", "case_a"),
            BlueprintV2Edge("e_selector_a", "exec", "selector", "case_a", "branch_done", "exec_in"),
            BlueprintV2Edge("e_seq_2", "exec", "sequence", "then_2", "wait_until", "exec_in"),
            BlueprintV2Edge("e_wait_until", "exec", "wait_until", "success", "wait_until_done", "exec_in"),
            BlueprintV2Edge("e_seq_3", "exec", "sequence", "then_3", "wait_any", "exec_in"),
            BlueprintV2Edge("e_wait_any", "exec", "wait_any", "success", "wait_any_done", "exec_in"),
            BlueprintV2Edge("e_seq_4", "exec", "sequence", "then_4", "fixed_wait", "exec_in"),
            BlueprintV2Edge("e_fixed_wait", "exec", "fixed_wait", "success", "fixed_wait_done", "exec_in"),
        ],
    )


def test_c01_b06_query_classifies_required_pure_nodes_as_live_product_admissible() -> None:
    registry = default_registry()
    manifest = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_C01_SPECS,
        limit=128,
    )
    by_id = {item["spec_id"]: item for item in manifest["candidates"]}

    assert set(by_id) == set(_C01_SPECS)
    for spec_id in _C01_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == [], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id


def test_c01_context_contract_covers_compile_live_composition_and_self_check() -> None:
    registry = default_registry()
    for spec_id in _C01_SPECS:
        compatibility = registry.get(spec_id).execution_compatibility
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "supported"
        assert (
            compatibility.status_for(
                EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION
            )
            == "supported"
        )
        assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
        assert compatibility.requirements_for(
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
        ) == ()


def test_c01_pure_family_runs_through_canonical_product_without_host_services(
    tmp_path: Path,
) -> None:
    project = _c01_product_project()
    path = tmp_path / "c01_pure_control.blueprint_v2.json"
    save_blueprint_v2(project, path)

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    requirements = runtime_plan_execution_context_requirements(
        plan,
        default_registry(),
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ()
    assert requirements.claims == ()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=128,
            skip_wait=True,
        )
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    result = outcome.result

    assert result.variable_store["count"] == 3
    assert result.data_outputs["get_count"]["value"] == 3
    assert result.data_outputs["compare_count"]["result"] is True
    assert result.data_outputs["not_compare"]["result"] is False
    assert result.data_outputs["or_compare"]["result"] is True
    assert result.data_outputs["and_compare"]["result"] is True
    assert result.data_outputs["branch"]["result"] is True
    assert result.data_outputs["selector"]["selected"] == "case_a"
    assert result.data_outputs["wait_until"]["timed_out"] is False
    assert result.data_outputs["wait_any"]["matched"] is True
    assert result.data_outputs["wait_any"]["matched_name"] == "pure_bool"
    assert result.data_outputs["sequence"]["branch_count"] == 4

    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert admission["required_host_capabilities"] == []
    assert admission["issue_count"] == 0


def test_c01_explicit_terminal_failure_is_live_product_runner_semantics(
    tmp_path: Path,
) -> None:
    project = BlueprintV2Project(
        name="B07 C01 Explicit Failure",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "fail",
                "core.fail",
                params={"reason": "C01_EXPECTED_TERMINAL_FAILURE"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e", "exec", "start", "success", "fail", "exec_in"),
        ],
    )
    path = tmp_path / "c01_fail.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path)
    )

    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None
    assert outcome.result.ok is False
    assert "C01_EXPECTED_TERMINAL_FAILURE" in str(outcome.result.error)
