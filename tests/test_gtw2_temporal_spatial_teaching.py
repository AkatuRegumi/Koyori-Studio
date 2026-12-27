"""Real H.264/Store/Replay and Qt edits; offline evidence, never Windows PASS."""
from dataclasses import replace
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QGraphicsEllipseItem

from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
from automation_studio.gameplay_spatial_teaching import (
    SpatialTeachingKeyframe, propose_spatial_keyframes, regions_at_frame, relative_geometry,
    spatial_authoring_limits,
)
from automation_studio.gameplay_strategy_teaching import (
    GameplayTeachingRecord, make_teaching_record, sequence_frames, teaching_records,
)
from automation_studio.gameplay_teaching_blueprint_candidate import read_evidence
from automation_studio.gameplay_video import video_assets
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_gtw2_gameplay_teaching_qt import _begin, _draw

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture(params=[(160, 120, 4, 2), (220, 150, -3, 3)])
def moving_video(tmp_path, request):
    width, height, dx, dy = request.param
    scratch = tmp_path / "encode"; scratch.mkdir()
    sid = "video." + ("a" if dx > 0 else "b") * 32
    writer = CompressedVideoWriter(scratch, sequence_id=sid, width=width, height=height,
        source={"window_target": {"lease_id": "lease." + str(width), "profile_id": "profile." + str(height)},
            "authority_epoch": width},
        options=VideoRecordingOptions(duration_s=600, prefer_nvenc=False, min_free_bytes=0, segment_s=1))
    texture = np.random.default_rng(width).integers(60, 240, (28, 38, 3), dtype=np.uint8)
    pts = (0, .041, .097, .162, .245, .331, .456, .601, .801)
    boxes = []
    for i, timestamp in enumerate(pts):
        image = np.full((height, width, 3), 20, np.uint8)
        x, y = 65 + i * dx, 30 + i * dy
        if i != 5: image[y:y+28, x:x+38] = texture  # explicit occlusion, then reappearance
        boxes.append(BoundingBox(x, y, 38, 28))
        writer.write(image.tobytes(), 700 + timestamp, f"source.{width}.{i}", i + 1)
    media, index, asset = writer.finalize()
    store = AnnotationProjectStore(tmp_path / "dataset")
    project = store.import_video_recording(media, index, asset,
        new_project={"project_id": "dataset." + str(width), "display_name": "Motion evidence", "classes": []})
    session = ReplayReviewSession(store.root)
    session.seek_index(0); session.current_image_bytes()
    frames = sequence_frames(project, sid)
    seed = SpatialTeachingKeyframe(frames[0].frame_id, 0, "danger", "ellipse", boxes[0], review="human_reviewed")
    record = make_teaching_record(project, sequence_id=sid, start_frame_id=frames[0].frame_id,
        end_frame_id=frames[-1].frame_id, kind="danger_action", description="运动危险区间",
        spatial_keyframes=(seed,))
    yield session, record, seed, boxes
    session.close()


def _save(session, record, prior=None):
    session.save_gameplay_teaching(record, expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash, expected_record_revision=prior)


def test_lazy_video_tracker_stops_at_occlusion_pending_only_and_store_roundtrip(moving_video):
    session, record, seed, boxes = moving_video
    before = session.store.path.read_bytes()
    proposals, reason, stopped = propose_spatial_keyframes(session.store.root, record, seed, max_frames=8)
    frames = sequence_frames(session.project, record.sequence_id)
    assert len(proposals) == 4 and reason == "LOW_CONFIDENCE" and stopped == frames[5].frame_id
    for i, key in enumerate(proposals, 1):
        assert key.frame_id == frames[i].frame_id and key.pts_us == session.video_pts_for_frame(key.frame_id)
        assert key.origin == "tracker" and key.review == "pending" and key.shape == "ellipse"
        assert key.region.x == pytest.approx(boxes[i].x, abs=1) and key.region.y == pytest.approx(boxes[i].y, abs=1)
    assert session.current_frame_id == seed.frame_id  # background decoder didn't move the UI cursor
    assert session.store.path.read_bytes() == before and not session.project.annotations
    assert not list(session.store.root.rglob("*.bmp")) and not list(session.store.root.rglob("*.png"))
    assert not list(session.store.root.rglob("track_proposals"))
    pending = replace(record, spatial_keyframes=(seed,) + proposals)
    assert relative_geometry(proposals) is None
    assert regions_at_frame(pending, frames, frames[5].frame_id) == ()  # no extrapolation
    _save(session, pending)
    reloaded = session.store.read_gameplay_teaching(record.sequence_id, expected_project_id=record.dataset_project_id)[0]
    assert reloaded == pending
    assert not session.project.frames and not session.project.annotations and not session.project.tracks
    # Explicit visual review is independent of review of the explanation.
    reviewed = replace(reloaded, spatial_keyframes=(seed,) + tuple(replace(k, review="human_reviewed") for k in proposals))
    _save(session, reviewed, 1)
    assert teaching_records(session.project)[0].revision == 2
    evidence = read_evidence(session.store.root, record.dataset_project_id, record.sequence_id)
    source = evidence["records"][0]["spatial_source_frames"][2]["video_capture"]
    assert source[2] == f"source.{session.current_view().frame.width}.2"
    assert source[0] == proposals[1].pts_us


