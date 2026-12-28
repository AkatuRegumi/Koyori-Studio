from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import time

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Resource, BlueprintV2Watcher, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring
from automation_studio.global_watcher_scheduler import GlobalWatcherObservation, GlobalWatcherScheduler
from automation_studio.nodes import default_registry
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON, read_canonical_run_evidence, read_run_battle_detail,
    read_run_battle_report, write_run_reports,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest, extract_selected_graph_to_subblueprint,
)
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_canonical_ocr_window_client_product import _provider_registry
from tests.test_default_behavior_handoff import save_handoff_example
from tests.test_task_flow_timed_directional_action import execute, isolated_inputs, isolated_services, owner


COLORS = {"a": (220, 35, 180), "b": (30, 190, 75), "ack": (41, 122, 237)}
POINTS = {"a": (40, 24), "b": (80, 24), "ack": (138, 24)}


def add_observer(project, node_id, channel, *, watcher=True):
    point = POINTS[channel]
    color = "#%02x%02x%02x" % COLORS[channel]
    project.nodes.extend([
        BlueprintV2Node(node_id, "watcher.color_match" if watcher else "vision.color_match",
                        params={"coordinate_space": "window_client"}),
        BlueprintV2Node(f"{node_id}_points", "resource.color_point_set", params={
            "points": [{"x": point[0], "y": point[1], "color": color}], "space": "window_client",
        }),
    ])
    project.edges.extend([
        BlueprintV2Edge(f"{node_id}_capture", "resource", "source", "capture_source", node_id, "capture_source"),
        BlueprintV2Edge(f"{node_id}_points", "resource", f"{node_id}_points", "color_points", node_id, "color_points"),
    ])


def watched_project(tmp_path, *, phase_change=False, failure=False):
    path, extracted = save_handoff_example(tmp_path, departure=phase_change, failure=failure)
    project = extracted.project
    next(resource for resource in project.resources if resource.id == "policy").value["max_actions"] = 64
    project.nodes.append(BlueprintV2Node("source", "resource.capture_source", params={"resource_id": "window"}))
    project.resources.append(BlueprintV2Resource("window", "capture_source", value={
        "schema": "capture_source_resource_v0_1", "source_id": "window", "source_kind": "window_client",
        "target_role": "primary", "coordinate_space": "window_client",
        "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
    }))
    add_observer(project, "watch_a", "a")
    gate = next(node for node in project.nodes if node.id == "yield_default")
    gate.params["trigger_mode"] = "watcher"
    next(edge for edge in project.edges if edge.id == "started").dst_node = gate.id
    child = next(iter(extracted.child_inputs["conditional_action_instance"]))
    project.edges.extend([
        BlueprintV2Edge("release_to_child", "exec", gate.id, "released", *child),
        BlueprintV2Edge("watch_ends", "exec", gate.id, "skipped", "done", "exec_in"),
    ])
    project.settings.update(global_watcher_scheduler_enabled=True, max_steps=120)
    project.watchers.append(BlueprintV2Watcher(
        id="a", name="Condition A", watch_node="watch_a", action="handoff", target_node=gate.id,
        scope="inline", priority=80, interval_ms=50, stable_hits=1 if phase_change else 2, cooldown_ms=220,
    ))
    if phase_change:
        add_departed_phase(path, project)
    elif not failure:
        add_postcondition(project)
    save_blueprint_v2(project, path)
    return path


def add_postcondition(project):
    add_observer(project, "postcondition", "ack", watcher=False)
    next(edge for edge in project.edges if edge.id == "return").dst_node = "postcondition"
    project.nodes.append(BlueprintV2Node("postcondition_failed", "task.default_return", params={"resume_default": False}))
    project.edges.extend([
        BlueprintV2Edge("post_ok", "exec", "postcondition", "success", "return_default", "exec_in"),
        BlueprintV2Edge("post_refused", "exec", "postcondition", "failure", "postcondition_failed", "exec_in"),
        BlueprintV2Edge("post_release", "data", "yield_default", "handoff", "postcondition_failed", "handoff"),
        BlueprintV2Edge("post_end", "exec", "postcondition_failed", "finished", "done", "exec_in"),
    ])


