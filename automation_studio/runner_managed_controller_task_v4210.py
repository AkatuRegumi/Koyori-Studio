from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from automation_studio.controller_contracts import ControllerStatus
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.runtime_plan.controller_task import RuntimeControllerTaskResult
from automation_studio.runtime_plan.inflight_task import (
    TASK_SIGNAL_HEARTBEAT,
    TASK_SIGNAL_PROGRESS,
    ControllerTaskCancellationToken,
    normalize_task_supervision_policy,
)
from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeNode, RuntimePlan, explicit_float_value
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.semantic_real_toy_moveto_v4209 import (
    V4209_TOY_WINDOW_TITLE,
    RealToyMoveToConfig,
    RealToyMoveToController,
    SemanticInputDriver,
    SimulatedToyWorld,
    ToyWindowCaptureSceneSource,
    wait_for_toy_window_ready,
)

V4210_SCHEMA = "v4210_runner_managed_controller_task_report_v0_1"
V4210_CONTRACT = "v4210_unique_runtimeplan_runner_manages_moveto_controller_task_v0_1"
V4210_PRIMARY_STATE_DELTA = (
    "unique_runtimeplan_runner_starts_waits_routes_and_finishes_one_long_lifecycle_moveto_controllertask"
)


class RunnerManagedMoveToExecutor:
    """One synchronous Runner child-task adapter, not an application Runtime.

    A temporary worker thread lets the Runner observe RunControl pause/stop/
    cancel while the existing controller owns its internal tick loop. The
    executor always joins the thread before returning; no persistent task or
    second entrypoint survives the RuntimePlan node.
    """

    def __init__(
        self,
        *,
        scene_source: Any,
        input_sink: Any,
        pre_run: Callable[[RealToyMoveToController], None] | None = None,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.scene_source = scene_source
        self.input_sink = input_sink
        self.pre_run = pre_run
        self.now_ms = now_ms

    def __call__(
        self,
        *,
        node: RuntimeNode,
        plan: RuntimePlan,
        run_control: RunControl,
        event_callback: Callable[[dict[str, Any]], None],
        task_cancellation: ControllerTaskCancellationToken | None = None,
    ) -> RuntimeControllerTaskResult:
        del plan
        supervision_policy = normalize_task_supervision_policy(
            node.params.get("task_supervision_policy", {})
        )
        legacy_max_duration_ms = max(0, int(node.params.get("max_duration_ms", 8000) or 0))
        controller_local_deadline_disabled = bool(
            supervision_policy.enabled and supervision_policy.task_deadline_ms > 0
        )
        config = RealToyMoveToConfig(
            controller_id=str(node.params.get("controller_id", node.id) or node.id),
            stop_radius=explicit_float_value(node.params.get("stop_radius"), 18.0),
            max_ticks=max(1, int(node.params.get("max_ticks", 80) or 80)),
            max_duration_ms=(0 if controller_local_deadline_disabled else legacy_max_duration_ms),
            pulse_ms=max(1, int(node.params.get("pulse_ms", 90) or 90)),
            adaptive_pulse_enabled=bool(node.params.get("adaptive_pulse_enabled", False)),
            medium_pulse_ms=max(1, int(node.params.get("medium_pulse_ms", 48) or 48)),
            near_pulse_ms=max(1, int(node.params.get("near_pulse_ms", 20) or 20)),
            medium_distance_multiplier=max(
                1.0, float(node.params.get("medium_distance_multiplier", 4.0) or 4.0)
            ),
            near_distance_multiplier=max(
                1.0, float(node.params.get("near_distance_multiplier", 2.0) or 2.0)
            ),
            arrival_confirmation_frames=max(
                1, int(node.params.get("arrival_confirmation_frames", 1) or 1)
            ),
            max_direction_changes=max(1, int(node.params.get("max_direction_changes", 12) or 12)),
            minimum_progress=float(node.params.get("minimum_progress", 0.5) or 0.5),
            stuck_tick_limit=max(1, int(node.params.get("stuck_tick_limit", 3) or 3)),
            max_recovery_attempts=max(0, int(node.params.get("max_recovery_attempts", 0) or 0)),
            recovery_pulse_ms=max(1, int(node.params.get("recovery_pulse_ms", 60) or 60)),
        )
        signal_state = {"sequence": 0, "previous_distance": None}

        def _publish_task_signal(kind: str, *, detail: str, payload: dict[str, Any] | None = None) -> None:
            signal_state["sequence"] = int(signal_state["sequence"]) + 1
            event_callback(
                {
                    "task_signal": {
                        "signal_kind": str(kind),
                        "sequence": int(signal_state["sequence"]),
                        "detail": str(detail),
                        "payload": dict(payload or {}),
                    }
                }
            )

        def _controller_event(payload: dict[str, Any]) -> None:
            event_payload = dict(payload or {})
            event_callback(event_payload)
            event_type = str(event_payload.get("event_type", "") or "")
            data = dict(event_payload.get("data", {}) or {})
            if event_type in {
                "starting",
                "running",
                "observation",
                "semantic_action",
                "arrival_confirmation",
                "recovery",
                "paused",
                "resumed",
            }:
                _publish_task_signal(
                    TASK_SIGNAL_HEARTBEAT,
                    detail=f"controller_event:{event_type}",
                    payload={"event_type": event_type},
                )
            if event_type == "observation" and data.get("distance") is not None:
                distance = float(data.get("distance"))
                previous = signal_state.get("previous_distance")
                signal_state["previous_distance"] = distance
                if previous is None or float(previous) - distance >= float(config.minimum_progress):
                    _publish_task_signal(
                        TASK_SIGNAL_PROGRESS,
                        detail="moveto_distance_progress",
                        payload={
                            "distance": distance,
                            "previous_distance": previous,
                            "progress_delta": None if previous is None else float(previous) - distance,
                        },
                    )

        controller = RealToyMoveToController(
            scene_source=self.scene_source,
            input_sink=self.input_sink,
            config=config,
            now_ms=self.now_ms,
            event_callback=_controller_event,
        )
        if self.pre_run is not None:
            self.pre_run(controller)

        result_holder: dict[str, Any] = {}

        def _run_controller() -> None:
            result_holder["result"] = controller.run()

        worker = threading.Thread(
            target=_run_controller,
            name=f"controller-task-{node.id}",
            daemon=False,
        )
        worker.start()
        paused_forwarded = False
        interrupt_forwarded = ""
        task_replacement_cancel_forwarded = False
        while worker.is_alive():
            if run_control.pause_requested and not paused_forwarded:
                controller.pause()
                paused_forwarded = True
            elif not run_control.pause_requested and paused_forwarded:
                controller.resume()
                paused_forwarded = False

            if (
                task_cancellation is not None
                and task_cancellation.requested
                and not task_replacement_cancel_forwarded
            ):
                task_replacement_cancel_forwarded = True
                controller.cancel()

            interrupt = run_control.checkpoint(
                node_id=node.id,
                detail="runner_waiting_for_controller_task_terminal_result",
            )
            if interrupt and interrupt != interrupt_forwarded:
                interrupt_forwarded = interrupt
                if interrupt == "stopped":
                    controller.request_stop()
                else:
                    controller.cancel()
            worker.join(timeout=0.01)

        worker.join()
        result = result_holder.get("result")
        if result is None:
            self.input_sink.release_all("controller_task_missing_result_releases_input")
            return RuntimeControllerTaskResult(
                ok=False,
                outcome="failure",
                detail="CONTROLLER_TASK_MISSING_TERMINAL_RESULT",
                diagnostics={
                    "runner_owned": True,
                    "temporary_worker_joined": not worker.is_alive(),
                    "input_clean": bool(self.input_sink.input_clean),
                },
            )

        controller_payload = result.to_dict()
        status = result.status
        if status == ControllerStatus.CANCELLED:
            task_ok = False
            task_outcome = "cancelled"
        elif status == ControllerStatus.FAILED:
            task_ok = False
            task_outcome = "timeout" if result.outcome == "timeout" else "failure"
        else:
            task_ok = bool(result.ok)
            task_outcome = "success" if result.ok else "failure"

        return RuntimeControllerTaskResult(
            ok=task_ok,
            outcome=task_outcome,
            detail=str(result.reason or result.outcome),
            controller_result=controller_payload,
            diagnostics={
                "runner_owned": True,
                "controller_kind": str(node.params.get("controller_kind", "move_to") or "move_to"),
                "temporary_worker_joined": not worker.is_alive(),
                "persistent_background_task": False,
                "run_control_interrupt_forwarded": interrupt_forwarded,
                "task_replacement_cancel_forwarded": task_replacement_cancel_forwarded,
                "task_cancellation_separate_from_global_run_control": True,
                "task_supervision_policy": supervision_policy.to_dict(),
                "controller_local_deadline_disabled_by_runner_supervision": controller_local_deadline_disabled,
                "legacy_controller_max_duration_ms": legacy_max_duration_ms,
                "effective_controller_max_duration_ms": int(config.max_duration_ms),
                "input_clean": bool(result.input_clean),
            },
        )


def build_v4210_task_flow_plan() -> RuntimePlan:
    nodes = [
        RuntimeNode(id="start", op="noop", task_type="diagnostic"),
        RuntimeNode(
            id="move_to",
            op="controller_task",
            task_type="controller",
            params={
                "controller_kind": "move_to",
                "controller_id": "v4210_runner_managed_moveto",
                "stop_radius": 18.0,
                "max_ticks": 80,
                "max_duration_ms": 8000,
                "pulse_ms": 90,
                "minimum_progress": 0.5,
                "stuck_tick_limit": 3,
            },
            spec="controller.move_to_task",
        ),
        RuntimeNode(id="log_success", op="log", task_type="diagnostic", params={"message": "MoveTo completed"}),
        RuntimeNode(id="log_failure", op="log", task_type="diagnostic", params={"message": "MoveTo failed and was handled"}),
        RuntimeNode(id="log_cancelled", op="log", task_type="diagnostic", params={"message": "MoveTo cancelled and was handled"}),
        RuntimeNode(id="log_timeout", op="log", task_type="diagnostic", params={"message": "MoveTo timed out and was handled"}),
        RuntimeNode(id="end", op="noop", task_type="diagnostic"),
    ]
    edges = [
        RuntimeEdge("e_start_move", "exec", "start", "success", "move_to", "exec_in"),
        RuntimeEdge("e_move_success", "exec", "move_to", "success", "log_success", "exec_in"),
        RuntimeEdge("e_move_failure", "exec", "move_to", "failure", "log_failure", "exec_in"),
        RuntimeEdge("e_move_cancelled", "exec", "move_to", "cancelled", "log_cancelled", "exec_in"),
        RuntimeEdge("e_move_timeout", "exec", "move_to", "timeout", "log_timeout", "exec_in"),
        RuntimeEdge("e_success_end", "exec", "log_success", "success", "end", "exec_in"),
        RuntimeEdge("e_failure_end", "exec", "log_failure", "success", "end", "exec_in"),
        RuntimeEdge("e_cancel_end", "exec", "log_cancelled", "success", "end", "exec_in"),
        RuntimeEdge("e_timeout_end", "exec", "log_timeout", "success", "end", "exec_in"),
    ]
    return RuntimePlan(
        project_name="V4.210 Runner-managed ControllerTask",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        settings={"run_timeout_ms": 15000},
        meta={
            "primary_state_delta": V4210_PRIMARY_STATE_DELTA,
            "unique_runner": True,
            "controller_internal_ticks_not_expanded": True,
        },
    )


def _runtime_result_payload(result: RuntimeRunResult) -> dict[str, Any]:
    return asdict(result)


def _run_simulated_case(name: str) -> dict[str, Any]:
    pre_run: Callable[[RealToyMoveToController], None] | None = None
    if name == "success":
        world = SimulatedToyWorld(player_x=40, target_x=220, movement_per_pulse=22)
        expected_route = "log_success"
    elif name == "failure":
        world = SimulatedToyWorld(player_x=40, target_x=220, stale_after_frame=2)
        expected_route = "log_failure"
    elif name == "cancelled":
        world = SimulatedToyWorld(player_x=40, target_x=220)
        pre_run = lambda controller: controller.cancel()
        expected_route = "log_cancelled"
    else:
        raise ValueError(f"unsupported focused scenario: {name}")

    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner=f"v4210_{name}",
        real_input=False,
        after_pulse=world.on_pulse,
    )
    executor = RunnerManagedMoveToExecutor(
        scene_source=world,
        input_sink=driver,
        pre_run=pre_run,
        now_ms=lambda: int(world.current_ms),
    )
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        build_v4210_task_flow_plan(),
        controller_task_executor=executor,
        runtime_event_callback=runtime_events.append,
        max_steps=16,
    )
    task = dict(result.controller_task_results.get("move_to", {}) or {})
    controller_result = dict(task.get("controller_result", {}) or {})
    live_event_names = [str(item.get("event", "")) for item in runtime_events]
    controller_event_indices = [i for i, item in enumerate(runtime_events) if item.get("event") == "controller_event"]
    finish_indices = [i for i, item in enumerate(runtime_events) if item.get("event") == "controller_task_finished"]
    live_events_before_finish = bool(controller_event_indices and finish_indices and min(controller_event_indices) < min(finish_indices))
    return {
        "name": name,
        "ok": bool(
            result.ok
            and expected_route in result.visited
            and result.visited[-1:] == ["end"]
            and controller_result.get("input_clean") is True
            and driver.input_clean
            and live_events_before_finish
        ),
        "expected_route": expected_route,
        "visited": list(result.visited),
        "runner_ok": bool(result.ok),
        "runner_state": result.run_state,
        "controller_task_result": task,
        "input_clean": bool(driver.input_clean),
        "runtime_event_names": live_event_names,
        "live_controller_events_before_task_finish": live_events_before_finish,
        "runtime_result": _runtime_result_payload(result),
    }


