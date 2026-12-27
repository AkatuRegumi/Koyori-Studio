from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_READONLY_LIVE_PERCEPTION
from automation_studio.canonical_post_p_services import CanonicalDesktopTargetHandoff, build_canonical_post_p_services
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from dev_harness.recorded_desktop import CrossAppDesktop


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/desktop_cross_app_calculator_to_notepad.blueprint_v2.json"


def _edge(project, kind, source, port, target, dest=None):
    project.edges.append(BlueprintV2Edge(f"{source}_{port}_{target}", kind, source, port, target, dest or port))


def _insert(project, after, before, node):
    project.nodes.append(node)
    project.edges = [e for e in project.edges if not (e.kind == "exec" and e.src_node == after and e.dst_node == before)]
    _edge(project, "exec", after, "success", node.id, "exec_in")
    _edge(project, "exec", node.id, "success", before, "exec_in")


def _input_resources(project, name, actions=()):
    for source, port in (("output", "output_transport"), ("policy", "supervised_desktop_io_policy")):
        _edge(project, "resource", source, port, name)
    policy = next(r for r in project.resources if r.id == "policy")
    policy.value["allowed_actions"].extend(actions)


@pytest.mark.parametrize("left", [False, True])
def test_saved_calculator_to_notepad_same_runner_and_old_target_rejected(tmp_path, monkeypatch, left):
    assert not guard_blueprint_file(EXAMPLE).issues
    project = load_blueprint_v2(EXAMPLE)
    _insert(project, "calc_after", "notepad_goal", BlueprintV2Node("hold", "input.key_down", params={"key": "shift"}))
    _input_resources(project, "hold", ("key_down", "key_up"))
    _insert(project, "notepad_before", "notepad_focus", BlueprintV2Node("stale", "input.click_target"))
    _input_resources(project, "stale")
    _edge(project, "data", "calc_target", "target", "stale")
    project.edges = [e for e in project.edges if e.id != "stale_success_notepad_focus"]
    _edge(project, "exec", "stale", "cancelled_before_issue", "notepad_focus", "exec_in")
    path = tmp_path / "cross_app.blueprint_v2.json"
    save_blueprint_v2(project, path)
    desktop = CrossAppDesktop(monkeypatch, left=left)
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.result.log_lines if outcome.result else None)
    assert outcome.receipt.unique_runner
    assert outcome.result.recognition_results["calc_after"]["text"] == "42"
    assert outcome.result.recognition_results["notepad_after"]["text"] == "验收结果 42"
    assert "DESKTOP_HANDOFF_ACTION_TARGET_STALE" in str(outcome.result.input_results["stale"])
    assert ("move", 300 - (2560 if left else 0), 52) in desktop.events
    assert desktop.events.index(("up_key", 101, "shift")) < desktop.events.index(("activate", 202))
    expected_origin = 855 - (2560 if left else 0)
    for generation, node, hwnd in ((1, "calc_consume", 101), (2, "notepad_consume", 202)):
        receipt = outcome.result.data_outputs[node]["consumption_receipt"]
        assert (receipt["run_id"], receipt["hwnd"], receipt["target_handoff_generation"]) == (outcome.run_id, hwnd, generation)
        assert receipt["previous_input_release_confirmed"]
    assert outcome.result.recognition_results["notepad_after"]["frame_manifest"]["region"][0] == expected_origin
    assert host.physical_hid_input_ownership.clean
    assert outcome.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]


@pytest.mark.parametrize("failure,expected", [
    ("release", "DESKTOP_HANDOFF_RELEASE_UNCONFIRMED"),
    ("foreground", "DESKTOP_HANDOFF_FOREGROUND_CHANGED"),
    ("outside", "DESKTOP_HANDOFF_TARGET_OUTSIDE_DISPLAY"),
    ("takeover", "SUPERVISED_DESKTOP_IO_CANCELLED"),
])
def test_handoff_failure_blocks_notepad_input(tmp_path, monkeypatch, failure, expected):
    desktop = CrossAppDesktop(monkeypatch, left=failure == "outside")
    project = load_blueprint_v2(EXAMPLE)
    if failure == "release":
        desktop.fail_key_up = True
        _insert(project, "calc_after", "notepad_goal", BlueprintV2Node("hold", "input.key_down", params={"key": "shift"}))
        _input_resources(project, "hold", ("key_down", "key_up"))
    elif failure == "foreground":
        desktop.blur_after_observation = True
    elif failure == "outside":
        project.settings["execution_scope"] = "DISPLAY"
        resource = {r.id: r for r in project.resources}
        resource["capture"].value.update(source_kind="display", monitor_index=2)
        resource["policy"].value.update(capture_scope="monitor", monitor_index=2)
        desktop.windows[202] = desktop.make_window(202, 850, "Notepad.exe", 96)
    else:
        desktop.takeover_at_activation = True
    path = tmp_path / "blocked.blueprint_v2.json"
    save_blueprint_v2(project, path)
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert not outcome.receipt.ok
    assert expected in str(outcome.result.data_outputs) or expected in str(outcome.result.input_results)
    assert not any(event[0] in {"text", "chord"} for event in desktop.events)
    if failure in {"release", "outside"}:
        assert ("activate", 202) not in desktop.events
    assert host.physical_hid_input_ownership.clean is (failure != "release")
    if failure == "takeover":
        assert outcome.receipt.run_state == "cancelled"
        assert outcome.service_diagnostics["player1_physical_activity"]["keyboard_physical_event_count"] == 1