def add_departed_phase(path, project):
    nodes = {node.id: node for node in project.nodes}
    shadow = replace(deepcopy(nodes["yield_default"]), id="shadow")
    project.nodes.append(shadow)
    add_observer(project, "watch_shadow", "a")
    project.watchers.append(replace(project.watchers[0], id="shadow", name="Competing condition",
                                    watch_node="watch_shadow", target_node="shadow", priority=10))
    project.edges.extend([
        BlueprintV2Edge("shadow_identity", "data", "invoke", "inflight_task", "shadow", "default_dispatch"),
        BlueprintV2Edge("shadow_route", "exec", "shadow", "released", "done", "exec_in"),
    ])
    next(edge for edge in project.edges if edge.id == "started").dst_node = "shadow"
    next(edge for edge in project.edges if edge.id == "finish").dst_node = "goal_b"

    copied = {"goal", "module", "invoke"}
    for key in copied:
        node = deepcopy(nodes[key])
        node.id += "_b"
        if key == "module":
            node.params["direction"] = "右"
        project.nodes.append(node)
    for edge in tuple(project.edges):
        if edge.dst_node in copied and edge.id != "restart":
            project.edges.append(replace(edge, id=edge.id + "_b", dst_node=edge.dst_node + "_b",
                                         src_node=edge.src_node + "_b" if edge.src_node in copied else edge.src_node))
    project.nodes.extend([
        BlueprintV2Node("yield_b", "task.default_handoff", params={"trigger_mode": "watcher"}),
        BlueprintV2Node("body_b", "input.key_down", params={"key": "q"}),
        BlueprintV2Node("return_b", "task.default_return", params={"resume_default": False}),
    ])
    add_observer(project, "watch_b", "b")
    project.watchers.append(BlueprintV2Watcher(
        id="b", name="Condition B", watch_node="watch_b", action="handoff", target_node="yield_b",
        scope="departed", interval_ms=50, cooldown_ms=0,
    ))
    project.edges.extend([
        BlueprintV2Edge("wait_b", "exec", "invoke_b", "dispatched", "yield_b", "exec_in"),
        BlueprintV2Edge("identity_b", "data", "invoke_b", "inflight_task", "yield_b", "default_dispatch"),
        BlueprintV2Edge("release_b", "exec", "yield_b", "released", "body_b", "exec_in"),
        BlueprintV2Edge("result_b", "exec", "body_b", "success", "return_b", "exec_in"),
        BlueprintV2Edge("returned_b", "data", "yield_b", "handoff", "return_b", "handoff"),
        BlueprintV2Edge("finish_b", "exec", "return_b", "finished", "done", "exec_in"),
        BlueprintV2Edge("body_policy_b", "resource", "policy_ref", "supervised_desktop_io_policy",
                        "body_b", "supervised_desktop_io_policy"),
        BlueprintV2Edge("body_transport_b", "resource", "output_ref", "output_transport", "body_b", "output_transport"),
    ])
    extracted = extract_selected_graph_to_subblueprint(
        project, parent_path=path, registry=default_registry(), selected_node_ids=["body_b"],
        request=SelectedGraphSubBlueprintRequest(module_id="phase_b_task", display_name="Phase B task"),
    )
    project.nodes = extracted.parent_candidate.nodes
    project.edges = extracted.parent_candidate.edges
    project.subblueprints = extracted.parent_candidate.subblueprints
    project.subblueprint_instances = extracted.parent_candidate.subblueprint_instances


class PanelPixels:
    def __init__(self, visible):
        self.visible = visible
        self.calls = 0

    def is_available(self):
        return True

    def capture_frame(self, *, region=None, frame_id=1):
        self.calls += 1
        pixels = bytearray(b"\x10\x20\x30" * (320 * 240))
        for channel in self.visible(self.calls):
            x, y = POINTS[channel]
            start = (y * 320 + x) * 3
            pixels[start:start + 3] = bytes(COLORS[channel])
        return FrameSnapshot(320, 240, "RGB", bytes(pixels), 960, self.calls,
                             provider_id="wgc_window", coordinate_space="window_client",
                             region=(0, 0, 320, 240), captured_at_monotonic=time.monotonic(),
                             metadata={"synthetic_test": True})

    def close(self, reason=""):
        pass


