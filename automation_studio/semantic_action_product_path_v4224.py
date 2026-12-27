from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from automation_studio.active_goal_lifecycle import GOAL_STATE_RESOLVED
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.scene_condition_evaluator import SCENE_STATE_SCHEMA
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.services.window_service import WindowInfo, WindowService

V4224_SCHEMA = "v4224_semantic_action_product_path_section_closure_report_v0_1"
V4224_CONTRACT = "saved_blueprint_atomic_semantic_action_to_unique_runner_input_verification_feedback_v0_1"
V4224_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_openmenu_active_goal_is_bound_to_a_generic_atomic_semantic_action_executor_"
    "that_is_authorized_before_real_input_and_resolves_only_after_fresh_scene_state_verification"
)
V4224_SAFETY_DOMAIN = "blueprint_compiled_atomic_semantic_action_executor"
V4224_DEFAULT_PROJECT = "examples/reactive_openmenu_bounded_product_path.blueprint_v2.json"
V4224_REPORT_JSON = "v4224_semantic_action_product_path_report.json"
V4224_REPORT_TXT = "v4224_semantic_action_product_path_report.txt"
V4224_TOY_TITLE = "Automation Studio Self-owned Semantic Action Toy"
MENU_RGB = (255, 68, 204)


def _scene(*, frame_id: str, menu_open: bool = False, hp_ratio: float = 1.0, potion_available: bool = False,
           potion_count: int = 0, use_potion: bool = False, fresh: bool = True) -> dict[str, Any]:
    return {
        "schema_version": SCENE_STATE_SCHEMA,
        "frame_id": frame_id,
        "observed_at_ms": int(time.monotonic() * 1000),
        "expires_at_ms": int(time.monotonic() * 1000) + 1500,
        "fresh": bool(fresh),
        "evidence_ids": [f"evidence:{frame_id}"],
        "player": {
            "hp_ratio": float(hp_ratio),
            "position": {"x": 0.0, "y": 0.0},
            "evidence_ids": [f"evidence:player:{frame_id}"],
        },
        "navigation": {
            "move_requested": False,
            "target_visible": False,
            "target_id": "",
            "target_position": None,
            "stop_radius": 18.0,
            "evidence_ids": [],
        },
        "inventory": {
            "potion_available": bool(potion_available),
            "potion_cooldown_ready": True,
            "potion_count": int(potion_count),
            "evidence_ids": [f"evidence:inventory:{frame_id}"],
        },
        "ui": {
            "open_menu_requested": not bool(menu_open),
            "menu_open": bool(menu_open),
            "menu_id": "main_menu",
            "evidence_ids": [f"evidence:ui:{frame_id}"],
        },
        "requests": {"use_potion": bool(use_potion)},
    }


class SimulatedSemanticActionWorld:
    def __init__(self, *, mode: str, mutate: bool = True, fresh: bool = True) -> None:
        self.mode = mode
        self.mutate = bool(mutate)
        self.fresh = bool(fresh)
        self.menu_open = False
        self.hp_ratio = 0.20 if mode == "use_potion" else 1.0
        self.potion_count = 2 if mode == "use_potion" else 0
        self.calls = 0

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {
            "ok": True,
            "scene_state": _scene(
                frame_id=f"sim:{self.mode}:{self.calls}",
                menu_open=self.menu_open,
                hp_ratio=self.hp_ratio,
                potion_available=self.potion_count > 0,
                potion_count=self.potion_count,
                use_potion=self.mode == "use_potion" and self.hp_ratio <= 0.30,
                fresh=self.fresh,
            ),
            "detail": f"simulated_semantic_scene:{self.calls}",
            "diagnostics": {"provider_business_orchestration": False},
        }

    def on_pulse(self, action: SemanticControlAction, _duration_ms: int) -> None:
        if not self.mutate:
            return
        if action == SemanticControlAction.OPEN_MENU:
            self.menu_open = True
        elif action == SemanticControlAction.USE_POTION and self.potion_count > 0:
            self.potion_count -= 1
            self.hp_ratio = min(1.0, self.hp_ratio + 0.55)


