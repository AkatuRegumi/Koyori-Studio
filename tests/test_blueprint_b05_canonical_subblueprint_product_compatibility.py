from __future__ import annotations

from pathlib import Path

import pytest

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
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    ExecutionContextCompatibility,
    NodeSpec,
    PortSpec,
    RuntimeMapping,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult


_CHILD_DOCUMENT_ID = "definition.b05.composed_child"
_CHILD_REVISION = "sha256:b05-composed-child-v1"


def _composed_child() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B05 Composed Child",
        entry_node="set_value",
        nodes=[
            BlueprintV2Node(
                "set_value",
                "variable.set",
                position=Position(0, 0),
                params={
                    "name": "b05_child_value",
                    "value": "child-default",
                    "value_type": "string",
                },
            ),
            BlueprintV2Node(
                "ocr",
                "vision.ocr_read",
                position=Position(320, 0),
                params={
                    "backend_id": "auto",
                    "languages": "eng",
                    "match_mode": "contains",
                    "expected_text": "child-ocr",
                    "min_confidence": 0.5,
                    "coordinate_space": "screen",
                },
            ),
        ],
        edges=[
            BlueprintV2Edge(
                "set_to_ocr",
                "exec",
                "set_value",
                "success",
                "ocr",
                "exec_in",
            ),
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id="b05_composed_child_interface",
            definition_document_id=_CHILD_DOCUMENT_ID,
            revision_or_hash=_CHILD_REVISION,
            ports=[
                BlueprintInterfacePort(
                    "start", "Start", "input", "exec", "exec", required=True
                ),
                BlueprintInterfacePort(
                    "success", "Success", "output", "exec", "exec"
                ),
                BlueprintInterfacePort(
                    "failure", "Failure", "output", "exec", "exec"
                ),
                BlueprintInterfacePort(
                    "label",
                    "Label Override",
                    "input",
                    "data",
                    "string",
                    required=False,
                    default="child-default",
                ),
                BlueprintInterfacePort(
                    "region",
                    "OCR Region",
                    "input",
                    "resource",
                    "region",
                    required=True,
                ),
                BlueprintInterfacePort(
                    "label_out",
                    "Label Output",
                    "output",
                    "data",
                    "string",
                ),
                BlueprintInterfacePort(
                    "ocr_text",
                    "OCR Text",
                    "output",
                    "data",
                    "string",
                ),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "set_value", "exec_in"),
                BlueprintInterfaceBinding("success", "ocr", "success"),
                BlueprintInterfaceBinding("failure", "ocr", "failure"),
                BlueprintInterfaceBinding("label", "set_value", "value"),
                BlueprintInterfaceBinding("region", "ocr", "region"),
                BlueprintInterfaceBinding("label_out", "set_value", "value"),
                BlueprintInterfaceBinding("ocr_text", "ocr", "text"),
            ],
        ),
    )


def _parent_with_child() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B05 Parent",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "compare_label",
                "logic.compare",
                position=Position(720, 0),
                params={
                    "operator": "==",
                    "right": "parent-override",
                    "value_type": "string",
                },
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                position=Position(980, 0),
                params={"message": "B05 parent consumed child output"},
            ),
            BlueprintV2Node(
                "failed",
                "core.log",
                position=Position(720, 220),
                params={"message": "B05 child failed"},
            ),
        ],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="child_definition",
                path="b05_child.blueprint_v2.json",
                alias="B05 Child",
            )
        ],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="child",
                definition_ref="child_definition",
                resolved_definition_document_id=_CHILD_DOCUMENT_ID,
                pinned_interface_revision_or_hash=_CHILD_REVISION,
                parameter_overrides={"label": "parent-override"},
                resource_overrides={
                    "region": {
                        "x": 11,
                        "y": 22,
                        "width": 90,
                        "height": 30,
                        "coordinate_space": "screen",
                    }
                },
                position=Position(340, 0),
            )
        ],
        edges=[
            BlueprintV2Edge(
                "start_child", "exec", "start", "success", "child", "start"
            ),
            BlueprintV2Edge(
                "child_compare",
                "exec",
                "child",
                "success",
                "compare_label",
                "exec_in",
            ),
            BlueprintV2Edge(
                "child_failed",
                "exec",
                "child",
                "failure",
                "failed",
                "exec_in",
            ),
            BlueprintV2Edge(
                "child_label_compare",
                "data",
                "child",
                "label_out",
                "compare_label",
                "left_value",
            ),
            BlueprintV2Edge(
                "compare_done",
                "exec",
                "compare_label",
                "success",
                "done",
                "exec_in",
            ),
        ],
    )


