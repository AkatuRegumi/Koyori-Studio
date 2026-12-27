"""Real codec/container/Store/Replay, with recorded OS capture boundaries.

No game input or synthetic claim of Windows long-duration acceptance.
"""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys
import time

import pytest
from PySide6.QtWidgets import QFileDialog, QPushButton, QComboBox, QLabel

from automation_studio.authoritative_video_recording import (
    AuthoritativeVideoRecording, CompressedVideoWriter, VideoRecordingOptions, choose_encoder,
    video_recording_reason_message,
)
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.authoritative_visual_recording import inspect_recording_location
from automation_studio.gameplay_video import VIDEO_KEY, VideoDecoder, file_hash, read_index, video_assets
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames, teaching_records
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp, _pixels
from tests.test_gtw11_windows_live_target_recovery import resident_live
from tests.test_vf1_continuous_visual_capture import capture_owner, _start_resident, wait_until
from tests.test_gtw12_live_recording_replay import _wait

REGRESSION_META = {"tiers": ("focused",), "area": "authorized_video", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def options(**changes):
    return replace(VideoRecordingOptions(duration_s=600, min_free_bytes=0, prefer_nvenc=False, segment_s=1), **changes)


def test_missing_video_component_explains_frame_recording_without_starting_capture(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "av", None)
    with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CODEC_DEPENDENCY_MISSING") as missing:
        choose_encoder(tmp_path, 64, 64, options())
    reason = f"VIDEO_ENCODING_OR_SAVE_FAILED:{type(missing.value).__name__}:{missing.value}"
    message = video_recording_reason_message(reason)
    assert "视频组件" in message and "逐帧录制" in message
    assert "恢复" not in message and not list(tmp_path.iterdir())


def fresh_anchor(client, target):
    # Subscription is not capture; await a subsequent owned publication.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        frame = client.poll_latest(window_target=target)
        if frame.updated: return frame
        time.sleep(.01)
    pytest.fail("formal Resident did not publish fresh authorized pixels")


@pytest.fixture(params=[(64, 48), (96, 64)])
def encoded(tmp_path, request):
    width, height = request.param
    scratch = tmp_path / "encode"
    scratch.mkdir()
    writer = CompressedVideoWriter(scratch, sequence_id="video." + "a" * 32,
        width=width, height=height, source={"window_target": {"lease_id": "recorded.lease"}, "authority_epoch": 5}, options=options())
    offsets = (0, .039, .111, 1.003, 1.059, 130.079)
    for index, offset in enumerate(offsets):
        writer.write(bytes([20 + index * 25]) * width * height * 3, 500 + offset, f"frame.{index}", index + 1)
    media, index, asset = writer.finalize()
    return writer, media, index, asset


def publish(encoded, root):
    writer, media, index, asset = encoded
    store = AnnotationProjectStore(root)
    project = store.import_video_recording(media, index, asset,
        new_project={"project_id": "video.dataset", "display_name": "Video", "classes": []})
    return store, project


def test_h264_vfr_segments_cross_old_duration_limit_and_random_decode(encoded, tmp_path):
    writer, media, index, asset = encoded
    assert asset["duration_us"] == 130_079_000 > 120_000_000
    assert asset["frame_count"] == 6 and asset["stats"]["segment_count"] == 3
    assert media.stat().st_size < asset["width"] * asset["height"] * 3 * 6
    rows = read_index(index, frame_count=6)
    assert [r[0] for r in rows] == [0, 39000, 111000, 1003000, 1059000, 130079000]
    decoder = VideoDecoder(writer.root, asset)
    try:
        pixels = [decoder.decode(i) for i in (0, 1, 5, 2, 3, 0)]
        assert pixels[0] == pixels[-1] and len(set(pixels[:-1])) == 5
    finally: decoder.close()
    # Independent saved file remains decodable, no image sequence generated.
    assert not list(writer.root.glob("*.bmp")) and not list(writer.root.glob("*.png"))


def test_video_dataset_relocatable_and_teaching_roundtrip_drift_rejected(encoded, tmp_path):
    store, project = publish(encoded, tmp_path / "dataset")
    assert not project.frames  # no fabricated still images in the training dataset
    sequence = video_assets(project)[0]["sequence_id"]
    frames = sequence_frames(project, sequence)
    record = make_teaching_record(project, sequence_id=sequence, start_frame_id=frames[1].frame_id,
        end_frame_id=frames[4].frame_id, kind="danger_action", description="attack preparation",
        suggestion="human advice", review_status="human_reviewed")
    committed = store.save_gameplay_teaching(record, expected_revision=project.revision, expected_project_hash=project.project_hash)
    assert len(teaching_records(committed)) == 1 and not committed.annotations
    store.save_gameplay_teaching(record, expected_revision=committed.revision,
        expected_project_hash=committed.project_hash, expected_record_revision=1)
    assert store.load().revision == committed.revision
    moved = tmp_path / "portable"
    shutil.copytree(store.root, moved)
    replay = ReplayReviewSession(moved)
    try:
        assert replay.frame_count == 6
        replay.seek_frame(frames[4].frame_id)
        pixels = replay.current_image_bytes()
        assert replay.current_video_time_us() == 1059000 and pixels[:2] == b"BM"
        assert replay.current_view().schema == "replay_review_session_v0_1"
        replay.reload()
        assert replay.current_frame_id == frames[4].frame_id
        assert len(replay.store.read_gameplay_teaching(sequence, expected_project_id=project.project_id)) == 1
        path = moved / video_assets(committed)[0]["media_path"]
        path.write_bytes(path.read_bytes() + b"foreign modification")
        with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CONTENT_CHANGED"):
            replay.current_image_bytes()
        with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CONTENT_CHANGED"):
            replay.store.read_gameplay_teaching(sequence, expected_project_id=project.project_id)
    finally: replay.close()


def test_dataset_atomic_failure_no_empty_success_and_original_bytes_preserved(encoded, tmp_path, monkeypatch):
    root = tmp_path / "new"
    store = AnnotationProjectStore(root)
    _, media, index, asset = encoded
    monkeypatch.setattr(store, "_atomic_write_unlocked", lambda _: (_ for _ in ()).throw(OSError("disk write failed")))
    with pytest.raises(OSError, match="disk write failed"):
        store.import_video_recording(media, index, asset,
            new_project={"project_id": "dataset", "display_name": "Dataset", "classes": []})
    assert not store.path.exists() and not list(root.rglob("*.mp4"))
    ordinary = tmp_path / "ordinary"
    ordinary.mkdir(); (ordinary / "keep.txt").write_bytes(b"user file")
    ordinary_store = AnnotationProjectStore(ordinary)
    with pytest.raises(TrainingDatasetProjectError, match="VIDEO_NEW_LOCATION_NOT_EMPTY"):
        ordinary_store.import_video_recording(media, index, asset,
            new_project={"project_id": "dataset", "display_name": "Dataset", "classes": []})
    assert (ordinary / "keep.txt").read_bytes() == b"user file" and not ordinary_store.path.exists()


@pytest.mark.parametrize("cause", ["disk", "byte", "timestamp", "frame_id", "sequence", "encoder"])
def test_writer_failure_preserves_closed_recoverable_mp4(tmp_path, monkeypatch, cause):
    writer = CompressedVideoWriter(tmp_path, sequence_id="video." + "c" * 32, width=64, height=48,
        source={"lease": "one"}, options=options())
    writer.write(bytes(64 * 48 * 3), 50, "f.1", 1)
    writer.close_segment()
    closed = tmp_path / "segment-00000.mp4"
    before = closed.read_bytes()
    if cause == "disk": monkeypatch.setattr(shutil, "disk_usage", lambda _: type("D", (), {"free": 0})())
    if cause == "byte": writer.options = options(max_bytes=1024**2); (tmp_path / "recording.mp4").write_bytes(bytes(1024**2))
    if cause == "encoder": monkeypatch.setattr(writer, "_container", type("Broken", (), {})()); writer._segment_origin = 0
    with pytest.raises(Exception):
        writer.write(bytes(64 * 48 * 3), 50 if cause == "timestamp" else 50.04,
            "f.1" if cause == "frame_id" else "f.2", 1 if cause == "sequence" else 2)
    assert closed.read_bytes() == before and json.loads((tmp_path / "recovery.json").read_text())["segments"][0]["sha256"] == file_hash(closed)
    from automation_studio.gameplay_video import video_dependency
    with video_dependency().open(str(closed)) as container: assert next(container.decode(video=0)).width == 64


def test_nvenc_failure_is_explicit_and_software_fallback_encodes_decodes(tmp_path, monkeypatch):
    import automation_studio.authoritative_video_recording as module
    original = module._stream
    def stream(container, codec, *args):
        if codec == "h264_nvenc": raise RuntimeError("recorded device unavailable")
        return original(container, codec, *args)
    monkeypatch.setattr(module, "_stream", stream)
    codec, reason = choose_encoder(tmp_path, 64, 48, options(prefer_nvenc=True))
    assert codec == "libx264" and "recorded device unavailable" in reason
    assert not list(tmp_path.iterdir())


def test_renewal_keeps_single_capture_owner_and_short_limit(capture_owner, monkeypatch):
    import automation_studio.capture_backend_v2_runtime as module
    session, producer, _handoff = capture_owner
    health = {"admitted": True}
    now = module.monotonic()
    session.request_continuous("long-video", fps=30, duration_s=120, session_duration_s=600, admission_guard=lambda: health)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    worker = session._continuous_worker
    # Accelerated lease clock only while owning the same lock: the real producer
    # cannot run against an artificial clock or manufacture high-FPS evidence.
    with session._capture_condition:
        with monkeypatch.context() as patch:
            patch.setattr(module, "monotonic", lambda: now + 60)
            renewed = session.renew_continuous("long-video")["demands"]["long-video"]
            assert now + 179 < renewed["expires_at_monotonic"] <= now + 180.01
            patch.setattr(module, "monotonic", lambda: now + 130)
            assert session.renew_continuous("long-video")["demands"]["long-video"]["renewals"] == 2
            assert session._continuous_worker is worker
            health.update(admitted=False, reason="HEALTH_REVOKED")
            session.request_continuous("long-video", fps=30, duration_s=120, session_duration_s=600,
                admission_guard=lambda: {"admitted": True})
            with pytest.raises(RuntimeError, match="HEALTH_REVOKED"): session.renew_continuous("long-video")
    session.release_continuous("long-video")
    assert producer.max_active == 1 and not session.continuous_snapshot()["active"]
    with pytest.raises(RuntimeError, match="EXPIRED_OR_REVOKED"): session.renew_continuous("long-video")
    with pytest.raises(ValueError, match="BUDGET_INVALID"):
        session.request_continuous("bad", fps=30, duration_s=121, admission_guard=lambda: health)


@pytest.mark.parametrize("preset", [600, 1800, 3600])
def test_long_deadline_is_fixed_and_repeat_request_never_extends(capture_owner, monkeypatch, preset):
    import automation_studio.capture_backend_v2_runtime as module
    session, _, _ = capture_owner
    session.request_continuous("video", fps=30, duration_s=120, session_duration_s=preset, admission_guard=lambda: {"admitted": True})
    original = session.continuous_snapshot()["demands"]["video"]
    session.request_continuous("video", fps=30, duration_s=120, session_duration_s=preset, admission_guard=lambda: {"admitted": True})
    assert session.continuous_snapshot()["demands"]["video"] == original
    with session._capture_condition, monkeypatch.context() as patch:
        patch.setattr(module, "monotonic", lambda: original["session_deadline_monotonic"] + .01)
        with pytest.raises(RuntimeError, match="EXPIRED_OR_REVOKED"): session.renew_continuous("video")
    session.release_continuous("video")


@pytest.mark.parametrize("window", [0, 1])
def test_formal_resident_to_h264_dataset_replay_and_low_ai(resident_live, tmp_path, window):
    f = resident_live
    target_window = (f.first, f.second)[window]
    _start_resident(f, target_window)
    client = AuthoritativeVisualLiveClient(f.controller)
    client.start()
    target = f.controller.window_target_status()
    anchor = fresh_anchor(client, target)
    root = tmp_path / "video-dataset"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    before = f.environment.snapshot().observation_count
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 8 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        f.grab.color = (20, 90, 160)
        wait_until(lambda: job.snapshot()["written_frames"] >= 12)
        job.stop_and_save(target=f.controller.window_target_status())
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        assert f.environment.snapshot().observation_count - before <= 6
        assert (job.store.root / job.snapshot()["saved"]["media_path"]).is_file()
        assert not f.environment.continuous_visual_snapshot()["active"]
        project = job.store.load()
        asset = video_assets(project)[0]
        assert asset["source"]["window_target"]["runtime_lease"]["lease_id"] == target["runtime_lease"]["lease_id"]
        replay = ReplayReviewSession(root)
        try:
            first = replay.current_image_bytes()
            replay.seek_index(replay.frame_count - 1)
            assert replay.current_image_bytes() != first
            assert replay.current_video_time_us() > 0
        finally: replay.close()
        assert not Path(job.snapshot()["recovery_directory"]).exists()
        assert f.windows.foreground_calls == 0 and not f.host.health().active_run_id
    finally:
        job.abort("cleanup"); job._worker.join(6); client.stop()
        assert not job._reader.is_alive() and not job._worker.is_alive()


@pytest.mark.parametrize("boundary", ["cancel", "target", "runner", "shutdown", "renewal"])
def test_recording_interruption_never_publishes_success_and_retains_valid_segments(resident_live, tmp_path, monkeypatch, boundary):
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "unsaved"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 3 or job.snapshot()["done"])
        assert not job.snapshot()["done"], job.snapshot()
        if boundary == "cancel": job.abort("explicit cancel")
        if boundary == "target": f.controller.bind_window_target_selected(hwnd=f.second.hwnd)
        if boundary == "runner": f.host.enter_active_task_observation_handoff("exact-run")
        if boundary == "shutdown": f.host.shutdown()
        if boundary == "renewal":
            # A rejected formal owner renewal is terminal, never consumer-ID rotation.
            monkeypatch.setattr(f.controller, "authoritative_visual_renew", lambda **_: (_ for _ in ()).throw(RuntimeError("RENEWAL_REJECTED")))
            job._next_renewal_at = 0
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] != "SAVED" and not job.store.path.exists()
        scratch = Path(job.snapshot()["recovery_directory"])
        assert list(scratch.glob("segment-*.mp4")) and (scratch / "recovery.json").is_file()
        assert not f.environment.continuous_visual_snapshot()["active"]
    finally:
        job.abort("cleanup"); job._worker.join(6)
        if boundary == "runner": f.host.exit_active_task_observation_handoff("exact-run")
        client.stop()


