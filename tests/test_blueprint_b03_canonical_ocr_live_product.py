from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
from automation_studio.canonical_ocr_product import (
    CANONICAL_OCR_BACKEND_UNAVAILABLE,
    CANONICAL_OCR_CAPTURE_UNAVAILABLE,
    CANONICAL_OCR_PRODUCT_CONTRACT,
    frame_snapshot_to_png_bytes,
)
from automation_studio.canonical_product_run_service import (
    PRODUCT_RUN_MATERIALIZATION_FAILED,
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    assess_node_execution_context,
    default_registry,
)
from automation_studio.runtime_adapters import (
    OCRBackendRegistry,
    OCRBackendStatus,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult


class _AvailableOCRAdapter:
    backend_id = "rapidocr"
    label = "B03 Fake RapidOCR"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            True,
            "deterministic B03 host backend",
            capabilities=("text", "boxes"),
            languages=("eng",),
        )

    def recognize(self, frame, request) -> OCRBackendResult:
        assert frame.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert frame.origin_x == int(request.region["x"])
        assert frame.origin_y == int(request.region["y"])
        return OCRBackendResult(
            ok=True,
            text="Automation Studio canonical OCR",
            confidence=0.97,
            lines=["Automation Studio canonical OCR"],
            words=[],
            boxes=[],
            backend_id=self.backend_id,
            detail="B03 deterministic success",
            raw={"error_code": ""},
        )


class _UnavailableOCRAdapter(_AvailableOCRAdapter):
    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            False,
            "B03 backend intentionally unavailable",
            error_code="backend_unavailable",
        )


@dataclass
class _CaptureResult:
    ok: bool
    captured: bool
    frame: FrameSnapshot | None
    synthetic_fallback: bool = False
    error: str = ""
    warning: str = ""


class _FakeRealCaptureProvider:
    provider_id = "b03_fake_real_capture"

    def __init__(self, *, available: bool = True) -> None:
        self.available = bool(available)
        self.calls: list[tuple[int, int, int, int]] = []

    @property
    def import_error(self) -> str:
        return "" if self.available else "B03 fake capture unavailable"

    def is_available(self) -> bool:
        return self.available

    def capture_frame(self, *, region, frame_id: int = 1):
        if not self.available:
            return _CaptureResult(
                ok=False,
                captured=False,
                frame=None,
                error="B03 fake capture unavailable",
            )
        x, y, width, height = tuple(int(item) for item in region)
        self.calls.append((x, y, width, height))
        # Opaque white BGRA. This is deterministic product-host test evidence,
        # not an OCR mock result or a product synthetic-capture fallback.
        data = bytes((255, 255, 255, 255)) * width * height
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=data,
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            timestamp="2026-09-25T00:00:00.000+00:00",
            source="b03_fake_real_capture",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(x, y, width, height),
            metadata={
                "test_double": True,
                "synthetic": False,
                "no_qt_capture_service": True,
            },
        )
        return _CaptureResult(ok=True, captured=True, frame=frame)


def _root_ocr_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B03 Root OCR Product",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "region",
                "resource.region",
                position=Position(0, 180),
                params={
                    "x": 10,
                    "y": 20,
                    "width": 96,
                    "height": 32,
                    "space": "screen",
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
                    "expected_text": "Automation",
                    "min_confidence": 0.5,
                    "coordinate_space": "screen",
                },
            ),
            BlueprintV2Node(
                "ok",
                "core.log",
                position=Position(680, -80),
                params={"message": "ocr ok"},
            ),
            BlueprintV2Node(
                "miss",
                "core.log",
                position=Position(680, 120),
                params={"message": "ocr miss"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start", "exec", "start", "success", "ocr", "exec_in"),
            BlueprintV2Edge("e_region", "resource", "region", "region", "ocr", "region"),
            BlueprintV2Edge("e_ok", "exec", "ocr", "success", "ok", "exec_in"),
            BlueprintV2Edge("e_miss", "exec", "ocr", "failure", "miss", "exec_in"),
        ],
    )


