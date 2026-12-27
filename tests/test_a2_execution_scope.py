from dataclasses import replace

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.authoritative_visual_coordinates import physical_screen_point
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, save_blueprint_v2
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.native_dxgi_gpu_surface import (
    NativeDxgiGpuSurfaceError, NativeDxgiGpuSurfaceHostClient, NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.native_dxgi_gpu_surface_g4 import DeterministicNativeDxgiGpuHostTransport
from tests.test_a1_single_window_semantic_mouse import _profile
from tests.test_scene_entity_resources import build_project, card, resource
from tests.test_random_target_moveto_acceptance import app
from tests.test_supervised_desktop_foreground_backend_contract_hotfix import _policy
from dev_harness.recorded_desktop import Desktop


BACKEND = "foreground_pyautogui"


def _project(scope, *, offset, first="click", hold_key=False, target_age_ms=1_500):
    actions = ("mouse_click", "mouse_double_click", "mouse_scroll", "mouse_drag",
               "mouse_down", "mouse_up", "hotkey", "type_text", "key_down", "key_up")
    policy = replace(_policy(BACKEND, allowed_actions=actions), max_actions=20, max_action_burst=15,
                     capture_scope="monitor" if scope == "DISPLAY" else "virtual_desktop",
                     monitor_index=2 if scope == "DISPLAY" else 0, max_target_age_ms=target_age_ms)
    project = build_project([
        card("marker", "enemy", "color", red=245, green=10, blue=10),
        card("avatar", "player", "color", red=10, green=245, blue=10),
    ], [
        resource("capture", "capture_source", schema="capture_source_resource_v0_1", source_id="capture",
                 source_kind="display" if scope == "DISPLAY" else "virtual_desktop", coordinate_space="screen",
                 roi={"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
                 **({"monitor_index": 2} if scope == "DISPLAY" else {})),
        resource("capture_transport", "capture_transport", schema="capture_transport_resource_v0_1",
                 transport_id="a2.capture", provider_id="mss_virtual_desktop",
                 enabled=True, allow_real_capture=True, fallback_policy="none", settings={}),
        resource("policy", "supervised_desktop_io_policy", **policy.to_dict()),
        resource("output", "output_transport", schema="output_transport_resource_v0_1",
                 transport_id="a2.output", backend_id=BACKEND, enabled=True, fallback_policy="none", settings={}),
        resource("control", "game_control_profile", **_profile().to_dict()),
    ])
    project.settings.update(execution_scope=scope, real_perception=True)
    observe = next(node for node in project.nodes if node.id == "observe")
    observe.params["perception_profile"] = {"coordinate_space": "screen", "frame_max_age_ms": 2_000,
                                            "state_ttl_ms": 2_000, "event_ttl_ms": 2_000}
    for binding in ("capture", "capture_transport", "policy", "output", "control"):
        item = next(item for item in project.resources if item.id == binding)
        project.nodes.append(BlueprintV2Node(binding, f"resource.{item.resource_type}",
                                             params={"resource_id": binding}))
    project.edges = [edge for edge in project.edges if edge.id != "observe_done"]
    project.edges.extend([
        BlueprintV2Edge("capture_link", "resource", "capture", "capture_source", "observe", "capture_source"),
        BlueprintV2Edge("capture_backend_link", "resource", "capture_transport", "capture_transport",
                        "observe", "capture_transport"),
    ])
    specs = {
        "source": ("target.from_scene_state", {}),
        "destination": ("target.from_scene_state", {"offset_x": offset}),
        "click": ("input.click_target", {}),
        "double": ("input.double_click_target", {}),
        "scroll": ("input.scroll_target", {"clicks": 1}),
        "drag": ("input.drag_target", {"duration_ms": 64}),
        "chord": ("input.hotkey", {"keys": "ctrl+a"}),
        "text": ("input.type_text", {"text": "验收结果 42"}),
        "held": ("input.key_down", {"key": "q"}),
        "release": ("input.key_up", {"key": "q"}),
        "semantic": ("controller.bounded_verified_action_task", {
            "semantic_action": "interact", "verification_path": "navigation.target_position.x",
            "verification_operator": "changed", "max_attempts": 1, "press_ms": 20,
        }),
    }
    actions = (("click", "double", "scroll", "drag", "chord", "text", "semantic")
               if first == "click" else ("drag", "chord"))
    if hold_key:
        actions = ("held", *actions, "release")
    chain = ("observe", "source", "destination", *actions, "done")
    project.nodes.extend(BlueprintV2Node(node_id, specs[node_id][0], params=specs[node_id][1])
                         for node_id in chain[1:-1])
    project.edges.extend(BlueprintV2Edge(f"run_{a}", "exec", a, "success", b, "exec_in")
                         for a, b in zip(chain, chain[1:]))
    for node in ("source", "destination"):
        project.edges.append(BlueprintV2Edge(f"data_{node}", "data", "observe", "scene_state", node, "scene_state"))
    for node in actions:
        for binding, port in (("policy", "supervised_desktop_io_policy"), ("output", "output_transport")):
            project.edges.append(BlueprintV2Edge(f"{binding}_{node}", "resource", binding, port, node, port))
        if node in {"click", "double", "scroll"}:
            project.edges.append(BlueprintV2Edge(f"data_{node}", "data", "source", "target", node, "target"))
        if node == "semantic":
            project.edges.extend([
                BlueprintV2Edge("semantic_target", "data", "source", "target", "semantic", "action_target"),
                BlueprintV2Edge("semantic_control", "resource", "control", "game_control_profile",
                                "semantic", "game_control_profile"),
            ])
    project.edges.extend([
        BlueprintV2Edge("drag_from", "data", "source", "target", "drag", "from_target"),
        BlueprintV2Edge("drag_to", "data", "destination", "target", "drag", "to_target"),
    ])
    return project


@pytest.mark.parametrize("scope,offset", [("DISPLAY", 30), ("DESKTOP", 160)])
def test_saved_scoped_blueprint_click_drag_hotkey_and_unicode(tmp_path, monkeypatch, scope, offset):
    path = tmp_path / "a2_scope.blueprint_v2.json"
    save_blueprint_v2(_project(scope, offset=offset), path)
    guard = guard_blueprint_file(path)
    assert guard.ok and not guard.issues, guard.issues
    assert compile_saved_blueprint_product(path).plan.settings["execution_scope"] == scope
    desktop = Desktop(monkeypatch)
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert outcome.receipt.ok, (outcome.receipt.error,
        outcome.result.data_outputs.get("source") if outcome.result else outcome.service_diagnostics)
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert all(region == desktop.monitors[2 if scope == "DISPLAY" else 0] for region in desktop.grabs)
    assert len(desktop.grabs) >= 2
    assert ("move", -95 + offset, 35) in desktop.events
    assert desktop.events[:3] == [("move", -95, 35), ("down", "left"), ("up", "left")]
    assert desktop.events[3:8] == [("move", -95, 35), ("down", "left"), ("up", "left"),
                                   ("down", "left"), ("up", "left")]
    assert ("scroll", (-95, 35), 1) in desktop.events
    assert ("chord", ("ctrl", "a")) in desktop.events
    assert desktop.events[-3:] == [("move", -95, 35), ("down", "right"), ("up", "right")]
    assert "".join(chr(value) for kind, *rest in desktop.events if kind == "text" for value in rest) == "验收结果 42"
    frame = outcome.result.data_outputs["source"]["target"]["metadata"]["source_frame_manifest"]
    assert frame["metadata"]["execution_scope_geometry"]["displays"][-1]["dpi"] == [144, 144]
    assert host.physical_hid_input_ownership.clean
    assert outcome.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]
    assert len(desktop.options) == 1
    assert outcome.service_diagnostics["player1_physical_activity"]["injected_mouse_event_count"] > 0


@pytest.mark.parametrize("scope,device", [("DISPLAY", "keyboard"), ("DESKTOP", "mouse")])
def test_scope_takeover_during_drag_releases_mouse_and_held_key(tmp_path, monkeypatch, scope, device):
    path = tmp_path / "takeover.blueprint_v2.json"
    save_blueprint_v2(_project(scope, offset=30, first="drag", hold_key=True), path)
    desktop = Desktop(monkeypatch)
    desktop.takeover = device
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert not outcome.receipt.ok
    assert desktop.events == [("key_down", "q"), ("move", -95, 35), ("down", "left"),
                              ("up", "left"), ("key_up", "q")]
    assert host.physical_hid_input_ownership.clean
    assert outcome.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]
    assert outcome.receipt.run_state == "cancelled"
    assert outcome.service_diagnostics["player1_physical_activity"][f"{device}_physical_event_count"] == 1


