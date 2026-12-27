from dataclasses import replace
import hashlib
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource,
    load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_model_admission_product import inspect_runtime_model_admission_context
from automation_studio.scene_condition_evaluator import project_scene_entity_count
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor, ResourceFrameCalibrationDialog
from automation_studio.unified_perception import UnifiedPerceptionSceneSource
from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
from tests.test_intent_multi_instance_perception import _FrameProvider
from tests.test_random_target_moveto_acceptance import app
from tests.test_subblueprint_product_authoring_qt import editor


def resource(resource_id, kind, **value):
    return BlueprintV2Resource(resource_id, kind, resource_id, value)


def card(entity_id, role, kind, **options):
    return resource(entity_id, "scene_entity", schema="scene_entity_v0_1",
                    entity_id=entity_id, entity_role=role, source_kind=kind,
                    anchor=options.pop("anchor", "center"), **options)


def build_project(cards, resources):
    nodes = [
        BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
        BlueprintV2Node("observe", "orchestrator.scene_state_source", "观察", Position(300, 0),
                        {"target_entity_role": "enemy"}),
        BlueprintV2Node("done", "core.log", "完成", Position(600, 0)),
    ]
    edges = [BlueprintV2Edge("start_observe", "exec", "start", "success", "observe", "exec_in"),
             BlueprintV2Edge("observe_done", "exec", "observe", "success", "done", "exec_in")]
    for index, item in enumerate(cards):
        node_id = f"card_{item.id}"
        nodes.append(BlueprintV2Node(node_id, "resource.scene_entity", item.name,
                                    Position(0, index*160), {"resource_id": item.id}))
        edges.append(BlueprintV2Edge(f"observe_{item.id}", "resource", node_id, "scene_entity",
                                    "observe", "scene_entities"))
    return BlueprintV2Project(name="SceneEntity", entry_node="start", nodes=nodes,
                              edges=edges, resources=[*cards, *resources])


def outlined_text_badge():
    glyph = np.zeros((23, 112), dtype=np.uint8)
    cv2.putText(glyph, "K4 W8 N7", (4, 18), cv2.FONT_HERSHEY_SIMPLEX, .62, 255, 2, cv2.LINE_8)
    outline = cv2.dilate(glyph, np.ones((3, 3), np.uint8)) != 0

    def on_background(color):
        patch = np.full((*glyph.shape, 3), color, dtype=np.uint8)
        patch[outline] = (15, 12, 14)
        patch[glyph != 0] = (155, 241, 93)
        return patch

    return on_background((28, 22, 40)), on_background(255), outline


@pytest.mark.parametrize("alpha", [False, True])
def test_saved_outlined_png_matches_white_portal_and_rejects_dark_tiles(app, tmp_path, alpha):
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry

    dark, bright, outline = outlined_text_badge()
    if alpha:
        # Bright pixels outside the transparency mask must contribute zero weight.
        dark[~outline] = (152, 225, 43)
        png = np.dstack([dark[..., ::-1], outline.astype(np.uint8)*255])
    else:
        png = dark[..., ::-1]
    assert cv2.imwrite(str(tmp_path / "badge.png"), png)
    avatar = card("avatar", "player", "template", template_image="badge", multi_instance=False, confidence=.65)
    project = build_project([avatar], [resource("badge", "template_image", path="badge.png", threshold=.99)])
    compiled = []
    for mode in ("sqdiff_normed", "outlined_text_ccoeff"):
        avatar.value["template_match_mode"] = mode
        plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=tmp_path / "probe.json")
        observer = plan.node_map()["observe"].params["perception_profile"]["observers"][0]
        assert observer["params"]["minimum_similarity"] == .65
        compiled.append(DeclarativeObserverProfile.from_dict(observer))
    height, width = (88, 258)
    frame = np.full((height, width, 3), 255, dtype=np.uint8)
    x, y = 76, 30
    h, w = bright.shape[:2]
    frame[y:y+h, x:x+w] = bright
    noise = np.random.default_rng(120).integers(12, 60, frame.shape, dtype=np.uint8)

    def snapshot(pixels):
        return FrameSnapshot(1, 0.0, "fixture", 1, "window_client", (0, 0, width, height), (width, height),
                             payload=pixels.tobytes())

    registry = ObserverRuntimeRegistry()
    try:
        if not alpha:
            assert not registry.observe(snapshot(frame), compiled[0]).matched
        hit = registry.observe(snapshot(frame), compiled[1])
        assert hit.matched and hit.bbox == (x, y, w, h) and hit.confidence > .99
        assert not registry.observe(snapshot(noise), replace(
            compiled[1], params=dict(compiled[1].params, minimum_similarity=.50))).matched
    finally:
        registry.close()
    if not alpha:
        avatar.value["template_match_mode"] = "sqdiff_normed"
        form = GuidedResourceEditor("scene_entity", avatar.id, avatar.value, project.resources,
                                    project_path=tmp_path / "probe.json")
        dialog = ResourceFrameCalibrationDialog(form)
        image = QImage(frame.data, width, height, width*3, QImage.Format_RGB888)
        dialog.set_frame(image)
        dialog.preview_frame()
        assert dialog.status.text().startswith("命中 0 个")
        selector = dialog.template_match_mode
        selector.setCurrentIndex(selector.findData("outlined_text_ccoeff"))
        dialog.preview_frame()
        assert dialog.status.text().startswith("命中 1 个")
        value, issues = form.candidate_value()
        assert not issues and value["template_match_mode"] == "outlined_text_ccoeff"
        assert value["confidence"] == .65