def test_existing_replay_video_controls_teaching_and_source_retirement(encoded, tmp_path, qapp):
    store, _ = publish(encoded, tmp_path / "dataset")
    panel = ProjectReplayReviewWidget(lambda: None)
    panel.open_saved_sequence(store.root, encoded[3]["sequence_id"])
    panel.set_active(True)
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        assert panel.session is not None and panel.timeline_slider.maximum() == 5
        first = _pixels(panel)
        panel.next_button.click()
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert panel.timeline_slider.value() == 1 and _pixels(panel) != first
        panel.previous_button.click()
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert _pixels(panel) == first
        panel.timeline_slider.setValue(4)
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert "1.059000s" in panel.time_label.text()
        panel.teaching_button.click()
        editor = panel.teaching_editor
        editor.description.setPlainText("Boss wind-up")
        editor.save_button.click()
        assert len(teaching_records(panel.session.project)) == 1
        panel.play_button.click(); assert panel._playback_timer.isActive()
        panel.play_button.click(); assert not panel._playback_timer.isActive()
        panel.set_active(False)
        assert panel.session is None and panel.canvas._pixmap_item is None and not panel._playback_timer.isActive()
        panel.set_active(True)
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        assert len(teaching_records(panel.session.project)) == 1
    finally: panel.close(); panel.set_active(False)


