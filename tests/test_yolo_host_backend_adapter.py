from __future__ import annotations

from pathlib import Path

from automation_studio.runtime_adapters import (
    YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
    YOLOBackendRegistry,
    YOLOBackendStatus,
    YOLOImageFrame,
)
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult
from automation_studio.yolo_host_backend_adapter import (
    run_yolo_host_backend_adapter_matrix,
    validate_yolo_host_backend_adapter,
)

ROOT = Path(__file__).resolve().parents[1]


class _Adapter:
    backend_id = "test"
    label = "Test"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus("test", "Test", True, "ready")

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        return YOLOBackendResult(
            ok=True,
            detections=[{
                "label": "cat",
                "class_id": 0,
                "confidence": 0.9,
                "box": {"x": 1, "y": 2, "width": 5, "height": 6},
                "coordinate_space": "region",
            }],
            backend_id="test",
            model_id=str(request.model.get("path", "")),
        )


def _request(model_path: str) -> YOLOBackendRequest:
    return YOLOBackendRequest(
        node_id="yolo",
        backend_id="test",
        model={"path": model_path},
        region={"x": 10, "y": 20, "width": 2, "height": 2, "coordinate_space": "screen"},
        capture_source={},
        confidence_threshold=0.25,
        iou_threshold=0.45,
        class_filter=(),
        max_detections=10,
        selection_mode="best_confidence",
        coordinate_space="screen",
    )


def test_yolo_host_backend_adapter_matrix_passes() -> None:
    result = run_yolo_host_backend_adapter_matrix()
    assert result.ok is True
    assert validate_yolo_host_backend_adapter(result) == []
    assert len(result.scenarios) == 10


def test_registry_requires_explicit_local_model_and_never_mock_falls_back(tmp_path: Path) -> None:
    model = tmp_path / "model.pt"
    model.write_bytes(b"placeholder")
    registry = YOLOBackendRegistry([_Adapter()])
    manifest = registry.manifest()
    assert manifest["contract"] == YOLO_HOST_BACKEND_ADAPTER_CONTRACT
    assert manifest["default_on"] is False
    assert manifest["persistent_task"] is False
    assert manifest["local_model_required"] is True
    assert manifest["auto_download"] is False
    assert manifest["hard_timeout_enforced"] is False
    assert manifest["available_backends"] == ["test"]

    frame = YOLOImageFrame(b"png", 2, 2, origin_x=10, origin_y=20)
    result = registry.execute("test", frame, _request(str(model)))
    assert result.ok is True
    assert result.detections[0]["class_id"] == 0
    assert result.raw["registry_contract"] == YOLO_HOST_BACKEND_ADAPTER_CONTRACT
    assert result.raw["image_persisted"] is False
    assert result.raw["model_object_serialized"] is False

    missing = registry.execute("test", frame, _request(str(tmp_path / "missing.pt")))
    assert missing.ok is False
    assert missing.raw["error_code"] == "model_not_found"
    assert missing.raw["auto_download"] is False


def test_qt_source_contains_explicit_yolo_gate_preview_and_capture_bridge() -> None:
    main_window = (ROOT / "automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    details = (ROOT / "automation_studio/ui_qt/panels/details_panel.py").read_text(encoding="utf-8")
    debug = (ROOT / "automation_studio/ui_qt/panels/runtime_debug_panel.py").read_text(encoding="utf-8")
    service = (ROOT / "automation_studio/ui_qt/yolo_service.py").read_text(encoding="utf-8")

    assert '"vision.yolo_detect"' in details
    assert "YOLORuntimeReadOnlyEnableCheck" in debug
    assert "preview_only_legacy_gate_retired" in debug
    assert "def yolo_runtime_enabled" in debug
    assert "def _execute_runtime_yolo_preview" in main_window
    assert "build_yolo_backend_request" in main_window
    assert "execute_with_preview" in main_window
    assert "CanonicalApplicationRunRequest" in main_window
    assert "reserve_canonical_application_run" in main_window
    assert "yolo_executor=" not in main_window
    assert "yolo_host_capture_region_bridge_v0_1" in service
    assert '"image_persisted": False' in service
    assert '"runtime_plan_contains_image": False' in service
    assert '"model_object_serialized": False' in service


def test_ultralytics_adapter_is_lazy_and_local_only() -> None:
    source = (ROOT / "automation_studio/runtime_adapters/yolo_backend_registry.py").read_text(encoding="utf-8")
    section = source[source.index("class UltralyticsYOLOAdapter:"):source.index("class YOLOBackendRegistry:")]
    init_body = section[section.index("def __init__"):section.index("def probe")]
    assert "importlib.util.find_spec" in section
    assert "from ultralytics import YOLO" not in init_body
    assert '"auto_download": False' in section
    assert '"temporary_input_retained": False' in section
    assert "OrderedDict" in source
