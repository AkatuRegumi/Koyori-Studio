from hashlib import sha256
import json
from pathlib import Path
from threading import Event, get_ident

from PIL import Image
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSpinBox, QDialog, QDoubleSpinBox, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget

from automation_studio import approved_model_runtime_product
from automation_studio import weighted_action_pool
from automation_studio.approved_model_runtime_product import MODEL_RUNTIME_ADMISSION_REQUIRED
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.l2_replay_variant_comparison import compare_replay_variants
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA
from automation_studio.nodes.task_flow import TIMED_DIRECTIONAL_BEHAVIOR
from automation_studio.replay_capture_provider import ReplayCaptureProvider, verify_blueprint_replay
from automation_studio.resident_local_control import CONTROL_DEVICE_HEALTH_ADMISSION, ResidentLocalControlClient
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.strategy_decision_projection import bounded_parameter_variants
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.ui_qt.styles import apply_modern_theme
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor, ResourceFrameCalibrationDialog
from tests.test_b2_computer_use_workbench_ui import wait_until
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_l2_replay_verification_and_l1_checks import _encode_mp4, _paint_frames, _save_blueprint
from tests.test_scene_entity_resources import build_project, card, resource as scene_resource
from tests.test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
from tests.test_weighted_action_pool import action, add_pool, add_selector, link, product_project, resource, run, save


def _recorded_case(tmp_path, *, present):
    path = _save_blueprint(tmp_path)
    frames = _paint_frames(tmp_path, "frames", present=present)
    project = load_blueprint_v2(path)
    skip = {"ocr", "ocr_region"}
    project.nodes = [node for node in project.nodes if node.id not in skip]
    project.edges = [edge for edge in project.edges if not {edge.src_node, edge.dst_node} & skip]
    project.edges.append(link("route", "route_ready", "probe"))
    miss = project.node_map()["miss"]
    miss.spec, miss.params = "core.fail", {"reason": "recorded target missing"}
    save_blueprint_v2(project, path)
    return path, frames