def _double_tap_project(
    tmp_path: Path,
    *,
    direction: str = "右",
    arrows: bool = False,
    hold_ms: int = 80,
    tap_hold_ms: int = 25,
    tap_gap_ms: int = 35,
    execution_mode: str = "continuous",
    run_budget_mode: str = "continuous",
) -> Path:
    path = watched_project(tmp_path)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(
        direction=direction,
        hold_ms=hold_ms,
        action_mode="double_tap_hold",
        tap_hold_ms=tap_hold_ms,
        tap_gap_ms=tap_gap_ms,
    )
    nodes["invoke"].params["default_execution_mode"] = execution_mode
    if arrows:
        profile = next(r for r in project.resources if r.id == "controls")
        profile.value["profile_id"] = "test_arrows_profile"
        for item in profile.value["bindings"]:
            if item["semantic_action"].startswith("move_"):
                item["binding"] = item["semantic_action"].removeprefix("move_")
    project.watchers[0].stable_hits = 1
    project.watchers[0].interval_ms = 50
    project.watchers[0].cooldown_ms = 100
    project.settings["run_budget_mode"] = run_budget_mode
    project.settings["max_steps"] = 200
    save_blueprint_v2(project, path)
    return path


def recording_services(service, pixels):
    services = isolated_services(service)
    return replace(services, capture_provider_registry=_provider_registry(pixels),
                   capture_window_service=services.input_window_service)


def assert_released_before_children(outcome, pairs):
    entries = outcome.view_model.run_trace.entries
    audit = [(event.event, event.node_id) for event in entries]
    for gate, child in pairs:
        releases = [i for i, event in enumerate(audit) if event == ("default_handoff_release", gate)]
        starts = [i for i, event in enumerate(audit) if event == ("node_enter", child)]
        assert len(releases) == len(starts) > 0
        assert all(released < started for released, started in zip(releases, starts))


@pytest.mark.parametrize("continuous", [False, True])
def test_two_rearmed_events_in_one_canonical_run(owner, tmp_path, monkeypatch, continuous):
    path = watched_project(tmp_path)
    if continuous:
        project = load_blueprint_v2(path)
        project.settings["run_budget_mode"] = "continuous"
        save_blueprint_v2(project, path)
    keys, ports = isolated_inputs(monkeypatch)
    observed = 0

    def visible(_count):
        nonlocal observed
        if "q" in ports.held:
            # Acknowledgment does not clear the still-visible trigger.
            return ("a", "ack")
        observed += 1
        return ("a",) if observed <= 7 or observed >= 10 else ()

    pixels = PanelPixels(visible)
    services = recording_services(keys, pixels)
    ticket = execute(owner, path, services, reserved=True)
    key_down = ports.keyDown

    def observe_key(key):
        assert not ports.held
        key_down(key)
        if sum(event["action"] == "key_down" and event["key"] == "d" for event in ports.events) == 3:
            owner.command(ticket.run_id, "stop", reason="after second handoff")

    ports.keyDown = observe_key
    outcome = owner.execute(ticket, services=services)
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error
    assert [event["key"] for event in ports.events] == list("ddqqddqqdd")
    assert outcome.receipt.unique_runner and outcome.receipt.standard_compiler
    scheduler = outcome.result.global_watcher_scheduler
    assert scheduler["jump_requests"] == 0
    assert scheduler["states"]["a"]["triggers"] == 2
    assert scheduler["states"]["a"]["suppressed_disarmed"] > 0
    assert any(entry["event"] == "watcher_rearmed" for entry in scheduler["events"])
    assert sum(event.node_id == "postcondition" and event.outcome == "success" for event in outcome.result.trace) == 2
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    assert_released_before_children(outcome, [("yield_default", "conditional_action_instance/condition_input")])
    assert not ports.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    written = write_run_reports(outcome.result, project_path=str(path), output_dir=tmp_path / "reports",
                                canonical_outcome=outcome, include_project_mirror=False)
    archive = written[CANONICAL_RUN_EVIDENCE_JSON]
    report = read_run_battle_report(archive)
    assert (report["run_id"], report["state"], report["effect_state"], report["input_release"]) == (
        outcome.run_id, "stopped", "UNVERIFIED", True)
    assert report["handoffs"] == {"a": 2}
    handoff_events = [row for row in report["timeline"] if row["event"].startswith("default_handoff_")]
    assert [row["event"] for row in handoff_events] == [
        "default_handoff_requested", "default_handoff_release", "default_handoff_return",
    ] * 2
    for row in handoff_events[1::3]:
        assert row["watcher_id"] == "a" and row["frame_id"]
        assert row["outcome"] == "released"
        assert '"release_confirmed": true' in read_run_battle_detail(archive, outcome.run_id, row["evidence_ref"])
    assert [row["outcome"] for row in handoff_events[2::3]] == ["resume", "resume"]
    if continuous:
        history = owner._task_journal.read()["history"][-1]
        assert history["run_id"] == outcome.run_id
        handoffs = [step for step in history["steps"] if "handoff" in step]
        assert len(handoffs) == 2 and all(step["handoff"]["release_confirmed"] for step in handoffs)
        inputs = [step for step in history["steps"] if "input_result" in step]
        assert [step["input_result"]["action"] for step in inputs] == ["key_down", "key_down"]