def test_interpolation_is_disposable_pts_aware_and_never_geometric_truth(moving_video):
    session, record, seed, boxes = moving_video
    frames = sequence_frames(session.project, record.sequence_id)
    last = replace(seed, frame_id=frames[4].frame_id, pts_us=245000, region=boxes[4])
    record = replace(record, spatial_keyframes=(seed, last))
    key, origin = regions_at_frame(record, frames, frames[1].frame_id, pts_us=41000)[0]
    assert origin == "interpolation" and key.review == "pending"
    assert key.region.x == pytest.approx(boxes[0].x + (boxes[4].x - boxes[0].x) * 41000 / 245000)
    assert len(record.spatial_keyframes) == 2 and relative_geometry([key]) is None
    assert regions_at_frame(record, frames, frames[6].frame_id, pts_us=456000) == ()
    blocker = replace(seed, frame_id=frames[2].frame_id, pts_us=97000, region=boxes[2], review="rejected")
    assert regions_at_frame(replace(record, spatial_keyframes=(seed, blocker, last)), frames, frames[1].frame_id) == ()


def test_manual_reanchor_after_loss_resumes_only_from_new_inspected_frame(moving_video):
    session, record, seed, boxes = moving_video
    frames = sequence_frames(session.project, record.sequence_id)
    proposals, reason, _ = propose_spatial_keyframes(session.store.root, record, seed, max_frames=8, reader=session)
    assert reason == "LOW_CONFIDENCE" and all(k.frame_id != frames[5].frame_id for k in proposals)
    recovered = replace(seed, frame_id=frames[6].frame_id, pts_us=session.video_pts_for_frame(frames[6].frame_id), region=boxes[6])
    combined = replace(record, spatial_keyframes=(seed,) + proposals + (recovered,))
    resumed, reason, _ = propose_spatial_keyframes(session.store.root, combined, recovered, max_frames=2, reader=session)
    assert len(resumed) == 2 and {k.seed_frame_id for k in resumed} == {recovered.frame_id}
    assert {k.frame_id for k in resumed} == {frames[7].frame_id, frames[8].frame_id}
    _save(session, replace(combined, spatial_keyframes=combined.spatial_keyframes + resumed))
    assert len(teaching_records(session.store.load())[0].spatial_keyframes) == 8


@pytest.mark.parametrize("fault", ["pts", "foreign_frame", "range", "geometry", "seed_edit", "duplicate"])
def test_bad_identity_or_changed_seed_rejected_without_durable_write(moving_video, fault):
    session, record, seed, boxes = moving_video
    proposals, _, _ = propose_spatial_keyframes(session.store.root, record, seed, max_frames=2)
    record = replace(record, spatial_keyframes=(seed,) + proposals)
    if fault == "pts": record = replace(record, spatial_keyframes=(seed, replace(proposals[0], pts_us=41001)))
    elif fault == "foreign_frame": record = replace(record, spatial_keyframes=(replace(seed, frame_id="foreign.frame"),))
    elif fault == "range": record = replace(record, end_frame_id=seed.frame_id)
    elif fault == "geometry": record = replace(record, spatial_keyframes=(replace(seed, region=BoundingBox(0, 0, 9000, 1)),))
    elif fault == "seed_edit": record = replace(record, spatial_keyframes=(replace(seed, region=boxes[1]),) + proposals)
    else: record = replace(record, spatial_keyframes=(seed, seed))
    before = session.store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError): _save(session, record)
    assert session.store.path.read_bytes() == before


