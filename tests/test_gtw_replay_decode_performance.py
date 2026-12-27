"""Native codec counts and Qt responsiveness; measured offline, not game FPS."""
from dataclasses import replace
import json
import statistics
import threading
import time

import numpy as np
import pytest
from PySide6.QtCore import QTimer, QPoint
from PySide6.QtWidgets import QWidget, QHBoxLayout, QTabWidget, QMessageBox

from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
from automation_studio.gameplay_video import VideoDecoder, video_assets
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames, teaching_records
from automation_studio.gameplay_spatial_teaching import propose_spatial_keyframes
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_gtw2_temporal_spatial_teaching import moving_video, _wait

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_replay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture(scope="module", params=[(1280, 720, 80), (1600, 900, 120)])
def performance_media(tmp_path_factory, request):
    width, height, count = request.param
    root = tmp_path_factory.mktemp("replay-codec-benchmark")
    writer = CompressedVideoWriter(root, sequence_id="video." + ("c" if width == 1280 else "d") * 32,
        width=width, height=height, source={"window_target": {"lease_id": f"offline.{width}"}, "authority_epoch": width},
        options=VideoRecordingOptions(duration_s=600, prefer_nvenc=False, min_free_bytes=0, segment_s=30))
    # Two resolutions and different motions, encoded by the production writer.
    for i in range(count):
        image = np.full((height, width, 3), 35 + i % 50, np.uint8)
        x, y = 40 + (i * (7 if width == 1280 else 11)) % (width - 180), 80 + i * 2
        image[y:y+60, x:x+100] = (40, 120 + i % 100, 240)
        image[y+10:y+20, x+10:x+70] = (220, 30, 70)
        writer.write(image.tobytes(), 1000 + i * .05, f"benchmark.{width}.{i}", i + 1)
    media, index, asset = writer.finalize()
    return root, media, index, asset


@pytest.fixture
def performance_dataset(performance_media, tmp_path):
    root, media, index, asset = performance_media
    store = AnnotationProjectStore(tmp_path / "dataset")
    project = store.import_video_recording(media, index, asset,
        new_project={"project_id": "performance.dataset", "display_name": "Offline replay benchmark", "classes": []})
    return store, project, video_assets(project)[0]


def _timed(callback):
    start = time.perf_counter(); result = callback()
    return result, (time.perf_counter() - start) * 1000


def _p95(values):
    return sorted(values)[min(len(values) - 1, int(len(values) * .95))]


def test_actual_decode_avoided_on_second_access_and_lru_bytes_bounded(performance_media):
    root, _, _, asset = performance_media
    decoder = VideoDecoder(root, asset, cache_budget_bytes=16 * 1024 * 1024)
    try:
        index = asset["frame_count"] - 1
        first, cold_ms = _timed(lambda: decoder.decode_rgb(index))
        cold = decoder.stats()
        second, hot_ms = _timed(lambda: decoder.decode_rgb(index))
        hot = decoder.stats()
        assert second is first
        assert hot["decoded_frames"] == cold["decoded_frames"] and hot["seeks"] == cold["seeks"]
        assert hot["hits"] == cold["hits"] + 1 and hot_ms < cold_ms
        # Seek decoded neighboring positions into the same LRU.
        before = decoder.stats()
        decoder.decode_rgb(index - 1)
        assert decoder.stats()["decoded_frames"] == before["decoded_frames"]
        latencies = []
        for i in list(range(15, 31)) + list(range(30, 14, -1)):
            _, elapsed = _timed(lambda: decoder.decode_rgb(i)); latencies.append(elapsed)
        stats = decoder.stats()
        assert stats["bytes"] <= stats["budget_bytes"] and stats["peak_bytes"] <= stats["budget_bytes"]
        assert stats["evictions"] > 0 and stats["rgb_conversions"] < stats["decoded_frames"]
        print("REPLAY_CODEC_METRICS " + json.dumps({"resolution": [asset["width"], asset["height"]],
            "frame_count": asset["frame_count"], "cold_ms": cold_ms, "repeat_ms": hot_ms,
            "navigation_mean_ms": statistics.mean(latencies), "navigation_p95_ms": _p95(latencies), **stats}))
        decoder.close()
        assert decoder.stats()["bytes"] == 0 and decoder.stats()["entries"] == 0
    finally: decoder.close()


