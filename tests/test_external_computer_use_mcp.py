import asyncio
from base64 import b64decode
from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QPlainTextEdit, QPushButton, QSystemTrayIcon

from automation_studio import koyori_desktop_shell
from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest
from automation_studio.computer_use_capability_retention import _authored_replay_requirements
from automation_studio.external_computer_use_grant import (
    create_external_computer_use_grant, load_active_external_computer_use_grant,
    revoke_external_computer_use_grant, save_external_computer_use_grant,
)
from automation_studio.koyori_mcp_gateway import (
    KoyoriMcpGateway, KoyoriMcpGatewayError, koyori_mcp_server_client_config,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.resident_local_control import CONTROL_WINDOW_TARGET_SNAPSHOT
from automation_studio.ui_qt.dialogs import mcp_registry_dialog
from automation_studio.ui_qt.dialogs.home_blueprint_proposals_dialog import HomeBlueprintProposalsDialog
from automation_studio.ui_qt.dialogs.mcp_registry_dialog import ExternalComputerUseGrantDialog
from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
from dev_harness.recorded_desktop import CrossAppDesktop, RecordedActivityBackend
from tests.test_blueprint_debug_navigation import app, isolated, shell


ROOT = Path(__file__).resolve().parents[1]


def _make_gateway(tmp_path, desktop, *, activity_factory=None, resident_client_factory=None):
    workspace = tmp_path / "workspace"
    (workspace / "examples").mkdir(parents=True)
    state_dir = tmp_path / "resident_state"
    state_dir.mkdir(parents=True)
    gateway = KoyoriMcpGateway(
        workspace,
        runs_root=tmp_path / "runs",
        resident_state_dir=state_dir,
        resident_client_factory=resident_client_factory,
        computer_use_application=desktop.host(),
        computer_use_capture=desktop.screen,
        computer_use_windows=desktop,
        computer_use_services=desktop.services(),
        computer_use_activity_factory=activity_factory,
    )
    return gateway, state_dir


def test_external_computer_use_requires_local_grant_and_respects_readonly(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        status = gateway.koyori_computer_use_status()
        assert status["ok"] and not status["authorized"]
        assert status["authorization_reason"] == "EXTERNAL_COMPUTER_USE_NOT_AUTHORIZED"
        with pytest.raises(KoyoriMcpGatewayError, match="EXTERNAL_COMPUTER_USE_NOT_AUTHORIZED"):
            gateway.koyori_computer_use_start("observe game")

        readonly = create_external_computer_use_grant(
            confirmed_real_input=False,
            window_rules=[{"process": "ApplicationFrameHost.exe"}],
            coordinate_grid_overlay=True,
        )
        save_external_computer_use_grant(state_dir, readonly)
        started = gateway.koyori_computer_use_start("read screen only")
        assert started["ok"] and not started["real_input_authorized"]
        sid = started["session_id"]

        obs = gateway.koyori_computer_use_observe(sid, image_format="png")
        assert obs["ok"] and obs["frame_id"] and obs["coordinate_grid_overlay"] is True
        img = obs["_mcp_image"]
        assert img["mime_type"] == "image/png"
        assert b64decode(img["data_base64"]).startswith(b"\x89PNG\r\n\x1a\n")

        blocked = gateway.koyori_computer_use_act(
            sid, obs["frame_id"], "click", point={"space": "normalized", "x": 0.2, "y": 0.2},
        )
        assert not blocked["ok"] and blocked["error_code"] == "COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED"

        ocr = gateway.koyori_computer_use_act(sid, obs["frame_id"], "ocr_read")
        assert ocr["ok"] and not ocr["real_input"]
        stopped = gateway.koyori_computer_use_stop(sid)
        assert stopped["ok"] and stopped["stopped"]
    finally:
        gateway.close()


def test_external_computer_use_observe_reason_act_observe_canonical_loop(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        grant = create_external_computer_use_grant(
            confirmed_real_input=True,
            window_rules=[{"process": "ApplicationFrameHost.exe"}, {"process": "Notepad.exe"}],
            coordinate_grid_overlay=True,
            max_turns=20,
        )
        save_external_computer_use_grant(state_dir, grant)
        started = gateway.koyori_computer_use_start("compute 6*7 and type into notepad")
        assert started["ok"] and started["real_input_authorized"]
        sid = started["session_id"]

        obs0 = gateway.koyori_computer_use_observe(sid)
        assert obs0["ok"] and obs0["_mcp_image"]["mime_type"] == "image/jpeg"
        assert b64decode(obs0["_mcp_image"]["data_base64"]).startswith(b"\xff\xd8")

        step1 = gateway.koyori_computer_use_act(sid, obs0["frame_id"], "focus_window", window_ref="window:65")
        assert step1["ok"] and step1["unique_runner"] and not step1["second_runner"]
        assert step1["cleanup_complete"] and step1["terminal_input_release_confirmed"] and step1["ownership_clean"]

        # Stale frame must be rejected after an action executes.
        stale = gateway.koyori_computer_use_act(sid, obs0["frame_id"], "key_sequence", keys=["6"])
        assert not stale["ok"] and stale["error_code"] == "COMPUTER_USE_OBSERVATION_REQUIRED"

        obs1 = gateway.koyori_computer_use_observe(sid)
        assert obs1["ok"] and obs1["foreground_window_ref"] == "window:65"
        calc_win = next(w for w in obs1["windows"] if w["window_ref"] == "window:65")
        x, y, w, h = calc_win["client_rect"]
        ox, oy, rw, rh = obs1["capture_region"]
        step2 = gateway.koyori_computer_use_act(
            sid, obs1["frame_id"], "click",
            point={"space": "normalized", "x": (x + w / 2 - ox) / rw, "y": (y + h / 2 - oy) / rh},
        )
        assert step2["ok"] and step2["real_input"] and step2["unique_runner"] and not step2["second_runner"]

        obs2 = gateway.koyori_computer_use_observe(sid)
        # Sensitive high-impact shortcut must never self-confirm via external MCP.
        sensitive = gateway.koyori_computer_use_act(sid, obs2["frame_id"], "hotkey", keys=["alt", "f4"])
        assert not sensitive["ok"] and sensitive["error_code"] == "COMPUTER_USE_SENSITIVE_ACTION_REQUIRES_LOCAL_CONFIRMATION"

        step3 = gateway.koyori_computer_use_act(sid, obs2["frame_id"], "key_sequence", keys=["esc", "6", "*", "7", "enter"])
        assert step3["ok"] and desktop.calc == "42"

        obs3 = gateway.koyori_computer_use_observe(sid)
        step4 = gateway.koyori_computer_use_act(sid, obs3["frame_id"], "ocr_read", expected_text="42")
        assert step4["ok"] and step4["ocr"]["text"] == "42"

        step5 = gateway.koyori_computer_use_act(sid, obs3["frame_id"], "focus_window", window_ref="window:ca")
        assert step5["ok"]
        obs4 = gateway.koyori_computer_use_observe(sid)
        step6 = gateway.koyori_computer_use_act(sid, obs4["frame_id"], "type_text", text="结果 42")
        assert step6["ok"] and desktop.note == "结果 42"
        runs = gateway.koyori_inspect_recent_runs(limit=5)["runs"]
        assert any(row["kind"] == "computer_use" and row["ok"] for row in runs)

        last_frame = gateway.koyori_computer_use_observe(sid, include_image=False)
        failed = gateway.koyori_computer_use_act(
            sid, last_frame["frame_id"], "ocr_read", expected_text="missing text",
        )
        assert not failed["ok"]
        receipt = dict(gateway._cu_loop.application.snapshot(failed["run_id"]).receipt_summary)
        assert dict(receipt["failure_provenance"])["node_detail"] == 'expected="missing text" actual="结果 42"'
        target = gateway.examples_root / "review-replay.blueprint_v2.json"
        current = gateway.koyori_export_computer_use_blueprint(
            sid, str(target), "Verified sequence", targeting_mode="geometry",
        )
        assert current["ok"] and not target.exists()
        assert [row["run_id"] for row in current["step_evidence"]] == [
            row["run_id"] for row in (step1, step2, step3, step4, step5, step6)
        ]
        assert [row["frame_id"] for row in current["step_evidence"]] == [
            row["frame_id"] for row in (obs0, obs1, obs2, obs3, obs3, obs4)
        ]
        assert all(row["verified"] and row["terminal_input_release_confirmed"] for row in current["step_evidence"])

        loop = gateway._cu_loop
        blueprints = sorted(loop.output_dir.glob("step_*.blueprint_v2.json"))
        assert len(blueprints) == 7
        for blueprint in blueprints:
            assert not guard_blueprint_file(blueprint).issues, blueprint
        stopped = gateway.koyori_computer_use_stop(sid, reason="completed")
        assert stopped["ok"] and stopped["stopped"] and stopped["ownership_clean"]
        recent = gateway.koyori_export_computer_use_blueprint(target_blueprint_path=str(target), targeting_mode="geometry")
        assert recent["ok"] and recent["step_evidence"] == current["step_evidence"] and not target.exists()

        # Replay also enumerates a titleless top-level window from Notepad's PID.
        notepad = desktop.windows[202]
        desktop.windows[303] = replace(desktop.make_window(303, 1450, "Notepad.exe", 96),
                                       process_id=notepad.process_id, title="")
        enumerate_windows = desktop.list_windows
        monkeypatch.setattr(desktop, "list_windows", lambda *, include_noise=False: [
            window for window in enumerate_windows(include_noise=include_noise)
            if include_noise or window.title
        ])
        gateway.patch_store.mark_status(current["proposal_id"], "applied")
        selectors = [node.params["value"]["target"] for node in load_blueprint_v2(target).nodes
                     if node.id.endswith("_goal") and node.params["value"]["target"]["process_name"] == "Notepad.exe"]
        assert selectors and all(selector["title_contains"] == notepad.title for selector in selectors)
        desktop.foreground = None
        desktop.calc = desktop.note = ""
        replay = desktop.run(loop.application, target)
        assert replay.receipt.ok and replay.receipt.unique_runner and not replay.second_runner, replay.receipt.error
        assert desktop.calc == "42" and desktop.note == "结果 42"

    finally:
        gateway.close()


def test_recognition_export_reviews_assets_and_waits_for_moved_control(tmp_path, monkeypatch, shell, app):
    desktop = CrossAppDesktop(monkeypatch, left=True)
    desktop.foreground = 101
    left, top, _, _ = desktop.windows[101].client_rect.to_xywh()
    x, y = left + 1, top + 80
    reference = np.random.default_rng(4).integers(0, 256, size=(49, 49, 4), dtype=np.uint8)
    reference[:, :, 3] = 255
    grab = desktop.grab
    marker = [x, 0]

    def draw_control(monitor):
        frame = grab(monitor)
        if marker[0] is not None and len(desktop.grabs) >= marker[1]:
            pixels = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4).copy()
            patch_x, cy = marker[0] - 1 - monitor["left"], y - monitor["top"]
            pixels[cy - 24:cy + 25, patch_x:patch_x + 49] = reference
            frame.bgra = pixels.tobytes()
        return frame

    monkeypatch.setattr(desktop, "grab", draw_control)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
        ))
        sid = gateway.koyori_computer_use_start("locate the control")["session_id"]
        for action, fields in (
            ("click", {"point": {"space": "screen", "x": x, "y": y}}),
            ("wait", {"duration_ms": 120}),
            ("ocr_read", {"expected_text": "0"}),
        ):
            observation = gateway.koyori_computer_use_observe(
                sid, crop_window_ref="window:65", coordinate_grid=True, max_image_dimension=320,
            )
            assert observation["ok"]
            assert observation["image_scale"] == {
                axis: size / pixels
                for axis, size, pixels in zip("xy", observation["view_region"][2:], observation["image_size"])
            }
            assert observation["image_scale"]["x"] > 1
            step = gateway.koyori_computer_use_act(sid, observation["frame_id"], action, **fields)
            assert step["ok"], step
        host = gateway._cu_loop.application
        gateway.koyori_computer_use_stop(sid)

        target = gateway.examples_root / "recognition.blueprint_v2.json"
        for options, code in (
            ({"template_threshold": .69}, "TEMPLATE_THRESHOLD_INVALID"),
            ({"template_threshold": 1.0}, "TEMPLATE_THRESHOLD_INVALID"),
            ({"template_threshold": float("nan")}, "TEMPLATE_THRESHOLD_INVALID"),
            ({"step_settle_ms": -1}, "STEP_SETTLE_MS_INVALID"),
            ({"step_settle_ms": 5001}, "STEP_SETTLE_MS_INVALID"),
            ({"step_settle_ms": 0.5}, "STEP_SETTLE_MS_INVALID"),
        ):
            with pytest.raises(KoyoriMcpGatewayError, match=code):
                gateway.koyori_export_computer_use_blueprint(sid, str(target), **options)
        assert not gateway.patch_store.list_pending()
        proposed = gateway.koyori_export_computer_use_blueprint(
            sid, str(target), template_threshold=.83, step_settle_ms=180,
        )
        assert proposed["ok"], proposed
        record = gateway.patch_store.get_proposal(proposed["proposal_id"])
        relative, = record["template_assets"]
        template = target.parent / relative
        assert not target.exists() and not template.parent.exists()
        refused = gateway.koyori_export_computer_use_blueprint(
            sid, str(target.with_name("refused.blueprint_v2.json")),
        )
        gateway.patch_store.mark_status(refused["proposal_id"], "rejected")
        assert not template.parent.exists()

        collision = target.with_name("occupied.blueprint_v2.json")
        queued = gateway.koyori_export_computer_use_blueprint(sid, str(collision))
        occupied, = gateway.patch_store.get_proposal(queued["proposal_id"])["template_assets"]
        occupied_path = target.parent / occupied
        occupied_path.parent.mkdir()
        occupied_path.write_bytes(b"user content")
        with pytest.raises(FileExistsError):
            gateway.patch_store.mark_status(queued["proposal_id"], "applied")
        assert not collision.exists() and occupied_path.read_bytes() == b"user content"
        gateway.patch_store.mark_status(queued["proposal_id"], "rejected")

        shell._blueprint_patch_store = gateway.patch_store
        monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, _label, choices, **_: (choices[0], True))
        shell._review_new_blueprint_proposals()
        review = next(view for view in shell.findChildren(QPlainTextEdit) if "随蓝图保存 1 张模板" in view.toPlainText())
        next(button for button in review.window().findChildren(QPushButton)
             if button.text() == "确认保存新蓝图").click()
        app.processEvents()
        assert shell.project_path == target and not guard_blueprint_file(target).issues
        with Image.open(template) as image:
            np.testing.assert_array_equal(np.array(image), reference[:, :, (2, 1, 0)])

        project = load_blueprint_v2(target)
        nodes = {node.spec: node for node in project.nodes}
        assert nodes["vision.wait_template_match"].params["timeout"] == 5.0
        assert nodes["vision.wait_template_match"].params["threshold"] == .83
        template_resource, = [resource for resource in project.resources if resource.resource_type == "template_image"]
        assert template_resource.value["threshold"] == .83
        assert nodes["target.from_recognition"].params["require_match"] is True
        assert {node.id: node.params["seconds"] for node in project.nodes if node.spec == "core.wait"} == {
            "step_002_settle": .18, "step_002_wait": .12, "step_003_settle": .18,
        }
        assert _authored_replay_requirements(target, project.project_capability_exports[0].capability_id)
        assert nodes["vision.ocr_read"].params["expected_text"] == "0"
        assert nodes["vision.ocr_read"].params["match_mode"] == "contains"

        desktop.events.clear()
        marker[:] = [x + 80, len(desktop.grabs) + 3]
        replay = host.run(CanonicalApplicationRunRequest(
            target, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
        ), services=desktop.services())
        issued = replay.result.input_results.get("step_001_action", {})
        target_metadata = replay.result.action_targets["step_001_recognized_target"]["metadata"]
        assert replay.receipt.ok and replay.receipt.unique_runner, (
            issued.get("metadata", {}).get("output_dispatch_final_admission", {}).get("reason"),
            target_metadata["source_frame_manifest"].get("metadata", {}).get("target_handoff_client_rect"),
        )
        assert ("move", x + 80, y) in desktop.events and ("move", x, y) not in desktop.events
        assert [event.node_id for event in replay.result.trace if event.op == "wait"] == [
            "step_002_settle", "step_002_wait", "step_003_settle",
        ]
        assert replay.result.run_elapsed_ms >= 480
        assert replay.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]

        desktop.events.clear()
        marker[0] = None
        missing = desktop.run(host, target)
        assert not missing.receipt.ok and missing.receipt.failure_provenance["node_id"] == "step_001_wait_template"
        assert not any(event[0] in {"move", "down"} for event in desktop.events)
        assert host.physical_hid_input_ownership.clean
    finally:
        gateway.close()


