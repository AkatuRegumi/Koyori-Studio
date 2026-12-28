from __future__ import annotations

from pathlib import Path

from automation_studio.ui_qt.resource_types import RESOURCE_TYPE_IDS, default_resource_value
from automation_studio.yolo_real_model_validation import (
    YOLO_MODEL_RESOURCE_PREFLIGHT_SCHEMA,
    YOLO_REAL_MODEL_VALIDATION_CONTRACT,
    inspect_yolo_model_resource,
    run_yolo_real_model_validation_self_test,
    validate_yolo_real_model_validation,
)

ROOT = Path(__file__).resolve().parents[1]


def test_yolo_real_model_validation_self_test_passes() -> None:
    result = run_yolo_real_model_validation_self_test()
    assert result.ok is True
    assert result.contract == YOLO_REAL_MODEL_VALIDATION_CONTRACT
    assert validate_yolo_real_model_validation(result) == []
    assert result.mode == "self_test"
    assert len(result.scenarios) == 5
    assert result.backend_result["ok"] is True
    assert result.backend_result["detections"][0]["class_id"] == 0
    assert result.recognition_result["schema_version"] == "recognition_result_v1"
    assert result.recognition_result["metadata"]["read_only_result"] is True


def test_yolo_model_resource_preflight_is_local_only_and_project_relative(tmp_path: Path) -> None:
    model = tmp_path / "models" / "demo.pt"
    model.parent.mkdir()
    model.write_bytes(b"model")

    class _Status:
        backend_id = "test"
        label = "Test"

        def probe(self):
            from automation_studio.runtime_adapters import YOLOBackendStatus
            return YOLOBackendStatus("test", "Test", True, "ready")

        def detect(self, frame, request):  # pragma: no cover - preflight only
            raise AssertionError

    from automation_studio.runtime_adapters import YOLOBackendRegistry

    result = inspect_yolo_model_resource(
        "models/demo.pt",
        backend_id="test",
        device="cpu",
        project_dir=tmp_path,
        registry=YOLOBackendRegistry([_Status()]),
    )
    assert result["schema_version"] == YOLO_MODEL_RESOURCE_PREFLIGHT_SCHEMA
    assert result["ready"] is True
    assert result["exists"] is True
    assert result["resolved_path"] == str(model)
    assert result["auto_download"] is False
    assert result["model_object_serialized"] is False


def test_yolo_model_is_a_first_class_project_resource_type() -> None:
    assert "yolo_model" in RESOURCE_TYPE_IDS
    value = default_resource_value("yolo_model")
    assert value == {
        "path": "",
        "backend_id": "auto",
        "device": "auto",
        "labels": [],
        "enabled": True,
    }


def test_resource_ui_contains_yolo_model_typed_fields_and_preflight() -> None:
    details = (ROOT / "automation_studio/ui_qt/panels/details_panel.py").read_text(encoding="utf-8")
    nodes = (ROOT / "automation_studio/nodes/builtin.py").read_text(encoding="utf-8")
    assert '"resource.yolo_model": "yolo_model"' in details
    assert "def _add_yolo_model_fields" in details
    assert "def _refresh_yolo_model_preflight" in details
    assert "inspect_yolo_model_resource" in details
    assert 'choices=["auto", "onnx_yolo", "ultralytics", "host"]' in nodes
