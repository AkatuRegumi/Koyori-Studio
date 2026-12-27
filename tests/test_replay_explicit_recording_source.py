"""Explicit offline Replay sources under one Project, not Windows acceptance."""
from pathlib import Path
import json

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QMessageBox

from automation_studio.gameplay_video import video_assets
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp, _recorded_project, _pixels
from tests.test_gtw2_gameplay_teaching_qt import _begin, _draw
from tests.test_gtw2_temporal_spatial_teaching import moving_video, _wait

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_replay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _choose(panel, path, monkeypatch):
    errors = []
    def respond():
        picker = QApplication.activeModalWidget()
        try:
            assert isinstance(picker, QFileDialog)
            assert picker.objectName() == "gameplayReplaySourcePicker"
            assert picker.testOption(QFileDialog.DontUseNativeDialog)
            if path is None:
                picker.reject()
            else:
                picker.setDirectory(str(path))
                QTest.mouseClick(picker.findChild(QDialogButtonBox).button(QDialogButtonBox.Open), Qt.LeftButton)
        except Exception as exc:
            errors.append(exc)
            if picker: picker.reject()
    assert panel.open_dataset_button.isEnabled()
    QTimer.singleShot(0, respond)
    # A nested QFileDialog.exec() previously stalled the full regression for
    # 20 minutes without a traceback. Bound this exact test-owned modal; a
    # timeout rejects the picker and FAILS the test instead of hanging pytest.
    deadline = QTimer()
    deadline.setSingleShot(True)
    def reject_stalled_picker():
        picker = QApplication.activeModalWidget()
        errors.append(AssertionError("REPLAY_SOURCE_PICKER_MODAL_TIMEOUT"))
        if isinstance(picker, QDialog):
            picker.reject()
    deadline.timeout.connect(reject_stalled_picker)
    deadline.start(10_000)
    try:
        panel.open_dataset_button.click()
    finally:
        deadline.stop()
    assert not errors, errors


def _project_bytes(f):
    return tuple(Path(p).read_bytes() for p in (f["manifest"].manifest_path, f["context"].path,
        f["index"].path, f["store"].path))


def _wait_frame(panel, qapp):
    _wait(qapp, lambda: bool(panel._displayed_frame_id))


