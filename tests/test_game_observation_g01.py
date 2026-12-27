"""G01 isolated product/Qt proof. Synthetic WGC + model worker, not Windows/YOLO acceptance."""
from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from automation_studio import gameplay_trial_workbench as ui
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.authoritative_visual_overlays import project_scene_state_overlays
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.koyori_project_asset_adoption import (
    adopt_approved_model_resource_blueprint, adopt_observation_blueprint,
)
from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
from automation_studio.koyori_project_context import KoyoriProjectContextStore
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.vision_model_deployment_product import author_or_reuse_primary_wgc_observation_blueprint
from automation_studio.vision_model_deployment_binding_product import submit_vision_model_bindings
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions
from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
from test_v4_500_vd1_vision_model_deployment_authoring import _approved_model, _prepare_project_root
from test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
from test_product_window_target_binding_wb4 import _MutableWindowService, _window, _authority


@pytest.fixture(params=["marker", "supply"])
def saved_recognition(tmp_path, request):
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=[request.param])
    authored = author_or_reuse_primary_wgc_observation_blueprint(model, project_root=tmp_path)
    source = Path(authored["blueprint_path"])
    submit_vision_model_bindings(model, source, human_confirmed=True)
    manifest = create_koyori_project_manifest(tmp_path / "consumer", display_name=request.param)
    KoyoriProjectAssetIndexStore(manifest).create()
    KoyoriProjectContextStore(manifest).create()
    adopt_approved_model_resource_blueprint(manifest.manifest_path, model, replace_selection=True)
    adopt_observation_blueprint(manifest.manifest_path, source, replace_selection=True)
    return manifest.manifest_path, model, source, request.param


def test_project_recognition_projection_reads_exact_saved_identity_without_admitting(saved_recognition):
    manifest, model, source, name = saved_recognition
    before = model.read_bytes(), source.read_bytes()
    plan = ui.inspect_project_recognition_source(manifest)
    assert plan["class_names"] == [name]
    assert plan["bindings"][0]["binding_status"] == "ready"
    assert plan["bindings"][0]["admission_state"] == "none"
    assert not plan["input_authority"] and not plan["runner_authority"]
    assert before == (model.read_bytes(), source.read_bytes())
    submit_vision_model_admissions(source, human_confirmed=True)
    assert ui.inspect_project_recognition_source(manifest)["bindings"][0]["admission_state"] == "admitted"


@pytest.mark.parametrize("damage", ["artifact", "disabled", "unapproved", "source_missing"])
def test_project_recognition_does_not_guess_or_promote_invalid_assets(saved_recognition, damage):
    manifest, model, source, _ = saved_recognition
    if damage == "source_missing":
        source.unlink()
    elif damage == "artifact":
        (model.parent / "models/best.pt").write_bytes(b"changed isolated artifact")
    else:
        path = source if damage == "disabled" else model
        project = load_blueprint_v2(path)
        for resource in project.resources:
            if damage == "disabled" and resource.resource_type == "observer_profile":
                resource.value["observers"][0]["enabled"] = False
            if damage == "unapproved" and resource.resource_type == "model_resource":
                resource.value["approval_status"] = "rejected"
        save_blueprint_v2(project, path)
    with pytest.raises(ValueError):
        ui.inspect_project_recognition_source(manifest)