@pytest.mark.parametrize("same_surroundings", [False, True])
def test_recognition_export_widens_ambiguous_crops_and_review_warns_if_needed(
    tmp_path, monkeypatch, app, same_surroundings,
):
    desktop = CrossAppDesktop(monkeypatch, left=True)
    desktop.foreground = 101
    left, top, width, _ = desktop.windows[101].client_rect.to_xywh()
    top += 30
    x, y = left + 26, top + 44  # The 89px crop clamps at the client area's left edge.
    context = np.random.default_rng(21).integers(0, 256, (89, 89, 4), dtype=np.uint8)
    context[:, :, 3] = 255
    grab = desktop.grab

    def draw_controls(monitor):
        frame = grab(monitor)
        pixels = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4).copy()
        start_x, start_y = left - monitor["left"], top - monitor["top"]
        pixels[start_y:start_y + 89, start_x:start_x + 89] = context
        second = start_x + 180
        if same_surroundings:
            pixels[start_y:start_y + 89, second:second + 89] = context
        else:
            pixels[start_y + 20:start_y + 69, second + 2:second + 51] = context[20:69, 2:51]
        # An identical patch in the desktop capture but outside the client must be ignored.
        outside = start_x + width + 20
        pixels[start_y:start_y + 89, outside:outside + 89] = context
        frame.bgra = pixels.tobytes()
        return frame

    monkeypatch.setattr(desktop, "grab", draw_controls)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
        ))
        session = gateway.koyori_computer_use_start("recognize the correct button")["session_id"]
        observation = gateway.koyori_computer_use_observe(session, include_image=False)
        step = gateway.koyori_computer_use_act(
            session, observation["frame_id"], "click", point={"space": "screen", "x": x, "y": y},
        )
        assert step["ok"], step
        assert gateway.koyori_computer_use_stop(session)["ok"]
        captures = len(desktop.grabs)
        path = gateway.examples_root / "duplicate-controls.blueprint_v2.json"
        proposed = gateway.koyori_export_computer_use_blueprint(session, str(path))
        assert proposed["ok"] and len(desktop.grabs) == captures
        record = gateway.patch_store.get_proposal(proposed["proposal_id"])
        evidence, = record["step_evidence"]
        assert evidence["verified"] and evidence["frame_id"] == observation["frame_id"]
        assert evidence["terminal_input_release_confirmed"]
        if same_surroundings:
            assert evidence["template_warning"] == "TEMPLATE_MATCH_AMBIGUOUS"
            assert evidence["template_ambiguous_count"] == 2
        else:
            assert "template_warning" not in evidence
        relative, = record["template_assets"]
        template_path = path.parent / relative
        assert not path.exists() and not template_path.parent.exists()
        with Image.open(BytesIO(b64decode(record["template_assets"][relative]))) as image:
            assert image.size == (89, 89)
            np.testing.assert_array_equal(np.array(image), context[:, :, (2, 1, 0)])

        dialog = HomeBlueprintProposalsDialog(gateway.patch_store, lambda _path: None)
        try:
            dialog.review_button.click()
            review = dialog.findChild(QDialog)
            text = review.findChild(QPlainTextEdit).toPlainText()
            assert ("⚠️ 第 1 步检测到 2 个相似候选，建议限定搜索区域" in text) is same_surroundings
            next(button for button in review.findChildren(QPushButton)
                 if button.text() == "确认保存新蓝图").click()
            app.processEvents()
            assert path.is_file() and template_path.is_file()
            assert not guard_blueprint_file(path).issues
            params = load_blueprint_v2(path).node_map()["step_001_recognized_target"].params
            assert (params["offset_x"], params["offset_y"]) == (26 - 44, 0)
        finally:
            dialog.close()
    finally:
        gateway.close()