def test_cached_pixels_reject_media_replacement(performance_dataset):
    store, project, asset = performance_dataset
    decoder = VideoDecoder(store.root, asset)
    try:
        first = decoder.decode_rgb(4)
        assert decoder.decode_rgb(4) is first
        path = store.root / asset["media_path"]
        path.write_bytes(path.read_bytes() + b"replacement")
        with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CONTENT_CHANGED"): decoder.decode_rgb(4)
        assert decoder.stats()["bytes"] == 0
        with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CONTENT_CHANGED"): VideoDecoder(store.root, asset)
    finally: decoder.close()


def _teaching(store, project, asset):
    frames = sequence_frames(project, asset["sequence_id"])
    for kind in ("observation", "danger_action", "result_verification"):
        record = make_teaching_record(project, sequence_id=asset["sequence_id"], start_frame_id=frames[0].frame_id,
            end_frame_id=frames[-1].frame_id, kind=kind, description="完整教学时间轴 · " + kind)
        project = store.save_gameplay_teaching(record, expected_revision=project.revision, expected_project_hash=project.project_hash)
    return project


def test_qt_latest_request_coalesces_and_responds_with_full_teaching_timeline(performance_dataset, qapp):
    store, project, asset = performance_dataset
    _teaching(store, project, asset)
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(store.root, asset["sequence_id"])
    ticks = []
    timer = QTimer(); timer.setInterval(3); timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    try:
        panel.resize(1100, 800); panel.show()
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        panel.teaching_button.click(); qapp.processEvents()
        assert panel.teaching_editor.records_list.count() == 3
        record_item = panel.teaching_editor.records_list.item(0)
        pixmap_item = panel.canvas._pixmap_item
        original = panel.session.video_frame_for_id
        entered, release = threading.Event(), threading.Event()
        def slow_actual(frame_id, **kwargs):
            entered.set(); release.wait(3)
            return original(frame_id, **kwargs)
        panel.session.video_frame_for_id = slow_actual
        start = time.perf_counter(); timer.start()
        panel.timeline_slider.setValue(40); panel._dispatch_decode()
        _wait(qapp, entered.is_set)
        # A native seek can be in flight without blocking Qt or exposing old
        # pixels as the new position. Pending requests have capacity one.
        assert panel._displayed_frame_id == "" and not panel.canvas._pixmap_item.isVisible()
        assert panel.canvas._on_box_drawn is None
        for value in range(41, 70):
            panel.timeline_slider.setValue(value); qapp.processEvents()
        wanted = panel.session.current_frame_id
        panel._dispatch_decode(); release.set()
        _wait(qapp, lambda: panel._displayed_frame_id == wanted)
        timer.stop()
        assert len(ticks) >= 2
        assert panel.timeline_slider.value() == 69 and panel.session.current_video_time_us() == 3450000
        assert panel.teaching_editor.records_list.item(0) is record_item  # no list rebuild per frame
        assert panel.canvas._pixmap_item is pixmap_item  # scene pixmap reused
        before = panel.session.replay_decode_stats()
        panel.timeline_slider.setValue(68)
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        panel.timeline_slider.setValue(69)
        _wait(qapp, lambda: panel._displayed_frame_id == wanted)
        after = panel.session.replay_decode_stats()
        assert after["decoded_frames"] == before["decoded_frames"] and after["seeks"] == before["seeks"]
        gaps = [(b - a) * 1000 for a, b in zip(ticks, ticks[1:])]
        print("REPLAY_QT_METRICS " + json.dumps({"resolution": [asset["width"], asset["height"]],
            "elapsed_ms": (time.perf_counter() - start) * 1000, "event_gap_p95_ms": _p95(gaps),
            "event_gap_max_ms": max(gaps), "ticks": len(ticks), "requests": 30, **after}))
        old = panel.session; decoder = old._video_decoder; worker = panel._decode_worker
        panel.set_active(False)
        _wait(qapp, lambda: not worker.thread.is_alive())
        assert decoder.stats()["bytes"] == 0 and panel._displayed_frame_id == "" and panel.canvas._pixmap_item is None
    finally:
        timer.stop(); release.set(); panel.close()


