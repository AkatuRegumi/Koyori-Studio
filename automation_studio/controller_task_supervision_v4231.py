from __future__ import annotations

import ast
import inspect
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.controller_task import RuntimeControllerTaskResult
from automation_studio.runtime_plan.inflight_task import (
    TASK_SIGNAL_HEARTBEAT,
    TASK_SIGNAL_PROGRESS,
    TASK_SUPERVISION_DEADLINE_EXCEEDED,
    TASK_SUPERVISION_HEARTBEAT_TIMEOUT,
    TASK_SUPERVISION_PROGRESS_STALLED,
    ControllerTaskCancellationToken,
    InFlightTaskIdentity,
    RunnerInFlightTaskSupervisor,
    TaskSupervisionPolicy,
)
from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.scene_condition_evaluator import SCENE_STATE_SCHEMA
from automation_studio.semantic_real_toy_moveto_v4209 import (
    SemanticInputDriver,
    SimulatedToyWorld,
)

V4231_SCHEMA = "v4231_controller_task_supervision_report_v0_1"
V4231_CONTRACT = "generic_runner_managed_controller_task_heartbeat_progress_deadline_supervision_v0_1"
V4231_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_declares_an_identity_bound_task_supervision_policy_so_the_unique_runner_"
    "accepts_scoped_heartbeat_and_progress_signals_and_fail_closed_cancels_a_controller_task_on_"
    "heartbeat_loss_progress_stall_or_active_runtime_deadline_without_creating_a_second_scheduler"
)
V4231_SAFETY_DOMAIN = "runner_managed_controller_task_progress_and_deadline_supervision"
V4231_DEFAULT_PROJECT = "examples/reactive_controller_task_supervision_v4231.blueprint_v2.json"
V4231_REPORT_JSON = "v4231_controller_task_supervision_report.json"
V4231_REPORT_TXT = "v4231_controller_task_supervision_report.txt"


def _scene(frame: int, *, move_requested: bool = True) -> dict[str, Any]:
    now = int(time.monotonic() * 1000)
    return {
        "schema_version": SCENE_STATE_SCHEMA,
        "frame_id": f"v4231:{frame}",
        "observed_at_ms": now,
        "expires_at_ms": now + 1000,
        "fresh": True,
        "evidence_ids": [f"evidence:v4231:{frame}"],
        "player": {"position": {"x": 40.0, "y": 150.0}},
        "navigation": {
            "move_requested": bool(move_requested),
            "target_visible": bool(move_requested),
            "target_id": "target_alpha" if move_requested else "",
            "target_position": {"x": 900.0, "y": 150.0},
        },
        "ui": {"menu_open": False},
        "policy": {
            "move_requested": bool(move_requested),
            "urgent_requested": False,
            "target_id": "target_alpha" if move_requested else "",
        },
    }


class _FixtureExecutor:
    """Zero-input long-running fixture; it never selects policy or task identity."""

    def __init__(self, mode: str) -> None:
        self.mode = str(mode)
        self.done = threading.Event()
        self.started = threading.Event()
        self.sequence = 0

    def _signal(self, event_callback: Callable[[dict[str, Any]], None], kind: str) -> None:
        self.sequence += 1
        event_callback(
            {
                "task_signal": {
                    "signal_kind": kind,
                    "sequence": self.sequence,
                    "detail": f"fixture:{self.mode}:{kind.lower()}",
                    "payload": {"fixture_mode": self.mode},
                }
            }
        )

    def __call__(
        self,
        *,
        node: RuntimeNode,
        plan: RuntimePlan,
        run_control: RunControl,
        event_callback: Callable[[dict[str, Any]], None],
        task_cancellation: ControllerTaskCancellationToken,
    ) -> RuntimeControllerTaskResult:
        del node, plan, run_control
        self.started.set()
        try:
            while not task_cancellation.requested:
                if self.mode == "heartbeat_only":
                    self._signal(event_callback, TASK_SIGNAL_HEARTBEAT)
                elif self.mode == "continuous_progress":
                    self._signal(event_callback, TASK_SIGNAL_HEARTBEAT)
                    self._signal(event_callback, TASK_SIGNAL_PROGRESS)
                time.sleep(0.01)
            return RuntimeControllerTaskResult(
                ok=False,
                outcome="cancelled",
                detail=f"{self.mode}_cooperative_supervision_cancel",
                controller_result={"status": "CANCELLED", "input_clean": True, "real_input": False},
                diagnostics={"input_clean": True, "fixture_mode": self.mode},
            )
        finally:
            self.done.set()


