"""Exact Dataset sequence deletion using disposable recordings, never user assets."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames, sequence_fingerprint
from automation_studio.gameplay_video import VIDEO_KEY, video_assets
from automation_studio.live_capture_label_mode import LiveCaptureLabelSession
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget, ReplayReviewWorkbenchWindow
from tests.test_gtw1_gameplay_replay_timeline import qapp, _recorded_project
from tests.test_gtw2_temporal_spatial_teaching import _wait
from tests.test_layer5c_live_capture_label_mode import FakeMssProvider
from tests.test_replay_explicit_recording_source import _choose, _wait_frame, _project_bytes
from tests.test_v4_500_dnf_yolo_training_sequence_intake import BLUEPRINT

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_replay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture(scope="module")
def recording_template(tmp_path_factory):
    root = tmp_path_factory.mktemp("delete-recordings")
    store = AnnotationProjectStore(root / "dataset")
    store.create(project_id="disposable.recordings", display_name="Disposable mixed recording", classes=["actor"])
    sequences = []
    for width, height, count in ((72, 112, 3), (96, 64, 30)):
        with LiveCaptureLabelSession(store.root, BLUEPRINT, mss_provider=FakeMssProvider(width, height)) as capture:
            capture.start(); capture.start_sequence_recording(max_frames=count)
            for _ in range(count): capture.capture_once()
            sequences.append(capture.commit_sequence_recording().sequence_id)
    scratch = root / "encode"; scratch.mkdir()
    sid = "video." + "c" * 32
    writer = CompressedVideoWriter(scratch, sequence_id=sid, width=64, height=48,
        source={"kind": "isolated-sequence-deletion-test"},
        options=VideoRecordingOptions(duration_s=600, prefer_nvenc=False, min_free_bytes=0, segment_s=60))
    for i in range(1089):
        writer.write(bytes((i % 256, (i*7) % 256, (i*13) % 256)) * 64 * 48,
            700 + i * 54 / 1088, f"capture.{i}", i+1)
    media, index, asset = writer.finalize()
    project = store.load()
    store.import_video_recording(media, index, asset, expected_revision=project.revision,
        expected_project_hash=project.project_hash)
    return store.root, (*sequences, sid)


@pytest.fixture
def recordings(recording_template, tmp_path):
    root, sequences = recording_template
    target = tmp_path / "recordings"
    shutil.copytree(root, target)
    return AnnotationProjectStore(target), sequences


def _snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*") if p.is_file() and not p.name.startswith(".recording-delete-")}


def _preview(store, sid):
    p = store.load()
    return store.inspect_recording_sequence_deletion(sid, expected_project_id=p.project_id,
        expected_revision=p.revision, expected_project_hash=p.project_hash)


@pytest.mark.parametrize("selected", [0, 1, 2])
def test_exact_sequence_delete_mixed_recordings_and_reopen(recordings, selected):
    store, sequences = recordings
    sid = sequences[selected]
    before = _snapshot(store.root)
    preview = _preview(store, sid)
    assert preview.frame_count == (3, 30, 1089)[selected]
    assert preview.can_delete and preview.reclaimable_bytes > 0
    result = store.delete_recording_sequence(preview)
    assert result.committed and not result.pending_files
    assert result.reclaimed_bytes == preview.reclaimable_bytes
    after = _snapshot(store.root)
    removed = {p for p, _h, _size in preview.files}
    assert not (removed & set(after))
    assert all(after[p] == h for p, h in before.items() if p not in removed and p != "annotation_project.json")
    assert not list(store.root.glob(".recording-delete-*.json"))
    replay = ReplayReviewSession(store.root)
    try:
        assert {s.sequence_id for s in replay.capture_sequences()} == set(sequences) - {sid}
        assert replay.frame_count == 1122 - preview.frame_count
        assert replay.project.revision == preview.project_revision + 1
        for s in replay.capture_sequences():
            replay.seek_index(s.frame_indices[-1]); assert replay.current_image_bytes()
        if selected != 2:
            video = replay.capture_sequences()[-1]
            replay.seek_index(video.frame_indices[-1]); replay.current_image_bytes()
            assert replay.current_video_time_us() == 54_000_000
    finally: replay.close()
    with pytest.raises(TrainingDatasetProjectError): store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == after


@pytest.mark.parametrize("kind", ["annotation", "track", "hard_sample", "teaching", "mechanic", "extension", "remaining_frame"])
def test_formal_dependencies_refuse_without_cascade(recordings, kind):
    store, sequences = recordings
    project = store.load(); frames = sequence_frames(project, sequences[0]); frame = frames[0]
    if kind in {"annotation", "track"}:
        annotation = store.add_annotation(frame_id=frame.frame_id, class_id=0,
            bbox={"x":1,"y":1,"width":5,"height":5})
        if kind == "track": store.add_track(class_id=0, annotation_ids=[annotation.annotation_id])
    elif kind == "hard_sample": store.add_hard_sample(frame_id=frame.frame_id, reason="pending")
    elif kind == "teaching":
        record = make_teaching_record(project, sequence_id=sequences[0], start_frame_id=frame.frame_id,
            end_frame_id=frames[-1].frame_id, kind="observation", description="human evidence")
        store.save_gameplay_teaching(record, expected_revision=project.revision, expected_project_hash=project.project_hash)
    elif kind == "mechanic":
        from automation_studio.gameplay_mechanic_teaching import GameplayMechanicTeaching, MechanicPhase, MechanicFrameReference, new_id
        phase = MechanicPhase(new_id("phase"), "phase", MechanicFrameReference(frame.frame_id, None),
            MechanicFrameReference(frames[-1].frame_id, None))
        mechanic = GameplayMechanicTeaching(new_id("mechanic"), project.project_id, sequences[0],
            sequence_fingerprint(project, sequences[0]), "mechanism", phases=(phase,))
        store.save_gameplay_mechanic(mechanic, expected_revision=project.revision, expected_project_hash=project.project_hash)
    else:
        if kind == "extension":
            updates = {"future_formal_reference": {"frame_ids": [frame.frame_id]}}
        else:
            others = [replace(f, extras={**f.extras, "parent_frame": frame.frame_id})
                if f.extras["capture_sequence"]["sequence_id"] == sequences[1] else f for f in project.frames]
            updates = {"frames": [f.to_dict() for f in others]}
        store._atomic_write_unlocked(store._committed_project(project, **updates))
    before = _snapshot(store.root)
    preview = _preview(store, sequences[0])
    assert preview.references and not preview.can_delete and preview.reclaimable_bytes == 0
    if kind == "track": assert dict(preview.references)["AnnotationTrack"] == 1
    if kind == "mechanic": assert dict(preview.references)["机制"]
    with pytest.raises(TrainingDatasetProjectError, match="RECORDING_DELETE_REFERENCED"):
        store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == before


def test_video_teaching_and_shared_media_are_dependencies(recordings):
    store, sequences = recordings
    project = store.load(); frames = sequence_frames(project, sequences[2])
    record = make_teaching_record(project, sequence_id=sequences[2], start_frame_id=frames[0].frame_id,
        end_frame_id=frames[-1].frame_id, kind="observation", description="video evidence")
    store.save_gameplay_teaching(record, expected_revision=project.revision, expected_project_hash=project.project_hash)
    assert dict(_preview(store, sequences[2]).references)["教学"] == 1
    project = store.load()
    store.delete_gameplay_teaching(record.record_id, expected_revision=project.revision,
        expected_project_hash=project.project_hash, expected_record_revision=1)
    project = store.load(); asset = video_assets(project)[0]
    alias = dict(asset, sequence_id="video." + "d" * 32, media_path=asset["media_path"].upper())
    store._atomic_write_unlocked(store._committed_project(project, **{VIDEO_KEY:[asset, alias]}))
    before = _snapshot(store.root)
    preview = _preview(store, sequences[2])
    assert not preview.can_delete
    with pytest.raises(TrainingDatasetProjectError): store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == before


@pytest.mark.parametrize("stage", ["before_commit", "after_commit", "during_cleanup"])
def test_interrupted_delete_recovers_by_exact_committed_state(recordings, monkeypatch, stage):
    store, sequences = recordings
    preview = _preview(store, sequences[0]); before = _snapshot(store.root)
    original = store._atomic_write_unlocked
    if stage == "during_cleanup":
        unlink = Path.unlink; counter = [0]
        def interrupt(path, *args, **kwargs):
            if path.name == Path(preview.files[1][0]).name:
                counter[0] += 1
                raise KeyboardInterrupt("isolated interruption")
            return unlink(path, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", interrupt)
    else:
        def interrupt(project):
            if stage == "after_commit": original(project)
            raise KeyboardInterrupt("isolated interruption")
        monkeypatch.setattr(store, "_atomic_write_unlocked", interrupt)
    with pytest.raises(KeyboardInterrupt): store.delete_recording_sequence(preview)
    monkeypatch.undo()
    persisted = AnnotationProjectStore(store.root)
    assert not persisted.recover_recording_deletions(expected_project_id=preview.project_id)
    assert not list(store.root.glob(".recording-delete-*.json"))
    if stage == "before_commit": assert _snapshot(store.root) == before
    else:
        assert not (set(p for p, _h, _size in preview.files) & set(_snapshot(store.root)))
        replay = ReplayReviewSession(store.root)
        try: assert sequences[0] not in {s.sequence_id for s in replay.capture_sequences()}
        finally: replay.close()


def test_cleanup_failure_is_committed_pending_and_reopen_recovers(recordings, monkeypatch):
    store, sequences = recordings
    preview = _preview(store, sequences[2]); unlink = Path.unlink
    def fail(path, *args, **kwargs):
        if path.suffix == ".mp4": raise PermissionError("another decoder holds the movie")
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(Path, "unlink", fail)
        result = store.delete_recording_sequence(preview)
    assert result.committed and result.pending_files
    assert not video_assets(store.load()) and (store.root / preview.files[0][0]).exists()
    replay = ReplayReviewSession(store.root)
    try: assert not replay.deletion_cleanup_pending and replay.frame_count == 33
    finally: replay.close()
    assert not (store.root / preview.files[0][0]).exists()


def test_commit_error_after_replace_reports_durable_success(recordings, monkeypatch):
    store, sequences = recordings
    preview = _preview(store, sequences[0]); original = store._atomic_write_unlocked
    def fail(project):
        original(project)
        raise OSError("failure after durable replacement")
    monkeypatch.setattr(store, "_atomic_write_unlocked", fail)
    result = store.delete_recording_sequence(preview)
    assert result.committed and result.pending_files
    assert sequences[0] not in {f.extras["capture_sequence"]["sequence_id"] for f in store.load().frames}
    assert not store.recover_recording_deletions(expected_project_id=preview.project_id)


def test_stale_preview_aggregate_and_changed_files_refuse(recordings):
    store, sequences = recordings
    before = _snapshot(store.root)
    with pytest.raises(TrainingDatasetProjectError): _preview(store, "")
    assert _snapshot(store.root) == before
    preview = _preview(store, sequences[0]); project = store.load()
    store.add_hard_sample(frame_id=project.frames[0].frame_id, reason="concurrent change")
    after = _snapshot(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == after
    preview = _preview(store, sequences[1]); path = store.root / preview.files[0][0]
    path.write_bytes(b"changed bytes")
    with pytest.raises(TrainingDatasetProjectError, match="FILE_CHANGED"):
        store.delete_recording_sequence(preview)


@pytest.mark.parametrize("kind", ["hardlink", "escape", "forged_recovery"])
def test_path_and_recovery_guards_preserve_outside_files(recordings, tmp_path, kind):
    import os
    store, sequences = recordings
    preview = _preview(store, sequences[0]); outside = tmp_path / "outside.bmp"
    outside.write_bytes((store.root / preview.files[0][0]).read_bytes())
    digest = hashlib.sha256(outside.read_bytes()).hexdigest()
    if kind == "hardlink":
        path = store.root / preview.files[0][0]
        path.unlink(); os.link(outside, path)
        with pytest.raises(TrainingDatasetProjectError, match="NOT_EXCLUSIVE"): _preview(store, sequences[0])
    elif kind == "escape":
        for path in ("../outside.bmp", str(outside), "annotation_project.json", "frames/../outside.bmp"):
            with pytest.raises(TrainingDatasetProjectError): store._recording_delete_path(path)
    else:
        project = store.load()
        data = {"schema":"recording_sequence_delete_v1", "state":"committed", "project_id":project.project_id,
            "sequence_id":"missing", "before_hash":project.project_hash, "after_hash":project.project_hash,
            "sequence_fingerprint":sequence_fingerprint(project, sequences[0]), "frame_ids":[],
            "after_revision":project.revision, "files":[["../outside.bmp", "sha256:"+digest, outside.stat().st_size]]}
        (store.root / (".recording-delete-"+"f"*32+".json")).write_text(json.dumps(data))
        assert store.recover_recording_deletions(expected_project_id=project.project_id)
    assert hashlib.sha256(outside.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("reason", ["new_reference", "file_changed", "project_replaced"])
def test_recovery_never_deletes_changed_or_newly_referenced_bytes(recordings, monkeypatch, reason):
    store, sequences = recordings
    project = store.load(); removed_frame = sequence_frames(project, sequences[0])[0]
    preview = _preview(store, sequences[0]); target = store.root / preview.files[0][0]
    unlink = Path.unlink
    def refuse(path, *args, **kwargs):
        if path == target: raise PermissionError("isolated sharing conflict")
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(Path, "unlink", refuse)
        result = store.delete_recording_sequence(preview)
    assert result.committed and result.pending_files and target.exists()
    project = store.load()
    if reason == "file_changed": target.write_bytes(b"new user bytes must be preserved")
    elif reason == "new_reference":
        store._atomic_write_unlocked(store._committed_project(project,
            future_reference={"source_frame_id":removed_frame.frame_id}))
    else:
        store._atomic_write_unlocked(store._committed_project(project, project_id="new.dataset.identity"))
    contents = target.read_bytes()
    assert store.recover_recording_deletions(expected_project_id=store.load().project_id)
    assert target.read_bytes() == contents and list(store.root.glob(".recording-delete-*.json"))


def test_file_replacement_during_cleanup_hash_is_not_unlinked(recordings, monkeypatch):
    from automation_studio import gameplay_video
    store, sequences = recordings
    preview = _preview(store, sequences[0]); target = store.root / preview.files[0][0]
    original_write, original_hash = store._write_recording_delete_journal, gameplay_video.file_hash
    committed = [False]
    def write(path, data):
        original_write(path, data)
        if data["state"] == "committed": committed[0] = True
    def replace_during_hash(path):
        digest = original_hash(path)
        if committed[0] and path == target:
            path.write_bytes(b"replacement between verification and cleanup")
        return digest
    monkeypatch.setattr(store, "_write_recording_delete_journal", write)
    monkeypatch.setattr(gameplay_video, "file_hash", replace_during_hash)
    result = store.delete_recording_sequence(preview)
    assert result.committed and result.pending_files
    assert target.read_bytes() == b"replacement between verification and cleanup"


def test_precommit_save_failure_keeps_all_data_and_can_recover(recordings, monkeypatch):
    store, sequences = recordings
    preview = _preview(store, sequences[0]); before = _snapshot(store.root)
    monkeypatch.setattr(store, "_atomic_write_unlocked", lambda p: (_ for _ in ()).throw(OSError("save failed")))
    with pytest.raises(OSError): store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == before
    assert not store.recover_recording_deletions(expected_project_id=preview.project_id)
    assert not list(store.root.glob(".recording-delete-*.json"))


def test_preview_cannot_be_reused_in_identical_dataset_at_different_root(recordings, tmp_path):
    store, sequences = recordings
    preview = _preview(store, sequences[0]); other = tmp_path / "other"
    shutil.copytree(store.root, other)
    before = _snapshot(other)
    with pytest.raises(TrainingDatasetProjectError, match="PREVIEW_CHANGED"):
        AnnotationProjectStore(other).delete_recording_sequence(preview)
    assert _snapshot(other) == before


@pytest.mark.parametrize("stage", ["prepare", "commit_receipt"])
def test_recovery_journal_write_failure_preserves_durable_boundary(recordings, monkeypatch, stage):
    store, sequences = recordings
    preview = _preview(store, sequences[0]); before = _snapshot(store.root)
    original = store._write_recording_delete_journal
    def fail(path, data):
        if data["state"] == ("prepared" if stage == "prepare" else "committed"):
            raise OSError("journal storage unavailable")
        original(path, data)
    with monkeypatch.context() as fault:
        fault.setattr(store, "_write_recording_delete_journal", fail)
        if stage == "prepare":
            with pytest.raises(OSError): store.delete_recording_sequence(preview)
        else:
            result = store.delete_recording_sequence(preview)
            assert result.committed and result.pending_files
    if stage == "prepare": assert _snapshot(store.root) == before
    assert not store.recover_recording_deletions(expected_project_id=preview.project_id)


def test_gameplay_reports_committed_delete_separately_from_replay_reload_failure(recordings, qapp, monkeypatch):
    store, sequences = recordings
    panel = ProjectReplayReviewWidget(lambda: None)
    try:
        panel.set_active(True); _choose(panel, store.root, monkeypatch); _wait_frame(panel, qapp)
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(sequences[0]))
        def confirm(*args):
            # Only this isolated unrelated recording becomes unavailable.
            other = sequence_frames(store.load(), sequences[1])[0]
            (store.root / other.relative_path).unlink()
            return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm)
        panel.delete_sequence_button.click()
        assert panel.session is None and panel.canvas._pixmap_item is None
        assert "已删除录像段索引" in panel.sequence_delete_status.text()
        assert "重新加载未成功" in panel.sequence_delete_status.text()
        assert sequences[0] not in {f.extras["capture_sequence"]["sequence_id"] for f in store.load(verify_frame_files=False).frames}
    finally: panel.close()


def test_resolved_alias_reference_refuses_even_when_spelling_differs(recordings, monkeypatch):
    store, sequences = recordings
    project = store.load(); asset = video_assets(project)[0]
    alias = dict(asset, sequence_id="video." + "e" * 32, media_path="videos/alias/recording.mp4")
    store._atomic_write_unlocked(store._committed_project(project, **{VIDEO_KEY:[asset, alias]}))
    target, alias_path = store.root / asset["media_path"], store.root / alias["media_path"]
    resolve = Path.resolve
    def alias_resolution(path, *args, **kwargs):
        return target if path == alias_path else resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, "resolve", alias_resolution)
    preview = _preview(store, sequences[2])
    assert not preview.can_delete
    before = _snapshot(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="REFERENCED"):
        store.delete_recording_sequence(preview)
    assert _snapshot(store.root) == before


def test_gameplay_confirmation_cancel_delete_cache_and_source_isolation(recordings, qapp, tmp_path, monkeypatch):
    store, sequences = recordings
    f = _recorded_project(tmp_path / "project")
    before_project = _project_bytes(f)
    panel = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p,_t,text: messages.append(text))
    try:
        panel.set_active(True); _choose(panel, store.root, monkeypatch); _wait_frame(panel, qapp)
        panel.sequence_combo.setCurrentIndex(0)
        assert not panel.delete_sequence_button.isEnabled()
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(sequences[0]))
        before = _snapshot(store.root)
        monkeypatch.setattr(QMessageBox, "question", lambda _p,_t,text,*args: messages.append(text) or QMessageBox.No)
        panel.delete_sequence_button.click()
        assert _snapshot(store.root) == before
        assert all(s in messages[-1] for s in (sequences[0], "3 帧", "预计可回收", "AnnotationTrack 0", "教学 0", "HardSample 0"))
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
        old_worker = panel._decode_worker
        panel.delete_sequence_button.click(); _wait_frame(panel, qapp)
        assert not old_worker.thread.is_alive()
        assert panel.session.store.root == store.root and panel._active_sequence_id == sequences[1]
        assert panel.session.frame_count == 1119 and "已删除录像段索引" in panel.sequence_delete_status.text()
        assert panel.teaching_editor._baseline is None and not panel.teaching_editor._spatial
        assert _project_bytes(f) == before_project
        video = video_assets(panel.session.project)[0]
        assert hashlib.sha256((store.root/video["media_path"]).read_bytes()).hexdigest() == video["media_sha256"][7:]
        # Reopen and manual selection retain the recent source-switch fix.
        panel.set_active(False); panel.set_active(True)
        assert panel.session.frame_count == 1119
        _choose(panel, f["store"].root, monkeypatch)
        assert panel.session.store.root == f["store"].root
        _choose(panel, store.root, monkeypatch)
        assert panel.session.store.root == store.root
    finally: panel.close()


def test_gameplay_refusal_and_confirmation_revision_conflict_preserve_data(recordings, qapp, monkeypatch):
    store, sequences = recordings
    panel = ProjectReplayReviewWidget(lambda: None)
    warnings = []; questions = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p,_t,text: warnings.append(text))
    try:
        panel.set_active(True); _choose(panel, store.root, monkeypatch); _wait_frame(panel, qapp)
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(sequences[0]))
        before = _snapshot(store.root)
        def concurrent(*args):
            questions.append(args)
            project = store.load()
            store.add_hard_sample(frame_id=project.frames[0].frame_id, reason="new dependent record")
            return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", concurrent)
        panel.delete_sequence_button.click()
        assert len(questions) == 1 and "REVISION_CONFLICT" in panel.sequence_delete_status.text()
        assert panel._active_sequence_id == sequences[0]
        after = _snapshot(store.root)
        assert all(after[p] == h for p,h in before.items() if p != "annotation_project.json")
        panel.delete_sequence_button.click()
        assert warnings and "HardSample 1" in warnings[-1] and len(questions) == 1
        assert _snapshot(store.root) == after
    finally: panel.close()


def test_symlinked_frame_cannot_escape_dataset(recordings, tmp_path):
    import os
    store, sequences = recordings
    preview = _preview(store, sequences[0]); target = store.root / preview.files[0][0]
    outside = tmp_path / "independent.bmp"; original = target.read_bytes(); outside.write_bytes(original)
    target.unlink()
    try: os.symlink(outside, target)
    except OSError:
        target.write_bytes(original)
        pytest.skip("Windows user lacks symbolic-link creation privilege; hardlink/path/reparse guards remain tested separately")
    # Store.load() verifies all referenced frame files before the deletion
    # preview is constructed. A symlink escaping the dataset is rejected there
    # as FRAME_PATH_ESCAPES_PROJECT; the later deletion-specific path guard is
    # correctly unreachable for this invalid source.
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_PATH_ESCAPES_PROJECT"):
        _preview(store, sequences[0])
    assert outside.read_bytes() == original


def test_confirmed_source_switch_cannot_delete_old_or_new_dataset(recordings, qapp, tmp_path, monkeypatch):
    store, sequences = recordings; f = _recorded_project(tmp_path / "project")
    panel = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    try:
        panel.set_active(True); _choose(panel, store.root, monkeypatch); _wait_frame(panel, qapp)
        before, other = _snapshot(store.root), _project_bytes(f)
        def change(*args):
            panel.open_saved_sequence(f["store"].root, "")
            return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", change)
        panel.delete_sequence_button.click()
        assert _snapshot(store.root) == before and _project_bytes(f) == other
        assert "SOURCE_CHANGED" in panel.sequence_delete_status.text()
    finally: panel.close()


def test_project_switch_while_releasing_decoder_refuses_before_commit(recordings, qapp, tmp_path, monkeypatch):
    store, sequences = recordings
    a, b = _recorded_project(tmp_path / "a"), _recorded_project(tmp_path / "b")
    manifest = [a["manifest"].manifest_path]
    panel = ProjectReplayReviewWidget(lambda: manifest[0])
    try:
        panel.set_active(True); _choose(panel, store.root, monkeypatch); _wait_frame(panel, qapp)
        before = _snapshot(store.root); before_a, before_b = _project_bytes(a), _project_bytes(b)
        worker = panel._decode_worker; join = worker.thread.join
        def switch(*args, **kwargs):
            join(*args, **kwargs)
            manifest[0] = b["manifest"].manifest_path
        monkeypatch.setattr(worker.thread, "join", switch)
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
        panel.delete_sequence_button.click()
        assert _snapshot(store.root) == before and _project_bytes(a) == before_a and _project_bytes(b) == before_b
        assert "PROJECT_CHANGED_BEFORE_COMMIT" in panel.sequence_delete_status.text()
        assert panel.session.store.root == b["store"].root
    finally: panel.close()


def test_standalone_last_sequence_and_reference_refusal(recordings, qapp, monkeypatch):
    store, sequences = recordings
    window = ReplayReviewWorkbenchWindow(store.root)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    failures = []; monkeypatch.setattr(QMessageBox, "critical", lambda _p,_t,text: failures.append(text))
    try:
        for sid in sequences:
            window.sequence_combo.setCurrentIndex(window.sequence_combo.findData(sid))
            window.delete_sequence_button.click()
        assert not failures
        assert window.session.frame_count == 0 and window.canvas._pixmap_item is None
        assert not window.delete_sequence_button.isEnabled() and window.frame_label.text() == "帧 0 / 0"
        assert not store.load().frames and not video_assets(store.load())
    finally: window.close(); window.session.close()