def _equivalent_flat_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B05 Equivalent Flat",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "set_value",
                "variable.set",
                params={
                    "name": "b05_child_value",
                    "value": "parent-override",
                    "value_type": "string",
                },
            ),
            BlueprintV2Node(
                "region",
                "resource.region",
                params={
                    "x": 11,
                    "y": 22,
                    "width": 90,
                    "height": 30,
                    "space": "screen",
                },
            ),
            BlueprintV2Node(
                "ocr",
                "vision.ocr_read",
                params={
                    "backend_id": "auto",
                    "languages": "eng",
                    "match_mode": "contains",
                    "expected_text": "child-ocr",
                    "min_confidence": 0.5,
                    "coordinate_space": "screen",
                },
            ),
        ],
        edges=[
            BlueprintV2Edge("start_set", "exec", "start", "success", "set_value", "exec_in"),
            BlueprintV2Edge("set_ocr", "exec", "set_value", "success", "ocr", "exec_in"),
            BlueprintV2Edge("region_ocr", "resource", "region", "region", "ocr", "region"),
        ],
    )


class _RecordingOCRExecutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def __call__(self, request, node, plan) -> OCRBackendResult:
        self.calls.append(
            {
                "node_id": str(node.id),
                "region": dict(request.region or {}),
                "plan_id": id(plan),
            }
        )
        return OCRBackendResult(
            ok=True,
            text="child-ocr text",
            confidence=0.99,
            lines=["child-ocr text"],
            words=[],
            boxes=[],
            backend_id="b05_injected",
            detail="B05 deterministic injected product OCR",
        )


def _save_hierarchy(tmp_path: Path) -> tuple[Path, Path]:
    child_path = tmp_path / "b05_child.blueprint_v2.json"
    parent_path = tmp_path / "b05_parent.blueprint_v2.json"
    save_blueprint_v2(_composed_child(), child_path)
    save_blueprint_v2(_parent_with_child(), parent_path)
    return parent_path, child_path


