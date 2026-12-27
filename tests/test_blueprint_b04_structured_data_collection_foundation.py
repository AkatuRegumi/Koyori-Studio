from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    assess_node_execution_context,
    default_registry,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.structured_data_runtime import (
    DATA_COLLECTION_INDEX_OUT_OF_BOUNDS,
    DATA_COLLECTION_SCAN_LIMIT_EXCEEDED,
    DATA_PATH_NOT_FOUND,
    STRUCTURED_DATA_OPS,
    STRUCTURED_DATA_RUNTIME_CONTRACT,
    execute_structured_data_operation,
)


def _ocr_like_project() -> BlueprintV2Project:
    words = [
        {
            "text": "MP 88/100",
            "confidence": 0.93,
            "box": {"x": 100, "y": 30, "width": 80, "height": 20},
        },
        {
            "text": "HP 120/300",
            "confidence": 0.97,
            "box": {"x": 100, "y": 55, "width": 110, "height": 20},
        },
        {
            "text": "LEVEL 42",
            "confidence": 0.89,
            "box": {"x": 100, "y": 80, "width": 90, "height": 20},
        },
    ]
    return BlueprintV2Project(
        name="B04 OCR-like Structured Data",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "words",
                "data.literal",
                position=Position(240, 0),
                params={"value": words},
            ),
            BlueprintV2Node(
                "find_hp",
                "data.collection_find",
                position=Position(500, 0),
                params={
                    "field_path": "text",
                    "operator": "contains",
                    "expected_value": "HP ",
                    "max_scan": 16,
                },
            ),
            BlueprintV2Node(
                "confidence",
                "data.object_get",
                position=Position(780, 0),
                params={"path": "confidence", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "box_x",
                "data.object_get",
                position=Position(1040, 0),
                params={"path": "box.x", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                position=Position(1300, 0),
                params={"message": "B04 OCR-like selection done"},
            ),
            BlueprintV2Node(
                "failed",
                "core.log",
                position=Position(780, 220),
                params={"message": "B04 OCR-like selection failed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start_words", "exec", "start", "success", "words", "exec_in"),
            BlueprintV2Edge("e_words_find", "exec", "words", "success", "find_hp", "exec_in"),
            BlueprintV2Edge("e_words_data_find", "data", "words", "value", "find_hp", "collection"),
            BlueprintV2Edge("e_find_conf", "exec", "find_hp", "success", "confidence", "exec_in"),
            BlueprintV2Edge("e_find_fail", "exec", "find_hp", "failure", "failed", "exec_in"),
            BlueprintV2Edge("e_find_data_conf", "data", "find_hp", "item", "confidence", "value"),
            BlueprintV2Edge("e_conf_box", "exec", "confidence", "success", "box_x", "exec_in"),
            BlueprintV2Edge("e_conf_fail", "exec", "confidence", "failure", "failed", "exec_in"),
            BlueprintV2Edge("e_find_data_box", "data", "find_hp", "item", "box_x", "value"),
            BlueprintV2Edge("e_box_done", "exec", "box_x", "success", "done", "exec_in"),
            BlueprintV2Edge("e_box_fail", "exec", "box_x", "failure", "failed", "exec_in"),
        ],
    )


def _generic_inventory_like_project() -> BlueprintV2Project:
    # Deliberately non-game-specific records: the same primitives should work
    # for arbitrary application records, not OCR or one game's schema.
    records = [
        {"id": "alpha", "kind": "image", "enabled": True, "meta": {"size": 12}},
        {"id": "beta", "kind": "text", "enabled": False, "meta": {"size": 7}},
        {"id": "gamma", "kind": "image", "enabled": True, "meta": {"size": 21}},
    ]
    return BlueprintV2Project(
        name="B04 Generic Record Collection",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "records",
                "data.literal",
                position=Position(220, 0),
                params={"value": records},
            ),
            BlueprintV2Node(
                "filter_images",
                "data.collection_filter",
                position=Position(480, 0),
                params={
                    "field_path": "kind",
                    "operator": "equals",
                    "expected_value": "image",
                    "max_scan": 16,
                    "max_results": 8,
                },
            ),
            BlueprintV2Node(
                "project_ids",
                "data.collection_project",
                position=Position(760, 0),
                params={
                    "field_path": "id",
                    "missing_policy": "failure",
                    "max_scan": 8,
                    "max_results": 8,
                },
            ),
            BlueprintV2Node(
                "all_enabled",
                "data.collection_quantifier",
                position=Position(1040, 0),
                params={
                    "mode": "all",
                    "field_path": "enabled",
                    "operator": "equals",
                    "expected_value": True,
                    "max_scan": 8,
                },
            ),
            BlueprintV2Node(
                "info",
                "data.collection_info",
                position=Position(1300, 0),
            ),
            BlueprintV2Node(
                "first",
                "data.collection_get",
                position=Position(1540, 0),
                params={"index": 0, "out_of_bounds": "failure"},
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                position=Position(1800, 0),
                params={"message": "B04 generic records done"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "records", "exec_in"),
            BlueprintV2Edge("e1", "exec", "records", "success", "filter_images", "exec_in"),
            BlueprintV2Edge("d1", "data", "records", "value", "filter_images", "collection"),
            BlueprintV2Edge("e2", "exec", "filter_images", "success", "project_ids", "exec_in"),
            BlueprintV2Edge("d2", "data", "filter_images", "items", "project_ids", "collection"),
            BlueprintV2Edge("e3", "exec", "project_ids", "success", "all_enabled", "exec_in"),
            BlueprintV2Edge("d3", "data", "filter_images", "items", "all_enabled", "collection"),
            BlueprintV2Edge("e4", "exec", "all_enabled", "success", "info", "exec_in"),
            BlueprintV2Edge("d4", "data", "filter_images", "items", "info", "collection"),
            BlueprintV2Edge("e5", "exec", "info", "success", "first", "exec_in"),
            BlueprintV2Edge("d5", "data", "filter_images", "items", "first", "collection"),
            BlueprintV2Edge("e6", "exec", "first", "success", "done", "exec_in"),
        ],
    )


