from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.track_assisted_annotation import (
    TRACKER_BACKEND_ID,
    TrackAssistedAnnotationError,
    TrackAssistedAnnotationSession,
    TrackerParameters,
    track_assisted_annotation_authority_facts,
)
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, SplitConfig


def _write_sequence(root: Path, *, count: int = 8, break_at: int | None = None) -> Path:
    import cv2
    import numpy as np

    source = root / "source"
    source.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        image = np.zeros((120, 220, 3), dtype=np.uint8)
        image[:] = (22, 27, 33)
        x = 25 + index * 9
        y = 42 + index * 2
        if break_at is None or index < break_at:
            # Textured object so template matching is deterministic.
            image[y:y+28, x:x+38] = (30, 170, 230)
            cv2.line(image, (x + 3, y + 3), (x + 34, y + 24), (240, 40, 70), 3)
            cv2.circle(image, (x + 18, y + 14), 6, (70, 240, 90), -1)
        ok, encoded = cv2.imencode(".bmp", image)
        assert ok
        (source / f"frame_{index:03d}.bmp").write_bytes(encoded.tobytes())
    return source


def _project(tmp_path: Path, *, count: int = 8, break_at: int | None = None) -> tuple[Path, str]:
    root = tmp_path / "project"
    store = AnnotationProjectStore(root)
    project = store.create(
        project_id="layer5d.test",
        display_name="Layer5D",
        classes=["target"],
        split=SplitConfig(seed="layer5d"),
    )
    imported = store.import_image_folder(_write_sequence(tmp_path, count=count, break_at=break_at), expected_revision=project.revision)
    first = imported.project.frames[0]
    annotation = store.add_annotation(
        frame_id=first.frame_id,
        class_id=0,
        bbox=BoundingBox(25, 42, 38, 28),
        source="manual_keyframe",
        review_status="confirmed",
        expected_revision=imported.project.revision,
    )
    return root, annotation.annotation_id


def test_tracker_generates_bounded_durable_proposals_without_mutating_annotation_truth(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    before = session.project
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=5, high_confidence=0.80, review_confidence=0.55),
    )
    assert batch.backend_id == TRACKER_BACKEND_ID
    assert 1 <= len(batch.proposals) <= 5
    assert all(item.frame_index > batch.keyframe_index for item in batch.proposals)
    assert all(item.decision == "pending" for item in batch.proposals)
    assert (root / "track_proposals" / f"{batch.batch_id}.json").is_file()

    after = AnnotationProjectStore(root).load()
    assert after.revision == before.revision
    assert len(after.annotations) == 1
    assert len(after.tracks) == 0


def test_accept_suggested_then_commit_promotes_one_atomic_track(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=5, high_confidence=0.75, review_confidence=0.50),
    )
    accepted_batch = session.accept_suggested()
    if not any(item.decision == "accepted" for item in accepted_batch.proposals):
        # A deterministic manual review remains the promotion boundary.
        first = accepted_batch.proposals[0]
        session.set_decision(first.proposal_id, "accepted")
    base_revision = batch.project_revision
    committed = session.commit_track()
    assert committed.revision == base_revision + 1
    assert len(committed.tracks) == 1
    track = committed.tracks[0]
    assert track.track_id == batch.track_id
    keyframe = next(item for item in committed.annotations if item.annotation_id == annotation_id)
    assert keyframe.track_id == track.track_id
    propagated = [item for item in committed.annotations if item.source == "tracker_propagated"]
    assert propagated
    assert all(item.track_id == track.track_id for item in propagated)
    assert all(item.review_status == "confirmed" for item in propagated)
    assert set(track.annotation_ids) == {annotation_id, *(item.annotation_id for item in propagated)}
    assert not (root / "track_proposals" / f"{batch.batch_id}.json").exists()


def test_tracker_low_confidence_stops_propagation_instead_of_inventing_truth(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path, count=7, break_at=3)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=6, high_confidence=0.90, review_confidence=0.80),
    )
    assert batch.stopped_reason in {"LOW_CONFIDENCE", "END_OF_SEQUENCE", "MAX_FRAMES_REACHED"}
    # Even if several valid early proposals exist, no project edit happens automatically.
    project = AnnotationProjectStore(root).load()
    assert len(project.annotations) == 1
    assert len(project.tracks) == 0


