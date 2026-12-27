"""GTW1 real Qt signals over durable recordings and the existing Live plane."""
from hashlib import sha256
from pathlib import Path
from shiboken6 import isValid
import os
from dataclasses import replace
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QGraphicsRectItem, QPushButton, QStyle, QStyleOptionSlider

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry, KoyoriProjectAssetLocator, KoyoriProjectStableIdentity, OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_context import ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET
from automation_studio.live_capture_label_mode import LiveCaptureLabelSession
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError
from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gameplay_live_canvas_a04_readonly_subscriber import _CoordinatorController, _frame, _publish_resident_frame
from tests.test_layer5c_live_capture_label_mode import FakeMssProvider
from tests.test_pjf6_project_aware_workbenches import _make_project
from tests.test_v4_500_dnf_yolo_training_sequence_intake import BLUEPRINT, _MovingTargetProvider
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from tests.test_product_window_target_binding_wb1 import _MutableWindowService, _window

REGRESSION_META = {
    "tiers": ("focused",), "area": "gameplay_replay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


def _recorded_project(tmp_path, *, record=True):
    f = _make_project(tmp_path)
    store = AnnotationProjectStore(f["dataset_root"])
    # Replace only this predecessor fixture's placeholder, in pytest tmp_path.
    store.path.unlink()
    store.create(project_id="dataset.training_target", display_name="Recorded practice",
        classes=["avatar", "obstacle"])
    if record:
        for provider, count in ((_MovingTargetProvider(96, 64), 3), (FakeMssProvider(72, 112), 5)):
            with LiveCaptureLabelSession(store.root, BLUEPRINT, mss_provider=provider) as capture:
                capture.start()
                capture.start_sequence_recording(max_frames=count)
                for _ in range(count): capture.capture_once()
                assert capture.commit_sequence_recording().frame_count == count
        review = ReplayReviewSession(store.root)
        first, second = review.capture_sequences()
        for sequence, class_id, bbox in ((first, 0, (12, 20, 24, 18)), (second, 1, (3, 7, 17, 29))):
            for local, index in enumerate(sequence.frame_indices):
                frame_id = review.project.frames[index].frame_id
                store.add_annotation(frame_id=frame_id, class_id=class_id,
                    bbox=dict(zip(("x", "y", "width", "height"), bbox)),
                    source="model_prelabeled" if local == 1 else "manual_keyframe",
                    review_status="needs_review" if local == 1 else "confirmed")
        review.reload()
        last_id = review.project.annotations[-1].annotation_id
        track = store.add_track(class_id=1, annotation_ids=[last_id])
        store.update_annotation(last_id, track_id=track.track_id, source="tracker_propagated")
        store.add_hard_sample(frame_id=review.project.frames[first.frame_indices[0]].frame_id,
            reason="occlusion", review_status="pending")
    f["store"] = store
    return f


def _panel(f):
    panel = ProjectReplayReviewWidget(lambda: f["manifest"].manifest_path)
    panel.resize(900, 650)
    panel.show()
    panel.set_active(True)
    assert panel.session is not None, panel.empty_label.text()
    return panel


def _select_product_roles(f, roles):
    # PJF6's other selected Blueprints are resolver-only placeholders, not
    # executable observation stacks. Build a legitimate empty/new Context and
    # select only the formal resources this UI scenario actually needs.
    f["context"].path.unlink()
    f["context"].create()
    for revision, role in enumerate(roles):
        f["context"].set_selection(role, f["assets"][role].asset_id, expected_revision=revision)


def _pixels(panel):
    return bytes(panel.canvas._pixmap_item.pixmap().toImage().constBits())


def _boxes(panel):
    return [item.rect() for item in panel.canvas.scene().items() if isinstance(item, QGraphicsRectItem)]


def test_real_recordings_scrub_pixels_annotations_and_sequence_coordinates(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    before = (f["store"].path.read_bytes(), f["context"].path.read_bytes(), f["index"].path.read_bytes())
    try:
        panel.sequence_combo.setCurrentIndex(1)
        qapp.processEvents()
        assert panel.frame_label.text().startswith("帧 1 / 3")
        assert panel.canvas.sceneRect().width() == 96
        assert "occlusion" in panel.evidence_widget.item(1).text()
        assert "HARD_SAMPLE" in panel.timeline_state_label.text()
        first_pixels = _pixels(panel)
        slider = panel.timeline_slider
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        handle = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, handle.center())
        endpoint = QPoint(slider.width() - handle.width() // 2 - 1, handle.center().y())
        QTest.mouseMove(slider, endpoint)
        QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, endpoint)
        qapp.processEvents()
        assert panel.session.current_index == 2 and panel.timeline_slider.value() == 2
        assert _pixels(panel) != first_pixels
        panel.previous_button.click()
        assert panel.timeline_slider.value() == 1
        assert "MODEL_PRELABEL" in panel.timeline_state_label.text() or "NEEDS_REVIEW" in panel.timeline_state_label.text()
        assert "model_prelabeled" in panel.evidence_widget.item(0).text()
        panel.next_button.click()
        assert panel.timeline_slider.value() == 2
        panel.sequence_combo.setCurrentIndex(2)
        assert panel.timeline_slider.value() == 0
        assert panel.frame_label.text().startswith("帧 1 / 5")
        assert (panel.canvas.sceneRect().width(), panel.canvas.sceneRect().height()) == (72, 112)
        assert [(b.x(), b.y(), b.width(), b.height()) for b in _boxes(panel)] == [(3, 7, 17, 29)]
        assert "obstacle" in panel.evidence_widget.item(0).text()
        panel.timeline_slider.setValue(4)
        assert "tracker_propagated" in panel.evidence_widget.item(0).text()
        assert "track=" in panel.evidence_widget.item(0).text()
        timestamp = panel.session.current_view().frame.extras["capture_sequence"]["timestamp"]
        assert panel.time_label.text() == f"记录时间：{timestamp}"
        assert "非 fresh Live SceneState" in panel.source_label.text()
        assert before == (f["store"].path.read_bytes(), f["context"].path.read_bytes(), f["index"].path.read_bytes())
    finally: panel.close()


def test_replay_canvas_drag_is_readonly_and_leaves_annotation_store_unchanged(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    try:
        qapp.processEvents()
        before = f["store"].path.read_bytes()
        start = panel.canvas.mapFromScene(10, 10)
        end = panel.canvas.mapFromScene(30, 40)
        QTest.mousePress(panel.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(panel.canvas.viewport(), end)
        QTest.mouseRelease(panel.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, end)
        assert f["store"].path.read_bytes() == before
        assert panel.canvas._drag_origin is None and panel.canvas._preview_item is None
        assert len(_boxes(panel)) == 1
    finally: panel.close()


@pytest.mark.parametrize("fault", ("frame_missing", "frame_corrupt", "manifest_corrupt", "foreign_dataset"))
def test_bad_resources_clear_old_pixels_and_coordinates(qapp, tmp_path, fault):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    try:
        if fault == "frame_missing": Path(panel.session.current_view().image_path).unlink()
        if fault == "frame_corrupt": Path(panel.session.current_view().image_path).write_bytes(b"corrupt")
        if fault == "manifest_corrupt": f["store"].path.write_text("{}")
        if fault == "foreign_dataset":
            foreign = AnnotationProjectStore(tmp_path / "foreign")
            foreign.create(project_id="other.dataset", display_name="Other", classes=["other"])
            f["store"].path.write_bytes(foreign.path.read_bytes())
        panel.refresh_source(force=True)
        assert panel.session is None
        assert panel.canvas._pixmap_item is None and _boxes(panel) == []
        assert panel.evidence_widget.count() == 0
        assert not panel.timeline_slider.isEnabled()
        assert "无法读取" in panel.empty_label.text()
    finally: panel.close()


@pytest.mark.parametrize("empty", ("no_project", "unselected", "empty_dataset"))
def test_empty_sources_give_a_product_next_step_without_ids(qapp, tmp_path, empty):
    f = _recorded_project(tmp_path, record=False)
    if empty == "unselected": _select_product_roles(f, ())
    panel = ProjectReplayReviewWidget(lambda: None if empty == "no_project" else f["manifest"].manifest_path)
    try:
        panel.set_active(True)
        assert panel.frame_label.text() == "帧 0 / 0"
        assert panel.canvas._pixmap_item is None
        assert "Project" in panel.empty_label.text() or "Training & Models" in panel.empty_label.text()
        assert not panel.next_button.isEnabled()
    finally: panel.close()


def test_dataset_reselection_rejects_old_slider_position_and_shows_new_first_frame(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    try:
        panel.timeline_slider.setValue(4)
        new = AnnotationProjectStore(f["root"] / "Assets/Datasets/alternative")
        new.create(project_id="alternative.dataset", display_name="Alternative", classes=["terrain"])
        from tests.test_layer5b_replay_review_workbench import _png
        source = tmp_path / "alternative_frames"
        _png(source / "one.png", width=160, height=48, rgb=(35, 115, 190))
        new.import_image_folder(source)
        asset = KoyoriProjectAssetEntry(asset_id="asset.dataset.alternative", asset_kind="annotation_project",
            ownership=OWNERSHIP_INTERNAL, stable_identity=KoyoriProjectStableIdentity(
                identity_type="annotation_project", identity={"project_id": "alternative.dataset"}),
            locator=KoyoriProjectAssetLocator(ownership=OWNERSHIP_INTERNAL,
                relative_path=new.root.relative_to(f["root"]).as_posix()), authority="annotation_project_manifest",
            display_name="Alternative", fingerprint={})
        f["index"].add_asset(asset, expected_revision=5)
        f["context"].set_selection(ROLE_TRAINING_DATASET, asset.asset_id, expected_revision=5)
        # A queued navigation from the old recording must not be applied here.
        panel._timeline_changed(4)
        assert panel.session.project.project_id == "alternative.dataset"
        assert panel.session.current_index == 0 and panel.timeline_slider.value() == 0
        assert panel.canvas.sceneRect().width() == 160
        assert _boxes(panel) == []
        assert "未记录时间" in panel.time_label.text()
        assert "没有已保存标注" in panel.evidence_widget.item(0).text()
    finally: panel.close()


def test_external_annotation_revision_refreshes_existing_session(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    try:
        frame = panel.session.current_frame_id
        cursor = panel.session
        f["store"].add_annotation(frame_id=frame, class_id=0, bbox={"x": 1, "y": 2, "width": 8, "height": 9})
        panel.refresh_source()
        assert panel.session is cursor
        assert len(_boxes(panel)) == 2
        assert panel.session.project.revision == f["store"].load().revision
    finally: panel.close()


def test_saved_pixel_owner_rejects_stale_cursor_and_changed_bytes(tmp_path):
    f = _recorded_project(tmp_path)
    session = ReplayReviewSession(f["store"].root)
    view = session.current_view()
    assert "sha256:" + sha256(session.current_image_bytes()).hexdigest() == view.frame.content_sha256
    session.store.add_hard_sample(frame_id=view.frame.frame_id, reason="new review")
    with pytest.raises(TrainingDatasetProjectError, match="REPLAY_REVIEW_PROJECT_CHANGED"):
        session.current_image_bytes()
    session.reload()
    Path(view.image_path).write_bytes(b"foreign pixels")
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
        session.current_image_bytes()


class RecordingController(_CoordinatorController):
    """Real shared-plane owner, idle product reads, and forbidden input ports."""
    def __init__(self, coordinator, manifest):
        super().__init__(coordinator)
        self.koyori_project_manifest_path = manifest
        self.session_fact = {}
        self.controls = []
        self.fail_unsubscribe = False
        self.window_service = _MutableWindowService([_window(101, title="Fixture target")])
        self.window_authority = ProductWindowTargetAuthority(window_service=self.window_service,
            repository=WindowTargetProfileRepository(Path(manifest).parent.parent / "shared/window_target_repository.json"))
        self.window_authority.bind_profile("dnf-window")

    def window_target_status(self): return self.window_authority.snapshot().to_dict()
    def captured_frame(self, frame):
        lease = self.window_authority.resolve_role_lease("primary")
        return replace(frame, captured_at_monotonic=time.monotonic(), metadata=(
            ("product_window_target_profile_id", lease.profile_id),
            ("product_window_target_lease_id", lease.lease_id),
            ("product_binding_generation", str(lease.binding_generation)),
            ("product_window_generation", str(lease.window_generation)),
        ))
    def practice_session_status(self): return self.session_fact
    def environment_snapshot(self): return {"configured_mode": "DISABLED"}
    def practice_episode_recent(self, **_): return []
    def practice_permission_profiles(self): return []
    def gameplay_io_catalog(self): return {"capture_providers": [], "output_backends": []}
    def body_vocabulary_catalog(self, **_): return {}
    def learned_capability_catalog(self, **_): return {}
    def verified_gameplay_skill_binding_status(self): return {}
    def authoritative_visual_overlay_snapshot(self): return {}
    def authoritative_visual_demand_snapshot(self): return {}
    def start_practice_session(self, **_): raise AssertionError("Replay must not submit a run")
    def observe_once(self): raise AssertionError("Replay must not request observation")
    def configure_observation(self, **_): raise AssertionError("Replay must not configure observation")
    def pause_practice_session(self, **kwargs): self.controls.append(("pause", kwargs)); return {}
    def resume_practice_session(self, **kwargs): raise AssertionError("Replay must not resume input")
    def takeover_practice_session(self, **kwargs): self.controls.append(("takeover", kwargs)); return {}
    def cancel_practice_session(self, **kwargs): self.controls.append(("stop", kwargs)); return {}
    def emergency_stop_practice_session(self, **kwargs): self.controls.append(("emergency", kwargs)); return {}
    def authoritative_visual_unsubscribe(self, *, consumer_id):
        if self.fail_unsubscribe: raise RuntimeError("control channel unavailable")
        return super().authoritative_visual_unsubscribe(consumer_id=consumer_id)


def _button(dialog, text):
    return next(b for b in dialog.findChildren(QPushButton) if b.text() == text)


def test_same_gameplay_window_releases_live_and_resumes_exact_authoritative_path(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    _select_product_roles(f, (ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET))
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = RecordingController(owner, f["manifest"].manifest_path)
    dialog = open_gameplay_trial_workbench(None, controller)
    try:
        qapp.processEvents()
        assert plane.snapshot()["subscriber_count"] == 1
        assert not _button(dialog, "停止").isEnabled()
        assert not _button(dialog, "继续").isEnabled()
        _publish_resident_frame(owner, "resident-gtw1", controller.captured_frame(_frame(1)))
        dialog._a04_live_canvas_timer.timeout.emit()
        live = dialog.findChild(AuthoritativeLiveCanvasWidget)
        assert live.frame_token().endswith("frame=1")
        projection = owner.snapshot()["latest_projection"]
        select = dialog.findChild(QComboBox, "gameplayViewMode")
        select.setCurrentIndex(1)
        replay = dialog.findChild(ProjectReplayReviewWidget)
        assert replay.isVisible() and replay.session is not None
        assert plane.snapshot()["subscriber_count"] == 0
        assert dialog._a04_live_canvas_client.buffer_capacity_bytes == 0
        assert live.frame_token() == "" and live._image is None
        assert owner.snapshot()["latest_projection"] == projection
        polls, subscriptions = controller.snapshot_calls, controller.subscribe_calls
        dialog._a04_live_canvas_timer.timeout.emit()
        dialog._a07_visibility_demand_timer.timeout.emit()
        assert (controller.snapshot_calls, controller.subscribe_calls) == (polls, subscriptions)
        controller.session_fact = {"session_id": "existing.exact", "state": "PAUSED", "terminal": False}
        dialog._v490_poll_timer.timeout.emit()
        assert not _button(dialog, "继续").isEnabled()
        assert not _button(dialog, "开始一次测试").isEnabled()
        assert not _button(dialog, "观察一次场景").isEnabled()
        assert not _button(dialog, "恢复后台感知").isEnabled()
        assert _button(dialog, "停止").isEnabled()
        _button(dialog, "停止").click()
        assert controller.controls == [("stop", {"session_id": "existing.exact"})]
        select.setCurrentIndex(0)
        assert replay.session is None and replay.canvas._pixmap_item is None
        assert plane.snapshot()["subscriber_count"] == 1
        assert _button(dialog, "继续").isEnabled()
        _publish_resident_frame(owner, "resident-gtw1", controller.captured_frame(_frame(2, width=12, height=6)))
        dialog._a04_live_canvas_timer.timeout.emit()
        assert live.frame_token().endswith("frame=2")
        assert controller.controls == [("stop", {"session_id": "existing.exact"})]
    finally:
        dialog.close()
        qapp.processEvents()
        assert plane.snapshot()["subscriber_count"] == 0
        owner.close()


def test_failed_live_release_blocks_replay_and_close_retries_same_subscription(qapp, tmp_path):
    f = _recorded_project(tmp_path)
    _select_product_roles(f, (ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET))
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = RecordingController(owner, f["manifest"].manifest_path)
    dialog = open_gameplay_trial_workbench(None, controller)
    try:
        qapp.processEvents()
        controller.fail_unsubscribe = True
        select = dialog.findChild(QComboBox, "gameplayViewMode")
        select.setCurrentIndex(1)
        assert select.currentData() == "LIVE"
        assert dialog.findChild(ProjectReplayReviewWidget).session is None
        assert dialog._a04_live_canvas_client.started
        assert plane.snapshot()["subscriber_count"] == 1
        controller.fail_unsubscribe = False
        dialog.close()
        qapp.processEvents()
        assert plane.snapshot()["subscriber_count"] == 0
    finally:
        # Qt WA_DeleteOnClose may already have destroyed this dialog.
        if isValid(dialog):
            dialog.close()
        owner.close()
