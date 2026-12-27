import ctypes
from dataclasses import replace
from math import hypot
from random import Random
from time import monotonic
from types import SimpleNamespace

import pytest
from PIL import Image

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_live_patch import preview_new_blueprint
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Resource, save_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.run_reports import CANONICAL_RUN_EVIDENCE_JSON, read_canonical_run_summary, write_run_reports
from automation_studio.runtime_adapters.yolo_backend_registry import YOLOBackendRegistry
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.visual_aim import MAX_VISUAL_AIM_MOVES, build_visual_aim_blueprint, visual_aim_lines, visual_aim_step
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_canonical_ocr_window_client_product import _provider_registry
from tests.test_canonical_yolo_action_target_product import IsolatedAdapter, WEIGHTS


def _recognition(x=100, y=120, *, origin=(-2560, 0), **values):
    space = "screen"
    left, top = origin
    return {
        "ok": True, "matched": True, "coordinate_space": space,
        "frame_manifest": {"width": 400, "height": 320, "coordinate_space": space, "region": [left, top, 400, 320]},
        "box": {"x": left + x, "y": top + y, "width": 20, "height": 20}, **values,
    }


def test_visual_aim_deadzone_anchor_limits_inversion_and_target_loss():
    aligned = visual_aim_step(_recognition(195, 145))
    assert aligned["has_target"] and aligned["aligned"] and (aligned["dx"], aligned["dy"]) == (0, 0)
    assert (aligned["error_x"], aligned["error_y"]) == (5., -5.)
    result = visual_aim_step(_recognition(275, 80), anchor_x=.4, max_step_px=30)
    opposite = visual_aim_step(_recognition(275, 80), anchor_x=.4, max_step_px=30, invert_x=True, invert_y=True)
    assert result["has_target"] and not result["aligned"]
    assert 0 < result["dx"] and result["dy"] < 0
    assert hypot(result["dx"], result["dy"]) <= 30
    assert (opposite["dx"], opposite["dy"]) == (-result["dx"], -result["dy"])
    for recognition in (_recognition(matched=False), _recognition(399, 1), _recognition(-1, 1),
                        _recognition(box={"x": float("nan"), "y": 1, "width": 10, "height": 10}),
                        _recognition(frame_manifest=None)):
        result = visual_aim_step(recognition)
        assert not result["has_target"] and not result["aligned"] and (result["dx"], result["dy"]) == (0, 0)
    with pytest.raises(ValueError, match="VISUAL_AIM_STEP_LIMIT_INVALID"):
        build_visual_aim_blueprint(max_steps=MAX_VISUAL_AIM_MOVES + 1)


def test_visual_aim_guide_compiles_through_formal_preview(tmp_path):
    guide = KoyoriMcpGateway(tmp_path).koyori_authoring_guide("visual_aim")["visual_aim"]
    payload = guide["blueprint_payload"]
    preview = preview_new_blueprint(payload, source_path=tmp_path / "aim.blueprint_v2.json")
    assert preview["ok"] and not preview["issues"], preview["issues"]
    assert guide["max_steps"] == {"default": 12, "min": 1, "max": 20}
    assert any(node["spec"] == "orchestrator.bounded_cycle_gate" for node in payload["nodes"])
    next(node for node in payload["nodes"] if node["id"] == "aim")["params"]["max_step_px"] = 301
    invalid = preview_new_blueprint(payload, source_path=tmp_path / "aim.blueprint_v2.json")
    assert not invalid["ok"] and any("max_step_px" in issue["message"] for issue in invalid["issues"])


def _live_project(desktop, *, max_steps, yolo):
    project = build_visual_aim_blueprint(max_steps=max_steps)
    project.settings.update(real_input=True, dry_run=False)
    resources = {item.id: item for item in project.resources}
    resources["capture"].value["window_binding_id"] = "window"
    del resources["capture"].value["target_role"]
    resources["output"].value["backend_id"] = "foreground_pyautogui"
    project.resources.extend([
        BlueprintV2Resource("window", "window_binding", "Target", {
            "schema": "window_binding_resource_v0_1", "binding_id": "window",
            "title_match": {"mode": "exact", "value": desktop.windows[101].title},
        }),
        BlueprintV2Resource("policy", "supervised_desktop_io_policy", "Authorized input", {
            "schema": "supervised_desktop_io_policy_resource_v0_1", "policy_id": "visual_aim.policy",
            "mode": "supervised_broad_desktop_real", "capture_scope": "window", "window_binding_id": "window",
            "allowed_actions": ["mouse_move_relative"], "allowed_coordinate_spaces": ["screen", "window_client"],
            "max_actions": max_steps, "max_total_duration_ms": 30000, "max_actions_per_second": 100,
            "max_action_burst": max_steps, "max_target_age_ms": 5000,
            "require_fresh_action_target": True, "allow_human_takeover": True,
        }),
    ])
    project.nodes.extend((
        BlueprintV2Node("window", "resource.window_binding", params={"resource_id": "window"}),
        BlueprintV2Node("policy", "resource.supervised_desktop_io_policy", params={"resource_id": "policy"}),
    ))
    project.edges.append(BlueprintV2Edge("move_policy", "resource", "policy", "supervised_desktop_io_policy",
                                          "move", "supervised_desktop_io_policy"))
    if yolo:
        nodes = project.node_map()
        nodes["observe"].spec = "vision.yolo_detect"
        nodes["observe"].params = {"coordinate_space": "window_client", "confidence_threshold": .9}
        nodes["template"].spec = "resource.yolo_model"
        nodes["template"].params = {"path": "weights.pt"}
        edge = next(edge for edge in project.edges if edge.id == "template_observe")
        edge.src_port = "model"
        edge.dst_port = "model"
    return project