def test_b05_flattened_child_keeps_data_and_resource_overrides_with_provenance(
    tmp_path: Path,
) -> None:
    parent_path, _ = _save_hierarchy(tmp_path)
    registry = default_registry()

    plan = compile_blueprint_v2_to_runtime_plan(
        _parent_with_child(),
        registry,
        source_path=parent_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    assert plan.meta["canonical_hierarchical_unique_runner"] is True
    assert plan.meta["canonical_hierarchical_instance_count"] == 1

    set_node = plan.node_map()["child/set_value"]
    assert set_node.params["value"] == "parent-override"
    assert set_node.provenance["instance_path"] == "child"
    assert set_node.provenance["definition_document_id"] == _CHILD_DOCUMENT_ID

    ocr_node = plan.node_map()["child/ocr"]
    region_binding = ocr_node.input_bindings["region"]
    region_resource = plan.resource_map()[region_binding.resource_id]
    assert region_resource.value["x"] == 11
    assert region_resource.value["y"] == 22
    assert region_resource.value["width"] == 90
    assert region_resource.value["height"] == 30
    assert region_resource.provenance["instance_path"] == "child"

    compare = plan.node_map()["compare_label"]
    left_binding = compare.input_bindings["left_value"]
    assert left_binding.source_node == "child/set_value"
    assert left_binding.source_port == "value"


def test_b05_host_requirement_aggregation_sees_child_once_and_matches_flat_graph(
    tmp_path: Path,
) -> None:
    parent_path, _ = _save_hierarchy(tmp_path)
    registry = default_registry()

    hierarchical = compile_blueprint_v2_to_runtime_plan(
        _parent_with_child(),
        registry,
        source_path=parent_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    flat = compile_blueprint_v2_to_runtime_plan(
        _equivalent_flat_project(),
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    hierarchical_requirements = runtime_plan_execution_context_requirements(
        hierarchical,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    flat_requirements = runtime_plan_execution_context_requirements(
        flat,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    assert hierarchical_requirements.required_host_capabilities == ("ocr_executor",)
    assert flat_requirements.required_host_capabilities == ("ocr_executor",)
    assert len(hierarchical_requirements.claims) == 1
    claim = hierarchical_requirements.claims[0]
    assert claim.capability == "ocr_executor"
    assert claim.node_id == "child/ocr"
    assert claim.provenance["instance_path"] == "child"
    assert claim.provenance["definition_document_id"] == _CHILD_DOCUMENT_ID


def test_b05_parent_consumes_child_output_and_product_uses_one_injected_host_service(
    tmp_path: Path,
) -> None:
    parent_path, _ = _save_hierarchy(tmp_path)
    executor = _RecordingOCRExecutor()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=parent_path),
        services=RuntimeServiceBundle(ocr_executor=executor),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True

    assert outcome.result.data_outputs["child/set_value"]["value"] == "parent-override"
    assert outcome.result.data_outputs["compare_label"]["result"] is True
    assert outcome.result.recognition_results["child/ocr"]["matched"] is True

    assert len(executor.calls) == 1
    assert executor.calls[0]["node_id"] == "child/ocr"
    region = executor.calls[0]["region"]
    # OCRBackendRequest intentionally carries canonical normalized geometry,
    # not only the raw resource override keys. Prove the override survived
    # flattening and that the derived geometry is internally consistent.
    assert region["x"] == 11
    assert region["y"] == 22
    assert region["width"] == 90
    assert region["height"] == 30
    assert region["coordinate_space"] == "screen"
    assert region["left"] == 11
    assert region["top"] == 22
    assert region["right"] == 101
    assert region["bottom"] == 52
    assert region["center_x"] == 56
    assert region["center_y"] == 37
    assert str(region.get("resource_id", "")).startswith("child/@override/")

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == ["ocr_executor"]
    assert requirements["claim_count"] == 1
    assert requirements["claims"][0]["node_id"] == "child/ocr"
    assert requirements["claims"][0]["provenance"]["instance_path"] == "child"
    assert admission["required_host_capabilities"] == ["ocr_executor"]
    assert admission["requirement_claim_count"] == 1
    assert "ocr_executor" in admission["available_host_capabilities"]

    ocr_summary = outcome.service_diagnostics["canonical_ocr_product"]
    assert ocr_summary["host_executor_injected"] is True
    assert ocr_summary["node_ids"] == ["child/ocr"]
    assert ocr_summary["second_runner"] is False


def test_b05_equivalent_flat_and_hierarchical_graphs_use_same_host_capability_set(
    tmp_path: Path,
) -> None:
    parent_path, _ = _save_hierarchy(tmp_path)
    flat_path = tmp_path / "b05_flat.blueprint_v2.json"
    save_blueprint_v2(_equivalent_flat_project(), flat_path)

    hierarchical_executor = _RecordingOCRExecutor()
    flat_executor = _RecordingOCRExecutor()

    hierarchical = run_canonical_product(
        CanonicalProductRunRequest(project_path=parent_path),
        services=RuntimeServiceBundle(ocr_executor=hierarchical_executor),
    )
    flat = run_canonical_product(
        CanonicalProductRunRequest(project_path=flat_path),
        services=RuntimeServiceBundle(ocr_executor=flat_executor),
    )

    assert hierarchical.receipt.ok is True
    assert flat.receipt.ok is True
    assert (
        hierarchical.service_diagnostics["node_execution_context_requirements"][
            "required_host_capabilities"
        ]
        == flat.service_diagnostics["node_execution_context_requirements"][
            "required_host_capabilities"
        ]
        == ["ocr_executor"]
    )
    assert len(hierarchical_executor.calls) == len(flat_executor.calls) == 1
    assert hierarchical.receipt.unique_runner is flat.receipt.unique_runner is True
    assert hierarchical.receipt.second_runner is flat.receipt.second_runner is False


def test_b05_child_execution_context_failure_is_enriched_with_instance_provenance(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    registry.register(
        NodeSpec(
            spec_id="test.b05.child_live_unsupported",
            label="B05 Child Unsupported",
            category="Test",
            inputs=[
                PortSpec("exec_in", "执行", "exec", "input", "exec"),
            ],
            outputs=[
                PortSpec("success", "成功", "exec", "output", "exec"),
                PortSpec("failure", "失败", "exec", "output", "exec"),
            ],
            capabilities=["no_screen_change"],
            role_tags=["test"],
            runtime=RuntimeMapping(op="noop", task_type="diagnostic"),
            execution_compatibility=ExecutionContextCompatibility(
                supported_contexts=(
                    EXECUTION_CONTEXT_CANONICAL_COMPILE,
                    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
                ),
                unsupported_contexts=(
                    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
                ),
                unsupported_reasons={
                    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT:
                        "B05_CHILD_LIVE_PRODUCT_UNSUPPORTED"
                },
            ),
        )
    )

    definition_id = "definition.b05.unsupported"
    revision = "sha256:b05-unsupported-v1"
    child = BlueprintV2Project(
        name="B05 Unsupported Child",
        entry_node="blocked",
        nodes=[
            BlueprintV2Node("blocked", "test.b05.child_live_unsupported")
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id="b05_unsupported_interface",
            definition_document_id=definition_id,
            revision_or_hash=revision,
            ports=[
                BlueprintInterfacePort(
                    "start", "Start", "input", "exec", "exec", required=True
                ),
                BlueprintInterfacePort(
                    "success", "Success", "output", "exec", "exec"
                ),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "blocked", "exec_in"),
                BlueprintInterfaceBinding("success", "blocked", "success"),
            ],
        ),
    )
    parent = BlueprintV2Project(
        name="B05 Unsupported Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start")],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="unsupported_definition",
                path="unsupported_child.blueprint_v2.json",
            )
        ],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="unsupported_child",
                definition_ref="unsupported_definition",
                resolved_definition_document_id=definition_id,
                pinned_interface_revision_or_hash=revision,
            )
        ],
        edges=[
            BlueprintV2Edge(
                "start_child",
                "exec",
                "start",
                "success",
                "unsupported_child",
                "start",
            )
        ],
    )

    child_path = tmp_path / "unsupported_child.blueprint_v2.json"
    parent_path = tmp_path / "unsupported_parent.blueprint_v2.json"
    save_blueprint_v2(child, child_path)
    save_blueprint_v2(parent, parent_path)

    with pytest.raises(RuntimePlanCompileError) as caught:
        compile_blueprint_v2_to_runtime_plan(
            parent,
            registry,
            source_path=parent_path,
            execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        )

    diagnostic = caught.value.diagnostics[0]
    assert diagnostic.code == "NODE_EXECUTION_CONTEXT_UNSUPPORTED"
    assert diagnostic.phase == "hierarchical_validation"
    assert diagnostic.instance_path == "unsupported_child"
    assert diagnostic.definition_document_id == definition_id
    assert diagnostic.source_node_id == "blocked"
    assert diagnostic.execution_context == EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    assert "B05_CHILD_LIVE_PRODUCT_UNSUPPORTED" in diagnostic.message