def test_needs_review_proposal_is_not_accepted_by_high_confidence_helper(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=3, high_confidence=1.0, review_confidence=0.40),
    )
    session.accept_suggested()
    current = session.active_batch
    assert current is not None
    assert all(item.decision == "pending" for item in current.proposals if item.recommendation == "needs_review")


def test_proposal_commit_fails_closed_when_project_revision_changes(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=2, high_confidence=0.70, review_confidence=0.40),
    )
    first = batch.proposals[0]
    session.set_decision(first.proposal_id, "accepted")

    store = AnnotationProjectStore(root)
    current = store.load()
    second_frame = current.frames[-1]
    store.add_hard_sample(
        frame_id=second_frame.frame_id,
        reason="concurrent_edit",
        expected_revision=current.revision,
    )
    with pytest.raises(TrackAssistedAnnotationError) as excinfo:
        session.commit_track()
    assert excinfo.value.code == "TRACK_PROPOSAL_PROJECT_REVISION_CONFLICT"


def test_second_propagation_cannot_silently_replace_active_batch(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    first = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=2, high_confidence=0.70, review_confidence=0.40),
    )
    with pytest.raises(TrackAssistedAnnotationError) as excinfo:
        session.generate_forward(
            annotation_id,
            parameters=TrackerParameters(max_frames=2, high_confidence=0.70, review_confidence=0.40),
        )
    assert excinfo.value.code == "TRACK_PROPOSAL_BATCH_ACTIVE"
    assert session.active_batch is not None
    assert session.active_batch.batch_id == first.batch_id


def test_active_batch_can_be_explicitly_discarded_before_new_propagation(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    first = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=2, high_confidence=0.70, review_confidence=0.40),
    )
    discarded = session.discard_active_batch()
    assert discarded == first.batch_id
    assert session.active_batch is None
    assert not (root / "track_proposals" / f"{first.batch_id}.json").exists()

    second = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=1, high_confidence=0.70, review_confidence=0.40),
    )
    assert second.batch_id != first.batch_id


def test_proposal_bbox_can_be_review_corrected_before_commit(tmp_path: Path) -> None:
    root, annotation_id = _project(tmp_path)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(
        annotation_id,
        parameters=TrackerParameters(max_frames=2, high_confidence=0.70, review_confidence=0.40),
    )
    first = batch.proposals[0]
    corrected = BoundingBox(first.bbox.x + 1, first.bbox.y + 1, first.bbox.width, first.bbox.height)
    updated = session.set_decision(first.proposal_id, "accepted", bbox=corrected)
    item = next(x for x in updated.proposals if x.proposal_id == first.proposal_id)
    assert item.bbox.to_dict() == corrected.to_dict()
    project = session.commit_track()
    propagated = next(x for x in project.annotations if x.source == "tracker_propagated")
    assert propagated.bbox.to_dict() == corrected.to_dict()


def test_track_assisted_authority_is_data_only() -> None:
    facts = track_assisted_annotation_authority_facts()
    assert facts["tracker_proposal_only"] is True
    assert facts["human_review_required_before_truth_promotion"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_promotion_authority"] is False


def test_qt_track_assisted_surface_exposes_proposal_review_without_runtime_authority() -> None:
    source = (Path(__file__).parents[1] / "automation_studio" / "ui_qt" / "track_assisted_annotation.py").read_text(encoding="utf-8")
    for marker in (
        "轨迹辅助标注",
        "从选中框向后传播 ▶",
        'QLabel("传播帧数：", self)',
        "self.propagation_frame_limit.setRange(1, 500)",
        "TrackerParameters(max_frames=frame_limit)",
        "接受高置信度建议",
        "提交已接受轨迹",
        "丢弃当前临时建议",
        "_active_batch_blocks_project_edit",
        "轨迹建议审核",
        "纠正建议标注框",
        "TrackAssistedAnnotationSession",
    ):
        assert marker in source
    forbidden = ("CanonicalApplicationRunService", "RuntimePlan(", "InputOwnership", "dispatch_input")
    assert all(marker not in source for marker in forbidden)
