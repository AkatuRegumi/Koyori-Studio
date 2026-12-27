import json
from pathlib import Path
import random

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.computer_use_action import ComputerUsePolicy, DesktopAction, materialize_desktop_action
from automation_studio.gameplay_video import video_dependency
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA
from automation_studio.replay_capture_provider import ReplayCaptureProvider, ReplayFramesExhausted, main, run_blueprint_replay
from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.training_dataset_project import AnnotationProjectStore
from tests.test_n1_minimap_multiroom_navigation import _minimap_profile_value
from tests.test_scene_entity_resources import build_project, card, resource


def _save_blueprint(tmp_path, *, scope="WINDOW", provider_id="wgc_window"):
    kind = {"WINDOW": "window_client", "DESKTOP": "virtual_desktop", "DISPLAY": "display"}[scope]
    space = "window_client" if scope == "WINDOW" else "screen"
    selector = {"WINDOW": {"target_role": "primary"}, "DISPLAY": {"monitor_index": 2}, "DESKTOP": {}}[scope]
    minimap = _minimap_profile_value(rows=1, cols=2)
    minimap["roi"].update(x=0, y=0, width=120, height=60, coordinate_space=space)
    minimap["door_targets_by_direction"] = {}
    project = BlueprintV2Project(name="Recorded pixels scenario", entry_node="start",
        settings={"execution_scope": scope}, nodes=[
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("capture", "resource.capture_source", params={"resource_id": "source"}),
        BlueprintV2Node("transport", "resource.capture_transport", params={"resource_id": "capture_io"}),
        BlueprintV2Node("observe", "orchestrator.scene_state_source", params={"capture_source_id": "source",
            "perception_profile": {"coordinate_space": space, "observers": [{
                "observer_id": "player_color", "observer_type": "rgb_region_coverage",
                "params": {"sample_region": {"x": 1, "y": 1, "width": 10, "height": 10},
                           "target_rgb": [0, 229, 255], "color_tolerance": 20},
                "output": {"kind": "scalar_measurement", "scene_path": "measurements.replay_color"},
            }]}}),
        BlueprintV2Node("minimap_cfg", "resource.minimap_grid_profile", params={"resource_id": "map"}),
        BlueprintV2Node("route", "vision.minimap_grid_route"),
        BlueprintV2Node("ocr", "vision.ocr_read", params={"backend_id": "rapidocr", "coordinate_space": space,
            "match_mode": "contains", "expected_text": "42", "languages": "eng"}),
        BlueprintV2Node("ocr_region", "resource.region", params={"x": 144, "y": 36, "width": 280, "height": 128, "space": space}),
        BlueprintV2Node("probe", "vision.template_match", params={"threshold": .96, "coordinate_space": space}),
        BlueprintV2Node("template", "resource.template_image", params={"path": "sprite.png"}),
        BlueprintV2Node("tap", "input.key_press", params={"key": "x"}),
        BlueprintV2Node("hit", "core.log", params={"message": "target observed"}),
        BlueprintV2Node("miss", "core.log", params={"message": "target absent"}),
    ], resources=[
        BlueprintV2Resource("source", "capture_source", value={"schema": "capture_source_resource_v0_1", "source_id": "source",
            "source_kind": kind, "coordinate_space": space, "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
             **selector}),
        BlueprintV2Resource("capture_io", "capture_transport", value={"schema": "capture_transport_resource_v0_1",
            "transport_id": "cap", "provider_id": provider_id, "enabled": True,
            "allow_real_capture": True, "fallback_policy": "none"}),
        BlueprintV2Resource("map", "minimap_grid_profile", value=minimap),
    ])
    for index, (src, exit_port, dst) in enumerate([
        ("start", "success", "observe"), ("observe", "success", "route"), ("route", "route_ready", "ocr"),
        ("ocr", "success", "probe"), ("probe", "success", "tap"), ("probe", "failure", "miss"), ("tap", "success", "hit"),
    ]):
        project.edges.append(BlueprintV2Edge(f"exec_{index}", "exec", src, exit_port, dst, "exec_in"))
    for index, (src, port, dst, target) in enumerate([
        ("transport", "capture_transport", "observe", "capture_transport"),
        ("capture", "capture_source", "route", "capture_source"),
        ("minimap_cfg", "minimap_grid_profile", "route", "minimap_grid_profile"),
        ("capture", "capture_source", "ocr", "capture_source"), ("ocr_region", "region", "ocr", "region"),
        ("capture", "capture_source", "probe", "capture_source"), ("template", "template", "probe", "template"),
    ]):
        project.edges.append(BlueprintV2Edge(f"res_{index}", "resource", src, port, dst, target))
    path = tmp_path / "scene.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def _paint_frames(tmp_path, name, *, present, count=10):
    pattern = Image.frombytes("RGB", (16, 12), random.Random(19).randbytes(16 * 12 * 3))
    pattern.save(tmp_path / "sprite.png")
    pixels = np.full((260, 460, 3), 26, dtype=np.uint8)
    pixels[:60, :60] = (0, 229, 255)
    pixels[:60, 60:120] = (235, 55, 55)
    pixels[36:164, 144:424] = (255, 255, 255)
    cv2.putText(pixels, "42", (220, 123), cv2.FONT_HERSHEY_SIMPLEX, 2.8, (0, 0, 0), 6)
    base = Image.fromarray(pixels)
    if present:
        base.paste(pattern, (54, 207))
    path = tmp_path / name
    path.mkdir()
    for idx in range(count):
        base.putpixel((459, 259), (idx, idx, idx))
        base.save(path / f"frame{idx}.png")
    return path


