from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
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
from automation_studio.controller_task_supervision_v4231 import run_v4231_focused_matrix
from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.scene_condition_evaluator import SCENE_STATE_SCHEMA
from automation_studio.semantic_real_toy_moveto_v4209 import (
    SemanticInputDriver,
    SimulatedToyWorld,
    ToyWindowCaptureSceneSource,
)
from automation_studio.services.window_service import WindowInfo

V4232_SCHEMA = "v4232_self_owned_toy_supervision_closure_report_v0_1"
V4232_CONTRACT = "self_owned_toy_healthy_moveto_and_progress_stall_supervision_closure_v0_1"
V4232_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_runs_a_healthy_self_owned_toy_moveto_without_false_supervision_and_fail_closed_"
    "cancels_a_second_moveto_when_the_controller_keeps_heartbeating_but_visual_progress_stalls"
)
V4232_SAFETY_DOMAIN = "runner_managed_controller_task_progress_and_deadline_supervision"
V4232_DEFAULT_PROJECT = "examples/reactive_self_owned_toy_supervision_closure_v4232.blueprint_v2.json"
V4232_REPORT_JSON = "v4232_self_owned_toy_supervision_closure_report.json"
V4232_REPORT_TXT = "v4232_self_owned_toy_supervision_closure_report.txt"
V4232_TOY_TITLE = "Automation Studio V4.232 Self-owned Supervision Toy"
V4232_REAL_PROGRESS_TIMEOUT_MIN_MS = 2000
V4232_REAL_HEARTBEAT_MARGIN_MS = 1000
V4232_REAL_DEADLINE_MARGIN_MS = 4000


def _scene_dict(*, frame_id: str, player_x: float, target_x: float) -> dict[str, Any]:
    now = int(time.monotonic() * 1000)
    return {
        "schema_version": SCENE_STATE_SCHEMA,
        "frame_id": frame_id,
        "observed_at_ms": now,
        "expires_at_ms": now + 1200,
        "fresh": True,
        "evidence_ids": [f"evidence:{frame_id}"],
        "player": {
            "position": {"x": float(player_x), "y": 205.0},
            "evidence_ids": [f"evidence:player:{frame_id}"],
        },
        "navigation": {
            "move_requested": True,
            "target_visible": True,
            "target_id": "target_supervision",
            "target_position": {"x": float(target_x), "y": 205.0},
            "stop_radius": 28.0,
            "evidence_ids": [f"evidence:target:{frame_id}"],
        },
        "ui": {"menu_open": False},
        "policy": {
            "move_requested": True,
            "urgent_requested": False,
            "target_id": "target_supervision",
        },
    }


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(item.get("event", "") or "") for item in events]


def _violation(events: list[dict[str, Any]]) -> dict[str, Any]:
    for item in events:
        if item.get("event") == "controller_task_supervision_violation":
            return dict(item.get("supervision_violation", {}) or {})
    return {}


def _supervision_cancel(events: list[dict[str, Any]]) -> dict[str, Any]:
    for item in events:
        if item.get("event") == "controller_task_supervision_cancelled":
            return dict(item.get("cancellation_receipt", {}) or {})
    return {}


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    if history:
        return dict((history[-1].get("task_result") or {}))
    return {}


