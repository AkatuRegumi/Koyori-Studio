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
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.structured_data_runtime import (
    DATA_OBJECT_DUPLICATE_KEY,
    DATA_OBJECT_FIELD_LIMIT_EXCEEDED,
    DATA_OBJECT_KEY_INVALID,
    DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE,
    STRUCTURED_DATA_RUNTIME_CONTRACT,
    execute_structured_data_operation,
)


def _record_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 GAP-02 G02 Runtime Record Construction",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "raw_count",
                "data.literal",
                params={"value": "42"},
            ),
            BlueprintV2Node(
                "parse_count",
                "data.parse_scalar",
                params={
                    "target_type": "integer",
                    "trim_whitespace": True,
                    "empty_policy": "failure",
                    "invalid_policy": "failure",
                },
            ),
            BlueprintV2Node(
                "set_count",
                "data.object_set",
                params={
                    "key": "count",
                    "duplicate_policy": "failure",
                    "max_fields": 8,
                },
            ),
            BlueprintV2Node(
                "raw_state",
                "data.literal",
                params={"value": "ready"},
            ),
            BlueprintV2Node(
                "set_state",
                "data.object_set",
                params={
                    "key": "state",
                    "duplicate_policy": "failure",
                    "max_fields": 8,
                },
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                params={"message": "G02 runtime record constructed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "raw_count", "exec_in"),
            BlueprintV2Edge("e1", "exec", "raw_count", "success", "parse_count", "exec_in"),
            BlueprintV2Edge("d1", "data", "raw_count", "value", "parse_count", "value"),
            BlueprintV2Edge("e2", "exec", "parse_count", "success", "set_count", "exec_in"),
            BlueprintV2Edge("d2", "data", "parse_count", "value", "set_count", "value"),
            BlueprintV2Edge("e3", "exec", "set_count", "success", "raw_state", "exec_in"),
            BlueprintV2Edge("e4", "exec", "raw_state", "success", "set_state", "exec_in"),
            BlueprintV2Edge("d3", "data", "set_count", "object", "set_state", "object"),
            BlueprintV2Edge("d4", "data", "raw_state", "value", "set_state", "value"),
            BlueprintV2Edge("e5", "exec", "set_state", "success", "done", "exec_in"),
        ],
    )


def test_g02_nodespec_is_b06_discoverable_host_free_and_subscription_only() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=("data.object_set",),
        limit=16,
    )
    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assessment = candidate["context_assessment"]

    assert assessment["status"] == "supported"
    assert assessment["admissible"] is True
    assert assessment["required_host_capabilities"] == []
    assert assessment["missing_host_capabilities"] == []

    assert "record_construction" in candidate["capabilities"]
    assert "runtime_value_transform" in candidate["capabilities"]
    assert "bounded_object" in candidate["capabilities"]
    assert "subscription_consumer_only" in candidate["capabilities"]
    assert STRUCTURED_DATA_RUNTIME_CONTRACT in candidate["capabilities"]
    assert candidate["resource_bindings"] == []

    inputs = {item["name"]: item for item in candidate["inputs"]}
    assert inputs["object"]["required"] is False
    assert inputs["value"]["required"] is True

    params = {item["name"]: item for item in candidate["params"]}
    assert params["duplicate_policy"]["choices"] == [
        "failure",
        "overwrite",
        "keep_existing",
    ]


def test_g02_constructs_empty_record_and_extends_copy_without_mutation() -> None:
    created = execute_structured_data_operation(
        "data_object_set",
        value=None,
        object_is_bound=False,
        field_value=42,
        field_value_is_bound=True,
        params={
            "key": "count",
            "duplicate_policy": "failure",
            "max_fields": 8,
        },
    )
    assert created.ok is True
    assert created.outputs["object"] == {"count": 42}
    assert created.outputs["field_count"] == 1
    assert created.outputs["replaced"] is False

    base = {"count": 42}
    extended = execute_structured_data_operation(
        "data_object_set",
        value=base,
        object_is_bound=True,
        field_value="ready",
        field_value_is_bound=True,
        params={
            "key": "state",
            "duplicate_policy": "failure",
            "max_fields": 8,
        },
    )
    assert extended.ok is True
    assert extended.outputs["object"] == {"count": 42, "state": "ready"}
    assert base == {"count": 42}
    assert extended.outputs["object"] is not base


