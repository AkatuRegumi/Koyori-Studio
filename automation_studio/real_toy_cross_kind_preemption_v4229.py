from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.controller_task import RuntimeControllerTaskResult
from automation_studio.runtime_plan.inflight_task import ControllerTaskCancellationToken
from automation_studio.scene_condition_evaluator import SCENE_STATE_SCHEMA
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import (
    PLAYER_RGB,
    TARGET_RGB,
    SemanticInputDriver,
    SimulatedToyWorld,
    ToyWindowCaptureSceneSource,
)
from automation_studio.services.window_service import WindowInfo

V4229_SCHEMA = "v4229_real_toy_cross_kind_preemption_report_v0_1"
V4229_CONTRACT = "saved_blueprint_real_moveto_to_arbitrary_atomic_replacement_with_release_barrier_v0_1"
V4229_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_uses_binding_kind_dispatch_so_a_higher_priority_arbitrary_atomic_semantic_action_"
    "cancels_a_running_real_moveto_controller_and_cannot_dispatch_until_direction_input_release_is_acknowledged"
)
V4229_SAFETY_DOMAIN = "runner_managed_cooperative_inflight_task_cancellation"
V4229_DEFAULT_PROJECT = "examples/reactive_real_toy_moveto_atomic_preemption.blueprint_v2.json"
V4229_REPORT_JSON = "v4229_real_toy_cross_kind_preemption_report.json"
V4229_REPORT_TXT = "v4229_real_toy_cross_kind_preemption_report.txt"
V4229_TOY_TITLE = "Automation Studio V4.229 Self-owned Preemption Toy"
URGENT_RGB = (255, 64, 64)
MENU_RGB = (255, 68, 204)


def _scene_dict(
    *,
    frame_id: str,
    player_x: float,
    target_x: float,
    urgent_requested: bool,
    menu_open: bool,
    fresh: bool = True,
) -> dict[str, Any]:
    now = int(time.monotonic() * 1000)
    return {
        "schema_version": SCENE_STATE_SCHEMA,
        "frame_id": frame_id,
        "observed_at_ms": now,
        "expires_at_ms": now + 1200,
        "fresh": bool(fresh),
        "evidence_ids": [f"evidence:{frame_id}"],
        "player": {
            "hp_ratio": 1.0,
            "position": {"x": float(player_x), "y": 150.0},
            "evidence_ids": [f"evidence:player:{frame_id}"],
        },
        "navigation": {
            "move_requested": not bool(menu_open),
            "target_visible": True,
            "target_id": "target_alpha",
            "target_position": {"x": float(target_x), "y": 150.0},
            "stop_radius": 28.0,
            "evidence_ids": [f"evidence:target:{frame_id}"],
        },
        "ui": {
            "menu_open": bool(menu_open),
            "open_menu_requested": bool(urgent_requested and not menu_open),
            "menu_id": "interrupt_panel",
            "evidence_ids": [f"evidence:ui:{frame_id}"],
        },
        "policy": {
            "move_requested": not bool(menu_open),
            "urgent_requested": bool(urgent_requested and not menu_open),
            "target_id": "target_alpha",
        },
    }