@pytest.mark.parametrize("continuous", [False, True])
def test_priority_and_phase_scope_control_two_distinct_children(owner, tmp_path, monkeypatch, continuous):
    path = watched_project(tmp_path, phase_change=True)
    if continuous:
        project = load_blueprint_v2(path)
        project.settings["run_budget_mode"] = "continuous"
        save_blueprint_v2(project, path)
    service, ports = isolated_inputs(monkeypatch)
    services = recording_services(service, PanelPixels(lambda count: tuple(COLORS)))
    outcome = execute(owner, path, services)
    assert outcome.receipt.run_state == "completed", outcome.receipt.error
    assert [event["key"] for event in ports.events] == list("aaeeddqq")
    assert outcome.result.data_outputs["return_default"]["reason"] == "DEFAULT_BEHAVIOR_PHASE_CHANGED"
    assert outcome.result.data_outputs["yield_default"]["handoff"]["watcher_evidence"]["scope"] == "inline"
    assert outcome.result.data_outputs["yield_b"]["handoff"]["watcher_evidence"]["scope"] == "departed"
    scheduler = outcome.result.global_watcher_scheduler
    assert scheduler["states"]["a"]["triggers"] == 1
    assert scheduler["states"]["shadow"]["triggers"] == 1
    assert scheduler["states"]["shadow"]["polls"] == 1
    assert scheduler["states"]["b"]["triggers"] == 1
    assert outcome.result.condition_handoff_counts == {"a": 1, "b": 1}
    assert any(event.event == "global_watcher_handoff_candidate" and event.detail == "competing_condition"
               for event in outcome.view_model.run_trace.entries)
    assert_released_before_children(outcome, [("yield_default", "conditional_action_instance/condition_input"),
                                              ("yield_b", "phase_b_task_instance/body_b")])
    assert not ports.held and outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    reports = write_run_reports(outcome.result, project_path=str(path), output_dir=tmp_path / "reports",
                                canonical_outcome=outcome, include_project_mirror=False)
    summary = json.loads(reports["run_summary.json"].read_text(encoding="utf-8"))
    assert summary["condition_handoff_counts"] == {"a": 1, "b": 1}
    assert summary["skill_dispatch_receipt_counts"]
    assert summary["effect_state"] == "UNVERIFIED"
    assert summary["terminal_input_release_confirmed"]
    archive = reports[CANONICAL_RUN_EVIDENCE_JSON]
    assert read_canonical_run_evidence(archive)["receipt"] == outcome.receipt.to_dict()
    report = read_run_battle_report(archive)
    assert report["handoffs"] == {"a": 1, "b": 1}
    transitions = [(row["event"], row["node_id"]) for row in report["timeline"]]
    phase_switch = next(i for i, row in enumerate(report["timeline"])
                        if row["event"] == "state_transition" and "departed" in row["detail"])
    assert transitions.index(("default_handoff_release", "yield_default")) < phase_switch
    assert phase_switch < transitions.index(("default_handoff_release", "yield_b"))
    history = next(row for row in owner._task_journal.read()["history"] if row["run_id"] == outcome.run_id)
    transitions = [step["state_transition"] for step in history["steps"] if "state_transition" in step]
    assert any(transition["scope"] == "departed" for transition in transitions)


