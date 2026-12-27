from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
from automation_studio.runtime_adapters import OCRBackendRegistry, OCRBackendStatus
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from automation_studio.runtime_plan.structured_data_runtime import (
    DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED,
    DATA_ASSOCIATION_COORDINATE_INVALID,
    DATA_ASSOCIATION_NO_MATCH,
    STRUCTURED_DATA_RUNTIME_CONTRACT,
    execute_structured_data_operation,
)


class _G03OCRAdapter:
    backend_id = "rapidocr"
    label = "G03 deterministic OCR adapter"

    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            True,
            "G03 deterministic backend",
            capabilities=("text", "words", "boxes"),
            languages=("eng",),
        )

    def recognize(self, frame, request) -> OCRBackendResult:
        self.calls += 1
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
            {
                "text": "beta",
                "confidence": 0.97,
                "box": {"x": 100, "y": 200, "width": 45, "height": 18},
            },
            {
                "text": "0",
                "confidence": 0.96,
                "box": {"x": 300, "y": 198, "width": 20, "height": 18},
            },
        ]
        return OCRBackendResult(
            ok=True,
            text="alpha\n50\nbeta\n0",
            confidence=0.975,
            lines=[item["text"] for item in words],
            words=words,
            boxes=[dict(item["box"]) for item in words],
            backend_id=self.backend_id,
            detail="G03 deterministic OCR rows",
            raw={"error_code": ""},
        )


@dataclass
class _CaptureResult:
    ok: bool
    captured: bool
    frame: FrameSnapshot | None
    synthetic_fallback: bool = False
    error: str = ""
    warning: str = ""


class _G03CaptureProvider:
    provider_id = "g03_authoritative_capture"

    def __init__(self) -> None:
        self.calls: list[tuple[int, int, int, int]] = []

    @property
    def import_error(self) -> str:
        return ""

    def is_available(self) -> bool:
        return True

    def capture_frame(self, *, region, frame_id: int = 1):
        x, y, width, height = tuple(int(item) for item in region)
        self.calls.append((x, y, width, height))
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bytes((255, 255, 255, 255)) * width * height,
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            timestamp="2026-09-25T09:30:00.000+00:00",
            source=self.provider_id,
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(x, y, width, height),
            metadata={
                "test_double": True,
                "synthetic": False,
                "subscription_first_authoritative_source": True,
            },
        )
        return _CaptureResult(ok=True, captured=True, frame=frame)


def _services():
    capture = _G03CaptureProvider()
    adapter = _G03OCRAdapter()
    return (
        RuntimeServiceBundle(
            ocr_backend_registry=OCRBackendRegistry([adapter]),
            ocr_capture_provider=capture,
        ),
        capture,
        adapter,
    )


def _association_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 GAP-02 G03 One OCR Two Columns Association",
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
                "left",
                "data.collection_filter",
                params={
                    "field_path": "box.x",
                    "operator": "lt",
                    "expected_value": 200,
                    "max_scan": 16,
                    "max_results": 8,
                },
            ),
            BlueprintV2Node(
                "right",
                "data.collection_filter",
                params={
                    "field_path": "box.x",
                    "operator": "gte",
                    "expected_value": 200,
                    "max_scan": 16,
                    "max_results": 8,
                },
            ),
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
            BlueprintV2Node(
                "first_pair",
                "data.collection_get",
                params={"index": 0, "out_of_bounds": "failure"},
            ),
            BlueprintV2Node(
                "label",
                "data.object_get",
                params={"path": "anchor.text", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "set_label",
                "data.object_set",
                params={
                    "key": "label",
                    "duplicate_policy": "failure",
                    "max_fields": 4,
                },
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
                    "max_chars": 32,
                },
            ),
            BlueprintV2Node(
                "set_value",
                "data.object_set",
                params={
                    "key": "value",
                    "duplicate_policy": "failure",
                    "max_fields": 4,
                },
            ),
            BlueprintV2Node(
                "done",
                "core.log",
                params={"message": "G03 associated record constructed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "ocr", "exec_in"),
            BlueprintV2Edge("r0", "resource", "region", "region", "ocr", "region"),
            BlueprintV2Edge("e1", "exec", "ocr", "success", "left", "exec_in"),
            BlueprintV2Edge("d1a", "data", "ocr", "words", "left", "collection"),
            BlueprintV2Edge("e2", "exec", "left", "success", "right", "exec_in"),
            BlueprintV2Edge("d1b", "data", "ocr", "words", "right", "collection"),
            BlueprintV2Edge("e3", "exec", "right", "success", "associate", "exec_in"),
            BlueprintV2Edge("d2a", "data", "left", "items", "associate", "anchors"),
            BlueprintV2Edge("d2b", "data", "right", "items", "associate", "candidates"),
            BlueprintV2Edge("e4", "exec", "associate", "success", "first_pair", "exec_in"),
            BlueprintV2Edge("d3", "data", "associate", "pairs", "first_pair", "collection"),
            BlueprintV2Edge("e5", "exec", "first_pair", "success", "label", "exec_in"),
            BlueprintV2Edge("d4a", "data", "first_pair", "item", "label", "value"),
            BlueprintV2Edge("e6", "exec", "label", "success", "set_label", "exec_in"),
            BlueprintV2Edge("d4b", "data", "label", "value", "set_label", "value"),
            BlueprintV2Edge("e7", "exec", "set_label", "success", "value_text", "exec_in"),
            BlueprintV2Edge("d5", "data", "first_pair", "item", "value_text", "value"),
            BlueprintV2Edge("e8", "exec", "value_text", "success", "parse_value", "exec_in"),
            BlueprintV2Edge("d6", "data", "value_text", "value", "parse_value", "value"),
            BlueprintV2Edge("e9", "exec", "parse_value", "success", "set_value", "exec_in"),
            BlueprintV2Edge("d7a", "data", "set_label", "object", "set_value", "object"),
            BlueprintV2Edge("d7b", "data", "parse_value", "value", "set_value", "value"),
            BlueprintV2Edge("e10", "exec", "set_value", "success", "done", "exec_in"),
        ],
    )