class SimulatedPreemptionWorld:
    """Focused fixture exposing the same scene source to both executors."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.move_world = SimulatedToyWorld(
            player_x=40.0,
            target_x=900.0,
            movement_per_pulse=12.0,
        )
        self.urgent_requested = False
        self.menu_open = False
        self.provider_calls = 0

    def observe(self) -> Any:
        with self._lock:
            return self.move_world.observe()

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        with self._lock:
            self.provider_calls += 1
            snapshot = self.move_world.observe()
            player_x = float(snapshot.player.x if snapshot.player is not None else self.move_world.player_x)
            target_x = float(
                snapshot.current_target.x
                if snapshot.current_target is not None
                else (self.move_world.target_x or 900.0)
            )
            return {
                "ok": True,
                "scene_state": _scene_dict(
                    frame_id=f"sim-preemption:{self.provider_calls}",
                    player_x=player_x,
                    target_x=target_x,
                    urgent_requested=self.urgent_requested,
                    menu_open=self.menu_open,
                ),
                "detail": f"simulated_preemption_scene:{self.provider_calls}",
                "diagnostics": {"provider_business_orchestration": False},
            }

    def on_pulse(self, action: SemanticControlAction, duration_ms: int) -> None:
        with self._lock:
            self.move_world.on_pulse(action, duration_ms)
            if action in {SemanticControlAction.MOVE_LEFT, SemanticControlAction.MOVE_RIGHT}:
                self.urgent_requested = True
            elif action == SemanticControlAction.OPEN_MENU:
                self.menu_open = True


class DirtyCancellationExecutor:
    """Focused fail-closed fixture: cancellation terminates without clean input."""

    def __call__(
        self,
        *,
        task_cancellation: ControllerTaskCancellationToken | None = None,
        **_kwargs: Any,
    ) -> RuntimeControllerTaskResult:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if task_cancellation is not None and task_cancellation.requested:
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="cancelled",
                    detail="dirty_fixture_cancelled_without_release",
                    controller_result={"status": "CANCELLED", "input_clean": False, "real_input": False},
                    diagnostics={"input_clean": False, "fixture_only": True},
                )
            time.sleep(0.005)
        return RuntimeControllerTaskResult(
            ok=False,
            outcome="timeout",
            detail="dirty_fixture_timeout",
            controller_result={"status": "FAILED", "input_clean": False, "real_input": False},
            diagnostics={"input_clean": False, "fixture_only": True},
        )


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(item.get("event", "") or "") for item in events]


def _first_index(events: list[dict[str, Any]], predicate: Callable[[dict[str, Any]], bool]) -> int:
    for index, item in enumerate(events):
        if predicate(item):
            return index
    return -1


def _atomic_receipt(events: list[dict[str, Any]]) -> dict[str, Any]:
    for item in events:
        if item.get("event") != "active_goal_dispatch_resolved":
            continue
        envelope = dict(item.get("dispatch_envelope", {}) or {})
        receipt = dict(item.get("dispatch_receipt", {}) or {})
        if envelope.get("task_type") == "action" and receipt.get("status") == "SUCCEEDED":
            return receipt
    return {}


def _cancellation_receipt(events: list[dict[str, Any]]) -> dict[str, Any]:
    for item in events:
        if item.get("event") == "inflight_task_cancellation_accepted":
            return dict(item.get("cancellation_receipt", {}) or {})
    return {}


def _input_order(driver: SemanticInputDriver) -> dict[str, Any]:
    receipts = driver.receipts
    direction_down = next(
        (i for i, item in enumerate(receipts) if item.get("semantic_action") in {"move_left", "move_right"} and item.get("phase") == "key_down"),
        -1,
    )
    direction_release = next(
        (
            i
            for i, item in enumerate(receipts)
            if i > direction_down
            and item.get("semantic_action") in {"move_left", "move_right"}
            and item.get("phase") in {"key_up", "terminal_release"}
        ),
        -1,
    )
    atomic_down = next(
        (i for i, item in enumerate(receipts) if item.get("semantic_action") == "open_menu" and item.get("phase") == "key_down"),
        -1,
    )
    return {
        "direction_key_down_index": direction_down,
        "direction_release_index": direction_release,
        "atomic_key_down_index": atomic_down,
        "ok": 0 <= direction_down < direction_release < atomic_down,
        "receipts": receipts,
    }


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled = compile_saved_blueprint_product(project_path)
    dispatch = compiled.plan.node_map()["dispatch"]
    bindings = next(node for node in project.nodes if node.id == "binding_source").params["value"]
    kinds = {(item["task_type"], item["executor_kind"]) for item in bindings}
    return {
        "name": "saved_blueprint_compiles_mixed_binding_dispatch_path",
        "ok": bool(
            validation.ok
            and compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False
            and dispatch.params.get("dispatch_by_binding_kind") is True
            and dispatch.params.get("runner_managed_inflight") is True
            and kinds == {("controller", "stateful_controller"), ("action", "atomic_executor")}
        ),
        "validation_errors": list(validation.errors),
        "runtime_plan_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt"),
        "binding_kinds": sorted([list(item) for item in kinds]),
    }


def _run_simulated(project_path: str | Path, *, intent_kind: str = "project.interrupt_action") -> tuple[Any, list[dict[str, Any]], SemanticInputDriver, SimulatedPreemptionWorld, SemanticActionExecutor]:
    path = Path(project_path)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if intent_kind != "project.interrupt_action":
        project = load_blueprint_v2(project_path)
        rules_node = next(node for node in project.nodes if node.id == "rules_source")
        rules = list(rules_node.params.get("value", []) or [])
        rules[1]["candidate"]["intent_kind"] = intent_kind
        binding_node = next(node for node in project.nodes if node.id == "binding_source")
        bindings = list(binding_node.params.get("value", []) or [])
        bindings[1]["intent_kind"] = intent_kind
        bindings[1]["binding_id"] = f"binding:{intent_kind}:atomic"
        temporary = tempfile.TemporaryDirectory(prefix="v4229_intent_")
        path = Path(temporary.name) / "project.blueprint_v2.json"
        save_blueprint_v2(project, path)

    world = SimulatedPreemptionWorld()
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4229_shared_input_owner",
        real_input=False,
        sleep_fn=time.sleep,
        after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(
        scene_source=world,
        input_sink=driver,
        now_ms=lambda: int(world.move_world.current_ms),
    )
    atomic = SemanticActionExecutor(
        profile=default_wasd_game_control_profile(),
        input_sink=driver,
        scene_state_provider=world.provider,
        sleep_fn=time.sleep,
    )
    events: list[dict[str, Any]] = []
    try:
        product = run_saved_blueprint_product(
            path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=False,
                goal_dispatch_executor=atomic,
                goal_dispatch_executor_real_input=False,
                scene_state_provider=world.provider,
            ),
            max_steps=240,
            runtime_event_callback=events.append,
        )
        return product.result, events, driver, world, atomic
    finally:
        if temporary is not None:
            temporary.cleanup()


def _simulated_cross_kind_case(project_path: str | Path, *, intent_kind: str = "project.interrupt_action") -> dict[str, Any]:
    result, events, driver, world, atomic = _run_simulated(project_path, intent_kind=intent_kind)
    cancellation = _cancellation_receipt(events)
    receipt = _atomic_receipt(events)
    order = _input_order(driver)
    request_i = _first_index(events, lambda item: item.get("event") == "inflight_task_cancellation_requested")
    release_i = _first_index(events, lambda item: item.get("event") == "inflight_task_input_ownership_released")
    barrier_i = _first_index(events, lambda item: item.get("event") == "replacement_dispatch_barrier_opened")
    atomic_start_i = _first_index(
        events,
        lambda item: item.get("event") == "active_goal_dispatch_started"
        and (item.get("dispatch_envelope") or {}).get("task_type") == "action",
    )
    return {
        "name": f"running_moveto_is_cancelled_before_atomic_replacement:{intent_kind}",
        "ok": bool(
            result.ok
            and cancellation.get("status") == "CANCELLED"
            and cancellation.get("input_clean") is True
            and cancellation.get("barrier_open") is True
            and receipt.get("status") == "SUCCEEDED"
            and receipt.get("controller_started") is False
            and atomic.invocation_count == 1
            and world.menu_open
            and driver.input_clean
            and order["ok"]
            and 0 <= request_i < release_i < barrier_i < atomic_start_i
            and result.inflight_task.get("active_task_count") == 0
            and (result.inflight_task.get("shutdown") or {}).get("ok") is True
            and result.run_control.get("cancel_requested") is False
        ),
        "intent_kind": intent_kind,
        "cancellation_receipt": cancellation,
        "atomic_receipt": receipt,
        "event_names": _event_names(events),
        "event_order": {
            "cancel_request": request_i,
            "input_release": release_i,
            "barrier_open": barrier_i,
            "atomic_start": atomic_start_i,
        },
        "input_order": order,
        "menu_open": world.menu_open,
        "provider_calls": world.provider_calls,
        "inflight_task": dict(result.inflight_task),
        "run_control": dict(result.run_control),
    }


def _dirty_release_case(project_path: str | Path) -> dict[str, Any]:
    calls = {"provider": 0, "atomic": 0}

    def provider(**_kwargs: Any) -> dict[str, Any]:
        calls["provider"] += 1
        return {
            "ok": True,
            "scene_state": _scene_dict(
                frame_id=f"dirty:{calls['provider']}",
                player_x=40.0,
                target_x=900.0,
                urgent_requested=calls["provider"] >= 2,
                menu_open=False,
            ),
        }

    def atomic(**_kwargs: Any) -> dict[str, Any]:
        calls["atomic"] += 1
        raise AssertionError("atomic replacement must not run before clean release")

    events: list[dict[str, Any]] = []
    result = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            controller_task_executor=DirtyCancellationExecutor(),
            controller_task_real_input=False,
            goal_dispatch_executor=atomic,
            goal_dispatch_executor_real_input=False,
            scene_state_provider=provider,
        ),
        max_steps=120,
        runtime_event_callback=events.append,
        skip_wait=True,
    ).result
    cancellation = next(
        (
            dict(item.get("cancellation_receipt", {}) or {})
            for item in events
            if item.get("event") in {"inflight_task_cancellation_accepted", "inflight_task_cancellation_timeout"}
        ),
        {},
    )
    return {
        "name": "atomic_replacement_fails_closed_when_old_input_is_not_clean",
        "ok": bool(
            calls["atomic"] == 0
            and cancellation.get("input_clean") is False
            and cancellation.get("barrier_open") is False
            and "replacement_dispatch_barrier_opened" not in _event_names(events)
            and result.inflight_task.get("active_task_count") == 0
        ),
        "atomic_calls": calls["atomic"],
        "cancellation_receipt": cancellation,
        "event_names": _event_names(events),
        "inflight_task": dict(result.inflight_task),
    }


def _architecture_case() -> dict[str, Any]:
    from automation_studio.runtime_plan import inflight_task, runner

    runner_text = inspect.getsource(runner).lower()
    inflight_text = inspect.getsource(inflight_task).lower()
    focused_text = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(focused_text)
    forbidden_plan_calls = sorted(
        {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"RuntimeNode", "RuntimeEdge", "RuntimePlan"}
        }
    )
    return {
        "name": "unique_runner_remains_the_only_product_execution_fact",
        "ok": bool(
            "real_toy_cross_kind_preemption_v4229" not in runner_text
            and "runtimesession" not in inflight_text
            and "dispatch_by_binding_kind" in runner_text
            and not forbidden_plan_calls
        ),
        "focused_fixture_imported_by_runner": "real_toy_cross_kind_preemption_v4229" in runner_text,
        "runtime_session_created": False,
        "forbidden_plan_calls": forbidden_plan_calls,
    }


def run_v4229_focused_matrix(project_path: str | Path = V4229_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _simulated_cross_kind_case(project_path),
        _simulated_cross_kind_case(project_path, intent_kind="plugin.arbitrary_interrupt"),
        _dirty_release_case(project_path),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4229_SCHEMA,
        "contract": V4229_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4229_PRIMARY_STATE_DELTA,
        "safety_domain": V4229_SAFETY_DOMAIN,
        "focused_version_budget_used": "2/3",
        "section_closure": False,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "v4228_user_full_regression_sealed": True,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "dispatch_selected_from_executor_binding_kind": True,
        "real_moveto_controller_fixture": True,
        "arbitrary_atomic_intent_name": True,
        "cooperative_inflight_cancellation": True,
        "input_release_before_atomic_dispatch": True,
        "replacement_dispatch_barrier": True,
        "global_runner_cancel_separate": True,
        "real_smoke_attempted": False,
        "real_input": False,
        "runtime_session_created": False,
        "qt_required": False,
        "terminal_reason": (
            "v4229_real_toy_cross_kind_preemption_focused_passed"
            if ok
            else "v4229_real_toy_cross_kind_preemption_focused_failed"
        ),
        "next_allowed_step": (
            "run self-owned Toy real-input preemption BAT; after PASS continue same domain with timeout/refusal/stuck fail-closed closure"
        ),
    }


def _color_count(
    rgb: bytes,
    width: int,
    height: int,
    target: tuple[int, int, int],
    tolerance: int = 12,
) -> int:
    if width <= 0 or height <= 0 or len(rgb) < width * height * 3:
        return 0
    tr, tg, tb = target
    count = 0
    for index in range(0, len(rgb), 3):
        r, g, b = rgb[index : index + 3]
        if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
            count += 1
    return count


class RealPreemptionToyProvider(ToyWindowCaptureSceneSource):
    """Unified frame capability for the self-owned Toy; it does not arbitrate goals."""

    def __init__(self, *, title: str) -> None:
        super().__init__(window_title=title, max_scene_age_ms=800)
        self.provider_calls = 0
        self.last_menu_open = False
        self.last_urgent_requested = False

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        self.provider_calls += 1
        snapshot = self.observe()
        frame = self.last_frame
        if frame is None:
            raise RuntimeError("real preemption Toy frame unavailable")
        urgent = _color_count(frame.rgb_bytes, frame.width, frame.height, URGENT_RGB) >= 300
        menu_open = _color_count(frame.rgb_bytes, frame.width, frame.height, MENU_RGB) >= 1200
        self.last_urgent_requested = bool(urgent)
        self.last_menu_open = bool(menu_open)
        player_x = float(snapshot.player.x if snapshot.player is not None else 0.0)
        target_x = float(snapshot.current_target.x if snapshot.current_target is not None else 0.0)
        return {
            "ok": True,
            "scene_state": _scene_dict(
                frame_id=f"real-preemption:{frame.frame_id}",
                player_x=player_x,
                target_x=target_x,
                urgent_requested=urgent,
                menu_open=menu_open,
            ),
            "detail": f"real_preemption_scene:{frame.frame_id}",
            "diagnostics": {
                "provider_business_orchestration": False,
                "real_capture": True,
                "backend_id": frame.backend_id,
                "window_generation": frame.window_generation,
            },
        }


def wait_for_v4229_toy_ready(provider: RealPreemptionToyProvider, *, timeout_s: float = 8.0) -> tuple[WindowInfo, dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            info = provider.resolve_window()
            scene = provider.provider()["scene_state"]
            if (
                scene.get("navigation", {}).get("target_visible") is True
                and scene.get("policy", {}).get("urgent_requested") is False
                and scene.get("ui", {}).get("menu_open") is False
            ):
                return info, {"ready": True, "real_capture": True, "urgent_requested": False, "menu_open": False}
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise RuntimeError(f"V4.229 self-owned Toy readiness timeout: {last_error}")


def run_v4229_toy_host(*, title: str = V4229_TOY_TITLE) -> int:
    import tkinter as tk

    width, height = 840, 390
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{width}x{height}+90+90")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=width, height=height, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    player_x = 72.0
    player_y = 205.0
    target_x = 760.0
    held: set[str] = set()
    speed_per_tick = 6.0
    urgent_requested = False
    menu_open = False
    esc_held = False

    canvas.create_text(width // 2, 24, text="Automation Studio V4.229 — Self-owned Cross-kind Preemption Toy", fill="#ffffff", font=("Segoe UI", 14, "bold"))
    canvas.create_text(width // 2, 52, text="MoveTo holds A/D. The first movement observation raises an urgent visual signal; Esc opens the verified menu.", fill="#b8c8d8", font=("Segoe UI", 9))
    canvas.create_line(30, 250, width - 30, 250, fill="#5b6770", width=2)
    target = canvas.create_rectangle(target_x - 18, 160, target_x + 18, 248, fill="#ffd200", outline="")
    player = canvas.create_rectangle(player_x - 15, player_y - 15, player_x + 15, player_y + 15, fill="#00dcff", outline="")
    urgent_panel = canvas.create_rectangle(34, 78, 194, 132, fill="#101820", outline="#5b6770", width=2)
    urgent_label = canvas.create_text(114, 105, text="URGENT=false", fill="#c8d4df", font=("Consolas", 10, "bold"))
    menu_panel = canvas.create_rectangle(230, 82, 810, 145, fill="#101820", outline="#5b6770", width=2)
    menu_label = canvas.create_text(520, 113, text="MENU CLOSED", fill="#c8d4df", font=("Segoe UI", 16, "bold"))
    status = canvas.create_text(width // 2, 340, text="", fill="#ffffff", font=("Consolas", 10))

    def normalize(keysym: str) -> str:
        value = str(keysym or "").lower()
        return {"left": "a", "right": "d"}.get(value, value)

    def redraw() -> None:
        canvas.itemconfigure(urgent_panel, fill="#ff4040" if urgent_requested and not menu_open else "#101820")
        canvas.itemconfigure(urgent_label, text=f"URGENT={'true' if urgent_requested and not menu_open else 'false'}", fill="#ffffff")
        canvas.itemconfigure(menu_panel, fill="#ff44cc" if menu_open else "#101820")
        canvas.itemconfigure(menu_label, text="MENU OPEN" if menu_open else "MENU CLOSED", fill="#201020" if menu_open else "#c8d4df")
        canvas.itemconfigure(status, text=f"player_x={player_x:.1f} target_x={target_x:.1f} held={','.join(sorted(held)) or '-'} menu_open={'true' if menu_open else 'false'}")

    def on_key_down(event: Any) -> None:
        nonlocal urgent_requested, menu_open, esc_held
        key = normalize(event.keysym)
        if key in {"a", "d"} and not menu_open:
            held.add(key)
            urgent_requested = True
        if key == "escape" and not esc_held:
            esc_held = True
            menu_open = True
            held.clear()
        redraw()

    def on_key_up(event: Any) -> None:
        nonlocal esc_held
        key = normalize(event.keysym)
        held.discard(key)
        if key == "escape":
            esc_held = False
        redraw()

    def tick() -> None:
        nonlocal player_x
        if not menu_open:
            if "a" in held and "d" not in held:
                player_x -= speed_per_tick
            elif "d" in held and "a" not in held:
                player_x += speed_per_tick
        player_x = max(38.0, min(width - 38.0, player_x))
        canvas.coords(player, player_x - 15, player_y - 15, player_x + 15, player_y + 15)
        canvas.coords(target, target_x - 18, 160, target_x + 18, 248)
        redraw()
        root.after(16, tick)

    root.bind_all("<KeyPress>", on_key_down)
    root.bind_all("<KeyRelease>", on_key_up)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.after(100, lambda: root.focus_force())
    root.after(16, tick)
    root.mainloop()
    return 0


def run_v4229_real_toy_preemption(
    *,
    project_path: str | Path = V4229_DEFAULT_PROJECT,
    real_input: bool,
    rounds: int,
    output_dir: str | Path,
) -> dict[str, Any]:
    focused = run_v4229_focused_matrix(project_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not sys.platform.startswith("win"):
        payload = dict(focused)
        payload.update({
            "ok": False,
            "real_smoke_attempted": False,
            "real_input": False,
            "terminal_reason": "windows_required_for_v4229_real_toy_preemption",
        })
        write_v4229_report(payload, out)
        return payload

    real_rounds: list[dict[str, Any]] = []
    for index in range(max(2, int(rounds))):
        title = f"{V4229_TOY_TITLE} — Round {index + 1}"
        host: subprocess.Popen[Any] | None = None
        driver: SemanticInputDriver | None = None
        try:
            host = subprocess.Popen([sys.executable, "main.py", "v4229-preemption-toy-host", "--title", title])
            provider = RealPreemptionToyProvider(title=title)
            info, readiness = wait_for_v4229_toy_ready(provider)
            driver = SemanticInputDriver(
                profile=default_wasd_game_control_profile(),
                owner=f"v4229_shared_real_owner_{index + 1}",
                real_input=bool(real_input),
                hwnd=info.hwnd,
                window_title=title,
                sleep_fn=time.sleep,
            )
            controller = RunnerManagedMoveToExecutor(scene_source=provider, input_sink=driver)
            atomic = SemanticActionExecutor(
                profile=default_wasd_game_control_profile(),
                input_sink=driver,
                scene_state_provider=provider.provider,
                sleep_fn=time.sleep,
            )
            events: list[dict[str, Any]] = []
            product = run_saved_blueprint_product(
                project_path,
                services=RuntimeServiceBundle(
                    controller_task_executor=controller,
                    controller_task_real_input=bool(real_input),
                    goal_dispatch_executor=atomic,
                    goal_dispatch_executor_real_input=bool(real_input),
                    scene_state_provider=provider.provider,
                ),
                execution_settings={"real_input": bool(real_input), "dry_run": not bool(real_input)},
                max_steps=260,
                run_timeout_ms=15000,
                runtime_event_callback=events.append,
            )
            result = product.result
            cancellation = _cancellation_receipt(events)
            receipt = _atomic_receipt(events)
            order = _input_order(driver)
            request_i = _first_index(events, lambda item: item.get("event") == "inflight_task_cancellation_requested")
            release_i = _first_index(events, lambda item: item.get("event") == "inflight_task_input_ownership_released")
            barrier_i = _first_index(events, lambda item: item.get("event") == "replacement_dispatch_barrier_opened")
            atomic_start_i = _first_index(
                events,
                lambda item: item.get("event") == "active_goal_dispatch_started"
                and (item.get("dispatch_envelope") or {}).get("task_type") == "action",
            )
            final_scene = provider.provider()["scene_state"]
            checks = {
                "runner_ok": bool(result.ok),
                "real_capture": provider.last_frame is not None,
                "real_input_performed": receipt.get("real_input") is True if real_input else True,
                "controller_started": any(item.get("event") == "inflight_task_started" for item in events),
                "cancellation_accepted": cancellation.get("status") == "CANCELLED",
                "input_release_acknowledged": cancellation.get("input_clean") is True,
                "replacement_barrier_open": cancellation.get("barrier_open") is True,
                "atomic_receipt_succeeded": receipt.get("status") == "SUCCEEDED",
                "atomic_is_not_controller": receipt.get("controller_started") is False,
                "menu_verified_open": final_scene.get("ui", {}).get("menu_open") is True,
                "event_order": 0 <= request_i < release_i < barrier_i < atomic_start_i,
                "physical_input_order": order["ok"],
                "all_inputs_released": bool(driver.input_clean),
                "no_active_task": result.inflight_task.get("active_task_count") == 0,
                "inflight_shutdown_clean": (result.inflight_task.get("shutdown") or {}).get("ok") is True,
                "global_cancel_unchanged": result.run_control.get("cancel_requested") is False,
            }
            real_rounds.append({
                "round": index + 1,
                "ok": all(checks.values()),
                "checks": checks,
                "failed_predicates": [name for name, value in checks.items() if not value],
                "readiness": readiness,
                "window": {"hwnd": info.hwnd, "title": info.title, "client_rect": info.client_rect.to_tuple() if info.client_rect else None},
                "cancellation_receipt": cancellation,
                "atomic_receipt": receipt,
                "event_order": {"cancel_request": request_i, "input_release": release_i, "barrier_open": barrier_i, "atomic_start": atomic_start_i},
                "input_order": order,
                "runtime_event_names": _event_names(events),
                "visited": list(result.visited),
                "inflight_task": dict(result.inflight_task),
                "all_inputs_released": bool(driver.input_clean),
            })
        except Exception as exc:
            if driver is not None:
                try:
                    driver.release_all("v4229_real_round_failure")
                except Exception:
                    pass
            real_rounds.append({
                "round": index + 1,
                "ok": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
                "all_inputs_released": bool(driver.input_clean) if driver else True,
            })
        finally:
            if driver is not None:
                try:
                    driver.release_all("v4229_real_round_finally")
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

    passed = sum(item.get("ok") is True for item in real_rounds)
    payload = dict(focused)
    payload.update({
        "ok": bool(focused.get("ok") and passed == len(real_rounds)),
        "real_smoke_attempted": True,
        "real_round_count": len(real_rounds),
        "real_rounds_passed": passed,
        "real_rounds": real_rounds,
        "real_input": bool(
            real_input
            and all((item.get("atomic_receipt") or {}).get("real_input") is True for item in real_rounds)
        ),
        "terminal_reason": (
            "v4229_real_toy_cross_kind_preemption_real_smoke_passed"
            if focused.get("ok") and passed == len(real_rounds)
            else "v4229_real_toy_cross_kind_preemption_real_smoke_failed"
        ),
        "next_allowed_step": (
            "continue same safety domain with generic cancellation timeout/refusal/stuck fail-closed section closure; no review-of-review"
        ),
    })
    write_v4229_report(payload, out)
    return payload


def validate_v4229_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    checks = {
        "schema": payload.get("schema") == V4229_SCHEMA,
        "contract": payload.get("contract") == V4229_CONTRACT,
        "ok": payload.get("ok") is True,
        "scenarios": payload.get("passed_scenario_count") == payload.get("scenario_count"),
        "sealed_precedent": payload.get("v4228_user_full_regression_sealed") is True,
        "saved_blueprint": payload.get("saved_blueprint_v2") is True,
        "compiler": payload.get("standard_compiler") is True,
        "runner": payload.get("unique_runner") is True,
        "binding_dispatch": payload.get("dispatch_selected_from_executor_binding_kind") is True,
        "arbitrary_intent": payload.get("arbitrary_atomic_intent_name") is True,
        "release_order": payload.get("input_release_before_atomic_dispatch") is True,
        "barrier": payload.get("replacement_dispatch_barrier") is True,
        "no_session": payload.get("runtime_session_created") is False,
        "no_qt": payload.get("qt_required") is False,
    }
    if require_real_input:
        checks.update({
            "real_attempted": payload.get("real_smoke_attempted") is True,
            "real_input": payload.get("real_input") is True,
            "rounds": int(payload.get("real_round_count", 0) or 0) >= 2
            and payload.get("real_rounds_passed") == payload.get("real_round_count"),
        })
    errors = [name for name, value in checks.items() if not value]
    return not errors, errors


def render_v4229_report(payload: dict[str, Any]) -> str:
    return "\n".join([
        "Automation Studio V4.229 Real Toy MoveTo → Atomic SemanticAction Preemption",
        "=============================================================================",
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Focused budget: {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Binding-kind dispatch / arbitrary atomic intent: {payload.get('dispatch_selected_from_executor_binding_kind')} / {payload.get('arbitrary_atomic_intent_name')}",
        f"Cancellation / release-before-atomic / barrier: {payload.get('cooperative_inflight_cancellation')} / {payload.get('input_release_before_atomic_dispatch')} / {payload.get('replacement_dispatch_barrier')}",
        f"Real smoke attempted: {payload.get('real_smoke_attempted')}",
        f"Real rounds: {payload.get('real_rounds_passed', 0)}/{payload.get('real_round_count', 0)}",
        f"Real input: {payload.get('real_input')}",
        f"RuntimeSession / Qt: {payload.get('runtime_session_created')} / {payload.get('qt_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
        "",
    ])


def write_v4229_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4229_REPORT_JSON).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / V4229_REPORT_TXT).write_text(render_v4229_report(payload), encoding="utf-8")


__all__ = [
    "V4229_SCHEMA",
    "V4229_CONTRACT",
    "V4229_DEFAULT_PROJECT",
    "run_v4229_focused_matrix",
    "run_v4229_real_toy_preemption",
    "run_v4229_toy_host",
    "validate_v4229_report",
    "render_v4229_report",
    "write_v4229_report",
]