def test_canonical_wgc_observer_scenestate_canvas_pairing_and_cleanup(saved_recognition, monkeypatch, tmp_path):
    """Only the SDK/model transport boundaries are doubled; no injected SceneState."""
    from automation_studio import approved_model_runtime_product as models
    from automation_studio.authoritative_visual_live_client import LiveCanvasFrame
    from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
    from PySide6.QtWidgets import QApplication
    manifest, model, source, name = saved_recognition
    submit_vision_model_admissions(source, human_confirmed=True)
    monkeypatch.setattr(models, "PersistentUltralyticsYOLOSession", _FakePersistentSession)
    _FakePersistentSession.instances.clear()
    target = _window(501 if name == "marker" else 602, title=name,
        class_name="Editor" if name == "marker" else "DrawingApp",
        executable=r"C:\Synthetic\Editor.exe" if name == "marker" else r"C:\Synthetic\Drawing.exe")
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    sdk = _FakeWindowsCaptureModule(bytes((21, 37, 53)) * 320 * 180, 320, 180)
    coordinator = AuthoritativeVisualHandoffCoordinator()
    coordinator.subscribe_frame_data_plane("g01-isolated")
    env = ResidentEnvironmentContext(capture_window_service=windows, windows_capture_module=sdk,
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot,
        visual_projection_observer=coordinator.publish_resident_scene_state,
        visual_frame_publisher_factory=coordinator.frame_data_plane_publisher_for_resident_session)
    app = QApplication.instance() or QApplication([])
    canvas = AuthoritativeLiveCanvasWidget()
    try:
        env.configure(mode="ON_DEMAND", source_blueprint_path=source)
        result, detached = env.observe_fresh_with_detached_visual_frame()
        assert result.ok, result.to_dict()
        assert detached.ok
        scene = dict(result.scene_state)
        frame = detached.frame_manifest
        assert frame["backend_id"] == "wgc_window" and frame["coordinate_space"] == "window_client"
        assert str(scene["frame_id"]) == str(frame["frame_id"])
        assert scene["fresh"] and scene["entities"]
        assert frame["source_generation"] > 0 and frame["window_generation"] > 0
        assert scene["observed_at_ms"] <= scene["expires_at_ms"]
        records = scene["perception"]["resolved_evidence"]
        assert records and records[0]["confidence"] == pytest.approx(0.91)
        assert _FakePersistentSession.instances[0].request_count == 1
        assert all(s.closed for s in _FakePersistentSession.instances)
        projection = coordinator.snapshot()["latest_projection"]
        overlay = project_scene_state_overlays(visual_projection=projection, scene_state=scene,
            now_ms=scene["observed_at_ms"])
        assert overlay.ok and overlay.state == "CURRENT" and overlay.overlays
        metadata = overlay.overlays[0].to_dict()
        assert metadata["source_frame_id"] == str(frame["frame_id"])
        assert metadata["coordinate_rect"] == [2, 3, 5, 6]
        assert metadata["model_resource_ids"] == [ui.inspect_project_recognition_source(manifest)["model_resource_id"]]
        canvas.resize(640, 360)
        live = LiveCanvasFrame(True, "test", frame_id=str(frame["frame_id"]),
            width=320, height=180, stride=960, pixel_format="RGB", buffer=bytearray(detached.payload), projection=projection)
        assert canvas.set_live_frame(live)
        canvas.set_scene_overlay_snapshot({"scene_state_revision": 1, "overlay": overlay.to_dict()})
        assert canvas.scene_overlay_snapshot()["overlay_count"] == len(overlay.overlays)
        later = deepcopy(projection)
        later["publication_sequence"] += 1
        later["frame"]["frame_id"] = str(int(frame["frame_id"]) + 1)
        assert canvas.set_live_frame(replace(live, projection=later, frame_id=later["frame"]["frame_id"]))
        assert canvas.scene_overlay_snapshot()["overlay_count"] == 0
        canvas.set_scene_overlay_snapshot({"scene_state_revision": 1, "overlay": overlay.to_dict()})
        assert canvas.scene_overlay_snapshot()["overlay_count"] == 0
        # Even identical frame numbers cannot cross publication/authority epochs.
        assert canvas.set_live_frame(live)
        wrong_epoch = deepcopy(overlay.to_dict())
        wrong_epoch["authority_epoch"] += 1
        canvas.set_scene_overlay_snapshot({"scene_state_revision": 3, "overlay": wrong_epoch})
        assert canvas.scene_overlay_snapshot()["overlay_count"] == 0
        stale = project_scene_state_overlays(visual_projection=projection, scene_state=scene,
            now_ms=scene["expires_at_ms"] + 1)
        assert stale.state == "STALE" and all(b.state != "CURRENT" for b in stale.overlays)
        changed = deepcopy(projection)
        changed["frame"]["window_generation"] += 1
        rejected = project_scene_state_overlays(visual_projection=changed, scene_state=scene,
            now_ms=scene["observed_at_ms"])
        assert not rejected.ok and not rejected.overlays
        canvas.set_scene_overlay_snapshot({"scene_state_revision": 2, "overlay": rejected.to_dict()})
        assert canvas.scene_overlay_snapshot()["overlay_count"] == 0
        windows.windows.clear()
        unavailable, _ = env.observe_fresh_with_detached_visual_frame()
        assert not unavailable.ok and not unavailable.scene_state
    finally:
        env.close()
        canvas.close()
        coordinator.data_plane.close()