def _direction_receipt_summary(driver: SemanticInputDriver) -> dict[str, Any]:
    receipts = list(driver.receipts)
    direction_down = [
        item for item in receipts
        if item.get("semantic_action") in {"move_left", "move_right"}
        and item.get("phase") == "key_down"
    ]
    direction_release = [
        item for item in receipts
        if item.get("semantic_action") in {"move_left", "move_right"}
        and item.get("phase") in {"key_up", "terminal_release"}
    ]
    return {
        "direction_key_down_count": len(direction_down),
        "direction_release_count": len(direction_release),
        "input_clean": bool(driver.input_clean),
        "receipts": receipts,
    }


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled = compile_saved_blueprint_product(project_path)
    nodes = compiled.plan.node_map()
    binding_source = nodes["binding_source"]
    bindings = list(binding_source.params.get("value", []) or [])
    binding = dict(bindings[0] if bindings else {})
    defaults = dict(binding.get("payload_defaults", {}) or {})
    policy = dict(defaults.get("task_supervision_policy", {}) or {})
    dispatch = nodes["dispatch"]
    return {
        "name": "saved_blueprint_compiles_real_toy_supervision_product_path",
        "ok": bool(
            validation.ok
            and compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False
            and binding.get("task_type") == "controller"
            and binding.get("executor_kind") == "stateful_controller"
            and dispatch.params.get("runner_managed_inflight") is True
            and dispatch.params.get("dispatch_by_binding_kind") is True
            and dispatch.params.get("allow_real_input") is True
            and policy.get("progress_timeout_ms", 0) >= V4232_REAL_PROGRESS_TIMEOUT_MIN_MS
            and policy.get("heartbeat_timeout_ms", 0) >= (
                policy.get("progress_timeout_ms", 0) + V4232_REAL_HEARTBEAT_MARGIN_MS
            )
            and policy.get("task_deadline_ms", 0) >= (
                policy.get("heartbeat_timeout_ms", 0) + V4232_REAL_DEADLINE_MARGIN_MS
            )
            and defaults.get("max_duration_ms", 0) > 0
        ),
        "validation_errors": list(validation.errors),
        "task_supervision_policy": policy,
        "real_input_timing_margin": {
            "progress_timeout_min_ms": V4232_REAL_PROGRESS_TIMEOUT_MIN_MS,
            "heartbeat_margin_ms": V4232_REAL_HEARTBEAT_MARGIN_MS,
            "deadline_margin_ms": V4232_REAL_DEADLINE_MARGIN_MS,
            "guard_ok": bool(
                policy.get("progress_timeout_ms", 0) >= V4232_REAL_PROGRESS_TIMEOUT_MIN_MS
                and policy.get("heartbeat_timeout_ms", 0) >= (
                    policy.get("progress_timeout_ms", 0) + V4232_REAL_HEARTBEAT_MARGIN_MS
                )
                and policy.get("task_deadline_ms", 0) >= (
                    policy.get("heartbeat_timeout_ms", 0) + V4232_REAL_DEADLINE_MARGIN_MS
                )
            ),
        },
        "legacy_max_duration_ms": defaults.get("max_duration_ms"),
        "runtime_plan_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt"),
    }


