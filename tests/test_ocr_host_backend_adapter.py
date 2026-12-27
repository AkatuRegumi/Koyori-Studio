from __future__ import annotations

from pathlib import Path

from automation_studio.ocr_host_backend_adapter import (
    run_ocr_host_backend_adapter_matrix,
    validate_ocr_host_backend_adapter,
)
from automation_studio.runtime_adapters import (
    OCR_HOST_BACKEND_ADAPTER_CONTRACT,
    OCRBackendRegistry,
    OCRBackendStatus,
    OCRImageFrame,
)
from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest, OCRBackendResult

ROOT = Path(__file__).resolve().parents[1]


class _Adapter:
    backend_id = "test"
    label = "Test"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus("test", "Test", True, "ready")

    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        return OCRBackendResult(
            ok=True,
            text="hello",
            confidence=0.9,
            lines=["hello"],
            boxes=[{"x": frame.origin_x, "y": frame.origin_y, "width": 5, "height": 5}],
            backend_id="test",
        )


def _request() -> OCRBackendRequest:
    return OCRBackendRequest(
        node_id="ocr",
        backend_id="test",
        languages=("eng",),
        region={"x": 10, "y": 20, "width": 2, "height": 2, "coordinate_space": "screen"},
        capture_source={},
        match_mode="non_empty",
        expected_text="",
        case_sensitive=False,
        min_confidence=0.0,
        max_chars=32,
    )


def test_ocr_host_backend_adapter_matrix_passes() -> None:
    result = run_ocr_host_backend_adapter_matrix()
    assert result.ok is True
    assert validate_ocr_host_backend_adapter(result) == []
    assert len(result.scenarios) == 8


def test_registry_is_explicit_and_never_uses_mock_fallback() -> None:
    registry = OCRBackendRegistry([_Adapter()])
    manifest = registry.manifest()
    assert manifest["contract"] == OCR_HOST_BACKEND_ADAPTER_CONTRACT
    assert manifest["default_on"] is False
    assert manifest["persistent_task"] is False
    assert manifest["available_backends"] == ["test"]

    frame = OCRImageFrame(b"png", 2, 2, origin_x=10, origin_y=20)
    result = registry.execute("test", frame, _request())
    assert result.ok is True
    assert result.text == "hello"
    assert result.raw["registry_contract"] == OCR_HOST_BACKEND_ADAPTER_CONTRACT

    missing = registry.execute("missing", frame, _request())
    assert missing.ok is False
    assert missing.raw["error_code"] == "backend_unavailable"


def test_qt_source_contains_explicit_ocr_gate_preview_and_capture_bridge() -> None:
    main_window = (ROOT / "automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    details = (ROOT / "automation_studio/ui_qt/panels/details_panel.py").read_text(encoding="utf-8")
    debug = (ROOT / "automation_studio/ui_qt/panels/runtime_debug_panel.py").read_text(encoding="utf-8")
    service = (ROOT / "automation_studio/ui_qt/ocr_service.py").read_text(encoding="utf-8")

    assert '"vision.ocr_read"' in details
    assert "OCRRuntimeReadOnlyEnableCheck" in debug
    assert "preview_only_legacy_gate_retired" in debug
    assert "def ocr_runtime_enabled" in debug
    assert "def _execute_runtime_ocr_preview" in main_window
    assert "build_ocr_backend_request" in main_window
    assert "execute_with_preview" in main_window
    assert "CanonicalApplicationRunRequest" in main_window
    assert "reserve_canonical_application_run" in main_window
    assert "ocr_executor=" not in main_window
    assert "ocr_host_capture_region_bridge_v0_1" in service
    assert '"image_persisted": False' in service
    assert '"runtime_plan_contains_image": False' in service


def test_tesseract_adapter_declares_no_retained_temp_input() -> None:
    source = (ROOT / "automation_studio/runtime_adapters/ocr_backend_registry.py").read_text(encoding="utf-8")
    assert '"temporary_input_retained": False' in source
    assert "CREATE_NO_WINDOW" in source
    assert "PROGRAMFILES" in source


def test_rapidocr_adapter_is_lazy_at_ui_startup() -> None:
    source = (ROOT / "automation_studio/runtime_adapters/ocr_backend_registry.py").read_text(encoding="utf-8")
    rapid = source[source.index("class RapidOCROnnxAdapter:"):source.index("class OCRBackendRegistry:")]
    assert "importlib.util.find_spec" in rapid
    init_body = rapid[rapid.index("def __init__"):rapid.index("def _detect_provider")]
    assert "RapidOCR()" not in init_body
    assert "lazy_on_first_recognize" in rapid
