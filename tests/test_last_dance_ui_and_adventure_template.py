from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

from PIL import Image, ImageDraw
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QMessageBox, QPushButton
import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Resource, load_blueprint_v2, make_blank_project, save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.controller_product import ContinuousMoveToControllerExecutor
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.nodes.builtin import default_registry
from automation_studio.replay_capture_provider import verify_blueprint_replay
from automation_studio.unified_perception import ObserverRuntimeRegistry
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, SplitConfig
from automation_studio.training_models_product_surface import open_training_models_control_center
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor, ResourceFrameCalibrationDialog
from tests.test_blueprint_debug_navigation import app, isolated, shell  # noqa: F401
from tests.test_ki03_recording_group_split import _image_partitions, _recording


def test_guided_minimap_waypoint_preview_apply_undo_redo_and_reopen(app, shell, tmp_path):
    value = default_formal_resource_value("minimap_grid_profile")
    value.pop("waypoint_markers", None)
    value.pop("visit_waypoint_markers_first", None)
    value.update(rows=1, cols=3)
    value["player_markers"][0]["color"] = "#17CDE7"
    value["target_markers"][0]["color"] = "#EF4322"
    value["roi"].update(x=0, y=0, width=1, height=1)
    project = make_blank_project()
    project.resources = [BlueprintV2Resource("grid", "minimap_grid_profile", "Grid", value)]
    path = tmp_path / "grid.blueprint_v2.json"
    save_blueprint_v2(project, path)
    shell.load_project(path)

    frame = QImage(120, 40, QImage.Format_RGB888)
    painter = QPainter(frame)
    for column, color in enumerate(("#17CDE7", "#D1E45D", "#EF4322")):
        painter.fillRect(column * 40, 0, 40, 40, QColor(color))
    painter.end()
    form = GuidedResourceEditor("minimap_grid_profile", "grid", value, project_path=path)
    legacy, issues = form.candidate_value()
    assert not issues
    assert "waypoint_markers" not in legacy and "visit_waypoint_markers_first" not in legacy
    dialog = ResourceFrameCalibrationDialog(form)
    dialog.show()
    app.processEvents()
    dialog.set_frame(frame)
    dialog.mode.setCurrentIndex(dialog.mode.findData("waypoint_markers"))
    QTest.mouseClick(dialog.canvas.viewport(), Qt.LeftButton,
                     pos=dialog.canvas.mapFromScene(QPointF(60.5, 20.5)))
    dialog.visit_waypoints_first.click()
    updated, issues = form.candidate_value()
    assert not issues and updated["visit_waypoint_markers_first"] is True
    assert updated["waypoint_markers"][0]["color"] == "#D1E45D"
    assert "途经格 1" in dialog.status.text()
    assert "路线阶段 waypoint" in dialog.status.text()
    assert "下一方向 right" in dialog.status.text()
    assert [box.x() for box, color, inner in dialog.canvas.boxes if color == "#f4b740" and not inner] == [40.0]

    shell._apply_resource_update("grid", {"value": updated})
    assert shell._find_resource("grid").value == updated
    shell.undo()
    assert shell._find_resource("grid").value == value
    shell.redo()
    assert shell._find_resource("grid").value == updated
    shell.save_project()
    reopened = GuidedResourceEditor("minimap_grid_profile", "grid", load_blueprint_v2(path).resources[0].value)
    reloaded_dialog = ResourceFrameCalibrationDialog(reopened)
    reloaded_dialog.set_frame(frame)
    assert reopened.candidate_value() == (updated, [])
    assert reloaded_dialog.visit_waypoints_first.isChecked()
    assert reloaded_dialog.status.text() == dialog.status.text()
    assert reloaded_dialog.canvas.boxes == dialog.canvas.boxes
    reloaded_dialog.close()
    reopened.close()
    dialog.close()
    form.close()


