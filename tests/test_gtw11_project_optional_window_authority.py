"""Actual Qt consumers over the existing window authority and shared Live plane."""
from dataclasses import replace
from pathlib import Path
import time

import pytest
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QPushButton, QLabel

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.koyori_project_context import ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET
from automation_studio.koyori_project_home import KoyoriProjectHomeStore, KoyoriProjectHomeError
from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import (
    qapp, _recorded_project, _select_product_roles, RecordingController, _button, _pixels,
)
from tests.test_gameplay_live_canvas_a04_readonly_subscriber import _frame, _publish_resident_frame
from tests.test_product_window_target_binding_wb1 import _window
from tests.test_v4_497_0_gameplay_io_profile_selection_diagnostics import _service

REGRESSION_META = {
    "tiers": ("focused",), "area": "gameplay_window_authority", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


def _other_window(controller):
    other = _window(202, title="Independent chat", class_name="ChatWindow",
        executable=r"C:\Apps\Chat.exe", pid=2002)
    controller.window_service.windows.append(other)
    controller.window_authority.bind_selected_window(other, profile_id="chat-window")


@pytest.fixture
def live_product(tmp_path, qapp):
    f = _recorded_project(tmp_path, record=False)
    _select_product_roles(f, (ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET))
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = RecordingController(owner, f["manifest"].manifest_path)
    yield f, plane, owner, controller
    owner.close()


def _publish(dialog, owner, controller, frame_id=1):
    frame = controller.captured_frame(_frame(frame_id))
    _publish_resident_frame(owner, "resident-current-window", frame)
    dialog._a04_live_canvas_timer.timeout.emit()
    return frame


def _project_bytes(f):
    return {p: p.read_bytes() for p in (f["manifest"].manifest_path,
        f["index"].path, f["context"].path, f["store"].path)}


@pytest.mark.parametrize("window", ("game", "chat"))
def test_projectless_live_requires_only_current_resident_authority(live_product, qapp, monkeypatch, window):
    f, plane, owner, controller = live_product
    if window == "chat": _other_window(controller)
    controller.koyori_project_manifest_path = None
    before = _project_bytes(f)
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    failures = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, _t, text: failures.append(text))
    try:
        assert plane.snapshot()["subscriber_count"] == 1
        _publish(dialog, owner, controller)
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        assert canvas._image is not None and canvas.frame_token().endswith("frame=1")
        assert not _button(dialog, "开始一次测试").isEnabled()
        assert not _button(dialog, "制作基础按键动作…").isEnabled()
        assert dialog.findChild(QPushButton, "gameplayBoundWindowPreview").isEnabled()
        _button(dialog, "冻结画面").click()
        assert canvas._image is not None
        assert _project_bytes(f) == before
        assert controller.koyori_project_manifest_path is None
        _button(dialog, "制作基础按键动作…").clicked.emit()
        assert "GAMEPLAY_SAVE_LOCATION_REQUIRED" in failures[-1]
        assert _project_bytes(f) == before
    finally: dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("selected_target", (True, False))
def test_foreign_project_does_not_block_chat_pixels_or_admit_project_run(
    live_product, qapp, monkeypatch, selected_target,
):
    f, plane, owner, controller = live_product
    if not selected_target: _select_product_roles(f, (ROLE_TRAINING_DATASET,))
    game_frame = controller.captured_frame(_frame(1))
    _other_window(controller)
    before = _project_bytes(f)
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    failures = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, _t, text: failures.append(text))
    try:
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        _publish_resident_frame(owner, "resident-current-window", game_frame)
        dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is None
        _publish(dialog, owner, controller, 2)
        assert canvas._image is not None and canvas.frame_token().endswith("frame=2")
        assert plane.snapshot()["subscriber_count"] == 1
        start = _button(dialog, "开始一次测试")
        assert not start.isEnabled()
        assert not _button(dialog, "制作基础按键动作…").isEnabled()
        # Deliver a formerly enabled UI callback: admission must still reject
        # before the real start port (which raises if called in this fixture).
        start.parentWidget().setEnabled(True)
        start.setEnabled(True)
        start.click()
        assert failures and "GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH" in failures[-1]
        _button(dialog, "制作基础按键动作…").clicked.emit()
        assert "GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH" in failures[-1]
        if selected_target:
            _button(dialog, "按当前窗口新建练习许可").clicked.emit()
            assert "GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH" in failures[-1]
            _button(dialog, "应用按需观察配置").clicked.emit()
            assert "GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH" in failures[-1]
        assert _project_bytes(f) == before
    finally: dialog.close(); qapp.processEvents()


