from dataclasses import replace
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationAdmissionError
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring
from automation_studio.nodes import default_registry
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest, extract_selected_graph_to_subblueprint,
)
from tests.test_task_flow_timed_directional_action import execute, isolated_inputs, isolated_services, owner
from tests.test_blueprint_debug_navigation import app


def save_handoff_example(tmp_path: Path, *, departure=False, failure=False, explicit_release=False):
    project = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json")
    project.name = "Scoped task departure" if departure else "Default direction and conditional key"
    project.nodes[1].params.update(direction="左" if departure else "右", hold_ms=4000)
    project.nodes[2].params.update(runner_managed_inflight=True)
    project.nodes.extend([
        BlueprintV2Node("wait", "core.wait", "Observation boundary", params={"seconds": 0.12}),
        BlueprintV2Node("condition", "logic.branch", "Condition", params={"default_condition": True}),
        BlueprintV2Node("yield_default", "task.default_handoff", "Yield direction"),
        BlueprintV2Node("condition_input", "input.key_down", "Hold on condition", params={"key": "e" if departure else "q"}),
        BlueprintV2Node("return_default", "task.default_return", "Return from condition"),
    ])
    project.edges = [edge for edge in project.edges if edge.id != "invoke-done"]
    project.edges.extend([
        BlueprintV2Edge("started", "exec", "invoke", "dispatched", "wait", "exec_in"),
        BlueprintV2Edge("checked", "exec", "wait", "success", "condition", "exec_in"),
        BlueprintV2Edge("hit", "exec", "condition", "true", "condition_input", "exec_in"),
        BlueprintV2Edge("miss", "exec", "condition", "false", "done", "exec_in"),
        BlueprintV2Edge("finish", "exec", "return_default", "finished", "done", "exec_in"),
        BlueprintV2Edge("restart", "exec", "return_default", "resume", "invoke", "exec_in"),
        BlueprintV2Edge("default-identity", "data", "invoke", "inflight_task", "yield_default", "default_dispatch"),
        BlueprintV2Edge("handoff-receipt", "data", "yield_default", "handoff", "return_default", "handoff"),
        BlueprintV2Edge("child-policy", "resource", "policy_ref", "supervised_desktop_io_policy",
                        "condition_input", "supervised_desktop_io_policy"),
        BlueprintV2Edge("child-transport", "resource", "output_ref", "output_transport", "condition_input", "output_transport"),
    ])
    child_nodes = ["condition_input"]
    child_exit = "condition_input"
    child_outcome = "success"
    if departure:
        project.nodes.append(BlueprintV2Node("depart", "state.transition", "Depart current phase",
            params={"to_state": "departed", "scope": "departed"}))
        project.edges.append(BlueprintV2Edge("depart", "exec", child_exit, "success", "depart", "exec_in"))
        child_nodes.append("depart")
        child_exit = "depart"
    if failure:
        if explicit_release:
            project.nodes.append(BlueprintV2Node("verify", "input.key_up", "Release child key", params={"key": "q"}))
            for source, port in (("policy_ref", "supervised_desktop_io_policy"), ("output_ref", "output_transport")):
                project.edges.append(BlueprintV2Edge("verify-" + source, "resource", source, port, "verify", port))
        else:
            project.nodes.append(BlueprintV2Node("verify", "state.assert", "Required state is absent",
                params={"expected_state": "ready"}))
        project.edges.append(BlueprintV2Edge("verify", "exec", child_exit, "success", "verify", "exec_in"))
        child_nodes.append("verify")
        child_exit, child_outcome = "verify", "failure"
        next(node for node in project.nodes if node.id == "return_default").params["resume_default"] = False
    project.edges.append(BlueprintV2Edge("return", "exec", child_exit, child_outcome, "return_default", "exec_in"))
    path = tmp_path / "conditional.blueprint_v2.json"
    save_blueprint_v2(project, path)
    registry = default_registry()
    child = extract_selected_graph_to_subblueprint(
        project, parent_path=path, registry=registry, selected_node_ids=child_nodes,
        request=SelectedGraphSubBlueprintRequest(module_id="conditional_action", display_name="Conditional action"),
    )
    graph = ConditionalTaskAuthoring(child.parent_candidate, registry, path)
    return path, graph


def apply_handoff(path, graph):
    child_id = next(iter(graph.child_inputs))
    entry = next(iter(graph.child_inputs[child_id]))
    project = graph.candidate({
        ("condition", "true"): ("yield_default", "exec_in"),
        ("yield_default", "released"): entry,
        ("yield_default", "skipped"): ("done", "exec_in"),
    }, {})
    save_blueprint_v2(project, path)