@pytest.mark.parametrize("include_validation,custom_path", [(True, False), (True, True), (False, True)])
def test_training_split_requires_apply_and_snapshot_respects_groups(app, tmp_path, monkeypatch, include_validation, custom_path):
    store = AnnotationProjectStore(tmp_path / "dataset")
    config = SplitConfig(train=.5, val=.5, test=0.0)
    project = store.create(project_id="groups", display_name="Groups", classes=["object"])
    store.set_split(config, expected_revision=project.revision, expected_project_hash=project.project_hash)
    expected = {}
    for index, split in enumerate(("train", "val") if include_validation else ("train",)):
        sequence = next(f"sequence.{i}" for i in range(50) if config.split_for(f"recording:sequence.{i}") == split)
        frames = _recording(store, tmp_path / sequence, sequence,
                            [(20 + index * 30, 10, 10), (21 + index * 30, 10, 10)])
        for frame in frames:
            store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(2, 2, 10, 10),
                                 review_status="confirmed")
            expected[frame.frame_id] = split

    original = store.path.read_bytes()
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _dialog, _title, error: errors.append(error))
    window = open_training_models_control_center(None, SimpleNamespace(project_root=tmp_path))
    try:
        window.findChild(QLineEdit, "trainingDatasetPath").setText(str(store.root))
        modes = window.findChild(QComboBox, "trainingDatasetSplitMode")
        apply = window.findChild(QPushButton, "trainingApplyDatasetSplit")
        assert modes.currentData() == "frame" and not apply.isEnabled()
        assert store.path.read_bytes() == original
        modes.setCurrentIndex(modes.findData("recording"))
        freeze = window.findChild(QPushButton, "trainingFreezeSnapshot")
        assert not freeze.isEnabled()
        assert apply.isEnabled() and store.path.read_bytes() == original
        apply.click()
        assert store.load().split.group_by == modes.currentData() == "recording"
        assert not apply.isEnabled()
        assert "按录像段分组" in window.findChild(QLabel, "trainingDatasetSplitStatus").text()

        path = window.findChild(QLineEdit, "trainingSnapshotPath")
        options = window.findChild(QCheckBox, "trainingSnapshotOptions")
        start = window.findChild(QPushButton, "trainingStart")
        assert not options.isChecked() and not start.isEnabled()
        if custom_path:
            options.click()
            path.setText(str(tmp_path / "snapshot"))
        snapshot = Path(path.text())
        assert snapshot.is_relative_to(tmp_path) and not snapshot.exists()
        assert freeze.isEnabled()
        freeze.click()
        status = window.findChild(QLabel, "trainingSnapshotStatus").text()
        if include_validation:
            assert not errors
            assert _image_partitions(snapshot) == expected
            assert "已冻结" in status and start.isEnabled() and not freeze.isEnabled()
            if not options.isChecked():
                options.click()
            path.setText(str(tmp_path / "not-frozen"))
            assert not start.isEnabled() and not Path(path.text()).exists()
            path.setText(str(snapshot))
            assert not start.isEnabled()
            window.findChild(QPushButton, "trainingInspectSnapshot").click()
            assert start.isEnabled() and not errors
        else:
            assert "VALIDATION_SPLIT_UNAVAILABLE" in status and any(
                "VALIDATION_SPLIT_UNAVAILABLE" in error for error in errors
            )
            assert not snapshot.exists()
        assert store.load().split.group_by == modes.currentData() == "recording"
    finally:
        window.close()


def test_training_split_surfaces_conflicting_recording_without_committing(app, tmp_path):
    store = AnnotationProjectStore(tmp_path / "dataset")
    store.create(project_id="conflict", display_name="Conflict", classes=["object"])
    frame, = _recording(store, tmp_path / "frames", "sequence.a", [(110, 20, 30)],
                        reviewed={"sequence_id": "sequence.b", "video_sha256": "sha256:" + "a" * 64})
    original = store.path.read_bytes()
    window = open_training_models_control_center(None, SimpleNamespace(project_root=tmp_path))
    try:
        window.findChild(QLineEdit, "trainingDatasetPath").setText(str(store.root))
        modes = window.findChild(QComboBox, "trainingDatasetSplitMode")
        modes.setCurrentIndex(modes.findData("recording"))
        window.findChild(QPushButton, "trainingApplyDatasetSplit").click()
        status = window.findChild(QLabel, "trainingDatasetSplitStatus").text()
        assert "DATASET_RECORDING_SPLIT_CONFLICT" in status and frame.frame_id in status
        assert modes.currentData() == "frame"
        assert store.path.read_bytes() == original
    finally:
        window.close()