def test_external_computer_use_revocation_human_takeover_and_bound_window(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    listeners = []

    class FakeActivity:
        def __init__(self, *, on_physical_activity):
            self.cb = on_physical_activity
            self.closed = False
            listeners.append(self)

        def start(self):
            return None

        def wait_for_idle_handoff(self, _wait):
            return True

        def close(self):
            self.closed = True

    bound_snapshot = {
        "ok": True,
        "result": {
            "status": "BOUND",
            "runtime_resolution_blocked": False,
            "runtime_lease": {
                "runtime_hwnd": 101,
                "process_executable": r"C:\Windows\System32\ApplicationFrameHost.exe",
            },
        },
    }

    class FakeResident:
        def request(self, op):
            if op == CONTROL_WINDOW_TARGET_SNAPSHOT:
                return bound_snapshot
            return {"ok": True, "result": {}}

    gateway, state_dir = _make_gateway(
        tmp_path, desktop, activity_factory=FakeActivity, resident_client_factory=FakeResident,
    )
    try:
        grant = create_external_computer_use_grant(
            confirmed_real_input=True,
            use_resident_bound_window=True,
        )
        save_external_computer_use_grant(state_dir, grant)
        started = gateway.koyori_computer_use_start("bound window play")
        sid = started["session_id"]
        obs = gateway.koyori_computer_use_observe(sid)
        assert obs["ok"]
        # Bound window (101) is eligible; Notepad (202) is NOT eligible.
        elig = {w["window_ref"]: w["eligible"] for w in obs["windows"]}
        assert elig["window:65"] is True and elig["window:ca"] is False

        ok_step = gateway.koyori_computer_use_act(sid, obs["frame_id"], "key_sequence", keys=["6"])
        assert ok_step["ok"] and len(listeners) == 1

        # Simulate physical human mouse/keyboard takeover!
        listeners[0].cb("mouse")
        obs_after_takeover = gateway.koyori_computer_use_observe(sid)
        assert not obs_after_takeover["ok"] and obs_after_takeover["error_code"] == "COMPUTER_USE_HUMAN_TAKEOVER"
        assert obs_after_takeover["human_takeover"] is True
        assert listeners[0].closed is True

        # Start a fresh session, then revoke local grant mid-session.
        started2 = gateway.koyori_computer_use_start("second session")
        sid2 = started2["session_id"]
        obs2 = gateway.koyori_computer_use_observe(sid2)
        assert obs2["ok"]
        assert revoke_external_computer_use_grant(state_dir) is True
        revoked_act = gateway.koyori_computer_use_act(sid2, obs2["frame_id"], "key_sequence", keys=["7"])
        assert not revoked_act["ok"] and revoked_act["error_code"] == "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"
    finally:
        gateway.close()


def test_external_crop_keeps_full_evidence_and_maps_pointer_actions(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch, left=True)
    desktop.foreground = 101
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
        ))
        sid = gateway.koyori_computer_use_start("use calculator in a cropped view")["session_id"]
        clip = gateway.koyori_computer_use_observe(
            sid, crop_window_ref="window:65", image_format="png", max_image_dimension=800,
        )
        assert clip["ok"] and clip["cropped"] and clip["capture_region"] == [-2560, 0, 5120, 480]
        expected = list(desktop.windows[101].client_rect.to_xywh())
        assert clip["view_region"] == expected and clip["image_size"] == expected[2:]
        assert clip["image_scale"] == {"x": 1.0, "y": 1.0}
        with Image.open(BytesIO(b64decode(clip["_mcp_image"]["data_base64"]))) as image:
            assert list(image.size) == expected[2:]
        evidence, = gateway._cu_loop.output_dir.glob("*.png")
        with Image.open(evidence) as image:
            assert image.size == (5120, 480)

        rect = dict(zip(("x", "y", "width", "height"), (*expected[:2], 48, 36)))
        saved = gateway.koyori_crop_observation_template(sid, clip["frame_id"], rect, "examples/templates/button.png")
        assert saved == {"ok": True, "real_input": False, "root": "examples",
                         "relative_path": "templates/button.png", "width": 48, "height": 36}
        template = gateway.examples_root / saved["relative_path"]
        with Image.open(evidence) as original, Image.open(template) as cropped:
            left = rect["x"] + 2560
            top = rect["y"]
            assert cropped.tobytes() == original.crop((left, top, left + 48, top + 36)).tobytes()
        for code, crop, path in (
            ("COMPUTER_USE_TEMPLATE_TARGET_EXISTS", rect, "examples/templates/button.png"),
            ("MCP_PATH_OUTSIDE_ALLOWED_ROOTS", rect, "../escaped.png"),
            ("COMPUTER_USE_CROP_OUTSIDE_CAPTURE", {**rect, "x": -2561}, "examples/outside.png"),
        ):
            with pytest.raises(KoyoriMcpGatewayError, match=code):
                gateway.koyori_crop_observation_template(sid, clip["frame_id"], crop, path)
        assert not (gateway.examples_root / "outside.png").exists()

        cases = [
            ({"crop_window_ref": "window:ca"}, "COMPUTER_USE_CROP_WINDOW_NOT_ELIGIBLE"),
            ({"crop_rect": {"x": -2561, "y": 0, "width": 30, "height": 20}}, "COMPUTER_USE_CROP_OUTSIDE_CAPTURE"),
            ({"crop_rect": {"x": 0, "y": 0, "width": 0, "height": 20}}, "COMPUTER_USE_CROP_RECT_INVALID"),
            ({"crop_window_ref": "window:65", "crop_rect": {"x": 0, "y": 0, "width": 1, "height": 1}},
             "COMPUTER_USE_CROP_SELECTOR_INVALID"),
        ]
        for options, code in cases:
            assert gateway.koyori_computer_use_observe(sid, **options)["error_code"] == code

        x, y, w, h = expected
        point = {"space": "normalized", "x": .25, "y": .5}
        events = list(desktop.events)
        invalid = gateway.koyori_computer_use_act(sid, clip["frame_id"], "click", point=point, observe_after_ms=3001)
        assert invalid["error_code"] == "COMPUTER_USE_OBSERVE_AFTER_INVALID"
        assert desktop.events == events
        step = gateway.koyori_computer_use_act(
            sid, clip["frame_id"], "click", point=point, observe_after_ms=0,
            crop_window_ref="window:65", include_image=False,
        )
        assert step["ok"] and step["unique_runner"] and step["terminal_input_release_confirmed"]
        assert ("move", x + int(.25 * w), y + int(.5 * h)) in desktop.events
        post = step["post_observation"]
        assert post["frame_id"] != clip["frame_id"] and post["view_region"] == expected
        assert "_mcp_image" not in step
        stale = gateway.koyori_computer_use_act(sid, clip["frame_id"], "click", point=point)
        assert stale["error_code"] == "COMPUTER_USE_FRAME_NOT_CURRENT"
        drag = gateway.koyori_computer_use_act(
            sid, post["frame_id"], "drag",
            start={"space": "normalized", "x": .1, "y": .2},
            end={"space": "normalized", "x": .75, "y": .8},
            duration_ms=100, observe_after_ms=0, coordinate_grid=False, image_format="png",
            crop_rect={"x": x - 30, "y": y - 20, "width": 100, "height": 80},
        )
        assert drag["ok"] and drag["ownership_clean"] and drag["post_observation"]["cropped"]
        assert ("move", x + int(.1 * w), y + int(.2 * h)) in desktop.events
        assert ("move", x + int(.75 * w), y + int(.8 * h)) in desktop.events
        with Image.open(BytesIO(b64decode(drag["_mcp_image"]["data_base64"]))) as image:
            assert image.size == (100, 80)
            assert image.getpixel((30, 20)) == (101, 0, 0) and image.getpixel((29, 19)) == (0, 0, 0)
        absolute = gateway.koyori_computer_use_act(
            sid, drag["post_observation"]["frame_id"], "click", point={"space": "screen", "x": x + 90, "y": y + 40},
        )
        assert absolute["ok"] and ("move", x + 90, y + 40) in desktop.events
    finally:
        gateway.close()


