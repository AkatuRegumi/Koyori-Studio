from __future__ import annotations

from pathlib import Path
import time

from automation_studio.blueprint_authoring_query import (
    query_blueprint_authoring_capabilities,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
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
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult


_SPEC = "target.from_structured_geometry"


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
        words = [
            {
                "text": "alpha",
                "confidence": 0.99,
                "box": {"x": 100, "y": 100, "width": 50, "height": 18},
            },
            {
                "text": "50",
                "confidence": 0.98,
                "box": {"x": 300, "y": 104, "width": 30, "height": 18},
            },
        ]
        return OCRBackendResult(
            ok=True,
            text="alpha 50",
            confidence=0.99,
            lines=["alpha 50"],
            words=words,
            boxes=[dict(item["box"]) for item in words],
            backend_id="g04b1_injected",
            detail="G04-B1 deterministic OCR",
            raw={
                "canonical_ocr_product_schema": "canonical_ocr_product_v0_2",
                "canonical_ocr_product_contract": "g04b1-canonical-lineage-fixture",
                "frame_manifest": {
                    "schema_version": "headless_frame_snapshot_v0_1",
                    "frame_id": 17,
                    "captured_at_monotonic": time.monotonic(),
                    "coordinate_space": "screen",
                    "metadata": {"window_generation": 1},
                },
            },
        )


def _ocr_structured_target_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 G04-B1 OCR Structured Geometry Target",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "region",
                "resource.region",
                params={
                    "x": 20,
                    "y": 30,
                    "width": 420,
                    "height": 280,
                    "space": "screen",
                },
            ),
            BlueprintV2Node(
                "ocr",
                "vision.ocr_read",
                params={
                    "backend_id": "auto",
                    "languages": "eng",
                    "match_mode": "non_empty",
                    "coordinate_space": "screen",
                },
            ),
            BlueprintV2Node(
                "first_word",
                "data.collection_get",
                params={"index": 0, "out_of_bounds": "failure"},
            ),
            BlueprintV2Node(
                "target",
                _SPEC,
                params={
                    "geometry_path": "box",
                    "geometry_kind": "box",
                    "anchor": "center",
                    "coordinate_space": "source",
                    "require_evidence": True,
                    "require_evidence_match": True,
                    "max_issue_source_frame_age_ms": 5000,
                    "source_label": "ocr_selected_word",
                },
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                params={"message": "structured geometry target constructed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "ocr", "exec_in"),
            BlueprintV2Edge("r0", "resource", "region", "region", "ocr", "region"),
            BlueprintV2Edge("e1", "exec", "ocr", "success", "first_word", "exec_in"),
            BlueprintV2Edge("d1", "data", "ocr", "words", "first_word", "collection"),
            BlueprintV2Edge("e2", "exec", "first_word", "success", "target", "exec_in"),
            BlueprintV2Edge("d2", "data", "first_word", "item", "target", "record"),
            BlueprintV2Edge("d3", "data", "ocr", "result", "target", "evidence"),
            BlueprintV2Edge("e3", "exec", "target", "success", "done", "exec_in"),
        ],
    )


def _source_without_evidence_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 G04-B1 Source Space Must Not Guess",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "record",
                "data.literal",
                params={
                    "value": {
                        "box": {
                            "x": 10,
                            "y": 20,
                            "width": 40,
                            "height": 20,
                        }
                    }
                },
            ),
            BlueprintV2Node(
                "target",
                _SPEC,
                params={
                    "geometry_path": "box",
                    "geometry_kind": "box",
                    "anchor": "center",
                    "coordinate_space": "source",
                    "require_evidence": False,
                },
            ),
            BlueprintV2Node(
                "expected_failure",
                "core.log",
                params={"message": "typed source-space failure observed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "record", "exec_in"),
            BlueprintV2Edge("e1", "exec", "record", "success", "target", "exec_in"),
            BlueprintV2Edge("d0", "data", "record", "value", "target", "record"),
            BlueprintV2Edge(
                "e2",
                "exec",
                "target",
                "failure",
                "expected_failure",
                "exec_in",
            ),
        ],
    )


