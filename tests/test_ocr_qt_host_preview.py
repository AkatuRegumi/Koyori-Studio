from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from automation_studio.runtime_adapters import OCRBackendRegistry, OCRBackendStatus
from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest, OCRBackendResult
from automation_studio.ui_qt.capture_service import CaptureResult
from automation_studio.ui_qt.ocr_service import OCRHostService
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel


class _QtPreviewAdapter:
    backend_id = "qt_preview_fake"
    label = "Qt Preview Fake"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(self.backend_id, self.label, True, "deterministic Qt preview adapter")

    def recognize(self, frame, request) -> OCRBackendResult:
        return OCRBackendResult(
            ok=True,
            text="preview ok",
            confidence=0.88,
            lines=["preview ok"],
            words=[{
                "text": "preview",
                "confidence": 0.88,
                "box": {
                    "x": frame.origin_x + 3,
                    "y": frame.origin_y + 4,
                    "width": 24,
                    "height": 10,
                    "coordinate_space": frame.coordinate_space,
                },
            }],
            boxes=[{
                "x": frame.origin_x + 3,
                "y": frame.origin_y + 4,
                "width": 24,
                "height": 10,
                "coordinate_space": frame.coordinate_space,
            }],
            backend_id=self.backend_id,
            detail=f"node={request.node_id}",
            raw={"error_code": ""},
        )


class _CaptureStub:
    def capture_from_source_resource(self, source_id, value, *, window_info=None):
        pixmap = QPixmap(80, 40)
        pixmap.fill(QColor("white"))
        return CaptureResult(
            ok=True,
            source_id=str(source_id),
            source_type=str(value.get("source_type", "screen_qt")),
            backend="screen_qt",
            final_backend="screen_qt",
            frame_id=7,
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            pixmap=pixmap,
            width=80,
            height=40,
            region=(10, 20, 80, 40),
            coordinate_space="screen",
        )


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _request() -> OCRBackendRequest:
    return OCRBackendRequest(
        node_id="ocr_read",
        backend_id="qt_preview_fake",
        languages=("eng",),
        region={"x": 10, "y": 20, "width": 80, "height": 40, "coordinate_space": "screen"},
        capture_source={"resource_id": "cap", "source_type": "screen_qt"},
        match_mode="non_empty",
        expected_text="",
        case_sensitive=False,
        min_confidence=0.0,
        max_chars=4096,
        params={},
    )


def test_ocr_host_service_builds_bounded_in_memory_preview() -> None:
    _app()
    service = OCRHostService(
        _CaptureStub(),
        registry=OCRBackendRegistry([_QtPreviewAdapter()]),
    )

    execution = service.execute_with_preview(_request())

    assert execution.ok is True
    assert execution.backend_result.text == "preview ok"
    assert execution.annotated_pixmap is not None
    assert execution.annotated_pixmap.isNull() is False
    raw = execution.backend_result.raw
    assert raw["image_persisted"] is False
    assert raw["blueprint_contains_image"] is False
    assert raw["runtime_plan_contains_image"] is False
    assert raw["bounded_frame"]["width"] == 80
    assert raw["bounded_frame"]["height"] == 40
    assert raw["bounded_frame"]["origin_x"] == 10
    assert raw["bounded_frame"]["origin_y"] == 20


def test_runtime_debug_ocr_gate_is_default_off_and_status_is_visible() -> None:
    _app()
    panel = RuntimeDebugPanel()
    try:
        assert panel.ocr_runtime_enabled() is False
        panel.set_ocr_backend_status(OCRBackendRegistry([_QtPreviewAdapter()]).manifest())
        assert "qt_preview_fake" in panel.ocr_backend_status_label.text()
        assert panel.ocr_runtime_enable_check.objectName() == "OCRRuntimeReadOnlyEnableCheck"
    finally:
        panel.deleteLater()
