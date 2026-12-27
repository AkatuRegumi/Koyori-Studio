from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOBackendStatus
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult
from automation_studio.ui_qt.capture_service import CaptureResult
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from automation_studio.ui_qt.yolo_service import YOLOHostService


class _QtPreviewAdapter:
    backend_id = "qt_preview_fake"
    label = "Qt Preview Fake"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(self.backend_id, self.label, True, "deterministic Qt preview adapter")

    def detect(self, frame, request) -> YOLOBackendResult:
        return YOLOBackendResult(
            ok=True,
            detections=[{
                "label": "cat",
                "class_id": 0,
                "confidence": 0.88,
                "box": {"x": 3, "y": 4, "width": 24, "height": 10},
                "coordinate_space": "region",
            }],
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detail=f"node={request.node_id}",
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


def _request(model_path: str) -> YOLOBackendRequest:
    return YOLOBackendRequest(
        node_id="yolo_detect",
        backend_id="qt_preview_fake",
        model={"path": model_path},
        region={"x": 10, "y": 20, "width": 80, "height": 40, "coordinate_space": "screen"},
        capture_source={"resource_id": "cap", "source_type": "screen_qt"},
        confidence_threshold=0.25,
        iou_threshold=0.45,
        class_filter=(),
        max_detections=100,
        selection_mode="best_confidence",
        coordinate_space="screen",
        params={},
    )


def test_yolo_host_service_builds_bounded_in_memory_preview(tmp_path: Path) -> None:
    _app()
    model = tmp_path / "model.pt"
    model.write_bytes(b"placeholder")
    service = YOLOHostService(
        _CaptureStub(),
        registry=YOLOBackendRegistry([_QtPreviewAdapter()]),
    )

    execution = service.execute_with_preview(_request(str(model)))

    assert execution.ok is True
    assert len(execution.backend_result.detections) == 1
    assert execution.backend_result.detections[0]["class_id"] == 0
    assert execution.annotated_pixmap is not None
    assert execution.annotated_pixmap.isNull() is False
    raw = execution.backend_result.raw
    assert raw["image_persisted"] is False
    assert raw["blueprint_contains_image"] is False
    assert raw["runtime_plan_contains_image"] is False
    assert raw["model_object_serialized"] is False
    assert raw["bounded_frame"]["width"] == 80
    assert raw["bounded_frame"]["height"] == 40
    assert raw["bounded_frame"]["origin_x"] == 10
    assert raw["bounded_frame"]["origin_y"] == 20


def test_runtime_debug_yolo_gate_is_default_off_and_status_is_visible() -> None:
    _app()
    panel = RuntimeDebugPanel()
    try:
        assert panel.yolo_runtime_enabled() is False
        panel.set_yolo_backend_status(YOLOBackendRegistry([_QtPreviewAdapter()]).manifest())
        assert "qt_preview_fake" in panel.yolo_backend_status_label.text()
        assert panel.yolo_runtime_enable_check.objectName() == "YOLORuntimeReadOnlyEnableCheck"
    finally:
        panel.deleteLater()
