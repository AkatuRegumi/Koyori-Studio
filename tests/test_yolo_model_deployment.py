from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOBackendStatus
from automation_studio.yolo_model_deployment import (
    YOLO_MODEL_COMPATIBILITY_SCHEMA,
    YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA,
    YOLO_MODEL_PROMOTION_RECORD_SCHEMA,
    YOLO_MODEL_STABLE_POINTER_SCHEMA,
    YOLO_RUNTIME_CLOSURE_CONTRACT,
    build_deployment_profile,
    promote_deployment_profile,
    rollback_deployment_promotion,
    run_yolo_model_deployment,
    run_yolo_model_rollback,
    run_yolo_runtime_closure_self_test,
    validate_yolo_runtime_closure,
    write_deployment_profile,
)


class _AvailableAdapter:
    backend_id = "available"
    label = "Available Test Adapter"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            True,
            "ready",
            version="1.2.3",
            capabilities=("detect", "local_model_only"),
            devices=("auto", "cpu"),
        )

    def detect(self, frame, request):  # pragma: no cover - deployment profile never infers
        raise AssertionError((frame, request))


class _UnavailableAdapter:
    backend_id = "unavailable"
    label = "Unavailable Test Adapter"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            False,
            "test backend unavailable",
            devices=("auto", "cpu"),
            error_code="backend_unavailable",
        )

    def detect(self, frame, request):  # pragma: no cover - deployment preflight never infers
        raise AssertionError((frame, request))


def _profile(tmp_path: Path, name: str, payload: bytes, *, labels: list[str] | None = None):
    project_root = tmp_path / "project"
    model = project_root / "models" / name
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(payload)
    registry = YOLOBackendRegistry([_AvailableAdapter()])
    profile = build_deployment_profile(
        model_path=model,
        project_root=project_root,
        registry=registry,
        resource_id="detector",
        backend_id="available",
        device="cpu",
        labels=labels or ["target"],
    )
    return project_root, model, profile


def test_runtime_closure_self_test_contract() -> None:
    result = run_yolo_runtime_closure_self_test()
    assert result.ok is True
    assert result.contract == YOLO_RUNTIME_CLOSURE_CONTRACT
    assert len(result.scenarios) == 11
    assert validate_yolo_runtime_closure(result) == []
    names = {item.name for item in result.scenarios}
    assert "guarded_rollback_restores_previous_stable_profile" in names
    assert "training_workbench_remains_future_candidate" in names


def test_profile_is_reproducible_project_relative_and_metadata_only(tmp_path: Path) -> None:
    project_root, model, profile = _profile(tmp_path, "best.pt", b"model-v1", labels=["enemy", "boss", "enemy"])
    registry = YOLOBackendRegistry([_AvailableAdapter()])
    repeat = build_deployment_profile(
        model_path=model,
        project_root=project_root,
        registry=registry,
        resource_id="detector",
        backend_id="available",
        device="cpu",
        labels=["enemy", "boss"],
    )
    assert profile["schema_version"] == YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA
    assert profile["profile_id"] == repeat["profile_id"]
    assert profile["identity_sha256"] == repeat["identity_sha256"]
    assert profile["artifact"]["path"] == "models/best.pt"
    assert profile["artifact"]["path_mode"] == "project_relative"
    assert "resolved_path" not in profile["artifact"]
    assert profile["labels"] == ["enemy", "boss"]
    assert profile["model_file_copied"] is False
    assert profile["runtime_consumes_profile_directly"] is False


def test_compatibility_manifest_records_engine_and_safety_boundaries(tmp_path: Path) -> None:
    _root, _model, profile = _profile(tmp_path, "best.onnx", b"onnx-placeholder")
    compatibility = profile["compatibility"]
    assert compatibility["schema_version"] == YOLO_MODEL_COMPATIBILITY_SCHEMA
    assert compatibility["backend_resolved"] == "available"
    assert compatibility["backend_version"] == "1.2.3"
    assert compatibility["selected_device"] == "cpu"
    assert compatibility["runtime_compatible"] is True
    assert compatibility["checks"]["auto_download_disabled"] is True
    assert compatibility["checks"]["hard_timeout_not_claimed"] is True
    assert compatibility["real_inference_verified"] is False


