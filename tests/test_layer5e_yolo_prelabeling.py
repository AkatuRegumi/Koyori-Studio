from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.model_prelabeling import (
    MODEL_PRELABEL_CONTRACT,
    ModelPrelabelingError,
    ModelPrelabelingSession,
    PrelabelParameters,
    model_prelabeling_authority_facts,
    resolve_prelabel_model,
)
from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOBackendStatus
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, SplitConfig


class FakePrelabelAdapter:
    backend_id = "fake_prelabel"
    label = "Fake Prelabel"

    def probe(self):
        return YOLOBackendStatus(self.backend_id, self.label, True, "deterministic", capabilities=("detect",))

    def detect(self, frame, request):
        index = int(frame.metadata.get("sequence_index", 0)) if isinstance(frame.metadata, dict) else 0
        # The session does not provide sequence_index; derive a stable offset from frame id instead.
        suffix = int(hashlib.sha256(frame.frame_id.encode()).hexdigest()[:2], 16) % 4
        return YOLOBackendResult(
            ok=True,
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detections=[
                {
                    "label": "target",
                    "class_id": 0,
                    "confidence": 0.95,
                    "box": {"x": 20 + suffix, "y": 22, "width": 30, "height": 24},
                    "coordinate_space": "region",
                },
                {
                    "label": "ignored_model_class",
                    "class_id": 9,
                    "confidence": 0.91,
                    "box": {"x": 80, "y": 30, "width": 20, "height": 18},
                    "coordinate_space": "region",
                },
            ],
        )


def _write_frames(root: Path, count: int = 4) -> Path:
    import cv2
    import numpy as np

    src = root / "src"
    src.mkdir(parents=True, exist_ok=True)
    for idx in range(count):
        image = np.zeros((100, 140, 3), dtype=np.uint8)
        image[:] = (20, 30, 40)
        image[22:46, 20 + idx:50 + idx] = (30, 180, 220)
        ok, encoded = cv2.imencode(".bmp", image)
        assert ok
        (src / f"f{idx:02d}.bmp").write_bytes(encoded.tobytes())
    return src


def _write_model_blueprint(root: Path, *, status: str = "draft", corrupt_hash: bool = False) -> tuple[Path, str]:
    model_dir = root / "model_fixture"
    model_dir.mkdir(parents=True, exist_ok=True)
    artifact = model_dir / "models" / "fixture.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"layer5e-deterministic-model-artifact")
    sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
    if corrupt_hash:
        sha = "0" * 64
    resource_id = "model_resource:layer5e_fixture"
    project = BlueprintV2Project(
        name="Layer5E ModelResource Fixture",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:layer5e_fixture",
                resource_type="model_resource",
                name="Layer5E YOLO Fixture",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": resource_id,
                    "model_role": "global_perception",
                    "scope": {"project_id": "layer5e_fixture"},
                    "approval_status": status,
                    "approval_source": "manual" if status == "approved" else "",
                    "resource_revision": "rev-0001",
                    "compatible_observer_types": ["yolo_detect"],
                    "artifact_descriptor": {
                        "kind": "yolo_local_artifact_v0_1",
                        "path": "models/fixture.pt",
                        "sha256": sha,
                        "backend_id": "fake_prelabel",
                        "device": "cpu",
                        "class_map": {"0": 0},
                    },
                },
            )
        ],
    )
    path = model_dir / "model_resource.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path, resource_id


def _make_session(tmp_path: Path):
    project_root = tmp_path / "dataset"
    store = AnnotationProjectStore(project_root)
    project = store.create(
        project_id="layer5e.test",
        display_name="Layer5E Test",
        classes=["target", "danger"],
        split=SplitConfig(seed="layer5e", train=0.8, val=0.1, test=0.1),
    )
    imported = store.import_image_folder(_write_frames(tmp_path), expected_revision=project.revision)
    model_path, model_resource_id = _write_model_blueprint(tmp_path)
    session = ModelPrelabelingSession(
        project_root,
        model_path,
        model_resource_id,
        backend_registry=YOLOBackendRegistry([FakePrelabelAdapter()]),
    )
    return store, imported.project, model_path, model_resource_id, session


def test_model_resource_is_explicit_hash_pinned_and_training_allows_draft(tmp_path: Path) -> None:
    path, resource_id = _write_model_blueprint(tmp_path, status="draft")
    model = resolve_prelabel_model(path, resource_id)
    assert model.model_resource_id == resource_id
    assert model.approval_status == "draft"
    assert model.backend_id == "fake_prelabel"
    assert model.class_map == {0: 0}
    assert model.artifact_path.is_file()


def test_rejected_or_deprecated_model_resource_is_fail_closed(tmp_path: Path) -> None:
    for status in ("rejected", "deprecated"):
        path, resource_id = _write_model_blueprint(tmp_path / status, status=status)
        with pytest.raises(ModelPrelabelingError, match="MODEL_PRELABEL_MODEL_RESOURCE_STATUS_FORBIDDEN"):
            resolve_prelabel_model(path, resource_id)