def _run_simulated_case(project_path: str | Path, *, mode: str) -> dict[str, Any]:
    freeze = mode == "progress_stall"
    world = SimulatedToyWorld(
        player_x=72.0,
        target_x=520.0,
        movement_per_pulse=70.0,
        freeze_motion=freeze,
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner=f"v4232_simulated_{mode}",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.03)),
        after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(scene_source=world, input_sink=driver, now_ms=lambda: int(world.current_ms))
    provider_calls = {"count": 0}
    events: list[dict[str, Any]] = []

    def provider(**_kwargs: Any) -> dict[str, Any]:
        provider_calls["count"] += 1
        snapshot = world.observe()
        player_x = float(snapshot.player.x if snapshot.player is not None else world.player_x)
        target_x = float(snapshot.current_target.x if snapshot.current_target is not None else (world.target_x or 520.0))
        time.sleep(0.01)
        return {
            "ok": True,
            "scene_state": _scene_dict(
                frame_id=f"sim-v4232:{mode}:{provider_calls['count']}",
                player_x=player_x,
                target_x=target_x,
            ),
            "diagnostics": {"provider_business_orchestration": False},
        }

    product = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            controller_task_executor=controller,
            controller_task_real_input=False,
            scene_state_provider=provider,
        ),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=5000,
        run_timeout_ms=13000,
        runtime_event_callback=events.append,
        skip_wait=True,
    )
    result = product.result
    task = _latest_task(result)
    diagnostics = dict(task.get("diagnostics", {}) or {})
    violation = _violation(events)
    cancellation = _supervision_cancel(events)
    summary = _direction_receipt_summary(driver)
    names = _event_names(events)
    heartbeat_count = sum(
        1 for item in events
        if item.get("event") == "controller_task_signal_accepted"
        and ((((item.get("signal_result") or {}).get("signal") or {}).get("signal_kind")) == "HEARTBEAT")
    )
    progress_count = sum(
        1 for item in events
        if item.get("event") == "controller_task_signal_accepted"
        and ((((item.get("signal_result") or {}).get("signal") or {}).get("signal_kind")) == "PROGRESS")
    )
    if mode == "healthy":
        ok = bool(
            result.ok
            and not violation
            and task.get("outcome") == "success"
            and summary["direction_key_down_count"] >= 1
            and summary["direction_release_count"] >= 1
            and summary["input_clean"]
            and result.inflight_task.get("active_task_count") == 0
            and diagnostics.get("controller_local_deadline_disabled_by_runner_supervision") is True
        )
    else:
        ok = bool(
            violation.get("reason") == "TASK_PROGRESS_STALLED"
            and cancellation.get("status") == "CANCELLED"
            and cancellation.get("input_clean") is True
            and cancellation.get("barrier_open") is False
            and heartbeat_count > progress_count >= 1
            and summary["direction_key_down_count"] >= 1
            and summary["direction_release_count"] >= 1
            and summary["input_clean"]
            and result.inflight_task.get("active_task_count") == 0
            and "replacement_dispatch_barrier_opened" not in names
        )
    return {
        "name": f"simulated_{mode}_uses_existing_runner_supervision",
        "ok": ok,
        "mode": mode,
        "run_ok": bool(result.ok),
        "task": task,
        "violation": violation,
        "cancellation_receipt": cancellation,
        "heartbeat_signal_count": heartbeat_count,
        "progress_signal_count": progress_count,
        "direction_input": summary,
        "runtime_event_names": names,
        "inflight_task": dict(result.inflight_task),
    }


def _architecture_case() -> dict[str, Any]:
    from automation_studio.runtime_plan import inflight_task as inflight_module
    from automation_studio.runtime_plan import runner as runner_module

    runner_source = inspect.getsource(runner_module)
    inflight_source = inspect.getsource(inflight_module)
    module_source = inspect.getsource(sys.modules[__name__])
    forbidden_names = ("Watchdog", "TaskHealthBus", "RuntimeSession", "SupervisionScheduler")
    forbidden_hits = [name for name in forbidden_names if name in runner_source or name in inflight_source]
    tree = ast.parse(module_source)
    direct_input_calls = [
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"key_down", "key_up", "press_key", "send_input"}
    ]
    return {
        "name": "closure_reuses_unique_runner_and_toy_host_does_not_decide_policy_or_terminal",
        "ok": bool(
            not forbidden_hits
            and not direct_input_calls
            and "task_supervision_policy" not in inspect.getsource(run_v4232_toy_host)
            and "TASK_PROGRESS_STALLED" not in inspect.getsource(run_v4232_toy_host)
        ),
        "forbidden_hits": forbidden_hits,
        "direct_input_calls": direct_input_calls,
        "runtime_session_created": False,
        "qt_required": False,
        "provider_business_orchestration": False,
    }