def test_target_switch_retires_frozen_frame_and_exact_old_session(live_product, qapp, monkeypatch):
    f, plane, owner, controller = live_product
    controller.session_fact = {"session_id": "paused.exact", "state": "PAUSED", "terminal": False}
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    failures = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, _t, text: failures.append(text))
    try:
        old = _publish(dialog, owner, controller)
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        _button(dialog, "冻结画面").click()
        assert canvas._image is not None
        _other_window(controller)
        dialog._v490_poll_timer.timeout.emit()
        assert canvas._image is None and canvas.frame_token() == ""
        assert not _button(dialog, "继续").isEnabled()
        assert _button(dialog, "停止").isEnabled()
        _button(dialog, "恢复实时画面").click()
        _publish_resident_frame(owner, "resident-current-window", old)
        dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is None
        _publish(dialog, owner, controller, 2)
        assert canvas.frame_token().endswith("frame=2")
        # Returning to the original profile obtains a new formal lease. It
        # does not restore the paused session's old permission context.
        controller.window_authority.bind_profile("dnf-window")
        dialog._v490_poll_timer.timeout.emit()
        resume = _button(dialog, "继续")
        assert not resume.isEnabled()
        resume.setEnabled(True); resume.click()
        assert "GAMEPLAY_SESSION_CONTEXT_RETIRED" in failures[-1]
        _button(dialog, "停止").click()
        assert controller.controls == [("stop", {"session_id": "paused.exact"})]
    finally: dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("next_project", ("none", "other"))
def test_project_switch_retires_draft_pixels_and_does_not_write_either_project(
    live_product, qapp, tmp_path, next_project,
):
    f, plane, owner, controller = live_product
    other = _recorded_project(tmp_path / "other", record=False)
    _select_product_roles(other, ())
    before = {**_project_bytes(f), **_project_bytes(other)}
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    try:
        _publish(dialog, owner, controller)
        _button(dialog, "冻结画面").click()
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        assert canvas._image is not None
        controller.koyori_project_manifest_path = None if next_project == "none" else other["manifest"].manifest_path
        dialog._v490_poll_timer.timeout.emit()
        assert canvas._image is None and canvas.frame_token() == ""
        assert not _button(dialog, "制作基础按键动作…").isEnabled()
        assert not _button(dialog, "开始一次测试").isEnabled()
        assert {p: p.read_bytes() for p in before} == before
    finally: dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("fault", ("missing_provenance", "foreign_lease", "stale", "generation", "unbound"))
def test_readonly_live_rejects_unproven_pixels_through_existing_shared_plane(live_product, fault):
    f, plane, owner, controller = live_product
    client = AuthoritativeVisualLiveClient(controller, consumer_id="gtw11-readonly")
    try:
        client.start()
        frame = controller.captured_frame(_frame(1))
        _publish_resident_frame(owner, "resident-current-window", frame)
        assert client.poll_latest(window_target=controller.window_target_status()).updated
        if fault == "missing_provenance": frame = replace(frame, metadata=())
        if fault == "foreign_lease":
            metadata = dict(frame.metadata); metadata["product_window_target_lease_id"] = "foreign"
            frame = replace(frame, metadata=tuple(metadata.items()))
        if fault == "stale": frame = replace(frame, captured_at_monotonic=time.monotonic() - 10)
        if fault == "generation": controller.window_authority.bind_profile("dnf-window")
        if fault == "unbound": controller.window_authority.unbind()
        _publish_resident_frame(owner, "resident-current-window", replace(frame, frame_id=2))
        result = client.poll_latest(window_target=controller.window_target_status())
        assert not result.updated
        assert result.reason == ("LIVE_CANVAS_STALE_FRAME" if fault == "stale" else "LIVE_CANVAS_TARGET_MISMATCH")
    finally: client.stop()


def test_projectless_explicit_capture_uses_standard_blueprint_without_project_adoption(
    live_product, qapp, monkeypatch, tmp_path,
):
    f, plane, owner, controller = live_product
    controller.koyori_project_manifest_path = None
    service = _service(tmp_path / "application")
    controller.project_root = tmp_path / "application"
    controller.gameplay_io_catalog = service.catalog
    controller.author_gameplay_observation_profile = service.author_observation_profile
    configurations = []
    environment = {"configured_mode": "DISABLED"}
    controller.environment_snapshot = lambda: dict(environment)
    def configure(**kwargs):
        configurations.append(kwargs)
        environment.update(kwargs, configured_mode=kwargs["mode"])
        return dict(environment)
    controller.configure_observation = configure
    before = _project_bytes(f)
    # Use the real catalog label, retaining explicit provider choice semantics.
    label = next(p["display_label"] for p in service.catalog()["capture_providers"] if p["provider_id"] == "wgc_window")
    locations = []
    def choose(*args):
        locations.append(args[2])
        return label, True
    monkeypatch.setattr(QInputDialog, "getItem", choose)
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    try:
        dialog.findChild(QPushButton, "gameplayBoundWindowPreview").click()
        assert configurations, [label.text() for label in dialog.findChildren(QLabel) if "未启动" in label.text()]
        generated = Path(configurations[0]["source_blueprint_path"])
        assert generated.is_file() and generated.is_relative_to(tmp_path / "application")
        assert str(generated.parent) in locations[0]
        from automation_studio.blueprint_v2 import load_blueprint_v2
        from automation_studio.nodes.builtin import default_registry
        from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
        plan = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(generated), default_registry())
        assert plan is not None
        assert _project_bytes(f) == before
        assert controller.koyori_project_manifest_path is None
    finally: dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("sequence", (1, 2))