def test_model_artifact_hash_mismatch_is_fail_closed(tmp_path: Path) -> None:
    path, resource_id = _write_model_blueprint(tmp_path, corrupt_hash=True)
    with pytest.raises(ModelPrelabelingError, match="MODEL_PRELABEL_ARTIFACT_HASH_MISMATCH"):
        resolve_prelabel_model(path, resource_id)


def test_generation_is_proposal_only_and_unmapped_model_classes_are_ignored(tmp_path: Path) -> None:
    store, project, _path, _rid, session = _make_session(tmp_path)
    before = store.load()
    batch = session.generate(parameters=PrelabelParameters(max_frames=3, high_confidence=0.9))
    assert batch.contract == MODEL_PRELABEL_CONTRACT
    assert batch.frame_count == 3
    assert batch.inference_count == 3
    assert len(batch.proposals) == 3
    assert batch.unmapped_detection_count == 3
    assert all(item.recommendation == "suggested" for item in batch.proposals)
    after = store.load()
    assert after.revision == before.revision
    assert after.annotations == before.annotations
    assert (store.root / "model_prelabel_proposals" / f"{batch.batch_id}.json").is_file()


def test_review_correction_and_rejection_commit_atomically_with_hard_samples(tmp_path: Path) -> None:
    store, before, _path, _rid, session = _make_session(tmp_path)
    batch = session.generate(parameters=PrelabelParameters(max_frames=3, high_confidence=0.9))
    first, second, third = batch.proposals
    session.set_decision(first.proposal_id, "accepted")
    corrected = BoundingBox(second.bbox.x + 4, second.bbox.y + 2, second.bbox.width, second.bbox.height)
    session.set_decision(second.proposal_id, "accepted", bbox=corrected, class_id=1)
    session.set_decision(third.proposal_id, "rejected")
    committed = session.commit_reviewed()
    assert committed.revision == before.revision + 1
    assert len(committed.annotations) == 2
    sources = {item.source for item in committed.annotations}
    assert sources == {"model_prelabeled", "review_corrected"}
    corrected_record = next(item for item in committed.annotations if item.source == "review_corrected")
    assert corrected_record.class_id == 1
    assert corrected_record.bbox.to_dict() == corrected.to_dict()
    reasons = {item.reason for item in committed.hard_samples}
    assert reasons == {"model_prelabel_corrected", "model_prelabel_rejected_false_positive"}
    corrected_hard = next(item for item in committed.hard_samples if item.reason == "model_prelabel_corrected")
    assert corrected_hard.annotation_ids == (corrected_record.annotation_id,)
    rejected_hard = next(item for item in committed.hard_samples if item.reason == "model_prelabel_rejected_false_positive")
    assert rejected_hard.annotation_ids == ()
    assert not (store.root / "model_prelabel_proposals" / f"{batch.batch_id}.json").exists()


def test_stale_project_revision_blocks_model_prelabel_commit(tmp_path: Path) -> None:
    store, project, _path, _rid, session = _make_session(tmp_path)
    batch = session.generate(parameters=PrelabelParameters(max_frames=1))
    session.set_decision(batch.proposals[0].proposal_id, "accepted")
    store.add_hard_sample(frame_id=project.frames[0].frame_id, reason="concurrent_edit", expected_revision=project.revision)
    with pytest.raises(ModelPrelabelingError, match="MODEL_PRELABEL_PROJECT_REVISION_CONFLICT"):
        session.commit_reviewed()


def test_model_change_after_proposal_blocks_commit(tmp_path: Path) -> None:
    _store, _project, model_path, _rid, session = _make_session(tmp_path)
    batch = session.generate(parameters=PrelabelParameters(max_frames=1))
    session.set_decision(batch.proposals[0].proposal_id, "accepted")
    artifact = model_path.parent / "models" / "fixture.pt"
    artifact.write_bytes(artifact.read_bytes() + b"changed")
    with pytest.raises(ModelPrelabelingError):
        session.commit_reviewed()


def test_model_prelabel_authority_is_data_only() -> None:
    facts = model_prelabeling_authority_facts()
    assert facts["model_resource_required"] is True
    assert facts["model_artifact_hash_pinned"] is True
    assert facts["model_proposal_only"] is True
    assert facts["human_review_required_before_truth_promotion"] is True
    assert facts["correction_to_hard_sample"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_promotion_authority"] is False


def test_qt_model_prelabel_surface_has_review_controls_without_runtime_authority() -> None:
    source = (Path(__file__).parents[1] / "automation_studio" / "ui_qt" / "yolo_prelabeling.py").read_text(encoding="utf-8")
    for marker in (
        "YOLO 模型预标注",
        "预标注当前帧",
        "预标注全部帧",
        "采纳高置信度候选",
        "提交已审核候选",
        "模型候选审核",
        "框选修正候选框",
        "将当前类别应用到候选",
        "ModelPrelabelingSession",
    ):
        assert marker in source
    forbidden = ("CanonicalApplicationRunService", "RuntimePlan(", "InputOwnership", "dispatch_input")
    assert all(marker not in source for marker in forbidden)
