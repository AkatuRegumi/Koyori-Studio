from dataclasses import replace
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.nodes.task_flow import TIMED_DIRECTIONAL_BINDING_PARAM, TIMED_DIRECTIONAL_EXECUTOR_REF
from tests.test_atomic_input_product_real_dispatch_hotfix import _lease
from tests.test_b4_g0_control_baseline import Window
from tests.test_b4_g05_key_press import isolated_inputs
from tests.test_blueprint_debug_navigation import app, isolated, shell


DEMO = Path("examples/task_flow_timed_directional_action.blueprint_v2.json")
REGRESSION_META = {"tiers": ("focused",), "area": "task_flow_timed_directional_action",
                   "serial": True, "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}


def isolated_services(input_service=None, **settings):
    lease = replace(_lease(), resolved_hwnd=Window.info.hwnd, current_title=Window.info.title)
    window = Window()
    window.info = replace(Window.info, process_id=lease.process_id,
        class_name=lease.window_class, process_executable=lease.process_executable)

    def resolve(role):
        assert role == "primary"
        return lease

    def validate(candidate):
        assert candidate == lease
        return window.info

    return RuntimeServiceBundle(
        input_service=input_service, input_window_service=window,
        window_target_lease_provider=resolve, window_target_lease_validator=validate, **settings,
    )


def save_example(tmp_path, *, direction="左上", hold_ms=3000, arrows=False, execute=True, admit=True):
    project = load_blueprint_v2(DEMO)
    nodes = {node.id: node for node in project.nodes}
    nodes["module"].params.update(direction=direction, hold_ms=hold_ms)
    nodes["invoke"].params.update(execute=execute, allow_real_input=admit)
    if arrows:
        profile = next(resource for resource in project.resources if resource.id == "controls")
        profile.value["profile_id"] = "test_arrows"
        for item in profile.value["bindings"]:
            if item["semantic_action"].startswith("move_"):
                item["binding"] = item["semantic_action"].removeprefix("move_")
    path = tmp_path / DEMO.name
    save_blueprint_v2(project, path)
    return path


def execute(owner, path, services, *, live=True, timeout_ms=None, reserved=False):
    request = CanonicalApplicationRunRequest(path, execution_mode="live_auto" if live else "dry_run",
        operator_confirmed_real_input=live, run_timeout_ms=timeout_ms, strategy_memory_commit_authorized=False)
    ticket = owner.reserve(request)
    return ticket if reserved else owner.execute(ticket, services=services)


@pytest.fixture
def owner(tmp_path):
    value = CanonicalApplicationRunService(journal_path=tmp_path / "journal.json")
    try:
        yield value
    finally:
        value.close_task_journal()


@pytest.mark.parametrize("direction,hold_ms,keys,arrows", [
    ("左上", 3000, ("a", "w"), False),
    ("右下", 500, ("right", "down"), True),
    ("右", 100, ("d",), False),
])
def test_saved_task_flow_runs_shared_deadline_and_releases(owner, tmp_path, monkeypatch, direction, hold_ms, keys, arrows):
    path = save_example(tmp_path, direction=direction, hold_ms=hold_ms, arrows=arrows)
    service, ports = isolated_inputs(monkeypatch)
    outcome = execute(owner, path, isolated_services(service))
    receipt = outcome.receipt
    observed = outcome.result.goal_dispatch_results["invoke"]["dispatch_receipt"]
    assert receipt.ok, "\n".join(str((row["phase"], row["dispatch_detail"],
        row["input_result"].get("error"), row["input_result"].get("metadata", {}).get("output_dispatch_final_admission", {}).get("reason"),
        row["input_result"].get("metadata", {}).get("output_dispatch_lifecycle", {}).get("detail")))
        for row in observed["payload"]["controller_result"]["input_receipts"])
    assert receipt.standard_compiler and receipt.unique_runner and not receipt.second_runner
    assert outcome.result.visited == ["goal", "module", "invoke", "done"]
    assert outcome.result.data_outputs["goal"]["active_goal"]["payload"]["goal_name"] == "角色复位"
    dispatch = outcome.result.goal_dispatch_results["invoke"]["dispatch_receipt"]
    assert dispatch["status"] == "SUCCEEDED" and dispatch["executor_ref"] == TIMED_DIRECTIONAL_EXECUTOR_REF
    assert dispatch["finished_at_ms"] > dispatch["started_at_ms"]
    result = dispatch["payload"]["controller_result"]
    assert result["effect_truth"] == "EFFECT_UNKNOWN" and result["hold_ms"] == hold_ms and result["real_input"]
    assert result["game_control_profile_id"] == ("test_arrows" if arrows else "default_wasd_keyboard")
    assert result["input_clean"] and receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not ports.held
    downs = ports.events[:len(keys)]
    ups = ports.events[len(keys):]
    assert [event["key"] for event in downs] == list(keys)
    assert [event["key"] for event in ups] == list(reversed(keys))
    assert {event["action"] for event in downs} == {"key_down"}
    assert {event["action"] for event in ups} == {"key_up"}
    overlap_ms = (ups[0]["ns"] - downs[-1]["ns"]) / 1_000_000
    assert hold_ms - 160 <= overlap_ms <= hold_ms + 350
    timing = [row["pulse_timing"] for row in result["input_receipts"] if row["phase"] == "key_down"]
    assert len({row["deadline_monotonic"] for row in timing}) == 1
    for row in timing:
        assert round((row["deadline_monotonic"] - row["started_at_monotonic"]) * 1000) == hold_ms
        assert row["os_atomic_group"] is False


@pytest.mark.parametrize("direction,keys", [
    ("down", ["s"]), ("UP", ["w"]), ("left", ["a"]), ("right", ["d"]),
    ("Up_Left", ["a", "w"]), ("up_right", ["d", "w"]),
    ("down_left", ["a", "s"]), ("down_right", ["d", "s"]), ("左下", ["a", "s"]),
    ("", ["d"]), (None, ["d"]),
    ("arrived", []), ("none", []), ("invalid", []),
])
def test_saved_module_direction_input(owner, tmp_path, monkeypatch, direction, keys):
    path = save_example(tmp_path, direction="右", hold_ms=50)
    project = load_blueprint_v2(path)
    project.nodes.append(BlueprintV2Node("direction", "data.literal", params={"value": direction}))
    next(edge for edge in project.edges if edge.kind == "exec" and edge.dst_node == "module").dst_node = "direction"
    project.edges.extend([
        BlueprintV2Edge("direction_module", "exec", "direction", "success", "module", "exec_in"),
        BlueprintV2Edge("module_direction_value", "data", "direction", "value", "module", "direction"),
    ])
    save_blueprint_v2(project, path)

    service, ports = isolated_inputs(monkeypatch)
    run = execute(owner, path, isolated_services(service))
    assert run.receipt.standard_compiler and run.receipt.unique_runner
    assert run.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not ports.held
    expected = [("key_down", key) for key in keys] + [("key_up", key) for key in reversed(keys)]
    assert [(event["action"], event["key"]) for event in ports.events] == expected
    if keys:
        assert run.receipt.ok, run.receipt.error
        binding = run.result.data_outputs["module"]["module_reference"]["executor_bindings"][0]
        semantic = ["move_" + {"a": "left", "s": "down", "w": "up", "d": "right"}[key] for key in keys]
        assert binding["payload_defaults"]["directions"] == semantic
        dispatch = run.result.goal_dispatch_results["invoke"]["dispatch_receipt"]
        assert dispatch["status"] == "SUCCEEDED"
        assert dispatch["payload"]["controller_result"]["input_clean"]
    else:
        assert not run.receipt.ok and "invoke" not in run.result.visited
        trace = run.result.trace[-1]
        assert (trace.node_id, trace.outcome) == ("module", "failure")
        assert trace.detail.startswith("TIMED_DIRECTIONAL_DIRECTION_INVALID")


@pytest.mark.parametrize("signal,terminal,dispatch_status", [
    ("stop", "stopped", "CANCELLED"),
    ("cancel", "cancelled", "CANCELLED"),
    ("timeout", "timeout", "TIMEOUT"),
    ("emergency", "failed", "CANCELLED"),
    ("takeover", "failed", "CANCELLED"),
])
def test_interrupts_release_both_keys(owner, tmp_path, monkeypatch, signal, terminal, dispatch_status):
    service, ports = isolated_inputs(monkeypatch)
    triggered = False
    services = isolated_services(service, supervised_desktop_emergency_stop_requested=lambda: signal == "emergency" and triggered,
        supervised_desktop_human_takeover_requested=lambda: signal == "takeover" and triggered)
    ticket = execute(owner, save_example(tmp_path), services, timeout_ms=800 if signal == "timeout" else None, reserved=True)
    down = ports.keyDown

    def intercept(key):
        nonlocal triggered
        down(key)
        if len(ports.events) == 2:
            triggered = True
            if signal in {"stop", "cancel"}:
                assert owner.command(ticket.run_id, signal, reason="operator fixture").accepted

    ports.keyDown = intercept
    outcome = owner.execute(ticket, services=services)
    assert outcome.receipt.run_state == terminal, outcome.receipt.error
    dispatch = outcome.result.goal_dispatch_results["invoke"]["dispatch_receipt"]
    assert dispatch["status"] == dispatch_status
    assert dispatch["payload"]["controller_result"]["effect_truth"] == "EFFECT_UNKNOWN"
    assert [event["action"] for event in ports.events] == ["key_down", "key_down", "key_up", "key_up"]
    assert ports.events[-1]["ns"] - ports.events[0]["ns"] < 1_300_000_000
    assert not ports.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


@pytest.mark.parametrize("live,admit,execute_action,expected", [
    (False, True, True, "SUCCEEDED"),
    (True, False, True, None),
    (False, True, False, None),
    (True, True, True, "REJECTED"),
])
def test_simulation_bind_only_and_preissue_refusal(owner, tmp_path, monkeypatch, live, admit, execute_action, expected):
    path = save_example(tmp_path, hold_ms=40, execute=execute_action, admit=admit)
    service, ports = isolated_inputs(monkeypatch)
    ports.foreground = False
    outcome = execute(owner, path, isolated_services(service if live else None), live=live)
    result = outcome.result.goal_dispatch_results["invoke"]
    receipt = result["dispatch_receipt"]
    assert (receipt and receipt["status"]) == expected
    assert not ports.events
    if not execute_action:
        assert result["outcome"] == "bound"
    elif not admit:
        assert result["detail"] == "REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH"
    elif live:
        assert not outcome.receipt.ok and receipt["real_input"] is False
    else:
        assert outcome.receipt.ok and receipt["detail"] == "TIMED_DIRECTIONAL_ACTION_SIMULATED"
        assert receipt["payload"]["controller_result"]["effect_truth"] == "EFFECT_UNKNOWN"


def test_disabled_profile_binding_cannot_admit_controller(tmp_path):
    path = save_example(tmp_path)
    project = load_blueprint_v2(path)
    next(edge for edge in project.edges if edge.dst_port == "game_control_profile").enabled = False
    save_blueprint_v2(project, path)
    with pytest.raises(ValueError, match="TIMED_DIRECTIONAL_RESOURCE_REQUIRED"):
        compile_saved_blueprint_product(path)


def test_workbench_goal_details_distinguish_goal_data_from_exec(shell, tmp_path):
    path = save_example(tmp_path, hold_ms=40)
    shell.load_project(path)
    goal = next(node for node in shell.project.nodes if node.id == "goal")
    shell._on_canvas_node_selected(goal)
    assert "已连接：invoke.active_goal" in shell.details.summary.toPlainText()
    link = next(edge for edge in shell.project.edges if edge.src_port == "active_goal")
    link.enabled = False
    shell._on_canvas_node_selected(goal)
    report = shell.details.summary.toPlainText()
    assert "未接到消费者" in report and "已连接：invoke.active_goal" not in report
    assert any(edge.enabled and edge.kind == "exec" and edge.src_node == "goal" for edge in shell.project.edges)


def test_goal_context_cannot_override_saved_timed_binding(owner, tmp_path):
    path = save_example(tmp_path, direction="右", hold_ms=40)
    project = load_blueprint_v2(path)
    project.nodes[0].params["payload"] = {
        "controller_kind": "override", "hold_ms": 6000, "directions": ["move_up"],
    }
    save_blueprint_v2(project, path)
    outcome = execute(owner, path, isolated_services(), live=False)
    assert outcome.receipt.ok
    evidence = outcome.result.data_outputs["invoke"]["strategy_dispatch_evidence"]
    assert evidence["strategy_memory_write"] is False
    assert evidence["dispatch_envelope"]["payload"]["hold_ms"] == 40
    result = evidence["dispatch_receipt"]["payload"]["controller_result"]
    assert result["directions"] == ["move_right"] and result["hold_ms"] == 40
    assert result["effect_truth"] == "EFFECT_UNKNOWN"


def test_workbench_edit_save_reopen_and_run(shell, app, owner, tmp_path, monkeypatch):
    from automation_studio.ui_qt import main_window
    from automation_studio.ui_qt import runtime_worker

    window = shell
    window._run_output_dir = tmp_path / "qt_reports"
    monkeypatch.setattr(main_window, "reserve_canonical_application_run", owner.reserve)
    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: owner)
    captured = []

    def execute_worker(ticket, **kwargs):
        outcome = owner.execute(ticket, services=isolated_services(), **kwargs)
        captured.append(outcome)
        return outcome

    monkeypatch.setattr(runtime_worker, "execute_canonical_application_run", execute_worker)
    path = save_example(tmp_path)
    project = load_blueprint_v2(path)
    links = [edge for edge in project.edges if "module" in (edge.src_node, edge.dst_node)]
    project.nodes = [node for node in project.nodes if node.id != "module"]
    project.edges = [edge for edge in project.edges if edge not in links]
    save_blueprint_v2(project, path)
    document = window.load_project(path)
    window._add_node_from_spec(window.registry.get("task.module_reference"))
    module = next(node for node in window.project.nodes if node.spec == "task.module_reference")
    panel = window.details
    panel._param_widgets["intent_kind"][1].setCurrentText("custom")
    panel._param_widgets["behavior"][1].setCurrentText("定时方向保持")
    panel._param_widgets["direction"][1].setCurrentText("右下")
    panel._param_widgets["hold_ms"][1].setText("55")
    panel._emit_apply_node_update()
    for edge in links:
        window._create_edge_from_ports(
            SimpleNamespace(node_id=module.id if edge.src_node == "module" else edge.src_node,
                            port_name=edge.src_port, layer=edge.kind),
            SimpleNamespace(node_id=module.id if edge.dst_node == "module" else edge.dst_node,
                            port_name=edge.dst_port, layer=edge.kind),
        )
    window.save_project()
    assert window.close_document(document.document_id)
    window.load_project(path)
    binding = compile_saved_blueprint_product(path).plan.node_map()["invoke"].params[TIMED_DIRECTIONAL_BINDING_PARAM]
    assert binding["payload_defaults"]["directions"] == ["move_right", "move_down"]
    assert binding["payload_defaults"]["hold_ms"] == 55
    assert not window.runtime_command_island.live_test_enabled()
    window.run_runtime_plan()
    deadline = time.monotonic() + 12
    while window._runtime_worker_is_running() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    app.processEvents()
    assert not window._runtime_worker_is_running() and len(captured) == 1
    assert captured[0].receipt.ok, captured[0].receipt.error
    result = captured[0].result.goal_dispatch_results["invoke"]["dispatch_receipt"]
    assert result["detail"] == "TIMED_DIRECTIONAL_ACTION_SIMULATED"