def test_g03_authorability_evidence_selects_spatial_nearest_not_zip_or_group() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=("data.collection_associate_nearest",),
        limit=16,
    )
    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assessment = candidate["context_assessment"]

    assert assessment["status"] == "supported"
    assert assessment["admissible"] is True
    assert assessment["required_host_capabilities"] == []
    assert "bounded_collection_association" in candidate["capabilities"]
    assert "nearest_spatial_association" in candidate["capabilities"]
    assert "subscription_consumer_only" in candidate["capabilities"]
    assert candidate["resource_bindings"] == []

    inputs = {item["name"]: item for item in candidate["inputs"]}
    assert inputs["anchors"]["required"] is True
    assert inputs["candidates"]["required"] is True

    params = {item["name"]: item for item in candidate["params"]}
    assert params["metric"]["choices"] == [
        "absolute_y",
        "absolute_x",
        "euclidean",
    ]
    assert params["unmatched_policy"]["choices"] == ["failure", "skip"]


def test_g03_nearest_association_is_bounded_deterministic_and_preserves_records() -> None:
    anchors = [
        {"id": "a", "box": {"x": 10, "y": 100}},
        {"id": "b", "box": {"x": 10, "y": 200}},
    ]
    candidates = [
        {"value": 50, "box": {"x": 300, "y": 104}},
        {"value": 0, "box": {"x": 300, "y": 198}},
    ]

    result = execute_structured_data_operation(
        "data_collection_associate_nearest",
        value=anchors,
        secondary_value=candidates,
        secondary_is_bound=True,
        params={
            "metric": "absolute_y",
            "anchor_y_path": "box.y",
            "candidate_y_path": "box.y",
            "max_distance": 16,
            "max_scan": 8,
            "max_results": 8,
            "max_comparisons": 32,
            "reuse_candidates": False,
            "unmatched_policy": "failure",
        },
    )
    assert result.ok is True
    assert result.outputs["count"] == 2
    assert result.outputs["unmatched_count"] == 0
    assert result.outputs["pairs"][0]["anchor"]["id"] == "a"
    assert result.outputs["pairs"][0]["candidate"]["value"] == 50
    assert result.outputs["pairs"][0]["distance"] == 4.0
    assert result.outputs["pairs"][1]["anchor"]["id"] == "b"
    assert result.outputs["pairs"][1]["candidate"]["value"] == 0
    assert result.outputs["pairs"][1]["distance"] == 2.0

    # Copies preserve upstream record/provenance payloads without mutating them.
    result.outputs["pairs"][0]["anchor"]["id"] = "changed"
    assert anchors[0]["id"] == "a"


def test_g03_ties_are_stable_and_candidates_are_unique_by_default() -> None:
    anchors = [
        {"id": "a", "box": {"y": 100}},
        {"id": "b", "box": {"y": 103}},
    ]
    candidates = [
        {"id": "first", "box": {"y": 101}},
        {"id": "second", "box": {"y": 99}},
    ]
    result = execute_structured_data_operation(
        "data_collection_associate_nearest",
        value=anchors,
        secondary_value=candidates,
        secondary_is_bound=True,
        params={
            "metric": "absolute_y",
            "anchor_y_path": "box.y",
            "candidate_y_path": "box.y",
            "max_distance": 10,
            "max_scan": 8,
            "max_results": 8,
            "max_comparisons": 32,
            "reuse_candidates": False,
        },
    )
    assert result.ok is True
    # Both first candidates are distance 1 from anchor a; original order wins.
    assert result.outputs["pairs"][0]["candidate"]["id"] == "first"
    assert result.outputs["pairs"][1]["candidate"]["id"] == "second"