def test_scheduler_keeps_budget_and_uses_only_distinct_live_observations():
    definition = BlueprintV2Watcher("w", "W", watch_node="watch", action="handoff", target_node="gate",
                                    interval_ms=50, cooldown_ms=1000, stable_hits=2, max_event_age_ms=100)
    scheduler = GlobalWatcherScheduler([definition], run_id="test", enabled=True,
                                       max_jump_requests=32, now_monotonic=10.0)
    scheduler.start()

    def tick(now, found, *, captured_at=None, epoch=0, entered=0.0, ok=True):
        return scheduler.tick(lambda _watcher, _frame: GlobalWatcherObservation(
            ok, found, {"frame_id": str(now), "captured_at_monotonic": now if captured_at is None else captured_at},
        ), now_monotonic=now, active_scope="a", phase_epoch=epoch, phase_entered_at=entered,
            handoff_targets=frozenset({"gate"}))

    assert not tick(10.0, True)
    assert not tick(10.1, True, captured_at=10.0)
    trigger = tick(10.2, True)[0]
    assert not trigger.fresh(10.21, 1)
    assert not trigger.fresh(10.31, 0)
    assert not tick(10.3, False, ok=False)  # Capture failure cannot rearm it.
    assert not tick(10.4, True)
    assert not tick(10.5, False)
    assert not tick(10.6, True)
    assert scheduler.snapshot()["states"]["w"]["suppressed_cooldown"] == 1
    for index in range(40):
        start = 12.0 + index * 1.25
        assert not tick(start, False)
        assert not tick(start + .1, True)
        assert len(tick(start + .2, True)) == 1
    assert not tick(100.0, False, captured_at=99.95, epoch=1, entered=99.98)
    stats = scheduler.snapshot()
    assert stats["states"]["w"]["last_outcome"] == "unqualified_observation"
    assert stats["trigger_count"] == 41 and stats["jump_requests"] == 0 and stats["max_jump_requests"] == 32


