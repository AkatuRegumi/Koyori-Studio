from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import query_blueprint_authoring_capabilities
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    PRODUCT_RUN_COMPILE_FAILED,
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


_CHILD_DOCUMENT_ID = "definition.b07.generic.product_execution_child"
_CHILD_REVISION = "sha256:b07-generic-product-execution-child-v1"


def _anchors() -> list[dict]:
    return [
        {"text": "alpha", "box": {"x": 100, "y": 100, "width": 50, "height": 18}},
        {"text": "beta", "box": {"x": 100, "y": 200, "width": 45, "height": 18}},
    ]


def _candidates(*, invalid: bool = False) -> list[dict]:
    return [
        {"text": ("not-an-integer" if invalid else "50"), "box": {"x": 300, "y": 104, "width": 30, "height": 18}},
        {"text": "0", "box": {"x": 300, "y": 198, "width": 20, "height": 18}},
    ]


def _field_rules() -> list[dict]:
    return [
        {"key": "label", "path": "anchor.text", "transform": "string"},
        {"key": "value", "path": "candidate.text", "transform": "integer"},
        {"key": "geometry", "path": "anchor.box", "transform": "copy"},
    ]


def _child_project(*, invalid_scalar: bool = False) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 Generic Product Execution Child",
        entry_node="anchors",
        settings={"max_steps": 128, "dry_run": True, "real_input": False},
        nodes=[
            BlueprintV2Node("anchors", "data.literal", params={"value": _anchors()}),
            BlueprintV2Node("candidates", "data.literal", params={"value": _candidates(invalid=invalid_scalar)}),
            BlueprintV2Node(
                "associate",
                "data.collection_associate_nearest",
                params={
                    "metric": "absolute_y",
                    "anchor_y_path": "box.y",
                    "candidate_y_path": "box.y",
                    "max_distance": 16.0,
                    "unmatched_policy": "failure",
                    "reuse_candidates": False,
                    "max_scan": 8,
                    "max_results": 8,
                    "max_comparisons": 64,
                },
            ),
            BlueprintV2Node("first_pair", "data.collection_get", params={"index": 0, "out_of_bounds": "failure"}),
            BlueprintV2Node(
                "label",
                "data.object_get",
                params={"path": "anchor.text", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "set_label",
                "data.object_set",
                params={"key": "label", "duplicate_policy": "failure", "max_fields": 4},
            ),
            BlueprintV2Node(
                "value_text",
                "data.object_get",
                params={"path": "candidate.text", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "parse_value",
                "data.parse_scalar",
                params={
                    "target_type": "integer",
                    "trim_whitespace": True,
                    "empty_policy": "failure",
                    "invalid_policy": "failure",
                    "max_chars": 64,
                },
            ),
            BlueprintV2Node(
                "set_value",
                "data.object_set",
                params={"key": "value", "duplicate_policy": "failure", "max_fields": 4},
            ),
            BlueprintV2Node(
                "transform",
                "data.collection_transform_records",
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
            BlueprintV2Node("done", "core.log", params={"message": "B07 generic child complete"}),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "anchors", "success", "candidates", "exec_in"),
            BlueprintV2Edge("e1", "exec", "candidates", "success", "associate", "exec_in"),
            BlueprintV2Edge("d0", "data", "anchors", "value", "associate", "anchors"),
            BlueprintV2Edge("d1", "data", "candidates", "value", "associate", "candidates"),
            BlueprintV2Edge("e2", "exec", "associate", "success", "first_pair", "exec_in"),
            BlueprintV2Edge("d2", "data", "associate", "pairs", "first_pair", "collection"),
            BlueprintV2Edge("e3", "exec", "first_pair", "success", "label", "exec_in"),
            BlueprintV2Edge("d3", "data", "first_pair", "item", "label", "value"),
            BlueprintV2Edge("e4", "exec", "label", "success", "set_label", "exec_in"),
            BlueprintV2Edge("d4", "data", "label", "value", "set_label", "value"),
            BlueprintV2Edge("e5", "exec", "set_label", "success", "value_text", "exec_in"),
            BlueprintV2Edge("d5", "data", "first_pair", "item", "value_text", "value"),
            BlueprintV2Edge("e6", "exec", "value_text", "success", "parse_value", "exec_in"),
            BlueprintV2Edge("d6", "data", "value_text", "value", "parse_value", "value"),
            BlueprintV2Edge("e7", "exec", "parse_value", "success", "set_value", "exec_in"),
            BlueprintV2Edge("d7a", "data", "set_label", "object", "set_value", "object"),
            BlueprintV2Edge("d7b", "data", "parse_value", "value", "set_value", "value"),
            BlueprintV2Edge("e8", "exec", "set_value", "success", "transform", "exec_in"),
            BlueprintV2Edge("d8", "data", "associate", "pairs", "transform", "collection"),
            BlueprintV2Edge("e9", "exec", "transform", "success", "eligible", "exec_in"),
            BlueprintV2Edge("d9", "data", "transform", "records", "eligible", "collection"),
            BlueprintV2Edge("e10", "exec", "eligible", "success", "done", "exec_in"),
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id="interface.b07.generic.product_execution_child",
            definition_document_id=_CHILD_DOCUMENT_ID,
            revision_or_hash=_CHILD_REVISION,
            description=(
                "Generic observation-shaped association/parse/record/transform child. "
                "No game-specific semantics and no hidden producer."
            ),
            ports=[
                BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
                BlueprintInterfacePort("success", "Success", "output", "exec", "exec"),
                BlueprintInterfacePort("record", "Selected record", "output", "data", "any"),
                BlueprintInterfacePort("eligible_records", "Eligible records", "output", "data", "any"),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "anchors", "exec_in"),
                BlueprintInterfaceBinding("success", "done", "success"),
                BlueprintInterfaceBinding("record", "set_value", "object"),
                BlueprintInterfaceBinding("eligible_records", "eligible", "items"),
            ],
        ),
        meta={
            "b07_generic_product_execution": True,
            "subscription_first": True,
            "no_game_specific_semantics": True,
        },
    )