def test_projectless_replay_explicit_dataset_keeps_original_store_and_recordings(
    qapp, tmp_path, monkeypatch, sequence,
):
    f = _recorded_project(tmp_path)
    before = _project_bytes(f)
    manifest = [None]
    panel = ProjectReplayReviewWidget(lambda: manifest[0])
    from PySide6.QtCore import QTimer
    def accept_recording_directory():
        picker = qapp.activeModalWidget()
        assert isinstance(picker, QFileDialog)
        picker.setDirectory(str(f["store"].root))
        picker.accept()
    try:
        panel.set_active(True)
        QTimer.singleShot(0, accept_recording_directory)
        panel.open_dataset_button.click()
        assert panel.session is not None
        panel.sequence_combo.setCurrentIndex(sequence)
        first = _pixels(panel)
        panel.timeline_slider.setValue(2)
        assert panel.timeline_slider.value() == 2
        assert panel.session.current_index == panel.session.capture_sequences()[sequence - 1].frame_indices[2]
        if sequence == 1: assert _pixels(panel) != first
        assert _project_bytes(f) == before
        other = _recorded_project(tmp_path / "other", record=False)
        _select_product_roles(other, ())
        manifest[0] = other["manifest"].manifest_path
        panel.refresh_source()
        assert panel.session is None and panel.canvas._pixmap_item is None
        # Explicit offline recording selection is available with a Project too;
        # it does not change the Project's Training Dataset association.
        assert panel.open_dataset_button.isEnabled()
        manifest[0] = None; panel.refresh_source()
        assert panel.session is None  # No implicit reuse of a prior dataset.
    finally: panel.close()


def test_home_quick_mode_persists_no_active_project_and_preserves_recents(tmp_path):
    store = KoyoriProjectHomeStore(tmp_path / "state")
    first = store.create_project(tmp_path / "game", display_name="Game resources")
    second = store.create_project(tmp_path / "chat", display_name="Chat resources")
    state = store.load()
    before = {p: p.read_bytes() for root in (first.project_root, second.project_root)
        for p in Path(root).iterdir() if p.is_file()}
    cleared = store.clear_active_project(expected_revision=state.home_revision)
    assert cleared.active_project_id == "" and cleared.entries == state.entries
    assert KoyoriProjectHomeStore(store.state_dir).load() == cleared
    with pytest.raises(KoyoriProjectHomeError, match="NO_ACTIVE"):
        store.continue_project()
    with pytest.raises(KoyoriProjectHomeError, match="REVISION_CONFLICT"):
        store.clear_active_project(expected_revision=state.home_revision)
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("window", ("game", "chat"))
def test_live_retires_displayed_pixels_when_latest_current_window_frame_is_stale(live_product, qapp, window):
    f, plane, owner, controller = live_product
    if window == "chat": _other_window(controller)
    controller.koyori_project_manifest_path = None
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    try:
        frame = _publish(dialog, owner, controller)
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        assert canvas._image is not None
        _publish_resident_frame(owner, "resident-current-window",
            replace(frame, frame_id=2, captured_at_monotonic=time.monotonic() - 10))
        dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is None and canvas.frame_token() == ""
        assert not _button(dialog, "冻结画面").isEnabled()
    finally: dialog.close(); qapp.processEvents()


def test_capture_selection_target_change_never_configures_a_superseded_window(
    live_product, qapp, tmp_path, monkeypatch,
):
    f, plane, owner, controller = live_product
    controller.koyori_project_manifest_path = None
    service = _service(tmp_path / "application")
    controller.gameplay_io_catalog = service.catalog
    # The original RecordingController forbids author/configure observation
    # and input ports; a target-changing confirmation must never reach them.
    def choose(*args):
        _other_window(controller)
        return args[3][0], True
    monkeypatch.setattr(QInputDialog, "getItem", choose)
    before = _project_bytes(f)
    dialog = open_gameplay_trial_workbench(None, controller)
    qapp.processEvents()
    try:
        dialog.findChild(QPushButton, "gameplayBoundWindowPreview").click()
        errors = [label.text() for label in dialog.findChildren(QLabel) if "未启动" in label.text()]
        assert errors and "当前窗口已变化，请重新确认" in errors[-1]
        assert _project_bytes(f) == before
        assert not (tmp_path / "application/generated_blueprints").exists()
    finally: dialog.close(); qapp.processEvents()


def test_home_projectless_action_uses_existing_home_and_shell_owners():
    source = (Path(__file__).resolve().parents[1] / "automation_studio/koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert 'QPushButton("无项目 · 快速体验"' in source
    assert 'self.project_home_quick_button.clicked.connect(self.enter_projectless_home)' in source
    assert 'project_home.clear_active_project(expected_revision=state.home_revision)' in source
    assert 'controller.clear_koyori_project()' in source
    assert 'project_home_gameplay_button.setEnabled(True)' in source