def run_v4210_focused_matrix() -> dict[str, Any]:
    cases = [_run_simulated_case(name) for name in ("success", "failure", "cancelled")]
    ok = all(item.get("ok") is True for item in cases)
    return {
        "schema_version": V4210_SCHEMA,
        "contract": V4210_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4210_PRIMARY_STATE_DELTA,
        "safety_domain": "self_owned_toy_window_real_moveto_vertical_slice",
        "focused_version_budget_used": "2/3",
        "unique_runtimeplan_runner": True,
        "runner_manages_controller_task_lifecycle": True,
        "controller_is_child_task_not_runtime": True,
        "controller_internal_tick_not_expanded_into_exec_graph": True,
        "runtime_events_emitted_during_controller_execution": all(
            item.get("live_controller_events_before_task_finish") is True for item in cases
        ),
        "success_failure_cancelled_routes_proven": ok,
        "runner_continues_high_level_task_flow_after_terminal_result": all(
            item.get("visited", [])[-1:] == ["end"] for item in cases
        ),
        "all_inputs_released": all(item.get("input_clean") is True for item in cases),
        "runtime_session_created": False,
        "qt_changed": False,
        "pilot_imported_by_runner": False,
        "real_input_default": False,
        "scenario_count": len(cases),
        "passed_scenario_count": sum(1 for item in cases if item.get("ok") is True),
        "scenarios": cases,
        "terminal_reason": "v4210_runner_managed_controller_task_focused_matrix_passed" if ok else "v4210_runner_managed_controller_task_focused_matrix_failed",
        "next_allowed_step": "V4.211.0 Real MoveTo closure after optional Runner-managed real Toy smoke and focused validation",
    }