def test_project_two_video_directories_image_sequence_and_restart_no_context_write(moving_video, qapp, tmp_path, monkeypatch):
    source, record, seed, boxes = moving_video
    f = _recorded_project(tmp_path / "project")
    image_recording = _recorded_project(tmp_path / "image-recording")
    asset = video_assets(source.project)[0]
    second = AnnotationProjectStore(tmp_path / "second-video")
    second.import_video_recording(source.store.root / asset["media_path"], source.store.root / asset["index_path"], asset,
        new_project={"project_id": "recording.second", "display_name": "Second saved video", "classes": []})
    before = _project_bytes(f); source_before = source.store.path.read_bytes(); second_before = second.path.read_bytes()
    panel = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    try:
        panel.set_active(True)
        assert panel.session.store.root == f["store"].root and panel.session.current_view().annotations
        _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        assert panel.session.store.root == source.store.root
        assert not panel.session.current_view().annotations and panel.evidence_widget.count() == 1
        text = panel.source_label.text()
        assert all(s in text for s in (str(source.store.root), source.project.display_name, record.sequence_id, "9 帧", "H.264", "显式打开录像"))
        panel.timeline_slider.setValue(8); _wait_frame(panel, qapp)
        assert panel.session.current_video_time_us() == 801000 and "0.801000" in panel.time_label.text()
        # PT1 is usable on the explicit source while Project association stays intact.
        panel.timeline_slider.setValue(0); _wait_frame(panel, qapp)
        editor = _begin(panel, qapp, 1); editor.end_frame.setValue(9)
        editor.spatial_role.setCurrentIndex(editor.spatial_role.findData("player"))
        _draw(panel, qapp, start=(boxes[0].x, boxes[0].y), end=(boxes[0].x+boxes[0].width, boxes[0].y+boxes[0].height))
        editor.review_region_button.click(); editor.track_frames.setValue(8); editor.track_button.click()
        _wait(qapp, lambda: editor._proposal_worker is None)
        assert editor._baseline and editor._spatial
        old_session, worker, decoder = panel.session, panel._decode_worker, panel.session._video_decoder
        # This transition deliberately abandons an unsaved teaching draft.
        # The product correctly asks for consent; answer that *specific* Qt
        # confirmation instead of leaving a modal QMessageBox waiting forever.
        discard_prompts = []
        def accept_explicit_draft_discard(parent, title, message, buttons, default):
            discard_prompts.append((title, message))
            assert title == "放弃未保存教学？" and "草稿" in message
            assert buttons == (QMessageBox.Yes | QMessageBox.No)
            return QMessageBox.Yes
        with monkeypatch.context() as confirming:
            confirming.setattr(QMessageBox, "question", accept_explicit_draft_discard)
            _choose(panel, second.root, monkeypatch)
        assert len(discard_prompts) == 1
        assert panel._displayed_frame_id == "" and panel.canvas._pixmap_item is None
        assert editor._baseline is None and not editor._spatial and not editor._baseline_viewed
        _wait_frame(panel, qapp)
        _wait(qapp, lambda: not worker.thread.is_alive())
        assert decoder.stats()["bytes"] == 0 and panel.session.project.project_id == "recording.second"
        assert "Second saved video" in panel.source_label.text()
        # Two videos with shared frame IDs must still reset source/cache/context.
        _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        assert panel.session is not old_session and panel.session.current_video_time_us() == 0
        _choose(panel, image_recording["store"].root, monkeypatch); _wait_frame(panel, qapp)
        assert panel.session.store.root == image_recording["store"].root
        assert "离散图像帧" in panel.source_label.text() and panel.session.current_video_time_us() is None
        assert panel.session.current_view().annotations and not panel.teaching_editor._spatial
        _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        panel.set_active(False); panel.set_active(True); _wait_frame(panel, qapp)
        assert panel.session.store.root == source.store.root
        assert _project_bytes(f) == before and source.store.path.read_bytes() == source_before
        assert second.path.read_bytes() == second_before
    finally: panel.close()
    # New GUI process/widget has no hidden remembered override; one normal
    # picker action reopens the saved video, without a recording or Context edit.
    restarted = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    try:
        restarted.set_active(True)
        assert "Project Training Dataset" in restarted.source_label.text()
        _choose(restarted, source.store.root, monkeypatch); _wait_frame(restarted, qapp)
        assert restarted.session.frame_count == 9 and "H.264" in restarted.source_label.text()
        assert _project_bytes(f) == before
    finally: restarted.close(); source.close()


@pytest.mark.parametrize("fault", ["missing_dataset", "missing_media", "missing_sequence", "replaced_identity"])
def test_explicit_failure_never_falls_back_to_project_or_keeps_old_pixels(moving_video, qapp, tmp_path, monkeypatch, fault):
    source, record, _, _ = moving_video
    f = _recorded_project(tmp_path / "project")
    before = _project_bytes(f)
    panel = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    try:
        panel.set_active(True); _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        if fault == "missing_dataset":
            missing = tmp_path / "missing"; missing.mkdir()
            _choose(panel, missing, monkeypatch)
            expected_root = missing
        elif fault == "missing_media":
            asset = video_assets(source.project)[0]
            path = source.store.root / asset["media_path"]
            # Windows denies renaming an AV-open movie. Simulate a source
            # removed between Replay closes/reopens, not a forbidden OS move.
            old_worker = panel._decode_worker
            panel.set_active(False); source.close()
            _wait(qapp, lambda: not old_worker.thread.is_alive())
            path.rename(path.with_suffix(".unavailable"))  # only pytest-owned evidence
            panel.set_active(True); expected_root = source.store.root
        elif fault == "missing_sequence":
            panel.open_saved_sequence(source.store.root, "video.missing")
            expected_root = source.store.root
        else:
            other = AnnotationProjectStore(tmp_path / "replacement")
            other.create(project_id="foreign.replacement", display_name="Different identity", classes=[])
            source.store.path.write_bytes(other.path.read_bytes())
            panel.refresh_source(force=True); expected_root = source.store.root
        assert panel.session is None and panel.canvas._pixmap_item is None
        assert panel._displayed_frame_id == "" and panel.sequence_combo.count() == 0
        assert panel.evidence_widget.count() == 0 and not panel.teaching_editor._spatial
        assert str(expected_root) in panel.source_label.text() and panel.empty_label.text()
        panel.refresh_source(force=True)
        assert panel.session is None and panel._standalone_dataset == expected_root
        assert _project_bytes(f) == before
    finally: panel.close(); source.close()