def test_b04_nodespec_family_is_generic_live_product_capability() -> None:
    registry = default_registry()
    spec_ids = {
        "data.object_get",
        "data.collection_info",
        "data.collection_get",
        "data.collection_find",
        "data.collection_filter",
        "data.collection_quantifier",
        "data.collection_project",
    }
    assert {registry.get(spec_id).runtime.op for spec_id in spec_ids} <= STRUCTURED_DATA_OPS

    for spec_id in spec_ids:
        spec = registry.get(spec_id)
        assessment = assess_node_execution_context(
            spec,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        )
        assert assessment.admissible is True
        assert assessment.required_host_capabilities == ()
        assert STRUCTURED_DATA_RUNTIME_CONTRACT in spec.capabilities


def test_b04_object_get_has_explicit_missing_default_or_failure() -> None:
    value = {"box": {"center": {"x": 44}}}

    found = execute_structured_data_operation(
        "data_object_get",
        value=value,
        params={"path": "box.center.x"},
    )
    assert found.ok is True
    assert found.outputs["value"] == 44
    assert found.outputs["found"] is True

    defaulted = execute_structured_data_operation(
        "data_object_get",
        value=value,
        params={
            "path": "box.center.y",
            "missing_policy": "default",
            "default_value": -1,
        },
    )
    assert defaulted.ok is True
    assert defaulted.outputs["value"] == -1
    assert defaulted.outputs["found"] is False
    assert defaulted.outputs["used_default"] is True

    failed = execute_structured_data_operation(
        "data_object_get",
        value=value,
        params={"path": "box.center.y", "missing_policy": "failure"},
    )
    assert failed.ok is False
    assert failed.error_code == DATA_PATH_NOT_FOUND


def test_b04_collection_get_bounds_are_explicit() -> None:
    failed = execute_structured_data_operation(
        "data_collection_get",
        value=["a", "b"],
        params={"index": 2, "out_of_bounds": "failure"},
    )
    assert failed.ok is False
    assert failed.error_code == DATA_COLLECTION_INDEX_OUT_OF_BOUNDS

    defaulted = execute_structured_data_operation(
        "data_collection_get",
        value=["a", "b"],
        params={
            "index": 2,
            "out_of_bounds": "default",
            "default_value": "missing",
        },
    )
    assert defaulted.ok is True
    assert defaulted.outputs["item"] == "missing"
    assert defaulted.outputs["found"] is False