def test_existing_g3_candidates_and_scalar_changes_use_the_same_recording(tmp_path):
    path, frames = _recorded_case(tmp_path, present=True)
    # Keep the actual target but perturb its pixels so .96 and 1.0 take different exits.
    for frame in frames.glob("*.png"):
        with Image.open(frame) as loaded:
            image = loaded.copy()
        image.putpixel((54, 207), (255, 255, 255))
        image.save(frame)
    project = load_blueprint_v2(path)
    control = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json")
    next(item for item in control.resources if item.resource_type == "supervised_desktop_io_policy").value[
        "allowed_actions"
    ].append("key_press")
    for resource_type in ("game_control_profile", "supervised_desktop_io_policy", "output_transport"):
        project.resources.append(next(item for item in control.resources if item.resource_type == resource_type))
        ref = next(node for node in control.nodes if node.spec == "resource." + resource_type)
        project.nodes.append(ref)
        project.edges.append(link(ref.id, resource_type, "move", "resource"))
        if resource_type != "game_control_profile":
            project.edges.append(link(ref.id, resource_type, "tap", "resource"))
    project.nodes.extend([
        BlueprintV2Node("timed", "task.module_reference", params={
            "behavior": TIMED_DIRECTIONAL_BEHAVIOR, "module_id": "movement", "hold_ms": 150}),
        BlueprintV2Node("move", "controller.continuous_move_to_task", params={
            "movement_plane": "xy", "require_entity_evidence": True, "hold_mode": "continuous_differential"}),
    ])
    pool_ref = add_pool(project, resource("skills", action("x", "x"), action("z", "z")))
    project.node_map()["tap"].spec, project.node_map()["tap"].params = "input.weighted_action_pool", {}
    project.edges.append(link(pool_ref, "weighted_action_pool", "tap", "resource"))
    save_blueprint_v2(project, path)
    initial = sha256(path.read_bytes()).hexdigest()
    variants, _ = bounded_parameter_variants({
        "max_variants": 3, "min_trials": 2, "domains": {
            "controller_params.hold_ms": {"choices": [250]},
            "movement_params.stop_radius_x": {"choices": [36.0]},
            "action_pool_params.weight_overrides.z": {"choices": [0]},
        },
    }, {"controller_params": {"hold_ms": 150, "direction": "左上"}, "movement_params": {"stop_radius_x": 15.0},
        "action_pool_params": {"weight_overrides": {"z": 1}}}, {
        "strategy_id": "as_authored", "strategy_set_revision": "1", "partition_keys": ["scene_id", "role_slot"],
    })
    variants.update(strict={"node_params": {"probe": {"threshold": 1.0}, "move": {"unstick_max_attempts": 1}}},
                    invalid={"node_params": {"probe": {"threshold": 2.0}}},
                    unauthorized={"controller_params": {"direction": "down"}})
    output = tmp_path / "comparison"
    report = compare_replay_variants(path, frames, variants, output=output, start=1, stop=9, stride=2)
    assert sha256(path.read_bytes()).hexdigest() == initial
    assert report["qualification"] == "REPLAY_L2_OFFLINE_VARIANT_COMPARISON"
    assert not any(report[key] for key in ("strategy_memory_mutated", "real_input", "second_runner"))
    rows = {row["id"]: row for row in report["variants"]}
    assert rows["invalid"]["status"] == rows["unauthorized"]["status"] == "compile_failed", rows
    assert rows["invalid"]["error"] and rows["unauthorized"]["error"]
    assert "REPLAY_VARIANT_CONTROLLER_DIRECTION_CHANGED" in rows["unauthorized"]["error"]
    assert all(row["compile_ok"] and row["repeat_equal"] and row["repeat_digest"]
               for name, row in rows.items() if name not in {"invalid", "unauthorized"}), rows
    assert rows["baseline"]["ok"] and not rows["strict"]["ok"], rows
    assert rows["strict"]["delta_from_baseline"]["recognition_hits"] == -1
    assert report["ranking"][-1] == "strict"
    for name, override in variants.items():
        if name.startswith("as_authored:g3:"):
            replay_path = output / rows[name]["report_file"]
            run = json.loads(replay_path.read_text(encoding="utf-8"))
            saved = load_blueprint_v2(replay_path.with_name(path.name))
            assert run["cleanup_complete"] and not run["real_input"] and not run["second_runner"]
            if "controller_params" in override:
                assert saved.node_map()["timed"].params["hold_ms"] == 250
            if "movement_params" in override:
                assert saved.node_map()["move"].params["stop_radius_x"] == 36.0
            if "action_pool_params" in override:
                assert run["dry_run_actions"][0]["key"] == "x"