def _record_adventure(directory):
    rooms = [(1, 0), (0, 0), (0, 1)]
    blocked = (0, (190, 160), (190, 90), ())
    waypoint = (1, (120, 155), (220, 155), ())
    two_loot = (2, (100, 155), None, (145, 240))
    poses = [
        *[blocked] * 10, (0, (190, 159), (190, 90), ()), (0, (193, 98), (190, 90), ()),
        *[waypoint] * 4, (1, (210, 155), (220, 155), ()),
        *[two_loot] * 4, (2, (135, 155), None, (145, 240)),
        *[(2, (135, 155), None, (240,))] * 2, (2, (230, 155), None, (240,)),
        *[(2, (230, 155), None, ())] * 5,
    ]
    directory.mkdir()
    for index, (current, player, door, loot) in enumerate(poses):
        frame = Image.new("RGB", (400, 300), (8, 10, 18))
        draw = ImageDraw.Draw(frame)
        for room, ((row, col), color) in enumerate(zip(rooms, ("#466996", "#D1E45D", "#EB3737"))):
            x, y = col * 50, row * 37
            draw.rectangle((x, y, x + 49, y + 36), fill="#00E5FF" if room == current else color)
            if room == current == 2:
                draw.rectangle((x + 34, y, x + 49, y + 36), fill=color)
        entities = [(player, "#EB28D2")]
        entities.extend(((x, 155), "#F6D737") for x in loot)
        if door:
            entities.append((door, "#2AC29D"))
        for (x, y), color in entities:
            draw.rectangle((x - 6, y - 6, x + 6, y + 6), fill=color)
        frame.save(directory / f"{index:03}.png")


def test_adventure_template_l1_and_repeatable_l2_waypoint_unstick_and_pickups(tmp_path, monkeypatch):
    blueprint = Path(__file__).resolve().parents[1] / "examples" / "adventure_waypoints_pickup_unstick.blueprint_v2.json"
    project = load_blueprint_v2(blueprint)
    validation = validate_blueprint_v2(project, default_registry(), source_path=blueprint)
    assert not validation.errors and not validation.warnings
    compile_saved_blueprint_product(blueprint)
    assert not guard_blueprint_file(blueprint).issues

    recording = tmp_path / "frames"
    _record_adventure(recording)

    from automation_studio import replay_capture_provider as replay

    original_run = replay.run_blueprint_replay
    observe = ObserverRuntimeRegistry.observe
    delays = iter((0, 0.025))

    def run_with_detector_delay(*args, **kwargs):
        delay = next(delays)

        def delayed(source, *args, **kwargs):
            if delay:
                sleep(delay)
            return observe(source, *args, **kwargs)

        with monkeypatch.context() as timing:
            timing.setattr(ObserverRuntimeRegistry, "observe", delayed)
            return original_run(*args, **kwargs)

    monkeypatch.setattr(replay, "run_blueprint_replay", run_with_detector_delay)
    report = verify_blueprint_replay(blueprint, recording)
    assert report["ok"] and report["repeat_equal"], {
        key: report[key] for key in ("error", "error_code", "node_visits", "dry_run_actions", "frames_consumed", "repeat_equal")
    }
    assert report["qualification"] == "REPLAY_L2_DRY_RUN"
    assert report["real_input"] is False and report["second_runner"] is False
    assert report["cleanup_complete"] and report["replay_ports_closed"] and report["window_leases_remaining"] == 0
    assert report["minimap"]["route"]["current_cell"] == [0, 1]
    assert report["minimap"]["route"]["route_stage"] == "target"
    trace = report["minimap_trace"]
    assert len(trace) == 5
    assert [row["detail"] for row in trace if row["node_id"] == "route"] == [
        "MINIMAP_ROUTE_READY:up", "MINIMAP_ROUTE_READY:right", "MINIMAP_TARGET_CELL_REACHED",
    ]
    actions = [(row["action"], row.get("key")) for row in report["dry_run_actions"]]
    assert actions[:4] == [("key_down", "w"), ("key_up", "w"), ("key_down", "d"), ("key_up", "d")]
    assert actions.count(("key_press", "e")) == report["coverage"]["pickup"] == 2
    assert report["node_visits"][-1] == "done"

    live = ContinuousMoveToControllerExecutor(
        profile=None, atomic_executor=None, scene_state_provider=None, input_driver=None,
    )
    assert monotonic() <= live.monotonic() <= monotonic()