def _ocr_child_definition() -> BlueprintV2Project:
    document_id = "definition.b03.ocr"
    revision = "sha256:b03-ocr-interface-v1"
    return BlueprintV2Project(
        name="B03 OCR Child",
        entry_node="ocr",
        nodes=[
            BlueprintV2Node(
                "region",
                "resource.region",
                position=Position(-220, 180),
                params={
                    "x": 40,
                    "y": 50,
                    "width": 80,
                    "height": 28,
                    "space": "screen",
                },
            ),
            BlueprintV2Node(
                "ocr",
                "vision.ocr_read",
                position=Position(80, 0),
                params={
                    "backend_id": "auto",
                    "languages": "eng",
                    "match_mode": "contains",
                    "expected_text": "Automation",
                    "min_confidence": 0.5,
                    "coordinate_space": "screen",
                },
            ),
        ],
        edges=[
            BlueprintV2Edge("e_region", "resource", "region", "region", "ocr", "region"),
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id="b03_ocr_child_interface",
            definition_document_id=document_id,
            revision_or_hash=revision,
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
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "ocr", "exec_in"),
                BlueprintInterfaceBinding("success", "ocr", "success"),
                BlueprintInterfaceBinding("failure", "ocr", "failure"),
            ],
        ),
    )


def _ocr_parent_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B03 OCR Parent",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "ok",
                "core.log",
                position=Position(700, -80),
                params={"message": "child ocr ok"},
            ),
            BlueprintV2Node(
                "miss",
                "core.log",
                position=Position(700, 120),
                params={"message": "child ocr miss"},
            ),
        ],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="ocr_child_definition",
                path="ocr_child.blueprint_v2.json",
                alias="OCR Child",
            )
        ],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="ocr_child",
                definition_ref="ocr_child_definition",
                resolved_definition_document_id="definition.b03.ocr",
                pinned_interface_revision_or_hash="sha256:b03-ocr-interface-v1",
                position=Position(320, 0),
            )
        ],
        edges=[
            BlueprintV2Edge(
                "e_start_child", "exec", "start", "success", "ocr_child", "start"
            ),
            BlueprintV2Edge(
                "e_child_ok", "exec", "ocr_child", "success", "ok", "exec_in"
            ),
            BlueprintV2Edge(
                "e_child_miss",
                "exec",
                "ocr_child",
                "failure",
                "miss",
                "exec_in",
            ),
        ],
    )


def _services(*, available_backend: bool = True, available_capture: bool = True):
    adapter = _AvailableOCRAdapter() if available_backend else _UnavailableOCRAdapter()
    return RuntimeServiceBundle(
        ocr_backend_registry=OCRBackendRegistry([adapter]),
        ocr_capture_provider=_FakeRealCaptureProvider(
            available=available_capture
        ),
    )