def _make_executor(world: SimulatedSemanticActionWorld, *, real_input: bool = False, owner: str = "v4224") -> tuple[SemanticActionExecutor, SemanticInputDriver]:
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner=owner,
        real_input=bool(real_input),
        sleep_fn=lambda _seconds: None,
        after_pulse=world.on_pulse,
    )
    executor = SemanticActionExecutor(
        profile=default_wasd_game_control_profile(),
        input_sink=driver,
        scene_state_provider=world.provider,
        sleep_fn=lambda _seconds: None,
    )
    return executor, driver


def _events_named(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [dict(item) for item in events if item.get("event") == name]


def _successful_receipt(events: list[dict[str, Any]]) -> dict[str, Any]:
    for item in _events_named(events, "active_goal_dispatch_resolved"):
        receipt = dict(item.get("dispatch_receipt", {}) or {})
        if receipt.get("status") == "SUCCEEDED":
            return receipt
    return {}


def _closed_goal_state(result: Any) -> str:
    close = dict(result.data_outputs.get("goal_close", {}) or {})
    closed = dict(close.get("closed_goal", {}) or {})
    return str(closed.get("state", "") or "")


def _project_for_intent(project_path: str | Path, *, intent_kind: str) -> Path:
    project = load_blueprint_v2(project_path)
    binding = next(node for node in project.nodes if node.id == "binding_source")
    values = list(binding.params.get("value", []) or [])
    item = dict(values[0])
    item["intent_kind"] = intent_kind
    item["binding_id"] = f"binding:{intent_kind}:v4224"
    defaults = dict(item.get("payload_defaults", {}) or {})
    defaults["semantic_action"] = intent_kind
    if intent_kind == "use_potion":
        defaults["verification"] = {
            "path": "player.hp_ratio",
            "operator": "gt_before",
            "expected": None,
            "required_fresh": True,
        }
    item["payload_defaults"] = defaults
    binding.params["value"] = [item]
    temp = tempfile.NamedTemporaryFile(prefix=f"v4224_{intent_kind}_", suffix=".blueprint_v2.json", delete=False)
    temp.close()
    path = Path(temp.name)
    save_blueprint_v2(project, path)
    return path


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled = compile_saved_blueprint_product(project_path)
    dispatch = compiled.plan.node_map()["dispatch"]
    binding = next(node for node in project.nodes if node.id == "binding_source").params["value"][0]
    back_edges = [edge for edge in project.edges if edge.kind == "exec" and edge.dst_node == "cycle_gate"]
    return {
        "name": "saved_blueprint_compiles_atomic_semantic_action_path",
        "ok": bool(
            validation.ok
            and compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False
            and dispatch.params.get("dispatch_via_controller_task") is False
            and binding.get("executor_kind") == "atomic_executor"
            and binding.get("task_type") == "action"
            and len(back_edges) >= 2
        ),
        "validation_errors": list(validation.errors),
        "runtime_plan_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt"),
        "node_count": len(compiled.plan.nodes),
        "edge_count": len(compiled.plan.edges),
    }


def _run_simulated(project_path: str | Path, *, mode: str, mutate: bool = True, fresh: bool = True) -> tuple[Any, list[dict[str, Any]], SemanticActionExecutor, SemanticInputDriver, SimulatedSemanticActionWorld]:
    world = SimulatedSemanticActionWorld(mode=mode, mutate=mutate, fresh=fresh)
    executor, driver = _make_executor(world, owner=f"v4224_{mode}")
    path = Path(project_path) if mode == "open_menu" else _project_for_intent(project_path, intent_kind=mode)
    events: list[dict[str, Any]] = []
    try:
        product = run_saved_blueprint_product(
            path,
            services=RuntimeServiceBundle(
                goal_dispatch_executor=executor,
                goal_dispatch_executor_real_input=False,
                scene_state_provider=world.provider,
            ),
            max_steps=60,
            runtime_event_callback=events.append,
        )
        return product.result, events, executor, driver, world
    finally:
        if mode != "open_menu":
            try:
                path.unlink()
            except OSError:
                pass


def _open_menu_success_case(project_path: str | Path) -> dict[str, Any]:
    result, events, executor, driver, world = _run_simulated(project_path, mode="open_menu")
    receipt = _successful_receipt(events)
    return {
        "name": "open_menu_atomic_action_verified_then_no_duplicate",
        "ok": bool(
            result.ok
            and receipt.get("status") == "SUCCEEDED"
            and receipt.get("controller_started") is False
            and _closed_goal_state(result) == GOAL_STATE_RESOLVED
            and executor.invocation_count == 1
            and world.menu_open
            and driver.input_clean
            and result.visited[-1:] == ["cycle_complete_log"]
            and result.visited.count("no_goal_log") >= 1
        ),
        "executor_calls": executor.invocation_count,
        "menu_open": world.menu_open,
        "receipt": receipt,
        "visited": list(result.visited),
    }