@pytest.fixture(params=[(1089, 64, 48), (17, 96, 64)])
def saved_manual_video(tmp_path, request):
    from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
    count, width, height = request.param
    scratch = tmp_path / "encode-manual"
    scratch.mkdir()
    writer = CompressedVideoWriter(scratch, sequence_id=f"video.{count:032x}",
        width=width, height=height, source={"kind": "isolated-regression"},
        options=VideoRecordingOptions(duration_s=600, prefer_nvenc=False, min_free_bytes=0, segment_s=60))
    end_pts_us = 54_000_000 if count == 1089 else 800_000
    for i in range(count):
        pixel = bytes(((i*17) % 256, (i*31) % 256, (i*43) % 256))
        pts_us = i * end_pts_us // (count - 1)
        writer.write(pixel * width * height, 700 + pts_us / 1_000_000, f"source.{count}.{i}", i+1)
    media, index, asset = writer.finalize()
    store = AnnotationProjectStore(tmp_path / f"已保存录像 {count}")
    store.import_video_recording(media, index, asset,
        new_project={"project_id": f"manual.dataset.{count}", "display_name": f"Saved video {count}", "classes": []})
    return store, asset, count, end_pts_us


def test_manual_picker_inside_gameplay_modal_loop_opens_without_recording(saved_manual_video, qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QComboBox
    from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
    from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
    from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
    from tests.test_gtw1_gameplay_replay_timeline import RecordingController, _select_product_roles
    from automation_studio.koyori_project_context import ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET

    source, asset, count, end_pts_us = saved_manual_video
    f = _recorded_project(tmp_path / 'project')
    _select_product_roles(f, (ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET))
    before = _project_bytes(f)
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = RecordingController(owner, f['manifest'].manifest_path)
    dialog = open_gameplay_trial_workbench(None, controller)
    panel = dialog.findChild(ProjectReplayReviewWidget)
    picked = []
    original_handoff = panel.open_saved_sequence
    handoffs = []
    def handoff(*args):
        handoffs.append(args)
        return original_handoff(*args)
    monkeypatch.setattr(panel, "open_saved_sequence", handoff)
    def accept_picker():
        picker = qapp.activeModalWidget()
        assert isinstance(picker, QFileDialog)
        # Exercise the actual Qt dialog return and nested event loop, instead
        # of stubbing the directory result as the predecessor tests did.
        dialog._v490_poll_timer.timeout.emit()
        picker.setDirectory(str(source.root))
        picked.append(picker.selectedFiles())
        QTest.mouseClick(picker.findChild(QDialogButtonBox).button(QDialogButtonBox.Open), Qt.LeftButton)
    try:
        qapp.processEvents()
        mode = dialog.findChild(QComboBox, 'gameplayViewMode')
        mode.setCurrentIndex(mode.findData('REPLAY'))
        assert panel.session.store.root == f['store'].root
        old = panel.session
        QTimer.singleShot(50, accept_picker)
        panel.open_dataset_button.click()
        _wait_frame(panel, qapp)
        assert picked and Path(picked[-1][0]) == source.root
        assert len(handoffs) == 1 and Path(handoffs[0][0]) == source.root and handoffs[0][1] == ""
        assert panel.session is not old and panel.session.store.root == source.root, panel.empty_label.text()
        assert panel._active_sequence_id == asset['sequence_id']
        assert panel.session.frame_count == count and panel.timeline_slider.maximum() == count - 1
        assert not panel.session.current_view().annotations
        assert str(source.root) in panel.source_label.text() and f"{count} 帧" in panel.source_label.text()
        assert "H.264" in panel.source_label.text()
        panel.timeline_slider.setValue(count - 1)
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert panel.session.current_video_time_us() == end_pts_us
        dialog._v490_poll_timer.timeout.emit()
        assert panel.session.store.root == source.root
        mode.setCurrentIndex(mode.findData('LIVE'))
        mode.setCurrentIndex(mode.findData('REPLAY'))
        _wait_frame(panel, qapp)
        assert panel.session.store.root == source.root
        assert dialog._gtw12_recording_state['job'] is None
        assert _project_bytes(f) == before
    finally:
        dialog.close(); qapp.processEvents(); owner.close()


def test_picker_handoff_failure_clears_old_source_and_survives_refresh(qapp, tmp_path, monkeypatch):
    f = _recorded_project(tmp_path / 'project')
    before = _project_bytes(f)
    panel = ProjectReplayReviewWidget(lambda: f['manifest'].manifest_path)
    try:
        panel.set_active(True)
        assert panel.session is not None
        # Inject a malformed acceptance at the dialog boundary only. It cannot
        # authorize a source or allow the periodic refresh to hide the failure.
        with monkeypatch.context() as fault:
            fault.setattr(QFileDialog, 'exec', lambda self: QFileDialog.Accepted)
            fault.setattr(QFileDialog, 'selectedFiles', lambda self: [])
            panel.open_dataset_button.click()
        assert panel.session is None and panel.canvas._pixmap_item is None
        assert 'REPLAY_REVIEW_DIRECTORY_SELECTION_EMPTY' in panel.empty_label.text()
        panel.refresh_source()
        assert panel.session is None and '目录选择/移交' in panel.empty_label.text()
        _choose(panel, f['store'].root, monkeypatch)
        assert panel.session is not None and not panel._selection_error
        assert _project_bytes(f) == before
    finally: panel.close()


def test_manual_mixed_recording_changes_source_before_selecting_video(moving_video, qapp, tmp_path, monkeypatch):
    from automation_studio.live_capture_label_mode import LiveCaptureLabelSession
    from tests.test_layer5c_live_capture_label_mode import FakeMssProvider
    from tests.test_v4_500_dnf_yolo_training_sequence_intake import BLUEPRINT
    source, record, _, _ = moving_video
    root = source.store.root
    source.close()
    with LiveCaptureLabelSession(root, BLUEPRINT, mss_provider=FakeMssProvider(72, 112)) as capture:
        capture.start()
        capture.start_sequence_recording(max_frames=3)
        for _ in range(3): capture.capture_once()
        tail = capture.commit_sequence_recording()
    f = _recorded_project(tmp_path / 'project')
    before = _project_bytes(f)
    recording_bytes = source.store.path.read_bytes()
    panel = ProjectReplayReviewWidget(lambda: f['manifest'].manifest_path)
    try:
        panel.set_active(True)
        _choose(panel, root, monkeypatch)
        _wait_frame(panel, qapp)
        assert panel.session.store.root == root and panel.session.frame_count == 12
        assert {s.sequence_id for s in panel.session.capture_sequences()} == {tail.sequence_id, record.sequence_id}
        assert str(root) in panel.source_label.text()
        # A directory containing both kinds is already selected correctly;
        # choosing its video is a separate operation, not a source repair.
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(tail.sequence_id))
        assert panel.timeline_slider.maximum() == 2 and '离散图像帧' in panel.source_label.text()
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(record.sequence_id))
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert panel.timeline_slider.maximum() == 8 and 'H.264' in panel.source_label.text()
        panel.timeline_slider.setValue(8)
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert panel.session.current_video_time_us() == 801000
        assert source.store.path.read_bytes() == recording_bytes and _project_bytes(f) == before
    finally: panel.close()