@pytest.mark.parametrize("departure", [False, True], ids=["resume_then_stop", "phase_changed"])
def test_saved_handoff_releases_before_child_and_reevaluates_resume(owner, tmp_path, monkeypatch, departure):
    path, graph = save_handoff_example(tmp_path, departure=departure)
    apply_handoff(path, graph)
    service, ports = isolated_inputs(monkeypatch)
    services = isolated_services(service)
    ticket = execute(owner, path, services, reserved=True)
    default_key, child_key = ("a", "e") if departure else ("d", "q")
    key_down = ports.keyDown

    def observe_key(key):
        assert not ports.held
        key_down(key)
        if key == default_key and len(ports.events) == 5:
            assert owner.command(ticket.run_id, "stop", reason="after resumed key down").accepted

    ports.keyDown = observe_key
    outcome = owner.execute(ticket, services=services)
    canonical = outcome.receipt
    assert canonical.standard_compiler and canonical.unique_runner
    assert canonical.run_state == ("completed" if departure else "stopped"), canonical.error
    events = [(entry["action"], entry["key"]) for entry in ports.events]
    expected = [("key_down", default_key), ("key_up", default_key), ("key_down", child_key), ("key_up", child_key)]
    assert events == (expected if departure else expected + expected[:2])
    handoff = outcome.result.data_outputs["yield_default"]["handoff"]
    assert handoff["release_confirmed"]
    assert handoff["cancellation_receipt"]["status"] == "CANCELLED"
    old_result = handoff["cancellation_receipt"]["task_result"]["controller_result"]
    assert old_result["input_clean"] and old_result["effect_truth"] == "EFFECT_UNKNOWN"
    assert [row["phase"] for row in old_result["input_receipts"]] == ["key_down", "key_up", "cancelled_during_hold"]
    assert outcome.result.data_outputs["return_default"]["reason"] == (
        "DEFAULT_BEHAVIOR_PHASE_CHANGED" if departure else "DEFAULT_BEHAVIOR_REENTRY_ADMITTED"
    )
    assert outcome.result.visited.count("conditional_action_instance/condition_input") == 1
    events = [(event.event, event.node_id) for event in outcome.view_model.run_trace.entries]
    assert events.index(("default_handoff_release", "yield_default")) < events.index(
        ("node_enter", "conditional_action_instance/condition_input")
    )
    assert not ports.held and canonical.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert canonical.semantic_verification["state"] == "UNVERIFIED"


def test_card_saves_and_reads_handoff(app, tmp_path):
    from PySide6.QtWidgets import QDialog
    from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog

    path, graph = save_handoff_example(tmp_path)
    dialog = ConditionalTaskDialog(graph, "condition")
    dialog.handoff.setCurrentIndex(dialog.handoff.findData("yield_default"))
    dialog.entry.setCurrentIndex(1)
    dialog.apply_button.click()
    assert dialog.result() == QDialog.Accepted, dialog.status.text()
    save_blueprint_v2(dialog.candidate, path)
    reopened = ConditionalTaskAuthoring(load_blueprint_v2(path), default_registry(), path)
    dialogue = ConditionalTaskDialog(reopened, "condition")
    assert dialogue.handoff.currentData() == "yield_default"
    assert dialogue.entry.currentData()[0] == "conditional_action_instance"
    assert compile_saved_blueprint_product(path).plan.node_map()["yield_default"].op == "default_behavior_handoff"


def test_compiler_rejects_resume_into_other_behavior(tmp_path):
    path, graph = save_handoff_example(tmp_path)
    next(edge for edge in graph.project.edges if edge.id == "restart").dst_node = "done"
    with pytest.raises(ValueError, match="DEFAULT_HANDOFF_BINDING_INVALID"):
        apply_handoff(path, graph)