def test_saved_png_correlation_uses_texture_instead_of_bright_background(tmp_path):
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry

    height, width = 26, 94
    template = np.full((height, width, 3), (155, 165, 185), dtype=np.uint8)
    cv2.ellipse(template, (47, 13), (42, 10), 0, 0, 360, (205, 215, 235), 2)
    assert cv2.imwrite(str(tmp_path / "shape.png"), template[..., ::-1])
    wall = np.empty_like(template)
    wall[:] = (155, 165, 185)
    wall[:, :8] += 10
    lit_shape = template - 65

    def observe(pixels):
        return FrameSnapshot(1, 0.0, "fixture", 1, "window_client", (0, 0, width, height),
                             (width, height), payload=pixels.tobytes())

    door = card("portal", "door", "template", template_image="shape", confidence=.92)
    project = build_project([door], [resource("shape", "template_image", path="shape.png")])
    registry = ObserverRuntimeRegistry()
    try:
        for mode, threshold in (("sqdiff_normed", .92), ("ccoeff_normed", .60)):
            door.value.update(template_match_mode=mode, confidence=threshold)
            plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=tmp_path / "probe.json")
            spec = plan.node_map()["observe"].params["perception_profile"]["observers"][0]
            assert spec["params"]["template_match_mode"] == mode
            profile = DeclarativeObserverProfile.from_dict(spec)
            wall_result = registry.observe(observe(wall), profile)
            shape_result = registry.observe(observe(lit_shape), profile)
            assert wall_result.matched == (mode == "sqdiff_normed")
            if mode == "ccoeff_normed":
                assert shape_result.matched and shape_result.confidence > .99
                assert shape_result.bbox == (0, 0, width, height)
    finally:
        registry.close()