@pytest.mark.parametrize("teaching", [False, True])
def test_replay_navigation_geometry_stays_fixed_during_decode_and_failure(performance_dataset, qapp, teaching):
    store, project, asset = performance_dataset
    if teaching: _teaching(store, project, asset)
    root = QWidget(); layout = QHBoxLayout(root)
    panel = ProjectReplayReviewWidget(lambda: None, root)
    layout.addWidget(panel, 1)
    if teaching:
        tabs = QTabWidget(root); tabs.setMinimumWidth(375); layout.addWidget(tabs)
        panel.dock_teaching_editor(tabs)
    panel.set_active(True); panel.open_saved_sequence(store.root, asset["sequence_id"])
    entered, release = threading.Event(), threading.Event()
    failure = [False]
    try:
        root.resize(1280 if teaching else 900, 800); root.show()
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        if teaching: panel.teaching_button.click()
        qapp.processEvents()
        def positions():
            qapp.processEvents()
            widgets = (panel.canvas, panel.canvas.viewport(), panel.previous_button,
                panel.next_button, panel.timeline_slider, panel.time_label, panel.cache_status)
            return tuple((w.mapToGlobal(QPoint()).x(), w.mapToGlobal(QPoint()).y(), w.width(), w.height()) for w in widgets)
        original = panel.session.video_frame_for_id
        def delayed(frame_id, **kwargs):
            entered.set(); release.wait(5)
            if failure[0]: raise TrainingDatasetProjectError("VIDEO_FRAME_NOT_DECODABLE", "bounded decode failure")
            return original(frame_id, **kwargs)
        panel.session.video_frame_for_id = delayed
        baseline = positions()
        for phase in range(2):
            entered.clear(); release.clear()
            panel.next_button.click(); panel._dispatch_decode()
            _wait(qapp, entered.is_set)
            assert panel.empty_label.isVisible() and panel.empty_label.parentWidget() is panel.canvas.viewport()
            assert panel.layout().indexOf(panel.empty_label) == -1
            assert panel._displayed_frame_id == "" and not panel.canvas._pixmap_item.isVisible()
            assert panel.canvas._on_box_drawn is None and positions() == baseline
            if phase:
                for index in range(3, 9):
                    panel.timeline_slider.setValue(index)
                    assert positions() == baseline
                panel._dispatch_decode()
            wanted = panel.session.current_frame_id
            release.set(); _wait(qapp, lambda: panel._displayed_frame_id == wanted)
            assert not panel.empty_label.isVisible() and positions() == baseline
            panel.time_label.setText("视频 PTS／历史时间信息 " * 25)
            panel.cache_status.setText("命中／淘汰／预算／设备状态 " * 25)
            assert positions() == baseline
            panel.time_label.clear(); assert positions() == baseline
        panel.previous_button.click()  # cached navigation also preserves geometry
        _wait(qapp, lambda: panel._displayed_frame_id == panel.session.current_frame_id)
        assert positions() == baseline
        # The real worker's failure path clears the source, but its message
        # remains inside the canvas instead of moving disabled controls.
        entered.clear(); release.clear(); failure[0] = True
        panel.timeline_slider.setValue(60); panel._dispatch_decode(); _wait(qapp, entered.is_set)
        assert positions() == baseline
        release.set(); _wait(qapp, lambda: panel.session is None)
        assert panel.empty_label.isVisible() and "VIDEO_FRAME_NOT_DECODABLE" in panel.empty_label.text()
        assert panel._displayed_frame_id == "" and panel.canvas._on_box_drawn is None
        assert positions() == baseline
    finally: release.set(); panel.close(); root.close()


def test_tracking_reuses_the_same_replay_rgb_cache_without_extra_decode(moving_video):
    session, record, seed, _ = moving_video
    frames = sequence_frames(session.project, record.sequence_id)
    for i in range(5): session.video_frame_for_id(frames[i].frame_id, expected_project_hash=session.project.project_hash)
    decoder = session._video_decoder
    before = decoder.stats()
    proposals, reason, _ = propose_spatial_keyframes(session.store.root, record, seed, max_frames=4, reader=session)
    after = decoder.stats()
    assert session._video_decoder is decoder and len(proposals) == 4
    assert after["decoded_frames"] == before["decoded_frames"] and after["seeks"] == before["seeks"]
    assert after["hits"] >= before["hits"] + 5


def test_health_degradation_cancels_prefetch_and_reduces_memory(performance_dataset):
    store, project, asset = performance_dataset
    state = ["HEALTHY"]
    def owner_projection():
        return {"capabilities": {"device_health": {"source": "DeviceHealthBodyService", "currently_valid": True,
            "facts": {"fresh": True, "state": state[0]}}}}
    session = ReplayReviewSession(store.root, health_provider=owner_projection)
    fid = asset["sequence_id"] + ".frame.0"
    try:
        session.video_frame_for_id(fid, expected_project_hash=project.project_hash)
        assert session.replay_decode_stats()["prefetch_allowed"]
        state[0] = "ELEVATED"; session._health_checked_at = -float("inf")
        session.video_frame_for_id(fid, expected_project_hash=project.project_hash)
        assert session.replay_decode_stats()["budget_bytes"] <= 32 * 1024 * 1024
        assert not session.replay_decode_stats()["prefetch_allowed"]
        state[0] = "HOT"; session._health_checked_at = -float("inf")
        with pytest.raises(TrainingDatasetProjectError, match="REPLAY_DEVICE_HEALTH_DEGRADED"):
            session.video_frame_for_id(fid, expected_project_hash=project.project_hash)
        assert session.replay_decode_stats()["bytes"] == 0
    finally: session.close()