def test_profile_store_is_immutable_and_collision_safe(tmp_path: Path) -> None:
    project_root, _model, profile = _profile(tmp_path, "best.pt", b"model-v1")
    store = project_root / ".automation_studio" / "yolo_deployments"
    path = write_deployment_profile(profile, store)
    assert write_deployment_profile(profile, store) == path
    changed = json.loads(json.dumps(profile))
    changed["labels"] = ["other"]
    with pytest.raises(ValueError, match="immutable deployment profile collision"):
        write_deployment_profile(changed, store)


def test_promotion_and_guarded_rollback_restore_previous_stable(tmp_path: Path) -> None:
    project_root, _model_a, profile_a = _profile(tmp_path, "a.pt", b"model-a")
    _project_root, _model_b, profile_b = _profile(tmp_path, "b.pt", b"model-b")
    store = project_root / ".automation_studio" / "yolo_deployments"
    path_a = write_deployment_profile(profile_a, store)
    pointer_path, promotion_a, pointer_a = promote_deployment_profile(path_a, store)
    assert pointer_a["schema_version"] == YOLO_MODEL_STABLE_POINTER_SCHEMA
    assert pointer_a["active_profile_id"] == profile_a["profile_id"]

    path_b = write_deployment_profile(profile_b, store)
    pointer_path_b, promotion_b, pointer_b = promote_deployment_profile(path_b, store)
    assert pointer_path_b == pointer_path
    assert pointer_b["active_profile_id"] == profile_b["profile_id"]
    promotion_payload = json.loads(promotion_b.read_text(encoding="utf-8"))
    assert promotion_payload["schema_version"] == YOLO_MODEL_PROMOTION_RECORD_SCHEMA
    assert promotion_payload["previous_stable"]["active_profile_id"] == profile_a["profile_id"]

    rollback_path, rollback_result = rollback_deployment_promotion(promotion_b, store)
    assert rollback_path.is_file()
    assert rollback_result["restored_profile_id"] == profile_a["profile_id"]
    restored = json.loads(pointer_path.read_text(encoding="utf-8"))
    assert restored["active_profile_id"] == profile_a["profile_id"]

    with pytest.raises(RuntimeError, match="stale rollback rejected"):
        rollback_deployment_promotion(promotion_b, store)
    assert promotion_a.is_file()


def test_missing_model_fails_closed(tmp_path: Path) -> None:
    registry = YOLOBackendRegistry([_AvailableAdapter()])
    with pytest.raises(FileNotFoundError):
        build_deployment_profile(
            model_path=tmp_path / "missing.pt",
            project_root=tmp_path,
            registry=registry,
        )

def test_explicit_deployment_blocks_promotion_when_runtime_incompatible(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    model = project_root / "models" / "candidate.pt"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"candidate")
    store = project_root / ".automation_studio" / "yolo_deployments"
    result = run_yolo_model_deployment(
        model_path=model,
        project_root=project_root,
        deployment_root=store,
        resource_id="detector",
        backend_id="unavailable",
        device="cpu",
        labels=("target",),
        confidence_threshold=0.25,
        iou_threshold=0.45,
        image_size=640,
        promote=True,
        registry=YOLOBackendRegistry([_UnavailableAdapter()]),
    )
    assert result.ok is False
    assert result.compatibility["runtime_compatible"] is False
    assert "compatibility_preflight" in result.errors
    assert "stable_profile_promotion_preflight" in result.errors
    assert result.promotion_record_path == ""
    assert not (store / "stable_model.json").exists()


def test_explicit_rollback_mode_restores_previous_pointer(tmp_path: Path) -> None:
    project_root, _model_a, profile_a = _profile(tmp_path, "stable.pt", b"stable")
    _project_root, _model_b, profile_b = _profile(tmp_path, "candidate.pt", b"candidate")
    store = project_root / ".automation_studio" / "yolo_deployments"
    path_a = write_deployment_profile(profile_a, store)
    pointer_path, _promotion_a, _pointer_a = promote_deployment_profile(path_a, store)
    path_b = write_deployment_profile(profile_b, store)
    _pointer_path, promotion_b, _pointer_b = promote_deployment_profile(path_b, store)

    result = run_yolo_model_rollback(promotion_path=promotion_b, deployment_root=store)
    assert result.ok is True
    assert result.mode == "explicit_rollback"
    assert result.rollback_result_path
    assert result.stable_pointer["active_profile_id"] == profile_a["profile_id"]
    current = json.loads(pointer_path.read_text(encoding="utf-8"))
    assert current["active_profile_id"] == profile_a["profile_id"]