@pytest.mark.parametrize(("interrupt", "reason"), [
    ("takeover", "COMPUTER_USE_HUMAN_TAKEOVER"),
    ("revoke", "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"),
    ("stop", "COMPUTER_USE_SESSION_NOT_RUNNING"),
])
def test_post_observation_is_interrupted_without_recapture(tmp_path, monkeypatch, interrupt, reason):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    listeners = []

    class Activity:
        def __init__(self, *, on_physical_activity):
            listeners.append(on_physical_activity)

        def start(self):
            pass

        def wait_for_idle_handoff(self, wait):
            return not wait(0)

        def close(self):
            pass

    gateway, state_dir = _make_gateway(tmp_path, desktop, activity_factory=Activity)
    waiting = Event()
    receipts = []
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
        ))
        sid = gateway.koyori_computer_use_start("interruption during observation delay")["session_id"]
        first = gateway.koyori_computer_use_observe(sid, include_image=False)
        loop = gateway._cu_loop
        wait = loop.session.cancellation_event.wait

        def at_delay(*args):
            if loop.results:
                waiting.set()
            return wait(*args)

        monkeypatch.setattr(loop.session.cancellation_event, "wait", at_delay)
        worker = Thread(target=lambda: receipts.append(gateway.koyori_computer_use_act(
            sid, first["frame_id"], "key_sequence", keys=["6"], observe_after_ms=3000,
        )))
        worker.start()
        try:
            assert waiting.wait(5)
            grabs = len(desktop.grabs)
            if interrupt == "takeover":
                listeners[0]("mouse")
            elif interrupt == "revoke":
                assert revoke_external_computer_use_grant(state_dir)
            else:
                assert gateway.koyori_computer_use_stop(sid)["stopped"]
            worker.join(1.5)
            assert not worker.is_alive() and len(desktop.grabs) == grabs
            receipt, = receipts
            assert receipt["ok"] and receipt["terminal_input_release_confirmed"] and receipt["ownership_clean"]
            assert receipt["post_observation_error"] == reason
            assert "post_observation" not in receipt and "_mcp_image" not in receipt
        finally:
            loop.cancel()
            worker.join(5)
    finally:
        gateway.close()