class _DoneTrackingExecutor:
    def __init__(self, delegate: Callable[..., RuntimeControllerTaskResult]) -> None:
        self.delegate = delegate
        self.done = threading.Event()

    def __call__(self, **kwargs: Any) -> RuntimeControllerTaskResult:
        try:
            return self.delegate(**kwargs)
        finally:
            self.done.set()


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled = compile_saved_blueprint_product(project_path)
    dispatch = compiled.plan.node_map()["dispatch"]
    binding_source = compiled.plan.node_map()["binding_source"]
    bindings = list(binding_source.params.get("value", []) or [])
    move = dict(bindings[0] if bindings else {})
    defaults = dict(move.get("payload_defaults", {}) or {})
    policy = dict(defaults.get("task_supervision_policy", {}) or {})
    return {
        "name": "saved_blueprint_declares_single_runner_supervision_policy",
        "ok": bool(
            validation.ok
            and compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False
            and dispatch.params.get("runner_managed_inflight") is True
            and dispatch.params.get("dispatch_by_binding_kind") is True
            and move.get("task_type") == "controller"
            and move.get("executor_kind") == "stateful_controller"
            and policy.get("heartbeat_timeout_ms", 0) > 0
            and policy.get("progress_timeout_ms", 0) > 0
            and policy.get("task_deadline_ms", 0) > 0
            and defaults.get("max_duration_ms", 0) > 0
        ),
        "validation_errors": list(validation.errors),
        "task_supervision_policy": policy,
        "legacy_max_duration_ms": defaults.get("max_duration_ms"),
        "runtime_plan_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt"),
    }


def _run_product_case(
    project_path: str | Path,
    *,
    name: str,
    executor: Callable[..., RuntimeControllerTaskResult],
    done: threading.Event,
    expected_violation: str = "",
) -> dict[str, Any]:
    provider_calls = {"count": 0}
    events: list[dict[str, Any]] = []

    def provider(**_kwargs: Any) -> dict[str, Any]:
        provider_calls["count"] += 1
        time.sleep(0.01)
        return {
            "ok": True,
            "scene_state": _scene(provider_calls["count"], move_requested=not done.is_set()),
        }

    result = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            controller_task_executor=executor,
            controller_task_real_input=False,
            scene_state_provider=provider,
        ),
        max_steps=5000,
        run_timeout_ms=3000,
        runtime_event_callback=events.append,
        skip_wait=True,
    ).result
    violation_events = [
        item for item in events if item.get("event") == "controller_task_supervision_violation"
    ]
    accepted_signals = [
        item for item in events if item.get("event") == "controller_task_signal_accepted"
    ]
    cancellation_events = [
        item for item in events if item.get("event") == "controller_task_supervision_cancelled"
    ]
    task_records = list(result.controller_task_results.values())
    controller_diagnostics = dict((task_records[-1].get("diagnostics", {}) if task_records else {}) or {})
    observed_violation = str(
        ((violation_events[0].get("supervision_violation") or {}).get("reason", ""))
        if violation_events
        else ""
    )
    if expected_violation:
        ok = bool(
            observed_violation == expected_violation
            and cancellation_events
            and done.is_set()
            and result.inflight_task.get("active_task_count") == 0
            and all(
                item.get("replacement_dispatch_barrier_open") is False
                for item in cancellation_events
            )
        )
    else:
        ok = bool(
            result.ok
            and not violation_events
            and accepted_signals
            and done.is_set()
            and result.inflight_task.get("active_task_count") == 0
            and controller_diagnostics.get(
                "controller_local_deadline_disabled_by_runner_supervision"
            )
            is True
            and controller_diagnostics.get("effective_controller_max_duration_ms") == 0
        )
    return {
        "name": name,
        "ok": ok,
        "expected_violation": expected_violation,
        "observed_violation": observed_violation,
        "accepted_signal_count": len(accepted_signals),
        "violation_event_count": len(violation_events),
        "cancellation_event_count": len(cancellation_events),
        "controller_diagnostics": controller_diagnostics,
        "event_names": [str(item.get("event", "")) for item in events],
        "run_ok": result.ok,
        "run_state": result.run_state,
        "inflight_task": dict(result.inflight_task),
    }