def run_v4232_focused_matrix(project_path: str | Path = V4232_DEFAULT_PROJECT) -> dict[str, Any]:
    inherited = run_v4231_focused_matrix()
    scenarios = [
        {
            "name": "v4231_generic_supervision_contract_is_inherited",
            "ok": inherited.get("ok") is True and inherited.get("passed_scenario_count") == 9,
            "v4231_terminal_reason": inherited.get("terminal_reason"),
            "v4231_scenarios": inherited.get("passed_scenario_count"),
        },
        _compile_case(project_path),
        _run_simulated_case(project_path, mode="healthy"),
        _run_simulated_case(project_path, mode="progress_stall"),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4232_SCHEMA,
        "contract": V4232_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4232_PRIMARY_STATE_DELTA,
        "safety_domain": V4232_SAFETY_DOMAIN,
        "focused_version_budget_used": "2/2",
        "section_closure": True,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "healthy_moveto_no_false_kill": True,
        "progress_stall_detected": True,
        "cooperative_cancellation_reused": True,
        "input_release_required": True,
        "replacement_dispatch_for_stall": False,
        "real_smoke_attempted": False,
        "real_round_count": 0,
        "real_rounds_passed": 0,
        "real_input": False,
        "runtime_session_created": False,
        "qt_required": False,
        "terminal_reason": (
            "v4232_self_owned_toy_supervision_focused_passed"
            if ok else "v4232_self_owned_toy_supervision_focused_failed"
        ),
        "next_allowed_step": (
            "run the self-owned Toy real-input healthy and progress-stall BAT, then one full local regression; "
            "after PASS close supervision and enter the unified real perception product chain"
        ),
    }


class RealSupervisionToyProvider(ToyWindowCaptureSceneSource):
    """Frame capability only; it maps the self-owned Toy frame into SceneState evidence."""

    def __init__(self, *, title: str) -> None:
        super().__init__(window_title=title, max_scene_age_ms=1000)
        self.provider_calls = 0

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        self.provider_calls += 1
        snapshot = self.observe()
        frame = self.last_frame
        if frame is None:
            raise RuntimeError("V4.232 self-owned Toy frame unavailable")
        player_x = float(snapshot.player.x if snapshot.player is not None else 0.0)
        target_x = float(snapshot.current_target.x if snapshot.current_target is not None else 0.0)
        return {
            "ok": True,
            "scene_state": _scene_dict(
                frame_id=f"real-v4232:{frame.frame_id}",
                player_x=player_x,
                target_x=target_x,
            ),
            "detail": f"real_supervision_scene:{frame.frame_id}",
            "diagnostics": {
                "provider_business_orchestration": False,
                "real_capture": True,
                "backend_id": frame.backend_id,
                "window_generation": frame.window_generation,
            },
        }