@pytest.mark.parametrize("window", [0, 1])
def test_actual_gameplay_signals_live_record_save_replay_teaching(resident_live, tmp_path, qapp, monkeypatch, window):
    from tests.test_gtw12_live_recording_replay import _wait
    f = resident_live; _start_resident(f, (f.first, f.second)[window])
    destination = tmp_path / "explicit-destination"
    destination.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(destination))
    import automation_studio.gameplay_trial_workbench as module
    # The normal UI option constructor, with only the hardware preference changed
    # for a portable software-encoding gate. No product success or frame mock.
    original_options = VideoRecordingOptions
    monkeypatch.setattr("automation_studio.authoritative_video_recording.VideoRecordingOptions",
        lambda **kwargs: original_options(**{**kwargs, "prefer_nvenc": False, "min_free_bytes": 0}))
    dialog = open_gameplay_trial_workbench(None, f.controller)
    try:
        from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
        _wait(qapp, lambda: dialog.findChild(AuthoritativeLiveCanvasWidget)._image is not None)
        _wait(qapp, lambda: dialog.findChild(QPushButton, "gameplayRecordingLocation").isEnabled())
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        recording_mode = dialog.findChild(QComboBox, "gameplayRecordingMode")
        assert recording_mode.currentData() == "frames"
        recording_mode.setCurrentIndex(recording_mode.findData("video"))
        _wait(qapp, lambda: dialog.findChild(QPushButton, "gameplayVideoRecordingStart").isEnabled())
        assert dialog.findChild(QPushButton, "gameplayVideoRecordingStart").isVisible()
        assert not dialog.findChild(QPushButton, "gameplayRecordingStart").isVisible()
        assert dialog.findChild(QComboBox, "gameplayVideoDuration").currentData() == 1800
        dialog.findChild(QPushButton, "gameplayVideoRecordingStart").click()
        job = dialog._gtw12_recording_state["job"]
        assert not recording_mode.isEnabled()
        assert isinstance(job, AuthoritativeVideoRecording), dialog.findChild(QLabel, "gameplayRecordingStatus").text()
        _wait(qapp, lambda: job.snapshot()["written_frames"] >= 6 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        dialog.findChild(QPushButton, "gameplayRecordingSave").click()
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        dialog._v490_poll_timer.timeout.emit()
        replay = dialog.findChild(ProjectReplayReviewWidget)
        assert replay.session and replay._active_sequence_id == job.sequence_id
        _wait(qapp, lambda: bool(replay._displayed_frame_id))
        assert replay.play_button.isEnabled() and replay.session.current_image_bytes()[:2] == b"BM"
        replay.timeline_slider.setValue(3)
        _wait(qapp, lambda: replay._displayed_frame_id == replay.session.current_frame_id)
        replay.teaching_button.click()
        replay.teaching_editor.description.setPlainText("human gameplay advice")
        replay.teaching_editor.save_button.click()
        assert len(teaching_records(replay.session.project)) == 1
        assert "视频范围 PTS" in replay.teaching_editor.video_range_label.text()
        dialog.findChild(QComboBox, "gameplayViewMode").setCurrentIndex(0)
        assert replay.session is None and replay.canvas._pixmap_item is None
        assert not f.environment.continuous_visual_snapshot()["active"] and f.windows.foreground_calls == 0
    finally:
        dialog.close(); qapp.processEvents()
        job = dialog._gtw12_recording_state["job"]
        if job: job.abort("cleanup"); job._worker.join(6)


def test_explicit_recovery_uses_same_store_without_new_capture(resident_live, tmp_path, monkeypatch):
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "recover"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 4)
        job.abort("human cancelled")
        wait_until(lambda: job.snapshot()["done"])
        scratch = Path(job.snapshot()["recovery_directory"])
        (scratch / "unrelated-user.txt").write_bytes(b"preserve user file")
        assert not job.store.path.exists()
        monkeypatch.setattr(f.controller, "authoritative_visual_subscribe",
            lambda **_: pytest.fail("offline recovery requested capture"))
        job.recover_confirmed_segments()
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()["reason"]
        asset = video_assets(job.store.load())[0]
        assert asset["stats"]["completion"] == "recovered_partial"
        assert asset["stats"]["interruption_reason"] == "human cancelled"
        assert (scratch / "unrelated-user.txt").read_bytes() == b"preserve user file"
        assert not (scratch / "recording.mp4").exists()
    finally:
        job.abort("cleanup"); job._worker.join(6); client.stop()