def test_display_rejects_drag_destination_on_other_monitor(tmp_path, monkeypatch):
    path = tmp_path / "outside.blueprint_v2.json"
    save_blueprint_v2(_project("DISPLAY", offset=160, first="drag"), path)
    desktop = Desktop(monkeypatch)
    outcome = desktop.run(desktop.host(), path)
    assert not outcome.receipt.ok
    assert desktop.events == []
    assert "EXECUTION_SCOPE_POINT_OUT_OF_BOUNDS" in str(outcome.result.input_results)


def test_unconfirmed_scoped_drag_release_stays_in_ownership(tmp_path, monkeypatch):
    path = tmp_path / "unreleased.blueprint_v2.json"
    save_blueprint_v2(_project("DESKTOP", offset=30, first="drag"), path)
    desktop = Desktop(monkeypatch)
    desktop.fail_release = True
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert not outcome.receipt.ok
    assert host.physical_hid_input_ownership.held_mouse_buttons == {"left"}
    assert not outcome.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]
    assert ("up_rejected", "left") in desktop.events
    assert all(kind != "chord" for kind, *_ in desktop.events)


@pytest.mark.parametrize("change", ["layout", "dpi", "expired"])
def test_exact_issue_rejects_changed_display_or_expired_observation(tmp_path, monkeypatch, change):
    scope = "DESKTOP" if change == "expired" else "DISPLAY"
    path = tmp_path / "invalidated.blueprint_v2.json"
    save_blueprint_v2(
        _project(scope, offset=30, first="drag", target_age_ms=100 if change == "expired" else 1_500),
        path,
    )
    desktop = Desktop(monkeypatch)
    if change == "expired":
        capture = desktop.screen.capture_frame

        def old_frame(**kwargs):
            result = capture(**kwargs)
            return replace(result, frame=replace(
                result.frame, captured_at_monotonic=result.frame.captured_at_monotonic - 0.4,
            ))

        monkeypatch.setattr(desktop.screen, "capture_frame", old_frame)
    else:
        geometry = desktop.screen.scope_geometry
        def display_after_capture(monitor_index):
            if desktop.grabs:
                if change == "layout":
                    desktop.monitors[2] = desktop.rect(-1920, 1600)
                else:
                    desktop.dpi = 120
            return geometry(monitor_index)

        monkeypatch.setattr(desktop.screen, "scope_geometry", display_after_capture)

    outcome = desktop.run(desktop.host(), path)
    assert not outcome.receipt.ok
    assert desktop.events == []
    reason = "EXECUTION_SCOPE_TARGET_EXPIRED" if change == "expired" else "EXECUTION_SCOPE_TOPOLOGY_CHANGED"
    assert reason in str(outcome.result.input_results)