def test_picker_cancel_project_switch_and_same_path_identity_fence(moving_video, qapp, tmp_path, monkeypatch):
    source, record, _, _ = moving_video
    a = _recorded_project(tmp_path / "a"); b = _recorded_project(tmp_path / "b")
    manifest = [a["manifest"].manifest_path]
    before_a, before_b = _project_bytes(a), _project_bytes(b)
    panel = ProjectReplayReviewWidget(lambda: manifest[0])
    try:
        panel.set_active(True); _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        selected_session, pixels = panel.session, _pixels(panel)
        _choose(panel, None, monkeypatch)
        assert panel.session is selected_session and _pixels(panel) == pixels
        # Manifest directory aliases mean the same Project, not an implicit reset.
        manifest[0] = a["manifest"].project_root
        panel.refresh_source(); assert panel.session is selected_session
        manifest[0] = b["manifest"].manifest_path; panel.refresh_source()
        assert panel._standalone_dataset is None and panel.session.store.root == b["store"].root
        assert "Project Training Dataset" in panel.source_label.text()
        assert panel.teaching_editor._baseline is None
        _choose(panel, source.store.root, monkeypatch); _wait_frame(panel, qapp)
        payload = json.loads(Path(manifest[0]).read_text(encoding="utf-8"))
        payload["project_id"] = "kproj_" + "7" * 32
        Path(manifest[0]).write_text(json.dumps(payload), encoding="utf-8")
        panel.refresh_source()
        assert panel._standalone_dataset is None and panel.session is None
        assert panel.canvas._pixmap_item is None
        assert _project_bytes(a) == before_a
        assert _project_bytes(b)[1:] == before_b[1:]  # only deliberate fixture manifest change
    finally: panel.close(); source.close()
