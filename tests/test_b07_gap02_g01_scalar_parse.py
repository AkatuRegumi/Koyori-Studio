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
    DATA_PARSE_DEFAULT_INVALID,
    DATA_PARSE_EMPTY,
    DATA_PARSE_INVALID,
    DATA_PARSE_TEXT_TOO_LONG,
    STRUCTURED_DATA_RUNTIME_CONTRACT,
    execute_structured_data_operation,
)


class _G01OCRAdapter:
    backend_id = "rapidocr"
    label = "G01 deterministic OCR adapter"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            True,
            "G01 deterministic backend",
            capabilities=("text",),
            languages=("eng",),
        )

    def recognize(self, frame, request) -> OCRBackendResult:
        assert frame.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        return OCRBackendResult(
            ok=True,
            text=" 1234 ",
            confidence=0.99,
            lines=[" 1234 "],
            words=[],
            boxes=[],
            backend_id=self.backend_id,
            detail="G01 deterministic OCR text",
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


class _G01CaptureProvider:
    provider_id = "g01_authoritative_capture"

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
            timestamp="2026-09-25T08:30:00.000+00:00",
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


def _services() -> tuple[RuntimeServiceBundle, _G01CaptureProvider]:
    capture = _G01CaptureProvider()
    return (
        RuntimeServiceBundle(
            ocr_backend_registry=OCRBackendRegistry([_G01OCRAdapter()]),
            ocr_capture_provider=capture,
        ),
        capture,
    )


def _ocr_parse_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 GAP-02 G01 OCR Scalar Parse",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "region",
                "resource.region",
                params={
                    "x": 10,
                    "y": 20,
                    "width": 80,
                    "height": 24,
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
                "parse",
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
                "done",
                "core.log",
                params={"message": "G01 parsed OCR text"},
            ),
            BlueprintV2Node(
                "failed",
                "core.fail",
                params={"reason": "G01_PARSE_FAILED"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "ocr", "exec_in"),
            BlueprintV2Edge("r0", "resource", "region", "region", "ocr", "region"),
            BlueprintV2Edge("e1", "exec", "ocr", "success", "parse", "exec_in"),
            BlueprintV2Edge("d1", "data", "ocr", "text", "parse", "value"),
            BlueprintV2Edge("e2", "exec", "parse", "success", "done", "exec_in"),
            BlueprintV2Edge("e3", "exec", "parse", "failure", "failed", "exec_in"),
        ],
    )


def test_g01_nodespec_is_b06_discoverable_host_free_and_data_only() -> None:
    registry = default_registry()
    payload = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=("data.parse_scalar",),
        limit=16,
    )
    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assessment = candidate["context_assessment"]
    assert assessment["status"] == "supported"
    assert assessment["admissible"] is True
    assert assessment["required_host_capabilities"] == []
    assert assessment["missing_host_capabilities"] == []

    assert "scalar_parse" in candidate["capabilities"]
    assert "runtime_value_transform" in candidate["capabilities"]
    assert "subscription_consumer_only" in candidate["capabilities"]
    assert STRUCTURED_DATA_RUNTIME_CONTRACT in candidate["capabilities"]

    assert {item["name"] for item in candidate["inputs"]} == {"exec_in", "value"}
    assert candidate["resource_bindings"] == []
    params = {item["name"]: item for item in candidate["params"]}
    assert params["target_type"]["choices"] == [
        "string",
        "integer",
        "float",
        "boolean",
    ]
    assert params["empty_policy"]["choices"] == ["failure", "default"]
    assert params["invalid_policy"]["choices"] == ["failure", "default"]