@pytest.mark.parametrize("fault,new_hwnd,reason", [
    ("closed", 203, "DESKTOP_HANDOFF_TARGET_UNAVAILABLE"),
    ("minimized", 202, "DESKTOP_HANDOFF_TARGET_UNAVAILABLE"),
    ("activation", 202, "DESKTOP_HANDOFF_FOREGROUND_CHANGED"),
])
def test_target_loss_can_recover_and_confirm_replacement_through_runner(tmp_path, monkeypatch, fault, new_hwnd, reason):
    project = load_blueprint_v2(EXAMPLE)
    project.nodes.extend([
        BlueprintV2Node("recover", "desktop.recover_target"),
        BlueprintV2Node("consume_recovered", "desktop.consume_target_binding"),
        BlueprintV2Node("confirm", "desktop.confirm_recovery"),
    ])
    _edge(project, "exec", "notepad_consume", "failure", "recover", "exec_in")
    _edge(project, "resource", "operator", "desktop_operator_profile", "recover", "operator_profile")
    for port in ("target_unavailable_signal", "recovery_request"):
        _edge(project, "data", "notepad_consume", port, "recover")
    _edge(project, "exec", "recover", "success", "consume_recovered", "exec_in")
    for port in ("resolved_binding", "ready_receipt", "health_snapshot"):
        _edge(project, "data", "recover", port, "consume_recovered")
    _edge(project, "exec", "consume_recovered", "success", "confirm", "exec_in")
    _edge(project, "data", "recover", "recovery_completed_receipt", "confirm")
    _edge(project, "data", "consume_recovered", "consumption_receipt", "confirm", "target_consumption_receipt")
    _edge(project, "exec", "confirm", "success", "notepad_before", "exec_in")
    path = tmp_path / "recover.blueprint_v2.json"
    save_blueprint_v2(project, path)
    desktop = CrossAppDesktop(monkeypatch)
    desktop.close_notepad = fault == "closed"
    desktop.minimize_notepad = fault == "minimized"
    desktop.refuse_notepad_activation = fault == "activation"
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.result.log_lines if outcome.result else None)
    outputs = outcome.result.data_outputs
    assert outputs["notepad_consume"]["target_unavailable_signal"]["reason"] == reason
    assert outputs["confirm"]["ok"]
    assert outputs["consume_recovered"]["consumption_receipt"]["hwnd"] == new_hwnd
    assert ("text", new_hwnd, "验") in desktop.events
    assert host.physical_hid_input_ownership.clean


def test_new_target_requires_observation_before_any_keyboard_input(tmp_path, monkeypatch):
    project = load_blueprint_v2(EXAMPLE)
    edge = next(e for e in project.edges if e.id == "notepad_consume_success_notepad_before")
    edge.dst_node = "notepad_focus"
    path = tmp_path / "no_fresh_frame.blueprint_v2.json"
    save_blueprint_v2(project, path)
    desktop = CrossAppDesktop(monkeypatch)
    outcome = desktop.run(desktop.host(), path)
    assert not outcome.receipt.ok
    assert "DESKTOP_HANDOFF_FRESH_OBSERVATION_REQUIRED" in str(outcome.result.input_results["notepad_focus"])
    assert not any(e[0] == "chord" for e in desktop.events)