def _use_potion_success_case(project_path: str | Path) -> dict[str, Any]:
    result, events, executor, driver, world = _run_simulated(project_path, mode="use_potion")
    receipt = _successful_receipt(events)
    return {
        "name": "use_potion_reuses_same_atomic_executor_and_verifies_hp_change",
        "ok": bool(
            result.ok
            and receipt.get("status") == "SUCCEEDED"
            and executor.invocation_count == 1
            and world.hp_ratio > 0.30
            and world.potion_count == 1
            and driver.input_clean
        ),
        "executor_calls": executor.invocation_count,
        "hp_ratio": world.hp_ratio,
        "potion_count": world.potion_count,
        "receipt": receipt,
    }


def _verification_failure_case(project_path: str | Path) -> dict[str, Any]:
    result, events, executor, driver, _world = _run_simulated(project_path, mode="open_menu", mutate=False)
    receipts = [dict(item.get("dispatch_receipt", {}) or {}) for item in _events_named(events, "active_goal_dispatch_resolved")]
    failed = next((item for item in receipts if item.get("status") in {"FAILED", "TIMEOUT"}), {})
    return {
        "name": "post_observation_failure_fails_goal_without_dirty_input",
        "ok": bool(
            result.ok
            and failed.get("status") == "TIMEOUT"
            and executor.invocation_count == 1
            and driver.input_clean
            and "goal_failed_log" in result.visited
        ),
        "receipt": failed,
        "visited": list(result.visited),
    }


def _missing_executor_case(project_path: str | Path) -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    result = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(scene_state_provider=world.provider),
        max_steps=24,
    ).result
    dispatch = dict(result.data_outputs.get("dispatch", {}) or {})
    detail = str((dispatch.get("dispatch_result") or {}).get("detail", "") or "")
    return {
        "name": "missing_atomic_executor_fails_closed_inside_runner",
        "ok": bool(result.ok and "dispatch_failure_log" in result.visited and "GOAL_DISPATCH_EXECUTOR_REQUIRED" in detail),
        "detail": detail,
    }


def _pre_dispatch_authorization_case(project_path: str | Path) -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    calls = {"count": 0}

    def executor(**_kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        raise AssertionError("unauthorized executor must not run")

    product = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            goal_dispatch_executor=executor,
            goal_dispatch_executor_real_input=True,
            scene_state_provider=world.provider,
        ),
        max_steps=24,
    )
    dispatch = dict(product.result.data_outputs.get("dispatch", {}) or {})
    detail = str((dispatch.get("dispatch_result") or {}).get("detail", "") or "")
    return {
        "name": "real_input_atomic_executor_is_rejected_before_invocation",
        "ok": bool(calls["count"] == 0 and "REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH" in detail),
        "calls": calls["count"],
        "detail": detail,
    }


def _execution_settings_authorization_case(project_path: str | Path) -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    executor, driver = _make_executor(world, real_input=False, owner="v4224_authorized_shape")
    product = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            goal_dispatch_executor=executor,
            goal_dispatch_executor_real_input=False,
            scene_state_provider=world.provider,
        ),
        execution_settings={"real_input": True, "dry_run": False},
        max_steps=60,
    )
    return {
        "name": "runtime_execution_settings_are_applied_to_plan_copy",
        "ok": bool(
            product.result.ok
            and product.compiled.plan.settings.get("real_input") is True
            and compile_saved_blueprint_product(project_path).plan.settings.get("real_input") is False
            and executor.invocation_count == 1
            and driver.input_clean
        ),
    }