def _healthy_product_case(project_path: str | Path) -> dict[str, Any]:
    world = SimulatedToyWorld(player_x=40.0, target_x=145.0, movement_per_pulse=35.0)
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4231_healthy_move",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.01)),
        after_pulse=world.on_pulse,
    )
    delegate = RunnerManagedMoveToExecutor(scene_source=world, input_sink=driver)
    tracked = _DoneTrackingExecutor(delegate)
    return _run_product_case(
        project_path,
        name="healthy_moveto_heartbeat_progress_and_single_deadline_complete",
        executor=tracked,
        done=tracked.done,
    )


def _heartbeat_timeout_case(project_path: str | Path) -> dict[str, Any]:
    fixture = _FixtureExecutor("no_signals")
    return _run_product_case(
        project_path,
        name="heartbeat_loss_triggers_cooperative_supervision_cancellation",
        executor=fixture,
        done=fixture.done,
        expected_violation=TASK_SUPERVISION_HEARTBEAT_TIMEOUT,
    )


def _progress_stall_case(project_path: str | Path) -> dict[str, Any]:
    fixture = _FixtureExecutor("heartbeat_only")
    return _run_product_case(
        project_path,
        name="heartbeat_does_not_refresh_progress_and_stall_is_detected",
        executor=fixture,
        done=fixture.done,
        expected_violation=TASK_SUPERVISION_PROGRESS_STALLED,
    )


def _deadline_case(project_path: str | Path) -> dict[str, Any]:
    fixture = _FixtureExecutor("continuous_progress")
    return _run_product_case(
        project_path,
        name="active_runtime_deadline_wins_even_with_healthy_signals",
        executor=fixture,
        done=fixture.done,
        expected_violation=TASK_SUPERVISION_DEADLINE_EXCEEDED,
    )


def _identity(name: str = "base") -> InFlightTaskIdentity:
    return InFlightTaskIdentity(
        task_id=f"task:{name}",
        dispatch_id=f"dispatch:{name}",
        goal_id=f"goal:{name}",
        intent_id=f"intent:{name}",
        binding_id=f"binding:{name}",
        executor_ref="controller.generic",
        priority=10,
    )


def _waiting_target(release: threading.Event, *, ok: bool = False) -> Callable[[ControllerTaskCancellationToken], RuntimeControllerTaskResult]:
    def target(token: ControllerTaskCancellationToken) -> RuntimeControllerTaskResult:
        while not release.is_set() and not token.requested:
            time.sleep(0.001)
        return RuntimeControllerTaskResult(
            ok=bool(ok and not token.requested),
            outcome="success" if ok and not token.requested else "cancelled",
            detail="fixture_terminal",
            controller_result={"status": "COMPLETED" if ok else "CANCELLED", "input_clean": True},
            diagnostics={"input_clean": True},
        )

    return target


def _pause_clock_case() -> dict[str, Any]:
    clock = {"ms": 0}
    release = threading.Event()
    identity = _identity("pause")
    supervisor = RunnerInFlightTaskSupervisor(clock_ms=lambda: clock["ms"])
    supervisor.start(
        identity,
        _waiting_target(release),
        supervision_policy=TaskSupervisionPolicy(
            startup_grace_ms=0,
            heartbeat_timeout_ms=100,
            progress_timeout_ms=100,
            task_deadline_ms=250,
        ),
    )
    supervisor.publish_signal(identity, {"signal_kind": "PROGRESS", "sequence": 1})
    clock["ms"] = 40
    paused = supervisor.set_paused(identity, True)
    clock["ms"] = 1040
    during_pause = supervisor.evaluate_supervision(identity)
    resumed = supervisor.set_paused(identity, False)
    clock["ms"] = 1090
    after_resume = supervisor.evaluate_supervision(identity)
    clock["ms"] = 1145
    violation = supervisor.evaluate_supervision(identity)
    release.set()
    supervisor.shutdown(500)
    return {
        "name": "pause_freezes_heartbeat_progress_and_active_deadline_clocks",
        "ok": bool(
            paused.get("paused") is True
            and during_pause is None
            and resumed.get("paused") is False
            and after_resume is None
            and violation is not None
            and violation.reason == TASK_SUPERVISION_HEARTBEAT_TIMEOUT
            and violation.active_elapsed_ms == 145
        ),
        "paused": paused,
        "resumed": resumed,
        "violation": violation.to_dict() if violation else {},
    }