@pytest.mark.parametrize("behavior,yolo", [
    ("follow", False), ("follow", True), ("lost", False), ("still", False), ("takeover", False),
])
def test_saved_visual_aim_through_supervised_windows_packets(tmp_path, monkeypatch, behavior, yolo):
    from automation_studio.services import input_service

    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    width, height = desktop.windows[101].client_rect.to_xywh()[2:]
    packets = []
    marker_size = (13, 11)
    marker = Image.frombytes("RGB", marker_size, Random(29).randbytes(13 * 11 * 3))
    position = [width // 2 + 170 - marker.width // 2, height // 2 - 60 - marker.height // 2]
    max_steps = 3 if behavior == "still" else 12
    path = tmp_path / "aim.blueprint_v2.json"
    marker.save(tmp_path / "target.png")
    (tmp_path / "weights.pt").write_bytes(WEIGHTS)
    save_blueprint_v2(_live_project(desktop, max_steps=max_steps, yolo=yolo), path)
    assert not guard_blueprint_file(path).issues

    class Viewport:
        provider_id = "wgc_window"

        def __init__(self):
            self.calls = []
            self.closed = False

        def capture_frame(self, *, frame_id, region=None, require_fresh_frame=False):
            assert region is None
            self.calls.append(require_fresh_frame)
            image = Image.new("RGB", (width, height), (23, 40, 72))
            if behavior != "lost" or len(packets) < 2:
                image.paste(marker, tuple(position))
            return FrameSnapshot(
                width, height, "RGB", image.tobytes(), width * 3, frame_id=frame_id,
                coordinate_space="window_client", provider_id=self.provider_id, source="isolated_viewport",
                captured_at_monotonic=monotonic(), region=(0, 0, width, height),
            )

        def close(self, reason=""):
            self.closed = True

    class FeedbackAdapter(IsolatedAdapter):
        def detect(self, frame, request):
            self.box = (*position, *marker_size)
            return super().detect(frame, request)

    def send_packet(count, pointer, size):
        packet = pointer._obj
        assert count == 1 and ctypes.sizeof(packet) == size
        assert packet.type == 0 and packet.mi.dwFlags == 0x0001
        dx, dy = packet.mi.dx, packet.mi.dy
        packets.append((dx, dy))
        if behavior != "still":
            position[0] -= dx
            position[1] -= dy
        desktop.activity.emit_injected("mouse")
        if behavior == "takeover" and len(packets) == 2:
            desktop.activity.emit_physical("mouse")
        return 1

    win_dll = ctypes.WinDLL
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kwargs: (
        SimpleNamespace(SendInput=send_packet) if name == "user32" else win_dll(name, **kwargs)
    ))
    monkeypatch.setattr(input_service, "_exact_foreground_preissue_check",
                        lambda hwnd, **_: (desktop.foreground == hwnd, "FOREGROUND_CHANGED"))
    viewport = Viewport()
    services = replace(desktop.services(), capture_provider_registry=_provider_registry(viewport),
                       yolo_backend_registry=YOLOBackendRegistry([FeedbackAdapter()]))
    host = desktop.host()
    outcome = host.run(CanonicalApplicationRunRequest(
        path, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
        player1_activity_takeover_enabled=True,
    ), services=services)
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner, outcome.receipt.error
    assert outcome.receipt.terminal_cleanup_receipt["cleanup_complete"], outcome.receipt.terminal_cleanup_receipt
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"], outcome.receipt.error
    assert host.physical_hid_input_ownership.clean and viewport.closed and desktop.activity.closed
    assert viewport.calls and all(viewport.calls)
    assert outcome.receipt.ok is (behavior == "follow"), outcome.receipt.error
    samples = outcome.receipt.visual_aim["aim"]["samples"]
    assert len(samples) == len(viewport.calls)
    if behavior == "follow":
        assert 3 <= len(packets) <= 5 and len(samples) == len(packets) + 1
        assert samples[-1]["aligned"] and (samples[-1]["dx"], samples[-1]["dy"]) == (0, 0)
        errors = [hypot(sample["error_x"], sample["error_y"]) for sample in samples]
        assert all(before > after for before, after in zip(errors, errors[1:]))
        assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    elif behavior == "lost":
        assert len(packets) == 2 and samples[-1]["reason"] == "VISUAL_AIM_TARGET_LOST"
        assert "VISUAL_AIM_TARGET_LOST" in outcome.receipt.error
    elif behavior == "still":
        assert len(packets) == max_steps and len(samples) == max_steps + 1
        assert "VISUAL_AIM_STEP_LIMIT_REACHED" in outcome.receipt.error
    else:
        assert len(packets) == len(samples) == 2
        assert outcome.receipt.run_state == "cancelled"
    evidence = write_run_reports(
        outcome.result, project_path=str(path), output_dir=tmp_path / "reports", canonical_outcome=outcome,
    )[CANONICAL_RUN_EVIDENCE_JSON]
    summary = read_canonical_run_summary(evidence)
    assert summary["visual_aim"] == outcome.receipt.visual_aim
    assert "视觉对准" in visual_aim_lines(summary["visual_aim"])