def test_real_stdio_mcp_observe_returns_mcp_image_content(tmp_path):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    import mcp.types as mcp_types

    workspace = tmp_path / "workspace"
    (workspace / "examples").mkdir(parents=True)
    state_dir = workspace / "resident_state"
    grant = create_external_computer_use_grant(
        confirmed_real_input=False,
        any_visible_window=True,
        coordinate_grid_overlay=True,
    )
    save_external_computer_use_grant(state_dir, grant)

    config = koyori_mcp_server_client_config(ROOT)
    server = config["mcpServers"]["koyori"]
    args = [*server["args"][:-1], str(workspace)]
    env = {
        **os.environ,
        "AUTOMATION_STUDIO_RESIDENT_STATE_DIR": str(state_dir),
        "LOCALAPPDATA": str(tmp_path / "localappdata"),
    }

    async def exercise():
        params = StdioServerParameters(command=sys.executable, args=args, cwd=str(ROOT), env=env)
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tool_specs = (await session.list_tools()).tools
                tools = {tool.name for tool in tool_specs}
                act_schema = next(tool.model_dump(by_alias=True)["inputSchema"] for tool in tool_specs
                                  if tool.name == "koyori_computer_use_act")
                assert {"key", "hold_ms"} <= act_schema["properties"].keys()
                assert {
                    "koyori_computer_use_status", "koyori_computer_use_start",
                    "koyori_computer_use_observe", "koyori_computer_use_act", "koyori_computer_use_stop",
                } <= tools

                status = await session.call_tool("koyori_computer_use_status", {})
                assert status.structured_content["authorized"] is True
                assert status.structured_content["real_input_authorized"] is False

                started = await session.call_tool("koyori_computer_use_start", {"goal": "stdio observe image test"})
                assert started.structured_content["ok"] is True
                sid = started.structured_content["session_id"]

                observed = await session.call_tool("koyori_computer_use_observe", {
                    "session_id": sid, "include_image": True, "max_image_dimension": 800,
                })
                assert observed.structured_content["ok"] is True
                assert "_mcp_image" not in observed.structured_content
                assert observed.structured_content["frame_id"]
                image_blocks = [block for block in observed.content if isinstance(block, mcp_types.ImageContent)]
                assert len(image_blocks) == 1
                mime = getattr(image_blocks[0], "mime_type", None) or getattr(image_blocks[0], "mimeType", None)
                assert mime == "image/jpeg"
                assert b64decode(image_blocks[0].data).startswith(b"\xff\xd8")

                x, y, width, height = observed.structured_content["capture_region"]
                crop = {"x": x, "y": y, "width": min(width, 180), "height": min(height, 120)}
                step = await session.call_tool("koyori_computer_use_act", {
                    "session_id": sid, "frame_id": observed.structured_content["frame_id"],
                    "action": "wait", "duration_ms": 1, "observe_after_ms": 0,
                    "image_format": "png", "crop_rect": crop, "coordinate_grid": False,
                })
                assert step.structured_content["ok"] and not step.structured_content["real_input"]
                post = step.structured_content["post_observation"]
                assert post["frame_id"] != observed.structured_content["frame_id"]
                assert post["view_region"] == list(crop.values()) and post["windows"] is not None
                assert post["image_scale"] == {"x": 1.0, "y": 1.0}
                image, = [block for block in step.content if isinstance(block, mcp_types.ImageContent)]
                assert (getattr(image, "mime_type", None) or image.mimeType) == "image/png"
                with Image.open(BytesIO(b64decode(image.data))) as decoded:
                    assert decoded.size == (crop["width"], crop["height"])
                saved = await session.call_tool("koyori_crop_observation_template", {
                    "session_id": sid, "frame_id": post["frame_id"], "rect": crop,
                    "target_path": "examples/stdio-template.png",
                })
                assert saved.structured_content["ok"] is True
                assert (workspace / "examples" / "stdio-template.png").is_file()

                stopped = await session.call_tool("koyori_computer_use_stop", {"session_id": sid})
                assert stopped.structured_content["stopped"] is True

    asyncio.run(exercise())


def test_external_computer_use_grant_dialog_saves_and_revokes(app, tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    state_dir = tmp_path / "resident_state"
    dialog = ExternalComputerUseGrantDialog(state_dir=state_dir, capture=desktop.screen, windows=desktop)
    try:
        assert "未授权" in dialog.grant_status.text()
        dialog.any_window.setChecked(True)
        dialog.confirm_real_input.setChecked(True)
        dialog.ttl_minutes.setValue(45)
        dialog.grant_button.click()
        grant, reason = load_active_external_computer_use_grant(state_dir)
        assert grant is not None and not reason
        assert grant.confirmed_real_input is True and grant.any_visible_window is True
        assert "允许真实键鼠操作" in dialog.grant_status.text()

        dialog.revoke_button.click()
        revoked_grant, revoked_reason = load_active_external_computer_use_grant(state_dir)
        assert revoked_grant is None and revoked_reason == "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"
    finally:
        dialog.close()


def test_home_system_card_projects_and_revokes_local_grant(app, tmp_path, monkeypatch):
    state_dir = tmp_path / "resident_state"
    desktop = CrossAppDesktop(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home-local"))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda _self: {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *_args: None)
    monkeypatch.setattr(mcp_registry_dialog, "ScreenMssHeadlessCaptureProvider", lambda: desktop.screen)
    monkeypatch.setattr(mcp_registry_dialog, "WindowService", lambda: desktop)
    trays = set(app.findChildren(QSystemTrayIcon))
    previous = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet(), app.palette()
    homes = []

    def authorize(dialog):
        assert dialog.state_dir == state_dir
        dialog.any_window.setChecked(True)
        dialog.confirm_real_input.setChecked(True)
        dialog.ttl_minutes.setValue(15)
        dialog.grant_button.click()

    def exercise(_app):
        home = next(widget for widget in app.topLevelWidgets()
                    if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        homes.append(home)
        home.home_nav_buttons["companion"].click()
        companion = home.companion_host.panel
        home.resize(1120, 660)
        app.processEvents()
        initial_chat_height = companion.chat_history.height()
        home.resize(1120, 1100)
        app.processEvents()
        card = companion.parentWidget()
        assert home.home_scroll.viewport().height() - card.height() <= 16
        assert companion.chat_history.height() >= initial_chat_height + 120
        chat_scroll = companion.tabs.widget(0)
        assert chat_scroll.verticalScrollBar().maximum() == 0
        assert companion.reminder_list.height() >= 100 and companion.reminder_cancel.isVisible()
        assert not home.external_grant_status.isVisible()
        home.home_nav_buttons["system"].click()
        assert home.external_grant_status.isVisible() and "未授权" in home.external_grant_status.text()
        assert not home.external_grant_revoke.isEnabled()
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=False, any_visible_window=True, ttl_minutes=20,
        ))
        home.refresh_external_computer_use_grant()
        assert "仅观察" in home.external_grant_status.text() and "20 分钟" in home.external_grant_status.text()

        home.findChild(QPushButton, "KoyoriHomeExternalGrantButton").click()
        assert "含真实键鼠输入" in home.external_grant_status.text() and "15 分钟" in home.external_grant_status.text()
        assert home.external_grant_revoke.isEnabled()
        home.external_grant_revoke.click()
        assert load_active_external_computer_use_grant(state_dir)[1] == "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"
        assert "未授权" in home.external_grant_status.text() and not home.external_grant_revoke.isEnabled()
        return 0

    monkeypatch.setattr(ExternalComputerUseGrantDialog, "exec", authorize)
    monkeypatch.setattr(QApplication, "exec", exercise)
    args = koyori_desktop_shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(state_dir), "--no-autostart-resident",
    ])
    try:
        assert koyori_desktop_shell.run_desktop_shell(args) == 0
    finally:
        for home in homes:
            home._status_refresh_lifetime.close()
            home.hide()
            home.deleteLater()
        for tray in set(app.findChildren(QSystemTrayIcon)) - trays:
            tray.hide()
            tray.deleteLater()
        app.processEvents()
        app.setApplicationName(previous[0])
        app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2])
        app.setStyleSheet(previous[3])
        app.setPalette(previous[4])