def run_v4210_real_toy_controller_task(
    *,
    real_input: bool,
    spawn_host: bool = True,
    window_title: str = V4209_TOY_WINDOW_TITLE,
    output_dir: str | Path = "runs/latest/v4210_runner_managed_controller_task",
    runtime_plan: RuntimePlan | None = None,
    readiness_timeout_seconds: float = 8.0,
) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        payload = run_v4210_focused_matrix()
        payload.update({
            "real_smoke_attempted": False,
            "requested_real_input": bool(real_input),
            "real_smoke_reason": "Windows is required for the self-owned Toy Runner-managed real-input smoke",
        })
        write_v4210_report(payload, output_dir)
        return payload

    host: subprocess.Popen[Any] | None = None
    driver: SemanticInputDriver | None = None
    try:
        if spawn_host:
            command = [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "main.py"),
                "v4209-toy-moveto-host",
                "--title",
                window_title,
            ]
            host = subprocess.Popen(command, cwd=str(Path(__file__).resolve().parents[1]))
        source = ToyWindowCaptureSceneSource(window_title=window_title, max_scene_age_ms=600)
        window, readiness = wait_for_toy_window_ready(
            window_title,
            scene_source=source,
            host_process=host,
            timeout_seconds=readiness_timeout_seconds,
        )
        driver = SemanticInputDriver(
            profile=default_wasd_game_control_profile(),
            owner="v4210_runner_managed_moveto",
            real_input=real_input,
            hwnd=window.hwnd,
            window_title=window.title,
        )
        executor = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
        runtime_events: list[dict[str, Any]] = []
        result = run_minimal_runtime_plan(
            runtime_plan or build_v4210_task_flow_plan(),
            controller_task_executor=executor,
            runtime_event_callback=runtime_events.append,
            max_steps=16,
        )
        task = dict(result.controller_task_results.get("move_to", {}) or {})
        controller_result = dict(task.get("controller_result", {}) or {})
        payload = {
            "schema_version": V4210_SCHEMA,
            "contract": V4210_CONTRACT,
            "ok": bool(
                result.ok
                and "log_success" in result.visited
                and controller_result.get("input_clean") is True
                and driver.input_clean
            ),
            "primary_state_delta": V4210_PRIMARY_STATE_DELTA,
            "requested_real_input": bool(real_input),
            "real_smoke_attempted": True,
            "real_capture": source.last_frame is not None,
            "real_input": bool(controller_result.get("real_input", False)),
            "toy_host_ready": True,
            "toy_readiness": readiness,
            "self_owned_toy_only": True,
            "unique_runtimeplan_runner": True,
            "runner_manages_controller_task_lifecycle": True,
            "runtime_session_created": False,
            "qt_changed": False,
            "window": {
                "hwnd": window.hwnd,
                "title": window.title,
                "client_rect": window.client_rect.to_tuple() if window.client_rect else None,
            },
            "runtime_result": _runtime_result_payload(result),
            "controller_task_result": task,
            "runtime_events": runtime_events,
            "all_inputs_released": bool(driver.input_clean),
            "terminal_reason": str(controller_result.get("reason", task.get("detail", "")) or ""),
            "next_allowed_step": "V4.211.0 Real MoveTo closure",
        }
        write_v4210_report(payload, output_dir)
        return payload
    except Exception as exc:
        if driver is not None:
            try:
                driver.release_all("real_toy_startup_or_execution_failure")
            except Exception:
                pass
        payload = {
            "schema_version": V4210_SCHEMA,
            "contract": V4210_CONTRACT,
            "ok": False,
            "primary_state_delta": V4210_PRIMARY_STATE_DELTA,
            "requested_real_input": bool(real_input),
            "real_smoke_attempted": True,
            "real_capture": False,
            "real_input": False,
            "toy_host_ready": False,
            "toy_readiness": {
                "ready": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            "self_owned_toy_only": True,
            "unique_runtimeplan_runner": True,
            "runner_manages_controller_task_lifecycle": True,
            "runtime_session_created": False,
            "qt_changed": False,
            "runtime_result": {},
            "controller_task_result": {},
            "runtime_events": [],
            "all_inputs_released": bool(driver is None or driver.input_clean),
            "terminal_reason": "toy_host_readiness_or_runner_execution_failed",
            "next_allowed_step": "V4.211.0 Real MoveTo closure",
        }
        write_v4210_report(payload, output_dir)
        return payload
    finally:
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def validate_v4210_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != V4210_SCHEMA:
        errors.append("schema_version")
    if payload.get("contract") != V4210_CONTRACT:
        errors.append("contract")
    if payload.get("ok") is not True:
        errors.append("ok")
    if payload.get("primary_state_delta") != V4210_PRIMARY_STATE_DELTA:
        errors.append("primary_state_delta")
    if payload.get("unique_runtimeplan_runner") is not True:
        errors.append("unique_runtimeplan_runner")
    if payload.get("runner_manages_controller_task_lifecycle") is not True:
        errors.append("runner_manages_controller_task_lifecycle")
    if payload.get("runtime_session_created") is not False:
        errors.append("runtime_session_created")
    if payload.get("qt_changed") is not False:
        errors.append("qt_changed")
    if payload.get("all_inputs_released") is not True:
        errors.append("all_inputs_released")
    if require_real_input:
        if payload.get("real_smoke_attempted") is not True:
            errors.append("real_smoke_attempted")
        if payload.get("real_capture") is not True:
            errors.append("real_capture")
        if payload.get("real_input") is not True:
            errors.append("real_input")
    else:
        if payload.get("success_failure_cancelled_routes_proven") is not True:
            errors.append("success_failure_cancelled_routes_proven")
        if payload.get("runtime_events_emitted_during_controller_execution") is not True:
            errors.append("runtime_events_emitted_during_controller_execution")
        if payload.get("runner_continues_high_level_task_flow_after_terminal_result") is not True:
            errors.append("runner_continues_high_level_task_flow_after_terminal_result")
    return not errors, errors


def render_v4210_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.210 Runner-managed ControllerTask",
        "======================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Unique RuntimePlan Runner: {payload.get('unique_runtimeplan_runner')}",
        f"Runner manages ControllerTask lifecycle: {payload.get('runner_manages_controller_task_lifecycle')}",
        f"Controller child task, not Runtime: {payload.get('controller_is_child_task_not_runtime', True)}",
        f"RuntimeSession created: {payload.get('runtime_session_created')}",
        f"Qt changed: {payload.get('qt_changed')}",
        f"All inputs released: {payload.get('all_inputs_released')}",
        f"Real smoke attempted: {payload.get('real_smoke_attempted', False)}",
        f"Real capture: {payload.get('real_capture', False)}",
        f"Real input: {payload.get('real_input', False)}",
        f"Terminal reason: {payload.get('terminal_reason')}",
    ]
    for item in payload.get("scenarios", []) if isinstance(payload.get("scenarios"), list) else []:
        lines.append(
            f"  - {item.get('name')}: ok={item.get('ok')} route={item.get('expected_route')} "
            f"visited={' -> '.join(item.get('visited', []))} input_clean={item.get('input_clean')}"
        )
    return "\n".join(lines) + "\n"


def write_v4210_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "v4210_runner_managed_controller_task.json"
    text_path = output / "v4210_runner_managed_controller_task.txt"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_v4210_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "V4210_SCHEMA",
    "V4210_CONTRACT",
    "V4210_PRIMARY_STATE_DELTA",
    "RunnerManagedMoveToExecutor",
    "build_v4210_task_flow_plan",
    "run_v4210_focused_matrix",
    "run_v4210_real_toy_controller_task",
    "validate_v4210_report",
    "render_v4210_report",
    "write_v4210_report",
]