def test_outlined_player_crosses_white_portal_with_canonical_moveto(app, tmp_path, monkeypatch):
    from test_continuous_move_to_2d import planar_plan, run_pixels
    from test_random_target_moveto_acceptance import PaintedProvider
    from tools.random_target_tracking_host import PlanarWorld

    path = planar_plan(tmp_path, 1)
    project = load_blueprint_v2(path)
    observe = next(node for node in project.nodes if node.id == "observe")
    observe.params["perception_profile"]["observers"] = [
        item for item in observe.params["perception_profile"]["observers"] if item["output"]["entity_role"] != "player"
    ]
    dark, bright, _ = outlined_text_badge()
    assert cv2.imwrite(str(path.parent / "badge.png"), dark[..., ::-1])
    project.resources.extend([
        resource("avatar_png", "template_image", path="badge.png"),
        card("avatar", "player", "template", template_image="avatar_png", multi_instance=False,
             confidence=.65, template_match_mode="outlined_text_ccoeff", offset_y=40),
    ])
    project.nodes.append(BlueprintV2Node("avatar_card", "resource.scene_entity", params={"resource_id": "avatar"}))
    project.edges.append(BlueprintV2Edge("avatar_observer", "resource", "avatar_card", "scene_entity",
                                         "observe", "scene_entities"))
    save_blueprint_v2(project, path)

    original_capture = PaintedProvider.capture_frame
    bright_frames = []

    def render_badge(self, **kwargs):
        result = original_capture(self, **kwargs)
        frame = result.frame
        pixels = np.frombuffer(frame.data, dtype=np.uint8).copy().reshape(frame.height, frame.width, 4)
        h, w = dark.shape[:2]
        x = round(self.world.player_x - w/2)
        y = round(self.world.player_y - 40 - h/2)
        on_white = self.world.player_x >= 234
        pixels[y:y+h, x:x+w, :3] = (bright if on_white else dark)[..., ::-1]
        if on_white:
            bright_frames.append(str(kwargs["frame_id"]))
        result.frame = replace(frame, data=pixels.tobytes())
        return result

    monkeypatch.setattr(PaintedProvider, "capture_frame", render_badge)
    world = PlanarWorld(rounds=1, width=640, height=480, speed_x=340)
    world.player_x, world.player_y = 110, 240
    world.target_x, world.target_y = 330, 240
    outcome, service = run_pixels(path, world)
    result = outcome.result.data_outputs["move"]["controller_result"]
    assert result["ok"] and result["input_clean"], result["reason"]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] and not world.held
    player_tracks = {
        entity["track_id"] for scene in service.scenes for entity in scene.get("entities", ())
        if entity["role"] == "player" and entity["visible"]
    }
    assert len(player_tracks) == 1 and len(bright_frames) >= 2
    assert result["navigation_admission"]["frame_id"] in bright_frames


def test_saved_cards_compile_and_observe_same_frame(tmp_path):
    rng = np.random.default_rng(11)
    door = rng.integers(40, 240, (66, 8, 3), dtype=np.uint8)
    assert cv2.imwrite(str(tmp_path / "door.png"), door[..., ::-1])
    player = card("character", "player", "color", anchor="bottom_center", offset_y=110)
    enemy = card("monster", "enemy", "color", red=0, green=235, blue=40, roi="combat_roi")
    gate = card("portal", "door", "template", template_image="door_png", anchor="top_center")
    boss = card("chief", "boss", "color", red=30, green=50, blue=255, activation_scope="combat")
    project = build_project([player, enemy, gate, boss], [
        resource("door_png", "template_image", path="door.png"),
        resource("combat_roi", "region", x=140, y=120, width=100, height=120, coordinate_space="capture"),
    ])
    path = tmp_path / "cards.blueprint_v2.json"
    save_blueprint_v2(project, path)
    loaded = load_blueprint_v2(path)
    plan = compile_blueprint_v2_to_runtime_plan(loaded, default_registry(), source_path=path)
    node = next(item for item in plan.nodes if item.id == "observe")
    assert len(node.input_bindings["scene_entities"]) == 4
    assert "perception_profile" not in loaded.nodes[1].params
    assert node.params["temporal_scene_profile"]["entity_loss_tolerance_frames"]["monster"] == 4
    frame = np.zeros((240, 240, 3), dtype=np.uint8)
    frame[15:25, 110:120] = (235, 40, 210)
    frame[135:145, 150:160] = (0, 235, 40)
    frame[195:205, 210:220] = (0, 235, 40)
    frame[80:90, 20:30] = (0, 235, 40)
    frame[45:55, 145:155] = (30, 50, 255)
    frame[10:76, 112:120] = door
    frame[150:216, 20:28] = door
    # Keep the full player badge separate from the template above it.
    frame[15:25, 100:110] = (235, 40, 210)
    frame[15:25, 110:112] = 0
    capture = _FrameProvider(frame.tobytes(), 240, 240)
    source = UnifiedPerceptionSceneSource(
        profile=node.params["perception_profile"], capture_provider=capture.capture_frame,
        run_id="scene-entities", temporal_scene_profile=node.params["temporal_scene_profile"],
    )
    control = SimpleNamespace(run_id="scene-entities", tick_index=1)
    try:
        scene = source.provider(node=node, run_control=control, scene_entity_scope="combat")["scene_state"]
        assert scene["entity_counts"] == {"player": 1, "enemy": 2, "door": 2, "boss": 1}
        assert scene["player"]["position"] == {"x": 105.0, "y": 135.0}
        assert scene["navigation"]["target_position"] == {"x": 155.0, "y": 140.0}
        acquired_track = scene["navigation"]["target_track_id"]
        assert project_scene_entity_count(scene, role="enemy", entity_id="", now_ms=scene["observed_at_ms"]) == 2
        assert project_scene_entity_count(scene, role="enemy", entity_id="",
                                          now_ms=scene["expires_at_ms"]+1) is None
        frame[125:132, 140:149] = (0, 235, 40)
        capture.payload = frame.tobytes()
        controller_scene = source.provider(
            phase="continuous_controller_tick", envelope={"target_entity_role": "enemy", "tick": 0},
        )["scene_state"]
        assert controller_scene["navigation"]["target_track_id"] == acquired_track
        control.tick_index += 1
        door_node = replace(node, params=dict(node.params, target_entity_role="door"))
        scene = source.provider(node=door_node, run_control=control, scene_entity_scope="navigation",
                                target_direction="up")["scene_state"]
        assert scene["navigation"]["target_position"] == {"x": 116.0, "y": 10.0}
        assert "boss" not in scene["entity_counts"]
    finally:
        source.close()