class _UiController:
    """No real Resident connection; config/readback recording only."""
    def __init__(self, manifest, source):
        self.koyori_project_manifest_path = manifest
        self.project_root = source.parents[3]
        self.source = ""
        self.configure_calls = []
        self.generation = 1
        self.config_revision = 1
        self.wrong_readback = False
    def window_target_status(self):
        return {"status": "BOUND_RESOLVED", "active_profile_id": "project-target",
            "binding_generation": 1, "window_generation": self.generation,
            "runtime_lease": {"lease_id": "lease-test", "runtime_hwnd": 501, "window_generation": self.generation}}
    def gameplay_io_catalog(self):
        return {"capture_providers": []}
    def inspect_saved_resource(self, *, source_blueprint_path, role=None):
        return self.inspect_gameplay_observation_blueprint(source_blueprint_path=source_blueprint_path)
    def inspect_gameplay_observation_blueprint(self, *, source_blueprint_path):
        return GameplayIOProfileService(project_root=self.project_root,
            node_registry=default_registry()).inspect_observation_blueprint(source_blueprint_path=source_blueprint_path)
    def observation_source_status(self, *, force_refresh=False):
        return dict(self.environment_snapshot())
    def configure_observation(self, **kw):
        expected_revision = kw.get("expected_configuration_revision")
        if expected_revision is not None and expected_revision != self.config_revision:
            raise RuntimeError("OBSERVATION_CONFIGURATION_REVISION_CHANGED")
        expected_lease = kw.get("expected_window_lease") or {}
        if expected_lease and expected_lease.get("window_generation") != self.generation:
            raise RuntimeError("OBSERVATION_WINDOW_LEASE_CHANGED")
        self.configure_calls.append(kw)
        self.source = kw["source_blueprint_path"]
        self.config_revision += 1
        snapshot = self.environment_snapshot()
        snapshot["source_blueprint_path"] = self.source
        return snapshot
    def apply_saved_observation(self, *, source_blueprint_path, expected_configuration_revision, expected_window_lease, observation_layer_paths=()):
        configured = self.configure_observation(
            source_blueprint_path=source_blueprint_path,
            mode="ON_DEMAND",
            observation_layer_paths=list(observation_layer_paths),
            expected_configuration_revision=expected_configuration_revision,
            expected_window_lease=expected_window_lease,
        )
        actual = self.observation_source_status(force_refresh=True)
        matched = actual.get("source_blueprint_path") == configured.get("source_blueprint_path")
        return {
            "ok": matched,
            "actual": actual,
            "capture_started": False,
            "reason": "CONFIGURATION_APPLIED_READBACK_OK" if matched else "OBSERVATION_SOURCE_READBACK_MISMATCH",
        }
    def environment_snapshot(self):
        return {"configured_mode": "ON_DEMAND", "effective_mode": "ON_DEMAND",
            "configuration_revision": self.config_revision,
            "source_blueprint_path": "wrong" if self.wrong_readback else self.source,
            "window_target": self.window_target_status(), "capture_policy": {},
            "observation_layer_paths": [], "observation_count": 0,
            "observation_thread_alive": False, "active_task": False}
    def __getattr__(self, name):
        if name.startswith(("observe", "start_practice", "run_")):
            raise AssertionError("G01 source selection must not infer or execute: " + name)
        return lambda *a, **kw: {}


@pytest.mark.parametrize("outcome", ["apply", "cancel", "target_changed", "revision_changed", "readback_mismatch"])
def test_qt_recognition_entry_confirmation_fencing_and_owner_readback(saved_recognition, monkeypatch, outcome):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox, QSpinBox, QTabWidget
    from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
    manifest, model, source, _ = saved_recognition
    app = QApplication.instance() or QApplication([])
    controller = _UiController(manifest, source)
    defaults = ui.project_gameplay_workbench_defaults(manifest)
    defaults.update(window_target_status="RESOLVED", window_target_profile_id="project-target", window_target_configured=True)
    monkeypatch.setattr(ui, "project_gameplay_workbench_defaults", lambda p: defaults)
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    warnings = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **kw: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: warnings.append(str(a[-1])))
    def confirm(*a, **kw):
        if outcome == "target_changed": controller.generation += 1
        if outcome == "revision_changed": controller.config_revision += 1
        if outcome == "readback_mismatch": controller.wrong_readback = True
        return QMessageBox.StandardButton.No if outcome == "cancel" else QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", confirm)
    observed_dialogs = []
    def fake_exec(resources_dialog):
        observed_dialogs.append({
            "initial_tab": resources_dialog.tabs.currentIndex(),
            "dialog": resources_dialog,
        })
        resources_dialog.findChild(QPushButton, "SelectProjectResource").click()
        assert resources_dialog.tabs.currentIndex() == 2
        assert Path(resources_dialog.path.text()) == source.resolve()
        resources_dialog.findChild(QPushButton, "ApplySavedObservation").click()
        observed_dialogs[-1]["runtime_status"] = resources_dialog.runtime_status.toPlainText()
        resources_dialog.accept()
        return 1
    monkeypatch.setattr(RuntimeResourcesDialog, "exec", fake_exec)
    before = model.read_bytes()
    dialog = ui.open_gameplay_trial_workbench(None, controller)
    try:
        for timer in dialog.findChildren(QTimer): timer.stop()
        button = dialog.findChild(QPushButton, "gameplayRecognitionSource")
        assert button and button.isEnabled()
        button.click()
        assert len(observed_dialogs) == 1
        assert observed_dialogs[0]["initial_tab"] == 1
        if outcome in ("cancel", "target_changed", "revision_changed"):
            assert controller.configure_calls == [], warnings
        else:
            assert len(controller.configure_calls) == 1
            assert controller.configure_calls[0]["mode"] == "ON_DEMAND"
            assert controller.configure_calls[0]["source_blueprint_path"] == str(source.resolve())
        if outcome in ("target_changed", "revision_changed", "readback_mismatch"):
            assert warnings
        else:
            assert not warnings
        if outcome == "apply":
            assert str(source.resolve()) in observed_dialogs[0]["runtime_status"]
        assert dialog.findChild(QSpinBox, "gameplayRecognitionInterval").value() == 1000
        dialog.findChild(QPushButton, "gameplayRecognitionEvidence").click()
        assert any(t.tabText(t.currentIndex()) == "状态" for t in dialog.findChildren(QTabWidget))
        assert model.read_bytes() == before
    finally:
        dialog.close()
        dialog.deleteLater()