@pytest.mark.parametrize(("scope", "provider_id"), [("WINDOW", "wgc_window"), ("DESKTOP", "mss_virtual_desktop"),
                                                   ("DISPLAY", "native_dxgi_gpu_surface"),
                                                   ("WINDOW", "native_wgc_gpu_surface"), ("WINDOW", "mss_window_client")])
def test_replay_real_recognition_and_branching(tmp_path, scope, provider_id):
    path = _save_blueprint(tmp_path, scope=scope, provider_id=provider_id)
    assert not guard_blueprint_file(path).issues
    initial = path.read_bytes()
    hit_frames = _paint_frames(tmp_path, "hit", present=True)
    miss_frames = _paint_frames(tmp_path, "miss", present=False)
    hit = run_blueprint_replay(path, hit_frames)
    assert hit["ok"] and hit["node_visits"][-2:] == ["tap", "hit"], hit
    assert provider_id in hit["capture_providers"]
    assert hit == run_blueprint_replay(path, hit_frames)
    assert hit["recognition"]["ocr"]["text"] == "42"
    assert hit["recognition"]["probe"]["matched"] and hit["minimap"]["route"]["next_direction"] == "right"
    assert hit["minimap_trace"] == [{"node_id": "route", "outcome": "route_ready", "detail": "MINIMAP_ROUTE_READY:right"}]
    assert hit["scene_observations"][0]["player_color"]["measurement"]["value"] == 1.0
    assert hit["dry_run_actions"][0]["key"] == "x" and hit["dry_run_actions"][0]["dry_run"]
    assert not hit["real_input"] and not hit["second_runner"] and hit["cleanup_complete"]
    miss = run_blueprint_replay(path, miss_frames)
    assert miss["ok"] and miss["node_visits"][-1] == "miss" and not miss["recognition"]["probe"]["matched"], miss
    assert miss == run_blueprint_replay(path, miss_frames) and not miss["dry_run_actions"]
    assert path.read_bytes() == initial


def test_replay_existing_cross_app_blueprint_on_negative_origin(tmp_path):
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if not font_path.is_file():
        pytest.skip("the Chinese OCR fixture uses the Windows YaHei font")
    blueprint = Path(__file__).resolve().parents[1] / "examples/desktop_cross_app_calculator_to_notepad.blueprint_v2.json"
    frames = tmp_path / "desktop"
    frames.mkdir()
    bitmap = Image.new("RGB", (900, 315), "white")
    draw = ImageDraw.Draw(bitmap)
    font = ImageFont.truetype(str(font_path), 55)
    draw.text((115, 100), "42", font=font, fill="black")
    draw.text((490, 100), "验收结果 42", font=font, fill="black")
    for idx in range(8):
        bitmap.save(frames / f"frame{idx}.png")
    output = tmp_path / "report"
    code = main([str(blueprint), "--frames", str(frames), "--output", str(output), "--origin", "-900", "0",
                 "--window", "11", "计算器", "ApplicationFrameHost.exe", "-880", "10", "370", "290",
                 "--window", "22", "记事本", "Notepad.exe", "-465", "10", "460", "290"])
    report = json.loads((output / "replay_report.json").read_text(encoding="utf-8"))
    assert code == 0 and report["repeat_equal"], report
    assert report["ok"] and report["node_visits"][-1] == "done", report
    assert report["recognition"]["calc_after"]["text"] == "42"
    assert report["recognition"]["notepad_after"]["text"].replace(" ", "") == "验收结果42"
    assert report["target_handoffs"] == [{"hwnd": 11, "generation": 1}, {"hwnd": 22, "generation": 2}]
    assert [row["action"] for row in report["dry_run_actions"]] == ["mouse_click", "key_sequence", "hotkey", "type_text"]
    assert report["dry_run_actions"][-1]["parameters"]["text"] == "验收结果 42"
    assert report["cleanup_complete"] and not report["real_input"]


