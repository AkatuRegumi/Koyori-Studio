"""Restricted missing-media repair on disposable Store assets only."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from automation_studio.gameplay_video import video_assets
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, AnnotationProject, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import _RecordingRepairDialog, ProjectReplayReviewWidget, ReplayReviewWorkbenchWindow
from tests.test_replay_sequence_deletion import recording_template, recordings
from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
from tests.test_gtw1_gameplay_replay_timeline import qapp, _recorded_project
from tests.test_replay_explicit_recording_source import _choose, _wait_frame, _project_bytes

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_replay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _bytes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*") if p.is_file()}


def _missing(store, sid, *, key="media_path"):
    p = store.load()
    asset = next(a for a in video_assets(p) if a["sequence_id"] == sid)
    path = store.root / asset[key]
    data = path.read_bytes(); path.unlink()
    return path, data


def _row(report, sid):
    return next(r for r in report.sequences if r.sequence_id == sid)


def _select(dialog, sid):
    for i in range(dialog.sequences.count()):
        item = dialog.sequences.item(i)
        if item.data(Qt.UserRole) == sid:
            dialog.sequences.setCurrentItem(item)
            return
    raise AssertionError(sid)


@pytest.fixture(scope="module")
def mixed_video_template(recording_template, tmp_path_factory):
    """User-shaped 3-image / 1089-video / 30-video fixture, entirely synthetic."""
    original, sequences = recording_template
    root = tmp_path_factory.mktemp("mixed-video-repair")
    shutil.copytree(original, root / "dataset")
    store = AnnotationProjectStore(root / "dataset"); p = store.load()
    preview = store.inspect_recording_sequence_deletion(sequences[1], expected_project_id=p.project_id,
        expected_revision=p.revision, expected_project_hash=p.project_hash)
    store.delete_recording_sequence(preview)
    scratch = root / "encode"; scratch.mkdir()
    sid = "video." + "d" * 32
    writer = CompressedVideoWriter(scratch, sequence_id=sid, width=64, height=48,
        source={"kind":"isolated-missing-media-test"},
        options=VideoRecordingOptions(duration_s=30, prefer_nvenc=False, min_free_bytes=0))
    for i in range(30): writer.write(bytes((i*5 % 256, 25, 40)) * 64 * 48, 800 + i/20, f"capture.{i}", i+1)
    media, index, asset = writer.finalize(); p = store.load()
    store.import_video_recording(media, index, asset, expected_revision=p.revision, expected_project_hash=p.project_hash)
    return store.root, (sequences[0], sequences[2], sid)


@pytest.fixture
def mixed_video_recordings(mixed_video_template, tmp_path):
    root, sequences = mixed_video_template
    target = tmp_path / "mixed-videos"; shutil.copytree(root, target)
    return AnnotationProjectStore(target), sequences


def test_missing_30_frame_mp4_preserves_1089_frame_video_and_real_pts(mixed_video_recordings):
    store, sequences = mixed_video_recordings
    _missing(store, sequences[2]); before = _bytes(store.root)
    with pytest.raises((OSError, TrainingDatasetProjectError)): ReplayReviewSession(store.root)
    report = store.diagnose_recording_sequences()
    assert [r.frame_count for r in report.sequences] == [3, 1089, 30]
    result = store.remove_invalid_recording_registration(report, sequences[2]); assert result.integrity_ok
    after = _bytes(store.root)
    assert all(after[p] == h for p,h in before.items() if p != "annotation_project.json")
    replay = ReplayReviewSession(store.root)
    try:
        assert replay.frame_count == 1092
        replay.seek_index(1091)
        assert replay.current_image_bytes() and replay.current_video_time_us() == 54_000_000
    finally: replay.close()


@pytest.mark.parametrize("part", ["media_path", "index_path", "both"])
def test_missing_segment_repair_preserves_other_two_pts_and_backup(recordings, part):
    store, sequences = recordings
    sid = sequences[2]
    project = store.load(); old_manifest = project.to_dict()
    asset = video_assets(project)[0]
    for key in (["media_path", "index_path"] if part == "both" else [part]):
        (store.root / asset[key]).unlink()
    before = _bytes(store.root)
    with pytest.raises((OSError, TrainingDatasetProjectError)): ReplayReviewSession(store.root)
    report = store.diagnose_recording_sequences(expected_project_id=project.project_id)
    assert _bytes(store.root) == before
    assert len(report.sequences) == 3
    assert all(not _row(report, s).problems for s in sequences[:2])
    row = _row(report, sid)
    assert row.can_remove_registration and any(f.status == "MISSING" for f in row.files)
    result = store.remove_invalid_recording_registration(report, sid)
    assert result.integrity_ok and not result.commit_warning
    backup = json.loads(Path(result.backup_path).read_text())
    assert backup["before_manifest"] == old_manifest
    assert AnnotationProject.from_dict(backup["before_manifest"]).project_hash == project.project_hash
    assert backup["after_hash"] == result.project.project_hash
    after = _bytes(store.root)
    assert all(after[p] == h for p, h in before.items() if p != "annotation_project.json")
    assert result.project.revision == project.revision + 1
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, sid)
    replay = ReplayReviewSession(store.root)
    try:
        assert replay.frame_count == 33
        assert {s.sequence_id for s in replay.capture_sequences()} == set(sequences[:2])
        for seq in replay.capture_sequences():
            replay.seek_index(seq.frame_indices[0]); assert replay.current_image_bytes()
    finally: replay.close()


def test_missing_image_segment_keeps_1089_video_pts(recordings):
    store, sequences = recordings
    project = store.load(); frames = sequence_frames(project, sequences[0])
    (store.root / frames[0].relative_path).unlink()
    before = _bytes(store.root)
    report = store.diagnose_recording_sequences()
    result = store.remove_invalid_recording_registration(report, sequences[0])
    assert result.integrity_ok
    after = _bytes(store.root)
    assert all(after[p] == h for p, h in before.items() if p != "annotation_project.json")
    replay = ReplayReviewSession(store.root)
    try:
        assert replay.frame_count == 1119
        replay.seek_index(replay.frame_count-1)
        assert replay.current_image_bytes() and replay.current_video_time_us() == 54_000_000
    finally: replay.close()


@pytest.mark.parametrize("damage", ["hash", "index_shape"])
def test_hash_corruption_and_invalid_pts_are_explicit(recordings, damage):
    store, sequences = recordings
    project = store.load(); asset = video_assets(project)[0]
    target = store.root / asset["index_path"]
    target.write_bytes(b"{}")
    if damage == "index_shape":
        changed = dict(asset, index_sha256="sha256:"+hashlib.sha256(target.read_bytes()).hexdigest())
        store._atomic_write_unlocked(store._committed_project(project, gameplay_video_recordings=[changed]))
    report = store.diagnose_recording_sequences(); row = _row(report, sequences[2])
    assert row.problems and row.can_remove_registration
    if damage == "hash": assert any(f.status == "HASH_MISMATCH" for f in row.files)
    else: assert "PTS" in row.problems[0]
    assert store.remove_invalid_recording_registration(report, sequences[2]).integrity_ok
    assert target.read_bytes() == b"{}"  # no cleanup of corrupted or surviving media


@pytest.mark.parametrize("reference", ["annotation", "track", "hard_sample", "teaching", "mechanic", "strategy", "extension"])
def test_missing_segment_dependencies_fail_closed(recordings, reference):
    store, sequences = recordings
    project = store.load(); frames = sequence_frames(project, sequences[0]); frame = frames[0]
    if reference in {"annotation", "track"}:
        a = store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox={"x":1,"y":1,"width":5,"height":5})
        if reference == "track": store.add_track(class_id=0, annotation_ids=[a.annotation_id])
    elif reference == "hard_sample": store.add_hard_sample(frame_id=frame.frame_id, reason="pending")
    elif reference == "teaching":
        r = make_teaching_record(project, sequence_id=sequences[0], start_frame_id=frame.frame_id,
            end_frame_id=frames[-1].frame_id, kind="observation", description="human reviewed")
        store.save_gameplay_teaching(r, expected_revision=project.revision, expected_project_hash=project.project_hash)
    elif reference == "mechanic":
        from automation_studio.gameplay_mechanic_teaching import GameplayMechanicTeaching, MechanicPhase, MechanicFrameReference, new_id
        from automation_studio.gameplay_strategy_teaching import sequence_fingerprint
        r = GameplayMechanicTeaching(new_id("mechanic"), project.project_id, sequences[0],
            sequence_fingerprint(project, sequences[0]), "mechanism", phases=(MechanicPhase(new_id("phase"), "phase",
                MechanicFrameReference(frame.frame_id, None), MechanicFrameReference(frames[-1].frame_id, None)),))
        store.save_gameplay_mechanic(r, expected_revision=project.revision, expected_project_hash=project.project_hash)
    else:
        store._atomic_write_unlocked(store._committed_project(project, **{
            "strategy_reference" if reference == "strategy" else "future_extension": {"frame_id":frame.frame_id}}))
    (store.root / frame.relative_path).unlink()
    before = _bytes(store.root); report = store.diagnose_recording_sequences(); row = _row(report, sequences[0])
    assert row.problems and row.references and not row.can_remove_registration
    with pytest.raises(TrainingDatasetProjectError, match="REFUSED"):
        store.remove_invalid_recording_registration(report, sequences[0])
    assert _bytes(store.root) == before


@pytest.mark.parametrize("change", ["restored", "new_reference", "different_root", "intact", "unknown", "wrong_identity"])
def test_cas_reselection_and_no_unconfirmed_write(recordings, tmp_path, change):
    store, sequences = recordings
    path, saved = _missing(store, sequences[2])
    report = store.diagnose_recording_sequences()
    sid = sequences[2]
    if change == "restored":
        path.write_bytes(saved)
        reopened = ReplayReviewSession(store.root); reopened.close()
    elif change == "new_reference":
        p = store.load(verify_frame_files=False)
        store._atomic_write_unlocked(store._committed_project(p, later_reference={"sequence_id":sid}))
    elif change == "different_root":
        copied = tmp_path / "another"; shutil.copytree(store.root, copied); store = AnnotationProjectStore(copied)
    elif change == "intact": sid = sequences[0]
    elif change == "unknown": sid = "not.a.recording"
    else:
        with pytest.raises(TrainingDatasetProjectError): store.diagnose_recording_sequences(expected_project_id="different")
        report = replace(report, project_id="different")
    before = _bytes(store.root)
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, sid)
    assert _bytes(store.root) == before


@pytest.mark.parametrize("stage", ["backup", "commit_before", "commit_after"])
def test_interruption_preserves_metadata_backup_and_durable_truth(recordings, monkeypatch, stage):
    store, sequences = recordings
    _missing(store, sequences[2]); report = store.diagnose_recording_sequences()
    before = _bytes(store.root); write = store._atomic_write_unlocked
    if stage == "backup":
        monkeypatch.setattr(store, "_write_recording_delete_journal", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    else:
        def fail(project):
            if stage == "commit_after": write(project)
            raise OSError("interrupted commit")
        monkeypatch.setattr(store, "_atomic_write_unlocked", fail)
    if stage == "commit_after":
        result = store.remove_invalid_recording_registration(report, sequences[2])
        assert result.integrity_ok and result.commit_warning
        reopened = ReplayReviewSession(store.root); assert reopened.frame_count == 33; reopened.close()
    else:
        with pytest.raises(OSError): store.remove_invalid_recording_registration(report, sequences[2])
        assert hashlib.sha256(store.path.read_bytes()).hexdigest() == before["annotation_project.json"]
        with pytest.raises((OSError, TrainingDatasetProjectError)): ReplayReviewSession(store.root)
    backups = list(store.root.glob(".recording-repair-*.backup.json"))
    assert len(backups) == (0 if stage == "backup" else 1)
    if backups:
        assert json.loads(backups[0].read_text())["before_hash"] == report.project_hash


def test_multiple_invalid_segments_report_partial_commit_and_finish(recordings):
    store, sequences = recordings
    project = store.load(); (store.root / project.frames[0].relative_path).unlink()
    asset = video_assets(project)[0]; (store.root / asset["media_path"]).unlink()
    result = store.remove_invalid_recording_registration(store.diagnose_recording_sequences(), sequences[2])
    assert not result.integrity_ok and result.integrity_error
    assert len(store.diagnose_recording_sequences().sequences) == 2
    with pytest.raises(TrainingDatasetProjectError): ReplayReviewSession(store.root)
    result = store.remove_invalid_recording_registration(store.diagnose_recording_sequences(), sequences[0])
    assert result.integrity_ok


@pytest.mark.parametrize("change", ["restore_file", "manifest", "backup"])
def test_change_during_backup_refuses_commit(recordings, monkeypatch, change):
    store, sequences = recordings
    path, saved = _missing(store, sequences[2]); report = store.diagnose_recording_sequences()
    original_manifest = store.path.read_bytes(); write = store._write_recording_delete_journal
    def change_during_write(backup, data):
        write(backup, data)
        if change == "restore_file": path.write_bytes(saved)
        elif change == "manifest":
            p = store._load_unlocked(verify_frame_files=False)  # fault injection already owns the Store lock
            store._atomic_write_unlocked(store._committed_project(p, concurrent_reference={"sequence_id":sequences[2]}))
        else: backup.write_text("{}")
    monkeypatch.setattr(store, "_write_recording_delete_journal", change_during_write)
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, sequences[2])
    assert video_assets(store.load(verify_frame_files=False))[0]["sequence_id"] == sequences[2]
    if change != "manifest": assert store.path.read_bytes() == original_manifest


def test_prepared_backup_does_not_repair_or_rollback_automatically(recordings, monkeypatch):
    store, sequences = recordings
    _missing(store, sequences[2]); report = store.diagnose_recording_sequences()
    with monkeypatch.context() as fault:
        fault.setattr(store, "_atomic_write_unlocked", lambda p: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt): store.remove_invalid_recording_registration(report, sequences[2])
    assert store.load(verify_frame_files=False).project_hash == report.project_hash
    assert store.remove_invalid_recording_registration(store.diagnose_recording_sequences(), sequences[2]).integrity_ok
    assert len(list(store.root.glob(".recording-repair-*.backup.json"))) == 2
    replay = ReplayReviewSession(store.root); assert replay.frame_count == 33; replay.close()


def test_video_virtual_frame_teaching_reference_blocks(recordings):
    store, sequences = recordings
    p = store.load(); frames = sequence_frames(p, sequences[2])
    record = make_teaching_record(p, sequence_id=sequences[2], start_frame_id=frames[0].frame_id,
        end_frame_id=frames[-1].frame_id, kind="observation", description="video teaching")
    store.save_gameplay_teaching(record, expected_revision=p.revision, expected_project_hash=p.project_hash)
    _missing(store, sequences[2]); report = store.diagnose_recording_sequences()
    assert _row(report, sequences[2]).references
    before = _bytes(store.root)
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, sequences[2])
    assert _bytes(store.root) == before


def test_unsegmented_images_remain_diagnostic_only(recordings):
    store, sequences = recordings
    p = store.load()
    store._atomic_write_unlocked(store._committed_project(p, frames=[replace(f, extras={}).to_dict() for f in p.frames]))
    p = store.load(); (store.root / p.frames[0].relative_path).unlink()
    report = store.diagnose_recording_sequences()
    assert _row(report, "").problems and not _row(report, "").can_remove_registration
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, "")


def test_standalone_failed_recheck_keeps_old_pixels_blocked(recordings, qapp, monkeypatch):
    store, sequences = recordings
    window = ReplayReviewWorkbenchWindow(store.root); window.show()
    try:
        window.session.close()  # Windows correctly refuses unlinking a decoder-owned file
        _missing(store, sequences[2])
        monkeypatch.setattr(_RecordingRepairDialog, "exec", lambda self: self.Rejected)
        messages = []
        monkeypatch.setattr(window, "_show_error", lambda title, exc: messages.append((title, type(exc).__name__)))
        window.repair_recordings_button.click()
        assert messages and window._integrity_blocked and not window.centralWidget().isEnabled()
        window._refresh_all()
        assert window.canvas._pixmap_item is None
    finally: window.close()


def test_unsafe_path_and_shared_file_refuse_repair(recordings, tmp_path):
    import os
    store, sequences = recordings
    project = store.load(); target = store.root / project.frames[0].relative_path
    outside = tmp_path / "outside.bmp"; outside.write_bytes(target.read_bytes())
    target.unlink(); os.link(outside, target)
    report = store.diagnose_recording_sequences(); row = _row(report, sequences[0])
    assert row.files[0].status == "UNSAFE_OR_UNREADABLE" and not row.can_remove_registration
    before = _bytes(store.root)
    with pytest.raises(TrainingDatasetProjectError): store.remove_invalid_recording_registration(report, sequences[0])
    assert _bytes(store.root) == before
    for path in ("../outside.bmp", str(outside), "videos/../annotation_project.json"):
        with pytest.raises(TrainingDatasetProjectError): store._recording_delete_path(path)


def test_dialog_cancel_and_intact_selection_make_no_writes(recordings, qapp, monkeypatch):
    store, sequences = recordings
    _missing(store, sequences[2]); before = _bytes(store.root)
    dialog = _RecordingRepairDialog(store.root); dialog.show()
    try:
        _select(dialog, sequences[0]); assert not dialog.remove_button.isEnabled()
        _select(dialog, sequences[2]); assert dialog.remove_button.isEnabled()
        assert "MISSING" in dialog.details.toPlainText()
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        QTest.mouseClick(dialog.remove_button, Qt.LeftButton)
        assert dialog.last_result is None and _bytes(store.root) == before
    finally: dialog.close()


def test_dialog_source_switch_during_confirmation_refuses(recordings, qapp, monkeypatch):
    store, sequences = recordings; _missing(store, sequences[2]); valid = [True]
    before = _bytes(store.root)
    dialog = _RecordingRepairDialog(store.root, source_valid=lambda: valid[0]); dialog.show()
    try:
        _select(dialog, sequences[2])
        def confirm(*a): valid[0] = False; return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm)
        QTest.mouseClick(dialog.remove_button, Qt.LeftButton)
        assert "SOURCE_CHANGED" in dialog.message.text() and _bytes(store.root) == before
    finally: dialog.close()


@pytest.mark.parametrize("mode", ["explicit", "project"])
def test_project_replay_empty_has_repair_entry_and_restores_source(mixed_video_recordings, qapp, monkeypatch, tmp_path, mode):
    store, sequences = mixed_video_recordings
    f = _recorded_project(tmp_path / "project", record=False)
    if mode == "project":
        shutil.copytree(store.root, f["store"].root, dirs_exist_ok=True)
        store = f["store"]
        store._atomic_write_unlocked(store._committed_project(store.load(), project_id="dataset.training_target"))
    _missing(store, sequences[2]); before = _bytes(store.root)
    # Only Project Manifest/Context/Index are protected in this fixture. The
    # Dataset metadata is the explicitly authorized repair target.
    project_before = _project_bytes(f)[:3]
    widget = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path); widget.show(); widget.set_active(True)
    try:
        if mode == "explicit": _choose(widget, store.root, monkeypatch)
        assert widget.session is None and widget.timeline_state_label.text() == "EMPTY"
        assert widget.session is None and widget.repair_recordings_button.isEnabled()
        def answer(*args): return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", answer)
        errors = []
        def perform():
            try:
                dialog = widget.findChild(_RecordingRepairDialog, "replayRecordingRepairDialog")
                assert dialog is not None
                _select(dialog, sequences[2])
                QTest.mouseClick(dialog.remove_button, Qt.LeftButton)
                assert dialog.last_result and dialog.last_result.integrity_ok
                dialog.accept()
            except BaseException as exc:
                errors.append(exc)
                if dialog: dialog.reject()
        QTimer.singleShot(0, perform)
        QTest.mouseClick(widget.repair_recordings_button, Qt.LeftButton)
        assert not errors, errors
        _wait_frame(widget, qapp)
        assert widget.session.frame_count == 1092
        assert str(store.root) in widget.source_label.text()
        assert widget._active_sequence_id in sequences[:2]
        assert _project_bytes(f)[:3] == project_before
        after = _bytes(store.root)
        assert all(after[p] == h for p,h in before.items() if p != "annotation_project.json")
    finally: widget.set_active(False); widget.close()