def test_g04b1_b06_exposes_generic_structured_geometry_target_bridge() -> None:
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

    inputs = {item["name"]: item for item in candidate["inputs"]}
    assert inputs["record"]["port_type"] == "any"
    assert inputs["record"]["required"] is True
    assert inputs["evidence"]["port_type"] == "recognition_result"
    assert inputs["evidence"]["required"] is False

    outputs = {item["name"]: item for item in candidate["outputs"]}
    assert outputs["target"]["port_type"] == "action_target"

    params = {item["name"]: item for item in candidate["params"]}
    assert params["geometry_kind"]["choices"] == ["auto", "point", "box"]
    assert params["coordinate_space"]["choices"] == [
        "screen",
        "window_client",
        "capture",
        "region",
        "source",
    ]
    assert "structured_geometry_target_bridge" in candidate["capabilities"]
    assert "subscription_consumer_only" in candidate["capabilities"]


def test_g04b1_standard_compiler_keeps_runtime_record_and_evidence_bindings(
    tmp_path: Path,
) -> None:
    project = _ocr_structured_target_project()
    path = tmp_path / "g04b1_compile.blueprint_v2.json"
    save_blueprint_v2(project, path)

    registry = default_registry()
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        registry,
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    target = plan.node_map()["target"]
    assert target.op == "target_from_structured_geometry"
    assert target.input_bindings["record"].source_node == "first_word"
    assert target.input_bindings["record"].source_port == "item"
    assert target.input_bindings["evidence"].source_node == "ocr"
    assert target.input_bindings["evidence"].source_port == "result"

    requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ("ocr_executor",)
    assert len(requirements.claims) == 1
    assert requirements.claims[0].node_id == "ocr"
    assert requirements.claims[0].spec_id == "vision.ocr_read"


def test_g04b1_canonical_product_turns_selected_ocr_word_into_action_target_without_reacquisition(
    tmp_path: Path,
) -> None:
    path = tmp_path / "g04b1_product.blueprint_v2.json"
    save_blueprint_v2(_ocr_structured_target_project(), path)
    executor = _RecordingOCRExecutor()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=16,
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(ocr_executor=executor),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert len(executor.calls) == 1
    assert executor.calls[0]["node_id"] == "ocr"
    assert outcome.result.input_results == {}

    word = outcome.result.data_outputs["first_word"]["item"]
    assert word["text"] == "alpha"

    target = outcome.result.action_targets["target"]
    assert target["schema_version"] == "action_target_v1"
    assert target["x"] == 125
    assert target["y"] == 109
    assert target["coordinate_space"] == "screen"
    assert target["source_node"] == "first_word"
    assert target["source_port"] == "item"
    assert target["source_kind"] == "structured_geometry"

    metadata = target["metadata"]
    assert metadata["structured_geometry_path"] == "box"
    assert metadata["structured_geometry_kind"] == "box"
    assert metadata["structured_record_source_node"] == "first_word"
    assert metadata["structured_record_source_port"] == "item"
    assert metadata["evidence_attached"] is True
    assert metadata["evidence"]["result_type"] == "ocr"
    assert metadata["capture_source"] == metadata["evidence"]["capture_source"]
    assert metadata["source_region"] == metadata["evidence"]["source_region"]
    assert metadata["fresh"] is True
    assert metadata["frame_id"] == "17"
    assert metadata["source_frame_captured_at_monotonic"] > 0.0
    assert metadata["dispatch_final_admission"]["required"] is True
    assert metadata["dispatch_final_admission"]["max_source_frame_age_ms"] == 5000.0

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == ["ocr_executor"]
    assert admission["required_host_capabilities"] == ["ocr_executor"]
    assert "input_executor" not in admission["required_host_capabilities"]


def test_g04b1_source_coordinate_space_without_evidence_fails_typed_without_guessing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "g04b1_source_without_evidence.blueprint_v2.json"
    save_blueprint_v2(_source_without_evidence_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=16,
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert "target" not in outcome.result.action_targets

    failure = outcome.result.data_outputs["target"]
    assert failure["target"] is None
    assert (
        failure["error_code"]
        == "ACTION_TARGET_STRUCTURED_SOURCE_SPACE_REQUIRES_EVIDENCE"
    )