def test_standalone_screen_ocr_uses_injected_replay_capture(tmp_path, monkeypatch):
    from automation_studio import canonical_ocr_product

    def physical_capture_forbidden():
        pytest.fail("standalone OCR created a physical capture provider")

    monkeypatch.setattr(canonical_ocr_product, "ScreenMssHeadlessCaptureProvider", physical_capture_forbidden)
    path = _save_blueprint(tmp_path, scope="DESKTOP", provider_id="mss_virtual_desktop")
    project = load_blueprint_v2(path)
    kept_nodes = {"start", "ocr", "ocr_region", "capture", "hit"}
    project.settings.clear()
    project.nodes = [node for node in project.nodes if node.id in kept_nodes]
    project.edges = [edge for edge in project.edges if edge.src_node in kept_nodes and edge.dst_node in kept_nodes]
    project.edges.extend([BlueprintV2Edge("start_ocr", "exec", "start", "success", "ocr", "exec_in"),
                          BlueprintV2Edge("ocr_hit", "exec", "ocr", "success", "hit", "exec_in")])
    save_blueprint_v2(project, path)
    report = run_blueprint_replay(path, _paint_frames(tmp_path, "standalone-ocr", present=True))
    assert report["ok"] and report["frames_consumed"] == 1, report
    assert report["recognition"]["ocr"]["text"] == "42"


def _encode_mp4(frames, mp4):
    av = video_dependency()
    with av.open(str(mp4), mode="w") as stream:
        video = stream.add_stream("libx264rgb", rate=12)
        video.width, video.height = 460, 260
        video.pix_fmt = "rgb24"
        video.options = {"crf": "0"}
        for path in sorted(frames.glob("*.png")):
            with Image.open(path) as image:
                for packet in video.encode(av.VideoFrame.from_image(image)):
                    stream.mux(packet)
        for packet in video.encode():
            stream.mux(packet)


def test_sources_and_explicit_exhaustion(tmp_path, monkeypatch):
    frames = _paint_frames(tmp_path, "images", present=True)
    blueprint = _save_blueprint(tmp_path)
    store = AnnotationProjectStore(tmp_path / "media")
    store.create(project_id="replay", display_name="Replay", classes=["target"])
    store.import_image_folder(frames)
    snapshot = store.path.read_bytes()
    with monkeypatch.context() as isolated:
        def no_writer_lock(_store):
            pytest.fail("reading a recorded dataset must not open its write lock")

        isolated.setattr(AnnotationProjectStore, "_exclusive_file_lock", no_writer_lock)
        assert run_blueprint_replay(blueprint, store.root)["ok"]
    assert store.path.read_bytes() == snapshot
    mp4 = tmp_path / "recording.mp4"
    _encode_mp4(frames, mp4)
    outcome = run_blueprint_replay(blueprint, mp4, start=1, stop=10, stride=2)
    assert outcome["ok"] and outcome["frames_consumed"] <= 5, outcome
    exhausted = run_blueprint_replay(blueprint, frames, stop=1)
    assert not exhausted["ok"] and exhausted["error"] == "REPLAY_FRAMES_EXHAUSTED", exhausted
    assert exhausted["cleanup_complete"] and exhausted["replay_ports_closed"] and not exhausted["window_leases_remaining"]
    repeated = run_blueprint_replay(blueprint, frames, stop=1, exhaust="hold_last")
    assert repeated["ok"] and repeated["recording_exhausted"] and repeated["frames_consumed"] == 1


