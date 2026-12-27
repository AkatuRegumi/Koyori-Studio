from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import time

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Resource, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.controller_product import SupervisedSemanticPulseDriver
from automation_studio.game_control_profile import ControlBinding, GameControlProfile, default_wasd_game_control_profile
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
from automation_studio.services.input_service import InputBackend, InputService
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_canonical_ocr_window_client_product import _WindowFrameProvider, _project, _services
from tests.test_s6_1a_input_release_truth_reproduction import _lease
from tests.test_supervised_desktop_foreground_backend_contract_hotfix import (
    _ContractInputService, _failed_result, _policy, _runtime, _success_result, _window,
)


BACKEND = "bound_foreground_pyautogui"


def _profile(button="right", mode="hold"):
    return GameControlProfile("a1.controls", (ControlBinding("interact", "mouse", button, mode),))


@pytest.mark.parametrize("button,mode", [
    ("left", "hold"), ("right", "press"), ("middle", "press"),
    ("x1", "hold"), ("x2", "press"), ("wheel_up", "press"), ("wheel_down", "press"),
])
def test_mouse_profile_round_trips_with_existing_keyboard_rows(button, mode):
    legacy = default_wasd_game_control_profile()
    mixed = replace(legacy, bindings=(*legacy.bindings, ControlBinding("interact.secondary", "mouse", button, mode)))
    data = mixed.to_dict()
    assert GameControlProfile.from_dict(data).to_dict() == data
    assert data["bindings"][:-1] == legacy.to_dict()["bindings"]


@pytest.mark.parametrize("action,device,binding,mode", [
    ("interact", "gamepad", "left", "hold"),
    ("interact", "mouse", "not-a-button", "press"),
    ("interact", "mouse", "left", "toggle"),
    ("interact", "mouse", "wheel_up", "hold"),
    ("move_left", "mouse", "left", "hold"),
])
def test_mouse_profile_rejects_unsupported_contracts(action, device, binding, mode):
    with pytest.raises(ValueError):
        ControlBinding(action, device, binding, mode)


def _driver(button="right", mode="hold", *, fail_up=False):
    def input_result(request):
        if fail_up and request.action == "mouse_up":
            return _failed_result(request)
        return _success_result(request, foreground_activated=True)

    base = InputService()
    service = _ContractInputService(spec=base.backend_spec(BACKEND), result_factory=input_result)
    runtime = _runtime(
        backend=BACKEND, service=service, resolved_window=_window(), window_binding_id="fixture.window",
        allowed_actions=("mouse_click", "mouse_down", "mouse_up", "mouse_scroll", "key_down", "key_up"),
    )
    driver = SupervisedSemanticPulseDriver(profile=_profile(button, mode), supervised_runtime=runtime,
                                           plan=None, owner="semantic-mouse-test")
    return driver, runtime, service.requests