def test_b04_collection_queries_fail_closed_when_scan_budget_is_exceeded() -> None:
    result = execute_structured_data_operation(
        "data_collection_filter",
        value=[{"value": index} for index in range(5)],
        params={
            "field_path": "value",
            "operator": "gte",
            "expected_value": 0,
            "max_scan": 4,
            "max_results": 8,
        },
    )
    assert result.ok is False
    assert result.error_code == DATA_COLLECTION_SCAN_LIMIT_EXCEEDED


def test_b04_ocr_like_list_is_selected_and_nested_fields_are_read_via_generic_nodes() -> None:
    project = _ocr_like_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    result = run_minimal_runtime_plan(plan)

    assert result.ok is True
    assert result.visited == [
        "start",
        "words",
        "find_hp",
        "confidence",
        "box_x",
        "done",
    ]
    assert result.data_outputs["find_hp"]["found"] is True
    assert result.data_outputs["find_hp"]["index"] == 1
    assert result.data_outputs["find_hp"]["item"]["text"] == "HP 120/300"
    assert result.data_outputs["confidence"]["value"] == 0.97
    assert result.data_outputs["box_x"]["value"] == 100
    assert result.input_results == {}


def test_b04_non_ocr_records_reuse_filter_projection_quantifier_info_and_index() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(
        _generic_inventory_like_project(),
        default_registry(),
    )
    result = run_minimal_runtime_plan(plan)

    assert result.ok is True
    assert result.data_outputs["filter_images"]["count"] == 2
    assert result.data_outputs["project_ids"]["values"] == ["alpha", "gamma"]
    assert result.data_outputs["all_enabled"]["matched"] is True
    assert result.data_outputs["all_enabled"]["match_count"] == 2
    assert result.data_outputs["info"]["length"] == 2
    assert result.data_outputs["info"]["empty"] is False
    assert result.data_outputs["first"]["item"]["id"] == "alpha"


def test_b04_runner_routes_bounded_collection_failure_with_typed_code() -> None:
    project = BlueprintV2Project(
        name="B04 bounded failure",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "items",
                "data.literal",
                params={"value": [{"v": index} for index in range(5)]},
            ),
            BlueprintV2Node(
                "filter",
                "data.collection_filter",
                params={
                    "field_path": "v",
                    "operator": "gte",
                    "expected_value": 0,
                    "max_scan": 4,
                    "max_results": 8,
                },
            ),
            BlueprintV2Node(
                "unexpected",
                "core.log",
                params={"message": "unexpected structured-data success"},
            ),
            BlueprintV2Node(
                "bounded_failure",
                "core.log",
                params={"message": "bounded structured-data failure"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "items", "exec_in"),
            BlueprintV2Edge("e1", "exec", "items", "success", "filter", "exec_in"),
            BlueprintV2Edge("d1", "data", "items", "value", "filter", "collection"),
            BlueprintV2Edge("e2", "exec", "filter", "success", "unexpected", "exec_in"),
            BlueprintV2Edge("e3", "exec", "filter", "failure", "bounded_failure", "exec_in"),
        ],
    )
    result = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(project, default_registry())
    )

    assert result.ok is True
    assert result.visited == ["start", "items", "filter", "bounded_failure"]
    assert (
        result.data_outputs["filter"]["error_code"]
        == DATA_COLLECTION_SCAN_LIMIT_EXCEEDED
    )
    assert result.data_outputs["filter"]["ok"] is False
    assert result.data_outputs["filter"]["structured_data_contract"] == (
        STRUCTURED_DATA_RUNTIME_CONTRACT
    )


def test_b04_structured_data_graph_runs_through_canonical_product_unique_runner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "b04_structured_data.blueprint_v2.json"
    save_blueprint_v2(_generic_inventory_like_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.data_outputs["project_ids"]["values"] == ["alpha", "gamma"]
    assert outcome.result.input_results == {}


def test_b04_structured_data_runtime_contains_no_raw_eval_or_dynamic_code_escape() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "runtime_plan"
        / "structured_data_runtime.py"
    ).read_text(encoding="utf-8")

    assert "eval(" not in source
    assert "exec(" not in source
    assert "compile(" not in source
    assert "__import__" not in source
    assert "subprocess" not in source
    assert "shell" not in source
