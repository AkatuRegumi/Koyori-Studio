"""G02 isolated product-chain tests. SDK/YOLO doubles, no real Windows/GPU acceptance."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import time
import uuid

import pytest

from test_game_observation_g01 import saved_recognition, _UiController
from test_product_window_target_binding_wb4 import _MutableWindowService, _window, _authority
from test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
from automation_studio import gameplay_trial_workbench as ui
from automation_studio.koyori_project_context import KoyoriProjectContextError
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.nodes.builtin import default_registry
from automation_studio.temporal_scene_state import TemporalSceneStateProfile
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.authoritative_visual_overlays import project_scene_state_overlays
from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult


class _SequenceYOLO(_FakePersistentSession):
    frames = []
    cursor = 0
    on_detect = None

    def detect_rgb(self, _payload, **kwargs):
        self.request_count += 1
        cls = type(self)
        positions = cls.frames[min(cls.cursor, len(cls.frames) - 1)]
        cls.cursor += 1
        if cls.on_detect:
            cls.on_detect()
        return YOLOBackendResult(ok=True, detections=[
            {"label": "synthetic", "class_id": 0, "confidence": .91,
             "box": {"x": x, "y": 20, "width": 8, "height": 10}} for x in positions
        ], backend_id="ultralytics", model_id=str(self.model_path), detail="isolated model boundary")


def _runtime(source, tmp_path, monkeypatch, frames):
    from automation_studio import approved_model_runtime_product as models
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.read_only_perception_product import materialize_read_only_perception_product
    monkeypatch.setattr(models, "PersistentUltralyticsYOLOSession", _SequenceYOLO)
    _SequenceYOLO.frames, _SequenceYOLO.cursor, _SequenceYOLO.on_detect = frames, 0, None
    _SequenceYOLO.instances.clear()
    target = _window(812, title="synthetic editor", class_name="Editor", executable=r"C:\Synthetic\Editor.exe")
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    coordinator = AuthoritativeVisualHandoffCoordinator()
    coordinator.subscribe_frame_data_plane("g02-isolated")
    session_id = "g02-isolated:" + uuid.uuid4().hex
    compiled = compile_saved_blueprint_product(source)
    runtime = materialize_read_only_perception_product(load_blueprint_v2(source), compiled.plan,
        source_blueprint_path=source, run_id=session_id, window_service=windows,
        windows_capture_module=_FakeWindowsCaptureModule(bytes((21, 37, 53)) * 320 * 180, 320, 180),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        frame_data_plane_publisher=coordinator.frame_data_plane_publisher_for_resident_session(session_id),
        scene_state_projection_observer=lambda scene: coordinator.publish_resident_scene_state(scene, session_id))
    return runtime, coordinator, windows, authority


def _scene(runtime):
    return ResidentEnvironmentContext._observe_runtime(runtime)


def _author(source, **changes):
    service = GameplayIOProfileService(project_root=source.parents[2], node_registry=default_registry())
    return service.author_temporal_observation_profile(source_blueprint_path=source,
        expected_source_blueprint_sha256=sha256(source.read_bytes()).hexdigest(),
        temporal_scene_profile={**TemporalSceneStateProfile(enabled=True, max_retained_age_ms=3000).to_dict(), **changes})


def test_saved_temporal_resource_compiles_preserving_assets_and_admission(saved_recognition):
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.runtime_model_admission_product import inspect_runtime_model_admission_context
    _, model, source, _ = saved_recognition
    before = source.read_bytes(), model.read_bytes()
    authored = _author(source)
    derived = Path(authored["blueprint_path"])
    assert derived != source and before == (source.read_bytes(), model.read_bytes())
    project = load_blueprint_v2(derived)
    assert any(r.resource_type == "temporal_scene_profile" for r in project.resources)
    compiled = compile_saved_blueprint_product(derived)
    scene = compiled.plan.node_map()[authored["scene_state_source_node_id"]]
    assert scene.params["temporal_scene_profile"] == authored["temporal_scene_profile"]
    assert scene.params["temporal_scene_profile"]["enabled"]
    assert authored["temporal_scene_profile"]["max_retained_age_ms"] == 3000
    assert not authored["capture_authority"] and not authored["runner_authority"]
    assert all(r["admission_state"] != "admitted" for r in inspect_runtime_model_admission_context(derived)["bindings"])
    assert _author(source)["blueprint_path"] == str(derived.as_posix())


def test_temporal_authoring_rejects_source_change_and_disabled_profile(saved_recognition):
    _, _, source, _ = saved_recognition
    service = GameplayIOProfileService(project_root=source.parents[2], node_registry=default_registry())
    with pytest.raises(ValueError, match="SOURCE_CHANGED"):
        service.author_temporal_observation_profile(source_blueprint_path=source,
            expected_source_blueprint_sha256="old", temporal_scene_profile={"enabled": True})
    with pytest.raises(ValueError, match="DISABLED"):
        service.author_temporal_observation_profile(source_blueprint_path=source,
            expected_source_blueprint_sha256=sha256(source.read_bytes()).hexdigest(),
            temporal_scene_profile={"enabled": False})


def test_formal_temporal_sequence_and_qt_never_reuses_missing_current_box(saved_recognition, monkeypatch, tmp_path):
    from automation_studio.authoritative_visual_live_client import LiveCanvasFrame
    from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
    from PySide6.QtWidgets import QApplication
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch,
        [[30], [33], [48], [], [50], [], [], [], [210]])
    app = QApplication.instance() or QApplication([])
    canvas = AuthoritativeLiveCanvasWidget()
    scenes = []
    try:
        for i in range(9):
            scene = _scene(runtime)
            scenes.append(scene)
            temporal = scene["temporal_scene"]
            assert str(temporal["frame_id"]) == str(scene["frame_id"])
            assert temporal["observed_at_ms"] == scene["observed_at_ms"]
            assert temporal["source_identity"]["model_bindings"]
            visual = coordinator.snapshot()["latest_projection"]
            overlay = project_scene_state_overlays(visual_projection=visual, scene_state=scene,
                now_ms=scene["observed_at_ms"])
            assert overlay.temporal_scene == temporal, (overlay.reason, visual, temporal["source_identity"], scene["perception"]["frame_manifest"])
            frame = visual["frame"]
            live = LiveCanvasFrame(True, "synthetic", frame_id=str(frame["frame_id"]),
                width=320, height=180, stride=960, pixel_format="RGB",
                buffer=bytearray(bytes((21, 37, 53)) * 320 * 180), projection=visual)
            assert canvas.set_live_frame(live)
            canvas.set_scene_overlay_snapshot({"scene_state_revision": i + 1, "overlay": overlay.to_dict()})
            text = canvas.temporal_summary_text()
            assert "Temporal CURRENT" in text
            if i in (3, 5, 6, 7):
                assert not overlay.overlays and not temporal["current_entities"]
                assert "UNKNOWN" in text and "最近有效位置" in text
                assert not canvas.scene_overlay_snapshot()["overlay_count"]
            if i == 3:
                assert temporal["temporarily_lost_tracks"]
            if i == 7:
                assert temporal["lost_tracks"] and not temporal["tracked_entities"]
            # Delayed metadata cannot attach to a different publication.
            wrong = deepcopy(overlay.to_dict())
            wrong["publication_sequence"] -= 1
            assert not canvas.set_scene_overlay_snapshot({"overlay": wrong})
            assert not canvas.temporal_summary_text()
        track = scenes[0]["temporal_scene"]["current_entities"][0]["track_id"]
        for i in (1, 2, 4):
            entity = scenes[i]["temporal_scene"]["current_entities"][0]
            assert entity["track_id"] == track
            assert entity["continuity"] == "continued"
            record = scenes[i]["temporal_scene"]["visible_tracks"][0]
            assert record["source_event_ids"] and record["source_evidence_ids"]
            assert record["source_provenance"][0]["resource_revision"]
        assert scenes[-1]["temporal_scene"]["current_entities"][0]["track_id"] != track
        assert not scenes[-1]["temporal_scene"]["diagnostics"]["track_loss_proves_physical_absence"]
        stale = project_scene_state_overlays(visual_projection=visual, scene_state=scene,
            now_ms=scene["expires_at_ms"] + 1)
        canvas.set_live_frame(live)
        canvas.set_scene_overlay_snapshot({"overlay": stale.to_dict()})
        assert "Temporal STALE" in canvas.temporal_summary_text()
        assert "当前位置" not in canvas.temporal_summary_text()
    finally:
        runtime.close()
        coordinator.data_plane.close()
        canvas.close()
    assert all(s.closed for s in _SequenceYOLO.instances)
    assert runtime.closed


def test_yolo_frame_instances_reorder_without_swapping_owner_tracks_and_lease_race_rejects(saved_recognition, monkeypatch, tmp_path):
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, windows, authority = _runtime(derived, tmp_path, monkeypatch, [[40, 200], [202, 42], [44, 204]])
    try:
        first, second = _scene(runtime), _scene(runtime)
        tracks1 = sorted(first["temporal_scene"]["visible_tracks"], key=lambda t: t["position"]["x"])
        tracks2 = sorted(second["temporal_scene"]["visible_tracks"], key=lambda t: t["position"]["x"])
        assert len(tracks1) == len(tracks2) == 2
        assert [t["track_id"] for t in tracks1] == [t["track_id"] for t in tracks2]
        assert all(e["source_identity_scope"] == "frame" for e in second["temporal_scene"]["current_entities"])
        old_revision = runtime.scene_source.temporal_scene_tracker.snapshot()["revision"]
        new_target = _window(913, title="synthetic drawing", class_name="DrawingApp", executable=r"C:\Synthetic\Drawing.exe")
        windows.windows.append(new_target)
        _SequenceYOLO.on_detect = lambda: authority.bind_selected_window(new_target,
            profile_id="g02-other-window", display_name="Other synthetic window")
        from automation_studio.capture_source_registry import CaptureSourceContractError
        with pytest.raises(CaptureSourceContractError, match="LEASE_INVALID"):
            _scene(runtime)
        assert runtime.scene_source.temporal_scene_tracker.snapshot()["revision"] == old_revision
        assert runtime.scene_source.last_scene_state["frame_id"] == second["frame_id"]
    finally:
        runtime.close()
        coordinator.data_plane.close()


@pytest.mark.parametrize("outcome", ["apply", "cancel", "target_changed", "source_changed", "readback_mismatch", "layers",
    "configure_failure", "resident_race", "project_race", "late_resident_race", "author_resident_race"])
def test_qt_temporal_resource_confirmation_and_owner_readback(saved_recognition, monkeypatch, outcome):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QLabel, QMessageBox
    manifest, model, source, _ = saved_recognition
    app = QApplication.instance() or QApplication([])

    class Controller(_UiController):
        authored = []
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.revision = 3
        @property
        def config_revision(self):
            return self.revision
        @config_revision.setter
        def config_revision(self, value):
            self.revision = value
        def configure_observation(self, **kwargs):
            if outcome == "author_resident_race":
                assert kwargs["expected_configuration_revision"] != self.revision
                raise RuntimeError("OBSERVATION_CONFIGURATION_CHANGED")
            assert kwargs["expected_configuration_revision"] == self.revision
            assert kwargs["require_idle"] is True
            assert kwargs["expected_window_lease"] == self.window_target_status()["runtime_lease"]
            if outcome == "configure_failure":
                raise RuntimeError("OBSERVATION_CONFIGURATION_BUSY")
            if outcome == "resident_race":
                self.revision += 1
                self.source = "another-owner"
                raise RuntimeError("OBSERVATION_CONFIGURATION_CHANGED")
            result = super().configure_observation(**kwargs)
            if outcome == "project_race":
                # A legitimate Owner changed Project after Resident accepted.
                other = _author(source, max_retained_age_ms=7000)["blueprint_path"]
                ui.register_observation_blueprint(manifest, other)
                preview = ui.preview_project_blueprint_authoring(manifest, ui.ROLE_OBSERVATION_BLUEPRINT, other)
                ui.commit_project_blueprint_authoring(manifest, ui.ROLE_OBSERVATION_BLUEPRINT, confirmed_preview=preview)
                self.other_project_source = other
            return result
        def environment_snapshot(self):
            result = super().environment_snapshot()
            result["configuration_revision"] = self.revision
            if self.source and self.source != "another-owner":
                paths = self.configure_calls[-1].get("observation_layer_paths", [])
                result["observation_layer_paths"] = paths
                result["configured_source_identity"] = ResidentEnvironmentContext._capture_source_identity(Path(self.source), paths)
                if outcome == "late_resident_race" and Path(ui.inspect_project_recognition_source(manifest)["source_blueprint_path"]) == Path(self.source):
                    self.revision += 1
                    self.source = "another-owner"
                    result.update(source_blueprint_path=self.source, configuration_revision=self.revision)
            return result
        def author_gameplay_temporal_observation_profile(self, **kwargs):
            self.authored.append(kwargs)
            if outcome == "author_resident_race":
                self.revision += 1
                self.source = "another-owner"
            return GameplayIOProfileService(project_root=source.parents[2], node_registry=default_registry()).author_temporal_observation_profile(**kwargs)

    controller = Controller(manifest, source)
    original_defaults = ui.project_gameplay_workbench_defaults
    def defaults(p):
        result = original_defaults(p)
        result.update(window_target_status="RESOLVED", window_target_profile_id="project-target", window_target_configured=True)
        return result
    monkeypatch.setattr(ui, "project_gameplay_workbench_defaults", defaults)
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: None)
    if outcome == "layers":
        from automation_studio.project_observation_layer_stack import upsert_project_meter_observation_layer
        upsert_project_meter_observation_layer(manifest, base_observation_path=source,
            measurement_key="signal", target_rgb=(21, 37, 53), tolerance=3,
            sample_region={"x": 10, "y": 10, "width": 20, "height": 20})
    def confirm(self):
        assert self.objectName() == "gameplayTemporalProfileEditor"
        if outcome == "target_changed": controller.generation += 1
        if outcome == "source_changed": source.write_text(source.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        if outcome == "readback_mismatch": controller.wrong_readback = True
        return QDialog.DialogCode.Rejected if outcome == "cancel" else QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog, "exec", confirm)
    before = model.read_bytes(), source.read_bytes()
    dialog = ui.open_gameplay_trial_workbench(None, controller)
    try:
        for timer in dialog.findChildren(QTimer): timer.stop()
        button = dialog.findChild(QPushButton, "gameplayTemporalProfile")
        assert button and button.isEnabled()
        button.click()
        status = dialog.findChild(QLabel, "gameplayRecognitionStatus").text()
        if outcome in ("cancel", "target_changed", "source_changed"):
            assert not controller.authored and not controller.configure_calls, status
            if outcome == "source_changed":
                # The source bytes changed after the confirmed preview:
                # Project authority must classify the old selection as DRIFTED.
                assert source.read_bytes() != before[1], ("source edit did not occur", status)
                with pytest.raises(KoyoriProjectContextError, match="status=DRIFTED"):
                    ui.inspect_project_recognition_source(manifest)
            else:
                assert ui.inspect_project_recognition_source(manifest)["source_blueprint_path"] == str(source.resolve())
        elif outcome in ("configure_failure", "resident_race", "author_resident_race"):
            assert ui.inspect_project_recognition_source(manifest)["source_blueprint_path"] == str(source.resolve())
            assert "部分完成" in status
            if outcome == "resident_race": assert controller.source == "another-owner"
        else:
            assert len(controller.authored) == len(controller.configure_calls) == 1, status
            selected = ui.inspect_project_recognition_source(manifest)
            if outcome == "readback_mismatch":
                assert selected["source_blueprint_path"] == str(source.resolve())
            elif outcome == "project_race":
                assert Path(selected["source_blueprint_path"]) == Path(controller.other_project_source)
                assert selected["source_blueprint_path"] != controller.source
            else:
                assert selected["source_blueprint_path"] != str(source.resolve())
            assert all(r["admission_state"] != "admitted" for r in selected["bindings"])
            assert controller.configure_calls[0]["mode"] == "ON_DEMAND"
            if outcome in ("apply", "layers"):
                assert "已配置并回读" in status and "尚未推理" in status
            else:
                assert "未确认生效" in status and "部分完成" in status
            if outcome == "layers":
                from automation_studio.project_observation_layer_stack import inspect_project_observation_layer_stack
                old_stack = inspect_project_observation_layer_stack(manifest, base_observation_path=source)
                new_stack = inspect_project_observation_layer_stack(manifest, base_observation_path=selected["source_blueprint_path"])
                assert old_stack["layer_count"] == new_stack["layer_count"] == 1
                assert controller.configure_calls[0]["observation_layer_paths"] == new_stack["layer_paths"]
                assert new_stack["layer_paths"] != old_stack["layer_paths"]
        assert model.read_bytes() == before[0]
        if outcome != "source_changed": assert source.read_bytes() == before[1]
    finally:
        dialog.close()
        dialog.deleteLater()


def test_local_control_and_shell_share_existing_authoring_service(saved_recognition, tmp_path):
    from automation_studio.resident_local_control import (ResidentLocalControlServer,
        CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION as OP,
        RESIDENT_LOCAL_CONTROL_OPERATIONS, RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS)
    from test_v4_503_0_gameplay_meter_observer_productization import _RecordingShell
    _, _, source, _ = saved_recognition
    request = {"source_blueprint_path": str(source),
        "expected_source_blueprint_sha256": sha256(source.read_bytes()).hexdigest(),
        "temporal_scene_profile": TemporalSceneStateProfile(enabled=True).to_dict()}
    server = ResidentLocalControlServer(object(), object(), state_dir=tmp_path / "resident",
        request_process_stop=lambda reason: None, started_at_ms=1,
        gameplay_io_profile_service=GameplayIOProfileService(project_root=tmp_path, node_registry=default_registry()))
    result = server._dispatch(OP, request)
    assert result["temporal_scene_profile"]["enabled"]
    assert OP in RESIDENT_LOCAL_CONTROL_OPERATIONS and OP not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    with pytest.raises(ValueError): server._dispatch(OP, {**request, "authorize_input": True})
    shell = _RecordingShell(tmp_path)
    shell.author_gameplay_temporal_observation_profile(**request)
    assert shell.calls == [(OP, request)]


def test_capture_generation_reset_and_long_pause_cannot_revive_old_tracks(saved_recognition, monkeypatch, tmp_path):
    _, _, source, _ = saved_recognition
    derived = Path(_author(source, max_retained_age_ms=50)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch, [[40]])
    try:
        first = _scene(runtime)
        old = first["temporal_scene"]["visible_tracks"][0]["track_id"]
        time.sleep(.07)
        second = _scene(runtime)
        assert second["temporal_scene"]["visible_tracks"][0]["track_id"] != old
        assert any(e.get("reason") == "retained_age_exceeded" for e in second["temporal_scene"]["events"])
        runtime.scene_source.capture_session.reset_device_generation("isolated-device-reset")
        third = _scene(runtime)
        assert third["temporal_scene"]["diagnostics"]["source_identity_reset"]
        assert third["temporal_scene"]["source_identity"]["source_generation"] > second["temporal_scene"]["source_identity"]["source_generation"]
        assert third["temporal_scene"]["visible_tracks"][0]["track_id"] != second["temporal_scene"]["visible_tracks"][0]["track_id"]
        visual = coordinator.snapshot()["latest_projection"]
        assert not project_scene_state_overlays(visual_projection=visual, scene_state=second).ok
    finally:
        runtime.close()
        coordinator.data_plane.close()


def test_model_revision_race_rejected_before_temporal_commit_and_new_revision_restarts(saved_recognition, monkeypatch, tmp_path):
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from automation_studio.approved_model_runtime_product import ApprovedModelRuntimeError
    _, model, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch, [[40], [42]])
    try:
        first = _scene(runtime)
        revision = runtime.scene_source.temporal_scene_tracker.snapshot()["revision"]
        changed = load_blueprint_v2(derived)
        for resource in changed.resources:
            if resource.resource_type == "model_resource":
                resource.value["resource_revision"] = "rev-synthetic-next"
            if resource.resource_type == "observer_profile":
                for binding in resource.value.get("model_bindings", []):
                    binding["resource_revision"] = "rev-synthetic-next"
        _SequenceYOLO.on_detect = lambda: save_blueprint_v2(changed, derived)
        with pytest.raises(ApprovedModelRuntimeError): _scene(runtime)
        assert runtime.scene_source.temporal_scene_tracker.snapshot()["revision"] == revision
        assert runtime.scene_source.last_scene_state["frame_id"] == first["frame_id"]
    finally:
        runtime.close()
        coordinator.data_plane.close()
    from automation_studio.vision_model_deployment_product import author_or_reuse_primary_wgc_observation_blueprint
    from automation_studio.vision_model_deployment_binding_product import submit_vision_model_bindings
    revised_model = load_blueprint_v2(model)
    for resource in revised_model.resources:
        if resource.resource_type == "model_resource":
            resource.value["resource_revision"] = "rev-synthetic-next"
    save_blueprint_v2(revised_model, model)  # isolated approved fixture, never a user asset
    deployed = Path(author_or_reuse_primary_wgc_observation_blueprint(model, project_root=tmp_path)["blueprint_path"])
    submit_vision_model_bindings(model, deployed, human_confirmed=True)
    next_source = Path(_author(deployed)["blueprint_path"])
    submit_vision_model_admissions(next_source, human_confirmed=True)
    next_runtime, next_coordinator, _, _ = _runtime(next_source, tmp_path, monkeypatch, [[43]])
    try:
        next_scene = _scene(next_runtime)
        assert next_scene["temporal_scene"]["visible_tracks"][0]["track_id"] != first["temporal_scene"]["visible_tracks"][0]["track_id"]
        assert next_scene["temporal_scene"]["source_identity"]["model_bindings"][0][-1] == "rev-synthetic-next"
        visual = next_coordinator.snapshot()["latest_projection"]
        # Even if frame counters restart, the prior materialization is foreign.
        prior = deepcopy(first)
        assert not project_scene_state_overlays(visual_projection=visual, scene_state=prior).ok
    finally:
        next_runtime.close()
        next_coordinator.data_plane.close()


def test_resident_temporal_cadence_stop_cleanup_and_new_session_identity(saved_recognition, monkeypatch, tmp_path):
    from automation_studio import approved_model_runtime_product as models
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    monkeypatch.setattr(models, "PersistentUltralyticsYOLOSession", _SequenceYOLO)
    _SequenceYOLO.frames, _SequenceYOLO.cursor, _SequenceYOLO.on_detect = [[40], [42], []], 0, None
    _SequenceYOLO.instances.clear()
    target = _window(914, title="synthetic canvas", class_name="DrawingApp", executable=r"C:\Synthetic\Drawing.exe")
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    scenes = []
    env = ResidentEnvironmentContext(capture_window_service=windows,
        windows_capture_module=_FakeWindowsCaptureModule(bytes((21, 37, 53)) * 320 * 180, 320, 180),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot,
        minimum_low_frequency_interval_ms=50,
        visual_projection_observer=lambda scene, session_id: scenes.append((scene, session_id)))
    try:
        env.configure(mode="LOW_FREQUENCY", source_blueprint_path=derived, low_frequency_interval_ms=100)
        deadline = time.monotonic() + 4
        while len(scenes) < 3 and time.monotonic() < deadline: time.sleep(.01)
        assert len(scenes) >= 3, env.snapshot().to_dict()
        assert scenes[0][0]["temporal_scene"]["visible_tracks"][0]["track_id"] == scenes[1][0]["temporal_scene"]["visible_tracks"][0]["track_id"]
        assert scenes[2][0]["temporal_scene"]["temporarily_lost_tracks"]
        stopped = env.configure(mode="ON_DEMAND", source_blueprint_path=derived).to_dict()
        assert not stopped["observation_thread_alive"] and not stopped["active_observation_session_id"]
        assert not stopped["active_task"] and not stopped["last_error"]
        assert all(s.closed for s in _SequenceYOLO.instances)
        # Fresh materialization cannot recover a closed session's Track as CURRENT.
        _SequenceYOLO.frames, _SequenceYOLO.cursor = [[44]], 0
        result = env.observe_fresh_once()
        assert result.ok, result.to_dict()
        assert result.scene_state["temporal_scene"]["visible_tracks"][0]["track_id"] != scenes[0][0]["temporal_scene"]["visible_tracks"][0]["track_id"]
    finally:
        env.close()


def test_layer_copy_preserves_originals_disabled_state_and_rejects_changed_source(saved_recognition):
    from automation_studio.koyori_project_asset_adoption import register_observation_blueprint
    from automation_studio.project_observation_layer_stack import (upsert_project_meter_observation_layer,
        inspect_project_observation_layer_stack, copy_project_observation_layers_to_base,
        set_project_observation_layer_enabled)
    manifest, model, source, _ = saved_recognition
    added = upsert_project_meter_observation_layer(manifest, base_observation_path=source,
        measurement_key="signal", target_rgb=(21, 37, 53), tolerance=3,
        sample_region={"x": 10, "y": 10, "width": 20, "height": 20})
    set_project_observation_layer_enabled(manifest, base_observation_path=source,
        layer_key=added["layer_key"], expected_layer_revision=added["layer_revision"], enabled=False)
    old = inspect_project_observation_layer_stack(manifest, base_observation_path=source)
    original = Path(old["layers"][0]["path"])
    before = source.read_bytes(), model.read_bytes(), original.read_bytes()
    derived = Path(_author(source)["blueprint_path"])
    register_observation_blueprint(manifest, derived)
    assert ui.inspect_project_recognition_source(manifest)["source_blueprint_path"] == str(source.resolve())
    kwargs = dict(source_base_path=source, target_base_path=derived, expected_source_stack=old, human_confirmed=True)
    copied = copy_project_observation_layers_to_base(manifest, **kwargs)
    assert copied["disabled_layer_count"] == 1 and not copied["layer_paths"]
    assert before == (source.read_bytes(), model.read_bytes(), original.read_bytes())
    assert copy_project_observation_layers_to_base(manifest, **kwargs) == copied
    with pytest.raises(ValueError, match="SOURCE_CHANGED"):
        copy_project_observation_layers_to_base(manifest, **{**kwargs, "expected_source_stack": {}})
    with pytest.raises(ValueError, match="CONFIRMATION_REQUIRED"):
        copy_project_observation_layers_to_base(manifest, **{**kwargs, "human_confirmed": False})