def test_geometry_requires_same_frame_and_human_review_and_labels_ellipse_estimate():
    danger = SpatialTeachingKeyframe("f1", 17, "danger", "ellipse", BoundingBox(10, 10, 40, 40), review="human_reviewed")
    player = SpatialTeachingKeyframe("f1", 17, "player", "rectangle", BoundingBox(27, 27, 6, 6), review="human_reviewed")
    fact = relative_geometry([danger, player])
    assert fact["overlap"] == "YES" and fact["player_center_inside_danger"] is True
    assert fact["intersection_area_px2"] == pytest.approx(36) and "approximation" in fact["area_method"]
    assert fact["coordinate_space"] == "screen_pixels" and not {"success", "world_position", "action"}.intersection(fact)
    assert relative_geometry([danger, replace(player, review="pending")]) is None
    assert relative_geometry([danger, replace(player, frame_id="f2")]) is None
    far = replace(player, region=BoundingBox(70, 20, 5, 5))
    assert relative_geometry([danger, far])["overlap"] == "NO"
    assert not relative_geometry([danger, far])["player_center_inside_danger"]
    corner = replace(player, region=BoundingBox(10, 10, 1, 1))
    assert relative_geometry([danger, corner])["overlap"] == "UNKNOWN"  # don't claim exact ellipse intersection


def test_legacy_serialization_static_anchor_and_authoring_limit_preserved(moving_video):
    session, record, seed, boxes = moving_video
    legacy = replace(record, spatial_keyframes=(), region=boxes[0], region_frame_id=seed.frame_id)
    serialized = legacy.to_dict()
    assert "spatial_keyframes" not in serialized
    assert GameplayTeachingRecord.from_dict(serialized).to_dict() == serialized
    _save(session, legacy)
    assert teaching_records(session.store.load())[0] == legacy
    assert "缺少跨帧" in spatial_authoring_limits(serialized)[0]
    assert "实时 Observer" in spatial_authoring_limits(record.to_dict())[0]


def test_source_drift_cancellation_and_budget_do_not_create_assets(moving_video):
    session, record, seed, _ = moving_video
    before = session.store.path.read_bytes()
    proposals, reason, _ = propose_spatial_keyframes(session.store.root, record, seed, cancelled=lambda: True)
    assert proposals == () and reason == "CANCELLED"
    with pytest.raises(Exception, match="MAX_FRAMES_INVALID"):
        propose_spatial_keyframes(session.store.root, record, seed, max_frames=501)
    assert session.store.path.read_bytes() == before
    asset = video_assets(session.project)[0]
    path = session.store.root / asset["media_path"]
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(TrainingDatasetProjectError, match="VIDEO_CONTENT_CHANGED"):
        propose_spatial_keyframes(session.store.root, record, seed)