@pytest.mark.parametrize("pointer_mode", ["set_cursor_pos", "win32_sendinput", "win32_sendinput_relative"])
def test_pointer_placement_failure_before_button_down_does_not_quarantine(tmp_path, monkeypatch, pointer_mode):
    from automation_studio.services import input_service

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    try:
        grant = create_external_computer_use_grant(
            confirmed_real_input=True,
            window_rules=[{"process": "ApplicationFrameHost.exe"}],
            pointer_mode=pointer_mode,
        )
        save_external_computer_use_grant(state_dir, grant)
        started = gateway.koyori_computer_use_start("pointer failure recovery check")
        assert started["ok"]
        sid = started["session_id"]

        obs = gateway.koyori_computer_use_observe(sid)
        assert obs["ok"]
        calc = next(w for w in obs["windows"] if w["window_ref"] == "window:65")
        x, y, w, h = calc["client_rect"]
        ox, oy, rw, rh = obs["capture_region"]

        # Exercise the real checked-mouse path where pointer placement fails before any button down.
        called = {"pointer": False}

        def blocked_pointer(_px, _py, **kwargs):
            called["pointer"] = True
            if kwargs:
                assert kwargs["relative"] is (pointer_mode == "win32_sendinput_relative")
            raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED")

        monkeypatch.setattr(input_service, "_move_windows_physical_pointer", blocked_pointer)
        monkeypatch.setattr(input_service, "_move_windows_sendinput_pointer", blocked_pointer)
        monkeypatch.setattr(input_service, "_send_windows_mouse_buttons",
                            lambda *_args: pytest.fail("pointer failure must not issue a button packet"))

        failed = gateway.koyori_computer_use_act(
            sid, obs["frame_id"], "click",
            point={"space": "normalized", "x": (x + w / 2 - ox) / rw, "y": (y + h / 2 - oy) / rh},
            observe_after_ms=0,
        )
        assert called["pointer"] is True
        assert not failed["ok"] and "EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED" in failed["error_code"]
        assert failed["process_elevated"] is gateway.koyori_computer_use_status()["process_elevated"]
        assert "管理员身份" in failed["permission_hint"]
        assert failed["terminal_input_release_confirmed"] is True
        assert failed["cleanup_complete"] is True
        assert failed["ownership_clean"] is True
        assert "post_observation" not in failed
        assert not gateway._cu_loop.application.application_safety_snapshot()["quarantined"]

        # Subsequent observe and keyboard action still succeed with zero lockup.
        obs2 = gateway.koyori_computer_use_observe(sid)
        assert obs2["ok"]
        kb = gateway.koyori_computer_use_act(sid, obs2["frame_id"], "key_sequence", keys=["6"])
        assert kb["ok"] and desktop.calc == "6"
    finally:
        gateway.close()


def test_move_windows_physical_pointer_reports_uipi_denied_on_error_5(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from automation_studio.services import input_service

    err_state = {"code": 5}

    class FakeUser32:
        def SetPhysicalCursorPos(self, _x, _y):
            return 0

        def GetPhysicalCursorPos(self, _pt):
            return 1

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_kw: FakeUser32())
    monkeypatch.setattr(ctypes, "set_last_error", lambda _c: None)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: err_state["code"])

    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED"):
        input_service._move_windows_physical_pointer(100, 100)

    err_state["code"] = 1400
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED"):
        input_service._move_windows_physical_pointer(100, 100)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 mouse INPUT packet")
def test_sendinput_pointer_maps_virtual_desktop_and_checks_receipt(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from automation_studio.services import input_service

    bounds = {76: -2560, 77: -480, 78: 4480, 79: 1920}
    events, position = [], [0, 0]
    result, last_error, bias = 1, 0, 0

    def send(count, ptr, size):
        packet = ptr._obj
        assert count == 1 and size == ctypes.sizeof(packet) and packet.type == 0
        events.append((packet.mi.dx, packet.mi.dy, packet.mi.dwFlags))
        position[:] = (-2560 + packet.mi.dx * 4480 // 65536 + bias, -480 + packet.mi.dy * 1920 // 65536)
        return result

    def read(ptr):
        ptr._obj.x, ptr._obj.y = position
        return 1

    fake = SimpleNamespace(GetSystemMetrics=bounds.__getitem__, GetPhysicalCursorPos=read, SendInput=send)
    monkeypatch.setattr(ctypes, "WinDLL", lambda dll, *, use_last_error: fake)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error)

    def move(x, y):
        input_service._move_windows_sendinput_pointer(x, y, relative=False, check=lambda: None)

    for target in ((-2560, -480), (-1400, 320), (621, 515), (1919, 1439)):
        move(*target)
        dx, dy, flags = events[-1]
        assert 0 <= dx <= 65535 and 0 <= dy <= 65535 and flags == 0xC001
        assert tuple(position) == target
    bias = 1
    move(200, 200)
    bias = 2
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH"):
        move(200, 200)
    count = len(events)
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH"):
        move(1920, 1)
    assert len(events) == count
    result, last_error = 0, 5
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED"):
        move(200, 200)
    last_error = 87
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED"):
        move(200, 200)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 mouse INPUT packet")
def test_relative_sendinput_steps_stop_on_takeover_and_reject_nonconvergence(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from automation_studio.services import input_service

    bounds = {76: -1920, 77: 0, 78: 3840, 79: 1080}
    position, sent, checks = [0, 12], [], []
    divisor = 2

    def send(count, pointer, _size):
        move = pointer._obj.mi
        assert move.dwFlags == 1
        sent.append((move.dx, move.dy))
        position[0] += int(move.dx / divisor)
        position[1] += int(move.dy / divisor)
        return count

    def read(pointer):
        pointer._obj.x, pointer._obj.y = position
        return 1

    fake = SimpleNamespace(GetSystemMetrics=bounds.__getitem__, GetPhysicalCursorPos=read, SendInput=send)
    monkeypatch.setattr(ctypes, "WinDLL", lambda dll, *, use_last_error: fake)

    def move():
        input_service._move_windows_sendinput_pointer(
            -80, 100, relative=True, check=lambda: checks.append(len(sent)),
        )

    move()
    assert sent[0] == (-80, 88) and len(sent) < 8
    assert abs(position[0] + 80) <= 1 and abs(position[1] - 100) <= 1
    assert checks[:len(sent)] == list(range(len(sent)))

    divisor = .5
    sent.clear()
    position[:] = [0, 12]
    move()
    assert len(sent) == 2 and position == [-80, 100]

    divisor = 2
    sent.clear()
    position[:] = [0, 12]
    fake_autogui = SimpleNamespace(FAILSAFE=True, PAUSE=0.0, failSafeCheck=lambda: None)
    monkeypatch.setitem(sys.modules, "pyautogui", fake_autogui)
    monkeypatch.setattr(input_service, "_send_windows_mouse_buttons",
                        lambda *_args: pytest.fail("button dispatched after pointer takeover"))
    request = input_service.InputRequest(
        action="mouse_click", x=-80, y=100, interrupt_requested=lambda: bool(sent),
        metadata={"output_transport_settings": {"pointer_mode": "win32_sendinput_relative"}},
    )
    result = input_service.PyAutoGuiInputBackend().execute(request)
    assert not result.ok and "SUPERVISED_DESKTOP_IO_INPUT_INTERRUPTED" in result.error
    assert sent == [(-80, 88)]

    divisor = 1000
    sent.clear()
    with pytest.raises(OSError, match="EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH"):
        move()
    assert len(sent) == 8


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 SendInput pointer mode")
def test_sendinput_landing_tolerance_cannot_click_outside_admitted_client(tmp_path, monkeypatch):
    from automation_studio.services import input_service

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    gateway, state_dir = _make_gateway(tmp_path, desktop)

    def one_pixel_right(x, y, *, relative, check):
        assert not relative
        check()
        desktop.move_to(x + 1, y)
        return x + 1, y

    monkeypatch.setattr(input_service, "_move_windows_sendinput_pointer", one_pixel_right)
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
        ))
        sid = gateway.koyori_computer_use_start("confirm pointer landing scope")["session_id"]
        assert gateway.koyori_computer_use_status()["active_session"]["pointer_mode"] == "win32_sendinput"
        right = desktop.windows[101].client_rect.right

        def click(x):
            frame = gateway.koyori_computer_use_observe(sid, include_image=False)
            return gateway.koyori_computer_use_act(
                sid, frame["frame_id"], "click", point={"space": "screen", "x": x, "y": 120},
            )

        refused = click(right - 1)
        assert not refused["ok"] and "EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH" in refused["error_code"]
        assert not any(event[0] == "down" for event in desktop.events)
        assert refused["terminal_input_release_confirmed"] and refused["ownership_clean"]
        confirmed = click(right - 2)
        assert confirmed["ok"] and confirmed["terminal_input_release_confirmed"]
    finally:
        gateway.close()