def test_g02_duplicate_policy_is_explicit() -> None:
    base = {"state": "old"}

    failed = execute_structured_data_operation(
        "data_object_set",
        value=base,
        object_is_bound=True,
        field_value="new",
        field_value_is_bound=True,
        params={"key": "state", "duplicate_policy": "failure", "max_fields": 8},
    )
    assert failed.ok is False
    assert failed.error_code == DATA_OBJECT_DUPLICATE_KEY

    overwritten = execute_structured_data_operation(
        "data_object_set",
        value=base,
        object_is_bound=True,
        field_value="new",
        field_value_is_bound=True,
        params={"key": "state", "duplicate_policy": "overwrite", "max_fields": 8},
    )
    assert overwritten.ok is True
    assert overwritten.outputs["object"]["state"] == "new"
    assert overwritten.outputs["replaced"] is True
    assert overwritten.outputs["kept_existing"] is False

    kept = execute_structured_data_operation(
        "data_object_set",
        value=base,
        object_is_bound=True,
        field_value="new",
        field_value_is_bound=True,
        params={"key": "state", "duplicate_policy": "keep_existing", "max_fields": 8},
    )
    assert kept.ok is True
    assert kept.outputs["object"]["state"] == "old"
    assert kept.outputs["replaced"] is False
    assert kept.outputs["kept_existing"] is True


def test_g02_field_key_bound_and_json_compatibility_fail_closed() -> None:
    dotted = execute_structured_data_operation(
        "data_object_set",
        value=None,
        object_is_bound=False,
        field_value=1,
        field_value_is_bound=True,
        params={"key": "meta.count", "max_fields": 8},
    )
    assert dotted.ok is False
    assert dotted.error_code == DATA_OBJECT_KEY_INVALID

    field_limit = execute_structured_data_operation(
        "data_object_set",
        value={"a": 1},
        object_is_bound=True,
        field_value=2,
        field_value_is_bound=True,
        params={"key": "b", "max_fields": 1},
    )
    assert field_limit.ok is False
    assert field_limit.error_code == DATA_OBJECT_FIELD_LIMIT_EXCEEDED

    over_budget_existing = execute_structured_data_operation(
        "data_object_set",
        value={"a": 1, "b": 2},
        object_is_bound=True,
        field_value=999,
        field_value_is_bound=True,
        params={
            "key": "a",
            "duplicate_policy": "keep_existing",
            "max_fields": 1,
        },
    )
    assert over_budget_existing.ok is False
    assert over_budget_existing.error_code == DATA_OBJECT_FIELD_LIMIT_EXCEEDED

    non_json = execute_structured_data_operation(
        "data_object_set",
        value=None,
        object_is_bound=False,
        field_value={1, 2, 3},
        field_value_is_bound=True,
        params={"key": "items", "max_fields": 8},
    )
    assert non_json.ok is False
    assert non_json.error_code == DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE

    non_finite = execute_structured_data_operation(
        "data_object_set",
        value=None,
        object_is_bound=False,
        field_value=float("nan"),
        field_value_is_bound=True,
        params={"key": "score", "max_fields": 8},
    )
    assert non_finite.ok is False
    assert non_finite.error_code == DATA_OBJECT_VALUE_NOT_JSON_COMPATIBLE


def test_g02_standard_compile_has_no_new_host_or_resource_authority(
    tmp_path: Path,
) -> None:
    project = _record_project()
    path = tmp_path / "g02_record.blueprint_v2.json"
    save_blueprint_v2(project, path)

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert plan.node_map()["set_count"].op == "data_object_set"
    assert plan.node_map()["set_state"].op == "data_object_set"
    assert plan.node_map()["set_count"].input_bindings["value"].source_node == "parse_count"
    assert plan.node_map()["set_state"].input_bindings["object"].source_node == "set_count"

    requirements = runtime_plan_execution_context_requirements(
        plan,
        default_registry(),
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ()
    assert requirements.claims == ()


def test_g02_canonical_product_constructs_runtime_record_through_unique_runner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "g02_product.blueprint_v2.json"
    save_blueprint_v2(_record_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.visited == [
        "start",
        "raw_count",
        "parse_count",
        "set_count",
        "raw_state",
        "set_state",
        "done",
    ]

    assert outcome.result.data_outputs["set_count"]["object"] == {"count": 42}
    assert outcome.result.data_outputs["set_state"]["object"] == {
        "count": 42,
        "state": "ready",
    }
    assert outcome.result.data_outputs["set_state"]["structured_data_contract"] == (
        STRUCTURED_DATA_RUNTIME_CONTRACT
    )
    assert outcome.result.data_outputs["set_state"]["real_input"] is False
    assert outcome.result.input_results == {}

    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert admission["required_host_capabilities"] == []
    assert admission["issue_count"] == 0