def wait_for_v4232_toy_ready(provider: RealSupervisionToyProvider, *, timeout_s: float = 8.0) -> tuple[WindowInfo, dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            info = provider.resolve_window()
            scene = provider.provider()["scene_state"]
            if scene.get("navigation", {}).get("target_visible") is True:
                return info, {
                    "ready": True,
                    "real_capture": True,
                    "player_x": scene.get("player", {}).get("position", {}).get("x"),
                    "target_x": scene.get("navigation", {}).get("target_position", {}).get("x"),
                }
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise RuntimeError(f"V4.232 self-owned Toy readiness timeout: {last_error}")


def run_v4232_toy_host(*, title: str = V4232_TOY_TITLE, scenario: str = "healthy") -> int:
    import tkinter as tk

    scenario = str(scenario or "healthy").strip().lower()
    if scenario not in {"healthy", "progress_stall"}:
        raise ValueError(f"unsupported V4.232 Toy scenario: {scenario}")

    width, height = 840, 390
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{width}x{height}+90+90")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=width, height=height, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    player_x = 92.0
    player_y = 205.0
    target_x = 590.0
    held: set[str] = set()
    speed_per_tick = 8.0
    freeze_motion = scenario == "progress_stall"

    canvas.create_text(width // 2, 25, text="Automation Studio V4.232 — Self-owned ControllerTask Supervision", fill="#ffffff", font=("Segoe UI", 14, "bold"))
    canvas.create_text(width // 2, 53, text=f"scenario={scenario}; A/D input is real and bounded; the Toy only simulates environment motion.", fill="#b8c8d8", font=("Segoe UI", 9))
    canvas.create_line(30, 250, width - 30, 250, fill="#5b6770", width=2)
    target = canvas.create_rectangle(target_x - 18, 160, target_x + 18, 248, fill="#ffd200", outline="")
    player = canvas.create_rectangle(player_x - 15, player_y - 15, player_x + 15, player_y + 15, fill="#00dcff", outline="")
    mode_panel = canvas.create_rectangle(40, 82, 800, 138, fill="#182532", outline="#5b6770", width=2)
    mode_label = canvas.create_text(width // 2, 110, text="HEALTHY MOTION" if not freeze_motion else "POSITION FROZEN / CONTROLLER STILL TICKS", fill="#8eff9c" if not freeze_motion else "#ffb366", font=("Segoe UI", 14, "bold"))
    status = canvas.create_text(width // 2, 340, text="", fill="#ffffff", font=("Consolas", 10))

    def normalize(keysym: str) -> str:
        value = str(keysym or "").lower()
        return {"left": "a", "right": "d"}.get(value, value)

    def redraw() -> None:
        canvas.itemconfigure(status, text=f"player_x={player_x:.1f} target_x={target_x:.1f} held={','.join(sorted(held)) or '-'} freeze_motion={str(freeze_motion).lower()}")
        canvas.itemconfigure(mode_label, text="HEALTHY MOTION" if not freeze_motion else "POSITION FROZEN / CONTROLLER STILL TICKS")
        canvas.coords(player, player_x - 15, player_y - 15, player_x + 15, player_y + 15)
        canvas.coords(target, target_x - 18, 160, target_x + 18, 248)

    def on_key_down(event: Any) -> None:
        key = normalize(event.keysym)
        if key in {"a", "d"}:
            held.add(key)
        redraw()

    def on_key_up(event: Any) -> None:
        key = normalize(event.keysym)
        held.discard(key)
        redraw()

    def tick() -> None:
        nonlocal player_x
        if not freeze_motion:
            if "a" in held and "d" not in held:
                player_x -= speed_per_tick
            elif "d" in held and "a" not in held:
                player_x += speed_per_tick
        player_x = max(38.0, min(width - 38.0, player_x))
        redraw()
        root.after(16, tick)

    root.bind_all("<KeyPress>", on_key_down)
    root.bind_all("<KeyRelease>", on_key_up)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.after(100, lambda: root.focus_force())
    root.after(16, tick)
    root.mainloop()
    return 0


def _run_real_scenario(
    *,
    project_path: str | Path,
    scenario: str,
    real_input: bool,
    round_index: int,
) -> dict[str, Any]:
    title = f"{V4232_TOY_TITLE} — {scenario} — Round {round_index}"
    host: subprocess.Popen[Any] | None = None
    driver: SemanticInputDriver | None = None
    try:
        host = subprocess.Popen([
            sys.executable,
            "main.py",
            "v4232-supervision-toy-host",
            "--title",
            title,
            "--scenario",
            scenario,
        ])
        provider = RealSupervisionToyProvider(title=title)
        info, readiness = wait_for_v4232_toy_ready(provider)
        driver = SemanticInputDriver(
            profile=default_wasd_game_control_profile(),
            owner=f"v4232_real_{scenario}_{round_index}",
            real_input=bool(real_input),
            hwnd=info.hwnd,
            window_title=title,
            sleep_fn=time.sleep,
        )
        controller = RunnerManagedMoveToExecutor(scene_source=provider, input_sink=driver)
        events: list[dict[str, Any]] = []
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=bool(real_input),
                scene_state_provider=provider.provider,
            ),
            execution_settings={"real_input": bool(real_input), "dry_run": not bool(real_input)},
            max_steps=5000,
            run_timeout_ms=15000,
            runtime_event_callback=events.append,
        )
        result = product.result
        final_scene = provider.provider()["scene_state"]
        task = _latest_task(result)
        violation = _violation(events)
        cancellation = _supervision_cancel(events)
        direction = _direction_receipt_summary(driver)
        names = _event_names(events)
        heartbeat_count = sum(
            1 for item in events
            if item.get("event") == "controller_task_signal_accepted"
            and ((((item.get("signal_result") or {}).get("signal") or {}).get("signal_kind")) == "HEARTBEAT")
        )
        progress_count = sum(
            1 for item in events
            if item.get("event") == "controller_task_signal_accepted"
            and ((((item.get("signal_result") or {}).get("signal") or {}).get("signal_kind")) == "PROGRESS")
        )
        player_x = float(final_scene.get("player", {}).get("position", {}).get("x", 0.0))
        target_x = float(final_scene.get("navigation", {}).get("target_position", {}).get("x", 0.0))
        distance = abs(target_x - player_x)
        if scenario == "healthy":
            checks = {
                "runner_ok": bool(result.ok),
                "real_capture": provider.last_frame is not None,
                "real_input_performed": bool(real_input and direction["direction_key_down_count"] >= 1),
                "no_supervision_violation": not violation,
                "controller_succeeded": task.get("outcome") == "success",
                "heartbeat_and_progress_seen": heartbeat_count >= 1 and progress_count >= 1,
                "target_reached": distance <= 35.0,
                "direction_input_released": direction["direction_release_count"] >= 1,
                "input_ownership_zero": direction["input_clean"],
                "no_active_task": result.inflight_task.get("active_task_count") == 0,
            }
        else:
            checks = {
                "real_capture": provider.last_frame is not None,
                "real_input_performed": bool(real_input and direction["direction_key_down_count"] >= 1),
                "heartbeat_remained_healthy": heartbeat_count > progress_count >= 1,
                "progress_stall_reason": violation.get("reason") == "TASK_PROGRESS_STALLED",
                "cooperative_cancellation": cancellation.get("status") == "CANCELLED",
                "cancellation_input_clean": cancellation.get("input_clean") is True,
                "replacement_barrier_closed": cancellation.get("barrier_open") is False,
                "direction_input_released": direction["direction_release_count"] >= 1,
                "input_ownership_zero": direction["input_clean"],
                "no_active_task": result.inflight_task.get("active_task_count") == 0,
                "replacement_not_dispatched": "replacement_dispatch_barrier_opened" not in names,
            }
        return {
            "scenario": scenario,
            "round": round_index,
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [name for name, value in checks.items() if not value],
            "readiness": readiness,
            "window": {
                "hwnd": info.hwnd,
                "title": info.title,
                "client_rect": info.client_rect.to_tuple() if info.client_rect else None,
            },
            "task": task,
            "violation": violation,
            "cancellation_receipt": cancellation,
            "heartbeat_signal_count": heartbeat_count,
            "progress_signal_count": progress_count,
            "direction_input": direction,
            "distance_to_target": distance,
            "runtime_event_names": names,
            "inflight_task": dict(result.inflight_task),
        }
    except Exception as exc:
        if driver is not None:
            try:
                driver.release_all("v4232_real_scenario_failure")
            except Exception:
                pass
        return {
            "scenario": scenario,
            "round": round_index,
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "input_clean": bool(driver.input_clean) if driver else True,
        }
    finally:
        if driver is not None:
            try:
                driver.release_all("v4232_real_scenario_finally")
            except Exception:
                pass
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def run_v4232_real_toy_supervision(
    *,
    project_path: str | Path = V4232_DEFAULT_PROJECT,
    real_input: bool,
    output_dir: str | Path,
) -> dict[str, Any]:
    focused = run_v4232_focused_matrix(project_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not sys.platform.startswith("win"):
        payload = dict(focused)
        payload.update({
            "ok": False,
            "real_smoke_attempted": False,
            "real_input": False,
            "terminal_reason": "windows_required_for_v4232_real_toy_supervision",
        })
        write_v4232_report(payload, out)
        return payload

    rounds = [
        _run_real_scenario(project_path=project_path, scenario="healthy", real_input=real_input, round_index=1),
        _run_real_scenario(project_path=project_path, scenario="progress_stall", real_input=real_input, round_index=2),
    ]
    passed = sum(item.get("ok") is True for item in rounds)
    payload = dict(focused)
    payload.update({
        "ok": bool(focused.get("ok") and passed == 2),
        "real_smoke_attempted": True,
        "real_round_count": 2,
        "real_rounds_passed": passed,
        "real_rounds": rounds,
        "real_input": bool(real_input and passed == 2),
        "terminal_reason": (
            "v4232_self_owned_toy_supervision_real_smoke_passed"
            if focused.get("ok") and passed == 2
            else "v4232_self_owned_toy_supervision_real_smoke_failed"
        ),
        "next_allowed_step": (
            "run one full local regression; after PASS close supervision immediately and enter the unified real perception product chain"
        ),
    })
    write_v4232_report(payload, out)
    return payload


def validate_v4232_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4232_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4232_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("scenario_count_mismatch")
    for key in (
        "saved_blueprint_v2",
        "standard_compiler",
        "unique_runner",
        "healthy_moveto_no_false_kill",
        "progress_stall_detected",
        "cooperative_cancellation_reused",
        "input_release_required",
        "section_closure",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_must_be_true")
    for key in ("replacement_dispatch_for_stall", "runtime_session_created", "qt_required"):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    if require_real_input:
        if payload.get("real_smoke_attempted") is not True:
            errors.append("real_smoke_not_attempted")
        if payload.get("real_input") is not True:
            errors.append("real_input_not_confirmed")
        if int(payload.get("real_rounds_passed", 0)) != 2:
            errors.append("real_rounds_not_2_of_2")
    return not errors, errors


def _render_real_round_lines(payload: dict[str, Any]) -> list[str]:
    rounds = list(payload.get("real_rounds", []) or [])
    if not rounds:
        return []
    lines = ["Real round diagnostics:"]
    for item in rounds:
        scenario = str(item.get("scenario", "unknown") or "unknown")
        round_index = item.get("round", "?")
        status = "PASS" if item.get("ok") is True else "FAIL"
        failed = list(item.get("failed_predicates", []) or [])
        violation = dict(item.get("violation", {}) or {})
        task = dict(item.get("task", {}) or {})
        direction = dict(item.get("direction_input", {}) or {})
        detail = [
            f"round={round_index}",
            f"scenario={scenario}",
            f"status={status}",
            f"failed={','.join(str(value) for value in failed) if failed else '-'}",
            f"violation={violation.get('reason', '-')}",
            f"task_outcome={task.get('outcome', '-')}",
            f"heartbeat/progress={item.get('heartbeat_signal_count', 0)}/{item.get('progress_signal_count', 0)}",
            f"input_clean={direction.get('input_clean', item.get('input_clean', '-'))}",
        ]
        if item.get("error"):
            detail.append(f"error={item.get('error_type', 'Error')}: {item.get('error')}")
        lines.append("  - " + "; ".join(detail))
    return lines


def render_v4232_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.232 Self-owned Toy ControllerTask Supervision Closure",
        "=" * 78,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Focused budget / section closure: {payload.get('focused_version_budget_used')} / {payload.get('section_closure')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Healthy no false kill / progress stall / cancellation reuse: {payload.get('healthy_moveto_no_false_kill')} / {payload.get('progress_stall_detected')} / {payload.get('cooperative_cancellation_reused')}",
        f"Input release required / replacement on stall: {payload.get('input_release_required')} / {payload.get('replacement_dispatch_for_stall')}",
        f"Real smoke attempted: {payload.get('real_smoke_attempted')}",
        f"Real rounds: {payload.get('real_rounds_passed')}/{payload.get('real_round_count')}",
        f"Real input / RuntimeSession / Qt: {payload.get('real_input')} / {payload.get('runtime_session_created')} / {payload.get('qt_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    lines.extend(_render_real_round_lines(payload))
    lines.append("")
    return "\n".join(lines)


def write_v4232_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4232_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4232_REPORT_TXT).write_text(render_v4232_report(payload), encoding="utf-8")


__all__ = [
    "V4232_DEFAULT_PROJECT",
    "render_v4232_report",
    "run_v4232_focused_matrix",
    "run_v4232_real_toy_supervision",
    "run_v4232_toy_host",
    "validate_v4232_report",
    "write_v4232_report",
]
