from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from automation_studio.isolated_yolo_inference import (
    INFERENCE_REQUEST_SCHEMA,
    INFERENCE_RESULT_MARKER,
    INFERENCE_RESULT_SCHEMA,
    IsolatedUltralyticsYOLOAdapter,
    isolated_yolo_inference_authority_facts,
)
from automation_studio.runtime_adapters import YOLOImageFrame
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest


def _request(model: Path, sha: str) -> YOLOBackendRequest:
    return YOLOBackendRequest(
        node_id="test",
        backend_id="ultralytics",
        model={"path": str(model), "sha256": sha, "device": "0"},
        region={"x": 0, "y": 0, "width": 20, "height": 10, "coordinate_space": "image"},
        capture_source={"source_type": "annotation_project_frame"},
        confidence_threshold=0.01,
        iou_threshold=0.45,
        class_filter=(),
        max_detections=10,
        selection_mode="first",
        coordinate_space="image",
    )


def test_isolated_inference_protocol_and_bounded_environment(tmp_path: Path, monkeypatch) -> None:
    import hashlib

    repo = tmp_path / "repo"
    worker_dir = repo / "training_workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / "ultralytics_yolo_infer_worker.py").write_text("# fake\n", encoding="utf-8")
    training_python = repo / "python.exe"
    training_python.write_bytes(b"python")
    model = tmp_path / "best.pt"
    model.write_bytes(b"model")
    sha = hashlib.sha256(model.read_bytes()).hexdigest()

    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    monkeypatch.setenv("AUTOMATION_STUDIO_SECRET_SHOULD_NOT_LEAK", "secret")
    seen = {}

    def fake_run(*args, **kwargs):
        seen["request"] = json.loads(kwargs["input"])
        seen["env"] = dict(kwargs["env"])
        payload = {
            "schema": INFERENCE_RESULT_SCHEMA,
            "ok": True,
            "detections": [{"class_id": 0, "label": "target", "confidence": 0.7, "box": {"x": 1, "y": 2, "width": 3, "height": 4}}],
            "metadata": {"cuda_available": True, "device": "0"},
        }
        return subprocess.CompletedProcess(args=args, returncode=0, stdout=INFERENCE_RESULT_MARKER + json.dumps(payload) + "\n", stderr="worker phase\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    adapter = IsolatedUltralyticsYOLOAdapter(training_python=training_python, project_root=repo)
    result = adapter.detect(
        YOLOImageFrame(png_bytes=b"PNG", width=20, height=10, frame_id="f1", coordinate_space="image"),
        _request(model, sha),
    )
    assert result.ok is True
    assert len(result.detections) == 1
    assert seen["request"]["schema"] == INFERENCE_REQUEST_SCHEMA
    assert seen["request"]["model_sha256"] == sha
    assert seen["env"]["PROCESSOR_ARCHITECTURE"] == "AMD64"
    assert "AUTOMATION_STUDIO_SECRET_SHOULD_NOT_LEAK" not in seen["env"]
    assert result.raw["model_hash_verified"] is True
    assert result.raw["worker_metadata"]["cuda_available"] is True


def test_isolated_inference_rejects_changed_model_before_worker(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    worker_dir = repo / "training_workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / "ultralytics_yolo_infer_worker.py").write_text("# fake\n", encoding="utf-8")
    training_python = repo / "python.exe"
    training_python.write_bytes(b"python")
    model = tmp_path / "best.pt"
    model.write_bytes(b"changed")

    def should_not_run(*args, **kwargs):
        raise AssertionError("worker must not run on model hash mismatch")

    monkeypatch.setattr(subprocess, "run", should_not_run)
    adapter = IsolatedUltralyticsYOLOAdapter(training_python=training_python, project_root=repo)
    result = adapter.detect(
        YOLOImageFrame(png_bytes=b"PNG", width=20, height=10, frame_id="f1"),
        _request(model, "0" * 64),
    )
    assert result.ok is False
    assert "model_hash_mismatch" in result.detail


def test_model_prelabeling_default_uses_isolated_worker_source(tmp_path: Path) -> None:
    from automation_studio.model_prelabeling import ModelPrelabelingSession
    from automation_studio.runtime_adapters import OnnxRuntimeYOLOAdapter
    from tests.test_layer5e_yolo_prelabeling import _make_session

    store, _, model_path, model_id, _ = _make_session(tmp_path)
    registry = ModelPrelabelingSession(store.root, model_path, model_id).backend_registry
    assert registry.backend_ids() == ["onnx_yolo", "ultralytics"]
    assert isinstance(registry.resolve("ultralytics")[0], IsolatedUltralyticsYOLOAdapter)
    assert isinstance(registry.resolve("onnx_yolo")[0], OnnxRuntimeYOLOAdapter)
    source = (Path(__file__).resolve().parents[1] / "automation_studio" / "model_prelabeling.py").read_text(encoding="utf-8")
    assert '"sha256": model.artifact_sha256' in source


def test_real_roundtrip_authority_is_data_side_only() -> None:
    facts = isolated_yolo_inference_authority_facts()
    assert facts["training_workbench_sidecar"] is True
    assert facts["separate_python_environment"] is True
    assert facts["local_model_only"] is True
    assert facts["model_hash_verified"] is True
    assert facts["proposal_only"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_approval_authority"] is False
    assert facts["automatic_model_promotion"] is False


def test_roundtrip_bats_exist_and_use_latest_training_output() -> None:
    root = Path(__file__).resolve().parents[1]
    run_bat = (root / "scripts" / "run_layer5h_real_model_roundtrip_keep_open.bat").read_text(encoding="utf-8")
    ui_bat = (root / "scripts" / "start_layer5h_real_model_roundtrip_review_keep_open.bat").read_text(encoding="utf-8")
    assert "layer5h_real_model_roundtrip" in run_bat
    assert "latest completed DRAFT ModelResource" in run_bat
    assert "layer5h_real_model_roundtrip_review" in ui_bat