def _binding_and_node_authorization_cases(project_path: str | Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for name, mutate in (
        ("binding_dry_run_only_blocks_real_input", lambda project: project.nodes[[n.id for n in project.nodes].index("binding_source")].params["value"][0].__setitem__("dry_run_only", True)),
        ("dispatch_node_blocks_real_input", lambda project: project.nodes[[n.id for n in project.nodes].index("dispatch")].params.__setitem__("allow_real_input", False)),
    ):
        project = load_blueprint_v2(project_path)
        mutate(project)
        with tempfile.TemporaryDirectory(prefix="v4224_auth_") as temp_dir:
            path = Path(temp_dir) / "project.blueprint_v2.json"
            save_blueprint_v2(project, path)
            world = SimulatedSemanticActionWorld(mode="open_menu")
            calls = {"count": 0}

            def executor(**_kwargs: Any) -> dict[str, Any]:
                calls["count"] += 1
                return {}

            run = run_saved_blueprint_product(
                path,
                services=RuntimeServiceBundle(
                    goal_dispatch_executor=executor,
                    goal_dispatch_executor_real_input=True,
                    scene_state_provider=world.provider,
                ),
                execution_settings={"real_input": True, "dry_run": False},
                max_steps=24,
            )
            dispatch = dict(run.result.data_outputs.get("dispatch", {}) or {})
            detail = str((dispatch.get("dispatch_result") or {}).get("detail", "") or "")
        results.append({"name": name, "ok": bool(calls["count"] == 0 and "REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH" in detail)})
    return results


def _mismatch_case(project_path: str | Path) -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")

    def executor(*, envelope: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        return {
            "receipt_id": "receipt:mismatch",
            "dispatch_id": envelope["dispatch_id"],
            "goal_id": "wrong-goal",
            "intent_id": envelope["intent_id"],
            "binding_id": envelope["binding_id"],
            "executor_ref": envelope["executor_ref"],
            "status": "SUCCEEDED",
            "real_input": False,
            "controller_started": False,
            "payload": {"input_clean": True},
        }

    result = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(goal_dispatch_executor=executor, scene_state_provider=world.provider),
        max_steps=24,
    ).result
    dispatch = dict(result.data_outputs.get("dispatch", {}) or {})
    detail = str((dispatch.get("dispatch_result") or {}).get("detail", "") or "")
    return {"name": "mismatched_atomic_receipt_fails_closed", "ok": bool("does not match envelope" in detail)}


def _architecture_case() -> dict[str, Any]:
    import automation_studio.blueprint_runtime_product as product_module
    import automation_studio.runtime_plan.runner as runner_module

    focused_source = inspect.getsource(inspect.getmodule(_architecture_case))
    tree = ast.parse(focused_source)
    forbidden = {"RuntimeNode", "RuntimeEdge", "RuntimePlan"}
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if name in forbidden:
                hits.append(name)
    runner_source = inspect.getsource(runner_module)
    product_source = inspect.getsource(product_module)
    return {
        "name": "product_runtime_does_not_import_v4224_or_handbuild_runtime_plan",
        "ok": bool(
            not hits
            and "semantic_action_product_path_v4224" not in runner_source
            and "semantic_action_product_path_v4224" not in product_source
            and "goal_dispatch_executor_real_input" in runner_source
            and "goal_dispatch_executor_real_input" in product_source
        ),
        "forbidden_calls": hits,
    }


def run_v4224_focused_matrix(project_path: str | Path = V4224_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _open_menu_success_case(project_path),
        _use_potion_success_case(project_path),
        _verification_failure_case(project_path),
        _missing_executor_case(project_path),
        _pre_dispatch_authorization_case(project_path),
        _execution_settings_authorization_case(project_path),
        *_binding_and_node_authorization_cases(project_path),
        _mismatch_case(project_path),
        _architecture_case(),
    ]
    passed = sum(1 for item in scenarios if item.get("ok") is True)
    ok = passed == len(scenarios)
    return {
        "schema": V4224_SCHEMA,
        "contract": V4224_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4224_PRIMARY_STATE_DELTA,
        "safety_domain": V4224_SAFETY_DOMAIN,
        "focused_version_budget_used": "3/3",
        "section_closure": True,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_validator": True,
        "standard_compiler": True,
        "unique_runner": True,
        "generic_semantic_action_executor": True,
        "atomic_executor_binding": True,
        "game_control_profile_mapping": True,
        "pre_dispatch_real_input_authorization": True,
        "post_observation_verification": True,
        "use_potion_same_executor": True,
        "single_dispatch_second_cycle_no_duplicate": True,
        "runtime_plan_handbuilt": False,
        "version_specific_builder_required": False,
        "real_smoke_attempted": False,
        "real_input": False,
        "atomic_executor_invoked": False,
        "controller_started": False,
        "runtime_session_created": False,
        "qt_required": False,
        "terminal_reason": "v4224_semantic_action_product_path_focused_matrix_passed" if ok else "v4224_semantic_action_product_path_focused_matrix_failed",
        "next_allowed_step": "run self-owned Toy real OpenMenu closure and full local regression",
    }


def _color_count(rgb: bytes, width: int, height: int, target: tuple[int, int, int], tolerance: int = 10) -> int:
    count = 0
    tr, tg, tb = target
    for index in range(0, len(rgb), 3):
        r, g, b = rgb[index:index + 3]
        if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
            count += 1
    return count


class RealSemanticActionToyProvider:
    def __init__(self, *, title: str, window_service: WindowService | None = None) -> None:
        self.title = title
        self.window_service = window_service or WindowService()
        self.calls = 0
        self.last_capture_ok = False

    def resolve_window(self) -> WindowInfo:
        matches = [item for item in self.window_service.list_windows(include_noise=True) if item.title == self.title]
        if not matches:
            raise RuntimeError(f"self-owned semantic action Toy not found: {self.title}")
        return matches[0]

    def _capture(self, info: WindowInfo) -> tuple[bytes, int, int]:
        rect = info.client_rect
        if rect is None or rect.width <= 0 or rect.height <= 0:
            raise RuntimeError("semantic action Toy client rect unavailable")
        try:
            import mss  # type: ignore
            with mss.mss() as sct:
                shot = sct.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
                return bytes(shot.rgb), int(shot.width), int(shot.height)
        except Exception:
            from PIL import ImageGrab  # type: ignore
            image = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom)).convert("RGB")
            return image.tobytes(), int(image.width), int(image.height)

    def __call__(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        info = self.resolve_window()
        rgb, width, height = self._capture(info)
        menu_open = _color_count(rgb, width, height, MENU_RGB, tolerance=12) >= 400
        self.last_capture_ok = True
        return {
            "ok": True,
            "scene_state": _scene(frame_id=f"real-menu:{self.calls}", menu_open=menu_open),
            "detail": f"real_semantic_action_toy_scene:{self.calls}",
            "diagnostics": {"provider_business_orchestration": False, "real_capture": True},
        }


def wait_for_v4224_toy_ready(provider: RealSemanticActionToyProvider, *, timeout_s: float = 8.0) -> tuple[WindowInfo, dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            info = provider.resolve_window()
            scene = provider()["scene_state"]
            if scene.get("ui", {}).get("menu_open") is False:
                return info, {"ready": True, "menu_open": False, "real_capture": True}
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise RuntimeError(f"semantic action Toy readiness timeout: {last_error}")


def run_v4224_toy_host(*, title: str = V4224_TOY_TITLE) -> int:
    import tkinter as tk

    width, height = 720, 360
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{width}x{height}+110+110")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=width, height=height, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    menu_open = False
    esc_held = False

    canvas.create_text(width // 2, 28, text="Automation Studio — Self-owned Semantic Action Toy", fill="#ffffff", font=("Segoe UI", 15, "bold"))
    canvas.create_text(width // 2, 58, text="Press Esc to open the menu. The magenta panel is the post-observation evidence.", fill="#b8c8d8", font=("Segoe UI", 10))
    status = canvas.create_text(width // 2, 322, text="menu_open=false", fill="#ffffff", font=("Consolas", 11))
    panel = canvas.create_rectangle(145, 95, 575, 285, fill="#101820", outline="#5b6770", width=2)
    label = canvas.create_text(width // 2, 185, text="MENU CLOSED", fill="#c8d4df", font=("Segoe UI", 20, "bold"))

    def redraw() -> None:
        canvas.itemconfigure(panel, fill="#ff44cc" if menu_open else "#101820")
        canvas.itemconfigure(label, text="MENU OPEN" if menu_open else "MENU CLOSED", fill="#201020" if menu_open else "#c8d4df")
        canvas.itemconfigure(status, text=f"menu_open={'true' if menu_open else 'false'}")

    def on_down(event: Any) -> None:
        nonlocal menu_open, esc_held
        key = str(event.keysym or "").lower()
        if key == "escape" and not esc_held:
            esc_held = True
            menu_open = True
            redraw()

    def on_up(event: Any) -> None:
        nonlocal esc_held
        if str(event.keysym or "").lower() == "escape":
            esc_held = False

    root.bind_all("<KeyPress>", on_down)
    root.bind_all("<KeyRelease>", on_up)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.after(100, lambda: root.focus_force())
    redraw()
    root.mainloop()
    return 0


def run_v4224_real_toy_product_path(*, project_path: str | Path = V4224_DEFAULT_PROJECT, real_input: bool, rounds: int, output_dir: str | Path) -> dict[str, Any]:
    focused = run_v4224_focused_matrix(project_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not sys.platform.startswith("win"):
        payload = dict(focused)
        payload.update({"ok": False, "real_smoke_attempted": False, "real_input": False, "terminal_reason": "windows_required_for_real_semantic_action_toy"})
        write_v4224_report(payload, out)
        return payload

    real_rounds: list[dict[str, Any]] = []
    for index in range(max(2, int(rounds))):
        title = f"{V4224_TOY_TITLE} — Round {index + 1}"
        host: subprocess.Popen[Any] | None = None
        driver: SemanticInputDriver | None = None
        try:
            host = subprocess.Popen([sys.executable, "main.py", "v4224-semantic-action-toy-host", "--title", title])
            provider = RealSemanticActionToyProvider(title=title)
            info, readiness = wait_for_v4224_toy_ready(provider)
            driver = SemanticInputDriver(
                profile=default_wasd_game_control_profile(),
                owner=f"v4224_real_round_{index + 1}",
                real_input=bool(real_input),
                hwnd=info.hwnd,
                window_title=title,
            )
            executor = SemanticActionExecutor(
                profile=default_wasd_game_control_profile(),
                input_sink=driver,
                scene_state_provider=provider,
            )
            events: list[dict[str, Any]] = []
            product = run_saved_blueprint_product(
                project_path,
                services=RuntimeServiceBundle(
                    goal_dispatch_executor=executor,
                    goal_dispatch_executor_real_input=bool(real_input),
                    scene_state_provider=provider,
                ),
                execution_settings={"real_input": bool(real_input), "dry_run": not bool(real_input)},
                max_steps=70,
                runtime_event_callback=events.append,
            )
            result = product.result
            receipt = _successful_receipt(events)
            checks = {
                "runner_ok": bool(result.ok),
                "cycle_complete": result.visited[-1:] == ["cycle_complete_log"],
                "single_atomic_executor_invocation": executor.invocation_count == 1,
                "receipt_succeeded": receipt.get("status") == "SUCCEEDED",
                "real_input": receipt.get("real_input") is True if real_input else True,
                "controller_not_started": receipt.get("controller_started") is False,
                "goal_resolved": _closed_goal_state(result) == GOAL_STATE_RESOLVED,
                "menu_observed_open": bool((receipt.get("payload") or {}).get("semantic_action_result", {}).get("after_value") is True),
                "second_cycle_no_duplicate": result.visited.count("no_goal_log") >= 1,
                "input_clean": bool(driver.input_clean),
                "real_capture": provider.last_capture_ok,
            }
            real_rounds.append({
                "round": index + 1,
                "ok": all(checks.values()),
                "checks": checks,
                "failed_predicates": [name for name, value in checks.items() if not value],
                "readiness": readiness,
                "receipt": receipt,
                "visited": list(result.visited),
                "runtime_event_names": [str(item.get("event", "") or "") for item in events],
                "provider_calls": provider.calls,
                "executor_calls": executor.invocation_count,
                "all_inputs_released": bool(driver.input_clean),
            })
        except Exception as exc:
            if driver is not None:
                try:
                    driver.release_all("v4224_real_round_failure")
                except Exception:
                    pass
            real_rounds.append({"round": index + 1, "ok": False, "error_type": type(exc).__name__, "error": str(exc), "all_inputs_released": bool(driver.input_clean) if driver else True})
        finally:
            if driver is not None:
                try:
                    driver.release_all("v4224_real_round_finally")
                except Exception:
                    pass
            if host is not None:
                try:
                    host.terminate(); host.wait(timeout=3)
                except Exception:
                    try:
                        host.kill()
                    except Exception:
                        pass

    passed = sum(1 for item in real_rounds if item.get("ok") is True)
    payload = dict(focused)
    payload.update({
        "ok": bool(focused.get("ok") and passed == len(real_rounds)),
        "real_smoke_attempted": True,
        "real_round_count": len(real_rounds),
        "real_rounds_passed": passed,
        "real_rounds": real_rounds,
        "real_input": bool(real_input and all((item.get("receipt") or {}).get("real_input") is True for item in real_rounds)),
        "atomic_executor_invoked": all(int(item.get("executor_calls", 0) or 0) == 1 for item in real_rounds),
        "controller_started": False,
        "terminal_reason": "v4224_semantic_action_product_path_real_smoke_passed" if focused.get("ok") and passed == len(real_rounds) else "v4224_semantic_action_product_path_real_smoke_failed",
        "next_allowed_step": "V4.225 UsePotion priority preemption / resume safety domain after user full local regression PASS",
    })
    write_v4224_report(payload, out)
    return payload


def validate_v4224_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    checks = {
        "schema": payload.get("schema") == V4224_SCHEMA,
        "contract": payload.get("contract") == V4224_CONTRACT,
        "ok": payload.get("ok") is True,
        "budget": payload.get("focused_version_budget_used") == "3/3",
        "closure": payload.get("section_closure") is True,
        "scenarios": payload.get("passed_scenario_count") == payload.get("scenario_count"),
        "saved_blueprint": payload.get("saved_blueprint_v2") is True,
        "compiler": payload.get("standard_compiler") is True,
        "runner": payload.get("unique_runner") is True,
        "executor": payload.get("generic_semantic_action_executor") is True,
        "binding": payload.get("atomic_executor_binding") is True,
        "profile": payload.get("game_control_profile_mapping") is True,
        "preflight": payload.get("pre_dispatch_real_input_authorization") is True,
        "verification": payload.get("post_observation_verification") is True,
        "potion": payload.get("use_potion_same_executor") is True,
        "no_duplicate": payload.get("single_dispatch_second_cycle_no_duplicate") is True,
        "not_handbuilt": payload.get("runtime_plan_handbuilt") is False,
        "no_builder": payload.get("version_specific_builder_required") is False,
        "no_session": payload.get("runtime_session_created") is False,
        "qt": payload.get("qt_required") is False,
        "controller": payload.get("controller_started") is False,
    }
    if require_real_input:
        checks.update({
            "real_attempted": payload.get("real_smoke_attempted") is True,
            "real_input": payload.get("real_input") is True,
            "executor_invoked": payload.get("atomic_executor_invoked") is True,
            "rounds": int(payload.get("real_round_count", 0) or 0) >= 2 and payload.get("real_rounds_passed") == payload.get("real_round_count"),
        })
    errors = [name for name, value in checks.items() if not value]
    return not errors, errors


def render_v4224_report(payload: dict[str, Any]) -> str:
    return "\n".join([
        "Automation Studio V4.224 Atomic SemanticAction Product Path — Section Closure",
        "=============================================================================",
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Focused budget: {payload.get('focused_version_budget_used')}",
        f"Section closure: {payload.get('section_closure')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Atomic binding / SemanticActionExecutor: {payload.get('atomic_executor_binding')} / {payload.get('generic_semantic_action_executor')}",
        f"GameControlProfile / post-observation verification: {payload.get('game_control_profile_mapping')} / {payload.get('post_observation_verification')}",
        f"Pre-dispatch real-input authorization: {payload.get('pre_dispatch_real_input_authorization')}",
        f"OpenMenu single dispatch / UsePotion same executor: {payload.get('single_dispatch_second_cycle_no_duplicate')} / {payload.get('use_potion_same_executor')}",
        f"RuntimePlan handbuilt / version builder: {payload.get('runtime_plan_handbuilt')} / {payload.get('version_specific_builder_required')}",
        f"Real smoke attempted: {payload.get('real_smoke_attempted')}",
        f"Real rounds: {payload.get('real_rounds_passed', 0)}/{payload.get('real_round_count', 0)}",
        f"Real input / atomic executor invoked: {payload.get('real_input')} / {payload.get('atomic_executor_invoked')}",
        f"Controller started: {payload.get('controller_started')}",
        f"RuntimeSession created: {payload.get('runtime_session_created')}",
        f"Qt required: {payload.get('qt_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
        "",
    ])


def write_v4224_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / V4224_REPORT_JSON
    text_path = out / V4224_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4224_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "V4224_DEFAULT_PROJECT",
    "V4224_TOY_TITLE",
    "render_v4224_report",
    "run_v4224_focused_matrix",
    "run_v4224_real_toy_product_path",
    "run_v4224_toy_host",
    "validate_v4224_report",
    "write_v4224_report",
]