def test_workbench_creates_watcher_saves_scope_and_runs_configuration(shell, owner, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog

    path = watched_project(tmp_path)
    source = load_blueprint_v2(path)
    source.watchers = []
    source.settings["global_watcher_scheduler_enabled"] = False
    next(node for node in source.nodes if node.id == "yield_default").params["trigger_mode"] = "flow"
    next(edge for edge in source.edges if edge.id == "started").dst_node = "wait"
    save_blueprint_v2(source, path)
    shell.load_project(path)
    shell.selected_node_id = "watch_a"

    def author_watcher(dialog):
        assert dialog.trigger_mode.currentData() == "flow"
        dialog.handoff.setCurrentIndex(dialog.handoff.findData("yield_default"))
        dialog.trigger_mode.setCurrentIndex(dialog.trigger_mode.findData("watcher"))
        dialog.watch_scope.setText("inline")
        dialog.watch_numbers["stable_hits"].setValue(1)
        dialog.apply_button.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        return dialog.result()

    monkeypatch.setattr(ConditionalTaskDialog, "exec", author_watcher)
    shell.edit_conditional_task_dialog()
    assert shell.project.settings["global_watcher_scheduler_enabled"]
    shell.save_project()
    saved = load_blueprint_v2(path)
    dialog = ConditionalTaskDialog(ConditionalTaskAuthoring(saved, default_registry(), path), "watch_a")
    assert dialog.trigger_mode.currentData() == "watcher"
    assert dialog.watch_scope.text() == "inline" and dialog.watch_numbers["stable_hits"].value() == 1
    service, _ports = isolated_inputs(monkeypatch)
    outcome = execute(owner, path, recording_services(service, PanelPixels(lambda _: ("a", "ack"))), timeout_ms=600)
    assert outcome.receipt.unique_runner
    assert outcome.result.global_watcher_scheduler["states"][saved.watchers[0].id]["triggers"] == 1


@pytest.mark.parametrize("boundary", ["stop", "window", "authorization", "unconfirmed", "stale", "postcheck"])
def test_watched_handoff_refuses_unsafe_dispatch_or_reentry(owner, tmp_path, monkeypatch, boundary):
    path = watched_project(tmp_path)
    project = load_blueprint_v2(path)
    project.watchers[0].stable_hits = 1
    if boundary == "stale":
        project.watchers[0].max_event_age_ms = 120
    save_blueprint_v2(project, path)
    service, ports = isolated_inputs(monkeypatch)
    services = recording_services(service, PanelPixels(lambda _: ("a",)))
    window_valid = True
    now_ms = 1_000_000
    validate = services.window_target_lease_validator
    services = replace(services, input_now_ms=lambda: now_ms,
                       window_target_lease_validator=lambda lease: validate(lease) if window_valid else None)
    ticket = execute(owner, path, services, reserved=True)
    key_up = ports.keyUp

    def after_release(key):
        nonlocal window_valid, now_ms
        key_up(key)
        if key != "d":
            return
        if boundary == "stop":
            owner.command(ticket.run_id, "stop", reason="while releasing default")
        elif boundary == "window":
            window_valid = False
        elif boundary == "authorization":
            now_ms += 1_000_000
        elif boundary == "stale":
            time.sleep(.15)

    ports.keyUp = after_release
    ports.fault = "up" if boundary == "unconfirmed" else ""
    outcome = owner.execute(ticket, services=services)
    down = [event["key"] for event in ports.events if event["action"] == "key_down"]
    assert down == (["d", "q"] if boundary == "postcheck" else ["d"]), outcome.receipt.error
    if boundary == "postcheck":
        assert outcome.result.data_outputs["postcondition_failed"]["reason"] == "CONDITIONAL_EXIT_WITHOUT_RESUME"
    else:
        reason = {
            "stop": "run_control stopped",
            "window": "PRODUCT_TARGET_IDENTITY_MISMATCH",
            "authorization": "TIME_BUDGET_EXHAUSTED",
            "unconfirmed": "DEFAULT_HANDOFF_RELEASE_UNCONFIRMED",
            "stale": "WATCHER_HANDOFF_EVENT_EXPIRED_AFTER_RELEASE",
        }[boundary]
        assert reason in outcome.receipt.error
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is (boundary != "unconfirmed")


@pytest.mark.parametrize("mode", ["disabled", "monitor_scope_disabled", "legacy_jump"])
def test_normal_host_requires_opt_in_and_never_enables_legacy_jump(owner, tmp_path, monkeypatch, mode):
    path = watched_project(tmp_path)
    project = load_blueprint_v2(path)
    if mode == "disabled":
        project.settings["global_watcher_scheduler_enabled"] = False
    elif mode == "monitor_scope_disabled":
        project.settings["state_machine"] = {"scopes": [{"id": "inline", "enabled": False}]}
    else:
        project.watchers[0].action = "jump"
        project.watchers[0].scope = "global"
    save_blueprint_v2(project, path)
    service, ports = isolated_inputs(monkeypatch)
    pixels = PanelPixels(lambda _: ("a",))
    outcome = execute(owner, path, recording_services(service, pixels))
    assert pixels.calls == 0 and all(entry["key"] == "d" for entry in ports.events)
    if mode == "legacy_jump":
        assert outcome.receipt.error == "GLOBAL_WATCHER_JUMP_NOT_AVAILABLE_IN_CANONICAL_RUN"
        assert not ports.events