def test_external_computer_use_surfaces_quarantine_instead_of_generic_failure(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    host = desktop.host()
    host.quarantine_application(reason="TERMINAL_INPUT_RELEASE_UNCONFIRMED", run_id="run_prev")
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    gateway._cu_application = host
    try:
        grant = create_external_computer_use_grant(
            confirmed_real_input=True,
            window_rules=[{"process": "ApplicationFrameHost.exe"}],
        )
        save_external_computer_use_grant(state_dir, grant)
        res = gateway.koyori_computer_use_start("should report quarantine cleanly")
        assert not res["ok"]
        assert res["error_code"] == "CANONICAL_APPLICATION_QUARANTINED"
        assert res["quarantined"] is True
        assert res["safety"]["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
    finally:
        gateway.close()


def test_external_computer_use_grant_supports_up_to_4096_turns(app, tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    dialog = ExternalComputerUseGrantDialog(state_dir=state_dir, capture=desktop.screen, windows=desktop)
    try:
        assert dialog.max_turns.maximum() == 4096
        dialog.any_window.setChecked(True)
        dialog.max_turns.setValue(4096)
        dialog.grant_button.click()
        started = gateway.koyori_computer_use_start("long repetitive session")
        assert started["ok"] is True
        assert started["max_turns"] == 4096
        assert gateway._cu_loop.session.policy.max_turns == 4096
        with pytest.raises(ValueError, match="EXTERNAL_COMPUTER_USE_GRANT_INVALID"):
            create_external_computer_use_grant(any_visible_window=True, max_turns=4097)
    finally:
        dialog.close()
        gateway.close()


def test_external_grant_dialog_restores_only_active_configuration(app, tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    without_grant = ExternalComputerUseGrantDialog(state_dir=tmp_path, capture=desktop.screen, windows=desktop)
    assert not without_grant.confirm_real_input.isChecked()
    assert without_grant.pointer_mode.currentData() == ("win32_sendinput" if sys.platform == "win32" else "set_cursor_pos")
    without_grant.close()

    grant = create_external_computer_use_grant(
        confirmed_real_input=True, ttl_minutes=17, monitor_index=2,
        window_rules=[{"process": "applicationframehost.exe", "title_contains": "计算器", "hwnd": 101,
                       "sensitive": False}],
        use_resident_bound_window=True, coordinate_grid_overlay=False, max_turns=4096,
        pointer_mode="win32_sendinput_relative" if sys.platform == "win32" else "set_cursor_pos",
    )
    save_external_computer_use_grant(tmp_path, grant)
    restored = ExternalComputerUseGrantDialog(state_dir=tmp_path, capture=desktop.screen, windows=desktop)
    assert restored.scope.currentData() == 2
    assert restored.pointer_mode.currentData() == grant.pointer_mode
    assert restored.use_bound_window.isChecked() and restored.confirm_real_input.isChecked()
    assert not restored.any_window.isChecked() and not restored.coordinate_grid.isChecked()
    assert restored.ttl_minutes.value() == 17 and restored.max_turns.value() == 4096
    assert [restored.window_list.item(i).checkState() for i in range(2)] == [
        Qt.CheckState.Checked, Qt.CheckState.Unchecked,
    ]
    restored.close()
    assert load_active_external_computer_use_grant(tmp_path)[0] == grant

    save_external_computer_use_grant(tmp_path, create_external_computer_use_grant(
        confirmed_real_input=True, any_visible_window=True,
    ))
    any_window = ExternalComputerUseGrantDialog(state_dir=tmp_path, capture=desktop.screen, windows=desktop)
    assert any_window.any_window.isChecked() and not any_window.window_list.isEnabled()
    any_window.close()
    legacy = grant.to_dict()
    del legacy["pointer_mode"]
    from automation_studio.external_computer_use_grant import ExternalComputerUseGrant
    assert ExternalComputerUseGrant.from_dict(legacy).pointer_mode == "set_cursor_pos"
    revoke_external_computer_use_grant(tmp_path)
    revoked = ExternalComputerUseGrantDialog(state_dir=tmp_path, capture=desktop.screen, windows=desktop)
    assert not revoked.confirm_real_input.isChecked() and not revoked.any_window.isChecked()
    revoked.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ScanCode transport")
def test_windows_direction_key_uses_extended_scancode_flags(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from automation_studio.services.input_service import _windows_sendinput_scancode_event

    native_events = []

    def send_input(count, pointer, size):
        event = pointer._obj
        assert count == 1 and size == ctypes.sizeof(event) and event.type == 1
        native_events.append((event.ki.wVk, event.ki.wScan, event.ki.dwFlags))
        return count

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
        user32=SimpleNamespace(MapVirtualKeyW=lambda vk, _: {0x26: 0x48}[vk], SendInput=send_input),
        kernel32=SimpleNamespace(GetLastError=lambda: 0),
    ))
    for key_up in (False, True):
        assert _windows_sendinput_scancode_event("up", key_up=key_up)["sent_count"] == 1
    assert native_events == [(0, 0x48, 0x0009), (0, 0x48, 0x000B)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ScanCode transport")
@pytest.mark.parametrize("termination", ["takeover", "release_failed", "higher_integrity"])
def test_external_scancode_through_canonical_runner(tmp_path, monkeypatch, termination):
    from automation_studio.services import input_service

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    session_activity = RecordedActivityBackend()
    gateway, state_dir = _make_gateway(
        tmp_path, desktop, activity_factory=lambda **options: Player1PhysicalActivityService(
            backend=session_activity, quiet_period_ms=0, **options,
        ),
    )
    save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
        confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
    ))
    sid = gateway.koyori_computer_use_start("exercise scan-code transport")["session_id"]

    def act(kind, **params):
        frame = gateway.koyori_computer_use_observe(sid, include_image=False)["frame_id"]
        return gateway.koyori_computer_use_act(sid, frame, kind, **params)

    def scan_events():
        return [event for event in desktop.events if event[0] in {"scan_down", "scan_up"}]

    try:
        rejected = act("key_press", key="up", hold_ms=2001)
        assert rejected["error_code"] == "COMPUTER_USE_ACTION_BOUNDS_INVALID" and not scan_events()
        assert act("hotkey", keys=["w", "shift"], hold_ms=19)["error_code"] == "HOTKEY_HOLD_MS_INVALID"
        for action, params in (
            ("key_press", {"key": "up", "hold_ms": 20}),
            ("key_sequence", {"keys": ["left", "right"]}),
            ("hotkey", {"keys": ["ctrl", "a"]}),
            ("hotkey", {"keys": ["w", "shift"], "hold_ms": 120}),
        ):
            result = act(action, **params)
            assert result["ok"] and result["run_id"], result
            assert result["unique_runner"] and result["terminal_input_release_confirmed"]
            assert result["effect_verified"] is False
        assert scan_events() == [
            ("scan_down", "up"), ("scan_up", "up"),
            ("scan_down", "left"), ("scan_up", "left"), ("scan_down", "right"), ("scan_up", "right"),
            ("scan_down", "ctrl"), ("scan_down", "a"), ("scan_up", "a"), ("scan_up", "ctrl"),
            ("scan_down", "w"), ("scan_down", "shift"), ("scan_up", "shift"), ("scan_up", "w"),
        ]
        desktop.events.clear()
        if termination == "higher_integrity":
            monkeypatch.setattr(input_service, "_validated_target_process_id_for_integrity_check",
                                lambda request: (1234, {"validated": True}))
            monkeypatch.setattr(input_service, "project_process_integrity_parity", lambda _pid: {
                "status": input_service.PARITY_TARGET_HIGHER, "host": {"integrity_name": "medium"},
                "target": {"integrity_name": "high"},
            })
            blocked = act("key_press", key="up", hold_ms=20)
            assert "PRIVILEGE_LEVEL_MISMATCH" in blocked["error_code"] and "管理员身份" in blocked["permission_hint"]
            assert blocked["terminal_input_release_confirmed"] and not scan_events()
        elif termination == "release_failed":
            desktop.fail_key_up = True
            failed = act("hotkey", keys=["w", "shift"], hold_ms=120, observe_after_ms=0)
            assert not failed["ok"] and failed["terminal_input_release_confirmed"] is False, failed
            assert gateway._cu_loop.application.application_safety_snapshot()["quarantined"]
            assert scan_events()[-2:] == [("scan_up", "shift"), ("scan_up", "w")]
            assert "post_observation" not in failed
        else:
            def send_with_takeover(key, *, key_up):
                event = desktop.scancode_key(key, key_up=key_up)
                if key == "shift" and not key_up:
                    desktop.activity.emit_physical("mouse")
                    session_activity.emit_physical("mouse")
                return event

            monkeypatch.setattr(input_service, "_windows_sendinput_scancode_event", send_with_takeover)
            interrupted = act("hotkey", keys=["w", "shift"], hold_ms=2000, observe_after_ms=0)
            assert not interrupted["ok"] and interrupted["human_takeover"], interrupted
            assert interrupted["terminal_input_release_confirmed"] and interrupted["ownership_clean"]
            assert scan_events() == [
                ("scan_down", "w"), ("scan_down", "shift"), ("scan_up", "shift"), ("scan_up", "w"),
            ]
            assert "post_observation" not in interrupted
    finally:
        gateway.close()


@pytest.mark.parametrize("takeover_phase", ["before_runtime", "activation"])
def test_external_focus_takeover_without_down_confirms_release(tmp_path, monkeypatch, takeover_phase):
    from automation_studio.services import input_service

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    activity = RecordedActivityBackend()
    gateway, state_dir = _make_gateway(
        tmp_path, desktop, activity_factory=lambda **options: Player1PhysicalActivityService(
            backend=activity, quiet_period_ms=0, **options,
        ),
    )
    save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
        confirmed_real_input=True, window_rules=[{"process": "Notepad.exe"}],
    ))
    try:
        sid = gateway.koyori_computer_use_start("focus Notepad")["session_id"]
        frame = gateway.koyori_computer_use_observe(sid, include_image=False)["frame_id"]
        loop = gateway._cu_loop
        if takeover_phase == "before_runtime":
            execute = loop.application.execute

            def takeover_before_execute(ticket, **kwargs):
                activity.emit_physical("keyboard")
                return execute(ticket, **kwargs)

            monkeypatch.setattr(loop.application, "execute", takeover_before_execute)
        else:
            def takeover_during_activation(hwnd, **kwargs):
                activity.emit_physical("mouse")
                return desktop.activate(hwnd, **kwargs)

            monkeypatch.setattr(input_service, "_activate_foreground_window_bounded", takeover_during_activation)
        result = gateway.koyori_computer_use_act(sid, frame, "focus_window", window_ref="window:ca")
        assert not result["ok"] and result["human_takeover"], result
        assert result["terminal_input_release_confirmed"] is True, result
        assert result["ownership_clean"] and not loop.application.application_safety_snapshot()["quarantined"]
        assert not any(event[0] in {"scan_down", "key_down", "down"} for event in desktop.events)
    finally:
        gateway.close()