def _parent_project(*, pinned_revision: str = _CHILD_REVISION) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 Generic Product Execution Graduation",
        entry_node="start",
        settings={"max_steps": 256, "dry_run": True, "real_input": False},
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "record_value",
                "data.object_get",
                params={"path": "value", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "positive",
                "logic.compare",
                params={"operator": ">", "right": "0", "value_type": "number"},
            ),
            BlueprintV2Node("branch", "logic.branch"),
            BlueprintV2Node("done", "core.log", params={"message": "B07 generic product execution graduated"}),
            BlueprintV2Node("failed", "core.fail", params={"reason": "B07_GENERIC_PRODUCT_EXECUTION_FALSE_BRANCH"}),
        ],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="normalize_definition",
                path="generic_child.blueprint_v2.json",
                alias="Generic Observation Normalizer",
            )
        ],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="normalize",
                definition_ref="normalize_definition",
                resolved_definition_document_id=_CHILD_DOCUMENT_ID,
                pinned_interface_revision_or_hash=pinned_revision,
            )
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "normalize", "start"),
            BlueprintV2Edge("e1", "exec", "normalize", "success", "record_value", "exec_in"),
            BlueprintV2Edge("d0", "data", "normalize", "record", "record_value", "value"),
            BlueprintV2Edge("e2", "exec", "record_value", "success", "positive", "exec_in"),
            BlueprintV2Edge("d1", "data", "record_value", "value", "positive", "left_value"),
            BlueprintV2Edge("e3", "exec", "positive", "success", "branch", "exec_in"),
            BlueprintV2Edge("d2", "data", "positive", "result", "branch", "condition"),
            BlueprintV2Edge("e4", "exec", "branch", "true", "done", "exec_in"),
            BlueprintV2Edge("e5", "exec", "branch", "false", "failed", "exec_in"),
        ],
        meta={
            "b07_generic_product_execution": True,
            "canonical_subblueprint_only": True,
            "no_game_specific_semantics": True,
        },
    )


def _save_graph(tmp_path: Path, *, invalid_scalar: bool = False, pinned_revision: str = _CHILD_REVISION) -> tuple[Path, Path]:
    child_path = tmp_path / "generic_child.blueprint_v2.json"
    parent_path = tmp_path / "generic_parent.blueprint_v2.json"
    save_blueprint_v2(_child_project(invalid_scalar=invalid_scalar), child_path)
    save_blueprint_v2(_parent_project(pinned_revision=pinned_revision), parent_path)
    return parent_path, child_path


def _used_specs() -> tuple[str, ...]:
    specs = {node.spec for node in _child_project().nodes}
    specs.update(node.spec for node in _parent_project().nodes)
    return tuple(sorted(specs))