def test_g01_parse_modes_are_explicit_locale_neutral_and_deterministic() -> None:
    integer = execute_structured_data_operation(
        "data_parse_scalar",
        value="  +1234  ",
        params={"target_type": "integer", "trim_whitespace": True},
    )
    assert integer.ok is True
    assert integer.outputs["value"] == 1234
    assert integer.outputs["parsed_type"] == "integer"
    assert integer.outputs["used_default"] is False

    floating = execute_structured_data_operation(
        "data_parse_scalar",
        value="-1.25e2",
        params={"target_type": "float"},
    )
    assert floating.ok is True
    assert floating.outputs["value"] == -125.0

    boolean_true = execute_structured_data_operation(
        "data_parse_scalar",
        value=" TRUE ",
        params={"target_type": "boolean", "trim_whitespace": True},
    )
    assert boolean_true.ok is True
    assert boolean_true.outputs["value"] is True

    boolean_invalid = execute_structured_data_operation(
        "data_parse_scalar",
        value="yes",
        params={"target_type": "boolean"},
    )
    assert boolean_invalid.ok is False
    assert boolean_invalid.error_code == DATA_PARSE_INVALID

    locale_guess_forbidden = execute_structured_data_operation(
        "data_parse_scalar",
        value="1,234",
        params={"target_type": "integer"},
    )
    assert locale_guess_forbidden.ok is False
    assert locale_guess_forbidden.error_code == DATA_PARSE_INVALID


def test_g01_empty_invalid_and_default_policies_are_explicit() -> None:
    empty = execute_structured_data_operation(
        "data_parse_scalar",
        value="   ",
        params={
            "target_type": "integer",
            "trim_whitespace": True,
            "empty_policy": "failure",
        },
    )
    assert empty.ok is False
    assert empty.error_code == DATA_PARSE_EMPTY

    defaulted = execute_structured_data_operation(
        "data_parse_scalar",
        value="not-an-int",
        params={
            "target_type": "integer",
            "invalid_policy": "default",
            "default_value": "42",
        },
    )
    assert defaulted.ok is True
    assert defaulted.outputs["value"] == 42
    assert defaulted.outputs["used_default"] is True
    assert defaulted.outputs["fallback_reason"] == "invalid"

    invalid_default = execute_structured_data_operation(
        "data_parse_scalar",
        value="not-an-int",
        params={
            "target_type": "integer",
            "invalid_policy": "default",
            "default_value": "also-bad",
        },
    )
    assert invalid_default.ok is False
    assert invalid_default.error_code == DATA_PARSE_DEFAULT_INVALID

    too_long = execute_structured_data_operation(
        "data_parse_scalar",
        value="12345",
        params={"target_type": "integer", "max_chars": 4},
    )
    assert too_long.ok is False
    assert too_long.error_code == DATA_PARSE_TEXT_TOO_LONG


def test_g01_standard_compile_binds_ocr_text_to_parse_without_new_resource_authority(
    tmp_path: Path,
) -> None:
    project = _ocr_parse_project()
    path = tmp_path / "g01_ocr_parse.blueprint_v2.json"
    save_blueprint_v2(project, path)

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    parse = plan.node_map()["parse"]
    assert parse.op == "data_parse_scalar"
    assert parse.input_bindings["value"].source_node == "ocr"
    assert parse.input_bindings["value"].source_port == "text"

    requirements = runtime_plan_execution_context_requirements(
        plan,
        default_registry(),
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ("ocr_executor",)
    assert len(requirements.claims) == 1
    assert requirements.claims[0].node_id == "ocr"
    assert requirements.claims[0].spec_id == "vision.ocr_read"
    assert requirements.claims[0].capability == "ocr_executor"


def test_g01_canonical_product_consumes_one_ocr_result_without_reacquisition(
    tmp_path: Path,
) -> None:
    project = _ocr_parse_project()
    path = tmp_path / "g01_live_product.blueprint_v2.json"
    save_blueprint_v2(project, path)
    services, capture = _services()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=services,
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.visited == ["start", "ocr", "parse", "done"]

    parsed = outcome.result.data_outputs["parse"]
    assert parsed["value"] == 1234
    assert parsed["parsed_type"] == "integer"
    assert parsed["used_default"] is False
    assert parsed["real_input"] is False
    assert parsed["structured_data_contract"] == STRUCTURED_DATA_RUNTIME_CONTRACT
    assert outcome.result.input_results == {}

    # Subscription-first redline: parsing consumes the already-published OCR text.
    # It must not create another capture/OCR producer.
    assert capture.calls == [(10, 20, 80, 24)]
    diagnostic = outcome.service_diagnostics["canonical_ocr_product"]
    assert diagnostic["capture_count"] == 1
    assert diagnostic["backend_call_count"] == 1
    assert diagnostic["second_runner"] is False

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    assert requirements["required_host_capabilities"] == ["ocr_executor"]
    assert requirements["claim_count"] == 1