@pytest.mark.parametrize("interruption", [None, "focus", "takeover"])
def test_external_relative_motion_packets(tmp_path, monkeypatch, interruption):
    import ctypes
    from automation_studio.services import input_service

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    activity = RecordedActivityBackend()
    gateway, state_dir = _make_gateway(
        tmp_path, desktop, activity_factory=lambda **options: Player1PhysicalActivityService(
            backend=activity, quiet_period_ms=0, **options,
        ),
    )
    save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
        confirmed_real_input=True, window_rules=[{"process": "ApplicationFrameHost.exe"}],
    ))
    packets = []
    def send(count, ptr, size):
        assert count == 1 and ctypes.sizeof(ptr._obj) == size
        packet = ptr._obj
        packets.append((packet.type, packet.mi.dx, packet.mi.dy, packet.mi.dwFlags))
        if interruption == "focus":
            desktop.foreground = 202
        if interruption == "takeover":
            activity.emit_physical("mouse")
        return 1

    # The movement backend has no cursor-position method on this Win32 substitute.
    dll = ctypes.WinDLL
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kwargs: (
        SimpleNamespace(SendInput=send) if name == "user32" else dll(name, **kwargs)
    ))
    monkeypatch.setattr(input_service, "_exact_foreground_preissue_check",
                        lambda hwnd, **_: (desktop.foreground == hwnd, "FOREGROUND_CHANGED"))
    try:
        sid = gateway.koyori_computer_use_start("turn view")["session_id"]
        frame = gateway.koyori_computer_use_observe(sid, include_image=False)["frame_id"]
        for dx, dy in ((0, 0), (2001, -40)):
            assert not gateway.koyori_computer_use_act(sid, frame, "mouse_move_relative", dx=dx, dy=dy)["ok"]
        assert not packets
        receipt = gateway.koyori_computer_use_act(sid, frame, "mouse_move_relative", dx=120, dy=-40, steps=4)
        assert receipt["ok"] is (interruption is None), receipt
        assert receipt["unique_runner"] and receipt["terminal_input_release_confirmed"]
        assert packets == [(0, 30, -10, 0x0001)] * (1 if interruption else 4)
        assert desktop.pointer is None and receipt["effect_verified"] is False
        assert not gateway._cu_loop.application.application_safety_snapshot()["quarantined"]
        if interruption is None:
            for mode in ("geometry", "recognition"):
                path = gateway.examples_root / f"relative_{mode}.blueprint_v2.json"
                proposal = gateway.koyori_export_computer_use_blueprint(sid, str(path), targeting_mode=mode)
                assert proposal["ok"] and not path.exists(), proposal
                gateway.patch_store.mark_status(proposal["proposal_id"], "applied")
                project = load_blueprint_v2(path)
                move, = (node for node in project.nodes if node.spec == "input.mouse_move_relative")
                assert move.params == {"dx": 120, "dy": -40, "steps": 4, "step_interval_ms": 8}
                assert not guard_blueprint_file(path).issues
                if mode == "recognition":
                    requirements = _authored_replay_requirements(path, project.project_capability_exports[0].capability_id)
                    assert "mouse_move_relative" in requirements["actions"]
    finally:
        gateway.close()