def _wait(qapp, predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents(); time.sleep(.01)
    assert predicate()


def test_qt_keyframes_ellipse_proposals_review_correct_save_reopen(moving_video, qapp):
    session, record, seed, boxes = moving_video
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(session.store.root, record.sequence_id)
    try:
        _wait(qapp, lambda: panel._displayed_frame_id == seed.frame_id)
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("跨帧危险提示")
        editor.end_frame.setValue(9)
        editor.spatial_shape.setCurrentIndex(editor.spatial_shape.findData("ellipse"))
        _draw(panel, qapp, start=(boxes[0].x, boxes[0].y),
            end=(boxes[0].x + boxes[0].width, boxes[0].y + boxes[0].height))
        editor.review_region_button.click()
        assert editor._spatial[0].review == "human_reviewed"
        assert any(isinstance(item, QGraphicsEllipseItem) for item in panel.canvas.scene().items())
        editor.track_frames.setValue(8); editor.track_button.click()
        _wait(qapp, lambda: editor._proposal_worker is None)
        assert len(editor._spatial) == 5 and "遮挡" in editor.spatial_status.text()
        assert all(k.review == "pending" for k in editor._spatial[1:])
        # Select actual frame, visually inspect, correct and explicitly review.
        editor.spatial_list.setCurrentRow(2)
        _wait(qapp, lambda: panel._displayed_frame_id == editor._spatial[2].frame_id)
        assert panel.timeline_slider.value() == 2
        editor.box_drawn(BoundingBox(boxes[2].x + 1, boxes[2].y, 38, 28))
        editor.review_region_button.click()
        assert editor._current_spatial().origin == "manual" and editor._current_spatial().review == "human_reviewed"
        assert len(editor._spatial) == 3  # prior unreviewed continuation retired
        editor.track_frames.setValue(2); editor.track_button.click()
        _wait(qapp, lambda: editor._proposal_worker is None)
        assert len(editor._spatial) == 5
        assert all(k.seed_frame_id == editor._current_spatial().frame_id for k in editor._spatial[3:])
        editor.spatial_role.setCurrentIndex(editor.spatial_role.findData("player"))
        editor.box_drawn(BoundingBox(boxes[2].x + 10, boxes[2].y + 10, 6, 6))
        editor.review_region_button.click()
        assert "同帧人工复核" in editor.geometry_label.text()
        editor.save_button.click()
        assert "教学已保存" in editor.status.text()
        saved = teaching_records(panel.session.project)[0]
        assert len(saved.spatial_keyframes) == 6 and not panel.session.project.annotations
        panel.timeline_slider.setValue(5)
        _wait(qapp, lambda: panel._displayed_frame_id == sequence_frames(panel.session.project, record.sequence_id)[5].frame_id)
        assert not any(str(item.data(0)).startswith("teaching:spatial:") for item in panel.canvas.scene().items())
    finally: panel.close()
    reopened = ProjectReplayReviewWidget(lambda: None); reopened.set_active(True)
    reopened.open_saved_sequence(session.store.root, record.sequence_id)
    try:
        _wait(qapp, lambda: reopened._displayed_frame_id == seed.frame_id)
        editor = _begin(reopened, qapp, 1); editor.records_list.setCurrentRow(0)
        assert editor._spatial == saved.spatial_keyframes
        reopened.timeline_slider.setValue(2)
        _wait(qapp, lambda: reopened._displayed_frame_id == saved.spatial_keyframes[2].frame_id)
        assert any(isinstance(item, QGraphicsEllipseItem) for item in reopened.canvas.scene().items())
        assert "同帧人工复核" in editor.geometry_label.text()
    finally: reopened.close()


def test_qt_rejects_forged_spatial_pts_before_presenting_region(moving_video, qapp):
    session, record, seed, _ = moving_video
    _save(session, record)
    from automation_studio.gameplay_strategy_teaching import TEACHING_KEY
    extras = dict(session.project.extras)
    document = {**extras[TEACHING_KEY], "records": [replace(record,
        spatial_keyframes=(replace(seed, pts_us=1), replace(seed, pts_us=1, role="player"))).to_dict()]}
    # Internally consistent manifest hash is not authoritative PTS evidence.
    session.store._atomic_write_unlocked(replace(session.project,
        extras={**extras, TEACHING_KEY: document}).with_commit_hash())
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(session.store.root, record.sequence_id)
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        panel.teaching_button.click()
        editor = panel.teaching_editor
        assert not editor._valid and "来源已失效" in editor.records_list.item(0).text()
        editor.records_list.setCurrentRow(0)
        assert editor._invalid and not editor.save_button.isEnabled()
        assert "同帧人工复核" not in editor.geometry_label.text()
        assert not any(str(item.data(0)).startswith("teaching:spatial:") for item in panel.canvas.scene().items())
    finally: panel.close()


def test_qt_retire_selected_keyframe_has_no_late_selection_callback(moving_video, qapp, monkeypatch):
    import sys
    session, record, seed, boxes = moving_video
    frames = sequence_frames(session.project, record.sequence_id)
    second = replace(seed, frame_id=frames[2].frame_id, pts_us=97000, region=boxes[2])
    third = replace(seed, frame_id=frames[4].frame_id, pts_us=245000, role="player", region=boxes[4])
    _save(session, replace(record, spatial_keyframes=(seed, second, third)))
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(session.store.root, record.sequence_id)
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, trace: errors.append(value))
    try:
        _wait(qapp, lambda: bool(panel._displayed_frame_id))
        panel.teaching_button.click(); panel.teaching_editor.records_list.setCurrentRow(0)
        panel.teaching_editor.spatial_list.setCurrentRow(2)
        _wait(qapp, lambda: panel._displayed_frame_id == third.frame_id)
        before = session.store.path.read_bytes()
        panel.close(); qapp.processEvents()
        assert errors == [] and panel.teaching_editor._frames == ()
        assert session.store.path.read_bytes() == before
    finally: panel.close()