def test_occluded_click_is_rejected_even_while_calculator_is_foreground(monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.pointer_occluded = True
    outcome = desktop.run(desktop.host(), EXAMPLE)
    assert not outcome.receipt.ok
    assert desktop.foreground == 101
    assert "DESKTOP_HANDOFF_POINT_OCCLUDED" in str(outcome.result.input_results["calc_click"])
    assert not any(e[0] in {"move", "down", "press"} for e in desktop.events)


def test_takeover_in_notepad_drag_releases_button_and_blocks_later_actions(tmp_path, monkeypatch):
    project = load_blueprint_v2(EXAMPLE)
    _insert(project, "notepad_before", "notepad_focus", BlueprintV2Node(
        "drag", "input.drag_target", params={"duration_ms": 64},
    ))
    _input_resources(project, "drag", ("mouse_drag",))
    after = "notepad_before"
    for node, port, offset in (("drag_start", "from_target", 0), ("drag_end", "to_target", 20)):
        _insert(project, after, "drag", BlueprintV2Node(node, "target.from_recognition", params={"offset_x": offset}))
        _edge(project, "data", "notepad_before", "result", node, "recognition")
        _edge(project, "data", node, "target", "drag", port)
        after = node
    path = tmp_path / "takeover.blueprint_v2.json"
    save_blueprint_v2(project, path)
    desktop = CrossAppDesktop(monkeypatch)
    desktop.takeover_during_notepad_drag = True
    host = desktop.host()
    outcome = desktop.run(host, path)
    assert outcome.receipt.run_state == "cancelled", (outcome.receipt.error, desktop.events)
    after_handoff = desktop.events[desktop.events.index(("activate", 202)):]
    assert [event for event in after_handoff if event[0] in {"down", "up"}] == [("down", "left"), ("up", "left")]
    assert not any(event[0] in {"chord", "text"} for event in after_handoff)
    assert host.physical_hid_input_ownership.clean
    assert outcome.service_diagnostics["supervised_desktop_io"]["terminal_input_release_confirmed"]


def test_readonly_consumption_never_activates_or_dispatches(tmp_path, monkeypatch):
    project = load_blueprint_v2(EXAMPLE)
    for edge in project.edges:
        if edge.id == "calc_consume_success_observe":
            edge.dst_node = "notepad_goal"
        elif edge.id == "notepad_consume_success_notepad_before":
            edge.dst_node = "done"
    path = tmp_path / "observe_only.blueprint_v2.json"
    save_blueprint_v2(project, path)
    desktop = CrossAppDesktop(monkeypatch)
    outcome = desktop.run(desktop.host(), path, mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION)
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.result.log_lines if outcome.result else None)
    assert outcome.result.data_outputs["notepad_consume"]["consumption_receipt"]["target_handoff_generation"] == 2
    assert desktop.events == []


def test_window_scope_keeps_its_existing_binding():
    handoff = CanonicalDesktopTargetHandoff(
        scope="WINDOW", window_service=None, capture=None, actuation=None, live=True,
        input_runtime=SimpleNamespace(real_input=True, _current_bound_window=lambda: SimpleNamespace(hwnd=101)),
    )
    assert handoff.consume({"metadata": {"hwnd": 101}}) == {}
    assert handoff.consume({"metadata": {"hwnd": 202}})["error_code"] == "WINDOW_SCOPE_CROSS_TARGET_HANDOFF_FORBIDDEN"


@pytest.mark.parametrize("armed,application,allow_strategy,launches", [
    (False, "calculator", True, False),
    (True, "unknown", True, False),
    (True, "calculator", False, False),
    (True, "calculator", True, True),
])
def test_launch_uses_only_host_approved_application_preparation(armed, application, allow_strategy, launches):
    project = load_blueprint_v2(EXAMPLE)
    request = next(n.params["value"] for n in project.nodes if n.id == "calc_goal")
    request["target"]["application_id"] = application
    request["side_effect_policy"] = "LAUNCH_APPLICATION"
    request["preferred_strategies"] = ["approved_application_launch"]
    profile = next(n.params for n in project.nodes if n.id == "operator")
    profile["strategy_allowlist"] = ["approved_application_launch" if allow_strategy else "window_rebind"]
    profile["side_effect_allowlist"] = ["LAUNCH_APPLICATION"]
    called = []

    def prepare(goal, _profile):
        called.append(goal["target"]["application_id"])
        return {"environment_identity": "local_desktop", "windows": [{
            "hwnd": 101, "process_id": 1101, "class_name": "fixtureWindow",
            "process_name": "ApplicationFrameHost.exe", "title": "计算器",
            "target_identity": "window:65", "generation": 1,
        }]}

    services = build_canonical_post_p_services(
        project=project, run_id="launch-run", window_service=None, strategy_memory=VerifiedStrategyMemoryStore(),
        approved_application_ids=("calculator",), operator_armed=armed, prepare_environment=prepare,
    )
    result = services.desktop_operator_resolver(request, profile, "launch-run", "", "calc_resolve")
    assert result.ok is launches
    assert called == (["calculator"] if launches else [])
    if launches:
        assert result.binding["metadata"]["approved_launch"] is True
        assert services.desktop_target_admitter(result.binding, result.ready_receipt, result.health_snapshot).ok
