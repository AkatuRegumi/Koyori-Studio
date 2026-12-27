"""Recorded desktop inputs for the A4 canonical-run qualification command."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
import importlib
import sys
import time
from unittest.mock import patch

from automation_studio.a4_stability_acceptance import COMPLETED_CAPACITY, EVENT_CAPACITY, EXAMPLE
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Resource, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationAdmissionError, CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.game_control_profile import ControlBinding, GameControlProfile
from automation_studio.input_ownership import InputOwnership
from automation_studio.services.window_service import RectInfo
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from dev_harness.recorded_desktop import CrossAppDesktop, RecordedActivityBackend


CASES = (
    "complete", "takeover_key", "takeover_drag", "takeover_text", "stop", "cancel",
    "takeover_semantic", "focus_lost", "closed", "minimized", "expired", "old_generation", "topology",
)
REJECTIONS = {
    "focus_lost": "DESKTOP_HANDOFF_FOREGROUND_CHANGED",
    "closed": "DESKTOP_HANDOFF_TARGET_UNAVAILABLE",
    "minimized": "DESKTOP_HANDOFF_TARGET_UNAVAILABLE",
    "expired": "EXECUTION_SCOPE_TARGET_EXPIRED",
    "old_generation": "DESKTOP_HANDOFF_ACTION_TARGET_STALE",
    "topology": "EXECUTION_SCOPE_TOPOLOGY_CHANGED",
}


def _link(project, source, source_port, dest, dest_port, kind="exec"):
    project.edges.append(BlueprintV2Edge(
        f"a4_{source}_{source_port}_{dest}_{dest_port}", kind, source, source_port, dest, dest_port,
    ))


def _insert(project, before, node):
    edge = next(edge for edge in project.edges if edge.kind == "exec" and edge.dst_node == before)
    edge.dst_node = node.id
    project.nodes.append(node)
    _link(project, node.id, "success", before, "exec_in")


def _policy(project):
    return next(resource.value for resource in project.resources if resource.id == "policy")


def _input(project, node, action):
    for resource, port in (("output", "output_transport"), ("policy", "supervised_desktop_io_policy")):
        _link(project, resource, port, node, port, "resource")
    actions = _policy(project)["allowed_actions"]
    if action not in actions:
        actions.append(action)


def _blueprint(case, scope, left):
    project = load_blueprint_v2(EXAMPLE)
    if scope == "DISPLAY":
        monitor = 2 if left else 1
        project.settings["execution_scope"] = scope
        capture = next(resource.value for resource in project.resources if resource.id == "capture")
        capture.update(source_kind="display", monitor_index=monitor)
        _policy(project).update(capture_scope="monitor", monitor_index=monitor)
    _policy(project)["max_action_burst"] = 10
    if case.startswith("takeover_") or case in {"stop", "cancel", "timeout", "quarantine"}:
        _insert(project, "notepad_focus", BlueprintV2Node("hold", "input.key_down", params={"key": "shift"}))
        _input(project, "hold", "key_down")
        _policy(project)["allowed_actions"].append("key_up")
    if case == "timeout":
        _insert(project, "notepad_focus", BlueprintV2Node("long_wait", "core.wait", params={"seconds": 10}))
    elif case in {"takeover_drag", "quarantine"}:
        _insert(project, "notepad_focus", BlueprintV2Node("drag", "input.drag_target", params={"duration_ms": 64}))
        _input(project, "drag", "mouse_drag")
        for node, port, offset in (("drag_start", "from_target", 0), ("drag_end", "to_target", 20)):
            _insert(project, "drag", BlueprintV2Node(node, "target.from_recognition", params={"offset_x": offset}))
            _link(project, "notepad_before", "result", node, "recognition", "data")
            _link(project, node, "target", "drag", port, "data")
    elif case == "takeover_semantic":
        _insert(project, "notepad_focus", BlueprintV2Node(
            "semantic", "controller.bounded_verified_action_task",
            params={"semantic_action": "interact", "verification_path": "measurements.desktop_sample",
                    "verification_operator": "changed", "press_ms": 32, "max_attempts": 1},
        ))
        _insert(project, "semantic", BlueprintV2Node("semantic_target", "target.from_recognition"))
        _link(project, "notepad_before", "result", "semantic_target", "recognition", "data")
        _link(project, "semantic_target", "target", "semantic", "action_target", "data")
        profile = GameControlProfile("a4.mouse", (ControlBinding("interact", "mouse", "right"),))
        project.resources.append(BlueprintV2Resource("control", "game_control_profile", "Mouse hold", profile.to_dict()))
        project.nodes.append(BlueprintV2Node("control", "resource.game_control_profile", params={"resource_id": "control"}))
        _link(project, "control", "game_control_profile", "semantic", "game_control_profile", "resource")
        _input(project, "semantic", "mouse_down")
        _policy(project)["allowed_actions"].append("mouse_up")
    elif case == "old_generation":
        _insert(project, "notepad_focus", BlueprintV2Node("stale", "input.click_target"))
        _input(project, "stale", "mouse_click")
        _link(project, "calc_target", "target", "stale", "target", "data")
    elif case == "expired":
        _policy(project)["max_target_age_ms"] = 250
    return project


class TimedOwnership(InputOwnership):
    def reset_sample(self):
        self.trigger_time = None
        self.confirmed_at = None

    def _record(self, event, owner, **fields):
        super()._record(event, owner, **fields)
        if self.trigger_time is not None and self.confirmed_at is None and self.clean:
            self.confirmed_at = time.perf_counter()


class RecordedCase:
    """Inject at recorded device boundaries while keeping the canonical owner hot."""

    def __init__(self, desktop, case, ownership):
        self.desktop = desktop
        self.case = case
        self.ownership = ownership
        self.trigger_index = None

    def trigger(self, action):
        self.ownership.trigger_time = time.perf_counter()
        self.trigger_index = len(self.desktop.events)
        action()

    def install(self, host, ticket):
        desktop, case = self.desktop, self.case
        desktop.close_notepad = case == "closed"
        desktop.minimize_notepad = case == "minimized"
        desktop.blur_after_observation = case == "focus_lost"
        autogui = sys.modules["pyautogui"]
        key_down = autogui.keyDown
        mouse_down = desktop.mouse_down
        type_units = desktop.type_units
        recognize = desktop.recognize

        def record_key_down(key):
            key_down(key)
            if case in {"stop", "cancel"}:
                self.trigger(lambda: host.command(ticket.run_id, case, reason="A4 recorded control"))
            elif case == "takeover_key":
                self.trigger(lambda: desktop.activity.emit_physical("keyboard"))

        def record_mouse_down(button, **kwargs):
            mouse_down(button, **kwargs)
            if case in {"takeover_drag", "takeover_semantic", "quarantine"} and desktop.foreground == 202:
                desktop.fail_release = case == "quarantine"
                self.trigger(lambda: desktop.activity.emit_physical("mouse"))

        def record_unicode(units):
            count = type_units(units)
            if case == "takeover_text" and self.trigger_index is None:
                self.trigger(lambda: desktop.activity.emit_physical("keyboard"))
            return count

        def record_ocr(frame, request):
            result = recognize(frame, request)
            if request.node_id == "calc_before":
                if case == "expired":
                    time.sleep(0.4)
                elif case == "topology":
                    desktop.dpi = 120
            return result

        autogui.keyDown = record_key_down
        desktop.mouse_down = record_mouse_down
        desktop.type_units = record_unicode
        desktop.recognize = record_ocr
        if case == "takeover_text":
            # CrossAppDesktop installs the native stub before this case is bound.
            self.native_text = record_unicode

    def verify_interruption(self, report, row):
        if not self.case.startswith("takeover_") and self.case not in {"stop", "cancel", "quarantine"}:
            return
        if self.trigger_index is None:
            report.failures.append({"case": self.case, "check": "trigger_observed"})
            return
        after = self.desktop.events[self.trigger_index:]
        row["post_trigger_dispatches"] = sum(
            event[0] in {"down", "key_down", "move", "press", "text", "chord", "activate"} for event in after
        )
        if row["post_trigger_dispatches"]:
            report.failures.append({"case": self.case, "check": "zero_post_trigger_dispatch"})
        if self.case.startswith("takeover_") and row["terminal_input_release_confirmed"]:
            if self.ownership.confirmed_at is None:
                report.failures.append({"case": self.case, "check": "release_confirmation_observed"})
            else:
                report.timing.record(stages_ms={"takeover_to_release_ms": (
                    self.ownership.confirmed_at - self.ownership.trigger_time
                ) * 1000})


class Patches(ExitStack):
    """Use the existing fixture outside pytest."""

    def setattr(self, target, name, value=None):
        if isinstance(target, str):
            module, attribute = target.rsplit(".", 1)
            self.enter_context(patch.object(importlib.import_module(module), attribute, name))
        else:
            self.enter_context(patch.object(target, name, value))

    def setitem(self, target, key, value):
        self.enter_context(patch.dict(target, {key: value}))


def _execute(folder, case, scope, left, host, report, active_desktop):
    path = folder / f"{case}_{scope}_{'left' if left else 'main'}.blueprint_v2.json"
    if not path.exists():
        save_blueprint_v2(_blueprint(case, scope, left), path)
    with Patches() as patches:
        desktop = CrossAppDesktop(patches, left=left)
        active_desktop[0] = desktop
        request = CanonicalApplicationRunRequest(
            path, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
            run_timeout_ms=2000 if case == "timeout" else None, skip_wait=case != "timeout",
            event_retention=EVENT_CAPACITY, strategy_memory_commit_authorized=False,
            source_surface="a4_recorded",
        )
        ticket = host.reserve(request)
        ownership = host.physical_hid_input_ownership
        ownership.reset_sample()
        recorded = RecordedCase(desktop, case, ownership)
        recorded.install(host, ticket)
        if case == "takeover_text":
            patches.setattr("automation_studio.services.input_service._send_windows_unicode_units", recorded.native_text)
        outcome = host.execute(ticket, services=desktop.services())
        states = {"stop": "stopped", "cancel": "cancelled", "timeout": "timeout"}
        report.record(host, outcome, case, expect_ok=case == "complete",
                      expected_state="cancelled" if case.startswith("takeover_") else states.get(case),
                      release=case != "quarantine", requires_observation=True,
                      expected_reason=REJECTIONS.get(case, ""))
        row = report.runs[-1]
        row["recorded_display"] = {"left": -2560 if left else 0, "dpi": 144 if left else 96}
        recorded.verify_interruption(report, row)
        if case in REJECTIONS:
            row["rejected_before_issue"] = any(
                payload.get("metadata", {}).get("output_dispatch_lifecycle", {}).get("issued_at_monotonic") is None
                and REJECTIONS[case] in str(payload)
                for payload in (outcome.result.input_results.values() if outcome.result else ())
            ) if case in {"expired", "old_generation", "topology", "focus_lost"} else (
                ("activate", 202) not in desktop.events
            )
            if not row["rejected_before_issue"]:
                report.failures.append({"case": case, "check": "rejected_before_issue"})
        if case == "quarantine":
            _recover(host, request, desktop, outcome.run_id, row, report)


def _recover(host, request, desktop, run_id, row, report):
    try:
        host.reserve(request)
    except CanonicalApplicationAdmissionError as exc:
        row["new_run_blocked_before_recovery"] = "QUARANTINED" in str(exc)
    desktop.fail_release = False
    try:
        recovery = host.recover_quarantine(operator_confirmed=True, expected_blocked_run_id=run_id,
                                           operator_note="A4 recorded release confirmed by original transport")
        row["recovery_confirmed"] = (host.physical_hid_input_ownership.clean
                                     and not recovery["safety"]["quarantined"])
    except CanonicalApplicationAdmissionError as exc:
        row["recovery_error"] = str(exc)
    if not row.get("new_run_blocked_before_recovery") or not row.get("recovery_confirmed"):
        report.failures.append({"case": "quarantine", "check": "blocked_until_affine_release"})


def _stress(folder, host, report, active_desktop):
    from automation_studio.runtime_plan.run_history import RUN_HISTORY_LIMIT
    from automation_studio.supervised_desktop_io import SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY

    actions = SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY + 16
    project = _blueprint("complete", "DESKTOP", False)
    project.settings.update(run_timeout_ms=300000, run_budget_mode="continuous", max_steps=64)
    _policy(project).update(max_actions=actions, max_total_duration_ms=300000,
                            max_actions_per_second=240, max_action_burst=128)
    nodes = {"capture", "capture_transport", "output", "policy", "operator", "start",
             "calc_goal", "calc_resolve", "calc_admit", "calc_consume", "observe", "done"}
    project.nodes = [node for node in project.nodes if node.id in nodes]
    project.edges = [edge for edge in project.edges if edge.src_node in nodes and edge.dst_node in nodes
                     and edge.id != "calc_consume_success_observe"]
    project.nodes.extend((
        BlueprintV2Node("gate", "orchestrator.bounded_cycle_gate",
                        params={"max_cycles": actions, "max_dispatches": actions, "complete_on_dispatch_budget": True}),
        BlueprintV2Node("press", "input.key_press", params={"key": "esc"}),
        BlueprintV2Node("pace", "core.wait", params={"seconds": 0.005}),
    ))
    _link(project, "calc_consume", "success", "gate", "exec_in")
    _link(project, "gate", "continue", "observe", "exec_in")
    _link(project, "gate", "completed", "done", "exec_in")
    _link(project, "observe", "success", "press", "exec_in")
    _link(project, "press", "success", "pace", "exec_in")
    _link(project, "pace", "success", "gate", "exec_in")
    _input(project, "press", "key_press")
    path = folder / "bounded_retention.blueprint_v2.json"
    save_blueprint_v2(project, path)
    with Patches() as patches:
        desktop = CrossAppDesktop(patches)
        rectangle = RectInfo(0, 0, 128, 64)
        desktop.windows = {101: replace(desktop.windows[101], rect=rectangle, client_rect=rectangle)}
        desktop.monitors = [{"left": 0, "top": 0, "width": 128, "height": 64}] * 2
        active_desktop[0] = desktop
        outcome = host.run(CanonicalApplicationRunRequest(
            path, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
            event_retention=EVENT_CAPACITY, source_surface="a4_retention",
        ), services=desktop.services(), detailed_view_projection=True)
        report.record(host, outcome, "bounded_retention", expect_ok=True)
        row = report.runs[-1]["retention"]
        history = outcome.result.history_retention.get("visited", {}) if outcome.result else {}
        row["runner_visited"] = history
        if not (
            row["input_receipts_total"] == actions
            and row["input_receipts_retained"] == SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY
            and row["frames_published"] == actions
            and row["events_retained"] == EVENT_CAPACITY
            and history.get("retained") == RUN_HISTORY_LIMIT and history.get("omitted", 0) > 0
        ):
            report.failures.append({"case": "bounded_retention", "check": "overflow_observed"})


def _recorded_window_run(path, host, report):
    from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease

    class WindowOutput(InputBackend):
        name = "bound_foreground_pyautogui"

        def execute(self, request):
            assert request.hwnd == lease.resolved_hwnd
            return InputResult(ok=True, action=request.action, backend=request.backend,
                               hwnd=request.hwnd, dry_run=False, requires_foreground=True, foreground_activated=True,
                               cursor_seized=True, safety_confirmed=True, real_input_enabled=True,
                               output_backend_v1=True, metadata=dict(request.metadata))

    if not path.exists():
        project = make_minimal_demo_project()
        project.nodes = [BlueprintV2Node("start", "core.start"), BlueprintV2Node("key", "input.key_press", params={"key": "esc"}),
                         BlueprintV2Node("done", "core.log")]
        project.edges = []
        project.entry_node = "start"
        project.settings["execution_scope"] = "WINDOW"
        project.resources = [r for r in load_blueprint_v2(EXAMPLE).resources if r.id in {"output", "policy"}]
        project.resources.append(BlueprintV2Resource("window", "window_binding", "Recorded fixed window", {
            "schema": "window_binding_resource_v0_1", "binding_id": "window",
            "title_match": {"mode": "exact", "value": "A4 recorded window"},
        }))
        for resource in project.resources:
            project.nodes.append(BlueprintV2Node(
                resource.id, f"resource.{resource.resource_type}", params={"resource_id": resource.id},
            ))
            if resource.id == "output":
                resource.value["backend_id"] = WindowOutput.name
        _policy(project).update(capture_scope="window", window_binding_id="window",
                                allowed_coordinate_spaces=["screen", "window_client"], allowed_actions=["key_press"])
        _input(project, "key", "key_press")
        _link(project, "start", "success", "key", "exec_in")
        _link(project, "key", "success", "done", "exec_in")
        save_blueprint_v2(project, path)
    box = {"left": 30, "top": 50, "right": 330, "bottom": 350}
    lease = ResolvedRuntimeWindowLease(
        lease_id="a4.window", profile_id="a4", profile_content_hash="sha256:a4", resolved_at_ms=1,
        binding_generation=1, window_generation=1, resolved_hwnd=450, process_id=451,
        current_title="A4 recorded window", window_class="recorded", process_executable="fixture.exe",
        client_rect=box, window_rect=box, dpi=96,
    )
    window = lease.to_window_info()
    service = InputService()
    service.register_backend(WindowOutput())
    from types import SimpleNamespace

    windows = SimpleNamespace(list_windows=lambda **_: [window], get_window_info=lambda _: window,
                              is_window_minimized=lambda _: False)
    outcome = host.run(CanonicalApplicationRunRequest(
        path, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
        player1_activity_takeover_enabled=False, source_surface="a4_window_control",
    ), services=RuntimeServiceBundle(
        input_service=service, input_window_service=windows, window_target_lease_provider=lambda _: lease,
        window_target_lease_validator=lambda _: window,
    ))
    report.record(host, outcome, "window_recorded_input", expect_ok=True)


def run_isolated(folder, rounds, report):
    active_desktop = [None]

    def activity_factory(**kwargs):
        return Player1PhysicalActivityService(backend=active_desktop[0].activity, quiet_period_ms=0, **kwargs)

    ownership = TimedOwnership()
    ownership.reset_sample()
    host = CanonicalApplicationRunService(
        completed_retention=COMPLETED_CAPACITY, player1_physical_activity_factory=activity_factory,
        physical_hid_input_ownership=ownership,
        journal_path=folder / "run_journal.sqlite3",
    )
    report.sample("before_warmup")
    # Let the actual application completed-view window populate before calculating deltas.
    for index in range(COMPLETED_CAPACITY):
        _execute(folder, "complete", "DESKTOP" if index % 2 else "DISPLAY", bool(index % 2), host, report, active_desktop)
    report.sample("after_warmup")
    window = folder / "recorded_window.blueprint_v2.json"
    for index in range(rounds):
        case = CASES[index % len(CASES)]
        scope = "DISPLAY" if (index // len(CASES)) % 2 else "DESKTOP"
        left = bool(index % 2)
        _execute(folder, case, scope, left, host, report, active_desktop)
        if (index + 1) % len(CASES) == 0:
            _recorded_window_run(window, host, report)
            report.sample(f"round_{index + 1}")
    _execute(folder, "timeout", "DESKTOP", False, host, report, active_desktop)
    _execute(folder, "quarantine", "DESKTOP", True, host, report, active_desktop)
    recovered = not host.application_safety_snapshot()["quarantined"]
    if recovered:
        _execute(folder, "complete", "DESKTOP", True, host, report, active_desktop)
    active_desktop[0] = None
    report.sample("after_workload")
    host.close_task_journal()
    del host
    if rounds >= 40 and recovered:
        stress_host = CanonicalApplicationRunService(player1_physical_activity_factory=activity_factory)
        _stress(folder, stress_host, report, active_desktop)
        active_desktop[0] = None
        report.sample("after_retention_stress")
        del stress_host
    report.sample("after_host_close")
    if report.samples[-1]["python_threads"] != report.samples[1]["python_threads"]:
        report.failures.append({"case": "resources", "check": "thread_count_after_warmup"})