def test_workbench_runs_dataset_replay_and_registers_only_confirmed_miss(shell, tmp_path, monkeypatch):
    path, frames = _recorded_case(tmp_path, present=False)
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="replay_review", display_name="Replay review", classes=["target"])
    store.import_image_folder(frames)
    original = store.path.read_bytes()
    action = shell.findChild(QAction, "open_l2_replay")
    action.trigger()
    dialog = shell._l2_replay_dialog
    dialog.start_button.click()
    assert dialog.worker is None and "保存" in dialog.status.text()
    document = shell.load_project(path)
    shell.save_project()
    action.trigger()
    assert Path(dialog.blueprint.text()) == path and dialog.isVisible(), (shell.project_path, shell.dirty, document.dirty)
    dialog.frames.setText(str(store.root))
    document.dirty = True
    dialog.start_button.click()
    assert dialog.worker is None and "未保存" in dialog.status.text()
    document.dirty = False
    variants = tmp_path / "config.json"
    variants.write_text('[{"id":"strict","node_params":{"probe":{"threshold":1.0}}}]', encoding="utf-8")
    dialog.variants.setText(str(variants))
    dialog.start_button.click()
    assert dialog.worker is not None and dialog.cancel_button.isEnabled()
    wait_until(lambda: dialog.worker is None)
    assert dialog.variant_table.topLevelItemCount() == 2 and dialog.report["repeat_equal"], dialog.status.text()
    assert dialog.locate_button.isEnabled() and not dialog.report["ok"]
    dialog.locate_button.click()
    assert shell.selected_node_id == dialog.report["first_fault_node"] and not document.dirty
    action.trigger()
    missed = next(item for item in dialog.recognition.findItems("未命中", Qt.MatchFlag.MatchExactly, 2)
                  if item.text(1) == "probe")
    dialog.recognition.setCurrentItem(missed)
    assert dialog.hard_sample_button.isEnabled()
    thumbnail = dialog.frame_preview.pixmap()
    assert not thumbnail.isNull()
    assert thumbnail.width() <= dialog.frame_preview.width() and thumbnail.height() <= dialog.frame_preview.height()
    assert abs(thumbnail.width() * 260 - thumbnail.height() * 460) <= 460
    frame, _, _ = missed.data(0, Qt.ItemDataRole.UserRole)
    frame_hash = sha256(store.read_frame_bytes(frame["frame_id"], expected_project_hash=frame["project_hash"])).hexdigest()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
    dialog.hard_sample_button.click()
    assert store.path.read_bytes() == original
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    dialog.hard_sample_button.click()
    committed = store.load(verify_frame_files=False)
    sample, = committed.hard_samples
    assert sample.review_status == "pending" and sample.frame_id == frame["frame_id"]
    assert "probe" in sample.failure_reason
    assert sha256(store.read_frame_bytes(sample.frame_id, expected_project_hash=committed.project_hash)).hexdigest() == frame_hash
    assert not document.dirty
    dialog.close()
    assert dialog.frame_preview.pixmap().isNull()


def test_mp4_replay_seeks_selected_slice_frame_and_opens_resizable_preview(shell, app, tmp_path):
    path, frames = _recorded_case(tmp_path, present=True)
    # Each frame identifies itself visually, away from the recognition area.
    for index, frame in enumerate(sorted(frames.glob("*.png"))):
        with Image.open(frame) as source:
            image = source.copy()
        image.paste((20 + 20 * index, 20, 20), (200, 172, 260, 202))
        image.save(frame)
    mp4 = tmp_path / "recording.mp4"
    _encode_mp4(frames, mp4)
    shell.load_project(path)
    shell.save_project()
    shell.open_l2_replay_dialog()
    dialog = shell._l2_replay_dialog
    dialog.frames.setText(str(mp4))
    dialog.start_index.setValue(1)
    dialog.stride.setValue(2)
    dialog.start_button.click()
    wait_until(lambda: dialog.worker is None)
    assert dialog.report["ok"] and dialog.report["repeat_equal"]
    probe = next(item for item in dialog.recognition.findItems("probe", Qt.MatchFlag.MatchExactly, 1))
    locator, row = probe.data(0, Qt.ItemDataRole.UserRole + 1)
    assert locator["source_index"] == 5 and locator["video_pts"] > 0
    assert dialog.frame_preview.frame.isNull()
    tab = dialog.findChild(QTabWidget)
    tab.setCurrentWidget(dialog.frame_splitter)
    dialog.recognition.setCurrentItem(probe)
    pixels = dialog.frame_preview.frame.toImage()
    assert pixels.pixelColor(220, 180).red() == 120
    assert row["matched"] and row["box"]
    assert pixels.pixelColor(54, 207).blue() > 200
    original = dialog.frame_splitter.sizes()
    dialog.frame_splitter.setSizes([original[0] + 90, original[1] - 90])
    app.processEvents()
    assert dialog.frame_splitter.sizes()[1] < original[1]
    QTest.mouseDClick(dialog.frame_preview, Qt.MouseButton.LeftButton)
    enlarged = dialog.findChild(QDialog, "l2FramePreviewDialog")
    assert enlarged is not None and enlarged.isVisible()
    view = enlarged.layout().itemAt(0).widget()
    original_width = view.pixmap().width()
    enlarged.resize(650, 410)
    app.processEvents()
    assert view.pixmap().width() < original_width
    enlarged.close()
    dialog.close()