@pytest.mark.parametrize("return_through_boundary", [True, False])
def test_failed_child_releases_held_key_and_cannot_directly_restart(owner, tmp_path, monkeypatch, return_through_boundary):
    path, graph = save_handoff_example(tmp_path, failure=True)
    if not return_through_boundary:
        edge = next(edge for edge in graph.project.edges if edge.id == "return")
        edge.dst_node = "invoke"
    apply_handoff(path, graph)
    service, ports = isolated_inputs(monkeypatch)
    outcome = execute(owner, path, isolated_services(service))
    assert [event["key"] for event in ports.events] == ["d", "d", "q", "q"]
    assert any(event.node_id == "conditional_action_instance/verify" and event.outcome == "failure"
               for event in outcome.result.trace)
    if return_through_boundary:
        assert outcome.result.visited[-1] == "done"
        assert outcome.result.data_outputs["return_default"]["reason"] == "CONDITIONAL_EXIT_WITHOUT_RESUME"
    else:
        assert "DEFAULT_BEHAVIOR_REENTRY_NOT_ADMITTED" in outcome.receipt.error
    assert not ports.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_same_host_recovery_releases_child_hold_through_original_transport(owner, app, tmp_path, monkeypatch):
    from automation_studio.services import input_service as native
    from automation_studio.ui_qt.widgets.safety_recovery_dialog import OperatorSafetyRecoveryDialog, QMessageBox

    path, graph = save_handoff_example(tmp_path, failure=True, explicit_release=True)
    transport = next(resource for resource in graph.project.resources if resource.id == "output")
    transport.value["backend_id"] = "bound_foreground_sendinput_scancode_pyautogui"
    apply_handoff(path, graph)
    service = native.InputService()
    services = isolated_services(service)
    validate = services.window_target_lease_validator
    native_events = []
    have_foreground = True
    correct_window = True

    def activation(hwnd, **_kwargs):
        assert hwnd == services.window_target_lease_provider("primary").resolved_hwnd
        return have_foreground, "fixture foreground belongs to another window" if not have_foreground else ""

    def event(key, *, key_up):
        nonlocal have_foreground
        native_events.append((key, key_up))
        if key == "q" and not key_up:
            have_foreground = False
        return {"key_up": key_up, "normalized_key": key, "sent_count": 1}

    def validate_window(lease):
        window = validate(lease)
        return window if correct_window else replace(window, process_id=window.process_id + 1)

    monkeypatch.setattr(native, "_activate_foreground_window_bounded", activation)
    monkeypatch.setattr(native, "_exact_foreground_preissue_check", activation)
    monkeypatch.setattr(native, "_windows_sendinput_scancode_event", event)
    monkeypatch.setattr(native, "_validated_target_process_id_for_integrity_check", lambda _r: (9001, {}))
    monkeypatch.setattr(native, "project_process_integrity_parity", lambda _pid: {"status": "compatible"})
    services = replace(services, window_target_lease_validator=validate_window)
    ticket = execute(owner, path, services, reserved=True)
    outcome = owner.execute(ticket, services=services)

    assert outcome.receipt.error == "CONDITIONAL_TASK_RELEASE_UNCONFIRMED"
    failed_up = outcome.result.input_results["conditional_action_instance/verify"]
    assert failed_up["error"].startswith("SENDINPUT_SCANCODE_FOREGROUND_ACTIVATION_FAILED:")
    assert failed_up["metadata"]["output_dispatch_lifecycle"]["issued_at_monotonic"] is None
    assert native_events == [("d", False), ("d", True), ("q", False)]
    cleanup = outcome.receipt.terminal_cleanup_receipt
    supervised = outcome.service_diagnostics["supervised_desktop_io"]
    assert cleanup["failed_participants"] == ["supervised_input"]
    assert cleanup["terminal_input_release_confirmed"] is False
    assert len(supervised["terminal_release_attempts"]) == 2
    assert all(not item["confirmed"] for item in supervised["terminal_release_attempts"])
    assert owner.active_run_ids() == ()
    status = owner.safety_recovery_snapshot()
    assert status["held_keys"] == ("q",)
    assert status["recovery_allowed"] is False
    assert status["owned_input_release_retry_available"] is True
    assert not owner.safety_recovery_snapshot(host_busy=True)["owned_input_release_retry_available"]

    with pytest.raises(CanonicalApplicationAdmissionError, match="SAFETY_RECOVERY_STALE_RUN_ID"):
        owner.recover_quarantine(operator_confirmed=True, expected_blocked_run_id="another-run")
    with pytest.raises(CanonicalApplicationAdmissionError, match="PRODUCT_TARGET_PROCESS_MISMATCH"):
        correct_window = False
        owner.recover_quarantine(operator_confirmed=True)
    correct_window = True
    with pytest.raises(CanonicalApplicationAdmissionError, match="FOREGROUND_ACTIVATION_FAILED"):
        owner.recover_quarantine(operator_confirmed=True)
    assert native_events == [("d", False), ("d", True), ("q", False)]
    with pytest.raises(CanonicalApplicationAdmissionError, match="APPLICATION_SAFETY_QUARANTINED"):
        execute(owner, path, services, reserved=True)

    have_foreground = True
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_kw: None)
    dialog = OperatorSafetyRecoveryDialog(
        status_loader=owner.safety_recovery_snapshot,
        recover_submitter=lambda payload: owner.recover_quarantine(**payload),
    )
    assert not dialog.confirm_button.isEnabled()
    dialog.confirm_checkbox.setChecked(True)
    assert dialog.confirm_button.isEnabled()
    dialog.confirm_button.click()
    assert native_events == [("d", False), ("d", True), ("q", False), ("q", True)]
    verification = dialog.recovery_result["recovery"]["verification"]
    assert verification["physical_release_verified"] is True
    released, = verification["owned_input_release"]["release_attempts"]
    assert released["action"] == "key_up" and released["key"] == "q" and released["confirmed"]
    assert released["output_transport_id"] == transport.value["transport_id"]
    journal = owner._task_journal.read()
    assert journal["safety_recoveries"][-1]["verification"] == verification
    original = next(row for row in journal["history"] if row["run_id"] == ticket.run_id)
    assert original["input_safety_uncertain"] is True
    assert original["terminal_input_release_confirmed"] is False
    assert cleanup["terminal_input_release_confirmed"] is False
    assert len(supervised["terminal_release_attempts"]) == 2
    with pytest.raises(ValueError, match="ticket is not active"):
        owner.execute(ticket, services=services)
    with pytest.raises(CanonicalApplicationAdmissionError, match="SAFETY_RECOVERY_REQUIRES_NEW_RUN_ID"):
        owner.reserve(replace(ticket.request, requested_run_id=ticket.run_id))
    next_ticket = execute(owner, path, services, reserved=True)
    assert next_ticket.run_id != ticket.run_id
    owner.abort_reservation(next_ticket)