def test_yolo_card_compiles_and_supports_exact_admission(tmp_path):
    artifact = tmp_path / "admission-fixture.pt"
    artifact.write_bytes(b"hash-only admission fixture")
    model = resource("approved", "model_resource", schema="model_resource_metadata_v0_1",
                     model_resource_id="approved", model_role="detector", approval_status="approved",
                     approval_source="manual", resource_revision="1", compatible_observer_types=["yolo_detect"],
                     artifact_descriptor={"kind": "yolo_local_artifact_v0_1", "class_map": {"0": 0, "1": 1},
                                          "path": artifact.name, "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()})
    from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA
    model.value["schema"] = MODEL_RESOURCE_SCHEMA
    yolo = resource("detector_card", "yolo_model", model_resource_id="approved", labels=["other", "monster"])
    enemy = card("monster", "enemy", "yolo", yolo_model=yolo.id, label="monster", confidence=.63)
    project = build_project([enemy], [model, yolo])
    saved = tmp_path / "cards.blueprint_v2.json"
    save_blueprint_v2(project, saved)
    plan = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(saved), default_registry(), source_path=saved)
    params = next(item.params for item in plan.nodes if item.id == "observe")
    observer = params["perception_profile"]["observers"][0]
    assert observer["params"]["class_filter"] == [1]
    assert observer["params"]["confidence_threshold"] == .63
    assert params["compiled_model_bindings"][0]["model_resource_id"] == "approved"
    assert params["compiled_model_bindings"][0]["approval_status"] == "approved"
    [row] = inspect_runtime_model_admission_context(saved)["bindings"]
    assert row["binding_status"] == "ready"
    assert row["observer_profile_id"] == params["compiled_model_bindings"][0]["observer_profile_id"]
    assert row["observer_id"] == "monster"
    admit_all_ready_runtime_model_bindings(saved)
    assert inspect_runtime_model_admission_context(saved)["bindings"][0]["admission_state"] == "admitted"
    enemy.value["confidence"] = .9
    save_blueprint_v2(project, saved)
    assert inspect_runtime_model_admission_context(saved)["bindings"][0]["admission_state"] != "admitted"


def test_scene_entity_guided_resource_form(app):
    template = resource("t", "template_image", path="sprite.png")
    draft = card("door", "door", "template", template_image=template.id)
    form = GuidedResourceEditor("scene_entity", draft.id, draft.value, [template])
    form._field_widgets["offset_y"].setValue(110)
    value, issues = form.candidate_value()
    assert not issues and value["template_image"] == template.id and value["offset_y"] == 110
    form._field_widgets["template_image"].setCurrentIndex(0)
    _, issues = form.candidate_value()
    assert any(issue.path == "template_image" for issue in issues)


def test_scene_entity_frame_calibration_and_cropped_template(editor, tmp_path, monkeypatch):
    window, app, _, saved, errors = editor
    image = QImage(144, 96, QImage.Format_RGB888)
    image.fill(QColor("#10202F"))
    painter = QPainter(image)
    painter.fillRect(24, 18, 12, 12, QColor("#EB28D2"))
    painter.fillRect(24, 18, 4, 3, QColor("#427185"))
    painter.end()
    draft = card("avatar", "player", "color")
    window.active_document.project = build_project([draft], [])
    window._refresh_project_views("SceneEntity calibration")
    window.details.show_resource(draft, [], saved, window.project.resources)
    before = window.project.to_dict()
    form = window.details._guided_resource_editor
    dialog = ResourceFrameCalibrationDialog(form)
    dialog.show()
    app.processEvents()
    dialog.set_frame(image)
    dialog.mode.setCurrentIndex(dialog.mode.findData("anchor"))
    for x, y in ((30, 24), (37, 59)):
        point = dialog.canvas.mapFromScene(QPointF(x + .5, y + .5))
        QTest.mouseClick(dialog.canvas.viewport(), Qt.LeftButton, pos=point)
    value, issues = form.candidate_value()
    assert not issues and (value["offset_x"], value["offset_y"]) == (7, 35)
    assert value["anchor"] == "center"

    dialog.mode.setCurrentIndex(dialog.mode.findData("roi"))
    start = dialog.canvas.mapFromScene(QPointF(18.5, 12.5))
    end = dialog.canvas.mapFromScene(QPointF(62.5, 68.5))
    QTest.mousePress(dialog.canvas.viewport(), Qt.LeftButton, pos=start)
    QTest.mouseMove(dialog.canvas.viewport(), end)
    QTest.mouseRelease(dialog.canvas.viewport(), Qt.LeftButton, pos=end)
    dialog.preview_frame()
    assert dialog.status.text().startswith("命中 1 个")
    assert dialog.canvas.crosshairs == [QPointF(37, 59)]
    original_roi = form.candidate_value()[0]["roi"]

    template_path = tmp_path / "tag.png"
    monkeypatch.setattr(
        "automation_studio.ui_qt.widgets.guided_resource_editor.QFileDialog.getSaveFileName",
        lambda *args: (str(template_path), "PNG"),
    )
    QTest.mouseClick(dialog.crop_template_button, Qt.LeftButton)
    assert dialog.mode.currentData() == "template"
    start = dialog.canvas.mapFromScene(QPointF(24.5, 18.5))
    end = dialog.canvas.mapFromScene(QPointF(35.5, 29.5))
    QTest.mousePress(dialog.canvas.viewport(), Qt.LeftButton, pos=start)
    QTest.mouseMove(dialog.canvas.viewport(), end)
    QTest.mouseRelease(dialog.canvas.viewport(), Qt.LeftButton, pos=end)
    assert QImage(str(template_path)).size().toTuple() == (12, 12)
    assert form.candidate_value()[0]["roi"] == original_roi

    dialog.mode.setCurrentIndex(dialog.mode.findData("roi"))
    dialog.select_area(QRect(24, 18, 6, 6))
    dialog.preview_frame()
    assert "模板比搜索区域大" in dialog.status.text()
    QTest.mouseClick(dialog.clear_roi_button, Qt.LeftButton)
    assert not form.candidate_value()[0].get("roi")
    dialog.preview_frame()
    assert dialog.status.text().startswith("命中 1 个")
    assert dialog.canvas.crosshairs == [QPointF(37, 59)]
    roi_field = form._field_widgets["roi"]
    roi_field.setCurrentIndex(roi_field.findData(original_roi))
    value, issues = form.candidate_value()
    assert not issues and value["source_kind"] == "template"
    expected_boxes = dialog.canvas.boxes.copy()
    expected_crosshairs = dialog.canvas.crosshairs.copy()
    dialog.close()
    assert window.project.to_dict() == before
    window.details._emit_apply_resource_update()
    assert not errors
    assert {item.id for item in window.project.resources} >= {draft.id, value["roi"], value["template_image"]}
    window.undo()
    assert window.project.to_dict() == before
    window.redo()
    window.save_project()
    recovered = load_blueprint_v2(saved)
    recovered_card = next(item for item in recovered.resources if item.id == draft.id)
    reopened = GuidedResourceEditor("scene_entity", draft.id, recovered_card.value, recovered.resources, project_path=saved)
    preview = ResourceFrameCalibrationDialog(reopened)
    preview.set_frame(image)
    preview.preview_frame()
    assert preview.canvas.boxes == expected_boxes
    assert preview.canvas.crosshairs == expected_crosshairs


def test_minimap_frame_drag_and_color_pick_use_formal_grid(app, tmp_path):
    image = QImage(132, 84, QImage.Format_RGB888)
    image.fill(QColor("#101820"))
    painter = QPainter(image)
    for column, color in enumerate(("#17CDE7", "#376397", "#EF4322")):
        painter.fillRect(12 + column*30, 18, 30, 30, QColor(color))
    painter.end()
    value = default_formal_resource_value("minimap_grid_profile")
    value.update(rows=1, cols=3)
    saved = tmp_path / "grid.blueprint_v2.json"
    form = GuidedResourceEditor("minimap_grid_profile", "grid", value, project_path=saved)
    dialog = ResourceFrameCalibrationDialog(form)
    dialog.show()
    app.processEvents()
    dialog.set_frame(image)
    start = dialog.canvas.mapFromScene(QPointF(12.5, 18.5))
    end = dialog.canvas.mapFromScene(QPointF(101.5, 47.5))
    QTest.mousePress(dialog.canvas.viewport(), Qt.LeftButton, pos=start)
    QTest.mouseMove(dialog.canvas.viewport(), end)
    QTest.mouseRelease(dialog.canvas.viewport(), Qt.LeftButton, pos=end)
    for field, x in (("player_markers", 26), ("room_markers", 58), ("target_markers", 88)):
        dialog.mode.setCurrentIndex(dialog.mode.findData(field))
        click = dialog.canvas.mapFromScene(QPointF(x+.5, 31.5))
        QTest.mouseClick(dialog.canvas.viewport(), Qt.LeftButton, pos=click)
    calibrated, issues = form.candidate_value()
    assert not issues
    assert calibrated["roi"]["x"] == 12 / 132
    assert calibrated["roi"]["width"] == 90 / 132
    assert calibrated["player_markers"][0]["color"] == "#17CDE7"
    assert calibrated["room_markers"][0]["color"] == "#376397"
    assert calibrated["target_markers"][0]["color"] == "#EF4322"
    assert len(dialog.canvas.boxes) == 6 and dialog.canvas.route_arrow
    assert "下一方向 right" in dialog.status.text()
    project = build_project([], [resource("grid", "minimap_grid_profile", **calibrated)])
    save_blueprint_v2(project, saved)
    reloaded = load_blueprint_v2(saved).resources[0]
    other = ResourceFrameCalibrationDialog(GuidedResourceEditor(reloaded.resource_type, reloaded.id, reloaded.value))
    other.set_frame(image)
    assert other.status.text() == dialog.status.text()
    assert other.canvas.boxes == dialog.canvas.boxes
    without_marker = QImage(image)
    painter = QPainter(without_marker)
    painter.fillRect(72, 18, 30, 30, QColor("#376397"))
    painter.end()
    other.set_frame(without_marker)
    assert not other.canvas.route_arrow
    other.goal_mode.setCurrentIndex(other.goal_mode.findData("explore_unvisited"))
    assert other.canvas.route_arrow and "下一方向 right" in other.status.text()
    assert other.editor._collect_form_value()["goal_mode"] == "explore_unvisited"
    dialog.close()