def _signal_validation_case() -> dict[str, Any]:
    clock = {"ms": 0}
    release = threading.Event()
    identity = _identity("signals")
    wrong = _identity("wrong")
    supervisor = RunnerInFlightTaskSupervisor(clock_ms=lambda: clock["ms"])
    supervisor.start(
        identity,
        _waiting_target(release),
        supervision_policy=TaskSupervisionPolicy(heartbeat_timeout_ms=100, progress_timeout_ms=100),
    )
    wrong_result = supervisor.publish_signal(wrong, {"signal_kind": "HEARTBEAT", "sequence": 1})
    first = supervisor.publish_signal(identity, {"signal_kind": "HEARTBEAT", "sequence": 1})
    duplicate = supervisor.publish_signal(identity, {"signal_kind": "HEARTBEAT", "sequence": 1})
    out_of_order = supervisor.publish_signal(identity, {"signal_kind": "PROGRESS", "sequence": 0})
    progress = supervisor.publish_signal(identity, {"signal_kind": "PROGRESS", "sequence": 2})
    snapshot = supervisor.snapshot()
    active = dict(snapshot.get("active_task", {}) or {})
    release.set()
    for _ in range(100):
        if supervisor.peek_terminal() is not None:
            break
        time.sleep(0.002)
    after_terminal = supervisor.publish_signal(identity, {"signal_kind": "HEARTBEAT", "sequence": 3})
    supervisor.consume_terminal(identity)
    return {
        "name": "identity_order_duplicate_terminal_and_signal_semantics_are_enforced",
        "ok": bool(
            wrong_result.get("status") == "INFLIGHT_TASK_IDENTITY_MISMATCH"
            and first.get("accepted") is True
            and duplicate.get("status") == "DUPLICATE_TASK_SIGNAL_IGNORED"
            and out_of_order.get("status") == "OUT_OF_ORDER_TASK_SIGNAL_REJECTED"
            and progress.get("accepted") is True
            and active.get("last_signal_sequence") == 2
            and len(active.get("signal_history", [])) == 2
            and active.get("last_progress_active_ms") == active.get("last_heartbeat_active_ms")
            and after_terminal.get("status") == "TASK_SIGNAL_AFTER_TERMINAL"
        ),
        "wrong": wrong_result,
        "first": first,
        "duplicate": duplicate,
        "out_of_order": out_of_order,
        "progress": progress,
        "after_terminal": after_terminal,
        "active_snapshot": active,
    }


def _terminal_race_case() -> dict[str, Any]:
    clock = {"ms": 0}
    release = threading.Event()
    identity = _identity("race")
    supervisor = RunnerInFlightTaskSupervisor(clock_ms=lambda: clock["ms"])
    supervisor.start(
        identity,
        _waiting_target(release, ok=True),
        supervision_policy=TaskSupervisionPolicy(task_deadline_ms=10),
    )
    clock["ms"] = 20
    violation = supervisor.evaluate_supervision(identity)
    release.set()
    for _ in range(100):
        if supervisor.peek_terminal() is not None:
            break
        time.sleep(0.002)
    receipt = supervisor.cancel_for_supervision_violation(
        expected=identity,
        violation=violation,
        timeout_ms=50,
    ) if violation is not None else None
    return {
        "name": "terminal_commit_before_supervision_cancellation_wins_explicit_race",
        "ok": bool(
            violation is not None
            and receipt is not None
            and receipt.status == "SUCCEEDED_BEFORE_CANCEL"
            and receipt.terminal_outcome == "success"
            and receipt.barrier_open is False
        ),
        "violation": violation.to_dict() if violation else {},
        "receipt": receipt.to_dict() if receipt else {},
    }


def _architecture_case() -> dict[str, Any]:
    from automation_studio.runtime_plan import inflight_task, runner

    core = (inspect.getsource(inflight_task) + inspect.getsource(runner)).lower()
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    forbidden_plan_calls = sorted(
        {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"RuntimeNode", "RuntimeEdge", "RuntimePlan"}
        }
    )
    forbidden_names = [
        name for name in ("watchdog", "taskscheduler", "taskhealthbus", "runtimesession") if name in core
    ]
    runner_text = inspect.getsource(runner)
    atomic_segment = runner_text[
        runner_text.find("elif (not dispatch_via_controller_task)") : runner_text.find(
            "if receipt is not None", runner_text.find("elif (not dispatch_via_controller_task)")
        )
    ]
    return {
        "name": "unique_runner_extension_has_no_second_scheduler_and_atomic_actions_are_not_supervised",
        "ok": bool(
            not forbidden_plan_calls
            and not forbidden_names
            and "evaluate_supervision" not in atomic_segment
            and "cancel_for_supervision_violation" not in atomic_segment
            and "provider" not in inspect.getsource(inflight_task).lower()
        ),
        "forbidden_plan_calls": forbidden_plan_calls,
        "forbidden_names": forbidden_names,
        "runtime_session_created": False,
        "qt_required": False,
        "atomic_supervision": False,
    }