def _target():
    return {
        "schema_version": "action_target_v1", "ok": True, "x": 15, "y": 25, "coordinate_space": "screen",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


@pytest.mark.parametrize("button,expected", [("left", "mouse_click"), ("x2", "mouse_click"), ("wheel_down", "mouse_scroll")])
def test_mouse_press_dispatches_with_visual_target(button, expected):
    driver, runtime, requests = _driver(button, "press")
    assert not driver.pulse("interact", 5)
    assert requests == []
    assert driver.pulse("interact", 5, action_target=_target())
    request, = requests
    assert (request.action, request.x, request.y, request.hwnd) == (expected, 15, 25, 4242)
    if expected == "mouse_scroll":
        assert request.metadata["clicks"] == -1
    else:
        assert request.button == button
    assert runtime.ownership.clean


@pytest.mark.parametrize("interruption", ["cancel", "exception", "release_failure"])
def test_mouse_hold_releases_the_owned_button_on_every_exit(interruption):
    driver, runtime, requests = _driver(fail_up=interruption == "release_failure")

    def on_hold_started():
        assert runtime.ownership.held_mouse_buttons == {"right"}
        if interruption == "cancel":
            runtime.cancel_requested = lambda: True
        elif interruption == "exception":
            raise RuntimeError("isolated hold callback failed")

    if interruption == "exception":
        with pytest.raises(RuntimeError, match="hold callback"):
            driver.pulse_actions(("interact",), 100, action_target=_target(), on_hold_started=on_hold_started)
    else:
        assert not driver.pulse_actions(("interact",), 100, action_target=_target(), on_hold_started=on_hold_started)
    assert requests[0].action == "mouse_down"
    assert all(r.action == "mouse_up" and r.button == "right" and r.x is None and r.y is None for r in requests[1:])
    assert {r.metadata["output_transport_id"] for r in requests} == {runtime.output_transport_id}
    assert driver.input_clean is (interruption != "release_failure")
    assert runtime.release_all("test_terminal") is (interruption != "release_failure")
    assert runtime.terminal_release_attempts[-1]["confirmed"] is (interruption != "release_failure")


def test_mouse_hold_cleans_up_a_down_with_unknown_result():
    driver, runtime, requests = _driver()
    execute = runtime.input_service.execute

    def input_result(request):
        if request.action == "mouse_down":
            requests.append(request)
            raise OSError("receiver failed after issue")
        return execute(request)

    runtime.input_service.execute = input_result
    assert not driver.pulse("interact", 100, action_target=_target())
    assert [request.action for request in requests] == ["mouse_down", "mouse_up"]
    assert runtime.terminal_release_attempts[-1]["confirmed"]
    assert runtime.ownership.clean


def test_partial_side_button_click_keeps_release_affinity():
    driver, runtime, requests = _driver("x2", "press")
    execute = runtime.input_service.execute

    def input_result(request):
        if request.action == "mouse_click":
            requests.append(request)
            result = _failed_result(request)
            result.metadata["mouse_click_release"] = {"down_accepted": True, "up_confirmed": False}
            return result
        return execute(request)

    runtime.input_service.execute = input_result
    assert not driver.pulse("interact", 10, action_target=_target())
    assert runtime.ownership.held_mouse_buttons == {"x2"}
    assert driver.release_all("semantic_action_terminal")
    assert [request.action for request in requests] == ["mouse_click", "mouse_up"]
    assert runtime.terminal_release_attempts[-1]["confirmed"]


def _saved_project():
    project = _project()
    project.name = "A1 single window OCR and semantic input"
    project.nodes.extend([
        BlueprintV2Node("target", "target.from_recognition", params={"coordinate_space": "source", "max_issue_source_frame_age_ms": 2000}),
        BlueprintV2Node("click", "input.click_target", params={"button": "left"}),
        BlueprintV2Node("semantic", "controller.bounded_verified_action_task", params={
            "semantic_action": "interact", "verification_path": "ui.menu_open",
            "verification_operator": "eq", "verification_expected": True,
            "max_attempts": 1, "press_ms": 20,
        }),
        BlueprintV2Node("chord", "input.hotkey", params={"keys": "ctrl+a"}),
        BlueprintV2Node("text", "input.type_text", params={"text": "验收结果 42"}),
        BlueprintV2Node("controls", "resource.game_control_profile", params={"resource_id": "controls"}),
        BlueprintV2Node("transport", "resource.output_transport", params={"resource_id": "transport"}),
        BlueprintV2Node("policy", "resource.supervised_desktop_io_policy", params={"resource_id": "policy"}),
        BlueprintV2Node("window", "resource.window_binding", params={"resource_id": "window"}),
    ])
    actions = ("mouse_click", "mouse_down", "mouse_up", "hotkey", "type_text")
    policy = replace(_policy(BACKEND, allowed_actions=actions), capture_scope="window",
                     window_binding_id="window", allowed_coordinate_spaces=("screen", "window_client"),
                     max_action_burst=8)
    project.resources.extend([
        BlueprintV2Resource("controls", "game_control_profile", "Controls", _profile().to_dict()),
        BlueprintV2Resource("transport", "output_transport", "Output", {
            "schema": "output_transport_resource_v0_1", "transport_id": "a1.transport",
            "backend_id": BACKEND, "enabled": True, "fallback_policy": "none", "settings": {},
        }),
        BlueprintV2Resource("policy", "supervised_desktop_io_policy", "Window policy", policy.to_dict()),
        BlueprintV2Resource("window", "window_binding", "Window", {
            "schema": "window_binding_resource_v0_1", "binding_id": "window",
            "title_match": {"mode": "exact", "value": _lease().current_title},
        }),
    ])
    project.edges = [edge for edge in project.edges if edge.id != "e_ok"]
    chain = ("ocr", "target", "click", "semantic", "chord", "text", "ok")
    project.edges.extend(BlueprintV2Edge(f"exec_{source}", "exec", source, "success", dest, "exec_in")
                         for source, dest in zip(chain, chain[1:]))
    project.edges.extend([
        BlueprintV2Edge("recognition", "data", "ocr", "result", "target", "recognition"),
        BlueprintV2Edge("point_click", "data", "target", "target", "click", "target"),
        BlueprintV2Edge("point_semantic", "data", "target", "target", "semantic", "action_target"),
        BlueprintV2Edge("profile", "resource", "controls", "game_control_profile", "semantic", "game_control_profile"),
    ])
    for consumer in ("click", "semantic", "chord", "text"):
        for source, port in (("transport", "output_transport"), ("policy", "supervised_desktop_io_policy")):
            project.edges.append(BlueprintV2Edge(f"{source}_{consumer}", "resource", source, port, consumer, port))
    return project


def test_fixed_mouse_semantic_node_requires_target_binding_in_compiler(tmp_path):
    from automation_studio.blueprint_v2.validator import BlueprintValidationError
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError

    project = _saved_project()
    path = tmp_path / "mouse_without_target.blueprint_v2.json"
    semantic = next(node for node in project.nodes if node.id == "semantic")
    semantic.params["__bound_action_target"] = _target()
    save_blueprint_v2(project, path)
    with pytest.raises(BlueprintValidationError, match="BLUEPRINT_NODE_PARAM_UNDECLARED"):
        compile_saved_blueprint_product(path)
    semantic.params.pop("__bound_action_target")
    project.edges = [edge for edge in project.edges if edge.id != "point_semantic"]
    save_blueprint_v2(project, path)
    with pytest.raises(RuntimePlanCompileError, match="SEMANTIC_MOUSE_ACTION_TARGET_AND_SUPERVISED_POLICY_REQUIRED"):
        compile_saved_blueprint_product(path)


def test_saved_window_blueprint_executes_canonical_a1_chain(tmp_path, monkeypatch):
    class FrameProvider(_WindowFrameProvider):
        def capture_frame(self, **kwargs):
            return replace(super().capture_frame(**kwargs), captured_at_monotonic=time.monotonic())

    lease = replace(_lease(), client_rect={"left": 30, "top": 50, "right": 1630, "bottom": 950})

    class WindowService:
        def list_windows(self, **_kwargs):
            return [lease.to_window_info()]

        def get_window_info(self, hwnd):
            assert hwnd == 4242
            return lease.to_window_info()

        def is_window_minimized(self, hwnd):
            return False

    world = SimulatedSemanticActionWorld(mode="open_menu")
    checked_targets = []
    requests = []

    class RecordingBackend(InputBackend):
        name = BACKEND

        def execute(self, request):
            requests.append(request)
            assert request.hwnd == lease.resolved_hwnd
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            if request.dispatch_final_admission:
                assert request.dispatch_final_admission(time.monotonic())["admitted"]
                if request.metadata.get("action_target"):
                    checked_targets.append(request.action)
            if request.action == "mouse_up":
                world.menu_open = True
            return _success_result(request, foreground_activated=True)

    inputs = InputService()
    inputs.register_backend(RecordingBackend())
    path = tmp_path / "a1_window.blueprint_v2.json"
    save_blueprint_v2(_saved_project(), path)
    report = guard_blueprint_file(path)
    assert report.ok and not report.issues, report.issues
    services = replace(
        _services(FrameProvider()),
        input_service=inputs, input_window_service=WindowService(), scene_state_provider=world.provider,
        window_target_lease_provider=lambda _role: lease,
        window_target_lease_validator=lambda _lease: lease.to_window_info(),
    )
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services",
                        staticmethod(lambda _request: services))
    host = CanonicalApplicationRunService(
        window_target_lease_provider=lambda _role: lease,
        window_target_lease_validator=lambda _lease: lease.to_window_info(),
    )
    result = host.run(CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True, player1_activity_takeover_enabled=False,
    ))
    assert result.receipt.ok, result.receipt.to_dict()
    assert result.receipt.unique_runner
    assert [r.action for r in requests] == ["mouse_click", "mouse_down", "mouse_up", "hotkey", "type_text"]
    assert checked_targets == ["mouse_click", "mouse_down"]
    assert (requests[0].button, requests[1].button, requests[2].button) == ("left", "right", "right")
    assert requests[-2].metadata["keys"] == ["ctrl", "a"]
    assert requests[-1].metadata["text"] == "验收结果 42"
    assert host.physical_hid_input_ownership.clean
    assert result.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]