def test_source_switch_retires_old_inflight_request_and_cache(performance_dataset, qapp, tmp_path):
    store, project, asset = performance_dataset
    second = AnnotationProjectStore(tmp_path / "second")
    second.import_video_recording(store.root / asset["media_path"], store.root / asset["index_path"], asset,
        new_project={"project_id": "different.dataset", "display_name": "Explicit second evidence", "classes": []})
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(store.root, asset["sequence_id"])
    entered, release = threading.Event(), threading.Event()
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        old_session, old_worker = panel.session, panel._decode_worker
        old_decoder = old_session._video_decoder
        original = old_session.video_frame_for_id
        def blocked(frame_id, **kwargs):
            entered.set(); release.wait(3); return original(frame_id, **kwargs)
        old_session.video_frame_for_id = blocked
        panel.timeline_slider.setValue(60); panel._dispatch_decode(); _wait(qapp, entered.is_set)
        panel.open_saved_sequence(second.root, asset["sequence_id"])
        assert panel._displayed_frame_id == "" and panel.canvas._pixmap_item is None
        release.set()
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        assert panel.session.project.project_id == "different.dataset" and panel.timeline_slider.value() == 0
        assert panel._displayed_frame_id.endswith(".frame.0")
        _wait(qapp, lambda: not old_worker.thread.is_alive())
        assert old_decoder.stats()["bytes"] == 0
        assert panel.session._video_decoder.source_identity[0] == str(second.root.resolve())
    finally: release.set(); panel.close()


def test_healthy_owner_allows_only_two_prefetch_neighbors(performance_dataset, qapp):
    store, _, asset = performance_dataset
    class PresentationController:
        def body_proprioception(self):
            return {"capabilities": {"device_health": {"source": "DeviceHealthBodyService", "currently_valid": True,
                "facts": {"fresh": True, "state": "HEALTHY"}}}}
    panel = ProjectReplayReviewWidget(lambda: None, practice_controller=PresentationController())
    panel.set_active(True); panel.open_saved_sequence(store.root, asset["sequence_id"])
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        decoder = panel.session._video_decoder
        _wait(qapp, lambda: decoder.stats()["entries"] >= 3)
        assert decoder.stats()["entries"] == 3 and decoder.stats()["misses"] == 3
        assert set(decoder._cache) == {0, 1, 2}
        panel.cache_budget_combo.setCurrentIndex(1)
        panel.timeline_slider.setValue(25)
        _wait(qapp, lambda: panel._displayed_frame_id.endswith(".frame.25"))
        assert decoder.stats()["budget_bytes"] == 256 * 1024 * 1024
    finally: panel.close()


def test_recording_selection_immediately_retires_draft_before_async_decode(performance_dataset, qapp, monkeypatch):
    store, project, asset = performance_dataset
    # Append the same immutable media as another formally identified segment.
    # This tests source scope, not inference about capture/world identity.
    second_asset = dict(asset, sequence_id="video." + "e" * 32)
    store.import_video_recording(store.root / asset["media_path"], store.root / asset["index_path"], second_asset,
        expected_revision=project.revision, expected_project_hash=project.project_hash)
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(store.root, asset["sequence_id"])
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        panel.teaching_button.click()
        editor = panel.teaching_editor
        editor.description.setPlainText("旧录像未保存说明")
        before = store.path.read_bytes()
        # Explicit user-equivalent consent: this sequence switch legitimately
        # asks before discarding unsaved teaching. An unanswered modal would
        # block the test and the serial regression watchdog indefinitely.
        prompts = []
        def confirm_discard(_parent, title, _message, *_args, **_kwargs):
            prompts.append(title)
            return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm_discard)
        panel.sequence_combo.setCurrentIndex(panel.sequence_combo.findData(second_asset["sequence_id"]))
        assert prompts == ["放弃未保存教学？"]
        assert not editor.isEnabled() and not editor.save_button.isEnabled()
        assert editor.description.toPlainText() == "" and editor._base is None
        editor.save_button.click()
        assert store.path.read_bytes() == before
        _wait(qapp, lambda: panel._displayed_frame_id.startswith(second_asset["sequence_id"]))
        assert editor.isEnabled() and editor._context[2] == second_asset["sequence_id"]
    finally: panel.close()