def test_b03_ocr_nodespec_is_now_live_product_supported_via_ocr_executor() -> None:
    assessment = assess_node_execution_context(
        default_registry().get("vision.ocr_read"),
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert assessment.admissible is True
    assert assessment.required_host_capabilities == ("ocr_executor",)


def test_b03_frame_snapshot_png_encoder_is_qt_free_and_valid_signature() -> None:
    frame = FrameSnapshot(
        width=2,
        height=1,
        pixel_format="bgra8",
        data=bytes((0, 0, 255, 255, 0, 255, 0, 255)),
        bytes_per_line=8,
    )
    png = frame_snapshot_to_png_bytes(frame)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_b03_root_ocr_runs_through_canonical_product_host_and_unique_runner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "root_ocr.blueprint_v2.json"
    save_blueprint_v2(_root_ocr_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    result = outcome.result
    assert result is not None
    assert result.ok is True
    assert result.recognition_results["ocr"]["matched"] is True
    assert result.recognition_results["ocr"]["text"].startswith("Automation Studio")
    assert result.ocr_runtime["runtime_enabled"] is True
    assert result.ocr_runtime["backend_injected"] is True
    assert result.ocr_runtime["backend_calls"] == 1
    assert result.ocr_runtime["read_only_results"] is True
    assert result.ocr_runtime["real_input_enabled"] is False
    assert result.ocr_runtime["persistent_backend_task"] is False
    assert result.ocr_runtime["diagnostics_schema"] == "ocr_runtime_diagnostics_v0_1"
    assert result.input_results == {}

    diagnostic = outcome.service_diagnostics["canonical_ocr_product"]
    assert diagnostic["contract"] == CANONICAL_OCR_PRODUCT_CONTRACT
    assert diagnostic["capture_count"] == 1
    assert diagnostic["backend_call_count"] == 1
    assert diagnostic["mock_fallback"] is False
    assert diagnostic["qt_capture_service"] is False
    assert diagnostic["persistent_task"] is False
    assert diagnostic["second_runner"] is False


def test_b03_unavailable_backend_fails_typed_before_runner(tmp_path: Path) -> None:
    path = tmp_path / "missing_backend.blueprint_v2.json"
    save_blueprint_v2(_root_ocr_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(available_backend=False),
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == CANONICAL_OCR_BACKEND_UNAVAILABLE
    )


def test_b03_unavailable_capture_fails_typed_before_runner(tmp_path: Path) -> None:
    path = tmp_path / "missing_capture.blueprint_v2.json"
    save_blueprint_v2(_root_ocr_project(), path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(available_capture=False),
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == CANONICAL_OCR_CAPTURE_UNAVAILABLE
    )


def test_b03_canonical_subblueprint_ocr_uses_same_flat_product_service(
    tmp_path: Path,
) -> None:
    child_path = tmp_path / "ocr_child.blueprint_v2.json"
    parent_path = tmp_path / "ocr_parent.blueprint_v2.json"
    save_blueprint_v2(_ocr_child_definition(), child_path)
    save_blueprint_v2(_ocr_parent_project(), parent_path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=parent_path),
        services=_services(),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    result = outcome.result
    assert result is not None and result.ok is True
    assert "ocr_child/ocr" in result.recognition_results
    recognition = result.recognition_results["ocr_child/ocr"]
    assert recognition["matched"] is True
    assert recognition["text"].startswith("Automation Studio")
    assert result.ocr_runtime["backend_calls"] == 1

    diagnostic = outcome.service_diagnostics["canonical_ocr_product"]
    assert diagnostic["node_ids"] == ["ocr_child/ocr"]
    assert diagnostic["backend_call_count"] == 1
    assert diagnostic["second_runner"] is False


def test_b03_canonical_ocr_prepares_backend_before_capturing_frame(tmp_path: Path) -> None:
    events: list[str] = []

    class _PreparingOCRAdapter(_AvailableOCRAdapter):
        def prepare(self, *, width: int = 320, height: int = 48) -> tuple[bool, str]:
            events.append("prepare")
            return True, ""

        def recognize(self, frame, request) -> OCRBackendResult:
            events.append("recognize")
            return super().recognize(frame, request)

    class _TrackingCaptureProvider(_FakeRealCaptureProvider):
        def capture_frame(self, *, region, frame_id: int = 1):
            events.append("capture")
            return super().capture_frame(region=region, frame_id=frame_id)

    project = _root_ocr_project()
    project.nodes.append(
        BlueprintV2Node(
            "ocr_second",
            "vision.ocr_read",
            position=Position(500, 0),
            params=dict(project.node_map()["ocr"].params),
        )
    )
    project.edges = [
        edge for edge in project.edges if not (edge.src_node == "ocr" and edge.dst_node == "ok")
    ] + [
        BlueprintV2Edge("e_region_2", "resource", "region", "region", "ocr_second", "region"),
        BlueprintV2Edge("e_ocr_2", "exec", "ocr", "success", "ocr_second", "exec_in"),
        BlueprintV2Edge("e_ok_2", "exec", "ocr_second", "success", "ok", "exec_in"),
    ]
    path = tmp_path / "prepare_before_capture.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=RuntimeServiceBundle(
            ocr_backend_registry=OCRBackendRegistry([_PreparingOCRAdapter()]),
            ocr_capture_provider=_TrackingCaptureProvider(),
        ),
    )

    assert outcome.receipt.ok is True
    assert events == ["prepare", "capture", "recognize", "capture", "recognize"]


def test_b03_product_ocr_source_has_no_qt_or_manual_preview_authority() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "canonical_ocr_product.py"
    ).read_text(encoding="utf-8")

    assert "automation_studio.ui_qt" not in source
    assert "CaptureService" not in source
    assert "QPixmap" not in source
    assert "QImage" not in source
    assert "execute_with_preview" not in source
    assert "build_synthetic_screen_frame" not in source
    assert "run_minimal_runtime_plan(" not in source