def test_authenticated_owner_renewal_exact_scope_and_foreign_lease_rejected(resident_live):
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller, consumer_id="authorized-long-video")
    try:
        result = client.start(continuous_fps=30, duration_s=120, session_duration_s=600)
        initial = result["subscription"]["continuous_visual"]["demands"][client.consumer_id]
        scope = f.controller.authoritative_visual_renew(consumer_id=client.consumer_id)["continuous_visual"]
        assert scope["demands"][client.consumer_id]["renewals"] == 1
        assert scope["demands"][client.consumer_id]["session_deadline_monotonic"] == initial["session_deadline_monotonic"]
        assert scope["active"] and len(scope["demands"]) == 1
        f.controller.bind_window_target_selected(hwnd=f.second.hwnd)
        with pytest.raises(Exception): f.controller.authoritative_visual_renew(consumer_id=client.consumer_id)
        assert not f.environment.continuous_visual_snapshot()["active"]
        assert f.windows.foreground_calls == 0
    finally: client.stop()


@pytest.mark.parametrize("field,value", [("media_path", "../foreign.mp4"), ("frame_count", True),
    ("duration_us", 3600000001), ("encoder", "fake_success"), ("index_sha256", "unverified")])
def test_asset_contract_rejects_invalid_resource(encoded, tmp_path, field, value):
    writer, media, index, asset = encoded
    invalid = {**asset, field: value}
    store = AnnotationProjectStore(tmp_path / "rejected")
    with pytest.raises(TrainingDatasetProjectError):
        store.import_video_recording(media, index, invalid,
            new_project={"project_id": "invalid", "display_name": "Invalid", "classes": []})
    assert not store.path.exists()