def test_g03_unmatched_coordinate_and_comparison_limits_fail_closed() -> None:
    unmatched = execute_structured_data_operation(
        "data_collection_associate_nearest",
        value=[{"box": {"y": 0}}],
        secondary_value=[{"box": {"y": 100}}],
        secondary_is_bound=True,
        params={
            "metric": "absolute_y",
            "anchor_y_path": "box.y",
            "candidate_y_path": "box.y",
            "max_distance": 10,
            "unmatched_policy": "failure",
        },
    )
    assert unmatched.ok is False
    assert unmatched.error_code == DATA_ASSOCIATION_NO_MATCH

    missing_coordinate = execute_structured_data_operation(
        "data_collection_associate_nearest",
        value=[{"box": {}}],
        secondary_value=[{"box": {"y": 2}}],
        secondary_is_bound=True,
        params={
            "metric": "absolute_y",
            "anchor_y_path": "box.y",
            "candidate_y_path": "box.y",
            "max_distance": 10,
        },
    )
    assert missing_coordinate.ok is False
    assert missing_coordinate.error_code == DATA_ASSOCIATION_COORDINATE_INVALID

    comparison_bound = execute_structured_data_operation(
        "data_collection_associate_nearest",
        value=[{"box": {"y": 0}}, {"box": {"y": 10}}],
        secondary_value=[{"box": {"y": 1}}, {"box": {"y": 11}}],
        secondary_is_bound=True,
        params={
            "metric": "absolute_y",
            "anchor_y_path": "box.y",
            "candidate_y_path": "box.y",
            "max_distance": 100,
            "max_comparisons": 1,
            "reuse_candidates": True,
        },
    )
    assert comparison_bound.ok is False
    assert comparison_bound.error_code == DATA_ASSOCIATION_COMPARISON_LIMIT_EXCEEDED


def test_g03_standard_compile_requires_only_upstream_ocr_host_capability(
    tmp_path: Path,
) -> None:
    project = _association_project()
    path = tmp_path / "g03_association.blueprint_v2.json"
    save_blueprint_v2(project, path)
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    associate = plan.node_map()["associate"]
    assert associate.op == "data_collection_associate_nearest"
    assert associate.input_bindings["anchors"].source_node == "left"
    assert associate.input_bindings["candidates"].source_node == "right"

    requirements = runtime_plan_execution_context_requirements(
        plan,
        default_registry(),
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ("ocr_executor",)
    assert len(requirements.claims) == 1
    assert requirements.claims[0].node_id == "ocr"
    assert requirements.claims[0].spec_id == "vision.ocr_read"


def test_g03_one_ocr_result_fans_out_to_two_consumers_then_associates_and_builds_record(
    tmp_path: Path,
) -> None:
    path = tmp_path / "g03_product.blueprint_v2.json"
    save_blueprint_v2(_association_project(), path)
    services, capture, adapter = _services()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=services,
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True

    associated = outcome.result.data_outputs["associate"]
    assert associated["count"] == 2
    assert associated["pairs"][0]["anchor"]["text"] == "alpha"
    assert associated["pairs"][0]["candidate"]["text"] == "50"
    assert associated["pairs"][1]["anchor"]["text"] == "beta"
    assert associated["pairs"][1]["candidate"]["text"] == "0"

    # G01 + G02 remain composable after the association step.
    assert outcome.result.data_outputs["parse_value"]["value"] == 50
    assert outcome.result.data_outputs["set_value"]["object"] == {
        "label": "alpha",
        "value": 50,
    }
    assert outcome.result.data_outputs["associate"]["structured_data_contract"] == (
        STRUCTURED_DATA_RUNTIME_CONTRACT
    )
    assert outcome.result.input_results == {}

    # Subscription-first / Single Authoritative Producer:
    # the one OCR words result fans out to both filters. No consumer reacquires it.
    assert capture.calls == [(20, 30, 420, 280)]
    assert adapter.calls == 1
    diagnostic = outcome.service_diagnostics["canonical_ocr_product"]
    assert diagnostic["capture_count"] == 1
    assert diagnostic["backend_call_count"] == 1

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    assert requirements["required_host_capabilities"] == ["ocr_executor"]
    assert requirements["claim_count"] == 1