def test_b07_final_public_b06_facts_cover_the_exact_generic_graduation_graph() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_used_specs(),
        limit=128,
    )
    by_id = {item["spec_id"]: item for item in payload["candidates"]}
    assert set(by_id) == set(_used_specs())
    assert payload["projection_only"] is True
    assert payload["runtime_invoked"] is False
    assert payload["hidden_fallback"] is False
    for spec_id, candidate in by_id.items():
        assessment = candidate["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == [], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id

    assert "scalar_parse" in by_id["data.parse_scalar"]["capabilities"]
    assert "record_construction" in by_id["data.object_set"]["capabilities"]
    assert "bounded_collection_association" in by_id["data.collection_associate_nearest"]["capabilities"]
    assert "bounded_collection_transform" in by_id["data.collection_transform_records"]["capabilities"]


def test_b07_final_saved_blueprint_validator_and_standard_compiler_flatten_one_generic_runtimeplan(tmp_path: Path) -> None:
    parent_path, child_path = _save_graph(tmp_path)
    registry = default_registry()

    child_validation = validate_blueprint_v2(
        _child_project(),
        registry,
        source_path=child_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    parent_validation = validate_blueprint_v2(
        _parent_project(),
        registry,
        source_path=parent_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    assert child_validation.ok, child_validation.errors
    assert parent_validation.ok, parent_validation.errors

    plan = compile_blueprint_v2_to_runtime_plan(
        _parent_project(),
        registry,
        source_path=parent_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    assert plan.meta["canonical_hierarchical_unique_runner"] is True
    assert plan.meta["canonical_hierarchical_instance_count"] == 1
    assert all(node.spec != "subblueprint.call" for node in plan.nodes)

    requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ()

    record_value = plan.node_map()["record_value"]
    assert record_value.input_bindings["value"].source_node == "normalize/set_value"
    assert record_value.input_bindings["value"].source_port == "object"


def test_b07_final_canonical_product_materialization_runs_the_exact_saved_graph_through_one_runner(tmp_path: Path) -> None:
    parent_path, _ = _save_graph(tmp_path)
    requested_run_id = "run_b07_generic_product_execution_graduation"

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=parent_path,
            max_steps=256,
            skip_wait=True,
            requested_run_id=requested_run_id,
        ),
        services=RuntimeServiceBundle(),
    )

    receipt = outcome.receipt
    assert receipt.ok is True
    assert receipt.standard_compiler is True
    assert receipt.runner_started is True
    assert receipt.unique_runner is True
    assert receipt.second_runner is False
    assert receipt.run_id == requested_run_id
    assert receipt.runner_run_id == requested_run_id
    assert receipt.identity_match is True
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.run_id == requested_run_id
    assert outcome.product_run is not None

    record = outcome.result.data_outputs["normalize/set_value"]["object"]
    assert record == {"label": "alpha", "value": 50}
    records = outcome.result.data_outputs["normalize/transform"]["records"]
    assert [item["label"] for item in records] == ["alpha", "beta"]
    assert [item["value"] for item in records] == [50, 0]
    eligible = outcome.result.data_outputs["normalize/eligible"]["items"]
    assert len(eligible) == 1 and eligible[0]["label"] == "alpha"
    assert outcome.result.data_outputs["positive"]["result"] is True

    assert outcome.result.input_results == {}
    assert {str(item.get("run_id", "")) for item in outcome.runtime_events} == {requested_run_id}
    assert receipt.product_event_count >= 3

    # The default canonical product path intentionally uses essential projection:
    # detailed Runner events are not published into outcome.runtime_events unless
    # an external observer or detailed_view_projection is explicitly requested.
    assert receipt.runner_event_count == 0
    projection = outcome.service_diagnostics["canonical_event_projection_telemetry"]
    assert projection["external_runtime_event_observer_registered"] is False
    assert projection["runner_event_count"] == 0
    assert projection["runner_audit_event_count"] >= 2
    assert projection["bounded_audit_trace_enabled"] is True
    assert projection["bounded_audit_trace_detailed_stream_required"] is False

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    assert requirements["required_host_capabilities"] == []
    assert requirements["claim_count"] == 0


def test_b07_final_invalid_child_revision_fails_at_standard_compile_before_runner(tmp_path: Path) -> None:
    parent_path, _ = _save_graph(
        tmp_path,
        pinned_revision="sha256:b07-generic-product-execution-child-WRONG",
    )
    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=parent_path,
            max_steps=256,
            skip_wait=True,
            requested_run_id="run_b07_invalid_child_revision",
        ),
        services=RuntimeServiceBundle(),
    )
    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_COMPILE_FAILED
    assert outcome.receipt.runner_started is False
    assert outcome.result is None


def test_b07_final_invalid_runtime_scalar_fails_closed_inside_unique_runner(tmp_path: Path) -> None:
    parent_path, _ = _save_graph(tmp_path, invalid_scalar=True)
    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=parent_path,
            max_steps=256,
            skip_wait=True,
            requested_run_id="run_b07_invalid_runtime_scalar",
        ),
        services=RuntimeServiceBundle(),
    )
    assert outcome.receipt.ok is False
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is False
    assert "normalize/parse_value" in outcome.result.visited
    assert outcome.result.input_results == {}


def test_b07_final_graph_contains_no_game_specific_or_test_runtime_authority() -> None:
    projects = (_child_project(), _parent_project())
    specs = {node.spec for project in projects for node in project.nodes}
    assert not any(spec.startswith("test.") for spec in specs)
    serialized = "\n".join(
        str(project.to_dict()).lower()
        for project in projects
    )
    for forbidden in ("dnf", "deep_abyss", "warehouse", "character_select", "gameplay-specific"):
        assert forbidden not in serialized
