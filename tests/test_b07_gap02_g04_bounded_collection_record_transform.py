from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import query_blueprint_authoring_capabilities
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.canonical_product_run_service import CanonicalProductRunRequest, run_canonical_product
from automation_studio.nodes import EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT, default_registry, runtime_plan_execution_context_requirements
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.structured_data_runtime import (
    DATA_COLLECTION_SCAN_LIMIT_EXCEEDED,
    DATA_PARSE_INVALID,
    execute_structured_data_operation,
)


_SPEC = "data.collection_transform_records"


def _field_rules():
    return [
        {"key": "label", "path": "anchor.text", "transform": "string"},
        {"key": "value", "path": "candidate.text", "transform": "integer"},
        {"key": "geometry", "path": "anchor.box", "transform": "copy"},
    ]


def _pairs():
    return [
        {
            "anchor": {"text": "alpha", "box": {"x": 100, "y": 100, "width": 50, "height": 18}},
            "candidate": {"text": "50", "box": {"x": 300, "y": 104, "width": 30, "height": 18}},
        },
        {
            "anchor": {"text": "beta", "box": {"x": 100, "y": 200, "width": 45, "height": 18}},
            "candidate": {"text": "0", "box": {"x": 300, "y": 198, "width": 20, "height": 18}},
        },
    ]


def _project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 G04-B2 Bounded Collection Record Transform",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node("pairs", "data.literal", params={"value": _pairs()}),
            BlueprintV2Node(
                "transform",
                _SPEC,
                params={
                    "field_rules": _field_rules(),
                    "missing_policy": "failure",
                    "invalid_policy": "failure",
                    "max_scan": 8,
                    "max_results": 8,
                    "max_fields": 8,
                    "max_chars": 64,
                },
            ),
            BlueprintV2Node(
                "eligible",
                "data.collection_filter",
                params={
                    "field_path": "value",
                    "operator": "gt",
                    "expected_value": 0,
                    "max_scan": 8,
                    "max_results": 8,
                },
            ),
            BlueprintV2Node("first", "data.collection_get", params={"index": 0, "out_of_bounds": "failure"}),
            BlueprintV2Node("done", "core.log", params={"message": "bounded record transform complete"}),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "pairs", "exec_in"),
            BlueprintV2Edge("e1", "exec", "pairs", "success", "transform", "exec_in"),
            BlueprintV2Edge("d0", "data", "pairs", "value", "transform", "collection"),
            BlueprintV2Edge("e2", "exec", "transform", "success", "eligible", "exec_in"),
            BlueprintV2Edge("d1", "data", "transform", "records", "eligible", "collection"),
            BlueprintV2Edge("e3", "exec", "eligible", "success", "first", "exec_in"),
            BlueprintV2Edge("d2", "data", "eligible", "items", "first", "collection"),
            BlueprintV2Edge("e4", "exec", "first", "success", "done", "exec_in"),
        ],
    )


def test_g04b2_b06_exposes_host_free_bounded_declarative_collection_transform() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=(_SPEC,),
        limit=16,
    )
    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assert candidate["spec_id"] == _SPEC
    assessment = candidate["context_assessment"]
    assert assessment["status"] == "supported"
    assert assessment["admissible"] is True
    assert assessment["required_host_capabilities"] == []
    assert assessment["missing_host_capabilities"] == []
    assert "bounded_collection_transform" in candidate["capabilities"]
    assert "declarative_record_mapping" in candidate["capabilities"]
    assert "no_eval" in candidate["capabilities"]
    assert "no_callback" in candidate["capabilities"]
    params = {item["name"]: item for item in candidate["params"]}
    assert params["field_rules"]["required"] is True
    assert params["missing_policy"]["choices"] == ["failure", "skip_record", "default"]
    assert params["invalid_policy"]["choices"] == ["failure", "skip_record", "default"]


def test_g04b2_pure_runtime_maps_every_item_into_typed_records() -> None:
    result = execute_structured_data_operation(
        "data_collection_transform_records",
        value=_pairs(),
        params={
            "field_rules": _field_rules(),
            "max_scan": 8,
            "max_results": 8,
            "max_fields": 8,
            "max_chars": 64,
        },
    )
    assert result.ok is True
    assert result.outputs["count"] == 2
    assert result.outputs["scanned"] == 2
    assert result.outputs["skipped"] == 0
    records = result.outputs["records"]
    assert records[0]["label"] == "alpha"
    assert records[0]["value"] == 50
    assert isinstance(records[0]["value"], int)
    assert records[0]["geometry"]["x"] == 100
    assert records[1]["label"] == "beta"
    assert records[1]["value"] == 0


def test_g04b2_invalid_scalar_policy_can_skip_record_without_hiding_bounds() -> None:
    bad = _pairs() + [
        {
            "anchor": {"text": "gamma", "box": {"x": 100, "y": 300}},
            "candidate": {"text": "not-a-number", "box": {"x": 300, "y": 300}},
        }
    ]
    skipped = execute_structured_data_operation(
        "data_collection_transform_records",
        value=bad,
        params={
            "field_rules": _field_rules(),
            "invalid_policy": "skip_record",
            "max_scan": 4,
            "max_results": 4,
        },
    )
    assert skipped.ok is True
    assert skipped.outputs["count"] == 2
    assert skipped.outputs["skipped"] == 1

    fail_closed = execute_structured_data_operation(
        "data_collection_transform_records",
        value=bad,
        params={
            "field_rules": _field_rules(),
            "invalid_policy": "failure",
            "max_scan": 4,
            "max_results": 4,
        },
    )
    assert fail_closed.ok is False
    assert fail_closed.error_code == DATA_PARSE_INVALID
    assert "item[2]" in fail_closed.detail

    over_scan = execute_structured_data_operation(
        "data_collection_transform_records",
        value=bad,
        params={"field_rules": _field_rules(), "max_scan": 2, "max_results": 4},
    )
    assert over_scan.ok is False
    assert over_scan.error_code == DATA_COLLECTION_SCAN_LIMIT_EXCEEDED


def test_g04b2_standard_compiler_and_canonical_product_keep_one_runner(tmp_path: Path) -> None:
    project = _project()
    path = tmp_path / "g04b2.blueprint_v2.json"
    save_blueprint_v2(project, path)
    registry = default_registry()
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        registry,
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    node = plan.node_map()["transform"]
    assert node.op == "data_collection_transform_records"
    assert node.input_bindings["collection"].source_node == "pairs"
    requirements = runtime_plan_execution_context_requirements(
        plan, registry, EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    )
    assert requirements.required_host_capabilities == ()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path, max_steps=16, skip_wait=True),
        services=RuntimeServiceBundle(),
    )
    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.input_results == {}
    records = outcome.result.data_outputs["transform"]["records"]
    assert [item["label"] for item in records] == ["alpha", "beta"]
    assert [item["value"] for item in records] == [50, 0]
    eligible = outcome.result.data_outputs["eligible"]["items"]
    assert len(eligible) == 1
    assert eligible[0]["label"] == "alpha"
    assert outcome.result.data_outputs["first"]["item"]["value"] == 50