def test_dark_theme_renders_l2_and_minimap_spinboxes_with_contrast(shell, app):
    previous_palette, previous_style = app.palette(), app.styleSheet()
    form = GuidedResourceEditor("minimap_grid_profile", "grid", default_formal_resource_value("minimap_grid_profile"))
    calibration = ResourceFrameCalibrationDialog(form)
    shell.open_l2_replay_dialog()
    replay = shell._l2_replay_dialog
    try:
        apply_modern_theme(app)
        calibration.show()
        app.processEvents()
        controls = [replay.start_index, replay.stop_index, replay.stride, replay.max_steps,
                    *calibration.findChildren(QAbstractSpinBox)]
        assert any(isinstance(control, QDoubleSpinBox) for control in controls)
        for control in controls:
            rendered = control.grab().toImage()
            assert rendered.pixelColor(5, rendered.height() // 2).lightness() < 60
            assert control.palette().color(QPalette.ColorRole.Text).lightness() > 180
    finally:
        calibration.close()
        form.close()
        replay.close()
        app.setPalette(previous_palette)
        app.setStyleSheet(previous_style)


def test_weighted_pool_replay_uses_fresh_seed_without_changing_ordinary_choice(tmp_path, monkeypatch):
    project = product_project()
    pool = add_pool(project, resource("combat", action("first", "q"), action("second", "w"), action("third", "e")))
    for index in range(1, 9):
        node = f"pick_{index}"
        add_selector(project, node, pool)
        project.edges.append(link("start" if index == 1 else f"pick_{index - 1}", "success", node))
    path = save(project, tmp_path)
    frames = tmp_path / "frames"
    frames.mkdir()
    Image.new("RGB", (64, 64)).save(frames / "0.png")
    calls = []

    def ordinary_choices(available, *, weights):
        calls.append(weights)
        return [available[0]]

    monkeypatch.setattr(weighted_action_pool, "choices", ordinary_choices)
    report = verify_blueprint_replay(path, frames)
    assert report["ok"] and report["repeat_equal"] and report["cleanup_complete"], report
    assert not report["real_input"] and not calls
    keys = [row["key"] for row in report["dry_run_actions"]]
    assert len(keys) == 8 and len(set(keys)) == 3
    assert run(path, tmp_path).receipt.ok and len(calls) == 8


def _recorded_yolo_case(tmp_path):
    path = _save_blueprint(tmp_path)
    capture = load_blueprint_v2(path)
    artifact = tmp_path / "models" / "detector.pt"
    artifact.parent.mkdir()
    artifact.write_bytes(b"admitted adapter fixture")
    model = scene_resource("approved", "model_resource", schema=MODEL_RESOURCE_SCHEMA,
                           model_resource_id="approved", model_role="detector", approval_status="approved",
                           approval_source="manual", resource_revision="1", compatible_observer_types=["yolo_detect"],
                           artifact_descriptor={"kind": "yolo_local_artifact_v0_1", "class_map": {"0": 0, "1": 1},
                                                "path": "models/detector.pt", "sha256": sha256(artifact.read_bytes()).hexdigest()})
    detector = scene_resource("detector", "yolo_model", model_resource_id="approved", labels=["other", "monster"])
    enemy = card("monster", "enemy", "yolo", yolo_model=detector.id, label="monster", confidence=.63)
    profile = default_formal_resource_value("observer_profile")
    profile["profile_id"] = "replay_observers"
    project = build_project([enemy], [model, detector, scene_resource("profile", "observer_profile", **profile)])
    project.nodes.extend([capture.node_map()["capture"], capture.node_map()["transport"],
                          BlueprintV2Node("profile_ref", "resource.observer_profile", params={"resource_id": "profile"}),
                          BlueprintV2Node("pause", "core.wait", params={"seconds": 0.0}),
                          BlueprintV2Node("scan_again", "orchestrator.scene_state_source")])
    project.resources.extend(r for r in capture.resources if r.id in {"source", "capture_io"})
    project.edges = [edge for edge in project.edges if edge.id != "observe_done"]
    for src, port in (("capture", "capture_source"), ("transport", "capture_transport"), ("profile_ref", "observer_profile")):
        project.edges.append(BlueprintV2Edge(port, "resource", src, port, "observe", port))
    for src, dst in (("observe", "pause"), ("pause", "scan_again"), ("scan_again", "done")):
        project.edges.append(link(src, "success", dst))
    save_blueprint_v2(project, path)
    frames = tmp_path / "recorded"
    frames.mkdir()
    Image.new("RGB", (80, 40), (220, 12, 10)).save(frames / "frame2.png")
    Image.new("RGB", (80, 40), (10, 12, 180)).save(frames / "frame10.jpg")
    return path, frames, artifact


def test_workbench_yolo_replay_reviews_saved_rm1_identities_and_previews_hit_and_miss(
    shell, tmp_path, monkeypatch, healthy_device_admission,
):
    path, frames, artifact = _recorded_yolo_case(tmp_path)
    shell.load_project(path)
    shell.save_project()
    initial_blueprint = path.read_bytes()

    # Bind the isolated Workbench's Resident path to the existing test health owner.
    request = ResidentLocalControlClient.request
    resident = default_resident_state_dir().resolve()

    def health_request(client, operation, payload=None):
        if operation == CONTROL_DEVICE_HEALTH_ADMISSION and client.state_dir == resident:
            return {"ok": True, "result": healthy_device_admission.new_work_admission(**payload)}
        return request(client, operation, payload)

    monkeypatch.setattr(ResidentLocalControlClient, "request", health_request)

    class PixelYOLO(_FakePersistentSession):
        instances = []

        def detect_rgb(self, payload, **_kwargs):
            self.request_count += 1
            detections = [{"label": "monster", "class_id": 1, "confidence": .91,
                           "box": {"x": 12, "y": 8, "width": 10, "height": 14}}] if payload[0] > 200 else []
            return YOLOBackendResult(ok=True, detections=detections, backend_id="ultralytics",
                                     model_id=str(self.model_path))

    monkeypatch.setattr(approved_model_runtime_product, "PersistentUltralyticsYOLOSession", PixelYOLO)
    blocked = verify_blueprint_replay(path, frames)
    assert not blocked["ok"] and blocked["repeat_equal"], blocked
    assert blocked["error_code"] == MODEL_RUNTIME_ADMISSION_REQUIRED
    assert not PixelYOLO.instances and not blocked["dry_run_actions"] and not blocked["frames_delivered"]

    shell.open_l2_replay_dialog()
    dialog = shell._l2_replay_dialog
    reviewed = []

    def review(modal):
        assert modal.objectName() == "workbenchRuntimeModelAdmission"
        summary = modal.findChild(QPlainTextEdit).toPlainText()
        reviewed.append(summary)
        button = modal.findChild(QPushButton, "workbenchAdmitModel")
        assert button.isEnabled()
        button.click()
        assert "已放行" in modal.findChild(QPlainTextEdit).toPlainText()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", review)
    dialog.frames.setText(str(frames))
    variants = tmp_path / "variants.json"
    variants.write_text('[{"id":"slow","node_params":{"pause":{"seconds":0.02}}}]', encoding="utf-8")
    dialog.variants.setText(str(variants))
    dialog.start_button.click()
    wait_until(lambda: dialog.worker is None)
    assert "variants" in dialog.comparison, dialog.status.text()
    baseline, candidate = dialog.comparison["variants"]
    assert baseline["error_code"] == candidate["error_code"] == MODEL_RUNTIME_ADMISSION_REQUIRED, dialog.comparison
    assert dialog.rm1_button.isVisible() and "尚未通过运行准入" in dialog.status.text()
    assert not PixelYOLO.instances
    original_output = dialog.output
    copy = Path(candidate["blueprint"])
    assert copy.parent.joinpath("models", "detector.pt").read_bytes() == artifact.read_bytes()
    dialog.rm1_button.click()
    assert len(reviewed) == 1 and str(path) in reviewed[0]
    dialog.start_button.click()
    wait_until(lambda: dialog.worker is None)
    baseline, candidate = dialog.comparison["variants"]
    assert baseline["ok"] and baseline["repeat_equal"], baseline
    assert not candidate["ok"] and candidate["error_code"] == MODEL_RUNTIME_ADMISSION_REQUIRED
    assert candidate["status"] == "rm1_required"
    assert len(PixelYOLO.instances) == 2 and all(session.closed for session in PixelYOLO.instances)
    dialog.variant_table.setCurrentItem(dialog.variant_table.topLevelItem(1))
    dialog.rm1_button.click()
    assert len(reviewed) == 2 and str(copy) in reviewed[1] and shell.project_path == path
    dialog.start_button.click()
    wait_until(lambda: dialog.worker is None)
    assert original_output == dialog.output and not dialog.rm1_button.isVisible()
    for row in dialog.comparison["variants"]:
        assert row["ok"] and row["repeat_equal"] and row["recognition_hits"] == 1, row
        result = json.loads((original_output / row["report_file"]).read_text(encoding="utf-8"))
        assert not result["real_input"] and not result["second_runner"] and not result["dry_run_actions"]
        assert result["cleanup_complete"] and result["replay_ports_closed"] and result["window_leases_remaining"] == 0
        assert [cycle["monster"]["matched"] for cycle in result["scene_observations"]] == [True, False]
        assert result["scene_observations"][0]["monster"]["instances"][0]["box"] == {
            "x": 12, "y": 8, "width": 10, "height": 14,
        }
        assert [item.get("file_name") for item in result["scene_recorded_frames"]] == ["frame2.png", "frame10.jpg"], (
            result["scene_recorded_frames"]
        )
    assert len(PixelYOLO.instances) == 6 and all(session.closed and session.request_count == 2
                                                 for session in PixelYOLO.instances)
    assert path.read_bytes() == initial_blueprint
    for label, channel in (("命中", "red"), ("未命中", "blue")):
        match = next(item for item in dialog.recognition.findItems(label, Qt.MatchFlag.MatchExactly, 2)
                     if item.text(1) == "monster")
        dialog.recognition.setCurrentItem(match)
        pixmap = dialog.frame_preview.pixmap()
        assert not pixmap.isNull() and pixmap.width() == 2 * pixmap.height()
        pixel = pixmap.toImage().pixelColor(80, 40)
        assert getattr(pixel, channel)() > 150
        assert dialog.hard_sample_button.isEnabled() == (label == "未命中")
    dialog.close()
    assert dialog.frame_preview.pixmap().isNull()


@pytest.mark.parametrize("close", [False, True])
def test_workbench_cancels_and_drains_replay_thread(shell, tmp_path, monkeypatch, close):
    path, frames = _recorded_case(tmp_path, present=True)
    shell.load_project(path)
    shell.save_project()
    shell.open_l2_replay_dialog()
    dialog = shell._l2_replay_dialog
    dialog.frames.setText(str(frames))
    assert dialog.blueprint.text(), (shell.project_path, shell.dirty)
    captured = Event()
    exited = Event()
    gui_thread = get_ident()
    capture_frame = ReplayCaptureProvider.capture_frame

    def capture(source, **kwargs):
        assert get_ident() != gui_thread
        captured.set()
        while not source.cancellation.is_set() and not exited.wait(.01):
            pass
        return capture_frame(source, **kwargs)

    monkeypatch.setattr(ReplayCaptureProvider, "capture_frame", capture)
    dialog.start_button.click()
    try:
        wait_until(captured.is_set)
        if close:
            dialog.close()
        else:
            dialog.cancel_button.click()
        wait_until(lambda: dialog.worker is None)
        assert dialog.report["cancelled"] and dialog.report["cleanup_complete"]
        assert dialog.isVisible() != close
    finally:
        exited.set()
        dialog.close()