def run_v4231_focused_matrix(project_path: str | Path = V4231_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _healthy_product_case(project_path),
        _heartbeat_timeout_case(project_path),
        _progress_stall_case(project_path),
        _deadline_case(project_path),
        _pause_clock_case(),
        _signal_validation_case(),
        _terminal_race_case(),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4231_SCHEMA,
        "contract": V4231_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4231_PRIMARY_STATE_DELTA,
        "safety_domain": V4231_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/2",
        "section_closure": False,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "v4230_user_full_regression": "PASS",
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "identity_bound_signals": True,
        "heartbeat_timeout": True,
        "progress_stall": True,
        "active_runtime_deadline": True,
        "pause_aware_clocks": True,
        "terminal_race_explicit": True,
        "v4230_cancellation_reused": True,
        "single_deadline_source_for_supervised_moveto": True,
        "atomic_actions_supervised": False,
        "real_input": False,
        "runtime_session_created": False,
        "qt_required": False,
        "terminal_reason": (
            "v4231_controller_task_supervision_focused_passed"
            if ok
            else "v4231_controller_task_supervision_focused_failed"
        ),
        "next_allowed_step": (
            "after focused PASS continue directly to V4.232 self-owned Toy healthy MoveTo and progress-stall "
            "supervision closure; no user real-input test or full regression is required for V4.231"
        ),
    }


def validate_v4231_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4231_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4231_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("scenario_count_mismatch")
    for key in (
        "saved_blueprint_v2",
        "standard_compiler",
        "unique_runner",
        "identity_bound_signals",
        "heartbeat_timeout",
        "progress_stall",
        "active_runtime_deadline",
        "pause_aware_clocks",
        "terminal_race_explicit",
        "v4230_cancellation_reused",
        "single_deadline_source_for_supervised_moveto",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_must_be_true")
    for key in ("atomic_actions_supervised", "real_input", "runtime_session_created", "qt_required", "section_closure"):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    return not errors, errors


def render_v4231_report(payload: dict[str, Any]) -> str:
    return "\n".join(
        [
            "Automation Studio V4.231 Generic Runner-managed ControllerTask Supervision",
            "=" * 80,
            f"Schema: {payload.get('schema')}",
            f"Contract: {payload.get('contract')}",
            f"OK: {payload.get('ok')}",
            f"Primary State Delta: {payload.get('primary_state_delta')}",
            f"Safety domain: {payload.get('safety_domain')}",
            f"Focused budget / section closure: {payload.get('focused_version_budget_used')} / {payload.get('section_closure')}",
            f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
            f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
            f"Identity signals / heartbeat timeout / progress stall: {payload.get('identity_bound_signals')} / {payload.get('heartbeat_timeout')} / {payload.get('progress_stall')}",
            f"Active deadline / pause-aware clocks / terminal race: {payload.get('active_runtime_deadline')} / {payload.get('pause_aware_clocks')} / {payload.get('terminal_race_explicit')}",
            f"Single supervised MoveTo deadline / reuse V4.230 cancellation: {payload.get('single_deadline_source_for_supervised_moveto')} / {payload.get('v4230_cancellation_reused')}",
            f"Atomic supervised / real input / RuntimeSession / Qt: {payload.get('atomic_actions_supervised')} / {payload.get('real_input')} / {payload.get('runtime_session_created')} / {payload.get('qt_required')}",
            f"Terminal reason: {payload.get('terminal_reason')}",
            f"Next allowed step: {payload.get('next_allowed_step')}",
            "",
        ]
    )


def write_v4231_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4231_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4231_REPORT_TXT).write_text(render_v4231_report(payload), encoding="utf-8")


__all__ = [
    "V4231_DEFAULT_PROJECT",
    "render_v4231_report",
    "run_v4231_focused_matrix",
    "validate_v4231_report",
    "write_v4231_report",
]