def test_same_host_desktop_then_legacy_window(tmp_path, monkeypatch):
    desktop = Desktop(monkeypatch)
    host = desktop.host()
    scoped = tmp_path / "desktop.blueprint_v2.json"
    legacy = tmp_path / "legacy.blueprint_v2.json"
    save_blueprint_v2(_project("DESKTOP", offset=160, first="drag"), scoped)
    save_blueprint_v2(make_minimal_demo_project(), legacy)
    with pytest.raises(ValueError, match="APPLICATION_EXECUTION_SCOPE_MISMATCH"):
        desktop.run(host, scoped, scope="DISPLAY")
    first = desktop.run(host, scoped, scope="DESKTOP")
    assert first.receipt.ok
    second = host.run(CanonicalApplicationRunRequest(legacy, player1_activity_takeover_enabled=False))
    assert second.receipt.ok and second.receipt.unique_runner
    assert second.receipt.execution_settings["execution_scope"] == "WINDOW"
    assert first.run_id != second.run_id
    assert second.request.player1_activity_takeover_enabled is False
    assert len(desktop.options) == 1


def test_scoped_run_never_dispatches_when_physical_hook_fails(tmp_path, monkeypatch):
    desktop = Desktop(monkeypatch)
    desktop.activity.ready = False
    host = desktop.host()
    path = tmp_path / "no_hook.blueprint_v2.json"
    save_blueprint_v2(_project("DESKTOP", offset=30, first="drag"), path)
    outcome = desktop.run(host, path)
    assert not outcome.receipt.ok and desktop.events == []
    assert host.physical_hid_input_ownership.clean
    assert outcome.service_diagnostics["player1_physical_activity"]["source_error"] == "FAKE_HOOK_NOT_READY"


@pytest.mark.parametrize("expected_match", [True, False])
def test_dxgi_output_index_matches_native_monitor_identity(expected_match):
    client = NativeDxgiGpuSurfaceHostClient(DeterministicNativeDxgiGpuHostTransport())
    provider = NativeDxgiGpuSurfaceProvider(NativeDxgiGpuSurfaceProfile(), client=client)
    actual, = client.list_outputs()
    scope_display = {
        "device": actual["device_name"] if expected_match else "Different output",
        "region": [-1920, 0, 1920, 1080],
    }
    try:
        if expected_match:
            frame = provider.capture_frame(frame_id=1, scope_display=scope_display)
            assert frame.region == (-1920, 0, 1920, 1080)
        else:
            with pytest.raises(NativeDxgiGpuSurfaceError, match="EXECUTION_SCOPE_DXGI_OUTPUT_MISMATCH"):
                provider.capture_frame(frame_id=1, scope_display=scope_display)
    finally:
        provider.close()


def test_frame_local_point_uses_signed_origin_without_dpi_rescaling():
    assert physical_screen_point(10, 50, "capture", frame_region=(-1920, -100, 1920, 1080)) == (-1910, -50)
    assert physical_screen_point(-1910, -50, "screen", frame_region=(-1920, -100, 1920, 1080)) == (-1910, -50)


def test_workbench_authoring_round_trips_display_scope(app, tmp_path):
    from automation_studio.ui_qt.dialogs.composition_authoring_dialogs import ExecutionBudgetDialog
    from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor

    project = _project("DISPLAY", offset=30)
    path = tmp_path / "display.blueprint_v2.json"
    capture = next(item for item in project.resources if item.id == "capture")
    resource_editor = GuidedResourceEditor("capture_source", capture.id, capture.value)
    resource_editor._field_widgets["monitor_index"].setValue(1)
    capture.value, issues = resource_editor.candidate_value()
    assert issues == [] and capture.value["monitor_index"] == 1
    budget = ExecutionBudgetDialog(project, path)
    assert budget.execution_scope.currentData() == "DISPLAY"
    assert budget._edited_project()[0].settings["execution_scope"] == "DISPLAY"
    resource_editor.close()
    budget.close()
