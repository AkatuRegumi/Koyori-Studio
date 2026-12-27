from __future__ import annotations

import ast
from pathlib import Path
import struct
import zlib

import pytest

from automation_studio.replay_review_workbench import ReplayReviewSession, TimelineState, replay_review_authority_facts
from automation_studio.training_dataset_project import AnnotationProjectStore, SplitConfig, TrainingDatasetProjectError


def _png(path: Path, width: int = 120, height: int = 80, rgb: tuple[int, int, int] = (40, 60, 80)) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _session(tmp_path: Path, count: int = 3) -> ReplayReviewSession:
    source = tmp_path / "source"
    for i in range(count):
        _png(source / f"f{i}.png", rgb=(40 + i * 20, 60 + i * 10, 80 + i * 5))
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="review.test", display_name="Review Test", classes=["a", "b"] , split=SplitConfig(seed="s"))
    store.import_image_folder(source, expected_revision=0)
    return ReplayReviewSession(store.root)


def test_replay_navigation_and_timeline_are_project_backed(tmp_path: Path) -> None:
    session = _session(tmp_path)
    assert session.frame_count == 3
    assert len(session.timeline()) == 3
    assert all(item.state is TimelineState.EMPTY for item in session.timeline())
    first_id = session.current_frame_id
    session.next_frame()
    assert session.current_index == 1
    session.previous_frame()
    assert session.current_frame_id == first_id
    session.seek_frame(session.project.frames[2].frame_id)
    assert session.current_index == 2


def test_replay_opens_without_file_scan_and_verifies_each_access(tmp_path, monkeypatch):
    initial = _session(tmp_path)
    good, bad, _ = initial.project.frames
    root = initial.store.root
    initial.close()
    (root / bad.relative_path).write_bytes(b"corrupt fixture")
    checked = []
    read = AnnotationProjectStore._read_frame_bytes_unlocked

    def record_read(store, frame):
        checked.append(frame.frame_id)
        return read(store, frame)

    monkeypatch.setattr(AnnotationProjectStore, "_read_frame_bytes_unlocked", record_read)
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
        initial.store.export_yolo_detect(tmp_path / "export")
    checked.clear()
    session = ReplayReviewSession(root)
    try:
        assert checked == []
        assert session.current_image_bytes() == (root / good.relative_path).read_bytes()
        session.add_bbox(class_id=0, bbox={"x": 10, "y": 10, "width": 20, "height": 20})
        assert checked == [good.frame_id, good.frame_id]
        session.seek_frame(bad.frame_id)
        with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
            session.current_image_bytes()
        with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
            session.add_bbox(class_id=0, bbox={"x": 10, "y": 10, "width": 20, "height": 20})
        assert checked[-2:] == [bad.frame_id, bad.frame_id]
    finally:
        session.close()


def test_manual_bbox_correction_class_switch_delete_and_hard_sample_queue(tmp_path: Path) -> None:
    session = _session(tmp_path)
    annotation = session.add_bbox(class_id=0, bbox={"x": 10, "y": 10, "width": 20, "height": 20})
    corrected = session.correct_annotation(
        annotation.annotation_id,
        class_id=1,
        bbox={"x": 15, "y": 12, "width": 25, "height": 18},
    )
    assert corrected.annotation_id == annotation.annotation_id
    assert corrected.class_id == 1
    assert corrected.source == "review_corrected"
    assert session.timeline()[0].state is TimelineState.MANUAL

    sample = session.mark_hard_sample(reason="false_positive", annotation_ids=(corrected.annotation_id,))
    assert session.timeline()[0].state is TimelineState.HARD_SAMPLE
    assert session.set_hard_sample_status(sample.hard_sample_id, "resolved").review_status == "resolved"
    session.delete_hard_sample(sample.hard_sample_id)
    assert session.hard_sample_queue() == ()

    session.delete_annotation(corrected.annotation_id)
    assert session.current_view().annotations == ()


def test_delete_referenced_annotation_requires_explicit_detach_at_store_boundary(tmp_path: Path) -> None:
    session = _session(tmp_path, count=1)
    annotation = session.add_bbox(class_id=0, bbox={"x": 5, "y": 5, "width": 15, "height": 15})
    project = session.project
    track = session.store.add_track(class_id=0, annotation_ids=[annotation.annotation_id], expected_revision=project.revision)
    session.reload()
    session.store.add_hard_sample(
        frame_id=session.current_frame_id,
        reason="review",
        annotation_ids=[annotation.annotation_id],
        expected_revision=session.project.revision,
    )
    session.reload()
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_DELETE_REFERENCED"):
        session.store.delete_annotation(annotation.annotation_id, expected_revision=session.project.revision)
    committed = session.store.delete_annotation(
        annotation.annotation_id,
        detach_references=True,
        expected_revision=session.project.revision,
    )
    assert committed.annotations == ()
    assert next(item for item in committed.tracks if item.track_id == track.track_id).annotation_ids == ()
    assert committed.hard_samples[0].annotation_ids == ()


def test_class_change_on_tracked_annotation_fails_closed(tmp_path: Path) -> None:
    session = _session(tmp_path, count=1)
    base = session.add_bbox(class_id=0, bbox={"x": 5, "y": 5, "width": 15, "height": 15})
    # Create an explicit track then update the annotation back-reference using the new store correction API.
    track = session.store.add_track(class_id=0, annotation_ids=[base.annotation_id], expected_revision=session.project.revision)
    session.reload()
    session.store.update_annotation(base.annotation_id, track_id=track.track_id, expected_revision=session.project.revision)
    session.reload()
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_CLASS_CHANGE_TRACK_CONFLICT"):
        session.correct_annotation(base.annotation_id, class_id=1)


def test_stale_review_session_cas_fails_closed(tmp_path: Path) -> None:
    first = _session(tmp_path, count=1)
    second = ReplayReviewSession(first.store.root)
    first.add_bbox(class_id=0, bbox={"x": 1, "y": 1, "width": 5, "height": 5})
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_PROJECT_REVISION_CONFLICT"):
        second.add_bbox(class_id=1, bbox={"x": 10, "y": 10, "width": 5, "height": 5})


def test_replay_review_surface_has_no_execution_authority() -> None:
    facts = replay_review_authority_facts()
    assert facts == {
        "data_only": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }
    root = Path(__file__).parents[1]
    for relative in (
        "automation_studio/replay_review_workbench.py",
        "automation_studio/ui_qt/replay_review_workbench.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        forbidden = (
            "automation_studio.runtime_plan",
            "automation_studio.runner",
            "automation_studio.input",
            "automation_studio.capture_backend",
            "automation_studio.canonical_application_run_service",
            "automation_studio.resident_application_host",
        )
        assert not any(name.startswith(forbidden) for name in imported)


def test_qt_replay_review_source_exposes_required_t2_controls() -> None:
    source = (Path(__file__).parents[1] / "automation_studio/ui_qt/replay_review_workbench.py").read_text(encoding="utf-8")
    for marker in (
        "ReplayReviewWorkbenchWindow",
        "AnnotationCanvas",
        "绘制新标注框",
        "重画选中标注框",
        "删除选中标注框",
        "应用类别到选中框",
        "困难样本队列",
        "导出 YOLO",
        "timeline_slider",
        "录制段：",
        "self.sequence_combo",
        "_active_frame_indices",
        "default_annotation = view.annotations[0]",
        "self._selected_annotation_id = default_annotation.annotation_id",
    ):
        assert marker in source