def test_architecture_video_consumers_have_no_capture_runner_or_store_owner():
    import ast
    root = Path(__file__).resolve().parents[1]
    for name in ("authoritative_video_recording", "gameplay_video"):
        source = (root / "automation_studio" / f"{name}.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert not imports.intersection({"automation_studio.capture_backend_v2_runtime",
            "automation_studio.capture_backend_product", "automation_studio.runtime_plan.runner",
            "automation_studio.input_ownership", "automation_studio.resident_environment_context"})
        assert not any(isinstance(node, ast.Attribute) and node.attr in {
            "capture_frame", "capture_once", "observe_fresh", "run_canonical_product", "dispatch_input"}
            for node in ast.walk(tree))
        assert not any(isinstance(node, ast.ClassDef) and node.name.endswith("Store") for node in ast.walk(tree))


@pytest.mark.parametrize("phase", ["finalize", "commit"])
def test_cancel_terminal_before_or_after_actual_dataset_commit_boundary(resident_live, tmp_path, monkeypatch, phase):
    import threading
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    job = AuthoritativeVideoRecording(tmp_path / "save-boundary", controller=f.controller,
        target=target, anchor=anchor, location=inspect_recording_location(tmp_path / "save-boundary"), options=options())
    entered, finish = threading.Event(), threading.Event()
    if phase == "finalize":
        original = CompressedVideoWriter.finalize
        def slow_finalize(writer):
            entered.set(); assert finish.wait(3)
            return original(writer)
        monkeypatch.setattr(CompressedVideoWriter, "finalize", slow_finalize)
    else:
        original = job.store.import_video_recording
        def slow_commit(*args, **kwargs):
            entered.set(); assert finish.wait(3)
            return original(*args, **kwargs)
        monkeypatch.setattr(job.store, "import_video_recording", slow_commit)
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 3)
        job.stop_and_save(target=f.controller.window_target_status())
        assert entered.wait(3)
        job.abort("cancel during Save")
        finish.set()
        wait_until(lambda: job.snapshot()["done"])
        if phase == "finalize":
            assert job.snapshot()["state"] == "ABORTED" and not job.store.path.exists()
            assert "cancel during Save" in job.snapshot()["reason"]
        else:
            assert job.snapshot()["state"] == "SAVED" and len(video_assets(job.store.load())) == 1
            assert (job.store.root / job.snapshot()["saved"]["media_path"]).is_file()
        assert not f.environment.continuous_visual_snapshot()["active"]
    finally:
        finish.set(); job.abort("cleanup"); job._worker.join(6); client.stop()


def test_owner_health_denial_prevents_even_encoder_probe_and_any_capture_demand(resident_live, tmp_path, monkeypatch):
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    f.host.set_continuous_visual_admission_provider(lambda: {"admitted": False, "reason": "HEALTH_STATE_HOT"})
    monkeypatch.setattr("automation_studio.authoritative_video_recording.choose_encoder",
        lambda *_: pytest.fail("GPU probe ran after formal owner health denied work"))
    root = tmp_path / "no-video"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED" and "HEALTH_STATE_HOT" in job.snapshot()["reason"]
        assert not job.store.path.exists() and not f.environment.continuous_visual_snapshot()["active"]
        assert job.snapshot()["written_frames"] == 0 and job.snapshot()["codec"] == ""
    finally: job._worker.join(6); client.stop()