def test_guided_editor_switches_device_with_workbench_undo_redo_and_reopen(shell, tmp_path):
    from automation_studio.blueprint_v2 import load_blueprint_v2, make_blank_project
    from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor

    profile = GameControlProfile("a1.controls", (ControlBinding("interact", "keyboard", "e"),))
    project = make_blank_project()
    project.resources = [BlueprintV2Resource("controls", "game_control_profile", "Controls", profile.to_dict())]
    path = tmp_path / "controls.blueprint_v2.json"
    save_blueprint_v2(project, path)
    shell.load_project(path)
    editor = GuidedResourceEditor("game_control_profile", "controls", profile.to_dict())
    table = editor._field_widgets["bindings"]
    table.cellWidget(0, 7).setCurrentText("mouse")
    table.cellWidget(0, 1).setCurrentText("wheel_up")
    value, issues = editor.candidate_value()
    assert not issues
    assert GameControlProfile.from_dict(value).resolve("interact") == _profile("wheel_up", "press").bindings[0]
    shell._apply_resource_update("controls", {"value": value})
    assert shell._find_resource("controls").value == value
    shell.undo()
    assert shell._find_resource("controls").value == profile.to_dict()
    shell.redo()
    assert shell._find_resource("controls").value == value
    shell.save_project()
    reopened = GuidedResourceEditor("game_control_profile", "controls", load_blueprint_v2(path).resources[0].value)
    assert reopened.candidate_value() == (value, [])
    reopened.close()
    editor.close()


@pytest.mark.parametrize("partial", [False, True])
def test_side_button_win32_packet_pair_confirms_its_release(monkeypatch, partial):
    import ctypes
    from types import SimpleNamespace

    from automation_studio.services.input_service import _send_windows_xbutton

    packets = []

    def send_input(count, events, _size):
        if count == 1:
            packets.append([(events._obj.mi.mouseData, events._obj.mi.dwFlags)])
            return 1
        packets.append([(event.mi.mouseData, event.mi.dwFlags) for event in events])
        return 1 if partial else count

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(SendInput=send_input)), raising=False)
    metadata = {}
    if partial:
        with pytest.raises(OSError, match="side button partial"):
            _send_windows_xbutton("x2", (0x0080, 0x0100), metadata)
        assert packets[1:] == [[(2, 0x0100)]]
    else:
        _send_windows_xbutton("x2", (0x0080, 0x0100), metadata)
    assert packets[0] == [(2, 0x0080), (2, 0x0100)]
    assert metadata["mouse_click_release"] == {"down_accepted": True, "up_confirmed": True}