def test_hold_last_continuous_replay_retains_a_total_step_limit(tmp_path):
    path = tmp_path / "loop.blueprint_v2.json"
    project = BlueprintV2Project(name="Continuous replay", entry_node="start", settings={"run_budget_mode": "continuous"},
        nodes=[BlueprintV2Node("start", "core.start"), BlueprintV2Node("wait", "core.wait", params={"seconds": .001}),
               BlueprintV2Node("again", "core.log", params={"message": "replay loop"})], edges=[
        BlueprintV2Edge("enter", "exec", "start", "success", "wait", "exec_in"),
        BlueprintV2Edge("advance", "exec", "wait", "success", "again", "exec_in"),
        BlueprintV2Edge("repeat", "exec", "again", "success", "wait", "exec_in"),
    ])
    save_blueprint_v2(project, path)
    frames = _paint_frames(tmp_path, "loop", present=False, count=1)
    report = run_blueprint_replay(path, frames, exhaust="hold_last", max_steps=8)
    assert not report["ok"] and report["error"] == "REPLAY_CONTINUOUS_STEP_LIMIT", report
    assert len(report["node_visits"]) == 8 and report["cleanup_complete"]


def test_capture_provider_uses_recorded_pixels_and_monotonic_clock():
    frames = [Image.new("RGB", (12, 8), (255, 0, 0)), Image.new("RGB", (12, 8), (0, 255, 0))]
    source = ReplayCaptureProvider(frames, origin=(-12, 3))
    a = source.capture_frame(frame_id=1, region=(-9, 4, 2, 2), monitor_index=2)
    b = source.capture_frame(frame_id=2)
    assert a.region == (-9, 4, 2, 2) and a.data == b"\xff\0\0" * 4
    assert b.captured_at_monotonic > a.captured_at_monotonic and b.data.startswith(b"\0\xff\0")
    assert a.metadata["execution_scope_geometry"]["scope"] == "DISPLAY"
    with pytest.raises(ReplayFramesExhausted, match="REPLAY_FRAMES_EXHAUSTED"):
        source.capture_frame()


@pytest.mark.parametrize(("kind", "required"), [("key_sequence", "key_down"), ("click", "mouse_click"), ("hotkey", "hotkey")])
def test_compiler_checks_exact_actions_on_bound_policy(tmp_path, kind, required):
    rect = RectInfo(10, 20, 410, 320)
    window = WindowInfo(42, "Editor", rect, rect, "Editor", process_id=42, process_executable="Notepad.exe")
    params = {"key_sequence": {"sequence": "x"}, "click": {"button": "left"}, "hotkey": {"keys": "ctrl+a"}}
    project = materialize_desktop_action(DesktopAction(kind, window, params[kind], ((30, 40),)),
                                         ComputerUsePolicy((), any_visible_window=True))
    if kind == "key_sequence":
        action = next(node for node in project.nodes if node.id == "action")
        action.spec, action.params = "input.key_down", {"key": "x"}
    policy = next(item for item in project.resources if item.id == "policy")
    policy.value["allowed_actions"] = [required]
    path = tmp_path / "bound.blueprint_v2.json"
    save_blueprint_v2(project, path)
    compile_saved_blueprint_product(path)
    policy.value["allowed_actions"] = ["key_press"]
    save_blueprint_v2(project, path)
    with pytest.raises(RuntimePlanCompileError, match=f"INPUT_POLICY_REQUIRED_ACTION_MISSING.*{required}"):
        compile_saved_blueprint_product(path)
    policy.value["allowed_actions"] = [required]
    policy.value["window_binding_id"] = "absent"
    save_blueprint_v2(project, path)
    with pytest.raises(ValueError, match="WINDOW_BINDING_NOT_FOUND"):
        compile_saved_blueprint_product(path)


def test_compiler_rejects_only_contradictions_in_declared_yolo_classes(tmp_path):
    model = resource("approved", "model_resource", schema=MODEL_RESOURCE_SCHEMA, model_resource_id="approved",
                     model_role="detector", approval_status="approved", approval_source="manual",
                     resource_revision="1", compatible_observer_types=["yolo_detect"],
                     artifact_descriptor={"kind": "yolo_local_artifact_v0_1", "class_map": {"0": 0}})
    yolo = resource("detector", "yolo_model", model_resource_id="approved", labels=["other", "monster"])
    enemy = card("monster", "enemy", "yolo", yolo_model=yolo.id, label="monster")
    path = tmp_path / "classes.blueprint_v2.json"
    project = build_project([enemy], [model, yolo])
    save_blueprint_v2(project, path)
    with pytest.raises(ValueError, match="YOLO_STATIC_CLASS_NOT_DECLARED"):
        compile_saved_blueprint_product(path)
    del model.value["artifact_descriptor"]["class_map"]
    save_blueprint_v2(project, path)
    compile_saved_blueprint_product(path)