@pytest.mark.parametrize("boundary", [
    "continuous_hit", "stop_at_release", "unconfirmed_release", "window_changed", "authorization_elapsed",
])
def test_handoff_blocks_extra_input_at_each_boundary(owner, tmp_path, monkeypatch, boundary):
    path, graph = save_handoff_example(tmp_path)
    apply_handoff(path, graph)
    service, ports = isolated_inputs(monkeypatch)
    services = isolated_services(service)
    window_valid = True
    current_ms = 1_000_000
    validate = services.window_target_lease_validator

    def validate_window(lease):
        return validate(lease) if window_valid else None

    services = replace(services, window_target_lease_validator=validate_window, input_now_ms=lambda: current_ms)
    ticket = execute(owner, path, services, reserved=True)
    key_up = ports.keyUp

    def observe_release(key):
        nonlocal window_valid, current_ms
        key_up(key)
        if boundary == "stop_at_release":
            assert owner.command(ticket.run_id, "stop", reason="during handoff release").accepted
        if key == "q":
            if boundary == "window_changed":
                window_valid = False
            elif boundary == "authorization_elapsed":
                current_ms += 1_000_000

    ports.keyUp = observe_release
    ports.fault = "up" if boundary == "unconfirmed_release" else ""
    outcome = owner.execute(ticket, services=services)
    downs = [entry["key"] for entry in ports.events if entry["action"] == "key_down"]
    assert downs == {
        "continuous_hit": ["d", "q", "d"],
        "stop_at_release": ["d"],
        "unconfirmed_release": ["d"],
        "window_changed": ["d", "q"],
        "authorization_elapsed": ["d", "q"],
    }[boundary], outcome.receipt.error
    if boundary == "continuous_hit":
        assert any(event.detail == "DEFAULT_HANDOFF_ALREADY_HANDLED" for event in outcome.result.trace)
    elif boundary == "stop_at_release":
        assert outcome.receipt.run_state == "stopped"
    elif boundary == "unconfirmed_release":
        assert "DEFAULT_HANDOFF_RELEASE_UNCONFIRMED" in outcome.receipt.error
        assert not outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    else:
        assert outcome.result.data_outputs["return_default"]["reason"] == {
            "window_changed": "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_IDENTITY_MISMATCH",
            "authorization_elapsed": "SUPERVISED_DESKTOP_IO_TIME_BUDGET_EXHAUSTED",
        }[boundary]
    if boundary != "unconfirmed_release":
        assert not ports.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
